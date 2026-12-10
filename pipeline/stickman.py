"""Stick-figure animation engine for the Hindi comedy channel (original characters, drawn in code).

Nothing here is copied from any existing channel: the characters, poses, props and sets are simple geometric
drawings defined below. Every frame is drawn at 2x and reduced for smooth (anti-aliased) lines.

A scene spec (written by the comedy script writer, validated by `clean_scene`):
  {"action": "shock", "expression": "shocked", "props": ["chai"], "set": "kitchen", "reaction": "भाई क्या?!",
   "camera": "punch", "with": "mummy", "with_action": "angry", "speaker": "narrator"}
"""
from __future__ import annotations

import math
import random
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .brand_system import FONTS, FPS, H, W

S = 2                        # supersampling factor
GROUND = 1170                # ground line (above the caption zone)
INK = (24, 24, 28)
LINE = 16                    # stroke width at 1x
HEAD_R = 78                  # big cartoon head
TORSO, UPPER_ARM, FOREARM, THIGH, SHIN = 175, 100, 92, 108, 104
SCALE = 1.3                  # hero size on screen

ACTIONS = ("idle", "talk", "walk", "run", "jump", "fall", "shock", "facepalm", "shrug", "think", "point", "dance",
           "sleep", "shiver", "cheer", "cry", "angry", "drink", "dizzy", "sit", "mind_blown", "eat", "scroll_phone")
EXPRESSIONS = ("normal", "happy", "shocked", "sad", "angry", "sleepy", "dizzy", "smug", "scared", "confused")
PROPS = ("chai", "phone", "pillow", "clock", "mosquito", "ice", "sun", "moon", "food", "water", "bulb", "question",
         "exclaim", "zzz", "sweat", "stars", "heart", "tears", "fire", "stink", "brain", "book", "money")
SETS = ("none", "room", "bedroom", "outdoor", "school", "kitchen", "hospital")
CAMERAS = ("none", "punch", "shake", "slow_zoom")
FRIENDS = ("mummy", "papa", "doctor", "dost", "teacher")
PALETTE = [(255, 226, 120), (176, 228, 204), (170, 210, 245), (255, 196, 170), (214, 196, 245), (245, 236, 210)]
HOLD = {"chai", "phone", "water", "food", "book", "money", "ice", "pillow"}

# ------------------------------------------------------------------ poses
# Angles in degrees. Limbs: 0 = straight down, +90 = towards screen-right. Forearm/shin are RELATIVE to the upper
# segment. torso: lean (0 = upright, + = leaning right). rot: whole-body rotation (90 = lying). dy: lift (px, up).
BASE = dict(torso=0, head=0, la=-14, lf=-6, ra=14, rf=6, ll=-7, lk=0, rl=7, rk=0, rot=0, dy=0, dx=0, rw=0.0, lw=0.0)
P = {
    "stand": {},
    "breathe": dict(torso=1.5, la=-17, ra=17),
    "talk_a": dict(ra=70, rf=-50, la=-20, head=-4),
    "talk_b": dict(ra=40, rf=-80, la=-40, lf=30, head=4),
    "walk_a": dict(ll=-26, lk=8, rl=24, rk=20, la=22, ra=-20, dy=6),
    "walk_b": dict(ll=24, lk=20, rl=-26, rk=8, la=-22, ra=20, dy=0),
    "run_a": dict(torso=14, ll=-40, lk=40, rl=45, rk=70, la=50, lf=90, ra=-40, rf=90, dy=18),
    "run_b": dict(torso=14, ll=45, lk=70, rl=-40, rk=40, la=-40, lf=90, ra=50, rf=90, dy=4),
    "crouch": dict(torso=8, ll=-40, lk=80, rl=40, rk=-80, la=-40, ra=40, dy=-60),
    "air": dict(ll=-20, lk=40, rl=20, rk=-40, la=-150, lf=0, ra=150, rf=0, dy=170),
    "slip": dict(rot=-25, la=-130, ra=120, ll=30, rl=-35, dy=40),
    "lying": dict(rot=-88, la=-6, lf=0, ra=170, rf=40, ll=-6, rl=6),
    "shock": dict(la=-140, lf=30, ra=140, rf=-30, ll=-16, rl=16, dy=24, head=0),
    "facepalm": dict(head=10, torso=5, la=-10, rw=1.0),
    "shrug_a": dict(la=-60, lf=-100, ra=60, rf=100, head=-6),
    "shrug_b": dict(la=-70, lf=-95, ra=70, rf=95, head=6, dy=4),
    "think": dict(head=10, rw=1.0, lw=1.0),
    "point": dict(ra=95, rf=0, la=-20, head=6),
    "dance_a": dict(torso=-8, la=-140, lf=-20, ra=40, rf=60, ll=-30, lk=30, rl=10, dy=10),
    "dance_b": dict(torso=8, la=-40, lf=-60, ra=140, rf=20, ll=-10, rl=30, rk=-30, dy=10),
    "cheer_a": dict(la=-155, ra=155, dy=0),
    "cheer_b": dict(la=-150, ra=150, ll=-20, lk=30, rl=20, rk=-30, dy=60),
    "cry": dict(head=12, torso=8, rw=1.0, lw=1.0),
    "cry_b": dict(head=8, torso=6, rw=0.9, lw=0.9, dy=4),
    "angry_a": dict(rw=1.0, lw=1.0, ll=-14, rl=14, dy=0),
    "angry_b": dict(rw=1.0, lw=1.0, ll=-14, rl=30, rk=-40, dy=14),
    "drink_a": dict(rw=1.0, la=-12),
    "drink_b": dict(rw=0.55, head=-6, la=-12),
    "eat_a": dict(rw=1.0, la=-35, lf=80),
    "eat_b": dict(rw=0.5, la=-35, lf=80, head=4),
    "phone": dict(rw=1.0, lw=1.0, head=12),
    "shiver": dict(rw=1.0, lw=1.0, ll=-4, rl=4, head=-3),
    "dizzy_a": dict(torso=-8, rot=-6, la=-50, ra=40, head=-12),
    "dizzy_b": dict(torso=8, rot=6, la=-40, ra=50, head=12),
    "sit": dict(ll=-85, lk=-85, rl=-80, rk=-80, la=40, lf=-40, ra=30, rf=-30, dy=0),
}
# action -> (keyframes [(pose, seconds)], loop)
TIMELINE = {
    "idle": ([("stand", 0.8), ("breathe", 0.8)], True),
    "talk": ([("talk_a", 0.35), ("talk_b", 0.35)], True),
    "walk": ([("walk_a", 0.26), ("walk_b", 0.26)], True),
    "run": ([("run_a", 0.16), ("run_b", 0.16)], True),
    "jump": ([("stand", 0.15), ("crouch", 0.18), ("air", 0.32), ("crouch", 0.14), ("stand", 0.4)], False),
    "fall": ([("stand", 0.2), ("slip", 0.18), ("lying", 0.5)], False),
    "shock": ([("stand", 0.08), ("shock", 0.25)], False),
    "facepalm": ([("stand", 0.15), ("facepalm", 0.5)], False),
    "shrug": ([("shrug_a", 0.45), ("shrug_b", 0.45)], True),
    "think": ([("think", 0.9), ("think", 0.9)], True),
    "point": ([("stand", 0.12), ("point", 0.6)], False),
    "dance": ([("dance_a", 0.3), ("dance_b", 0.3)], True),
    "sleep": ([("lying", 1.0), ("lying", 1.0)], True),
    "shiver": ([("shiver", 0.06), ("shiver", 0.06)], True),
    "cheer": ([("cheer_a", 0.25), ("cheer_b", 0.25)], True),
    "cry": ([("cry", 0.3), ("cry_b", 0.3)], True),
    "angry": ([("angry_a", 0.2), ("angry_b", 0.2)], True),
    "drink": ([("drink_a", 0.6), ("drink_b", 0.6)], True),
    "eat": ([("eat_a", 0.3), ("eat_b", 0.3)], True),
    "dizzy": ([("dizzy_a", 0.5), ("dizzy_b", 0.5)], True),
    "sit": ([("sit", 1.0), ("sit", 1.0)], True),
    "mind_blown": ([("stand", 0.1), ("shock", 0.3)], False),
    "scroll_phone": ([("phone", 0.8), ("phone", 0.8)], True),
}
# where the hands go (two-bone IK) when a pose sets rw/lw > 0: point relative to the head (in head radii) or hip
HAND_TARGETS = {"facepalm": {"r": ("head", 0.05, 0.15)}, "think": {"r": ("head", 0.25, 1.05), "l": ("hip", -0.55, -0.25)},
                "cry": {"r": ("head", 0.4, 0.05), "l": ("head", -0.4, 0.05)}, "angry": {"r": ("hip", 0.55, -0.3), "l": ("hip", -0.55, -0.3)},
                "drink": {"r": ("head", 0.75, 0.55)}, "eat": {"r": ("head", 0.7, 0.55)},
                "scroll_phone": {"r": ("head", 1.0, 1.25), "l": ("head", 0.55, 1.45)},
                "shiver": {"r": ("hip", -0.5, -1.35), "l": ("hip", 0.5, -1.35)}}
AUTO_PROPS = {"sleep": ["zzz"], "dizzy": ["stars"], "cry": ["tears"], "think": ["question"], "shiver": [],
              "drink": ["chai"], "scroll_phone": ["phone"], "eat": ["food"], "angry": ["fire"]}
AUTO_FACE = {"sleep": "sleepy", "dizzy": "dizzy", "cry": "sad", "angry": "angry", "shock": "shocked",
             "mind_blown": "shocked", "cheer": "happy", "dance": "happy", "facepalm": "sad", "think": "confused",
             "shiver": "scared"}


def _pose(name: str) -> dict:
    return {**BASE, **P[name]}


def _ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def pose_at(action: str, t: float) -> dict:
    frames, loop = TIMELINE.get(action, TIMELINE["idle"])
    total = sum(d for _, d in frames)
    if loop:
        t = t % total
    elif t >= total:
        p = _pose(frames[-1][0])
        if action == "shock":  # keep trembling
            p["dx"] += 3 * math.sin(t * 60)
        return p
    acc = 0.0
    for i, (name, d) in enumerate(frames):
        if t <= acc + d:
            nxt = frames[(i + 1) % len(frames)][0] if (loop or i + 1 < len(frames)) else name
            k = _ease((t - acc) / d)
            a, b = _pose(name), _pose(nxt)
            p = {key: a[key] + (b[key] - a[key]) * k for key in a}
            if action == "shiver":
                p["dx"] += 6 * math.sin(t * 90)
            return p
        acc += d
    return _pose(frames[-1][0])


# ------------------------------------------------------------------ geometry
def _dir(deg: float) -> tuple[float, float]:
    r = math.radians(deg)
    return math.sin(r), math.cos(r)


def _add(p, deg, ln):
    dx, dy = _dir(deg)
    return p[0] + dx * ln, p[1] + dy * ln


def _ik(sh, tgt, a, b, bend):
    dx, dy = tgt[0] - sh[0], tgt[1] - sh[1]
    dist = max(1e-3, min(math.hypot(dx, dy), a + b - 1))
    cos_s = max(-1.0, min(1.0, (a * a + dist * dist - b * b) / (2 * a * dist)))
    base = math.atan2(dy, dx)
    ang = base + bend * math.acos(cos_s)
    el = (sh[0] + math.cos(ang) * a, sh[1] + math.sin(ang) * a)
    ux, uy = dx / (math.hypot(dx, dy) or 1), dy / (math.hypot(dx, dy) or 1)
    return el, (sh[0] + ux * dist, sh[1] + uy * dist)


def skeleton(p: dict, scale: float = 1.0, targets: dict | None = None) -> dict:
    hip = (0.0, 0.0)
    up = math.radians(p["torso"])
    neck = (hip[0] + math.sin(up) * TORSO * scale, hip[1] - math.cos(up) * TORSO * scale)
    hd = math.radians(p["torso"] + p["head"])
    head = (neck[0] + math.sin(hd) * (HEAD_R + 2) * scale, neck[1] - math.cos(hd) * (HEAD_R + 2) * scale)
    sh = (neck[0] + (hip[0] - neck[0]) * 0.12, neck[1] + (hip[1] - neck[1]) * 0.12)
    le = _add(sh, p["la"], UPPER_ARM * scale)
    lh = _add(le, p["la"] + p["lf"], FOREARM * scale)
    re_ = _add(sh, p["ra"], UPPER_ARM * scale)
    rh = _add(re_, p["ra"] + p["rf"], FOREARM * scale)
    for side, w in (("r", p.get("rw", 0)), ("l", p.get("lw", 0))):
        tg = (targets or {}).get(side)
        if not tg or w <= 0:
            continue
        ref, ox, oy = tg
        anchor = head if ref == "head" else hip
        tgt = (anchor[0] + ox * HEAD_R * scale, anchor[1] + oy * HEAD_R * scale)
        el, hn = _ik(sh, tgt, UPPER_ARM * scale, FOREARM * scale, -1 if side == "r" else 1)
        if side == "r":
            re_ = (re_[0] + (el[0] - re_[0]) * w, re_[1] + (el[1] - re_[1]) * w)
            rh = (rh[0] + (hn[0] - rh[0]) * w, rh[1] + (hn[1] - rh[1]) * w)
        else:
            le = (le[0] + (el[0] - le[0]) * w, le[1] + (el[1] - le[1]) * w)
            lh = (lh[0] + (hn[0] - lh[0]) * w, lh[1] + (hn[1] - lh[1]) * w)
    lk = _add(hip, p["ll"], THIGH * scale)
    lft = _add(lk, p["ll"] + p["lk"], SHIN * scale)
    rk = _add(hip, p["rl"], THIGH * scale)
    rft = _add(rk, p["rl"] + p["rk"], SHIN * scale)
    pts = dict(hip=hip, neck=neck, head=head, sh=sh, le=le, lh=lh, re=re_, rh=rh, lk=lk, lf=lft, rk=rk, rf=rft)
    rot = math.radians(p["rot"])
    c, s = math.cos(rot), math.sin(rot)
    pts = {k: (x * c - y * s, x * s + y * c) for k, (x, y) in pts.items()}
    low = max(max(v[1] for v in pts.values()), pts["head"][1] + HEAD_R * scale)
    return {k: (x + p["dx"], y - low) for k, (x, y) in pts.items()}  # lowest point at y=0


# ------------------------------------------------------------------ drawing helpers
@lru_cache(maxsize=16)
def _font(size: int, bold: bool = True, latin: bool = False) -> ImageFont.FreeTypeFont:
    """Devanagari font for Hindi; `latin` picks Inter (the Devanagari file has no Latin letters: English text
    drew as empty boxes)."""
    names = ("Inter-Black.ttf",) if latin else ("NotoSansDevanagari-Black.ttf", "NotoSansDevanagari-Bold.ttf", "Inter-Black.ttf")
    for name in names:
        f = FONTS / name
        if f.exists():
            return ImageFont.truetype(str(f), size, layout_engine=ImageFont.Layout.RAQM)
    return ImageFont.load_default()


def _line(d, a, b, w=LINE, fill=INK):
    d.line([(a[0] * S, a[1] * S), (b[0] * S, b[1] * S)], fill=fill, width=int(w * S))
    for q in (a, b):
        r = w * S / 2
        d.ellipse((q[0] * S - r, q[1] * S - r, q[0] * S + r, q[1] * S + r), fill=fill)


def _circle(d, c, r, fill=None, outline=INK, w=LINE):
    d.ellipse(((c[0] - r) * S, (c[1] - r) * S, (c[0] + r) * S, (c[1] + r) * S), fill=fill, outline=outline,
              width=int(w * S) if outline else 0)


def _arc(d, c, r, a0, a1, w=LINE * 0.6, fill=INK):
    d.arc(((c[0] - r) * S, (c[1] - r) * S, (c[0] + r) * S, (c[1] + r) * S), a0, a1, fill=fill, width=int(w * S))


def _poly(d, pts, fill, outline=INK, w=LINE * 0.6):
    d.polygon([(x * S, y * S) for x, y in pts], fill=fill, outline=outline, width=int(w * S))


# ------------------------------------------------------------------ face & features
def _face(d, c, r, expr: str, t: float, mouth_open: float, blink_seed: int):
    ex, ey = r * 0.36, -r * 0.12
    blink = (t + blink_seed * 0.37) % 3.1 < 0.12 and expr in ("normal", "happy", "smug", "confused")
    for side in (-1, 1):
        e = (c[0] + side * ex, c[1] + ey)
        if blink or expr == "sleepy":
            _arc(d, (e[0], e[1] - 4), 11, 20, 160)
        elif expr == "happy":
            _arc(d, (e[0], e[1] + 8), 13, 200, 340)
        elif expr in ("shocked", "scared"):
            _circle(d, e, 17, fill=(255, 255, 255), w=5)
            _circle(d, e, 6, fill=INK, outline=None)
        elif expr == "dizzy":
            for k in range(3):
                _arc(d, e, 5 + k * 5, (t * 400 + k * 120) % 360, (t * 400 + k * 120 + 220) % 360, w=4)
        elif expr == "smug":
            _line(d, (e[0] - 10, e[1]), (e[0] + 10, e[1]), w=7)
        else:  # v2: an eye with a white, a pupil that glances around, and a shine
            look = 3 * math.sin(t * 0.9 + blink_seed)
            d.ellipse(((e[0] - 12) * S, (e[1] - 15) * S, (e[0] + 12) * S, (e[1] + 15) * S), fill=(255, 255, 255),
                      outline=INK, width=int(4 * S))
            _circle(d, (e[0] + look, e[1] + 2), 8, fill=INK, outline=None)
            _circle(d, (e[0] + look + 3, e[1] - 2), 3, fill=(255, 255, 255), outline=None)
        if expr in ("normal", "happy", "smug"):  # v2: relaxed eyebrows
            _arc(d, (e[0], e[1] - 14), 14, 230, 310, w=5)
        if expr in ("happy", "smug") or (expr == "normal" and mouth_open > 0.15):  # v2: blush
            d.ellipse(((e[0] + side * 8 - 14) * S, (e[1] + r * 0.28 - 7) * S, (e[0] + side * 8 + 14) * S,
                       (e[1] + r * 0.28 + 7) * S), fill=(255, 170, 170))
        if expr == "angry":
            _line(d, (e[0] - 16 * side, e[1] - 26), (e[0] + 12 * side, e[1] - 16), w=6)
        elif expr in ("sad", "scared"):
            _line(d, (e[0] - 14 * side, e[1] - 18), (e[0] + 12 * side, e[1] - 28), w=6)
        elif expr == "confused" and side == 1:
            _line(d, (e[0] - 12, e[1] - 30), (e[0] + 12, e[1] - 22), w=6)
    m = (c[0], c[1] + r * 0.42)
    if mouth_open > 0.15:
        h = 6 + 16 * mouth_open
        d.ellipse(((m[0] - 14) * S, (m[1] - h / 2) * S, (m[0] + 14) * S, (m[1] + h / 2) * S), fill=INK)
    elif expr in ("shocked", "scared"):
        _circle(d, m, 12, fill=INK, outline=None)
    elif expr == "happy":
        d.chord(((m[0] - 24) * S, (m[1] - 20) * S, (m[0] + 24) * S, (m[1] + 14) * S), 0, 180, fill=INK)
        d.chord(((m[0] - 12) * S, (m[1] + 2) * S, (m[0] + 12) * S, (m[1] + 14) * S), 0, 180, fill=(235, 90, 100))
    elif expr in ("sad", "angry"):
        _arc(d, (m[0], m[1] + 16), 20, 210, 330)
    elif expr == "smug":
        _arc(d, (m[0] + 6, m[1] - 10), 18, 20, 120)
    elif expr == "dizzy":
        pts = [(m[0] - 20 + i * 8, m[1] + (4 if i % 2 else -4)) for i in range(6)]
        d.line([(x * S, y * S) for x, y in pts], fill=INK, width=int(5 * S))
    else:
        _arc(d, (m[0], m[1] - 10), 18, 30, 150)


def _features(d, sk, who: str, t: float, scale: float):
    hx, hy = sk["head"]
    r = HEAD_R * scale
    if who == "hero":       # the main character: spiky hair with his curl, and an orange muffler
        for k, (dx, ln, ang) in enumerate(((-22, 28, 205), (-4, 34, 182), (16, 28, 158))):  # 180 = straight up
            base = (hx + dx, hy - r + 6)
            tip = _add(base, ang + 6 * math.sin(t * 3 + k), ln)
            _poly(d, [(base[0] - 9, base[1]), (base[0] + 9, base[1]), tip], fill=INK, w=2)
        _arc(d, (hx + 8, hy - r - 14), 16, 180, 420, w=8)
        n = sk["neck"]
        d.rounded_rectangle(((n[0] - 34) * S, (n[1] - 6) * S, (n[0] + 34) * S, (n[1] + 18) * S), radius=10 * S,
                            fill=(242, 120, 40), outline=INK, width=4 * S)
        tail = (n[0] + 30 + 22 * math.cos(t * 6), n[1] + 54)
        _poly(d, [(n[0] + 14, n[1] + 10), (n[0] + 36, n[1] + 12), tail], fill=(242, 120, 40), w=4)
    elif who == "mummy":
        _circle(d, (hx, hy - r - 10), 24, fill=INK, outline=None)
        from . import lang
        if not lang.is_english():
            _circle(d, (hx, hy - r * 0.45), 5, fill=(220, 30, 50), outline=None)
        n = sk["neck"]
        d.line([((n[0] - 30) * S, (n[1] + 4) * S), ((sk["hip"][0] + 26) * S, (sk["hip"][1] - 10) * S)],
               fill=(210, 40, 120), width=12 * S)
    elif who == "papa":
        d.chord(((hx - 30) * S, (hy + r * 0.12) * S, (hx + 30) * S, (hy + r * 0.42) * S), 180, 360, fill=INK)
        _glasses(d, hx, hy, r)
    elif who == "doctor":
        _glasses(d, hx, hy, r)
        n = sk["neck"]
        _arc(d, (n[0], n[1] + 30), 34, 200, 340, w=6, fill=(60, 120, 200))
        _circle(d, (n[0] + 30, n[1] + 52), 8, fill=(200, 200, 210), outline=INK, w=3)
    elif who == "dost":
        d.chord(((hx - r) * S, (hy - r - 6) * S, (hx + r) * S, (hy + r * 0.2) * S), 180, 360, fill=(40, 110, 220))
        d.rectangle(((hx) * S, (hy - r * 0.42) * S, (hx + r + 30) * S, (hy - r * 0.28) * S), fill=(40, 110, 220))
    elif who == "teacher":
        _glasses(d, hx, hy, r)
        _arc(d, (hx, hy - r + 4), r * 0.9, 200, 340, w=10)


def _glasses(d, hx, hy, r):
    for side in (-1, 1):
        _circle(d, (hx + side * r * 0.36, hy - r * 0.12), 19, w=4)
    _line(d, (hx - 6, hy - r * 0.12), (hx + 6, hy - r * 0.12), w=4)


# ------------------------------------------------------------------ props
def _prop(d, name: str, sk: dict, t: float, scale: float):
    hx, hy = sk["head"]
    r = HEAD_R * scale
    hand = sk["rh"]
    if name == "chai":
        x, y = hand[0] - 4, hand[1] - 30
        _poly(d, [(x - 24, y), (x + 24, y), (x + 18, y + 44), (x - 18, y + 44)], fill=(250, 250, 250), w=5)
        d.rectangle(((x - 20) * S, (y + 4) * S, (x + 20) * S, (y + 12) * S), fill=(176, 110, 60))
        _arc(d, (x + 26, y + 20), 10, 270, 90, w=5)
        for k in range(2):
            ph = t * 3 + k
            pts = [(x - 8 + k * 14 + 6 * math.sin(ph + j), y - 12 - j * 12) for j in range(4)]
            d.line([(a * S, b * S) for a, b in pts], fill=(150, 150, 150), width=4 * S)
    elif name == "phone":
        x, y = hand[0], hand[1] - 20
        d.rounded_rectangle(((x - 22) * S, (y - 38) * S, (x + 22) * S, (y + 38) * S), radius=7 * S,
                            fill=(60, 140, 255), outline=INK, width=5 * S)
        glow = 0.5 + 0.5 * math.sin(t * 5)
        for k in range(3):
            a = (x - 30, y - 20 + k * 20)
            _line(d, a, (a[0] - 30 - 10 * glow, a[1] - 10 + k * 10), w=4, fill=(120, 180, 255))
    elif name in ("water", "ice"):
        x, y = hand[0], hand[1] - 30
        if name == "water":
            _poly(d, [(x - 20, y), (x + 20, y), (x + 16, y + 50), (x - 16, y + 50)], fill=(190, 225, 255), w=5)
        else:
            d.rounded_rectangle(((x - 24) * S, (y - 4) * S, (x + 24) * S, (y + 44) * S), radius=8 * S,
                                fill=(210, 240, 255), outline=(70, 140, 200), width=5 * S)
    elif name == "food":
        x, y = hand[0], hand[1] - 24
        _poly(d, [(x - 26, y + 26), (x + 26, y + 26), (x, y - 22)], fill=(230, 170, 70), w=5)
    elif name == "book":
        x, y = hand[0], hand[1] - 20
        d.rectangle(((x - 34) * S, (y - 26) * S, (x + 34) * S, (y + 26) * S), fill=(200, 60, 60), outline=INK, width=5 * S)
        _line(d, (x, y - 26), (x, y + 26), w=4)
    elif name == "money":
        x, y = hand[0], hand[1] - 18
        d.rectangle(((x - 36) * S, (y - 18) * S, (x + 36) * S, (y + 18) * S), fill=(130, 200, 120), outline=INK, width=4 * S)
        d.text((x * S, y * S), "₹", font=_font(28 * S), fill=INK, anchor="mm")
    elif name == "pillow":
        x, y = hand[0], hand[1]
        d.rounded_rectangle(((x - 50) * S, (y - 26) * S, (x + 50) * S, (y + 26) * S), radius=22 * S,
                            fill=(255, 255, 255), outline=INK, width=5 * S)
    elif name == "bulb":
        y = hy - r - 90 - 6 * math.sin(t * 4)
        on = int(t * 4) % 2 == 0
        _circle(d, (hx, y), 30, fill=(255, 235, 80) if on else (255, 250, 200), w=5)
        d.rectangle(((hx - 14) * S, (y + 28) * S, (hx + 14) * S, (y + 46) * S), fill=(150, 150, 150), outline=INK, width=4 * S)
        if on:
            for k in range(8):
                a = k * 45
                _line(d, _add((hx, y), a, 44), _add((hx, y), a, 62), w=5, fill=(240, 180, 20))
    elif name in ("question", "exclaim"):
        y = hy - r - 70 + 8 * math.sin(t * 5)
        d.text(((hx + 70) * S, y * S), "?" if name == "question" else "!", font=_font(110 * S),
               fill=(230, 60, 60), anchor="mm", stroke_width=6 * S, stroke_fill=INK)
    elif name == "zzz":
        for k in range(3):
            ph = (t * 0.8 + k / 3) % 1
            d.text(((hx + 60 + ph * 70) * S, (hy - 40 - ph * 160) * S), "Z", font=_font(int((40 + k * 14)) * S),
                   fill=(70, 90, 200), anchor="mm")
    elif name == "sweat":
        for k, side in enumerate((-1, 1)):
            ph = (t * 1.4 + k * 0.5) % 1
            x, y = hx + side * (r + 10), hy - r * 0.4 + ph * 60
            _poly(d, [(x, y - 28), (x + 16, y + 10), (x - 16, y + 10)], fill=(120, 190, 255), w=4)
    elif name == "tears":
        for side in (-1, 1):
            ph = (t * 2) % 1
            x, y = hx + side * r * 0.36, hy + ph * 70
            _circle(d, (x, y), 7, fill=(120, 190, 255), outline=None)
    elif name == "stars":
        for k in range(4):
            a = t * 3 + k * math.pi / 2
            x, y = hx + math.cos(a) * (r + 30), hy - r - 10 + math.sin(a) * 18
            _star(d, x, y, 16, (255, 210, 40))
    elif name == "heart":
        y = hy - r - 80 - 10 * abs(math.sin(t * 4))
        _heart(d, hx + 60, y, 30 + 6 * abs(math.sin(t * 6)))
    elif name == "fire":
        for k in range(3):
            fl = 1 + 0.25 * math.sin(t * 12 + k)
            x = hx - 36 + k * 36
            _poly(d, [(x - 16, hy - r - 4), (x + 16, hy - r - 4), (x, hy - r - 4 - 50 * fl)], fill=(250, 110, 30), w=3)
    elif name == "stink":
        for k in range(3):
            x = hx - 50 + k * 50
            pts = [(x + 8 * math.sin(t * 5 + j + k), hy - r - 20 - j * 16) for j in range(5)]
            d.line([(a * S, b * S) for a, b in pts], fill=(110, 170, 60), width=6 * S)
    elif name == "brain":
        y = hy - r - 110 + 6 * math.sin(t * 3)
        for k, (ox, oy) in enumerate(((-22, 0), (22, 0), (-10, -18), (12, -20))):
            _circle(d, (hx + ox, y + oy), 26, fill=(255, 170, 190), w=4)
    elif name == "clock":
        c = (W - 190, 330)
        _circle(d, c, 70, fill=(255, 255, 255), w=7)
        _line(d, c, _add(c, 180 + t * 360 / 4, 50), w=7)
        _line(d, c, _add(c, 180 + t * 30, 34), w=9)
    elif name == "sun":
        c = (W - 170, 320)
        _circle(d, c, 64, fill=(255, 200, 40), outline=None)
        for k in range(10):
            a = k * 36 + t * 20
            _line(d, _add(c, a, 80), _add(c, a, 104), w=8, fill=(255, 170, 30))
    elif name == "moon":
        c = (W - 180, 320)
        _circle(d, c, 60, fill=(250, 240, 190), outline=None)
        _circle(d, (c[0] + 28, c[1] - 16), 52, fill=_BG[0], outline=None)
    elif name == "mosquito":
        a = t * 2.4
        x, y = hx + math.cos(a) * 150, hy - 40 + math.sin(a * 2) * 70
        d.ellipse(((x - 20) * S, (y - 11) * S, (x + 20) * S, (y + 11) * S), fill=INK)
        _line(d, (x + 18, y + 2), (x + 48, y + 14), w=4)
        for k in (-1, 0, 1):
            _line(d, (x + k * 10, y + 8), (x + k * 14, y + 30), w=3)
        wing = 20 + 10 * math.sin(t * 80)
        for side in (-1, 1):
            d.ellipse(((x + side * 14 - 13) * S, (y - wing - 12) * S, (x + side * 14 + 13) * S, (y - 6) * S),
                      fill=(220, 230, 245), outline=(90, 90, 110), width=3 * S)


def _star(d, x, y, r, fill):
    pts = []
    for k in range(10):
        rr = r if k % 2 == 0 else r * 0.45
        a = math.pi / 2 + k * math.pi / 5
        pts.append((x + rr * math.cos(a), y - rr * math.sin(a)))
    _poly(d, pts, fill=fill, w=3)


def _heart(d, x, y, r):
    pts = [(x + r * 16 * math.sin(a) ** 3 / 16, y - r * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a)
                                                       - math.cos(4 * a)) / 16) for a in [i * math.pi / 20 for i in range(41)]]
    _poly(d, pts, fill=(235, 60, 80), w=3)


# ------------------------------------------------------------------ sets
_BG = [(255, 255, 255)]


def draw_set(d, name: str, bg: tuple, t: float):
    _BG[0] = bg
    floor = tuple(max(0, c - 28) for c in bg)
    d.rectangle((0, GROUND * S, W * S, H * S), fill=floor)
    d.line([(0, GROUND * S), (W * S, GROUND * S)], fill=INK, width=6 * S)
    if name == "room" or name == "bedroom":
        d.rectangle((120 * S, 380 * S, 400 * S, 640 * S), fill=(200, 230, 255) if name == "room" else (40, 50, 100),
                    outline=INK, width=6 * S)
        d.line([(260 * S, 380 * S), (260 * S, 640 * S)], fill=INK, width=5 * S)
        d.line([(120 * S, 510 * S), (400 * S, 510 * S)], fill=INK, width=5 * S)
        if name == "bedroom":
            d.rounded_rectangle((640 * S, (GROUND - 120) * S, 1040 * S, GROUND * S), radius=20 * S, fill=(150, 110, 200),
                                outline=INK, width=6 * S)
            d.rounded_rectangle((900 * S, (GROUND - 170) * S, 1030 * S, (GROUND - 110) * S), radius=20 * S,
                                fill=(255, 255, 255), outline=INK, width=5 * S)
    elif name == "outdoor":
        x = 150
        d.rectangle(((x - 16) * S, (GROUND - 260) * S, (x + 16) * S, GROUND * S), fill=(140, 90, 50), outline=INK, width=5 * S)
        sway = 6 * math.sin(t * 1.5)
        d.ellipse(((x - 110 + sway) * S, (GROUND - 420) * S, (x + 110 + sway) * S, (GROUND - 220) * S),
                  fill=(90, 180, 90), outline=INK, width=6 * S)
    elif name == "school":
        d.rectangle((90 * S, 360 * S, 990 * S, 660 * S), fill=(40, 80, 60), outline=(120, 80, 40), width=14 * S)
    elif name == "kitchen":
        d.rectangle((0, (GROUND - 200) * S, 360 * S, GROUND * S), fill=(200, 160, 120), outline=INK, width=6 * S)
        for k in range(2):
            d.ellipse(((60 + k * 160) * S, (GROUND - 216) * S, (140 + k * 160) * S, (GROUND - 200) * S), fill=INK)
    elif name == "hospital":
        d.rectangle((760 * S, 380 * S, 960 * S, 580 * S), fill=(255, 255, 255), outline=INK, width=6 * S)
        d.rectangle((840 * S, 410 * S, 880 * S, 550 * S), fill=(230, 50, 60))
        d.rectangle((790 * S, 460 * S, 930 * S, 500 * S), fill=(230, 50, 60))


# ------------------------------------------------------------------ figure
# Character look v2 (owner, 2026-12-10: "redesign the stick character, add more features"): same stick limbs and
# big round head (the Hindi audience knows them), plus clothes in each character's colour, sleeves, round hands,
# shoes, a ground shadow, bigger eyes with pupils and shine, eyebrows and blush (pipeline/stickman._face).
OUTFIT = {"hero": (58, 124, 230), "mummy": (214, 64, 130), "papa": (104, 116, 134), "doctor": (236, 238, 244),
          "dost": (52, 168, 92), "teacher": (140, 92, 204)}
SKIN = (255, 255, 255)
SHOE = (46, 46, 58)


def _shade(c: tuple, k: float) -> tuple:
    return tuple(max(0, min(255, int(v * k))) for v in c)


def _torso(d, sk: dict, color: tuple, scale: float):
    """A shirt: a rounded trapezoid from the shoulders to the hips, following the body's lean."""
    nx, ny = sk["neck"]
    hx, hy = sk["hip"]
    vx, vy = nx - hx, ny - hy
    ln = math.hypot(vx, vy) or 1.0
    px, py = -vy / ln, vx / ln                     # perpendicular to the spine
    top, bot = 38 * scale, 27 * scale
    nx2, ny2 = nx - vx / ln * 6 * scale, ny - vy / ln * 6 * scale   # just under the chin
    hx2, hy2 = hx + vx / ln * -10 * scale, hy + vy / ln * -10 * scale  # hem a little below the hip joint
    pts = [(nx2 + px * top, ny2 + py * top), (nx2 - px * top, ny2 - py * top),
           (hx2 - px * bot, hy2 - py * bot), (hx2 + px * bot, hy2 + py * bot)]
    d.polygon([(a * S, b * S) for a, b in pts], fill=color, outline=INK, width=int(5 * S))


def _limb_arm(d, sk: dict, side: str, w: float, color: tuple, scale: float, sleeve: float = 0.55):
    sh, el, hn = sk["sh"], sk[side + "e"], sk[side + "h"]
    _line(d, sh, el, w=w)
    _line(d, el, hn, w=w)
    mid = (sh[0] + (el[0] - sh[0]) * sleeve, sh[1] + (el[1] - sh[1]) * sleeve)   # short sleeve
    _line(d, sh, mid, w=w * 2.1)
    _line(d, sh, mid, w=w * 2.1 - 8 * scale, fill=color)
    _circle(d, hn, 12 * scale, fill=SKIN, w=4 * scale)


def _shoe(d, foot: tuple, toward: float, scale: float):
    x, y = foot
    dx = 10 * scale * (1 if toward >= 0 else -1)
    d.ellipse(((x - 20 * scale + dx) * S, (y - 12 * scale) * S, (x + 20 * scale + dx) * S, (y + 8 * scale) * S),
              fill=SHOE, outline=INK, width=int(3 * S))


def draw_figure(d, action: str, expr: str, x: float, t: float, who: str = "hero", mouth: float = 0.0,
                props: list[str] = (), scale: float = 1.0, seed: int = 0, flip: bool = False):
    p = pose_at(action, t)
    if flip:
        for k in ("torso", "head", "la", "lf", "ra", "rf", "ll", "lk", "rl", "rk", "rot"):
            p[k] = -p[k]
    scale *= SCALE
    tg = HAND_TARGETS.get(action, {})
    if flip:
        tg = {("l" if k == "r" else "r"): (ref, -ox, oy) for k, (ref, ox, oy) in tg.items()}
        p["rw"], p["lw"] = p["lw"], p["rw"]
    sk = skeleton(p, scale, tg)
    sk = {k: (vx + x, vy + GROUND - p["dy"] - 4) for k, (vx, vy) in sk.items()}
    if action == "sit":
        hip = sk["hip"]
        d.rectangle(((hip[0] - 70) * S, (hip[1] + 8) * S, (hip[0] + 70) * S, (hip[1] + 30) * S), fill=(160, 110, 70),
                    outline=INK, width=5 * S)
        for side in (-1, 1):
            _line(d, (hip[0] + side * 60, hip[1] + 30), (hip[0] + side * 60, GROUND), w=10, fill=(120, 80, 50))
    w = LINE * scale
    color = OUTFIT.get(who, OUTFIT["hero"])
    front = {side for side, (ref, _, _) in tg.items() if ref == "head" and p.get(side + "w", 0) > 0.3}
    if p["dy"] < 60:  # soft shadow on the ground (shrinks while jumping)
        sw = 70 * scale * max(0.5, 1 - p["dy"] / 160)
        d.ellipse(((sk["hip"][0] - sw) * S, (GROUND - 9) * S, (sk["hip"][0] + sw) * S, (GROUND + 9) * S),
                  fill=_shade(_BG[0], 0.82))
    for a, b in (("hip", "lk"), ("lk", "lf"), ("hip", "rk"), ("rk", "rf")):
        _line(d, sk[a], sk[b], w=w)
    for foot, knee in (("lf", "lk"), ("rf", "rk")):
        _shoe(d, sk[foot], sk[foot][0] - sk[knee][0] + (-1 if flip else 1), scale)
    for side in ("l", "r"):
        if side not in front:
            _limb_arm(d, sk, side, w, color, scale)
    _torso(d, sk, color, scale)
    _circle(d, sk["head"], HEAD_R * scale, fill=SKIN, w=w)
    _features(d, sk, who, t, scale)
    _face(d, sk["head"], HEAD_R * scale, expr, t, mouth, seed)
    for side in sorted(front):  # a hand at the face: a short sleeve so the face stays visible
        _limb_arm(d, sk, side, w, color, scale, sleeve=0.2)
    if action == "mind_blown":
        k = min(1.0, t / 0.4)
        for j in range(10):
            a = j * 36
            _line(d, _add(sk["head"], a, HEAD_R + 20 + 40 * k), _add(sk["head"], a, HEAD_R + 40 + 90 * k), w=8,
                  fill=(250, 120, 30))
    for pr in props:
        _prop(d, pr, sk, t, scale)
    return sk


# ------------------------------------------------------------------ reaction text
@lru_cache(maxsize=64)
def text_font(text: str, size: int) -> ImageFont.FreeTypeFont:
    return _font(size, latin=not re.search("[ऀ-ॿ]", text or ""))


def _reaction_img(text: str, color: tuple) -> Image.Image:
    f = text_font(text, 118 * S)
    box = f.getbbox(text, stroke_width=12 * S)
    img = Image.new("RGBA", (box[2] - box[0] + 40 * S, box[3] - box[1] + 40 * S), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((20 * S - box[0], 20 * S - box[1]), text, font=f, fill=color, stroke_width=12 * S,
                             stroke_fill=INK)
    maxw = (W - 120) * S
    if img.width > maxw:
        img = img.resize((maxw, int(img.height * maxw / img.width)), Image.LANCZOS)
    return img


def _pop(k: float) -> float:
    """0 -> overshoot -> 1 (elastic pop)."""
    if k <= 0:
        return 0.0
    if k >= 1:
        return 1.0
    return 1 + 0.35 * math.sin(k * math.pi * 2.2) * (1 - k) ** 1.5 - (1 - k) ** 3


# ------------------------------------------------------------------ scene
def clean_scene(sc: dict, i: int) -> dict:
    act = sc.get("action") if sc.get("action") in ACTIONS else ("talk" if i else "shock")
    expr = sc.get("expression") if sc.get("expression") in EXPRESSIONS else AUTO_FACE.get(act, "normal")
    props = [p for p in sc.get("props") or [] if p in PROPS][:2] or AUTO_PROPS.get(act, [])
    friend = sc.get("with") if sc.get("with") in FRIENDS else None
    return {"action": act, "expression": expr, "props": props, "set": sc.get("set") if sc.get("set") in SETS else "none",
            "camera": sc.get("camera") if sc.get("camera") in CAMERAS else ("punch" if sc.get("reaction") else "slow_zoom"),
            "reaction": str(sc.get("reaction") or "").strip()[:28], "with": friend,
            "with_action": sc.get("with_action") if sc.get("with_action") in ACTIONS else "talk",
            "with_expression": sc.get("with_expression") if sc.get("with_expression") in EXPRESSIONS else "normal",
            "speaker": sc.get("speaker") if sc.get("speaker") in ("narrator", "hero", "friend") else "narrator",
            **_story_objects(sc)}


def _story_objects(sc: dict) -> dict:
    from . import story_objects as SO
    return SO.clean_objects(sc)


SHOT_SECONDS = 2.3   # top story Shorts cut about every 2.3 s (Ricks Clips: ~28 shots in 66 s); one held picture = swipe
SHOTS = {  # framing: (zoom at start, zoom at end, focus, horizontal drift in px)
    "wide": (1.00, 1.07, "center", 0), "medium": (1.30, 1.38, "body", 0), "close": (1.70, 1.82, "face", 0),
    "pan": (1.22, 1.24, "body", 150), "pull": (1.45, 1.12, "body", 0), "friend": (1.35, 1.42, "friend", 0)}


def shot_plan(seconds: float, idx: int, seed: int, friend: bool = False, objects: bool = False) -> list[tuple[float, str]]:
    """[(start time, framing)] for one scene: a new camera angle about every SHOT_SECONDS, never the same framing
    twice in a row. Deterministic (the audio stage uses the same cuts for its whooshes)."""
    n = max(1, int(round(seconds / SHOT_SECONDS)))
    rng = random.Random(seed * 131 + idx * 7)
    pool = ["wide", "pan"] if objects else ["wide", "medium", "close", "pan", "pull"] + (["friend"] if friend else [])
    first = "medium" if idx == 0 and not objects else rng.choice(pool)
    plan, last = [], None
    for k in range(n):
        kind = first if k == 0 else rng.choice([x for x in pool if x != last])
        plan.append((round(k * seconds / n, 3), kind))
        last = kind
    return plan


def shot_cuts(seconds: float, idx: int, seed: int, friend: bool = False, objects: bool = False) -> list[float]:
    """Cut times inside a scene (not its start), for the sound effects."""
    return [t for t, _ in shot_plan(seconds, idx, seed, friend, objects)[1:]]


@lru_cache(maxsize=8)
def _plate(path: str) -> Image.Image:
    """A painted background, cover-fitted to the supersampled frame and softly blurred (depth of field), so the
    sharp stick figures stand out from it."""
    from PIL import ImageFilter
    img = Image.open(path).convert("RGB")
    tw, th = W * S, H * S
    k = max(tw / img.width, th / img.height)
    img = img.resize((int(img.width * k) + 1, int(img.height * k) + 1), Image.LANCZOS)
    x0, y0 = (img.width - tw) // 2, (img.height - th) // 2
    return img.crop((x0, y0, x0 + tw, y0 + th)).filter(ImageFilter.GaussianBlur(3 * S))


def _subscribe_img(text: str) -> Image.Image:
    f = text_font(text, 64 * S)
    box = f.getbbox(text)
    w, h = box[2] - box[0] + 150 * S, box[3] - box[1] + 56 * S
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=(230, 33, 23), outline=INK, width=5 * S)
    bx, by = 52 * S, h // 2   # a simple bell
    d.pieslice((bx - 26 * S, by - 30 * S, bx + 26 * S, by + 22 * S), 180, 360, fill=(255, 255, 255))
    d.rectangle((bx - 26 * S, by - 4 * S, bx + 26 * S, by + 14 * S), fill=(255, 255, 255))
    d.ellipse((bx - 7 * S, by + 14 * S, bx + 7 * S, by + 28 * S), fill=(255, 255, 255))
    d.text((100 * S - box[0], 28 * S - box[1]), text, font=f, fill=(255, 255, 255))
    return img


def render_scene(spec: dict, seconds: float, words: list[tuple[str, float, float]], out: Path, idx: int,
                 seed: int = 0, reaction_at: float | None = None) -> Path:
    """Render one scene to an mp4 of exactly round(seconds*FPS) frames."""
    n = max(1, int(round(seconds * FPS)))
    rng = random.Random(seed * 31 + idx)
    bg = PALETTE[(seed + idx) % len(PALETTE)]
    plate = spec.get("plate")
    try:
        base = _plate(plate).copy() if plate else None
    except Exception:  # a broken picture file must not lose the scene: it keeps the flat set
        base = None
    plate = plate if base is not None else None
    base = base or Image.new("RGB", (W * S, H * S), bg)
    shots = shot_plan(seconds, idx, seed, bool(spec.get("with")), bool(spec.get("objects")))
    react_t = reaction_at if reaction_at is not None else min(0.35, seconds * 0.25)
    colors = [(255, 236, 60), (255, 255, 255), (120, 255, 160), (255, 140, 180)]
    rcol = colors[rng.randrange(len(colors))]
    tilt = rng.choice((-5, -3, 3, 5))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-frames:v", str(n), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
           str(out)]
    from . import story_objects as SO
    objs = [dict(o) for o in spec.get("objects") or []]
    spec = {**spec, "objects": objs}
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for f in range(n):
            t = f / FPS
            img = base.copy()
            d = ImageDraw.Draw(img)
            if not plate:
                draw_set(d, spec["set"], bg, t)
            speaking = any(a <= t <= b for _, a, b in words)
            mouth = (0.5 + 0.5 * math.sin(t * 28)) if speaking else 0.0
            hero_x, hero_act, hero_flip = W * (0.36 if spec["with"] else 0.5), spec["action"], False
            if objs:  # story objects: the hero walks to / points at / ducks from the thing the line is about
                hero_x, plan_act, hero_flip = SO.hero_plan(objs, spec.get("hero_does", "point"), t, seconds, bool(spec.get("zoom")))
                hero_act = spec["action"] if plan_act == "idle" else plan_act
            if plate:  # contact shadows: the figures stand in the painted world instead of floating on it
                sh = ImageDraw.Draw(img, "RGBA")
                for sx in [hero_x] + ([W * 0.72] if spec["with"] else []):
                    sh.ellipse(((sx - 150) * S, (GROUND - 22) * S, (sx + 150) * S, (GROUND + 26) * S), fill=(0, 0, 0, 75))
            sk = draw_figure(d, hero_act, spec["expression"], hero_x, t, "hero",
                             mouth if spec["speaker"] == "hero" else 0.0, spec["props"], 1.0, seed, flip=hero_flip)
            if spec["with"]:
                draw_figure(d, spec["with_action"], spec["with_expression"], W * 0.72, t + 0.4, spec["with"],
                            mouth if spec["speaker"] == "friend" else 0.0, [], 0.95, seed + 1, flip=True)
            if objs:
                SO.draw_objects(d, spec, t, seconds, sk)
                SO.draw_zoom(d, spec, t, seconds, sk)
            overlays = []  # text on screen is added AFTER the camera move, so a close-up never crops it away
            if spec["reaction"] and t >= react_t:
                k = _pop((t - react_t) / 0.35)
                if k > 0.01:
                    r = _reaction_img(spec["reaction"], rcol)
                    overlays.append((r.resize((max(1, int(r.width * k)), max(1, int(r.height * k))), Image.BILINEAR)
                                     .rotate(tilt, expand=True, resample=Image.BICUBIC), 270))
            sub = spec.get("subscribe")
            if sub and t >= seconds - 2.2:
                k = _pop((t - (seconds - 2.2)) / 0.35)
                if k > 0.01:
                    si = _subscribe_img(sub)
                    overlays.append((si.resize((max(1, int(si.width * k)), max(1, int(si.height * k))), Image.BILINEAR),
                                     1335))  # below the feet, above the captions: never over a face
            # camera: the scene is cut into shots (wide / medium / close / pan / pull), each with its own move
            st = max([x for x in shots if x[0] <= t] or shots[:1])
            nxt = [x[0] for x in shots if x[0] > t]
            u = min(1.0, (t - st[0]) / max(0.1, (nxt[0] if nxt else seconds) - st[0]))
            z0, z1, focus, drift = SHOTS[st[1]]
            head = sk["head"]
            fx, fy = {"center": (W / 2, H * 0.45), "body": (head[0], head[1] + 170), "face": (head[0], head[1] + 40),
                      "friend": (W * 0.72, head[1] + 60)}[focus]
            szoom = z0 + (z1 - z0) * (u * u * (3 - 2 * u))
            fx += drift * (u - 0.5)
            zoom, ox, oy = 1.0, 0.0, 0.0
            if spec["camera"] == "slow_zoom":
                zoom = 1.0 + 0.04 * t / max(seconds, 0.1)
            elif spec["camera"] == "punch" and t >= react_t:
                k = min(1.0, (t - react_t) / 0.12)
                zoom = 1.0 + 0.10 * k
            elif spec["camera"] == "shake" and t >= react_t and t - react_t < 0.5:
                zoom, ox, oy = 1.04, rng.uniform(-14, 14), rng.uniform(-14, 14)
            if objs and not spec.get("zoom") and spec["camera"] in ("slow_zoom", "none"):
                ox_, oy_, _, _ = SO.object_state(dict(objs[0]), t, seconds, None)
                zoom, ox, oy = 1.0 + 0.08 * SO._ease(t / 0.8), (ox_ - W / 2) * 0.25, (oy_ - H * 0.45) * 0.15
            if not (objs and spec.get("zoom")):  # the shot framing multiplies the scene's own punch/shake moves
                ox += (fx - W / 2) * (1 - 1 / szoom) * 1.15
                oy += (fy - H * 0.45) * (1 - 1 / szoom)
                zoom *= szoom
            zoom = max(1.0, zoom + 0.004 * (1 + math.sin(t * 2.0)))  # a breath of movement so no frame is ever static
            cw, ch = W / zoom, H / zoom
            x0 = min(max(0.0, W / 2 + ox - cw / 2), W - cw)
            y0 = min(max(0.0, H * 0.45 + oy - ch * 0.45), H - ch)
            # crop from the 2x drawing, so a 1.8x close-up is still sharp
            frame = img.resize((W, H), Image.BILINEAR, box=(x0 * S, y0 * S, (x0 + cw) * S, (y0 + ch) * S),
                               reducing_gap=None)
            for ov, y in overlays:
                ov = ov.reduce(S)
                frame.paste(ov, (int(W / 2 - ov.width / 2), int(y - ov.height / 2)), ov)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg failed rendering stick-figure scene {idx + 1}")
    finally:
        if proc.poll() is None:
            proc.kill()
    return out


def preview(spec: dict, t: float, path: Path, seed: int = 0, idx: int = 0) -> Path:
    """One still frame (for tests and visual checks)."""
    bg = PALETTE[(seed + idx) % len(PALETTE)]
    img = Image.new("RGB", (W * S, H * S), bg)
    d = ImageDraw.Draw(img)
    draw_set(d, spec["set"], bg, t)
    draw_figure(d, spec["action"], spec["expression"], W * (0.36 if spec["with"] else 0.5), t, "hero", 0, spec["props"],
                1.0, seed)
    if spec["with"]:
        draw_figure(d, spec["with_action"], spec["with_expression"], W * 0.72, t, spec["with"], 0, [], 0.95, seed + 1,
                    flip=True)
    if spec["reaction"]:
        r = _reaction_img(spec["reaction"], (255, 236, 60)).rotate(-4, expand=True, resample=Image.BICUBIC)
        img.paste(r, (int(W * S / 2 - r.width / 2), int(270 * S - r.height / 2)), r)
    img.reduce(S).save(path)
    return path
