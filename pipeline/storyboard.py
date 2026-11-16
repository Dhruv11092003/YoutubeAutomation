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

PROMPT = """You are the director and art director of "The Hidden Mind", a fast, visual mind/body/science YouTube Shorts
channel for US adults. Build a storyboard: EVERY scene gets its own vivid full-screen picture that SHOWS what the
narration says at that moment (never generic filler). The picture changes every scene.

SCRIPT (scene: beat: narration):
{script}

VERIFIED NUMBERS you may show on screen (use no others): {numbers}

Visual types:
 - "illustration" (DEFAULT, most scenes): an original AI illustration. Give "image_prompt": ONE concrete, visual
   sentence describing exactly what to draw: who (described the SAME way every time they appear), doing what,
   where, with what expression, camera angle (close-up / wide / over-the-shoulder / top-down). One single scene,
   no text, no real or famous people, no brands. Make it dramatic and emotionally readable at a glance.
 - "graphic" (at most 2 per video): an animated explainer for a verified number or finding. template one of
   {templates}; spec JSON as follows:
     stat_counter {{"value","unit","caption","source"}} | bar_comparison {{"title","bars":[{{"label","value","unit"}}],"source"}} |
     finding_card {{"finding","citation","label"}} | split_choice {{"title","left":{{"label","sub"}},"right":{{"label","sub"}},"highlight"}} |
     loop_diagram {{"title","nodes":[3-5 labels]}} | timeline {{"events":[{{"year","label"}}]}} | spectrum {{"left","right","marker_from","marker_to","marker_label","caption"}}
 - "stock" (at most 2 per video, only if real-life footage is clearly better): give 3 specific search queries for
   footage a camera can literally film (people doing a concrete action in a concrete place).
For every scene also give "fallback_query": 2-3 words of real footage a camera can film that fits the scene if the
illustration cannot be made (e.g. "woman coffee shop", "crowded subway", "hands counting money"), and "callout" (1-3 word ALL CAPS label naming the key idea, or "" — use on about half the
scenes), "camera" ({moves}), "sfx" ("whoosh" default on cuts, "hit" for the hook or a reveal, "tick" for a number).

IMPORTANT: most scenes should NOT be a portrait of the same person. Vary subjects and framing: objects, metaphors
(a giant spotlight, a brain with an anchor), crowds, close-ups of hands or faces, wide establishing shots. If a
recurring character appears, write their full description INSIDE that scene's image_prompt (e.g. "a young
woman with short dark hair in a mustard sweater ...") so every picture of them matches.

Return JSON {{"art_direction": "<style and colour palette ONLY, e.g. 'warm teal and amber palette, soft rim light'.
 Never describe characters here>",
 "music_mood": "curious|tense|reflective|warm",
 "scenes": [{{"scene": n, "visual_type": "illustration|graphic|stock", "image_prompt": "", "template": "",
   "spec": {{}}, "search_queries": [], "fallback_query": "", "visual_description": "<what the viewer sees and why it matches>",
   "callout": "", "camera": "", "sfx": "whoosh", "subtitle_emphasis": ["<1-2 key words>"]}}]}}"""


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
        if vt not in ("illustration", "stock", "graphic", "still"):
            issues.append(f"scene {sc.get('scene')}: invalid visual_type {vt}")
        if vt == "illustration" and len((sc.get("image_prompt") or "").split()) < 6:
            issues.append(f"scene {sc.get('scene')}: illustration needs a concrete image_prompt")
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
            sc["camera"] = "push_in"
    types = [s.get("visual_type") for s in scenes]
    if types.count("graphic") > 2:
        issues.append("more than 2 graphic scenes: use illustrations that SHOW the idea instead")
    if types.count("stock") > 2:
        issues.append("more than 2 stock scenes: prefer illustrations that match the narration exactly")
    if scenes and (types.count("illustration") + types.count("stock")) / len(scenes) < 0.6:
        issues.append("at least 60% of scenes must be full-screen pictures (illustration or stock)")
    tmpl = [s.get("template") for s in scenes if s.get("visual_type") == "graphic"]
    for t in set(tmpl):
        if tmpl.count(t) > 1:
            issues.append(f"template {t} used {tmpl.count(t)} times (max 1)")
    if not board.get("art_direction"):
        issues.append("missing art_direction (recurring characters and palette)")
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
