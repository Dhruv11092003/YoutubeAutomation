"""SQLite performance-intelligence database.

Design rules
------------
* Snapshots are APPEND-ONLY. `insert_snapshot` never updates an existing row; a
  duplicate (video, label, source) is rejected and reported. A trigger enforces this
  at the database level too, so no code path can silently rewrite history.
* Every published video is linked to the production manifest that created it, so
  every creative choice (topic, hook, format, voice, visuals, music, duration...)
  is available to the learning engine.
* Synthetic (simulated) data is flagged with `is_synthetic = 1` and, by convention,
  lives in a separate database file. Analysis excludes it unless explicitly asked.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS productions (
    production_id   TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'draft',
    manifest_json   TEXT NOT NULL,
    editorial_json  TEXT,
    monetization_json TEXT,
    status_history  TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS videos (
    video_id              TEXT PRIMARY KEY,
    production_id         TEXT REFERENCES productions(production_id),
    title                 TEXT,
    published_at          TEXT NOT NULL,
    registered_at         TEXT NOT NULL,
    is_synthetic          INTEGER NOT NULL DEFAULT 0,
    topic                 TEXT,
    content_pillar        TEXT,
    hook_type             TEXT,
    hook_text             TEXT,
    script_structure      TEXT,
    storytelling_format   TEXT,
    narration_voice       TEXT,
    narration_wpm         REAL,
    narration_pace        TEXT,
    pause_style           TEXT,
    duration_seconds      REAL,
    duration_bucket       TEXT,
    subtitle_style        TEXT,
    visual_approach       TEXT,
    music_style           TEXT,
    editing_style         TEXT,
    sfx_style             TEXT,
    audio_intensity       TEXT,
    generation_date       TEXT,
    quality_score         REAL,
    research_quality_score REAL,
    editorial_score       REAL,
    monetization_risk_score REAL,
    monetization_flags    TEXT,
    experiment_id         TEXT,
    experiment_arm        TEXT,
    script_text           TEXT,
    segments_json         TEXT
);

CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id             TEXT NOT NULL REFERENCES videos(video_id),
    label                TEXT NOT NULL,
    source               TEXT NOT NULL,
    collected_at         TEXT NOT NULL,
    age_hours            REAL,
    data_complete_through TEXT,
    views                REAL,
    engaged_views        REAL,
    shown_in_feed        REAL,
    viewed_rate          REAL,
    swiped_away_rate     REAL,
    avg_view_duration    REAL,
    avg_view_percentage  REAL,
    watch_minutes        REAL,
    likes                REAL,
    comments             REAL,
    shares               REAL,
    subscribers_gained   REAL,
    subscribers_lost     REAL,
    estimated_revenue    REAL,
    estimated_ad_revenue REAL,
    rpm                  REAL,
    cpm                  REAL,
    raw_json             TEXT,
    UNIQUE (video_id, label, source)
);

CREATE TRIGGER IF NOT EXISTS snapshots_no_update
BEFORE UPDATE ON snapshots
BEGIN
    SELECT RAISE(ABORT, 'snapshots are append-only; historical snapshots may not be modified');
END;

CREATE TRIGGER IF NOT EXISTS snapshots_no_delete
BEFORE DELETE ON snapshots
BEGIN
    SELECT RAISE(ABORT, 'snapshots are append-only; historical snapshots may not be deleted');
END;

CREATE TABLE IF NOT EXISTS retention_points (
    snapshot_id          INTEGER NOT NULL REFERENCES snapshots(snapshot_id),
    elapsed_ratio        REAL NOT NULL,
    audience_watch_ratio REAL,
    relative_retention   REAL,
    PRIMARY KEY (snapshot_id, elapsed_ratio)
);

CREATE TABLE IF NOT EXISTS traffic_sources (
    snapshot_id   INTEGER NOT NULL REFERENCES snapshots(snapshot_id),
    source_type   TEXT NOT NULL,
    views         REAL,
    watch_minutes REAL,
    PRIMARY KEY (snapshot_id, source_type)
);

CREATE TABLE IF NOT EXISTS asset_ledger (
    asset_id              TEXT PRIMARY KEY,
    asset_type            TEXT NOT NULL,   -- footage|image|music|sfx|animation|voice|font
    source                TEXT,            -- e.g. pexels, generated:remotion, youtube-audio-library
    source_url            TEXT,
    license               TEXT,
    license_url           TEXT,
    attribution_required  INTEGER NOT NULL DEFAULT 0,
    attribution_text      TEXT,
    is_original_generated INTEGER NOT NULL DEFAULT 0,
    is_realistic_synthetic INTEGER NOT NULL DEFAULT 0,
    depicts_real_person   INTEGER NOT NULL DEFAULT 0,
    depicts_real_event    INTEGER NOT NULL DEFAULT 0,
    recorded_at           TEXT NOT NULL,
    notes                 TEXT
);

CREATE TABLE IF NOT EXISTS production_assets (
    production_id TEXT NOT NULL,
    asset_id      TEXT NOT NULL,
    scene_index   INTEGER NOT NULL,
    PRIMARY KEY (production_id, asset_id, scene_index)
);

CREATE TABLE IF NOT EXISTS experiments (
    experiment_id   TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    variable        TEXT NOT NULL,
    hypothesis      TEXT NOT NULL,
    control         TEXT NOT NULL,
    variant         TEXT NOT NULL,
    metric          TEXT NOT NULL DEFAULT 'composite',
    videos_per_arm  INTEGER NOT NULL,
    eval_window     TEXT NOT NULL,
    status          TEXT NOT NULL,     -- proposed|running|concluded|abandoned
    created_at      TEXT NOT NULL,
    started_at      TEXT,
    concluded_at    TEXT,
    extensions      INTEGER NOT NULL DEFAULT 0,
    result_json     TEXT,
    decision        TEXT,
    origin          TEXT
);

CREATE TABLE IF NOT EXISTS strategy_changes (
    change_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    version       INTEGER NOT NULL,
    changed_at    TEXT NOT NULL,
    level         INTEGER NOT NULL,
    path          TEXT NOT NULL,
    old_value     TEXT,
    new_value     TEXT,
    reason        TEXT,
    evidence_json TEXT,
    status        TEXT NOT NULL DEFAULT 'applied'   -- applied|pending_approval|rejected|rolled_back
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    run_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at       TEXT NOT NULL,
    phase        TEXT NOT NULL,
    n_videos     INTEGER NOT NULL,
    window       TEXT NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_call_log (
    call_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    called_at TEXT NOT NULL,
    api       TEXT NOT NULL,
    purpose   TEXT NOT NULL,
    video_id  TEXT,
    ok        INTEGER NOT NULL,
    detail    TEXT
);
"""

VIDEO_ATTRIBUTE_FIELDS = (
    "topic", "content_pillar", "hook_type", "hook_text", "script_structure", "storytelling_format",
    "narration_voice", "narration_wpm", "narration_pace", "pause_style", "duration_seconds",
    "duration_bucket", "subtitle_style", "visual_approach", "music_style", "editing_style",
    "sfx_style", "audio_intensity", "generation_date", "quality_score", "research_quality_score",
    "editorial_score", "monetization_risk_score", "monetization_flags", "experiment_id",
    "experiment_arm", "script_text", "segments_json", "title",
)

SNAPSHOT_METRIC_FIELDS = (
    "views", "engaged_views", "shown_in_feed", "viewed_rate", "swiped_away_rate",
    "avg_view_duration", "avg_view_percentage", "watch_minutes", "likes", "comments", "shares",
    "subscribers_gained", "subscribers_lost", "estimated_revenue", "estimated_ad_revenue", "rpm", "cpm",
)


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def duration_bucket(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    if seconds < 30:
        return "under_30s"
    if seconds < 40:
        return "30_39s"
    if seconds < 50:
        return "40_49s"
    return "50_60s"


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------ meta
    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
        self.conn.commit()

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    # ----------------------------------------------------------- productions
    def upsert_production(self, production_id: str, manifest: dict, status: str = "draft") -> None:
        existing = self.get_production(production_id)
        if existing:
            self.conn.execute("UPDATE productions SET manifest_json = ? WHERE production_id = ?",
                              (json.dumps(manifest), production_id))
        else:
            self.conn.execute(
                "INSERT INTO productions(production_id, created_at, status, manifest_json, status_history) VALUES (?,?,?,?,?)",
                (production_id, utcnow(), status, json.dumps(manifest),
                 json.dumps([{"status": status, "at": utcnow(), "note": "created"}])))
        self.conn.commit()

    def get_production(self, production_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM productions WHERE production_id = ?", (production_id,)).fetchone()
        if not row:
            return None
        out = dict(row)
        out["manifest"] = json.loads(out.pop("manifest_json"))
        out["status_history"] = json.loads(out["status_history"] or "[]")
        for k in ("editorial_json", "monetization_json"):
            out[k] = json.loads(out[k]) if out[k] else None
        return out

    def set_production_status(self, production_id: str, status: str, note: str = "",
                              editorial: dict | None = None, monetization: dict | None = None) -> None:
        prod = self.get_production(production_id)
        if not prod:
            raise KeyError(f"unknown production {production_id}")
        history = prod["status_history"] + [{"status": status, "at": utcnow(), "note": note}]
        self.conn.execute(
            "UPDATE productions SET status = ?, status_history = ?, editorial_json = COALESCE(?, editorial_json), "
            "monetization_json = COALESCE(?, monetization_json) WHERE production_id = ?",
            (status, json.dumps(history), json.dumps(editorial) if editorial else None,
             json.dumps(monetization) if monetization else None, production_id))
        self.conn.commit()

    def all_productions(self) -> list[dict]:
        ids = [r["production_id"] for r in self.conn.execute("SELECT production_id FROM productions ORDER BY created_at")]
        return [self.get_production(i) for i in ids]

    # ---------------------------------------------------------------- videos
    def register_video(self, video_id: str, published_at: str, attributes: dict, production_id: str | None = None,
                       is_synthetic: bool = False) -> None:
        cols = {k: attributes.get(k) for k in VIDEO_ATTRIBUTE_FIELDS}
        for k in ("script_structure", "monetization_flags", "segments_json"):
            if cols.get(k) is not None and not isinstance(cols[k], str):
                cols[k] = json.dumps(cols[k])
        if cols.get("duration_bucket") is None:
            cols["duration_bucket"] = duration_bucket(cols.get("duration_seconds"))
        existing = self.conn.execute("SELECT video_id FROM videos WHERE video_id = ?", (video_id,)).fetchone()
        if existing:
            raise ValueError(f"video {video_id} is already registered")
        names = ["video_id", "production_id", "published_at", "registered_at", "is_synthetic", *cols.keys()]
        values = [video_id, production_id, published_at, utcnow(), int(is_synthetic), *cols.values()]
        self.conn.execute(f"INSERT INTO videos({','.join(names)}) VALUES ({','.join('?' * len(names))})", values)
        self.conn.commit()

    def get_video(self, video_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM videos WHERE video_id = ?", (video_id,)).fetchone()
        return _decode_video(row) if row else None

    def videos(self, include_synthetic: bool = False) -> list[dict]:
        q = "SELECT * FROM videos" + ("" if include_synthetic else " WHERE is_synthetic = 0") + " ORDER BY published_at"
        return [_decode_video(r) for r in self.conn.execute(q)]

    # ------------------------------------------------------------- snapshots
    def has_snapshot(self, video_id: str, label: str, source: str | None = None) -> bool:
        q = "SELECT 1 FROM snapshots WHERE video_id = ? AND label = ?"
        args: list[Any] = [video_id, label]
        if source:
            q += " AND source = ?"
            args.append(source)
        return self.conn.execute(q, args).fetchone() is not None

    def insert_snapshot(self, video_id: str, label: str, source: str, metrics: dict, age_hours: float | None = None,
                        data_complete_through: str | None = None, raw: Any = None,
                        collected_at: str | None = None) -> int | None:
        """Append a snapshot. Returns snapshot_id, or None if one already exists (never overwrites)."""
        if self.has_snapshot(video_id, label, source):
            return None
        vals = {k: _num(metrics.get(k)) for k in SNAPSHOT_METRIC_FIELDS}
        names = ["video_id", "label", "source", "collected_at", "age_hours", "data_complete_through", "raw_json", *vals]
        values = [video_id, label, source, collected_at or utcnow(), age_hours, data_complete_through,
                  json.dumps(raw) if raw is not None else None, *vals.values()]
        cur = self.conn.execute(f"INSERT INTO snapshots({','.join(names)}) VALUES ({','.join('?' * len(names))})", values)
        self.conn.commit()
        return cur.lastrowid

    def add_retention_curve(self, snapshot_id: int, points: Iterable[tuple[float, float | None, float | None]]) -> None:
        self.conn.executemany(
            "INSERT OR IGNORE INTO retention_points(snapshot_id, elapsed_ratio, audience_watch_ratio, relative_retention) VALUES (?,?,?,?)",
            [(snapshot_id, *p) for p in points])
        self.conn.commit()

    def add_traffic_sources(self, snapshot_id: int, rows: Iterable[tuple[str, float | None, float | None]]) -> None:
        self.conn.executemany(
            "INSERT OR IGNORE INTO traffic_sources(snapshot_id, source_type, views, watch_minutes) VALUES (?,?,?,?)",
            [(snapshot_id, *r) for r in rows])
        self.conn.commit()

    def snapshots_for(self, video_id: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM snapshots WHERE video_id = ? ORDER BY collected_at, snapshot_id", (video_id,))]

    def merged_snapshot(self, video_id: str, label: str) -> dict | None:
        """Combine API, CSV and manual rows for one label.

        API values win for API-native metrics; CSV/manual rows fill metrics the API
        does not expose (e.g. viewed-vs-swiped-away). No row is modified.
        """
        rows = [dict(r) for r in self.conn.execute(
            "SELECT * FROM snapshots WHERE video_id = ? AND label = ?", (video_id, label))]
        if not rows:
            return None
        priority = {"api": 0, "csv": 1, "manual": 2, "synthetic": 3}
        rows.sort(key=lambda r: priority.get(r["source"], 9))
        merged: dict[str, Any] = {"video_id": video_id, "label": label, "sources": [r["source"] for r in rows],
                                  "snapshot_ids": [r["snapshot_id"] for r in rows]}
        for field in SNAPSHOT_METRIC_FIELDS:
            merged[field] = next((r[field] for r in rows if r[field] is not None), None)
        merged["age_hours"] = rows[0]["age_hours"]
        return merged

    def retention_curve(self, video_id: str, label: str | None = None) -> list[dict]:
        q = ("SELECT rp.* FROM retention_points rp JOIN snapshots s ON s.snapshot_id = rp.snapshot_id "
             "WHERE s.video_id = ?")
        args: list[Any] = [video_id]
        if label:
            q += " AND s.label = ?"
            args.append(label)
        q += " ORDER BY s.snapshot_id DESC, rp.elapsed_ratio"
        rows = [dict(r) for r in self.conn.execute(q, args)]
        if not rows:
            return []
        latest = rows[0]["snapshot_id"]
        return [r for r in rows if r["snapshot_id"] == latest]

    def traffic_for(self, video_id: str) -> list[dict]:
        q = ("SELECT ts.* , s.label FROM traffic_sources ts JOIN snapshots s ON s.snapshot_id = ts.snapshot_id "
             "WHERE s.video_id = ? ORDER BY s.snapshot_id DESC")
        rows = [dict(r) for r in self.conn.execute(q, (video_id,))]
        if not rows:
            return []
        latest = rows[0]["snapshot_id"]
        return [r for r in rows if r["snapshot_id"] == latest]

    # ----------------------------------------------------------------- assets
    def record_asset(self, asset: dict) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO asset_ledger(asset_id, asset_type, source, source_url, license, license_url, "
            "attribution_required, attribution_text, is_original_generated, is_realistic_synthetic, depicts_real_person, "
            "depicts_real_event, recorded_at, notes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (asset["asset_id"], asset.get("asset_type", "unknown"), asset.get("source"), asset.get("source_url"),
             asset.get("license"), asset.get("license_url"), int(bool(asset.get("attribution_required"))),
             asset.get("attribution_text"), int(bool(asset.get("is_original_generated"))),
             int(bool(asset.get("is_realistic_synthetic"))), int(bool(asset.get("depicts_real_person"))),
             int(bool(asset.get("depicts_real_event"))), utcnow(), asset.get("notes")))
        self.conn.commit()

    def get_asset(self, asset_id: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM asset_ledger WHERE asset_id = ?", (asset_id,)).fetchone()
        return dict(row) if row else None

    def link_production_assets(self, production_id: str, scenes: list[dict]) -> None:
        rows = []
        for i, scene in enumerate(scenes):
            for aid in scene.get("asset_ids", []):
                rows.append((production_id, aid, i))
        self.conn.executemany("INSERT OR IGNORE INTO production_assets VALUES (?,?,?)", rows)
        self.conn.commit()

    def asset_sequences(self, exclude_production: str | None = None) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for r in self.conn.execute("SELECT * FROM production_assets ORDER BY production_id, scene_index"):
            if r["production_id"] == exclude_production:
                continue
            out.setdefault(r["production_id"], []).append(r["asset_id"])
        return out

    # -------------------------------------------------------------- logging
    def log_api_call(self, api: str, purpose: str, video_id: str | None, ok: bool, detail: str = "") -> None:
        self.conn.execute("INSERT INTO api_call_log(called_at, api, purpose, video_id, ok, detail) VALUES (?,?,?,?,?,?)",
                          (utcnow(), api, purpose, video_id, int(ok), detail[:500]))
        self.conn.commit()

    def record_analysis_run(self, phase: str, n_videos: int, window: str, summary: dict) -> int:
        cur = self.conn.execute("INSERT INTO analysis_runs(run_at, phase, n_videos, window, summary_json) VALUES (?,?,?,?,?)",
                                (utcnow(), phase, n_videos, window, json.dumps(summary, default=str)))
        self.conn.commit()
        return cur.lastrowid

    def analysis_runs(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM analysis_runs ORDER BY run_id DESC LIMIT ?", (limit,))]

    def record_strategy_change(self, version: int, level: int, path: str, old: Any, new: Any, reason: str,
                               evidence: Any = None, status: str = "applied") -> None:
        self.conn.execute(
            "INSERT INTO strategy_changes(version, changed_at, level, path, old_value, new_value, reason, evidence_json, status) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (version, utcnow(), level, path, json.dumps(old), json.dumps(new), reason,
             json.dumps(evidence, default=str) if evidence is not None else None, status))
        self.conn.commit()

    def strategy_changes(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM strategy_changes ORDER BY change_id DESC LIMIT ?", (limit,))]


def _num(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _decode_video(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in ("script_structure", "monetization_flags", "segments_json"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except json.JSONDecodeError:
                pass
    return d
