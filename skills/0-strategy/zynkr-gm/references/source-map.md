# Source map — the SOR read set (roles, not IDs)

Every source is addressed by its **role key** in the private config (`config.example.json`); the real Drive ID is resolved at runtime from `sources.<key>.id`. Never hard-code IDs in this repo. Read only the authoritative slice named below — the rest of each doc is downstream copy and loses on conflict.

| Role key | What it is | Authoritative slice (read ONLY this) | Rank | Read policy | Cloud (Drive connector) | Local (workspace-mcp) |
|---|---|---|---|---|---|---|
| `sources.vms_v2` | Vision-Mission-Strategy v2 (Doc) | TOP section "H2 2026 alignment" only. Body = May snapshot; alignment section wins on conflict. Thesis, two levers, cuts, guardrails. | 1 | on `modifiedTime` change; force monthly | read | read |
| `sources.integrated_refresh` | H2 2026 Plan — Integrated Refresh (Doc) | "2026-07-28 Refresh (v2)" addendum only: 減法 thesis, P0 list (14), management fixes, open decisions, four constraints C1–C4. §1–§13 lose. | 1 | on `modifiedTime` change; force monthly | read | read |
| `sources.main_tracker` | H2 Planning Main Tracker (Sheet) | tab 「H2 專案項目」 — cols `#` · `項目` · `Priority` · `負責人` · `開始` · `結束` · `狀態` · `備註` (also 主類別/子類別/重要/緊急/協助者; keep). **THE status source** for scope · priority · owner · status. Vocab: 未開始 / 進行中 / 放棄 / 完成 / 暫停 (完成 · 暫停 added 2026-08-24; there is still no 延遲). 完成 and 放棄 are terminal — drop them from open-work counts and owner load; see `derived-state-rules.md`. Other tabs (H1 回顧總結, 專案項目小記, ②③④) = reference only. | 2 | every run | read (`get_file_metadata` MAX_ALLOWED, then the `# H2 專案項目` section; never `read_file_content`, which samples ~22 rows) | read (`read_sheet_values` on the tab, resolve columns by header text) |
| `sources.ledger` | [3.3] Weekly Ledger 週帳本 (Sheet) — **machine-owned** by zynkr-ops-weekly (SKB-044) | Fixed rows per ISO week k (from `epoch_week`): `Weeks` row 2+k (which beats recorded the week · approval state in O/Q) · `Snapshot` rows 2+100k… (a full tracker copy every Friday) · `Reports` / `Decisions` 2+20k… (Monday posts · Thursday's 決議 / 待決) · `Proposals` / `Updates` 2+40k… (Friday approvals · applied changes). `scripts/ledger_read.py` computes every range. **Evidence and history, never status**: it records the tracker, it does not replace it. | 3 | every run | read (`get_file_metadata` MAX_ALLOWED → CSV per tab; see *How to read a Sheet in the cloud*) | read (`read_sheet_values`, ≤50 rows per range, via `ledger_read.py`) |
| `sources.ops_weekly` | [3.1] 營運每週彙報 Operation weekly (Doc, tab 「每週事項 2026」) | Newest `## <Mon DD, YYYY>` block only (newest first; blocks are Thursday-dated). STALLED needs the newest **two** blocks. Fixed skeleton: `#Team update` · `#Demand Marketing` · `#Sales` · `#Operation` · `# Knowledge product` · `# AI enablement` (+ Tech product · People · Finance), each with `Metrics:` bullets (mostly bare `#`). | 3 | every run | read (large → extract) | read (large → extract; see below) |
| `sources.okr_kpi_tracker` | H2 2026 — OKR & KPI Tracker (Sheet) | tabs `OKRs` (O1–O5, Q3/Q4 targets, Status) + `KPI Dashboard` (19 metric rows; `Actual` column). Tab `Initiatives Q3-Q4` is a **stale mirror** of the tracker — never read for status. May also host the skill's state tabs (see SKILL.md). | 4 | KPI Dashboard every run; OKRs at month / quarter | read | read + cell write (`modify_sheet_values`, P1 only) |
| `sources.ops_heal_tracker` | Ops H2 gap-audit 行動追蹤表 (Sheet) | tabs `修復清單` (heal list, progress SOT for 3.x) + `待決事項` (open decisions → brief ④). | 5 | every run | read | read |
| `sources.course_tracker` | Course project tracker (Sheet) | tab `專案管理總表` — task status/dates for 4.05 / 4.07 (Claude Code course line). project-status-update owns the email; zynkr-gm reads status only. | 5 | every run | read | read |
| `sources.finance_ledger` | **Zynkr Finance Ledger (Sheet) — THE books** | tab `Monthly Summary` for runway/burn (cash = cumulative `total` at the last closed month; burn = mean `net` over `constraints.burn_window`); tab `Income` for cash-basis revenue (2.06); tab `Transactions` for `max(date)` = books-as-of. Reconciled to the bank statement monthly. **`never_write: true`** — appends belong to `/zynkr-accounting`, and the `Financial Model` tab's month columns are spilled arrays that break on write. | 5 | every run | read | read |
| `sources.knowledge_directory` | GM Knowledge Directory (Doc) | SOR precedence table + `核心文件` entries + `Maintenance` rules. The weekly knowledge check (`learn`) watches the 「誰說了算 SOR precedence」 block for change. | gov | weekly (`learn`) + on `modifiedTime` change | read | read |
| `sources.org_taxonomy` | Org Taxonomy (Doc) | live tab "Org Taxonomy v2" — LOB 0–9 + DRIs. Owner resolution. | gov | monthly | read | read |
| `sources.plan_docs.<lob>` | 7 function plans: `1.0` `2.0` `3.0` `4.0` `6.0` `7.0` `8.0` (Docs, single tab) | TOP "2026-08-06 Refresh — aligned to the H2 Planning Main Tracker" block only (P0/P1 tracker IDs + owner + optional date range; retired KPIs; 已定案/還在摸索 labels). Where a later "2026-08-10 Addendum" exists it wins over both. **No status lives here.** Body §1–§9 = May cut, superseded. Note: tracker `#` renumbered 2026-08-21 to match Org Taxonomy v2 — Tech = `6.x`, People = `7.x` (no translation needed; OKR-tracker `Tracker #` refs updated same day). 8.0 has no tracker rows; EAE (LOB 5) is tracked under 4.01. | 6 | on `modifiedTime` change only (key doc-watch on target IDs, not H2-folder shortcuts) | read | read |
| `sources.eae_readme` | [3.0] 顧問部門：策略與方法論 — README (Doc; was the Enterprise AI Enablement README) | 1-page pointer (五階段交付, consult-* chain, offering SOR link). Not a plan; no tracker rows of its own (EAE lives under 4.01). | 6 | on `modifiedTime` change | read | read |
| `sources.livestream_notes_folder` | 直播筆記 output folder (Drive folder) | Newest file `modifiedTime` only — health check that curate-livestream-transcripts ran this week. Never run it. | health | every run | list | list |
| `sources.move_log` | GM knowledge move log (Sheet) | tab `Check log`: one row per weekly knowledge check (week · ran_at_utc · result · to_fix · to_review · not_checked · accepted · checks). The only thing `learn` writes. The Monday brief reads last week's row into block 08. | gov | written weekly by `learn`; read every run | read | read; one row a week |
| `sources.core_folder` / `sources.h2_planning_folder` | Drive folders holding the 0-level originals / the H2 suite | folder listings for `learn`: an item the config does not point at is reported (a new period's folder shows up here first). | gov | weekly (`learn`) | — | list |
| `sources.onboarding_master` | Onboarding 母本 (shared facts) | read for ⛔ deprecated paths only (its 「常見過期路徑速查」 block, which the list below copies; `learn` reports when that block changes). `never_write: true` — shared-fact changes are proposed, never applied. | gov | weekly (`learn`) | read | read |

Non-Drive reads (tools, not `sources.*` keys): CRM via `mcp__zynkr` (`list_deals`, `list_tasks`) for 2.x / 4.01; CMS Supabase `articles` for 1.03; Calendar for the calendar clock (cloud connector only — the workspace-mcp Calendar API is disabled locally). See `kpi-map.md`. Which skills exist: Atlas, through the `zynkr-atlas` MCP server, in interactive runs only — see *Which skills exist* below.

The GM's own week: the `[Weekly Insights] <week>` mail that `/weekly-insights run` sends from the GM's laptop once a week, when the week closes on Wednesday evening (Gmail — cloud: `search_threads` + `get_thread`; local: the Gmail search tools). Read ONLY the plain-text block between `=== FOR THE GM BRIEF · <week> ===` and `=== END ===`. Rank: evidence, alongside the function SOTs — it fills the GM's block-04 line, feeds block-03 `PROPOSE_DONE` evidence and block 08, and never changes status. Absent → block 08 says the laptop recap did not arrive. See SKILL.md §3.4b.

The team's week, from zynkr-ops-weekly's mail (subjects and links only, never bodies): the Monday team recap `【週報】WB m/d 那週 — …` (or its notice `【週報】… 那週沒有產出…`), linked from block 03 when it has already arrived; it often lands after 09:00, so its absence is never a failure. A `【週報】` subject containing `沒有產出` is the recap's owner-only notice that Friday's snapshot never ran: report it in block 08, never as a change list. The Friday approval mail `【週結】WB m/d 那週 · N 件變更提案（<ISO week>）` (from 2026-W45; earlier weeks `【待核准】WB m/d 那週 · N 件（<ISO week>）`), linked as the close-it target of an unconfirmed approval. Both are sent from the GM's own account, so they sit in Sent. See SKILL.md §3.1b.

The sales week comes from the weekly sales pulse mail (`sources.sales_pulse`). A claude.ai routine (skill `sales-pulse`) mails it to the team every Monday at 09:30 Taipei from the GM's own account, so a copy sits in Sent; the CRM keeps the report (分析報告 → 業務熱度) and does not mail it. Search Sent only (`in:sent`), and use only a thread's first message, when this account sent it. The Monday brief starts half an hour later, so it usually reads that Monday's copy: take the newest from the last 8 days and name its week. Read only its verdict line (`N of 7 KPIs met`) and its "Next step this week" lines (`<name> - N of F cooking: …`, F being the floor the pulse printed). Rank: evidence. It fills block 04's sales lines and block 05's note on the CRM metrics, and never changes status. Absent → block 08 says no pulse was found. See SKILL.md §3.1c.

## How to read a Sheet in the cloud

The Drive connector's `read_file_content` **samples** a Sheet: about 22 rows of a wide tab and about 40 of a narrow one, then stops without saying so. The Main Tracker read that way ends at row 2.08 of 55. Use `get_file_metadata(fileId, snippetVerbosity: MAX_ALLOWED)` instead: its `contentSnippet` holds every tab as a `# <tab>` heading followed by CSV, with every row. The W41 routine (2026-10-05) found this out on its own. Three limits:

- The CSV is **not quoted**. A cell's commas and line breaks come through raw, so a free-text cell (備註, 內容, 原因, 上週, 本週, 卡關) splits its row into extra fields and extra lines. A data row is a line that starts with its key (a tracker `#`, a week key); other lines continue the previous row's free text. Read a row only by the fields before its first free-text column.

- The whole response is capped at about 80k characters, and tabs come in sheet order. When the snippet ends before a tab you need, say so in block 08 rather than reading what is there as complete. The Ledger is the case to watch: `Snapshot` grows about 11k characters a week, keeps its oldest weeks first and sits before `Reports`, `Decisions` and `Proposals`, so after about six weeks (mid-November 2026) the cloud read loses the newest snapshots and every tab after them. CHANGED and STALLED then come from local runs only.
- CSV drops a row's leading empty cells. A `Weeks` row whose first field is not an ISO week key (e.g. `ok,2026-10-06T09:10…`) has lost its column positions: treat that week as "no snapshot recorded" and do not read its other cells.

When the result is too big for one tool reply, the harness saves it to a file: slice that file with python, one `# <tab>` section at a time.

⚠ Runway / burn come from `sources.finance_ledger`, a Drive Sheet readable on a scheduled cloud run as well as locally. The `zynkr-accounting` app is stalled and holds no books — never read runway from it.

## Precedence

- Strategy: `vms_v2` "H2 2026 alignment" > VMS body. `integrated_refresh` addendum > its §1–§13. When the two alignments differ, the newer dated block wins and the brief cites both dates.
- Plans: Refresh block (and any later dated addendum) > plan body.
- Status / scope / owner: **Main Tracker** > OKR & KPI Tracker (OKRs; Initiatives tab is stale) > plan docs > narrative docs. Function SOTs (`ops_heal_tracker`, `course_tracker`, `finance_ledger`, CRM) are evidence for progress, never for scope.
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

### Paused or harvest-only in H2 (the GM's own lines; the 母本 does not carry them)

- Knowledge-Management product line **paused for H2** (both B/C routes 放棄).
- Career Development line = **harvest-only** (no new build).

Both are H2 decisions: read them again at the switch to 2027 H1. The check's `DATE_NEAR`, ahead of
`constraints.h2_end`, names them.

## How to read a big doc

`get_doc_as_markdown(document_id, include_comments=false)` has no range/tab parameter; `ops_weekly` (~266k chars), `vms_v2` and the plan docs will overflow context. Procedure: (1) call with `include_comments=false`; (2) when the harness saves the oversize result to a file, do NOT read it whole — run `python3 scripts/extract_newest_block.py <dump-file> --blocks 1|2` (weekly log: newest `## <Mon DD, YYYY>` block(s)) or `--heading "H2 2026 alignment"` (VMS) · `--heading "2026-08-06 Refresh"` (plan docs; `--heading "2026-08-10 Addendum"` too where one exists, it wins) · `--heading "2026-07-28 Refresh"` (integrated_refresh). Always name the dated heading: `--heading` takes the first heading containing the text, and a bare "Refresh" matches the Integrated Refresh doc's own title, whose section is the whole doc; (3) read only the extract. Gate every plan-doc / VMS read on `modifiedTime` from the doc-watch state so steady-state runs read no plan doc at all. Cloud (Drive connector `read_file_content`) returns the same full text — apply the same extract before reasoning.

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

(Until `SKB-129`, 13 Nov 2026, this was read from the [6.0] Zynkr Skills Knowledge Map Doc, a render of
the workbench built by hand; its last build was on 7 Oct, and by 13 Nov it listed 138 skills and
sub-agents to the workbench's 149. The Doc is retired and its builder removed.)
