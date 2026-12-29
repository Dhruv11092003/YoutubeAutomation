"""2D labels and number callouts over the rendered real-object frames (Study channel).

object_scene_builder.py writes PNG frames plus anchors.json: for every frame, where each labelled part's centre is
on screen and how large it looks. This pass draws, at the second its word is spoken:

* label   - a rounded tag with a leader line and a dot on the part, placed beside the part and clamped inside the
            frame's safe zone (for 9:16 Shorts: clear of the title at the top, the caption band and the Shorts
            buttons on the right and bottom);
* callout - a large number or short phrase ("2.45 GHz"); a leading number counts up from 0 as it appears.

Drawing in 2D keeps text sharp, upright and readable on a phone, never skewed by perspective or off-screen.
The result is encoded straight to an H.264 clip (no audio); the compositor adds narration, captions and music.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

# Safe zones as fractions of the frame (left, top, right, bottom).
SAFE = {"landscape": (0.05, 0.08, 0.95, 0.80),     # the caption band sits below 0.80
        "portrait": (0.06, 0.14, 0.82, 0.66)}      # Shorts: title on top, captions + buttons below / right
STYLE = {"tag_bg": (11, 18, 32, 215), "tag_fg": (255, 255, 255, 255), "accent": (76, 201, 240, 255),
         "leader": (200, 215, 230, 235), "callout": (255, 209, 102, 255), "shadow": (0, 0, 0, 150)}
FADE_IN, FADE_OUT = 0.25, 0.2
NUM = re.compile(r"^(\d+(?:[.,]\d+)?)(.*)$")


def ease(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def visibility(t: float, start: float, dur: float) -> float:
    if t < start or t > start + dur + FADE_OUT:
        return 0.0
    return ease((t - start) / FADE_IN) * ease((start + dur + FADE_OUT - t) / FADE_OUT)


def count_up(text: str, progress: float) -> str:
    """'2.45 GHz' at progress 0.5 -> '1.23 GHz' (same decimals); text without a leading number is unchanged."""
    m = NUM.match(text.strip())
    if not m or progress >= 1:
        return text
    num, rest = m.group(1), m.group(2)
    decimals = len(num.split(".")[1]) if "." in num else 0
    value = float(num.replace(",", "")) * ease(progress)
    return f"{value:,.{decimals}f}{rest}" if "," in num else f"{value:.{decimals}f}{rest}"


def clamp_box(x: float, y: float, w: float, h: float, safe: tuple[float, float, float, float],
              W: int, H: int) -> tuple[float, float]:
    l, t, r, b = safe[0] * W, safe[1] * H, safe[2] * W, safe[3] * H
    return min(max(x, l), max(l, r - w)), min(max(y, t), max(t, b - h))


def side_vector(e: dict[str, Any]) -> tuple[float, float]:
    """Screen direction (dx, dy) from the part to its label: 'side' (right/left/up/down) or the 3D offset's x/z."""
    side = e.get("side")
    if side:
        return {"right": (1, -0.35), "left": (-1, -0.35), "up": (0.25, -1), "down": (0.25, 1)}[side]
    off = e.get("offset") or (0.6, 0, 0.8)
    dx, dy = float(off[0]), -float(off[2])
    n = max((dx * dx + dy * dy) ** 0.5, 1e-6)
    return dx / n, dy / n


class Overlay:
    def __init__(self, anchors: dict[str, Any], events: list[dict[str, Any]], font: str | None, bold: str | None,
                 frame_size: tuple[int, int] | None = None):
        # frames may be rendered below full size (render scale): positions are fractions, so use the real size
        self.a = anchors
        self.W, self.H = frame_size or (anchors["width"], anchors["height"])
        self.fps, self.step = anchors["fps"], int(anchors.get("step", 1))
        self.portrait = self.H > self.W
        self.safe = SAFE["portrait" if self.portrait else "landscape"]
        self.events = [e for e in events if e["type"] in ("label", "callout")]
        base = self.W if not self.portrait else self.W * 1.25
        self.f_tag = self._font(bold or font, int(base * 0.026))
        self.f_call = self._font(bold or font, int(base * 0.062))

    @staticmethod
    def _font(path: str | None, size: int):
        for p in (path, "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
            try:
                if p:
                    return ImageFont.truetype(p, size)
            except OSError:
                continue
        return ImageFont.load_default()

    def anchor(self, part: str, frame: int) -> tuple[float, float, float, bool] | None:
        """Screen position of a part on Blender frame number `frame` (1-based, as in f_0001.png)."""
        seq = self.a["parts"].get(part)
        if not seq:
            return None
        k = (frame - int(self.a.get("frame_start", 1))) // self.step
        x, y, r, vis = seq[max(0, min(len(seq) - 1, k))]
        return x * self.W, y * self.H, r * self.H, bool(vis)

    def draw(self, img: Image.Image, frame: int) -> Image.Image:
        t = (frame - 1) / self.fps
        frame_index = frame
        active = [(e, visibility(t, e["t"], e.get("dur", 3.0))) for e in self.events]
        active = [(e, v) for e, v in active if v > 0]
        if not active:
            return img
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        self.placed: list[tuple[float, float, float, float]] = []
        self.obstacles = []
        for e, _ in active:                                          # the parts being pointed at
            an = self.anchor(e["id"], frame_index) if e.get("id") else None
            if an and an[3]:
                r = an[2] * 0.6
                self.obstacles.append((an[0] - r, an[1] - r, 2 * r, 2 * r))
        for e, v in sorted(active, key=lambda ev: ev[0]["t"]):     # earlier text keeps its place
            if e["type"] == "label":
                self._label(d, e, v, frame_index)
            else:
                self._callout(d, e, v, frame_index, t)
        return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")

    def free_spot(self, x: float, y: float, w: float, h: float) -> tuple[float, float]:
        """The nearest spot to (x, y), inside the safe zone, that overlaps neither text already drawn nor the
        labelled parts themselves (so text never covers what it is pointing at)."""
        gap = self.H * 0.015

        def clear(bx: float, by: float) -> bool:
            return not any(bx < px + pw and px < bx + w and by < py + ph and py < by + h
                           for px, py, pw, ph in self.placed + self.obstacles)

        best = None
        for step in range(0, 14):
            for ox, oy in ((0, -1), (1, 0), (-1, 0), (0, 1)):
                bx, by = clamp_box(x + ox * step * w * 0.3, y + oy * step * (h * 0.5 + gap), w, h, self.safe,
                                   self.W, self.H)
                if clear(bx, by):
                    best = (bx, by)
                    break
                if step == 0:
                    break
            if best:
                break
        bx, by = best or clamp_box(x, y, w, h, self.safe, self.W, self.H)
        self.placed.append((bx - gap, by - gap, w + 2 * gap, h + 2 * gap))
        return bx, by

    def _label(self, d: ImageDraw.ImageDraw, e: dict[str, Any], v: float, fi: int) -> None:
        a = self.anchor(e["id"], fi)
        if not a or not a[3]:
            return
        px, py, r, _ = a
        dx, dy = side_vector(e)
        pad = int(self.f_tag.size * 0.55)
        tw, th = d.textbbox((0, 0), e["text"], font=self.f_tag)[2:]
        bw, bh = tw + 2 * pad + 6, th + 2 * pad
        gap = r * 0.75 + self.H * 0.06
        cx, cy = px + dx * gap, py + dy * gap
        bx, by = self.free_spot(cx - (0 if dx >= 0 else bw), cy - bh / 2, bw, bh)
        alpha = int(255 * v)
        ex = bx if px < bx else bx + bw                 # leader meets the tag's near edge
        ey = by + bh / 2
        tip = (px + dx * r * 0.35, py + dy * r * 0.35)
        lw = max(2, int(self.H * 0.0028))
        d.line([tip, (ex, ey)], fill=STYLE["leader"][:3] + (int(STYLE["leader"][3] * v),), width=lw)
        dot = lw * 2.2
        d.ellipse([tip[0] - dot, tip[1] - dot, tip[0] + dot, tip[1] + dot], fill=STYLE["accent"][:3] + (alpha,))
        d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=int(bh * 0.3),
                            fill=STYLE["tag_bg"][:3] + (int(STYLE["tag_bg"][3] * v),))
        d.rounded_rectangle([bx, by, bx + 6, by + bh], radius=3, fill=STYLE["accent"][:3] + (alpha,))
        d.text((bx + pad + 6, by + pad - 2), e["text"], font=self.f_tag, fill=STYLE["tag_fg"][:3] + (alpha,))

    def _callout(self, d: ImageDraw.ImageDraw, e: dict[str, Any], v: float, fi: int, t: float) -> None:
        text = count_up(e["text"], (t - e["t"]) / 0.6)
        tw, th = d.textbbox((0, 0), e["text"], font=self.f_call)[2:]   # size of the final text: no jitter
        a = self.anchor(e["id"], fi) if e.get("id") else None
        if a and a[3]:
            dx, dy = side_vector(e)
            cx, cy = a[0] + dx * (a[2] * 0.8 + self.H * 0.08), a[1] + dy * (a[2] * 0.8 + self.H * 0.08)
        else:
            cx, cy = self.W * 0.5, self.H * (0.24 if self.portrait else 0.2)
        bx, by = self.free_spot(cx - tw / 2, cy - th / 2, tw, th)
        alpha = int(255 * v)
        off = max(2, int(self.H * 0.004))
        d.text((bx + off, by + off), text, font=self.f_call, fill=STYLE["shadow"][:3] + (int(STYLE["shadow"][3] * v),))
        d.text((bx, by), text, font=self.f_call, fill=STYLE["callout"][:3] + (alpha,))


def render_clip(frames_dir: Path, events: list[dict[str, Any]], out: Path, *, font: str | None = None,
                bold: str | None = None, crf: int = 18, size: tuple[int, int] | None = None) -> Path:
    """Overlay labels on frames_dir/f_*.png (+ anchors.json) and encode them to `out` (H.264, yuv420p)."""
    anchors = json.loads((frames_dir / "anchors.json").read_text(encoding="utf-8")) \
        if (frames_dir / "anchors.json").exists() else None
    frames = sorted(frames_dir.glob("f_*.png"))
    if not frames:
        raise RuntimeError(f"no frames in {frames_dir}")
    with Image.open(frames[0]) as im:
        W, H = im.size
    anchors = anchors or {"width": W, "height": H, "fps": 30, "parts": {}}
    ov = Overlay(anchors, events, font, bold, frame_size=(W, H))
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(anchors["fps"]), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
           *(["-vf", f"scale={size[0]}:{size[1]}:flags=lanczos"] if size else []),
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for f in frames:
            with Image.open(f) as im:
                proc.stdin.write(ov.draw(im.convert("RGB"), int(f.stem.split("_")[-1])).tobytes())
    finally:
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError(f"ffmpeg failed encoding {out}")
    return out
