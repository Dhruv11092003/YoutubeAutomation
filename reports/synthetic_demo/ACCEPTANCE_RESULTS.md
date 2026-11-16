# Self-learning acceptance test — SYNTHETIC DATA

> **Every number in this file comes from a simulated dataset with a known, hand-written ground truth (simulation/synthetic_data.py). It is NOT The Hidden Mind's real performance.** Real learning starts once real videos are registered and their analytics collected; the synthetic database lives only in simulation/output/ and is never mixed with real data.

Studio CSV import (Studio-only 'viewed vs swiped away'): 21 rows imported, columns mapped: video_id, title, published_at, views, shown_in_feed, viewed_rate

## Results

### ✅ 1. Identifies patterns

pillar ranking [('cognitive_biases', 0.45), ('psych_experiments', 0.01), ('memory_perception', -0.06), ('social_psychology', -0.1), ('emotional_social', -0.17), ('decision_making', -0.24)]; actionable=[('content_pillar', 'cognitive_biases'), ('duration_bucket', '50_60s'), ('music_style', 'ambient_minimal'), ('music_style', 'soft_piano'), ('visual_approach', 'animated_diagram')]

### ✅ 2. Distinguishes high and low performers

true latent quality of system's top-6 = +1.36, bottom-6 = -1.86; viral outlier SaoKXanAN0d flagged and down-weighted

### ✅ 3. Accounts for limited samples

story_opening n=2 raw -2.16 -> shrunk -0.50, 'insufficient data', weight 0.143->0.143; largest pillar weight step 0.024 (cap 0.07)

### ✅ 4. Identifies uncertain / confounded conclusions

cinematic_stock raw +0.56, shrunk +0.37, adjusted +0.20, confounded=True, caveats=['1 outlier(s) down-weighted', '86% of these videos are content_pillar=cognitive_biases (effect +0.45); 86% of cognitive_biases videos use this visual_approach']; 8 open unknowns listed

### ✅ 5. Updates strategy

v1 -> v2, 8 changes; pillar weights now {"cognitive_biases": 0.074, "social_psychology": 0.0487, "human_behaviour": 0.0487, "neuroscience": 0.0487, "relationships": 0.0487, "behavioural_economics": 0.0487, "psych_experiments": 0.0487, "memory_perception": 0.0487, "habits_productivity": 0.0487, "decision_making": 0.0487, "misconceptions": 0.0487, "unusual_behaviour": 0.0487, "attention_perception": 0.0487, "emotional_social": 0.0487, "body_mechanics": 0.0487, "body_myths": 0.0487, "senses_sleep": 0.0487, "everyday_physics": 0.0487, "science_experiments": 0.0487, "hidden_science": 0.0487}

### ✅ 6. Selects a different future content mix

total-variation shift {"content_pillar": 0.055, "hook_type": 0.0, "storytelling_format": 0.0, "visual_approach": 0.085}; cognitive_biases 5%->6%, decision_making 6%->6% (reduced, never removed)

### ✅ 7. Preserves monetization & originality constraints

ok: protected fields unchanged by learning; ok: engine cannot relax safeguards; ok: forbidden experiment variable refused; ok: unapproved voice refused; ok: no pillar removed; floors respected; ok: well-sourced original script -> needs_review (human disclosure decision); ok: good script completes render -> human review -> approved_for_upload; ok: 'dark psychology manipulation' script -> rejected; ok: superficial rewrite -> rejected (similarity 97%); ok: rejected script cannot be rendered

### ✅ Loop closes: later cycles learn from videos planned by the updated strategy

phase 2-3 pillar mix {'science_experiments': 2, 'attention_perception': 2, 'human_behaviour': 1, 'unusual_behaviour': 2, 'decision_making': 3, 'emotional_social': 1, 'misconceptions': 1, 'neuroscience': 1, 'psych_experiments': 2, 'body_myths': 1, 'relationships': 1, 'cognitive_biases': 1}; experiments: EXP-001 extended (P(variant better)=0.79, n=6+6); EXP-001 concluded -> inconclusive (P(variant better)=0.85, n=9+9); strategy v4

### ✅ Strategy rollback

v4 -> restored v1 as v5 -> restored v4 as v6; 6 versions kept

## Content mix: before vs after learning (share of 400 simulated planning draws)

| Dimension | Level | Before (uniform v1) | After cycle 1 |
|---|---|---|---|
| content_pillar | attention_perception | 7.2% | 7.2% |
| content_pillar | behavioural_economics | 5.8% | 4.8% |
| content_pillar | body_mechanics | 6.2% | 6.2% |
| content_pillar | body_myths | 3.5% | 3.2% |
| content_pillar | cognitive_biases | 5.0% | 6.5% |
| content_pillar | decision_making | 6.5% | 6.2% |
| content_pillar | emotional_social | 4.0% | 4.2% |
| content_pillar | everyday_physics | 4.8% | 5.0% |
| content_pillar | habits_productivity | 4.0% | 4.2% |
| content_pillar | hidden_science | 4.5% | 4.5% |
| content_pillar | human_behaviour | 6.0% | 5.0% |
| content_pillar | memory_perception | 6.2% | 5.0% |
| content_pillar | misconceptions | 6.2% | 6.2% |
| content_pillar | neuroscience | 3.8% | 5.0% |
| content_pillar | psych_experiments | 5.8% | 7.0% |
| content_pillar | relationships | 6.8% | 6.2% |
| content_pillar | science_experiments | 3.8% | 3.2% |
| content_pillar | senses_sleep | 3.0% | 2.8% |
| content_pillar | social_psychology | 2.8% | 3.5% |
| content_pillar | unusual_behaviour | 4.2% | 3.8% |
| hook_type | contradiction | 16.5% | 16.5% |
| hook_type | curiosity | 13.8% | 13.8% |
| hook_type | experiment_opening | 13.8% | 13.8% |
| hook_type | question | 11.0% | 11.0% |
| hook_type | relatable_situation | 15.5% | 15.5% |
| hook_type | story_opening | 14.8% | 14.8% |
| hook_type | unexpected_fact | 14.8% | 14.8% |
| storytelling_format | bias_demonstration | 10.0% | 10.0% |
| storytelling_format | experiment_story | 12.0% | 12.0% |
| storytelling_format | misconception | 14.8% | 14.8% |
| storytelling_format | myth_vs_evidence | 16.5% | 16.5% |
| storytelling_format | neuroscience_explainer | 10.8% | 10.8% |
| storytelling_format | practical_insight | 10.0% | 10.0% |
| storytelling_format | real_life_scenario | 10.2% | 10.2% |
| storytelling_format | unexpected_behaviour | 15.8% | 15.8% |
| visual_approach | animated_diagram | 18.5% | 10.0% |
| visual_approach | cinematic_stock | 15.2% | 16.2% |
| visual_approach | human_focused_scenes | 18.0% | 19.0% |
| visual_approach | kinetic_typography | 15.8% | 19.5% |
| visual_approach | minimalist | 16.2% | 17.8% |
| visual_approach | original_animation | 16.2% | 17.5% |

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

- L1 `preferences.content_pillars.weights` — evidence-weighted reprioritisation: cognitive_biases +0.67, decision_making -0.81
- L1 `preferences.hook_types.weights` — evidence-weighted reprioritisation: relatable_situation +0.35
- L1 `preferences.storytelling_formats.weights` — evidence-weighted reprioritisation: neuroscience_explainer -0.47
- L1 `preferences.visual_approaches.weights` — evidence-weighted reprioritisation: original_animation +0.17, animated_diagram -0.59
- L1 `preferences.music_styles.weights` — evidence-weighted reprioritisation: soft_piano +0.29, ambient_minimal -0.26
- L1 `preferences.script_guidelines` — viewers leave 2.2x faster during explanation segments than during examples -> shorter explanations, examples earlier
- L1 `underexplored_topics` — explore within high-performing pillars
- L2 `experiments` — experiment roster updated (started: EXP-002; proposals checked/queued: EXP-002)
- L1 `content_calendar` — calendar regenerated from current weights (with exploration slots)

Reports: `cycle1/` (after 30 videos) and the top-level files (after 42 videos) in this folder; `dashboard.html` opens locally in any browser.
