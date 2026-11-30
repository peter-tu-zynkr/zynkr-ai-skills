#!/usr/bin/env python3
"""The Weekly Ledger (SKB-044): the machine-owned memory of the weekly project cycle.

This script computes; it never talks to Google. Every step prints the exact MCP calls the model
must make, each with a path to save the tool's result to, word for word. The next step reads
those files back. The model never works out a range, a row number or a cell value itself.

    ledger.py week [--now ISO]                   the ISO week key in Taipei time
    ledger.py schema                             every Ledger tab's header row
    ledger.py snapshot start --week W [--config PATH] [--now ISO]
    ledger.py snapshot pages   --dir D           -> already done, or the tracker reads
    ledger.py snapshot plan    --dir D           -> the block write + read-back + recheck calls
    ledger.py snapshot check   --dir D           -> the Weeks commit call, only if all checks pass
    ledger.py snapshot confirm --dir D           -> the receipt's delivered= value
    ledger.py block start --tab T --week W --rows R.json [--config PATH]
    ledger.py block plan|check|confirm --dir D   -> one beat's rows into its weekly block of tab T
                                                    (Reports, Decisions, Proposals, Updates),
                                                    committed by that beat's cells in the Weeks row
    ledger.py rows reports --reports reports.json --routing routing.json --week W
                                                 -> rollup's parsed posts as Reports rows
    ledger.py rows decisions --input decisions.json --week W --meeting YYYY-MM-DD --source URL
                                                 -> the meeting's resolutions as Decisions rows
    ledger.py diff --a A.json --b B.json [--updates U.json]
                                                 -> every changed cell between two snapshots,
                                                    each marked logged (an Updates row) or manual
    ledger.py --selftest | --mutate

Layout v1. Week k counts from the config's epoch week. Its Weeks row is 2+k and its Snapshot block
is rows 2+100k .. 101+100k. Nothing ever appends at "the end of a tab": the read tool shows at
most 50 rows, so finding the end would mean trusting a long read, and a wrong guess there is
the one mistake that overwrites history. The Weeks row is written LAST, after the block has been
read back and the tracker re-read; a week counts as snapshotted only when that row says ok.

Exit codes: 0 ok · 2 config or arguments · 3 input refused (missing, truncated, wrong file or
range, row-count mismatch) · 4 structure changed · 5 out of space · 6 check failed (do not
commit) · 7 confirm failed.
"""
import argparse
import ast
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

LAYOUT = "layout v1"
API = 4               # what ops-weekly-tracker and ops-weekly-doc check before importing this file (SKB-091;
                      # 3 = SKB-118: check_saved, and load_result refuses a result changed after the runner saved it;
                      # 4 = SKB-128: Harvest rows are nine cells wide, `item` in column I)
SLOT = 100            # rows per week in Snapshot; changing it moves every later week's block
PAGE = 50             # read_sheet_values shows at most 50 rows
TPE = timezone(timedelta(hours=8))   # Asia/Taipei has no DST; a fixed offset needs no tz database
WARN_WEEKS = 8

TRACKER_HEADER = ["#", "主類別", "子類別", "項目（正規化）", "重要", "緊急", "Priority",
                  "負責人", "協助者", "開始", "結束", "狀態", "備註"]
SNAPSHOT_HEADER = ["week", "snapshot_at", "cycle"] + TRACKER_HEADER                 # A–P
WEEKS_HEADER = ["week", "status", "snapshot_at", "cycle", "tracker_id", "items",
                "first_row", "last_row", "digest", "note"]                           # A–J
UPDATES_HEADER = ["週", "時間", "cycle", "#", "項目", "欄位", "舊值", "新值", "原因", "證據",
                  "來源", "提議", "核准", "proposal"]                                # A–N
REPORTS_HEADER = ["week", "posted_at", "owner", "部門", "上週", "本週", "數字", "卡關", "format"]  # A–I
# What `decisions` extracts from the meeting section: a resolution is decision · owner · date; one
# missing an owner or a date stays 待決 (open), never promoted.
DECISIONS_HEADER = ["week", "會議日期", "類型", "內容", "負責人", "期限", "關聯 #", "來源", "狀態"]   # A–I (I since SKB-091)
# Phase 2 widens Weeks: each beat that writes a weekly block owns a status cell and a time cell
# in the week's row. Empty = never recorded; "ok" over an empty block = recorded, and none.
WEEKS_BEAT_HEADER = ["reports", "reports_at", "decisions", "decisions_at"]           # K–N
# Phase 3: what `propose` suggests, and what the owner's reply and `apply` made of each row.
# 決定 is the reply (核准 / 退回 / 未回覆); 結果 is the row's fate (would-apply in shadow mode,
# applied, skipped:<why>, 退回, 未回覆).
PROPOSALS_HEADER = ["week", "proposed_at", "n", "#", "項目", "欄位", "現值", "建議值", "原因", "證據",
                    "來源", "信心", "決定", "決定_at", "結果"]                                 # A–O
WEEKS_P3_HEADER = ["proposals", "proposals_at", "applied", "applied_at"]              # O–R
# SKB-091: `collect` reads each person's harvest file into Harvest, which replaces Reports
# (the Chat #週報 posts) from 2026-W45. One row per line of a harvest: its workstream, its kind
# (shipped · moving · waiting, or quiet for a 本週無資料 week) and the line as written.
HARVEST_HEADER = ["week", "harvested_at", "slug", "name", "workstream", "kind", "text", "file", "item"]  # A–I
# SKB-128: `collect` keeps a person's lines by kind, and one `totals` row per person says how many
# lines of each kind their harvest held, so a reader can name what it does not list. `item` (column I)
# is the number of the tracker item a line moves (`6.10`), or empty when the tracker holds none: the
# Doc's block is written by item from it, and `propose` cites a line only for its own item. Rows
# written before it are eight cells wide and read as having no item.
HARVEST_KINDS = ("shipped", "moving", "waiting")
HARVEST_TOTALS = "totals"
WEEKS_HARVEST_HEADER = ["harvest", "harvest_at"]                                       # S–T
# SKB-110: `collect` also records which version of each workbench skill Atlas approved, one
# row per skill (Atlas's list_installs), so Monday's recap can name the skills that moved that week.
SKILLS_HEADER = ["week", "taken_at", "slug", "version", "commit", "folder", "repo"]       # A–G
WEEKS_SKILLS_HEADER = ["skills", "skills_at"]                                          # U–V
WEEKS_FULL = (WEEKS_HEADER + WEEKS_BEAT_HEADER + WEEKS_P3_HEADER + WEEKS_HARVEST_HEADER
              + WEEKS_SKILLS_HEADER)                                                   # A–V
WEEKS_END = "V"           # the Weeks reads reach every beat's cells; a narrower Ledger pads with blanks
TABS = [("Weeks", WEEKS_FULL), ("Updates", UPDATES_HEADER),
        ("Snapshot", SNAPSHOT_HEADER), ("Reports", REPORTS_HEADER), ("Decisions", DECISIONS_HEADER),
        ("Proposals", PROPOSALS_HEADER), ("Harvest", HARVEST_HEADER), ("Skills", SKILLS_HEADER)]
COLS = {"Weeks": WEEKS_END, "Updates": "N", "Snapshot": "P", "Reports": "I", "Decisions": "I", "Proposals": "O",
        "Harvest": "I", "Skills": "G"}
# tab -> (rows per week, header, its Weeks status column, its Weeks time column)
BLOCKS = {"Reports": (20, REPORTS_HEADER, "K", "L"),
          "Decisions": (40, DECISIONS_HEADER, "M", "N"),
          "Proposals": (40, PROPOSALS_HEADER, "O", "P"),
          "Updates": (40, UPDATES_HEADER, "Q", "R"),
          "Harvest": (80, HARVEST_HEADER, "S", "T"),
          "Skills": (200, SKILLS_HEADER, "U", "V")}

CATEGORY_RE = re.compile(r"^\d+\.0$")
WEEK_RE = re.compile(r"^(\d{4})-W(\d{2})$")


class Refuse(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


# ── weeks and time ───────────────────────────────────────────────────────────
def parse_now(s=None):
    if not s:
        return datetime.now(TPE)
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=TPE)
    return d.astimezone(TPE)


def week_of(now):
    y, w, _ = now.astimezone(TPE).isocalendar()
    return "%d-W%02d" % (y, w)


def monday(week):
    m = WEEK_RE.match(week or "")
    if not m:
        raise Refuse(2, "not an ISO week key: %r (expected like 2026-W40)" % week)
    try:
        return date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    except ValueError:
        raise Refuse(2, "no such ISO week: %s" % week)


def week_index(week, epoch):
    k = (monday(week) - monday(epoch)).days // 7
    if k < 0:
        raise Refuse(2, "week %s is before the Ledger's epoch week %s" % (week, epoch))
    return k


def weeks_row(k):
    return 2 + k


def slot(k):
    return 2 + SLOT * k, 1 + SLOT * (k + 1)


def stamp(now):
    return now.astimezone(TPE).replace(microsecond=0).isoformat()


# ── reading what the model saved ─────────────────────────────────────────────
def load_result(path):
    if not os.path.exists(path):
        raise Refuse(3, "missing saved result: %s" % path)
    check_saved(path)
    text = open(path, encoding="utf-8").read().strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("result"), str):
            text = obj["result"].strip()
    return text


HEAD_RE = re.compile(r"^Successfully read (\d+) rows from range '(.*)' in spreadsheet (\S+) for \S+:$")
ROW_RE = re.compile(r"^Row\s+(\d+): (\[.*\])$")


def parse_values(text, sid, rng):
    """Rows of a read_sheet_values result, refusing anything partial or for another range."""
    first = text.split("\n", 1)[0]
    if first.startswith("No data found in range "):
        if "'%s'" % rng not in first:
            raise Refuse(3, "empty-range result is for another range: %s" % first)
        return []
    m = HEAD_RE.match(first)
    if not m:
        raise Refuse(3, "not a read_sheet_values result: %r" % first[:120])
    n, got_rng, got_sid = int(m.group(1)), m.group(2), m.group(3)
    if got_sid != sid:
        raise Refuse(3, "read came from spreadsheet %s, expected %s" % (got_sid, sid))
    if got_rng != rng:
        raise Refuse(3, "read covers %r, expected %r" % (got_rng, rng))
    rows = []
    for line in text.split("\n")[1:]:
        if line.startswith("... and ") and line.endswith(" more rows"):
            raise Refuse(3, "read was truncated at 50 rows (%s); read a smaller range" % line)
        mm = ROW_RE.match(line)
        if not mm:
            if rows and line.strip():
                if line.startswith("Row"):
                    raise Refuse(3, "row line did not parse (was it re-wrapped?): %r" % line[:80])
            if rows:
                break                       # hyperlink / notes / error sections follow the rows
            continue
        if int(mm.group(1)) != len(rows) + 1:
            raise Refuse(3, "row numbers jump at Row %s" % mm.group(1))
        try:
            cells = ast.literal_eval(mm.group(2))
        except (ValueError, SyntaxError):
            raise Refuse(3, "Row %s is not a clean list (was it retyped?)" % mm.group(1))
        if not isinstance(cells, list) or not all(isinstance(c, str) for c in cells):
            raise Refuse(3, "Row %s holds non-text cells" % mm.group(1))
        rows.append(cells)
    if len(rows) != n:
        raise Refuse(3, "result says %d rows but %d were saved" % (n, len(rows)))
    return rows


INFO_HEAD_RE = re.compile(r'^Spreadsheet: "(.*)" \(ID: (\S+)\)')
INFO_TAB_RE = re.compile(r'^\s*- "(.*)" \(ID: (\d+)\) \| Size: (\d+)x(\d+)')


def parse_info(text, sid):
    m = INFO_HEAD_RE.match(text.split("\n", 1)[0])
    if not m:
        raise Refuse(3, "not a get_spreadsheet_info result")
    if m.group(2) != sid:
        raise Refuse(3, "info came from spreadsheet %s, expected %s" % (m.group(2), sid))
    tabs = {}
    for line in text.split("\n")[1:]:
        t = INFO_TAB_RE.match(line)
        if t:
            tabs[t.group(1)] = (int(t.group(3)), int(t.group(4)))
    if not tabs:
        raise Refuse(3, "info lists no tabs")
    return tabs


def quote_tab(tab):
    return "'" + tab.replace("'", "''") + "'"


def pad(row, n):
    return (list(row) + [""] * n)[:n]


# ── the tracker ──────────────────────────────────────────────────────────────
def tracker_pages(tab, grid_rows):
    pages, a = [], 1
    while a <= grid_rows:
        b = min(a + PAGE - 1, grid_rows)
        pages.append((a, b, "%s!A%d:M%d" % (quote_tab(tab), a, b)))
        a = b + 1
    return pages


def assemble(pages, results):
    """Sheet rows keyed by row number; rows a read did not return are empty."""
    by_row = {}
    for (a, b, _), rows in zip(pages, results):
        if len(rows) > b - a + 1:
            raise Refuse(3, "a page returned more rows than it covers")
        for i, cells in enumerate(rows):
            by_row[a + i] = pad(cells, 13)
    return by_row


def tracker_items(by_row):
    header = by_row.get(1)
    if header is None or [c.strip() for c in header] != TRACKER_HEADER:
        raise Refuse(4, "tracker header changed: %r" % (header,))
    items, warnings, seen = [], [], {}
    for r in sorted(k for k in by_row if k >= 2):
        cells = by_row[r]
        if not any(c.strip() for c in cells):
            continue
        num, name = cells[0].strip(), cells[3].strip()
        if not num:
            warnings.append("row %d has data but no # — left out of the snapshot" % r)
            continue
        if CATEGORY_RE.match(num) and not name:
            continue                                     # a category row, not an item
        if CATEGORY_RE.match(num):
            warnings.append("row %d: category-style # %s has an item name — kept as an item" % (r, num))
        if num in seen:
            warnings.append("# %s appears on rows %d and %d — both kept" % (num, seen[num], r))
        seen.setdefault(num, r)
        items.append(cells)
    if not items:
        raise Refuse(3, "the tracker read holds no items")
    if len(items) > SLOT:
        raise Refuse(5, "%d items do not fit a %d-row week block" % (len(items), SLOT))
    return items, warnings


def digest(items):
    blob = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


# ── config and run folders ───────────────────────────────────────────────────
def load_config(path=None):
    path = os.path.expanduser(path or os.environ.get("ZYNKR_OPS_WEEKLY_CONFIG")
                              or "~/.config/zynkr/ops-weekly.json")
    try:
        cfg = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refuse(2, "config unreadable: %s (%s)" % (path, e))
    if not isinstance(cfg, dict):
        raise Refuse(2, "config unreadable: %s (it is not a JSON object)" % path)
    src = cfg.get("sources", {})
    mt, led = src.get("main_tracker", {}), src.get("ledger", {})
    need = {"google_account": cfg.get("google_account"), "sources.main_tracker.id": mt.get("id"),
            "sources.main_tracker.tab": mt.get("tab"), "sources.main_tracker.cycle": mt.get("cycle"),
            "sources.ledger.id": led.get("id"), "sources.ledger.epoch_week": led.get("epoch_week")}
    missing = [k for k, v in need.items() if not v or str(v).startswith("<")]
    if missing:
        raise Refuse(2, "config %s is missing %s" % (path, ", ".join(missing)))
    if mt["id"] == led["id"]:
        raise Refuse(2, "the Ledger id equals the Main Tracker id; refusing")
    monday(led["epoch_week"])
    # Who runs and who owns are one address unless the config says otherwise (SKB-170). `google_account`
    # is the account every Google call is made as; `owner_account`, when set, is the person the loop
    # answers to: who is told when a beat did not run, who the `owner` audience is, and whose reply to
    # the 【週結】 decides. A value that is not one plain address refuses: a wrong owner would be mailed
    # the notices, and the real owner's reply would count for nothing.
    # Both are held to one rule (plain_address). `google_account` names the credentials every call is
    # made with, and is compared with the From of each message in the 【週結】 thread: a value that is
    # not exactly the address finds no credentials, and its own confirmations would never count.
    account = plain_address(cfg["google_account"])
    if not account:
        raise Refuse(2, "config %s: google_account is not one plain address%s" % (path, odd_note(cfg["google_account"])))
    raw = cfg.get("owner_account")
    owner = account if raw in (None, "") else plain_address(raw)
    if not owner:
        raise Refuse(2, "config %s: owner_account is not one plain address%s (leave it out when google_account "
                        "is the owner)" % (path, odd_note(raw)))
    return {"path": path, "account": account, "owner": owner, "tracker": mt["id"],
            "tab": mt["tab"], "cycle": mt["cycle"], "ledger": led["id"], "epoch": led["epoch_week"]}


# One plain address (SKB-170): letters, digits and _ + - ' before the @, with single dots between
# them, then a domain of letters, digits and hyphens with a dot in it, no label starting or ending
# with a hyphen. It is a list of what an address may hold, in ASCII, never a list of what it may not:
# a display name, two addresses, a double quote or a character nobody can see (a zero-width space
# comes along with a paste) would be mailed nowhere, or would never equal the From of the owner's
# reply, and the 【週結】 would wait all weekend for a reply that had come. The spaces around a value
# are dropped, and the address is kept in lower case: the Google connector looks an account's
# credentials up by a file named after the address, and a Linux runner's file names tell `Owner@`
# from `owner@` where a Mac's do not. One spelling here gives that file one name to carry. Every
# comparison with a message's From was lower-case already.
# project-manager's beats.py keeps the same rule for the notice's recipient, and the workbench's
# weekly-loop test holds the two files to one pattern and one answer.
ADDRESS_RE = re.compile(r"[A-Za-z0-9_+'-]+(?:\.[A-Za-z0-9_+'-]+)*"
                        r"@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+")
ADDRESS_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._+'-@")
ADDRESS_MAX = 254     # the longest address a mail server takes


def plain_address(v):
    """`v` in lower case, without the spaces around it, when it is one plain address; else None."""
    v = v.strip() if isinstance(v, str) else ""
    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v) else None


def odd_note(v):
    """For a refusal: the characters of `v` no address holds, each once, and never the address itself.
    A printable one is shown as it is, any other by its code point, the only way to see it."""
    if not isinstance(v, str):
        return ""
    odd = dict.fromkeys(c for c in v.strip() if c not in ADDRESS_CHARS)
    return ": it holds %s" % " ".join(repr(c) if " " <= c <= "~" else "U+%04X" % ord(c) for c in odd) if odd else ""


def owner_of(run):
    """The owner's own address: `owner_account` when the loop runs as another account, else the
    running account itself. A run folder written before SKB-170 holds no `owner`, and means the latter."""
    return run.get("owner") or run["account"]


def state_dir():
    return os.path.expanduser(os.environ.get("ZYNKR_OPS_WEEKLY_STATE")
                              or "~/.local/state/zynkr/ops-weekly")


def call(tool, args, save=None):
    c = {"tool": "mcp__google-workspace__" + tool, "args": args}
    if save:
        c["save"] = save
    return c


def read_call(run, sid, rng, name):
    return call("read_sheet_values",
                {"user_google_email": run["account"], "spreadsheet_id": sid, "range_name": rng},
                os.path.join(run["dir"], name + ".txt"))


def info_call(run, sid, name):
    return call("get_spreadsheet_info", {"user_google_email": run["account"], "spreadsheet_id": sid},
                os.path.join(run["dir"], name + ".txt"))


def load_run(d):
    p = os.path.join(d, "run.json")
    if not os.path.exists(p):
        raise Refuse(2, "not a snapshot run folder: %s" % d)
    return json.load(open(p, encoding="utf-8"))


def save_run(run):
    with open(os.path.join(run["dir"], "run.json"), "w", encoding="utf-8") as f:
        json.dump(run, f, ensure_ascii=False, indent=1)


# ── the runner saves what each printed call returns (SKB-118) ───────────────
# Under the runner the model no longer copies a tool's result into its save file by hand. On 7 Nov the
# hand copies drifted three ways: a narrow no-break space (U+202F, Gmail's "2:01 PM") came out as a
# space, an 18 KB thread was cut at 2 KB, and a sheet read's escaped line breaks came out as real ones,
# which the run then "repaired" with inline Python before the checks. Now `emit` registers each printed
# call that has a save path, in the folder the runner names, and marks it saved_by runner; capture.py,
# the runner's PostToolUse hook, writes the result of a call made exactly as printed (the same tool, the
# same args) to that path, byte for byte. Without the folder (any run outside the runner) nothing
# changes: the model saves each result, as before.
CAPTURE_ENV = "ZYNKR_OPS_WEEKLY_CAPTURE"
SAVED_BY = "runner"
# Each folder the runner saves results into holds this note, naming the capture folder. A step that reads
# such a folder without that capture folder in view (its env var dropped or pointed elsewhere) is refused:
# what the runner saved is never read unchecked (the security review of 7 Nov).
RUN_MARK = ".runner-saves"


def capture_dir():
    d = os.environ.get(CAPTURE_ENV, "").strip()
    return d if d and os.path.isdir(d) else None


def call_key(tool, args):
    """One name per call: the tool and its args, keys sorted. A call made with any arg changed is
    another call: the runner does not save it, and the step that reads its file says it is missing."""
    text = tool + "\n" + json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def printed_calls(obj):
    """Every {"tool", "args", "save"} dict anywhere in a step's output."""
    if isinstance(obj, dict):
        if isinstance(obj.get("tool"), str) and isinstance(obj.get("args"), dict) and isinstance(obj.get("save"), str):
            yield obj
        for value in obj.values():
            yield from printed_calls(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from printed_calls(value)


def write_atomic(path, data):
    """Write bytes to `path` through a temp file made fresh beside it (never one a link already sits at),
    then renamed over `path`: a link at `path` itself is replaced, not followed."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def mark_folder(folder, cap):
    """Note in `folder` that the runner saves printed calls' results there, through this capture folder."""
    write_atomic(os.path.join(folder, RUN_MARK), (os.path.realpath(cap) + "\n").encode("utf-8"))


def printed_saves(record, keys=("save", "printed")):
    """Every path a call's record in the capture folder names: where the runner saves its result now
    ("save"), and every path a step printed for it before ("printed")."""
    out = []
    for key in keys:
        v = record.get(key) if isinstance(record, dict) else None
        out += [p for p in (v if isinstance(v, list) else [v]) if isinstance(p, str)]
    return out


def can_save_at(path, runs):
    """Whether capture.py can save at `path`: inside the run folders, in a folder that exists."""
    d = os.path.realpath(os.path.dirname(os.path.abspath(path)))
    return d.startswith(runs + os.sep) and os.path.isdir(d)


def register_calls(obj, cap):
    """Name each printed call's save paths in the capture folder and mark the call saved_by runner. The
    same call printed twice in one step is saved to both paths. Until a step prints the call again,
    making the call again saves to the same paths again: that is the retry a refused result asks for.

    A later step that prints the same call again adds its own paths. A path the runner already saved a
    result to drops out of where it saves the call: a re-read goes to thread-2.txt, and thread.txt keeps
    what the first read returned. A path the runner has saved nothing to yet keeps waiting, and the
    call's next result goes there too (SKB-139). Apply's re-read of the Proposals block (pp-2.txt) and the
    block write's read-back of the same rows (rb.txt) are one call. On 13 Nov the read-back's path took
    pp-2.txt's place, and apply stopped three times waiting for a file the runner would never save. A
    waiting path is kept only where the runner can write it (can_save_at), so it never stops this step's
    own file from being saved, and this step's paths are saved first. Whether a result shows the rows
    before or after a write is set by when the model makes the call, as it always was.

    Every path printed for a call stays on its record ("printed"), so a path no result was saved to is
    refused however many steps printed the call (check_saved), and the guard refuses a Write to each."""
    runs = os.path.realpath(os.path.join(state_dir(), "runs"))
    paths = {}
    for c in printed_calls(obj):
        paths.setdefault(call_key(c["tool"], c["args"]), (c, []))[1].append(os.path.abspath(c["save"]))
        c["saved_by"] = SAVED_BY
    for key, (c, saves) in paths.items():
        reg = os.path.join(cap, key + ".json")
        try:
            with open(reg, encoding="utf-8") as f:
                record = json.load(f)
        except (OSError, ValueError):
            record = {}
        before = printed_saves(record)
        waiting = [p for p in printed_saves(record, ("save",))
                   if not os.path.exists(saved_record(cap, p)) and can_save_at(p, runs)]
        write_atomic(reg, json.dumps({"tool": c["tool"], "args": c["args"],
                                      "save": list(dict.fromkeys(saves + waiting)),
                                      "printed": list(dict.fromkeys(before + saves))},
                                     ensure_ascii=False).encode("utf-8"))
    # Only a real folder inside the run folders, as capture.py saves only there: never through a link out
    # of them. A folder that does not exist yet is marked when capture.py saves into it.
    for folder in sorted({os.path.realpath(os.path.dirname(p)) for _c, saves in paths.values() for p in saves}):
        if folder.startswith(runs + os.sep) and os.path.isdir(folder):
            mark_folder(folder, cap)


def emit(obj):
    cap = capture_dir()
    if cap:
        register_calls(obj, cap)
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def path_key(path):
    """The capture folder's name for what the runner saved at a path, however the path is spelled
    (resolved, so a run folder reached through a link names the same file)."""
    return hashlib.sha256(os.path.realpath(path).encode("utf-8")).hexdigest()[:32]


def saved_record(cap, path):
    """Where capture.py notes the sha256 of what it saved at `path`."""
    return os.path.join(cap, "saved", path_key(path) + ".json")


def run_mark(path):
    """The capture folder named in the folder that holds `path`, or None when the runner saves nothing
    there ("" when the note does not read)."""
    for d in dict.fromkeys((os.path.dirname(os.path.abspath(path)), os.path.dirname(os.path.realpath(path)))):
        try:
            with open(os.path.join(d, RUN_MARK), encoding="utf-8") as f:
                return f.read().strip()
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return ""
    return None


def check_saved(path):
    """A printed call's result is read only as the runner saved it. In a folder the runner saves into, a
    step that cannot see the runner's capture folder (its env var dropped, or pointed elsewhere) reads
    nothing. With it, a file that changed after capture.py saved it, by whatever tool, or a file at a
    printed save path the runner never saved, is refused. A folder the runner never saved into (every
    run outside it), and a file no printed call names, are not checked."""
    cap = capture_dir()
    mark = run_mark(path)
    if mark is not None and not (cap and os.path.realpath(cap) == mark):
        raise Refuse(3, "%s is in a folder the runner saves results into, and this step cannot see the "
                        "runner's record of them (SKB-118): run the printed command exactly as printed, with "
                        "nothing added to it" % path)
    if not cap:
        return
    p = os.path.realpath(path)
    rec = saved_record(cap, p)
    if os.path.exists(rec):
        try:
            with open(rec, encoding="utf-8") as f:
                want = json.load(f)["sha256"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise Refuse(3, "the runner's record of %s does not read (%s)" % (path, e))
        with open(p, "rb") as f:
            got = hashlib.sha256(f.read()).hexdigest()
        if got != want:
            raise Refuse(3, "%s changed after the runner saved it (SKB-118): a saved result is never edited. "
                            "Make that call again exactly as printed, then run this step again" % path)
        return
    for name in os.listdir(cap):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(cap, name), encoding="utf-8") as f:
                saves = printed_saves(json.load(f))
        except (OSError, ValueError):
            continue
        if p in {os.path.realpath(s) for s in saves}:
            raise Refuse(3, "%s is a printed call's result, but the runner never saved it (SKB-118): make "
                            "that call exactly as printed, then run this step again" % path)


# ── snapshot steps ───────────────────────────────────────────────────────────
def snap_start(week, config=None, now=None, base=None):
    cfg = load_config(config)
    k = week_index(week, cfg["epoch"])
    now = parse_now(now)
    d = os.path.join(base or os.path.join(state_dir(), "runs"),
                     "%s-snapshot-%s" % (week, now.strftime("%Y%m%dT%H%M%S")))
    n = 1
    while os.path.exists(d + ("" if n == 1 else "-%d" % n)):
        n += 1
    d = d + ("" if n == 1 else "-%d" % n)
    os.makedirs(d)
    first, last = slot(k)
    run = dict(cfg, dir=d, week=week, k=k, weeks_row=weeks_row(k), first=first, last=last)
    save_run(run)
    r = weeks_row(k)
    calls = [info_call(run, cfg["tracker"], "ti"), info_call(run, cfg["ledger"], "li"),
             read_call(run, cfg["ledger"], "Weeks!A1:J1", "wh"),
             read_call(run, cfg["ledger"], "Weeks!A%d:J%d" % (r, r), "wr"),
             read_call(run, cfg["ledger"], "Snapshot!A1:P1", "sh")]
    return {"dir": d, "week": week, "calls": calls}


def committed(row, run):
    row = pad(row, 10)
    if row[0] != run["week"] or row[1] != "ok":
        return False
    try:
        items, first, last = int(row[5]), int(row[6]), int(row[7])
    except ValueError:
        return False
    return (row[3] == run["cycle"] and row[9] == LAYOUT and first == run["first"]
            and 1 <= items <= SLOT and last == first + items - 1)


def snap_pages(d):
    run = load_run(d)
    ti = parse_info(load_result(os.path.join(d, "ti.txt")), run["tracker"])
    li = parse_info(load_result(os.path.join(d, "li.txt")), run["ledger"])
    if run["tab"] not in ti:
        raise Refuse(4, "the tracker has no tab %r" % run["tab"])
    grid_rows, grid_cols = ti[run["tab"]]
    if grid_cols < 13:
        raise Refuse(4, "tracker tab is only %d columns wide" % grid_cols)
    for name in ("Weeks", "Updates", "Snapshot"):     # the snapshot's own tabs, not later phases'
        if name not in li:
            raise Refuse(4, "the Ledger has no %s tab" % name)
        if name in ti:
            raise Refuse(4, "the tracker also has a tab named %s; a misdirected write could land there" % name)
    warnings = []
    snap_rows = li["Snapshot"][0]
    if snap_rows < run["last"]:
        raise Refuse(5, "Snapshot has %d rows; week %s needs rows up to %d — grow the grid"
                     % (snap_rows, run["week"], run["last"]))
    if snap_rows < run["last"] + SLOT * WARN_WEEKS:
        warnings.append("Snapshot grid ends at row %d: fewer than %d weeks of room left" % (snap_rows, WARN_WEEKS))
    if li["Weeks"][0] < run["weeks_row"]:
        raise Refuse(5, "Weeks has %d rows; it needs row %d" % (li["Weeks"][0], run["weeks_row"]))
    wh = parse_values(load_result(os.path.join(d, "wh.txt")), run["ledger"], "Weeks!A1:J1")
    sh = parse_values(load_result(os.path.join(d, "sh.txt")), run["ledger"], "Snapshot!A1:P1")
    if not wh or pad(wh[0], 10) != WEEKS_HEADER:
        raise Refuse(4, "Weeks header changed")
    if not sh or pad(sh[0], 16) != SNAPSHOT_HEADER:
        raise Refuse(4, "Snapshot header changed")
    r = run["weeks_row"]
    wr = parse_values(load_result(os.path.join(d, "wr.txt")), run["ledger"], "Weeks!A%d:J%d" % (r, r))
    if wr and wr[0] and pad(wr[0], 10)[0] not in ("", run["week"]):
        raise Refuse(4, "Weeks row %d belongs to %s, not %s — was the epoch changed?" % (r, wr[0][0], run["week"]))
    if wr and committed(wr[0], run):
        return {"already": True, "week": run["week"],
                "delivered": "already-snapshotted;Weeks!A%d" % r, "warnings": warnings}
    pages = tracker_pages(run["tab"], grid_rows)
    run.update(grid=[grid_rows, grid_cols], pages=pages, warnings=warnings)
    save_run(run)
    calls = [read_call(run, run["tracker"], rng, "t%d" % (i + 1)) for i, (_, _, rng) in enumerate(pages)]
    return {"already": False, "week": run["week"], "calls": calls, "warnings": warnings}


def read_tracker(run, prefix):
    pages = [tuple(p) for p in run["pages"]]
    results = [parse_values(load_result(os.path.join(run["dir"], "%s%d.txt" % (prefix, i + 1))),
                            run["tracker"], rng) for i, (_, _, rng) in enumerate(pages)]
    return assemble(pages, results)


def snap_plan(d, now=None):
    run = load_run(d)
    if "pages" not in run:
        raise Refuse(2, "run `snapshot pages` first")
    items, warnings = tracker_items(read_tracker(run, "t"))
    at = stamp(parse_now(now))
    rows = [[run["week"], at, run["cycle"]] + [str(c) for c in cells] for cells in items]
    first, last, n = run["first"], run["last"], len(items)
    ops = [call("modify_sheet_values",
                {"user_google_email": run["account"], "spreadsheet_id": run["ledger"],
                 "range_name": "Snapshot!A%d:P%d" % (first, first + n - 1),
                 "value_input_option": "RAW", "values": rows})]
    if first + n <= last:
        ops.append(call("modify_sheet_values",
                        {"user_google_email": run["account"], "spreadsheet_id": run["ledger"],
                         "range_name": "Snapshot!A%d:P%d" % (first + n, last), "clear_values": True}))
    readback = [read_call(run, run["ledger"], "Snapshot!A%d:P%d" % (first, first + PAGE - 1), "r1"),
                read_call(run, run["ledger"], "Snapshot!A%d:P%d" % (first + PAGE, last), "r2")]
    recheck = [info_call(run, run["tracker"], "ti2")] + [
        read_call(run, run["tracker"], rng, "u%d" % (i + 1)) for i, (_, _, rng) in enumerate(run["pages"])]
    run.update(items=n, snapshot_at=at, digest=digest(items), rows=rows,
               warnings=run.get("warnings", []) + warnings)
    save_run(run)
    return {"week": run["week"], "items": n, "digest": run["digest"], "warnings": run["warnings"],
            "ops": ops, "readback": readback, "recheck": recheck}


def snap_check(d):
    run = load_run(d)
    if "rows" not in run:
        raise Refuse(2, "run `snapshot plan` first")
    first, last, n, rows = run["first"], run["last"], run["items"], run["rows"]
    r1 = parse_values(load_result(os.path.join(d, "r1.txt")), run["ledger"],
                      "Snapshot!A%d:P%d" % (first, first + PAGE - 1))
    r2 = parse_values(load_result(os.path.join(d, "r2.txt")), run["ledger"],
                      "Snapshot!A%d:P%d" % (first + PAGE, last))
    got = [pad(x, 16) for x in r1] + [[""] * 16] * (PAGE - len(r1)) + [pad(x, 16) for x in r2]
    for i, want in enumerate(rows):
        have = got[i] if i < len(got) else [""] * 16
        if have != pad(want, 16):
            col = next(j for j in range(16) if have[j] != pad(want, 16)[j])
            raise Refuse(6, "Snapshot row %d, column %s: planned %r, found %r"
                         % (first + i, SNAPSHOT_HEADER[col], pad(want, 16)[col], have[col]))
    for i in range(n, len(got)):
        if any(c.strip() for c in got[i]):
            raise Refuse(6, "Snapshot row %d should be empty after the last item" % (first + i))
    ti2 = parse_info(load_result(os.path.join(d, "ti2.txt")), run["tracker"])
    if list(ti2.get(run["tab"], (0, 0))) != list(run["grid"]):
        raise Refuse(6, "the tracker tab changed size during the run (%s → %s)"
                     % (run["grid"], ti2.get(run["tab"])))
    again, _ = tracker_items(read_tracker(run, "u"))
    if digest(again) != run["digest"]:
        raise Refuse(6, "the tracker changed during the run (or a read was copied wrong): re-run from start")
    r = run["weeks_row"]
    commit_row = [run["week"], "ok", run["snapshot_at"], run["cycle"], run["tracker"], str(n),
                  str(first), str(first + n - 1), run["digest"], LAYOUT]
    run.update(checked=True, commit_row=commit_row)
    save_run(run)
    return {"commit": call("modify_sheet_values",
                           {"user_google_email": run["account"], "spreadsheet_id": run["ledger"],
                            "range_name": "Weeks!A%d:J%d" % (r, r), "value_input_option": "RAW",
                            "values": [commit_row]}),
            "readback": read_call(run, run["ledger"], "Weeks!A%d:J%d" % (r, r), "wc")}


def snap_confirm(d):
    run = load_run(d)
    if not run.get("checked"):
        raise Refuse(7, "no passed check in this run folder")
    r = run["weeks_row"]
    wc = parse_values(load_result(os.path.join(d, "wc.txt")), run["ledger"], "Weeks!A%d:J%d" % (r, r))
    if not wc or pad(wc[0], 10) != run["commit_row"]:
        raise Refuse(7, "Weeks row %d does not read back as committed: %r" % (r, wc[0] if wc else None))
    return {"week": run["week"], "status": "ok",
            "delivered": "%d-items;Snapshot!A%d:P%d;Weeks!A%d" % (run["items"], run["first"],
                                                                  run["first"] + run["items"] - 1, r)}


# ── per-week blocks for the other beats (Reports, Decisions) ─────────────────
def col_letter(n):
    return chr(ord("A") + n - 1)


def block_slot(tab, k):
    size = BLOCKS[tab][0]
    return 2 + size * k, 1 + size * (k + 1)


def totals_text(counts):
    """A Harvest totals row's text: `shipped 27 · moving 7 · waiting 13`."""
    return " · ".join("%s %d" % (k, int(counts.get(k, 0))) for k in HARVEST_KINDS)


def parse_totals(text):
    """{kind: n} from a totals row's text; None when the text does not name every kind once."""
    got = re.findall(r"(?<![\w-])(shipped|moving|waiting) (\d+)(?![\w-])", str(text or ""))
    counts = dict(got)
    if len(got) != len(HARVEST_KINDS) or set(counts) != set(HARVEST_KINDS):
        return None
    return {k: int(counts[k]) for k in HARVEST_KINDS}


def blk_start(tab, week, rows_path, config=None, now=None, base=None):
    if tab not in BLOCKS:
        raise Refuse(2, "no weekly block for tab %r (have %s)" % (tab, ", ".join(sorted(BLOCKS))))
    cfg = load_config(config)
    k = week_index(week, cfg["epoch"])
    size, header, _, _ = BLOCKS[tab]
    rows = load_rows(rows_path)
    width = len(header)
    if len(rows) > size:
        raise Refuse(5, "%d rows do not fit the %d-row %s block" % (len(rows), size, tab))
    for i, r in enumerate(rows):
        if len(r) > width or not all(isinstance(c, str) for c in r):
            raise Refuse(3, "row %d is not %d text cells" % (i + 1, width))
        if pad(r, width)[0] != week:
            raise Refuse(3, "row %d belongs to %r, not %s" % (i + 1, r[0] if r else None, week))
    now = parse_now(now)
    d = os.path.join(base or os.path.join(state_dir(), "runs"),
                     "%s-%s-%s" % (week, tab.lower(), now.strftime("%Y%m%dT%H%M%S")))
    n = 1
    while os.path.exists(d + ("" if n == 1 else "-%d" % n)):
        n += 1
    d = d + ("" if n == 1 else "-%d" % n)
    os.makedirs(d)
    first, last = block_slot(tab, k)
    run = dict(cfg, dir=d, week=week, k=k, tab=tab, weeks_row=weeks_row(k), first=first, last=last,
               rows=[pad(r, width) for r in rows])
    save_run(run)
    r, wend = weeks_row(k), weeks_end(tab)
    calls = [info_call(run, cfg["ledger"], "li"),
             read_call(run, cfg["ledger"], "%s!A1:%s1" % (tab, COLS[tab]), "bh"),
             read_call(run, cfg["ledger"], "Weeks!A1:%s1" % wend, "wh"),
             read_call(run, cfg["ledger"], "Weeks!A%d:%s%d" % (r, wend, r), "wr")]
    return {"dir": d, "week": week, "tab": tab, "rows": len(rows), "calls": calls}


def weeks_end(tab):
    """How far a block's Weeks reads reach: V only for the Skills block (SKB-110), so a Ledger whose
    Weeks grid stops at T keeps every other block working."""
    return WEEKS_END if tab == "Skills" else "T"


def blk_plan(d):
    run = load_run(d)
    tab, size = run["tab"], BLOCKS[run["tab"]][0]
    header = BLOCKS[tab][1]
    li = parse_info(load_result(os.path.join(d, "li.txt")), run["ledger"])
    if tab not in li or "Weeks" not in li:
        raise Refuse(4, "the Ledger has no %s tab (or no Weeks tab); run the Phase 2 setup" % tab)
    if li[tab][0] < run["last"]:
        raise Refuse(5, "%s has %d rows; week %s needs rows up to %d — grow the grid" % (tab, li[tab][0], run["week"], run["last"]))
    # a tab narrower than its header (Harvest before the SKB-128 setup): say so before the header read,
    # which a grid that stops short answers with an error, not a row
    if li[tab][1] < len(header):
        raise Refuse(4, "%s is %d columns wide; its header needs %d (A–%s) — run its setup (references/ledger.md)"
                     % (tab, li[tab][1], len(header), COLS[tab]))
    bh = parse_values(load_result(os.path.join(d, "bh.txt")), run["ledger"], "%s!A1:%s1" % (tab, COLS[tab]))
    if not bh or pad(bh[0], len(header)) != header:
        raise Refuse(4, "%s header changed%s" % (tab, " (it ends with `item` in column I since SKB-128: run that setup, "
                                                      "references/ledger.md)" if tab == "Harvest" else ""))
    wend = weeks_end(tab)
    wh = parse_values(load_result(os.path.join(d, "wh.txt")), run["ledger"], "Weeks!A1:%s1" % wend)
    need = ord(BLOCKS[tab][3]) - 64                 # the Weeks header must reach this block's own cells
    if not wh or pad(wh[0], need) != WEEKS_FULL[:need]:
        raise Refuse(4, "Weeks header does not reach %s (needs A–%s); run the %s setup"
                     % (tab, BLOCKS[tab][3], "SKB-110" if need > 20 else "SKB-091" if need > 18
                        else "Phase 3" if need > 14 else "Phase 2"))
    r = run["weeks_row"]
    wr = parse_values(load_result(os.path.join(d, "wr.txt")), run["ledger"], "Weeks!A%d:%s%d" % (r, wend, r))
    if wr and pad(wr[0], 20)[0] not in ("", run["week"]):
        raise Refuse(4, "Weeks row %d belongs to %s, not %s — was the epoch changed?" % (r, wr[0][0], run["week"]))
    first, last, rows, end = run["first"], run["last"], run["rows"], col_letter(len(header))
    ops = []
    if rows:
        ops.append(call("modify_sheet_values",
                        {"user_google_email": run["account"], "spreadsheet_id": run["ledger"],
                         "range_name": "%s!A%d:%s%d" % (tab, first, end, first + len(rows) - 1),
                         "value_input_option": "RAW", "values": rows}))
    if first + len(rows) <= last:
        ops.append(call("modify_sheet_values",
                        {"user_google_email": run["account"], "spreadsheet_id": run["ledger"],
                         "range_name": "%s!A%d:%s%d" % (tab, first + len(rows), end, last), "clear_values": True}))
    # one read per PAGE rows: a longer read comes back truncated and is refused (Harvest's 80-row block)
    pages = [[a, min(a + PAGE - 1, last)] for a in range(first, last + 1, PAGE)]
    readback = [read_call(run, run["ledger"], "%s!A%d:%s%d" % (tab, a, end, b), "rb" if i == 0 else "rb%d" % (i + 1))
                for i, (a, b) in enumerate(pages)]
    warnings = []
    if li[tab][0] < last + size * WARN_WEEKS:          # every block, as Snapshot: say so before it is full
        warnings.append("%s grid ends at row %d: fewer than %d weeks of room left — grow it (references/ledger.md)"
                        % (tab, li[tab][0], WARN_WEEKS))
    run.update(planned=True, pages=pages)
    save_run(run)
    return {"week": run["week"], "tab": tab, "rows": len(rows), "ops": ops, "readback": readback, "warnings": warnings}


def blk_check(d, now=None):
    run = load_run(d)
    if not run.get("planned"):
        raise Refuse(2, "run `block plan` first")
    tab, header, scol, tcol = run["tab"], BLOCKS[run["tab"]][1], BLOCKS[run["tab"]][2], BLOCKS[run["tab"]][3]
    width, end = len(header), col_letter(len(header))
    got = []
    for i, (a, b) in enumerate(run.get("pages") or [[run["first"], run["last"]]]):
        part = parse_values(load_result(os.path.join(d, "rb.txt" if i == 0 else "rb%d.txt" % (i + 1))), run["ledger"],
                            "%s!A%d:%s%d" % (tab, a, end, b))
        # a read drops its trailing empty rows: pad each page to its length, so the next page's rows keep their place
        got += [pad(x, width) for x in part] + [[""] * width] * (b - a + 1 - len(part))
    for i, want in enumerate(run["rows"]):
        have = got[i] if i < len(got) else [""] * width
        if have != want:
            col = next(j for j in range(width) if have[j] != want[j])
            raise Refuse(6, "%s row %d, column %s: planned %r, found %r" % (tab, run["first"] + i, header[col], want[col], have[col]))
    for i in range(len(run["rows"]), len(got)):
        if any(c.strip() for c in got[i]):
            raise Refuse(6, "%s row %d should be empty" % (tab, run["first"] + i))
    r = run["weeks_row"]
    at = stamp(parse_now(now))
    cells = ["ok", at]
    run.update(checked=True, commit_cells=cells)
    save_run(run)
    return {"commit": call("modify_sheet_values",
                           {"user_google_email": run["account"], "spreadsheet_id": run["ledger"],
                            "range_name": "Weeks!%s%d:%s%d" % (scol, r, tcol, r),
                            "value_input_option": "RAW", "values": [cells]}),
            "readback": read_call(run, run["ledger"], "Weeks!%s%d:%s%d" % (scol, r, tcol, r), "wc")}


def blk_confirm(d):
    run = load_run(d)
    if not run.get("checked"):
        raise Refuse(7, "no passed check in this run folder")
    tab, scol, tcol = run["tab"], BLOCKS[run["tab"]][2], BLOCKS[run["tab"]][3]
    r = run["weeks_row"]
    wc = parse_values(load_result(os.path.join(d, "wc.txt")), run["ledger"], "Weeks!%s%d:%s%d" % (scol, r, tcol, r))
    if not wc or pad(wc[0], 2) != run["commit_cells"]:
        raise Refuse(7, "Weeks!%s%d does not read back as committed" % (scol, r))
    n = len(run["rows"])
    where = "%s!A%d:%s%d" % (tab, run["first"], col_letter(len(BLOCKS[tab][1])), run["first"] + n - 1) if n else "%s(none)" % tab
    return {"week": run["week"], "status": "ok", "delivered": "%d-rows;%s;Weeks!%s%d" % (n, where, scol, r)}


def report_rows(reports, routing, week):
    """rollup's parse_reports.py output + parse_routing.py output -> Reports rows, one per poster."""
    heading = routing.get("primary_heading", {}) if isinstance(routing, dict) else {}
    rows = []
    for rec in sorted(reports.get("records", []), key=lambda x: x.get("email", "")):
        nums = rec.get("numbers") or {}
        rows.append([week, str(rec.get("create_time") or ""), str(rec.get("email") or ""),
                     str(heading.get(rec.get("email"), "")),
                     "\n".join(str(x) for x in rec.get("last_week") or []),
                     "\n".join(str(x) for x in rec.get("this_week") or []),
                     "" if nums.get("empty") else str(nums.get("raw") or ""),
                     str(rec.get("blocker") or ""), str(rec.get("format") or "")])
    return rows


ITEM_REF = re.compile(r"(?<![\d.])(\d{1,2}\.\d{2})(?![\d.])")


def decision_rows(decisions, week, meeting, source):
    """The meeting's resolutions -> Decisions rows. Each input item: {"content", "owner", "due",
    optional "item"}. A resolution without an owner or a due date is 待決, as the beat's rule says."""
    if not isinstance(decisions, list):
        raise Refuse(3, "decisions must be a JSON list")
    rows = []
    for i, d in enumerate(decisions):
        if not isinstance(d, dict) or not str(d.get("content") or "").strip():
            raise Refuse(3, "decision %d has no content" % (i + 1))
        content = str(d["content"]).strip()
        owner, due = str(d.get("owner") or "").strip(), str(d.get("due") or "").strip()
        item = str(d.get("item") or "").strip()
        if not item:
            m = ITEM_REF.search(content)
            item = m.group(1) if m else ""
        rows.append([week, meeting, "決議" if owner and due else "待決", content, owner, due, item, source, ""])
    return rows


# ── diff: what changed between two snapshots ─────────────────────────────────
KINDS = {"狀態": "status", "開始": "schedule", "結束": "schedule", "負責人": "owner", "協助者": "owner",
         "重要": "priority", "緊急": "priority", "Priority": "priority", "主類別": "text",
         "子類別": "text", "項目（正規化）": "text", "備註": "text"}
PLACEHOLDER = "YYYY-MM-DD"
DATE_PARTS = re.compile(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})$")


def norm_date(v):
    m = DATE_PARTS.match(v.strip())
    return "%s-%02d-%02d" % (m.group(1), int(m.group(2)), int(m.group(3))) if m else None


def item_key(key):
    cycle, num = key
    parts = tuple(int(p) if p.isdigit() else p for p in num.split("."))
    return (cycle, parts)


def snapshot_items(rows):
    """One week's block → (week, snapshot_at, {(cycle, #): {column: value}})."""
    week = at = None
    items = {}
    for r in rows:
        r = pad(r, 16)
        if not any(c.strip() for c in r):
            continue
        if week is None:
            week, at = r[0], r[1]
        elif r[0] != week or r[1] != at:
            raise Refuse(3, "one snapshot holds rows from two runs (%s %s / %s %s)" % (week, at, r[0], r[1]))
        items[(r[2], r[3])] = dict(zip(TRACKER_HEADER, r[3:]))
    if week is None:
        raise Refuse(3, "an empty snapshot")
    return week, at, items


def diff_snapshots(rows_a, rows_b, updates=()):
    """Every changed cell from snapshot A to snapshot B. A change is `logged` only when an Updates
    row with the same cycle, #, column and NEW value was written inside (A.snapshot_at,
    B.snapshot_at]; anything else was edited by hand. Matching on the time window, never on a week
    label, is what keeps a late-Sunday apply and a Monday edit apart."""
    wa, ta, a = snapshot_items(rows_a)
    wb, tb, b = snapshot_items(rows_b)
    ca, cb = sorted({k[0] for k in a}), sorted({k[0] for k in b})
    if ca != cb:
        raise Refuse(4, "the snapshots belong to different cycles (%s vs %s); compare within one" % (ca, cb))
    t_from, t_to = parse_now(ta), parse_now(tb)
    if not t_from < t_to:
        raise Refuse(2, "snapshot A (%s) is not older than snapshot B (%s)" % (ta, tb))
    log = []
    for u in updates:
        u = pad(u, 14)
        try:
            t = parse_now(u[1]) if u[1].strip() else None
        except ValueError:
            t = None
        if t is not None and t_from < t <= t_to:
            log.append(u)
    used = set()

    def logged(cycle, num, column, new):
        for i, u in enumerate(log):
            if i not in used and u[2] == cycle and u[3] == num and u[5] == column and u[7] == new:
                used.add(i)
                return True
        return False

    changed = []
    for key in sorted(set(a) & set(b), key=item_key):
        for col in TRACKER_HEADER[1:]:
            old, new = a[key][col], b[key][col]
            if old == new:
                continue
            kind = KINDS[col]
            if col in ("開始", "結束"):
                if old.strip() == PLACEHOLDER and norm_date(new):
                    kind = "dated"
                elif norm_date(old) and new.strip() == PLACEHOLDER:
                    kind = "undated"
            cosmetic = old.strip() == new.strip() or (norm_date(old) is not None and norm_date(old) == norm_date(new))
            changed.append({"cycle": key[0], "#": key[1], "項目": b[key]["項目（正規化）"], "column": col,
                            "old": old, "new": new, "kind": kind, "cosmetic": cosmetic,
                            "logged": logged(key[0], key[1], col, new)})
    added = [{"cycle": k[0], "#": k[1], "項目": b[k]["項目（正規化）"], "狀態": b[k]["狀態"],
              "logged": logged(k[0], k[1], "新增", b[k]["項目（正規化）"])}
             for k in sorted(set(b) - set(a), key=item_key)]
    removed = [{"cycle": k[0], "#": k[1], "項目": a[k]["項目（正規化）"],
                "logged": logged(k[0], k[1], "刪除", "")}
               for k in sorted(set(a) - set(b), key=item_key)]
    manual = [c for c in changed if not c["logged"] and not c["cosmetic"]]
    return {"from": wa, "to": wb, "from_at": ta, "to_at": tb, "changed": changed, "added": added,
            "removed": removed, "manual_edits": len(manual),
            "orphan_log": [log[i] for i in range(len(log)) if i not in used]}


def load_rows(path):
    try:
        rows = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Refuse(3, "cannot read rows from %s (%s)" % (path, e))
    if not isinstance(rows, list) or not all(isinstance(r, list) for r in rows):
        raise Refuse(3, "%s must hold a JSON list of rows" % path)
    return rows


# ── CLI ──────────────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--mutate", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    w = sub.add_parser("week")
    w.add_argument("--now")
    sub.add_parser("schema")
    s = sub.add_parser("snapshot")
    s.add_argument("step", choices=["start", "pages", "plan", "check", "confirm"])
    s.add_argument("--week")
    s.add_argument("--config")
    s.add_argument("--dir")
    s.add_argument("--now")
    bk = sub.add_parser("block")
    bk.add_argument("step", choices=["start", "plan", "check", "confirm"])
    bk.add_argument("--tab")
    bk.add_argument("--week")
    bk.add_argument("--rows")
    bk.add_argument("--config")
    bk.add_argument("--dir")
    bk.add_argument("--now")
    rw = sub.add_parser("rows")
    rw.add_argument("kind", choices=["reports", "decisions"])
    rw.add_argument("--reports")
    rw.add_argument("--routing")
    rw.add_argument("--input")
    rw.add_argument("--meeting")
    rw.add_argument("--source", default="")
    rw.add_argument("--week", required=True)
    df = sub.add_parser("diff")
    df.add_argument("--a", required=True, help="older snapshot block: a JSON list of 16-column rows")
    df.add_argument("--b", required=True, help="newer snapshot block")
    df.add_argument("--updates", help="Updates rows (JSON list of 14-column rows)")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.mutate:
        return mutate()
    try:
        if a.cmd == "week":
            now = parse_now(a.now)
            emit({"week": week_of(now), "now": stamp(now)})
        elif a.cmd == "schema":
            emit({"layout": LAYOUT, "slot": SLOT,
                  "tabs": [{"tab": t, "range": "%s!A1:%s1" % (t, COLS[t]), "values": [h]} for t, h in TABS]})
        elif a.cmd == "snapshot":
            if a.step == "start":
                if not a.week:
                    raise Refuse(2, "snapshot start needs --week")
                emit(snap_start(a.week, a.config, a.now))
            else:
                if not a.dir:
                    raise Refuse(2, "snapshot %s needs --dir" % a.step)
                fn = {"pages": snap_pages, "plan": snap_plan, "check": snap_check, "confirm": snap_confirm}[a.step]
                emit(fn(a.dir, a.now) if a.step == "plan" else fn(a.dir))
        elif a.cmd == "block":
            if a.step == "start":
                if not (a.tab and a.week and a.rows):
                    raise Refuse(2, "block start needs --tab, --week and --rows")
                emit(blk_start(a.tab, a.week, a.rows, a.config, a.now))
            else:
                if not a.dir:
                    raise Refuse(2, "block %s needs --dir" % a.step)
                fn = {"plan": blk_plan, "check": blk_check, "confirm": blk_confirm}[a.step]
                emit(fn(a.dir, a.now) if a.step == "check" else fn(a.dir))
        elif a.cmd == "rows":
            monday(a.week)
            try:
                if a.kind == "reports":
                    if not (a.reports and a.routing):
                        raise Refuse(2, "rows reports needs --reports and --routing")
                    emit(report_rows(json.load(open(a.reports, encoding="utf-8")),
                                     json.load(open(a.routing, encoding="utf-8")), a.week))
                else:
                    if not (a.input and a.meeting):
                        raise Refuse(2, "rows decisions needs --input and --meeting")
                    emit(decision_rows(json.load(open(a.input, encoding="utf-8")), a.week, a.meeting, a.source))
            except (OSError, ValueError) as e:
                raise Refuse(3, "cannot read the input (%s)" % e)
        elif a.cmd == "diff":
            emit(diff_snapshots(load_rows(a.a), load_rows(a.b), load_rows(a.updates) if a.updates else ()))
        else:
            ap.print_help()
            return 2
    except Refuse as e:
        print("ledger.py: %s" % e, file=sys.stderr)
        return e.code
    return 0


# ── selftest ─────────────────────────────────────────────────────────────────
def selftest():
    import shutil
    import tempfile
    fails = []

    def check(name, got, want):
        if got != want:
            fails.append("%s: got %r, want %r" % (name, got, want))

    def refuses(name, code, fn, *args):
        try:
            fn(*args)
        except Refuse as e:
            if e.code != code:
                fails.append("%s: exit %d, want %d (%s)" % (name, e.code, code, e))
            return
        fails.append("%s: did not refuse (want exit %d)" % (name, code))

    def fmt(sid, rng, rows):
        if not rows:
            return "No data found in range '%s' for owner@example.com." % rng
        width = len(rows[0])
        lines = ["Successfully read %d rows from range '%s' in spreadsheet %s for owner@example.com:"
                 % (len(rows), rng, sid)]
        for i, r in enumerate(rows[:50], 1):
            lines.append("Row %2d: %s" % (i, list(r) + [""] * max(0, width - len(r))))
        if len(rows) > 50:
            lines.append("... and %d more rows" % (len(rows) - 50))
        return "\n".join(lines)

    def info(sid, title, tabs):
        out = ['Spreadsheet: "%s" (ID: %s) | Locale: en_US' % (title, sid), "Sheets (%d):" % len(tabs)]
        for i, (name, (r, c)) in enumerate(tabs.items()):
            out.append('  - "%s" (ID: %d) | Size: %dx%d | Conditional formats: 0' % (name, 100 + i, r, c))
        return "\n".join(out)

    # weeks
    check("week Sun 23:59 TPE", week_of(parse_now("2026-10-04T23:59:00+08:00")), "2026-W40")
    check("week Mon 00:00 TPE", week_of(parse_now("2026-10-05T00:00:00+08:00")), "2026-W41")
    check("week from UTC", week_of(parse_now("2026-10-04T16:30:00Z")), "2026-W41")
    check("k W40", week_index("2026-W40", "2026-W40"), 0)
    check("k W41", week_index("2026-W41", "2026-W40"), 1)
    check("k W53", week_index("2026-W53", "2026-W40"), 13)
    check("k 2027-W01", week_index("2027-W01", "2026-W40"), 14)
    check("slot W40", slot(0), (2, 101))
    check("slot W41", slot(1), (102, 201))
    check("weeks row W41", weeks_row(1), 3)
    refuses("week before epoch", 2, week_index, "2026-W39", "2026-W40")
    refuses("no such week", 2, monday, "2027-W53")
    refuses("bad key", 2, monday, "2026-40")

    # parsing
    rows = [["#", "x"], ["1.10", "a　b"], ["2", "it's \"q\"\nline"]]
    check("parse round trip", parse_values(fmt("S", "T!A1:B3", rows), "S", "T!A1:B3"), rows)
    check("parse pads short rows", parse_values(fmt("S", "T!A1:B2", [["a", "b"], ["c"]]), "S", "T!A1:B2"),
          [["a", "b"], ["c", ""]])
    check("parse json wrapper", parse_values(json.loads(json.dumps({"result": fmt("S", "R", rows)}))["result"],
                                             "S", "R"), rows)
    check("parse empty", parse_values(fmt("S", "R", []), "S", "R"), [])
    refuses("truncated", 3, parse_values, fmt("S", "R", [["x"]] * 51), "S", "R")
    refuses("wrong sheet", 3, parse_values, fmt("S", "R", rows), "OTHER", "R")
    refuses("wrong range", 3, parse_values, fmt("S", "R", rows), "S", "R2")
    refuses("dropped row", 3, parse_values, "\n".join(fmt("S", "R", rows).split("\n")[:-1]), "S", "R")
    refuses("retyped row", 3, parse_values, fmt("S", "R", rows).replace("['1.10'", "[1.10"), "S", "R")
    with_errors = fmt("S", "R", rows) + "\n\nDetailed errors:\n- C3: #REF!"
    check("trailing section ignored", parse_values(with_errors, "S", "R"), rows)

    # tracker pages and items
    check("pages 65", [p[2] for p in tracker_pages("H2 專案項目", 65)],
          ["'H2 專案項目'!A1:M50", "'H2 專案項目'!A51:M65"])
    item = ["1.10", "1.0 M", "1.1 S", "名", "重要", "緊急", "P1", "Ann", "Bo", "YYYY-MM-DD", "2026-12-30", "進行中", "備"]
    by_row = {1: TRACKER_HEADER, 2: pad(["1.0", "1.0 M"], 13), 3: item, 4: [""] * 13,
              5: pad(["", "", "", "orphan"], 13), 6: pad(["2.0", "", "", "named"], 13), 7: item}
    items, warns = tracker_items(by_row)
    check("items kept", [i[0] for i in items], ["1.10", "2.0", "1.10"])
    check("1.10 stays text", items[0][0], "1.10")
    check("placeholder date kept", items[0][9], "YYYY-MM-DD")
    check("warnings", len(warns), 3)
    bad = dict(by_row)
    bad[1] = ["#"] + TRACKER_HEADER[1:-1] + ["Notes"]
    refuses("header changed", 4, tracker_items, bad)
    refuses("no items", 3, tracker_items, {1: TRACKER_HEADER})
    crowded = {r: item for r in range(2, 103)}
    crowded[1] = TRACKER_HEADER
    refuses("too many items", 5, tracker_items, crowded)

    # an end-to-end snapshot against fake MCP results
    tmp = tempfile.mkdtemp(prefix="ledger-selftest-")
    try:
        cfgp = os.path.join(tmp, "cfg.json")
        json.dump({"google_account": "owner@example.com",
                   "sources": {"main_tracker": {"id": "TRK", "tab": "H2 專案項目", "cycle": "2026H2"},
                               "ledger": {"id": "LED", "epoch_week": "2026-W40"}}}, open(cfgp, "w"))
        def item_row(cat, i):
            return ["%d.%02d" % (cat, i), "%d.0 M" % cat, "%d.1 S" % cat, "item %d.%d" % (cat, i), "", "",
                    "P1", "Ann", "", "YYYY-MM-DD", "2026-12-30", "進行中", "note\n%d" % i]

        # Row 51 opens the second 50-row page with a SHORT category row: the real tool pads a
        # page only to the width of its own first row, so the rows after it arrive unpadded.
        base_tracker = ([TRACKER_HEADER, ["1.0", "1.0 M"]] + [item_row(1, i) for i in range(1, 49)]
                        + [["2.0", "2.0 S"]] + [item_row(2, i) for i in range(1, 8)])
        base_tracker += [[""] * 13] * (65 - len(base_tracker))
        ledger_tabs = {"Weeks": (100, 10), "Updates": (1000, 14), "Snapshot": (5000, 16)}

        def serve(d, calls, sheet):
            tracker = sheet["TRACKER"]
            for c in calls:
                a = c["args"]
                if c["tool"].endswith("get_spreadsheet_info"):
                    if a["spreadsheet_id"] == "TRK":
                        text = info("TRK", "Main", {"README": (1000, 26), "H2 專案項目": (65, 13)})
                    else:
                        text = info("LED", "Ledger", ledger_tabs)
                    open(c["save"], "w").write(text)
                    continue
                rng = a["range_name"]
                m = re.match(r"^(.*)!A(\d+):([A-Z])(\d+)$", rng)
                tab, r0, r1 = m.group(1), int(m.group(2)), int(m.group(4))
                src = tracker if tab == "'H2 專案項目'" else sheet[tab]
                got = [src[i - 1] if i - 1 < len(src) else [] for i in range(r0, r1 + 1)]
                while got and not any(x.strip() for x in got[-1]):
                    got.pop()
                open(c["save"], "w", encoding="utf-8").write(
                    fmt(a["spreadsheet_id"], rng, [list(x) for x in got]))

        def do_ops(ops, sheet, mangle=None):
            for c in ops:
                a = c["args"]
                m = re.match(r"^(\w+)!A(\d+):([A-Z])(\d+)$", a["range_name"])
                tab, r0, r1 = m.group(1), int(m.group(2)), int(m.group(4))
                grid = sheet[tab]
                while len(grid) < r1:
                    grid.append([""] * 16)
                for i, r in enumerate(range(r0, r1 + 1)):
                    if a.get("clear_values"):
                        grid[r - 1] = [""] * 16
                    else:
                        v = list(a["values"][i])
                        if a.get("value_input_option") != "RAW":
                            # what Sheets does to a USER_ENTERED "1.10": the number 1.1
                            v = [str(float(x)) if re.match(r"^\d+\.\d+$", x) else x for x in v]
                        if mangle:
                            v = mangle(v)
                        grid[r - 1] = v

        def fresh_sheet():
            return {"Weeks": [WEEKS_HEADER], "Updates": [UPDATES_HEADER], "Snapshot": [SNAPSHOT_HEADER],
                    "TRACKER": [list(r) for r in base_tracker]}

        def run_all(sheet, mangle=None, between=None, now="2026-10-02T18:07:12+08:00"):
            st = snap_start("2026-W40", cfgp, now, base=os.path.join(tmp, "runs"))
            d = st["dir"]
            serve(d, st["calls"], sheet)
            pg = snap_pages(d)
            if pg["already"]:
                return d, pg
            serve(d, pg["calls"], sheet)
            pl = snap_plan(d, now)
            do_ops(pl["ops"], sheet, mangle)
            if between:
                between(sheet)
            serve(d, pl["readback"] + pl["recheck"], sheet)
            ck = snap_check(d)
            do_ops([ck["commit"]], sheet)
            serve(d, [ck["readback"]], sheet)
            return d, snap_confirm(d)

        def expect_refusal(name, code, sheet, **kw):
            try:
                run_all(sheet, **kw)
                fails.append("%s: the run committed" % name)
            except Refuse as e:
                check(name, e.code, code)
            check(name + " (nothing committed)", len(sheet["Weeks"]), 1)

        sheet = fresh_sheet()
        try:
            d, res = run_all(sheet)
            check("e2e delivered", res.get("delivered"), "55-items;Snapshot!A2:P56;Weeks!A2")
            snap_nums = [r[3] for r in sheet["Snapshot"][1:56]]
            check("e2e 1.10 stays text", "1.10" in snap_nums and "1.1" not in snap_nums, True)
            check("e2e categories left out", [n for n in snap_nums if n.endswith(".0")], [])
            check("e2e short rows padded", all(len(r) == 16 for r in sheet["Snapshot"][1:56]), True)
            check("e2e newline kept", sheet["Snapshot"][1][15], "note\n1")
            check("e2e weeks row", sheet["Weeks"][1][:2], ["2026-W40", "ok"])
            _, again = run_all(sheet)
            check("second run writes nothing", again.get("delivered"), "already-snapshotted;Weeks!A2")
        except Refuse as e:
            fails.append("e2e run refused: %s" % e)

        # a write that changed an item number (here by hand) must never be committed
        expect_refusal("coerced # caught", 6, fresh_sheet(),
                       mangle=lambda v: v[:3] + ["1.1" if v[3] == "1.10" else v[3]] + v[4:])

        # someone edits the tracker between the first read and the recheck
        def human_edit(s):
            s["TRACKER"][2][11] = "完成"
        expect_refusal("tracker edited mid-run", 6, fresh_sheet(), between=human_edit)

        sheet3 = fresh_sheet()
        # every field but the status: the commit never finished, so the week must be redone
        sheet3["Weeks"].append(["2026-W40", "", "2026-10-02T18:00:00+08:00", "2026H2", "TRK", "55",
                                "2", "56", "0" * 16, LAYOUT])
        try:
            _, res3 = run_all(sheet3)
            check("unfinished Weeks row is redone", res3.get("delivered"), "55-items;Snapshot!A2:P56;Weeks!A2")
        except Refuse as e:
            fails.append("unfinished Weeks row: %s" % e)

        sheet4 = fresh_sheet()
        sheet4["Weeks"].append(["2026-W39", "ok", "", "2026H2", "", "55", "2", "56", "", LAYOUT])
        try:
            run_all(sheet4)
            fails.append("a Weeks row of another week was overwritten")
        except Refuse as e:
            check("epoch drift refused", e.code, 4)

        refuses("ledger id = tracker id", 2, load_config, _write_cfg(tmp, "TRK", "TRK"))
        # owner_account (SKB-170): missing or empty, the running account is the owner, as before
        for name, extra, want in (("no owner_account", {}, "owner@example.com"),
                                  ("an empty owner_account", {"owner_account": ""}, "owner@example.com"),
                                  ("a null owner_account", {"owner_account": None}, "owner@example.com"),
                                  ("an owner apart from the runner", {"owner_account": " boss@example.com "}, "boss@example.com"),
                                  ("an owner with an apostrophe and a plus", {"owner_account": "o'neil+ops@mail.example.co.uk"},
                                   "o'neil+ops@mail.example.co.uk")):
            got = load_config(_write_cfg(tmp, "TRK", "LED", **extra))
            check("config: %s" % name, (got["account"], got["owner"], owner_of(got)), ("owner@example.com", want, want))
        check("config: a run folder from before owner_account", owner_of({"account": "a@example.com"}), "a@example.com")
        # The running account is held to the same rule, and the spaces around it are dropped: what is
        # compared with a message's From is the address and nothing else.
        got = load_config(_write_cfg(tmp, "TRK", "LED", google_account="  Runner@Example.org "))
        check("config: google_account loses the spaces around it and its capitals", (got["account"], got["owner"]),
              ("runner@example.org", "runner@example.org"))
        got = load_config(_write_cfg(tmp, "TRK", "LED", google_account="Runner@Example.org", owner_account="Boss.Name@Example.COM"))
        check("config: owner_account is kept in lower case", (got["account"], got["owner"]),
              ("runner@example.org", "boss.name@example.com"))
        check("config: the longest address is one", plain_address("b" * 242 + "@example.com"), "b" * 242 + "@example.com")
        for name, text in (("a list", "[]"), ("a string", '"owner@example.com"'), ("a number", "7"), ("null", "null")):
            odd = os.path.join(tmp, "not-an-object.json")
            open(odd, "w").write(text)
            refuses("config: the file holds %s, not an object" % name, 2, load_config, odd)
        for key in ("owner_account", "google_account"):
            for name, bad in BAD_ADDRESSES:
                if key == "google_account" and bad in ("", None):
                    continue                              # missing, which the loader names in its own words
                refuses("config: %s is %s" % (key, name), 2, load_config, _write_cfg(tmp, "TRK", "LED", **{key: bad}))
        for name, bad, want in (("a pasted zero-width space", "boss@example.com\u200b", "U+200B"),
                                ("two addresses", "a@example.com, b@example.com", "',' ' '"),
                                ("a display name", "Boss <boss@example.com>", "' ' '<' '>'")):
            try:
                load_config(_write_cfg(tmp, "TRK", "LED", owner_account=bad))
                fails.append("config: %s was accepted" % name)
            except Refuse as e:
                said = str(e)
                check("config: the refusal of %s names what cannot be there" % name, "it holds %s " % want in said, True)
                check("config: the refusal of %s never repeats the address" % name, "example.com" in said.split("cfg-")[-1].split(":", 1)[-1], False)
        check("config: a bare word holds nothing odd, so nothing is listed", odd_note("boss"), "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # per-week blocks (Phase 2): Reports
    check("block slot W40", block_slot("Reports", 0), (2, 21))
    check("block slot W41", block_slot("Reports", 1), (22, 41))
    rr = report_rows({"records": [
        {"email": "b@example.com", "create_time": "2026-10-05T01:00:00Z", "format": "tagged",
         "last_week": ["做完 A", "做完 B"], "this_week": ["做 C"], "numbers": {"raw": "—", "empty": True},
         "blocker": None},
        {"email": "a@example.com", "create_time": "2026-10-05T02:00:00Z", "format": "legacy",
         "last_week": [], "this_week": ["做 D"], "numbers": {"raw": "營收 10"}, "blocker": "等報價"}]},
        {"primary_heading": {"a@example.com": "#Sales"}}, "2026-W41")
    check("report rows sorted by owner", [r[2] for r in rr], ["a@example.com", "b@example.com"])
    check("report row department", rr[0][3], "#Sales")
    check("report row items joined", rr[1][4], "做完 A\n做完 B")
    check("report row empty numbers blank", rr[1][6], "")
    check("report row blocker", rr[0][7], "等報價")
    tmpb = tempfile.mkdtemp(prefix="ledger-block-")
    try:
        cfgb = _write_cfg(tmpb, "TRK", "LED")
        rows_p = os.path.join(tmpb, "rows.json")
        json.dump(rr, open(rows_p, "w"), ensure_ascii=False)
        weeks_hdr = WEEKS_HEADER + WEEKS_BEAT_HEADER

        def fmt_b(sid, rng, rows):
            return fmt(sid, rng, rows)

        def run_block(sheet, rows_path, mangle=None, tab_name="Reports", after=None):
            st = blk_start(tab_name, "2026-W41", rows_path, cfgb, "2026-10-06T09:40:00+08:00",
                           base=os.path.join(tmpb, "runs"))
            d = st["dir"]
            for c in st["calls"]:
                a = c["args"]
                if c["tool"].endswith("get_spreadsheet_info"):
                    open(c["save"], "w").write(info("LED", "Ledger", sheet["__tabs__"]))
                    continue
                tab, r0, r1 = re.match(r"^(\w+)!A(\d+):[A-Z](\d+)$", a["range_name"]).groups()
                grid = sheet[tab]
                got = [grid[i - 1] if i - 1 < len(grid) else [] for i in range(int(r0), int(r1) + 1)]
                while got and not any(x.strip() for x in got[-1]):
                    got.pop()
                open(c["save"], "w", encoding="utf-8").write(fmt_b("LED", a["range_name"], got))
            pl = blk_plan(d)
            for c in pl["ops"]:
                a = c["args"]
                tab, r0, r1 = re.match(r"^(\w+)!A(\d+):[A-Z](\d+)$", a["range_name"]).groups()
                grid = sheet[tab]
                while len(grid) < int(r1):
                    grid.append([""] * 11)
                for i, r in enumerate(range(int(r0), int(r1) + 1)):
                    v = [""] * 11 if a.get("clear_values") else list(a["values"][i])
                    grid[r - 1] = mangle(v) if (mangle and not a.get("clear_values")) else v
            if after:
                after(sheet)                        # a change the writes did not make (a clear that failed)
            for rb in pl["readback"]:
                tab, r0, r1 = re.match(r"^(\w+)!A(\d+):[A-Z](\d+)$", rb["args"]["range_name"]).groups()
                grid = sheet[tab]
                got = [grid[i - 1] if i - 1 < len(grid) else [] for i in range(int(r0), int(r1) + 1)]
                while got and not any(x.strip() for x in got[-1]):
                    got.pop()
                open(rb["save"], "w", encoding="utf-8").write(fmt_b("LED", rb["args"]["range_name"], got))
            ck = blk_check(d, "2026-10-06T09:45:00+08:00")
            a = ck["commit"]["args"]
            m = re.match(r"^Weeks!([A-Z])(\d+):([A-Z])(\d+)$", a["range_name"])
            row = int(m.group(2))
            while len(sheet["Weeks"]) < row:
                sheet["Weeks"].append([""] * 22)
            w = pad(sheet["Weeks"][row - 1], 22)
            w[ord(m.group(1)) - 65:ord(m.group(3)) - 64] = a["values"][0]
            sheet["Weeks"][row - 1] = w
            open(ck["readback"]["save"], "w", encoding="utf-8").write(
                fmt_b("LED", ck["readback"]["args"]["range_name"], [w[ord(m.group(1)) - 65:ord(m.group(3)) - 64]]))
            return blk_confirm(d)

        def fresh_b(hdr=None):
            return {"__tabs__": {"Weeks": (100, 26), "Reports": (500, 9), "Decisions": (500, 9),
                                 "Proposals": (2100, 15), "Updates": (2100, 14), "Harvest": (4100, 9),
                                 "Skills": (10100, 7)},
                    "Weeks": [hdr or weeks_hdr], "Reports": [REPORTS_HEADER], "Decisions": [DECISIONS_HEADER],
                    "Proposals": [PROPOSALS_HEADER], "Updates": [UPDATES_HEADER], "Harvest": [HARVEST_HEADER],
                    "Skills": [SKILLS_HEADER]}

        sb = fresh_b()
        res = run_block(sb, rows_p)
        check("block delivered", res["delivered"], "2-rows;Reports!A22:I23;Weeks!K3")
        check("block Weeks cells", sb["Weeks"][2][10:12], ["ok", "2026-10-06T09:45:00+08:00"])
        check("block leaves the snapshot cells alone", sb["Weeks"][2][:10], [""] * 10)
        empty_p = os.path.join(tmpb, "empty.json")
        json.dump([], open(empty_p, "w"))
        res0 = run_block(fresh_b(), empty_p)
        check("block with no rows still commits", res0["delivered"], "0-rows;Reports(none);Weeks!K3")
        sb2 = fresh_b()
        try:
            run_block(sb2, rows_p, mangle=lambda v: v[:7] + [v[7].strip() + "!"] + v[8:])
            fails.append("a changed Reports cell was committed")
        except Refuse as e:
            check("block read-back mismatch caught", e.code, 6)
        check("block nothing committed after a failed check", len(sb2["Weeks"]), 1)
        sb3 = fresh_b()
        sb3["Weeks"][0] = WEEKS_HEADER     # the Phase 1 header: Phase 2 setup not run
        try:
            run_block(sb3, rows_p)
            fails.append("a block was written without the Phase 2 Weeks header")
        except Refuse as e:
            check("block refuses the old Weeks header", e.code, 4)
        # Phase 3 blocks: Proposals (O–P) and Updates (Q–R) need the A–R header; Reports does not
        prow = [["2026-W41", "2026-10-09T10:05:00+08:00", "1", "1.10", "item", "狀態", "未開始", "進行中",
                 "原因", "Decisions!A22", "決議", "高", "", "", ""]]
        prop_p = os.path.join(tmpb, "prop.json")
        json.dump(prow, open(prop_p, "w"), ensure_ascii=False)
        try:
            run_block(fresh_b(), prop_p, tab_name="Proposals")
            fails.append("a Proposals block was written without the Phase 3 Weeks header")
        except Refuse as e:
            check("Proposals refuses the Phase 2 Weeks header", e.code, 4)
        sp = fresh_b(WEEKS_FULL)
        rp = run_block(sp, prop_p, tab_name="Proposals")
        check("Proposals block delivered", rp["delivered"], "1-rows;Proposals!A42:O42;Weeks!O3")
        check("Proposals Weeks cells", sp["Weeks"][2][14:16], ["ok", "2026-10-06T09:45:00+08:00"])
        check("Proposals leaves the other beats' cells alone", sp["Weeks"][2][:14], [""] * 14)
        ru = run_block(fresh_b(WEEKS_FULL), empty_p, tab_name="Updates")
        check("empty Updates block commits Q", ru["delivered"], "0-rows;Updates(none);Weeks!Q3")
        check("Reports still works under the Phase 3 header", run_block(fresh_b(WEEKS_FULL), rows_p)["delivered"],
              "2-rows;Reports!A22:I23;Weeks!K3")
        check("Proposals block slot W41", block_slot("Proposals", 1), (42, 81))
        # SKB-091: Harvest (S–T) needs the A–T header; the A–R one is refused, not written past
        hrow = [["2026-W41", "2026-10-08T09:05:00+08:00", "ann", "Ann", "SEO", "shipped", "上線 3 篇 (abc1234)",
                 "harvest-ann.md", "1.10"]]
        harv_p = os.path.join(tmpb, "harv.json")
        json.dump(hrow, open(harv_p, "w"), ensure_ascii=False)
        refuses("Harvest refuses the A–R Weeks header", 4, run_block, fresh_b(WEEKS_FULL[:18]), harv_p, None, "Harvest")
        sh = fresh_b(WEEKS_FULL)
        rh = run_block(sh, harv_p, tab_name="Harvest")
        check("Harvest block delivered", rh["delivered"], "1-rows;Harvest!A82:I82;Weeks!S3")
        check("the Harvest row's item is written in column I", sh["Harvest"][81], hrow[0])
        # SKB-128: a Ledger still on the eight-column Harvest tab is refused before anything is written
        narrow = fresh_b(WEEKS_FULL)
        narrow["__tabs__"]["Harvest"] = (4100, 8)
        try:
            run_block(narrow, harv_p, tab_name="Harvest")
            fails.append("a Harvest block was written to a tab eight columns wide")
        except Refuse as e:
            check("a Harvest tab eight columns wide is refused, naming the setup",
                  (e.code, "9 (A–I)" in str(e), len(narrow["Harvest"])), (4, True, 1))
        old_hdr = fresh_b(WEEKS_FULL)
        old_hdr["Harvest"] = [HARVEST_HEADER[:8]]
        try:
            run_block(old_hdr, harv_p, tab_name="Harvest")
            fails.append("a Harvest block was written under the eight-cell header")
        except Refuse as e:
            check("the eight-cell Harvest header is refused, naming the setup",
                  (e.code, "SKB-128" in str(e), len(old_hdr["Harvest"])), (4, True, 1))
        eight = os.path.join(tmpb, "harv8.json")
        json.dump([hrow[0][:8]], open(eight, "w"), ensure_ascii=False)
        s8 = fresh_b(WEEKS_FULL)
        run_block(s8, eight, tab_name="Harvest")
        check("an eight-cell row is written with an empty item", s8["Harvest"][81], hrow[0][:8] + [""])
        check("Harvest Weeks cells", sh["Weeks"][2][18:20], ["ok", "2026-10-06T09:45:00+08:00"])
        check("Harvest leaves the other beats' cells alone", sh["Weeks"][2][:18], [""] * 18)
        check("Proposals still works under the A–T header", run_block(fresh_b(WEEKS_FULL), prop_p, tab_name="Proposals")["delivered"],
              "1-rows;Proposals!A42:O42;Weeks!O3")
        # Harvest's 80-row block is longer than one read: the read-back comes in pages of 50
        many = [["2026-W41", "2026-10-08T09:05:00+08:00", "p%02d" % i, "P%d" % i, "SEO", "shipped", "line %d" % i,
                 "harvest-p.md"] for i in range(60)]
        many_p = os.path.join(tmpb, "many.json")
        json.dump(many, open(many_p, "w"), ensure_ascii=False)
        check("a 60-row Harvest block reads back in two pages and commits",
              run_block(fresh_b(WEEKS_FULL), many_p, tab_name="Harvest")["delivered"], "60-rows;Harvest!A82:I141;Weeks!S3")
        refuses("a changed cell on the second page is caught", 6, run_block, fresh_b(WEEKS_FULL), many_p,
                lambda v: v[:6] + ["changed"] + v[7:] if v[2] == "p55" else v, "Harvest")

        def stray(sheet):
            while len(sheet["Harvest"]) < 151:
                sheet["Harvest"].append([""] * 9)
            sheet["Harvest"][150] = ["2026-W41", "", "x", "X", "", "", "left over", ""]

        try:
            run_block(fresh_b(WEEKS_FULL), harv_p, tab_name="Harvest", after=stray)
            fails.append("a row left on the second page was committed")
        except Refuse as e:
            check("a row left on the second page is named by its own row", (e.code, "Harvest row 151 " in str(e)), (6, True))
        # SKB-110: Skills (U–V) needs the A–V header; its 200-row block reads back in four pages
        skills = [["2026-W41", "2026-10-08T09:05:00+08:00", "s%03d" % i, "1.%d.0" % i, "%040x" % i,
                   "skills/6-engineer/s%03d" % i, "owner/workbench"] for i in range(130)]
        skills_p = os.path.join(tmpb, "skills.json")
        json.dump(skills, open(skills_p, "w"), ensure_ascii=False)
        refuses("Skills refuses the A–T Weeks header", 4, run_block, fresh_b(WEEKS_FULL[:20]), skills_p, None, "Skills")
        ss = fresh_b(WEEKS_FULL)
        check("a 130-row Skills block reads back in pages and commits U",
              run_block(ss, skills_p, tab_name="Skills")["delivered"], "130-rows;Skills!A202:G331;Weeks!U3")
        check("Skills Weeks cells", ss["Weeks"][2][20:22], ["ok", "2026-10-06T09:45:00+08:00"])
        check("Skills leaves the other beats' cells alone", ss["Weeks"][2][:20], [""] * 20)
        check("Skills block slot W41", block_slot("Skills", 1), (202, 401))
        refuses("a changed Skills cell on the third page is caught", 6, run_block, fresh_b(WEEKS_FULL), skills_p,
                lambda v: v[:3] + ["9.9.9"] + v[4:] if v[2] == "s120" else v, "Skills")
        rerun = fresh_b(WEEKS_FULL)
        run_block(rerun, skills_p, tab_name="Skills")
        json.dump(skills[:3], open(skills_p, "w"), ensure_ascii=False)
        check("a same-week re-run overwrites its own slot and clears the rest",
              run_block(rerun, skills_p, tab_name="Skills")["delivered"], "3-rows;Skills!A202:G204;Weeks!U3")
        check("the cleared rows stay inside the slot", [r for r in rerun["Skills"][204:] if any(c.strip() for c in r)], [])
        roomy = blk_start("Skills", "2026-W41", skills_p, cfgb, "2026-10-06T09:40:00+08:00", base=os.path.join(tmpb, "runs"))
        for c in roomy["calls"]:
            a = c["args"]
            if c["tool"].endswith("get_spreadsheet_info"):
                open(c["save"], "w").write(info("LED", "Ledger", dict(fresh_b(WEEKS_FULL)["__tabs__"], Skills=(1801, 7))))
                continue
            tab_, r0, r1 = re.match(r"^(\w+)!A(\d+):[A-Z](\d+)$", a["range_name"]).groups()
            g = fresh_b(WEEKS_FULL)[tab_]
            open(c["save"], "w", encoding="utf-8").write(fmt_b("LED", a["range_name"],
                                                              [g[i - 1] for i in range(int(r0), int(r1) + 1) if i - 1 < len(g) and any(x.strip() for x in g[i - 1])]))
        check("a block grid with fewer than eight weeks left warns", [w.split(":")[0] for w in blk_plan(roomy["dir"])["warnings"]],
              ["Skills grid ends at row 1801"])
        check("only the Skills block reads Weeks up to V; the rest stop at T (a narrower grid keeps working)",
              [[c["args"]["range_name"] for c in blk_start(t, "2026-W41", p_, cfgb, "2026-10-06T09:40:00+08:00",
                                                          base=os.path.join(tmpb, "runs"))["calls"][2:]]
               for t, p_ in (("Harvest", harv_p), ("Skills", skills_p))],
              [["Weeks!A1:T1", "Weeks!A3:T3"], ["Weeks!A1:V1", "Weeks!A3:V3"]])
        wrong_p = os.path.join(tmpb, "wrong.json")
        json.dump([["2026-W40"] + [""] * 8], open(wrong_p, "w"))
        refuses("block row from another week", 3, blk_start, "Reports", "2026-W41", wrong_p, cfgb,
                "2026-10-06T09:40:00+08:00", os.path.join(tmpb, "runs"))
    finally:
        shutil.rmtree(tmpb, ignore_errors=True)

    # decisions rows (Phase 2)
    dr = decision_rows([{"content": "1.03 SEO 改雙週一篇", "owner": "Ben", "due": "2026-10-15"},
                        {"content": "官網改版要不要外包", "owner": "", "due": ""},
                        {"content": "延到 4.10 一起做", "owner": "Ann", "due": "2026-10-20", "item": "4.10"}],
                       "2026-W41", "2026-10-08", "https://docs.example.com/x")
    check("decision with owner and date", dr[0][2], "決議")
    check("decision missing owner is open", dr[1][2], "待決")
    check("decision item from text", dr[0][6], "1.03")
    check("decision item given", dr[2][6], "4.10")
    check("decision no item", dr[1][6], "")
    check("decision row width", len(dr[0]), len(DECISIONS_HEADER))
    refuses("decision without content", 3, decision_rows, [{"owner": "x"}], "2026-W41", "2026-10-08", "")
    check("no decisions, no rows", decision_rows([], "2026-W41", "2026-10-08", ""), [])

    # diff (AC-1.3)
    def snap(week, at, items):
        return [[week, at, "2026H2"] + pad(i, 13) for i in items]

    def it(num, status, end="YYYY-MM-DD", note=""):
        return [num, "1.0 M", "1.1 S", "item " + num, "", "", "P1", "Ann", "", "YYYY-MM-DD", end, status, note]

    A_AT, B_AT = "2026-10-02T18:07:00+08:00", "2026-10-09T18:06:00+08:00"
    snap_a = snap("2026-W40", A_AT, [it("1.01", "未開始"), it("1.02", "進行中"), it("1.03", "未開始"),
                                    it("1.04", "未開始"), it("1.05", "未開始"), it("1.06", "進行中", note="abc"),
                                    it("1.10", "進行中")])
    snap_b = snap("2026-W41", B_AT, [it("1.01", "進行中"), it("1.02", "完成"), it("1.03", "未開始", end="2026-11-30"),
                                    it("1.05", "暫停"), it("1.06", "進行中", note="abc "), it("1.10", "進行中"),
                                    it("2.01", "未開始")])

    def upd(at, num, col, old, new):
        return ["2026-W41", at, "2026H2", num, "item " + num, col, old, new, "", "", "會議", "", "", ""]

    updates = [upd("2026-10-09T10:00:00+08:00", "1.01", "狀態", "未開始", "進行中"),   # logged
               upd("2026-10-01T10:00:00+08:00", "1.02", "狀態", "進行中", "完成"),     # before A: not this week
               upd("2026-10-08T09:00:00+08:00", "1.05", "狀態", "未開始", "進行中")]   # then hand-edited to 暫停
    d = diff_snapshots(snap_a, snap_b, updates)
    by = {(c["#"], c["column"]): c for c in d["changed"]}
    check("diff logged change", by[("1.01", "狀態")]["logged"], True)
    check("diff manual change", by[("1.02", "狀態")]["logged"], False)
    check("diff out-of-window log ignored", by[("1.02", "狀態")]["kind"], "status")
    check("diff placeholder → date is dated", by[("1.03", "結束")]["kind"], "dated")
    check("diff logged then hand-edited is manual", by[("1.05", "狀態")]["logged"], False)
    check("diff cosmetic whitespace", by[("1.06", "備註")]["cosmetic"], True)
    check("diff unchanged 1.10 absent", ("1.10", "狀態") in by, False)
    check("diff added", [x["#"] for x in d["added"]], ["2.01"])
    check("diff removed", [x["#"] for x in d["removed"]], ["1.04"])
    check("diff manual count", d["manual_edits"], 3)
    check("diff orphan log", [u[3] for u in d["orphan_log"]], ["1.05"])
    check("diff numeric order", [c["#"] for c in d["changed"]][:2], ["1.01", "1.02"])
    refuses("diff across cycles", 4, diff_snapshots, snap_a,
            [["2026-W41", B_AT, "2027H1"] + pad(it("1.01", "進行中"), 13)])
    refuses("diff newer first", 2, diff_snapshots, snap_b, snap_a)
    refuses("diff mixed runs", 3, snapshot_items, snap_a + [["2026-W40", "2026-10-03T09:00:00+08:00", "2026H2"] + pad(it("9.01", "x"), 13)])

    if fails:
        print("ledger.py selftest: %d FAILED" % len(fails))
        for f in fails:
            print("  - " + f)
        return 1
    print("ledger.py selftest: all checks passed")
    return 0


# What is no plain address, whichever of the two keys holds it. beats.py's selftest reads the same
# values: a value one file takes and the other refuses would mail the notice to one person and count
# the reply of another.
BAD_ADDRESSES = (
    ("a placeholder", "<owner@example.com>"), ("two addresses", "a@example.com, b@example.com"),
    ("two addresses and a semicolon", "a@example.com;b@example.com"), ("a display name", "Boss <boss@example.com>"),
    ("no domain", "boss@"), ("no name", "@example.com"), ("a bare word", "boss"), ("a domain with no dot", "boss@localhost"),
    ("a list", ["boss@example.com"]), ("a number", 7), ("spaces only", "   "),
    ("a pasted zero-width space", "boss@example.com\u200b"), ("a no-break space inside", "boss@exam\u00a0ple.com"),
    ("a full-width at sign", "boss\uff20example.com"), ("a letter outside ASCII", "b\u00f6ss@example.com"),
    ("a quote", 'boss@example.com"x'), ("a quoted name", '"boss"@example.com'),
    ("a second key in the same text", "boss@example.com'label='WB"), ("an equals sign", "x=label@example.com"),
    ("a command in dollars", "$(id)@example.com"), ("a command in backticks", "`id`@example.com"),
    ("a pipe", "boss@example.com|x"), ("a NUL", "boss@example.com\x00"), ("an escape code", "boss@example.com\x1b[31m"),
    ("a line break inside", "boss@exam\nple.com"), ("two dots in the domain", "boss@example..com"),
    ("a domain that starts with a dot", "boss@.example.com"), ("a domain that ends with a dot", "boss@example.com."),
    ("two at signs", "boss@@example.com"), ("a slash", "boss/x@example.com"), ("a percent sign", "boss%x@example.com"),
    ("a name that is only a dot", ".@example.com"), ("two dots in the name", "bo..ss@example.com"),
    ("a name that starts with a dot", ".boss@example.com"), ("a name that ends with a dot", "boss.@example.com"),
    ("a domain label that is only a hyphen", "boss@-.com"), ("a domain that starts with a hyphen", "boss@-example.com"),
    ("a domain that ends with a hyphen", "boss@example.com-"), ("a label that ends with a hyphen", "boss@example-.com"),
    ("longer than an address can be", "b" * 250 + "@example.com"),
)


def _write_cfg(tmp, tracker_id, ledger_id, **extra):
    p = os.path.join(tmp, "cfg-%s-%s.json" % (tracker_id, ledger_id))
    json.dump(dict({"google_account": "owner@example.com",
                    "sources": {"main_tracker": {"id": tracker_id, "tab": "T", "cycle": "C"},
                                "ledger": {"id": ledger_id, "epoch_week": "2026-W40"}}}, **extra), open(p, "w"))
    return p


# ── mutation check: each one-line breakage must turn the selftest red ────────
MUTATIONS = [
    ("owner_account ignored", [('    owner = account if raw in (None, "") else plain_address(raw)', "    owner = account")]),
    ("an owner_account that is no address accepted", [
        ('    owner = account if raw in (None, "") else plain_address(raw)',
         '    owner = account if raw in (None, "") else (raw.strip() if isinstance(raw, str) else str(raw))')]),
    ("an owner that cannot be read falls back to the running account", [
        ('    owner = account if raw in (None, "") else plain_address(raw)',
         '    owner = account if raw in (None, "") else (plain_address(raw) or account)')]),
    ("a google_account that is no address accepted", [
        ('    account = plain_address(cfg["google_account"])\n', '    account = str(cfg["google_account"]).strip()\n')]),
    ("google_account keeps the spaces around it", [
        ('    return {"path": path, "account": account, "owner": owner, "tracker": mt["id"],',
         '    return {"path": path, "account": cfg["google_account"], "owner": owner, "tracker": mt["id"],')]),
    ("the address rule is a list of what it may not hold", [
        ("    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v) else None",
         "    return v.lower() if re.fullmatch(r'[^\\s<>@,;]+@[^\\s<>@,;]+\\.[^\\s<>@,;]+', v) else None")]),
    ("the address rule reads the start of a value only", [
        ("    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v) else None",
         "    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.match(v) else None")]),
    ("the address rule keeps the spaces around a value", [
        ('    v = v.strip() if isinstance(v, str) else ""\n    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v) else None',
         '    v = v if isinstance(v, str) else ""\n    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v.strip()) else None')]),
    ("an address keeps its capitals", [
        ("    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v) else None",
         "    return v if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v) else None")]),
    ("an address may be any length", [
        ("    return v.lower() if len(v) <= ADDRESS_MAX and ADDRESS_RE.fullmatch(v) else None",
         "    return v.lower() if ADDRESS_RE.fullmatch(v) else None")]),
    ("the longest address is refused", [("ADDRESS_MAX = 254 ", "ADDRESS_MAX = 253 ")]),
    ("a domain needs no dot", [
        ("""(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+")""", """(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*")""")]),
    ("an apostrophe or a plus is refused", [
        ("""ADDRESS_RE = re.compile(r"[A-Za-z0-9_+'-]+(?:\\.[A-Za-z0-9_+'-]+)*\"""",
         """ADDRESS_RE = re.compile(r"[A-Za-z0-9_-]+(?:\\.[A-Za-z0-9_-]+)*\"""")]),
    ("dots may stand anywhere in a name", [
        ("""ADDRESS_RE = re.compile(r"[A-Za-z0-9_+'-]+(?:\\.[A-Za-z0-9_+'-]+)*\"""",
         """ADDRESS_RE = re.compile(r"[A-Za-z0-9._+'-]+\"""")]),
    ("a domain label may start or end with a hyphen", [
        ("""                        r"@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+")""",
         """                        r"@[A-Za-z0-9-]+(?:\\.[A-Za-z0-9-]+)+")""")]),
    ("a config that is no JSON object is read on", [
        ("    if not isinstance(cfg, dict):\n        raise Refuse(2, \"config unreadable: %s (it is not a JSON object)\" % path)\n", "")]),
    ("a refusal repeats the address", [
        ('    odd = dict.fromkeys(c for c in v.strip() if c not in ADDRESS_CHARS)', '    odd = dict.fromkeys(v.strip())')]),
    ("a refusal says nothing of what cannot be there", [
        ('    return ": it holds %s" % " ".join(repr(c) if " " <= c <= "~" else "U+%04X" % ord(c) for c in odd) if odd else ""',
         '    return ""')]),
    ("a character nobody can see is shown as it is", [
        ('repr(c) if " " <= c <= "~" else "U+%04X" % ord(c) for c in odd)', 'repr(c) for c in odd)')]),
    ("a run folder without an owner has none", [('    return run.get("owner") or run["account"]', '    return run.get("owner")')]),
    ("a block grid running out gives no warning", [('    if li[tab][0] < last + size * WARN_WEEKS:', '    if False:')]),
    ("every block reads Weeks up to V", [('    return WEEKS_END if tab == "Skills" else "T"', '    return WEEKS_END')]),
    ("a tab narrower than its header is written", [("    if li[tab][1] < len(header):\n", "    if False:\n")]),
    ("a block header that changed is written under", [("    if not bh or pad(bh[0], len(header)) != header:\n", "    if not bh:\n")]),
    # (name, [(old, new), ...]) — every pair is applied; each old text must occur exactly once
    ("Phase 3 blocks accept the Phase 2 header", [
        ("need = ord(BLOCKS[tab][3]) - 64", "need = min(14, ord(BLOCKS[tab][3]) - 64)")]),
    ("truncation not detected", [
        ('raise Refuse(3, "read was truncated', 'pass  # raise Refuse(3, "read was truncated'),
        ("if len(rows) != n:", "if False:")]),
    ("USER_ENTERED instead of RAW", [
        ('"value_input_option": "RAW", "values": rows})]', '"value_input_option": "USER_ENTERED", "values": rows})]')]),
    ("category filter removed", [
        ("if CATEGORY_RE.match(num) and not name:", "if False and CATEGORY_RE.match(num) and not name:")]),
    ("slot off by one", [
        ("return 2 + SLOT * k, 1 + SLOT * (k + 1)", "return 3 + SLOT * k, 2 + SLOT * (k + 1)")]),
    ("already ignores status", [
        ('if row[0] != run["week"] or row[1] != "ok":', 'if row[0] != run["week"]:')]),
    ("padding removed", [
        ("by_row[a + i] = pad(cells, 13)", "by_row[a + i] = cells")]),
    ("recheck skipped", [
        ('if digest(again) != run["digest"]:', "if False:")]),
    ("read-back compare skipped", [
        ("if have != pad(want, 16):", "if False:")]),
    ("diff ignores the time window", [
        ("if t is not None and t_from < t <= t_to:", "if t is not None:")]),
    ("block read-back compare skipped", [
        ("        if have != want:\n            col = next(j for j in range(width)", "        if False:\n            col = next(j for j in range(width)")]),
    ("block read-back reads one page", [
        ("for a in range(first, last + 1, PAGE)]", "for a in range(first, first + 1, PAGE)]")]),
    ("block page padding dropped", [
        (' + [[""] * width] * (b - a + 1 - len(part))', "")]),
    ("an open decision promoted", [
        ('"決議" if owner and due else "待決"', '"決議"')]),
    ("block accepts another week's rows", [
        ("        if pad(r, width)[0] != week:", "        if False:")]),
    ("diff logs on any new value", [
        ("and u[5] == column and u[7] == new:", "and u[5] == column:")]),
]


def mutate():
    import subprocess
    import tempfile
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    code, marker, rest = src.partition("\nMUTATIONS = [")   # never mutate the list itself
    tmpd = tempfile.mkdtemp(prefix="ledger-mutate-")
    ok = True

    def run(text):
        p = os.path.join(tmpd, "ledger_mut.py")
        open(p, "w", encoding="utf-8").write(text)
        return subprocess.run([sys.executable, p, "--selftest"], capture_output=True, text=True).returncode

    if run(src) != 0:
        print("mutate: the unmodified control copy fails its selftest")
        return 1
    for name, pairs in MUTATIONS:
        bad = [old for old, _ in pairs if code.count(old) != 1]
        if bad:
            print("mutate: %-32s SETUP ERROR (pattern not unique: %r)" % (name, bad[0][:40]))
            ok = False
            continue
        mutated = code
        for old, new in pairs:
            mutated = mutated.replace(old, new)
        rc = run(mutated + marker + rest)
        print("mutate: %-32s %s" % (name, "caught" if rc != 0 else "MISSED"))
        ok = ok and rc != 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
