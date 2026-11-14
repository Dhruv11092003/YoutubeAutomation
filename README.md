# The Hidden Mind — self-learning content engine (Part 19)

This turns the Shorts pipeline into a feedback loop. Each published video is linked to every creative choice that
produced it. Its YouTube performance is collected at the same ages (24h, 72h, 7d, 28d). The engine learns carefully
from the results and updates `data/strategy.json`, which the next video's plan is built from. The guardrails on
originality, research, advertiser suitability, copyright and disclosure are protected, and learning cannot weaken them.

The core runs on the Python standard library only. Live YouTube collection needs `pip install -r requirements.txt`
(see `docs/YOUTUBE_ANALYTICS_API.md`).

## Quick start

```bash
python hiddenmind.py init          # database + default strategy (v1)
python hiddenmind.py simulate      # SYNTHETIC 30-video acceptance demo → reports/synthetic_demo/
python -m unittest discover -s tests -v
```

## Per-video workflow

```bash
python hiddenmind.py plan                                            # data/next_video_plan.json (read by script/storyboard stages)
python hiddenmind.py submit data/productions/P0007/manifest.json      # editorial + monetization gate (before render)
python hiddenmind.py resolve-review P0007 approve --reviewer me --note "..."   # only if routed to needs_review
python hiddenmind.py mark-rendered P0007 renders/P0007.mp4
python hiddenmind.py approve-upload P0007 --reviewer me --checklist-confirmed
#   → upload MANUALLY in YouTube Studio
python hiddenmind.py register --production P0007 --video https://youtube.com/shorts/XXXXXXXXXXX
python hiddenmind.py collect                                         # daily (cron); only due snapshots
python hiddenmind.py import-csv "Table data.csv" --as-of 2026-11-20  # Studio-only metrics
python hiddenmind.py learn                                           # weekly: analysis → strategy → reports
```

Other commands:

- `strategy show|history|rollback N`
- `approvals list|approve|reject ID` (Level-3 items)
- `experiment list|propose|start`
- `missed` (snapshots to import from CSV)
- `add-metrics VIDEO LABEL '{json}'`
- `policy-check [--fetch] [--mark-verified]`

## Layout

| Path | What |
|---|---|
| `pipeline/youtube_data.py` | Read-only Data API v3 + Analytics API v2 client; metric availability map |
| `pipeline/analytics.py` | Snapshot schedule/collection, derived metrics, retention-curve diagnostics |
| `pipeline/performance_import.py` | Register uploaded video ↔ production; Studio CSV + manual import |
| `pipeline/db.py` | SQLite schema (append-only snapshots enforced by triggers) |
| `pipeline/learning.py`, `stats.py` | Baselines, shrinkage, cohorts, outliers, ridge adjustment, confounding |
| `pipeline/strategy.py` | Strategy file, bounded adaptation, governance levels, versioning, rollback |
| `pipeline/experiments.py` | One-variable controlled experiments |
| `pipeline/planner.py` | Next-video plan + content calendar from the strategy |
| `pipeline/guardrails/` | Originality, research, advertiser, copyright, disclosure, editorial gates |
| `pipeline/reports.py` | `reports/weekly_performance_report.md`, `monthly_strategy_report.md`, `dashboard.html` |
| `config/learning_config.json` | Every threshold (conservative defaults) |
| `config/policy_sources.json` | Official policy pages to re-verify every 30 days |
| `simulation/` | **Synthetic** data generator + acceptance demo (isolated sandbox) |

Design and methodology are in `docs/SELF_LEARNING.md`.

## Synthetic vs real

`reports/synthetic_demo/` and `simulation/output/` hold **simulated data only**. They are clearly labelled and kept in
a separate database flagged `is_synthetic = 1`. Real analysis excludes synthetic rows by default. The real
`data/hidden_mind.db` and `reports/*.md` start empty and fill up as you register real videos.
