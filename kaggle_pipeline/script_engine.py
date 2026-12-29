"""Scripts as structured JSON: draft -> schema check -> safety -> fact-check -> retention score -> revise.

Shorts (English, Hindi) use a beat list whose visuals drive the Blender scene builder.
Study topics use segments whose visuals drive the Manim renderer, so the same JSON renders
both the 16:9 long-form and re-flowed 9:16 Shorts.
"""
from __future__ import annotations

import copy
import inspect
import json
import random
import re
from typing import Any

from . import retention_guard, schemas

GREETINGS = ("hey guys", "hi guys", "hello everyone", "welcome back", "welcome to", "in this video",
             "नमस्ते", "नमस्कार", "दोस्तों आज", "स्वागत")
CURIOSITY_MARKERS = re.compile(
    r"\d|\?|!|what if|never|actually|secret|nobody|impossible|wrong|instead|but|until|why|how|should|"
    r"almost|only|weird|strange|opposite|really|"
    r"क्यों|कैसे|असल में|लेकिन|पर |सोचो|कभी|राज़|गलत|अचानक", re.I)
DEVANAGARI = re.compile(r"[\u0900-\u097F]")
LATIN_WORD = re.compile(r"[A-Za-z]{3,}")


class ScriptRejected(RuntimeError):
    pass


def ask(llm: Any, system: str, prompt: str, *, task: str, temperature: float | None = None) -> Any:
    """llm.json with the task name when the client routes by task (llm_router.Router does)."""
    try:
        takes_task = "task" in inspect.signature(llm.json).parameters
    except (TypeError, ValueError):
        takes_task = False
    if takes_task:
        return llm.json(system, prompt, temperature=temperature, task=task)
    return llm.json(system, prompt, temperature=temperature)


# ------------------------------------------------------------------ measuring

def words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", text.strip()) if w]


def script_text(script: dict[str, Any]) -> str:
    if "beats" in script:
        return " ".join(b["text"] for b in script["beats"])
    return " ".join(s["narration"] for s in script.get("segments", []))


def estimate_seconds(script: dict[str, Any], wps: float, pause: float = 0.0) -> float:
    n = len(words(script_text(script)))
    pauses = pause * len(script.get("segments", []))
    return n / wps + pauses


def check_safety(script: dict[str, Any], banned: list[str]) -> list[str]:
    blob = " ".join([script.get("title", ""), script.get("description", ""), script_text(script)]).lower()
    return [b for b in banned if re.search(r"\b" + re.escape(b.lower()) + r"\b", blob)]


def _shared_keywords(a: str, b: str) -> bool:
    stop = {"the", "a", "an", "and", "is", "it", "to", "of", "in", "that", "this", "you", "your",
            "है", "के", "की", "का", "में", "और", "तो", "ये", "यह", "से", "को", "पर"}
    wa = {w.strip(".,!?।\"'").lower() for w in words(a)} - stop
    wb = {w.strip(".,!?।\"'").lower() for w in words(b)} - stop
    return bool(wa & wb)


def score_retention(script: dict[str, Any], channel: dict[str, Any]) -> tuple[float, list[str]]:
    """Heuristic 0-10 retention score with notes the reviser can act on."""
    if "segments" in script:
        return _score_study(script, channel)
    wps = float(channel["script"]["words_per_second"])
    spec = channel["video"]
    beats = script["beats"]
    notes: list[str] = []
    score = 0.0

    hook = beats[0]
    hook_s = len(words(hook["text"])) / wps
    if hook["role"] != "hook":
        notes.append("First beat must be the hook.")
    elif hook_s <= 3.0:   # ~2 s once the voice runs at speed 1.05-1.1 with tight pauses
        score += 2.0
    elif hook_s <= 4.0:
        score += 1.0
        notes.append(f"Hook takes {hook_s:.1f}s; cut it to under 2 seconds (about {int(2 * wps)} words).")
    else:
        notes.append(f"Hook takes {hook_s:.1f}s; it must land in 0-2 seconds.")
    low = hook["text"].lower()
    if any(g in low for g in GREETINGS):
        score -= 1.5
        notes.append("No greeting or channel intro in the hook: open on the surprising image or claim.")
    if CURIOSITY_MARKERS.search(hook["text"]):
        score += 1.0
    else:
        notes.append("Hook needs a pattern interrupt: a surprising claim, number or contradiction.")

    roles = [b["role"] for b in beats]
    if "stakes" in roles[1:3]:
        score += 1.0
    else:
        notes.append("Beat 2 should set the stakes (why it matters to the viewer).")

    cur = [b for b in beats if b["role"] == "curiosity"]
    if len(cur) >= 2:
        score += 1.0
        spans = [len(words(b["text"])) / wps for b in cur]
        if all(3.5 <= s <= 8.0 for s in spans):
            score += 1.0
        else:
            notes.append("Each curiosity beat should run 5-7 seconds "
                         f"(now {', '.join(f'{s:.1f}s' for s in spans)}).")
        if sum(1 for b in cur if CURIOSITY_MARKERS.search(b["text"])) >= len(cur) - 1:
            score += 0.5
        else:
            notes.append("Escalate: each curiosity beat should open a new question or contradiction.")
    else:
        notes.append("Add at least two escalating curiosity beats.")

    if any(r in roles for r in ("payoff", "twist")):
        score += 1.5
    else:
        notes.append("Missing a crisp payoff/twist beat.")

    last = beats[-1]
    if last["role"] in ("loop", "cta"):
        score += 0.5
        if _shared_keywords(last["text"], hook["text"]) or last["text"].rstrip().endswith(("...", "…")):
            score += 1.0
        else:
            notes.append("Make the last line flow back into the hook's words so the Short loops.")
    else:
        notes.append("End with a loop line (or a soft CTA for Hindi).")

    total = retention_guard.estimate_seconds(script, channel)
    if spec["min_seconds"] <= total <= spec["max_seconds"]:
        score += 1.5
    else:
        notes.append(f"Spoken length is about {total:.0f}s; it must be {spec['min_seconds']}-{spec['max_seconds']}s "
                     f"({int(spec['min_seconds'] * wps)}-{int(spec['max_seconds'] * wps)} words).")

    if channel["language"] == "hi":
        latin = sum(len(LATIN_WORD.findall(b["text"])) for b in beats)
        if latin:
            score -= 0.5
            notes.append("Write every word in Devanagari, including English loanwords.")
        if "चिंटू" not in " ".join(b["text"] for b in beats[:2]):
            notes.append("Name चिंटू in the first two beats.")
            score -= 0.5
    return max(0.0, min(10.0, round(score, 2))), notes


def _score_objects(script: dict[str, Any], channel: dict[str, Any]) -> tuple[float, list[str]]:
    """Real-object explainers: open on a question, tour the parts before explaining, end on the payoff, keep the
    camera moving (many different views) and put names and numbers on screen."""
    from .config import video_spec
    spec = video_spec(channel, script["kind"])
    segs = script["segments"]
    beats = [s["beat"] for s in segs]
    long = script["kind"] == "long"
    notes: list[str] = []
    score = 0.0
    if beats[0] == "question" and beats[-1] in ("payoff", "numbers"):
        score += 2.0
    else:
        notes.append("Open with the question segment and end with the payoff.")
    needed = set(channel["script"]["flow"]) if long else {"question", "how"}
    missing = needed - set(beats)
    if not missing:
        score += 1.5
    else:
        notes.append(f"Missing beats: {', '.join(sorted(missing))}.")
    if long and "parts" in beats and "how" in beats and beats.index("parts") > beats.index("how"):
        notes.append("Tour the parts before explaining how they work together.")
    else:
        score += 0.5
    total = retention_guard.estimate_seconds(script, channel)
    if spec["min_seconds"] <= total <= spec["max_seconds"]:
        score += 2.0
    else:
        notes.append(f"Spoken length is about {total:.0f}s; target {spec['min_seconds']}-{spec['max_seconds']}s.")
    views = {tuple(sorted((s["visual"].get("camera") or {}).get("focus") or [])) for s in segs}
    if len(views) >= (6 if long else 3):
        score += 1.5
    else:
        notes.append("Move the camera more: give consecutive segments different camera.focus parts.")
    acts = [a.get("do") for s in segs for a in s["visual"].get("actions") or []]
    if "label" in acts and "callout" in acts:
        score += 1.0
    else:
        notes.append("Name parts on screen (label) and show at least one approved number (callout).")
    if sum(1 for s in segs if s["visual"].get("actions")) >= len(segs) * 0.8:
        score += 0.5
    else:
        notes.append("Almost every segment needs at least one action, so something changes on screen.")
    if CURIOSITY_MARKERS.search(" ".join(words(segs[0]["narration"])[:25])):
        score += 1.0
    else:
        notes.append("Open with a concrete question or everyday moment in the first sentence.")
    return max(0.0, min(10.0, round(score, 2))), notes


def _score_study(script: dict[str, Any], channel: dict[str, Any]) -> tuple[float, list[str]]:
    if channel.get("renderer") == "object3d":
        return _score_objects(script, channel)
    from .config import video_spec
    wps = float(channel["script"]["words_per_second"])
    pause = float(channel["script"].get("pause_before_reveal", 0.6))
    spec = video_spec(channel, script["kind"])
    flow = channel["script"]["flow"]
    beats = [s["beat"] for s in script["segments"]]
    notes: list[str] = []
    score = 0.0
    order = [flow.index(b) for b in beats if b in flow]
    if order == sorted(order):
        score += 2.0
    else:
        notes.append(f"Segments must follow {' -> '.join(flow)}.")
    needed = set(flow) if script["kind"] == "long" else {"problem", "intuition", "solution", "takeaway"}
    missing = needed - set(beats)
    if not missing:
        score += 2.0
    else:
        notes.append(f"Missing beats: {', '.join(sorted(missing))}.")
    total = retention_guard.estimate_seconds(script, channel)
    if spec["min_seconds"] <= total <= spec["max_seconds"]:
        score += 2.0
    else:
        notes.append(f"Spoken length is about {total:.0f}s; target {spec['min_seconds']}-{spec['max_seconds']}s.")
    kinds = {s["visual"]["type"] for s in script["segments"]}
    if len(kinds) >= (4 if script["kind"] == "long" else 2):
        score += 1.5
    else:
        notes.append("Use more varied visuals (diagram, bars, compare, code, array...).")
    if any(s["visual"]["type"] == "diagram" for s in script["segments"]):
        score += 1.0
    else:
        notes.append("At least one architecture/flow diagram is expected.")
    first = script["segments"][0]["narration"]
    if CURIOSITY_MARKERS.search(" ".join(words(first)[:25])):
        score += 1.0
    else:
        notes.append("Open with a concrete problem or question in the first sentence.")
    if script["segments"][-1]["beat"] == "takeaway":
        score += 0.5
    ref = schemas.check_study_references(script)
    if ref:
        score -= 2.0
        notes.extend(ref)
    return max(0.0, min(10.0, round(score, 2))), notes


# ------------------------------------------------------------------ prompts

SHORT_JSON_SHAPE = """{
  "title": "<= 60 chars, starts with the keyword", "keyword": "the exact search phrase (2-4 words)",
  "description": "2-3 sentences; the FIRST sentence contains the exact keyword", "tags": ["...", "..."],
  "topic": "...",
  "on_screen_hook_text": "max 6 words shown big on screen for the first 2 seconds",
  "loop_bridge": "the final spoken line, which flows straight back into the first line",
  "beats": [
    {"role": "hook|stakes|curiosity|twist|payoff|loop|cta", "text": "spoken words",
     "sfx": "whoosh|hit|rise|pop|none",
     "visual": {"camera": "dolly_in|orbit|crane_up|whip_pan|push_low|static",
                "hero": "<one of HEROES>", "label": "<=24 chars on-screen word (English only, optional)",
                "mood": "calm|tense|wonder|warm|dramatic", "setting": "short scene description",
                "props": ["up to 6 nouns"]}}
  ],
  "facts": [{"claim": "each factual claim you made", "confidence": 0.0}]
}"""


STICKMAN_JSON_SHAPE = """{
  "title": "<= 60 chars, starts with the keyword", "keyword": "the exact search phrase (2-4 words)",
  "description": "2-3 sentences; the FIRST sentence contains the exact keyword", "tags": ["...", "..."],
  "topic": "...",
  "on_screen_hook_text": "max 6 words shown big on screen for the first 2 seconds",
  "loop_bridge": "the final spoken line, which flows straight back into the first line",
  "beats": [
    {"role": "hook|stakes|curiosity|twist|payoff|loop|cta", "text": "spoken words",
     "sfx": "whoosh|hit|rise|pop|none",
     "visual": {"action": "", "expression": "", "props": [], "set": "", "with": null, "with_action": "",
                "with_expression": "", "camera": "", "reaction": "", "speaker": "narrator",
                "objects": [], "hero_does": "", "zoom": null, "place": ""}}
  ],
  "facts": [{"claim": "each factual claim you made", "confidence": 0.0}]
}"""


def stickman_rules() -> str:
    """The stick-figure scene vocabulary (the same lists and rules the channel's script prompt always had)."""
    from . import stickman_renderer as sr
    o = sr.prompt_lists()
    return (
        f"Every beat is ONE scene of an original stick-figure cartoon. Hero: {sr.HERO} ({sr.HERO_LOOK}).\n"
        "Each scene picks its animation from these lists ONLY:\n"
        f"  action: {o['actions']}\n  expression: {o['expressions']}\n  props (0-2): {o['props']}\n"
        f"  set: {o['sets']}\n  with (optional second character): {o['friends']}\n  camera: {o['cameras']}\n"
        f"  speaker: narrator (tells the story) | hero ({sr.HERO} speaks) | friend (the second character speaks)\n"
        "  reaction: optional big text on screen at a reveal, max 3 Hindi words (e.g. \"सच में?!\", \"भाई क्या?!\") "
        "- 2-4 scenes\n"
        f"{o['objects_guide']}\n"
        "  place: where the scene happens, in ENGLISH, 4-10 words, concrete and visual (e.g. \"small Indian kitchen at "
        "night with a steel stove\", \"sunny school playground with a mango tree\"). It is painted as the background. "
        "Use 2-4 different places in the whole video and repeat the EXACT same words while the story stays in one place.\n"
        "The scene must SHOW what its line says: the objects are the actual things in the line, and the hero acts it out.")


def short_prompts(channel: dict[str, Any], topic: str) -> tuple[str, str]:
    if channel.get("renderer") == "stickman":
        return stickman_prompts(channel, topic)
    wps = channel["script"]["words_per_second"]
    spec = channel["video"]
    lo, hi = int(spec["min_seconds"] * wps), int(spec["max_seconds"] * wps)
    beat_rules = "\n".join(f"- {b['role']} ({b['start']}-{b['end']}s): {b['rule']}" for b in channel["script"]["beats"])
    lang = ("English" if channel["language"] == "en"
            else "natural conversational Hindi in Devanagari script (Hinglish words are fine but write them in Devanagari)")
    system = (
        f"You are the head writer of '{channel['display_name']}', a YouTube Shorts channel "
        f"({channel['audience']} audience) that explains everyday science with stylised 3D animation. "
        f"Write in {lang}. {channel['script']['style']} "
        "Accuracy beats drama: never state a number or fact you are not sure of. "
        "Never give medical, financial, legal or political advice. Return JSON only.")
    prompt = (
        f"Topic: {topic}\n\n"
        f"Write a {spec['min_seconds']}-{spec['max_seconds']} second Short: {lo}-{hi} spoken words in total "
        f"(about {wps} words per second).\n"
        f"Beat plan (curiosity may be 3-4 beats of 12-18 words each, a new reveal every 5-7 seconds):\n{beat_rules}\n\n"
        f"HEROES (pick the 3D prop that best shows each beat): {', '.join(schemas.BLENDER_HEROES)}\n"
        "Vary the camera between beats; the final beat's camera should return to the opening framing.\n"
        "Retention rules (checked by a machine, a failure means a rewrite):\n"
        "- The first line is the hook: a pattern interrupt that lands in 0-2 seconds. Never open with hello, hi, "
        "welcome, 'today we'll', 'in this video' or 'did you know'.\n"
        "- on_screen_hook_text: at most 6 words, bold text on screen during the hook.\n"
        "- Every sentence must be easy to picture, because the picture changes every 2-3 seconds.\n"
        "- loop_bridge: the last beat's words; they must run straight back into the hook so the Short loops.\n"
        "- keyword: the exact phrase people search for. The title is under 60 characters and starts with it "
        "(specific, front-loaded, no vague 'This...' openers, no clickbait lies, no emojis); the description's "
        "first sentence contains it word for word.\n\n"
        f"JSON shape:\n{SHORT_JSON_SHAPE}")
    return system, prompt


def stickman_prompts(channel: dict[str, Any], topic: str) -> tuple[str, str]:
    wps = channel["script"]["words_per_second"]
    spec = channel["video"]
    lo, hi = int(spec["min_seconds"] * wps), int(spec["max_seconds"] * wps)
    beat_rules = "\n".join(f"- {b['role']} ({b['start']}-{b['end']}s): {b['rule']}" for b in channel["script"]["beats"])
    system = (
        f"You are the head writer of '{channel['display_name']}', an original stick-figure YouTube Shorts channel "
        f"({channel['audience']} audience) that answers everyday science questions through a short story about its "
        "hero. Write natural conversational Hindi in Devanagari script (Hinglish words are fine but write them in "
        f"Devanagari). {channel['script']['style']} "
        "Accuracy beats drama: never state a number or fact you are not sure of. "
        "Never give medical, financial, legal or political advice. Kind and safe: no insults to any religion, caste, "
        "region, gender or body. Return JSON only.")
    prompt = (
        f"Topic: {topic}\n\n"
        f"Write a {spec['min_seconds']}-{spec['max_seconds']} second Short: {lo}-{hi} spoken words in total "
        f"(about {wps} words per second), as 7-10 beats of 4-14 spoken words each (one picture per beat).\n"
        f"Beat plan (curiosity may be 3-5 beats, a new reveal every 5-7 seconds):\n{beat_rules}\n\n"
        f"{stickman_rules()}\n\n"
        "Retention rules (checked by a machine, a failure means a rewrite):\n"
        "- The first line is the hook: a pattern interrupt that lands in 0-2 seconds. Never open with hello, "
        "welcome, 'today we'll', 'in this video' or 'क्या आप जानते हैं'.\n"
        "- on_screen_hook_text: at most 6 words, bold text on screen during the hook.\n"
        "- loop_bridge: the last beat's words; they must run straight back into the hook so the Short loops.\n"
        "- keyword: the exact phrase people search for. The title is under 60 characters and starts with it "
        "(specific, no clickbait lies, no emojis); the description's first sentence contains it word for word.\n\n"
        f"JSON shape:\n{STICKMAN_JSON_SHAPE}")
    return system, prompt


STUDY_JSON_SHAPE = """{
  "title": "...", "keyword": "exact search phrase", "description": "3-5 sentences; the first contains the keyword",
  "tags": ["..."], "on_screen_hook_text": "max 6 words (Shorts only)",
  "segments": [
    {"beat": "problem|naive|breaks|intuition|solution|tradeoffs|takeaway",
     "heading": "chapter title (2-5 words)",
     "narration": "spoken words for this segment",
     "visual": {"type": "title|diagram|token_bucket|bars|bullets|compare|code|array|plot", ...}}
  ]
}
Visual fields by type:
  title:        {"text", "subtitle"}
  diagram:      {"title", "nodes": [{"id","label","kind": client|user|server|service|db|cache|queue|lb|gateway|box|cloud,
                 "col": 0-4, "row": 0-2}], "edges": [{"from","to","label"}], "flows": [{"path": [node ids]}],
                 "fail": [node ids that turn red], "highlight": [node ids]}
  token_bucket: {"capacity": 1-20, "refill_per_sec": n, "requests": [arrival times in seconds]}
  bars:         {"title", "items": [{"label","value"}], "unit"}
  bullets:      {"title", "items": ["short line", ...]}  (max 5)
  compare:      {"left": {"title","items": [...]}, "right": {"title","items": [...]}}
  code:         {"title", "lines": ["python-like pseudocode", ...]}  (max 12 lines)
  array:        {"values": [...], "pointers": [{"name","index"}], "highlight": [indices]}
  plot:         {"title", "series": [{"label","points": [[x,y], ...]}], "x_label", "y_label"}"""


OBJECT_JSON_SHAPE = """{
  "title": "...", "keyword": "exact search phrase", "description": "3-5 sentences; the first contains the keyword",
  "tags": ["..."], "on_screen_hook_text": "max 6 words (Shorts only)",
  "segments": [
    {"beat": "question|misconception|parts|how|numbers|payoff",
     "heading": "chapter title (2-5 words)",
     "narration": "spoken words for this segment",
     "visual": {"type": "object3d",
                "camera": {"focus": ["part ids to frame; [] = the whole object"]},
                "actions": [{"do": "explode|gather|ghost|solid|show|hide|pulse|tint|spin|wave|move|label|callout",
                             "at": "2-4 words copied EXACTLY from this segment's narration (the moment it happens)",
                             "id": "one part id (label, callout, spin), a wave id (wave) or a mechanism id (move)",
                             "ids": ["part ids (explode, gather, ghost, solid, show, hide, pulse, tint)"],
                             "text": "label: 1-4 words; callout: one approved number with its unit, e.g. 12.2 cm"}]}}
  ]
}
Actions: explode/gather open and close the outer shell; ghost makes parts see-through (to show what is inside),
solid undoes it; pulse makes a part glow once (when it is first named); tint warms a part (heating);
spin turns a part; wave plays one of the model's animated paths; move plays one of the model's mechanisms
(a key sliding in, a pin lifting; each once, in story order); label names a part on screen; callout shows a
big number next to a part. 1-4 actions per segment, never two labels at the same moment."""


def object_prompts(channel: dict[str, Any], topic: dict[str, Any], kind: str,
                   focus: dict[str, Any] | str | None = None) -> tuple[str, str]:
    """Prompts for the real-objects Study channel (renderer object3d): one object, its real parts, sourced facts."""
    from .config import video_spec
    from .object_renderer import catalogue, load_model
    from .study_planner import blueprint_text
    wps = channel["script"]["words_per_second"]
    spec = video_spec(channel, kind)
    model = load_model(topic["model"])
    system = (
        f"You are the presenter of '{channel['display_name']}', a channel that explains how real objects work, "
        "with an accurate 3D model of the object on screen the whole time. "
        f"{channel['script']['style']} Every sentence must be true for a typical real {model.get('title', 'object')}; "
        "use only the approved numbers, never invent a figure, a date, a brand or a statistic. "
        "In narration write units as words (2.45 gigahertz, 12.2 centimetres, 700 to 1200 watts) because it is read "
        "aloud; callout text uses the short form (2.45 GHz). "
        "No health, safety, financial or legal advice. Return JSON only.")
    blueprint = blueprint_text(topic)
    flow = " -> ".join(channel["script"]["flow"])
    if kind == "long":
        lo, hi = int(spec["min_seconds"] * wps * 0.92), int(spec["max_seconds"] * wps * 0.92)
        body = (f"Write a {spec['min_seconds'] // 60}-{spec['max_seconds'] // 60} minute long-form explainer: "
                f"{lo}-{hi} spoken words across 14-24 segments of 25-60 words (short segments keep the camera "
                f"moving). Follow {flow}: open on the question, correct the misconception, tour the parts (name each "
                "one as the camera reaches it), explain how it works step by step, give the numbers, then the "
                "payoff that answers the opening question. Blueprint:\n" + blueprint + "\n"
                f"The keyword is '{topic.get('keyword', topic['title'])}'. The title is a curious question or a "
                "plain 'How X works' (under 70 characters); no clickbait the video does not answer.")
    else:
        short = focus if isinstance(focus, dict) else {"title": str(focus or topic["title"]), "hook": "", "angle": "",
                                                       "cta": "The whole object, part by part, is on the channel."}
        cap = 0.4
        lo = int((spec["min_seconds"] - cap * 5) * wps)
        hi = int((spec["max_seconds"] - cap * 5) * wps * 0.95)
        body = (f"Write a standalone {spec['min_seconds']}-{spec['max_seconds']} second vertical Short titled around "
                f"'{short['title']}': {lo}-{hi} spoken words in 4-6 segments (question -> how -> numbers or "
                f"payoff).\nOpening line (the hook, keep its meaning, 0-2 s): {short['hook']}\n"
                f"Angle: {short['angle']}\nThe last segment ends with this call to action to the week's long-form "
                f"'{topic['title']}': {short['cta']}\n"
                "The picture is upright (9:16): frame one or two parts at a time. Give on_screen_hook_text (max 6 "
                "words). Never open with hello, welcome or 'did you know'. Title under 60 characters; the "
                "description's first sentence contains the keyword.\nWeek blueprint for context:\n" + blueprint)
    prompt = (f"Object: {topic['title']}.\n{catalogue(model)}\n\n{body}\n\nJSON shape:\n{OBJECT_JSON_SHAPE}")
    return system, prompt


NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def unapproved_numbers(script: dict[str, Any], facts: list[dict[str, Any]]) -> list[str]:
    """Numbers said or shown that are not in the week's approved facts (small counting numbers are fine)."""
    allowed = set()
    for f in facts or []:
        allowed.update(n.replace(",", "") for n in NUMBER_RE.findall(str(f.get("value", ""))))
    bad = []
    for seg in script.get("segments", []):
        texts = [seg.get("narration", "")] + [str(a.get("text", "")) for a in (seg.get("visual") or {}).get("actions") or []
                                               if isinstance(a, dict) and a.get("do") == "callout"]
        for text in texts:
            for n in NUMBER_RE.findall(text):
                v = n.replace(",", "")
                if v not in allowed and not (v.isdigit() and int(v) <= 12):
                    bad.append(n)
    return sorted(set(bad))


def check_object_references(script: dict[str, Any], model: dict[str, Any]) -> list[str]:
    ids = {p["id"] for p in model.get("parts", [])}
    waves = set((model.get("waves") or {}).keys())
    motions = set((model.get("motions") or {}).keys())
    errors = []
    for i, seg in enumerate(script.get("segments", [])):
        vis = seg.get("visual") or {}
        if vis.get("type") != "object3d":
            errors.append(f"segments[{i}]: visual.type must be object3d")
            continue
        for pid in (vis.get("camera") or {}).get("focus") or []:
            if pid not in ids:
                errors.append(f"segments[{i}]: camera focus {pid!r} is not a part of the model")
        for a in vis.get("actions") or []:
            if not isinstance(a, dict):
                continue
            if a.get("do") == "wave":
                if a.get("id") not in waves:
                    errors.append(f"segments[{i}]: wave {a.get('id')!r} is not one of {sorted(waves)}")
                continue
            if a.get("do") == "move":
                if a.get("id") not in motions:
                    errors.append(f"segments[{i}]: mechanism {a.get('id')!r} is not one of {sorted(motions)}")
                continue
            for pid in (a.get("ids") or []) + ([a["id"]] if a.get("id") else []):
                if pid not in ids:
                    errors.append(f"segments[{i}]: action {a.get('do')} names unknown part {pid!r}")
            said = " ".join(str(seg.get("narration", "")).lower().split())
            at = " ".join(str(a.get("at", "")).lower().split())
            if at and re.sub(r"[^a-z0-9 .]", "", at) not in re.sub(r"[^a-z0-9 .]", "", said):
                errors.append(f"segments[{i}]: action 'at' {a.get('at')!r} is not in the narration")
    return errors


def study_prompts(channel: dict[str, Any], topic: dict[str, Any], kind: str,
                  focus: dict[str, Any] | str | None = None) -> tuple[str, str]:
    """Prompts from a study_planner week plan; `focus` is one of its 4 Short specs for kind='short'."""
    from .config import video_spec
    from .study_planner import blueprint_text
    wps = channel["script"]["words_per_second"]
    spec = video_spec(channel, kind)
    pause = float(channel["script"].get("pause_before_reveal", 0.6))
    flow = " -> ".join(channel["script"]["flow"])
    system = (
        f"You are the lead instructor of '{channel['display_name']}', a programming education channel in the style of "
        "clear visual explainers (architecture diagrams, step-by-step animations). "
        f"{channel['script']['style']} Technically precise; if a number is an estimate say so. Return JSON only.")
    blueprint = blueprint_text(topic) if topic.get("long_form") else ""
    if kind == "long":
        lo, hi = int(spec["min_seconds"] * wps * 0.92), int(spec["max_seconds"] * wps * 0.92)
        body = (f"Write an {spec['min_seconds'] // 60}-{spec['max_seconds'] // 60} minute long-form lesson: "
                f"{lo}-{hi} spoken words across 14-22 segments (60-110 words each). Follow {flow}: the problem, the "
                "naive approach, exactly why it breaks (with numbers), the visual intuition, the scalable solution, "
                "then trade-offs and the one-line interview takeaway. Use this blueprint:\n" + blueprint + "\n"
                "Each segment gets one visual; diagrams build up across segments (repeat node ids so the picture "
                f"stays consistent). The keyword is '{topic.get('keyword', topic['title'])}'.")
    else:
        short = focus if isinstance(focus, dict) else {"title": str(focus or topic["title"]), "hook": "", "angle": "",
                                                       "cta": "Full lesson on the channel."}
        cap = 0.4
        lo = int((spec["min_seconds"] - cap * 5) * wps)
        hi = int((spec["max_seconds"] - cap * 5) * wps * 0.95)
        body = (f"Write a standalone {spec['min_seconds']}-{spec['max_seconds']} second vertical Short titled around "
                f"'{short['title']}': {lo}-{hi} spoken words in 4-5 segments (problem -> intuition -> solution -> "
                f"takeaway, optional breaks).\nOpening line (the hook, keep its meaning, 0-2 s): {short['hook']}\n"
                f"Angle: {short['angle']}\nThe last segment ends with this call to action to the week's long-form "
                f"lesson '{topic['title']}': {short['cta']}\n"
                "It is composed natively for a phone held upright: diagrams have at most 4 nodes stacked top to "
                "bottom (col 0-1, row 0-3), short labels, no wide tables. Give on_screen_hook_text (max 6 words). "
                "Never open with hello, welcome or 'did you know'. Title under 60 characters, starting with the "
                "keyword; the description's first sentence contains the keyword.\nWeek blueprint for context:\n"
                + blueprint)
    _ = pause
    prompt = (f"Topic: {topic['title']} (track: {topic.get('track', '')}).\n"
              f"Viewers already know: {', '.join(topic.get('prerequisites', [])) or 'basics only'}.\n\n"
              f"{body}\n\nJSON shape:\n{STUDY_JSON_SHAPE}")
    return system, prompt


FACT_SYSTEM = ("You are a meticulous fact-checker for an educational video channel. Check every factual claim in the "
               "script. Flag anything false, misleading, oversimplified to the point of being wrong, or stated with "
               "more certainty than the evidence supports. Also flag medical, financial, legal or political advice. "
               "Return JSON only.")


def fact_prompt(script: dict[str, Any]) -> str:
    return ("Script JSON:\n" + json.dumps(script, ensure_ascii=False) +
            '\n\nReturn {"verdict": "pass" or "fix", "issues": [{"quote": "...", "problem": "...", "fix": "..."}]}. '
            "Use 'pass' only when every claim is accurate.")


def revise_prompt(script: dict[str, Any], notes: list[str], shape: str) -> str:
    return ("Improve this script. Keep what works, fix every note, keep the same JSON shape and language.\n\n"
            "Notes:\n- " + "\n- ".join(notes) + "\n\nCurrent JSON:\n" + json.dumps(script, ensure_ascii=False) +
            f"\n\nJSON shape:\n{shape}")


# ------------------------------------------------------------------ pipeline

def normalise(raw: dict[str, Any], channel: dict[str, Any], item_id: str, kind: str, **extra: Any) -> dict[str, Any]:
    script = copy.deepcopy(raw)
    script.update({"id": item_id, "channel": channel["name"], "kind": kind, "language": channel["language"], **extra})
    script["title"] = re.sub(r"\s+#shorts\b", "", str(script.get("title", "")), flags=re.I).strip()[:90]
    tags = script.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    script["tags"] = [str(t).strip().lstrip("#") for t in tags if str(t).strip()][:20]
    if channel.get("renderer") == "object3d":
        for seg in script.get("segments", []):
            vis = seg.get("visual") if isinstance(seg.get("visual"), dict) else {}
            vis["type"] = "object3d"
            vis["actions"] = [a for a in (vis.get("actions") or [])
                              if isinstance(a, dict) and a.get("do") in schemas.OBJECT_ACTIONS][:6]
            cam = vis.get("camera") if isinstance(vis.get("camera"), dict) else {}
            cam["focus"] = [str(x) for x in (cam.get("focus") or []) if isinstance(x, str)]
            vis["camera"] = cam
            seg["visual"] = vis
        return script
    if channel.get("renderer") == "stickman":
        from . import stickman_renderer as sr
        for i, beat in enumerate(script.get("beats", [])):
            beat.setdefault("sfx", "none")
            vis = beat.get("visual") if isinstance(beat.get("visual"), dict) else {}
            beat["visual"] = sr.clean_visual(vis, i)
        return script
    for beat in script.get("beats", []):
        beat.setdefault("sfx", "none")
        vis = beat.setdefault("visual", {})
        vis.setdefault("camera", "dolly_in")
        if vis.get("hero") not in schemas.BLENDER_HEROES:
            vis["hero"] = "orb"
        if vis.get("camera") not in schemas.BLENDER_CAMERAS:
            vis["camera"] = "dolly_in"
        if channel["language"] != "en":
            vis.pop("label", None)  # Blender cannot shape Devanagari: captions carry the words
        elif "label" in vis:
            vis["label"] = str(vis["label"])[:24]
    return script


def validate_script(script: dict[str, Any]) -> list[str]:
    beats = script.get("beats") or []
    stick = bool(beats) and isinstance(beats[0].get("visual"), dict) and "action" in beats[0]["visual"]
    schema = (schemas.STICKMAN_SCRIPT if stick else schemas.SHORT_SCRIPT) if "beats" in script else schemas.STUDY_TOPIC
    errors = schemas.validate(script, schema)
    if "segments" in script:
        errors += schemas.check_study_references(script)
    return errors


def study_extra(topic: dict[str, Any], focus: Any) -> dict[str, Any]:
    extra = {"track": topic.get("track", ""), "topic_id": topic["id"]}
    if topic.get("week"):
        extra.update(week=int(topic["week"]), cycle=int(topic.get("cycle", 1)))
    if isinstance(focus, dict) and focus.get("cta"):
        extra["cta"] = focus["cta"]
    return extra


def guarded(script: dict[str, Any], channel: dict[str, Any], factory: dict[str, Any], llm: Any, system: str,
            shape: str, log=print) -> retention_guard.GuardResult:
    """retention_guard.enforce with the writer as the tightener (one LLM call, then deterministic cuts)."""
    def tighten_fn(s: dict[str, Any], target: float) -> dict[str, Any] | None:
        if llm is None:
            return None
        wps = float(channel["script"]["words_per_second"])
        note = (f"Too long. Tighten to at most {int((target - 1.5) * wps)} spoken words in total "
                f"(about {target:.0f} seconds). Keep the hook, the payoff and the loop; cut the weakest middle line.")
        try:
            raw = ask(llm, system, revise_prompt(s, [note], shape), task="script")
            keep = {k: s[k] for k in ("topic", "track", "topic_id", "week", "cycle", "cta") if k in s}
            return normalise(raw, channel, s["id"], s["kind"], **keep)
        except Exception as exc:
            log(f"[retention] tighten call failed: {type(exc).__name__}")
            return None
    return retention_guard.enforce(script, channel, factory, tighten_fn=tighten_fn, log=log)


def generate(llm: Any, channel: dict[str, Any], factory: dict[str, Any], *, item_id: str, kind: str,
             topic: Any, focus: Any = None, log=print) -> dict[str, Any]:
    """Draft, check and revise one script with the LLM router. Raises ScriptRejected."""
    quality = factory["quality"]
    model = None
    if channel["renderer"] == "object3d":
        from .object_renderer import load_model
        model = load_model(topic["model"])
        system, prompt = object_prompts(channel, topic, kind, focus)
        shape, extra, task = OBJECT_JSON_SHAPE, study_extra(topic, focus), "manim"
    elif channel["renderer"] == "manim":
        system, prompt = study_prompts(channel, topic, kind, focus)
        shape, extra, task = STUDY_JSON_SHAPE, study_extra(topic, focus), "manim"
    else:
        system, prompt = short_prompts(channel, topic)
        shape = STICKMAN_JSON_SHAPE if channel.get("renderer") == "stickman" else SHORT_JSON_SHAPE
        extra, task = {"topic": topic}, "script"
    raw = ask(llm, system, prompt, task=task)
    best, best_score = None, -1.0
    for round_no in range(int(quality.get("revise_rounds", 2)) + 1):
        script = normalise(raw, channel, item_id, kind, **extra)
        notes = [f"Schema: {e}" for e in validate_script(script)[:8]]
        if model is not None:
            notes += [f"3D: {e}" for e in check_object_references(script, model)[:8]]
            notes += [f"Facts: {n} is not an approved number; use only the approved facts or say it without a figure"
                      for n in unapproved_numbers(script, topic.get("facts") or [])[:6]]
        banned = check_safety(script, quality["banned_topics"])
        if banned:
            raise ScriptRejected(f"{item_id}: touches banned topics {banned}")
        if not notes:
            facts = ask(llm, FACT_SYSTEM, fact_prompt(script), task="fact_check", temperature=0.2)
            facts = facts if isinstance(facts, dict) else {}
            verdict = str(facts.get("verdict", "")).strip().lower()
            issues = [i for i in (facts.get("issues") or []) if isinstance(i, dict)]
            # Listed issues always count; an empty or malformed reply is not a pass (a weak or broken provider
            # must not wave a script through unchecked).
            notes += [f"Fact-check: '{i.get('quote', '')}' - {i.get('problem', '')} -> {i.get('fix', '')}"
                      for i in issues[:6]]
            if verdict != "pass" and not issues:
                notes.append("Fact-check: the checker gave no clear verdict; make every claim plainly accurate "
                             "and verifiable so it can be checked again.")
            score, r_notes = score_retention(script, channel)
            guard = retention_guard.check_script(script, channel, factory)
            log(f"[script] {item_id} round {round_no}: retention {score}/10, {len(notes)} fact/schema notes, "
                f"{len(guard.errors)} guard issues")
            if not notes and score > best_score:
                best, best_score = script, score
            if not notes and not guard.errors and score >= quality["min_retention_score"]:
                return script
            notes += guard.errors + r_notes
        if round_no < int(quality.get("revise_rounds", 2)):
            raw = ask(llm, system, revise_prompt(script, notes, shape), task=task)
    if best is not None and best_score >= quality["min_retention_score"] - 1.5:
        result = guarded(best, channel, factory, llm, system, shape, log)
        if result.ok:
            return result.script
        raise ScriptRejected(f"{item_id}: retention guard: {'; '.join(result.errors[:4])}")
    if best is None:
        raise ScriptRejected(f"{item_id}: every draft still had fact-check or schema notes "
                             f"(last round: {'; '.join(notes[:2])[:300]})")
    raise ScriptRejected(f"{item_id}: no draft passed (best retention {best_score})")


# ------------------------------------------------------------------ topics

def pick_topics(channel: dict[str, Any], n: int, used: list[str], llm: Any = None, seed: str = "") -> list[str]:
    """Fresh topics: LLM ideas when available, else unused seeds (deterministic per week)."""
    used_low = {u.lower() for u in used}
    topics: list[str] = []
    if llm is not None:
        system = (f"You plan topics for '{channel['display_name']}'. Return JSON only.")
        prompt = (f"Series: {', '.join(channel['topics']['series'])}. Example topics: "
                  f"{'; '.join(channel['topics']['seeds'][:6])}.\nAlready covered (do not repeat): "
                  f"{'; '.join(used[-60:]) or 'none'}.\nAvoid: {', '.join(channel['topics']['avoid'])}.\n"
                  f"Give {n + 3} new, specific, highly curious everyday-science topics in "
                  f"{'English' if channel['language'] == 'en' else 'Hindi (Devanagari)'}. "
                  'Return {"topics": ["..."]}.')
        try:
            data = ask(llm, system, prompt, task="topics")
            topics = [t for t in data.get("topics", []) if isinstance(t, str) and t.lower() not in used_low]
        except Exception as exc:
            print(f"[topics] ideation failed, using seeds: {exc}")
    seeds = [s for s in channel["topics"]["seeds"] if s.lower() not in used_low] or list(channel["topics"]["seeds"])
    random.Random(seed or channel["name"]).shuffle(seeds)
    for s in seeds:
        if len(topics) >= n:
            break
        if s not in topics:
            topics.append(s)
    while len(topics) < n:
        topics.append(seeds[len(topics) % len(seeds)])
    return topics[:n]
