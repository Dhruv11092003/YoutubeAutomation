"""Scene-based video editor (FFmpeg).

Output spec: 1080x1920, 9:16, H.264 High (yuv420p), 30 fps, AAC 48 kHz 192 kb/s, +faststart.

Per scene:
  stock footage -> cover-crop to 9:16, ONE subtle camera move (push-in, pull-out,
                   slow pan or static), brand grade (gentle desaturation + contrast +
                   vignette + grain), bottom shade for subtitle legibility, wordmark.
  still image   -> slow Ken Burns move over a blurred fill of itself.
  graphic       -> motion_graphics template.
Joins: cut (default), dissolve between ideas, aperture wipe (max once/video).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from . import brand_system as B
from . import log, motion_graphics
from .brand_system import FPS, H, W, Look

L = log.get(__name__)
XFADE = {"dissolve": ("fade", 0.35), "aperture": ("circleopen", 0.45), "cut": ("fade", 0.04)}
CAMERA_MOVES = ("push_in", "pull_out", "pan_left", "pan_right", "static")


def _run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd[:6])}...\n{r.stderr[-2000:]}")


def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def _overlay_png(look: Look, work: Path, label: str | None) -> Path:
    """Bottom shade + wordmark (+ optional label) as one transparent PNG."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shade = Image.new("L", (1, H))
    for y in range(H):
        k = max(0.0, (y - H * 0.52) / (H * 0.48))
        shade.putpixel((0, y), int(185 * k ** 1.4))
    img.putalpha(shade.resize((W, H)))
    img = Image.composite(Image.new("RGBA", (W, H), B.INK + (255,)), Image.new("RGBA", (W, H), (0, 0, 0, 0)), img.getchannel("A"))
    wm = B.wordmark(look, 0.8)
    wm.putalpha(wm.getchannel("A").point(lambda a: int(a * 0.7)))
    img.alpha_composite(wm, (B.SAFE["left"], 120))
    if label:
        d = ImageDraw.Draw(img)
        f = B.font("sans_bold", 42)
        tw = f.getlength(label.upper()) + 60
        x, y = B.SAFE["left"], 300
        d.rounded_rectangle((x, y, x + tw, y + 80), 14, fill=(14, 17, 22, 205))
        d.rectangle((x, y, x + 8, y + 80), fill=look.accent + (255,))
        d.text((x + 34, y + 40), label.upper(), font=f, fill=B.PAPER + (255,), anchor="lm")
    out = work / f"overlay_{abs(hash((look.accent_name, label)))}.png"
    img.save(out)
    return out


def _motion_filter(move: str, dur: float) -> str:
    """Cover-crop to 9:16 with one gentle move. Uses an oversized canvas + time-based crop (smooth, no zoompan jitter)."""
    z = 1.10
    cw, ch = int(W * z), int(H * z)
    base = f"scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch}"
    T = max(dur, 0.1)
    if move == "pan_left":
        return f"{base},crop={W}:{H}:x='({cw}-{W})*(1-t/{T})':y='({ch}-{H})/2'"
    if move == "pan_right":
        return f"{base},crop={W}:{H}:x='({cw}-{W})*t/{T}':y='({ch}-{H})/2'"
    if move == "push_in":   # scale per frame from 1.0 to 1.06 of the frame, centre crop
        return (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                f"scale=w='{W}*(1+0.06*t/{T})':h='{H}*(1+0.06*t/{T})':eval=frame,crop={W}:{H}")
    if move == "pull_out":
        return (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                f"scale=w='{W}*(1.06-0.06*t/{T})':h='{H}*(1.06-0.06*t/{T})':eval=frame,crop={W}:{H}")
    return f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"


GRADE = "eq=saturation=0.86:contrast=1.06:brightness=-0.02,vignette=angle=PI/5,noise=alls=5:allf=t"


def render_stock(src: Path, dur: float, move: str, look: Look, work: Path, out: Path, start: float = 0.0,
                 label: str | None = None) -> Path:
    ov = _overlay_png(look, work, label)
    vf = f"[0:v]{_motion_filter(move, dur)},fps={FPS},{GRADE},format=rgba[v];[v][1:v]overlay=0:0,format=yuv420p[o]"
    _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{start:.2f}", "-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", str(src),
          "-i", str(ov), "-filter_complex", vf, "-map", "[o]", "-an", "-t", f"{dur:.3f}", "-r", str(FPS),
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", str(out)])
    return out


def render_still(src: Path, dur: float, look: Look, work: Path, out: Path, label: str | None = None) -> Path:
    """Still image (e.g. a public-domain portrait of a researcher) over a blurred fill, slow push-in."""
    ov = _overlay_png(look, work, label)
    n = int(dur * FPS)
    vf = (f"[0:v]split=2[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=40,"
          f"eq=brightness=-0.15[bg];[b]scale={W - 120}:-2:force_original_aspect_ratio=decrease[fg];"
          f"[bg][fg]overlay=(W-w)/2:(H-h)/2-80,zoompan=z='min(1+0.0009*on,1.08)':d={n}:x='iw/2-(iw/zoom/2)':"
          f"y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},{GRADE},format=rgba[v];[v][1:v]overlay=0:0,format=yuv420p[o]")
    _run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-i", str(src), "-i", str(ov), "-filter_complex", vf,
          "-map", "[o]", "-t", f"{dur:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", str(out)])
    return out


def join(clips: list[Path], durations: list[float], transitions: list[str], out: Path) -> Path:
    """Chain clips with xfade. transitions[i] joins clip i and i+1. Each clip i was rendered with
    duration durations[i] + overlap of the following transition."""
    if len(clips) == 1:
        _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clips[0]), "-c", "copy", str(out)])
        return out
    inputs = []
    for c in clips:
        inputs += ["-i", str(c)]
    fc, prev, offset = [], "[0:v]", 0.0
    for i, tr in enumerate(transitions):
        kind, d = XFADE.get(tr, XFADE["cut"])
        offset += durations[i]
        lab = f"[x{i}]"
        fc.append(f"{prev}[{i + 1}:v]xfade=transition={kind}:duration={d}:offset={offset:.3f}{lab}")
        prev = lab
    _run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", ";".join(fc), "-map", prev,
          "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(out)])
    return out


def finalize(video: Path, audio: Path, ass: Path, duration: float, out: Path, fonts_dir: Path = B.FONTS) -> Path:
    vf = f"ass={ass}:fontsdir={fonts_dir},format=yuv420p"
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio), "-vf", vf,
          "-map", "0:v", "-map", "1:a", "-t", f"{duration:.3f}", "-r", str(FPS),
          "-c:v", "libx264", "-profile:v", "high", "-level", "4.2", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
          "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(out)])
    return out


def render_scenes(scenes: list[dict], look: Look, work: Path) -> tuple[list[Path], list[float], list[str]]:
    """scenes: [{duration, transition_out, visual: {type: stock|still|graphic, ...}}]."""
    work.mkdir(parents=True, exist_ok=True)
    clips, durs, trans = [], [], []
    used_wipe = False
    for i, sc in enumerate(scenes):
        tr = sc.get("transition_out", "cut") if i < len(scenes) - 1 else None
        if tr == "aperture":
            if used_wipe:
                tr = "dissolve"
            used_wipe = True
        overlap = XFADE[tr][1] if tr else 0.0
        dur = sc["duration"]
        v = sc["visual"]
        out = work / f"scene_{i + 1:02d}.mp4"
        if v["type"] == "graphic":
            motion_graphics.render_graphic(v["template"], v.get("spec", {}), dur + overlap, look, out)
        elif v["type"] == "still":
            render_still(Path(v["path"]), dur + overlap, look, work, out, v.get("label"))
        else:
            render_stock(Path(v["path"]), dur + overlap, v.get("camera", "static"), look, work, out,
                         v.get("start", 0.0), v.get("label"))
        clips.append(out)
        durs.append(dur)
        if tr:
            trans.append(tr)
    return clips, durs, trans
