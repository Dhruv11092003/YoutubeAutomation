# The Hidden Mind — weekly performance report

Generated 2026-11-16 · window **7d** (videos compared at the same age) · **42** videos · learning phase **developing**

> **SYNTHETIC DATA — SIMULATION ONLY.** Every number below comes from a generated dataset used to demonstrate the learning engine. None of it describes The Hidden Mind's real channel.

## Channel baseline (medians)

- Views: 3,739 · Avg % viewed: 80.2% · Net subs / 1k views: 2.10 · Engaged-view rate: 60% · Viewed (vs swiped): 69.2%
- Composite moving average: -1.47 → +0.06

## 1. What worked

- Topic / content pillar = **cognitive_biases** (Composite (satisfaction-weighted) score +0.43 SD, moderate confidence, n=7)
- Hook = **relatable_situation** (Composite (satisfaction-weighted) score +0.34 SD, moderate confidence, n=11)
- Background music = **soft_piano** (Composite (satisfaction-weighted) score +0.31 SD, moderate confidence, n=11)

Top videos relative to similar videos (cohort-adjusted):

- [SYNTHETIC] New unusual behaviour topic T4 (TadvIV8lyLY) — +2.10 vs same duration (n=12)
- [SYNTHETIC] Pratfall effect (SaqYboBO1er) — +1.75 vs same pillar (n=4)
- [SYNTHETIC] Mere exposure effect (SaeCP2fsFS5) — +1.38 vs same pillar (n=4)
- [SYNTHETIC] Anchoring bias (SabhuHU7kxK) — +0.99 vs same pillar (n=6)
- [SYNTHETIC] New emotional social topic T9 (Tai4huHU7kx) — +0.98 vs same pillar (n=4)

## 2. What did not work

- Topic / content pillar = **decision_making** (Composite (satisfaction-weighted) score -0.48 SD, moderate confidence, n=6)
- Storytelling format = **neuroscience_explainer** (Composite (satisfaction-weighted) score -0.40 SD, moderate confidence, n=5)
- Visual approach = **animated_diagram** (Composite (satisfaction-weighted) score -0.42 SD, moderate confidence, n=8)
- Background music = **ambient_minimal** (Composite (satisfaction-weighted) score -0.27 SD, moderate confidence, n=11)

Weakest videos relative to similar videos:

- [SYNTHETIC] Marshmallow test, revisited (SajboBO1erE) — -3.11 vs same pillar · outlier, down-weighted
- [SYNTHETIC] Reciprocity (SavxKXanAN0) — -1.94 vs same pillar
- [SYNTHETIC] Choice overload (Sai4huHU7kx) — -1.91 vs same pillar · outlier, down-weighted
- [SYNTHETIC] Liking gap (SatjwJW9mzM) — -1.48 vs same pillar
- [SYNTHETIC] Affect labelling (SaaanAN0dqD) — -1.40 vs same pillar

## 3. Evidence

Effects are empirical-Bayes estimates in standard deviations of the composite score, shrunk toward the channel baseline (small samples stay near zero). *Adjusted* = ridge regression controlling for all other factors at once. These are associations, not causal proof.

| Factor | Level | n | Shrunk effect (SD) | 90% interval | Adjusted | Confidence | Caveats |
|---|---|---|---|---|---|---|---|
| Topic / content pillar | cognitive_biases | 7 | +0.43 | -0.11 … +0.81 | +0.37 | moderate | 86% of these videos are visual_approach=cinematic_stock (effect +0.36); 75% of cinematic_stock videos use this content_pillar; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | unusual_behaviour | 2 | +0.24 | -0.43 … +0.74 | +0.29 | insufficient data | only 2 video(s); minimum is 4; 100% of these videos are visual_approach=original_animation (effect +0.16); 20% of original_animation videos use this content_pillar; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | attention_perception | 2 | +0.16 | -0.50 … +0.67 | +0.07 | insufficient data ⚠ confounded? | only 2 video(s); minimum is 4; 100% of these videos are visual_approach=original_animation (effect +0.16); 20% of original_animation videos use this content_pillar; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | psych_experiments | 5 | +0.10 | -0.49 … +0.54 | +0.24 | no clear difference | 1 outlier(s) down-weighted; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | neuroscience | 1 | +0.08 | -0.63 … +0.62 | -0.05 | insufficient data | only 1 video(s); minimum is 4; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | science_experiments | 2 | +0.06 | -0.60 … +0.57 | +0.03 | insufficient data | only 2 video(s); minimum is 4; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | human_behaviour | 1 | -0.02 | -0.72 … +0.53 | +0.02 | insufficient data | only 1 video(s); minimum is 4; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | misconceptions | 1 | -0.03 | -0.73 … +0.52 | -0.06 | insufficient data | only 1 video(s); minimum is 4; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | memory_perception | 5 | -0.13 | -0.71 … +0.29 | -0.11 | no clear difference | entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | emotional_social | 5 | -0.15 | -0.74 … +0.28 | -0.01 | no clear difference ⚠ confounded? | 1 outlier(s) down-weighted; effect shrinks or reverses after adjusting for other factors (adjusted -0.01); 60% of these videos are music_style=ambient_minimal (effect -0.27); 27% of ambient_minimal videos use this content_pillar; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | social_psychology | 5 | -0.18 | -0.76 … +0.24 | -0.22 | low ⚠ confounded? | 60% of these videos are duration_bucket=50_60s (effect -0.20); 23% of 50_60s videos use this content_pillar; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Topic / content pillar | decision_making | 6 | -0.48 | -1.05 … -0.07 | -0.57 | moderate | 1 outlier(s) down-weighted; entangled with visual_approach (V=0.59), music_style (V=0.64) |
| Duration | 40_49s | 15 | +0.18 | -0.26 … +0.46 | +0.13 | low | — |
| Duration | under_30s | 4 | +0.13 | -0.47 … +0.57 | +0.17 | no clear difference | — |
| Duration | 30_39s | 10 | -0.10 | -0.60 … +0.25 | -0.07 | no clear difference | 1 outlier(s) down-weighted |
| Duration | 50_60s | 13 | -0.20 | -0.68 … +0.11 | -0.23 | low | 2 outlier(s) down-weighted |
| Editing rhythm | fast_rhythm | 10 | +0.08 | -0.42 … +0.42 | +0.08 | no clear difference | 1 outlier(s) down-weighted |
| Editing rhythm | moderate_rhythm | 14 | +0.05 | -0.40 … +0.35 | +0.02 | no clear difference | 1 outlier(s) down-weighted |
| Editing rhythm | calm_rhythm | 18 | -0.09 | -0.51 … +0.17 | -0.10 | no clear difference | 1 outlier(s) down-weighted |
| Hook | relatable_situation | 11 | +0.34 | -0.14 … +0.67 | +0.36 | moderate | — |
| Hook | unexpected_fact | 4 | +0.10 | -0.50 … +0.54 | +0.16 | no clear difference | — |
| Hook | contradiction | 5 | +0.03 | -0.57 … +0.46 | -0.05 | no clear difference ⚠ confounded? | 1 outlier(s) down-weighted; 60% of these videos are content_pillar=cognitive_biases (effect +0.43); 43% of cognitive_biases videos use this hook_type |
| Hook | experiment_opening | 5 | +0.01 | -0.58 … +0.44 | +0.16 | no clear difference | 1 outlier(s) down-weighted |
| Hook | curiosity | 11 | -0.11 | -0.59 … +0.21 | -0.06 | no clear difference | — |
| Hook | question | 4 | -0.26 | -0.86 … +0.19 | -0.30 | low | 75% of these videos are storytelling_format=practical_insight (effect -0.23); 60% of practical_insight videos use this hook_type |
| Hook | story_opening | 2 | -0.37 | -1.06 … +0.16 | -0.28 | insufficient data ⚠ confounded? | only 2 video(s); minimum is 4; 1 outlier(s) down-weighted; 100% of these videos are storytelling_format=neuroscience_explainer (effect -0.40); 40% of neuroscience_explainer videos use this hook_type; 100% of these videos are visual_approach=animated_diagram (effect -0.42); 25% of animated_diagram videos use this hook_type; 100% of these videos are music_style=ambient_minimal (effect -0.27); 18% of ambient_minimal videos use this hook_type; 100% of these videos are duration_bucket=50_60s (effect -0.20); 15% of 50_60s videos use this hook_type |
| Background music | soft_piano | 11 | +0.31 | -0.17 … +0.63 | +0.25 | moderate | entangled with content_pillar (V=0.64) |
| Background music | none | 4 | +0.06 | -0.55 … +0.50 | +0.15 | no clear difference | entangled with content_pillar (V=0.64) |
| Background music | low_pulse | 16 | -0.06 | -0.51 … +0.22 | -0.21 | no clear difference | 2 outlier(s) down-weighted; entangled with content_pillar (V=0.64) |
| Background music | ambient_minimal | 11 | -0.27 | -0.76 … +0.06 | -0.19 | moderate | 1 outlier(s) down-weighted; entangled with content_pillar (V=0.64) |
| Narration pace | fast | 10 | +0.00 | -0.51 … +0.37 | -0.05 | no clear difference | 3 outlier(s) down-weighted |
| Narration pace | natural | 32 | -0.00 | -0.35 … +0.19 | +0.05 | no clear difference | — |
| Storytelling format | bias_demonstration | 8 | +0.15 | -0.37 … +0.51 | +0.25 | low | — |
| Storytelling format | myth_vs_evidence | 8 | +0.13 | -0.40 … +0.50 | +0.06 | no clear difference ⚠ confounded? | 1 outlier(s) down-weighted; 62% of these videos are duration_bucket=40_49s (effect +0.18); 33% of 40_49s videos use this storytelling_format |
| Storytelling format | real_life_scenario | 5 | +0.12 | -0.45 … +0.54 | -0.01 | no clear difference ⚠ confounded? | effect shrinks or reverses after adjusting for other factors (adjusted -0.01) |
| Storytelling format | experiment_story | 6 | +0.12 | -0.44 … +0.52 | +0.24 | no clear difference | — |
| Storytelling format | misconception | 3 | +0.08 | -0.54 … +0.56 | +0.05 | insufficient data ⚠ confounded? | only 3 video(s); minimum is 4; 67% of these videos are visual_approach=original_animation (effect +0.16); 20% of original_animation videos use this storytelling_format |
| Storytelling format | unexpected_behaviour | 2 | -0.12 | -0.78 … +0.39 | -0.10 | insufficient data | only 2 video(s); minimum is 4 |
| Storytelling format | practical_insight | 5 | -0.23 | -0.81 … +0.19 | -0.19 | low ⚠ confounded? | 60% of these videos are hook_type=question (effect -0.26); 75% of question videos use this storytelling_format |
| Storytelling format | neuroscience_explainer | 5 | -0.40 | -1.01 … +0.05 | -0.29 | moderate | 2 outlier(s) down-weighted; 80% of these videos are visual_approach=animated_diagram (effect -0.42); 50% of animated_diagram videos use this storytelling_format; 60% of these videos are music_style=ambient_minimal (effect -0.27); 27% of ambient_minimal videos use this storytelling_format; 60% of these videos are duration_bucket=50_60s (effect -0.20); 23% of 50_60s videos use this storytelling_format |
| Subtitle style | phrase_based | 19 | +0.03 | -0.39 … +0.28 | +0.05 | no clear difference | 1 outlier(s) down-weighted |
| Subtitle style | keyword_emphasis | 23 | -0.02 | -0.41 … +0.21 | -0.05 | no clear difference | 2 outlier(s) down-weighted |
| Visual approach | cinematic_stock | 8 | +0.36 | -0.16 … +0.72 | +0.15 | moderate ⚠ confounded? | 75% of these videos are content_pillar=cognitive_biases (effect +0.43); 86% of cognitive_biases videos use this visual_approach; entangled with content_pillar (V=0.59) |
| Visual approach | original_animation | 10 | +0.16 | -0.33 … +0.50 | +0.28 | low | entangled with content_pillar (V=0.59) |
| Visual approach | human_focused_scenes | 7 | -0.04 | -0.59 … +0.35 | -0.07 | no clear difference | 1 outlier(s) down-weighted; entangled with content_pillar (V=0.59) |
| Visual approach | kinetic_typography | 3 | -0.04 | -0.67 … +0.43 | -0.04 | insufficient data | only 3 video(s); minimum is 4; entangled with content_pillar (V=0.59) |
| Visual approach | minimalist | 6 | -0.12 | -0.67 … +0.28 | -0.02 | no clear difference ⚠ confounded? | effect shrinks or reverses after adjusting for other factors (adjusted -0.02); 67% of these videos are music_style=ambient_minimal (effect -0.27); 36% of ambient_minimal videos use this visual_approach; entangled with content_pillar (V=0.59) |
| Visual approach | animated_diagram | 8 | -0.42 | -0.96 … -0.03 | -0.29 | moderate | 2 outlier(s) down-weighted; 62% of these videos are duration_bucket=50_60s (effect -0.20); 38% of 50_60s videos use this visual_approach; entangled with content_pillar (V=0.59) |

### Why might the difference exist?

- Retention curves: viewers leave 2.2x faster during explanation segments than during examples.
- cognitive_biases keeps an adjusted effect of +0.37 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- relatable_situation keeps an adjusted effect of +0.36 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- soft_piano keeps an adjusted effect of +0.25 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- Apparent effect of story_opening (Hook) is probably explained by other choices made at the same time: only 2 video(s); minimum is 4; 1 outlier(s) down-weighted; 100% of these videos are storytelling_format=neuroscience_explainer (effect -0.40); 40% of neuroscience_explainer videos use this hook_type; 100% of these videos are visual_approach=animated_diagram (effect -0.42); 25% of animated_diagram videos use this hook_type; 100% of these videos are music_style=ambient_minimal (effect -0.27); 18% of ambient_minimal videos use this hook_type; 100% of these videos are duration_bucket=50_60s (effect -0.20); 15% of 50_60s videos use this hook_type.
- Apparent effect of practical_insight (Storytelling format) is probably explained by other choices made at the same time: 60% of these videos are hook_type=question (effect -0.26); 75% of question videos use this storytelling_format.
- Apparent effect of cinematic_stock (Visual approach) is probably explained by other choices made at the same time: 75% of these videos are content_pillar=cognitive_biases (effect +0.43); 86% of cognitive_biases videos use this visual_approach; entangled with content_pillar (V=0.59).

## 4. What changed in the strategy

- **L1** `preferences.content_pillars.weights` — evidence-weighted reprioritisation: cognitive_biases +0.64, decision_making -0.78
- **L1** `preferences.hook_types.weights` — evidence-weighted reprioritisation: relatable_situation +0.34
- **L1** `preferences.storytelling_formats.weights` — evidence-weighted reprioritisation: neuroscience_explainer -0.40
- **L1** `preferences.visual_approaches.weights` — evidence-weighted reprioritisation: animated_diagram -0.70
- **L1** `preferences.music_styles.weights` — evidence-weighted reprioritisation: soft_piano +0.31, ambient_minimal -0.27
- **L1** `preferences.script_guidelines` — viewers leave 2.2x faster during explanation segments than during examples -> shorter explanations, examples earlier
- **L2** `experiments` — experiment roster updated (started: none; proposals checked/queued: EXP-002)
- **L1** `content_calendar` — calendar regenerated from current weights (with exploration slots)

## 5. What should be tested next

- **Running** EXP-001 Curiosity vs relatable-situation hook: curiosity vs relatable_situation — Opening on a specific everyday situation stops more viewers than an abstract curiosity hook.
- Queued EXP-002 Cinematic stock vs original animation (seed)
- Queued EXP-003 Faster vs natural conversational narration (seed)
- Queued EXP-004 40s vs 55s storytelling (seed)
- Queued EXP-005 Phrase subtitles vs keyword emphasis (seed)

## 6. What the system still does not know

- Topic / content pillar: too few videos to judge science_experiments, attention_perception, human_behaviour, unusual_behaviour, misconceptions, neuroscience.
- Topic / content pillar: apparent effect of emotional_social, social_psychology, attention_perception may be caused by other factors.
- Hook: too few videos to judge story_opening.
- Hook: apparent effect of contradiction, story_opening may be caused by other factors.
- Storytelling format: too few videos to judge unexpected_behaviour, misconception.
- Storytelling format: apparent effect of practical_insight, myth_vs_evidence, real_life_scenario, misconception may be caused by other factors.
- Visual approach: too few videos to judge kinetic_typography.
- Visual approach: apparent effect of minimalist, cinematic_stock may be caused by other factors.

## The five questions

**What are viewers responding to?**

- Topic / content pillar = **cognitive_biases** (Composite (satisfaction-weighted) score +0.43 SD, moderate confidence, n=7)
- Hook = **relatable_situation** (Composite (satisfaction-weighted) score +0.34 SD, moderate confidence, n=11)
- Background music = **soft_piano** (Composite (satisfaction-weighted) score +0.31 SD, moderate confidence, n=11)

**What are viewers ignoring?**

- Topic / content pillar = **decision_making** (Composite (satisfaction-weighted) score -0.48 SD, moderate confidence, n=6)
- Storytelling format = **neuroscience_explainer** (Composite (satisfaction-weighted) score -0.40 SD, moderate confidence, n=5)
- Visual approach = **animated_diagram** (Composite (satisfaction-weighted) score -0.42 SD, moderate confidence, n=8)
- Background music = **ambient_minimal** (Composite (satisfaction-weighted) score -0.27 SD, moderate confidence, n=11)

**Why might the difference exist?**

- Retention curves: viewers leave 2.2x faster during explanation segments than during examples.
- cognitive_biases keeps an adjusted effect of +0.37 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- relatable_situation keeps an adjusted effect of +0.36 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- soft_piano keeps an adjusted effect of +0.25 after controlling for the other factors — consistent with a real contribution, but still an association, not proof of cause.
- Apparent effect of story_opening (Hook) is probably explained by other choices made at the same time: only 2 video(s); minimum is 4; 1 outlier(s) down-weighted; 100% of these videos are storytelling_format=neuroscience_explainer (effect -0.40); 40% of neuroscience_explainer videos use this hook_type; 100% of these videos are visual_approach=animated_diagram (effect -0.42); 25% of animated_diagram videos use this hook_type; 100% of these videos are music_style=ambient_minimal (effect -0.27); 18% of ambient_minimal videos use this hook_type; 100% of these videos are duration_bucket=50_60s (effect -0.20); 15% of 50_60s videos use this hook_type.
- Apparent effect of practical_insight (Storytelling format) is probably explained by other choices made at the same time: 60% of these videos are hook_type=question (effect -0.26); 75% of question videos use this storytelling_format.
- Apparent effect of cinematic_stock (Visual approach) is probably explained by other choices made at the same time: 75% of these videos are content_pillar=cognitive_biases (effect +0.43); 86% of cognitive_biases videos use this visual_approach; entangled with content_pillar (V=0.59).

**What should we change in the next videos?**

- preferences.content_pillars.weights: evidence-weighted reprioritisation: cognitive_biases +0.64, decision_making -0.78
- preferences.hook_types.weights: evidence-weighted reprioritisation: relatable_situation +0.34
- preferences.storytelling_formats.weights: evidence-weighted reprioritisation: neuroscience_explainer -0.40
- preferences.visual_approaches.weights: evidence-weighted reprioritisation: animated_diagram -0.70
- preferences.music_styles.weights: evidence-weighted reprioritisation: soft_piano +0.31, ambient_minimal -0.27
- preferences.script_guidelines: viewers leave 2.2x faster during explanation segments than during examples -> shorter explanations, examples earlier
- experiments: experiment roster updated (started: none; proposals checked/queued: EXP-002)
- content_calendar: calendar regenerated from current weights (with exploration slots)

**How can we improve without sacrificing originality, accuracy or monetization suitability?**

- All changes are bounded Level-1 reweights; no level is ever removed automatically and safeguards are protected fields.
- Winning styles are varied, not copied (originality engine rejects repeated sequences, hooks and rewrites).
- Every planned video still passes research, advertiser, copyright, disclosure and editorial gates before render.

