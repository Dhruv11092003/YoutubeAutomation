"""Hindi channel visuals: the original Chintu stick-figure animation, rendered on Kaggle.

Owner, 2026-12-23: moving the factory to Kaggle was only meant to move the compute; the Hindi channel keeps its
stick-figure look. So this module does not redraw anything itself: it calls the same engine the channel always used
(pipeline/stickman.py and pipeline/story_objects.py, shipped inside the kernel bundle) with the same scene specs:
  * every beat of the script is one stick-figure scene (action, expression, props, set, a second character, story
    objects the hero interacts with, a zoom inset, a reaction word), with a camera cut about every 2.3 s;
  * each scene's "place" gets a painted background plate (pipeline/plates.py's style: an EMPTY low-poly diorama,
    no people), made with the free picture providers of image_gen.py; a place without a picture keeps the flat set;
  * scene 1 punches in with the hook text, as before.
"""
from __future__ import annotations

import json
import re
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Callable

# Same wording as pipeline/plates.py (a test keeps them identical; importing it would pull in the old providers).
PLATE_STYLE = ("empty background environment for a cartoon, stylized low-poly 3D diorama, vivid saturated colours, soft "
               "cinematic light, eye-level camera, a clear open floor across the lower third, simple uncluttered middle, "
               "NO people, NO characters, NO animals, no faces, no text, no letters, no logos, no watermark, not "
               "photorealistic")
MAX_PLACES = 4
HERO = "चिंटू"
HERO_LOOK = "a curious stick man with one curl of hair and an orange muffler"
SPEC_KEYS = ("action", "expression", "props", "set", "with", "with_action", "with_expression", "camera", "reaction",
             "speaker", "objects", "hero_does", "zoom", "place")


def engine():
    from pipeline import stickman
    return stickman


def place_key(place: Any) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", str(place or "").lower()).strip()[:80]


def clean_visual(vis: dict[str, Any] | None, index: int) -> dict[str, Any]:
    """A beat's visual as a valid stick-figure scene spec (unknown actions, props... fall back to the engine's own
    defaults, exactly as in the old pipeline), plus its place."""
    vis = dict(vis or {})
    spec = engine().clean_scene(vis, index)
    spec["place"] = re.sub(r"\s+", " ", str(vis.get("place") or "")).strip()[:120]
    return spec


def prompt_lists() -> dict[str, str]:
    """The option lists the script writer may use (the same lists the old Hindi script prompt gave)."""
    sm = engine()
    from pipeline import story_objects as SO
    return {"actions": ", ".join(sm.ACTIONS), "expressions": ", ".join(sm.EXPRESSIONS), "props": ", ".join(sm.PROPS),
            "sets": ", ".join(x for x in sm.SETS if x != "hospital"),
            "friends": ", ".join(f for f in sm.FRIENDS if f != "doctor"), "cameras": ", ".join(sm.CAMERAS),
            "objects_guide": SO.PROMPT_GUIDE}


def scene_bounds(timing: dict[str, Any], n: int) -> list[tuple[float, float]]:
    """[start, end) of each beat's scene in seconds: from its first spoken word to the next beat's, the first
    from 0 and the last to the end of the narration, so the scenes tile the whole voice track."""
    fps = 30
    total = int(round(float(timing["duration"]) * fps))
    segs = sorted(timing.get("segments") or [], key=lambda s: s["index"])
    starts = [0] + [int(round(float(s["start"]) * fps)) for s in segs[1:n]]
    while len(starts) < n:   # fewer voiced segments than beats: share the rest evenly
        starts.append(starts[-1] + max(1, (total - starts[-1]) // (n - len(starts) + 1)))
    edges = starts + [total]
    return [(edges[i] / fps, max(edges[i] + 1, edges[i + 1]) / fps) for i in range(n)]


def make_plates(specs: list[dict[str, Any]], topic: str, gen: Any, out_dir: Path, seed: int,
                size: tuple[int, int], log: Callable[[str], None] = print) -> dict[str, str]:
    """{place_key: picture} for the distinct places (most used first, at most MAX_PLACES); never fails a video."""
    counts: dict[str, int] = {}
    for sp in specs:
        k = place_key(sp.get("place"))
        if k:
            counts[k] = counts.get(k, 0) + 1
    out: dict[str, str] = {}
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, key in enumerate(sorted(counts, key=counts.get, reverse=True)[:MAX_PLACES]):
        path = out_dir / f"plate_{i}.png"
        if path.exists() and path.stat().st_size > 0:
            out[key] = str(path)
            continue
        place = next(sp["place"] for sp in specs if place_key(sp.get("place")) == key)
        prompt = f"{place}, a setting for a short story about {topic}. {PLATE_STYLE}"
        try:
            gen.generate(prompt, path, size[0], size[1], seed + i)
            out[key] = str(path)
        except Exception as exc:   # the scene keeps the flat set
            log(f"[stickman] no background for '{place}': {str(exc)[:200]}")
    return out


def _render_one(job: dict[str, Any]) -> str:
    sm = engine()
    sm.render_scene(job["spec"], job["seconds"], [tuple(w) for w in job["words"]], Path(job["out"]), job["index"],
                    seed=job["seed"], reaction_at=job["reaction_at"])
    return job["out"]


def jobs(script: dict[str, Any], timing: dict[str, Any], work: Path, seed: int,
         plates: dict[str, str] | None = None) -> list[dict[str, Any]]:
    beats = script.get("beats") or []
    bounds = scene_bounds(timing, len(beats))
    words = [(str(w["word"]), float(w["start"]), float(w["end"])) for w in timing.get("words") or []]
    out = []
    for i, (beat, (t0, t1)) in enumerate(zip(beats, bounds)):
        spec = clean_visual(beat.get("visual"), i)
        dur = t1 - t0
        react_at = min(0.3, dur * 0.25)
        if i == 0:   # the first frame must stop the swipe: zoom punch + the bold hook text from frame 1
            hook = (str(script.get("on_screen_hook_text") or "").strip() or spec.get("reaction")
                    or " ".join(str(beat.get("text", "")).split()[:3]).rstrip(",.!?।"))
            spec, react_at = {**spec, "camera": "punch", "reaction": hook[:28]}, 0.0
        plate = (plates or {}).get(place_key(spec.get("place")))
        if plate:
            spec["plate"] = plate
        rel = [(w, a - t0, b - t0) for w, a, b in words if t0 <= a < t1]
        out.append({"index": i, "spec": spec, "seconds": dur, "start": t0, "words": rel, "seed": seed,
                    "reaction_at": react_at, "out": str(work / f"scene_{i:02d}.mp4")})
    return out


def concat(clips: list[Path], out: Path) -> Path:
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{Path(c).resolve()}'\n" for c in clips), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                    str(out)], check=True)
    return out


def duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    return float(json.loads(r.stdout)["format"]["duration"])


def render(script: dict[str, Any], timing: dict[str, Any], work: Path, out: Path, *, seed: int,
           plates: dict[str, str] | None = None, workers: int = 4, log: Callable[[str], None] = print) -> Path:
    """All scenes (in parallel processes, one per CPU core), joined into one silent visual track that lasts exactly
    as long as the narration."""
    work.mkdir(parents=True, exist_ok=True)
    js = jobs(script, timing, work, seed, plates)
    todo = [j for j in js if not (Path(j["out"]).exists() and Path(j["out"]).stat().st_size > 0)]
    if workers > 1 and len(todo) > 1:
        with ProcessPoolExecutor(max_workers=min(workers, len(todo))) as pool:
            list(pool.map(_render_one, todo))
    else:
        for j in todo:
            _render_one(j)
    joined = concat([Path(j["out"]) for j in js], out)
    got, want = duration(joined), float(timing["duration"])
    if abs(got - want) > 0.25:
        raise RuntimeError(f"stick-figure track is {got:.2f}s but the narration is {want:.2f}s")
    log(f"[stickman] {len(js)} scenes, {sum(1 for j in js if j['spec'].get('plate'))} on painted backgrounds")
    return joined
