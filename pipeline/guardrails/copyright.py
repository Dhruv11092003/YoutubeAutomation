"""Copyright & licence ledger checks. Every asset used must have a recorded, allowed licence."""
from __future__ import annotations

from ..db import Database


def check_copyright(db: Database, cfg: dict, manifest: dict) -> dict:
    allowed = set(cfg["monetization"]["allowed_licenses"])
    for a in manifest.get("assets", []):  # record anything the production declared
        if not db.get_asset(a["asset_id"]):
            db.record_asset(a)
    used = {aid for s in manifest.get("segments", []) for aid in s.get("visual", {}).get("asset_ids", [])}
    used |= set(manifest.get("audio_asset_ids", []))
    issues, records, attributions = [], [], []
    for aid in sorted(used):
        a = db.get_asset(aid)
        if not a:
            issues.append({"severity": "reject", "code": "unrecorded_asset", "detail": f"{aid} has no licence record"})
            continue
        records.append(a)
        lic = (a.get("license") or "").lower()
        if a["is_original_generated"]:
            if not lic:
                lic = "original"
        if lic not in allowed:
            issues.append({"severity": "reject", "code": "disallowed_license",
                           "detail": f"{aid} ({a['asset_type']} from {a.get('source')}) licence '{lic or 'unknown'}' not allowed"})
        if a["attribution_required"]:
            if not a.get("attribution_text"):
                issues.append({"severity": "reject", "code": "missing_attribution", "detail": f"{aid} requires attribution text"})
            else:
                attributions.append(a["attribution_text"])
        if a["asset_type"] in ("music", "sfx") and not a.get("license_url") and not a["is_original_generated"]:
            issues.append({"severity": "review", "code": "music_license_proof",
                           "detail": f"{aid}: keep a link/receipt proving the {a['asset_type']} licence"})
    desc = manifest.get("description", "")
    for t in attributions:
        if t not in desc:
            issues.append({"severity": "reject", "code": "attribution_not_in_description",
                           "detail": f"required attribution missing from description: {t[:80]}"})
    return {"assets_checked": len(used), "records": records, "required_attributions": attributions,
            "issues": issues, "passed": not any(i["severity"] == "reject" for i in issues)}
