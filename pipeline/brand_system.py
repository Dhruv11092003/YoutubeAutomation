"""The Hidden Mind design system.

Identity: cinematic psychology documentary x modern editorial design.
  * Ink-dark, warm-paper palette with ONE accent per video (rotated from an
    approved set) so videos are recognisably the same brand but never identical.
  * Typography: Fraunces (editorial serif) for headlines and findings,
    Inter (sans) for subtitles, labels and data. Both SIL OFL, bundled in assets/fonts.
  * Motion language: calm, purposeful, eased moves (no bouncing, no spinning,
    no emoji, no meme zooms). Max one camera move per shot.
  * Transitions: hard cut by default; a short dissolve between ideas; a
    "aperture" wipe (brand signature) at most once per video.
The brand itself (palette, fonts, logo) is a protected Level-3 setting.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .settings import ROOT

W, H, FPS = 1080, 1920, 30
FONTS = ROOT / "assets" / "fonts"
SAFE = {"top": 220, "bottom": 1920 - 380, "left": 90, "right": 1080 - 150}  # avoid Shorts UI overlays

INK = (14, 17, 22)
INK_2 = (24, 29, 38)
PAPER = (237, 232, 223)
MIST = (138, 147, 163)
ACCENTS = {  # approved accents (Level-3 to change)
    "gold": (201, 162, 39),
    "teal": (62, 142, 138),
    "clay": (194, 100, 60),
    "violet": (124, 104, 196),
}
SUBTITLE_STYLES = ("phrase_based", "keyword_emphasis")


@lru_cache(maxsize=64)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    files = {"display": "Fraunces-SemiBold.ttf", "display_soft": "Fraunces-Italic.ttf",
             "sans": "Inter-Medium.ttf", "sans_bold": "Inter-Bold.ttf", "sans_black": "Inter-Black.ttf"}
    from . import lang
    if lang.current() == "hi":
        files = {k: ("NotoSansDevanagari-Black.ttf" if k in ("sans_black", "display") else "NotoSansDevanagari-Bold.ttf")
                 for k in files}
    return ImageFont.truetype(str(FONTS / files[kind]), size)


@dataclass
class Look:
    """Per-video variation inside the brand."""
    accent_name: str
    accent: tuple[int, int, int]
    layout: str            # "left" | "center"
    grain: float           # 0..1
    bg_variant: str        # "deep" | "dusk" | "paper"
    subtitle_style: str = "phrase_based"
    seed: int = 0
    used_signature_wipe: bool = field(default=False)

    def __post_init__(self):  # restored from state.json, colours come back as lists
        self.accent = tuple(self.accent)

    @property
    def text(self):
        return INK if self.bg_variant == "paper" else PAPER

    @property
    def muted(self):
        return (96, 100, 110) if self.bg_variant == "paper" else MIST


def look_for(production_id: str, subtitle_style: str = "phrase_based", recent_accents: list[str] | None = None) -> Look:
    h = int(hashlib.sha256(production_id.encode()).hexdigest(), 16)
    names = list(ACCENTS)
    if recent_accents:  # avoid repeating the previous video's accent
        names = [n for n in names if n != recent_accents[-1]] or names
    name = names[h % len(names)]
    return Look(accent_name=name, accent=ACCENTS[name], layout=("left", "center")[(h >> 8) % 2],
                grain=0.35 + ((h >> 16) % 30) / 100, bg_variant=("deep", "dusk", "deep", "paper")[(h >> 24) % 4],
                subtitle_style=subtitle_style if subtitle_style in SUBTITLE_STYLES else "phrase_based", seed=h % 10_000)


# ---------------------------------------------------------------- easing
def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 0.5 - 0.5 * math.cos(math.pi * t)


def progress(t: float, start: float, dur: float) -> float:
    return max(0.0, min(1.0, (t - start) / dur)) if dur > 0 else float(t >= start)


def mix(a, b, k: float):
    return tuple(int(x + (y - x) * k) for x, y in zip(a, b))


# ---------------------------------------------------------------- backgrounds
@lru_cache(maxsize=16)
def _grain_tiles(seed: int, strength: float) -> tuple:
    import numpy as np
    rng = np.random.default_rng(seed)
    tiles = []
    for _ in range(4):
        n = rng.normal(0, 255 * 0.06 * strength, (H // 2, W // 2)).clip(-40, 40)
        img = Image.fromarray((n + 128).astype("uint8"), "L").resize((W, H), Image.BILINEAR)
        tiles.append(img)
    return tuple(tiles)


@lru_cache(maxsize=16)
def background(look_key: tuple) -> Image.Image:
    """Atmospheric gradient + vignette. look_key = (bg_variant, accent, seed)."""
    import numpy as np
    variant, accent, seed = look_key
    if variant == "paper":
        top, bottom = (241, 236, 228), (226, 219, 207)
    elif variant == "dusk":
        top, bottom = mix(INK_2, accent, 0.18), INK
    else:
        top, bottom = INK_2, INK
    y = np.linspace(0, 1, H)[:, None]
    x = np.linspace(-1, 1, W)[None, :]
    grad = np.array(top)[None, None, :] * (1 - y[..., None]) + np.array(bottom)[None, None, :] * y[..., None]
    rng = np.random.default_rng(seed)
    cx, cy = rng.uniform(-0.4, 0.4), rng.uniform(0.15, 0.45)
    glow = np.exp(-(((x - cx) ** 2) / 0.35 + ((np.linspace(0, 1, H)[:, None] - cy) ** 2) / 0.08))
    glow_col = np.array(accent if variant != "paper" else (255, 255, 255))
    grad = grad + glow[..., None] * glow_col[None, None, :] * (0.10 if variant != "paper" else 0.25)
    vig = 1 - 0.45 * ((x ** 2) * 0.6 + ((np.linspace(-1, 1, H)[:, None]) ** 2) * 0.5)
    grad = grad * vig[..., None] if variant != "paper" else grad
    return Image.fromarray(grad.clip(0, 255).astype("uint8"), "RGB")


def apply_grain(img: Image.Image, look: Look, frame: int) -> Image.Image:
    tile = _grain_tiles(look.seed, round(look.grain, 2))[frame % 4]
    return Image.blend(img, Image.merge("RGB", (tile, tile, tile)), 0.06 * look.grain * 2)


# ---------------------------------------------------------------- brand marks
def logo_mark(size: int, color, accent) -> Image.Image:
    """Aperture-eye monogram: outer ring, inner circle half-revealed (the 'hidden' half)."""
    s = size * 4
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = max(4, s // 14)
    d.ellipse((w, w, s - w, s - w), outline=color + (255,), width=w)
    r = s * 0.22
    c = s / 2
    d.pieslice((c - r, c - r, c + r, c + r), 90, 270, fill=accent + (255,))
    d.arc((c - r, c - r, c + r, c + r), 270, 90, fill=color + (255,), width=max(3, w // 2))
    return im.resize((size, size), Image.LANCZOS)


def wordmark(look: Look, scale: float = 1.0) -> Image.Image:
    f = font("sans_bold", int(26 * scale))
    text = "THE HIDDEN MIND"
    tw = int(sum(f.getlength(ch) + 4.5 * scale for ch in text)) + 8
    im = Image.new("RGBA", (int(60 * scale) + tw, int(48 * scale)), (0, 0, 0, 0))
    im.alpha_composite(logo_mark(int(40 * scale), look.text, look.accent), (0, int(4 * scale)))
    d = ImageDraw.Draw(im)
    x = int(54 * scale)
    for ch in text:  # tracked capitals
        d.text((x, int(10 * scale)), ch, font=f, fill=look.text + (230,))
        x += int(f.getlength(ch) + 4.5 * scale)
    return im


def text_block(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if fnt.getlength(trial) <= max_width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def shadowed_text(base: Image.Image, xy, text: str, fnt, fill, shadow=(0, 0, 0), radius: int = 10, alpha: int = 150,
                  anchor: str = "la") -> None:
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, text, font=fnt, fill=shadow + (alpha,), anchor=anchor)
    layer = layer.filter(ImageFilter.GaussianBlur(radius))
    base.alpha_composite(layer)
    ImageDraw.Draw(base).text(xy, text, font=fnt, fill=fill, anchor=anchor)


def describe() -> dict:
    """Machine-readable summary used in reports and docs."""
    return {"canvas": f"{W}x{H} @ {FPS}fps", "palette": {"ink": INK, "paper": PAPER, "mist": MIST, "accents": ACCENTS},
            "fonts": {"headline": "Fraunces SemiBold (opsz 96, soft 50)", "finding": "Fraunces Soft",
                      "subtitles/labels": "Inter Medium/Bold/Black"},
            "subtitle_styles": SUBTITLE_STYLES, "safe_area": SAFE,
            "transitions": ["cut (default)", "dissolve 0.35s between ideas", "aperture wipe (max once/video)"]}
