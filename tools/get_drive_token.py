#!/usr/bin/env python3
"""One-time Google Drive authorisation (run on YOUR computer, not in GitHub Actions).

1. Put the OAuth client file you downloaded from Google Cloud at config/client_secret.json
   (see docs/GOOGLE_DRIVE_SETUP.md).
2. python tools/get_drive_token.py
3. A browser opens; sign in with the Google account whose Drive should receive the videos.
4. The token is saved to drive_token.json (git-ignored). Store it as the GitHub secret
   GDRIVE_TOKEN_JSON:   gh secret set GDRIVE_TOKEN_JSON < drive_token.json
   then delete drive_token.json.
Scope: drive.file — the app can only see and change files it created itself.
The token itself is never printed.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def main() -> int:
    secret = ROOT / "config" / "client_secret.json"
    if not secret.exists():
        print(f"Missing {secret}. Follow docs/GOOGLE_DRIVE_SETUP.md step 3 first.")
        return 1
    from google_auth_oauthlib.flow import InstalledAppFlow
    creds = InstalledAppFlow.from_client_secrets_file(str(secret), SCOPES).run_local_server(port=0, prompt="consent")
    if not creds.refresh_token:
        print("Google did not return a refresh token. Remove the app's access at https://myaccount.google.com/permissions and retry.")
        return 1
    out = ROOT / "drive_token.json"
    out.write_text(creds.to_json(), encoding="utf-8")
    out.chmod(0o600)
    print(f"Saved {out.name} (scopes: {json.loads(creds.to_json()).get('scopes')}).")
    print("Next: gh secret set GDRIVE_TOKEN_JSON < drive_token.json   (or paste its contents in GitHub > Settings > Secrets)")
    print("Then delete drive_token.json from your computer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
