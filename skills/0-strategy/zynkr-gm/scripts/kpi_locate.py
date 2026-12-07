#!/usr/bin/env python3
"""kpi_locate.py — find the row + A1 cells for one metric on the OKR & KPI Tracker `KPI Dashboard` tab.

Input: values.json — the 2-D array returned by read_sheet_values for the whole tab.
The header row is found, not assumed: the first of the top ten rows whose cells name an Actual column
and a Metric or Tracker column. A note above the table that only mentions one of those words is not
it. Its columns are resolved BY HEADER TEXT, never by position. Recognised headers (case-insensitive contains):
  Function · Metric · Tracker # · Actual · Owner · As of · Source · Notes
The period's target columns are named by the caller, never typed here: --target-column "<header>", once
per column, from the config's period.quarters[].target_column. Without it, every header that ends in
`target` counts, left to right.
Extra/unknown columns are ignored; missing optional columns yield null.

Selectors (one required):
  --tracker 1.03            match if the id appears anywhere in the row's Tracker cell, ranges like
                            "2.01–2.03" expanded (same major only; their two ends always count), and
                            full-width forms read as their ASCII ones, in the cell and in the argument
  --metric-substring Runway case-insensitive substring of the Metric cell (fallback for rows without a #)

Output (JSON): {row_index (0-based), a1_row (1-based), actual_a1, asof_a1|null, source_a1|null,
                notes_a1|null, tracker, metric, owner, function, actual,
                targets: [{column, a1|null, value}] in the order asked for,
                also: [other matching 0-based row indexes]}
Exit 1 with {"error": ...} when nothing matches or a required column is missing.

Python 3 stdlib only.
"""
import argparse
import json
import re
import sys
import unicodedata

HEADER_ALIASES = {
    "function": ("function", "功能", "部門"),
    "metric": ("metric", "指標", "kpi"),
    "tracker": ("tracker", "tracker #", "追蹤", "#"),
    "actual": ("actual", "實際"),
    "owner": ("owner", "負責人"),
    "asof": ("as of", "asof", "as-of", "as_of", "更新日"),
    "source": ("source", "來源"),
    "notes": ("notes", "note", "備註"),
}
ID_FIND_RE = re.compile(r"\d+\.\d+", re.ASCII)
# A range anywhere in a cell: two ids joined by a dash, a minus, a tilde, an arrow or 到, spaces allowed.
# The cell is NFKC-normalised first, so full-width digits, dots, dashes and tildes read as ASCII.
RANGE_RE = re.compile(r"(\d+)\.(\d+)\s*[-‐-―−~〜→到]\s*(\d+)\.(\d+)", re.ASCII)


def col_letter(idx):
    """0-based column index → A1 letters."""
    s = ""
    idx += 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def find_header_row(values):
    """The header row's index. Of the top ten rows whose cells name an Actual column and a Metric or
    Tracker column, it is the one that names the most columns, a cell that is exactly a column's name
    counting before one that only holds the word; the first such row when two are level. So a title or
    a note above the table is not the header, even one that holds two of those words (`KPI Dashboard`
    beside `Actuals as of …`; the live sheet opens with a note). When no row holds both, the first row
    that mentions Metric or Tracker, as before, else row 0: locate() then says which column is missing."""
    best, loose = None, None
    for i, row in enumerate(values[:10]):
        cols, exact = _resolve(row)
        if "actual" in cols and ("metric" in cols or "tracker" in cols):
            score = (len(exact), len(cols))
            if best is None or score > best[0]:
                best = (score, i)
        joined = " ".join(str(c) for c in row).lower()
        if loose is None and ("metric" in joined or "tracker" in joined):
            loose = i
    return best[1] if best else (loose or 0)


def resolve_columns(header):
    """Map logical keys → column index by header text. Three passes: exact, startswith, contains;
    each column is claimed at most once, so one column never serves two keys."""
    return _resolve(header)[0]


def _resolve(header):
    """resolve_columns' work, and with it the keys a cell names exactly (find_header_row weighs them)."""
    cols, claimed, exact = {}, set(), set()
    lowered = [str(h).strip().lower() for h in header]
    for mode in ("exact", "prefix", "contains"):
        for key, aliases in HEADER_ALIASES.items():
            if key in cols:
                continue
            for j, h in enumerate(lowered):
                if not h or j in claimed:
                    continue
                for a in aliases:
                    if a == "#":
                        hit = h == "#"
                    elif mode == "exact":
                        hit = h == a
                    elif mode == "prefix":
                        hit = h.startswith(a)
                    else:
                        hit = a in h
                    if hit:
                        cols[key] = j
                        claimed.add(j)
                        if mode == "exact":
                            exact.add(key)
                        break
                if key in cols:
                    break
    return cols, exact


def expand_ids(cell, max_span=None):
    """Every tracker id a `Tracker #` cell names. '1.01/1.02/1.10' → {...}; '2.01–2.03' → {2.01,2.02,2.03},
    ranges only within the same major (a range across majors gives its two ends). A range is found anywhere
    in the cell, its two ends always count as written, and any other id counts wherever it stands, so
    '2.01–2.03 · 2.05', '2.01－2.03 (P0)', '2.05（P0）' and '#2.05' read too. Full-width forms read as
    ASCII. With max_span (the knowledge check sets it; the brief does not), a range wider than that, or
    whose ends differ in width, gives its two ends only."""
    ids = set()
    if not cell:
        return ids
    text = unicodedata.normalize("NFKC", str(cell))

    def take(m):
        maj1, min1, maj2, min2 = m.groups()
        ids.update((f"{maj1}.{min1}", f"{maj2}.{min2}"))
        lo, hi = sorted((int(min1), int(min2)))
        if maj1 == maj2 and (max_span is None or (len(min1) == len(min2) and hi - lo <= max_span)):
            width = max(len(min1), len(min2))
            ids.update(f"{maj1}.{k:0{width}d}" for k in range(lo, hi + 1))
        return " "

    ids.update(ID_FIND_RE.findall(RANGE_RE.sub(take, text)))
    return ids


def norm_id(s):
    return unicodedata.normalize("NFKC", str(s)).strip()


def target_columns(header, cols, names=None):
    """The sheet's target columns as [(header text, index or None)], in the order asked for.
    With names (the config's period.quarters[].target_column) each is matched to a header cell, case and
    outer spaces ignored; a name the sheet does not have gives None. Without names, every header that ends
    in `target` counts, left to right. A column another key already holds is never a target."""
    lowered = [str(h).strip().lower() for h in header]
    taken = set(cols.values())
    if names:
        out = []
        for name in names:
            key = str(name).strip().lower()
            out.append((str(name).strip(), next((j for j, h in enumerate(lowered) if h == key and j not in taken), None)))
        return out
    return [(str(header[j]).strip(), j) for j, h in enumerate(lowered) if h.endswith("target") and j not in taken]


def locate(values, tracker=None, metric_substring=None, targets=None):
    if not values:
        return {"error": "empty values"}
    hrow = find_header_row(values)
    header = values[hrow]
    cols = resolve_columns(header)
    if "actual" not in cols:
        return {"error": f"no 'Actual' column in header row {hrow}: {header}"}
    if tracker is None and metric_substring is None:
        return {"error": "need --tracker or --metric-substring"}
    hits = []
    for i in range(hrow + 1, len(values)):
        row = values[i]

        def cell(key):
            j = cols.get(key)
            return str(row[j]).strip() if j is not None and j < len(row) else ""

        if tracker is not None:
            if "tracker" not in cols:
                return {"error": "no 'Tracker #' column; use --metric-substring"}
            if norm_id(tracker) in expand_ids(cell("tracker")):
                hits.append(i)
        else:
            if metric_substring.lower() in cell("metric").lower():
                hits.append(i)
    if not hits:
        return {"error": f"no row matches {'tracker=' + tracker if tracker else 'metric~' + metric_substring}"}
    i = hits[0]
    row = values[i]

    def cell(key):
        j = cols.get(key)
        return str(row[j]).strip() if j is not None and j < len(row) else ""

    def a1(key):
        j = cols.get(key)
        return f"{col_letter(j)}{i + 1}" if j is not None else None

    return {
        "row_index": i, "a1_row": i + 1,
        "actual_a1": a1("actual"), "asof_a1": a1("asof"), "source_a1": a1("source"), "notes_a1": a1("notes"),
        "tracker": cell("tracker"), "metric": cell("metric"), "owner": cell("owner"), "function": cell("function"),
        "actual": cell("actual"),
        "targets": [{"column": name, "a1": f"{col_letter(j)}{i + 1}" if j is not None else None,
                     "value": str(row[j]).strip() if j is not None and j < len(row) else ""}
                    for name, j in target_columns(header, cols, targets)],
        "columns": {k: col_letter(v) for k, v in cols.items()},
        "also": hits[1:],
    }


SAMPLE_VALUES = [
    ["Function", "Metric", "Tracker #", "Q3 target", "Q4 target", "Actual", "Owner"],
    ["1.0 Marketing", "SEO 文章 cadence (articles/week)", "1.03", "1/wk", "1/wk", "", "Peter"],
    ["1.0 Marketing", "About / 敘事線 / 見證 / 廠商 shipped (n of 4)", "1.01/1.02/1.10/1.11", "2", "4", "", "Alex"],
    ["2.0 Sales", "Sales-ops P0 builds live", "2.01–2.03", "1", "3", "", "Peter"],
    ["8.0 Finance", "Runway (months) / Net monthly burn", "", "≥4", "≥4", "", "Peter"],
]
SAMPLE_VALUES_EXTRA = [
    ["Function", "Metric", "Tracker #", "Q3 target", "Q4 target", "Actual", "As of", "Source", "Owner", "Notes"],
    ["4.0 Training", "企業 AI 診斷 engagements", "4.01", "1", "3", "1", "2026-08-13", "CRM", "Peter", ""],
    ["4.0 Training", "陪跑課 / Vibe Coding", "4.05 / 4.07", "", "", "", "", "", "Cleo", ""],
]


def selftest():
    r = locate(SAMPLE_VALUES, tracker="1.03")
    assert r.get("row_index") == 1 and r["a1_row"] == 2 and r["actual_a1"] == "F2", r
    assert r["asof_a1"] is None and r["source_a1"] is None and r["owner"] == "Peter", r
    assert r["targets"] == [{"column": "Q3 target", "a1": "D2", "value": "1/wk"},
                            {"column": "Q4 target", "a1": "E2", "value": "1/wk"}], r   # found by their ending
    # another period's sheet: the columns are the ones the caller names (SKB-173)
    other = [["Function", "Metric", "Tracker #", "Q1 target", "Q2 target", "Actual", "Owner"],
             ["1.0 Marketing", "Cadence", "1.03", "2", "5", "", "Peter"]]
    r2 = locate(other, tracker="1.03", targets=["Q1 target", "q2 TARGET "])
    assert [(t["column"], t["a1"], t["value"]) for t in r2["targets"]] == [("Q1 target", "D2", "2"), ("q2 TARGET", "E2", "5")], r2
    assert r2["actual_a1"] == "F2" and r2["owner"] == "Peter", r2
    r2 = locate(other, tracker="1.03", targets=["Q3 target", "Q2 target"])      # a name the sheet does not have
    assert [(t["a1"], t["value"]) for t in r2["targets"]] == [(None, ""), ("E2", "5")], r2
    r2 = locate(other, tracker="1.03", targets=["Actual"])                      # never a column another key holds
    assert r2["targets"] == [{"column": "Actual", "a1": None, "value": ""}], r2
    assert "q3_target" not in r and "q3" not in r["columns"], r
    r = locate(SAMPLE_VALUES, tracker="1.10")
    assert r.get("row_index") == 2 and r["actual_a1"] == "F3", r
    r = locate(SAMPLE_VALUES, tracker="2.02")           # inside range 2.01–2.03
    assert r.get("row_index") == 3 and r["actual_a1"] == "F4", r
    r = locate(SAMPLE_VALUES, tracker="2.04")
    assert "error" in r, r
    r = locate(SAMPLE_VALUES, metric_substring="runway")
    assert r.get("row_index") == 4 and r["actual_a1"] == "F5" and r["tracker"] == "", r
    r = locate(SAMPLE_VALUES_EXTRA, tracker="4.01")
    assert r["actual_a1"] == "F2" and r["asof_a1"] == "G2" and r["source_a1"] == "H2" and r["notes_a1"] == "J2", r
    assert r["actual"] == "1" and r["owner"] == "Peter", r
    r = locate(SAMPLE_VALUES_EXTRA, tracker="4.07")
    assert r.get("row_index") == 2, r
    assert expand_ids("1.01/1.02/1.10/1.11") == {"1.01", "1.02", "1.10", "1.11"}
    assert expand_ids("2.01–2.03") == {"2.01", "2.02", "2.03"}
    assert expand_ids("2.01-2.03, 4.01") == {"2.01", "2.02", "2.03", "4.01"}
    assert expand_ids("1.08 — 6.01") == {"1.08", "6.01"}   # cross-major → endpoints only
    assert expand_ids("2.01–2.03 · 2.05") == {"2.01", "2.02", "2.03", "2.05"}   # a range inside a list
    assert expand_ids("2.01－2.03 (P0)") == {"2.01", "2.02", "2.03"}   # full-width dash, a note after it
    assert expand_ids("２．０１～２．０３") == {"2.01", "2.02", "2.03"}   # typed full width
    assert expand_ids("2.01·2.02") == {"2.01", "2.02"} and expand_ids("—") == set()
    assert len(expand_ids("2.01–2.30")) == 30                     # the brief reads any range in full
    assert expand_ids("2.01–2.30", max_span=20) == {"2.01", "2.30"}   # too wide for the check: its two ends
    assert expand_ids("2.01–2.030", max_span=20) == {"2.01", "2.030"}   # ends of different widths
    assert expand_ids("2.01–2.03", max_span=20) == {"2.01", "2.02", "2.03"}
    assert expand_ids("2.05（P0）") == {"2.05"} and expand_ids("#2.05") == {"2.05"}   # an id wherever it stands
    assert expand_ids("2.01–2.03–2.05") == {"2.01", "2.02", "2.03", "2.05"}   # a chain keeps its last id
    assert {"2.9", "2.10"} <= expand_ids("2.9–2.10")              # a range's ends count as written
    r = locate(SAMPLE_VALUES, tracker="２．０２")                 # a full-width id reads as ASCII
    assert r.get("row_index") == 3, r
    assert col_letter(0) == "A" and col_letter(25) == "Z" and col_letter(26) == "AA"
    assert "error" in locate([["Function", "Metric"]], tracker="1.03")
    # a note above the table that mentions a header word is not the header, and A1 cells stay the sheet's
    noted = [["Rebased to the Main Tracker. Every metric below maps to a Tracker # (see the Notes column)."], []] + SAMPLE_VALUES
    assert find_header_row(noted) == 2 and find_header_row(SAMPLE_VALUES) == 0 and find_header_row([["Metric only"], ["x"]]) == 0
    r = locate(noted, tracker="1.03")
    assert r.get("row_index") == 3 and r["actual_a1"] == "F4" and [t["a1"] for t in r["targets"]] == ["D4", "E4"], r
    one_cell = [["Metric | Tracker # | Actual, all in one cell"]] + SAMPLE_VALUES
    assert find_header_row(one_cell) == 1, "one cell cannot be three columns"
    # a title row that holds two of the words is not the header: the row that names the most columns is
    titled = [["KPI Dashboard", "", "Actuals as of Nov"], [], ["Function", "Metric", "Tracker #", "Actual"], ["Ops", "Runway", "", "7"]]
    assert find_header_row(titled) == 2, find_header_row(titled)
    r = locate(titled, metric_substring="Runway")
    assert r["a1_row"] == 4 and r["actual_a1"] == "D4", r
    # and of two rows that name as many, the one whose cells are the names themselves
    level = [["KPI dashboard", "actuals to date"], ["Metric", "Actual"], ["Runway", "7"]]
    assert find_header_row(level) == 1, find_header_row(level)
    assert find_header_row([["Metric", "Actual"], ["Metric", "Actual"], ["Runway", "7"]]) == 0, "two level rows: the first"
    print("kpi_locate selftest OK")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("values", nargs="?", help="values.json — 2-D array from read_sheet_values (whole tab)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--tracker", help='tracker id, e.g. "1.03"')
    g.add_argument("--metric-substring", help='case-insensitive substring of the Metric cell, e.g. "Runway"')
    ap.add_argument("--target-column", action="append", metavar="HEADER",
                    help="a target column's header, once per column, from the config's period.quarters[].target_column "
                         "(default: every header that ends in `target`)")
    ap.add_argument("--selftest", action="store_true", help="run embedded sample and exit 0/1")
    args = ap.parse_args(argv)
    if args.selftest:
        try:
            return selftest()
        except AssertionError as e:
            print(f"SELFTEST FAILED: {e!r}", file=sys.stderr)
            return 1
    if not args.values:
        ap.error("values.json is required (or use --selftest)")
    if not (args.tracker or args.metric_substring):
        ap.error("one of --tracker / --metric-substring is required")
    with open(args.values, encoding="utf-8") as fh:
        values = json.load(fh)
    if isinstance(values, dict):  # tolerate the raw API envelope {"values": [...]}
        values = values.get("values", [])
    r = locate(values, tracker=args.tracker, metric_substring=args.metric_substring, targets=args.target_column)
    json.dump(r, sys.stdout, ensure_ascii=False, indent=2)
    print()
    return 1 if "error" in r else 0


if __name__ == "__main__":
    sys.exit(main())
