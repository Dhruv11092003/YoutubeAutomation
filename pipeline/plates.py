"""Painted background plates for the stick-figure stories (one per place, shared by the scenes set there).

Why (2026-12-09): the top story-Shorts channel in this style (Ricks Clips, 10-36M views a Short) draws simple 2D
stick figures with big white heads, our kind of character, but puts them in rich, colourful 3D-looking worlds. Our
flat one-colour sets were the main reason viewers called the videos static. A plate is an EMPTY place (no people,
no text); the original characters are still drawn on top in code.

Pictures come from pipeline/illustrator.py's free providers (Cloudflare FLUX first). A video never waits on them:
a place with no plate keeps the old flat set, and offline runs (tests) skip plates entirely.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import illustrator, log

L = log.get(__name__)
STYLE = ("empty background environment for a cartoon, stylized low-poly 3D diorama, vivid saturated colours, soft "
         "cinematic light, eye-level camera, a clear open floor across the lower third, simple uncluttered middle, "
         "NO people, NO characters, NO animals, no faces, no text, no letters, no logos, no watermark, not "
         "photorealistic")
MAX_PLACES = 4      # a 30 s Short needs 2-4 places; more costs image allowance and breaks continuity
BUDGET = 240        # seconds a video may wait for its plates


def place_key(place: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", str(place or "").lower()).strip()[:80]


def make_plates(scenes: list[dict], topic: str, seed: int, out_dir: Path) -> dict[str, str]:
    """{place_key: image path} for the distinct places of a script (most used first, at most MAX_PLACES).
    Scenes whose place got no picture keep the flat set."""
    counts: dict[str, int] = {}
    for sc in scenes:
        k = place_key(sc.get("place"))
        if k:
            counts[k] = counts.get(k, 0) + 1
    places = sorted(counts, key=counts.get, reverse=True)[:MAX_PLACES]
    if not places:
        return {}
    prompts = [f"{p}, a setting for a short story about {topic}" for p in places]
    try:
        res = illustrator.illustrate_all(prompts, "", seed, out_dir, budget=BUDGET, use_horde=False, style=STYLE)
    except Exception as exc:  # never lose a video over backgrounds
        L.warning(f"background plates failed: {str(exc)[:160]}")
        return {}
    out = {p: str(path) for p, (path, _) in zip(places, res) if path}
    L.info(f"background plates: {len(out)}/{len(places)} places painted ({', '.join(out)})")
    return out
