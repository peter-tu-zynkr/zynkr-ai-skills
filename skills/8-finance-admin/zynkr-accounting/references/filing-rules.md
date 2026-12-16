# Filing rules

The FILE mode's contract: what kinds of accounting mail exist, where each one goes, how the invoice
register is written, and what a label or filter change looks like. Read it before proposing a batch.

Every Drive folder, sheet, label and sender below is a placeholder from the runtime substitution
table in `SKILL.md`. Never pass the literal `<...>` string to a tool.

---

## 1. The six kinds

Every mail (or local PDF) the sweep finds becomes exactly one of these. Classify by what the
document **is**, never by the label it already carries: the labels are one of the things this mode
checks, so they cannot also be the evidence.

| Kind | What it looks like | Where it goes | Label it should carry |
|---|---|---|---|
| `statement` | The bank's monthly statement mail (from `<your-bank-statement-sender>`), or a PDF Peter saved | `<your-finance-drive-folder-id>`, named as §3 says | `<your-finance-label>` |
| `invoice-in` | An invoice, foreign bill or 折讓單 **we received** (we are the buyer): an e-invoice notice (電子發票開立通知), a vendor's invoice PDF, a SaaS bill | `<period>/收到` (§2) + one register row (§4) | `<your-cost-invoice-label>` |
| `invoice-out` | An invoice **we issued** (we are the seller), mailed back to us as a copy | `<period>/開出` (§2) + one register row (§4) | leave as is, unless it carries `<your-cost-invoice-label>` (then propose removing it) |
| `accountant` | Mail from `<your-accountant-sender>`: a 帳務收費通知 (the bill, with the unfiled 申報書) or a 申報完成通知 (the filed 申報書, the fee receipt, any 繳款證明) | the filing's own folder under `<your-tax-filing-folder-id>` (§5) | `<your-finance-label>` |
| `finance-info` | Finance mail with nothing to file: an income notice (a settlement, a 撥款, a client's payment notice, a bank's 入款通知), a teammate's note that a filing job is done, a reminder, a notice with no document | nowhere | an income notice keeps `<your-income-label>`; anything else `<your-finance-label>` |
| `unknown` | Anything the rules above do not settle | nowhere — listed in the report, untouched | none proposed |

**Who is the buyer.** Read the invoice itself. The buyer's 統一編號 printed on it is
`<your-company-tax-id>` for `invoice-in`; the seller's is ours for `invoice-out`. An invoice that
names neither (a personal-card receipt with no company on it, a bill to another entity) is
`unknown`: say what it shows and let Peter rule. A foreign bill has no 統編; its bill-to block names
the company, and that is enough.

**Several documents in one mail.** Classify each attachment. A vendor mail that carries both an
`Invoice-<no>.pdf` and a `Receipt-<no>.pdf` (Stripe-issued bills do) is one `invoice-in`: file the
invoice, not the receipt (§3).

---

## 2. The invoice period folders

Invoices are kept by the two-month VAT period: 1+2 · 3+4 · 5+6 · 7+8 · 9+10 · 11+12.

- Under `<your-invoice-root-folder-id>`, one folder per period, named `YYYY M 月 & M 月發票`
  (e.g. `2026 11 月 & 12 月發票`).
- Each period folder holds two subfolders: `收到` (we bought) and `開出` (we sold).
- **The period is the date printed on the invoice**, never the mail's date or the filename's date.
  A bill dated the last day of a month often arrives, and is named, on the 1st of the next: it
  still belongs to the month it is dated. On a period boundary this moves it to another folder.
- A period folder that does not exist yet is created in the batch, **with both subfolders**. A
  period folder with only one subfolder gets the missing one in the batch too.

---

## 3. File names

- **`statement`:** `<bank> <YYYY-MM>.pdf`, with the bank's name spelled as the earlier files in
  the folder spell it, and the month the statement covers (its 對帳單期間), not the month it
  arrived. CLOSE's `raw_ref` cites the statement by this name.
- **`invoice-in` / `invoice-out`:** the attachment's original filename. The one exception is a
  vendor whose filename carries no date (a bare `Invoice-<no>.pdf` or `<no>.pdf`): rename it so
  the folder sorts. Follow the pattern the register's earlier rows use for that vendor (column K
  shows it); with none, `<Vendor>_<YYYYMMDD>_Invoice-<no>.pdf`. Either way the date in the name is
  the invoice's printed date, the same as column D (§4), even where the earlier names used the day
  the mail arrived. Use the vendor spelling the register already uses for that counterparty.
- **`accountant`:** every attachment under its original filename. The accountant names them by
  period and document; renaming breaks the match with their next mail.

---

## 4. The invoice register

`<your-invoice-register-sheet-id>`, tab `<your-invoice-register-tab>`: one row for every invoice
filed in a period folder, both directions. It is a teammate's working sheet, so it is written
gently.

| Col | Field | How to fill it |
|---|---|---|
| A | 期別 | The period, written `YYYY M 月 & M 月` (no 發票 suffix) |
| B | 收到/開出 | `收到` for `invoice-in`, `開出` for `invoice-out` |
| C | 類型 | `發票` (a Taiwan e-invoice or paper invoice) · `國外帳單` (a foreign bill) · `折讓單` |
| D | 日期 | `YYYY-MM-DD`, the date printed on the invoice, for every vendor: never the day the mail arrived. Some earlier rows date a monthly bill by its arrival day. Leave those rows as they are, and do not copy their dating into new rows |
| E | 發票號碼 | The invoice number exactly as printed (the dedupe key, §6) |
| F | 對方 | The counterparty, spelled as earlier rows spell it; a new one as its invoice names it |
| G | 對方統編 | The counterparty's 統編; blank for a foreign bill |
| H | 幣別 | `TWD`, `USD`, `EUR` … as billed |
| I | 含稅金額 | The tax-inclusive amount as a plain number; a 折讓單 is negative |
| J | 備註 | What it is, short (`手續費 · <活動名>`, `<plan name>`); add `補登` when it is a straggler from an earlier run |
| K | 檔案 | `=HYPERLINK("<the uploaded file's Drive view URL>","<its file name>")` |

**The write protocol.**

1. Read the register's last populated row **right before writing**, not at the start of the run:
   a teammate may have added rows since.
2. Append the batch's rows after it, values only, `USER_ENTERED` (so column K becomes a link).
   `USER_ENTERED` parses every cell, so write columns E and G as text, with a leading `'`: an
   invoice number or a 統編 that starts with 0, or looks like a date, would otherwise change and
   stop matching next run's dedupe. Never insert a row, sort, reformat, or touch a row above.
   Appended rows may land out of date order; that is accepted.
3. Read the new rows back with hyperlinks and check every link opens the file just uploaded.

---

## 5. The accountant's filings

The accountant sends two mails per bimonthly VAT filing, about a week apart:

1. **帳務收費通知** — the unfiled 申報書, the bill (請款單) and, when tax is due, the 繳款書.
2. **申報完成通知** — the filed 申報書, the fee receipt and, when tax was paid, a 繳款證明.

Both mails' attachments go into **one** folder per filing, under `<your-tax-filing-folder-id>`,
named by the ROC year: `<ROC year>年 <MM>-<MM>月 營業稅申報` (e.g. `115年 09-10月 營業稅申報`). The
annual income-tax filing has its own: `<ROC year>年度 營所稅結算申報`. ROC year = Gregorian − 1911,
taken from **the period being filed** (for 營所稅, the tax year), never the year the mail arrived:
the 11–12 filing's mails come in January and the 營所稅's in May of the next year.
Create the folder in the batch when the first mail of a filing arrives.

The 收費通知 is also a bill. Report its amount and due date as an open item. FILE does not pay it,
reply to it, or book it: the ledger rows for the fee (`operating-cost` / `accounting`) and any tax
(`misc` / `tax`) are CLOSE's, when the payment shows on the statement.

---

## 6. Already filed? — make a re-run safe

Before proposing anything, check each candidate against where it would go:

- **`invoice-in` / `invoice-out`:** a register row with the same 發票號碼 (column E) **and** the same
  counterparty (column F) → already filed. Two vendors can share a short number such as
  `Invoice-0001`, so the number alone is not enough. If the register has it but the period folder
  has no file, or the reverse, propose only the missing half and say which half was missing.
  Never find the file by the date in its name: earlier files may be named by the day the mail
  arrived (§3), and may sit in the period folder that day picked. When the register has the row,
  its column K link is the file: follow it, and call the file missing only when the link is dead.
  When the register has no row, look in the period folder and the one before it for that vendor's
  files: a name with the vendor's name and the same invoice number as a whole token (not `123`
  inside `1234`) is a match; a vendor file whose name carries no number is opened and its number
  compared before the invoice is called unfiled.
- **`statement`:** a file with exactly the name §3 gives (`<bank> <YYYY-MM>.pdf`) already in the
  statement folder → already filed. Another bank's statement for the same month is not.
- **`accountant`:** every attachment already in the filing's folder with the same size, under its
  own name or under that name with ` (已申報)` or ` (申報完成)` added before the extension →
  already filed. A file of the same name and another size, with no suffixed copy of the same size,
  is a different document (the filed 申報書 can share a name with the unfiled one): propose it with
  ` (已申報)` added before the extension, and say why.

Already-filed items are listed in the report as such and proposed nothing, except a missing label.

**Stragglers.** For every sender that bills on a cadence (one that appears in this run, or one on
the recurring list in the Atlas note CLOSE reads), look back one more period for its earlier mails.
A bill that never reached the register is proposed with `補登` in 備註. The first hand run of this
routine found two such bills from one vendor, a month and two weeks old.

---

## 7. Labels and filters

The finance labels are a tree under `<your-finance-label>`; `<your-cost-invoice-label>` and
`<your-income-label>` are two of its children. Read the live tree (`list_labels`) and the live
filters (`list_gmail_filters`) at the start of the run: they are the record of which sender gets
which label, and this skill keeps no copy of that list.

Four kinds of finding, each one line in the batch:

| Finding | What it looks like | What the batch proposes |
|---|---|---|
| **Missing label** | A candidate without the label its kind should carry | Add it |
| **Wrong label** | A document of one kind under another kind's label: an `invoice-in` (a bill we pay) labelled `<your-income-label>`. An income notice under the income label is right, never this finding | Remove the wrong one, add the right one |
| **No filter** | A finance sender whose mail is labelled by hand every time (two or more in the sweep, or all its past mail) | One new filter: `from:<sender>` → the label, plus `IMPORTANT` when the sibling finance filters add it. Then back-label: its past threads that lack the label, with the count |
| **Filter gives the wrong label** | A sender listed in a filter whose label is wrong for its kind | In one line: route the sender to the right label (a new `from:<sender>` filter, or a filter that already gives that label, replaced with the sender added), take it out of the wrong filter, then take the wrong label off its past threads and add the right one where missing, with the count. Without the first part its next mail would arrive with no finance label at all |

**A sender that sends more than one kind.** Before a filter finding moves a whole sender, read
that sender's past mail in the window and one period back. When it holds more than one kind (a
platform that sends both fee e-invoices and 撥款 notices), do not move the sender: propose a filter
narrowed by subject (`from:<sender> subject:<words only the misfiled kind uses>`) for the right
label, and back-label only the threads classified as that kind. The sender's other mail keeps its
label. The one exception is a sender Peter rules, in this run, sends one kind only (he says so
when he starts the run or in reply to the batch; this skill keeps no list of rulings): then the
line moves the whole sender as he ruled. If its mail in the window still holds another kind (an
`invoice-out` copy, an income notice), name those threads in the line and ask before moving it.

**How a filter is replaced.** Gmail cannot edit a filter in place. Create the new filter first,
with every other sender and action of the old one unchanged, read it back, and only then delete
the old one. A failure between the two steps leaves two filters, never none. When the sender being
removed is the filter's only criterion, there is nothing to recreate: once the sender's new filter
is in place and read back, delete the old one. Never create a filter with no criteria.

**A filter applies to new mail only.** That is why every filter line carries its back-label count.

**Never** propose archiving, deleting, trashing, marking spam, forwarding, or a filter that does
any of those. The routine only adds and removes finance labels, and marks read.

---

## 8. Mark read

The last line of every batch: mark read the mails this run finished with. A mail is finished when
every write proposed for it was applied and verified, or when it was already filed and needed
nothing. Only mails still unread go on the line; with none, the line says so. A mail left open
(a locked PDF, an `unknown`, a write that failed) stays unread, so the inbox still shows it.

---

## 9. Tool notes that have bitten

- **One Gmail connector may hide automated mail.** A search that returns nothing for a vendor's
  billing address, sometimes with a notice about hidden mail, is not proof the mail is missing.
  Retry with the other Gmail connector before saying so.
- **The Drive upload may read only one staging folder.** Copy the file there, upload, check the
  uploaded size equals the source's, then delete the staging copy. Never delete Peter's original.
- **A bank statement PDF is often password-locked.** Ask Peter to save an unlocked copy and say
  where. Never ask for the password, and never try one. Before uploading, check the copy opens
  without one and that its 對帳單期間 is the month you think it is.
- **Not every Gmail tool reads labels the same way.** One connector's search may match nothing
  for a label's display name, and its message metadata may leave out the labels. Search by
  sender, and read labels with a tool that returns each message's label ids.
- **A label change that reports success may not show on an immediate re-read.** Search again
  with a tool that returns label ids to confirm, rather than reading the thread's label list once.
