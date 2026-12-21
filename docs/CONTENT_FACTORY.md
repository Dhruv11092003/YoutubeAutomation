# Content factory (Kaggle → Google Drive → YouTube)

A zero-cost weekly batch for three channels:

| Channel | Output per week | Look | Voice |
|---|---|---|---|
| A, English Shorts | 7 × 1080×1920, 30–55 s | Blender Cycles stylised low-poly 3D, motion captions | Kokoro-82M (`am_michael`) |
| B, Hindi Shorts (ChintuKaGyaan) | 7 × 1080×1920, 35–55 s | Blender Cycles warm palette, Devanagari captions | Indic Parler-TTS (`Rohit`, fixed description and seed) |
| C, Study | 1 × 1920×1080 long-form (8–12 min) + 5 × 1080×1920 Shorts | Manim + vector architecture diagrams | Kokoro-82M (`bm_george`, calm pacing) |

```
 Saturday 02:17 UTC              Kaggle GPU session (≤ 8 h budget)               Google Drive
 GitHub Actions  ──push──►  plan → script → TTS → Blender/Manim → FFmpeg ──►  ContentFactory/weeks/<W>/...
 (≈1 min)                   checkpoint after every stage ───────────────────►  ContentFactory/state/<W>/progress.json
 Sunday 02:17 UTC: same push = resume run (skips finished items, exits at once if none are left)

 Every day 05:47 UTC        GitHub Actions (≈2–3 min): read weekly_manifest.json → download due MP4s
                            → YouTube Data API v3 upload (scheduled public release at publish_at) → write status back
```

**Fully automatic, on by default.** Both workflows run unless the repository variable `FACTORY_ENABLED` is `false`. The weekly trigger also starts when factory code or config is merged to `main`. The publisher writes `data/factory_schedule.json`; the older *Daily Short* pipeline reads it, counts the factory's Shorts as that day's Shorts and never takes their times. When the factory has a video for a day, Daily Short makes one Hindi Short at 17:00 IST and no English Short. When the factory has nothing (a failed render or an empty week), Daily Short makes its usual Shorts, so the channels never go quiet.

Every video passes an automatic gate before it reaches Drive: the script needs a retention score ≥ 7, a fact-check pass and a safety check; the render must have the exact size, fps, codecs and length, and must not be black, frozen or silent. A video that fails is never uploaded.

---

## 1. Folder structure

```
config/
  factory.yaml                  global: Drive root, Kaggle kernel, time budget, LLM waterfall, quality bar, audio, publisher quota
  channels/english.yaml         schedule (America/New_York), topic seeds, 5-beat rules, Kokoro voice, Blender template/palette, captions, YouTube metadata + AI disclosure
  channels/hindi.yaml           schedule (Asia/Kolkata), Hindi beat rules, Indic Parler voice prompt (+ IndicF5 benchmark toggle), captions (Noto Sans Devanagari)
  channels/study.yaml           long + short specs, study flow, Kokoro instructor voice, Manim theme
  curriculum/study.yaml         ordered topics per track (system design, DSA, ML) with prerequisites and 4–5 Shorts each
kaggle_pipeline/                everything that runs on Kaggle (heavy imports are lazy, so it imports on a CPU runner)
  runner.py                     orchestrator, --dry-run, checkpoints, time guard
  script_engine.py              prompts, JSON schema check, safety, fact-check pass, retention scoring, revise loop, topic + curriculum planning
  llm.py                        free waterfall: Claude CLI (optional) → Gemini → Groq → OpenRouter :free → Cerebras; gpt-oss blocked
  tts_engine.py                 Kokoro / Indic Parler-TTS / IndicF5, -14 LUFS, faster-whisper word timing mapped onto script words
  hindi_tts_worker.py           Indic TTS in its own venv (/tmp/venv_indic) so transformers pins don't clash
  blender_renderer.py           official Blender tarball → /tmp, shot plan from narration timing, render, encode
  blender_scene_builder.py      runs inside Blender: procedural low-poly scene or your .blend template, camera moves, Cycles GPU
  manim_renderer.py             one clip per segment, sized to the narration, parallel CPU renders
  manim_scenes/topic_scene.py   SegmentScene: title, diagram, token_bucket, bars, bullets, compare, code, array, plot; landscape + re-flowed portrait
  compositor.py                 FFmpeg: captions (ASS/libass/HarfBuzz), side-chain ducked BGM, SFX hits, loudnorm, output checks, thumbnails
  captions.py  audio_fx.py      karaoke ASS builder; licence-free procedural music and SFX
  drive_sync.py  oauth.py       Drive REST (resumable uploads) + Google OAuth over requests; LocalDrive for dry runs
  manifest.py  checkpoint.py    schedule → exact publish_at, manifest merge/validate/due; per-stage progress + time guard
  schemas.py  secret_store.py   JSON schemas + validator; secrets from Kaggle Secrets → env → private dataset file
  setup_env.py                  Kaggle-only installs (pip + espeak-ng/pango via apt; never Blender)
  fixtures/                     offline scripts used by --dry-run and tests (incl. the Rate Limiter sample lesson)
kaggle_kernel/
  build_kernel.py               bundles kaggle_pipeline + config into one script kernel (base64 zip); stages the opt-in secrets dataset
  kernel-metadata.json          reference metadata (the build writes the real one with your username)
publisher/youtube_publisher.py  daily uploader (GitHub Actions)
tools/factory_mint_token.py     run on your computer: mint Drive / YouTube refresh tokens
.github/workflows/weekly_kaggle_trigger.yml     Sat + Sun push of the kernel (≈1 min)
.github/workflows/daily_youtube_publisher.yml   daily upload (≈2–3 min)
tests/test_factory.py           30 offline tests (schedule, schemas, captions, plans, manifest, resume, publisher, kernel)
```

## 2. Dependency matrix

| Component | Runs on | Packages | Licence | Installed by |
|---|---|---|---|---|
| Orchestrator, schemas, manifest, Drive, OAuth | Kaggle + GitHub | `requests`, `PyYAML` (+ `numpy`) | Apache-2.0 / MIT / BSD | pre-installed on Kaggle; `pip` in workflows |
| Scripts | Kaggle | HTTP to Gemini / Groq / OpenRouter / Cerebras free tiers; optional `@anthropic-ai/claude-code` CLI | provider terms | none (HTTP); npm only if `CLAUDE_CODE_OAUTH_TOKEN` is set |
| English + Study voice | Kaggle GPU | `kokoro>=0.9.4`, `misaki[en]`, `espeak-ng` | Apache-2.0 | `setup_env.py` (pip, apt) |
| Hindi voice | Kaggle GPU | `parler-tts` (git), `ai4bharat/indic-parler-tts` weights | Apache-2.0 (check the model card; access may be gated → `HF_TOKEN`) | separate venv `/tmp/venv_indic` |
| Hindi benchmark (optional) | Kaggle GPU | `ai4bharat/IndicF5` (`trust_remote_code`) | MIT (commercial use not confirmed on HF; benchmark only) | same venv |
| Word timing | Kaggle GPU (CPU int8 fallback) | `faster-whisper` (`small`) | MIT | pip |
| Loudness | Kaggle | `pyloudnorm` (+ FFmpeg `loudnorm`) | MIT | pip |
| 3D | Kaggle GPU (OptiX/CUDA) | Blender 4.2.3 LTS official tarball | GPL (your renders are yours) | download to `/tmp`, **no apt** |
| 2D / diagrams | Kaggle CPU | `manim` 0.19+ (Cairo, Pango), no LaTeX | MIT | pip + `libpango1.0-dev` via apt |
| Compositing | Kaggle | FFmpeg with libass/HarfBuzz, Pillow | LGPL/GPL, HPND | pre-installed |
| Fonts | Kaggle | Anton, Noto Sans Devanagari, Inter | OFL | downloaded from raw.githubusercontent.com |
| Music / SFX | Kaggle | numpy synthesis | none (generated) | none |
| Publisher | GitHub Actions | `requests`, `PyYAML` | — | pip (seconds) |

Explicitly **not** used: XTTS-v2 and Meta MMS-TTS (non-commercial licences; `tts_engine` refuses them) and gpt-oss for scripts.

Nothing heavy is installed on your computer. Locally you only need Python, `PyYAML`, `numpy`, `Pillow` and FFmpeg for `--dry-run`, plus `google-auth-oauthlib` once, to mint tokens.

## 3. Setup checklist

### 3.1 Google Cloud (one project, free)
1. Enable **Google Drive API** and **YouTube Data API v3**.
2. Set the OAuth consent screen to **External**, add yourself as a test user, then click **Publish app → In production**. Refresh tokens from an app left in *Testing* expire after 7 days. An unverified app shows a warning screen, which is fine for your own channels.
3. Create credentials: **OAuth client ID → Desktop app**. Download the JSON outside the repo (for example `~/Downloads/client_secret.json`).

### 3.2 Mint tokens (on your computer)
```bash
pip install google-auth-oauthlib
```
```bash
python tools/factory_mint_token.py --client-secret ~/Downloads/client_secret.json --kind drive --out ~/drive_token.json
```
```bash
python tools/factory_mint_token.py --client-secret ~/Downloads/client_secret.json --kind youtube --out ~/yt_study_token.json
```
Run the YouTube command once per channel and pick that channel in the browser. You can keep the existing `YOUTUBE_UPLOAD_TOKEN_JSON_US` / `_HI` secrets for the English and Hindi channels, since the publisher reads the same authorized-user JSON.

### 3.3 Kaggle
1. Verify your phone number: Kaggle requires it for GPU and internet in notebooks.
2. Go to **Settings → API → Create New Token**. The downloaded `kaggle.json` holds `username` and `key`.
3. **Kaggle Secrets.** First run the *Weekly Kaggle trigger* once by hand (Actions → Run workflow), so the kernel exists. Then open `kaggle.com/code/<you>/content-factory-weekly` → **Edit → Add-ons → Secrets**, add each secret and tick it for this notebook:

| Kaggle secret | Needed | Value |
|---|---|---|
| `GOOGLE_DRIVE_TOKEN` | **required** | contents of `drive_token.json` |
| `GEMINI_API_KEY` | recommended | Google AI Studio key |
| `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `CEREBRAS_API_KEY` | optional fallbacks | free-tier keys |
| `HF_TOKEN` | if Indic Parler-TTS is gated | Hugging Face read token, after accepting the model terms |
| `CLAUDE_CODE_OAUTH_TOKEN` | optional | first script writer when present |

> Secrets attached in the Kaggle editor are reported **not** to carry over to versions pushed with `kaggle kernels push` ([kaggle-cli #582](https://github.com/Kaggle/kaggle-cli/issues/582)). This is now the default: the trigger uploads them each run as a **private** Kaggle dataset (`content-factory-secrets`, old versions deleted) attached only to this private kernel. Trade-off: the values then also live in your private Kaggle storage. Never make that dataset public.

### 3.4 GitHub (Settings → Secrets and variables → Actions)

| Secret | Used by | Notes |
|---|---|---|
| `KAGGLE_USERNAME`, `KAGGLE_KEY` | weekly trigger | from `kaggle.json` |
| `GDRIVE_TOKEN_JSON` (or `GOOGLE_DRIVE_TOKEN`) | publisher + Kaggle (via the secrets dataset) | the existing Drive token is reused; both sides use the same token, so both see the factory's files |
| `YOUTUBE_UPLOAD_TOKEN_JSON_US` / `_HI` / `_STUDY` | publisher | authorized-user JSON per channel (`_US` and `_HI` already exist) |
| `YOUTUBE_CLIENT_SECRET` + `YOUTUBE_REFRESH_TOKEN_EN` / `_HI` / `_STUDY` | publisher | alternative: the client JSON plus bare refresh tokens |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `CEREBRAS_API_KEY`, `HF_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` | Kaggle, via the secrets dataset | mirrored into the private Kaggle dataset each run |

| Variable | Value |
|---|---|
| `FACTORY_ENABLED` | optional: `false` stops both factory workflows (on when unset) |
| `FACTORY_SECRETS_DATASET` | optional: `false` uses Kaggle notebook secrets instead of the private dataset (dataset when unset) |

### 3.5 Go-live sequence
Nothing to do by hand once `KAGGLE_USERNAME` and `KAGGLE_KEY` exist (and the Kaggle account is phone-verified):
1. Merging factory changes to `main` starts a Kaggle batch for next Monday–Sunday. Saturday and Sunday runs finish anything left.
2. Each day at 05:47 UTC the publisher schedules the next 48 h of Shorts on YouTube (English and Hindi have `use_publish_at: true`). A slot that has already passed is published straight away instead of being left private.
3. The Study channel's videos wait on Drive until `YOUTUBE_UPLOAD_TOKEN_JSON_STUDY` exists; nothing else is affected.
4. To review videos before they go out, set `use_publish_at: false` in a channel YAML: uploads then stay private.

## 4. Dry run (no GPU, no LLM, no uploads)

```bash
python -m kaggle_pipeline.runner --dry-run
```
This checks the configs, the curriculum and licence rules, writes all 20 scripts from fixtures, validates every script against the JSON schema, scores retention, synthesises placeholder narration of the right length and checks each item's duration bounds. It also builds every Blender shot plan and Manim job, then writes `factory_out/drive/weeks/<W>/weekly_manifest.json` with exact `publish_at` times and validates it. It prints the estimated GPU hours for the week.

```bash
python -m kaggle_pipeline.runner --dry-run --preview --limit 3
```
This also runs the real FFmpeg graph (captions, ducking, SFX, loudness) on tiny placeholder visuals.

```bash
python -m kaggle_pipeline.runner --dry-run --llm --channels english --limit 1
```
This writes the script with your real LLM keys.

```bash
python -m publisher.youtube_publisher --dry-run --local-drive factory_out/drive --now 2027-01-11T23:30:00Z
```
This shows what the publisher would upload at that moment.

## 5. Sample templates
* **Blender:** `blender_scene_builder.py` builds a stylised low-poly world when `blender.template` is empty: faceted terrain and plinth, low-poly trees and rocks, a gradient sky, sun and rim light, and floating motes. It adds 20 hero props (orb, crystal, planet, droplet, gear, bulb, rocket, heart, magnet, bee, house…), an English-only 3D label, and a camera move per beat (`dolly_in`, `orbit`, `crane_up`, `whip_pan`, `push_low`). The last shot returns to the first shot's pose so the Short loops. To use your own art, save a `.blend` with objects named `Camera`, `Target`, `Sun`, `Rim` and `Hero_<kind>`, and point `blender.template` at it.
* **Manim:** `fixtures/study_rate_limiter_long.json` is a full 16-segment Rate Limiter lesson (outage → fixed window → boundary burst → token bucket → gateway → Redis → 429 → trade-offs). The same JSON renders the 16:9 lesson. `study_rate_limiter_short.json` renders the 9:16 Short: diagrams re-flow top-to-bottom with larger type, nothing is cropped.

## 6. GPU budget (estimate, refined from run logs)

| Item | Estimate on a T4 |
|---|---|
| English/Hindi Short: ≈675 frames at 0.6 scale, 16 samples, frame_step 2 + interpolation | ≈ 10–12 min each → 14 × ≈ 2.7 h |
| Hindi TTS (Indic Parler, per sentence) | ≈ 2 min per Short |
| Study long-form (Manim CPU, 3 workers) | ≈ 10 min |
| Study Shorts | ≈ 1.5 min each |
| **Week total** | **≈ 4 h** of a ≈ 30 h weekly GPU quota |

The runner logs real seconds per frame. Lower `render_scale`, `samples`, or raise `frame_step` in the channel YAML to go faster. Set `frame_step: 1` for smoother motion when budget allows. If a session hits the 8 h budget, the Sunday run finishes the rest.

## 7. Study channel progression
Tracks rotate weekly: system design → DSA → ML. Within a track, topics go from foundations to building blocks to case studies, and prerequisites are always released earlier. Each long-form is the week's anchor; its 4–5 Shorts cut sub-concepts that point back to it. Released topics are recorded in `ContentFactory/state/history.json`, so edits to the curriculum never repeat a topic. 30 topics cover about 30 weeks before a track repeats.

## 8. Operations
* **Logs:** the Kaggle kernel log, plus `ContentFactory/state/<W>/run_*.log` and `summary.json` on Drive.
* **A failed item:** it is retried on the next run (up to 3 failures). Fix and re-push with the trigger's `runner_args`, for example `--setup --channels hindi`.
* **Replan a week:** use `--replan`. Topics are re-picked; finished uploads are kept.
* **Publisher states:** `rendered → uploading → scheduled | uploaded`, or `failed` (retried up to 3 attempts). A run that dies mid-upload is recovered the next day by matching the title in the channel's uploads.
* **A channel not connected yet** (for example Study before its YouTube token exists): the publisher skips that channel's videos and leaves them waiting on Drive. The other channels still upload, and no retry attempts are used up.
* **Quota:** `videos.insert` costs 1,600 of 10,000 daily units, so at most 6 uploads a run, and the run stops early when the budget would be crossed.
* **GitHub minutes:** about 3 min a day plus 2 a week, around 100 a month.

## 9. Safety and monetisation
* AI disclosure: every upload sets `status.containsSyntheticMedia: true` (per-channel `ai_disclosure`).
* No medical, financial, legal or political advice. `quality.banned_topics` rejects scripts, and the fact-check pass flags shaky claims before any render.
* Music and SFX are synthesised, fonts are OFL and voices are Apache-2.0, so there is no Content ID exposure.
* `made_for_kids: false` is declared explicitly.
