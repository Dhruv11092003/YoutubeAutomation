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
import calendar
import json
import math
import os
import sys
import urllib.request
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
FACTORY_FILE = "factory_schedule.json"   # in data/, written by publisher/youtube_publisher.py
FACTORY_SLOT = {"english": "science", "hindi": "hindi"}
# GitHub Actions budget (owner, 2026-12-10: the account includes 3,000 minutes a month and must never be charged).
# Production stops at BUDGET_MINUTES, which leaves a margin for CI and the analytics job; before that, each day gets
# an equal share of what is left and only as many Shorts as that share pays for (Hindi first: it is the one growing).
BUDGET_MINUTES = 2700
MINUTES_PER_SHORT = 20   # measured December 2026: a production job takes 14-17 minutes, plus the decide job


def minutes_used(now: datetime) -> tuple[int, int] | None:
    """(this month's Actions minutes so far, of which today) for this repository, a slightly high estimate from the
    run list (each job is billed rounded up to the minute). None when the API cannot be read."""
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        return None
    start, total, today_m, page = now.strftime("%Y-%m-01"), 0, 0, 1
    try:
        while True:
            req = urllib.request.Request(
                f"https://api.github.com/repos/{repo}/actions/runs?created=%3E%3D{start}&per_page=100&page={page}",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
            runs = json.load(urllib.request.urlopen(req, timeout=30)).get("workflow_runs", [])
            for r in runs:
                a = datetime.fromisoformat(r["run_started_at"].replace("Z", "+00:00"))
                b = now if r.get("status") != "completed" else datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
                m = math.ceil(max(0.0, (b - a).total_seconds()) / 60) + 1
                total += m
                if r["run_started_at"][:10] == now.date().isoformat():
                    today_m += m
            if len(runs) < 100:
                return total, today_m
            page += 1
    except Exception as exc:  # never block the channel on a flaky API call; the margin covers a missed check
        print(f"budget check unavailable: {exc}", file=sys.stderr)
        return None


def shorts_affordable(now: datetime, used: tuple[int, int] | None) -> int | None:
    """How many Shorts today's share of the monthly budget pays for (None = no limit known)."""
    if used is None:
        return None
    total, today_m = used
    if total >= BUDGET_MINUTES:
        return 0
    days_left = calendar.monthrange(now.year, now.month)[1] - now.day + 1
    share = (BUDGET_MINUTES - (total - today_m)) / days_left
    return max(0, int(share // MINUTES_PER_SHORT))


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
    # Shorts the Kaggle content factory has already scheduled for this day count as made (it publishes 1 English and
    # 1 Hindi a day; this pipeline then only makes the rest, and fills in on any day the factory has nothing)
    for s in _load(ROOT / "data" / FACTORY_FILE).get("slots", []):
        if str(s.get("publish_at", "")).startswith(day) and s.get("channel") in FACTORY_SLOT:
            add(FACTORY_SLOT[s["channel"]])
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


def next_slot(day: str | None = None, now: datetime | None = None, used: tuple[int, int] | None = None) -> str:
    day = day or today()
    now = now or datetime.now(timezone.utc)
    done, tries = done_today(day), _load(LOG).get(day, {})
    cap = shorts_affordable(now, used)
    if cap is not None:
        attempts = sum(v for k, v in tries.items() if not k.startswith("_"))
        if attempts >= cap:
            print(f"Actions budget: {used[0]} of {BUDGET_MINUTES} minutes used this month; today's share pays for "
                  f"{cap} production run(s), {attempts} already started", file=sys.stderr)
            return "none"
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
        now = datetime.now(timezone.utc)
        used = minutes_used(now)
        if used:
            print(f"Actions minutes this month (estimate): {used[0]} (today {used[1]}); budget {BUDGET_MINUTES}",
                  file=sys.stderr)
        print(next_slot(now=now, used=used))
    sys.exit(0)
