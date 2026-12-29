#!/usr/bin/env python3
"""reply_hooks.py — the two hooks of a `reply_work.py` hands session (SKB-203).

  guard     PreToolUse, every tool. The knowledge check's guard (knowledge_hooks.py) with two more rules:
            a planned call runs once, and a call that names an `after` runs only when that earlier read was
            saved and holds the cells the plan expects. So a cell somebody changed after the plan was made
            is never overwritten.
  capture   PostToolUse and PostToolUseFailure: knowledge_hooks.py's own.

An `after` is {"id": <the earlier call>, "cells": {<column index>: <text>}} for a row that must hold those
texts, or {"id": …, "empty": true} for a range that must hold nothing.

  python3 reply_hooks.py guard | capture | --selftest        (the run folder comes in ZYNKR_GM_KC_RUN)
"""
import ast
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import knowledge_hooks as kh  # noqa: E402

kh.WHY = "gm-reply-work: this session makes only the calls its plan lists, each once. "
planned = kh.decide


def text_of(resp):
    """The text of a google-workspace result as the hook saved it."""
    if isinstance(resp, str) and resp.strip()[:1] in ("{", "["):
        try:
            resp = json.loads(resp)
        except ValueError:
            return resp
    if isinstance(resp, list):
        return text_of("\n".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in resp))
    if isinstance(resp, dict):
        for k in ("result", "text", "content"):
            if k in resp:
                return text_of(resp[k])
        return json.dumps(resp, ensure_ascii=False)
    return str(resp)


def rows_of(text):
    """read_sheet_values text → rows of strings. Raises on anything that is not a whole read."""
    if text.startswith("No data found"):
        return []
    said = re.match(r"Successfully read (\d+) rows", text)
    rows = [[str(c) for c in ast.literal_eval(m)] for m in re.findall(r"^Row\s+\d+: (\[.*\])$", text, re.M)]
    if not said or len(rows) != int(said.group(1)):
        raise ValueError("not a whole sheet read")
    return rows


def same(a, b):
    """Two cell texts are the same, a date also when the Sheet shows it with other marks."""
    def plain(x):
        m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", x.strip())
        return "%s-%02d-%02d" % (m[1], int(m[2]), int(m[3])) if m else x.strip()
    return plain(a) == plain(b)


def result(run, cid):
    """(ok, text) of a saved result; (False, why) when there is none."""
    saved = kh.load(run, os.path.join("results", cid + ".json"))
    if not isinstance(saved, dict):
        return False, "the call was not made"
    if not saved.get("ok"):
        return False, str(saved.get("error"))[:300]
    text = text_of(saved.get("response"))
    if text.startswith("Error"):                     # a tool's own failure, or a result too long for the client to pass on
        return False, text[:300]
    return True, text


def holds(run, after):
    """Why the earlier read does not allow this call, or None when it does."""
    ok, text = result(run, after["id"])
    if not ok:
        return "%s: %s" % (after["id"], text)
    try:
        rows = rows_of(text)
    except (ValueError, SyntaxError):
        return "%s cannot be read as rows" % after["id"]
    if after.get("empty"):
        return None if not any(any(c.strip() for c in r) for r in rows) else "%s: the range is not empty" % after["id"]
    if len(rows) != 1:
        return "%s: expected one row, got %d" % (after["id"], len(rows))
    for i, want in after["cells"].items():
        got = rows[0][int(i)] if int(i) < len(rows[0]) else ""
        if not same(got, want):
            return "%s: the cell now holds %s, the plan read %s" % (after["id"], json.dumps(got[:80], ensure_ascii=False), json.dumps(want[:80], ensure_ascii=False))
    return None


def decide(event, run):
    ok, reason, label = planned(event, run)
    if not ok or label == "toolsearch":
        return ok, reason, label
    call = kh.find_call(kh.call_list(kh.load(run, "plan.json")), event["tool_name"], event["tool_input"])
    if not call:                                     # a plan here holds calls and nothing else
        return False, kh.WHY + "It is not in the plan.", ""
    why = holds(run, call["after"]) if call.get("after") else None
    if why:
        return False, kh.WHY + "Refused, do not retry: " + why, ""
    try:                                             # once, also when two copies are asked for at the same moment
        os.close(os.open(os.path.join(run, "once-" + call["id"]), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return False, kh.WHY + "%s was already made. Do not repeat it." % call["id"], ""
    return True, "", label


kh.decide = decide


def selftest():
    read, write = "mcp__google-workspace__read_sheet_values", kh.T_WRITE
    fails = []

    def ok(cond, what):
        if not cond:
            fails.append(what)

    with tempfile.TemporaryDirectory() as run:
        calls = [{"id": "r1", "tool": read, "args": {"range_name": "T!A5:L5"}},
                 {"id": "w1", "tool": write, "args": {"range_name": "T!L5", "values": [["放棄"]]}, "after": {"id": "r1", "cells": {"0": "4.07", "2": "暫停"}}},
                 {"id": "w2", "tool": write, "args": {"range_name": "L!A9:B9", "values": [["x"]]}, "after": {"id": "r2", "empty": True}},
                 {"id": "r2", "tool": read, "args": {"range_name": "L!A9:B9"}}]
        kh.write_atomic(os.path.join(run, "plan.json"), json.dumps({"calls": calls}))
        ev = lambda c, **a: {"tool_name": c["tool"], "tool_input": dict(c["args"], **a)}  # noqa: E731
        go = lambda c, **a: kh.guard(ev(c, **a), run)[0]  # noqa: E731

        def save(c, text):
            kh.capture(dict(ev(c), hook_event_name="PostToolUse", tool_response=json.dumps({"result": text}, ensure_ascii=False)), run)

        ok(go(calls[1]) == 2, "a write before its read is refused")
        ok(go(calls[0]) == 0, "a planned read runs")
        ok(go(calls[0]) == 2, "a planned call runs once")
        save(calls[0], "Successfully read 1 rows from range 'x':\nRow  1: ['4.07', 'x', '進行中']")
        ok(go(calls[1]) == 2, "a cell that changed since the plan is not overwritten")
        save(calls[0], "Successfully read 1 rows from range 'x':\nRow  1: ['4.08', 'x', '暫停']")
        ok(go(calls[1]) == 2, "a row that moved is not written")
        save(calls[0], "Successfully read 1 rows from range 'x':\nRow  1: ['4.07', 'x', '暫停']")
        ok(go(calls[1], values=[["完成"]]) == 2, "another value is refused")
        ok(go(calls[1]) == 0, "the planned write runs when the cell is as planned")
        ok(go(calls[1]) == 2, "and only once")
        save(calls[3], "Successfully read 1 rows from range 'x':\nRow  1: ['taken']")
        ok(go(calls[2]) == 2, "a log row somebody took is not overwritten")
        save(calls[3], "No data found in range 'x'")
        ok(go(calls[2]) == 0, "an empty range is written")
        ok(kh.guard({"tool_name": "Bash", "tool_input": {"command": "ls"}}, run)[0] == 2, "no shell")
        ok(kh.guard({"tool_name": kh.T_MAIL, "tool_input": {"to": "a@example.com", "subject": "x", "body": "y"}}, run)[0] == 2, "no mail")
        ok(kh.guard(ev(calls[0]), "")[0] == 2, "no run folder, nothing allowed")
        log = open(os.path.join(run, "guard.log"), encoding="utf-8").read()
        ok(log.count("REFUSED") == 9 and log.count("ALLOW") == 3, "every decision is logged")
    print("reply_hooks selftest: %s" % ("ok" if not fails else "FAILED\n- " + "\n- ".join(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "--selftest":
        sys.exit(selftest())
    if mode in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(kh.guard_main() if mode == "guard" else kh.capture_main() if mode == "capture" else 2)
