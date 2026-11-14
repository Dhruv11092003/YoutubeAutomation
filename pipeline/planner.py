"""Content planner: the content generator's entry point to the learned strategy.

The scriptwriting/storyboard stages MUST call `plan_next_video()` (or read
data/next_video_plan.json) before generating, so every new video reflects the
current strategy, any running experiment, and the protected safeguards.
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .db import Database, utcnow
from . import experiment_engine as exps

DURATION_CENTERS = {"under_30s": 27, "30_39s": 35, "40_49s": 45, "50_60s": 55}
EXPERIMENT_FIELD = {"hook_type": "hook_type", "storytelling_format": "storytelling_format",
                    "visual_approach": "visual_approach", "narration_pace": "narration_pace",
                    "narration_voice": "narration_voice", "subtitle_style": "subtitle_style",
                    "editing_style": "editing_style", "duration_bucket": "duration_bucket", "music_style": "music_style"}


def _weighted(rng: random.Random, weights: dict[str, float], avoid: set[str] | None = None) -> str:
    items = [(k, w) for k, w in weights.items() if not avoid or k not in avoid] or list(weights.items())
    total = sum(w for _, w in items)
    x = rng.random() * total
    for k, w in items:
        x -= w
        if x <= 0:
            return k
    return items[-1][0]


def load_backlog(cfg: dict) -> list[dict]:
    p = Path(cfg["topic_backlog_path"])
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def _choose_topic(cfg: dict, strategy: dict, pillar: str, used: set[str]) -> dict:
    avoid = set()
    for u in strategy.get("underexplored_topics", []):
        if u["pillar"] == pillar:
            avoid |= {t.lower() for t in u.get("avoid_topics", [])}
    for t in load_backlog(cfg):
        if t["pillar"] == pillar and t["topic"].lower() not in used and t["topic"].lower() not in avoid and not t.get("used"):
            return {"topic": t["topic"], "source": "backlog", "angle_notes": t.get("notes", "")}
    return {"topic": None, "source": "research_needed",
            "angle_notes": f"No unused backlog topic in '{pillar}'. Research stage must propose a NEW evidence-based "
                           f"topic not in: {sorted(used | avoid)[:15]}"}


def plan_next_video(db: Database, cfg: dict, strategy: dict, seed: int | None = None,
                    recent: list[dict] | None = None, apply_experiment: bool = True) -> dict[str, Any]:
    rng = random.Random(seed)
    prefs = strategy["preferences"]
    recent = recent if recent is not None else db.videos(include_synthetic=False)[-6:]
    used_topics = {(v.get("topic") or "").lower() for v in db.videos(include_synthetic=True)}
    used_topics |= {(p["manifest"].get("attributes") or {}).get("topic", "").lower() for p in db.all_productions()}
    eps = cfg["adaptation"]["exploration_share"]
    exploring = rng.random() < eps

    last_pillars = [v.get("content_pillar") for v in recent[-2:]]
    avoid_pillar = {last_pillars[0]} if len(last_pillars) == 2 and last_pillars[0] == last_pillars[1] else set()
    pw = prefs["content_pillars"]["weights"]
    pillar = (rng.choice([p for p in pw if p not in avoid_pillar]) if exploring else _weighted(rng, pw, avoid_pillar))

    last_hook = recent[-1].get("hook_type") if recent else None
    hw = {k: v for k, v in prefs["hook_types"]["weights"].items()}
    by_pillar = prefs["hook_types"].get("by_pillar", {}).get(pillar)
    if by_pillar and not exploring and rng.random() < 0.6 and by_pillar != last_hook:
        hook = by_pillar
    else:
        hook = rng.choice(list(hw)) if exploring else _weighted(rng, hw, {last_hook} if last_hook else None)

    fmt = _weighted(rng, prefs["storytelling_formats"]["weights"])
    plan: dict[str, Any] = {
        "generated_at": utcnow(), "strategy_version": strategy["version"], "learning_phase": strategy.get("learning_phase"),
        "exploration_slot": exploring, "content_pillar": pillar, **_choose_topic(cfg, strategy, pillar, used_topics),
        "hook_type": hook, "storytelling_format": fmt,
        "visual_approach": _weighted(rng, prefs["visual_approaches"]["weights"]),
        "editing_style": _weighted(rng, prefs["editing_styles"]["weights"]),
        "music_style": _weighted(rng, prefs["music_styles"]["weights"]),
        "subtitle_style": _weighted(rng, prefs["subtitle_styles"]["weights"]),
        "narration_voice": prefs["narration"]["primary_voice"],
        "narration_pace": "natural", "narration_target_wpm": prefs["narration"]["target_wpm"],
        "pause_style": prefs["narration"]["pause_style"],
        "target_duration_range": prefs["duration"]["by_format"].get(fmt, prefs["duration"]["default_range"]),
        "script_guidelines": prefs["script_guidelines"], "visual_guidelines": prefs["visual_guidelines"],
        "safeguards": strategy["safeguards"], "experiment": None,
        "data_source": strategy.get("data_source"),
    }
    running = exps.list_experiments(db, "running") if apply_experiment else []
    if running:
        e = running[0]
        arm = exps.assign_arm(db, e, pillar)
        value = e["control"] if arm == "control" else e["variant"]
        field = EXPERIMENT_FIELD[e["variable"]]
        plan[field] = value
        if field == "duration_bucket":
            c = DURATION_CENTERS[value]
            plan["target_duration_range"] = [c - 4, c + 4]
        if field == "narration_pace":
            plan["narration_target_wpm"] = 175 if value == "fast" else (145 if value == "slow" else 160)
        plan["experiment"] = {"experiment_id": e["experiment_id"], "variable": e["variable"], "arm": arm, "value": value,
                              "note": "Hold this variable exactly as given. Do not change other variables to 'help' the arm."}
    return plan


def write_plan(cfg: dict, plan: dict) -> Path:
    p = Path(cfg["next_plan_path"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    return p


def build_calendar(db: Database, cfg: dict, strategy: dict, slots: int = 14, seed: int = 7) -> list[dict]:
    """Next `slots` uploads. Simulates recent history so consecutive slots stay varied."""
    cal, recent = [], db.videos(include_synthetic=False)[-6:]
    taken: set[str] = set()
    for i in range(slots):
        p = plan_next_video(db, cfg, strategy, seed=seed + i, recent=recent, apply_experiment=False)
        if p.get("topic") and p["topic"].lower() in taken:
            p["topic"], p["source"] = None, "research_needed"
        if p.get("topic"):
            taken.add(p["topic"].lower())
        cal.append({"slot": i + 1, "pillar": p["content_pillar"], "topic": p.get("topic") or "(new topic from research)",
                    "hook": p["hook_type"], "format": p["storytelling_format"], "visual": p["visual_approach"],
                    "exploration": p["exploration_slot"]})
        recent = (recent + [{"content_pillar": p["content_pillar"], "hook_type": p["hook_type"]}])[-6:]
    return cal
