"""The Hidden Mind — content production pipeline.

Self-learning subsystem (Part 19):
    youtube_data        official YouTube Data/Analytics API access (read-only OAuth)
    analytics           snapshot scheduling + collection, metric derivation
    performance_import  Studio CSV import, manual video registration
    db                  SQLite performance-intelligence database
    stats               small dependency-free statistics toolkit
    learning            pattern analysis (baselines, shrinkage, cohorts, confounding)
    strategy            data/strategy.json with bounded updates, versioning, rollback
    experiments         one-variable-at-a-time controlled experiments
    planner             reads the strategy and plans the next video / calendar
    guardrails/*        originality, research integrity, advertiser suitability,
                        copyright, AI disclosure, editorial (anti-slop) gates
    reports             weekly/monthly Markdown + local HTML dashboard
    feedback_loop       orchestration of the full cycle
"""

__version__ = "0.19.0"
