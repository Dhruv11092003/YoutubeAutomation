"""Research sources: one normalised record per paper, regardless of which index found it."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from pathlib import Path


@dataclass
class Source:
    title: str
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    doi: str | None = None
    url: str | None = None
    venue: str | None = None
    kind: str | None = None            # journal-article, review, book-chapter, preprint...
    abstract: str | None = None
    citations: int | None = None
    found_via: list[str] = field(default_factory=list)
    pmid: str | None = None
    # filled by evidence_validator
    bibliographic_verified: bool = False
    verification_notes: list[str] = field(default_factory=list)
    main_finding: str | None = None
    limitations: list[str] = field(default_factory=list)
    claims_supported: list[str] = field(default_factory=list)
    study_design: str | None = None    # experiment | correlational | meta-analysis | review | other
    sample_size: int | None = None

    @property
    def id(self) -> str:
        if self.doi:
            return "doi:" + self.doi.lower()
        return "t:" + re.sub(r"[^a-z0-9]", "", self.title.lower())[:60] + f":{self.year}"

    @property
    def short_cite(self) -> str:
        if self.kind == "encyclopedia":
            return f"Wikipedia: {self.title}"
        names = [a.split(",")[0].split()[-1] for a in self.authors if a.strip()]
        who = names[0] if len(names) == 1 else f"{names[0]} & {names[1]}" if len(names) == 2 else f"{names[0]} et al." if names else "Unknown"
        return f"{who} ({self.year or 'n.d.'})"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["id"], d["short_cite"] = self.id, self.short_cite
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Source":
        keys = cls.__dataclass_fields__.keys()
        return cls(**{k: v for k, v in d.items() if k in keys})


def norm_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    d = doi.strip().lower()
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d)
    d = d.replace("//", "/")  # PubMed sometimes returns 10.1037//0022-...
    return d or None


def title_similarity(a: str, b: str) -> float:
    na = re.sub(r"[^a-z0-9 ]", "", (a or "").lower())
    nb = re.sub(r"[^a-z0-9 ]", "", (b or "").lower())
    return SequenceMatcher(None, na, nb).ratio()


def merge(sources: list[Source]) -> list[Source]:
    """De-duplicate by DOI, then by near-identical title+year; merge fields."""
    out: list[Source] = []
    for s in sources:
        s.doi = norm_doi(s.doi)
        match = next((o for o in out if (s.doi and o.doi == s.doi) or
                      (title_similarity(o.title, s.title) > 0.92 and (o.year == s.year or not o.year or not s.year))), None)
        if not match:
            out.append(s)
            continue
        for f in ("doi", "url", "venue", "kind", "abstract", "pmid", "year"):
            if not getattr(match, f) and getattr(s, f):
                setattr(match, f, getattr(s, f))
        if s.abstract and match.abstract and len(s.abstract) > len(match.abstract):
            match.abstract = s.abstract
        if not match.authors and s.authors:
            match.authors = s.authors
        match.citations = max(match.citations or 0, s.citations or 0) or None
        match.found_via = sorted(set(match.found_via + s.found_via))
    return out


def save(sources: list[Source], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([s.to_dict() for s in sources], indent=2), encoding="utf-8")
    return path


def load(path: Path) -> list[Source]:
    return [Source.from_dict(d) for d in json.loads(path.read_text(encoding="utf-8"))] if path.exists() else []


def references_text(sources: list[Source]) -> str:
    lines = []
    for s in sources:
        auth = ", ".join(s.authors[:6]) + (" et al." if len(s.authors) > 6 else "")
        link = f"https://doi.org/{s.doi}" if s.doi else (s.url or "")
        lines.append(f"- {auth} ({s.year}). {s.title}. {s.venue or ''}. {link}".replace(" . ", " "))
        if s.main_finding:
            lines.append(f"    Finding: {s.main_finding}")
        if s.limitations:
            lines.append(f"    Limitations: {'; '.join(s.limitations)}")
        if s.claims_supported:
            lines.append(f"    Supports: {' | '.join(s.claims_supported)}")
    return "\n".join(lines)
