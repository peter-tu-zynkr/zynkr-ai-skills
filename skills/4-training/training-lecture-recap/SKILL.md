---
name: training-lecture-recap
description: "Turn a video file or transcript into a reader-friendly lecture recap structured into five fixed sections — Summary, Theme, Q&A, Tools, Call to Action — while strictly avoiding any reference-outline detail leakage. Also has a 陪跑 mode for coaching learners who have their own course page: after a class or Q&A it prepares the course page update, a QA recap mail draft and the homework review. Use it when the user says '整理這場講座', '講座回顧', '陪跑課後整理', '整理某某第 3 週', '寫 QA 整理信', '批改這週作業'. It never sends mail, and the page changes only after the user approves a preview."
category: training
project: training-lecture-recap
platform: claude
status: Done
visibility: public
author: Peter Tu
sheetId: "4.08"
originalName: "處理影片回顧"
input: "A Fireflies meeting (preferred), a video file or URL, or a transcript. 陪跑 mode: the learner's course page, the week, and the transcript or the submitted homework."
process: "Get a clean transcript, map it to the five sections, then render the recap. 陪跑 mode: check facts, write the page update and review as a private preview, publish after a yes, then draft the mail."
output: "A recap with five sections: Summary, Theme, Q&A, Tools, Call to Action. 陪跑 mode: a course page update, a QA recap mail draft and a homework review."
synergy: []
connectors: ["fireflies", "google-drive", "gmail", "claude"]
house-style: bound

---

# Lecture Recap Writer

```bash
npx skills add https://github.com/peter-tu-zynkr/zynkr-ai-skills --skill training-lecture-recap
```

Turn a recorded lecture, livestream, or workshop into a publishable five-section recap. Use this skill when you have a video or transcript and need a reader-friendly summary in the canonical Zynkr recap format. **Different from sibling skills**:
- `training-lecture-transcript` polishes the raw transcript itself (preserves every line).
- `training-process-video` produces four parallel workstreams (an event-recap Doc, a Q&A knowledge-base diff, lecture-note proposals and content-idea seeds) — not a single doc.
- `training-lecture-recap` (this skill) produces **one** narrative recap doc with five fixed sections.

In 陪跑 mode this skill updates one learner's course page instead of writing a recap.

---

## Pick the mode

| Mode | When | Do |
|---|---|---|
| **講座回顧** (default) | A lecture, livestream or workshop for an audience: 「整理這場講座」 | Steps 1–5 below |
| **陪跑** | A coaching learner with their own course page: 「整理某某第 3 週」, 「寫 QA 整理信」, 「批改這週作業」 | [陪跑 mode](#陪跑-mode), and skip Steps 1–5 |

If the request fits both, or names neither a lecture nor a learner, ask which one. Do not guess.

---

## Step 1 — Collect inputs

Ask the user for:
1. **Source** — one of:
   - **A Fireflies meeting (prefer this)** — a meeting id, an
     `app.fireflies.ai/view/<id>` URL, or just the title and roughly when it ran
     ("上週那場 Claude Code 講座"). Anything Fred sat in on is already transcribed,
     so this skips the whole transcription step below. Resolve with
     `mcp__fireflies__fireflies_search(query="keyword:\"Claude Code\" from:2026-09-01")`
     and confirm the row by title + date before fetching.
   - Video file (`.mp4`, `.mov`, `.m4a`, `.wav`)
   - Video URL (YouTube, Vimeo, etc.)
   - Transcript text (paste or file path)
2. **Lecture context** — speaker name, topic, target audience (1–2 sentences)
3. **Recap outline** (optional) — a reference structure or session outline if available

Store as `SOURCE`, `CONTEXT`, `OUTLINE_REF` (may be empty).

---

## Step 2 — Get a clean transcript

Branch by input type:

- **Fireflies meeting** → `mcp__fireflies__fireflies_get_transcript(transcriptId="<id>")`.
  Returns speaker-labelled, timestamped sentences already — no ASR pass needed, so
  go straight to the cleanup below. `mcp__fireflies__fireflies_get_summary` also
  gives keywords and action items, handy for the Q&A and Call-to-Action sections.
  ⚠️ Free plan = **50 API requests per day**, one per call — search once, fetch once.
  ⚠️ `audio_url` / `video_url` come back empty on the free plan; text only. If the
  recap genuinely needs the media, fall back to the Video file branch.
- **Already a transcript** → proceed to Step 3
- **Video file** → get a transcript first: upload it to Fireflies if the plan allows it, or use the user's preferred ASR tool (`training-lecture-transcript` does the cleanup pass)
- **Video URL** → ask the user to download or provide the transcript; this skill does not fetch external media

Once you have raw transcript text:
1. Remove obvious filler words (嗯、啊、那個、就是, "um", "uh", "like")
2. Normalize speaker labels if present
3. Preserve direct quotes from the speaker — these become Q&A material

Store as `CLEAN_TRANSCRIPT`.

---

## Step 3 — Map content to the five sections

Walk through `CLEAN_TRANSCRIPT` and bucket content into the five canonical sections. Strict rule: **if a reference outline was provided in `OUTLINE_REF`, use it only to structure section order — never copy detail text from the outline**. Detail comes from the transcript only.

### Section structure

**1. Summary (摘要)** — 2–3 sentences capturing the lecture's central message. Reader-friendly, third-person.

**2. Theme (主題)** — The lecture's argument or framework. 3–5 bullets, each one main point with a one-sentence explanation drawn from the transcript.

**3. Q&A** — Either:
   - Actual audience Q&A from the recording, OR
   - Inferred Q&A: pull 3–5 questions a reader would likely ask, then answer them using direct quotes from the speaker.
   Format: `Q: ... / A: <quote or paraphrase from the lecture>`

**4. Tools (工具)** — Concrete tools, frameworks, books, or references the speaker mentioned. Bullet list with one-line context per item.

**5. Call to Action (行動呼籲)** — 1–2 sentences. What does the lecture invite the reader to do next? Pull from the speaker's actual closing remarks if present; otherwise infer the most natural reader action.

---

## Step 4 — Output

Render in zh-TW unless the lecture is in English (then English). Use this template:

```
# 講座回顧：<lecture title>

> Speaker: <name>  ·  Audience: <audience>

## 摘要 / Summary
<2–3 sentences>

## 主題 / Theme
- **<point 1>** — <explanation>
- **<point 2>** — <explanation>
- **<point 3>** — <explanation>

## Q&A
**Q:** <question>
**A:** <answer drawn from transcript>

(repeat 3–5 times)

## 工具 / Tools
- **<tool name>** — <one-line context>

## 行動呼籲 / Call to Action
<1–2 sentences>
```

---

## Step 5 — Quality checks before delivery

Before handing the recap to the user, verify:
- [ ] Summary is 2–3 sentences a reader takes in at a glance
- [ ] Theme has 3–5 bullets, no overlap with Summary
- [ ] Q&A pulls from actual transcript content, not invented
- [ ] No detail copied verbatim from `OUTLINE_REF`
- [ ] All speaker quotes are accurate (paraphrase if you can't preserve verbatim)
- [ ] CTA is concrete and actionable, not generic

---

## Rules

- Never invent statements the speaker did not make
- Never copy reference outline text into the body — outline is for ordering only
- Always preserve the speaker's voice — if they're casual, the recap is casual; if formal, formal
- Filler-word removal is editorial — do not change meaning
- When uncertain about a fact mentioned in the lecture, mark with `[unclear in source]` rather than guessing

## 陪跑 mode

For one learner, or a few who share a course page. Three outputs, together or one at a time:

| Output | How to write it | Where it ends up |
|---|---|---|
| Course page update | `references/course-page-update.md` | The learner's page, after the user's yes |
| QA recap mail | `references/qa-recap-mail.md`, rendered as `references/recap-mail.md` says | A Gmail draft |
| Homework review | `references/homework-review.md` | The 批改與建議 part of the page, after the user's yes |

Do only what was asked. 「批改這週作業」 needs no transcript and writes no mail. Read the reference file
for each output before writing it; if it is not in this skill's folder, the install is incomplete, so
say so and stop.

1. **Collect.** The course page link, the week, and what the output needs: the class or Q&A transcript
   (Fireflies as in Step 2 above, or the meeting's file in Drive), the student slides, that week's
   homework brief, the submission. Name anything missing and leave out the part that depends on it.
2. **Check the facts.** For each product feature, plan or limit said on the call that will be repeated,
   open the vendor's own page. List what was said wrongly; the page and the mail correct it.
3. **Write the page update and the review as a private preview.** Changed parts only, each marked 新增
   or 修改. Give the user the link, then stop.
4. **Publish after the user's yes.** Not before, and only what the preview showed. Then read the page back.
5. **Draft the mail**, after the page is live, because its button links there. Never send it.
6. **Report** what changed, what was left out and why, and what only the user can do: move the page's
   shared version forward, check the recipients, send the mail.

**Never, in this mode:** edit a box that holds the learner's own submission · send mail · share a
recording · name one client on another's page or mail · copy a link that carries an access key · put
learner data (names, addresses, page links, transcripts, homework, reviews) in a git repo, an issue or a PR.

## Configuration

陪跑 mode reads **learner notes**, one entry per learner. They hold names and addresses, so they never
ship with this skill.

- **Where:** the runner's own project memory or a private file the runner names. There is no Zynkr default to look up.
- **What an entry holds:** course page link · course name · session schedule · mail recipients (To and
  cc) · where recordings and transcripts are · which slides are the student version · sharing rules.
- **If it is missing:** ask for the page link. Leave the recipients empty and say so. Never fill either from an old mail.
- **Read on every run.** Nothing from it is copied into this skill.

## House style

Writing style is **not owned by this file**. The house voice lives in two Google Docs under
`[@] 寫作指南` (`12DBdFz3SK22ie9im_ThFMI7IBRXsTZsV`), read at runtime:

- 《[2.0] Zynkr 通用風格指南 House Voice》 `10bOIQwRm9Pxwgct4hlwCwK_B4Pipai1HqBPZKzyRHSE` —
  the universal core, plus the addendum for this surface
- 《[3.2] 禁用詞清單 Forbidden Words》 `1N5sHLP4qzmmhpCGsi6KElxi1z0MFe4QZ0Q_35T10Uyg`

Read both before producing client- or reader-facing text, and scan the draft against 《[3.2]》
before handing it over. If Drive is unreachable, say so in the output rather than proceeding
unchecked. Never re-implement either list inside this file.
