"""Snapshot scheduling, collection and derived metrics.

`collect_due_snapshots` is idempotent and cheap: it only calls the API for
(video, label) pairs that are inside their collection window and not yet stored,
and it respects `snapshots.max_api_calls_per_run`.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .db import Database, parse_ts
from .youtube_data import YouTubeSource, analytics_window, api_row_to_db

ANALYTICS_LAG_DAYS = 2  # Analytics API data is typically complete ~48 h behind real time


def due_snapshots(db: Database, cfg: dict, now: datetime | None = None) -> list[tuple[dict, dict]]:
    now = now or datetime.now(timezone.utc)
    out = []
    for video in db.videos(include_synthetic=False):
        age_h = (now - parse_ts(video["published_at"])).total_seconds() / 3600
        for slot in cfg["snapshots"]["schedule"]:
            if slot["age_hours"] <= age_h <= slot["age_hours"] + slot["tolerance_hours"] \
                    and not db.has_snapshot(video["video_id"], slot["label"], "api"):
                out.append((video, slot))
    return out


def missed_snapshots(db: Database, cfg: dict, now: datetime | None = None) -> list[tuple[str, str]]:
    """(video_id, label) pairs whose window has closed without any snapshot — import these from Studio CSV."""
    now = now or datetime.now(timezone.utc)
    out = []
    for video in db.videos():
        age_h = (now - parse_ts(video["published_at"])).total_seconds() / 3600
        for slot in cfg["snapshots"]["schedule"]:
            if age_h > slot["age_hours"] + slot["tolerance_hours"] and not db.has_snapshot(video["video_id"], slot["label"]):
                out.append((video["video_id"], slot["label"]))
    return out


def collect_due_snapshots(db: Database, cfg: dict, client: YouTubeSource, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    today = now.date()
    budget = cfg["snapshots"]["max_api_calls_per_run"]
    order = [s["label"] for s in cfg["snapshots"]["schedule"]]
    curve_from = order.index(cfg["snapshots"]["collect_retention_curve_from"])
    traffic_from = order.index(cfg["snapshots"]["collect_traffic_sources_from"])
    collected, errors, calls = [], [], 0

    due = due_snapshots(db, cfg, now)
    meta_cache: dict[str, Any] = {}
    if due:
        ids = sorted({v["video_id"] for v, _ in due})
        try:
            meta_cache = {m.video_id: m for m in client.video_metadata(ids)}
            calls += (len(ids) + 49) // 50
        except Exception as exc:  # metadata is a nice-to-have for real-time counters
            errors.append(("metadata", str(exc)))

    for video, slot in due:
        if calls >= budget:
            errors.append(("budget", f"stopped after {calls} calls; remaining snapshots will be collected next run"))
            break
        vid = video["video_id"]
        published = parse_ts(video["published_at"]).date()
        age_h = (now - parse_ts(video["published_at"])).total_seconds() / 3600
        start, end = analytics_window(published, max(1, round(slot["age_hours"] / 24)), today)
        complete_through = min(end, today.fromordinal(today.toordinal() - ANALYTICS_LAG_DAYS))
        try:
            row = client.core_metrics(vid, start, end)
            calls += 1
            metrics = api_row_to_db(row)
            rev = client.revenue_metrics(vid, start, end)
            if rev:
                calls += 1
                metrics.update(api_row_to_db(rev))
                ev = metrics.get("engaged_views") or metrics.get("views")
                if ev and metrics.get("estimated_revenue") is not None:
                    metrics["rpm"] = metrics["estimated_revenue"] / ev * 1000  # derived, see youtube_data docstring
            meta = meta_cache.get(vid)
            if meta:  # Data API counters are real-time; prefer them when Analytics lags
                for db_key, val in (("views", meta.view_count), ("likes", meta.like_count), ("comments", meta.comment_count)):
                    if val is not None and (metrics.get(db_key) or 0) < val:
                        metrics[db_key] = val
            sid = db.insert_snapshot(vid, slot["label"], "api", metrics, age_hours=round(age_h, 1),
                                     data_complete_through=complete_through.isoformat(),
                                     raw={"analytics": row, "revenue": rev})
            if sid is None:
                continue
            idx = order.index(slot["label"])
            if idx >= curve_from:
                db.add_retention_curve(sid, client.retention_curve(vid, start, end))
                calls += 1
            if idx >= traffic_from:
                db.add_traffic_sources(sid, client.traffic_sources(vid, start, end))
                calls += 1
            collected.append((vid, slot["label"]))
        except Exception as exc:
            errors.append((vid, f"{slot['label']}: {exc}"))
    return {"collected": collected, "errors": errors, "api_calls": calls,
            "missed": missed_snapshots(db, cfg, now)}


# ---------------------------------------------------------------- derived metrics
def derive_metrics(snap: dict, duration_seconds: float | None) -> dict[str, float | None]:
    """Normalised, comparable per-video rates. None when inputs are missing."""
    views = snap.get("views") or 0
    engaged = snap.get("engaged_views")
    d: dict[str, float | None] = {}
    d["views"] = views or None
    d["retention"] = snap.get("avg_view_percentage")
    if d["retention"] is None and snap.get("avg_view_duration") and duration_seconds:
        d["retention"] = 100 * snap["avg_view_duration"] / duration_seconds
    d["engaged_rate"] = (engaged / views) if engaged is not None and views else None
    denom = engaged or views
    if denom:
        gained = snap.get("subscribers_gained") or 0
        lost = snap.get("subscribers_lost") or 0
        d["subscriber_conversion"] = (gained - lost) / denom * 1000
        d["engagement_quality"] = ((snap.get("likes") or 0) + 3 * (snap.get("comments") or 0)
                                   + 4 * (snap.get("shares") or 0)) / denom * 1000
        d["comment_rate"] = (snap.get("comments") or 0) / denom * 1000
        d["share_rate"] = (snap.get("shares") or 0) / denom * 1000
    else:
        d["subscriber_conversion"] = d["engagement_quality"] = d["comment_rate"] = d["share_rate"] = None
    d["viewed_rate"] = snap.get("viewed_rate")
    if d["viewed_rate"] is None and snap.get("swiped_away_rate") is not None:
        d["viewed_rate"] = 100 - snap["swiped_away_rate"]
    d["reach"] = None if not views else _log10(views)
    d["rewatch_indicator"] = None if d["retention"] is None else max(0.0, d["retention"] - 100) / 100
    d["rpm"] = snap.get("rpm")
    return d


def retention_diagnostics(curve: list[dict], duration_seconds: float | None, segments: list[dict] | None) -> dict:
    """Early drop-off, rewatch peaks and per-segment-type loss from an audience-retention curve."""
    if not curve:
        return {}
    pts = sorted((c["elapsed_ratio"], c["audience_watch_ratio"]) for c in curve if c["audience_watch_ratio"] is not None)
    if not pts:
        return {}
    first = pts[0][1]
    at10 = _interp(pts, 0.10)
    out: dict[str, Any] = {
        "start_ratio": first,
        "early_dropoff": max(0.0, first - at10),
        "end_ratio": pts[-1][1],
        "rewatch_detected": any(r > 1.0 for _, r in pts[1:]),
    }
    if duration_seconds and segments:
        loss_by_type: dict[str, list[float]] = {}
        for seg in segments:
            a, b = seg["start"] / duration_seconds, seg["end"] / duration_seconds
            secs = max(0.5, seg["end"] - seg["start"])
            loss = (_interp(pts, a) - _interp(pts, b)) / secs  # share of audience lost per second
            loss_by_type.setdefault(seg["type"], []).append(loss)
        out["loss_per_second_by_segment_type"] = {k: sum(v) / len(v) for k, v in loss_by_type.items()}
    return out


def _interp(pts: list[tuple[float, float]], x: float) -> float:
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def _log10(v: float) -> float:
    import math
    return math.log10(max(1.0, v))
