# Project checklist (kept up to date as work progresses)

Legend: ✅ done and tested here · 🟡 built, waiting on a credential or external step · ⬜ not started · ❌ blocked

## Phase 1 — Audit
- 🟡 Inspect existing implementation — `hidden-mind-autopilot` not accessible; waiting for the code to be pushed (docs/PROJECT_AUDIT.md)

## Phase 2 — Research
- ✅ LLM, TTS, visuals, audio, research APIs, cost and limits researched (docs/TECH_STACK.md, docs/COST_ANALYSIS.md)

## Phase 3 — Architecture
- ✅ One recommended architecture (docs/ARCHITECTURE.md)

## Phase 4 — Core production
- ✅ Research engine: Crossref, PubMed, OpenAlex, Semantic Scholar (live-tested: Crossref, PubMed, Wikimedia; OpenAlex needs a key)
- ✅ Topic selection, topic database, semantic history
- ✅ Fact-checking and evidence validation (DOI, verbatim quote, numbers, causal wording, contested findings)
- ✅ Scriptwriter with 8 formats, 7 hook types, revision loop
- ✅ Editorial review (measurable checks plus editor rubric)
- ✅ Storyboard with number provenance and visual-mix rules
- ✅ Brand system (palette, fonts, logo, per-video variation) and 11 motion-graphics templates
- ✅ Visual retrieval (Pexels, Pixabay, Wikimedia) with ranking and vision check · 🟡 Pexels live test needs the key in this sandbox
- ✅ Voice: Kokoro primary, Edge fallback; pronunciation dictionary; pauses; WPM calibration (both engines live-tested)
- ✅ Audio: original score, SFX, ducking, −14 LUFS (measured −13.99 LUFS, −1.89 dBTP)
- ✅ Video editor: 1080×1920 H.264/AAC 30 fps, grade, camera moves, xfade transitions, kinetic ASS subtitles (verified with ffprobe)

## Phase 5 — Quality and monetization
- ✅ Quality control (script, visual, audio and file checks, 0–100 score, routing)
- ✅ Monetization guard, originality checker, disclosure evaluation (policy decided once by you)

## Phase 6 — Delivery
- ✅ Metadata and upload.txt with tracking steps
- 🟡 Google Drive delivery: code complete; real test needs `GDRIVE_TOKEN_JSON`

## Phase 7 — Self-learning
- ✅ Analytics API client, snapshot scheduler, CSV import, learning engine, experiments, strategy (Part 19, 9/9 synthetic acceptance checks)
- 🟡 Real YouTube analytics: needs the read-only OAuth token after your first upload

## Phase 8 — Automation
- ✅ Workflows: CI, Daily Short (same schedule; gated by samples_approved), Analytics and learning, Register uploaded video
- 🟡 First real Actions run (after this branch is merged)

## Phase 9 — Testing
- ✅ Self-learning tests (22), unit tests (22), offline end-to-end production test (real voice, render and QC; mocked APIs)
- 🟡 Live integration tests: `tools/check_setup.py` (Crossref, PubMed, Wikimedia, Kokoro and Edge pass here; the others wait for keys)

## Phase 10 — Production readiness
- 🟡 Three real sample Shorts plus comparison report (`tools/run_samples.py`): needs GEMINI_API_KEY and PEXELS_API_KEY in this session
- 🟡 Voice audition (`tools/voice_audition.py`): ready to run
- ⬜ You approve the samples, then set `samples_approved: true`
