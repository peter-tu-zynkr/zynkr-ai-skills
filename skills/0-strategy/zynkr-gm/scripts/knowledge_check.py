#!/usr/bin/env python3
"""knowledge_check.py — zynkr-gm `learn`: does the skill's knowledge still match the live sources?

The skill's knowledge sits in three places: the private config (ids, tabs, and the period: its dates
and the headings it pins), the reference files (the tabs they name and the notes they keep for one
period) and the cloud routine's rendered prompt. This script compares
them with what the sources say today and reports the differences. It fixes nothing (SKB-153).

The work is split in two. A Claude session is the hands: it makes the read calls `plan` lists,
exactly as written, and a hook (knowledge_hooks.py) saves each result as the tool returned it. This
script is the judge: `compare` reads only those saved files, so the same drift gives the same
finding every week, and a call with no saved result is NOT CHECKED, never clean.

Sub-commands
  due      is this week's check owed now?  prints `start|<week>|<why>` or `none|<week>|<why>`
  plan     write the run folder: plan.json (the calls), settings.json (the hooks), prompt.txt
  prompt   print the session's prompt
  compare  judge the saved results: findings.json, report.md (English, for `learn`), the mail
           (check_mail.py: mail.subject, mail.txt, mail.html), delivery.json
  receipt  check the delivered row against the intended one: receipt.json
  report   print the latest run's report
  row      print `<week>|<range>`: where one week's row sits in the Check log (default: last week)
  reply    read the owner's replies to the mail, saved as the mail tool returned them: what each answer
           asks, checked against the run; the newest reply's word on a number wins (SKB-174)
  accept   record findings as expected (the owner, in an interactive session; never in a run)
  lint     repo-side: the pinned-block table, the example config, the catalogue, and no rule that
           names a period (CI runs it)

Exit codes: compare 0 clean · 1 drift · 3 something could not be checked (always 0 with --session);
receipt 0 ok · 1 not ok; lint 0 · 1; due 0 (2 when it cannot answer); plan 0 · 2;
reply 0 · 2 (no reply read, or something in one to ask the owner about).
The catalogue of findings and their fixes: references/knowledge-check.md.

Python 3.9+, standard library only.
"""
import argparse
import ast
import contextlib
import datetime as dt
import difflib
import html
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True        # /skill-sync compares this folder file by file: leave no __pycache__ in it
import knowledge_hooks as kh          # noqa: E402
import kpi_locate as kl               # noqa: E402
import render_routine_prompt as rrp   # noqa: E402
import check_mail as cm               # noqa: E402

GW = "mcp__google-workspace__"
T_META = GW + "get_drive_file_permissions"
T_SHEET = GW + "get_spreadsheet_info"
T_DOC = GW + "get_doc_as_markdown"
T_DOCTABS = GW + "inspect_doc_structure"
T_FOLDER = GW + "list_drive_items"
T_ROWS = GW + "read_sheet_values"
T_ATLAS = "mcp__zynkr-atlas__list_artifacts"

LOG_TAB = "Check log"
LOG_HEADER = ["week", "ran_at_utc", "result", "to_fix", "to_review", "not_checked", "accepted", "checks"]
SUBJECT_PREFIX = cm.SUBJECT_PREFIX     # the Monday brief names the mail by it and the week
ROW_CHUNK = 50                      # read_sheet_values prints 50 rows of a range and drops the rest
FOLDER_PAGE = 200
MIME_KIND = {"application/vnd.google-apps.document": "doc",
             "application/vnd.google-apps.spreadsheet": "sheet",
             "application/vnd.google-apps.folder": "folder"}

# code: class. "fix" = the brief reads something that is wrong now. "review" = something appeared
# or changed that the skill does not know yet: fix it, or accept it. Order = report order.
CODES = {
    "SRC_UNREADABLE": "fix", "SRC_TRASHED": "fix", "SRC_TYPE": "fix", "TAB_MISSING": "fix",
    "HEADER_CHANGED": "fix", "BLOCK_MISSING": "fix", "STATUS_UNKNOWN": "fix", "ROUTINE_PROMPT": "fix",
    "ROUTINE_OFF": "fix", "CFG_PLACEHOLDER": "fix", "CFG_PERIOD": "fix",
    "DATE_PASSED": "review", "DATE_NEAR": "review", "MAP_PERIOD": "review", "BLOCK_NEWER": "review",
    "BLOCK_CHANGED": "review", "SRC_TITLE": "review", "TAB_NEW": "review", "FOLDER_NEW": "review",
    "KPI_UNMAPPED": "review", "KPI_GONE": "review", "SEED_SKILL_GONE": "review", "CFG_KEY_UNKNOWN": "review",
}
CONFIG_FILE = "~/.config/zynkr/gm.json"


# ── small helpers ───────────────────────────────────────────────────────────
def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def expand(p):
    return os.path.abspath(os.path.expanduser(p))


def default_config():
    return os.environ.get("ZYNKR_GM_CONFIG") or CONFIG_FILE


def default_state():
    return os.environ.get("ZYNKR_GM_KC_STATE") or "~/.local/state/zynkr/gm-knowledge-check"


def default_accepted():
    return os.environ.get("ZYNKR_GM_KC_ACCEPTED") or "~/.config/zynkr/gm-knowledge.json"


def is_placeholder(s):
    return not isinstance(s, str) or not s or (s.startswith("<") and s.endswith(">"))


def note_key(k):
    """A key that holds a note for the reader, not a value the skill reads."""
    return k.startswith(("$", "_"))


NONE = "none"
# The sources no brief can run without: the word `none` is refused for them (CFG_PERIOD).
REQUIRED_SOURCES = ("main_tracker", "ops_weekly", "ledger", "okr_kpi_tracker", "finance_ledger", "move_log")


def is_none(v):
    """The word the config uses for a source or a block the period does not have (SKB-173)."""
    return isinstance(v, str) and v.strip().casefold() == NONE


def unset(v):
    """True for a value that is there and says nothing: not text, blank, or the example's placeholder."""
    return not isinstance(v, str) or not v.strip() or is_placeholder(v.strip())


def clean(s):
    """A sentence as the report prints it: whitespace runs are one space, and every other character
    stays as the source wrote it (a full-width bracket stays full-width). A name inside the sentence
    goes through show() first, so that its own spacing is not lost here."""
    return kh.squash(str(s)).replace("\n", " ")


def hidden(s, i):
    """True for a character a screen hides or a copy loses: a space at an end or next to another one,
    any space that is not the plain one (full-width, no-break, a tab, a line break), and a character
    with no width or shape of its own (a zero-width space, a control)."""
    ch = s[i]
    if ch == " ":
        return i in (0, len(s) - 1) or s[i - 1].isspace() or s[i + 1].isspace()
    return ch.isspace() or unicodedata.category(ch) in ("Cf", "Cc")


def odd_spacing(name):
    s = str(name)
    return any(hidden(s, i) for i in range(len(s)))


def show(name):
    """A tab's name, a header or a status as the report prints it: as the source wrote it. A name with
    a character that is easy to miss is printed as the JSON string that spells it out, quotes included.
    Pasted into the config as it stands, it is the source's name again: json.loads(show(x)) == x."""
    s = str(name)
    if not odd_spacing(s):
        return s
    return '"%s"' % "".join(("\\u%04x" % ord(ch)) if hidden(s, i) else json.dumps(ch, ensure_ascii=False)[1:-1] for i, ch in enumerate(s))


SPELLED = " (written as a JSON string, because its spacing is easy to miss: paste it as it stands, quotes included)"
SPELLED_LIST = " A name in quotes is written as a JSON string, because its spacing is easy to miss: paste it as it stands, quotes included."


def tick(name):
    """A name in backticks, for a sentence of the report."""
    return "`%s`%s" % (show(name), SPELLED if odd_spacing(name) else "")


def brief_name(name):
    """A name for a list of names in the mail."""
    return show(name) + (" (a JSON string)" if odd_spacing(name) else "")


def fold(s):
    """A file's name for a loose comparison: compatibility forms folded too. Only for telling whether
    two names are the same file's name, never for print."""
    return kh.norm_text(str(s)).replace("\n", " ")


def tz_of(config):
    name = config.get("timezone") or "Asia/Taipei"
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        if name == "Asia/Taipei":           # no tz database: Taiwan has no DST
            return dt.timezone(dt.timedelta(hours=8))
        raise SystemExit("config: cannot load timezone %r" % name)


def now_in(config, at=None):
    tz = tz_of(config)
    if at:
        n = dt.datetime.fromisoformat(at)
        return n.replace(tzinfo=tz) if n.tzinfo is None else n.astimezone(tz)
    return dt.datetime.now(tz)


def week_of(d):
    y, w, _ = d.isocalendar()
    return "%d-W%02d" % (y, w)


def week_monday(week):
    m = re.fullmatch(r"(\d{4})-W(\d{2})", week or "")
    if not m:
        raise ValueError("not an ISO week: %r" % week)
    return dt.date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)


# ── when is the check due ───────────────────────────────────────────────────
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def schedule(config):
    due = (config.get("knowledge_check") or {}).get("due") or {}
    day = str(due.get("weekday") or "Fri")[:3].lower()
    if day not in DAYS:
        raise SystemExit("config: knowledge_check.due.weekday %r is not a weekday" % due.get("weekday"))
    hh, mm = [int(x) for x in str(due.get("time") or "16:00").split(":")[:2]]
    return DAYS.index(day), hh, mm, float(due.get("catch_up_hours", 65))


def check_week(now, config):
    """(week, due moment, state). state: open (inside the window) · early · closed."""
    wd, hh, mm, catch = schedule(config)
    monday = (now - dt.timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    this_due = monday + dt.timedelta(days=wd, hours=hh, minutes=mm)
    prev_due = this_due - dt.timedelta(days=7)
    window = dt.timedelta(hours=catch)
    if now >= this_due:
        return week_of(this_due.date()), this_due, ("open" if now < this_due + window else "closed")
    if now < prev_due + window:
        return week_of(prev_due.date()), prev_due, "open"
    return week_of(this_due.date()), this_due, "early"


def due_answer(config, state_dir, at=None, force=False):
    now = now_in(config, at)
    week, due, state = check_week(now, config)
    if force:
        return "start|%s|forced by hand (%s)" % (week, state)
    if os.path.exists(os.path.join(state_dir, week + ".done")):
        return "none|%s|done" % week
    if os.path.exists(os.path.join(state_dir, week + ".gaveup")):
        return "none|%s|gave up" % week
    if state == "open":
        return "start|%s|due since %s" % (week, due.strftime("%a %H:%M %Z"))
    if state == "early":
        return "none|%s|not due before %s" % (week, due.strftime("%a %H:%M %Z"))
    return "none|%s|the catch-up window closed" % week


# ── what the config points at ───────────────────────────────────────────────
# The containers whose keys are the config's own, and what an entry written as a bare id is.
OPEN_SETS = {"plan_docs": "doc", "livestream_upstream_folders": "folder"}


def walk_sources(config, off=None):
    """Every Drive source the config names: {key, id, kind, title, tabs{label: name}, raw}.
    A source whose id is the word `none` is switched off for the period (SKB-173): it is left out,
    so nothing is planned or judged for it, and its key is added to `off` when a list is given."""
    out = []

    def switched_off(key):
        if off is not None:
            off.append(key)

    def visit(key, val, parent_kind):
        if note_key(key.split(".")[-1]):
            return
        if isinstance(val, str):
            if parent_kind and is_none(val):
                switched_off(key)
            elif parent_kind:               # a bare id under a container, e.g. plan_docs
                out.append({"key": key, "id": val, "kind": parent_kind, "title": None, "tabs": {}, "raw": {}})
            return
        if not isinstance(val, dict):
            return
        if isinstance(val.get("id"), str):
            if is_none(val["id"]):
                switched_off(key)
                return
            kind = val.get("type") or parent_kind or ("folder" if key.endswith("_folder") else None)
            tabs = {}
            for k in ("tab", "authoritative_tab"):
                if isinstance(val.get(k), str):
                    tabs[k] = val[k]
            for k, v in sorted((val.get("tabs") or {}).items()):
                if isinstance(v, str) and not note_key(k):
                    tabs["tabs." + k] = v
            out.append({"key": key, "id": val["id"], "kind": kind, "title": val.get("title"), "tabs": tabs, "raw": val})
            return
        child_kind = OPEN_SETS.get(key.split(".")[-1])
        for k, v in sorted(val.items()):
            if isinstance(v, dict) or child_kind:
                visit(key + "." + k, v, child_kind)

    for k, v in sorted((config.get("sources") or {}).items()):
        visit(k, v, None)
    return out


ANCHOR_KINDS = ("pin", "also", "watch", "tab", "list")
ANCHORS_START, ANCHORS_END = "<!-- anchors:start -->", "<!-- anchors:end -->"


def parse_anchors(md):
    """The machine-read table in knowledge-check.md, between its two marker lines:
    | kind | source key | `text` … | `file` … |"""
    rows = []
    a, b = md.find(ANCHORS_START), md.find(ANCHORS_END)
    if a < 0 or b < a:
        return rows
    for line in md[a:b].splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or cells[0].strip("` ") not in ANCHOR_KINDS:
            continue
        rows.append({"kind": cells[0].strip("` "), "key": cells[1].strip("` "),
                     "texts": re.findall(r"`([^`]+)`", cells[2]), "files": re.findall(r"`([^`]+)`", cells[3])})
    return rows


def anchors_for(anchors, key, kinds):
    out = []
    for a in anchors:
        if a["kind"] not in kinds:
            continue
        if a["key"] == key:
            out.append(a)
        elif a["key"].endswith(".*") and key.startswith(a["key"][:-1]) and not key.endswith("_archived"):
            out.append(a)
    return out


def texts_of(anchors, key, kinds):
    return [t for a in anchors_for(anchors, key, kinds) for t in a["texts"]]


CFG_REF = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")


def resolve_anchors(anchors, config):
    """The table with every `{{config.key}}` text replaced by the config's own value (SKB-173): the
    headings one period pins live in the config, under `period.blocks`, and not in the skill.
    Returns (rows, unresolved keys).

    A value of `none` switches that text off. A key the config does not hold, or holds as anything but
    filled text, is unresolved: its text is left out and the key is returned, for the judge to report.
    A space before or after a heading is dropped here, so the Doc is judged against the heading meant;
    CFG_PERIOD reports the space itself.
    A row whose texts all came from the config and came to nothing is left out whole, so no read is
    planned for it. Each row keeps `from`: {text: the config key it came from}."""
    out, unresolved = [], []
    for a in anchors:
        texts, origin, asked = [], {}, 0
        for t in a["texts"]:
            m = CFG_REF.fullmatch(t)
            if not m:
                texts.append(t)
                continue
            asked += 1
            v = rrp.lookup(config, m.group(1))
            if is_none(v):
                continue
            if unset(v):
                unresolved.append(m.group(1))
                continue
            texts.append(v.strip())
            origin[v.strip()] = m.group(1)
        if asked and not texts:
            continue
        row = dict(a, texts=texts)
        row["from"] = origin
        out.append(row)
    return out, sorted(set(unresolved))


def anchors_of(skill_dir, config):
    """The pinned-block table of a skill folder, read for one config."""
    return resolve_anchors(parse_anchors(read(os.path.join(skill_dir, "references", "knowledge-check.md"))), config)[0]


# ── the plan ────────────────────────────────────────────────────────────────
def max_rows_of(s, default):
    """How far down a tab the check reads: `max_rows` on the source, a whole number of rows."""
    top = s["raw"].get("max_rows")
    if top is None:
        return default
    if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= 5000:
        raise ValueError("sources.%s.max_rows must be a whole number from 1 to 5000" % s["key"])
    return top


def build_calls(config, anchors):
    """The read calls for this config, always in the same order."""
    acct = config.get("google_account") or ""
    kc = config.get("knowledge_check") or {}
    calls, seen = [], set()

    def add(probe, source, tool, args, part=None, past=False):
        sig = (tool, json.dumps(args, sort_keys=True, ensure_ascii=False))
        if sig in seen:
            return
        seen.add(sig)
        c = {"id": "c%02d" % (len(calls) + 1), "probe": probe, "source": source, "tool": tool, "args": args}
        if part is not None:
            c["part"] = part
        if past:
            c["past"] = True
        calls.append(c)

    def add_rows(probe, s, tab, top):
        """One tab, ROW_CHUNK rows a call up to row `top`, then one look past it: rows there mean the
        tab is longer than the check reads, and only that look can tell a full tab from a longer one."""
        starts = list(range(1, top + 1, ROW_CHUNK))
        for i, a in enumerate(starts):
            rng = "'%s'!A%d:Z%d" % (tab, a, min(a + ROW_CHUNK - 1, top))
            add(probe, s["key"], T_ROWS, {"spreadsheet_id": s["id"], "range_name": rng, "user_google_email": acct}, part=i)
        rng = "'%s'!A%d:Z%d" % (tab, top + 1, top + ROW_CHUNK)
        add(probe, s["key"], T_ROWS, {"spreadsheet_id": s["id"], "range_name": rng, "user_google_email": acct}, part=len(starts), past=True)

    srcs = walk_sources(config)
    for s in srcs:
        add("meta", s["key"], T_META, {"file_id": s["id"], "user_google_email": acct})
    for s in srcs:
        if s["kind"] == "sheet":
            add("tabs", s["key"], T_SHEET, {"spreadsheet_id": s["id"], "user_google_email": acct})
    for s in srcs:
        if s["kind"] == "doc" and (s["tabs"] or anchors_for(anchors, s["key"], ("tab",))):
            add("doctabs", s["key"], T_DOCTABS, {"document_id": s["id"], "user_google_email": acct})
    for s in srcs:
        if s["kind"] == "doc" and anchors_for(anchors, s["key"], ("pin", "watch")):
            add("doc", s["key"], T_DOC, {"document_id": s["id"], "include_comments": False, "user_google_email": acct})
    for s in srcs:
        if s["kind"] == "folder" and anchors_for(anchors, s["key"], ("list",)):
            add("folder", s["key"], T_FOLDER, {"folder_id": s["id"], "page_size": FOLDER_PAGE, "user_google_email": acct})
    for s in srcs:
        if s["key"] == "main_tracker" and s["tabs"].get("tab"):
            add_rows("tracker", s, s["tabs"]["tab"], max_rows_of(s, 200))
        if s["key"] == "okr_kpi_tracker" and s["tabs"].get("tabs.kpi_dashboard"):
            add_rows("kpi", s, s["tabs"]["tabs.kpi_dashboard"], max_rows_of(s, ROW_CHUNK))
    if kc.get("atlas", True):
        add("atlas", "atlas", T_ATLAS, {"max_chars": 60000})
    trigger = (config.get("routine") or {}).get("trigger_id")
    if not is_placeholder(trigger):
        add("routine", "routine", kh.T_ROUTINE, {"action": "get", "trigger_id": trigger})
    return calls


def settings_for(hooks):
    """The session's hooks. Claude Code blocks a call only when its PreToolUse hook ends with 2, and
    lets it go on when the hook ends any other way. So the guard's command turns every other ending
    (no Python, no file, a crash, its own alarm) into 2."""
    def h(mode, tail=""):
        return [{"type": "command", "command": '"%s" "%s" %s%s' % (sys.executable, hooks, mode, tail), "timeout": 30}]
    m = "mcp__.*|RemoteTrigger"
    return {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": h("guard", " || exit 2")}],
                      "PostToolUse": [{"matcher": m, "hooks": h("capture")}],
                      "PostToolUseFailure": [{"matcher": m, "hooks": h("capture")}]}}


def last_week(config, at=None):
    """The ISO week before the one `at` (or now) falls in, on the config's clock."""
    return week_of((now_in(config, at) - dt.timedelta(days=7)).date())


def log_row_number(config, week):
    epoch = (config.get("knowledge_check") or {}).get("epoch_week")
    if is_placeholder(epoch):
        raise ValueError("knowledge_check.epoch_week is not set in the config: it fixes every week's row in the `%s` tab" % LOG_TAB)
    k = (week_monday(week) - week_monday(epoch)).days // 7
    if k < 0:
        raise ValueError("week %s is before knowledge_check.epoch_week %s" % (week, epoch))
    return 2 + k


def make_plan(config_path, state_dir, run_dir, week, deliver, attempt=1, at=None, accepted=None, skill_dir=None, rehearse=False):
    config = load_json(config_path)
    skill_dir = skill_dir or os.path.dirname(HERE)
    calls = build_calls(config, anchors_of(skill_dir, config))
    if deliver:
        log_id = ((config.get("sources") or {}).get("move_log") or {}).get("id")
        if is_placeholder(log_id) or is_none(log_id):
            raise ValueError("sources.move_log.id is not set in the config: the check logs its row there")
        log_row_number(config, week)
    py = 'python3 "%s"' % os.path.join(HERE, "knowledge_check.py")
    bash = ['%s compare --run "%s" --session' % (py, run_dir)]
    if deliver:
        bash.append('%s receipt --run "%s"' % (py, run_dir))
    # The session's own allow list names the tool loader and nothing else. A planned call runs because
    # the guard says so, call by call; when the guard cannot run, `dontAsk` denies the call.
    return {"version": 1, "week": week, "deliver": bool(deliver), "rehearse": bool(deliver and rehearse), "attempt": attempt, "at": at,
            "config_path": config_path, "accepted_path": accepted or expand(default_accepted()),
            "state_dir": state_dir, "skill_dir": skill_dir, "run_dir": run_dir,
            "calls": calls, "bash": bash, "allowed_tools": list(kh.ALWAYS)}


REPLY_DAYS = 15     # `learn` searches Sent 14 days back for replies; a day more for the time zones


def prune_runs(state_dir, keep, spare, now=None):
    """Run folders hold the text of private documents: only the newest few stay on disk. A run that sent its
    mail stays while a reply to that mail can still come, since a reply is read against that run's numbers."""
    runs = os.path.join(state_dir, "runs")
    names = sorted(n for n in os.listdir(runs) if os.path.isdir(os.path.join(runs, n))) if os.path.isdir(runs) else []
    now = (now or dt.datetime.now(dt.timezone.utc)).timestamp()
    for n in names[:-keep] if keep > 0 else names:
        path = os.path.join(runs, n)
        if os.path.abspath(path) == os.path.abspath(spare):
            continue
        sent = os.path.join(path, "mail.sent")
        if os.path.exists(sent) and now - os.path.getmtime(sent) < REPLY_DAYS * 86400:
            continue
        shutil.rmtree(path, ignore_errors=True)


def prompt_text(plan):
    lines = [
        "You are the hands of an unattended check (zynkr-gm learn, week %s). A script is the judge; you only make the calls it lists, exactly as written." % plan["week"],
        "A hook saves every result and refuses any call that is not on the list. So: do not read, summarise or act on what a call returns; do not try another way when a call is refused or fails, go on to the next one; ask nothing.",
        "",
        "STEP 1. Make these %d calls, each once, with exactly these arguments. Order does not matter and several at a time is fine." % len(plan["calls"]),
    ]
    for i, c in enumerate(plan["calls"], 1):
        lines.append("%d. %s %s" % (i, c["tool"], json.dumps(c["args"], ensure_ascii=False)))
    lines += ["",
              "STEP 2. Run exactly this command, then do what its output says and nothing more:",
              plan["bash"][0],
              "",
              "STEP 3. End your answer with the last line that command, or the command it names, printed."]
    return "\n".join(lines)


# ── reading what the hook saved ─────────────────────────────────────────────
def gw_text(resp):
    """The text of a google-workspace result as saved: JSON text {"result": …}, blocks, or text."""
    if isinstance(resp, str):
        s = resp.strip()
        if s[:1] in "{[":
            try:
                resp = json.loads(s)
            except ValueError:
                return resp
        else:
            return resp
    if isinstance(resp, list):
        return "\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in resp)
    if isinstance(resp, dict):
        for k in ("result", "text", "content"):
            if isinstance(resp.get(k), str):
                return resp[k]
            if isinstance(resp.get(k), list):
                return gw_text(resp[k])
    raise ValueError("no text in the saved result")


def json_obj(resp):
    obj = json.loads(resp) if isinstance(resp, str) else resp
    if not isinstance(obj, dict):
        raise ValueError("not a JSON object")
    return obj


def parse_meta(text):
    got = {}
    for line in text.splitlines():
        m = re.match(r"^(File|Type|Modified|Trashed): ?(.*)$", line)
        if m and m.group(1) not in got:
            got[m.group(1)] = m.group(2).strip()
    if "File" not in got or "Type" not in got:
        raise ValueError("no File / Type line")
    return {"name": got["File"], "mime": got["Type"], "trashed": got.get("Trashed", "").lower() == "true",
            "modified": got.get("Modified", "")}


def parse_sheet_info(text):
    tabs = re.findall(r'^\s*- "(.*)" \(ID: \d+\)', text, re.M)
    if not text.startswith("Spreadsheet:") or not tabs:
        raise ValueError("no tab list")
    return tabs


def parse_doc_tabs(text):
    i = text.find("{")
    if i < 0:
        raise ValueError("no structure in the result")
    obj, _ = json.JSONDecoder().raw_decode(text[i:])
    names = []

    def walk(tabs):
        for t in tabs or []:
            if isinstance(t, dict):
                if t.get("title"):
                    names.append(t["title"])
                walk(t.get("child_tabs") or t.get("children"))

    if not isinstance(obj.get("tabs"), list):
        raise ValueError("no tabs in the result")
    walk(obj["tabs"])
    return names


ITEM = re.compile(r'^- Name: "(.*)" \(ID: ([\w-]+), Type: ([^,)]+)', re.M)


EMPTY_FOLDER = ("the folder's listing came back empty, and Drive can hand back an empty first page. "
                "If the folder really is empty, take it out of the config")


def parse_folder(text):
    """A watched folder's items. An empty listing is not read as an empty folder: the config watches a
    folder because it holds things, and Drive may answer with an empty page and a token for the rest."""
    if re.match(r"No (items|files) found", text):
        raise ValueError(EMPTY_FOLDER)
    m = re.match(r"Found (\d+) items? in folder", text)
    if not m:
        raise ValueError("not a folder listing")
    items = [{"name": a, "id": b, "mime": c} for a, b, c in ITEM.findall(text)]
    if len(items) != int(m.group(1)):
        raise ValueError("the listing says %s items and %d were read" % (m.group(1), len(items)))
    # Drive may hand back a short page with a token for the rest; the tool prints it as `nextPageToken: …`
    if len(items) >= FOLDER_PAGE or re.search(r"next_?page_?token|page[_ ]token", text, re.I):
        raise ValueError("the folder's listing came in pages and only the first was read")
    if not items:
        raise ValueError(EMPTY_FOLDER)
    return items


ROW = re.compile(r"^Row\s+\d+: (\[.*\])\s*$")


def parse_rows(text):
    """read_sheet_values text → rows of strings. Raises when the tool cut the read, or when the rows
    read are not as many as the tool says it returned: a row this cannot read is not a row left out."""
    if re.match(r"No data found", text):
        return []
    said = re.match(r"Successfully read (\d+) rows", text)
    if not said:
        raise ValueError("not a sheet read")
    if re.search(r"^\.\.\. and \d+ more rows", text, re.M):
        raise ValueError("the tool cut the read at %d rows" % ROW_CHUNK)
    rows = []
    for line in text.split("\n")[1:]:
        m = ROW.match(line)
        if m:
            rows.append([str(c) for c in ast.literal_eval(m.group(1))])
    if len(rows) != int(said.group(1)):
        raise ValueError("the read says %s rows and %d were read" % (said.group(1), len(rows)))
    return rows


HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


def clean_md(s):
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = html.unescape(re.sub(r"\\([^\w\s])", r"\1", s))
    return " ".join(s.replace("*", "").replace("`", "").split())


def headings(md):
    out = []
    for line in md.split("\n"):
        m = HEADING.match(line)
        if m:
            out.append((len(m.group(1)), clean_md(m.group(2))))
    return out


DATE = re.compile(r"(?<!\d)(20\d\d)-(\d\d)-(\d\d)(?!\d)")


def date_in(s):
    m = DATE.search(s or "")
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
    except ValueError:
        return None


def period_in(s):
    """(year, half) a text names — 'H2 2026', '2027 H1' — or None."""
    m = re.search(r"(?<![A-Za-z0-9])H([12])\s*(20\d\d)(?!\d)", s or "")
    if m:
        return int(m.group(2)), int(m.group(1))
    m = re.search(r"(?<!\d)(20\d\d)\s*H([12])(?![A-Za-z0-9])", s or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def extract_block(md, marker):
    """The block a marker names: a heading's section, or a list item with its nested lines.
    A marker may also sit in a contents line, so the fullest match is the block."""
    lines, best = md.split("\n"), None
    for i, line in enumerate(lines):
        if marker not in line and marker not in clean_md(line):
            continue
        m = HEADING.match(line)
        j = i + 1
        if m:
            while j < len(lines):
                m2 = HEADING.match(lines[j])
                if m2 and len(m2.group(1)) <= len(m.group(1)):
                    break
                j += 1
        else:
            indent = len(line) - len(line.lstrip(" \t"))
            while j < len(lines):
                if lines[j].strip() and len(lines[j]) - len(lines[j].lstrip(" \t")) <= indent:
                    break
                j += 1
        block = "\n".join(x.rstrip() for x in lines[i:j]).strip()
        if best is None or len(block) > len(best):
            best = block
    return best


def md_table(md, first_header):
    """Rows (lists of cells) of the markdown table whose header starts with `first_header`."""
    rows, inside = [], False
    for line in md.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("|") else None
        if cells and not inside:
            inside = cells[0] == first_header
            continue
        if inside:
            if cells is None:
                break
            if not set("".join(cells)) <= set("-: "):
                rows.append(cells)
    return rows


KPI_RANGE_MAX = 20   # a wider range in one `Tracker #` cell is a slip, not a plan


def metric_key(metric):
    """The key of a KPI row that has no tracker number: its whole metric, with case, width and
    punctuation folded, in any script (SKB-153.14). The first Latin word alone gave a Chinese-only
    metric no key, and two metrics that shared a first word the same one."""
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", str(metric or "")).casefold())
    return "metric:" + " ".join(words) if words else None


def kpi_rows(pairs):
    """{key: the name the report prints} for (`Tracker #` cell, Metric cell) pairs.

    A cell's tracker numbers are read exactly as the brief's kpi_locate reads them (every number
    written in the cell, a range such as 2.01–2.03 within one major, full-width forms as ASCII), with
    one difference: a range wider than KPI_RANGE_MAX, or whose ends differ in width, gives its two ends
    only. A slip such as 2.01–2.30 then shows as one new number instead of inventing the ones between
    and hiding a row that went. A row with no number is keyed by its whole metric."""
    out = {}
    for tracker, metric in pairs:
        nums = kl.expand_ids(tracker or "", max_span=KPI_RANGE_MAX)
        if nums:
            for n in nums:
                out.setdefault(n, n)
            continue
        key = metric_key(metric)
        if key:
            out.setdefault(key, "%s (a row with no tracker number)" % clean(metric))
    return out


def kpi_keys(pairs):
    """The keys alone: see kpi_rows."""
    return set(kpi_rows(pairs))


# One or more notes in brackets, and nothing else: `(floor 9)`, `[basis 2] (monthly)`. A bracket inside its own kind is no note.
NOTES_ONLY = re.compile(r"(?:\s*(?:\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\}|【[^【】]*】|〔[^〔〕]*〕))+\s*")


def note_follows(metric, n):
    """True when all that follows a metric's first n words is one or more notes in brackets: the way a
    unit, a basis or a floor is written after a name. Full-width brackets count, and a closing bracket
    of the name itself (`Runway (months) (floor 6)`) is stepped over. A cell that goes on in words after
    its note (`Revenue (recurring) growth rate`) names another metric."""
    text = unicodedata.normalize("NFKC", str(metric or ""))
    ends = [m.end() for m in re.finditer(r"[^\W_]+", text)]
    return len(ends) > n > 0 and bool(NOTES_ONLY.fullmatch(text[ends[n - 1]:].lstrip(" \t)]}】〕")))


def pair_metrics(mapped, live, written):
    """{dashboard key: the map's key} for rows with no tracker number that the two name differently.
    `written` is {dashboard key: its Metric cell as the sheet writes it}.

    The map names such a metric by its name. On the sheet the owner writes a unit, a basis or a floor
    in brackets after the name and edits that note freely, and the note may hold a figure the skill must
    not print. So a dashboard row whose metric is a mapped metric's whole name and then bracketed notes
    alone is that mapped row, when it is the only unmatched row written so and no other mapped name
    claims it. A row that goes on in plain words, after the name or after a note (`Runway months of
    payroll cover`, `Revenue (recurring) growth rate`), is another metric, and anything less certain
    stays two findings. Two metrics that share a first word stay apart."""
    words = lambda k: k[len("metric:"):].split()  # noqa: E731
    free = [k for k in live if k.startswith("metric:") and k not in mapped]
    claims = {}
    for m in (k for k in mapped if k.startswith("metric:") and k not in live):
        size = len(words(m))
        hits = [k for k in free if words(k)[:size] == words(m) and note_follows(written.get(k), size)]
        if len(hits) == 1:
            claims.setdefault(hits[0], []).append(m)
    return {k: ms[0] for k, ms in claims.items() if len(ms) == 1}


SLUG = r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+"


def seed_names(md):
    """Skill names in the seed table's instrument column: (certain, likely, wildcards)."""
    ticked, bare, wild = set(), set(), set()
    for cells in md_table(md, "LOB"):
        if len(cells) < 3:
            continue
        cell = cells[2]
        wild.update(re.findall(r"(?<![\w-])([a-z][a-z0-9-]*)-\*", cell))
        cell = re.sub(r"[a-z][a-z0-9-]*-\*", " ", cell)
        ticked.update(re.findall(r"`(%s)`" % SLUG, cell))
        ticked.update(re.findall(r"\*\*(%s)\*\*" % SLUG, cell))
        bare.update(re.findall(r"(?<![\w`*-])(%s)(?![\w`*-])" % SLUG, cell))
    return ticked, bare - ticked, wild


def short_err(err):
    s = re.sub(r"https?://\S+", "<url>", str(err or ""))
    m = re.search(r"HttpError (\d{3})", s)
    q = re.search(r'returned "([^"]{1,120})"', s)
    if m:
        return "%s%s" % (m.group(1), (" " + q.group(1)) if q else "")
    return " ".join(s.split())[:140]


def is_permanent(err):
    """True when Google itself says the source is gone or closed to this account: a 404, or a 403
    whose own message is about access to the file. Any other 403 (a rate limit, a daily limit, a
    quota, an API that is switched off, a missing scope) says nothing about the source, so that read
    is not checked. Only the status and the message Google returned are read: the tool's own name is
    in every error text (`… in get_drive_file_permissions: …`), so a word such as `permission`
    outside that message says nothing."""
    s = str(err or "")
    m = re.search(r"HttpError (\d{3})", s)
    if not m:
        return False
    if m.group(1) == "404":
        return True
    said = re.search(r'returned "([^"]*)"', s)
    return (m.group(1) == "403" and bool(said) and bool(re.search(r"permission|forbidden|not authori[sz]ed|access denied", said.group(1), re.I))
            and not re.search(r"limit|quota|scope", said.group(1), re.I))


def past_the_grid(err):
    """Sheets refuses a range that starts below the sheet's last row. That says where the tab ends."""
    return bool(re.search(r"exceeds grid limits", str(err or ""), re.I))


def year_hint(name, horizon):
    years = sorted({int(y) for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", name or "")})
    late = [y for y in years if y > horizon]
    return " It names %s, later than the period the config is set for." % late[-1] if late else ""


# ── the routine prompt against a fresh render ───────────────────────────────
SENTINELS = {"today": ("@@KC-DATE@@", r"\d{4}-\d{2}-\d{2}"), "today_tpe": ("@@KC-DATE@@", r"\d{4}-\d{2}-\d{2}"),
             "now_tpe": ("@@KC-NOW@@", r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}\+08:00"), "iso_week": ("@@KC-WEEK@@", r"\d{4}-W\d{2}")}


def line_pattern(s):
    p = re.escape(s)
    for token, rx in set(SENTINELS.values()):
        p = p.replace(re.escape(token), rx)
    return p


def prompt_diff(template, config, live):
    """(same?, {changed, first, step, want, got} when they differ, missing placeholders). Render dates are free
    to differ. `first` counts from 1; `step` is the prompt's own heading above it, None for the opening."""
    builtin_free = {k: v for k, v in config.items() if k not in SENTINELS}
    text, missing = rrp.render(template, builtin_free, extra={k: v[0] for k, v in SENTINELS.items()})
    if missing:
        return None, None, missing
    want, got = text.rstrip().split("\n"), (live or "").replace("\r\n", "\n").rstrip().split("\n")
    fixed = [got[i] if i < len(got) and re.fullmatch(line_pattern(w), got[i]) else w for i, w in enumerate(want)]
    if fixed == got:
        return True, None, []
    first = next((i for i in range(min(len(fixed), len(got))) if fixed[i] != got[i]), min(len(fixed), len(got)))
    step = next((want[i] for i in range(min(first, len(want) - 1), -1, -1) if want[i].startswith("===")), None)
    return False, {"changed": sum(1 for d in difflib.ndiff(fixed, got) if d[:1] in "+-"), "first": first + 1,
                   "step": step.strip("= ").strip() if step else None, "want": len(want), "got": len(got)}, []


def compare_prompt(template, config, live):
    """(same?, detail, missing placeholders): prompt_diff, its difference in the report's words."""
    same, d, missing = prompt_diff(template, config, live)
    if not d:
        return same, "", missing
    return same, "%d line(s) differ, the first at line %d, under `%s` (a fresh render has %d lines, the routine %d)" % (
        d["changed"], d["first"], d["step"] or "the opening", d["want"], d["got"]), missing


# ── the checks ──────────────────────────────────────────────────────────────
class Run:
    def __init__(self, run_dir):
        self.dir = run_dir
        self.plan = load_json(os.path.join(run_dir, "plan.json"))
        self.config = load_json(self.plan["config_path"])
        self.skill = self.plan["skill_dir"]
        self.anchors, self.unresolved = resolve_anchors(parse_anchors(self.ref("knowledge-check.md")), self.config)
        self.off = []                         # sources the config switches off with the word `none`
        self.sources = walk_sources(self.config, self.off)
        self.period = self.config.get("period") if isinstance(self.config.get("period"), dict) else {}
        self.stale_notes = set()              # notes files written for another period (check_notes)
        self.findings, self.unverified, self.bad_sources = [], [], set()
        self.now = now_in(self.config, self.plan.get("at"))
        self.noted = {}
        try:
            for line in read(os.path.join(run_dir, "capture.log")).splitlines():
                p = line.split()
                if len(p) >= 3:
                    self.noted[p[0]] = p[2]
        except OSError:
            pass

    def ref(self, name):
        return read(os.path.join(self.skill, "references", name))

    def src(self, key):
        return next((s for s in self.sources if s["key"] == key), None)

    def calls(self, probe, source=None):
        return [c for c in self.plan["calls"] if c["probe"] == probe and (source is None or c["source"] == source)]

    def call_of(self, probe, s):
        """The planned call that reads source `s` for `probe`. Two keys may point at one file: they share the call."""
        return next((c for c in self.plan["calls"] if c["probe"] == probe and s["id"] in c["args"].values()), None)

    def state(self, call):
        """('ok', response) · ('fail', error) · ('missing', why)"""
        path = os.path.join(self.dir, "results", call["id"] + ".json")
        if not os.path.exists(path):
            return "missing", "the call was not made, or its result was not saved"
        try:
            saved = load_json(path)
        except ValueError:
            return "missing", "the saved result cannot be read"
        text = kh.canonical(saved.get("response")) if saved.get("ok") else str(saved.get("error"))
        if self.noted.get(call["id"]) != kh.sha(text):
            return "missing", "the saved result does not match what the hook noted"
        return ("ok", saved.get("response")) if saved.get("ok") else ("fail", saved.get("error") or "")

    def skip(self, call, why):
        if any(u["call"] == call["id"] for u in self.unverified):
            return
        self.unverified.append({"call": call["id"], "probe": call["probe"], "source": call["source"], "why": clean(why)[:200]})

    def parsed(self, call, parser, text=True):
        """The parsed result of a call, or None after noting why it could not be checked."""
        st, val = self.state(call)
        if st == "missing":
            self.skip(call, val)
            return None
        if st == "fail":
            if not (is_permanent(val) and call["source"] in self.bad_sources):
                self.skip(call, "the read failed: " + short_err(val))
            return None
        try:
            return parser(gw_text(val) if text else val)
        except (ValueError, SyntaxError, KeyError, TypeError) as e:
            self.skip(call, "the result has an unexpected shape: %s" % e)
            return None

    def add(self, code, source, subject, text, fix, live=None, group=None, short=None, watch=False, data=None):
        """One finding. `data` holds the values its card in the mail prints (check_mail.py), so the mail
        never parses the English text; the source's file name goes in as `label`."""
        d = dict(data or {})
        s = self.src(source)
        name = (s.get("live_name") or s.get("title")) if s else None
        if isinstance(name, str) and name.strip() and not is_placeholder(name):
            d.setdefault("label", clean(name))
        self.findings.append({"code": code, "class": CODES[code], "key": "%s:%s:%s" % (code, source, subject),
                              "source": source, "subject": subject, "text": clean(text), "fix": clean(fix),
                              "sig": kh.sha(str(subject if live is None else live))[:16], "status": "drift",
                              "group": clean(group) if group else None, "short": clean(short) if short else None,
                              "watch": bool(watch), "data": d})


def check_sources(r):
    for s in r.sources:
        call = r.call_of("meta", s)
        if not call:
            continue
        st, val = r.state(call)
        name = "`sources.%s`" % s["key"]
        if st == "fail" and is_permanent(val):
            r.bad_sources.add(s["key"])
            r.add("SRC_UNREADABLE", s["key"], "", "%s cannot be read (%s)." % (name, short_err(val)),
                  "Point `sources.%s.id` in %s at the live file. If the skill no longer reads it, remove the key." % (s["key"], CONFIG_FILE),
                  data={"err": short_err(val)})
            continue
        meta = r.parsed(call, parse_meta)
        if meta is None:
            continue
        s["live_name"] = meta["name"]
        if meta["trashed"]:
            r.add("SRC_TRASHED", s["key"], "", "%s is in the Drive bin: `%s`." % (name, meta["name"]),
                  "Restore it, or point `sources.%s.id` at what replaced it. Drive empties the bin after 30 days." % s["key"])
        kind = MIME_KIND.get(meta["mime"])
        if s["kind"] and kind != s["kind"]:
            r.add("SRC_TYPE", s["key"], "", "%s is a %s (`%s`); the config says %s." % (name, kind or "file of another kind", meta["mime"], s["kind"]),
                  "Check that `sources.%s.id` is the file you mean. The skill reads it as a %s." % (s["key"], s["kind"]),
                  data={"is": kind, "want": s["kind"]})
        if not is_placeholder(s["title"]) and fold(meta["name"]) != fold(s["title"]):
            r.add("SRC_TITLE", s["key"], "", "%s was renamed: `%s` → `%s`.%s" % (name, s["title"], meta["name"], year_hint(meta["name"], r.horizon)),
                  "If it is still the same file, set `sources.%s.title` to the new name. If the rename marks a new period, the skill may need the new period's file." % s["key"],
                  live=meta["name"], data={"old": s["title"], "new": meta["name"], "later": bool(year_hint(meta["name"], r.horizon))})


def check_tabs(r):
    named_by_id, reported = {}, set()
    for s in r.sources:
        names = named_by_id.setdefault(s["id"], set())
        names.update(s["tabs"].values())
        names.update(texts_of(r.anchors, s["key"], ("tab",)))
        if s["key"] == "move_log":
            names.add(LOG_TAB)
    for s in r.sources:
        probe, parser, what = ("tabs", parse_sheet_info, "Sheet") if s["kind"] == "sheet" else ("doctabs", parse_doc_tabs, "Doc")
        call = r.call_of(probe, s)
        if not call:
            continue
        live = r.parsed(call, parser)
        if live is None:
            continue
        named = dict(s["tabs"])
        for t in texts_of(r.anchors, s["key"], ("tab",)):
            named["skill:" + t] = t
        # A tab's name is compared as it is written: a range read asks for the tab by that exact name.
        live_names, known = set(live), set(named_by_id[s["id"]])
        for label, tab in sorted(named.items()):
            if tab not in live_names:
                where = "the skill's reference files" if label.startswith("skill:") else "`sources.%s.%s`" % (s["key"], label)
                r.add("TAB_MISSING", s["key"], tab, "The %s `sources.%s` has no tab %s, which %s names." % (what, s["key"], tick(tab), where),
                      "If the tab was renamed, put the new name where the old one is named. If it moved to another file, point the source at that file.",
                      data={"where": "skill" if label.startswith("skill:") else "config", "name": show(tab), "odd": odd_spacing(tab)})
        if s["key"] == "move_log":
            r.log_tab = LOG_TAB in live
        for tab in live:
            if tab in known or (s["id"], tab) in reported:
                continue
            reported.add((s["id"], tab))
            r.add("TAB_NEW", s["key"], tab, "The %s `sources.%s` has a tab the skill does not know: %s.%s" % (what, s["key"], tick(tab), year_hint(tab, r.horizon)),
                  "If the brief should read it, name it in the config and the reference files. If not, accept it.",
                  group="Tabs the skill does not know in `sources.%s`" % s["key"], short=brief_name(tab),
                  data={"later": bool(year_hint(tab, r.horizon)), "name": show(tab), "odd": odd_spacing(tab)})


def check_blocks(r):
    for s in r.sources:
        call = r.call_of("doc", s) if s["kind"] == "doc" and anchors_for(r.anchors, s["key"], ("pin", "watch")) else None
        if not call:
            continue
        md = r.parsed(call, lambda t: t)
        if md is None:
            continue
        heads = headings(md)
        pins = texts_of(r.anchors, s["key"], ("pin",))
        known = [t.casefold() for t in pins + texts_of(r.anchors, s["key"], ("also",))]
        # A pin the config names (`period.blocks.…`) is changed there; one typed in the table is a skill change.
        origin = {t: k for a in anchors_for(r.anchors, s["key"], ("pin",)) for t, k in (a.get("from") or {}).items()}
        for pin in pins:
            key = origin.get(pin)
            hit = next((h for h in heads if pin.casefold() in h[1].casefold()), None)
            if not hit and key:
                r.add("BLOCK_MISSING", s["key"], pin, "`sources.%s` has no heading `%s`, the block the brief reads. The config names it in `%s`." % (s["key"], pin, key),
                      "Find what replaced it in the Doc, set `%s` in %s to the new heading (or to `none` when the period has no such block), and re-render the routine." % (key, CONFIG_FILE),
                      data={"key": key})
            elif not hit:
                r.add("BLOCK_MISSING", s["key"], pin, "`sources.%s` has no heading `%s`, the block the brief reads." % (s["key"], pin),
                      "Find what replaced it in the Doc, then change the block's name in the pinned-block table, `source-map.md` and `routine-prompt.tmpl` (a skill change), and re-render the routine.",
                      data={"where": "skill"})
            if not hit:
                continue
            d0, p0 = date_in(hit[1]), period_in(hit[1])
            for lvl, text in heads:
                if lvl > 3 or text == hit[1] or any(k in text.casefold() for k in known):
                    continue
                d1, p1 = date_in(text), period_in(text)
                if (d0 and d1 and d1 > d0) or (p0 and p1 and p1 > p0):
                    r.add("BLOCK_NEWER", s["key"], text[:90], "`sources.%s` has a dated block newer than the one the brief reads (`%s`): `%s`." % (s["key"], pin, text[:90]),
                          ("If the new block replaces the old one, set `%s` in %s to its heading, then re-render the routine. If both stand, accept it." % (key, CONFIG_FILE)) if key else
                          "If the new block replaces the old one, pin it instead (the pinned-block table, `source-map.md`, `routine-prompt.tmpl`), then re-render the routine. If both stand, add it to the table as `also`, or accept it.",
                          group="Dated blocks in `sources.%s` newer than the pinned `%s`" % (s["key"], pin), short=text[:90],
                          data={"pin": pin, "key": key})
        for marker in texts_of(r.anchors, s["key"], ("watch",)):
            block = extract_block(md, marker)
            if block is None:
                r.add("BLOCK_MISSING", s["key"], marker, "`sources.%s` no longer has the block `%s`, which the skill's files copy from." % (s["key"], marker),
                      "Find where that content went, then bring the skill's copy in line (`source-map.md`) and update the pinned-block table.",
                      data={"where": "skill"})
                continue
            version = next((clean(x)[:60] for x in md.split("\n") if x.strip().startswith(("版本", "Version"))), "")
            r.add("BLOCK_CHANGED", s["key"], marker, "`sources.%s` → `%s` (%d lines%s)." % (s["key"], marker, len(block.split("\n")), ", " + version if version else ""),
                  "Read the block against the skill's copy in `source-map.md`. Bring the copy in line if it differs (a skill change), then accept the block as read.",
                  live=kh.sha(block), watch=True, data={"lines": len(block.split("\n"))})


def check_folders(r):
    ids = {s["id"] for s in r.sources}
    names = {fold(n) for s in r.sources for n in (s.get("title"), s.get("live_name")) if n}
    for s in r.sources:
        call = r.call_of("folder", s) if s["kind"] == "folder" and anchors_for(r.anchors, s["key"], ("list",)) else None
        if not call:
            continue
        items = r.parsed(call, parse_folder)
        for it in items or []:
            if it["id"] in ids or fold(it["name"]) in names:
                continue
            kind, hint = MIME_KIND.get(it["mime"], "file"), year_hint(it["name"], r.horizon)
            group = "Items in `sources.%s` that name a later period than the config is set for" if hint else "Items in `sources.%s` the config does not point at"
            r.add("FOLDER_NEW", s["key"], it["id"], "`sources.%s` holds a %s the config does not point at: `%s`.%s" % (s["key"], kind, it["name"], hint),
                  "If the brief should read it, add it to the config under a role key. If not, accept it.",
                  live=it["name"], group=group % s["key"], short=it["name"], data={"later": bool(hint)})


def read_tab(r, probe, source):
    """A tab's rows by their place in the sheet, from every chunk the plan lists; None after noting
    why the tab could not be read whole.

    Sheets leaves a range's empty last rows out, so a chunk that comes back short says nothing about
    the rows below it: every chunk is read, and a short one is filled out. Only two things end a tab:
    a range that starts below the sheet's last row (Sheets refuses it), and the look past `max_rows`
    coming back empty. Rows in that look mean the tab is longer than the check reads."""
    rows = []
    for call in sorted(r.calls(probe, source), key=lambda c: c.get("part", 0)):
        part_no = call.get("part", 0)
        st, val = r.state(call)
        if part_no > 0 and st == "fail" and past_the_grid(val):
            continue                         # below the sheet's last row: nothing is there
        part = r.parsed(call, parse_rows)
        if part is None:
            return None
        if call.get("past"):
            if any(c.strip() for row in part for c in row):
                r.skip(call, "the tab has more rows than `sources.%s.max_rows`: raise it" % source)
                return None
            continue
        rows += [[] for _ in range(part_no * ROW_CHUNK - len(rows))]
        rows += part
    return rows


def check_tracker(r):
    s = r.src("main_tracker")
    if not s or not r.calls("tracker"):
        return
    rows = read_tab(r, "tracker", "main_tracker")
    if rows is None:
        return
    if not rows:
        r.skip(r.calls("tracker")[0], "the tracker tab returned no rows")
        return
    # The brief finds a column by reading the header, so a header is compared with its spacing folded.
    # What is printed is the header as the sheet writes it.
    header = [clean(c) for c in rows[0]]
    want = [clean(c) for c in s["raw"].get("columns") or []]
    col = clean(s["raw"].get("status_column") or "狀態")
    if (want and header[:len(want)] != want) or col not in header:
        r.add("HEADER_CHANGED", s["key"], "", "The tracker's header row changed. It reads: %s.%s" % (
                  " · ".join(show(c) for c in rows[0]), SPELLED_LIST if any(odd_spacing(c) for c in rows[0]) else ""),
              "The brief finds its columns by these names. Put the old names back, or update `sources.main_tracker.columns` and the header list in `routine-prompt.tmpl`, then re-render the routine.",
              live="|".join(header), data={"header": " · ".join(show(c) for c in rows[0])})
    if col not in header:
        return
    i, vocab, seen = header.index(col), s["raw"].get("status_vocab") or [], {}
    for row in rows[1:]:
        v = row[i].strip() if len(row) > i else ""
        if v and v not in vocab:
            seen[v] = seen.get(v, 0) + 1
    for v, n in sorted(seen.items()):
        r.add("STATUS_UNKNOWN", s["key"], v, "%s %s is on %d tracker row(s) and is not in `status_vocab`." % (col, tick(v), n),
              "If it is a typing slip, ask the row's owner to correct the cell. If it is a new status, add it to `status_vocab`, to `KNOWN_STATUSES` in `derive_state.py` and to the routine prompt together.",
              data={"rows": n, "name": show(v), "odd": odd_spacing(v)})


NOTES_FILES = ("source-map.md", "kpi-map.md", "lob-skills-seed.md")
# A period block's two marks, each alone on its line. A mark quoted inside a sentence is prose.
PERIOD_START = re.compile(r"^[ \t]*<!--\s*period:start\s+(\S+?)\s*-->[ \t]*$", re.M)
PERIOD_END = re.compile(r"^[ \t]*<!--\s*period:end\s*-->[ \t]*$", re.M)


def check_notes(r):
    """Period notes written for another period than the config's (SKB-173). One finding a file, and the
    checks that read those notes row by row stand down: item numbers are reused between periods, so a
    row-by-row comparison would match one period's numbers to another's rows."""
    pid = r.period.get("id")
    if unset(pid) or is_none(pid):
        return                               # no period named: CFG_PLACEHOLDER or CFG_PERIOD says so
    pid = pid.strip()                        # a space at an end is CFG_PERIOD's to report, once
    for name in NOTES_FILES:
        try:
            stamps = sorted({x for x in PERIOD_START.findall(r.ref(name)) if x != pid})
        except OSError:
            continue
        if not stamps:
            continue
        r.stale_notes.add(name)
        r.add("MAP_PERIOD", "notes", name, "`%s` holds notes for %s, and the config's period is `%s`. The brief does not use them." % (name, " and ".join("`%s`" % x for x in stamps), pid),
              "Rebuild the file's period block for `%s` once that period's files exist (a skill change). Until then the brief runs from the config and asks owners for what the notes would have told it. Accept this to hear of it again only when the notes or the config's period change." % pid,
              live="%s>%s" % (",".join(stamps), pid), data={"stamps": stamps, "period": pid})


def check_kpi(r):
    s = r.src("okr_kpi_tracker")
    if not s or not r.calls("kpi") or "kpi-map.md" in r.stale_notes:
        return                               # a map of another period is not compared row by row: MAP_PERIOD says so
    rows = read_tab(r, "kpi", "okr_kpi_tracker")
    if rows is None:
        return
    head = next((i for i, row in enumerate(rows) if "Metric" in row and "Tracker #" in row), None)
    if head is None:
        r.skip(r.calls("kpi")[0], "no header row with `Metric` and `Tracker #` on the KPI tab")
        return
    ti, mi = rows[head].index("Tracker #"), rows[head].index("Metric")

    def pairs():
        """A row counts when it has a metric, or a tracker number under a metric cell a merge left blank."""
        for row in rows[head + 1:]:
            tracker, metric = (row[ti] if len(row) > ti else ""), (row[mi] if len(row) > mi else "")
            if metric.strip() or kl.expand_ids(tracker, max_span=KPI_RANGE_MAX):
                yield tracker, metric

    live = kpi_rows(pairs())
    mapped = kpi_rows((c[0], c[1]) for c in md_table(r.ref("kpi-map.md"), "Tracker #") if len(c) > 1)
    written = {metric_key(m): m for t, m in pairs() if not kl.expand_ids(t or "", max_span=KPI_RANGE_MAX)}
    same = pair_metrics(mapped, live, written)   # a row the sheet names with a bracketed note after the map's name
    for k in sorted(set(live) - set(mapped) - set(same)):
        r.add("KPI_UNMAPPED", s["key"], k, "The KPI Dashboard has a row for %s that `kpi-map.md` does not." % live[k],
              "Add the row to `kpi-map.md` with its class and where its Actual comes from (a skill change), or accept it.",
              group="KPI Dashboard rows `kpi-map.md` lacks", short=live[k])
    for k in sorted(set(mapped) - set(live) - set(same.values())):
        r.add("KPI_GONE", s["key"], k, "`kpi-map.md` maps %s, and the KPI Dashboard no longer has that row." % mapped[k],
              "Remove the row from `kpi-map.md` (a skill change), or accept it if the dashboard is the one that is behind.",
              group="`kpi-map.md` rows the KPI Dashboard lacks", short=mapped[k])


def check_seed(r):
    call = next(iter(r.calls("atlas")), None)
    if not call or "lob-skills-seed.md" in r.stale_notes:
        return                               # a seed table of another period is not read row by row: MAP_PERIOD says so
    obj = r.parsed(call, json_obj, text=False)
    if obj is None:
        return
    if obj.get("truncated") or not isinstance(obj.get("artifacts"), list):
        r.skip(call, "Atlas cut the list short")
        return
    slugs = {a.get("slug") for a in obj["artifacts"]} | {a.get("name") for a in obj["artifacts"]}
    slugs.discard(None)
    families = {x.split("-")[0] for x in slugs}
    ticked, bare, wild = seed_names(r.ref("lob-skills-seed.md"))
    gone = {n for n in ticked if n not in slugs} | {n for n in bare if n not in slugs and n.split("-")[0] in families}
    gone |= {w + "-*" for w in wild if not any(x.startswith(w + "-") for x in slugs)}
    for n in sorted(gone):
        r.add("SEED_SKILL_GONE", "atlas", n, "`lob-skills-seed.md` names `%s`, which Atlas does not list." % n,
              "If the skill was renamed or retired, correct the row in `lob-skills-seed.md` (a skill change). If the word is not a skill name, accept it.",
              group="Names in `lob-skills-seed.md` that Atlas does not list", short=n)


def check_routine(r):
    template = r.ref("routine-prompt.tmpl")
    _, _, missing = compare_prompt(template, r.config, "")
    for k in missing:
        r.add("CFG_PLACEHOLDER", "config", k, "The config has no `%s`, which the routine prompt needs. It cannot be rendered." % k,
              "Add `%s` to %s (`references/config.example.json` shows every key and its shape, and `config.README.md` says what each holds)." % (k, CONFIG_FILE))
    for k in r.unresolved:
        if k not in missing:
            r.add("CFG_PLACEHOLDER", "config", k, "The config does not set `%s`, which the pinned-block table reads. The block it would name is not checked." % k,
                  "Set `%s` in %s to the heading the Doc carries for this period, or to `none` when the period has no such block." % (k, CONFIG_FILE))
    # The example's `period` is the list of keys a period has. One the prompt does not use (the brief
    # reads it on a local run only) is named here, or a config without it would pass in silence.
    said = set(missing) | set(r.unresolved)
    quarters = r.period.get("quarters")
    miscounted = isinstance(quarters, list) and len(quarters) != 2     # CFG_PERIOD says so, once
    for k in leaf_paths(json.loads(r.ref("config.example.json")).get("period"), ["period"]):
        v = rrp.lookup(r.config, k)
        if miscounted and k.startswith("period.quarters."):
            continue
        if k not in said and (v is rrp._MISSING or v is None):
            r.add("CFG_PLACEHOLDER", "config", k, "The config has no `%s`, which a local run of the brief reads. The routine prompt does not use it, so the render does not name it." % k,
                  "Add `%s` to %s (`references/config.example.json` shows every key and its shape, and `config.README.md` says what each holds)." % (k, CONFIG_FILE))
    call = next(iter(r.calls("routine")), None)
    if not call:
        return

    def trigger(resp):
        obj = json_obj(resp)
        if obj.get("status") != 200:
            raise ValueError("the routine read answered %s" % obj.get("status"))
        t = json_obj(obj.get("json")).get("trigger")
        if not isinstance(t, dict) or not isinstance((t.get("derived_state") or {}).get("prompt"), str):
            raise ValueError("no prompt in the routine")
        return t

    t = r.parsed(call, trigger, text=False)
    if t is None:
        return
    if t.get("enabled") is False:
        r.add("ROUTINE_OFF", "routine", "", "The Monday routine is switched off, so no brief will be sent.",
              "Switch it on in claude.ai, or say why it is off.")
    if missing:
        return
    same, detail, _ = compare_prompt(template, r.config, t["derived_state"]["prompt"])
    if not same:
        r.add("ROUTINE_PROMPT", "routine", "", "The Monday routine's prompt is not what the skill and the config render today: %s." % detail,
              "Re-render it and update the routine with the result: `python3 scripts/render_routine_prompt.py --config %s --template references/routine-prompt.tmpl --out <file>` (SKILL.md → Unattended)." % CONFIG_FILE,
              data=prompt_diff(template, r.config, t["derived_state"]["prompt"])[1])


def leaf_paths(v, path):
    """Every value under a config block as a dotted path: notes left out, list items by their index."""
    if isinstance(v, dict):
        return [p for k, x in v.items() if not note_key(k) for p in leaf_paths(x, path + [k])]
    if isinstance(v, list):
        return [p for i, x in enumerate(v) for p in leaf_paths(x, path + [str(i)])]
    return [".".join(path)]


def check_config(r):
    example = json.loads(r.ref("config.example.json"))
    ex_src, src = example.get("sources") or {}, r.config.get("sources") or {}
    unknown = [k for k in r.config if not note_key(k) and k not in example]
    for k, v in src.items():
        if note_key(k):
            continue
        if k not in ex_src:
            unknown.append("sources." + k)
        elif isinstance(v, dict) and "id" not in v and isinstance(ex_src[k], dict) and "id" not in ex_src[k]:
            if ex_src[k].get("$children") == "any":
                continue                     # an open set, such as plan_docs: each period brings its own keys
            # a closed container: its children are the keys. An `_archived` child is a kept pointer.
            unknown += ["sources.%s.%s" % (k, c) for c in v if not note_key(c) and not c.endswith("_archived") and c not in ex_src[k]]
    for k in sorted(unknown):
        r.add("CFG_KEY_UNKNOWN", "config", k, "The config has `%s`, which the skill does not read." % k,
              "Remove it from %s if it is left over from an earlier version. If you keep it on purpose, accept it." % CONFIG_FILE,
              group="Config keys the skill does not read", short=k)
    # A source the example names a tab for must name it under the same key, `tab`: the brief reads the
    # name from there, and a Doc's tab list is read only when the config names a tab, so without one a
    # renamed tab would go unseen. A tab the prompt prints is check_routine's to report.
    printed = set(rrp.PLACEHOLDER.findall(r.ref("routine-prompt.tmpl")))
    for k, ex in sorted(ex_src.items()):
        mine = src.get(k)
        if note_key(k) or not isinstance(ex, dict) or not isinstance(ex.get("tab"), str) or not isinstance(mine, dict):
            continue
        if is_none(mine.get("id")) or "sources.%s.tab" % k in printed:
            continue
        if not unset(mine.get("tab")):
            continue
        if not unset(mine.get("authoritative_tab")):       # the key an earlier version of the skill used
            r.add("CFG_PLACEHOLDER", "config", "sources.%s.tab" % k,
                  "The config does not set `sources.%s.tab`, the key the brief reads that tab's name from. It holds a name under the older key `authoritative_tab`." % k,
                  "Rename `authoritative_tab` to `tab` under `sources.%s` in %s." % (k, CONFIG_FILE))
        else:
            r.add("CFG_PLACEHOLDER", "config", "sources.%s.tab" % k,
                  "The config does not set `sources.%s.tab`, the key the brief reads that tab's name from. Without it the check cannot tell whether the tab is still there." % k,
                  "Add `sources.%s.tab` to %s: the name of the tab the brief reads (`references/config.example.json` shows the key)." % (k, CONFIG_FILE))
    for subject, text, d in period_problems(r.config, r.off):
        r.add("CFG_PERIOD", "config", subject, text,
              "Correct it in %s (`references/config.README.md` → Switching to a new period), then re-render the routine." % CONFIG_FILE, data=d)


FREE_TEXT = ("facts", "guardrails", "open_decisions", "paused", "evidence")


def exact_date(v):
    """A date written YYYY-MM-DD and nothing else, or None."""
    return date_in(v) if isinstance(v, str) and DATE.fullmatch(v.strip()) else None


def period_problems(config, off=()):
    """What is unsound in the config's period, as [(subject, sentence, data)] (SKB-173). `data` says what is wrong
    (`cause`: source · shape · unset · date · order · placeholder · space) and, for a value, how it is written,
    so the mail can word each one (SKB-174). A key that is absent or null is not listed: check_routine reports it."""
    def bad(subject, sentence, cause, value=None):
        out.append((subject, sentence, {"cause": cause, "value": show(value) if value is not None else None}))

    out = []
    for k in off:
        if k in REQUIRED_SOURCES:
            bad("sources." + k, "`sources.%s.id` is `none`, and no brief can run without that source." % k, "source")
    p = config.get("period")
    if p is None:
        return out
    if not isinstance(p, dict):
        bad("period", "`period` is not a block of keys.", "shape")
        return out
    for k in ("id", "name"):
        if p.get(k) is not None and (unset(p[k]) or is_none(p[k])):
            bad("period." + k, "`period.%s` is not set." % k, "unset")
    end = exact_date(p.get("end"))
    if p.get("end") is not None and not end:
        bad("period.end", "`period.end` (%s) is not a date written YYYY-MM-DD." % show(p["end"]), "date", p["end"])
    qs = p.get("quarters")
    if qs is not None and (not isinstance(qs, list) or len(qs) != 2 or not all(isinstance(q, dict) for q in qs)):
        bad("period.quarters", "`period.quarters` must hold exactly two quarters, in order. It holds %s." % ("%d" % len(qs) if isinstance(qs, list) else "something else"), "shape")
    elif qs is not None:
        ends = []
        for i, q in enumerate(qs):
            for k in ("name", "target_column"):
                if q.get(k) is not None and unset(q[k]):
                    bad("period.quarters.%d.%s" % (i, k), "`period.quarters.%d.%s` is not set." % (i, k), "unset")
            ends.append(exact_date(q.get("end")))
            if q.get("end") is not None and not ends[i]:
                bad("period.quarters.%d.end" % i, "`period.quarters.%d.end` (%s) is not a date written YYYY-MM-DD." % (i, show(q["end"])), "date", q["end"])
        if ends[0] and ends[1] and not ends[0] < ends[1]:
            bad("period.quarters", "`period.quarters` is out of order: the first quarter ends %s and the second %s." % (ends[0], ends[1]), "order")
        elif ends[1] and end and ends[1] != end:
            bad("period.quarters.1.end", "The second quarter ends %s and the period ends %s. They must be the same date." % (ends[1], end), "order")
    for k in FREE_TEXT:
        if isinstance(p.get(k), str) and p[k].strip() and is_placeholder(p[k].strip()):
            bad("period." + k, "`period.%s` still holds the example's placeholder text." % k, "placeholder")
    # A name, a date or a heading is printed and compared as written, so a space at either end matches nothing.
    short = [(k, p.get(k)) for k in ("id", "name", "end")]
    if isinstance(qs, list):
        short += [("quarters.%d.%s" % (i, k), q.get(k)) for i, q in enumerate(qs) if isinstance(q, dict) for k in ("name", "end", "target_column")]
    if isinstance(p.get("blocks"), dict):
        short += [("blocks." + k, v) for k, v in sorted(p["blocks"].items()) if not note_key(k)]
    for path, v in short:
        if isinstance(v, str) and v.strip() and v != v.strip():
            bad("period." + path, "`period.%s` (%s) has a space before or after it. The brief and the check use it as written, so it matches nothing." % (path, show(v)), "space", v)
    return out


def check_dates(r):
    """The period's end (SKB-173). A quarter's end is not a finding: the brief moves to the next quarter
    by itself. A date that is absent or does not parse is CFG_PLACEHOLDER's or CFG_PERIOD's to report."""
    end, today = exact_date(r.period.get("end")), r.now.date()
    if not end:
        return
    raw = r.period["end"].strip()
    warn = int((r.config.get("knowledge_check") or {}).get("warn_days", 45))
    days = (end - today).days
    if days < 0:
        r.add("DATE_PASSED", "period", "end", "`period.end` (%s) passed %d days ago. Every brief now says the period is over." % (raw, -days),
              "Move the config to the next period (`references/config.README.md` → Switching to a new period) and re-render the routine. If the brief should keep reporting on this period, accept it.", live=raw,
              data={"end": raw, "days": -days})
    elif days <= warn:
        bucket = min(b for b in (7, 14, 30, warn) if days <= b)
        r.add("DATE_NEAR", "period", "end", "`period.end` (%s) is %d days away. The tabs, blocks and dates the config names, and the period notes in the skill, belong to the period that ends then." % (raw, days),
              "Plan the switch to the next period: `references/config.README.md` → Switching to a new period lists every key to revisit, in order. The period notes (`source-map.md`, `kpi-map.md`, `lob-skills-seed.md`) are rebuilt by a skill change once the new files exist. Accept this to hear of it again closer to the date.",
              live="%s:%d" % (raw, bucket), data={"end": raw, "days": days})


def horizon_of(config, today):
    """The last year the config's period reaches: a name with a later year in it marks a later period."""
    p = config.get("period")
    end = exact_date(p.get("end")) if isinstance(p, dict) else None
    return end.year if end else today.year


def judge(run_dir):
    """Run every check. Returns (run, counts)."""
    r = Run(run_dir)
    r.horizon = horizon_of(r.config, r.now.date())
    r.log_tab = None
    for check in (check_sources, check_tabs, check_blocks, check_folders, check_tracker, check_notes, check_kpi,
                  check_seed, check_routine, check_config, check_dates):
        check(r)
    try:
        accepted = load_json(r.plan["accepted_path"]).get("accepted") or {}
    except (OSError, ValueError):
        accepted = {}
    for f in r.findings:
        a = accepted.get(f["key"])
        if f["watch"]:                    # a watched block is known by its text: say whether it was read before
            f["text"] = ("A watched block changed since you accepted it on %s: %s" % (a.get("accepted_at", "an earlier date"), f["text"])) if a \
                else "A watched block has not been read against the skill's copy yet: %s" % f["text"]
            if a:
                f["data"]["seen"] = a.get("accepted_at") or "?"
        if a and f["class"] == "review" and a.get("sig") == f["sig"]:
            f["status"] = "accepted"
    # A finding's number is its place in the mail (check_mail.sort_key: group, impact, kind), so
    # 「接受 3–5」 names the same items in the mail, in mail.txt and in findings.json (SKB-174).
    r.findings.sort(key=lambda f: (f["status"] != "drift",) + cm.sort_key(f))
    n = 0
    for f in r.findings:
        if f["status"] == "drift":
            n += 1
            f["n"] = n
            f["ask"] = cm.ask_of(f)       # its group and recommended reply: what 「照建議做」 does
    return r, counts_of(r)


def counts_of(r):
    c = {"to_fix": 0, "to_review": 0, "accepted": 0, "not_checked": len(r.unverified), "planned": len(r.plan["calls"])}
    for f in r.findings:
        if f["status"] == "accepted":
            c["accepted"] += 1
        else:
            c["to_fix" if f["class"] == "fix" else "to_review"] += 1
    c["result"] = "unverified" if c["not_checked"] else ("drift" if c["to_fix"] + c["to_review"] else "clean")
    return c


# ── the report ──────────────────────────────────────────────────────────────
def summary_line(c):
    return "%s · to fix %d · to review %d · not checked %d · accepted earlier %d" % (
        c["result"], c["to_fix"], c["to_review"], c["not_checked"], c["accepted"])


def render_report(r, c, ran_at):
    """The report as text, one finding a line with its fix: what `learn` reads. The mail is check_mail.py's."""
    out = ["GM knowledge check · %s · ran %s UTC" % (r.plan["week"], ran_at), "Result: " + summary_line(c), ""]
    drift = [f for f in r.findings if f["status"] == "drift"]
    fixes = [f for f in drift if f["class"] == "fix"]
    reviews = [f for f in drift if f["class"] == "review"]
    if fixes:
        out.append("TO FIX (%d): the brief reads something that is wrong now" % len(fixes))
        for f in fixes:
            out += ["%3d. %s" % (f["n"], f["text"]), "     Fix: " + f["fix"]]
        out.append("")
    if reviews:
        out.append("TO REVIEW (%d): new or changed since you last looked. Fix it, or accept it." % len(reviews))
        for f in reviews:
            out += ["%3d. %s" % (f["n"], f["text"]), "     Fix: " + f["fix"]]
        out.append("")
    if r.unverified:
        out.append("NOT CHECKED (%d): a read failed or was not made. Unknown, not fine." % len(r.unverified))
        out += ["   - %s · %s: %s" % (u["probe"], u["source"], u["why"]) for u in r.unverified]
        out.append("")
    if not drift and not r.unverified:
        out += ["Nothing drifted: every source the skill points at reads as the skill expects.", ""]
    out.append("This check changed nothing. To act on it, open Claude Code and run /zynkr-gm learn: it shows this list, applies a config fix when you say so, and records what you accept.")
    return "\n".join(out)


def build_delivery(r, c, ran_at):
    """What this run may write: the log row, its read-back, and one mail when there is something to say."""
    cfg, week = r.config, r.plan["week"]
    acct, sheet = cfg.get("google_account") or "", cfg["sources"]["move_log"]["id"]
    n = log_row_number(cfg, week)
    rng = "'%s'!A%d:H%d" % (LOG_TAB, n, n)
    row = [week, ran_at.replace(" ", "T") + "Z", c["result"], str(c["to_fix"]), str(c["to_review"]), str(c["not_checked"]),
           str(c["accepted"]), "%d/%d" % (c["planned"] - c["not_checked"], c["planned"])]
    calls = [{"id": "write", "tool": kh.T_WRITE, "args": {"spreadsheet_id": sheet, "range_name": rng, "values": [row], "value_input_option": "RAW", "user_google_email": acct}},
             {"id": "readback", "tool": T_ROWS, "args": {"spreadsheet_id": sheet, "range_name": rng, "user_google_email": acct}}]
    mailed = kh.mail_noted(r.plan, r.dir)
    mail = "none" if c["result"] == "clean" else ("earlier" if mailed else "due")
    if mail == "due":
        to = (cfg.get("knowledge_check") or {}).get("mail_to") or (cfg.get("recipients") or [acct])[0]
        # The session copies the text cards; the guard sends the HTML in their place (`send`, SKB-174).
        # Were the swap ever not made, the mail would still go out, as the text.
        calls.append({"id": "mail", "tool": kh.T_MAIL,
                      "args": {"to": to, "subject": read(os.path.join(r.dir, "mail.subject")), "body": read(os.path.join(r.dir, "mail.txt")),
                               "body_format": "plain", "include_signature": False, "user_google_email": acct},
                      "send": {"body": read(os.path.join(r.dir, "mail.html")), "body_format": "html"}})
    return {"week": week, "row": row, "range": rng, "mail": mail, "calls": calls}


def cmd_compare(run_dir, session=False):
    if session and not kh.guard_active(run_dir):
        # The session's writes are safe only behind the guard. No line of its own in guard.log means
        # this session runs without the hooks, so it gets no call to make.
        plan = load_json(os.path.join(run_dir, "plan.json"))
        kh.write_atomic(os.path.join(run_dir, "receipt.json"), json.dumps({"status": "fail", "week": plan["week"], "why": "the session ran without the check's hooks"}))
        print("STOP: this session runs without the check's hooks, so nothing it read was saved and it must not write or send anything. Stop here.")
        return 0
    r, c = judge(run_dir)
    count_file = os.path.join(run_dir, "compare.count")
    passes = int(read(count_file)) + 1 if os.path.exists(count_file) else 1
    kh.write_atomic(count_file, str(passes))
    if session and r.unverified and passes == 1:
        # one more try inside the session: a skipped call or a passing network error costs nothing to repeat
        ids = {u["call"] for u in r.unverified}
        print("REPEAT %d call(s) have no usable result. Make them again, exactly as written, then run the same command once more:" % len(ids))
        for call in r.plan["calls"]:
            if call["id"] in ids:
                print("- %s %s" % (call["tool"], json.dumps(call["args"], ensure_ascii=False)))
        return 0
    ran_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    kh.write_atomic(os.path.join(run_dir, "findings.json"), json.dumps(
        {"week": r.plan["week"], "ran_at_utc": ran_at, "counts": c, "findings": r.findings, "unverified": r.unverified}, ensure_ascii=False, indent=1))
    kh.write_atomic(os.path.join(run_dir, "report.md"), render_report(r, c, ran_at))
    # The mail (SKB-174): 繁體中文 cards, as HTML and as text. The text is the body the session copies and
    # what `learn` shows; the guard sends the HTML in its place.
    subject, html_body, text_body = cm.render({"week": r.plan["week"], "ran_at_utc": ran_at, "counts": c,
                                               "findings": r.findings, "unverified": r.unverified})
    kh.write_atomic(os.path.join(run_dir, "mail.txt"), kh.squash(text_body))   # as the session will copy it
    kh.write_atomic(os.path.join(run_dir, "mail.html"), html_body)
    kh.write_atomic(os.path.join(run_dir, "mail.subject"), subject)
    print("RESULT " + summary_line(c))
    code = {"clean": 0, "drift": 1, "unverified": 3}[c["result"]]
    if not r.plan["deliver"]:
        print("Report-only run: nothing is written and nothing is sent. The report is at %s" % os.path.join(run_dir, "report.md"))
        if session:
            print("Stop here. Your last line: KNOWLEDGE-CHECK week=%s result=%s report-only" % (r.plan["week"], c["result"]))
        return 0 if session else code
    if r.log_tab is not True and not r.plan.get("rehearse"):
        why = "the move-log Sheet has no `%s` tab" % LOG_TAB if r.log_tab is False else "the move-log Sheet's tabs could not be read"
        kh.write_atomic(os.path.join(run_dir, "receipt.json"), json.dumps({"status": "fail", "week": r.plan["week"], "why": "cannot deliver: " + why}))
        print("CANNOT DELIVER: %s. Nothing was written and no mail was sent. Stop here." % why)
        return 0 if session else code
    d = build_delivery(r, c, ran_at)
    kh.write_atomic(os.path.join(run_dir, "delivery.json"), json.dumps(d, ensure_ascii=False, indent=1))
    if session:
        if r.plan.get("rehearse"):
            print("This is a rehearsal. The guard stops the row write and the mail once they match the plan, and the read-back then finds no row: both are expected. Make each call once and go on.")
        print("Do the following in order, exactly as written, and nothing else:")
        steps = {"write": "write the log row", "readback": "read the row back", "mail": "send the one mail (the subject and the body are in 繁體中文: copy them character for character)"}
        for i, call in enumerate(d["calls"], 1):
            print("%d. To %s, call %s with exactly these arguments:" % (i, steps[call["id"]], call["tool"]))
            print(json.dumps(call["args"], ensure_ascii=False))
        print("%d. Run: %s" % (len(d["calls"]) + 1, r.plan["bash"][1]))
        print("Then stop. Your last line is the line that command printed.")
    return 0 if session else code


def cmd_receipt(run_dir):
    plan = load_json(os.path.join(run_dir, "plan.json"))
    why, mail = "", "none"
    try:
        d = load_json(os.path.join(run_dir, "delivery.json"))
        counts = load_json(os.path.join(run_dir, "findings.json"))["counts"]
    except (OSError, ValueError):
        d, counts, why = None, {}, "compare wrote no delivery"
    if d:
        r = Run(run_dir)
        st, val = r.state({"id": "readback"})
        try:
            rows = parse_rows(gw_text(val)) if st == "ok" else None
        except (ValueError, SyntaxError):
            rows = None
        if not rows or rows[0] != d["row"]:
            why = "the log row read back is not the row intended (%s)" % (st if st != "ok" else "it differs")
        mail = d["mail"]
        if mail == "due":
            mail = "sent" if os.path.exists(os.path.join(run_dir, "mail.sent")) else "missing"
            if mail == "missing" and not why:
                why = "the mail was not sent"
    status = "fail" if why else "ok"
    sent_as = " format=%s" % kh.mail_format(run_dir) if mail == "sent" else ""   # html, or plain when the swap was not made
    line = "ZYNKR-GM-KNOWLEDGE-CHECK-RESULT: week=%s status=%s result=%s to_fix=%s to_review=%s not_checked=%s mail=%s%s%s" % (
        plan["week"], status, counts.get("result", "?"), counts.get("to_fix", "?"), counts.get("to_review", "?"),
        counts.get("not_checked", "?"), mail, sent_as, " why=%s" % why if why else "")
    kh.write_atomic(os.path.join(run_dir, "receipt.json"), json.dumps({"status": status, "week": plan["week"], "why": why, "line": line, "mail": mail}))
    print(line)
    return 0 if status == "ok" else 1


def latest_run(state_dir):
    runs = os.path.join(state_dir, "runs")
    names = sorted(n for n in os.listdir(runs) if os.path.exists(os.path.join(runs, n, "findings.json"))) if os.path.isdir(runs) else []
    if not names:
        raise SystemExit("no run with a report under %s" % runs)
    return os.path.join(runs, names[-1])


def cmd_report(run_dir):
    data = load_json(os.path.join(run_dir, "findings.json"))
    ran = dt.datetime.strptime(data["ran_at_utc"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc)
    days = (dt.datetime.now(dt.timezone.utc) - ran).days
    print("The check ran %s (%s). Its folder: %s" % ("today" if days == 0 else "%d day(s) ago" % days, data["week"], run_dir))
    # Each run numbers its findings anew: typed words belong to the run whose numbers the owner read.
    print("It sent the %s mail: a reply to that mail answers these numbers.\n" % data["week"] if os.path.exists(os.path.join(run_dir, "mail.sent"))
          else "It sent no mail. Words the owner types from this report go to `reply --run %s`.\n" % run_dir)
    mail = os.path.join(run_dir, "mail.txt")
    if os.path.exists(mail):              # SKB-174: the owner replies in the cards' words, by the same numbers
        print("THE MAIL'S CARDS, as the owner reads them (the numbers are the report's)\n")
        print(read(mail))
        print("\nTHE REPORT, one finding a line with its fix\n")
    print(read(os.path.join(run_dir, "report.md")))
    return 0


def parse_numbers(tokens):
    """['2–4,', '9'] → {2, 3, 4, 9}: findings' numbers as the report and the mail print them, a
    range with a hyphen or a dash included. Raises ValueError on anything else."""
    out = set()
    for tok in tokens or []:
        for part in re.split(r"[,\s]+", str(tok).strip()):
            part = part.rstrip(".")
            if not part:
                continue
            m = re.fullmatch(r"(\d{1,5})(?:[-–—](\d{1,5}))?", part)
            if not m or int(m.group(2) or m.group(1)) < int(m.group(1)):
                raise ValueError("`%s` is not a finding's number, or a range of them such as 2–4" % tok)
            out.update(range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1))
    return out


def run_of_week(state_dir, week):
    """The run whose mail a reply answers: the week's newest run that sent its mail, else its newest run. When the
    week did send a mail and the run that sent it is gone, no other run stands in for it: its numbers are its own."""
    runs = os.path.join(state_dir, "runs")
    names = sorted(n for n in os.listdir(runs) if n.startswith(week + "-") and os.path.exists(os.path.join(runs, n, "findings.json"))) if os.path.isdir(runs) else []
    mailed = [n for n in names if os.path.exists(os.path.join(runs, n, "mail.sent"))]
    if not mailed and os.path.exists(kh.mailed_stamp({"state_dir": state_dir, "week": week}) or ""):
        raise SystemExit("the run that sent the %s mail is no longer under %s (only the newest runs are kept, and a mailed one for %d days), "
                         "so a reply to that mail cannot be read against its numbers. Run a fresh check and answer from its report: "
                         "reply --run <its folder> --typed \"<words>\"." % (week, runs, REPLY_DAYS))
    if not names:
        raise SystemExit("no run of %s under %s" % (week, runs))
    return os.path.join(runs, (mailed or names)[-1])


def mail_to(run_dir):
    """The address the run's mail went to, as its delivery names it; None when the run sent no mail."""
    try:
        calls = load_json(os.path.join(run_dir, "delivery.json")).get("calls") or []
    except (OSError, ValueError):
        return None
    return next(((c.get("args") or {}).get("to") for c in calls if c.get("id") == "mail"), None)


def judge_reply(answers, drift):
    """One reply's answers, checked against the run's findings: ({n: action}, {n: why it is held}, [problems],
    {every number it names}). A number answered two ways is held, and so is an accept of something to fix."""
    plan, held, problems, named = {}, {}, [], set()

    def put(n, action):
        named.add(n)
        if n in held:
            return
        if action == "accept" and drift[n]["class"] == "fix":
            held[n] = "接受 %d: it is to fix, and something to fix cannot be accepted" % n
        elif plan.get(n, action) != action:
            held[n] = "%d is answered twice: %s and %s" % (n, cm.REPLY[plan[n]], cm.REPLY[action])
        else:
            plan[n] = action
            return
        plan.pop(n, None)               # a held number is in no list: an old answer never rides along

    for action, nums in answers:
        if action == "follow":
            quick = sorted(n for n, f in drift.items() if (f.get("ask") or {}).get("group") == "quick" and f["ask"].get("do"))
            if not quick:
                problems.append("照建議做: this mail has no 點一下就好 card")
            for n in quick:
                put(n, drift[n]["ask"]["do"])
            continue
        try:
            ns = parse_numbers(re.split(r"[,、\s]+", re.sub(r"\s*[–—~-]\s*", "–", nums)))
        except ValueError as e:
            problems.append("%s %s: %s" % (cm.REPLY[action], nums, e))
            continue
        missing = sorted(n for n in ns if n not in drift)
        if missing:
            problems.append("%s %s: no item %s in this mail" % (cm.REPLY[action], nums, cm.span(missing)))
        for n in sorted(ns - set(missing)):
            put(n, action)
    return plan, held, problems, named


def item_line(f):
    """A finding as its card in the mail lists it, so the owner sees what a number stands for."""
    try:
        return cm.card_spec(f)["item"](f)
    except (KeyError, TypeError, ValueError):
        return f.get("short") or f.get("subject") or f.get("code") or ""


def cmd_reply(run_dir, raws, typed=None, picked="run", latest=None):
    """Read the owner's replies to the run's mail (SKB-174): what each answer asks, checked against the run's
    findings. `raws` hold the messages as the mail tools returned them, headers and all. Only a reply from the
    address the mail went to is read, oldest first, so a later reply's word on a number replaces an earlier one's.
    `typed` is the owner's own words, typed in this session: they need no sender, and come after every reply.
    They answer the run whose numbers the owner read: given with `--run`, that run; otherwise the newest run,
    the one `report` shows, and they are not read when the run judged here is another. A number the owner's
    other words name (a note, an unclear line) is held for a question, whatever an answer says of it.
    It changes nothing: it prints what the session does next, the accept command first."""
    data = load_json(os.path.join(run_dir, "findings.json"))
    week, drift = data["week"], {f["n"]: f for f in data["findings"] if f.get("status") == "drift" and f.get("n")}
    owner = mail_to(run_dir)
    if raws and not owner:
        print("REPLY %s · run %s" % (week, run_dir))
        print("problem: the run judged here sent no mail, so no reply answers it. %s" % (
            "Its week sent none either." if picked == "week" else "Give --week <the week in the mail's subject>: it picks the run that mailed."))
        return 2
    replies, skipped = cm.owner_replies(raws, owner, week) if raws else ([], [])
    for r in replies:
        r["src"] = "reply of %s" % r["label"]
    problems = []
    if typed is not None:
        if picked != "run" and latest and os.path.abspath(latest) != os.path.abspath(run_dir):
            problems.append("the words typed here were not read: they answer the numbers of the report the owner read, and the "
                            "newest run (%s, the one `report` shows) is not the run judged here. Each run numbers its findings anew. "
                            "Give them with --run <the folder of the report the owner read>." % latest)
        else:
            answers, unclear, notes = cm.parse_reply(typed)
            replies.append({"src": "words typed here", "answers": answers, "unclear": unclear, "notes": notes})
    decided, held, unclear, notes, changed, seen = {}, {}, [], [], [], set()
    for r in replies:                   # oldest first
        plan, why, general, named = judge_reply(r["answers"], drift)
        doubt = {}
        for x in r["unclear"] + r["notes"]:
            for n in sorted(cm.named_numbers(x)):
                if n in drift:
                    doubt.setdefault(n, x)
        for n in sorted(named | set(doubt)):
            if n in doubt:
                held[n] = "%d: the owner's own words name it outside a reply word, 「%s」 (%s)" % (n, doubt[n], r["src"])
                decided.pop(n, None)
            elif n in plan:
                if decided.get(n, plan[n]) != plan[n]:
                    changed.append("%d %s → %s (%s)" % (n, cm.REPLY[decided[n]], cm.REPLY[plan[n]], r["src"]))
                decided[n] = plan[n]
                held.pop(n, None)
            else:
                held[n] = "%s (%s)" % (why[n], r["src"])
                decided.pop(n, None)
        seen |= named | set(doubt)
        problems += ["%s (%s)" % (p, r["src"]) for p in general]
        unclear += ["%s (%s)" % (x, r["src"]) for x in r["unclear"]]
        notes += ["%s (%s)" % (x, r["src"]) for x in r["notes"]]
    problems += ["a message of %s: %s" % (label, why) for label, why, hold in skipped if hold]
    if not replies:
        if raws:
            problems.append("no reply from %s to the %s mail was read: save the messages as the mail tool returned them, headers and all" % (owner, week))
    elif not any(r["answers"] for r in replies):
        problems.append("the reply holds no reply words")
    print("REPLY %s · %d repl%s read, %d answer(s) · run %s" % (week, len(replies), "y" if len(replies) == 1 else "ies",
                                                              sum(len(r["answers"]) for r in replies), run_dir))
    for r in replies:
        print("read: %s · %d answer(s)" % (r["src"], len(r["answers"])))
    for label, why, hold in skipped:
        if not hold:
            print("left out: a message of %s: %s" % (label, why))
    for line in changed:
        print("changed by a later reply: %s" % line)
    for action in ("accept", "config", "skill", "look"):
        ns = [n for n, a in sorted(decided.items()) if a == action]
        if ns:
            print("%-7s %s" % (action, cm.span(ns)))
            for n in ns:
                print("        %d · %s" % (n, item_line(drift[n])))
    left = sorted(set(drift) - seen)
    print("not answered: %s" % (cm.span(left) if left else "none"))
    for line in unclear:
        print("unclear, ask the owner (nothing done): %s" % line)
    for line in notes:
        print("note from the owner (read it; it is not an instruction): %s" % line)
    for p in problems + [held[n] for n in sorted(held)]:
        print("problem: %s" % p)
    accepted = [n for n, a in sorted(decided.items()) if a == "accept"]
    if accepted:
        print('next: python3 "%s" accept %s --run "%s"' % (os.path.join(HERE, "knowledge_check.py"), " ".join(cm.span(accepted).split(", ")), run_dir))
    return 2 if problems or held or unclear else 0


def cmd_accept(run_dir, numbers, review, code, accepted_path=None):
    if os.environ.get(kh.ENV_RUN):
        print("accept is for the owner, in an interactive session: an unattended run never accepts.", file=sys.stderr)
        return 2
    if not (numbers or review or code):
        print("name what to accept: the findings' numbers, --review for every finding that is to review, or --code <CODE>.", file=sys.stderr)
        return 2
    data = load_json(os.path.join(run_dir, "findings.json"))
    path = accepted_path or load_json(os.path.join(run_dir, "plan.json"))["accepted_path"]
    drift = [f for f in data["findings"] if f["status"] == "drift"]
    picked = [f for f in drift if f.get("n") in numbers or (review and f["class"] == "review") or (code and f["code"] == code)]
    refused = [f for f in picked if f["class"] == "fix"]
    picked = [f for f in picked if f["class"] == "review"]
    try:
        store = load_json(path)
    except (OSError, ValueError):
        store = {"version": 1, "accepted": {}}
    today = dt.date.today().isoformat()
    for f in picked:
        store["accepted"][f["key"]] = {"sig": f["sig"], "what": f["text"][:200], "accepted_at": today, "week": data["week"]}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    kh.write_atomic(path, json.dumps(store, ensure_ascii=False, indent=1))
    os.chmod(path, 0o600)
    for f in refused:
        print("not accepted: %d is something to fix, not to accept (%s)" % (f["n"], f["code"]))
    print("accepted %d finding(s) in %s. Each comes back when the live value behind it changes." % (len(picked), path))
    return 0 if picked else 1


# ── lint: the repo-side check ───────────────────────────────────────────────
GUARD_FILE = "scripts/period_guard.json"
# The tabs that carry one period in their name. Their example values, like every value under `period`,
# may not be typed into a rule.
PERIOD_TABS = ("sources.main_tracker.tab", "sources.ops_weekly.tab", "sources.org_taxonomy.tab",
               "sources.okr_kpi_tracker.tabs.initiatives_stale_mirror")
# A half or a quarter named as a word: H1, H2, Q1 … Q4. A cell address (A1:H1, Sheet!Q4, $H$2, H2:K9) is not one.
HALF_OR_QUARTER = re.compile(r"(?<![A-Za-z0-9:!$])(?:H[12]|Q[1-4])(?![A-Za-z0-9]|:[A-Z]+\d)")
# The same joined to its year, either way round: 2027H1, FY26Q3, CY26Q3, 1H27, 3Q2026. A period's id is written so.
# And the name first, when a fiscal- or calendar-year mark or a four-digit year follows it: Q3FY26, H22026. With two
# bare digits after it (H226) it reads as a cell address and is let be, as is one after `:`, `!` or `$`. Capitals only:
# in lower case a duration (1h30) would read as a period.
YEAR_JOINED = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:FY|CY)?(?:20)?\d\d(?:H[12]|Q[1-4])|(?:[12]H|[1-4]Q)(?:FY|CY)?(?:20)?\d\d)(?![A-Za-z0-9])"
    r"|(?<![A-Za-z0-9:!$])(?:H[12]|Q[1-4])(?:(?:FY|CY)(?:20)?\d\d|20\d\d)(?![A-Za-z0-9]|:[A-Z]+\d)")
# A tracker item or department number: 2.08, 2.x, 4.0. A version (1.22.0) or a longer number is not one.
ITEM_NUMBER = re.compile(r"(?<![\w.])[1-9]\.(?:\d\d|x|0)(?!\w|\.\w)")


def period_blocks(text):
    """A file's marked period blocks: ([(id, first line, last line)], what is wrong with the marks).
    A block opens with `<!-- period:start <id> -->` and closes with `<!-- period:end -->`. Lines count from 1."""
    blocks, errors, opened = [], [], None
    for i, line in enumerate(text.split("\n"), 1):
        m = PERIOD_START.search(line)
        if m:
            if opened:
                errors.append("line %d opens a period block inside the one opened on line %d" % (i, opened[1]))
            opened = (m.group(1), i)
        elif PERIOD_END.search(line):
            if opened:
                blocks.append((opened[0], opened[1], i))
            else:
                errors.append("line %d closes a period block that was never opened" % i)
            opened = None
        elif line.strip().startswith("<!--") and "period:" in line:
            errors.append("line %d is a period mark that is not written `<!-- period:start <id> -->` or `<!-- period:end -->`" % i)
    if opened:
        errors.append("the period block opened on line %d is never closed" % opened[1])
    return blocks, errors


def instruction_files(skill_dir):
    """The files a session reads as instructions: every .md and .tmpl in the skill folder, by path."""
    out = []
    for root, dirs, names in os.walk(skill_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith((".", "__")))
        out += [os.path.relpath(os.path.join(root, n), skill_dir).replace(os.sep, "/") for n in names if n.endswith((".md", ".tmpl"))]
    return sorted(out)


def frontmatter_lines(text):
    """The line numbers of a skill file's opening `---` … `---` block, or none."""
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return set()
    close = next((i for i, line in enumerate(lines[1:], 2) if line.strip() == "---"), None)
    return set(range(1, close + 1)) if close else set()


def description_lines(text):
    """The line numbers of a skill file's `description:` value inside its opening block: the key's own
    line and the indented lines under it. The quoted phrases there are the words a user types."""
    lines, out, inside = text.split("\n"), set(), False
    for n in sorted(frontmatter_lines(text)):
        line = lines[n - 1]
        if re.match(r"description\s*:", line):
            inside = True
        elif inside and line[:1].strip():      # the next key, or the closing `---`
            inside = False
        if inside:
            out.add(n)
    return out


def period_values(example):
    """The values that belong to one period, as the example config holds them: every filled text under
    `period`, and the tabs that carry a period in their name. Longest first, so a phrase is found before
    a word inside it."""
    vals = set()

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if not note_key(k):
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif not unset(v) and not is_none(v):
            vals.add(v.strip())

    walk(example.get("period"))
    for path in PERIOD_TABS:
        v = rrp.lookup(example, path)
        if not unset(v):
            vals.add(v.strip())
    return sorted(vals, key=lambda s: (-len(s), s))


def value_pattern(v):
    """A value as a whole word or phrase: `H2` is not found inside `SH2`."""
    return re.compile((r"(?<![A-Za-z0-9])" if v[:1].isalnum() else "") + re.escape(v) + (r"(?![A-Za-z0-9])" if v[-1:].isalnum() else ""))


def guard_period(skill_dir, example):
    """The rule that keeps the skill free of any one period (SKB-173). Outside a marked period block, a
    file a session reads as instructions may not name a half or a quarter, a period value the example
    config holds, or more item and department numbers than `scripts/period_guard.json` counts for it as
    examples of the format. Quoted phrases in SKILL.md's own description are a user's words, and are let be."""
    errors = []
    try:
        allowed = load_json(os.path.join(skill_dir, GUARD_FILE)).get("numbers") or {}
    except OSError:
        allowed = {}
    except ValueError as e:
        return ["%s cannot be read: %s" % (GUARD_FILE, e)]
    # A value that is itself a half's or a quarter's name is left to the rule below, which knows a cell address from a name.
    values = [(v, value_pattern(v)) for v in period_values(example) if not HALF_OR_QUARTER.fullmatch(v)]
    pid = (example.get("period") or {}).get("id") if isinstance(example.get("period"), dict) else None
    seen = set()
    for name in instruction_files(skill_dir):
        seen.add(name)
        text = read(os.path.join(skill_dir, name))
        blocks, bad = period_blocks(text)
        errors += ["%s: %s" % (name, b) for b in bad]
        if blocks and name.endswith(".tmpl"):
            errors.append("%s holds a period block: a template is sent as it stands, so its period values come from the config" % name)
        errors += ["%s:%d is stamped `%s`, and config.example.json's period.id is `%s`: the notes and the example describe one period" % (name, a, i, pid)
                   for i, a, _b in blocks if pid and i != pid]
        inside = {n for _i, a, b in blocks for n in range(a, b + 1)}
        front = description_lines(text) if name == "SKILL.md" else set()
        numbers, where = 0, []
        for n, line in enumerate(text.split("\n"), 1):
            if n in inside:
                continue
            if n in front:
                line = re.sub(r'"[^"\n]*"', '""', line)
            for v, rx in values:
                if rx.search(line):
                    errors.append("%s:%d names `%s`, a value of one period (config.example.json holds it): read it from the config, or move the line into a period block" % (name, n, v))
                    line = rx.sub(" ", line)
            named = sorted(set(HALF_OR_QUARTER.findall(line)) | set(YEAR_JOINED.findall(line)))
            if named:
                errors.append("%s:%d names %s: a rule names no half and no quarter (read it from the config's `period`, or move the line into a period block)" % (name, n, " and ".join("`%s`" % x for x in named)))
            found = len(ITEM_NUMBER.findall(line))
            if found:
                numbers += found
                where.append(str(n))
        entry = allowed.get(name) or {}
        want = entry.get("count", 0)
        if numbers != want:
            at = " (line%s %s)" % ("s" if len(where) > 1 else "", ", ".join(where)) if where else ""
            errors.append("%s names %d item or department number(s) outside a period block%s, and %s counts %d: move a new one into a period block or read it from the config; if it is an example of the format, correct the count and say why"
                          % (name, numbers, at, GUARD_FILE, want))
        elif want and not str(entry.get("why") or "").strip():
            errors.append("%s counts %d number(s) for %s and does not say why" % (GUARD_FILE, want, name))
    errors += ["%s counts numbers for `%s`, which is not a file of the skill" % (GUARD_FILE, n) for n in sorted(set(allowed) - seen)]
    return errors


def lint(skill_dir):
    errors = []
    refs = os.path.join(skill_dir, "references")
    doc = read(os.path.join(refs, "knowledge-check.md"))
    anchors = parse_anchors(doc)
    if not anchors:
        errors.append("knowledge-check.md has no pinned-block table")
    example = load_json(os.path.join(refs, "config.example.json"))
    keys = [s["key"] for s in walk_sources(example)]
    for a in anchors:
        if not any(anchors_for([a], k, ANCHOR_KINDS) for k in keys):
            errors.append("the table names source `%s`, which config.example.json does not have" % a["key"])
        refd = [(t, CFG_REF.fullmatch(t)) for t in a["texts"]]
        # a text read from the config must be there, as text, in the example
        errors += ["the table reads `%s`, which config.example.json does not hold as text" % m.group(1)
                   for _t, m in refd if m and not isinstance(rrp.lookup(example, m.group(1)), str)]
        for name in a["files"]:
            path = os.path.join(refs, name)
            if not os.path.exists(path):
                errors.append("the table names `%s`, which is not in references/" % name)
            elif a["kind"] in ("pin", "also", "tab"):
                text = read(path)
                for t, m in refd:
                    if m and not re.search(re.escape(m.group(1)) + r"(?!\w|\.\w)", text):
                        errors.append("the table reads `%s` for `%s`, but %s does not name that key" % (m.group(1), a["key"], name))
                    elif not m and t not in text:
                        errors.append("the table pins `%s` for `%s`, but %s does not name it" % (t, a["key"], name))
        if a["kind"] in ("pin", "also", "tab") and not a["files"]:
            errors.append("the table row for `%s` names no file" % a["key"])
    template = read(os.path.join(refs, "routine-prompt.tmpl"))
    # the example must carry every key the template uses; a null there is a value the owner has to set
    used = sorted(set(rrp.PLACEHOLDER.findall(template)) - set(rrp.builtins()))
    errors += ["config.example.json has no `%s`, which routine-prompt.tmpl uses" % k for k in used if rrp.lookup(example, k) is rrp._MISSING]
    if LOG_TAB not in template or " · ".join(LOG_HEADER) not in template:
        errors.append("routine-prompt.tmpl does not name the `%s` tab with its columns: %s" % (LOG_TAB, " · ".join(LOG_HEADER)))
    described = set(re.findall(r"^### `([A-Z_]+)`", doc, re.M))
    errors += ["knowledge-check.md does not describe `%s`" % c for c in CODES if c not in described]
    errors += ["knowledge-check.md describes `%s`, which the script does not report" % c for c in sorted(described - set(CODES))]
    try:
        import derive_state
        vocab = set(((example.get("sources") or {}).get("main_tracker") or {}).get("status_vocab") or [])
        if vocab != set(derive_state.KNOWN_STATUSES):
            errors.append("config.example.json's status_vocab and derive_state.py's KNOWN_STATUSES differ")
    except ImportError:
        pass
    # the example's own period is sound (its five free texts are placeholders on purpose), and no rule names a period
    errors += ["config.example.json: " + text for subject, text, _d in period_problems(example) if subject.split(".")[-1] not in FREE_TEXT]
    errors += guard_period(skill_dir, example)
    return errors


# ── selftest ────────────────────────────────────────────────────────────────
def _world(tmp):
    """A small company whose sources read exactly as the skill expects. All of it is made up."""
    skill = os.path.join(tmp, "skill")
    refs = os.path.join(skill, "references")
    os.makedirs(refs)
    cfg = {
        "google_account": "gm@example.com", "recipients": ["gm@example.com"], "timezone": "Asia/Taipei", "gm_name": "Ada",
        "sources": {
            "vms": {"id": "doc-vms", "type": "doc", "title": "Strategy"},
            "main_tracker": {"id": "sheet-trk", "type": "sheet", "tab": "H2 items", "max_rows": 100,
                             "columns": ["#", "Item", "狀態"], "status_vocab": ["未開始", "進行中", "完成", "放棄", "暫停"]},
            "okr_kpi_tracker": {"id": "sheet-okr", "type": "sheet", "tabs": {"kpi_dashboard": "KPI Dashboard"}},
            "ledger": {"id": "sheet-led", "type": "sheet"},
            "move_log": {"id": "sheet-log", "type": "sheet", "tab": "Move log"},
            "master": {"id": "doc-master", "type": "doc"},
            "weekly": {"id": "doc-weekly", "type": "doc", "tab": "Weekly 2026"},
            "plan_docs": {"$children": "any", "lob_1_0": {"id": "doc-p1", "title": "Marketing plan"}, "lob_9_0_archived": {"id": "doc-p9"}},
            "core_folder": {"id": "folder-core", "type": "folder"},
            "notes_folder": {"id": "folder-notes", "type": "folder"},
            "pulse": {"subject_prefix": "[Pulse]"},
        },
        "routine": {"trigger_id": "trig-1"},
        "period": {"id": "2026H2", "name": "H2", "end": "2026-12-31",
                   "quarters": [{"name": "Q3", "end": "2026-09-30", "target_column": "Q3 target"},
                                {"name": "Q4", "end": "2026-12-31", "target_column": "Q4 target"}],
                   "blocks": {"vms": "H2 2026 alignment", "plan_docs": "2026-08-06 Refresh", "plan_docs_also": "2026-08-10 Addendum"}},
        "constraints": {"runway_floor_months": 6},
        "knowledge_check": {"epoch_week": "2026-W30"},
    }
    files = {
        "routine-prompt.tmpl": "Brief for {{gm_name}}, rendered {{today_tpe}}.\n=== STEP 2 ===\nTracker {{sources.main_tracker.id}}, tab {{sources.main_tracker.tab}}.\n"
                               "Read \"{{period.blocks.vms}}\" and \"{{period.blocks.plan_docs}}\". Ledger tabs Weeks and Snapshot.\n=== STEP 6 ===\n{{period.name}} ends {{period.end}}.\n"
                               "The `Check log` tab: " + " · ".join(LOG_HEADER) + ".\n",
        "source-map.md": "vms: the block `period.blocks.vms` names. plans: the block `period.blocks.plan_docs` names, and a later one under `period.blocks.plan_docs_also` wins.\n",
        "kpi-map.md": "# KPI map\n\n<!-- period:start 2026H2 -->\n| Tracker # | Metric | Class |\n|---|---|---|\n| 1.03 | Articles | AUTO |\n| 2.01 · 2.02 | Builds | SEMI |\n| — | Runway (months) | AUTO |\n<!-- period:end -->\n",
        "lob-skills-seed.md": "<!-- period:start 2026H2 -->\n| LOB | Items | Instrument skills | Gaps |\n|---|---|---|---|\n"
                              "| 1 | 1.03 | **gm-brief** then `seo-planner` → seo-writer (as-is / to-be) · sales-* | none |\n<!-- period:end -->\n",
        "config.example.json": json.dumps(cfg),
        "knowledge-check.md": "| pin | `vms` | `A row outside the markers is prose` | `nowhere.md` |\n\n" + ANCHORS_START + "\n| Kind | Source key | Text | Named in |\n|---|---|---|---|\n"
                              "| pin | `vms` | `{{period.blocks.vms}}` | `source-map.md` · `routine-prompt.tmpl` |\n"
                              "| pin | `plan_docs.*` | `{{period.blocks.plan_docs}}` | `source-map.md` · `routine-prompt.tmpl` |\n"
                              "| also | `plan_docs.*` | `{{period.blocks.plan_docs_also}}` | `source-map.md` |\n"
                              "| watch | `master` | `Paths that are closed` | `source-map.md` |\n"
                              "| tab | `ledger` | `Weeks` · `Snapshot` | `routine-prompt.tmpl` |\n"
                              "| list | `core_folder` | | `source-map.md` |\n" + ANCHORS_END + "\n\n" + "".join("### `%s`\n" % c for c in CODES),
    }
    for name, text in files.items():
        with open(os.path.join(refs, name), "w", encoding="utf-8") as f:
            f.write(text)
    doc, sheet, folder = [k for k, v in MIME_KIND.items() if v == "doc"][0], [k for k, v in MIME_KIND.items() if v == "sheet"][0], [k for k, v in MIME_KIND.items() if v == "folder"][0]
    live = {
        "files": {"doc-vms": ["Strategy", doc, False], "sheet-trk": ["Tracker", sheet, False], "sheet-okr": ["OKR", sheet, False],
                  "sheet-led": ["Ledger", sheet, False], "sheet-log": ["Move log", sheet, False], "doc-master": ["Master", doc, False],
                  "doc-weekly": ["Weekly", doc, False], "doc-p1": ["Marketing plan", doc, False], "doc-p9": ["Old plan", doc, False],
                  "folder-core": ["Core", folder, False], "folder-notes": ["Notes", folder, False]},
        "sheets": {"sheet-trk": ["H2 items"], "sheet-okr": ["KPI Dashboard"], "sheet-led": ["Weeks", "Snapshot"], "sheet-log": ["Move log", LOG_TAB]},
        "doctabs": {"doc-weekly": ["Weekly 2026"]},
        "docs": {"doc-vms": "# Strategy\n\n## H2 2026 alignment (2026-08-06)\n\ntext\n\n## Vision\n",
                 "doc-p1": "# Marketing\n\n## 2026-08-06 Refresh — aligned\n\n## 2026-08-10 Addendum\n\n## 1. Mandate\n",
                 "doc-master": "# Master\n\n版本 2026-11-07\n\n- Paths that are closed\n\n## How\n\n- **Paths that are closed**:\n  - Skool is gone\n  - no custom GPTs\n- Next item\n",
                 "doc-p9": "# Old plan\n\n## 2026-08-06 Refresh — aligned\n"},
        "folders": {"folder-core": [["Strategy", "doc-vms", doc], ["Master", "short-1", "application/vnd.google-apps.shortcut"]]},
        "tracker": [["#", "Item", "狀態"], ["1.0", "", ""], ["1.01", "About", "進行中"], ["1.02", "Story", "完成"]],
        "kpi": [["Rebased"], ["Function", "Metric", "Tracker #"], ["Mkt", "Articles", "1.03"], ["Sales", "Builds", "2.01/2.02"], ["Fin", "Runway months", "—"]],
        "atlas": ["gm-brief", "seo-planner", "seo-writer", "sales-manager"],
        "routine": {"enabled": True, "prompt": None},
    }
    cfg_path = os.path.join(tmp, "gm.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    return skill, cfg_path, cfg, live


def _respond(call, live, cfg, skill):
    """(ok, response or error) a tool would give for one planned call in the made-up world."""
    a, tool = call["args"], call["tool"]
    wrap = lambda text: json.dumps({"result": text}, ensure_ascii=False)  # noqa: E731
    if tool == T_META:
        f = live["files"].get(a["file_id"])
        if f is None:                       # the tool's own name is in every error text, as it is in the real one
            return False, ("Error calling tool 'get_drive_file_permissions': API error in get_drive_file_permissions: "
                           "<HttpError 404 when requesting https://x/y returned \"File not found: z.\". Details: \"[{'reason': 'notFound'}]\">")
        return True, wrap("File: %s\nID: %s\nType: %s\nModified: 2026-07-01T00:00:00.000Z\nTrashed: %s\n\nSharing Status:" % (f[0], a["file_id"], f[1], f[2]))
    if tool == T_SHEET:
        tabs = live["sheets"][a["spreadsheet_id"]]
        return True, wrap('Spreadsheet: "T" (ID: %s) | Locale: en_US\nSheets (%d):\n' % (a["spreadsheet_id"], len(tabs)) +
                          "\n".join('  - "%s" (ID: %d) | Size: 10x10 | Conditional formats: 0' % (t, i) for i, t in enumerate(tabs)))
    if tool == T_DOCTABS:
        tabs = [{"title": t, "tab_id": "t.%d" % i} for i, t in enumerate(live["doctabs"][a["document_id"]])]
        return True, wrap("Document structure analysis for %s:\n\n%s\n\nLink: https://x" % (a["document_id"], json.dumps({"total_elements": 0, "tabs": tabs}, indent=2)))
    if tool == T_DOC:
        return True, wrap(live["docs"][a["document_id"]])
    if tool == T_FOLDER:
        items = live["folders"][a["folder_id"]]
        more = "\nnextPageToken: abc123" if a["folder_id"] in (live.get("paged") or ()) else ""
        return True, wrap("Found %d items in folder '%s' for gm@example.com:\n" % (len(items), a["folder_id"]) +
                          "\n".join('- Name: "%s" (ID: %s, Type: %s, Size: 1, Created: x, Modified: y) Link: https://z' % tuple(i) for i in items) + more)
    if tool == T_ROWS:
        m = re.search(r"!A(\d+):Z(\d+)$", a["range_name"])
        rows = (live["tracker"] if call["probe"] == "tracker" else live["kpi"])[int(m.group(1)) - 1:int(m.group(2))]
        while rows and not any(c.strip() for c in rows[-1]):
            rows = rows[:-1]                # Sheets leaves a range's empty last rows out
        if not rows:
            return True, wrap("No data found in range '%s'." % a["range_name"])
        return True, wrap("Successfully read %d rows from range '%s':\n" % (len(rows), a["range_name"]) + "\n".join("Row %2d: %r" % (i, row) for i, row in enumerate(rows, 1)))
    if tool == T_ATLAS:
        return True, json.dumps({"artifacts": [{"slug": s, "name": s, "type": "skill"} for s in live["atlas"]], "total": len(live["atlas"]), "truncated": False})
    if tool == kh.T_ROUTINE:
        prompt = live["routine"]["prompt"]
        if prompt is None:
            prompt, _ = rrp.render(read(os.path.join(skill, "references", "routine-prompt.tmpl")), cfg, extra={"today_tpe": "2026-07-13"})
        return True, {"status": 200, "json": json.dumps({"trigger": {"enabled": live["routine"]["enabled"], "derived_state": {"prompt": prompt}}})}
    raise AssertionError("no fake for " + tool)


def selftest():
    checks = 0

    def ok(cond, what):
        nonlocal checks
        assert cond, what
        checks += 1

    def said(fn, *a, **k):
        """(exit code, everything the command printed)"""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            code = fn(*a, **k)
        return code, buf.getvalue()

    def rc(fn, *a, **k):
        return said(fn, *a, **k)[0]

    at = "2026-08-01T10:00:00+08:00"
    with tempfile.TemporaryDirectory() as tmp:
        skill, cfg_path, cfg0, live0 = _world(tmp)
        state = os.path.join(tmp, "state")
        accepted = os.path.join(tmp, "accepted.json")
        serial = [0]

        def run(cfg=None, live=None, deliver=False, drop=(), fail=None, rehearse=False, guarded=True):
            """Plan, answer every call as the hook would save it, and return the run folder."""
            serial[0] += 1
            run_dir = os.path.join(state, "runs", "2026-W31-%03d" % serial[0])
            os.makedirs(run_dir)
            path = cfg_path
            if cfg is not None:
                path = os.path.join(run_dir, "gm.json")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False)
            plan = make_plan(path, state, run_dir, "2026-W31", deliver, at=at, accepted=accepted, skill_dir=skill, rehearse=rehearse)
            with open(os.path.join(run_dir, "plan.json"), "w", encoding="utf-8") as f:
                json.dump(plan, f, ensure_ascii=False)
            if guarded:                 # as the guard leaves it when the session runs the check's command
                with open(os.path.join(run_dir, "guard.log"), "w", encoding="utf-8") as f:
                    f.write("2026-08-01T02:00:00Z ALLOW bash Bash\n")
            for call in plan["calls"]:
                if call["id"] in drop or call["probe"] in drop:
                    continue
                good, val = _respond(call, live or live0, cfg or cfg0, skill)
                if fail and call["probe"] == fail[0] and call["source"] == fail[1] and (len(fail) < 4 or call.get("part") == fail[3]):
                    good, val = False, fail[2]
                ev = {"hook_event_name": "PostToolUse" if good else "PostToolUseFailure", "tool_name": call["tool"], "tool_input": call["args"]}
                ev["tool_response" if good else "error"] = val
                kh.capture(ev, run_dir)
            return run_dir

        def codes(run_dir):
            r, c = judge(run_dir)
            return [f["code"] for f in r.findings if f["status"] == "drift"], r, c

        def copy(x):
            return json.loads(json.dumps(x))

        # the plan is the same every time, and covers what the config names
        plan_a = build_calls(cfg0, anchors_of(skill, cfg0))
        plan_b = build_calls(copy(cfg0), anchors_of(skill, copy(cfg0)))
        ok(plan_a == plan_b, "the same config gives the same plan")
        probes = [c["probe"] for c in plan_a]
        ok(probes.count("meta") == 11 and probes.count("tabs") == 4 and probes.count("doctabs") == 1, "one meta per source, tabs per sheet: %s" % probes)
        ok(probes.count("doc") == 3 and probes.count("folder") == 1 and probes.count("tracker") == 3 and probes.count("kpi") == 2, "docs with a pin, listed folders, each tab's chunks and its look past the end: %s" % probes)
        ok(probes[-2:] == ["atlas", "routine"] and len({c["id"] for c in plan_a}) == len(plan_a), "atlas and the routine close the plan")
        ok(not any(c["source"] == "plan_docs.lob_9_0_archived" for c in plan_a if c["probe"] == "doc"), "an archived plan doc is not read for its pin")
        ranges = [(c["args"]["range_name"], bool(c.get("past"))) for c in plan_a if c["probe"] == "tracker"]
        ok(ranges == [("'H2 items'!A1:Z50", False), ("'H2 items'!A51:Z100", False), ("'H2 items'!A101:Z150", True)], "the tracker is read to max_rows, then once past it: %s" % ranges)
        p0 = make_plan(cfg_path, state, os.path.join(tmp, "p0"), "2026-W31", True, at=at, accepted=accepted, skill_dir=skill)
        ok(p0["allowed_tools"] == ["ToolSearch"], "the session's own allow list names the tool loader and nothing else: %s" % p0["allowed_tools"])

        # the guard's command: every ending but 0 is a refusal, and a run keeps its own copy of the hooks
        import subprocess
        broken = os.path.join(tmp, "broken_hooks.py")
        for what, text in (("ends with 1", "import sys\nsys.exit(1)\n"), ("was half-written", "def broken(:\n"), ("is ended by a signal", "import os, signal\nos.kill(os.getpid(), signal.SIGALRM)\n")):
            with open(broken, "w", encoding="utf-8") as f:
                f.write(text)
            guard_cmd = settings_for(broken)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
            ok(subprocess.run(["/bin/sh", "-c", guard_cmd], input=b"{}", capture_output=True).returncode == 2, "a guard that %s is a refusal, not a pass" % what)
        state_p = os.path.join(tmp, "state-plan")
        run_p = os.path.join(state_p, "runs", "2026-W31-plan")
        ok(rc(main, ["plan", "--config", cfg_path, "--state", state_p, "--run", run_p, "--week", "2026-W31", "--no-deliver"]) == 0, "plan writes a run folder")
        own = load_json(os.path.join(run_p, "settings.json"))["hooks"]
        ok(read(os.path.join(run_p, "hooks.py")) == read(os.path.join(HERE, "knowledge_hooks.py")), "the run folder holds its own copy of the hooks")
        ok(os.path.join(run_p, "hooks.py") in own["PreToolUse"][0]["hooks"][0]["command"] and own["PreToolUse"][0]["hooks"][0]["command"].endswith("guard || exit 2")
           and own["PostToolUse"][0]["hooks"][0]["command"].endswith("capture"), "and the session's settings point at that copy: %s" % own["PreToolUse"][0]["hooks"][0]["command"])
        planned_read = load_json(os.path.join(run_p, "plan.json"))["calls"][0]
        went = subprocess.run(["/bin/sh", "-c", own["PreToolUse"][0]["hooks"][0]["command"]], capture_output=True, env=dict(os.environ, **{kh.ENV_RUN: run_p}),
                              input=json.dumps({"tool_name": planned_read["tool"], "tool_input": planned_read["args"]}).encode())
        ok(went.returncode == 0 and b'"permissionDecision": "allow"' in went.stdout, "through that command a planned read is allowed: %r" % went.stderr[:200])

        # first run: only the watched block, never read yet, is to review
        first = run()
        got, r, c = codes(first)
        ok(got == ["BLOCK_CHANGED"] and c["result"] == "drift" and not r.unverified, "first run: the watched block is to review: %s %s" % (got, r.unverified))
        ok(rc(cmd_compare, first) == 1, "compare exits 1 on drift")
        ok("has not been read against" in read(os.path.join(first, "report.md")), "the report says the block was never read")
        ok(rc(cmd_accept, first, [1], False, None) == 0, "the owner accepts it")
        clean_run = run()
        got, r, c = codes(clean_run)
        ok(got == [] and c == {"to_fix": 0, "to_review": 0, "accepted": 1, "not_checked": 0, "planned": len(plan_a), "result": "clean"}, "then the world is clean: %s %s" % (got, c))
        ok(rc(cmd_compare, clean_run) == 0 and "Nothing drifted" in read(os.path.join(clean_run, "report.md"))
           and "這週沒有要處理的" in read(os.path.join(clean_run, "mail.txt")), "compare exits 0 when clean")

        # one seeded drift per code
        def seeded(code, cfg=None, live=None, fail=None, text=None, n=1):
            got, r, c = codes(run(cfg, live, fail=fail))
            ok(got.count(code) == n and len(got) == n, "%s: wanted %d, got %s (not checked: %s)" % (code, n, got, r.unverified))
            f = next(x for x in r.findings if x["code"] == code)
            ok(f["fix"] and f["class"] == CODES[code] and (text is None or text in f["text"]), "%s: text %r" % (code, f["text"]))
            return r, f

        lv = copy(live0); del lv["files"]["doc-vms"]
        r, f = seeded("SRC_UNREADABLE", live=lv, text="404 File not found")
        ok(not r.unverified and "<url>" not in f["text"] and "https" not in f["text"], "an unreadable source hides nothing else and prints no URL")
        lv = copy(live0); lv["files"]["doc-vms"][2] = True
        seeded("SRC_TRASHED", live=lv, text="Drive bin")
        lv = copy(live0); lv["files"]["doc-master"][1] = [k for k, v in MIME_KIND.items() if v == "sheet"][0]
        seeded("SRC_TYPE", live=lv, text="the config says doc")
        lv = copy(live0); lv["files"]["doc-vms"][0] = "Strategy 2027"
        r, f = seeded("SRC_TITLE", live=lv, text="`Strategy` → `Strategy 2027`")
        ok("It names 2027" in f["text"], "a rename to a later year says so")
        lv = copy(live0); lv["sheets"]["sheet-trk"] = ["2027 H1 items"]
        got, r, c = codes(run(live=lv, drop=("tracker",)))
        ok(sorted(got) == ["TAB_MISSING", "TAB_NEW"], "a renamed tab is one missing and one new: %s" % got)
        lv = copy(live0); lv["sheets"]["sheet-led"] = ["Weeks"]
        def word_of(f):
            """The reply word the mail prints under a finding's card."""
            return cm.REPLY[cm.card_spec(f)["replies"]([f])[0][1]]

        # every kind the check can raise has a card of its own in the mail: the generic card is for a kind added later
        bare = [c for c in sorted(CODES) if cm.variant({"code": c, "data": {}}) not in cm.CARDS and c not in cm.CARDS]
        ok(bare == [], "every finding kind has its card in check_mail.py: %s" % bare)
        ok(all(cm.CARDS[v]["group"] == "start" for v in cm.CARDS if CODES.get(v.split(":")[0]) == "fix"),
           "every card of a kind that is to fix goes first: %s" % [v for v in cm.CARDS if CODES.get(v.split(":")[0]) == "fix" and cm.CARDS[v]["group"] != "start"])

        r, f = seeded("TAB_MISSING", live=lv, text="the skill's reference files")
        ok(f["data"].get("where") == "skill" and cm.variant(f) == "TAB_MISSING:skill" and word_of(f) == "改技能",
           "a tab the skill's own files name is a skill change in the mail: %s" % f["data"])
        lv = copy(live0); lv["sheets"]["sheet-trk"] = ["2027 H1 items"]
        r = codes(run(live=lv, drop=("tracker",)))[1]
        f = next(x for x in r.findings if x["code"] == "TAB_MISSING")
        ok(f["data"].get("where") == "config" and cm.variant(f) == "TAB_MISSING" and word_of(f) == "改設定",
           "a tab the config names is a config edit in the mail: %s" % f["data"])
        # a tab's name is compared exactly, and spacing that is easy to miss is spelled out
        for odd_tab, spelled in (("H2\u3000items", '"H2\\u3000items"'), ("H2 items ", '"H2 items\\u0020"'), ("H2  items", '"H2\\u0020\\u0020items"'),
                                 ("H2\u200bitems", '"H2\\u200bitems"'), ("H2\titems", '"H2\\u0009items"')):
            ok(show(odd_tab) == spelled and json.loads(spelled) == odd_tab, "show() spells %r out, and the spelling reads back as the name: %s" % (odd_tab, show(odd_tab)))
            lv = copy(live0); lv["sheets"]["sheet-trk"] = [odd_tab]
            got, r, c = codes(run(live=lv, drop=("tracker",)))
            new = [f for f in r.findings if f["code"] == "TAB_NEW"]
            ok(sorted(got) == ["TAB_MISSING", "TAB_NEW"] and len(new) == 1 and "`%s`" % spelled in new[0]["text"] and "JSON string" in new[0]["text"] and new[0]["subject"] == odd_tab,
               "a tab renamed only in its spacing is a rename, printed spelled out: %s %s" % (got, [f["text"] for f in new]))
            ok(new and new[0]["data"].get("name") == spelled and new[0]["data"].get("odd") is True and cm.card_spec(new[0])["item"](new[0]).startswith(spelled + "（"),
               "the mail lists a new tab spelled out, and says why: %s" % (new and cm.card_spec(new[0])["item"](new[0])))
            cf = copy(cfg0); cf["sources"]["main_tracker"]["tab"] = json.loads(spelled)
            d = run(cfg=cf, live=lv)
            asked = [x["args"]["range_name"] for x in load_json(os.path.join(d, "plan.json"))["calls"] if x["probe"] == "tracker"]
            ok(codes(d)[0] == [] and all(x.startswith("'%s'!" % odd_tab) for x in asked), "pasted into the config, the spelling is the tab's name: nothing to report, and the read asks for that tab: %s %s" % (codes(d)[0], asked))
        ok(show("進行中") == "進行中" and show("【2027】 H1（草稿）") == "【2027】 H1（草稿）" and tick("a b") == "`a b`" and show('a" b\\') == 'a" b\\', "a name with plain spacing is printed as it is")
        ok(show(' a"b\\') == '"\\u0020a\\"b\\\\"' and json.loads(show(' a"b\\')) == ' a"b\\', "a quote or a backslash in a spelled name is escaped")
        lv = copy(live0); lv["tracker"].append(["1.03", "SEO", "進行\u3000中"])
        r, f = seeded("STATUS_UNKNOWN", live=lv, text='`"進行\\u3000中"`')
        ok(cm.card_spec(f)["item"](f).startswith('"進行\\u3000中"（名字裡') and "出現在 1 列" in cm.card_spec(f)["item"](f),
           "the mail spells a status that hides a character out, as the report does: %s" % cm.card_spec(f)["item"](f))
        cf = copy(cfg0); cf["sources"]["main_tracker"]["status_vocab"] = cf["sources"]["main_tracker"]["status_vocab"] + [json.loads(f["text"].split("`")[1])]
        ok(codes(run(cfg=cf, live=lv))[0] == [], "a status pasted from the report into status_vocab is the cell's status")
        lv = copy(live0); lv["tracker"].append(["1.03", "SEO", " 進行中\u3000"])
        ok(codes(run(live=lv))[0] == [], "a status with a space at an end is the status: the brief trims a cell too")
        lv = copy(live0); lv["tracker"][0] = ["#", "Item ", "Status"]
        r, f = seeded("HEADER_CHANGED", live=lv, text='# · "Item\\u0020" · Status')
        lv = copy(live0); lv["tracker"][0] = ["#", "Item ", "狀態"]
        ok(codes(run(live=lv))[0] == [], "a header that differs only in its spacing is the same header: the brief reads it by eye")
        lv = copy(live0); lv["doctabs"]["doc-weekly"] = ["Weekly 2026", "Weekly 2027"]
        r, f = seeded("TAB_NEW", live=lv, text="Weekly 2027")
        ok("It names 2027" in f["text"] and f["n"] == 1, "a new tab for a later year is flagged as such")
        lv = copy(live0); lv["tracker"][0] = ["#", "Item", "Status"]
        seeded("HEADER_CHANGED", live=lv, text="# · Item · Status")
        lv = copy(live0); lv["docs"]["doc-vms"] = "# Strategy\n\n## Vision\n"
        r, f = seeded("BLOCK_MISSING", live=lv, text="H2 2026 alignment")
        ok("`period.blocks.vms`" in f["text"] and "`period.blocks.vms`" in f["fix"] and "skill change" not in f["fix"], "a missing pin names the config key that holds it: %s" % f["fix"])
        ok(cm.variant(f) == "BLOCK_MISSING" and word_of(f) == "改設定", "a pin the config names is a config edit in the mail: %s" % cm.variant(f))
        lv = copy(live0); lv["docs"]["doc-master"] = "# Master\n\nnothing here\n"
        r = codes(run(live=lv))[1]
        gone = [x for x in r.findings if x["code"] == "BLOCK_MISSING"]
        ok(gone and all(x["data"].get("where") == "skill" and word_of(x) == "改技能" for x in gone),
           "a block the skill's files copy from is a skill change in the mail: %s" % [(x["subject"], x["data"]) for x in gone])
        lv = copy(live0); lv["docs"]["doc-vms"] += "\n## H1 2027 alignment (2027-01-05)\n"
        seeded("BLOCK_NEWER", live=lv, text="H1 2027 alignment (2027-01-05)")
        lv = copy(live0); lv["docs"]["doc-master"] = lv["docs"]["doc-master"].replace("  - no custom GPTs", "  - no custom GPTs\n  - the old tiers are gone")
        seeded("BLOCK_CHANGED", live=lv, text="changed since you accepted it")
        lv = copy(live0); lv["docs"]["doc-master"] = lv["docs"]["doc-master"].replace("- Next item", "- Next item, reworded")
        ok(codes(run(live=lv))[0] == [], "a change outside the watched block is not a finding")
        lv = copy(live0); lv["folders"]["folder-core"].append(["2027 H1 planning", "folder-new", [k for k, v in MIME_KIND.items() if v == "folder"][0]])
        seeded("FOLDER_NEW", live=lv, text="a folder the config does not point at: `2027 H1 planning`")
        lv = copy(live0); lv["tracker"].append(["1.03", "SEO", "延遲"]); lv["tracker"].append(["1.04", "x", "延遲"])
        seeded("STATUS_UNKNOWN", live=lv, text="`延遲` is on 2 tracker row(s)")
        lv = copy(live0); lv["kpi"].append(["Ops", "Events", "3.04"])
        seeded("KPI_UNMAPPED", live=lv, text="3.04")
        lv = copy(live0); lv["kpi"] = [row for row in lv["kpi"] if "Runway" not in " ".join(row)]
        seeded("KPI_GONE", live=lv, text="Runway (months) (a row with no tracker number)")
        ok(kpi_keys([("2.01–2.03", "Builds")]) == {"2.01", "2.02", "2.03"}, "a range in a `Tracker #` cell covers the numbers inside it, as kpi_locate reads it")
        ok(kpi_keys([("2.01·2.02", "Builds"), ("—", "Runway months")]) == {"2.01", "2.02", "metric:runway months"}, "numbers run together, and a row with no number, keep their reading")
        # SKB-153.14: a row with no number is known by its whole metric, in any script, and a merged Metric cell hides no row
        ok(kpi_keys([("—", "Runway (months)"), ("", "Runway months"), ("—", "Runway burn")]) == {"metric:runway months", "metric:runway burn"},
           "two metrics that share a first word stay apart, and punctuation does not part a metric from itself")
        ok(kpi_keys([("—", "營收成長率"), ("—", "ＮＰＳ 分數")]) == {"metric:營收成長率", "metric:nps 分數"} and kpi_keys([("—", "—"), ("", "  ")]) == set(),
           "a metric with no Latin word has a key, and one with no word at all has none")
        # a bracketed note the owner writes after a mapped metric's name does not unmap the row, whatever it says
        noted = lambda note: [[c.replace("Runway months", "Runway months " + note) for c in row] for row in live0["kpi"]]  # noqa: E731
        lv = copy(live0); lv["kpi"] = noted("(floor 9; basis ~1–2 at break-even)")
        ok(codes(run(live=lv))[0] == [], "a dashboard metric that is the mapped name and then a bracketed note is the mapped row")
        lv = copy(live0); lv["kpi"] = noted("of payroll cover")
        ok(sorted(codes(run(live=lv))[0]) == ["KPI_GONE", "KPI_UNMAPPED"], "one that goes on in plain words is another metric, and both are reported")
        pm = lambda mapped, live: pair_metrics(dict.fromkeys(mapped, "x"), {metric_key(m): "y" for m in live}, {metric_key(m): m for m in live})  # noqa: E731
        ok(pm(["metric:runway months"], ["Runway months (floor 9)"]) == {"metric:runway months floor 9": "metric:runway months"}
           and pm(["metric:runway months"], ["Runway"]) == {} and pm(["metric:runway"], ["Runways (floor 9)"]) == {},
           "by whole words, and only when the sheet's metric is the longer one")
        ok(pm(["metric:runway months"], ["Runway (months) (floor 9)"]) and pm(["metric:runway months"], ["Runway months（底線 9）"])
           and pm(["metric:runway months"], ["Runway months [floor 9]"]), "the name's own bracket is stepped over, and a full-width or a square bracket opens a note too")
        ok(pm(["metric:runway months"], ["Runway months floor 9"]) == {} and pm(["metric:runway months"], ["Runway months — floor 9"]) == {}
           and not note_follows(None, 2) and not note_follows("Runway months", 2), "a note that is not in brackets is not taken for one")
        ok(pm(["metric:revenue"], ["Revenue (recurring) growth rate"]) == {} and pm(["metric:revenue"], ["Revenue (recurring) (monthly)"])
           and pm(["metric:revenue"], ["Revenue (net (of tax))"]) == {} and pm(["metric:revenue"], ["Revenue (recurring)*"]) == {},
           "a row that goes on after its note is another metric; two notes pair, and a bracket inside its own kind or a mark after the note does not")
        ok(pm(["metric:runway"], ["Runway (months)", "Runway (burn)"]) == {}, "two rows written so after one mapped name are not paired")
        ok(pm(["metric:net", "metric:net monthly"], ["Net (monthly) (burn)"]) == {}, "and neither is a row two mapped names claim")
        ok(pm(["metric:runway months"], ["Runway months", "Runway months (floor 9)"]) == {}, "a mapped name the dashboard still holds as written claims no other row")
        lv = copy(live0); lv["kpi"] = noted("(floor 9)") + [["Fin", "Runway months (basis 2)", "—"]]
        ok(sorted(codes(run(live=lv))[0]) == ["KPI_GONE", "KPI_UNMAPPED", "KPI_UNMAPPED"], "when two rows are written so after the mapped name, all three are reported")
        lv = copy(live0); lv["kpi"] = noted("(floor 9)") + [["Fin", "Runway months to the raise", "—"]]
        r, f = seeded("KPI_UNMAPPED", live=lv, text="Runway months to the raise")
        ok(f["subject"] == "metric:runway months to the raise", "beside the noted row, a row in plain words is the one new row: %s" % f["subject"])
        lv = copy(live0); lv["kpi"].append(["Ops", "Runway burn", "—"])
        r, f = seeded("KPI_UNMAPPED", live=lv, text="Runway burn (a row with no tracker number)")
        ok(f["subject"] == "metric:runway burn", "a metric that starts with a mapped metric's first word is a row of its own: %s" % f["subject"])
        lv = copy(live0); lv["kpi"] += [["Ops", "", "3.04"], ["", "", ""], ["Ops", "", "—"]]
        r, f = seeded("KPI_UNMAPPED", live=lv, text="3.04")
        ok(f["subject"] == "3.04", "a row whose Metric cell a merge left blank is kept when its tracker number is filled, and a row with neither is not")
        lv = copy(live0); lv["kpi"] = [["Sales", "Builds", "2.01–2.03"] if "Builds" in row else row for row in lv["kpi"]]
        got = codes(run(live=lv))[0]
        ok(got == ["KPI_UNMAPPED"], "a dashboard range covers the mapped 2.02 inside it, so only 2.03 is new: %s" % got)
        ok(kpi_keys([("2.01–2.03 · 2.05", "Builds"), ("２．０４", "Leads")]) == {"2.01", "2.02", "2.03", "2.04", "2.05"},
           "a range inside a list, and a number typed full width, read as kpi_locate reads them")
        ok(kpi_keys([("2.01–2.30", "Builds"), ("2.01–2.030", "Leads")]) == {"2.01", "2.30", "2.030"},
           "a range too wide to be meant, or with ends of different widths, gives its two ends only")
        for cell in ("2.05（P0）", "#2.05", "2.01–2.03–2.05", "2.01–2.03 · 2.05"):
            ok(kpi_keys([(cell, "Builds")]) == kl.expand_ids(cell), "the check reads %s as the brief does" % cell)
        lv = copy(live0); lv["atlas"] = ["gm-brief", "seo-planner", "sales-manager"]
        seeded("SEED_SKILL_GONE", live=lv, text="`seo-writer`")
        lv = copy(live0); lv["atlas"] = ["gm-brief", "seo-planner", "seo-writer"]
        seeded("SEED_SKILL_GONE", live=lv, text="`sales-*`")
        lv = copy(live0); lv["routine"]["prompt"] = "Brief for Ada, rendered 2026-07-13.\n=== STEP 2 ===\nold text\n"
        r, f = seeded("ROUTINE_PROMPT", live=lv, text="under `STEP 2`")
        d = f["data"]
        ok(d.get("step") == "STEP 2" and d.get("first", 0) >= 1 and d.get("changed", 0) >= 1 and d.get("got") == 3,
           "the prompt's difference goes to the mail as numbers, never as the report's English: %s" % d)
        ok(cm.card_spec(f)["item"](f).startswith("有 %d 行不同，第一處在第 %d 行，「STEP 2」那一段" % (d["changed"], d["first"])),
           "the mail says where the prompt differs in 繁體中文: %s" % cm.card_spec(f)["item"](f))
        lv = copy(live0); lv["routine"]["enabled"] = False
        seeded("ROUTINE_OFF", live=lv)
        cf = copy(cfg0); del cf["gm_name"]
        seeded("CFG_PLACEHOLDER", cfg=cf, text="`gm_name`")
        _, _, lacks = compare_prompt("Plans: {{sources.plan_docs.*.id}}", {"sources": {"plan_docs": {"lob_1_0": {"id": "a"}, "lob_2_0": {"title": "no id"}}}}, "")
        ok(lacks == ["sources.plan_docs.lob_2_0.id"], "a plan doc with no id is named by its own key, not by the template's `*`: %s" % lacks)
        same, _, lacks = compare_prompt("Plans: {{sources.plan_docs.*.id}}", {"sources": {"plan_docs": {"lob_1_0": {"id": "a"}, "lob_2_0": "none", "lob_3_0": "b"}}},
                                        'Plans: {"lob_1_0": "a", "lob_2_0": "none", "lob_3_0": "b"}')
        ok(same is True and lacks == [], "a plan doc written as a bare id, or a bare `none`, renders as the check reads it: %s %s" % (same, lacks))
        cf = copy(cfg0); cf["sources"]["old_map"] = {"id": "doc-p9", "type": "doc"}; cf["sources"]["plan_docs"]["lob_7_0"] = {"id": "doc-p9"}
        cf["sources"]["plan_docs"]["lob_5_0_archived"] = {"id": "doc-p9"}; cf["_comment"] = "a note"; cf["sources"]["vms"]["title"] = "<the Doc's name>"
        cf["sources"]["pulse"]["extra"] = "x"
        r, f = seeded("CFG_KEY_UNKNOWN", cfg=cf, n=2)
        ok(sorted(x["subject"] for x in r.findings if x["code"] == "CFG_KEY_UNKNOWN") == ["sources.old_map", "sources.pulse.extra"],
           "notes, archived pointers, placeholder titles and a new key in an open set (plan_docs) are not findings; a new key in a closed one is")

        def with_period(end=None, q0=None, q1=None, **more):
            """The made-up config with another period. The second quarter ends with the period unless q1 says otherwise."""
            c = copy(cfg0)
            if end is not None:
                c["period"]["end"] = end
                c["period"]["quarters"][1]["end"] = end
            if q1 is not None:
                c["period"]["quarters"][1]["end"] = q1
            if q0 is not None:
                c["period"]["quarters"][0]["end"] = q0
            c["period"].update(more)
            return c

        # the period's end (SKB-173): passed, near, and a quarter's end that says nothing
        r, f = seeded("DATE_PASSED", cfg=with_period(end="2026-06-30", q0="2026-03-31"), text="passed 32 days ago")
        ok(f["key"] == "DATE_PASSED:period:end" and "config.README.md" in f["fix"], "a passed period points at the switch list: %s" % f["fix"])
        r, f = seeded("DATE_NEAR", cfg=with_period(end="2026-08-20", q0="2026-06-30"), text="19 days away")
        ok(f["key"] == "DATE_NEAR:period:end" and "config.README.md" in f["fix"], "so does a period about to end: %s" % f["fix"])
        near = [x for x in judge(run(cfg=with_period(end="2026-08-06", q0="2026-06-30")))[0].findings if x["code"] == "DATE_NEAR"]
        ok(len(near) == 1 and near[0]["sig"] != f["sig"], "a nearer date is a new finding even when accepted before")
        ok(codes(run(cfg=with_period(q0="2026-07-31")))[0] == [], "a quarter's end that has passed, with the next one ahead, is nothing to report")
        ok(codes(run(cfg=with_period(q0="2026-08-05")))[0] == [], "nor is a quarter's end that is near")
        ok(horizon_of(cfg0, dt.date(2030, 1, 1)) == 2026 and horizon_of({"period": {"end": "soon"}}, dt.date(2030, 1, 1)) == 2030 and horizon_of({}, dt.date(2031, 5, 5)) == 2031,
           "the horizon is the year the period ends in, or this year when no period says")

        # a period that is not sound is something to fix (CFG_PERIOD): each fault once, by its key
        one_quarter = copy(cfg0); one_quarter["period"]["quarters"] = one_quarter["period"]["quarters"][:1]
        no_ledger = copy(cfg0); no_ledger["sources"]["ledger"]["id"] = "none"
        for what, bad_cfg, subject, text, cause in (
                ("a date that is no date", with_period(end="2026-13-45", q1="2026-12-31"), "period.end", "is not a date written YYYY-MM-DD", "date"),
                ("a date with words round it", with_period(end="ends 2026-12-31", q1="2026-12-31"), "period.end", "is not a date written YYYY-MM-DD", "date"),
                ("a quarter's date that is no date", with_period(q0="Sep 30"), "period.quarters.0.end", "is not a date written YYYY-MM-DD", "date"),
                ("quarters out of order", with_period(q0="2027-01-31"), "period.quarters", "out of order", "order"),
                ("a second quarter that does not end with the period", with_period(q1="2026-11-30"), "period.quarters.1.end", "must be the same date", "order"),
                ("one quarter in place of two", one_quarter, "period.quarters", "exactly two quarters", "shape"),
                ("an id left as the example's placeholder", with_period(id="<the cycle id>"), "period.id", "is not set", "unset"),
                ("a free text left as the example's placeholder", with_period(facts="<the period's thesis>"), "period.facts", "placeholder", "placeholder"),
                ("a source no brief can run without, set to none", no_ledger, "sources.ledger", "no brief can run without", "source"),
                ("an id with a space after it", with_period(id="2026H2 "), "period.id", "has a space before or after it", "space"),
        ):
            got, r, c = codes(run(cfg=bad_cfg))
            bad = [x for x in r.findings if x["code"] == "CFG_PERIOD"]
            ok(got == ["CFG_PERIOD"] and bad[0]["subject"] == subject and text in bad[0]["text"] and bad[0]["class"] == "fix",
               "%s is one thing to fix: %s %s" % (what, got, [x["text"] for x in bad]))
            ok(bad and bad[0]["data"].get("cause") == cause, "%s says what is wrong, for the mail's words: %s" % (what, bad and bad[0]["data"]))
            spec = cm.card_spec(bad[0]) if bad else {}
            ok(bad and (cm.variant(bad[0]) == "CFG_PERIOD:source") == (cause == "source") and spec["why"]([bad[0]]),
               "%s reaches the card for its cause: %s" % (what, bad and cm.variant(bad[0])))
        ok(period_problems(cfg0) == [] and period_problems({}) == [] and period_problems({"period": {}}) == [], "a sound period, and one that is not there at all, raise nothing here")
        ok(period_problems({"period": {"id": None, "end": None, "quarters": None}}) == [], "a null is an absent key, which the routine prompt reports")
        spaced = copy(cfg0); spaced["period"]["blocks"]["vms"] = " H2 2026 alignment"; spaced["period"]["quarters"][1]["target_column"] = "Q4 target\t"; spaced["period"]["end"] = "2026-12-31 "
        ok([k for k, _t, _d in period_problems(spaced)] == ["period.end", "period.quarters.1.target_column", "period.blocks.vms"] and '"\\u0020H2 2026 alignment"' in period_problems(spaced)[2][1]
           and [d["cause"] for _k, _t, d in period_problems(spaced)] == ["space"] * 3 and period_problems(spaced)[2][2]["value"] == '"\\u0020H2 2026 alignment"',
           "a date, a column and a heading with a space at an end are each named, spelled out: %s" % period_problems(spaced))
        for path, value in (("name", "H2 "), ("end", " 2026-12-31"), ("quarters.0.name", " Q3"), ("quarters.0.end", "2026-09-30 "),
                            ("quarters.1.end", "2026-12-31\n"), ("quarters.1.target_column", "Q4 target ")):
            cf = copy(cfg0); node = cf["period"]; steps = path.split(".")
            for t in steps[:-1]:
                node = node[int(t)] if t.isdigit() else node[t]
            node[steps[-1]] = value
            got, r, c = codes(run(cfg=cf))
            ok(got == ["CFG_PERIOD"] and r.findings[0]["subject"] == "period." + path, "`period.%s` with a space at an end is one thing to fix, and nothing else: %s" % (path, [(x["code"], x["subject"]) for x in r.findings]))
        cf = copy(cfg0); cf["period"]["blocks"]["vms"] = " H2 2026 alignment "
        got, r, c = codes(run(cfg=cf))
        ok(got == ["CFG_PERIOD"] and r.findings[0]["subject"] == "period.blocks.vms", "a heading with a space at its ends is one thing to fix, and the Doc is judged against the heading meant: %s" % got)
        # a key the example lists under `period` and the prompt does not use is asked for too: only a local run reads it
        cf = copy(cfg0); del cf["period"]["quarters"][0]["target_column"]
        r, f = seeded("CFG_PLACEHOLDER", cfg=cf, text="a local run of the brief reads")
        ok(f["subject"] == "period.quarters.0.target_column", "the key is named by its path: %s" % f["subject"])
        cf = copy(cfg0); cf["period"]["quarters"][0]["target_column"] = None
        seeded("CFG_PLACEHOLDER", cfg=cf, text="`period.quarters.0.target_column`")
        ok(leaf_paths({"a": {"$n": 1, "b": [1, {"c": 2}]}, "d": 3}, ["x"]) == ["x.a.b.0", "x.a.b.1.c", "x.d"], "a block's values by their paths, notes left out")
        # a source the example names a tab for must name one: a Doc's tabs are read only when a tab is named
        cf = copy(cfg0); del cf["sources"]["weekly"]["tab"]
        d = run(cfg=cf)
        got, r, c = codes(d)
        ok(got == ["CFG_PLACEHOLDER"] and r.findings[0]["subject"] == "sources.weekly.tab" and "cannot tell whether the tab is still there" in r.findings[0]["text"]
           and not any(x["probe"] == "doctabs" for x in load_json(os.path.join(d, "plan.json"))["calls"]),
           "a source with no tab named is something to fix, where it was a tab check dropped in silence: %s" % got)
        cf = copy(cfg0); del cf["sources"]["weekly"]["tab"]; cf["sources"]["weekly"]["authoritative_tab"] = "Weekly 2026"
        d = run(cfg=cf)
        got, r, c = codes(d)
        ok(got == ["CFG_PLACEHOLDER"] and "older key `authoritative_tab`" in r.findings[0]["text"] and r.findings[0]["fix"].startswith("Rename `authoritative_tab` to `tab`")
           and any(x["probe"] == "doctabs" for x in load_json(os.path.join(d, "plan.json"))["calls"]),
           "a name under the older key is asked to move, and its tab is still checked meanwhile: %s" % got)
        cf = copy(cfg0); del cf["sources"]["weekly"]["tab"]; cf["sources"]["weekly"]["id"] = "none"
        ok(codes(run(cfg=cf))[0] == [], "and a source switched off needs none")
        no_log = copy(cfg0); no_log["sources"]["move_log"]["id"] = "none"
        no_log_path = os.path.join(tmp, "no-log.json")
        with open(no_log_path, "w", encoding="utf-8") as fh:
            json.dump(no_log, fh)
        try:
            make_plan(no_log_path, state, os.path.join(tmp, "no-log-run"), "2026-W31", True, at=at, accepted=accepted, skill_dir=skill)
            ok(False, "a delivering run must refuse a move log set to none")
        except ValueError:
            ok(True, "a delivering run refuses a move log set to none")

        # a source the period does not have is `none` (SKB-173): no read is planned for it, and nothing is said
        cf = copy(cfg0); cf["sources"]["notes_folder"]["id"] = "none"; cf["sources"]["plan_docs"]["lob_2_0"] = "none"; cf["sources"]["weekly"]["id"] = " None "
        d = run(cfg=cf)
        planned = load_json(os.path.join(d, "plan.json"))["calls"]
        ok(not any(c["source"] in ("notes_folder", "plan_docs.lob_2_0", "weekly") or any(is_none(v) for v in c["args"].values()) for c in planned),
           "no read is planned for a source set to none: %s" % sorted({c["source"] for c in planned}))
        ok(codes(d)[0] == [] and judge(d)[0].off == ["notes_folder", "plan_docs.lob_2_0", "weekly"], "and nothing is reported about it: %s" % codes(d)[0])
        cf = copy(cfg0); cf["sources"]["master"]["id"] = "none"
        seeded("FOLDER_NEW", cfg=cf, text="the config does not point at: `Master`")   # its file still sits in a listed folder, and is now nobody's

        # the pinned headings come from the config's period.blocks (SKB-173)
        cf = copy(cfg0); cf["period"]["blocks"]["vms"] = "H1 2027 alignment"
        r, f = seeded("BLOCK_MISSING", cfg=cf, text="H1 2027 alignment")
        ok("`period.blocks.vms`" in f["text"], "the heading looked for is the config's: %s" % f["text"])
        cf = copy(cfg0); cf["period"]["blocks"]["vms"] = "none"
        lv = copy(live0); lv["docs"]["doc-vms"] = "# Strategy\n\n## Vision\n"
        d = run(cfg=cf, live=lv)
        ok(codes(d)[0] == [] and not any(c["probe"] == "doc" and c["source"] == "vms" for c in load_json(os.path.join(d, "plan.json"))["calls"]),
           "a block set to none is not looked for, and its Doc is not read for it")
        cf = copy(cfg0); cf["period"]["blocks"]["plan_docs_also"] = "none"
        r, f = seeded("BLOCK_NEWER", cfg=cf, text="2026-08-10 Addendum")
        ok("`period.blocks.plan_docs`" in f["fix"] and "pinned-block table" not in f["fix"], "a newer block is pinned in the config, not in the skill: %s" % f["fix"])
        cf = copy(cfg0); del cf["period"]["blocks"]["plan_docs_also"]
        got, r, c = codes(run(cfg=cf))
        gone = [x for x in r.findings if x["code"] == "CFG_PLACEHOLDER"]
        ok(sorted(got) == ["BLOCK_NEWER", "CFG_PLACEHOLDER"] and gone[0]["subject"] == "period.blocks.plan_docs_also" and "pinned-block table" in gone[0]["text"],
           "a pin whose key the config does not hold is something to fix, never a silent skip: %s" % got)
        for what, value in (("left as a placeholder", "<the heading>"), ("left empty", ""), ("not text", 7)):
            cf = copy(cfg0); cf["period"]["blocks"]["vms"] = value
            got, r, c = codes(run(cfg=cf))
            ok(got == ["CFG_PLACEHOLDER"] and r.findings[0]["subject"] == "period.blocks.vms" and "pinned-block table" in r.findings[0]["text"], "a pin %s is something to fix: %s" % (what, got))
        cf = copy(cfg0); del cf["period"]["blocks"]["vms"]
        got, r, c = codes(run(cfg=cf))
        ok(got == ["CFG_PLACEHOLDER"] and "routine prompt needs" in r.findings[0]["text"], "a key the prompt needs too is reported once, as the prompt's: %s" % got)
        rows_r, keys_r = resolve_anchors([{"kind": "pin", "key": "vms", "texts": ["{{period.blocks.vms}}", "Typed"], "files": []},
                                          {"kind": "pin", "key": "x", "texts": ["{{period.blocks.gone}}"], "files": []},
                                          {"kind": "list", "key": "core_folder", "texts": [], "files": []}], cfg0)
        ok([(a["key"], a["texts"]) for a in rows_r] == [("vms", ["H2 2026 alignment", "Typed"]), ("core_folder", [])] and keys_r == ["period.blocks.gone"]
           and rows_r[0]["from"] == {"H2 2026 alignment": "period.blocks.vms"}, "a table row keeps its typed texts, takes the config's, and a row left with none goes: %s" % rows_r)

        # period notes written for another period (SKB-173): said once a file, and not compared row by row
        lv = copy(live0); lv["kpi"].append(["Ops", "Events", "3.04"]); lv["atlas"] = ["gm-brief"]
        ok(set(codes(run(live=lv))[0]) == {"KPI_UNMAPPED", "SEED_SKILL_GONE"}, "the notes of the config's own period are compared row by row")
        d = run(cfg=with_period(id="2027H1"), live=lv)
        got, r, c = codes(d)
        notes = [x for x in r.findings if x["code"] == "MAP_PERIOD"]
        ok(got == ["MAP_PERIOD", "MAP_PERIOD"] and [x["subject"] for x in notes] == ["kpi-map.md", "lob-skills-seed.md"] and all(x["class"] == "review" for x in notes),
           "notes of another period are one finding a file, and no row of them is compared: %s" % got)
        ok("`2026H2`" in notes[0]["text"] and "`2027H1`" in notes[0]["text"] and "does not use them" in notes[0]["text"], "it names both periods: %s" % notes[0]["text"])
        ok(rc(cmd_compare, d) == 1 and rc(cmd_accept, d, [], True, None) == 0, "the owner accepts it until the notes are rebuilt")
        ok(codes(run(cfg=with_period(id="2027H1"), live=lv))[0] == [], "then it is quiet")
        ok(codes(run(cfg=with_period(id="2027H2"), live=lv))[0] == ["MAP_PERIOD", "MAP_PERIOD"], "and it comes back when the config moves to yet another period")

        # accepted, until the live value changes
        lv = copy(live0); lv["folders"]["folder-core"].append(["Deck 2026", "file-deck", "application/pdf"])
        new_item = run(live=lv)
        ok(codes(new_item)[0] == ["FOLDER_NEW"] and rc(cmd_compare, new_item) == 1, "a new folder item is drift")
        ok(rc(cmd_accept, new_item, [], True, None) == 0, "accept every review finding")
        got, r, c = codes(run(live=lv))
        ok(got == [] and c["accepted"] == 2 and c["result"] == "clean", "an accepted finding is no longer drift: %s %s" % (got, c))
        lv2 = copy(lv); lv2["folders"]["folder-core"][-1][0] = "Deck 2027"
        ok(codes(run(live=lv2))[0] == ["FOLDER_NEW"], "it comes back when the live value changes")
        lv3 = copy(live0); lv3["tracker"].append(["1.03", "SEO", "延遲"])
        fix_run = run(live=lv3); rc(cmd_compare, fix_run)
        ok(rc(cmd_accept, fix_run, [1], False, None) == 1 and codes(run(live=lv3))[0] == ["STATUS_UNKNOWN"], "something to fix cannot be accepted")
        ok(rc(cmd_accept, fix_run, [], False, None) == 2, "accept needs to be told what")
        code, text = said(cmd_report, fix_run)
        ok(code == 0 and "The check ran today (2026-W31)" in text and "It sent no mail. Words the owner types from this report go to `reply --run" in text
           and "TO FIX (1)" in text, "report prints the run's report, and says whose numbers typed words answer: %s" % text[:400])
        os.environ[kh.ENV_RUN] = fix_run
        try:
            ok(rc(cmd_accept, new_item, [], True, None) == 2, "accept refuses inside an unattended run")
        finally:
            del os.environ[kh.ENV_RUN]

        # a call with no result is NOT CHECKED, never clean
        target = next(c for c in plan_a if c["probe"] == "tabs" and c["source"] == "ledger")
        gap = run(drop=(target["id"],))
        got, r, c = codes(gap)
        ok(got == [] and c["result"] == "unverified" and c["not_checked"] == 1 and rc(cmd_compare, gap) == 3, "a missing result is unverified, exit 3: %s" % c)
        ok("NOT CHECKED (1)" in read(os.path.join(gap, "report.md")) and "分頁清單 · 每週紀錄表" in read(os.path.join(gap, "mail.txt")), "the report names what was not checked")
        got, r, c = codes(run(fail=("doc", "vms", "Error calling tool: timed out after 30s")))
        ok(c["result"] == "unverified" and "timed out" in r.unverified[0]["why"], "a passing failure is unverified, not a finding")
        tampered = run()
        saved = load_json(os.path.join(tampered, "results", target["id"] + ".json"))
        saved["response"] = saved["response"].replace("Snapshot", "Snapshots")
        with open(os.path.join(tampered, "results", target["id"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(saved, f)
        ok(codes(tampered)[2]["not_checked"] == 1, "a saved file that does not match the hook's note is not trusted")
        cut = run(); big = [["#", "Item", "狀態"]] + [["1.%02d" % i, "x", "完成"] for i in range(120)]
        lv = copy(live0); lv["tracker"] = big
        ok("more rows than" in codes(run(live=lv))[1].unverified[0]["why"], "a tracker longer than max_rows is not read as complete")
        del cut
        grid = 'Error calling tool: <HttpError 400 when requesting https://x/y returned "Range (\'H2 items\'!A51:Z100) exceeds grid limits. Max rows: 50, max columns: 3">'
        lv = copy(live0); lv["tracker"] = [["#", "Item", "狀態"]] + [["1.%02d" % i, "x", "完成"] for i in range(48)] + [["1.99", "y", "延遲"]]
        got, r, c = codes(run(live=lv, fail=("tracker", "main_tracker", grid, 1)))
        ok(got == ["STATUS_UNKNOWN"] and c["not_checked"] == 0, "a sheet that ends exactly at a chunk is read whole: %s %s" % (got, r.unverified))
        got, r, c = codes(run(fail=("tracker", "main_tracker", grid, 0)))
        ok(c["not_checked"] == 1 and "exceeds grid limits" in r.unverified[0]["why"], "the same error on the first chunk is a read that failed")

        # Sheets leaves a range's empty last rows out: a chunk that comes back short does not end the tab
        lv = copy(live0); lv["tracker"] = [["#", "Item", "狀態"]] + [["1.%02d" % i, "x", "完成"] for i in range(48)] + [["", "", ""], ["1.99", "y", "延遲"]]
        got, r, c = codes(run(live=lv))
        ok(got == ["STATUS_UNKNOWN"] and c["not_checked"] == 0, "a blank row where a chunk ends does not hide the rows below it: %s %s" % (got, r.unverified))
        lv = copy(live0); lv["tracker"] = [["#", "Item", "狀態"]] + [["1.%02d" % i, "x", "完成"] for i in range(99)]
        got, r, c = codes(run(live=lv))
        ok(got == [] and c["not_checked"] == 0, "a tab of exactly max_rows rows is read whole, not called too long: %s %s" % (got, r.unverified))
        lv = copy(live0); lv["kpi"] = lv["kpi"][:2] + [["x", "Filler %d" % i, "9.%02d" % i] for i in range(50)] + lv["kpi"][2:]
        got, r, c = codes(run(live=lv))
        ok("KPI_GONE" not in got and c["not_checked"] == 1 and "more rows than `sources.okr_kpi_tracker.max_rows`" in r.unverified[0]["why"], "KPI rows below the first chunk are not reported as gone: %s %s" % (got, r.unverified))
        cf = copy(cfg0); cf["sources"]["okr_kpi_tracker"]["max_rows"] = 100
        got, r, c = codes(run(cfg=cf, live=lv))
        ok(sorted(set(got)) == ["KPI_UNMAPPED"] and c["not_checked"] == 0, "with max_rows raised the whole KPI tab is read: %s %s" % (sorted(set(got)), r.unverified))
        cf = copy(cfg0); cf["sources"]["main_tracker"]["max_rows"] = "200"
        try:
            run(cfg=cf)
            ok(False, "a max_rows that is not a number must stop the plan")
        except ValueError as e:
            ok("max_rows must be a whole number" in str(e), "a max_rows that is not a number stops the plan")

        # a failed read means "gone" only when Drive says so; the tool's own name is in every error text
        timed_out = "Error calling tool 'get_drive_file_permissions': An unexpected error occurred in get_drive_file_permissions: The read operation timed out"
        got, r, c = codes(run(fail=("meta", "vms", timed_out)))
        ok(got == [] and c["result"] == "unverified" and [u["probe"] for u in r.unverified] == ["meta"], "a metadata read that timed out is not checked, not a source that is gone: %s %s" % (got, r.unverified))
        limited = "Error calling tool 'get_drive_file_permissions': API error in get_drive_file_permissions: <HttpError 403 when requesting https://x/y returned \"User rate limit exceeded.\">"
        got, r, c = codes(run(fail=("meta", "vms", limited)))
        ok(got == [] and c["not_checked"] == 1, "a rate limit is not a closed source: %s" % got)
        closed = limited.replace("User rate limit exceeded.", "The user does not have sufficient permissions for this file.")
        ok(codes(run(fail=("meta", "vms", closed)))[0] == ["SRC_UNREADABLE"], "a 403 about access to the file is a closed source")
        for msg in ("Daily Limit Exceeded", "Request had insufficient authentication scopes.", "Google Drive API has not been used in project 1 before or it is disabled.",
                    "Quota exceeded for quota metric 'Read requests'", "The user has exceeded their Drive storage quota"):
            got, r, c = codes(run(fail=("meta", "vms", limited.replace("User rate limit exceeded.", msg))))
            ok(got == [] and c["not_checked"] == 1 and c["result"] == "unverified", "a 403 that says nothing about the file is not checked, not a closed source (%s): %s" % (msg, got))
        ok(is_permanent(limited.replace("User rate limit exceeded.", "The caller does not have permission")) and not is_permanent(limited.replace(' returned "User rate limit exceeded."', "")),
           "a 403 closes a source only when Google's own message says so")
        ok(not is_permanent("API error in get_drive_file_permissions: <HttpError 500 when requesting x>") and not is_permanent("insufficient permission, not found"), "only Drive's own 403 and 404 say a source is gone")
        lv = copy(live0); lv["paged"] = ["folder-core"]
        got, r, c = codes(run(live=lv))
        ok(got == [] and c["not_checked"] == 1 and "came in pages" in r.unverified[0]["why"], "a folder listing that came in pages is not read as whole: %s" % r.unverified)
        lv = copy(live0); lv["folders"]["folder-core"] = []
        got, r, c = codes(run(live=lv))
        ok(got == [] and c["not_checked"] == 1 and c["result"] == "unverified" and "came back empty" in r.unverified[0]["why"] and "take it out of the config" in r.unverified[0]["why"],
           "an empty folder listing is not read as an empty folder: %s" % r.unverified)
        try:
            parse_folder("No items found in folder 'x'.")
            ok(False, "the tool's own words for an empty listing are not read as an empty folder")
        except ValueError as e:
            ok("came back empty" in str(e), "the tool's own words for an empty listing are not read as an empty folder")

        # names are printed as the source writes them: a name copied from the report is the name the next run finds
        lv = copy(live0); lv["doctabs"]["doc-weekly"] = ["Weekly 2026", "② 週會（新）"]; lv["tracker"][0] = ["#", "Item（正規化）", "狀態"]
        wide = run(live=lv, deliver=True)
        said(cmd_compare, wide, session=True)
        report, mail = read(os.path.join(wide, "report.md")), read(os.path.join(wide, "mail.txt"))
        ok("`② 週會（新）`" in report and "② 週會（新）" in mail and "# · Item（正規化） · 狀態" in mail, "full-width and circled characters are printed as written: %s" % mail)
        cf = copy(cfg0); cf["sources"]["main_tracker"]["columns"] = ["#", "Item（正規化）", "狀態"]; cf["sources"]["weekly"]["tabs"] = {"new": "② 週會（新）"}
        ok(codes(run(cfg=cf, live=lv))[0] == [], "names copied from the report into the config are the names the next run finds")
        sent = load_json(os.path.join(wide, "delivery.json"))["calls"][2]["args"]
        narrow = sent["body"].replace("（", "(").replace("）", ")").replace("②", "2")
        ok(narrow != sent["body"] and kh.decide({"tool_name": kh.T_MAIL, "tool_input": dict(sent, body=narrow)}, wide)[0], "the guard still takes a mail whose wide characters were retyped narrow")

        ok(cm.span([4, 2, 3, 9]) == "2–4, 9" and cm.span([7]) == "7", "the numbers of a card")
        ok(parse_numbers(["2–4,", "9", "11-12."]) == {2, 3, 4, 9, 11, 12} and parse_numbers([]) == set(), "accept takes the numbers as the mail prints them")
        for bad in ("x", "4-2", "1.5"):
            try:
                parse_numbers([bad])
                ok(False, "`%s` is not a number accept takes" % bad)
            except ValueError:
                ok(True, "`%s` is refused" % bad)
        lv = copy(live0); lv["folders"]["folder-core"] += [["Budget deck", "f-1", "application/pdf"], ["Plan 2027", "f-2", "application/pdf"], ["Old notes", "f-3", "application/pdf"]]
        lv["tracker"].append(["1.03", "SEO", "延遲"])
        mixed = run(live=lv, deliver=True)
        said(cmd_compare, mixed)
        mail = read(os.path.join(mixed, "mail.txt"))
        later_at, quick_at = mail.find("第 2 項｜"), mail.find("第 3–4 項｜")
        ok(0 <= later_at < mail.find("Plan 2027") < quick_at < mail.find("Budget deck") < mail.find("Old notes"),
           "an item that names a later period gets its own card, under 只有你知道的事, before the folder's other items: %s" % mail)
        ok("回信寫：接受 3–4" in mail and "回信寫：下一期才用 → 接受 2" in mail, "each card says what to reply, numbered as `accept` takes them: %s" % mail)
        ok(mail_to(mixed) == "gm@example.com", "the run's delivery names the address its mail went to")
        serial_m = [0]

        def msg(body, sent="Mon, 3 Aug 2026 10:15:58 +0200", frm="Ada <gm@example.com>", week="2026-W31", reply=True):
            """A message as get_gmail_message_content returns it: the headers, `--- BODY ---`, the body."""
            serial_m[0] += 1
            head = ["Subject: %s[GM Knowledge Check] %s · 1 件先看" % ("Re: " if reply else "", week), "From: " + frm, "Date: " + sent,
                    "Message-ID: <m%d@example.com>" % serial_m[0]]
            head += ["In-Reply-To: <check@example.com>", "References: <check@example.com>"] if reply else []
            return "\n".join(head + ["To: Ada <gm@example.com>", "", "--- BODY ---", body.replace("\n", "\r\n")])

        code, text = said(cmd_reply, mixed, [msg("1. 看 1\n2. 接受 2\n照建議做\n\nOn Mon, Aug 3, 2026 at 10:11 AM Ada <gm@example.com> wrote:\n> 回信寫：接受 3–4\n")])
        ok(code == 0 and "look    1" in text and "accept  2–4" in text and "not answered: none" in text and "read: reply of 2026-08-03 08:15 UTC · 3 answer(s)" in text
           and 'accept 2–4 --run "%s"' % mixed in text, "a reply is read against the run: its answers, 照建議做 as the cards recommend, the accept to run: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("接受 1\n接受 9\n看 3\n接受 3\n照建議做\n我不接受 2")])
        ok(code == 2 and "it is to fix" in text and "no item 9" in text and "3 is answered twice" in text and "unclear, ask the owner" in text
           and "problem: 2: the owner's own words name it outside a reply word, 「我不接受 2」" in text and "not answered: none" in text
           and "accept  4\n        4 · " in text and 'accept 4 --run' in text,
           "a reply that accepts a finding to fix, names a number the mail has not, answers one twice, or is unclear, is held, and the rest stands: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("看 1\n接受 2\n接受 3 ~ 4")])
        ok(code == 0 and "accept  2–4" in text, "a range written with spaces is a range: %s" % text)
        # review round 1: several replies are read oldest first, and the newest word on a number wins
        first, later = "Mon, 3 Aug 2026 10:15:58 +0200", "Mon, 3 Aug 2026 11:02:00 +0200"
        a, b = msg("看 1\n看 2\n照建議做", sent=first), msg("接受 2", sent=later)
        for files in ([a + "\n\n---\n\n" + b], [b, a]):
            code, text = said(cmd_reply, mixed, files)
            ok(code == 0 and "2 replies read" in text and "changed by a later reply: 2 看 → 接受 (reply of 2026-08-03 09:02 UTC)" in text
               and "look    1\n" in text and "accept  2–4" in text, "a later reply's word on a number replaces an earlier one's, in whatever order the files come: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("看 3\n接受 3", sent=first), msg("看 1\n接受 2\n看 3\n接受 4", sent=later)])
        ok(code == 0 and "problem" not in text and "look    1, 3" in text, "a number held in one reply and answered in a later one is answered: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("看 3", sent=first), msg("看 1\n接受 2\n看 3\n接受 3\n接受 4", sent=later)])
        ok(code == 2 and "look    1\n" in text and "problem: 3 is answered twice: 看 and 接受 (reply of 2026-08-03 09:02 UTC)" in text,
           "a number answered in one reply and held in a later one is in no list: %s" % text)
        # only the owner's replies to this week's mail count, and only as the mail tool returned them
        code, text = said(cmd_reply, mixed, [msg("接受 2–4", frm="Mallory <m@example.org>"), msg("看 1–4", week="2026-W30"),
                                             msg("GM 知識檢查 · 2026-W31\n照建議做", reply=False), msg("看 1\n接受 2–4")])
        ok(code == 0 and "1 reply read" in text and "look    1\n" in text and "accept  2–4" in text
           and "left out: a message of 2026-08-03 08:15 UTC: not from the address the check mail went to" in text
           and "answers the mail of 2026-W30" in text and "not a reply: the check's own mail" in text,
           "someone else's message, a reply to another week's mail and the check's own mail are left out: %s" % text)
        code, text = said(cmd_reply, mixed, ["看 1\n接受 2–4"])
        ok(code == 2 and "no reply from gm@example.com to the 2026-W31 mail was read" in text and "accept" not in text.split("not answered")[0],
           "a reply saved without its headers is not read, and says so: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("謝謝")])
        ok(code == 2 and "the reply holds no reply words" in text and "note from the owner" in text, "a reply with no reply words is not a quiet success: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("接受 2-500")])
        ok(code == 2 and text.count("no item") == 1 and "no item 5–500 in this mail" in text and "accept  2–4" in text,
           "numbers the mail has not are one line: %s" % text)
        quiet_run = run(live=lv)
        said(cmd_compare, quiet_run)
        code, text = said(cmd_reply, quiet_run, [msg("看 1")])
        ok(code == 2 and "the run judged here sent no mail" in text, "a run that sent no mail has no reply to read: %s" % text)
        for name, body in (("r1.txt", a), ("r2.txt", b)):
            with open(os.path.join(tmp, name), "w", encoding="utf-8") as fh:
                fh.write(body)
        code, text = said(main, ["reply", "--run", mixed, "--file", os.path.join(tmp, "r1.txt"), "--file", os.path.join(tmp, "r2.txt")])
        ok(code == 0 and "2 replies read" in text and "accept  2–4" in text, "`reply --file` is given once for each file: %s" % text)
        # the owner's words typed in the session need no sender, and come after every reply
        code, text = said(main, ["reply", "--run", mixed, "--file", os.path.join(tmp, "r1.txt"), "--typed", "看 2; 看 3"])
        ok(code == 0 and "read: words typed here · 2 answer(s)" in text and "look    1–3" in text and "accept  4" in text,
           "typed words are read after the replies: %s" % text)
        code, text = said(cmd_reply, quiet_run, [], "看 1")
        ok(code == 0 and "look    1" in text, "typed words need no mail: %s" % text)
        ok(said(main, ["reply", "--run", mixed])[0] == 2, "reply without --file or --typed says what it needs")
        # review round 2: a word of doubt next to an answer holds the number it names
        code, text = said(cmd_reply, mixed, [msg("看 1\n看 2\n照建議做\n但 4 先不要")])
        ok(code == 2 and "accept  3\n" in text and "problem: 4: the owner's own words name it outside a reply word, 「但 4 先不要」" in text
           and 'accept 3 --run' in text, "照建議做 does not carry a number the owner's own words hold back: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("接受 3–4")], "3 不要接受")
        ok(code == 2 and "accept  4\n" in text and "problem: 3:" in text and 'accept 4 --run' in text, "typed words that doubt a number hold it: %s" % text)
        code, text = said(cmd_reply, mixed, [msg("但 4 先不要", sent=first), msg("看 1\n接受 2–4", sent=later)])
        ok(code == 0 and "accept  2–4" in text, "a later reply's clear answer settles a number an earlier note held: %s" % text)
        # typed words answer the run whose report the owner read
        code, text = said(cmd_reply, mixed, [], "看 1", picked="week", latest=quiet_run)
        ok(code == 2 and "the words typed here were not read" in text and "look" not in text.split("not answered")[0],
           "typed words are not read against the mailed run when a newer run's report is what `report` shows: %s" % text)
        code, text = said(cmd_reply, mixed, [], "看 1", picked="week", latest=mixed)
        ok(code == 0 and "look    1\n        1 · " in text, "typed words are read when the run judged is the one `report` shows: %s" % text)
        # a week whose mailing run is gone has no stand-in
        gstate = os.path.join(tmp, "gone")
        shutil.copytree(mixed, os.path.join(gstate, "runs", "2026-W31-900"))
        ok(run_of_week(gstate, "2026-W31").endswith("2026-W31-900"), "a week that sent no mail answers to its newest run")
        with open(os.path.join(gstate, "2026-W31.mailed"), "w", encoding="utf-8") as fh:
            fh.write("x")
        try:
            run_of_week(gstate, "2026-W31")
            ok(False, "a week whose mailing run is gone must not be read against another run")
        except SystemExit as e:
            ok("the run that sent the 2026-W31 mail is no longer under" in str(e), "a week whose mailing run is gone says so: %s" % e)
        with open(os.path.join(gstate, "runs", "2026-W31-900", "mail.sent"), "w", encoding="utf-8") as fh:
            fh.write("x")
        code, text = said(main, ["report", "--week", "2026-W31", "--state", gstate])
        ok(code == 0 and "It sent the 2026-W31 mail: a reply to that mail answers these numbers." in text and "2026-W31-900" in text,
           "report --week shows the run that mailed, and says so: %s" % text[:300])
        fj = load_json(os.path.join(mixed, "findings.json"))
        order = [(f["n"], f["code"], f["ask"]["group"], f["data"].get("later")) for f in fj["findings"] if f["status"] == "drift"]
        ok(order == [(1, "STATUS_UNKNOWN", "start", None), (2, "FOLDER_NEW", "facts", True), (3, "FOLDER_NEW", "quick", False), (4, "FOLDER_NEW", "quick", False)],
           "findings.json numbers the findings as the mail shows them, each with its group: %s" % order)
        ok("report.md" not in mail and str(tmp) not in mail, "the mail names no path on the laptop")
        ok(said(main, ["accept", "x", "--run", mixed])[0] == 2, "accept says so when a number is not one")
        code, text = said(main, ["accept", "3–4", "--run", mixed])
        ok(code == 0 and "accepted 2 finding(s)" in text, "a range typed as the mail prints it is accepted: %s" % text)

        # the session's second chance, then the delivery
        lv = copy(live0); lv["tracker"].append(["1.03", "SEO", "延遲"])
        d_run = run(live=lv, deliver=True, drop=(target["id"],))
        code, text = said(cmd_compare, d_run, session=True)
        ok(code == 0 and text.startswith("REPEAT 1 call(s)") and target["tool"] in text and not os.path.exists(os.path.join(d_run, "delivery.json")), "first pass asks for the missing call again")
        code, text = said(cmd_compare, d_run, session=True)
        d = load_json(os.path.join(d_run, "delivery.json"))
        ok(code == 0 and "RESULT unverified" in text and [x["id"] for x in d["calls"]] == ["write", "readback", "mail"], "second pass delivers what it has")
        ok(d["range"] == "'Check log'!A3:H3" and d["row"][:3] == ["2026-W31", d["row"][1], "unverified"] and d["row"][3:] == ["1", "0", "1", "1", "%d/%d" % (len(plan_a) - 1, len(plan_a))], "the row: %s" % d["row"])
        ok(not any("," in cell for cell in d["row"]) and len(d["row"]) == len(LOG_HEADER), "no cell holds a comma (the cloud reads the tab as unquoted CSV)")
        mail = d["calls"][2]["args"]
        ok(mail["to"] == "gm@example.com" and mail["subject"] == "[GM Knowledge Check] 2026-W31 · 2 件先看", "the mail: %s" % mail["subject"])
        ok(mail["body"] == kh.squash(mail["body"]) and "延遲" in mail["body"] and "我的建議：" in mail["body"], "the body is in its printed form: one space between words, no stray line ends")
        send = d["calls"][2].get("send") or {}
        ok(send.get("body_format") == "html" and send.get("body", "").startswith("<div") and "延遲" in send["body"] and send["body"].count(cm.ORANGE) == 1
           and set(send) == {"body", "body_format"} and kh.sent_form(d["calls"][2]) == dict(mail, **send),
           "the delivery carries the HTML the guard sends in the text's place, and nothing else: %s" % sorted(send))
        for call in d["calls"]:
            ok(kh.decide({"tool_name": call["tool"], "tool_input": call["args"]}, d_run)[0], "the guard allows the delivery's %s" % call["id"])
        ok(said(cmd_receipt, d_run)[0] == 1, "no read-back: the receipt is not ok")
        back = json.dumps({"result": "Successfully read 1 rows from range 'x':\nRow  1: %r" % d["row"]}, ensure_ascii=False)
        kh.capture({"hook_event_name": "PostToolUse", "tool_name": T_ROWS, "tool_input": d["calls"][1]["args"], "tool_response": back}, d_run)
        code, text = said(cmd_receipt, d_run)
        ok(code == 1 and "the mail was not sent" in text, "the row is back but the mail is not sent: not ok")
        kh.capture({"hook_event_name": "PostToolUse", "tool_name": kh.T_MAIL, "tool_input": mail, "tool_response": "Email sent! Message ID: 1"}, d_run)
        code, text = said(cmd_receipt, d_run)
        ok(code == 0 and "week=2026-W31 status=ok result=unverified to_fix=1 to_review=0 not_checked=1 mail=sent" in text, "then the receipt is ok: %s" % text)
        ok(load_json(os.path.join(d_run, "receipt.json"))["status"] == "ok" and os.path.exists(os.path.join(state, "2026-W31.mailed")), "the receipt file and the week's mail stamp")
        again = run(live=lv, deliver=True)
        said(cmd_compare, again, session=True)
        d2 = load_json(os.path.join(again, "delivery.json"))
        ok(d2["mail"] == "earlier" and [x["id"] for x in d2["calls"]] == ["write", "readback"], "a second run in the week sends no second mail")
        ok(not kh.decide({"tool_name": kh.T_MAIL, "tool_input": mail}, again)[0], "and the guard would refuse one")
        wrong = json.dumps({"result": "Successfully read 1 rows from range 'x':\nRow  1: %r" % (d2["row"][:2] + ["clean"] + d2["row"][3:])}, ensure_ascii=False)
        kh.capture({"hook_event_name": "PostToolUse", "tool_name": T_ROWS, "tool_input": d2["calls"][1]["args"], "tool_response": wrong}, again)
        ok(said(cmd_receipt, again)[0] == 1, "a row that reads back differently is not ok")
        quiet = run(deliver=True)
        code, text = said(cmd_compare, quiet, session=True)
        ok(load_json(os.path.join(quiet, "delivery.json"))["mail"] == "none" and "send the one mail" not in text, "a clean week writes its row and sends nothing")
        lv = copy(live0); lv["sheets"]["sheet-log"] = ["Move log"]
        no_tab = run(live=lv, deliver=True)
        code, text = said(cmd_compare, no_tab, session=True)
        ok("CANNOT DELIVER" in text and load_json(os.path.join(no_tab, "receipt.json"))["status"] == "fail" and not os.path.exists(os.path.join(no_tab, "delivery.json")), "no log tab: nothing is delivered")
        bad = copy(cfg0); del bad["knowledge_check"]
        try:
            run(cfg=bad, deliver=True)
            ok(False, "a delivering plan needs epoch_week")
        except ValueError as e:
            ok("epoch_week" in str(e), "a delivering plan needs epoch_week")
        bare = run(live=lv, deliver=True, guarded=False)
        code, text = said(cmd_compare, bare, session=True)
        ok(text.startswith("STOP") and not os.path.exists(os.path.join(bare, "delivery.json")) and load_json(os.path.join(bare, "receipt.json"))["status"] == "fail", "a session without the hooks is given nothing to write or send")
        ok(rc(cmd_compare, bare) == 0 and os.path.exists(os.path.join(bare, "findings.json")), "the same folder still compares by hand")
        rehearsal = run(live=lv, deliver=True, rehearse=True)
        code, text = said(cmd_compare, rehearsal, session=True)
        ok("This is a rehearsal" in text and os.path.exists(os.path.join(rehearsal, "delivery.json")), "a rehearsal plans the row and the mail without a log tab")
        ok(not kh.decide({"tool_name": kh.T_WRITE, "tool_input": load_json(os.path.join(rehearsal, "delivery.json"))["calls"][0]["args"]}, rehearsal)[0], "and its guard stops the write")
        report_only = run()
        code, text = said(cmd_compare, report_only, session=True)
        ok("Report-only run" in text and "KNOWLEDGE-CHECK week=2026-W31 result=clean report-only" in text, "a report-only session is told to stop")
        ok("STEP 1. Make these %d calls" % len(plan_a) in prompt_text(load_json(os.path.join(report_only, "plan.json"))), "the prompt lists every call")

        # the gate, on the config's clock
        def gate(when, force=False, cfg=cfg0):
            return due_answer(cfg, state, when, force)

        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        gate2 = lambda when: due_answer(cfg0, empty, when)  # noqa: E731
        ok(gate2("2026-11-19T12:00:00+08:00").startswith("none|2026-W47|not due before Fri 16:00"), "Thursday: not due: " + gate2("2026-11-19T12:00:00+08:00"))
        ok(gate2("2026-11-20T15:59:00+08:00").startswith("none|2026-W47|"), "Friday 15:59: not due")
        ok(gate2("2026-11-20T16:01:00+08:00").startswith("start|2026-W47|due since Fri 16:00"), "Friday 16:01: due")
        ok(gate2("2026-11-20T09:01:00+01:00").startswith("start|2026-W47|"), "the same moment on an Amsterdam clock: due")
        ok(gate2("2026-11-22T23:00:00+08:00").startswith("start|2026-W47|"), "Sunday: still due")
        ok(gate2("2026-11-23T08:59:00+08:00").startswith("start|2026-W47|"), "Monday 08:59: last week is still owed")
        ok(gate2("2026-11-23T09:01:00+08:00").startswith("none|2026-W48|not due"), "Monday 09:01: last week's window is closed")
        ok(gate2("2027-01-01T17:00:00+08:00").startswith("start|2026-W53|"), "a Friday in ISO week 53")
        ok(due_answer(cfg0, empty, "2026-11-18T10:00:00+08:00", True).startswith("start|2026-W47|forced"), "a forced run starts on any day")
        open(os.path.join(empty, "2026-W47.done"), "w").close()
        ok(gate2("2026-11-20T16:01:00+08:00") == "none|2026-W47|done", "a done week is not run again")
        os.remove(os.path.join(empty, "2026-W47.done")); open(os.path.join(empty, "2026-W47.gaveup"), "w").close()
        ok(gate2("2026-11-20T18:01:00+08:00") == "none|2026-W47|gave up", "a week that gave up is left alone")
        late = copy(cfg0); late["knowledge_check"]["due"] = {"weekday": "Mon", "time": "09:30", "catch_up_hours": 24}
        ok(due_answer(late, empty, "2026-11-25T10:00:00+08:00") == "none|2026-W48|the catch-up window closed", "a custom window closes")
        ok(last_week(cfg0, "2026-11-23T10:00:00+08:00") == "2026-W47" and last_week(cfg0, "2027-01-04T10:00:00+08:00") == "2026-W53", "last week, across the year end")
        ok(log_row_number(cfg0, "2026-W30") == 2 and log_row_number(cfg0, "2026-W31") == 3 and log_row_number({"knowledge_check": {"epoch_week": "2026-W52"}}, "2027-W01") == 4, "one fixed row per ISO week, across the year end")

        # parsers on the shapes the tools return
        ok(parse_rows('Successfully read 2 rows from range x:\nRow  1: [\'a\', "b\'c"]\nRow  2: []') == [["a", "b'c"], []], "rows are read as the tool prints them")
        for what, text in (("a cut read", "Successfully read 74 rows:\nRow  1: ['a']\n... and 24 more rows"),
                           ("a read with fewer rows than the tool says", "Successfully read 3 rows from range x:\nRow  1: ['a']\nRow  2: ['b']\nRow 3 - ['c']"),
                           ("a text that is no sheet read", "Found 2 items")):
            try:
                parse_rows(text)
                ok(False, "%s must raise" % what)
            except ValueError:
                ok(True, "%s raises" % what)
        ok(parse_rows("No data found in range 'x' for gm@example.com.") == [], "an empty range is no rows")
        ok(gw_text([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]) == "a\nb" and gw_text('{"result":"x"}') == "x" and gw_text("plain") == "plain", "result shapes")
        ok(headings("## 0\\. A &amp; B\n### [7.1 Mkt — ](https://x) c\ntext") == [(2, "0. A & B"), (3, "7.1 Mkt — c")], "headings lose their markdown")
        toc = "- Paths that are closed\n\n## How\n\n- **Paths that are closed**:\n  - a\n  - b\n- next\n"
        ok(extract_block(toc, "Paths that are closed") == "- **Paths that are closed**:\n  - a\n  - b", "the block is the fullest match, not a contents line")
        ok(extract_block("# A\n\n## Who decides\n\ntext\n\n### sub\n\nmore\n\n## Next\n", "Who decides").endswith("more") and extract_block("# A\n", "nope") is None, "a heading's block runs to the next heading of its level")
        ok(period_in("H2 2026 alignment") == (2026, 2) and period_in("2027 H1 planning") == (2027, 1) and period_in("SH2 2026") is None, "periods")
        ok(short_err('Error: <HttpError 404 when requesting https://a/b?c returned "Requested entity was not found.". Details') == "404 Requested entity was not found.", "errors print no URL")
        ok(seed_names(read(os.path.join(skill, "references", "lob-skills-seed.md"))) == ({"gm-brief", "seo-planner"}, {"seo-writer", "as-is", "to-be"}, {"sales"}), "seed names")

        # lint: the table, the example config and the catalogue stay in step
        ok(lint(skill) == [], "the made-up skill lints clean: %s" % lint(skill))
        pstate = os.path.join(tmp, "prune")
        for name in ["2026-W40-%03d" % i for i in range(6)] + ["2026-W31-001"]:
            os.makedirs(os.path.join(pstate, "runs", name), exist_ok=True)
        for name, age in (("2026-W38-000", 3), ("2026-W36-000", 20)):     # two runs that sent their mail
            stamp = os.path.join(pstate, "runs", name, "mail.sent")
            os.makedirs(os.path.dirname(stamp), exist_ok=True)
            with open(stamp, "w", encoding="utf-8") as fh:
                fh.write("x")
            when = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=age)).timestamp()
            os.utime(stamp, (when, when))
        prune_runs(pstate, 4, os.path.join(pstate, "runs", "2026-W31-001"))
        left = sorted(os.listdir(os.path.join(pstate, "runs")))
        ok(left == ["2026-W31-001", "2026-W38-000", "2026-W40-002", "2026-W40-003", "2026-W40-004", "2026-W40-005"],
           "old run folders go; the newest four, the current one and a run whose mail can still be answered stay: %s" % left)
        refs = os.path.join(skill, "references")
        for name, old, new, want in (("source-map.md", "`period.blocks.vms` names", "`period.blocks.vmz` names", "does not name that key"),
                                     ("knowledge-check.md", "{{period.blocks.plan_docs_also}}", "{{period.blocks.addendum}}", "does not hold as text"),
                                     ("routine-prompt.tmpl", "{{gm_name}}", "{{gm_title}}", "has no `gm_title`"),
                                     ("routine-prompt.tmpl", "ran_at_utc", "ran_at", "does not name the `Check log` tab"),
                                     ("knowledge-check.md", "### `DATE_NEAR`", "### `DATE_SOON`", "does not describe `DATE_NEAR`"),
                                     ("knowledge-check.md", "| `vms` |", "| `vmz` |", "config.example.json does not have")):
            before = read(os.path.join(refs, name))
            with open(os.path.join(refs, name), "w", encoding="utf-8") as f:
                f.write(before.replace(old, new))
            errs = lint(skill)
            ok(any(want in e for e in errs), "lint catches %s in %s: %s" % (new, name, errs))
            with open(os.path.join(refs, name), "w", encoding="utf-8") as f:
                f.write(before)
        # no rule names a period (SKB-173): outside a marked block, a half, a quarter, a period value the
        # example holds or an uncounted item number fails lint, by file and line
        sm = os.path.join(refs, "source-map.md")
        base = read(sm)

        def linted(extra):
            """lint with `extra` added to source-map.md, which is then put back."""
            with open(sm, "w", encoding="utf-8") as f:
                f.write(base + extra)
            try:
                return lint(skill)
            finally:
                with open(sm, "w", encoding="utf-8") as f:
                    f.write(base)

        for what, extra, want in (
                ("a half", "The H2 tracker is the status source.\n", "references/source-map.md:2 names `H2`"),
                ("a quarter", "Count the days to Q3 end.\n", "references/source-map.md:2 names `Q3`"),
                ("a half the example does not hold", "Plan for H1 next.\n", "references/source-map.md:2 names `H1`: a rule names no half"),
                ("a half joined to its year", "Read the 2027H1 tracker first.\n", "references/source-map.md:2 names `2027H1`: a rule names no half"),
                ("a quarter joined to a fiscal year", "Judge against FY26Q3.\n", "references/source-map.md:2 names `FY26Q3`"),
                ("a quarter written before its year", "Close 3Q26 first.\n", "references/source-map.md:2 names `3Q26`"),
                ("a period value", "Read the 2026-08-06 Refresh block.\n", "references/source-map.md:2 names `2026-08-06 Refresh`, a value of one period"),
                ("a tab that carries a period", "Read the tab H2 items.\n", "references/source-map.md:2 names `H2 items`, a value of one period"),
                ("an item number", "Evidence for 4.05 is the course tracker.\n", "references/source-map.md names 1 item or department number(s) outside a period block (line 2)"),
                ("a family of items", "CRM deals for 2.x.\n", "references/source-map.md names 1 item or department number(s)"),
                ("a department number", "LOB 4.0 owns it.\n", "references/source-map.md names 1 item or department number(s)"),
                ("a quarter written before its year", "The Q3FY26 plan.\n", "references/source-map.md:2 names `Q3FY26`"),
                ("a half written before a four-digit year", "Targets for H22027.\n", "references/source-map.md:2 names `H22027`"),
                ("a block left open", "<!-- period:start 2026H2 -->\nnotes\n", "the period block opened on line 2 is never closed"),
                ("a block of another period than the example's", "<!-- period:start 2027H1 -->\nnotes\n<!-- period:end -->\n", "references/source-map.md:2 is stamped `2027H1`"),
                ("a mark written loosely", "<!-- period:begin 2026H2 -->\n", "line 2 is a period mark that is not written"),
        ):
            errs = linted(extra)
            ok(any(want in e for e in errs), "lint catches %s: %s" % (what, errs))
        for what, extra in (
                ("inside a marked block", "<!-- period:start 2026H2 -->\nThe H2 tracker: Q3 target, 2026-08-06 Refresh, items 4.05 and 2.x, LOB 4.0.\n<!-- period:end -->\n"),
                ("a cell address", "Header in A1:H1, total in Sheet!Q4, anchor $H$2, range H2:K9.\n"),
                ("an id that only holds such letters", "File 12Q3ab and a26H1, cell A12Q3, week 2026-W45, 120H2 rows.\n"),
                ("a cell address that looks like a period before its year", "Total in H226, range A2:H22026, cell Sheet!Q32026, a wait of 1h30.\n"),
                ("a version or a longer number", "zynkr-gm 1.22.0 reads 12.50 rows; v2.05x; 0.75; step 3.1.\n"),
                ("a mark quoted in a sentence", "A block opens with `<!-- period:start <id> -->` and closes with `<!-- period:end -->`.\n"),
        ):
            errs = linted(extra)
            ok(errs == [], "lint lets %s be: %s" % (what, errs))
        ok(HALF_OR_QUARTER.findall("H1 H2 Q1 Q4 Q5 H3 SH2 H2O AQ3 A1:H1 x!Q4 H2:K9 (Q3)") == ["H1", "H2", "Q1", "Q4", "Q3"], "a half or a quarter is a word of its own")
        ok(YEAR_JOINED.findall("2027H1 FY26Q3 FY2027H2 26Q4 1H27 3Q2026 2HFY27 2026 H2 12Q3ab a26H1 2027H3 5Q26 2026-W45") == ["2027H1", "FY26Q3", "FY2027H2", "26Q4", "1H27", "3Q2026", "2HFY27"],
           "a half or a quarter joined to its year, either way round")
        ok(YEAR_JOINED.findall("Q3FY26 H2FY2026 CY26Q3 H22026 Q4CY27 2HCY27 H226 x!H22026 A2:H22026 $Q$32026 H22026:K9 2026h2 1h30 Q52026")
           == ["Q3FY26", "H2FY2026", "CY26Q3", "H22026", "Q4CY27", "2HCY27"], "and written before its year, with a year mark or four digits")
        ok(ITEM_NUMBER.findall("2.08 2.x 4.0 1.22.0 v2.05 12.50 0.75 3.1 2.08. (4.01–4.03) #2.05") == ["2.08", "2.x", "4.0", "2.08", "4.01", "4.03", "2.05"], "an item or department number, and not a version")
        ok(period_blocks("a\n<!-- period:start 2026H2 -->\nb\n<!-- period:end -->\nc\n<!-- period:start X -->\n<!-- period:end -->\n") == ([("2026H2", 2, 4), ("X", 6, 7)], []), "period blocks by their lines")
        ok(period_values(cfg0)[:2] == ["2026-08-10 Addendum", "2026-08-06 Refresh"] and "H2 items" in period_values(cfg0) and "Q3 target" in period_values(cfg0)
           and "KPI Dashboard" not in period_values(cfg0), "the example's period values: everything under period, and the tabs that carry a period: %s" % period_values(cfg0))

        skill_md = os.path.join(skill, "SKILL.md")

        def with_skill(front, more=""):
            """lint with a SKILL.md whose description is `front`, and `more` as the lines after it."""
            with open(skill_md, "w", encoding="utf-8") as f:
                f.write("---\nname: gm\ndescription: >-\n  %s\n%s---\n\n# gm\n" % (front, more))
            try:
                return lint(skill)
            finally:
                os.remove(skill_md)

        ok(with_skill('Reads the tracker. Trigger on "H2 進度盤點", "Q3 review".') == [], "a user's quoted words in the description may name a half")
        errs = with_skill('Reads the H2 tracker. Trigger on "GM brief".')
        ok(any("SKILL.md:4 names `H2`" in e for e in errs), "the description's own words may not: %s" % errs)
        errs = with_skill('Reads the tracker. Trigger on "H2 進度盤點".', 'input: "For the H2 tracker and item 2.08."\n')
        ok(any("SKILL.md:5 names `H2`" in e for e in errs) and any("SKILL.md names 1 item or department number(s)" in e for e in errs),
           "a quoted value of another key is the skill's own text, not a user's words: %s" % errs)
        ok(description_lines("---\nname: x\ndescription: >-\n  one\n\n  two\ninput: \"q\"\n---\nbody\n") == {3, 4, 5, 6}
           and description_lines("---\ndescription: \"one line\"\nname: x\n---\n") == {2} and description_lines("no front matter\n") == set(),
           "the description's lines: its key's line and the indented lines under it")

        guard = os.path.join(skill, "scripts", "period_guard.json")
        os.makedirs(os.path.dirname(guard))

        def with_guard(numbers, extra):
            """lint with a count of examples for the skill's files, and `extra` added to source-map.md."""
            with open(guard, "w", encoding="utf-8") as f:
                json.dump({"numbers": numbers}, f)
            try:
                return linted(extra)
            finally:
                os.remove(guard)

        one = "A row's number looks like `2.08`.\n"
        counted = {"references/source-map.md": {"count": 1, "why": "one example of the format"}}
        ok(with_guard(counted, one) == [], "an example of the format, counted with its reason, passes")
        ok(any("names 2 item or department number(s) outside a period block (lines 2, 3)" in e and "counts 1" in e for e in with_guard(counted, one + "And 4.05 is the course.\n")), "one more than counted fails, and the lines are named")
        ok(any("names 0 item or department number(s)" in e and "counts 1" in e for e in with_guard(counted, "")), "and so does one fewer: the count is exact")
        ok(any("does not say why" in e for e in with_guard({"references/source-map.md": {"count": 1}}, one)), "a count with no reason fails")
        ok(any("not a file of the skill" in e for e in with_guard({"references/gone.md": {"count": 1, "why": "x"}}, "")), "a count for a file the skill does not have fails")
    print("knowledge_check.py selftest: all checks passed (%d)" % checks)
    return 0


# ── command line ────────────────────────────────────────────────────────────
def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--selftest"]:
        try:
            return selftest()
        except AssertionError as e:
            print("SELFTEST FAILED: %s" % e, file=sys.stderr)
            return 1
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("due")
    p.add_argument("--config", default=default_config()); p.add_argument("--state", default=default_state())
    p.add_argument("--at"); p.add_argument("--force", action="store_true")
    p = sub.add_parser("plan")
    p.add_argument("--config", default=default_config()); p.add_argument("--state", default=default_state())
    p.add_argument("--run"); p.add_argument("--week"); p.add_argument("--at"); p.add_argument("--attempt", type=int, default=1)
    p.add_argument("--no-deliver", action="store_true"); p.add_argument("--print", action="store_true", dest="show")
    p.add_argument("--rehearse", action="store_true", help="plan the row and the mail, and have the guard stop both once they match")
    p = sub.add_parser("report")
    p.add_argument("--run"); p.add_argument("--week", help="the week in the mail's subject; shows the run that mailed it")
    p.add_argument("--state", default=default_state())
    p = sub.add_parser("row", help="the Check log range that holds one week's row (default: last week)")
    p.add_argument("--config", default=default_config()); p.add_argument("--week"); p.add_argument("--at")
    for name in ("prompt", "compare", "receipt"):
        p = sub.add_parser(name)
        p.add_argument("--run", required=True)
        if name == "compare":
            p.add_argument("--session", action="store_true")
    p = sub.add_parser("accept")
    p.add_argument("numbers", nargs="*", help="findings' numbers as the report prints them: 5, or a range such as 2–4")
    p.add_argument("--run"); p.add_argument("--state", default=default_state())
    p.add_argument("--review", action="store_true", help="every finding that is to review"); p.add_argument("--code")
    p = sub.add_parser("reply", help="read the owner's reply to the check's mail: what each answer asks (SKB-174)")
    p.add_argument("--file", action="append", default=[],
                   help="messages as the mail tool returned them, headers and all (`-` for stdin); give it once for each file")
    p.add_argument("--typed", help="the owner's own reply words, typed in this session; they count after every reply")
    p.add_argument("--run"); p.add_argument("--week", help="the week in the mail's subject; picks the run that mailed it")
    p.add_argument("--state", default=default_state())
    p = sub.add_parser("lint")
    p.add_argument("--skill-dir", default=os.path.dirname(HERE))
    args = ap.parse_args(argv)
    if args.cmd == "due":
        try:
            print(due_answer(load_json(expand(args.config)), expand(args.state), args.at, args.force))
        except (OSError, ValueError) as e:
            print("cannot say what is due: %s" % e, file=sys.stderr)
            return 2
        return 0
    if args.cmd == "plan":
        cfg_path = expand(args.config)
        try:
            config = load_json(cfg_path)
            week = args.week or check_week(now_in(config, args.at), config)[0]
            if args.show:
                print(json.dumps(build_calls(config, anchors_of(os.path.dirname(HERE), config)), ensure_ascii=False, indent=1))
                return 0
            if not args.run:
                ap.error("plan needs --run <folder> (or --print)")
            run_dir = expand(args.run)
            plan = make_plan(cfg_path, expand(args.state), run_dir, week, args.rehearse or not args.no_deliver, args.attempt, args.at, rehearse=args.rehearse)
        except (OSError, ValueError) as e:
            print("cannot plan: %s" % e, file=sys.stderr)
            return 2
        os.makedirs(os.path.join(run_dir, "results"), mode=0o700, exist_ok=True)
        os.chmod(run_dir, 0o700)
        kh.write_atomic(os.path.join(run_dir, "plan.json"), json.dumps(plan, ensure_ascii=False, indent=1))
        # The run keeps its own copy of the hooks. /skill-sync rewrites the skill's files in place, and a
        # session must not find its fence half-written in the middle of a run.
        hooks = os.path.join(run_dir, "hooks.py")
        shutil.copyfile(os.path.join(HERE, "knowledge_hooks.py"), hooks)
        kh.write_atomic(os.path.join(run_dir, "settings.json"), json.dumps(settings_for(hooks)))
        kh.write_atomic(os.path.join(run_dir, "prompt.txt"), prompt_text(plan))
        prune_runs(expand(args.state), int((config.get("knowledge_check") or {}).get("keep_runs", 4)), run_dir)
        how = "a rehearsal of the row and the mail" if plan["rehearse"] else ("row and mail" if plan["deliver"] else "report only")
        print("planned %d calls for %s (%s) in %s" % (len(plan["calls"]), week, how, run_dir))
        return 0
    if args.cmd == "prompt":
        print(prompt_text(load_json(os.path.join(expand(args.run), "plan.json"))))
        return 0
    if args.cmd == "compare":
        return cmd_compare(expand(args.run), args.session)
    if args.cmd == "receipt":
        return cmd_receipt(expand(args.run))
    if args.cmd == "row":
        try:
            config = load_json(expand(args.config))
            week = args.week or last_week(config, args.at)
            n = log_row_number(config, week)
        except (OSError, ValueError) as e:
            print("cannot say which row: %s" % e, file=sys.stderr)
            return 2
        print("%s|'%s'!A%d:H%d" % (week, LOG_TAB, n, n))
        return 0
    if args.cmd == "report":
        return cmd_report(expand(args.run) if args.run else (run_of_week(expand(args.state), args.week) if args.week else latest_run(expand(args.state))))
    if args.cmd == "accept":
        try:
            numbers = parse_numbers(args.numbers)
        except ValueError as e:
            print("accept: %s" % e, file=sys.stderr)
            return 2
        return cmd_accept(expand(args.run) if args.run else latest_run(expand(args.state)), numbers, args.review, args.code)
    if args.cmd == "reply":
        if not (args.file or args.typed):
            print("reply: give --file (the messages as the mail tool returned them) or --typed (the owner's words typed here).", file=sys.stderr)
            return 2
        raws = [sys.stdin.read() if f == "-" else read(expand(f)) for f in args.file]
        if args.run:
            return cmd_reply(expand(args.run), raws, args.typed)
        latest = latest_run(expand(args.state))
        if args.week:
            return cmd_reply(run_of_week(expand(args.state), args.week), raws, args.typed, picked="week", latest=latest)
        return cmd_reply(latest, raws, args.typed, picked="latest", latest=latest)
    if args.cmd == "lint":
        errors = lint(expand(args.skill_dir))
        for e in errors:
            print("lint: " + e, file=sys.stderr)
        print("knowledge_check.py lint: %s" % ("%d problem(s)" % len(errors) if errors else "ok"))
        return 1 if errors else 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
