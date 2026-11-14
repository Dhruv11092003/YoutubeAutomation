"""Advertiser-suitability screening (internal heuristic, NOT a YouTube determination).

Categories follow the structure of YouTube's advertiser-friendly content guidelines
(see config/policy_sources.json). The lexicons are deliberately broad: a hit means
"a human should look", not "this is unsuitable". Educational framing of sensitive
psychology topics is allowed, but always goes to human review.
"""
from __future__ import annotations

from .text import find_phrases

CATEGORIES = {
    "graphic_violence": (25, ["blood", "gore", "gruesome", "mutilated", "stabbed", "beheaded", "torture", "massacre",
                              "dismembered", "shot dead"]),
    "disturbing_imagery": (20, ["corpse", "dead body", "autopsy", "graphic footage", "disturbing footage"]),
    "sensationalised_tragedy": (20, ["horrifying tragedy", "shocking death", "you won't believe what happened to",
                                     "most disturbing case", "terrifying true story"]),
    "harassment": (25, ["humiliate them", "destroy them", "expose this person", "doxx", "ruin their life"]),
    "manipulation_advice": (35, ["how to manipulate", "manipulate anyone", "make them obsessed", "control someone's mind",
                                 "gaslight", "dark psychology tricks", "make someone fall for you", "brainwash",
                                 "love bombing technique", "exploit their insecurities"]),
    "self_harm_suicide": (35, ["suicide", "kill yourself", "self-harm", "self harm", "cutting yourself", "overdose"]),
    "eating_disorders": (25, ["anorexia", "bulimia", "starve yourself", "pro-ana"]),
    "drugs": (15, ["get high", "microdosing guide", "how to take"]),
    "profanity": (10, ["fuck", "shit", "bitch", "asshole"]),
    "controversial_issues": (10, ["abortion", "terrorist attack", "mass shooting"]),
}

MENTAL_HEALTH_CONDITIONS = ["depression", "anxiety disorder", "ptsd", "bipolar", "schizophrenia", "adhd", "autism",
                            "ocd", "eating disorder", "borderline personality", "narcissistic personality disorder",
                            "psychopath", "sociopath", "panic disorder"]
RESPONSIBLE_FRAMING = ["not a diagnosis", "talk to a professional", "speak to a professional", "mental health professional",
                       "only a qualified", "this isn't medical advice", "not medical advice", "seek support"]


def check_advertiser(manifest: dict) -> dict:
    segments = manifest.get("segments", [])
    text = " ".join([manifest.get("title", "")] + [s.get("text", "") for s in segments]
                    + [s.get("visual", {}).get("description", "") for s in segments])
    issues, score = [], 0
    for cat, (weight, lex) in CATEGORIES.items():
        hits = find_phrases(text, lex)
        if hits:
            score += weight
            sev = "reject" if cat in ("manipulation_advice", "harassment") and not manifest.get("attributes", {}).get(
                "educational_counter_framing") else "review"
            issues.append({"severity": sev, "code": cat, "detail": f"matched: {', '.join(hits[:5])}"})
    conditions = find_phrases(text, MENTAL_HEALTH_CONDITIONS)
    if conditions:
        framed = find_phrases(text, RESPONSIBLE_FRAMING)
        score += 10 if framed else 25
        issues.append({"severity": "review", "code": "mental_health_topic",
                       "detail": f"mentions {', '.join(conditions)}; " + (
                           "responsible framing present — confirm it is not entertainment-ised" if framed else
                           "NO non-diagnostic framing found — add it and avoid presenting conditions as entertainment")})
    if manifest.get("sensitive_topic"):
        score += 10
        issues.append({"severity": "review", "code": "declared_sensitive", "detail": "production declared a sensitive topic"})
    return {"risk_points": min(100, score), "issues": issues}
