#!/usr/bin/env python3
"""Channel art for "चिंटू का ज्ञान" (Chintu Ka Gyaan), drawn with the same stick-figure engine as the videos.

    python tools/brand_art.py [--out assets/brand/hi]

Writes profile.png (800x800, reads inside YouTube's circle crop) and banner.png (2560x1440; the name, tagline and
characters sit inside the 1546x423 area every device shows).
"""
import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import stickman as SM  # noqa: E402

INK = SM.INK
YELLOW = (255, 214, 64)
ORANGE = (242, 120, 40)


def figure(action, expr, props=(), who="hero", t=0.5, flip=False) -> Image.Image:
    """One character on a transparent layer, cropped to its drawing (at the engine's 2x resolution)."""
    layer = Image.new("RGBA", (SM.W * SM.S, SM.H * SM.S), (0, 0, 0, 0))
    SM.draw_figure(ImageDraw.Draw(layer), action, expr, SM.W / 2, t, who, 0.0, list(props), 1.0, 7, flip=flip)
    return layer.crop(layer.getbbox())


def fit(img: Image.Image, h: int) -> Image.Image:
    return img.resize((max(1, int(img.width * h / img.height)), h), Image.LANCZOS)


def text_img(text, size, fill, stroke=10, stroke_fill=INK) -> Image.Image:
    f = SM._font(size)
    box = f.getbbox(text, stroke_width=stroke)
    im = Image.new("RGBA", (box[2] - box[0] + 20, box[3] - box[1] + 20), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((10 - box[0], 10 - box[1]), text, font=f, fill=fill, stroke_width=stroke,
                            stroke_fill=stroke_fill)
    return im


def shadowed(base: Image.Image, im: Image.Image, xy, off=10, alpha=90):
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh.putalpha(im.getchannel("A").point(lambda a: a * alpha // 255))
    base.alpha_composite(sh.filter(ImageFilter.GaussianBlur(6)), (xy[0] + off, xy[1] + off))
    base.alpha_composite(im, xy)


def rays(d, cx, cy, r, n, col):
    import math
    for k in range(n):
        a0, a1 = 2 * math.pi * k / n, 2 * math.pi * (k + 0.5) / n
        d.polygon([(cx, cy), (cx + r * math.cos(a0), cy + r * math.sin(a0)), (cx + r * math.cos(a1), cy + r * math.sin(a1))],
                  fill=col)


def profile(out: Path) -> Path:
    n = 800
    img = Image.new("RGBA", (n, n), YELLOW + (255,))
    rays(ImageDraw.Draw(img), n / 2, n * 0.62, n, 18, (255, 196, 40, 255))
    hero = figure("idle", "happy", ["bulb"])
    # head and muffler: crop the top of the figure (bulb + head + muffler)
    hero = hero.crop((0, 0, hero.width, int(hero.height * 0.47)))
    hero = fit(hero, int(n * 0.8))
    shadowed(img, hero, ((n - hero.width) // 2, int(n * 0.06)), off=8)
    return _save(img.convert("RGB"), out / "profile.png")


def banner(out: Path) -> Path:
    w, h = 2560, 1440
    sx, sy, sw, sh = (w - 1546) // 2, (h - 423) // 2, 1546, 423   # visible on every device
    img = Image.new("RGBA", (w, h), YELLOW + (255,))
    d = ImageDraw.Draw(img)
    rays(d, w / 2, h / 2, w, 28, (255, 199, 45, 255))
    floor = sy + sh + 160
    d.rectangle((0, floor, w, h), fill=(244, 170, 60, 255))
    d.line((0, floor, w, floor), fill=INK, width=8)
    hero = fit(figure("cheer", "happy", ["stars"]), floor - sy + 10)
    shadowed(img, hero, (sx - 40, floor - hero.height + 22))
    mummy = fit(figure("shrug", "smug", who="mummy", flip=True), floor - sy - 60)
    shadowed(img, mummy, (sx + sw - mummy.width + 20, floor - mummy.height + 22))
    title = text_img("चिंटू का ज्ञान", 190, (255, 255, 255), stroke=14)
    tx = sx + (sw - title.width) // 2
    shadowed(img, title, (tx, sy + 10))
    tag = text_img("असली फ़ैक्ट  |  दिलचस्प कहानी  |  रोज़ नया शॉर्ट", 62, ORANGE, stroke=7, stroke_fill=(255, 255, 255))
    shadowed(img, tag, (sx + (sw - tag.width) // 2, sy + 10 + title.height + 4), off=5)
    return _save(img.convert("RGB"), out / "banner.png")


def _save(img, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, optimize=True)
    return path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="assets/brand/hi")
    a = ap.parse_args()
    for p in (profile(Path(a.out)), banner(Path(a.out))):
        print(p, p.stat().st_size // 1024, "KB")
