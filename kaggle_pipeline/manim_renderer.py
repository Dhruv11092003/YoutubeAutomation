"""Render a study topic JSON with Manim: 16:9 long-form segments or re-flowed 9:16 Shorts.

Each segment becomes one Manim clip whose length equals that segment's narration span, so
visual beats land with the voice. Clips render in parallel subprocesses (Cairo is CPU-bound,
which leaves the GPU free for Blender), then join into one silent video.
"""
from __future__ import annotations

import json
import re
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

SCENE_FILE = Path(__file__).with_name("manim_scenes") / "topic_scene.py"


def segment_bounds(timing: dict[str, Any]) -> list[tuple[float, float]]:
    segs = timing["segments"]
    starts = [0.0] + [s["start"] for s in segs[1:]]
    ends = starts[1:] + [timing["duration"]]
    return list(zip(starts, ends))


def jobs(topic: dict[str, Any], timing: dict[str, Any], channel: dict[str, Any], orientation: str,
         work: Path, font_path: str | None = None) -> list[dict[str, Any]]:
    out = []
    theme = {k: channel["manim"][k] for k in ("background", "accent", "accent2", "ok", "warn")}
    font = channel["captions"].get("font", "") if font_path else ""
    portrait = orientation == "portrait"
    extra = {"font_scale": float(channel["manim"].get("short_font_scale", 1.35)),
             "pulse_seconds": float(channel["manim"].get("short_pulse_seconds", 2.5))} if portrait else {}
    for i, ((a, b), seg) in enumerate(zip(segment_bounds(timing), topic["segments"])):
        out.append({"index": i, "orientation": orientation, "duration": round(b - a, 3), "visual": seg["visual"],
                    "heading": seg.get("heading", ""), "theme": theme, "font": font, "font_path": font_path or "",
                    "path": str(work / f"seg_{i:02d}.json"), **extra})
    return out


def error_line(text: str) -> str:
    """The exception line of a (rich-boxed) traceback, so it is the first thing a log shows."""
    lines = [re.sub(r"[│╭╮╰╯─┃━]+", " ", ln).strip() for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    for ln in reversed(lines):
        if re.match(r"^[A-Za-z_][\w.]*(Error|Exception|Exit|Interrupt)\b", ln):
            return ln[:400]
    return (lines[-1] if lines else "no output")[:400]


def render_segment(job: dict[str, Any], width: int, height: int, fps: int, media: Path) -> Path:
    out = media / f"seg_{job['index']:02d}.mp4"
    if out.exists() and out.stat().st_size > 0:
        return out
    Path(job["path"]).write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    env = {**os.environ, "FACTORY_MANIM_JOB": job["path"]}
    # One media folder per segment: segments render in parallel, and in a shared folder they
    # overwrite each other's partial clips (uncached_00000.mp4, ...) and text SVGs.
    seg_media = media / "m" / f"seg_{job['index']:02d}"
    cmd = [sys.executable, "-m", "manim", "render", "-r", f"{width},{height}", "--fps", str(fps),
           "--disable_caching", "--progress_bar", "none", "-v", "WARNING", "--media_dir", str(seg_media),
           "-o", f"seg_{job['index']:02d}", str(SCENE_FILE), "SegmentScene"]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=3600)
    found = sorted(seg_media.rglob(f"seg_{job['index']:02d}.mp4"))
    if proc.returncode != 0 or not found:
        text = proc.stderr or proc.stdout or ""
        print(f"[manim] segment {job['index']} output tail:\n{text[-3000:]}", flush=True)   # full detail: Kaggle log
        raise RuntimeError(f"manim segment {job['index']} failed: {error_line(text)}")
    found[-1].replace(out)
    return out


def render(topic: dict[str, Any], timing: dict[str, Any], channel: dict[str, Any], kind: str, work: Path,
           font_path: str | None = None, workers: int = 3) -> Path:
    from .config import video_spec
    spec = video_spec(channel, kind)
    orientation = "portrait" if spec["height"] > spec["width"] else "landscape"
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    js = jobs(topic, timing, channel, orientation, work, font_path)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        clips = list(pool.map(lambda j: render_segment(j, spec["width"], spec["height"], spec["fps"], work), js))
    concat = work / "concat.txt"
    concat.write_text("".join(f"file '{c}'\n" for c in clips), encoding="utf-8")
    out = work / "visual.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-r", str(spec["fps"]), str(out)], check=True)
    return out


def estimate_seconds(timing: dict[str, Any], kind: str) -> float:
    """Rough Cairo cost on Kaggle's CPUs with 3 workers (refined from logs over time)."""
    return 60 + timing["duration"] * (0.9 if kind == "long" else 1.6)
