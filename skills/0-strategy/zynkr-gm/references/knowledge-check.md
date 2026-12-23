# The weekly knowledge check (`learn`)

This skill's knowledge sits in three places:

1. **The private config** (`~/.config/zynkr/gm.json`): file ids, tab names, column names, the status
   vocabulary, and the period (`period`): its name, its end dates and the headings it pins.
2. **The reference files**: the tabs they name (`source-map.md`, `routine-prompt.tmpl`), and the
   notes they keep for one period, each inside a marked block: what each source's files look like
   (`source-map.md`), the KPI rows (`kpi-map.md`), the skills named per LOB (`lob-skills-seed.md`).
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
  row, any mail but the week's one mail, which goes out as the planned HTML (*The mail*, below).
  `capture` saves each result as the tool returned it and hands
  the session a one-line stub in its place, so no document passes through the model.
- **The guard's yes is the only yes.** The session's own allow list names the tool loader and
  nothing else, so a planned call runs only because the guard allowed that one call. A guard that
  cannot judge a call refuses it: an event it cannot read, a log it cannot write, a crash, a hang.
  Each run uses its own copy of the hooks, kept in the run folder, so a sync of the skill in the
  middle of a run cannot leave the session with half a fence. The scripts themselves run from the
  installed skill. A sync between a run's plan and its compare can therefore pair an older fence
  with a newer compare: in the week a version that changes the mail is synced, that run's one mail
  can go out as plain text, and its log line says `format=?` (*The mail*).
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

**A text written `{{period.blocks.<name>}}` is read from the config.** The headings one period pins
live there, so a new period changes them with no skill change. The config's value stands in for
the text:

- A value of `none` switches the text off. The period has no such block, and nothing is looked for.
- A key the config does not hold, or holds as anything but filled text, is reported as to fix
  (`CFG_PLACEHOLDER`). It is never skipped in silence.
- A row whose texts all come from the config, and all come to nothing, plans no read.

`knowledge_check.py lint` (run by the repo's tests) fails when a text typed in this table is no
longer in the file the row says names it, or when a file the row lists does not name the config
key the row reads. So the table cannot fall behind the files.

<!-- anchors:start -->
| Kind | Source key | Text | Named in |
|---|---|---|---|
| pin | `vms_v2` | `{{period.blocks.vms_v2}}` | `source-map.md` · `routine-prompt.tmpl` |
| pin | `integrated_refresh` | `{{period.blocks.integrated_refresh}}` | `source-map.md` · `routine-prompt.tmpl` |
| pin | `plan_docs.*` | `{{period.blocks.plan_docs}}` | `source-map.md` · `routine-prompt.tmpl` |
| also | `plan_docs.*` | `{{period.blocks.plan_docs_also}}` | `source-map.md` |
| watch | `onboarding_master` | `常見過期路徑速查` | `source-map.md` |
| watch | `knowledge_directory` | `誰說了算 SOR precedence` | `source-map.md` |
| tab | `ledger` | `Weeks` · `Updates` · `Snapshot` · `Reports` · `Decisions` · `Proposals` | `source-map.md` · `routine-prompt.tmpl` |
| list | `core_folder` | | `source-map.md` |
| list | `planning_folder` | | `source-map.md` |
<!-- anchors:end -->

## A source the period does not have

A source whose `id` is the word `none`, and a `period.blocks` value of `none`, are switched off
for the period. The check plans no read for them and reports nothing about them. Six sources
cannot be switched off, because no brief can run without them: `main_tracker`, `ops_weekly`,
`ledger`, `okr_kpi_tracker`, `finance_ledger` and `move_log`. `none` there is `CFG_PERIOD`, to fix.

## No rule names a period

The skill's rules must hold in any period. So `lint` also reads every `.md` and `.tmpl` file in the
skill folder. Outside a marked period block, a file may not hold:

- a half's or a quarter's name, as a word of its own or joined to its year: the year first or the
  year last, two digits or four, with or without a fiscal- or calendar-year mark. That is how a
  period's id is written. A cell address that looks like one is let be, and so is the name with two
  bare digits after it, which reads as a cell. Capitals only;
- a value of one period that `config.example.json` holds: any filled text under `period`, and the
  four tab names that carry a period (`sources.main_tracker.tab`, `sources.ops_weekly.tab`,
  `sources.org_taxonomy.tab`, `sources.okr_kpi_tracker.tabs.initiatives_stale_mirror`);
- a tracker item number or a department number, beyond those `scripts/period_guard.json` counts
  for that file, each count with its reason: an example of the format, a section number, a number
  that only looks like one. The count is exact: one more fails, and so does one fewer.

A period block opens with `<!-- period:start <id> -->` and closes with `<!-- period:end -->`, each
mark alone on its line. Its `<id>` must be the example config's `period.id`. What sits inside is
that period's notes: `source-map.md`, `kpi-map.md` and `lob-skills-seed.md` each keep some. A
template holds no period block, because it is sent as it stands. The quoted trigger phrases in
`SKILL.md`'s own description are a user's words and are let be; a quoted value of any other key in
that opening block is the skill's text and is read. The scripts are not read here: their own tests
hold them.

## What a report holds

Three lists, in this order:

- **TO FIX**: the brief reads something that is wrong now. A source is gone, a tab or a block the
  brief reads by name is missing, the routine runs an old prompt. These cannot be accepted.
- **TO REVIEW**: something appeared or changed that the skill does not know yet. A new tab, a new
  item in a watched folder, a newer dated block, an end date that has passed. Either fix it or
  accept it.
- **NOT CHECKED**: a read failed or was not made. Unknown, not fine.

The result is `unverified` when anything is not checked, else `drift` when anything is to fix or
to review, else `clean`.

**A finding's number is its place in the mail**: the mail's groups in order, the higher 影響
first within each (*The mail*). The report, `mail.txt` and `findings.json` keep that number, so
「接受 3–5」 names the same items in all of them. Each run numbers its findings anew.

**Names are printed as the source writes them.** A full-width bracket stays full-width and a
circled number stays circled, so a name copied from the report into the config is the name the
next run finds. A tab's name is compared exactly, because a range read asks for the tab by that
name. A name with a character that is easy to miss (a space at an end, two in a row, a full-width
or zero-width space) is printed as the JSON string that spells it out, quotes included:
`"Check\u3000log"`. Paste it into the config as it stands. A header is compared with its runs of
spaces made one, and a status with the spaces at its ends dropped: that is how the brief reads
them.

**Accepting.** The first run reports everything the skill does not know, and there is no silent
baseline. The owner reads the list once and accepts what is expected:
`python3 scripts/knowledge_check.py accept 3 4 7`, or `accept --review` for every finding that is
to review. Numbers can be typed as the mail prints them: `accept 3–5 7` (a hyphen works too). An accepted finding is kept in `~/.config/zynkr/gm-knowledge.json` with a fingerprint of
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
it. A pin the config names is changed there: set the `period.blocks` key the finding names to the
new heading, or to `none` when the period has no such block, and re-render the routine. A text
typed in the table above is changed in the table and in the files the row lists (a skill change).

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

To fix. The config lacks a key the skill reads. One finding for each key:

- a key the routine template uses, so the prompt cannot be rendered;
- a `period.blocks` key the table above reads, so that block is not checked;
- a key `config.example.json` lists under `period` that the prompt does not use (`period.paused`,
  `period.evidence`): only a local run reads it, so the render does not name it;
- `sources.<key>.tab`, for a source the example names a tab for. The brief reads the tab's name
  from that key, and the check reads a Doc's tabs only when a tab is named. A name held under the
  older key `authoritative_tab` is asked to move.

Add the key: `config.example.json` shows every key and its shape, and `config.README.md` says what
each holds. A config written for an earlier version of the skill, with no `period` block, gets one
finding for each key it lacks. A plan Doc entered without its `id` is named by its own key
(`sources.plan_docs.<LOB key>.id`): the prompt prints every plan Doc's id, so one entry without it
stops the render. An entry written as a bare id, or as the word `none`, is whole.

### `CFG_PERIOD`

To fix. The config's period is not sound, so the brief's clocks would be wrong. One finding for
each fault, by its key:

- `period.id` or `period.name` is blank, or still the example's placeholder.
- `period.end`, or a quarter's `end`, is not a date written `YYYY-MM-DD`.
- `period.quarters` does not hold exactly two quarters, or the two are out of order.
- The second quarter does not end on the period's end date.
- A quarter's `name` or `target_column` is blank, or still the example's placeholder.
- One of the five free texts (`facts`, `guardrails`, `open_decisions`, `paused`, `evidence`) still
  holds the example's placeholder.
- A name, a date, a target column or a `period.blocks` heading has a space before or after it. The
  brief uses it as written, so it would match nothing. The finding spells the value out; the check
  itself goes on with the value meant, so this is the only finding the space raises.
- A source no brief can run without is set to `none` (*A source the period does not have*).

Correct it in the config (`config.README.md` → *Switching to a new period*) and re-render the
routine. A key that is absent is `CFG_PLACEHOLDER`'s to report, not this finding's.

### `DATE_PASSED`

To review. `period.end` has passed, so every brief now says the period is over. Move the config to
the next period (`config.README.md` → *Switching to a new period*) and re-render the routine, or
accept it if the brief should keep reporting on this period for now.

### `DATE_NEAR`

To review. `period.end` is within `knowledge_check.warn_days` (45 by default). The tabs, the
blocks and the dates the config names belong to the period that ends then, and so do the period
notes in the skill. Plan the switch: `config.README.md` → *Switching to a new period* lists every
key to revisit, in order. Accepting it quiets it until the next mark (30, 14, then 7 days before
the date).

A quarter's end is never a finding. When the first quarter ends, the brief counts to the second
one by itself.

### `MAP_PERIOD`

To review. A notes file in the skill holds a block stamped for another period than the config's
`period.id`. One finding for each such file: `source-map.md`, `kpi-map.md`, `lob-skills-seed.md`.
The brief does not use those notes. The check does not compare them row by row either, because
tracker item numbers are reused between periods: no `KPI_UNMAPPED` or `KPI_GONE` is reported
while `kpi-map.md` is another period's, and no `SEED_SKILL_GONE` while `lob-skills-seed.md` is.
Rebuild the file's block for the new period once that period's files exist (a skill change). Until
then the brief runs from the config and asks owners for what the notes would have told it.
Accepting it quiets it until the notes or the config's period change.

### `BLOCK_NEWER`

To review. A Doc has a dated heading newer than the block the brief reads. If the new block
replaces the old one, pin it instead: set the `period.blocks` key the finding names to its heading
and re-render the routine. If both stand, accept it. For the plan Docs, a later block that stands
beside the pinned one can be named in `period.blocks.plan_docs_also`, and is then never reported.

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

Rows are matched by tracker number. A row with no tracker number is matched by its whole metric:
its letters and digits, with case, width and punctuation set aside. So two metrics that share a
first word are two rows. A row whose Metric cell a merge left blank still counts when its
`Tracker #` is filled.

The map writes a metric with no tracker number by its name alone. On the sheet the owner may write
a unit, a basis or a floor in brackets after the name, and change it at any time; such a note can
hold a figure the skill must not print. So a dashboard row whose metric is a mapped metric's whole
name and then bracketed notes alone is that mapped row, when it is the only unmatched row written
so and no other mapped name claims it. A row that goes on in plain words, after the name or after
a note (`Runway months of payroll cover`, `Revenue (recurring) growth rate`), is another metric:
it is reported, and so is the mapped row it may have replaced. When two rows are written so after
one mapped name, or two mapped names fit one
row, nothing is paired: each is reported, and the map's names are made more exact.

### `KPI_GONE`

To review. `kpi-map.md` maps a row the KPI Dashboard no longer has. Remove it from the map, or
accept it if the dashboard is the one that is behind. Rows are matched as under `KPI_UNMAPPED`.

### `SEED_SKILL_GONE`

To review. `lob-skills-seed.md` names a skill that Atlas does not list. If it was renamed or
retired, correct the row. If the word is not a skill name, accept it.

### `CFG_KEY_UNKNOWN`

To review. The config has a key the example config does not, so no part of the skill reads it.
Remove it if it is left over from an earlier version, or accept it if it is kept on purpose. Three
kinds of key are never reported: a note (it starts with `$` or `_`), a kept pointer (it ends in
`_archived`), and any key in an open set: `sources.plan_docs`, because each period brings its own
LOBs, and `sources.livestream_upstream_folders`, because each livestream series has its own folder.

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

### The mail

The mail goes to the GM only when the result is not `clean`, at most once a week. `check_mail.py`
writes it from the run's findings (SKB-174), in 繁體中文 and in the house's HTML: inline styles, the
brand palette, Orange once, on the first card that needs a look first. Its subject keeps the English
prefix the Monday brief looks for, then counts the items: `[GM Knowledge Check] <week> · N 件先看 ·
N 件要你定 · N 件照建議就好`, each part only when it has an item. A read that was not checked counts
under 先看.

The findings sit on cards, as the decision-framework skill sorts decisions. A card holds one
finding, or every finding of one kind: per sheet or folder for new tabs and files, and per pinned
heading for newer blocks. A tab or a block that the skill's own files name, not the config, is a
card of its own, answered `改技能`, since the fix is a skill change:

| Group | Its cards | The owner's reply |
|---|---|---|
| 先看這裡 | what the brief reads now is wrong, or was not read: every finding to fix, and a period that has ended | the words on the card: `改設定 N`, or `改技能 N` for what the skill's files name |
| 只有你知道的事 | the answer turns on a fact only the owner holds, such as whether a file belongs to a later period | one reply for each answer, both on the card |
| 你來拍板 | a judgment that changes what the brief reads, or how | the words on the card |
| 點一下就好 | low impact, with a recommendation the session can carry out | `照建議做`, once, for the whole group |

Within a group the higher 影響 goes first. Every card carries its question, 影響 and 把握, the
recommendation, the items it covers, why, what happens if the owner goes the other way, and the
words to answer with (回信寫); the text form carries the same. A name with a character a screen
hides is printed spelled out, as the report prints it, and the card says so. A read that failed
says why, and a tab longer than its `max_rows`, or a read the check cannot use, is marked as one
that fails every week until someone acts. A finding's number is its place in the mail, the same in
the run's `mail.txt`, `findings.json` and `report.md`, so `接受 3–5` names the same items
everywhere. `findings.json` also records each finding's group and recommended reply (`ask`): that
is what `照建議做` does.

**Answering.** The owner replies to the mail, one card a line, in the words the cards print:
`接受 3–5`, `改設定 9–14`, `照建議做`. `/zynkr-gm learn` opens only what a search of Sent lists,
so mail from anyone else is never read, and runs `knowledge_check.py reply` on the messages as the
mail tool returned them, headers and all. `reply` reads a message only when it comes from the
address the check mail went to and was sent to that address, answers a mail (In-Reply-To, or a
subject that starts `Re:`), is not a forward, names the run's week in its subject, and does not
carry the check's own heading outside quote marks. A message whose recipients are not shown (a
thread view prints none) is left out, so the session opens each message by itself. It names each
message it leaves out. It reads the replies oldest first, so the owner can correct an answer by
replying again: the later word on a number wins, and `reply` says what changed. A line counts only
when it is reply words alone, a list mark allowed in front (`1. 接受 1–2`); the quoted mail under a
reply and everything below a signature line (`-- `) are not read. A reply word among other words
(`我不接受 3`) is unclear: the session asks about it. The owner's other lines are kept as notes,
and a number that such a line or a note names is held, whatever an answer says of it. `reply`
changes nothing. It prints each answer's numbers, checked against the run and each with its card's
line, with `照建議做` opened into its group's own answers. It holds back a number answered two ways
in one reply, and something to fix answered `接受`. It names the numbers the mail does not have,
and says so when no reply was read or none holds reply words. The session then carries the answers
out inside their gates (`SKILL.md` → *`learn`*). Replies are read only when the mail goes to the
account's own address, the default: a reply from another mailbox is not in this account's Sent.

**Which run a reply answers.** A mail's numbers are those of the run that sent it, and every run
numbers its findings anew. `reply --week <week>` and `report --week <week>` pick the run that sent
that week's mail. A run folder that sent a mail is kept 15 days from the send, past the 14 days the
Sent search looks back; when it is gone, `reply` says so, and the owner answers a fresh report. Words
the owner types in the session answer the report they read: `--typed` with `--run <its folder>`.

**A long mail.** Gmail shows about the first 102 KB of a message and folds the rest behind a link
at its foot. A mail whose HTML passes 100,000 bytes says so at its top, so the cards past the fold
are not missed.

**How the HTML gets out.** The session copies the mail's text form (`mail.txt`, the same cards as
plain text), as it copies every planned argument. The delivery's mail call carries the HTML under
`send`, and the guard, once the copy matches, hands the tool the plan's own subject with the HTML
body (`updatedInput`). Were the swap ever not made, the copied text goes out instead: still the
week's one mail, and the run's log line says `format=plain` in place of `format=html`. A run whose
hooks are older than the swap (a skill sync landed between its plan and its compare) sends the
text the same way, and its log line says `format=?`. The next run is whole again.

The English report, one finding a line with its fix, stays in the run's `report.md` on the laptop,
and `python3 scripts/knowledge_check.py report` prints it under the mail's cards.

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
| A run folder: plan, the run's copy of the hooks, saved results, guard log, report | `…/runs/<week>-<time>/` (the newest four are kept, `knowledge_check.keep_runs`, and one that sent a mail for 15 days from the send, so a reply can still be read against its numbers; they hold document text, so the folder is private to the user) |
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
