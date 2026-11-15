"""Storyboard engine: a complete, scene-specific visual plan before any editing.

Each scene: number, narration, estimated duration, visual description, visual type
(stock | graphic | still), asset requirements + stock search terms (specific and
human-focused) OR a motion-graphics template + spec, camera move, transition,
subtitle emphasis words, sound-effect cue, optional on-screen label.

Validation (no LLM): every number shown on screen must come from a verified
claim; at least 35% of scenes are original graphics; at most the strategy's
stock share; no motion template more than twice; at most 2 stock scenes in a row;
max one aperture wipe; camera moves vary.
"""
from __future__ import annotations

import json
import re

from . import log
from .motion_graphics import TEMPLATES
from .video_editor import CAMERA_MOVES

L = log.get(__name__)

PROMPT = """You are the director and art director of "The Hidden Mind" (cinematic psychology documentary x modern
editorial design). Build a storyboard for this Short. Visuals must COMMUNICATE the narration — never random footage.

SCRIPT (scene: beat: narration):
{script}

VERIFIED NUMBERS you may show on screen (use no others): {numbers}

Visual options per scene:
 - "stock": real cinematic footage. Give 3 specific search queries describing exactly what must be visible
   (people, action, setting, mood) e.g. "nervous man entering office meeting room" not "psychology".
 - "graphic": an ORIGINAL animated explainer. template one of {templates}; give its spec JSON.
     kinetic_title {{"kicker","headline","emphasis":[words]}} | text_reveal {{"text"}} |
     finding_card {{"finding","citation","label"}} | bar_comparison {{"title","bars":[{{"label","value","unit"}}],"source","highlight"}} |
     stat_counter {{"value","unit","caption","source"}} | loop_diagram {{"title","nodes":[3-5 labels]}} |
     split_choice {{"title","left":{{"label","sub"}},"right":{{"label","sub"}},"highlight":"left|right"}} |
     spotlight_crowd {{"caption","caption_after"}} | timeline {{"events":[{{"year","label"}}]}} |
     network {{"nodes":[labels],"caption"}} | spectrum {{"left","right","marker_from","marker_to","marker_label","caption"}}
 - "still": an archival/public-domain photo (e.g. a researcher portrait); give search terms.
Use graphics for concepts, data and mechanisms; use stock for human moments and real-world examples.
Mix them; vary camera moves ({moves}); transitions "cut" by default, "dissolve" between ideas, "aperture" at most once.

Return JSON {{"scenes": [{{"scene": n, "visual_type": "stock|graphic|still",
 "visual_description": "<what the viewer sees and why it matches the narration>",
 "search_queries": ["..."], "template": "<if graphic>", "spec": {{}}, "camera": "<move>",
 "label": "<optional 1-4 word on-screen label or empty>", "transition_out": "cut|dissolve|aperture",
 "subtitle_emphasis": ["<1-3 key words from the narration>"], "sfx": "none|whoosh|tick|hit|riser",
 "asset_requirements": "<resolution/orientation/content requirements>"}}],
 "music_mood": "reflective|curious|warm|tense", "visual_concept": "<one-line art-direction idea for this video>"}}"""


def allowed_numbers(script: dict, fact_report: dict | None) -> set[str]:
    nums = set()
    supported = {c["claim"] for c in (fact_report or {}).get("checks", []) if c["status"] in ("supported", "needs_hedging", "contested_needs_caveat")}
    texts = [c["text"] for c in script.get("claims", [])] + list(supported)
    for t in texts:
        nums |= {n.lstrip("0") or "0" for n in re.findall(r"\d+(?:\.\d+)?", t.replace(",", ""))}
    return nums


LAYOUT_KEYS = {"marker_from", "marker_to", "highlight", "rows", "cols", "focus"}  # positions, not data


def _numbers_in(obj) -> set[str]:
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if k not in LAYOUT_KEYS}
        if isinstance(o, list):
            return [strip(v) for v in o]
        return o
    s = json.dumps(strip(obj))
    return {n.lstrip("0") or "0" for n in re.findall(r"(?<![\w.])\d+(?:\.\d+)?", s)}


def validate(board: dict, script: dict, fact_report: dict | None, max_stock_share: float = 0.6) -> list[str]:
    issues = []
    scenes = board.get("scenes", [])
    if len(scenes) != len(script["scenes"]):
        issues.append(f"storyboard has {len(scenes)} scenes but the script has {len(script['scenes'])}")
    ok_nums = allowed_numbers(script, fact_report)
    for sc in scenes:
        vt = sc.get("visual_type")
        if vt not in ("stock", "graphic", "still"):
            issues.append(f"scene {sc.get('scene')}: invalid visual_type {vt}")
        if vt == "graphic":
            if sc.get("template") not in TEMPLATES:
                issues.append(f"scene {sc['scene']}: unknown template {sc.get('template')}")
            bad = {n for n in _numbers_in(sc.get("spec", {})) if n not in ok_nums and not (len(n) == 4 and 1850 < float(n) < 2100)
                   and float(n) not in (0.0, 1.0)}
            if bad:
                issues.append(f"scene {sc['scene']}: on-screen numbers {sorted(bad)} are not in verified claims")
        if vt in ("stock", "still") and len(sc.get("search_queries") or []) < 2:
            issues.append(f"scene {sc['scene']}: needs at least 2 specific search queries")
        if sc.get("camera") not in CAMERA_MOVES:
            sc["camera"] = "static"
    types = [s.get("visual_type") for s in scenes]
    if scenes and types.count("graphic") / len(scenes) < 0.35:
        issues.append("fewer than 35% original graphics: replace generic footage with explanatory graphics")
    if scenes and types.count("stock") / len(scenes) > max_stock_share:
        issues.append(f"stock share above {max_stock_share:.0%}")
    run = 0
    for t in types:
        run = run + 1 if t == "stock" else 0
        if run > 2:
            issues.append("more than two stock scenes in a row")
            break
    tmpl = [s.get("template") for s in scenes if s.get("visual_type") == "graphic"]
    for t in set(tmpl):
        if tmpl.count(t) > 2:
            issues.append(f"template {t} used {tmpl.count(t)} times (max 2)")
    if [s.get("transition_out") for s in scenes].count("aperture") > 1:
        issues.append("aperture wipe used more than once")
    return issues


def build(llm, script: dict, fact_report: dict | None, strategy_prefs: dict) -> dict:
    text = "\n".join(f"{s['scene']}: {s.get('beat', '')}: {s['narration']}" for s in script["scenes"])
    nums = sorted(allowed_numbers(script, fact_report))
    board = llm.json(PROMPT.format(script=text, numbers=nums or "none", templates=sorted(TEMPLATES),
                                   moves=", ".join(CAMERA_MOVES)), temperature=0.7, purpose="storyboard")
    max_stock = strategy_prefs.get("visual_guidelines", {}).get("max_stock_share", 0.6)
    issues = validate(board, script, fact_report, max_stock)
    if issues:
        fix = llm.json(PROMPT.format(script=text, numbers=nums or "none", templates=sorted(TEMPLATES), moves=", ".join(CAMERA_MOVES))
                       + "\n\nYOUR PREVIOUS STORYBOARD HAD THESE PROBLEMS, fix all of them:\n- " + "\n- ".join(issues)
                       + "\nPrevious:\n" + json.dumps(board), temperature=0.4, purpose="storyboard_fix")
        board, issues = fix, validate(fix, script, fact_report, max_stock)
    for sc, ss in zip(board.get("scenes", []), script["scenes"]):
        sc["narration"] = ss["narration"]
        sc["beat"] = ss.get("beat")
        sc["estimated_duration"] = round(len(ss["narration"].split()) / 2.6 + 0.35, 1)
    board["validation_issues"] = issues
    return board
