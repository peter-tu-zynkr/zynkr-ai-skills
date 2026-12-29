# zynkr-gm private config

- **Private. Never commit.** The real config holds Drive IDs, emails, trigger and connector IDs; this repo is public, so only `config.example.json` (placeholders) lives here.
- Location: `~/.config/zynkr/gm.json` (override with env `ZYNKR_GM_CONFIG=<path>`). Create it by copying `config.example.json` and filling every `<...>` value; keep `onboarding_master.never_write = true`.
- The skill loads it at step 0 of every local run; a missing or placeholder value → fail loud (`config: sources.main_tracker.id unset`), never guess an ID. One key is the exception: without `sources.decision_log` the brief still goes out, and block 08 says the log was not read.
- Cloud routine: the routine prompt is rendered from this file — `references/routine-prompt.tmpl` carries `{{sources.<key>.id}}` / `{{period.*}}` / `{{recipients}}` / `{{routine.*}}` placeholders that are substituted with these values on the local machine, then pasted into the routine. The rendered prompt is private too; only the template is committed.
- Roles → meaning: see `source-map.md`. `people{}` maps tracker `負責人` names to emails for asks and 1-on-1 packets.
- Rotate: when a doc is renamed/moved or a trigger is recreated, edit only this file; the skill files never change. A new period is the same kind of edit: see *Switching to a new period* below.
- The weekly knowledge check (`knowledge-check.md`) reads this file and compares it with the live sources and with `config.example.json`. It never edits it: a fix is made in a session, on the owner's yes. Its `knowledge_check` block holds the schedule and `epoch_week`, which fixes each week's row in the `Check log` tab. What the owner accepted as expected is kept beside this file, in `~/.config/zynkr/gm-knowledge.json` (private too).

## The keys

`config.example.json` shows every key and its shape. A key that starts with `$` or `_` is a note, and nothing reads it.

| Key | What it holds |
|---|---|
| `google_account` · `recipients` · `timezone` · `gm_name` · `brief_language` | who runs the brief, who receives it, and how it addresses the GM |
| `period` | the period the brief reports on (next section) |
| `sources.<role>` | one Drive source per role: `id`, `type` (`doc` · `sheet` · `folder`), an optional `title` (the file's name today), and the tabs the brief reads by name (`tab`, or `tabs.<name>`). The roles are in `source-map.md` |
| `sources.main_tracker` | also `columns` (the header row, in order) and `status_vocab` |
| `sources.ops_weekly` | also `tab` (the weekly log's tab), `sections` (the fixed skeleton of one weekly block) and `pull` (what the brief takes, and from which section) |
| `sources.okr_kpi_tracker` | `tabs.okrs`, `tabs.kpi_dashboard`, and `tabs.initiatives_stale_mirror`, the tab the brief ignores |
| `sources.finance_ledger` | also `runway_read.one_off_ids`, the rows the GM ruled out of burn |
| `sources.ledger` | also `epoch_week`. Copy both from zynkr-ops-weekly's config, and never change them here |
| `sources.plan_docs` | one plan Doc per LOB. An open set: any keys, each with the Doc's `id`. The routine's prompt prints each key with its `id` and nothing else an entry holds. A retired Doc may keep its pointer under `<key>_archived`, which nothing reads |
| `sources.livestream_upstream_folders` | one folder per livestream series, where its 直播筆記 notes are filed. An open set: the keys are curate-livestream-transcripts' series labels, each with the folder's `id`. The brief checks that every note there has its summary in `sources.livestream_notes_folder` |
| `sources.sales_pulse` | `subject_prefix` and `page_url` of the weekly sales pulse mail |
| `sources.decision_log` | the GM's decision log: `tabs.answers` (every answer the GM gave) and `tabs.unanswered` (every question nobody answered). The Sheet's other tabs may be named under `tabs` too, with any key: the brief ignores them, and the knowledge check then does not report them as new |
| `people` | tracker `負責人` name → email |
| `routine` | the Monday routine: trigger id, cron, connectors, model, `subject_prefix` |
| `constraints` | `runway_floor_months` · `books_stale_days` · `burn_cap_ntd_per_month` · `burn_window` |
| `knowledge_check` | the weekly check: `epoch_week`, `due`, `model`, `warn_days`, `keep_runs` |
| `reply_work` | the reply worker (`reply-work.md`): `enabled` (nothing runs on a schedule until it is `true`), `since` (the day it starts; older replies are never worked), `hours` (when to look, on the Mac's clock), `charter` (the Atlas note `key`, the two headings `from` and `to` around its boxes, and the `sha` of that part as last checked against the script), `model` (the reader), `hands_model`, `keep_runs`, `signature` (the first line of the GM's mail signature, only when it has no linked picture), `export_dir` (where the google-workspace server saves an export; default `~/.workspace-mcp/attachments`) |
| `limits` | a run's token cap and its dump folder |

## The period

`period` is the half-year the brief reports on. Every value that belongs to one period is here or in a source's own keys. The skill's files name none of them, so a new period needs no skill change.

| Key | What it holds |
|---|---|
| `period.id` | the Weekly Ledger's cycle id for the period: `sources.main_tracker.cycle` in `~/.config/zynkr/ops-weekly.json`. A Ledger week stamped with another cycle, or with another tracker file, is history and is not compared with today's tracker |
| `period.name` | the period's short name, as the brief prints it |
| `period.end` | its last day, `YYYY-MM-DD` |
| `period.quarters` | exactly two, in order. Each has a `name`, an `end` (`YYYY-MM-DD`) and a `target_column`: that quarter's header in the KPI sheet. The second one ends on `period.end`. The brief counts to the first end that is today or later, and judges KPIs against that quarter's column |
| `period.blocks` | the heading each strategy Doc carries for the period, as the Doc writes it: `vms_v2`, `integrated_refresh`, `plan_docs` (the block every plan Doc carries) and `plan_docs_also` (a later dated block, which wins where a Doc has it). The brief reads only that section, and the knowledge check looks for it every week |
| `period.facts` | the period's thesis, levers and bets, in one line. The brief treats them as already verified |
| `period.guardrails` | the period's own guardrails. The prompt prints them between the runway floor and the burn cap |
| `period.open_decisions` | the strategy-level decisions still open, separated by semicolons. Block 06 lists them |
| `period.paused` | the lines of business paused, or kept for harvest only, this period. Local runs read it |
| `period.evidence` | which function sheet or tool is evidence for which tracker items, by item number. Local runs read it |

**`none` switches something off.** Set a source's `id` to the word `none` when the period does not have that source, and a `period.blocks` value to `none` when a Doc has no such block. The brief skips it and says so once, and the knowledge check does not read it. Six sources cannot be `none`, because no brief can run without them: `main_tracker`, `ops_weekly`, `ledger`, `okr_kpi_tracker`, `finance_ledger` and `move_log`.

## Switching to a new period

A new period is an edit of this file and one re-render of the routine's prompt. It needs no skill change first, as long as the new tracker and KPI sheet keep the old ones' column layout and the period is two quarters long.

Do it in one sitting and in this order, so that no brief and no knowledge check runs on a half-edited file:

1. **Back the file up.** Copy `gm.json` beside itself, with the date in the copy's name.
2. **`period.id` · `period.name` · `period.end`.** The id is the new cycle id from zynkr-ops-weekly's config. Move the two configs together: a Ledger week is compared only when its cycle is this id.
3. **`period.quarters`.** Both names, both end dates, and the two target headers exactly as the new KPI sheet writes them.
4. **`sources.main_tracker`.** The new tracker's `id`, `tab` and `title`. Check `columns` against the new header row.
5. **`sources.okr_kpi_tracker`.** The new sheet's `id`, `title` and `tabs`.
6. **`sources.ops_weekly.tab`.** The weekly log's tab, when a new year brings a new one. In the Doc itself, put the new year's tab first: the cloud read takes the Doc from the top, and a tab below a long one may not be reached. Check `sections` and `pull` against a block of the new tab.
7. **The strategy Docs.** `sources.vms_v2`, `sources.integrated_refresh`, `sources.planning_folder`: a new `id` where the period has a new file. Then `period.blocks`: the heading each Doc carries for the period. No addendum yet → `plan_docs_also` is `none`. No such Doc this period → that source's `id` is `none`.
8. **`sources.plan_docs`.** One key for each LOB that has a plan this period, with its Doc's `id`. Remove the keys that have none, or keep a pointer under `<key>_archived`.
9. **`sources.org_taxonomy`.** Its `tab`, when the taxonomy has a new live tab.
10. **The five texts.** `period.facts`, `guardrails`, `open_decisions`, `paused`, `evidence`: rewrite each for the new period. `evidence` names items by their new numbers.
11. **`sources.course_tracker` · `sources.ops_heal_tracker` · `sources.eae_readme`.** Still this period's? If not, a new `id`, or `none`.
12. **Re-render, then update the routine.** `python3 scripts/render_routine_prompt.py --config ~/.config/zynkr/gm.json --template references/routine-prompt.tmpl --out <file>`. It exits 2 and names every key it could not fill. Read the result once, then update the routine with it.
13. **Run the knowledge check once, report-only.** `bash scripts/run_knowledge_check.sh --no-deliver`. Fix what is to fix. Expect `MAP_PERIOD` for the notes files, and accept it until the notes are rebuilt.

**What a config edit does not change.** Three reference files keep notes on one period's own files and items, each inside a block stamped with that period's id: `source-map.md`, `kpi-map.md` and `lob-skills-seed.md`. After a switch the stamp no longer matches, so the brief does not use them. It runs from the config, lists every KPI row with no `Actual` as an ask to its owner, and says once that the notes describe another period. Rebuilding the notes is a normal skill change, made once the new period's files exist. A tracker or a KPI sheet with another column layout, a period that is not two quarters long, and a new rule are skill changes too.

**A config written before the `period` block** does not render: the script names every key it lacks, and the knowledge check reports each one as to fix. To move it:

- add the `period` block from `config.example.json`, and fill it;
- delete `constraints.q3_end` and `constraints.h2_end`, which the block replaces;
- rename `sources.h2_planning_folder` to `sources.planning_folder`;
- add `tab`, `sections` and `pull` to `sources.ops_weekly`;
- under `sources.org_taxonomy`, hold the live tab's name as `tab`. An older file may hold it as
  `authoritative_tab`: rename that key;
- add `tabs.initiatives_stale_mirror` to `sources.okr_kpi_tracker`, when the sheet keeps a stale
  copy of the tracker in a tab. Without the key the knowledge check reports that tab as new.

**A config written before `sources.decision_log`** does not render either, for its three keys: `id`,
`tabs.answers` and `tabs.unanswered`. Add the entry from `config.example.json`, with the log's own `id`
and tab names. No such log: `id` is `none`, and the two tab names stay as the example has them.
