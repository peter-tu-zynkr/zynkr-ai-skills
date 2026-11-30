# The weekly loop's private config

One file, read by all four skills of the loop: `zynkr-ops-weekly`, `ops-weekly-doc`,
`ops-weekly-tracker` and `project-manager` (SKB-091).


- **Private. Never commit.** The real file holds a Doc id, a Chat space id, six permanent Google
  user ids and everyone's email. This repo is public, so only the placeholder
  `config.example.json` lives here.
- Location: `~/.config/zynkr/ops-weekly.json` (override with `ZYNKR_OPS_WEEKLY_CONFIG`). Create
  it by copying the example and filling every `<...>`.
- Loaded at Step 1 of **every** run. A missing or still-placeholder value → **fail loud**
  (`config: doc.id unset`). Never guess an id: a wrong Doc id writes a bot block into somebody
  else's file, and a wrong space id posts the Wednesday chase to the wrong room.
- `google_account` is the account every Google call is made as. `owner_account` (optional, `SKB-170`)
  is the owner's own address, and is set only when another account runs the loop for them, a bot
  user say. With it:
  - the owner gets the missed-beat notice and the recap's `owner` audience, and a copy of each mail
    that goes to the team address;
  - the 【週結】 names the owner as the one whose reply decides, and `apply` counts a reply from that
    address only. The running account's own messages in the thread are its confirmations, never a
    reply, and a confirmation in the owner's name is not one;
  - the Sales Pulse is still read in the running account's Inbox, so that account must be on the
    team's mail list, and it needs its own access to the Doc, the Ledger, the tracker and the harvest
    folder.

  Leave the key out when `google_account` is the owner: every beat then behaves as it did before the
  key existed.

  Each of the two must be one plain address: letters, digits and `_ + - '` before the `@`, with single
  dots between them, then a domain of letters, digits and hyphens with a dot in it, where no part
  starts or ends with a hyphen. The spaces around a value are dropped, and the address is read in
  lower case, however the config spells it. Anything else is refused when the config is loaded, never
  guessed around: a display name, two addresses, a double quote, or a character nobody can see. The
  refusal names what cannot be there without repeating the address; a zero-width space that came
  along with a paste shows as `U+200B`. A wrong owner would be mailed the notices, and the real
  owner's reply would count for nothing: it is compared with the address each message came from. A
  `google_account` that is not exactly the address finds no credentials where the Google connector
  keeps them in one file per account, named by the address (its default). On Linux that file's name
  must be in lower case too. project-manager's runner reads the two keys by the same rule before it
  mails a missed-beat notice, and stops when they name nobody.
- `space.id` **must** carry the `spaces/` prefix. A bare id is rejected by `get_messages` with a
  pattern error — this is the first thing to check when a sweep returns nothing.
- `doc.archive_tab_id` must be a **tab in the same Doc**, not another file. `carryover.py` reads
  every tab as one stream to compute `↻N週`; moving history to a separate document resets every
  streak to zero. Verified 2026-09-15 by simulating
  3 live + 31 archived sections: 46 sections compared, **0 streaks changed**. Unset → `tidy`
  fails loud rather than deleting blocks it cannot archive.
- `harvest.output_folder_id` (SKB-094) is the Drive folder the Wednesday weekly-insights routine
  writes each person's `harvest-<person>.md` into. `collect` reads it; no beat writes it. Since v4
  no beat reads the owner's private `~/.claude/weekly-insights` folder, and the guard still refuses it.
- `meeting.calendar_title` is how `minutes` finds the meeting's transcript: that title on that
  date, never "the latest". Rename the calendar event and this changes with it.
- `routine.notice_from` (SKB-070) switches on `project-manager`'s the missed-beat mail to the owner from that ISO
  week. Set it to the week you install: an earlier week holds beats that predate their own code
  (the v4 beats did not exist before 2026-W45) and each would be reported as missed.
- `chat_ids` is the only hardcoded map, by necessity: Chat exposes **no email field at all**, the
  Doc exposes email with no user id, and the People API resolves the id but returns no name or
  email for domain profiles. Everything else — which department belongs to whom, who receives the
  recap mail — is read from the Doc's owner chips at run time.
- **Two key forms, and you need both.** The MCP renders a sender as a **display name** when that
  person is in the account's personal Contacts, and as `users/<21-digit id>` when they are not.
  So the same space yields a mix — verified 2026-08-24, where three of six reporters came back as
  names and three as ids. Key each person by the form their messages actually arrive as; keeping
  both entries is harmless and means nothing breaks the day somebody is added to Contacts.
- To pin an unknown id: find where someone **@-mentions a name in a thread** and see which id
  replies in that same thread. @-mentions render as names even when the sender does not.
- Adding a person: add their `chat_ids` row **and** put their chip on a Doc heading. Only the
  first is a code change; the second is what actually routes them.
- Removing a person: take them off the harvest routine's roster (`~/.config/zynkr/harvest.json`,
  `SKB-094`). `collect` reads and chases the people in that routine's run file, never `reporters`.
  Drop them from `reporters` too, the addresses a `team` recap goes to when `routine.recap_to` is
  not set. Old Doc sections keep their chips — that is history, leave it.
- Rotate: when the Doc is renamed or moved, or a trigger is recreated, edit only this file. No
  skill file changes.
- `sources.ledger.id` is the machine-owned Weekly Ledger (`SKB-044`, `ledger.md`). It must never
  equal `sources.main_tracker.id`; `ledger.py` refuses when it does. `sources.ledger.epoch_week`
  is the ISO week of the first snapshot, and **it never changes afterwards**: every week's rows in
  the Ledger are computed from it.
- `sources.main_tracker.cycle` (e.g. `2026H2`) labels whose item numbers these are. When the next
  half-year's tracker reuses `1.03`, a new cycle keeps the two apart in the Ledger.
- `routine.recap_to` and `routine.weekly_to` are the team address the Monday recap and the Friday
  【週結】 go to. Until `recap_to` is set, `routine.recap_audience` decides who receives the Monday recap: `owner` (the owner alone: `owner_account`, or `google_account` when that key is absent) or
  `team` (every address in `reporters`). A missing or unknown value means `owner`, so the team only
  ever receives a recap the owner switched on.
- `routine.skills_block` (optional, `SKB-110`): `true` turns on the skill-update lines. The Wednesday
  `collect` then records Atlas's `list_installs` in the Ledger's `Skills` block, and Monday's recap
  lists the skills whose approved version moved, came in or left, under 技能更新. It needs the
  `zynkr-atlas` MCP server, `gh` signed in with read access to the workbench, and the SKB-110 Ledger
  setup (`references/ledger.md`). It is off when missing or anything but `true`.
- `routine.name_aliases` (optional) maps a name the Sales Pulse writes to the roster's spelling,
  e.g. `{"Fish": "Ding Huan Wu"}`. A first name that matches one roster name (`Peter` →
  `Peter Tu`) needs no alias. In `collect` it is read as that person only when no other harvest file
  already is them (`SKB-128`).
- `routine.recap_team_from` (`YYYY-MM-DD`, optional) sets that switch ahead of time: with
  `recap_audience: team`, recaps before that Monday still go to the owner alone, and the team gets
  the recap of that Monday onward. A date that cannot be read keeps the recap with the owner.
- `routine.apply_mode` decides what `apply` does with an approved change: `shadow` records the
  decision in the Ledger and writes nothing to the Main Tracker; only the exact value `live` writes
  the approved changes. Anything else, or nothing, means `shadow`.
- `routine.sheets_credentials` (optional) is the Google OAuth file (the `authorized_user` JSON the
  Google Workspace MCP server keeps) that `ops-weekly-tracker`'s `notes_append.py` refreshes a token
  from, for the one write the MCP tools cannot make without losing links: a line appended to a
  備註 cell. Missing means `~/.google_workspace_mcp/credentials/<google_account>.json`. Nothing from
  it is ever printed.
- Rehearsal: a copy of this file whose `sources.ledger.id` points at a throwaway Ledger, passed
  with `ZYNKR_OPS_WEEKLY_CONFIG`. Delete both afterwards.
