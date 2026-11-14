"""Scriptwriting engine: specific, evidence-based, naturally American storytelling.

The writer receives the verified research (numbered sources with abstracts), the
learned plan (hook type, format, duration, pacing, script guidelines) and the
channel's memory (hooks/conclusions/structures to avoid). It must cite a source for
every factual sentence. Fact-check and editorial fixes come back through revise().
"""
from __future__ import annotations

import json
import re

from . import log
from .source_manager import Source

L = log.get(__name__)

BANNED = ["did you know", "have you ever wondered", "ever wondered", "in today's", "fast-paced world", "delve", "let's dive",
          "buckle up", "you won't believe", "mind-blowing", "mind blowing", "shocking truth", "dark truth", "the secret",
          "scientists are baffled", "this will change your life", "stay till the end", "wait for it", "smash that",
          "like and subscribe", "follow for more", "the human mind is a fascinating", "unlock", "game-changer",
          "plays a crucial role", "a testament to", "in conclusion", "at the end of the day", "here's the thing",
          "but here's the twist", "it turns out that", "studies show"]

FORMATS = {
    "experiment_story": ["hook", "setup", "experiment", "result", "explanation", "example", "conclusion"],
    "bias_demonstration": ["hook", "example", "explanation", "experiment", "twist", "conclusion"],
    "unexpected_behaviour": ["hook", "example", "explanation", "experiment", "conclusion"],
    "myth_vs_evidence": ["hook", "myth", "experiment", "explanation", "example", "conclusion"],
    "real_life_scenario": ["hook", "example", "explanation", "experiment", "example", "conclusion"],
    "neuroscience_explainer": ["hook", "example", "explanation", "experiment", "explanation", "conclusion"],
    "misconception": ["hook", "myth", "explanation", "experiment", "conclusion"],
    "practical_insight": ["hook", "example", "experiment", "explanation", "practice", "conclusion"],
}
HOOK_GUIDE = {
    "curiosity": "an intriguing, specific observation that opens a question the video answers",
    "contradiction": "a statement that contradicts what most people assume, stated plainly, not hyped",
    "relatable_situation": "a concrete everyday moment the viewer has lived (second person, present tense)",
    "experiment_opening": "drop the viewer straight into the experiment as it happened",
    "unexpected_fact": "one verified, surprising finding stated precisely",
    "question": "one sharp, specific question (never 'Did you know...' or 'Have you ever wondered...')",
    "story_opening": "a short narrative beat about a real person or study, with a concrete detail",
}

SYSTEM = """You write for "The Hidden Mind", a premium psychology Shorts channel for a US audience.
Voice: an intelligent, warm, curious storyteller explaining something to a smart friend. Natural American English.
Specific over general. Concrete details (who, where, what they measured). No hype, no fake suspense, no filler,
no forced call to action, no diagnosing viewers, no manipulation advice. Short sentences that are easy to narrate.
Every factual sentence must be supported by the provided sources and cited by source number. Never invent studies,
numbers, quotes, dates or names. If the evidence is mixed or small, say so plainly."""

PROMPT = """Write a {duration_lo}-{duration_hi} second Short (~{words_lo}-{words_hi} spoken words at {wpm} wpm).

TOPIC: {topic}
ANGLE: {angle}
STORY FORMAT: {fmt} (beats: {beats})
HOOK TYPE: {hook_type} — {hook_guide}. The hook must work in the first 2-3 seconds, max ~14 words.
GUIDELINES (learned from performance data): explanations max {max_expl}s each; first concrete example by ~{ex_by}s;
end on a meaningful takeaway the viewer can use or notice, not a slogan.

VERIFIED SOURCES (cite by id; use only what these say):
{sources}

AVOID (already used on this channel): hooks like {avoid_hooks}; conclusions like {avoid_concl}; these examples: {avoid_ex}.
NEVER use these phrases: {banned}.

Return JSON:
{{"working_title": "...", "hook_type": "{hook_type}", "story_format": "{fmt}",
 "central_claim": "<the one claim the video rests on>",
 "scenes": [{{"scene": 1, "beat": "<one of the beats>", "narration": "<spoken text>"}}],
 "claims": [{{"text": "<factual sentence exactly as narrated>", "source_ids": ["S1"]}}],
 "examples": ["<each concrete example used>"], "conclusion": "<final takeaway sentence>",
 "editor_note": "<what makes this video original and worth watching, one sentence>"}}"""


def source_digest(sources: list[Source], limit: int = 6) -> tuple[str, dict[str, str]]:
    lines, ids = [], {}
    for i, s in enumerate(sources[:limit], 1):
        sid = f"S{i}"
        ids[sid] = s.id
        abstract = (s.abstract or "(no abstract available — cite only for the basic fact that this study exists)")[:1400]
        lines.append(f"[{sid}] {s.short_cite}. \"{s.title}\". {s.venue or ''}. DOI: {s.doi or 'n/a'}\n    Abstract: {abstract}")
    return "\n".join(lines), ids


def banned_hits(text: str) -> list[str]:
    low = text.lower()
    return [b for b in BANNED if b in low]


def word_count(script: dict) -> int:
    return sum(len(re.findall(r"[\w'’-]+", s["narration"])) for s in script["scenes"])


def write(llm, topic: dict, sources: list[Source], plan: dict, history_avoid: dict) -> dict:
    lo, hi = plan.get("target_duration_range", [40, 55])
    wpm = plan.get("narration_target_wpm", 160)
    fmt = topic.get("story_format") if topic.get("story_format") in FORMATS else "bias_demonstration"
    if plan.get("experiment", {}) and plan["experiment"].get("variable") == "storytelling_format":
        fmt = plan["storytelling_format"]
    hook_type = plan.get("hook_type", "relatable_situation")
    digest, idmap = source_digest(sources)
    sg = plan.get("script_guidelines", {})
    eff = wpm * 0.88 / 60  # pauses take ~12% of runtime
    prompt = PROMPT.format(duration_lo=lo, duration_hi=hi, words_lo=int(lo * eff), words_hi=int(hi * eff), wpm=wpm,
                           topic=topic["topic"], angle=topic.get("angle", ""), fmt=fmt, beats=" > ".join(FORMATS[fmt]),
                           hook_type=hook_type, hook_guide=HOOK_GUIDE.get(hook_type, ""), max_expl=sg.get("max_explanation_seconds", 12),
                           ex_by=sg.get("first_example_by_second", 15), sources=digest,
                           avoid_hooks=json.dumps(history_avoid.get("hooks", [])[-12:]),
                           avoid_concl=json.dumps(history_avoid.get("conclusions", [])[-12:]),
                           avoid_ex=json.dumps(history_avoid.get("examples", [])[-20:]), banned=", ".join(BANNED))
    script = llm.json(prompt, system=SYSTEM, temperature=0.85, purpose="script_write")
    return _normalise(script, idmap, fmt, hook_type)


def revise(llm, script: dict, fixes: list[str], sources: list[Source], plan: dict) -> dict:
    digest, idmap = source_digest(sources)
    back = {v: k for k, v in idmap.items()}
    draft = json.loads(json.dumps(script))
    for c in draft.get("claims", []):
        c["source_ids"] = [back.get(i, i) for i in c.get("source_ids", [])]
    prompt = (f"Revise this Short script. Apply EVERY fix below; keep what already works; keep the same JSON shape.\n"
              f"FIXES:\n- " + "\n- ".join(fixes) + f"\n\nSOURCES:\n{digest}\n\nSCRIPT JSON:\n{json.dumps(draft)}\n"
              f"Never use: {', '.join(BANNED)}. Return the full revised JSON.")
    new = llm.json(prompt, system=SYSTEM, temperature=0.6, purpose="script_revise")
    return _normalise(new, idmap, script.get("story_format"), script.get("hook_type"))


def _normalise(script: dict, idmap: dict[str, str], fmt: str | None, hook_type: str | None) -> dict:
    script["story_format"] = script.get("story_format") or fmt
    script["hook_type"] = script.get("hook_type") or hook_type
    for i, s in enumerate(script.get("scenes", []), 1):
        s["scene"] = i
        s["narration"] = re.sub(r"\s*\[S\d+\]", "", s["narration"]).strip()
    for c in script.get("claims", []):
        c["source_ids"] = [idmap.get(x, x) for x in c.get("source_ids", [])]
    script["hook"] = script["scenes"][0]["narration"] if script.get("scenes") else ""
    script["structure"] = [s.get("beat", "") for s in script.get("scenes", [])]
    script["word_count"] = word_count(script) if script.get("scenes") else 0
    script["banned_phrases"] = banned_hits(" ".join(s["narration"] for s in script.get("scenes", [])))
    return script
