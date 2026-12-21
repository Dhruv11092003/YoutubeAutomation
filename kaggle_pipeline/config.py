"""Load factory, channel and curriculum YAML."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

PACKAGE_DIR = Path(__file__).resolve().parent


def repo_root() -> Path:
    """The folder holding config/ and kaggle_pipeline/ (the repo, or the extracted kernel bundle)."""
    env = os.environ.get("FACTORY_ROOT")
    if env:
        return Path(env)
    return PACKAGE_DIR.parent


def _load(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def load_factory(root: Path | None = None) -> dict[str, Any]:
    root = root or repo_root()
    return _load(root / "config" / "factory.yaml")


def load_channel(name: str, root: Path | None = None) -> dict[str, Any]:
    root = root or repo_root()
    cfg = _load(root / "config" / "channels" / f"{name}.yaml")
    if cfg.get("name") != name:
        raise ValueError(f"config/channels/{name}.yaml has name={cfg.get('name')!r}")
    return cfg


def load_channels(root: Path | None = None) -> dict[str, dict[str, Any]]:
    factory = load_factory(root)
    return {name: load_channel(name, root) for name in factory["channels"]}


def load_curriculum(root: Path | None = None) -> dict[str, Any]:
    """The study channel's 12-week rotation (config/study_curriculum.yaml)."""
    root = root or repo_root()
    return _load(root / "config" / "study_curriculum.yaml")


def video_spec(channel: dict[str, Any], kind: str) -> dict[str, Any]:
    """Width/height/fps/duration bounds for one kind (study has per-kind specs)."""
    video = channel["video"]
    if kind in video and isinstance(video[kind], dict):
        return copy.deepcopy(video[kind])
    return copy.deepcopy(video)
