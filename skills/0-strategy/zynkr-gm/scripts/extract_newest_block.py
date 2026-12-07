#!/usr/bin/env python3
"""extract_newest_block.py — pull the newest N weekly blocks out of the 營運每週彙報 markdown dump.

Input: a markdown file produced by `get_doc_as_markdown` on the weekly ops log.
Weekly blocks start with a level-2 date heading such as `## Aug 13, 2026`. "Newest" is the
latest heading date, wherever the block sits in the file: a new year's tab may come after the
old one (SKB-173). Two blocks with one date keep their file order. A block ends at the next date heading OR at any level-1
heading (`# ...`, i.e. the next tab of the doc). Non-date `##` lines inside a
block (e.g. `## **Claude Code 課程**`) are treated as sections, not boundaries.

--tab NAME (SKB-173): only the blocks of one tab. `get_doc_as_markdown` takes no tab: it returns every
tab of the Doc, each under a level-1 heading of its title, and the latest date in the file may sit in
another tab. NAME is the config's `sources.ops_weekly.tab`. The tab starts at the level-1 heading NAME.
A level-1 heading inside a tab looks the same as a tab's title, so say where the tab ends: --doc-tab
TITLE, once for every tab the Doc has (`inspect_doc_structure` lists them). The tab then ends at the
next level-1 heading that is another tab's title, and a level-1 heading inside the tab ends no block.
Without --doc-tab the tab runs to the end of the file, a block still ends at any level-1 heading, and
a line on stderr counts the blocks that may be another tab's.
Exit 1, naming what was found, when the Doc has no tab NAME, when the file has no such heading, or
when NAME is a level-1 heading more than once with a date block between and does not open the file:
one of them is then a heading inside another tab, and the two cannot be told apart. A Doc with one
tab carries no title in its dump: --doc-tab NAME alone says so, and every block is kept.

Default output: the newest N blocks verbatim (nothing stripped).
--json: [{date_iso, heading, line_start, line_end, body, sections:[{heading, level, text, owners}]}]
"Metrics" pseudo-heading lines (a line that is just `Metrics` / `Metrics:`) become level-5 sections.

--heading TEXT (SKB-068): any other big doc, one section at a time. Emits the section under the first
heading whose text contains TEXT (case-insensitive; markdown escapes such as `0\\.`, bold markers, links
and HTML entities ignored), up to the next heading of the same or a higher level. This is how the VMS /
plan docs are read one dated block at a time: pass the heading the config's `period.blocks` names for
that Doc. Name the dated heading in full: a bare "Refresh" also matches the Integrated Refresh doc's
own title, and a level-1 title's section is the whole doc.
Exit 1, listing the doc's top headings, when nothing matches. With --json: {heading, level, line_start,
line_end, body}.

The input is the markdown, or the file a harness saves an oversize tool result to: that is JSON
({"result": "…"}), and is unwrapped first — read raw, it is one line with no heading in it.

Python 3 stdlib only.
"""
import argparse
import html
import json
import re
import sys

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
# `## Aug 13, 2026`   `## Thu Aug 13, 2026`   `## Thu, Aug 13, 2026`   `## August 13, 2026`
DATE_HEADING = re.compile(
    r"^##\s+(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+)?([A-Z][a-z]{2,8})\.?\s+(\d{1,2}),\s*(\d{4})\s*$"
)
H1 = re.compile(r"^#\s+\S")
H1_TEXT = re.compile(r"^#\s+(.*\S)\s*$")
METRICS_LINE = re.compile(r"^\s*\**Metrics\**:?\s*$")
MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)]*)\)")
MAILTO_LINK = re.compile(r"\[([^\]]+)\]\(mailto:[^)]*\)")


def parse_date_heading(line):
    m = DATE_HEADING.match(line)
    if not m:
        return None
    mon = MONTHS.get(m.group(1).lower()[:4]) or MONTHS.get(m.group(1).lower()[:3])
    if not mon:
        return None
    day, year = int(m.group(2)), int(m.group(3))
    if not (1 <= day <= 31):
        return None
    return f"{year:04d}-{mon:02d}-{day:02d}"


def clean_heading(text):
    """Strip markdown links (keep link text), bold markers and stray whitespace."""
    text = MD_LINK.sub(lambda m: m.group(1), text)
    text = text.replace("**", "").replace("~~", "")
    return re.sub(r"\s+", " ", text).strip()


def owners_in(text):
    return [m.group(1).strip() for m in MAILTO_LINK.finditer(text)]


HEADING_LINE = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")


def heading_key(text):
    """A heading's text as a reader means it: `## 0\\. Strategy &amp; Leadership` → '0. strategy & leadership'."""
    text = html.unescape(clean_heading(text))
    text = re.sub(r"\\(.)", r"\1", text)          # Docs' markdown export escapes `0.` as `0\.`
    return re.sub(r"\s+", " ", text.replace("__", "")).strip().casefold()


def doc_lines(text):
    """Lines as grep and sed count them. Not splitlines(): a Doc's in-paragraph breaks export as \\x0b, which
    splitlines() also splits on, so its line numbers drift from the file's (397 of them in the retired skills Knowledge Map's export)."""
    return [ln.rstrip("\r") for ln in text.split("\n")]


def extract_heading(text, needle):
    """The section under the first heading whose text contains `needle`, up to the next heading of the
    same or a higher level. None when no heading matches."""
    lines = doc_lines(text)
    want = heading_key(needle)
    for i, line in enumerate(lines):
        m = HEADING_LINE.match(line)
        if not (m and want in heading_key(m.group(2))):
            continue
        level, end = len(m.group(1)), len(lines)
        for j in range(i + 1, len(lines)):
            n = HEADING_LINE.match(lines[j])
            if n and len(n.group(1)) <= level:
                end = j
                break
        return {"heading": line, "level": level, "line_start": i + 1, "line_end": end,
                "body": "\n".join(lines[i + 1:end]).strip("\n")}
    return None


def top_headings(text, max_level=2):
    return [line for line in doc_lines(text)
            if (m := HEADING_LINE.match(line)) and len(m.group(1)) <= max_level]


def unwrap(text):
    """The doc's markdown. A harness that saves an oversize tool result to a file wraps it as JSON —
    {"result": "..."} or [{"type": "text", "text": "..."}] — so the whole doc sits on one line and no
    heading is found. Unwrap that; anything else (a doc may itself start with `[`) is used as is."""
    s = text.lstrip()
    if not s.startswith(("{", "[")):
        return text
    try:
        obj = json.loads(s)
    except ValueError:
        return text
    if isinstance(obj, dict) and isinstance(obj.get("result"), str):
        return obj["result"]
    if isinstance(obj, list):
        parts = [x["text"] for x in obj if isinstance(x, dict) and isinstance(x.get("text"), str)]
        if parts:
            return "\n".join(parts)
    return text


def split_blocks(lines, tab_starts=None):
    """Return list of (date_iso, heading_line, start_idx, end_idx_exclusive) in file order.

    A block runs to the next date heading. A level-1 heading ends it too: any one while `tab_starts`
    is None, because the next tab's title looks the same as a heading inside this tab; only a line in
    `tab_starts` (the indexes where another tab opens) once the caller knows the Doc's tab titles."""
    starts = []
    for i, line in enumerate(lines):
        d = parse_date_heading(line)
        if d:
            starts.append((i, d))
    blocks = []
    for n, (start, d) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        for j in range(start + 1, end):
            if (j in tab_starts) if tab_starts is not None else H1.match(lines[j]):
                end = j
                break
        blocks.append((d, lines[start].rstrip("\n"), start, end))
    return blocks


class NoTab(Exception):
    """The file does not hold the tab asked for. The message says what it does hold."""


def tab_span(lines, tab, doc_tabs=(), block_starts=()):
    """(first line, end line) of one tab's part of a Doc's dump, as indexes, or None when no level-1
    heading is the tab's title.

    The dump marks a tab only by a level-1 heading of its title, and a level-1 heading inside a tab
    looks the same. So the tab ends at the next level-1 heading that is one of the Doc's other tabs
    (`doc_tabs`: every tab title of the Doc), and at the end of the file when none follows.

    It starts at the first level-1 heading that is its title. That heading is the title itself when it
    opens the file, and when it stands once. When it stands more than once, lower in the file, with a
    date block (`block_starts`: their line indexes) between the first and the last, one of them is a
    heading inside another tab and nothing in the file says which: NoTab, rather than a guess that
    could hand over another tab's blocks. Titles are compared as a reader means them (heading_key):
    markdown escapes, bold marks and case set aside."""
    want = heading_key(tab)
    others = {heading_key(t) for t in doc_tabs} - {want}
    heads = [(i, heading_key(m.group(1))) for i, m in ((i, H1_TEXT.match(line)) for i, line in enumerate(lines)) if m]
    mine = [i for i, key in heads if key == want]
    if not mine:
        return None
    if len(mine) > 1 and mine[0] != heads[0][0] and any(mine[0] < b < mine[-1] for b in block_starts):
        raise NoTab("%r is a level-1 heading %d times in the file (lines %s), with a date block between, and it does not open "
                    "the file: one of them is a heading inside another tab, so where the tab starts cannot be told. "
                    "Rename that heading in the Doc, or move the tab to the front."
                    % (tab, len(mine), ", ".join(str(i + 1) for i in mine)))
    start = mine[0]
    return start, next((i for i, key in heads if i > start and key in others), len(lines))


def sectionise(body_lines):
    sections = []
    cur = None

    def flush():
        if cur is not None:
            cur["text"] = "\n".join(cur["_lines"]).strip("\n")
            del cur["_lines"]
            sections.append(cur)

    for line in body_lines:
        h = HEADING_LINE.match(line)     # level 1 too: with the Doc's tabs known, a block keeps the level-1 headings inside it
        if h:
            flush()
            cur = {"heading": clean_heading(h.group(2)), "level": len(h.group(1)),
                   "owners": owners_in(h.group(2)), "_lines": []}
            continue
        if METRICS_LINE.match(line):
            flush()
            cur = {"heading": "Metrics", "level": 5, "owners": [], "_lines": []}
            continue
        if cur is None:
            if not line.strip():
                continue
            cur = {"heading": "", "level": 0, "owners": [], "_lines": []}
        cur["_lines"].append(line.rstrip("\n"))
    flush()
    return sections


def extract(text, n=1, tab=None, doc_tabs=(), notes=None):
    """(the newest n blocks, how many blocks there were to choose from). With `tab`, only that tab's
    blocks are chosen from (tab_span); NoTab when the file does not hold the tab, or does not say where
    it starts. With `doc_tabs` too, a level-1 heading inside the tab ends no block: a block runs to the
    next date heading or to the next tab. What the caller should pass on to a reader is appended to
    `notes`: that the tab's end was not known, or that the Doc was read as one tab."""
    # split on "\n" only (not str.splitlines) so line numbers match grep/sed/awk
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    notes = [] if notes is None else notes
    blocks = split_blocks(lines)
    if tab is not None:
        want = heading_key(tab)
        titles = {heading_key(t) for t in doc_tabs}
        if titles and want not in titles:
            raise NoTab("the Doc has no tab %r; its tabs are: %s" % (tab, " · ".join(repr(t) for t in doc_tabs)))
        span = tab_span(lines, tab, doc_tabs, [b[2] for b in blocks])
        if span is None and len(titles) != 1:
            heads = [m.group(1) for m in map(H1_TEXT.match, lines) if m]
            raise NoTab("no level-1 heading %r in the file, so the tabs cannot be told apart. Its level-1 headings are: %s. "
                        "A Doc with one tab carries no title: pass --doc-tab %r alone to say so."
                        % (tab, " · ".join(repr(h) for h in heads) or "(none)", tab))
        if titles:      # the Doc's tabs are known: a level-1 heading that is no other tab's title sits inside a tab
            opens = {i for i, line in enumerate(lines) if (m := H1_TEXT.match(line)) and heading_key(m.group(1)) in titles - {want}}
            blocks = split_blocks(lines, opens)
        if span is None:    # a Doc with one tab carries no title in its dump: every block is that tab's
            notes.append("the Doc has one tab and the file holds no title for it: every date block in the file is kept")
        else:
            blocks = [b for b in blocks if span[0] <= b[2] < span[1]]
            if not titles:
                later = [i for i, line in enumerate(lines) if i > span[0] and H1.match(line) and any(b[2] < i for b in blocks)]
                below = sum(1 for b in blocks if later and b[2] > later[0])
                notes.append("no --doc-tab given: tab %r is read to the end of the file" % tab + (
                    "; %d of its %d date blocks %s below a later level-1 heading and may be another tab's"
                    % (below, len(blocks), "sits" if below == 1 else "sit") if below else ""))
    # Newest date first. The sort is stable, so blocks of one date keep their file order.
    blocks = sorted(blocks, key=lambda b: b[0], reverse=True)
    out = []
    for d, heading, start, end in blocks[:max(n, 0)]:
        body_lines = lines[start + 1:end]
        out.append({
            "date_iso": d,
            "heading": heading,
            "line_start": start + 1,
            "line_end": end,
            "body": "\n".join(body_lines).strip("\n"),
            "sections": sectionise(body_lines),
        })
    return out, len(blocks)


SAMPLE = """# 每週事項 2026

# Meeting Note

## Aug 13, 2026

### #Team update

- Start of week update, what is the focus of the week

### #Demand Marketing ([Website](https://example.com/))([Brand guide](https://example.com/bg)) [Alex T](mailto:alex@example.com)

#### ##Branding [Alex T](mailto:alex@example.com)

- Zynkr website newsletter drip

#### ##Establish SOP

- Run data report
Metrics

- Monthly Impression #
- CPM, CPC, CTR, Conversion rate, ROAS

### #Operation [Bea L](mailto:bea@example.com)

#### ##Operation BAU & event

- 8/19(三) Vibe coding   報名人數25人
Metrics

- Sign up #

### # [Knowledge product (Course design＋Deliver)](https://example.com/kp) [Cleo L](mailto:cleo@example.com)

## **Claude Code 課程**

Current progress

- [ ] 課程剪輯
Metrics

- Course preparation %

## Aug 6, 2026

### #Team update

- older item

### #Operation [Bea L](mailto:bea@example.com)

- 8/15(六) 直播 報名人數72人
Metrics

- Sign up #

## Jul 30, 2026

### #Team update

- oldest

# 每週事項 2025

# Notes

## Dec 25, 2025

### #Overall

- should not leak into Jul 30 block
"""


def selftest():
    blocks, total = extract(SAMPLE, n=10)
    assert total == 4, total
    assert [b["date_iso"] for b in blocks] == ["2026-08-13", "2026-08-06", "2026-07-30", "2025-12-25"], blocks
    newest = blocks[0]
    assert newest["heading"] == "## Aug 13, 2026"
    heads = [(s["level"], s["heading"]) for s in newest["sections"]]
    assert (3, "#Team update") in heads, heads
    assert (2, "Claude Code 課程") in heads, heads  # non-date ## is a section, not a boundary
    assert sum(1 for l, h in heads if h == "Metrics" and l == 5) == 3, heads
    dm = next(s for s in newest["sections"] if s["heading"].startswith("#Demand Marketing"))
    assert dm["heading"] == "#Demand Marketing (Website)(Brand guide) Alex T", dm["heading"]
    assert dm["owners"] == ["Alex T"], dm
    ops = next(s for s in newest["sections"] if s["heading"].startswith("##Operation BAU"))
    assert ops["level"] == 4 and "報名人數25人" in ops["text"], ops
    # Jul 30 block must stop at the `# 每週事項 2025` H1, not swallow Dec 25
    jul30 = blocks[2]
    assert "should not leak" not in jul30["body"] and jul30["body"].strip().endswith("- oldest"), jul30["body"]
    # default N=1 verbatim
    one, _ = extract(SAMPLE, n=1)
    assert len(one) == 1 and one[0]["date_iso"] == "2026-08-13"
    assert one[0]["line_start"] == 5
    # heading variants
    assert parse_date_heading("## Thu Aug 13, 2026") == "2026-08-13"
    assert parse_date_heading("## Thu, Aug 13, 2026") == "2026-08-13"
    assert parse_date_heading("## August 13, 2026") == "2026-08-13"
    assert parse_date_heading("## Sept 5, 2026") == "2026-09-05"
    assert parse_date_heading("## **Claude Code 課程**") is None
    assert parse_date_heading("### Aug 13, 2026") is None
    # --heading: one section of a big Doc, in the shapes the Docs export writes. The sample is the retired
    # skills Knowledge Map's (SKB-129), kept because it carries every shape: escapes, entities, nested levels
    kb = KB_SAMPLE
    s0 = extract_heading(kb, "0. Strategy")
    assert s0 and s0["level"] == 2 and "zynkr-gm (0.02)" in s0["body"], s0
    assert "Brand" not in s0["body"] and "content-idea" not in s0["body"], s0["body"]
    assert "### planning-prework-pack (0.03)" in s0["body"], "a ### skill heading stays inside its category"
    s1 = extract_heading(kb, "1. brand & marketing")
    assert s1 and "zynkr-content-writer" in s1["body"] and "Appendix" not in s1["body"], s1
    sm = extract_heading(kb, "The Skill Map")
    assert sm and "Engagement — 41" in sm["body"] and "zynkr-gm" not in sm["body"], sm
    assert extract_heading(kb, "At a glance")["body"].startswith("| Skills covered"), "first section"
    one = extract_heading(kb, "zynkr-gm (0.02)")
    assert one and one["level"] == 3 and "planning-prework-pack" not in one["body"], one
    assert extract_heading(kb, "9. Legal") is None
    assert extract_heading("## **H2 2026 alignment** (2026-08-06)\nnew\n## Body\nold", "H2 2026 alignment")["body"] == "new"
    assert top_headings(kb)[:2] == ["# Zynkr Skills — Knowledge Map", "## At a glance"], top_headings(kb)
    # a dump the harness saved as JSON is unwrapped; a doc that merely starts with `[` is left alone
    assert unwrap(json.dumps({"result": kb})) == kb
    assert unwrap(json.dumps([{"type": "text", "text": SAMPLE}])) == SAMPLE
    linked = "[⤴ back](https://example.com)\n\n" + kb
    assert unwrap(linked) == linked
    assert extract(unwrap(json.dumps({"result": SAMPLE})), n=1)[0][0]["date_iso"] == "2026-08-13"
    # line numbers are the file's: a Doc's in-paragraph break (\x0b) does not start a new line
    vt = "## A\none\x0btwo\x0bthree\n## B\nb"
    sb = extract_heading(vt, "B")
    assert (sb["line_start"], sb["line_end"]) == (3, 4), sb
    assert vt.split("\n")[sb["line_start"] - 1] == "## B"
    # the latest date wins wherever its block sits: a new year's tab below the old one (SKB-173)
    later = ("# 每週事項 2026\n\n## Dec 24, 2026\n\nold year\n\n## Dec 17, 2026\n\nolder\n\n"
             "# 每週事項 2027\n\n## Jan 7, 2027\n\nnew year\n")
    got, total = extract(later, n=2)
    assert [b["date_iso"] for b in got] == ["2027-01-07", "2026-12-24"] and total == 3, got
    assert got[0]["body"] == "new year" and got[1]["body"] == "old year", got
    # --tab: only the configured tab's blocks, whatever another tab holds (SKB-173). The latest date of the
    # file sits in a tab the config does not name, behind a level-1 heading that is no tab at all.
    tabs = ("# Weekly 2026\n\n# Meeting Note\n\n## Dec 3, 2026\n\nthis week\n\n## Nov 26, 2026\n\nlast week\n\n"
            "# Archive\n\n## Jan 8, 2026\n\nstill the 2026 tab\n\n"
            "# Plans 30/60/90\n\n## Mar 1, 2027\n\na plan dated ahead\n\n"
            "# Weekly 2025\n\n## Dec 25, 2025\n\nlast year\n")
    every = ["Weekly 2026", "Plans 30/60/90", "Weekly 2025"]
    got, total = extract(tabs, n=5)
    assert got[0]["date_iso"] == "2027-03-01" and total == 5, "without --tab the latest date of the whole file wins"
    got, total = extract(tabs, n=5, tab="Weekly 2026", doc_tabs=every)
    assert [b["date_iso"] for b in got] == ["2026-12-03", "2026-11-26", "2026-01-08"] and total == 3, got
    assert got[0]["body"] == "this week" and got[2]["body"] == "still the 2026 tab", got   # a heading inside the tab does not end it
    got, total = extract(tabs, n=5, tab="weekly 2025", doc_tabs=every)
    assert [b["date_iso"] for b in got] == ["2025-12-25"] and total == 1, got            # the last tab runs to the end; case set aside
    got, total = extract(tabs, n=5, tab="Plans 30/60/90", doc_tabs=every)
    assert [b["date_iso"] for b in got] == ["2027-03-01"] and total == 1, got
    got, total = extract(tabs, n=5, tab="Weekly 2026")
    assert total == 5 and got[0]["date_iso"] == "2027-03-01", "with no other tab named, the tab runs to the end of the file"
    got, total = extract(tabs, n=5, tab="Weekly 2025")
    assert [b["date_iso"] for b in got] == ["2025-12-25"], "and the blocks above its heading are another tab's"
    assert tab_span(tabs.split("\n"), "Weekly 2026", every) == (0, 18) and tab_span(tabs.split("\n"), "Gone", every) is None
    escaped = "# Weekly 2026 \\(new\\)\n\n## Dec 3, 2026\n\nx\n\n# **Old**\n\n## Dec 10, 2026\n\ny\n"
    got, _ = extract(escaped, tab="Weekly 2026 (new)", doc_tabs=["Weekly 2026 (new)", "Old"])
    assert [b["date_iso"] for b in got] == ["2026-12-03"], "a title is compared as a reader means it: %s" % got
    for bad_tab, bad_tabs, said in (("Weekly 2027", every, "the Doc has no tab 'Weekly 2027'"),
                                    ("Weekly 2027", (), "no level-1 heading 'Weekly 2027'"),
                                    ("Notes", ["Notes", "Weekly 2026"], "no level-1 heading 'Notes'")):
        try:
            extract(tabs, tab=bad_tab, doc_tabs=bad_tabs)
            raise AssertionError("a tab the file does not hold must be refused: %s" % bad_tab)
        except NoTab as e:
            assert said in str(e), str(e)
    one_tab = "intro\n\n## Dec 3, 2026\n\nx\n\n# Notes\n\n## Nov 26, 2026\n\ny\n"
    said = []
    got, total = extract(one_tab, n=5, tab="Weekly", doc_tabs=["Weekly"], notes=said)
    assert total == 2, "a Doc with one tab carries no title in its dump: every block is that tab's"
    assert len(said) == 1 and "one tab" in said[0], said
    # the title stands twice, lower in the file, with a block between: one is a heading inside another tab
    twice = "# Plans\n\n# Weekly\n\n## Mar 1, 2027\n\na plan\n\n# Weekly\n\n## Dec 3, 2026\n\nthis week\n"
    for known in (["Weekly", "Plans"], ["Plans", "Weekly"], ()):
        try:
            extract(twice, n=5, tab="Weekly", doc_tabs=known)
            raise AssertionError("a tab whose start cannot be told must be refused: %s" % (known,))
        except NoTab as e:
            assert "2 times in the file (lines 3, 9)" in str(e) and "cannot be told" in str(e), str(e)
    # twice at the top is the tab's title and the page's own: nothing lies between them
    got, total = extract("# Weekly\n\n# Weekly\n\n## Dec 3, 2026\n\nx\n\n# Plans\n\n## Mar 1, 2027\n\ny\n", n=5, tab="Weekly", doc_tabs=["Weekly", "Plans"])
    assert [b["date_iso"] for b in got] == ["2026-12-03"], got
    # a title that opens the file is the title, whatever a later tab calls a heading of its own
    opens = "# Weekly\n\n## Dec 3, 2026\n\nx\n\n# Plans\n\n# Weekly\n\n## Mar 1, 2027\n\ny\n"
    got, total = extract(opens, n=5, tab="Weekly", doc_tabs=["Weekly", "Plans"])
    assert [b["date_iso"] for b in got] == ["2026-12-03"], got
    # with the Doc's tabs known, a level-1 heading inside a block does not cut it short
    cut = "# W\n\n## Dec 3, 2026\n\nteam\n\n# Knowledge product\n\ncourse stuff\n\n## Nov 26, 2026\n\nold\n\n# Plans\n\n## Mar 1, 2027\n\ny\n"
    got, total = extract(cut, n=5, tab="W", doc_tabs=["W", "Plans"])
    assert total == 2 and "course stuff" in got[0]["body"] and got[0]["line_end"] == 10 and got[1]["body"] == "old", got
    assert [sec["heading"] for sec in got[0]["sections"]] == ["", "Knowledge product"], got[0]["sections"]
    got, total = extract(cut, n=5)
    assert got[1]["body"] == "team", "with no tab known, a level-1 heading still ends the block: %s" % got
    # with the tab's end unknown, the note counts what may be another tab's
    said = []
    got, total = extract(cut, n=5, tab="W", notes=said)
    assert total == 3 and len(said) == 1 and said[0].endswith("2 of its 3 date blocks sit below a later level-1 heading and may be another tab's"), said
    said = []
    extract("# W\n\n# Note\n\n## Dec 3, 2026\n\nx\n", tab="W", notes=said)
    assert said == ["no --doc-tab given: tab 'W' is read to the end of the file"], said
    print("extract_newest_block selftest OK")
    return 0


KB_SAMPLE = """# Zynkr Skills — Knowledge Map

## At a glance

| Skills covered | 138 index rows: 105 skills and 33 sub-agents |

## The Skill Map — six pages

- Index — all 138
- Engagement — 41: Sales 12 · Consult 6

## 0\\. Strategy &amp; Leadership 策略與領導

### [zynkr-gm (0.02)](https://example.com/zynkr-gm)

Reads the company source-of-record chain.
Skill Map: Company teams · Leadership

### planning-prework-pack (0.03)

- ⟳ planning-sources.md

## 1\\. Brand & Marketing 品牌與行銷

### zynkr-content-writer (1.01)

Sub-agents (7): content-idea (1.02)

## Appendix A — sources that need attention

None.
"""


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", nargs="?", help="markdown dump of the weekly ops log")
    ap.add_argument("--blocks", type=int, default=1, help="how many newest blocks to emit (default 1)")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of verbatim markdown")
    ap.add_argument("--heading", metavar="TEXT",
                    help="emit the section under the first heading containing TEXT (any big doc), not weekly blocks")
    ap.add_argument("--tab", metavar="NAME",
                    help="only the blocks of this tab of the Doc: the config's sources.ops_weekly.tab")
    ap.add_argument("--doc-tab", action="append", default=[], metavar="TITLE",
                    help="a tab title of the Doc, once for every tab it has: says where --tab ends")
    ap.add_argument("--selftest", action="store_true", help="run embedded sample and exit 0/1")
    args = ap.parse_args(argv)
    if args.selftest:
        try:
            return selftest()
        except AssertionError as e:
            print(f"SELFTEST FAILED: {e!r}", file=sys.stderr)
            return 1
    if not args.path:
        ap.error("path is required (or use --selftest)")
    if args.doc_tab and not args.tab:
        ap.error("--doc-tab says where --tab ends: give --tab too")
    if args.heading and args.tab:
        ap.error("--tab chooses among the date blocks: it does not go with --heading")
    with open(args.path, encoding="utf-8") as fh:
        text = unwrap(fh.read())
    if args.heading:
        sec = extract_heading(text, args.heading)
        if not sec:
            print(f"no heading contains {args.heading!r}; the doc's top headings are:", file=sys.stderr)
            for h in top_headings(text):
                print(f"  {h}", file=sys.stderr)
            return 1
        if args.json:
            json.dump(sec, sys.stdout, ensure_ascii=False, indent=2)
            print()
        else:
            print(sec["heading"])
            print()
            print(sec["body"])
        print(f"[extract_newest_block] section {sec['heading']!r}: lines {sec['line_start']}–{sec['line_end']}",
              file=sys.stderr)
        return 0
    notes = []
    try:
        blocks, total = extract(text, n=args.blocks, tab=args.tab, doc_tabs=args.doc_tab, notes=notes)
    except NoTab as e:
        print(str(e), file=sys.stderr)
        return 1
    for note in notes:
        print("[extract_newest_block] " + note, file=sys.stderr)
    if not blocks:
        print("no `## <Mon DD, YYYY>` date heading found" + (" in tab %r" % args.tab if args.tab else ""), file=sys.stderr)
        return 1
    if args.json:
        json.dump(blocks, sys.stdout, ensure_ascii=False, indent=2)
        print()
    else:
        for b in blocks:
            print(b["heading"])
            print()
            print(b["body"])
            print()
    print(f"[extract_newest_block] {len(blocks)}/{total} blocks emitted; newest={blocks[0]['date_iso']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
