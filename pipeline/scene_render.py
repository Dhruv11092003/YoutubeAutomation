"""Scene renderer for the v2 "always moving" style.

Every scene is full-bleed and in motion:
  * illustration: camera move (push-in, pull-out, pan, tilt) over the picture + a small zoom "beat" on every
    spoken word + vignette + an optional callout chip naming the key idea
  * stock clip: cover-crop + gentle move (video_editor.render_stock)
  * graphic: the motion-graphics templates (data, findings)
Scenes are rendered at EXACT frame counts so the joined video always matches the narration length.
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import brand_system as B
from .brand_system import FPS, H, W

MOVES = ("push_in", "pan_right", "pull_out", "pan_left", "tilt_up", "push_in_fast")
RW, RH = 720, 1280  # render size; ffmpeg upscales (2.25x fewer pixels to draw)


def frames_for(seconds: float) -> int:
    return max(1, int(round(seconds * FPS)))


def _callout(frame: Image.Image, text: str, t: float, look: B.Look, top: bool) -> None:
    if not text or t < 0.25:
        return
    k = min(1.0, (t - 0.25) / 0.25)
    d = ImageDraw.Draw(frame, "RGBA")
    f = B.font("sans_black", 40)
    label = text.upper()[:26]
    tw = d.textlength(label, font=f)
    pad = 16
    bw, bh = tw + 2 * pad, 40 + 2 * pad - 6
    x = (RW - bw) / 2
    y = (RH * 0.13 if top else RH * 0.13) - (1 - k) * 30
    d.rounded_rectangle((x, y, x + bw, y + bh), radius=14, fill=look.accent + (int(240 * k),))
    d.text((x + pad, y + pad - 4), label, font=f, fill=(14, 17, 22, int(255 * k)))


def render_image_scene(img_path: Path, seconds: float, words: list[tuple[str, float, float]], out: Path, idx: int,
                       look: B.Look, callout: str = "", move: str | None = None) -> Path:
    """words: [(text, start, end)] relative to the scene start, used for the per-word beat."""
    n = frames_for(seconds)
    img = Image.open(img_path).convert("RGB")
    pad = 1.24
    scale = max(RW * pad / img.width, RH * pad / img.height)
    big = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    move = move or MOVES[idx % len(MOVES)]
    m = min(big.width / (RW * pad), big.height / (RH * pad))
    yy, xx = np.mgrid[0:RH, 0:RW]
    vign = (1 - 0.42 * (((xx - RW / 2) / (RW / 2)) ** 2 + ((yy - RH / 2) / (RH / 2)) ** 2) / 2)[..., None].astype(np.float32)
    shade = np.clip((yy - RH * 0.55) / (RH * 0.45), 0, 1)[..., None].astype(np.float32) * 0.45  # caption legibility
    starts = [w[1] for w in words]
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{RW}x{RH}", "-r", str(FPS),
           "-i", "-", "-vf", f"scale={W}:{H}:flags=lanczos,format=yuv420p", "-frames:v", str(n),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-r", str(FPS), str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(n):
            t = f / FPS
            p = f / max(n - 1, 1)
            ease = p * p * (3 - 2 * p)
            beat = max((math.exp(-(t - s) * 9) for s in starts if s <= t), default=0.0)
            zoom = {"push_in": 1.0 + 0.14 * ease, "pull_out": 1.14 - 0.14 * ease,
                    "push_in_fast": 1.0 + 0.22 * ease}.get(move, 1.07) + 0.015 * beat
            vw, vh = RW * m / zoom, RH * m / zoom
            cx, cy = big.width / 2, big.height / 2
            rx, ry = (big.width - vw) / 2, (big.height - vh) / 2
            if move == "pan_right":
                cx += rx * (2 * ease - 1)
            elif move == "pan_left":
                cx -= rx * (2 * ease - 1)
            elif move == "tilt_up":
                cy += ry * (1 - 2 * ease)
            frame = big.resize((RW, RH), Image.BILINEAR, box=(cx - vw / 2, cy - vh / 2, cx + vw / 2, cy + vh / 2))
            arr = np.asarray(frame, dtype=np.float32) * vign * (1 - shade)
            frame = Image.fromarray(arr.clip(0, 255).astype(np.uint8))
            if callout:
                _callout(frame, callout, t, look, top=True)
            if f < 3:  # 3-frame flash on the cut: a subtle pattern interrupt
                frame = Image.blend(frame, Image.new("RGB", frame.size, (255, 255, 255)), 0.18 * (3 - f) / 3)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        rc = proc.wait()
    except BrokenPipeError:
        rc, err = proc.wait(), proc.stderr.read().decode(errors="replace")
    proc.stderr.close()
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed rendering scene {idx}: {err[-800:]}")
    return out


def exact_length(src: Path, seconds: float, out: Path) -> Path:
    """Force a clip to exactly round(seconds*fps) frames: trim, or hold the last frame if short."""
    n = frames_for(seconds)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-an",
                    "-vf", f"fps={FPS},tpad=stop_mode=clone:stop_duration={seconds + 1:.2f},scale={W}:{H},setsar=1,format=yuv420p",
                    "-frames:v", str(n), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", str(out)], check=True)
    return out


def concat(clips: list[Path], out: Path) -> Path:
    """Hard cuts (the whoosh in the audio carries the transition). Re-encodes once so timestamps are clean."""
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{c.resolve()}'\n" for c in clips), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS), str(out)],
                   check=True)
    return out
