# QA recap mail (陪跑 mode, output 2)

A short mail to the learner after a class or a Q&A session, saved as a Gmail draft. The format is
the house recap mail: read `recap-mail.md` in this folder for the payload and its rules. This file
says what goes in for a 陪跑 session.

## Before writing

- The page is up to date first. The button links to it, so a mail written earlier points at old content.
- Recipients come from the learner notes, exactly as listed there. If they are missing, leave To
  empty and say so. Never take them from an earlier mail: those lists go stale.
- It is a new thread each time, never a reply on an old one.

## Running order

| Part | Payload | Content |
|---|---|---|
| Subject | not in the payload | 「AI 陪跑 <M/D> QA 整理：<takeaway>，<takeaway>」 (課後整理 after a class). Use the course's own name if the learner notes give one |
| Label | `label` | 「<course> · 第 N 週 QA · <M/D>」 |
| Opening | `greeting`, `intro` | One line of thanks, then what got done that day |
| What was built | `flow` | Only if a process was built or agreed on the call |
| Worth knowing | `options` | One or two answers that help beyond this session, each linked to its Q&A card |
| Correction | `text` | Only if the call said something wrong: what is right, and the source |
| Button | `action` | One, to that week's Q&A (課程回顧 after a class) |
| Next | `next_steps` | Grouped by owner. Each item has a deadline and, when there is one, a link |
| Close | `closing`, `signoff` | One line, then the name |

Leave out praise nobody earned, prices, anything about another client, and a list of every question:
the page has those.

## Making the draft

```bash
python3 scripts/render_recap_email.py <tmp>/recap.json --check
python3 scripts/render_recap_email.py <tmp>/recap.json --out <tmp>/recap.html
```

Then `mcp__google-workspace__draft_gmail_message(subject=…, body=<recap.html>, body_format="html",
include_signature=true, to=…, cc=…)`, with no `thread_id`. If this copy of the tool has no
`include_signature`, leave it out and tell the user the draft has no signature.

The claude.ai Gmail connector is not a substitute: it strips the background colours and rewrites the
links. If the Google Workspace tool cannot be reached, hand over the HTML file and say that no draft
was made. Never send. The payload stays in the temp folder.
