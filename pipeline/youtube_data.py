"""Official YouTube API access (YouTube Data API v3 + YouTube Analytics API v2).

Read-only by construction
-------------------------
Scopes requested (minimum necessary):
  * https://www.googleapis.com/auth/yt-analytics.readonly   -> Analytics reports
  * https://www.googleapis.com/auth/youtube.readonly        -> video metadata (publish time, duration, title)
  * https://www.googleapis.com/auth/yt-analytics-monetary.readonly
        -> ONLY if config.youtube.monetization_enabled is true (revenue metrics).
No write scope (youtube, youtube.upload, youtube.force-ssl) is ever requested by THIS client. Private uploads
(owner-approved 2026-11-16) use a separate upload-only token in pipeline/youtube_upload.py; making a video public
always stays a manual step in YouTube Studio.

Metric availability (researched 2026-11; re-verify against the official metrics page,
listed in config/policy_sources.json)
---------------------------------------------------------------------------------
                         API (Analytics v2)                      Fallback
views                    views  (Shorts: every start/replay since 2025-03-31)
engaged views            engagedViews (old Shorts counting)       CSV
shown in feed            NOT IN API                               Studio CSV export
viewed vs swiped away    NOT IN API                               Studio CSV export
traffic sources          dimension insightTrafficSourceType (has SHORTS value)
avg view duration        averageViewDuration
avg % viewed             averageViewPercentage
retention curve          dimension elapsedVideoTimeRatio + audienceWatchRatio,
                         relativeRetentionPerformance (single video filter)
early drop-off           derived from retention curve (first 3 s / first 10 %)
rewatch                  derived: audienceWatchRatio > 1.0 or averageViewPercentage > 100
likes/comments/shares    likes, comments, shares
subs gained/lost         subscribersGained, subscribersLost
estimated revenue        estimatedRevenue (monetary scope)
ad revenue               estimatedAdRevenue (monetary scope)
CPM                      cpm, playbackBasedCpm (monetary scope)
RPM                      NOT a documented API metric -> derived revenue/1000 views
                         (Studio's Shorts RPM uses engaged views; CSV import preferred)

Analytics data lags 24-72 h. A "24h" snapshot therefore records real-time public
counters from the Data API and marks Analytics fields as incomplete via
`data_complete_through`.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

CORE_METRICS = [
    "views", "engagedViews", "estimatedMinutesWatched", "averageViewDuration", "averageViewPercentage",
    "likes", "comments", "shares", "subscribersGained", "subscribersLost",
]
OPTIONAL_CORE_METRICS = {"engagedViews"}  # dropped automatically if the API rejects them
REVENUE_METRICS = ["estimatedRevenue", "estimatedAdRevenue", "cpm", "playbackBasedCpm"]

API_TO_DB = {
    "views": "views", "engagedViews": "engaged_views", "estimatedMinutesWatched": "watch_minutes",
    "averageViewDuration": "avg_view_duration", "averageViewPercentage": "avg_view_percentage",
    "likes": "likes", "comments": "comments", "shares": "shares",
    "subscribersGained": "subscribers_gained", "subscribersLost": "subscribers_lost",
    "estimatedRevenue": "estimated_revenue", "estimatedAdRevenue": "estimated_ad_revenue", "cpm": "cpm",
}

CSV_ONLY_METRICS = ("shown_in_feed", "viewed_rate", "swiped_away_rate")

WRITE_SCOPE_MARKERS = ("youtube.upload", "youtube.force-ssl", "auth/youtube\"", "youtubepartner")

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
URL_PATTERNS = [
    re.compile(r"(?:youtube\.com/shorts/)([A-Za-z0-9_-]{11})"),
    re.compile(r"(?:youtube\.com/watch\?(?:.*&)?v=)([A-Za-z0-9_-]{11})"),
    re.compile(r"(?:youtu\.be/)([A-Za-z0-9_-]{11})"),
    re.compile(r"(?:youtube\.com/(?:embed|live)/)([A-Za-z0-9_-]{11})"),
]


def parse_video_id(url_or_id: str) -> str:
    s = url_or_id.strip()
    if VIDEO_ID_RE.match(s):
        return s
    for pat in URL_PATTERNS:
        m = pat.search(s)
        if m:
            return m.group(1)
    raise ValueError(f"could not find a YouTube video ID in {url_or_id!r}")


def parse_iso8601_duration(value: str) -> float:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", value or "")
    if not m:
        return 0.0
    d, h, mi, s = (float(x) if x else 0.0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def required_scopes(cfg: dict) -> list[str]:
    yt = cfg["youtube"]
    scopes = list(yt["base_scopes"])
    if yt.get("monetization_enabled"):
        scopes.append(yt["monetary_scope"])
    for s in scopes:
        if not s.endswith(".readonly"):
            raise RuntimeError(f"refusing non-read-only scope {s}; account permissions are a Level-3 decision")
    return scopes


@dataclass
class VideoMetadata:
    video_id: str
    title: str
    published_at: str
    duration_seconds: float
    view_count: float | None
    like_count: float | None
    comment_count: float | None
    privacy_status: str | None


class YouTubeSource(Protocol):
    """Interface implemented by the real client and by test/synthetic fakes."""

    def video_metadata(self, video_ids: list[str]) -> list[VideoMetadata]: ...
    def core_metrics(self, video_id: str, start: date, end: date) -> dict[str, float]: ...
    def revenue_metrics(self, video_id: str, start: date, end: date) -> dict[str, float]: ...
    def retention_curve(self, video_id: str, start: date, end: date) -> list[tuple[float, float, float]]: ...
    def traffic_sources(self, video_id: str, start: date, end: date) -> list[tuple[str, float, float]]: ...


class YouTubeAPIClient:
    """Thin wrapper over google-api-python-client. Install with:

        pip install google-api-python-client google-auth-oauthlib google-auth-httplib2
    """

    def __init__(self, cfg: dict, db=None, interactive: bool = True):
        self.cfg = cfg
        self.db = db
        self.scopes = required_scopes(cfg)
        creds = self._credentials(interactive)
        try:
            from googleapiclient.discovery import build  # type: ignore
        except ImportError as exc:  # pragma: no cover - environment specific
            raise RuntimeError("google-api-python-client is not installed; see docs/YOUTUBE_ANALYTICS_API.md") from exc
        self.data = build("youtube", "v3", credentials=creds, cache_discovery=False)
        self.analytics = build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)
        self.calls = 0
        self._unsupported: set[str] = set(json.loads(db.get_meta("unsupported_metrics") or "[]")) if db else set()

    # ------------------------------------------------------------ auth
    def _credentials(self, interactive: bool):
        try:
            from google.auth.transport.requests import Request  # type: ignore
            from google.oauth2.credentials import Credentials  # type: ignore
            from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("google-auth-oauthlib is not installed; see docs/YOUTUBE_ANALYTICS_API.md") from exc
        token_path = Path(self.cfg["youtube"]["token_path"])
        creds = None
        if token_path.exists():
            creds = Credentials.from_authorized_user_file(str(token_path), self.scopes)
            granted = set(creds.scopes or [])
            if any(m in s for s in granted for m in WRITE_SCOPE_MARKERS):
                raise RuntimeError("stored token carries write scopes; delete it and re-authorise read-only")
            if not set(self.scopes).issubset(granted):
                creds = None  # scope set changed (e.g. monetization enabled) -> re-consent
        if creds and not creds.valid and creds.refresh_token:  # also covers refresh-token-only JSON (OAuth Playground)
            creds.refresh(Request())
        if not creds or not creds.valid:
            if not interactive:
                raise RuntimeError("no valid YouTube token; run `python hiddenmind.py auth` once interactively")
            flow = InstalledAppFlow.from_client_secrets_file(self.cfg["youtube"]["client_secrets_path"], self.scopes)
            creds = flow.run_local_server(port=0, prompt="consent")
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
        try:
            token_path.chmod(0o600)
        except OSError:
            pass
        return creds

    # ----------------------------------------------------------- helpers
    def _log(self, api: str, purpose: str, video_id: str | None, ok: bool, detail: str = "") -> None:
        self.calls += 1
        if self.db:
            self.db.log_api_call(api, purpose, video_id, ok, detail)

    def _report(self, video_id: str, start: date, end: date, metrics: list[str], dimensions: str | None = None,
                sort: str | None = None) -> dict:
        params: dict[str, Any] = {
            "ids": "channel==MINE", "startDate": start.isoformat(), "endDate": end.isoformat(),
            "metrics": ",".join(metrics), "filters": f"video=={video_id}",
        }
        if dimensions:
            params["dimensions"] = dimensions
        if sort:
            params["sort"] = sort
        try:
            resp = self.analytics.reports().query(**params).execute()
            self._log("analytics", f"report:{dimensions or 'totals'}", video_id, True)
            return resp
        except Exception as exc:  # googleapiclient.errors.HttpError
            self._log("analytics", f"report:{dimensions or 'totals'}", video_id, False, str(exc))
            raise

    @staticmethod
    def _rows_to_dicts(resp: dict) -> list[dict]:
        headers = [h["name"] for h in resp.get("columnHeaders", [])]
        return [dict(zip(headers, row)) for row in resp.get("rows", []) or []]

    # ------------------------------------------------------------ API
    def video_metadata(self, video_ids: list[str]) -> list[VideoMetadata]:
        out: list[VideoMetadata] = []
        for i in range(0, len(video_ids), 50):
            chunk = video_ids[i:i + 50]
            resp = self.data.videos().list(part="snippet,contentDetails,statistics,status", id=",".join(chunk),
                                           maxResults=50).execute()
            self._log("data", "videos.list", ",".join(chunk), True)
            for item in resp.get("items", []):
                st = item.get("statistics", {})
                out.append(VideoMetadata(
                    video_id=item["id"], title=item["snippet"]["title"], published_at=item["snippet"]["publishedAt"],
                    duration_seconds=parse_iso8601_duration(item["contentDetails"]["duration"]),
                    view_count=_f(st.get("viewCount")), like_count=_f(st.get("likeCount")),
                    comment_count=_f(st.get("commentCount")), privacy_status=item.get("status", {}).get("privacyStatus")))
        return out

    def core_metrics(self, video_id: str, start: date, end: date) -> dict[str, float]:
        metrics = [m for m in CORE_METRICS if m not in self._unsupported]
        while True:
            try:
                rows = self._rows_to_dicts(self._report(video_id, start, end, metrics))
                return rows[0] if rows else {}
            except Exception as exc:
                droppable = [m for m in metrics if m in OPTIONAL_CORE_METRICS]
                if "400" in str(exc) and droppable:
                    self._unsupported.update(droppable)
                    if self.db:
                        self.db.set_meta("unsupported_metrics", json.dumps(sorted(self._unsupported)))
                    metrics = [m for m in metrics if m not in droppable]
                    continue
                raise

    def revenue_metrics(self, video_id: str, start: date, end: date) -> dict[str, float]:
        if not self.cfg["youtube"].get("monetization_enabled"):
            return {}
        rows = self._rows_to_dicts(self._report(video_id, start, end, REVENUE_METRICS))
        return rows[0] if rows else {}

    def retention_curve(self, video_id: str, start: date, end: date) -> list[tuple[float, float, float]]:
        resp = self._report(video_id, start, end, ["audienceWatchRatio", "relativeRetentionPerformance"],
                            dimensions="elapsedVideoTimeRatio", sort="elapsedVideoTimeRatio")
        return [(float(r["elapsedVideoTimeRatio"]), _f(r.get("audienceWatchRatio")), _f(r.get("relativeRetentionPerformance")))
                for r in self._rows_to_dicts(resp)]

    def traffic_sources(self, video_id: str, start: date, end: date) -> list[tuple[str, float, float]]:
        resp = self._report(video_id, start, end, ["views", "estimatedMinutesWatched"],
                            dimensions="insightTrafficSourceType", sort="-views")
        return [(r["insightTrafficSourceType"], _f(r.get("views")), _f(r.get("estimatedMinutesWatched")))
                for r in self._rows_to_dicts(resp)]


def api_row_to_db(row: dict[str, Any]) -> dict[str, float]:
    return {API_TO_DB[k]: _f(v) for k, v in row.items() if k in API_TO_DB}


def analytics_window(published: date, age_days: int, today: date) -> tuple[date, date]:
    end = min(today, published + timedelta(days=age_days))
    return published, max(published, end)


def _f(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None
