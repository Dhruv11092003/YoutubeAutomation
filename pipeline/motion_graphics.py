"""Original motion graphics, rendered frame-by-frame with Pillow and encoded by FFmpeg.

Every template is an explanatory device, not decoration: it must show the idea
the narration is explaining (a loop for a habit loop, bars for a measured
difference, a crowd that turns away for the spotlight effect...). Numbers shown in
graphics must come from verified claims (enforced by the storyboard validator).

Templates
  kinetic_title    kicker + headline, words rise in sequence
  text_reveal      a sentence revealed phrase by phrase (kinetic typography)
  finding_card     the research finding with citation line
  bar_comparison   2-4 bars grow to measured values (+ source)
  stat_counter     one number counts up with a caption
  loop_diagram     N labelled stages connected in a cycle (habit/reward loops)
  split_choice     two options side by side, one highlighted (decisions, decoys)
  spotlight_crowd  "everyone is watching" vs "everyone is busy" (attention, self-focus)
  timeline         dated events appear along a line
  network          nodes connect progressively (memory, association, neurons)
  spectrum         a marker slides between two poles (anchoring, adjustment)
"""
from __future__ import annotations

import re
import math
import subprocess
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw

from . import brand_system as B
from .brand_system import FPS, H, W, Look, ease_in_out, ease_out, font, mix, progress

TEMPLATES: dict[str, Callable] = {}


def template(name):
    def deco(fn):
        TEMPLATES[name] = fn
        return fn
    return deco


def _alpha(color, a: float):
    return tuple(color) + (int(255 * max(0, min(1, a))),)


def _draw_lines(img, lines, fnt, x, y, fill, line_h, appear_t, t, stagger=0.12, rise=36, align="left", max_w=None):
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        k = ease_out(progress(t, appear_t + i * stagger, 0.55))
        if k <= 0:
            continue
        lx = x
        if align == "center":
            lx = (W - fnt.getlength(line)) / 2
        d.text((lx, y + i * line_h + (1 - k) * rise), line, font=fnt, fill=_alpha(fill, k))


# ---------------------------------------------------------------- templates
@template("kinetic_title")
def kinetic_title(img, t, dur, spec, look: Look):
    kicker = spec.get("kicker", "").upper()
    head = spec.get("headline", "")
    emph = {w.lower().strip(".,?!") for w in spec.get("emphasis", [])}
    f_k, f_h = font("sans_bold", 34), font("display", 112 if len(head) < 40 else 92)
    x0 = B.SAFE["left"] if look.layout == "left" else None
    lines = B.text_block(ImageDraw.Draw(img), head, f_h, B.SAFE["right"] - B.SAFE["left"])
    total_h = len(lines) * int(f_h.size * 1.08)
    y0 = int(H * 0.40 - total_h / 2)
    d = ImageDraw.Draw(img)
    k = ease_out(progress(t, 0.0, 0.5))
    if kicker:
        kx = x0 if x0 is not None else (W - f_k.getlength(kicker) - 60) / 2
        d.rectangle((kx, y0 - 92, kx + 44 * k, y0 - 86), fill=_alpha(look.accent, k))
        d.text((kx + 60 if x0 is not None else kx + 60, y0 - 110), kicker, font=f_k, fill=_alpha(look.muted, k))
    wi = 0
    for li, line in enumerate(lines):
        words = line.split()
        lw = f_h.getlength(line)
        cx = x0 if x0 is not None else (W - lw) / 2
        for w in words:
            kk = ease_out(progress(t, 0.25 + wi * 0.09, 0.6))
            col = look.accent if w.lower().strip(".,?!") in emph else look.text
            d.text((cx, y0 + li * int(f_h.size * 1.08) + (1 - kk) * 40), w, font=f_h, fill=_alpha(col, kk))
            cx += f_h.getlength(w + " ")
            wi += 1


@template("text_reveal")
def text_reveal(img, t, dur, spec, look: Look):
    text = spec.get("text", "")
    f = font("display", 84)
    lines = B.text_block(ImageDraw.Draw(img), text, f, B.SAFE["right"] - B.SAFE["left"])
    lh = int(f.size * 1.18)
    y0 = int(H * 0.42 - len(lines) * lh / 2)
    per = max(0.25, min(0.6, (dur * 0.6) / max(1, len(lines))))
    _draw_lines(img, lines, f, B.SAFE["left"], y0, look.text, lh, 0.15, t, stagger=per,
                align="center" if look.layout == "center" else "left")
    if spec.get("underline"):
        k = ease_in_out(progress(t, 0.15 + per * len(lines), 0.6))
        d = ImageDraw.Draw(img)
        y = y0 + len(lines) * lh + 20
        d.rectangle((B.SAFE["left"], y, B.SAFE["left"] + (B.SAFE["right"] - B.SAFE["left"]) * 0.35 * k, y + 6),
                    fill=_alpha(look.accent, 1))


@template("finding_card")
def finding_card(img, t, dur, spec, look: Look):
    label = spec.get("label", "THE FINDING").upper()
    f_l, f_t, f_c = font("sans_bold", 32), font("display_soft", 70), font("sans", 34)
    d = ImageDraw.Draw(img)
    x, w = B.SAFE["left"], B.SAFE["right"] - B.SAFE["left"]
    lines = B.text_block(d, spec.get("finding", ""), f_t, w - 40)
    lh = int(f_t.size * 1.22)
    card_h = 150 + len(lines) * lh + 110
    y = int(H * 0.44 - card_h / 2)
    k = ease_out(progress(t, 0, 0.6))
    panel = Image.new("RGBA", img.size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    base = (255, 255, 255) if look.bg_variant == "paper" else (30, 35, 45)
    pd.rounded_rectangle((x - 30, y + (1 - k) * 40, x + w + 30, y + card_h + (1 - k) * 40), 28, fill=_alpha(base, 0.82 * k))
    pd.rectangle((x - 30, y + (1 - k) * 40 + 28, x - 22, y + card_h - 28 + (1 - k) * 40), fill=_alpha(look.accent, k))
    img.alpha_composite(panel)
    d.text((x + 10, y + 50), label, font=f_l, fill=_alpha(look.accent, k))
    _draw_lines(img, lines, f_t, x + 10, y + 120, look.text, lh, 0.35, t, stagger=0.18)
    cite = spec.get("citation", "")
    if cite:
        kc = ease_out(progress(t, 0.6 + 0.18 * len(lines), 0.5))
        d.text((x + 10, y + 140 + len(lines) * lh), "— " + cite, font=f_c, fill=_alpha(look.muted, kc))


@template("bar_comparison")
def bar_comparison(img, t, dur, spec, look: Look):
    bars = spec.get("bars", [])[:4]
    title = spec.get("title", "")
    d = ImageDraw.Draw(img)
    f_t, f_v, f_l, f_s = font("display", 70), font("sans_black", 76), font("sans", 36), font("sans", 28)
    x0, x1 = B.SAFE["left"], B.SAFE["right"]
    tl = B.text_block(d, title, f_t, x1 - x0)
    _draw_lines(img, tl, f_t, x0, 330, look.text, 84, 0.0, t)
    vmax = max((b.get("value", 0) for b in bars), default=1) or 1
    area_top, area_bottom = 620, 1380
    n = max(1, len(bars))
    gap = 40
    bw = (x1 - x0 - gap * (n - 1)) / n
    for i, b in enumerate(bars):
        k = ease_out(progress(t, 0.5 + i * 0.35, 1.1))
        hgt = (area_bottom - area_top) * (b.get("value", 0) / vmax) * k
        bx = x0 + i * (bw + gap)
        col = look.accent if i == spec.get("highlight", n - 1) else mix(look.muted, look.text, 0.15)
        if hgt > 2:
            d.rounded_rectangle((bx, area_bottom - hgt, bx + bw, area_bottom), 14, fill=_alpha(col, 1))
        val = f"{b.get('value', 0) * k:.0f}{b.get('unit', '')}"
        d.text((bx + bw / 2, area_bottom - hgt - 20), val, font=f_v, fill=_alpha(look.text, min(1, k * 2)), anchor="md")
        for j, line in enumerate(B.text_block(d, b.get("label", ""), f_l, bw)):
            d.text((bx + bw / 2, area_bottom + 30 + j * 44), line, font=f_l, fill=_alpha(look.text, min(1, k * 3)), anchor="ma")
    d.line((x0, area_bottom, x1, area_bottom), fill=_alpha(look.muted, 0.6), width=2)
    if spec.get("source"):
        d.text((x0, area_bottom + 170), "Source: " + spec["source"], font=f_s, fill=_alpha(look.muted, ease_out(progress(t, 1.2, 0.5))))


@template("stat_counter")
def stat_counter(img, t, dur, spec, look: Look):
    v = float(spec.get("value", 0))
    k = ease_out(progress(t, 0.2, min(1.8, dur * 0.5)))
    f_n, f_c, f_s = font("display", 300), font("display_soft", 62), font("sans", 28)
    d = ImageDraw.Draw(img)
    txt = f"{v * k:.0f}{spec.get('unit', '')}" if v >= 10 else f"{v * k:.1f}{spec.get('unit', '')}"
    d.text((W / 2, H * 0.40), txt, font=f_n, fill=_alpha(look.accent, min(1, k * 2)), anchor="mm")
    lines = B.text_block(d, spec.get("caption", ""), f_c, B.SAFE["right"] - B.SAFE["left"])
    _draw_lines(img, lines, f_c, 0, int(H * 0.52), look.text, 76, 0.8, t, align="center")
    if spec.get("source"):
        d.text((W / 2, H * 0.52 + len(lines) * 76 + 60), spec["source"], font=f_s, fill=_alpha(look.muted, k), anchor="ma")


@template("loop_diagram")
def loop_diagram(img, t, dur, spec, look: Look):
    nodes = spec.get("nodes", [])[:6] or ["Cue", "Craving", "Response", "Reward"]
    d = ImageDraw.Draw(img)
    cx, cy, r = W / 2, H * 0.47, 330
    f_n, f_t = font("sans_bold", 40), font("display", 66)
    if spec.get("title"):
        _draw_lines(img, B.text_block(d, spec["title"], f_t, 880), f_t, 0, 300, look.text, 80, 0, t, align="center")
    n = len(nodes)
    cycle = max(2.5, dur - 1.2)
    active = int(((t - 0.8) / cycle) * n * 2) % n if t > 0.8 else -1
    for i in range(n):  # arcs
        k = ease_in_out(progress(t, 0.3 + i * 0.25, 0.6))
        a0 = -90 + i * 360 / n + 14
        a1 = a0 + (360 / n - 28) * k
        if k > 0:
            d.arc((cx - r, cy - r, cx + r, cy + r), a0, a1, fill=_alpha(look.muted, 0.8), width=6)
            ang = math.radians(a1)
            ax, ay = cx + r * math.cos(ang), cy + r * math.sin(ang)
            tang = ang + math.pi / 2
            p1 = (ax + 18 * math.cos(tang - 2.6), ay + 18 * math.sin(tang - 2.6))
            p2 = (ax + 18 * math.cos(tang + 2.6), ay + 18 * math.sin(tang + 2.6))
            d.polygon([(ax + 6 * math.cos(tang), ay + 6 * math.sin(tang)), p1, p2], fill=_alpha(look.muted, k))
    for i, label in enumerate(nodes):
        ang = math.radians(-90 + i * 360 / n)
        nx, ny = cx + r * math.cos(ang), cy + r * math.sin(ang)
        k = ease_out(progress(t, 0.1 + i * 0.25, 0.5))
        on = i == active
        rad = 92 * (0.6 + 0.4 * k) * (1.08 if on else 1)
        d.ellipse((nx - rad, ny - rad, nx + rad, ny + rad), fill=_alpha(look.accent if on else (40, 46, 58) if look.bg_variant != "paper" else (255, 255, 255), k),
                  outline=_alpha(look.accent, k), width=4)
        for j, line in enumerate(B.text_block(d, label, f_n, 170)[:2]):
            d.text((nx, ny - 20 + j * 46 - (23 if len(label) > 10 else 0)), line, font=f_n,
                   fill=_alpha(INK_ON(look, on), k), anchor="mm")


def INK_ON(look: Look, on: bool):
    if on:
        return B.INK
    return look.text


@template("split_choice")
def split_choice(img, t, dur, spec, look: Look):
    d = ImageDraw.Draw(img)
    f_t, f_l, f_s = font("display", 66), font("display", 64), font("sans", 34)
    if spec.get("title"):
        _draw_lines(img, B.text_block(d, spec["title"], f_t, 900), f_t, 0, 300, look.text, 80, 0, t, align="center")
    hl = spec.get("highlight")
    for i, side in enumerate(("left", "right")):
        o = spec.get(side, {})
        k = ease_out(progress(t, 0.3 + i * 0.3, 0.6))
        x = 80 + i * 470
        y = 620 + (1 - k) * 50
        chosen = hl == side and t > 1.6
        col = look.accent if chosen else ((44, 50, 63) if look.bg_variant != "paper" else (255, 255, 255))
        d.rounded_rectangle((x, y, x + 450, y + 640), 30, fill=_alpha(col, 0.9 * k), outline=_alpha(look.accent, k), width=3)
        tc = B.INK if chosen else look.text
        for j, line in enumerate(B.text_block(d, o.get("label", ""), f_l, 380)[:3]):
            d.text((x + 225, y + 170 + j * 74), line, font=f_l, fill=_alpha(tc, k), anchor="mm")
        for j, line in enumerate(B.text_block(d, o.get("sub", ""), f_s, 380)[:4]):
            d.text((x + 225, y + 420 + j * 44), line, font=f_s, fill=_alpha(tc if chosen else look.muted, k), anchor="mm")


def _person(d, x, y, s, col, facing: float = 0.0):
    d.ellipse((x - 16 * s, y - 70 * s, x + 16 * s, y - 38 * s), fill=col)
    d.rounded_rectangle((x - 26 * s, y - 32 * s, x + 26 * s, y + 40 * s), int(18 * s), fill=col)
    if facing:  # small "gaze" tick
        d.line((x, y - 54 * s, x + facing * 30 * s, y - 54 * s), fill=col, width=max(2, int(4 * s)))


@template("spotlight_crowd")
def spotlight_crowd(img, t, dur, spec, look: Look):
    rows, cols = spec.get("rows", 4), spec.get("cols", 4)
    fr, fc = spec.get("focus", [1, 1])
    d = ImageDraw.Draw(img)
    turn = ease_in_out(progress(t, dur * 0.5, 0.9))  # phase 2: reality
    cx0, cy0, gx, gy = 210, 720, 220, 210
    fx, fy = cx0 + fc * gx, cy0 + fr * gy
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((fx - 160, fy - 200, fx + 160, fy + 120), fill=_alpha(look.accent, 0.22 * (1 - 0.6 * turn)))
    img.alpha_composite(glow)
    for r in range(rows):
        for c in range(cols):
            k = ease_out(progress(t, 0.1 + (r * cols + c) * 0.03, 0.4))
            x, y = cx0 + c * gx, cy0 + r * gy
            if (r, c) == (fr, fc):
                _person(d, x, y, 1.15, _alpha(look.accent, k))
                continue
            _person(d, x, y, 1.0, _alpha(look.muted, k * 0.9), facing=(1 if (r + c) % 2 else -1) * turn)
            if turn < 1 and k > 0.9:  # imagined gaze lines toward the focus
                a = 0.35 * (1 - turn)
                d.line((x, y - 54, fx, fy - 54), fill=_alpha(look.text, a), width=2)
    f = font("display_soft", 60)
    cap = spec.get("caption_after") if turn > 0.5 else spec.get("caption", "")
    if cap:
        _draw_lines(img, B.text_block(d, cap, f, 900), f, 0, 380, look.text, 72, 0.3 if turn < 0.5 else dur * 0.5 + 0.4, t, align="center")


@template("timeline")
def timeline(img, t, dur, spec, look: Look):
    ev = spec.get("events", [])[:5]
    d = ImageDraw.Draw(img)
    x = 210
    y0, y1 = 400, 1450
    k = ease_in_out(progress(t, 0.1, 0.9))
    d.line((x, y0, x, y0 + (y1 - y0) * k), fill=_alpha(look.muted, 0.8), width=4)
    f_y, f_l = font("sans_black", 56), font("display", 50)
    step = (y1 - y0) / max(1, len(ev) - 1) if len(ev) > 1 else 0
    for i, e in enumerate(ev):
        kk = ease_out(progress(t, 0.5 + i * 0.45, 0.5))
        y = y0 + i * step
        d.ellipse((x - 16, y - 16, x + 16, y + 16), fill=_alpha(look.accent, kk))
        d.text((x + 60, y - 50 + (1 - kk) * 20), str(e.get("year", "")), font=f_y, fill=_alpha(look.accent, kk))
        for j, line in enumerate(B.text_block(d, e.get("label", ""), f_l, 700)[:2]):
            d.text((x + 60, y + 14 + j * 58 + (1 - kk) * 20), line, font=f_l, fill=_alpha(look.text, kk))


@template("network")
def network(img, t, dur, spec, look: Look):
    import random
    labels = spec.get("nodes", [])[:7]
    rnd = random.Random(look.seed)
    pts = []  # jittered grid: even spread, organic look
    for gy in range(5):
        for gx in range(3):
            pts.append((220 + gx * 320 + rnd.uniform(-90, 90), 560 + gy * 190 + rnd.uniform(-60, 60)))
    rnd.shuffle(pts)
    d = ImageDraw.Draw(img)
    edges = [(i, j) for i in range(len(pts)) for j in range(i + 1, len(pts))
             if math.dist(pts[i], pts[j]) < 360]
    for n, (i, j) in enumerate(edges):
        k = ease_in_out(progress(t, 0.2 + n * (dur * 0.6 / max(1, len(edges))), 0.5))
        if k > 0:
            x0, y0 = pts[i]
            x1, y1 = pts[j]
            d.line((x0, y0, x0 + (x1 - x0) * k, y0 + (y1 - y0) * k), fill=_alpha(look.accent if n % 3 == 0 else look.muted, 0.7), width=3)
    f = font("sans_bold", 34)
    for i, p in enumerate(pts):
        k = ease_out(progress(t, i * 0.06, 0.4))
        rad = 12 if i >= len(labels) else 20
        d.ellipse((p[0] - rad, p[1] - rad, p[0] + rad, p[1] + rad), fill=_alpha(look.accent if i < len(labels) else look.text, k))
        if i < len(labels):
            d.text((p[0], p[1] + 30), labels[i], font=f, fill=_alpha(look.text, k), anchor="ma")
    if spec.get("caption"):
        fc = font("display_soft", 60)
        _draw_lines(img, B.text_block(d, spec["caption"], fc, 900), fc, 0, 290, look.text, 72, 0.2, t, align="center")


@template("spectrum")
def spectrum(img, t, dur, spec, look: Look):
    d = ImageDraw.Draw(img)
    x0, x1, y = 130, 950, 900
    f_l, f_c = font("sans_bold", 38), font("display_soft", 60)
    k = ease_in_out(progress(t, 0.1, 0.6))
    d.rounded_rectangle((x0, y - 8, x0 + (x1 - x0) * k, y + 8), 8, fill=_alpha(look.muted, 0.7))
    d.text((x0, y + 50), spec.get("left", ""), font=f_l, fill=_alpha(look.text, k))
    d.text((x1, y + 50), spec.get("right", ""), font=f_l, fill=_alpha(look.text, k), anchor="ra")
    a, b = spec.get("marker_from", 0.2), spec.get("marker_to", 0.5)
    m = a + (b - a) * ease_in_out(progress(t, 0.9, max(1.0, dur * 0.5)))
    mx = x0 + (x1 - x0) * m
    d.polygon([(mx, y - 30), (mx - 26, y - 80), (mx + 26, y - 80)], fill=_alpha(look.accent, k))
    if spec.get("marker_label"):
        d.text((mx, y - 100), spec["marker_label"], font=f_l, fill=_alpha(look.accent, k), anchor="md")
    if spec.get("caption"):
        _draw_lines(img, B.text_block(d, spec["caption"], f_c, 900), f_c, 0, 1150, look.text, 72, 0.6, t, align="center")


# ---------------------------------------------------------------- rendering
def render_frame(name: str, t: float, dur: float, spec: dict, look: Look, frame: int, drift: bool = True) -> Image.Image:
    bg = B.background((look.bg_variant, look.accent, look.seed)).copy()
    if drift:  # very slow push-in on the background: subtle camera life, never a meme zoom
        z = 1 + 0.03 * (t / max(dur, 0.1))
        bw, bh = int(W * z), int(H * z)
        bg = bg.resize((bw, bh), Image.BILINEAR).crop(((bw - W) // 2, (bh - H) // 2, (bw - W) // 2 + W, (bh - H) // 2 + H))
    canvas = bg.convert("RGBA")
    TEMPLATES[name](canvas, t, dur, spec, look)
    if spec.get("show_wordmark", True):
        wm = B.wordmark(look, 0.8)
        wm.putalpha(wm.getchannel("A").point(lambda a: int(a * 0.55)))
        canvas.alpha_composite(wm, (B.SAFE["left"], 120))
    out = canvas.convert("RGB")
    return B.apply_grain(out, look, frame)


NUMERIC_KEYS = {"value", "marker_from", "marker_to", "rows", "cols", "highlight", "focus", "year", "min", "max", "total"}


def _num(v):
    if isinstance(v, str):
        m = re.fullmatch(r"\s*([-+]?[\d,]*\.?\d+)\s*%?\s*", v)
        if m:
            f = float(m.group(1).replace(",", ""))
            return int(f) if f.is_integer() else f
    return v


def coerce_spec(x, key=None):
    """Models sometimes send numbers as text ("60", "60%"); the templates do arithmetic on them."""
    if isinstance(x, dict):
        return {k: coerce_spec(v, k) for k, v in x.items()}
    if isinstance(x, list):
        return [coerce_spec(v, key) for v in x]
    return _num(x) if key in NUMERIC_KEYS else x


def render_graphic(name: str, spec: dict, duration: float, look: Look, out: Path) -> Path:
    spec = coerce_spec(spec or {})
    if name not in TEMPLATES:
        raise ValueError(f"unknown motion template '{name}'. Available: {sorted(TEMPLATES)}")
    out.parent.mkdir(parents=True, exist_ok=True)
    n = max(1, int(round(duration * FPS)))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(out)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(n):
            proc.stdin.write(render_frame(name, i / FPS, duration, spec, look, i).tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"ffmpeg failed rendering {name}")
    return out


def label_overlay(text: str, look: Look, out: Path, position: str = "lower") -> Path:
    """Transparent PNG lower-third / keyword label for stock-footage scenes."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = font("sans_bold", 44)
    tw = f.getlength(text.upper()) + 60
    y = 1230 if position == "lower" else 300
    x = B.SAFE["left"]
    d.rounded_rectangle((x, y, x + tw, y + 84), 14, fill=(14, 17, 22, 200))
    d.rectangle((x, y, x + 8, y + 84), fill=look.accent + (255,))
    d.text((x + 34, y + 42), text.upper(), font=f, fill=B.PAPER + (255,), anchor="lm")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return out


def contact_sheet(look: Look, out: Path) -> Path:
    """Design-review sheet with every template at mid-animation."""
    samples = {
        "kinetic_title": {"kicker": "Cognitive bias", "headline": "Nobody is watching you that closely", "emphasis": ["watching"]},
        "text_reveal": {"text": "Your brain treats a guess like a measurement.", "underline": True},
        "finding_card": {"finding": "Students overestimated how many people noticed their T-shirt by about double.",
                         "citation": "Gilovich, Medvec & Savitsky (2000)"},
        "bar_comparison": {"title": "Same question, different anchor", "bars": [{"label": "Saw 10", "value": 25, "unit": "%"},
                           {"label": "Saw 65", "value": 45, "unit": "%"}], "source": "Tversky & Kahneman (1974)"},
        "stat_counter": {"value": 46, "unit": "%", "caption": "of students thought others noticed their shirt"},
        "loop_diagram": {"title": "The habit loop", "nodes": ["Cue", "Routine", "Reward"]},
        "split_choice": {"title": "Which subscription?", "left": {"label": "Online $59", "sub": "web only"},
                         "right": {"label": "Print + Online $125", "sub": "the decoy makes this look cheap"}, "highlight": "right"},
        "spotlight_crowd": {"caption": "What it feels like", "caption_after": "What is actually happening"},
        "timeline": {"events": [{"year": "1951", "label": "Asch: conformity"}, {"year": "1961", "label": "Milgram: obedience"},
                                {"year": "1974", "label": "Anchoring"}]},
        "network": {"nodes": ["kitchen", "keys", "door"], "caption": "Memories are stored as links, not files"},
        "spectrum": {"left": "Low guess", "right": "High guess", "marker_label": "Your estimate", "caption": "We adjust from the anchor — not far enough"},
    }
    thumbs = []
    for name, spec in samples.items():
        fr = render_frame(name, 2.6, 4.0, spec, look, 0, drift=False)
        thumbs.append(fr.resize((270, 480)))
    cols = 4
    rows = math.ceil(len(thumbs) / cols)
    sheet = Image.new("RGB", (cols * 280 + 10, rows * 490 + 10), (20, 20, 20))
    for i, th in enumerate(thumbs):
        sheet.paste(th, (10 + (i % cols) * 280, 10 + (i // cols) * 490))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out
