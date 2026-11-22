"""Editorial review — the anti-AI-slop gate that runs BEFORE rendering.

Two independent layers:
  1. Measurable checks (no LLM): banned/generic phrasing, hype density, fake suspense,
     specificity, interpretation, length vs target, hook length, example timing,
     explanation length, meaningful conclusion, structural repetition, semantic
     originality vs every past video (hook, script, examples, conclusion).
  2. Editor rubric (LLM, strict, temperature 0): the eight editorial questions,
     each scored 1-5 with a reason. A low score blocks rendering.
Failing scripts go back to the writer with concrete fixes (max 2 revisions), then
to needs_review.
"""
from __future__ import annotations

import re

from . import scriptwriter as SW
from . import topic_history as TH
from .guardrails.editorial import FAKE_SUSPENSE, GENERIC_AI_PHRASES, HYPE_WORDS, INTERPRETATION_MARKERS, _specificity
from .guardrails.text import find_phrases

RUBRIC = """You are the strict senior editor of a premium mind, body and science channel. Most AI-written Shorts are generic,
hyped and forgettable; your job is to stop those. Evaluate this script honestly.

{format_note}SCRIPT:
{script}

Score each 1-5 (5 = excellent, 3 = acceptable, 1 = unacceptable) with a one-sentence reason:
 teaches_something   Does the video teach something meaningful and non-obvious?
 accuracy            Is every statement careful, precise and not overstated (judge wording, not outside facts)?
 natural_opening     Does the opening sound like a human storyteller, not a template or clickbait?
 specific_story      Is the storytelling specific (people, places, measurements) rather than generic?
 visual_potential    Can each scene be SHOWN with relevant visuals (not random stock)?
 natural_narration   Will it sound natural read aloud by a calm American narrator?
 conclusion_value    Does the conclusion add value (a takeaway or insight), not a slogan or CTA?
 worth_watching      Would a thoughtful viewer consider it worth 50 seconds?
Return JSON {{"scores": {{"teaches_something": {{"score": n, "reason": ""}}, ...}},
 "biggest_problem": "", "fixes": ["<specific, actionable fix>"]}}"""

BUILD_NOTE = """FORMAT NOTE: this is a "build it step by step" explainer. The story IS the build: the viewer adds one part at a
time, each solving the problem the last version had. Do not ask for people, places, dates, studies or personal
anecdotes. The repeated rhythm (problem -> "So you <fix>" -> its name) is the format on purpose: it is what makes
these Shorts addictive, so do not mark it down for being a pattern; only for wording that sounds robotic. Judge
specific_story as: is every step a concrete, visible part with its name and the problem it solves?
Judge conclusion_value as: does the ending show the finished whole and make the chain click?

"""

QUESTIONS = ("teaches_something", "accuracy", "natural_opening", "specific_story", "visual_potential",
             "natural_narration", "conclusion_value", "worth_watching")


def measurable_checks(script: dict, plan: dict, history: dict, llm=None) -> list[str]:
    issues = []
    text = " ".join(s["narration"] for s in script["scenes"])
    words = max(1, len(text.split()))
    wpm = plan.get("narration_target_wpm", 160)
    lo, hi = plan.get("target_duration_range", [38, 58])
    est = words / (wpm * 0.88 / 60)
    if est < lo - 6 or est > hi + 6:
        issues.append(f"estimated length {est:.0f}s is outside {lo}-{hi}s; {'cut' if est > hi else 'add'} about "
                      f"{abs(int((est - (hi if est > hi else lo)) * wpm * 0.88 / 60))} words")
    for p in SW.banned_hits(text) + find_phrases(text, GENERIC_AI_PHRASES + FAKE_SUSPENSE):
        issues.append(f"remove generic/hype phrase: '{p}'")
    hype = [w for w in re.findall(r"[a-z'-]+", text.lower()) if w in HYPE_WORDS]
    if len(hype) / words > 0.012:
        issues.append(f"too much dramatic language: {sorted(set(hype))}")
    build = script.get("story_format") == "build_chain"
    if build:
        names = len(re.findall(r"\b(?:This is|That's called|It's|Meet) (?:the |a |an )", text))
        if names < 4:
            issues.append(f"name each fix: only {names} 'This is the <name>.' lines; the chain needs at least 4 "
                          "(problem -> 'So you <fix>.' -> 'This is the <name>.')")
        long_ = [s["scene"] for s in script["scenes"] if len(s["narration"].split()) > 16]
        if long_:
            issues.append(f"scenes {long_}: one short sentence per scene (max 14 words)")
    if _specificity(text) < 1.5 and not build:  # a build explainer's specifics are its parts, not people or places
        issues.append("not specific enough: add concrete details (who, where, what was measured)")
    if not find_phrases(text, INTERPRETATION_MARKERS):
        issues.append("add interpretation: explain why it happens / what it means for the viewer")
    hook_words = len(script["scenes"][0]["narration"].split())
    if hook_words > 22:
        issues.append(f"hook is {hook_words} words; make the first line land in under ~3 seconds (<=16 words)")
    jargon = sorted({w for w in re.findall(r"\b(subjects|participants|paradigm|cohort|condition)\b",
                                           " ".join(sc["narration"] for sc in script["scenes"]).lower())})
    if jargon:
        issues.append(f"lab jargon {jargon}: say people / volunteers / students and show what one of them did")
    if not re.search(r"\byou(r|'re)?\b", script["scenes"][0]["narration"], re.I):
        issues.append("scene 1 must put the viewer in a moment they have lived (second person, present tense)")
    long_scenes = [s["scene"] for s in script["scenes"] if len(s["narration"].split()) > 18]
    if long_scenes:
        issues.append(f"scenes {long_scenes} are over 18 words: split each into two scenes so the picture changes every 3-5 s")
    t, first_example = 0.0, None
    sg = plan.get("script_guidelines", {})
    for s in script["scenes"]:
        d = len(s["narration"].split()) / (wpm / 60)
        if s.get("beat") in ("example", "experiment") and first_example is None:
            first_example = t
        if s.get("beat") == "explanation" and d > sg.get("max_explanation_seconds", 12) + 2:
            issues.append(f"explanation in scene {s['scene']} runs ~{d:.0f}s; shorten or split with an example")
        t += d
    if first_example is None:
        issues.append("no concrete example or experiment beat")
    elif first_example > sg.get("first_example_by_second", 15) + 3:
        issues.append(f"first example arrives at ~{first_example:.0f}s; bring it earlier")
    concl = script["scenes"][-1]["narration"]
    if len(concl.split()) < 8 or re.search(r"follow|subscribe|comment below|like this", concl, re.I):
        issues.append("conclusion must be a meaningful takeaway, not a call to action")
    sim = TH.similarity_report({"production_id": script.get("production_id", "draft"), "topic": script.get("topic", ""),
                                "hook": script["scenes"][0]["narration"], "script": text, "conclusion": concl,
                                "examples": script.get("examples", [])}, history, llm)
    for d in sim["duplicates"]:
        if not d.startswith("topic"):
            issues.append(f"originality: {d}")
    structs = TH.recent_structures(history, 5)
    if script.get("structure") and structs.count(script["structure"]) >= 2:
        issues.append("story structure repeats recent videos; vary the beat order")
    script["_similarity"] = sim
    return issues


def review(script: dict, plan: dict, history: dict, llm) -> dict:
    issues = measurable_checks(script, plan, history, llm)
    text = "\n".join(f"[{s['scene']}:{s.get('beat', '')}] {s['narration']}" for s in script["scenes"])
    note = BUILD_NOTE if script.get("story_format") == "build_chain" else ""
    r = llm.json(RUBRIC.format(script=text, format_note=note), temperature=0.0, purpose="editorial_rubric")
    scores = {q: int((r.get("scores", {}).get(q) or {}).get("score", 0) or 0) for q in QUESTIONS}
    avg = sum(scores.values()) / len(QUESTIONS)
    low = [q for q, v in scores.items() if v < 3]
    fixes = list(issues) + [f for f in r.get("fixes", []) if f]
    passed = not issues and not low and avg >= 3.8
    return {"passed": passed, "rubric": r.get("scores", {}), "average": round(avg, 2), "low": low,
            "measurable_issues": issues, "fixes": fixes, "biggest_problem": r.get("biggest_problem"),
            "similarity": script.get("_similarity", {}), "editorial_score": round(avg / 5 * 100, 1)}
