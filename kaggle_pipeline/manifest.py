"""Weekly schedule planning and weekly_manifest.json handling.

publish_at values are exact ISO-8601 times with the channel's UTC offset, e.g.
"2027-01-04T16:00:00-05:00" (US/Eastern for English and Study) or
"2027-01-04T20:00:00+05:30" (IST for Hindi). Daylight saving is handled by zoneinfo.
"""
from __future__ import annotations

import copy
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from . import schemas

# Statuses after which the publisher owns the item; a re-run of the batch never resets them.
PUBLISHER_STATES = {"uploading", "scheduled", "published", "uploaded"}


def week_id(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_monday(week: str) -> date:
    y, w = week.split("-W")
    return date.fromisocalendar(int(y), int(w), 1)


def target_week(now: datetime | None = None) -> str:
    """The batch on Saturday/Sunday produces the following Monday-Sunday week."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    days_ahead = (7 - today.weekday()) % 7 or 7
    return week_id(today + timedelta(days=days_ahead))


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def plan_slots(channel: dict[str, Any], week: str) -> list[dict[str, Any]]:
    """Every (kind, publish_at) slot for one channel in one ISO week, in time order."""
    tz = ZoneInfo(channel["schedule"]["timezone"])
    monday = week_monday(week)
    slots = []
    for rule in channel["schedule"]["slots"]:
        hh, mm = (int(x) for x in str(rule["time"]).split(":"))
        for day in rule["days"]:
            local = datetime.combine(monday + timedelta(days=int(day)), time(hh, mm), tzinfo=tz)
            slots.append({"kind": rule.get("kind", "short"), "publish_at": local})
    slots.sort(key=lambda s: s["publish_at"])
    counters: dict[str, int] = {}
    for s in slots:
        counters[s["kind"]] = counters.get(s["kind"], 0) + 1
        s["index"] = counters[s["kind"]]
        s["id"] = f"{week.lower()}-{channel['name']}-{s['kind']}-{s['index']}"
    return slots


def make_item(channel: dict[str, Any], slot: dict[str, Any], script: dict[str, Any], *,
              drive_file_id: str | None = None, thumbnail_file_id: str | None = None,
              duration: float | None = None) -> dict[str, Any]:
    yt = channel["youtube"]
    kind = slot["kind"]
    template = yt.get(f"title_template_{kind}") or yt.get("title_template") or "{title}"
    title = template.format(title=script["title"]).strip()
    if len(title) > 100:
        title = title[:97].rstrip() + "..."
    hook = first_line(script)
    description = yt.get("description_template", "{description}").format(
        hook=hook, description=script.get("description", ""), chapters=chapters_text(script),
        cta=script.get("cta", "")).strip()
    description = re.sub(r"\n{3,}", "\n\n", description).replace("Chapters:\n\n#", "#")
    tags = list(dict.fromkeys([*script.get("tags", []), *yt.get("base_tags", [])]))
    while tags and len(",".join(tags)) > 480:  # YouTube caps tags at 500 characters in total
        tags.pop()
    return {
        "id": slot["id"],
        "channel": channel["name"],
        "kind": kind,
        "title": title,
        "description": description[:5000],
        "tags": tags,
        "publish_at": iso(slot["publish_at"]),
        "timezone": channel["schedule"]["timezone"],
        "drive_file_id": drive_file_id,
        "thumbnail_file_id": thumbnail_file_id,
        "status": "rendered",
        "youtube_video_id": None,
        "privacy": yt.get("privacy", "private"),
        "ai_disclosure": bool(yt.get("ai_disclosure", True)),
        "category_id": str(yt.get("category_id", "27")),
        "language": channel["language"],
        "duration_seconds": round(duration, 2) if duration else None,
        "attempts": 0,
        "error": None,
    }


def first_line(script: dict[str, Any]) -> str:
    if script.get("beats"):
        return script["beats"][0]["text"]
    if script.get("segments"):
        return script["segments"][0]["narration"].split(". ")[0].strip()
    return ""


def chapters_text(script: dict[str, Any]) -> str:
    """YouTube chapters (needs segment start times, which the compositor records)."""
    lines = []
    for seg in script.get("segments", []):
        if "start" in seg and seg.get("heading"):
            s = int(seg["start"])
            lines.append(f"{s // 60}:{s % 60:02d} {seg['heading']}")
    if lines and not lines[0].startswith("0:00"):
        lines[0] = "0:00" + lines[0][lines[0].index(" "):]
    return "\n".join(lines)


def new_manifest(week: str, *, dry_run: bool = False) -> dict[str, Any]:
    return {"week": week, "generated_at": iso(datetime.now(timezone.utc)), "dry_run": dry_run, "items": []}


def upsert(manifest: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Add or refresh an item, never undoing what the publisher already did."""
    items = manifest["items"]
    for i, old in enumerate(items):
        if old["id"] == item["id"]:
            # a new redo of this item (its mark differs from the one on record); the Drive file id is no guide,
            # because the batch uploads the new video into the same file
            remake = bool(item.get("remade")) and item.get("remade") != old.get("remade")
            if old.get("status") in PUBLISHER_STATES and not remake:
                return old
            if remake:   # runner --redo: the new video takes over; the old upload stays on record for a person
                gone = [*(old.get("replaced_video_ids") or []), *([old["youtube_video_id"]] if old.get("youtube_video_id") else [])]
                item = {**item, "replaced_video_ids": gone}
            items[i] = item
            break
    else:
        items.append(item)
    items.sort(key=lambda it: parse_iso(it["publish_at"]))
    manifest["generated_at"] = iso(datetime.now(timezone.utc))
    return item


def merge(remote: dict[str, Any] | None, local: dict[str, Any]) -> dict[str, Any]:
    """Combine the Drive copy (publisher state) with the batch's copy (new renders)."""
    if not remote:
        return copy.deepcopy(local)
    out = copy.deepcopy(remote)
    for item in local["items"]:
        upsert(out, copy.deepcopy(item))
    out["dry_run"] = bool(local.get("dry_run")) and bool(remote.get("dry_run", True))
    return out


def validate(manifest: dict[str, Any]) -> list[str]:
    errors = schemas.validate(manifest, schemas.MANIFEST)
    seen = set()
    for item in manifest.get("items", []):
        if item.get("id") in seen:
            errors.append(f"duplicate item id {item['id']}")
        seen.add(item.get("id"))
    return errors


def due_items(manifest: dict[str, Any], now: datetime, lookahead_hours: float,
              schedule_ahead: dict[str, bool]) -> list[dict[str, Any]]:
    """Items the publisher should upload now.

    schedule_ahead[channel] True: upload anything due within the look-ahead window as private
    with publishAt (YouTube releases it on time). False: upload only once publish_at has
    passed (it stays private/unlisted for a human to release).
    """
    out = []
    for item in manifest.get("items", []):
        if item.get("status") not in ("rendered", "failed") or not item.get("drive_file_id"):
            continue
        if item.get("status") == "failed" and int(item.get("attempts", 0)) >= 3:
            continue
        when = parse_iso(item["publish_at"])
        ahead = schedule_ahead.get(item["channel"], False)
        horizon = now + timedelta(hours=lookahead_hours) if ahead else now
        if when <= horizon:
            out.append(item)
    out.sort(key=lambda it: parse_iso(it["publish_at"]))
    return out
