"""Configuration loading. All paths are resolved relative to the project root."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "learning_config.json"

_PATH_KEYS = (
    "database_path", "strategy_path", "strategy_history_dir", "pending_approvals_path",
    "next_plan_path", "topic_backlog_path", "productions_dir", "reports_dir", "reviews_dir",
)


class Config(dict):
    """dict with resolved paths and a `root` attribute."""

    root: Path

    def path(self, key: str) -> Path:
        return Path(self[key])


def load_config(path: str | os.PathLike | None = None, root: str | os.PathLike | None = None,
                overrides: dict[str, Any] | None = None) -> Config:
    """Load the learning config.

    `root` lets the synthetic demo and the tests run in an isolated directory so they
    can never touch the real database or strategy file.
    """
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with open(cfg_path, encoding="utf-8") as fh:
        raw = json.load(fh)
    raw = _strip_comments(raw)
    if overrides:
        raw = _deep_merge(raw, overrides)
    base = Path(root) if root else PROJECT_ROOT
    cfg = Config(raw)
    cfg.root = base
    for key in _PATH_KEYS:
        if key in cfg:
            p = Path(cfg[key])
            cfg[key] = str(p if p.is_absolute() else base / p)
    yt = cfg.get("youtube", {})
    for key in ("client_secrets_path", "token_path"):
        if key in yt:
            p = Path(yt[key])
            yt[key] = str(p if p.is_absolute() else PROJECT_ROOT / p)
    return cfg


def _strip_comments(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_comments(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [_strip_comments(v) for v in obj]
    return obj


def _deep_merge(a: dict, b: dict) -> dict:
    out = copy.deepcopy(a)
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out
