"""Runtime settings and secrets.

Secrets come ONLY from environment variables (GitHub Secrets in Actions, a local
`.env` file on your computer). They are never written to disk, logs or reports.
`.env` is git-ignored; copy `.env.example` to `.env` to run locally.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SECRET_NAMES = (
    "GEMINI_API_KEY", "PEXELS_API_KEY", "PIXABAY_API_KEY", "OPENALEX_API_KEY", "GROQ_API_KEY",
    "GDRIVE_TOKEN_JSON", "YOUTUBE_TOKEN_JSON", "SEMANTIC_SCHOLAR_API_KEY", "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID", "HORDE_API_KEY", "YOUTUBE_API_KEY", "YOUTUBE_UPLOAD_TOKEN_JSON", "YOUTUBE_UPLOAD_TOKEN_JSON_HI", "YOUTUBE_TOKEN_JSON_HI",
    "CEREBRAS_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY",
)


def load_dotenv(path: Path | None = None) -> None:
    """Minimal .env loader (no dependency). Existing environment variables win."""
    p = path or ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip().strip('"').strip("'")
        os.environ.setdefault(k.strip(), v)


def secret(name: str) -> str | None:
    v = os.environ.get(name)
    return v.strip() if v and v.strip() else None


def secret_values() -> list[str]:
    """Every configured secret value, used by the log redactor."""
    out = []
    for n in SECRET_NAMES:
        v = secret(n)
        if v:
            out.append(v)
            if v.startswith("{"):  # JSON tokens: also redact the inner token strings
                try:
                    for val in json.loads(v).values():
                        if isinstance(val, str) and len(val) > 12:
                            out.append(val)
                except json.JSONDecodeError:
                    pass
    return out


@dataclass
class Settings:
    channel: dict = field(default_factory=dict)
    work_dir: Path = ROOT / "work"
    output_dir: Path = ROOT / "output"
    cache_dir: Path = ROOT / ".cache"
    models_dir: Path = ROOT / ".cache" / "models"
    offline: bool = False          # tests / dry runs: never call external services
    gemini_model: str | None = None

    @property
    def has_gemini(self) -> bool:
        return bool(secret("GEMINI_API_KEY")) and not self.offline

    @property
    def has_pexels(self) -> bool:
        return bool(secret("PEXELS_API_KEY")) and not self.offline

    @property
    def has_pixabay(self) -> bool:
        return bool(secret("PIXABAY_API_KEY")) and not self.offline

    @property
    def has_drive(self) -> bool:
        return bool(secret("GDRIVE_TOKEN_JSON")) and not self.offline


def load_settings(offline: bool | None = None) -> Settings:
    load_dotenv()
    channel = json.loads((ROOT / "channel.json").read_text(encoding="utf-8"))
    lang = os.environ.get("HM_LANG", "en").lower()
    overlay = ROOT / "channels" / f"{lang}.json"
    if lang != "en" and overlay.exists():  # another-language channel: same pipeline, different voice/Drive/upload key
        for k, v in json.loads(overlay.read_text(encoding="utf-8")).items():
            channel[k] = {**channel[k], **v} if isinstance(v, dict) and isinstance(channel.get(k), dict) else v
    off = offline if offline is not None else os.environ.get("HIDDEN_MIND_OFFLINE") == "1"
    s = Settings(channel=channel, offline=off, gemini_model=os.environ.get("GEMINI_MODEL") or None)
    for d in (s.work_dir, s.output_dir, s.cache_dir, s.models_dir):
        d.mkdir(parents=True, exist_ok=True)
    return s
