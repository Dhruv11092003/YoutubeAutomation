"""Originality (inauthentic / mass-produced content protection).

Combines:
  * semantic similarity of topic, hook, script, examples and conclusion against EVERY
    past video (topic_history: Gemini embeddings or local fallback)
  * structural repetition of beat order
  * template repetition: same motion-graphics template sequence as a recent video
  * footage reuse: stock assets already used in earlier videos (asset_usage.json)
  * the guardrails' asset-sequence and slideshow checks (inside monetization_guard)
"""
from __future__ import annotations

from . import topic_history as TH
from .asset_manager import load_usage


def check(production_id: str, script: dict, storyboard: dict, assets: list[dict], history: dict, llm=None) -> dict:
    issues = []
    text = " ".join(s["narration"] for s in script["scenes"])
    sim = TH.similarity_report({"production_id": production_id, "topic": script.get("topic", ""), "angle": script.get("angle", ""),
                                "hook": script["scenes"][0]["narration"], "script": text,
                                "conclusion": script["scenes"][-1]["narration"], "examples": script.get("examples", [])},
                               history, llm)
    issues += [d for d in sim["duplicates"] if not d.startswith("topic")]
    templ = [s.get("template") for s in storyboard.get("scenes", []) if s.get("visual_type") == "graphic"]
    for v in history["videos"][-6:]:
        if templ and v.get("templates") == templ:
            issues.append(f"identical motion-graphics sequence to {v.get('production_id')}")
    usage = load_usage()
    reused = [a["asset_id"] for a in assets if a.get("source") not in ("original",) and usage.get(a["asset_id"])]
    if reused:
        issues.append(f"stock assets already used in earlier videos: {reused}")
    struct = script.get("structure")
    positional = script.get("story_format") in ("stickman_comedy", "explainer3d")  # labels follow scene count only
    if struct and not positional and TH.recent_structures(history, 5).count(struct) >= 2:
        issues.append("beat structure repeats two recent videos")
    return {"passed": not issues, "issues": issues, "similarity": sim, "templates": templ}
