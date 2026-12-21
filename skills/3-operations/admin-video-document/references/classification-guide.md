# Classification guide — where each recording goes

This is the cheat-sheet for Step 3 of `admin-video-document`. The destination
sub-folders are **discovered at runtime** (they may change), but this maps the
folders kept in the recording inbox to the kind of recording that belongs in
each. The folder names below are an example taxonomy — adapt to whatever
sub-folders the inbox actually contains. Classify primarily from the **Gemini
Notes content**; fall back to the title heuristics below.

## Folder → what belongs there

| Folder | Put here when the recording is about… |
|---|---|
| `[0] Strategy & planning` | Company direction, product strategy, roadmap, OKRs, hiring direction (CTO/leadership), 30/60/90 planning |
| `[1.0] Marketing` | Content writing, 內容策展, newsletter, Notion/Buffer publishing, NotebookLM repurposing, 流量變現 |
| `[2.0] Sales & consult` | Sales process, 簡報故事線, product demos for prospects, consult/pilot sessions, 陌生開發 |
| `[3.0] Operation process` | Internal SOPs / operations: 活動安排, 歸檔流程, taxonomy, follow-up, payment links, calendar ops, 履歷健檢步驟, 商業漏斗 — for a team with no SOP folder outside the inbox (below). Where there is one, this folder takes nothing new |
| `[4.0] Course design` | Course/lecture content, 寫作課, teaching material, 指令工程教學, Custom GPT 教學 modules |
| `[5.0] Development knowledge` | Product/engineering knowledge: 資料結構, 設計方法論, FE/BE/DB 流程重構, 技術架構, input/process/output, MVP demos of the product |
| `[5.1] Discovery & design` | Product discovery, user research, design exploration sessions |
| `[5.2] AI assistant go-to-market` | GTM for the AI assistant product specifically |
| `[7.0] People` | 1:1s and people conversations — internal partner/coaching catch-ups (NOT a client engagement → that's Consult, see below; NOT a team-wide meeting) |
| `[8.0] Weekly meeting` | Recurring **internal** team/partner meetings — `Team Weekly Meeting`, a partner weekly, `Team Weekly Meeting (Read only)`. ⚠️ A partner-weekly / `<Name> / You` title can actually be a **client** meeting — if the Notes are about a prospect/pilot/proposal, it goes to `Consult`, not here. |
| `[2.0] Sales & consult/Consult` (nested) | **Client / consulting engagements** — a specific external client's meeting, demo, pilot, or proposal session. Files here are numbered `[N] <Client> (...) - <date>` (video) + `[N] <Client>_<transcript/notes>` (companion), e.g. `[1] 範例科技 (Pilot Round) - 2025/08/29`. **Stack up to the next `[N]` and rename** (Step 5 numbering rule). Cross-check the Video Index: a name already filed under Sales & consult is a client, not a `[7.0] People` 1:1. |
| `[@] AI Writing` | AI 寫作課直播回放 / writing-course livestream replays |
| `[@] AI 助理實作` | Hands-on AI-assistant build-along sessions |
| `[@] AI 職場應用八週陪跑` | The 8-week workplace-AI cohort program recordings |
| `[@] 職涯升遷＋海外求職` | Career-progression / overseas job-search content |
| `[@] SRT file` | Loose `.srt` subtitle files **only** when they have no parent video to ride along with |
| `[5.0] 流程與 SOP` — **outside the inbox, optional** (below) | The same internal SOP recordings, for a team that keeps its process documents in a folder outside the inbox |

## Outside the inbox: the SOP folder (optional)

Some teams keep their process documents in a folder outside the recordings inbox and file internal
SOP recordings (how one of their own processes runs) there, next to the documents. In this example
taxonomy that folder is `[5.0] 流程與 SOP (Process & SOP)`, since 2026-12-20: the inbox's older
`[3.0] Operation process` takes nothing new, and what is already in it stays. A team without such a
folder leaves this section out and files SOP recordings in its process sub-folder (the `[3.0]` row
above).

The folder is not a child of the recordings root, so Step 1's listing does not show it. Step 1
finds it by name at run time, never by id, with `mcp__google-workspace__search_drive_files`, query
`name contains '<its name>' and mimeType = 'application/vnd.google-apps.folder' and trashed = false`
(here `name contains '[5.0] 流程與 SOP'`). The same folder serves the Fireflies reconcile (Step 1b),
the classification (Step 3) and the move (Step 5); the gate shows it as `<its name>（收件匣外）`.

- **One match** → that folder.
- **More than one** → Step 1b looks in each; ask at the gate which one to file into.
- **None** → ask at the gate for its link, or whether this run files SOP recordings in the inbox's
  process sub-folder.

## Title heuristics (fallback when there's no Notes Doc)

- `Team Weekly Meeting…` / a recurring partner weekly → `[8.0] Weekly meeting`
- `<Name> <> <Name>` / `<Name> / <Name>` (two people) → `[7.0] People` — **unless** that name is a client (check the Video Index for the name under `[2.0] Sales & consult`, or Notes read like a prospect/pilot/demo) → then `Consult` and renumber
- A partner-weekly / generic title whose Notes are clearly about **one external client's** business, demo, pilot, or proposal → `[2.0] Sales & consult/Consult` (renumber `[N]`)
- Contains `Demo` / `演示` / `MVP` of the product, framed for a prospect → `[2.0] Sales & consult`; framed as how-it-was-built → `[5.0] Development knowledge`
- 寫作課 / 寫作助理 / Custom GPT 教學 → `[4.0] Course design` (or `[@] AI Writing` if it's a livestream **replay**)
- 技術架構 / 資料結構 / 流程重構 / 方法論 → `[5.0] Development knowledge`
- NotebookLM / Buffer / Notion 內容 / 業配 / 電子報 → `[1.0] Marketing`
- 歸檔 / taxonomy / SOP / follow up / 付款連結 / calendar → the SOP folder outside the inbox when the team keeps one (here `[5.0] 流程與 SOP`, above), else `[3.0] Operation process`
- 公司方向 / 產品方向 / CTO / 30-60-90 → `[0] Strategy & planning`

## Confidence rubric

- **高** — Notes content clearly matches one folder's purpose.
- **中** — Title + partial Notes signal point to one folder, but it's plausibly two.
- **低** — Title-only guess (no Notes Doc), or genuinely ambiguous.

When confidence would be 低 *and* no folder is a decent fit, raise a
**🆕 新資料夾 proposal** instead of forcing a poor match — the user approves it at the gate.
