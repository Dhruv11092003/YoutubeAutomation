# The Hidden Mind — weekly performance report

Generated 2026-11-15 · window **7d** (videos compared at the same age) · **30** videos · learning phase **developing**

> **SYNTHETIC DATA — SIMULATION ONLY.** Every number below comes from a generated dataset used to demonstrate the learning engine. None of it describes The Hidden Mind's real channel.

## Channel baseline (medians)

- Views: 3,388 · Avg % viewed: 79.8% · Net subs / 1k views: 2.10 · Engaged-view rate: 60% · Viewed (vs swiped): 69.2%
- Composite moving average: -1.42 → -0.09

## 1. What worked

- Topic / content pillar = **cognitive_biases** (Composite (satisfaction-weighted) score +0.45 SD, moderate confidence, n=7)
- Background music = **soft_piano** (Composite (satisfaction-weighted) score +0.34 SD, moderate confidence, n=10)

Top videos relative to similar videos (cohort-adjusted):

- [SYNTHETIC] Pratfall effect (SaqYboBO1er) — +1.72 vs same pillar (n=4)
- [SYNTHETIC] Mere exposure effect (SaeCP2fsFS5) — +1.34 vs same pillar (n=4)
- [SYNTHETIC] Anchoring bias (SabhuHU7kxK) — +0.92 vs same pillar (n=6)
- [SYNTHETIC] Doorway effect (SafJW9mzMZc) — +0.78 vs same pillar (n=4)
- [SYNTHETIC] IKEA effect (SahXanAN0dq) — +0.67 vs same pillar (n=6) · outlier, down-weighted

## 2. What did not work

- Visual approach = **animated_diagram** (Composite (satisfaction-weighted) score -0.52 SD, moderate confidence, n=7)
- Background music = **ambient_minimal** (Composite (satisfaction-weighted) score -0.37 SD, moderate confidence, n=10)
- Duration = **50_60s** (Composite (satisfaction-weighted) score -0.30 SD, moderate confidence, n=10)

Weakest videos relative to similar videos:

- [SYNTHETIC] Marshmallow test, revisited (SajboBO1erE) — -3.02 vs same pillar
- [SYNTHETIC] Choice overload (Sai4huHU7kx) — -2.52 vs same duration · outlier, down-weighted
- [SYNTHETIC] Reciprocity (SavxKXanAN0) — -1.89 vs same pillar
- [SYNTHETIC] Affect labelling (SaaanAN0dqD) — -1.45 vs same duration
- [SYNTHETIC] Liking gap (SatjwJW9mzM) — -1.39 vs same pillar

## 3. Evidence

Effects are empirical-Bayes estimates in standard deviations of the composite score, shrunk toward the channel baseline (small samples stay near zero). *Adjusted* = ridge regression controlling for all other factors at once. These are associations, not causal proof.

| Factor | Level | n | Shrunk effect (SD) | 90% interval | Adjusted | Confidence | Caveats |
|---|---|---|---|---|---|---|---|
| Topic / content pillar | cognitive_biases | 7 | +0.45 | -0.20 … +0.78 | +0.34 | moderate | 1 outlier(s) down-weighted; 86% of these videos are visual_approach=cinematic_stock (effect +0.37); 86% of cinematic_stock videos use this content_pillar |
| Topic / content pillar | psych_experiments | 5 | +0.01 | -0.67 … +0.36 | +0.16 | no clear difference | — |
| Topic / content pillar | memory_perception | 5 | -0.06 | -0.74 … +0.29 | -0.13 | no clear difference | — |
| Topic / content pillar | social_psychology | 5 | -0.10 | -0.78 … +0.26 | -0.14 | no clear difference ⚠ confounded? | 60% of these videos are duration_bucket=50_60s (effect -0.30); 30% of 50_60s videos use this content_pillar |
| Topic / content pillar | emotional_social | 4 | -0.17 | -0.90 … +0.22 | -0.05 | no clear difference ⚠ confounded? | 1 outlier(s) down-weighted; effect shrinks or reverses after adjusting for other factors (adjusted -0.05); 75% of these videos are music_style=ambient_minimal (effect -0.37); 30% of ambient_minimal videos use this content_pillar |
| Topic / content pillar | decision_making | 4 | -0.24 | -0.96 … +0.16 | -0.18 | low | 1 outlier(s) down-weighted |
| Duration | 40_49s | 8 | +0.24 | -0.39 … +0.53 | +0.12 | low ⚠ confounded? | 62% of these videos are music_style=soft_piano (effect +0.34); 50% of soft_piano videos use this duration_bucket |
| Duration | under_30s | 4 | +0.19 | -0.52 … +0.57 | +0.19 | low | — |
| Duration | 30_39s | 8 | -0.05 | -0.69 … +0.25 | -0.09 | no clear difference | 1 outlier(s) down-weighted |
| Duration | 50_60s | 10 | -0.30 | -0.91 … -0.02 | -0.22 | moderate | 2 outlier(s) down-weighted |
| Editing rhythm | moderate_rhythm | 9 | +0.10 | -0.52 … +0.39 | +0.11 | no clear difference | 1 outlier(s) down-weighted |
| Editing rhythm | fast_rhythm | 9 | +0.02 | -0.61 … +0.32 | -0.03 | no clear difference | 2 outlier(s) down-weighted |
| Editing rhythm | calm_rhythm | 12 | -0.09 | -0.66 … +0.15 | -0.08 | no clear difference | — |
| Hook | relatable_situation | 5 | +0.31 | -0.38 … +0.68 | +0.38 | low | 1 outlier(s) down-weighted; 60% of these videos are music_style=soft_piano (effect +0.34); 30% of soft_piano videos use this hook_type |
| Hook | unexpected_fact | 4 | +0.15 | -0.56 … +0.53 | +0.13 | no clear difference | — |
| Hook | contradiction | 5 | +0.08 | -0.61 … +0.45 | -0.03 | no clear difference ⚠ confounded? | 1 outlier(s) down-weighted; 60% of these videos are content_pillar=cognitive_biases (effect +0.45); 43% of cognitive_biases videos use this hook_type |
| Hook | experiment_opening | 5 | +0.08 | -0.62 … +0.45 | +0.23 | no clear difference | 1 outlier(s) down-weighted |
| Hook | curiosity | 5 | -0.04 | -0.72 … +0.32 | -0.11 | no clear difference | — |
| Hook | question | 4 | -0.19 | -0.90 … +0.19 | -0.25 | low | 75% of these videos are storytelling_format=practical_insight (effect -0.15); 60% of practical_insight videos use this hook_type |
| Hook | story_opening | 2 | -0.50 | -1.27 … -0.06 | -0.34 | insufficient data ⚠ confounded? | only 2 video(s); minimum is 4; 100% of these videos are storytelling_format=neuroscience_explainer (effect -0.46); 40% of neuroscience_explainer videos use this hook_type; 100% of these videos are visual_approach=animated_diagram (effect -0.52); 29% of animated_diagram videos use this hook_type; 100% of these videos are music_style=ambient_minimal (effect -0.37); 20% of ambient_minimal videos use this hook_type; 100% of these videos are duration_bucket=50_60s (effect -0.30); 20% of 50_60s videos use this hook_type |
| Background music | soft_piano | 10 | +0.34 | -0.26 … +0.62 | +0.25 | moderate | 1 outlier(s) down-weighted |
| Background music | low_pulse | 10 | +0.05 | -0.56 … +0.33 | -0.01 | no clear difference | 2 outlier(s) down-weighted |
| Background music | ambient_minimal | 10 | -0.37 | -0.96 … -0.10 | -0.24 | moderate | — |
| Narration pace | natural | 20 | +0.05 | -0.45 … +0.22 | +0.12 | no clear difference | — |
| Narration pace | fast | 10 | -0.09 | -0.71 … +0.21 | -0.12 | no clear difference ⚠ confounded? | 3 outlier(s) down-weighted; 60% of these videos are duration_bucket=50_60s (effect -0.30); 60% of 50_60s videos use this narration_pace |
| Storytelling format | myth_vs_evidence | 5 | +0.31 | -0.38 … +0.68 | +0.19 | low ⚠ confounded? | 1 outlier(s) down-weighted; 60% of these videos are music_style=soft_piano (effect +0.34); 30% of soft_piano videos use this storytelling_format; 60% of these videos are duration_bucket=40_49s (effect +0.24); 38% of 40_49s videos use this storytelling_format |
| Storytelling format | real_life_scenario | 5 | +0.19 | -0.49 … +0.54 | +0.03 | low ⚠ confounded? | effect shrinks or reverses after adjusting for other factors (adjusted +0.03) |
| Storytelling format | experiment_story | 5 | +0.07 | -0.62 … +0.45 | +0.15 | no clear difference ⚠ confounded? | 1 outlier(s) down-weighted; 60% of these videos are visual_approach=cinematic_stock (effect +0.37); 43% of cinematic_stock videos use this storytelling_format |
| Storytelling format | bias_demonstration | 5 | +0.03 | -0.65 … +0.38 | +0.18 | no clear difference | — |
| Storytelling format | practical_insight | 5 | -0.15 | -0.83 … +0.20 | -0.21 | no clear difference ⚠ confounded? | 60% of these videos are hook_type=question (effect -0.19); 75% of question videos use this storytelling_format |
| Storytelling format | neuroscience_explainer | 5 | -0.46 | -1.15 … -0.09 | -0.33 | moderate ⚠ confounded? | 1 outlier(s) down-weighted; 80% of these videos are visual_approach=animated_diagram (effect -0.52); 57% of animated_diagram videos use this storytelling_format; 60% of these videos are music_style=ambient_minimal (effect -0.37); 30% of ambient_minimal videos use this storytelling_format; 60% of these videos are duration_bucket=50_60s (effect -0.30); 30% of 50_60s videos use this storytelling_format |
| Subtitle style | phrase_based | 15 | +0.02 | -0.53 … +0.23 | +0.04 | no clear difference | 1 outlier(s) down-weighted |
| Subtitle style | keyword_emphasis | 15 | -0.02 | -0.56 … +0.21 | -0.04 | no clear difference | 2 outlier(s) down-weighted |
| Visual approach | cinematic_stock | 7 | +0.37 | -0.28 … +0.70 | +0.20 | moderate ⚠ confounded? | 1 outlier(s) down-weighted; 86% of these videos are content_pillar=cognitive_biases (effect +0.45); 86% of cognitive_biases videos use this visual_approach |
| Visual approach | original_animation | 5 | +0.16 | -0.52 … +0.52 | +0.14 | no clear difference | 60% of these videos are duration_bucket=40_49s (effect +0.24); 38% of 40_49s videos use this visual_approach |
| Visual approach | kinetic_typography | 2 | +0.11 | -0.66 … +0.55 | +0.08 | insufficient data | only 2 video(s); minimum is 4 |
| Visual approach | human_focused_scenes | 3 | -0.03 | -0.79 … +0.40 | -0.07 | insufficient data ⚠ confounded? | only 3 video(s); minimum is 4; 1 outlier(s) down-weighted; 67% of these videos are storytelling_format=practical_insight (effect -0.15); 40% of practical_insight videos use this visual_approach |
| Visual approach | minimalist | 6 | -0.05 | -0.71 … +0.28 | +0.02 | no clear difference ⚠ confounded? | 67% of these videos are music_style=ambient_minimal (effect -0.37); 40% of ambient_minimal videos use this visual_approach |
| Visual approach | animated_diagram | 7 | -0.52 | -1.17 … -0.19 | -0.36 | moderate | 1 outlier(s) down-weighted; 71% of these videos are duration_bucket=50_60s (effect -0.30); 50% of 50_60s videos use this visual_approach |

### Why might the difference exist?

- Retention curves: viewers leave 2.3x faster during explanation segments than during examples.
- cognitive_biases keeps an adjusted effect of +0.34 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- soft_piano keeps an adjusted effect of +0.25 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- Apparent effect of story_opening (Hook) is probably explained by other choices made at the same time: only 2 video(s); minimum is 4; 100% of these videos are storytelling_format=neuroscience_explainer (effect -0.46); 40% of neuroscience_explainer videos use this hook_type; 100% of these videos are visual_approach=animated_diagram (effect -0.52); 29% of animated_diagram videos use this hook_type; 100% of these videos are music_style=ambient_minimal (effect -0.37); 20% of ambient_minimal videos use this hook_type; 100% of these videos are duration_bucket=50_60s (effect -0.30); 20% of 50_60s videos use this hook_type.
- Apparent effect of myth_vs_evidence (Storytelling format) is probably explained by other choices made at the same time: 1 outlier(s) down-weighted; 60% of these videos are music_style=soft_piano (effect +0.34); 30% of soft_piano videos use this storytelling_format; 60% of these videos are duration_bucket=40_49s (effect +0.24); 38% of 40_49s videos use this storytelling_format.
- Apparent effect of neuroscience_explainer (Storytelling format) is probably explained by other choices made at the same time: 1 outlier(s) down-weighted; 80% of these videos are visual_approach=animated_diagram (effect -0.52); 57% of animated_diagram videos use this storytelling_format; 60% of these videos are music_style=ambient_minimal (effect -0.37); 30% of ambient_minimal videos use this storytelling_format; 60% of these videos are duration_bucket=50_60s (effect -0.30); 30% of 50_60s videos use this storytelling_format.
- Apparent effect of cinematic_stock (Visual approach) is probably explained by other choices made at the same time: 1 outlier(s) down-weighted; 86% of these videos are content_pillar=cognitive_biases (effect +0.45); 86% of cognitive_biases videos use this visual_approach.

## 4. What changed in the strategy

- **L1** `learning_phase` — 30 videos with a 7d snapshot
- **L1** `preferences.content_pillars.weights` — evidence-weighted reprioritisation: cognitive_biases +0.70
- **L1** `preferences.visual_approaches.weights` — evidence-weighted reprioritisation: animated_diagram -0.86
- **L1** `preferences.music_styles.weights` — evidence-weighted reprioritisation: soft_piano +0.34, ambient_minimal -0.37
- **L1** `preferences.script_guidelines` — viewers leave 2.3x faster during explanation segments than during examples -> shorter explanations, examples earlier
- **L1** `underexplored_topics` — explore within high-performing pillars
- **L2** `experiments` — experiment roster updated (started: EXP-001; proposals checked/queued: EXP-001, EXP-002, EXP-003, EXP-004, EXP-005)
- **L1** `content_calendar` — calendar regenerated from current weights (with exploration slots)

## 5. What should be tested next

- **Running** EXP-001 Curiosity vs relatable-situation hook: curiosity vs relatable_situation — Opening on a specific everyday situation stops more viewers than an abstract curiosity hook.
- Queued EXP-002 Cinematic stock vs original animation (seed)
- Queued EXP-003 Faster vs natural conversational narration (seed)
- Queued EXP-004 40s vs 55s storytelling (seed)
- Queued EXP-005 Phrase subtitles vs keyword emphasis (seed)

## 6. What the system still does not know

- Topic / content pillar: apparent effect of emotional_social, social_psychology may be caused by other factors.
- Hook: too few videos to judge story_opening.
- Hook: apparent effect of contradiction, story_opening may be caused by other factors.
- Storytelling format: apparent effect of practical_insight, myth_vs_evidence, real_life_scenario, experiment_story, neuroscience_explainer may be caused by other factors.
- Visual approach: too few videos to judge kinetic_typography, human_focused_scenes.
- Visual approach: apparent effect of minimalist, cinematic_stock, human_focused_scenes may be caused by other factors.
- Narration pace: apparent effect of fast may be caused by other factors.
- Duration: apparent effect of 40_49s may be caused by other factors.

## The five questions

**What are viewers responding to?**

- Topic / content pillar = **cognitive_biases** (Composite (satisfaction-weighted) score +0.45 SD, moderate confidence, n=7)
- Background music = **soft_piano** (Composite (satisfaction-weighted) score +0.34 SD, moderate confidence, n=10)

**What are viewers ignoring?**

- Visual approach = **animated_diagram** (Composite (satisfaction-weighted) score -0.52 SD, moderate confidence, n=7)
- Background music = **ambient_minimal** (Composite (satisfaction-weighted) score -0.37 SD, moderate confidence, n=10)
- Duration = **50_60s** (Composite (satisfaction-weighted) score -0.30 SD, moderate confidence, n=10)

**Why might the difference exist?**

- Retention curves: viewers leave 2.3x faster during explanation segments than during examples.
- cognitive_biases keeps an adjusted effect of +0.34 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- soft_piano keeps an adjusted effect of +0.25 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- Apparent effect of story_opening (Hook) is probably explained by other choices made at the same time: only 2 video(s); minimum is 4; 100% of these videos are storytelling_format=neuroscience_explainer (effect -0.46); 40% of neuroscience_explainer videos use this hook_type; 100% of these videos are visual_approach=animated_diagram (effect -0.52); 29% of animated_diagram videos use this hook_type; 100% of these videos are music_style=ambient_minimal (effect -0.37); 20% of ambient_minimal videos use this hook_type; 100% of these videos are duration_bucket=50_60s (effect -0.30); 20% of 50_60s videos use this hook_type.
- Apparent effect of myth_vs_evidence (Storytelling format) is probably explained by other choices made at the same time: 1 outlier(s) down-weighted; 60% of these videos are music_style=soft_piano (effect +0.34); 30% of soft_piano videos use this storytelling_format; 60% of these videos are duration_bucket=40_49s (effect +0.24); 38% of 40_49s videos use this storytelling_format.
- Apparent effect of neuroscience_explainer (Storytelling format) is probably explained by other choices made at the same time: 1 outlier(s) down-weighted; 80% of these videos are visual_approach=animated_diagram (effect -0.52); 57% of animated_diagram videos use this storytelling_format; 60% of these videos are music_style=ambient_minimal (effect -0.37); 30% of ambient_minimal videos use this storytelling_format; 60% of these videos are duration_bucket=50_60s (effect -0.30); 30% of 50_60s videos use this storytelling_format.
- Apparent effect of cinematic_stock (Visual approach) is probably explained by other choices made at the same time: 1 outlier(s) down-weighted; 86% of these videos are content_pillar=cognitive_biases (effect +0.45); 86% of cognitive_biases videos use this visual_approach.

**What should we change in the next videos?**

- preferences.content_pillars.weights: evidence-weighted reprioritisation: cognitive_biases +0.70
- preferences.visual_approaches.weights: evidence-weighted reprioritisation: animated_diagram -0.86
- preferences.music_styles.weights: evidence-weighted reprioritisation: soft_piano +0.34, ambient_minimal -0.37
- preferences.script_guidelines: viewers leave 2.3x faster during explanation segments than during examples -> shorter explanations, examples earlier
- underexplored_topics: explore within high-performing pillars
- experiments: experiment roster updated (started: EXP-001; proposals checked/queued: EXP-001, EXP-002, EXP-003, EXP-004, EXP-005)
- content_calendar: calendar regenerated from current weights (with exploration slots)

**How can we improve without sacrificing originality, accuracy or monetization suitability?**

- All changes are bounded Level-1 reweights; no level is ever removed automatically and safeguards are protected fields.
- Winning styles are varied, not copied (originality engine rejects repeated sequences, hooks and rewrites).
- Every planned video still passes research, advertiser, copyright, disclosure and editorial gates before render.

