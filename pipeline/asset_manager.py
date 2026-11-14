"""Licensed asset handling: download cache, per-video asset manifest, cross-video reuse tracking.

Every asset in a final video has a manifest entry: name, source URL, creator,
licence (+ URL), retrieval date, intended scene, and whether attribution is required.
Original assets (motion graphics, the procedural score, synthesized SFX) are listed
too, marked `original`.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import net
from .settings import ROOT

USAGE = ROOT / "data" / "asset_usage.json"
CACHE = ROOT / ".cache" / "assets"
LICENSES = {
    "pexels": ("Pexels License", "https://www.pexels.com/license/", False),
    "pixabay": ("Pixabay Content License", "https://pixabay.com/service/license-summary/", False),
    "original": ("Original work (The Hidden Mind)", "", False),
}
ACCEPTED_COMMONS = ("public domain", "pd", "cc0", "cc by 4.0", "cc by 3.0", "cc by 2.0", "cc by 2.5", "cc-by")


@dataclass
class Asset:
    asset_id: str
    asset_type: str               # footage | image | music | sfx | animation | font
    source: str                   # pexels | pixabay | wikimedia | original
    name: str = ""
    source_url: str = ""
    download_url: str = ""
    creator: str = ""
    creator_url: str = ""
    license: str = ""
    license_url: str = ""
    attribution_required: bool = False
    attribution_text: str = ""
    retrieval_date: str = ""
    intended_scene: int | None = None
    file: str = ""
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    is_original_generated: bool = False
    relevance: float | None = None
    selection_notes: list[str] = field(default_factory=list)

    def ledger(self) -> dict:
        d = asdict(self)
        d["is_realistic_synthetic"] = False
        d["depicts_real_person"] = False
        return d


def fetch(asset: Asset) -> Path:
    ext = ".mp4" if asset.asset_type == "footage" else (".jpg" if asset.asset_type == "image" else ".bin")
    dest = CACHE / f"{asset.asset_id.replace(':', '_')}{ext}"
    net.download(asset.download_url, dest, timeout=300)
    asset.file = str(dest)
    asset.retrieval_date = asset.retrieval_date or time.strftime("%Y-%m-%d")
    return dest


def load_usage() -> dict:
    return json.loads(USAGE.read_text(encoding="utf-8")) if USAGE.exists() else {}


def record_usage(production_id: str, assets: list[Asset]) -> None:
    u = load_usage()
    for a in assets:
        if a.source != "original":
            u.setdefault(a.asset_id, [])
            if production_id not in u[a.asset_id]:
                u[a.asset_id].append(production_id)
    USAGE.parent.mkdir(parents=True, exist_ok=True)
    USAGE.write_text(json.dumps(u, indent=1), encoding="utf-8")


def original(asset_id: str, asset_type: str, name: str, scene: int | None = None) -> Asset:
    lic, url, _ = LICENSES["original"]
    return Asset(asset_id=asset_id, asset_type=asset_type, source="original", name=name, license=lic, license_url=url,
                 creator="The Hidden Mind", retrieval_date=time.strftime("%Y-%m-%d"), intended_scene=scene,
                 is_original_generated=True)


def write_manifest(assets: list[Asset], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([asdict(a) for a in assets], indent=2), encoding="utf-8")
    return path


def attribution_lines(assets: list[Asset]) -> list[str]:
    lines = []
    for a in assets:
        if a.source in ("pexels", "pixabay") and a.creator:
            lines.append(f"Footage: {a.creator} on {a.source.capitalize()}")
        if a.attribution_required and a.attribution_text:
            lines.append(a.attribution_text)
    return sorted(set(lines))
