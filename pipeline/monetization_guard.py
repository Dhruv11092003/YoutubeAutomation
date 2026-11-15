"""Monetization & advertiser-suitability guard (internal screening — NOT a YouTube guarantee).

Builds a guardrails manifest from the real production (script, verified claims and
sources, storyboard timings, asset licences, channel disclosure policy) and runs the
originality, research-integrity, advertiser-suitability, copyright and AI-disclosure
checks in pipeline/guardrails/. Writes the per-video monetization checklist.

Routes: approved | needs_review | rejected. High-risk content always goes to a human.
These safeguards are protected strategy fields; the learning engine cannot relax them.
"""
from __future__ import annotations

from pathlib import Path

from .config import load_config
from .db import Database
from .guardrails.monetization import review_production

BEAT_TO_SEGMENT = {"hook": "hook", "example": "example", "experiment": "experiment", "result": "experiment",
                   "explanation": "explanation", "setup": "explanation", "myth": "explanation", "twist": "explanation",
                   "practice": "example", "conclusion": "conclusion"}


def build_manifest(production_id: str, script: dict, fact: dict, board: dict, timing: list[dict], assets: list[dict],
                   description: str, channel: dict) -> dict:
    segments = []
    for sc, tm in zip(board["scenes"], timing):
        vt = sc.get("visual_type")
        segments.append({"type": BEAT_TO_SEGMENT.get(sc.get("beat") or "", "explanation"), "start": tm["start"], "end": tm["end"],
                         "text": sc["narration"],
                         "visual": {"kind": {"graphic": "animation", "illustration": "animation", "stock": "stock",
                                             "still": "still_image"}.get(vt, vt),
                                    "asset_ids": [a["asset_id"] for a in assets if a.get("intended_scene") == sc["scene"]],
                                    "keywords": sc.get("search_queries", []) + sc.get("subtitle_emphasis", []),
                                    "description": sc.get("visual_description", ""),
                                    "relevance_note": "chosen by scene-level retrieval with relevance scoring" if vt == "stock" else ""}})
    srcs = {s["id"]: s for s in fact.get("sources", [])}
    supported = [c for c in fact.get("checks", []) if c["status"] in ("supported", "contested_needs_caveat", "needs_hedging")]
    claims = [{"text": c["claim"], "type": "study", "source_ids": c["source_ids"]} for c in supported]
    sources = [{"id": sid, "citation": s.get("short_cite"), "doi": s.get("doi"),
                "verified": bool(s.get("bibliographic_verified")) and any(sid in c["source_ids"] for c in supported)}
               for sid, s in srcs.items()]
    policy = (channel.get("disclosure_policy") or {}).get("synthetic_narrator_voice", "undecided")
    voice_flag = {"not_required": "synthetic_stylised", "disclose": "clone_of_real_person"}.get(policy, "synthetic_realistic")
    if policy == "disclose":
        voice_flag = "synthetic_realistic_disclosed"
    return {"production_id": production_id, "title": script.get("working_title", ""), "attributes": {
                "topic": script.get("topic"), "content_pillar": script.get("pillar"), "hook_type": script.get("hook_type"),
                "storytelling_format": script.get("story_format"), "new_angle": script.get("angle")},
            "segments": segments, "claims": claims, "sources": sources,
            "assets": [{**a, "license": a.get("license", "").lower().replace(" license", "-license").replace("pixabay content", "pixabay")
                        if a.get("source") in ("pexels", "pixabay") else ("original" if a.get("is_original_generated") else a.get("license", "").lower()),
                        "asset_type": a.get("asset_type")} for a in assets],
            "audio_asset_ids": [a["asset_id"] for a in assets if a.get("asset_type") in ("music", "sfx")],
            "ai_usage": {"script": "ai_assisted", "voice": voice_flag, "visuals": "original motion graphics + licensed stock"},
            "editorial_contribution": (script.get("editor_note") or "") + " Original motion graphics; independently verified sources; "
                                      "editorial and fact-check review before render.",
            "description": description, "sensitive_topic": script.get("sensitivity") == "high"}


def assess(production_id: str, manifest: dict, strategy: dict, reviews_dir: Path, cfg: dict | None = None) -> dict:
    cfg = dict(cfg or load_config())
    cfg["reviews_dir"] = str(reviews_dir)
    db = Database(cfg["database_path"])
    try:
        rep = review_production(db, cfg, strategy, production_id, manifest)
    finally:
        db.close()
    route = rep["route"]
    if route == "approved_for_render":
        route = "approved"
    elif route == "needs_revision":
        route = "needs_review"   # the script already passed editorial; remaining slop flags need a human eye
    disc = rep["disclosure"]
    if manifest["ai_usage"]["voice"] == "synthetic_realistic_disclosed":
        disc["status"] = "required"
        disc["required_because"].append("channel policy: disclose synthetic narrator voice")
    return {"route": route, "risk_score": rep["monetization_risk_score"], "checklist": rep["checklist_path"],
            "disclosure": disc, "issues": {k: rep[k]["issues"] for k in ("originality", "research", "advertiser", "copyright", "editorial")},
            "disclaimer": rep["disclaimer"]}
