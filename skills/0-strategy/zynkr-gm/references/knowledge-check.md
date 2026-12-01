# The weekly knowledge check (`learn`)

This skill's knowledge sits in three places:

1. **The private config** (`~/.config/zynkr/gm.json`): file ids, tab names, column names, the status
   vocabulary, the period's end dates.
2. **The reference files**: the blocks and tabs they pin by name (`source-map.md`,
   `routine-prompt.tmpl`), the KPI rows (`kpi-map.md`), the skills named per LOB (`lob-skills-seed.md`).
3. **The Monday routine's prompt**: a copy of the template and the config, rendered on one day.

The sources keep moving. A tab is renamed, a new period's folder appears, a plan gets a newer
block, a skill is retired. Nothing tells the skill, so the brief keeps reading what it was pointed
at. The check compares the three places with the live sources once a week and reports every
difference. **It is report-only (SKB-153): it changes no source, no skill file and no config.**

## How a run works

- **The script plans.** `knowledge_check.py plan` turns the config and the pinned-block table below
  into a list of read calls. The same config always gives the same list.
- **A Claude session is the hands.** A headless session makes exactly those calls. It is told not to
  read what comes back.
- **Two hooks hold the fence** (`knowledge_hooks.py`). `guard` runs before every tool call and
  refuses whatever the plan does not list: another file, another range, any write but the one log
  row, any mail but the one report. `capture` saves each result as the tool returned it and hands
  the session a one-line stub in its place, so no document passes through the model.
- **The guard's yes is the only yes.** The session's own allow list names the tool loader and
  nothing else, so a planned call runs only because the guard allowed that one call. A guard that
  cannot judge a call refuses it: an event it cannot read, a log it cannot write, a crash, a hang.
  Each run uses its own copy of the hooks, kept in the run folder, so a sync of the skill in the
  middle of a run changes nothing for that run.
- **The script judges.** `knowledge_check.py compare` reads only the saved files. The same drift
  therefore gives the same finding every week, in the same words.
- **Unknown is not fine.** A call that was not made, failed for a passing reason, or came back in a
  shape the script does not know is listed as NOT CHECKED. The run's result is then `unverified`,
  never `clean`.
- **No fence, no delivery.** `compare` prints the row and the mail to make only in a session whose
  guard has logged a decision. A session started without the hooks is told to stop.

## The pinned-block table

The script reads this table. `kpi-map.md`, `lob-skills-seed.md` and the config are compared whole
and need no row here. The kinds:

- `pin`: a block the brief reads by this name. The Doc must have a heading that contains the text.
  A dated heading newer than the pinned one is reported.
- `also`: a block that is known and stands beside the pinned one. It is never reported as newer.
- `watch`: a block in a source that a skill file copies from. The check keeps a fingerprint of its
  text and reports when it changes, so the copy can be read against it.
- `tab`: a tab a skill file names (the config's own tab names are checked without a row).
- `list`: a folder whose items the config should point at. A new item is reported.

A source key ending in `.*` covers every key under it, except one that ends in `_archived`.
`knowledge_check.py lint` (run by the repo's tests) fails when a pinned text is no longer in the
file this table says names it, so the table cannot fall behind the files.

<!-- anchors:start -->
| Kind | Source key | Text | Named in |
|---|---|---|---|
| pin | `vms_v2` | `H2 2026 alignment` | `source-map.md` · `routine-prompt.tmpl` |
| pin | `integrated_refresh` | `2026-07-28 Refresh (v2)` | `source-map.md` · `routine-prompt.tmpl` |
| pin | `plan_docs.*` | `2026-08-06 Refresh` | `source-map.md` · `routine-prompt.tmpl` |
| also | `plan_docs.*` | `2026-08-10 Addendum` | `source-map.md` |
| watch | `onboarding_master` | `常見過期路徑速查` | `source-map.md` |
| watch | `knowledge_directory` | `誰說了算 SOR precedence` | `source-map.md` |
| tab | `ledger` | `Weeks` · `Updates` · `Snapshot` · `Reports` · `Decisions` · `Proposals` | `source-map.md` · `routine-prompt.tmpl` |
| tab | `okr_kpi_tracker` | `Initiatives Q3-Q4` | `source-map.md` |
| tab | `ops_weekly` | `每週事項 2026` | `source-map.md` |
| tab | `org_taxonomy` | `Org Taxonomy v2` | `source-map.md` |
| list | `core_folder` | | `source-map.md` |
| list | `h2_planning_folder` | | `source-map.md` |
<!-- anchors:end -->

## What a report holds

Three lists, in this order:

- **TO FIX**: the brief reads something that is wrong now. A source is gone, a tab or a block the
  brief reads by name is missing, the routine runs an old prompt. These cannot be accepted.
- **TO REVIEW**: something appeared or changed that the skill does not know yet. A new tab, a new
  item in a watched folder, a newer dated block, an end date that has passed. Either fix it or
  accept it. Items that name a later year than the period the skill is set for come first.
- **NOT CHECKED**: a read failed or was not made. Unknown, not fine.

The result is `unverified` when anything is not checked, else `drift` when anything is to fix or
to review, else `clean`.

**Names are printed as the source writes them.** A full-width bracket stays full-width and a
circled number stays circled, so a name copied from the report into the config is the name the
next run finds. A tab's name is compared exactly, because a range read asks for the tab by that
name. A name with a character that is easy to miss (a space at an end, two in a row, a full-width
or zero-width space) is printed as the JSON string that spells it out, quotes included:
`"H2\u3000items"`. Paste it into the config as it stands. A header is compared with its runs of
spaces made one, and a status with the spaces at its ends dropped: that is how the brief reads
them.

**Accepting.** The first run reports everything the skill does not know, and there is no silent
baseline. The owner reads the list once and accepts what is expected:
`python3 scripts/knowledge_check.py accept 3 4 7`, or `accept --review` for every finding that is
to review. A grouped line's numbers can be typed as it prints them: `accept 3–4 7` (a hyphen
works too). An accepted finding is kept in `~/.config/zynkr/gm-knowledge.json` with a fingerprint of
the live value behind it. It stays quiet while that value stays the same, and comes back when it
changes. Accepting is done in a session by the owner. An unattended run never accepts.

## The findings

Each finding prints its own fix. This is the full list.

### `SRC_UNREADABLE`

To fix. A source the config points at cannot be read: the file was deleted, or the account lost
access. Point `sources.<key>.id` at the live file. If the skill no longer reads it, remove the key.

### `SRC_TRASHED`

To fix. The source is in the Drive bin. Restore it, or point the key at what replaced it. Drive
empties the bin after 30 days, and the brief then fails on that source.

### `SRC_TYPE`

To fix. The file is not the kind the config says (`type`: `doc`, `sheet` or `folder`). The id most
likely belongs to another file, such as a shortcut or a converted copy.

### `TAB_MISSING`

To fix. A Sheet or Doc has no tab by the name the config or a skill file uses. The brief reads tabs
by name, so it reads nothing there. If the tab was renamed, put the new name where the old one is
named. If it moved to another file, point the source at that file.

### `HEADER_CHANGED`

To fix. The tracker's header row no longer starts with `sources.main_tracker.columns`, or has no
status column. The brief finds its columns by name. Put the old names back, or update the config
and the header list in `routine-prompt.tmpl` together, then re-render the routine.

### `BLOCK_MISSING`

To fix. A Doc has no heading with the pinned text, or a watched block is gone. Find what replaced
it. Then change the name in the table above and in the files the row lists (a skill change), and
re-render the routine.

### `STATUS_UNKNOWN`

To fix. The tracker holds a status that is not in `status_vocab`. If it is a typing slip, the
cell's owner corrects it. If it is a new status, add it to `status_vocab`, to `KNOWN_STATUSES` in
`derive_state.py` and to the routine prompt together.

### `ROUTINE_PROMPT`

To fix. The Monday routine's prompt is not what the template and the config render today, so the
cloud brief runs on old knowledge. The finding names the first step that differs. Re-render with
`render_routine_prompt.py` and update the routine. Expect this finding after every change to the
template or the config, until the routine is updated.

### `ROUTINE_OFF`

To fix. The Monday routine is switched off, so no brief will be sent. Switch it on, or record why
it is off.

### `CFG_PLACEHOLDER`

To fix. The config lacks a key the routine template uses, so the prompt cannot be rendered. Add
the key (see `config.example.json`).

### `DATE_PASSED`

To review. A `constraints.*_end` date has passed, and the brief still counts to it. Set the next
period's date and re-render the routine, or accept it if the brief should keep the date for now.

### `DATE_NEAR`

To review. A `constraints.*_end` date is within `knowledge_check.warn_days` (45 by default). The
tab, the blocks and the dates the skill pins belong to the period that ends then. For a half's end
(`h1_end`, `h2_end`), so does any line `source-map.md` keeps for that half alone (today, the two H2
product lines under *Paused or harvest-only in H2*), and the fix names them. Plan the switch.
Accepting it quiets it until the next mark (30, 14, then 7 days before the date).

### `BLOCK_NEWER`

To review. A Doc has a dated heading newer than the block the brief reads. If the new block
replaces the old one, pin it instead. If both stand, add it to the table as `also`, or accept it.

### `BLOCK_CHANGED`

To review. A watched block's text changed since it was last accepted, or it was never read
against the skill's copy. Read the block against the copy in `source-map.md`, bring the copy in
line if it differs (a skill change), then accept the block as read.

### `SRC_TITLE`

To review. The file was renamed since the config recorded its `title`. If it is the same file,
update the title. A rename often marks a new period: check whether the skill should now read the
new period's file.

### `TAB_NEW`

To review. A Sheet or Doc has a tab that neither the config nor a skill file names. Most are
working tabs: accept them. A tab for a new period is the one to act on.

### `FOLDER_NEW`

To review. A watched folder holds an item the config does not point at. If the brief should read
it, add it to the config under a role key. If not, accept it.

### `KPI_UNMAPPED`

To review. The KPI Dashboard has a row that `kpi-map.md` does not. Add the row with its class and
where its Actual comes from (a skill change), or accept it.

### `KPI_GONE`

To review. `kpi-map.md` maps a row the KPI Dashboard no longer has. Remove it from the map, or
accept it if the dashboard is the one that is behind.

### `SEED_SKILL_GONE`

To review. `lob-skills-seed.md` names a skill that Atlas does not list. If it was renamed or
retired, correct the row. If the word is not a skill name, accept it.

### `CFG_KEY_UNKNOWN`

To review. The config has a key the example config does not, so no part of the skill reads it.
Remove it if it is left over from an earlier version, or accept it if it is kept on purpose. A key
that starts with `$` or `_` is a note, and a `plan_docs` key that ends in `_archived` is a kept
pointer. Neither is reported.

## The log row, and the Monday brief

Each delivered run writes one row to the `Check log` tab of `sources.move_log`. A week has one
fixed row (row 2 is `knowledge_check.epoch_week`), so a second run in the same week rewrites its
row and never adds one.

| Column | Holds |
|---|---|
| `week` | the ISO week the check belongs to, e.g. `2026-W47` |
| `ran_at_utc` | when it ran, e.g. `2026-11-20T08:02Z` |
| `result` | `clean` · `drift` · `unverified` |
| `to_fix` · `to_review` · `not_checked` · `accepted` | the counts |
| `checks` | planned reads the check could judge, of those planned, e.g. `55/55`. Anything less is the `not_checked` count |

No cell holds a comma or a line break, and no cell is empty: the cloud routine reads the tab as
unquoted CSV. The Monday brief finds last week's row and puts one line in block 08. No row means
the check did not run, and the brief says so. When its read of the Sheet was cut short before
the tab, it says the log was not readable instead. That is the alarm for a Mac that was off all weekend
or a job that gave up: the check sends no notice of its own.

The mail goes to the GM only when the result is not `clean`, at most once a week. Its subject is
`[GM Knowledge Check] <week> · N to fix · N to review`, plus `· N not checked` when there are any.
It is plain text. Findings of one kind share a line there. The full list is in the run's
`report.md` on the laptop, and `python3 scripts/knowledge_check.py report` prints it.

## Install (once, on the owner's Mac)

The scripts run from the installed skill, `~/.claude/skills/zynkr-gm/`.

1. **The tab.** In the move-log Sheet, add a tab named `Check log` with this header in A1:H1:
   `week` · `ran_at_utc` · `result` · `to_fix` · `to_review` · `not_checked` · `accepted` · `checks`.
   Make it the first tab. The Monday routine's read of a Sheet is capped and comes in tab order, so
   a tab behind a long one may not be reached.
2. **The config.** Add the `knowledge_check` block from `config.example.json`. Set `epoch_week` to
   the ISO week of the first delivered run, and never change it afterwards.
3. **The first report.** `bash scripts/run_knowledge_check.sh --no-deliver` prints the report and
   writes nothing. Fix what is to fix. Accept what you have looked at.
4. **A rehearsal.** `bash scripts/run_knowledge_check.sh --rehearse` plans the row and the mail and
   has the guard stop both once they match the plan. It prints what the guard saw. Nothing is
   written or sent. When the guard has stopped both, refused nothing else, and the session ended
   cleanly, the log gets one `REHEARSAL` line: the session's own last lines report the read-back of
   a row it never wrote, so they stay in the run folder's `claude.out`. Any other rehearsal (a
   login, a server, a session that made no call, a call outside the plan, an exit that was not 0)
   says on the terminal which way it fell short, and the log also keeps its session's last lines,
   each marked `rehearsal session:`.
5. **The heartbeat.** Copy `scripts/com.zynkr.gm-knowledge-check.plist.tmpl` to
   `~/Library/LaunchAgents/com.zynkr.gm-knowledge-check.plist`, replacing `__HOME__` with your home
   folder. Then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.zynkr.gm-knowledge-check.plist`.
   If a job with that label is already loaded, `launchctl bootout gui/$(id -u)/com.zynkr.gm-knowledge-check` first.
6. **See it fire.** `bash scripts/run_knowledge_check.sh --now` runs the week's check at once. Look
   for the row in the tab, the mail if anything drifted, an `OK` line in
   `~/Library/Logs/zynkr-gm-knowledge-check.log` and the stamp `<week>.done` in the state folder.
7. **The routine.** Re-render the routine prompt and update the routine, so the Monday brief reads
   the row.

To stop it: `launchctl bootout gui/$(id -u)/com.zynkr.gm-knowledge-check`, then delete the plist.

## When it runs

`knowledge_check.due` in the config sets the day and the time, on the config's `timezone`. The
default is Friday 16:00, and the check catches up for 65 hours, until Monday 09:00. launchd only
gives a heartbeat twice an hour, and the runner asks the script whether the check is due. Nothing
due means the runner exits at once without starting Claude.

A run that does not deliver is tried again at the next heartbeat, three times a week at most. A
Mac with no network counts no attempt. The week is stamped done only when the script has read the
row back and found it equal to the row it meant to write.

## Where things live

| What | Where |
|---|---|
| State: stamps and the newest run folders | `~/.local/state/zynkr/gm-knowledge-check/` |
| A run folder: plan, the run's copy of the hooks, saved results, guard log, report | `…/runs/<week>-<time>/` (the newest four are kept; they hold document text, so the folder is private to the user) |
| The log | `~/Library/Logs/zynkr-gm-knowledge-check.log` |
| What was accepted | `~/.config/zynkr/gm-knowledge.json` |

A test can move each of these: `ZYNKR_GM_KC_STATE`, `ZYNKR_GM_KC_LOG`, `ZYNKR_GM_KC_ACCEPTED`, and
`ZYNKR_GM_CONFIG` for the config.

## How far down a tab it reads

The tracker tab is read to row `sources.main_tracker.max_rows` (200 by default) and the KPI
Dashboard to row `sources.okr_kpi_tracker.max_rows` (50 by default), 50 rows a call, every call
whatever the one before it returned: Sheets leaves a range's empty last rows out, so a short
answer does not mean the tab has ended. One more call looks past the last row. Rows there mean the
tab is longer than the check reads. The tab is then NOT CHECKED, and the line says which
`max_rows` to raise.

## When a read is not the whole answer

A read that came back but is not whole is NOT CHECKED too, and nothing is concluded from the part.

- **A folder listing that came in pages, or came back empty.** Drive can hand back an empty first
  page, so an empty listing is not read as an empty folder. A folder that really is empty comes
  out of the config.
- **A sheet read with fewer rows than the tool says it returned.**
- **A failed read that does not say the source is gone.** A source counts as gone only when Google
  says so: a 404, or a 403 whose own message is about access to the file. A 403 for a rate limit,
  a daily limit, a quota, a missing scope or an API that is switched off says nothing about the
  source.

## What the fence does not cover

A call the guard refuses is blocked whatever Claude Code's own settings say. When the hooks do
not run at all, nothing the plan lists can run either, and the run fails. What stays allowed in
that case is only what the owner's own Claude Code settings allow for every session on the Mac
(`permissions.allow` in `~/.claude/settings.json`). The check cannot keep those rules out: the two
launch options that do (`--setting-sources`, `--restricted`) also take away the Google and Atlas
connections it reads through. Keep that list short, and free of tools that write or send. A guard
that is ended from outside before it answers has allowed nothing, so that call is in the same
case.

## What it does not check

- **Meaning.** It sees names, shapes and dates. It cannot tell that a block's text is still true,
  only that the block is there and whether a watched one changed.
- **People.** The `people` map and the recipients are not checked against anything.
- **What the brief cannot read anyway.** The CRM and the calendar.
- **The knowledge base.** Atlas knowledge cards and the support 知識庫 are another check.
- **Itself, when the Mac is off.** The Monday brief covers that: no row, and it says so.
