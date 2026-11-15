# Monetization, originality and accuracy safeguards

The goal is long-term YouTube Partner Program eligibility and advertiser suitability, not short-term views.
**No score in this system guarantees monetization or advertiser approval** — they are internal screening only.
The safeguards are protected strategy fields: the self-learning engine cannot weaken them, however well risky content
might perform (enforced in code: `strategy_manager.protected_diff`).

## Policy basis (re-verify every 30 days: `python hiddenmind.py policy-check --fetch`)
* **Inauthentic content** (renamed from "repetitious content", July 15 2025): mass-produced or repetitive content —
  e.g. one template with minimal variation, slideshows without meaningful narration or educational value — is not
  eligible for monetization, channel-wide.
* **Reused content**: content without significant original commentary or modification.
* **Advertiser-friendly guidelines**: violence, shocking content, sensitive events, harmful acts, controversial issues,
  self-harm and eating disorders, profanity -> limited or no ads.
* **Altered or synthetic content disclosure**: required for realistic content a viewer could mistake for a real
  person, place, scene or event (incl. a synthetically generated voice of a realistic person narrating); not required for
  AI-assisted scripts, clearly animated/unrealistic content, or minor edits.
* **Copyright**: only licensed or original media.

## How each risk is controlled
| Risk | Control | Where |
|---|---|---|
| Mass-produced / repetitive | semantic similarity of topic, hook, script, examples and conclusion vs every past video; structure repetition; motion-template sequence repetition; footage reuse across videos; slideshow detection; per-video brand variation | `topic_history`, `originality_checker`, `editorial_review`, `guardrails/originality`, `brand_system` |
| No editorial value | 8-question editor rubric + measurable anti-slop checks; required interpretation and takeaway; >=35% original explanatory graphics | `editorial_review`, `storyboard` |
| Fabricated or wrong facts | DOI verified on Crossref; supporting quote must appear verbatim in the abstract; numbers must appear in the source; causal wording blocked for correlational studies; contested findings need caveats; uncited factual sentences flagged | `evidence_validator`, `fact_checker`, `guardrails/research` |
| Mental-health harm / diagnosis | diagnostic-language and medical-claim blocks; non-diagnostic framing required; 988 line added to descriptions of sensitive topics; high-sensitivity topics need human approval | `guardrails/advertiser`, `guardrails/research`, `metadata`, `topic_selector` |
| Manipulation advice / harassment | hard rejection unless clearly educational counter-framing | `guardrails/advertiser` |
| Copyright | asset licence ledger (Pexels/Pixabay licences, Wikimedia PD/CC0/CC-BY only); original score + SFX + graphics; attribution lines auto-added to descriptions; per-video asset manifest | `asset_manager`, `visual_retriever`, `guardrails/copyright` |
| AI disclosure | evaluated per video; not applied blindly. Narrator-voice policy is decided once by you in `channel.json`; until decided every video goes to review | `guardrails/disclosure`, `monetization_guard` |
| Clickbait | title rules (no caps, no "you won't believe", honest), banned hype phrases | `metadata`, `scriptwriter` |

## Routing
* **ready_to_upload**: QC score >= 85, no critical QC failure, monetization guard `approved`.
* **needs_review**: anything else that is not fatal. The reasons are listed in upload.txt.
* **failed_generations**: unverifiable central claim, no credible sources, or a crash.

## What the system will not do, ever
Publish to YouTube, use unlicensed media, relax research rules for views, present diagnoses, give manipulation
instructions, clone or imitate a real person's voice, or turn on paid services without your approval.
