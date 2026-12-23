"""Final assembly with FFmpeg: visuals + voice + ducked music + SFX hits + karaoke captions.

Shorts also get the bold on_screen_hook_text for 0-2 s (retention_guard requires it).

  video : scale/crop to the target frame, 30 fps, a white flash on frame 0 (Shorts pattern
          interrupt) or fade in/out (long-form), burned ASS captions (libass + HarfBuzz)
  audio : narration, procedural BGM side-chain ducked under the voice, SFX at beat cuts,
          loudnorm to -14 LUFS / -1.5 dBTP
  output: H.264 High / yuv420p / AAC 192k 48 kHz / +faststart
"""
from __future__ import annotations

import re
import shutil
import subprocess
import urllib.parse
from pathlib import Path
from typing import Any

import requests

from . import audio_fx, audio_utils, captions

FONT_DIR = Path("/tmp/factory_fonts")
FALLBACK_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]


def ensure_font(cfg: dict[str, Any], offline: bool = False) -> Path | None:
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    url = cfg.get("font_url")
    if url:
        name = urllib.parse.unquote(url.rsplit("/", 1)[-1])
        dest = FONT_DIR / name
        if dest.exists() and dest.stat().st_size > 1000:
            return dest
        if not offline:
            try:
                r = requests.get(url, timeout=60)
                if r.status_code == 200 and len(r.content) > 1000:
                    dest.write_bytes(r.content)
                    return dest
            except requests.RequestException:
                pass
    for fb in FALLBACK_FONTS:
        if Path(fb).exists():
            dest = FONT_DIR / Path(fb).name
            if not dest.exists():
                shutil.copyfile(fb, dest)
            return dest
    return None


def sfx_cues(script: dict[str, Any], timing: dict[str, Any]) -> list[tuple[float, str]]:
    cues = []
    if "beats" in script:
        for beat, seg in zip(script["beats"], timing["segments"]):
            kind = beat.get("sfx", "none")
            if kind and kind != "none":
                cues.append((max(0.0, seg["start"] - 0.05), kind))
    else:
        for i, seg in enumerate(timing["segments"][1:], start=1):
            cues.append((max(0.0, seg["start"] - 0.4), "whoosh"))
    return cues


def _esc(path: Path) -> str:
    """Escape a path for use inside an ffmpeg filter argument."""
    return str(path).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace(",", "\\,")


def build_command(visual: Path, voice: Path, bgm: Path, sfx: Path, ass: Path | None, out: Path, *,
                  width: int, height: int, fps: int, duration: float, kind: str, audio_cfg: dict[str, Any],
                  bgm_gain_db: float, fonts_dir: Path | None, crf: int = 19, preset: str = "medium") -> list[str]:
    vf = [f"scale={width}:{height}:force_original_aspect_ratio=increase", f"crop={width}:{height}", f"fps={fps}",
          "setsar=1", f"tpad=stop_mode=clone:stop_duration={max(1.0, duration):.2f}"]
    if kind == "short":
        vf.append("fade=t=in:st=0:d=0.12:color=white")
    else:
        vf += ["fade=t=in:st=0:d=0.5", f"fade=t=out:st={max(0.0, duration - 0.7):.2f}:d=0.7"]
    if ass is not None:
        vf.append(f"ass={_esc(ass)}" + (f":fontsdir={_esc(fonts_dir)}" if fonts_dir else ""))
    vf.append("format=yuv420p")
    gain = 10 ** (bgm_gain_db / 20)
    fa = (f"[1:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[voice][key];"
          f"[2:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain:.4f}[music];"
          f"[music][key]sidechaincompress=threshold={audio_cfg['duck_threshold']}:ratio={audio_cfg['duck_ratio']}:"
          f"attack=15:release=350[ducked];"
          f"[3:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.55[fx];"
          f"[voice][ducked][fx]amix=inputs=3:duration=first:normalize=0,"
          f"loudnorm=I={audio_cfg['target_lufs']}:TP={audio_cfg['true_peak_db']}:LRA=11,aresample=48000[aout]")
    return ["ffmpeg", "-y", "-v", "error", "-i", str(visual), "-i", str(voice), "-i", str(bgm), "-i", str(sfx),
            "-filter_complex", f"[0:v]{','.join(vf)}[vout];{fa}", "-map", "[vout]", "-map", "[aout]",
            "-t", f"{duration:.3f}", "-r", str(fps), "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart", str(out)]


def compose(script: dict[str, Any], timing: dict[str, Any], channel: dict[str, Any], factory: dict[str, Any],
            visual: Path, voice: Path, work: Path, out: Path, *, spec: dict[str, Any], kind: str,
            offline: bool = False, crf: int = 19, preset: str = "medium",
            caption_res: tuple[int, int] | None = None) -> Path:
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    duration = float(timing["duration"])
    font = ensure_font(channel["captions"], offline)
    fonts_dir = font.parent if font else None
    # captions are laid out at the channel's full resolution; libass scales them to the frame
    cw, chh = caption_res or (spec["width"], spec["height"])
    ass = captions.write_ass(work / "captions.ass", timing["words"], channel["captions"], cw, chh, kind,
                             end_time=duration,
                             # the stick-figure scene 1 already punches in with the hook text (stickman_renderer)
                             hook_text=None if channel.get("renderer") == "stickman" else script.get("on_screen_hook_text"))
    bgm = audio_fx.write_bgm(work / "bgm.wav", duration, channel["music"]["mood"])
    sfx = audio_fx.write_sfx_track(work / "sfx.wav", duration, sfx_cues(script, timing))
    cmd = build_command(visual, voice, bgm, sfx, ass, out, width=spec["width"], height=spec["height"],
                        fps=spec["fps"], duration=duration, kind=kind, audio_cfg=factory["audio"],
                        bgm_gain_db=float(channel["music"].get("bgm_gain_db", factory["audio"]["bgm_gain_db"])),
                        fonts_dir=fonts_dir, crf=crf, preset=preset)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg compose failed: {proc.stderr[-2000:]}")
    return out


def probe(path: Path) -> dict[str, Any]:
    import json
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate:format=duration",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    data = json.loads(out)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    a = next(s for s in data["streams"] if s["codec_type"] == "audio")
    num, den = (int(x) for x in v["r_frame_rate"].split("/"))
    return {"duration": float(data["format"]["duration"]), "width": v["width"], "height": v["height"],
            "fps": num / den, "vcodec": v["codec_name"], "acodec": a["codec_name"], "sample_rate": int(a["sample_rate"])}


def check_output(path: Path, spec: dict[str, Any]) -> list[str]:
    info = probe(path)
    problems = []
    if (info["width"], info["height"]) != (spec["width"], spec["height"]):
        problems.append(f"size {info['width']}x{info['height']} != {spec['width']}x{spec['height']}")
    if abs(info["fps"] - spec["fps"]) > 0.01:
        problems.append(f"fps {info['fps']:.2f} != {spec['fps']}")
    if info["vcodec"] != "h264" or info["acodec"] != "aac":
        problems.append(f"codecs {info['vcodec']}/{info['acodec']}")
    if not spec["min_seconds"] - 1 <= info["duration"] <= spec["max_seconds"] + 1:
        problems.append(f"duration {info['duration']:.1f}s outside {spec['min_seconds']}-{spec['max_seconds']}s")
    return problems


def content_report(path: Path) -> dict[str, float]:
    """What the picture and sound actually contain: seconds of black, seconds of frozen picture, mean loudness.

    Catches the failures a probe cannot see: a Blender shot that rendered black, a scene that never moved, a
    narration track that came out silent."""
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vf",
                           "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d=2", "-af", "volumedetect",
                           "-f", "null", "-"], capture_output=True, text=True)
    err = proc.stderr
    black = sum(float(x) for x in re.findall(r"black_duration:\s*([\d.]+)", err))
    frozen = sum(float(x) for x in re.findall(r"freeze_duration:\s*([\d.]+)", err))
    duration = probe(path)["duration"]
    starts = re.findall(r"freeze_start:\s*([\d.]+)", err)
    if len(starts) > len(re.findall(r"freeze_end:", err)):  # still frozen when the video ends
        frozen += max(0.0, duration - float(starts[-1]))
    m = re.search(r"mean_volume:\s*(-?[\d.]+|-inf) dB", err)
    mean = float(m.group(1)) if m and m.group(1) != "-inf" else -99.0
    return {"duration": duration, "black": black, "frozen": frozen, "mean_volume": mean}


def check_content(path: Path, kind: str) -> list[str]:
    """Automatic quality gate before anything goes to Drive (and from there to YouTube)."""
    r = content_report(path)
    dur = max(r["duration"], 0.1)
    problems = []
    if r["black"] > 0.15 * dur:
        problems.append(f"{r['black']:.1f}s of black picture")
    if kind == "short" and r["frozen"] > 0.35 * dur:
        problems.append(f"{r['frozen']:.1f}s of frozen picture")
    if r["mean_volume"] < -40:
        problems.append(f"audio nearly silent ({r['mean_volume']:.0f} dB)")
    return problems


def thumbnail(visual: Path, title: str, out: Path, accent: str = "#4CC9F0", at: float | None = None,
              font: Path | None = None) -> Path:
    """1280x720 thumbnail for long-form: a frame from the lesson, darkened, with a bold 2-5 word title."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont
    frame = out.with_suffix(".frame.png")
    when = at if at is not None else max(1.0, audio_utils.duration(visual) * 0.35)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{when:.2f}", "-i", str(visual), "-frames:v", "1",
                    "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720", str(frame)], check=True)
    img = ImageEnhance.Brightness(Image.open(frame).convert("RGB")).enhance(0.45)
    draw = ImageDraw.Draw(img)
    words = title.split("|")[0].split(":")[0].strip().split()
    lines, cur = [], ""
    for w in words[:6]:
        if len(cur) + len(w) > 14 and cur:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    path = str(font) if font else FALLBACK_FONTS[0]
    size = 120 if len(lines) <= 2 else 96
    try:
        f = ImageFont.truetype(path, size)
    except OSError:
        f = ImageFont.load_default()
    y = 360 - (len(lines) * (size + 14)) // 2
    rgb = tuple(int(accent.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    draw.rectangle([60, y - 10, 78, y + len(lines) * (size + 14) - 4], fill=rgb)
    for line in lines:
        draw.text((104, y), line.upper(), font=f, fill=(255, 255, 255), stroke_width=6, stroke_fill=(0, 0, 0))
        y += size + 14
    img.save(out, "JPEG", quality=92)
    frame.unlink(missing_ok=True)
    return out


def placeholder_visual(out: Path, spec: dict[str, Any], duration: float, color: str = "0x14213D") -> Path:
    """Dry-run preview stand-in for Blender/Manim output: a moving gradient test card."""
    w, h = spec["width"], spec["height"]
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    f"gradients=s={w}x{h}:c0={color}:c1=0x3D5A80:x0=0:y0=0:x1={w}:y1={h}:speed=0.02:d={duration:.2f}",
                    "-r", str(spec["fps"]), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out)],
                   check=True)
    return out
