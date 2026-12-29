"""Per-item, per-stage progress so a run cut off by Kaggle's session cap resumes cleanly.

progress.json lives in the working directory and is mirrored to Drive
(ContentFactory/state/<week>/progress.json) after every stage, so the Sunday resume run,
which starts on a fresh machine, skips finished items and re-uses their uploaded files.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

STAGES = ("script", "audio", "visuals", "composite", "upload")


class Checkpoint:
    def __init__(self, path: Path, push: Callable[[dict[str, Any]], None] | None = None,
                 initial: dict[str, Any] | None = None, pull: Callable[[], dict[str, Any] | None] | None = None):
        self.path = Path(path)
        self.push = push
        self.pull = pull     # the Drive copy right now: two machines (Kaggle, the Study runners) share one file
        self.data: dict[str, Any] = {"items": {}}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        if initial:  # the Drive copy from an earlier session wins for stages it has
            for item_id, rec in initial.get("items", {}).items():
                mine = self.data["items"].setdefault(item_id, {"stages": {}})
                for stage, val in rec.get("stages", {}).items():
                    mine["stages"].setdefault(stage, val)
            for key, val in initial.items():   # other records, e.g. which videos were already re-made
                if key != "items" and isinstance(val, dict):
                    mine = self.data.setdefault(key, {})
                    for k, v in val.items():
                        mine.setdefault(k, v)
            if isinstance(initial.get("plan"), list) and isinstance(self.data.get("plan"), list):
                self.data["plan"] = union_plans(self.data["plan"], initial["plan"])
            elif isinstance(initial.get("plan"), list):
                self.data["plan"] = initial["plan"]
                self.data.setdefault("plan_version", initial.get("plan_version", 1))

    def stage(self, item_id: str, stage: str) -> dict[str, Any] | None:
        return self.data["items"].get(item_id, {}).get("stages", {}).get(stage)

    def done(self, item_id: str, stage: str) -> bool:
        rec = self.stage(item_id, stage)
        return bool(rec and rec.get("done"))

    def item_done(self, item_id: str) -> bool:
        return self.done(item_id, "upload")

    def mark(self, item_id: str, stage: str, **data: Any) -> None:
        rec = self.data["items"].setdefault(item_id, {"stages": {}})
        rec["stages"][stage] = {"done": True, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **data}
        rec["updated"] = time.time()
        self.save()

    def reset(self, item_id: str, *stages: str) -> None:
        """Forget stages (and every later stage) so the next attempt redoes them."""
        rec = self.data["items"].get(item_id)
        if not rec:
            return
        first = min((STAGES.index(s) for s in stages if s in STAGES), default=len(STAGES))
        for s in STAGES[first:]:
            rec.get("stages", {}).pop(s, None)
        rec["updated"] = time.time()
        self.save()

    def fail(self, item_id: str, stage: str, error: str) -> None:
        rec = self.data["items"].setdefault(item_id, {"stages": {}})
        errs = rec.setdefault("errors", [])
        errs.append({"stage": stage, "error": error[:500], "at": time.time()})
        rec["errors"] = errs[-5:]
        rec["updated"] = time.time()
        self.save()

    def failures(self, item_id: str) -> int:
        return len(self.data["items"].get(item_id, {}).get("errors", []))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
        if self.push:
            try:
                remote = self.pull() if self.pull else None
                self.push(merge_remote(self.data, remote) if remote else self.data)
            except Exception as exc:  # a Drive hiccup must not lose local progress
                print(f"[checkpoint] remote mirror failed: {type(exc).__name__}: {str(exc)[:160]}")


def union_plans(mine: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Both machines' plan items (mine first for an id both have), in publish order."""
    ids = {i.get("id") for i in mine}
    out = list(mine) + [i for i in theirs if i.get("id") not in ids]
    return sorted(out, key=lambda i: str(i.get("publish_at", "")))


def merge_remote(mine: dict[str, Any], remote: dict[str, Any]) -> dict[str, Any]:
    """What to write back to Drive: per item, whichever side changed it last (a reset counts as a change, so a
    redo is not undone); items only the other machine knows are kept; plans are joined."""
    out = json.loads(json.dumps(mine))
    for item_id, rec in (remote.get("items") or {}).items():
        local = out["items"].get(item_id)
        if local is None or float(rec.get("updated", 0)) > float(local.get("updated", 0)):
            out["items"][item_id] = rec
    for key, val in remote.items():
        if key not in ("items", "plan") and isinstance(val, dict):
            mine_val = out.setdefault(key, {})
            if isinstance(mine_val, dict):
                for k, v in val.items():
                    mine_val.setdefault(k, v)
    if isinstance(remote.get("plan"), list):
        out["plan"] = union_plans(out.get("plan") or [], remote["plan"])
    return out


class TimeGuard:
    """Stops new work once the session budget is used, leaving room to upload and checkpoint."""

    def __init__(self, budget_hours: float, start: float | None = None):
        self.budget = budget_hours * 3600
        self.start = start if start is not None else time.time()

    def elapsed(self) -> float:
        return time.time() - self.start

    def remaining(self) -> float:
        return self.budget - self.elapsed()

    def allows(self, estimate_seconds: float) -> bool:
        return self.remaining() > estimate_seconds
