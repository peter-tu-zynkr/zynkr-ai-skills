---
name: sales-inbound
description: >-
  Turn this week's inbound sales mail into tracked work and first replies. It
  owns two inboxes: every inquiry the website's forms send (consulting, team
  training, Zynkr CRM, "not sure yet"; the emails from website@zynkr.ai titled
  "New discovery call inquiry") and the [2.1] Inbound Sales Gmail
  label. For each real lead it creates a CRM deal in Supabase and drafts the
  first reply as a Gmail draft (never sent); the client folder and kickoff doc
  come later, from /project-init at qualified. Use this skill whenever someone runs
  /sales-inbound or says things like "process this week's consult inbounds",
  "處理本週顧問諮詢", "有沒有新的顧問諮詢", "官網有沒有新的詢問", "check for new consulting leads",
  "turn the discovery-call inquiries into deals", "intake the consult requests",
  "回覆 inbound sales", "清 sales inbox", "處理詢價信", or otherwise asks to triage /
  log website inquiries or inbound sales mail — even if they don't
  name the CRM or the exact phrase. It is also the skill a
  scheduled weekly sales-inbound run should invoke. The Support label and the
  support page's form belong to /zynkr-support; one pasted signal belongs to
  /sales-outbound.
category: sales-consultant
project: sales-inbound
platform: claude
status: Done
visibility: public
author: Peter Tu
sheetId: "2.04"
input: "Inbound sales mail: every website@zynkr.ai discovery-call inquiry (any form but the support page's) and the [2.1] Inbound Sales label"
process: "Sweep both inboxes → leave out what anyone already answered → filter real leads → pick-up gate (an open deal on the email, any owner, stops it) → a CRM deal owned by the inbox owner → /sales-research brief → first-reply draft (never sent) → report"
output: "Per new lead: a CRM deal owned by the inbox owner and a first-reply Gmail draft; a lead with an open deal reported with its owner; service questions and proposals listed"
synergy:
  - "sales-outbound"
  - "zynkr-support"
  - "sales-research"
reads:
  - "kb"
  - "sales.crm-data-standards"
  - "company.sales-pipeline-rules"
  - "company.crm-tag-rules"
  - "company.contact-email"
house-style: bound

---

# Sales Inbound

```bash
npx skills add https://github.com/peter-tu-zynkr/zynkr-ai-skills --skill sales-inbound
```

Zynkr gets inbound sales mail two ways: inquiries through the forms on the Zynkr
website, and mail that lands under the `[2.1] Inbound Sales` Gmail
label. This skill clears both once a week: it reads the week's mail, and for every
genuine lead it lays down what the sales motion needs — a **CRM deal** the team can
track and a **first-reply draft** so the lead hears back.

The client folder and its kickoff doc are not this skill's. A lead is not a project
yet: `/project-init` opens the numbered folder, the kickoff documents and the deal's
`專案資料夾：` line once the deal reaches **qualified**, after the discovery call.

It runs **fully autonomously**: parse → filter → create → research → draft → report. No mid-run
confirmation. The sales DRI (業務 DRI) runs it once a week, by hand or on a schedule of
their own, and comes back to a finished pipeline. Because it writes real CRM records and Gmail drafts,
the safety comes from being *idempotent* — it skips tests and skips any lead whose
email already has an open deal, under any owner, so re-running the same week never creates
duplicates and never takes a client a teammate is already working. A reply
is only ever a draft: the person who ran it reads it and sends it.

## Configuration

A first reply may state a price or scope only from a **知識庫** this skill does not ship.

1. **Why it is withheld:** the cards are the company's own — its prices, policies and past
   answers — and they change every week, so a copy in this file would be out of date the day it
   shipped.
2. **The configure slot:** the `zynkr-atlas` MCP server, connected with an Atlas token of your
   workspace, and that workspace's published collection `kb`.
3. **What the 知識庫 must contain:** a published collection keyed `kb`; under it, one collection
   per section (`kb.<slug>`); in the sections, `fact` notes for the canonical prices and policies
   and `reference` notes (one per resolved question) that cite the facts they rest on.
4. **The Zynkr default:** the `kb` collection of Zynkr's own Atlas workspace. There is nothing to
   fill in: a token of that workspace is the whole setup.
5. **Not found:** if Atlas cannot be reached, the token reads no `kb` collection, or the walk in
   step 5 cannot finish, the run still logs every lead and drafts every reply, but each price or
   scope answer becomes a holding line with a `[[NEEDS PETER]]` block, and the report says why.
   Never fall back to another knowledge base, the Drive copy or memory.
6. **Loaded at run time:** the skill reads it on every run; nothing from it is copied into this
   file.

## One owner per inbox

Each inbox has exactly one owner, so a lead never gets two drafts:

- **This skill** owns every website form titled `New discovery call inquiry`, whatever
  interest it names, and every other thread under `[2] Sales & consultant/[2.1] Inbound Sales`: it
  logs the lead and drafts the first reply.
- **/zynkr-support** owns `[3] Operation/[3.8] Support` and the support page's form, titled
  `New support inquiry`, wherever it turns up. It also answers the service questions this skill hands
  over (below). Anything else of this skill's it only lists, and drafts nothing on it.
- **/sales-outbound** takes one signal someone pastes by hand (a DM, a card, a form
  row). This skill is the weekly sweep.

## The inbound email shape

Every real inquiry is plain text from `website@zynkr.ai` and looks like this:

```
Subject: New discovery call inquiry from Jane
From:    website@zynkr.ai

New discovery call inquiry

Name: Jane
Email: inquirer@example.com
Phone: —
Company: 轉職計劃中
Interest: AI 顧問服務
Source page: consult

Brief context:
我希望透過諮詢...
```

The signal that a form is this skill's is its **title**: `New discovery call inquiry from
<name>`. The website gives that title to every form except the support page's, which
arrives as `New support inquiry from <name>`.

**Never tell forms apart by the `Interest:` line.** Each page offers its own options, they change
when the site does, and a browser that translates the page sends the translated words. Read the line
to learn what they want, never to decide whether the mail is yours.

The seven fields you parse are `Name`, `Email`, `Phone`, `Company`, `Interest`, `Source page`
(`/` is the home page) and the free text under `Brief context:`. A field they left empty arrives as
`—`: treat it as blank, like a `Company` of 無 or N/A. (`Company` is often a real org, but
sometimes a personal phrase like "轉職計劃中" — that's fine, carry it through as-is.)

**Inbound Sales threads** are real conversations, not form notifications: the lead
is the sender. Take `Name` and `Email` from the `From:` line, `Company` from the
signature or the email domain (none for a free-mail address), and the context from
the latest message they sent. A website form that also carries the label is still a form: read
the lead from its body, and count it once, as a website inquiry.

**Not every mail is a lead, in either inbox.** Sort each one by what they ask for, never by who they
are: a client asking about something new is a lead.

- **A lead** — someone asking about Zynkr's services or products, a price, a demo or a call. Log
  it and draft the reply (steps 3–5).
- **A service question** — help with something they already have: a login, a class they joined, a
  receipt. No deal and no draft: list it in the report. Whoever ran the sweep hands it over by forwarding it to
  the company's support address (ask for the address if you don't know it, never guess). A runner who also runs
  /zynkr-support on this same mailbox gives the thread the Support label instead: a label shows only in the mailbox
  it is set in. /zynkr-support picks it up from there.
- **One for Peter** — a 講座提案, 合作邀請 or introduction, or a request for a one-to-one career
  session (a CV, an interview, a job change). What the message asks for decides this, not a `Company` like
  轉職計劃中. No deal and no draft: list it in the report for Peter, who decides how to take it up. A runner who
  is not Peter forwards Peter that part of the report.
- **Not a prospect** — a vendor pitch, a newsletter, an automated mail. Skip it and
  say so in the report.

## Fixed facts (don't re-derive these)

- **Google account** for all Gmail/Drive tools: `<your-google-workspace-account>`
- **CRM deal URL** for the report/doc: `https://crm.zynkr.ai/deals/{deal_id}`
- **The owner of a new lead is the inbox's owner** — the person running the skill: `mcp__zynkr__whoami`
  gives their email, and their member id is the `mcp__zynkr__list_workspace_members` row with that
  email. `create_deal` resolves the pipeline (`銷售流程`) itself. Resolve both live; never hardcode an id.
- **The mailbox is the runner's own.** Every Gmail call reads the mailbox of whoever runs the skill, so a
  run finds leads only in a mailbox that receives the `website@zynkr.ai` inquiries and carries the
  `[2] Sales & consultant/[2.1] Inbound Sales` label. Step 1 checks for the label first.

---

## Workflow

### 1 · Pull the week's inquiries

First check the mailbox's labels with `mcp__google-workspace__list_gmail_labels`. If
`[2] Sales & consultant/[2.1] Inbound Sales` isn't there, run the website search below and skip the Inbound Sales
search. Open the report by saying so: this mailbox has no Inbound Sales label, so only the website inquiries were
swept, and an empty result is not "no new mail".

Search Gmail for the website's inquiries from the last 7 days, by their title. Both searches ask for 100
results a page (the default is 10); while an answer names a next page, fetch that one too.

```
mcp__google-workspace__search_gmail_messages(
  user_google_email = "<your-google-workspace-account>",
  query = 'from:website@zynkr.ai subject:"New discovery call inquiry" newer_than:7d',
  page_size = 100
)
```

Then the second inbox this skill owns, the Inbound Sales label. It is nested, so the query names it
by its search name — the full path in lowercase, with every space, `/` and `&` turned into `-`; the
quoted path (`label:"[2] Sales & consultant/[2.1] Inbound Sales"`) matches nothing:

```
mcp__google-workspace__search_gmail_messages(
  user_google_email = "<your-google-workspace-account>",
  query = 'label:[2]-sales---consultant-[2.1]-inbound-sales -from:me newer_than:7d',
  page_size = 100
)
```

Both searches look back 7 days because this is a weekly sweep. When the last run was longer ago,
widen `newer_than` to cover the gap: the gate in step 3 and the draft check in step 5 keep a second
look safe.

Tag every result with its inbox: `website` for a form from `website@zynkr.ai`, whichever search found
it, and `inbound-sales` for the rest. A `New support inquiry` under the label is /zynkr-support's: name it in
the report and leave it. Then fetch the bodies in one batch with
`mcp__google-workspace__get_gmail_messages_content_batch(message_ids=[...])`.
A thread can contain several messages (auto-reply, follow-ups) but they share a
Thread ID — **dedupe by Thread ID** and keep only the original inquiry (the one
that actually carries the `Name:` / `Email:` block). Forms are the exception: Gmail joins two of them when both
visitors typed the same name, so each message with its own `Email:` line is its own inquiry. Read an Inbound
Sales thread whole (`mcp__google-workspace__get_gmail_thread_content`): when its last message is
a reply to the lead, sent from an `@zynkr.ai` address other than `website@zynkr.ai` with the lead among its
recipients, it has already been answered, so skip it and list it as handled. A forward or a note to a teammate,
an auto-reply and an unsent draft are not replies.

**A website inquiry is often answered by a teammate, in a separate email,** so its thread and the runner's own
sent mail may both miss it. For each one, search the whole mailbox before anything is claimed:

```
from:zynkr.ai -from:website@zynkr.ai to:<the address on the Email: line> after:<the day before it arrived, YYYY/MM/DD>
```

When someone at Zynkr wrote to them about it after it came in, the inquiry is answered, even if all they did was
offer a time or send an invitation: skip it and list it as handled, with who replied. A newsletter, another
automated mail or anything older than the inquiry is not an answer, and a teammate's reply shows only when this
mailbox was copied on it.

If neither inbox search finds anything, say so plainly ("No new inbound sales mail this week") and stop.
That's a perfectly good outcome, not a failure. When the label check skipped the Inbound Sales search, the line is
"No new website inquiries this week. This mailbox has no Inbound Sales label, so that inbox wasn't checked" instead:
an empty website search alone never means no new mail.

### 2 · Parse and filter out the noise

For each website inquiry, extract the seven fields; parse an Inbound Sales thread as the shape section
describes. Then sort every mail, website inquiries included, into lead, service question, one for Peter or
not a prospect; only leads go on to step 3.

**Skip test / spam rows** — these are not real leads and must not reach the CRM:
- the lead's email is `@zynkr.ai` (on a form, the `Email:` line, never its `website@zynkr.ai` sender), or
- the name, company, or email contains `test`, `測試`, `ga4`, or similar dummy markers.

Skipping is normal — name what you skipped and why in the final report so whoever ran it
can sanity-check your judgment.

### 3 · The pick-up gate — de-dup against the CRM

Before creating anything, check which of these leads a deal already covers. One open deal per
client: a lead whose email has an open deal belongs to that deal, whoever owns it, and must be
left alone.

> **The pick-up rule is written in Atlas** (`get_knowledge`, key `sales.crm-data-standards`, on the `zynkr-atlas` MCP server). The six steps below are how this skill runs it, and they run as written even when Atlas cannot be reached.

**One row per person first.** Normalise every lead's email (step 1) and de-duplicate the batch on
it: the first occurrence wins, and each later one is reported as 「同批重複」 under the first
one's result, with no contact, deal, task or draft of its own. Otherwise two inquiries from one
person in the same sweep would both pass the gate and both claim.

Then run the six steps on the `zynkr` MCP for every remaining lead. Steps 2–4 can be read once for
the batch: the four `list_deals` calls serve every lead.

1. **Normalise the email** — trim it and lower-case it.
2. **Find the contact** — `mcp__zynkr__list_contacts(search=<email>, limit=100)`. The search is a
   substring match over both addresses, so keep only rows whose `email` or `secondary_email`,
   trimmed and lower-cased, equals the email exactly: `b@example.com` does not match
   `a.b@example.com`.
3. **No contact → step 6.** A genuinely new lead.
4. **Find their open deals** — `mcp__zynkr__list_deals(stage=<stage>, limit=100)` once for each
   open stage, `new`, `contacted`, `qualified` and `proposal`, keeping the rows whose `contact_id`
   is one of the matched contacts. `list_deals` cannot filter by contact, so if any of the four
   calls returns exactly 100 rows the check is not sound: stop the run, create nothing, and say so
   rather than risk double-booking a lead. `won` and `lost` deals do not count: a contact whose
   deals are all closed gets a new deal (step 4), on the same contact.
5. **An open deal → the mail is that deal's.** No contact, deal, task, tag or reply draft for this
   lead. Name the owner by matching the deal's `owner_id` to an `id` from
   `mcp__zynkr__list_workspace_members`, and report one line:
   `<email> 已有進行中的 deal：<deal_number> · <stage> · 負責人 <member name> · 最後活動 <last_activity_at, YYYY-MM-DD>`.
   Carry on with the next lead.
6. **Claim** — the lead goes on to step 4, which reuses the matched contact or creates it, and
   makes the deal, both owned by the inbox's owner, before step 5 drafts anything.

**Then check the company — a warning, never a stop** (owner, 2026-11-09). A teammate may already be
talking to this person's company: an open deal on a colleague's address, or a company-list mail
(`/sales-outbound` Mode C) that has no contact yet. Skip this check when the email is on a personal
mail service (gmail.com, yahoo.com, yahoo.com.tw, hotmail.com, outlook.com, icloud.com, msn.com and
the like) and the signal names no company. Otherwise:

- `mcp__zynkr__list_companies(search=<the email's domain>)`, and once more by the company's name when
  the signal names one; keep rows whose `domain` equals the email's domain, or whose name matches
  ignoring case and the legal suffix.
- For each kept company: its open deals are the rows of the four `list_deals` calls above whose
  `company_id` is that company (no new calls), and `mcp__zynkr__get_company` shows any `description`
  line `公司名單冷開發（Mode C，YYYY-MM-DD，認領人 <名字>）`.
- Report each hit in one line and carry on: `<公司> 已有人在跟：<deal_number> · <stage> · 負責人 <member
  name>` or `<公司> 在 <YYYY-MM-DD> 由 <認領人> 用 Mode C 寫過`. The claimer talks to that teammate
  before sending anything; the claim itself goes ahead, because one open deal is per person, not per
  company.

Checking up front is the point: it stops you creating a second deal for a lead that turns out
to be a repeat, or one a teammate already has.

### 4 · For each surviving lead, create the CRM deal

Three calls in this order, so each hands its id to the next.
Every write previews first — call it once without `confirm`, then again with
`confirm=true` to apply.

1. **Company** — skip when `Company` is blank.
   `mcp__zynkr__list_companies(search="<Company>")`; on no match,
   `mcp__zynkr__create_company(name="<Company>", confirm=true)`. Keep the id.
2. **Contact** — the contact step 3 matched (exact email or secondary email), reused as it is;
   only when it matched none,
   `mcp__zynkr__create_contact(first_name="<Name>", email="<Email>",
   phone="<phone, if the inquiry gives one>", title="<title, if it gives one>",
   company_id="<company id, if any>", legal_basis="consent",
   lifecycle_stage="lead", owner_id="<inbox owner's member id>", confirm=true)`. Keep the id.
   `legal_basis` is required by the tool — an inbound form submission is `consent`. Always pass
   `owner_id`: without it the tool leaves the contact with no owner. Leave out
   `phone` and `title` when the inquiry does not carry them.
3. **Deal** — `mcp__zynkr__create_deal(name="<DEAL_NAME>", contact_id=…,
   company_id=…, owner_id="<inbox owner's member id>", stage="new", service_tier="<SERVICE_TIER>",
   priority="medium", lead_source="content", close_date="<today + 30 days>", notes="<NOTES>",
   confirm=true)`. The pipeline, the 交易 number and the `created` activity are handled for
   you; the owner is passed explicitly, so the deal is the inbox owner's claim.
4. **Follow-up task** — `mcp__zynkr__create_task(subject="回覆 <Name> 的諮詢並約時間",
   deal_id=<deal id>, due_at=<today + followup-fast-days, ISO 8601 with +08:00>,
   assignee_id="<inbox owner's member id>", confirm=true)`.
   They just wrote to us, so they have no reply history and the policy's rhythm is the fast one.
   Without this task the deal lands in `/sales-manager`'s 沒有下一步 bucket the day it is made.
   When the inquiry names a deadline ("十一月底前要辦內訓"), add the line
   `客戶時限：YYYY-MM-DD（原話）` under `{{NOTES}}` and make the task due on the earlier of the
   two dates.
5. **Owner's open-deal count** — count the owner's open deals (stage not `won`/`lost`). At or
   over `max-open-deals`, the lead is still logged — a warning, never a refusal; the report says
   `<owner> 現在有 M 筆 open deal（上限 <max-open-deals>）— 先跑 /sales-manager 放掉 stale 的`.
6. **Tags** — only on a contact this run created in item 2; an existing contact keeps its tags
   (a missing 來源 there is `/sales-manager` REVIEW's to find). By `company.crm-tag-rules` (its line
   is below), each tag is
   `mcp__zynkr__apply_tag(group=…, name=…, entity_type="contact", entity_id=<contact id>, source=…)`,
   previewed, then repeated with `confirm=true`.
   - **來源** (`group="source"`, `source="rule"`) — the `source-values` value the policy's 來源 table
     gives for how they reached us, applied only when its entry in `source-to-lead-source` equals
     the `lead_source` item 3 set. When the channel cannot be told, apply 其他 and add the 待確認
     value 來源不明 (policy §1). When they differ, apply none and write
     `標籤建議：來源=<the channel they came through>`.
   - **主題** (`group="interest"`, `source="ai"`) — the `interest-values` the inquiry itself asks
     about, and none when it names none. Never from their title or their company's industry.
   - **待確認** (`group="review"`, `source="rule"`) — only for a gap item 2 could not fill: no phone →
     電話缺漏, no title → 待補職稱, a company email or company name but no linked company → 未關聯公司,
     and 來源不明 as the 來源 bullet says.

   Read them back with `mcp__zynkr__list_tags(entity_type="contact", entity_id=…)`. A tag left
   unapplied (see the line below) goes into one
   `mcp__zynkr__create_note(contact_id=…, subject="標籤建議", body=…)`, previewed then confirmed; the
   deal is logged either way.

> **The CRM tag rules are company policy — read them from Atlas** (`get_knowledge`, key `company.crm-tag-rules`, on the `zynkr-atlas` MCP server; each list is a `<name>: <value>` line at the top, and the `value:` line is the version date). Apply only a value those lines name: `group` is the platform's English key (`source`, `relationship`, `product`, `size`, `interest`, `review`) and `name` is the policy's value. Apply no tag when Atlas cannot be reached, the key or a line you need is missing, `mcp__zynkr__list_tags` or `mcp__zynkr__apply_tag` is not among your tools, or `apply_tag` answers `not_found` or `invalid_input` (an archived value, a group that does not fit the record): write each tag you would have applied as one line `標籤建議：<group>=<value>` in a CRM note on the record, say so in the report, and carry on with the run. When the policy itself cannot be read, write the evidence instead of a value (`標籤建議：主題=<what they asked about, in brief>`, `標籤建議：來源=<the channel they came through>`); never pick a value from memory or from an older copy of this file. On `conflict`, read the record back with `list_tags`, report what it shows, and do not retry. Any other error (`forbidden`, `rate_limited`, `internal`, …) is handled like `not_found`: no tag, a suggestion, no retry, and no stopping to ask.

> **The pipeline thresholds are company policy — read them from Atlas** (`get_knowledge`, key `company.sales-pipeline-rules`, on the `zynkr-atlas` MCP server; each threshold is a `<name>: <value>` line at the top, and the `value:` line is the version date). If Atlas cannot be reached, the key is missing, or a line you need is missing, say so and ask; never fall back to a number from memory or from an older copy of this file.

**`lead_status` / `deal_status` stay empty** — the MCP cannot set them on the
contact. The attribution lives on the deal as `lead_source="content"` — look there, not on the
contact. A new contact's 來源 tag agrees with it (item 6).

Values:

| Placeholder    | Value |
|----------------|-------|
| `{{FIRST_NAME}}` | the lead's `Name` |
| `{{EMAIL}}`      | the lead's `Email` |
| `{{COMPANY}}`    | the lead's `Company` (empty string if blank) |
| `{{DEAL_NAME}}`  | **`Name（Company）` and the ending below** — e.g. `Jane（轉職計劃中）AI 顧問`. If `Company` is blank, `Name` and the ending: `Jane AI 顧問`. |
| `{{SERVICE_TIER}}` | the tier the `product-to-service-tier` line of `company.crm-tag-rules` gives the product below |
| `{{NOTES}}`      | the `Brief context` text, prefixed with a source line (see below) |

**What they ask for sets the ending and the tier.** Read it in their own words first. Take the
`Interest:` option only when the words don't say, because people pick one that isn't what they then ask about.

| They ask about | The name ends with | Product |
|---|---|---|
| Consulting, or nothing in particular yet (`AI 顧問服務`, `還不確定`) | `AI 顧問` | 顧問諮詢 |
| A company-wide AI diagnosis or rollout, asked for as such | `AI 顧問` | 企業 AI 診斷／導入 |
| Training for their own team (`團隊訓練`) | `團隊訓練` | 企業培訓 |
| The coaching programme | `陪跑` | 陪跑 |
| Zynkr CRM: a demo, a trial, the Pro plan; also a form from the `crm` or `crm-pricing` page whose words don't say otherwise | `Zynkr CRM` | AI 平台 |
| Anything else (the skills library, an online course) | what they asked for, 2–6 字 | the one that fits; when none does, the tier is `other` |

An Inbound Sales lead always ends with what they asked for (2–6 字, e.g. `王小明（範例科技）團隊培訓報價`), and
takes its tier from the same table. When the policy can't be read, use `workshop` for training their own team
and `advisory` for the rest, and say so in the report.

Suggested `{{NOTES}}` value:

```
來源：官網 <Source page> 頁面 · Interest: <Interest>

諮詢內容：
<Brief context>
```

For an Inbound Sales lead the source line is `來源：Inbound Sales 信件 · <subject>`, and
`lead_source` follows how they found Peter: `content` (a post or the website),
`workshop` (an event or livestream they name), `referral` (a warm introduction),
otherwise `other`. Never `outbound`: they wrote in.
That rule is how this inquiry came in, never the contact's existing 來源 tag: a contact an earlier
outbound round filed still opens an inbound deal here. It does not need the tag policy: without it
the deal opens the same way and only the tags wait.

`create_deal` returns the new `deal_id`; the report links it. If step 3 found an
open deal on this lead's email, you never reach here, and the report names that deal's owner.

**No folder, no kickoff doc.** Don't create a Drive folder or a kickoff doc, and
don't add a `專案資料夾：` line to the deal. `/project-init` does all three when the
deal reaches qualified, after the discovery call, and the skills that need the
folder (`/consult-shadowing-scheduler`, `/gtm-uat-writer`, `/project-governance`)
read that line. A lead that never qualifies leaves no orphan folder behind.

### 4b · Research the company before the reply

The first reply is written knowing who they are. For each lead step 4 just logged, before its
draft in step 5:

1. **This conversation already holds a `/sales-research` brief on the company**, run earlier in it
   or pasted by the user from the company page → use that brief, and run nothing.
2. **Otherwise run `/sales-research`** with the `company_id` and `contact_id` step 4 kept (no
   `company_id` when step 4 made no company). It runs under its *Run by a lead skill* rule, so the
   sweep still asks nothing midway: it files notes only, with no company created and no field
   written. Never look for an earlier brief in the CRM instead: no CRM tool reads a record's timeline, so a note
   filed there cannot be seen from here (`/sales-discovery-prep` step 2 works the same way).
3. **A person, or a one-person business** (step 4 made no company, or the company is the person
   themselves) → `/sales-research` takes its person case: two or three lines on the contact, never
   a full brief.

**A scheduled run researches too.** `/sales-research` asks nothing when a lead skill runs it, so a
run a routine or a cron started takes the same three cases. Only when it cannot run there (no web
search, or the skill is not installed), draft from the inquiry alone and list each of those leads
under the report's table as 「待研究：<公司或姓名>（<交易 number>）」: the deal owner runs
`/sales-research` and reworks the draft before sending it.

The draft (step 5) may use what the brief found, and nothing it did not find; a claim the brief
marks unverified stays out of the reply. When the research cannot run or fails, draft anyway and
give the reason in the report's 研究 column.

### 5 · Draft the first reply (Gmail draft — never send)

One draft per new lead, unless one already exists: first run step 1's search for a reply
again (anyone's, not only the runner's) and look in `in:drafts to:<their email>`. When either
finds an answer to this mail, skip the draft and say so in the report.

- **Where it goes.** A website inquiry gets a fresh email to the address on its
  `Email:` line, never a reply in the `website@zynkr.ai` thread (that would only email
  the website). An Inbound Sales lead gets a reply inside its thread: pass `thread_id`
  and keep the subject, prefixed `Re: `.
- **How it reads.** Follow `/sales-outbound` steps 5 and 6, exactly as written there. When the draft offers a call,
  the usual next step, read the meeting host's calendar first and offer three real windows in 台北時間 (the fixed
  slot block, house wording). Mirror their own words, add one short paragraph of substance before the ask, match
  their language, and sign off as the runner. Run only those two steps: its step 4 inserts a new deal, and this lead
  already has one.
- **The runner signs; the meeting host's calendar gives the slots** (owner, 2026-11-18: `SKB-146`, its calendar
  half corrected by `SKB-147`). Whoever runs the sweep, Peter or the sales DRI (業務 DRI), signs with their own name.
  The slots come from the calendar of the person who will hold the call, never the sender's. **For a discovery call
  the host is Peter, calendar id `<your-company-contact-email>`** (Atlas `get_knowledge`, key `company.contact-email`,
  on the `zynkr-atlas` MCP server; the value is on its `value:` line). That line is this skill's one named host. The
  first call with a lead is a discovery call, also when they asked for a demo.
  A sweep the DRI runs reads Peter's calendar from the DRI's session, so it must be shared with the DRI's Google account
  with See all event details. Not shared, free/busy only, or no value in Atlas means no slots: the draft asks which
  times suit them, the report says why, and the runner's own calendar never stands in. The rest is `/sales-outbound`
  step 5 and step 6, not restated here.
- **A company asking what in-house training or consulting costs gets no figure here** (a website
  inquiry or an Inbound Sales lead): no price, no hourly rate and no hour count, whatever the 知識庫
  says. Those prices are fixed packages that `/sales-proposal-writer` writes after the call, so the
  reply offers the call and says the proposal follows it. An hour count they mention only tells
  you whether they mean a half day or a full day.
- **What else it may say about price or scope.** Only what the 知識庫 in Zynkr Atlas states,
  read on the `zynkr-atlas` MCP server the way /zynkr-support reads it:
  1. **Once per run, walk its keys:** `mcp__zynkr-atlas__list_knowledge(collection: "kb",
     max_chars: 60000)`, called again with `after` set to `next_after` while `truncated`
     is true. Every key the pages list is **the set**. A failed page, or an answer cut off
     with no `truncated` at its end, is a failed walk.
  2. **Search, then read:** `mcp__zynkr-atlas__search_knowledge` with one or two words,
     zh and EN in separate queries (`報價`, then `price`), dropping every hit whose key is
     not in the set; then `mcp__zynkr-atlas__get_knowledge` on the best hits and on every
     key a card's 「Cites」 line names. A qa card's numbers are in the facts it cites, and a
     cited `company.…` fact gives its value on its `value:` line.
  3. **Only the text, only a sure card.** Quote only what sits above a card's `---` line:
     its footer (`Keywords:`, `source_type:`, `Flags:`, `Unverify note:`) is never reply
     material, and `source_type:` can hold a Gmail thread link. A card whose footer has a
     `Flags:` line naming `HELD`, `NEEDS_PETER` or `VOLATILE`, or an `Unverify note:` line,
     is not a sure source: treat it as no card (`always-read` is no warning).
  4. **No card, no number.** When the answer isn't there, or the walk failed or Atlas
     cannot be reached (no fallback to the CRM or the Drive copy), write a holding line with
     a `[[NEEDS PETER: what is missing]]` block on top instead of a guessed number — the
     same rule /zynkr-support follows.
- **Create a draft, never send.** Confirm the draft exists and that `in:sent` holds
  nothing new to that address before you report.

### 6 · Report what happened

End with a compact summary table the user can scan in one glance — one row per
inquiry, including the skipped ones so nothing is silently dropped:

```
本週進件：官網 N 封 · Inbound Sales K 封，建立 M 筆

| # | 來源 | 姓名 | 公司 | 結果 | 交易 | 跟進任務 | 標籤 | 研究 | 回覆草稿 |
|---|------|------|------|------|------|----------|------|------|----------|
| 1 | 官網 | Jane | 轉職計劃中 | ✅ 已建立 | [deal](url) | 10/28 到期 | 來源 · 主題 ×2 · 待確認 ×1（已讀回） | ✅ 公司 note | ✅ 已擬 |
| 2 | 官網 | GA4 Test | Zynkr Test | ⏭️ 跳過（測試） | — | — | — | — | — |
| 3 | Inbound Sales | 小明 | 某公司 | ⏭️ 已有進行中的 deal（負責人 <member name>） | [deal](url) | — | — | — | ⏭️ 歸那筆 deal |
```

Under the table, one line for whose name and calendar the drafts used (`署名 <runner> · 時段取自 <the host's calendar
id>`, or 無時段 and `/sales-outbound` step 5's reason, with the sharing fix when the host's calendar is not shared with
event details, or 未擬 and the connected account when step 6 found the mailbox is not
the runner's), then the gate's one line for every lead an open deal already holds (step 3.5), so the
owner can be told. In the 標籤 column name the values applied; a lead whose tags were not applied says
`標籤建議已記在 note` and why. In the 研究 column write 公司 note, 聯絡人兩三行, 沿用本次對話的研究,
待研究 (research could not run here, step 4b) or 沒跑 and why. Then the 待研究 lines, any owner at or over the
open-deal cap (step 4.5), the service questions to hand to support (name · email · what they asked), the ones for
Peter (name · email · what they want), the mails someone had already answered (name · who replied),
each lead whose price question goes on to the proposal (`報價交 /sales-proposal-writer`),
any `[[NEEDS PETER]]` drafts (and, when the 知識庫 walk failed, that it did, so every price
answer waited), and state the headline in prose (e.g. "Created 2 deals +
2 reply drafts; skipped 1 test and 1 already-processed; 1 proposal waiting for you").

---

## Why it's built this way

- **Idempotent over confirm-first.** Peter chose autonomous mode, so correctness
  can't depend on anyone eyeballing a preview. The pick-up gate in step 3 (an exact email
  match, open deals only) is what makes an unattended or scheduled re-run safe, and what
  keeps a teammate's client theirs.
- **The platform creates the deal, not a hand-written statement.**
  `mcp__zynkr__create_deal` is the same path the CRM's own "Create Deal" uses,
  so it assigns the pipeline and 交易 number and logs the `created` activity on
  its own. A skill run leaves the database in the state a manual click would.
  Company → contact → deal are three writes: if one fails midway you
  can be left with a company and contact but no deal. That is recoverable and
  visible; re-running finds them and continues. Report it rather than retrying
  blindly.
- **The folder waits for qualified.** A lead is not a project yet. `/project-init`
  opens the numbered folder once discovery qualifies the deal, so a lead that never
  converts leaves no orphan folder, and one skill numbers every project (D2).
- **The title decides, not the answer.** Until 2026-12-23 the website search matched two
  `Interest:` answers, so it missed every form that said Zynkr CRM, 預約 Demo or 還不確定, and would have missed
  one sent through a translated page. The website writes the title itself, so it is the same for every visitor.
- **Anyone's reply counts.** Teammates answer some of these forms from their own mailboxes. A check of the
  runner's sent mail alone finds nothing there, and the same person would hear from Zynkr twice.
- **One owner per inbox.** /zynkr-support used to draft KB answers on the same
  Inbound Sales threads this skill logged, so a lead could get two drafts. The sales
  inboxes are this skill's now, and the Support inbox is /zynkr-support's.
- **Skipped rows stay visible.** Tests and duplicates are filtered, but always
  reported — a silent skip looks identical to "found nothing", and whoever runs it needs to
  trust that a real lead never quietly vanished.

## Defaults you can safely assume (and Peter can override later)

`stage=new` · `service_tier` by what they ask for (`{{SERVICE_TIER}}` above; `advisory`, which the CRM shows as 顧問訂閱, when they name nothing) · `priority=medium` ·
`lead_source=content` for a website inquiry (the enum has no "website" value; `content` is the closest; an Inbound Sales lead follows step 4)
· `value=NULL` (unknown at intake) · `close_date=today+30`. They are passed
explicitly on the `create_deal` call in step 4 — if Peter asks to change one,
change it there.

## House style

Writing style is **not owned by this file**. The house voice lives in two Google Docs under
`[@] 寫作指南` (`12DBdFz3SK22ie9im_ThFMI7IBRXsTZsV`), read at runtime:

- 《[2.0] Zynkr 通用風格指南 House Voice》 `10bOIQwRm9Pxwgct4hlwCwK_B4Pipai1HqBPZKzyRHSE` —
  the universal core, plus the addendum for this surface
- 《[3.2] 禁用詞清單 Forbidden Words》 `1N5sHLP4qzmmhpCGsi6KElxi1z0MFe4QZ0Q_35T10Uyg`

Read both before producing client- or reader-facing text, and scan the draft against 《[3.2]》
before handing it over. If Drive is unreachable, say so in the output rather than proceeding
unchecked. Never re-implement either list inside this file.
