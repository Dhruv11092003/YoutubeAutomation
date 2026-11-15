# Architecture

One recommended architecture. No alternatives to choose between.

## Overview

GitHub Actions is the production studio. Free APIs and local open-source tools do the work. Google Drive is the delivery
inbox. You upload by hand. The analytics loop teaches the next video.

```
                    ┌──────────────────────── GitHub Actions (ubuntu-latest, 4 vCPU, free minutes) ────────────────────────┐
 daily 02:17 UTC →  │ plan ← data/strategy.json (learned)                                                                     │
                    │  └ topic_selector ── Gemini proposes, research.py VERIFIES (Crossref/PubMed/OpenAlex), history dedups   │
                    │     └ research + evidence_validator (DOI check, abstract quotes, numbers, causal wording)                  │
                    │        └ scriptwriter ⇄ fact_checker ⇄ editorial_review   (max 2 revisions, else needs_review)          │
                    │           └ storyboard (scene-by-scene visual plan, number provenance)                                    │
                    │              └ visual_retriever/asset_manager (Pexels/Pixabay/Wikimedia + vision relevance check)        │
                    │                 └ motion_graphics (original Pillow animations) ─┐                                        │
                    │                 └ voice (Kokoro, Edge fallback) → audio_processor (score, SFX, ducking, −14 LUFS) ─┤     │
                    │                    └ video_editor (FFmpeg: grade, camera moves, xfades) + subtitles (ASS kinetic) ─┘     │
                    │                       └ quality_control → monetization_guard/originality_checker → metadata             │
                    │                          └ drive.py → HiddenMind/ready_to_upload | needs_review | failed_generations     │
                    │                             └ topic_history + asset_usage + performance.db committed back to the repo    │
                    └──────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 you (2 min) → watch in Drive → upload manually → "Register uploaded video" workflow (paste link)
 daily analytics → YouTube Analytics/Data API (read-only) snapshots 24h/72h/7d/28d (+ Studio CSV import)
 weekly → learning_engine → strategy_manager (bounded, versioned) + experiment_engine → reports → next plan
```

## Video style (v2, from 2026-11-15)
Fast, visual Shorts: 8-12 scenes of 3-5 s, each a full-screen original AI illustration (stylised, never
photorealistic) with camera motion and a beat on each spoken word; bold karaoke captions; a whoosh on every cut;
a driving music bed; 30-45 s total. Graphics only for verified numbers. Scenes are rendered at exact frame counts
and joined with hard cuts, and QC verifies the video track matches the narration. A weekly market-research step
studies the top psychology Shorts (YouTube API + Gemini) and feeds its patterns to the scriptwriter.

## Modules (`pipeline/`)

| Stage | Module | What it guarantees |
|---|---|---|
| Config & secrets | `settings.py`, `log.py`, `net.py` | Secrets only from env/GitHub Secrets; JSON logs with secrets redacted; retries, backoff, caching |
| LLM | `llm.py`, `embeddings.py` | Picks the model at run time; falls back on quota exhaustion or deprecation; caches responses so a resumed run doesn't re-spend quota; semantic embeddings |
| Research | `research.py`, `source_manager.py` | Peer-reviewed sources from free indexes, merged and ranked |
| Topics | `topic_selector.py`, `topic_history.py` | 10-criterion scoring; credibility and originality are *measured*; semantic de-duplication |
| Evidence | `evidence_validator.py`, `fact_checker.py` | Each citation checked against Crossref; supporting quote must appear in the abstract; numbers must appear in the source; no causal wording for correlational studies; contested findings need a caveat |
| Writing | `scriptwriter.py`, `editorial_review.py` | Format is chosen to fit the topic; banned clichés; measurable anti-slop checks plus a strict 8-question editor rubric |
| Visual plan | `storyboard.py` | Every scene has a visual plan; at least 35% original graphics; on-screen numbers must come from verified claims |
| Visuals | `visual_retriever.py`, `asset_manager.py`, `motion_graphics.py`, `brand_system.py` | Licensed assets only, ranked for relevance with a vision check; original animated explainers; consistent but varied brand look |
| Audio | `voice.py`, `audio_processor.py` | Kokoro voice with pronunciation dictionary and pauses; original score; ducking; −14 LUFS / −1.5 dBTP |
| Edit | `video_editor.py`, `subtitles.py` | 1080×1920 H.264/AAC 30 fps; grade, camera moves, transitions; kinetic subtitles |
| Gates | `quality_control.py`, `monetization_guard.py`, `originality_checker.py`, `guardrails/` | Measurable score; any critical failure or internal risk sends the video to `needs_review` |
| Delivery | `metadata.py`, `drive.py`, `make_short.py` | upload.txt + 8 files per video; idempotent Drive uploads; checkpoints per stage |
| Learning | `youtube_data.py`, `analytics.py`, `performance_import.py`, `learning_engine.py`, `experiment_engine.py`, `strategy_manager.py`, `planner.py`, `reports.py` | Read-only analytics; append-only snapshots; shrinkage, cohorts, outlier and confounding checks; bounded strategy updates with rollback; one-variable experiments |

## Data that persists between runs

These files are committed back to the repository by the workflows:

| File | Contents |
|---|---|
| `data/history.json` | Every generated video: topic, hook, script, structure, storyboard, assets, voice, music, embeddings |
| `data/topics.json` | Evaluated topic candidates, and rejected topics with the reasons |
| `data/asset_usage.json` | Which stock assets were used in which video, so footage isn't recycled |
| `data/performance.db` | Productions, published videos, append-only performance snapshots, experiments, the strategy change log |
| `data/strategy.json` + `data/strategy_history/` | The learned strategy, with every version kept |
| `channel.json` | Your channel settings (voice, posting times, the disclosure decision, and the samples-approved switch) |

## Why these choices

The research and costs are in [TECH_STACK.md](TECH_STACK.md) and [COST_ANALYSIS.md](COST_ANALYSIS.md).

- **Rendering:** I chose FFmpeg plus Pillow over MoviePy, Manim and Remotion. It is fast on CPU and installs in seconds
  on Actions. There's no Node or GPU to set up, and every pixel stays under the brand system's control.
- **Voice:** Kokoro (local, Apache-2.0) is the primary voice, so production never depends on an unofficial endpoint.
  Edge TTS remains the fallback.
- **Music:** an original procedural score. There's no licence risk, and no free music API exists that can be called
  automatically and legally.
- **MoneyPrinterTurbo:** it is retired from the production path. It chooses footage by loose keywords, while the brief
  requires scene-specific visuals, original motion graphics, brand control and gated QC. The pinned commit is
  documented in PROJECT_AUDIT.md in case you want it back.
