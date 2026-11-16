# API keys and authorisations — step by step

Never paste a key into a chat, an issue, a commit or a screenshot. Keys go **only** into GitHub Secrets (for the daily
workflow) and, if you run locally, into a `.env` file on your own computer (git-ignored).
Secret names below are exact — copy them character for character. How to add a secret: [GITHUB_SECRETS.md](GITHUB_SECRETS.md).

| # | Secret | Required? | Used for |
|---|---|---|---|
| 1 | `GEMINI_API_KEY` | Required (you already have it) | topics, scripts, fact-check reasoning, storyboards, editor review, footage vision check |
| 2 | `PEXELS_API_KEY` | Recommended (if Pexels issues you a key) | cinematic stock footage |
| 3 | `GDRIVE_TOKEN_JSON` | Required (you already have it — re-create only if Drive uploads fail) | delivery to Google Drive |
| 4 | `OPENALEX_API_KEY` | Strongly recommended (free, 1 minute) | research search with abstracts and citation counts |
| 5 | `YOUTUBE_TOKEN_JSON` + `YOUTUBE_CLIENT_SECRET_JSON` | Required for analytics (after your first upload) | read-only performance data |
| 6 | `PIXABAY_API_KEY` | Recommended if you have no Pexels key | stock footage |
| 7 | `SEMANTIC_SCHOLAR_API_KEY` | Optional | extra research coverage |
| 8 | `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN` | **Required for the new video style** (free) | the AI illustrations in every scene |
| 9 | `YOUTUBE_UPLOAD_TOKEN_JSON` | Optional (recommended) | puts each finished Short on your channel as **Private** for review |
| — | Variable `GEMINI_MODEL` | Optional | pin a model (otherwise chosen automatically) |

## 1. Gemini — `GEMINI_API_KEY`
* Website: https://aistudio.google.com/apikey -> sign in with Google -> **Create API key** -> pick/create a project.
* Permissions: none to choose. Free tier only; do **not** attach a billing account (that would be a paid service).
* Free tier: per-model limits at https://aistudio.google.com/rate-limit. The system picks the best available free
  model automatically and falls back when one is exhausted.
* Test: `python tools/check_setup.py gemini` -> `PASS gemini models: [...]`.

## 2. Pexels — `PEXELS_API_KEY` (optional while Pexels has paused new keys)
* Website: https://www.pexels.com/api/ -> **Get started** -> describe the project -> copy the key.
* Pexels has at times **paused new API keys and limit increases**. If yours is paused, skip it and use
  **Pixabay** (section 6) instead. The pipeline works without Pexels: it uses Pixabay footage, public-domain
  Wikimedia images and, for every scene where no relevant footage exists, an original animated graphic. It never
  uses random filler footage.
* Free tier: 200 requests/hour, 20,000/month. No card.
* Test: `python tools/check_setup.py pexels`.

## 3. Google Drive — `GDRIVE_TOKEN_JSON`
Full walkthrough: [GOOGLE_DRIVE_SETUP.md](GOOGLE_DRIVE_SETUP.md). Scope is `drive.file` (the app only sees files it
created). Test: `python tools/check_setup.py drive` -> creates/finds the `HiddenMind/` folder tree.

## 4. OpenAlex — `OPENALEX_API_KEY` (recommended)
* Website: https://openalex.org -> sign up (free) -> https://openalex.org/settings/api -> copy key.
* Why: since Feb 2026 keyless requests share a tiny per-IP daily budget; GitHub's shared runners exhaust it.
* Test: `python tools/check_setup.py research`.

## 5. YouTube Analytics (read-only) — `YOUTUBE_TOKEN_JSON`, `YOUTUBE_CLIENT_SECRET_JSON`
Needed once you have uploaded videos. Uses the same Google Cloud project as Drive.
1. https://console.cloud.google.com -> select your project -> **APIs & Services -> Library** -> enable
   **YouTube Data API v3** and **YouTube Analytics API**.
2. **APIs & Services -> OAuth consent screen**: if it says *Testing*, add your Google account (the one that owns
   @WatchHiddenMind) as a test user — or better, click **Publish app** (see the 7-day note in GOOGLE_DRIVE_SETUP.md).
3. **Credentials -> Create credentials -> OAuth client ID -> Desktop app** -> download JSON -> save as
   `config/client_secret.json` on your computer (git-ignored).
4. On your computer: `pip install -r requirements.txt` then `python hiddenmind.py auth`. A browser opens; choose the
   **brand account / channel @WatchHiddenMind**; approve the read-only permissions:
   `yt-analytics.readonly` and `youtube.readonly` (and `yt-analytics-monetary.readonly` only if you set
   `"monetization_enabled": true` in `config/learning_config.json` after joining YPP).
5. Store secrets: `gh secret set YOUTUBE_TOKEN_JSON < config/youtube_token.json` and
   `gh secret set YOUTUBE_CLIENT_SECRET_JSON < config/client_secret.json`.
6. Test: `python tools/check_setup.py youtube` -> shows your channel title.
This token is read-only: it can never upload, edit or delete videos. Private uploads use a separate upload-only token (section 9).

## 6. Pixabay — `PIXABAY_API_KEY` (use this if Pexels is paused)
1. Create a free account at https://pixabay.com/accounts/register/ (or sign in).
2. Open https://pixabay.com/api/docs/ while signed in. In the "Parameters" table, the `key` row shows **your key**
   in green. Copy it.
3. Add it as the GitHub secret `PIXABAY_API_KEY`. Test: `python tools/check_setup.py pixabay`.

## 7. Semantic Scholar (optional) — `SEMANTIC_SCHOLAR_API_KEY`
https://www.semanticscholar.org/product/api#api-key-form -> request a free key.

## Run every integration test
```bash
python tools/check_setup.py
```
`PASS` = real call succeeded. `SKIPPED` = secret not configured. `FAIL` = configured but not working (the line says why).

## 8. Cloudflare Workers AI — `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`
This generates the full-screen illustration for every scene with the FLUX image model. The free daily allowance
covers roughly 100+ pictures (about 10 videos' worth). No card is needed.
1. Sign up at https://dash.cloudflare.com/sign-up and verify your email.
2. **Account ID:** in the dashboard's left menu open **AI → Workers AI** (or any account page). The Account ID is
   shown on the right side of the page, or in the address bar: `dash.cloudflare.com/<ACCOUNT_ID>/...`. Copy it.
3. **API token:** click your profile icon (top right) → **My Profile** → **API Tokens** → **Create Token**.
   Find the **Workers AI** template → **Use template** → **Continue to summary** → **Create Token**. Copy the token
   (it is shown once).
4. Add two GitHub secrets: `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`.
Without these, the pipeline falls back to free community services (Pollinations, AI Horde), which are slow and
often refuse requests, so videos may use fewer illustrations.


## 9. Private uploads to your channel — `YOUTUBE_UPLOAD_TOKEN_JSON`
Each finished Short is uploaded to @WatchHiddenMind as **Private** (nobody can see it). You watch it in YouTube Studio
and switch it to Public or schedule it yourself. The code can only ever set "private", cannot edit or delete existing
videos, and refuses a token with broader permissions than upload. Videos that fail fact-checking or technical checks are
not uploaded (they stay in Drive). Turn it off any time with `"upload_private": false` in `channel.json`.

Uses the same Google Cloud project and the same "playground" web client you made for Drive (GOOGLE_DRIVE_SETUP.md, 4A.1).
1. Open https://developers.google.com/oauthplayground. Click the gear (top right): tick **Use your own OAuth
   credentials** and paste the playground **Client ID** and **Client secret** (Google Auth Platform -> Clients ->
   playground; if you no longer have the secret, add a new secret there).
2. In **Input your own scopes** on the left, paste exactly this one scope and nothing else:
   `https://www.googleapis.com/auth/youtube.upload` -> **Authorize APIs**.
3. Sign in with the Google account that owns the channel. **If you are asked to choose an account or a channel, pick
   The Hidden Mind (@WatchHiddenMind)**, not your personal name. "Google hasn't verified this app" -> **Advanced** ->
   **Go to ... (unsafe)** (it is your own app) -> **Continue**.
4. Click **Exchange authorization code for tokens** and copy the **Refresh token** (starts with `1//`).
5. In a text editor, fill in this one line (no spaces added, keep the quotes):
   `{"type": "authorized_user", "client_id": "PASTE_CLIENT_ID", "client_secret": "PASTE_CLIENT_SECRET", "refresh_token": "PASTE_REFRESH_TOKEN", "token_uri": "https://oauth2.googleapis.com/token", "scopes": ["https://www.googleapis.com/auth/youtube.upload"]}`
6. GitHub -> repository **Settings -> Secrets and variables -> Actions -> New repository secret**. Name
   `YOUTUBE_UPLOAD_TOKEN_JSON`, paste the line, **Add secret**. Delete the text file.
Test: the next run's log shows `uploaded to YouTube as PRIVATE: https://studio.youtube.com/video/.../edit`.

## 10. Backup AI models (free) — `GROQ_API_KEY`, `CEREBRAS_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`
Gemini stays first (best quality, and it can watch videos for market research). When Gemini's free daily quota runs
out or it is overloaded, the system moves on to these, in this order, then to Cloudflare Workers AI (uses the
Cloudflare keys you already added, no new key). Each is optional and free. Groq and OpenRouter need no card; Cerebras and Mistral may ask for one, so skip them
(never add a card). Groq + OpenRouter is plenty.
| Provider | Get a key | Notes |
|---|---|---|
| **Groq** (recommended) | https://console.groq.com/keys -> sign in -> **Create API Key** | very fast; open models (GPT-OSS 120B, Llama 3.3 70B) |
| Cerebras (skip if it asks for a card) | https://cloud.cerebras.ai -> sign in -> **API Keys** -> create | large free daily token allowance |
| Mistral (skip if it asks for a card) | https://console.mistral.ai -> choose the free **Experiment** plan (phone check) -> **API Keys** | |
| OpenRouter | https://openrouter.ai/keys -> **Create Key**. Do not add credits | only `:free` models are used (about 50 requests/day) |
Add each as a GitHub secret with the exact name above. Test: the next run's "Check image service" step prints
`PASS llm:groq ...` for every configured provider.
