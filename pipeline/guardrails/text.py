"""Shared text utilities for the guardrails (dependency-free)."""
from __future__ import annotations

import math
import re
from collections import Counter

STOPWORDS = set("""a an and are as at be been but by can could did do does for from had has have he her his how i if in
into is it its just like may me might more most my no not of on or our out she so some than that the their them then
there these they this those to too up us very was we were what when where which who why will with would you your
yours about also because been being both each few here itself only own same should such through under until while
""".split())


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def content_words(text: str) -> list[str]:
    return [w for w in words(text) if w not in STOPWORDS and len(w) > 2]


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def shingles(text: str, n: int = 3) -> set[tuple[str, ...]]:
    w = words(text)
    return {tuple(w[i:i + n]) for i in range(max(0, len(w) - n + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def cosine(a: list[str], b: list[str]) -> float:
    ca, cb = Counter(a), Counter(b)
    dot = sum(ca[k] * cb[k] for k in ca)
    na = math.sqrt(sum(v * v for v in ca.values()))
    nb = math.sqrt(sum(v * v for v in cb.values()))
    return dot / (na * nb) if na and nb else 0.0


def similarity(a: str, b: str) -> float:
    """0..1 blend of phrase overlap (3-gram Jaccard) and vocabulary overlap (content-word cosine).

    Superficial rewrites keep the vocabulary but break phrasing, so both are needed.
    """
    return 0.5 * min(1.0, 1.5 * jaccard(shingles(a), shingles(b))) + 0.5 * cosine(content_words(a), content_words(b))


def find_phrases(text: str, phrases: list[str]) -> list[str]:
    low = (text or "").lower()
    return [p for p in phrases if re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", low)]
