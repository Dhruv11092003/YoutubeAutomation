# Content factory (Kaggle → Google Drive → YouTube)

A zero-cost weekly batch for three channels. Kaggle (free T4 GPUs) does all generation, voice and rendering once a week; Google Drive stores the videos and manifests; GitHub Actions only (1) pushes the Kaggle run once a week and (2) uploads each day's videos to YouTube.

| Channel | Output per week | Look | Voice |
|---|---|---|---|
| A, English Shorts (MiloSketchTales) | 7 × 1080×1920, **28–40 s**, 30 fps | an AI picture of each line (FLUX.1 schnell) moved with 2.5D depth parallax, motion captions | Kokoro-82M (`am_michael`) |
| B, Hindi Shorts (ChintuKaGyaan) | 7 × 1080×1920, **28–40 s** | the original **Chintu stick-figure animation** (`pipeline/stickman.py`, rendered on Kaggle by `stickman_renderer.py`) on painted backgrounds, Devanagari captions (Noto Sans Devanagari, HarfBuzz) | Indic Parler-TTS (`Rohit`, fixed description and seed); IndicF5 benchmark toggle |
| C, Study | 1 × 1920×1080 long-form (4–6 min) + **4** × 1080×1920 Shorts (**30–38 s**) | real objects on accurate 3D models (Blender Cycles on GitHub runners, §10); Shorts framed natively in 9:16 | Kokoro-82M (`bm_george`, calm, pauses before reveals) |

```
 Saturday 02:17 UTC               Kaggle GPU session (T4 x2, <= 9 h budget)                  Google Drive
 GitHub Actions ──push──►  plan → Kimi K3 script → retention_guard → scene director →  ContentFactory/weeks/<W>/...
 (≈1 min, once a week)     TTS (dead air removed) → visual_router / Manim →           ContentFactory/state/<W>/progress.json
                           retention_guard (render) → FFmpeg → Drive + manifest

 Every day 05:47 UTC       GitHub Actions (≈2–3 min): weekly_manifest.json → download due MP4s
                           → YouTube Data API v3 (private + publishAt, or private/unlisted) → status written back
```

**Fully automatic, on by default.** Both workflows run unless the repository variable `FACTORY_ENABLED` is `false`. The weekly trigger also starts when factory code or config is merged to `main`. The publisher writes `data/factory_schedule.json`; the older *Daily Short* pipeline reads it and never takes the factory's slots, and fills in only when the factory has nothing for a day.

**Make a week's videos again:** start *Weekly Kaggle trigger* (action `push`) with `runner_args` `--setup --week <W> --redo english,hindi`. Every video of those channels in that week is made once more (English keeps its script and voice and gets new pictures; Hindi gets a new stick-figure script), and the new video replaces the old one in the manifest, even one already uploaded. A `publisher.hold` entry only holds videos that were not made again, so the new ones go out on their own. YouTube keeps an old upload until a person deletes it or sets it to Private in YouTube Studio; the publisher names it when the new one goes up.

**Post finished videos sooner:** run *Daily YouTube publisher* by hand with `bring_forward` set to the channels (for example `english,hindi`). Finished videos that are not on YouTube yet move to the nearest free slots of their channel (at least 30 min ahead, never later than their planned slot), and everything due in the next 48 h is uploaded with its scheduled release time. YouTube's daily quota allows about 5 uploads per day for all channels together; the rest go up on the next day's run.

Every video passes automatic gates before it reaches Drive: schema, safety and fact-check, a retention score ≥ 7, the **retention guard** (below), and output checks (exact size, fps, codecs, length; not black, frozen or silent). A video that fails is never uploaded.

---

## 1. Folder structure

```
config/
  factory.yaml                   Drive root, Kaggle kernel, GPU budget, LLM router (Claude first for scripts, then Kimi K3) + per-task routing,
                                 quality bar, plan_version, retention rules, audio, publisher quota
  channels/english.yaml          schedule (2 a day: 16:00 and 20:00 ET), seeds, 5-beat rules (28-40 s), visuals (visual_mode per beat),
                                 Kokoro voice, Blender template/palette, captions, YouTube metadata + AI disclosure
  channels/hindi.yaml            schedule (2 a day: 13:00 and 20:00 IST), Hindi beat rules, Indic Parler voice prompt, stick-figure settings, Devanagari captions
  channels/study.yaml            long (8-12 min) + short (30-38 s) specs, study flow, instructor voice, Manim theme,
                                 9:16 font scale + pacing pulse
  study_curriculum.yaml          12-week rotation: System Design → ML Foundations → DSA → AI Engineering; each week has a
                                 long_form blueprint and exactly 4 Short specs (hook, angle, CTA to the long-form)
kaggle_pipeline/                 everything that runs on Kaggle (heavy imports are lazy, so it imports on a CPU runner)
  runner.py                      orchestrator: --dry-run, --gpu-budget-minutes, checkpoints, plan versioning, heartbeat
  llm_router.py                  Kimi K3 on NVIDIA NIM → Gemini → Groq → OpenRouter :free (→ Claude CLI, Cerebras);
                                 per-task order; 40 RPM limiter; Retry-After backoff; gpt-oss blocked
  script_engine.py               prompts, JSON schema, safety, fact-check, retention score, revise loop, topic ideas
  retention_guard.py             hard Shorts rules (length, hook, hook text, loop bridge, title/description keyword,
                                 dead air, 2-3 s pacing); runs after the script and again before compositing
  study_planner.py               week → topic, long-form blueprint, 4 Shorts with CTAs; validates the curriculum
  tts_engine.py                  Kokoro / Indic Parler-TTS / IndicF5, dead-air compression, -14 LUFS, faster-whisper words
  hindi_tts_worker.py            Indic TTS in its own venv (/tmp/venv_indic) so transformers pins don't clash
  visual_router.py               per-shot visual_mode: parallax_25d (Depth Anything V2 Small fp16 + OpenCV + particles),
                                 blender_3d, ai_video_hook (LTX-Video / Wan 2.2, off by default); scene director (Kimi)
  gpu.py                         one heavy model in VRAM at a time; del + empty_cache + gc between stages; fp16 only
  blender_renderer.py            official Blender tarball → /tmp (never apt), render, per-shot encode
  blender_scene_builder.py       runs inside Blender: low-poly world or your .blend; animated shots or keyframe stills;
                                 imports TripoSR props
  prop_generator.py              optional: TripoSR image → .obj prop (--generate-prop)
  manim_renderer.py              one clip per segment, sized to the narration, parallel CPU renders
  manim_scenes/topic_scene.py    SegmentScene: title, diagram, token_bucket, bars, bullets, compare, code, array, plot;
                                 16:9 layout and an independent 9:16 layout (vertical node stacking, larger type)
  compositor.py                  FFmpeg: hook text 0-2 s, captions (ASS/libass/HarfBuzz), ducked BGM, SFX, loudnorm, checks
  captions.py  audio_fx.py       karaoke ASS + hook overlay; licence-free procedural music and SFX
  drive_sync.py  oauth.py        Drive REST (resumable uploads) + OAuth; LocalDrive for dry runs
  manifest.py  checkpoint.py     exact publish_at, manifest merge/validate; per-stage progress + time guard
  schemas.py  secret_store.py    JSON schemas (scripts, scene plans, manifest); secrets from Kaggle → env → private dataset
  setup_env.py  pyenv.py         Kaggle-only installs; Python 3.12 venv (Kaggle's image is 3.13, Kokoro needs < 3.13)
  fixtures/                      offline scripts for --dry-run and tests (Rate Limiter lesson in 16:9 and 9:16)
kaggle_kernel/build_kernel.py    bundles kaggle_pipeline + config into one script kernel; stages the private secrets dataset
publisher/youtube_publisher.py   daily uploader (GitHub Actions)
tools/factory_mint_token.py      run on your computer: mint Drive / YouTube refresh tokens
.github/workflows/weekly_kaggle_trigger.yml     once a week (Sat 02:17 UTC) + on factory changes: push the kernel (≈1 min)
.github/workflows/daily_youtube_publisher.yml   daily upload (≈2–3 min)
tests/test_factory.py            offline tests (router, guard, dead air, parallax, planner, manifest, resume, publisher, kernel)
```

## 2. Dependency matrix

| Component | Runs on | Packages / models | Licence | Installed by |
|---|---|---|---|---|
| Orchestrator, schemas, manifest, Drive, OAuth | Kaggle + GitHub | `requests`, `PyYAML`, `numpy` | Apache-2.0 / MIT / BSD | pre-installed on Kaggle; pip in workflows |
| Scripts, Blender scene params, Manim topic JSON | Kaggle | **Claude** (your subscription, through the Claude Code CLI signed in with `CLAUDE_CODE_OAUTH_TOKEN`; `llm.claude_cli` sets the model and a 200-call cap per session) writes scripts, Manim topics and topic ideas. Fallbacks: **Kimi K3** (`moonshotai/kimi-k3`) via NVIDIA NIM, Gemini, Groq, OpenRouter `:free`, Cerebras. When Claude reaches its subscription limit it is skipped for the rest of the session. The fact-check runs on a different model (Gemini first) so it checks Claude independently. | provider terms | Claude Code CLI (npm, installed on first use) |
| English + Study voice | Kaggle GPU | `kokoro>=0.9.4`, `misaki[en]`, `espeak-ng` | Apache-2.0 | `setup_env.py` (Python 3.12 venv) |
| Hindi voice | Kaggle GPU | `parler-tts` (git), `ai4bharat/indic-parler-tts` (0.9B) | Apache-2.0 (gated → `HF_TOKEN`) | separate venv `/tmp/venv_indic` |
| Hindi benchmark (optional) | Kaggle GPU | `ai4bharat/IndicF5` | MIT | same venv |
| Word timing | Kaggle GPU (fp16; CPU int8 fallback) | `faster-whisper` (`small`) | MIT | pip |
| Depth for 2.5D | Kaggle GPU (fp16) | `depth-anything/Depth-Anything-V2-Small-hf` via `transformers` | **Apache-2.0** (Base/Large are CC-BY-NC: refused by the config check) | pip (`transformers<5`) |
| 2.5D warp | Kaggle | `opencv-python-headless` (numpy fallback), Pillow | Apache-2.0 / HPND | pip |
| AI video hook (off) | Kaggle GPU (fp16 + CPU offload) | `diffusers`, `accelerate`; LTX-Video 0.9.8 **or** Wan 2.2 TI2V-5B | Wan 2.2: Apache-2.0; LTX-Video: Lightricks open-weights licence, read its terms before enabling | pip only when enabled |
| Props (optional) | Kaggle GPU | TripoSR (git clone) | MIT | `prop_generator.py` on demand |
| 3D | Kaggle GPU (OptiX/CUDA, both T4s) | Blender 4.2.3 LTS official tarball | GPL (renders are yours) | download to `/tmp`, **no apt** |
| 2D / diagrams | Kaggle CPU | `manim` 0.19+ (Cairo, Pango), no LaTeX | MIT | pip + `libpango1.0-dev` via apt |
| Compositing | Kaggle | FFmpeg with libass/HarfBuzz | LGPL/GPL | pre-installed |
| Fonts | Kaggle | Anton, Noto Sans Devanagari, Inter | OFL | downloaded at run time |
| Music / SFX | Kaggle | numpy synthesis | none (generated) | none |
| Publisher | GitHub Actions | `requests`, `PyYAML` | — | pip (seconds) |

**T4 rules.** Turing has no bf16 or FP8: every model loads in float16. Only one heavy model sits in VRAM at a time (`gpu.SLOT`); Blender runs as its own process after models are released; heavy models are released right after use (`del model; torch.cuda.empty_cache(); gc.collect()`).

**Explicitly not used:** XTTS-v2 and Meta MMS-TTS (non-commercial; `tts_engine` refuses them), SDXL-Turbo (non-commercial), Depth Anything V2 Base/Large (CC-BY-NC), gpt-oss for scripts.

Nothing heavy is installed on your computer. `--dry-run` needs only Python, `PyYAML`, `numpy`, `Pillow` and FFmpeg.

## 3. Kimi K3 rules (llm_router.py)

* Endpoint `https://integrate.api.nvidia.com/v1/chat/completions`, key `NVIDIA_API_KEY`.
* Kimi K3 always reasons, so requests **never** include `temperature`, `top_p` or `seed` (a config check fails if anyone adds them).
* Every request sets `max_completion_tokens` (16,384; doubled once to 32,768 if reasoning used up the budget).
* Free tier: 40 requests per minute. A client-side limiter spaces calls 1.5 s apart; 429/5xx answers are retried with `Retry-After` or exponential backoff (5 retries), then the next provider takes over.
* Task routing (`llm.routing`): `script`, `scene` (Blender shot ideas), `manim` (study topic JSON) start with Kimi; `fact_check` starts with Gemini so a different model checks Kimi's claims.

## 4. Retention guard

| Rule | Where | What happens |
|---|---|---|
| EN/HI Shorts 28–40 s (study Shorts 30–38 s) | after script, after TTS, before compositing | over 40 s: the writer tightens, then the longest middle beats are dropped (never below the minimum); a narration up to 8 % long is sped up and one up to 8 % short of 27 s is slowed (both pitch-preserving); pauses are squeezed again on the whole narration, with the same measure as the render check; over 42 s or under 27 s is rejected and the item re-scripted |
| No filler first line (`hello`, `welcome`, `today we'll`, `did you know`, Hindi equivalents) | after script | stripped when what is left is a real hook, else rewritten by the writer or rejected |
| `on_screen_hook_text` (≤ 6 words) | script + render | bold text burned in for 0–2 s; derived from the hook line if missing |
| `loop_bridge` | script + render | the last line must run back into the first |
| Title front-loads the keyword (≤ 60 chars, no vague "This…"); the description's first sentence contains the exact keyword | after script | description fixed automatically; title goes back to the writer |
| Dead air | TTS + render | leading/trailing silence trimmed, every pause > 0.25 s squeezed (0.4 s cap in study Shorts) |
| A visual change every 2.0–3.0 s | shot plan + render | Blender channels cut to a new shot every ≤ 3 s; Manim Shorts pulse every ~2.5 s |

## 5. Visual modes (visual_router.py)

Set per channel in `visuals:` (`default_mode`, `beat_modes`) and per shot by the scene director (Kimi) or a beat's `visual.mode`.

* **Hindi stick figures (`renderer: stickman`):** moving the factory to Kaggle only moved the compute; the Hindi channel keeps its own look. The script writer gets the channel's stick-figure vocabulary (actions, expressions, props, sets, a second character, story objects the hero interacts with, a zoom inset, reaction words, and a `place` per scene). `stickman_renderer.py` renders every beat as one scene with the same engine as before (`pipeline/stickman.py` and `story_objects.py`, shipped inside the kernel with their fonts): Chintu with his curl and orange muffler, a camera cut about every 2.3 s, scene 1 punching in with the hook text. Each place gets a painted background plate (an empty low-poly diorama with no people, the `pipeline/plates.py` style) from the picture providers below; a place without one keeps the flat cartoon set. The scenes render in parallel, one per CPU core (about 35 s for a 37 s Short on 4 cores), so no GPU or Blender is needed.
* **AI pictures (English, `visuals.keyframe_source: ai_image`):** in the same art direction as the channel's original 3D explainers (`pipeline/explainer3d.py` `STYLE_3D`). the scene director (the `scene` LLM route) writes, for every 2–3 s shot, a literal description of the picture that shows what that part of the sentence says, plus one `cast` line so recurring characters look the same. `image_gen.py` turns each into a picture with free APIs, first that works: **Cloudflare Workers AI FLUX.1 [schnell]** (Apache-2.0; free daily allowance; secrets `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`), **Hugging Face FLUX.1 [schnell]** (existing `HF_TOKEN`; small free monthly credit), **Pollinations** (no key; one picture every ~45 s). Each picture is then moved with the 2.5D parallax below. A shot whose picture fails reuses another picture of the same sentence; if a whole sentence has no picture the Short is not made (it is retried next session) rather than shown with unrelated pictures. No Blender is used, so these Shorts are also faster on CPU. `keyframe_source: blender_still` brings back the older 3D-prop template.
* **parallax_25d** (default): Blender renders one Cycles keyframe still per shot (`still_scale`, `still_samples`), Depth Anything V2 Small estimates depth in fp16, and an OpenCV depth-masked push/pull/pan/rise/drift animates it (near pixels move more), with looping alpha particles (dust, embers, fog, sparks, snow). About 15 s of GPU per still plus a few seconds of CPU per shot.
* **blender_3d**: a fully animated Cycles shot. Used for the hook and the loop by default (at most 3 per Short from the director).
* **ai_video_hook**: image-to-video from the shot's keyframe for the first ~4 s (LTX-Video 0.9.8 or Wan 2.2 5B, fp16, Euler, 22 steps, CPU offload). Off by default. Any failure (download, licence gate, OOM) falls back to parallax_25d for that shot.
* **Props**: `python -m kaggle_pipeline.prop_generator --generate-prop kettle.png --name bulb` makes `/tmp/factory_props/bulb/mesh.obj` with TripoSR; list it under `visuals.prop_meshes.bulb` and the builder uses it instead of the procedural bulb.

## 6. Setup checklist

### 6.1 Google Cloud (one project, free)
1. Enable **Google Drive API** and **YouTube Data API v3**.
2. OAuth consent screen: **External**, add yourself as a test user, then **Publish app → In production** (tokens from an app in *Testing* expire after 7 days).
3. Credentials: **OAuth client ID → Desktop app**. Keep the JSON outside the repo.

### 6.2 NVIDIA NIM key (free, no card)
1. Sign in at build.nvidia.com, open any model page and choose **Get API Key**.
2. Save it as the GitHub secret `NVIDIA_API_KEY` (and, if you use notebook secrets instead of the private dataset, as a Kaggle secret with the same name). Without it the router simply starts at Gemini.

### 6.3 Kaggle
1. Verify your phone number (needed for GPU and internet).
2. **Settings → API → Create New Token** → `username` and `key` (or a `KGAT_` token) for GitHub.
3. Secrets reach Kaggle through a **private** dataset (`content-factory-secrets`) that the trigger refreshes each run, because notebook secrets do not carry over to pushed versions ([kaggle-cli #582](https://github.com/Kaggle/kaggle-cli/issues/582)). Never make that dataset public.

| Kaggle-side secret | Needed | Comes from GitHub secret |
|---|---|---|
| `NVIDIA_API_KEY` | recommended (primary writer) | `NVIDIA_API_KEY` |
| `GOOGLE_DRIVE_TOKEN` | **required** | `GOOGLE_DRIVE_TOKEN` or the existing `GDRIVE_TOKEN_JSON` |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | fallbacks | same names |
| `CLAUDE_CODE_OAUTH_TOKEN` | **main script writer** (run `claude setup-token` on your computer, signed in to your Claude subscription) | same name |
| `CEREBRAS_API_KEY` | optional | same name |
| `HF_TOKEN` | **needed for Hindi**: the Hindi voice `ai4bharat/indic-parler-tts` is gated. On huggingface.co, sign in, open the model page and accept its terms, then make a read token (Settings → Access Tokens) and save it as this secret. Without it every Hindi Short fails at audio, and the trigger prints a warning. | same name |

### 6.4 GitHub (Settings → Secrets and variables → Actions)

| Secret | Used by | Notes |
|---|---|---|
| `KAGGLE_USERNAME`, `KAGGLE_KEY` | weekly trigger | from Kaggle |
| `NVIDIA_API_KEY` | Kaggle (via the secrets dataset) | **new**: Kimi K3 |
| `GDRIVE_TOKEN_JSON` (or `GOOGLE_DRIVE_TOKEN`) | publisher + Kaggle | the existing Drive token is reused |
| `YOUTUBE_UPLOAD_TOKEN_JSON_US` / `_HI` / `_STUDY` | publisher | authorized-user JSON per channel (`_US`, `_HI` exist; `_STUDY` once the channel exists) |
| `YOUTUBE_CLIENT_SECRET` + `YOUTUBE_REFRESH_TOKEN_EN` / `_HI` / `_STUDY` | publisher | alternative to the JSON tokens above |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `CEREBRAS_API_KEY`, `HF_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` | Kaggle, via the secrets dataset | optional fallbacks |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Kaggle, via the secrets dataset | recommended: the main picture maker (English pictures, Hindi backgrounds). Free Cloudflare account (no card): the account ID is on the dashboard's Workers AI page; make an API token with the **Workers AI** permission (My Profile → API Tokens → Create Token → "Workers AI" template). Without them pictures come from Hugging Face and Pollinations, which is slower. |
| `POLLINATIONS_TOKEN` | Kaggle, via the secrets dataset | optional: lifts Pollinations' one-picture-per-45-s pace |

| Variable | Value |
|---|---|
| `FACTORY_ENABLED` | optional: `false` stops both factory workflows |
| `FACTORY_SECRETS_DATASET` | optional: `false` uses Kaggle notebook secrets instead of the private dataset |

### 6.5 Go-live
1. Merging factory changes to `main` (or Saturday's trigger) starts the batch for next Monday–Sunday. A run already running on Kaggle is left alone unless you run the trigger by hand with **force** ticked; a run still queued is replaced (see Stuck queue), and if no T4 starts the week runs on CPU (see CPU fallback).
2. Each day at 05:47 UTC the publisher schedules the next 48 h on YouTube (`use_publish_at: true`: private until the exact `publish_at`; English and Study at the US peak, Hindi at the IST peak). Set `use_publish_at: false` to keep uploads private for review.
3. The Study channel's videos wait on Drive until `YOUTUBE_UPLOAD_TOKEN_JSON_STUDY` exists. The Study channel is `UCxZKABETk0hY3-2LGvrtkpA` (`youtube.channel_id` in `config/channels/study.yaml`): the publisher checks that the token signs in to exactly that channel and otherwise skips Study for the run, and Study never falls back to the older `YOUTUBE_REFRESH_TOKEN`.

## 7. Dry run (no GPU, no LLM, no uploads)

```bash
python -m kaggle_pipeline.runner --dry-run
```
Checks configs, licences, the 12-week curriculum (exactly 4 Shorts each) and the Kimi request rules; writes all 19 scripts from fixtures; validates each against its JSON schema; runs the retention guard; synthesises placeholder narration with dead air removed and checks its length; builds every 2–3 s shot plan (with visual modes) and Manim job; runs the render-time guard; writes and validates `factory_out/drive/weeks/<W>/weekly_manifest.json` with exact `publish_at` times; prints the GPU-hour estimate.

```bash
python -m kaggle_pipeline.runner --dry-run --preview --limit 3
```
Also runs the real FFmpeg graph (hook text, captions, ducking, SFX, loudness) on tiny placeholder visuals.

```bash
python -m kaggle_pipeline.runner --dry-run --llm --channels english --limit 1
```
Writes one script with your real keys (Claude first, then Kimi K3).

```bash
python -m kaggle_pipeline.study_planner --week 2027-W02
```
Prints that week's topic, blueprint and 4 Short specs.

```bash
python -m publisher.youtube_publisher --dry-run --local-drive factory_out/drive --now 2027-01-11T23:30:00Z
```
Shows what the publisher would upload at that moment.

## 8. Sample templates
* **Blender:** with `blender.template` empty, `blender_scene_builder.py` builds a low-poly world (faceted terrain, trees, rocks, gradient sky, sun and rim light, motes) with 20 hero props and camera moves (`dolly_in`, `orbit`, `crane_up`, `whip_pan`, `push_low`). Shots marked as stills render one keyframe for the 2.5D stage. The last shot returns to the first shot's pose so the Short loops. For your own art, save a `.blend` with `Camera`, `Target`, `Sun`, `Rim` and `Hero_<kind>` objects and point `blender.template` at it.
* **Manim (System Design, both orientations):** `fixtures/study_rate_limiter_long.json` is a 16-segment Rate Limiter lesson rendered in 16:9. `fixtures/study_rate_limiter_short.json` is its 9:16 Short, composed for the phone (vertical node stacking, 1.35× type, a pulse every ~2.5 s), never cropped from the 16:9 video.

## 9. GPU budget (estimate, refined from run logs)

| Item | Estimate on a T4 |
|---|---|
| English/Hindi Short: ~13 keyframe stills + ~5 s of animated Cycles + 2.5D frames | ≈ 6–9 min each → 14 × ≈ 1.8 h |
| Hindi TTS (Indic Parler, per sentence) | ≈ 2 min per Short |
| Study long-form (Manim CPU, 3 workers) | ≈ 10 min |
| Study Shorts | ≈ 1.5 min each |
| **Week total** | **≈ 3 h** of the 30 h weekly GPU quota (one 12 h session) |

`--gpu-budget-minutes` (default `batch.gpu_budget_minutes: 540`) stops starting new items once the budget is used; finished items are checkpointed to Drive and the next push resumes.

## 10. Study channel: the science of real objects in 3D
Since 2027-W02 the Study channel ("Study-everyday") explains one real object a week on an accurate 3D model (owner decision 2026-12-28; the System Design rotation in `config/study_curriculum.yaml` is archived, and its W01 videos are held on Drive).

* **Curriculum:** `config/objects_curriculum.yaml`: microwave oven, refrigerator, pin tumbler lock, disc brakes, jet engine, bicycle gears, suspension bridge, elevator, dam, lithium-ion battery, wind turbine, toilet flush. Each week has a blueprint (question → misconception → parts tour → how it works → numbers → payoff), its **approved facts with sources** (the only numbers a script may say; `script_engine.unapproved_numbers` sends a draft back for any other figure), 4 Shorts and a 3D model.
* **Models:** `config/object_models/<model>.json`: parts with real dimensions in metres (boxes, hollow boxes, cylinders, tubes, tori, coils, perforated plates; assemblies via `parent`, repeated fins/buttons via `array`), plain names, the outer `shell`, the parts `inner` to it (the case opens by itself when the camera looks inside), and animated `waves`. Only `microwave_oven` exists so far; the config check fails if the coming week's model is missing.
* **Scripts:** the writer sees the part list and the facts; each segment's `visual` is `{type: object3d, camera: {focus: [part ids]}, actions: [...]}`, each action pinned to words of that segment (`at`). `check_object_references` rejects unknown parts and `at` words that are not in the narration.
* **Rendering:** `object_renderer.build_spec` turns script + word timings + model into a scene; `object_scene_builder.py` builds it in Blender 4.2 (Cycles, 12 samples + denoise at 2/3 resolution, 24 fps, a slow camera drift so no frame is still); `object_overlay.py` draws labels and counting numbers flat on top (never over the part they point at, never over each other); Shorts are framed natively in 9:16.
* **Where it runs:** `.github/workflows/study_factory.yml` (free GitHub runners): `prepare` writes scripts, narration and scene specs (`runner --channels study --object-shards`), `render` splits every video into ~600-frame ranges rendered in parallel (up to 20 jobs; about 8–10 s a frame on a 4-core runner), `finish` joins the chunks, composites and uploads to Drive. Kaggle does not make Study videos (`paused_channels: [study]`). Kaggle and the Study runners share the week's plan and progress file: each save merges with the Drive copy (per item, the newer change wins), and a plan saved by one of them gets the other channels planned on the next run.
* **Schedule:** long-form Monday 12:00 ET (4–6 min), Shorts Tuesday–Friday 18:00 ET (30–38 s, each pointing to the long-form). `publisher.hold` keeps `2027-W02/study` on Drive until the owner approves the first sample.

## 11. Operations
* **Logs:** the Kaggle log, `ContentFactory/state/<W>/run_live.log` (every 5 min), `run_*.log` and `summary.json` on Drive.
* **A failed item** is retried on the next run (up to 3 failures). A length failure after TTS sends the item back to the script stage.
* **Plan changes:** bump `quality.plan_version` when the plan's shape changes; items that have not started are re-planned, started ones are kept. `--replan` re-plans everything not yet published.
* **Self-healing:** a daily watchdog (03:41 UTC, about 30 s) pushes the kernel again when nothing is running on Kaggle and the coming week's `state/<W>/summary.json` is not `complete` (a session cut short, a crash, a cancelled queue entry). The run resumes from its Drive checkpoints. It stops after 7 runs in a week and leaves a warning. `action: watchdog` runs it by hand.
* **Stuck queue:** Kaggle often holds a new run in its queue. The trigger never leaves one queued for more than 5 minutes: it waits up to 300 s, then drops the queued run and pushes again, up to 5 tries per workflow run (`QUEUE_TRIES`, `QUEUE_WAIT_SECONDS`). Kaggle's API cannot cancel a queued session (it never returns the session id), so the queued run is dropped by deleting the notebook while its status is QUEUED; the next push recreates it under the same slug from `build/kernel` (its version history on kaggle.com starts again; all outputs live on Drive). A RUNNING session is never deleted. If all 5 tries stay queued, the CPU fallback takes over (below); with the fallback off, the last one is left queued and the next daily watchdog replaces it. Each workflow run takes about 5–10 minutes when Kaggle starts the run quickly, at most about 40. `action: status` prints the state of the GPU, CPU and CPU-test notebooks, the GPU quota and the log tail.
* **CPU fallback:** only the scripts come from APIs; voices (Kokoro, Indic Parler-TTS), caption timing (Whisper), depth maps and Blender run on the Kaggle machine. When no T4 starts in the 5 tries, the trigger drops the queued GPU run and pushes a separate CPU-only notebook (`kaggle.cpu_fallback` in `config/factory.yaml`, slug `content-factory-cpu`), which has no GPU queue and no weekly GPU quota. The runner's `--cpu` mode keeps the same scripts, voices and captions but draws lighter visuals: 2.5D parallax only (`allowed_modes`, no animated Cycles shots or AI video hook) and 16-sample still frames. It works to an 11 h budget (`time_budget_hours`; Kaggle stops CPU sessions at 12 h) with time estimates scaled by `estimate_scale`; anything unfinished resumes from the Drive checkpoints on the next run. While the CPU run is queued or running, neither the trigger nor the watchdog starts another run; once it ends, the next watchdog tries the T4 first again. Set `enabled: false` to turn the fallback off.
* **CPU timing test:** `action: cpu_test` makes 3 real Shorts (2 Hindi, 1 English) for week 2030-W01 in its own notebook (`content-factory-cpu-test-<week>`; `runner_args` can name another test week) with `--cpu --timing-test`: nothing is added to a manifest or the topic history, so nothing is published. Measured on 2026-12-22 (week 2030-W03): an English Short took 13.6 min on CPU (script 104 s, Kokoro voice 80 s, 13 parallax shots 567 s of which Blender stills 386 s, composite 56 s), against about 8 min on a T4, so `estimate_scale` is 1.6. Each item's stage times are in `state/2030-W01/run_live.log` and `summary.json` (`done in … min on CPU (script …, audio …, visuals …)`); the videos are in `tests/2030-W01/` on Drive for a quality check.
* **Publisher states:** `rendered → uploading → scheduled | uploaded`, or `failed` (3 attempts). A channel without a token is skipped without using attempts.
* **Quota:** `videos.insert` costs 1,600 of 10,000 daily units: at most 6 uploads a run. A normal day needs 4–5 (2 English, 2 Hindi, 0–1 Study); the 48 h look-ahead absorbs Monday's extra long-form.
* **GitHub minutes:** about 3 min a day plus 1 a week.

## 12. Safety and monetisation
* AI disclosure on every upload (`status.containsSyntheticMedia: true`).
* No medical, financial, legal or political advice: `quality.banned_topics` rejects scripts and the fact-check flags shaky claims before rendering.
* Music and SFX are synthesised, fonts are OFL, voices Apache-2.0/MIT, depth model Apache-2.0: no Content ID exposure.
* `made_for_kids: false` is declared explicitly.
