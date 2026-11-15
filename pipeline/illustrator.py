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
                      json={"prompt": prompt[:2000], "steps": 6, "seed": seed}, timeout=90)
    if r.status_code == 429:
        L.warning("Cloudflare image allowance used up for today; using the next provider")
        return None
    r.raise_for_status()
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


PROVIDERS = (("cloudflare", _cloudflare), ("pollinations", _pollinations), ("horde", _horde))


def illustrate(scene_prompt: str, art_direction: str, seed: int, out_dir: Path) -> tuple[Path, str]:
    """Return (image path, provider name). Cached by prompt+seed so a resumed run costs nothing."""
    prompt = f"{scene_prompt}. {art_direction}. {STYLE}"
    out_dir.mkdir(parents=True, exist_ok=True)
    key = _key(prompt, seed)
    cached = CACHE / f"{key}.jpg"
    if cached.exists():
        dest = out_dir / f"ill_{key}.jpg"
        dest.write_bytes(cached.read_bytes())
        return dest, "cache"
    last = None
    for name, fn in PROVIDERS:
        for attempt in range(2):
            try:
                img = fn(prompt, seed + attempt)
                if img is None:
                    break
                if min(img.size) < 400:
                    raise RuntimeError(f"image too small {img.size}")
                CACHE.mkdir(parents=True, exist_ok=True)
                img.save(cached, quality=94)
                dest = out_dir / f"ill_{key}.jpg"
                img.save(dest, quality=94)
                return dest, name
            except Exception as exc:
                last = exc
                L.warning(f"illustration via {name} failed ({str(exc)[:120]})")
                time.sleep(2 + attempt * 3)
    raise IllustrationUnavailable(f"no illustration provider worked: {last}")


def illustrate_all(prompts: list[str], art_direction: str, seed: int, out_dir: Path, workers: int = 3) -> list[tuple[Path | None, str]]:
    """Generate every scene's picture in parallel. A failed picture returns (None, reason)."""
    def one(i_p):
        i, p = i_p
        try:
            return illustrate(p, art_direction, seed + i * 17, out_dir)
        except Exception as exc:
            return None, str(exc)[:200]
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(one, enumerate(prompts)))


def video_seed(production_id: str) -> int:
    """One seed per video keeps its pictures stylistically consistent."""
    return int(hashlib.sha256(production_id.encode()).hexdigest(), 16) % 1_000_000 + random.Random(production_id).randint(0, 999)
