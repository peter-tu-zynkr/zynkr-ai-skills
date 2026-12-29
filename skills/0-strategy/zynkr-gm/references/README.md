# references/ — runtime reading for zynkr-gm

| File | Read when |
|---|---|
| `source-map.md` | step 0 of every run — which doc/tab/section is authoritative, precedence, ⛔ deprecated paths, how to read big docs, and one period's notes on its own files |
| `derived-state-rules.md` | `progress` step — ENDS_SOON / OVERDUE / UNDATED / STALLED / PROPOSE_DONE / DIRECTION_UNLABELLED, priority weighting (mirrors `scripts/derive_state.py`) |
| `kpi-map.md` | `kpi` step — one period's KPI Dashboard rows (AUTO/SEMI/HUMAN, fetch sketches), then the runway rule and the write rule, which hold in any period |
| `lob-skills-seed.md` | when a next step needs an instrument — one period's LOB → instrument-skills annotation + gaps (not a registry), and who owns which weekly |
| `knowledge-check.md` | `learn` — the weekly knowledge check: how a run works, the pinned-block table the script reads, every finding and its fix, install steps |
| `reply-work.md` | the GM answered a brief — what the reply worker does alone, what waits, how to rehearse, install and stop it |
| `config.example.json` + `config.README.md` | first install, and every switch to a new period — schema of the private `~/.config/zynkr/gm.json`; never commit the real one |
| `brief-template.md` · `routine-prompt.tmpl` | authored separately — weekly/monthly brief shape and the cloud-routine prompt template |

No file here contains a real Drive ID, trigger ID or email; all resolve through the private config.

No rule here names a half, a quarter or a tracker item either: the period comes from the config's
`period` block. Three files keep one period's notes, each inside a block marked
`<!-- period:start <id> -->` … `<!-- period:end -->`: `source-map.md`, `kpi-map.md` and
`lob-skills-seed.md`. A block is used only while its `<id>` is the config's `period.id`.
`knowledge_check.py lint` holds the rule (`knowledge-check.md` → *No rule names a period*).
