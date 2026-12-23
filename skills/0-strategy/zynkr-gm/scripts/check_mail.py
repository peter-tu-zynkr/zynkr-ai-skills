#!/usr/bin/env python3
"""The knowledge check's mail to the GM: 繁體中文, Zynkr-styled HTML, one decision a card.  SKB-174

knowledge_check.py finds what drifted; this file says it the way a decision page would. Each kind of
finding has a card: one question, my recommendation, what it concerns, why, what happens if you go
the other way, and the exact words to reply in `/zynkr-gm learn`. Cards fall into four groups, in
this order, and within a group the higher impact comes first:

    先看這裡        start   the brief reads something wrong now, or a read failed
    只有你知道的事  facts   the deciding fact is the GM's (is this file the next period's?)
    你來拍板        calls   a judgment that changes what the brief reads
    點一下就好      quick   low impact: 「照建議做」 answers every card in it at once

The check numbers its findings in this same order (sort_key), so 「接受 9–14」 means the same items in
the mail, in the text version (mail.txt, which `/zynkr-gm learn` shows) and in findings.json.

Usage:
    python3 check_mail.py --findings findings.json --html mail.html --text mail.txt [--subject]
    python3 check_mail.py --selftest

The HTML is a <div> fragment for send_gmail_message(body_format="html"). Gmail drops <head> and
<style>, so every style is inline and the layout is tables, fluid up to 600px, as the recap mail's
renderer (docs/recap-mail-shared/render_recap_email.py), whose palette this copies. Orange appears
at most once: the flag on the first 先看這裡 card.
"""
import argparse
import datetime
import email.utils
import html as _html
import json
import re
import sys
import unicodedata

# zynkr.ai/data/tokens.json (SDD §4). Mail clients drop CSS variables, so each value is written out.
PAPER = "#FBF7F0"
RAISED = "#FDFAF5"
INK = "#0F0F0E"
INK_MID = "#3D3A36"
MUTE = "#6F6B62"
LINE = "#E6E1D8"
SAGE_SOFT = "#DCEEE6"
SAGE = "#86C4AC"           # the rule beside the recommendation, as the recap mail draws it: Sage Deep is for type and buttons
SAGE_DEEP = "#5FA48A"
ORANGE = "#F26B1F"
WHITE = "#FFFFFF"
LOGO_URL = "https://zynkr.ai/assets/zynkr-logo-sage.png"
F_BODY = "'Noto Sans TC','PingFang TC','Microsoft JhengHei',Helvetica,Arial,sans-serif"
F_DISPLAY = "'Space Grotesk','Noto Sans TC','PingFang TC',Helvetica,Arial,sans-serif"
F_MONO = "'JetBrains Mono',Menlo,Consolas,monospace"

SUBJECT_PREFIX = "[GM Knowledge Check]"    # the Monday brief names the mail by this prefix and the week
GROUPS = (
    ("start", "先看這裡", "週報現在讀的東西有錯，或這週有東西沒讀到"),
    ("facts", "只有你知道的事", "要看你知道的事實才能定，每張卡片寫了兩種情況各怎麼回"),
    ("calls", "你來拍板", "會改到週報讀什麼、怎麼讀，各附我的建議"),
    ("quick", "點一下就好", "影響小，回一次「照建議做」，這一組就照建議處理"),
)
GROUP_ORDER = [g[0] for g in GROUPS]
LEVEL = {"high": "高", "mid": "中", "low": "低"}
RANK = {"high": 0, "mid": 1, "low": 2}
REPLY = {"accept": "接受", "config": "改設定", "skill": "改技能", "look": "看"}
FOLLOW = "照建議做"                         # the 點一下就好 group's one reply
WORD_OF = {w: a for a, w in REPLY.items()}
SHOW = 8                                   # items a card lists before 「還有 N 項」

# What a config key is, in the GM's words. A key not named here is shown as written.
ROLE = {
    "main_tracker": "專案追蹤表", "ops_weekly": "營運週報", "ledger": "每週紀錄表", "sales_pulse": "業務熱度信",
    "okr_kpi_tracker": "OKR 與 KPI 表", "ops_heal_tracker": "營運修復表", "course_tracker": "課程專案管控表",
    "finance_ledger": "財務帳本", "vms_v2": "策略文件", "integrated_refresh": "整合策略文件", "eae_readme": "部門 README",
    "knowledge_directory": "知識目錄", "org_taxonomy": "組織分類", "livestream_notes_folder": "直播筆記資料夾",
    "livestream_upstream_folders": "直播筆記的上游資料夾",
    "move_log": "GM 紀錄試算表", "core_folder": "核心資料夾", "planning_folder": "規劃資料夾",
    "onboarding_master": "入職母本", "plan_docs": "部門計畫文件", "routine": "週一的 routine", "config": "設定檔",
    "notes": "技能的期間筆記", "atlas": "Atlas", "period": "這一期",
}
PROBE = {"meta": "檔案資訊", "tabs": "分頁清單", "doctabs": "分頁清單", "doc": "文件內容", "folder": "資料夾清單",
         "tracker": "追蹤表", "kpi": "KPI 表", "atlas": "Atlas 技能清單", "routine": "週一的 routine"}
KIND = {"sheet": "試算表", "doc": "文件", "folder": "資料夾"}
ODD = "（名字裡有看不出來的空白或符號，引號內是它完整的寫法）"


def esc(v):
    return _html.escape("" if v is None else str(v), quote=True)


def span(ns):
    """[2, 3, 4, 9] → '2–4, 9': the numbers a card stands for, as `accept` takes them."""
    out = []
    for n in sorted(ns):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join("%d" % a if a == b else "%d–%d" % (a, b) for a, b in out)


def data(f):
    d = f.get("data")
    return d if isinstance(d, dict) else {}


def role(f):
    """A source in the GM's words: its role, and the file's own name when the run knew it."""
    key = str(f.get("source") or "")
    base = ROLE.get(key) or ROLE.get(key.split(".")[0]) or key
    name = data(f).get("label")
    return "%s「%s」" % (base, name) if name else base


def variant(f):
    """The card a finding joins. Most kinds have one; a few split on what the deciding fact is, or on where the
    fix is made (the config, or the skill's own files)."""
    code = f.get("code") or ""
    if code in ("SRC_TITLE", "TAB_NEW", "FOLDER_NEW") and data(f).get("later"):
        return code + ":later"
    if code == "BLOCK_CHANGED":
        return code + (":seen" if data(f).get("seen") else ":new")
    if code in ("TAB_MISSING", "BLOCK_MISSING") and data(f).get("where") == "skill":
        return code + ":skill"
    if code == "CFG_PERIOD" and data(f).get("cause") == "source":
        return code + ":source"
    return code


def one(action):
    return lambda fs: [("", action)]


def few(fs, single, many):
    """The word for one item or for several: 它 or 它們, 這一列 or 這幾列."""
    return single if len(fs) == 1 else many


def num(v):
    """A count as the card prints it: 0 is a count, and only a missing one is 「?」."""
    return "?" if v is None else v


def name_of(f, bare=False):
    """A tab's or a status's name as the source writes it. One with a character a screen hides comes spelled out
    in quotes (the check's own spelling, pasted as it stands), and says so."""
    d = data(f)
    name = d.get("name") or f.get("short") or f.get("subject") or ""
    return "%s%s" % (name, ODD) if d.get("odd") else name if bare else "「%s」" % name


def err_of(f):
    """Why a source cannot be read, in the GM's words. Only a 404, or a 403 about access, reaches this card."""
    err = str(data(f).get("err") or "")
    return "找不到檔案（404）" if err.startswith("404") else "沒有讀取權限（403）" if err.startswith("403") else "讀不到"


def prompt_item(f):
    d = data(f)
    if not d.get("changed"):
        return "提示不同"
    where = "「%s」那一段" % d["step"] if d.get("step") else "開頭"
    return "有 %d 行不同，第一處在第 %d 行，%s（重新產生的有 %d 行，routine 裡的有 %d 行）" % (
        d["changed"], d.get("first") or 0, where, d.get("want") or 0, d.get("got") or 0)


PERIOD_WHY = {    # CFG_PERIOD, by what is wrong: why it matters, and what the brief does meanwhile
    "date": ("日期寫錯或順序不對，週報會把期末、季末算錯。", "週報的時鐘會算錯。"),
    "order": ("日期寫錯或順序不對，週報會把期末、季末算錯。", "週報的時鐘會算錯。"),
    "unset": ("少了這個值，週報不知道這一期叫什麼、怎麼分季。", "週報的時鐘會算錯。"),
    "shape": ("格式不對，週報不知道這一期叫什麼、怎麼分季。", "週報的時鐘會算錯。"),
    "space": ("名稱前後多了空格，週報照原樣比對，所以什麼都對不上。", "週報找不到設定檔寫的那個名稱。"),
    "placeholder": ("還是範例的文字，週報會把它當成這一期的事實寫進去。", "週報會照範例的文字寫。"),
}


def period_why(fs, i):
    seen = []
    for f in fs:
        x = PERIOD_WHY.get(data(f).get("cause"), PERIOD_WHY["date"])[i]
        if x not in seen:
            seen.append(x)
    return seen


def period_item(f):
    v = data(f).get("value")
    return "%s：%s" % (f.get("subject") or "", v) if v else (f.get("subject") or "")


# ── the catalogue: one card a kind, in the order the mail shows them within a group ───────────────
# group, impact (影響: what the call moves), sure (把握: how the evidence was read), and functions of
# the card's findings: q (ends with a question mark), rec, why (bullets), other (if you go the
# other way), replies ([(when, action)], the recommended one first) and item (one line a finding).
CARDS = {
    # 先看這裡: the brief reads something wrong now
    "SRC_UNREADABLE": dict(
        group="start", impact="high", sure="high", replies=one("config"),
        q=lambda fs: "週報讀不到 %d 個來源，要把設定檔指到現在的檔案嗎？" % len(fs),
        rec=lambda fs: "要。在 learn 裡我先找出現在是哪一份，給你看要改的那一行，你說好才改。",
        why=lambda fs: ["這次檢查讀的時候被拒絕了，可能是檔案被移走或刪掉，也可能是權限改了",
                        "週報讀不到%s，相關的段落會空著，或寫「讀不到」。" % few(fs, "它", "它們")],
        other=lambda fs: "之後每週一的週報都少%s。" % few(fs, "這個來源", "這幾個來源"),
        item=lambda f: "%s：%s" % (role(f), err_of(f)),
    ),
    "SRC_TRASHED": dict(
        group="start", impact="high", sure="high", replies=one("look"),
        q=lambda fs: "%d 個來源被丟進 Drive 垃圾桶了，要還原嗎？" % len(fs),
        rec=lambda fs: "要，從 Drive 垃圾桶還原。如果是故意刪的，告訴我現在用哪一份，我把設定檔指過去。",
        why=lambda fs: ["Drive 30 天後會清空垃圾桶，到時就找不回來。"],
        other=lambda fs: "垃圾桶清空後，週報就讀不到%s。" % few(fs, "它", "它們"),
        item=lambda f: role(f),
    ),
    "SRC_TYPE": dict(
        group="start", impact="high", sure="high", replies=one("look"),
        q=lambda fs: "%d 個來源的檔案類型和設定檔寫的不一樣，指的還是對的檔案嗎？" % len(fs),
        rec=lambda fs: "在 learn 裡確認設定檔的檔案是你要的那一份，不是的話換成對的。",
        why=lambda fs: ["週報照設定檔寫的類型讀它：試算表照分頁讀，文件照標題讀。類型不對就讀不出內容。"],
        other=lambda fs: "週報讀%s會一直失敗。" % few(fs, "這個來源", "這幾個來源"),
        item=lambda f: "%s：現在是%s，設定檔寫的是%s" % (role(f), KIND.get(data(f).get("is"), "其他類型的檔案"),
                                                    KIND.get(data(f).get("want"), data(f).get("want") or "?")),
    ),
    "TAB_MISSING": dict(
        group="start", impact="high", sure="high", replies=one("config"),
        q=lambda fs: "週報要讀的 %d 個分頁找不到了，是改名了嗎？" % len(fs),
        rec=lambda fs: "是改名的話，把新名字填進設定檔；搬到別的檔案的話，把來源指過去。在 learn 裡我帶你改。",
        why=lambda fs: ["週報照名字找分頁，名字對不上就讀不到那一段。"],
        other=lambda fs: "週報讀不到%s，那%s會空著。" % (few(fs, "這個分頁", "這些分頁"), few(fs, "一段", "幾段")),
        item=lambda f: "%s少了%s" % (role(f), name_of(f)),
    ),
    "TAB_MISSING:skill": dict(
        group="start", impact="high", sure="high", replies=one("skill"),
        q=lambda fs: "技能參考檔案寫的 %d 個分頁找不到了，是改名了嗎？" % len(fs),
        rec=lambda fs: "是改名的話，我開一個技能變更，把參考檔案裡的舊名字換成新的；搬到別的檔案的話，告訴我現在在哪裡。",
        why=lambda fs: ["週報照名字找分頁，名字對不上就讀不到那一段。", "這個名字寫在技能的參考檔案裡，不在設定檔，所以要改技能。"],
        other=lambda fs: "週報讀不到%s，那%s會空著。" % (few(fs, "這個分頁", "這些分頁"), few(fs, "一段", "幾段")),
        item=lambda f: "%s少了%s" % (role(f), name_of(f)),
    ),
    "HEADER_CHANGED": dict(
        group="start", impact="high", sure="high", replies=one("look"),
        q=lambda fs: "專案追蹤表的標題列改了，週報還找得到它要的欄位嗎？",
        rec=lambda fs: "把欄位名稱改回原本的樣子。如果是刻意改的，告訴我，我讓技能跟著新名字讀（技能變更）。",
        why=lambda fs: ["週報照欄位名稱找每一列的狀態和日期，名稱一變就找不到"],
        other=lambda fs: "週報可能讀錯欄位，進度和延遲都會算錯。",
        item=lambda f: "現在的標題列：%s" % (data(f).get("header") or ""),
    ),
    "BLOCK_MISSING": dict(
        group="start", impact="high", sure="high", replies=one("config"),
        q=lambda fs: "週報固定讀的 %d 個段落找不到了，現在要改讀哪一段？" % len(fs),
        rec=lambda fs: "告訴我現在是哪個標題。我改設定檔，再重新產生週一的提示給你看。",
        why=lambda fs: ["週報只讀文件裡固定的那一段，標題改了或刪了，它就讀不到。"],
        other=lambda fs: "週報讀不到%s，相關的判斷會少一塊。" % few(fs, "這一段", "這幾段"),
        item=lambda f: "%s：「%s」" % (role(f), f.get("subject") or ""),
    ),
    "BLOCK_MISSING:skill": dict(
        group="start", impact="high", sure="high", replies=one("skill"),
        q=lambda fs: "技能固定讀的 %d 個段落找不到了，現在要改讀哪一段？" % len(fs),
        rec=lambda fs: "告訴我現在是哪個標題，或內容搬到哪裡。我開一個技能變更改過去，合併後再重新產生週一的提示。",
        why=lambda fs: ["週報只讀文件裡固定的那一段，標題改了或刪了，它就讀不到。", "這個標題寫在技能的參考檔案裡，不在設定檔，所以要改技能。"],
        other=lambda fs: "週報讀不到%s，相關的判斷會少一塊。" % few(fs, "這一段", "這幾段"),
        item=lambda f: "%s：「%s」" % (role(f), f.get("subject") or ""),
    ),
    "ROUTINE_PROMPT": dict(
        group="start", impact="high", sure="high", replies=one("look"),
        q=lambda fs: "週一週報的提示和技能現在產生的不一樣，要更新嗎？",
        rec=lambda fs: "要。我重新產生提示，給你看哪幾行不同，你說好才更新 routine。",
        why=lambda fs: ["週報照舊的提示跑，可能讀錯期間或分頁"],
        other=lambda fs: "週一照舊的提示寫週報。",
        item=prompt_item,
    ),
    "ROUTINE_OFF": dict(
        group="start", impact="high", sure="high", replies=one("look"),
        q=lambda fs: "週一的週報 routine 被關掉了，要打開嗎？",
        rec=lambda fs: "要，到 claude.ai 把它打開。如果是故意關的，告訴我原因，我記下來。",
        why=lambda fs: ["routine 關著，週一就不會寄週報。"],
        other=lambda fs: "下週一沒有週報。",
        item=lambda f: "週一的 routine",
    ),
    "CFG_PERIOD": dict(
        group="start", impact="high", sure="high", replies=one("config"), code_items=True,
        q=lambda fs: "設定檔裡這一期的設定有 %d 個地方不對，要改嗎？" % len(fs),
        rec=lambda fs: "要。照設定檔說明的「切換到新的一期」改，在 learn 裡我帶你改，改完重新產生週一的提示。",
        why=lambda fs: period_why(fs, 0),
        other=lambda fs: "".join(period_why(fs, 1)),
        item=period_item,
    ),
    "CFG_PERIOD:source": dict(
        group="start", impact="high", sure="high", replies=one("config"), code_items=True,
        q=lambda fs: "設定檔把 %d 個週報一定要讀的來源設成 none，要指回現在的檔案嗎？" % len(fs),
        rec=lambda fs: "要。在 learn 裡我找出現在是哪一份，給你看要改的那一行，你說好才改。",
        why=lambda fs: ["週報少了%s就寫不出來：週一會整份失敗，或少一大塊。" % few(fs, "這個來源", "這幾個來源")],
        other=lambda fs: "週一的週報寫不出來，或少一大塊。",
        item=lambda f: f.get("subject") or "",
    ),
    "DATE_PASSED": dict(
        group="start", impact="high", sure="high", replies=lambda fs: [("", "config"), ("這一期還要繼續報", "accept")],
        q=lambda fs: "這一期 %s 已經結束了，要把設定檔換到下一期嗎？" % (data(fs[0]).get("end") or ""),
        rec=lambda fs: "要。照設定檔說明的「切換到新的一期」清單改，再重新產生週一的提示，不用發新版技能。",
        why=lambda fs: ["過了期末，每份週報都會寫「這一期已經結束」。"],
        other=lambda fs: "週報繼續報已經結束的這一期。",
        item=lambda f: "期末 %s，已經過了 %s 天" % (data(f).get("end") or "?", num(data(f).get("days"))),
    ),
    "STATUS_UNKNOWN": dict(
        group="start", impact="mid", sure="high", replies=one("look"),
        q=lambda fs: "追蹤表出現 %d 個週報不認得的狀態，是打錯字還是新的狀態？" % len(fs),
        rec=lambda fs: "打錯字的話，請那一列的負責人改回來；是新的狀態的話，我改技能把它加進去（技能變更）。",
        why=lambda fs: ["週報只認得固定的幾個狀態，不認得的列不會算進進度。"],
        other=lambda fs: "有這些狀態的列，不會算進週報的進度。",
        item=lambda f: "%s出現在 %s 列" % (name_of(f), num(data(f).get("rows"))),
    ),
    "CFG_PLACEHOLDER": dict(
        group="start", impact="mid", sure="high", replies=one("config"), code_items=True,
        q=lambda fs: "設定檔少了 %d 個週報要用的值，要補上嗎？" % len(fs),
        rec=lambda fs: "要。在 learn 裡我照範例設定檔填好，改之前先給你看。",
        why=lambda fs: ["少了這些值，週一的提示產生不出來，或有一段不會被檢查。"],
        other=lambda fs: "週報或檢查會缺%s。" % few(fs, "這一塊", "這幾塊"),
        item=lambda f: f.get("subject") or "",
    ),
    # 只有你知道的事: the deciding fact is the GM's
    "BLOCK_NEWER": dict(
        group="facts", impact="mid", sure="low",
        replies=lambda fs: [("兩段並存", "accept"), ("新的取代了舊的", "config" if data(fs[0]).get("key") else "skill")],
        q=lambda fs: "%s有比週報讀的「%s」更新的段落，新的取代舊的了嗎？" % (role(fs[0]), data(fs[0]).get("pin") or "那一段"),
        rec=lambda fs: "我猜兩段並存，先接受。如果新段落已經取代舊的，週報就改讀新段落。",
        why=lambda fs: ["週報只讀固定的那一段，新段落寫的不會進週報。", "新段落是補充還是取代，只有你知道。"],
        other=lambda fs: "新段落已經取代舊的卻沒改，週報會繼續讀過時的內容。",
        item=lambda f: f.get("short") or f.get("subject") or "",
    ),
    "SRC_TITLE:later": dict(
        group="facts", impact="mid", sure="low", replies=lambda fs: [("還是這一期在用", "config"), ("已經是下一期的檔案", "accept")],
        q=lambda fs: "%d 個來源改名後帶了下一期的年份，還是這一期在用的檔案嗎？" % len(fs),
        rec=lambda fs: "還是同一份的話，改設定檔裡的名字；已經是下一期的檔案的話，先接受，換到下一期時一起換。",
        why=lambda fs: ["改名常常代表檔案要換期了，是不是已經換，只有你知道。"],
        other=lambda fs: "週報照樣讀%s，每週再提一次。" % few(fs, "這個檔案", "這些檔案"),
        item=lambda f: "%s → %s" % (data(f).get("old") or "?", data(f).get("new") or "?"),
    ),
    "FOLDER_NEW:later": dict(
        group="facts", impact="mid", sure="low", replies=lambda fs: [("下一期才用", "accept"), ("週報現在就該讀", "look")],
        q=lambda fs: "%s裡出現 %d 個下一期的檔案，現在就要讓週報讀嗎？" % (role(fs[0]), len(fs)),
        rec=lambda fs: "先接受。等下一期正式開始，換設定檔時一起加進來。",
        why=lambda fs: ["週報現在報的是這一期，提早讀下一期的草稿會混在一起。", "這些檔案定案了沒有，只有你知道。"],
        other=lambda fs: "現在就讀的話，週報會把下一期的草稿當成這一期的依據。",
        item=lambda f: f.get("short") or f.get("subject") or "",
    ),
    "TAB_NEW:later": dict(
        group="facts", impact="mid", sure="low", replies=lambda fs: [("下一期才用", "accept"), ("週報現在就該讀", "look")],
        q=lambda fs: "%s多了 %d 個帶下一期年份的分頁，是下一期要用的嗎？" % (role(fs[0]), len(fs)),
        rec=lambda fs: "先接受，換到下一期時再把要讀的分頁寫進設定檔。",
        why=lambda fs: ["週報現在報的是這一期，提早讀下一期的分頁會混在一起。"],
        other=lambda fs: "每週會再列一次。",
        item=lambda f: name_of(f, bare=True),
    ),
    "KPI_GONE": dict(
        group="facts", impact="mid", sure="low", replies=lambda fs: [("刻意拿掉的", "skill"), ("KPI 表還會補回來", "accept")],
        q=lambda fs: "KPI 表拿掉了 %d 列，技能的 KPI 對照表還留著，是刻意拿掉的嗎？" % len(fs),
        rec=lambda fs: "刻意拿掉的話，我把%s從對照表刪掉（技能變更）；KPI 表還會補回來的話，先接受。" % few(fs, "它", "它們"),
        why=lambda fs: ["KPI 表是你和團隊在改的，%s是不是不要了，只有你知道。" % few(fs, "這一列", "這幾列")],
        other=lambda fs: "週報會一直找%s，找不到就寫「沒有數字」。" % few(fs, "這一列", "這幾列"),
        item=lambda f: f.get("short") or "",
    ),
    # 你來拍板: judgment calls
    "DATE_NEAR": dict(
        group="calls", impact="mid", sure="high", replies=one("accept"),
        q=lambda fs: "這一期 %s 結束，還有 %s 天，什麼時候換到下一期？" % (data(fs[0]).get("end") or "?", num(data(fs[0]).get("days"))),
        rec=lambda fs: "先接受。等下一期的追蹤表和 KPI 表建好再換，照設定檔說明的清單改就好，不用發新版技能。",
        why=lambda fs: ["設定檔裡的名稱和日期都屬於這一期", "接受之後，剩 30 天、14 天、7 天時會再提醒。"],
        other=lambda fs: "每週會再提一次，不影響週報。",
        item=lambda f: "期末 %s · 剩 %s 天" % (data(f).get("end") or "?", num(data(f).get("days"))),
    ),
    "MAP_PERIOD": dict(
        group="calls", impact="mid", sure="high", replies=one("accept"), code_items=True,
        q=lambda fs: "技能的期間筆記還是別的期間的，什麼時候重建？",
        rec=lambda fs: "先接受。等新一期的檔案都建好，我開一個技能變更重建。在那之前週報照設定檔跑，缺的數字直接問負責人。",
        why=lambda fs: ["項目編號每一期會重新用，拿舊的筆記對新的檔案會對錯列。"],
        other=lambda fs: "每週會再提一次，週報照樣不用舊筆記。",
        item=lambda f: f.get("subject") or "",
    ),
    "BLOCK_CHANGED:seen": dict(
        group="calls", impact="mid", sure="mid", replies=one("look"),
        q=lambda fs: "技能抄錄的 %d 段原文改過了，技能裡的副本要跟著改嗎？" % len(fs),
        rec=lambda fs: "在 learn 裡我逐行對過：一樣就接受，不一樣就開一個技能變更改副本。",
        why=lambda fs: ["週報照技能裡的副本判斷，原文改了，副本可能已經過時。"],
        other=lambda fs: "週報照舊的副本判斷。",
        item=lambda f: "%s：「%s」（上次對過：%s）" % (role(f), f.get("subject") or "", data(f).get("seen") or "?"),
    ),
    "BLOCK_CHANGED:new": dict(
        group="calls", impact="mid", sure="mid", replies=one("look"),
        q=lambda fs: "技能抄錄的 %d 段原文，還沒和技能裡的副本對過，要對一次嗎？" % len(fs),
        rec=lambda fs: "要。在 learn 裡我逐行對過：一樣就接受，不一樣就開一個技能變更改副本。",
        why=lambda fs: ["週報照技能裡的副本判斷。對過一次之後，只有原文再改才會出現。"],
        other=lambda fs: "每週會再提一次。",
        item=lambda f: "%s：「%s」%s" % (role(f), f.get("subject") or "", "（%s 行）" % data(f)["lines"] if data(f).get("lines") else ""),
    ),
    "KPI_UNMAPPED": dict(
        group="calls", impact="mid", sure="high", replies=one("skill"),
        q=lambda fs: "KPI 表有 %d 列技能的 KPI 對照表沒有，要加進去嗎？" % len(fs),
        rec=lambda fs: "要，加進對照表（技能變更），週報才知道%s的數字從哪裡來。" % few(fs, "這一列", "這幾列"),
        why=lambda fs: ["對照表告訴週報每個 KPI 的實際數字去哪裡找。"],
        other=lambda fs: "回「接受」的話，週報照樣列出%s，只是請負責人自己填數字。" % few(fs, "這個 KPI", "這幾個 KPI"),
        item=lambda f: f.get("short") or "",
    ),
    "SEED_SKILL_GONE": dict(
        group="calls", impact="mid", sure="mid", replies=one("look"), code_items=True,
        q=lambda fs: "技能的對照表寫了 %d 個 Atlas 沒有的技能名字，要更正嗎？" % len(fs),
        rec=lambda fs: "在 learn 裡我查 Atlas：改名或退休了就更正對照表（技能變更），不是技能名字就接受。",
        why=lambda fs: ["週報建議下一步時，會照這張表推薦技能。"],
        other=lambda fs: "週報可能推薦一個不存在的技能。",
        item=lambda f: f.get("short") or "",
    ),
    # 點一下就好: low impact, one reply for the group
    "SRC_TITLE": dict(
        group="quick", impact="low", sure="high", replies=one("config"),
        q=lambda fs: "%d 個來源改了名字，設定檔裡的名字要跟著改嗎？" % len(fs),
        rec=lambda fs: "要，改設定檔：檔案還是同一個，只是名字變了。",
        why=lambda fs: ["檢查用檔案本身去讀，讀到的還是同一個檔案。"],
        other=lambda fs: "週報也讀得到，只是每週會再提一次。",
        item=lambda f: "%s → %s" % (data(f).get("old") or "?", data(f).get("new") or "?"),
    ),
    "FOLDER_NEW": dict(
        group="quick", impact="low", sure="mid", replies=one("accept"),
        q=lambda fs: "%s裡多了 %d 個設定檔沒指到的檔案，要讓週報讀嗎？" % (role(fs[0]), len(fs)),
        rec=lambda fs: "接受：週報現在不需要讀%s。之後要讀，再加進設定檔。" % few(fs, "它", "它們"),
        why=lambda fs: ["接受之後，只有再出現新的檔案才會提。"],
        other=lambda fs: "每週會再列一次。",
        item=lambda f: f.get("short") or f.get("subject") or "",
    ),
    "TAB_NEW": dict(
        group="quick", impact="low", sure="mid", replies=one("accept"),
        q=lambda fs: "%s多了 %d 個技能沒在讀的分頁，要讓週報讀嗎？" % (role(fs[0]), len(fs)),
        rec=lambda fs: "接受：週報現在不需要讀%s。之後要讀，再加進設定檔。" % few(fs, "它", "它們"),
        why=lambda fs: ["接受之後，只有再出現新的分頁才會提。"],
        other=lambda fs: "每週會再列一次。",
        item=lambda f: name_of(f, bare=True),
    ),
    "CFG_KEY_UNKNOWN": dict(
        group="quick", impact="low", sure="high", replies=one("config"), code_items=True,
        q=lambda fs: "設定檔有 %d 個技能不讀的設定，要拿掉嗎？" % len(fs),
        rec=lambda fs: "拿掉：這是舊版留下的設定，技能不再讀。改之前先給你看。",
        why=lambda fs: ["技能不讀%s，留著只會讓設定檔難讀。" % few(fs, "它", "它們")],
        other=lambda fs: "不影響週報，只是每週會再提一次。",
        item=lambda f: f.get("short") or f.get("subject") or "",
    ),
}
CARD_ORDER = list(CARDS)
# Why a read could not be used, from the check's own words: in the GM's words, and whether it comes back every
# week until someone acts (rows: the tab is longer than `max_rows`, a config edit; look: something to look into).
# Any other read simply failed this time.
MISSED = (("more rows than", "分頁比設定檔的 max_rows 長，只讀到前面", "rows"),
          ("no header row with", "找不到有 Metric 和 Tracker # 的標題列", "look"),
          ("Atlas cut the list short", "Atlas 只回了一部分清單", "look"),
          ("unexpected shape", "讀回來的格式和預期的不一樣", "look"),
          ("returned no rows", "讀回來是空的，一列都沒有", "look"),
          ("listing came back empty", "清單讀回來是空的", None),
          ("the read failed", "讀取失敗", None))


def missed_why(u):
    why = str(u.get("why") or "")
    return next(((zh, kind) for key, zh, kind in MISSED if key in why), ("沒有讀到結果", None))


def missed_rec(us):
    """What to do about the reads that failed. The routine's read fails when the Mac's Claude login is not the
    account the routine lives in; a tab longer than `max_rows` and a read the check cannot use fail every week
    until someone acts; any other read is simply tried again next Friday."""
    routine = [u for u in us if u.get("probe") == "routine"]
    rest = [u for u in us if u.get("probe") != "routine"]
    kinds = [missed_why(u)[1] for u in rest]
    out = ["週五檢查時，Mac 的 Claude 要登入 routine 所在的 claude.ai 帳號，才讀得到 routine。"] if routine else []
    if "rows" in kinds:
        out.append("有分頁比設定檔的 max_rows 長，週報和檢查都只讀到前面：在 learn 裡我帶你把 max_rows 調高。")
    if "look" in kinds:
        out.append("標了原因的那幾項每週都會讀不到：在 learn 裡我看原因，給你看要改什麼。")
    if None in kinds:
        out.append("其他的下週五會再讀一次。" if out else "先不用做什麼，下週五會再讀一次。連兩週都讀不到，再到 learn 裡看原因。")
    return "".join(out)


def missed_item(u):
    what, where = PROBE.get(u.get("probe"), u.get("probe") or "讀取"), role(u)
    return "%s：%s" % (what if where in what else "%s · %s" % (what, where), missed_why(u)[0])


UNVERIFIED = dict(
    group="start", impact="mid", sure="high", replies=lambda us: [],
    q=lambda us: "這週有 %d 項沒讀到，要處理嗎？" % len(us),
    rec=missed_rec,
    why=lambda us: ["這週沒有檢查到%s，有沒有變還不知道" % few(us, "這一項", "這幾項")],
    other=lambda us: "%s要等下次讀到，才知道有沒有變。" % few(us, "這一項", "這幾項"),
    item=missed_item,
)


def generic(code, cls=None):
    """A kind this file does not know yet: shown honestly, in the check's own words. One that is to fix says the
    brief reads something wrong now, so it goes first."""
    return dict(group="start" if cls == "fix" else "calls", impact="mid", sure="mid", replies=one("look"),
                q=lambda fs: "檢查發現 %d 個「%s」，要看一下嗎？" % (len(fs), code),
                rec=lambda fs: "在 learn 裡看完整的說明再決定。",
                why=lambda fs: ["這一類發現還沒有中文說明，下面是檢查的原文。"],
                other=lambda fs: "每週會再提一次。",
                item=lambda f: f.get("text") or "")


def card_spec(f):
    return CARDS.get(variant(f)) or CARDS.get(f.get("code") or "") or generic(f.get("code") or "?", f.get("class"))


def sort_key(f):
    """Where a finding sits in the mail, and so the number it gets: group, impact, kind, source, subject."""
    spec, v = card_spec(f), variant(f)
    kind = CARD_ORDER.index(v) if v in CARDS else (CARD_ORDER.index(f.get("code")) if f.get("code") in CARDS else len(CARD_ORDER))
    # the card's own key next: kinds this file has no card for share one `kind`, and each still gets a card; and
    # a newer block's pinned heading, which build_cards makes a card of its own, so each card's numbers run together
    pin = str(data(f).get("pin") or "") if v == "BLOCK_NEWER" else ""
    return (GROUP_ORDER.index(spec["group"]), RANK[spec["impact"]], kind, v, str(f.get("source") or ""), pin, str(f.get("subject") or ""))


def ask_of(f):
    """What the mail asks of one finding: its group and the recommended reply (for 「照建議做」)."""
    spec = card_spec(f)
    replies = spec["replies"]([f])
    return {"group": spec["group"], "do": replies[0][1] if replies else None}


# Cards that gather one source's findings: a new tab or file is judged per sheet or folder.
PER_SOURCE = ("TAB_NEW", "TAB_NEW:later", "FOLDER_NEW", "FOLDER_NEW:later", "BLOCK_NEWER")


def build_cards(findings, unverified):
    """The mail's cards, in order: [{key, spec, findings, nums}]."""
    drift = sorted((f for f in findings if f.get("status") == "drift"), key=sort_key)
    cards, index = [], {}
    for f in drift:
        v = variant(f)
        # one card a source; a newer block, one card a pinned heading, since the card names the heading it reads
        k = (v, f.get("source") if v in PER_SOURCE else "", data(f).get("pin") if v == "BLOCK_NEWER" else "")
        if k not in index:
            index[k] = len(cards)
            cards.append({"key": v, "spec": card_spec(f), "findings": [], "nums": []})
        cards[index[k]]["findings"].append(f)
        if isinstance(f.get("n"), int):
            cards[index[k]]["nums"].append(f["n"])
    if unverified:
        cards.append({"key": "UNVERIFIED", "spec": UNVERIFIED, "findings": list(unverified), "nums": []})
    pos = {id(c): i for i, c in enumerate(cards)}
    cards.sort(key=lambda c: (GROUP_ORDER.index(c["spec"]["group"]), RANK[c["spec"]["impact"]], c["key"] == "UNVERIFIED", pos[id(c)]))
    return cards


# ── a reply to the mail, read back (SKB-174) ────────────────────────────────────────────────────
# The owner answers in a reply to the mail, one card a line. Only the lines above the quoted mail are
# the owner's, and a line counts only when it is reply words alone: a reply word among other words
# ("我不接受 3") is unclear, and `learn` asks about it instead of acting. Lines are matched on a folded copy
# (full-width forms to plain ones) and always printed as the owner wrote them.
QUOTED = re.compile(r"^\s*>|(wrote|寫道)\s*:\s*$|^\s*-{2,}\s*(original message|原始郵件|forwarded message|轉寄的郵件)|^\s*_{8,}\s*$"
                    r"|^\s*(from|寄件者)\s*:", re.I)
WROTE = re.compile(r"(wrote|寫道)\s*:\s*$", re.I)
SIGNATURE = re.compile(r"--[ \t]*")                          # the line a mail signature starts below
RULE = re.compile(r"[-=_*~·•\s]+")                            # a line of rule marks only, such as the `---` between two messages
MARKER = re.compile(r"^(?:\(?\d{1,2}[.)、:]|[-*・•])\s*")
DASH = "–—~〜‐−-"                                             # a range, as keyboards write it: 3–4, 3-4, 3~4, 3〜4
NUMS = r"\d+(?:\s*[{d}]\s*\d+)?(?:\s*[,、]\s*\d+(?:\s*[{d}]\s*\d+)?)*".format(d=re.escape(DASH))
FOLLOWS = (FOLLOW, "照建議就好")                                # the card's words, and the subject's own phrase
ITEM = re.compile(r"(%s)|(%s)\s*:?\s*(%s)" % ("|".join(FOLLOWS), "|".join(sorted(map(re.escape, WORD_OF), key=len, reverse=True)), NUMS))
SEP = re.compile(r"\s*[/;|,、]?\s*")                           # between two answers on one line
END_MARK = re.compile(r"[\s。.!！]+$")                         # 「照建議做。」
ASKS = re.compile(r"%s|改設定|改技能|接受|看\s*:?\s*\d" % "|".join(FOLLOWS))   # 看 alone is an everyday word
BODY_LINE = "--- BODY ---"
# A number in the owner's other words: 「但 4 先不要」, 「On 3: …」, 「1–3 晚點回」. Not part of a name or a code (Q4,
# H2, 2026-W49), a time or a date (10:30, 12/31, 1月), or a decimal.
NAMED = re.compile(r"(?<![A-Za-z0-9_./:+#])(\d{1,3})(?:\s*[%s]\s*(\d{1,3}))?(?![A-Za-z0-9_/]|[.:]\d|\s*[年月日天號号時点點季週周%%])"
                   % re.escape(DASH))


def fold(s):
    return unicodedata.normalize("NFKC", s or "")


def wrapped_head(prev, line):
    """True when `prev` is the first line of the attribution that `line` (ending in wrote: or 寫道：) finishes:
    「On <date> <name> <」 over 「<address>> wrote:」, 「<name> <address> 於 <date>」 over 「<time>寫道：」, or
    「<name> <address>」 over 「於 <date> <time>寫道：」. An attribution whole on its line has no first line above it,
    and a line with reply words in it is the owner's, whatever else it holds."""
    if ASKS.search(prev):
        return False
    if re.match(r"\s*On\s", line) or re.search(r"\S\s*於\s*\d{4}\s*年", line):
        return False
    if re.match(r"\s*於", line):
        return bool(re.search(r"@|[<>]\s*$", prev))
    if "@" in line:
        return bool(re.match(r"\s*On\s.*\d", prev)) and (prev.rstrip().endswith("<") or bool(re.match(r"\s*<?[^\s<>@]+@", line)))
    return "@" in prev and bool(re.search(r"\d{4}\s*年\s*\d{1,2}\s*月", prev))


def own_words(raw):
    """The reply's own lines, as written: everything above the quoted mail and the signature. Text as a mail tool
    returns it starts below its `--- BODY ---` line: the headers above that line are not the owner's."""
    lines = (raw or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    body = [i for i, line in enumerate(lines) if line.strip() == BODY_LINE]
    out, folded = [], []
    for line in lines[body[0] + 1:] if body else lines:
        f = fold(line)
        if QUOTED.search(f) or SIGNATURE.fullmatch(f):
            if WROTE.search(f) and folded and wrapped_head(folded[-1], f):
                out.pop(), folded.pop()
            break
        if f.strip() and not RULE.fullmatch(f):
            out.append(line.strip())
            folded.append(f.strip())
    return out


def parse_reply(raw):
    """(answers, unclear, notes) of a reply. answers: [(action, numbers as written)], the action one of
    REPLY's keys or `follow` (照建議做, numbers None). unclear: lines that hold reply words and are not
    reply words alone. notes: the owner's other lines, read as words, never as instructions."""
    answers, unclear, notes = [], [], []
    for line in own_words(raw):
        body, pos, got = END_MARK.sub("", MARKER.sub("", fold(line), count=1)), 0, []
        if not body:
            continue                    # a list mark alone
        while pos < len(body):
            m = ITEM.match(body, pos)
            if not m:
                break
            got.append(("follow", None) if m.group(1) else (WORD_OF[m.group(2)], m.group(3)))
            pos = SEP.match(body, m.end()).end()
        if got and pos >= len(body):
            answers += got
        elif ASKS.search(body):
            unclear.append(line)
        else:
            notes.append(line)
    return answers, unclear, notes


def named_numbers(line, cap=200):
    """The numbers a line of the owner's other words names, a range opened up: 「但 4 先不要」 → {4}. `reply`
    holds each one that is in the mail, so a word of doubt next to an answer is asked about, never passed over."""
    out = set()
    for m in NAMED.finditer(fold(line)):
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        out.update(range(a, b + 1) if a <= b and b - a < cap else {a, b})
    return out


# ── the messages a mail tool returned ────────────────────────────────────────────────────────────
# `learn` saves what the google-workspace mail tools return, as it is. Their three shapes (read 7 Dec 2026):
#   get_gmail_message_content         Subject · From · Date · Message-ID · [In-Reply-To · References] · To, a blank
#                                     line, `--- BODY ---`, the body
#   get_gmail_messages_content_batch  the same for each message, with `Message ID:` above the headers and `Web Link:`
#                                     below them, and a `---` line between two messages
#   get_gmail_thread_content          `=== Message N ===`, then From · Date · Message-ID · [In-Reply-To · References ·
#                                     Subject], a blank line and the body; the first message's subject is the thread's,
#                                     on the `Subject:` line at the top
THREAD_MARK = re.compile(r"=== Message \d+ ===")
HEADER = re.compile(r"(Message ID|Subject|From|To|Cc|Bcc|Date|Message-ID|In-Reply-To|References|Reply-To|Web Link|Thread ID|Messages)"
                    r":[ \t]*(.*)", re.I)
WEEK = re.compile(r"\d{4}-W\d{2}")
OWN_MAIL = re.compile(r"GM 知識檢查 · \d{4}-W\d{2}")   # the check mail's heading, in its text and in its HTML read as text
IS_REPLY = re.compile(r"\s*(re|回覆|答覆)\s*:", re.I)
FORWARD = re.compile(r"(?:^|[\s:])(fwd?|fw|轉寄|转发)\s*:", re.I)


def _headers(lines):
    out = {}
    for line in lines:
        m = HEADER.fullmatch(line.strip())
        if m:
            out[m.group(1).lower()] = m.group(2).strip()
    return out


def read_messages(raw):
    """[{"headers": {name: value}, "body": text}]: each message in `raw`, a mail tool's answer as it came. Text in
    none of the tools' shapes holds no message, and is never read as one."""
    lines = (raw or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    marks = [i for i, line in enumerate(lines) if THREAD_MARK.fullmatch(line.strip())]
    if marks:
        subject = _headers(lines[:marks[0]]).get("subject", "")
        for k, i in enumerate(marks):
            end = marks[k + 1] if k + 1 < len(marks) else len(lines)
            j = i + 1
            while j < end and HEADER.fullmatch(lines[j].strip()):
                j += 1
            head = _headers(lines[i + 1:j])
            head.setdefault("subject", subject)
            out.append({"headers": head, "body": "\n".join(lines[j:end])})
        return out
    starts = []
    for i in (i for i, line in enumerate(lines) if line.strip() == BODY_LINE):
        j = i - 1
        while j >= 0 and not lines[j].strip():
            j -= 1
        k = j
        while k >= 0 and HEADER.fullmatch(lines[k].strip()):
            k -= 1
        starts.append((k + 1, j + 1, i))
    for n, (first, last, i) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        out.append({"headers": _headers(lines[first:last]), "body": "\n".join(lines[i + 1:end])})
    return out


def address(value):
    return (email.utils.parseaddr(value or "")[1] or "").strip().lower()


def owner_replies(raws, owner, week):
    """The owner's replies to `week`'s mail among the messages in `raws`, oldest first, each {when, label, answers,
    unclear, notes}; and the messages left out, [(label, why, held)]. A message counts only when it comes from
    `owner` (the address the check mail went to), is addressed to `owner` as the check mail was (a mail to anyone
    else is the owner's word to them, never an answer), answers a mail (it has In-Reply-To, or its subject starts
    Re:), is no forward and no reply in a forwarded thread, names `week` in its subject, and is not the check's own
    mail (its heading among the message's own lines). A message is read once, however many files hold it, from
    the copy with the most headers. `held` marks a reply that could not be placed: say so."""
    want = address(owner)
    best, order = {}, []
    for raw in raws:
        for msg in read_messages(raw):
            mid = msg["headers"].get("message-id") or "#%d" % len(order)
            if mid not in best:
                order.append(mid)
                best[mid] = msg
            elif len(msg["headers"]) > len(best[mid]["headers"]):
                best[mid] = msg
    kept, skipped = [], []
    for msg in (best[mid] for mid in order):
        h = msg["headers"]
        try:
            when = email.utils.parsedate_to_datetime(h.get("date") or "")
            when = when if when.tzinfo else when.replace(tzinfo=datetime.timezone.utc)
        except (TypeError, ValueError, IndexError):
            when = None
        label = when.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if when else (h.get("date") or "no date")
        subj = fold(h.get("subject"))
        weeks = WEEK.findall(subj)
        to = {a.strip().lower() for _, a in email.utils.getaddresses([h.get("to") or ""]) if a.strip()}
        why, held = None, False
        if not want or address(h.get("from")) != want:
            why = "not from the address the check mail went to"
        elif not (h.get("in-reply-to") or IS_REPLY.match(subj)):
            why = "not a reply: the check's own mail, or a new message"
        elif FORWARD.search(subj):
            why = "a forward of the check mail, or a reply in a forwarded thread"
        elif "to" not in h:
            why = "its recipients are not shown (a thread view prints none): open it with get_gmail_messages_content_batch"
        elif want not in to:
            why = "sent to %s, not to the address the check mail went to" % (", ".join(sorted(to)) or "no one")
        elif any(OWN_MAIL.search(fold(x)) for x in own_words(msg["body"])):
            why = "the check's own mail, outside quote marks"
        elif week not in weeks:
            why = "answers the mail of %s" % ", ".join(weeks) if weeks else "its subject names no week"
        elif when is None:
            why, held = "its date cannot be read, so it cannot be put in order with the other replies", True
        if why:
            skipped.append((label, why, held))
            continue
        answers, unclear, notes = parse_reply(msg["body"])
        kept.append({"when": when, "label": label, "answers": answers, "unclear": unclear, "notes": notes})
    kept.sort(key=lambda r: r["when"])
    return kept, skipped


def replies_of(card):
    """[(when, words)]: what to write in a reply to the mail, the recommended reply first."""
    if not card["nums"]:
        return []
    nums = span(card["nums"])
    return [(when, "%s %s" % (REPLY[action], nums)) for when, action in card["spec"]["replies"](card["findings"])]


def tally(cards):
    out = {g: 0 for g in GROUP_ORDER}
    for c in cards:
        out[c["spec"]["group"]] += len(c["findings"])
    return out


def subject(week, cards):
    t = tally(cards)
    parts = []
    if t["start"]:
        parts.append("%d 件先看" % t["start"])
    if t["facts"] + t["calls"]:
        parts.append("%d 件要你定" % (t["facts"] + t["calls"]))
    if t["quick"]:
        parts.append("%d 件照建議就好" % t["quick"])
    return "%s %s · %s" % (SUBJECT_PREFIX, week, " · ".join(parts) if parts else "沒有要處理的")


def headline(cards):
    t = tally(cards)
    missed = sum(len(c["findings"]) for c in cards if c["key"] == "UNVERIFIED")
    if t["start"] and t["start"] == missed:
        rest = sum(t.values()) - missed
        return "這週有 %d 項沒讀到%s" % (missed, "，另有 %d 件要你看一眼" % rest if rest else "，其他都沒有變")
    if t["start"]:
        return "有 %d 件要先看：週報現在可能讀錯，或有東西沒讀到" % t["start"]
    if not sum(t.values()):
        return "週報讀的東西都還對，這週沒有要處理的"
    return "週報讀的東西都還對，有 %d 件要你看一眼" % sum(t.values())


def intro(cards):
    """Who must reply to what. A card with no reply (the reads that failed) asks for none."""
    quick = tally(cards)["quick"]
    judge = sum(len(c["findings"]) for c in cards if c["spec"]["group"] != "quick" and replies_of(c))
    advice = "卡片上附了我的建議" if judge == 1 else "每件都附上我的建議"
    out = []
    if quick and judge:
        out.append("%d 件照建議做就好，回一次「照建議做」就處理完。剩下 %d 件要你判斷，%s。" % (quick, judge, advice))
    elif quick:
        out.append("%s照建議做就好，回一次「照建議做」就處理完。" % ("這 1 件" if quick == 1 else "%d 件都" % quick))
    elif judge:
        out.append("%s要你判斷，%s。" % ("這 1 件" if judge == 1 else "這 %d 件都" % judge, advice))
    if judge or quick:
        first = next(words for c in cards for _, words in replies_of(c)[:1])
        out.append("直接回這封信，照卡片下面的字寫，一張卡一行，例如「%s」。回完信，在 Claude Code 輸入 "
                   "/zynkr-gm learn，我會讀你的回信照做。" % first)
    return out


def quick_nums(cards):
    return [n for c in cards if c["spec"]["group"] == "quick" for n in c["nums"]]


def footer(counts, ran_at, cards):
    qn = quick_nums(cards)
    planned, missed = counts.get("planned", 0), counts.get("not_checked", 0)
    acts = " ".join(words for c in cards for _, words in replies_of(c))
    promise = "；".join(x for x in (
        "改設定檔之前，我都會先給你看要改哪幾行" if REPLY["config"] in acts else "",
        "要改技能的項目會開一個 PR，等你說 merge" if REPLY["skill"] in acts else "") if x)
    return [x for x in (
        ("「照建議做」只處理「點一下就好」這一組（第 %s 項），其他卡片照各自的回覆。" % span(qn)) if qn else "",
        promise + "。" if promise else "",
        "這次檢查沒有改任何來源檔案，只在 GM 紀錄試算表記下這週的結果。" + (
            "之前接受過的 %d 項沒有再列出來。" % counts["accepted"] if counts.get("accepted") else ""),
        "讀到 %d/%d 項 · 跑於 %s UTC" % (planned - missed, planned, ran_at),
    ) if x]


def items_of(card):
    return [card["spec"]["item"](f) for f in card["findings"]]


# ── HTML ─────────────────────────────────────────────────────────────────────────────────────────
def _p(text, size="15px", color=INK, bottom=12, weight=None, family=None, extra=""):
    style = "margin:0 0 %dpx;font-size:%s;line-height:1.7;color:%s;" % (bottom, size, color)
    if weight:
        style += "font-weight:%s;" % weight
    if family:
        style += "font-family:%s;" % family
    return '<p style="%s%s">%s</p>' % (style, extra, text)


def _label(text):
    return ('<p style="margin:0 0 4px;font-family:%s;font-size:11px;letter-spacing:0.12em;color:%s;">%s</p>'
            % (F_MONO, SAGE_DEEP, esc(text)))


def _chip(text, fill=SAGE_SOFT, color=INK):
    return ('<span style="display:inline-block;margin:0 6px 6px 0;padding:3px 9px;border-radius:999px;background:%s;'
            'color:%s;font-family:%s;font-size:11.5px;line-height:1.4;">%s</span>' % (fill, color, F_MONO, esc(text)))


def _code(text):
    return ('<span style="font-family:%s;font-size:12.5px;background:%s;padding:1px 6px;border-radius:4px;">%s</span>'
            % (F_MONO, SAGE_SOFT, esc(text)))


def _table(inner, style=""):
    return ('<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%%" '
            'style="border-collapse:collapse;%s">%s</table>' % (style, inner))


def _list(lines, color=INK):
    lis = "".join('<li style="margin:0 0 4px;">%s</li>' % x for x in lines)
    return '<ul style="margin:0 0 12px;padding:0 0 0 18px;font-size:14px;line-height:1.65;color:%s;">%s</ul>' % (color, lis)


def card_html(card, flag):
    spec, fs = card["spec"], card["findings"]
    chips = _chip("先處理", fill=ORANGE, color=WHITE) if flag else ""
    if card["nums"]:
        chips += _chip("第 %s 項" % span(card["nums"]))
    chips += _chip("影響 %s" % LEVEL[spec["impact"]]) + _chip("把握 %s" % LEVEL[spec["sure"]])
    items = items_of(card)
    shown = [(_code(x) if spec.get("code_items") else esc(x)) for x in items[:SHOW]]
    if len(items) > SHOW:
        shown.append('<span style="color:%s;">還有 %d 項，在 learn 裡看全部</span>' % (MUTE, len(items) - SHOW))
    rec = _table('<tr><td style="background:%s;border-left:3px solid %s;padding:10px 14px;">%s%s</td></tr>'
                 % (PAPER, SAGE, _label("我的建議"), _p(esc(spec["rec"](fs)), bottom=0)), style="margin:0 0 14px;")
    replies = replies_of(card)
    reply_html = ""
    if replies:
        lines = [("%s：%s" % (esc(when), _code(words))) if when else _code(words) for when, words in replies]
        reply_html = _label("回信寫") + "".join(_p(x, size="14px", color=INK_MID, bottom=4) for x in lines)
    body = ('<div style="margin:0 0 8px;">%s</div>' % chips
            + _p(esc(spec["q"](fs)), size="16.5px", weight="600", bottom=12, family=F_DISPLAY)
            + rec
            + _label("涉及") + _list(shown)
            + _label("為什麼") + _list([esc(x.rstrip("。")) for x in spec["why"](fs)], color=INK_MID)
            + _label("如果不照建議") + _p(esc(spec["other"](fs)), size="14px", color=INK_MID, bottom=12)
            + reply_html)
    return _table('<tr><td style="background:%s;border:1px solid %s;border-radius:12px;padding:18px 20px;">%s</td></tr>'
                  % (RAISED, LINE, body), style="margin:0 0 14px;border-collapse:separate;")


# Gmail shows the first 102 KB or so of a message and folds the rest behind a link at its foot. A mail past
# CLIP says so at its top, so the cards past the fold are not missed.
CLIP = 100000
CLIPPED = "這封信很長，Gmail 可能只顯示前半段。看不到後面的卡片時，點信尾的連結看完整的信，或打開 /zynkr-gm learn。"


def render_html(week, ran_at, counts, cards, clipped=False):
    t = tally(cards)
    header = ('<tr><td style="padding:24px 28px 18px;border-bottom:1px solid %s;">' % LINE
              + _table('<tr><td align="left"><img src="%s" alt="Zynkr" height="26" style="display:block;border:0;height:26px;width:auto;"></td>'
                       '<td align="right" style="font-family:%s;font-size:11px;letter-spacing:0.12em;color:%s;">GM 知識檢查 · %s</td></tr>'
                       % (LOGO_URL, F_MONO, MUTE, esc(week)))
              + '</td></tr>')
    hero = ((_p(esc(CLIPPED), size="13px", color=INK_MID, bottom=14) if clipped else "")
            + _p(esc("%s · 跑於 %s UTC" % (week, ran_at)), size="11px", color=SAGE_DEEP, bottom=8, family=F_MONO, extra="letter-spacing:0.12em;")
            + _p(esc(headline(cards)), size="21px", weight="600", bottom=14, family=F_DISPLAY, extra="line-height:1.4;")
            + "".join(_p(esc(x), bottom=10) for x in intro(cards)))
    if sum(t.values()):
        cells = "".join(
            '<td width="25%%" style="padding:10px 6px;border:1px solid %s;text-align:center;">'
            '<div style="font-family:%s;font-size:22px;font-weight:600;color:%s;">%d</div>'
            '<div style="font-size:12px;color:%s;">%s</div></td>' % (LINE, F_DISPLAY, INK if t[g] else MUTE, t[g], MUTE, esc(name))
            for g, name, _ in GROUPS)
        hero += _table("<tr>%s</tr>" % cells, style="margin:8px 0 26px;table-layout:fixed;")
    body, flagged = "", False
    for g, name, lede in GROUPS:
        group_cards = [c for c in cards if c["spec"]["group"] == g]
        if not group_cards:
            continue
        body += (_p(esc(name), size="18px", weight="600", bottom=4, family=F_DISPLAY)
                 + _p(esc(lede), size="14px", color=MUTE, bottom=12))
        for c in group_cards:
            flag = g == "start" and not flagged
            flagged = flagged or flag
            body += card_html(c, flag)
        body += '<div style="height:12px;line-height:12px;">&nbsp;</div>'
    foot = "".join(_p(esc(x), size="13px", color=MUTE, bottom=6) for x in footer(counts, ran_at, cards))
    content = ('<tr><td style="padding:28px 28px 8px;font-family:%s;font-size:15px;line-height:1.7;color:%s;">%s%s'
               '<div style="border-top:1px solid %s;padding-top:14px;margin-top:4px;">%s</div></td></tr>'
               % (F_BODY, INK, hero, body, LINE, foot))
    inner = _table(header + content, style="width:100%%;max-width:600px;background:%s;" % PAPER)
    outer = ('<table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%%" bgcolor="%s" '
             'style="border-collapse:collapse;background:%s;"><tr><td align="center" style="padding:0;">%s</td></tr></table>'
             % (PAPER, PAPER, inner))
    pre = '<div style="display:none;max-height:0;overflow:hidden;">%s</div>' % esc((intro(cards) or [headline(cards)])[0])
    return '<div style="margin:0;padding:0;background:%s;">%s%s</div>' % (PAPER, pre, outer)


# ── text: the plain body, and what /zynkr-gm learn shows ─────────────────────────────────────────
def render_text(week, ran_at, counts, cards):
    out = ["GM 知識檢查 · %s · 跑於 %s UTC" % (week, ran_at), headline(cards), ""]
    lines = intro(cards)
    out += lines + [""] if lines else []
    for g, name, lede in GROUPS:
        group_cards = [c for c in cards if c["spec"]["group"] == g]
        if not group_cards:
            continue
        out += ["── %s ──" % name, lede, ""]
        for c in group_cards:
            spec, fs = c["spec"], c["findings"]
            head = ("第 %s 項｜" % span(c["nums"])) if c["nums"] else ""
            out.append("%s%s（影響 %s · 把握 %s）" % (head, spec["q"](fs), LEVEL[spec["impact"]], LEVEL[spec["sure"]]))
            out.append("我的建議：" + spec["rec"](fs))
            items = items_of(c)
            out += ["· " + x for x in items[:SHOW]]
            if len(items) > SHOW:
                out.append("· 還有 %d 項，在 learn 裡看全部" % (len(items) - SHOW))
            out.append("為什麼：" + "；".join(x.rstrip("。") for x in spec["why"](fs)) + "。")
            out.append("如果不照建議：" + spec["other"](fs))
            for when, words in replies_of(c):
                out.append("回信寫：%s%s" % ("%s → " % when if when else "", words))
            out.append("")
    out += footer(counts, ran_at, cards)
    return "\n".join(out).rstrip() + "\n"


def render(findings_doc, clip=CLIP):
    """findings.json as knowledge_check writes it → (subject, html, text)."""
    week, ran_at = findings_doc["week"], findings_doc["ran_at_utc"]
    counts = findings_doc.get("counts") or {}
    cards = build_cards(findings_doc.get("findings") or [], findings_doc.get("unverified") or [])
    html = render_html(week, ran_at, counts, cards)
    if len(html.encode("utf-8")) > clip:
        html = render_html(week, ran_at, counts, cards, clipped=True)
    return subject(week, cards), html, render_text(week, ran_at, counts, cards)


# ── selftest ─────────────────────────────────────────────────────────────────────────────────────
def selftest():
    fails, checks = [], [0]

    def ok(cond, what):
        checks[0] += 1
        if not cond:
            fails.append(what)

    def f(code, n, source, subject="", short=None, **d):
        return {"code": code, "n": n, "status": "drift", "source": source, "subject": subject, "short": short,
                "data": d, "text": "the check's own words for %s" % code}

    found = [f("TAB_MISSING", 1, "main_tracker", "Board", label="Tracker <2026>"),
             f("FOLDER_NEW", 2, "core_folder", "x1", short="Plan <next>", later=True),
             f("DATE_NEAR", 3, "period", "end", end="2026-12-31", days=31),
             f("SRC_TITLE", 4, "course_tracker", old="Old & name", new="New name"),
             f("CFG_KEY_UNKNOWN", 5, "config", "sources.leftover", short="sources.leftover"),
             f("NEW_KIND", 6, "config", "x"),
             dict(f("SRC_TITLE", 7, "eae_readme", old="gone-a7", new="gone-b7"), status="accepted")]
    doc = {"week": "2026-W31", "ran_at_utc": "2026-07-31 08:00", "counts": {"accepted": 4, "planned": 20, "not_checked": 1},
           "findings": found, "unverified": [{"call": "c9", "probe": "routine", "source": "routine", "why": "the read failed: 404 Not Found"}]}
    subj, html, text = render(doc)
    ok(subj == "[GM Knowledge Check] 2026-W31 · 2 件先看 · 3 件要你定 · 2 件照建議就好", "subject: %s" % subj)
    ok(html.count(ORANGE) == 1 and html.index(ORANGE) < html.index("專案追蹤表"), "one orange flag, on the first 先看這裡 card")
    ok("Plan &lt;next&gt;" in html and "Plan <next>" not in html and "Tracker &lt;2026&gt;" in html, "every value is escaped")
    ok("Old &amp; name → New name" in html, "a rename shows old → new")
    ok(all(x in html for x in ("改設定 1", "回信寫", "下一期才用：", "接受 2", "看 2", "接受 3", "改設定 4", "改設定 5", "看 6")), "each card names its replies")
    ok("第 7 項" not in html and "gone-a7" not in html, "an accepted finding is not shown")
    ok("routine 所在的 claude.ai 帳號" in html, "a routine read that failed says which login")
    ok("NEW_KIND" in html, "an unknown kind still gets a card, in the check's words")
    ok("沒有改任何來源檔案" in html and "只讀" not in html, "the footer does not claim the check writes nothing")
    groups = [c["spec"]["group"] for c in build_cards(doc["findings"], doc["unverified"])]
    ok(groups == sorted(groups, key=GROUP_ORDER.index), "groups run 先看這裡 → 只有你知道的事 → 你來拍板 → 點一下就好: %s" % groups)
    keys = [c["key"] for c in build_cards(doc["findings"], doc["unverified"])]
    ok(keys[:2] == ["TAB_MISSING", "UNVERIFIED"], "a high-impact card comes before the reads that failed: %s" % keys)
    ok(text.startswith("GM 知識檢查 · 2026-W31") and "回信寫：下一期才用 → 接受 2" in text and "第 4–5 項" in text, "the text cards: %s" % text[:600])
    ok("直接回這封信" in text and "例如「改設定 1」" in text and "/zynkr-gm learn，我會讀你的回信照做" in text, "the intro says to answer by replying, with the first card's words")
    ok([x["n"] for x in sorted(found[:6], key=sort_key)] == [1, 2, 3, 6, 4, 5], "sort_key orders findings as the mail shows them")
    ok(ask_of(found[3]) == {"group": "quick", "do": "config"} and ask_of(found[1]) == {"group": "facts", "do": "accept"}, "ask_of names the group and the recommended reply")
    sample = dict(end="2026-12-31", days=3, pin="P", old="a", new="b", key="period.blocks.x", label="L", lines=4, seen="2026-11-01")
    for name, spec in CARDS.items():
        ok(spec["group"] in GROUP_ORDER and spec["impact"] in LEVEL and spec["sure"] in LEVEL, "card %s is whole" % name)
        ok(spec["group"] != "quick" or spec["impact"] == "low", "a 點一下就好 card is 影響 低: %s" % name)
        ok(spec["group"] != "calls" or spec["impact"] != "low", "a 你來拍板 card is not 影響 低: %s" % name)
        d = dict(sample, later=name.endswith(":later"), where="skill" if name.endswith(":skill") else "config",
                 cause="source" if name.endswith(":source") else "date")
        if name == "BLOCK_CHANGED:new":
            d.pop("seen")
        fs = [f(name.split(":")[0], 1, "core_folder", "s", short="x", **d)]
        ok(variant(fs[0]) == name, "a finding reaches its card: %s (got %s)" % (name, variant(fs[0])))
        ok(spec["q"](fs).endswith("？"), "a card's question ends with a question mark: %s" % name)
        replies = spec["replies"](fs)
        ok(replies and all(a in REPLY for _, a in replies), "a card names its replies: %s" % name)
        ok(spec["group"] != "facts" or len(replies) == 2, "a 只有你知道的事 card gives one reply for each answer: %s" % name)
        ok(all(spec["item"](x) for x in fs), "a card's item line is not empty: %s" % name)
        ok(spec["group"] != "quick" or replies[0][1] != "look", "照建議做 can carry out a 點一下就好 card's recommendation: %s" % name)
    empty = render(dict(doc, findings=[], unverified=[]))
    ok(empty[0].endswith("沒有要處理的") and "直接回這封信" not in empty[2], "an empty run says so: %s" % empty[2][:200])
    # the real 2026-W50 run: one read failed (the routine, 404) and nothing else
    only = render(dict(doc, findings=[], counts={"accepted": 63, "planned": 56, "not_checked": 1}))
    ok(only[0] == "[GM Knowledge Check] 2026-W31 · 1 件先看" and "這週有 1 項沒讀到，其他都沒有變" in only[2], "a week where only a read failed says just that: %s" % only[2][:300])
    ok("直接回這封信" not in only[2] and "要你判斷" not in only[2], "a card with no reply asks for none: %s" % only[2][:300])
    # a reply to the mail, as Gmail sends it: the owner's lines, then the quoted mail with every card's own words
    reply = ("1. 接受 1–2\r\n2. 接受 3–5\r\n3. 改技能 6\r\n4. 接受 7\r\n5. 看 8\r\n6. 改設定 9–14\r\n7. 看 15\r\n8. 改設定 16\r\n\r\n"
             "On Mon, Dec 7, 2026 at 10:11 AM GM <gm@example.com> wrote:\r\n\r\n> 兩段並存：回 接受 1–2\r\n> 新的取代了舊的：回 改設定 1–2\r\n> 照建議做\r\n")
    answers, unclear, notes = parse_reply(reply)
    ok(answers == [("accept", "1–2"), ("accept", "3–5"), ("skill", "6"), ("accept", "7"), ("look", "8"), ("config", "9–14"), ("look", "15"), ("config", "16")]
       and not unclear and not notes, "a reply's own lines are read, and the quoted mail is not: %s %s %s" % (answers, unclear, notes))
    for attribution in ("GM <gm@example.com> 於 2026年12月7日 週一 上午10:11寫道：", "-----Original Message-----", "> 接受 1–2"):
        ok(parse_reply("照建議做\n" + attribution + "\n接受 1–2")[0] == [("follow", None)], "the quote starts at %r" % attribution)
    answers, unclear, notes = parse_reply("照建議做／接受 1-2、４ 看3\n我不接受 3\n謝謝，看起來不錯\n- 改設定 9 ~ 14 , 16")
    ok(answers == [("follow", None), ("accept", "1-2、4"), ("look", "3"), ("config", "9 ~ 14 , 16")], "full-width forms, separators and list marks: %s" % answers)
    ok(unclear == ["我不接受 3"] and notes == ["謝謝，看起來不錯"], "a reply word among other words is unclear; other lines are notes, as written: %s %s" % (unclear, notes))
    ok(parse_reply("6 改設定\n先不要改技能")[1] == ["6 改設定", "先不要改技能"], "a reply word with its number elsewhere, or none, is unclear")
    ok(parse_reply("看 8\nOn Mon, Dec 7, 2026 at 10:11 AM GM <\ngm@example.com> wrote:\n> 接受 1")[2] == [], "an attribution wrapped onto two lines is not a note")
    ok("· 週一的 routine：讀取失敗\n" in only[2] + "\n" and "週一的 routine · 週一的 routine" not in only[2], "a read is named once, with why: %s" % only[2])
    ok("其他的" not in only[2] and "routine 所在的 claude.ai 帳號" in only[2], "no word of other reads when there are none")
    ok("改設定檔之前" not in only[2] and "開一個 PR" not in only[2] and "讀到 55/56 項" in only[2], "the footer promises only what the replies can lead to, and counts reads: %s" % only[2][-300:])
    one_ask = render(dict(doc, findings=[f("DATE_NEAR", 1, "period", "end", end="2026-12-31", days=24)], unverified=[]))
    ok("這 1 件要你判斷，卡片上附了我的建議。" in one_ask[2] and "改設定檔之前" not in one_ask[2], "one item is not 「都」: %s" % one_ask[2][:300])
    ok("改設定檔之前，我都會先給你看要改哪幾行；要改技能的項目會開一個 PR，等你說 merge。" not in text and "改設定檔之前，我都會先給你看要改哪幾行。" in text,
       "a mail whose replies include a config edit and no skill change promises the first only")
    # review round 1: kinds with no card of their own keep their numbers together
    loose = [x["code"] for x in sorted([f("NEW_B", 1, "s1"), f("NEW_A", 2, "s2"), f("NEW_B", 3, "s3")], key=sort_key)]
    ok(loose == ["NEW_A", "NEW_B", "NEW_B"], "a kind with no card of its own is numbered in one run: %s" % loose)
    # a wrapped attribution is dropped only when it is one, and a line with reply words never is
    for wrapped in ("GM <gm@example.com> 於 2026年12月7日 週一\n上午10:11寫道：", "GM <gm@example.com>\n於 2026年12月7日 週一 上午10:11寫道："):
        ok(parse_reply("看 8\n" + wrapped + "\n> 接受 1") == ([("look", "8")], [], []), "a Chinese attribution wrapped onto two lines is not a note: %r" % wrapped)
    ok(parse_reply("On it: 看 3\nOn Mon, Dec 7, 2026 at 10:11 AM GM <gm@example.com> wrote:\n> 接受 1")[1] == ["On it: 看 3"], "a line with reply words before an attribution stays")
    ok(parse_reply("接受 2\nOn Monday 看 3\n> 接受 1")[1] == ["On Monday 看 3"], "the line before a quote mark stays, whatever it starts with")
    ok(parse_reply("接受 2\n謝謝\n\nOn Mon, Dec 7, 2026 at 10:11 AM GM <gm@example.com> wrote:\n> x")[2] == ["謝謝"], "a note before a whole attribution stays")
    ok(parse_reply("看 1\n---------- Forwarded message ---------\n接受 2")[0] == [("look", "1")], "a forwarded mail's text is not read")
    ok(own_words("Subject: Re: x\r\nFrom: GM <gm@example.com>\r\n\r\n--- BODY ---\r\n接受 1\r\n\r\n---\r\n") == ["接受 1"],
       "the headers above `--- BODY ---`, and a rule line, are not the owner's words")
    # the three shapes the mail tools return, as read on 7 Dec 2026
    thread = ("Thread ID: t1\nSubject: [GM Knowledge Check] 2026-W49 · 8 件要你定\nMessages: 2\n\n=== Message 1 ===\n"
              "From: GM <gm@example.com>\nDate: Mon, 7 Dec 2026 10:11:38 +0100\nMessage-ID: <a@x>\n\n"
              "[image: Zynkr] GM 知識檢查 · 2026-W49\r\n回 接受 1–2\r\n\n\n=== Message 2 ===\nFrom: GM <gm@example.com>\n"
              "Date: Mon, 7 Dec 2026 10:15:58 +0100\nMessage-ID: <b@x>\nIn-Reply-To: <a@x>\nReferences: <a@x>\n"
              "Subject: Re: [GM Knowledge Check] 2026-W49 · 8 件要你定\n\n1. 接受 1–2\r\n\r\n"
              "On Mon, Dec 7, 2026 at 10:11 AM GM <gm@example.com> wrote:\r\n\r\n> 回 接受 1–2\r\n")
    msgs = read_messages(thread)
    ok([m["headers"].get("subject") for m in msgs] == ["[GM Knowledge Check] 2026-W49 · 8 件要你定", "Re: [GM Knowledge Check] 2026-W49 · 8 件要你定"]
       and msgs[1]["headers"]["in-reply-to"] == "<a@x>" and parse_reply(msgs[1]["body"])[0] == [("accept", "1–2")],
       "a thread as get_gmail_thread_content returns it: %s" % msgs)
    one = ("Subject: Re: [GM Knowledge Check] 2026-W49 · 8 件要你定\nFrom: GM <gm@example.com>\nDate: Mon, 7 Dec 2026 10:15:58 +0100\n"
           "Message-ID: <b@x>\nIn-Reply-To: <a@x>\nReferences: <a@x>\nTo: GM <gm@example.com>\n\n--- BODY ---\n1. 接受 1–2\r\n")
    batch = ("Retrieved 2 messages:\n\nMessage ID: 19a\n" + one.replace("To: GM <gm@example.com>\n", "To: GM <gm@example.com>\nWeb Link: https://mail.google.com/mail/u/0/#all/19a\n")
             + "\n---\n\nMessage ID: 19b\nSubject: Re: [GM Knowledge Check] 2026-W49 · 8 件要你定\nFrom: Someone <someone@example.org>\n"
             "Date: Mon, 7 Dec 2026 11:00:00 +0100\nMessage-ID: <c@x>\nIn-Reply-To: <a@x>\nTo: GM <gm@example.com>\n"
             "Web Link: https://mail.google.com/mail/u/0/#all/19b\n\n--- BODY ---\n照建議做\r\n")
    msgs = read_messages(batch)
    ok(len(msgs) == 2 and msgs[0]["headers"]["message-id"] == "<b@x>" and msgs[1]["headers"]["from"] == "Someone <someone@example.org>"
       and own_words(msgs[0]["body"]) == ["1. 接受 1–2"], "a batch as get_gmail_messages_content_batch returns it: %s" % msgs)
    ok(read_messages("1. 接受 1–2\n") == [] and read_messages(one)[0]["headers"]["date"] == "Mon, 7 Dec 2026 10:15:58 +0100",
       "text in none of the tools' shapes holds no message")
    kept, skipped = owner_replies([thread, batch, one], "GM <gm@example.com>", "2026-W49")
    ok([(r["label"], r["answers"]) for r in kept] == [("2026-12-07 09:15 UTC", [("accept", "1–2")])], "the owner's reply, read once: %s" % kept)
    ok([w for _, w, _ in skipped] == ["not a reply: the check's own mail, or a new message", "not from the address the check mail went to"],
       "the check's own mail and someone else's message are left out: %s" % skipped)
    ok(owner_replies([one], "gm@example.com", "2026-W50")[1][0][1] == "answers the mail of 2026-W49", "a reply to another week's mail is left out")
    unmarked = one.replace("1. 接受 1–2", "GM 知識檢查 · 2026-W49 · 跑於 2026-12-04 08:00 UTC\r\n照建議做")
    ok(owner_replies([unmarked], "gm@example.com", "2026-W49")[1][0][1] == "the check's own mail, outside quote marks",
       "the check's own words outside quote marks are not a reply")
    ok(owner_replies([one.replace("Date: Mon, 7 Dec 2026 10:15:58 +0100\n", "")], "gm@example.com", "2026-W49")[1][0][2] is True,
       "a reply with no date is held, not read")
    # review round 2: the owner's notes before a whole attribution stay, whatever they start with
    whole_en = "On Mon, Dec 14, 2026 at 10:11 AM GM <gm@example.com> wrote:"
    for note, attribution in (("On 3: finance still reads the old tab until January", whole_en),
                              ("我 2026年12月 再寄到 a@example.com", "GM 於 2026年12月7日 週一 上午10:11寫道："),
                              ("On 3: finance still reads the old tab", "GM <gm@example.com> wrote:")):
        ok(parse_reply("接受 1–2\n%s\n\n%s\n> 接受 1" % (note, attribution)) == ([("accept", "1–2")], [], [note]),
           "a note above a whole attribution stays: %r over %r" % (note, attribution))
    ok(parse_reply("看 8\nOn Mon, Dec 7, 2026 at 10:11 AM GM\n<gm@example.com> wrote:\n> 接受 1") == ([("look", "8")], [], []),
       "an attribution wrapped before its address is still not a note")
    # the forms a keyboard gives the same answers
    for words, want in (("看：3", [("look", "3")]), ("照建議就好", [("follow", None)]), ("照建議做。", [("follow", None)]),
                        ("接受 3–4，看 1", [("accept", "3–4"), ("look", "1")]), ("接受 3〜4", [("accept", "3〜4")]),
                        ("改設定：5、6", [("config", "5、6")])):
        ok(parse_reply(words) == (want, [], []), "%s is read as %s: %s" % (words, want, parse_reply(words)))
    ok(parse_reply("1.\n接受 2") == ([("accept", "2")], [], []), "a list mark alone is nothing")
    # the owner's lines are printed as written: a name in a note is pasted from it
    ok(parse_reply("接受 1\n新分頁叫 ② 週會（新）")[2] == ["新分頁叫 ② 週會（新）"], "a note keeps the owner's own characters")
    ok(own_words("接受 1\n-- \nThe GM\n+1 555 0100") == ["接受 1"], "a signature is not the owner's answer")
    for words, want in (("但 4 先不要", {4}), ("On 3: finance still reads it", {3}), ("1–3 晚點回", {1, 2, 3}), ("第 12 項我再看", {12}),
                        ("Q4 和 H2 的事 2026-W49 10:30 12/31 1月 1.5 倍 3%", set()), ("新分頁叫 ② 週會", set())):
        ok(named_numbers(words) == want, "%r names %s: %s" % (words, want, named_numbers(words)))
    # a forward, a mail to someone else and a copy that does not show who it went to are not answers
    fwd = one.replace("Subject: Re: [GM", "Subject: Fwd: [GM")
    re_fwd = one.replace("Subject: Re: [GM", "Subject: Re: Fwd: [GM").replace("Message-ID: <b@x>", "Message-ID: <d@x>")
    to_other = one.replace("To: GM <gm@example.com>", "To: Mate <mate@example.org>").replace("Message-ID: <b@x>", "Message-ID: <e@x>")
    kept, skipped = owner_replies([fwd], "gm@example.com", "2026-W49")
    ok(not kept and skipped[0][1].startswith("a forward"), "a forward of the check mail is left out: %s" % skipped)
    kept, skipped = owner_replies([re_fwd, to_other], "gm@example.com", "2026-W49")
    ok(not kept and [w for _, w, _ in skipped] == ["a forward of the check mail, or a reply in a forwarded thread",
                                                  "sent to mate@example.org, not to the address the check mail went to"],
       "a reply in a forwarded thread and a mail to someone else are left out: %s" % skipped)
    kept, skipped = owner_replies([thread], "gm@example.com", "2026-W49")
    ok(not kept and skipped[1][1].startswith("its recipients are not shown"), "a thread view, which shows no recipients, is not read as an answer: %s" % skipped)
    ok(owner_replies([thread, one], "gm@example.com", "2026-W49")[0][0]["answers"] == [("accept", "1–2")],
       "of two copies of one message, the one with every header is read")
    # review round 2: the cards
    def cards_of(fs, unverified=()):
        return render(dict(doc, findings=fs, unverified=list(unverified)))
    _, h2, t2 = cards_of([f("TAB_MISSING", 1, "ledger", "Proposals", where="skill"), f("BLOCK_MISSING", 2, "onboarding_master", "常見過期路徑速查", where="skill"),
                          f("BLOCK_MISSING", 3, "vms_v2", "H2 2026 alignment", key="period.blocks.vms"), f("TAB_MISSING", 4, "main_tracker", "H2 items", where="config")])
    ok(all(x in t2 for x in ("回信寫：改技能 1", "回信寫：改技能 2", "回信寫：改設定 3", "回信寫：改設定 4")) and "所以要改技能" in t2,
       "a tab or a block the skill's own files name is a skill change; the config's, a config edit: %s" % t2)
    _, _, t2 = cards_of([], [{"probe": "tracker", "source": "main_tracker", "why": "the tab has more rows than `sources.main_tracker.max_rows`: raise it"},
                             {"probe": "atlas", "source": "atlas", "why": "Atlas cut the list short"},
                             {"probe": "doc", "source": "vms_v2", "why": "the read failed: 500 backend"}])
    ok("追蹤表 · 專案追蹤表：分頁比設定檔的 max_rows 長，只讀到前面" in t2 and "Atlas 技能清單：Atlas 只回了一部分清單" in t2 and "文件內容 · 策略文件：讀取失敗" in t2,
       "each read that failed says why: %s" % t2)
    ok("把 max_rows 調高" in t2 and "每週都會讀不到" in t2 and "其他的下週五會再讀一次" in t2 and "先不用做什麼" not in t2,
       "a read that fails every week until someone acts says what to do; the rest wait for Friday: %s" % t2)
    _, _, t2 = cards_of([f("CFG_PERIOD", 1, "config", "sources.main_tracker", cause="source"),
                         f("CFG_PERIOD", 2, "config", "period.blocks.vms", cause="space", value='"H2 2026 alignment\\u0020"')])
    ok("設成 none" in t2 and "前後多了空格" in t2 and "期末、季末算錯" not in t2 and 'period.blocks.vms："H2 2026 alignment\\u0020"' in t2,
       "a period finding is worded by what is wrong, and shows the value as written: %s" % t2)
    _, _, t2 = cards_of([f("TAB_MISSING", 1, "main_tracker", "H2  items", name='"H2\\u0020\\u0020items"', odd=True),
                         f("STATUS_UNKNOWN", 2, "main_tracker", "進行\u200b中", name='"進行\\u200b中"', odd=True, rows=1)])
    ok('專案追蹤表少了"H2\\u0020\\u0020items"（名字裡有看不出來的空白或符號' in t2 and '"進行\\u200b中"（名字裡' in t2,
       "a name that hides a character is spelled out, and says so: %s" % t2)
    _, _, t2 = cards_of([f("SRC_TYPE", 1, "vms_v2", **{"is": "sheet", "want": "doc"}), f("SRC_UNREADABLE", 2, "course_tracker", err="404 Requested entity was not found."),
                         f("ROUTINE_PROMPT", 3, "routine", changed=2, first=3, step="STEP 2", want=7, got=7)])
    ok("現在是試算表，設定檔寫的是文件" in t2 and "課程專案管控表：找不到檔案（404）" in t2 and "有 2 行不同，第一處在第 3 行，「STEP 2」那一段" in t2
       and "line(s)" not in t2 and "Requested entity" not in t2, "the cards say a kind, an error and a prompt's difference in 繁體中文: %s" % t2)
    _, _, t2 = cards_of([f("SEED_SKILL_GONE", 1, "atlas", "old-skill", short="old-skill"), f("TAB_NEW", 2, "ledger", "Notes", short="Notes")])
    ok("── 你來拍板 ──" in t2 and t2.index("old-skill") < t2.index("── 點一下就好 ──") and "「照建議做」只處理「點一下就好」這一組（第 2 項）" in t2,
       "a name Atlas does not list is a call, since checking it ends in a look: %s" % t2)
    _, _, t2 = cards_of([f("DATE_NEAR", 1, "period", "end", end="2027-12-31", days=0)])
    ok("還有 0 天" in t2 and "剩 0 天" in t2 and "?" not in t2.split("──")[2], "the period's last day counts 0 days: %s" % t2)
    ok(text.count("為什麼：") == len(build_cards(doc["findings"], doc["unverified"])), "every card in the text form says why")
    many = cards_of([f("FOLDER_NEW", n, "core_folder", "x%d" % n, short="file %d" % n) for n in range(1, 12)])
    ok("· 還有 3 項，在 learn 裡看全部" in many[2] and "還有 3 項，在 learn 裡看全部" in many[1], "the text and the HTML say where the rest are")
    ok("之前接受過的" not in cards_of([])[2].replace("之前接受過的 4 項", "") and "之前接受過的 0 項" not in render(dict(doc, counts={"planned": 3}))[2],
       "the footer counts accepted items only when there are some")
    ok("border-left:3px solid %s" % SAGE in html and "solid %s" % SAGE_DEEP not in html, "the recommendation's rule is Sage, not Sage Deep")
    two_pins = [f("BLOCK_NEWER", 1, "plan_docs", "2026-09-01 b", short="b", pin="Refresh A"), f("BLOCK_NEWER", 2, "plan_docs", "2026-09-02 a", short="a", pin="Refresh B"),
                f("BLOCK_NEWER", 3, "plan_docs", "2026-09-03 c", short="c", pin="Refresh A")]
    got = sorted(two_pins, key=sort_key)
    for n, x in enumerate(got, 1):
        x["n"] = n
    cs = [c for c in build_cards(got, []) if c["key"] == "BLOCK_NEWER"]
    ok([(c["spec"]["q"](c["findings"]).count("Refresh A"), c["nums"]) for c in cs] == [(1, [1, 2]), (0, [3])],
       "newer blocks under two pinned headings are two cards, each naming its own, with numbers that run together: %s" % [(c["nums"]) for c in cs])
    ok(card_spec(dict(f("NEW_FIX", 1, "config", "x"), **{"class": "fix"}))["group"] == "start", "a kind with no card that is to fix still goes first")
    # a long mail says so at its top
    long_html = render(doc, clip=1000)[1]
    ok(esc(CLIPPED) in long_html and long_html.index(esc(CLIPPED)) < long_html.index("跑於") and long_html.count(ORANGE) == 1 and esc(CLIPPED) not in html,
       "a mail past the clip line says so at its top, and only then")
    for msg in fails:
        print("FAIL", msg)
    if fails:
        print("check_mail.py selftest: %d of %d checks failed" % (len(fails), checks[0]))
        return 1
    print("check_mail.py selftest: all checks passed (%d)" % checks[0])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--findings")
    ap.add_argument("--html")
    ap.add_argument("--text")
    ap.add_argument("--subject", action="store_true", help="print the subject line")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.findings:
        ap.error("--findings is required")
    with open(a.findings, encoding="utf-8") as fh:
        subj, html, text = render(json.load(fh))
    if a.html:
        with open(a.html, "w", encoding="utf-8") as fh:
            fh.write(html)
    if a.text:
        with open(a.text, "w", encoding="utf-8") as fh:
            fh.write(text)
    if a.subject or not (a.html or a.text):
        print(subj)
    return 0


if __name__ == "__main__":
    sys.exit(main())
