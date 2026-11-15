# Technology research and stack decision

_Researched 2026-11-14. Google's developer sites and some vendor pages were not reachable from the build sandbox, so some
figures come from search summaries of official pages. Free-tier numbers change often; the entries marked **verify** must
be checked against the live page linked._

## Decision

| Need | Chosen | Fallback | Why |
|---|---|---|---|
| LLM | **Google Gemini** (google-genai SDK); best Flash model picked automatically | Next-ranked Gemini model (Flash-Lite, then Pro) | Free tier, JSON mode, vision for checking footage relevance, embeddings |
| Voice | **Kokoro-82M** (kokoro-onnx, Apache-2.0), `am_michael` | **Edge TTS** `en-US-AndrewNeural` | Kokoro is local, deterministic and free, and needs no account. Edge is free but unofficial and has been blocked intermittently. |
| Stock video | **Pexels API** | Pixabay API (optional key) | Licence allows commercial use without attribution; good portrait footage |
| Stills | **Wikimedia Commons** (PD / CC0 / CC-BY only) | none | Archival portraits of researchers. Share-alike, non-commercial and no-derivatives licences are excluded. |
| Motion graphics | **Pillow + NumPy + FFmpeg** (in-house templates) | none | Original work, fast on CPU, fully on-brand |
| Editing | **FFmpeg 6** (libx264, libass, xfade, loudnorm, sidechaincompress) | none | Every filter needed is built in; verified in `tools/check_setup.py` |
| Music | **Procedural original score** (NumPy) | Your own licensed library (`assets/music`) | No free API offers legally automatable music. YouTube Audio Library and Pixabay Music are manual downloads. |
| SFX | **Synthesised** (whoosh, tick, hit, riser) | none | Original; no licence tracking needed |
| Research | **Crossref + PubMed + OpenAlex** | Semantic Scholar | Free. PubMed supplies abstracts; Crossref verifies DOIs. |
| Fonts | **Fraunces + Inter** (SIL OFL), committed | none | Editorial identity; renders identically everywhere |
| Delivery | **Google Drive API v3**, `drive.file` scope | Local `output/` folder | Free 15 GB; least-privilege scope |
| Automation | **GitHub Actions** | Your computer (`python -m pipeline.make_short`) | Already in place; enough free minutes |
| Analytics | **YouTube Analytics API v2 + Data API v3**, read-only | Studio CSV import | Official; the minimum scopes |

## What was evaluated

### LLMs

- **Gemini API (AI Studio key).**
  - Free tier exists. The models available, and their per-model limits, vary and are shown only in your AI Studio
    rate-limit page. **Verify** at https://aistudio.google.com/rate-limit.
  - Third-party reports list Flash and Flash-Lite models as free, and Pro or preview models as not free. Reported daily
    limits range from 20 to 1,500 requests, so the code never assumes a number.
  - The code ranks the available models at run time and falls back when one is exhausted.
  - One video uses about 20–40 requests, including the optional footage-relevance vision checks. Set
    `HM_VISION_CHECKS=0` if quota is tight.
- **Groq.**
  - A free tier exists (about 30 requests per minute; reported daily caps conflict between 1,000 and 14,400).
  - It offers no embeddings or vision for footage checks, and Llama licences add terms. I didn't include it; the code
    could add it as a third fallback.
- **Hugging Face Inference.**
  - Free credits are small, and good models need paid endpoints. Running locally on CPU is too slow for scripting.
    Not used.

### Voice

| Engine | Licence | Quality (community) | Practical notes | Verdict |
|---|---|---|---|---|
| Kokoro-82M | Apache-2.0 | High; often ranked near the top of open TTS on TTS Arena | About 3× real time on 4 CPU cores (measured here: a 13 s line in about 4 s). Models are about 120 MB, cached in Actions. | **Primary** |
| Edge TTS | Code LGPL/GPL; the service is Microsoft's, used unofficially | High | Was blocked in browsers in December 2025; the Python package still worked here (November 2026), but with occasional 403s | **Fallback** |
| Piper | GPL-3 (current) | Fast but more robotic | Better suited to edge devices | Not used |
| Chatterbox | MIT | Very expressive | Heavier (about 0.5B parameters); built around voice cloning, which we don't need and must not misuse | Not used |

The audition process is `tools/voice_audition.py`, which renders nine candidate voice and speed combinations. You pick by
ear and record the choice in `channel.json`.

### Visuals

- **Pexels.**
  - Free key. Default limit is 200 requests per hour and 20,000 per month.
  - The licence allows commercial use, and attribution is appreciated but not required. We credit creators in the
    description anyway.
  - The API terms ask for a visible link to Pexels; the description credits do that.
- **Pixabay.** Free key, optional. The API serves images and video, not music.
- **Wikimedia Commons.** Free, no key. Licences vary per file, so only PD, CC0 and CC-BY files are accepted.
- **Manim, Remotion and MoviePy.** I evaluated them and didn't use them:
  - Remotion needs Node and Chromium, and its licence requires a paid company licence above a team size.
  - Manim is excellent for maths, but it is heavy and adds a LaTeX or Cairo stack.
  - MoviePy is slower than direct FFmpeg.
  - The Pillow and FFmpeg templates give the same explanatory power at a fraction of the cost.
- **Open-source image generation (e.g. SDXL).** It needs a GPU, and realistic synthetic people would raise
  disclosure questions. Not used.

### Audio

- **YouTube Audio Library.** Free and safe on YouTube, but there's no API and it's download-only. Use it via
  `assets/music/` if you want.
- **Pixabay Music.** No documented API. Not used automatically.
- **Freesound.** Licences differ per file, including CC-BY-NC, so it isn't suitable for automation.
- **FFmpeg filters** (`deesser`, `acompressor`, `loudnorm`, `sidechaincompress`) cover all the processing.

### Research

- **Crossref.** Free with no key, and polite pacing. Best for checking that a DOI and title are real.
- **PubMed E-utilities.** Free with no key (3 requests per second); abstracts are included.
- **OpenAlex.**
  - Since 2026-02-13, keyless use runs on a small daily budget that is shared per IP address. A free key gives your own
    budget (reported as $1 a day of credit).
  - **Recommended.** In the sandbox, the keyless budget was already used up.
- **Semantic Scholar.** Free, but keyless requests are heavily rate-limited (HTTP 429 in testing). The key is optional.

## MoneyPrinterTurbo

MoneyPrinterTurbo is a capable one-click generator (latest release about v1.3.9, October 2026, Python 3.11). It isn't
used in the new production path:

- It picks stock clips by keyword, not scene by scene.
- It has no original motion graphics.
- It has no evidence verification.
- Adapting it would mean fighting its internals.

Its pinned commit `ce289ffb61a118779c56d6b4a34181905dbed2b9` is recorded in PROJECT_AUDIT.md, and the old workflow is
backed up there once your existing code is merged.

## Sources

- [Gemini rate limits (official)](https://ai.google.dev/gemini-api/docs/rate-limits)
- [Gemini free tier summary (third party)](https://www.aifreeapi.com/en/posts/google-gemini-api-free-tier)
- [Kokoro vs Piper vs Chatterbox comparison](https://localaimaster.com/blog/kokoro-vs-xtts-vs-chatterbox)
- [Kokoro vs Piper](https://www.codesota.com/text-to-speech/piper-vs-kokoro)
- [edge-tts status report](https://bbs.pyvideotrans.com/show/1851)
- [edge-tts 403 issue](https://github.com/rany2/edge-tts/issues/458)
- [GitHub Actions pricing update](https://github.blog/changelog/2025-12-16-coming-soon-simpler-pricing-and-a-better-experience-for-github-actions/)
- [OpenAlex authentication](https://developers.openalex.org/api-reference/authentication)
- [OpenAlex keys announcement](https://groups.google.com/g/openalex-users/c/rI1GIAySpVQ)
- [Pexels API docs](https://www.pexels.com/api/documentation/?language=javascript)
- [Pexels limits help article](https://help.pexels.com/hc/en-us/articles/900005852323)
- [Pixabay API docs](https://pixabay.com/api/docs/)
- [MoneyPrinterTurbo 2026 review](https://wavect.io/blog/moneyprinterturbo-review-2026/)
- [Google OAuth 7-day token expiry in testing mode](https://www.unipile.com/google-oauth-refresh-token/)
