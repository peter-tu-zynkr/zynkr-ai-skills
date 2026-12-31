# Course page update (陪跑 mode, output 1)

What to write into the learner's course page after a class or a Q&A session, and how to change the
page without touching anything the learner wrote.

## Which parts change

Read the whole page first: how a week is laid out, which tabs it has, and where the learner hands
work in. Follow the page's own markup and class names. Never redesign it.

| Part | What it holds | Source |
|---|---|---|
| 課程回顧 | What was agreed, the recording and slides, what was built in class, the main points, how it links back to the learner's own process, the next session | Transcript, slides |
| 作業說明 | Every section of the instructor's own homework page for that week, with only the examples changed to the learner's | The instructor's homework page |
| Q&A | One card per question: question, status, answer, where and when it was asked | Transcript, mail |
| 批改與建議 | See `homework-review.md` | The submission |
| Status | Sidebar state, the date at the top, the next step, the 待辦 page | What changed above |

After a Q&A session, the usual change is Q&A, status and 待辦. After a class, it is 課程回顧,
作業說明, Q&A and status. A part with no source this time stays as it is.

## Rules

1. **A submission box is never edited.** Find every box where the learner writes or pastes work, and
   list them before writing. No edit's `old_text` may contain, start in or end in one. If it is not
   clear whether a block is the learner's, treat it as theirs.
2. **Quotes are verbatim**, cleaned of filler only, and do not say who spoke.
3. **A Q&A card states what is known.** 已回答 needs an answer from the transcript, a mail or the
   vendor's own documentation. Anything else is 測試中 or 待確認, with the next step. Count the cards
   again after adding any; the total on the page must match.
4. **A correction is written as one.** When the call said something the vendor's documentation
   contradicts, the card gives the right answer, links the page checked, and says it corrects what was said.
5. **Links go to the learner's version.** The student slides, never the instructor's. A recording is
   linked only when the user says it may be shared.
6. **One learner's page never mentions another client**, by name or by a detail that identifies them.
7. **A process drawing** is made with `ops-workflow-design` and passes its checks. A short row of
   steps already in the page's own style is not a drawing.

## Preview, then publish

1. Build a separate preview page, private to the user, with only the changed parts. Mark each one
   新增 or 修改, and for a 修改 show the old text beside the new.
2. Give the user the link and stop. No version of the course page is published before their yes. A
   yes covers what the preview showed; a later change goes back into the preview.
3. After the yes, read the course page again. If its version is newer than the one the preview was
   built from, compare first: someone may have handed in work since.
4. Publish with small replacements (`edit_version`, `base_version` set to the version just read),
   not by sending the whole page. Pass `shared_live` when the tool asks for it.
5. Read the page back. Every submission box must read exactly as it did in step 3, and the counts,
   dates and links must be right. If a box differs, say so at once and give the version to restore.
6. Tell the user that guests from outside keep seeing the old version until the user moves the shared
   version forward in the page's share menu.
