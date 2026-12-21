"""Minimal Google OAuth session over requests: refresh-token auth, retries, never logs tokens.

Accepted credential JSON shapes (all from secrets, never from files in the repo):
  * authorized-user JSON  {"client_id", "client_secret", "refresh_token", ...}
    (what tools/factory_mint_token.py, tools/get_drive_token.py and google-auth's to_json() produce)
  * {"refresh_token": "..."} plus a separate client secret JSON ({"installed": {...}} or {"web": {...}})
  * a service-account key {"type": "service_account", ...} (Drive only; needs a Shared Drive)
"""
from __future__ import annotations

import json
import random
import time
from typing import Any

import requests

TOKEN_URL = "https://oauth2.googleapis.com/token"
RETRY_STATUS = {429, 500, 502, 503, 504}


class AuthError(RuntimeError):
    pass


def parse_credentials(token_json: str, client_secret_json: str | None = None) -> dict[str, Any]:
    try:
        data = json.loads(token_json)
    except ValueError:
        data = {"refresh_token": token_json.strip()}  # a bare refresh token string
    if data.get("type") == "service_account":
        return data
    if client_secret_json and not data.get("client_id"):
        cs = json.loads(client_secret_json)
        cs = cs.get("installed") or cs.get("web") or cs
        data = {**data, "client_id": cs.get("client_id"), "client_secret": cs.get("client_secret")}
    missing = [k for k in ("client_id", "client_secret", "refresh_token") if not data.get(k)]
    if missing:
        raise AuthError(f"credential JSON is missing {', '.join(missing)}")
    return data


class GoogleSession:
    def __init__(self, creds: dict[str, Any], scopes: list[str] | None = None, session: requests.Session | None = None):
        self.creds = creds
        self.scopes = scopes or []
        self.http = session or requests.Session()
        self._token: str | None = None
        self._expiry = 0.0
        self._sa = None
        if creds.get("type") == "service_account":
            from google.oauth2 import service_account  # google-auth (present on Kaggle and in requirements.txt)
            self._sa = service_account.Credentials.from_service_account_info(creds, scopes=self.scopes)

    def token(self) -> str:
        if self._token and time.time() < self._expiry - 60:
            return self._token
        if self._sa is not None:
            from google.auth.transport.requests import Request
            self._sa.refresh(Request())
            self._token, self._expiry = self._sa.token, time.time() + 3000
            return self._token
        r = self.http.post(TOKEN_URL, data={"client_id": self.creds["client_id"],
                                            "client_secret": self.creds["client_secret"],
                                            "refresh_token": self.creds["refresh_token"],
                                            "grant_type": "refresh_token"}, timeout=30)
        if r.status_code != 200:
            reason = ""
            try:
                reason = r.json().get("error", "")
            except ValueError:
                pass
            hint = (" The refresh token was revoked or expired: if the OAuth consent screen is in 'Testing', "
                    "tokens expire after 7 days; publish the app ('In production') and mint a new token."
                    if reason == "invalid_grant" else "")
            raise AuthError(f"token refresh failed: HTTP {r.status_code} {reason}.{hint}")
        body = r.json()
        self._token = body["access_token"]
        self._expiry = time.time() + float(body.get("expires_in", 3600))
        return self._token

    def request(self, method: str, url: str, *, retries: int = 5, expect: tuple[int, ...] = (200,),
                **kw: Any) -> requests.Response:
        headers = dict(kw.pop("headers", {}) or {})
        timeout = kw.pop("timeout", 120)
        last: requests.Response | None = None
        for attempt in range(retries):
            headers["Authorization"] = f"Bearer {self.token()}"
            try:
                r = self.http.request(method, url, headers=headers, timeout=timeout, **kw)
            except requests.RequestException:
                if attempt == retries - 1:
                    raise
                time.sleep(min(60, 2 ** attempt + random.random()))
                continue
            if r.status_code == 401 and attempt == 0:
                self._token = None
                continue
            if r.status_code in RETRY_STATUS or (r.status_code == 403 and _rate_limited(r)):
                last = r
                time.sleep(min(60, 2 ** attempt + random.random()))
                continue
            if r.status_code not in expect and r.status_code >= 400:
                raise requests.HTTPError(f"{method} {url.split('?')[0]} -> HTTP {r.status_code}: {_reason(r)}",
                                         response=r)
            return r
        assert last is not None
        raise requests.HTTPError(f"{method} {url.split('?')[0]} -> HTTP {last.status_code} after {retries} tries: "
                                 f"{_reason(last)}", response=last)


def _reason(r: requests.Response) -> str:
    try:
        err = r.json().get("error", {})
        if isinstance(err, dict):
            reasons = [e.get("reason", "") for e in err.get("errors", [])]
            return f"{err.get('message', '')[:200]} {reasons}"
        return str(err)[:200]
    except ValueError:
        return r.text[:200]


def _rate_limited(r: requests.Response) -> bool:
    try:
        reasons = {e.get("reason") for e in r.json().get("error", {}).get("errors", [])}
    except (ValueError, AttributeError):
        return False
    return bool(reasons & {"rateLimitExceeded", "userRateLimitExceeded"})


def is_quota_exceeded(exc: Exception) -> bool:
    resp = getattr(exc, "response", None)
    if resp is None or resp.status_code != 403:
        return False
    try:
        reasons = {e.get("reason") for e in resp.json().get("error", {}).get("errors", [])}
    except (ValueError, AttributeError):
        return False
    return bool(reasons & {"quotaExceeded", "dailyLimitExceeded", "uploadLimitExceeded"})
