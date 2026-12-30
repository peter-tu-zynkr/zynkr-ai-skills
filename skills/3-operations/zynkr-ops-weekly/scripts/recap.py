#!/usr/bin/env python3
"""The Monday recap (SKB-044 Phase 2): what changed last week, what needs attention, what was
decided and what is blocked, read from the Weekly Ledger only, never the 331k-character Doc.

Like ledger.py, this script computes and the model executes: every step prints the exact MCP
calls, each with a path to save the tool's result to, word for word.

    recap.py start  --runner-week W [--config PATH]  -> the Weeks reads that decide what can be said
    recap.py blocks --dir D                           -> {"notice": true, ...} when last week never
                                                         closed out, else the block reads and the
                                                         Sales Pulse search
    recap.py pulse  --dir D                           -> the threads to fetch, newest first, or none
                                                         (SKB-091, SKB-096)
    recap.py skills --dir D                           -> the skill updates: last week's Skills block
                                                         against the week before's, and one `gh api`
                                                         per commit for its pull request (SKB-110)
    recap.py build  --dir D --today YYYY-MM-DD        -> facts.json + a short summary for the TL;DR
    recap.py render --dir D --tldr tldr.json [--wording wording.json]
                                                      -> subject, recipients, recap.html; TL;DR lines
                                                         that cite no real item # are dropped
    recap.py notice --dir D                           -> the owner-only "close-out did not run" mail
    recap.py --selftest

The recap covers the ISO week BEFORE the runner's week. Its subject uses the team's `WB m/d` label;
the ISO key never reaches a reader (references/wording.md). The state rules are zynkr-gm's
derive_state.py, the one copy every brief and recap shares.

SKB-091 adds this week's plan, per person, at most five lines in this order: the meeting's open
actions, items overdue or due within 14 days, P0/P1 items with no dates, then that person's next
steps from the Monday Sales Pulse mail. A line that cites no item # (or, from the Pulse, a deal) is
dropped. The Pulse is the one mail this script reads.

Exit codes are ledger.py's: 2 config or arguments · 3 input refused · 4 structure changed ·
6 a block does not match its Weeks row.
"""
import argparse
import collections
import html
import json
import os
import re
import subprocess
import sys
import urllib.parse
from datetime import date, timedelta
from email.utils import getaddresses, parseaddr, parsedate_to_datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger  # noqa: E402
import skills  # noqa: E402
from ledger import Refuse, pad, parse_values, load_result, read_call, save_run, load_run, emit  # noqa: E402

DEFAULT_RULES = "~/.claude/skills/zynkr-gm/scripts/derive_state.py"
ITEM_NUM = re.compile(r"(?<![\d.])(\d{1,2}\.\d{2})(?![\d.])")
# The Monday Sales Pulse (09:30 Taipei): its subject prefix and its "Next step this week" lines, whose shape
# /zynkr-gm parses too: `<name> - N of FLOOR cooking: <step 1>; <step 2>`.
PULSE_SUBJECT = "Zynkr Sales Pulse - week of"
# The search's page size, and so the most threads `pulse` fetches: newest first, the first real Pulse
# wins, because Gmail's `from:<domain>` also matches look-alike domains and display names, and one
# newer look-alike must not hide the Pulse (SKB-096).
PULSE_THREADS = 5
# What the CRM writes for a member with nothing to do this week; it is not a step.
PULSE_NO_STEP = "no step this week"


# Zynkr CRM mails it to the team list from its own sender (PLAT-076, from Mon 2026-11-02), so it lands
# in the Inbox, not in Sent; the claude.ai routine that sent it from the owner's account is off. The
# search names the owner's own domain, and only the thread's first message is read, only when its
# sender's address is on that domain exactly: parsed, never a substring, never a subdomain. The
# domain's mail authentication (zynkr.ai: DMARC p=reject) stops an outsider forging that sender, so a
# look-alike mail from anyone else never reaches the team (SKB-096).
def pulse_domain(account):
    """The owner's own domain, from the owner's address (`ledger.owner_of`: the running account unless
    the config names an `owner_account`, SKB-170); "" when it has none."""
    local, at, dom = (account or "").strip().lower().rpartition("@")
    return dom if local and at and dom else ""


def pulse_query(account):
    return 'from:%s subject:"%s" newer_than:1d' % (pulse_domain(account), PULSE_SUBJECT)


PULSE_LINE = re.compile(r"^[\s>*•\-]*([A-Za-z][A-Za-z .'/-]{0,40}?) - (\d+) of (\d+) cooking:\s*(.+?)\s*$", re.M)
# The old Pulse was HTML only: as text, Gmail's HTML-to-text gave its whole mail back as one line, so no
# `<name> - N of F cooking:` line ever matched (the 26 Oct Pulse, SKB-091 review), and it is read from the
# HTML one list item at a time. From Mon 2026-12-28 the Pulse is a 繁體中文 HTML mail whose plain part keeps
# the English lines (SKB-185), so each thread is fetched twice: as text, read first, and as HTML, read
# when the text has no Pulse line. A body with no list items is read line by line.
LIST_ITEM = re.compile(r"<li\b[^>]*>(.*?)</li>", re.S | re.I)
# SKB-185: the plan page the Pulse links, on its own line above `Full report:`; only a claude.ai artifact.
PULSE_PLAN = re.compile(r"^Weekly plan: (https://claude\.ai/(?:code/)?artifact/[A-Za-z0-9-]+)\s*$", re.M)
# SKB-193: the Pulse goes out through Gmail's connector, which stores each link inside a Google one. Copied, with
# unwrap, from sales-pulse/scripts/pulse_contract.py: keep the two equal.
GMAIL_LINK = re.compile(r"https://www\.google\.com/url\?q=([^\s\"'<>&]+)((?:&(?:amp;)?[a-z]+=[A-Za-z0-9_-]*)+)")


def pulse_slug(name):
    """A Pulse name's tab on the weekly plan page, `#plan-<slug>`. Keep it equal to sales-pulse's
    `pulse_contract.slug` (SKB-185): lowercase, each run of anything but a-z and 0-9 one '-'."""
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s[:40].rstrip("-") or "member"
# The first week whose 卡關 come from the Harvest (SKB-091: `collect` writes it from 2026-W45, and
# nothing writes Reports after 2026-W44).
HARVEST_FROM = "2026-W45"
PLAN_MAX = 5
# SKB-128: what last week's harvest adds to the mail. 上週進度 lists a person's lines as Thursday's block
# did, at most PROGRESS_MAX when it has to fall back on the harvest text. The plan gains, on top of
# PLAN_MAX, at most HARVEST_PLAN items a person left in motion and as many lines waiting on them.
PROGRESS_MAX = 6
BRACKET_TAIL = re.compile(r"\s*[（(][^（()）]*[）)]\s*$")     # an item's closing note: a site, a date, who it is for
HARVEST_PLAN = 2
CUT = 80
# SKB-166: the lines whose source is English (the Pulse's steps, the harvest's waiting lines) reach the mail
# in the run's own zh-TW wording, within these lengths, keeping every item #, PR/issue # and spec ID
CJK = re.compile(r"[㐀-鿿]")
WORD_MAX = {"業務": 60, "卡關": 80}
KEEP = re.compile(r"(?<![\d.])\d{1,2}\.\d{2}(?![\d.])|\b[A-Z]{2,5}-\d{2,4}\b|#\d+(?![.\d])")
WORD_PREFIX = {"業務": "業務：", "卡關": "在等你："}     # what a plan line carries before a worded line
LATIN = re.compile(r"[A-Za-z]")
# SKB-206: three lowercase English words in a row are an English sentence, however much Chinese it quotes
ENGLISH_RUN = re.compile(r"(?<![A-Za-z'-])[a-z][a-z'-]*(?: [a-z][a-z'-]*){2,}(?![A-Za-z'-])")


def english(text):
    """A sentence in English, though it may quote a Chinese name or term: more than twice as many Latin
    letters as Chinese characters (`Grant the student the 作業本 access` is English; `陪跑營 skill demo 收尾` is not),
    or three lowercase English words in a row (SKB-206): a Pulse step that names five deals, or quotes a whole
    task, holds more Chinese than English and is still an English sentence."""
    return (len(LATIN.findall(str(text))) > 2 * len(CJK.findall(str(text)))
            or bool(ENGLISH_RUN.search(str(text))))


# SKB-206: the harvest is built from Claude's session records, so a mail the owner sent by hand still stands
# there as waiting. `build` lists the owner's waiting lines that ask to send something; the run looks in the
# owner's Sent mail, and `render --sent` takes a line out only on the evidence of a mail found there.
SEND_ASK = re.compile(r"寄|回信|回覆|草稿|\b(?:send|sent|mail|email|reply|draft)\b", re.I)
SENT_DAYS = 28              # how far back a sent mail can settle a line
SENT_SHARED = 2             # how many dates or words the line and the mail's subject and To must share
WAIT_PREFIX = "在等你："
KIND_ZH = {"shipped": "完成", "moving": "進行中", "waiting": "在等"}
SKILLS_LOOKBACK = 8         # weeks back the 技能更新 comparison looks for the last recorded Skills block
DECIDED = ("決議", "放棄")                   # what the meeting settled; 行動 is a plan, 進度 a state
OPEN = ("卡關", "風險", "待討論", "待決")      # 待決: weeks before SKB-091


# ── weeks ────────────────────────────────────────────────────────────────────
def previous_week(week):
    m = ledger.monday(week) - timedelta(days=7)
    y, w, _ = m.isocalendar()
    return "%d-W%02d" % (y, w)


def wb_label(week):
    """The team's label: the Monday that opens the week, `WB 10/5`."""
    m = ledger.monday(week)
    return "WB %d/%d" % (m.month, m.day)


def week_range(week):
    m = ledger.monday(week)
    s = m + timedelta(days=6)
    return "%d/%d–%d/%d" % (m.month, m.day, s.month, s.day)


# ── config ───────────────────────────────────────────────────────────────────
def load_all(path=None):
    cfg = ledger.load_config(path)
    raw = json.load(open(cfg["path"], encoding="utf-8"))
    reporters = [r for r in raw.get("reporters", []) if "@" in r and "<" not in r]
    if not reporters:
        raise Refuse(2, "config has no reporters to send the recap to")
    names = {v: k for k, v in raw.get("chat_ids", {}).items()
             if not k.startswith("$") and not k.startswith("users/") and isinstance(v, str)}
    rules = os.path.expanduser(raw.get("sources", {}).get("state_rules", {}).get("path") or DEFAULT_RULES)
    doc_id = raw.get("doc", {}).get("id") or ""
    # Who gets the recap: "owner" (the account alone, the default) while it is new, "team" (every
    # reporter) once the owner has seen it work. A missing or unknown value never reaches the team.
    # `recap_team_from` (YYYY-MM-DD) sets the switch ahead: "team" starts with the recap of that
    # Monday. A date that cannot be read keeps the owner alone.
    audience = raw.get("routine", {}).get("recap_audience") or "owner"
    team_from = str(raw.get("routine", {}).get("recap_team_from") or "").strip()
    cfg.update(team_from=(ledger.norm_date(team_from) or "9999-12-31") if team_from else "")
    # SKB-091: one team address (zynkr-all) replaces the audience switch once it is set
    recap_to = str(raw.get("routine", {}).get("recap_to") or "").strip()
    roster = [k for k in raw.get("chat_ids", {}) if not k.startswith("$") and not k.startswith("users/")]
    aliases = {k: v for k, v in (raw.get("routine", {}).get("name_aliases") or {}).items()
               if not k.startswith("$") and isinstance(v, str)}
    cfg.update(recap_to=recap_to if "@" in recap_to and "<" not in recap_to else "", roster=roster, aliases=aliases)
    # SKB-110: the 技能更新 block, only where collect records the Skills block (an Atlas workbench)
    cfg.update(skills_block=raw.get("routine", {}).get("skills_block") is True)
    cfg.update(reporters=reporters, names=names, rules=rules, audience=audience if audience in ("owner", "team") else "owner",
               doc_url=("https://docs.google.com/document/d/%s/edit" % doc_id) if doc_id and "<" not in doc_id else "",
               tracker_url="https://docs.google.com/spreadsheets/d/%s/edit" % cfg["tracker"],
               ledger_url="https://docs.google.com/spreadsheets/d/%s/edit" % cfg["ledger"])
    return cfg


# ── call-outs in the team's words ─────────────────────────────────────────
def as_date(v):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(v or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def md(d):
    return "%d/%d" % (d.month, d.day)


def why(state, row, today):
    """One zh-TW reason, built from the row itself. derive_state's evidence strings are English
    and machine-shaped; they stay in the run report, never in the team's mail (wording.md)."""
    start, end = as_date(row.get("start")), as_date(row.get("end"))
    if state == "UNDATED":
        missing = [name for name, d in (("開始", start), ("結束", end)) if d is None]
        return "、".join(missing) + ("都還沒排" if len(missing) == 2 else "還沒排")
    if state == "OVERDUE":
        if row.get("status") == "進行中" and end and end < today:
            return "結束日 %s 已過 %d 天" % (md(end), (today - end).days)
        if start and start < today:
            return "原訂 %s 開始，還沒開始" % md(start)
        return "已經過期"
    if state == "ENDS_SOON":
        return ("%s 到期，還有 %d 天" % (md(end), (end - today).days)) if end else "快到期"
    if state == "PROPOSE_DONE":
        # the clause that says it is done, as derive_state quotes it (SKB-118); state rules from before
        # then give none, and the note's start stands in
        said = " ".join(str(row.get("done_clause") or "").split())
        if not said:
            note = " ".join(str(row.get("note") or "").split())
            said = note[:40] + ("…" if len(note) > 40 else "")
        return "備註寫「%s」，狀態還是%s" % (said, row.get("status") or "")
    if state == "UNKNOWN_STATUS":
        return "狀態寫成「%s」，不在清單裡" % (row.get("status") or "")
    return ""


# ── steps ────────────────────────────────────────────────────────────────────
def r_start(runner_week, config=None, now=None, base=None):
    cfg = load_all(config)
    target = previous_week(runner_week)
    k = ledger.week_index(target, cfg["epoch"])
    now = ledger.parse_now(now)
    d = os.path.join(base or os.path.join(ledger.state_dir(), "runs"),
                     "%s-recap-%s" % (target, now.strftime("%Y%m%dT%H%M%S")))
    n = 1
    while os.path.exists(d + ("" if n == 1 else "-%d" % n)):
        n += 1
    d = d + ("" if n == 1 else "-%d" % n)
    os.makedirs(d)
    rng = "Weeks!A%d:T%d" % (1 + k, 2 + k) if k >= 1 else "Weeks!A2:T2"
    run = dict(cfg, dir=d, runner_week=runner_week, week=target, k=k, weeks_range=rng)
    calls = [read_call(run, cfg["ledger"], "Weeks!A1:T1", "wh"), read_call(run, cfg["ledger"], rng, "wr")]
    if cfg.get("skills_block"):
        # SKB-110: the Skills cells (U–V) in reads of their own, so a Ledger whose Weeks grid stops before
        # V loses only the 技能更新 block: the header, and this week's row with the SKILLS_LOOKBACK before it
        lo = max(0, k - SKILLS_LOOKBACK)
        run["skills_window"] = [lo, "Weeks!U%d:V%d" % (ledger.weeks_row(lo), ledger.weeks_row(k))]
        calls += [read_call(run, cfg["ledger"], "Weeks!U1:V1", "wsh"),
                  read_call(run, cfg["ledger"], run["skills_window"][1], "wsw")]
    save_run(run)
    return {"dir": d, "week": target, "label": wb_label(target), "calls": calls}


def snapshot_ok(row, week, cycle):
    row = pad(row, 14)
    try:
        items, first, last = int(row[5]), int(row[6]), int(row[7])
    except ValueError:
        return False
    return (row[0] == week and row[1] == "ok" and row[3] == cycle and row[9] == ledger.LAYOUT
            and 1 <= items <= ledger.SLOT and last == first + items - 1)


def r_blocks(d):
    run = load_run(d)
    wh = parse_values(load_result(os.path.join(d, "wh.txt")), run["ledger"], "Weeks!A1:T1")
    if not wh or pad(wh[0], 14) != ledger.WEEKS_FULL[:14]:
        raise Refuse(4, "Weeks header is not the Phase 2 header (A–N)")
    phase3 = pad(wh[0], 18) == ledger.WEEKS_FULL[:18]
    harvest_cols = pad(wh[0], 20) == ledger.WEEKS_FULL[:20]
    wr = parse_values(load_result(os.path.join(d, "wr.txt")), run["ledger"], run["weeks_range"])
    k = run["k"]
    if k >= 1:
        prev_row = pad(wr[0], 22) if len(wr) > 0 else [""] * 22
        row = pad(wr[1], 22) if len(wr) > 1 else [""] * 22
    else:
        prev_row, row = None, pad(wr[0], 22) if wr else [""] * 22
    if not snapshot_ok(row, run["week"], run["cycle"]):
        run.update(notice=True, reason="no committed snapshot for %s" % run["week"])
        save_run(run)
        return {"notice": True, "week": run["week"], "label": wb_label(run["week"]),
                "reason": run["reason"], "next": "recap.py notice --dir %s" % d}
    prev_ok = prev_row is not None and snapshot_ok(prev_row, previous_week(run["week"]), run["cycle"])
    calls, pages = [], {}

    def block_pages(prefix, wrow):
        first, last = int(wrow[6]), int(wrow[7])
        out, a = [], first
        while a <= last:
            b = min(a + ledger.PAGE - 1, last)
            out.append(("%s%d" % (prefix, len(out) + 1), "Snapshot!A%d:P%d" % (a, b)))
            a = b + 1
        return out

    pages["s"] = block_pages("s", row)
    if prev_ok:
        pages["p"] = block_pages("p", prev_row)
    for name, rng in pages["s"] + pages.get("p", []):
        calls.append(read_call(run, run["ledger"], rng, name))
    for tab, col, cell in (("Reports", "I", 10), ("Decisions", "I", 12), ("Proposals", "O", 14)):
        if row[cell] == "ok" and (phase3 or cell < 14):
            first, last = ledger.block_slot(tab, k)
            rng = "%s!A%d:%s%d" % (tab, first, col, last)
            pages[tab] = rng
            calls.append(read_call(run, run["ledger"], rng, tab.lower()))
    if harvest_cols and row[18] == "ok":
        first, last = ledger.block_slot("Harvest", k)
        pages["Harvest"] = []
        for a in range(first, last + 1, ledger.PAGE):      # 80 rows: a read shows at most 50
            name, rng = "harvest%d" % (len(pages["Harvest"]) + 1), "Harvest!A%d:I%d" % (a, min(a + ledger.PAGE - 1, last))
            pages["Harvest"].append([name, rng])
            calls.append(read_call(run, run["ledger"], rng, name))
    # SKB-110: was the week's Skills block recorded, and which is the latest earlier week that was (up to
    # SKILLS_LOOKBACK back)? Then both blocks are read here, in pages of 50. A U–V read that failed (a
    # Weeks grid narrower than V) or a header without them only leaves the 技能更新 block out.
    run["skills"] = "off"
    if run.get("skills_block"):
        lo, wrng = run["skills_window"]
        try:
            sh = parse_values(load_result(os.path.join(d, "wsh.txt")), run["ledger"], "Weeks!U1:V1")
            cells = [pad(r, 2) for r in parse_values(load_result(os.path.join(d, "wsw.txt")), run["ledger"], wrng)]
        except Refuse:
            sh, cells = None, []
        cells += [["", ""]] * (k - lo + 1 - len(cells))
        recorded = [lo + i for i, c in enumerate(cells[:k - lo]) if c[0] == "ok"]
        if not sh or pad(sh[0], 2) != ledger.WEEKS_FULL[20:22]:
            run["skills"] = "no-columns"
        elif cells[k - lo][0] != "ok":
            run["skills"] = "not-recorded"
        elif not recorded:
            run["skills"] = "first"
        else:
            j = recorded[-1]
            for key, wk, prefix in (("Skills", k, "sk"), ("SkillsPrev", j, "skp")):
                first, last = ledger.block_slot("Skills", wk)
                pages[key] = []
                for a in range(first, last + 1, ledger.PAGE):
                    name, prng = "%s%d" % (prefix, len(pages[key]) + 1), "Skills!A%d:G%d" % (a, min(a + ledger.PAGE - 1, last))
                    pages[key].append([name, prng])
                    calls.append(read_call(run, run["ledger"], prng, name))
            run.update(skills="read", skills_prev_week=week_at(run["epoch"], j))
    calls.append(ledger.call("search_gmail_messages", {"user_google_email": run["account"], "page_size": PULSE_THREADS,
                                                       "query": pulse_query(ledger.owner_of(run))},
                             os.path.join(d, "pulse-search.txt")))
    run.update(notice=False, row=row, prev_row=prev_row if prev_ok else None, pages=pages,
               applied=phase3 and row[16] == "ok", pulse="not-read")
    save_run(run)
    return {"notice": False, "week": run["week"], "calls": calls,
            "first_snapshot": not prev_ok, "reports": row[10] == "ok", "decisions": row[12] == "ok",
            "proposals": "Proposals" in pages, "harvest": "Harvest" in pages, "skills": run["skills"]}


def r_pulse(d):
    """The Pulse search result -> the threads to fetch, newest first, each once as text and once as HTML
    (SKB-185). `build` reads them in turn and the first that passes `parse_pulse` wins, so a newer look-alike
    cannot hide the Pulse. No Pulse is no failure: the recap goes out without the sales lines and says so."""
    run = load_run(d)
    if run.get("notice") is not False:
        raise Refuse(2, "run `recap.py blocks` first")
    path = os.path.join(d, "pulse-search.txt")
    if not os.path.exists(path):
        raise Refuse(2, "save the Sales Pulse search `blocks` printed first")
    text = load_result(path).strip()
    first = text.split("\n", 1)[0]
    query = pulse_query(ledger.owner_of(run))
    if first == "No messages found for query: '%s'" % query:
        ids = []
    elif first.startswith("Found ") and first.endswith("'%s':" % query):
        ids = re.findall(r"Thread ID: ([0-9a-f]+)", text)
    else:
        run["pulse"] = "unreadable"
        save_run(run)
        return {"pulse": False, "why": "the Pulse search result could not be read"}
    if not ids:
        run["pulse"] = "missing"
        save_run(run)
        return {"pulse": False, "why": "no Sales Pulse since yesterday"}
    ids = list(dict.fromkeys(ids))[:PULSE_THREADS]
    run["pulse"] = "fetched"
    run["pulse_files"] = ["pulse-%d.txt" % i for i in range(1, len(ids) + 1)]
    run["pulse_html_files"] = ["pulse-%d.html.txt" % i for i in range(1, len(ids) + 1)]
    save_run(run)
    calls = []
    for t, f, h in zip(ids, run["pulse_files"], run["pulse_html_files"]):
        for fmt, name in (("text", f), ("html", h)):
            calls.append(ledger.call("get_gmail_thread_content",
                                     {"user_google_email": run["account"], "thread_id": t, "body_format": fmt},
                                     os.path.join(d, name)))
    return {"pulse": True, "calls": calls}


def week_at(epoch, j):
    m = ledger.monday(epoch) + timedelta(days=7 * j)
    y, w, _ = m.isocalendar()
    return "%d-W%02d" % (y, w)


def r_skills(d):
    """SKB-110: the week's Skills block against the latest earlier one recorded (both read by `blocks`)
    -> what moved, came in, left or was re-approved, and one `gh api` per commit for the pull request
    that carried it. A read not saved yet is named and nothing changes, so a run after saving it goes
    on; a read that does not parse, or nothing to compare, is no failure: the recap goes out without
    the 技能更新 block. Run again, it prints the same lookups."""
    run = load_run(d)
    if run.get("notice") is not False:
        raise Refuse(2, "run `recap.py blocks` first")
    if run.get("skills") == "read":
        missing = [n + ".txt" for key in ("Skills", "SkillsPrev") for n, _ in run["pages"][key]
                   if not os.path.exists(os.path.join(d, n + ".txt"))]
        if missing:
            return {"skills": True, "missing": missing,
                    "next": "save these reads from `recap.py blocks`, then run `recap.py skills --dir %s` again" % d}

        def block(key, week):
            rows = []
            for name, prng in run["pages"][key]:
                rows += parse_values(load_result(os.path.join(d, name + ".txt")), run["ledger"], prng)
            return skills.from_rows(rows, week)

        try:
            cur, prev = block("Skills", run["week"]), block("SkillsPrev", run["skills_prev_week"])
        except Refuse as e:
            run.update(skills="unreadable", skills_error=str(e)[:200])
            save_run(run)
            return {"skills": False, "why": "unreadable", "error": run["skills_error"]}
        if not cur and not prev:
            run["skills"] = "empty"
            save_run(run)
            return {"skills": False, "why": "empty"}
        run.update(skills="diffed", skill_changes=skills.diff(prev, cur))
        save_run(run)
    if run.get("skills") != "diffed":
        return {"skills": False, "why": run.get("skills", "off")}
    ch = run["skill_changes"]
    return {"skills": True, "since": run["skills_prev_week"], "moved": len(ch["moved"]), "new": len(ch["new"]),
            "gone": len(ch["gone"]), "calls": skills.pr_calls(ch, d)}


def pulse_body(text, account):
    """The Pulse thread's first message body, when the thread is a Pulse and that message was sent from an
    address on the owner's own domain; None when the thread is not a Pulse or the first message came from
    anywhere else."""
    m = re.search(r"^Subject: (.*)$", text, re.M)
    if not m or not m.group(1).strip().startswith(PULSE_SUBJECT):
        return None
    parts = re.split(r"^=== Message \d+ ===$", text, flags=re.M)
    if len(parts) < 2:
        return None
    first = parts[1]
    head, _, body = first.lstrip("\n").partition("\n\n")
    frm = re.search(r"^From: (.*)$", head, re.M)
    # the address itself, parsed: a display name, a look-alike domain that merely contains the owner's,
    # a subdomain or a second "@" is not it
    sender = parseaddr(frm.group(1))[1].strip().lower() if frm else ""
    local, _, dom = sender.rpartition("@")
    domain = pulse_domain(account)
    if not domain or not local or "@" in local or dom != domain:
        return None
    return body


def unwrap(text):
    """The text with each link Gmail's connector wrapped given back as the address inside it (GMAIL_LINK).
    Any other Google link stays as it is, and so does one whose address would bring in a space or a new line."""
    def inside(m):
        url = urllib.parse.unquote(m.group(1))
        ours = "source=gmail" in re.split("&(?:amp;)?", m.group(2)) and not re.search(r"\s", url)
        return url if ours else m.group(0)
    return GMAIL_LINK.sub(inside, text)


def pulse_plan_url(text, account):
    """The weekly plan page the Pulse links (SKB-185): a claude.ai artifact on the Pulse's own
    `Weekly plan:` line; None for an older Pulse, a thread that is not the Pulse, or any other link."""
    m = PULSE_PLAN.search(unwrap(pulse_body(text, account) or ""))
    return m.group(1) if m else None


def parse_pulse(text, account):
    """{name: (cooking, floor, [steps])} from the Pulse thread's first message, sent from an address on
    the owner's own domain; None when the thread is not a Pulse or the first message came from anywhere
    else."""
    body = pulse_body(text, account)
    if body is None:
        return None
    items = LIST_ITEM.findall(body)
    lines = [html.unescape(re.sub(r"<[^>]+>", "", x)) for x in items] if items else body.splitlines()
    out = {}
    for line in lines:
        m = PULSE_LINE.match(" ".join(line.split()))
        if not m:
            continue
        name, n, floor, rest = m.groups()
        name = " ".join(name.split())
        if name not in out:
            out[name] = (int(n), int(floor),
                         [s.strip() for s in rest.split(";") if s.strip() and s.strip().lower() != PULSE_NO_STEP][:2])
    return out


def person_of(run, name):
    """A name as the roster spells it: exact, then an alias from the config, then the one roster
    name with the same first word (the Pulse writes `Peter`, the roster `Peter Tu`)."""
    name = " ".join(str(name or "").split())
    if not name:
        return ""
    if name.lower() in ("all", "全體", "全員"):
        return "全體"
    roster = run.get("roster", [])
    if name in roster:
        return name
    if name in run.get("aliases", {}):
        return run["aliases"][name]
    first = name.split()[0].lower()
    hit = [r for r in roster if r.split()[0].lower() == first]
    return hit[0] if len(hit) == 1 else name


def owners_of(run, field):
    return [p for p in (person_of(run, x) for x in re.split(r"[、,，/]", str(field or ""))) if p] or ["負責人未定"]


def harvest_span(week):
    """The stretch a week's harvest covers, `11/4–11/11`: it closes on the week's Wednesday at 20:00 and
    opens where the one before it closed. Thursday's block prints the same span."""
    end = ledger.monday(week) + timedelta(days=2)
    return "%s–%s" % (md(end - timedelta(days=7)), md(end))


def cut(text, n=CUT):
    """A harvest line as the mail carries it when no shorter one was written: cut at a space when there is
    one in its last quarter."""
    text = " ".join(str(text or "").split())
    if len(text) <= n:
        return text
    head = text[:n - 1]
    sp = head.rfind(" ")
    return (head[:sp] if sp >= n * 3 // 4 else head).rstrip(" ,;:—-") + "…"


def progress_path(week):
    """Where `sections` keeps the lines its blocks wrote for a week (ops-weekly-doc writes this path)."""
    return os.path.join(ledger.state_dir(), "%s.progress.json" % week)


def load_progress(week):
    """{who: note} as `sections` kept it for `week`, or {}: no file, a file for another week, or one that
    does not read. A note is used only when it has the shape `sections` writes."""
    try:
        got = json.load(open(progress_path(week), encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    people = got.get("people") if isinstance(got, dict) and got.get("week") == week else None
    if not isinstance(people, dict):
        return {}

    def texts(v):
        return isinstance(v, list) and all(isinstance(x, str) for x in v)

    def counts(v):
        return v is None or (isinstance(v, dict) and all(isinstance(n, int) and not isinstance(n, bool) for n in v.values()))

    return {who: note for who, note in people.items()
            if isinstance(note, dict) and texts(note.get("lines")) and texts(note.get("waiting", []))
            and texts(note.get("moving", [])) and counts(note.get("left"))}


def left_out(left):
    """`另有 21 件完成、7 件進行中沒列出，見收成檔` for what a person's lines do not list, or ""."""
    more = ["%d 件%s" % (left[k], KIND_ZH[k]) for k in ("shipped", "moving") if (left or {}).get(k, 0) > 0]
    return "另有 %s沒列出，見收成檔" % "、".join(more) if more else ""


def build_progress(run, rows, items):
    """上週進度 (SKB-128 AC-22): per person with a harvest that held something, what it held and the lines
    Thursday's block showed for it. `sections` keeps those lines; a person it kept none for (no block was
    written, or the file is gone) gets the harvest's own text, cut at a space. Also what each harvest left
    open, for the plan: the items still in motion and the lines waiting on the person."""
    notes, people, order = load_progress(run["week"]), {}, []
    for r in rows:
        who = " ".join(r[3].split()) or r[2]
        if who not in people:
            people[who] = {"totals": None, "rows": []}
            order.append(who)
        tot = ledger.parse_totals(r[6]) if r[5] == ledger.HARVEST_TOTALS else None
        if tot:
            old = people[who]["totals"] or dict.fromkeys(ledger.HARVEST_KINDS, 0)
            people[who]["totals"] = {k: old[k] + tot[k] for k in ledger.HARVEST_KINDS}
        elif r[5] in ledger.HARVEST_KINDS and r[6].strip():
            people[who]["rows"].append(r)
    out = []
    for who in order:
        tot, mine = people[who]["totals"], people[who]["rows"]
        if not mine and not tot:
            continue                                       # a quiet week: named under 卡關, as before
        note = notes.get(who)
        if note:
            entry = {"lines": list(note["lines"]), "more": left_out(note.get("left")), "waiting": list(note.get("waiting", [])),
                     "moving": [n for n in dict.fromkeys(note.get("moving", [])) if n in items], "from": "doc"}
        else:
            work = [r for r in mine if r[5] == "shipped"] + [r for r in mine if r[5] == "moving"]
            shown = work[:PROGRESS_MAX]
            left = {k: tot[k] - sum(1 for r in shown if r[5] == k) for k in ("shipped", "moving")} if tot else {}
            entry = {"lines": ["%s%s：%s" % ("#%s " % r[8] if r[8] in items else "", KIND_ZH[r[5]], cut(r[6])) for r in shown],
                     "more": left_out(left), "waiting": [cut(r[6], 60) for r in mine if r[5] == "waiting"],
                     "moving": list(dict.fromkeys(r[8] for r in mine if r[5] == "moving" and r[8] in items)),
                     "from": "harvest"}
        out.append(dict(entry, who=who, counts=tot))
    roster = run.get("roster", [])
    out.sort(key=lambda e: (roster.index(e["who"]) if e["who"] in roster else len(roster), e["who"]))
    return out


def build_plan(run, items, actions, flagged, pulse, progress=()):
    """[{"who", "lines"}] and how many lines were dropped for citing nothing. Order per person:
    the meeting's actions, overdue or due within 14 days, P0/P1 undated, the Pulse; an item already
    listed for that person is not listed again; at most PLAN_MAX lines.

    After a person's actions come what their harvest left open (SKB-128 AC-23, `progress`): at most
    HARVEST_PLAN items they still had in motion, then as many lines waiting on them. These are on top of
    PLAN_MAX, so a week of unfinished work never pushes a due date or a sales step out. An item the lists
    below already name for that person is left to them: `10/30 到期` says more than `上週還在進行`."""
    plan, seen, dropped = {}, {}, 0

    def add(who, text, cite):
        nonlocal dropped
        if not cite:
            dropped += 1
            return
        lines = plan.setdefault(who, [])
        if cite != "deal" and cite in seen.setdefault(who, set()):
            return
        if len(lines) >= PLAN_MAX:
            return
        seen[who].add(cite)
        lines.append(text)

    for a in actions:
        num = a["#"] if a["#"] in items else ""
        due = as_date(ledger.norm_date(a["期限"]) or a["期限"])
        text = "#%s %s%s" % (num, clip(a["內容"], 50), "（%s 前）" % md(due) if due else "")
        for who in owners_of(run, a["負責人"]):
            add(who, text, num)
    acted = {who: len(lines) for who, lines in plan.items()}
    due = {}
    for key in ("overdue", "ends_soon", "undated"):
        for x in flagged.get(key, []):
            for who in owners_of(run, x["負責人"]):
                due.setdefault(who, set()).add(x["#"])
    open_ = {}
    for e in progress:
        who, mine = e["who"], seen.setdefault(e["who"], set())
        still = [n for n in dict.fromkeys(e["moving"])
                 if n in items and n not in mine and n not in due.get(who, set())][:HARVEST_PLAN]
        mine.update(still)
        lines = (["#%s %s — 上週還在進行" % (n, clip(BRACKET_TAIL.sub("", items[n]) or items[n], 30)) for n in still]
                 + ["在等你：%s" % w for w in e["waiting"][:HARVEST_PLAN]])
        if lines:
            open_[who] = lines
    for key in ("overdue", "ends_soon", "undated"):
        for x in flagged.get(key, []):
            for who in owners_of(run, x["負責人"]):
                add(who, "#%s %s — %s" % (x["#"], clip(x["項目"], 30), x["why"]), x["#"])
    for name, (_, _, steps) in (pulse or {}).items():
        for s in steps:
            add(person_of(run, name), pulse_line(s), "deal")
    roster = run.get("roster", [])
    everyone = set(plan) | set(open_)
    order = sorted(everyone, key=lambda w: (w in ("全體", "負責人未定"), roster.index(w) if w in roster else len(roster), w))
    full = {w: plan.get(w, [])[:acted.get(w, 0)] + open_.get(w, []) + plan.get(w, [])[acted.get(w, 0):] for w in order}
    return [{"who": w, "lines": full[w]} for w in order if full[w]], dropped


def clip(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def pulse_line(step):
    """A Pulse step as the plan carries it when the run wrote no zh-TW for it."""
    return "業務：%s" % clip(step, 80)


def build_wording(run, plan, pulse, harvest):
    """SKB-166: every line the mail would carry in English, for the run to word in zh-TW. A 卡關 line from
    the harvest and a plan line from the Pulse get an id (`blocker["w"]`, `plan[i]["w"]`); each entry holds
    the source's whole text, never the clipped one, so the zh-TW line can say all of it. A plan line that
    is a harvest waiting line (`在等你：`, when `sections` kept no zh-TW for that person) takes the id of its
    卡關 line, so one zh-TW line serves both. A source that is already Chinese (`english` says no) is left as it is."""
    out, waits = [], {}

    def new(kind, who, src):
        wid = "w%d" % (len(out) + 1)
        out.append({"id": wid, "kind": kind, "who": who, "src": " ".join(str(src).split()), "max": WORD_MAX[kind]})
        return wid

    for b in harvest["blockers"]:
        b["w"] = new("卡關", b["who"], b["卡關"]) if english(b["卡關"]) else None
        if b["w"]:
            waits.setdefault((b["who"], "在等你：%s" % cut(b["卡關"], 60)), b["w"])
    steps = {}
    for name, (_, _, ss) in (pulse or {}).items():
        for s in ss:
            steps.setdefault((person_of(run, name), pulse_line(s)), s)
    for p in plan:
        ids = []
        for line in p["lines"]:
            key = (p["who"], line)
            ids.append(new("業務", p["who"], steps[key]) if key in steps and english(steps[key])
                       else waits.get(key))
        p["w"] = ids
    return out


def build_sent(run, plan, harvest):
    """SKB-206: the owner's own waiting lines that ask to send something, [{"id", "src"}], for the run to look up
    in Sent. Each line it covers carries the id: `blocker["s"]` and `plan[i]["s"]`; a plan line that is a 卡關
    line cut short takes its id. Only the running account's mailbox can be read, so there is nothing to look up
    when that is not the owner's (SKB-170), and nobody else's lines are ever listed."""
    owner = ledger.owner_of(run).lower()
    me = person_of(run, {k.lower(): v for k, v in run.get("names", {}).items()}.get(owner, ""))
    if not me or owner != run["account"].lower():
        return []
    out, waits = [], {}

    def new(src):
        out.append({"id": "s%d" % (len(out) + 1), "src": " ".join(str(src).split())})
        return out[-1]["id"]

    for b in harvest["blockers"]:
        if person_of(run, b["who"]) == me and SEND_ASK.search(b["卡關"]):
            b["s"] = new(b["卡關"])
            waits[WAIT_PREFIX + cut(b["卡關"], 60)] = b["s"]
    for p in plan:
        if person_of(run, p["who"]) == me:
            p["s"] = [None if not x.startswith(WAIT_PREFIX) else
                      waits.get(x) or (new(x[len(WAIT_PREFIX):]) if SEND_ASK.search(x) else None) for x in p["lines"]]
    return out


def tokens(text):
    """What two texts can share: dates as M/D, English words and names of three letters or more, and each pair
    of neighbouring Chinese characters."""
    text = str(text).lower()
    days = {"%d/%d" % (int(m), int(d)) for m, d in re.findall(r"(?<!\d)(?:20\d\d[-/])?(\d{1,2})[-/](\d{1,2})(?!\d)", text)}
    return (days | set(re.findall(r"[a-z]{3,}", text))
            | {run[i:i + 2] for run in re.findall(r"[㐀-鿿]+", text) for i in range(len(run) - 1)})


def sent_mail_problem(d, entry, src, owner, today):
    """Why the mail named for a line does not show that it was sent, or "" when it does: the message stands in a
    saved Sent search, was sent by the owner in the last SENT_DAYS days, and its subject and To share at least
    SENT_SHARED tokens with the line."""
    mid = entry.get("message_id")
    if not isinstance(mid, str) or not re.fullmatch(r"[0-9a-f]+", mid):
        return "no message id"
    try:
        found = load_result(os.path.join(d, "sent-%s-search.txt" % entry["id"]))
        mail = load_result(os.path.join(d, "sent-%s.txt" % entry["id"]))
    except Refuse as e:
        return str(e)
    if not re.match(r"Found \d+ messages matching 'in:sent ", found):
        return "the search was not made in Sent"
    if mid not in re.findall(r"Message ID: ([0-9a-f]+)", found):
        return "the message is not in the Sent search"
    head = mail.partition("--- BODY ---")[0]
    get = lambda name: (re.search(r"^%s: (.*)$" % name, head, re.M) or [None, ""])[1]
    if parseaddr(get("From"))[1].strip().lower() != owner.strip().lower():
        return "the mail is not from the owner"
    try:
        day = parsedate_to_datetime(get("Date")).date()
    except (TypeError, ValueError, IndexError):
        return "the mail has no date"
    if not 0 <= (as_date(today) - day).days <= SENT_DAYS:
        return "the mail was not sent in the last %d days" % SENT_DAYS
    if len(tokens(src) & tokens(get("Subject") + " " + get("To"))) < SENT_SHARED:
        return "the mail's subject and To do not match the line"
    return ""


def gate_sent(raw, facts, d, owner):
    """{id: what is still open, "" for nothing} for the lines whose mail went, and why each other one stays as it
    is. A `rest` is one zh-TW line within 卡關's length that keeps nothing the line did not name (its numbers)."""
    if not raw:
        return {}, []
    if not isinstance(raw, dict):
        return {}, ["sent.json is not a JSON object"]
    asked = {x["id"]: x["src"] for x in facts.get("sent", [])}
    kept, dropped = {}, []
    for sid, entry in raw.items():
        if sid not in asked:
            dropped.append("%s: no such line" % sid)
            continue
        rest = entry.get("rest") if isinstance(entry, dict) else None
        if not isinstance(rest, str):
            dropped.append("%s: say in `rest` what is still open, \"\" for nothing" % sid)
            continue
        rest = " ".join(rest.split())
        if rest.startswith(WAIT_PREFIX):
            rest = rest[len(WAIT_PREFIX):].strip()
        why = sent_mail_problem(d, dict(entry, id=sid), asked[sid], owner, facts["today"])
        if not why and rest:
            new = [n for n in re.findall(r"\d+", rest) if n not in re.findall(r"\d+", asked[sid])]
            why = ("no zh-TW in the rest" if not CJK.search(rest)
                   else "the rest is longer than %d" % WORD_MAX["卡關"] if len(rest) > WORD_MAX["卡關"]
                   else "the rest names %s, the line does not" % "、".join(new) if new else "")
        if why:
            dropped.append("%s: %s" % (sid, why))
        else:
            kept[sid] = rest
    return kept, dropped


def apply_sent(facts, sent):
    """The facts with each settled line taken out, or replaced by what is still open, in the plan and under 卡關."""
    if not sent:
        return facts
    facts = json.loads(json.dumps(facts))
    for p in facts["plan"]:
        ids, ws = p.get("s") or [], p.get("w") or []
        rows = []
        for i, line in enumerate(p["lines"]):
            sid, w = (ids[i] if i < len(ids) else None), (ws[i] if i < len(ws) else None)
            if sid not in sent:
                rows.append((line, w))
            elif sent[sid]:
                rows.append((WAIT_PREFIX + sent[sid], None))
        p["lines"], p["w"] = [r[0] for r in rows], [r[1] for r in rows]
    facts["plan"] = [p for p in facts["plan"] if p["lines"]]
    left = []
    for b in facts["harvest"]["blockers"]:
        if b.get("s") not in sent:
            left.append(b)
        elif sent[b["s"]]:
            left.append(dict(b, 卡關=sent[b["s"]], w=None))
    facts["harvest"].update(blockers=left, settled=len(facts["harvest"]["blockers"]) - len(left))
    return facts


def gate_wording(raw, wording):
    """The zh-TW lines the run wrote ({id: line}) that may replace their English source, and why each
    other one may not. A kept line is one line, has Chinese in it, fits its kind's length, and keeps every
    item #, PR/issue # and spec ID its source names. A dropped line leaves its source in the mail."""
    if not raw:
        return {}, []
    if not isinstance(raw, dict):
        return {}, ["wording.json is not a JSON object"]
    by_id = {w["id"]: w for w in wording}
    kept, dropped = {}, []
    for wid, line in raw.items():
        w = by_id.get(wid)
        if not w:
            dropped.append("%s: no such line" % wid)
            continue
        t = " ".join(line.split()) if isinstance(line, str) else ""
        if t.startswith(WORD_PREFIX[w["kind"]]):
            t = t[len(WORD_PREFIX[w["kind"]]):].strip()
        missing = [k for k in dict.fromkeys(KEEP.findall(w["src"])) if k not in t]
        why = ("empty" if not t else "no zh-TW in it" if not CJK.search(t)
               else "longer than %d" % w["max"] if len(t) > w["max"]
               else "drops %s" % "、".join(missing) if missing else "")
        if why:
            dropped.append("%s: %s" % (wid, why))
        else:
            kept[wid] = t
    return kept, dropped


def read_block(run, key, wrow):
    rows = []
    for name, rng in run["pages"][key]:
        rows += parse_values(load_result(os.path.join(run["dir"], name + ".txt")), run["ledger"], rng)
    rows = [pad(r, 16) for r in rows]
    if len(rows) != int(wrow[5]):
        raise Refuse(6, "%s block has %d rows; its Weeks row says %s" % (wrow[0], len(rows), wrow[5]))
    if ledger.digest([r[3:] for r in rows]) != wrow[8]:
        raise Refuse(6, "%s block does not match its Weeks digest" % wrow[0])
    return rows


def derive(run, rows, prev_rows, today):
    if not os.path.exists(run["rules"]):
        raise Refuse(2, "the state rules are missing: install zynkr-gm (%s)" % run["rules"])
    cur = os.path.join(run["dir"], "rows.json")
    json.dump([dict(zip(ledger.TRACKER_HEADER, r[3:])) for r in rows], open(cur, "w", encoding="utf-8"), ensure_ascii=False)
    args = [sys.executable, run["rules"], cur, "--today", today, "--json"]
    if prev_rows:
        prev = os.path.join(run["dir"], "prev_rows.json")
        json.dump([dict(zip(ledger.TRACKER_HEADER, r[3:])) for r in prev_rows], open(prev, "w", encoding="utf-8"), ensure_ascii=False)
        args += ["--prev", prev]
    out = subprocess.run(args, capture_output=True, text=True)
    if out.returncode != 0:
        raise Refuse(3, "derive_state.py failed: %s" % out.stderr.strip()[:200])
    return json.loads(out.stdout)


def r_build(d, today):
    run = load_run(d)
    if run.get("notice") is not False:
        raise Refuse(2, "run `recap.py blocks` first (or this week takes the notice path)")
    ledger.monday(run["week"])
    rows = read_block(run, "s", run["row"])
    prev = read_block(run, "p", run["prev_row"]) if run.get("prev_row") else None
    names = {r[3]: r[6] for r in rows}
    if prev:
        names.update({r[3]: r[6] for r in prev if r[3] not in names})
    diff = ledger.diff_snapshots(prev, rows, ()) if prev else None
    st = derive(run, rows, prev, today)
    by_id = {r["id"]: r for r in st["rows"]}

    today_d = as_date(today)

    def flagged(state):
        return [{"#": r["id"], "項目": r["item"], "負責人": r["owner"], "why": why(state, r, today_d),
                 "evidence": r.get("evidence", [])}
                for r in st["rows"] if state in r["states"]]

    decisions = {"recorded": "Decisions" in run["pages"], "decided": [], "open": [], "actions": []}
    if decisions["recorded"]:
        drows = parse_values(load_result(os.path.join(d, "decisions.txt")), run["ledger"], run["pages"]["Decisions"])
        for r in (pad(x, 9) for x in drows):
            if r[0] != run["week"]:
                continue
            entry = {"類型": r[2], "內容": r[3], "負責人": r[4], "期限": r[5], "#": r[6], "狀態": r[8]}
            if r[2] in DECIDED:
                decisions["decided"].append(entry)
            elif r[2] == "行動":
                decisions["actions"].append(entry)
            elif r[2] in OPEN or r[2] != "進度":
                decisions["open"].append(entry)
    reports = {"recorded": "Reports" in run["pages"], "posted": [], "missing": [], "blockers": []}
    if reports["recorded"]:
        rrows = parse_values(load_result(os.path.join(d, "reports.txt")), run["ledger"], run["pages"]["Reports"])
        posters = []
        for r in (pad(x, 9) for x in rrows):
            if r[0] != run["week"]:
                continue
            posters.append(r[2])
            if r[7].strip():
                reports["blockers"].append({"who": run["names"].get(r[2]) or r[3] or r[2].split("@")[0],
                                            "部門": r[3], "卡關": r[7]})
        reports["posted"] = sorted(posters)
        reports["missing"] = [run["names"].get(e) or e.split("@")[0] for e in run["reporters"] if e not in posters]
    harvest = {"recorded": "Harvest" in run["pages"], "blockers": [], "quiet": [], "more": []}
    waiting = {}                 # per person, how many lines their harvest held waiting (its totals row, SKB-128)
    hrows = []
    for name, rng in run["pages"].get("Harvest", []):
        for r in (pad(x, 9) for x in parse_values(load_result(os.path.join(d, name + ".txt")), run["ledger"], rng)):
            if r[0] != run["week"]:
                continue
            hrows.append(r)
            # The name as `collect` recorded it. It resolved the file's name once, against every other
            # file of the week; resolving it again by first word would merge two people it kept apart.
            who = " ".join(r[3].split()) or r[2]
            if r[5] == "waiting":
                if r[6].strip():                       # a row with no text is no line, here as in the Doc's block
                    harvest["blockers"].append({"who": who, "卡關": r[6]})
            elif r[5] == "quiet" and who not in harvest["quiet"]:
                harvest["quiet"].append(who)
            elif r[5] == ledger.HARVEST_TOTALS and ledger.parse_totals(r[6]):
                waiting[who] = waiting.get(who, 0) + ledger.parse_totals(r[6])["waiting"]
    # `collect` keeps four waiting lines a person: the mail names how many more each harvest held
    listed = collections.Counter(b["who"] for b in harvest["blockers"])
    harvest["more"] = [{"who": w, "n": n - listed[w]} for w, n in waiting.items() if n > listed[w]]
    v4 = ledger.monday(run["week"]) >= ledger.monday(HARVEST_FROM)
    progress = {"recorded": harvest["recorded"], "span": harvest_span(run["week"]),
                "people": build_progress(run, hrows, names) if v4 and harvest["recorded"] else []}
    proposals = {"recorded": "Proposals" in run["pages"], "applied_ran": bool(run.get("applied")), "rows": []}
    if proposals["recorded"]:
        prows = parse_values(load_result(os.path.join(d, "proposals.txt")), run["ledger"], run["pages"]["Proposals"])
        for r in (pad(x, 15) for x in prows):
            if r[0] == run["week"]:
                proposals["rows"].append({"n": r[2], "#": r[3], "項目": r[4], "欄位": r[5], "現值": r[6],
                                          "建議值": r[7], "決定": r[12], "結果": r[14]})
    changes = []
    if diff:
        changes = [c for c in diff["changed"] if not c["cosmetic"]]
    pulse_state, pulse, pulse_links = run.get("pulse", "not-read"), None, {}
    if pulse_state == "fetched":
        # newest first; the first thread that is a real Pulse wins, so a newer look-alike cannot hide it.
        # Each thread's text is read first (SKB-185: the plain part), its HTML when the text has no line.
        found, text = None, ""
        pulse_owner = ledger.owner_of(run)
        html_files = run.get("pulse_html_files") or []
        for i, name in enumerate(run.get("pulse_files") or ["pulse.txt"]):
            text = load_result(os.path.join(d, name))
            found = parse_pulse(text, pulse_owner)
            if not found and i < len(html_files) and os.path.exists(os.path.join(d, html_files[i])):
                found = parse_pulse(load_result(os.path.join(d, html_files[i])), pulse_owner)
            if found:
                break
        plan_url = pulse_plan_url(text, pulse_owner) if found else None
        pulse = found or None
        pulse_state = "found" if pulse else "unreadable"
        if pulse and plan_url:
            # SKB-185: each person's 業務 lines link to their tab of the weekly plan page
            pulse_links = {person_of(run, n): "%s#plan-%s" % (plan_url, pulse_slug(n)) for n in pulse}
    facts = {"week": run["week"], "label": wb_label(run["week"]), "range": week_range(run["week"]),
             "today": today, "first_snapshot": prev is None, "items": names,
             "changes": changes, "added": diff["added"] if diff else [], "removed": diff["removed"] if diff else [],
             "overdue": flagged("OVERDUE"), "ends_soon": flagged("ENDS_SOON"),
             "undated": [x for x in flagged("UNDATED") if by_id[x["#"]]["priority"] in ("P0", "P1")],
             "propose_done": flagged("PROPOSE_DONE"), "paused": flagged("PAUSED"),
             "unknown_status": flagged("UNKNOWN_STATUS"),
             "decisions": decisions, "reports": reports, "harvest": harvest, "v4": v4, "progress": progress,
             "proposals": proposals, "pulse": pulse_state,
             "skills": {"state": run.get("skills", "off"),
                        "since": wb_label(run["skills_prev_week"]) if run.get("skills") == "diffed" else "",
                        "gap": run.get("skills") == "diffed" and run["skills_prev_week"] != previous_week(run["week"]),
                        "lines": skills.lines_for(run["skill_changes"], d) if run.get("skills") == "diffed" else []},
             "links": {"tracker": run["tracker_url"], "doc": run["doc_url"], "ledger": run["ledger_url"]}}
    facts["plan"], facts["plan_dropped"] = build_plan(run, names, decisions["actions"], facts, pulse, progress["people"])
    facts["pulse_links"] = pulse_links
    facts["wording"] = build_wording(run, facts["plan"], pulse, harvest)
    facts["sent"] = build_sent(run, facts["plan"], harvest)
    json.dump(facts, open(os.path.join(d, "facts.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    run.update(built=True)
    save_run(run)
    return {"week": run["week"], "label": facts["label"], "first_snapshot": facts["first_snapshot"],
            "changes": len(changes) + len(facts["added"]) + len(facts["removed"]),
            "overdue": [x["#"] for x in facts["overdue"]], "ends_soon": [x["#"] for x in facts["ends_soon"]],
            "undated": [x["#"] for x in facts["undated"]], "propose_done": [x["#"] for x in facts["propose_done"]],
            "decided": len(decisions["decided"]), "open_decisions": len(decisions["open"]),
            "blockers": len((harvest if v4 else reports)["blockers"]), "proposals": len(proposals["rows"]) if proposals["recorded"] else None,
            "plan": {p["who"]: len(p["lines"]) for p in facts["plan"]}, "plan_dropped": facts["plan_dropped"],
            "progress": {e["who"]: e["from"] for e in progress["people"]},
            "pulse": pulse_state, "skills": facts["skills"]["state"], "skill_lines": len(facts["skills"]["lines"]),
            "facts": os.path.join(d, "facts.json"),
            "tldr": "write at most 3 lines to tldr.json (a JSON list); each must cite an item # from facts.items",
            "wording": ("word %d English lines in zh-TW to wording.json ({id: line}, from facts.wording)"
                        % len(facts["wording"])) if facts["wording"] else "none",
            "sent": ("look up %d lines in Sent, from facts.sent, and write sent.json ({id: {message_id, rest}})"
                     % len(facts["sent"])) if facts["sent"] else "none"}


# ── rendering ────────────────────────────────────────────────────────────────
def esc(s):
    return html.escape(str(s), quote=False)


FIELD = {"狀態": "狀態", "開始": "開始", "結束": "結束", "負責人": "負責人", "協助者": "協助者", "Priority": "優先",
         "重要": "重要", "緊急": "緊急", "項目（正規化）": "名稱", "主類別": "主類別", "子類別": "子類別", "備註": "備註"}


def gate_tldr(lines, items):
    kept, dropped = [], []
    for line in lines[:3]:
        line = str(line).strip()
        cited = [m for m in ITEM_NUM.findall(line) if m in items]
        (kept if line and cited else dropped).append(line)
    return kept, dropped + [str(x) for x in lines[3:]]


def subject_for(facts):
    n_changes = len(facts["changes"]) + len(facts["added"]) + len(facts["removed"])
    parts = []
    parts.append("第一次記錄" if facts["first_snapshot"] else "變更 %d 件" % n_changes)
    parts.append("決議 %d 件" % len(facts["decisions"]["decided"]) if facts["decisions"]["recorded"] else "決議沒記到")
    parts.append("逾期 %d 件" % len(facts["overdue"]))
    return "【週報】%s 那週 — %s" % (facts["label"], " · ".join(parts))


def li(text):
    return "<li>%s</li>" % text


NOTE_SPLIT = re.compile(r"[｜\r\n]+")


def note_parts(value):
    """A 備註 cell's entries. The tracker keeps a 備註 as one cell of dated entries joined by ｜ or a
    line break, so the entries are the unit a reader follows (SKB-164)."""
    return [p.strip() for p in NOTE_SPLIT.split(str(value or "")) if p.strip()]


def change_li(num, item, column, old, new):
    """One change line for 上週改了什麼 and 上週的變更提案. A short field reads as old → new. A 備註
    change shows only the entries it added or dropped, each as a sub-bullet: printing the whole cell
    twice buried the one new line (W47's #4.05 ran to ~1,200 characters for a 21-character entry)."""
    head = "#%s %s — %s" % (esc(num), esc(item), esc(FIELD.get(column, column)))
    if column != "備註":
        return li("%s：%s → %s" % (head, esc(old or "（空白）"), esc(new or "（空白）")))
    was, now = note_parts(old), note_parts(new)
    added = [p for p in now if p not in was]
    dropped = [p for p in was if p not in now]
    if not (added or dropped):
        return li("%s：只改了格式，內容沒變" % head)
    if added and dropped:
        subs = [li("新增：" + esc(p)) for p in added] + [li("刪掉：" + esc(p)) for p in dropped]
        return li("%s改了：<ul>%s</ul>" % (head, "".join(subs)))
    return li("%s%s：<ul>%s</ul>" % (head, "新增" if added else "刪掉", "".join(li(esc(p)) for p in added or dropped)))


def render_html(facts, tldr, zh=None):
    zh = zh or {}
    kinds = {w["id"]: w["kind"] for w in facts.get("wording", [])}

    def plan_line(p, i, line):
        ids = p.get("w") or []
        wid = ids[i] if i < len(ids) else None
        return WORD_PREFIX[kinds[wid]] + zh[wid] if wid in zh and wid in kinds else line

    o = ['<div style="font-family:-apple-system,Segoe UI,Noto Sans TC,sans-serif;font-size:14px;line-height:1.6;color:#0F0F0E;max-width:680px">']
    o.append("<p>%s（%s）的週報，資料來自主追蹤表每週五的快照和週報帳本。</p>" % (esc(facts["label"]), esc(facts["range"])))
    if tldr:
        o.append("<h3>重點</h3><ul>%s</ul>" % "".join(li(esc(t)) for t in tldr))
    pg = facts.get("progress")
    if facts.get("v4") and pg:
        o.append("<h3>上週進度</h3>")
        if not pg["recorded"]:
            o.append("<p>上週的收成沒有記到帳本，這裡沒有進度可列</p>")
        elif not pg["people"]:
            o.append("<p>上週沒有人的收成有紀錄</p>")
        else:
            o.append("<p>收成 %s（週三 20:00 截止），是週四會議看到的那一份。週四之後做的，下週一才會出現</p>" % esc(pg["span"]))
            for e in pg["people"]:
                c = e["counts"]
                if not c and not e["lines"]:
                    continue                               # only a waiting line, and no count: 卡關 has it
                head = "<b>%s</b>%s" % (esc(e["who"]), "　完成 %d · 進行中 %d · 在等 %d"
                                        % (c["shipped"], c["moving"], c["waiting"]) if c else "")
                lines = [li(esc(x)) for x in e["lines"]] + ([li(esc(e["more"]))] if e["more"] else [])
                o.append("<p>%s</p>%s" % (head, "<ul>%s</ul>" % "".join(lines) if lines else ""))
    o.append("<h3>這週的計畫</h3>")
    links = facts.get("pulse_links") or {}
    for p in facts.get("plan", []):
        tab = links.get(p["who"])
        o.append("<p><b>%s</b></p><ul>%s</ul>" % (esc(p["who"]), "".join(
            li(esc(plan_line(p, i, x)) + (' · <a href="%s">週計畫</a>' % esc(tab) if tab and x.startswith("業務：") else ""))
            for i, x in enumerate(p["lines"]))))
    if not facts.get("plan"):
        o.append("<p>這週沒有排定的行動、到期或缺日期的項目</p>")
    if facts.get("pulse") != "found":
        o.append("<p>業務的下一步沒有列：%s</p>" % ("這封信寄出前沒有收到 Sales Pulse" if facts.get("pulse") == "missing"
                                                   else "Sales Pulse 這次讀不到"))
    o.append("<h3>上週改了什麼</h3>")
    if facts["first_snapshot"]:
        o.append("<p>這是第一張快照，下週起才有前後可以比</p>")
    elif not (facts["changes"] or facts["added"] or facts["removed"]):
        o.append("<p>主追蹤表上週沒有任何變動</p>")
    else:
        rows = [change_li(c["#"], c["項目"], c["column"], c["old"], c["new"]) for c in facts["changes"]]
        rows += [li("#%s %s — 新增（%s）" % (esc(a["#"]), esc(a["項目"]), esc(a["狀態"]))) for a in facts["added"]]
        rows += [li("#%s %s — 從表上移除了" % (esc(r["#"]), esc(r["項目"]))) for r in facts["removed"]]
        o.append("<ul>%s</ul>" % "".join(rows))
    o.append("<h3>要注意的</h3>")
    groups = []
    for key, title in (("overdue", "逾期"), ("ends_soon", "兩週內到期"), ("undated", "P0/P1 還沒排日期"),
                       ("propose_done", "備註看起來做完了，狀態還沒改"), ("unknown_status", "狀態寫法不在清單裡")):
        if facts[key]:
            items = "".join(li("#%s %s（%s）— %s" % (esc(x["#"]), esc(x["項目"]), esc(x["負責人"] or "沒有負責人"),
                                                     esc(x["why"]))) for x in facts[key])
            groups.append("<p><b>%s（%d 件）</b></p><ul>%s</ul>" % (title, len(facts[key]), items))
    o.append("".join(groups) if groups else "<p>沒有逾期、快到期或缺日期的項目</p>")
    o.append("<h3>上週談定的事</h3>")
    dec = facts["decisions"]
    if not dec["recorded"]:
        o.append("<p>上週的決議沒有記到帳本，請看週四的 Doc 區塊</p>")
    elif not (dec["decided"] or dec["open"]):
        o.append("<p>上週會議沒有記下決議</p>")
    else:
        if dec["decided"]:
            o.append("<ul>%s</ul>" % "".join(
                li("%s%s%s" % ("放棄：" if x.get("類型") == "放棄" else "", esc(x["內容"]),
                               (" — " + esc("，".join(v for v in (x["負責人"], x["期限"]) if v)))
                               if (x["負責人"] or x["期限"]) else ""))
                for x in dec["decided"]))
        if dec["open"]:
            o.append("<p>還沒定案</p><ul>%s</ul>" % "".join(li(esc(x["內容"])) for x in dec["open"]))
    pr = facts.get("proposals") or {}
    if pr.get("recorded"):
        o.append("<h3>上週的變更提案</h3>")
        prs = pr["rows"]

        def pline(x):
            return change_li(x["#"], x["項目"], x["欄位"], x["現值"], x["建議值"])
        if not prs:
            o.append("<p>上週沒有變更提案</p>")
        elif not pr["applied_ran"]:
            o.append("<p>提案記下了，但週末沒有記到核准結果（可能沒有回覆，或套用那一步沒有跑完），%d 件都沒有套用</p>" % len(prs))
        else:
            for key, title in (("would-apply", "試行中：核准了，但試行期間不寫進總表。如果套用，會改這些"),
                               ("to-apply", "核准了，已寫進總表（有人手改過的格子會跳過）"),
                               ("applied", "已套用到總表"), ("退回", "退回"), ("未回覆", "回覆裡沒寫到，這次不套用")):
                xs = [x for x in prs if x["結果"] == key]
                if xs:
                    o.append("<p><b>%s（%d 件）</b></p><ul>%s</ul>" % (title, len(xs), "".join(pline(x) for x in xs)))
    sk = (facts.get("skills") or {}).get("lines") or []
    if sk:
        o.append("<h3>技能更新</h3>")
        if facts["skills"].get("gap"):
            o.append("<p>上一份技能紀錄是 %s 那週，以下是從那週到現在的變動</p>" % esc(facts["skills"]["since"]))
        o.append("<ul>%s</ul>" % "".join(
            li(esc(x["text"]) + ((' (<a href="%s">#%d</a>)' % (esc(x["url"]), x["number"])) if x["url"] else ""))
            for x in sk[:skills.SHOWN]))
        if len(sk) > skills.SHOWN:
            o.append("<p>還有 %d 個</p>" % (len(sk) - skills.SHOWN))
        o.append("<p>用 workbench 技能的人：在 Claude Code 打 /skill-sync</p>")
    o.append("<h3>卡關</h3>")
    rep, hv = facts["reports"], facts.get("harvest")
    if facts.get("v4"):
        if not hv["recorded"]:
            o.append("<p>上週的 harvest 沒有記到帳本</p>")
        else:
            o.append("<ul>%s</ul>" % "".join(li("%s：%s" % (esc(b["who"]), esc(zh.get(b.get("w")) or b["卡關"])))
                                             for b in hv["blockers"])
                     if hv["blockers"] else "<p>上週回報的都已經寄出</p>" if hv.get("settled") else "<p>沒有人回報卡關</p>")
            if hv.get("more"):
                o.append("<p>另有沒列出的：%s（見各人的收成檔）</p>"
                         % esc("、".join("%s %d 件" % (m["who"], m["n"]) for m in hv["more"])))
            if hv["quiet"]:
                o.append("<p>上週 harvest 沒有資料：%s</p>" % esc("、".join(hv["quiet"])))
    elif not rep["recorded"]:
        o.append("<p>上週的週報沒有記到帳本</p>")
    else:
        o.append("<ul>%s</ul>" % "".join(li("%s：%s" % (esc(b["who"]), esc(b["卡關"]))) for b in rep["blockers"])
                 if rep["blockers"] else "<p>沒有人回報卡關</p>")
        if rep["missing"]:
            o.append("<p>上週沒交週報：%s</p>" % esc("、".join(rep["missing"])))
    links = facts["links"]
    o.append('<p style="color:#6F6B62;font-size:12px">主追蹤表 <a href="%s">開啟</a>%s · 週報帳本 <a href="%s">開啟</a></p>'
             % (esc(links["tracker"]), (' · 週報 Doc <a href="%s">開啟</a>' % esc(links["doc"])) if links["doc"] else "",
                esc(links["ledger"])))
    o.append("</div>")
    return "".join(o)


def audience_for(run):
    """Who gets this recap: every reporter when the audience is `team` and the recap's Monday is on or
    after `recap_team_from` (when set); the owner alone otherwise."""
    if run.get("recap_to"):
        return "team"
    if run["audience"] != "team":
        return "owner"
    if run.get("team_from") and ledger.monday(run["runner_week"]).isoformat() < run["team_from"]:
        return "owner"
    return "team"


def self_copy(to, account):
    """The owner's own address when `to` leaves it out, else "" (SKB-159). Gmail files a mail you send
    to a group you are in under Sent only, so a recap the owner sent to the team address never reached
    the owner's own inbox; a bcc to the owner does. A `to` that already names the owner needs none.
    `account` is the owner's address (`ledger.owner_of`), never a separate account that only runs the
    loop (SKB-170): that one keeps its copy in Sent, and the owner must not depend on being a member
    of the list."""
    acct = (account or "").strip()
    named = [addr.strip().lower() for _, addr in getaddresses([to or ""])]
    return "" if not acct or acct.lower() in named else acct


def sent_check(to, prefix):
    """How the run tells this mail already went. Sent to its first address in the last three days,
    25 a page, and a subject that starts with `prefix`: the recap's subject ends in counts (逾期 N 件
    moves with the day), so an exact match missed a send made the day before (SKB-091 review)."""
    return {"query": "in:sent newer_than:3d to:%s" % to.split(",")[0].strip(), "page_size": 25, "prefix": prefix}


def r_render(d, tldr_path, wording_path=None, sent_path=None):
    run = load_run(d)
    if not run.get("built"):
        raise Refuse(2, "run `recap.py build` first")
    facts = json.load(open(os.path.join(d, "facts.json"), encoding="utf-8"))
    try:
        lines = json.load(open(tldr_path, encoding="utf-8")) if tldr_path else []
    except (OSError, ValueError) as e:
        raise Refuse(3, "cannot read the TL;DR (%s)" % e)
    if not isinstance(lines, list):
        raise Refuse(3, "the TL;DR must be a JSON list of lines")
    try:
        raw = json.load(open(wording_path, encoding="utf-8")) if wording_path else {}
    except (OSError, ValueError) as e:
        raise Refuse(3, "cannot read the wording (%s)" % e)
    try:
        sent_raw = json.load(open(sent_path, encoding="utf-8")) if sent_path else {}
    except (OSError, ValueError) as e:
        raise Refuse(3, "cannot read the sent lines (%s)" % e)
    sent, sent_dropped = gate_sent(sent_raw, facts, d, ledger.owner_of(run))
    zh, zh_dropped = gate_wording(raw, facts.get("wording", []))
    kept, dropped = gate_tldr(lines, facts["items"])
    subject = subject_for(facts)
    body = render_html(apply_sent(facts, sent), kept, zh)
    path = os.path.join(d, "recap.html")
    open(path, "w", encoding="utf-8").write(body)
    run.update(rendered=True, subject=subject)
    save_run(run)
    audience = audience_for(run)
    owner = ledger.owner_of(run)
    to = run.get("recap_to") or (",".join(run["reporters"]) if audience == "team" else owner)
    return {"subject": subject, "to": to, "bcc": self_copy(to, owner), "audience": audience,
            "body_path": path, "body_format": "html", "tldr_kept": len(kept), "tldr_dropped": dropped,
            "wording_kept": len(zh), "wording_left": len(facts.get("wording", [])) - len(zh), "wording_dropped": zh_dropped,
            "sent_settled": sorted(sent), "sent_dropped": sent_dropped,
            "sent_check": sent_check(to, "【週報】%s 那週 —" % facts["label"])}


def r_notice(d):
    run = load_run(d)
    if not run.get("notice"):
        raise Refuse(2, "this week does not take the notice path")
    label = wb_label(run["week"])
    subject = "【週報】%s 那週沒有產出：週五的快照沒有記到" % label
    body = ("<p>%s（%s）那週，主追蹤表週五的快照沒有記到週報帳本（%s），所以這週一的週報沒有寄出。</p>"
            "<p>週五晚上會照常再拍一張，下週一的週報會從那張開始比。要補看這週的狀況，請直接開主追蹤表。</p>"
            "<p><a href=\"%s\">主追蹤表</a> · <a href=\"%s\">週報帳本</a></p>"
            % (esc(label), esc(week_range(run["week"])), esc(run["reason"]), esc(run["tracker_url"]), esc(run["ledger_url"])))
    path = os.path.join(d, "notice.html")
    open(path, "w", encoding="utf-8").write(body)
    owner = ledger.owner_of(run)
    return {"subject": subject, "to": owner, "body_path": path, "body_format": "html",
            "sent_check": sent_check(owner, subject)}


# ── CLI ──────────────────────────────────────────────────────────────────────
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("start")
    s.add_argument("--runner-week", required=True)
    s.add_argument("--config")
    for name in ("blocks", "notice", "pulse", "skills"):
        p = sub.add_parser(name)
        p.add_argument("--dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--dir", required=True)
    b.add_argument("--today", required=True)
    r = sub.add_parser("render")
    r.add_argument("--dir", required=True)
    r.add_argument("--tldr")
    r.add_argument("--wording")
    r.add_argument("--sent")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    try:
        if a.cmd == "start":
            emit(r_start(a.runner_week, a.config))
        elif a.cmd == "blocks":
            emit(r_blocks(a.dir))
        elif a.cmd == "build":
            emit(r_build(a.dir, a.today))
        elif a.cmd == "render":
            emit(r_render(a.dir, a.tldr, a.wording, a.sent))
        elif a.cmd == "notice":
            emit(r_notice(a.dir))
        elif a.cmd == "pulse":
            emit(r_pulse(a.dir))
        elif a.cmd == "skills":
            emit(r_skills(a.dir))
        else:
            ap.print_help()
            return 2
    except Refuse as e:
        print("recap.py: %s" % e, file=sys.stderr)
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

    check("previous week", previous_week("2026-W41"), "2026-W40")
    check("previous week across a year", previous_week("2027-W01"), "2026-W53")
    check("WB label", wb_label("2026-W41"), "WB 10/5")
    check("range", week_range("2026-W41"), "10/5–10/11")
    # a 備註 change shows only the entries it added or dropped, as sub-bullets (SKB-164); W47's #4.05 and #6.10
    w47_old = "Folder：規劃稿｜2026-10-19（W43）同步：開營 12/14\r\n11/05 說明會先辦 11/8 一場｜2026-11-09：加開直播"
    check("備註 append → only the new entry", change_li("4.05", "陪跑課", "備註", w47_old, w47_old + "\r\n11/19 週會：12/14 開課照舊"),
          "<li>#4.05 陪跑課 — 備註新增：<ul><li>11/19 週會：12/14 開課照舊</li></ul></li>")
    check("備註 ｜-joined append → one sub-bullet per entry",
          change_li("6.10", "LMS", "備註", "a｜b", "a｜b｜2026-11-16（Ann）：c｜2026-11-18（Ann）：d"),
          "<li>#6.10 LMS — 備註新增：<ul><li>2026-11-16（Ann）：c</li><li>2026-11-18（Ann）：d</li></ul></li>")
    check("備註 from blank", change_li("1.01", "x", "備註", "", "10/8 會議：x"),
          "<li>#1.01 x — 備註新增：<ul><li>10/8 會議：x</li></ul></li>")
    check("備註 entry dropped", change_li("1.01", "x", "備註", "a｜b", "a"), "<li>#1.01 x — 備註刪掉：<ul><li>b</li></ul></li>")
    check("備註 entry edited → 改了 with both", change_li("1.01", "x", "備註", "a｜等驗收", "a｜已驗收"),
          "<li>#1.01 x — 備註改了：<ul><li>新增：已驗收</li><li>刪掉：等驗收</li></ul></li>")
    check("備註 only the separators changed", change_li("1.01", "x", "備註", "a｜b", "a\r\nb"),
          "<li>#1.01 x — 備註：只改了格式，內容沒變</li>")
    check("備註 entry escaped", change_li("1.01", "x", "備註", "", "<b>x</b>"),
          "<li>#1.01 x — 備註新增：<ul><li>&lt;b&gt;x&lt;/b&gt;</li></ul></li>")
    # the zh-TW wording gate (SKB-166): one line, Chinese, within its length, every item #, PR # and spec ID kept
    wd = [{"id": "w1", "kind": "業務", "who": "Ann", "src": "task on #4.05 is 6 days overdue, do it", "max": 60},
          {"id": "w2", "kind": "卡關", "who": "Ann", "src": "Say merge 86 for PLAT-087 (zynkr-ai-platform#86)", "max": 80}]
    check("wording kept, 業務 prefix stripped",
          gate_wording({"w1": "業務：#4.05 的待辦逾期 6 天，請處理", "w2": "請說 merge 86，合併 PLAT-087（#86）"}, wd),
          ({"w1": "#4.05 的待辦逾期 6 天，請處理", "w2": "請說 merge 86，合併 PLAT-087（#86）"}, []))
    check("wording that drops an item # or a PR #, or has no Chinese, or runs long, or names no line",
          gate_wording({"w1": "待辦逾期 6 天", "w2": "請合併 PLAT-087", "w3": "多的", "w9": "x"}, wd)[1],
          ["w1: drops 4.05", "w2: drops #86", "w3: no such line", "w9: no such line"])
    check("a 在等你 prefix copied into a 卡關 line is stripped",
          gate_wording({"w2": "在等你：請說 merge 86，合併 PLAT-087（#86）"}, wd)[0], {"w2": "請說 merge 86，合併 PLAT-087（#86）"})
    check("wording in English, or empty, or too long",
          gate_wording({"w1": "do #4.05 now", "w2": ""}, wd)[1] + gate_wording({"w1": "#4.05 " + "很" * 60}, wd)[1],
          ["w1: no zh-TW in it", "w2: empty", "w1: longer than 60"])
    check("english(): a sentence quoting a Chinese term is English; zh-TW with English terms is not",
          [english(x) for x in ("Grant the student the 作業本 access they asked for",
                                "the open task 「Ann：時段信沒回」 on Ann is 6 days overdue, do it",
                                "陪跑營藍圖、學習地圖、五份週簡報與作業 hub 已私下上線，每堂以 10 分鐘 skill demo 收尾",
                                "等客戶回覆", "Send Ann the 作業本 link")], [True, True, False, False, True])
    check("english(): a Pulse step holding more Chinese than English is still an English sentence (SKB-206)",
          [english(x) for x in ("follow-up due on 王小明 — 個人陪跑（6 週）、李小華 — 個人陪跑（6 週）、陳小美 — 企業內訓提案（第二階段）",
                                "open task 「問他們要不要約下週的時間，順便確認上次說的報價單有沒有收到」 on 範例公司內訓 is 4 days overdue, do it or re-date it",
                                "陪跑營每一堂都用 Claude Code skill demo 收尾，學員自己做一次", "等 Ann 看過 landing page 的文案和價格再上線")], [True, True, False, False])
    # SKB-206: the owner's waiting lines a sent mail settles
    srun = {"roster": ["Ann Lee", "Bob Wu"], "aliases": {}, "account": "Ann@example.com", "names": {"ann@example.com": "Ann"}}

    def sent_facts(run):
        hv = {"blockers": [{"who": "Ann", "卡關": "Send Bob the 10/5 recap draft"}, {"who": "Bob Wu", "卡關": "send the quote"},
                           {"who": "Ann", "卡關": "pick a room"}]}
        pl = [{"who": "Ann Lee", "lines": ["#1.01 寄出邀請", "在等你：Send Bob the 10/5 recap draft", "在等你：把 10/5 會後整理寄給 Bob，再選場地"],
               "w": [None, "w1", None]},
              {"who": "Bob Wu", "lines": ["在等你：send the quote"], "w": [None]}]
        return {"today": "2026-10-12", "plan": pl, "harvest": hv, "sent": build_sent(run, pl, hv)}

    sf = sent_facts(srun)
    check("build_sent: only the owner's own waiting lines that ask to send, and one id for a line that stands twice",
          ([x["src"] for x in sf["sent"]], [p.get("s") for p in sf["plan"]], [b.get("s") for b in sf["harvest"]["blockers"]]),
          (["Send Bob the 10/5 recap draft", "把 10/5 會後整理寄給 Bob，再選場地"], [[None, "s1", "s2"], None], ["s1", None, None]))
    check("build_sent: nothing when another account runs the loop, or the owner has no name",
          (sent_facts(dict(srun, account="bot@example.com", owner="ann@example.com"))["sent"], sent_facts(dict(srun, names={}))["sent"]), ([], []))
    sdir = tempfile.mkdtemp(prefix="recap-sent-")

    def sent_try(rest="", mid="1a2b", q="in:sent to:bob@example.com", frm="Ann Lee <ann@example.com>", day="Mon, 5 Oct 2026 13:40:00 +0000",
                 subject="會後整理｜10/5 Ann × Bob", sid="s1"):
        open(os.path.join(sdir, "sent-%s-search.txt" % sid), "w", encoding="utf-8").write(
            "Found 1 messages matching '%s':\n\n  1. Message ID: 1a2b\n     Thread ID: 1a2b\n" % q)
        open(os.path.join(sdir, "sent-%s.txt" % sid), "w", encoding="utf-8").write(
            "Subject: %s\nFrom: %s\nDate: %s\nMessage-ID: <x@example.com>\nTo: bob@example.com\n\n--- BODY ---\nFrom: ann@example.com\n"
            % (subject, frm, day))
        return gate_sent({sid: {"message_id": mid, "rest": rest}}, sf, sdir, "ann@example.com")

    try:
        check("a sent mail settles its line, and what is still open stays", (sent_try(), sent_try("在等你：場地還沒選")),
              (({"s1": ""}, []), ({"s1": "場地還沒選"}, [])))
        check("a mail that does not show the line was sent leaves it, with the reason",
              [sent_try(**k)[1][0][4:] for k in (dict(mid="ffff"), dict(q="to:bob@example.com"), dict(frm="Bob <bob@example.com>"),
                                                dict(frm='"ann@example.com" <eve@example.net>'), dict(day="Mon, 31 Aug 2026 13:40:00 +0000"),
                                                dict(day="Tue, 13 Oct 2026 13:40:00 +0000"), dict(day="soon"), dict(subject="午餐"), dict(mid=""))],
              ["the message is not in the Sent search", "the search was not made in Sent", "the mail is not from the owner",
               "the mail is not from the owner", "the mail was not sent in the last 28 days", "the mail was not sent in the last 28 days",
               "the mail has no date", "the mail's subject and To do not match the line", "no message id"])
        check("a rest in English, too long, or with a number the line does not name is refused, and the line stays",
              [sent_try(x)[1][0][4:] for x in ("pick a room", "選" * 81, "12/1 前選場地")],
              ["no zh-TW in the rest", "the rest is longer than 80", "the rest names 12、1, the line does not"])
        check("no saved mail, no rest, an unknown id or a list settles nothing",
              (gate_sent({"s2": {"message_id": "1a2b", "rest": ""}}, sf, sdir, "ann@example.com")[0],
               gate_sent({"s1": {"message_id": "1a2b"}, "s9": {}}, sf, sdir, "ann@example.com"), gate_sent(["s1"], sf, sdir, "ann@example.com")),
              ({}, ({}, ['s1: say in `rest` what is still open, "" for nothing', "s9: no such line"]), ({}, ["sent.json is not a JSON object"])))
    finally:
        shutil.rmtree(sdir, ignore_errors=True)
    sa = apply_sent(sf, {"s1": "", "s2": "場地還沒選"})
    check("a settled line leaves the plan and 卡關, one with a rest shows it, and every other line stays",
          (sa["plan"], [b["卡關"] for b in sa["harvest"]["blockers"]], sa["harvest"]["settled"], len(sf["plan"][0]["lines"])),
          ([dict(sf["plan"][0], lines=["#1.01 寄出邀請", "在等你：場地還沒選"], w=[None, None]), sf["plan"][1]],
           ["send the quote", "pick a room"], 1, 3))
    check("a person whose only line is settled leaves the plan",
          apply_sent({"plan": [{"who": "Ann", "lines": ["在等你：x"], "s": ["s1"]}], "harvest": {"blockers": []}}, {"s1": ""})["plan"], [])
    check("no wording file is no change", gate_wording({}, wd), ({}, []))
    check("a wording list is refused whole", gate_wording(["#4.05 請處理"], wd), ({}, ["wording.json is not a JSON object"]))
    bw_plan = [{"who": "Ann Lee", "lines": ["#1.01 做完", "在等你：waiting on the brief", pulse_line("call the client back"),
                                            pulse_line("已經是中文的一步")]}]
    bw_hv = {"blockers": [{"who": "Ann Lee", "卡關": "waiting on  the  brief"}, {"who": "Bob Wu", "卡關": "等客戶回覆"}]}
    bw = build_wording({"roster": ["Ann Lee", "Bob Wu"], "aliases": {}}, bw_plan,
                       {"Ann": (1, 5, ["call the client back", "已經是中文的一步"])}, bw_hv)
    check("build_wording: an English 卡關 (and its 在等你 line) and an English Pulse step, by id; Chinese ones are left",
          ([(w["id"], w["kind"], w["who"], w["src"]) for w in bw], bw_plan[0]["w"], [b["w"] for b in bw_hv["blockers"]]),
          ([("w1", "卡關", "Ann Lee", "waiting on the brief"), ("w2", "業務", "Ann Lee", "call the client back")],
           [None, "w1", "w2", None], ["w1", None]))
    check("a short field stays old → new", change_li("1.01", "x", "狀態", "未開始", "進行中"),
          "<li>#1.01 x — 狀態：未開始 → 進行中</li>")
    check("a short field cleared", change_li("1.01", "x", "結束", "11/30", ""), "<li>#1.01 x — 結束：11/30 → （空白）</li>")
    # the plan (SKB-091): order, the five-line cap, an item listed once, uncited lines dropped, names
    prun = {"roster": ["Ann Lee", "Bob Wu"], "aliases": {"Fish": "Bob Wu"}}
    check("a first name finds the roster name", person_of(prun, "Ann"), "Ann Lee")
    check("an alias finds the roster name", person_of(prun, "Fish"), "Bob Wu")
    check("an unknown name stays", person_of(prun, "Zed"), "Zed")
    check("All is everyone", person_of(prun, "All"), "全體")
    pitems = {n: "x" for n in ("1.01", "1.02", "1.03", "1.04", "1.05", "1.06")}
    pacts = [{"內容": "交付", "負責人": "Ann Lee", "期限": "2026-10-20", "#": "1.01"},
             {"內容": "找講師", "負責人": "Ann Lee", "期限": "", "#": "新"},
             {"內容": "全員看", "負責人": "All", "期限": "", "#": "1.02"},
             {"內容": "一起做", "負責人": "Ann Lee、Bob Wu", "期限": "", "#": "1.03"}]
    pflag = {"overdue": [{"#": "1.01", "項目": "x", "負責人": "Ann Lee", "why": "過期"}],
             "ends_soon": [{"#": "1.04", "項目": "x", "負責人": "Ann Lee", "why": "快到"}],
             "undated": [{"#": "1.05", "項目": "x", "負責人": "Ann Lee", "why": "沒日期"},
                         {"#": "1.06", "項目": "x", "負責人": "Ann Lee", "why": "沒日期"}]}
    plan, pdrop = build_plan(prun, pitems, pacts, pflag, {"Ann": (1, 5, ["s1", "s2"]), "Fish": (0, 5, ["claim 5 leads"])})
    check("plan: people in roster order, everyone last", [p["who"] for p in plan], ["Ann Lee", "Bob Wu", "全體"])
    check("plan: actions, then due, then undated; an item once; five at most, so the Pulse waits",
          plan[0]["lines"], ["#1.01 交付（10/20 前）", "#1.03 一起做", "#1.04 x — 快到", "#1.05 x — 沒日期", "#1.06 x — 沒日期"])
    check("plan: the Pulse's steps come last, under the roster name", plan[1]["lines"], ["#1.03 一起做", "業務：claim 5 leads"])
    check("plan: an action for a new item cites nothing and is dropped", pdrop, 1)
    # SKB-128: what last week's harvest left open joins the plan after a person's actions, on top of the five
    popen = [{"who": "Ann Lee", "moving": ["1.02", "1.02", "1.04", "1.07", "1.03", "1.08", "1.09"], "waiting": ["w1", "w2", "w3"]},
             {"who": "Cat Ho", "moving": [], "waiting": ["等報價"]}]
    plan2, _ = build_plan(prun, dict(pitems, **{"1.08": "報告（清華分會，1/23）", "1.09": "y"}), pacts, pflag,
                          {"Ann": (1, 5, ["s1", "s2"])}, popen)
    check("plan: two items left in motion and two waiting lines follow the actions and take no place of the five; an "
          "item already acted on, due anyway, named twice or not in the tracker is not repeated, and a name drops its closing note",
          plan2[0]["lines"],
          ["#1.01 交付（10/20 前）", "#1.03 一起做", "#1.02 x — 上週還在進行", "#1.08 報告 — 上週還在進行", "在等你：w1", "在等你：w2",
           "#1.04 x — 快到", "#1.05 x — 沒日期", "#1.06 x — 沒日期"])
    check("plan: someone with nothing but a harvest still gets their waiting line, after the roster and before 全體",
          [(x["who"], x["lines"]) for x in plan2[1:]],
          [("Bob Wu", ["#1.03 一起做"]), ("Cat Ho", ["在等你：等報價"]), ("全體", ["#1.02 全員看"])])
    check("plan: with no harvest it is the plan it was", build_plan(prun, pitems, pacts, pflag, {"Ann": (1, 5, ["s1", "s2"])})[0][0]["lines"],
          plan[0]["lines"])
    check("the harvest's span runs Wednesday to Wednesday", harvest_span("2026-W46"), "11/4–11/11")
    check("a long harvest line is cut at a space", cut("word " * 30, 40), "word word word word word word word…")
    check("a short one is left alone, and a line with no space is cut where it must be", (cut("三篇文章上線"), cut("字" * 90, 10)),
          ("三篇文章上線", "字" * 9 + "…"))
    pulse_text = ("Thread ID: t1\nSubject: Zynkr Sales Pulse - week of Oct 12 to Oct 18\nMessages: 2\n\n"
                  "=== Message 1 ===\nFrom: Owner <owner@example.com>\n\n3 of 7 KPIs met\nNext step this week\n"
                  "Ann - 2 of 5 cooking: follow up the Acme quote; drop the Beta deal; a third\n"
                  "- Zed Q - 0 of 5 cooking: claim 5 leads\n\n=== Message 2 ===\nFrom: y\n\n"
                  "> Ann - 9 of 5 cooking: quoted, not read\n")
    check("the Pulse: first message only, two steps at most", parse_pulse(pulse_text, "owner@example.com"),
          {"Ann": (2, 5, ["follow up the Acme quote", "drop the Beta deal"]), "Zed Q": (0, 5, ["claim 5 leads"])})
    check("a thread that is not the Pulse is not read",
          parse_pulse(pulse_text.replace("Zynkr Sales Pulse", "Re: Pulse"), "owner@example.com"), None)
    check("the Pulse is looked for from the owner's own domain, in all mail, not only Sent",
          pulse_query("Owner@Example.com"), 'from:example.com subject:"Zynkr Sales Pulse - week of" newer_than:1d')
    check("the CRM's own sender on the owner's domain is read",
          parse_pulse(pulse_text.replace("Owner <owner@example.com>", "Zynkr CRM <support@example.com>"),
                      "owner@example.com"),
          {"Ann": (2, 5, ["follow up the Acme quote", "drop the Beta deal"]), "Zed Q": (0, 5, ["claim 5 leads"])})
    for spoof in ('"owner@example.com" <eve@example.net>', "owner@example.com.evil.net",
                  "crm@mail.example.com", "eve@example.net@example.com"):
        check("a sender that only contains the domain is not on it (%s)" % spoof,
              parse_pulse(pulse_text.replace("Owner <owner@example.com>", spoof), "owner@example.com"), None)
    check("a look-alike Pulse from anyone else is not read",
          parse_pulse(pulse_text.replace("Owner <owner@example.com>", "Eve <eve@example.net>"), "owner@example.com"), None)
    check("no account, no Pulse", parse_pulse(pulse_text, ""), None)
    check("the CRM's 'no step this week' is not a step",
          parse_pulse(pulse_text.replace("- Zed Q - 0 of 5 cooking: claim 5 leads", "Zed Q - 5 of 5 cooking: no step this week"),
                      "owner@example.com")["Zed Q"], (5, 5, []))
    kept, dropped = gate_tldr(["#1.03 SEO 改雙週一篇", "大家辛苦了", "1.99 不存在", "4.10 延期", "第四行"],
                              {"1.03": "SEO", "4.10": "x"})
    check("tldr keeps cited lines", kept, ["#1.03 SEO 改雙週一篇"])
    check("tldr drops uncited and unknown", dropped, ["大家辛苦了", "1.99 不存在", "4.10 延期", "第四行"])

    tmp = tempfile.mkdtemp(prefix="recap-selftest-")
    saved_state = os.environ.get("ZYNKR_OPS_WEEKLY_STATE")
    os.environ["ZYNKR_OPS_WEEKLY_STATE"] = os.path.join(tmp, "state")      # never the real loop's state
    os.makedirs(os.environ["ZYNKR_OPS_WEEKLY_STATE"])
    try:
        rules = os.path.join(tmp, "derive_state.py")
        # a stand-in for zynkr-gm's script: flags every 進行中 row whose 結束 is before --today
        open(rules, "w").write(
            "import json,sys\n"
            "rows=json.load(open(sys.argv[1]));today=sys.argv[sys.argv.index('--today')+1]\n"
            "out=[]\n"
            "for r in rows:\n"
            "  st=['OVERDUE'] if r['狀態']=='進行中' and r['結束']<today and r['結束'][:1]=='2' else []\n"
            "  d=lambda v: v if v[:1]=='2' else None\n"
            "  out.append({'id':r['#'],'item':r['項目（正規化）'],'priority':r['Priority'],'owner':r['負責人'],'states':st,'evidence':['end '+r['結束']+' overdue'] if st else [],'start':d(r['開始']),'end':d(r['結束']),'status':r['狀態'],'note':r['備註']})\n"
            "print(json.dumps({'rows':out,'summary':{},'today':today}))\n")
        cfgp = os.path.join(tmp, "cfg.json")
        json.dump({"google_account": "owner@example.com", "reporters": ["a@example.com", "b@example.com"],
                   "chat_ids": {"Ann": "a@example.com", "users/1": "b@example.com"},
                   "doc": {"id": "DOC"},
                   "sources": {"main_tracker": {"id": "TRK", "tab": "T", "cycle": "2026H2"},
                               "ledger": {"id": "LED", "epoch_week": "2026-W40"},
                               "state_rules": {"path": rules}},
                   "routine": {"recap_audience": "team"}}, open(cfgp, "w"), ensure_ascii=False)

        def item(num, status, end):
            return [num, "1.0 M", "1.1 S", "item " + num, "", "", "P1", "Ann", "", "YYYY-MM-DD", end, status, ""]

        def block(week, at, items):
            return [[week, at, "2026H2"] + i for i in items]

        w40 = block("2026-W40", "2026-10-02T18:07:00+08:00",
                    [item("1.01", "未開始", "YYYY-MM-DD"), item("1.02", "進行中", "2026-10-30"), item("1.10", "進行中", "2026-09-30")])
        w41 = block("2026-W41", "2026-10-09T18:06:00+08:00",
                    [item("1.01", "進行中", "YYYY-MM-DD"), item("1.02", "進行中", "2026-10-30"), item("1.10", "進行中", "2026-09-30")])

        def wrow(week, rows, reports="", decisions=""):
            items = [r[3:] for r in rows]
            k = ledger.week_index(week, "2026-W40")
            first = 2 + 100 * k
            return [week, "ok", rows[0][1], "2026H2", "TRK", str(len(rows)), str(first), str(first + len(rows) - 1),
                    ledger.digest(items), ledger.LAYOUT, reports, "", decisions, ""]

        def fmt(rng, rows):
            if not rows:
                return "No data found in range '%s' for x@example.com." % rng
            width = len(rows[0])
            return "\n".join(["Successfully read %d rows from range '%s' in spreadsheet LED for x@example.com:" % (len(rows), rng)]
                             + ["Row %2d: %s" % (i, list(r) + [""] * max(0, width - len(r))) for i, r in enumerate(rows, 1)])

        def serve(calls, sheet, pulse=None):
            # pulse: one thread's text, or a list of them, newest first, as threads 1a2b, 1a2c, ...
            pulses = pulse if isinstance(pulse, list) else [pulse] if pulse else []
            for c in calls:
                if c["tool"].endswith("search_gmail_messages"):
                    q = c["args"]["query"]
                    open(c["save"], "w", encoding="utf-8").write(
                        "Found %d messages matching '%s':\n\n" % (len(pulses), q)
                        + "".join("  %d. Message ID: m%d\n     Thread ID: %x\n" % (i + 1, i + 1, 0x1a2b + i)
                                  for i in range(len(pulses))) if pulses
                        else "No messages found for query: '%s'" % q)
                    continue
                if c["tool"].endswith("get_gmail_thread_content"):
                    one = pulses[int(c["args"]["thread_id"], 16) - 0x1a2b]
                    # SKB-185: a thread may answer the text and the html fetch differently
                    one = one.get(c["args"].get("body_format"), "") if isinstance(one, dict) else one
                    open(c["save"], "w", encoding="utf-8").write(one)
                    continue
                rng = c["args"]["range_name"]
                tab, c0, r0, r1 = re.match(r"^(\w+)!([A-Z])(\d+):[A-Z](\d+)$", rng).groups()
                g, off = sheet[tab], ord(c0) - ord("A")
                got = [(g[i - 1] if i - 1 < len(g) else [])[off:] for i in range(int(r0), int(r1) + 1)]
                while got and not any(x.strip() for x in got[-1]):
                    got.pop()
                open(c["save"], "w", encoding="utf-8").write(fmt(rng, got))

        def ledger_sheet(weeks_rows, w40rows, w41rows, rep=None, dec=None, props=None, header=None):
            snap = [ledger.SNAPSHOT_HEADER] + [[""] * 16] * 200
            for i, r in enumerate(w40rows):
                snap[1 + i] = r
            for i, r in enumerate(w41rows):
                snap[101 + i] = r
            reports = [ledger.REPORTS_HEADER] + [[""] * 9] * 40
            for i, r in enumerate(rep or []):
                reports[21 + i] = r
            decisions = [ledger.DECISIONS_HEADER] + [[""] * 9] * 90
            for i, r in enumerate(dec or []):
                decisions[ledger.block_slot("Decisions", 1)[0] - 1 + i] = r
            proposals = [ledger.PROPOSALS_HEADER] + [[""] * 15] * 90
            for i, r in enumerate(props or []):
                proposals[41 + i] = r
            return {"Weeks": [header or (ledger.WEEKS_HEADER + ledger.WEEKS_BEAT_HEADER)] + weeks_rows,
                    "Snapshot": snap, "Reports": reports, "Decisions": decisions, "Proposals": proposals}

        rep = [["2026-W41", "2026-10-05T01:00:00Z", "a@example.com", "#Sales", "做完 A", "做 B", "", "等報價", "tagged"]]
        dec = [["2026-W41", "2026-10-08", "決議", "1.02 改月底交", "Ann", "2026-10-30", "1.02", "x"],
               ["2026-W41", "2026-10-08", "待決", "要不要外包", "", "", "", "x"],
               ["2026-W41", "2026-10-08", "行動", "跟客戶確認", "Ann", "2026-10-20", "1.02", "x", "已排定"],
               ["2026-W41", "2026-10-08", "放棄", "1.01 舊版不做了", "", "", "1.01", "x", ""],
               ["2026-W41", "2026-10-08", "卡關", "等報價", "Ann", "", "", "x", ""],
               ["2026-W41", "2026-10-08", "進度", "1.10 做一半", "Ann", "", "1.10", "x", "進行中"]]
        sheet = ledger_sheet([wrow("2026-W40", w40), wrow("2026-W41", w41, "ok", "ok")], w40, w41, rep, dec)
        st = r_start("2026-W42", cfgp, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        check("recap targets the previous week", st["week"], "2026-W41")
        serve(st["calls"], sheet)
        bl = r_blocks(st["dir"])
        check("recap not a notice", bl["notice"], False)
        serve(bl["calls"], sheet)
        check("no Pulse yet: nothing to fetch", r_pulse(st["dir"])["pulse"], False)
        built = r_build(st["dir"], "2026-10-12")
        check("recap changes", built["changes"], 1)
        check("recap overdue from the state rules", built["overdue"], ["1.10"])
        check("recap decisions: 決議 and 放棄 settle, 待決 and 卡關 stay open, 行動 and 進度 are neither",
              (built["decided"], built["open_decisions"]), (2, 2))
        check("recap plan: the action, then the overdue item", (built["plan"], built["pulse"]), ({"Ann": 2}, "missing"))
        check("recap blockers", built["blockers"], 1)
        tl = os.path.join(tmp, "tldr.json")
        json.dump(["#1.01 開始進行", "沒有編號的一句"], open(tl, "w"), ensure_ascii=False)
        out = r_render(st["dir"], tl)
        check("recap subject", out["subject"], "【週報】WB 10/5 那週 — 變更 1 件 · 決議 2 件 · 逾期 1 件")
        check("recap recipients", out["to"], "a@example.com,b@example.com")
        check("the sent check: to the first address, 25 a page, the subject without its counts", out["sent_check"],
              {"query": "in:sent newer_than:3d to:a@example.com", "page_size": 25, "prefix": "【週報】WB 10/5 那週 —"})
        check("the prefix holds whatever the counts", out["subject"].startswith(out["sent_check"]["prefix"]), True)
        check("a v3 week's 卡關 still come from Reports", (built["blockers"], "harvest" in open(out["body_path"], encoding="utf-8").read()), (1, False))
        check("recap drops an uncited line", out["tldr_dropped"], ["沒有編號的一句"])
        body = open(out["body_path"], encoding="utf-8").read()
        check("recap shows the change", "#1.01 item 1.01 — 狀態：未開始 → 進行中" in body, True)
        check("recap names the blocker by display name", "Ann：等報價" in body, True)
        check("recap lists who did not post", "上週沒交週報：b" in body, True)
        check("recap escapes html", "<script>" not in body, True)
        check("recap plan in the mail", "<b>Ann</b></p><ul><li>#1.02 跟客戶確認（10/20 前）</li>" in body, True)
        check("recap says the Pulse was missing", "業務的下一步沒有列：這封信寄出前沒有收到 Sales Pulse" in body, True)
        check("recap shows a drop as one", "放棄：1.01 舊版不做了</li>" in body, True)

        # the Pulse found: its steps join the plan under the roster name
        stp = r_start("2026-W42", cfgp, "2026-10-12T10:05:00+08:00", base=os.path.join(tmp, "runs"))
        pulse_ann = ("Thread ID: 1a2b\nSubject: Zynkr Sales Pulse - week of Oct 12 to Oct 18\nMessages: 1\n\n"
                     "=== Message 1 ===\nFrom: owner@example.com\n\nAnn - 1 of 5 cooking: call Acme back\n")
        serve(stp["calls"], sheet)
        serve(r_blocks(stp["dir"])["calls"], sheet, pulse_ann)
        serve(r_pulse(stp["dir"])["calls"], sheet, pulse_ann)
        bp = r_build(stp["dir"], "2026-10-12")
        check("recap with the Pulse", (bp["plan"], bp["pulse"]), ({"Ann": 3}, "found"))
        bodyp = open(r_render(stp["dir"], None)["body_path"], encoding="utf-8").read()
        check("the Pulse step in the mail, and no missing-Pulse line", ("業務：call Acme back" in bodyp, "沒有列" in bodyp),
              (True, False))
        # SKB-166: the Pulse's English step is listed for wording, and the run's zh-TW line replaces it
        factsp = json.load(open(bp["facts"], encoding="utf-8"))
        wp = [w for w in factsp["wording"] if w["kind"] == "業務"]
        check("the Pulse step is listed for wording, whole", [(w["who"], w["src"]) for w in wp], [("Ann", "call Acme back")])
        check("build says how many lines to word", bp["wording"].startswith("word 1 English lines"), True)
        wjson = os.path.join(stp["dir"], "wording.json")
        json.dump({wp[0]["id"]: "業務：回電給客戶"}, open(wjson, "w", encoding="utf-8"), ensure_ascii=False)
        outw = r_render(stp["dir"], None, wjson)
        bodyw = open(outw["body_path"], encoding="utf-8").read()
        check("the zh-TW step replaces the English one, prefixed once",
              ("<li>業務：回電給客戶</li>" in bodyw, "call Acme back" in bodyw, outw["wording_kept"], outw["wording_left"]),
              (True, False, 1, 0))
        json.dump({wp[0]["id"]: "call Acme back soon"}, open(wjson, "w", encoding="utf-8"), ensure_ascii=False)
        outw = r_render(stp["dir"], None, wjson)
        check("an English 'wording' is dropped and the source stays",
              ("業務：call Acme back" in open(outw["body_path"], encoding="utf-8").read(), outw["wording_dropped"]),
              (True, ["%s: no zh-TW in it" % wp[0]["id"]]))
        open(wjson, "w").write("{not json")
        try:
            r_render(stp["dir"], None, wjson)
            check("an unreadable wording.json stops render", "rendered", "refused")
        except Refuse as e:
            check("an unreadable wording.json stops render", e.code, 3)
        check("each Pulse thread is fetched as text and as HTML (SKB-185)",
              sorted(c["args"].get("body_format") for c in r_pulse(stp["dir"])["calls"]), ["html", "text"])
        # the 26 Oct Pulse as the html fetch returns it: one person per list item
        pulse_html = ("Thread ID: 1a2b\nSubject: Zynkr Sales Pulse - week of Oct 19 to Oct 25\nMessages: 1\n\n"
                      "=== Message 1 ===\nFrom: Zynkr CRM <pulse@example.com>\n\n"
                      "<p><b>By member</b></p>\r\n<ul>\r\n<li>Ann - 26 / 18 / 3 / 9 open</li>\r\n</ul>\r\n"
                      "<p><b>Next step this week</b></p>\r\n<ul>\r\n"
                      "<li>Mia Lin - 0 of 5 cooking: drop Ben Q in /sales-manager REVIEW; claim 5 leads</li>\r\n"
                      "<li>kaywu - 1 of 5 cooking: task 「追王小明」 is 7 days overdue, do it</li>\r\n"
                      "<li><b>Ann</b> - 5 of 5 cooking: follow up the client&#39;s offer</li>\r\n</ul>\r\n")
        check("an HTML Pulse: one person per list item, entities read",
              parse_pulse(pulse_html, "owner@example.com"),
              {"Mia Lin": (0, 5, ["drop Ben Q in /sales-manager REVIEW", "claim 5 leads"]),
               "kaywu": (1, 5, ["task 「追王小明」 is 7 days overdue, do it"]),
               "Ann": (5, 5, ["follow up the client's offer"])})

        # SKB-110: the 技能更新 block, from last week's Skills block against the week before's
        check("the 技能更新 block is off by default", "技能更新" in body, False)
        cfgs = os.path.join(tmp, "cfg-skills.json")
        cs = json.load(open(cfgp, encoding="utf-8"))
        cs["routine"]["skills_block"] = True
        json.dump(cs, open(cfgs, "w"), ensure_ascii=False)
        c1, c2, c3 = "1" * 40, "2" * 40, "3" * 40

        def srow(week, slug, version, commit):
            return [week, "t", slug, version, commit, "skills/6-engineer/" + slug, "owner/workbench"]

        def skills_sheet(w40_ok, w41_ok, header=ledger.WEEKS_FULL):
            stamp = ["", "", "", "", "", "", "ok", "2026-10-08T09:05:00+08:00"]
            r40 = wrow("2026-W40", w40) + (stamp if w40_ok else [""] * 8)
            r41 = wrow("2026-W41", w41, "", "ok") + (stamp if w41_ok else [""] * 8)
            sh = ledger_sheet([r40, r41], w40, w41, None, dec, None, header)
            sh["Skills"] = [ledger.SKILLS_HEADER] + [[""] * 7] * 400
            for i, r in enumerate([srow("2026-W40", "alpha", "1.0.0", c1), srow("2026-W40", "beta", "1.0.0", c1),
                                   srow("2026-W40", "old-one", "2.0.0", c1)]):
                sh["Skills"][1 + i] = r
            w41s = [srow("2026-W41", "alpha", "1.1.0", c2), srow("2026-W41", "beta", "1.0.0", c1)]
            w41s += [srow("2026-W41", "new-%02d" % i, "1.0.0", c3) for i in range(14)]
            for i, r in enumerate(w41s):
                sh["Skills"][201 + i] = r
            return sh

        check("the block off: Weeks is read A–T, as before SKB-110", [c["args"]["range_name"] for c in st["calls"]],
              ["Weeks!A1:T1", "Weeks!A2:T3"])
        sk_sheet = skills_sheet(True, True)
        sts = r_start("2026-W42", cfgs, "2026-10-12T10:20:00+08:00", base=os.path.join(tmp, "runs"))
        check("the block on: A–T as before, and U–V in reads of their own", [c["args"]["range_name"] for c in sts["calls"]],
              ["Weeks!A1:T1", "Weeks!A2:T3", "Weeks!U1:V1", "Weeks!U2:V3"])
        serve(sts["calls"], sk_sheet)
        bs = r_blocks(sts["dir"])
        check("skills: both weeks' blocks are read, in pages of 50", (bs["skills"],
              [c["args"]["range_name"] for c in bs["calls"] if c["args"].get("range_name", "").startswith("Skills!")][:5]),
              ("read", ["Skills!A202:G251", "Skills!A252:G301", "Skills!A302:G351", "Skills!A352:G401", "Skills!A2:G51"]))
        serve(bs["calls"], sk_sheet)
        r_pulse(sts["dir"])
        os.rename(os.path.join(sts["dir"], "sk2.txt"), os.path.join(sts["dir"], "sk2.held"))
        check("skills: a read not saved yet is named, and nothing changes", r_skills(sts["dir"]).get("missing"), ["sk2.txt"])
        os.rename(os.path.join(sts["dir"], "sk2.held"), os.path.join(sts["dir"], "sk2.txt"))
        sk = r_skills(sts["dir"])
        check("skills: then saved, it goes on: moved, new, gone", (sk["since"], sk["moved"], sk["new"], sk["gone"]),
              ("2026-W40", 1, 14, 1))
        check("skills: run again, the same lookups", r_skills(sts["dir"])["calls"], sk["calls"])
        check("skills: one gh call per commit", [c["save"].rsplit("/", 1)[1] for c in sk["calls"]],
              ["pr-%s.txt" % c2[:12], "pr-%s.txt" % c3[:12]])
        open(sk["calls"][0]["save"], "w").write(json.dumps(
            [{"number": 111, "title": "feat: <b>narrow</b> the merge rule", "html_url": "https://github.com/owner/workbench/pull/111"}]))
        open(sk["calls"][1]["save"], "w").write("[]")
        bsk = r_build(sts["dir"], "2026-10-12")
        check("skills: build counts the lines", (bsk["skills"], bsk["skill_lines"]), ("diffed", 16))
        bodys = open(r_render(sts["dir"], None)["body_path"], encoding="utf-8").read()
        check("skills: the heading and the moved line, linked and escaped",
              ("<h3>技能更新</h3>" in bodys,
               'alpha 1.0.0 → 1.1.0 · feat: &lt;b&gt;narrow&lt;/b&gt; the merge rule (<a href="https://github.com/owner/workbench/pull/111">#111</a>)' in bodys),
              (True, True))
        check("skills: twelve lines, then the rest counted", (bodys.count("（新技能）"), "還有 4 個" in bodys, "old-one" in bodys),
              (11, True, False))
        check("skills: the /skill-sync line", "在 Claude Code 打 /skill-sync" in bodys, True)
        check("skills: an unchanged skill is not listed", "beta" in bodys, False)
        for name, sheet_s, want in (("only this week recorded → first, no heading", skills_sheet(False, True), "first"),
                                    ("this week not recorded → no heading", skills_sheet(True, False), "not-recorded"),
                                    ("an A–T Weeks header → no heading", skills_sheet(True, True, ledger.WEEKS_FULL[:20]), "no-columns")):
            stx = r_start("2026-W42", cfgs, "2026-10-12T10:25:00+08:00", base=os.path.join(tmp, "runs"))
            serve(stx["calls"], sheet_s)
            bx = r_blocks(stx["dir"])
            serve(bx["calls"], sheet_s)
            r_pulse(stx["dir"])
            check(name + " (skills step)", r_skills(stx["dir"])["skills"], False)
            bb = r_build(stx["dir"], "2026-10-12")
            bodyx = open(r_render(stx["dir"], None)["body_path"], encoding="utf-8").read()
            check(name, (bb["skills"], "技能更新" in bodyx), (want, False))

        # a week without a Skills block: W42 compares with W40, and the mail says since when
        gsh = skills_sheet(True, True)
        gsh["Weeks"][2] = gsh["Weeks"][2][:20] + [""] * 8
        w42 = [["2026-W42", "2026-10-16T18:06:00+08:00"] + r[2:] for r in w41]
        gsh["Weeks"].append(wrow("2026-W42", w42, "", "ok") + ["", "", "", "", "", "", "ok", "2026-10-15T09:05:00+08:00"])
        gsh["Snapshot"] += [[""] * 16] * 100
        for i, r in enumerate(w42):
            gsh["Snapshot"][201 + i] = r
        gsh["Skills"] += [[""] * 7] * 200
        for i, r in enumerate(gsh["Skills"][201:217]):
            gsh["Skills"][401 + i] = ["2026-W42"] + r[1:]
        stg = r_start("2026-W43", cfgs, "2026-10-19T10:20:00+08:00", base=os.path.join(tmp, "runs"))
        check("gap: the window reaches back over both earlier weeks", stg["calls"][3]["args"]["range_name"], "Weeks!U2:V4")
        serve(stg["calls"], gsh)
        bg = r_blocks(stg["dir"])
        check("gap: the latest recorded week is W40", [c["args"]["range_name"] for c in bg["calls"]
                                                       if c["args"].get("range_name", "").startswith("Skills!")][4], "Skills!A2:G51")
        serve(bg["calls"], gsh)
        r_pulse(stg["dir"])
        sg = r_skills(stg["dir"])
        check("gap: moved, new, gone since W40", (sg["since"], sg["moved"], sg["new"], sg["gone"]), ("2026-W40", 1, 14, 1))
        for c in sg["calls"]:
            open(c["save"], "w").write("[]")
        r_build(stg["dir"], "2026-10-19")
        bodyg = open(r_render(stg["dir"], None)["body_path"], encoding="utf-8").read()
        check("gap: the mail names the week it compares with", "上一份技能紀錄是 WB 9/28 那週" in bodyg, True)
        check("no gap: no such line", "上一份技能紀錄" in bodys, False)

        # a Weeks grid narrower than V: its U–V reads fail; only the block is left out
        stn = r_start("2026-W42", cfgs, "2026-10-12T10:30:00+08:00", base=os.path.join(tmp, "runs"))
        serve(stn["calls"], sk_sheet)
        for f in ("wsh.txt", "wsw.txt"):
            open(os.path.join(stn["dir"], f), "w").write("Error: Range ('Weeks'!U1:V1) exceeds grid limits. Max rows: 1000, max columns: 20")
        bn = r_blocks(stn["dir"])
        check("narrow grid: no Skills reads, no failure", (bn["notice"], bn["skills"]), (False, "no-columns"))
        serve(bn["calls"], sk_sheet)
        r_pulse(stn["dir"])
        bbn = r_build(stn["dir"], "2026-10-12")
        bodyn = open(r_render(stn["dir"], None)["body_path"], encoding="utf-8").read()
        check("narrow grid: no heading, the recap still built", (bbn["skills"], "技能更新" in bodyn), ("no-columns", False))

        # a page that does not parse: no heading, and the recap still builds
        stu = r_start("2026-W42", cfgs, "2026-10-12T10:35:00+08:00", base=os.path.join(tmp, "runs"))
        serve(stu["calls"], sk_sheet)
        bu = r_blocks(stu["dir"])
        serve(bu["calls"], sk_sheet)
        open(os.path.join(stu["dir"], "sk1.txt"), "w").write("Error: the sheet could not be read")
        r_pulse(stu["dir"])
        check("unreadable: the skills step degrades", r_skills(stu["dir"])["why"], "unreadable")
        bbu = r_build(stu["dir"], "2026-10-12")
        bodyu = open(r_render(stu["dir"], None)["body_path"], encoding="utf-8").read()
        check("unreadable: no heading, the recap still built", (bbu["skills"], "技能更新" in bodyu), ("unreadable", False))

        # the earlier week recorded with no rows: every skill this week is new, not hidden
        esh = skills_sheet(True, True)
        for i in range(1, 4):
            esh["Skills"][i] = [""] * 7
        ste = r_start("2026-W42", cfgs, "2026-10-12T10:40:00+08:00", base=os.path.join(tmp, "runs"))
        serve(ste["calls"], esh)
        be = r_blocks(ste["dir"])
        serve(be["calls"], esh)
        r_pulse(ste["dir"])
        se = r_skills(ste["dir"])
        check("an empty earlier block: all new", (se["moved"], se["new"], se["gone"]), (0, 16, 0))

        # from 2026-W45 the 卡關 come from the Harvest's waiting lines; a quiet row names who had none
        global HARVEST_FROM
        saved_from, HARVEST_FROM = HARVEST_FROM, "2026-W41"
        try:
            # a totals row (SKB-128) is neither a blocker nor a quiet week. It says Ann's harvest held three
            # waiting lines where the block lists one, so the mail names the rest. A waiting row with no text
            # is no line. Ann Chen is not the roster's Ann: `collect` kept her name, and so does the mail
            long_line = "drafting the FAQ page for the long-tail keywords, with the pricing table and the three customer quotes"
            hv = [["2026-W41", "t", "ann", "Ann", "", "totals", "shipped 1 · moving 3 · waiting 3", "harvest-ann.md"],
                  ["2026-W41", "t", "ann", "Ann", "SEO", "moving", long_line, "harvest-ann.md", "1.01"],
                  ["2026-W41", "t", "ann", "Ann", "SEO", "waiting", "needs the keyword list", "harvest-ann.md"],
                  ["2026-W41", "t", "ann", "Ann", "SEO", "waiting", "  ", "harvest-ann.md"],
                  ["2026-W41", "t", "annc", "Ann Chen", "", "totals", "shipped 0 · moving 0 · waiting 1", "harvest-annc.md"],
                  ["2026-W41", "t", "annc", "Ann Chen", "Ops", "waiting", "on Chen's desk", "harvest-annc.md"],
                  ["2026-W41", "t", "ann", "Ann", "SEO", "shipped", "three articles", "harvest-ann.md"],
                  ["2026-W41", "t", "b", "b", "", "quiet", "本週無資料", "harvest-b.md"]]
            w41h = wrow("2026-W41", w41, "", "ok") + ["", "", "", "", "ok", "2026-10-08T09:05:00+08:00"]
            sheet8 = ledger_sheet([wrow("2026-W40", w40), w41h], w40, w41, None, dec, None, ledger.WEEKS_FULL)
            sheet8["Harvest"] = [ledger.HARVEST_HEADER] + [[""] * 9] * 170
            for i, r in enumerate(hv):
                sheet8["Harvest"][ledger.block_slot("Harvest", 1)[0] - 1 + i] = r
            sheet8["Harvest"][140] = ["2026-W41", "t", "cat", "Cat", "", "waiting", "on the second page", "harvest-cat.md"]
            st8 = r_start("2026-W42", cfgp, "2026-10-12T10:15:00+08:00", base=os.path.join(tmp, "runs"))
            serve(st8["calls"], sheet8)
            b8 = r_blocks(st8["dir"])
            check("v4: the Harvest block in two pages",
                  [c["args"]["range_name"] for c in b8["calls"] if c["args"].get("range_name", "").startswith("Harvest!")],
                  ["Harvest!A82:I131", "Harvest!A132:I161"])
            serve(b8["calls"], sheet8)
            r_pulse(st8["dir"])
            built8 = r_build(st8["dir"], "2026-10-12")
            body8 = open(r_render(st8["dir"], None)["body_path"], encoding="utf-8").read()
            check("v4: 卡關 are the harvest's waiting lines, from both pages",
                  (built8["blockers"], "Ann：needs the keyword list" in body8, "Cat：on the second page" in body8), (3, True, True))
            # SKB-166: each English waiting line is listed for wording, and a kept zh-TW line replaces it under 卡關
            w8 = {w["src"]: w for w in json.load(open(built8["facts"], encoding="utf-8"))["wording"] if w["kind"] == "卡關"}
            check("v4: the English 卡關 lines are listed for wording", "needs the keyword list" in w8, True)
            wj8 = os.path.join(st8["dir"], "wording.json")
            json.dump({w8["needs the keyword list"]["id"]: "還在等關鍵字清單"}, open(wj8, "w", encoding="utf-8"), ensure_ascii=False)
            body8w = open(r_render(st8["dir"], None, wj8)["body_path"], encoding="utf-8").read()
            check("v4: a zh-TW 卡關 line replaces its English one in 卡關 and in the plan's 在等你, the others stay",
                  ("Ann：還在等關鍵字清單" in body8w, "在等你：還在等關鍵字清單" in body8w, "needs the keyword list" in body8w,
                   "Cat：on the second page" in body8w), (True, True, False, True))
            # SKB-206: end to end, with Ann as the owner: her line is looked up, and leaves the mail only with --sent
            f8 = json.load(open(built8["facts"], encoding="utf-8"))
            check("v4: with an owner the config does not name, no line is looked up", (built8["sent"], f8["sent"]), ("none", []))
            for x in f8["harvest"]["blockers"]:
                x["s"] = "s1" if x["who"] == "Ann" else None
            f8["sent"] = [{"id": "s1", "src": "needs the keyword list"}]
            kept8 = open(built8["facts"], encoding="utf-8").read()
            json.dump(f8, open(built8["facts"], "w", encoding="utf-8"), ensure_ascii=False)
            open(os.path.join(st8["dir"], "sent-s1-search.txt"), "w").write("Found 1 messages matching 'in:sent keyword':\n\nMessage ID: 1a2b\n")
            open(os.path.join(st8["dir"], "sent-s1.txt"), "w").write(
                "Subject: the keyword list\nFrom: owner@example.com\nDate: Fri, 9 Oct 2026 08:00:00 +0000\n\n--- BODY ---\nx")
            sj8 = os.path.join(st8["dir"], "sent.json")
            json.dump({"s1": {"message_id": "1a2b", "rest": ""}}, open(sj8, "w"))
            out8s = r_render(st8["dir"], None, None, sj8)
            body8s = open(out8s["body_path"], encoding="utf-8").read()
            check("v4: a line a sent mail settles is out of 卡關, the others stay",
                  (out8s["sent_settled"], out8s["sent_dropped"], "Ann：needs the keyword list" in body8s, "Cat：on the second page" in body8s),
                  (["s1"], [], False, True))
            check("v4: without --sent the mail is as it was", open(r_render(st8["dir"], None)["body_path"], encoding="utf-8").read(), body8)
            open(sj8, "w").write("{broken")
            try:
                r_render(st8["dir"], None, None, sj8)
                check("an unreadable sent.json stops render", "rendered", "refused")
            except Refuse as e:
                check("an unreadable sent.json stops render", e.code, 3)
            open(built8["facts"], "w", encoding="utf-8").write(kept8)
            check("v4: a name `collect` kept apart is not read as the roster's again, and a row with no text is no line",
                  ("Ann Chen：on Chen&#x27;s desk" in body8 or "Ann Chen：on Chen's desk" in body8, "Ann：</li>" in body8,
                   "Ann Chen " in body8.split("另有沒列出的")[1].split("</p>")[0]), (True, False, False))
            check("v4: the waiting lines a harvest held beyond the ones listed are counted, per person",
                  ("另有沒列出的：Ann 2 件（見各人的收成檔）" in body8, "Cat " in body8.split("另有沒列出的")[1].split("</p>")[0]), (True, False))
            check("v4: a quiet week is named, and Reports is never asked for",
                  ("上週 harvest 沒有資料：b" in body8, "週報沒有記到" in body8, "上週沒交週報" in body8), (True, False, False))
            # SKB-128 AC-22: 上週進度, before the plan. No block's lines were kept for this week, so each
            # person's lines are the harvest's own text, cut at a space; a quiet week is not listed
            check("v4: 上週進度 comes before the plan, with the harvest's span and each person's counts",
                  (0 < body8.find("<h3>上週進度</h3>") < body8.find("<h3>這週的計畫</h3>"),
                   "收成 9/30–10/7（週三 20:00 截止）" in body8, "<b>Ann</b>　完成 1 · 進行中 3 · 在等 3" in body8,
                   "<b>Ann Chen</b>　完成 0 · 進行中 0 · 在等 1" in body8),
                  (True, True, True, True))
            check("v4: with no block's lines kept, a person's lines are the harvest text, cut at a space, shipped first",
                  (body8.find("<li>完成：three articles</li>") < body8.find("<li>#1.01 進行中：drafting the FAQ page for the long-tail keywords, with the pricing table and…</li>"),
                   "<li>另有 2 件進行中沒列出，見收成檔</li>" in body8, built8["progress"]),
                  (True, True, {"Ann": "harvest", "Ann Chen": "harvest", "Cat": "harvest"}))
            check("v4: someone with only a waiting line and no count has no entry in 上週進度",
                  "<b>Cat</b>" in body8.split("<h3>這週的計畫</h3>")[0], False)
            plan8 = {x["who"]: x["lines"] for x in json.load(open(built8["facts"], encoding="utf-8"))["plan"]}
            check("v4 AC-23: the item left in motion and the waiting line join the plan; Chen and Cat get theirs",
                  ([x for x in plan8["Ann"] if "上週還在進行" in x or x.startswith("在等你")], plan8["Ann Chen"], plan8["Cat"]),
                  (["#1.01 item 1.01 — 上週還在進行", "在等你：needs the keyword list"], ["在等你：on Chen's desk"],
                   ["在等你：on the second page"]))
            # the lines Thursday's block wrote, as `sections` keeps them: used for the people it has
            json.dump({"week": "2026-W41", "label": "WB 10/5", "span": "9/30–10/7", "by_item": True,
                       "people": {"Ann": {"totals": {"shipped": 1, "moving": 3, "waiting": 3},
                                          "lines": ["#1.02 item 1.02｜完成 1、進行中 1：三篇文章上線，FAQ 頁草稿中"],
                                          "waiting": ["#1.02 等關鍵字清單"], "left": {"shipped": 0, "moving": 2, "waiting": 2},
                                          "moving": ["1.01", "1.10", "9.99"]},
                                  "Zed": {"lines": "not a list"}}},
                      open(progress_path("2026-W41"), "w", encoding="utf-8"), ensure_ascii=False)
            built8b = r_build(st8["dir"], "2026-10-12")
            body8b = open(r_render(st8["dir"], None)["body_path"], encoding="utf-8").read()
            check("v4: the lines Thursday's block wrote are the ones the mail repeats, by item, with what they leave out",
                  ("<li>#1.02 item 1.02｜完成 1、進行中 1：三篇文章上線，FAQ 頁草稿中</li>" in body8b,
                   "<li>另有 2 件進行中沒列出，見收成檔</li>" in body8b, "完成：three articles" in body8b, built8b["progress"]),
                  (True, True, False, {"Ann": "doc", "Ann Chen": "harvest", "Cat": "harvest"}))
            plan8b = {x["who"]: x["lines"] for x in json.load(open(built8b["facts"], encoding="utf-8"))["plan"]}
            mine8 = plan8b["Ann"]
            check("v4 AC-23: from the block's own record: the item in motion, then the waiting line as the block said it; "
                  "an overdue item keeps its due line and an unknown number is dropped",
                  ([x for x in mine8 if "上週還在進行" in x or x.startswith("在等你")],
                   [x[:5] for x in mine8 if x.startswith("#1.10")], any("9.99" in x for x in mine8)),
                  (["#1.01 item 1.01 — 上週還在進行", "在等你：#1.02 等關鍵字清單"], ["#1.10"], False))
            shutil.copy(progress_path("2026-W41"), progress_path("2026-W40"))     # W41's record under W40's name
            for odd in ([1], {"shipped": "2"}, {"shipped": True}, "many"):
                json.dump({"week": "2026-W37", "people": {"Ann": {"lines": ["x"], "left": odd}}}, open(progress_path("2026-W37"), "w"))
                check("a record whose count of what is left out is not a count (%r) is not used" % (odd,), load_progress("2026-W37"), {})
            json.dump({"week": "2026-W37", "people": {"Ann": {"lines": ["x"], "left": {"shipped": 2, "moving": 0}}}},
                      open(progress_path("2026-W37"), "w"))
            check("…and one whose counts are counts is", (list(load_progress("2026-W37")), left_out({"shipped": 2, "moving": 0})),
                  (["Ann"], "另有 2 件完成沒列出，見收成檔"))
            check("a record kept for another week, one that is not there, or a note of the wrong shape is not used",
                  (list(load_progress("2026-W41")), load_progress("2026-W40"), load_progress("2026-W39")), (["Ann"], {}, {}))
            open(progress_path("2026-W39"), "w").write("{broken")
            json.dump({"week": "2026-W38", "people": ["Ann"]}, open(progress_path("2026-W38"), "w"))
            check("…nor a file that does not parse or lists people as anything but names", (load_progress("2026-W39"), load_progress("2026-W38")),
                  ({}, {}))
            os.remove(progress_path("2026-W41"))
            sheet9 = ledger_sheet([wrow("2026-W40", w40), wrow("2026-W41", w41, "", "ok")], w40, w41, None, dec, None,
                                  ledger.WEEKS_FULL)
            st9 = r_start("2026-W42", cfgp, "2026-10-12T10:25:00+08:00", base=os.path.join(tmp, "runs"))
            serve(st9["calls"], sheet9)
            serve(r_blocks(st9["dir"])["calls"], sheet9)
            r_pulse(st9["dir"])
            r_build(st9["dir"], "2026-10-12")
            built9 = r_build(st9["dir"], "2026-10-12")
            body9 = open(r_render(st9["dir"], None)["body_path"], encoding="utf-8").read()
            check("v4: no harvest recorded says so", "上週的 harvest 沒有記到帳本" in body9, True)
            check("v4 AC-24: 上週進度 says the harvest was not recorded, and the plan gains nothing",
                  ("<h3>上週進度</h3><p>上週的收成沒有記到帳本" in body9, built9["progress"], "在等你" in body9 or "上週還在進行" in body9),
                  (True, {}, False))
        finally:
            HARVEST_FROM = saved_from

        # a newer look-alike first: fetched, refused, and the real Pulse behind it still counts (SKB-096)
        stl = r_start("2026-W42", cfgp, "2026-10-12T10:05:00+08:00", base=os.path.join(tmp, "runs-lookalike"))
        lookalike = (pulse_ann.replace("From: owner@example.com", 'From: "owner@example.com" <eve@example.com.evil.net>')
                     .replace("call Acme back", "wire the deposit to Eve"))
        serve(stl["calls"], sheet)
        serve(r_blocks(stl["dir"])["calls"], sheet, [lookalike, pulse_ann])
        pl = r_pulse(stl["dir"])
        check("every thread the search found is fetched, newest first, as text then HTML",
              [(c["args"]["thread_id"], c["args"]["body_format"]) for c in pl["calls"]],
              [("1a2b", "text"), ("1a2b", "html"), ("1a2c", "text"), ("1a2c", "html")])
        serve(pl["calls"], sheet, [lookalike, pulse_ann])
        bl2 = r_build(stl["dir"], "2026-10-12")
        check("a newer look-alike does not hide the Pulse", (bl2["plan"], bl2["pulse"]), ({"Ann": 3}, "found"))
        bodyl = open(r_render(stl["dir"], None)["body_path"], encoding="utf-8").read()
        check("the look-alike's step never reaches the mail", ("業務：call Acme back" in bodyl, "deposit" in bodyl),
              (True, False))

        # SKB-185: from Mon 2026-12-28 the Pulse is a 繁體中文 HTML mail; its plain part keeps the English lines
        # and links the weekly plan page, and its HTML part has no line to read
        plan_url = "https://claude.ai/artifact/00000000-0000-4000-8000-000000000000"
        head = ("Thread ID: 1a2b\nSubject: Zynkr Sales Pulse - week of Oct 5 to Oct 11\nMessages: 1\n\n"
                "=== Message 1 ===\nFrom: owner@example.com\n\n")
        new_pulse = {"text": head + ("1 of 7 KPIs met for 2026-10-05 to 2026-10-11 (Asia/Taipei).\n\nNext step this week\n"
                                     "Ann - 1 of 5 cooking: call Acme back\n\nWeekly plan: %s\n"
                                     "Full report: https://crm.example.com/reports?tab=pulse&week=2026-10-05\n" % plan_url),
                     "html": head + "<p>大家早，</p><table><tr><td><b>Ann</b></td><td>回電給 Acme</td></tr></table>"}
        stn = r_start("2026-W42", cfgp, "2026-10-12T10:05:00+08:00", base=os.path.join(tmp, "runs-plan"))
        serve(stn["calls"], sheet)
        serve(r_blocks(stn["dir"])["calls"], sheet, [new_pulse])
        serve(r_pulse(stn["dir"])["calls"], sheet, [new_pulse])
        bn = r_build(stn["dir"], "2026-10-12")
        check("the 繁體中文 Pulse is read from its plain part", (bn["plan"], bn["pulse"]), ({"Ann": 3}, "found"))
        bodyn = open(r_render(stn["dir"], None)["body_path"], encoding="utf-8").read()
        check("a Pulse step links to the person's tab of the weekly plan",
              '業務：call Acme back · <a href="%s#plan-ann">週計畫</a>' % plan_url in bodyn, True)
        check("only the Pulse's lines carry the plan link", bodyn.count("#plan-"), 1)
        # the Pulse until 2026-12-28 is HTML only: as text it is one long line, read from its list items instead
        old_pulse = {"text": head + ("1 of 7 KPIs met for 2026-10-05 to 2026-10-11 (Asia/Taipei). Next step this week "
                                     "Ann - 1 of 5 cooking: call Acme back Full report: "
                                     "https://crm.example.com/reports?tab=pulse&week=2026-10-05\n"),
                     "html": head + "<p><b>Next step this week</b></p><ul><li>Ann - 1 of 5 cooking: call Acme back</li></ul>"}
        sto = r_start("2026-W42", cfgp, "2026-10-12T10:05:00+08:00", base=os.path.join(tmp, "runs-oldpulse"))
        serve(sto["calls"], sheet)
        serve(r_blocks(sto["dir"])["calls"], sheet, [old_pulse])
        serve(r_pulse(sto["dir"])["calls"], sheet, [old_pulse])
        bo = r_build(sto["dir"], "2026-10-12")
        bodyo = open(r_render(sto["dir"], None)["body_path"], encoding="utf-8").read()
        check("an HTML-only Pulse is read from its HTML part, with no plan link",
              (bo["plan"], bo["pulse"], "業務：call Acme back" in bodyo, "#plan-" in bodyo), ({"Ann": 3}, "found", True, False))
        check("the plan link is read from the Pulse's own line", pulse_plan_url(new_pulse["text"], "owner@example.com"), plan_url)
        check("the plan link is a claude.ai artifact, or none",
              [pulse_plan_url(new_pulse["text"].replace(plan_url, u), "owner@example.com")
               for u in ("https://evil.example.net/artifact/abc", "http://claude.ai/artifact/abc", plan_url + "?x=1")],
              [None, None, None])
        # SKB-193: Gmail's connector stores the link inside a Google one; the address in it is what counts
        gmail = "https://www.google.com/url?q=%s&source=gmail&ust=1798099562480000&sa=E"
        check("a plan link Gmail's connector wrapped is read as the page inside it",
              [pulse_plan_url(new_pulse["text"].replace(plan_url, u), "owner@example.com")
               for u in (gmail % plan_url, (gmail % plan_url).replace("&", "&amp;"), gmail % "https://evil.example.net/artifact/abc",
                         "https://www.google.com/url?q=%s&sa=D" % plan_url)],
              [plan_url, plan_url, None, None])
        check("an address that hides a new line cannot add a plan link",
              pulse_plan_url(new_pulse["text"].replace("call Acme back", "call " + gmail % "https://x.example/%0AWeekly%20plan:%20https://claude.ai/artifact/evil"),
                             "owner@example.com"), plan_url)
        stw = r_start("2026-W42", cfgp, "2026-10-12T10:05:00+08:00", base=os.path.join(tmp, "runs-wrapped"))
        wrapped = dict(new_pulse, text=new_pulse["text"].replace(plan_url, gmail % plan_url))
        serve(stw["calls"], sheet)
        serve(r_blocks(stw["dir"])["calls"], sheet, [wrapped])
        serve(r_pulse(stw["dir"])["calls"], sheet, [wrapped])
        r_build(stw["dir"], "2026-10-12")
        check("the mail links the page itself, never the wrapper", (open(r_render(stw["dir"], None)["body_path"], encoding="utf-8").read() == bodyn, "google.com/url" in bodyn),
              (True, False))
        check("no plan link from a Pulse anyone else sent",
              pulse_plan_url(new_pulse["text"].replace("From: owner@example.com", "From: eve@example.net"), "owner@example.com"),
              None)
        check("the tab is the Pulse name's slug, as sales-pulse makes it",
              [pulse_slug(n) for n in ("Ann", "Ding Huan Wu", "kaywu", "Mia  Lin", "O'Neil", "")],
              ["ann", "ding-huan-wu", "kaywu", "mia-lin", "o-neil", "member"])
        check("recap call-out in the team's words", "#1.10 item 1.10（Ann）— 結束日 9/30 已過 12 天" in body, True)
        check("recap call-outs grouped with a count", "逾期（1 件）" in body, True)
        check("no machine evidence in the mail", "overdue" in body, False)
        check("why: both dates missing", why("UNDATED", {"start": None, "end": None}, date(2026, 10, 5)), "開始、結束都還沒排")
        check("why: end missing", why("UNDATED", {"start": "2026-09-07", "end": None}, date(2026, 10, 5)), "結束還沒排")
        check("why: ends soon", why("ENDS_SOON", {"end": "2026-10-10"}, date(2026, 10, 5)), "10/10 到期，還有 5 天")
        check("why: not started", why("OVERDUE", {"status": "未開始", "start": "2026-07-01"}, date(2026, 10, 5)), "原訂 7/1 開始，還沒開始")
        done_row = {"status": "進行中", "note": "Folder：規劃稿・簡報｜2026-10-19 同步｜drip 已上線，等驗收", "done_clause": "drip 已上線"}
        check("why: done quotes the clause that says so", why("PROPOSE_DONE", done_row, date(2026, 10, 5)),
              "備註寫「drip 已上線」，狀態還是進行中")
        done_row.pop("done_clause")
        check("why: done, from older state rules, quotes the note's start", why("PROPOSE_DONE", done_row, date(2026, 10, 5)),
              "備註寫「Folder：規劃稿・簡報｜2026-10-19 同步｜drip 已上線，等驗收」，狀態還是進行中")

        # without recap_audience = team, the recap goes to the owner alone
        cfg_owner = os.path.join(tmp, "cfg-owner.json")
        raw_cfg = json.load(open(cfgp, encoding="utf-8"))
        raw_cfg["routine"] = {}
        json.dump(raw_cfg, open(cfg_owner, "w"), ensure_ascii=False)
        st_o = r_start("2026-W42", cfg_owner, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        serve(st_o["calls"], sheet)
        serve(r_blocks(st_o["dir"])["calls"], sheet)
        r_build(st_o["dir"], "2026-10-12")
        own = r_render(st_o["dir"], None)
        check("recap defaults to the owner", own["to"], "owner@example.com")
        check("the owner alone needs no copy of their own (SKB-159)", own["bcc"], "")

        # the switch set ahead: `team` starts with the recap of the Monday recap_team_from names
        def to_with(team_from, field="to"):
            p = os.path.join(tmp, "cfg-team-from.json")
            raw_t = json.load(open(cfgp, encoding="utf-8"))
            raw_t["routine"] = {"recap_audience": "team", "recap_team_from": team_from}
            json.dump(raw_t, open(p, "w"), ensure_ascii=False)
            s = r_start("2026-W42", p, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
            serve(s["calls"], sheet)
            serve(r_blocks(s["dir"])["calls"], sheet)
            r_build(s["dir"], "2026-10-12")
            out = r_render(s["dir"], None)
            return out[field]

        check("a team of reporters copies the owner, who is not one (SKB-159)", to_with("2026-10-12", "bcc"), "owner@example.com")
        check("before the team's first Monday, the owner alone", to_with("2026-10-19"), "owner@example.com")
        check("from the team's first Monday, everyone", to_with("2026-10-12"), "a@example.com,b@example.com")
        check("a slash date is read too", to_with("2026/10/12"), "a@example.com,b@example.com")
        check("a date that cannot be read keeps the owner alone", to_with("next Monday"), "owner@example.com")

        # recap_to (SKB-091): the one team address, whatever the audience says
        def to_recap(value):
            p = os.path.join(tmp, "cfg-recap-to.json")
            raw_t = json.load(open(cfgp, encoding="utf-8"))
            raw_t["routine"] = {"recap_to": value}
            json.dump(raw_t, open(p, "w"), ensure_ascii=False)
            s = r_start("2026-W42", p, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
            serve(s["calls"], sheet)
            serve(r_blocks(s["dir"])["calls"], sheet)
            r_build(s["dir"], "2026-10-12")
            return r_render(s["dir"], None)

        check("recap_to sends to the team address alone", to_recap("all@example.com")["to"], "all@example.com")
        check("the team address copies the sending account to its own inbox (SKB-159)",
              to_recap("all@example.com")["bcc"], "owner@example.com")
        check("an account already named in to gets no second copy", self_copy('"Tu, Owner" <Owner@Example.com>, all@x.io', "owner@example.com"), "")
        check("no account, no copy", self_copy("all@example.com", ""), "")
        check("a placeholder recap_to falls back to the audience", to_recap("<team address>")["to"], "owner@example.com")

        # no Reports / Decisions recorded: says so, never "0"
        sheet2 = ledger_sheet([wrow("2026-W40", w40), wrow("2026-W41", w41)], w40, w41)
        st2 = r_start("2026-W42", cfgp, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        serve(st2["calls"], sheet2)
        serve(r_blocks(st2["dir"])["calls"], sheet2)
        r_build(st2["dir"], "2026-10-12")
        out2 = r_render(st2["dir"], None)
        check("unrecorded decisions are not zero", "決議沒記到" in out2["subject"], True)

        # first week: no earlier snapshot
        sheet3 = ledger_sheet([wrow("2026-W40", w40)], w40, [])
        st3 = r_start("2026-W41", cfgp, "2026-10-05T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        serve(st3["calls"], sheet3)
        b3 = r_blocks(st3["dir"])
        check("first recap has no comparison", b3["first_snapshot"], True)
        serve(b3["calls"], sheet3)
        r_build(st3["dir"], "2026-10-05")
        check("first recap subject", "第一次記錄" in r_render(st3["dir"], None)["subject"], True)

        # last week never closed out: the owner gets a notice, the team gets nothing
        sheet4 = ledger_sheet([wrow("2026-W40", w40)], w40, [])
        st4 = r_start("2026-W42", cfgp, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        serve(st4["calls"], sheet4)
        b4 = r_blocks(st4["dir"])
        check("missing snapshot takes the notice path", b4["notice"], True)
        n4 = r_notice(st4["dir"])
        check("notice goes to the owner only", n4["to"], "owner@example.com")

        # SKB-170: the loop run by an account that is not the owner (`owner_account`). Every Google call
        # is still made as the running account; who is mailed, whose copy it is and whose domain sends
        # the Pulse are the owner's. The runner sits on another domain here, so each mix-up shows.
        def two_cfg(routine):
            p = os.path.join(tmp, "cfg-two.json")
            raw_t = json.load(open(cfgp, encoding="utf-8"))
            raw_t.update(google_account="runner@example.org", owner_account="owner@example.com", routine=routine)
            json.dump(raw_t, open(p, "w"), ensure_ascii=False)
            return p

        def two(routine, pulse=None):
            s = r_start("2026-W42", two_cfg(routine), "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs-two"))
            calls = list(s["calls"])
            serve(s["calls"], sheet)
            b = r_blocks(s["dir"])
            calls += b["calls"]
            serve(b["calls"], sheet, pulse)
            found = None
            if pulse:
                pp = r_pulse(s["dir"])
                found = pp["pulse"]
                calls += pp.get("calls", [])
                serve(pp.get("calls", []), sheet, pulse)
            built = r_build(s["dir"], "2026-10-12")
            return r_render(s["dir"], None), calls, found, built

        o2 = two({})[0]
        check("two accounts: the owner audience is the owner, not the runner", (o2["to"], o2["bcc"]), ("owner@example.com", ""))
        t2 = two({"recap_to": "all@example.com"})[0]
        check("two accounts: the team address copies the owner, never the runner",
              (t2["to"], t2["bcc"]), ("all@example.com", "owner@example.com"))
        check("two accounts: Sent is searched for the team address", t2["sent_check"]["query"],
              "in:sent newer_than:3d to:all@example.com")
        r2 = two({"recap_audience": "team"})[0]
        check("two accounts: a team of reporters copies the owner",
              (r2["to"], r2["bcc"]), ("a@example.com,b@example.com", "owner@example.com"))
        _, pcalls, found2, built2 = two({}, pulse_ann)
        check("two accounts: every call is made as the running account",
              sorted({c["args"]["user_google_email"] for c in pcalls}), ["runner@example.org"])
        check("two accounts: the thread is fetched too", [c["tool"].rsplit("__", 1)[-1] for c in pcalls][-1],
              "get_gmail_thread_content")
        check("two accounts: the Pulse is searched from the owner's domain",
              [c["args"]["query"] for c in pcalls if c["tool"].endswith("search_gmail_messages")],
              ['from:example.com subject:"%s" newer_than:1d' % PULSE_SUBJECT])
        check("two accounts: the Pulse the owner's domain sent is read", (found2, built2["pulse"], built2["plan"]),
              (True, "found", {"Ann": 3}))
        built3 = two({}, pulse_ann.replace("From: owner@example.com", "From: runner@example.org"))[3]
        check("two accounts: a Pulse from the runner's own domain is not one", built3["pulse"], "unreadable")
        st5 = r_start("2026-W42", two_cfg({}), "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs-two"))
        serve(st5["calls"], sheet4)
        check("two accounts: a missing snapshot still takes the notice path", r_blocks(st5["dir"])["notice"], True)
        n5 = r_notice(st5["dir"])
        check("two accounts: the notice goes to the owner, and Sent is searched for them",
              (n5["to"], n5["sent_check"]["query"]), ("owner@example.com", "in:sent newer_than:3d to:owner@example.com"))

        # Phase 3: last week's proposals, decided in shadow mode
        def prow(n, num, field, cur, new, decision, result):
            return ["2026-W41", "2026-10-09T10:20:00+08:00", n, num, "item " + num, field, cur, new, "r", "Decisions!A22",
                    "會議", "高", decision, "2026-10-10T09:00:00+08:00" if decision != "未回覆" else "", result]

        props = [prow("1", "1.02", "狀態", "進行中", "完成", "核准", "would-apply"),
                 prow("2", "1.10", "結束", "2026-09-30", "2026-10-31", "退回", "退回"),
                 prow("3", "1.01", "狀態", "進行中", "暫停", "未回覆", "未回覆"),
                 prow("4", "1.01", "備註", "", "10/8 會議：x", "核准", "to-apply")]
        w41p = wrow("2026-W41", w41, "ok", "ok") + ["ok", "2026-10-09T10:21:00+08:00", "ok", "2026-10-10T09:05:00+08:00"]
        sheet6 = ledger_sheet([wrow("2026-W40", w40), w41p], w40, w41, rep, dec, props, ledger.WEEKS_FULL)
        st6 = r_start("2026-W42", cfgp, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        serve(st6["calls"], sheet6)
        b6 = r_blocks(st6["dir"])
        check("recap reads the proposals", b6["proposals"], True)
        serve(b6["calls"], sheet6)
        check("recap counts the proposals", r_build(st6["dir"], "2026-10-12")["proposals"], 4)
        body6 = open(r_render(st6["dir"], None)["body_path"], encoding="utf-8").read()
        check("recap lists what would have been applied", "如果套用，會改這些（1 件）" in body6, True)
        check("recap shows the would-apply row", "#1.02 item 1.02 — 狀態：進行中 → 完成" in body6, True)
        check("recap lists the rejected row", "退回（1 件）" in body6, True)
        check("recap lists the unmentioned row", "回覆裡沒寫到，這次不套用（1 件）" in body6, True)
        check("recap lists a live-written row", "已寫進總表（有人手改過的格子會跳過）（1 件）" in body6, True)
        w41q = list(w41p)
        w41q[16:18] = ["", ""]
        sheet7 = ledger_sheet([wrow("2026-W40", w40), w41q], w40, w41, rep, dec, props, ledger.WEEKS_FULL)
        st7 = r_start("2026-W42", cfgp, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        serve(st7["calls"], sheet7)
        serve(r_blocks(st7["dir"])["calls"], sheet7)
        r_build(st7["dir"], "2026-10-12")
        body7 = open(r_render(st7["dir"], None)["body_path"], encoding="utf-8").read()
        check("no apply record: says nothing was applied, and does not guess why",
              "沒有記到核准結果（可能沒有回覆，或套用那一步沒有跑完），4 件都沒有套用" in body7, True)
        check("Phase 2 Ledger: no proposals section", "上週的變更提案" in body, False)

        # a block that does not match its Weeks digest is refused
        bad = [list(r) for r in w41]
        bad[0][14] = "完成"
        sheet5 = ledger_sheet([wrow("2026-W40", w40), wrow("2026-W41", w41)], w40, bad)
        st5 = r_start("2026-W42", cfgp, "2026-10-12T09:10:00+08:00", base=os.path.join(tmp, "runs"))
        serve(st5["calls"], sheet5)
        serve(r_blocks(st5["dir"])["calls"], sheet5)
        try:
            r_build(st5["dir"], "2026-10-12")
            fails.append("a block edited after its commit was used")
        except Refuse as e:
            check("edited block refused", e.code, 6)
    finally:
        if saved_state is None:
            os.environ.pop("ZYNKR_OPS_WEEKLY_STATE", None)
        else:
            os.environ["ZYNKR_OPS_WEEKLY_STATE"] = saved_state
        shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print("recap.py selftest: %d FAILED" % len(fails))
        for f in fails:
            print("  - " + f)
        return 1
    print("recap.py selftest: all checks passed")
    return 0


# ── mutation check: each breakage must turn the selftest red ────────────────
MUTATIONS = [
    ("the done clause not quoted", [('        said = " ".join(str(row.get("done_clause") or "").split())\n', '        said = ""\n')]),
    ("the 技能更新 block is dropped", [('    sk = (facts.get("skills") or {}).get("lines") or []', '    sk = []')]),
    ("the Skills read stops at its first page", [('                for a in range(first, last + 1, ledger.PAGE):\n                    name, prng = "%s%d"',
                                                  '                for a in range(first, first + 1, ledger.PAGE):\n                    name, prng = "%s%d"')]),
    ("the skills step compares with the week before only", [('            j = recorded[-1]', '            j = k - 1')]),
    ("an unreadable Skills read fails the recap", [('        except Refuse as e:\n            run.update(skills="unreadable"', '        except KeyError as e:\n            run.update(skills="unreadable"')]),
    ("a narrow Weeks grid stops the recap", [('        except Refuse:\n            sh, cells = None, []', '        except KeyError:\n            sh, cells = None, []')]),
    ("a read not saved yet ends the block", [('        if missing:\n            return {"skills": True, "missing"', '        if False:\n            return {"skills": True, "missing"')]),
    ("an empty earlier block hides the changes", [('        if not cur and not prev:', '        if not cur or not prev:')]),
    ("v4 weeks read 卡關 from Reports", [('    if facts.get("v4"):\n        if not hv["recorded"]:', '    if False:\n        if not hv["recorded"]:')]),
    ("the waiting lines the mail does not list go unnamed", [('            if hv.get("more"):\n', "            if False:\n")]),
    # SKB-128 step 6: 上週進度 and the plan's harvest lines
    ("上週進度 is left out of the mail", [('    if facts.get("v4") and pg:\n', "    if False:\n")]),
    ("the lines Thursday's block wrote are not used", [("        if note:\n            entry = {\"lines\": list(note[\"lines\"])",
                                                        "        if False:\n            entry = {\"lines\": list(note[\"lines\"])")]),
    ("a record kept for another week is used", [('if isinstance(got, dict) and got.get("week") == week else None',
                                                 "if isinstance(got, dict) else None")]),
    ("a count that is not a count is used", [(" and counts(note.get(\"left\"))}", "}")]),
    ("an item named twice by a harvest is listed twice", [("        still = [n for n in dict.fromkeys(e[\"moving\"])\n", "        still = [n for n in e[\"moving\"]\n")]),
    ("an item's closing note stays in the plan's line", [('clip(BRACKET_TAIL.sub("", items[n]) or items[n], 30)', "clip(items[n], 30)")]),
    ("a note of the wrong shape is used", [("if isinstance(note, dict) and texts(note.get(\"lines\")) and", "if isinstance(note, dict) and")]),
    ("the harvest text is not cut", [('KIND_ZH[r[5]], cut(r[6])) for r in shown]', 'KIND_ZH[r[5]], r[6]) for r in shown]')]),
    ("a quiet week has an entry in 上週進度", [("        if not mine and not tot:\n            continue", "        if False:\n            continue")]),
    ("a bare name is listed in 上週進度", [('                if not c and not e["lines"]:\n                    continue', "")]),
    ("an unrecorded harvest says nothing in 上週進度", [('        if not pg["recorded"]:\n            o.append("<p>上週的收成沒有記到帳本',
                                                       '        if False:\n            o.append("<p>上週的收成沒有記到帳本')]),
    ("the harvest's span is the calendar week", [("    end = ledger.monday(week) + timedelta(days=2)\n    return \"%s–%s\" % (md(end - timedelta(days=7)), md(end))",
                                                  "    end = ledger.monday(week) + timedelta(days=6)\n    return \"%s–%s\" % (md(end - timedelta(days=7)), md(end))")]),
    ("the plan's harvest lines count against the five", [
        ("    full = {w: plan.get(w, [])[:acted.get(w, 0)] + open_.get(w, []) + plan.get(w, [])[acted.get(w, 0):] for w in order}",
         "    full = {w: (plan.get(w, [])[:acted.get(w, 0)] + open_.get(w, []) + plan.get(w, [])[acted.get(w, 0):])[:PLAN_MAX] for w in order}")]),
    ("what the harvest left open comes before the actions", [
        ("    full = {w: plan.get(w, [])[:acted.get(w, 0)] + open_.get(w, []) + plan.get(w, [])[acted.get(w, 0):] for w in order}",
         "    full = {w: open_.get(w, []) + plan.get(w, []) for w in order}")]),
    ("every item left in motion joins the plan", [("and n not in due.get(who, set())][:HARVEST_PLAN]", "and n not in due.get(who, set())]")]),
    ("every waiting line joins the plan", [('for w in e["waiting"][:HARVEST_PLAN]])', 'for w in e["waiting"]])')]),
    ("an item due anyway is listed as still in motion", [("n not in mine and n not in due.get(who, set())][:HARVEST_PLAN]",
                                                          "n not in mine][:HARVEST_PLAN]")]),
    ("an item already acted on is listed again", [("if n in items and n not in mine and n not in due.get(who, set())]",
                                                   "if n in items and n not in due.get(who, set())]")]),
    ("someone with only a harvest is left out of the plan", [("    everyone = set(plan) | set(open_)", "    everyone = set(plan)")]),
    ("a harvest's name is resolved again by first word", [('            who = " ".join(r[3].split()) or r[2]\n',
                                                           "            who = person_of(run, r[3]) or r[2]\n")]),
    ("a waiting row with no text is listed", [("                if r[6].strip():                       # a row with no text",
                                               "                if True:                       # a row with no text")]),
    ("the count of unlisted waiting lines is the harvest's total", [
        ('[{"who": w, "n": n - listed[w]} for w, n in waiting.items() if n > listed[w]]',
         '[{"who": w, "n": n} for w, n in waiting.items() if n > listed[w]]')]),
    ("the Harvest read stops at its first page", [("for a in range(first, last + 1, ledger.PAGE):      # 80 rows",
                                                   "for a in range(first, first + 1, ledger.PAGE):      # 80 rows")]),
    ("the sent check wants the exact subject", [('"sent_check": sent_check(to, "【週報】%s 那週 —" % facts["label"])}',
                                                '"sent_check": sent_check(to, subject)}')]),
    ("the Pulse's text part is not fetched", [('for fmt, name in (("text", f), ("html", h)):', 'for fmt, name in (("html", h),):')]),
    ("the Pulse's HTML part is not fetched", [('for fmt, name in (("text", f), ("html", h)):', 'for fmt, name in (("text", f),):')]),
    ("an HTML-only Pulse's HTML part is never read", [("            if not found and i < len(html_files)",
                                                       "            if False and i < len(html_files)")]),
    ("the plan link taken from any https address", [(r"(https://claude\.ai/(?:code/)?artifact/[A-Za-z0-9-]+)", r"(https://\S+)")]),
    ("the plan link read from a thread anyone sent", [('    m = PULSE_PLAN.search(unwrap(pulse_body(text, account) or ""))',
                                                      '    m = PULSE_PLAN.search(unwrap(text))')]),
    ("a plan link the connector wrapped is not read", [('PULSE_PLAN.search(unwrap(pulse_body(text, account) or ""))',
                                                       'PULSE_PLAN.search(pulse_body(text, account) or "")')]),
    ("any Google link is taken for the connector's", [('ours = "source=gmail" in re.split("&(?:amp;)?", m.group(2)) and not', 'ours = not')]),
    ("a wrapped address may bring in a new line", [(' and not re.search(r"\\s", url)', '')]),
    ("a plan link on every plan line", [('if tab and x.startswith("業務：") else ""', 'if tab else ""')]),
    ("an HTML Pulse is read as lines", [("lines = [html.unescape(re.sub(r\"<[^>]+>\", \"\", x)) for x in items] if items else body.splitlines()",
                                         "lines = body.splitlines()")]),
    # the CRM's Pulse (from Mon 2026-11-02) is text/plain only: html mode hands back its text body
    ("a plain-text Pulse is not read", [("for x in items] if items else body.splitlines()",
                                         "for x in items] if items else []")]),
    ("uncited TL;DR line kept", [("(kept if line and cited else dropped)", "(kept if line else dropped)")]),
    ("unrecorded decisions shown as zero", [
        ('if facts["decisions"]["recorded"] else "決議沒記到"', 'if True else "決議沒記到"')]),
    ("digest check skipped", [("if ledger.digest([r[3:] for r in rows]) != wrow[8]:", "if False:")]),
    ("recap covers the runner's own week", [("m = ledger.monday(week) - timedelta(days=7)", "m = ledger.monday(week)")]),
    ("notice path skipped", [('    if not snapshot_ok(row, run["week"], run["cycle"]):', "    if False:")]),
    ("recap defaults to the team", [('audience = raw.get("routine", {}).get("recap_audience") or "owner"',
                                      'audience = raw.get("routine", {}).get("recap_audience") or "team"')]),
    ("the team's first Monday ignored", [('if run.get("team_from") and ledger.monday(run["runner_week"]).isoformat() < run["team_from"]:',
                                          "if False:")]),
    ("an unreadable first Monday reaches the team", [('(ledger.norm_date(team_from) or "9999-12-31") if team_from else ""',
                                                      'ledger.norm_date(team_from) or ""')]),
    ("machine evidence in the mail", [('esc(x["why"])))', 'esc("；".join(x["evidence"]))))')]),
    ("proposals section dropped", [('if row[cell] == "ok" and (phase3 or cell < 14):', 'if row[cell] == "ok" and cell < 14:')]),
    ("no apply run shown as decided", [('elif not pr["applied_ran"]:', 'elif False:')]),
    ("the plan has no cap", [("        if len(lines) >= PLAN_MAX:\n            return\n", "")]),
    ("an uncited plan line is kept", [("        if not cite:\n            dropped += 1\n            return\n", "")]),
    ("an item is listed twice", [('if cite != "deal" and cite in seen.setdefault(who, set()):', "if False:")]),
    ("the Pulse comes first", [('    for a in actions:\n        num', '    for a in actions[:0]:\n        num')]),
    ("any thread is read as the Pulse", [('    if not m or not m.group(1).strip().startswith(PULSE_SUBJECT):\n        return None\n', "")]),
    ("a Pulse from anyone is read", [('    if not domain or not local or "@" in local or dom != domain:\n        return None\n', "")]),
    ("the sender matched as a substring", [('    if not domain or not local or "@" in local or dom != domain:',
                                            '    if domain not in (frm.group(1).lower() if frm else ""):')]),
    ("a subdomain counts as the domain", [('or dom != domain:', 'or not (dom == domain or dom.endswith("." + domain)):')]),
    ("the Pulse searched beyond the domain", [("""    return 'from:%s subject:"%s" newer_than:1d' % (pulse_domain(account), PULSE_SUBJECT)""",
                                               """    return 'subject:"%s" newer_than:1d' % PULSE_SUBJECT""")]),
    ("only the newest thread is tried", [("            if found:\n                break\n", "            break\n")]),
    ("one fetch for many threads", [("    ids = list(dict.fromkeys(ids))[:PULSE_THREADS]", "    ids = ids[:1]")]),
    ("the CRM's no-step line kept as a step", [(" and s.strip().lower() != PULSE_NO_STEP", "")]),
    ("first names never matched", [("    return hit[0] if len(hit) == 1 else name", "    return name")]),
    ("recap_to ignored", [('    to = run.get("recap_to") or (', '    to = (')]),
    ("the team mail leaves the owner out of their own inbox", [('"bcc": self_copy(to, owner)', '"bcc": ""')]),
    ("the running account copied in the owner's place", [('"bcc": self_copy(to, owner)', '"bcc": self_copy(to, run["account"])')]),
    ("the owner audience mails the running account", [('if audience == "team" else owner)', 'if audience == "team" else run["account"])')]),
    ("the owner copied even when to names them", [('    return "" if not acct or acct.lower() in named else acct', '    return acct')]),
    ("a drop is not a decision", [('DECIDED = ("決議", "放棄")', 'DECIDED = ("決議",)')]),
    ("an action counts as a decision", [('            elif r[2] == "行動":\n', '            elif False:\n')]),
    ("a live-written row goes unlisted", [('                               ("to-apply", "核准了，已寫進總表（有人手改過的格子會跳過）"),\n', "")]),
    ("notice mailed to the team", [('return {"subject": subject, "to": owner,', 'return {"subject": subject, "to": ",".join(run["reporters"]),')]),
    ("notice mailed to the running account", [('    owner = ledger.owner_of(run)\n    return {"subject": subject, "to": owner,',
                                               '    owner = run["account"]\n    return {"subject": subject, "to": owner,')]),
    ("the Pulse searched in the owner's mailbox", [('{"user_google_email": run["account"], "page_size": PULSE_THREADS,',
                                                   '{"user_google_email": ledger.owner_of(run), "page_size": PULSE_THREADS,')]),
    ("the Pulse thread fetched from the owner's mailbox", [('{"user_google_email": run["account"], "thread_id": t,',
                                                           '{"user_google_email": ledger.owner_of(run), "thread_id": t,')]),
    ("the Pulse searched on the running account's domain", [('"query": pulse_query(ledger.owner_of(run))},', '"query": pulse_query(run["account"])},')]),
    ("the Pulse search result checked against the running account's domain",
     [('    query = pulse_query(ledger.owner_of(run))\n', '    query = pulse_query(run["account"])\n')]),
    ("the Pulse's sender checked against the running account's domain",
     [('        pulse_owner = ledger.owner_of(run)\n', '        pulse_owner = run["account"]\n')]),
    ("a 備註 printed whole again", [('    if column != "備註":\n', '    if True:\n')]),
    ("a 備註 split on ｜ only", [('NOTE_SPLIT = re.compile(r"[｜\\r\\n]+")', 'NOTE_SPLIT = re.compile(r"[｜]+")')]),
    ("a 備註 shows every entry, not the new ones", [('    added = [p for p in now if p not in was]', '    added = now')]),
    ("a dropped 備註 entry goes unlisted", [('    dropped = [p for p in was if p not in now]', '    dropped = []')]),
    ("a 備註 entry not escaped", [('"".join(li(esc(p)) for p in added or dropped)', '"".join(li(p) for p in added or dropped)')]),
    ("the run's zh-TW wording ignored", [("    zh = zh or {}\n", "    zh = {}\n")]),
    ("an English 'wording' kept", [('"no zh-TW in it" if not CJK.search(t)', '"no zh-TW in it" if False')]),
    ("a worded line of any length kept", [('"longer than %d" % w["max"] if len(t) > w["max"]', '"longer than %d" % w["max"] if False')]),
    ("a worded line may drop an item #", [('    missing = [k for k in dict.fromkeys(KEEP.findall(w["src"])) if k not in t]', '    missing = []')]),
    ("#4.05 read as #4", [('|#\\d+(?![.\\d])")', '|#\\d+")')]),
    ("the plan's 在等你 line not worded", [("                       else waits.get(key))", "                       else None)")]),
    ("a Chinese 卡關 listed for wording", [('b["w"] = new("卡關", b["who"], b["卡關"]) if english(b["卡關"]) else None',
                                         'b["w"] = new("卡關", b["who"], b["卡關"])')]),
    ("an English line quoting a Chinese term not listed", [("    return (len(LATIN.findall(str(text))) > 2 * len(CJK.findall(str(text)))",
                                                            "    return (not CJK.search(str(text))")]),
    # SKB-206
    ("a step holding more Chinese than English not listed", [("            or bool(ENGLISH_RUN.search(str(text))))", "            or False)")]),
    ("two English words make a zh-TW line English", [("[a-z'-]*){2,}(?!", "[a-z'-]*){1,}(?!")]),
    ("someone else's line looked up", [('        if person_of(run, b["who"]) == me and SEND', '        if SEND')]),
    ("the owner's lines looked up in another account's mail", [('    if not me or owner != run["account"].lower():', '    if not me:')]),
    ("a line that asks to send nothing looked up", [(' == me and SEND_ASK.search(b["卡關"]):', ' == me:')]),
    ("a search outside Sent believed", [("    if not re.match(r\"Found \\d+ messages matching 'in:sent \", found):", "    if False:")]),
    ("a mail the search did not find believed", [('    if mid not in re.findall(', '    if False and mid not in re.findall(')]),
    ("anyone's mail settles a line", [('    if parseaddr(get("From"))[1].strip().lower() != owner.strip().lower():', '    if False:')]),
    ("a mail of any age settles a line", [('    if not 0 <= (as_date(today) - day).days <= SENT_DAYS:', '    if False:')]),
    ("any mail settles any line", [('    if len(tokens(src) & tokens(', '    if False and len(tokens(src) & tokens(')]),
    ("a rest may name a new number", [('else "the rest names %s, the line does not" % "、".join(new) if new else "")', 'else "")')]),
    ("what is still open is lost", [('            elif sent[sid]:\n', '            elif False:\n')]),
    ("a settled line stays under 卡關", [('        if b.get("s") not in sent:\n', '        if True:\n')]),
    ("the sent lines ignored", [('render_html(apply_sent(facts, sent), kept, zh)', 'render_html(facts, kept, zh)')]),
    ("an unreadable sent.json ignored", [('        raise Refuse(3, "cannot read the sent lines (%s)" % e)', '        sent_raw = {}')]),
    ("a copied prefix left in", [("        if t.startswith(WORD_PREFIX[w[\"kind\"]]):\n", "        if False:\n")]),
    ("an unreadable wording.json ignored", [('        raise Refuse(3, "cannot read the wording (%s)" % e)', '        raw = {}')]),
]


def mutate():
    import shutil
    import tempfile
    here = os.path.dirname(os.path.abspath(__file__))
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    code, marker, rest = src.partition("\nMUTATIONS = [")
    tmpd = tempfile.mkdtemp(prefix="recap-mutate-")
    for dep in ("ledger.py", "skills.py"):                                          # the imports must resolve
        shutil.copy2(os.path.join(here, dep), os.path.join(tmpd, dep))

    def run(text):
        p = os.path.join(tmpd, "recap_mut.py")
        open(p, "w", encoding="utf-8").write(text)
        return subprocess.run([sys.executable, p, "--selftest"], capture_output=True, text=True).returncode

    if run(src) != 0:
        print("mutate: the unmodified control copy fails its selftest")
        return 1
    ok = True
    for name, pairs in MUTATIONS:
        bad = [old for old, _ in pairs if code.count(old) != 1]
        if bad:
            print("mutate: %-36s SETUP ERROR (pattern not unique: %r)" % (name, bad[0][:40]))
            ok = False
            continue
        mutated = code
        for old, new in pairs:
            mutated = mutated.replace(old, new)
        rc = run(mutated + marker + rest)
        print("mutate: %-36s %s" % (name, "caught" if rc != 0 else "MISSED"))
        ok = ok and rc != 0
    shutil.rmtree(tmpd, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    if "--mutate" in sys.argv:
        sys.exit(mutate())
    sys.exit(main())
