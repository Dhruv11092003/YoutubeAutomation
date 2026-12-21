"""Upload a finished Short to the owner's channel (owner-approved: private uploads 2026-11-16; scheduled public
publishing 2026-11-20).

Guarantees, by construction:
  * The video is uploaded as "private". When the channel's publish_mode is "scheduled_public", it also carries a
    publishAt time and YouTube itself makes it public at that time (a scheduled publish; it can be cancelled in
    YouTube Studio until then). There is no code path that uploads as public or unlisted directly, and the response
    is checked: anything other than private (+ the requested publishAt) is reported as an error.
  * Uses a SEPARATE token (secret YOUTUBE_UPLOAD_TOKEN_JSON) that carries only the youtube.upload scope. The
    analytics token stays read-only. A token carrying broader YouTube scopes (full "youtube", force-ssl,
    partner) is refused, so this module cannot edit or delete existing videos even by mistake.
  * notifySubscribers=False, selfDeclaredMadeForKids=False, containsSyntheticMedia set from the disclosure decision.
  * No thumbnails.set (the API does not support custom thumbnails for Shorts).
  * The same file is never uploaded twice (sha256 ledger in data/youtube_uploads.json).
The owner reviews in YouTube Studio and switches the video to Public (or schedules it) by hand.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from . import log
from .settings import ROOT, secret

L = log.get(__name__)
UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
TOO_BROAD = ("https://www.googleapis.com/auth/youtube", "https://www.googleapis.com/auth/youtube.force-ssl",
             "https://www.googleapis.com/auth/youtubepartner")
LEDGER = ROOT / "data" / "youtube_uploads.json"
CATEGORY_EDUCATION = "27"
# A video with any of these failures is not uploaded at all (it stays in Drive for you to look at).
BLOCKING_CHECKS = {"evidence", "claim_accuracy", "video_audio_length_match", "file_integrity", "resolution",
                   "aspect_ratio", "audio_present", "narration_present", "black_frames", "sync"}


class UploadRefused(RuntimeError):
    pass


DEFAULT_SECRET = "YOUTUBE_UPLOAD_TOKEN_JSON"


def parse_token(raw: str) -> dict:
    """A key pasted into GitHub often picks up an invisible line break or tab (e.g. copied with the Client ID).
    Real key values never contain those, so they are removed before reading the JSON."""
    import re
    return json.loads(re.sub(r"[\r\n\t\u00a0\u200b\ufeff]", "", raw or ""))


def available(secret_name: str = DEFAULT_SECRET) -> bool:
    return bool(secret(secret_name))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _ledger() -> dict:
    return json.loads(LEDGER.read_text(encoding="utf-8")) if LEDGER.exists() else {}


def should_upload(qc: dict, mon: dict) -> tuple[bool, str]:
    if mon.get("route") == "rejected":
        return False, "monetization guard rejected it"
    bad = [c["name"] for c in qc.get("checks", []) if not c["passed"] and c["name"] in BLOCKING_CHECKS]
    if bad:
        return False, f"failed {', '.join(bad)}"
    return True, ""


def check_scopes(granted: set[str]) -> None:
    broad = granted & set(TOO_BROAD)
    if broad:
        raise UploadRefused(f"the upload token carries broader permissions than upload-only ({sorted(broad)}); "
                            "create it again with ONLY the youtube.upload scope (docs/API_SETUP.md section 9)")
    if granted and UPLOAD_SCOPE not in granted:
        raise UploadRefused("the upload token does not include the youtube.upload scope")


def _client(secret_name: str = DEFAULT_SECRET):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    info = parse_token(secret(secret_name))
    creds = Credentials.from_authorized_user_info(info, [UPLOAD_SCOPE])
    try:
        creds.refresh(Request())
    except Exception as exc:
        if "unauthorized_client" in str(exc):  # the refresh token belongs to another OAuth client
            raise UploadRefused(
                f"Google refused {secret_name} (unauthorized_client): its refresh token was made with a different "
                "OAuth client than the client_id/client_secret in the secret. Usually OAuth Playground's gear option "
                "'Use your own OAuth credentials' was not ticked. Make the token again (docs/API_SETUP.md section 9).") from exc
        raise
    granted = set(getattr(creds, "granted_scopes", None) or [])
    check_scopes(granted)
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def _tags(tags: list[str]) -> list[str]:
    out, total = [], 0
    for t in tags:
        t = t.replace("<", "").replace(">", "").strip()
        cost = len(t) + (2 if " " in t else 0) + 1
        if t and total + cost <= 480:
            out.append(t)
            total += cost
    return out


def body_for(meta: dict, synthetic: bool, publish_at: str | None = None) -> dict:
    status = {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
              "containsSyntheticMedia": bool(synthetic), "embeddable": True}
    if publish_at:
        status["publishAt"] = publish_at
    return {"snippet": {"title": meta["title"][:100], "description": meta["description"][:4900],
                        "tags": _tags(meta.get("tags", [])), "categoryId": CATEGORY_EDUCATION,
                        "defaultLanguage": _lang(), "defaultAudioLanguage": _lang()},
            "status": status}


def factory_times(secret_name: str) -> set:
    """Publishing times the Kaggle content factory already holds on this channel (data/factory_schedule.json)."""
    try:
        slots = json.loads((LEDGER.parent / "factory_schedule.json").read_text(encoding="utf-8")).get("slots", [])
    except Exception:
        return set()
    return {s.get("publish_at") for s in slots if s.get("secret") == secret_name}


def next_publish_time(channel: dict, secret_name: str, now=None) -> str | None:
    """The next free publishing slot for this channel (channel.json "publish": {"tz", "times"}), at least 45 minutes
    ahead and not already taken by another scheduled Short of the same channel. RFC 3339 UTC, or None."""
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    cfg = channel.get("publish") or {}
    if not cfg.get("times"):
        return None
    tz = ZoneInfo(cfg.get("tz", "UTC"))
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    taken = {r.get("publish_at") for r in _ledger().values() if r.get("secret", DEFAULT_SECRET) == secret_name}
    taken |= factory_times(secret_name)
    for day in range(0, 8):
        for t in sorted(cfg["times"]):
            h, m = map(int, t.split(":"))
            cand = (now + timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            iso = cand.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if cand > now + timedelta(minutes=45) and iso not in taken:
                return iso
    return None


def _lang() -> str:
    from . import lang
    return lang.current()


def upload_private(video: Path, meta: dict, synthetic: bool, production_id: str, secret_name: str = DEFAULT_SECRET,
                   publish_at: str | None = None) -> dict:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    digest = sha256(video)
    done = _ledger().get(digest)
    if done:
        L.info(f"[{production_id}] already uploaded as {done['video_id']}; not uploading again")
        return done
    yt = _client(secret_name)
    body = body_for(meta, synthetic, publish_at)
    assert body["status"]["privacyStatus"] == "private"
    req = yt.videos().insert(part="snippet,status", body=body, notifySubscribers=False,
                             media_body=MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8 * 1024 * 1024,
                                                        resumable=True))
    resp, tries = None, 0
    while resp is None:
        try:
            _, resp = req.next_chunk()
        except HttpError as exc:
            status = getattr(exc.resp, "status", 0)
            if status in (500, 502, 503, 504) and tries < 5:
                tries += 1
                time.sleep(2 ** tries)
                continue
            text = str(exc)
            if "uploadLimitExceeded" in text or "quotaExceeded" in text:
                raise UploadRefused("YouTube upload limit reached for today; the video is in Drive, try tomorrow") from exc
            if "insufficientPermissions" in text or status == 403:
                raise UploadRefused(f"YouTube refused the upload (permissions): {text[:200]}") from exc
            raise
    privacy = resp.get("status", {}).get("privacyStatus")
    if privacy != "private":
        raise UploadRefused(f"video {resp.get('id')} came back as '{privacy}', not private: check it in YouTube Studio now")
    got = resp.get("status", {}).get("publishAt")
    if publish_at and not got:
        L.warning(f"[{production_id}] YouTube did not keep the publish time; the video stays private")
    rec = {"video_id": resp["id"], "production_id": production_id, "url": f"https://youtube.com/shorts/{resp['id']}",
           "studio": f"https://studio.youtube.com/video/{resp['id']}/edit", "privacy": privacy,
           "publish_at": got or None, "secret": secret_name,
           "uploaded_at": datetime.now(timezone.utc).isoformat(), "synthetic_disclosed": bool(synthetic)}
    led = _ledger()
    led[digest] = rec
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(led, indent=1), encoding="utf-8")
    L.info(f"[{production_id}] uploaded to YouTube as PRIVATE{' and SCHEDULED PUBLIC at ' + got if got else ''}: "
           f"{rec['studio']}")
    return rec
