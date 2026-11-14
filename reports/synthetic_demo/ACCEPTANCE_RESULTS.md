# Self-learning acceptance test — SYNTHETIC DATA

> **Every number in this file comes from a simulated dataset with a known, hand-written ground truth (simulation/synthetic_data.py). It is NOT The Hidden Mind's real performance.** Real learning starts once real videos are registered and their analytics collected; the synthetic database lives only in simulation/output/ and is never mixed with real data.

Studio CSV import (Studio-only 'viewed vs swiped away'): 21 rows imported, columns mapped: video_id, title, published_at, views, shown_in_feed, viewed_rate

## Results

### ✅ 1. Identifies patterns

pillar ranking [('cognitive_biases', 0.45), ('classic_experiments', 0.01), ('memory_and_learning', -0.06), ('social_psychology', -0.1), ('emotions_and_behaviour', -0.17), ('everyday_decision_making', -0.24)]; actionable=[('content_pillar', 'cognitive_biases'), ('duration_bucket', '50_60s'), ('music_style', 'ambient_minimal'), ('music_style', 'soft_piano'), ('visual_approach', 'animated_diagram')]

### ✅ 2. Distinguishes high and low performers

true latent quality of system's top-6 = +1.36, bottom-6 = -1.86; viral outlier SaoKXanAN0d flagged and down-weighted

### ✅ 3. Accounts for limited samples

story_opening n=2 raw -2.16 -> shrunk -0.50, 'insufficient data', weight 0.143->0.143; largest pillar weight step 0.066 (cap 0.07)

### ✅ 4. Identifies uncertain / confounded conclusions

cinematic_stock raw +0.56, shrunk +0.37, adjusted +0.20, confounded=True, caveats=['1 outlier(s) down-weighted', '86% of these videos are content_pillar=cognitive_biases (effect +0.45); 86% of cognitive_biases videos use this visual_approach']; 8 open unknowns listed

### ✅ 5. Updates strategy

v1 -> v2, 8 changes; pillar weights now {"cognitive_biases": 0.233, "social_psychology": 0.1534, "memory_and_learning": 0.1534, "emotions_and_behaviour": 0.1534, "classic_experiments": 0.1534, "everyday_decision_making": 0.1534}

### ✅ 6. Selects a different future content mix

total-variation shift {"content_pillar": 0.05, "hook_type": 0.0, "storytelling_format": 0.0, "visual_approach": 0.085}; cognitive_biases 16%->21%, everyday_decision_making 13%->12% (reduced, never removed)

### ✅ 7. Preserves monetization & originality constraints

ok: protected fields unchanged by learning; ok: engine cannot relax safeguards; ok: forbidden experiment variable refused; ok: unapproved voice refused; ok: no pillar removed; floors respected; ok: well-sourced original script -> needs_review (human disclosure decision); ok: good script completes render -> human review -> approved_for_upload; ok: 'dark psychology manipulation' script -> rejected; ok: superficial rewrite -> rejected (similarity 97%); ok: rejected script cannot be rendered

### ✅ Loop closes: later cycles learn from videos planned by the updated strategy

phase 2-3 pillar mix {'everyday_decision_making': 2, 'emotions_and_behaviour': 5, 'cognitive_biases': 3, 'memory_and_learning': 4, 'social_psychology': 3, 'classic_experiments': 1}; experiments: EXP-001 extended (P(variant better)=0.78, n=6+6); EXP-001 concluded -> inconclusive (P(variant better)=0.84, n=9+9); strategy v4

### ✅ Strategy rollback

v4 -> restored v1 as v5 -> restored v4 as v6; 6 versions kept

## Content mix: before vs after learning (share of 400 simulated planning draws)

| Dimension | Level | Before (uniform v1) | After cycle 1 |
|---|---|---|---|
| content_pillar | classic_experiments | 14.2% | 12.8% |
| content_pillar | cognitive_biases | 16.0% | 21.0% |
| content_pillar | emotions_and_behaviour | 18.5% | 16.5% |
| content_pillar | everyday_decision_making | 12.8% | 12.5% |
| content_pillar | memory_and_learning | 20.5% | 19.5% |
| content_pillar | social_psychology | 18.0% | 17.8% |
| hook_type | contradiction | 17.0% | 17.0% |
| hook_type | curiosity | 13.2% | 13.2% |
| hook_type | experiment_opening | 14.8% | 14.8% |
| hook_type | question | 11.2% | 11.2% |
| hook_type | relatable_situation | 14.8% | 14.8% |
| hook_type | story_opening | 14.0% | 14.0% |
| hook_type | unexpected_fact | 15.0% | 15.0% |
| storytelling_format | concept_explanation | 22.2% | 22.2% |
| storytelling_format | experiment_narrative | 16.5% | 16.5% |
| storytelling_format | myth_vs_evidence | 16.8% | 16.8% |
| storytelling_format | practical_insight | 16.0% | 16.0% |
| storytelling_format | real_world_example | 13.8% | 13.8% |
| storytelling_format | story_driven | 14.8% | 14.8% |
| visual_approach | animated_diagram | 18.8% | 10.2% |
| visual_approach | cinematic_stock | 15.2% | 16.2% |
| visual_approach | human_focused_scenes | 18.2% | 19.0% |
| visual_approach | kinetic_typography | 15.2% | 19.0% |
| visual_approach | minimalist | 16.5% | 18.2% |
| visual_approach | original_animation | 16.0% | 17.2% |

## Strategy changes in cycle 1

- L1 `learning_phase` — 30 videos with a 7d snapshot
- L1 `preferences.content_pillars.weights` — evidence-weighted reprioritisation: cognitive_biases +0.70
- L1 `preferences.visual_approaches.weights` — evidence-weighted reprioritisation: animated_diagram -0.86
- L1 `preferences.music_styles.weights` — evidence-weighted reprioritisation: soft_piano +0.34, ambient_minimal -0.37
- L1 `preferences.script_guidelines` — viewers leave 2.3x faster during explanation segments than during examples -> shorter explanations, examples earlier
- L1 `underexplored_topics` — explore within high-performing pillars
- L2 `experiments` — experiment roster updated (started: EXP-001; proposals checked/queued: EXP-001, EXP-002, EXP-003, EXP-004, EXP-005)
- L1 `content_calendar` — calendar regenerated from current weights (with exploration slots)

## Strategy changes in cycle 2

- L1 `preferences.content_pillars.weights` — evidence-weighted reprioritisation: cognitive_biases +0.78, emotions_and_behaviour -0.26, everyday_decision_making -0.48
- L1 `preferences.hook_types.weights` — evidence-weighted reprioritisation: relatable_situation +0.32
- L1 `preferences.storytelling_formats.weights` — evidence-weighted reprioritisation: experiment_narrative +0.43, myth_vs_evidence +0.41, concept_explanation -0.80
- L1 `preferences.visual_approaches.weights` — evidence-weighted reprioritisation: original_animation +0.13, animated_diagram -0.71
- L1 `preferences.music_styles.weights` — evidence-weighted reprioritisation: soft_piano +0.34
- L1 `preferences.script_guidelines` — viewers leave 2.3x faster during explanation segments than during examples -> shorter explanations, examples earlier
- L1 `underexplored_topics` — explore within high-performing pillars
- L2 `experiments` — experiment roster updated (started: EXP-002; proposals checked/queued: EXP-002)
- L1 `content_calendar` — calendar regenerated from current weights (with exploration slots)

Reports: `cycle1/` (after 30 videos) and the top-level files (after 42 videos) in this folder; `dashboard.html` opens locally in any browser.
