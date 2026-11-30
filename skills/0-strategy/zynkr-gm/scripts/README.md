# zynkr-gm scripts (Python 3 stdlib only — every script has `--help` and `--selftest`)

| Script | One-line usage |
|---|---|
| `extract_newest_block.py` | `python3 scripts/extract_newest_block.py <weekly-log.md> [--blocks N] [--json]` — newest N `## <Mon DD, YYYY>` blocks of the 營運每週彙報 dump (verbatim, or JSON with per-section text). `--heading TEXT` instead emits one section of any big doc (the VMS's `"H2 2026 alignment"`, a plan doc's `"2026-08-06 Refresh"` — name the dated heading, a bare `"Refresh"` matches a doc title) up to the next heading of its level; it also reads the harness's JSON-saved dump |
| `derive_state.py` | `python3 scripts/derive_state.py rows.json --today YYYY-MM-DD [--prev prev_rows.json] [--json]` — ENDS_SOON / OVERDUE / UNDATED / CHANGED / PROPOSE_DONE per tracker row + summary + per-owner rollup |
| `tracker_diff.py` | `python3 scripts/tracker_diff.py before.json after.json [--json]` — added / removed / changed (狀態·開始·結束·負責人·Priority) between two 「H2 專案項目」 snapshots |
| `kpi_locate.py` | `python3 scripts/kpi_locate.py values.json --tracker 1.03` or `--metric-substring Runway` — row + A1 cells (Actual / As of / Source) on the KPI Dashboard tab, columns resolved by header text |
| `render_routine_prompt.py` | `python3 scripts/render_routine_prompt.py --config config.json --template x.tmpl [--out f] [--check]` — fill `{{dotted.key}}` / `{{today_tpe}}` placeholders; exit 2 listing any unresolved key |
| `knowledge_check.py` | `python3 scripts/knowledge_check.py report` · `accept <n \| a–b>… \| --review` · `row [--week W]` · `plan --print` · `lint` — the weekly knowledge check (`learn`): plans the read calls, judges the results the hook saved, writes the report. `due` · `plan` · `compare` · `receipt` are the runner's own steps (`references/knowledge-check.md`) |
| `knowledge_hooks.py` | `python3 scripts/knowledge_hooks.py guard \| capture` — the two hooks of the check's unattended session: `guard` refuses every call the plan does not list (and every call it cannot judge: it ends 0 or 2, never another way), `capture` saves each result as the tool returned it. Claude Code calls them, from the copy `plan` puts in the run folder; nothing else does |
| `run_knowledge_check.sh` | `bash scripts/run_knowledge_check.sh [--now] [--no-deliver \| --rehearse] [--dry-run]` — the check's runner, started twice an hour by `com.zynkr.gm-knowledge-check.plist.tmpl`; `--no-deliver` prints a report and writes nothing |

Run all selftests: `for s in scripts/*.py; do python3 "$s" --selftest || exit 1; done`
