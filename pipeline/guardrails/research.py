"""Research-integrity screening.

Honest limitation: software cannot prove a claim is true. These checks guarantee
that every factual claim (study, statistic, experiment, quotation) in the script is
mapped to a source that the research stage marked as verified, and they catch
language patterns typical of fabricated or overstated psychology content. Anything
uncertain is routed to `needs_review` for a human.
"""
from __future__ import annotations

import re

from .text import find_phrases, sentences, similarity

CLAIM_TRIGGERS = re.compile(
    r"\b(\d+(\.\d+)?\s?%|\d{2,}|percent|study|studies|research|researchers|experiment|scientists|psychologists|"
    r"university|published|found that|discovered|survey|participants|data shows?)\b", re.I)
QUOTE_RE = re.compile(r"[\"“”]([^\"“”]{12,})[\"“”]")

OVERSTATEMENT = ["scientifically proven", "science proves", "proves that", "100% of", "every single person",
                 "studies show", "research shows", "experts agree", "it is a fact that", "guaranteed"]
MEDICAL = ["cure", "cures", "heal your", "treats depression", "treat anxiety", "instead of therapy", "replace medication",
           "stop taking", "detox", "rewire your brain in", "clinically proven"]
DIAGNOSTIC = ["you have adhd", "you are a narcissist", "you have depression", "you have anxiety", "you're autistic",
              "you are a psychopath", "signs you have", "means you have", "you might be a sociopath"]


def check_research(manifest: dict) -> dict:
    segments = manifest.get("segments", [])
    script = " ".join(s.get("text", "") for s in segments)
    sources = {s["id"]: s for s in manifest.get("sources", [])}
    claims = manifest.get("claims", [])
    issues: list[dict] = []

    for c in claims:
        sids = c.get("source_ids") or []
        if not sids:
            issues.append({"severity": "reject", "code": "uncited_claim", "detail": f"claim has no source: {c['text'][:90]}"})
            continue
        missing = [s for s in sids if s not in sources]
        if missing:
            issues.append({"severity": "reject", "code": "unknown_source", "detail": f"claim cites unknown source(s) {missing}"})
        unverified = [s for s in sids if s in sources and not sources[s].get("verified")]
        if unverified:
            issues.append({"severity": "review", "code": "unverified_source",
                           "detail": f"source(s) {unverified} not yet verified for: {c['text'][:80]}"})
        if c.get("type") == "quote" and not any(sources.get(s, {}).get("primary_or_reliable_quote") for s in sids):
            issues.append({"severity": "review", "code": "unverified_quote",
                           "detail": f"quotation needs a primary or reliable source: {c['text'][:80]}"})

    for sent in sentences(script):
        if CLAIM_TRIGGERS.search(sent) or QUOTE_RE.search(sent):
            if not any(similarity(sent, c["text"]) > 0.35 or c["text"].lower() in sent.lower() for c in claims):
                issues.append({"severity": "review", "code": "unmapped_factual_sentence",
                               "detail": f"sentence looks factual but maps to no cited claim: {sent[:100]}"})

    for p in find_phrases(script, OVERSTATEMENT):
        issues.append({"severity": "review", "code": "overstatement", "detail": f"overstated certainty: '{p}'"})
    for p in find_phrases(script, MEDICAL):
        issues.append({"severity": "reject", "code": "medical_claim", "detail": f"unsupported medical/treatment claim: '{p}'"})
    for p in find_phrases(script, DIAGNOSTIC):
        issues.append({"severity": "reject", "code": "diagnostic_language",
                       "detail": f"presents the channel as diagnosing viewers: '{p}'"})
    for s in sources.values():
        if s.get("retracted"):
            issues.append({"severity": "reject", "code": "retracted_source", "detail": f"source {s['id']} is retracted"})
        if s.get("replication_status") in ("failed", "contested") and not s.get("caveat_in_script"):
            issues.append({"severity": "review", "code": "replication_caveat",
                           "detail": f"source {s['id']} has {s['replication_status']} replication; script must say so"})

    score = 100.0
    for i in issues:
        score -= 30 if i["severity"] == "reject" else 8
    if not claims:
        score = min(score, 60)
        issues.append({"severity": "review", "code": "no_claims_declared",
                       "detail": "no claims declared — educational content should cite its key evidence"})
    return {"research_quality_score": max(0.0, score), "issues": issues,
            "passed": not any(i["severity"] == "reject" for i in issues)}
