# Google Drive delivery setup

Your existing `GDRIVE_TOKEN_JSON` secret is reused if it is valid. Run the Drive check first; only redo these steps if
it fails.

```bash
python tools/check_setup.py drive
```

## Why tokens sometimes "expire every week"
If the Google Cloud **OAuth consent screen** is in **Testing** mode, Google expires refresh tokens after **7 days**.
The fix is to **publish** the app. The `drive.file` scope we use is *non-sensitive*, so publishing does **not** require
Google verification; you may see an "unverified app" warning only for scopes we don't use.

## Steps (about 10 minutes, once)
1. https://console.cloud.google.com -> create or select a project (no billing account needed).
2. **APIs & Services -> Library** -> enable **Google Drive API**.
3. **OAuth consent screen** -> User type *External* -> app name "Hidden Mind Delivery" -> your email -> Save.
   On **Scopes**, add `.../auth/drive.file`. Then **Publish app** -> Confirm (status becomes *In production*).
4. **Credentials -> Create credentials -> OAuth client ID -> Desktop app** -> **Download JSON** -> save it on your
   computer as `config/client_secret.json` inside the repository folder (it is git-ignored).
5. On your computer, in the repository folder:
   ```bash
   pip install -r requirements.txt
   ```
   ```bash
   python tools/get_drive_token.py
   ```
   A browser opens. Sign in with the Google account whose Drive should receive the videos and allow access.
6. Save the token as a GitHub secret (replace the old one), then delete the local file:
   ```bash
   gh secret set GDRIVE_TOKEN_JSON < drive_token.json
   ```
   ```bash
   rm drive_token.json
   ```
   (No `gh`? GitHub -> repository -> Settings -> Secrets and variables -> Actions -> `GDRIVE_TOKEN_JSON` -> Update ->
   paste the whole file content.)
7. Test: `python tools/check_setup.py drive` (locally, with the token in `.env`) or run the **CI** workflow.

## What appears in your Drive
```
HiddenMind/
  ready_to_upload/HM-20261115-01/   video .mp4, upload.txt, script, storyboard, references, asset manifest,
                                    quality report, monetization review, captions .srt, thumbnail
  needs_review/HM-.../              same package + "WHY THIS NEEDS REVIEW" in upload.txt
  failed_generations/HM-.../        failure.json (what broke; the run can be resumed)
  scripts/ storyboards/ research_sources/ audio/ thumbnails/ assets_manifest/   one file per video, for browsing
  archive/                          move uploaded video folders here
```
File names always start with the production ID (`HM-YYYYMMDD-NN`), so everything about one video sorts together.
