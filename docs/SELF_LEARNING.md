# Self-learning & adaptive content intelligence engine — design

## The loop

```
RESEARCH → TOPIC SELECTION → SCRIPTWRITING → STORYBOARD        planner.plan_next_video → data/next_video_plan.json
   → EDITORIAL + MONETIZATION GATE (before render)            hiddenmind.py submit <manifest>
   → VIDEO PRODUCTION → HUMAN REVIEW                          mark-rendered, approve-upload
   → MANUAL YOUTUBE UPLOAD                                    (you, in YouTube Studio)
   → PERFORMANCE DATA COLLECTION                              register, collect, import-csv
   → ANALYSIS → LEARNING → UPDATED STRATEGY                   learn  (learning.py, strategy.py, experiments.py)
   → NEXT VIDEO                                               data/next_video_plan.json, data/strategy.json
```

A video can only enter the learning history through `register`, and `register` requires the production to have passed
the gate and human review (`approved_for_upload`). For videos uploaded before this system existed, use
`--allow-unreviewed`. Every registered video carries its full production record: topic, pillar, hook type and text,
segment structure with timings, storytelling format, voice, wpm, pace, pauses, duration, subtitle/visual/music/editing
style, generation date, quality, research and editorial scores, monetization flags, and experiment arm.

## Production manifest (contract with the production stages)

`data/productions/<id>/manifest.json`. For a complete example, see `simulation/sample_manifests.py::good_manifest`.

```jsonc
{
  "production_id": "P0007", "title": "...", "generation_date": "2026-11-14",
  "attributes": {"topic", "content_pillar", "hook_type", "storytelling_format", "narration_voice", "narration_wpm",
                 "narration_pace", "pause_style", "duration_seconds", "subtitle_style", "visual_approach",
                 "music_style", "editing_style", "sfx_style", "audio_intensity", "new_angle?"},
  "segments": [{"type": "hook|example|explanation|experiment|conclusion", "start": 0, "end": 3, "text": "...",
                "visual": {"kind": "animation|stock|still_image|...", "asset_ids": [], "keywords": [],
                           "description": "", "relevance_note?": ""}}],
  "claims":  [{"text": "...", "type": "study|statistic|quote|general", "source_ids": ["S1"]}],
  "sources": [{"id": "S1", "citation": "...", "doi": "...", "verified": true, "replication_status": "replicated"}],
  "assets":  [{"asset_id", "asset_type", "source", "license", "license_url", "attribution_required",
               "attribution_text", "is_original_generated", "is_realistic_synthetic", "depicts_real_person",
               "depicts_real_event"}],
  "audio_asset_ids": [], "ai_usage": {"script": "ai_assisted", "voice": "synthetic_realistic|synthetic_stylised|clone_of_real_person|human"},
  "editorial_contribution": "what a human/editor added", "description": "YouTube description incl. attributions",
  "experiment": {"experiment_id": "EXP-002", "arm": "variant"}      // copied from the plan
}
```

## How it learns (learning.py)

1. **Same-age comparison.** Only videos with a snapshot at the primary window (default `7d`) are compared. API, CSV
   and manual rows for that label are merged without modifying any of them.
2. **Metrics → robust z-scores.** For each video it computes retention (% viewed), engaged-view rate, net subscribers
   per 1k views, engagement quality (likes + 3·comments + 4·shares per 1k), viewed-vs-swiped rate, and reach
   (log views). Each metric becomes a median/MAD z-score, clipped at ±4.
3. **Composite score.** Weighted sum of the z-scores: retention 30%, subscriber conversion 25%, engaged rate 15%,
   engagement quality 15%, reach 10%, viewed rate 5%. Views carry the least weight on purpose.
4. **Outliers.** A robust z above 3 on log-views or on the composite down-weights the video to 0.35. The video is never
   dropped and never chased.
5. **Moving average and cohorts.** It keeps a channel moving average. Each video is also compared with the most
   specific similar cohort that has at least 4 videos: pillar + duration → pillar + format → pillar → duration → channel.
6. **Factor effects.** For each factor level and outcome there is an empirical-Bayes (normal-normal) estimate, shrunk
   toward the channel baseline with a prior strength of 6 pseudo-videos. It comes with a 90% credible interval and
   P(above baseline). With few videos the estimate stays near zero automatically.
7. **Confounding checks.**
   - (a) A ridge regression over all factors gives an *adjusted* effect. A finding is flagged if its effect shrinks a
     lot or reverses after adjustment.
   - (b) Concentration: a finding is flagged if ≥60% of its videos share one level of another factor that moves the
     outcome the same way and keeps a larger adjusted effect.
   - (c) Cramér's V reports which factors are entangled with each other.

   Flagged findings are reported as *"possibly confounded"*. They are never acted on automatically; instead they become
   experiment proposals.
8. **Confidence labels.** The labels are *insufficient data* (n < 4), *no clear difference*, *low*, *moderate*, and
   *high* (P ≥ 0.95 and n ≥ 8). Wording is always "associated with", never "caused".
9. **Learning phases**, chosen by the number of videos analysed:

   | Phase | Videos | What it may do |
   |---|---|---|
   | bootstrap | < 10 | Observe only; no preference changes |
   | early | 10–29 | Max weight step 0.04; acts only at P ≥ 0.90 |
   | developing | 30–79 | Max weight step 0.07; acts at P ≥ 0.85 |
   | established | 80+ | Max weight step 0.10; acts at P ≥ 0.80 |

10. **Specialist views.**
    - Best hook per pillar and best format per pillar.
    - Best duration per storytelling format. There is no universal "shorter is better".
    - Retention-curve diagnostics: audience lost per second for each segment type, early drop-off, and rewatch.
    - Topic intelligence: for each pillar, whether it attracts, retains, converts to subscribers, and earns comments.

## How the strategy adapts (strategy.py) — Level 1, bounded

The strategy only acts on findings that clear the sample, confidence and confounding gates.

- **Weights** for pillars, hooks, formats, visuals, editing, music and subtitles get a multiplicative update toward
  better levels. The whole move is scaled so no level changes by more than the phase's max step. Floors are 0.08 for
  pillars and 0.05 for everything else, so **nothing is ever removed**. Secondary outcomes add half-weight evidence:
  hooks ← viewed rate, formats ← subscriber conversion, pillars and visuals ← retention.
- **Hook per pillar** is updated when a hook is "supported" within a pillar (n ≥ 4, P ≥ 0.8).
- **Duration ranges per format** shift toward the best-retaining bucket, at most ±5 s per update, within 25–60 s.
- **Script guidelines.** If explanations lose viewers more than 1.3× faster than examples, the maximum explanation
  length drops by 2 s and the first example moves 2 s earlier (minimum 6 s).
- **Visual guidelines.**
  - If stock footage is associated with weaker results, scene matching becomes "strict" and the maximum stock share
    drops.
  - If a style wins, the planner varies its characteristics rather than copying it.
- **Narration pacing** moves ±5 wpm within the approved bounds of 135–185 wpm.
- **Underexplored topics.** Strong pillars get "explore NEW topics here, avoid these covered ones".
- **Content calendar.** The next 14 slots are regenerated from the weights, with a 20% exploration share.

Every change is recorded as a version in `data/strategy_history/strategy_vNNNN.json` and as a row in
`strategy_changes`, with its evidence. To restore a version:

```bash
python hiddenmind.py strategy rollback <version>
```

The restored version is saved as a new version, so no history is lost.

## Governance

| Level | What | How |
|---|---|---|
| 1 automatic | topic priorities, calendar, hooks, script length, pacing, visual selection, experiment priority | bounded updates above |
| 2 experiments | new visual/story/subtitle/editing styles, auditioning **approved** alternative voices | `experiments.py`, max 1 concurrent |
| 3 human approval | `core_identity`, `brand`, `safeguards`, `permissions`, approved-voice list, permanently removing a pillar, paid services, auto-publishing, account permissions, security | written to `data/pending_approvals.json`; `save_automated` raises if a protected field changed |

## Experiments (experiments.py)

- **One variable at a time**, chosen from an allow-list. Accuracy, monetization, disclosure, copyright, brand and
  publishing settings are forbidden variables.
- **Assignment.** Arms are balanced and blocked by pillar. The plan tells the generator to hold the variable exactly
  and not to adjust other things to "help" an arm.
- **Decision.**
  - The engine compares the two arms' composite scores with a shrunk two-arm Bayesian test.
  - It **adopts** at P ≥ 0.90 and **keeps the control** at P ≤ 0.10.
  - Otherwise it extends the experiment once by 50%, then closes it as **inconclusive**.
  - Every record holds the hypothesis, control, variant, number of videos, evaluation window, result, confidence and
    decision.
- **Seeded queue** (the five experiments from the brief):
  1. Curiosity vs relatable hook.
  2. Cinematic vs original animation.
  3. Fast vs natural narration.
  4. 40 s vs 55 s.
  5. Phrase vs keyword subtitles.
- **Automatic proposals:**
  - Hooks with high swipe-away → test a situation-based opening.
  - Confounded visual effects → disentangle with a controlled test.
  - Primary voice associated with weaker retention → audition the approved fallback voice.
  - High early drop-off → test an experiment-opening hook.

## Hard production constraints (guardrails/)

| Module | Rejects / routes to review |
|---|---|
| `originality.py` | Script ≥45% similar to any earlier one (3-gram Jaccard + content-word cosine); recycled hooks; repeated topics without a declared new angle; identical structure in ≥3 of the last 5 videos; repeated stock-footage sequences or a high reuse share; all-still-image slideshows |
| `research.py` | Uncited or unknown-source claims; unverified sources and quotes; factual-looking sentences that map to no claim; overstated certainty; medical and treatment claims; diagnostic language; retracted sources; failed replications without a caveat |
| `advertiser.py` | Graphic violence, disturbing imagery, sensationalised tragedy, harassment, manipulation advice, self-harm, eating disorders, drugs, profanity, controversial issues; mental-health conditions without non-diagnostic framing |
| `copyright.py` | Assets with no licence record; disallowed licences; missing attribution (also checked in the description); music without licence proof |
| `disclosure.py` | Realistic depictions of real people or events → **required**. Photoreal generated scenes or a realistic synthetic narrator → **human decision**. AI-assisted scripts and animation → **not required**. Disclosure is never applied automatically to every AI-assisted video. |
| `editorial.py` | Generic AI phrasing, fake suspense, hype density, obvious facts, low specificity, slow hook, missing or late example, over-long explanation, no interpretation, empty conclusion, stock visuals unrelated to narration, no declared editorial contribution. The 10-question rubric marks the questions only a human can judge. |

**Routing:**

- `rejected` — any hard issue, or internal risk ≥ 70.
- `needs_revision` — any anti-slop issue.
- `needs_review` — any review item, risk ≥ 35, or a disclosure decision.
- `approved_for_render` — everything else.

Rendering requires `approved_for_render`. Each production gets a checklist in
`reviews/<id>_monetization_checklist.md`, ending with a human sign-off section. The risk score is internal screening
only and never claims YPP eligibility or advertiser approval. Safeguards are protected fields: the learning engine
cannot relax them, however many views risky content gets.

## Honest limits

- With a new channel, most findings will read "insufficient data" for weeks. That is intended.
- Observational learning finds associations. Only controlled experiments support causal claims, and even those are
  noisy at Shorts sample sizes. Some experiments will end inconclusive, as EXP-001 does in the synthetic demo.
- Research checks verify that claims are cited and that sources were marked verified. They cannot prove a claim is
  true.
- The lexicon-based advertiser screen is deliberately over-sensitive and needs human judgement.
