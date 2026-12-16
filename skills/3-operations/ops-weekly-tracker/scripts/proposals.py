#!/usr/bin/env python3
"""The proposals after the meeting (SKB-044 Phase 3): what `propose` suggests, the owner's sign-off by reply,
and what `apply` makes of it.

Like ledger.py, this script computes and never talks to Google. Each step prints the exact MCP
calls to make, with a path to save each result to word for word; the next step reads them back.

  propose (after the meeting's minutes and tidy)
    proposals.py start   --week W [--config PATH] [--now ISO]   -> run folder + the first reads
    proposals.py pages   --dir D        -> already proposed this week, or the tracker page reads
    proposals.py context --dir D        -> the items and this week's evidence, for the model
    proposals.py check   --dir D --input proposals.json [--now ISO]
                                        -> refuses anything outside the rules; writes rows.json
                                           (the Proposals block) and the approval mail
    proposals.py sent    --dir D        -> after the Ledger write: is the mail in Sent? Not yet ->
                                           send it, search again, run `sent` again. Found -> it must
                                           be exactly the mail `check` wrote; its thread is recorded.
    proposals.py sent    --dir D --send-failed
                                        -> the send returned an error: a later attempt may send

  The Ledger record always comes first and the mail second. A retry whose week already holds
  proposals but no recorded mail (`pages` says "resume") mails exactly those rows.

  apply (Friday → Sunday, around the owner's reply)
    proposals.py apply-start  --week W [--config PATH] [--now ISO]
    proposals.py apply-thread --dir D   -> when no thread was recorded: the search found it
    proposals.py apply-decide --dir D [--now ISO]
        status ok       -> nothing to decide, or only the Updates block left to write
        status waiting  -> no decision yet; at most one `send` (a restate request or a draft note)
        status failed   -> the approval mail is missing or is not the mail that was checked
        status recheck  -> write the Proposals block, make the `then` reads, run apply-decide again
        status confirm  -> send the confirmation in the thread, then write the Updates block
    proposals.py apply-sent --dir D     -> after a restate request or draft note went through

  The owner's newest reply decides until apply's confirmation is in the thread; after it, replies
  change nothing. apply writes the decision to the Proposals block, reads that block and the thread
  again, confirms, and only then writes the Updates block, which stamps Weeks Q: "applied" always
  means confirmed. A reply sent while apply writes replaces the one it was writing.

    proposals.py parse --text TEXT --count N      the reply grammar alone
    proposals.py --selftest | --mutate

  live (SKB-091 AC-17), after the confirmation is in the thread
    proposals.py live-pages --dir D     -> the tracker reads, on the saved tracker size
    proposals.py live-plan  --dir D     -> per approved row: the write (狀態 RAW, 結束 USER_ENTERED, a
                                           新增 row RAW), the 備註 append command, or why it is skipped
    proposals.py live-check --dir D     -> every written cell read back; then the Updates rows

  shadow (`routine.apply_mode` anything but `live`) records each decision and writes nothing to the
  Main Tracker. live re-reads each approved cell and skips one edited by hand since the proposal.

Exit codes as ledger.py: 0 ok · 2 config or arguments · 3 input refused · 4 structure changed ·
5 out of space · 6 check failed · 7 confirm failed.
"""
import argparse
import hashlib
import html
import json
import os
import re
import shlex
import sys
import time
from datetime import date
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

LEDGER_API = 4   # the ledger.py this script was written against (SKB-091; 3 = SKB-118's check_saved; 4 = SKB-128's Harvest `item`); not the Snapshot's LAYOUT marker


def core_dir():
    """zynkr-ops-weekly's scripts folder, which holds ledger.py (SKB-091: the Ledger code stays in the
    core and the other skills read it there, never a copy). ZYNKR_OPS_WEEKLY_SCRIPTS overrides it; the
    sibling path is the same in the workbench and in ~/.claude/skills/."""
    here = os.path.dirname(os.path.abspath(__file__))
    env = os.environ.get("ZYNKR_OPS_WEEKLY_SCRIPTS")
    tried = ([env] if env else []) + [here, os.path.normpath(os.path.join(here, "..", "..", "zynkr-ops-weekly", "scripts"))]
    for d in tried:
        if os.path.exists(os.path.join(d, "ledger.py")):
            return d
    raise SystemExit("proposals.py: zynkr-ops-weekly's ledger.py not found (looked in %s). Install zynkr-ops-weekly, "
                     "or set ZYNKR_OPS_WEEKLY_SCRIPTS to its scripts folder." % ", ".join(tried))


sys.path.insert(0, core_dir())
import ledger as L  # noqa: E402  the Ledger's layout, reads and tracker parse live there
if getattr(L, "API", 1) != LEDGER_API:
    raise SystemExit("proposals.py: zynkr-ops-weekly's ledger.py speaks API %s, this script needs %s; install both "
                     "skills at the same version" % (getattr(L, "API", 1), LEDGER_API))

FIELDS = ("狀態", "結束", "備註")
NEW = "新增"                    # SKB-091: a new item, numbered by the check
ORDER = FIELDS + (NEW,)
SEP = "｜"                      # 新增 stores 子類別｜負責人, a 放棄 狀態｜its 備註 line, in 建議值
# The minutes' Decisions rows that record what the meeting settled. 卡關, 風險 and 待討論 are open
# questions, like the old 待決: never evidence.
MEETING_KINDS = ("決議", "行動", "放棄", "進度")
SUMMARY_MAX = 2500             # the week's summary at the top of the 【週結】, in characters of text
VOCAB = ("未開始", "進行中", "暫停", "完成", "放棄")
TERMINAL = ("完成", "放棄")
CONFIDENCE = ("高", "中", "低")
MAX_ROWS = L.BLOCKS["Proposals"][0]
MAX_REFS = 3
# SKB-128: the week's harvest is evidence too. A line counts for the item `collect` tied it to, and only
# when it is work done; on its own it can show that an item moves or that it is done, nothing else.
HARVEST_WORK = ("shipped", "moving")
HARVEST_ALONE = ("進行中", "完成")
HARVEST_SOURCE = "收成"
HARVEST_MARK = "只有收成佐證"
KIND_ZH = {"shipped": "完成", "moving": "進行中", "waiting": "在等"}
WEEKS_READ = "Weeks!A%d:T%d"        # through the harvest beat's cells (S–T)
# The approval mail as the Gmail tools hand it back (its text/plain part). Every reply quotes it,
# and the thread apply reads has to fit one tool result, so the mail stays small.
MAIL_TEXT_MAX = 8500
MARKER = "〔zynkr-ops-weekly〕"
CONFIRM_HEAD = MARKER + " 已記下"
RESTATE_HEAD = MARKER + " 這封回覆我讀不懂"
MAX_LOOKS = 3                  # apply's reads of the thread in one run: the decision, and two re-reads
DRAFT_NOTE_AFTER = 7200        # a draft still open after two hours gets one note in the thread
RESEND_AFTER = 2400            # a send no later attempt can find in Sent for 40 minutes may go again;
                               # propose's attempts come 30 minutes apart, so the third one may resend
# What this file has always refused, plus what zynkr-gm's derive_state.py reads as done
# (完成|shipped|done|上線|已上線): a 備註 holding any of them makes the recap flag the item as done.
DONE_WORDS = re.compile(r"完成|做完|結案|上線|shipped|done", re.I)
NOTE_LINE = re.compile(r"^(\d{1,2}/\d{1,2}|\d{4}-\d{2}-\d{2}) \S")
GRAMMAR = "「全部核准」、「核准 1 3」、「退回 2」或「全部核准 退回 2」"
# SKB-179: the same words in English, which the restate request quotes beside GRAMMAR. The 【週結】 itself
# still quotes GRAMMAR alone: a sent mail is compared word for word with the one `check` rendered.
GRAMMAR_EN = "「Approve all」、「approve 1 3」、「reject 2」或「approve all, reject 2」"
COLS = {"結束": ("K", 10, "USER_ENTERED"), "狀態": ("L", 11, "RAW"), "備註": ("M", 12, None)}
NOTES_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "notes_append.py")


# ── small helpers ─────────────────────────────────────────────────────────────
def wb_label(week):
    m = L.monday(week)
    return "WB %d/%d" % (m.month, m.day)


def subject_for(week, n):
    return "【週結】%s 那週 · %s（%s）" % (wb_label(week), "%d 件變更提案" % n if n else "沒有變更提案", week)


def raw_config(path):
    path = os.path.expanduser(path or os.environ.get("ZYNKR_OPS_WEEKLY_CONFIG") or "~/.config/zynkr/ops-weekly.json")
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise L.Refuse(2, "config unreadable: %s (%s)" % (path, e))


def team_settings(raw):
    """The roster (chat_ids display names) a 新增 owner must come from, and where the 【週結】 goes."""
    roster = [k for k in (raw.get("chat_ids") or {}) if not k.startswith("$") and not k.startswith("users/")]
    to = str((raw.get("routine") or {}).get("weekly_to") or "").strip()
    if not to or to.startswith("<"):
        raise L.Refuse(2, "routine.weekly_to is not set: the 【週結】 goes to the team (SKB-091)")
    return {"roster": roster, "weekly_to": to}


def apply_mode(raw):
    """`live` only when the owner wrote exactly that; anything else is shadow (writes nothing)."""
    return "live" if raw.get("routine", {}).get("apply_mode") == "live" else "shadow"


def owner_of(run):
    """The owner's own address (SKB-170): the core's `ledger.owner_of` answers, which is the running
    account unless the config names an `owner_account`. A core from before SKB-170 has no such function
    and reads no `owner_account`; the running account is the owner then, as it always was, so this skill
    installed ahead of the core changes nothing."""
    f = getattr(L, "owner_of", None)
    return f(run) if f else run["account"]


def new_run(cfg, week, kind, now, base):
    now = L.parse_now(now)
    d = os.path.join(base or os.path.join(L.state_dir(), "runs"), "%s-%s-%s" % (week, kind, now.strftime("%Y%m%dT%H%M%S")))
    n = 1
    while os.path.exists(d + ("" if n == 1 else "-%d" % n)):
        n += 1
    d = d + ("" if n == 1 else "-%d" % n)
    os.makedirs(d)
    k = L.week_index(week, cfg["epoch"])
    return dict(cfg, dir=d, week=week, k=k, weeks_row=L.weeks_row(k))


def block_range(tab, k):
    first, last = L.block_slot(tab, k)
    return first, last, "%s!A%d:%s%d" % (tab, first, L.COLS[tab], last)


def read_block(run, tab, name):
    first, last, rng = block_range(tab, run["k"])
    rows = L.parse_values(L.load_result(os.path.join(run["dir"], name + ".txt")), run["ledger"], rng)
    width = len(L.BLOCKS[tab][1])
    out = []
    for i, r in enumerate(rows):
        r = L.pad(r, width)
        if any(c.strip() for c in r):
            if r[0] != run["week"]:
                raise L.Refuse(3, "%s row %d belongs to %r, not %s" % (tab, first + i, r[0], run["week"]))
            out.append((first + i, r))
    return out


def weeks_cells(run, name="wr"):
    r = run["weeks_row"]
    wr = L.parse_values(L.load_result(os.path.join(run["dir"], name + ".txt")), run["ledger"], WEEKS_READ % (r, r))
    row = L.pad(wr[0], 20) if wr else [""] * 20
    if row[0] not in ("", run["week"]):
        raise L.Refuse(4, "Weeks row %d belongs to %s, not %s" % (r, row[0], run["week"]))
    return dict(zip(L.WEEKS_FULL, row))


def num_key(num):
    """Item numbers sort by their parts, numbers before text, so 1.9 < 1.10 and nothing compares int to str."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in num.split(".")]


def write_rows(path, rows):
    json.dump(rows, open(path, "w", encoding="utf-8"), ensure_ascii=False)
    return path


def clip(s, n):
    return s if len(s) <= n else s[:n - 1] + "…"


def state_file(week, what):
    return os.path.join(L.state_dir(), "%s.%s" % (week, what))


def write_state(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rows_sha(rows):
    """The proposal cells (A–L) of a week's rows: what the owner was asked about, decisions aside."""
    return sha(json.dumps([list(r[:12]) for r in rows], ensure_ascii=False))


def read_list(path):
    try:
        got = json.load(open(path, encoding="utf-8"))
        return got if isinstance(got, list) else []
    except (OSError, ValueError):
        return []


class _Flat(HTMLParser):
    def __init__(self):
        HTMLParser.__init__(self)
        self.out = []

    def handle_data(self, data):
        self.out.append(data)


def flat_text(markup):
    """The mail as the Gmail tools return it. Sending HTML adds a text/plain part made by joining the
    HTML's text with no separators and collapsing whitespace, and a thread read prefers that part."""
    p = _Flat()
    p.feed(markup)
    p.close()
    return " ".join("".join(p.out).split())


# ── propose ──────────────────────────────────────────────────────────────────
def p_start(week, config=None, now=None, base=None):
    cfg = L.load_config(config)
    raw = raw_config(config)
    team = team_settings(raw)
    run = new_run(cfg, week, "propose", now, base)
    run.update(team, mode=apply_mode(raw))
    L.save_run(run)
    r = run["weeks_row"]
    calls = [L.info_call(run, cfg["tracker"], "ti"), L.info_call(run, cfg["ledger"], "li"),
             L.read_call(run, cfg["ledger"], WEEKS_READ % (r, r), "wr"),
             L.read_call(run, cfg["ledger"], block_range("Decisions", run["k"])[2], "dc")]
    calls += [L.read_call(run, cfg["ledger"], rng, name) for name, rng in harvest_pages(run["k"])]
    calls.append(L.read_call(run, cfg["ledger"], block_range("Proposals", run["k"])[2], "pp"))
    return {"dir": run["dir"], "week": week, "mode": run["mode"], "calls": calls}


def p_pages(d):
    run = L.load_run(d)
    ti = L.parse_info(L.load_result(os.path.join(d, "ti.txt")), run["tracker"])
    li = L.parse_info(L.load_result(os.path.join(d, "li.txt")), run["ledger"])
    if run["tab"] not in ti:
        raise L.Refuse(4, "the tracker has no tab %r" % run["tab"])
    if "Proposals" not in li:
        raise L.Refuse(4, "the Ledger has no Proposals tab; run the Phase 3 setup")
    if li.get("Harvest", (0, 0))[1] < len(L.HARVEST_HEADER):
        # the Harvest reads `start` printed ask for column I: on a tab that stops short they came back as
        # errors, and saying so here beats a refusal about a result that does not parse
        raise L.Refuse(4, "the Ledger's Harvest tab is missing or narrower than %d columns; run the SKB-128 setup "
                          "(zynkr-ops-weekly, references/ledger.md)" % len(L.HARVEST_HEADER))
    for name in li:
        if name in ti and name in ("Weeks", "Proposals", "Updates"):
            raise L.Refuse(4, "the tracker also has a tab named %s; a misdirected write could land there" % name)
    w = weeks_cells(run)
    if w["proposals"] == "ok":
        rows = [c for _, c in read_block(run, "Proposals", "pp")]
        if os.path.exists(thread_state_path(run["week"])):
            return {"already": True, "week": run["week"], "delivered": "already-proposed;Weeks!O%d" % run["weeks_row"]}
        # recorded, but the mail never went out (or was never recorded): mail exactly those rows, none
        # included — a week with no proposals still sends its summary (SKB-091)
        run["evidence"] = {x["ref"]: x for x in evidence_rows(run)}
        out = write_mail(run, rows)
        return dict(out, already=False, resume=True)
    warnings = []
    if w["decisions"] != "ok":
        warnings.append("this week's decisions were not recorded in the Ledger: propose from the harvest alone")
    if w["harvest"] != "ok":
        warnings.append("this week's harvest was not recorded in the Ledger")
    grid_rows, grid_cols = ti[run["tab"]]
    if grid_cols < 13:
        raise L.Refuse(4, "tracker tab is only %d columns wide" % grid_cols)
    pages = L.tracker_pages(run["tab"], grid_rows)
    run.update(grid=[grid_rows, grid_cols], pages=pages, warnings=warnings)
    L.save_run(run)
    calls = [L.read_call(run, run["tracker"], rng, "t%d" % (i + 1)) for i, (_, _, rng) in enumerate(pages)]
    return {"already": False, "week": run["week"], "calls": calls, "warnings": warnings}


def harvest_pages(k):
    """[(name, range)] of the week's Harvest block: 80 rows, and one read shows at most 50."""
    first, last = L.block_slot("Harvest", k)
    out = []
    for a in range(first, last + 1, L.PAGE):
        out.append(("hv%d" % (len(out) + 1), "Harvest!A%d:%s%d" % (a, L.COLS["Harvest"], min(a + L.PAGE - 1, last))))
    return out


def read_harvest(run):
    """[(row number, cells)] of the week's Harvest block, from its pages."""
    out = []
    for name, rng in harvest_pages(run["k"]):
        first = int(re.match(r"^Harvest!A(\d+):", rng).group(1))
        rows = L.parse_values(L.load_result(os.path.join(run["dir"], name + ".txt")), run["ledger"], rng)
        for i, r in enumerate(rows):
            r = L.pad(r, len(L.HARVEST_HEADER))
            if any(c.strip() for c in r):
                if r[0] != run["week"]:
                    raise L.Refuse(3, "Harvest row %d belongs to %r, not %s" % (first + i, r[0], run["week"]))
                out.append((first + i, r))
    return out


def evidence_rows(run):
    """The week's rows a proposal may cite: the meeting's Decisions, and the Harvest's lines (SKB-128; the
    `Reports` block until then). A totals row and a quiet week are no line."""
    return ([{"ref": "Decisions!A%d" % r, "會議日期": c[1], "類型": c[2], "內容": c[3], "負責人": c[4], "期限": c[5],
              "關聯 #": c[6], "狀態": c[8]}
             for r, c in read_block(run, "Decisions", "dc")]
            + [{"ref": "Harvest!A%d" % r, "name": c[3], "workstream": c[4], "kind": c[5], "text": c[6], "item": c[8].strip()}
               for r, c in read_harvest(run) if c[5] in L.HARVEST_KINDS])


def item_dict(cells):
    return dict(zip(L.TRACKER_HEADER, [c.strip() for c in cells]))


def p_context(d):
    run = L.load_run(d)
    if "pages" not in run:
        raise L.Refuse(2, "run `pages` first")
    items, warnings = L.tracker_items(L.read_tracker(run, "t"))
    by_num, dup = {}, set()
    for cells in items:
        it = item_dict(cells)
        if it["#"] in by_num:
            dup.add(it["#"])
        by_num[it["#"]] = it
    ev = evidence_rows(run)
    decisions = [e for e in ev if e["ref"].startswith("Decisions!")]
    harvest = [e for e in ev if e["ref"].startswith("Harvest!")]
    ctx = {"week": run["week"], "mode": run["mode"],
           "items": [{k: by_num[n][k] for k in ("#", "項目（正規化）", "Priority", "負責人", "開始", "結束", "狀態", "備註")}
                     for n in by_num],
           # only the lines `collect` tied to an item: a line tied to none is evidence about nothing
           "decisions": decisions, "harvest": [e for e in harvest if e["item"]], "ambiguous_items": sorted(dup),
           "warnings": run.get("warnings", []) + warnings}
    json.dump(ctx, open(os.path.join(d, "context.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    run.update(items=by_num, ambiguous=sorted(dup), evidence={x["ref"]: x for x in decisions + harvest},
               digest=L.digest(items))
    L.save_run(run)
    return ctx


def date_norm(v):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", (v or "").strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def cited(p, where, run):
    """What every proposal must carry: a confidence, one reason line, and its evidence rows."""
    why, conf, refs = str(p.get("原因") or "").strip(), str(p.get("信心") or "").strip(), p.get("證據")
    if conf not in CONFIDENCE:
        raise L.Refuse(3, "%s: confidence %r is not 高/中/低" % (where, conf))
    if not why or len(why) > 160 or "\n" in why or "\r" in why:
        raise L.Refuse(3, "%s: the reason must be one line of at most 160 characters" % where)
    if not isinstance(refs, list) or not refs:
        raise L.Refuse(3, "%s: every proposal names its evidence rows" % where)
    if len(refs) > MAX_REFS:
        raise L.Refuse(3, "%s: at most %d evidence rows per proposal" % (where, MAX_REFS))
    rows = []
    for ref in refs:
        if not isinstance(ref, str) or ref not in run["evidence"]:
            raise L.Refuse(3, "%s: evidence %r is not one of this week's Decisions or Harvest rows" % (where, ref))
        rows.append(run["evidence"][ref])
    return why, conf, refs, rows


def md(iso):
    d = date_norm(iso)
    return "%d/%d" % (int(d[5:7]), int(d[8:10])) if d else ""


def drop_line(e):
    """The dated 備註 line a 放棄 adds: the meeting's own words for why the item stops."""
    return "%s 放棄：%s" % (md(e["會議日期"]) or "?", clip(" ".join(e["內容"].split()), 60))


def check_new(p, where, run):
    """A 新增 (SKB-091): a new item the meeting gave to a roster name, under one of the tracker's
    sections. Its # is the section's next free number, assigned in p_check."""
    why, conf, refs, rows = cited(p, where, run)
    name = " ".join(str(p.get("項目") or "").split())
    owner, section = str(p.get("負責人") or "").strip(), " ".join(str(p.get("子類別") or "").split())
    if str(p.get("#") or "").strip():
        raise L.Refuse(3, "%s: a 新增 gets its # from the check; leave # empty" % where)
    if not 2 <= len(name) <= 60:
        raise L.Refuse(3, "%s: a 新增 names its item in 2 to 60 characters" % where)
    key = re.sub(r"\s+", "", name).lower()
    clash = [n for n, it in run["items"].items() if re.sub(r"\s+", "", it["項目（正規化）"]).lower() == key]
    if clash:
        raise L.Refuse(3, "%s: %r is already in the tracker as #%s" % (where, name, clash[0]))
    acts = [e for e in rows if e["ref"].startswith("Decisions!")]
    if len(acts) != len(rows):
        raise L.Refuse(3, "%s: a 新增 rests on the meeting's action alone; a harvest line is tied to an item "
                          "the tracker already holds" % where)
    if not acts or any(e["類型"] != "行動" or e["關聯 #"] != "新" for e in acts):
        raise L.Refuse(3, "%s: a 新增 cites the meeting's action for a new item (類型 行動, 關聯 # 新), and only that"
                       % where)
    if conf == "低":
        raise L.Refuse(3, "%s: a 新增 rests on the meeting, so it is 高 or 中" % where)
    if owner not in run["roster"]:
        raise L.Refuse(3, "%s: 負責人 %r is not on the roster (%s)" % (where, owner, "、".join(run["roster"])))
    owners = {x for e in acts for x in e["負責人"].split("、") if x}
    if owner not in owners and "All" not in owners:
        raise L.Refuse(3, "%s: the cited action is %s's, not %s's" % (where, "、".join(sorted(owners)) or "nobody", owner))
    majors = {it["主類別"] for it in run["items"].values() if it["子類別"] == section}
    if len(majors) != 1 or not re.match(r"^\d+\.\d+\s", section):
        raise L.Refuse(3, "%s: 子類別 %r is not one of the tracker's sections" % (where, section))
    return [None, name, NEW, "", section + SEP + owner, why, "、".join(refs), "會議", conf]


def check_one(p, i, run):
    """One proposal against the rules; returns the cells of its row (n is filled in later)."""
    where = "proposal %d" % (i + 1)
    if not isinstance(p, dict):
        raise L.Refuse(3, "%s is not an object" % where)
    num, field = str(p.get("#") or "").strip(), str(p.get("欄位") or "").strip()
    if field == NEW:
        return check_new(p, where, run)
    new = str(p.get("建議值") if p.get("建議值") is not None else "").strip()
    items = run["items"]
    if num not in items:
        raise L.Refuse(3, "%s: no item #%s in the tracker" % (where, num))
    if num in run["ambiguous"]:
        raise L.Refuse(3, "%s: #%s appears twice in the tracker; it cannot be changed by number" % (where, num))
    it = items[num]
    if it["狀態"] in TERMINAL:
        raise L.Refuse(3, "%s: #%s is %s; a closed item is not proposed on" % (where, num, it["狀態"]))
    if field not in FIELDS:
        raise L.Refuse(3, "%s: field %r is not one of %s" % (where, field, "/".join(ORDER)))
    why, conf, refs, rows = cited(p, where, run)
    meeting = [e for e in rows if e["ref"].startswith("Decisions!")]
    for e in meeting:
        # an open question (卡關, 待討論, the old 待決) is not a resolution, and a decision about another
        # item is no evidence about this one
        if e["類型"] not in MEETING_KINDS:
            raise L.Refuse(3, "%s: %s is %s, not a resolution" % (where, e["ref"], e["類型"] or "untyped"))
        if e["關聯 #"] != num:
            raise L.Refuse(3, "%s: %s is about #%s, not #%s" % (where, e["ref"], e["關聯 #"] or "?", num))
    work = [e for e in rows if e["ref"].startswith("Harvest!")]
    for e in work:
        # a waiting line is an ask, not work done, and a line tied to another item, or to none, says
        # nothing about this one (SKB-128)
        if e["kind"] not in HARVEST_WORK:
            raise L.Refuse(3, "%s: %s is a %s line, not work done" % (where, e["ref"], e["kind"]))
        if e["item"] != num:
            raise L.Refuse(3, "%s: %s is tied to %s, not #%s"
                           % (where, e["ref"], "#" + e["item"] if e["item"] else "no item", num))
    alone = not meeting                 # the change rests on the harvest alone
    cur = it[field]
    if field == "狀態":
        if new not in VOCAB:
            raise L.Refuse(3, "%s: %r is not a 狀態 value (%s)" % (where, new, " / ".join(VOCAB)))
        # a line still moving says the opposite of 完成, whatever stands beside it
        if new == "完成" and any(e["kind"] != "shipped" for e in work):
            raise L.Refuse(3, "%s: 完成 cannot rest on a line that is still moving" % where)
        # a 行動 is a plan, not a delivery: 完成 needs a 決議, or the meeting's 進度 line saying 完成
        if new == "完成" and not any(e["類型"] == "決議" or (e["類型"] == "進度" and e["狀態"] == "完成")
                                    for e in meeting):
            # Or, with no such record, the harvest (SKB-128 D8): a shipped line tied to the item, no line of
            # the week still moving or waiting on it, whoever wrote it, and no word of the meeting about
            # the item. The harvest closed the night before the meeting: where the meeting recorded a plan,
            # a blocker or a status for the item, that is the newer word, and 完成 is the meeting's to say.
            if not any(e["kind"] == "shipped" for e in work):
                raise L.Refuse(3, "%s: 完成 needs a meeting record of the delivery (a 決議, or 進度 marked 完成) or a "
                                  "shipped harvest line tied to #%s, not a plan or work still moving" % (where, num))
            said = sorted(e["ref"] for e in run["evidence"].values()
                          if e["ref"].startswith("Decisions!") and e["關聯 #"] == num)
            if said:
                raise L.Refuse(3, "%s: the meeting has rows about #%s this week (%s), so 完成 is its to record: cite "
                                  "the 決議 or the 進度 marked 完成, or leave it" % (where, num, "、".join(said)))
            still = sorted(e["ref"] for e in run["evidence"].values()
                           if e["ref"].startswith("Harvest!") and e["item"] == num and e["kind"] != "shipped")
            if still:
                raise L.Refuse(3, "%s: #%s still has a line moving or waiting this week (%s); 完成 waits for it"
                               % (where, num, "、".join(still)))
        if alone and new not in HARVEST_ALONE:
            raise L.Refuse(3, "%s: the harvest alone shows work, so it can say %s, not %s"
                           % (where, " or ".join(HARVEST_ALONE), new))
        drops = [e for e in meeting if e["類型"] == "放棄"]
        if new == "放棄" and not drops:
            raise L.Refuse(3, "%s: 放棄 needs the meeting's 放棄 line for #%s" % (where, num))
    elif field == "結束":
        if not date_norm(new):
            raise L.Refuse(3, "%s: 結束 must be a real YYYY-MM-DD date, got %r" % (where, new))
        if not any(L.norm_date(e["期限"]) == date_norm(new) for e in meeting):
            raise L.Refuse(3, "%s: a new 結束 needs a decision for #%s with that full date as its 期限" % (where, num))
    else:
        if not meeting:
            raise L.Refuse(3, "%s: 備註 lines cite a decision" % where)
        if cur:
            if not new.startswith(cur + "\n"):
                raise L.Refuse(3, "%s: 備註 only gains a line; the current text must stay exactly as it is" % where)
            added = new[len(cur) + 1:]
        else:
            added = new
        if not added or "\n" in added or added != added.strip() or not NOTE_LINE.match(added):
            raise L.Refuse(3, "%s: 備註 gains exactly one line starting with its date (M/D or YYYY-MM-DD)" % where)
        if DONE_WORDS.search(added):
            raise L.Refuse(3, "%s: done-words in 備註 make the state rules read the item as done — propose 狀態 instead" % where)
    if (L.norm_date(new) or new) == (L.norm_date(cur) or cur):
        raise L.Refuse(3, "%s: #%s %s is already %r" % (where, num, field, cur))
    if field == "狀態" and new == "放棄":
        line = drop_line(drops[0])
        if DONE_WORDS.search(line):
            raise L.Refuse(3, "%s: the 放棄 line carries a done-word; say why it stops in other words" % where)
        new = new + SEP + line            # apply sets 狀態 and appends this line to 備註; the row stays
    if alone and conf == "高":
        raise L.Refuse(3, "%s: a change that rests on the harvest alone is 中 or 低" % where)
    source = HARVEST_SOURCE if alone else "會議"
    return [num, it["項目（正規化）"], field, cur, new, why, "、".join(refs), source, conf]


def evidence_text(e, ref):
    if e is None:
        return ref                              # the row changed since it was cited; the reference stands
    if e["ref"].startswith("Decisions!"):
        t = "會議%s：%s" % (e.get("類型") or "決議", e.get("內容") or "")
        if e.get("期限"):
            t += "（%s，%s）" % (e.get("負責人") or "沒有負責人", e["期限"])
    else:
        t = "%s 的收成（%s）：%s" % (e.get("name") or "?", KIND_ZH.get(e.get("kind"), "?"), e.get("text") or "")
    return clip(t, 80)


def note_line(cur, new):
    """What a 備註 proposal adds: its one new line."""
    return new[len(cur) + 1:] if cur else new


def summary_html(run):
    """The week first (SKB-091 AC-16): what the meeting settled, the progress it heard, then each
    person's blockers and next steps, from this week's Decisions rows only. Cut at SUMMARY_MAX."""
    esc = html.escape
    ev = sorted((e for e in run["evidence"].values() if e["ref"].startswith("Decisions!")),
                key=lambda e: int(e["ref"].split("!A")[1]))
    if not ev:
        return ["<p>這週沒有會議紀錄寫進週報表，下面只有總表的變更提案。</p>"]
    tag = lambda e: "（#%s）" % e["關聯 #"] if e["關聯 #"] and e["關聯 #"] != "新" else ""
    parts = [("這週會議定的事", [e["內容"] + tag(e) for e in ev if e["類型"] == "決議"]
              + ["放棄 #%s：%s" % (e["關聯 #"], e["內容"]) for e in ev if e["類型"] == "放棄"]),
             ("進度", ["#%s %s%s" % (e["關聯 #"], e["內容"], "（%s）" % e["狀態"] if e["狀態"] else "")
                      for e in ev if e["類型"] == "進度"])]
    people = {}
    for e in ev:
        if e["類型"] in ("卡關", "風險"):
            line = ("風險：" if e["類型"] == "風險" else "卡關：") + e["內容"]
        elif e["類型"] == "行動":
            line = "下一步：%s · %s" % (e["內容"] + tag(e), "%s 前" % md(e["期限"]) if e["期限"] else "日期未定")
        else:
            continue
        for who in [x for x in e["負責人"].split("、") if x] or ["負責人未定"]:
            people.setdefault("全體" if who == "All" else who, []).append(line)
    parts += [(who, lines) for who, lines in people.items()]
    o, size, left = [], 0, 0
    for head, lines in parts:
        if not lines:
            continue
        keep = []
        for x in lines:
            x = clip(" ".join(x.split()), 120)
            if size + len(x) > SUMMARY_MAX:
                left += 1
                continue
            size += len(x)
            keep.append("<li>%s</li>" % esc(x))
        if keep:
            o.append("<p><b>%s</b></p><ul>%s</ul>" % (esc(head), "".join(keep)))
    if left:
        o.append("<p>還有 %d 行沒列出，見週會 Doc 的會議紀錄。</p>" % left)
    return o


def change_text(field, cur, new):
    esc = html.escape
    if field == NEW:
        section, owner = new.split(SEP, 1)
        return "新項目，放在 %s，負責人 %s" % (esc(section), esc(owner))
    if field == "備註":
        return "加一行：%s" % esc(note_line(cur, new))
    if field == "狀態" and SEP in new:
        state, line = new.split(SEP, 1)
        return "%s → %s；備註加一行：%s" % (esc(cur or "（空白）"), esc(state), esc(line))
    return "%s → %s" % (esc(cur or "（空白）"), esc(new))


def render_mail(run, rows):
    esc = html.escape
    o = ["<p>%s 那週的週結：先看這週，再看總表的變更提案。</p>" % esc(wb_label(run["week"]))] + summary_html(run)
    if not rows:
        o.append("<p><b>這週沒有總表變更提案</b>，這封不用回覆。</p>")
        o.append("<p style=\"color:#6F6B62\">%s 週結 %s</p>" % (esc(MARKER), esc(run["week"])))
        return "\n".join(o)
    o += ["<p><b>總表變更提案，共 %d 件。</b>只採用 %s 的回覆，直接回覆這封信：%s。</p>"
          % (len(rows), esc(owner_of(run)), esc(GRAMMAR)),
          "<p>回覆只寫核准、退回和編號，後面加句謝謝沒關係；要排除幾件就寫「核准 1 3」，不要寫「除了 2 都核准」。"
         "核准的回覆裡有問句或其他的話，我會請你重寫。記下後我會在這封信下面回信確認；確認前可以再回一封完整的"
         "取代前一封，確認後就不再改。週日晚上 10 點（台北時間）前回覆都來得及；沒寫到的編號不會套用，週一的週報會列出來。</p>"]
    if run["mode"] == "shadow":
        o.append("<p><b>試行中</b>：這幾週核准的不會寫進總表，只記錄下來，週一的週報會列出「如果套用會改什麼」。</p>")
    if any(r[10] == HARVEST_SOURCE for r in rows):
        o.append("<p>標「%s」的提案沒有會議紀錄，只依這週收成裡的工作紀錄，核准前請多看一眼。</p>" % esc(HARVEST_MARK))
    o.append("<table border=\"1\" cellpadding=\"6\" cellspacing=\"0\" style=\"border-collapse:collapse\">"
             "<tr><th>編號</th><th>項目</th><th>欄位</th><th>現在 → 建議</th><th>為什麼</th><th>證據</th><th>把握</th></tr>")
    for r in rows:
        n, num, name, field, cur, new, why, refs, conf = r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[11]
        change = change_text(field, cur, new)
        ev = "<br>".join(esc(evidence_text(run["evidence"].get(x), x)) for x in refs.split("、"))
        sure = esc(conf) + ("<br>%s" % esc(HARVEST_MARK) if r[10] == HARVEST_SOURCE else "")
        o.append("<tr><td>%s</td><td>#%s %s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                 % (esc(n), esc(num), esc(clip(name, 30)), esc(field), change, esc(why), ev, sure))
    o.append("</table>")
    o.append("<p style=\"color:#6F6B62\">%s 週結 %s · 提案是機器依本週的會議紀錄和收成整理的，"
             "寫進總表前一定會先等 %s 回覆。</p>" % (esc(MARKER), esc(run["week"]), esc(owner_of(run))))
    return "\n".join(o)


def p_check(d, input_path, now=None):
    run = L.load_run(d)
    if "items" not in run:
        raise L.Refuse(2, "run `context` first")
    try:
        props = json.load(open(input_path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise L.Refuse(3, "cannot read proposals from %s (%s)" % (input_path, e))
    if not isinstance(props, list):
        raise L.Refuse(3, "proposals must be a JSON list")
    if len(props) > MAX_ROWS:
        raise L.Refuse(5, "%d proposals do not fit the %d-row Proposals block" % (len(props), MAX_ROWS))
    cells, seen = [], set()
    for i, p in enumerate(props):
        c = check_one(p, i, run)
        key = (c[0] or c[1], c[2])
        if key in seen:
            raise L.Refuse(3, "two proposals change #%s %s" % key)
        seen.add(key)
        cells.append(c)
    # a 新增 takes its section's next free number, in the order proposed
    top = {}
    for n in run["items"]:
        m = re.match(r"^(\d+)\.(\d+)$", n)
        if m:
            top[m.group(1)] = max(top.get(m.group(1), 0), int(m.group(2)))
    for c in cells:
        if c[0] is None:
            major = c[4].split(".", 1)[0]
            top[major] = top.get(major, 0) + 1
            if top[major] > 99:
                raise L.Refuse(3, "section %s has no free # left for %r" % (major, c[1]))
            c[0] = "%s.%02d" % (major, top[major])
    cells.sort(key=lambda c: (num_key(c[0]), ORDER.index(c[2])))
    at = L.stamp(L.parse_now(now))
    rows = [[run["week"], at, str(i + 1)] + c + ["", "", ""] for i, c in enumerate(cells)]
    out = {"week": run["week"], "rows": len(rows), "mode": run["mode"]}
    # refuses a mail too long to read back, before anything is saved; a week with nothing proposed still
    # mails its summary (SKB-091), and nothing in it waits for a reply
    out.update(write_mail(run, rows))
    out["rows_path"] = write_rows(os.path.join(d, "rows.json"), rows)
    return out


def write_mail(run, rows):
    """The approval mail for these rows, and the Sent search that guards and confirms its send."""
    d = run["dir"]
    markup = render_mail(run, rows)
    flat = flat_text(markup)
    if len(flat) > MAIL_TEXT_MAX:
        raise L.Refuse(5, "the approval mail would be %d characters, over %d: every reply quotes it and the "
                          "thread apply reads must fit one tool result — propose fewer rows" % (len(flat), MAIL_TEXT_MAX))
    body = os.path.join(d, "mail.html")
    open(body, "w", encoding="utf-8").write(markup)
    mail = {"to": run["weekly_to"], "bcc": self_copy(run["weekly_to"], owner_of(run)),
            "subject": subject_for(run["week"], len(rows)), "body_path": body,
            "body_format": "html", "include_signature": False}
    json.dump(mail, open(os.path.join(d, "mail.json"), "w", encoding="utf-8"), ensure_ascii=False)
    query = sent_query(run["week"], 1)
    run.update(checked=True, rows=len(rows), subject=mail["subject"], row_keys=[[r[2], r[3]] for r in rows],
               mail_flat=flat, rows_sha=rows_sha(rows), sent_query=query, send_instructed=False)
    L.save_run(run)
    return {"week": run["week"], "rows": len(rows), "mail": mail,
            "sent_search": L.call("search_gmail_messages", {"user_google_email": run["account"], "page_size": 5,
                                                            "query": query}, os.path.join(d, "sent-search.txt"))}


# ── reading Gmail results ────────────────────────────────────────────────────
THREAD_HEAD = re.compile(r"^Thread ID: (\S+)\nSubject: (.*)\nMessages: (\d+)\n", re.M)
MSG_SPLIT = re.compile(r"^=== Message (\d+) ===$", re.M)
SEARCH_THREAD = re.compile(r"Thread ID: ([0-9a-f]+)")
SEARCH_FOUND = re.compile(r"^Found (\d+) messages matching '(.*)':$")


def thread_ids(search_text):
    seen = []
    for t in SEARCH_THREAD.findall(search_text):
        if t not in seen:
            seen.append(t)
    return seen


def search_ids(text, query):
    """Thread ids from a search_gmail_messages result for exactly `query`. Anything else — an error,
    a truncated save, a result for another query — is refused, never read as "not found"."""
    first = text.split("\n", 1)[0].strip()
    if first == "No messages found for query: '%s'" % query:
        return []
    m = SEARCH_FOUND.match(first)
    if not m or m.group(2) != query:
        raise L.Refuse(3, "not a search_gmail_messages result for %r: %r" % (query, first[:120]))
    ids = thread_ids(text)
    if int(m.group(1)) and not ids:
        raise L.Refuse(3, "the search found %s messages but no thread ids were saved" % m.group(1))
    return ids


def load_thread(path):
    """A saved get_gmail_thread_content result -> (thread text, analysis or None). With
    include_analysis the tool answers {"content", "analysis"}; the analysis counts drafts."""
    if not os.path.exists(path):
        raise L.Refuse(3, "missing saved result: %s" % path)
    L.check_saved(path)
    raw = open(path, encoding="utf-8").read().strip()
    obj = None
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except ValueError as e:
            # SKB-118: on 7 Nov a hand copy cut an 18 KB thread at 2 KB, and the step said only "not a
            # get_gmail_thread_content result"
            raise L.Refuse(3, "the saved thread %s is not whole JSON (%s): it was cut off when it was saved. "
                              "Make the thread call again exactly as printed, then run this step again" % (path, e))
    for _ in range(3):
        if isinstance(obj, dict) and isinstance(obj.get("content"), str):
            return obj["content"], obj.get("analysis") if isinstance(obj.get("analysis"), dict) else None
        if isinstance(obj, dict) and "result" in obj:
            obj = obj["result"]
            if isinstance(obj, str) and obj.lstrip().startswith("{"):
                try:
                    obj = json.loads(obj)
                except ValueError:
                    return obj, None
            continue
        break
    if isinstance(obj, str):
        return obj, None
    return L.load_result(path), None


def parse_thread(text):
    m = THREAD_HEAD.match(text)
    if not m:
        raise L.Refuse(3, "not a get_gmail_thread_content result")
    tid, subject, count = m.group(1), m.group(2).strip(), int(m.group(3))
    parts = MSG_SPLIT.split(text[m.end():])
    msgs = []
    for i in range(1, len(parts), 2):
        block = parts[i + 1].lstrip("\n")
        head, _, body = block.partition("\n\n")
        hdr = dict(line.split(": ", 1) for line in head.split("\n") if ": " in line)
        if "From" not in hdr:
            raise L.Refuse(3, "message %s has no From line" % parts[i])
        try:
            when = parsedate_to_datetime(hdr.get("Date", "")).astimezone(L.TPE)
        except (TypeError, ValueError):
            when = None                     # a draft can lack a Date: order is the thread's, not the clock's
        name, addr = parseaddr(hdr["From"])
        if "@" not in addr:
            found = re.search(r"[\w.+-]+@[\w.-]+", hdr["From"])
            addr = found.group(0) if found else ""
        body = body.replace("\r\n", "\n").replace("\r", "\n").split("\n--- ATTACHMENTS ---", 1)[0]
        msgs.append({"n": int(parts[i]), "from": addr.lower(), "name": name.strip(), "date": when,
                     "msgid": hdr.get("Message-ID", "").strip(), "body": body})
    if len(msgs) != count:
        raise L.Refuse(3, "thread says %d messages but %d were saved" % (count, len(msgs)))
    return tid, subject, msgs


def missing_rows(body, rows):
    """The (n, #) rows whose `n#…` cell pair the approval mail's text lacks: it went out short."""
    return ["%s#%s" % (n, num) for n, num in rows
            if not re.search(r"(?<![\d.])%s\s*#%s(?![\d.])" % (re.escape(n), re.escape(num)), body)]


QUOTE_HEAD = re.compile(r"(wrote:|[寫写]道[:：])\s*$")
QUOTE_START = re.compile(r"^(-{2,}\s*Original Message|(From|寄件者|Sent|寄件日期)[:：]\s)")
# the first lines of an attribution Gmail wrapped before its 寫道： / wrote: line
ATTRIB_PART = re.compile(r"^On\s|<[^<>\s@]+@[^<>\s]+>|\d{4}\s*年\s*\d{1,2}\s*月")


# the "> " marks a quoted line opens with, at any depth
QUOTE_MARK = re.compile(r"^(?:[ \t]*>)+[ \t]?")


def unmarked(line):
    return QUOTE_MARK.sub("", line).strip()


def quote_bounds(lines):
    """(j, k, kind): the reply's own lines are lines[:j]; the quoted message starts at lines[k]. kind is
    "reply" under an attribution (On … wrote: · …寫道：), "header" under a header block (From: · 寄件者:
    · -----Original Message) and None when nothing is quoted. SKB-180: a line that starts with ">" is
    no quote of its own: Gmail sets every quoted line under its attribution, so a ">" line above one is
    the owner's (Apple Mail sets its attribution inside the quote, "> On … wrote:", and is still found).
    With no attribution at all, the first ">" line starts a "bare" quote, compared line by line with the
    【週結】 alone. So does a ">" line above an attribution or header that is itself behind ">": that one
    is a quoted message's own (the code review, round 2), and the reply's attribution is missing."""
    first = None                                    # the first ">" line that is no attribution's

    def found(j, k, kind, at):
        """The quote that starts at the attribution or header on line `at`."""
        if first is not None and first < j and QUOTE_MARK.match(lines[at]):
            return first, first, "bare"
        return j, k, kind

    for i, line in enumerate(lines):
        s = unmarked(line)
        # Gmail wraps a long "On <date> <name> <address> wrote:" before "wrote:"
        if s.startswith("On ") and i + 1 < len(lines) and QUOTE_HEAD.search(unmarked(lines[i + 1])):
            return found(i, i + 2, "reply", i)
        if QUOTE_HEAD.search(s):
            j = i
            while j > 0 and i - j < 3 and ATTRIB_PART.search(unmarked(lines[j - 1])):
                j -= 1
            return found(j, i + 1, "reply", i)
        if QUOTE_START.match(s):
            return found(i, len(lines), "header", i)
        if first is None and QUOTE_MARK.match(line):
            first = i
    for i, line in enumerate(lines):
        # no attribution found (a deleted one, a locale QUOTE_HEAD does not know): the ">" lines from the
        # first one down are compared with the thread like a quote under an attribution, so the quoted
        # mail is still set aside and a ">" line the owner typed is still read
        if QUOTE_MARK.match(line):
            return i, i, "bare"
    return len(lines), len(lines), None


def strip_quote(body):
    """The new text of a reply above the quoted message."""
    lines = body.split("\n")
    return "\n".join(lines[:quote_bounds(lines)[0]]).strip()


# SKB-180: the owner may answer inside the quote (under a row, or at the bottom), and the quote holds
# the proposals and the example replies (「全部核准」…), so a line under the attribution counts only when
# it is not the quoted message itself. Each line is compared with the messages above it in the thread
# (the first is the 【週結】 apply has already proven to be the mail `check` rendered), with white space,
# ">" marks and Gmail's bold stars and list marks taken out on both sides: the quote is the
# longest run of lines that reads on, line after line with no gap, in one earlier message, and every
# line after (or before) that run that does not continue it where the last one stopped is the owner's.
# A line the owner typed between two quoted lines never continues the run, since the next quoted line
# continues from the same place; text the owner deleted from the quote, or a client that quotes in
# another shape, makes the rest the owner's, and the reply is then asked about, never read from the
# quote. A header block (From: …, Outlook's shape) quotes without ">" marks and is still not read.
SQUASH = re.compile(r"[\s*>•\-]+")
ANCHOR_MIN = 6          # a line shorter than this (squashed) anchors only a whole short message: 2 · 中 · 退回2


def squash(line):
    return SQUASH.sub("", line)


def squash_body(body):
    return "".join(squash(x) for x in body.split("\n"))


def quoted_lines(lines, refs):
    """The indexes of `lines` that are a quoted earlier message, the squashed `refs`. Only a line with ">"
    marks can be: a line the owner typed without them is the owner's wherever it stands."""
    sq = [squash(x) for x in lines]
    cand = [i for i, t in enumerate(sq) if t and QUOTE_MARK.match(lines[i])]

    def forward(ci, r, at):
        n = 0
        while ci + n < len(cand) and refs[r].startswith(sq[cand[ci + n]], at):
            at += len(sq[cand[ci + n]])
            n += 1
        return n, at

    best = None                                     # (lines in the run, ci, r, at); ties: the newer message
    for ci, i in enumerate(cand):
        t = sq[i]
        for r in range(len(refs) - 1, -1, -1):
            if len(t) < ANCHOR_MIN:
                # a short line anchors only a short message quoted whole (a teammate's "退回 2 吧"), never a
                # place inside a longer one, where "退回2" or "2" turns up anywhere
                n, end = forward(ci, r, 0) if refs[r].startswith(t) else (0, 0)
                if n and end == len(refs[r]) and (best is None or n > best[0]):
                    best = (n, ci, r, 0)
                continue
            at, seen = refs[r].find(t), 0
            while at >= 0 and seen < 20:
                n, _ = forward(ci, r, at)
                if best is None or n > best[0]:
                    best = (n, ci, r, at)
                at, seen = refs[r].find(t, at + 1), seen + 1
        if best and best[0] >= len(cand) - ci:
            break
    if best is None:
        return set()
    n, ci, r, start = best
    _, end = forward(ci, r, start)
    quote = set(cand[ci:ci + n])
    for i in cand[ci + n:]:                         # after the run: what continues where it stopped
        if refs[r].startswith(sq[i], end):
            quote.add(i)
            end += len(sq[i])
    for i in reversed(cand[:ci]):                   # before it: what ends where it starts
        if refs[r].endswith(sq[i], 0, start):
            quote.add(i)
            start -= len(sq[i])
    return quote


def reply_parts(body, earlier=(), ident=()):
    """(top, inside, doubt) of a reply, each part cut at its signature: `top` the lines above the quote,
    `inside` the lines under the attribution that are not the quoted message (`earlier` holds the bodies
    of the messages above this one, oldest first), `doubt` the first ">" line that is no part of the
    quote yet stands word for word in an earlier message (a trimmed quote, a quoted selection, a line
    the owner retyped): whose words it is cannot be told, so the reply is asked about. `ident` is the
    owner's address and display name."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    j, k, kind = quote_bounds(lines)
    top, inside, doubt = sig_cut(lines[:j], ident), [], None
    if kind in ("reply", "bare"):
        rest = lines[k:]
        refs = [squash_body(b) for b in earlier]
        # with no attribution nothing shows whom a ">" line quotes, so only the 【週結】 itself is set aside:
        # a line a teammate also wrote is the owner's or a quote of theirs, and is asked about (round 2)
        quote = quoted_lines(rest, refs if kind == "reply" else refs[:1])
        # a quoted line with nothing left once squashed (">" alone, "> -- " from a quoted signature) is no one's words
        inside = sig_cut([x for i, x in enumerate(rest)
                          if i not in quote and (squash(x) or not QUOTE_MARK.match(x))], ident)
        # a polite line ("> ok", "> 謝謝") is harmless read as the owner's and raises no doubt (the code review, round 2)
        doubt = next((x for x in inside if QUOTE_MARK.match(x) and not polite(unmarked(x), ident)
                      and any(squash(x) in r for r in refs)), None)
        if kind == "reply" and not quote and doubt is None:
            # an attribution, and nothing under it is any message above in the thread (a message the thread
            # read does not hold): its ">" lines cannot be told from the owner's, so the reply is asked about
            doubt = next((x for x in inside if QUOTE_MARK.match(x)), None)
    return "\n".join(top).strip(), "\n".join(inside).strip(), doubt


def reply_text(body, earlier=(), ident=()):
    """The owner's own text of a reply: the top, then the lines inside or under the quote."""
    top, inside, _ = reply_parts(body, earlier, ident)
    return (top + "\n\n" + inside).strip()


# ── the reply grammar ────────────────────────────────────────────────────────
# Strict on purpose: recording an approval the owner withheld is the one outcome worse than asking
# twice. A sentence (split at line breaks and at ，。；！) that carries 核准, 退回, a digit or a
# Chinese-numeral item (第三 · 兩項) must be exactly a run of 全部核准 · 全部退回 · 核准 <numbers> ·
# 退回 <numbers>, with at most a polite tail. Any other sentence is talk. A reply that approves
# anything is read only when all of its talk is polite (thanks, greetings, the owner's own name, a
# phone's "Sent from" line), and no reply with a question mark is read at all. A reply that only
# rejects may carry its reasons.
# SKB-179: the same grammar in English, in any case and mixed with the Chinese: approve all · approved
# all · all approved · approved (alone: the whole mail) · approve <numbers> · reject|decline <numbers>
# · reject all · all rejected · rejected (alone, SKB-180: every row, as strict as "approved"). Two runs may be joined by a comma, a full stop or "and" (approve all,
# reject 2), and
# numbers by "and" (approve 1 and 3). A bare "approve", like a bare 核准, names nothing and is asked
# about. On 13 Dec (2026-W50) the owner's "Approve all" was no answer to this grammar.
DIGITS = str.maketrans("０１２３４５６７８９　～－", "0123456789 ~-")
CLAUSE = re.compile(r"[\n，。；;！!？?]+")
QUESTION = re.compile(r"[？?]")
KEYWORD = re.compile(r"核准|退回|(?<![a-z])(?:approved?|reject(?:ed)?|declined?)(?![a-z])", re.I)
CN_NUM = re.compile(r"第\s*[一二三四五六七八九十兩]|[一二三四五六七八九十兩]\s*[項件號個]")
NUMS = r"第?\s*\d+(?:\s*(?:-|~|到|至)\s*\d+)?(?:\s*[項件號])?"     # never eats the space before the next number
NUM_SEP = r"(?:\s*(?:[,、和及與跟&]|and(?![a-z]))\s*|\s+)"
ALL_OK = r"全部\s*核准|approved?\s+all(?![a-z])|all\s+approved(?![a-z])"
ALL_NO = r"全部\s*退回|(?:reject(?:ed)?|declined?)\s+all(?![a-z])|all\s+(?:rejected|declined)(?![a-z])"
APPROVE_WORD = r"核准|approved?(?![a-z])"
REJECT_WORD = r"退回|reject(?:ed)?(?![a-z])|declined?(?![a-z])"
# one run: at most two joints before it (a comma, 、, &, a full stop or "and": "approve all, and reject
# 2"), then the run in group 1; group 2 is set on 全部核准 and its English forms, group 3 on 全部退回 and
# its, group 4 holds the keyword and group 5 the numbers, group 6 a bare "approved", group 7 a bare
# "rejected" (SKB-180)
SEG = re.compile(r"\s*(?:(?:[,、&.]|and(?![a-z]))\s*){0,2}((%s)|(%s)|(%s|%s)\s*(%s(?:%s%s)*)|(approved(?![a-z]))|(rejected(?![a-z])))"
                 % (ALL_OK, ALL_NO, APPROVE_WORD, REJECT_WORD, NUMS, NUM_SEP, NUMS), re.I)
APPROVES = re.compile(r"核准|approved?$", re.I)
POLITE = re.compile(r"^(?:謝謝|感謝|多謝|謝啦|謝囉|thanks|thank you|thx|ok|okay|好的|好|收到|了解|知道了|辛苦了|麻煩了"
                    r"|嗨|hi|hello|hey|吧|喔|囉|啦|唷"
                    r"|please|pls|cheers|many thanks|kind regards|best regards|regards|best"
                    # a phone's sign-off names an ASCII device; \w would also take Chinese words
                    r"|sent from my [A-Za-z][A-Za-z0-9]*|從我的\s*[A-Za-z][A-Za-z0-9]*\s*傳送|get outlook for [A-Za-z][A-Za-z0-9]*"
                    r"|[~.…,、:)\s])*$", re.I)
ONE = re.compile(r"(\d+)(?:\s*(?:-|~|到|至)\s*(\d+))?")


class Unreadable(Exception):
    pass


def name_tokens(name):
    """The owner's display name and its words: a sign-off is not talk."""
    name = (name or "").strip().strip('"')
    return tuple(sorted({t for t in [name] + name.split() if len(t) >= 2}, key=len, reverse=True))


def polite(s, names=()):
    for t in names:
        s = re.sub(re.escape(t), " ", s, flags=re.I)
    return bool(POLITE.match(s))


# SKB-118: Gmail sets an HTML signature above the quote with no "-- " line, and its plain text opens
# with the logo's `[image: <alt>]`. On 7 Nov the owner's 全部核准 came back as a question: the
# signature's tracking link (`…/?utm_source=…`) held the only "?".
SIG_IMAGE = re.compile(r"^\s*\[image:", re.I)
# a link's characters are ASCII, and its "?" is followed by more of them: `…/a?` and `…/a？` still ask
LINK = re.compile(r"<?(?:https?://|www\.)(?:[^\s<>?\u0080-\uffff]|\?(?=[^\s<>\u0080-\uffff]))+>?", re.I)


# SKB-180: an image the owner pasted is no signature. Gmail names a pasted image by its file
# (`[image: image.png]`, `[image: Screenshot … .png]`) and a signature's logo by its alt text.
IMAGE_ALT = re.compile(r"\s*\[image:\s*([^\]]*)", re.I)
IMAGE_FILE = re.compile(r"\.(?:png|jpe?g|gif|heic|heif|webp|bmp|tiff?)\s*$", re.I)


def owner_ident(addr, name):
    """What names the owner in a signature: the address and the display name, whole. A domain or a first
    name is not enough: a hedge under a pasted image that names either would be cut as a signature (the
    adversarial pass, round 1); a signature that names neither is read, and an approval beside it asked
    about."""
    return tuple(x for x in (addr, (name or "").strip().strip('"')) if x)


def sig_cut(lines, ident=()):
    """One part of a reply up to its signature: RFC 3676's "-- " line, or the owner's Gmail signature.
    That one opens with an `[image: <logo>]` line, and SKB-180 cuts at such a line only when it is not
    a pasted file, when no 核准, 退回 or English keyword comes after it, and when what comes after it
    names the owner (`ident`: the address or the display name); of several such lines, at the last,
    so a pasted image and the text under it stay above the signature and are read."""
    for i, line in enumerate(lines):
        if line == "-- ":
            lines = lines[:i]   # RFC 3676's signature line, exactly as Gmail writes it; a typed "--" is the owner's own text
            break
    cut = None
    for i, line in enumerate(lines):
        if not SIG_IMAGE.match(line):
            continue
        tail = "\n".join(lines[i:])
        if IMAGE_FILE.search(IMAGE_ALT.match(tail).group(1)) or KEYWORD.search(tail):
            continue
        if any(x and x.lower() in tail.lower() for x in ident):
            cut = i
    return lines if cut is None else lines[:cut]


def norm_reply(text, ident=(), cut=True):
    """The reply's own lines, its digits made ASCII and a line's ">" marks taken off (the owner typed
    them: `reply_text` has already set the quote aside). With `cut`, they end at the signature
    (`sig_cut`); `reply_text` has already cut each part of a reply at its own."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").translate(DIGITS).split("\n")
    if cut:
        lines = sig_cut(lines, ident)
    return "\n".join(QUOTE_MARK.sub("", x) for x in lines)


def asks(t):
    """A question mark outside a link. A link stays talk all the same."""
    return bool(QUESTION.search(LINK.sub(" ", t)))


def has_instruction(text, names=(), ident=None, cut=True):
    """Thanks and greetings alone are no answer; anything else is read, and asked about once if it
    cannot be read."""
    t = norm_reply(text, names[:1] if ident is None else ident, cut)
    return asks(t) or any(c.strip() and not polite(c.strip(), names) for c in CLAUSE.split(t))


def parse_reply(text, count, names=(), ident=None, cut=True, bare_ok=True):
    """The owner's reply -> (approve, reject) as sorted lists of row numbers, or Unreadable with the
    reason in zh-TW. `ident` (the owner's address and name; by default the longest of `names`) finds
    the signature; `cut=False` for text `reply_text` has already cut. `bare_ok=False` when the reply
    has lines inside or under the quote: a bare "approved" or "rejected" there sits under one row and
    must never decide every row."""
    t = norm_reply(text, names[:1] if ident is None else ident, cut)
    if asks(t):
        raise Unreadable("回覆裡有問句，我分不出這是決定還是問題")
    approve, reject, all_ok, all_no, said, talk = set(), set(), False, False, False, None
    bare = bare_no = False  # a bare "approved" or "rejected": the whole mail, only when the reply says nothing else
    for clause in CLAUSE.split(t):
        c = clause.strip()
        if not c:
            continue
        if not (KEYWORD.search(c) or re.search(r"\d", c) or CN_NUM.search(c)):
            if talk is None and not polite(c, names):
                talk = c
            continue
        pos = 0
        while True:
            m = SEG.match(c, pos)
            if not m:
                break
            if m.group(6):
                bare = True
            elif m.group(7):
                bare_no = True
            elif m.group(2):
                all_ok = True
            elif m.group(3):
                all_no = True
            else:
                nums = set()
                for a, b in ONE.findall(m.group(5)):
                    lo, hi = int(a), int(b or a)
                    if hi < lo or hi - lo > MAX_ROWS:
                        raise Unreadable("「%s」的範圍看不懂" % m.group(1).strip())
                    nums.update(range(lo, hi + 1))
                bad = sorted(x for x in nums if not 1 <= x <= count)
                if bad:
                    raise Unreadable("編號 %s 不存在（這次只有 1–%d）" % ("、".join(map(str, bad)), count))
                (approve if APPROVES.match(m.group(4)) else reject).update(nums)
            pos = m.end()
        if pos == 0 or not polite(c[pos:], names):
            raise Unreadable("「%s」這句看不懂" % clip(c, 30))
        said = True
    if not said:
        raise Unreadable("回覆裡沒有「核准」或「退回」（英文寫 approve 或 reject 也可以）")
    if (bare or bare_no) and not bare_ok:
        raise Unreadable("「approved」或「rejected」只有整封回覆只寫這個字時才代表全部；寫在引用的原信裡或旁邊有其他字時，請寫編號")
    if bare and (approve or reject or all_no):
        # "Approve 1 and 3. Approved." confirms 1 and 3; it never approves the rows it left out
        raise Unreadable("「approved」單獨一句才代表全部核准，和編號寫在一起時我分不出要核准哪幾件")
    if bare_no and (approve or reject or all_ok or bare):
        raise Unreadable("「rejected」單獨一句才代表全部退回，和編號或核准寫在一起時我分不出要退回哪幾件")
    if bare_no and talk is not None:
        # SKB-180: as strict as "approved"; a numbered rejection may carry its reasons, a bare one not
        raise Unreadable("「rejected」只有整封回覆只寫這個字時才代表全部退回，還寫了「%s」" % clip(talk, 20))
    all_ok = all_ok or bare
    all_no = all_no or bare_no
    if talk is not None and (approve or all_ok):
        raise Unreadable("除了核准和退回，還寫了「%s」，我不確定是不是有幾件要先排除" % clip(talk, 20))
    if all_ok and all_no:
        raise Unreadable("同時寫了「全部核准」和「全部退回」")
    both = sorted(approve & reject)
    if both:
        raise Unreadable("編號 %s 同時被核准又被退回" % "、".join(map(str, both)))
    every = set(range(1, count + 1))
    if all_ok:
        approve = every - reject
    if all_no:
        reject = every - approve
    return sorted(approve), sorted(reject)


# ── what apply writes in the thread ──────────────────────────────────────────
def restate_body(reason, count):
    return ("%s 這封回覆我讀不懂：%s。\n\n請再回覆一次，只寫核准、退回和編號，例如%s；英文也可以，例如%s。"
            "編號是 1–%d，沒寫到的編號不會套用。" % (MARKER, reason, GRAMMAR, GRAMMAR_EN, count))


def confirm_body(ok, no, pending, when, live=False):
    j = lambda xs: "、".join(map(str, xs)) or "無"  # noqa: E731
    said = "你 %d/%d %02d:%02d 的回覆" % (when.month, when.day, when.hour, when.minute) if when else "你的回覆"
    how = "核准的現在寫進總表，有人手改過的格子會跳過" if live else "試行中，不會寫進總表"
    return ("%s%s（%s）：\n核准：%s\n退回：%s\n沒寫到、這次不套用：%s\n\n"
            "之後的回覆不會再改這週的紀錄。" % (CONFIRM_HEAD, said, how, j(ok), j(no), j(pending)))


def draft_body():
    return ("%s 這封信下面有一份回覆草稿還沒寄出。草稿寄出或刪掉之前，我不會記下任何決定；"
            "週日晚上 10 點（台北時間）前處理都來得及。" % MARKER)


def reply_call(run, tid, subject, body, msgs, target):
    """A plain-text message in the thread, answering `target`, sent as the running account to the owner
    (one address, unless the config names an `owner_account`, SKB-170). When that message printed no
    Message-ID, it answers the newest earlier one that did, so Gmail keeps it in the thread."""
    ids = [m["msgid"] for m in msgs if m["msgid"] and m["n"] <= target["n"]]
    args = {"user_google_email": run["account"], "to": owner_of(run),
            "subject": subject if subject.startswith("Re: ") else "Re: " + subject,
            "body": body, "body_format": "plain", "thread_id": tid, "include_signature": False}
    if ids:
        args.update(in_reply_to=target["msgid"] or ids[-1], references=" ".join(ids))
    return {"tool": "mcp__google-workspace__send_gmail_message", "args": args}


# ── sent and apply ───────────────────────────────────────────────────────────
def thread_state_path(week):
    return state_file(week, "approval.json")


def self_copy(to, account):
    """The owner's own address when `to` leaves it out, else "" (SKB-159). Gmail files a mail you send
    to a group you are in under Sent only, so the 【週結】 the owner sent to the team address never
    reached the owner's own inbox; a bcc to the owner does. It is the same message, so Sent still holds
    one. `account` is the owner's address (`owner_of`), never a separate account that only runs the
    loop (SKB-170): the owner is the one who must answer this mail, list member or not."""
    acct = (account or "").strip()
    named = [addr.strip().lower() for _, addr in getaddresses([to or ""])]
    return "" if not acct or acct.lower() in named else acct


def sent_query(week, days):
    """The week's 【週結】 in Sent. project-manager's 【排程沒跑完】 notice can name 週結信 in its subject and
    carries the ISO week in its body, so it is left out (SKB-091 review, 10-31)."""
    return 'in:sent subject:週結 -subject:排程沒跑完 "%s" newer_than:%dd' % (week, days)


def refusal_path(week, n):
    return state_file(week, "note-refused-%s.json" % n)


def note_refusal(run, n, cell, expect, line):
    """Why notes_append.py refused this 備註 line in an earlier look of the week, while the cell still
    holds what it held then. A formula, a number or an emoji refuses every time, so the line is skipped
    and named instead of being tried again each look (SKB-091 review, 10-31)."""
    try:
        m = json.load(open(refusal_path(run["week"], n), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(m, dict) or (m.get("cell"), m.get("expect"), m.get("line")) != (cell, expect, line):
        return None
    return str(m.get("why") or "refused")


def p_sent(d):
    """Run after the Ledger write, on the saved `sent_search` result. Three answers:
    {"found": false} -> the mail is not in Sent: send it, repeat the search (same save path), run
    `sent` again; {"calls": [...]} -> fetch that thread and run `sent` again; {"found": true} -> the
    mail in Sent is exactly the mail `check` wrote, under our subject, and its thread is recorded.
    "Send" is said once per run, and not again within 40 minutes of any attempt's send unless that
    send is known to have failed (`sent --send-failed`)."""
    run = L.load_run(d)
    if not run.get("subject"):
        raise L.Refuse(2, "nothing to mail in this run")
    sp, tp = os.path.join(d, "sent-search.txt"), os.path.join(d, "sent-thread.txt")
    if os.path.exists(tp) and os.path.getmtime(tp) >= os.path.getmtime(sp):
        text, _ = load_thread(tp)
        tid, subject, msgs = parse_thread(text)
        if subject != run["subject"]:
            raise L.Refuse(3, "the newest 週結 thread is %r, not this run's %r" % (subject, run["subject"]))
        got = " ".join(msgs[0]["body"].split())
        if got != run["mail_flat"]:
            gone = missing_rows(got, run["row_keys"])
            raise L.Refuse(6, "the approval mail in Sent is not the mail `check` wrote (%s); it went out wrong"
                           % ("rows missing: " + "、".join(gone) if gone else "a value differs"))
        rec = {"week": run["week"], "thread_id": tid, "subject": subject, "rows": run["rows"],
               "mail_sha": sha(got), "rows_sha": run["rows_sha"], "mode": run["mode"],
               "sent_at": L.stamp(msgs[0]["date"]) if msgs[0]["date"] else ""}
        p = thread_state_path(run["week"])
        write_state(p, json.dumps(rec, ensure_ascii=False))
        return {"found": True, "delivered": "approval-mail;%d-rows;thread-%s" % (run["rows"], tid), "recorded": p}
    ids = search_ids(L.load_result(sp), run["sent_query"])
    if len(ids) > 1:
        raise L.Refuse(3, "%d approval mails for %s are in Sent; record by hand, in %s, the thread the owner "
                          "answers — this run writes nothing" % (len(ids), run["week"], thread_state_path(run["week"])))
    if not ids:
        if run.get("send_instructed"):
            raise L.Refuse(6, "the approval mail was sent but is not in Sent yet; stop here — the next attempt "
                              "looks again")
        mark = state_file(run["week"], "approval-send")
        if os.path.exists(mark) and time.time() - os.path.getmtime(mark) < RESEND_AFTER:
            raise L.Refuse(6, "an earlier attempt sent the approval mail %d minutes ago and Sent does not show it "
                              "yet; it is not sent again so soon" % ((time.time() - os.path.getmtime(mark)) // 60))
        write_state(mark, L.stamp(L.parse_now(None)))
        run["send_instructed"] = True
        L.save_run(run)
        return {"found": False}
    return {"found": None, "calls": [L.call("get_gmail_thread_content",
                                            {"user_google_email": run["account"], "thread_id": ids[0]}, tp)]}


def p_send_failed(d):
    """The send `sent` asked for returned an error: nothing went out, so a later attempt may send."""
    run = L.load_run(d)
    if not run.get("send_instructed"):
        raise L.Refuse(2, "this run was not told to send")
    mark = state_file(run["week"], "approval-send")
    if os.path.exists(mark):
        os.remove(mark)
    run["send_instructed"] = False
    L.save_run(run)
    return {"cleared": True}


def a_start(week, config=None, now=None, base=None):
    cfg = L.load_config(config)
    mode = apply_mode(raw_config(config))
    run = new_run(cfg, week, "apply", now, base)
    run["mode"] = mode
    r = run["weeks_row"]
    calls = [L.read_call(run, cfg["ledger"], WEEKS_READ % (r, r), "wr"),
             L.read_call(run, cfg["ledger"], block_range("Proposals", run["k"])[2], "pp"),
             L.read_call(run, cfg["ledger"], block_range("Decisions", run["k"])[2], "dc")]
    calls += [L.read_call(run, cfg["ledger"], rng, name) for name, rng in harvest_pages(run["k"])]
    rec_path = thread_state_path(week)
    if os.path.exists(rec_path):
        rec = json.load(open(rec_path, encoding="utf-8"))
        run.update(thread_id=rec["thread_id"], mail_sha=rec.get("mail_sha"), rows_sha=rec.get("rows_sha"))
        if rec.get("mode") != "live":
            # the mail told the team what approving does this week: a week proposed in shadow is applied
            # in shadow, whatever apply_mode says now (SKB-091 review, 10-31). Without a record the mail
            # is rendered again in the current mode, so a mode that changed makes it differ
            run["mode"] = "shadow"
        calls.append(L.call("get_gmail_thread_content", {"user_google_email": cfg["account"], "thread_id": rec["thread_id"],
                                                         "include_analysis": True},
                            os.path.join(run["dir"], "thread.txt")))
    else:
        run["search_query"] = sent_query(week, 5)
        calls.append(L.call("search_gmail_messages", {"user_google_email": cfg["account"], "page_size": 5,
                                                      "query": run["search_query"]},
                            os.path.join(run["dir"], "search.txt")))
    L.save_run(run)
    return {"dir": run["dir"], "week": week, "mode": run["mode"], "calls": calls}


def a_thread(d):
    run = L.load_run(d)
    ids = search_ids(L.load_result(os.path.join(d, "search.txt")), run["search_query"])
    if len(ids) > 1:
        raise L.Refuse(3, "%d 週結 threads for %s; record by hand, in %s, the thread the owner answers — "
                          "this run writes nothing" % (len(ids), run["week"], thread_state_path(run["week"])))
    if not ids:
        return {"found": False}
    run["thread_id"] = ids[0]
    L.save_run(run)
    return {"found": True, "calls": [L.call("get_gmail_thread_content",
                                            {"user_google_email": run["account"], "thread_id": ids[0],
                                             "include_analysis": True},
                                            os.path.join(d, "thread.txt"))]}


def reply_key(m):
    if m["msgid"]:
        return m["msgid"]
    return "n%d:%s" % (m["n"], sha(m["body"])[:12])


def confirmed_lists(body):
    """(approved, rejected) as our own confirmation states them."""
    got = []
    for label in ("核准", "退回"):
        m = re.search(r"^%s：(.*)$" % label, body, re.M)
        got.append([] if not m or m.group(1).strip() == "無" else [int(x) for x in m.group(1).split("、")])
    return got


def draft_wait(run, tid, subject, msgs, now):
    """A reply draft is open in the thread. Drafts print like sent mail, so nothing is read until it is
    sent or deleted; one still open two hours after it was first seen gets one note in the thread."""
    seen = state_file(run["week"], "draft-seen")
    t = L.parse_now(now)
    if not os.path.exists(seen):
        write_state(seen, L.stamp(t))
        return {"status": "waiting", "delivered": "draft-open"}
    first = L.parse_now(open(seen, encoding="utf-8").read().strip())
    if (t - first).total_seconds() >= DRAFT_NOTE_AFTER and not os.path.exists(state_file(run["week"], "draft-noted")):
        run["pending_send"] = {"kind": "draft-note"}
        L.save_run(run)
        return {"status": "waiting", "delivered": "draft-open;noted",
                "send": reply_call(run, tid, subject, draft_body(), msgs, msgs[0])}
    return {"status": "waiting", "delivered": "draft-open"}


def a_sent(d):
    """After a restate request or a draft note from `apply-decide` went through: remember it, so the
    next look does not send it again. Nothing is remembered for a send that failed."""
    run = L.load_run(d)
    p = run.get("pending_send")
    if not p:
        raise L.Refuse(2, "this run has no restate request or draft note waiting to be recorded")
    if p["kind"] == "restate":
        asked = state_file(run["week"], "restated.json")
        write_state(asked, json.dumps(read_list(asked) + [p["key"]], ensure_ascii=False))
    else:
        write_state(state_file(run["week"], "draft-noted"), L.stamp(L.parse_now(None)))
    run["pending_send"] = None
    L.save_run(run)
    return {"recorded": p["kind"]}


def updates_write(d, rows=()):
    # shadow applies nothing, so its Updates block is empty; writing the block stamps Weeks Q
    return {"tab": "Updates", "rows_path": write_rows(os.path.join(d, "decided-updates.json"), list(rows))}


def live_start(run, rows, approved_at):
    """Hand the approved rows to the live write: first the tracker's size."""
    run["live"] = {"rows": [list(c) for c in rows], "approved_at": approved_at}
    L.save_run(run)
    return [L.info_call(run, run["tracker"], "lti")]


def live_pages(d):
    run = L.load_run(d)
    if not run.get("live"):
        raise L.Refuse(2, "nothing to write: apply-decide has not handed this run the approved rows")
    ti = L.parse_info(L.load_result(os.path.join(d, "lti.txt")), run["tracker"])
    if run["tab"] not in ti:
        raise L.Refuse(4, "the tracker has no tab %r" % run["tab"])
    grid_rows, grid_cols = ti[run["tab"]]
    if grid_cols < 13:
        raise L.Refuse(4, "tracker tab is only %d columns wide" % grid_cols)
    pages = L.tracker_pages(run["tab"], grid_rows)
    run.update(pages=pages, grid=[grid_rows, grid_cols])
    L.save_run(run)
    return {"calls": [L.read_call(run, run["tracker"], rng, "lt%d" % (i + 1)) for i, (_, _, rng) in enumerate(pages)]}


def same(a, b):
    a, b = (a or "").strip(), (b or "").strip()
    return (L.norm_date(a) or a) == (L.norm_date(b) or b)


def with_line(text, line):
    return text + "\n" + line if text else line


def live_plan(d):
    """Each approved row against the tracker as it is now. A cell that no longer holds the value the
    proposal was made on was edited by hand: it is skipped, never overwritten. A cell that already
    holds the new value was written by an earlier attempt: it is only read back."""
    run = L.load_run(d)
    if not run.get("live") or "grid" not in run:
        raise L.Refuse(2, "run `live-pages` first")
    by_row = {r: L.pad(c, 13) for r, c in L.read_tracker(run, "lt").items()}
    if [c.strip() for c in by_row.get(1, [])] != L.TRACKER_HEADER:
        raise L.Refuse(4, "tracker header changed: %r" % (by_row.get(1),))
    where, last = {}, 1
    for r, c in by_row.items():
        if any(x.strip() for x in c):
            last = max(last, r)
        if r >= 2 and c[0].strip():
            where.setdefault(c[0].strip(), []).append(r)
    names = {re.sub(r"\s+", "", c[3]).lower() for r, c in by_row.items() if r >= 2 and c[3].strip()}
    q = lambda a: "%s!%s" % (L.quote_tab(run["tab"]), a)  # noqa: E731
    changes, skipped, nxt = [], [], last + 1
    work = {}      # each row as it will read once every change planned on it has landed
    closing = {c[3]: c[7].split(SEP, 1)[0] for c in run["live"]["rows"] if c[5] == "狀態"}

    def skip(c, why):
        skipped.append({"n": c[2], "#": c[3], "欄位": c[5], "why": why})

    for c in run["live"]["rows"]:
        num, name, field, cur, new = c[3], c[4], c[5], c[6], c[7]
        ch = {"n": c[2], "#": num, "欄位": field, "cells": c, "writes": [], "note": None}
        if field == NEW:
            section, owner = new.split(SEP, 1)
            hit = where.get(num, [])
            if hit:
                if len(hit) == 1 and by_row[hit[0]][3].strip() == name:
                    changes.append(dict(ch, row=hit[0], already=True,
                                        want=list(by_row[hit[0]][:4]), cols="A:D"))
                else:
                    skip(c, "#%s was taken since the proposal" % num)
                continue
            if re.sub(r"\s+", "", name).lower() in names:
                skip(c, "an item named %r was added by hand since the proposal" % name)
                continue
            majors = {x[1].strip() for r, x in by_row.items() if r >= 2 and x[2].strip() == section}
            if len(majors) != 1:
                skip(c, "section %r is no longer in the tracker" % section)
                continue
            values = [num, majors.pop(), section, name, "", "", "", owner, "", "", "", "未開始", ""]
            ch.update(row=nxt, want=values, cols="A:M",
                      writes=[{"range": q("A%d:M%d" % (nxt, nxt)), "values": [values], "how": "RAW"}])
            changes.append(ch)
            nxt += 1
            continue
        hit = where.get(num, [])
        if len(hit) != 1:
            skip(c, "#%s is %s in the tracker now" % (num, "not" if not hit else "twice"))
            continue
        r, row = hit[0], by_row[hit[0]]
        col, i, how = COLS[field]
        state, line = (new.split(SEP, 1) + [""])[:2] if field == "狀態" else (new, "")
        if field == "備註":
            line = note_line(cur, new)
            done = row[12].strip() == with_line(cur, line).strip()
        elif line:                                     # 放棄: 狀態, and a line under 備註
            done = row[11].strip() == state and line.strip() in [x.strip() for x in row[12].split("\n")]
        else:
            done = same(row[i], state)
        if done:
            work.setdefault(r, list(row))
            changes.append(dict(ch, row=r, already=True, cols="A:M"))
            continue
        # a 放棄 whose 狀態 an earlier look wrote, and not its line: only the line is left to add
        landed = field == "狀態" and bool(line) and row[11].strip() == state
        if not landed and not same(row[i], cur):
            skip(c, "edited by hand since the proposal: %s is %r now, the proposal was made on %r" % (field, row[i], cur))
            continue
        if field != "狀態" and row[11].strip() in TERMINAL and closing.get(num) != row[11].strip():
            # closed by hand since the proposal; a close this week's own approved 狀態 made is not that
            skip(c, "#%s was closed (%s) since the proposal" % (num, row[11].strip()))
            continue
        # two approved changes on one row (狀態 and a 備註 line): the second builds on the first
        want = work.setdefault(r, list(row))
        why = note_refusal(run, c[2], "M%d" % r, want[12], line) if line else None
        if why and field == "備註":
            skip(c, "notes_append.py could not add the 備註 line (%s): add it by hand" % why)
            continue
        if field != "備註" and not landed:
            want[i] = state
            ch["writes"].append({"range": q("%s%d" % (col, r)), "values": [[state]], "how": how})
        if why:                                        # 放棄: its 狀態 is applied and recorded alone
            skip(c, "notes_append.py could not add the 備註 line (%s): add it by hand" % why)
            ch["recorded"] = state
        elif line:
            expect, want[12] = want[12], with_line(want[12], line)
            job = os.path.join(d, "note-%s.json" % c[2])
            json.dump({"spreadsheet_id": run["tracker"], "tab": run["tab"], "cell": "M%d" % r, "expect": expect,
                       "line": line, "account": run["account"], "config": run.get("path"),
                       "refused_path": refusal_path(run["week"], c[2])},
                      open(job, "w", encoding="utf-8"), ensure_ascii=False)
            ch["note"] = "python3 %s --job %s" % (shlex.quote(NOTES_SCRIPT), shlex.quote(job))
        changes.append(dict(ch, row=r, cols="A:M"))
    for ch in changes:
        if ch["cols"] == "A:M" and ch["row"] in work:
            ch["want"] = list(work[ch["row"]])
    grow = (nxt - 1) - run["grid"][0]
    resize = (L.call("resize_sheet_dimensions", {"user_google_email": run["account"], "spreadsheet_id": run["tracker"],
                                                 "sheet_name": run["tab"], "insert_rows": grow}) if grow > 0 else None)
    writes = [L.call("modify_sheet_values", {"user_google_email": run["account"], "spreadsheet_id": run["tracker"],
                                             "range_name": w["range"], "value_input_option": w["how"],
                                             "values": w["values"]})
              for ch in changes for w in ch["writes"]]
    rows_read = sorted({ch["row"] for ch in changes})
    run["live"].update(changes=changes, skipped=skipped, planned=True)
    L.save_run(run)
    return {"resize": resize, "writes": writes, "notes": [ch["note"] for ch in changes if ch["note"]],
            "skipped": skipped,
            "then": [L.read_call(run, run["tracker"], q("A%d:M%d" % (r, r)), "rb-%d" % r) for r in rows_read]}


def live_check(d, now=None):
    """Every planned cell read back. Any difference stops here: nothing is recorded as applied, and the
    next look plans again from what is in the tracker then."""
    run = L.load_run(d)
    live = run.get("live") or {}
    if not live.get("planned"):
        raise L.Refuse(2, "run `live-plan` first")
    problems, rows, at = [], [], L.stamp(L.parse_now(now))
    for ch in live["changes"]:
        r = ch["row"]
        rng = "%s!A%d:M%d" % (L.quote_tab(run["tab"]), r, r)
        got = (L.parse_values(L.load_result(os.path.join(d, "rb-%d.txt" % r)), run["tracker"], rng) or [[]])[0]
        got = L.pad(got, 13)
        want = L.pad(ch["want"], 13)
        n = 4 if ch["cols"] == "A:D" else 13
        bad = [L.TRACKER_HEADER[i] for i in range(n)
               if not (same(got[i], want[i]) if i in (9, 10) else got[i].strip() == str(want[i]).strip())]
        if bad:
            problems.append("#%s row %d: %s read back differently" % (ch["#"], r, "、".join(bad)))
            continue
        c = ch["cells"]
        rows.append([run["week"], at, run["cycle"], c[3], c[4], c[5], c[6], ch.get("recorded") or c[7], c[8], c[9],
                     c[10], c[1], c[13] or
                     live.get("approved_at", ""), c[2]])
    skipped = live.get("skipped", [])
    if problems:
        return {"status": "failed", "problems": problems,
                "delivered": "live;read-back-differs;%d-cells" % len(problems)}
    return {"status": "ok", "skipped": skipped,
            "delivered": "live;%d-applied;%d-skipped" % (len(rows), len(skipped)),
            "write": [updates_write(d, rows)]}


def stamp_decided(run, key, ok, no, now):
    """Tells the schedule that the owner's reply is read and decided (SKB-118): from here nothing about
    the reply waits on the owner, and a run that fails after it is a failure, not a wait. The runner
    rewrites `<week>.apply.waiting` at every look that waits, so a later wait outranks this stamp."""
    write_state(state_file(run["week"], "apply.decided"), "%s reply=%s approved=%s rejected=%s\n" % (
        L.stamp(L.parse_now(now)), key, ",".join(map(str, ok)), ",".join(map(str, no))))


def a_decide(d, now=None):
    run = L.load_run(d)
    live = run["mode"] == "live"
    look = run.get("look", 1)
    sfx = "" if look == 1 else "-%d" % look
    w = weeks_cells(run)
    r = run["weeks_row"]
    # Weeks Q is written last, and only once the confirmation is in the thread: it means "final"
    if w["applied"] == "ok":
        return {"status": "ok", "delivered": "already-applied;Weeks!Q%d" % r}
    if w["proposals"] != "ok":
        # propose has not recorded this week (it failed, or has yet to be caught up). Waiting, not ok:
        # an ok here stamped apply done, so a 【週結】 caught up later in the weekend was never applied
        # (SKB-091 review, 10-31; it happened in W43). The runner looks again in two hours.
        return {"status": "waiting", "delivered": "nothing-proposed-yet"}
    rows = [c for _, c in read_block(run, "Proposals", "pp")]
    if not rows:
        return {"status": "ok", "delivered": "no-proposals", "write": [updates_write(d)]}
    count = len(rows)
    tp = os.path.join(d, "thread%s.txt" % sfx)
    if not os.path.exists(tp):
        if look > 1:
            raise L.Refuse(3, "missing saved result: %s" % tp)
        # propose records its rows (Weeks O = ok) before it sends, so a propose that failed at the send,
        # or gave up, leaves rows and no mail. Waiting, not failed: three failures here gave apply up for
        # the week, and a 【週結】 caught up later in the weekend was never read (SKB-091 review round 2,
        # 10-31). The runner looks again in two hours; propose's own missed-beat notice names the cause.
        return {"status": "waiting", "delivered": "approval-mail-not-sent-yet"}
    text, analysis = load_thread(tp)
    tid, subject, msgs = parse_thread(text)
    if tid != run.get("thread_id"):
        raise L.Refuse(3, "the saved thread is %s, not the %s this run asked for" % (tid, run.get("thread_id")))
    want = subject_for(run["week"], count)
    if subject != want:
        raise L.Refuse(3, "the thread is %r, expected %r" % (subject, want))
    # the owner decides on the mail they read, and it must be the mail these Ledger rows made
    sent_flat = " ".join(msgs[0]["body"].split())
    if run.get("mail_sha") and run.get("rows_sha"):
        if sha(sent_flat) != run["mail_sha"]:
            return {"status": "failed", "delivered": "approval-mail-differs;not-the-mail-sent"}
        if rows_sha(rows) != run["rows_sha"]:
            return {"status": "failed", "delivered": "proposals-changed;Proposals-block-edited-after-the-mail"}
    else:
        run["evidence"] = {x["ref"]: x for x in evidence_rows(run)}
        if sent_flat != flat_text(render_mail(run, rows)):
            gone = missing_rows(sent_flat, [(c[2], c[3]) for c in rows])
            return {"status": "failed", "delivered": "approval-mail-differs;" + (",".join(gone) or "values")}
    if analysis is None:
        raise L.Refuse(3, "the thread was saved without its analysis; fetch it with include_analysis as printed")
    owner, account = owner_of(run).lower(), run["account"].lower()
    replies, restates, confirms = [], [], []
    for idx, m in enumerate(msgs[1:], 1):           # thread order, never the Date header's order
        # the 【週結】 goes to the whole team, so anyone may write in the thread. Two voices speak here
        # and no other: the running account, in this run's own marker messages, and the owner, in
        # replies. They are one address unless the config names an `owner_account` (SKB-170). When they
        # are two, neither speaks for the other: a marker message in the owner's name is not this
        # run's, and the running account's own words are no reply.
        body = strip_quote(m["body"])
        if body.startswith(MARKER):
            if m["from"] != account:
                continue
            if body.startswith(CONFIRM_HEAD):
                confirms.append(body)
            elif body.startswith(RESTATE_HEAD):
                restates.append(m["n"])
        elif m["from"] == owner:
            # SKB-180: the owner's own lines, inside the quote too, never the quoted mail's
            top, inside, doubt = reply_parts(m["body"], [x["body"] for x in msgs[:idx]], owner_ident(m["from"], m["name"]))
            replies.append((m, ((top + "\n\n" + inside).strip(), inside, doubt)))
    if confirms:
        # final: the confirmation went out, and only the Updates write after it is missing
        ok, no = confirmed_lists(confirms[-1])
        if ([int(c[2]) for c in rows if c[12] == "核准"], [int(c[2]) for c in rows if c[12] == "退回"]) != (ok, no):
            return {"status": "failed", "delivered": "confirmation-disagrees-with-the-Proposals-block"}
        stamp_decided(run, "confirmed", ok, no, now)
        if live:
            # confirmed in an earlier look: the write is what is left (cells already written read back)
            return {"status": "live", "delivered": "confirmed;writing",
                    "then": live_start(run, [c for c in rows if c[12] == "核准"], "")}
        return {"status": "ok", "delivered": "confirmed;recording-applied", "write": [updates_write(d)]}
    if look > 1:
        written = [c for _, c in read_block(run, "Proposals", "pp" + sfx)]
        if [list(c[12:15]) for c in written] != run.get("decided_cells"):
            raise L.Refuse(6, "the Proposals block does not hold the decision just made; write it first")
    if int(analysis.get("excluded_drafts") or 0) > 0:
        return draft_wait(run, tid, subject, msgs, now)
    try:
        os.remove(state_file(run["week"], "draft-seen"))
    except OSError:
        pass
    instr = [(m, t) for m, t in replies if t[2] or has_instruction(t[0], name_tokens(m["name"]), cut=False)]
    if not instr:
        if look > 1:
            raise L.Refuse(6, "the reply that was decided is no longer in the thread")
        return {"status": "waiting", "delivered": "no-reply-yet"}
    m, (body, inside, doubt) = instr[-1]
    key = reply_key(m)
    if (restates and max(restates) > m["n"]) or key in read_list(state_file(run["week"], "restated.json")):
        return {"status": "waiting", "delivered": "asked-to-restate"}
    try:
        if doubt:
            raise Unreadable("引用的原信裡有一行「%s」，我分不出是你寫的還是原信的" % clip(unmarked(doubt), 20))
        ok, no = parse_reply(body, count, name_tokens(m["name"]), cut=False, bare_ok=not inside)
    except Unreadable as e:
        run["pending_send"] = {"kind": "restate", "key": key}
        L.save_run(run)
        return {"status": "waiting", "delivered": "reply-unreadable",
                "send": reply_call(run, tid, subject, restate_body(str(e), count), msgs, m)}
    pending = [n for n in range(1, count + 1) if n not in ok and n not in no]
    delivered = "%s;%d-approved;%d-rejected;%d-pending" % (run["mode"], len(ok), len(no), len(pending))
    decision = {"reply": key, "approved": ok, "rejected": no}
    if look > 1 and run.get("decided") == decision:
        out = {"status": "confirm", "mode": run["mode"], "approved": ok, "rejected": no, "pending": pending,
               "delivered": delivered,
               "send": reply_call(run, tid, subject, confirm_body(ok, no, pending, m["date"], live), msgs, m)}
        if live:
            # the confirmation first; once it is sent, the write (the next look reads it in the thread)
            out["then"] = live_start(run, [c for c in rows if int(c[2]) in ok], L.stamp(m["date"] or L.parse_now(now)))
        else:
            out["write"] = [updates_write(d)]
        return out
    if look >= MAX_LOOKS:
        raise L.Refuse(6, "the owner replied again while apply was writing; the next look decides")
    at = L.stamp(m["date"] or L.parse_now(now))
    out = []
    for c in rows:
        c = list(c)
        n = int(c[2])
        c[12] = "核准" if n in ok else ("退回" if n in no else "未回覆")
        c[13] = at if n in ok or n in no else ""
        c[14] = {"核准": "to-apply" if live else "would-apply", "退回": "退回", "未回覆": "未回覆"}[c[12]]
        out.append(c)
    nsfx = "-%d" % (look + 1)
    run.update(look=look + 1, decided=decision, decided_cells=[c[12:15] for c in out])
    L.save_run(run)
    stamp_decided(run, key, ok, no, now)
    return {"status": "recheck", "mode": run["mode"], "approved": ok, "rejected": no, "pending": pending,
            "delivered": delivered,
            "write": [{"tab": "Proposals", "rows_path": write_rows(os.path.join(d, "decided-proposals.json"), out)}],
            "then": [L.read_call(run, run["ledger"], block_range("Proposals", run["k"])[2], "pp" + nsfx),
                     L.call("get_gmail_thread_content", {"user_google_email": run["account"], "thread_id": tid,
                                                         "include_analysis": True},
                            os.path.join(d, "thread%s.txt" % nsfx))]}


# ── CLI ──────────────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--mutate", action="store_true")
    ap.add_argument("cmd", nargs="?", choices=["start", "pages", "context", "check", "sent", "apply-start",
                                                "apply-thread", "apply-decide", "apply-sent", "live-pages",
                                                "live-plan", "live-check", "parse"])
    ap.add_argument("--week")
    ap.add_argument("--config")
    ap.add_argument("--dir")
    ap.add_argument("--input")
    ap.add_argument("--now")
    ap.add_argument("--text")
    ap.add_argument("--count", type=int)
    ap.add_argument("--send-failed", action="store_true", help="with `sent`: the send it asked for returned an error")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.mutate:
        return mutate()
    try:
        if a.cmd in ("start", "apply-start"):
            if not a.week:
                raise L.Refuse(2, "%s needs --week" % a.cmd)
            L.monday(a.week)
            L.emit((p_start if a.cmd == "start" else a_start)(a.week, a.config, a.now))
        elif a.cmd == "parse":
            try:
                ok, no = parse_reply(a.text or "", a.count or 0)
                L.emit({"approve": ok, "reject": no})
            except Unreadable as e:
                L.emit({"unreadable": str(e)})
        elif a.cmd:
            if not a.dir:
                raise L.Refuse(2, "%s needs --dir" % a.cmd)
            if a.cmd == "check":
                if not a.input:
                    raise L.Refuse(2, "check needs --input")
                L.emit(p_check(a.dir, a.input, a.now))
            elif a.cmd == "apply-decide":
                L.emit(a_decide(a.dir, a.now))
            elif a.cmd == "live-check":
                L.emit(live_check(a.dir, a.now))
            elif a.cmd == "sent" and a.send_failed:
                L.emit(p_send_failed(a.dir))
            else:
                L.emit({"pages": p_pages, "context": p_context, "sent": p_sent, "apply-thread": a_thread,
                        "apply-sent": a_sent, "live-pages": live_pages, "live-plan": live_plan}[a.cmd](a.dir))
        else:
            ap.print_help()
            return 2
    except L.Refuse as e:
        print("proposals.py: %s" % e, file=sys.stderr)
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
            fails.append("%s: did not refuse" % name)
        except L.Refuse as e:
            if e.code != code:
                fails.append("%s: refused with %d (%s), want %d" % (name, e.code, e, code))

    def reads(name, text, count, want, names=(), ident=None):
        try:
            check(name, parse_reply(text, count, names, ident), want)
        except Unreadable as e:
            fails.append("%s: unreadable (%s)" % (name, e))

    def unreadable(name, text, count, names=()):
        try:
            got = parse_reply(text, count, names)
            fails.append("%s: was read as %r" % (name, got))
        except Unreadable:
            pass

    def raises(fn, *args):
        """True when fn(*args) raises Unreadable."""
        try:
            fn(*args)
        except Unreadable:
            return True
        return False

    me = name_tokens("Peter Tu")
    # the grammar
    reads("全部核准", "全部核准", 3, ([1, 2, 3], []))
    reads("全部 核准", "全部 核准", 2, ([1, 2], []))
    reads("核准 1 3", "核准 1 3", 3, ([1, 3], []))
    reads("退回 2", "退回 2", 3, ([], [2]))
    reads("全部核准 退回 2", "全部核准 退回 2", 3, ([1, 3], [2]))
    reads("full-width digits and 、", "核准１、３", 3, ([1, 3], []))
    reads("an ASCII comma between numbers", "核准 1,3", 3, ([1, 3], []))
    reads("a range", "核准 1-3\n退回 4", 5, ([1, 2, 3], [4]))
    reads("greeting, thanks and the owner's name", "嗨\n全部核准，謝謝\n\nPeter", 2, ([1, 2], []), me)
    reads("a polite tail", "核准 1 3 謝謝", 3, ([1, 3], []))
    reads("a phone's sign-off", "全部核准\n\nSent from my iPhone", 2, ([1, 2], []))
    reads("a phone's sign-off in zh-TW", "全部核准\n\n從我的 iPhone 傳送", 2, ([1, 2], []))
    reads("a reason on a rejection", "退回 2，因為日期不對", 3, ([], [2]))
    reads("a hold on a rejection", "全部退回，先擱置", 3, ([], [1, 2, 3]))
    reads("全部退回 核准 1", "全部退回 核准 1", 3, ([1], [2, 3]))
    reads("核准第1項和第3項", "核准第1項和第3項", 3, ([1, 3], []))
    reads("the signature is cut", "全部核准\n-- \nPeter Tu\n0912 345 678", 2, ([1, 2], []))
    # SKB-118: the 7 Nov reply, in shape. Gmail set the HTML signature under the decision with no "-- "
    # line, and its tracking link held the only "?"
    sig = ("\n\n[image: Example Co]\n<https://example.com/?utm_source=email-signature&utm_medium=email>\n"
           "Founder · CEO\nPeter Tu\n+1 555 0100 <+15550100> | peter@example.com | example.com\n"
           "<https://example.com/?utm_source=email-signature&utm_medium=email>\nMaking things work.\n"
           "[image: LinkedIn] <https://www.linkedin.com/in/example/>   [image:\nInstagram] <https://www.instagram.com/example/>")
    reads("a Gmail signature under the decision (7 Nov)", "全部核准" + sig, 1, ([1], []), me)
    reads("a Gmail signature, CRLF", ("核准 1 3" + sig).replace("\n", "\r\n"), 3, ([1, 3], []), me)
    reads("CRLF: the -- line still cuts", "全部核准\r\n-- \r\nPeter Tu\r\n0912 345 678", 2, ([1, 2], []))
    unreadable("an image between two instructions cuts nothing", "核准 1\n[image: screenshot.png]\n退回 2", 3, me)
    unreadable("a decision under an image is not lost", "[image: logo]\n全部核准", 3, me)
    unreadable("a question above a Gmail signature", "核准 1？" + sig, 3, me)
    try:
        parse_reply("全部核准\n\nPeter Tu\n<https://example.com/?utm_source=x>", 2, me)
        fails.append("a text signature with a link: was read")
    except Unreadable as e:
        check("a link's ? is no question: the reason quotes the link", "問句" not in str(e) and "https://" in str(e), True)
    check("a link asks nothing", asks("<https://example.com/?utm_source=x&utm_medium=email>"), False)
    check("a ? ending a link asks", asks("是這個 https://example.com/a?"), True)
    check("a full-width ？ after a link asks", asks("是這個 https://example.com/a？"), True)
    check("a ? after a link asks", asks("見 https://example.com/a?b=1 好嗎?"), True)
    check("instruction: thanks above a Gmail signature is not", has_instruction("謝謝！" + sig, me), False)
    unreadable("no keyword", "我週末再看", 3)
    unreadable("核准 with no number", "核准", 3)
    unreadable("a number out of range", "核准 4", 3)
    unreadable("both ways", "核准 1 退回 1", 3)
    unreadable("全部 both ways", "全部核准\n全部退回", 3)
    unreadable("zero", "核准 0", 3)
    unreadable("a backwards range", "核准 3-1", 3)
    # each of these withholds something or asks something: reading any of them as an approval is the
    # failure that matters
    for name, text in (("but, after a comma", "全部核准，但 2 先不要"),
                       ("not this one, next line", "全部核准\n2 先不要"),
                       ("except, after", "核准 1 3 以外的"),
                       ("except, in front", "除了 2 都核准"),
                       ("a hold in English, glued on", "全部核准，訪談那件先hold"),
                       ("a hedge with no number", "全部核准，最後那件先等等"),
                       ("a Chinese numeral", "全部核准，二駁回"),
                       ("wait for someone", "全部核准\n訪談那件先等 Bob 回來"),
                       ("not sure", "全部核准，最後那件我不確定"),
                       ("shelved", "全部核准，訪談那件擱置"),
                       ("English on its own line", "全部核准\nreject the second one"),
                       ("numbers with no keyword", "全部核准\n2 和 3 交給 Ann"),
                       ("a number with no keyword, beside a rejection", "退回 2\n3 也是"),
                       ("Chinese numerals and no", "全部核准，第三項不行"),
                       ("a question", "全部核准？"),
                       ("a question after the numbers", "核准 2？你確定嗎"),
                       ("an ASCII question mark", "核准 1 3?"),
                       ("a made-up phone line", "從我的訪談不要傳送；核准 1-3"),
                       ("a made-up English phone line", "全部核准\nSent from my 訪談那件先不要"),
                       ("a typed dash line is not a signature", "全部核准\n--\n訪談那件先不要"),
                       ("an em dash line is not a signature", "全部核准\n—\n第 2 件先不要"),
                       ("a reason glued on", "退回 2 因為日期不對"),
                       ("an item number is not a row number", "核准 1.03"),
                       ("words before the keyword", "好 全部核准")):
        unreadable(name, text, 5, me)
    # SKB-179: the same grammar in English, any case, mixed with the Chinese
    for name, text, want in (("Approve all (13 Dec, 2026-W50)", "Approve all", ([1, 2, 3, 4, 5], [])),
                             ("approve all, lower case", "approve all", ([1, 2, 3, 4, 5], [])),
                             ("APPROVE ALL with a full stop", "APPROVE ALL.", ([1, 2, 3, 4, 5], [])),
                             ("Approved, alone", "Approved", ([1, 2, 3, 4, 5], [])),
                             ("all approved", "All approved", ([1, 2, 3, 4, 5], [])),
                             ("approve 1 3", "approve 1 3", ([1, 3], [])),
                             ("approve 1, 3", "approve 1, 3", ([1, 3], [])),
                             ("approve 1 and 3", "Approve 1 and 3", ([1, 3], [])),
                             ("approved 1-3", "approved 1-3", ([1, 2, 3], [])),
                             ("reject 2", "reject 2", ([], [2])),
                             ("decline 2", "Decline 2", ([], [2])),
                             ("rejected 2 and 4", "rejected 2 and 4", ([], [2, 4])),
                             ("reject all", "Reject all", ([], [1, 2, 3, 4, 5])),
                             ("approve all, reject 2", "Approve all, reject 2", ([1, 3, 4, 5], [2])),
                             ("approve all, and decline 2", "approve all, and decline 2", ([1, 3, 4, 5], [2])),
                             ("two sentences", "Approve all. Reject 2.", ([1, 3, 4, 5], [2])),
                             ("approve 1 and reject 2", "approve 1 and reject 2", ([1], [2])),
                             ("English approve, Chinese reject", "Approve all 退回 2", ([1, 3, 4, 5], [2])),
                             ("Chinese approve, English reject", "全部核准\nreject 2", ([1, 3, 4, 5], [2])),
                             ("核准 then approve", "核准 1 approve 3", ([1, 3], [])),
                             ("English thanks and a sign-off", "Approve all, thanks!\n\nBest,\nPeter", ([1, 2, 3, 4, 5], [])),
                             ("please", "approve 1 3 please", ([1, 3], [])),
                             ("a phone's sign-off", "Approve all\n\nSent from my iPhone", ([1, 2, 3, 4, 5], []))):
        reads(name, text, 5, want, me)
    # each of these withholds, hedges, asks or names nothing; and a number both ways stays refused
    for name, text in (("approve, alone", "approve"),
                       ("Approved beside numbers (SKB-179 review)", "Approve 1 and 3.\nApproved."),
                       ("Approved after numbers on one line", "approve 1 3 approved"),
                       ("Approved above numbers", "Approved!\nApprove 1 3"),
                       ("Approved as a sign-off under numbers", "approve 1 3\n\nApproved\nPeter Tu"),
                       ("Approved beside a rejection", "Approved\nreject 2"),
                       ("the same number both ways", "approve 1 reject 1"),
                       ("both ways across the languages", "核准 2\nreject 2"),
                       ("approve all and reject all", "approve all\nreject all"),
                       ("except", "approve all except 2"),
                       ("but", "Approve all but 2"),
                       ("but not, after a full stop", "approve all. but not 2"),
                       ("not approved", "Not approved."),
                       ("disapprove", "disapprove 2"),
                       ("words before the keyword", "I approve all"),
                       ("ok before the keyword", "OK approve all"),
                       ("a number with no keyword after and", "approve all and 2"),
                       ("an English numeral", "approve one and three"),
                       ("a hold on its own line", "Approve all\nhold 2 until Bob is back"),
                       ("a question", "Approve all?"),
                       ("a hedge", "Looks good, approve all I guess"),
                       ("an item number", "approve 1.03"),
                       ("out of range", "approve 6"),
                       ("no keyword at all", "Looks good, go ahead")):
        unreadable(name, text, 5, me)
    reads("a signature that declines liability is still cut", "全部核准\n\n[image: Example]\nPeter Tu\nWe accept no rejections",
          5, ([1, 2, 3, 4, 5], []), me)
    # SKB-180 decision 2: a bare "Rejected", the whole reply in any case, rejects every row, as strictly
    # as a bare "Approved" approves every row: never beside numbers, an approval or a reason
    for name, text in (("Rejected, alone", "Rejected"), ("rejected, lower case, a full stop", "rejected."),
                       ("REJECTED", "REJECTED"), ("Rejected, thanks", "Rejected, thanks!"),
                       ("Rejected and a sign-off", "Rejected\n\nBest,\nPeter"),
                       ("Rejected above a Gmail signature", "Rejected" + sig)):
        reads(name, text, 5, ([], [1, 2, 3, 4, 5]), me)
    reads("a numbered rejection still reads as before", "rejected 2", 5, ([], [2]), me)
    for name, text in (("Rejected with a reason", "Rejected, the dates are wrong"),
                       ("Rejected, a reason on the next line", "Rejected\nthe dates are wrong"),
                       ("Rejected beside numbers", "Rejected\nreject 2"),
                       ("Rejected beside a Chinese rejection", "Rejected 退回 2"),
                       ("Rejected beside an approval", "Rejected. Approve 1."),
                       ("an approval, then Rejected", "approve 1 3\nRejected"),
                       ("Approved and Rejected", "Approved\nRejected"),
                       ("全部核准 and Rejected", "全部核准\nRejected"),
                       ("not rejected", "Not rejected"),
                       ("Rejected?", "Rejected?"),
                       ("reject, alone", "reject"),
                       ("Declined, alone", "Declined")):
        unreadable(name, text, 5, me)
    # SKB-180 3a: an image the owner pastes is no signature, so the text under it is read
    unreadable("a hedge under a pasted image is read", "全部核准\n\n[image: image.png]\n第 2 件先不要" + sig, 5, me)
    unreadable("a pasted screenshot beside an approval is asked about",
               "全部核准\n\n[image: Screenshot 2026-12-13 at 10.00.00.png]" + sig, 5, me)
    reads("a reason under a pasted image, on a rejection", "退回 2\n\n[image: image.png]\n原因見圖" + sig, 5, ([], [2]), me)
    unreadable("a hedge between a logo image and the signature is read (the last logo naming the owner cuts)",
               "全部核准\n\n[image: Chart]\n第 2 件先不要" + sig, 5, me)
    unreadable("a hedge under a pasted image, above a text signature, is read",
               "全部核准\n\n[image: image.png]\n第 2 件先不要\n\nPeter Tu", 5, me)
    unreadable("an image with a decision under it cuts nothing, though the owner's name follows",
               "核准 1\n[image: Chart]\n退回 2\nPeter Tu", 5, me)
    unreadable("a logo that names no owner after it cuts nothing",
               "全部核准\n\n[image: Example Co]\nFounder · CEO\nMaking things work.", 5, me)
    reads("the owner's address names the owner too", "全部核准\n\n[image: Example Co]\nFounder\npeter@example.com",
          5, ([1, 2, 3, 4, 5], []), ident=("peter@example.com", ""))
    check("a pasted image keeps the lines under it", norm_reply("核准 1\n[image: image.png]\n謝謝" + sig, ("Peter Tu",)).strip(),
          "核准 1\n[image: image.png]\n謝謝")
    # SKB-180 3b: a line the owner starts with ">" is the owner's own, above the attribution
    reads("a > line the owner wrote", "退回 2\n> 核准 1", 5, ([1], [2]), me)
    reads("a >> line the owner wrote", ">> 全部核准", 5, ([1, 2, 3, 4, 5], []), me)
    unreadable("a hedge on a > line is read", "全部核准\n> 第 2 件先不要", 5, me)
    check("restate request: both languages' words", all(w in restate_body("x", 3) for w in (GRAMMAR, GRAMMAR_EN)), True)
    check("instruction: thanks alone is not", has_instruction("謝謝！\n\n-- \nPeter 0912", me), False)
    check("instruction: thanks and the owner's name is not", has_instruction("謝謝 Peter", me), False)
    check("instruction: a hedge is", has_instruction("等一下，先別套用"), True)
    check("instruction: English is", has_instruction("approve all"), True)
    check("instruction: a question is", has_instruction("這是什麼？"), True)
    check("item numbers sort by parts", sorted(["1.10", "2.01", "1.9", "1.a", "1.02"], key=num_key),
          ["1.02", "1.9", "1.10", "1.a", "2.01"])

    # quotes
    body = "核准 1 3\n\nOn Fri, Oct 16, 2026 at 10:05 AM Peter Tu <peter_tu@example.com>\nwrote:\n\n> 這週的總表變更提案\n> 全部核准"
    check("strip a wrapped English attribution", strip_quote(body), "核准 1 3")
    body_zh = "全部核准\n\nPeter Tu <peter_tu@example.com> 於 2026年10月16日 週五 上午10:05寫道：\n\n> 退回 2"
    check("strip a zh attribution", strip_quote(body_zh), "全部核准")
    wrap_zh = "核准 2\n\nPeter Tu <peter_tu@example.com>\n於 2026年10月16日 週五 上午10:05\n寫道：\n\n> 退回 2"
    check("strip a wrapped zh attribution", strip_quote(wrap_zh), "核准 2")
    check("a > line with no attribution above or below is the owner's (SKB-180)",
          reply_text("退回 2\n> 核准 1", ["提案"], ("Peter Tu",)), "退回 2\n\n> 核准 1")
    check("a > line above the attribution is the owner's (SKB-180)",
          strip_quote("退回 2\n> 核准 1\n\nOn Fri, Oct 16, 2026 Peter Tu wrote:\n> 提案"), "退回 2\n> 核准 1")
    check("a zh-CN attribution (写道：) starts the quote", strip_quote("全部核准\n\nPeter Tu <p@example.com> 于2026年10月16日周五 写道：\n> 退回 2"),
          "全部核准")
    check("a capital [Image: …] line is read, not a crash", parse_reply("全部核准\n\n[Image: Logo]\nPeter Tu\nFounder", 2, me), ([1, 2], []))
    check("the owner, by address and whole display name only", owner_ident("peter_tu@example.com", '"杜 Peter Tu"'),
          ("peter_tu@example.com", "杜 Peter Tu"))
    apple = "全部核准\n\n> On 16 Oct 2026, at 10:21, peter_tu@example.com wrote:\n> \n> 退回 2"
    check("Apple Mail's attribution inside the quote is still one", strip_quote(apple), "全部核准")
    outlook = "全部核准\n\nFrom: Peter Tu\nSent: Friday\n\n退回 2\n\n核准 1"
    check("a header-style quote: nothing under it is read (as before)", reply_text(outlook, ["x"], ("Peter Tu",)), "全部核准")
    check("no quote", strip_quote("全部核准\n"), "全部核准")

    # threads, in the layout get_gmail_thread_content prints
    T = "Thread ID: %s\nSubject: %s\nMessages: %d\n\n%s"

    def msg(n, frm, when, body, msgid=None, subject=None, attach=False):
        head = ["=== Message %d ===" % n, "From: %s" % frm, "Date: %s" % when]
        if msgid:
            head += ["Message-ID: %s" % msgid, "In-Reply-To: <p1@x>", "References: <p1@x>"]
        if subject:
            head.append("Subject: %s" % subject)
        out = "\n".join(head) + "\n\n" + body + "\n\n"
        if attach:
            out += "--- ATTACHMENTS ---\n1. a.pdf (application/pdf, 1.0 KB)\n   Attachment ID: x\n\n"
        return out

    def gtext(markup, width=78):
        """An HTML mail as Gmail's reply quotes it (the W50 thread's shape): a <b> in stars, a list item
        as "   - ", a table row on a line of its own with its cells spaced, a <br> as a line break, and
        long lines wrapped at a space."""
        t = re.sub(r"</?b>", "*", markup)
        t = re.sub(r"<li>", "\n   - ", t)
        t = re.sub(r"</t[dh]>", " ", re.sub(r"<tr>", "\n", re.sub(r"<br>", "\n", t)))
        t = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</p>|</ul>|</table>", "\n\n", t)))
        out = []
        for line in t.split("\n"):
            line = line.rstrip()
            while len(line) > width and " " in line[1:width]:
                cut = line.rindex(" ", 1, width)
                out.append(line[:cut])
                line = ("   " if line.startswith("   - ") else "") + line[cut + 1:]
            out.append(line)
        return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")

    def gq(text, attribution="On Fri, Oct 16, 2026 at 10:21 AM <peter_tu@example.com> wrote:"):
        """Gmail's quote of a message: its attribution, then every line behind "> " (">" when blank)."""
        return "\n\n%s\n\n" % attribution + "\n".join(">" if not x else ">" + x if x.startswith(">") else "> " + x
                                                    for x in text.split("\n")) + "\n"

    subj = subject_for("2026-W42", 3)
    check("subject", subj, "【週結】WB 10/12 那週 · 3 件變更提案（2026-W42）")
    check("subject with nothing proposed", subject_for("2026-W42", 0), "【週結】WB 10/12 那週 · 沒有變更提案（2026-W42）")
    t1 = T % ("abc123", subj, 2, msg(1, "peter_tu@example.com", "Fri, 16 Oct 2026 10:06:00 +0800", "提案 …")
              + msg(2, "Peter Tu <peter_tu@example.com>", "(unknown date)",
                    "全部核准 退回 2\r\n\r\nOn Fri, Oct 16 Peter wrote:\r\n> 提案", msgid="<r2@mail.gmail.com>",
                    subject="Re: " + subj, attach=True))
    tid, s, ms = parse_thread(t1)
    check("thread id", tid, "abc123")
    check("thread messages", [m["n"] for m in ms], [1, 2])
    check("thread from and name", (ms[1]["from"], ms[1]["name"]), ("peter_tu@example.com", "Peter Tu"))
    check("an undated message", ms[1]["date"], None)
    check("its Message-ID", ms[1]["msgid"], "<r2@mail.gmail.com>")
    check("attachments cut, CRLF folded", strip_quote(ms[1]["body"]), "全部核准 退回 2")
    refuses("thread count mismatch", 3, parse_thread,
            T % ("abc123", subj, 3, msg(1, "a@b.c", "Fri, 16 Oct 2026 10:06:00 +0800", "x")))

    # search results
    q5 = 'in:sent subject:週結 -subject:排程沒跑完 "2026-W42" newer_than:5d'
    check("the 週結 searches leave out the 【排程沒跑完】 notice", sent_query("2026-W42", 5), q5)

    def found(q, *tids):
        return "\n".join(["Found %d messages matching '%s':" % (len(tids), q), "", "📧 MESSAGES:"]
                         + ["  %d. Message ID: m%d\n     Web Link: x\n     Thread ID: %s\n" % (i + 1, i, t)
                            for i, t in enumerate(tids)])

    check("search: one thread", search_ids(found(q5, "1a08", "1a08"), q5), ["1a08"])
    check("search: none", search_ids("No messages found for query: '%s'" % q5, q5), [])
    refuses("search: another query's result", 3, search_ids, found(q5.replace("W42", "W41"), "1a08"), q5)
    refuses("search: an error", 3, search_ids, "Error: invalid_grant", q5)

    # propose + apply end to end against saved results
    tmp = tempfile.mkdtemp(prefix="proposals-")
    try:
        os.environ["ZYNKR_OPS_WEEKLY_STATE"] = os.path.join(tmp, "state")
        cfgp = os.path.join(tmp, "cfg.json")

        def config(mode):
            json.dump({"google_account": "peter_tu@example.com",
                       "sources": {"main_tracker": {"id": "TRK", "tab": "H2", "cycle": "2026H2"},
                                   "ledger": {"id": "LED", "epoch_week": "2026-W40"}},
                       "chat_ids": {"$note": "x", "Ann": "users/1", "Bob Wu": "users/2"},
                       "routine": {"apply_mode": mode, "weekly_to": "team@example.com"}}, open(cfgp, "w"))

        config("shadow")
        for name, raw in (("plain text", "Thread ID: x"), ("result-wrapped text", json.dumps({"result": "Thread ID: x"})),
                          ("with analysis", json.dumps({"content": "Thread ID: x", "analysis": {"excluded_drafts": 0}})),
                          ("result-wrapped analysis",
                           json.dumps({"result": json.dumps({"content": "Thread ID: x", "analysis": {"excluded_drafts": 0}})}))):
            lp = os.path.join(tmp, "lt.txt")
            open(lp, "w").write(raw)
            got = load_thread(lp)
            check("load_thread: " + name, (got[0], got[1] is not None), ("Thread ID: x", "analysis" in name))
        # SKB-118: a thread cut off where it was saved says so, not "not a thread"
        whole = json.dumps({"result": json.dumps({"content": "Thread ID: x\nSubject: s\nMessages: 1\n" + "y" * 400,
                                                  "analysis": {"excluded_drafts": 0}})})
        open(lp, "w").write(whole[:200])
        try:
            load_thread(lp)
            fails.append("load_thread: a cut-off thread was read")
        except L.Refuse as e:
            check("load_thread: a cut-off thread is refused as cut off", (e.code, "cut off" in str(e)), (3, True))
        # SKB-118: under the runner, a thread at the printed save path that the runner never saved is
        # refused here, before anything reads it
        cap = os.path.join(tmp, "capture-thread")
        os.makedirs(cap)
        L.register_calls({"calls": [{"tool": "mcp__google-workspace__get_gmail_thread_content", "args": {}, "save": lp}]}, cap)
        os.environ[L.CAPTURE_ENV] = cap
        try:
            load_thread(lp)
            fails.append("load_thread: a thread the runner never saved was read")
        except L.Refuse as e:
            check("load_thread: a thread the runner never saved is refused", (e.code, "never saved" in str(e)), (3, True))
        finally:
            os.environ.pop(L.CAPTURE_ENV, None)

        def fmt(sid, rng, rows):
            if not rows:
                return "No data found in range '%s' in spreadsheet %s." % (rng, sid)
            return "\n".join(["Successfully read %d rows from range '%s' in spreadsheet %s for peter_tu@example.com:"
                              % (len(rows), rng, sid)] + ["Row %2d: %r" % (i + 1, r) for i, r in enumerate(rows)])

        def info(sid, tabs):
            return "\n".join(['Spreadsheet: "x" (ID: %s) | Locale: en_US' % sid, "Sheets (%d):" % len(tabs)]
                             + ['  - "%s" (ID: %d) | Size: %dx%d' % (t, i, r, c) for i, (t, (r, c)) in enumerate(tabs.items())])

        def item(num, status, end="", note="", name=None):
            return [num, "1.0 M", "1.1 S", name or "item " + num, "", "", "P1", "Ann", "", "2026-09-01", end, status, note]

        tracker = [L.TRACKER_HEADER, item("1.01", "進行中", "2026-10-31"), item("1.02", "未開始", "2026/10/30"),
                   item("1.03", "進行中", note="跟 Ann 確認"), item("1.04", "完成"),
                   item("1.10", "未開始", name="訪談 <script>"),
                   # the meeting has no row about these three (SKB-128)
                   item("1.05", "進行中"), item("1.06", "進行中"), item("1.07", "進行中")]
        k = 2                                         # 2026-W42
        dfirst = L.block_slot("Decisions", k)[0]
        hfirst = L.block_slot("Harvest", k)[0]
        decisions = [["2026-W42", "2026-10-15", "決議", "1.01 改到 11/15 交", "Ann", "2026-11-15", "1.01", "doc"],
                     ["2026-W42", "2026-10-15", "決議", "1.02 本週開工", "Ann", "2026-10-30", "1.02", "doc"],
                     ["2026-W42", "2026-10-15", "決議", "1.03 已交付給客戶", "Ann", "2026-10-15", "1.03", "doc"],
                     ["2026-W42", "2026-10-15", "決議", "1.04 重開", "Ann", "2026-10-30", "1.04", "doc"],
                     ["2026-W42", "2026-10-15", "待決", "1.02 要不要外包", "", "", "1.02", "doc"],
                     ["2026-W42", "2026-10-15", "決議", "1.01 最晚 11/20", "Ann", "2026/11/20", "1.01", "doc"],
                     # SKB-091: the minutes' other kinds
                     ["2026-W42", "2026-10-15", "行動", "建立回報管道", "Ann", "", "新", "Fireflies A", "待定"],
                     ["2026-W42", "2026-10-15", "放棄", "不做了，改外包", "", "", "1.02", "Fireflies A", ""],
                     ["2026-W42", "2026-10-15", "行動", "1.01 交件", "Ann", "2026-11-01", "1.01", "Fireflies A", "已排定"],
                     ["2026-W42", "2026-10-15", "卡關", "等報價", "Bob Wu", "", "1.03", "Fireflies A", ""],
                     ["2026-W42", "2026-10-15", "進度", "訪談排好了", "", "", "1.10", "Fireflies A", "進行中"],
                     ["2026-W42", "2026-10-15", "行動", "整理名單", "All", "", "新", "Fireflies A", "待定"],
                     ["2026-W42", "2026-10-15", "進度", "1.03 交付了", "", "", "1.03", "Fireflies A", "完成"],
                     ["2026-W42", "2026-10-15", "行動", "找講師", "Zed", "", "新", "Fireflies A", "待定"],
                     ["2026-W42", "2026-10-15", "行動", "1.02 的頁面上線", "Bob Wu", "", "1.02", "Fireflies A", "已排定"]]

        def hline(slug, name, kind, text, item="", ws="Ops"):
            return ["2026-W42", "2026-10-14T21:00:00+08:00", slug, name, ws if kind in L.HARVEST_KINDS else "", kind, text,
                    "harvest-%s.md" % slug, item]

        # the week's harvest (SKB-128), by its place in the 80-row block: Bob moves 1.10 and waits on it, and
        # ships 1.02; Cat ships 1.01 and still moves it, ships 1.03 and waits on it; Dee's line is on the
        # block's second page
        harvest = {0: hline("bob", "Bob Wu", "totals", "shipped 2 · moving 1 · waiting 1"),
                   1: hline("bob", "Bob Wu", "moving", "做 1.10 的訪談", "1.10"),
                   2: hline("bob", "Bob Wu", "shipped", "1.02 的頁面上線了", "1.02"),
                   3: hline("bob", "Bob Wu", "waiting", "等 Ann 回覆訪談名單", "1.10"),
                   4: hline("bob", "Bob Wu", "shipped", "整理了收件匣"),
                   5: hline("ann", "Ann", "quiet", "本週無資料"),
                   6: hline("cat", "Cat", "shipped", "1.01 的初稿交了", "1.01", "SEO"),
                   7: hline("cat", "Cat", "moving", "1.01 的第二版", "1.01", "SEO"),
                   8: hline("cat", "Cat", "shipped", "1.03 的報告寄出", "1.03", "SEO"),
                   9: hline("cat", "Cat", "waiting", "1.03 等客戶簽收", "1.03", "SEO"),
                   10: hline("cat", "Cat", "shipped", "1.05 的手冊定稿", "1.05", "SEO"),
                   12: hline("cat", "Cat", "shipped", "1.06 的第一章", "1.06", "SEO"),
                   13: hline("bob", "Bob Wu", "moving", "1.06 的第二章", "1.06"),
                   14: hline("cat", "Cat", "shipped", "1.07 的報價單寄出", "1.07", "SEO"),
                   15: hline("bob", "Bob Wu", "waiting", "1.07 等客戶回簽", "1.07"),
                   60: hline("dee", "Dee", "moving", "1.10 的逐字稿", "1.10")}
        href = {i: "Harvest!A%d" % (hfirst + i) for i in harvest}
        weeks_row = ["2026-W42", "ok", "", "2026H2", "TRK", "5", "", "", "", L.LAYOUT, "", "", "ok", "y", "", "", "", "",
                     "ok", "z"]

        def feed(calls, sources):
            for c in calls:
                a = c["args"]
                if c["tool"].endswith("get_spreadsheet_info"):
                    sid = a["spreadsheet_id"]
                    tabs = {"H2": (60, 13)} if sid == "TRK" else {"Weeks": (100, 26), "Proposals": (2100, 15),
                                                                   "Updates": (2100, 14), "Decisions": (1000, 8),
                                                                   "Harvest": (4100, 9)}
                    open(c["save"], "w").write(info(sid, tabs))
                elif c["tool"].endswith("read_sheet_values"):
                    rng = a["range_name"]
                    open(c["save"], "w", encoding="utf-8").write(fmt(a["spreadsheet_id"], rng, sources(rng)))

        def ledger_rows(rng, weeks=None, props=None):
            if rng.startswith("Weeks!"):
                return [weeks or weeks_row]
            if rng.startswith("Decisions!"):
                return decisions
            m = re.match(r"^Harvest!A(\d+):I(\d+)$", rng)
            if m:                                          # a read shows the rows up to the last one that holds anything
                page = [harvest.get(n - hfirst, [""] * 9) for n in range(int(m.group(1)), int(m.group(2)) + 1)]
                while page and not any(page[-1]):
                    page.pop()
                return page
            if rng.startswith("Proposals!"):
                return props or []
            m = re.match(r"^'?H2'?!A(\d+):M(\d+)$", rng)
            a0, b0 = int(m.group(1)), int(m.group(2))
            return tracker[a0 - 1:b0]

        st = p_start("2026-W42", cfgp, "2026-10-16T10:05:00+08:00", os.path.join(tmp, "runs"))
        check("propose mode", st["mode"], "shadow")
        check("propose reads its own block too", st["calls"][-1]["args"]["range_name"], "Proposals!A82:O121")
        check("propose reads the week's Harvest block in two pages, the Weeks row through the harvest beat, and no Reports",
              [c["args"]["range_name"] for c in st["calls"] if c["args"].get("range_name", "")[:4] in ("Harv", "Repo", "Week")],
              ["Weeks!A4:T4", "Harvest!A162:I211", "Harvest!A212:I241"])
        feed(st["calls"], ledger_rows)
        pg = p_pages(st["dir"])
        check("not yet proposed", pg["already"], False)
        feed(pg["calls"], ledger_rows)
        ctx = p_context(st["dir"])
        check("context items", [x["#"] for x in ctx["items"]], ["1.01", "1.02", "1.03", "1.04", "1.10", "1.05", "1.06", "1.07"])
        dref = ["Decisions!A%d" % (dfirst + i) for i in range(len(decisions))]
        check("context decision refs", [x["ref"] for x in ctx["decisions"]], dref)
        check("the context offers the harvest lines tied to an item, from both pages, and nothing else of the harvest",
              ([x["ref"] for x in ctx["harvest"]], "reports" in ctx, ctx["harvest"][0]["kind"], ctx["harvest"][0]["item"]),
              ([href[i] for i in (1, 2, 3, 6, 7, 8, 9, 10, 12, 13, 14, 15, 60)], False, "moving", "1.10"))
        rref = href[1]                                # Bob's moving line, tied to 1.10
        for tabs, what in (({"Weeks": (100, 26), "Proposals": (2100, 15), "Decisions": (1000, 8)}, "no Harvest tab"),
                           ({"Weeks": (100, 26), "Proposals": (2100, 15), "Decisions": (1000, 8), "Harvest": (4100, 8)},
                            "a Harvest tab that stops at column H")):
            sn = p_start("2026-W42", cfgp, "2026-10-16T10:07:00+08:00", os.path.join(tmp, "runs-narrow"))
            feed(sn["calls"], ledger_rows)
            open(os.path.join(sn["dir"], "li.txt"), "w").write(info("LED", tabs))
            try:
                p_pages(sn["dir"])
                check("a Ledger with %s is refused by name" % what, "not refused", "refused")
            except L.Refuse as e:
                check("a Ledger with %s is refused by name" % what, (e.code, "SKB-128 setup" in str(e)), (4, True))
        harvest[11] = hline("eve", "Eve", "shipped", "a line of the week before", "1.01")
        harvest[11][0] = "2026-W41"
        try:
            sx = p_start("2026-W42", cfgp, "2026-10-16T10:06:00+08:00", os.path.join(tmp, "runs-stray"))
            feed(sx["calls"], ledger_rows)
            feed(p_pages(sx["dir"])["calls"], ledger_rows)
            refuses("a Harvest row of another week inside the block", 3, p_context, sx["dir"])
        finally:
            del harvest[11]
        good = [{"#": "1.01", "欄位": "結束", "建議值": "2026-11-15", "原因": "週四會議改了交期", "證據": [dref[0]], "信心": "高"},
                {"#": "1.02", "欄位": "狀態", "建議值": "進行中", "原因": "會議決議本週開工", "證據": [dref[1]], "信心": "中"},
                {"#": "1.03", "欄位": "狀態", "建議值": "完成", "原因": "會議記錄已交付給客戶", "證據": [dref[2]], "信心": "高"},
                {"#": "1.10", "欄位": "狀態", "建議值": "進行中", "原因": "Bob 的收成說已在做訪談", "證據": [rref], "信心": "低"},
                {"#": "1.03", "欄位": "備註", "建議值": "跟 Ann 確認\n10/15 會議：交付給客戶", "原因": "記下交付",
                 "證據": [dref[2]], "信心": "高"}]

        def try_one(name, code, p):
            pth = os.path.join(tmp, "one.json")
            json.dump([p], open(pth, "w"), ensure_ascii=False)
            refuses(name, code, p_check, st["dir"], pth)

        try_one("unknown item", 3, dict(good[0], **{"#": "9.99"}))
        try_one("a closed item", 3, {"#": "1.04", "欄位": "狀態", "建議值": "進行中", "原因": "x", "證據": [dref[3]], "信心": "高"})
        try_one("a field outside the three", 3, dict(good[1], **{"欄位": "負責人"}))
        try_one("a status outside the vocabulary", 3, dict(good[1], **{"建議值": "逾期"}))
        try_one("done from work still moving", 3, {"#": "1.10", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [rref], "信心": "低"})
        try_one("the harvest alone at 高", 3, dict(good[3], **{"信心": "高"}))
        # SKB-128: what a harvest line is evidence for
        work = {"#": "1.10", "欄位": "狀態", "建議值": "進行中", "原因": "x", "信心": "低"}
        try_one("a waiting line is no work done", 3, dict(work, 證據=[href[3]]))
        try_one("a line tied to another item", 3, dict(work, 證據=[href[2]]))
        try_one("a line tied to no item", 3, dict(work, 證據=[href[4]]))
        try_one("a totals row is no line", 3, dict(work, 證據=[href[0]]))
        try_one("a quiet week is no line", 3, dict(work, 證據=[href[5]]))
        try_one("完成 while a line of the week still moves, in someone else's harvest", 3,
                {"#": "1.06", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [href[12]], "信心": "中"})
        try_one("完成 while a line of the week still waits", 3,
                {"#": "1.07", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [href[14]], "信心": "中"})
        try_one("完成 citing a line still moving, beside a shipped one", 3,
                {"#": "1.06", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [href[12], href[13]], "信心": "中"})
        try_one("完成 citing a line still moving, beside a 決議 about the item", 3,
                {"#": "1.01", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [dref[0], href[7]], "信心": "高"})
        try_one("完成 from a plan and a line still moving", 3,
                {"#": "1.01", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [dref[8], href[7]], "信心": "中"})
        # the harvest does not overrule the meeting: an item it has any row about this week is the meeting's
        try_one("完成 on the harvest for an item the meeting planned an action on", 3,
                {"#": "1.02", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [dref[14], href[2]], "信心": "中"})
        try_one("完成 on the harvest for an item the meeting has rows about, none of them cited", 3,
                {"#": "1.02", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [href[2]], "信心": "中"})
        try_one("完成 on the harvest beside a 進度 row that says the item is still going", 3,
                {"#": "1.10", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [dref[10]], "信心": "中"})
        try_one("the harvest alone pauses nothing", 3,
                {"#": "1.01", "欄位": "狀態", "建議值": "暫停", "原因": "x", "證據": [href[7]], "信心": "低"})
        try_one("the harvest alone drops nothing", 3,
                {"#": "1.02", "欄位": "狀態", "建議值": "放棄", "原因": "x", "證據": [href[2]], "信心": "低"})
        try_one("the harvest alone moves no end date", 3,
                {"#": "1.01", "欄位": "結束", "建議值": "2026-11-15", "原因": "x", "證據": [href[6]], "信心": "低"})
        try_one("the harvest alone adds no note", 3,
                {"#": "1.03", "欄位": "備註", "建議值": "跟 Ann 確認\n10/15 報告寄出", "原因": "x", "證據": [href[8]], "信心": "低"})

        def one_ok(p):
            pth = os.path.join(tmp, "one-harvest.json")
            json.dump([p], open(pth, "w"), ensure_ascii=False)
            return json.load(open(p_check(st["dir"], pth)["rows_path"], encoding="utf-8"))[0]

        got = one_ok({"#": "1.05", "欄位": "狀態", "建議值": "完成", "原因": "手冊定稿了", "證據": [href[10]], "信心": "中"})
        check("完成 on the harvest alone: a shipped line tied to the item, nothing of the week still open on it, "
              "and no word of the meeting about it", (got[3], got[7], got[9], got[10], got[11]),
              ("1.05", "完成", href[10], "收成", "中"))
        try_one("…and never at 高", 3, {"#": "1.05", "欄位": "狀態", "建議值": "完成", "原因": "x", "證據": [href[10]], "信心": "高"})
        got = one_ok({"#": "1.10", "欄位": "狀態", "建議值": "進行中", "原因": "訪談在做", "證據": [href[1], href[60]], "信心": "中"})
        check("進行中 on the harvest alone, from lines on both pages, at 中", (got[7], got[9], got[10]),
              ("進行中", "%s、%s" % (href[1], href[60]), "收成"))
        got = one_ok({"#": "1.03", "欄位": "狀態", "建議值": "完成", "原因": "會議記錄已交付", "證據": [dref[2], href[8]], "信心": "高"})
        check("完成 the meeting recorded, with a shipped line beside it, is the meeting's: its own waiting line is older news",
              (got[7], got[10], got[11]), ("完成", "會議", "高"))
        got = one_ok({"#": "1.10", "欄位": "狀態", "建議值": "進行中", "原因": "會議說排好了", "證據": [dref[10], rref], "信心": "高"})
        check("a meeting record with a harvest line beside it is the meeting's, at any confidence", got[10], "會議")
        try_one("a 待決 row is no evidence", 3, dict(good[1], **{"證據": [dref[4]]}))
        try_one("another item's decision is no evidence", 3, dict(good[1], **{"證據": [dref[0]]}))
        try_one("an end date no decision set", 3, dict(good[0], **{"建議值": "2026-11-21"}))
        try_one("an end date that is not a date", 3, dict(good[0], **{"建議值": "11/15"}))
        try_one("evidence from another week", 3, dict(good[1], **{"證據": ["Decisions!A2"]}))
        try_one("no evidence", 3, dict(good[1], **{"證據": []}))
        try_one("too much evidence", 3, dict(good[1], **{"證據": [dref[1]] * 4}))
        try_one("a two-line reason", 3, dict(good[1], **{"原因": "會議決議\n本週開工"}))
        try_one("a no-op", 3, {"#": "1.03", "欄位": "狀態", "建議值": "進行中", "原因": "x", "證據": [dref[2]], "信心": "高"})
        try_one("a no-op across date formats", 3,
                {"#": "1.02", "欄位": "結束", "建議值": "2026-10-30", "原因": "x", "證據": [dref[1]], "信心": "高"})
        try_one("a note that rewrites the old text", 3, dict(good[4], **{"建議值": "跟 Bob 確認\n10/15 會議：交付給客戶"}))
        try_one("a note that gains two lines", 3, dict(good[4], **{"建議值": "跟 Ann 確認\n10/15 a\n10/15 b"}))
        try_one("a note line without its date", 3, dict(good[4], **{"建議值": "跟 Ann 確認\n會議：交付給客戶"}))
        try_one("a note with 完成", 3, dict(good[4], **{"建議值": "跟 Ann 確認\n10/15 已完成交付"}))
        try_one("a note with 上線", 3, dict(good[4], **{"建議值": "跟 Ann 確認\n10/15 網站上線"}))
        one = os.path.join(tmp, "one-ok.json")
        json.dump([{"#": "1.01", "欄位": "結束", "建議值": "2026-11-20", "原因": "最晚 11/20", "證據": [dref[5]], "信心": "高"},
                   {"#": "1.02", "欄位": "備註", "建議值": "10/15 會議：本週開工", "原因": "記下開工", "證據": [dref[1]], "信心": "高"}],
                  open(one, "w"), ensure_ascii=False)
        check("a slash-dated decision backs an end date; a first note line", p_check(st["dir"], one)["rows"], 2)

        # SKB-091: 新增, 放棄 and the minutes' kinds as evidence
        add = {"欄位": "新增", "項目": "回報管道", "負責人": "Ann", "子類別": "1.1 S", "原因": "週四會議要建回報管道",
               "證據": [dref[6]], "信心": "高"}
        try_one("新增 with an owner off the roster", 3, dict(add, 負責人="Zed"))
        try_one("新增 for a name off the roster, even one the action names", 3, dict(add, 負責人="Zed", 證據=[dref[13]]))
        try_one("新增 for someone the action is not for", 3, dict(add, 負責人="Bob Wu"))
        try_one("新增 with no section", 3, dict(add, 子類別=""))
        try_one("新增 under a section the tracker lacks", 3, dict(add, 子類別="9.9 X"))
        try_one("新增 that names its own #", 3, dict(add, **{"#": "1.20"}))
        try_one("新增 citing an action on an existing item", 3, dict(add, 證據=[dref[8]]))
        try_one("新增 from the harvest", 3, dict(add, 證據=[rref], 信心="低"))
        try_one("新增 with a harvest line beside its action", 3, dict(add, 證據=[dref[6], href[4]]))
        try_one("新增 at 低", 3, dict(add, 信心="低"))
        try_one("新增 of an item already there", 3, dict(add, 項目="Item 1.01"))
        drop = {"#": "1.02", "欄位": "狀態", "建議值": "放棄", "原因": "會議決定不做", "證據": [dref[7]], "信心": "高"}
        try_one("放棄 without the meeting's 放棄 line", 3, dict(drop, 證據=[dref[1]]))
        try_one("完成 from a plan (行動)", 3, {"#": "1.01", "欄位": "狀態", "建議值": "完成", "原因": "x",
                                              "證據": [dref[8]], "信心": "高"})
        try_one("a 卡關 row is no evidence", 3, {"#": "1.03", "欄位": "狀態", "建議值": "暫停", "原因": "x",
                                                "證據": [dref[9]], "信心": "中"})
        newp = os.path.join(tmp, "new.json")
        json.dump([add, dict(add, 項目="整理名單", 負責人="Bob Wu", 證據=[dref[11]]), drop,
                   {"#": "1.01", "欄位": "結束", "建議值": "2026-11-01", "原因": "會議排了交件日", "證據": [dref[8]], "信心": "高"},
                   ][:4]
                  + [{"#": "1.03", "欄位": "狀態", "建議值": "完成", "原因": "會議說交付了", "證據": [dref[12]], "信心": "高"}],
                  open(newp, "w"), ensure_ascii=False)
        nk = p_check(st["dir"], newp)
        nrows = json.load(open(nk["rows_path"], encoding="utf-8"))
        check("新增 takes its section's next free #s, in order; 放棄 carries its 備註 line",
              [(r[3], r[4], r[5], r[7]) for r in nrows],
              [("1.01", "item 1.01", "結束", "2026-11-01"), ("1.02", "item 1.02", "狀態", "放棄｜10/15 放棄：不做了，改外包"),
               ("1.03", "item 1.03", "狀態", "完成"),
               ("1.11", "回報管道", "新增", "1.1 S｜Ann"), ("1.12", "整理名單", "新增", "1.1 S｜Bob Wu")])
        nflat = flat_text(open(nk["mail"]["body_path"], encoding="utf-8").read())
        check("the mail shows a 新增 and a 放棄 whole",
              ("新項目，放在 1.1 S，負責人 Ann" in nflat, "未開始 → 放棄；備註加一行：10/15 放棄：不做了，改外包" in nflat),
              (True, True))
        check("the week comes first: decisions, progress, then each person's blockers and next steps",
              [nflat.find(x) > -1 for x in ("這週會議定的事", "1.03 已交付給客戶（#1.03）", "放棄 #1.02：不做了，改外包",
                                            "#1.10 訪談排好了（進行中）", "Bob Wu", "卡關：等報價", "下一步：1.01 交件（#1.01） · 11/1 前",
                                            "下一步：建立回報管道 · 日期未定", "全體")],
              [True] * 9)
        check("…and before the proposals", nflat.find("這週會議定的事") < nflat.find("總表變更提案"), True)
        check("only the owner's reply is said to count", "只採用 peter_tu@example.com 的回覆" in nflat, True)
        cap2 = globals()["SUMMARY_MAX"]
        globals()["SUMMARY_MAX"] = 40
        try:
            short_flat = flat_text(open(p_check(st["dir"], newp)["mail"]["body_path"], encoding="utf-8").read())
        finally:
            globals()["SUMMARY_MAX"] = cap2
        check("a long summary is cut, and says how much", ("還有" in short_flat and "見週會 Doc" in short_flat,
                                                          "總表變更提案，共 5 件" in short_flat), (True, True))
        zero = os.path.join(tmp, "zero.json")
        json.dump([], open(zero, "w"))
        zk = p_check(st["dir"], zero)
        zflat = flat_text(open(zk["mail"]["body_path"], encoding="utf-8").read())
        check("nothing proposed: the summary still goes, to the team, and asks for no reply",
              (zk["rows"], zk["mail"]["subject"], zk["mail"]["to"], "這週沒有總表變更提案" in zflat, "核准" in zflat,
               "這週會議定的事" in zflat),
              (0, "【週結】WB 10/12 那週 · 沒有變更提案（2026-W42）", "team@example.com", True, False, True))
        dup = os.path.join(tmp, "dup.json")
        json.dump([good[1], good[1]], open(dup, "w"), ensure_ascii=False)
        refuses("two proposals for one cell", 3, p_check, st["dir"], dup)
        okp = os.path.join(tmp, "good.json")
        json.dump(good, open(okp, "w"), ensure_ascii=False)
        cap = globals()["MAIL_TEXT_MAX"]
        globals()["MAIL_TEXT_MAX"] = 200
        try:
            refuses("a mail too long to read back", 5, p_check, st["dir"], okp)
        finally:
            globals()["MAIL_TEXT_MAX"] = cap
        ck = p_check(st["dir"], okp, "2026-10-16T10:20:00+08:00")
        rows = json.load(open(ck["rows_path"], encoding="utf-8"))
        keys = [(r[2], r[3]) for r in rows]
        check("rows numbered in item order", [(r[2], r[3], r[5]) for r in rows],
              [("1", "1.01", "結束"), ("2", "1.02", "狀態"), ("3", "1.03", "狀態"), ("4", "1.03", "備註"), ("5", "1.10", "狀態")])
        check("row width", len(rows[0]), len(L.PROPOSALS_HEADER))
        check("current value recorded", rows[0][6], "2026-10-31")
        check("source from evidence", (rows[2][10], rows[4][10]), ("會議", "收成"))
        check("mail subject", ck["mail"]["subject"], "【週結】WB 10/12 那週 · 5 件變更提案（2026-W42）")
        check("mail to the team", ck["mail"]["to"], "team@example.com")
        check("the sending account gets its own copy (SKB-159)", ck["mail"]["bcc"], "peter_tu@example.com")
        check("a to that names the account gets no second copy",
              self_copy('"Tu, Owner" <Owner@Example.com>, team@example.com', "owner@example.com"), "")
        check("no account, no copy", self_copy("team@example.com", ""), "")
        mail = open(ck["mail"]["body_path"], encoding="utf-8").read()
        flat = flat_text(mail)
        gm = gtext(mail)                                # the mail as a Gmail reply quotes it
        check("a Gmail quote of the mail squashes to the mail's own text", squash_body(gq(gm)).endswith(squash(flat)), True)
        check("mail shows the shadow banner", "試行中" in mail, True)
        check("the mail marks the one proposal that rests on the harvest alone, says what the mark means, and shows its line",
              (flat.count("只有收成佐證"), "標「只有收成佐證」的提案沒有會議紀錄" in flat, "Bob Wu 的收成（進行中）：做 1.10 的訪談" in flat,
               "低只有收成佐證" in flat.replace(" ", "").replace("\n", "")), (2, True, True, True))
        check("a week of meeting-backed proposals carries no mark", "只有收成佐證" in nflat, False)
        check("mail escapes", ("<script>" in mail, "訪談 <script>" in flat), (False, True))
        check("mail carries the grammar", "全部核准 退回 2" in flat, True)
        check("a note shows only its new line", ("加一行：10/15 會議：交付給客戶" in flat, "跟 Ann 確認" in flat), (True, False))
        check("every row has its cell pair", missing_rows(flat, keys), [])
        check("a dropped row is caught", missing_rows(flat.replace("4#1.03", ""), keys), ["4#1.03"])

        # the sent loop: an error refuses; not in Sent -> send once; found -> fetch; exactly ours -> recorded
        sp = os.path.join(st["dir"], "sent-search.txt")
        q1 = ck["sent_search"]["args"]["query"]
        open(sp, "w").write("Error: invalid_grant")
        refuses("an error is not 'not found'", 3, p_sent, st["dir"])
        open(sp, "w").write(found(q1, "abc123", "def456"))
        refuses("two approval mails in Sent", 3, p_sent, st["dir"])
        open(sp, "w").write("No messages found for query: '%s'" % q1)
        check("not in Sent yet: send it", p_sent(st["dir"]), {"found": False})
        old = time.time() - RESEND_AFTER - 60
        os.utime(state_file("2026-W42", "approval-send"), (old, old))     # only the run's own memory can say no now
        refuses("still not in Sent after the send: stop, never send twice", 6, p_sent, st["dir"])
        time.sleep(0.01)
        open(sp, "w").write(found(q1, "abc123"))
        fetch = p_sent(st["dir"])
        check("found: fetch its thread", fetch["calls"][0]["args"]["thread_id"], "abc123")
        tpath = fetch["calls"][0]["save"]
        owner = "peter_tu@example.com"

        def sent_thread(body, s=ck["mail"]["subject"], tid="abc123"):
            # a mail sent through the API prints no Message-ID (Gmail names that header Message-Id)
            return T % (tid, s, 1, msg(1, owner, "Fri, 16 Oct 2026 10:21:00 +0800", body))

        time.sleep(0.01)
        open(tpath, "w", encoding="utf-8").write(sent_thread(flat, "【週結】WB 10/12 那週 · 9 件變更提案（2026-W42）"))
        refuses("a thread with another subject is not ours", 3, p_sent, st["dir"])
        open(tpath, "w", encoding="utf-8").write(sent_thread(flat.replace("4#1.03", "")))
        refuses("a mail that went out short", 6, p_sent, st["dir"])
        open(tpath, "w", encoding="utf-8").write(sent_thread(flat.replace("2026-11-15", "2026-12-15")))
        refuses("a mail whose value changed on the way", 6, p_sent, st["dir"])
        open(tpath, "w", encoding="utf-8").write(sent_thread(flat))
        sent = p_sent(st["dir"])
        check("sent and recorded", (sent["found"], sent["delivered"]), (True, "approval-mail;5-rows;thread-abc123"))
        approval = json.load(open(thread_state_path("2026-W42"), encoding="utf-8"))
        check("thread, hashes and the mode it was proposed in recorded for apply",
              (approval["thread_id"], approval["mail_sha"] == sha(flat), approval["rows_sha"] == rows_sha(rows),
               approval.get("mode")), ("abc123", True, True, "shadow"))

        # a later attempt: an earlier send holds a resend for 40 minutes, unless it is known to have failed
        stx = p_start("2026-W42", cfgp, "2026-10-16T10:35:00+08:00", os.path.join(tmp, "runs"))
        done_row = list(weeks_row)
        done_row[14:16] = ["ok", "2026-10-16T10:25:00+08:00"]
        recorded = [r[:12] + ["", "", ""] for r in rows]
        os.remove(thread_state_path("2026-W42"))
        feed(stx["calls"], lambda rng: ledger_rows(rng, weeks=done_row, props=recorded))
        rx = p_pages(stx["dir"])
        open(rx["sent_search"]["save"], "w").write("No messages found for query: '%s'" % q1)
        os.utime(state_file("2026-W42", "approval-send"), None)          # the first attempt sent just now
        refuses("an earlier attempt sent minutes ago: not again so soon", 6, p_sent, stx["dir"])
        old = time.time() - RESEND_AFTER - 60
        os.utime(state_file("2026-W42", "approval-send"), (old, old))
        check("40 minutes on and still not in Sent: it may go again", p_sent(stx["dir"]), {"found": False})
        check("the send returned an error: say so", p_send_failed(stx["dir"]), {"cleared": True})
        check("a failed send leaves no guard", os.path.exists(state_file("2026-W42", "approval-send")), False)
        refuses("only a run told to send can report a failed send", 2, p_send_failed, stx["dir"])
        sty = p_start("2026-W42", cfgp, "2026-10-16T11:05:00+08:00", os.path.join(tmp, "runs"))
        feed(sty["calls"], lambda rng: ledger_rows(rng, weeks=done_row, props=recorded))
        ry = p_pages(sty["dir"])
        open(ry["sent_search"]["save"], "w").write("No messages found for query: '%s'" % q1)
        check("after a failed send the next attempt sends at once", p_sent(sty["dir"]), {"found": False})

        # rows recorded but the mail never recorded: resume and mail exactly those rows
        st3 = p_start("2026-W42", cfgp, "2026-10-16T11:35:00+08:00", os.path.join(tmp, "runs"))
        feed(st3["calls"], lambda rng: ledger_rows(rng, weeks=done_row, props=recorded))
        rs = p_pages(st3["dir"])
        check("resume the mail", (rs["already"], rs.get("resume"), rs["mail"]["subject"]),
              (False, True, ck["mail"]["subject"]))
        check("the resumed mail is the same mail", flat_text(open(rs["mail"]["body_path"], encoding="utf-8").read()), flat)
        # recorded and mailed: done; recorded with nothing proposed: done, no mail
        write_state(thread_state_path("2026-W42"), json.dumps(approval, ensure_ascii=False))
        st2 = p_start("2026-W42", cfgp, "2026-10-16T11:45:00+08:00", os.path.join(tmp, "runs"))
        feed(st2["calls"], lambda rng: ledger_rows(rng, weeks=done_row, props=recorded))
        check("already proposed", p_pages(st2["dir"])["already"], True)
        st4 = p_start("2026-W42", cfgp, "2026-10-16T11:55:00+08:00", os.path.join(tmp, "runs"))
        feed(st4["calls"], lambda rng: ledger_rows(rng, weeks=done_row, props=[]))
        check("nothing proposed, and the summary mailed: done", p_pages(st4["dir"])["already"], True)
        os.remove(thread_state_path("2026-W42"))
        st5 = p_start("2026-W42", cfgp, "2026-10-16T12:05:00+08:00", os.path.join(tmp, "runs"))
        feed(st5["calls"], lambda rng: ledger_rows(rng, weeks=done_row, props=[]))
        r5 = p_pages(st5["dir"])
        check("nothing proposed, the summary never mailed: mail it now",
              (r5["already"], r5.get("resume"), r5["mail"]["subject"]),
              (False, True, "【週結】WB 10/12 那週 · 沒有變更提案（2026-W42）"))
        write_state(thread_state_path("2026-W42"), json.dumps(approval, ensure_ascii=False))
        refuses("no team address: propose refuses", 2, lambda: (json.dump(
            {"google_account": "peter_tu@example.com", "chat_ids": {"Ann": "users/1"},
             "sources": {"main_tracker": {"id": "TRK", "tab": "H2", "cycle": "2026H2"},
                         "ledger": {"id": "LED", "epoch_week": "2026-W40"}},
             "routine": {"apply_mode": "shadow", "weekly_to": "<team address>"}}, open(cfgp, "w")),
            p_start("2026-W42", cfgp, "2026-10-16T12:10:00+08:00", os.path.join(tmp, "runs"))))
        config("shadow")

        # apply
        prow = [r[:12] + ["", "", ""] for r in rows]
        applied_row = list(done_row)
        applied_row[16:18] = ["ok", "2026-10-17T09:05:00+08:00"]
        subj5 = subject_for("2026-W42", 5)
        first = msg(1, owner, "Fri, 16 Oct 2026 10:21:00 +0800", flat)

        def R(body, when="Sat, 17 Oct 2026 09:00:00 +0800", frm="Peter Tu <%s>" % owner, msgid=True):
            return (frm, when, body, msgid)

        def thread(*replies, **kw):
            return T % (kw.get("tid", "abc123"), subj5, 1 + len(replies), kw.get("first", first) + "".join(
                msg(i + 2, frm, when, body, msgid="<r%d@x>" % (i + 2) if mid else None, subject="Re: " + subj5)
                for i, (frm, when, body, mid) in enumerate(replies)))

        def clear():
            for what in ("restated.json", "draft-seen", "draft-noted"):
                try:
                    os.remove(state_file("2026-W42", what))
                except OSError:
                    pass

        def save_thread(path, text, analysis=None, raw=False):
            open(path, "w", encoding="utf-8").write(
                text if raw else json.dumps({"content": text, "analysis": analysis or {"excluded_drafts": 0}},
                                            ensure_ascii=False))

        def apply_with(text, weeks=None, analysis=None, search=None, props=None, raw=False, now="2026-10-17T10:05:00+08:00",
                       keep=False, base=None):
            if not keep:
                clear()
            a = a_start("2026-W42", cfgp, now, base or os.path.join(tmp, "runs"))
            for c in a["calls"]:
                if c["tool"].endswith("get_gmail_thread_content"):
                    save_thread(c["save"], text, analysis, raw)
                elif c["tool"].endswith("search_gmail_messages"):
                    open(c["save"], "w", encoding="utf-8").write(search)
                else:
                    feed([c], lambda x: ledger_rows(x, weeks=weeks or done_row, props=prow if props is None else props))
            if search is not None:
                for c in a_thread(a["dir"]).get("calls", []):
                    save_thread(c["save"], text, analysis, raw)
            out = a_decide(a["dir"], now)
            out["dir"] = a["dir"]
            return out

        def recheck(res, text, written=None, analysis=None, now="2026-10-17T10:06:00+08:00"):
            """The model writes the Proposals rows, makes the `then` reads, and decides again."""
            if written is None:
                written = json.load(open(res["write"][0]["rows_path"], encoding="utf-8"))
            for c in res["then"]:
                if c["tool"].endswith("get_gmail_thread_content"):
                    save_thread(c["save"], text, analysis)
                else:
                    feed([c], lambda x: ledger_rows(x, props=written))
            out = a_decide(res["dir"], now)
            out["dir"] = res["dir"]
            return out

        dec = state_file("2026-W42", "apply.decided")
        check("no reply yet waits", apply_with(thread())["delivered"], "no-reply-yet")
        check("a wait leaves no decided stamp", os.path.exists(dec), False)
        # a draft is open: wait; still open two hours on: one note, remembered once it went out
        drafted = thread(R("核准 1", "(unknown date)"))
        d1 = apply_with(drafted, analysis={"excluded_drafts": 1})
        check("a draft open waits", (d1["status"], d1["delivered"], "send" in d1), ("waiting", "draft-open", False))
        d2 = apply_with(drafted, analysis={"excluded_drafts": 1}, now="2026-10-17T12:35:00+08:00", keep=True)
        da = d2["send"]["args"]
        check("a draft open two hours on: a note in the thread",
              (d2["delivered"], da["thread_id"], "in_reply_to" in da, da["body"].startswith(MARKER)),
              ("draft-open;noted", "abc123", False, True))
        d2b = apply_with(drafted, analysis={"excluded_drafts": 1}, now="2026-10-17T13:05:00+08:00", keep=True)
        check("a note that did not go out is offered again", d2b["delivered"], "draft-open;noted")
        check("a note that went out is remembered", a_sent(d2b["dir"]), {"recorded": "draft-note"})
        d3 = apply_with(drafted, analysis={"excluded_drafts": 1}, now="2026-10-17T14:35:00+08:00", keep=True)
        check("never a second note", (d3["delivered"], "send" in d3), ("draft-open", False))
        refuses("nothing to remember when nothing was offered", 2, a_sent, d3["dir"])
        refuses("a thread saved without its analysis", 3, lambda: apply_with(thread(R("全部核准")), raw=True))
        chat = apply_with(thread(R("好的，謝謝")))
        check("thanks alone is no answer", (chat["status"], chat["delivered"], "send" in chat), ("waiting", "no-reply-yet", False))
        unread = apply_with(thread(R("除了 2 都核准")))
        check("an unreadable reply waits", (unread["status"], unread["delivered"]), ("waiting", "reply-unreadable"))
        check("the restate request goes in the thread, answering that reply",
              (unread["send"]["args"]["thread_id"], unread["send"]["args"]["in_reply_to"]), ("abc123", "<r2@x>"))
        check("the restate request carries its head", unread["send"]["args"]["body"].startswith(RESTATE_HEAD), True)
        retry = apply_with(thread(R("除了 2 都核准")), keep=True)
        check("a restate request that did not go out is offered again", (retry["delivered"], "send" in retry),
              ("reply-unreadable", True))
        check("a restate request that went out is remembered", a_sent(retry["dir"]), {"recorded": "restate"})
        lost = apply_with(thread(R("除了 2 都核准")), keep=True)
        check("asked about that reply already, though the request is not in the thread",
              (lost["delivered"], "send" in lost), ("asked-to-restate", False))
        asked = R(restate_body("x", 5), "Sat, 17 Oct 2026 09:05:00 +0800", owner)
        again = apply_with(thread(R("除了 2 都核准"), asked))
        check("asked already: wait, do not ask again", (again["delivered"], "send" in again), ("asked-to-restate", False))
        no_id = apply_with(thread(R("核准 1"), R("除了 2 都核准", "Sat, 17 Oct 2026 09:10:00 +0800", msgid=False)))
        check("a reply with no Message-ID: answer the newest earlier one that has one",
              (no_id["send"]["args"]["in_reply_to"], no_id["send"]["args"]["references"]), ("<r2@x>", "<r2@x>"))
        fixed = apply_with(thread(R("除了 2 都核准"), asked, R("核准 1 3 4 5", "Sat, 17 Oct 2026 10:00:00 +0800")))
        check("a new reply after the request decides", (fixed["status"], fixed["approved"], fixed["pending"]),
              ("recheck", [1, 3, 4, 5], [2]))
        # SKB-179, in the shape of the 2026-W50 thread: the owner's English reply, above Gmail's English
        # attribution and the quoted 【週結】, was no answer; now it is read like 全部核准
        quoted_lf = gq(gm, "On Thu, Oct 15, 2026 at 8:43 PM <%s> wrote:" % owner)
        quoted = quoted_lf.replace("\n", "\r\n")
        en = apply_with(thread(R("Approve all" + quoted)))
        check("W50: Approve all decides, all approved", (en["status"], en["approved"], en["rejected"], en["pending"]),
              ("recheck", [1, 2, 3, 4, 5], [], []))
        en2 = apply_with(thread(R("Approve all" + quoted),
                                R(("全部核准" + gq("Approve all" + quoted_lf, "On Sun, Oct 18, 2026 at 9:39 AM Peter Tu <%s> wrote:"
                                                   % owner)).replace("\n", "\r\n"), "Sat, 17 Oct 2026 10:45:00 +0800")))
        check("W50: the newest of the two replies decides", (en2["status"], en2["approved"], L.load_run(en2["dir"])["decided"]["reply"]),
              ("recheck", [1, 2, 3, 4, 5], "<r3@x>"))
        enr = apply_with(thread(R("approve 1, 3\r\nreject 2" + quoted)))
        check("W50: English numbers and a rejection", (enr["approved"], enr["rejected"], enr["pending"]), ([1, 3], [2], [4, 5]))
        # a reply in English that is still no answer is asked about once, in both languages, never left
        # silent until the deadline
        enu = apply_with(thread(R("Looks good, go ahead" + quoted)))
        body = enu.get("send", {}).get("args", {}).get("body", "")
        check("an unreadable English reply: one restate request in the thread",
              (enu["status"], enu["delivered"], body.startswith(RESTATE_HEAD), GRAMMAR in body, GRAMMAR_EN in body),
              ("waiting", "reply-unreadable", True, True, True))
        a_sent(enu["dir"])
        enu2 = apply_with(thread(R("Looks good, go ahead" + quoted)), keep=True)
        check("an unreadable English reply: asked once, not again", (enu2["delivered"], "send" in enu2),
              ("asked-to-restate", False))
        enb = apply_with(thread(R("approve 2\r\nreject 2" + quoted)))
        check("a number both approved and rejected in English: asked, not guessed", (enb["delivered"], "send" in enb),
              ("reply-unreadable", True))
        # SKB-180: answers inside the quoted 【週結】 (3c), a ">" line the owner wrote (3b), a bare Rejected
        # (decision 2), on threads in the W50 shape: the quote is Gmail's rendering of the mail sent
        ql = quoted_lf.split("\n")
        row2 = next(i for i, x in enumerate(ql) if x.startswith("> 2 #"))

        def inside(top, *at):
            """`top` above the quote, and each (line index, text) typed into the quote at that line."""
            lines = list(ql)
            for i, add in sorted(at, reverse=True):
                lines[i:i] = add.split("\n")
            return R(top + "\n".join(lines))

        def decided(res):
            return (res["status"], res.get("approved"), res.get("rejected"), res.get("pending"), res["delivered"])

        check("3c: an answer under a row, the top left empty, decides",
              decided(apply_with(thread(inside("", (row2, "核准 1 3"))))),
              ("recheck", [1, 3], [], [2, 4, 5], "shadow;2-approved;0-rejected;3-pending"))
        check("3c: an answer under the quote (bottom-posted) decides",
              decided(apply_with(thread(inside("", (len(ql), "全部核准 退回 2")))))[:4], ("recheck", [1, 3, 4, 5], [2], []))
        check("3c: an answer above the quote, under the attribution, decides",
              decided(apply_with(thread(inside("", (4, "全部核准")))))[:4], ("recheck", [1, 2, 3, 4, 5], [], []))
        check("3c: a rejection inside the quote joins the approval above it",
              decided(apply_with(thread(inside("全部核准", (row2 + 1, "退回 2")))))[:4], ("recheck", [1, 3, 4, 5], [2], []))
        hedged = apply_with(thread(inside("全部核准", (row2 + 1, "這件先等等"))))
        check("3c: a hedge inside the quote under an approval: asked, never approved",
              (hedged["delivered"], "send" in hedged, "這件先等等" in hedged.get("send", {}).get("args", {}).get("body", "")),
              ("reply-unreadable", True, True))
        bare_in = apply_with(thread(inside("", (row2, "核准"), (row2 + 2, "退回"))))
        check("3c: a bare 核准 under a row names no number: the restate request, not a guess",
              (bare_in["delivered"], bare_in.get("send", {}).get("args", {}).get("body", "").startswith(RESTATE_HEAD)),
              ("reply-unreadable", True))
        check("3c: the quoted mail alone, its examples and rows untouched, is no answer",
              apply_with(thread(inside("")))["delivered"], "no-reply-yet")
        check("3c: no line of the quoted mail reads as a decision on its own",
              [x for x in ql if x.strip(">").strip() and has_instruction(x) and not raises(parse_reply, x, 5)], [])
        typed = apply_with(thread(inside("全部核准", (row2, "> 退回 3"))))
        check("3b: a > line the owner typed inside the quote is read", decided(typed)[:4], ("recheck", [1, 2, 4, 5], [3], []))
        check("3b: a > line above the quoted mail's first line, found word for word in the mail: asked",
              apply_with(thread(inside("全部核准", (4, "> 退回 2"))))["delivered"], "reply-unreadable")
        retyped = apply_with(thread(inside("全部核准", (row2, "> 退回 2"))))
        check("3b: a > line inside the quote that stands word for word in the mail (its example 退回 2): asked",
              (retyped["delivered"], "分不出是你寫的還是原信的" in retyped.get("send", {}).get("args", {}).get("body", "")),
              ("reply-unreadable", True))
        edited = list(ql)
        edited[row2] += " 核准"
        check("3c: a quoted row the owner edited is read, and asked about",
              apply_with(thread(R("全部核准" + "\n".join(edited))))["delivered"], "reply-unreadable")
        cut = ql[:row2 - 3] + ql[row2:]
        check("3c: a quote cut in the middle: the rest is read as the owner's, and asked about",
              apply_with(thread(R("全部核准" + "\n".join(cut))))["delivered"], "reply-unreadable")
        check("3c: a quote cut at its end is still the quote",
              decided(apply_with(thread(R("全部核准" + "\n".join(ql[:row2])))))[:4], ("recheck", [1, 2, 3, 4, 5], [], []))
        check("3b: a > line above the attribution is read", decided(apply_with(thread(R("全部核准\n> 退回 2" + quoted_lf))))[:4],
              ("recheck", [1, 3, 4, 5], [2], []))
        check("3b: a hedge on a > line above the attribution: asked",
              apply_with(thread(R("全部核准\n> 第 2 件先不要" + quoted_lf)))["delivered"], "reply-unreadable")
        apple_q = "\n\n> On 15 Oct 2026, at 20:43, %s wrote:\n>\n" % owner + "\n".join("> " + x for x in gm.split("\n"))
        apple_w = ("\n\n> On 15 Oct 2026, at 20:43, Peter Tu\n> wrote:\n>\n"
                   + "\n".join("> " + x for x in gm.split("\n")))
        check("an Apple Mail quote whose attribution wraps is the quote",
              decided(apply_with(thread(R("核准 1" + apple_w))))[:4], ("recheck", [1], [], [2, 3, 4, 5]))
        check("an Apple Mail quote (its attribution behind >) is the quote",
              decided(apply_with(thread(R("核准 1" + apple_q))))[:4], ("recheck", [1], [], [2, 3, 4, 5]))
        # the newest reply quotes the one before it, which quotes the mail: neither quote is read
        older = "全部核准" + quoted_lf
        newer = "退回 2" + gq(older, "On Sat, Oct 17, 2026 at 9:00 AM Peter Tu <%s> wrote:" % owner)
        check("a quoted earlier reply is no answer of the newer one",
              decided(apply_with(thread(R(older), R(newer, "Sat, 17 Oct 2026 09:30:00 +0800"))))[:4], ("recheck", [], [2], [1, 3, 4, 5]))
        signed = "全部核准" + quoted_lf + "\n-- \nPeter Tu\n0912 345 678"
        resigned = "核准 1" + gq(signed, "On Sat, Oct 17, 2026 at 9:00 AM Peter Tu <%s> wrote:" % owner)
        check("a quoted -- line, from an earlier reply's signature, is no one's words",
              decided(apply_with(thread(R(signed), R(resigned, "Sat, 17 Oct 2026 09:30:00 +0800"))))[:4],
              ("recheck", [1], [], [2, 3, 4, 5]))
        ann = R("我週末再看", "Sat, 17 Oct 2026 08:00:00 +0800", "Ann <ann@example.com>")
        check("a reply to the mail under a teammate's message: the quote is still the mail's",
              decided(apply_with(thread(ann, R("核准 1" + quoted_lf))))[:4], ("recheck", [1], [], [2, 3, 4, 5]))
        sigq = "全部核准\n\n[image: image.png]\n第 2 件先不要" + sig + quoted_lf
        check("3a: a hedge under a pasted image, above the signature and the quote: asked",
              apply_with(thread(R(sigq)))["delivered"], "reply-unreadable")
        check("3a: the signature above the quote, an answer inside it: the signature is cut, the answer read",
              decided(apply_with(thread(R(sig.strip("\n") + "\n" + "\n".join(ql[:row2] + ["退回 2"] + ql[row2:])))))[:4],
              ("recheck", [], [2], [1, 3, 4, 5]))
        check("a signature under the quote (Gmail's default place, after its -- line) is cut",
              decided(apply_with(thread(R("全部核准" + quoted_lf + "\n-- \nPeter Tu\n0912 345 678"))))[:4],
              ("recheck", [1, 2, 3, 4, 5], [], []))
        # the code review, round 1: a zh-CN or missing attribution, a short quoted message, a signature
        # that names the owner by the address's domain only
        check("a zh-CN attribution (写道：): the quote is still set aside",
              decided(apply_with(thread(R("全部核准" + gq(gm, "Peter Tu <%s> 于2026年10月15日周四 写道：" % owner)))))[:4],
              ("recheck", [1, 2, 3, 4, 5], [], []))
        check("no attribution at all: the > quote is still compared, not read",
              decided(apply_with(thread(R("全部核准\n\n" + "\n".join(ql[4:])))))[:4], ("recheck", [1, 2, 3, 4, 5], [], []))
        check("no attribution, a > line the owner typed above the quote: read",
              decided(apply_with(thread(R("全部核准\n> 退回 3\n\n" + "\n".join(ql[4:])))))[:4], ("recheck", [1, 2, 4, 5], [3], []))
        check("no attribution, a > line that is the mail's own example (退回 2): asked, never guessed",
              apply_with(thread(R("全部核准\n> 退回 2")))["delivered"], "reply-unreadable")
        short = R("退回 2 吧", "Sat, 17 Oct 2026 08:00:00 +0800", "Ann <ann@example.com>")
        check("a teammate's short message quoted whole is the quote, not the owner's words",
              decided(apply_with(thread(short, R("全部核准" + gq("退回 2 吧", "On Sat, Oct 17, 2026 Ann <ann@example.com> wrote:")))))[:4],
              ("recheck", [1, 2, 3, 4, 5], [], []))
        check("a logo signature naming neither the owner's address nor name is read: asked, never cut by guess",
              apply_with(thread(R("全部核准\n\n[image: Example]\nFounder · CEO\nexample.com" + quoted_lf)))["delivered"],
              "reply-unreadable")
        # the adversarial pass, round 1
        check("a bare Approved above the untouched quote approves every row",
              decided(apply_with(thread(R("Approved" + quoted_lf))))[:4], ("recheck", [1, 2, 3, 4, 5], [], []))
        for name, at in (("a bare Approved under row 1, nothing above", ((row2 - 1, "Approved"),)),
                         ("Approved under rows 1 and 3, row 2 left out", ((row2 - 1, "Approved"), (row2 + 2, "Approved"))),
                         ("approved, thanks under one row", ((row2 + 2, "approved, thanks"),)),
                         ("a bare Rejected under row 2", ((row2 + 1, "Rejected"),))):
            check("inside the quote, " + name + ": asked, never every row",
                  apply_with(thread(inside("", *at)))["delivered"], "reply-unreadable")
        check("Approved above the quote, a polite line inside it: asked (a bare word decides only alone)",
              apply_with(thread(inside("Approved", (row2, "謝謝"))))["delivered"], "reply-unreadable")
        trimmed = "退回 2" + gq("全部核准", "On Sat, Oct 17, 2026 at 9:00 AM Peter Tu <%s> wrote:" % owner)
        check("a newer reply whose quote of the older one is trimmed to 全部核准: asked, never read as the owner's",
              apply_with(thread(R(older), R(trimmed, "Sat, 17 Oct 2026 09:30:00 +0800")))["delivered"], "reply-unreadable")
        check("a quoted selection of the mail's example (> 核准 1 3): asked",
              apply_with(thread(R("退回 2" + gq("核准 1 3"))))["delivered"], "reply-unreadable")
        ann13 = R("核准 1 3", "Sat, 17 Oct 2026 08:00:00 +0800", "Ann <ann@example.com>")
        check("a teammate's quote-less 核准 1 3, quoted under the owner's thanks: no answer",
              apply_with(thread(ann13, R("OK 謝謝" + gq("核准 1 3", "On Sat, Oct 17, 2026 Ann <ann@example.com> wrote:"))))["delivered"],
              "no-reply-yet")
        ann_wait = R("第 2 件先等等", "Sat, 17 Oct 2026 08:00:00 +0800", "Ann <ann@example.com>")
        check("a line the owner typed without > marks is the owner's, though a teammate wrote the same",
              apply_with(thread(ann_wait, R("全部核准\n\nOn Sat, Oct 17, 2026 Ann <ann@example.com> wrote:\n\n第 2 件先等等")))["delivered"],
              "reply-unreadable")
        # the code review, round 2
        older_no = R("退回 2", "Sat, 17 Oct 2026 08:00:00 +0800")
        nested = "全部核准\n\n> 退回 2\n>\n> On Thu, Oct 15, 2026 at 8:43 PM <%s> wrote:\n>\n" % owner + "\n".join(">> " + x for x in gm.split("\n"))
        check("the reply's attribution deleted, a quoted reply's own attribution below: the quoted 退回 2 is never read as the owner's",
              apply_with(thread(older_no, R(nested, "Sat, 17 Oct 2026 09:30:00 +0800")))["delivered"], "reply-unreadable")
        check("a stray polite > line in a later thanks (謝謝 is also in the mail): no answer, the earlier reply still decides",
              decided(apply_with(thread(R("核准 1 3"), R("好的\n> 謝謝", "Sat, 17 Oct 2026 09:30:00 +0800"))))[:4],
              ("recheck", [1, 3], [], [2, 4, 5]))
        # the adversarial pass, round 2
        ann_says = R("我覺得第 2 件先等等", "Sat, 17 Oct 2026 08:00:00 +0800", "Ann <ann@example.com>")
        check("no attribution, a > line a teammate also wrote: asked, never set aside as her quote",
              apply_with(thread(ann_says, R("全部核准\n> 第 2 件先等等")))["delivered"], "reply-unreadable")
        ann3 = R("退回 3", "Sat, 17 Oct 2026 08:00:00 +0800", "Ann <ann@example.com>")
        check("no attribution, a short > line that is a teammate's whole message: asked",
              apply_with(thread(ann3, R("全部核准\n> 退回 3")))["delivered"], "reply-unreadable")
        check("an attribution over a quote of a message the thread does not hold: asked, never read as the owner's",
              apply_with(thread(R("ok thanks\n\nOn Sat, Oct 17, 2026 Ann <ann@example.com> wrote:\n\n> Approve all")))["delivered"],
              "reply-unreadable")
        check("a hedge under a pasted image that names the owner's domain is not cut as a signature",
              apply_with(thread(R("全部核准\n\n[image: 後台]\n第 2 件先不要，見 https://crm.example.com/deals" + quoted_lf)))["delivered"],
              "reply-unreadable")
        rj = apply_with(thread(R("Rejected" + quoted)))
        check("decision 2: a bare Rejected rejects every row", decided(rj)[:4], ("recheck", [], [1, 2, 3, 4, 5], []))
        check("decision 2: Rejected with a reason is asked about",
              apply_with(thread(R("Rejected, the dates are wrong" + quoted)))["delivered"], "reply-unreadable")
        # the decision: write the Proposals block, read it and the thread again, confirm, then write Updates
        th = thread(R("全部核准 退回 2" + gq(gm, "On Fri, Oct 16, 2026 Peter Tu wrote:")))
        if os.path.exists(dec):
            os.remove(dec)
        ok = apply_with(th)
        check("deciding a reply stamps it for the schedule",
              open(dec, encoding="utf-8").read().split()[2:] if os.path.exists(dec) else None,
              ["approved=1,3,4,5", "rejected=2"])
        check("decided: the Proposals block is written first, and only it",
              (ok["status"], ok["approved"], ok["rejected"], ok["pending"], [w["tab"] for w in ok["write"]]),
              ("recheck", [1, 3, 4, 5], [2], [], ["Proposals"]))
        out = json.load(open(ok["write"][0]["rows_path"], encoding="utf-8"))
        check("decided rows", len(out), 5)
        check("decision cells", out[1][12:15], ["退回", "2026-10-17T09:00:00+08:00", "退回"])
        check("shadow result", out[0][14], "would-apply")
        check("then: read the Proposals block and the thread again", [c["save"].rsplit("/", 1)[-1] for c in ok["then"]],
              ["pp-2.txt", "thread-2.txt"])
        conf = recheck(ok, th)
        check("the same reply on the re-read: confirm, then write the Updates block",
              (conf["status"], conf["delivered"], [w["tab"] for w in conf["write"]]),
              ("confirm", "shadow;4-approved;1-rejected;0-pending", ["Updates"]))
        check("shadow writes no Updates rows", json.load(open(conf["write"][0]["rows_path"], encoding="utf-8")), [])
        ca = conf["send"]["args"]
        check("the confirmation goes in the thread", (ca["thread_id"], ca["in_reply_to"], ca["body"].startswith(CONFIRM_HEAD)),
              ("abc123", "<r2@x>", True))
        check("the confirmation says what was recorded",
              ("核准：1、3、4、5" in ca["body"], "退回：2" in ca["body"], "10/17 09:00" in ca["body"]), (True, True, True))
        check("our confirmation reads back", confirmed_lists(ca["body"]), [[1, 3, 4, 5], [2]])
        # SKB-139: the same decision under the runner, through the block write itself. Its read-back of the
        # Proposals rows is the call apply then makes again (the same tool, the same args), so the one read
        # made after the write is saved to both files. On 13 Nov the read-back's path took pp-2.txt's place,
        # and apply stopped three times with the decision recorded and nothing confirmed.
        import capture as C
        runs = os.path.join(L.state_dir(), "runs")       # the runner saves only inside the state folder's runs
        cap = os.path.join(tmp, "capture-apply")
        os.makedirs(cap)
        ran = apply_with(th, base=runs)
        os.environ[L.CAPTURE_ENV] = cap
        try:
            L.register_calls(ran, cap)                   # as L.emit does when apply prints under the runner
            rows_path = ran["write"][0]["rows_path"]
            written = json.load(open(rows_path, encoding="utf-8"))
            blk = L.blk_start("Proposals", "2026-W42", rows_path, cfgp, "2026-10-17T10:05:20+08:00", runs)
            heads = {"Proposals!A1:%s1" % L.COLS["Proposals"]: [list(L.BLOCKS["Proposals"][1])],
                     "Weeks!A1:%s1" % L.weeks_end("Proposals"): [list(L.WEEKS_FULL[:20])]}
            feed(blk["calls"], lambda rng: heads.get(rng) or ledger_rows(rng, props=written))
            plan = L.blk_plan(blk["dir"])
            L.register_calls(plan, cap)
            reread, back = ran["then"][0], plan["readback"][0]
            check("runner: the block write reads back the very call apply then makes again",
                  L.call_key(back["tool"], back["args"]), L.call_key(reread["tool"], reread["args"]))
            saved = C.save({"tool_name": back["tool"], "tool_input": back["args"],
                            "tool_response": fmt("LED", back["args"]["range_name"], written)}, cap)
            check("runner: the read made after the write is saved to both files that wait on it (a zynkr-ops-weekly "
                  "from before SKB-139 saves it to rb.txt only: install both skills at the same version)",
                  sorted(os.path.basename(p) for p in saved), ["pp-2.txt", "rb.txt"])
            check("runner: the block write's check reads its own file", "commit" in L.blk_check(blk["dir"]), True)
            thread_call = ran["then"][1]
            C.save({"tool_name": thread_call["tool"], "tool_input": thread_call["args"],
                    "tool_response": json.dumps({"content": th, "analysis": {"excluded_drafts": 0}}, ensure_ascii=False)},
                   cap)
            try:
                done = a_decide(ran["dir"], "2026-10-17T10:06:00+08:00")
            except L.Refuse as e:
                done = {"status": "refused (%d)" % e.code, "delivered": str(e)}
            check("runner: apply reads both files and confirms", (done["status"], done["delivered"]),
                  ("confirm", "shadow;4-approved;1-rejected;0-pending"))
        finally:
            os.environ.pop(L.CAPTURE_ENV, None)
        refuses("a re-read before the write landed", 6, lambda: recheck(apply_with(th), th, written=prow))
        stale = [list(r) for r in out]                # an older write: everything approved
        for c in stale:
            c[12:15] = ["核准", "2026-10-17T08:00:00+08:00", "would-apply"]
        refuses("a re-read that finds an older decision", 6,
                lambda: recheck(apply_with(thread(R("退回 2"))), thread(R("退回 2")), written=stale))
        late = R("退回 3", "Sat, 17 Oct 2026 10:05:30 +0800")
        moved = recheck(apply_with(th), thread(R("全部核准 退回 2"), late))
        check("a reply sent while apply wrote replaces the one it wrote", (moved["status"], moved["rejected"], moved["pending"]),
              ("recheck", [3], [1, 2, 4, 5]))
        check("and that one is confirmed after its own write",
              recheck(moved, thread(R("全部核准 退回 2"), late), now="2026-10-17T10:07:00+08:00")["status"], "confirm")
        later = R("退回 4", "Sat, 17 Oct 2026 10:06:30 +0800")
        refuses("a third answer inside one run: the next look decides", 6,
                lambda: recheck(moved, thread(R("全部核准 退回 2"), late, later), now="2026-10-17T10:07:00+08:00"))
        # written but never confirmed: Weeks Q stays empty, so nothing reads as applied
        redo = apply_with(th, props=out)
        check("written, not confirmed: the next look decides again", redo["status"], "recheck")
        unsure = apply_with(thread(R("全部核准 退回 2"), R("等一下，先別套用", "Sat, 17 Oct 2026 09:30:00 +0800")), props=out)
        check("a written decision the owner then questions stays unconfirmed, and unapplied",
              (unsure["status"], "write" in unsure), ("waiting", False))
        conf_msg = R(confirm_body([1, 3, 4, 5], [2], [], None), "Sat, 17 Oct 2026 09:10:00 +0800", owner)
        # a teammate on the 【週結】 thread cannot confirm, restate or approve anything
        forged = R(confirm_body([1, 2, 3, 4, 5], [], [], None), "Sat, 17 Oct 2026 09:05:00 +0800",
                   "Ann <ann@example.com>")
        check("a confirmation from anyone but the owner is not one",
              apply_with(thread(forged))["delivered"], "no-reply-yet")
        after = R("全部退回", "Sat, 17 Oct 2026 11:00:00 +0800")
        check("confirmed and applied: later replies change nothing",
              apply_with(thread(R("全部核准 退回 2"), conf_msg, after), weeks=applied_row, props=out)["delivered"],
              "already-applied;Weeks!Q4")
        finish = apply_with(thread(R("全部核准 退回 2"), conf_msg, after), props=out)
        check("confirmed, the Updates write missing: only that write is left",
              (finish["status"], [w["tab"] for w in finish["write"]]), ("ok", ["Updates"]))
        check("a confirmation the Proposals block disagrees with fails",
              apply_with(thread(R("全部核准 退回 2"), conf_msg))["delivered"], "confirmation-disagrees-with-the-Proposals-block")
        two = apply_with(thread(R("全部核准"), R("退回 2", "Sat, 17 Oct 2026 09:10:00 +0800")))
        check("before the confirmation, a newer reply replaces an older one",
              (two["approved"], two["rejected"], two["pending"]), ([], [2], [1, 3, 4, 5]))
        thanks = apply_with(thread(R("核准 1 3"), R("謝謝 Peter", "Sat, 17 Oct 2026 09:10:00 +0800")))
        check("thanks after a reply changes nothing", (thanks["status"], thanks["approved"]), ("recheck", [1, 3]))
        hedge = apply_with(thread(R("全部核准"), R("等一下，先別套用", "Sat, 17 Oct 2026 09:10:00 +0800")))
        check("a hedge after a reply is read, and asked about", hedge["delivered"], "reply-unreadable")
        # the reply quotes the approval mail, whose own grammar line holds 全部核准 and 退回 2
        quoted = "核准 1" + gq(gm, "On Fri, Oct 16, 2026 at 10:21 AM Peter Tu <%s>\nwrote:" % owner)
        partial = apply_with(thread(R(quoted)))
        check("unmentioned rows stay pending", partial["pending"], [2, 3, 4, 5])
        check("an unmentioned row is written 未回覆",
              json.load(open(partial["write"][0]["rows_path"], encoding="utf-8"))[1][12:15], ["未回覆", "", "未回覆"])
        check("the quoted mail decides nothing", (partial["approved"], partial["rejected"]), ([1], []))
        undated = apply_with(thread(R("全部核准", "(unknown date)")))
        check("an undated reply takes the run's time",
              json.load(open(undated["write"][0]["rows_path"], encoding="utf-8"))[0][13], "2026-10-17T10:05:00+08:00")
        check("only the owner's reply counts",
              apply_with(thread(R("全部核准", frm="someone@else.example")))["delivered"], "no-reply-yet")

        # SKB-170: the loop run by an account that is not the owner (`owner_account`). The 【週結】 is the
        # running account's mail, the reply that decides is the owner's, and the marker messages in the
        # thread are the running account's own. Neither speaks for the other.
        runner = "runner@example.org"
        bot = "Zynkr Ops <%s>" % runner

        def config2(mode):
            config(mode)
            raw2 = json.load(open(cfgp, encoding="utf-8"))
            raw2.update(google_account=runner, owner_account=owner)
            json.dump(raw2, open(cfgp, "w"))

        config2("shadow")
        try:
            first2 = msg(1, bot, "Fri, 16 Oct 2026 10:21:00 +0800", flat)
            th2 = thread(R("全部核准 退回 2"), first=first2)
            ok2 = apply_with(th2)
            check("two accounts: the owner's reply decides", (ok2["status"], ok2.get("approved"), ok2.get("rejected")),
                  ("recheck", [1, 3, 4, 5], [2]))
            check("two accounts: the re-reads are made as the running account",
                  sorted({c["args"]["user_google_email"] for c in ok2.get("then", [])}), [runner])
            conf2 = recheck(ok2, th2)
            c2 = conf2.get("send", {}).get("args", {})
            check("two accounts: the confirmation is sent as the running account, to the owner, in the thread",
                  (conf2["status"], c2.get("user_google_email"), c2.get("to"), c2.get("thread_id"),
                   str(c2.get("body", "")).startswith(CONFIRM_HEAD)), ("confirm", runner, owner, "abc123", True))
            check("two accounts: the running account's own words are no reply",
                  apply_with(thread(R("全部核准", frm=bot), first=first2))["delivered"], "no-reply-yet")
            done2 = apply_with(thread(R("全部核准 退回 2"),
                                      R(confirm_body([1, 3, 4, 5], [2], [], None), "Sat, 17 Oct 2026 09:10:00 +0800", bot),
                                      first=first2), props=out)
            check("two accounts: the running account's confirmation is final",
                  (done2["status"], done2["delivered"]), ("ok", "confirmed;recording-applied"))
            check("two accounts: a confirmation in the owner's name is not this run's",
                  apply_with(thread(R("全部核准 退回 2"), conf_msg, first=first2), props=out)["status"], "recheck")
            ask2 = apply_with(thread(R("除了 2 都核准"), R(restate_body("x", 5), "Sat, 17 Oct 2026 09:05:00 +0800", bot),
                                     first=first2))
            check("two accounts: the running account's restate request is seen", (ask2["delivered"], "send" in ask2),
                  ("asked-to-restate", False))
            ask3 = apply_with(thread(R("除了 2 都核准"), asked, first=first2))
            check("two accounts: a restate request in the owner's name is not this run's, so one is still sent",
                  (ask3["delivered"], "send" in ask3, ask3.get("send", {}).get("args", {}).get("to")),
                  ("reply-unreadable", True, owner))
            check("two accounts: a teammate still decides nothing",
                  (apply_with(thread(R("全部核准", frm="Ann <ann@example.com>"), first=first2))["delivered"],
                   apply_with(thread(forged, first=first2))["delivered"]), ("no-reply-yet", "no-reply-yet"))
            # the mail itself: to the team, the owner's copy, the owner named as the one who decides
            two_dir = os.path.join(tmp, "two-mail")
            shutil.copytree(st["dir"], two_dir)
            wm = write_mail(dict(L.load_run(two_dir), dir=two_dir, account=runner, owner=owner), rows)
            check("two accounts: the 【週結】 goes to the team, copies the owner and never the runner, and reads as before",
                  (wm["mail"]["to"], wm["mail"]["bcc"], wm["sent_search"]["args"]["user_google_email"],
                   flat_text(open(wm["mail"]["body_path"], encoding="utf-8").read()) == flat),
                  ("team@example.com", owner, runner, True))
        finally:
            config("shadow")
        # this skill installed ahead of the core: no `owner_of` there, and the running account is the owner
        two_run = {"account": runner, "owner": owner}
        check("the owner comes from the core", owner_of(two_run), owner)
        core_owner = L.owner_of
        del L.owner_of
        try:
            check("a core from before SKB-170: the running account is the owner, and nothing breaks",
                  owner_of(two_run), runner)
        finally:
            L.owner_of = core_owner
        nothing = apply_with(thread(), weeks=weeks_row)
        check("nothing recorded yet: apply waits, so a caught-up 【週結】 is still applied",
              (nothing["status"], nothing["delivered"]), ("waiting", "nothing-proposed-yet"))
        none = apply_with(thread(), props=[])
        check("no proposals: only the Updates block", (none["delivered"], [w["tab"] for w in none["write"]]),
              ("no-proposals", ["Updates"]))
        refuses("a thread for another subject", 3, lambda: apply_with(T % ("abc123", subject_for("2026-W41", 5), 1, first)))
        refuses("a saved thread that is another thread", 3, lambda: apply_with(thread(tid="fff999")))
        # the owner decides on the mail that was sent, about the rows it showed
        short = apply_with(thread(first=msg(1, owner, "Fri, 16 Oct 2026 10:21:00 +0800", flat.replace("4#1.03", ""))))
        check("a mail that is not the one sent fails", short["delivered"], "approval-mail-differs;not-the-mail-sent")
        edited = [list(r) for r in prow]
        edited[0][7] = "2026-12-31"
        check("a Proposals block edited after the mail fails", apply_with(thread(), props=edited)["delivered"],
              "proposals-changed;Proposals-block-edited-after-the-mail")
        decisions[0][3] = "1.01 改到 11/15 交（會後補充）"           # an evidence row edited after propose
        check("an evidence row edited after the mail does not stop a recorded thread",
              apply_with(thread(R("核准 2")))["approved"], [2])
        # no thread recorded: the search finds it (the mail is then rendered again from the Ledger), none, or two
        os.remove(thread_state_path("2026-W42"))
        check("found by search after an evidence row changed: the rendered mail differs",
              apply_with(thread(R("核准 2")), search=found(q5, "abc123"))["delivered"], "approval-mail-differs;values")
        decisions[0][3] = "1.01 改到 11/15 交"
        none = apply_with(thread(), search="No messages found for query: '%s'" % q5)
        check("rows recorded, no approval mail yet: apply waits for a caught-up 【週結】",
              (none["status"], none["delivered"]), ("waiting", "approval-mail-not-sent-yet"))
        refuses("two candidate threads", 3, lambda: apply_with(thread(), search=found(q5, "aaa111", "bbb222")))
        check("found by search, then decided", apply_with(thread(R("核准 2")), search=found(q5, "abc123"))["approved"], [2])
        changed = apply_with(thread(first=msg(1, owner, "Fri, 16 Oct 2026 10:21:00 +0800",
                                              flat.replace("2026-11-15", "2026-12-15"))), search=found(q5, "abc123"))
        check("found by search, a value changed: fails", changed["delivered"], "approval-mail-differs;values")
        short2 = apply_with(thread(first=msg(1, owner, "Fri, 16 Oct 2026 10:21:00 +0800", flat.replace("4#1.03", ""))),
                            search=found(q5, "abc123"))
        check("found by search, a row missing: names it", short2["delivered"], "approval-mail-differs;4#1.03")
        check("an unknown mode is shadow", apply_mode({"routine": {"apply_mode": "Live"}}), "shadow")

        # live (SKB-091 AC-17): the confirmation goes first; the write follows, cell by cell
        write_state(thread_state_path("2026-W42"), json.dumps(approval, ensure_ascii=False))
        config("live")
        check("a week proposed in shadow is applied in shadow after apply_mode turns live",
              apply_with(th)["delivered"].split(";")[0], "shadow")
        write_state(thread_state_path("2026-W42"), json.dumps(dict(approval, mode="live"), ensure_ascii=False))
        okl = apply_with(th)
        check("live: a decided row says to-apply", json.load(open(okl["write"][0]["rows_path"], encoding="utf-8"))[0][14],
              "to-apply")
        confl = recheck(okl, th)
        check("live: the confirmation, then the tracker's size; no Updates yet",
              (confl["status"], confl["delivered"], "write" in confl, [c["save"].rsplit("/", 1)[-1] for c in confl["then"]]),
              ("confirm", "live;4-approved;1-rejected;0-pending", False, ["lti.txt"]))
        check("live: the confirmation says it writes now", "現在寫進總表" in confl["send"]["args"]["body"], True)
        check("live: our confirmation reads back", confirmed_lists(confl["send"]["args"]["body"]), [[1, 3, 4, 5], [2]])
        conf_live = R(confirm_body([1, 3, 4, 5], [2], [], None, True), "Sat, 17 Oct 2026 09:10:00 +0800", owner)
        os.remove(dec)
        again_l = apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)
        check("a confirmed reply is stamped decided too",
              open(dec, encoding="utf-8").read().split()[1:] if os.path.exists(dec) else None,
              ["reply=confirmed", "approved=1,3,4,5", "rejected=2"])
        check("live, confirmed in an earlier look: the write is what is left",
              (again_l["status"], again_l["delivered"], len(L.load_run(again_l["dir"])["live"]["rows"])),
              ("live", "confirmed;writing", 4))
        refuses("live-plan before live-pages", 2, live_plan, again_l["dir"])

        def sheet_src(rows_):
            def src(rng):
                m = re.match(r"^'?H2'?!A(\d+):M(\d+)$", rng)
                return [list(r) for r in rows_[int(m.group(1)) - 1:int(m.group(2))]]
            return src

        def live_run(dirpath, sheet, size=(60, 13)):
            run_ = L.load_run(dirpath)
            open(os.path.join(dirpath, "lti.txt"), "w").write(info("TRK", {"H2": size}))
            lp = live_pages(dirpath)
            for c in lp["calls"]:
                open(c["save"], "w", encoding="utf-8").write(fmt("TRK", c["args"]["range_name"], sheet_src(sheet)(c["args"]["range_name"])))
            return run_, live_plan(dirpath)

        def land(sheet, plan, notes=True):
            """What the writes do to the tracker: resize, values, then the 備註 appends."""
            s = [list(r) for r in sheet]
            if plan["resize"]:
                s += [[""] * 13 for _ in range(plan["resize"]["args"]["insert_rows"])]
            for w in plan["writes"]:
                m = re.match(r"^'?H2'?!([A-M])(\d+)(?::M\d+)?$", w["args"]["range_name"])
                col, r = "ABCDEFGHIJKLM".index(m.group(1)), int(m.group(2))
                while len(s) < r:
                    s.append([""] * 13)
                for j, v in enumerate(w["args"]["values"][0]):
                    s[r - 1] = L.pad(s[r - 1], 13)
                    s[r - 1][col + j] = v
            for cmd in plan["notes"] if notes else []:
                job = json.load(open(shlex.split(cmd)[-1], encoding="utf-8"))
                r = int(job["cell"][1:])
                assert s[r - 1][12] == job["expect"], (s[r - 1][12], job["expect"])
                s[r - 1][12] = with_line(job["expect"], job["line"])
            return s

        def read_back(dirpath, plan, sheet):
            for c in plan["then"]:
                open(c["save"], "w", encoding="utf-8").write(fmt("TRK", c["args"]["range_name"], sheet_src(sheet)(c["args"]["range_name"])))
            return live_check(dirpath, "2026-10-17T10:30:00+08:00")

        sheet = [list(r) for r in tracker]
        run_l, plan = live_run(confl["dir"], sheet)
        check("live: one write per field, each the way its column needs",
              [(w["args"]["range_name"], w["args"]["value_input_option"], w["args"]["values"]) for w in plan["writes"]],
              [("'H2'!K2", "USER_ENTERED", [["2026-11-15"]]), ("'H2'!L4", "RAW", [["完成"]]), ("'H2'!L6", "RAW", [["進行中"]])])
        check("live: 備註 goes through the one named script, never a value write",
              ([os.path.basename(shlex.split(c)[1]) for c in plan["notes"]], plan["resize"]), (["notes_append.py"], None))
        job = json.load(open(shlex.split(plan["notes"][0])[-1], encoding="utf-8"))
        check("live: the note job says what the cell must hold, and the one line it gains",
              (job["cell"], job["expect"], job["line"]), ("M4", "跟 Ann 確認", "10/15 會議：交付給客戶"))
        check("live: every touched row is read back", [c["args"]["range_name"] for c in plan["then"]],
              ["'H2'!A2:M2", "'H2'!A4:M4", "'H2'!A6:M6"])
        landed = land(sheet, plan)
        lc = read_back(confl["dir"], plan, landed)
        ups = json.load(open(lc["write"][0]["rows_path"], encoding="utf-8"))
        check("live: read back, then one Updates row per change",
              (lc["status"], lc["delivered"], [(u[3], u[5], u[6], u[7]) for u in ups]),
              ("ok", "live;4-applied;0-skipped",
               [("1.01", "結束", "2026-10-31", "2026-11-15"), ("1.03", "狀態", "進行中", "完成"),
                ("1.03", "備註", "跟 Ann 確認", "跟 Ann 確認\n10/15 會議：交付給客戶"), ("1.10", "狀態", "未開始", "進行中")]))
        check("live: an Updates row is the full width, with the cycle and the proposal number",
              (len(ups[0]), ups[0][2], ups[0][13]), (len(L.UPDATES_HEADER), "2026H2", "1"))
        check("live: an Updates row names where its change came from, the meeting or the harvest alone",
              (ups[0][10], ups[3][10]), ("會議", "收成"))
        bad = [list(r) for r in landed]
        bad[1][10] = "2026-11-16"
        check("live: a cell that reads back differently stops it; nothing is recorded",
              (lambda r: (r["status"], "write" in r, r["problems"][0][:20]))(read_back(confl["dir"], plan, bad)),
              ("failed", False, "#1.01 row 2: 結束 read"))
        # a second attempt after the write landed: nothing to write, every cell only read back
        again2 = apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)
        _, plan2 = live_run(again2["dir"], landed)
        check("live: a re-run writes nothing it already wrote", (plan2["writes"], plan2["notes"], plan2["skipped"]),
              ([], [], []))
        check("…and records the same changes once it has read them back",
              read_back(again2["dir"], plan2, landed)["delivered"], "live;4-applied;0-skipped")
        # a cell someone edited by hand since propose is skipped, never overwritten
        hand = [list(r) for r in sheet]
        hand[1][10] = "2026-12-01"
        hand[5][11] = "暫停"
        again3 = apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)
        _, plan3 = live_run(again3["dir"], hand)
        check("live: hand-edited cells are skipped and said",
              ([(s["#"], s["欄位"], s["why"][:23]) for s in plan3["skipped"]], [w["args"]["range_name"] for w in plan3["writes"]]),
              ([("1.01", "結束", "edited by hand since th"), ("1.10", "狀態", "edited by hand since th")], ["'H2'!L4"]))
        check("…and counted in the receipt", read_back(again3["dir"], plan3, land(hand, plan3))["delivered"],
              "live;2-applied;2-skipped")

        # 新增 and 放棄, planned straight from approved rows (the grid is full: it grows first)
        again4 = apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)
        run4 = L.load_run(again4["dir"])
        run4["live"]["rows"] = [r[:12] + ["核准", "2026-10-17T09:00:00+08:00", "to-apply"] for r in nrows]
        L.save_run(run4)
        _, plan4 = live_run(again4["dir"], sheet, size=(6, 13))
        check("live: a full grid grows by exactly the rows 新增 needs, on the tracker's own tab",
              plan4["resize"]["args"], {"user_google_email": "peter_tu@example.com", "spreadsheet_id": "TRK",
                                        "sheet_name": "H2", "insert_rows": 2})
        check("live: 新增 writes whole rows below the last one, owner as text, 未開始",
              [(w["args"]["range_name"], w["args"]["value_input_option"], w["args"]["values"][0]) for w in plan4["writes"]
               if w["args"]["range_name"].endswith(":M7") or w["args"]["range_name"].endswith(":M8")],
              [("'H2'!A7:M7", "RAW", ["1.11", "1.0 M", "1.1 S", "回報管道", "", "", "", "Ann", "", "", "", "未開始", ""]),
               ("'H2'!A8:M8", "RAW", ["1.12", "1.0 M", "1.1 S", "整理名單", "", "", "", "Bob Wu", "", "", "", "未開始", ""])])
        job4 = [json.load(open(shlex.split(c)[-1], encoding="utf-8")) for c in plan4["notes"]]
        check("live: 放棄 sets 狀態 and appends its dated line; the row stays",
              ([w["args"]["range_name"] for w in plan4["writes"] if w["args"]["values"] == [["放棄"]]],
               [(j["cell"], j["line"]) for j in job4]),
              (["'H2'!L3"], [("M3", "10/15 放棄：不做了，改外包")]))
        lc4 = read_back(again4["dir"], plan4, land(sheet, plan4))
        check("live: 新增 and 放棄 read back", (lc4["status"], lc4["delivered"]), ("ok", "live;5-applied;0-skipped"))
        taken = land(sheet, plan4)
        taken[6][3] = "別的項目"                               # #1.11 now names something else
        run4["live"].pop("planned", None)
        L.save_run(run4)
        _, plan5 = live_run(again4["dir"], taken, size=(8, 13))
        check("live: a # taken since the proposal is skipped", [(s["#"], s["why"][:15]) for s in plan5["skipped"]],
              [("1.11", "#1.11 was taken")])

        # a 放棄 whose 狀態 an earlier look wrote, and not its line: only the line is planned
        half = [list(r) for r in sheet]
        half[2][11] = "放棄"
        L.save_run(run4)
        _, plan6 = live_run(again4["dir"], half, size=(6, 13))
        job6 = [json.load(open(shlex.split(c)[-1], encoding="utf-8")) for c in plan6["notes"]]
        check("live: a half-applied 放棄 plans its line, not its 狀態 again, and is no hand edit",
              ([w["args"]["range_name"] for w in plan6["writes"] if w["args"]["values"] == [["放棄"]]],
               [(j["cell"], j["expect"], j["line"]) for j in job6], plan6["skipped"]),
              ([], [("M3", half[2][12], "10/15 放棄：不做了，改外包")], []))
        check("…and it reads back whole", read_back(again4["dir"], plan6, land(half, plan6))["delivered"],
              "live;5-applied;0-skipped")
        # …and when notes_append.py could not add that line: 狀態 is recorded alone, the line is named
        write_state(job6[0]["refused_path"], json.dumps({"cell": "M3", "expect": job6[0]["expect"],
                                                       "line": job6[0]["line"], "why": "an emoji"}, ensure_ascii=False))
        L.save_run(run4)
        _, plan9 = live_run(again4["dir"], half, size=(6, 13))
        check("live: a 放棄 whose line was refused: no write for it, its line skipped and named",
              ([w["args"]["range_name"] for w in plan9["writes"] if w["args"]["values"] == [["放棄"]]], plan9["notes"],
               [(s["#"], s["欄位"], s["why"][:24]) for s in plan9["skipped"]]),
              ([], [], [("1.02", "狀態", "notes_append.py could no")]))
        lc9 = read_back(again4["dir"], plan9, land(half, plan9))
        ups9 = json.load(open(lc9["write"][0]["rows_path"], encoding="utf-8"))
        check("…its 狀態 recorded alone, without the line that did not land",
              (lc9["delivered"], [u[7] for u in ups9 if u[3] == "1.02"]), ("live;5-applied;1-skipped", ["放棄"]))
        fixed = [list(r) for r in half]
        fixed[2][12] = "改過"
        L.save_run(run4)
        _, plan12 = live_run(again4["dir"], fixed, size=(6, 13))
        check("…once someone changes that cell, the refusal no longer holds: the line is planned on what it holds",
              ([json.load(open(shlex.split(c)[-1], encoding="utf-8"))["expect"] for c in plan12["notes"]], plan12["skipped"]),
              (["改過"], []))
        os.remove(job6[0]["refused_path"])

        # a 備註 line whose note failed once is tried again, though its own approved 狀態 closed the item
        again5 = apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)
        _, plan7 = live_run(again5["dir"], sheet)
        job7 = json.load(open(shlex.split(plan7["notes"][0])[-1], encoding="utf-8"))
        stuck = land(sheet, plan7, notes=False)
        check("live: a 備註 line that did not land reads back differently in its look",
              read_back(again5["dir"], plan7, stuck)["status"], "failed")
        again6 = apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)
        _, plan8 = live_run(again6["dir"], stuck)
        check("…the next look plans only that line again, though the week's own 完成 closed #1.03",
              (plan8["writes"], [json.load(open(shlex.split(c)[-1], encoding="utf-8"))["cell"] for c in plan8["notes"]],
               plan8["skipped"]), ([], ["M4"], []))
        # a cell that can never take the line (a formula, a number, an emoji): the next look skips it
        write_state(job7["refused_path"], json.dumps({"cell": job7["cell"], "expect": job7["expect"],
                                                     "line": job7["line"], "why": "a formulaValue"}, ensure_ascii=False))
        again7 = apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)
        _, plan10 = live_run(again7["dir"], stuck)
        check("live: a 備註 line notes_append.py refused is skipped and named, not tried every look",
              (plan10["writes"], plan10["notes"], [(s["#"], s["欄位"], s["why"][:24]) for s in plan10["skipped"]]),
              ([], [], [("1.03", "備註", "notes_append.py could no")]))
        check("…and the week completes", read_back(again7["dir"], plan10, stuck)["delivered"], "live;3-applied;1-skipped")
        stale = [list(r) for r in stuck]
        stale[3][12] = "跟 Ann 確認（改過）"
        _, plan11 = live_run(apply_with(thread(R("全部核准 退回 2"), conf_live), props=out)["dir"], stale)
        check("…a refusal about another cell text decides nothing: the hand edit is said",
              [(s["#"], s["why"][:14]) for s in plan11["skipped"]], [("1.03", "edited by hand")])
        os.remove(job7["refused_path"])
        config("shadow")
    finally:
        os.environ.pop("ZYNKR_OPS_WEEKLY_STATE", None)
        shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print("proposals.py selftest: %d FAILED" % len(fails))
        for f in fails:
            print("  - " + f)
        return 1
    print("proposals.py selftest: all checks passed")
    return 0


MUTATIONS = [
    # SKB-179: the English grammar
    ("English keywords not read", [('KEYWORD = re.compile(r"核准|退回|(?<![a-z])(?:approved?|reject(?:ed)?|declined?)(?![a-z])", re.I)',
                                    'KEYWORD = re.compile(r"核准|退回")')]),
    ("an English rejection read as an approval", [("(approve if APPROVES.match(m.group(4)) else reject)",
                                                   '(approve if not m.group(4).startswith("退回") else reject)')]),
    ("a bare approved beside numbers approves everything", [("    if bare and (approve or reject or all_no):", "    if False:")]),
    ("a bare approve approves everything", [("|(approved(?![a-z]))|", "|(approved?(?![a-z]))|")]),
    # SKB-180: a bare Rejected, as strict as Approved
    ("a bare rejected not read", [("    all_no = all_no or bare_no\n", "")]),
    ("a bare rejected beside numbers rejects everything", [("    if bare_no and (approve or reject or all_ok or bare):", "    if False:")]),
    ("a bare rejected with a reason rejects everything", [("    if bare_no and talk is not None:", "    if False:")]),
    ("a bare reject rejects everything", [("|(rejected(?![a-z])))\"", "|(reject(?:ed)?(?![a-z])))\"")]),
    ("a bare declined rejects everything", [("|(rejected(?![a-z])))\"", "|(rejected|declined)(?![a-z]))\"")]),
    ("the restate request quotes the Chinese words alone", [("(MARKER, reason, GRAMMAR, GRAMMAR_EN, count)",
                                                             "(MARKER, reason, GRAMMAR, GRAMMAR, count)")]),
    ("any word joins two runs", [("{0,2}((%s)", "{0,2}(?:\\w+\\s*)?((%s)")]),
    ("a decision not stamped", [("    L.save_run(run)\n    stamp_decided(run, key, ok, no, now)\n", "    L.save_run(run)\n")]),
    ("a confirmation not stamped", [('        stamp_decided(run, "confirmed", ok, no, now)\n', "")]),
    # (name, [(old, new), ...]) — every pair is applied; each old text must occur exactly once
    ("a harvest line treated as a meeting row", [
        ('    meeting = [e for e in rows if e["ref"].startswith("Decisions!")]\n    for e in meeting:',
         '    meeting = [dict(e, 類型="決議", **{"關聯 #": num}) for e in rows]\n    for e in meeting:')]),
    # SKB-128: the harvest as evidence
    ("a waiting line counts as work done", [("        if e[\"kind\"] not in HARVEST_WORK:", "        if False:")]),
    ("a line tied to another item counts", [("        if e[\"item\"] != num:", "        if False:")]),
    ("the harvest alone at 高", [('    if alone and conf == "高":', "    if False:")]),
    ("完成 with work of the week still open", [("            if still:\n", "            if False:\n")]),
    ("a waiting line does not hold 完成 back", [('e["item"] == num and e["kind"] != "shipped")', 'e["item"] == num and e["kind"] == "moving")')]),
    ("only the cited lines hold 完成 back", [("            still = sorted(e[\"ref\"] for e in run[\"evidence\"].values()",
                                              "            still = sorted(e[\"ref\"] for e in work")]),
    ("the harvest alone pauses or reopens an item", [("        if alone and new not in HARVEST_ALONE:", "        if False:")]),
    ("完成 rests on a cited line that is still moving", [
        ('        if new == "完成" and any(e["kind"] != "shipped" for e in work):', "        if False:")]),
    ("the harvest overrules an item the meeting has rows about", [("            if said:\n", "            if False:\n")]),
    ("only the cited meeting rows count as the meeting's word", [
        ("            said = sorted(e[\"ref\"] for e in run[\"evidence\"].values()\n"
         "                          if e[\"ref\"].startswith(\"Decisions!\") and e[\"關聯 #\"] == num)",
         "            said = sorted(e[\"ref\"] for e in meeting)")]),
    ("a Ledger without the Harvest setup is read anyway", [
        ("    if li.get(\"Harvest\", (0, 0))[1] < len(L.HARVEST_HEADER):", "    if False:")]),
    ("the source never says 收成", [('    source = HARVEST_SOURCE if alone else "會議"', '    source = "會議"')]),
    ("an applied change loses the harvest as its source", [("                     c[10], c[1], c[13] or",
                                                            '                     "會議", c[1], c[13] or')]),
    ("the mail leaves the mark off", [('("<br>%s" % esc(HARVEST_MARK) if r[10] == HARVEST_SOURCE else "")', '("")')]),
    ("the mail never says what the mark means", [("    if any(r[10] == HARVEST_SOURCE for r in rows):\n", "    if False:\n")]),
    ("a 新增 may cite a harvest line", [("    if len(acts) != len(rows):\n", "    if False:\n")]),
    ("a line tied to no item is offered as evidence", [('"harvest": [e for e in harvest if e["item"]], "ambiguous_items"',
                                                        '"harvest": harvest, "ambiguous_items"')]),
    ("the Harvest read stops at its first page", [("    for a in range(first, last + 1, L.PAGE):\n        out.append((\"hv%d\"",
                                                   "    for a in range(first, first + 1, L.PAGE):\n        out.append((\"hv%d\"")]),
    ("a harvest row of another week is evidence", [("                if r[0] != run[\"week\"]:\n                    raise L.Refuse(3, \"Harvest row",
                                                    "                if False:\n                    raise L.Refuse(3, \"Harvest row")]),
    ("a plan counts as a delivery", [('e["類型"] == "決議" or (e["類型"] == "進度" and e["狀態"] == "完成")', 'True')]),
    ("end date without its decision", [('if not any(L.norm_date(e["期限"]) == date_norm(new) for e in meeting):',
                                        'if False:')]),
    ("note may be rewritten", [('if not new.startswith(cur + "\\n"):', "if False:")]),
    ("closed items proposed on", [('if it["狀態"] in TERMINAL:', 'if False:')]),
    ("an open question as evidence", [('if e["類型"] not in MEETING_KINDS:', 'if False:')]),
    ("another item's decision as evidence", [('if e["關聯 #"] != num:', 'if False:')]),
    ("a done-word slips into 備註", [('DONE_WORDS = re.compile(r"完成|做完|結案|上線|shipped|done", re.I)',
                                     'DONE_WORDS = re.compile(r"完成|做完|結案", re.I)')]),
    ("a multi-line reason", [('if not why or len(why) > 160 or "\\n" in why or "\\r" in why:',
                              'if not why or len(why) > 160:')]),
    ("too much evidence", [("if len(refs) > MAX_REFS:", "if False:")]),
    ("date formats compared as text", [("if (L.norm_date(new) or new) == (L.norm_date(cur) or cur):", "if new == cur:")]),
    ("a mail too long to read back", [("if len(flat) > MAIL_TEXT_MAX:", "if False:")]),
    ("unmentioned rows approved", [('c[12] = "核准" if n in ok else ("退回" if n in no else "未回覆")',
                                    'c[12] = "退回" if n in no else "核准"')]),
    ("contradiction accepted", [("both = sorted(approve & reject)", "both = []")]),
    ("out-of-range number accepted", [("bad = sorted(x for x in nums if not 1 <= x <= count)", "bad = []")]),
    ("talk beside an approval ignored", [("if talk is not None and (approve or all_ok):", "if False:")]),
    ("a phone line takes any words", [('從我的\\s*[A-Za-z][A-Za-z0-9]*\\s*傳送', '從我的\\s*\\S+\\s*傳送'),
                                      ('sent from my [A-Za-z][A-Za-z0-9]*', 'sent from my \\S+')]),
    ("a question read as an answer", [("if asks(t):\n        raise Unreadable", "if False:\n        raise Unreadable")]),
    ("text after the numbers ignored", [("if pos == 0 or not polite(c[pos:], names):", "if pos == 0:")]),
    ("numbers without a keyword skipped", [('if not (KEYWORD.search(c) or re.search(r"\\d", c) or CN_NUM.search(c)):',
                                            "if not KEYWORD.search(c):")]),
    ("the signature read", [('if line == "-- ":', "if False:")]),
    ("any dash line taken for a signature", [('if line == "-- ":', 'if line.strip() in ("--", "—"):')]),
    ("a thread read unchecked", [('        raise L.Refuse(3, "missing saved result: %s" % path)\n    L.check_saved(path)\n    raw = open(path',
                                 '        raise L.Refuse(3, "missing saved result: %s" % path)\n    raw = open(path')]),
    ("a cut-off thread passed on", [('        except ValueError as e:\n            # SKB-118: on 7 Nov a hand copy cut',
                                     '        except ValueError as e:\n            obj = None\n        if False:\n            # SKB-118: on 7 Nov a hand copy cut')]),
    ("a Gmail signature read", [("        if any(x and x.lower() in tail.lower() for x in ident):\n            cut = i",
                                 "        if False:\n            cut = i")]),
    ("an image cuts whatever follows", [("if IMAGE_FILE.search(IMAGE_ALT.match(tail).group(1)) or KEYWORD.search(tail):",
                                         "if False:")]),
    # SKB-180 3a: a pasted image is no signature; the signature names the owner; the last logo cuts
    ("a pasted image cuts the text under it", [("if IMAGE_FILE.search(IMAGE_ALT.match(tail).group(1)) or KEYWORD.search(tail):",
                                                "if KEYWORD.search(tail):")]),
    ("a logo that names no owner cuts", [("        if any(x and x.lower() in tail.lower() for x in ident):", "        if True:")]),
    ("the first logo cuts, not the last", [("            cut = i\n", "            cut = i if cut is None else cut\n")]),
    ("a link's ? asks", [('    return bool(QUESTION.search(LINK.sub(" ", t)))', '    return bool(QUESTION.search(t))')]),
    ("a link eats the ? that ends it", [("|\\?(?=[^\\s<>\\u0080-\\uffff]))+", "|\\?)+")]),
    ("a link eats a full-width ？", [("(?:[^\\s<>?\\u0080-\\uffff]|", "(?:[^\\s<>?]|")]),
    ("CR kept in a reply", [('    lines = text.replace("\\r\\n", "\\n").replace("\\r", "\\n").translate(DIGITS).split("\\n")',
                             '    lines = text.translate(DIGITS).split("\\n")')]),
    ("a wrapped zh attribution kept", [("while j > 0 and i - j < 3 and ATTRIB_PART.search(unmarked(lines[j - 1])):",
                                        "while False:")]),
    ("quoted text parsed", [('            replies.append((m, ((top + "\\n\\n" + inside).strip(), inside, doubt)))',
                             '            replies.append((m, (m["body"], inside, doubt)))')]),
    # SKB-180 3b: a ">" line above the attribution is the owner's
    ("a > line ends the reply", [("        if QUOTE_HEAD.search(s):\n            j = i",
                                  "        if line.lstrip().startswith(\">\"):\n            return i, len(lines), \"header\"\n"
                                  "        if QUOTE_HEAD.search(s):\n            j = i")]),
    ("a > line's marks kept", [('    return "\\n".join(QUOTE_MARK.sub("", x) for x in lines)', '    return "\\n".join(lines)')]),
    ("Apple Mail's quoted attribution missed", [('    return QUOTE_MARK.sub("", line).strip()', "    return line.strip()")]),
    # SKB-180 3c: the owner's lines inside the quote, never the quote's
    ("nothing under the attribution read", [('    if kind in ("reply", "bare"):\n        rest', '    if False:\n        rest')]),
    ("the whole quote read as the owner's", [('        quote = quoted_lines(rest, refs if kind == "reply" else refs[:1])',
                                              "        quote = set()")]),
    ("a line found anywhere in the mail taken for the quote (after the run)",
     [("        if refs[r].startswith(sq[i], end):", "        if sq[i] in refs[r]:")]),
    ("a line found anywhere in the mail taken for the quote (before the run)",
     [("        if refs[r].endswith(sq[i], 0, start):", "        if sq[i] in refs[r]:")]),
    ("only the newest message compared", [("        for r in range(len(refs) - 1, -1, -1):", "        for r in range(len(refs) - 1, len(refs) - 2, -1):")]),
    # the code review, round 1
    ("a zh-CN attribution missed", [('QUOTE_HEAD = re.compile(r"(wrote:|[寫写]道[:：])\\s*$")', 'QUOTE_HEAD = re.compile(r"(wrote:|寫道[:：])\\s*$")')]),
    ("no attribution: the quote read", [('        if QUOTE_MARK.match(line):\n            return i, i, "bare"', '        if False:\n            return i, i, "bare"')]),
    ("a short message quoted whole read as the owner's", [("                if n and end == len(refs[r]) and (best is None or n > best[0]):",
                                                           "                if False:")]),
    ("a short line anchors anywhere", [("                n, end = forward(ci, r, 0) if refs[r].startswith(t) else (0, 0)\n                if n and end == len(refs[r]) and",
                                        "                at = refs[r].find(t)\n                n, end = forward(ci, r, at) if at >= 0 else (0, 0)\n                if n and")]),
    ("a capital [Image: crashes", [('IMAGE_ALT = re.compile(r"\\s*\\[image:\\s*([^\\]]*)", re.I)', 'IMAGE_ALT = re.compile(r"\\s*\\[image:\\s*([^\\]]*)")')]),
    # the code review, round 2
    ("a quoted message's own attribution taken for the reply's", [('        if first is not None and first < j and QUOTE_MARK.match(lines[at]):', "        if False:")]),
    ("a polite > line raises doubt", [("        doubt = next((x for x in inside if QUOTE_MARK.match(x) and not polite(unmarked(x), ident)",
                                       "        doubt = next((x for x in inside if QUOTE_MARK.match(x)")]),
    # the adversarial pass, round 2
    ("no attribution: a teammate's line set aside as quote", [('refs if kind == "reply" else refs[:1])', "refs)")]),
    ("a quote of a message not in the thread read", [('        if kind == "reply" and not quote and doubt is None:', "        if False:")]),
    # the adversarial pass, round 1
    ("a bare word inside the quote decides every row", [("    if (bare or bare_no) and not bare_ok:", "    if False:")]),
    ("a > line found in the mail read as the owner's", [("        if doubt:\n            raise Unreadable(", "        if False:\n            raise Unreadable(")]),
    ("a line without > marks taken for the quote", [("if t and QUOTE_MARK.match(lines[i])]", "if t]")]),
    ("a domain names the owner", [("    return tuple(x for x in (addr, (name or \"\").strip().strip('\"')) if x)",
                                   "    return tuple(x for x in (addr, addr.rpartition(\"@\")[2], (name or \"\").strip().strip('\"')) if x)")]),
    ("Gmail's stars and list marks compared", [('SQUASH = re.compile(r"[\\s*>•\\-]+")', 'SQUASH = re.compile(r"\\s+")')]),
    ("a blank quoted line read", [("if i not in quote and (squash(x) or not QUOTE_MARK.match(x))], ident)",
                                  "if i not in quote], ident)")]),
    ("a signature under the quote read", [('        inside = sig_cut([x for i, x in enumerate(rest)',
                                           '        inside = (lambda xs, _: xs)([x for i, x in enumerate(rest)')]),
    ("a draft read as a reply", [('if int(analysis.get("excluded_drafts") or 0) > 0:', "if False:")]),
    ("a draft note every look", [('if (t - first).total_seconds() >= DRAFT_NOTE_AFTER and not os.path.exists(state_file(run["week"], "draft-noted")):',
                                  "if (t - first).total_seconds() >= DRAFT_NOTE_AFTER:")]),
    ("a sent draft note forgotten", [('write_state(state_file(run["week"], "draft-noted"), L.stamp(L.parse_now(None)))',
                                      "pass")]),
    ("a thread without its analysis", [("if analysis is None:", "if False:")]),
    ("the older reply wins", [("m, (body, inside, doubt) = instr[-1]", "m, (body, inside, doubt) = instr[0]")]),
    ("thanks read as an answer", [('instr = [(m, t) for m, t in replies if t[2] or has_instruction(t[0], name_tokens(m["name"]), cut=False)]',
                                   "instr = list(replies)")]),
    ("anyone's reply counts", [('        elif m["from"] == owner:\n', '        else:\n')]),
    ("anyone's marker message counts", [('            if m["from"] != account:\n                continue\n', "")]),
    ("the running account's own words read as the owner's reply",
     [('        elif m["from"] == owner:\n', '        elif m["from"] in (owner, account):\n')]),
    ("a marker message in the owner's name counts as this run's",
     [('            if m["from"] != account:\n', '            if m["from"] not in (owner, account):\n')]),
    ("the running account taken for the owner in the thread",
     [('    owner, account = owner_of(run).lower(), run["account"].lower()', '    owner = account = run["account"].lower()')]),
    ("the owner taken for the running account in the thread",
     [('    owner, account = owner_of(run).lower(), run["account"].lower()', '    owner = account = owner_of(run).lower()')]),
    ("the confirmation mailed to the running account",
     [('"to": owner_of(run),\n            "subject": subject if', '"to": run["account"],\n            "subject": subject if')]),
    ("the confirmation sent as the owner",
     [('    args = {"user_google_email": run["account"], "to": owner_of(run),', '    args = {"user_google_email": owner_of(run), "to": owner_of(run),')]),
    ("a core from before SKB-170 breaks the 【週結】",
     [('    return f(run) if f else run["account"]', '    return L.owner_of(run)')]),
    ("the core's owner ignored", [('    return f(run) if f else run["account"]', '    return run["account"]')]),
    ("the 【週結】 says the running account's reply decides",
     [('esc(owner_of(run)), esc(GRAMMAR)),', 'esc(run["account"]), esc(GRAMMAR)),')]),
    ("the 【週結】's last line waits on the running account",
     [('esc(run["week"]), esc(owner_of(run))))', 'esc(run["week"]), esc(run["account"])))')]),
    ("restate asked again and again",
     [('if (restates and max(restates) > m["n"]) or key in read_list(state_file(run["week"], "restated.json")):',
       "if False:")]),
    ("asked again when the request left the thread",
     [('if (restates and max(restates) > m["n"]) or key in read_list(state_file(run["week"], "restated.json")):',
       'if restates and max(restates) > m["n"]:')]),
    ("a sent restate forgotten", [('write_state(asked, json.dumps(read_list(asked) + [p["key"]], ensure_ascii=False))',
                                   "pass")]),
    ("a reply with no Message-ID answers nothing", [('in_reply_to=target["msgid"] or ids[-1]', 'in_reply_to=target["msgid"]')]),
    ("applied before the confirmation", [('"write": [{"tab": "Proposals", "rows_path": write_rows(os.path.join(d, "decided-proposals.json"), out)}],',
                                          '"write": [{"tab": "Proposals", "rows_path": write_rows(os.path.join(d, "decided-proposals.json"), out)},'
                                          ' updates_write(d)],')]),
    ("decided twice", [('    if w["applied"] == "ok":\n        return {"status": "ok", "delivered": "already-applied',
                        '    if False:\n        return {"status": "ok", "delivered": "already-applied')]),
    ("a sent confirmation ignored", [("    if confirms:\n        # final:", "    if False:\n        # final:")]),
    ("a confirmation that disagrees accepted",
     [('if ([int(c[2]) for c in rows if c[12] == "核准"], [int(c[2]) for c in rows if c[12] == "退回"]) != (ok, no):',
       "if False:")]),
    ("confirmed without the re-read", [('if look > 1 and run.get("decided") == decision:',
                                        'if run.get("decided") == decision or look == 1:')]),
    ("a write never checked", [('if [list(c[12:15]) for c in written] != run.get("decided_cells"):', "if False:")]),
    ("rechecks without end", [("if look >= MAX_LOOKS:", "if False:")]),
    # SKB-091 — the live write
    ("live writes 結束 RAW", [('COLS = {"結束": ("K", 10, "USER_ENTERED")', 'COLS = {"結束": ("K", 10, "RAW")')]),
    ("live writes 狀態 USER_ENTERED", [('"狀態": ("L", 11, "RAW")', '"狀態": ("L", 11, "USER_ENTERED")')]),
    ("a hand-edited cell is overwritten", [('if not landed and not same(row[i], cur):\n            skip(', 'if False:\n            skip(')]),
    ("a re-run writes again", [('if done:\n            work.setdefault', 'if False:\n            work.setdefault')]),
    ("a read-back difference is recorded anyway",
     [('if problems:\n        return {"status": "failed"', 'if False:\n        return {"status": "failed"')]),
    ("the grid never grows", [('grow = (nxt - 1) - run["grid"][0]', 'grow = 0')]),
    ("新增 writes over a taken #", [('if len(hit) == 1 and by_row[hit[0]][3].strip() == name:', 'if True:')]),
    ("two changes on one row each expect the original",
     [('want = work.setdefault(r, list(row))', 'want = list(row)\n        work[r] = want')]),
    ("live records Updates before the write",
     [('        if live:\n            # the confirmation first', '        if False:\n            # the confirmation first')]),
    ("live confirms in shadow words", [('confirm_body(ok, no, pending, m["date"], live)', 'confirm_body(ok, no, pending, m["date"])')]),
    # SKB-091 — 新增 · 放棄 · the 【週結】
    ("新增 owner off the roster", [('if owner not in run["roster"]:', 'if False:')]),
    ("新增 for anyone the action names or not", [('if owner not in owners and "All" not in owners:', 'if False:')]),
    ("新增 under any section", [('if len(majors) != 1 or not re.match', 'if False and re.match')]),
    ("新增 cites any meeting row",
     [('if not acts or any(e["類型"] != "行動" or e["關聯 #"] != "新" for e in acts):', 'if not acts:')]),
    ("新增 of an item already there", [('if clash:\n        raise', 'if False:\n        raise')]),
    ("新增 numbers collide", [('top[major] = top.get(major, 0) + 1', 'top[major] = top.get(major, 0)')]),
    ("新增 at 低", [('if conf == "低":\n        raise L.Refuse(3, "%s: a 新增', 'if False:\n        raise L.Refuse(3, "%s: a 新增')]),
    ("放棄 without the meeting's line", [('if new == "放棄" and not drops:', 'if False:')]),
    ("放棄 loses its 備註 line", [('new = new + SEP + line', 'new = new')]),
    ("the 【排程沒跑完】 notice is taken for the 週結", [(' -subject:排程沒跑完 "%s"', ' "%s"')]),
    ("a week proposed in shadow is written live", [('        if rec.get("mode") != "live":\n', '        if False:\n')]),
    ("a half-applied 放棄 is taken for a hand edit",
     [('landed = field == "狀態" and bool(line) and row[11].strip() == state', 'landed = False')]),
    ("a line under an item the week's own 狀態 closed is skipped on a retry",
     [(' and closing.get(num) != row[11].strip():', ':')]),
    ("a refused 備註 cell is tried every look",
     [('why = note_refusal(run, c[2], "M%d" % r, want[12], line) if line else None', 'why = None')]),
    ("a refusal about another cell text still skips",
     [('(m.get("cell"), m.get("expect"), m.get("line")) != (cell, expect, line)', 'False')]),
    ("a 放棄 whose line was refused is recorded with its line", [('ch["recorded"] = state', 'pass')]),
    ("the job does not say where a refusal goes",
     [('                       "refused_path": refusal_path(run["week"], c[2])},', '                       },')]),
    ("the summary is never cut", [('if size + len(x) > SUMMARY_MAX:', 'if False:')]),
    ("the 【週結】 leaves the owner out of their own inbox", [('"bcc": self_copy(run["weekly_to"], owner_of(run))', '"bcc": ""')]),
    ("the running account copied in the owner's place",
     [('"bcc": self_copy(run["weekly_to"], owner_of(run))', '"bcc": self_copy(run["weekly_to"], run["account"])')]),
    ("the owner copied even when to names them", [('    return "" if not acct or acct.lower() in named else acct', '    return acct')]),
    ("the 【週結】 goes to the owner alone", [('mail = {"to": run["weekly_to"]', 'mail = {"to": run["account"]')]),
    ("no team address is fine", [('if not to or to.startswith("<"):', 'if not to:')]),
    ("any mode word means live", [('return "live" if raw.get("routine", {}).get("apply_mode") == "live" else "shadow"',
                                   'return "live" if str(raw.get("routine", {}).get("apply_mode", "")).lower() == "live" else "shadow"')]),
    ("subject not checked", [("if subject != want:", "if False:")]),
    ("another thread decided on", [('if tid != run.get("thread_id"):', "if False:")]),
    ("not the mail sent, decided on", [('if sha(sent_flat) != run["mail_sha"]:', "if False:")]),
    ("an edited Proposals block decided on", [('if rows_sha(rows) != run["rows_sha"]:', "if False:")]),
    ("evidence edits stop a recorded thread", [('if run.get("mail_sha") and run.get("rows_sha"):', "if False:")]),
    ("a changed mail decided on", [("if sent_flat != flat_text(render_mail(run, rows)):", "if False:")]),
    ("a changed mail recorded", [('if got != run["mail_flat"]:', "if False:")]),
    ("a stranger thread recorded as ours", [('if subject != run["subject"]:', "if False:")]),
    ("any search text read as a result", [("if not m or m.group(2) != query:", "if not m:")]),
    ("two approval mails: the first one taken", [("    if len(ids) > 1:\n        raise L.Refuse(3, \"%d approval mails",
                                                  "    if False:\n        raise L.Refuse(3, \"%d approval mails")]),
    ("sent twice in a run", [('if run.get("send_instructed"):', "if False:")]),
    ("sent again too soon", [("if os.path.exists(mark) and time.time() - os.path.getmtime(mark) < RESEND_AFTER:",
                              "if False:")]),
    ("a failed send still guards", [("    if os.path.exists(mark):\n        os.remove(mark)",
                                     "    if os.path.exists(mark):\n        pass")]),
    ("a retry re-proposes instead of resuming", [('if os.path.exists(thread_state_path(run["week"])):\n            return {"already"',
                                                  'if True:\n            return {"already"')]),
    ("a week with nothing proposed never mails its summary",
     [('if os.path.exists(thread_state_path(run["week"])):\n            return {"already"',
       'if not rows or os.path.exists(thread_state_path(run["week"])):\n            return {"already"')]),
    ("nothing recorded closes the week", [('        return {"status": "waiting", "delivered": "nothing-proposed-yet"}',
                                           '        return {"status": "ok", "delivered": "nothing-proposed-yet"}')]),
    ("an unsent 【週結】 gives apply up", [('        return {"status": "waiting", "delivered": "approval-mail-not-sent-yet"}',
                                          '        return {"status": "failed", "delivered": "approval-mail-not-sent-yet"}')]),
]


def mutate():
    import shutil
    import subprocess
    import tempfile
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    head, tail = src.split("\nMUTATIONS = [", 1)

    def run(text):
        """One copy's selftest, beside the core files it imports: ledger.py, and capture.py for the runner's
        checks (SKB-139). A copy that cannot import them fails the control run below, never counts as a
        catch."""
        d = tempfile.mkdtemp(prefix="proposals-mut-")
        try:
            open(os.path.join(d, "proposals.py"), "w", encoding="utf-8").write(text)
            for f in ("ledger.py", "capture.py"):
                shutil.copy(os.path.join(core_dir(), f), d)
            return subprocess.run([sys.executable, os.path.join(d, "proposals.py"), "--selftest"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True).returncode
        finally:
            shutil.rmtree(d, ignore_errors=True)

    if run(src) != 0:
        print("mutate: the unmodified control copy fails its selftest")
        return 1
    missed = 0
    for name, pairs in MUTATIONS:
        m = head
        for old, new in pairs:
            if m.count(old) != 1:
                print("mutate: %-46s PATTERN FOUND %d TIMES" % (name, m.count(old)))
                missed += 1
                break
            m = m.replace(old, new)
        else:
            caught = run(m + "\nMUTATIONS = [" + tail) != 0
            print("mutate: %-46s %s" % (name, "caught" if caught else "MISSED"))
            missed += 0 if caught else 1
    print("mutate: %d of %d caught" % (len(MUTATIONS) - missed, len(MUTATIONS)))
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
