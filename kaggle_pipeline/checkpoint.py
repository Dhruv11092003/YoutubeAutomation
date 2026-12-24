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
                 initial: dict[str, Any] | None = None):
        self.path = Path(path)
        self.push = push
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
        self.save()

    def reset(self, item_id: str, *stages: str) -> None:
        """Forget stages (and every later stage) so the next attempt redoes them."""
        rec = self.data["items"].get(item_id)
        if not rec:
            return
        first = min((STAGES.index(s) for s in stages if s in STAGES), default=len(STAGES))
        for s in STAGES[first:]:
            rec.get("stages", {}).pop(s, None)
        self.save()

    def fail(self, item_id: str, stage: str, error: str) -> None:
        rec = self.data["items"].setdefault(item_id, {"stages": {}})
        errs = rec.setdefault("errors", [])
        errs.append({"stage": stage, "error": error[:500], "at": time.time()})
        rec["errors"] = errs[-5:]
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
                self.push(self.data)
            except Exception as exc:  # a Drive hiccup must not lose local progress
                print(f"[checkpoint] remote mirror failed: {type(exc).__name__}: {str(exc)[:160]}")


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
