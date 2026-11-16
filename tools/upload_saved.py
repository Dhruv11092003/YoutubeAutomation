#!/usr/bin/env python3
"""Upload an already-produced Short (from a past run's saved files) to the channel as PRIVATE.

    python tools/upload_saved.py --videos DIR --reports DIR [--title T] [--description D] [--dry-run]

DIR layout is what the Daily Short workflow saves: videos/<status>/<production_id>/*.mp4 and
reports/<production_id>/state.json (title, description, tags and checks are read from state.json).
Same guarantees as the pipeline: private only, upload-only key, never the same file twice.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import log  # noqa: E402
from pipeline import youtube_upload as YU  # noqa: E402
from pipeline.settings import load_dotenv  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--videos", required=True)
    ap.add_argument("--reports", required=True)
    ap.add_argument("--title", default="")
    ap.add_argument("--description", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    load_dotenv()
    log.setup(level="INFO", json_lines=False)
    states = sorted(Path(a.reports).rglob("state.json"))
    if not states:
        print("no state.json found in the saved run")
        return 1
    rc = 0
    for st in states:
        d = json.loads(st.read_text(encoding="utf-8"))["data"]
        pid, meta = st.parent.name, dict(d.get("metadata") or {})
        vids = [p for p in Path(a.videos).rglob("*.mp4") if p.parent.name == pid]
        if not meta or not vids:
            print(f"{pid}: no finished video or metadata in this run; skipped")
            continue
        video = max(vids, key=lambda p: p.stat().st_size)
        if a.title:
            meta["title"] = a.title.strip()
        if a.description:
            meta["description"] = a.description.strip().replace("\\n", "\n")
        ok, why = YU.should_upload(d.get("qc", {}), d.get("monetization", {}))
        print(f"{pid}: {video.name} ({video.stat().st_size // 1024} KB) topic: {d.get('script', {}).get('topic')}")
        print("NARRATION: " + " | ".join(sc["narration"] for sc in d.get("script", {}).get("scenes", [])))
        print("CLAIMS: " + " || ".join(f"[{c.get('status')}] {c.get('claim')}" for c in d.get("fact", {}).get("checks", [])))
        print(f"TITLE: {meta['title']}\nDESCRIPTION:\n{meta['description']}\nTAGS: {meta.get('tags')}")
        if not ok:
            print(f"NOT uploading: {why}")
            rc = 1
            continue
        if a.dry_run:
            print("dry run: nothing uploaded")
            continue
        rec = YU.upload_private(video, meta, synthetic=True, production_id=pid)
        print(f"UPLOADED AS PRIVATE: {rec['studio']}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
