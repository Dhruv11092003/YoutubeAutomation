"""Anti-AI-slop editorial quality engine.

Automated heuristics answer the parts of the editorial rubric that text analysis
can measure. Questions that need taste (is the idea genuinely interesting? does the
voice sound natural?) are marked `needs_human` and must be confirmed in the
human review step before upload. Rendering is blocked unless the automated
editorial gate passes.
"""
from __future__ import annotations

import re

from .text import content_words, find_phrases, words

GENERIC_AI_PHRASES = [
    "in today's fast-paced world", "delve", "delve into", "it's important to note", "in conclusion",
    "the human mind is a fascinating", "unlock the secrets", "the power of the mind", "a testament to",
    "navigating the complexities", "in the realm of", "embark on a journey", "tapestry", "ever wondered why",
    "have you ever wondered", "let's dive in", "let's explore", "at the end of the day", "game-changer",
    "the answer may surprise you", "plays a crucial role", "a fascinating glimpse",
]
FAKE_SUSPENSE = ["you won't believe", "what happens next will shock you", "wait for it", "the truth will shock you",
                 "nobody is talking about", "they don't want you to know", "stay till the end", "watch until the end"]
HYPE_WORDS = ["shocking", "insane", "mind-blowing", "mind blowing", "crazy", "unbelievable", "incredible", "terrifying",
              "secret", "dark truth", "mind-bending", "jaw-dropping", "life-changing"]
OBVIOUS_FACTS = ["the brain is complex", "everyone is different", "emotions are powerful", "humans are social creatures",
                 "our minds play tricks on us", "memory isn't perfect"]
INTERPRETATION_MARKERS = ["which means", "this means", "that's why", "because", "so when you", "the reason",
                          "this explains", "in other words", "which suggests", "the takeaway", "next time you"]
EMPTY_CONCLUSIONS = ["follow for more", "like and subscribe", "subscribe for more", "stay tuned", "that's it",
                     "and that's the hidden mind"]


def _specificity(text: str) -> float:
    """Concrete details per 100 words: numbers, years, named things, time/place details, quoted speech."""
    w = words(text)
    if not w:
        return 0.0
    numbers = len(re.findall(r"\b\d+(?:\.\d+)?\b", text))
    proper = len(re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-z]{2,}", text))
    concrete = len(find_phrases(text, ["minutes", "seconds", "coffee", "queue", "phone", "office", "supermarket",
                                       "meeting", "message", "exam", "receipt", "price", "menu", "lift", "train"]))
    return 100 * (numbers + 0.5 * proper + concrete) / len(w)


def review_editorial(manifest: dict, strategy: dict, cfg: dict) -> dict:
    ec = cfg["editorial"]
    sg = strategy["preferences"]["script_guidelines"]
    segments = manifest.get("segments", [])
    script = " ".join(s.get("text", "") for s in segments)
    nwords = max(1, len(words(script)))
    issues: list[dict] = []
    rubric: dict[str, dict] = {}

    generic = find_phrases(script, GENERIC_AI_PHRASES)
    suspense = find_phrases(script, FAKE_SUSPENSE)
    hype = [w for w in words(script) if w in {h.replace("-", "") for h in HYPE_WORDS} or w in HYPE_WORDS]
    hype_density = len(hype) / nwords
    obvious = find_phrases(script, OBVIOUS_FACTS)
    spec = _specificity(script)
    interp = find_phrases(script, INTERPRETATION_MARKERS)

    if len(generic) > ec["max_generic_phrase_hits"]:
        issues.append({"severity": "revise", "code": "generic_ai_voice", "detail": f"generic AI phrasing: {generic}"})
    if suspense:
        issues.append({"severity": "revise", "code": "fake_suspense", "detail": f"fake suspense: {suspense}"})
    if hype_density > ec["max_hype_word_density"]:
        issues.append({"severity": "revise", "code": "dramatic_language",
                       "detail": f"hype-word density {hype_density:.1%} ({sorted(set(hype))})"})
    if obvious:
        issues.append({"severity": "revise", "code": "obvious_facts", "detail": f"states the obvious: {obvious}"})
    if spec < ec["min_specificity_per_100_words"]:
        issues.append({"severity": "revise", "code": "not_specific",
                       "detail": f"specificity {spec:.1f}/100 words (< {ec['min_specificity_per_100_words']}); add concrete detail"})

    hook = segments[0] if segments else {}
    if hook and hook.get("end", 0) - hook.get("start", 0) > sg["hook_max_seconds"] + 0.5:
        issues.append({"severity": "revise", "code": "slow_hook", "detail": f"hook longer than {sg['hook_max_seconds']}s"})
    hook_generic = find_phrases(hook.get("text", ""), GENERIC_AI_PHRASES + FAKE_SUSPENSE)
    examples = [s for s in segments if s.get("type") == "example"]
    if sg.get("require_specific_example") and not examples:
        issues.append({"severity": "revise", "code": "no_example", "detail": "no concrete example segment"})
    elif examples and examples[0].get("start", 0) > sg["first_example_by_second"]:
        issues.append({"severity": "revise", "code": "late_example",
                       "detail": f"first example starts at {examples[0]['start']}s (guideline: by {sg['first_example_by_second']}s)"})
    for s in segments:
        if s.get("type") == "explanation" and s.get("end", 0) - s.get("start", 0) > sg["max_explanation_seconds"]:
            issues.append({"severity": "revise", "code": "long_explanation",
                           "detail": f"explanation {s['start']}–{s['end']}s exceeds {sg['max_explanation_seconds']}s"})
    if sg.get("require_interpretation") and not interp:
        issues.append({"severity": "revise", "code": "no_interpretation", "detail": "no meaningful interpretation (why it matters)"})
    concl = segments[-1] if segments else {}
    concl_text = concl.get("text", "")
    if sg.get("require_meaningful_conclusion") and (concl.get("type") != "conclusion" or
                                                   len(content_words(concl_text)) < 5 or
                                                   (find_phrases(concl_text, EMPTY_CONCLUSIONS) and len(content_words(concl_text)) < 10)):
        issues.append({"severity": "revise", "code": "weak_conclusion", "detail": "conclusion is missing or empty"})

    weak_visuals = []
    for i, s in enumerate(segments):
        vis = s.get("visual", {})
        kw = set(content_words(" ".join(vis.get("keywords", [])) + " " + vis.get("description", "")))
        nar = set(content_words(s.get("text", "")))
        overlap = len(kw & nar) / max(1, len(nar)) if nar else 1.0
        if vis.get("kind") == "stock" and overlap < ec["min_visual_narration_overlap"] and not vis.get("relevance_note"):
            weak_visuals.append(i)
    if weak_visuals:
        issues.append({"severity": "revise", "code": "unrelated_visuals",
                       "detail": f"stock visuals in scenes {weak_visuals} don't match their narration (add relevance_note or replace)"})
    if not manifest.get("editorial_contribution"):
        issues.append({"severity": "revise", "code": "no_editorial_contribution",
                       "detail": "declare the human/editorial contribution (angle, interpretation, original visuals)"})

    def q(score, note, human=False):
        return {"score": score, "note": note, "needs_human": human}
    codes = {i["code"] for i in issues}
    rubric["original_interesting_idea"] = q(None, "requires human judgement; originality engine result attached", True)
    rubric["natural_opening"] = q(0 if hook_generic or "slow_hook" in codes else 2, "hook phrasing and length", True)
    rubric["genuinely_useful"] = q(2 if interp and "obvious_facts" not in codes else 0, "interpretation present, no filler facts", True)
    rubric["specific_storytelling"] = q(2 if "not_specific" not in codes else 0, f"specificity {spec:.1f}/100w")
    rubric["relevant_examples"] = q(2 if examples and "late_example" not in codes else (1 if examples else 0), "example presence/timing")
    rubric["meaningful_interpretation"] = q(2 if interp else 0, f"markers: {interp[:3]}")
    rubric["visuals_support_narration"] = q(0 if weak_visuals else 2, "scene keyword/narration overlap")
    rubric["voice_natural"] = q(None, "listen to the rendered audio in human review", True)
    rubric["meaningful_conclusion"] = q(0 if "weak_conclusion" in codes else 2, "conclusion content")
    rubric["viewer_learns_something"] = q(None, "human reviewer confirms the takeaway", True)
    scored = [v["score"] for v in rubric.values() if v["score"] is not None]
    editorial_score = round(100 * sum(scored) / (2 * len(scored)), 1) if scored else 0.0
    if suspense or len(generic) > 2 or ("not_specific" in codes and "no_interpretation" in codes):
        issues.append({"severity": "revise", "code": "views_only_content",
                       "detail": "reads like generic content made only for views"})
    return {"editorial_score": editorial_score, "rubric": rubric, "issues": issues,
            "passed": not issues, "specificity": round(spec, 2)}
