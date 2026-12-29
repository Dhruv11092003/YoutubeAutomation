"""Host side of the Blender stage: fetch Blender, plan shots from the narration timing, render, encode.

Blender comes from the official Linux tarball (download.blender.org) into /tmp; apt-get is never
used. Cycles renders on the Kaggle GPU(s) via OptiX/CUDA. Frames are cached under /tmp so a
retried item re-uses finished shots (each shot folder gets a 'done' marker).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tarfile
import time
import zlib
from pathlib import Path
from typing import Any

import requests

DEFAULT_VERSION = "4.2.3"
FRAME_CACHE = Path("/tmp/factory_frames")


def blender_url(version: str) -> str:
    major_minor = ".".join(version.split(".")[:2])
    return f"https://download.blender.org/release/Blender{major_minor}/blender-{version}-linux-x64.tar.xz"


def download(url: str, archive: Path, tries: int = 6) -> None:
    """The official server refuses (403/429/5xx) when many render jobs ask at once: wait and try again,
    longer each time, with a per-machine offset so parallel jobs don't retry in step."""
    wait = 20 + zlib.crc32(str(time.time_ns()).encode()) % 40
    for attempt in range(1, tries + 1):
        print(f"[blender] downloading {url} (try {attempt})", flush=True)
        try:
            with requests.get(url, stream=True, timeout=600) as r:
                r.raise_for_status()
                tmp = archive.with_suffix(".part")
                with open(tmp, "wb") as fh:
                    for block in r.iter_content(8 * 1024 * 1024):
                        fh.write(block)
                tmp.rename(archive)
                return
        except requests.RequestException as e:
            if attempt == tries:
                raise
            print(f"[blender] {e}; retrying in {wait}s", flush=True)
            time.sleep(wait)
            wait = min(wait * 2, 300)


def ensure_blender(version: str = DEFAULT_VERSION, root: Path = Path("/tmp/blender")) -> Path:
    binary = root / f"blender-{version}-linux-x64" / "blender"
    if binary.exists():
        return binary
    root.mkdir(parents=True, exist_ok=True)
    archive = root / f"blender-{version}.tar.xz"
    if not archive.exists():
        download(blender_url(version), archive)
    with tarfile.open(archive, "r:xz") as tar:
        tar.extractall(root, filter="data") if hasattr(tarfile, "data_filter") else tar.extractall(root)
    archive.unlink(missing_ok=True)
    if not binary.exists():
        raise RuntimeError(f"Blender binary not found after extracting {archive}")
    return binary


def shot_plan(script: dict[str, Any], timing: dict[str, Any], channel: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """One shot per beat, cut exactly where that beat's narration starts."""
    fps = int(channel["video"]["fps"])
    bl = channel["blender"]
    segs = timing["segments"]
    total = timing["duration"]
    bounds = [0.0] + [s["start"] for s in segs[1:]] + [total]
    shots = []
    angle = 0
    for i, beat in enumerate(script["beats"]):
        vis = beat["visual"]
        a, b = int(round(bounds[i] * fps)), int(round(bounds[i + 1] * fps)) - 1
        angle = (angle + 70 + 23 * i) % 360
        shots.append({"index": i, "frame_start": a, "frame_end": max(a + 1, b), "camera": vis.get("camera", "dolly_in"),
                      "hero": vis.get("hero", "orb"), "label": vis.get("label", "") if channel["language"] == "en" else "",
                      "mood": vis.get("mood", "calm"), "angle0": angle, "role": beat["role"]})
    if len(shots) > 1:  # seamless loop: the last shot returns to the opening framing and hero
        first, last = shots[0], shots[-1]
        last.update({"camera": first["camera"], "angle0": first["angle0"], "hero": first["hero"]})
    return {"fps": fps, "width": channel["video"]["width"], "height": channel["video"]["height"],
            "render_scale": bl.get("render_scale", 0.6), "samples": bl.get("samples", 16),
            "frame_step": bl.get("frame_step", 1), "denoise": bl.get("denoise", True),
            "palette": bl.get("palette", "cool_dusk"), "template": bl.get("template", ""),
            "seed": zlib.crc32(script["id"].encode()) % 10_000, "out_dir": str(out_dir), "shots": shots}


def estimate_seconds(plan: dict[str, Any], seconds_per_frame: float) -> float:
    frames = sum((s["frame_end"] - s["frame_start"] + 1) for s in plan["shots"]) / max(1, plan["frame_step"])
    return 90 + frames * seconds_per_frame  # + scene build / BVH


def render(plan: dict[str, Any], blender: Path, log=print) -> list[Path]:
    out_dir = Path(plan["out_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    pending = [i for i in range(len(plan["shots"])) if not (out_dir / f"shot_{i:02d}" / "done").exists()]
    if pending:
        plan = {**plan, "only_shots": pending}
        plan_path = out_dir / "plan.json"
        plan_path.write_text(json.dumps(plan, indent=1), encoding="utf-8")
        builder = Path(__file__).with_name("blender_scene_builder.py")
        t0 = time.time()
        cmd = [str(blender), "-b", "--factory-startup", "-noaudio", "-P", str(builder), "--", str(plan_path)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=4 * 3600)
        tail = "\n".join((proc.stdout or "").splitlines()[-15:])
        if proc.returncode != 0:
            raise RuntimeError(f"Blender failed ({proc.returncode}):\n{tail}\n{(proc.stderr or '')[-1500:]}")
        n = sum(len(list((out_dir / f"shot_{i:02d}").glob("f_*.png"))) for i in pending)
        stills = sum(1 for i in pending if (out_dir / f"shot_{i:02d}" / "key.png").exists())
        log(f"[blender] {n} frames + {stills} keyframe stills in {time.time() - t0:.0f}s")
    return [out_dir / f"shot_{i:02d}" for i in range(len(plan["shots"]))]


def encode_dir(d: Path, clip: Path, *, fps: int, step: int, size: tuple[int, int], duration: float,
               interpolate: str = "blend") -> Path:
    """One shot's PNG frames -> clip (Lanczos upscale; frames interpolated when frame_step > 1)."""
    w, h = size
    vf = [f"scale={w}:{h}:flags=lanczos"]
    if step > 1:
        vf.append(f"minterpolate=fps={fps}:mi_mode={interpolate}" if interpolate in ("blend", "mci") else f"fps={fps}")
    vf += [f"fps={fps}", f"tpad=stop_mode=clone:stop_duration={duration:.3f}", "format=yuv420p"]
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", f"{fps / max(1, step)}", "-pattern_type", "glob",
                    "-i", str(d / "f_*.png"), "-vf", ",".join(vf), "-t", f"{duration:.3f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", str(clip)], check=True)
    return clip


def encode_shots(plan: dict[str, Any], shot_dirs: list[Path], out: Path, interpolate: str = "blend") -> Path:
    """Frames -> one silent 1080x1920@fps clip (upscaled with Lanczos, interpolated when frame_step > 1)."""
    fps, step = plan["fps"], max(1, int(plan["frame_step"]))
    parts = []
    for i, d in enumerate(shot_dirs):
        shot = plan["shots"][i]
        dur = (shot["frame_end"] - shot["frame_start"] + 1) / fps
        parts.append(encode_dir(d, d / "clip.mp4", fps=fps, step=step, size=(plan["width"], plan["height"]),
                                duration=dur, interpolate=interpolate))
    concat = out.with_suffix(".txt")
    concat.write_text("".join(f"file '{p}'\n" for p in parts), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat),
                    "-c", "copy", str(out)], check=True)
    return out


def cleanup(out_dir: Path) -> None:
    shutil.rmtree(out_dir, ignore_errors=True)
