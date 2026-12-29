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


LESSON_RENDERERS = ("manim", "object3d")


def is_lesson(channel: dict[str, Any]) -> bool:
    """The Study channel: a weekly long-form + Shorts from a curriculum (Manim diagrams or real-object 3D)."""
    return channel.get("renderer") in LESSON_RENDERERS


def load_curriculum(root: Path | None = None) -> dict[str, Any]:
    """The study channel's 12-week rotation: the file named by config/channels/study.yaml `curriculum`
    (config/objects_curriculum.yaml since 2027; config/study_curriculum.yaml was the System Design plan)."""
    root = root or repo_root()
    try:
        rel = load_channel("study", root).get("curriculum") or "config/study_curriculum.yaml"
    except (OSError, ValueError):
        rel = "config/study_curriculum.yaml"
    return _load(root / rel)


def cpu_profile(factory: dict[str, Any]) -> dict[str, Any]:
    """factory.yaml kaggle.cpu_fallback: what a run without a GPU changes."""
    return dict((factory.get("kaggle") or {}).get("cpu_fallback") or {})


def cpu_channels(channels: dict[str, dict[str, Any]], factory: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Channel configs for a CPU-only session: the cpu_fallback blender/visuals keys replace the channel's own
    (e.g. no animated Cycles shots, fewer samples) and the AI video hook is off. Manim channels are unchanged."""
    prof = cpu_profile(factory)
    out = copy.deepcopy(channels)
    for ch in out.values():
        if ch.get("renderer") != "blender":
            continue
        for section in ("blender", "visuals"):
            ch.setdefault(section, {}).update(copy.deepcopy(prof.get(section) or {}))
        hook = ch["visuals"].get("ai_video_hook")
        if isinstance(hook, dict):
            hook["enabled"] = False
    return out


def video_spec(channel: dict[str, Any], kind: str) -> dict[str, Any]:
    """Width/height/fps/duration bounds for one kind (study has per-kind specs)."""
    video = channel["video"]
    if kind in video and isinstance(video[kind], dict):
        return copy.deepcopy(video[kind])
    return copy.deepcopy(video)
