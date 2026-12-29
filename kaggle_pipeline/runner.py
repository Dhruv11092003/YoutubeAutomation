"""Weekly batch: plan -> script -> narration -> visuals -> composite -> Drive + manifest.

    python -m kaggle_pipeline.runner                 # full run (Kaggle GPU session)
    python -m kaggle_pipeline.runner --dry-run       # validate everything; no GPU, no LLM, no uploads
    python -m kaggle_pipeline.runner --dry-run --preview --limit 2   # + tiny FFmpeg previews
    python -m kaggle_pipeline.runner --dry-run --llm # dry run with real LLM scripts (needs keys)
    python -m kaggle_pipeline.runner --gpu-budget-minutes 300   # stop starting new items after 5 h

Per item: script (Kimi K3 via llm_router) -> retention_guard -> scene director -> narration
(dead air removed) -> visuals (visual_router: parallax_25d / blender_3d / ai_video_hook, or
Manim) -> retention_guard render check -> composite -> Drive + manifest.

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

from . import (checkpoint, compositor, config, drive_sync, gpu, manifest as mf, retention_guard, schemas,
               script_engine, study_planner, tts_engine, visual_router)

FIXTURES = Path(__file__).with_name("fixtures")
OFFLINE = os.environ.get("FACTORY_OFFLINE") == "1"   # no font downloads (tests, air-gapped dry runs)
EST = {  # seconds, refined by the logs of real runs (Kaggle T4)
    "script": 60, "tts_kokoro": 25, "tts_indic": 120, "compose_short": 45, "compose_long": 300,
    "blender_seconds_per_frame": 0.8, "blender_seconds_per_still": 14, "parallax_seconds_per_frame": 0.12,
    "stickman_seconds_per_second": 1.5,
    "upload": 30, "ai_image_seconds": 20,   # Cloudflare ~5 s; Pollinations without a key ~46 s
}


def br_ensure(ch: dict[str, Any]) -> str:
    from . import blender_renderer as br
    return br.ensure_blender((ch.get("blender") or {}).get("version", br.DEFAULT_VERSION))


class Batch:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.dry = args.dry_run
        self.factory = config.load_factory()
        self.channels = config.load_channels()
        self.cpu = bool(getattr(args, "cpu", False))
        self.images = None   # image_gen.ImageGen, made on first use (keeps which providers are down)
        self.timing_test = bool(getattr(args, "timing_test", False))
        if self.cpu:   # no GPU in this session: lighter visuals (factory.yaml kaggle.cpu_fallback)
            self.channels = config.cpu_channels(self.channels, self.factory)
        self.curriculum = config.load_curriculum()
        self.week = args.week or mf.target_week()
        self.out = Path(args.out or ("factory_out" if self.dry else "/tmp/factory_work")).resolve()
        self.work = self.out / "work" / self.week
        self.work.mkdir(parents=True, exist_ok=True)
        self.storage = drive_sync.LocalDrive(self.out / "drive") if self.dry else drive_sync.DriveSync.from_secrets(self.factory)
        hours = float(args.hours or self.factory["batch"]["time_budget_hours"])
        gpu_minutes = getattr(args, "gpu_budget_minutes", None) or self.factory["batch"].get("gpu_budget_minutes")
        if self.cpu:   # CPU sessions have no GPU quota, only Kaggle's 12 h session limit
            hours = float(args.hours or config.cpu_profile(self.factory).get("time_budget_hours", 11))
        elif gpu_minutes:
            hours = min(hours, float(gpu_minutes) / 60.0)
        self.guard = checkpoint.TimeGuard(hours)
        remote = self.storage.read_json(drive_sync.state_folder(self.week), "progress.json")
        self.ckpt = checkpoint.Checkpoint(
            self.work / "progress.json",
            push=lambda d: self.storage.upload_json(d, drive_sync.state_folder(self.week), "progress.json", self.work),
            initial=remote,
            pull=lambda: self.storage.read_json(drive_sync.state_folder(self.week), "progress.json"))
        self.history = self.storage.read_json(drive_sync.state_folder(), "history.json") or {"topics": {}, "study_done": []}
        self.manifest = (self.storage.read_json(drive_sync.week_folder(self.week), "weekly_manifest.json")
                         or mf.new_manifest(self.week, dry_run=self.dry))
        self.llm = None
        if not self.dry or args.llm:
            from .llm_router import Router
            self.llm = Router(self.factory["llm"])
            self.llm.log = self.log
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
        """The week's items, minus channels listed in factory.yaml paused_channels (unless named with --channels).

        A paused channel's items stay in the saved plan and checkpoint; they are just not made, and do not count
        as pending, so the watchdog does not keep re-pushing the week for them."""
        items = self._plan()
        only = set(self.args.channels.split(",")) if getattr(self.args, "channels", None) else set()
        paused = set(self.factory.get("paused_channels") or []) - only
        return [it for it in items if it["channel"] not in paused] if paused else items

    def _plan(self) -> list[dict[str, Any]]:
        saved = self.ckpt.data.get("plan")
        version = int(self.factory["quality"].get("plan_version", 1))
        if saved and not self.args.replan and int(self.ckpt.data.get("plan_version", 1)) == version:
            # A plan saved by a run for other channels (the Study runners plan only study): plan the rest now.
            only = set(self.args.channels.split(",")) if getattr(self.args, "channels", None) else set(self.channels)
            missing = sorted((only & set(self.channels)) - {i["channel"] for i in saved})
            if not missing:
                return saved
            self.log(f"saved plan has no {', '.join(missing)} items: planning them")
            items = sorted(saved + self.fresh_plan(missing), key=lambda it: mf.parse_iso(it["publish_at"]))
            self.ckpt.data["plan"] = items
            self.ckpt.save()
            return items
        t0 = time.time()
        self.log(f"planning week {self.week} (topic ideas from the LLM)")
        items = self.fresh_plan()
        self.log(f"planned {len(items)} item(s) in {time.time() - t0:.0f}s")
        if saved and not self.args.replan:
            # Plan shape changed (new durations, 2 Shorts a day...): keep items that already
            # started, re-plan the rest. Match by slot, not id: adding a slot renumbers the ids.
            def slot(i: dict[str, Any]) -> tuple:
                return i["channel"], i["kind"], mf.parse_iso(i["publish_at"])
            started = {slot(i): i for i in saved if self.ckpt.data["items"].get(i["id"], {}).get("stages")}
            items = [started.get(slot(it), it) for it in items]
            kept = {id(i) for i in started.values()}
            taken = {i["id"] for i in items if id(i) in kept}
            for it in items:
                while id(it) not in kept and it["id"] in taken:   # a kept item still holds this id
                    it["id"] += "-r"
            self.log(f"plan v{self.ckpt.data.get('plan_version', 1)} -> v{version}: re-planned "
                     f"{len(items) - len(started)} item(s), kept {len(started)} started")
        self.ckpt.data["plan"] = items
        self.ckpt.data["plan_version"] = version
        self.ckpt.save()
        return items

    def fresh_plan(self, channels: list[str] | None = None) -> list[dict[str, Any]]:
        items = []
        only = set(channels) if channels else (set(self.args.channels.split(",")) if self.args.channels else None)
        for name, ch in self.channels.items():
            if only and name not in only:
                continue
            slots = mf.plan_slots(ch, self.week)
            if config.is_lesson(ch):
                topic = study_planner.week_plan(self.curriculum, self.week)
                for s in slots:
                    focus = None if s["kind"] == "long" else study_planner.short_spec(topic, s["index"])
                    items.append({"id": s["id"], "channel": name, "kind": s["kind"],
                                  "publish_at": mf.iso(s["publish_at"]), "topic": topic, "focus": focus})
            else:
                used = self.history.get("topics", {}).get(name, [])
                topics = script_engine.pick_topics(ch, len(slots), used, self.llm, seed=self.week)
                for s, t in zip(slots, topics):
                    items.append({"id": s["id"], "channel": name, "kind": s["kind"],
                                  "publish_at": mf.iso(s["publish_at"]), "topic": t, "focus": None})
        items.sort(key=lambda it: mf.parse_iso(it["publish_at"]))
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
        guard = retention_guard.enforce(script, ch, self.factory, log=self.log)
        if not guard.ok:
            raise ValueError(f"retention guard rejected the script: {guard.errors[:4]}")
        script = guard.script
        if ch["renderer"] == "blender" and self.llm is not None:
            scene = visual_router.direct_scene(self.llm, script, ch, log=self.log)
            if scene:
                script["scene"] = scene
        score, notes = script_engine.score_retention(script, ch)
        script["retention_score"] = score
        script["estimated_seconds"] = guard.estimate
        path.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")
        self.storage.upload_json(script, drive_sync.week_folder(self.week, item["channel"]), f"{item['id']}.json", d)
        self.ckpt.mark(item["id"], "script", retention=score)
        self.log(f"{item['id']}: script ok, retention {score}/10 {('- ' + '; '.join(notes[:2])) if notes else ''}")
        return script

    def fixture_script(self, item: dict[str, Any], ch: dict[str, Any]) -> dict[str, Any]:
        if config.is_lesson(ch):
            name = "study_objects" if ch["renderer"] == "object3d" else "study_rate_limiter"
            raw = json.loads((FIXTURES / f"{name}_{item['kind']}.json").read_text(encoding="utf-8"))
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
        lo, hi, hard = retention_guard.limits(ch, item["kind"])
        dur = timing["duration"]
        if item["kind"] == "short" and hi < dur <= hard * 1.08:
            timing = tts_engine.speed_up(tdir, timing, dur / (hi - 0.2))   # auto-tighten: <= 8% faster
            self.log(f"{item['id']}: narration {dur:.1f}s sped up to {timing['duration']:.1f}s")
            dur = timing["duration"]
        elif item["kind"] == "short" and (lo - 1) * 0.92 <= dur < lo - 1:
            # slightly short: slow it a little (<= 8%) rather than throw away the voice and the script
            timing = tts_engine.speed_up(tdir, timing, dur / lo)
            self.log(f"{item['id']}: narration {dur:.1f}s slowed to {timing['duration']:.1f}s")
            dur = timing["duration"]
        # Shorts: the same floor as the render check (lo - 1), so no visuals are drawn for a narration
        # the compositor would reject anyway
        floor = lo - 1 if item["kind"] == "short" else spec["min_seconds"] - 2
        if not floor <= dur <= (hard if item["kind"] == "short" else spec["max_seconds"] + 1):
            self.ckpt.reset(item["id"], "script")   # the next attempt writes a new script
            raise ValueError(f"narration is {dur:.1f}s; {item['kind']} must be {spec['min_seconds']}-{spec['max_seconds']}s")
        self.ckpt.mark(item["id"], "audio", duration=dur)
        self.log(f"{item['id']}: narration {dur:.1f}s ({timing['engine']}, {len(timing['words'])} timed words)")
        return timing

    def engine_for(self, ch: dict[str, Any], tdir: Path):
        if self.dry:
            return None
        key = ch["voice"]["engine"] + ch["voice"].get("voice", "") + ch["voice"].get("speaker", "")
        eng = gpu.SLOT.get(f"tts:{key}", lambda: tts_engine.make_engine(ch, tdir), heavy=False)
        if isinstance(eng, tts_engine.SubprocessIndicEngine):
            eng.work = tdir
        return eng

    def stage_visuals(self, item: dict[str, Any], ch: dict[str, Any], script: dict[str, Any], timing: dict[str, Any],
                      d: Path) -> Path | None:
        spec = config.video_spec(ch, item["kind"])
        vis_path = d / "visual.mp4"
        if self.ckpt.done(item["id"], "visuals") and vis_path.exists():
            return vis_path
        if ch["renderer"] == "stickman":
            from . import stickman_renderer as sr
            seed = zlib.crc32(item["id"].encode()) % 10_000
            if self.dry:
                return self.preview_visual(spec, timing, d) if self.args.preview else None
            scfg = ch.get("stickman") or {}
            plates = {}
            if scfg.get("plates", True):
                from . import image_gen
                if self.images is None:
                    self.images = image_gen.ImageGen(self.factory.get("images") or {}, log=self.log)
                specs = [sr.clean_visual(b.get("visual"), i) for i, b in enumerate(script.get("beats") or [])]
                size = tuple((self.factory.get("images") or {}).get("size") or [768, 1344])[:2]
                plates = sr.make_plates(specs, str(script.get("topic") or item.get("topic") or ""), self.images,
                                        d / "plates", seed, size, log=self.log)
            sr.render(script, timing, d / "scenes", vis_path, seed=seed, plates=plates,
                      workers=int(scfg.get("workers", os.cpu_count() or 2)), log=self.log)
        elif ch["renderer"] == "blender" and visual_router.uses_images(ch):
            scene = script.get("scene") or {}
            if self.llm is not None and not any("image" in s for b in scene.get("beats") or [] for s in b.get("shots") or []):
                scene = visual_router.direct_images(self.llm, script, ch, log=self.log)   # a script made before ai_image
                if scene:
                    script["scene"] = scene
            shots = self.shots_for(item, ch, script, timing, d)
            seed = zlib.crc32(item["id"].encode()) % 10_000
            plan = visual_router.blender_plan(shots, ch, d / "shots", seed)
            (d / "shot_plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
            if self.dry:
                return self.preview_visual(spec, timing, d) if self.args.preview else None
            from . import image_gen
            if self.images is None:
                self.images = image_gen.ImageGen(self.factory.get("images") or {}, log=self.log)
            dirs = [d / "shots" / f"shot_{s['index']:03d}" for s in shots]
            size = tuple((self.factory.get("images") or {}).get("size") or [768, 1344])[:2]
            used = visual_router.make_keyframes(shots, dirs, ch, self.images, cast=(script.get("scene") or {}).get("cast", ""),
                                                seed=seed, size=size, log=self.log)
            self.log(f"{item['id']}: {len(shots)} AI pictures (session totals by provider: {used})")
            visual_router.render_shots(shots, plan, dirs, ch, vis_path, script=script, log=self.log)
        elif ch["renderer"] == "blender":
            from . import blender_renderer as br
            shots = self.shots_for(item, ch, script, timing, d)
            seed = zlib.crc32(item["id"].encode()) % 10_000
            plan = visual_router.blender_plan(shots, ch, br.FRAME_CACHE / item["id"], seed)
            (d / "shot_plan.json").write_text(json.dumps(plan, indent=1), encoding="utf-8")
            if self.dry:
                return self.preview_visual(spec, timing, d) if self.args.preview else None
            if self.blender_bin is None:
                self.blender_bin = br.ensure_blender(ch["blender"].get("version", br.DEFAULT_VERSION))
            gpu.SLOT.release_all()   # Blender (a separate process) gets both T4s to itself
            dirs = br.render(plan, self.blender_bin, log=self.log)
            visual_router.render_shots(shots, plan, dirs, ch, vis_path, script=script, log=self.log)
            if not self.factory["batch"].get("keep_frames"):
                br.cleanup(Path(plan["out_dir"]))
        elif ch["renderer"] == "object3d":
            from . import object_renderer as orr
            spec_path = d / "object_spec.json"
            chunks = orr.ready_chunks(d)
            if chunks and spec_path.exists():           # rendered on the sharded GitHub runners
                orr.concat(chunks, vis_path)
                self.log(f"{item['id']}: joined {len(chunks)} rendered 3D chunks")
            else:
                scene = orr.build_spec(script, timing, orr.load_model(item["topic"]["model"]), ch, item["kind"],
                                       spec, log=self.log)
                spec_path.write_text(json.dumps(scene, indent=1), encoding="utf-8")
                if self.dry:
                    return self.preview_visual(spec, timing, d) if self.args.preview else None
                if getattr(self.args, "object_shards", False):
                    raise orr.Deferred(f"{orr.frames_total(scene)} frames wait for the shard renderers")
                if self.blender_bin is None:
                    self.blender_bin = br_ensure(ch)
                orr.render_local(scene, self.blender_bin, d, vis_path, log=self.log)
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

    def shots_for(self, item: dict[str, Any], ch: dict[str, Any], script: dict[str, Any], timing: dict[str, Any],
                  d: Path) -> list[dict[str, Any]]:
        """The 2-3 s shot plan (saved next to the item so the compositor check can read it)."""
        shots = visual_router.plan_shots(script, timing, ch, script.get("scene"))
        cfg = retention_guard.settings(self.factory)
        problems = retention_guard.check_shots(shots, cfg["shot_seconds"], total=timing["duration"])
        if problems:
            raise ValueError(f"shot plan breaks the pacing rule: {problems[:3]}")
        (d / "shots.json").write_text(json.dumps(shots, indent=1, ensure_ascii=False), encoding="utf-8")
        modes = {m: sum(1 for s in shots if s["mode"] == m) for m in visual_router.MODES}
        self.log(f"{item['id']}: {len(shots)} shots ({', '.join(f'{k} {v}' for k, v in modes.items() if v)})")
        return shots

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
        shots_path = d / "shots.json"
        shots = json.loads(shots_path.read_text(encoding="utf-8")) if shots_path.exists() else None
        from . import audio_utils
        wav = d / "tts" / "narration.wav"
        audio, sr = audio_utils.read_wav(wav) if wav.exists() else (None, 24000)
        check = retention_guard.check_render(script, timing, ch, self.factory, audio=audio, sr=sr, shots=shots)
        if not check.ok:
            raise ValueError(f"retention guard (render): {check.errors[:4]}")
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
            compositor.thumbnail(final, script["title"], thumb, (ch.get("manim") or ch.get("object3d") or {}).get("accent", "#4CC9F0"), font=font)
        self.ckpt.mark(item["id"], "composite")
        self.log(f"{item['id']}: composite ok ({compositor.probe(final)['duration']:.1f}s)")
        return final, thumb

    def stage_upload(self, item: dict[str, Any], ch: dict[str, Any], script: dict[str, Any], timing: dict[str, Any],
                     final: Path | None, thumb: Path | None) -> dict[str, Any]:
        if self.timing_test:
            # a measurement run: keep the video for review, but schedule nothing (no manifest, no topic history)
            folder = f"tests/{self.week}/{item['channel']}"
            file_id = self.storage.upload(final, folder) if final else None
            if thumb:
                self.storage.upload(thumb, folder)
            self.ckpt.mark(item["id"], "upload", drive_file_id=file_id)
            return {"publish_at": "(timing test: not scheduled)", "title": str(script.get("title", ""))}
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
        if item["id"] in (self.ckpt.data.get("redone") or {}):
            entry["remade"] = self.ckpt.data["redone"][item["id"]]
        mf.upsert(self.manifest, entry)
        self.save_manifest(entry)
        topics = self.history.setdefault("topics", {}).setdefault(item["channel"], [])
        topic_name = item["topic"]["id"] if isinstance(item["topic"], dict) else item["topic"]
        if topic_name not in topics:
            topics.append(topic_name)
        if config.is_lesson(ch) and item["kind"] == "long":
            done = self.history.setdefault("study_done", [])
            if item["topic"]["id"] not in done:
                done.append(item["topic"]["id"])
        self.storage.upload_json(self.history, drive_sync.state_folder(), "history.json", self.work)
        self.ckpt.mark(item["id"], "upload", drive_file_id=file_id, thumbnail_file_id=thumb_id)
        return entry

    def save_manifest(self, entry: dict[str, Any] | None = None) -> None:
        """Write this batch's new item into the Drive manifest. Only that item: the other items on
        Drive may have been changed since (uploaded, or moved to an earlier slot by the publisher's
        --bring-forward), and the batch's older copies of them must not undo that."""
        remote = self.storage.read_json(drive_sync.week_folder(self.week), "weekly_manifest.json")
        local = self.manifest if entry is None or not remote else {**self.manifest, "items": [entry]}
        merged = mf.merge(remote, local)
        errors = mf.validate(merged)
        if errors:
            raise ValueError(f"manifest invalid: {errors[:5]}")
        self.manifest = merged
        self.storage.upload_json(merged, drive_sync.week_folder(self.week), "weekly_manifest.json", self.work)

    def apply_redo(self) -> int:
        """--redo english,hindi: make every video of these channels in this week again, once (a later session of
        the same week does not redo them again). English keeps its script and voice and gets new pictures;
        the Hindi stick-figure channel needs a new script, because its scenes are written by the script writer.
        The re-made video replaces the old one in the manifest, even one the publisher already uploaded."""
        chans = {c.strip() for c in (getattr(self.args, "redo", None) or "").split(",") if c.strip()}
        chans |= set(((self.factory.get("batch") or {}).get("redo") or {}).get(self.week) or [])   # factory.yaml
        if not chans:
            return 0
        done = self.ckpt.data.setdefault("redone", {})
        n = 0
        for it in self.plan():
            if it["channel"] not in chans or it["id"] in done:
                continue
            ch = self.channels[it["channel"]]
            first = "visuals" if ch["renderer"] == "blender" else "script"
            self.ckpt.reset(it["id"], first)
            self.ckpt.data["items"].get(it["id"], {}).pop("errors", None)   # earlier failures do not count
            for name in ("visual.mp4", f"{it['id']}.mp4") + (("script.json",) if first == "script" else ()):
                (self.work / it["id"] / name).unlink(missing_ok=True)
            done[it["id"]] = f"{first}@{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}"
            n += 1
        self.ckpt.save()
        if n:
            self.log(f"redo: {n} video(s) of {', '.join(sorted(chans))} will be made again")
        self.reconcile_remade()
        return n

    def reconcile_remade(self) -> int:
        """Re-made videos whose manifest entry still points at the old upload (2026-W53: the replacement check
        compared Drive file ids, but the new video went into the same file) get their entry written again."""
        redone = self.ckpt.data.get("redone") or {}
        if not redone:
            return 0
        remote = self.storage.read_json(drive_sync.week_folder(self.week), "weekly_manifest.json")
        if not remote:
            return 0
        on_record = {i["id"]: i for i in remote.get("items", [])}
        n = 0
        for it in self.plan():
            mark, old = redone.get(it["id"]), on_record.get(it["id"])
            up = self.ckpt.stage(it["id"], "upload") or {}
            # any remade mark on record (also the plain `true` of the first W53 session) means the entry is new
            if not mark or not old or old.get("remade") or not self.ckpt.item_done(it["id"]) \
                    or not up.get("drive_file_id"):
                continue
            ch = self.channels[it["channel"]]
            script = self.stage_script(it, ch, self.item_dir(it))   # finished: read back from Drive
            slot = {"id": it["id"], "kind": it["kind"], "publish_at": mf.parse_iso(it["publish_at"])}
            entry = mf.make_item(ch, slot, script, drive_file_id=up["drive_file_id"],
                                 thumbnail_file_id=up.get("thumbnail_file_id"),
                                 duration=(self.ckpt.stage(it["id"], "audio") or {}).get("duration"))
            entry["remade"] = mark
            mf.upsert(self.manifest, entry)
            self.save_manifest(entry)
            self.log(f"redo: {it['id']} now replaces its old upload {old.get('youtube_video_id') or ''}".rstrip())
            n += 1
        return n

    def pending(self) -> list[dict[str, Any]]:
        items = self.plan()[: self.args.limit] if self.args.limit else self.plan()
        return [it for it in items if not self.ckpt.item_done(it["id"])]

    # ------------------------------------------------------------------ main loop
    def estimate(self, item: dict[str, Any], ch: dict[str, Any]) -> float:
        spec = config.video_spec(ch, item["kind"])
        dur = (spec["min_seconds"] + spec["max_seconds"]) / 2
        tts = EST["tts_indic"] if ch["voice"]["engine"] != "kokoro" else EST["tts_kokoro"] * (6 if item["kind"] == "long" else 1)
        if ch["renderer"] == "stickman":
            vis = 4 * EST["ai_image_seconds"] + dur * EST["stickman_seconds_per_second"]
        elif ch["renderer"] == "blender" and visual_router.uses_images(ch):
            shots = dur / 2.5
            vis = shots * EST["ai_image_seconds"] + dur * spec["fps"] * EST["parallax_seconds_per_frame"]
        elif ch["renderer"] == "blender":
            vcfg = ch.get("visuals") or {}
            shots = dur / 2.5
            anim_share = 0.15 if (vcfg.get("beat_modes") or {}) else 0.0
            if vcfg.get("default_mode", "parallax_25d") == "blender_3d":
                anim_share = 1.0
            if vcfg.get("allowed_modes") and "blender_3d" not in vcfg["allowed_modes"]:
                anim_share = 0.0   # e.g. a CPU session: stills + 2.5D only
            anim_frames = dur * anim_share * spec["fps"] / max(1, ch["blender"].get("frame_step", 1))
            vis = (90 + anim_frames * EST["blender_seconds_per_frame"]
                   + shots * (1 - anim_share) * EST["blender_seconds_per_still"]
                   + dur * (1 - anim_share) * spec["fps"] * EST["parallax_seconds_per_frame"])
        else:
            from .manim_renderer import estimate_seconds
            vis = estimate_seconds({"duration": dur}, item["kind"])
        comp = EST["compose_long"] if item["kind"] == "long" else EST["compose_short"]
        scale = float(config.cpu_profile(self.factory).get("estimate_scale", 3.0)) if self.cpu else 1.0
        return EST["script"] + (tts + vis + comp) * scale + EST["upload"]

    def run(self) -> int:
        items = self.plan()
        if self.args.limit:
            items = items[: self.args.limit]
        total_est = sum(self.estimate(it, self.channels[it["channel"]]) for it in items)
        device = "CPU" if self.cpu else "GPU"
        self.log(f"week {self.week}: {len(items)} items, estimated {total_est / 3600:.1f} {device}-session hours "
                 f"(budget {self.guard.budget / 3600:.1f} h){' [DRY RUN]' if self.dry else ''}"
                 f"{' [TIMING TEST: nothing is scheduled]' if self.timing_test else ''}")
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
            secs: dict[str, float] = {}
            t_item = t_stage = time.time()

            def lap(name: str) -> None:
                nonlocal t_stage
                now = time.time()
                secs[name] = round(now - t_stage, 1)
                t_stage = now
            try:
                script = self.stage_script(item, ch, d)
                lap("script")
                stage = "audio"
                timing = self.stage_audio(item, ch, script, d)
                lap("audio")
                stage = "visuals"
                visual = self.stage_visuals(item, ch, script, timing, d)
                lap("visuals")
                stage = "composite"
                final, thumb = self.stage_composite(item, ch, script, timing, visual, d)
                lap("composite")
                stage = "upload"
                entry = self.stage_upload(item, ch, script, timing, final, thumb)
                lap("upload")
                self.log(f"{item['id']}: done in {(time.time() - t_item) / 60:.1f} min on {device} ("
                         + ", ".join(f"{k} {v:.0f}s" for k, v in secs.items()) + ")")
                self.report.append({"id": item["id"], "status": "ok", "publish_at": entry["publish_at"],
                                    "duration": timing["duration"], "title": entry["title"], "seconds": secs})
                if not self.dry and not self.factory["batch"].get("keep_frames"):
                    shutil.rmtree(d, ignore_errors=True)
            except Exception as exc:
                if type(exc).__name__ == "Deferred":
                    self.log(f"{item['id']}: script and voice ready; {exc}")
                    self.report.append({"id": item["id"], "status": "waiting for 3D render shards"})
                    continue
                failures += 1
                self.ckpt.fail(item["id"], stage, f"{type(exc).__name__}: {exc}")
                self.log(f"{item['id']}: FAILED at {stage}: {type(exc).__name__}: {str(exc)[:400]}")
                if self.args.verbose:
                    traceback.print_exc()
                self.report.append({"id": item["id"], "status": f"failed at {stage}", "error": str(exc)[:300]})
        max_attempts = int(self.factory["llm"].get("max_attempts_per_item", 3))
        pending = [it["id"] for it in items
                   if not self.ckpt.item_done(it["id"]) and self.ckpt.failures(it["id"]) < max_attempts]
        self.finish(failures, pending)
        if self.dry:
            return 1 if failures else 0
        return 0

    def finish(self, failures: int, pending: list[str] | None = None) -> None:
        errors = mf.validate(self.manifest)
        pending = list(pending or [])
        # complete: every item is made or has used all its attempts, so the daily watchdog stops pushing
        summary = {"week": self.week, "dry_run": self.dry, "finished_at": mf.iso(datetime.now(timezone.utc)),
                   "elapsed_minutes": round(self.guard.elapsed() / 60, 1), "failures": failures,
                   "complete": not pending, "pending": len(pending),
                   "plan_version": int(self.factory["quality"].get("plan_version", 1)),
                   "device": "cpu" if self.cpu else "gpu", "timing_test": self.timing_test,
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
        if ch["renderer"] == "blender":
            vis = ch.get("visuals") or {}
            for mode in [vis.get("default_mode", "parallax_25d"), *(vis.get("beat_modes") or {}).values()]:
                if mode not in schemas.VISUAL_MODES:
                    errors.append(f"{name}: unknown visual mode {mode!r}")
            depth = str(vis.get("depth_model", visual_router.DEPTH_MODEL)).lower()
            if any(bad in depth for bad in visual_router.NONCOMMERCIAL_DEPTH):
                errors.append(f"{name}: {depth} is CC-BY-NC; use Depth-Anything-V2-Small (Apache-2.0)")
            if "sdxl-turbo" in json.dumps(vis).lower():
                errors.append(f"{name}: SDXL-Turbo is non-commercial")
            lo, hi = (vis.get("shot_seconds") or [2.0, 3.0])[:2]
            if not (1.5 <= float(lo) <= float(hi) <= 3.0):
                errors.append(f"{name}: visuals.shot_seconds must sit inside 2-3 s")
        if not config.is_lesson(ch):
            lo, hi, hard = retention_guard.limits(ch, "short")
            if (lo, hi) != (28.0, 40.0) or hard > 42:
                errors.append(f"{name}: Shorts must be 28-40 s with a hard cap of at most 42 s (have {lo}-{hi}/{hard})")
    per_week = {n: len(mf.plan_slots(c, mf.target_week())) for n, c in channels.items()}
    if per_week.get("english") != 14 or per_week.get("hindi") != 14:
        errors.append(f"English and Hindi need 14 Shorts a week (2 a day), plan has {per_week}")
    study = [s["kind"] for s in mf.plan_slots(channels["study"], mf.target_week())]
    if study.count("long") != 1 or study.count("short") != 4:
        errors.append(f"Study needs 1 long + exactly 4 Shorts a week, plan has {study}")
    s_lo, s_hi, _ = retention_guard.limits(channels["study"], "short")
    if (s_lo, s_hi) != (30.0, 38.0):
        errors.append(f"study: Shorts must be 30-38 s (have {s_lo}-{s_hi})")
    long_spec = config.video_spec(channels["study"], "long")
    if not (240 <= long_spec["min_seconds"] <= long_spec["max_seconds"] <= 720):
        errors.append("study: long-form must sit inside 4-12 min")
    errors += study_planner.validate(config.load_curriculum())
    cur = config.load_curriculum()
    if cur.get("kind") == "objects":
        from . import object_renderer
        week = max(mf.target_week(), cur["start_week"])
        model = study_planner.week_plan(cur, week)["model"]
        try:
            errors += object_renderer.validate_model(object_renderer.load_model(model))
        except FileNotFoundError as exc:
            errors.append(f"study {week}: {exc}")
    nim = factory["llm"].get("nvidia") or {}
    for bad in ("temperature", "top_p", "seed"):
        if bad in nim:
            errors.append(f"factory.yaml llm.nvidia: Kimi K3 must not receive {bad}")
    if not int(nim.get("max_completion_tokens", 0) or 0):
        errors.append("factory.yaml llm.nvidia: max_completion_tokens must be set")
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
    ap.add_argument("--gpu-budget-minutes", type=float, dest="gpu_budget_minutes",
                    help="stop starting new items after this many minutes of the GPU session "
                         "(default: batch.gpu_budget_minutes); finished items are checkpointed for the next run")
    ap.add_argument("--out", help="working directory (default factory_out/ for dry runs, /tmp/factory_work otherwise)")
    ap.add_argument("--replan", action="store_true", help="ignore the saved plan for this week")
    ap.add_argument("--redo", help="comma list of channels whose videos this week are made again (once), e.g. "
                                   "english,hindi; the new videos replace the old ones")
    ap.add_argument("--setup", action="store_true", help="install GPU-session dependencies first (Kaggle)")
    ap.add_argument("--cpu", action="store_true", help="no GPU in this session: lighter visuals from "
                                                        "factory.yaml kaggle.cpu_fallback, CPU time budget")
    ap.add_argument("--timing-test", action="store_true", dest="timing_test",
                    help="make real videos to measure stage times, but schedule nothing: no manifest or topic "
                         "history; videos go to Drive tests/<week>/<channel>")
    ap.add_argument("--object-shards", action="store_true", dest="object_shards",
                    help="object3d (Study): stop after writing object_spec.json; the frames are rendered by "
                         "parallel shard jobs and joined on the next run (.github/workflows/study_factory.yml)")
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
        batch.apply_redo()
        if args.setup and not args.dry_run:
            pending = batch.pending()
            if not pending:
                batch.log(f"week {batch.week}: every item is already done; nothing to resume")
                batch.upload_log()
                return 0
            renderers = {batch.channels[it["channel"]]["renderer"] for it in pending}
            engines = {batch.channels[it["channel"]]["voice"]["engine"] for it in pending}
            vis_cfgs = [batch.channels[it["channel"]].get("visuals") or {} for it in pending]
            need_parallax = any(v.get("default_mode", "parallax_25d") == "parallax_25d" or
                                "parallax_25d" in (v.get("beat_modes") or {}).values() for v in vis_cfgs if v)
            need_ai_video = any((v.get("ai_video_hook") or {}).get("enabled") for v in vis_cfgs)
            from . import setup_env
            setup_env.LOG = batch.log
            batch.log(f"setup for {len(pending)} pending item(s): renderers {sorted(renderers)}, voices {sorted(engines)}")
            batch.upload_log()
            need_blender = any(batch.channels[it["channel"]]["renderer"] == "blender"
                               and not visual_router.uses_images(batch.channels[it["channel"]]) for it in pending)
            setup_env.setup(need_blender=need_blender, need_manim="manim" in renderers,
                            need_kokoro="kokoro" in engines, need_parallax=need_parallax, need_ai_video=need_ai_video)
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
