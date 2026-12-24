"""Daily publisher: upload the factory's due videos from Google Drive to YouTube.

    python -m publisher.youtube_publisher               # upload what is due (GitHub Actions)
    python -m publisher.youtube_publisher --dry-run     # list what would be uploaded; no uploads, no writes
    python -m publisher.youtube_publisher --local-drive factory_out/drive --dry-run   # against a dry-run batch

Reads weeks/<week>/weekly_manifest.json for last, this and next ISO week. An item is due when
its publish_at falls inside the look-ahead window (channel youtube.use_publish_at: true, uploaded
private with publishAt so YouTube releases it on the minute) or has already passed
(use_publish_at: false, uploaded with the channel's privacy, private by default).

Quota: videos.insert costs 1,600 of the project's 10,000 daily units, so the run stops early
when the next upload would cross the budget, and on quotaExceeded it stops and retries next run.
Only the items it touched are written back (read-merge-write), so it never clobbers the batch.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kaggle_pipeline import config, drive_sync, manifest as mf, oauth, secret_store  # noqa: E402

YT_UPLOAD = "https://www.googleapis.com/upload/youtube/v3/videos"
YT_THUMB = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
YT_API = "https://www.googleapis.com/youtube/v3"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]
COST = {"insert": 1600, "thumbnail": 50, "list": 1}
CHUNK = 16 * 1024 * 1024
STALE_UPLOADING = timedelta(hours=2)
# What the factory has put on YouTube, for the older Daily Short pipeline: it counts these as that day's Short and
# never schedules its own Short at the same time on the same channel (tools/next_slot.py, pipeline/youtube_upload.py).
SCHEDULE_FILE = ROOT / "data" / "factory_schedule.json"


class QuotaExhausted(RuntimeError):
    pass


def youtube_session(channel: dict[str, Any]) -> oauth.GoogleSession:
    yt = channel["youtube"]
    token = secret_store.get(yt.get("token_secret", "")) if yt.get("token_secret") else None
    if not token and yt.get("refresh_token_secret"):
        token = secret_store.get(yt["refresh_token_secret"])
    if not token and yt.get("shared_token_fallback", True):
        # the older pipeline's single token; never for a channel that must not borrow another channel's token
        token = secret_store.get("YOUTUBE_REFRESH_TOKEN")
    if not token:
        raise oauth.AuthError(f"no YouTube credential for {channel['name']}: set {yt.get('token_secret')} "
                              f"or {yt.get('refresh_token_secret')} (+ YOUTUBE_CLIENT_SECRET)")
    creds = oauth.parse_credentials(token, secret_store.get("YOUTUBE_CLIENT_SECRET"))
    return oauth.GoogleSession(creds, SCOPES)


def verify_channel(s: Any, channel: dict[str, Any]) -> None:
    """When youtube.channel_id is set, refuse a token that signs in to any other channel.

    Picking the wrong channel on the Google sign-in screen would otherwise put this channel's
    videos on another one. Costs 1 quota unit per run."""
    want = (channel.get("youtube") or {}).get("channel_id")
    if not want:
        return
    try:
        r = s.request("GET", f"{YT_API}/channels", params={"part": "id", "mine": "true"})
        ids = [c.get("id") for c in (r.json() or {}).get("items", [])]
    except requests.HTTPError as exc:
        raise oauth.AuthError(f"could not confirm which channel the {channel['name']} token uploads to: "
                              f"{str(exc)[:160]}") from exc
    if want not in ids:
        raise oauth.AuthError(f"the {channel['name']} token signs in to {', '.join(ids) or 'no channel'}, not {want}; "
                              f"mint it again and pick the right channel")


def video_body(item: dict[str, Any], channel: dict[str, Any], now: datetime) -> dict[str, Any]:
    yt = channel["youtube"]
    when = mf.parse_iso(item["publish_at"])
    status: dict[str, Any] = {"selfDeclaredMadeForKids": bool(yt.get("made_for_kids", False)),
                              "containsSyntheticMedia": bool(item.get("ai_disclosure", True)),
                              "embeddable": True, "license": "youtube"}
    if yt.get("use_publish_at") and when > now + timedelta(minutes=15):
        status["privacyStatus"] = "private"  # YouTube requires private for scheduled release
        status["publishAt"] = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    elif yt.get("use_publish_at"):
        status["privacyStatus"] = "public"   # automatic channel, slot already reached: release now, never strand it
    else:
        status["privacyStatus"] = item.get("privacy", "private")
    lang = item.get("language", yt.get("default_language", "en"))
    return {"snippet": {"title": item["title"][:100], "description": item["description"][:5000],
                        "tags": item.get("tags", [])[:30], "categoryId": str(item.get("category_id", "27")),
                        "defaultLanguage": lang, "defaultAudioLanguage": lang},
            "status": status}


def upload_video(s: oauth.GoogleSession, path: Path, body: dict[str, Any]) -> str:
    size = path.stat().st_size
    r = s.request("POST", YT_UPLOAD, params={"uploadType": "resumable", "part": "snippet,status"}, json=body,
                  headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)})
    session_url = r.headers["Location"]
    offset = 0
    with open(path, "rb") as fh:
        while True:
            fh.seek(offset)
            chunk = fh.read(CHUNK)
            end = offset + len(chunk) - 1
            resp = s.request("PUT", session_url, data=chunk, expect=(200, 201, 308), timeout=600,
                             headers={"Content-Range": f"bytes {offset}-{end}/{size}", "Content-Type": "video/mp4"})
            if resp.status_code in (200, 201):
                return resp.json()["id"]
            rng = resp.headers.get("Range")  # 308: resume from what YouTube confirms it has
            offset = int(rng.split("-")[1]) + 1 if rng else end + 1
            if offset >= size and not chunk:
                raise RuntimeError("upload finished without a video id")


def set_thumbnail(s: oauth.GoogleSession, video_id: str, image: Path) -> bool:
    try:
        s.request("POST", YT_THUMB, params={"videoId": video_id, "uploadType": "media"}, data=image.read_bytes(),
                  headers={"Content-Type": "image/jpeg"})
        return True
    except requests.HTTPError as exc:  # unverified channels cannot set custom thumbnails
        print(f"  thumbnail skipped: {str(exc)[:160]}")
        return False


def find_uploaded(s: oauth.GoogleSession, title: str) -> str | None:
    """Recover an upload whose run died before saving the id (2-3 quota units)."""
    ch = s.request("GET", f"{YT_API}/channels", params={"part": "contentDetails", "mine": "true"}).json()
    items = ch.get("items", [])
    if not items:
        return None
    playlist = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    pl = s.request("GET", f"{YT_API}/playlistItems", params={"part": "snippet", "playlistId": playlist,
                                                              "maxResults": 25}).json()
    for it in pl.get("items", []):
        if it["snippet"]["title"].strip() == title.strip():
            return it["snippet"]["resourceId"]["videoId"]
    return None


class Publisher:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.factory = config.load_factory()
        self.channels = config.load_channels()
        self.cfg = self.factory["publisher"]
        self.now = mf.parse_iso(args.now) if args.now else datetime.now(timezone.utc)
        self.storage = (drive_sync.LocalDrive(Path(args.local_drive)) if args.local_drive
                        else drive_sync.DriveSync.from_secrets(self.factory))
        self.sessions: dict[str, oauth.GoogleSession] = {}
        self.no_creds: dict[str, str] = {}
        self.units = 0
        self.lines: list[str] = []

    def say(self, line: str) -> None:
        print(line, flush=True)
        self.lines.append(line)

    def weeks(self) -> list[str]:
        return sorted({mf.week_id((self.now + timedelta(days=d)).date()) for d in (-7, 0, 2, 7)})

    def session(self, channel: str) -> oauth.GoogleSession:
        if channel not in self.sessions:
            s = youtube_session(self.channels[channel])
            verify_channel(s, self.channels[channel])
            self.sessions[channel] = s
        return self.sessions[channel]

    def channel_ready(self, channel: str) -> bool:
        """False when the channel has no usable YouTube credentials yet.

        A channel that is not connected yet (e.g. Study before its token is
        added) must not stop uploads for the others or burn its items' attempts."""
        if channel in self.no_creds:
            return False
        try:
            self.session(channel)
            return True
        except (oauth.AuthError, secret_store.MissingSecret) as exc:
            self.no_creds[channel] = str(exc)
            self.say(f"  [{channel}] skipped: no usable YouTube credentials ({str(exc)[:160]})")
            return False

    def save(self, week: str, updates: dict[str, dict[str, Any]]) -> None:
        if self.args.dry_run or not updates:
            return
        remote = self.storage.read_json(drive_sync.week_folder(week), "weekly_manifest.json")
        for item in remote["items"]:
            if item["id"] in updates:
                item.update(updates[item["id"]])
        errors = mf.validate(remote)
        if errors:
            raise ValueError(f"refusing to save an invalid manifest: {errors[:3]}")
        self.storage.upload_json(remote, drive_sync.week_folder(week), "weekly_manifest.json")

    def budget_allows(self, item: dict[str, Any]) -> bool:
        need = COST["insert"] + (COST["thumbnail"] if item.get("thumbnail_file_id") else 0)
        return self.units + need <= int(self.cfg["daily_quota_units"]) - int(self.cfg["quota_reserve_units"])

    def recover_stale(self, week: str, manifest: dict[str, Any]) -> None:
        for item in manifest["items"]:
            if item.get("status") != "uploading":
                continue
            started = mf.parse_iso(item.get("upload_started_at") or item["publish_at"])
            if self.now - started < STALE_UPLOADING:
                continue
            vid = None
            if not self.args.dry_run:
                if not self.channel_ready(item["channel"]):
                    continue
                try:
                    vid = find_uploaded(self.session(item["channel"]), item["title"])
                    self.units += 3
                except Exception as exc:
                    self.say(f"  {item['id']}: recovery lookup failed: {exc}")
            scheduled = (self.channels[item["channel"]]["youtube"].get("use_publish_at")
                         and mf.parse_iso(item["publish_at"]) > self.now)
            upd = ({"status": "scheduled" if scheduled else "uploaded", "youtube_video_id": vid}
                   if vid else {"status": "failed", "error": "upload interrupted; will retry"})
            item.update(upd)
            self.say(f"  {item['id']}: stale upload -> {upd['status']}")
            self.save(week, {item["id"]: upd})

    def bring_forward(self, channels: list[str], lead: timedelta = timedelta(minutes=30)) -> int:
        """Move rendered, not yet uploaded videos of these channels into the nearest free slots.

        Slots come from each channel's schedule (this week and the next two), starting `lead` from
        now. A slot is free when no other item of that channel holds it. A video only moves
        earlier, never later. Returns how many moved.
        """
        manifests = {w: self.storage.read_json(drive_sync.week_folder(w), "weekly_manifest.json")
                     for w in self.weeks()}
        manifests = {w: m for w, m in manifests.items() if m and not (m.get("dry_run") and not self.args.local_drive)}
        moved = 0
        for name in channels:
            if name not in self.channels:
                self.say(f"bring forward: unknown channel '{name}'")
                continue
            ch = self.channels[name]
            if not ch["youtube"].get("use_publish_at"):
                self.say(f"bring forward: {name} does not schedule ahead (use_publish_at off); skipped")
                continue
            entries = [(w, it) for w, m in manifests.items() for it in m["items"] if it["channel"] == name]
            movable = sorted([(w, it) for w, it in entries if it.get("status") == "rendered" and it.get("drive_file_id")
                              and not self.held(w, it)],
                             key=lambda e: mf.parse_iso(e[1]["publish_at"]))
            held = {mf.parse_iso(it["publish_at"]) for w, it in entries if (w, it) not in movable}
            weeks = sorted({mf.week_id((self.now + timedelta(days=d)).date()) for d in (0, 7, 14)})
            updates: dict[str, dict[str, dict[str, Any]]] = {}
            for kind in sorted({it["kind"] for _, it in movable}):
                free = [sl["publish_at"] for wk in weeks for sl in mf.plan_slots(ch, wk)
                        if sl["kind"] == kind and sl["publish_at"] >= self.now + lead and sl["publish_at"] not in held]
                free.sort()
                for (week, it), slot in zip([e for e in movable if e[1]["kind"] == kind], free):
                    old = mf.parse_iso(it["publish_at"])
                    if slot >= old:
                        continue
                    new = mf.iso(slot)
                    self.say(f"bring forward: {it['id']} {it['publish_at']} -> {new}")
                    updates.setdefault(week, {})[it["id"]] = {"publish_at": new}
                    moved += 1
            for week, upd in updates.items():
                self.save(week, upd)
        return moved

    def held(self, week: str, item: dict[str, Any]) -> bool:
        """publisher.hold keeps a week's channel off YouTube, except videos made again (runner --redo), which
        are exactly what the hold was waiting for."""
        if f"{week}/{item['channel']}" not in set(self.cfg.get("hold") or []):
            return False
        mark = item.get("remade")
        # a plain `true` comes from the first 2026-W53 re-make, whose videos a later session is making again
        # into the same Drive files: wait for that version (its mark names the stage and time), or the same
        # Short would go up twice
        return not (isinstance(mark, str) and mark)

    def report_held(self, week: str, manifest: dict[str, Any]) -> list[dict[str, Any]]:
        """Held items stay off YouTube. Ones already scheduled cannot be pulled with the upload-only
        token: list them so a person sets them to Private in YouTube Studio."""
        held = [it for it in manifest["items"] if self.held(week, it)]
        if held:
            self.say(f"{week}: {len(held)} held item(s) not uploaded (publisher.hold)")
        for it in held:
            if it.get("status") == "scheduled" and it.get("youtube_video_id") and mf.parse_iso(it["publish_at"]) > self.now:
                self.say(f"  WARNING held but still scheduled on YouTube for {it['publish_at']}: "
                         f"https://studio.youtube.com/video/{it['youtube_video_id']}/edit (set Visibility to Private)")
        return held

    def run(self) -> int:
        if self.args.bring_forward:
            n = self.bring_forward([c.strip() for c in self.args.bring_forward.split(",") if c.strip()])
            self.say(f"bring forward: {n} video(s) moved to the nearest free slots")
        ahead = {n: bool(c["youtube"].get("use_publish_at")) for n, c in self.channels.items()}
        uploaded = failed = 0
        max_uploads = int(self.args.max_uploads or self.cfg["max_uploads_per_run"])
        self.say(f"publisher at {mf.iso(self.now)}; weeks {', '.join(self.weeks())}; "
                 f"{'DRY RUN' if self.args.dry_run else 'live'}")
        for week in self.weeks():
            manifest = self.storage.read_json(drive_sync.week_folder(week), "weekly_manifest.json")
            if not manifest:
                continue
            if manifest.get("dry_run") and not self.args.local_drive:
                self.say(f"{week}: manifest is from a dry run; skipped")
                continue
            self.recover_stale(week, manifest)
            held = {it["id"] for it in self.report_held(week, manifest)}
            due = [it for it in mf.due_items(manifest, self.now, float(self.cfg["lookahead_hours"]), ahead)
                   if it["id"] not in held]
            self.say(f"{week}: {len(manifest['items'])} items, {len(due)} due")
            for item in due:
                if uploaded >= max_uploads:
                    self.say("  upload cap for this run reached")
                    break
                if not self.budget_allows(item):
                    self.say(f"  quota budget would be exceeded ({self.units} units used); stopping")
                    return self.finish(uploaded, failed)
                ch = self.channels[item["channel"]]
                body = video_body(item, ch, self.now)
                when = body["status"].get("publishAt", "on upload")
                self.say(f"  {item['id']} [{item['channel']}] '{item['title'][:60]}' -> {body['status']['privacyStatus']}, "
                         f"release {when}")
                if self.args.dry_run:
                    continue
                if not self.channel_ready(item["channel"]):
                    continue
                attempts = int(item.get("attempts", 0)) + 1
                self.save(week, {item["id"]: {"status": "uploading", "attempts": attempts,
                                              "upload_started_at": mf.iso(self.now)}})
                try:
                    vid = self.publish(item, ch, body)
                    upd = {"status": "scheduled" if "publishAt" in body["status"] else "uploaded",
                           "youtube_video_id": vid, "error": None, "uploaded_at": mf.iso(datetime.now(timezone.utc))}
                    uploaded += 1
                    self.say(f"    ok https://youtu.be/{vid}")
                    for old in item.get("replaced_video_ids") or []:   # the upload-only token cannot remove it
                        self.say(f"    WARNING this replaces https://studio.youtube.com/video/{old}/edit: "
                                 "delete it or keep it Private in YouTube Studio")
                except QuotaExhausted as exc:
                    self.save(week, {item["id"]: {"status": "failed", "error": str(exc)[:300]}})
                    self.say(f"    YouTube quota exhausted; stopping until tomorrow")
                    return self.finish(uploaded, failed + 1)
                except Exception as exc:
                    upd = {"status": "failed", "error": f"{type(exc).__name__}: {str(exc)[:280]}"}
                    failed += 1
                    self.say(f"    FAILED: {upd['error']}")
                self.save(week, {item["id"]: upd})
        return self.finish(uploaded, failed)

    def publish(self, item: dict[str, Any], ch: dict[str, Any], body: dict[str, Any]) -> str:
        s = self.session(item["channel"])
        with tempfile.TemporaryDirectory() as tmp:
            video = self.storage.download(item["drive_file_id"], Path(tmp) / "video.mp4")
            try:
                vid = upload_video(s, video, body)
            except requests.HTTPError as exc:
                if oauth.is_quota_exceeded(exc):
                    raise QuotaExhausted(str(exc)) from exc
                raise
            self.units += COST["insert"]
            if item.get("thumbnail_file_id"):
                thumb = self.storage.download(item["thumbnail_file_id"], Path(tmp) / "thumb.jpg")
                if set_thumbnail(s, vid, thumb):
                    self.units += COST["thumbnail"]
        return vid

    def write_schedule(self) -> None:
        path = Path(os.environ.get("FACTORY_SCHEDULE_FILE") or SCHEDULE_FILE)
        try:
            old = json.loads(path.read_text(encoding="utf-8")).get("slots", [])
        except Exception:
            old = []
        keep_from = self.now - timedelta(days=3)
        slots = {(s["channel"], s["publish_at"]): s for s in old if mf.parse_iso(s["publish_at"]) >= keep_from}
        for week in self.weeks():
            manifest = self.storage.read_json(drive_sync.week_folder(week), "weekly_manifest.json")
            for item in (manifest or {}).get("items", []):
                if item.get("status") in ("scheduled", "uploaded") and item.get("youtube_video_id") \
                        and mf.parse_iso(item["publish_at"]) >= keep_from:
                    yt = self.channels[item["channel"]]["youtube"]
                    when = mf.parse_iso(item["publish_at"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    slots[(item["channel"], when)] = {"channel": item["channel"], "secret": yt.get("token_secret"),
                                                      "publish_at": when, "video_id": item["youtube_video_id"]}
        data = {"_note": "written by publisher/youtube_publisher.py; read by tools/next_slot.py and "
                         "pipeline/youtube_upload.py", "slots": sorted(slots.values(), key=lambda s: s["publish_at"])}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")

    def finish(self, uploaded: int, failed: int) -> int:
        self.say(f"done: {uploaded} uploaded, {failed} failed, ~{self.units} quota units used")
        if not self.args.dry_run:
            try:
                self.write_schedule()
            except Exception as exc:  # never fail the upload run over the hand-over file
                self.say(f"schedule file not written: {exc}")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write("### Daily YouTube publisher\n\n```\n" + "\n".join(self.lines) + "\n```\n")
        return 1 if failed and not uploaded else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="list due items; upload nothing, write nothing")
    ap.add_argument("--now", help="pretend the time is this ISO timestamp (testing)")
    ap.add_argument("--local-drive", help="read manifests from a local dry-run folder instead of Google Drive")
    ap.add_argument("--max-uploads", type=int)
    ap.add_argument("--bring-forward", default="",
                    help="comma-separated channels: move their rendered, not yet uploaded videos to the nearest "
                         "free slots before uploading")
    args = ap.parse_args(argv)
    t0 = time.time()
    try:
        code = Publisher(args).run()
    except (oauth.AuthError, secret_store.MissingSecret) as exc:
        print(f"credential problem: {exc}")
        return 2
    print(f"({time.time() - t0:.0f}s)")
    return code


if __name__ == "__main__":
    sys.exit(main())
