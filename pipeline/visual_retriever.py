"""Scene-level visual retrieval and ranking.

For each stock/still scene:
 1. understand the scene (storyboard description + narration + search queries)
 2. search Pexels (primary), Pixabay (optional key), Wikimedia Commons (stills; PD/CC0/CC-BY only)
 3. score: text relevance, resolution, orientation, duration fit, reuse penalty
 4. optional visual check: Gemini looks at the top thumbnails and rates relevance 0-10
 5. pick the best; if nothing reaches the bar, return None so the editor renders an
    ORIGINAL graphic for that scene instead of filler footage.
"""
from __future__ import annotations

import re
import time

from . import log, net
from .asset_manager import ACCEPTED_COMMONS, LICENSES, Asset, load_usage
from .settings import secret

L = log.get(__name__)
MIN_SCORE = 5.0
STOP = set("a an the of in on at to and or with for from by is are be this that your you people person video".split())


def _terms(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP and len(w) > 2}


def pexels(query: str, per_page: int = 12) -> list[Asset]:
    key = secret("PEXELS_API_KEY")
    if not key:
        return []
    try:
        d = net.get_json("https://api.pexels.com/videos/search", {"query": query, "per_page": per_page, "orientation": "portrait",
                                                                  "size": "medium"}, headers={"Authorization": key},
                         cache_hours=72, min_interval=0.35)
        if len(d.get("videos", [])) < 4:
            d2 = net.get_json("https://api.pexels.com/videos/search", {"query": query, "per_page": per_page},
                              headers={"Authorization": key}, cache_hours=72, min_interval=0.35)
            d["videos"] = d.get("videos", []) + d2.get("videos", [])
    except Exception as exc:
        L.warning(f"pexels search failed: {exc}")
        return []
    lic, lic_url, _ = LICENSES["pexels"]
    out = []
    for v in d.get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width") and f.get("height")]
        if not files:
            continue
        portrait = v["height"] > v["width"]
        target = 1920 if portrait else 1080
        best = min(files, key=lambda f: abs((f["height"] if portrait else f["height"]) - target) + (0 if f["height"] >= 1080 or f["width"] >= 1080 else 2000))
        slug = re.sub(r"https?://www\.pexels\.com/video/|-\d+/?$", "", v.get("url", "")).replace("-", " ")
        out.append(Asset(asset_id=f"pexels:{v['id']}", asset_type="footage", source="pexels", name=slug,
                         source_url=v.get("url", ""), download_url=best["link"], creator=(v.get("user") or {}).get("name", ""),
                         creator_url=(v.get("user") or {}).get("url", ""), license=lic, license_url=lic_url,
                         width=best["width"], height=best["height"], duration=float(v.get("duration") or 0),
                         selection_notes=[f"thumb:{v.get('image', '')}"]))
    return out


def pixabay(query: str, per_page: int = 12) -> list[Asset]:
    key = secret("PIXABAY_API_KEY")
    if not key:
        return []
    try:
        d = net.get_json("https://pixabay.com/api/videos/", {"key": key, "q": query[:100], "per_page": per_page, "safesearch": "true"},
                         cache_hours=24, min_interval=0.7)
    except Exception as exc:
        L.warning(f"pixabay search failed: {str(exc).replace(key, '***')}")
        return []
    lic, lic_url, _ = LICENSES["pixabay"]
    out = []
    for h in d.get("hits", []):
        vids = h.get("videos", {})
        pick = vids.get("large") if (vids.get("large") or {}).get("url") else vids.get("medium")
        if not pick or not pick.get("url"):
            continue
        out.append(Asset(asset_id=f"pixabay:{h['id']}", asset_type="footage", source="pixabay", name=h.get("tags", ""),
                         source_url=h.get("pageURL", ""), download_url=pick["url"], creator=h.get("user", ""),
                         license=lic, license_url=lic_url, width=pick.get("width"), height=pick.get("height"),
                         duration=float(h.get("duration") or 0),
                         selection_notes=[f"thumb:{pick.get('thumbnail', '')}"]))
    return out


def wikimedia_stills(query: str, limit: int = 8) -> list[Asset]:
    try:
        d = net.get_json("https://commons.wikimedia.org/w/api.php", {
            "action": "query", "format": "json", "generator": "search", "gsrsearch": f"filetype:bitmap {query}",
            "gsrnamespace": 6, "gsrlimit": limit, "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 1600},
            cache_hours=72, min_interval=1.5)
    except Exception as exc:
        L.warning(f"wikimedia search failed: {exc}")
        return []
    out = []
    for p in (d.get("query", {}).get("pages", {}) or {}).values():
        ii = (p.get("imageinfo") or [{}])[0]
        md = ii.get("extmetadata", {})
        lic = (md.get("LicenseShortName", {}).get("value") or "").strip()
        if not any(a in lic.lower() for a in ACCEPTED_COMMONS) or re.search(r"\b(sa|nc|nd)\b", lic.lower()):
            continue
        artist = re.sub(r"<[^>]+>", "", md.get("Artist", {}).get("value", "")).strip()
        needs_attr = "by" in lic.lower() and "public" not in lic.lower()
        out.append(Asset(asset_id=f"wikimedia:{p.get('pageid')}", asset_type="image", source="wikimedia", name=p.get("title", ""),
                         source_url=ii.get("descriptionurl", ""), download_url=ii.get("url", ""),
                         creator=artist, license=lic, license_url=md.get("LicenseUrl", {}).get("value", ""),
                         attribution_required=needs_attr,
                         attribution_text=f"Image: {artist or 'Unknown'}, {lic}, via Wikimedia Commons" if needs_attr else "",
                         width=ii.get("width"), height=ii.get("height")))
    return out


def score(asset: Asset, scene: dict, used_in_video: set[str], usage: dict) -> float:
    want = _terms(" ".join(scene.get("search_queries", [])) + " " + scene.get("visual_description", ""))
    have = _terms(asset.name)
    rel = 10 * len(want & have) / max(4, min(len(want), 10))
    s = min(10.0, rel)
    if asset.width and asset.height:
        short_side = min(asset.width, asset.height)
        s += 1.5 if short_side >= 1080 else (0.5 if short_side >= 720 else -3)
        s += 1.0 if asset.height > asset.width else -0.5   # portrait preferred; landscape is cropped
    need = scene.get("duration") or scene.get("estimated_duration") or 4
    if asset.asset_type == "footage" and asset.duration:
        s += 0.8 if asset.duration >= need else -1.5
    if asset.asset_id in used_in_video:
        return -100
    prior = len(usage.get(asset.asset_id, []))
    s -= 4 * prior  # recycled footage is an originality risk
    return round(s, 2)


VISION_PROMPT = """This thumbnail is a candidate stock clip for a psychology Short.
Scene narration: "{narration}"
Intended visual: "{desc}"
Rate 0-10 how well the clip would SHOW this scene (10 = exactly the needed moment; 0 = unrelated or misleading).
Penalise text overlays, watermarks, logos, emojis, and anything disturbing. Return JSON {{"score": n, "reason": ""}}"""


def vision_check(llm, asset: Asset, scene: dict) -> float | None:
    thumb = next((n[6:] for n in asset.selection_notes if n.startswith("thumb:") and len(n) > 6), None)
    if not thumb or llm is None or not hasattr(llm, "client"):
        return None
    try:
        import requests
        from google.genai import types
        img = requests.get(thumb, timeout=20, headers={"User-Agent": net.USER_AGENT}).content
        resp = None
        for model in getattr(llm, "fast_models", llm.models)[:3]:
            try:
                resp = llm.client.models.generate_content(
                    model=model, contents=[types.Part.from_bytes(data=img, mime_type="image/jpeg"),
                                           VISION_PROMPT.format(narration=scene.get("narration", ""), desc=scene.get("visual_description", ""))],
                    config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0))
                break
            except Exception as exc:
                if "429" in str(exc) or "404" in str(exc):
                    continue
                raise
        if resp is None:
            return None
        import json as _j
        return float(_j.loads(resp.text).get("score", 0))
    except Exception as exc:
        L.info(f"vision check skipped: {str(exc)[:120]}")
        return None


def find(scene: dict, used_in_video: set[str], llm=None, vision: bool = True) -> Asset | None:
    usage = load_usage()
    queries = scene.get("search_queries", [])[:3]
    cands: list[Asset] = []
    if scene.get("visual_type") == "still":
        for q in queries:
            cands += wikimedia_stills(q)
    else:
        for q in queries:
            cands += pexels(q) + pixabay(q)
    seen, uniq = set(), []
    for c in cands:
        if c.asset_id not in seen:
            seen.add(c.asset_id)
            uniq.append(c)
    for c in uniq:
        c.relevance = score(c, scene, used_in_video, usage)
    ranked = sorted(uniq, key=lambda a: a.relevance or 0, reverse=True)[:6]
    if vision and llm is not None:
        for c in ranked[:3]:
            v = vision_check(llm, c, scene)
            if v is not None:
                c.selection_notes.append(f"vision:{v}")
                c.relevance = round(0.4 * (c.relevance or 0) + 0.6 * v + 1.5, 2)
                time.sleep(0.5)
        ranked.sort(key=lambda a: a.relevance or 0, reverse=True)
    if not ranked or (ranked[0].relevance or 0) < MIN_SCORE:
        L.info(f"scene {scene.get('scene')}: no stock asset reached {MIN_SCORE}; using an original graphic")
        return None
    best = ranked[0]
    best.intended_scene = scene.get("scene")
    best.selection_notes.append(f"chosen from {len(uniq)} candidates; score {best.relevance}")
    return best
