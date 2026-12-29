"""Study channel planner: which topic this week, its long-form blueprint and its 4 Shorts.

The curriculum file is named by config/channels/study.yaml `curriculum`:
  * config/objects_curriculum.yaml (kind: objects, from 2027-W02): one real object a week, explained in 3D,
    with its sourced facts and its 3D model (config/object_models/<model>.json).
  * config/study_curriculum.yaml: the old System Design rotation (kept, no longer produced).
Week 1 is `start_week`; after week 12 the rotation starts over as cycle 2, and the prompts ask for a deeper
treatment with new examples.

    python -m kaggle_pipeline.study_planner --week 2027-W02     # print that week's plan
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import config
from .manifest import target_week, week_monday

BLUEPRINT_FIELDS = ["problem", "naive_approach", "bottleneck", "visual_intuition", "architecture_solution", "tradeoffs"]
OBJECT_FIELDS = ["question", "misconception", "parts_tour", "how_it_works", "numbers", "payoff"]
SHORT_FIELDS = ["id", "title", "hook", "angle", "cta"]
SHORTS_PER_WEEK = 4
ROTATION_WEEKS = 12


def validate(curriculum: dict[str, Any]) -> list[str]:
    """Structural checks: 12 weeks in track order, full blueprints, exactly 4 Shorts each with a CTA."""
    errors = []
    objects = curriculum.get("kind") == "objects"
    fields = OBJECT_FIELDS if objects else BLUEPRINT_FIELDS
    weeks = curriculum.get("weeks") or []
    if len(weeks) != ROTATION_WEEKS:
        errors.append(f"curriculum: expected {ROTATION_WEEKS} weeks, found {len(weeks)}")
    tracks = curriculum.get("tracks") or []
    seen_ids, last_track_pos = set(), -1
    for i, w in enumerate(weeks, start=1):
        tag = f"curriculum week {w.get('week', i)}"
        if w.get("week") != i:
            errors.append(f"{tag}: weeks must be numbered 1..{ROTATION_WEEKS} in order")
        if w.get("id") in seen_ids:
            errors.append(f"{tag}: duplicate id {w.get('id')}")
        seen_ids.add(w.get("id"))
        if w.get("track") not in tracks:
            errors.append(f"{tag}: unknown track {w.get('track')!r}")
        else:
            pos = tracks.index(w["track"])
            if pos < last_track_pos and not objects:   # objects mix tracks so no two weeks feel alike
                errors.append(f"{tag}: tracks must run {' -> '.join(tracks)}")
            last_track_pos = pos
        for key in ("title", "keyword"):
            if not str(w.get(key) or "").strip():
                errors.append(f"{tag}: missing {key}")
        lf = w.get("long_form") or {}
        for key in fields:
            if not str(lf.get(key) or "").strip():
                errors.append(f"{tag}: long_form.{key} is empty")
        if objects:
            if not str(w.get("model") or "").strip():
                errors.append(f"{tag}: missing model (config/object_models/<model>.json)")
            facts = w.get("facts") or []
            if not facts or any(not str(f.get("value", "")).strip() or not str(f.get("source", "")).strip()
                                for f in facts):
                errors.append(f"{tag}: every fact needs a value and a source")
        shorts = w.get("shorts") or []
        if len(shorts) != SHORTS_PER_WEEK:
            errors.append(f"{tag}: needs exactly {SHORTS_PER_WEEK} Shorts, has {len(shorts)}")
        sids = set()
        for s in shorts:
            for key in SHORT_FIELDS:
                if not str(s.get(key) or "").strip():
                    errors.append(f"{tag}: short {s.get('id', '?')} is missing {key}")
            if s.get("id") in sids:
                errors.append(f"{tag}: duplicate short id {s.get('id')}")
            sids.add(s.get("id"))
            hook_words = len(str(s.get("hook", "")).split())
            if hook_words > 14:
                errors.append(f"{tag}: short {s.get('id')} hook has {hook_words} words (keep it under 2-3 s)")
    return errors


def week_index(curriculum: dict[str, Any], week: str) -> tuple[int, int]:
    """(week number 1-12, cycle number) for an ISO week."""
    delta = (week_monday(week) - week_monday(curriculum["start_week"])).days // 7
    n = len(curriculum["weeks"])
    if delta < 0:
        delta %= n
    return delta % n + 1, delta // n + 1


def week_plan(curriculum: dict[str, Any], week: str) -> dict[str, Any]:
    """The week's topic with its long-form blueprint and its 4 Short specs (each with a CTA)."""
    number, cycle = week_index(curriculum, week)
    w = curriculum["weeks"][number - 1]
    topic_id = w["id"] if cycle == 1 else f"{w['id']}_c{cycle}"
    shorts = []
    for i, s in enumerate(w["shorts"][:SHORTS_PER_WEEK], start=1):
        shorts.append({**s, "index": i, "id": s["id"] if cycle == 1 else f"{s['id']}_c{cycle}"})
    return {
        "id": topic_id, "base_id": w["id"], "week": number, "cycle": cycle, "iso_week": week,
        "track": w["track"], "title": w["title"], "keyword": w["keyword"],
        "long_form": dict(w["long_form"]), "shorts": shorts,
        "kind": curriculum.get("kind", "lessons"), "model": w.get("model"), "facts": list(w.get("facts") or []),
        "prerequisites": [x["title"] for x in curriculum["weeks"][: number - 1]][-3:],
    }


def short_spec(plan: dict[str, Any], index: int) -> dict[str, Any]:
    """Short number `index` (1-based) of the week; wraps if a schedule asks for more than 4."""
    return plan["shorts"][(index - 1) % len(plan["shorts"])]


def blueprint_text(plan: dict[str, Any]) -> str:
    lf = plan["long_form"]
    if plan.get("kind") == "objects":
        labels = {"question": "Opening question", "misconception": "Common misconception",
                  "parts_tour": "Parts tour", "how_it_works": "How it works", "numbers": "The numbers",
                  "payoff": "Payoff"}
        out = "\n".join(f"- {labels[k]}: {lf[k]}" for k in OBJECT_FIELDS)
        out += "\nApproved facts (the ONLY numbers you may say; keep 'about' where it is):\n" + "\n".join(
            f"  * {f['value']}  [{f['source']}]" for f in plan.get("facts") or [])
        if plan.get("cycle", 1) > 1:
            out += (f"\n- This is rotation cycle {plan['cycle']}: go one level deeper and pick a different everyday "
                    "situation as the example.")
        return out
    labels = {"problem": "Problem", "naive_approach": "Naive approach", "bottleneck": "Why it breaks",
              "visual_intuition": "Visual intuition", "architecture_solution": "Scalable solution",
              "tradeoffs": "Trade-offs / interview takeaway"}
    out = "\n".join(f"- {labels[k]}: {lf[k]}" for k in BLUEPRINT_FIELDS)
    if plan.get("cycle", 1) > 1:
        out += (f"\n- This is rotation cycle {plan['cycle']}: viewers may have seen the basic version. Go one level "
                "deeper, use a different real product as the example, and add one advanced detail.")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--week", default=None, help="ISO week, e.g. 2027-W02 (default: next week)")
    ap.add_argument("--validate", action="store_true", help="only validate the curriculum")
    args = ap.parse_args(argv)
    cur = config.load_curriculum()
    errors = validate(cur)
    if errors or args.validate:
        print("\n".join(errors) or "curriculum OK")
        return 1 if errors else 0
    print(json.dumps(week_plan(cur, args.week or target_week()), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
