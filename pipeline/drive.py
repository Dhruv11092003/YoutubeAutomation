"""Google Drive delivery (OAuth refresh token, scope drive.file — the app only sees files it created).

Folder tree (created on first use, then reused):
  HiddenMind/ready_to_upload | needs_review | failed_generations | scripts | storyboards |
              research_sources | audio | thumbnails | assets_manifest | archive
Uploads are idempotent: a file with the same name in the same folder is updated, not duplicated.
Credentials: GDRIVE_TOKEN_JSON secret = authorized-user JSON produced by tools/get_drive_token.py.
"""
from __future__ import annotations

import json
import mimetypes
from pathlib import Path

from . import log
from .settings import secret

L = log.get(__name__)
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDERS = ("ready_to_upload", "needs_review", "failed_generations", "scripts", "storyboards", "research_sources",
           "audio", "thumbnails", "assets_manifest", "archive")
FOLDER_MIME = "application/vnd.google-apps.folder"


class DriveUnavailable(RuntimeError):
    pass


class Drive:
    def __init__(self, root_name: str = "HiddenMind"):
        raw = secret("GDRIVE_TOKEN_JSON")
        if not raw:
            raise DriveUnavailable("GDRIVE_TOKEN_JSON is not set (see docs/GOOGLE_DRIVE_SETUP.md)")
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise DriveUnavailable("google-api-python-client / google-auth not installed") from exc
        info = json.loads(raw)
        creds = Credentials.from_authorized_user_info(info, info.get("scopes") or SCOPES)
        if not creds.valid:
            try:
                creds.refresh(Request())
            except Exception as exc:
                raise DriveUnavailable(f"Drive token refresh failed ({exc}). If your OAuth consent screen is in "
                                       "'Testing', tokens expire after 7 days: publish the app (docs/GOOGLE_DRIVE_SETUP.md) "
                                       "and re-run tools/get_drive_token.py.") from exc
        self.svc = build("drive", "v3", credentials=creds, cache_discovery=False)
        self.root = self._folder(root_name, None)
        self.folders = {f: self._folder(f, self.root) for f in FOLDERS}

    def _find(self, name: str, parent: str | None, mime: str | None = None) -> str | None:
        q = [f"name = '{name.replace(chr(39), chr(92) + chr(39))}'", "trashed = false"]
        if parent:
            q.append(f"'{parent}' in parents")
        if mime:
            q.append(f"mimeType = '{mime}'")
        r = self.svc.files().list(q=" and ".join(q), fields="files(id,name)", pageSize=5, spaces="drive").execute()
        files = r.get("files", [])
        return files[0]["id"] if files else None

    def _folder(self, name: str, parent: str | None) -> str:
        fid = self._find(name, parent, FOLDER_MIME)
        if fid:
            return fid
        body = {"name": name, "mimeType": FOLDER_MIME, **({"parents": [parent]} if parent else {})}
        return self.svc.files().create(body=body, fields="id").execute()["id"]

    def subfolder(self, folder: str, name: str) -> str:
        return self._folder(name, self.folders[folder])

    def upload(self, path: Path, folder_id: str, name: str | None = None) -> dict:
        from googleapiclient.http import MediaFileUpload
        name = name or path.name
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        media = MediaFileUpload(str(path), mimetype=mime, resumable=path.stat().st_size > 5_000_000, chunksize=8 * 1024 * 1024)
        existing = self._find(name, folder_id)
        if existing:
            f = self.svc.files().update(fileId=existing, media_body=media, fields="id,name,webViewLink").execute()
        else:
            f = self.svc.files().create(body={"name": name, "parents": [folder_id]}, media_body=media,
                                        fields="id,name,webViewLink").execute()
        L.info(f"drive upload ok: {name}")
        return f

    def deliver(self, production_id: str, status_folder: str, files: dict[str, Path], extras: dict[str, list[Path]]) -> dict:
        """files -> one subfolder per video in ready_to_upload/needs_review/failed_generations; extras -> typed folders."""
        target = self.subfolder(status_folder, production_id)
        links = {}
        for label, p in files.items():
            if p and Path(p).exists():
                links[label] = self.upload(Path(p), target).get("webViewLink")
        for folder, paths in extras.items():
            for p in paths:
                if p and Path(p).exists():
                    name = Path(p).name
                    self.upload(Path(p), self.folders[folder], name if name.startswith(production_id) else f"{production_id}_{name}")
        return {"folder": status_folder, "links": links}
