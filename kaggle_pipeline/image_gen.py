"""One picture per shot from free text-to-image APIs, tried in order until one works.

Providers (config/factory.yaml `images.providers`, first that works wins):

  cloudflare   Workers AI FLUX.1 [schnell] (Apache-2.0 weights; outputs free for commercial use).
               Free daily allowance, no card. Secrets CLOUDFLARE_ACCOUNT_ID + CLOUDFLARE_API_TOKEN
               (an API token with the "Workers AI" permission). Square 1024 px output.
  huggingface  FLUX.1 [schnell] through Hugging Face Inference with the existing HF_TOKEN. The free
               monthly credit is small, so it is a fallback.
  pollinations No key: one picture every ~45 s per network (POLLINATIONS_TOKEN, optional, lifts it).

A provider that refuses (no key, quota, 4xx) is skipped for the rest of the session; a timeout or
5xx is retried once and then skipped for that picture only. Every picture is checked to really be
an image of a sensible size before it is saved.
"""
from __future__ import annotations

import base64
import io
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import requests

from . import secret_store

NO_TEXT = "no text, no letters, no words, no captions, no watermark, no logo"


class ImageError(RuntimeError):
    pass


class BadRequest(ImageError):
    """The provider rejected this request as invalid: asking it again will not help."""


class ProviderDown(ImageError):
    """This provider cannot be used for the rest of the session (no key, quota, forbidden)."""


# Words that image safety filters misread (pipeline/illustrator.py SOFTEN): Cloudflare flagged a Hindi background
# prompt as NSFW in the W13 test. One retry with these replaced, as the old pipeline did.
SOFTEN = {r"\bvictims?\b": "person", r"\b(blood|bloody|gore|wound\w*)\b": "", r"\b(kill\w*|dead|death|dying|corpse)\b": "gone",
          r"\b(naked|nude|undress\w*|lingerie|sexy|kiss\w*|bare|skin)\b": "", r"\b(child|children|kid|kids|girl|boy)\b": "person",
          r"\b(weapon|gun|knife)\b": "object", r"\b(starv\w*|suffer\w*|tortur\w*|abuse\w*)\b": "struggling"}
FLAGGED = re.compile(r"nsfw|safety|flagged|inappropriate", re.I)


def soften(prompt: str) -> str:
    for pat, rep in SOFTEN.items():
        prompt = re.sub(pat, rep, prompt, flags=re.I)
    prompt = re.sub(r"\b(\w+)( \1\b)+", r"\1", prompt, flags=re.I)
    return re.sub(r"\s{2,}", " ", prompt).strip()


def check_image(data: bytes, min_side: int = 256) -> bytes:
    from PIL import Image
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception as exc:
        raise ImageError(f"not an image ({type(exc).__name__})") from exc
    if min(img.size) < min_side:
        raise ImageError(f"image too small {img.size}")
    return data


def crop_bottom(data: bytes, share: float) -> bytes:
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img = img.crop((0, 0, img.width, max(1, round(img.height * (1 - share)))))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def http_error(name: str, r: requests.Response) -> ImageError:
    text = (r.text or "")[:200].replace("\n", " ")
    if r.status_code in (401, 402, 403, 404, 410, 429):   # 410: the free model was retired
        return ProviderDown(f"{name}: HTTP {r.status_code} {text}")
    if r.status_code in (400, 413, 422):
        return BadRequest(f"{name}: HTTP {r.status_code} {text}")
    return ImageError(f"{name}: HTTP {r.status_code} {text}")


class Cloudflare:
    name = "cloudflare"

    def __init__(self, cfg: dict[str, Any], http: Any = requests):
        self.model = cfg.get("model", "@cf/black-forest-labs/flux-1-schnell")
        self.steps = int(cfg.get("steps", 6))
        self.timeout = int(cfg.get("timeout_seconds", 90))
        self.send_seed = bool(cfg.get("send_seed", False))   # flux-1-schnell on Workers AI takes prompt + steps only
        self.http = http

    def generate(self, prompt: str, width: int, height: int, seed: int) -> bytes:
        acct, token = secret_store.get("CLOUDFLARE_ACCOUNT_ID"), secret_store.get("CLOUDFLARE_API_TOKEN")
        if not acct or not token:
            raise ProviderDown("cloudflare: CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN not set")
        url = f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{self.model}"
        body: dict[str, Any] = {"prompt": prompt[:2048], "steps": self.steps}
        if self.send_seed:
            body["seed"] = seed
        r = self.http.post(url, headers={"Authorization": f"Bearer {token}"}, timeout=self.timeout, json=body)
        if r.status_code != 200:
            raise http_error(self.name, r)
        if "json" in (r.headers.get("Content-Type") or ""):
            body = r.json()
            image = (body.get("result") or {}).get("image")
            if not image:
                raise ImageError(f"cloudflare: no image in reply ({str(body.get('errors'))[:160]})")
            return base64.b64decode(image)
        return r.content


class HuggingFace:
    name = "huggingface"

    def __init__(self, cfg: dict[str, Any], http: Any = requests):
        self.model = cfg.get("model", "black-forest-labs/FLUX.1-schnell")
        self.steps = int(cfg.get("steps", 4))
        self.timeout = int(cfg.get("timeout_seconds", 120))
        self.http = http

    def generate(self, prompt: str, width: int, height: int, seed: int) -> bytes:
        token = secret_store.get("HF_TOKEN")
        if not token:
            raise ProviderDown("huggingface: HF_TOKEN not set")
        url = f"https://router.huggingface.co/hf-inference/models/{self.model}"
        r = self.http.post(url, headers={"Authorization": f"Bearer {token}", "Accept": "image/png"},
                           timeout=self.timeout,
                           json={"inputs": prompt, "parameters": {"width": width, "height": height, "seed": seed,
                                                                  "num_inference_steps": self.steps}})
        if r.status_code != 200:
            raise http_error(self.name, r)
        return r.content


class Pollinations:
    name = "pollinations"

    def __init__(self, cfg: dict[str, Any], http: Any = requests, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.model = cfg.get("model", "flux")
        self.gap = float(cfg.get("seconds_between", 46))
        self.timeout = int(cfg.get("timeout_seconds", 150))
        self.max_wait = float(cfg.get("max_wait_seconds", 180))
        self.crop = float(cfg.get("crop_bottom", 0.06))   # free pictures carry a small mark bottom-right
        self.http, self.sleep, self.clock = http, sleep, clock
        self.last = -1e9

    def generate(self, prompt: str, width: int, height: int, seed: int) -> bytes:
        token = secret_store.get("POLLINATIONS_TOKEN")
        url = (f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt[:1500])}"
               f"?width={width}&height={height}&seed={seed}&model={self.model}&nologo=true")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        waited = 0.0
        while True:
            pause = 0.0 if token else max(0.0, self.last + self.gap - self.clock())
            if pause:
                self.sleep(pause)
            self.last = self.clock()
            r = self.http.get(url, headers=headers, timeout=self.timeout)
            if r.status_code == 200 and (r.headers.get("Content-Type") or "").startswith("image/"):
                return crop_bottom(r.content, self.crop) if self.crop else r.content
            if r.status_code in (402, 429):   # the free pace: wait what it asks, within limits
                m = re.search(r"[Rr]etry after (\d+)", r.text or "")
                wait = float(m.group(1)) + 1 if m else self.gap
                waited += wait
                if waited > self.max_wait:
                    raise ProviderDown(f"pollinations: still rate-limited after {waited:.0f}s")
                self.sleep(wait)
                self.last = -1e9   # the server's own wait replaces our spacing for the retry
                continue
            raise http_error(self.name, r)


PROVIDERS = {"cloudflare": Cloudflare, "huggingface": HuggingFace, "pollinations": Pollinations}


class ImageGen:
    def __init__(self, cfg: dict[str, Any], log: Callable[[str], None] = print, http: Any = requests):
        self.cfg = cfg
        self.log = log
        order = cfg.get("providers") or ["cloudflare", "huggingface", "pollinations"]
        self.providers = [PROVIDERS[n](cfg.get(n) or {}, http=http) for n in order if n in PROVIDERS]
        self.down: dict[str, str] = {}
        self.used: dict[str, int] = {}
        self.reported: set[str] = set()   # providers whose first error is already in the log

    def prompt(self, subject: str, style: str, cast: str = "") -> str:
        """The cast line is added only to shots that name the character: a close-up of cells or a planet must
        not turn into another portrait of the narrator's character."""
        name = re.split(r"[,(:;-]", cast or "", maxsplit=1)[0].strip()
        if not name or name.lower() not in subject.lower():
            cast = ""
        parts = [subject.strip().rstrip("."), cast.strip().rstrip("."), style.strip().rstrip("."), NO_TEXT]
        return ". ".join(p for p in parts if p)

    def generate(self, prompt: str, out: Path, width: int, height: int, seed: int) -> str:
        """Save one picture to `out`; returns the provider's name. Raises ImageError if none worked."""
        errors = []
        for p in self.providers:
            if p.name in self.down:
                continue
            ask = prompt
            for attempt in (1, 2):
                try:
                    data = check_image(p.generate(ask, width, height, seed + attempt - 1))
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(data)
                    self.used[p.name] = self.used.get(p.name, 0) + 1
                    return p.name
                except ProviderDown as exc:
                    self.down[p.name] = str(exc)[:200]
                    self.log(f"[image] {p.name} unavailable for this session: {str(exc)[:200]}")
                    break
                except (ImageError, requests.RequestException) as exc:
                    errors.append(f"{p.name}: {type(exc).__name__}: {str(exc)[:120]}")
                    if p.name not in self.reported:
                        self.reported.add(p.name)
                        self.log(f"[image] {p.name} error (first of the session): {str(exc)[:300]}")
                    if isinstance(exc, BadRequest) and FLAGGED.search(str(exc)) and attempt == 1:
                        ask = soften(prompt)   # a false "unsafe" flag: once more with plainer words
                        continue
                    if attempt == 2 or isinstance(exc, BadRequest):
                        break
        raise ImageError("no image provider worked: " + "; ".join(errors + list(self.down.values()))[:600])
