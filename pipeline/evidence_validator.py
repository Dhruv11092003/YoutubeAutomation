"""Independent evidence validation.

A second LLM opinion is NOT proof. This module verifies evidence mechanically:
  1. Bibliographic: the cited DOI resolves on Crossref and its title/year/first
     author match what the script cites (catches fabricated or garbled citations).
  2. Textual: the sentence claimed to support a claim must actually occur in the
     source's abstract (fuzzy match >= 0.88), so an LLM cannot invent support.
  3. Numeric: every number in a claim must appear in the supporting text.
  4. Design: causal wording ("causes", "makes you", "rewires") is rejected when
     the study design is correlational/observational.
  5. Strength: small samples, single studies and contested findings
     (data/replication_notes.json) require hedged wording.
When the abstract is unavailable, content support is "unverifiable" and the claim
must be softened to what the metadata supports or routed to human review.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import research
from .settings import ROOT
from .source_manager import Source, norm_doi, title_similarity

CAUSAL = re.compile(r"\b(causes?|caused|makes? (you|people|us)|leads? to|results? in|rewires?|changes? your brain|"
                    r"proves?|triggers?|forces?|boosts?|destroys?|damages?)\b", re.I)
HEDGE = re.compile(r"\b(may|might|can|could|suggests?|associated|linked|tend(s|ed)?|on average|in (one|a) study|"
                   r"some|often|more likely|researchers found|found that|appeared)\b", re.I)
NUM = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(%|percent)?")


def replication_notes() -> dict[str, str]:
    p = ROOT / "data" / "replication_notes.json"
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return {k: v for k, v in d.items() if not k.startswith("_")}


def design_of(src: Source) -> tuple[str, int | None]:
    a = (src.abstract or "").lower()
    kind = (src.kind or "").lower()
    if "meta-analy" in a or "meta-analysis" in kind:
        design = "meta-analysis"
    elif "review" in kind or re.search(r"\bwe review\b|\bthis review\b", a):
        design = "review"
    elif re.search(r"random(ly|ized|ised)|assigned to|experiment|manipulat|\bstud(y|ies) \d\b|condition", a):
        design = "experiment"
    elif re.search(r"correlat|associat|cross-sectional|survey|longitudinal|cohort|observational|predict", a):
        design = "correlational"
    else:
        design = "other"
    n = None
    m = (re.search(r"\b[Nn]\s*=\s*(\d{1,3}(?:,\d{3})+|\d+)\b", a) or
         re.search(r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d{2,6})\s+(?:\w+\s+)?(participants|subjects|adults|students|children|people|individuals|patients)\b", a))
    if m:
        try:
            n = int(m.group(1).replace(",", ""))
        except ValueError:
            n = None
    return design, n


def verify_bibliographic(src: Source) -> Source:
    notes = []
    if src.kind == "encyclopedia" and (src.url or "").startswith("https://en.wikipedia.org/"):
        # fetched directly from Wikipedia by us: the text checked is exactly what the article says
        src.bibliographic_verified = True
        src.verification_notes = ["fetched directly from Wikipedia"]
        src.study_design = "reference"  # how things work, not a study: the 'causal wording needs hedging' rule is for studies
        return src
    if not src.doi:
        if src.pmid:
            src.bibliographic_verified = True
            notes.append(f"PubMed record {src.pmid}")
        else:
            notes.append("no DOI or PMID: cannot verify the citation")
        src.verification_notes = notes
        return src
    ref = research.crossref_by_doi(norm_doi(src.doi))
    if not ref:
        src.verification_notes = ["DOI does not resolve on Crossref"]
        return src
    ts = title_similarity(ref.title, src.title)
    year_ok = (ref.year is None or src.year is None or abs((ref.year or 0) - (src.year or 0)) <= 1)
    a1 = (ref.authors[0].split(",")[0].lower() if ref.authors else "")
    auth_ok = not a1 or any(a1 in a.lower() for a in src.authors) or not src.authors
    src.bibliographic_verified = ts >= 0.85 and year_ok and auth_ok
    notes.append(f"crossref title match {ts:.2f}, year {'ok' if year_ok else 'MISMATCH'}, first author {'ok' if auth_ok else 'MISMATCH'}")
    if not src.abstract and ref.abstract:
        src.abstract = ref.abstract
    src.verification_notes = notes
    src.study_design, src.sample_size = design_of(src)
    return src


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if len(s.strip()) > 15]


def quote_in_text(quote: str, text: str, threshold: float = 0.88) -> bool:
    q = re.sub(r"\s+", " ", quote.lower()).strip(" .\"'")
    if not q:
        return False
    t = re.sub(r"\s+", " ", (text or "").lower())
    if q in t:
        return True
    best = max((SequenceMatcher(None, q, s.lower()).ratio() for s in _sentences(text)), default=0)
    return best >= threshold


def numbers_supported(claim: str, support: str) -> list[str]:
    """Numbers in the claim that are absent from the support text (years and ordinals excluded)."""
    supp = support.lower().replace(",", "")
    missing = []
    for m in NUM.finditer(claim.replace(",", "")):
        val = m.group(1)
        if len(val) == 4 and 1850 <= float(val) <= 2100:
            continue  # a year: checked bibliographically
        if float(val) <= 3 and not m.group(2):
            continue  # "two groups", "3 studies" style counts are too noisy
        if val not in supp and str(int(float(val))) not in supp:
            words = {"half": "50", "quarter": "25", "third": "33", "double": "2"}
            if not any(w in supp and val.startswith(v) for w, v in words.items()):
                missing.append(m.group(0).strip())
    return missing


@dataclass
class ClaimCheck:
    claim: str
    source_ids: list[str]
    status: str = "pending"        # supported | needs_hedging | unverifiable | unsupported | contested_needs_caveat
    support_quote: str | None = None
    problems: list[str] = field(default_factory=list)
    suggestion: str | None = None

    def to_dict(self) -> dict:
        return self.__dict__.copy()


SUPPORT_PROMPT = """You are checking one claim from a psychology video script against ONE source abstract.
Claim: "{claim}"
Source: {cite} — "{title}"
Abstract: \"\"\"{abstract}\"\"\"

Return JSON: {{"supported": true|false, "quote": "<the single abstract sentence that best supports the claim, copied EXACTLY, or empty>",
"overstated": true|false, "why": "<one sentence>", "safer_wording": "<a version of the claim the abstract fully supports>",
"main_finding": "<the study's main finding in one plain sentence>", "limitations": ["<limitations stated or evident>"]}}
Rules: supported=true only if the abstract itself states it. Do not use outside knowledge. Copy the quote verbatim."""


BATCH_PROMPT = """You are checking claims from a psychology video script against ONE source abstract.
Source: {cite} — "{title}"
Abstract: \"\"\"{abstract}\"\"\"

Claims:
{claims}

Return JSON {{"main_finding": "<the study's main finding in one plain sentence>",
 "limitations": ["<limitations stated or evident>"],
 "results": [{{"i": <claim number>, "supported": true|false,
   "quote": "<the single abstract sentence that best supports the claim, copied EXACTLY, or empty>",
   "overstated": true|false, "why": "<one sentence>", "safer_wording": "<a version the abstract fully supports>"}}]}}
Rules: supported=true only if the abstract itself states it. Do not use outside knowledge. Copy quotes verbatim.
Return one result per claim number."""


def _precheck(claim: str, sources: list[Source]) -> tuple[ClaimCheck, list[Source]]:
    cc = ClaimCheck(claim, [s.id for s in sources])
    if not sources:
        cc.status, cc.problems = "unsupported", ["no source cited"]
        return cc, []
    verified = [s for s in sources if s.bibliographic_verified]
    if not verified:
        cc.status, cc.problems = "unsupported", ["citation could not be verified: " + "; ".join(n for s in sources for n in s.verification_notes)]
        return cc, []
    with_abs = [s for s in verified if s.abstract and len(s.abstract) > 200]
    if not with_abs:
        cc.status = "unverifiable"
        cc.problems.append("no abstract available to confirm what the study found")
        cc.suggestion = "Keep only what the citation itself establishes, or route to human review."
    return cc, with_abs


def _absorb(s: Source, r: dict) -> None:
    if r.get("main_finding") and not s.main_finding:
        s.main_finding = r["main_finding"]
    for lim in r.get("limitations") or []:
        if lim not in s.limitations:
            s.limitations.append(lim)


def _judge(cc: ClaimCheck, s: Source, r: dict) -> bool:
    """Mechanical, LLM-independent checks of one LLM verdict. Returns True when the claim is settled."""
    claim = cc.claim
    quote = (r.get("quote") or "").strip()
    if not r.get("supported") or not quote:
        cc.problems.append(f"{s.short_cite}: not supported ({r.get('why', '')})")
        cc.suggestion = r.get("safer_wording") or cc.suggestion
        return False
    if not quote_in_text(quote, s.abstract):
        cc.problems.append(f"{s.short_cite}: quoted support does not appear in the abstract (rejected as fabricated support)")
        return False
    missing = numbers_supported(claim, quote + " " + s.abstract)
    if missing:
        cc.problems.append(f"{s.short_cite}: numbers {missing} are not in the source text")
        cc.suggestion = r.get("safer_wording")
        return False
    design = s.study_design or design_of(s)[0]
    hedge = None
    if CAUSAL.search(claim) and design in ("correlational", "other", "review") and not HEDGE.search(claim):
        hedge = f"causal wording but the study design is {design}"
    elif r.get("overstated"):
        hedge = "claim overstates the finding"
    elif s.sample_size and s.sample_size < 40 and not HEDGE.search(claim):
        hedge = f"small sample (n={s.sample_size}); wording should not generalise"
    cc.support_quote = quote
    if hedge:
        cc.status = "needs_hedging"
        cc.problems.append(hedge)
        cc.suggestion = r.get("safer_wording")
        return True
    cc.status = "supported"
    s.claims_supported.append(claim)
    return True


def _finish(cc: ClaimCheck) -> ClaimCheck:
    if cc.status == "pending":
        cc.status = "unsupported"
    low = cc.claim.lower()
    for key, note in replication_notes().items():
        if key in low and cc.status == "supported":
            cc.status = "contested_needs_caveat"
            cc.problems.append(f"contested finding: {note}")
    return cc


def check_claim(claim: str, sources: list[Source], llm) -> ClaimCheck:
    """One claim against its sources (one LLM call per source)."""
    cc, with_abs = _precheck(claim, sources)
    if cc.status != "pending":
        return cc
    for s in with_abs:
        r = llm.json(SUPPORT_PROMPT.format(claim=claim, cite=s.short_cite, title=s.title, abstract=s.abstract[:6000]),
                     temperature=0.0, purpose="claim_support")
        _absorb(s, r)
        if _judge(cc, s, r):
            break
    return _finish(cc)


def check_claims(items: list[tuple[str, list[Source]]], llm) -> list[ClaimCheck]:
    """Many claims at once: ONE LLM call per source covering every claim that cites it (far fewer calls,
    same mechanical verification of each claim)."""
    checks, pending = [], {}
    for idx, (claim, sources) in enumerate(items):
        cc, with_abs = _precheck(claim, sources)
        checks.append(cc)
        if cc.status == "pending":
            for s in with_abs:
                pending.setdefault(s.id, (s, []))[1].append(idx)
    for sid, (s, idxs) in pending.items():
        open_idxs = [i for i in idxs if checks[i].status == "pending"]
        if not open_idxs:
            continue
        listing = "\n".join(f"{n + 1}. {checks[i].claim}" for n, i in enumerate(open_idxs))
        r = llm.json(BATCH_PROMPT.format(cite=s.short_cite, title=s.title, abstract=s.abstract[:6000], claims=listing),
                     temperature=0.0, purpose="claim_support_batch")
        _absorb(s, r)
        by_n = {int(x.get("i", 0)): x for x in r.get("results", []) if str(x.get("i", "")).isdigit()}
        for n, i in enumerate(open_idxs):
            res = by_n.get(n + 1)
            if res is None:  # the batch answer skipped this claim: ask about it on its own
                res = llm.json(SUPPORT_PROMPT.format(claim=checks[i].claim, cite=s.short_cite, title=s.title,
                                                     abstract=s.abstract[:6000]), temperature=0.0, purpose="claim_support")
                _absorb(s, res)
                if not isinstance(res, dict) or "supported" not in res:
                    checks[i].problems.append(f"{s.short_cite}: no verdict returned")
                    continue
            _judge(checks[i], s, res)
    return [_finish(c) for c in checks]
