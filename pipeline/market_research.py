"""Market research: learn from what is ACTUALLY winning in psychology Shorts right now.

Weekly (and on demand: `python hiddenmind.py market`):
 1. Find recent top psychology Shorts with the official YouTube Data API (read-only token already used for
    analytics, or a YOUTUBE_API_KEY). Rank by "outlier" = views / channel subscribers, so a video that won on
    its own merits counts more than a big channel's average upload.
 2. Gemini watches a few of them (YouTube URL input) and describes HOW they are made: hook pattern, cut
    pace, caption style, visuals, music, length, what holds attention. Never their wording.
 3. A short rule list is written to data/market_patterns.json. The scriptwriter and storyboard read it as
    guidance (patterns only; our accuracy, originality and safety rules always win).
This complements the self-learning engine: market patterns work from day one; our own analytics take over
as evidence accumulates.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import log
from .settings import ROOT, secret

L = log.get(__name__)
PATH = ROOT / "data" / "market_patterns.json"
QUERIES = ["psychology facts", "psychology explained", "cognitive bias", "human behavior psychology",
           "dark psychology explained", "psychology experiment", "human body facts", "everyday science explained"]
# Adjacent educational niches compared against psychology every week (2 searches each, ~100 quota units per search).
DOMAINS = {
    "psychology": ["psychology facts", "human behavior psychology"],
    "brain_science": ["brain facts", "neuroscience explained"],
    "human_body": ["human body facts", "how your body works"],
    "money_behaviour": ["money psychology", "economics explained"],
    "science": ["science facts", "physics explained"],
    "space": ["space facts", "universe explained"],
    "history": ["history facts", "history explained"],
    "nature": ["animal facts", "nature facts"],
}
WATCH_PROMPT = """Analyze HOW this YouTube Short is made, not what it says. Return JSON only:
{"hook_pattern": "one sentence describing the structure of the opening (no quotes from it)",
 "seconds_per_shot": <average seconds between visual changes, number>,
 "visual_style": "a few words, e.g. AI illustrations, stock footage, animation, talking head, text on screen",
 "caption_style": "a few words, e.g. bold yellow word-by-word, none, small white",
 "narrator": "male|female|none", "music": "a few words", "length_seconds": <number>,
 "structure": "one sentence on how it is organised and how it ends",
 "retention_notes": "one sentence on what keeps viewers watching (open loops, pattern interrupts, payoff)",
 "accuracy_concern": "one sentence: anything misleading or overstated in how it presents psychology, or 'none'"}"""


def _youtube():
    from googleapiclient.discovery import build
    key = secret("YOUTUBE_API_KEY")
    if key:
        return build("youtube", "v3", developerKey=key, cache_discovery=False)
    tok = ROOT / "config" / "youtube_token.json"
    if not tok.exists():
        raise RuntimeError("no YouTube credentials (YOUTUBE_TOKEN_JSON or YOUTUBE_API_KEY)")
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    creds = Credentials.from_authorized_user_file(str(tok))
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _seconds(iso: str | None) -> int:
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    return 0 if not m else int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def top_shorts(queries: list[str] = QUERIES, days: int = 60, per_query: int = 25, keep: int = 15) -> list[dict]:
    yt = _youtube()
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids: list[str] = []
    for q in queries:
        found = yt.search().list(part="id", q=q, type="video", order="viewCount", maxResults=per_query, publishedAfter=after,
                                 relevanceLanguage="en", regionCode="US", videoDuration="short").execute()
        ids += [i["id"]["videoId"] for i in found.get("items", []) if i["id"].get("videoId")]
    ids = list(dict.fromkeys(ids))
    items = []
    for i in range(0, len(ids), 50):
        items += yt.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).execute().get("items", [])
    chans = list({it["snippet"]["channelId"] for it in items})
    subs = {}
    for i in range(0, len(chans), 50):
        for c in yt.channels().list(part="statistics", id=",".join(chans[i:i + 50])).execute().get("items", []):
            subs[c["id"]] = int(c["statistics"].get("subscriberCount", 0) or 0)
    now = datetime.now(timezone.utc)
    out = []
    for it in items:
        secs = _seconds(it["contentDetails"].get("duration"))
        if not 10 <= secs <= 180:
            continue
        letters = [c for c in it["snippet"]["title"] if c.isalpha()]
        if letters and sum(not c.isascii() for c in letters) / len(letters) > 0.3:
            continue  # non-English title: not our US audience
        views = int(it["statistics"].get("viewCount", 0) or 0)
        age = max((now - datetime.fromisoformat(it["snippet"]["publishedAt"].replace("Z", "+00:00"))).days, 1)
        out.append({"id": it["id"], "title": it["snippet"]["title"], "channel": it["snippet"]["channelTitle"], "views": views,
                    "vpd": round(views / age), "seconds": secs, "likes": int(it["statistics"].get("likeCount", 0) or 0),
                    "outlier": round(views / max(subs.get(it["snippet"]["channelId"], 0), 1000), 2)})
    out.sort(key=lambda v: v["outlier"], reverse=True)
    return out[:keep]


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0.0


def compare_domains(days: int = 45) -> dict:
    """How strongly each niche is pulling right now: median views/day and median outlier (views per subscriber) of
    its top recent Shorts, plus how many small channels broke out (outlier >= 1: more views than subscribers)."""
    out = {}
    for dom, qs in DOMAINS.items():
        try:
            vids = top_shorts(qs, days=days, per_query=25, keep=40)
        except Exception as exc:
            L.warning(f"domain {dom}: {str(exc)[:120]}")
            continue
        out[dom] = {"n": len(vids), "median_views_per_day": round(_median([v["vpd"] for v in vids])),
                    "median_outlier": round(_median([v["outlier"] for v in vids]), 2),
                    "breakouts": sum(1 for v in vids if v["outlier"] >= 1),
                    "examples": [{k: v[k] for k in ("title", "channel", "views", "vpd", "outlier", "seconds")} for v in vids[:10]]}
    return dict(sorted(out.items(), key=lambda kv: kv[1]["median_views_per_day"] * (1 + kv[1]["median_outlier"]), reverse=True))


def search_breakouts(geo: str = "US", limit: int = 20) -> list[dict]:
    """Google Trends 'Trending now' public RSS (pytrends is dead). What the US is searching for right now."""
    import xml.etree.ElementTree as ET
    import requests
    try:
        r = requests.get(f"https://trends.google.com/trending/rss?geo={geo}", timeout=30)
        r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception as exc:
        L.info(f"Google Trends RSS unavailable: {str(exc)[:100]}")
        return []
    ns = {"ht": "https://trends.google.com/trending/rss"}
    items = []
    for it in root.iter("item"):
        items.append({"query": (it.findtext("title") or "").strip(),
                      "traffic": (it.findtext("ht:approx_traffic", namespaces=ns) or "").strip(),
                      "news": [(n.findtext("ht:news_item_title", namespaces=ns) or "")[:100] for n in it.findall("ht:news_item", ns)][:2]})
    return items[:limit]


def watch(llm, video_id: str) -> dict | None:
    """Gemini watches a public YouTube video (URL input) and describes its construction."""
    if not hasattr(llm, "client"):
        return None
    from google.genai import types
    for model in getattr(llm, "fast_models", llm.models)[:3]:
        try:
            resp = llm.client.models.generate_content(
                model=model, contents=types.Content(parts=[
                    types.Part(file_data=types.FileData(file_uri=f"https://www.youtube.com/watch?v={video_id}")),
                    types.Part(text=WATCH_PROMPT)]),
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
            return json.loads(resp.text)
        except Exception as exc:
            L.info(f"could not analyse {video_id} with {model}: {str(exc)[:120]}")
    return None


RULES_PROMPT = """These are currently top-performing psychology YouTube Shorts (ranked by views relative to channel size):
{top}
How some of them are made: {analysed}
Write at most 8 short, concrete production rules for OUR psychology Shorts (hook construction, pacing / seconds per
shot, captions, visuals, length, what keeps people watching, endings) that capture what works. Patterns only: never
copy titles or wording. Never suggest misleading claims, fake suspense, diagnosing viewers or manipulation advice.
Also list up to 5 topic AREAS that are clearly over-performing. Return {{"rules": ["..."], "hot_topics": ["..."]}}"""

DOMAIN_PROMPT = """You advise "The Hidden Mind", a new US educational Shorts channel (currently psychology: how the mind works,
told with researched studies, stylized 3D illustrations and a calm narrator). Here is how different educational niches
are performing on Shorts right now (median views/day of their top recent Shorts, median views-per-subscriber outlier
score, number of small-channel breakouts, example titles):
{domains}
US search breakouts right now (Google Trends): {breakouts}
Recommend where the channel should play. Weigh: demand now, how winnable it is for a NEW channel (breakouts), fit with
the channel's identity and evidence-based style, advertiser friendliness, and YouTube's rule against inauthentic /
mass-produced content (a coherent channel theme matters). Prefer expanding into adjacent niches under one umbrella over
abandoning the brand, unless the data is overwhelming. Return JSON:
{{"recommendation": "2-3 sentences", "keep_psychology": true|false,
  "add_pillars": [{{"domain": "<domain key>", "share": <0-0.4>, "why": "<one sentence with the numbers>"}}],
  "avoid": [{{"domain": "<domain key>", "why": "<one sentence>"}}],
  "umbrella_positioning": "<one line channel positioning covering the chosen niches>"}}"""


def run(llm, max_watch: int = 5) -> dict:
    data = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {"analysed": {}}
    domains = compare_domains()
    breakouts = search_breakouts()
    advice = {}
    if domains:
        advice = llm.json(DOMAIN_PROMPT.format(domains=json.dumps(domains), breakouts=json.dumps([b["query"] for b in breakouts])),
                          temperature=0.2, purpose="market_domains")
    top = top_shorts()
    analysed = data.get("analysed", {})
    for v in [v for v in top if v["id"] not in analysed][:max_watch]:
        info = watch(llm, v["id"])
        if info:
            analysed[v["id"]] = {**info, "outlier": v["outlier"], "seconds": v["seconds"]}
            L.info(f"analysed top Short {v['id']} (outlier {v['outlier']})")
    analysed = dict(list(analysed.items())[-40:])
    recent = [analysed[v["id"]] for v in top if v["id"] in analysed]
    r = llm.json(RULES_PROMPT.format(top=json.dumps([{k: v[k] for k in ("title", "views", "vpd", "seconds", "outlier")} for v in top]),
                                     analysed=json.dumps(recent)), temperature=0.2, purpose="market_rules")
    shots = [a.get("seconds_per_shot") for a in recent if isinstance(a.get("seconds_per_shot"), (int, float))]
    out = {"updated_at": datetime.now(timezone.utc).isoformat(), "top": top, "analysed": analysed,
           "domains": domains, "search_breakouts": breakouts, "domain_advice": advice,
           "rules": (r.get("rules") or [])[:8], "hot_topics": (r.get("hot_topics") or [])[:5],
           "benchmark_views_per_day": sorted(v["vpd"] for v in top)[len(top) // 2] if top else None,
           "median_seconds_per_shot": sorted(shots)[len(shots) // 2] if shots else None,
           "median_length_seconds": sorted(v["seconds"] for v in top)[len(top) // 2] if top else None}
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    return out


def guidance() -> str:
    """Text injected into the script prompt (empty until the first research run)."""
    if not PATH.exists():
        return ""
    d = json.loads(PATH.read_text(encoding="utf-8"))
    if not d.get("rules"):
        return ""
    lines = ["WHAT TOP PSYCHOLOGY SHORTS ARE DOING RIGHT NOW (apply the patterns in our own style; never copy wording;"
             " our accuracy and safety rules always win):"] + [f"- {r}" for r in d["rules"]]
    if d.get("median_seconds_per_shot"):
        lines.append(f"- Top Shorts change the picture about every {d['median_seconds_per_shot']} s.")
    return "\n".join(lines)


def proven_titles(domain: str, n: int = 8) -> list[str]:
    """Titles of the strongest recent outliers in a niche (views far above the channel's size)."""
    if not PATH.exists():
        return []
    ex = json.loads(PATH.read_text(encoding="utf-8")).get("domains", {}).get(domain, {}).get("examples", [])
    ex = sorted(ex, key=lambda e: e.get("outlier", 0), reverse=True)
    return [e["title"][:90] for e in ex if e.get("title")][:n]


def hot_topics() -> list[str]:
    if not PATH.exists():
        return []
    return json.loads(PATH.read_text(encoding="utf-8")).get("hot_topics", [])
