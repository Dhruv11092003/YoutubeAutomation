"""Originality checks against the channel's own history (inauthentic / mass-produced content risk)."""
from __future__ import annotations

from ..db import Database
from .text import similarity


def _norm_topic(t: str | None) -> str:
    return " ".join((t or "").lower().replace("-", " ").replace("_", " ").split())


def _longest_shared_run(a: list[str], b: list[str]) -> int:
    best = 0
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0] * (len(b) + 1)
        for j, y in enumerate(b, 1):
            if x == y:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


def check_originality(db: Database, cfg: dict, manifest: dict, production_id: str) -> dict:
    oc = cfg["originality"]
    attrs = manifest.get("attributes", {})
    segments = manifest.get("segments", [])
    script = " ".join(s.get("text", "") for s in segments) or attrs.get("script_text", "")
    hook = segments[0]["text"] if segments else attrs.get("hook_text", "")
    issues: list[dict] = []

    history = []
    for p in db.all_productions():
        if p["production_id"] == production_id or p["status"] == "rejected":
            continue
        m = p["manifest"]
        segs = m.get("segments", [])
        history.append({"id": p["production_id"], "topic": (m.get("attributes") or {}).get("topic"),
                        "script": " ".join(s.get("text", "") for s in segs), "hook": segs[0]["text"] if segs else "",
                        "structure": [s["type"] for s in segs]})
    for v in db.videos(include_synthetic=False):
        if v.get("production_id") and any(h["id"] == v["production_id"] for h in history):
            continue
        history.append({"id": v["video_id"], "topic": v.get("topic"), "script": v.get("script_text") or "",
                        "hook": v.get("hook_text") or "", "structure": v.get("script_structure") or []})

    max_sim, max_sim_id, max_hook, max_hook_id = 0.0, None, 0.0, None
    for h in history:
        s = similarity(script, h["script"]) if h["script"] else 0.0
        if s > max_sim:
            max_sim, max_sim_id = s, h["id"]
        hs = similarity(hook, h["hook"]) if h["hook"] else 0.0
        if hs > max_hook:
            max_hook, max_hook_id = hs, h["id"]
    if max_sim >= oc["script_similarity_reject"]:
        issues.append({"severity": "reject", "code": "script_rewrite",
                       "detail": f"script is {max_sim:.0%} similar to {max_sim_id} (rewritten version of earlier content)"})
    elif max_sim >= oc["script_similarity_review"]:
        issues.append({"severity": "review", "code": "script_similar",
                       "detail": f"script is {max_sim:.0%} similar to {max_sim_id}; confirm it adds a new angle"})
    if max_hook >= oc["hook_similarity_reject"]:
        issues.append({"severity": "reject", "code": "recycled_hook",
                       "detail": f"hook is {max_hook:.0%} similar to {max_hook_id}"})

    recent = history[-oc["topic_repeat_lookback"]:]
    topic = _norm_topic(attrs.get("topic"))
    repeats = [h["id"] for h in recent if _norm_topic(h["topic"]) == topic]
    if repeats and not attrs.get("new_angle"):
        issues.append({"severity": "review", "code": "topic_repeat",
                       "detail": f"topic already covered in {repeats}; declare attributes.new_angle or choose a new topic"})

    structure = [s["type"] for s in segments]
    last = [h["structure"] for h in history[-oc["structure_repeat_lookback"]:]]
    same = sum(1 for s in last if s == structure)
    if structure and same >= oc["max_identical_structures_in_lookback"]:
        issues.append({"severity": "review", "code": "structure_repetition",
                       "detail": f"identical segment structure used in {same} of the last {len(last)} videos"})

    seq = [a for s in segments for a in s.get("visual", {}).get("asset_ids", [])]
    reusable = []
    for aid in seq:
        asset = db.get_asset(aid) or next((a for a in manifest.get("assets", []) if a.get("asset_id") == aid), {})
        if asset.get("asset_type") not in ("brand", "font") and not asset.get("is_original_generated"):
            reusable.append(aid)
    prior = db.asset_sequences(exclude_production=production_id)
    if reusable and prior:
        used_before = {a for s in prior.values() for a in s}
        share = sum(1 for a in reusable if a in used_before) / len(reusable)
        longest = max(_longest_shared_run(reusable, s) for s in prior.values())
        if longest > oc["asset_reuse_max_shared_sequence"]:
            issues.append({"severity": "reject", "code": "repeated_footage_sequence",
                           "detail": f"{longest} consecutive stock assets repeat an earlier video's sequence"})
        elif share > oc["asset_reuse_max_share"]:
            issues.append({"severity": "review", "code": "footage_reuse",
                           "detail": f"{share:.0%} of stock assets were used in earlier videos"})

    visuals = [s.get("visual", {}) for s in segments]
    if visuals and all(v.get("kind") == "still_image" for v in visuals):
        issues.append({"severity": "reject", "code": "slideshow",
                       "detail": "every scene is a still image — generic slideshow risk (inauthentic content policy)"})

    return {"max_script_similarity": round(max_sim, 3), "max_hook_similarity": round(max_hook, 3),
            "issues": issues, "passed": not any(i["severity"] == "reject" for i in issues)}
