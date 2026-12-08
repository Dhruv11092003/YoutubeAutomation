#!/usr/bin/env python3
"""Which daily Short is still missing today? (GitHub starts scheduled runs hours late and sometimes not at all, so
every scheduled start makes the next missing one instead of relying on one timer per slot.)

    python tools/next_slot.py            -> prints hindi | psychology | body | science | none
    python tools/next_slot.py --mark X   -> records one attempt at slot X today

Standard library only (runs before any dependency is installed). Days are UTC days. A slot counts as done when its
history file has a production generated today; a slot is given up for the day after MAX_ATTEMPTS starts (so a broken
topic or service cannot burn the whole day's minutes).
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# The making order (owner, 2026-11-20: 2 Hindi + 2 English a day). Hindi comes first: its first publishing time
# (12:30 IST) is the earliest. Areas missing from channel.json "daily_slots" are not made.
ORDER = ["hindi", "build", "psychology", "hindi", "science", "body"]
MAX_ATTEMPTS = 2
# a Short postponed because the model it needs was busy is not a failed attempt: it is skipped for this long, so the
# chain moves on, and a later scheduled start (every 3 hours) tries it again
POSTPONE_MINUTES = 150
# must match pipeline/topic_selector.GROUPS (checked by tests/test_units.py)
BODY = {"body_mechanics", "body_myths", "senses_sleep"}
SCIENCE = {"everyday_physics", "science_experiments", "hidden_science"}
BUILD = {"how_its_built"}
LOG = ROOT / "data" / "slot_log.json"


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def group_of(pillar: str) -> str:
    return ("body" if pillar in BODY else "science" if pillar in SCIENCE else "build" if pillar in BUILD
            else "psychology")


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def done_today(day: str) -> dict:
    """How many Shorts of each slot were made today."""
    done: dict = {}
    def add(slot):
        done[slot] = done.get(slot, 0) + 1
    for v in _load(ROOT / "data" / "history.json").get("videos", []):
        if str(v.get("generated_at", "")).startswith(day):
            add(group_of(v.get("pillar") or ""))
    for v in _load(ROOT / "data" / "en_story" / "history.json").get("videos", []):
        if str(v.get("generated_at", "")).startswith(day):
            add("science")
    for v in _load(ROOT / "data" / "hi" / "history.json").get("videos", []):
        if str(v.get("generated_at", "")).startswith(day):
            add("hindi")
    return done


def plan() -> list:
    """Today's Shorts in making order, e.g. ["hindi", "psychology", "hindi", "science"]."""
    ch = _load(ROOT / "channel.json")
    hi = _load(ROOT / "channels" / "hi.json")
    en_slots = ch.get("daily_slots", ["psychology", "body", "science"])
    n_hi = int(hi.get("shorts_per_day", 1)) if hi.get("samples_approved") else 0
    out, seen_hi = [], 0
    for s in ORDER:
        if s == "hindi":
            if seen_hi < n_hi:
                out.append(s)
                seen_hi += 1
        elif ch.get("samples_approved") and s in en_slots:
            out.append(s)
    out += ["hindi"] * (n_hi - seen_hi)
    return out


def next_slot(day: str | None = None, now: datetime | None = None) -> str:
    day = day or today()
    now = now or datetime.now(timezone.utc)
    done, tries = done_today(day), _load(LOG).get(day, {})
    paused = tries.get("_postponed", {})
    hi_after = _load(ROOT / "channels" / "hi.json").get("make_after_utc")  # e.g. "08:15": after Gemini's reset
    want: dict = {}
    for s in plan():
        want[s] = want.get(s, 0) + 1
        if s in paused and (now - datetime.fromisoformat(paused[s])).total_seconds() < POSTPONE_MINUTES * 60:
            continue
        if s == "hindi" and hi_after and now.strftime("%H:%M") < hi_after:
            continue
        if done.get(s, 0) < want[s] and tries.get(s, 0) < MAX_ATTEMPTS * want[s]:
            return s
    return "none"


def postponed(slot: str, day: str | None = None, now: datetime | None = None) -> None:
    """Undo the attempt count for a postponed Short and remember when it was postponed."""
    day = day or today()
    now = now or datetime.now(timezone.utc)
    log = _load(LOG)
    d = log.setdefault(day, {})
    d[slot] = max(0, d.get(slot, 0) - 1)
    d.setdefault("_postponed", {})[slot] = now.isoformat()
    LOG.write_text(json.dumps(log, indent=1), encoding="utf-8")


def mark(slot: str, day: str | None = None) -> None:
    day = day or today()
    log = _load(LOG)
    log = {d: v for d, v in log.items() if d >= sorted(list(log) + [day])[-7:][0]}  # keep about a week
    log.setdefault(day, {})[slot] = log.get(day, {}).get(slot, 0) + 1
    LOG.write_text(json.dumps(log, indent=1), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mark")
    ap.add_argument("--postponed")
    a = ap.parse_args()
    if a.mark:
        mark(a.mark)
    elif a.postponed:
        postponed(a.postponed)
    else:
        print(next_slot())
    sys.exit(0)
