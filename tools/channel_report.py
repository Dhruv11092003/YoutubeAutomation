#!/usr/bin/env python3
"""Read-only channel report: every video on the channel with its public stats and YouTube Analytics retention.

    python tools/channel_report.py --secret YOUTUBE_TOKEN_JSON_HI [--json out.json]

Uses a read-only key (yt-analytics.readonly + youtube.readonly), or an upload key (youtube.readonly part only:
public views/likes/comments, no retention). Changes nothing on the channel.
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.settings import ROOT, secret  # noqa: E402
from pipeline.youtube_upload import parse_token  # noqa: E402

SCOPES = ["https://www.googleapis.com/auth/yt-analytics.readonly", "https://www.googleapis.com/auth/youtube.readonly"]


def creds_for(name: str):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    raw = secret(name)
    if not raw and name == "YOUTUBE_TOKEN_JSON" and (ROOT / "config" / "youtube_token.json").exists():
        raw = (ROOT / "config" / "youtube_token.json").read_text()
    if not raw:
        raise SystemExit(f"{name} is not set")
    info = parse_token(raw)
    # Refresh with the scopes this key was granted: asking for more (e.g. analytics on an upload key) is refused.
    granted = info.get("scopes") or info.get("scope")
    if isinstance(granted, str):
        granted = granted.split()
    c = Credentials.from_authorized_user_info(info, granted or None)
    c.refresh(Request())
    return c


def has_analytics(c) -> bool:
    """Upload keys (youtube.upload + youtube.readonly) give public stats only; retention needs yt-analytics.readonly."""
    scopes = set(getattr(c, "granted_scopes", None) or c.scopes or [])
    return not scopes or SCOPES[0] in scopes


def report(name: str) -> dict:
    from googleapiclient.discovery import build
    c = creds_for(name)
    yt = build("youtube", "v3", credentials=c, cache_discovery=False)
    ya = build("youtubeAnalytics", "v2", credentials=c, cache_discovery=False)
    ch = yt.channels().list(part="snippet,statistics,contentDetails", mine=True).execute()["items"][0]
    out = {"channel": ch["snippet"]["title"], "subscribers": ch["statistics"].get("subscriberCount"),
           "total_views": ch["statistics"].get("viewCount"), "video_count": ch["statistics"].get("videoCount"), "videos": []}
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, tok = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads, maxResults=50, pageToken=tok).execute()
        ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
        tok = r.get("nextPageToken")
        if not tok or len(ids) >= 200:
            break
    meta = {}
    for i in range(0, len(ids), 50):
        for v in yt.videos().list(part="snippet,statistics,status,contentDetails", id=",".join(ids[i:i + 50])).execute()["items"]:
            meta[v["id"]] = v
    ana = {}
    if not has_analytics(c):
        out["analytics_error"] = "this key has no yt-analytics.readonly scope: public stats only (no retention)"
    try:
        if "analytics_error" in out:
            raise LookupError(out["analytics_error"])
        r = ya.reports().query(ids="channel==MINE", startDate="2025-01-01", endDate=date.today().isoformat(),
                               metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,likes,"
                                       "comments,shares,subscribersGained",
                               dimensions="video", sort="-views", maxResults=200).execute()
        cols = [h["name"] for h in r.get("columnHeaders", [])]
        for row in r.get("rows", []):
            d = dict(zip(cols, row))
            ana[d["video"]] = d
    except LookupError:
        pass
    except Exception as exc:
        out["analytics_error"] = str(exc)[:300]
    for vid in ids:
        v = meta.get(vid, {})
        s, a = v.get("statistics", {}), ana.get(vid, {})
        out["videos"].append({"id": vid, "title": v.get("snippet", {}).get("title"),
                              "published": v.get("snippet", {}).get("publishedAt"),
                              "privacy": v.get("status", {}).get("privacyStatus"),
                              "duration": v.get("contentDetails", {}).get("duration"),
                              "views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                              "comments": int(s.get("commentCount", 0)),
                              "avg_view_seconds": a.get("averageViewDuration"), "avg_viewed_pct": a.get("averageViewPercentage"),
                              "shares": a.get("shares"), "subs_gained": a.get("subscribersGained")})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--secret", action="append", required=True)
    ap.add_argument("--json")
    a = ap.parse_args()
    allr = {}
    for name in a.secret:
        try:
            r = report(name)
        except SystemExit as exc:
            print(f"== {name}: {exc}")
            continue
        except Exception as exc:
            print(f"== {name}: FAILED {str(exc)[:300]}")
            continue
        allr[name] = r
        print(f"== {name}: channel '{r['channel']}'  subscribers {r['subscribers']}  views {r['total_views']}  "
              f"videos {r['video_count']}")
        if r.get("analytics_error"):
            print(f"   analytics: {r['analytics_error']}")
        for v in sorted(r["videos"], key=lambda x: -x["views"]):
            print(f"   {v['privacy'] or '?':8} {v['views']:>6} views {v['likes']:>4} likes "
                  f"{v['avg_viewed_pct'] if v['avg_viewed_pct'] is not None else '-':>6}% viewed "
                  f"{v['avg_view_seconds'] if v['avg_view_seconds'] is not None else '-':>4}s avg  "
                  f"{(v['published'] or '')[:10]}  {v['id']}  {v['title']}")
    if a.json:
        Path(a.json).write_text(json.dumps(allr, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
