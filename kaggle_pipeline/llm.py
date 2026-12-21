"""Free-tier LLM waterfall for the Kaggle batch.

Order comes from config/factory.yaml (llm.providers). Each provider is skipped when its key
is missing, and on quota/timeouts the next one is tried. Keys come from secret_store
(Kaggle Secrets, env, or the private secrets dataset) and are never logged.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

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
        last = ""
        for model in self.models[:3]:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            body = {"systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}}
            try:
                r = requests.post(url, json=body, timeout=240, headers={"x-goog-api-key": self.key})
            except requests.RequestException as exc:
                last = f"{model}: {type(exc).__name__}"
                continue
            if r.status_code != 200:
                last = f"{model}: HTTP {r.status_code}"
                continue
            try:
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            except (KeyError, IndexError, ValueError):
                last = f"{model}: bad response"
                continue
            if text.strip():
                print(f"[llm] ok provider=gemini model={model}")
                return text
        raise LLMUnavailable(f"gemini: {last}")


class ClaudeCLI(Provider):
    """Claude Code CLI signed in with CLAUDE_CODE_OAUTH_TOKEN; no tools, one turn, empty folder."""
    name = "claude_cli"
    max_calls = 60

    def __init__(self, prefer: list[str] | None = None, blocked: list[str] | None = None):
        super().__init__(prefer or ["sonnet"], blocked or [])
        self.models = list(self.prefer)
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
                r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=300, cwd=empty)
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
    "claude_cli": lambda cfg, blocked: ClaudeCLI(["sonnet"], blocked),
    "gemini": lambda cfg, blocked: Gemini(cfg.get("gemini_prefer", []), blocked),
    "groq": lambda cfg, blocked: Groq(cfg.get("groq_prefer", []), blocked),
    "openrouter": lambda cfg, blocked: OpenRouter(cfg.get("openrouter_prefer", []), blocked),
    "cerebras": lambda cfg, blocked: Cerebras(cfg.get("cerebras_prefer", []), blocked),
}


class Waterfall:
    def __init__(self, llm_cfg: dict[str, Any]):
        self.cfg = llm_cfg
        self.temperature = float(llm_cfg.get("temperature", 0.8))
        blocked = [b.lower() for b in llm_cfg.get("blocked_model_substrings", ["gpt-oss"])]
        if "gpt-oss" not in blocked:
            blocked.append("gpt-oss")
        self.providers: list[Provider] = []
        self.skipped: list[str] = []
        for name in llm_cfg.get("providers", []):
            try:
                self.providers.append(_FACTORY[name](llm_cfg, blocked))
            except LLMUnavailable as exc:
                self.skipped.append(str(exc))
            except KeyError:
                self.skipped.append(f"{name}: unknown provider")
        if not self.providers:
            raise LLMUnavailable("no LLM provider available: " + "; ".join(self.skipped))
        print(f"[llm] providers: {[p.name for p in self.providers]}")

    def json(self, system: str, prompt: str, temperature: float | None = None) -> Any:
        errors = []
        for p in self.providers:
            if p.down:
                continue
            for attempt in range(2):
                try:
                    return extract_json(p.complete(system, prompt, temperature or self.temperature))
                except LLMUnavailable as exc:
                    errors.append(str(exc))
                    break
                except ValueError:
                    errors.append(f"{p.name}: reply was not JSON")
                    time.sleep(1 + attempt)
        raise LLMUnavailable("all providers failed: " + " | ".join(errors[-6:]))
