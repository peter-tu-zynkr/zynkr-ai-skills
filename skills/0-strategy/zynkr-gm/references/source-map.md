# Source map — the SOR read set (roles, not IDs)

Every source is addressed by its **role key** in the private config (`config.example.json`); the real Drive ID is resolved at runtime from `sources.<key>.id`. Never hard-code IDs in this repo. Read only the authoritative slice named below — the rest of each doc is downstream copy and loses on conflict.

**Rules and period notes.** The table and the sections of this file are rules: they hold in any period, and they name what a period changes by its config key (`period.*`, a source's `tab`). What describes one period's own files sits under *Period notes*, inside a marked block stamped with that period's id. Use a marked block only when its stamp equals the config's `period.id`. When it does not, skip the block, read each source by the rules alone, and say once in block 08: `period notes: source-map.md describes <stamp>, not <period.id>`. `kpi-map.md` and `lob-skills-seed.md` keep their period notes the same way.

**A source the period does not have.** A source whose `id` is the word `none`, or a block the config names as `none`, does not exist this period. Skip every read and every rule that needs it, and list it once in block 08 as `not set for this period`. Never use `none` as an id.

| Role key | What it is | Authoritative slice (read ONLY this) | Rank | Read policy | Cloud (Drive connector) | Local (workspace-mcp) |
|---|---|---|---|---|---|---|
| `sources.vms_v2` | Vision-Mission-Strategy v2 (Doc) | The section whose heading contains the text the config gives in `period.blocks.vms_v2`, only. It wins over the Doc's body on conflict. Thesis, levers, cuts, guardrails. | 1 | on `modifiedTime` change; force monthly | read | read |
| `sources.integrated_refresh` | The period's plan — Integrated Refresh (Doc) | The addendum whose heading contains the text in `period.blocks.integrated_refresh`, only: thesis, P0 list, management fixes, open decisions, constraints. The rest of the Doc loses. | 1 | on `modifiedTime` change; force monthly | read | read |
| `sources.main_tracker` | The period's Planning Main Tracker (Sheet) | the tab the config names in `sources.main_tracker.tab` — cols `#` · `項目` · `Priority` · `負責人` · `開始` · `結束` · `狀態` · `備註` (also 主類別/子類別/重要/緊急/協助者; keep). **THE status source** for scope · priority · owner · status. Vocab: 未開始 / 進行中 / 放棄 / 完成 / 暫停 (完成 · 暫停 added 2026-08-24; there is still no 延遲). 完成 and 放棄 are terminal — drop them from open-work counts and owner load; see `derived-state-rules.md`. Every other tab = reference only. | 2 | every run | read (`get_file_metadata` MAX_ALLOWED, then the section headed `# <that tab>`; never `read_file_content`, which samples ~22 rows) | read (`read_sheet_values` on the tab, resolve columns by header text) |
| `sources.ledger` | [3.3] Weekly Ledger 週帳本 (Sheet) — **machine-owned** by zynkr-ops-weekly (SKB-044) | Fixed rows per ISO week k (from `epoch_week`): `Weeks` row 2+k (which beats recorded the week · approval state in O/Q) · `Snapshot` rows 2+100k… (a full tracker copy every Friday) · `Reports` 2+20k… (Monday posts, before 2026-W45) · `Decisions` / `Proposals` / `Updates` 2+40k… (the meeting's decisions · Friday approvals · applied changes) · `Harvest` 2+80k… (each person's weekly harvest, from 2026-W45). `scripts/ledger_read.py` computes every range. **Evidence and history, never status**: it records the tracker, it does not replace it. A week belongs to this period only when its `Weeks` row carries the config's `period.id` as `cycle` and `sources.main_tracker.id` as `tracker_id`; a week of another period is history and is never compared with today's tracker (SKILL.md §3.1b). | 3 | every run | read (`get_file_metadata` MAX_ALLOWED → CSV per tab; see *How to read a Sheet in the cloud*) | read (`read_sheet_values`, ≤50 rows per range, via `ledger_read.py`) |
| `sources.ops_weekly` | [3.1] 營運每週彙報 Operation weekly (Doc; the tab the config names in `sources.ops_weekly.tab`) | The `## <Mon DD, YYYY>` block with the latest date, only (newest first; blocks are Thursday-dated). STALLED needs the newest **two** blocks. A newest block dated more than 10 days ago is not this week's: say so in block 08 and take nothing from the log as this week's evidence. Fixed skeleton: the sections the config lists in `sources.ops_weekly.sections`, each with `Metrics:` bullets (mostly bare `#`). What to pull is `sources.ops_weekly.pull`. | 3 | every run | read (large → extract) | read (large → extract; see below) |
| `sources.okr_kpi_tracker` | The period's OKR & KPI Tracker (Sheet) | tabs `OKRs` (objectives, one target column per quarter, Status) + `KPI Dashboard` (the metric rows; `Actual` column). The two target columns are the headers the config names in `period.quarters`, as `target_column`. The tab the config names as `tabs.initiatives_stale_mirror` is a **stale mirror** of the tracker — never read for status. May also host the skill's state tabs (see SKILL.md). | 4 | KPI Dashboard every run; OKRs at month / quarter | read | read + cell write (`modify_sheet_values`, P1 only) |
| `sources.ops_heal_tracker` | Ops gap-audit 行動追蹤表 (Sheet) | tabs `修復清單` (heal list, a progress SOT for the items `period.evidence` routes to it) + `待決事項` (open decisions → brief ④). | 5 | every run | read | read |
| `sources.course_tracker` | Course project tracker (Sheet) | the tab the config names in `sources.course_tracker.tab` — task status/dates for the course items `period.evidence` routes to it. project-status-update owns the email; zynkr-gm reads status only. | 5 | every run | read | read |
| `sources.finance_ledger` | **Zynkr Finance Ledger (Sheet) — THE books** | tab `Monthly Summary` for runway/burn (cash = cumulative `total` at the last closed month; burn = mean `net` over `constraints.burn_window`); tab `Income` for cash-basis revenue; tab `Transactions` for `max(date)` = books-as-of. Reconciled to the bank statement monthly. **`never_write: true`** — appends belong to `/zynkr-accounting`, and the `Financial Model` tab's month columns are spilled arrays that break on write. | 5 | every run | read | read |
| `sources.knowledge_directory` | GM Knowledge Directory (Doc) | SOR precedence table + `核心文件` entries + `Maintenance` rules. The weekly knowledge check (`learn`) watches the 「誰說了算 SOR precedence」 block for change. | gov | weekly (`learn`) + on `modifiedTime` change | read | read |
| `sources.org_taxonomy` | Org Taxonomy (Doc) | its live tab, the one the config names in `sources.org_taxonomy.tab` — the LOBs + DRIs. Owner resolution. | gov | monthly | read | read |
| `sources.plan_docs.<key>` | One plan Doc per LOB for the period: whatever set of keys the config holds (Docs, single tab) | The block whose heading contains the text in `period.blocks.plan_docs`, only (tracker IDs of the LOB's P0/P1 items + owner + optional date range; retired KPIs; 已定案/還在摸索 labels). Where a Doc also has the later block `period.blocks.plan_docs_also` names, that one wins over both. **No status lives here.** The Doc's body is an earlier cut, superseded. | 6 | on `modifiedTime` change only (key doc-watch on target IDs, not on a folder's shortcuts) | read | read |
| `sources.eae_readme` | The consulting department's README (Doc) | 1-page pointer (五階段交付, consult-* chain, offering SOR link). Not a plan; no tracker rows of its own. | 6 | on `modifiedTime` change | read | read |
| `sources.livestream_notes_folder` | Curated summaries folder (Drive folder; `逐字稿_<Series>_<YYYY-MM-DD>_<topic>`) | File names only — health check that curate-livestream-transcripts summarised every livestream note (SKILL.md §3.6). Never run it. | health | every run | list | list |
| `sources.livestream_upstream_folders.<series>` | The folder one series' 直播筆記 notes are filed in; the key is the curation skill's series label | File names only — which sessions happened, to match against the summaries. | health | every run | list | list |
| `sources.move_log` | GM knowledge move log (Sheet) | tab `Check log`: one row per weekly knowledge check (week · ran_at_utc · result · to_fix · to_review · not_checked · accepted · checks). The only thing `learn` writes. The Monday brief reads last week's row into block 08. | gov | written weekly by `learn`; read every run | read | read; one row a week |
| `sources.decision_log` | The GM's decision log (Sheet) — the GM's own; often open to nobody else | Two tabs, whole. `tabs.answers`: one row per answer — `編號` (row id) · `決定日期` · `種類` · `專案表 #` · `問題` · `另一條路／當時的選項` · `我的建議` (the one column that may be missing) · `你的決定` · `理由（你的原話）` · `後來怎麼了` · `什麼時候可以再問` · `狀態`. `tabs.unanswered`: one row per question nobody answered — `編號` · `問的日期` · `種類` · `專案表 #` · `問題` · `當時的選項` · `後來怎麼了` · `現在還要問嗎`. The columns may stand in any order, with others between them; one that is gone, or stands twice, and the log is not read. The first row holds the headers. **It decides whether a question is asked, never what a status is** (SKILL.md Step 4b; the template's D6). `never_write: true`: this skill only reads it. | gate | every run, before block 01 is written | read (`download_file_content` as .xlsx; the one Sheet not read by `get_file_metadata`) | read (`get_drive_file_download_url` with `export_format: "xlsx"`) → `scripts/decision_log.py` |
| `sources.core_folder` / `sources.planning_folder` | Drive folders holding the 0-level originals / the period's planning suite | folder listings for `learn`: an item the config does not point at is reported (a new period's folder shows up here first). | gov | weekly (`learn`) | — | list |
| `sources.onboarding_master` | Onboarding 母本 (shared facts) | read for ⛔ deprecated paths only (its 「常見過期路徑速查」 block, which the list below copies; `learn` reports when that block changes). `never_write: true` — shared-fact changes are proposed, never applied. | gov | weekly (`learn`) | read | read |

Non-Drive reads (tools, not `sources.*` keys): CRM via `mcp__zynkr` (`list_deals`, `list_tasks`) for the sales and consulting items; CMS Supabase `articles` for the content items; Calendar for the calendar clock (cloud connector only — the workspace-mcp Calendar API is disabled locally). Which tracker items each is evidence for is the config's to say, in `period.evidence`. See `kpi-map.md`. Which skills exist: Atlas, through the `zynkr-atlas` MCP server, in interactive runs only — see *Which skills exist* below.

The GM's own week: the `[Weekly Insights] <week>` mail that `/weekly-insights run` sends from the GM's laptop once a week, when the week closes on Wednesday evening (Gmail — cloud: `search_threads` + `get_thread`; local: the Gmail search tools). Read ONLY the plain-text block between `=== FOR THE GM BRIEF · <week> ===` and `=== END ===`. Rank: evidence, alongside the function SOTs — it fills the GM's block-04 line, feeds block-03 `PROPOSE_DONE` evidence and block 08, and never changes status. Absent → block 08 says the laptop recap did not arrive. See SKILL.md §3.4b.

The team's week, from zynkr-ops-weekly's mail (subjects and links only, never bodies): the Monday team recap `【週報】WB m/d 那週 — …` (or its notice `【週報】… 那週沒有產出…`), linked from block 03 when it has already arrived; it often lands after 09:00, so its absence is never a failure. A `【週報】` subject containing `沒有產出` is the recap's owner-only notice that Friday's snapshot never ran: report it in block 08, never as a change list. The Friday approval mail `【週結】WB m/d 那週 · N 件變更提案（<ISO week>）` (from 2026-W45; earlier weeks `【待核准】WB m/d 那週 · N 件（<ISO week>）`), linked as the close-it target of an unconfirmed approval. Both are sent from the GM's own account, so they sit in Sent. See SKILL.md §3.1b.

The sales week comes from the weekly sales pulse mail (`sources.sales_pulse`). A claude.ai routine (skill `sales-pulse`) mails it to the team every Monday at 09:30 Taipei from the GM's own account, so a copy sits in Sent; the CRM keeps the report (分析報告 → 業務熱度) and does not mail it. Search Sent only (`in:sent`), and use only a thread's first message, when this account sent it. The Monday brief starts half an hour later, so it usually reads that Monday's copy: take the newest from the last 8 days and name its week. Read only its verdict line (`N of M KPIs met`, M being the KPIs that have a target) and its "Next step this week" lines (`<name> - N of F cooking: …`, F being the floor the pulse printed). Rank: evidence. It fills block 04's sales lines and block 05's note on the CRM metrics, and never changes status. Absent → block 08 says no pulse was found. See SKILL.md §3.1c.

## How to read a Sheet in the cloud

The Drive connector's `read_file_content` **samples** a Sheet: about 22 rows of a wide tab and about 40 of a narrow one, then stops without saying so. A Main Tracker of 55 rows read that way ends less than halfway down. Use `get_file_metadata(fileId, snippetVerbosity: MAX_ALLOWED)` instead: its `contentSnippet` holds every tab as a `# <tab>` heading followed by CSV, with every row. The W41 routine (2026-10-05) found this out on its own. Three limits:

- The CSV is **not quoted**. A cell's commas and line breaks come through raw, so a free-text cell (備註, 內容, 原因, 上週, 本週, 卡關) splits its row into extra fields and extra lines. A data row is a line that starts with its key (a tracker `#`, a week key); other lines continue the previous row's free text. Read a row only by the fields before its first free-text column.

- The whole response is capped at about 80k characters, and tabs come in sheet order. When the snippet ends before a tab you need, say so in block 08 rather than reading what is there as complete. The Ledger is the case to watch: `Snapshot` grows about 11k characters a week, keeps its oldest weeks first and sits before `Reports`, `Decisions` and `Proposals`, so after about six weeks (mid-November 2026) the cloud read loses the newest snapshots and every tab after them. CHANGED and STALLED then come from local runs only.
- The CSV drops every cell that was never filled in, at the start of a row or inside it, and what follows moves left. A cell that was filled and then cleared stays (`,,`), so two rows of one tab can differ. A field's place proves nothing; read it by what it holds:
  - **Tracker:** a row with no 協助者 has its dates, status and note one place to the left. The fixed point is the two dates side by side (each a date or `YYYY-MM-DD`): 狀態 follows them (a sentence there means that nobody filled it in), and Priority (`P0`–`P3`), 負責人 and 協助者 stand before them. One name alone, with no blank field beside it, can belong to either column: the Ledger's copy of the row tells which.
  - **KPI Dashboard:** a row with no Actual shows its Owner there. No target carries a date and most Actuals do, which tells them apart when a target is missing.
  - **Ledger, `Weeks`:** a step that did not run leaves no gap, so the next one stands in its place. `reports` is empty in every row from 2026-W45 on, which moves each later step. How many steps ran is the number of filled pairs, less one when `Skills` has rows of that week; which ones ran is read from each step's own tab (`Harvest`, `Decisions`, `Proposals`, `Updates`). An `ok` can stand over an empty tab, so a pair no tab explains may leave two answers; and rows without their `ok` mean that a step broke off, so no step is sure. The other Ledger tabs are written whole: their empty cells stay and nothing moves left, though a comma inside 項目 still moves the later fields right. A row whose first field is not an ISO week key (e.g. `ok,2026-10-06T09:10…`) has lost its start: treat that week as "no snapshot recorded" and do not read its other cells.
  - **Course tracker:** nearly every row has empty cells. Start and End are the two dates side by side; Status is the field right before them, when that is a status word. A stage row has none.
  - **Finance Ledger, `Transactions`:** a row with no vendor has its amount one place to the left. The amount is the number right before the currency code.

When the result is too big for one tool reply, the harness saves it to a file: slice that file with python, one `# <tab>` section at a time.

**The decision log is read another way.** Most of its cells are free text or empty, so in that CSV nearly every row comes out short: the empty cells are gone, and what follows them sits under the wrong column. An answer read under the wrong header is worse than no answer. `download_file_content(fileId, exportMimeType: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet)` exports the Sheet whole, every cell in its column, and the harness saves it to a file. `scripts/decision_log.py` reads that file; the routine's prompt carries its core, because the cloud has no copy of the skill's scripts. Drive refuses an export above 10 MB; the log is far below that.

⚠ Runway / burn come from `sources.finance_ledger`, a Drive Sheet readable on a scheduled cloud run as well as locally. The `zynkr-accounting` app is stalled and holds no books — never read runway from it.

## Precedence

- Strategy: the `vms_v2` section the config pins (`period.blocks.vms_v2`) > the VMS body. The `integrated_refresh` addendum the config pins (`period.blocks.integrated_refresh`) > the rest of that Doc. When the two differ, the newer dated block wins and the brief cites both dates.
- Plans: the pinned block (`period.blocks.plan_docs`), and the later dated one where a Doc has it (`period.blocks.plan_docs_also`) > plan body.
- Status / scope / owner: **Main Tracker** > OKR & KPI Tracker (OKRs; its Initiatives mirror tab is stale) > plan docs > narrative docs. Function SOTs (`ops_heal_tracker`, `course_tracker`, `finance_ledger`, CRM) are evidence for progress, never for scope.
- The Weekly Ledger (`sources.ledger`) is the cycle's record: its `Snapshot` is last Friday's copy of the tracker (for CHANGED and STALLED), never a substitute for reading the tracker today. Its `Decisions` and `Reports` rank with the weekly log as evidence of what happened; for what was posted or decided in a given week, prefer the Ledger, which is stamped once for that week, over the weekly-log Doc, whose blocks are copied forward and can show last week's text under this week's date.
- Never restate a number from a narrative doc; every number cites SOR + as-of date.

## ⛔ Deprecated paths (from the 母本; respect, never resurrect)

The 母本's 「常見過期路徑速查」 block (版本 2026-11-07), in English. When an older document names one of
these, the line here wins, and the brief never cites the old path as current:

- 「平台流程圖」 (the platform flowcharts) are gone and Lucid is retired (2026-11). Flows are drawn with
  /ops-workflow-design: an Atlas workflow when the team or a client runs the flow, an HTML page drawing
  otherwise.
- The Drive copy of the Support KB is archived (2026-07-15). The live knowledge base is Atlas.
- Skool is dropped. The community layer is LINE.
- 「Zynkr AI 平台」 is 「Zynkr CRM」 again since 2026-09-26, at crm.zynkr.ai (the old address forwards).
  簡報製作 (decks), 自動化 (automation) and 工作流程畫布 (the workflow canvas) left the product on 2026-09-16.
- 「八週陪跑訓練營」 (the eight-week bootcamp) is now four weeks, named 「陪跑課」.
- ConvertKit is renamed Kit. n8n, LangChain and a Custom GPT marketplace are not in the current stack.

### Pricing (the GM's own line; the check does not watch it)

Read from the 母本's list of sources of record at its top. That list sits outside the watched block, so
the weekly check does not see it change: read it again when pricing moves. Atlas's two notes,
`zynkr-service-offerings` and `b2b-enterprise-pricing`, are the source; the Drive offering sheet and the
CRM catalog are copies. Retired tiers (Skool, Marketplace pricing, the old B2C tiers) stay retired.

### Custom GPTs (the GM's own line)

No Custom GPTs at all. The 母本 names only the Custom GPT marketplace idea; this rule is wider.

### Paused or harvest-only this period (the GM's own lines; the 母本 does not carry them)

The config lists them in `period.paused`: the lines of business that are paused, or kept for harvest
with no new build, for this period. Respect them like the paths above, and never resurrect one in a
brief. They are one period's decisions: at a switch they are read again and rewritten in the config
(`config.README.md` → *Switching to a new period*).

## How to read a big doc

`get_doc_as_markdown(document_id, include_comments=false)` has no range/tab parameter; `ops_weekly` (hundreds of thousands of characters), `vms_v2` and the plan docs will overflow context. Procedure: (1) call with `include_comments=false`; (2) when the harness saves the oversize result to a file, do NOT read it whole — run `python3 scripts/extract_newest_block.py <dump-file> --blocks 1|2` (weekly log: the `## <Mon DD, YYYY>` block(s) with the latest date; the file holds every tab of the Doc, so pass `--tab` and `--doc-tab` as SKILL.md §3.2 says; the cloud's read holds every tab too, and the routine prompt's Step 3 keeps to the one) or `--heading "<text>"`, with the text the config pins for that Doc: `period.blocks.vms_v2` (VMS) · `period.blocks.plan_docs` (plan docs; `period.blocks.plan_docs_also` too where a Doc has that block, it wins) · `period.blocks.integrated_refresh` (integrated_refresh). Always pass the dated heading the config gives, whole: `--heading` takes the first heading containing the text, and a bare "Refresh" matches the Integrated Refresh doc's own title, whose section is the whole doc; (3) read only the extract. Gate every plan-doc / VMS read on `modifiedTime` from the doc-watch state so steady-state runs read no plan doc at all. Cloud (Drive connector `read_file_content`) returns the same full text — apply the same extract before reasoning.

`--heading` ignores the export's markdown escapes (`0\.`) and HTML entities (`&amp;`); with no match it exits 1 and
prints the Doc's top headings. It also reads the dump file as the harness saves it (JSON, `{"result": …}`).

## Which skills exist — Atlas, not a Doc

"What skills exist now" is answered by **Zynkr Atlas**, the record of every approved skill, through the
`zynkr-atlas` MCP server. Only interactive runs need it, when a "what's next" needs an instrument; the
Monday routine never reads it.

1. `list_artifacts` with `max_chars: 60000` and **no `type`** — one call lists every live artifact
   (skills, agents, workflows, routers and SOPs), each with `slug`, `name`, `type`, `category`,
   `semver`, `visibility`, `runs_on` and the one-liners `one_liner_en` / `one_liner_zh`. Leave the type
   out: a skill whose frontmatter says `type: agent` (an orchestrator, such as sales-manager,
   sales-discovery or zynkr-recruiter) is listed as an `agent`, so `type: "skill"` hides instruments.
   The default budget, 20,000 characters, cuts the list short. If the answer ends with
   `"truncated": true`, list again one type at a time (`skill`, `agent`, `workflow`, `router`, `sop`);
   if a list is still cut, say in the brief's evidence line that it was partial rather than name
   instruments from part of it. `category` is the LOB number, the same as the skill's workbench folder
   (`skills/3-operations/…` is 3); a LOB with no artifacts simply has no entries, which is not a cut
   list. Most one-liners are still empty, so the listing settles what exists and in which LOB, not what
   each does: take candidates from `lob-skills-seed.md`'s mapping and the listed names. A listing is not
   counted as a read.
2. For the two or three skills you are about to name, `get_context(<slug>)` — what each reads and hands
   off to — or `get_artifact_body(<slug>)` for its SKILL.md. Each counts as one read of that skill in
   Atlas, which is what it is.

Atlas lists only what has been approved: a new skill merged on the workbench but still waiting in
Atlas's 審核 is not on the list, and is not an instrument yet; a skill whose newer version waits is
listed at the version approved last. Atlas does not record a skill's Skill Map page or
team; when the question is which team runs a skill, say so and point to the Skill Map pages rather than
guess. If Atlas cannot be reached, name instruments from `lob-skills-seed.md`'s table, say in the
brief's evidence line that Atlas was not checked, and never type a skill list into this repo to fill the
gap.

(Until `SKB-129`, 13 Nov 2026, this was read from the Zynkr Skills Knowledge Map Doc, a render of
the workbench built by hand; its last build was on 7 Oct, and by 13 Nov it listed 138 skills and
sub-agents to the workbench's 149. The Doc is retired and its builder removed.)

## Period notes

What the sources look like in one period. A block here is used only while its stamp is the config's
`period.id` (*Rules and period notes*, at the top). At a switch the block is rebuilt for the new
period by a skill change, once that period's files exist; until then the brief reads each source by
the rules above.

<!-- period:start 2026H2 -->
- **`vms_v2`.** The pinned section is the TOP section "H2 2026 alignment". The Doc's body is the May snapshot. The section carries the thesis, the two levers, the cuts and the guardrails.
- **`integrated_refresh`.** The Doc is "H2 2026 Plan — Integrated Refresh". The pinned addendum is "2026-07-28 Refresh (v2)": the 減法 thesis, the P0 list (14), the management fixes, the open decisions and the four constraints C1–C4. Its §1–§13 lose.
- **`main_tracker`.** The H2 Planning Main Tracker, tab 「H2 專案項目」; in the cloud read its section is headed `# H2 專案項目`. Its other tabs (H1 回顧總結, 專案項目小記, ②③④) are reference only. Read with `read_file_content`, the tab ends at row 2.08 of 55.
- **`ops_weekly`.** Tab 「每週事項 2026」, about 266k characters as an export. The skeleton: `#Team update` · `#Demand Marketing` · `#Sales` · `#Operation` · `# Knowledge product` · `# AI enablement` (+ Tech product · People · Finance).
- **`okr_kpi_tracker`.** "H2 2026 — OKR & KPI Tracker". `OKRs` holds O1–O5 with Q3 and Q4 targets and a Status; `KPI Dashboard` holds 18 metric rows. The stale mirror tab is `Initiatives Q3-Q4`.
- **`ops_heal_tracker`.** "Ops H2 gap-audit 行動追蹤表". `修復清單` is the progress SOT for 3.x.
- **`course_tracker`.** Tab `專案管理總表`: task status and dates for 4.05 / 4.07 (the Claude Code course line).
- **`finance_ledger`.** The `Income` tab is the cash-basis revenue behind 2.06.
- **`org_taxonomy`.** Live tab "Org Taxonomy v2": LOB 0–9 and their DRIs.
- **`plan_docs`.** 7 function plans: `1.0` `2.0` `3.0` `4.0` `6.0` `7.0` `8.0`. The pinned block's full heading is "2026-08-06 Refresh — aligned to the H2 Planning Main Tracker"; where a later "2026-08-10 Addendum" exists it wins over both. Body §1–§9 = the May cut, superseded. Tracker `#` was renumbered on 2026-08-21 to match Org Taxonomy v2: Tech = `6.x`, People = `7.x` (no translation needed; the OKR tracker's `Tracker #` refs were updated the same day). 8.0 has no tracker rows; EAE (LOB 5) is tracked under 4.01. Key the doc-watch on target IDs, not on the H2 folder's shortcuts.
- **`eae_readme`.** 「[3.0] 顧問部門：策略與方法論 — README」 (it was the Enterprise AI Enablement README). EAE lives under 4.01.
- **`planning_folder`.** The folder that holds the H2 suite.
- **Non-Drive evidence.** CRM deals and tasks for 2.x / 4.01; CMS `articles` for 1.03.
<!-- period:end -->
