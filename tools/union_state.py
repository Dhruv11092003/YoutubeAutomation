#!/usr/bin/env python3
"""After `git pull --rebase -X ours`, re-add entries this run created that a concurrent run's commit hid.

    python tools/union_state.py SAVED_DIR
SAVED_DIR holds this run's copies of data/youtube_uploads.json and data/production_ids.txt (taken before the pull).
Both files are append-only records, so the union is always correct. Prints 'changed' when a file was updated.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(saved: str) -> int:
    changed = False
    s = Path(saved)
    led, mine = ROOT / "data" / "youtube_uploads.json", s / "youtube_uploads.json"
    if mine.exists():
        cur = json.loads(led.read_text(encoding="utf-8")) if led.exists() else {}
        new = {**json.loads(mine.read_text(encoding="utf-8")), **cur}
        if new != cur:
            led.write_text(json.dumps(new, indent=1), encoding="utf-8")
            changed = True
    ids, mine = ROOT / "data" / "production_ids.txt", s / "production_ids.txt"
    if mine.exists():
        cur = ids.read_text(encoding="utf-8").split() if ids.exists() else []
        add = [x for x in mine.read_text(encoding="utf-8").split() if x not in cur]
        if add:
            ids.write_text("\n".join(cur + add) + "\n", encoding="utf-8")
            changed = True
    print("changed" if changed else "unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
