"""Record of every generated video, plus semantic duplicate detection.

data/history.json  {"version": 2, "videos": [ ...records... ]}
A legacy file that is a plain list (the original pipeline's format) is migrated in
place on first load, after a timestamped backup is written to data/backups/.
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from . import embeddings as E
from .settings import ROOT

PATH = ROOT / "data" / "history.json"
FIELDS_CHECKED = ("topic", "hook", "script", "conclusion", "examples")


def _backup(path: Path) -> None:
    b = path.parent / "backups"
    b.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, b / f"{path.stem}.{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}")


def load(path: Path | None = None) -> dict:
    path = path or PATH
    if not path.exists():
        return {"version": 2, "videos": []}
    data = json.loads(path.read_text(encoding="utf-8") or "{}")
    if isinstance(data, list):  # legacy format: list of entries
        _backup(path)
        vids = []
        for e in data:
            if isinstance(e, str):
                e = {"topic": e}
            vids.append({"production_id": e.get("id") or e.get("production_id") or f"legacy-{len(vids) + 1}",
                         "topic": e.get("topic") or e.get("title", ""), "pillar": e.get("pillar") or e.get("category"),
                         "hook": e.get("hook", ""), "script": e.get("script", ""), "generated_at": e.get("date") or e.get("created_at"),
                         "status": e.get("status", "legacy"), "legacy": e})
        data = {"version": 2, "videos": vids}
        save(data, path)
    data.setdefault("videos", [])
    return data


def save(data: dict, path: Path | None = None) -> None:
    path = path or PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _as_text(x) -> str:
    """Models sometimes return list items as objects ({"example": "..."}): keep only their text."""
    if isinstance(x, dict):
        return " ".join(str(v) for v in x.values() if isinstance(v, (str, int, float)))
    return str(x or "")


def _texts(rec: dict) -> dict[str, str]:
    return {"topic": rec.get("topic", "") + " " + (rec.get("angle") or ""), "hook": rec.get("hook", ""),
            "script": rec.get("script", ""), "conclusion": rec.get("conclusion", ""),
            "examples": " | ".join(_as_text(x) for x in (rec.get("examples") if isinstance(rec.get("examples"), list) else [rec.get("examples") or ""]))}


def ensure_embeddings(rec: dict, backend_llm=None) -> dict:
    """Embeddings are stored per backend so a later Gemini key doesn't mix vector spaces."""
    texts = _texts(rec)
    emb = rec.setdefault("embeddings", {})
    for backend in ("local",) + (("gemini",) if backend_llm is not None else ()):
        if backend in emb and set(emb[backend]) >= {k for k, v in texts.items() if v}:
            continue
        keys = [k for k, v in texts.items() if v]
        if not keys:
            continue
        b, vecs = E.embed([texts[k] for k in keys], backend_llm if backend == "gemini" else None)
        if b == backend:
            emb[backend] = {k: [round(x, 5) for x in v] for k, v in zip(keys, vecs)}
    return rec


def similarity_report(candidate: dict, history: dict, llm=None, last_n: int | None = None) -> dict:
    """Max cosine similarity of each field against history; flags duplicates using backend thresholds."""
    cand = ensure_embeddings(dict(candidate), llm)
    backend = "gemini" if llm is not None and "gemini" in cand.get("embeddings", {}) else "local"
    th = E.THRESHOLDS[backend]
    vids = history["videos"][-last_n:] if last_n else history["videos"]
    out = {"backend": backend, "max": {}, "nearest": {}, "duplicates": []}
    for field in FIELDS_CHECKED:
        cv = cand["embeddings"].get(backend, {}).get(field)
        if not cv:
            continue
        best, who = 0.0, None
        for v in vids:
            if v.get("production_id") == candidate.get("production_id"):
                continue
            ensure_embeddings(v, llm if backend == "gemini" else None)
            hv = v.get("embeddings", {}).get(backend, {}).get(field)
            if hv:
                s = E.cosine(cv, hv)
                if s > best:
                    best, who = s, v.get("production_id")
        out["max"][field], out["nearest"][field] = round(best, 3), who
        limit = th.get("script" if field in ("script", "examples", "conclusion") else field, th["script"])
        if field == "conclusion":
            limit = th["hook"]
        if best >= limit:
            out["duplicates"].append(f"{field} too similar to {who} ({best:.2f} >= {limit})")
    return out


def recent_structures(history: dict, n: int = 5) -> list[list[str]]:
    return [v.get("structure", []) for v in history["videos"][-n:]]


def add(record: dict, path: Path | None = None, llm=None) -> None:
    path = path or PATH
    data = load(path)
    record = ensure_embeddings(record, llm)
    data["videos"] = [v for v in data["videos"] if v.get("production_id") != record.get("production_id")] + [record]
    save(data, path)


def covered_topics(history: dict) -> list[str]:
    return [v.get("topic", "") for v in history["videos"] if v.get("topic")]
