"""LLM router for the Kaggle batch: Kimi K3 on NVIDIA NIM first, free-tier fallbacks after.

Order comes from config/factory.yaml: llm.providers, or llm.routing.<task> for a task
(script, scene, manim, fact_check, topics). Each provider is skipped when its key is
missing, and on quota/timeouts the next one is tried. Keys come from secret_store
(Kaggle Secrets, env, or the private secrets dataset) and are never logged.

Kimi K3 rules (NVIDIA NIM, https://integrate.api.nvidia.com/v1/chat/completions):
  * it always reasons, so the request never carries temperature, top_p or seed;
  * every request sets max_completion_tokens (reasoning counts against it);
  * the free tier allows 40 requests a minute: a client-side limiter spaces calls, and
    429/5xx answers are retried with Retry-After or exponential backoff.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from typing import Any, Callable

import requests

from . import secret_store


class LLMUnavailable(RuntimeError):
    pass


def extract_json(text: str) -> Any:
    """Parse the first JSON object/array in a model reply (tolerates code fences and prose)."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        while start != -1:
            depth, in_str, esc = 0, False, False
            for i in range(start, len(text)):
                ch = text[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start:i + 1])
                        except ValueError:
                            break
            start = text.find(opener, start + 1)
    raise ValueError("no JSON object in reply")


def rank_models(names: list[str], prefer: list[str], blocked: list[str]) -> list[str]:
    """Keep models matching a preference substring (best first); never blocked ones (gpt-oss)."""
    names = [n for n in names if not any(b in n.lower() for b in blocked)]
    ranked = []
    for want in prefer:
        for n in sorted(names):
            if want.lower() in n.lower() and n not in ranked:
                ranked.append(n)
    return ranked


class Provider:
    name = "base"

    def __init__(self, prefer: list[str], blocked: list[str]):
        self.prefer, self.blocked = list(prefer), list(blocked)
        self.models: list[str] = []
        self.down = ""

    def set_models(self, available: list[str]) -> None:
        self.models = rank_models(available, self.prefer, self.blocked)
        if not self.models:
            raise LLMUnavailable(f"{self.name}: none of {self.prefer} is offered")

    def complete(self, system: str, prompt: str, temperature: float) -> str:
        raise NotImplementedError


class OpenAICompat(Provider):
    url = ""
    secret = ""
    free_only = False

    def __init__(self, prefer: list[str], blocked: list[str]):
        super().__init__(prefer, blocked)
        self.key = secret_store.get(self.secret)
        if not self.key:
            raise LLMUnavailable(f"{self.name}: {self.secret} not set")
        try:
            r = requests.get(self.url.replace("/chat/completions", "/models"), timeout=30,
                             headers={"Authorization": f"Bearer {self.key}"})
            ids = [m["id"] for m in r.json().get("data", [])] if r.status_code == 200 else []
        except (requests.RequestException, ValueError, KeyError):
            ids = []
        if self.free_only:
            ids = [i for i in ids if i.endswith(":free")]
        self.set_models(ids)

    def complete(self, system: str, prompt: str, temperature: float) -> str:
        last = ""
        for model in self.models[:3]:
            body = {"model": model, "temperature": temperature,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"}}
            try:
                r = requests.post(self.url, json=body, timeout=180,
                                  headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            except requests.RequestException as exc:
                last = f"{model}: {type(exc).__name__}"
                continue
            if r.status_code == 400 and "response_format" in r.text:
                body.pop("response_format")
                r = requests.post(self.url, json=body, timeout=180,
                                  headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
            if r.status_code != 200:
                last = f"{model}: HTTP {r.status_code}"
                continue
            try:
                text = r.json()["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, ValueError):
                last = f"{model}: bad response"
                continue
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
            if text:
                print(f"[llm] ok provider={self.name} model={model}")
                return text
        raise LLMUnavailable(f"{self.name}: {last}")


class Groq(OpenAICompat):
    name, url, secret = "groq", "https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"


class OpenRouter(OpenAICompat):
    name, url, secret = "openrouter", "https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY"
    free_only = True


class Cerebras(OpenAICompat):
    name, url, secret = "cerebras", "https://api.cerebras.ai/v1/chat/completions", "CEREBRAS_API_KEY"


class RateLimiter:
    """Sliding one-minute window: at most `rpm` calls, spaced at least 60/rpm seconds apart."""

    def __init__(self, rpm: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rpm = max(1, int(rpm))
        self.clock, self.sleep = clock, sleep
        self.calls: deque[float] = deque()
        self.lock = threading.Lock()

    def wait(self) -> float:
        """Block until a call is allowed; returns the seconds waited."""
        waited = 0.0
        with self.lock:
            while True:
                now = self.clock()
                while self.calls and now - self.calls[0] >= 60.0:
                    self.calls.popleft()
                gap = 60.0 / self.rpm
                delay = 0.0
                if len(self.calls) >= self.rpm:
                    delay = 60.0 - (now - self.calls[0])
                elif self.calls:
                    delay = gap - (now - self.calls[-1])
                if delay <= 0:
                    self.calls.append(now)
                    return waited
                self.sleep(delay)
                waited += delay


def retry_after_seconds(headers: Any, attempt: int, cap: float = 60.0) -> float:
    """Seconds to wait before retrying: the Retry-After header when present, else 2^attempt."""
    value = (headers or {}).get("Retry-After") or (headers or {}).get("retry-after")
    try:
        if value is not None:
            return max(0.5, min(cap, float(value)))
    except (TypeError, ValueError):
        pass
    return min(cap, 2.0 ** (attempt + 1))


class NvidiaNIM(Provider):
    """Kimi K3 on NVIDIA NIM. Never sends temperature/top_p/seed; always caps max_completion_tokens."""
    name = "nvidia"
    FORBIDDEN_FIELDS = ("temperature", "top_p", "seed")

    def __init__(self, cfg: dict[str, Any], blocked: list[str], *, session: Any = None,
                 sleep: Callable[[float], None] = time.sleep):
        prefer = cfg.get("prefer") or [cfg.get("model", "moonshotai/kimi-k3")]
        super().__init__(prefer, blocked)
        self.url = cfg.get("url", "https://integrate.api.nvidia.com/v1/chat/completions")
        self.key = secret_store.get(cfg.get("secret", "NVIDIA_API_KEY"))
        if not self.key:
            raise LLMUnavailable(f"nvidia: {cfg.get('secret', 'NVIDIA_API_KEY')} not set")
        self.http = session or requests
        self.sleep = sleep
        self.max_tokens = int(cfg.get("max_completion_tokens", 16384))
        self.retries = int(cfg.get("max_retries", 5))
        self.timeout = int(cfg.get("timeout_seconds", 300))
        # A slow endpoint must not stall the batch: one call gets call_budget_seconds in all (every retry and
        # both model ids), then the router moves on; after such a failure the provider rests cooldown_seconds.
        self.call_budget = float(cfg.get("call_budget_seconds", 600))
        self.cooldown = float(cfg.get("cooldown_seconds", 900))
        self.max_slow = int(cfg.get("max_slow_calls", 2))   # this many slow calls in a row: off for the session
        self.slow_calls = 0
        self.clock: Callable[[], float] = time.monotonic
        self.rest_until = 0.0
        self.limiter = RateLimiter(int(cfg.get("requests_per_minute", 40)), sleep=sleep)
        wanted = cfg.get("model", "moonshotai/kimi-k3")
        try:
            r = self.http.get(self.url.replace("/chat/completions", "/models"), timeout=30,
                              headers={"Authorization": f"Bearer {self.key}"})
            ids = [m["id"] for m in r.json().get("data", [])] if r.status_code == 200 else []
        except (requests.RequestException, ValueError, KeyError, AttributeError):
            ids = []
        # The model list can lag behind new launches: keep the configured id even if unlisted.
        self.models = rank_models(ids, self.prefer, self.blocked) or [wanted]

    def body(self, model: str, system: str, prompt: str) -> dict[str, Any]:
        body = {"model": model, "max_completion_tokens": self.max_tokens, "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        for field in self.FORBIDDEN_FIELDS:  # belt and braces: Kimi K3 rejects or ignores them
            body.pop(field, None)
        return body

    def complete(self, system: str, prompt: str, temperature: float) -> str:  # temperature ignored on purpose
        if self.down:
            raise LLMUnavailable(f"nvidia: {self.down}")
        if self.clock() < self.rest_until:
            raise LLMUnavailable(f"nvidia: resting after a slow call ({self.rest_until - self.clock():.0f}s left)")
        last = ""
        start = self.clock()
        for model in self.models[:2]:
            body = self.body(model, system + "\nReply with one valid JSON object only.", prompt)
            for attempt in range(self.retries + 1):
                if self.clock() - start > self.call_budget:
                    self.slow_calls += 1
                    self.rest_until = self.clock() + self.cooldown
                    if self.slow_calls >= self.max_slow:
                        self.down = f"{self.slow_calls} calls in a row got no answer within {self.call_budget:.0f}s"
                    raise LLMUnavailable(f"nvidia: no answer within {self.call_budget:.0f}s ({last})")
                self.limiter.wait()
                try:
                    r = self.http.post(self.url, json=body, timeout=self.timeout,
                                       headers={"Authorization": f"Bearer {self.key}",
                                                "Content-Type": "application/json", "Accept": "application/json"})
                except requests.RequestException as exc:
                    last = f"{model}: {type(exc).__name__}"
                    self.sleep(retry_after_seconds({}, attempt))
                    continue
                if r.status_code in (429, 500, 502, 503, 504):
                    last = f"{model}: HTTP {r.status_code}"
                    self.sleep(retry_after_seconds(getattr(r, "headers", {}), attempt))
                    continue
                if r.status_code in (401, 403):
                    self.down = f"HTTP {r.status_code} (check NVIDIA_API_KEY)"
                    raise LLMUnavailable(f"nvidia: {self.down}")
                if r.status_code != 200:
                    last = f"{model}: HTTP {r.status_code}"
                    break
                try:
                    choice = r.json()["choices"][0]
                    text = choice["message"].get("content") or ""
                except (KeyError, IndexError, ValueError, AttributeError):
                    last = f"{model}: bad response"
                    break
                text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
                if text:
                    print(f"[llm] ok provider=nvidia model={model}")
                    self.slow_calls = 0
                    return text
                # Reasoning used the whole budget: retry once with more room.
                last = f"{model}: empty answer ({choice.get('finish_reason', '?')})"
                if choice.get("finish_reason") == "length" and body["max_completion_tokens"] < 32768:
                    body["max_completion_tokens"] = min(32768, body["max_completion_tokens"] * 2)
                    continue
                break
        raise LLMUnavailable(f"nvidia: {last}")


class Gemini(Provider):
    name = "gemini"

    def __init__(self, prefer: list[str], blocked: list[str]):
        super().__init__(prefer, blocked)
        self.key = secret_store.get("GEMINI_API_KEY")
        if not self.key:
            raise LLMUnavailable("gemini: GEMINI_API_KEY not set")
        try:
            r = requests.get("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200", timeout=30,
                             headers={"x-goog-api-key": self.key})
            ids = [m["name"].split("/", 1)[-1] for m in r.json().get("models", [])
                   if "generateContent" in m.get("supportedGenerationMethods", [])] if r.status_code == 200 else []
        except (requests.RequestException, ValueError, KeyError):
            ids = []
        # Skip lite/preview-image/tts variants: they write weak scripts.
        ids = [i for i in ids if not any(x in i for x in ("lite", "image", "tts", "embedding", "live", "audio"))]
        self.set_models(ids)

    def complete(self, system: str, prompt: str, temperature: float) -> str:
        errors, tried = [], 0
        for model in list(self.models):
            if tried >= 3:
                break
            tried += 1
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            body = {"systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}}
            try:
                r = requests.post(url, json=body, timeout=240, headers={"x-goog-api-key": self.key})
            except requests.RequestException as exc:
                errors.append(f"{model}: {type(exc).__name__}")
                continue
            if r.status_code != 200:
                errors.append(f"{model}: HTTP {r.status_code}")
                if r.status_code == 404:   # listed but not served to this key: stop trying it, try the next one
                    self.models.remove(model)
                    tried -= 1
                continue
            try:
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            except (KeyError, IndexError, ValueError):
                errors.append(f"{model}: bad response")
                continue
            if text.strip():
                print(f"[llm] ok provider=gemini model={model}")
                return text
        raise LLMUnavailable("gemini: " + ("; ".join(errors) or "no model left"))


class ClaudeCLI(Provider):
    """Claude Code CLI signed in with CLAUDE_CODE_OAUTH_TOKEN; no tools, one turn, empty folder."""
    name = "claude_cli"
    max_calls = 60

    def __init__(self, prefer: list[str] | None = None, blocked: list[str] | None = None,
                 max_calls: int | None = None, timeout: int = 300):
        super().__init__(prefer or ["sonnet"], blocked or [])
        self.models = list(self.prefer)
        self.max_calls = int(max_calls or ClaudeCLI.max_calls)
        self.timeout = int(timeout)
        if not secret_store.get("CLAUDE_CODE_OAUTH_TOKEN"):
            raise LLMUnavailable("claude_cli: CLAUDE_CODE_OAUTH_TOKEN not set")
        secret_store.export_to_env("CLAUDE_CODE_OAUTH_TOKEN")
        self.bin = shutil.which("claude") or self._install()
        if not self.bin:
            raise LLMUnavailable("claude_cli: CLI not installed and npm unavailable")
        self.calls = 0

    @staticmethod
    def _install() -> str | None:
        npm = shutil.which("npm")
        if not npm:
            return None
        try:
            subprocess.run([npm, "install", "-g", "--silent", "@anthropic-ai/claude-code@latest"],
                           check=True, timeout=300, capture_output=True)
        except (subprocess.SubprocessError, OSError):
            return None
        return shutil.which("claude")

    def complete(self, system: str, prompt: str, temperature: float) -> str:
        if self.down:
            raise LLMUnavailable(f"claude_cli: {self.down}")
        if self.calls >= self.max_calls:
            raise LLMUnavailable("claude_cli: call budget used")
        self.calls += 1
        sys_txt = system + "\nReply with one valid JSON object only, no prose, no code fences."
        cmd = [self.bin, "-p", "--output-format", "json", "--model", self.models[0], "--tools", "",
               "--append-system-prompt", sys_txt]
        try:
            with tempfile.TemporaryDirectory() as empty:
                r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout, cwd=empty)
            out = json.loads(r.stdout or "{}")
        except (subprocess.TimeoutExpired, ValueError, OSError) as exc:
            raise LLMUnavailable(f"claude_cli: {type(exc).__name__}")
        text = str(out.get("result") or "").strip()
        if r.returncode != 0 or out.get("is_error") or not text:
            why = (text or r.stderr or "no answer")[:160]
            if re.search(r"limit|quota|credit|unauthori|invalid.*token|login", why, re.I):
                self.down = "limit or auth"
            raise LLMUnavailable("claude_cli: failed")
        print(f"[llm] ok provider=claude_cli model={self.models[0]}")
        return text


_FACTORY = {
    "nvidia": lambda cfg, blocked: NvidiaNIM(cfg.get("nvidia", {}), blocked),
    "claude_cli": lambda cfg, blocked: ClaudeCLI([(cfg.get("claude_cli") or {}).get("model", "sonnet")], blocked,
                                                 (cfg.get("claude_cli") or {}).get("max_calls"),
                                                 (cfg.get("claude_cli") or {}).get("timeout_seconds", 300)),
    "gemini": lambda cfg, blocked: Gemini(cfg.get("gemini_prefer", []), blocked),
    "groq": lambda cfg, blocked: Groq(cfg.get("groq_prefer", []), blocked),
    "openrouter": lambda cfg, blocked: OpenRouter(cfg.get("openrouter_prefer", []), blocked),
    "cerebras": lambda cfg, blocked: Cerebras(cfg.get("cerebras_prefer", []), blocked),
}


class Router:
    """Provider waterfall with per-task order (llm.routing.<task>)."""

    def __init__(self, llm_cfg: dict[str, Any]):
        self.cfg = llm_cfg
        self.temperature = float(llm_cfg.get("temperature", 0.8))
        blocked = [b.lower() for b in llm_cfg.get("blocked_model_substrings", ["gpt-oss"])]
        if "gpt-oss" not in blocked:
            blocked.append("gpt-oss")
        self.providers: list[Provider] = []
        self.skipped: list[str] = []
        self.log: Callable[[str], None] = print   # the runner points this at its Drive-mirrored run.log
        names = list(dict.fromkeys([*llm_cfg.get("providers", []),
                                    *[n for order in (llm_cfg.get("routing") or {}).values() for n in order]]))
        for name in names:
            try:
                self.providers.append(_FACTORY[name](llm_cfg, blocked))
            except LLMUnavailable as exc:
                self.skipped.append(str(exc))
            except KeyError:
                self.skipped.append(f"{name}: unknown provider")
        if not self.providers:
            raise LLMUnavailable("no LLM provider available: " + "; ".join(self.skipped))
        print(f"[llm] providers: {[p.name for p in self.providers]}")
        for why in self.skipped:
            print(f"[llm] skipped {why}")

    def order(self, task: str | None) -> list[Provider]:
        by_name = {p.name: p for p in self.providers}
        wanted = (self.cfg.get("routing") or {}).get(task or "") or self.cfg.get("providers", [])
        ordered = [by_name[n] for n in wanted if n in by_name]
        return ordered + [p for p in self.providers if p not in ordered and p.name in self.cfg.get("providers", [])]

    def json(self, system: str, prompt: str, temperature: float | None = None, task: str | None = None) -> Any:
        errors = []
        for p in self.order(task):
            if p.down:
                continue
            for attempt in range(2):
                t0 = time.monotonic()
                try:
                    out = extract_json(p.complete(system, prompt, temperature or self.temperature))
                    self.log(f"[llm] {task or 'call'}: {p.name} ok in {time.monotonic() - t0:.0f}s")
                    return out
                except LLMUnavailable as exc:
                    errors.append(str(exc))
                    self.log(f"[llm] {task or 'call'}: {p.name} failed after {time.monotonic() - t0:.0f}s: {str(exc)[:160]}")
                    break
                except ValueError:
                    errors.append(f"{p.name}: reply was not JSON")
                    time.sleep(1 + attempt)
        raise LLMUnavailable("all providers failed: " + " | ".join(errors[-6:]))


Waterfall = Router  # older name, kept for callers and tests
