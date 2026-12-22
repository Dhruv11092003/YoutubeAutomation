"""Daily watchdog for the weekly Kaggle run (runs in GitHub Actions, about 30 s, no GPU).

Kaggle can end a session early (12 h cap, a crash, a cancelled queue entry). Each day the
trigger workflow asks this module whether to push the kernel again:

* a run is running on Kaggle                -> no
* a run is still queued                     -> yes: the trigger drops the queued run and pushes again
* the coming week's summary says complete   -> no
* already pushed MAX_PUSHES times this week -> no, and warn (something keeps failing)
* otherwise                                 -> yes; the runner resumes from the Drive checkpoints

Writes ``go=true|false`` to $GITHUB_OUTPUT and records each push in state/<W>/watchdog.json.

    KERNEL_STATUS="$(kaggle kernels status owner/slug)" python -m kaggle_pipeline.watchdog
"""
from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from typing import Any

from . import config, drive_sync, manifest as mf

MAX_PUSHES = 7   # one watchdog run a day; each run tries up to 5 pushes, 5 minutes apart


def kernel_state(status_text: str) -> str:
    """'... has status "KernelWorkerStatus.QUEUED"' -> 'queued'; unknown text -> ''."""
    m = re.search(r"KernelWorkerStatus\.([A-Z_]+)", status_text or "")
    if m:
        return m.group(1).lower()
    low = (status_text or "").lower()
    for word in ("queued", "running", "complete", "error", "cancel"):
        if word in low:
            return word
    return ""


def decide(summary: dict[str, Any] | None, status_text: str, pushes: int, plan_version: int,
           max_pushes: int = MAX_PUSHES) -> tuple[bool, str]:
    state = kernel_state(status_text)
    if state == "running":
        return False, "a Kaggle run is running"
    if summary and not summary.get("dry_run") and summary.get("complete") \
            and int(summary.get("plan_version", 0) or 0) == plan_version:
        return False, f"week {summary.get('week')} is complete"
    if pushes >= max_pushes:
        return False, f"already pushed {pushes} times this week; check state/<week>/run_*.log on Drive"
    pending = (summary or {}).get("pending")
    why = "no finished run yet" if not summary else (f"{pending} item(s) still to make" if pending is not None
                                                      else "last run predates the completion marker")
    return True, f"pushing again ({why}; Kaggle {state or 'idle'})"


def main() -> int:
    factory = config.load_factory()
    week = os.environ.get("WATCHDOG_WEEK") or mf.target_week()
    plan_version = int(factory["quality"].get("plan_version", 1))
    storage = drive_sync.DriveSync.from_secrets(factory)
    folder = drive_sync.state_folder(week)
    summary = storage.read_json(folder, "summary.json")
    log = storage.read_json(folder, "watchdog.json") or {"pushes": []}
    go, why = decide(summary, os.environ.get("KERNEL_STATUS", ""), len(log.get("pushes", [])), plan_version)
    print(f"watchdog {week}: {'PUSH' if go else 'skip'} - {why}")
    if not go and why.startswith("already pushed"):
        print(f"::warning::Kaggle watchdog stopped for {week}: {why}")
    if go:
        log.setdefault("pushes", []).append({"at": mf.iso(datetime.now(timezone.utc)), "why": why})
        storage.upload_json(log, folder, "watchdog.json")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"go={'true' if go else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
