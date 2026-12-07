#!/usr/bin/env python3
"""render_routine_prompt.py — fill a prompt/brief template from a JSON config.

Placeholders: {{dotted.key.path}} resolved against the JSON config (nested dicts; list items by
index, e.g. {{owners.0.name}} or {{owners[0].name}}). A `*` step reads one key of every child of a
dict: {{docs.*.id}} is {child: its id}, so the prompt carries that key and nothing else the children
hold; it is unresolved when a child lacks the key, and the list names that child's own path
(docs.<child>.id). Dict/list values render as compact JSON,
without their note keys (`$…`, `_…`) and kept pointers (`…_archived`), at every level; scalars as
text (true/false/null in JSON form); a string's line endings become `\\n`. Built-ins: {{today}} (system-local ISO date),
{{today_tpe}} (ISO date in Asia/Taipei), {{now_tpe}} (ISO datetime, minute precision, Asia/Taipei),
{{iso_week}} (YYYY-Www, Asia/Taipei).

Fails loud: exit 2 and list EVERY unresolved placeholder (missing key or null value); nothing is
written in that case. --check only reports (exit 0 = all resolvable, 2 = missing).

Usage: render_routine_prompt.py --config config.json --template prompt.tmpl [--out file] [--check]

Python 3 stdlib only.
"""
import argparse
import datetime as dt
import json
import re
import sys

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_][A-Za-z0-9_.\-\[\]*]*)\s*\}\}")
_MISSING = object()


def _tpe_now():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Asia/Taipei"))
    except Exception:  # no tz database → fixed UTC+8 (Taiwan has no DST)
        return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


def builtins(now_tpe=None):
    n = now_tpe or _tpe_now()
    y, w, _ = n.isocalendar()
    return {
        "today": dt.date.today().isoformat(),
        "today_tpe": n.date().isoformat(),
        "now_tpe": n.strftime("%Y-%m-%dT%H:%M+08:00"),
        "iso_week": f"{y}-W{w:02d}",
    }


def lookup(config, path):
    """Resolve 'a.b.0.c' / 'a.b[0].c' against nested dict/list. Returns _MISSING when absent.
    A `*` step reads the rest of the path in every child of a dict and returns {child: value}, without
    notes and kept pointers. It is _MISSING when a child has no such value: a set is read whole.
    A child written as a bare string is its own `id` (see _child)."""
    return _resolve(config, _tokens(path))


def _tokens(path):
    return [t for t in re.split(r"\.|\[|\]", path) if t != ""]


def lacking(config, path):
    """The paths to name when `path` does not resolve. A path with a `*` step gives one path for each
    child that lacks the rest (`a.*.id` -> `a.<child>.id`), so the reader sees which entry to fill.
    Any other path, and a `*` that does not stand on a dict, is given back as written."""
    tokens = _tokens(path)
    if "*" not in tokens:
        return [path]
    i = tokens.index("*")
    head, rest = _resolve(config, tokens[:i]), tokens[i + 1:]
    if not isinstance(head, dict) or not rest:
        return [path]
    out = []
    for k, v in head.items():
        if is_note(k):
            continue
        got = _child(v, rest)
        if got is _MISSING or got is None:
            out += [".".join(tokens[:i] + [k, sub]) for sub in lacking(v, ".".join(rest))]
    return out or [path]


def _child(v, rest):
    """One child's value for the rest of a `*` path. A child written as a bare string is its own `id`:
    the short form of an entry, an id or the word `none`, which the knowledge check reads the same way.
    So `a.*.id` takes such a child as it stands, and any other key of it is missing."""
    if isinstance(v, str) and rest == ["id"]:
        return v
    return _resolve(v, rest)


def _resolve(cur, tokens):
    for i, t in enumerate(tokens):
        if t == "*":
            if not isinstance(cur, dict):
                return _MISSING
            out = {}
            for k, v in cur.items():
                if is_note(k):
                    continue
                got = _child(v, tokens[i + 1:])
                if got is _MISSING or got is None:
                    return _MISSING
                out[k] = got
            return out
        if isinstance(cur, dict):
            if t in cur:
                cur = cur[t]
            else:
                return _MISSING
        elif isinstance(cur, list):
            if t.lstrip("-").isdigit() and -len(cur) <= int(t) < len(cur):
                cur = cur[int(t)]
            else:
                return _MISSING
        else:
            return _MISSING
    return cur


def is_note(key):
    """A key the prompt never prints: a note (`$…`, `_…`) or a kept pointer (`…_archived`)."""
    return isinstance(key, str) and (key.startswith(("$", "_")) or key.endswith("_archived"))


def printable(v):
    """A dict or list as the prompt prints it: notes and kept pointers dropped at every level."""
    if isinstance(v, dict):
        return {k: printable(x) for k, x in v.items() if not is_note(k)}
    if isinstance(v, list):
        return [printable(x) for x in v]
    return v


def to_text(v):
    if isinstance(v, str):
        # One kind of line ending, so a prompt read back from the routine compares line by line.
        return v.replace("\r\n", "\n").replace("\r", "\n")
    if isinstance(v, bool) or v is None:
        return json.dumps(v)
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(printable(v), ensure_ascii=False, separators=(", ", ": "))


def render(template, config, extra=None):
    """Return (rendered_text, missing_keys[]). Built-ins may be overridden by config keys."""
    ctx_builtins = builtins()
    if extra:
        ctx_builtins.update(extra)
    missing = []

    def sub(m):
        key = m.group(1)
        v = lookup(config, key)
        if v is _MISSING and key in ctx_builtins:
            v = ctx_builtins[key]
        if v is _MISSING or v is None:
            missing.extend(k for k in lacking(config, key) if k not in missing)
            return m.group(0)
        return to_text(v)

    return PLACEHOLDER.sub(sub, template), missing


SAMPLE_TEMPLATE = """# GM weekly brief — {{today_tpe}} ({{iso_week}})
Account: {{account}}
Tracker: {{sources.main_tracker.id}} tab {{sources.main_tracker.tab}}
First owner: {{owners.0.name}} / {{owners[1].name}}
Guardrails: {{guardrails}}
Runway floor: {{kpi.runway_floor_months}} months; draft_only={{routine.draft_only}}
"""
SAMPLE_CONFIG = {
    "account": "gm@example.com",
    "sources": {"main_tracker": {"id": "<tracker-sheet-id>", "tab": "專案項目"}},
    "owners": [{"name": "Peter"}, {"name": "Bea"}],
    "guardrails": ["never edit tracker", "draft-only when unattended"],
    "kpi": {"runway_floor_months": 6},
    "routine": {"draft_only": True},
}


def selftest():
    text, missing = render(SAMPLE_TEMPLATE, SAMPLE_CONFIG)
    assert missing == [], missing
    assert "Account: gm@example.com" in text and "tab 專案項目" in text, text
    assert "First owner: Peter / Bea" in text, text
    assert 'Guardrails: ["never edit tracker", "draft-only when unattended"]' in text, text
    assert "Runway floor: 6 months; draft_only=true" in text, text
    assert re.search(r"brief — \d{4}-\d{2}-\d{2} \(\d{4}-W\d{2}\)", text), text
    text2, missing2 = render("{{a.b}} {{ nope.x }} {{owners.5.name}} {{today}} {{nullish}}",
                             {"a": {"b": 1}, "nullish": None, "owners": []})
    assert missing2 == ["nope.x", "owners.5.name", "nullish"], missing2
    assert text2.startswith("1 {{ nope.x }} {{owners.5.name}} 20"), text2   # unresolved left verbatim
    # config may override a built-in
    text3, m3 = render("{{today}}", {"today": "2026-01-01"})
    assert text3 == "2026-01-01" and m3 == []
    # a dict is printed without its notes and kept pointers, at every level (SKB-173)
    docs = {"$note": "x", "a": {"id": "A", "_why": "n"}, "b_archived": {"id": "B"}, "c": [{"id": "C", "$n": 1}]}
    text4, m4 = render("{{docs}} {{docs.b_archived.id}}", {"docs": docs})
    assert text4 == '{"a": {"id": "A"}, "c": [{"id": "C"}]} B' and m4 == [], text4
    # one kind of line ending in a string value
    text5, _ = render("{{s}}", {"s": "one\r\ntwo\rthree"})
    assert text5 == "one\ntwo\nthree", repr(text5)
    # a `*` step: one key of every child, and nothing else the children hold (SKB-173)
    plans = {"$children": "any", "lob_1": {"id": "A", "title": "Plan one", "owner": "Bea"}, "lob_2": {"id": "none"}, "lob_9_archived": {"id": "Z"}}
    text6, m6 = render("{{plans.*.id}}", {"plans": plans})
    assert text6 == '{"lob_1": "A", "lob_2": "none"}' and m6 == [], text6
    text7, m7 = render("{{plans.*.id}} {{plans.*.tab}} {{empty.*.id}} {{s.*.id}}", {"plans": dict(plans, lob_3={"title": "no id"}), "empty": {"$note": "x"}, "s": "text"})
    # a child without the key fails the whole set, and the list names that child
    assert m7 == ["plans.lob_3.id", "plans.lob_1.tab", "plans.lob_2.tab", "plans.lob_3.tab", "s.*.id"], m7
    assert text7 == "{{plans.*.id}} {{plans.*.tab}} {} {{s.*.id}}", text7
    text8, m8 = render("{{a.*.b.c}}", {"a": {"x": {"b": {"c": 1}}, "y": {"b": {"c": [2]}}}})
    assert text8 == '{"x": 1, "y": [2]}' and m8 == [], text8
    _, m9 = render("{{a.*.b.*.c}} {{a.*.b.*.c}}", {"a": {"x": {"b": {"p": {"c": 1}, "q": {}}}, "y": {"b": "text"}}})
    assert m9 == ["a.x.b.q.c", "a.y.b.*.c"], m9      # each named once, as deep as the config goes
    assert lacking({"a": 1}, "a.b") == ["a.b"] and lacking({}, "a.*") == ["a.*"]
    # a child written as a bare string is its own id: `none` switches it off, as the knowledge check reads it
    short = {"plans": {"lob_1": {"id": "A"}, "lob_2": "none", "lob_3": "B"}}
    text10, m10 = render("{{plans.*.id}}", short)
    assert text10 == '{"lob_1": "A", "lob_2": "none", "lob_3": "B"}' and m10 == [], (text10, m10)
    _, m11 = render("{{plans.*.title}}", short)
    assert m11 == ["plans.lob_1.title", "plans.lob_2.title", "plans.lob_3.title"], m11   # only `id` has the short form
    print("render_routine_prompt selftest OK")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="JSON config file")
    ap.add_argument("--template", help="template file with {{dotted.key}} placeholders")
    ap.add_argument("--out", help="output path (default: stdout)")
    ap.add_argument("--check", action="store_true", help="only report unresolved placeholders; write nothing")
    ap.add_argument("--selftest", action="store_true", help="run embedded sample and exit 0/1")
    args = ap.parse_args(argv)
    if args.selftest:
        try:
            return selftest()
        except AssertionError as e:
            print(f"SELFTEST FAILED: {e!r}", file=sys.stderr)
            return 1
    if not (args.config and args.template):
        ap.error("--config and --template are required (or use --selftest)")
    with open(args.config, encoding="utf-8") as fh:
        config = json.load(fh)
    with open(args.template, encoding="utf-8") as fh:
        template = fh.read()
    text, missing = render(template, config)
    if missing:
        print("UNRESOLVED placeholders (%d):" % len(missing), file=sys.stderr)
        for k in missing:
            print(f"  {{{{{k}}}}}", file=sys.stderr)
        return 2
    if args.check:
        print(f"OK — all {len(PLACEHOLDER.findall(template))} placeholders resolvable", file=sys.stderr)
        return 0
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
