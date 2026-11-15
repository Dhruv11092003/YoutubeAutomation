"""LLM access with dynamic model selection (Google Gemini via google-genai).

* No hard-coded model names: at run time we list the models this API key can use
  and rank them (env GEMINI_MODEL if available > newest stable Flash > newest
  Flash-Lite > newest Pro). Preview/experimental/specialised models are skipped.
* Quota handling: per-minute 429s wait for the server's retryDelay; daily-quota
  429s, 404s (deprecated model) and repeated 5xx move to the next model.
* Responses are cached on disk by prompt hash, so a crashed run resumes without
  spending quota again.
* An LLM's opinion is never treated as proof of a fact: fact-checking requires
  independent bibliographic verification (see evidence_validator.py).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from . import log
from .settings import ROOT, secret

L = log.get(__name__)
CACHE = ROOT / ".cache" / "llm"
SKIP = re.compile(r"(preview|exp|tts|image|vision|live|embedding|aqa|thinking|learnlm|gemma|audio|native|robotics|computer|nano|lyria|veo|imagen)", re.I)


class LLMUnavailable(RuntimeError):
    pass


# Checking/extraction work goes to the fastest model; creative work to the best Flash model.
FAST_PURPOSES = {"claim_extract", "claim_support", "claim_support_batch", "metadata", "setup_check", "footage_vision",
                 "framing_judge"}
TIMEOUT_MS = {"fast": 60_000, "quality": 150_000}   # a request that takes longer fails over to the next model
TRANSIENT = ("500", "502", "503", "504", "unavailable", "internal", "deadline", "timed out", "timeout", "overloaded")


def is_transient(exc: Exception) -> bool:
    text = (str(exc) + " " + exc.__class__.__name__).lower()
    return any(t in text for t in TRANSIENT)


def fast_order(ranked: list[str]) -> list[str]:
    lite = [m for m in ranked if "lite" in m]
    return lite + [m for m in ranked if m not in lite]


def _version(name: str) -> tuple:
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", name)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def rank_models(names: list[str], preferred: str | None = None) -> list[str]:
    usable = [n.split("/")[-1] for n in names if n.split("/")[-1].startswith("gemini") and not SKIP.search(n)]
    def key(n):
        tier = 0 if ("flash" in n and "lite" not in n) else 1 if "flash-lite" in n else 2 if "pro" in n else 3
        return (tier, tuple(-x for x in _version(n)), len(n))
    ranked = sorted(set(usable), key=key)
    if preferred:
        p = preferred.split("/")[-1]
        ranked = [p] + [n for n in ranked if n != p]
    return ranked


# When a model returns a bare JSON list, the key the caller expects for that purpose.
LIST_KEYS = {"claim_support_batch": "results", "claim_extract": "assertions", "topic_candidates": "candidates",
             "framing_ideas": "ideas", "framing_judge": "scores", "storyboard": "scenes", "storyboard_fix": "scenes",
             "market_rules": "rules"}


def as_object(data: Any, purpose: str = "") -> Any:
    """Models sometimes answer with a bare list (or a one-item list) where an object was asked for. Normalise
    so callers can always use .get(); scripts' own JSON shape is left alone otherwise."""
    if isinstance(data, list):
        base = purpose.split(":")[0]
        if len(data) == 1 and isinstance(data[0], dict) and base not in LIST_KEYS:
            return data[0]
        return {LIST_KEYS.get(base, "items"): data}
    return data


def _extract_json(text: str) -> Any:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=0)
    return json.loads(text[start:])


class Gemini:
    def __init__(self, preferred: str | None = None, temperature: float = 0.8):
        key = secret("GEMINI_API_KEY")
        if not key:
            raise LLMUnavailable("GEMINI_API_KEY is not set (see docs/API_SETUP.md)")
        from google import genai
        from google.genai import types
        self.genai = genai
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=TIMEOUT_MS["quality"]))
        self.slow: list[str] = []   # models that timed out or were overloaded this run: tried last
        self.temperature = temperature
        self.exhausted: set[str] = set()
        self.no_thinking_cfg: set[str] = set()
        self._embed_model: str | None = None
        try:
            names = [m.name for m in self.client.models.list()
                     if "generateContent" in (getattr(m, "supported_actions", None) or ["generateContent"])]
        except Exception as exc:
            raise LLMUnavailable(f"could not list Gemini models: {exc}") from exc
        self.models = rank_models(names, preferred)
        if not self.models:
            raise LLMUnavailable("no usable Gemini text model on this key")
        L.info(f"Gemini models (quality order): {self.models[:6]}; fast order: {fast_order(self.models)[:4]}")

    @property
    def fast_models(self) -> list[str]:
        return fast_order(self.models)

    def _thinking(self, model: str, fast: bool):
        """Keep 'thinking' short: these tasks are structured, and long thinking made calls take minutes."""
        from google.genai import types
        if model in self.no_thinking_cfg:
            return None
        if model.startswith("gemini-2.5"):
            return types.ThinkingConfig(thinking_budget=128 if "pro" in model else 0)
        if model.startswith("gemini-"):
            return types.ThinkingConfig(thinking_level="minimal" if fast else "low")
        return None

    def _call(self, model: str, prompt: str, system: str | None, json_mode: bool, temperature: float, fast: bool = False) -> str:
        from google.genai import types
        kw = dict(temperature=temperature, system_instruction=system,
                  response_mime_type="application/json" if json_mode else None,
                  http_options=types.HttpOptions(timeout=TIMEOUT_MS["fast" if fast else "quality"]))
        th = self._thinking(model, fast)
        try:
            cfg = types.GenerateContentConfig(**kw, thinking_config=th) if th else types.GenerateContentConfig(**kw)
            resp = self.client.models.generate_content(model=model, contents=prompt, config=cfg)
        except Exception as exc:
            msg = str(exc)
            if th is not None and ("INVALID_ARGUMENT" in msg or "400" in msg) and "thinking" in msg.lower():
                self.no_thinking_cfg.add(model)  # this model does not accept the setting: use its default
                resp = self.client.models.generate_content(model=model, contents=prompt,
                                                           config=types.GenerateContentConfig(**kw))
            else:
                raise
        return resp.text or ""

    def generate(self, prompt: str, system: str | None = None, json_mode: bool = False, temperature: float | None = None,
                 purpose: str = "", cache: bool = True) -> str:
        temp = self.temperature if temperature is None else temperature
        key = hashlib.sha256(json.dumps([prompt, system, json_mode, temp]).encode()).hexdigest()
        path = CACHE / f"{key}.json"
        if cache and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["text"]
        last = None
        fast = purpose.split(":")[0] in FAST_PURPOSES or purpose.endswith(":repair")
        order = self.fast_models if fast else self.models
        order = [m for m in order if m not in self.slow] + [m for m in order if m in self.slow]
        for model in [m for m in order if m not in self.exhausted]:
            for attempt in range(4):
                try:
                    t0 = time.time()
                    text = self._call(model, prompt, system, json_mode, temp, fast)
                    L.info(f"llm ok model={model} purpose={purpose} {time.time() - t0:.1f}s")
                    if cache:
                        CACHE.mkdir(parents=True, exist_ok=True)
                        path.write_text(json.dumps({"model": model, "text": text}), encoding="utf-8")
                    return text
                except Exception as exc:
                    last = exc
                    msg = str(exc)
                    if "404" in msg or "NOT_FOUND" in msg:
                        L.warning(f"model {model} unavailable (deprecated?); trying next")
                        self.exhausted.add(model)
                        break
                    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                        m = re.search(r"retry(?:Delay)?['\"]?\s*[:=]\s*['\"]?(\d+)", msg)
                        delay = int(m.group(1)) if m else 0
                        if ("PerDay" in msg or "per day" in msg.lower()) or delay > 90 or attempt == 3:
                            L.warning(f"model {model} quota exhausted; trying next model")
                            self.exhausted.add(model)
                            break
                        time.sleep(max(delay, 5 * (attempt + 1)))
                        continue
                    if is_transient(exc):
                        if attempt >= 1 or "504" in msg or "deadline" in msg.lower() or "timeout" in msg.lower():
                            L.warning(f"model {model} too slow/overloaded ({msg[:80]}); trying next model")
                            if model not in self.slow:
                                self.slow.append(model)
                            break
                        time.sleep(3)
                        continue
                    raise
        raise LLMUnavailable(f"all Gemini models failed or exhausted: {last}")

    def json(self, prompt: str, system: str | None = None, temperature: float | None = None, purpose: str = "") -> Any:
        text = self.generate(prompt, system, json_mode=True, temperature=temperature, purpose=purpose)
        try:
            return as_object(_extract_json(text), purpose)
        except json.JSONDecodeError:
            fixed = self.generate("Return ONLY valid JSON, fixing this output:\n" + text[:12000], json_mode=True,
                                  temperature=0.0, purpose=purpose + ":repair")
            return as_object(_extract_json(fixed), purpose)

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        try:
            if not self._embed_model:
                names = [m.name.split("/")[-1] for m in self.client.models.list() if "embed" in m.name]
                self._embed_model = sorted(names, key=lambda n: ("gemini-embedding" not in n, n))[0]
            out = self.client.models.embed_content(model=self._embed_model, contents=texts)
            return [e.values for e in out.embeddings]
        except Exception as exc:
            L.warning(f"Gemini embeddings unavailable ({exc}); using local embeddings")
            return None


class ReplayLLM:
    """Offline LLM for tests: answers come from a dict {purpose: response}."""

    def __init__(self, responses: dict[str, Any]):
        self.responses = responses
        self.calls: list[str] = []
        self.models = ["replay"]

    def json(self, prompt: str, system: str | None = None, temperature: float | None = None, purpose: str = "") -> Any:
        self.calls.append(purpose)
        r = self.responses.get(purpose)
        if callable(r):
            return as_object(r(prompt), purpose)
        if r is None:
            raise LLMUnavailable(f"no replay response for purpose '{purpose}'")
        return as_object(json.loads(json.dumps(r)), purpose)

    def generate(self, prompt, system=None, json_mode=False, temperature=None, purpose="", cache=True):
        return json.dumps(self.json(prompt, system, temperature, purpose))

    def embed(self, texts):
        return None


_instance = None


def get_llm(preferred: str | None = None):
    global _instance
    if _instance is None:
        _instance = Gemini(preferred)
    return _instance


def reset() -> None:
    global _instance
    _instance = None
