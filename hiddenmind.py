#!/usr/bin/env python3
"""The Hidden Mind — self-learning content engine CLI.

Common workflow
  python hiddenmind.py plan                       # next-video brief from the learned strategy
  python hiddenmind.py submit data/productions/P0007/manifest.json   # pre-render gate
  python hiddenmind.py mark-rendered P0007 out/P0007.mp4
  python hiddenmind.py approve-upload P0007 --reviewer me --checklist-confirmed
  (upload manually in YouTube Studio)
  python hiddenmind.py register --production P0007 --video https://youtube.com/shorts/XXXXXXXXXXX
  python hiddenmind.py collect                    # run daily; only fetches due snapshots
  python hiddenmind.py import-csv "Table data.csv" --as-of 2026-11-20
  python hiddenmind.py learn                      # analysis -> strategy update -> reports
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from pipeline import experiment_engine as exps
from pipeline import planner
from pipeline.analytics import collect_due_snapshots, missed_snapshots
from pipeline.config import PROJECT_ROOT, load_config
from pipeline.db import Database
from pipeline.feedback_loop import (human_approve_upload, human_resolve_review, mark_rendered, run_learning_cycle,
                                    submit_production)
from pipeline.performance_import import import_manual, import_studio_csv, register_published_video
from pipeline.strategy_manager import StrategyStore


def _client(cfg, db, interactive=False):
    from pipeline.youtube_data import YouTubeAPIClient
    return YouTubeAPIClient(cfg, db, interactive=interactive)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create database and default strategy")
    sub.add_parser("auth", help="one-time interactive read-only YouTube OAuth")
    r = sub.add_parser("register", help="link a manually uploaded video to its production")
    r.add_argument("--production", required=True)
    r.add_argument("--video", required=True, help="YouTube URL or 11-char video ID")
    r.add_argument("--published-at", help="ISO timestamp (needed when offline)")
    r.add_argument("--offline", action="store_true", help="do not call the YouTube API")
    r.add_argument("--allow-unreviewed", action="store_true")
    sub.add_parser("collect", help="collect due performance snapshots from the YouTube APIs")
    sub.add_parser("missed", help="list snapshots whose window passed without data (import from Studio CSV)")
    c = sub.add_parser("import-csv", help="import a YouTube Studio CSV export")
    c.add_argument("path")
    c.add_argument("--as-of", help="date the export was taken (default now)")
    c.add_argument("--label", help="force a snapshot label (24h/72h/7d/28d)")
    mm = sub.add_parser("add-metrics", help="manually enter metrics for a snapshot")
    mm.add_argument("video")
    mm.add_argument("label")
    mm.add_argument("metrics", help='JSON, e.g. \'{"viewed_rate": 71.2, "shown_in_feed": 5400}\'')
    lr = sub.add_parser("learn", help="analyse, update strategy, write reports")
    lr.add_argument("--slots", type=int, default=14)
    sub.add_parser("plan", help="write data/next_video_plan.json from the current strategy")
    s = sub.add_parser("strategy", help="show / history / rollback")
    s.add_argument("action", choices=["show", "history", "rollback"])
    s.add_argument("version", nargs="?", type=int)
    s.add_argument("--reason", default="manual rollback")
    a = sub.add_parser("approvals", help="Level-3 proposals waiting for you")
    a.add_argument("action", choices=["list", "approve", "reject"])
    a.add_argument("id", nargs="?")
    e = sub.add_parser("experiment", help="list / propose / start")
    e.add_argument("action", choices=["list", "propose", "start"])
    e.add_argument("--name"); e.add_argument("--variable"); e.add_argument("--control"); e.add_argument("--variant")
    e.add_argument("--hypothesis"); e.add_argument("--per-arm", type=int)
    sb = sub.add_parser("submit", help="pre-render editorial + monetization gate for a production manifest")
    sb.add_argument("manifest")
    rv = sub.add_parser("resolve-review", help="human decision on a needs_review production")
    rv.add_argument("production"); rv.add_argument("decision", choices=["approve", "revise", "reject"])
    rv.add_argument("--reviewer", required=True); rv.add_argument("--note", required=True)
    mr = sub.add_parser("mark-rendered"); mr.add_argument("production"); mr.add_argument("render_path")
    au = sub.add_parser("approve-upload", help="human review after render")
    au.add_argument("production"); au.add_argument("--reviewer", required=True)
    au.add_argument("--checklist-confirmed", action="store_true"); au.add_argument("--note", default="")
    pc = sub.add_parser("policy-check", help="flag stale policy verifications; --fetch detects page changes")
    pc.add_argument("--fetch", action="store_true"); pc.add_argument("--mark-verified", nargs="*")
    sub.add_parser("simulate", help="run the SYNTHETIC 30-video acceptance demo (isolated directory)")
    sub.add_parser("market", help="study top psychology Shorts right now and refresh data/market_patterns.json")
    args = ap.parse_args(argv)

    if args.cmd == "simulate":
        from simulation.acceptance_demo import run_demo
        return run_demo()

    cfg = load_config(args.config)
    db = Database(cfg["database_path"])
    store = StrategyStore(cfg, db)

    if args.cmd == "init":
        store.load()
        print(f"database: {cfg['database_path']}\nstrategy: {cfg['strategy_path']} (v{store.load()['version']})")
    elif args.cmd == "auth":
        _client(cfg, db, interactive=True)
        print("authorised (read-only scopes).")
    elif args.cmd == "register":
        client = None if args.offline else _client(cfg, db)
        out = register_published_video(db, cfg, args.video, args.production, args.published_at, client,
                                       allow_unreviewed=args.allow_unreviewed)
        print(json.dumps(out, indent=2))
    elif args.cmd == "collect":
        out = collect_due_snapshots(db, cfg, _client(cfg, db))
        print(json.dumps(out, indent=2, default=str))
    elif args.cmd == "missed":
        for vid, label in missed_snapshots(db, cfg):
            print(f"{vid}\t{label}\t-> export from Studio and run import-csv --label {label}")
    elif args.cmd == "import-csv":
        print(json.dumps(import_studio_csv(db, cfg, args.path, args.as_of, args.label), indent=2))
    elif args.cmd == "add-metrics":
        print("snapshot", import_manual(db, args.video, args.label, json.loads(args.metrics)) or "already exists (kept)")
    elif args.cmd == "learn":
        out = run_learning_cycle(db, cfg, calendar_slots=args.slots)
        a = out["analysis"]
        print(f"{a['n_videos']} videos · phase {a['phase']} · {len(out['changes'])} strategy change(s) · "
              f"strategy v{out['strategy']['version']}")
        for k, v in out["paths"].items():
            print(f"  {k}: {v}")
    elif args.cmd == "plan":
        p = planner.plan_next_video(db, cfg, store.load())
        print(planner.write_plan(cfg, p))
        print(json.dumps(p, indent=2))
    elif args.cmd == "strategy":
        if args.action == "show":
            print(json.dumps(store.load(), indent=2))
        elif args.action == "history":
            for v in store.versions():
                s = store.load_version(v)
                print(f"v{v}\t{s['updated_at']}\t{(s.get('notes') or [{}])[-1].get('note', '')}")
        else:
            if args.version is None:
                ap.error("rollback needs a version")
            print(f"restored v{args.version} as v{store.rollback(args.version, args.reason)['version']}")
    elif args.cmd == "approvals":
        if args.action == "list":
            for p in store.pending():
                print(f"{p['id']}\t{p['status']}\t{p['kind']}\t{p['summary']}")
        else:
            item = store.resolve_level3(args.id, args.action == "approve")
            print(f"{item['id']} {item['status']}. Approved structural changes (e.g. retiring a pillar) are applied by "
                  "editing data/strategy.json deliberately; the engine never applies Level-3 changes itself.")
    elif args.cmd == "experiment":
        if args.action == "list":
            for x in exps.list_experiments(db):
                print(f"{x['experiment_id']}\t{x['status']}\t{x['variable']}: {x['control']} vs {x['variant']}\t{x.get('decision') or ''}")
        elif args.action == "propose":
            print(exps.propose(db, cfg, store.load(), args.name, args.variable, args.control, args.variant,
                               args.hypothesis, args.per_arm))
        else:
            print(exps.start_next(db, cfg) or "nothing started (max concurrent reached or queue empty)")
    elif args.cmd == "submit":
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        rep = submit_production(db, cfg, manifest)
        print(f"{rep['production_id']}: {rep['route']} (internal risk {rep['monetization_risk_score']}) -> {rep['checklist_path']}")
    elif args.cmd == "resolve-review":
        human_resolve_review(db, args.production, args.reviewer, args.decision, args.note)
        print(db.get_production(args.production)["status"])
    elif args.cmd == "mark-rendered":
        mark_rendered(db, args.production, args.render_path)
        print("rendered")
    elif args.cmd == "approve-upload":
        human_approve_upload(db, args.production, args.reviewer, args.checklist_confirmed, args.note)
        print("approved_for_upload — upload manually, then run `register`.")
    elif args.cmd == "market":
        from pipeline import market_research
        from pipeline.llm import get_llm
        out = market_research.run(get_llm())
        print(f"{len(out['top'])} top Shorts found; rules:")
        for r in out["rules"]:
            print(" -", r)
        print("hot topics:", out["hot_topics"])
        print("\nNICHE COMPARISON (median views/day | median views-per-subscriber | small-channel breakouts):")
        for dom, d in out.get("domains", {}).items():
            print(f"  {dom:16} {d['median_views_per_day']:>9,} | {d['median_outlier']:>6} | {d['breakouts']:>3}/{d['n']}")
            for e in d["examples"]:
                print(f"      - {e['title'][:70]} ({e['views']:,} views, {e['channel'][:30]})")
        print("\nUS search breakouts:", [b["query"] for b in out.get("search_breakouts", [])][:15])
        print("\nADVICE:", json.dumps(out.get("domain_advice", {}), indent=1))
    elif args.cmd == "policy-check":
        return policy_check(cfg, args.fetch, args.mark_verified)
    return 0


def policy_check(cfg, fetch: bool, mark: list[str] | None) -> int:
    path = PROJECT_ROOT / "config" / "policy_sources.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    today = date.today()
    limit = cfg["monetization"]["policy_reverify_days"]
    stale = 0
    for s in data["sources"]:
        if mark is not None and (not mark or s["id"] in mark):
            s["last_verified"] = today.isoformat()
        if fetch:
            try:
                with urllib.request.urlopen(s["url"], timeout=20) as resp:
                    h = hashlib.sha256(resp.read()).hexdigest()
                if s.get("content_hash") and s["content_hash"] != h:
                    print(f"CHANGED  {s['id']}: page content changed since last check — re-read {s['url']}")
                s["content_hash"] = h
            except Exception as exc:
                print(f"UNREACHABLE {s['id']}: {exc}")
        lv = s.get("last_verified")
        age = (today - date.fromisoformat(lv)).days if lv else None
        if age is None or age > limit:
            stale += 1
            print(f"STALE    {s['id']}: last verified {lv or 'never'} — {s['url']}")
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"{stale} source(s) need re-verification" if stale else "all policy sources verified recently")
    return 0


if __name__ == "__main__":
    sys.exit(main())
