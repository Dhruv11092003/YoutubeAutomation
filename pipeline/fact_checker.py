"""Fact-checking engine: every factual sentence must trace to verified evidence.

Steps
 1. Identify the central claim and EVERY factual assertion. The scriptwriter's own
    claim list is not trusted: an independent extraction pass reads the narration.
 2. Attach sources (the writer's citations, or a fresh scholarly search for
    unmatched assertions). Original studies and meta-analyses rank first.
 3. Verify each citation bibliographically (Crossref) and each claim textually
    against the abstract (evidence_validator).
 4. Verdict: pass | rewrite (with exact fixes) | reject. Unverifiable claims are
    rewritten or removed, never shipped as fact.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import evidence_validator as EV
from . import log, research
from .source_manager import Source, merge, title_similarity

L = log.get(__name__)

EXTRACT_PROMPT = """List every FACTUAL assertion in this psychology Short narration: anything about studies,
experiments, researchers, numbers, dates, brain regions, or how people generally behave.
Ignore rhetorical questions, the viewer's hypothetical experience, and opinions clearly framed as such.
Narration:
\"\"\"{narration}\"\"\"
Return JSON {{"central_claim": "<the single main claim the video rests on>",
"assertions": [{{"text": "<assertion, as stated>", "kind": "study|statistic|general|neuro|history|quote"}}]}}"""


@dataclass
class FactReport:
    verdict: str = "pending"                 # pass | rewrite | reject
    central_claim: str = ""
    checks: list[EV.ClaimCheck] = field(default_factory=list)
    fixes: list[str] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"verdict": self.verdict, "central_claim": self.central_claim, "fixes": self.fixes, "notes": self.notes,
                "checks": [c.to_dict() for c in self.checks], "sources": [s.to_dict() for s in self.sources]}


def _match(assertion: str, claims: list[dict]) -> dict | None:
    best, score = None, 0.0
    for c in claims:
        s = title_similarity(assertion, c["text"])
        if s > score:
            best, score = c, s
    return best if score >= 0.55 else None


def check_script(script: dict, sources: list[Source], llm, topic: str = "") -> FactReport:
    rep = FactReport()
    by_id = {s.id: s for s in sources}
    for s in sources:
        if not s.verification_notes:
            EV.verify_bibliographic(s)
    narration = " ".join(sc["narration"] for sc in script["scenes"])
    ext = llm.json(EXTRACT_PROMPT.format(narration=narration), temperature=0.0, purpose="claim_extract")
    rep.central_claim = ext.get("central_claim") or script.get("central_claim", "")
    claims = script.get("claims", [])
    items = []
    for a in ext.get("assertions", []):
        c = _match(a["text"], claims)
        cited = [by_id[i] for i in (c or {}).get("source_ids", []) if i in by_id]
        if not cited:  # writer did not cite it: look for evidence independently
            found = research.search([re.sub(r"[^\w\s]", " ", a["text"])[:180]], per_source=4,
                                    topic=topic or a["text"], context=a["text"])[:3]
            for s in found:
                EV.verify_bibliographic(s)
            sources = merge(sources + found)
            by_id = {s.id: s for s in sources}
            cited = [by_id[s.id] for s in found if s.id in by_id]
            if cited:
                rep.notes.append(f"uncited assertion; independent search found {[s.short_cite for s in cited]}")
        if a.get("kind") == "general" and not re.search(r"\d|stud|research|experiment|scien|psycholog", a["text"], re.I) and not cited:
            continue  # everyday framing, not a factual research claim
        items.append((a["text"], cited))
    rep.checks.extend(EV.check_claims(items, llm))
    low = (topic + " " + narration).lower()
    for key, note in EV.replication_notes().items():
        if key in low and not re.search(r"replicat|debate|contested|later stud|weaker|not hold up|mixed|critic", narration, re.I):
            rep.fixes.append(f"Topic involves a contested finding ({key}). Add the nuance: {note}")
    for c in rep.checks:
        if c.status in ("supported", "contested_needs_caveat") and c.status == "supported":
            continue
        if c.status == "contested_needs_caveat":
            rep.fixes.append(f"Add a caveat to: '{c.claim}' — {'; '.join(c.problems)}")
        elif c.status == "needs_hedging":
            rep.fixes.append(f"Rewrite '{c.claim}' as: '{c.suggestion}' ({'; '.join(c.problems)})")
        elif c.status in ("unverifiable", "unsupported"):
            rep.fixes.append(f"Remove or replace '{c.claim}' — {c.status}: {'; '.join(c.problems)}"
                             + (f" Suggested: '{c.suggestion}'" if c.suggestion else ""))
    central = next((c for c in rep.checks if title_similarity(c.claim, rep.central_claim) > 0.6), None)
    if central and central.status == "unsupported":
        rep.verdict = "reject"
        rep.notes.append("central claim is unsupported by the verified evidence")
    elif rep.fixes:
        rep.verdict = "rewrite"
    elif not any(c.status == "supported" for c in rep.checks):
        rep.verdict = "rewrite"
        rep.fixes.append("No claim could be verified against a source; the video needs at least one evidenced finding.")
    else:
        rep.verdict = "pass"
    rep.sources = sources
    return rep
