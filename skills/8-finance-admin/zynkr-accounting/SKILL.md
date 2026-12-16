---
name: zynkr-accounting
sheetId: "8.01"
description: >-
  The monthly financial close for the Zynkr Finance Ledger — reconciles one month's bank
  statement against Gmail receipts, appends the rows that are missing, files the statement, and
  mails a performance report (CLOSE). It also files the month's accounting mail (FILE): bank
  statements, invoices received or issued, and the accountant's VAT notices go to their Drive
  folders, each invoice gets an invoice-register row, and the finance labels and filters are put
  right. CLOSE reads every statement line as the spine of the month and proves the month complete
  with a balance identity that holds to the dollar before anything is written. Every write is
  proposed as one batch and applied only on a single confirmation; the only mail it sends is
  CLOSE's report to Peter. Trigger EAGERLY on "/zynkr-accounting", "月結", "對帳", "銀行對帳",
  "close the month", "月度財務結算", "幫我對帳", "reconcile the statement", "把八月的帳結一結",
  "銀行對帳單來了", "monthly close", "對一下上個月的帳", "帳務歸檔", "發票歸檔", "幫我歸檔會計信",
  "file the accounting mail", "govern this invoice", or whenever Peter hands over a bank 對帳單
  PDF or an accounting mail with no further direction. BOUNDARY — do NOT hijack: /zynkr-gm (the
  GM brief; it reads runway, it keeps no books), /planning-tracker-sync, /project-client-status,
  and the CRM's 報價單 and 請款單 (sales work). Ledger rows go to the Transactions tab only, only
  in CLOSE; it never touches the Financial Model tab.
category: finance-admin
project: zynkr-accounting
platform: claude
status: WIP
visibility: public
author: Peter Tu
input: "CLOSE: a month (YYYY-MM) and its bank statement PDF (local, Drive or a Gmail attachment). FILE: a month, or the finance mails Peter names."
process: "CLOSE: statement as spine → Gmail sweep → ledger diff → balance identity gate → one append batch → append, fill down, file, report. FILE: sweep finance mail → classify → check what is filed → one batch → apply → verify."
output: "CLOSE: ledger rows, the filed statement, an HTML report. FILE: files in their Drive folders, invoice-register rows, fixed finance labels and filters, what is open."
synergy: [zynkr-gm, admin-governance]
handoff: []
house-style: bound

---

# zynkr-accounting

This skill has a `references/` directory, so the marketplace one-file `curl` install is not enough
for it — the reference files carry the ledger schema, the reconciliation rules and the filing
rules, and the skill cannot run without them. Install it with the skills CLI instead:

```bash
npx skills add https://github.com/peter-tu-zynkr/zynkr-ai-skills --skill zynkr-accounting
```

## What this is

Once a month the bank statement arrives by mail. This skill turns it into bookkeeping: it reads
every line on the statement, finds the paperwork for those lines in Gmail, works out what the
ledger is already carrying, and appends only the difference. Then it files the PDF, writes a
performance report and mails it.

The statement is the **spine**, not one source among several. Several kinds of row exist *only*
there — 分潤 receipts, inbound 匯費, card settlements — and generate no email at all. A sweep that
starts from Gmail silently misses them. So the flow is always statement first, mail second.

The month is only closed when a balance identity holds to the dollar. That gate is the point of
the skill; everything before it is gathering, everything after it is reporting.

## Two modes

| Mode | When | What it writes |
|---|---|---|
| **CLOSE** (Steps 0–8) | Peter hands over a statement and wants the month closed: 「月結」, 「對帳」, "close the month" | Ledger rows in `Transactions`, the statement PDF, the report mail |
| **FILE** (Steps F0–F6) | Accounting mail has piled up and Peter wants it put away: 「帳務歸檔」, 「發票歸檔」, "file the accounting mail", "govern this invoice", or he names a few finance mails | Files in the finance Drive folders, invoice-register rows, finance labels and filters, read state. **No ledger row** |

When Peter hands over only a statement PDF, or says only 「對帳單來了」, ask which he wants: filing
it is FILE, closing the month on it is CLOSE. FILE usually comes first in a month, since it files
the statement CLOSE needs; at the end of a FILE run that filed a statement, offer CLOSE for that
month. Neither mode ever sends, replies to or forwards mail (CLOSE's report goes only to
`<your-google-workspace-account>`).

## Before you start

Read the reference files for the mode — they are the contract, and the failure modes in them are
ones that have actually bitten:

- `references/ledger-contract.md` (CLOSE) — the 16-column schema, how the derived tabs are wired,
  the append protocol, and what breaks the spreadsheet.
- `references/reconciliation-rules.md` (CLOSE) — the balance identity, the NT$15 fee rules,
  bundled transfers, and the vendor → product-line map.
- `references/filing-rules.md` (FILE) — the six kinds of accounting mail, the invoice period
  folders, file names, the invoice register, the accountant's filings, and how labels and filters
  are corrected.

Resolve these placeholders from the runtime substitution table before calling any tool:

| Placeholder | What it is | Mode |
|---|---|---|
| `<your-google-workspace-account>` | The Workspace account every Google call runs as | both |
| `<your-finance-ledger-sheet-id>` | The Zynkr Finance Ledger spreadsheet | CLOSE |
| `<your-finance-drive-folder-id>` | The Drive folder the statements are filed into | both |
| `<your-invoice-root-folder-id>` | The Drive folder holding one folder per two-month invoice period | FILE |
| `<your-invoice-register-sheet-id>` | The invoice register spreadsheet, one row per filed invoice | FILE |
| `<your-invoice-register-tab>` | The register's tab name | FILE |
| `<your-tax-filing-folder-id>` | The Drive folder holding one folder per tax filing | FILE |
| `<your-finance-label>` | The parent Gmail label for finance mail | FILE |
| `<your-cost-invoice-label>` | Its child label for invoices we receive | FILE |
| `<your-income-label>` | Its child label for income notices | FILE |
| `<your-bank-statement-sender>` | The address the bank mails statements from | FILE |
| `<your-accountant-sender>` | The address the accountant's office mails from | FILE |
| `<your-company-tax-id>` | The company's 統一編號, printed as buyer on invoices we receive | FILE |

A FILE placeholder with no value in the table stops FILE before the sweep: name the missing ones
and ask, rather than guessing a folder or a label.

## Step 0 — Anchor the month, then preflight

Establish the month (`YYYY-MM`) from what Peter said, or from the statement's 對帳單期間 header.
State it back before doing anything else — a close run against the wrong month is worse than no
close.

Then check three things and report them together:

1. **The ledger tail.** Read the `Transactions` tab and find the last populated row. Monthly
   Summary's `SUMPRODUCT` is hard-capped at **row 200** — if this close would cross it, say so
   now and extend the formulas first. Do not append past a cap that silently stops summing.
2. **Whether the month is already closed.** If rows already exist with `raw_ref` naming this
   month's statement, this is a re-run. Reconcile as normal but expect the diff to be empty, and
   never append a duplicate — ids are UUIDs, so the sheet will not stop you.
3. **The statement is readable.** `pdftotext -layout <pdf>` is the reliable path; the layout flag
   is what keeps the 支出 / 收入 / 餘額 columns apart.

## Step 1 — Read the statement as the spine

Extract the 當月交易明細 table into an ordered list: date, 摘要, 支出, 收入, 餘額. Capture the
opening 承轉結餘 and the closing balance — the identity in Step 4 needs both.

Ignore everything else in the PDF. The statement is three pages of regulatory boilerplate
wrapped around one small table; the 資產持有明細 block and the 訊息公告 numbered list carry nothing
to book.

Every line becomes a **bank line** with a status you will fill in during Step 4: `matched`,
`missing`, `split`, or `unexplained`.

## Step 2 — Sweep Gmail for the month

Search the Finance label and the month's date range for the paperwork behind those bank lines,
and for costs that never touch this account at all:

- Invoices and receipts — SaaS vendors, venue, 講師費, 記帳士, 國稅局
- Remittance and settlement notices — ACCUPASS 撥款, card settlements, client payments
- Transfer confirmations from the bank itself, which usually name the payee the statement 摘要
  only abbreviates

Two things worth knowing. Personal-card charges (`source: personal`) will appear in mail but
**never** on this statement — they belong in the ledger and must be excluded from the balance
identity. And a bank line's 摘要 is often too terse to attribute on its own; the matching email is
usually what names the counterparty.

## Step 3 — Consolidate the month

Build the candidate row set from three streams:

1. **Bank lines** from Step 1 — every one becomes at least one ledger row.
2. **Personal-card costs** from Step 2 — `source: personal`, `reimbursement_status: pending`.
3. **Email-only costs** that settle off this account.

Then diff the whole set against what the ledger already holds for the month. Match on amount and
date first, counterparty second. What survives the diff is the append batch.

Run the recurring-vendor completeness check here — the monthly subscriptions are known, and a
missing month is nearly always an oversight rather than a real gap. The list is team data in Atlas
(`get_knowledge`, key `zynkr-accounting.vendors-and-recurring`); `references/reconciliation-rules.md`
§5–§6 says how to read it and what to do when Atlas cannot be reached.

## Step 4 — Reconcile, and make the gate hold

This is the step the skill exists for. The identity:

```
opening balance + Σ(all ledger rows for the month where source ≠ personal) = closing balance
```

Compute it. If it holds to the dollar, the month is complete and you may proceed.

If it does not, the difference is a **finding**, and findings are the most valuable thing this
skill produces. Do not paper over one. Resolve each into exactly one of:

- **A missing row** — on the statement, absent from the ledger. Append it.
- **A split** — one bank line that is two or more ledger rows. A salary transfer carrying an
  expense reimbursement is the common case, and the 摘要 usually hints at it.
- **A fee** — almost always NT$15. See the reference; the direction matters.
- **A ledger row that never hit the bank** — booked as if paid from this account but absent from
  the statement. This is a real error: either the payment method is wrong, or it settles next
  month. **Do not silently re-date it.** Report it and let Peter rule.

Show the arithmetic. State the identity, the two balances, the sum, and the residual — and show
that the findings close the residual exactly. A gate you cannot show the working for is not a gate.

## Step 5 — Append to the ledger

Propose the whole batch first — every row, in full, as a table — and apply it **only** on a single
confirmation from Peter. This is a financial record; a wrong append needs a correcting entry, not
an undo.

Where attribution is genuinely uncertain, the house convention is to **book it with a `⚠` note in
the `notes` column rather than block on it**. Say plainly in the proposal which rows carry a ⚠ and
what would settle them.

Then follow the append protocol in `references/ledger-contract.md` exactly. It is append-only to
`Transactions`, and there is a fill-down step afterwards that is easy to forget and silently
corrupts the derived tabs when you do.

## Step 6 — File the statement

If `<bank> <YYYY-MM>.pdf` is already in `<your-finance-drive-folder-id>` (a FILE run filed it),
compare it with the PDF you reconciled: the same size and the same 對帳單期間 means it is the same
statement, so do not upload it again; say it was already filed and go on. If they differ, stop
this step and ask Peter which copy is the record. Otherwise upload the PDF there, named
`<bank> <YYYY-MM>.pdf` (the bank's name as the earlier files in the folder spell it) so the folder
sorts chronologically. Keep the name stable — the ledger's `raw_ref` column cites the statement by
month, and that citation is the audit trail back from a row to its evidence.

Confirm the upload landed before moving on, and do not delete the local copy.

## Step 7 — Build the report

Compose the monthly performance report from `references/report-template.md`. It leads with the
close result — held or did not hold — because that is what tells Peter whether to trust the rest
of the numbers.

Every figure must be one you computed in this run and can point at a source for. Operating revenue
is **not** the ledger's `總收入` line; the reference explains what that line sweeps in and how to
state revenue honestly.

## Step 8 — Send

Send the report as HTML to `<your-google-workspace-account>`, subject
`【月結】<YYYY-MM> 財務結算 — <held | N findings>`.

Then report back in the conversation: rows appended, the identity result, anything still open, and
the ledger's remaining headroom to row 200.

## FILE — the monthly accounting-mail filing

FILE puts the month's accounting paperwork where the team keeps it. It writes no ledger row and
reads no ledger: what it files is the evidence CLOSE later books from. Read
`references/filing-rules.md` first; every rule below points into it.

### Step F0 — Anchor the window, then preflight

The window is the month Peter names, or the mails he names. With neither, it is the last 45 days,
so a straggler from the month before is still caught. State the window back.

Then read, and report together:

1. **The label tree and the filters** (`list_labels`, `list_gmail_filters`). They are the live
   record of which sender gets which finance label (filing-rules §7).
2. **The invoice register's last row**, and the period folders that exist for the window
   (filing-rules §2, §4).
3. **The statement folder's files** and the tax-filing folders for the window (§3, §5).

### Step F1 — Sweep

Search the window for:

- everything under `<your-finance-label>` and its children, read or unread;
- mail from every sender a finance filter names, in case a filter missed it (filing-rules §9: if one
  Gmail connector returns nothing for a billing address, retry with the other);
- mail from `<your-bank-statement-sender>` and `<your-accountant-sender>`;
- e-invoice notices (電子發票開立通知) and mail with an invoice or bill attached, whatever the label;
- any local PDF Peter pointed at (a statement he saved, a bill he downloaded).

Unread is a hint, not the test: a mail can be read and still unfiled.

### Step F2 — Classify, and check what is already filed

Give every item one of the six kinds (filing-rules §1), from the document itself. Then check each
against where it would go (§6): already filed, half filed, or not filed. Look one period back for
the senders that bill on a cadence (§6, stragglers).

Open every attachment you propose to file: the invoice's printed date picks the period and the
register's 日期 (never the day the mail arrived, whatever earlier rows did), its buyer and seller
pick 收到 or 開出, and a statement's 對帳單期間 picks its month. A locked PDF stops that item, not
the run: ask Peter for an unlocked copy (§9) and carry on with the rest.

### Step F3 — Propose one batch

Show every write in one list, grouped, in full, and apply it **only** on a single confirmation:

```
我打算做這些（一次確認全部，可以說「除了 L2 都做」）：

上傳到 Drive
  U1  <檔名> → <資料夾路徑>                       （<kind>，<依據：發票日期／對帳單期間>）
  U2  新資料夾 <YYYY M 月 & M 月發票>／收到、開出   （這一期還沒有資料夾）
發票總表（從第 <n+1> 列開始，第 <n> 列是目前最後一列）
  R1  <期別> · <收到/開出> · <類型> · <日期> · <號碼> · <對方> · <統編> · <幣別> · <金額> · <備註> · <檔名>
信件標籤
  L1  <主旨> — 加上 <label>
  L2  <主旨> — 拿掉 <wrong label>，加上 <label>
篩選器
  F1  新增：from:<sender> → <label>, IMPORTANT；補標過去 <N> 封
  F2  改寫：<sender> 改由 <filter> 標 <label>，從 <wrong filter> 拿掉（先建新的、確認後刪舊的）；過去 <N> 封拿掉 <wrong label>、補上 <label>
標為已讀（最後做，只做全部完成的信）
  M1  <N> 封：<主旨列表>

已經歸檔、不用動：<list>
還沒辦法處理：<item> — <why, and what would settle it>
```

Every line carries its reason. Filter lines and back-labelling are never folded into another line,
so Peter can drop one and keep the rest. Nothing outside the list is written, and a write the
confirmation did not cover waits for the next run.

### Step F4 — Apply, in this order

1. **Folders, then uploads.** Create any missing period or filing folder, upload each file, and
   check each uploaded size equals the source's (filing-rules §9).
2. **Register rows.** Re-read the last row, append, read back with hyperlinks (§4).
3. **Labels.** Add and remove per the batch.
4. **Filters.** For a replacement, create the new filter, read it back, then delete the old one;
   a sender moved off a wrong filter gets its right filter first (§7). Then back-label.
5. **Verify.** Re-read the folders, the new register rows, and search by label for the labelled
   mail.
6. **Mark read**, last, and only the mails whose every write verified (§8).

If a step fails, stop that item, finish the others, and report what did and did not land. Never
retry a failed write by another route without saying so.

### Step F5 — Report back

In the conversation, in 繁體中文: what was filed and where (with links), the register rows added,
the label and filter changes with their counts, what was already filed, and what is still open,
each with what would settle it (a locked statement waiting for an unlocked copy, an `unknown`, a
帳務收費通知 with its amount and due date). If a statement was filed, offer CLOSE for its month.

### Step F6 — What FILE does not do

- Book anything in the Finance Ledger: that is CLOSE.
- Create, edit or send a 報價單 or 請款單 in the CRM, or draft a client mail: that is sales work.
- Pay a bill, reply to the accountant, or forward anything.
- Archive, delete or trash mail, or create a filter that would.

## Failure modes worth naming

- **Writing into the Financial Model tab.** Every month column there is a spilled array formula.
  Writing a value into one blocks the spill and turns the row into `#REF!`. This skill never
  writes to that tab; it updates automatically from `Transactions`.
- **Forgetting the derived-tab fill-down.** The `Income` and `Costs` tabs re-sort on every append,
  so a back-dated row pushes the last row past the hand-filled lookup column and leaves it with a
  blank TWD amount. The totals then quietly disagree.
- **Closing on the ledger alone.** If you never open the statement you will miss every row that
  has no email behind it, and the identity will look fine because you never computed it.
- **Treating a residual as rounding.** It is not rounding. This ledger ties to the dollar.
- **Filing by the label a mail already has (FILE).** The labels are one of the things FILE checks.
  An invoice we paid once sat under the income label because its sender shared a filter with
  income notices; only reading the invoice showed it.
- **Filing by the mail's date (FILE).** The invoice's printed date picks the period and fills the
  register's 日期, for every vendor. A bill dated the last day of a month and mailed on the 1st
  belongs to the earlier month. Earlier rows dated by arrival day stay as they are; new rows do not
  copy them.
- **Calling a bill missing after one search (FILE).** One Gmail connector hides some automated
  mail. Retry with the other before saying a vendor sent nothing.

## House style

Writing style is **not owned by this file**. The house voice lives in two Google Docs under
`[@] 寫作指南` (`12DBdFz3SK22ie9im_ThFMI7IBRXsTZsV`), read at runtime:

- 《[2.0] Zynkr 通用風格指南 House Voice》 `10bOIQwRm9Pxwgct4hlwCwK_B4Pipai1HqBPZKzyRHSE` —
  the universal core, plus the addendum for this surface
- 《[3.2] 禁用詞清單 Forbidden Words》 `1N5sHLP4qzmmhpCGsi6KElxi1z0MFe4QZ0Q_35T10Uyg`

Read both before producing client- or reader-facing text, and scan the draft against 《[3.2]》
before handing it over. If Drive is unreachable, say so in the output rather than proceeding
unchecked. Never re-implement either list inside this file.
