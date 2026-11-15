# Google Drive setup — complete walkthrough

**You can skip this for now.** Until Drive is connected, every Daily Short run attaches the finished video package to the
run. To get it: GitHub → **Actions** → click the run → scroll to **Artifacts** → download **hidden-mind-videos-…** (a
zip). It is kept for 5 days.

## What you are building, and why it takes several steps

GitHub's servers need permission to put files in your Google Drive. Google grants that permission to an "app", so you
create a tiny private app in Google Cloud. You then sign in once to approve it, which produces a long-lived key called a
**refresh token**. GitHub stores that key as the secret `GDRIVE_TOKEN_JSON`.

The app gets only the `drive.file` permission. It can see and change **only the files it created itself**, never the
rest of your Drive.

The whole thing is 4 parts and about 15 minutes. Use a computer browser, not a phone.

---

## Part 1 — Create a Google Cloud project (2 minutes)

1. Go to https://console.cloud.google.com and sign in with the Google account whose Drive should receive the videos.
2. Accept the terms if asked. **Do not** start a free trial or add a billing account. None of this needs one.
3. At the top left, next to "Google Cloud", click the project picker → **New project**.
4. Name it `Hidden Mind`, leave Organization as "No organization", and click **Create**.
5. When it finishes, make sure `Hidden Mind` is shown in the project picker at the top.

## Part 2 — Turn on the Drive API (1 minute)

1. In the search bar at the top, type **Google Drive API** and open it (it's in the Marketplace/API Library).
2. Click **Enable**.

## Part 3 — Set up the app's sign-in screen

Google renamed this area. It is now called **Google Auth Platform**; older guides call it "OAuth consent screen".

1. Search for **Google Auth Platform** at the top, or open https://console.cloud.google.com/auth/overview.
2. If you see **Get started**, click it:
   - **App information:** App name `Hidden Mind Delivery`; User support email: your email. Click **Next**.
   - **Audience:** **External**. Click **Next**.
   - **Contact information:** your email. Click **Next**.
   - Tick the agreement, click **Continue**, then **Create**.
3. In the left menu, click **Data access** → **Add or remove scopes**. In the filter box type `drive.file` and tick the
   row `.../auth/drive.file` ("See, edit, create, and delete only the specific Google Drive files you use with this
   app"). Click **Update**, then **Save** at the bottom.
   - Add **nothing else**. Other Drive scopes are "restricted" and would force a Google review.
4. **Branding:** leave the logo, home page, privacy policy and authorized domains **empty**. Uploading a logo or adding
   domains makes Google require verification.

### Part 3b — Publish the app (so the key doesn't expire every 7 days)

1. In the left menu, click **Audience**.
2. Under **Publishing status** it says **Testing**. Click **Publish app**, then **Confirm**.
3. It should now say **In production**. With only the `drive.file` permission, Google does not review the app; you may
   see a note that verification is "not required".

**If you can't publish**, here are the usual causes and fixes:

| What you see | Cause | Fix |
|---|---|---|
| No "Publish app" button | You're on the old page or not the project owner | Use https://console.cloud.google.com/auth/audience with the `Hidden Mind` project selected |
| "Your app requires verification" / "Prepare for verification" | A logo, home page, privacy link or authorized domain is filled in, or a scope other than `drive.file` was added | Remove the logo and links in **Branding**; in **Data access** keep only `drive.file`; try again |
| User type is "Internal" and can't change | The account belongs to a company or school Google Workspace | Use a personal @gmail.com account, or ask the workspace admin |
| Anything else | — | **Stay in Testing** (see below). It works; the key just needs renewing weekly. |

**Staying in Testing is allowed.** On the **Audience** page, under **Test users**, click **Add users** and add your own
Gmail address. Everything works, but Google expires the key after **7 days**. When that happens, the run fails with
"token refresh failed" (the video is still kept as a download). Redo Part 4, which takes about 2 minutes.

## Part 4 — Get the key (pick ONE way)

### Way A — in the browser, nothing to install (recommended)

**4A.1 Create the app's client:**
1. Google Auth Platform → **Clients** → **Create client**.
2. **Application type:** **Web application**. **Name:** `playground`.
3. Under **Authorized redirect URIs**, click **Add URI** and paste exactly `https://developers.google.com/oauthplayground`
4. Click **Create**. A box shows a **Client ID** and **Client secret**. Keep this tab open; you need both in a minute.
   You can also find them again later under **Clients**.

**4A.2 Sign in with Google's OAuth Playground:**
1. Open https://developers.google.com/oauthplayground in a new tab.
2. Click the ⚙️ gear (top right) → tick **Use your own OAuth credentials** → paste your **Client ID** and
   **Client secret** → close the panel.
3. On the left, in the box **Input your own scopes**, paste `https://www.googleapis.com/auth/drive.file`, then click
   **Authorize APIs**.
4. Choose your Google account. If you see "Google hasn't verified this app", that's your own app: click **Advanced** →
   **Go to Hidden Mind Delivery (unsafe)** → **Continue**.
5. Back in the Playground, Step 2 opens. Click **Exchange authorization code for tokens**.
6. A **Refresh token** appears (starts with `1//`). Copy it.

**4A.3 Build the secret value.** Paste this into a plain text editor (Notepad or TextEdit), replace the three
placeholders, and keep it on **one line**:

```json
{"type": "authorized_user", "client_id": "PASTE_CLIENT_ID", "client_secret": "PASTE_CLIENT_SECRET", "refresh_token": "PASTE_REFRESH_TOKEN", "token_uri": "https://oauth2.googleapis.com/token", "scopes": ["https://www.googleapis.com/auth/drive.file"]}
```

### Way B — with Python on your computer

Use this if you prefer, or if Way A doesn't work.

1. Google Auth Platform → **Clients** → **Create client** → type **Desktop app** → **Create** → **Download JSON**.
2. In a terminal:
   ```bash
   git clone https://github.com/Dhruv11092003/YoutubeAutomation.git
   ```
   ```bash
   cd YoutubeAutomation
   ```
   ```bash
   pip install -r requirements.txt
   ```
3. Move the downloaded file into the `config` folder and rename it to `client_secret.json`.
4. Run:
   ```bash
   python tools/get_drive_token.py
   ```
   A browser opens: sign in and allow access. It creates `drive_token.json`. Open it; its whole content is the secret
   value.

## Part 5 — Put the key in GitHub (1 minute)

1. Go to https://github.com/Dhruv11092003/YoutubeAutomation/settings/secrets/actions
2. **New repository secret** (or click `GDRIVE_TOKEN_JSON` → **Update** if it already exists).
3. **Name:** `GDRIVE_TOKEN_JSON`. **Secret:** paste the whole one-line JSON. Click **Add secret**.
4. Delete the text file / `drive_token.json` from your computer, and close the Playground tab.

Never paste this JSON into a chat or an issue: anyone holding it can write files into your Drive. If it ever leaks,
go to https://myaccount.google.com/permissions → **Hidden Mind Delivery** → **Remove access**, then redo Part 4.

## Part 6 — Test it

GitHub → **Actions** → **Daily Short** → **Run workflow** (the defaults are fine) → **Run workflow**.

When it finishes (about 10–15 minutes), your Drive has a `HiddenMind` folder:

```
HiddenMind/
  ready_to_upload/HM-20261115-01/   video .mp4, upload.txt, script, storyboard, references, asset manifest,
                                    quality report, monetization review, captions .srt, thumbnail
  needs_review/HM-.../              same package; the reasons are at the bottom of upload.txt
  failed_generations/HM-.../        what went wrong (the run can be resumed)
  scripts/ storyboards/ research_sources/ audio/ thumbnails/ assets_manifest/   one file per video, for browsing
  archive/                          move uploaded video folders here
```

If the run log says **"Drive token refresh failed"**, check these:
- The JSON was pasted completely and on one line.
- The refresh token came from Step 5 of Way A, not the "access token".
- The app is published. If it's in Testing, the token is older than 7 days, so redo Part 4.
