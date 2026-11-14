"""Text embeddings for semantic duplicate detection.

Primary: Gemini embedding model (when a key is configured).
Fallback: local hashed character+word n-gram TF vectors (no download, deterministic).
The fallback catches paraphrases far better than word Jaccard, but it is weaker than
true semantic embeddings, so thresholds are calibrated per backend (see THRESHOLDS).
"""
from __future__ import annotations

import hashlib
import math
import re

DIM = 2048
THRESHOLDS = {  # cosine similarity at which two scripts/hooks count as "too similar"
    "gemini": {"script": 0.88, "hook": 0.90, "topic": 0.86},
    "local": {"script": 0.55, "hook": 0.62, "topic": 0.60},
}


def _features(text: str) -> list[str]:
    t = re.sub(r"\s+", " ", text.lower())
    words = re.findall(r"[a-z0-9']+", t)
    stems = [w[:6] for w in words if len(w) > 2]
    feats = [f"w:{w}" for w in stems] * 2 + [f"b:{a}_{b}" for a, b in zip(stems, stems[1:])]
    s = re.sub(r"[^a-z ]", "", t)
    feats += [f"c:{s[i:i + 4]}" for i in range(0, max(0, len(s) - 3))]
    return feats


def local_embed(text: str) -> list[float]:
    v = [0.0] * DIM
    for f in _features(text):
        h = int(hashlib.md5(f.encode()).hexdigest(), 16)
        v[h % DIM] += 1.0 if (h >> 12) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1
    nb = math.sqrt(sum(x * x for x in b)) or 1
    return dot / (na * nb)


def embed(texts: list[str], llm=None) -> tuple[str, list[list[float]]]:
    if llm is not None and hasattr(llm, "embed"):
        vecs = llm.embed(texts)
        if vecs:
            return "gemini", vecs
    return "local", [local_embed(t) for t in texts]
