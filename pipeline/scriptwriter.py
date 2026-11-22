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
    "build_chain": ["hook", "problem", "fix", "problem", "fix", "problem", "fix", "conclusion"],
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

SYSTEM = """You write for "The Hidden Mind", a premium Shorts channel for a US audience about the hidden
mechanics of the human mind, body and everyday science.
Voice: an intelligent, warm, curious storyteller explaining something to a smart friend. Natural American English.
Specific over general. Concrete details (who, where, what they measured). No hype, no fake suspense, no filler,
no forced call to action, no diagnosing viewers, no manipulation advice. Short sentences that are easy to narrate.
Every factual sentence must be supported by the provided sources and cited by source number. Never invent studies,
numbers, quotes, dates or names. If the evidence is mixed or small, say so plainly.
DETAIL RULE (the fact-checker reads only the source abstracts): every number, fraction ("half"), duration
("twenty minutes"), group size, place, university and lab-setup detail you narrate must appear in a source abstract.
If the abstract does not state it, say it more generally ("far fewer flashbacks", "a short game", "volunteers") rather
than guessing. No general claims about how "the brain" works unless a source states them."""

PROMPT = """Write a {duration_lo}-{duration_hi} second Short (~{words_lo}-{words_hi} spoken words at {wpm} wpm).

TOPIC: {topic}
ANGLE: {angle}
STORY FORMAT: {fmt} (beats: {beats})
HOOK TYPE: {hook_type} — {hook_guide}. The hook must work in the first 2 seconds, max 12 words.{framing}
PACING (this is a fast, visual YouTube Short for US viewers): {n_scenes} scenes, ONE idea per scene, each scene
6-16 spoken words (about 3-5 seconds). Every scene must be something that can be SHOWN as a picture.
SCENE 1 IS EVERYTHING: at most 9 words, no setup, no "When you...", no "Did you know". Start on the most surprising,
visual part (a claim that sounds wrong, a strange moment, a direct "you" challenge) so a scroller stops in 1 second.
Never name the jargon in scene 1. The last line should flow naturally back into scene 1 when the Short loops
(rewatches count as views). Open a curiosity loop in scene 1 and pay it off near the end. Plain, punchy, conversational American English;
short sentences; no throat-clearing. Never sacrifice accuracy for punch.
CONNECTION (the viewer must feel this is about THEM, not a lecture):
- Scene 1 puts the viewer inside a moment they have lived: second person, present tense, one sensory detail
  ("You're at the checkout. Two jars of jam. You pick the strawberry."). Not a study, not a statistic.
- Keep a "you" thread: every 2-3 scenes, tie the finding back to the viewer's own life in one short line.
- Make the research human: show ONE person in the study doing something ("a volunteer tastes two jams") and how it
  felt (surprised, embarrassed, sure of herself). Never "subjects", "participants", "paradigm", "condition",
  "episode", "cohort" -- say people, volunteers, students, shoppers.
- One emotional beat: name the feeling the viewer recognises (that sting, that certainty, that relief).
- End by turning it back to the viewer: something they will notice tomorrow, or an honest question about their own
  life they would want to answer in the comments. No "like and subscribe".
GUIDELINES (learned from performance data): explanations max {max_expl}s each; first concrete example by ~{ex_by}s;
end on a meaningful takeaway the viewer can use or notice, not a slogan.

VERIFIED SOURCES (cite by id; use only what these say):
{sources}

AVOID (already used on this channel): hooks like {avoid_hooks}; conclusions like {avoid_concl}; these examples: {avoid_ex}.
{market}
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
        abstract = (s.abstract or "(no abstract available — cite only for the basic fact that this study exists)")[
            :3800 if s.kind == "encyclopedia" else 1400]  # the writer sees the same article text the checker reads
        lines.append(f"[{sid}] {s.short_cite}. \"{s.title}\". {s.venue or ''}. DOI: {s.doi or 'n/a'}\n    Abstract: {abstract}")
    return "\n".join(lines), ids


def banned_hits(text: str) -> list[str]:
    low = text.lower()
    return [b for b in BANNED if b in low]


def word_count(script: dict) -> int:
    return sum(len(re.findall(r"[\w'’-]+", s["narration"])) for s in script["scenes"])


FRAMING_PROMPT = """Topic: {topic}. Angle: {angle}. Key evidence: {claim_hint}
Audience: curious US adults scrolling YouTube Shorts. Write 6 genuinely different candidates, each with:
 title (under 60 chars, honest, specific, makes you need the answer),
 hook (the first spoken sentence, max 12 words, {hook_guide}),
 thumbnail_text (2-4 punchy words, ALL CAPS).
Never use: {banned}. No false promises, no fake suspense.
Return {{"ideas": [{{"title": "...", "hook": "...", "thumbnail_text": "..."}}]}}"""

JUDGE_PROMPT = """Judge these YouTube Short title+hook candidates for "{topic}" (US adult audience).
Score each 0-10 on curiosity (do you NEED the answer within 2 seconds), clarity (instantly understood),
specificity (concrete beats vague) and honesty (the video can really deliver it; 0 if misleading or overpromising).
{ideas}
Return {{"scores": [{{"i": 0, "curiosity": 0, "clarity": 0, "specificity": 0, "honesty": 0}}]}}"""


def choose_framing(llm, topic: dict, hook_type: str, sources: list[Source]) -> dict | None:
    """Several title+hook candidates, judged by a second pass; dishonest ones can never win."""
    try:
        claim_hint = (sources[0].title if sources else "") + (f" ({sources[0].short_cite})" if sources else "")
        ideas = llm.json(FRAMING_PROMPT.format(topic=topic["topic"], angle=topic.get("angle", ""), claim_hint=claim_hint,
                                               hook_guide=HOOK_GUIDE.get(hook_type, ""), banned=", ".join(BANNED)),
                         temperature=0.95, purpose="framing_ideas").get("ideas", [])
        ideas = [i for i in ideas if i.get("hook") and not banned_hits(i["hook"] + " " + i.get("title", ""))]
        if len(ideas) < 2:
            return ideas[0] if ideas else None
        scores = llm.json(JUDGE_PROMPT.format(topic=topic["topic"], ideas=json.dumps(ideas)), temperature=0.0,
                          purpose="framing_judge").get("scores", [])
        def total(s):
            if int(s.get("honesty", 0)) < 6:
                return -1  # misleading framing is disqualified, however catchy
            return sum(float(s.get(k, 0)) for k in ("curiosity", "clarity", "specificity", "honesty"))
        best = max(scores, key=total) if scores else None
        if best is None or total(best) < 0:
            return None
        pick = ideas[int(best.get("i", 0)) % len(ideas)]
        pick["score"] = total(best)
        return pick
    except Exception:
        return None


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
    build = fmt == "build_chain"
    framing = None if build else choose_framing(llm, topic, hook_type, sources)
    framing_txt = (f'\nUse this title and open with this hook (polish wording only if needed for accuracy): '
                   f'title "{framing["title"]}", hook "{framing["hook"]}".') if framing else ""
    n_scenes = "11-14" if build else "8-12" if hi <= 50 else "10-14"
    prompt = PROMPT.format(framing=framing_txt, n_scenes=n_scenes, market=plan.get("market_guidance", ""),duration_lo=lo, duration_hi=hi, words_lo=int(lo * eff), words_hi=int(hi * eff), wpm=wpm,
                           topic=topic["topic"], angle=topic.get("angle", ""), fmt=fmt, beats=" > ".join(FORMATS[fmt]),
                           hook_type=hook_type, hook_guide=HOOK_GUIDE.get(hook_type, ""), max_expl=sg.get("max_explanation_seconds", 12),
                           ex_by=sg.get("first_example_by_second", 15), sources=digest,
                           avoid_hooks=json.dumps(history_avoid.get("hooks", [])[-12:]),
                           avoid_concl=json.dumps(history_avoid.get("conclusions", [])[-12:]),
                           avoid_ex=json.dumps(history_avoid.get("examples", [])[-20:]), banned=", ".join(BANNED))
    if build:
        from .build_format import RULES
        prompt += RULES.replace("{parts}", ", ".join(topic.get("key_parts") or []) or "the basic working parts")
    for attempt in range(3):
        try:
            script = _normalise(llm.json(prompt + (" Every scene MUST have a \"narration\" string." if attempt else ""),
                                         system=SYSTEM, temperature=0.85, purpose="script_write" + ("" if not attempt else f"_retry{attempt}")),
                                idmap, fmt, hook_type, min_scenes=4)
            break
        except (ValueError, KeyError, TypeError) as exc:
            if attempt == 2:
                raise RuntimeError(f"the model returned an unusable script 3 times: {exc}") from exc
    if framing:
        script["framing"] = framing
        script.setdefault("thumbnail_text", framing.get("thumbnail_text"))
        script["working_title"] = framing.get("title") or script.get("working_title")
    return script


def revise(llm, script: dict, fixes: list[str], sources: list[Source], plan: dict, final: bool = False) -> dict:
    digest, idmap = source_digest(sources)
    back = {v: k for k, v in idmap.items()}
    draft = json.loads(json.dumps(script))
    for c in draft.get("claims", []):
        c["source_ids"] = [back.get(i, i) for i in c.get("source_ids", [])]
    prompt = (f"Revise this Short script. Apply EVERY fix below; keep what already works; keep the same JSON shape.\n"
              f"FIXES:\n- " + "\n- ".join(fixes) + f"\n\nSOURCES:\n{digest}\n\nSCRIPT JSON:\n{json.dumps(draft)}\n"
              f"Never add a factual claim, number or study that is not in SOURCES. "
              + ("FINAL ROUND: for every fix that says 'Remove or replace', DELETE that sentence (and its entry in claims) "
                 "instead of rephrasing it; keep the scene count by tightening the remaining lines. " if final else "")
              + f"Never use: {', '.join(BANNED)}. Return the full revised JSON.")
    try:
        new = llm.json(prompt, system=SYSTEM, temperature=0.6, purpose="script_revise")
        return _normalise(new, idmap, script.get("story_format"), script.get("hook_type"), min_scenes=4)
    except (ValueError, KeyError, TypeError):
        return script  # unusable revision: keep the previous draft (QC will flag what is still wrong)


def _normalise(script: dict, idmap: dict[str, str], fmt: str | None, hook_type: str | None, min_scenes: int = 1) -> dict:
    script["story_format"] = script.get("story_format") or fmt
    script["hook_type"] = script.get("hook_type") or hook_type
    scenes = []
    for s in script.get("scenes") or []:  # weaker fallback models sometimes rename or drop the field
        if isinstance(s, dict):
            s["narration"] = s.get("narration") or s.get("text") or s.get("line") or s.get("voiceover") or ""
            if s["narration"].strip():
                scenes.append(s)
    if len(scenes) < min_scenes:
        raise ValueError(f"script came back with {len(scenes)} usable scenes")
    script["scenes"] = scenes
    from .topic_history import _as_text
    script["examples"] = [_as_text(x) for x in (script.get("examples") or []) if _as_text(x).strip()] \
        if isinstance(script.get("examples"), list) else ([_as_text(script["examples"])] if script.get("examples") else [])
    if not isinstance(script.get("conclusion"), str):
        script["conclusion"] = _as_text(script.get("conclusion"))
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


def split_long_scenes(script: dict, max_words: int = 12) -> dict:
    """Pacing guarantee: a scene longer than max_words is split at a sentence (or comma) boundary into two
    scenes, so the picture changes every few seconds. Words are untouched, so the fact-check still holds."""
    out = []
    for s in script.get("scenes", []):
        queue = [s]
        while queue:
            sc = queue.pop(0)
            words = sc["narration"].split()
            if len(words) <= max_words or len(out) + len(queue) >= 16:
                out.append(sc)
                continue
            text = sc["narration"]
            cuts = [m.end() for m in re.finditer(r"[.!?]\s+", text)] or [m.end() for m in re.finditer(r"[,;:\u2014]\s+", text)]
            mid = len(text) / 2
            cut = min(cuts, key=lambda c: abs(c - mid)) if cuts else None
            if not cut or len(text[:cut].split()) < 3 or len(text[cut:].split()) < 3:
                out.append(sc)
                continue
            a, b = dict(sc), dict(sc)
            a["narration"], b["narration"] = text[:cut].strip(), text[cut:].strip()
            b["beat"] = (sc.get("beat") or "") + " (cont.)"
            queue[:0] = [a, b]
    for i, sc in enumerate(out, 1):
        sc["scene"] = i
    script["scenes"] = out
    script["hook"] = out[0]["narration"] if out else ""
    script["structure"] = [x.get("beat", "") for x in out]
    return script
