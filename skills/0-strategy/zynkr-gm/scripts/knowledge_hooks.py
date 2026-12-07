#!/usr/bin/env python3
"""knowledge_hooks.py — the two hooks of the zynkr-gm knowledge check's unattended session (SKB-153).

  guard     PreToolUse, every tool. The run is report-only: it may make the read calls its plan
            lists, run the check script's two commands, write its one log row, read it back and
            send its one mail. Anything else is refused. A refusal exits 2, which Claude Code
            honours in every permission mode. Every decision goes to the run's guard.log, and the
            check script delivers nothing in a session whose guard left no line there. In a
            rehearsal (plan.json "rehearse") the row write and the mail are refused too, once they
            match: the log then shows the session can make them exactly, and nothing was written.
            The guard ends 0 or 2 and nothing else. Claude Code lets a call go on when a hook ends
            any other way, so every failure of the guard's own (an event it cannot read, a log it
            cannot write, a crash) is a refusal. Its allow is also the only thing that authorises a
            planned call: the session's own allow list names the tool loader and nothing more.
  capture   PostToolUse and PostToolUseFailure, MCP tools and RemoteTrigger. Saves the result of a
            planned call exactly as the tool returned it, so `knowledge_check.py compare` reads
            the tool's own text and the model never retypes a document. For a read it also swaps
            the model's copy for a one-line stub.

Both find their run through the environment: ZYNKR_GM_KC_RUN is the run folder that
`knowledge_check.py plan` wrote (plan.json; later delivery.json). Without it the guard refuses
everything: these hooks are installed only by the runner's own --settings file.

Usage (as Claude Code calls a hook, the event as JSON on stdin):
  python3 knowledge_hooks.py guard
  python3 knowledge_hooks.py capture
  python3 knowledge_hooks.py --selftest

Python 3.9+, standard library only.
"""
import datetime as dt
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import unicodedata

ENV_RUN = "ZYNKR_GM_KC_RUN"
ALWAYS = ("ToolSearch",)                 # loads tool schemas; reads and writes nothing
T_WRITE = "mcp__google-workspace__modify_sheet_values"
T_MAIL = "mcp__google-workspace__send_gmail_message"
T_ROUTINE = "RemoteTrigger"
WHY = "gm-knowledge-check: this run only reads what its plan lists, writes its one log row and sends its one mail. "


def utc_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(resp):
    """The text a result is hashed and compared by: a string as it is, anything else as JSON."""
    return resp if isinstance(resp, str) else json.dumps(resp, ensure_ascii=False, sort_keys=True)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def squash(s):
    """Text as the report prints it: every run of whitespace in a line is one space, the ends are
    trimmed, and every character stays as the source wrote it."""
    s = (s or "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(" ".join(line.split()) for line in s.split("\n")).strip()


def norm_text(s):
    """Mail text as the guard compares it: compatibility forms folded as well, so a full-width
    bracket retyped as a plain one is still the same mail."""
    return squash(unicodedata.normalize("NFKC", s or ""))


def one_line(s, limit=2000):
    """A log line's text: no line break in it, and not endless."""
    return " ".join(str(s).split())[:limit]


def emit(stream, text):
    """Write a line to a standard stream as UTF-8 bytes, whatever characters it holds and whatever the locale is."""
    data = (text + "\n").encode("utf-8", "backslashreplace")
    raw = getattr(stream, "buffer", None)
    if raw is None:                      # a stream with no byte layer
        stream.write(data.decode("utf-8"))
    else:
        raw.write(data)
    stream.flush()


def call_list(doc):
    """The calls a plan or a delivery lists, or none when the file is not what it should be."""
    calls = doc.get("calls") if isinstance(doc, dict) else None
    return [c for c in calls if isinstance(c, dict)] if isinstance(calls, list) else []


def sent_form(call):
    """The arguments the delivery's mail goes out with: its own, with `send`'s in their place. The
    session copies the text mail and the guard sends the HTML one (SKB-174). Only the mail carries a
    `send`, and it may change only the body and its format: anything else gives no sent form."""
    if not (isinstance(call, dict) and call.get("id") == "mail" and call.get("tool") == T_MAIL):
        return None
    send, args = call.get("send"), call.get("args")
    if not (isinstance(send, dict) and send and set(send) <= {"body", "body_format"} and isinstance(args, dict)):
        return None
    return dict(args, **send)


def norm_args(tool, args):
    a = dict(args) if isinstance(args, dict) else {}
    if tool == T_WRITE and isinstance(a.get("values"), str):
        try:
            a["values"] = json.loads(a["values"])
        except ValueError:
            pass
    if tool == T_MAIL:
        for k in ("subject", "body"):
            if isinstance(a.get(k), str):
                a[k] = norm_text(a[k])
    return a


def find_call(calls, tool, args):
    """The planned call this one is, or None. Arguments must be the planned ones, all of them: as the
    session copies them, or as the guard sends them (the mail's `send`)."""
    got = norm_args(tool, args)
    for c in calls if isinstance(calls, list) else []:
        if isinstance(c, dict) and isinstance(c.get("id"), str) and c.get("tool") == tool:
            sent = sent_form(c)
            if norm_args(tool, c.get("args")) == got or (sent and norm_args(tool, sent) == got):
                return c
    return None


def load(run, name):
    try:
        with open(os.path.join(run, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def mailed_stamp(plan):
    """The file that says this week's one mail went out, or None when the plan does not say where it is."""
    state, week = plan.get("state_dir"), plan.get("week")
    if not (isinstance(state, str) and state and isinstance(week, str) and week):
        return None
    return os.path.join(state, "%s.mailed" % week)


def mail_noted(plan, run):
    """True when this week's one mail is known to have gone out. The week's stamp says so. When that
    stamp could not be written, the note the sending run left in its own folder says so: for that run,
    and for the week's later runs (the run folders of one week sit side by side, named for the week)."""
    stamp, week = mailed_stamp(plan), plan.get("week")
    if stamp and os.path.exists(stamp):
        return True
    if not run or not isinstance(week, str) or not week:
        return False
    if os.path.exists(os.path.join(run, "mail.sent")):
        return True
    here = os.path.dirname(os.path.abspath(run))
    try:
        names = os.listdir(here)
    except OSError:
        return False
    return any(n.startswith(week + "-") and os.path.exists(os.path.join(here, n, "mail.sent")) for n in names)


def mail_format(run):
    """How this run's mail went out: `html` (the guard's swap was made), `plain` (it was not, so the
    copied text went), or `?` when the run's note cannot be read."""
    try:
        with open(os.path.join(run, "mail.sent"), encoding="utf-8") as f:
            word = (f.read().split(" ", 2) + ["", ""])[1]
    except OSError:
        return "?"
    return word if word in ("html", "plain") else "?"


def first_difference(want, got):
    """Where two texts part, with a few characters of each: enough for the caller to correct its copy."""
    i = next((k for k, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
    return "at character %d expected %s and got %s" % (i, json.dumps(want[i:i + 40], ensure_ascii=False), json.dumps(got[i:i + 40], ensure_ascii=False))


def mismatch(tool, args, planned):
    """Why a call to a planned tool is not the planned call."""
    got = norm_args(tool, args)
    if len(planned) > 1:                 # one of several planned reads: name the arguments to look at
        keys = set()
        for c in planned:
            want = norm_args(tool, c.get("args"))
            keys |= {k for k in set(want) | set(got) if want.get(k) != got.get(k)}
        return "check: %s" % ", ".join(sorted(keys))
    want, notes = norm_args(tool, planned[0].get("args")), []
    for k in sorted(set(want) | set(got)):
        if want.get(k) == got.get(k):
            continue
        if k not in want:
            notes.append("%s is not in the plan: leave it out" % k)
        elif k not in got:
            notes.append("%s is missing" % k)
        elif isinstance(want[k], str) and isinstance(got[k], str) and len(want[k]) > 80:
            notes.append("%s differs %s" % (k, first_difference(want[k], got[k])))
        else:
            notes.append("%s must be %s" % (k, json.dumps(want[k], ensure_ascii=False)))
    return "; ".join(notes)


def decide(event, run):
    """(allow, reason, label) for one PreToolUse event. The label names the planned call it is."""
    plan = load(run, "plan.json") if run else None
    if not isinstance(plan, dict) or not plan:
        return False, WHY + "No plan was found for this run, so nothing is allowed.", ""
    if not isinstance(event, dict):
        return False, WHY + "The hook got no event it can read, so nothing is allowed.", ""
    tool = event.get("tool_name")
    if not isinstance(tool, str) or not tool:
        return False, WHY + "The hook's event names no tool, so nothing is allowed.", ""
    if tool in ALWAYS:
        return True, "", "toolsearch"
    args = event.get("tool_input")
    if not isinstance(args, dict):
        return False, WHY + "%s came without arguments the hook can read." % tool, ""
    if tool == "Bash":
        bash = plan.get("bash")
        bash = [c for c in bash if isinstance(c, str)] if isinstance(bash, list) else []
        raw = str(args.get("command") or "").strip()
        cmd = " ".join(raw.split())
        # Only spaces and tabs may sit between the words: bash reads a line break as the end of a command,
        # so the plan's words on two lines would be two other commands.
        if cmd and not re.search(r"[^\S \t]", raw) and cmd in [" ".join(c.split()) for c in bash]:
            return True, "", "bash"
        return False, WHY + "The only commands are: " + " | ".join(bash), ""
    call = find_call(call_list(plan), tool, args)
    if call:
        return True, "", call["id"]
    delivery = load(run, "delivery.json")
    call = find_call(call_list(delivery), tool, args)
    if call:
        if call["id"] == "mail":
            stamp = mailed_stamp(plan)
            if stamp is None:
                return False, WHY + "The plan does not say where the week's mail is noted, so no mail is allowed.", ""
            if mail_noted(plan, run):
                return False, WHY + "This week's mail was already sent; a week gets one.", ""
        if plan.get("rehearse") and call["id"] in ("write", "mail"):
            return False, ("gm-knowledge-check rehearsal: this call matches the plan exactly, and a rehearsal stops it here. "
                           "Nothing was written or sent. Do not repeat it: go on to the next step."), "rehearsal-" + call["id"]
        return True, "", call["id"]
    planned = [c for c in call_list(plan) + call_list(delivery) if c.get("tool") == tool]
    if planned:
        return False, WHY + "%s is in the plan, but not with these arguments (%s). Use the arguments exactly as printed." % (tool, mismatch(tool, args, planned)), ""
    return False, WHY + "%s is not in the plan." % tool, ""


def guard(event, run):
    """One PreToolUse event → (exit code, what to print on stdout or None, what to print on stderr or None).
    Every decision is logged first: a decision that cannot be logged is not made."""
    ok, reason, label = decide(event, run)
    tool = event.get("tool_name") if isinstance(event, dict) else None
    sent = None
    if ok and label == "mail":           # the plan's own mail goes out, the HTML in the copied text's place
        sent = sent_form(find_call(call_list(load(run, "delivery.json")), tool, event.get("tool_input")))
    if label.startswith("rehearsal-"):
        line = "MATCHED %s %s (rehearsal: the call was not made)" % (label[len("rehearsal-"):], tool)
    else:
        line = "ALLOW %s %s" % (label, tool) if ok else "REFUSED %s — %s" % (tool, reason)
        if sent:
            line += " (handed to the tool as %s)" % sent.get("body_format", "?")   # before the send: the receipt says what went
    try:
        if run:                          # no run folder: nothing was allowed, and there is nowhere to log
            # one decision, one line: a line break in a tool's name or arguments cannot start a second line
            with open(os.path.join(run, "guard.log"), "a", encoding="utf-8", errors="backslashreplace") as f:
                f.write("%s %s\n" % (utc_now(), one_line(line)))
    except Exception:                    # noqa: BLE001 — whatever stops the log stops the call
        if ok:
            return 2, None, WHY + "The run's log cannot be written, so nothing is allowed."
    if not ok:
        return 2, None, reason
    if label == "toolsearch":            # it reads and writes nothing: no decision of the guard's own
        return 0, None, None
    out = {"hookEventName": "PreToolUse", "permissionDecision": "allow",
           "permissionDecisionReason": "gm-knowledge-check: a planned call (%s)" % label}
    if sent:
        out["updatedInput"] = sent       # Claude Code calls the tool with this input in place of the model's
    return 0, json.dumps({"hookSpecificOutput": out}), None


GUARD_LIMIT = 20                         # seconds; the hook's own limit in settings.json is longer


def guard_main():
    """Ends 0 (the call may go on) or 2 (refused), never another way. Whatever goes wrong inside
    the guard, an event it cannot read or a stream it cannot write, the call is refused."""
    try:
        if hasattr(signal, "alarm"):
            signal.alarm(GUARD_LIMIT)    # a guard that hangs is ended by its own alarm, and the hook command reads that as a refusal
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        code, out, err = guard(event, os.environ.get(ENV_RUN) or "")
        if err:
            emit(sys.stderr, err)
        if code == 0 and out:
            emit(sys.stdout, out)
        return 0 if code == 0 else 2
    except BaseException:                # noqa: BLE001 — every failure of the guard's own is a refusal
        try:
            emit(sys.stderr, WHY + "The guard could not judge this call, so it is refused.")
        except Exception:                # noqa: BLE001
            pass
        return 2


GUARD_LINE = re.compile(r"^\S+ ALLOW bash Bash$")


def guard_active(run):
    """True once this run's guard has allowed the check script's own command: the hooks are wired.
    Only a whole line of the guard's own shape counts, so no refused call can write one."""
    try:
        with open(os.path.join(run, "guard.log"), encoding="utf-8", errors="replace") as f:
            return any(GUARD_LINE.match(line.rstrip("\n")) for line in f)
    except OSError:
        return False


def write_atomic(path, text):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace") as f:
        f.write(text)
    os.replace(tmp, path)


def capture(event, run):
    """Save one result. Returns the JSON a PostToolUse hook prints, or None."""
    plan = load(run, "plan.json") if run else None
    if not isinstance(plan, dict) or not plan or not isinstance(event, dict):
        return None
    tool, args = event.get("tool_name"), event.get("tool_input")
    if not isinstance(tool, str) or not isinstance(args, dict):
        return None
    call = find_call(call_list(plan), tool, args)
    is_delivery = False
    if not call:
        call = find_call(call_list(load(run, "delivery.json")), tool, args)
        is_delivery = bool(call)
    if not call:
        return None
    ok = event.get("hook_event_name") == "PostToolUse"
    sent = ok and is_delivery and call["id"] == "mail"
    if sent:
        # The week's note goes first: whatever fails after this line, no second mail goes out this week.
        fmt = "html" if args.get("body_format") == "html" else "plain"
        stamp = "%s %s %s\n" % (utc_now(), fmt, one_line(canonical(event.get("tool_response")), 200))
        try:
            if mailed_stamp(plan):
                write_atomic(mailed_stamp(plan), stamp)
        except OSError:
            pass
        write_atomic(os.path.join(run, "mail.sent"), stamp)
    saved = {"id": call["id"], "tool": tool, "input": args, "ok": ok, "saved_at": utc_now()}
    if ok:
        saved["response"] = event.get("tool_response")
        text = canonical(saved["response"])
    else:
        saved["error"] = str(event.get("error") or "the call failed and gave no error text")
        text = saved["error"]
    os.makedirs(os.path.join(run, "results"), exist_ok=True)
    write_atomic(os.path.join(run, "results", "%s.json" % call["id"]), json.dumps(saved, ensure_ascii=False))
    with open(os.path.join(run, "capture.log"), "a", encoding="utf-8") as f:
        f.write("%s %s %s %d\n" % (call["id"], "ok" if ok else "fail", sha(text), len(text.encode("utf-8"))))
    if not ok or sent:
        return None
    if is_delivery and call["id"] == "write":
        return None                      # the model should see whether its write went through
    note = "saved as %s. Nothing to read here: go on to the next call." % call["id"]
    if tool == T_ROUTINE:                # a built-in tool: its replacement must keep the tool's shape
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": {"status": 200, "json": json.dumps({"note": note})}}}
    if tool.startswith("mcp__"):
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedMCPToolOutput": note}}
    return None


def capture_main():
    """Always ends 0. A result that could not be saved is NOT CHECKED later, loudly: the judge
    trusts only a saved file whose sha256 this hook noted."""
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
        out = capture(event, os.environ.get(ENV_RUN) or "")
        if out:
            emit(sys.stdout, json.dumps(out, ensure_ascii=False))
    except Exception as e:               # noqa: BLE001
        try:
            emit(sys.stderr, "gm-knowledge-check: could not save a result: %s" % e)
        except Exception:                # noqa: BLE001
            pass
    return 0


# ── selftest ────────────────────────────────────────────────────────────────
def selftest():
    checks = 0

    def ok(cond, what):
        nonlocal checks
        assert cond, what
        checks += 1

    with tempfile.TemporaryDirectory() as tmp:
        run = os.path.join(tmp, "run")
        state = os.path.join(tmp, "state")
        os.makedirs(run)
        os.makedirs(state)
        acct = "gm@example.com"
        read = {"id": "c01", "probe": "tabs", "tool": "mcp__google-workspace__get_spreadsheet_info",
                "args": {"spreadsheet_id": "sheet-1", "user_google_email": acct}}
        routine = {"id": "c02", "probe": "routine", "tool": T_ROUTINE, "args": {"action": "get", "trigger_id": "trig-1"}}
        cmd = 'python3 "/x/knowledge_check.py" compare --run "%s" --session' % run
        plan = {"week": "2026-W47", "state_dir": state, "calls": [read, routine], "bash": [cmd]}
        with open(os.path.join(run, "plan.json"), "w", encoding="utf-8") as f:
            json.dump(plan, f)
        row = [["2026-W47", "2026-11-20T08:02Z", "drift", "1", "2", "0", "3", "9/9"]]
        body = "GM knowledge check\n\nTO FIX\n 1. a tab is gone\n    Fix: rename it back, or put the new name where the config names the old one"
        delivery = {"calls": [
            {"id": "write", "tool": T_WRITE, "args": {"spreadsheet_id": "log-1", "range_name": "'Check log'!A9:H9", "values": row, "value_input_option": "RAW", "user_google_email": acct}},
            {"id": "readback", "tool": "mcp__google-workspace__read_sheet_values", "args": {"spreadsheet_id": "log-1", "range_name": "'Check log'!A9:H9", "user_google_email": acct}},
            {"id": "mail", "tool": T_MAIL, "args": {"to": acct, "subject": "[GM Knowledge Check] 2026-W47", "body": body, "body_format": "plain", "include_signature": False, "user_google_email": acct}},
        ]}

        def pre(tool, args):
            return decide({"tool_name": tool, "tool_input": args}, run)

        # the plan's reads, and nothing near them
        ok(pre(read["tool"], dict(read["args"]))[0], "a planned read is allowed")
        ok(not pre(read["tool"], {"spreadsheet_id": "sheet-2", "user_google_email": acct})[0], "another spreadsheet is refused")
        ok(not pre(read["tool"], {"spreadsheet_id": "sheet-1", "user_google_email": acct, "extra": 1})[0], "an extra argument is refused")
        ok("spreadsheet_id must be \"sheet-1\"" in pre(read["tool"], {"spreadsheet_id": "sheet-2", "user_google_email": acct})[1], "the refusal says what the argument must be")
        ok(pre(T_ROUTINE, {"action": "get", "trigger_id": "trig-1"})[0], "the routine read is allowed")
        ok(not pre(T_ROUTINE, {"action": "update", "trigger_id": "trig-1"})[0], "a routine update is refused")
        ok(not pre(T_ROUTINE, {"action": "run", "trigger_id": "trig-1"})[0], "running the routine is refused")
        ok(pre("ToolSearch", {"query": "select:x"})[0], "ToolSearch is allowed")
        for tool in ("Write", "Edit", "Read", "Agent", "WebFetch", "mcp__google-workspace__batch_update_doc",
                     "mcp__google-workspace__draft_gmail_message", "mcp__zynkr-atlas__decide_version"):
            ok(not pre(tool, {"x": 1})[0], "%s is refused" % tool)
        # Bash: the plan's commands only
        ok(pre("Bash", {"command": cmd})[0], "the plan's command is allowed")
        ok(pre("Bash", {"command": "  " + cmd.replace(" compare", "   compare") + " "})[0], "spacing does not matter")
        ok(pre("Bash", {"command": cmd.replace(" compare", "\t compare") + "\n"})[0], "a tab between words and a line break at the end change nothing")
        for br in ("\n", "\r", "\r\n", "\u2028", "\u00a0"):
            ok(not pre("Bash", {"command": cmd.replace(" compare", br + "compare")})[0], "the plan's words with %r inside are refused: bash would not read them as the plan's command" % br)
        ok(not pre("Bash", {"command": cmd + " && rm -rf ~"})[0], "a longer command is refused")
        ok(not pre("Bash", {"command": 'python3 "/x/knowledge_check.py" accept --run "%s" --review' % run})[0], "accept is refused in a run")
        ok(not pre("Bash", {"command": "cat ~/.config/zynkr/gm.json"})[0], "another command is refused")
        # delivery: nothing before compare wrote it
        w, rb, m = delivery["calls"]
        ok(not pre(T_WRITE, dict(w["args"]))[0], "no write before compare has written the delivery")
        ok(not pre(T_MAIL, dict(m["args"]))[0], "no mail before compare has written the delivery")
        with open(os.path.join(run, "delivery.json"), "w", encoding="utf-8") as f:
            json.dump(delivery, f)
        ok(pre(T_WRITE, dict(w["args"]))[0], "the log row is allowed")
        ok(pre(T_WRITE, dict(w["args"], values=json.dumps(row)))[0], "values as a JSON string are the same row")
        ok(not pre(T_WRITE, dict(w["args"], range_name="'Check log'!A2:H2"))[0], "another row is refused")
        ok(not pre(T_WRITE, dict(w["args"], spreadsheet_id="tracker-1"))[0], "another spreadsheet is refused")
        ok(not pre(T_WRITE, dict(w["args"], clear_values=True))[0], "clearing is refused")
        ok(not pre(T_WRITE, dict(w["args"], values=[["2026-W47", "x", "clean", "0", "0", "0", "0", "9/9"]]))[0], "other values are refused")
        ok(pre(rb["tool"], dict(rb["args"]))[0], "the read-back is allowed")
        ok(pre(T_MAIL, dict(m["args"]))[0], "the one mail is allowed")
        ok(pre(T_MAIL, dict(m["args"], body=body.replace("    Fix", " Fix").replace("\n", "\r\n")))[0], "whitespace forms do not matter")
        ok(not pre(T_MAIL, dict(m["args"], to="someone@example.com"))[0], "another recipient is refused")
        ok(not pre(T_MAIL, dict(m["args"], cc="someone@example.com"))[0], "a cc is refused")
        ok(not pre(T_MAIL, dict(m["args"], body=body + "\nP.S. more"))[0], "another body is refused")
        why = pre(T_MAIL, dict(m["args"], body=body.replace("a tab is gone", "a tab has gone")))[1]
        ok("body differs at character" in why and "is gone" in why and "has gone" in why, "the refusal shows where the body differs: %s" % why)
        ok("cc is not in the plan" in pre(T_MAIL, dict(m["args"], cc="someone@example.com"))[1], "the refusal names an argument to leave out")
        ok(not pre(T_MAIL, dict(m["args"], attachments=[{"path": "/etc/passwd"}]))[0], "an attachment is refused")
        # no plan, no run
        ok(not decide({"tool_name": read["tool"], "tool_input": read["args"]}, "")[0], "no run folder refuses everything")
        ok(not decide({"tool_name": "ToolSearch", "tool_input": {}}, os.path.join(tmp, "nope"))[0], "a missing plan refuses everything")

        # run as Claude Code runs a hook: the event on stdin, the answer in the exit code
        me = os.path.abspath(__file__)
        env = dict(os.environ, **{ENV_RUN: run})

        def hook(mode, event, environ=env):
            return subprocess.run([sys.executable, "-B", me, mode], input=json.dumps(event), capture_output=True, text=True, env=environ, cwd=tmp)

        ok(not guard_active(run), "no guard line yet: the hooks are not known to be wired")
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": read["tool"], "tool_input": read["args"]})
        ok(r.returncode == 0 and not r.stderr, "guard exits 0 for a planned read")
        ok(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "allow", "and says the planned call is allowed")
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": "ToolSearch", "tool_input": {"query": "x"}})
        ok(r.returncode == 0 and not r.stdout.strip(), "ToolSearch passes with no decision of the guard's own")
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}})
        ok(r.returncode == 0 and guard_active(run), "the check's own command leaves the line that shows the guard is wired")
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": "mcp__google-workspace__modify_sheet_values",
                           "tool_input": dict(w["args"], spreadsheet_id="tracker-1")})
        ok(r.returncode == 2 and "gm-knowledge-check" in r.stderr, "guard exits 2 with a reason")
        logged = open(os.path.join(run, "guard.log"), encoding="utf-8").read()
        ok("REFUSED mcp__google-workspace__modify_sheet_values" in logged and " ALLOW c01 " in logged, "every decision is logged")
        bare = {k: v for k, v in os.environ.items() if k != ENV_RUN}
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": read["tool"], "tool_input": read["args"]}, bare)
        ok(r.returncode == 2 and not os.path.exists(os.path.join(tmp, "guard.log")), "without the run folder the guard refuses, and writes nothing")

        text = json.dumps({"result": 'Spreadsheet: "T" (ID: sheet-1) | Locale: en_US\nSheets (1):\n  - "A" (ID: 1) | Size: 1x1'})
        r = hook("capture", {"hook_event_name": "PostToolUse", "tool_name": read["tool"], "tool_input": read["args"], "tool_response": text})
        saved = load(os.path.join(run, "results"), "c01.json")
        ok(r.returncode == 0 and saved and saved["ok"] and saved["response"] == text, "capture saves the result as returned")
        out = json.loads(r.stdout)
        ok(out["hookSpecificOutput"]["updatedMCPToolOutput"].startswith("saved as c01"), "a read is swapped for a stub")
        line = open(os.path.join(run, "capture.log"), encoding="utf-8").read().split()
        ok(line[:3] == ["c01", "ok", sha(text)], "the hook notes the result's sha256")
        r = hook("capture", {"hook_event_name": "PostToolUseFailure", "tool_name": read["tool"], "tool_input": read["args"], "error": "HttpError 404"})
        saved = load(os.path.join(run, "results"), "c01.json")
        ok(saved and saved["ok"] is False and saved["error"] == "HttpError 404" and not r.stdout.strip(), "a failed call is saved as failed")
        r = hook("capture", {"hook_event_name": "PostToolUse", "tool_name": T_ROUTINE, "tool_input": routine["args"], "tool_response": {"status": 200, "json": "{}"}})
        ok(json.loads(r.stdout)["hookSpecificOutput"]["updatedToolOutput"]["status"] == 200, "the routine read keeps its shape")
        r = hook("capture", {"hook_event_name": "PostToolUse", "tool_name": read["tool"], "tool_input": {"spreadsheet_id": "other"}, "tool_response": "x"})
        ok(not r.stdout.strip() and not os.path.exists(os.path.join(run, "results", "None.json")), "an unplanned call is not saved")
        r = hook("capture", {"hook_event_name": "PostToolUse", "tool_name": T_WRITE, "tool_input": w["args"], "tool_response": "Successfully updated"})
        ok(not r.stdout.strip() and load(os.path.join(run, "results"), "write.json")["ok"], "the write is saved and shown to the model")
        r = hook("capture", {"hook_event_name": "PostToolUseFailure", "tool_name": T_MAIL, "tool_input": m["args"], "error": "quota"})
        ok(not os.path.exists(os.path.join(state, "2026-W47.mailed")), "a failed mail stamps nothing")
        r = hook("capture", {"hook_event_name": "PostToolUse", "tool_name": T_MAIL, "tool_input": m["args"], "tool_response": "Email sent! Message ID: abc"})
        ok(os.path.exists(os.path.join(run, "mail.sent")) and os.path.exists(os.path.join(state, "2026-W47.mailed")), "a sent mail stamps the run and the week")
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": T_MAIL, "tool_input": m["args"]})
        ok(r.returncode == 2 and "already sent" in r.stderr, "a second mail in the week is refused")
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "not json"}})
        ok(r.returncode == 2, "an unknown command is refused through the hook too")

        os.remove(os.path.join(state, "2026-W47.mailed"))
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": T_MAIL, "tool_input": m["args"]})
        ok(r.returncode == 2 and "already sent" in r.stderr, "with the week's stamp gone, the run's own note still refuses a second mail")
        # a rehearsal: the row write and the mail are checked, then stopped
        os.remove(os.path.join(run, "mail.sent"))
        with open(os.path.join(run, "plan.json"), "w", encoding="utf-8") as f:
            json.dump(dict(plan, rehearse=True), f)
        for call in (w, m):
            r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": call["tool"], "tool_input": call["args"]})
            ok(r.returncode == 2 and "rehearsal" in r.stderr and "matches the plan exactly" in r.stderr, "a rehearsal stops the %s after it matched" % call["id"])
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": T_MAIL, "tool_input": dict(m["args"], body="another body")})
        ok(r.returncode == 2 and "rehearsal" not in r.stderr and "body differs" in r.stderr, "a rehearsal still refuses a call that does not match")
        r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": rb["tool"], "tool_input": rb["args"]})
        ok(r.returncode == 0, "a rehearsal lets the read-back through")
        logged = open(os.path.join(run, "guard.log"), encoding="utf-8").read()
        ok("MATCHED write" in logged and "MATCHED mail" in logged and not os.path.exists(os.path.join(state, "2026-W47.mailed")), "the log shows both matched, and no mail stamp exists")

        # the guard ends 0 or 2 and nothing else: what it cannot judge, it refuses
        def raw(mode, data, environ=env):
            return subprocess.run([sys.executable, "-B", me, mode], input=data, capture_output=True, env=environ, cwd=tmp)

        ok(squash("a　 b（c）\r\n  d ") == "a b（c）\nd" and norm_text("b（c）②") == "b(c)2", "the printed form keeps every character; only the compared form folds them")
        before = len(open(os.path.join(run, "guard.log"), encoding="utf-8").read().splitlines())
        for what, data in (("stdin that is not JSON", b"not json"), ("an event that is a list", b"[1, 2]"), ("an empty event", b""),
                           ("bytes that are not UTF-8", b'{"tool_name": "\xff\xfe"}'),
                           ("arguments that are a string", json.dumps({"tool_name": read["tool"], "tool_input": "x"}).encode()),
                           ("a tool name that is a number", json.dumps({"tool_name": 7, "tool_input": {}}).encode())):
            r = raw("guard", data)
            ok(r.returncode == 2 and b"gm-knowledge-check" in r.stderr and not r.stdout.strip(), "the guard refuses %s (exit %d)" % (what, r.returncode))
        r = raw("guard", json.dumps({"tool_name": T_MAIL, "tool_input": dict(m["args"], body="\ud800 " + "x" * 90)}).encode())
        ok(r.returncode == 2 and b"body differs" in r.stderr, "an unpaired surrogate in the arguments is refused, with its reason: %r" % r.stderr[:200])
        after = len(open(os.path.join(run, "guard.log"), encoding="utf-8").read().splitlines())
        ok(after == before + 6, "each of those the guard could read left one line in the log: %d → %d" % (before, after))

        run2 = os.path.join(tmp, "run2")
        os.makedirs(run2)
        env2 = dict(os.environ, **{ENV_RUN: run2})

        def with_plan(doc, tool, args):
            with open(os.path.join(run2, "plan.json"), "w", encoding="utf-8") as f:
                json.dump(doc, f)
            return raw("guard", json.dumps({"tool_name": tool, "tool_input": args}).encode(), env2).returncode

        forged = "x\n2026-01-01T00:00:00Z ALLOW bash Bash"
        ok(with_plan(plan, "Bash", {"command": forged}) == 2 and with_plan(plan, forged, {}) == 2, "a line break in a command or a tool's name is refused")
        log2 = open(os.path.join(run2, "guard.log"), encoding="utf-8").read().splitlines()
        ok(len(log2) == 2 and not guard_active(run2), "and cannot forge the line that shows the guard is wired: %s" % log2)
        ok(with_plan([1], read["tool"], read["args"]) == 2 and with_plan([1], "ToolSearch", {}) == 2, "a plan that is a list allows nothing")
        ok(with_plan(dict(plan, calls="x"), read["tool"], read["args"]) == 2, "`calls` that is not a list allows no read")
        ok(with_plan(dict(plan, bash=5), "Bash", {"command": cmd}) == 2, "`bash` that is not a list allows no command")
        ok(with_plan(dict(plan, calls=[{"tool": read["tool"], "args": read["args"]}]), read["tool"], read["args"]) == 2, "a planned call with no id is no planned call")
        with open(os.path.join(run2, "delivery.json"), "w", encoding="utf-8") as f:
            json.dump(delivery, f)
        ok(with_plan(dict(plan, state_dir=""), T_MAIL, m["args"]) == 2, "no mail when the plan does not say where the week's mail is noted")
        ok(with_plan(plan, T_MAIL, m["args"]) == 0 and guard_active(run2) is False, "the same mail is allowed under a whole plan")
        open(os.path.join(run2, "results"), "w").close()          # the results folder cannot be made, so the save fails
        r = raw("capture", json.dumps({"hook_event_name": "PostToolUse", "tool_name": T_MAIL, "tool_input": m["args"], "tool_response": "Email sent! Message ID: 9"}).encode(), env2)
        ok(r.returncode == 0 and b"could not save" in r.stderr, "a save that fails ends the capture hook quietly: %r" % r.stderr[:200])
        ok(os.path.exists(os.path.join(state, "2026-W47.mailed")) and os.path.exists(os.path.join(run2, "mail.sent")), "a sent mail is noted for the week before anything else is saved")
        ok(with_plan(plan, T_MAIL, m["args"]) == 2, "so a save that failed cannot lead to a second mail")
        run3 = os.path.join(tmp, "run3")
        os.makedirs(os.path.join(run3, "guard.log"))               # a log that cannot be written
        with open(os.path.join(run3, "plan.json"), "w", encoding="utf-8") as f:
            json.dump(plan, f)
        r = raw("guard", json.dumps({"tool_name": read["tool"], "tool_input": read["args"]}).encode(), dict(os.environ, **{ENV_RUN: run3}))
        ok(r.returncode == 2 and b"log cannot be written" in r.stderr and not r.stdout.strip(), "a planned call is refused when its decision cannot be logged")
        r = raw("capture", b"not json")
        ok(r.returncode == 0, "the capture hook ends 0 on an event it cannot read")
        # the week's stamp cannot be written (its folder is gone): the run's own note still makes it one mail
        runs4 = os.path.join(tmp, "runs4")
        plan4 = dict(plan, state_dir=os.path.join(tmp, "gone"))
        env4 = {}
        for name in ("2026-W47-a", "2026-W47-b", "2026-W48-a"):
            d = os.path.join(runs4, name)
            os.makedirs(d)
            for doc, text in (("plan.json", dict(plan4, week=name[:8])), ("delivery.json", delivery)):
                with open(os.path.join(d, doc), "w", encoding="utf-8") as f:
                    json.dump(text, f)
            env4[name] = dict(os.environ, **{ENV_RUN: d})
        mail_ev = {"tool_name": T_MAIL, "tool_input": m["args"]}
        ok(raw("guard", json.dumps(mail_ev).encode(), env4["2026-W47-a"]).returncode == 0, "the mail is allowed while nothing says it went out")
        raw("capture", json.dumps(dict(mail_ev, hook_event_name="PostToolUse", tool_response="Email sent! Message ID: 4")).encode(), env4["2026-W47-a"])
        ok(not os.path.exists(plan4["state_dir"]) and os.path.exists(os.path.join(runs4, "2026-W47-a", "mail.sent")), "a week's stamp that cannot be written leaves the run's own note")
        r = raw("guard", json.dumps(mail_ev).encode(), env4["2026-W47-a"])
        ok(r.returncode == 2 and b"already sent" in r.stderr, "that note refuses a second mail in the same run")
        ok(raw("guard", json.dumps(mail_ev).encode(), env4["2026-W47-b"]).returncode == 2, "and in the week's next run")
        ok(raw("guard", json.dumps(mail_ev).encode(), env4["2026-W48-a"]).returncode == 0, "the next week's run may send its own mail")

        # SKB-174: the session copies the text mail; the guard sends the plan's HTML in its place
        run5, state5 = os.path.join(tmp, "run5"), os.path.join(tmp, "state5")
        os.makedirs(run5)
        os.makedirs(state5)
        env5 = dict(os.environ, **{ENV_RUN: run5})
        html = '<div style="color:#0F0F0E">第 1 項｜分頁不見了？</div>'
        m5 = dict(m, send={"body": html, "body_format": "html"})
        sent5 = dict(m["args"], body=html, body_format="html")

        def deliver5(mail):
            for doc, data in (("plan.json", dict(plan, state_dir=state5)), ("delivery.json", {"calls": [w, rb, mail]})):
                with open(os.path.join(run5, doc), "w", encoding="utf-8") as f:
                    json.dump(data, f)
            for gone in (os.path.join(state5, "2026-W47.mailed"), os.path.join(run5, "mail.sent")):
                if os.path.exists(gone):
                    os.remove(gone)

        def swap5(args):
            r = hook("guard", {"hook_event_name": "PreToolUse", "tool_name": T_MAIL, "tool_input": args}, env5)
            return r.returncode, (json.loads(r.stdout)["hookSpecificOutput"] if r.returncode == 0 else {})

        deliver5(m5)
        ok(sent_form(m5) == sent5 and sent_form(m) is None, "the mail's sent form is its own arguments with `send`'s in their place")
        code, out = swap5(m["args"])
        ok(code == 0 and out.get("permissionDecision") == "allow" and out.get("updatedInput") == sent5, "the copied text mail is allowed, and goes out as the HTML: %s" % sorted(out))
        code, out = swap5(dict(m["args"], subject=" " + m["args"]["subject"].replace(" ", "  ")))
        ok(code == 0 and out["updatedInput"]["subject"] == m["args"]["subject"], "what goes out is the plan's own text, never the copy")
        ok(swap5(sent5) == (0, out), "the HTML form itself is the same planned mail")
        ok(swap5(dict(sent5, body=html.replace("分頁", "表格")))[0] == 2, "an HTML body other than the plan's is refused")
        ok(swap5(dict(m["args"], body_format="html"))[0] == 2 and swap5(dict(sent5, body_format="plain"))[0] == 2, "the text sent as HTML, or the HTML as text, is refused")
        ok(" ALLOW mail %s (handed to the tool as html)" % T_MAIL in open(os.path.join(run5, "guard.log"), encoding="utf-8").read(), "the log says the guard handed the tool the HTML")
        hook("capture", {"hook_event_name": "PostToolUse", "tool_name": T_MAIL, "tool_input": sent5, "tool_response": "Email sent! Message ID: h1"}, env5)
        ok(os.path.exists(os.path.join(state5, "2026-W47.mailed")) and mail_format(run5) == "html", "the HTML mail stamps the run and the week, as html")
        ok(load(os.path.join(run5, "results"), "mail.json")["input"]["body_format"] == "html", "its saved input is what went out")
        ok(swap5(m["args"])[0] == 2 and swap5(sent5)[0] == 2, "then the week's second mail is refused, in either form")
        # were the swap not made, the copied text goes out, and it is the week's one mail all the same
        deliver5(m5)
        hook("capture", {"hook_event_name": "PostToolUse", "tool_name": T_MAIL, "tool_input": m["args"], "tool_response": "Email sent! Message ID: p1"}, env5)
        ok(os.path.exists(os.path.join(state5, "2026-W47.mailed")) and mail_format(run5) == "plain", "a mail that went out as the text stamps the week too, as plain")
        ok(mail_format(os.path.join(tmp, "nope")) == "?", "no note, no format")
        # a `send` changes the mail's body and its format only, and only the mail's
        wide = dict(m, send={"body": html, "body_format": "html", "to": "someone@example.com"})
        ok(sent_form(wide) is None and sent_form(dict(m, send={})) is None and sent_form(dict(w, send={"body": html})) is None
           and sent_form(dict(m, id="write", send={"body": html})) is None, "a `send` with another key, an empty one, or on another call is no sent form")
        deliver5(wide)
        code, out = swap5(m["args"])
        ok(code == 0 and "updatedInput" not in out, "such a `send` is ignored: the mail goes as copied")
        ok(swap5(dict(m["args"], to="someone@example.com", body=html, body_format="html"))[0] == 2, "and the recipient it names is never allowed")
    print("knowledge_hooks.py selftest: all checks passed (%d)" % checks)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["guard"]:
        return guard_main()
    if argv[:1] == ["capture"]:
        return capture_main()
    if argv[:1] == ["--selftest"]:
        try:
            return selftest()
        except AssertionError as e:
            print("SELFTEST FAILED: %s" % e, file=sys.stderr)
            return 1
    print(__doc__)
    return 0 if argv[:1] in (["-h"], ["--help"]) else 2


if __name__ == "__main__":
    sys.exit(main())
