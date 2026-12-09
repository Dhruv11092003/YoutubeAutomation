"""Story objects: things that ACT OUT the science on screen, so the hero interacts with the topic instead of standing
still (owner, 2026-12-08: "the stick man does not move much, irrespective of the topic").

A scene can carry up to three objects. Each object is one of OBJECTS (drawn in code, same flat style as the
characters), placed at an anchor, with one MOTION over the scene, an optional on-screen LABEL, and the hero can WALK
to it, POINT at it, HOLD it or DUCK from it. A ZOOM inset (magnifier circle) shows a close-up of one object with a
label: the "what's really happening" moment.

Scene spec additions (validated by clean_objects):
  "objects": [{"kind": "bubble", "at": "hero_hand", "to": "sky", "motion": "float_up", "label": "पतली परत",
               "size": "l", "color": "rainbow"}],
  "hero_does": "point",            # none | walk_to | point | hold | duck | chase | blow
  "zoom": {"object": 0, "label": "दो परतें, दो रोशनियाँ", "detail": "film"}   # optional
"""
from __future__ import annotations

import math
import random

from . import stickman as SM

W, H, S, GROUND, INK = SM.W, SM.H, SM.S, SM.GROUND, SM.INK

OBJECTS = ("bubble", "drop", "rain", "cloud", "sun", "moon", "earth", "wave", "ray", "arrow", "fire", "ice", "snow",
           "mosquito", "bird", "fish", "dog", "ant", "germ", "cell", "molecule", "magnet", "bolt", "ball", "apple",
           "leaf", "tree", "car", "plane", "rocket", "fan", "thermometer", "ear", "eye", "nose", "brain", "heart",
           "bone", "phone", "cup", "clock", "bulb", "spark", "smoke", "wind")
MOTIONS = ("appear", "grow", "shrink", "float_up", "fall", "fly_to", "orbit", "pulse", "pop", "wiggle", "spin", "flow",
           "split", "thin")
HERO_DOES = ("none", "walk_to", "point", "hold", "duck", "chase", "blow")
ANCHORS = {"hero_hand": None, "hero_head": None, "left": (0.18, 0.55), "right": (0.82, 0.55), "center": (0.5, 0.45),
           "sky": (0.5, 0.2), "ground_left": (0.2, 0.92), "ground_right": (0.8, 0.92), "top_left": (0.2, 0.22),
           "top_right": (0.8, 0.22), "far_right": (0.95, 0.5), "far_left": (0.05, 0.5)}
SIZES = {"s": 55, "m": 95, "l": 160, "xl": 240}
COLORS = {"red": (230, 70, 60), "blue": (70, 140, 235), "green": (80, 180, 90), "yellow": (250, 200, 40),
          "orange": (245, 140, 40), "purple": (150, 90, 210), "pink": (240, 120, 170), "brown": (150, 100, 60),
          "grey": (150, 150, 160), "white": (250, 250, 250), "black": (40, 40, 40), "rainbow": None}
DEFAULT_COLOR = {"bubble": "rainbow", "drop": "blue", "rain": "blue", "cloud": "white", "sun": "yellow", "moon": "white",
                 "earth": "blue", "fire": "orange", "ice": "blue", "snow": "white", "germ": "green", "cell": "pink",
                 "leaf": "green", "tree": "green", "apple": "red", "heart": "red", "ball": "orange", "car": "red",
                 "plane": "grey", "rocket": "grey", "bolt": "yellow", "magnet": "red", "smoke": "grey",
                 "thermometer": "red", "brain": "pink", "spark": "yellow", "bird": "black", "fish": "orange",
                 "dog": "brown", "ant": "black", "mosquito": "black", "molecule": "blue", "bone": "white",
                 "wave": "purple", "ray": "yellow", "arrow": "red", "wind": "grey", "cup": "white", "phone": "blue",
                 "clock": "white", "bulb": "yellow", "fan": "grey", "ear": "pink", "eye": "white", "nose": "pink"}
RAINBOW = [(255, 80, 80), (255, 160, 60), (255, 230, 70), (90, 210, 110), (70, 160, 240), (150, 100, 230)]


def _ease(k):
    k = max(0.0, min(1.0, k))
    return k * k * (3 - 2 * k)


def clean_objects(sc: dict) -> dict:
    """Keep only valid objects / motions / anchors (max 3); defaults that always move."""
    objs = []
    for o in (sc.get("objects") or [])[:3]:
        if not isinstance(o, dict) or o.get("kind") not in OBJECTS:
            continue
        at = o.get("at") if o.get("at") in ANCHORS else "center"
        to = o.get("to") if o.get("to") in ANCHORS else None
        motion = o.get("motion") if o.get("motion") in MOTIONS else ("fly_to" if to else "pulse")
        color = o.get("color") if o.get("color") in COLORS else DEFAULT_COLOR.get(o["kind"], "grey")
        objs.append({"kind": o["kind"], "at": at, "to": to, "motion": motion, "color": color,
                     "size": o.get("size") if o.get("size") in SIZES else "m",
                     "label": str(o.get("label") or "").strip()[:22]})
    hero = sc.get("hero_does") if sc.get("hero_does") in HERO_DOES else ("point" if objs else "none")
    zoom = sc.get("zoom") if isinstance(sc.get("zoom"), dict) else None
    if zoom:
        try:
            zi = int(zoom.get("object", 0))
        except (TypeError, ValueError):
            zi = 0
        zoom = ({"object": zi, "label": str(zoom.get("label") or "").strip()[:28],
                 "detail": str(zoom.get("detail") or "")[:20]} if 0 <= zi < len(objs) else None)
    return {"objects": objs, "hero_does": hero, "zoom": zoom}


PROP_OBJECT = {"mosquito": "mosquito", "ice": "ice", "sun": "sun", "moon": "moon", "water": "drop", "bulb": "bulb",
               "phone": "phone", "chai": "cup", "clock": "clock"}


def fill_objects(sc: dict) -> dict:
    """Objects for the storyboard. A scene the writer left bare gets its prop as a moving object (never blocks a
    Short: the old static look is the worst case)."""
    got = {"objects": sc.get("objects") or [], "hero_does": sc.get("hero_does") or "none", "zoom": sc.get("zoom")}
    if got["objects"]:
        return got
    kinds = [PROP_OBJECT[p] for p in sc.get("props") or [] if p in PROP_OBJECT]
    if not kinds:
        return got
    side = "right" if len(sc.get("narration", "")) % 2 else "left"
    return {"objects": [{"kind": kinds[0], "at": side, "motion": "pulse", "color": DEFAULT_COLOR.get(kinds[0], "grey"),
                         "size": "m", "to": None, "label": ""}], "hero_does": "point", "zoom": None}


# ------------------------------------------------------------------ positions & hero behaviour
def anchor_xy(name: str, hero_sk: dict | None, r: float = 0.0) -> tuple[float, float]:
    if name == "hero_hand" and hero_sk:  # just beyond the hand, away from the face
        return hero_sk["rh"][0] + 60 + r, hero_sk["rh"][1] - 40 - r * 0.3
    if name == "hero_head" and hero_sk:
        return hero_sk["head"][0], hero_sk["head"][1] - SM.HEAD_R * SM.SCALE - 90
    fx, fy = ANCHORS.get(name) or (0.5, 0.45)
    return fx * W, 200 + fy * (GROUND - 200)


def hero_home(objs: list[dict], zoom: bool = False) -> float:
    """Stand clear of the objects (and of the zoom inset), never on top of them."""
    xs = [(ANCHORS.get(o["at"]) or (0.5, 0.5))[0] for o in objs if o["at"] not in ("hero_hand", "hero_head")]
    if zoom:  # inset sits upper right: hero left of it, beside (not on) any object on the left
        return W * (0.36 if xs and min(xs) < 0.3 else 0.2)
    if not xs:
        return W * 0.3                                   # object comes out of his hand: leave room on the right
    mid = sum(xs) / len(xs)
    if 0.35 <= mid <= 0.65:
        return W * 0.2
    return W * (0.38 if mid > 0.5 else 0.62)


def hero_plan(objs: list[dict], hero_does: str, t: float, seconds: float,
              zoom: bool = False) -> tuple[float, str, bool]:
    """Where the hero stands (x), which action he plays, and whether he faces left."""
    target = None
    if objs:
        fx = (ANCHORS.get(objs[0].get("to") or objs[0]["at"]) or (0.5, 0.5))[0]
        target = fx * W
    home = hero_home(objs, zoom)
    if hero_does in ("walk_to", "chase") and target is not None:
        k = _ease(t / max(0.8, seconds * 0.6))
        gap = SIZES[objs[0]["size"]] + 110 if hero_does == "walk_to" else 150
        dest = min(max(target - gap, 160), W - 160) if target > home else min(max(target + gap, 160), W - 160)
        x = home + (dest - home) * k
        return x, ("run" if hero_does == "chase" else "walk") if k < 1 else "point", target < x
    if hero_does == "duck":
        return home, "shock" if t < 0.6 else "shiver", False
    if hero_does == "point":
        return home, "point", target is not None and target < home
    if hero_does == "hold":
        return home, "think", False
    if hero_does == "blow":
        return home, "drink", False
    return home, "idle", False


# ------------------------------------------------------------------ object drawing
def _col(o, k=0):
    c = COLORS.get(o["color"])
    return c if c else RAINBOW[k % len(RAINBOW)]


def _draw(d, o: dict, x: float, y: float, r: float, t: float, phase: float):
    kind, c = o["kind"], _col(o)
    lw = 6
    if kind == "bubble":
        thin = o.get("_thin", 0.0)                       # 0 thick film .. 1 about to pop
        bands = 6
        for i in range(bands):                           # swirling rainbow bands that drift down as the film thins
            a0 = (t * 60 + i * 360 / bands + thin * 200) % 360
            col = RAINBOW[(i + int(thin * 6)) % len(RAINBOW)]
            d.arc(((x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S), a0, a0 + 360 / bands, fill=col,
                  width=int((10 + 18 * (1 - thin)) * S))
        d.ellipse(((x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S), outline=INK, width=4 * S)
        d.ellipse(((x - r * 0.55) * S, (y - r * 0.6) * S, (x - r * 0.2) * S, (y - r * 0.3) * S), fill=(255, 255, 255))
    elif kind in ("drop", "rain"):
        n = 1 if kind == "drop" else 7
        for i in range(n):
            ox = 0 if n == 1 else (i - 3) * r * 0.45
            oy = 0 if n == 1 else ((t * 420 + i * 97) % (r * 3)) - r
            px, py = x + ox, y + oy
            SM._poly(d, [(px, py - r * 0.5), (px + r * 0.32, py + r * 0.15), (px - r * 0.32, py + r * 0.15)], fill=c, w=3)
            d.ellipse(((px - r * 0.32) * S, (py - r * 0.05) * S, (px + r * 0.32) * S, (py + r * 0.45) * S), fill=c,
                      outline=INK, width=3 * S)
    elif kind in ("cloud", "smoke"):
        for i, (ox, oy, rr) in enumerate(((-0.5, 0.1, 0.45), (0, -0.15, 0.55), (0.5, 0.1, 0.45))):
            dx = math.sin(t * 1.5 + i) * r * 0.05
            SM._circle(d, (x + ox * r + dx, y + oy * r), rr * r, fill=c, w=4)
    elif kind in ("sun", "spark"):
        SM._circle(d, (x, y), r * 0.55, fill=c, w=4)
        for k in range(10):
            a = k * 36 + t * 40
            SM._line(d, SM._add((x, y), a, r * 0.7), SM._add((x, y), a, r * (0.95 + 0.1 * math.sin(t * 6))), w=7, fill=c)
    elif kind == "moon":
        SM._circle(d, (x, y), r * 0.6, fill=(250, 240, 190), w=4)
        SM._circle(d, (x + r * 0.28, y - r * 0.15), r * 0.5, fill=SM._BG[0], outline=None)
    elif kind == "earth":
        SM._circle(d, (x, y), r * 0.7, fill=(70, 140, 235), w=5)
        for i in range(3):
            ox = ((t * 30 + i * 70) % (r * 1.4)) - r * 0.7
            d.ellipse(((x + ox - r * 0.25) * S, (y - r * 0.3 + i * r * 0.25) * S, (x + ox + r * 0.1) * S,
                       (y - r * 0.1 + i * r * 0.25) * S), fill=(80, 180, 90))
    elif kind == "wave":
        for k in range(3):
            rr = r * (0.4 + ((t * 0.9 + k / 3) % 1) * 0.9)
            d.arc(((x - rr) * S, (y - rr) * S, (x + rr) * S, (y + rr) * S), -40, 40, fill=c, width=7 * S)
    elif kind in ("ray", "arrow"):
        ln = r * 2
        tip = (x + ln * 0.5, y)
        SM._line(d, (x - ln * 0.5, y), tip, w=10, fill=c)
        SM._poly(d, [tip, (tip[0] - 34, tip[1] - 22), (tip[0] - 34, tip[1] + 22)], fill=c, w=3)
    elif kind == "fire":
        for k in range(3):
            fl = 1 + 0.25 * math.sin(t * 12 + k)
            px = x + (k - 1) * r * 0.35
            SM._poly(d, [(px - r * 0.25, y + r * 0.4), (px + r * 0.25, y + r * 0.4), (px, y + r * 0.4 - r * fl)],
                     fill=c, w=3)
    elif kind in ("ice", "snow"):
        if kind == "ice":
            d.rounded_rectangle(((x - r * 0.5) * S, (y - r * 0.5) * S, (x + r * 0.5) * S, (y + r * 0.5) * S),
                                radius=int(r * 0.15 * S), fill=(210, 240, 255), outline=(70, 140, 200), width=5 * S)
        else:
            for k in range(6):
                SM._line(d, (x, y), SM._add((x, y), k * 60 + t * 30, r * 0.5), w=5, fill=(120, 170, 230))
    elif kind in ("germ", "cell"):
        SM._circle(d, (x, y), r * 0.5, fill=c, w=5)
        if kind == "germ":
            for k in range(8):
                a = k * 45 + math.sin(t * 5) * 8
                SM._line(d, SM._add((x, y), a, r * 0.5), SM._add((x, y), a, r * 0.72), w=5, fill=INK)
        else:
            SM._circle(d, (x + r * 0.1, y - r * 0.05), r * 0.18, fill=(150, 60, 120), outline=None)
        for e in (-1, 1):
            SM._circle(d, (x + e * r * 0.17, y - r * 0.1), r * 0.07, fill=INK, outline=None)
    elif kind == "molecule":
        pts = [(x, y), (x - r * 0.5, y + r * 0.3), (x + r * 0.5, y + r * 0.3)]
        for p in pts[1:]:
            SM._line(d, pts[0], p, w=6)
        for i, p in enumerate(pts):
            SM._circle(d, p, r * (0.3 if i == 0 else 0.2), fill=(230, 70, 60) if i == 0 else (250, 250, 250), w=4)
    elif kind == "magnet":
        d.arc(((x - r * 0.5) * S, (y - r * 0.5) * S, (x + r * 0.5) * S, (y + r * 0.5) * S), 180, 360, fill=c,
              width=int(r * 0.3 * S))
    elif kind == "bolt":
        SM._poly(d, [(x, y - r * 0.7), (x - r * 0.3, y + r * 0.05), (x, y + r * 0.05), (x - r * 0.1, y + r * 0.7),
                     (x + r * 0.3, y - r * 0.1), (x, y - r * 0.1)], fill=c, w=4)
    elif kind in ("ball", "apple"):
        SM._circle(d, (x, y), r * 0.5, fill=c, w=5)
        if kind == "apple":
            SM._line(d, (x, y - r * 0.5), (x + 6, y - r * 0.75), w=6, fill=(110, 70, 40))
    elif kind in ("leaf", "tree"):
        if kind == "tree":
            d.rectangle(((x - r * 0.1) * S, y * S, (x + r * 0.1) * S, (y + r * 0.8) * S), fill=(140, 90, 50))
        sway = math.sin(t * 2) * r * 0.05
        d.ellipse(((x - r * 0.55 + sway) * S, (y - r * 0.6) * S, (x + r * 0.55 + sway) * S, (y + r * 0.2) * S),
                  fill=c, outline=INK, width=5 * S)
    elif kind in ("car", "plane", "rocket"):
        if kind == "car":
            d.rounded_rectangle(((x - r * 0.8) * S, (y - r * 0.25) * S, (x + r * 0.8) * S, (y + r * 0.2) * S),
                                radius=12 * S, fill=c, outline=INK, width=5 * S)
            for e in (-0.45, 0.45):
                SM._circle(d, (x + e * r, y + r * 0.25), r * 0.17, fill=INK, outline=None)
        else:
            d.ellipse(((x - r * 0.8) * S, (y - r * 0.18) * S, (x + r * 0.8) * S, (y + r * 0.18) * S), fill=c,
                      outline=INK, width=5 * S)
            if kind == "plane":
                SM._poly(d, [(x - r * 0.1, y), (x + r * 0.2, y - r * 0.6), (x + r * 0.35, y)], fill=c, w=4)
            else:
                SM._poly(d, [(x - r * 0.8, y), (x - r * 1.2, y - r * 0.1 + math.sin(t * 20) * 6), (x - r * 1.2, y + r * 0.1)],
                         fill=(250, 140, 40), w=3)
    elif kind == "fan":
        SM._circle(d, (x, y), r * 0.12, fill=INK, outline=None)
        for k in range(3):
            a = k * 120 + t * 720
            SM._poly(d, [(x, y), SM._add((x, y), a - 10, r * 0.7), SM._add((x, y), a + 10, r * 0.7)], fill=c, w=3)
    elif kind == "thermometer":
        d.rounded_rectangle(((x - r * 0.12) * S, (y - r * 0.7) * S, (x + r * 0.12) * S, (y + r * 0.4) * S),
                            radius=int(r * 0.12 * S), fill=(255, 255, 255), outline=INK, width=4 * S)
        lvl = 0.3 + 0.6 * (0.5 + 0.5 * math.sin(t * 2))
        d.rectangle(((x - r * 0.06) * S, (y + r * 0.4 - r * 1.0 * lvl) * S, (x + r * 0.06) * S, (y + r * 0.4) * S),
                    fill=c)
        SM._circle(d, (x, y + r * 0.5), r * 0.2, fill=c, w=4)
    elif kind in ("ear", "nose", "eye", "brain", "heart", "bone"):
        if kind == "eye":
            d.ellipse(((x - r * 0.6) * S, (y - r * 0.35) * S, (x + r * 0.6) * S, (y + r * 0.35) * S),
                      fill=(255, 255, 255), outline=INK, width=5 * S)
            SM._circle(d, (x + math.sin(t * 2) * r * 0.15, y), r * 0.2, fill=(70, 120, 200), w=4)
        elif kind == "heart":
            SM._heart(d, x, y, r * 0.55 * (1 + 0.08 * max(0, math.sin(t * 7))))
        elif kind == "brain":
            for ox, oy in ((-0.25, 0), (0.25, 0), (-0.1, -0.2), (0.12, -0.22)):
                SM._circle(d, (x + ox * r, y + oy * r), r * 0.32, fill=c, w=4)
        elif kind == "bone":
            SM._line(d, (x - r * 0.5, y), (x + r * 0.5, y), w=int(r * 0.2), fill=(245, 240, 225))
            for e in (-0.5, 0.5):
                SM._circle(d, (x + e * r, y - r * 0.1), r * 0.14, fill=(245, 240, 225), w=4)
                SM._circle(d, (x + e * r, y + r * 0.1), r * 0.14, fill=(245, 240, 225), w=4)
        else:  # ear / nose: a big friendly shape
            d.ellipse(((x - r * 0.35) * S, (y - r * 0.55) * S, (x + r * 0.35) * S, (y + r * 0.55) * S),
                      fill=c, outline=INK, width=5 * S)
            SM._arc(d, (x, y), r * 0.22, 100, 300, w=5)
    elif kind in ("mosquito", "bird", "fish", "dog", "ant"):
        r *= 1.5
        flap = math.sin(t * (40 if kind in ("mosquito", "ant") else 10)) * r * 0.3
        d.ellipse(((x - r * 0.45) * S, (y - r * 0.22) * S, (x + r * 0.45) * S, (y + r * 0.22) * S), fill=c,
                  outline=INK, width=4 * S)
        if kind in ("mosquito", "bird"):
            for e in (-1, 1):
                d.ellipse(((x + e * r * 0.1 - r * 0.2) * S, (y - r * 0.25 - abs(flap)) * S,
                           (x + e * r * 0.1 + r * 0.2) * S, (y - r * 0.05) * S),
                          fill=(225, 235, 245) if kind == "mosquito" else c, outline=INK, width=3 * S)
        if kind == "fish":
            SM._poly(d, [(x - r * 0.4, y), (x - r * 0.75, y - r * 0.25 + flap * 0.3), (x - r * 0.75, y + r * 0.25)],
                     fill=c, w=3)
        if kind == "dog":
            for e in (-0.3, 0.3):
                SM._line(d, (x + e * r, y + r * 0.2), (x + e * r + math.sin(t * 12) * 8, y + r * 0.55), w=8)
            SM._circle(d, (x + r * 0.5, y - r * 0.2), r * 0.25, fill=c, w=4)
        SM._circle(d, (x + r * 0.35, y - r * 0.05), max(4, r * 0.06), fill=INK, outline=None)
    elif kind == "phone":
        d.rounded_rectangle(((x - r * 0.3) * S, (y - r * 0.55) * S, (x + r * 0.3) * S, (y + r * 0.55) * S),
                            radius=int(r * 0.08 * S), fill=c, outline=INK, width=5 * S)
        d.rectangle(((x - r * 0.22) * S, (y - r * 0.42) * S, (x + r * 0.22) * S, (y + r * 0.4) * S),
                    fill=(200 + int(40 * math.sin(t * 5)), 230, 255))
    elif kind == "cup":
        SM._poly(d, [(x - r * 0.4, y - r * 0.4), (x + r * 0.4, y - r * 0.4), (x + r * 0.3, y + r * 0.4),
                     (x - r * 0.3, y + r * 0.4)], fill=c, w=5)
        SM._arc(d, (x + r * 0.42, y), r * 0.18, 270, 90, w=5)
        for k in range(2):
            SM._arc(d, (x - r * 0.1 + k * r * 0.2, y - r * 0.6 - math.sin(t * 3 + k) * 8), r * 0.12, 180, 360, w=4,
                    fill=(150, 150, 150))
    elif kind == "clock":
        SM._circle(d, (x, y), r * 0.55, fill=(255, 255, 255), w=6)
        SM._line(d, (x, y), SM._add((x, y), t * 360 / 4, r * 0.42), w=6)
        SM._line(d, (x, y), SM._add((x, y), t * 30, r * 0.28), w=8)
    elif kind == "bulb":
        glow = 0.5 + 0.5 * math.sin(t * 5)
        SM._circle(d, (x, y - r * 0.1), r * (0.5 + 0.05 * glow), fill=(255, 230, 90), w=5)
        d.rectangle(((x - r * 0.18) * S, (y + r * 0.35) * S, (x + r * 0.18) * S, (y + r * 0.6) * S), fill=(150, 150, 160),
                    outline=INK, width=4 * S)
    elif kind == "wind":
        for k in range(3):
            ox = ((t * 300 + k * 90) % (r * 2)) - r
            SM._arc(d, (x + ox, y - r * 0.3 + k * r * 0.3), r * 0.35, 200, 340, w=6, fill=(150, 160, 175))


def _label(d, text: str, x: float, y: float, k: float):
    if not text or k <= 0:
        return
    f = SM.text_font(text, int(44 * S))
    box = f.getbbox(text)
    w, h = (box[2] - box[0]) / S + 40, (box[3] - box[1]) / S + 26
    d.rounded_rectangle(((x - w / 2) * S, (y - h / 2) * S, (x + w / 2) * S, (y + h / 2) * S), radius=18 * S,
                        fill=(30, 30, 34), outline=(255, 214, 64), width=3 * S)
    d.text((x * S, y * S), text, font=f, fill=(255, 236, 120), anchor="mm")


def object_state(o: dict, t: float, seconds: float, hero_sk: dict | None) -> tuple[float, float, float, bool]:
    """(x, y, radius, visible) for an object at time t."""
    r = SIZES[o["size"]]
    x0, y0 = anchor_xy(o["at"], hero_sk, r)
    x1, y1 = anchor_xy(o["to"], hero_sk, r) if o.get("to") else (x0, y0)
    k = _ease(t / max(0.6, seconds * 0.75))
    m = o["motion"]
    x, y = x0, y0
    if m in ("fly_to", "flow"):
        x, y = x0 + (x1 - x0) * k, y0 + (y1 - y0) * k + math.sin(t * 6) * 12
    elif m == "float_up":
        x, y = x0 + math.sin(t * 2) * 25, y0 - 380 * k
    elif m == "fall":
        x, y = x0, y0 + (min(GROUND - 40, y0 + 600) - y0) * (k * k)
    elif m == "orbit":
        x, y = x0 + math.cos(t * 2.2) * 220, y0 + math.sin(t * 2.2) * 90
    elif m == "wiggle":
        x = x0 + math.sin(t * 9) * 18
    if m == "grow":
        r *= 0.35 + 0.65 * k
    elif m == "shrink":
        r *= 1 - 0.6 * k
    elif m == "pulse":
        r *= 1 + 0.08 * math.sin(t * 6)
    elif m == "appear":
        r *= _ease(t / 0.35)
    elif m == "spin":
        y += math.sin(t * 4) * 6
    o["_thin"] = k if m in ("thin", "pop") else 0.0
    visible = not (m == "pop" and k >= 0.92)
    return x, y, r, visible


def draw_objects(d, spec: dict, t: float, seconds: float, hero_sk: dict | None):
    for i, o in enumerate(spec.get("objects") or []):
        x, y, r, vis = object_state(o, t, seconds, hero_sk)
        if vis:
            _draw(d, o, x, y, r, t, i)
            if o.get("label"):
                _label(d, o["label"], x, y - r - 50, (t - 0.3) * 3)
        elif o["motion"] == "pop":                       # burst into droplets
            kk = min(1.0, (t / max(0.6, seconds * 0.75) - 0.92) / 0.08 + (t - seconds * 0.69) * 2)
            for j in range(10):
                a = j * 36
                p = SM._add((x, y), a, r * (0.6 + 0.9 * min(1.0, max(0.0, kk))))
                SM._circle(d, p, 9, fill=RAINBOW[j % 6], outline=None)


def draw_zoom(d, spec: dict, t: float, seconds: float, hero_sk: dict | None):
    """Magnifier circle with a close-up of one object and a label: the 'what's really happening' moment."""
    z = spec.get("zoom")
    if not z or not spec.get("objects"):
        return
    o = dict(spec["objects"][z["object"]])
    k = _ease((t - seconds * 0.25) / 0.4)
    if k <= 0:
        return
    cx, cy, R = W * 0.6, 560, 270 * k
    d.ellipse(((cx - R) * S, (cy - R) * S, (cx + R) * S, (cy + R) * S), fill=(252, 250, 244), outline=INK, width=8 * S)
    if o["kind"] == "bubble" and z.get("detail") in ("film", "", None):
        # cross-section of a thin film: two surfaces, light bouncing off both
        top, bot = cy - 40 * k, cy + 40 * k * (1 - 0.6 * _ease((t - seconds * 0.5) / 0.8))
        for yy in (top, bot):
            SM._line(d, (cx - R * 0.8, yy), (cx + R * 0.8, yy), w=8, fill=(120, 170, 230))
        for j, (yy, col) in enumerate(((top, RAINBOW[0]), (bot, RAINBOW[4]))):
            sx = cx - R * 0.55 + j * 30
            SM._line(d, (sx - 80, cy - R * 0.6), (sx, yy), w=6, fill=(250, 200, 40))
            SM._line(d, (sx, yy), (sx + 80, cy - R * 0.6), w=6, fill=col)
    else:
        o["size"] = "xl"
        _draw(d, o, cx, cy, 200 * k, t, 0)
    _label(d, z.get("label", ""), cx, cy + R + 60, (t - seconds * 0.25 - 0.3) * 3)
    SM._line(d, (cx + R * 0.7, cy + R * 0.7), (cx + R * 1.05, cy + R * 1.05), w=22, fill=INK)


PROMPT_GUIDE = f"""VISUALS (most important for keeping viewers): every scene must SHOW the idea with moving story objects
that the hero interacts with, never just the hero standing there. Per scene add:
  "objects": up to 3 of {{"kind": one of {", ".join(OBJECTS)},
              "at": one of {", ".join(ANCHORS)}, "to": an anchor (for fly_to/flow), "motion": one of {", ".join(MOTIONS)},
              "label": a 1-3 word on-screen label or "", "size": s|m|l|xl, "color": red|blue|green|yellow|orange|purple|pink|brown|grey|white|black|rainbow}}
  "hero_does": one of {", ".join(HERO_DOES)} (what the hero does WITH the object)
  "zoom": optional {{"object": index, "label": "what is really happening, 2-5 words"}} on the explanation scene:
          a magnifier close-up of that object.
Rules: the objects must be the actual things in the line (the bubble, the rain, the mosquito, the sound wave...);
something must move in every scene; use "zoom" on the scene that states the main fact."""
