"""HTTP helper: retries with exponential backoff + jitter, Retry-After, disk cache, rate pacing."""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from pathlib import Path
from typing import Any

import requests

from . import log
from .settings import ROOT

L = log.get(__name__)
USER_AGENT = "HiddenMindResearchBot/1.0 (educational psychology channel; contact via repository owner)"
CACHE = ROOT / ".cache" / "http"
_last_call: dict[str, float] = {}
_lock = threading.Lock()


class QuotaExhausted(RuntimeError):
    """Raised when a service reports a quota that will not reset within this run."""


def _pace(host: str, min_interval: float) -> None:
    with _lock:
        wait = _last_call.get(host, 0) + min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.time()


def get_json(url: str, params: dict | None = None, headers: dict | None = None, *, cache_hours: float = 24,
             retries: int = 4, min_interval: float = 0.0, timeout: float = 30) -> Any:
    key = hashlib.sha256(json.dumps([url, params], sort_keys=True).encode()).hexdigest()
    path = CACHE / f"{key}.json"
    if cache_hours and path.exists() and time.time() - path.stat().st_mtime < cache_hours * 3600:
        return json.loads(path.read_text(encoding="utf-8"))
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    host = url.split("/")[2]
    delay = 1.5
    for attempt in range(retries + 1):
        if min_interval:
            _pace(host, min_interval)
        try:
            r = requests.get(url, params=params, headers=hdrs, timeout=timeout)
        except requests.RequestException as exc:
            if attempt == retries:
                raise
            L.warning(f"{host} network error ({exc.__class__.__name__}); retry {attempt + 1}/{retries}")
            time.sleep(delay + random.random())
            delay *= 2
            continue
        if r.status_code == 429 or r.status_code >= 500:
            if attempt == retries:
                if r.status_code == 429:
                    raise QuotaExhausted(f"{host} rate limit persisted after {retries} retries")
                r.raise_for_status()
            ra = r.headers.get("Retry-After")
            wait = float(ra) if ra and ra.replace(".", "").isdigit() else delay + random.random()
            if wait > 120:  # daily budget gone: fail fast so callers fall back to other sources
                raise QuotaExhausted(f"{host} quota exhausted (retry after {wait:.0f}s)")
            L.warning(f"{host} HTTP {r.status_code}; waiting {wait:.1f}s (retry {attempt + 1}/{retries})")
            time.sleep(min(wait, 120))
            delay *= 2
            continue
        r.raise_for_status()
        data = r.json()
        if cache_hours:
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")
        return data
    raise RuntimeError("unreachable")


def download(url: str, dest: Path, headers: dict | None = None, retries: int = 3, timeout: float = 120) -> Path:
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    delay = 2.0
    for attempt in range(retries + 1):
        try:
            with requests.get(url, headers={"User-Agent": USER_AGENT, **(headers or {})}, stream=True, timeout=timeout) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 16):
                        fh.write(chunk)
            tmp.replace(dest)
            return dest
        except requests.RequestException:
            if attempt == retries:
                raise
            time.sleep(delay)
            delay *= 2
    return dest
