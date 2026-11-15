"""SYNTHETIC dataset generator — hypothetical Shorts with a KNOWN ground truth.

!!! Everything produced here is simulated. It does not describe The Hidden Mind's
!!! real channel and must never be mixed into the real database. Videos are written
!!! with is_synthetic = 1 into an isolated database under simulation/output/.

The ground truth below is what the learning engine should (approximately) recover,
including two traps it should NOT fall for:
  * TRAP 1 (confounding): cinematic_stock has ZERO true effect, but it is mostly used
    on cognitive-bias videos, which are genuinely strong. Raw averages make cinematic
    footage look good; the engine should flag it as possibly confounded.
  * TRAP 2 (outlier): one mediocre video goes "viral" (12x views). The engine should
    down-weight it rather than chase its topic/hook.
  * Some levels have only 1-2 videos; the engine should call them "insufficient data".
"""
from __future__ import annotations

import csv
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline.db import Database, duration_bucket

GROUND_TRUTH = {
    # effects in latent SD units on: ret = retention, subs = subscriber conversion, view = viewed-vs-swiped
    "content_pillar": {
        "cognitive_biases": {"ret": 0.9, "subs": 0.5}, "psych_experiments": {"ret": 0.3, "subs": 0.6},
        "memory_perception": {"ret": 0.0, "subs": 0.0}, "social_psychology": {"ret": 0.0, "subs": 0.1},
        "emotional_social": {"ret": -0.3, "subs": -0.2}, "decision_making": {"ret": -0.8, "subs": -0.6},
    },
    "hook_type": {
        "relatable_situation": {"view": 0.9, "ret": 0.4}, "experiment_opening": {"view": 0.5, "ret": 0.3},
        "curiosity": {"view": 0.0}, "contradiction": {"view": 0.2}, "unexpected_fact": {"view": 0.0},
        "question": {"view": -1.0, "ret": -0.3}, "story_opening": {"view": 0.2},
    },
    "storytelling_format": {
        "experiment_story": {"subs": 0.8, "ret": 0.2}, "neuroscience_explainer": {"ret": -0.6, "subs": -0.2},
        "real_life_scenario": {"ret": 0.2}, "bias_demonstration": {"ret": 0.1}, "myth_vs_evidence": {"subs": 0.2},
        "practical_insight": {"subs": 0.1},
    },
    "visual_approach": {  # cinematic_stock deliberately 0 (TRAP 1)
        "original_animation": {"ret": 0.3}, "animated_diagram": {"ret": 0.1}, "cinematic_stock": {},
        "kinetic_typography": {"ret": -0.1}, "human_focused_scenes": {}, "minimalist": {},
    },
    "narration_pace": {"natural": {}, "fast": {"ret": -0.4}},
}
SEGMENT_LOSS = {"hook": 0.030, "explanation": 0.020, "example": 0.008, "experiment": 0.009, "conclusion": 0.010}
BEST_DURATION = {"real_life_scenario": 55, "experiment_story": 50, "neuroscience_explainer": 34}

PILLAR_PLAN = (["cognitive_biases"] * 7 + ["social_psychology"] * 5 + ["memory_perception"] * 5
               + ["emotional_social"] * 4 + ["psych_experiments"] * 5 + ["decision_making"] * 4)
HOOKS = ["relatable_situation", "experiment_opening", "curiosity", "contradiction", "unexpected_fact", "question"]
FORMATS = list(GROUND_TRUTH["storytelling_format"])
VISUALS = ["original_animation", "animated_diagram", "kinetic_typography", "human_focused_scenes", "minimalist"]
TOPICS = {
    "cognitive_biases": ["Anchoring bias", "IKEA effect", "Peak-end rule", "Spotlight effect", "Decoy effect",
                         "Planning fallacy", "Endowment effect", "Hindsight bias", "Zeigarnik effect"],
    "social_psychology": ["Bystander effect", "Mere exposure effect", "Pratfall effect", "Liking gap", "Reciprocity",
                          "Social proof", "Ben Franklin effect"],
    "memory_perception": ["Testing effect", "Doorway effect", "Misinformation effect", "Spacing effect",
                            "Generation effect", "Serial position effect", "Tip-of-the-tongue"],
    "emotional_social": ["Affect labelling", "Hedonic adaptation", "Emotional contagion", "Mood-congruent memory",
                               "Facial feedback"],
    "psych_experiments": ["Marshmallow test, revisited", "Asch conformity", "Invisible gorilla", "Stroop effect",
                            "Little Albert, critically", "Robbers Cave"],
    "decision_making": ["Choice overload", "Default effect", "Decision fatigue", "Sunk cost at the cinema",
                                 "Mental accounting"],
}


def _segments(fmt: str, duration: float) -> list[dict]:
    order = {
        "neuroscience_explainer": ["hook", "explanation", "explanation", "example", "conclusion"],
        "experiment_story": ["hook", "experiment", "explanation", "example", "conclusion"],
        "real_life_scenario": ["hook", "example", "explanation", "example", "conclusion"],
        "bias_demonstration": ["hook", "example", "explanation", "conclusion"],
        "myth_vs_evidence": ["hook", "explanation", "experiment", "explanation", "conclusion"],
        "practical_insight": ["hook", "example", "explanation", "conclusion"],
    }.get(fmt, ["hook", "example", "explanation", "experiment", "conclusion"])
    body = duration - 3
    weights = [0] + [1.4 if t == "explanation" else 1.0 for t in order[1:]]
    tot = sum(weights)
    out, t = [{"type": "hook", "start": 0.0, "end": 3.0}], 3.0
    for typ, w in zip(order[1:], weights[1:]):
        seg = body * w / tot
        out.append({"type": typ, "start": round(t, 1), "end": round(t + seg, 1)})
        t += seg
    return out


def _curve(segs: list[dict], duration: float, ret_latent: float, rng: random.Random) -> list[tuple[float, float, float]]:
    pts = []
    for i in range(1, 21):
        x = i / 20
        ts = x * duration
        lost = 0.0
        for s in segs:
            span = max(0.0, min(ts, s["end"]) - s["start"])
            lost += span * SEGMENT_LOSS[s["type"]] * (1 - 0.25 * ret_latent)
        ratio = max(0.05, 1.05 - lost + rng.gauss(0, 0.01))
        pts.append((round(x, 2), round(ratio, 4), round(0.5 + 0.1 * ret_latent, 3)))
    return pts


def _balanced(levels: list[str], n: int, rng: random.Random) -> list[str]:
    out = (levels * (n // len(levels) + 1))[:n]
    rng.shuffle(out)
    return out


def _assignments(n: int, rng: random.Random) -> list[dict]:
    """Independent, balanced assignment of creative choices (so factors are not accidentally entangled),
    except for the deliberate TRAP 1 (cinematic footage on cognitive-bias videos)."""
    hooks = _balanced(HOOKS, n - 2, rng) + ["story_opening"] * 2
    rng.shuffle(hooks)
    formats = _balanced(FORMATS, n, rng)
    paces = _balanced(["natural", "natural", "fast"], n, rng)
    durations = _balanced([28, 34, 38, 44, 47, 52, 56, 58], n, rng)
    return [{"hook": h, "format": f, "pace": p, "duration": d} for h, f, p, d in zip(hooks, formats, paces, durations)]


def _attributes(i: int, pillar: str, rng: random.Random, used: set[str], choice: dict) -> dict:
    topic = next(t for t in TOPICS[pillar] if t not in used)
    used.add(topic)
    # TRAP 1: cinematic stock mostly on cognitive-bias videos (6 of 7), plus two elsewhere
    if pillar == "cognitive_biases":
        visual = "cinematic_stock" if rng.random() < 0.86 else "original_animation"
    elif i in (4, 17):
        visual = "cinematic_stock"
    else:
        visual = rng.choice(VISUALS)
    pace = choice["pace"]
    return {"topic": topic, "content_pillar": pillar, "hook_type": choice["hook"], "storytelling_format": choice["format"],
            "visual_approach": visual, "narration_pace": pace, "narration_wpm": 176 if pace == "fast" else 158,
            "narration_voice": "kokoro:am_michael", "pause_style": "natural", "duration_seconds": choice["duration"],
            "subtitle_style": "phrase_based" if i % 2 else "keyword_emphasis",
            "music_style": ["ambient_minimal", "soft_piano", "low_pulse"][i % 3],
            "editing_style": ["calm_rhythm", "moderate_rhythm", "fast_rhythm"][(i // 3) % 3],
            "sfx_style": "subtle", "audio_intensity": "low"}


def simulate_metrics(attrs: dict, rng: random.Random, viral: bool = False) -> dict:
    gt = GROUND_TRUTH
    def eff(key):
        return sum(gt[d].get(attrs.get(d), {}).get(key, 0.0) for d in gt)
    best = BEST_DURATION.get(attrs["storytelling_format"])
    dur_fit = -abs(attrs["duration_seconds"] - best) / 25 if best else 0.0
    ret = eff("ret") + dur_fit + rng.gauss(0, 0.45)
    subs = eff("subs") + 0.3 * ret + rng.gauss(0, 0.45)
    view = eff("view") + rng.gauss(0, 0.4)
    views = math.exp(math.log(3500) + 0.35 * view + 0.30 * ret + rng.gauss(0, 0.35))
    if viral:
        views *= 12
    engaged = views * min(0.9, max(0.3, 0.58 + 0.06 * ret + 0.04 * view))
    return {
        "latent": {"ret": ret, "subs": subs, "view": view},
        "views": round(views), "engaged_views": round(engaged),
        "avg_view_percentage": round(max(35.0, 78 + 11 * ret), 1),
        "avg_view_duration": round(attrs["duration_seconds"] * max(0.35, 0.78 + 0.11 * ret), 1),
        "likes": round(engaged * max(0.005, 0.035 + 0.006 * ret)),
        "comments": round(engaged * max(0.0003, 0.0025 + 0.0008 * subs)),
        "shares": round(engaged * max(0.0005, 0.004 + 0.0012 * ret)),
        "subscribers_gained": round(engaged / 1000 * max(0.2, 2.0 + 0.9 * subs)),
        "subscribers_lost": round(engaged / 1000 * 0.25),
        "viewed_rate": round(min(95, max(30, 68 + 8 * view)), 1),
    }


GROWTH = {"24h": 0.35, "72h": 0.70, "7d": 1.0, "28d": 1.25}


def insert_synthetic_video(db: Database, video_id: str, published: datetime, attrs: dict, m: dict, rng: random.Random,
                           experiment: dict | None = None, now: datetime | None = None) -> None:
    segs = _segments(attrs["storytelling_format"], attrs["duration_seconds"])
    attrs = dict(attrs, script_structure=[s["type"] for s in segs], segments_json=segs,
                 duration_bucket=duration_bucket(attrs["duration_seconds"]),
                 title=f"[SYNTHETIC] {attrs['topic']}", hook_text=f"(synthetic {attrs['hook_type']} hook about {attrs['topic']})",
                 script_text=f"(synthetic script placeholder for {attrs['topic']})",
                 experiment_id=(experiment or {}).get("experiment_id"), experiment_arm=(experiment or {}).get("arm"),
                 generation_date=(published - timedelta(days=2)).date().isoformat())
    db.register_video(video_id, published.isoformat(), attrs, is_synthetic=True)
    now = now or datetime.now(timezone.utc)
    for label, g in GROWTH.items():
        age_h = {"24h": 24, "72h": 72, "7d": 168, "28d": 672}[label]
        if published + timedelta(hours=age_h) > now:
            continue
        metrics = {k: (v * g if k in ("views", "engaged_views", "likes", "comments", "shares", "subscribers_gained",
                                      "subscribers_lost") else v) for k, v in m.items() if k not in ("latent", "viewed_rate")}
        sid = db.insert_snapshot(video_id, label, "synthetic", metrics, age_hours=age_h,
                                 raw={"SYNTHETIC": True, "latent": m["latent"]},
                                 collected_at=(published + timedelta(hours=age_h)).isoformat())
        if sid and label in ("72h", "7d", "28d"):
            db.add_retention_curve(sid, _curve(segs, attrs["duration_seconds"], m["latent"]["ret"], rng))
            db.add_traffic_sources(sid, [("SHORTS", metrics["views"] * 0.86, None), ("SUBSCRIBER", metrics["views"] * 0.06, None),
                                         ("YT_SEARCH", metrics["views"] * 0.05, None), ("EXT_URL", metrics["views"] * 0.03, None)])


def make_ids(prefix: str, n: int) -> list[str]:
    """Valid-looking, unique 11-character IDs: 1-char prefix + 10 deterministic chars."""
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return [prefix[0] + alphabet[i // 62 % 62] + alphabet[i % 62] + "".join(alphabet[(i * 7 + j * 13) % 62] for j in range(8))
            for i in range(n)]


def generate_initial(db: Database, seed: int = 19, n: int = 30, now: datetime | None = None) -> list[dict]:
    """30 historical synthetic Shorts, one every 2 days, newest ~10 days old."""
    rng = random.Random(seed)
    now = now or datetime.now(timezone.utc)
    pillars = PILLAR_PLAN[:]
    rng.shuffle(pillars)
    used: set[str] = set()
    out = []
    choices = _assignments(n, rng)
    for i, (vid, pillar) in enumerate(zip(make_ids("S", n), pillars)):
        attrs = _attributes(i, pillar, rng, used, choices[i])
        published = now - timedelta(days=10 + 2 * (n - i))
        m = simulate_metrics(attrs, rng, viral=(i == 14))
        insert_synthetic_video(db, vid, published, attrs, m, rng, now=now)
        out.append({"video_id": vid, "attrs": attrs, "metrics": m, "published": published})
    return out


def write_studio_csv(rows: list[dict], path: Path, fraction: float = 0.7, seed: int = 3) -> Path:
    """Simulate a YouTube Studio export carrying the Studio-only 'Viewed (vs. swiped away)' metric."""
    rng = random.Random(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Content", "Video title", "Video publish time", "Shown in feed", "Viewed (vs. swiped away) (%)", "Views"])
        w.writerow(["Total", "", "", "", "", ""])
        for r in rows:
            if rng.random() > fraction:
                continue
            m = r["metrics"]
            w.writerow([r["video_id"], f"[SYNTHETIC] {r['attrs']['topic']}", r["published"].strftime("%b %d, %Y"),
                        round(m["views"] / (m["viewed_rate"] / 100)), m["viewed_rate"], m["views"]])
    return path
