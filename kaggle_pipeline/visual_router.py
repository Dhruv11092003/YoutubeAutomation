"""Visual router for the Blender channels: one shot every 2-3 s, each with its own visual mode.

Modes (per shot; chosen from the scene director's idea, the beat's visual.mode, the
channel's visuals.beat_modes, then visuals.default_mode):

  parallax_25d  (default) A Blender Cycles keyframe still is rendered for the shot, Depth
                Anything V2 Small (Apache-2.0, fp16) estimates its depth, and the frames are a
                depth-masked push/pull/pan (near pixels move more than far ones) with looping
                alpha particles (dust, embers, fog, sparks, snow) on top.
  blender_3d    A fully animated Cycles shot (camera move + hero animation). Used for the hook
                and the loop by default.
  ai_video_hook Image-to-video (LTX-Video 0.9.8 or Wan 2.2 5B, fp16, Euler, 20-25 steps) from
                the shot's keyframe, only inside the first ~4 s. Off by default; any failure
                (OOM, download, licence gate) falls back to parallax_25d.

All Blender work (animated shots and stills) happens in ONE headless Blender run; Blender
exits before any PyTorch model loads, and gpu.SLOT keeps one heavy model at a time.
"""
from __future__ import annotations

import json
import math
import random
import subprocess
import zlib
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np

from . import gpu, schemas

MODES = schemas.VISUAL_MODES
MOTIONS = ["push_in", "pan_left", "rise", "pull_out", "pan_right", "drift"]
# A beat with fewer picture ideas than shots: the extra shots re-frame the same idea, so the picture still changes.
REFRAME = ["close-up on the key detail", "wide shot showing the whole scene", "seen from a low angle",
           "seen from above"]
DEPTH_MODEL = "depth-anything/Depth-Anything-V2-Small-hf"   # Apache-2.0; Base/Large are CC-BY-NC
NONCOMMERCIAL_DEPTH = ("depth-anything-v2-base", "depth-anything-v2-large")


# ------------------------------------------------------------------ shot planning

def beat_windows(timing: dict[str, Any]) -> list[tuple[float, float]]:
    """Each beat's on-screen window: from its narration start to the next beat's (0 and the end at the edges)."""
    segs, total = timing["segments"], float(timing["duration"])
    starts = [0.0] + [float(s["start"]) for s in segs[1:]]
    ends = starts[1:] + [total]
    return list(zip(starts, ends))


def split_window(a: float, b: float, hi: float) -> list[tuple[float, float]]:
    """Cut [a, b) into equal pieces no longer than `hi` seconds."""
    length = max(0.0, b - a)
    n = max(1, math.ceil(length / hi - 1e-6))
    step = length / n
    return [(round(a + k * step, 3), round(a + (k + 1) * step, 3)) for k in range(n)]


def reframe(image: str, repeat: int) -> str:
    return image if repeat <= 0 or not image else f"{image.rstrip('.')}, {REFRAME[(repeat - 1) % len(REFRAME)]}"


def uses_images(channel: dict[str, Any]) -> bool:
    """True when each shot's keyframe is an AI picture (image_gen.py) instead of a Blender still."""
    return (channel.get("visuals") or {}).get("keyframe_source") == "ai_image"


def mode_for(role: str, idea: dict[str, Any], beat_visual: dict[str, Any], vis_cfg: dict[str, Any],
             start: float) -> str:
    mode = idea.get("mode") or beat_visual.get("mode") or (vis_cfg.get("beat_modes") or {}).get(role) \
        or vis_cfg.get("default_mode", "parallax_25d")
    if mode not in MODES:
        mode = "parallax_25d"
    allowed = vis_cfg.get("allowed_modes")
    if allowed and mode not in allowed:          # e.g. a CPU session allows only parallax_25d
        mode = "parallax_25d" if "parallax_25d" in allowed else allowed[0]
    if mode == "blender_3d" and vis_cfg.get("keyframe_source") == "ai_image":
        mode = "parallax_25d"   # pictures, not the 3D-prop template
    if mode == "ai_video_hook":
        hook = vis_cfg.get("ai_video_hook") or {}
        if not hook.get("enabled") or start >= float(hook.get("max_seconds", 4)):
            mode = "parallax_25d"
    return mode


def plan_shots(script: dict[str, Any], timing: dict[str, Any], channel: dict[str, Any],
               scene: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Every shot with its time window, mode, camera, hero, motion and particles."""
    vis_cfg = channel.get("visuals") or {}
    lo, hi = (vis_cfg.get("shot_seconds") or [2.0, 3.0])[:2]
    cameras = list(channel.get("blender", {}).get("cameras") or schemas.BLENDER_CAMERAS[:5])
    particles = list(vis_cfg.get("particles") or ["dust"])
    rnd = random.Random(zlib.crc32(script.get("id", "x").encode()))
    scene_beats = (scene or {}).get("beats") or []
    shots: list[dict[str, Any]] = []
    angle = rnd.randrange(0, 360)
    for bi, (beat, (a, b)) in enumerate(zip(script["beats"], beat_windows(timing))):
        bv = beat.get("visual", {})
        ideas = (scene_beats[bi].get("shots") if bi < len(scene_beats) else None) or []
        pieces = split_window(a, b, float(hi))
        for k, (s0, s1) in enumerate(pieces):
            idea = ideas[k % len(ideas)] if ideas else {}
            base = cameras.index(bv["camera"]) if bv.get("camera") in cameras else 0
            cam = idea.get("camera") or cameras[(base + k) % len(cameras)]
            angle = (angle + 47 + 31 * k) % 360
            mode = mode_for(beat["role"], idea, bv, vis_cfg, s0)
            shots.append({
                "index": len(shots), "beat": bi, "role": beat["role"], "start": s0, "end": s1, "mode": mode,
                "camera": cam if cam in schemas.BLENDER_CAMERAS else "dolly_in",
                "hero": idea.get("hero") or bv.get("hero", "orb"),
                "mood": idea.get("mood") or bv.get("mood", "calm"),
                "label": bv.get("label", "") if (k == 0 and channel.get("language") == "en") else "",
                "angle0": angle,
                "motion": idea.get("motion") or MOTIONS[(bi + k) % len(MOTIONS)],
                "particles": idea.get("particles") or bv.get("particles") or particles[(bi + k) % len(particles)],
                "focus": idea.get("focus", ""),
                "image": reframe((idea.get("image") or bv.get("setting") or beat.get("text", "")).strip(),
                                 k // max(1, len(ideas))),
            })
    if len(shots) > 1:  # seamless loop: the last shot returns to the first shot's framing
        first, last = shots[0], shots[-1]
        last.update({"camera": first["camera"], "angle0": first["angle0"], "hero": first["hero"],
                     "image": first["image"]})
    _ = lo
    return shots


def blender_plan(shots: list[dict[str, Any]], channel: dict[str, Any], out_dir: Path, seed: int) -> dict[str, Any]:
    """The plan blender_scene_builder.py reads: animated frames for blender_3d, one still otherwise."""
    fps = int(channel["video"]["fps"])
    bl, vis = channel.get("blender", {}), channel.get("visuals") or {}
    out = []
    for s in shots:
        a = int(round(s["start"] * fps))
        b = max(a + 1, int(round(s["end"] * fps)) - 1)
        out.append({"index": s["index"], "frame_start": a, "frame_end": b, "camera": s["camera"], "hero": s["hero"],
                    "label": s["label"], "mood": s["mood"], "angle0": s["angle0"], "role": s["role"],
                    "still": s["mode"] != "blender_3d", "still_t": 0.3})
    props = {k: v for k, v in (vis.get("prop_meshes") or {}).items() if v and Path(v).exists()}
    return {"fps": fps, "width": channel["video"]["width"], "height": channel["video"]["height"],
            "render_scale": bl.get("render_scale", 0.6), "samples": bl.get("samples", 16),
            "still_scale": vis.get("still_scale", 0.85), "still_samples": vis.get("still_samples", 48),
            "frame_step": bl.get("frame_step", 1), "denoise": bl.get("denoise", True),
            "palette": bl.get("palette", "cool_dusk"), "template": bl.get("template", ""),
            "prop_meshes": props, "seed": seed, "out_dir": str(out_dir), "shots": out}


# ------------------------------------------------------------------ scene director (Kimi K3)

SCENE_SYSTEM = ("You are the director of a stylised low-poly 3D animation studio making vertical YouTube Shorts. "
                "You turn narration beats into shot lists for a Blender template. Return JSON only.")


def scene_prompt(script: dict[str, Any], channel: dict[str, Any]) -> str:
    beats = [{"beat": i, "role": b["role"], "text": b["text"], "hero": b.get("visual", {}).get("hero")}
             for i, b in enumerate(script["beats"])]
    return ("For each beat give 1-4 shot ideas; the picture changes every 2-3 seconds, so long beats need more "
            "ideas. Each idea picks what the camera sees next.\n"
            f"cameras: {', '.join(schemas.BLENDER_CAMERAS)}\nheroes (3D props): {', '.join(schemas.BLENDER_HEROES)}\n"
            f"motion (2.5D move on the still): push_in, pull_out, pan_left, pan_right, rise, drift\n"
            f"particles: {', '.join(schemas.PARTICLES)}\nmood: calm, tense, wonder, warm, dramatic\n"
            "mode: parallax_25d for most shots; blender_3d only where real motion matters (max 3 per Short).\n"
            "The hero must literally show what the sentence says. Vary heroes and cameras; the last beat's first "
            "idea repeats the first beat's first idea so the Short loops.\n"
            f"Beats: {json.dumps(beats, ensure_ascii=False)}\n"
            'Return {"palette": "cool_dusk|warm_sunset", "beats": [{"shots": [{"camera", "hero", "mood", "mode", '
            '"motion", "particles", "focus": "what is in frame, <= 12 words"}]}]} with one entry per beat.')


IMAGE_SYSTEM = ("You are the art director of an animated explainer studio making vertical YouTube Shorts. For every "
                "line of narration you describe the exact picture an illustrator must paint so a viewer instantly sees "
                "what is being said. Return JSON only.")


def image_prompt(script: dict[str, Any], channel: dict[str, Any]) -> str:
    beats = [{"beat": i, "role": b["role"], "text": b["text"]} for i, b in enumerate(script["beats"])]
    lang = "Hindi" if channel.get("language") == "hi" else "English"
    return ("The picture changes every 2-3 seconds, so give each beat 1-4 shots (about one shot per 2.5 s of "
            "narration, roughly 3 words per second). For every shot write `image`: a concrete, literal description "
            "of ONE picture (20-60 words, in English) of exactly what that part of the sentence says: who or what is "
            "in frame, what they are doing, where, and the camera framing (close-up, wide, from above...). Name real "
            "objects and people, not abstractions; for an idea that cannot be photographed (a feeling, a brain "
            "process, a number), show a clear visual metaphor of it that a viewer would still connect to the words. "
            "Consecutive shots of one beat show different moments or angles, never the same picture twice. "
            "There is NO named or recurring character: the narration speaks to \"you\", so show what happens the way "
            "3D \"what happens if\" explainers do: the object, body part or process itself (a cutaway, an x-ray "
            "view, a giant scale, an object in action), or the viewer's own point of view. A person appears only "
            "when the line is about them, as an anonymous ordinary adult (often seen from behind, or just hands), "
            "never with a name. Close-ups of cells, molecules, machines or places show no person. Leave `cast` "
            "empty unless the SAME anonymous person must look the same across shots (then one short look line). "
            "Family friendly: no blood, injuries, gore, weapons or real brands; no text, labels, numbers or "
            "letters inside the picture. The last beat's first shot repeats the first beat's first shot so the Short "
            f"loops.\nNarration language: {lang}.\nBeats: {json.dumps(beats, ensure_ascii=False)}\n"
            'Return {"cast": "...", "beats": [{"shots": [{"image": "...", "mood": "calm|tense|wonder|warm|dramatic", '
            '"motion": "push_in|pull_out|pan_left|pan_right|rise|drift"}]}]} with one entry per beat.')


def direct_images(llm: Any, script: dict[str, Any], channel: dict[str, Any], log: Callable[[str], None] = print
                  ) -> dict[str, Any] | None:
    """One literal picture description per shot; None (each beat's own setting/text is used) on failure."""
    from .script_engine import ask
    try:
        data = ask(llm, IMAGE_SYSTEM, image_prompt(script, channel), task="scene")
    except Exception as exc:
        log(f"[scene] image director failed, using each beat's own description: {type(exc).__name__}")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("beats"), list):
        return None
    for beat in data["beats"]:
        if isinstance(beat, dict):
            beat["shots"] = [s for s in beat.get("shots") or [] if isinstance(s, dict)
                             and not schemas.validate(s, schemas.IMAGE_SHOT)]
    data["beats"] = [b if isinstance(b, dict) and b.get("shots") else {"shots": [{"image": t["text"]}]}
                     for b, t in zip(data["beats"], script["beats"])]
    errors = schemas.validate(data, schemas.IMAGE_PLAN)
    if errors or len(data["beats"]) != len(script["beats"]):
        log(f"[scene] image director output rejected ({errors[:2] or 'beat count mismatch'}); using each beat's "
            "own description")
        return None
    return data


def direct_scene(llm: Any, script: dict[str, Any], channel: dict[str, Any], log: Callable[[str], None] = print
                 ) -> dict[str, Any] | None:
    """Kimi-driven shot ideas for the Blender template; None (deterministic plan) on any failure."""
    if llm is None:
        return None
    if uses_images(channel):
        return direct_images(llm, script, channel, log)
    from .script_engine import ask
    try:
        data = ask(llm, SCENE_SYSTEM, scene_prompt(script, channel), task="scene")
    except Exception as exc:
        log(f"[scene] director failed, using the default shot plan: {type(exc).__name__}")
        return None
    if not isinstance(data, dict):
        return None
    for beat in data.get("beats", []) if isinstance(data.get("beats"), list) else []:
        if not isinstance(beat, dict):
            continue
        beat["shots"] = [s for s in beat.get("shots", []) if isinstance(s, dict)
                         and not schemas.validate(s, schemas.SCENE_SHOT)]
        if not beat["shots"]:
            beat["shots"] = [{"camera": "dolly_in", "hero": "orb"}]
    errors = schemas.validate(data, schemas.SCENE_PLAN)
    if errors or len(data.get("beats", [])) != len(script["beats"]):
        log(f"[scene] director output rejected ({errors[:2] or 'beat count mismatch'}); using the default plan")
        return None
    blocked = sum(1 for b in data["beats"] for s in b["shots"] if s.get("mode") == "blender_3d")
    if blocked > 3:  # keep the expensive animated shots rare
        for b in data["beats"][1:-1]:
            for s in b["shots"]:
                s["mode"] = "parallax_25d"
    return data


# ------------------------------------------------------------------ depth + 2.5D parallax

def heuristic_depth(h: int, w: int) -> np.ndarray:
    """Fallback depth (1 = near): ground near the bottom, a bump where the hero usually stands."""
    y = np.linspace(0, 1, h)[:, None]
    x = np.linspace(-1, 1, w)[None, :]
    ground = 0.25 + 0.6 * y ** 1.5
    hero = 0.55 * np.exp(-((x / 0.35) ** 2 + ((y - 0.5) / 0.18) ** 2))
    return np.clip(np.maximum(ground, hero), 0, 1).astype(np.float32)


def load_depth_model(model_id: str = DEPTH_MODEL):
    if any(bad in model_id.lower() for bad in NONCOMMERCIAL_DEPTH):
        raise ValueError(f"{model_id} is CC-BY-NC; use Depth-Anything-V2-Small (Apache-2.0)")
    from transformers import pipeline  # type: ignore
    torch = gpu.torch_or_none()
    if torch is not None and torch.cuda.is_available():
        return pipeline("depth-estimation", model=model_id, device=0, torch_dtype=torch.float16)
    return pipeline("depth-estimation", model=model_id, device=-1)


def estimate_depth(image: np.ndarray, model_id: str = DEPTH_MODEL, log: Callable[[str], None] = print,
                   use_model: bool = True) -> np.ndarray:
    """Relative depth in [0, 1], 1 = nearest. Falls back to heuristic_depth without the model."""
    h, w = image.shape[:2]
    if use_model:
        try:
            from PIL import Image
            pipe = gpu.SLOT.get(f"depth:{model_id}", lambda: load_depth_model(model_id), heavy=False)
            out = pipe(Image.fromarray(image))
            d = np.asarray(out["depth"].resize((w, h)), dtype=np.float32)
            d = (d - d.min()) / max(1e-6, d.max() - d.min())   # DA-V2 depth maps: bright = near
            return d
        except Exception as exc:
            log(f"[parallax] depth model unavailable ({type(exc).__name__}: {str(exc)[:120]}); heuristic depth")
    return heuristic_depth(h, w)


def smooth(x: np.ndarray, passes: int = 2) -> np.ndarray:
    """Cheap box blur (keeps depth edges from tearing)."""
    for _ in range(passes):
        x = (x + np.roll(x, 1, 0) + np.roll(x, -1, 0) + np.roll(x, 1, 1) + np.roll(x, -1, 1)) / 5.0
    return x


def bilinear(img: np.ndarray, mx: np.ndarray, my: np.ndarray) -> np.ndarray:
    """Sample img at float coordinates (edge clamped). cv2.remap when installed, numpy otherwise."""
    try:
        import cv2  # type: ignore
        return cv2.remap(img, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REFLECT)
    except ImportError:
        pass
    h, w = img.shape[:2]
    mx = np.clip(mx, 0, w - 1.001)
    my = np.clip(my, 0, h - 1.001)
    x0, y0 = mx.astype(np.int32), my.astype(np.int32)
    fx, fy = (mx - x0)[..., None], (my - y0)[..., None]
    a = img[y0, x0].astype(np.float32)
    b = img[y0, x0 + 1].astype(np.float32)
    c = img[y0 + 1, x0].astype(np.float32)
    d = img[y0 + 1, x0 + 1].astype(np.float32)
    top = a + (b - a) * fx
    bot = c + (d - c) * fx
    return np.clip(top + (bot - top) * fy, 0, 255).astype(np.uint8)


def camera_at(motion: str, t: float, strength: float = 1.0) -> tuple[float, float, float]:
    """(zoom, dx, dy) for progress t in [0, 1]; dx/dy are fractions of the frame."""
    e = t * t * (3 - 2 * t)
    s = strength
    if motion == "push_in":
        return 1.0 + 0.10 * s * e, 0.0, -0.01 * s * e
    if motion == "pull_out":
        return 1.10 - 0.10 * s * e, 0.0, 0.0
    if motion == "pan_left":
        return 1.05, 0.035 * s * (1 - 2 * e), 0.0
    if motion == "pan_right":
        return 1.05, -0.035 * s * (1 - 2 * e), 0.0
    if motion == "rise":
        return 1.05 + 0.03 * s * e, 0.0, 0.03 * s * (1 - 2 * e)
    return 1.03 + 0.03 * s * e, 0.012 * s * math.sin(e * math.pi), 0.0   # drift


class Particles:
    """Looping alpha particles drawn procedurally (seamless: positions wrap around the frame)."""

    LOOKS = {  # count per megapixel, radius px, rgb, alpha, velocity px/s (x, y)
        "dust": (55, (1.5, 4.0), (255, 244, 220), (0.25, 0.6), (6, -10)),
        "embers": (30, (2.0, 5.0), (255, 150, 60), (0.45, 0.9), (8, -60)),
        "sparks": (25, (1.5, 3.0), (255, 220, 120), (0.6, 1.0), (30, -90)),
        "snow": (60, (2.0, 5.5), (255, 255, 255), (0.5, 0.9), (10, 45)),
        "fog": (5, (60.0, 130.0), (210, 220, 235), (0.05, 0.12), (12, 0)),
    }

    def __init__(self, kind: str, w: int, h: int, seed: int = 0):
        self.kind = kind if kind in self.LOOKS else "none"
        self.w, self.h = w, h
        if self.kind == "none":
            return
        per_mp, (r0, r1), rgb, (a0, a1), (vx, vy) = self.LOOKS[self.kind]
        rng = np.random.default_rng(seed)
        n = max(3, int(per_mp * w * h / 1e6))
        self.pos = rng.uniform([0, 0], [w, h], size=(n, 2))
        self.rad = rng.uniform(r0, r1, n) * (w / 1080)
        self.alpha = rng.uniform(a0, a1, n)
        self.vel = np.stack([rng.normal(vx, abs(vx) * 0.6 + 2, n), rng.normal(vy, abs(vy) * 0.4 + 2, n)], 1) * (w / 1080)
        self.phase = rng.uniform(0, 2 * np.pi, n)
        self.rgb = np.array(rgb, np.float32)

    def draw(self, frame: np.ndarray, t: float) -> np.ndarray:
        if self.kind == "none":
            return frame
        out = frame.astype(np.float32)
        pos = (self.pos + self.vel * t) % [self.w, self.h]
        for (x, y), r, a, ph in zip(pos, self.rad, self.alpha, self.phase):
            flick = a * (0.75 + 0.25 * math.sin(ph + 3.0 * t))
            r_i = int(math.ceil(r * 2.5))
            x0, x1 = max(0, int(x) - r_i), min(self.w, int(x) + r_i + 1)
            y0, y1 = max(0, int(y) - r_i), min(self.h, int(y) + r_i + 1)
            if x1 <= x0 or y1 <= y0:
                continue
            yy, xx = np.mgrid[y0:y1, x0:x1]
            m = (flick * np.exp(-(((xx - x) ** 2 + (yy - y) ** 2) / (2 * r * r))))[..., None]
            out[y0:y1, x0:x1] = out[y0:y1, x0:x1] * (1 - m) + self.rgb * m
        return np.clip(out, 0, 255).astype(np.uint8)


def parallax_frames(image: np.ndarray, depth: np.ndarray, n_frames: int, motion: str = "push_in",
                    particles: str = "dust", seed: int = 0, strength: float = 1.0, fps: int = 30) -> Iterator[np.ndarray]:
    """Depth-masked camera move over one still: near pixels move (and zoom) more than far ones."""
    h, w = image.shape[:2]
    d = smooth(depth.astype(np.float32), 3)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w / 2.0, h / 2.0
    near = 0.35 + 0.65 * d          # how strongly each pixel follows the camera
    parallax = (d - 0.5)            # near pixels shift one way, far pixels the other
    fx = Particles(particles, w, h, seed)
    for i in range(n_frames):
        t = i / max(1, n_frames - 1)
        zoom, dx, dy = camera_at(motion, t, strength)
        z = 1.0 + (zoom - 1.0) * near
        sx = (xx - cx) / z + cx - dx * w * (0.6 + 0.8 * parallax)
        sy = (yy - cy) / z + cy - dy * h * (0.6 + 0.8 * parallax)
        frame = bilinear(image, sx, sy)
        yield fx.draw(frame, i / fps)


def read_image(path: Path, size: tuple[int, int]) -> np.ndarray:
    from PIL import Image
    img = Image.open(path).convert("RGB")
    w, h = size
    if img.size != (w, h):   # cover-fit, then centre-crop
        scale = max(w / img.width, h / img.height)
        img = img.resize((max(w, round(img.width * scale)), max(h, round(img.height * scale))), Image.LANCZOS)
        left, top = (img.width - w) // 2, (img.height - h) // 2
        img = img.crop((left, top, left + w, top + h))
    return np.asarray(img, dtype=np.uint8)


def write_frames(frames: Iterator[np.ndarray], out: Path, fps: int, size: tuple[int, int], crf: int = 16,
                 preset: str = "veryfast") -> Path:
    w, h = size
    proc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                             "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                             "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    try:
        for f in frames:
            proc.stdin.write(np.ascontiguousarray(f).tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed writing {out.name}")
    return out


def render_parallax(key: Path, out: Path, duration: float, fps: int, size: tuple[int, int], motion: str,
                    particles: str, seed: int, depth_model: str = DEPTH_MODEL, use_model: bool = True,
                    log: Callable[[str], None] = print, crf: int = 16) -> Path:
    image = read_image(key, size)
    depth = estimate_depth(image, depth_model, log, use_model=use_model)
    n = max(2, int(round(duration * fps)))
    return write_frames(parallax_frames(image, depth, n, motion, particles, seed, fps=fps), out, fps, size, crf)


# ------------------------------------------------------------------ AI video hook (optional)

def render_ai_hook(key: Path, out: Path, duration: float, fps: int, size: tuple[int, int], prompt: str,
                   cfg: dict[str, Any], seed: int, log: Callable[[str], None] = print) -> Path:
    """Image-to-video for the hook (fp16 + CPU offload so it fits a 16 GB T4). Raises on failure."""
    torch = gpu.torch_or_none()
    if torch is None or not torch.cuda.is_available():
        raise RuntimeError("ai_video_hook needs a CUDA GPU")
    import diffusers  # type: ignore
    from PIL import Image
    model = cfg.get("model", "Lightricks/LTX-Video-0.9.8-dev")

    def load():
        pipe = diffusers.DiffusionPipeline.from_pretrained(model, torch_dtype=torch.float16)
        try:  # Euler (flow matching) sampler, as both LTX-Video and Wan 2.2 support
            pipe.scheduler = diffusers.FlowMatchEulerDiscreteScheduler.from_config(pipe.scheduler.config)
        except Exception:
            pass
        pipe.enable_model_cpu_offload()
        if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
            pipe.vae.enable_tiling()
        return pipe

    name = f"aivideo:{model}"
    pipe = gpu.SLOT.get(name, load, heavy=True)
    try:
        gen_fps = 24
        frames = 8 * math.ceil(min(duration, float(cfg.get("max_seconds", 4))) * gen_fps / 8) + 1
        w, h = (480, 832) if size[1] > size[0] else (832, 480)
        image = Image.open(key).convert("RGB").resize((w, h), Image.LANCZOS)
        result = pipe(image=image, prompt=prompt, negative_prompt="blurry, distorted, text, watermark, low quality",
                      width=w, height=h, num_frames=frames, num_inference_steps=int(cfg.get("steps", 22)),
                      generator=torch.Generator(device="cuda").manual_seed(seed))
        clip = [np.asarray(f.convert("RGB").resize(size, Image.LANCZOS)) for f in result.frames[0]]
        tmp = out.with_suffix(".raw.mp4")
        write_frames(iter(clip), tmp, gen_fps, size)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(tmp), "-vf", f"fps={fps},tpad=stop_mode=clone:stop_duration=5",
                        "-t", f"{duration:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                        "-pix_fmt", "yuv420p", str(out)], check=True)
        tmp.unlink(missing_ok=True)
        return out
    finally:
        gpu.SLOT.release(name)   # heavy: never keep it next to the next item's models


# ------------------------------------------------------------------ assembling the visual track

def concat(clips: list[Path], out: Path) -> Path:
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{p}'\n" for p in clips), encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:v", "libx264",
                    "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", "-an", str(out)], check=True)
    return out


def make_keyframes(shots: list[dict[str, Any]], shot_dirs: list[Path], channel: dict[str, Any], gen: Any,
                   cast: str = "", seed: int = 0, size: tuple[int, int] = (768, 1344),
                   log: Callable[[str], None] = print) -> dict[str, int]:
    """An AI picture (key.png) for every shot. A shot whose picture fails reuses the nearest earlier (or
    later) picture of the same beat; with no picture for a whole beat the item fails, because a wrong
    picture is worse than a late video."""
    style = (channel.get("visuals") or {}).get("image_style", "")
    made: dict[int, Path] = {}
    cache: dict[str, Path] = {}
    for shot, d in zip(shots, shot_dirs):
        key = d / "key.png"
        if key.exists() and key.stat().st_size > 0:     # resumed run
            made[shot["index"]] = key
            continue
        prompt = gen.prompt(shot["image"], style, cast)
        if prompt in cache:                              # e.g. the loop shot repeats the first one
            key.parent.mkdir(parents=True, exist_ok=True)
            key.write_bytes(cache[prompt].read_bytes())
            made[shot["index"]] = key
            continue
        try:
            who = gen.generate(prompt, key, size[0], size[1], seed + shot["index"])
            made[shot["index"]] = key
            cache[prompt] = key
            log(f"[image] shot {shot['index']} ({who}): {shot['image'][:90]}")
        except Exception as exc:
            log(f"[image] shot {shot['index']} failed: {str(exc)[:200]}")
    for shot, d in zip(shots, shot_dirs):
        if shot["index"] in made:
            continue
        same = [s for s in shots if s["beat"] == shot["beat"] and s["index"] in made]
        if not same:
            raise RuntimeError(f"no picture for beat {shot['beat']} ({shot['image'][:80]!r}); not making a video "
                               "with unrelated pictures")
        near = min(same, key=lambda s: abs(s["index"] - shot["index"]))
        d.mkdir(parents=True, exist_ok=True)
        (d / "key.png").write_bytes(made[near["index"]].read_bytes())
        made[shot["index"]] = d / "key.png"
    return dict(getattr(gen, "used", {}) or {})


def render_shots(shots: list[dict[str, Any]], plan: dict[str, Any], shot_dirs: list[Path], channel: dict[str, Any],
                 out: Path, *, script: dict[str, Any] | None = None, log: Callable[[str], None] = print,
                 use_depth_model: bool = True) -> Path:
    """Turn the Blender output (frames or a still per shot) into the final silent visual track."""
    from .blender_renderer import encode_dir
    vis = channel.get("visuals") or {}
    fps = int(channel["video"]["fps"])
    size = (int(channel["video"]["width"]), int(channel["video"]["height"]))
    clips, counts = [], {m: 0 for m in MODES}
    for shot, bshot, d in zip(shots, plan["shots"], shot_dirs):
        dur = (bshot["frame_end"] - bshot["frame_start"] + 1) / fps
        clip = d / "clip.mp4"
        seed = int(plan.get("seed", 0)) + shot["index"]
        mode = shot["mode"]
        if mode == "ai_video_hook":
            try:
                text = script["beats"][shot["beat"]]["text"] if script else shot.get("focus", "")
                prompt = (f"stylised low-poly 3D animation, {shot.get('focus') or shot['hero']}, {shot['mood']} mood, "
                          f"smooth cinematic camera move. {text}")
                render_ai_hook(d / "key.png", clip, dur, fps, size, prompt, vis.get("ai_video_hook") or {}, seed, log)
            except Exception as exc:
                log(f"[visual] ai_video_hook failed for shot {shot['index']} ({type(exc).__name__}: "
                    f"{str(exc)[:160]}); using parallax_25d")
                mode = "parallax_25d"
        if mode == "parallax_25d":
            render_parallax(d / "key.png", clip, dur, fps, size, shot["motion"], shot["particles"], seed,
                            vis.get("depth_model", DEPTH_MODEL), use_model=use_depth_model, log=log)
        elif mode == "blender_3d":
            encode_dir(d, clip, fps=fps, step=int(plan.get("frame_step", 1)), size=size, duration=dur)
        counts[mode] += 1
        clips.append(clip)
    gpu.SLOT.release_all()   # depth model out before the next stage loads anything
    log(f"[visual] {len(clips)} shots: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v))
    return concat(clips, out)
