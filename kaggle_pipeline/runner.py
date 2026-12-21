"""Weekly batch: plan -> script -> narration -> visuals -> composite -> Drive + manifest.

    python -m kaggle_pipeline.runner                 # full run (Kaggle GPU session)
    python -m kaggle_pipeline.runner --dry-run       # validate everything; no GPU, no LLM, no uploads
    python -m kaggle_pipeline.runner --dry-run --preview --limit 2   # + tiny FFmpeg previews
    python -m kaggle_pipeline.runner --dry-run --llm # dry run with real LLM scripts (needs keys)

Every stage is checkpointed (progress.json, mirrored to Drive), so a run cut off by Kaggle's
session limit resumes on the next session and skips finished items.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import traceback
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import (checkpoint, compositor, config, drive_sync, manifest as mf, schemas, script_engine,
               tts_engine)

FIXTURES = Path(__file__).with_name("fixtures")
OFFLINE = os.environ.get("FACTORY_OFFLINE") == "1"   # no font downloads (tests, air-gapped dry runs)
EST = {  # seconds, refined by the logs of real runs (Kaggle T4)
    "script": 60, "tts_kokoro": 25, "tts_indic": 120, "compose_short": 45, "compose_long": 300,
    "blender_seconds_per_frame": 0.8, "upload": 30,
}


class Batch:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.dry = args.dry_run
        self.factory = config.load_factory()
        self.channels = config.load_channels()
        self.curriculum = config.load_curriculum()
        self.week = args.week or mf.target_week()
        self.out = Path(args.out or ("factory_out" if self.dry else "/tmp/factory_work")).resolve()
        self.work = self.out / "work" / self.week
        self.work.mkdir(parents=True, exist_ok=True)
        self.storage = drive_sync.LocalDrive(self.out / "drive") if self.dry else drive_sync.DriveSync.from_secrets(self.factory)
        self.guard = checkpoint.TimeGuard(float(args.hours or self.factory["batch"]["time_budget_hours"]))
        remote = self.storage.read_json(drive_sync.state_folder(self.week), "progress.json")
        self.ckpt = checkpoint.Checkpoint(
            self.work / "progress.json",
            push=lambda d: self.storage.upload_json(d, drive_sync.state_folder(self.week), "progress.json", self.work),
            initial=remote)
        self.history = self.storage.read_json(drive_sync.state_folder(), "history.json") or {"topics": {}, "study_done": []}
        self.manifest = (self.storage.read_json(drive_sync.week_folder(self.week), "weekly_manifest.json")
                         or mf.new_manifest(self.week, dry_run=self.dry))
        self.llm = None
        if not self.dry or args.llm:
            from .llm import Waterfall
            self.llm = Waterfall(self.factory["llm"])
        self.report: list[dict[str, Any]] = []
        self.blender_bin = None

    def upload_log(self, name: str = "run_live.log") -> None:
        """Mirror run.log to Drive so a stuck or crashed session can be diagnosed without Kaggle's UI."""
        if self.dry or not (self.work / "run.log").exists():
            return
        try:
            self.storage.upload(self.work / "run.log", drive_sync.state_folder(self.week), name, mime="text/plain")
        except Exception as exc:
            print(f"[heartbeat] log upload failed: {type(exc).__name__}: {str(exc)[:160]}", flush=True)

    def start_heartbeat(self, every_seconds: int = 300) -> None:
        if self.dry:
            return

        def beat() -> None:
            while True:
                time.sleep(every_seconds)
                self.log(f"[heartbeat] alive; {len(self.ckpt.data.get('items', {}))} item(s) with progress")
                self.upload_log()

        threading.Thread(target=beat, name="heartbeat", daemon=True).start()

    def log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        line = f"{stamp} [{self.guard.elapsed() / 60:5.1f}m] {msg}"
        print(line, flush=True)
        with open(self.work / "run.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    # ------------------------------------------------------------------ planning
    def plan(self) -> list[dict[str, Any]]:
        saved = self.ckpt.data.get("plan")
        if saved and not self.args.replan:
            return saved
        items = []
        only = set(self.args.channels.split(",")) if self.args.channels else None
        for name, ch in self.channels.items():
            if only and name not in only:
                continue
            slots = mf.plan_slots(ch, self.week)
            if ch["renderer"] == "manim":
                topic = script_engine.plan_study_week(self.curriculum, self.week, self.history.get("study_done", []))
                shorts = list(topic.get("shorts", []))
                for s in slots:
                    focus = None if s["kind"] == "long" else shorts[(s["index"] - 1) % max(1, len(shorts))]
                    items.append({"id": s["id"], "channel": name, "kind": s["kind"],
                                  "publish_at": mf.iso(s["publish_at"]), "topic": topic, "focus": focus})
            else:
                used = self.history.get("topics", {}).get(name, [])
                topics = script_engine.pick_topics(ch, len(slots), used, self.llm, seed=self.week)
                for s, t in zip(slots, topics):
                    items.append({"id": s["id"], "channel": name, "kind": s["kind"],
                                  "publish_at": mf.iso(s["publish_at"]), "topic": t, "focus": None})
        items.sort(key=lambda it: mf.parse_iso(it["publish_at"]))
        self.ckpt.data["plan"] = items
        self.ckpt.save()
        return items

    # ------------------------------------------------------------------ stages
    def item_dir(self, item: dict[str, Any]) -> Path:
        d = self.work / item["id"]
        d.mkdir(parents=True, exist_ok=True)
        return d

    def stage_script(self, item: dict[str, Any], ch: dict[str, Any], d: Path) -> dict[str, Any]:
        path = d / "script.json"
        if self.ckpt.done(item["id"], "script"):
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
            remote = self.storage.read_json(drive_sync.week_folder(self.week, item["channel"]), f"{item['id']}.json")
            if remote:
                path.write_text(json.dumps(remote, ensure_ascii=False, indent=1), encoding="utf-8")
                return remote
        if self.llm is None:
            script = self.fixture_script(item, ch)
        else:
            script = script_engine.generate(self.llm, ch, self.factory, item_id=item["id"], kind=item["kind"],
                                            topic=item["topic"], focus=item.get("focus"), log=self.log)
        errors = script_engine.validate_script(script)
        if errors:
            raise ValueError(f"script schema errors: {errors[:5]}")
        score, notes = script_engine.score_retention(script, ch)
        script["retention_score"] = score
        path.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
        self.storage.upload_json(script, drive_sync.week_folder(self.week, item["channel"]), f"{item['id']}.json", d)
        self.ckpt.mark(item["id"], "script", retention=score)
        self.log(f"{item['id']}: script ok, retention {score}/10 {('- ' + '; '.join(notes[:2])) if notes else ''}")
        return script

    def fixture_script(self, item: dict[str, Any], ch: dict[str, Any]) -> dict[str, Any]:
        if ch["renderer"] == "manim":
            raw = json.loads((FIXTURES / f"study_rate_limiter_{item['kind']}.json").read_text(encoding="utf-8"))
            return script_engine.normalise(raw, ch, item["id"], item["kind"], track=item["topic"].get("track", ""),
                                           topic_id=item["topic"]["id"])
        raw = json.loads((FIXTURES / f"{ch['name']}_short.json").read_text(encoding="utf-8"))
        return script_engine.normalise(raw, ch, item["id"], item["kind"], topic=item["topic"])

    def stage_audio(self, item: dict[str, Any], ch: dict[str, Any], script: dict[str, Any], d: Path) -> dict[str, Any]:
        tdir = d / "tts"
        timing_path = tdir / "timing.json"
        if self.ckpt.done(item["id"], "audio") and timing_path.exists() and (tdir / "narration.wav").exists():
            return json.loads(timing_path.read_text(encoding="utf-8"))
        timing = tts_engine.synthesize(script, ch, self.factory, tdir, dry_run=self.dry,
                                       engine=self.engine_for(ch, tdir))
        spec = config.video_spec(ch, item["kind"])
        dur = timing["duration"]
        if not spec["min_seconds"] - 2 <= dur <= spec["max_seconds"] + 1:
            raise ValueError(f"narration is {dur:.1f}s; {item['kind']} must be {spec['min_seconds']}-{spec['max_seconds']}s")
        self.ckpt.mark(item["id"], "audio", duration=dur)
        self.log(f"{item['id']}: narration {dur:.1f}s ({timing['engine']}, {len(timing['words'])} timed words)")
        return timing

    _engines: dict[str, Any] = {}

    def engine_for(self, ch: dict[str, Any], tdir: Path):
        if self.dry:
            return None
        key = ch["voice"]["engine"] + ch["voice"].get("voice", "") + ch["voice"].get("speaker", "")
        if key not in self._engines:
            self._engines[key] = tts_engine.make_engine(ch, tdir)
        eng = self._engines[key]
        if isinstance(eng, tts_engine.SubprocessIndicEngine):
            eng.work = tdir
        return eng

    def stage_visuals(self, item: dict[str, Any], ch: dict[str, Any], script: dict[str, Any], timing: dict[str, Any],
                      d: Path) -> Path | None:
        spec = config.video_spec(ch, item["kind"])
        vis_path = d / "visual.mp4"
        if self.ckpt.done(item["id"], "visuals") and vis_path.exists():
            return vis_path
        if ch["renderer"] == "blender":
            from . import blender_renderer as br
            plan = br.shot_plan(script, timing, ch, br.FRAME_CACHE / item["id"])
            plan["seed"] = zlib.crc32(item["id"].encode()) % 10_000
            (d / "shot_plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
            if self.dry:
                return self.preview_visual(spec, timing, d) if self.args.preview else None
            if self.blender_bin is None:
                self.blender_bin = br.ensure_blender(ch["blender"].get("version", br.DEFAULT_VERSION))
            dirs = br.render(plan, self.blender_bin, log=self.log)
            br.encode_shots(plan, dirs, vis_path, ch["blender"].get("interpolate", "blend"))
            if not self.factory["batch"].get("keep_frames"):
                br.cleanup(Path(plan["out_dir"]))
        else:
            from . import manim_renderer as mr
            jobs = mr.jobs(script, timing, ch, "portrait" if spec["height"] > spec["width"] else "landscape", d)
            if any(j["duration"] <= 0 for j in jobs):
                raise ValueError("a Manim segment has no duration")
            if self.dry:
                return self.preview_visual(spec, timing, d) if self.args.preview else None
            font = compositor.ensure_font(ch["captions"])
            vis_path = mr.render(script, timing, ch, item["kind"], d / "manim", str(font) if font else None)
            shutil.copyfile(vis_path, d / "visual.mp4")
            vis_path = d / "visual.mp4"
        self.ckpt.mark(item["id"], "visuals")
        return vis_path

    def preview_visual(self, spec: dict[str, Any], timing: dict[str, Any], d: Path) -> Path:
        small = {**spec, "width": spec["width"] // 4, "height": spec["height"] // 4}
        return compositor.placeholder_visual(d / "visual_preview.mp4", small, timing["duration"])

    def stage_composite(self, item: dict[str, Any], ch: dict[str, Any], script: dict[str, Any],
                        timing: dict[str, Any], visual: Path | None, d: Path) -> tuple[Path | None, Path | None]:
        spec = config.video_spec(ch, item["kind"])
        final = d / f"{item['id']}.mp4"
        thumb = d / f"{item['id']}_thumb.jpg" if item["kind"] == "long" else None
        if self.ckpt.done(item["id"], "composite") and final.exists():
            return final, thumb if thumb and thumb.exists() else None
        if visual is None:
            return None, None  # dry run without --preview: nothing to compose
        full = (spec["width"], spec["height"])
        if self.dry:
            spec = {**spec, "width": spec["width"] // 4, "height": spec["height"] // 4}
        compositor.compose(script, timing, ch, self.factory, visual, d / "tts" / "narration.wav", d / "comp", final,
                           spec=spec, kind=item["kind"], offline=OFFLINE, caption_res=full,
                           crf=28 if self.dry else 19, preset="ultrafast" if self.dry else "medium")
        problems = compositor.check_output(final, spec)
        if not self.dry:
            problems += compositor.check_content(final, item["kind"])
        if problems:
            raise ValueError(f"output check failed: {problems}")
        if thumb is not None:
            font = compositor.ensure_font(ch["captions"], offline=OFFLINE)
            compositor.thumbnail(final, script["title"], thumb, ch["manim"]["accent"], font=font)
        self.ckpt.mark(item["id"], "composite")
        self.log(f"{item['id']}: composite ok ({compositor.probe(final)['duration']:.1f}s)")
        return final, thumb

    def stage_upload(self, item: dict[str, Any], ch: dict[str, Any], script: dict[str, Any], timing: dict[str, Any],
                     final: Path | None, thumb: Path | None) -> dict[str, Any]:
        folder = drive_sync.week_folder(self.week, item["channel"])
        file_id = self.storage.upload(final, folder) if final else None
        thumb_id = self.storage.upload(thumb, folder) if thumb else None
        if final is None and self.dry:
            file_id = f"dry-run/{item['id']}.mp4"
        slot = {"id": item["id"], "kind": item["kind"], "publish_at": mf.parse_iso(item["publish_at"])}
        script = {**script, "segments": [{**seg, "start": t["start"]} for seg, t in
                                         zip(script.get("segments", []), timing["segments"])]} if "segments" in script else script
        entry = mf.make_item(ch, slot, script, drive_file_id=file_id, thumbnail_file_id=thumb_id,
                             duration=timing["duration"])
        mf.upsert(self.manifest, entry)
        self.save_manifest()
        topics = self.history.setdefault("topics", {}).setdefault(item["channel"], [])
        topic_name = item["topic"]["id"] if isinstance(item["topic"], dict) else item["topic"]
        if topic_name not in topics:
            topics.append(topic_name)
        if ch["renderer"] == "manim" and item["kind"] == "long":
            done = self.history.setdefault("study_done", [])
            if item["topic"]["id"] not in done:
                done.append(item["topic"]["id"])
        self.storage.upload_json(self.history, drive_sync.state_folder(), "history.json", self.work)
        self.ckpt.mark(item["id"], "upload", drive_file_id=file_id, thumbnail_file_id=thumb_id)
        return entry

    def save_manifest(self) -> None:
        remote = self.storage.read_json(drive_sync.week_folder(self.week), "weekly_manifest.json")
        merged = mf.merge(remote, self.manifest)
        errors = mf.validate(merged)
        if errors:
            raise ValueError(f"manifest invalid: {errors[:5]}")
        self.manifest = merged
        self.storage.upload_json(merged, drive_sync.week_folder(self.week), "weekly_manifest.json", self.work)

    def pending(self) -> list[dict[str, Any]]:
        items = self.plan()[: self.args.limit] if self.args.limit else self.plan()
        return [it for it in items if not self.ckpt.item_done(it["id"])]

    # ------------------------------------------------------------------ main loop
    def estimate(self, item: dict[str, Any], ch: dict[str, Any]) -> float:
        spec = config.video_spec(ch, item["kind"])
        dur = (spec["min_seconds"] + spec["max_seconds"]) / 2
        tts = EST["tts_indic"] if ch["voice"]["engine"] != "kokoro" else EST["tts_kokoro"] * (6 if item["kind"] == "long" else 1)
        if ch["renderer"] == "blender":
            vis = 90 + dur * spec["fps"] / max(1, ch["blender"].get("frame_step", 1)) * EST["blender_seconds_per_frame"]
        else:
            from .manim_renderer import estimate_seconds
            vis = estimate_seconds({"duration": dur}, item["kind"])
        comp = EST["compose_long"] if item["kind"] == "long" else EST["compose_short"]
        return EST["script"] + tts + vis + comp + EST["upload"]

    def run(self) -> int:
        items = self.plan()
        if self.args.limit:
            items = items[: self.args.limit]
        total_est = sum(self.estimate(it, self.channels[it["channel"]]) for it in items)
        self.log(f"week {self.week}: {len(items)} items, estimated {total_est / 3600:.1f} GPU-session hours "
                 f"(budget {self.guard.budget / 3600:.1f} h){' [DRY RUN]' if self.dry else ''}")
        failures = 0
        for item in items:
            ch = self.channels[item["channel"]]
            if self.ckpt.item_done(item["id"]):
                self.report.append({"id": item["id"], "status": "done earlier"})
                continue
            if self.ckpt.failures(item["id"]) >= int(self.factory["llm"].get("max_attempts_per_item", 3)):
                self.report.append({"id": item["id"], "status": "gave up (too many failures)"})
                continue
            est = self.estimate(item, ch)
            if not self.dry and not self.guard.allows(est + 300):
                self.log(f"time budget reached; {item['id']} and later items wait for the resume run")
                self.report.append({"id": item["id"], "status": "deferred to resume run"})
                continue
            d = self.item_dir(item)
            self.log(f"{item['id']}: start ({item['channel']} {item['kind']}, est {est / 60:.0f} min)")
            stage = "script"
            try:
                script = self.stage_script(item, ch, d)
                stage = "audio"
                timing = self.stage_audio(item, ch, script, d)
                stage = "visuals"
                visual = self.stage_visuals(item, ch, script, timing, d)
                stage = "composite"
                final, thumb = self.stage_composite(item, ch, script, timing, visual, d)
                stage = "upload"
                entry = self.stage_upload(item, ch, script, timing, final, thumb)
                self.report.append({"id": item["id"], "status": "ok", "publish_at": entry["publish_at"],
                                    "duration": timing["duration"], "title": entry["title"]})
                if not self.dry and not self.factory["batch"].get("keep_frames"):
                    shutil.rmtree(d, ignore_errors=True)
            except Exception as exc:
                failures += 1
                self.ckpt.fail(item["id"], stage, f"{type(exc).__name__}: {exc}")
                self.log(f"{item['id']}: FAILED at {stage}: {type(exc).__name__}: {str(exc)[:400]}")
                if self.args.verbose:
                    traceback.print_exc()
                self.report.append({"id": item["id"], "status": f"failed at {stage}", "error": str(exc)[:300]})
        self.finish(failures)
        if self.dry:
            return 1 if failures else 0
        return 0

    def finish(self, failures: int) -> None:
        errors = mf.validate(self.manifest)
        summary = {"week": self.week, "dry_run": self.dry, "finished_at": mf.iso(datetime.now(timezone.utc)),
                   "elapsed_minutes": round(self.guard.elapsed() / 60, 1), "failures": failures,
                   "manifest_errors": errors, "items": self.report}
        (self.work / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        self.storage.upload_json(summary, drive_sync.state_folder(self.week), "summary.json", self.work)
        try:
            self.storage.upload(self.work / "run.log", drive_sync.state_folder(self.week),
                                f"run_{datetime.now(timezone.utc):%Y%m%dT%H%M}.log")
        except Exception as exc:
            print(f"log upload failed: {exc}")
        print("\n=== summary ===")
        for r in self.report:
            print(f"  {r['id']:<32} {r['status']:<28} {r.get('publish_at', '')}  {r.get('title', '')[:50]}")
        print(f"manifest: {len(self.manifest['items'])} items, {len(errors)} schema errors")


def validate_configs() -> list[str]:
    """Static checks that need no network: configs, curriculum, fixtures, schedules, licences."""
    errors = []
    factory = config.load_factory()
    channels = config.load_channels()
    for name, ch in channels.items():
        for key in ("schedule", "voice", "captions", "youtube", "script", "music"):
            if key not in ch:
                errors.append(f"{name}: missing '{key}'")
        engine = ch["voice"]["engine"].lower()
        if any(bad in engine for bad in tts_engine.FORBIDDEN_ENGINES):
            errors.append(f"{name}: TTS engine {engine} is non-commercial")
        if not any(b in "gpt-oss" for b in factory["llm"].get("blocked_model_substrings", [])):
            errors.append("factory.yaml: gpt-oss must stay blocked for scripts")
        week = mf.target_week()
        slots = mf.plan_slots(ch, week)
        if not slots:
            errors.append(f"{name}: no publish slots")
    per_week = {n: len(mf.plan_slots(c, mf.target_week())) for n, c in channels.items()}
    if per_week.get("english") != 7 or per_week.get("hindi") != 7:
        errors.append(f"English and Hindi need 7 Shorts a week, plan has {per_week}")
    study = [s["kind"] for s in mf.plan_slots(channels["study"], mf.target_week())]
    if study.count("long") != 1 or not 4 <= study.count("short") <= 5:
        errors.append(f"Study needs 1 long + 4-5 Shorts a week, plan has {study}")
    cur = config.load_curriculum()
    ids = set()
    for track in cur["rotation"]:
        for t in cur["tracks"][track]:
            if t["id"] in ids:
                errors.append(f"curriculum: duplicate topic id {t['id']}")
            ids.add(t["id"])
            if not 4 <= len(t.get("shorts", [])) <= 5:
                errors.append(f"curriculum: {t['id']} needs 4-5 Shorts sub-concepts")
    for track in cur["rotation"]:
        for t in cur["tracks"][track]:
            for p in t.get("prerequisites", []):
                if p not in ids:
                    errors.append(f"curriculum: {t['id']} needs unknown prerequisite {p}")
    _ = schemas
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="validate scripts, schemas, audio length and manifest; "
                                                           "no GPU, no LLM (unless --llm), no uploads")
    ap.add_argument("--llm", action="store_true", help="with --dry-run: write scripts with the real LLM waterfall")
    ap.add_argument("--preview", action="store_true", help="with --dry-run: render tiny FFmpeg previews")
    ap.add_argument("--week", help="ISO week to produce, e.g. 2027-W02 (default: next week)")
    ap.add_argument("--channels", help="comma list, e.g. english,study")
    ap.add_argument("--limit", type=int, help="only the first N items (by publish time)")
    ap.add_argument("--hours", type=float, help="override the session time budget")
    ap.add_argument("--out", help="working directory (default factory_out/ for dry runs, /tmp/factory_work otherwise)")
    ap.add_argument("--replan", action="store_true", help="ignore the saved plan for this week")
    ap.add_argument("--setup", action="store_true", help="install GPU-session dependencies first (Kaggle)")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    errors = validate_configs()
    if errors:
        print("config errors:\n  " + "\n  ".join(errors))
        return 2
    batch = Batch(args)
    batch.log(f"session start: week {batch.week}, args {argv if argv is not None else sys.argv[1:]}")
    batch.start_heartbeat()
    try:
        if args.setup and not args.dry_run:
            pending = batch.pending()
            if not pending:
                batch.log(f"week {batch.week}: every item is already done; nothing to resume")
                batch.upload_log()
                return 0
            renderers = {batch.channels[it["channel"]]["renderer"] for it in pending}
            engines = {batch.channels[it["channel"]]["voice"]["engine"] for it in pending}
            from . import setup_env
            setup_env.LOG = batch.log
            batch.log(f"setup for {len(pending)} pending item(s): renderers {sorted(renderers)}, voices {sorted(engines)}")
            batch.upload_log()
            setup_env.setup(need_blender="blender" in renderers, need_manim="manim" in renderers,
                            need_kokoro="kokoro" in engines)
            batch.log("setup finished")
            batch.upload_log()
        return batch.run()
    except BaseException as exc:
        batch.log(f"CRASHED: {type(exc).__name__}: {str(exc)[:1500]}")
        batch.log(traceback.format_exc()[-4000:])
        batch.upload_log()
        raise


if __name__ == "__main__":
    sys.exit(main())
