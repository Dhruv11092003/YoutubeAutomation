#!/usr/bin/env python3
"""Mint an OAuth refresh token for the content factory. Run on YOUR computer, never in CI.

    pip install google-auth-oauthlib
    python tools/factory_mint_token.py --client-secret ~/Downloads/client_secret.json --kind drive --out drive_token.json
    python tools/factory_mint_token.py --client-secret ~/Downloads/client_secret.json --kind youtube --out yt_study.json

A browser opens. For --kind youtube, pick the exact channel (brand account) this token should
upload to; run once per channel. The file written is an authorized-user JSON
({client_id, client_secret, refresh_token, ...}) with permissions 600. Store it as a secret and
delete the file:

    gh secret set GOOGLE_DRIVE_TOKEN < drive_token.json            # GitHub (publisher)
    gh secret set YOUTUBE_UPLOAD_TOKEN_JSON_STUDY < yt_study.json  # GitHub (publisher)
    (and paste the Drive JSON into Kaggle > Add-ons > Secrets as GOOGLE_DRIVE_TOKEN)

The token is never printed. Before minting, set the OAuth consent screen to "In production":
in "Testing", Google expires refresh tokens after 7 days and uploads stop.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

SCOPES = {
    "drive": ["https://www.googleapis.com/auth/drive.file"],
    "youtube": ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"],
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--client-secret", required=True, help="OAuth client JSON (Desktop app) from Google Cloud")
    ap.add_argument("--kind", choices=sorted(SCOPES), required=True)
    ap.add_argument("--out", required=True, help="where to write the token JSON (keep it out of the repo)")
    a = ap.parse_args()
    out = Path(a.out).expanduser().resolve()
    repo = Path(__file__).resolve().parent.parent
    if repo in out.parents and not out.name.endswith("token.json"):
        print("Refusing to write a token inside the repository unless its name ends in token.json (git-ignored).")
        return 1
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("pip install google-auth-oauthlib  (on your computer only)")
        return 1
    flow = InstalledAppFlow.from_client_secrets_file(str(Path(a.client_secret).expanduser()), SCOPES[a.kind])
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    if not creds.refresh_token:
        print("No refresh token returned. Remove the app at https://myaccount.google.com/permissions and retry.")
        return 1
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(creds.to_json())
    print(f"Saved {out} (scopes: {json.loads(creds.to_json()).get('scopes')}). Store it as a secret, then delete it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
