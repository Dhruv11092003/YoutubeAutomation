"""Linking published videos to their production, plus Studio-CSV and manual imports.

Workflow after a MANUAL upload:
    python hiddenmind.py register --production P0007 --video https://youtube.com/shorts/XXXXXXXXXXX

Studio-only Shorts metrics ("Shown in feed", "Viewed vs. swiped away" / "Stayed to
watch") are not exposed by the Analytics API. Export Advanced Mode -> Content table
from YouTube Studio as CSV and run:
    python hiddenmind.py import-csv "Table data.csv" --as-of 2026-11-20
Rows are appended as source='csv' snapshots; nothing already stored is changed.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import Database, duration_bucket, parse_ts
from .youtube_data import parse_video_id

# Studio column headers vary by language, version and report. Lower-cased, stripped.
COLUMN_ALIASES: dict[str, list[str]] = {
    "video_id": ["content", "video", "video id", "content id"],
    "title": ["video title", "title"],
    "published_at": ["video publish time", "publish time", "published"],
    "views": ["views"],
    "engaged_views": ["engaged views"],
    "shown_in_feed": ["shown in feed", "shorts feed impressions", "impressions"],
    "viewed_rate": ["viewed (vs. swiped away) (%)", "viewed vs. swiped away (%)", "viewed (%)",
                    "stayed to watch (%)", "viewed vs swiped away (%)"],
    "swiped_away_rate": ["swiped away (%)"],
    "avg_view_duration": ["average view duration"],
    "avg_view_percentage": ["average percentage viewed (%)", "average percentage viewed"],
    "watch_minutes": ["watch time (hours)", "watch time (minutes)"],
    "likes": ["likes"],
    "comments": ["comments added", "comments"],
    "shares": ["shares"],
    "subscribers_gained": ["subscribers gained"],
    "subscribers_lost": ["subscribers lost"],
    "estimated_revenue": ["estimated revenue (usd)", "estimated revenue"],
    "estimated_ad_revenue": ["estimated ad revenue (usd)", "estimated ad revenue"],
    "rpm": ["rpm (usd)", "rpm"],
    "cpm": ["cpm (usd)", "cpm", "playback-based cpm (usd)"],
}

REQUIRED_MANIFEST_KEYS = ("topic", "content_pillar", "hook_type", "storytelling_format", "narration_voice",
                          "visual_approach", "music_style", "duration_seconds", "script_text")


def load_manifest(db: Database, cfg: dict, production_id: str) -> dict:
    prod = db.get_production(production_id)
    if prod:
        return prod["manifest"]
    path = Path(cfg["productions_dir"]) / production_id / "manifest.json"
    if path.exists():
        manifest = json.loads(path.read_text(encoding="utf-8"))
        db.upsert_production(production_id, manifest)
        return manifest
    raise FileNotFoundError(f"no production manifest for {production_id} (looked in DB and {path})")


def manifest_to_attributes(manifest: dict) -> dict[str, Any]:
    a = manifest.get("attributes", manifest)
    segments = manifest.get("segments") or []
    attrs = {
        "title": manifest.get("title"),
        "topic": a.get("topic"),
        "content_pillar": a.get("content_pillar"),
        "hook_type": a.get("hook_type"),
        "hook_text": a.get("hook_text") or (segments[0]["text"] if segments else None),
        "script_structure": [s["type"] for s in segments] or a.get("script_structure"),
        "storytelling_format": a.get("storytelling_format"),
        "narration_voice": a.get("narration_voice"),
        "narration_wpm": a.get("narration_wpm"),
        "narration_pace": a.get("narration_pace"),
        "pause_style": a.get("pause_style"),
        "duration_seconds": a.get("duration_seconds"),
        "subtitle_style": a.get("subtitle_style"),
        "visual_approach": a.get("visual_approach"),
        "music_style": a.get("music_style"),
        "editing_style": a.get("editing_style"),
        "sfx_style": a.get("sfx_style"),
        "audio_intensity": a.get("audio_intensity"),
        "generation_date": manifest.get("generation_date"),
        "quality_score": manifest.get("scores", {}).get("quality"),
        "research_quality_score": manifest.get("scores", {}).get("research"),
        "editorial_score": manifest.get("scores", {}).get("editorial"),
        "monetization_risk_score": manifest.get("scores", {}).get("monetization_risk"),
        "monetization_flags": manifest.get("monetization_flags", []),
        "experiment_id": (manifest.get("experiment") or {}).get("experiment_id"),
        "experiment_arm": (manifest.get("experiment") or {}).get("arm"),
        "script_text": a.get("script_text") or " ".join(s.get("text", "") for s in segments),
        "segments_json": segments,
    }
    attrs["duration_bucket"] = duration_bucket(attrs["duration_seconds"])
    return attrs


def register_published_video(db: Database, cfg: dict, video: str, production_id: str,
                             published_at: str | None = None, client=None, allow_unreviewed: bool = False) -> dict:
    """Associate a manually uploaded YouTube video with the production that created it."""
    video_id = parse_video_id(video)
    manifest = load_manifest(db, cfg, production_id)
    prod = db.get_production(production_id)
    # Uploading is the human approval step: a person watched the video in Drive and chose to publish it.
    if prod and prod["status"] not in ("approved_for_upload", "needs_review", "published") and not allow_unreviewed:
        raise PermissionError(
            f"production {production_id} is '{prod['status']}', not 'approved_for_upload'. Videos must pass "
            "editorial + monetization review and human review before they enter the learning history. "
            "Use --allow-unreviewed only for videos uploaded before this system existed.")
    missing = [k for k in REQUIRED_MANIFEST_KEYS if not manifest_to_attributes(manifest).get(k)]
    attrs = manifest_to_attributes(manifest)
    if client is not None:
        try:
            meta = client.video_metadata([video_id])
            if meta:
                published_at = published_at or meta[0].published_at
                attrs["title"] = attrs.get("title") or meta[0].title
                if meta[0].duration_seconds:
                    attrs["duration_seconds"] = meta[0].duration_seconds
                    attrs["duration_bucket"] = duration_bucket(meta[0].duration_seconds)
        except Exception as exc:  # registration must still work offline
            missing.append(f"(metadata lookup failed: {exc})")
    if not published_at:
        raise ValueError("published_at is required when the YouTube API is not available (use --published-at)")
    db.register_video(video_id, published_at, attrs, production_id=production_id)
    if prod:
        db.set_production_status(production_id, "published", note=f"linked to YouTube video {video_id}")
    return {"video_id": video_id, "production_id": production_id, "published_at": published_at,
            "missing_attributes": missing}


# --------------------------------------------------------------------- CSV
def _normalise_header(h: str) -> str:
    return re.sub(r"\s+", " ", h.replace("﻿", "").strip().lower())


def _map_columns(headers: list[str]) -> dict[str, str]:
    norm = {_normalise_header(h): h for h in headers}
    mapping = {}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in norm:
                mapping[field] = norm[alias]
                break
    return mapping


def _parse_number(raw: str | None, field: str) -> float | None:
    if raw is None:
        return None
    s = raw.strip().replace(",", "").replace("%", "").replace("$", "")
    if s in ("", "—", "-", "N/A"):
        return None
    if field == "avg_view_duration" and ":" in s:  # h:mm:ss or m:ss
        parts = [float(p) for p in s.split(":")]
        secs = 0.0
        for p in parts:
            secs = secs * 60 + p
        return secs
    try:
        return float(s)
    except ValueError:
        return None


def label_for_age(cfg: dict, age_hours: float) -> str | None:
    """Closest schedule label whose window contains this age."""
    for slot in cfg["snapshots"]["schedule"]:
        if slot["age_hours"] <= age_hours <= slot["age_hours"] + slot["tolerance_hours"]:
            return slot["label"]
    return None


def import_studio_csv(db: Database, cfg: dict, path: str | Path, as_of: str | None = None,
                      label: str | None = None) -> dict[str, Any]:
    """Import a YouTube Studio 'Table data.csv' export.

    as_of: the date the export was taken (defaults to now). Used to work out each
    video's age and therefore which snapshot label the row belongs to.
    """
    as_of_dt = parse_ts(as_of) if as_of else datetime.now(timezone.utc)
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        mapping = _map_columns(reader.fieldnames or [])
        if "video_id" not in mapping:
            raise ValueError(f"CSV has no video ID column (expected one of {COLUMN_ALIASES['video_id']}); "
                             f"headers: {reader.fieldnames}")
        imported, skipped = [], []
        for row in reader:
            raw_id = (row.get(mapping["video_id"]) or "").strip()
            if not raw_id or raw_id.lower() == "total":
                continue
            try:
                vid = parse_video_id(raw_id)
            except ValueError:
                skipped.append((raw_id, "not a video id"))
                continue
            video = db.get_video(vid)
            if not video:
                skipped.append((vid, "not registered — run `register` first so it links to its production"))
                continue
            age_h = (as_of_dt - parse_ts(video["published_at"])).total_seconds() / 3600
            lab = label or label_for_age(cfg, age_h)
            if not lab:
                skipped.append((vid, f"age {age_h:.0f}h is outside every snapshot window; pass --label to force"))
                continue
            metrics = {f: _parse_number(row.get(col), f) for f, col in mapping.items() if f not in ("video_id", "title", "published_at")}
            if "watch_minutes" in mapping and "hours" in mapping["watch_minutes"].lower() and metrics.get("watch_minutes") is not None:
                metrics["watch_minutes"] *= 60
            if metrics.get("viewed_rate") is not None and metrics.get("swiped_away_rate") is None:
                metrics["swiped_away_rate"] = 100 - metrics["viewed_rate"]
            sid = db.insert_snapshot(vid, lab, "csv", metrics, age_hours=round(age_h, 1),
                                     data_complete_through=as_of_dt.date().isoformat(), raw=row)
            (imported if sid else skipped).append((vid, lab) if sid else (vid, f"{lab} csv snapshot already exists (kept original)"))
    return {"imported": imported, "skipped": skipped, "columns_mapped": mapping}


def import_manual(db: Database, video: str, label: str, metrics: dict[str, Any], note: str = "") -> int | None:
    vid = parse_video_id(video)
    if not db.get_video(vid):
        raise KeyError(f"video {vid} is not registered")
    return db.insert_snapshot(vid, label, "manual", metrics, raw={"note": note})
