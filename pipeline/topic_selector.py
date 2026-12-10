"""Topic discovery and selection.

Candidates come from the LLM (guided by the learned strategy and an avoid-list of
everything already covered), then each is checked against the real literature.
Score (0-100) = weighted criteria; the research-credibility and originality
criteria are measured, not guessed:

  research_credibility 20  measured: peer-reviewed sources found (research.credibility)
  originality          15  measured: 1 - semantic similarity to past topics
  saturation           5   measured: how much of this pillar we did recently
  curiosity            10  LLM-rated
  audience_relevance   10  LLM-rated (US general audience)
  storytelling         10  LLM-rated
  visual_potential     10  LLM-rated
  educational_value    10  LLM-rated
  discussion           5   LLM-rated
  competition          5   LLM-estimated unless YouTube search is configured (flagged)
The strategy's pillar weight multiplies the total (learned priorities), and a
topic with research_credibility < 4 is never selected.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from . import log, research
from . import topic_history as TH
from .settings import ROOT

L = log.get(__name__)
DB = ROOT / "data" / "topics.json"
WEIGHTS = {"research_credibility": 20, "originality": 15, "saturation": 5, "curiosity": 10, "audience_relevance": 10,
           "storytelling": 10, "visual_potential": 10, "educational_value": 10, "discussion": 5, "competition": 5}

PILLARS = {
    "cognitive_biases": "Cognitive biases", "social_psychology": "Social psychology", "human_behaviour": "Human behaviour",
    "neuroscience": "Neuroscience", "relationships": "Human relationships", "behavioural_economics": "Behavioural economics",
    "psych_experiments": "Psychological experiments", "memory_perception": "Memory and perception",
    "habits_productivity": "Habits and productivity", "decision_making": "Decision-making",
    "misconceptions": "Psychological misconceptions", "unusual_behaviour": "Unusual human behaviour",
    "attention_perception": "Human attention and perception", "emotional_social": "Emotional and social behaviour",
    # added 2026-11-16 after the niche comparison (owner-approved expansion: mind + body + everyday science)
    "body_mechanics": "How the human body really works (physiology you can feel)",
    "body_myths": "Human body myths vs. evidence",
    "senses_sleep": "Senses, sleep and the body clock",
    "everyday_physics": "The physics and chemistry of everyday things",
    "science_experiments": "Famous science experiments and discoveries",
    "hidden_science": "Surprising science hiding in ordinary life",
    "how_its_built": "How things are built and work, step by step (pipeline/build_format.py)",
}
PSYCHOLOGY = set(list(PILLARS)[:14])
GROUPS = {"psychology": sorted(PSYCHOLOGY), "body": ["body_mechanics", "body_myths", "senses_sleep"],
          "science": ["everyday_physics", "science_experiments", "hidden_science"], "build": ["how_its_built"]}
MARKET_DOMAIN = {"psychology": "psychology", "body": "human_body", "science": "science"}


def group_of(pillar: str) -> str:
    return next((g for g, ps in GROUPS.items() if pillar in ps), "psychology")

CANDIDATE_PROMPT = """You are the research editor of "The Hidden Mind", a US Shorts channel about the hidden mechanics of the human mind,
body and everyday science, that is
researched, specific and never generic. Propose {n} candidate topics for the pillar "{pillar_name}".

Each topic must rest on a specific, real, peer-reviewed finding (name the key study you have in mind so we can
verify it — we WILL check it exists). Prefer findings with a concrete story or demonstration, something a viewer can
notice in their own life, and a genuinely surprising angle. Avoid generic "facts", clickbait, pop-psych myths
presented as fact, diagnosis of mental illness, and anything manipulative.
{strategy_hint}
Already covered (do NOT propose these or close variants): {avoid}

Return JSON {{"candidates": [{{
 "topic": "<short name>", "angle": "<the specific fresh angle in one sentence>",
 "key_study": "<authors, year, what they did>", "search_queries": ["<2-3 scholarly search queries>"],
 "story_format": "experiment_story|bias_demonstration|unexpected_behaviour|myth_vs_evidence|real_life_scenario|neuroscience_explainer|misconception|practical_insight",
 "visual_ideas": "<how this could be SHOWN, scene by scene, in a sentence>",
 "sensitivity": "none|low|high",
 "scores": {{"curiosity": 0-10, "audience_relevance": 0-10, "storytelling": 0-10, "visual_potential": 0-10,
            "educational_value": 0-10, "discussion": 0-10, "competition": 0-10}}
}}]}}
(competition: 10 = few good videos on this exact angle exist; 0 = heavily covered.)"""


def load_db() -> dict:
    return json.loads(DB.read_text(encoding="utf-8")) if DB.exists() else {"candidates": [], "rejected": []}


def save_db(d: dict) -> None:
    DB.parent.mkdir(parents=True, exist_ok=True)
    DB.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")


def _pillar_saturation(history: dict, pillar: str, last_n: int = 10) -> float:
    recent = [v.get("pillar") for v in history["videos"][-last_n:]]
    return 10 * (1 - min(1.0, recent.count(pillar) / 3))


def score(c: dict) -> float:
    s = c["scores"]
    total = sum(WEIGHTS[k] * min(10, max(0, float(s.get(k, 5)))) / 10 for k in WEIGHTS)
    return round(total * c.get("pillar_weight_multiplier", 1.0), 2)


def generate_candidates(llm, pillar: str, history: dict, strategy: dict, n: int = 4) -> list[dict]:
    avoid = TH.covered_topics(history)[-60:] + [c["topic"] for c in load_db()["rejected"][-40:]]
    under = [u for u in strategy.get("underexplored_topics", []) if u.get("pillar") == pillar]
    hint = ""
    if under:
        hint = "Strategy note: this pillar performs well — explore NEW findings within it."
    from . import market_research
    proven = market_research.proven_titles(MARKET_DOMAIN[group_of(pillar)])
    if proven:
        hint += ("\nPROVEN DEMAND: these Shorts in this niche are pulling far more views than their channel size right now. "
                 "Prefer topics viewers are clearly hungry for: the same phenomenon or a close cousin, with a fresh, "
                 "evidence-based angle (never copy their titles or wording): " + "; ".join(proven) + "\n")
    hot = market_research.hot_topics()
    if hot:
        hint += f" Topic areas currently over-performing on Shorts (consider evidence-based angles on them): {', '.join(hot)}."
    prefs = strategy.get("preferences", {})
    fmt_w = prefs.get("storytelling_formats", {}).get("weights", {})
    if fmt_w:
        top = sorted(fmt_w, key=fmt_w.get, reverse=True)[:3]
        hint += f" Formats currently favoured by the data: {', '.join(top)} (not mandatory)."
    r = llm.json(CANDIDATE_PROMPT.format(n=n, pillar_name=PILLARS.get(pillar, pillar), strategy_hint=hint,
                                         avoid=json.dumps(avoid)), temperature=0.9, purpose="topic_candidates")
    out = []
    for c in (r.get("candidates") or []) if isinstance(r, dict) else []:
        if not isinstance(c, dict):  # a model sometimes returns plain strings
            continue
        c["pillar"] = pillar
        c["proposed_at"] = datetime.now(timezone.utc).isoformat()
        out.append(c)
    return out


def evaluate(candidate: dict, history: dict, strategy: dict, llm=None) -> dict:
    sources = research.search(candidate.get("search_queries", [candidate["topic"]])[:3], per_source=5,
                              topic=candidate["topic"], context=candidate.get("angle", ""), citation=candidate.get("key_study"))
    cred = research.credibility(sources)
    sim = TH.similarity_report({"production_id": "candidate", "topic": candidate["topic"], "angle": candidate.get("angle", ""),
                                "hook": "", "script": ""}, history, llm)
    max_topic = sim["max"].get("topic", 0.0)
    th = 0.86 if sim["backend"] == "gemini" else 0.60
    originality = 10 * max(0.0, 1 - max_topic / th) if max_topic < th else 0.0
    s = dict(candidate.get("scores", {}))
    s.update(research_credibility=cred, originality=round(originality, 2),
             saturation=round(_pillar_saturation(history, candidate["pillar"]), 2))
    candidate["scores"] = s
    candidate["competition_measured"] = False
    w = strategy.get("preferences", {}).get("content_pillars", {}).get("weights", {})
    if w:
        avg = 1 / max(1, len(w))
        candidate["pillar_weight_multiplier"] = round(min(1.5, max(0.6, w.get(candidate["pillar"], avg) / avg)), 3)
    candidate["sources"] = [x.to_dict() for x in sources[:6]]
    candidate["similarity"] = sim
    candidate["total"] = score(candidate)
    blockers = []
    if cred < 4:
        blockers.append(f"research credibility {cred} < 4")
    if sim["duplicates"]:
        blockers.append("; ".join(sim["duplicates"]))
    if candidate.get("sensitivity") == "high":
        blockers.append("high sensitivity topic: needs human approval before production")
    candidate["blockers"] = blockers
    return candidate


def reject(candidate: dict, reason: str) -> None:
    """Remember a topic whose evidence failed so it is never proposed again."""
    if not candidate.get("topic"):
        return
    db = load_db()
    db["rejected"].append({"topic": candidate["topic"], "pillar": candidate.get("pillar"), "blockers": [reason[:300]]})
    db["candidates"] = [c for c in db["candidates"] if c.get("topic") != candidate["topic"]]
    save_db(db)


def select(llm, history: dict, strategy: dict, plan: dict, max_candidates: int = 6) -> dict:
    """Pick the best evaluated topic for the planned pillar; keeps unused good candidates for later days."""
    db = load_db()
    pillar = plan["content_pillar"]
    pool = [c for c in db["candidates"] if c["pillar"] == pillar and not c.get("used")]
    if len(pool) < 3:
        fresh = generate_candidates(llm, pillar, history, strategy, n=max_candidates)
        for c in fresh[:max_candidates]:
            evaluate(c, history, strategy, llm)
        db["candidates"] += fresh
        pool = [c for c in db["candidates"] if c["pillar"] == pillar and not c.get("used")]
    ok = sorted([c for c in pool if not c.get("blockers")], key=lambda c: c["total"], reverse=True)
    for c in pool:
        if c.get("blockers") and c not in db["rejected"]:
            db["rejected"].append({"topic": c["topic"], "pillar": pillar, "blockers": c["blockers"]})
    db["candidates"] = [c for c in db["candidates"] if not c.get("blockers")]
    if not ok:
        save_db(db)
        raise RuntimeError(f"no topic in pillar {pillar} passed research/originality checks")
    chosen = ok[0]
    chosen["used"] = True
    save_db(db)
    L.info(f"selected topic '{chosen['topic']}' ({pillar}) score {chosen['total']}")
    return chosen
