# The reply worker

The GM answers a brief by mail. `scripts/reply_work.py` turns that reply into work and stops where the charter
says (SKB-203).

## What happens to a reply

1. **Find it.** A session searches Sent and opens what it has not seen. A message counts only when it comes from the
   GM's address, goes To that address alone (a Cc does not matter), answers a brief, names the brief's week and is no forward.
2. **Cut out the GM's words.** The quoted mail, a copied question and the signature go. A signature is one block without an
   empty line that holds the GM's address and starts at a linked picture, or at the line `reply_work.signature` names. What
   stands under it, between the quoted lines or below a line of dashes stays: it is read as something the GM added.
3. **Read it twice.** Two sessions with no tools each split the words into pieces: a quote, a decision, actions. A quote
   that is not in the reply is dropped. Words no piece covers become a question.
4. **Box each action.** The script does this, by rule. The reader's opinion of the box is never asked.
5. **Write, check, log.**

| Box | What | When |
|---|---|---|
| write | 狀態 · 開始 · 結束 of one row | the GM's whole mail is plain (below), and both readings agree |
| wait | the same three columns in any other words, and always 負責人 · 協助者 | both readings agree on the value; it is listed with old and new, and written after the GM answers `<id> yes` (within 60 days) |
| draft | a mail to anyone | a Gmail draft with no recipient; the GM addresses and sends it |
| ask | everything else, and every doubt | the GM answers in words |
| look | research the GM asked for | needs a session |
| never | payments, contracts, hiring, pay, access, merging, the production database | the GM's own hands |

**A plain mail.** Nothing is written without a word unless every answer in the mail is one of the forms below, a bare option letter,
a name, or a courtesy ("yes", "thanks", 好). One sentence of any other kind, anywhere in the mail, may take an order back, so then every
cell waits. `<row>` is the tracker number or the item's whole name. It may be "it", or left out, only with an order (drop, pause,
reopen) under a card that asks to drop, pause or go on with that very row.

- `drop <row>` · `pause <row>` · `reopen <row>` · 「放棄／暫停／重開 <row>」
- `<row> done` · `mark <row> as done` · 「<row> 完成」 · 「把 <row> 改成暫停」. 「把 <row> 完成」 asks for the work, so it waits. So does a "done" that names no row.
- `<row> due Oct 15` · `<row> starts Oct 1` · 「<row> 結束 10/15」 · 「<row> 延到 10/15」. A day without a year is the next such day, at most 200 days ahead.
- One letter, alone: `B`, `Option B`, 「選 B」. The option's own text must then be one of these forms from end to end.

The list is short on purpose. A list of doubtful words was tried first, and a review got 「未完成」, "cannot drop" and "done tomorrow"
past it. Judging one answer at a time was tried next, and a second review took orders back in the sentence after. A plain mail still
waits when another reply came after it, when its week had two briefs and it does not say which one it answers, when its quoted part
has no `>` marks, and when an end would fall before its start. A `yes` costs the GM a line. A
wrong write costs trust.

## What the GM can answer

Each on a line of its own, in a reply to any brief: `<id> yes` (可以, 好) · `<id> undo` (退回) · `hold`. A second reply to the same
brief gets ids of its own (`W47r2-2a`), and an id the GM has seen is never used again. `hold` reaches
every reply that is not worked yet, also an earlier one. `hold` as the answer to a card is an answer. The ids are in the
strip above the next brief, in the decision log and in the report. An id without its last letter means every action
of that answer.

## When it writes nothing

- `reply_work.enabled` is not `true`. Only `--rehearse` runs then.
- The charter's boxes are not the ones whose `sha` the config holds. Read the new boxes against the table above, change
  the script if they differ, then record the `sha` a rehearsal prints and run `resume`.
- The charter cannot be read. The run is tried twice more; the third prepares its report and stops.
- The GM said `hold`, or two writes were undone in 30 days. `resume` lifts both and works what was only prepared.
- The decision log already holds the reply: a session worked it by hand.

An `undo` is carried out even then. The next brief shows only what is in the decision log, so for a reply that was prepared,
interrupted or given up on, the worker puts a notice on the Mac's screen and a line in `work.log`. `resume` looks 45 days back.
A cell a newer reply changed is not overwritten by an older one: that waits for a `yes`.

## The fence

- **Hands** make the planned calls and nothing else. `reply_hooks.py guard` refuses any other call, a second time of the
  same call, and a write whose row does not hold what the plan read. The session sees none of what it fetches.
- **The reader** has no tools, no connectors and no settings (`--tools ""`, `--strict-mcp-config`).
- **At most once.** A reply is marked before the first write. A run that dies after that is reported as interrupted at the
  next look and is never repeated. Its planned cells, also those of a `yes`, were noted first, so `<id> undo` works on them; the
  rest of that reply (drafts, questions, the log) is not picked up, and its report says so; compare the tracker with that
  run's `plan.json`.
- **Not covered:** a people chip or a link inside a cell it writes, which `undo` puts back as plain text (a formula is never
  overwritten); an order the GM takes back in a mail sent after the look, or by any other way than a reply; the tools the GM's own
  Claude Code settings allow for every session, should the hooks not load
  (`knowledge-check.md` → *What the fence does not cover*).

Run folders under `~/.local/state/zynkr/gm-reply-work/` hold private text; the newest `keep_runs` stay. The two exported
sheets are deleted as soon as they are read. `memo.json` there is what stops a reply from being worked twice: never
delete it while the worker is on.

## Install, on the GM's word

1. Fill `reply_work` in the private config with `enabled: false`. Set `since` to today. When the GM's mail signature has no linked
   picture, put its first line in `signature`; without it the signature is asked about each time and every cell waits.
2. `python3 scripts/reply_work.py run --rehearse --week W<ww>` on the last few replies. Read what it would do. Record the
   `sha` it prints.
3. Re-render and update the Monday routine, so that the brief opens with the strip.
4. Fill `__HOME__` in `com.zynkr.gm-reply-work.plist.tmpl`, save it to `~/Library/LaunchAgents/com.zynkr.gm-reply-work.plist`
   and load it. Set `enabled: true`.
5. After the first real reply, read `work.log` and that run's `guard.log`.

To stop it: `enabled: false`, or the word `hold`.
