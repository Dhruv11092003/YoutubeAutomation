"""End-to-end production of one Short, with checkpoint recovery.

  plan -> topic -> research -> script (+fact-check +editorial loop) -> storyboard
  -> assets -> narration -> audio -> render -> quality control -> monetization guard
  -> metadata -> package -> Drive delivery -> history

Every stage writes its result to work/<production_id>/state.json. Re-running with
the same production id skips finished stages (no repeated API spend).
Usage:
  python -m pipeline.make_short                     # new production
  python -m pipeline.make_short --resume HM-...     # resume a crashed run
  python -m pipeline.make_short --count 2           # several in one run
  python -m pipeline.make_short --pillar neuroscience --format experiment_story   # steer a sample
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
import traceback
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import asset_manager as AM
from . import audio_processor as AP
from . import brand_system as B
from . import editorial_review, fact_checker, log, metadata, monetization_guard, originality_checker, planner
from . import quality_control as QC
from . import research, scriptwriter, storyboard, subtitles, topic_history, topic_selector, video_editor, visual_retriever, voice
from .config import load_config
from .db import Database
from .llm import LLMUnavailable, get_llm
from .settings import ROOT, load_settings
from .source_manager import Source, references_text
from .strategy_manager import StrategyStore

L = log.get("make_short")
class TopicRejected(RuntimeError):
    """The topic's evidence did not hold up; the production can continue with another topic."""


STAGES = ("plan", "topic", "research", "script", "storyboard", "assets", "narration", "audio", "render", "qc",
          "monetization", "metadata", "package", "deliver", "record")


def slug(text: str, n: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:n].strip("-")


def new_production_id(work_root: Path) -> str:
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    n = 1
    while (work_root / f"HM-{day}-{n:02d}").exists():
        n += 1
    return f"HM-{day}-{n:02d}"


class Production:
    def __init__(self, pid: str, settings, llm, steer: dict | None = None):
        self.pid, self.s, self.llm, self.steer = pid, settings, llm, steer or {}
        self.dir = settings.work_dir / pid
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / "state.json"
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else {"production_id": pid, "done": [], "data": {}}
        self.cfg = load_config()
        self.db = Database(self.cfg["database_path"])
        self.store = StrategyStore(self.cfg, self.db)
        self.strategy = self.store.load()
        self.history = topic_history.load()

    # -------------------------------------------------------------- state
    def save(self):
        self.state_path.write_text(json.dumps(self.state, indent=1, default=str), encoding="utf-8")

    def done(self, stage: str) -> bool:
        return stage in self.state["done"]

    def mark(self, stage: str, **data):
        self.state["data"].update(data)
        if stage not in self.state["done"]:
            self.state["done"].append(stage)
        self.state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.save()
        L.info(f"[{self.pid}] stage done: {stage}")

    @property
    def d(self) -> dict:
        return self.state["data"]

    # -------------------------------------------------------------- stages
    def run(self) -> dict:
        try:
            while True:
                try:
                    for st in STAGES:
                        if not self.done(st):
                            getattr(self, f"stage_{st}")()
                    break
                except TopicRejected as exc:
                    if not self._next_topic(str(exc)):
                        raise
            return {"production_id": self.pid, "status": self.d.get("final_status"), "dir": str(self.dir)}
        except Exception as exc:
            self.state["error"] = f"{exc.__class__.__name__}: {exc}"
            self.state["traceback"] = traceback.format_exc()[-4000:]
            self.save()
            L.error(f"[{self.pid}] failed: {exc}")
            self._deliver_failure()
            raise
        finally:
            self.db.close()

    def stage_plan(self):
        plan = planner.plan_next_video(self.db, self.cfg, self.strategy)
        ch = self.s.channel
        plan["narration_voice"] = plan.get("narration_voice") if ":" in str(plan.get("narration_voice")) else ch["voice"]["primary"]
        plan["narration_target_wpm"] = plan.get("narration_target_wpm") or ch["voice"]["target_wpm"]
        plan["target_duration_range"] = plan.get("target_duration_range") or ch["production"]["duration_range"]
        for k, v in self.steer.items():
            if v:
                plan[k] = v
        self.mark("plan", plan=plan)

    def stage_topic(self):
        if self.steer.get("topic"):
            topic = {"topic": self.steer["topic"], "angle": self.steer.get("angle", ""), "pillar": self.d["plan"]["content_pillar"],
                     "search_queries": self.steer.get("search_queries") or [self.steer["topic"]],
                     "story_format": self.d["plan"].get("storytelling_format"), "sensitivity": "none", "steered": True}
        else:
            topic = topic_selector.select(self.llm, self.history, self.strategy, self.d["plan"])
        self.mark("topic", topic=topic)

    def stage_research(self):
        t = self.d["topic"]
        queries = (t.get("search_queries") or [t["topic"]])[:3]
        found = research.search(queries, per_source=5, topic=t["topic"], context=t.get("angle", ""),
                                citation=t.get("key_study"))
        from .evidence_validator import verify_bibliographic
        good = [s for s in found if (s.kind or "") not in research.BAD_KINDS][:8]
        for s in good:
            verify_bibliographic(s)
        good = [s for s in good if s.bibliographic_verified]
        if not good:
            raise TopicRejected(f"no verifiable, relevant peer-reviewed source found for '{t['topic']}'")
        cred = research.credibility(good)
        self.mark("research", sources=[s.to_dict() for s in good], research_credibility=cred)

    def _next_topic(self, reason: str) -> bool:
        """The evidence did not hold up: remember why, and move on to the next-best topic (bounded)."""
        attempts = self.state.setdefault("topic_attempts", [])
        attempts.append({"topic": self.d.get("topic", {}).get("topic"), "reason": reason[:500]})
        if self.d.get("topic", {}).get("steered") or len(attempts) >= self.s.channel["production"].get("max_topic_attempts", 3):
            return False
        topic_selector.reject(self.d.get("topic", {}), reason)
        self.state["done"] = [st for st in self.state["done"] if st == "plan"]
        for k in ("topic", "sources", "research_credibility", "script", "fact", "editorial", "script_attempts"):
            self.d.pop(k, None)
        self.save()
        L.warning(f"[{self.pid}] topic rejected ({reason[:160]}); trying the next topic ({len(attempts) + 1})")
        return True

    def _sources(self) -> list[Source]:
        return [Source.from_dict(s) for s in self.d["sources"]]

    def stage_script(self):
        plan, topic, sources = self.d["plan"], self.d["topic"], self._sources()
        avoid = {"hooks": [v.get("hook") for v in self.history["videos"] if v.get("hook")],
                 "conclusions": [v.get("conclusion") for v in self.history["videos"] if v.get("conclusion")],
                 "examples": [e for v in self.history["videos"] for e in (v.get("examples") or [])]}
        plan = dict(plan)
        if topic.get("story_format"):
            plan.setdefault("storytelling_format", topic["story_format"])
        script = scriptwriter.write(self.llm, topic, sources, plan, avoid)
        script.update(production_id=self.pid, topic=topic["topic"], angle=topic.get("angle", ""), pillar=topic["pillar"],
                      sensitivity=topic.get("sensitivity"))
        attempts = []
        for rnd in range(self.s.channel["production"]["max_script_revisions"] + 1):
            fact = fact_checker.check_script(script, sources, self.llm, topic["topic"])
            sources = fact.sources
            ed = editorial_review.review(script, plan, self.history, self.llm)
            attempts.append({"round": rnd, "fact": fact.verdict, "editorial": ed["passed"], "fixes": fact.fixes + ed["fixes"]})
            if fact.verdict == "pass" and ed["passed"]:
                break
            if fact.verdict == "reject" or rnd == self.s.channel["production"]["max_script_revisions"]:
                break
            keep = dict(production_id=self.pid, topic=topic["topic"], angle=topic.get("angle", ""), pillar=topic["pillar"],
                        sensitivity=topic.get("sensitivity"))
            script = scriptwriter.revise(self.llm, script, fact.fixes + ed["fixes"], sources, plan)
            script.update(keep)
        script.pop("_similarity", None)
        self.mark("script", script=script, fact=fact.to_dict(), editorial=ed, script_attempts=attempts,
                  sources=[s.to_dict() for s in sources])
        if fact.verdict == "reject":
            for c in fact.checks:
                L.warning(f"[{self.pid}] claim {c.status}: {c.claim[:140]} | {'; '.join(c.problems)[:300]}")
            L.warning(f"[{self.pid}] sources: {[(x.short_cite, x.title[:60]) for x in sources[:8]]}")
            raise TopicRejected(f"fact-check rejected the topic: {fact.notes}")

    def stage_storyboard(self):
        board = storyboard.build(self.llm, self.d["script"], self.d["fact"], self.strategy["preferences"])
        self.mark("storyboard", storyboard=board)

    def stage_assets(self):
        board = self.d["storyboard"]
        used, assets = set(), []
        recent = [v.get("accent") for v in self.history["videos"][-3:] if v.get("accent")]
        look = B.look_for(self.pid, self.d["plan"].get("subtitle_style", "phrase_based"), recent)
        for sc in board["scenes"]:
            sc["duration"] = sc["estimated_duration"]
            if sc["visual_type"] in ("stock", "still"):
                vision = os.environ.get("HM_VISION_CHECKS", "1") != "0"
                a = visual_retriever.find(sc, used, self.llm if hasattr(self.llm, "client") else None, vision=vision)
                if a:
                    AM.fetch(a)
                    used.add(a.asset_id)
                    assets.append(a)
                    sc["asset_id"] = a.asset_id
                    continue
                # nothing relevant enough: an ORIGINAL graphic replaces filler footage
                sc["visual_type"], sc["template"] = "graphic", "text_reveal"
                sc["spec"] = {"text": sc["narration"].split(".")[0][:110] + ".", "underline": True}
                sc["fallback_reason"] = "no sufficiently relevant licensed footage"
            assets.append(AM.original(f"original:{self.pid}:scene{sc['scene']}", "animation",
                                      f"motion graphic '{sc.get('template')}' scene {sc['scene']}", sc["scene"]))
        assets.append(AM.original(f"original:{self.pid}:score", "music", "procedural score"))
        assets.append(AM.original(f"original:{self.pid}:sfx", "sfx", "synthesized sound design"))
        self.mark("assets", storyboard=board, assets=[asdict(a) for a in assets], look=asdict(look))

    def stage_narration(self):
        plan = self.d["plan"]
        nar, timing = voice.narrate(self.d["storyboard"]["scenes"], self.dir / "audio", self.s.models_dir,
                                    plan.get("narration_voice") or voice.DEFAULT_VOICE, plan.get("narration_target_wpm", 160),
                                    self.s.channel["voice"]["fallback"], plan.get("pause_style", "natural"))
        self.mark("narration", narration=nar.to_json(), timing=timing)

    def stage_audio(self):
        nar, board = self.d["narration"], self.d["storyboard"]
        events = []
        for sc, tm in zip(board["scenes"], self.d["timing"]):
            if sc.get("sfx") in ("whoosh", "tick", "hit", "riser"):
                events.append({"kind": sc["sfx"], "at": max(0.0, tm["start"] - (0.35 if sc["sfx"] in ("whoosh", "riser") else 0)),
                               "gain": 0.8})
        mood = board.get("music_mood", "reflective")
        res = AP.produce_audio(Path(nar["path"]), nar["duration"], self.d["plan"].get("music_style", "ambient_minimal"),
                               int(self.d["look"]["seed"]), mood, events[:6], self.dir / "audio")
        self.mark("audio", audio={k: (str(v) if isinstance(v, Path) else v) for k, v in res.items()})

    def stage_render(self):
        look = B.Look(**self.d["look"])
        board, timing, nar = self.d["storyboard"], self.d["timing"], self.d["narration"]
        assets = {a["asset_id"]: a for a in self.d["assets"]}
        scenes = []
        for i, (sc, tm) in enumerate(zip(board["scenes"], timing)):
            end = timing[i + 1]["start"] if i + 1 < len(timing) else nar["duration"]
            dur = max(1.2, end - tm["start"] + (0.15 if i == 0 else 0))
            if sc["visual_type"] == "graphic":
                vis = {"type": "graphic", "template": sc.get("template", "text_reveal"), "spec": sc.get("spec", {})}
            else:
                a = assets[sc["asset_id"]]
                vis = {"type": "still" if a["asset_type"] == "image" else "stock", "path": a["file"], "camera": sc.get("camera", "static"),
                       "label": sc.get("label") or None}
            scenes.append({"duration": dur, "transition_out": sc.get("transition_out", "cut"), "visual": vis})
            sc["duration"], sc["rendered"] = round(dur, 2), True
        clips, durs, trans = video_editor.render_scenes(scenes, look, self.dir / "scenes")
        joined = video_editor.join(clips, durs, trans, self.dir / "joined.mp4")
        words = [(w[0], w[1], w[2]) for s in nar["sentences"] for w in s["words"]]
        keys = {k for sc in board["scenes"] for k in sc.get("subtitle_emphasis", [])}
        ass = subtitles.write_ass(self.dir / "subtitles.ass", words, look, keys)
        srt = subtitles.write_srt(self.dir / "captions.srt", words)
        name = f"{self.pid}_{slug(self.d['script'].get('working_title') or self.d['topic']['topic'])}.mp4"
        final = video_editor.finalize(joined, Path(self.d["audio"]["final"]), ass, nar["duration"], self.dir / name)
        thumb = self.dir / f"{self.pid}_thumbnail.jpg"
        video_editor._run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{min(2.5, nar['duration'] / 3):.2f}", "-i", str(final),
                           "-frames:v", "1", "-q:v", "3", str(thumb)])
        self.mark("render", video=str(final), subtitles=str(ass), captions=str(srt), thumbnail=str(thumb), storyboard=board)

    def stage_qc(self):
        from .voice import load_pronunciations
        script, nar = self.d["script"], self.d["narration"]
        dur = float(video_editor.probe(Path(self.d["video"]))["format"]["duration"])
        checks = (QC.script_checks(script, self.d["fact"], self.d["editorial"], self.d["plan"]) +
                  QC.visual_checks(Path(self.d["video"]), self.d["storyboard"]["scenes"], self.d["assets"], dur) +
                  QC.audio_checks(Path(self.d["audio"]["final"]), nar, dur, self.d["audio"],
                                  QC.unknown_terms(" ".join(s["narration"] for s in script["scenes"]), load_pronunciations())) +
                  QC.file_checks(Path(self.d["video"]), Path(self.d["subtitles"])))
        orig = originality_checker.check(self.pid, script, self.d["storyboard"], self.d["assets"], self.history,
                                         self.llm if hasattr(self.llm, "client") else None)
        checks.append(QC.Check("script", "originality_full", orig["passed"], "; ".join(orig["issues"]) or "original", 2, True))
        qc = QC.evaluate(checks)
        QC.save(qc, self.dir / "quality_report", self.d["script"].get("working_title", self.pid))
        self.mark("qc", qc=qc, originality=orig)

    def stage_monetization(self):
        attributions = AM.attribution_lines([AM.Asset(**a) for a in self.d["assets"]])
        draft_desc = "Credits: " + "; ".join(attributions) if attributions else ""
        assets = []
        for a in self.d["assets"]:
            a = dict(a)
            lic = (a.get("license") or "").lower()
            if a.get("source") == "wikimedia":
                a["license"] = "public-domain" if ("public" in lic or lic == "pd") else "cc0" if "cc0" in lic else "cc-by" if "cc by" in lic else lic
            assets.append(a)
        manifest = monetization_guard.build_manifest(self.pid, self.d["script"], self.d["fact"], self.d["storyboard"],
                                                     self.d["timing"], assets, draft_desc, self.s.channel)
        mon = monetization_guard.assess(self.pid, manifest, self.strategy, self.dir, self.cfg)
        self.mark("monetization", monetization=mon, attributions=attributions)

    def stage_metadata(self):
        meta = metadata.generate(self.llm, self.d["script"], self.d["fact"], self.d["attributions"], self.s.channel,
                                 self.d["monetization"]["disclosure"])
        self.mark("metadata", metadata=meta)

    def stage_package(self):
        qc, mon = self.d["qc"], self.d["monetization"]
        status = "ready_to_upload"
        reasons = []
        if qc["status"] != "ready_to_upload":
            status, reasons = "needs_review", reasons + qc["critical_failures"] + [f"QC score {qc['score']}"]
        if mon["route"] != "approved":
            status = "needs_review"
            reasons.append(f"monetization guard: {mon['route']} (risk {mon['risk_score']})")
        pkg = self.dir / "package"
        pkg.mkdir(exist_ok=True)
        files = {}
        def put(label, src, name=None):
            if src and Path(src).exists():
                dst = pkg / (name or Path(src).name)
                shutil.copy2(src, dst)
                files[label] = dst
        put("video", self.d["video"])
        put("thumbnail", self.d["thumbnail"])
        put("captions", self.d["captions"], f"{self.pid}_captions.srt")
        script_txt = pkg / f"{self.pid}_script.md"
        sc = self.d["script"]
        script_txt.write_text(f"# {sc.get('working_title')}\n\nTopic: {sc['topic']} · Pillar: {sc['pillar']} · Hook: {sc['hook_type']} · "
                              f"Format: {sc['story_format']}\n\n" + "\n\n".join(f"**{s['scene']}. {s.get('beat', '')}** — {s['narration']}"
                                                                          for s in sc["scenes"]) +
                              f"\n\nCentral claim: {self.d['fact']['central_claim']}\n\nEditor note: {sc.get('editor_note', '')}\n", encoding="utf-8")
        files["script"] = script_txt
        sb = pkg / f"{self.pid}_storyboard.json"
        sb.write_text(json.dumps(self.d["storyboard"], indent=2), encoding="utf-8")
        files["storyboard"] = sb
        refs = pkg / f"{self.pid}_research_references.md"
        refs.write_text(f"# Research references — {sc['topic']}\n\n" + references_text(
            [Source.from_dict(s) for s in self.d["fact"]["sources"] if s.get("bibliographic_verified")]) +
            "\n\n## Claim-by-claim verification\n\n" + "\n".join(
            f"- [{c['status']}] {c['claim']}" + (f"\n    Support: \"{c['support_quote']}\"" if c.get("support_quote") else "")
            + (f"\n    Problems: {'; '.join(c['problems'])}" if c.get("problems") else "") for c in self.d["fact"]["checks"]),
            encoding="utf-8")
        files["research"] = refs
        man = AM.write_manifest([AM.Asset(**a) for a in self.d["assets"]], pkg / f"{self.pid}_assets_manifest.json")
        files["assets_manifest"] = man
        put("qc_report", self.dir / "quality_report.md", f"{self.pid}_quality_report.md")
        put("monetization_report", mon["checklist"], f"{self.pid}_monetization_review.md")
        up = pkg / f"{self.pid}_upload.txt"
        up.write_text(metadata.upload_txt(self.pid, self.d["metadata"], {**qc, "status": status}, mon,
                                          [p.name for p in files.values()] + [up.name]) +
                      ("\nWHY THIS NEEDS REVIEW\n- " + "\n- ".join(reasons) + "\n" if reasons else ""), encoding="utf-8")
        files["upload_txt"] = up
        self.mark("package", final_status=status, review_reasons=reasons, package={k: str(v) for k, v in files.items()})
        L.info(f"[{self.pid}] result: {status}; QC {qc['score']}/100; monetization {mon['route']} (risk {mon['risk_score']})")
        for c in qc["checks"]:
            if not c["passed"]:
                L.warning(f"[{self.pid}] QC failed {c['group']}/{c['name']}{' (critical)' if c['critical'] else ''}: {c['detail'][:200]}")
        for r in reasons:
            L.warning(f"[{self.pid}] review reason: {r[:300]}")
        self.db.upsert_production(self.pid, {"production_id": self.pid, "title": self.d["metadata"]["title"],
                                             "generation_date": datetime.now(timezone.utc).date().isoformat(),
                                             "attributes": self._attributes(), "segments": self._attributes()["segments"],
                                             "experiment": self.d["plan"].get("experiment")})
        self.db.set_production_status(self.pid, "approved_for_upload" if status == "ready_to_upload" else "needs_review",
                                      note="automated gates passed; human review happens at upload" if status == "ready_to_upload" else "; ".join(reasons))

    def _attributes(self) -> dict:
        sc, plan, nar = self.d["script"], self.d["plan"], self.d["narration"]
        board = self.d["storyboard"]["scenes"]
        types = [s["visual_type"] for s in board]
        visual = "original_animation" if types.count("graphic") / len(types) >= 0.6 else (
            "cinematic_stock" if types.count("stock") / len(types) >= 0.5 else plan.get("visual_approach", "mixed"))
        return {"topic": sc["topic"], "content_pillar": sc["pillar"], "hook_type": sc["hook_type"], "hook_text": sc["hook"],
                "storytelling_format": sc["story_format"], "narration_voice": nar["voice"], "narration_wpm": nar["wpm"],
                "narration_pace": plan.get("narration_pace", "natural"), "pause_style": plan.get("pause_style"),
                "duration_seconds": round(nar["duration"], 1), "subtitle_style": self.d["look"]["subtitle_style"],
                "visual_approach": visual, "music_style": plan.get("music_style"), "editing_style": plan.get("editing_style"),
                "sfx_style": "subtle", "audio_intensity": "low", "script_text": " ".join(s["narration"] for s in sc["scenes"]),
                "segments": [{"type": monetization_guard.BEAT_TO_SEGMENT.get(s.get("beat") or "", "explanation"),
                              "start": t["start"], "end": t["end"], "text": s["narration"]} for s, t in zip(board, self.d["timing"])]}

    def stage_deliver(self):
        status = self.d["final_status"]
        files = {k: Path(v) for k, v in self.d["package"].items()}
        local = self.s.output_dir / "HiddenMind" / status / self.pid
        local.mkdir(parents=True, exist_ok=True)
        for p in files.values():
            shutil.copy2(p, local / p.name)
        result = {"local": str(local)}
        if self.s.has_drive:
            from .drive import Drive
            dr = Drive(self.s.channel["drive"]["root_folder"])
            extras = {"scripts": [files["script"]], "storyboards": [files["storyboard"]], "research_sources": [files["research"]],
                      "assets_manifest": [files["assets_manifest"]], "thumbnails": [files.get("thumbnail")],
                      "audio": [Path(self.d["audio"]["narration"])]}
            result["drive"] = dr.deliver(self.pid, status, files, extras)
        else:
            result["drive"] = "skipped: GDRIVE_TOKEN_JSON not configured (files kept in output/)"
        self.mark("deliver", delivery=result)

    def stage_record(self):
        sc, board = self.d["script"], self.d["storyboard"]
        topic_history.add({"production_id": self.pid, "generated_at": datetime.now(timezone.utc).isoformat(),
                           "status": self.d["final_status"], "topic": sc["topic"], "angle": sc.get("angle", ""), "pillar": sc["pillar"],
                           "hook": sc["hook"], "hook_type": sc["hook_type"], "format": sc["story_format"], "structure": sc["structure"],
                           "script": " ".join(s["narration"] for s in sc["scenes"]), "examples": sc.get("examples", []),
                           "conclusion": sc["scenes"][-1]["narration"],
                           "sources": [s.get("short_cite") for s in self.d["fact"]["sources"] if s.get("claims_supported")],
                           "storyboard": [{"scene": s["scene"], "type": s["visual_type"], "template": s.get("template")} for s in board["scenes"]],
                           "templates": [s.get("template") for s in board["scenes"] if s["visual_type"] == "graphic"],
                           "visual_assets": [a["asset_id"] for a in self.d["assets"] if a["source"] != "original"],
                           "voice": self.d["narration"]["voice"], "music": self.d["plan"].get("music_style"),
                           "accent": self.d["look"]["accent_name"], "title": self.d["metadata"]["title"],
                           "quality_score": self.d["qc"]["score"], "monetization_risk": self.d["monetization"]["risk_score"]},
                          llm=self.llm if hasattr(self.llm, "client") else None)
        AM.record_usage(self.pid, [AM.Asset(**a) for a in self.d["assets"]])
        self.mark("record")

    def _deliver_failure(self):
        try:
            out = self.s.output_dir / "HiddenMind" / "failed_generations" / self.pid
            out.mkdir(parents=True, exist_ok=True)
            (out / "failure.json").write_text(json.dumps({k: self.state.get(k) for k in ("error", "traceback", "done")}, indent=1),
                                              encoding="utf-8")
            if self.s.has_drive:
                from .drive import Drive
                Drive(self.s.channel["drive"]["root_folder"]).deliver(self.pid, "failed_generations", {"failure": out / "failure.json"}, {})
        except Exception as exc:  # never mask the original failure
            L.warning(f"could not deliver failure report: {exc}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=None)
    ap.add_argument("--resume")
    ap.add_argument("--pillar")
    ap.add_argument("--format", dest="storytelling_format")
    ap.add_argument("--hook")
    ap.add_argument("--topic")
    ap.add_argument("--scheduled", action="store_true", help="refuse to run until samples are approved (channel.json)")
    a = ap.parse_args(argv)
    log.setup()
    s = load_settings()
    if a.scheduled and not s.channel.get("samples_approved"):
        L.warning("scheduled generation is disabled until the three sample Shorts are approved (channel.json: samples_approved)")
        return 0
    try:
        llm = get_llm(s.gemini_model)
    except LLMUnavailable as exc:
        L.error(str(exc))
        return 2
    count = a.count or s.channel.get("videos_per_run", 1)
    steer = {"content_pillar": a.pillar, "storytelling_format": a.storytelling_format, "hook_type": a.hook, "topic": a.topic}
    results, rc = [], 0
    ids = [a.resume] if a.resume else []
    for i in range(count if not a.resume else 1):
        pid = ids[0] if ids else new_production_id(s.work_dir)
        (s.work_dir / pid).mkdir(parents=True, exist_ok=True)
        try:
            results.append(Production(pid, s, llm, steer).run())
        except Exception as exc:
            results.append({"production_id": pid, "status": "failed", "error": str(exc)[:300]})
            rc = 1
        time.sleep(2)
    print(json.dumps(results, indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
