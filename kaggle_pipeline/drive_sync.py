"""Google Drive storage for the factory (Drive REST v3 over requests).

Layout (all created by the app, because the drive.file scope only sees app-created files):
  ContentFactory/
    weeks/<2027-W01>/<channel>/<item_id>.mp4, <item_id>_thumb.jpg, <item_id>.json
    weeks/<2027-W01>/weekly_manifest.json
    state/<2027-W01>/progress.json
    state/history.json            (topics already used, study topics released)

LocalDrive mirrors the same API on the local disk for --dry-run and tests.
"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
from pathlib import Path
from typing import Any

from . import oauth, secret_store

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER = "application/vnd.google-apps.folder"
SCOPES = ["https://www.googleapis.com/auth/drive.file"]
CHUNK = 16 * 1024 * 1024


def _q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class DriveSync:
    def __init__(self, session: oauth.GoogleSession, root_name: str = "ContentFactory",
                 shared_drive_id: str | None = None):
        self.s = session
        self.root_name = root_name
        self.shared = shared_drive_id
        self._folders: dict[str, str] = {}

    @classmethod
    def from_secrets(cls, factory: dict[str, Any]) -> "DriveSync":
        cfg = factory["drive"]
        token = secret_store.require(cfg["token_secret"], *cfg.get("token_secret_fallbacks", []))
        creds = oauth.parse_credentials(token, secret_store.get("GOOGLE_DRIVE_CLIENT_SECRET"))
        return cls(oauth.GoogleSession(creds, SCOPES), cfg["root_folder"], cfg.get("shared_drive_id"))

    def _params(self, **extra: Any) -> dict[str, Any]:
        p = {"supportsAllDrives": "true", **extra}
        if self.shared and "q" in extra:
            p.update({"includeItemsFromAllDrives": "true", "corpora": "drive", "driveId": self.shared})
        return p

    # ------------------------------------------------------------------ lookup
    def find(self, name: str, parent: str | None, folder: bool | None = None) -> str | None:
        q = [f"name = '{_q(name)}'", "trashed = false"]
        if parent:
            q.append(f"'{parent}' in parents")
        if folder is True:
            q.append(f"mimeType = '{FOLDER}'")
        elif folder is False:
            q.append(f"mimeType != '{FOLDER}'")
        r = self.s.request("GET", API, params=self._params(q=" and ".join(q), fields="files(id,name,modifiedTime)",
                                                            orderBy="modifiedTime desc", pageSize=10))
        files = r.json().get("files", [])
        return files[0]["id"] if files else None

    def list(self, folder_path: str) -> list[dict[str, Any]]:
        parent = self.folder(folder_path)
        out, token = [], None
        while True:
            params = self._params(q=f"'{parent}' in parents and trashed = false", pageSize=200,
                                  fields="nextPageToken, files(id,name,mimeType,size,modifiedTime)")
            if token:
                params["pageToken"] = token
            body = self.s.request("GET", API, params=params).json()
            out += body.get("files", [])
            token = body.get("nextPageToken")
            if not token:
                return out

    def folder(self, path: str) -> str:
        """Folder id for 'a/b/c' under the root, creating missing folders."""
        key = path.strip("/")
        if key in self._folders:
            return self._folders[key]
        parent = self.shared or None
        root = self.find(self.root_name, parent, folder=True) if "" not in self._folders else self._folders[""]
        if not root:
            root = self._mkdir(self.root_name, parent)
        self._folders[""] = root
        cur, walked = root, []
        for part in [p for p in key.split("/") if p]:
            walked.append(part)
            k = "/".join(walked)
            if k not in self._folders:
                self._folders[k] = self.find(part, cur, folder=True) or self._mkdir(part, cur)
            cur = self._folders[k]
        return cur

    def _mkdir(self, name: str, parent: str | None) -> str:
        meta: dict[str, Any] = {"name": name, "mimeType": FOLDER}
        if parent:
            meta["parents"] = [parent]
        return self.s.request("POST", API, params=self._params(fields="id"), json=meta).json()["id"]

    # ------------------------------------------------------------------ files
    def upload(self, local: Path, folder_path: str, name: str | None = None, mime: str | None = None) -> str:
        """Resumable upload; replaces the content when a file of that name already exists."""
        local = Path(local)
        name = name or local.name
        mime = mime or mimetypes.guess_type(name)[0] or "application/octet-stream"
        parent = self.folder(folder_path)
        existing = self.find(name, parent, folder=False)
        size = local.stat().st_size
        headers = {"X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size),
                   "Content-Type": "application/json; charset=UTF-8"}
        if existing:
            r = self.s.request("PATCH", f"{UPLOAD}/{existing}", params=self._params(uploadType="resumable"),
                               headers=headers, json={"name": name})
        else:
            r = self.s.request("POST", UPLOAD, params=self._params(uploadType="resumable"), headers=headers,
                               json={"name": name, "parents": [parent]})
        session_url = r.headers["Location"]
        with open(local, "rb") as fh:
            offset = 0
            while True:
                chunk = fh.read(CHUNK)
                end = offset + len(chunk) - 1
                rng = f"bytes {offset}-{end}/{size}" if chunk else f"bytes */{size}"
                resp = self.s.request("PUT", session_url, data=chunk, expect=(200, 201, 308),
                                      headers={"Content-Range": rng, "Content-Type": mime})
                if resp.status_code in (200, 201):
                    return resp.json()["id"]
                offset = end + 1
                if not chunk:
                    raise RuntimeError(f"upload of {name} ended without a file id")

    def upload_json(self, obj: Any, folder_path: str, name: str, tmp_dir: Path | None = None) -> str:
        tmp = Path(tmp_dir or "/tmp") / f".drive_{os.getpid()}_{name}"
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            return self.upload(tmp, folder_path, name, "application/json")
        finally:
            tmp.unlink(missing_ok=True)

    def download(self, file_id: str, dest: Path) -> Path:
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = self.s.request("GET", f"{API}/{file_id}", params=self._params(alt="media"), stream=True, timeout=600)
        with open(dest, "wb") as fh:
            for block in r.iter_content(1024 * 1024):
                fh.write(block)
        return dest

    def read_json(self, folder_path: str, name: str) -> Any | None:
        fid = self.find(name, self.folder(folder_path), folder=False)
        if not fid:
            return None
        r = self.s.request("GET", f"{API}/{fid}", params=self._params(alt="media"))
        return json.loads(r.content.decode("utf-8"))

    def file_id(self, folder_path: str, name: str) -> str | None:
        return self.find(name, self.folder(folder_path), folder=False)


class LocalDrive:
    """Same interface on the local disk (dry runs, tests). File ids are relative paths."""

    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def folder(self, path: str) -> str:
        p = self.root / path.strip("/")
        p.mkdir(parents=True, exist_ok=True)
        return str(p.relative_to(self.root))

    def upload(self, local: Path, folder_path: str, name: str | None = None, mime: str | None = None) -> str:
        dest = self.root / self.folder(folder_path) / (name or Path(local).name)
        if Path(local).resolve() != dest.resolve():
            shutil.copyfile(local, dest)
        return str(dest.relative_to(self.root))

    def upload_json(self, obj: Any, folder_path: str, name: str, tmp_dir: Path | None = None) -> str:
        dest = self.root / self.folder(folder_path) / name
        dest.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        return str(dest.relative_to(self.root))

    def download(self, file_id: str, dest: Path) -> Path:
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.root / file_id, dest)
        return Path(dest)

    def read_json(self, folder_path: str, name: str) -> Any | None:
        p = self.root / folder_path.strip("/") / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def file_id(self, folder_path: str, name: str) -> str | None:
        p = self.root / folder_path.strip("/") / name
        return str(p.relative_to(self.root)) if p.exists() else None

    def list(self, folder_path: str) -> list[dict[str, Any]]:
        p = self.root / folder_path.strip("/")
        if not p.exists():
            return []
        return [{"id": str(c.relative_to(self.root)), "name": c.name,
                 "mimeType": FOLDER if c.is_dir() else "application/octet-stream"} for c in sorted(p.iterdir())]


def week_folder(week: str, channel: str | None = None) -> str:
    return f"weeks/{week}" + (f"/{channel}" if channel else "")


def state_folder(week: str | None = None) -> str:
    return "state" + (f"/{week}" if week else "")
