"""Monetization & originality protection engine — the pre-render gate.

The risk score is an INTERNAL screening tool. It never guarantees YouTube Partner
Program eligibility or advertiser approval; YouTube makes those decisions.
These safeguards are protected strategy fields and can never be relaxed by the
learning engine, however many views risky content might get.

Routing
  rejected            any hard 'reject' issue (fabrication risk, unlicensed asset, rewrite...)
  needs_revision      editorial (anti-slop) issues — fix the script, then re-run
  needs_review        unresolved high-risk or human-judgement items
  approved_for_render everything passed; human review still happens after render
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

from ..db import Database
from .advertiser import check_advertiser
from .copyright import check_copyright
from .disclosure import evaluate_disclosure
from .editorial import review_editorial
from .originality import check_originality
from .research import check_research


def review_production(db: Database, cfg: dict, strategy: dict, production_id: str, manifest: dict) -> dict:
    mc = cfg["monetization"]
    orig = check_originality(db, cfg, manifest, production_id)
    research = check_research(manifest)
    adv = check_advertiser(manifest)
    copy_ = check_copyright(db, cfg, manifest)
    disc = evaluate_disclosure(db, manifest)
    edit = review_editorial(manifest, strategy, cfg)

    risk = adv["risk_points"]
    risk += sum(15 if i["severity"] == "reject" else 5 for i in orig["issues"])
    risk += sum(15 if i["severity"] == "reject" else 4 for i in research["issues"])
    risk += sum(20 if i["severity"] == "reject" else 5 for i in copy_["issues"])
    risk += 10 if disc["status"] == "human_decision" else 0
    risk = min(100, risk)

    all_issues = [("originality", i) for i in orig["issues"]] + [("research", i) for i in research["issues"]] + \
                 [("advertiser", i) for i in adv["issues"]] + [("copyright", i) for i in copy_["issues"]]
    rejects = [x for x in all_issues if x[1]["severity"] == "reject"]
    reviews = [x for x in all_issues if x[1]["severity"] == "review"]
    if rejects or risk >= mc["reject_risk_score"]:
        route = "rejected"
    elif edit["issues"]:
        route = "needs_revision"
    elif reviews or risk >= mc["needs_review_risk_score"] or disc["status"] == "human_decision":
        route = "needs_review"
    else:
        route = "approved_for_render"
    report = {
        "production_id": production_id, "route": route, "monetization_risk_score": risk,
        "originality": orig, "research": research, "advertiser": adv, "copyright": {k: v for k, v in copy_.items() if k != "records"},
        "copyright_records": copy_["records"], "disclosure": disc, "editorial": edit,
        "disclaimer": "Internal screening only. Not a guarantee of YouTube Partner Program eligibility or advertiser approval.",
    }
    path = write_checklist(cfg, report, manifest)
    report["checklist_path"] = str(path)
    db.upsert_production(production_id, manifest)
    db.set_production_status(production_id, route, note=f"automated review: risk {risk}",
                             editorial=edit, monetization={k: v for k, v in report.items() if k != "copyright_records"})
    return report


def _box(ok: bool | None) -> str:
    return "[x]" if ok else ("[ ]" if ok is False else "[?]")


def write_checklist(cfg: dict, r: dict, manifest: dict) -> Path:
    out = Path(cfg["reviews_dir"]) / f"{r['production_id']}_monetization_checklist.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    codes = lambda sec: {i["code"] for i in r[sec]["issues"]}  # noqa: E731
    oc, rc, ac, cc = codes("originality"), codes("research"), codes("advertiser"), codes("copyright")
    L = [f"# Monetization review checklist — {r['production_id']}", "",
         f"_{manifest.get('title', '')}_  ·  generated {date.today().isoformat()}", "",
         f"**Route:** `{r['route']}`  ·  **Internal risk score:** {r['monetization_risk_score']}/100", "",
         f"> {r['disclaimer']}", "", "## Originality (inauthentic-content protection)",
         f"- {_box('script_rewrite' not in oc and 'script_similar' not in oc)} Not a rewrite of earlier content "
         f"(max similarity {r['originality']['max_script_similarity']:.0%})",
         f"- {_box('recycled_hook' not in oc)} Hook is new (max similarity {r['originality']['max_hook_similarity']:.0%})",
         f"- {_box('topic_repeat' not in oc)} Topic not repeated without a new angle",
         f"- {_box('structure_repetition' not in oc)} Structure varies from recent videos",
         f"- {_box('repeated_footage_sequence' not in oc and 'footage_reuse' not in oc)} No recycled footage sequences",
         f"- {_box('slideshow' not in oc)} Not a generic slideshow",
         f"- {_box(bool(manifest.get('editorial_contribution')))} Meaningful editorial contribution declared: "
         f"{manifest.get('editorial_contribution', '—')}", "", "## Research integrity",
         f"- {_box(not rc & {'uncited_claim', 'unknown_source'})} Every claim cites a source",
         f"- {_box('unverified_source' not in rc)} All sources verified",
         f"- {_box('unverified_quote' not in rc)} Quotations verified",
         f"- {_box('medical_claim' not in rc)} No unsupported medical claims",
         f"- {_box('diagnostic_language' not in rc)} No diagnostic language",
         f"- {_box('overstatement' not in rc)} No overstated certainty",
         f"- {_box('unmapped_factual_sentence' not in rc)} Every factual sentence maps to a claim",
         f"- Research quality score: {r['research']['research_quality_score']:.0f}/100", "", "## Advertiser suitability"]
    for cat in ("graphic_violence", "disturbing_imagery", "sensationalised_tragedy", "harassment", "manipulation_advice",
                "self_harm_suicide", "eating_disorders", "profanity", "controversial_issues", "mental_health_topic"):
        L.append(f"- {_box(cat not in ac)} {cat.replace('_', ' ')}")
    L += ["", "## Copyright", f"- {_box(not cc)} All {r['copyright']['assets_checked']} assets licensed and recorded"]
    for a in r["copyright_records"]:
        L.append(f"  - `{a['asset_id']}` {a['asset_type']} · {a.get('source')} · {a.get('license') or 'original'}"
                 + (f" · attribution: {a['attribution_text']}" if a.get("attribution_required") else ""))
    d = r["disclosure"]
    L += ["", "## AI / altered-content disclosure", f"- Status: **{d['status']}**"]
    L += [f"  - required: {x}" for x in d["required_because"]] + [f"  - decide: {x}" for x in d["review_because"]] + \
         [f"  - not required: {x}" for x in d["not_required_because"]]
    L += ["", "## Editorial quality (anti-slop)", f"- Automated editorial score: {r['editorial']['editorial_score']}/100"]
    for k, v in r["editorial"]["rubric"].items():
        mark = "[?]" if v["score"] is None else _box(v["score"] >= 2)
        L.append(f"- {mark} {k.replace('_', ' ')} — {v['note']}" + (" **(human must confirm)**" if v["needs_human"] else ""))
    L += ["", "## Issues"]
    for sec in ("originality", "research", "advertiser", "copyright", "editorial"):
        for i in r[sec]["issues"]:
            L.append(f"- **{sec}/{i['severity']}** `{i['code']}` — {i['detail']}")
    L += ["", "## Human sign-off (required before upload)", "- [ ] Watched the full render", "- [ ] Voice sounds natural",
          "- [ ] Facts and sources re-checked", "- [ ] Disclosure decision recorded", "- Reviewer: ________  Date: ________"]
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    return out
