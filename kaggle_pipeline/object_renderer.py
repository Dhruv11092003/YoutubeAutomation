"""Study channel visuals: real objects in 3D (renderer: object3d).

The script writer gives each segment a `visual` of type object3d: where the camera looks (part ids of the week's
model) and what happens, each action pinned to words of that segment's narration:

    {"type": "object3d", "camera": {"focus": ["magnetron"]},
     "actions": [{"do": "label", "id": "magnetron", "at": "magnetron"},
                 {"do": "wave", "id": "feed", "at": "carries them"}]}

build_spec() turns the script + the narration's word timings + the model (config/object_models/<model>.json, real
dimensions in metres) into a scene spec for object_scene_builder.py (run inside Blender). Frames are rendered with
Cycles; labels and numbers are drawn flat on top by object_overlay.py (sharp, never covering the part).

Rendering is slow on a CPU (about 8 s a frame at 720p), so a week is split into shards that run in parallel on
free GitHub runners (.github/workflows/study_factory.yml):

    python -m kaggle_pipeline.object_renderer plan  --work DIR             # the shard matrix (JSON)
    python -m kaggle_pipeline.object_renderer shard --spec S --shard 3 --of 12 --out chunk.mp4
    python -m kaggle_pipeline.object_renderer still --spec S --t 12.5     # one test frame

The runner joins the chunks (object_chunks/chunk_<i>_of_<n>.mp4) into visual.mp4; without chunks it renders every
frame itself (one machine).
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import config

MODELS = config.repo_root() / "config" / "object_models"
BUILDER = Path(__file__).with_name("object_scene_builder.py")
ACTIONS = ("show", "hide", "explode", "gather", "ghost", "solid", "spin", "tint", "pulse", "wave", "move", "label",
           "callout")
# the camera moves between segments; these keep consecutive views from looking alike
ANGLES = [28, 42, 18, 55, 34, 12, 48]
HEIGHTS = [20, 26, 14, 30, 22, 10, 18]
WARM = "#E8833A"


class Deferred(Exception):
    """The frames are rendered elsewhere (sharded GitHub runners); the item waits for its chunks."""


# ------------------------------------------------------------------ models

def load_model(name: str) -> dict[str, Any]:
    path = MODELS / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(f"no 3D model {path.name} in config/object_models/")
    return json.loads(path.read_text(encoding="utf-8"))


def validate_model(model: dict[str, Any]) -> list[str]:
    errors, ids = [], set()
    for p in model.get("parts") or []:
        if not re.fullmatch(r"[a-z][a-z0-9_]*", str(p.get("id", ""))):
            errors.append(f"{model.get('id')}: bad part id {p.get('id')!r}")
        if p.get("id") in ids:
            errors.append(f"{model.get('id')}: duplicate part {p['id']}")
        ids.add(p.get("id"))
        if p.get("kind") == "arc_wall" and not (0 < float(p.get("thickness", 0)) < float(p.get("radius", 0))
                                                and float(p.get("height", 0)) > 0):
            errors.append(f"{model.get('id')}: arc_wall {p.get('id')} needs radius > thickness > 0 and a height")
        if p.get("kind") == "path" and len(p.get("points") or []) < 2:
            errors.append(f"{model.get('id')}: path {p.get('id')} needs at least 2 points")
        if p.get("parent") and p["parent"] not in ids:
            errors.append(f"{model.get('id')}: {p['id']} has parent {p['parent']} defined later or missing")
    if len(ids) < 3:
        errors.append(f"{model.get('id')}: a model needs at least 3 parts")
    for key in ("shell", "inner"):
        for pid in model.get(key) or []:
            if pid not in ids:
                errors.append(f"{model.get('id')}: {key} lists unknown part {pid}")
    for wid, w in (model.get("waves") or {}).items():
        if not (len(w.get("from", [])) == 3 and len(w.get("to", [])) == 3):
            errors.append(f"{model.get('id')}: wave {wid} needs from/to points")
    for mid, m in (model.get("motions") or {}).items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", str(mid)) or not m.get("steps"):
            errors.append(f"{model.get('id')}: motion {mid!r} needs an id and steps")
        for st in m.get("steps") or []:
            if st.get("id") not in ids:
                errors.append(f"{model.get('id')}: motion {mid} moves unknown part {st.get('id')}")
            if not (st.get("by") or st.get("turn")):
                errors.append(f"{model.get('id')}: motion {mid} step for {st.get('id')} needs by or turn")
            if st.get("turn") and (len(st["turn"]) != 2 or st["turn"][0] not in ("x", "y", "z")):
                errors.append(f"{model.get('id')}: motion {mid} turn must be [axis, degrees]")
    for pid in model.get("names") or {}:
        if pid not in ids:
            errors.append(f"{model.get('id')}: names lists unknown part {pid}")
    return errors


def catalogue(model: dict[str, Any]) -> str:
    """The model as the script writer sees it: part ids with plain names, waves, and which parts are inside."""
    names = model.get("names") or {}
    lines = [f"  {p['id']}: {names.get(p['id'], p['id'].replace('_', ' '))}" for p in model["parts"]]
    out = "Parts (use these ids exactly):\n" + "\n".join(lines)
    if model.get("shell"):
        out += f"\nOuter shell (explode it to see inside, gather it to close): {', '.join(model['shell'])}"
    if model.get("inner"):
        out += f"\nInside the shell: {', '.join(model['inner'])}"
    if model.get("waves"):
        out += "\nAnimated paths (do: wave, id: one of): " + ", ".join(
            f"{k} ({v.get('note', 'standing wave' if v.get('standing') else 'travelling wave')})"
            for k, v in model["waves"].items())
    if model.get("motions"):
        out += "\nMechanisms (do: move, id: one of; each plays once, in this order of the story): " + ", ".join(
            f"{k} ({v.get('note', k.replace('_', ' '))})" for k, v in model["motions"].items())
    return out


# ------------------------------------------------------------------ timing

def _norm(word: str) -> str:
    return re.sub(r"[^a-z0-9.]+", "", word.lower()).strip(".")


def phrase_time(phrase: str, seg_index: int, timing: dict[str, Any]) -> float | None:
    """Start time of `phrase` (its first occurrence) among the spoken words of one segment."""
    words = [w for w in timing.get("words", []) if w.get("segment") == seg_index]
    toks = [t for t in (_norm(x) for x in str(phrase or "").split()) if t]
    if not words or not toks:
        return None
    said = [_norm(w["word"]) for w in words]
    for n in range(len(toks), 0, -1):            # the whole phrase, then shorter prefixes
        for i in range(len(said) - n + 1):
            if said[i:i + n] == toks[:n]:
                return float(words[i]["start"])
    return None


# ------------------------------------------------------------------ spec

def render_settings(channel: dict[str, Any], kind: str, vspec: dict[str, Any]) -> dict[str, Any]:
    o = channel.get("object3d") or {}
    return {"width": int(vspec["width"]), "height": int(vspec["height"]), "fps": int(vspec["fps"]),
            "engine": o.get("engine", "CYCLES"), "samples": int(o.get("samples", 12)),
            "scale": int(o.get(f"scale_{kind}", o.get("scale", 67))), "noise_threshold": o.get("noise_threshold", 0.05),
            "drift_deg_per_s": o.get("drift_deg_per_s", 1.2), "palette": o.get("palette") or {},
            "gpu": bool(o.get("gpu", False))}


def build_spec(script: dict[str, Any], timing: dict[str, Any], model: dict[str, Any], channel: dict[str, Any],
               kind: str, vspec: dict[str, Any], log=print) -> dict[str, Any]:
    """Scene spec for object_scene_builder.py: the model's parts plus events timed to the narration."""
    parts = copy.deepcopy(model["parts"])
    ids = {p["id"] for p in parts}
    names = model.get("names") or {}
    shell, inner = list(model.get("shell") or []), set(model.get("inner") or [])
    waves = model.get("waves") or {}
    motions = model.get("motions") or {}
    segs = timing["segments"]
    duration = float(timing["duration"])
    events: list[dict[str, Any]] = [{"t": 0, "type": "camera", "angle": ANGLES[0], "height": HEIGHTS[0]}]
    exploded = False
    dropped = []

    def valid(pids: list[str]) -> list[str]:
        good = [p for p in pids if p in ids]
        dropped.extend(p for p in pids if p not in ids)
        return good

    focus_of = [set(str(x) for x in ((s.get("visual") or {}).get("camera") or {}).get("focus") or [])
                for s in script.get("segments", [])]

    def hold_until(i: int) -> float:
        """End of segment i, extended through following segments that keep looking at the same parts."""
        j = i
        while j + 1 < min(len(segs), len(focus_of)) and focus_of[i] and focus_of[j + 1] & focus_of[i]:
            j += 1
        return float(segs[j]["end"])

    for i, seg in enumerate(script.get("segments", [])):
        if i >= len(segs):
            break
        t0, t1 = float(segs[i]["start"]), float(segs[i]["end"])
        vis = seg.get("visual") or {}
        if vis.get("type") != "object3d":
            continue
        cam = vis.get("camera") or {}
        focus = valid([str(x) for x in cam.get("focus") or []])
        acts = sorted(((phrase_time(a.get("at", ""), i, timing), a) for a in vis.get("actions") or []
                       if isinstance(a, dict) and a.get("do") in ACTIONS),
                      key=lambda x: x[0] if x[0] is not None else t0)
        opens = any(a.get("do") == "explode" for _, a in acts)
        if focus and inner & set(focus) and not exploded and not opens and shell:
            events.append({"t": max(0.0, t0 - 0.2), "type": "explode", "ids": shell, "dur": 1.2})   # look inside
            exploded = True
        if i > 0 or focus:
            events.append({"t": t0 if i else 0.0, "type": "camera", "ids": focus,
                           "angle": float(cam.get("angle", ANGLES[i % len(ANGLES)])),
                           "height": float(cam.get("height", HEIGHTS[i % len(HEIGHTS)])),
                           "dur": min(1.8, max(0.8, (t1 - t0) * 0.3))})
        for at, a in acts:
            t = min(max(at if at is not None else t0 + 0.4, t0), max(t0, t1 - 0.3))
            left = max(1.0, t1 - t + 0.3)
            do = a["do"]
            pids = [] if do in ("wave", "move") else valid([str(x) for x in (a.get("ids") or ([a["id"]] if a.get("id") else []))])
            if do in ("explode", "gather"):
                ev = {"t": t, "type": do, "ids": pids or shell, "dur": 1.3}
                if not ev["ids"]:
                    continue
                exploded = do == "explode"
            elif do in ("show", "hide", "ghost", "solid", "tint", "pulse"):
                if not pids:
                    continue
                ev = {"t": t, "type": do, "ids": pids, "dur": 0.8}
                if do == "ghost":
                    ev["alpha"] = 0.2
                elif do == "tint":
                    ev.update(color=str(a.get("color") or WARM), dur=min(4.0, left))
                elif do == "pulse":
                    ev.update(strength=2.5, dur=1.2)
            elif do == "spin":
                if not pids:
                    continue
                part = next(p for p in parts if p["id"] == pids[0])
                ev = {"t": t, "type": "spin", "id": pids[0], "axis": part.get("spin_axis", "z"),
                      "deg_per_s": float(part.get("spin_deg_per_s") or a.get("deg_per_s") or 36),
                      "dur": max(2.0, duration + 0.6 - t)}            # a running machine keeps turning
            elif do == "move":
                m = motions.get(str(a.get("id")))
                if not m:
                    dropped.append(f"motion:{a.get('id')}")
                    continue
                for st in m["steps"]:
                    events.append({"t": t + float(st.get("delay", 0)), "type": "shift", "id": st["id"],
                                   "by": st.get("by"), "turn": st.get("turn"), "dur": float(st.get("dur", 1.0))})
                continue
            elif do == "wave":
                w = waves.get(str(a.get("id")))
                if not w:
                    dropped.append(f"wave:{a.get('id')}")
                    continue
                ev = {"t": t, "type": "wave", **copy.deepcopy(w), "dur": max(4.0, hold_until(i) - t)}
                ev.pop("note", None)
            else:                                       # label / callout: 2D text drawn by object_overlay
                if not pids:
                    continue
                text = str(a.get("text") or (names.get(pids[0], pids[0]) if do == "label" else "")).strip()
                if not text:
                    continue
                ev = {"t": t, "type": do, "id": pids[0], "text": text[:30 if do == "label" else 14],
                      "dur": min(4.5, max(2.0, left)) if do == "label" else min(3.0, max(1.8, left))}
                if a.get("side") in ("right", "left", "up", "down"):
                    ev["side"] = a["side"]
            events.append(ev)
    if dropped:
        log(f"[object3d] ignored unknown ids: {sorted(set(map(str, dropped)))[:8]}")
    spec = {**render_settings(channel, kind, vspec), "seconds": round(duration + 0.6, 3),
            "unit": float(model.get("unit", 0.3)), "parts": parts, "events": events, "model": model.get("id")}
    return spec


def frames_total(spec: dict[str, Any]) -> int:
    return int(round(spec["seconds"] * spec["fps"]))


def shard_range(total: int, shard: int, of: int) -> tuple[int, int]:
    """Frames [start, end] (1-based, inclusive) of shard `shard` (1-based) out of `of`."""
    if not 1 <= shard <= of:
        raise ValueError("shard must be 1..of")
    base, extra = divmod(total, of)
    start = 1 + (shard - 1) * base + min(shard - 1, extra)
    return start, start + base + (1 if shard <= extra else 0) - 1


def shards_for(spec: dict[str, Any], frames_per_shard: int = 600) -> int:
    return max(1, -(-frames_total(spec) // max(1, frames_per_shard)))


# ------------------------------------------------------------------ rendering

def run_blender(spec: dict[str, Any], blender: str | Path, out_dir: Path, *, frame_start: int | None = None,
                frame_end: int | None = None, still_at: float | None = None, timeout: int = 6 * 3600,
                log=print) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    job = {**spec, "out_dir": str(out_dir)}
    if frame_start is not None:
        job.update(frame_start=frame_start, frame_end=frame_end)
    if still_at is not None:
        job["still_at"] = still_at
    job_path = out_dir / "job.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    cmd = [str(blender), "-b", "--factory-startup", "-noaudio", "-P", str(BUILDER), "--", str(job_path)]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode:
        tail = (proc.stdout + proc.stderr)[-1500:]
        raise RuntimeError(f"Blender failed ({proc.returncode}): {tail}")
    log(f"[object3d] rendered {'still' if still_at is not None else f'frames {frame_start}-{frame_end}'} "
        f"into {out_dir}")
    return out_dir


def output_size(spec: dict[str, Any]) -> tuple[int, int]:
    return spec["width"], spec["height"]


def render_chunk(spec: dict[str, Any], blender: str | Path, work: Path, out: Path, shard: int, of: int,
                 log=print) -> Path:
    from . import object_overlay
    f0, f1 = shard_range(frames_total(spec), shard, of)
    frames = run_blender(spec, blender, work / f"frames_{shard}", frame_start=f0, frame_end=f1, log=log)
    object_overlay.render_clip(frames, spec["events"], out, size=output_size(spec), crf=16)
    shutil.rmtree(frames, ignore_errors=True)
    return out


def chunk_paths(d: Path, of: int) -> list[Path]:
    return [d / "object_chunks" / f"chunk_{i}_of_{of}.mp4" for i in range(1, of + 1)]


def ready_chunks(d: Path) -> list[Path] | None:
    """All chunks of one complete set in d/object_chunks, in order; None when any is missing."""
    found = sorted((d / "object_chunks").glob("chunk_*_of_*.mp4")) if (d / "object_chunks").exists() else []
    for of in sorted({int(p.stem.split("_")[-1]) for p in found}):
        paths = chunk_paths(d, of)
        if all(p.exists() and p.stat().st_size > 0 for p in paths):
            return paths
    return None


def concat(chunks: list[Path], out: Path) -> Path:
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in chunks), encoding="utf-8")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                    "-movflags", "+faststart", str(out)], check=True)
    lst.unlink(missing_ok=True)
    return out


def render_local(spec: dict[str, Any], blender: str | Path, d: Path, out: Path, log=print) -> Path:
    """Every frame on this machine (one chunk)."""
    (d / "object_chunks").mkdir(parents=True, exist_ok=True)
    chunk = render_chunk(spec, blender, d, chunk_paths(d, 1)[0], 1, 1, log=log)
    return concat([chunk], out)


# ------------------------------------------------------------------ CLI (GitHub shard jobs)

def plan_matrix(work: Path, frames_per_shard: int) -> list[dict[str, Any]]:
    jobs = []
    for spec_path in sorted(work.glob("**/object_spec.json")):
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        d = spec_path.parent
        if ready_chunks(d):
            continue
        n = shards_for(spec, frames_per_shard)
        for i in range(1, n + 1):
            jobs.append({"item": d.name, "spec": str(spec_path.relative_to(work)), "shard": i, "of": n,
                         "frames": shard_range(frames_total(spec), i, n)})
    return jobs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--work", required=True)
    p.add_argument("--frames-per-shard", type=int, default=600)
    s = sub.add_parser("shard")
    s.add_argument("--spec", required=True)
    s.add_argument("--shard", type=int, required=True)
    s.add_argument("--of", type=int, required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--blender")
    st = sub.add_parser("still")
    st.add_argument("--spec", required=True)
    st.add_argument("--t", type=float, required=True)
    st.add_argument("--out", required=True)
    st.add_argument("--blender")
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        print(json.dumps(plan_matrix(Path(args.work), args.frames_per_shard)))
        return 0
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    from . import blender_renderer as br
    blender = args.blender or br.ensure_blender(br.DEFAULT_VERSION)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.cmd == "shard":
        render_chunk(spec, blender, out.parent / f"work_{args.shard}", out, args.shard, args.of)
    else:
        d = run_blender(spec, blender, out.parent / "still", still_at=args.t)
        shutil.copyfile(d / f"still_{args.t}.png", out)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
