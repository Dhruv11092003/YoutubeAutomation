"""Upload a finished Short to the owner's channel as PRIVATE (owner-approved 2026-11-16).

Guarantees, by construction:
  * privacyStatus is always "private". There is no code path that sets public, unlisted or publishAt, and the
    response is checked: anything other than private is reported as an error.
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
    creds.refresh(Request())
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


def body_for(meta: dict, synthetic: bool) -> dict:
    return {"snippet": {"title": meta["title"][:100], "description": meta["description"][:4900],
                        "tags": _tags(meta.get("tags", [])), "categoryId": CATEGORY_EDUCATION,
                        "defaultLanguage": _lang(), "defaultAudioLanguage": _lang()},
            "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": bool(synthetic), "embeddable": True}}


def _lang() -> str:
    from . import lang
    return lang.current()


def upload_private(video: Path, meta: dict, synthetic: bool, production_id: str, secret_name: str = DEFAULT_SECRET) -> dict:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    digest = sha256(video)
    done = _ledger().get(digest)
    if done:
        L.info(f"[{production_id}] already uploaded as {done['video_id']}; not uploading again")
        return done
    yt = _client(secret_name)
    body = body_for(meta, synthetic)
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
    rec = {"video_id": resp["id"], "production_id": production_id, "url": f"https://youtube.com/shorts/{resp['id']}",
           "studio": f"https://studio.youtube.com/video/{resp['id']}/edit", "privacy": privacy,
           "uploaded_at": datetime.now(timezone.utc).isoformat(), "synthetic_disclosed": bool(synthetic)}
    led = _ledger()
    led[digest] = rec
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(led, indent=1), encoding="utf-8")
    L.info(f"[{production_id}] uploaded to YouTube as PRIVATE: {rec['studio']}")
    return rec
