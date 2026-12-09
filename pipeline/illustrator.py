"""Full-screen AI illustrations, one per scene (the main visual of a Short).

Providers, tried in order (all free):
  1. Cloudflare Workers AI, FLUX.1-schnell  (CLOUDFLARE_ACCOUNT_ID + CLOUDFLARE_API_TOKEN; best quality,
     a daily free allowance of roughly 100+ images)
  2. Pollinations (no account; community service; a small logo strip is cropped away)
  3. AI Horde (no account; volunteer GPUs; slow queue, used only if the others fail)

Style: a clearly STYLISED animated-film look (expressive characters, vivid cinematic lighting). Never
photorealistic people: that keeps videos out of YouTube's "realistic altered or synthetic content" disclosure
rule, avoids the uncanny valley, and gives the channel a recognisable look. The model's output licence
(FLUX.1-schnell, Apache-2.0) allows commercial use; every picture is logged in the asset manifest as an
original AI-generated illustration.
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import hashlib
import io
import random
import re
import time
import urllib.parse
from pathlib import Path

import requests
from PIL import Image

from . import log
from .settings import ROOT, secret

L = log.get(__name__)
CACHE = ROOT / ".cache" / "illustrations"
STYLE = ("stylized 3D animated film still, expressive cartoon characters with exaggerated features, vivid "
         "cinematic lighting, rich saturated colors, strong single focal subject, one single continuous scene "
         "(not a collage, no panels, no split screen), clean composition with space at the bottom third, depth "
         "of field, NOT photorealistic, no text, no letters, no words, no logos, no watermark")
NEGATIVE = ("photorealistic, photo, real person, celebrity, collage, grid, panels, split screen, text, watermark, "
            "logo, gore, blood, nudity")
W, H = 768, 1344  # 9:16; upscaled by the renderer


class IllustrationUnavailable(RuntimeError):
    pass


def _key(prompt: str, seed: int) -> str:
    return hashlib.sha256(f"{prompt}|{seed}|{STYLE}".encode()).hexdigest()[:24]


def _cloudflare(prompt: str, seed: int) -> Image.Image | None:
    acc, tok = secret("CLOUDFLARE_ACCOUNT_ID"), secret("CLOUDFLARE_API_TOKEN")
    if not (acc and tok):
        return None
    r = requests.post(f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell",
                      headers={"Authorization": f"Bearer {tok}"},
                      json={"prompt": prompt[:2000], "steps": 6}, timeout=90)  # schema: prompt + steps only
    if r.status_code == 429:
        L.warning("Cloudflare image allowance used up for today; using the next provider")
        return None
    if r.status_code >= 400:
        if r.status_code in (401, 403):
            _DISABLED.add("cloudflare")
        raise RuntimeError(f"Cloudflare {r.status_code}: {r.text[:300]}")
    img = Image.open(io.BytesIO(base64.b64decode(r.json()["result"]["image"]))).convert("RGB")
    return _to_portrait(img)


def _pollinations(prompt: str, seed: int) -> Image.Image | None:
    url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt[:1500])
           + f"?width={W}&height={H}&model=flux&nologo=true&seed={seed}&negative={urllib.parse.quote(NEGATIVE)}")
    r = requests.get(url, timeout=150)
    r.raise_for_status()
    if not r.headers.get("content-type", "").startswith("image"):
        raise RuntimeError("no image returned")
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    return img.crop((0, 0, img.width, int(img.height * 0.93)))  # remove the logo strip at the bottom


def _horde(prompt: str, seed: int, timeout: int = 900) -> Image.Image | None:
    base = "https://aihorde.net/api/v2"
    hdr = {"apikey": secret("HORDE_API_KEY") or "0000000000", "Client-Agent": "hidden-mind:2.0:anonymous"}
    r = requests.post(f"{base}/generate/async", headers=hdr, timeout=30, json={
        "prompt": f"{prompt[:1200]} ### {NEGATIVE}", "models": ["Flux.1-Schnell fp8 (Compact)"], "nsfw": False,
        "censor_nsfw": True, "r2": True,
        "params": {"width": 576, "height": 1024, "steps": 4, "n": 1, "sampler_name": "k_euler", "cfg_scale": 1,
                   "seed": str(seed)}})
    r.raise_for_status()
    rid = r.json()["id"]
    t0 = time.time()
    while time.time() - t0 < timeout:
        time.sleep(8)
        s = requests.get(f"{base}/generate/check/{rid}", timeout=30).json()
        if s.get("done"):
            g = requests.get(f"{base}/generate/status/{rid}", timeout=30).json()["generations"][0]
            data = requests.get(g["img"], timeout=60).content if str(g["img"]).startswith("http") else base64.b64decode(g["img"])
            return Image.open(io.BytesIO(data)).convert("RGB")
        if s.get("faulted") or s.get("is_possible") is False:
            return None
    requests.delete(f"{base}/generate/status/{rid}", timeout=20)
    return None


def _to_portrait(img: Image.Image) -> Image.Image:
    """Centre-crop to 9:16 (FLUX on Cloudflare returns squares; the subject is centred)."""
    target = 9 / 16
    if img.width / img.height > target:
        w = int(img.height * target)
        x = (img.width - w) // 2
        img = img.crop((x, 0, x + w, img.height))
    return img


PROVIDERS = (("cloudflare", _cloudflare), ("pollinations", _pollinations))
_DISABLED: set[str] = set()   # providers that refused this run (quota/payment): not retried until the next run
BUDGET_SECONDS = 480          # a video never waits longer than this for pictures


def _save(img: Image.Image, prompt: str, seed: int, out_dir: Path) -> Path:
    key = _key(prompt, seed)
    CACHE.mkdir(parents=True, exist_ok=True)
    img.save(CACHE / f"{key}.jpg", quality=94)
    dest = out_dir / f"ill_{key}.jpg"
    img.save(dest, quality=94)
    return dest


def _cached(prompt: str, seed: int, out_dir: Path) -> Path | None:
    key = _key(prompt, seed)
    c = CACHE / f"{key}.jpg"
    if not c.exists():
        return None
    dest = out_dir / f"ill_{key}.jpg"
    dest.write_bytes(c.read_bytes())
    return dest


SOFTEN = {r"\bvictims?\b": "person", r"\b(blood|bloody|gore|wound\w*)\b": "", r"\b(kill\w*|dead|death|dying|corpse)\b": "gone",
          r"\b(naked|nude|undress\w*|lingerie|sexy|kiss\w*)\b": "", r"\b(child|children|kid|kids|girl|boy)\b": "person",
          r"\b(weapon|gun|knife)\b": "object", r"\b(starv\w*|suffer\w*|tortur\w*|abuse\w*)\b": "struggling"}


def soften(prompt: str) -> str:
    """Rewrite words that image safety filters commonly misread (a psychology story about a 'victim' is not NSFW)."""
    for pat, rep in SOFTEN.items():
        prompt = re.sub(pat, rep, prompt, flags=re.I)
    prompt = re.sub(r"\b(\w+)( \1\b)+", r"\1", prompt, flags=re.I)
    return re.sub(r"\s{2,}", " ", prompt)


def _try_provider(name: str, fn, prompt: str, seed: int, _retry: bool = True) -> Image.Image | None:
    if name in _DISABLED:
        return None
    try:
        img = fn(prompt, seed)
        if img is not None and min(img.size) >= 400:
            return img
    except Exception as exc:
        msg = str(exc)
        if any(c in msg for c in ("402", "429", "Payment Required", "Too Many")):
            _DISABLED.add(name)
            L.warning(f"{name} refused ({msg[:60]}); not using it again this run")
        elif _retry and re.search(r"nsfw|safety|flagged|inappropriate", msg, re.I):
            L.info(f"{name} flagged a prompt as unsafe; retrying with softened wording")
            return _try_provider(name, fn, soften(prompt), seed, _retry=False)
        else:
            L.warning(f"illustration via {name} failed ({msg[:120]})")
    return None


def illustrate(scene_prompt: str, art_direction: str, seed: int, out_dir: Path) -> tuple[Path, str]:
    """One picture through the fast providers (no slow queue). Raises if none worked."""
    res = illustrate_all([scene_prompt], art_direction, seed, out_dir, budget=120, use_horde=False)
    if res[0][0] is None:
        raise IllustrationUnavailable(res[0][1])
    return res[0]


def _horde_batch(jobs: dict[int, tuple[str, int]], deadline: float) -> dict[int, Image.Image]:
    """Submit every remaining picture to AI Horde at once and collect what finishes before the deadline."""
    base = "https://aihorde.net/api/v2"
    hdr = {"apikey": secret("HORDE_API_KEY") or "0000000000", "Client-Agent": "hidden-mind:2.0:anonymous"}
    ids, done = {}, {}
    for i, (prompt, seed) in jobs.items():
        try:
            r = requests.post(f"{base}/generate/async", headers=hdr, timeout=30, json={
                "prompt": f"{prompt[:1200]} ### {NEGATIVE}", "models": ["Flux.1-Schnell fp8 (Compact)"], "nsfw": False,
                "censor_nsfw": True, "r2": True, "params": {"width": 576, "height": 1024, "steps": 4, "n": 1,
                                                             "sampler_name": "k_euler", "cfg_scale": 1, "seed": str(seed)}})
            r.raise_for_status()
            ids[i] = r.json()["id"]
        except Exception as exc:
            L.warning(f"AI Horde submit failed: {str(exc)[:80]}")
    while ids and time.time() < deadline:
        time.sleep(10)
        for i, rid in list(ids.items()):
            try:
                st = requests.get(f"{base}/generate/check/{rid}", timeout=30).json()
                if st.get("done"):
                    g = requests.get(f"{base}/generate/status/{rid}", timeout=30).json()["generations"][0]
                    data = requests.get(g["img"], timeout=60).content if str(g["img"]).startswith("http") else base64.b64decode(g["img"])
                    done[i] = Image.open(io.BytesIO(data)).convert("RGB")
                    del ids[i]
                elif st.get("faulted") or st.get("is_possible") is False:
                    del ids[i]
            except Exception:
                continue
    for rid in ids.values():  # out of time: free the queue slots
        try:
            requests.delete(f"{base}/generate/status/{rid}", timeout=20)
        except Exception:
            pass
    return done


def illustrate_all(prompts: list[str], art_direction: str, seed: int, out_dir: Path, workers: int = 3,
                   budget: float = BUDGET_SECONDS, use_horde: bool = True,
                   style: str | None = None) -> list[tuple[Path | None, str]]:
    """Every scene's picture within a fixed time budget. Scenes without a picture return (None, reason) and the
    caller falls back to licensed footage or an original graphic: a video never hangs on an image service."""
    out_dir.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + budget
    style = STYLE if style is None else style  # backgrounds (pipeline/plates.py) bring their own style
    full = [". ".join(x for x in (p, art_direction, style) if x) for p in prompts]
    seeds = [seed + i * 17 for i in range(len(prompts))]
    results: list[tuple[Path | None, str]] = [(None, "pending")] * len(prompts)
    for i, (fp, sd) in enumerate(zip(full, seeds)):
        c = _cached(fp, sd, out_dir)
        if c:
            results[i] = (c, "cache")
    for name, fn in PROVIDERS:
        todo = [i for i, r in enumerate(results) if r[0] is None]
        if not todo or name in _DISABLED or time.time() > deadline:
            continue
        def one(i, name=name, fn=fn):
            if time.time() > deadline or name in _DISABLED:
                return i, None
            return i, _try_provider(name, fn, full[i], seeds[i])
        with cf.ThreadPoolExecutor(max_workers=workers) as ex:
            for i, img in ex.map(lambda k: one(k), todo):
                if img is not None:
                    results[i] = (_save(img, full[i], seeds[i], out_dir), name)
    todo = [i for i, r in enumerate(results) if r[0] is None]
    if todo and use_horde and time.time() < deadline - 60:
        L.info(f"{len(todo)} picture(s) left; trying AI Horde until the budget runs out")
        for i, img in _horde_batch({i: (full[i], seeds[i]) for i in todo}, deadline).items():
            results[i] = (_save(img, full[i], seeds[i], out_dir), "horde")
    return [(p, n) if p else (None, "no illustration provider produced a picture in time") for p, n in results]


def video_seed(production_id: str) -> int:
    """One seed per video keeps its pictures stylistically consistent."""
    return int(hashlib.sha256(production_id.encode()).hexdigest(), 16) % 1_000_000 + random.Random(production_id).randint(0, 999)
