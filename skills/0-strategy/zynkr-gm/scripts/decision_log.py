#!/usr/bin/env python3
"""decision_log.py — what the GM has already answered (SKB-197). Read-only, stdlib only.

The decision log is the GM's own Sheet: one tab holds every answer the GM gave, another every question
that was asked and never answered. The brief looks each question up here before it asks it (SKILL.md,
Step 4b). The script finds the earlier rows; whether they settle the question is the reader's call.

    decision_log.py <export.xlsx>                       is the log whole: rows, newest dates, kinds
    decision_log.py <export.xlsx> --asks <asks.txt>     the earlier rows on each question in the file
    decision_log.py --selftest

<asks.txt> holds one question a line: the words to look it up by. A line `kind: <種類>` lists every row of
that kind instead, one short line each; a line `from: <words> <YYYY-MM-DD>` lists the rows since that day whose
來源 holds those words; a row's id prints that row. The words go in a file and never on
the command line, because they come from sheets other people edit and a shell would run what stands in
them.

For each question it prints the closest five answers and four unanswered questions, topped up with the
newest when few rows hold the words; the newest five answers and two unanswered questions of each
tracker number asked; the newest three answers of the kind most of these belong to; and, for an answer
that was replaced, the rows that replaced it. A row is printed in full once, and as `above` after that.
Chinese may be written with or without spaces between the words.

<export.xlsx> is the whole Sheet exported as .xlsx, the one form that keeps every cell in its column: a
CSV read of the same Sheet drops empty cells, and every cell after them moves up a column. --answers
and --unanswered name the two tabs (the config's `sources.decision_log.tabs`). Columns are found by
their header, which is a tab's first row that is not empty. --before YYYY-MM-DD shows the log as it
stood before that day, for a brief run "as of" an earlier date.

Exit 0 = read whole. Exit 2 = NOT READ, with the reason on one line: a file that is cut or is not an
.xlsx, a tab that is gone, a column that is gone or stands twice. It never reads around one of these.

The part between the two `core` lines is also what the cloud routine runs: the prompt's template
carries it word for word, and scripts/tests/zynkr-gm-decision-log.test.ts fails when the two differ.
"""
# --- core ---
import argparse, base64, io, re, sys, zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, timedelta

M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
DAY = {"answers": "決定日期", "unanswered": "問的日期"}
COLS = {  # what a verdict rests on, so a tab without one of these is not read; only 我的建議 may be missing
    "answers": ["專案表 #", "問題", "另一條路／當時的選項", "我的建議", "你的決定", "理由（你的原話）", "後來怎麼了", "什麼時候可以再問", "狀態"],
    "unanswered": ["專案表 #", "問題", "當時的選項", "後來怎麼了", "現在還要問嗎"],
}
# a tracker number · an amount · a date · another number · a Latin word · a run of Chinese
WORD = r"\d+\.\d+(?![\d.])|\d{1,3}(?:,\d{3})+|\d{4}-\d\d?-\d\d?|\d+(?:[/.]\d+)*[A-Za-z]*|[A-Za-z][A-Za-z0-9&'_-]*[A-Za-z0-9]|[^\W\d_a-zA-Z]+"


def iso(d):  # a date as text, or as the day number a date cell is exported as
    m = re.match(r"(\d{4})\D(\d\d?)\D(\d\d?)", d)
    if m:
        return "%s-%02d-%02d" % (m[1], int(m[2]), int(m[3]))
    return str(date(1899, 12, 30) + timedelta(int(float(d)))) if re.fullmatch(r"\d{5}(\.\d+)?", d) else ""


def load(path, tabs):
    raw = open(path, "rb").read()
    if raw[:2] != b"PK":  # the tool's answer saved as text: the file is the long base64 run in it
        raw = re.sub(rb"\\[rn]|\s", b"", raw).replace(b"\\", b"")
        raw = base64.b64decode(max(re.findall(rb"[A-Za-z0-9+/]{100,}={0,2}", raw), key=len, default=b""))
    if not zipfile.is_zipfile(io.BytesIO(raw)):
        raise ValueError("the export is cut short, or is not an .xlsx file")
    book = zipfile.ZipFile(io.BytesIO(raw))

    def xml(name):
        part = book.read(name)
        if b"<!DOCTYPE" in part:  # an export never carries one
            raise ValueError("a DTD in " + name)
        return ET.fromstring(part)

    text = lambda el: "".join(t.text or "" for t in el.iter(M + "t"))
    shared = [text(s) for s in xml("xl/sharedStrings.xml").iter(M + "si")]
    style, codes = xml("xl/styles.xml"), dict({str(n): "d" for n in range(14, 23)}, **{"9": "%", "10": "%"})
    for f in style.findall(M + "numFmts/" + M + "numFmt"):  # a number format, without the text it quotes
        codes[f.get("numFmtId")] = re.sub(r'"[^"]*"|\[[^]]*\]|\\.', "", f.get("formatCode"))
    forms = [codes.get(x.get("numFmtId"), "") for x in style.find(M + "cellXfs")]

    def shown(v, form):  # a number as the Sheet shows it: a date, a percentage, or as it is
        return re.search("[dy]", form, re.I) and iso(v) or ("%g%%" % (float(v) * 100) if "%" in form else v)

    target = {r.get("Id"): "xl/" + r.get("Target").split("xl/")[-1] for r in xml("xl/_rels/workbook.xml.rels")}
    sheet = {s.get("name"): target[s.get(RID)] for s in xml("xl/workbook.xml").iter(M + "sheet")}
    log = []
    for role, tab in tabs.items():
        if tab not in sheet:
            raise ValueError("no tab named " + tab)
        rows = []
        for row in xml(sheet[tab]).iter(M + "row"):
            cells = {}
            for c in row.iter(M + "c"):
                v, t = c.findtext(M + "v") or "", c.get("t", "n")
                v = shared[int(v)] if t == "s" else text(c) if t == "inlineStr" else shown(v, forms[int(c.get("s", 0))]) if v and t == "n" else v
                cells[re.match("[A-Z]+", c.get("r"))[0]] = " ".join(v.split())
            if any(cells.values()):
                rows.append((row.get("r"), cells))
        head = {k: h for k, h in rows[0][1].items() if h} if rows else {}  # the first row that is not empty
        for h in ["編號", DAY[role], "種類"] + COLS[role]:
            n = list(head.values()).count(h)
            if n > 1 or not n and h != "我的建議":
                raise ValueError("tab %s has %s column %s" % (tab, "more than one" if n else "no", h))
        for n, cells in rows[1:]:
            r = {h: cells.get(k, "") for k, h in head.items()}
            log.append(dict(r, role=role, day=iso(r[DAY[role]]), id=r["編號"] or "%s row %s" % (tab, n)))
    return log


def find(log, ask):
    texts = ["\n".join([r["id"]] + [r.get(c, "") for c in COLS[r["role"]]]) for r in log]
    of = lambda role, rows: [i for i in rows if log[i]["role"] == role]
    newest = lambda rows, n: sorted(rows, key=lambda i: (log[i]["day"], i), reverse=True)[:n]

    def look(w):
        pat = re.escape(w.rstrip("0")) + "0*" if re.fullmatch(r"\d+\.\d*[1-9]0+", w) else re.escape(w)  # a number cell drops the last zero
        pat = (r"(?<![\d.])" if w[0].isdigit() else r"(?<![A-Za-z])" if w[0].isascii() else "") + pat + (r"(?![.,]?\d)" if w[-1].isdigit() else "")
        return pat, [i for i, t in enumerate(texts) if re.search(pat, t, re.I)]

    score, more, none = Counter(), [], []
    for w in sorted(set(re.findall(WORD, ask))):
        pat, hit = look(w)
        if re.fullmatch(r"\d+\.\d+", w):  # a tracker number brings its own rows, whatever else they say
            own = [i for i in hit if re.search(pat, log[i]["專案表 #"])]
            more += newest(of("answers", own), 5) + newest(of("unanswered", own), 2)
        # Chinese has no spaces: a phrase that no row holds whole is looked up by its pairs of characters
        pairs = [] if hit or w.isascii() else [look(w[n : n + 2])[1] for n in range(len(w) - 1)]
        for rows in [hit] + pairs:
            for i in rows:  # a word that few rows hold counts for more
                score[i] += 1 / len(rows)
        none += [] if hit else [w]
    rank = sorted(range(len(log)), key=lambda i: (round(score[i], 6), log[i]["day"], i), reverse=True)
    best = of("answers", rank)[:5] + of("unanswered", rank)[:4]
    kinds = Counter()
    for i in best:
        kinds[log[i]["種類"]] += score[i]
    for kind, _ in kinds.most_common(1):  # the newest answers on the same subject, in whatever words
        more += newest([i for i in of("answers", rank) if log[i]["種類"] == kind], 3)
    best = list(dict.fromkeys(best + more))
    for i in best:  # an answer that was replaced names the rows that replaced it: bring those too
        if "取代" in log[i].get("狀態", ""):
            ids = re.findall(r"[A-Za-z0-9-]+", log[i]["後來怎麼了"])
            best += [n for n, r in enumerate(log) if r["id"] in ids and n not in best]
    return [log[i] for i in best], none


def line(r, cut=0):  # cut: a short line, for a list
    said = "answered %s" if r["role"] == "answers" else "asked %s, NO ANSWER"
    cols = ["專案表 #", "問題", "你的決定", "狀態"] if cut else COLS[r["role"]]
    cells = ["%s: %s" % (c, r[c][:cut] + "…" if 0 < cut < len(r[c]) else r[c]) for c in cols if r.get(c)]
    return " | ".join(["[%s] " % r["id"] + said % (r["day"] or "(no date)")] + cells)


def main(argv, view=lambda log: log):
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--asks", default="")
    ap.add_argument("--answers", default="決定")
    ap.add_argument("--unanswered", default="問過沒回")
    a = ap.parse_args(argv)
    try:
        log = view(load(a.file, {"answers": a.answers, "unanswered": a.unanswered}))
        asks = open(a.asks, encoding="utf-8").read().splitlines() if a.asks else []
    except Exception as e:
        print("NOT READ: %s" % (e or type(e).__name__))
        return 2
    for role, what in (("answers", "answered"), ("unanswered", "asked and never answered")):
        days = [r["day"] for r in log if r["role"] == role]
        print("%d %s, newest %s" % (len(days), what, max(days, default="") or "-"))
    if not all(r["day"] for r in log):
        print("no date that can be read: " + ", ".join(r["id"] for r in log if not r["day"]))
    print("kinds: " + " · ".join("%s %d" % k for k in Counter(r["種類"] or "(none)" for r in log).most_common()))
    seen = set()
    for ask in filter(None, map(str.strip, asks)):
        if ask.startswith("kind:"):
            rows = [r for r in log if (r["種類"] or "(none)") == ask[5:].strip()]
            print("\n== %s: %s" % (ask, "%d row(s)" % len(rows) if rows else "no kind of that name"))
            print("\n".join(line(r, 60) for r in rows))
        elif ask.startswith("from:"):
            words, _, since = ask[5:].strip().rpartition(" ")
            rows = [r for r in log if words and iso(since) and words in r.get("來源", "") and r["day"] >= since]
            print("\n== %s: %d row(s)" % (ask, len(rows)))
            print("\n".join(line(r) for r in rows))
        elif ask in {r["id"] for r in log}:
            print("\n== %s\n%s" % (ask, "\n".join(line(r) for r in log if r["id"] == ask)))
        else:
            rows, none = find(log, ask)
            print("\n== " + ask + ("\nin no row: " + ", ".join(none) if none else ""))
            print("\n".join("[%s] above" % r["id"] if id(r) in seen else line(r) for r in rows))
            seen.update(map(id, rows))  # by the row itself: two rows may carry one 編號
    return 0
# --- end core ---


def as_of(log, day):
    """The log as it stood before that day: the later rows are gone, and so is what was written into a row
    later. An answer stays marked as replaced when the row that replaced it was there already. A row whose
    date cannot be read stays, and says so."""
    then = [r for r in log if r["day"] < day]
    known = {r["id"] for r in then}
    out = []
    for r in then:
        named = re.findall(r"[A-Za-z0-9-]+", r["後來怎麼了"]) if "取代" in r.get("狀態", "") else []
        by = [i for i in named if i in known and i != r["id"]]
        out.append(dict(r, **{"後來怎麼了": "見 " + " ".join(by) if by else "", "狀態": "被取代" if by else "", "現在還要問嗎": ""}))
    return out


def cli(argv):
    if {"-h", "--help"} & set(argv):
        print(__doc__)
        return 0
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--before", type=iso, default=None, metavar="YYYY-MM-DD")
    a, rest = ap.parse_known_args(argv)
    if a.before == "":
        ap.error("--before takes a day as YYYY-MM-DD")
    return main(rest, (lambda log: as_of(log, a.before)) if a.before else lambda log: log)


# ── self-test: every row below is made up ────────────────────────────────────
ANSWERS = ["編號", "決定日期", "種類", "專案表 #", "問題", "你的決定", "理由（你的原話）", "另一條路／當時的選項", "後來怎麼了", "什麼時候可以再問", "狀態"]
UNANSWERED = ["編號", "問的日期", "種類", "專案表 #", "問題", "當時的選項", "後來怎麼了", "現在還要問嗎"]
SAMPLE = {
    "說明": [["anything at all"]],
    "決定": [
        ANSWERS,
        ["A-1", "2026-03-02", "選茶", "9.41", "Which tea goes on the spring list, oolong or jasmine?", "Jasmine", "", "", "", "when the harvest report is out", "有效"],
        ["A-2", "2026-03-09", "店租", "", "Kiosk rent, two years or one?", "One year,\nthen look again", "cash, not \"sentiment\"", "", "", "", "被取代"],
        ["A-3", "46100", "店租", "", "Kiosk rent again: the landlord wants two years", "Two years", "", "", "", "", "有效"],
        ["", "2026/4/6", "排班", "9.4 19.41", "Who opens the shop on Sundays?", "Not now", "", "", "", "", ""],
        ["", "", "", "", "", "", "", "", "", "", ""],
    ],
    "問過沒回": [UNANSWERED, ["Q-1", "2026-04-13", "排班", "", "Who writes the shop's sign?", "A: we do · B: the painter", "", "after the opening"]],
}


def export(sheets, dtd=""):
    """A made-up export, as Google writes one: shared strings, empty cells kept as cells with no value, a
    cell with a quote as rich text. The cells in `typed` are written as numbers, the way a Sheet stores a
    date, a percentage or a number typed into it: {what the cell says here: (its style, its value)}."""
    typed = {"46100": (1, "46100"), "46101": (2, "46101"), "20%": (4, "0.2"), "9.1": (0, "9.1"), "48000": (5, "48000")}
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    shared, parts, names, rels = [], {}, "", ""
    for n, (tab, rows) in enumerate(sheets.items(), 1):
        body = ""
        for y, cells in enumerate(rows, 1):
            body += '<row r="%d">' % y
            for x, v in enumerate(cells):
                ref = "%s%d" % (chr(65 + x), y)
                if not v:
                    body += '<c r="%s" s="3"/>' % ref
                elif v in typed:
                    body += '<c r="%s" s="%d"><v>%s</v></c>' % (ref, *typed[v])
                else:
                    runs = ["<r><t>%s</t></r>" % esc(p) for p in v.split("@")] if '"' in v else ["<t>%s</t>" % esc(v)]
                    shared.append("<si>%s</si>" % "".join(runs))
                    body += '<c r="%s" t="s"><v>%d</v></c>' % (ref, len(shared) - 1)
            body += "</row>"
        parts["xl/worksheets/sheet%d.xml" % n] = '<worksheet xmlns="%s"><sheetData>%s</sheetData></worksheet>' % (M[1:-1], body)
        names += '<sheet name="%s" sheetId="%d" r:id="rId%d"/>' % (tab, n, n)
        rels += '<Relationship Id="rId%d" Target="worksheets/sheet%d.xml"/>' % (n, n)
    parts["xl/workbook.xml"] = dtd + '<workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets></workbook>' % (M[1:-1], RID[1:-3], names)
    parts["xl/_rels/workbook.xml.rels"] = "<Relationships>%s</Relationships>" % rels
    parts["xl/styles.xml"] = '''<styleSheet xmlns="%s"><numFmts><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd"/>
        <numFmt numFmtId="165" formatCode="[$NT$ d]#,##0&quot; a day&quot;"/></numFmts><cellXfs><xf numFmtId="0"/><xf numFmtId="164"/>
        <xf numFmtId="14"/><xf/><xf numFmtId="9"/><xf numFmtId="165"/></cellXfs></styleSheet>''' % M[1:-1]
    parts["xl/sharedStrings.xml"] = '<sst xmlns="%s">%s</sst>' % (M[1:-1], "".join(shared))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, xml in parts.items():
            z.writestr(name, xml)
    return out.getvalue()


def selftest():
    import contextlib, json, os, tempfile
    folder = tempfile.mkdtemp(prefix="decision-log-")
    file, asked = os.path.join(folder, "log.xlsx"), os.path.join(folder, "asks.txt")
    tabs = {"answers": "決定", "unanswered": "問過沒回"}

    def run(data, *args, asks=None):
        with open(file, "wb") as fh:
            fh.write(data)
        if asks is not None:
            with open(asked, "w", encoding="utf-8") as fh:
                fh.write("\n".join(asks))
            args = (*args, "--asks", asked)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli([file, *args])
        return code, out.getvalue()

    def edited(changes):  # the sample with some cells changed: {(tab, row, column): text}
        sheets = {k: [list(r) for r in v] for k, v in SAMPLE.items()}
        for (tab, y, column), v in changes.items():
            sheets[tab][y][SAMPLE[tab][0].index(column)] = v
        return export(sheets)

    whole = export(SAMPLE)
    try:
        code, out = run(whole)
        assert code == 0 and "4 answered, newest 2026-04-06" in out and "1 asked and never answered, newest 2026-04-13" in out, out
        assert "kinds: 店租 2 · 排班 2 · 選茶 1" in out and "no date" not in out, out
        # every cell stands under its own header: empty cells, commas, line breaks, rich text, date cells
        log = load(file, tabs)
        a1, a2, a3, a4, q1 = log
        assert (a1["理由（你的原話）"], a1["後來怎麼了"], a1["什麼時候可以再問"], a1["狀態"]) == ("", "", "when the harvest report is out", "有效"), a1
        assert (a2["你的決定"], a2["理由（你的原話）"], a2["狀態"]) == ("One year, then look again", 'cash, not "sentiment"', "被取代"), a2
        assert (a3["day"], a4["day"], a4["id"]) == ("2026-03-19", "2026-04-06", "決定 row 5"), (a3, a4)
        assert (q1["id"], q1["role"], q1["現在還要問嗎"]) == ("Q-1", "unanswered", "after the opening"), q1
        # a day or a percentage typed into a cell reads as the Sheet shows it, and a plain number stays one
        run(edited({("決定", 1, "什麼時候可以再問"): "46100", ("決定", 2, "什麼時候可以再問"): "46101", ("決定", 1, "你的決定"): "20%", ("決定", 2, "你的決定"): "48000"}))
        b1, b2 = load(file, tabs)[:2]
        assert (b1["什麼時候可以再問"], b1["你的決定"], b2["什麼時候可以再問"], b2["你的決定"]) == ("2026-03-19", "20%", "2026-03-20", "48000"), (b1, b2)
        run(whole)
        # the same file saved as text, as a tool answer may be: base64 inside JSON, once or twice wrapped
        inner = json.dumps({"id": "x", "content": base64.b64encode(whole).decode()}).replace("/", "\\/")
        wrapped = base64.encodebytes(whole).decode()
        for text in (inner, json.dumps([{"type": "text", "text": inner}]), json.dumps({"content": wrapped}), wrapped):
            assert run(text.encode())[0] == 0, text[:80]
            assert load(file, tabs) == log, text[:80]
        # what is not whole is refused, with the reason on one line: a cut file, a tab or any column that is gone, a
        # column that stands twice, a header that is not on top. Only the column of suggestions may be missing, as here.
        gone = [({(tab, 0, c): "又一欄"}, "no column " + c) for tab, role in (("決定", "answers"), ("問過沒回", "unanswered"))
                for c in ["編號", DAY[role], "種類"] + COLS[role] if c != "我的建議"]
        beside = lambda tab, name, cells: export({**SAMPLE, tab: [r + [v] for r, v in zip(SAMPLE[tab], [name] + cells)]})
        twice = [(beside("決定", "你的決定", [""] * 5), "more than one column 你的決定"), (beside("問過沒回", "現在還要問嗎", ["no"]), "more than one column 現在還要問嗎"),
                 (export({**SAMPLE, "決定": SAMPLE["決定"][1:] + SAMPLE["決定"][:1]}), "no column 編號")]
        for data, why in [(whole[:-400], "cut short"), (b"", "cut short"), (b'{"error": "not found"}', "cut short"),
                          (export({k: v for k, v in SAMPLE.items() if k != "問過沒回"}), "問過沒回"),
                          (export({**SAMPLE, "決定": []}), "決定"), (export(SAMPLE, "<!DOCTYPE x>"), "DTD")] + [(edited(c), why) for c, why in gone] + twice:
            code, out = run(data)
            assert code == 2 and out.startswith("NOT READ: ") and why in out and out.count("\n") == 1, (why, code, out)
        assert run(whole, "--asks", file + ".gone")[0] == 2     # nor is a file of questions that is not there an empty one
        # a log that has no rows yet is whole
        code, out = run(export({"決定": [[], ANSWERS], "問過沒回": [UNANSWERED]}), asks=["tea", "", "  "])
        assert code == 0 and "0 answered, newest -" in out and out.endswith("\n== tea\nin no row: tea\n\n"), out
        # with more rows than one question prints, the closest come first
        filler = [dict(a3, id="F-%d" % n, day="2026-05-%02d" % n, 種類="else", 問題="Something else", 你的決定="Fine") for n in range(1, 10)]
        big = log + filler + [dict(q1, id="G-%d" % n, 種類="else", 問題="Another", 當時的選項="") for n in range(1, 6)]
        ids = lambda ask, rows=big: [r["id"] for r in find(rows, ask)[0]]
        for ask in ("9.41", "#9.41", "（9.41）", "9.41?", "9.41.", "第9.41項", "9.41/9.42", "9.42,9.41", "9.41-9.42", "9.42+9.41", "spring:", "oolong/jasmine", "tea、spring", "TEA"):
            assert ids(ask)[0] == "A-1", (ask, ids(ask))
        assert re.findall(WORD, "NT$1,234,000 3/2-3/9 2026-03-02 2B 4.5.6 a re-ask VIP茶席") == ["NT", "1,234,000", "3/2", "3/9", "2026-03-02", "2B", "4.5.6", "re-ask", "VIP", "茶席"]
        # Chinese is found however it is spaced: a phrase no row holds whole goes by its pairs of characters
        zh = [dict(a1, id="Z", day="2026-01-05", 問題="菜單要不要加冰淇淋", **{"專案表 #": "9.42"})]
        for ask in ("菜單 冰淇淋", "冰淇淋", "菜單上是否加入冰淇淋口味", "9.99冰淇淋口味的菜單"):
            assert ids(ask, zh + big)[0] == "Z", (ask, ids(ask, zh + big))
        for ask, none in (("41", ["41"]), ("19.4", ["19.4"]), ("asmine", ["asmine"]), ("9.41 sentiment 茶", ["茶"]), ("landlord wants", [])):
            assert find(big, ask)[1] == none, (ask, find(big, ask)[1])
        assert ids("9.4")[0] == "決定 row 5" and ids("A-3")[0] == "A-3" and "Q-1" in ids("painter"), (ids("9.4"), ids("A-3"))
        assert ids("zebra", log) == ["決定 row 5", "A-3", "A-2", "A-1", "Q-1"], ids("zebra", log)   # a short log is shown whole
        # a tracker number brings its own rows even when others hold more of the words, and its answers
        # even when it was asked many times after them
        rare = [dict(a3, id="R-%d" % n, day="2026-06-01", 問題="rare%d" % n) for n in range(6)]
        many = [dict(a1, id="N-%d" % n, day="2026-02-%02d" % (n + 1), 種類="N") for n in range(8)]
        late = [dict(q1, id="L-%d" % n, day="2026-08-%02d" % (n + 1), 問題="Still open?", **{"專案表 #": "9.41"}) for n in range(8)]
        got = ids("9.41 rare0 rare1 rare2 rare3 rare4 rare5", rare + many + late)
        assert {"N-7", "N-6", "N-5", "N-4", "N-3", "L-7", "L-6"} <= set(got) and "N-2" not in got, got
        # the newest answers of the same kind come too, in whatever words
        assert "K" in ids("landlord", big + [dict(a3, id="K", day="2026-07-01", 問題="What colour is the door?", 你的決定="Green")]), ids("landlord")
        # a number cell holds 9.10 as 9.1, and a replaced answer brings the rows that replaced it
        run(edited({("決定", 1, "專案表 #"): "9.1", ("決定", 2, "後來怎麼了"): "見A-3這一列"}))
        log = load(file, tabs)
        assert log[0]["專案表 #"] == "9.1" and ids("9.10", log + filler)[0] == ids("9.1", log + filler)[0] == "A-1", ids("9.10", log + filler)
        got = ids("sentiment", log[:2] + [dict(log[2], 種類="moved")] + filler)
        assert got[0] == "A-2" and got[-1] == "A-3", got
        # a list by kind is short, names the rows without one, and says when there is no such kind
        code, out = run(edited({("決定", 1, "種類"): ""}), asks=["kind: (none)", "kind: 排班", "kind: none like it"])
        assert "\n== kind: (none): 1 row(s)\n[A-1] answered 2026-03-02 | 專案表 #: 9.41 | 問題: Which tea goes on the spring list, oolong or jasmine? | 你的決定: Jasmine | 狀態: 有效\n" in out, out
        assert "== kind: 排班: 2 row(s)" in out and "== kind: none like it: no kind of that name" in out, out
        # a row is printed whole once, and nothing in the file of questions is run or lost
        long = "Two years, and then again. " * 30 + "But only until June."
        code, out = run(edited({("決定", 3, "你的決定"): long}), asks=["landlord $(id) `id`", "landlord"])
        assert code == 0 and "== landlord $(id) `id`\n" in out and out.count("But only until June.") == 1 and "\n[A-3] above\n" in out, out
        code, out = run(whole, asks=["shop", "A-3", "決定 row 5"])     # a row's id alone prints that row, and only that
        assert out.split("\n== ")[2:] == ["A-3\n" + line(a3) + "\n", "決定 row 5\n" + line(a4) + "\n"], out
        # `above` points at a row that was printed, also when two rows carry one id
        extra = [["A-2", "2026-01-%02d" % n, "else", "", what, "Yes", "", "", "", "", ""] for n, what in ((1, "A lamp?"), (2, "A stool?"))]
        code, out = run(export({**SAMPLE, "決定": SAMPLE["決定"] + [["B-%d" % n, "2026-05-01", "else", "", "Else?", "Fine", "", "", "", "", ""] for n in range(6)] + extra}), asks=["lamp", "stool"])
        assert out.count("A stool?") == 1 and out.count("A lamp?") == 1 and out.index("A lamp?") < out.index("== stool") < out.index("A stool?"), out
        # an answer may only point at the suggestion, so that stands beside it
        code, out = run(beside("決定", "我的建議", ["Both, if the shelf has room", "", "", "", ""]), asks=["shelf"])
        assert "| 我的建議: Both, if the shelf has room | 你的決定: Jasmine |" in out, out
        # as of an earlier day: no later row, and nothing written into a row later, but a replacement known by then
        late = {("決定", 2, "後來怎麼了"): "見A-3，之後改成三年", ("決定", 1, "決定日期"): "next week", ("問過沒回", 1, "後來怎麼了"): "settled"}
        code, out = run(edited(late), "--before", "2026-03-19", asks=["kiosk"])
        assert code == 0 and "2 answered, newest 2026-03-09" in out and "0 asked and never answered" in out, out
        assert "no date that can be read: A-1" in out and "[A-1] answered (no date)" in out, out
        assert "[A-2] answered 2026-03-09" in out and "A-3" not in out and "取代" not in out, out
        code, out = run(edited(late), "--before", "2026-5-1", asks=["sentiment"])
        assert "後來怎麼了: 見 A-3 | 狀態: 被取代" in out and "[A-3] answered" in out and "三年" not in out and "settled" not in out, out
        # other tab names
        other = {"Answers": SAMPLE["決定"], "Open": SAMPLE["問過沒回"]}
        assert run(export(other), "--answers", "Answers", "--unanswered", "Open")[0] == 0 and run(export(other))[0] == 2
    finally:
        for name in os.listdir(folder):
            os.remove(os.path.join(folder, name))
        os.rmdir(folder)
    print("decision_log selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(selftest() if sys.argv[1:] == ["--selftest"] else cli(sys.argv[1:]))
