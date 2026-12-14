"""LLM access with dynamic model selection: Google Gemini first, then other free providers (Router).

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


class StrongModelUnavailable(LLMUnavailable):
    """Hindi story writing/review needs Gemini's full model; the backup models write poor Hindi stories."""


# Owner, 2026-11-21: Hindi scripts written and reviewed by backup models were "AI slop". These purposes only run on
# Gemini's full (non-lite) models (or the large free Gemma models); otherwise the Short is postponed, never downgraded.
STRONG_ONLY_HI = {"comedy_story", "comedy_script", "comedy_revise", "comedy_review"}
# Owner, 2026-12-14: Claude (the owner's Claude subscription, through the Claude Code CLI) is the main script writer.
# The editor review stays on Gemini, so a different model judges Claude's work.
CLAUDE_PURPOSES = {"comedy_story", "comedy_script", "comedy_revise"}
CLAUDE_MAX_CALLS = 40   # per run: keeps the shared subscription limit for the owner's own use
# when Gemini's full models are overloaded or out of quota: Google's free Gemma models on OpenRouter (multilingual)
STRONG_FALLBACK_HI = ("gemma-4-31b", "gemma-4-26b", "deepseek", "qwen3-235b", "llama-4-maverick", "kimi-k2",
                      "gemma-3-27b", "nemotron-3-ultra", "glm-4")
# Owner, 2026-12-12: never rely on one Gemini account. Third choice for script writing: the large models Groq serves
# free (never gpt-oss, whose scripts failed the editor every time).
# Groq retired llama-3.3-70b / kimi-k2 / llama-4 (2026); its current large text models are MiniMax M2.7 and
# Qwen 3.8 27B (console.groq.com/docs/models, checked 2026-12-12). gpt-oss stays banned for scripts.
STRONG_FALLBACK_GROQ = ("minimax-m2", "qwen3.8", "kimi-k2", "llama-4-maverick", "qwen3-235b", "qwen3-32b", "llama-3.3-70b")
# Hindi steps that are much better on Gemini's full model but may fall back (1 request each per Short)
PREFER_STRONG_HI = {"comedy_topics", "comedy_facts"}


# Checking/extraction work goes to the fastest model; creative work to the best Flash model.
FAST_PURPOSES = {"localize_check", "claim_extract", "claim_support", "claim_support_batch", "metadata", "setup_check", "footage_vision",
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
             "market_rules": "rules", "localize": "items", "localize_check": "results"}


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
                 purpose: str = "", cache: bool = True, lite: bool = True, full: bool = True) -> str:
        temp = self.temperature if temperature is None else temperature
        key = hashlib.sha256(json.dumps([prompt, system, json_mode, temp]).encode()).hexdigest()
        path = CACHE / f"{key}.json"
        if cache and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["text"]
        last = None
        fast = purpose.split(":")[0] in FAST_PURPOSES or purpose.endswith(":repair")
        order = self.fast_models if fast else self.models
        order = [m for m in order if m not in self.slow] + [m for m in order if m in self.slow]
        if not lite:
            order = [m for m in order if "lite" not in m]
        if not full:  # the full models' small free daily quota is kept for Hindi script writing
            order = [m for m in order if "lite" in m]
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


# ------------------------------------------------------------------ other free providers
# All speak the OpenAI chat-completions format and have free tiers that need no card. Each is used only when its key
# is set; the router tries them in this order after Gemini. Models are listed at run time and ranked by PREFER.
PROVIDERS = (
    {"name": "groq", "key": "GROQ_API_KEY", "base": "https://api.groq.com/openai/v1",
     "prefer": ("gpt-oss-120b", "llama-3.3-70b", "kimi-k2", "qwen3-32b", "llama-4", "gpt-oss-20b"),
     "skip": ("whisper", "guard", "tts", "playai", "compound", "orpheus", "prompt-guard", "distil")},
    {"name": "cerebras", "key": "CEREBRAS_API_KEY", "base": "https://api.cerebras.ai/v1",
     "prefer": ("gpt-oss-120b", "qwen-3-235b", "llama-3.3-70b", "qwen-3-32b", "llama"), "skip": ()},
    {"name": "mistral", "key": "MISTRAL_API_KEY", "base": "https://api.mistral.ai/v1",
     "prefer": ("mistral-medium-latest", "mistral-small-latest", "open-mistral-nemo"),
     "skip": ("embed", "moderation", "ocr", "codestral", "pixtral", "voxtral", "devstral"), "fixed": True},
    {"name": "openrouter", "key": "OPENROUTER_API_KEY", "base": "https://openrouter.ai/api/v1",
     "prefer": ("deepseek", "llama-3.3-70b", "qwen3", "gpt-oss", "gemma-3-27b", "mistral"), "skip": (), "free_only": True},
    {"name": "cloudflare", "key": "CLOUDFLARE_API_TOKEN", "base": "https://api.cloudflare.com/client/v4/accounts/{acc}/ai/v1",
     "prefer": ("@cf/openai/gpt-oss-120b", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"), "skip": (), "fixed": True},
)
THINK = re.compile(r"<think>.*?</think>", re.S)


def _cache_key(prompt, system, json_mode, temp) -> Path:
    return CACHE / f"{hashlib.sha256(json.dumps([prompt, system, json_mode, temp]).encode()).hexdigest()}.json"


def _params_b(name: str) -> float:
    """Total parameter count in billions from the model id ("gpt-oss-120b" -> 120, "qwen3-235b-a22b" -> 235)."""
    m = re.findall(r"(?<![a-z])(\d+(?:\.\d+)?)b(?![a-z])", name.lower())
    return max((float(x) for x in m), default=0.0)


def rank_open_models(names: list[str], prefer: tuple, ctx: dict[str, int] | None = None) -> list[str]:
    """Known-good families first (in PREFER order), then the rest by size and context window. Tiny models (< 14B)
    and previews go last: free lineups change monthly, so the ranking must not depend on exact names."""
    ctx = ctx or {}

    def key(n):
        low = n.lower()
        p = next((i for i, x in enumerate(prefer) if x in low), None)
        size = _params_b(low)
        weak = 0 < size < 14 or "preview" in low or "mini" in low or "nano" in low
        return (weak, p is None, p if p is not None else 0, -size, -ctx.get(n, 0), n)
    return sorted(names, key=key)


class OpenAICompat:
    """One free OpenAI-compatible provider (Groq, Cerebras, Mistral, OpenRouter :free models, Cloudflare Workers AI)."""

    def __init__(self, spec: dict):
        import requests
        self.spec, self.name, self.requests = spec, spec["name"], requests
        self.key = secret(spec["key"])
        if not self.key:
            raise LLMUnavailable(f"{spec['key']} not set")
        base = spec["base"]
        if "{acc}" in base:
            acc = secret("CLOUDFLARE_ACCOUNT_ID")
            if not acc:
                raise LLMUnavailable("CLOUDFLARE_ACCOUNT_ID not set")
            base = base.format(acc=acc)
        self.base = base
        self.exhausted: set[str] = set()
        self.cooldown: dict[str, float] = {}   # model -> time it may be tried again (busy free servers)
        self._models: list[str] | None = None

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json",
                "X-Title": "hidden-mind", "HTTP-Referer": "https://github.com"}

    @property
    def models(self) -> list[str]:
        if self._models is None:
            names: list[str] = []
            ctx: dict[str, int] = {}
            if not self.spec.get("fixed"):
                try:
                    r = self.requests.get(f"{self.base}/models", headers=self._headers(), timeout=30)
                    r.raise_for_status()
                    for m in r.json().get("data", []):
                        mid = m.get("id", "")
                        if self.spec.get("free_only") and not mid.endswith(":free"):
                            continue
                        if any(x in mid.lower() for x in self.spec["skip"]):
                            continue
                        names.append(mid)
                        ctx[mid] = int(m.get("context_length") or m.get("context_window") or 0)
                except Exception as exc:
                    L.warning(f"{self.name}: could not list models ({str(exc)[:80]})")
            pref = self.spec["prefer"]
            if self.spec.get("fixed") or not names:
                names = list(pref)
            self._all = rank_open_models(names, pref, ctx)
            self._models = self._all[:6]
        return self._models

    def complete(self, prompt: str, system: str | None, json_mode: bool, temperature: float, fast: bool,
                 only: tuple | None = None) -> str:
        msgs = ([{"role": "system", "content": (system or "") + ("\nRespond with one valid JSON object only." if json_mode else "")}]
                if (system or json_mode) else [])
        msgs.append({"role": "user", "content": prompt})
        last = None
        now = time.time()
        models = [m for m in self.models if m not in self.exhausted and self.cooldown.get(m, 0) <= now]
        if only:  # strong models are looked up in the provider's whole list, not just its top six
            pool = [m for m in (getattr(self, "_all", None) or self.models)
                    if m not in self.exhausted and self.cooldown.get(m, 0) <= now]
            models = list(dict.fromkeys(m for o in only for m in pool if o in m.lower()))[:4]
            if not models:
                raise LLMUnavailable(f"{self.name}: none of {only} available")
        for model in models:
            body = {"model": model, "messages": msgs, "temperature": temperature, "max_tokens": 8000}
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            for attempt in range(3):
                try:
                    t0 = time.time()
                    r = self.requests.post(f"{self.base}/chat/completions", headers=self._headers(), json=body,
                                           timeout=(TIMEOUT_MS["fast" if fast else "quality"]) / 1000)
                    if r.status_code == 429:
                        wait = float(r.headers.get("retry-after", "0") or 0)
                        if wait and wait <= 30 and attempt < 2:
                            time.sleep(wait + 1)
                            continue
                        raise RuntimeError(f"429 rate/quota limit: {r.text[:120]}")
                    if r.status_code == 400 and json_mode and "response_format" in body and "json" in r.text.lower():
                        body.pop("response_format")  # this model has no JSON mode: rely on the instruction
                        continue
                    r.raise_for_status()
                    text = THINK.sub("", r.json()["choices"][0]["message"].get("content") or "").strip()
                    if not text:
                        raise RuntimeError("empty answer")
                    L.info(f"llm ok provider={self.name} model={model} {time.time() - t0:.1f}s")
                    return text
                except Exception as exc:
                    last = exc
                    msg = str(exc)
                    if attempt < 2 and is_transient(exc) and "429" not in msg:
                        time.sleep(3)
                        continue
                    L.warning(f"{self.name}/{model} failed ({msg[:100]}); trying next")
                    if "429" in msg or is_transient(exc) or "timed out" in msg.lower() or "choices" in msg:
                        self.cooldown[model] = time.time() + 90   # busy free server: try again a bit later
                    else:
                        self.exhausted.add(model)                 # a real error: not this run
                    break
        raise LLMUnavailable(f"{self.name}: no model answered ({last})")


class ClaudeCLI:
    """Claude through the Claude Code CLI in non-interactive mode, signed in with the owner's subscription token
    (CLAUDE_CODE_OAUTH_TOKEN, a GitHub secret). No tools, one turn: it only writes text."""
    name = "claude"

    def __init__(self):
        import os
        import shutil
        if not secret("CLAUDE_CODE_OAUTH_TOKEN"):
            raise LLMUnavailable("CLAUDE_CODE_OAUTH_TOKEN not set")
        self.bin = shutil.which("claude")
        if not self.bin:
            raise LLMUnavailable("the claude CLI is not installed")
        self.model = os.environ.get("HM_CLAUDE_MODEL", "sonnet")
        self.calls, self.down = 0, ""

    def complete(self, prompt: str, system: str | None, json_mode: bool, temperature: float, fast: bool,
                 only: tuple | None = None) -> str:
        import subprocess
        import tempfile
        if self.down:
            raise LLMUnavailable(f"claude: {self.down}")
        if self.calls >= CLAUDE_MAX_CALLS:
            raise LLMUnavailable("claude: call budget for this run used")
        self.calls += 1
        sys_txt = ((system or "") + ("\nReply with one valid JSON object only, no prose, no code fences."
                                     if json_mode else "")).strip()
        cmd = [self.bin, "-p", "--output-format", "json", "--model", self.model, "--tools", ""]  # no tools at all
        if sys_txt:
            cmd += ["--append-system-prompt", sys_txt]
        t0 = time.time()
        try:
            with tempfile.TemporaryDirectory() as empty:  # nothing of the repository is visible to it
                r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=300, cwd=empty)
            out = json.loads(r.stdout or "{}")
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError) as exc:
            raise LLMUnavailable(f"claude: {str(exc)[:120]}")
        text = str(out.get("result") or "").strip()
        if r.returncode != 0 or out.get("is_error") or not text:
            why = (text or r.stderr or "no answer")[:160]
            if re.search(r"limit|quota|credit|unauthori|invalid.*token|login", why, re.I):
                self.down = why  # out of the plan's limit or a bad token: not again this run
            raise LLMUnavailable(f"claude: {why}")
        L.info(f"llm ok provider=claude model={self.model} {time.time() - t0:.1f}s")
        return text


class Router:
    """Gemini first (best quality, also watches videos), then the other free providers. Same interface as Gemini."""

    def __init__(self, preferred: str | None = None, temperature: float = 0.8):
        self.temperature = temperature
        self.gemini = None
        self.providers: list = []
        notes = []
        try:
            self.claude = ClaudeCLI()
        except LLMUnavailable as exc:
            self.claude = None
            notes.append(str(exc))
        try:
            self.gemini = Gemini(preferred, temperature)
            self.providers.append(self.gemini)
        except LLMUnavailable as exc:
            notes.append(f"gemini: {exc}")
        for spec in PROVIDERS:
            try:
                self.providers.append(OpenAICompat(spec))
            except LLMUnavailable as exc:
                notes.append(str(exc))
        if not self.providers:
            raise LLMUnavailable("no LLM provider configured: " + "; ".join(notes))
        L.info(f"LLM providers in order: {[getattr(p, 'name', 'gemini') for p in self.providers]}"
               f"; script writer: {'claude' if self.claude else 'gemini'}")

    def __getattr__(self, item):  # Gemini-only features (video understanding) when Gemini is configured
        gem = self.__dict__.get("gemini")
        if gem is not None:
            return getattr(gem, item)
        raise AttributeError(item)

    def generate(self, prompt: str, system: str | None = None, json_mode: bool = False, temperature: float | None = None,
                 purpose: str = "", cache: bool = True) -> str:
        temp = self.temperature if temperature is None else temperature
        path = _cache_key(prompt, system, json_mode, temp)
        if cache and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))["text"]
        fast = purpose.split(":")[0] in FAST_PURPOSES or purpose.endswith(":repair")
        last = None
        from . import lang
        # Owner, 2026-12-10: the English 3D scripts written by the open models failed the editor 4 times out of 4
        # (gpt-oss-120b, run 48541767219), so the same rule now holds for both channels. Hindi is made first each
        # day, so it still gets Gemini's quota first.
        claude = self.__dict__.get("claude")
        if claude is not None and purpose.split(":")[0] in CLAUDE_PURPOSES and not purpose.endswith(":repair"):
            try:
                text = claude.complete(prompt, system, json_mode, temp, False)
                if cache:
                    CACHE.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps({"model": "claude", "text": text}), encoding="utf-8")
                return text
            except LLMUnavailable as exc:
                L.warning(f"{purpose}: {str(exc)[:140]}; Gemini writes it instead")
        if purpose.split(":")[0] in STRONG_ONLY_HI:
            if self.gemini is None:
                raise StrongModelUnavailable("Gemini is not configured")
            for attempt in range(3):  # Gemini overload (503/504) is usually brief: wait instead of downgrading
                try:
                    return self.gemini.generate(prompt, system, json_mode, temp, purpose, cache, lite=False)
                except LLMUnavailable as exc:
                    last = exc
                    if attempt < 2:
                        L.warning(f"gemini busy for {purpose}: {str(exc)[:100]}; waiting {45 * (attempt + 1)}s")
                        time.sleep(45 * (attempt + 1))
                        self.gemini.slow.clear()
            # second choice: large free multilingual models (Gemma first), never the weaker backups; the free servers
            # are often briefly congested, so one patient retry
            for rnd in range(2):
                strong = {"openrouter": STRONG_FALLBACK_HI, "groq": STRONG_FALLBACK_GROQ}
                for p in sorted((p for p in self.providers if getattr(p, "name", "") in strong),
                                key=lambda p: list(strong).index(p.name)):  # OpenRouter's large models first
                    only = strong[p.name]
                    try:
                        text = p.complete(prompt, system, json_mode, temp, False, only=only)
                        L.info(f"{purpose}: Gemini unavailable, written by a large free model on {p.name}")
                        return text
                    except LLMUnavailable as exc:
                        last = exc
                if rnd == 0:
                    time.sleep(60)
            raise StrongModelUnavailable(f"no strong model is available for {purpose}: {str(last)[:160]}")
        # Owner, 2026-12-01: Gemini's full models have a small free daily quota and were used up before the Hindi
        # scripts ran. Everything except Hindi script writing now uses the open models and Gemini's "lite" models.
        others = [(p, True) for p in self.providers if p is not self.gemini]
        gem = [(self.gemini, True)] if self.gemini is not None else []
        chain = (gem + others) if fast else (others + gem)
        if purpose.split(":")[0] in PREFER_STRONG_HI and not lang.is_english() and self.gemini is not None:
            chain = [(self.gemini, False)] + chain  # one try on Gemini's full model first, no waiting
        for p, lite in chain:
            try:
                if p is self.gemini:
                    if lite is False:
                        return p.generate(prompt, system, json_mode, temp, purpose, cache, lite=False, full=True)
                    return p.generate(prompt, system, json_mode, temp, purpose, cache, lite=True, full=False)
                text = p.complete(prompt, system, json_mode, temp, fast)
                if cache:
                    CACHE.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps({"model": p.name, "text": text}), encoding="utf-8")
                return text
            except LLMUnavailable as exc:
                last = exc
                L.warning(f"{getattr(p, 'name', 'gemini')} unavailable for {purpose or 'request'}: {str(exc)[:120]}; next provider")
        raise LLMUnavailable(f"every LLM provider failed: {last}")

    def json(self, prompt: str, system: str | None = None, temperature: float | None = None, purpose: str = "") -> Any:
        text = self.generate(prompt, system, json_mode=True, temperature=temperature, purpose=purpose)
        try:
            return as_object(_extract_json(text), purpose)
        except json.JSONDecodeError:
            fixed = self.generate("Return ONLY valid JSON, fixing this output:\n" + text[:12000], json_mode=True,
                                  temperature=0.0, purpose=purpose + ":repair")
            return as_object(_extract_json(fixed), purpose)

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        return self.gemini.embed(texts) if self.gemini is not None else None


_instance = None


def get_llm(preferred: str | None = None):
    global _instance
    if _instance is None:
        _instance = Router(preferred)
    return _instance


def reset() -> None:
    global _instance
    _instance = None
