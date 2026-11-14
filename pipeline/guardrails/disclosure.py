"""AI / altered-content disclosure evaluation.

Based on YouTube's "Disclosing use of altered or synthetic content" guidance
(summary in config/policy_sources.json; re-verify periodically):
  REQUIRED when content is realistic and could be mistaken for a real person,
  place, scene or event: realistic likeness/voice of a real person, altered
  footage of real events or places, realistic depictions of events that did not happen.
  NOT REQUIRED for: AI-assisted scripts, ideas or captions; clearly unrealistic or
  animated content; minor edits such as colour correction or background blur.
The system therefore does NOT auto-disclose every AI-assisted production. Cases in
between (e.g. a realistic synthetic narrator voice, photoreal generated "people"
in illustrative scenes) are flagged for a human decision with the reasoning shown.
"""
from __future__ import annotations

from ..db import Database


def evaluate_disclosure(db: Database, manifest: dict) -> dict:
    reasons_required, reasons_review, reasons_not = [], [], []
    ai = manifest.get("ai_usage", {})
    assets = []
    for s in manifest.get("segments", []):
        for aid in s.get("visual", {}).get("asset_ids", []):
            a = db.get_asset(aid) or next((x for x in manifest.get("assets", []) if x.get("asset_id") == aid), None)
            if a:
                assets.append(a)
    for a in assets:
        if a.get("is_realistic_synthetic") and a.get("depicts_real_person"):
            reasons_required.append(f"{a['asset_id']}: realistic synthetic depiction of a real person")
        elif a.get("is_realistic_synthetic") and a.get("depicts_real_event"):
            reasons_required.append(f"{a['asset_id']}: realistic synthetic/altered depiction of a real event or place")
        elif a.get("is_realistic_synthetic"):
            reasons_review.append(f"{a['asset_id']}: photorealistic generated scene — disclose if a viewer could take it "
                                  "as real footage of a real scene")
    voice = ai.get("voice")
    if voice == "clone_of_real_person":
        reasons_required.append("narration clones the voice of a real, identifiable person")
    elif voice == "synthetic_realistic":
        reasons_review.append("realistic synthetic narrator voice (not a real person) — YouTube lists synthetically "
                              "generating a person's voice to narrate as an example; decide and record the decision")
    if ai.get("script") in ("ai_assisted", "ai_drafted"):
        reasons_not.append("AI used for script assistance (productivity use; no disclosure required)")
    if any(a.get("asset_type") == "animation" for a in assets):
        reasons_not.append("animated / clearly non-realistic visuals")
    if reasons_required:
        status = "required"
    elif reasons_review:
        status = "human_decision"
    else:
        status = "not_required"
    return {"status": status, "required_because": reasons_required, "review_because": reasons_review,
            "not_required_because": reasons_not,
            "note": "Use YouTube Studio's 'Altered or synthetic content' setting when status is 'required'."}
