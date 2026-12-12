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
from . import editorial_review, fact_checker, log, metadata, monetization_guard, motion_graphics, originality_checker, planner
from . import quality_control as QC
from . import illustrator, research, scene_render, scriptwriter, storyboard, subtitles, topic_history, topic_selector, video_editor, visual_retriever, voice
from .config import load_config
from .db import Database
from .llm import LLMUnavailable, get_llm
from .settings import ROOT, load_settings
from .source_manager import Source, references_text
from .strategy_manager import StrategyStore

L = log.get("make_short")
class Postponed(RuntimeError):
    """Not made now (e.g. the model needed for a good Hindi script is busy); a later scheduled start tries again."""


class TopicRejected(RuntimeError):
    """The topic's evidence did not hold up; the production can continue with another topic."""


STAGES = ("plan", "topic", "research", "script", "storyboard", "assets", "narration", "audio", "render", "qc",
          "monetization", "metadata", "package", "deliver", "upload", "record")


def slug(text: str, n: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:n].strip("-")


def new_production_id(work_root: Path) -> str:
    day = datetime.now(timezone.utc).strftime("%Y%m%d")
    # Runs started together check out the same commit and cannot see each other's IDs: start from the GitHub run
    # number so concurrent runs differ, then step past anything already used.
    n = int(os.environ["GITHUB_RUN_NUMBER"]) % 90 + 10 if os.environ.get("GITHUB_RUN_NUMBER", "").isdigit() else 1
    used = set()
    hist = ROOT / "data" / "history.json"  # survives between GitHub runs (the work folder does not)
    if hist.exists():
        used = set(re.findall(rf"HM-{day}-\d{{2}}", hist.read_text(encoding="utf-8")))
    runs = ROOT / "data" / "production_ids.txt"
    if runs.exists():
        used |= set(runs.read_text(encoding="utf-8").split())
    while (work_root / f"HM-{day}-{n:02d}").exists() or f"HM-{day}-{n:02d}" in used:
        n += 1
    runs.parent.mkdir(parents=True, exist_ok=True)
    with runs.open("a", encoding="utf-8") as fh:
        fh.write(f"HM-{day}-{n:02d}\n")
    return f"HM-{day}-{n:02d}"


_STOP = set("the a an of to in and or is are was were that this it its for on with by as at be from you your".split())


def _words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", t.lower()) if w not in _STOP and len(w) > 2}


_NUMBERISH = set("half third quarter double twice triple one two three four five six seven eight nine ten twenty thirty "
                  "forty fifty hundred thousand million percent minutes hours days weeks years".split())


def _weight(w: str) -> float:
    return 3.0 if w in _NUMBERISH or any(ch.isdigit() for ch in w) else 1.0


def cut_sentences(script: dict, bad: list[str], replace: dict[str, str] | None = None) -> tuple[dict, int]:
    """Remove, for each unverified claim, the narrated sentence that carries it (best word overlap, so a claim the
    checker paraphrased is still found). Returns the new script and how many sentences were removed."""
    draft = json.loads(json.dumps(script))
    sents = [(i, j, x) for i, sc in enumerate(draft["scenes"])
             for j, x in enumerate(re.split(r"(?<=[.!?])\s+", sc["narration"].strip())) if x]
    drop, swap = set(), {}
    for b, text in (replace or {}).items():
        bw = _words(b)
        if not bw or not text.strip():
            continue
        score = lambda t: sum(_weight(w) for w in bw & _words(t[2])) / sum(_weight(w) for w in bw)
        best = max(sents, key=score, default=None)
        if best and score(best) >= 0.3:
            swap[(best[0], best[1])] = text.strip()
    for b in bad:
        bw = _words(b)
        if not bw:
            continue
        score = lambda t: sum(_weight(w) for w in bw & _words(t[2])) / sum(_weight(w) for w in bw)
        best = max(sents, key=score, default=None)
        if best and score(best) >= 0.3:
            drop.add((best[0], best[1]))
    drop -= set(swap)
    if not drop and not swap:
        return script, 0
    for i, sc in enumerate(draft["scenes"]):
        sc["narration"] = " ".join(swap.get((si, j), x) for (si, j, x) in sents
                                   if si == i and (si, j) not in drop).strip()
    draft["scenes"] = [sc for sc in draft["scenes"] if sc["narration"]]
    for k, sc in enumerate(draft["scenes"], 1):
        sc["scene"] = k
    if draft["scenes"]:
        draft["hook"] = draft["scenes"][0]["narration"]
    gone = [x for (si, j, x) in sents if (si, j) in drop]
    draft["claims"] = [c for c in draft.get("claims", []) if not any(
        len(_words(c.get("text", "")) & _words(g)) >= 0.6 * max(1, len(_words(c.get("text", "")))) for g in gone)]
    return draft, len(drop) + len(swap)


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
                        # every topic was rejected BEFORE any picture or render (no Actions minutes spent on a video
                        # that could not be published); the slot is tried again at a later start if attempts remain
                        self.state["rejected"] = str(exc)[:500]
                        self.save()
                        L.warning(f"[{self.pid}] rejected before rendering: {str(exc)[:200]}")
                        return {"production_id": self.pid, "status": "rejected", "reason": str(exc)[:300]}
            return {"production_id": self.pid, "status": self.d.get("final_status"), "dir": str(self.dir),
                    "youtube": self.d.get("youtube", {}).get("studio") or self.d.get("youtube", {}).get("status")}
        except Postponed as exc:
            self.state["postponed"] = str(exc)
            self.save()
            L.warning(f"[{self.pid}] postponed: {exc}")
            return {"production_id": self.pid, "status": "postponed", "reason": str(exc)[:300]}
        except Exception as exc:
            self.state["error"] = f"{exc.__class__.__name__}: {exc}"
            self.state["traceback"] = traceback.format_exc()[-4000:]
            self.save()
            L.error(f"[{self.pid}] failed: {exc}\n{traceback.format_exc()[-1500:]}")
            self._deliver_failure()
            raise
        finally:
            self.db.close()

    def stage_plan(self):
        plan = planner.plan_next_video(self.db, self.cfg, self.strategy)
        ch = self.s.channel
        plan["narration_voice"] = plan.get("narration_voice") if ":" in str(plan.get("narration_voice")) else ch["voice"]["primary"]
        plan["narration_target_wpm"] = plan.get("narration_target_wpm") or ch["voice"]["target_wpm"]
        lo, hi = ch["production"]["duration_range"]
        learned = plan.get("target_duration_range") or [lo, hi]
        plan["target_duration_range"] = [max(lo, min(learned[0], hi - 8)), min(hi, max(learned[1], lo + 8))]
        if ":" not in str(plan.get("narration_voice")) or str(plan.get("narration_voice")).startswith("kokoro") and \
                not (plan.get("experiment") or {}).get("variable") == "narration_voice":
            plan["narration_voice"] = ch["voice"]["primary"]
        for k, v in self.steer.items():
            if v:
                plan[k] = v
        self.mark("plan", plan=plan)

    def stage_topic(self):
        if self.d["plan"].get("storytelling_format") == "build_chain" and not self.steer.get("topic"):
            from . import build_format
            return self.mark("topic", topic=build_format.select_topic(self.llm, self.history))
        if self.steer.get("topic"):
            topic = {"topic": self.steer["topic"], "angle": self.steer.get("angle", ""), "pillar": self.d["plan"]["content_pillar"],
                     "search_queries": self.steer.get("search_queries") or [self.steer["topic"]],
                     "key_study": self.steer.get("key_study"), "story_format": self.d["plan"].get("storytelling_format"),
                     "sensitivity": "none", "steered": not self.steer.get("priority")}  # a priority topic may fall back
        else:
            topic = topic_selector.select(self.llm, self.history, self.strategy, self.d["plan"])
        self.mark("topic", topic=topic)

    def stage_research(self):
        t = self.d["topic"]
        queries = (t.get("search_queries") or [t["topic"]])[:3]
        if t.get("story_format") == "build_chain":  # engineering/history: Wikipedia, fetched directly
            from . import build_format
            found = build_format.sources_for(t)
        else:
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
        from . import market_research
        plan["market_guidance"] = market_research.guidance()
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
            final = rnd == self.s.channel["production"]["max_script_revisions"] - 1
            script = scriptwriter.revise(self.llm, script, fact.fixes + ed["fixes"], sources, plan, final=final)
            script.update(keep)
        if fact.verdict == "rewrite":
            before = script
            script, fact = self._cut_unverified(script, fact, sources, topic)
            if script is not before and fact.verdict == "pass":
                script, fact = self._smooth_after_cut(script, fact, sources, topic, plan)
        if fact.verdict != "pass":
            for c in fact.checks:
                if c.status != "supported":
                    L.warning(f"[{self.pid}] final claim {c.status}: {c.claim[:160]} | {'; '.join(c.problems)[:240]}")
        if script.get("story_format") != "build_chain":  # a build chain is already one short sentence per scene
            script = scriptwriter.split_long_scenes(script)
        script.pop("_similarity", None)
        self.mark("script", script=script, fact=fact.to_dict(), editorial=ed, script_attempts=attempts,
                  sources=[s.to_dict() for s in sources])
        if fact.verdict == "reject":
            for c in fact.checks:
                L.warning(f"[{self.pid}] claim {c.status}: {c.claim[:140]} | {'; '.join(c.problems)[:300]}")
            L.warning(f"[{self.pid}] sources: {[(x.short_cite, x.title[:60]) for x in sources[:8]]}")
            raise TopicRejected(f"fact-check rejected the topic: {fact.notes}")

    def _cut_unverified(self, script, fact, sources, topic, rounds: int = 3):
        """Last resort after the revision rounds: delete the sentences that carry claims we could not verify, then
        re-check; repeated (the checker re-reads the shorter script and can flag another sentence). Never below 5
        scenes. Honest and shorter beats fluent and unverified."""
        for rnd in range(rounds):
            # round 1 may use the checker's evidence-based safer wording; later rounds only delete
            ok = ("needs_hedging", "contested_needs_caveat") + (("unsupported",) if rnd == 0 else ())
            soften = {c.claim: c.suggestion for c in fact.checks
                      if c.status in ok and getattr(c, "suggestion", "") and not c.suggestion.startswith("Keep only")}
            cut = [c.claim for c in fact.checks if c.claim not in soften and c.status in
                   ("unsupported", "unverifiable", "needs_hedging", "contested_needs_caveat")]
            draft, removed = cut_sentences(script, cut, soften)
            if not removed or len(draft["scenes"]) < 5:
                return script, fact
            draft["word_count"] = scriptwriter.word_count(draft)
            again = fact_checker.check_script(draft, sources, self.llm, topic["topic"])
            L.info(f"[{self.pid}] removed or softened {removed} unverified sentence(s); fact-check now {again.verdict}")
            if again.verdict == "reject":
                return script, fact
            script, fact = draft, again
            if fact.verdict == "pass":
                break
        return script, fact

    def _smooth_after_cut(self, script, fact, sources, topic, plan):
        """Cutting unverified sentences can leave gaps and an abrupt ending. One constrained rewrite: fix transitions,
        plain words instead of jargon, and a closing line that turns it back to the viewer, with NO new facts.
        Kept only if the fact-check still passes; otherwise the cut version stands."""
        fixes = ["Sentences were removed because they could not be verified. Smooth the transitions so it flows.",
                 "Replace technical jargon with plain words a curious 14-year-old understands (keep any term the "
                 "video is about, but explain it in the same sentence).",
                 "If the video ends abruptly, add ONE closing line that turns it back to the viewer (what they will "
                 "notice next time), stating no new fact.",
                 "Do NOT add any new factual claim, number, study, name or date. Keep every verified sentence's meaning."]
        try:
            new = scriptwriter.revise(self.llm, script, fixes, sources, plan)
            new.update({k: script[k] for k in ("production_id", "topic", "angle", "pillar", "sensitivity") if k in script})
            again = fact_checker.check_script(new, sources, self.llm, topic["topic"])
        except Exception as exc:
            L.info(f"[{self.pid}] smoothing skipped ({str(exc)[:100]})")
            return script, fact
        if again.verdict == "pass":
            L.info(f"[{self.pid}] smoothed the script after cuts ({script.get('word_count')} -> {new.get('word_count')} words)")
            return new, again
        L.info(f"[{self.pid}] smoothing added unverifiable wording ({again.verdict}); keeping the cut version")
        return script, fact

    def stage_storyboard(self):
        board = storyboard.build(self.llm, self.d["script"], self.d["fact"], self.strategy["preferences"])
        if self.d["script"].get("story_format") == "build_chain":
            from . import build_format
            board = build_format.style_board(board, {**self.d["script"], "subject": self.d["topic"].get("subject")})
        self.mark("storyboard", storyboard=board)

    def stage_assets(self):
        """v2: an original AI illustration for every illustration scene (in parallel, one consistent art direction);
        licensed stock only where the storyboard asked for real footage; graphics for verified numbers."""
        board = self.d["storyboard"]
        used, assets = set(), []
        recent = [v.get("accent") for v in self.history["videos"][-3:] if v.get("accent")]
        look = B.look_for(self.pid, self.d["plan"].get("subtitle_style", "phrase_based"), recent)
        seed = illustrator.video_seed(self.pid)
        ill_scenes = [sc for sc in board["scenes"] if sc["visual_type"] == "illustration"]
        results = illustrator.illustrate_all([sc["image_prompt"] for sc in ill_scenes], board.get("art_direction", ""),
                                             seed, self.dir / "illustrations")
        for sc, (path, provider) in zip(ill_scenes, results):
            if path is None:
                L.warning(f"[{self.pid}] scene {sc['scene']}: illustration failed ({provider}); trying footage")
                sc["visual_type"], sc["fallback_reason"] = "stock", f"illustration failed: {provider}"
                fq = sc.get("fallback_query") or " ".join((sc.get("visual_description") or sc["narration"]).split()[:3])
                sc["search_queries"] = [fq] + [" ".join(fq.split()[:2])]
                continue
            sc["image_path"] = str(path)
            assets.append(AM.Asset(asset_id=f"ai:{self.pid}:scene{sc['scene']}", asset_type="image", source="original",
                                   name=f"AI illustration scene {sc['scene']} (FLUX.1-schnell via {provider})",
                                   license="original", creator="The Hidden Mind (AI-generated illustration)",
                                   retrieval_date=datetime.now(timezone.utc).date().isoformat(), intended_scene=sc["scene"],
                                   file=str(path), is_original_generated=True,
                                   selection_notes=[f"prompt: {sc['image_prompt'][:300]}", "stylised, not photorealistic"]))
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
                sc["visual_type"], sc["template"] = "graphic", "text_reveal"  # never filler footage
                sc["spec"] = {"text": sc["narration"].split(".")[0][:110] + ".", "underline": True}
                sc["fallback_reason"] = (sc.get("fallback_reason", "") + "; no sufficiently relevant licensed footage").strip("; ")
            if sc["visual_type"] == "graphic":
                assets.append(AM.original(f"original:{self.pid}:scene{sc['scene']}", "animation",
                                          f"motion graphic '{sc.get('template')}' scene {sc['scene']}", sc["scene"]))
        assets.append(AM.original(f"original:{self.pid}:score", "music", "procedural score"))
        assets.append(AM.original(f"original:{self.pid}:sfx", "sfx", "synthesized sound design"))
        n_ill = sum(1 for sc in board["scenes"] if sc["visual_type"] == "illustration")
        L.info(f"[{self.pid}] visuals: {n_ill} illustrations, "
               f"{sum(1 for sc in board['scenes'] if sc['visual_type'] == 'stock')} stock, "
               f"{sum(1 for sc in board['scenes'] if sc['visual_type'] == 'graphic')} graphics")
        self.mark("assets", storyboard=board, assets=[asdict(a) for a in assets], look=asdict(look))

    def stage_narration(self):
        plan = self.d["plan"]
        nar, timing = voice.narrate(self.d["storyboard"]["scenes"], self.dir / "audio", self.s.models_dir,
                                    plan.get("narration_voice") or voice.DEFAULT_VOICE, plan.get("narration_target_wpm", 160),
                                    self.s.channel["voice"]["fallback"], plan.get("pause_style", "natural"))
        self.mark("narration", narration=nar.to_json(), timing=timing)

    def stage_audio(self):
        nar, board, timing = self.d["narration"], self.d["storyboard"], self.d["timing"]
        events = [{"kind": "hit", "at": 0.0, "gain": 0.9}]
        for i, (sc, tm) in enumerate(zip(board["scenes"], timing)):
            if i > 0:  # a whoosh on every cut carries the transition
                events.append({"kind": "whoosh", "at": max(0.0, tm["start"] - 0.22), "gain": 0.75})
            if sc.get("visual_type") == "graphic" or sc.get("sfx") == "tick":
                events.append({"kind": "tick", "at": tm["start"] + 0.35, "gain": 0.7})
            elif sc.get("sfx") == "hit" and i > 0:
                events.append({"kind": "hit", "at": tm["start"], "gain": 0.6})
        exp = self.d["plan"].get("experiment") or {}
        style = self.d["plan"].get("music_style") if exp.get("variable") == "music_style" else "tension_pulse"
        mood = board.get("music_mood", "curious")
        res = AP.produce_audio(Path(nar["path"]), nar["duration"], style, int(self.d["look"]["seed"]), mood, events,
                               self.dir / "audio")
        res["music_style"] = style
        self.mark("audio", audio={k: (str(v) if isinstance(v, Path) else v) for k, v in res.items()})

    def stage_render(self):
        """Each scene is rendered at an exact frame count taken from the narration timing, then joined with hard
        cuts. The joined video is verified to match the audio before captions are burned in."""
        look = B.Look(**self.d["look"])
        board, timing, nar = self.d["storyboard"], self.d["timing"], self.d["narration"]
        assets = {a["asset_id"]: a for a in self.d["assets"]}
        fps = B.FPS
        total_frames = int(round(nar["duration"] * fps))
        bounds = [0] + [int(round(tm["start"] * fps)) for tm in timing[1:]] + [total_frames]
        words_all = [(w[0], w[1], w[2]) for s_ in nar["sentences"] for w in s_["words"]]
        work = self.dir / "scenes"
        work.mkdir(exist_ok=True)
        clips = []
        for i, sc in enumerate(board["scenes"]):
            nfr = max(1, bounds[i + 1] - bounds[i])
            dur, t0 = nfr / fps, bounds[i] / fps
            rel = [(w, a - t0, b - t0) for w, a, b in words_all if t0 <= a < t0 + dur]
            out = work / f"scene_{i + 1:02d}.mp4"
            vt = sc["visual_type"]
            if vt == "illustration":
                scene_render.render_image_scene(Path(sc["image_path"]), dur, rel, out, i, look, sc.get("callout", ""),
                                                sc.get("camera") if sc.get("camera") in scene_render.MOVES else None)
            elif vt == "graphic":
                raw = work / f"raw_{i + 1:02d}.mp4"
                motion_graphics.render_graphic(sc.get("template", "text_reveal"), sc.get("spec", {}), dur, look, raw)
                scene_render.exact_length(raw, dur, out)
            else:
                a = assets[sc["asset_id"]]
                raw = work / f"raw_{i + 1:02d}.mp4"
                if a["asset_type"] == "image":
                    video_editor.render_still(Path(a["file"]), dur + 0.5, look, work, raw, sc.get("callout") or None)
                else:
                    video_editor.render_stock(Path(a["file"]), dur + 0.5, sc.get("camera", "push_in"), look, work, raw,
                                              0.0, sc.get("callout") or None)
                scene_render.exact_length(raw, dur, out)
            clips.append(out)
            sc["duration"], sc["rendered"] = round(dur, 3), True
        joined = scene_render.concat(clips, self.dir / "joined.mp4")
        vdur = float(video_editor.probe(joined)["format"]["duration"])
        if abs(vdur - nar["duration"]) > 0.25:
            raise RuntimeError(f"joined video is {vdur:.2f}s but narration is {nar['duration']:.2f}s")
        keys = {k for sc in board["scenes"] for k in sc.get("subtitle_emphasis", [])}
        ass = subtitles.write_ass(self.dir / "subtitles.ass", words_all, look, keys)
        srt = subtitles.write_srt(self.dir / "captions.srt", words_all)
        name = f"{self.pid}_{slug(self.d['script'].get('working_title') or self.d['topic']['topic'])}.mp4"
        final = video_editor.finalize(joined, Path(self.d["audio"]["final"]), ass, nar["duration"], self.dir / name)
        thumb = self.dir / f"{self.pid}_thumbnail.jpg"
        video_editor._run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "1.2", "-i", str(final),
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
        pc = self.d.get("picture_check")
        if pc:  # every picture shows what is being said (explainer3d's vision check)
            checks.append(QC.Check("visual", "picture_match", bool(pc.get("passed")),
                                   f"{pc.get('checked')} pictures checked, {pc.get('redrawn')} redrawn; "
                                   f"scenes without a matching picture: {pc.get('mismatched_scenes') or 'none'}", 2))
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

    def stage_upload(self):
        """Owner-approved: upload the finished Short. With publish_mode "scheduled_public" (owner, 2026-11-20) a Short
        that passed every check, script quality included, is scheduled to go public at the channel's next free
        publishing time; anything else is uploaded private for review in YouTube Studio."""
        from . import youtube_upload as YU
        if not self.s.channel.get("upload_private", True):
            return self.mark("upload", youtube={"status": "off (channel.json upload_private=false)"})
        key = self.s.channel.get("upload_secret", YU.DEFAULT_SECRET)
        if not YU.available(key):
            return self.mark("upload", youtube={"status": f"skipped: {key} not configured"})
        ok, why = YU.should_upload(self.d["qc"], self.d["monetization"])
        if not ok:
            L.warning(f"[{self.pid}] not uploaded to YouTube: {why} (the video is in Drive)")
            return self.mark("upload", youtube={"status": f"not uploaded: {why}"})
        policy = self.s.channel.get("disclosure_policy", {}).get("synthetic_narrator_voice", "undecided")
        synthetic = bool(self.d["metadata"].get("altered_content_disclosure")) or str(policy).lower() not in ("no", "not_required", "false")
        publish_at, why_private = None, ""
        if self.s.channel.get("publish_mode") == "scheduled_public":
            gate = next((c for c in self.d["qc"].get("checks", []) if c["name"] == "editorial_gate"), None)
            pic = next((c for c in self.d["qc"].get("checks", []) if c["name"] == "picture_match"), None)
            if gate and not gate["passed"]:
                why_private = f"kept private for your review: script quality ({gate['detail'][:120]})"
            elif pic and not pic["passed"]:
                why_private = f"kept private for your review: pictures ({pic['detail'][:120]})"
            else:
                publish_at = YU.next_publish_time(self.s.channel, key)
        try:
            rec = YU.upload_private(Path(self.d["package"]["video"]), self.d["metadata"], synthetic, self.pid, key,
                                    publish_at=publish_at)
            status = "scheduled_public" if rec.get("publish_at") else "uploaded_private"
            if why_private:
                L.warning(f"[{self.pid}] {why_private}")
            self.mark("upload", youtube={"status": status, "note": why_private, **rec})
        except Exception as exc:  # never lose the production over an upload problem: it is already in Drive
            L.error(f"[{self.pid}] YouTube private upload failed: {str(exc)[:300]}")
            self.mark("upload", youtube={"status": f"failed: {str(exc)[:300]}"})

    def stage_record(self):
        if self.d["plan"].get("localized_from"):  # a translation is not a new topic: history stays with the original
            return self.mark("record")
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


PRIORITY = ROOT / "data" / "priority_topics.json"


def take_priority_topic(group: str | None) -> dict | None:
    """Owner-approved topics go first: the next run in their area makes one and removes it from the list."""
    try:
        queue = json.loads(PRIORITY.read_text(encoding="utf-8")) if PRIORITY.exists() else []
    except Exception:
        return None
    for i, item in enumerate(queue):
        if not group or item.get("group") in (None, group):
            PRIORITY.write_text(json.dumps(queue[:i] + queue[i + 1:], indent=1, ensure_ascii=False), encoding="utf-8")
            return item
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=None)
    ap.add_argument("--resume")
    ap.add_argument("--pillar")
    ap.add_argument("--group", choices=["psychology", "body", "science", "build"], help="pick the pillar from this area")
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
    if a.group and not a.pillar and s.channel.get("format") != "stickman_comedy":
        import random
        from .topic_selector import GROUPS
        w = {}
        try:
            w = json.loads((ROOT / "data" / "strategy.json").read_text(encoding="utf-8"))["preferences"]["content_pillars"]["weights"]
        except Exception:
            pass
        opts = GROUPS[a.group]
        a.pillar = random.choices(opts, weights=[max(w.get(p, 0.01), 0.01) for p in opts])[0]
        L.info(f"area '{a.group}': chose pillar {a.pillar}")
    steer = {"content_pillar": a.pillar, "storytelling_format": a.storytelling_format, "hook_type": a.hook, "topic": a.topic}
    if a.group == "build":  # owner, 2026-11-22: "build it step by step" explainers
        from . import build_format
        steer.update(content_pillar=build_format.PILLAR, storytelling_format=build_format.FORMAT,
                     target_duration_range=build_format.DURATION)
    if not a.topic and not a.resume and s.channel.get("format") != "stickman_comedy":
        pick = take_priority_topic(a.group)
        if pick:
            L.info(f"priority topic (owner-approved): {pick['topic']}")
            steer.update(topic=pick["topic"], angle=pick.get("angle", ""), search_queries=pick.get("search_queries"),
                         key_study=pick.get("key_study"), content_pillar=pick.get("pillar") or a.pillar, priority=True)
    results, rc = [], 0
    ids = [a.resume] if a.resume else []
    cls, suffix = Production, ""
    if s.channel.get("format") == "stickman_comedy":  # the Hindi channel: its own niche and production line
        from .comedy import ComedyProduction as cls
        suffix = "-HI"
        steer["content_pillar"] = None if a.group else steer["content_pillar"]
    elif (a.group and a.group in (s.channel.get("story_format") or {}).get("slots", [])) or (
            (s.channel.get("story_format") or {}).get("format") == "explainer3d" and not a.group
            and not a.storytelling_format):
        # the English channel is 3D-only (owner 2026-12-10): a manual run without an area must not fall back to
        # the old stock-footage format
        if (s.channel.get("story_format") or {}).get("format") == "explainer3d":
            # owner, 2026-12-10: the English channel drops stick figures for 3D explainers (pipeline/explainer3d.py)
            from .explainer3d import Explainer3DProduction as cls
            L.info(f"area '{a.group}': 3D explainer format")
        else:  # the stick-figure curiosity story that works on the Hindi channel
            from .comedy import ComedyProduction as cls
            L.info(f"area '{a.group}': stick-figure story format")
        steer["content_pillar"] = None
    for i in range(count if not a.resume else 1):
        pid = ids[0] if ids else new_production_id(s.work_dir) + suffix
        (s.work_dir / pid).mkdir(parents=True, exist_ok=True)
        try:
            results.append(cls(pid, s, llm, steer).run())
        except Exception as exc:
            results.append({"production_id": pid, "status": "failed", "error": str(exc)[:300]})
            rc = 1
        time.sleep(2)
    print(json.dumps(results, indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
