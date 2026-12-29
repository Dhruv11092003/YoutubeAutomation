"""JSON schemas for scripts, study topics and the weekly manifest, plus a small validator.

The validator covers the JSON-Schema subset used here (type, required, properties,
additionalProperties, items, enum, minLength, maxLength, minimum, maximum, minItems,
maxItems, pattern, anyOf), so no extra dependency is needed on Kaggle or GitHub Actions.
"""
from __future__ import annotations

import re
from typing import Any

BLENDER_CAMERAS = ["dolly_in", "orbit", "crane_up", "whip_pan", "push_low", "static"]
BLENDER_HEROES = ["orb", "crystal", "planet", "moon", "droplet", "gear", "bulb", "tree", "rocket",
                  "cube", "cloud", "wave", "heart", "brain", "magnet", "ice", "flame", "leaf", "bee", "house"]
SHORT_ROLES = ["hook", "stakes", "curiosity", "twist", "payoff", "loop", "cta"]
STUDY_BEATS = ["problem", "naive", "breaks", "intuition", "solution", "tradeoffs", "takeaway"]
# Real-object lessons (renderer object3d): question -> misconception -> parts tour -> how it works -> numbers -> payoff
OBJECT_BEATS = ["question", "misconception", "parts", "how", "numbers", "payoff"]
OBJECT_ACTIONS = ["show", "hide", "explode", "gather", "ghost", "solid", "spin", "tint", "pulse", "wave", "move",
                  "label", "callout"]
_OBJECT_ACTION = {"type": "object", "required": ["do", "at"],
                  "properties": {"do": {"enum": OBJECT_ACTIONS}, "at": {"type": "string", "minLength": 1},
                                 "ids": {"type": "array", "items": {"type": "string"}}, "id": {"type": "string"},
                                 "text": {"type": "string", "maxLength": 40}, "color": {"type": "string"},
                                 "side": {"enum": ["right", "left", "up", "down"]},
                                 "from": {"type": "string"}, "to": {"type": "string"},
                                 "standing": {"type": "boolean"}, "deg_per_s": {"type": "number"},
                                 "dur": {"type": "number", "minimum": 0.3, "maximum": 30}}}
NODE_KINDS = ["client", "user", "server", "service", "db", "cache", "queue", "lb", "gateway", "box", "cloud"]
VISUAL_TYPES = ["title", "diagram", "token_bucket", "bars", "bullets", "compare", "code", "array", "plot", "object3d"]
STATUSES = ["rendered", "uploading", "scheduled", "published", "uploaded", "failed", "skipped"]
VISUAL_MODES = ["parallax_25d", "blender_3d", "ai_video_hook"]
PARTICLES = ["dust", "embers", "fog", "sparks", "snow", "none"]

_STR = {"type": "string", "minLength": 1}

BLENDER_VISUAL = {
    "type": "object",
    "required": ["camera", "hero"],
    "properties": {
        "camera": {"enum": BLENDER_CAMERAS},
        "hero": {"enum": BLENDER_HEROES},
        "label": {"type": "string", "maxLength": 24},
        "mood": {"type": "string"},
        "setting": {"type": "string"},
        "props": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
        "mode": {"enum": VISUAL_MODES},
        "particles": {"enum": PARTICLES},
    },
}

# One 2-3 s sub-shot idea from the scene director (Kimi K3): what the camera sees next.
SCENE_SHOT = {
    "type": "object",
    "required": ["camera", "hero"],
    "properties": {
        "camera": {"enum": BLENDER_CAMERAS},
        "hero": {"enum": BLENDER_HEROES},
        "mood": {"enum": ["calm", "tense", "wonder", "warm", "dramatic"]},
        "mode": {"enum": VISUAL_MODES},
        "particles": {"enum": PARTICLES},
        "motion": {"enum": ["push_in", "pull_out", "pan_left", "pan_right", "rise", "drift"]},
        "focus": {"type": "string", "maxLength": 80},
    },
}

IMAGE_SHOT = {
    "type": "object",
    "required": ["image"],
    "properties": {
        "image": {"type": "string", "minLength": 12, "maxLength": 400},
        "mood": {"enum": ["calm", "tense", "wonder", "warm", "dramatic"]},
        "particles": {"enum": PARTICLES},
        "motion": {"enum": ["push_in", "pull_out", "pan_left", "pan_right", "rise", "drift"]},
    },
}

IMAGE_PLAN = {
    "type": "object",
    "required": ["beats"],
    "properties": {
        "cast": {"type": "string", "maxLength": 400},
        "beats": {"type": "array", "minItems": 1, "maxItems": 12,
                  "items": {"type": "object", "required": ["shots"],
                            "properties": {"shots": {"type": "array", "minItems": 1, "maxItems": 6,
                                                     "items": IMAGE_SHOT}}}},
    },
}

SCENE_PLAN = {
    "type": "object",
    "required": ["beats"],
    "properties": {
        "palette": {"enum": ["cool_dusk", "warm_sunset"]},
        "beats": {"type": "array", "minItems": 1, "maxItems": 12,
                  "items": {"type": "object", "required": ["shots"],
                            "properties": {"shots": {"type": "array", "minItems": 1, "maxItems": 6,
                                                     "items": SCENE_SHOT}}}},
    },
}

SHORT_SCRIPT = {
    "type": "object",
    "required": ["id", "channel", "kind", "language", "title", "description", "tags", "beats"],
    "properties": {
        "id": {"type": "string", "pattern": r"^[a-z0-9_\-]+$"},
        "channel": {"enum": ["english", "hindi", "study"]},
        "kind": {"enum": ["short"]},
        "language": {"enum": ["en", "hi"]},
        "topic": {"type": "string"},
        "keyword": {"type": "string", "minLength": 2, "maxLength": 60},
        "on_screen_hook_text": {"type": "string", "minLength": 2, "maxLength": 60},
        "loop_bridge": {"type": "string", "minLength": 2, "maxLength": 300},
        "title": {"type": "string", "minLength": 5, "maxLength": 90},
        "description": {"type": "string", "minLength": 20, "maxLength": 4500},
        "tags": {"type": "array", "items": _STR, "minItems": 3, "maxItems": 20},
        "beats": {
            "type": "array", "minItems": 5, "maxItems": 12,
            "items": {
                "type": "object",
                "required": ["role", "text", "visual"],
                "properties": {
                    "role": {"enum": SHORT_ROLES},
                    "text": {"type": "string", "minLength": 2, "maxLength": 400},
                    "sfx": {"enum": ["whoosh", "hit", "rise", "pop", "none"]},
                    "visual": BLENDER_VISUAL,
                },
            },
        },
        "facts": {"type": "array", "items": {"type": "object"}},
    },
}

# The Hindi channel's stick-figure scene (pipeline/stickman.py clean_scene + a painted-background place).
STICKMAN_VISUAL = {
    "type": "object",
    "required": ["action", "expression", "set", "camera", "speaker"],
    "properties": {
        "action": _STR, "expression": _STR, "set": _STR, "camera": _STR,
        "speaker": {"enum": ["narrator", "hero", "friend"]},
        "props": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
        "reaction": {"type": "string", "maxLength": 28},
        "objects": {"type": "array", "maxItems": 3},
        "place": {"type": "string", "maxLength": 120},
    },
}

STICKMAN_SCRIPT = {**SHORT_SCRIPT, "properties": {**SHORT_SCRIPT["properties"], "beats": {
    **SHORT_SCRIPT["properties"]["beats"],
    "items": {**SHORT_SCRIPT["properties"]["beats"]["items"],
              "properties": {**SHORT_SCRIPT["properties"]["beats"]["items"]["properties"], "visual": STICKMAN_VISUAL}}}}}

_NODE = {"type": "object", "required": ["id", "label"],
         "properties": {"id": _STR, "label": _STR, "kind": {"enum": NODE_KINDS},
                        "col": {"type": "number"}, "row": {"type": "number"}}}
_EDGE = {"type": "object", "required": ["from", "to"],
         "properties": {"from": _STR, "to": _STR, "label": {"type": "string"}}}

STUDY_VISUAL = {
    "type": "object",
    "required": ["type"],
    "properties": {
        "type": {"enum": VISUAL_TYPES},
        "text": {"type": "string"},
        "title": {"type": "string"},
        "subtitle": {"type": "string"},
        "nodes": {"type": "array", "items": _NODE, "maxItems": 12},
        "edges": {"type": "array", "items": _EDGE, "maxItems": 20},
        "flows": {"type": "array", "items": {"type": "object", "required": ["path"],
                                             "properties": {"path": {"type": "array", "items": _STR, "minItems": 2}}}},
        "fail": {"type": "array", "items": _STR},
        "highlight": {"type": "array"},
        "items": {"type": "array"},
        "capacity": {"type": "number", "minimum": 1, "maximum": 20},
        "refill_per_sec": {"type": "number", "minimum": 0},
        "requests": {"type": "array", "items": {"type": "number"}},
        "values": {"type": "array"},
        "pointers": {"type": "array"},
        "lines": {"type": "array", "items": {"type": "string"}},
        "series": {"type": "array"},
        "left": {"type": "object"},
        "right": {"type": "object"},
        # object3d: where the camera looks and what happens, each action on a word of the narration
        "camera": {"type": "object", "properties": {"focus": {"type": "array", "items": {"type": "string"}},
                                                    "angle": {"type": "number"}, "height": {"type": "number"}}},
        "actions": {"type": "array", "items": _OBJECT_ACTION, "maxItems": 8},
    },
}

STUDY_TOPIC = {
    "type": "object",
    "required": ["id", "channel", "kind", "title", "description", "tags", "segments"],
    "properties": {
        "id": {"type": "string", "pattern": r"^[a-z0-9_\-]+$"},
        "channel": {"enum": ["study"]},
        "kind": {"enum": ["long", "short"]},
        "language": {"enum": ["en"]},
        "track": {"type": "string"},
        "topic_id": {"type": "string"},
        "keyword": {"type": "string", "minLength": 2, "maxLength": 60},
        "on_screen_hook_text": {"type": "string", "minLength": 2, "maxLength": 60},
        "cta": {"type": "string", "maxLength": 200},
        "week": {"type": "integer", "minimum": 1, "maximum": 12},
        "cycle": {"type": "integer", "minimum": 1},
        "title": {"type": "string", "minLength": 5, "maxLength": 90},
        "description": {"type": "string", "minLength": 20, "maxLength": 4500},
        "tags": {"type": "array", "items": _STR, "minItems": 3, "maxItems": 25},
        "segments": {
            "type": "array", "minItems": 4, "maxItems": 40,
            "items": {
                "type": "object",
                "required": ["beat", "narration", "visual"],
                "properties": {
                    "beat": {"enum": STUDY_BEATS + OBJECT_BEATS},
                    "heading": {"type": "string"},
                    "narration": {"type": "string", "minLength": 10, "maxLength": 2500},
                    "visual": STUDY_VISUAL,
                },
            },
        },
    },
}

MANIFEST_ITEM = {
    "type": "object",
    "required": ["id", "channel", "kind", "title", "description", "tags", "publish_at", "status", "privacy",
                 "ai_disclosure", "category_id", "language"],
    "properties": {
        "id": {"type": "string", "pattern": r"^[a-z0-9_\-]+$"},
        "channel": {"enum": ["english", "hindi", "study"]},
        "kind": {"enum": ["short", "long"]},
        "title": {"type": "string", "minLength": 1, "maxLength": 100},
        "description": {"type": "string", "maxLength": 5000},
        "tags": {"type": "array", "items": {"type": "string"}},
        "publish_at": {"type": "string", "pattern": r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$"},
        "timezone": {"type": "string"},
        "drive_file_id": {"type": ["string", "null"]},
        "thumbnail_file_id": {"type": ["string", "null"]},
        "status": {"enum": STATUSES},
        "youtube_video_id": {"type": ["string", "null"]},
        "privacy": {"enum": ["private", "unlisted", "public"]},
        "ai_disclosure": {"type": "boolean"},
        "category_id": {"type": "string", "pattern": r"^\d+$"},
        "language": {"enum": ["en", "hi"]},
        "duration_seconds": {"type": ["number", "null"]},
        "attempts": {"type": "integer", "minimum": 0},
        "error": {"type": ["string", "null"]},
    },
}

MANIFEST = {
    "type": "object",
    "required": ["week", "generated_at", "items"],
    "properties": {
        "week": {"type": "string", "pattern": r"^\d{4}-W\d\d$"},
        "generated_at": {"type": "string"},
        "dry_run": {"type": "boolean"},
        "items": {"type": "array", "items": MANIFEST_ITEM},
    },
}

_TYPES = {
    "string": str, "number": (int, float), "integer": int, "boolean": bool,
    "object": dict, "array": list, "null": type(None),
}


def _type_ok(value: Any, expected: str | list[str]) -> bool:
    names = expected if isinstance(expected, list) else [expected]
    for name in names:
        py = _TYPES[name]
        if name in ("number", "integer") and isinstance(value, bool):
            continue
        if isinstance(value, py):
            return True
    return False


def validate(obj: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Return a list of human-readable errors (empty when valid)."""
    errors: list[str] = []
    if "anyOf" in schema:
        if all(validate(obj, sub, path) for sub in schema["anyOf"]):
            errors.append(f"{path}: matches none of anyOf")
    if "type" in schema and not _type_ok(obj, schema["type"]):
        return errors + [f"{path}: expected {schema['type']}, got {type(obj).__name__}"]
    if "enum" in schema and obj not in schema["enum"]:
        errors.append(f"{path}: {obj!r} not in {schema['enum']}")
    if isinstance(obj, str):
        if len(obj) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(obj) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], obj):
            errors.append(f"{path}: {obj!r} does not match {schema['pattern']}")
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if "minimum" in schema and obj < schema["minimum"]:
            errors.append(f"{path}: {obj} < {schema['minimum']}")
        if "maximum" in schema and obj > schema["maximum"]:
            errors.append(f"{path}: {obj} > {schema['maximum']}")
    if isinstance(obj, dict):
        for key in schema.get("required", []):
            if key not in obj:
                errors.append(f"{path}: missing '{key}'")
        props = schema.get("properties", {})
        for key, value in obj.items():
            if key in props:
                errors.extend(validate(value, props[key], f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected '{key}'")
    if isinstance(obj, list):
        if len(obj) < schema.get("minItems", 0):
            errors.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(obj) > schema["maxItems"]:
            errors.append(f"{path}: more than {schema['maxItems']} items")
        if "items" in schema:
            for i, value in enumerate(obj):
                errors.extend(validate(value, schema["items"], f"{path}[{i}]"))
    return errors


def check_study_references(topic: dict[str, Any]) -> list[str]:
    """Edges and flows must point at nodes that exist in the same diagram."""
    errors = []
    for i, seg in enumerate(topic.get("segments", [])):
        vis = seg.get("visual", {})
        if vis.get("type") != "diagram":
            continue
        ids = {n["id"] for n in vis.get("nodes", [])}
        for e in vis.get("edges", []):
            for end in (e.get("from"), e.get("to")):
                if end not in ids:
                    errors.append(f"segments[{i}]: edge endpoint {end!r} is not a node")
        for f in vis.get("flows", []):
            for nid in f.get("path", []):
                if nid not in ids:
                    errors.append(f"segments[{i}]: flow node {nid!r} is not a node")
        for nid in vis.get("fail", []):
            if nid not in ids:
                errors.append(f"segments[{i}]: fail node {nid!r} is not a node")
    return errors
