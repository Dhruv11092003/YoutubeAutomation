"""The full feedback loop.

RESEARCH -> TOPIC SELECTION -> SCRIPTWRITING -> STORYBOARD    (plan_next_video feeds these)
-> [EDITORIAL + MONETIZATION GATE]                             (review_production, before render)
-> VIDEO PRODUCTION -> HUMAN REVIEW -> MANUAL YOUTUBE UPLOAD   (mark_rendered, human_approve)
-> PERFORMANCE DATA COLLECTION                                (register + collect / import-csv)
-> ANALYSIS -> LEARNING -> UPDATED CONTENT STRATEGY            (run_learning_cycle)
-> NEXT VIDEO                                                  (data/next_video_plan.json)

Production status machine:
 draft -> approved_for_render | needs_revision | needs_review | rejected
 approved_for_render -> rendered -> approved_for_upload (human) -> published (register)
 needs_review -> approved_for_render only with a recorded human decision
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import experiment_engine as exps
from . import planner, reports
from .db import Database
from .guardrails import review_production
from .learning_engine import analyse
from .strategy_manager import StrategyStore, adapt_strategy

TRANSITIONS = {
    "draft": {"approved_for_render", "needs_revision", "needs_review", "rejected"},
    "needs_revision": {"approved_for_render", "needs_revision", "needs_review", "rejected"},
    "needs_review": {"approved_for_render", "needs_revision", "needs_review", "rejected"},
    "rejected": {"approved_for_render", "needs_revision", "needs_review", "rejected"},
    "approved_for_render": {"rendered", "approved_for_render", "needs_revision", "needs_review", "rejected"},
    "rendered": {"approved_for_upload", "needs_revision", "rejected"},
    "approved_for_upload": {"published"},
    "published": set(),
}


def submit_production(db: Database, cfg: dict, manifest: dict) -> dict:
    """Run the pre-render gate on a script/storyboard manifest."""
    pid = manifest["production_id"]
    store = StrategyStore(cfg, db)
    strategy = store.load()
    prod = db.get_production(pid)
    if prod and prod["status"] in ("rendered", "approved_for_upload", "published"):
        raise PermissionError(f"{pid} is already {prod['status']}; create a new production for changes")
    db.upsert_production(pid, manifest)
    return review_production(db, cfg, strategy, pid, manifest)


def human_resolve_review(db: Database, production_id: str, reviewer: str, decision: str, note: str) -> None:
    """A human resolves `needs_review` items (e.g. a disclosure decision, a sensitive-topic framing check)."""
    prod = db.get_production(production_id)
    if prod["status"] != "needs_review":
        raise PermissionError(f"{production_id} is {prod['status']}, not needs_review")
    target = {"approve": "approved_for_render", "revise": "needs_revision", "reject": "rejected"}[decision]
    db.set_production_status(production_id, target, note=f"human review by {reviewer}: {note}")


def mark_rendered(db: Database, production_id: str, render_path: str) -> None:
    prod = db.get_production(production_id)
    if prod["status"] != "approved_for_render":
        raise PermissionError(f"{production_id} is '{prod['status']}'; rendering requires 'approved_for_render' "
                              "(editorial quality review must pass first)")
    db.set_production_status(production_id, "rendered", note=f"rendered to {render_path}")


def human_approve_upload(db: Database, production_id: str, reviewer: str, checklist_confirmed: bool, note: str = "") -> None:
    prod = db.get_production(production_id)
    if prod["status"] != "rendered":
        raise PermissionError(f"{production_id} is '{prod['status']}', expected 'rendered'")
    if not checklist_confirmed:
        raise PermissionError("the human sign-off section of the monetization checklist must be confirmed")
    db.set_production_status(production_id, "approved_for_upload",
                             note=f"human review passed ({reviewer}). Upload MANUALLY to YouTube, then run `register`. {note}")


def run_learning_cycle(db: Database, cfg: dict, synthetic: bool = False, report_dir: str | Path | None = None,
                       calendar_slots: int = 14, plan_seed: int | None = None) -> dict[str, Any]:
    store = StrategyStore(cfg, db)
    old = store.load()
    a = analyse(db, cfg, include_synthetic=synthetic)
    exp_updates = exps.evaluate(db, cfg, a)
    new, changes = adapt_strategy(old, a, cfg, store)
    changes += exps.apply_decisions(new, exp_updates, cfg)
    proposed = exps.auto_propose(db, cfg, new, a) if a["n_videos"] >= 3 else []
    started = exps.start_next(db, cfg)
    before = json.dumps(new["experiments"], sort_keys=True)
    exps.sync_to_strategy(db, new)
    if json.dumps(new["experiments"], sort_keys=True) != before:
        changes.append({"level": 2, "path": "experiments", "old": None, "new": new["experiments"]["current"],
                        "reason": f"experiment roster updated (started: {started or 'none'}; proposals checked/queued: {', '.join(proposed) or 'none'})"})
    cal = planner.build_calendar(db, cfg, new, slots=calendar_slots)
    if cal != new.get("content_calendar"):
        changes.append({"level": 1, "path": "content_calendar", "old": None, "new": f"{len(cal)} slots",
                        "reason": "calendar regenerated from current weights (with exploration slots)"})
        new["content_calendar"] = cal
    saved = store.save_automated(old, new, changes, note=f"learning cycle: {a['n_videos']} videos, phase {a['phase']}"
                                 + (" [SYNTHETIC]" if synthetic else ""))
    plan = planner.plan_next_video(db, cfg, saved, seed=plan_seed)
    plan_path = planner.write_plan(cfg, plan)
    rdir = Path(report_dir or cfg["reports_dir"])
    w = reports.weekly_report(db, cfg, a, changes, exp_updates, rdir / "weekly_performance_report.md")
    m = reports.monthly_report(db, cfg, a, saved, store, rdir / "monthly_strategy_report.md")
    d = reports.dashboard(db, cfg, a, saved, changes, store, rdir / "dashboard.html")
    return {"analysis": a, "changes": changes, "experiment_updates": exp_updates, "strategy": saved, "plan": plan,
            "paths": {"weekly": str(w), "monthly": str(m), "dashboard": str(d), "plan": str(plan_path),
                      "strategy": cfg["strategy_path"]}}
