# Cost analysis — target: $0 per month

Everything mandatory is free. Nothing requires a credit card except, possibly, Google Cloud project creation in some
regions (no billing account is needed for the APIs used here). Paid options are listed at the end and are **disabled**.

## Per-tool summary

| Tool | Genuinely free? | Free limits (verify live) | Commercial use | Card needed | Our monthly use (1 Short/day) |
|---|---|---|---|---|---|
| Gemini API (AI Studio key) | Yes, within free-tier rate limits | Per-model RPM/RPD shown in AI Studio; reported 20–1,500 RPD for Flash-class models | Yes (free-tier prompts may be used to improve Google products — don't send private data) | No | ~600–1,200 requests (20–40/video) |
| Kokoro TTS | Yes, open source (Apache-2.0) | Unlimited (local CPU) | Yes | No | ~25 min of narration |
| Edge TTS (fallback) | Free but unofficial | Unpublished; occasionally blocked | Unclear — fallback only | No | ~0 (only on Kokoro failure) |
| Pexels API | Yes | 200 req/h, 20,000 req/month | Yes; attribution appreciated | No | ~300–600 requests |
| Pixabay API (optional) | Yes | ~100 req/min (verify) | Yes (Content License) | No | ~0–600 |
| Wikimedia Commons | Yes | Polite use; we pace 1.5 s/request | Per-file licence; we accept PD/CC0/CC-BY only | No | ~50 |
| Crossref | Yes | Polite pool; we pace 0.2 s | Metadata is open | No | ~300 |
| PubMed E-utilities | Yes | 3 req/s without key | Abstract text for verification only (not republished) | No | ~200 |
| OpenAlex (key recommended) | Freemium | ~$1/day of free credit with a free key; tiny shared budget without | CC0 data | No | well within free credit |
| Semantic Scholar (optional) | Yes | Low keyless limits; free key for more | Non-commercial-friendly ToS — optional only | No | ~0 |
| FFmpeg, Pillow, NumPy | Yes, open source | — | Yes | No | — |
| Fonts (Fraunces, Inter) | Yes, SIL OFL | — | Yes | No | — |
| GitHub Actions | Free plan: 2,000 min/month for private repos (public repos unlimited) | 4-vCPU ubuntu runner | — | No | ~450 min (see below) |
| GitHub artifacts/cache | 500 MB artifacts + 10 GB cache (free plan) | | | No | <1 GB cache (models + footage cache), tiny artifacts (no videos) |
| Google Drive | 15 GB free (shared with Gmail/Photos) | | | No | ~1.2 GB/month (see below) |
| YouTube Data/Analytics API | Yes | 10,000 quota units/day | — | No | <100 units/day |

## Measured compute (this repository, 4-core runner)

| Step | Measured / estimated |
|---|---|
| Kokoro narration, 50 s | ~15–20 s (measured 3x real-time) |
| Motion graphics | ~1.8 s render per 1 s of animation (measured: 4 s clip in 7.2 s) |
| Scene rendering + joins + subtitle burn-in | ~3.3 s per 1 s of video (measured 14 s video in 46 s incl. graphics) |
| A 50 s Short, ~60% graphics | **~4–6 min render** |
| LLM + research calls | ~2–4 min (rate pacing) |
| Install (pip cache warm) + FFmpeg apt | ~1.5 min |
| **Total per daily run** | **~9–13 min** |

Monthly GitHub Actions minutes: 30 daily runs x ~12 = **~360 min**, + daily analytics 30 x ~1.5 = 45, + CI ~10 pushes x 8 = 80
-> **~485 of 2,000 free minutes**. Rendering does **not** need Colab or a GPU. If the repository is made public, Actions
minutes are unlimited — but keep it private (strategy and history are yours).

## Storage

* Final MP4 ~20–35 MB (CRF 19, 50 s). Per-video extras (script, storyboard, references, manifests, reports, thumbnail,
  narration WAV) ~3–6 MB. -> ~1–1.2 GB per month in Drive.
* 15 GB free Drive therefore lasts ~10–12 months. Recommended routine (documented in DAILY_WORKFLOW.md): after you upload a
  video, move its folder to `archive/` and once a month delete archived MP4s older than 60 days (YouTube keeps the master).
* Repository growth: `data/performance.db` + JSON history grow by ~20–60 KB per video (embeddings) -> <25 MB/year.

## Realistic monthly cost: $0

Risks to the $0 target and what the system does:
* Gemini free daily quota runs out -> automatic fallback to the next free model; if all are exhausted the run fails
  cleanly, the checkpoint is saved, and the next day's run (or "Re-run failed jobs") resumes.
* Pexels hourly limit -> cached searches (72 h), pacing, and graphics fallback for scenes without good footage.
* Actions minutes -> ~25% of the free allowance at one video/day; `videos_per_run` above 3/day would approach the limit.

## Optional paid services (all DISABLED)

| Service | What it would add | Approx. cost | Status |
|---|---|---|---|
| Gemini paid tier | higher rate limits, Pro models | per-token | disabled; would need a billing account (Level-3 decision) |
| Azure Speech / ElevenLabs | official commercial TTS licence | per character | disabled |
| Storyblocks / Artgrid | premium footage | subscription | disabled |
| GitHub Team / larger runners | more minutes, faster renders | per user / per minute | disabled |
Turning any of these on is a Level-3 decision that requires your explicit approval.
