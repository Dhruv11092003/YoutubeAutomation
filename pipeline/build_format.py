"""English "build it step by step" explainers (owner, 2026-11-22: "make something like this", pointing at a
step-by-step 'how a ditch becomes a trench' Short that drew ~53k views in 5 days).

The format (not anyone's footage, look or catchphrase): start from the simplest version of a thing, then repeat
PROBLEM -> FIX -> NAME until the finished whole stands. Every fix, name and "why it works" must come from a source:
Wikipedia articles fetched directly (engineering and history facts rarely sit in paper abstracts) checked by the same
claim-by-claim fact-checker. Visuals: one consistent isometric 3D cutaway style, the newly added part highlighted.
"""
from __future__ import annotations

import re

from . import log, research
from .source_manager import Source, title_similarity

L = log.get(__name__)
PILLAR = "how_its_built"
FORMAT = "build_chain"
DURATION = [55, 95]

TOPIC_PROMPT = """Plan one English YouTube Short for a US audience in the "build it step by step" format: start from the
simplest version of a thing and add one fix at a time (problem -> fix -> name) until the finished whole stands.
Good subjects are physical things people know but never thought about how they work: structures, machines, everyday
devices, old inventions, the body's own "engineering" (e.g. a water well, a castle, a lighthouse, a suspension bridge,
a refrigerator, a submarine, a toilet, a scab over a cut, a beehive, an igloo).
Each must have a well-documented English Wikipedia article explaining its parts and why each exists.
Do NOT repeat any of these past topics: {avoid}
Propose 8. Return JSON {{"candidates": [{{"topic": "How a <simple start> becomes a <finished thing>",
"subject": "<the finished thing>", "key_parts": ["<4-6 parts that make it WORK at its most basic, in build
order (e.g. submarine: watertight hull, ballast tank, propeller, periscope, snorkel)>"], "wikipedia_queries":
["<2-3 Wikipedia search phrases: the thing and its key parts>"], "steps": <how many distinct problem->fix steps the article supports, number>, "visual": <1-10>,
"surprise": <1-10>}}]}}"""

RULES = """
FORMAT: BUILD IT STEP BY STEP (this overrides the beat list above). A thought experiment in the present tense: YOU
build ONE thing in ONE place, from its simplest start to the finished whole. It is not a history lesson.
- Scene 1: the simplest version, in second person: "If you <simple action>, you've got <basic thing>." (max 14 words)
- Then 6 links of the chain. Each link is THREE scenes, one short sentence each (max 14 words, never split a
  sentence across scenes): a PROBLEM the current version has ("Then it rains." / "But <problem>."), the FIX
  ("So you <fix>."), and its NAME. The repeated problem -> fix -> name rhythm is the format, but vary the wording so
  it never sounds mechanical: "This is the <name>." / "That's called a <name>." / "It's the <name>." / "Meet the
  <name>." Name at least 4 fixes. Aim for 140-200 spoken words in total.
- Build the parts that make the thing WORK at its most basic, in this order when SOURCES support them:
  {parts}. Never "upgrade" materials or specs (stronger steel, a better engine): each step adds a new part
  because the thing cannot work without it.
- Each problem follows from the last fix; every step adds a physical part you could SEE in a cutaway drawing.
- NO history: no centuries, dates, rulers, countries, cities, wars or "people used to". Only the parts, what each
  part is called and what problem it solves.
- Every part, name and "why it works" must be stated in SOURCES (cite the source id). If SOURCES do not say it, leave
  it out. One surprising detail near the end, also from SOURCES.
- Last scene: zoom out to the finished whole in one satisfying line that echoes scene 1. Do NOT end with
  "Congratulations, you've built..." (another channel's line) and do not ask the viewer anything.
"""

STYLE = ("isometric 3D cutaway diorama, clean clay render, soft daylight, muted earthy colours, one consistent "
         "miniature world, the newly added part glowing bright orange, plain soft background, no text, no letters")


def select_topic(llm, history: dict) -> dict:
    avoid = [v.get("topic", "") for v in history.get("videos", []) if v.get("format") == FORMAT or
             v.get("pillar") == PILLAR]
    r = llm.json(TOPIC_PROMPT.format(avoid=avoid[-40:]), temperature=0.9, purpose="topic_candidates")
    cands = [c for c in ((r.get("candidates") if isinstance(r, dict) else r) or []) if isinstance(c, dict) and c.get("topic") and c.get("wikipedia_queries")
             and not any(title_similarity(c["topic"], a) > 0.75 for a in avoid)]
    if not cands:
        raise RuntimeError("no build-format topic candidates")

    def score(c):
        try:
            return min(float(c.get("steps", 5)), 7) + float(c.get("visual", 5)) + float(c.get("surprise", 5))
        except (TypeError, ValueError):
            return 0.0
    best = max(cands, key=score)
    L.info(f"build topic: {best['topic']} (score {score(best):.1f})")
    return {"topic": best["topic"], "angle": f"how a {best.get('subject', '')} is built, one problem and fix at a time",
            "pillar": PILLAR, "search_queries": best["wikipedia_queries"][:3], "story_format": FORMAT,
            "sensitivity": "none", "subject": best.get("subject", ""),
            "key_parts": [str(p) for p in (best.get("key_parts") or [])][:6]}


def sources_for(topic: dict) -> list[Source]:
    seen, out = set(), []
    queries = list(topic.get("search_queries") or [topic["topic"]])[:2]
    queries += [f"{topic.get('subject', '')} {p}".strip() for p in (topic.get("key_parts") or [])[:4]]
    for q in queries:
        terms = re.findall(r"[A-Za-z]{4,}", " ".join([topic.get("subject", ""), topic["topic"]] +
                                                        list(topic.get("key_parts") or []) +
                                                        list(topic.get("search_queries") or [])))
        for s in research.wikipedia(q, rows=1, chars=2500, focus=terms):
            if s.title not in seen:
                seen.add(s.title)
                out.append(s)
    return out[:6]


def style_board(board: dict, script: dict) -> dict:
    """One consistent look for every scene; the part named in the line becomes the on-screen label."""
    subject = script.get("subject") or script.get("topic", "")
    board["art_direction"] = f"{STYLE}; the subject: {subject}"
    moves = ["push_in", "pan_right", "push_in", "pull_out"]
    for i, sc in enumerate(board.get("scenes", [])):
        what = sc.get("image_prompt") or sc.get("visual_description") or sc.get("narration", "")
        sc["visual_type"] = "illustration"
        sc["image_prompt"] = f"{what}. {subject}. {STYLE}"
        m = re.search(r"\b(?:This is|That's called|It's|Meet) (?:the |a |an )?([A-Za-z][\w\s-]{2,28}?)[.!]",
                      sc.get("narration", ""))
        sc["callout"] = m.group(1).upper() if m else ""
        sc["camera"] = moves[i % len(moves)]
    return board
