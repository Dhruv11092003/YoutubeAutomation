"""Offline tests for the Kaggle content factory and the daily publisher (no GPU, no network)."""
import argparse
from contextlib import redirect_stdout
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import yaml

os.environ["FACTORY_OFFLINE"] = "1"

from kaggle_pipeline import (captions, image_gen, checkpoint, config, drive_sync, llm_router as llm, manifest as mf,  # noqa: E402
                             oauth, retention_guard as rg, runner, schemas, script_engine as se, secret_store,
                             study_planner, tts_engine, visual_router as vr)

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "kaggle_pipeline" / "fixtures"
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))



def blender_template(channel):
    """A channel config on the older 3D-prop template (keyframe_source: blender_still)."""
    ch = json.loads(json.dumps(channel))
    ch["visuals"]["keyframe_source"] = "blender_still"
    return ch

def fixture(name, channel, kind="short"):
    raw = json.loads((FIX / f"{name}.json").read_text(encoding="utf-8"))
    extra = {"topic": raw.get("topic", "")} if "beats" in raw else {"track": "system_design", "topic_id": "sd_rate_limiter"}
    return se.normalise(raw, channel, f"t-{channel['name']}-{kind}", kind, **extra)


class TestConfigAndSchedule(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()

    def test_configs_are_valid(self):
        self.assertEqual(runner.validate_configs(), [])

    def test_publish_times_use_channel_timezones(self):
        en = mf.plan_slots(self.ch["english"], "2027-W02")
        hi = mf.plan_slots(self.ch["hindi"], "2027-W02")
        st = mf.plan_slots(self.ch["study"], "2027-W02")
        self.assertEqual(len(en), 14)   # 2 a day
        self.assertEqual(len(hi), 14)
        self.assertEqual([mf.iso(s["publish_at"]) for s in en[:2]],
                         ["2027-01-11T16:00:00-05:00", "2027-01-11T20:00:00-05:00"])
        self.assertEqual([mf.iso(s["publish_at"]) for s in hi[:2]],
                         ["2027-01-11T13:00:00+05:30", "2027-01-11T20:00:00+05:30"])
        self.assertEqual([s["kind"] for s in st].count("long"), 1)
        self.assertEqual([s["kind"] for s in st].count("short"), 4)
        long_slot = next(s for s in st if s["kind"] == "long")
        self.assertEqual(mf.iso(long_slot["publish_at"]), "2027-01-11T12:00:00-05:00")  # before its 4 Shorts
        dst = mf.plan_slots(self.ch["english"], "2027-W11")  # US daylight time from 14 March 2027
        self.assertTrue(mf.iso(dst[0]["publish_at"]).endswith("-04:00"))
        self.assertEqual(len({s["id"] for s in en + hi + st}), 33)

    def test_target_week_is_the_next_monday(self):
        sat = datetime(2026, 12, 26, 2, 17, tzinfo=timezone.utc)
        sun = datetime(2026, 12, 27, 2, 17, tzinfo=timezone.utc)
        mon = datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)
        self.assertEqual(mf.target_week(sat), "2026-W53")
        self.assertEqual(mf.target_week(sun), "2026-W53")
        self.assertEqual(mf.target_week(mon), "2027-W01")

    def test_study_curriculum_is_a_12_week_rotation(self):
        # the archived System Design rotation (the channel moved to real objects in 2027-W02) stays valid
        cur = yaml.safe_load((config.repo_root() / "config" / "study_curriculum.yaml").read_text(encoding="utf-8"))
        self.assertEqual(study_planner.validate(cur), [])
        weeks = [f"2026-W53"] + [f"2027-W{n:02d}" for n in range(1, 12)]
        plans = [study_planner.week_plan(cur, w) for w in weeks]
        tracks = [p["track"] for p in plans]
        self.assertEqual(tracks, ["system_design"] * 3 + ["ml_foundations"] * 3 + ["dsa"] * 3 + ["ai_engineering"] * 3)
        self.assertEqual(plans[0]["id"], "sd_rate_limiter")
        for p in plans:
            self.assertEqual(len(p["shorts"]), 4)
            self.assertTrue(all(s["cta"] for s in p["shorts"]))
            self.assertEqual(set(p["long_form"]), set(study_planner.BLUEPRINT_FIELDS))
        again = study_planner.week_plan(cur, "2027-W12")   # week 13 starts cycle 2, not a repeat id
        self.assertEqual((again["week"], again["cycle"], again["id"]), (1, 2, "sd_rate_limiter_c2"))
        broken = json.loads(json.dumps(cur))
        broken["weeks"][3]["shorts"].pop()
        broken["weeks"][5]["long_form"]["bottleneck"] = ""
        errs = study_planner.validate(broken)
        self.assertTrue(any("exactly 4" in e for e in errs) and any("bottleneck" in e for e in errs))


def manim_study() -> dict:
    """The Study channel as it was before 2027-W02 (System Design on Manim), for the archived fixtures."""
    ch = json.loads(json.dumps(config.load_channel("study")))
    ch["renderer"] = "manim"
    ch["script"]["flow"] = ["problem", "naive", "breaks", "intuition", "solution", "tradeoffs", "takeaway"]
    ch["video"]["long"].update(min_seconds=480, max_seconds=720, fps=30)
    ch["video"]["short"]["fps"] = 30
    return ch


class TestScripts(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()
        self.ch["study_manim"] = manim_study()

    def test_fixtures_pass_schema_score_and_length(self):
        cases = [("english_short", "english", "short"), ("hindi_short", "hindi", "short"),
                 ("study_objects_long", "study", "long"), ("study_objects_short", "study", "short"),
                 ("study_rate_limiter_long", "study_manim", "long"), ("study_rate_limiter_short", "study_manim", "short")]
        for name, chan, kind in cases:
            with self.subTest(name=name):
                ch = self.ch[chan]
                s = fixture(name, ch, kind)
                self.assertEqual(se.validate_script(s), [])
                score, notes = se.score_retention(s, ch)
                self.assertGreaterEqual(score, 7.0, notes)
                spec = config.video_spec(ch, kind)
                est = rg.estimate_seconds(s, ch)
                self.assertTrue(spec["min_seconds"] <= est <= spec["max_seconds"], (name, est))
                self.assertEqual(rg.check_script(s, ch, config.load_factory()).errors, [], name)

    def test_schema_catches_bad_scripts_and_normalise_repairs_visuals(self):
        ch = self.ch["english"]
        s = fixture("english_short", ch)
        bad = json.loads(json.dumps(s))
        bad["beats"][0]["role"] = "intro"
        self.assertTrue(any("role" in e for e in se.validate_script(bad)))
        raw = json.loads((FIX / "english_short.json").read_text(encoding="utf-8"))
        raw["beats"][1]["visual"]["hero"] = "dragon"
        fixed = se.normalise(raw, ch, "x", "short", topic="t")
        self.assertEqual(fixed["beats"][1]["visual"]["hero"], "orb")
        hi = se.normalise(json.loads((FIX / "english_short.json").read_text(encoding="utf-8")), self.ch["hindi"], "y", "short")
        self.assertNotIn("label", hi["beats"][0]["visual"])  # Blender cannot shape Devanagari labels

    def test_retention_flags_greetings_and_slow_hooks(self):
        ch = self.ch["english"]
        s = fixture("english_short", ch)
        good, _ = se.score_retention(s, ch)
        s["beats"][0]["text"] = "Hey guys, welcome back to the channel, today we are going to talk about ice"
        worse, notes = se.score_retention(s, ch)
        self.assertLess(worse, good)
        self.assertTrue(any("greeting" in n for n in notes))
        self.assertTrue(any("Hook takes" in n for n in notes))

    def test_study_references_must_exist(self):
        ch = self.ch["study_manim"]
        s = fixture("study_rate_limiter_short", ch)
        s["segments"][0]["visual"]["edges"].append({"from": "api", "to": "ghost"})
        self.assertTrue(any("ghost" in e for e in se.validate_script(s)))

    def test_banned_topics_are_rejected(self):
        ch = self.ch["english"]
        s = fixture("english_short", ch)
        s["beats"][3]["text"] = "Here is a stock tip that will double your money."
        self.assertIn("stock tip", se.check_safety(s, config.load_factory()["quality"]["banned_topics"]))

    def test_generate_revises_until_good(self):
        ch = self.ch["english"]
        good = json.loads((FIX / "english_short.json").read_text(encoding="utf-8"))
        weak = json.loads(json.dumps(good))
        weak["beats"] = weak["beats"][:3]  # too short, no payoff: schema + retention notes

        class FakeLLM:
            def __init__(self):
                self.calls = []

            def json(self, system, prompt, temperature=None):
                self.calls.append(prompt[:40])
                if "fact-check" in system or "fact-checker" in system:
                    return {"verdict": "pass", "issues": []}
                return weak if len(self.calls) == 1 else good

        fake = FakeLLM()
        out = se.generate(fake, ch, config.load_factory(), item_id="w-en-1", kind="short", topic="ice", log=lambda *_: None)
        self.assertEqual(out["id"], "w-en-1")
        self.assertGreaterEqual(len(fake.calls), 3)  # draft, revise, fact-check

    def test_fact_check_needs_a_clear_pass(self):
        """An empty/malformed fact-check reply, or issues without the word 'fix', must not wave a script through."""
        ch = self.ch["english"]
        good = json.loads((FIX / "english_short.json").read_text(encoding="utf-8"))
        for reply in ({}, {"verdict": "ok"}, {"issues": [{"quote": "q", "problem": "wrong", "fix": "f"}]}):
            class FakeLLM:
                def json(self, system, prompt, temperature=None):
                    return reply if "fact-checker" in system else good
            with self.assertRaises(se.ScriptRejected, msg=reply):
                se.generate(FakeLLM(), ch, config.load_factory(), item_id="w-en-1", kind="short", topic="ice",
                            log=lambda *_: None)

    def test_gemini_skips_models_it_is_not_served_and_reports_every_error(self):
        g = llm.Gemini.__new__(llm.Gemini)
        g.key, g.models, g.down = "k", ["m-gone", "m-busy", "m-ok"], ""

        class R:
            def __init__(self, code, body=None):
                self.status_code, self._b = code, body or {}

            def json(self):
                return self._b
        ok = R(200, {"candidates": [{"content": {"parts": [{"text": '{"a": 1}'}]}}]})
        replies = {"m-gone": R(404), "m-busy": R(429), "m-ok": ok}
        with mock.patch.object(llm.requests, "post", side_effect=lambda url, **kw: replies[url.split("/")[-1].split(":")[0]]):
            self.assertEqual(g.complete("s", "p", 0.5), '{"a": 1}')
            self.assertEqual(g.models, ["m-busy", "m-ok"])
            replies["m-ok"] = R(429)
            with self.assertRaises(llm.LLMUnavailable) as e:
                g.complete("s", "p", 0.5)
        self.assertIn("m-busy: HTTP 429", str(e.exception))

    def test_extract_json_tolerates_fences_and_prose(self):
        self.assertEqual(llm.extract_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(llm.extract_json('Sure! Here it is: {"a": {"b": "}"}} hope it helps'), {"a": {"b": "}"}})

    def test_gpt_oss_is_never_used_for_scripts(self):
        names = ["openai/gpt-oss-120b", "qwen/qwen3-32b", "minimax-m2.7"]
        ranked = llm.rank_models(names, ["gpt-oss", "minimax-m2", "qwen3-32b"], ["gpt-oss"])
        self.assertEqual(ranked, ["minimax-m2.7", "qwen/qwen3-32b"])
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "CEREBRAS_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
                      "NVIDIA_API_KEY"):
                os.environ.pop(k, None)
            with self.assertRaises(llm.LLMUnavailable):
                llm.Waterfall(config.load_factory()["llm"])


class TestAudioAndCaptions(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()
        self.fac = config.load_factory()

    def test_non_commercial_tts_is_refused(self):
        bad = {**self.ch["hindi"], "voice": {"engine": "xtts_v2"}}
        with self.assertRaises(ValueError):
            tts_engine.make_engine(bad, Path(tempfile.mkdtemp()))
        self.assertFalse(any(x in json.dumps(self.ch).lower() for x in ("xtts", "mms-tts", "facebook/mms")))

    def test_placeholder_narration_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = fixture("hindi_short", self.ch["hindi"])
            t = tts_engine.synthesize(s, self.ch["hindi"], self.fac, Path(tmp), dry_run=True)
            self.assertEqual(len(t["segments"]), len(s["beats"]))
            starts = [seg["start"] for seg in t["segments"]]
            self.assertEqual(starts, sorted(starts))
            self.assertTrue(28 <= t["duration"] <= 42, t["duration"])
            self.assertEqual(len(t["words"]), len(se.words(se.script_text(s))))
            self.assertAlmostEqual(t["duration"], tts_engine.audio_utils.duration(Path(tmp) / "narration.wav"), places=2)

    def test_word_mapping_follows_recognised_speech(self):
        spoken = [{"word": "Ice", "start": 1.0, "end": 1.3}, {"word": "should", "start": 1.35, "end": 1.7},
                  {"word": "sink.", "start": 1.75, "end": 2.4}]
        words = tts_engine.map_words("Ice should sink.", 0.9, 2.5, spoken, 0)
        self.assertEqual([w["word"] for w in words], ["Ice", "should", "sink."])
        self.assertAlmostEqual(words[0]["start"], 1.0, places=2)
        self.assertTrue(all(a["start"] <= b["start"] for a, b in zip(words, words[1:])))
        prop = tts_engine.map_words("पानी गिलास में", 3.0, 4.0, [], 1)
        self.assertTrue(3.0 <= prop[0]["start"] < prop[-1]["end"] <= 4.0)

    def test_captions_keep_devanagari_shapeable(self):
        words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.35, "segment": 0}
                 for i, w in enumerate("पानी गिलास में {test}".split())]
        ass = captions.build_ass(words, self.ch["hindi"]["captions"], 1080, 1920, "short")
        style = next(line for line in ass.splitlines() if line.startswith("Style: Cap"))
        self.assertEqual(style.split(",")[13], "0")  # letter spacing 0, or libass detaches matras
        self.assertIn("Noto Sans Devanagari", style)
        self.assertIn(r"\c&H36D7FF&", ass)
        self.assertNotIn("{test}", ass)
        en = captions.build_ass([{"word": "ice", "start": 0, "end": 0.5, "segment": 0}], self.ch["english"]["captions"],
                                1080, 1920)
        self.assertIn("ICE", en)

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_compose_small_preview(self):
        from kaggle_pipeline import compositor
        ch = self.ch["english"]
        s = fixture("english_short", ch)
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            t = tts_engine.synthesize(s, ch, self.fac, tmp / "tts", dry_run=True)
            spec = {**config.video_spec(ch, "short"), "width": 180, "height": 320}
            vis = compositor.placeholder_visual(tmp / "v.mp4", spec, t["duration"])
            out = compositor.compose(s, t, ch, self.fac, vis, tmp / "tts" / "narration.wav", tmp / "c", tmp / "o.mp4",
                                     spec=spec, kind="short", offline=True, crf=35, preset="ultrafast",
                                     caption_res=(1080, 1920))
            self.assertEqual(compositor.check_output(out, spec), [])


def png_bytes(w=512, h=896, color=(200, 80, 40)):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def own_channels_response():
    """A /channels?mine=true answer listing every configured channel id (each test token is 'its' channel)."""
    resp = mock.Mock(status_code=200)
    ids = [(c.get("youtube") or {}).get("channel_id") for c in config.load_channels().values()]
    resp.json.return_value = {"items": [{"id": i} for i in ids if i]}
    return resp


class FakeHTTP:
    """requests stand-in: replies are popped per host."""
    def __init__(self, replies):
        self.replies, self.calls = replies, []

    def _reply(self, method, url, **kw):
        self.calls.append((method, url, kw))
        host = url.split("/")[2]
        status, ctype, body = self.replies[host].pop(0)
        r = mock.Mock(status_code=status, headers={"Content-Type": ctype}, content=body,
                      text=body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body))
        r.json.side_effect = lambda: json.loads(body)
        return r

    def post(self, url, **kw):
        return self._reply("POST", url, **kw)

    def get(self, url, **kw):
        return self._reply("GET", url, **kw)


class TestStickman(unittest.TestCase):
    """Hindi keeps the original Chintu stick-figure animation (pipeline/stickman.py), rendered on Kaggle."""

    @classmethod
    def setUpClass(cls):
        cls.fac = config.load_factory()
        cls.ch = config.load_channels()

    def timing(self, script, per_word=0.43):
        t, words, segs = 0.0, [], []
        for i, b in enumerate(script["beats"]):
            st = t
            for w in b["text"].split():
                words.append({"word": w, "start": round(t, 3), "end": round(t + 0.35, 3), "segment": i})
                t += per_word
            segs.append({"index": i, "start": round(st, 3), "end": round(t, 3), "text": b["text"]})
        return {"duration": round(t + 0.3, 3), "segments": segs, "words": words}

    def test_hindi_is_the_stick_figure_channel_and_the_kernel_ships_the_engine(self):
        from kaggle_kernel import build_kernel
        from kaggle_pipeline import stickman_renderer as sr
        from pipeline import plates
        hi = self.ch["hindi"]
        self.assertEqual(hi["renderer"], "stickman")
        self.assertTrue(hi["stickman"]["plates"])
        self.assertEqual(runner.validate_configs(), [])
        self.assertEqual(sr.PLATE_STYLE, plates.STYLE)          # the same painted backgrounds as before
        from kaggle_pipeline import setup_env
        self.assertIn("pillow", setup_env.PIP)          # the Kaggle venv draws the figures (W12 test: no PIL)
        self.assertIn("libfribidi0", setup_env.APT)     # Devanagari shaping for reaction words and labels
        names = zipfile.ZipFile(io.BytesIO(build_kernel.bundle())).namelist()
        for f in ("pipeline/stickman.py", "pipeline/story_objects.py", "pipeline/brand_system.py",
                  "pipeline/settings.py", "pipeline/lang.py", "pipeline/__init__.py",
                  "assets/fonts/NotoSansDevanagari-Black.ttf", "assets/fonts/Inter-Black.ttf"):
            self.assertIn(f, names)

    def test_script_prompt_asks_for_stick_figure_scenes(self):
        from pipeline import stickman
        system, prompt = se.short_prompts(self.ch["hindi"], "दूध उबलकर बाहर क्यों गिरता है")
        self.assertIn("stick-figure", system)
        self.assertIn("orange muffler", prompt)
        self.assertIn(", ".join(stickman.ACTIONS), prompt)
        self.assertIn('"place"', prompt)
        self.assertNotIn("HEROES", prompt)
        self.assertIn("HEROES", se.short_prompts(self.ch["english"], "x")[1])   # English is unchanged

    def test_scripts_are_cleaned_to_valid_scenes(self):
        raw = json.loads((FIX / "hindi_short.json").read_text(encoding="utf-8"))
        raw["beats"][1]["visual"] = {"action": "drink", "expression": "happy", "props": ["water", "rocket"],
                                     "set": "kitchen", "camera": "dolly_in", "place": "small Indian kitchen",
                                     "objects": [{"kind": "drop", "at": "left", "motion": "fall", "label": "बूंदें"}]}
        s = se.normalise(raw, self.ch["hindi"], "t-hi", "short", topic=raw["topic"])
        self.assertEqual(se.validate_script(s), [])
        v = s["beats"][1]["visual"]
        self.assertEqual((v["action"], v["props"], v["place"]), ("drink", ["water"], "small Indian kitchen"))
        self.assertEqual(v["camera"], "slow_zoom")          # not a stick-figure camera: the engine's default
        self.assertEqual(v["objects"][0]["kind"], "drop")
        self.assertEqual(s["beats"][0]["visual"]["action"], "shock")   # no spec: the old defaults

    def test_scenes_tile_the_narration_and_scene_one_punches_in_with_the_hook(self):
        from kaggle_pipeline import stickman_renderer as sr
        s = fixture("hindi_short", self.ch["hindi"])
        s["beats"][2]["visual"]["place"] = "Indian kitchen at night"
        t = self.timing(s)
        bounds = sr.scene_bounds(t, len(s["beats"]))
        self.assertEqual(bounds[0][0], 0.0)
        self.assertAlmostEqual(bounds[-1][1], t["duration"], delta=1 / 30)   # whole frames
        for (a0, a1), (b0, b1) in zip(bounds, bounds[1:]):
            self.assertEqual(a1, b0)
        js = sr.jobs(s, t, Path("/tmp/x"), 5, plates={"indian kitchen at night": "/p/plate_0.png"})
        self.assertEqual((js[0]["spec"]["camera"], js[0]["spec"]["reaction"], js[0]["reaction_at"]),
                         ("punch", s["on_screen_hook_text"], 0.0))
        self.assertEqual(js[2]["spec"]["plate"], "/p/plate_0.png")
        self.assertNotIn("plate", js[1]["spec"])
        self.assertTrue(all(0 <= a < j["seconds"] for j in js for _, a, _ in j["words"]))

    def test_plates_one_picture_per_place_and_never_fail_a_video(self):
        from kaggle_pipeline import stickman_renderer as sr
        specs = [{"place": "Indian kitchen"}, {"place": "Indian kitchen"}, {"place": "school yard"},
                 {"place": ""}, {"place": "rooftop"}, {"place": "bus"}, {"place": "market"}]
        calls = []

        class Gen:
            def generate(self, prompt, out, w, h, seed):
                calls.append(prompt)
                if "rooftop" in prompt:
                    raise image_gen.ImageError("down")
                out.write_bytes(png_bytes())
                return "fake"
        with tempfile.TemporaryDirectory() as tmp:
            logs = []
            got = sr.make_plates(specs, "milk", Gen(), Path(tmp), 3, (768, 1344), log=logs.append)
            self.assertEqual(len(calls), sr.MAX_PLACES)
            self.assertTrue(calls[0].startswith("Indian kitchen, a setting for a short story about milk."))
            self.assertTrue(all(sr.PLATE_STYLE in c for c in calls))
            self.assertIn("indian kitchen", got)
            self.assertNotIn("rooftop", got)
            self.assertTrue(any("rooftop" in m for m in logs))
            again = sr.make_plates(specs, "milk", Gen(), Path(tmp), 3, (768, 1344))   # resumable
            self.assertEqual(len(calls), sr.MAX_PLACES + 1)   # only the missing one is asked again
            self.assertEqual(set(again) - {"rooftop"}, set(got))

    def test_renders_a_real_stick_figure_track(self):
        from kaggle_pipeline import stickman_renderer as sr
        s = fixture("hindi_short", self.ch["hindi"])
        s["beats"] = s["beats"][:2]
        s["beats"][0]["text"], s["beats"][1]["text"] = "गिलास को पसीना?", "चिंटू हैरान"
        t = self.timing(s, per_word=0.3)
        with tempfile.TemporaryDirectory() as tmp:
            out = sr.render(s, t, Path(tmp) / "scenes", Path(tmp) / "v.mp4", seed=3, workers=1, log=lambda m: None)
            self.assertAlmostEqual(sr.duration(out), t["duration"], delta=0.1)
            self.assertEqual(len(list((Path(tmp) / "scenes").glob("scene_*.mp4"))), 2)

    def test_runner_draws_stick_figures_on_painted_places(self):
        from kaggle_pipeline import stickman_renderer as sr
        with tempfile.TemporaryDirectory() as tmp:
            args = dict(dry_run=True, llm=False, preview=False, week="2027-W02", channels="hindi", limit=1,
                        hours=None, out=tmp, replan=False, setup=False, verbose=False, gpu_budget_minutes=None)
            batch = runner.Batch(argparse.Namespace(**args))
            item = batch.plan()[0]
            ch = batch.channels["hindi"]
            self.assertGreater(batch.estimate(item, ch), 0)
            s = fixture("hindi_short", ch)
            for b in s["beats"]:
                b["visual"]["place"] = "Indian kitchen"
            d = Path(tmp) / "item"
            d.mkdir()
            t = self.timing(s)
            batch.dry = False
            seen = {}

            class Gen:
                def __init__(self, cfg, log=print):
                    pass

                def generate(self, prompt, out, w, h, seed):
                    seen.setdefault("prompts", []).append(prompt)
                    out.write_bytes(png_bytes())
                    return "fake"

            def fake_render(script, timing, work, out, **kw):
                seen["plates"] = kw["plates"]
                out.write_bytes(b"v")
                return out
            with mock.patch.object(image_gen, "ImageGen", Gen), \
                    mock.patch.object(sr, "render", side_effect=fake_render), \
                    mock.patch("kaggle_pipeline.blender_renderer.ensure_blender", side_effect=AssertionError("no Blender")):
                path = batch.stage_visuals(item, ch, s, t, d)
        self.assertEqual(path, d / "visual.mp4")
        self.assertEqual(len(seen["prompts"]), 1)
        self.assertEqual(list(seen["plates"]), ["indian kitchen"])

    def test_hook_text_is_drawn_once(self):
        from kaggle_pipeline import compositor
        s = fixture("hindi_short", self.ch["hindi"])
        t = self.timing(s)
        got = {}

        def fake_ass(path, words, cfg, w, h, kind, end_time=None, hook_text=None):
            got["hook"] = hook_text
            raise RuntimeError("stop")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(compositor.captions, "write_ass", fake_ass):
            for name, want in (("hindi", None), ("english", s["on_screen_hook_text"])):
                with self.assertRaises(RuntimeError):
                    compositor.compose(s, t, self.ch[name], self.fac, Path(tmp) / "v.mp4", Path(tmp) / "a.wav",
                                       Path(tmp), Path(tmp) / "o.mp4", spec=self.ch[name]["video"], kind="short",
                                       offline=True)
                self.assertEqual(got["hook"], want)


class TestAIImages(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()
        self.fac = config.load_factory()

    def secrets(self, **values):
        return mock.patch.object(image_gen.secret_store, "get", side_effect=lambda n, d=None: values.get(n, d))

    def test_english_draws_ai_pictures(self):
        vis = self.ch["english"]["visuals"]
        self.assertEqual(vis["keyframe_source"], "ai_image")
        self.assertTrue(vis["image_style"].startswith("high-quality stylized 3D render, Pixar-like realism"))
        self.assertTrue(vr.uses_images(self.ch["english"]))
        self.assertFalse(vr.uses_images(self.ch["hindi"]))   # Hindi keeps its stick figures
        self.assertEqual(self.fac["images"]["providers"][0], "cloudflare")
        from kaggle_pipeline.pyenv import SECRET_NAMES
        self.assertTrue({"CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "POLLINATIONS_TOKEN"} <= set(SECRET_NAMES))
        wf = (ROOT / ".github" / "workflows" / "weekly_kaggle_trigger.yml").read_text()
        self.assertIn("CLOUDFLARE_API_TOKEN: ${{ secrets.CLOUDFLARE_API_TOKEN }}", wf)

    def test_providers_are_tried_in_order(self):
        """No Cloudflare key -> Hugging Face; a non-image reply is retried, then the next provider."""
        png = png_bytes()
        http = FakeHTTP({"router.huggingface.co": [(200, "image/png", b"not an image"), (200, "image/png", b"junk")],
                         "image.pollinations.ai": [(200, "image/jpeg", png)]})
        gen = image_gen.ImageGen(self.fac["images"], log=lambda *_: None, http=http)
        gen.providers[-1].sleep = lambda s: None
        with tempfile.TemporaryDirectory() as tmp, self.secrets(HF_TOKEN="hf"):
            who = gen.generate("a cat on a roof", Path(tmp) / "k.png", 768, 1344, 3)
            self.assertEqual(who, "pollinations")
            self.assertTrue((Path(tmp) / "k.png").stat().st_size > 0)
        self.assertIn("cloudflare", gen.down)
        self.assertEqual([c[1].split("/")[2] for c in http.calls],
                         ["router.huggingface.co", "router.huggingface.co", "image.pollinations.ai"])
        body = http.calls[0][2]["json"]
        self.assertEqual((body["parameters"]["width"], body["parameters"]["height"]), (768, 1344))

    def test_cloudflare_reply_is_decoded_and_quota_marks_it_down(self):
        png = png_bytes()
        ok = json.dumps({"result": {"image": base64.b64encode(png).decode()}, "success": True}).encode()
        http = FakeHTTP({"api.cloudflare.com": [(200, "application/json", ok), (429, "application/json", b"{}")],
                         "router.huggingface.co": [(200, "image/png", png)]})
        gen = image_gen.ImageGen(self.fac["images"], log=lambda *_: None, http=http)
        with tempfile.TemporaryDirectory() as tmp, \
                self.secrets(CLOUDFLARE_ACCOUNT_ID="acct", CLOUDFLARE_API_TOKEN="cf", HF_TOKEN="hf"):
            self.assertEqual(gen.generate("p", Path(tmp) / "a.png", 768, 1344, 1), "cloudflare")
            self.assertEqual((Path(tmp) / "a.png").read_bytes(), png)
            self.assertEqual(gen.generate("p", Path(tmp) / "b.png", 768, 1344, 2), "huggingface")
        self.assertIn("/accounts/acct/ai/run/@cf/black-forest-labs/flux-1-schnell", http.calls[0][1])
        self.assertEqual(set(http.calls[0][2]["json"]), {"prompt", "steps"})   # Workers AI rejects a seed
        self.assertIn("cloudflare", gen.down)

    def test_a_rejected_request_is_not_retried_and_is_logged_once(self):
        png = png_bytes()
        bad = b'{"errors":[{"message":"AiError: Bad input"}]}'
        http = FakeHTTP({"api.cloudflare.com": [(400, "application/json", bad), (400, "application/json", bad)],
                         "router.huggingface.co": [(200, "image/png", png), (200, "image/png", png)]})
        logs = []
        gen = image_gen.ImageGen(self.fac["images"], log=logs.append, http=http)
        with tempfile.TemporaryDirectory() as tmp, \
                self.secrets(CLOUDFLARE_ACCOUNT_ID="a", CLOUDFLARE_API_TOKEN="t", HF_TOKEN="hf"):
            for n in ("a", "b"):
                self.assertEqual(gen.generate("p", Path(tmp) / f"{n}.png", 768, 1344, 1), "huggingface")
        hosts = [c[1].split("/")[2] for c in http.calls]
        self.assertEqual(hosts, ["api.cloudflare.com", "router.huggingface.co"] * 2)   # no second try on a 400
        self.assertEqual(sum("cloudflare error" in m for m in logs), 1)

    def test_a_false_unsafe_flag_is_retried_with_softer_words(self):
        png = png_bytes()
        flag = b'{"errors":[{"message":"AiError: Input prompt contains NSFW content.","code":8007}]}'
        http = FakeHTTP({"api.cloudflare.com": [(400, "application/json", flag),
                                                (200, "application/json", json.dumps(
                                                    {"result": {"image": base64.b64encode(png).decode()}}).encode())]})
        gen = image_gen.ImageGen(self.fac["images"], log=lambda m: None, http=http)
        with tempfile.TemporaryDirectory() as tmp, self.secrets(CLOUDFLARE_ACCOUNT_ID="a", CLOUDFLARE_API_TOKEN="t"):
            self.assertEqual(gen.generate("A boy with a bloody knee in a park", Path(tmp) / "k.png", 768, 1344, 1),
                             "cloudflare")
        self.assertEqual(http.calls[1][2]["json"]["prompt"], "A person with a knee in a park")
        # a retired model (HTTP 410) is not asked again this session
        self.assertIsInstance(image_gen.http_error("hf", mock.Mock(status_code=410, text="deprecated")),
                              image_gen.ProviderDown)

    def test_pollinations_waits_out_its_free_pace(self):
        png = png_bytes()
        limited = json.dumps({"error": {"message": "Free limit reached: 1 image every 45 seconds per network. "
                                                   "Retry after 22s"}}).encode()
        http = FakeHTTP({"image.pollinations.ai": [(402, "application/json", limited), (200, "image/jpeg", png)]})
        slept = []
        p = image_gen.Pollinations({}, http=http, sleep=slept.append, clock=lambda: 1000.0)
        with self.secrets():
            out = p.generate("a dog", 768, 1344, 5)
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(out)).size, (512, round(896 * 0.94)))   # mark cropped off
        self.assertEqual(slept, [23.0])
        self.assertIn("width=768&height=1344&seed=5", http.calls[0][1])

    def test_image_director_and_shot_plan(self):
        ch = self.ch["english"]
        s = fixture("english_short", ch)

        class FakeLLM:
            def json(self, system, prompt, temperature=None, task=None):
                assert task == "scene" and "literal" in prompt
                return {"cast": "Max, a boy in a red hoodie",
                        "beats": [{"shots": [{"image": f"Max looks at a glass of ice water, beat {i}, close-up",
                                              "motion": "rise"}, {"image": "too short"}]}
                                  for i in range(len(s["beats"]))]}
        scene = vr.direct_scene(FakeLLM(), s, ch, log=lambda *_: None)
        self.assertEqual(scene["cast"], "Max, a boy in a red hoodie")
        self.assertTrue(all(len(b["shots"]) == 1 for b in scene["beats"]))   # the invalid shot is dropped
        with tempfile.TemporaryDirectory() as tmp:
            t = tts_engine.synthesize(s, ch, self.fac, Path(tmp), dry_run=True)
        shots = vr.plan_shots(s, t, ch, scene)
        self.assertEqual({sh["mode"] for sh in shots}, {"parallax_25d"})   # no 3D-prop shots
        self.assertTrue(shots[0]["image"].startswith("Max looks at a glass of ice water, beat 0"))
        self.assertEqual(shots[-1]["image"], shots[0]["image"])            # the loop returns to the start
        for a_, b_ in zip(shots, shots[1:-1]):
            self.assertNotEqual(a_["image"], b_["image"])                  # a new picture every shot
        self.assertEqual(rg.check_shots(shots, (2.0, 3.0), total=t["duration"]), [])
        bare = vr.plan_shots(s, t, ch)                                     # no director: the beat's own words
        self.assertTrue(all(sh["image"] for sh in bare))
        self.assertIsNone(vr.direct_scene(FakeLLM(), {**s, "beats": s["beats"] + s["beats"][:1]}, ch,
                                          log=lambda *_: None))

    def test_keyframes_reuse_within_a_beat_and_never_borrow_across_beats(self):
        ch = self.ch["english"]
        shots = [{"index": i, "beat": b, "image": f"picture {i}"} for i, b in enumerate([0, 0, 1, 1])]

        class Gen:
            used = {"cloudflare": 0}

            def prompt(self, subject, style, cast=""):
                return f"{subject}. {cast}. {style}"

            def generate(self, prompt, out, w, h, seed):
                if "picture 1" in prompt or "picture 3" in prompt:
                    raise image_gen.ImageError("boom")
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(prompt.encode())
                self.used["cloudflare"] += 1
                return "cloudflare"
        with tempfile.TemporaryDirectory() as tmp:
            dirs = [Path(tmp) / f"s{i}" for i in range(4)]
            vr.make_keyframes(shots, dirs, ch, Gen(), cast="Max", log=lambda *_: None)
            keys = [(d / "key.png").read_bytes().decode() for d in dirs]
        self.assertTrue(keys[0].startswith("picture 0. Max. "))
        self.assertEqual(keys[1], keys[0])            # failed shot 1 reuses beat 0's picture
        self.assertEqual(keys[3], keys[2])

        class NoGen(Gen):
            def generate(self, prompt, out, w, h, seed):
                if "picture 2" in prompt or "picture 3" in prompt:
                    raise image_gen.ImageError("boom")
                return super().generate(prompt, out, w, h, seed)
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(RuntimeError):
            vr.make_keyframes(shots, [Path(tmp) / f"s{i}" for i in range(4)], ch, NoGen(), log=lambda *_: None)

    def test_pictures_become_a_moving_visual_track(self):
        """Keyframes -> 2.5D parallax -> one clip of the narration's length (small frame for speed)."""
        ch = json.loads(json.dumps(self.ch["english"]))
        ch["video"].update(width=144, height=256, fps=12)
        s = fixture("english_short", ch)
        colors = iter([(200, 60, 40), (40, 160, 90), (60, 80, 210)] * 20)

        class Gen:
            used = {}

            def prompt(self, subject, style, cast=""):
                return subject

            def generate(self, prompt, out, w, h, seed):
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(png_bytes(288, 512, next(colors)))
                return "fake"
        with tempfile.TemporaryDirectory() as tmp:
            t = tts_engine.synthesize(s, ch, self.fac, Path(tmp), dry_run=True)
            shots = vr.plan_shots(s, t, ch)
            plan = vr.blender_plan(shots, ch, Path(tmp) / "shots", 3)
            dirs = [Path(tmp) / "shots" / f"shot_{sh['index']:03d}" for sh in shots]
            vr.make_keyframes(shots, dirs, ch, Gen(), log=lambda *_: None)
            out = vr.render_shots(shots, plan, dirs, ch, Path(tmp) / "visual.mp4", script=s, log=lambda *_: None,
                                  use_depth_model=False)
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height",
                                    "-of", "json", str(out)], capture_output=True, text=True, check=True).stdout
        info = json.loads(probe)
        self.assertEqual((info["streams"][0]["width"], info["streams"][0]["height"]), (144, 256))
        self.assertAlmostEqual(float(info["format"]["duration"]), t["duration"], delta=0.3)

    def test_runner_makes_pictures_without_blender(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = dict(dry_run=True, llm=False, preview=False, week="2027-W02", channels="english", limit=1,
                        hours=None, out=tmp, replan=False, setup=False, verbose=False, gpu_budget_minutes=None)
            batch = runner.Batch(argparse.Namespace(**args))
            item = batch.plan()[0]
            ch = batch.channels["english"]
            s = fixture("english_short", ch)
            s["scene"] = {"cast": "Max, red hoodie", "beats": [{"shots": [{"image": f"beat {i} picture of Max"}]}
                                                               for i in range(len(s["beats"]))]}
            d = Path(tmp) / "item"
            d.mkdir()
            t = tts_engine.synthesize(s, ch, self.fac, d, dry_run=True)
            batch.dry = False
            seen = {}

            class Gen:
                used = {"fake": 0}

                def __init__(self, cfg, log=print):
                    seen["cfg"] = cfg

                def prompt(self, subject, style, cast=""):
                    return f"{subject} | {cast} | {style}"

                def generate(self, prompt, out, w, h, seed):
                    seen.setdefault("prompts", []).append(prompt)
                    seen["size"] = (w, h)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(png_bytes())
                    return "fake"

            def fake_render(shots, plan, dirs, channel, out, **kw):
                seen["keys"] = [(x / "key.png").exists() for x in dirs]
                out.write_bytes(b"v")
                return out
            with mock.patch.object(image_gen, "ImageGen", Gen), \
                    mock.patch.object(runner.visual_router, "render_shots", side_effect=fake_render), \
                    mock.patch("kaggle_pipeline.blender_renderer.ensure_blender", side_effect=AssertionError("no Blender")):
                path = batch.stage_visuals(item, ch, s, t, d)
        self.assertEqual(path, d / "visual.mp4")
        self.assertTrue(all(seen["keys"]))
        self.assertEqual(seen["size"], tuple(self.fac["images"]["size"]))
        self.assertTrue(seen["prompts"][0].startswith("beat 0 picture of Max | Max, red hoodie | high-quality stylized 3D"))

    def test_prompt_forbids_text_in_the_picture(self):
        gen = image_gen.ImageGen({"providers": []})
        p = gen.prompt("Max holds an ice cube.", "stylised 3D", "Max, red hoodie")
        self.assertTrue(p.startswith("Max holds an ice cube. Max, red hoodie. stylised 3D. no text"))
        # a shot without the character gets no cast line (no extra portrait of him)
        self.assertEqual(gen.prompt("Macro close-up of apple cells.", "stylised 3D", "Max, red hoodie"),
                         f"Macro close-up of apple cells. stylised 3D. {image_gen.NO_TEXT}")


class TestRenderPlans(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()
        self.fac = config.load_factory()

    def test_blender_shots_cover_the_narration_and_loop(self):
        from kaggle_pipeline import blender_renderer as br
        for chan, name in (("english", "english_short"),):
            ch = blender_template(self.ch[chan])
            s = fixture(name, ch)
            with tempfile.TemporaryDirectory() as tmp:
                t = tts_engine.synthesize(s, ch, self.fac, Path(tmp), dry_run=True)
                routed = vr.plan_shots(s, t, ch)
                plan = vr.blender_plan(routed, ch, Path(tmp) / "frames", 7)
            self.assertEqual(rg.check_shots(routed, (2.0, 3.0), total=t["duration"]), [])   # a change every 2-3 s
            self.assertEqual({sh["mode"] for sh in routed}, {"parallax_25d", "blender_3d"})
            self.assertEqual([sh["mode"] for sh in routed if sh["role"] == "hook"], ["blender_3d"])
            self.assertTrue(all(b["still"] == (r["mode"] != "blender_3d") for r, b in zip(routed, plan["shots"])))
            shots = plan["shots"]
            self.assertEqual(shots[0]["frame_start"], 0)
            for a, b in zip(shots, shots[1:]):
                self.assertEqual(b["frame_start"], a["frame_end"] + 1)
            self.assertAlmostEqual((shots[-1]["frame_end"] + 1) / plan["fps"], t["duration"], delta=0.05)
            self.assertEqual((shots[-1]["camera"], shots[-1]["angle0"], shots[-1]["hero"]),
                             (shots[0]["camera"], shots[0]["angle0"], shots[0]["hero"]))
            if chan == "hindi":
                self.assertTrue(all(not sh["label"] for sh in shots))
        self.assertIn("download.blender.org/release/Blender4.2/blender-4.2.3-linux-x64.tar.xz", br.blender_url("4.2.3"))
        compile((ROOT / "kaggle_pipeline" / "blender_scene_builder.py").read_text(), "builder", "exec")

    def test_manim_jobs_reflow_for_shorts(self):
        from kaggle_pipeline import manim_renderer as mr
        ch = self.ch["study"]
        for name, kind, orient in (("study_rate_limiter_long", "long", "landscape"),
                                   ("study_rate_limiter_short", "short", "portrait")):
            s = fixture(name, ch, kind)
            with tempfile.TemporaryDirectory() as tmp:
                t = tts_engine.synthesize(s, ch, self.fac, Path(tmp), dry_run=True)
                jobs = mr.jobs(s, t, ch, orient, Path(tmp))
            self.assertEqual(len(jobs), len(s["segments"]))
            self.assertAlmostEqual(sum(j["duration"] for j in jobs), t["duration"], delta=0.01)
            self.assertTrue(all(j["orientation"] == orient for j in jobs))
        compile((ROOT / "kaggle_pipeline" / "manim_scenes" / "topic_scene.py").read_text(), "scene", "exec")


class TestManifestAndCheckpoint(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()

    def _item(self, channel="english", idx=1, status="rendered"):
        slot = mf.plan_slots(self.ch[channel], "2027-W02")[idx - 1]
        s = fixture(f"{channel}_short", self.ch[channel])
        it = mf.make_item(self.ch[channel], slot, s, drive_file_id=f"f{idx}", duration=44.0)
        it["status"] = status
        return it

    def test_manifest_items_validate(self):
        m = mf.new_manifest("2027-W02")
        mf.upsert(m, self._item())
        mf.upsert(m, self._item("hindi"))
        self.assertEqual(mf.validate(m), [])
        self.assertTrue(m["items"][0]["title"].endswith("#shorts"))
        self.assertLessEqual(len(",".join(m["items"][0]["tags"])), 500)
        m["items"].append(dict(m["items"][0]))
        self.assertTrue(any("duplicate" in e for e in mf.validate(m)))

    def test_merge_never_undoes_publisher_work(self):
        remote = mf.new_manifest("2027-W02")
        done = self._item(status="scheduled")
        done["youtube_video_id"] = "abc123"
        mf.upsert(remote, done)
        local = mf.new_manifest("2027-W02")
        mf.upsert(local, self._item())          # the batch re-rendered the same slot
        mf.upsert(local, self._item(idx=2))     # and a new one
        merged = mf.merge(remote, local)
        first = next(i for i in merged["items"] if i["id"] == done["id"])
        self.assertEqual((first["status"], first["youtube_video_id"]), ("scheduled", "abc123"))
        self.assertEqual(len(merged["items"]), 2)

    def test_due_items_respect_publish_at_mode(self):
        m = mf.new_manifest("2027-W02")
        it = self._item()  # 2027-01-11 16:00 ET = 21:00 UTC
        mf.upsert(m, it)
        before = datetime(2027, 1, 11, 6, 0, tzinfo=timezone.utc)
        after = datetime(2027, 1, 11, 21, 5, tzinfo=timezone.utc)
        self.assertEqual(mf.due_items(m, before, 36, {"english": True}), [it])
        self.assertEqual(mf.due_items(m, before, 36, {"english": False}), [])
        self.assertEqual(mf.due_items(m, after, 36, {"english": False}), [it])
        it["status"] = "uploading"
        self.assertEqual(mf.due_items(m, after, 36, {"english": False}), [])

    def test_checkpoint_merges_remote_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            pushed = []
            remote = {"items": {"a": {"stages": {"script": {"done": True}, "upload": {"done": True}}}},
                      "redone": {"a": "visuals@1"}}
            cp = checkpoint.Checkpoint(Path(tmp) / "p.json", push=pushed.append, initial=remote)
            self.assertTrue(cp.item_done("a"))
            self.assertEqual(cp.data["redone"], {"a": "visuals@1"})
            cp.mark("b", "script", retention=8.5)
            self.assertTrue(cp.done("b", "script"))
            self.assertEqual(len(pushed), 1)
            cp.fail("b", "audio", "boom")
            self.assertEqual(cp.failures("b"), 1)
            again = checkpoint.Checkpoint(Path(tmp) / "p.json")
            self.assertTrue(again.done("b", "script"))
        guard = checkpoint.TimeGuard(1.0, start=0)
        self.assertFalse(guard.allows(10))


class TestDryRunBatch(unittest.TestCase):
    def setUp(self):
        # live publisher runs write the hand-over file; keep it out of the repository's data/
        self._tmp = tempfile.TemporaryDirectory()
        self.schedule_file = Path(self._tmp.name) / "factory_schedule.json"
        self._env = mock.patch.dict(os.environ, {"FACTORY_SCHEDULE_FILE": str(self.schedule_file)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def test_full_dry_run_then_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = runner.main(["--dry-run", "--week", "2027-W02", "--out", tmp,
                                "--channels", "english,hindi,study"])   # study named: made even while paused
            self.assertEqual(code, 0)
            drive = drive_sync.LocalDrive(Path(tmp) / "drive")
            m = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            self.assertEqual(mf.validate(m), [])
            self.assertEqual(len(m["items"]), 33)  # 14 English + 14 Hindi Shorts, 1 long + 4 Shorts study
            self.assertEqual({i["channel"] for i in m["items"]}, {"english", "hindi", "study"})
            hist = drive.read_json("state", "history.json")
            self.assertIn("microwave_oven", hist["study_done"])  # 2027-W02 is week 1 of the real-objects rotation
            summary = drive.read_json("state/2027-W02", "summary.json")
            self.assertEqual(summary["failures"], 0)
            self.assertEqual((summary["complete"], summary["pending"]), (True, 0))   # the watchdog stops here
            self.assertEqual(summary["plan_version"], config.load_factory()["quality"]["plan_version"])
            # a fresh machine (local progress lost) resumes from the Drive mirror and redoes nothing
            shutil.rmtree(Path(tmp) / "work")
            batch = runner.Batch(argparse.Namespace(
                dry_run=True, llm=False, preview=False, week="2027-W02", channels="english,hindi,study", limit=None,
                hours=None, out=tmp, replan=False, setup=False, verbose=False))
            self.assertEqual(batch.pending(), [])

    def test_publisher_uploads_due_items_and_updates_manifest(self):
        from publisher import youtube_publisher as yp
        with tempfile.TemporaryDirectory() as tmp:
            drive = drive_sync.LocalDrive(Path(tmp))
            video = Path(tmp) / "v.mp4"
            video.write_bytes(b"\x00" * 1000)
            ch = config.load_channels()
            m = mf.new_manifest("2027-W02")
            for channel in ("english", "hindi"):
                slot = mf.plan_slots(ch[channel], "2027-W02")[0]
                mf.upsert(m, mf.make_item(ch[channel], slot, fixture(f"{channel}_short", ch[channel]),
                                          drive_file_id=drive.upload(video, "weeks/2027-W02/" + channel), duration=44))
            drive.upload_json(m, "weeks/2027-W02", "weekly_manifest.json")
            bodies = []

            class FakeYT:
                def request(self, method, url, **kw):
                    if method == "GET" and str(url).endswith("/channels"):   # verify_channel
                        return own_channels_response()
                    resp = mock.Mock()
                    if method == "POST":
                        bodies.append(kw["json"])
                        resp.status_code, resp.headers = 200, {"Location": "https://upload.example/session"}
                    else:
                        resp.status_code = 200
                        resp.json.return_value = {"id": f"vid{len(bodies)}"}
                    return resp

            now = "2027-01-11T06:00:00Z"
            with mock.patch.object(yp, "youtube_session", return_value=FakeYT()):
                # English schedules ahead with publishAt; Hindi waits for its slot (default config)
                cfg = config.load_channels()
                cfg["english"]["youtube"]["use_publish_at"] = True
                cfg["hindi"]["youtube"]["use_publish_at"] = False
                with mock.patch.object(yp.config, "load_channels", return_value=cfg):
                    code = yp.main(["--local-drive", tmp, "--now", now])
            self.assertEqual(code, 0)
            self.assertEqual(len(bodies), 1)
            self.assertEqual(bodies[0]["status"]["privacyStatus"], "private")
            self.assertEqual(bodies[0]["status"]["publishAt"], "2027-01-11T21:00:00Z")
            self.assertTrue(bodies[0]["status"]["containsSyntheticMedia"])
            after = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            en = next(i for i in after["items"] if i["channel"] == "english")
            hi = next(i for i in after["items"] if i["channel"] == "hindi")
            self.assertEqual((en["status"], en["youtube_video_id"]), ("scheduled", "vid1"))
            self.assertEqual(hi["status"], "rendered")
            # the hand-over file for the older Daily Short pipeline
            slots = json.loads(self.schedule_file.read_text())["slots"]
            self.assertEqual(slots, [{"channel": "english", "secret": "YOUTUBE_UPLOAD_TOKEN_JSON_US",
                                      "publish_at": "2027-01-11T21:00:00Z", "video_id": "vid1"}])

    def test_publisher_brings_finished_videos_forward_to_the_nearest_free_slots(self):
        from publisher import youtube_publisher as yp
        with tempfile.TemporaryDirectory() as tmp:
            drive = drive_sync.LocalDrive(Path(tmp))
            video = Path(tmp) / "v.mp4"
            video.write_bytes(b"\x00" * 10)
            ch = config.load_channels()
            ch["english"]["youtube"]["use_publish_at"] = True
            slots = mf.plan_slots(ch["english"], "2027-W02")   # 16:00 and 20:00 New York, every day
            m = mf.new_manifest("2027-W02")
            for idx in (0, 7, 8, 9):
                mf.upsert(m, mf.make_item(ch["english"], slots[idx], fixture("english_short", ch["english"]),
                                          drive_file_id=drive.upload(video, "weeks/2027-W02/english")))
            held = m["items"][0]
            held.update(status="scheduled", youtube_video_id="old")   # already on YouTube: keeps its slot
            drive.upload_json(m, "weeks/2027-W02", "weekly_manifest.json")
            bodies = []

            class FakeYT:
                def request(self, method, url, **kw):
                    if method == "GET" and str(url).endswith("/channels"):   # verify_channel
                        return own_channels_response()
                    resp = mock.Mock()
                    if method == "POST":
                        bodies.append(kw["json"])
                        resp.status_code, resp.headers = 200, {"Location": "https://upload.example/session"}
                    else:
                        resp.status_code = 200
                        resp.json.return_value = {"id": f"vid{len(bodies)}"}
                    return resp

            # Monday 10:00 New York: Monday 16:00 is taken, so the three finished videos go to
            # Monday 20:00, Tuesday 16:00 and Tuesday 20:00 (all inside the 48 h look-ahead)
            with mock.patch.object(yp, "youtube_session", return_value=FakeYT()), \
                    mock.patch.object(yp.config, "load_channels", return_value=ch):
                code = yp.main(["--local-drive", tmp, "--now", "2027-01-11T15:00:00Z", "--bring-forward", "english"])
            self.assertEqual(code, 0)
            self.assertEqual([b["status"]["publishAt"] for b in bodies],
                             ["2027-01-12T01:00:00Z", "2027-01-12T21:00:00Z", "2027-01-13T01:00:00Z"])
            after = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            self.assertEqual(sorted(i["status"] for i in after["items"]), ["scheduled"] * 4)
            self.assertEqual(next(i for i in after["items"] if i["youtube_video_id"] == "old")["publish_at"],
                             held["publish_at"])

    def test_redo_makes_each_video_again_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = dict(dry_run=True, llm=False, preview=False, week="2027-W02", channels="english,hindi", limit=None,
                        hours=None, out=tmp, replan=False, setup=False, verbose=False, gpu_budget_minutes=None,
                        redo="english,hindi")
            batch = runner.Batch(argparse.Namespace(**args))
            items = batch.plan()
            en = next(i for i in items if i["channel"] == "english")
            hi = next(i for i in items if i["channel"] == "hindi")
            for it in (en, hi):
                for stage in ("script", "audio", "visuals", "composite", "upload"):
                    batch.ckpt.mark(it["id"], stage)
                batch.ckpt.fail(it["id"], "audio", "old failure")
            (batch.work / en["id"]).mkdir(parents=True, exist_ok=True)
            (batch.work / en["id"] / "visual.mp4").write_bytes(b"old")
            self.assertEqual(batch.apply_redo(), len(items))
            self.assertTrue(batch.ckpt.done(en["id"], "script") and batch.ckpt.done(en["id"], "audio"))  # same words
            self.assertFalse(batch.ckpt.done(en["id"], "visuals") or batch.ckpt.item_done(en["id"]))     # new pictures
            self.assertFalse(batch.ckpt.done(hi["id"], "script"))      # new stick-figure script
            self.assertEqual(batch.ckpt.failures(en["id"]), 0)
            self.assertFalse((batch.work / en["id"] / "visual.mp4").exists())
            batch.ckpt.mark(en["id"], "upload")
            self.assertEqual(batch.apply_redo(), 0)                    # a later session does not redo it again
            (batch.work / "progress.json").unlink()                   # a new Kaggle machine, same Drive
            again = runner.Batch(argparse.Namespace(**args))
            self.assertEqual(again.apply_redo(), 0)                    # W53: the redo was repeated every session
            self.assertTrue(again.ckpt.item_done(en["id"]))
            batch.args.redo = None
            self.assertEqual(batch.apply_redo(), 0)
            fresh = runner.Batch(argparse.Namespace(**{**args, "redo": None, "out": str(Path(tmp) / "b")}))
            fresh.factory["batch"]["redo"] = {"2027-W02": ["hindi"]}      # the same from factory.yaml
            self.assertEqual(fresh.apply_redo(), len([i for i in fresh.plan() if i["channel"] == "hindi"]))
            self.assertEqual(config.load_factory()["batch"]["redo"]["2026-W53"], ["english", "hindi"])
            self.assertTrue(batch.ckpt.item_done(en["id"]))
            # the re-made upload is flagged, so the manifest lets it replace the old one
            batch.args.redo = None
            batch.ckpt.reset(hi["id"], "script")
            ch = batch.channels["hindi"]
            d = batch.item_dir(hi)
            s = batch.stage_script(hi, ch, d)
            t = batch.stage_audio(hi, ch, s, d)
            self.assertTrue(batch.stage_upload(hi, ch, s, t, None, None).get("remade"))

    def test_a_remade_upload_that_kept_the_old_entry_is_fixed_next_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = dict(dry_run=True, llm=False, preview=False, week="2027-W02", channels="english", limit=1,
                        hours=None, out=tmp, replan=False, setup=False, verbose=False, gpu_budget_minutes=None,
                        redo=None)
            batch = runner.Batch(argparse.Namespace(**args))
            it = batch.plan()[0]
            ch = batch.channels["english"]
            d = batch.item_dir(it)
            s = batch.stage_script(it, ch, d)
            t = batch.stage_audio(it, ch, s, d)
            batch.stage_upload(it, ch, s, t, None, None)                 # the old video, then uploaded to YouTube
            m = batch.storage.read_json(drive_sync.week_folder(batch.week), "weekly_manifest.json")
            m["items"][0].update(status="scheduled", youtube_video_id="oldvid")
            batch.storage.upload_json(m, drive_sync.week_folder(batch.week), "weekly_manifest.json", batch.work)
            batch.ckpt.data["redone"] = {it["id"]: "visuals"}            # re-made, but the entry was kept (W53)
            self.assertEqual(batch.reconcile_remade(), 1)
            after = batch.storage.read_json(drive_sync.week_folder(batch.week), "weekly_manifest.json")["items"][0]
            self.assertEqual((after["status"], after["remade"], after["replaced_video_ids"]),
                             ("rendered", "visuals", ["oldvid"]))
            self.assertEqual(batch.reconcile_remade(), 0)                # only once
            m = batch.storage.read_json(drive_sync.week_folder(batch.week), "weekly_manifest.json")
            m["items"][0].update(status="scheduled", youtube_video_id="newvid", remade=True)
            batch.storage.upload_json(m, drive_sync.week_folder(batch.week), "weekly_manifest.json", batch.work)
            self.assertEqual(batch.reconcile_remade(), 0)                # an entry flagged by the older code: kept

    def test_a_remade_video_replaces_the_uploaded_one(self):
        ch = config.load_channels()
        slot = mf.plan_slots(ch["english"], "2027-W02")[0]
        s = fixture("english_short", ch["english"])
        m = mf.new_manifest("2027-W02")
        mf.upsert(m, mf.make_item(ch["english"], slot, s, drive_file_id="old"))
        m["items"][0].update(status="scheduled", youtube_video_id="oldvid")
        mf.upsert(m, mf.make_item(ch["english"], slot, s, drive_file_id="again"))        # not a remake: kept
        self.assertEqual((m["items"][0]["status"], m["items"][0]["drive_file_id"]), ("scheduled", "old"))
        # the batch uploads the new video into the same Drive file, so the file id may not change (W53)
        same = {**mf.make_item(ch["english"], slot, s, drive_file_id="old"), "remade": "visuals@1"}
        self.assertEqual(mf.upsert(m, same)["status"], "rendered")
        m["items"][0] = {**m["items"][0], "status": "scheduled", "youtube_video_id": "oldvid", "remade": None,
                         "replaced_video_ids": [], "drive_file_id": "old"}
        new = {**mf.make_item(ch["english"], slot, s, drive_file_id="new"), "remade": "visuals@2"}
        mf.upsert(m, new)
        it = m["items"][0]
        self.assertEqual((it["status"], it["drive_file_id"], it["youtube_video_id"]), ("rendered", "new", None))
        self.assertEqual(it["replaced_video_ids"], ["oldvid"])
        self.assertEqual(mf.validate(m), [])
        m["items"][0].update(status="scheduled", youtube_video_id="newvid")
        mf.upsert(m, dict(new))                                     # the same re-made file saved again: no change
        self.assertEqual(m["items"][0]["youtube_video_id"], "newvid")

    def test_publisher_never_uploads_held_videos(self):
        from publisher import youtube_publisher as yp
        with tempfile.TemporaryDirectory() as tmp:
            drive = drive_sync.LocalDrive(Path(tmp))
            video = Path(tmp) / "v.mp4"
            video.write_bytes(b"\x00" * 10)
            ch = config.load_channels()
            ch["english"]["youtube"]["use_publish_at"] = True
            ch["hindi"]["youtube"]["use_publish_at"] = True
            m = mf.new_manifest("2027-W02")
            for channel in ("english", "hindi"):
                for idx in (0, 1):
                    slot = mf.plan_slots(ch[channel], "2027-W02")[idx]
                    mf.upsert(m, mf.make_item(ch[channel], slot, fixture(f"{channel}_short", ch[channel]),
                                              drive_file_id=drive.upload(video, "weeks/2027-W02/" + channel)))
            scheduled = next(i for i in m["items"] if i["channel"] == "english")
            scheduled.update(status="scheduled", youtube_video_id="already")
            drive.upload_json(m, "weeks/2027-W02", "weekly_manifest.json")
            bodies = []

            class FakeYT:
                def request(self, method, url, **kw):
                    if method == "GET" and str(url).endswith("/channels"):   # verify_channel
                        return own_channels_response()
                    resp = mock.Mock()
                    if method == "POST":
                        bodies.append(kw["json"])
                        resp.status_code, resp.headers = 200, {"Location": "https://upload.example/session"}
                    else:
                        resp.status_code = 200
                        resp.json.return_value = {"id": f"vid{len(bodies)}"}
                    return resp

            factory = config.load_factory()
            factory["publisher"]["hold"] = ["2027-W02/english"]
            out = io.StringIO()
            with mock.patch.object(yp, "youtube_session", return_value=FakeYT()), \
                    mock.patch.object(yp.config, "load_channels", return_value=ch), \
                    mock.patch.object(yp.config, "load_factory", return_value=factory), redirect_stdout(out):
                code = yp.main(["--local-drive", tmp, "--now", "2027-01-11T06:00:00Z", "--bring-forward", "english,hindi"])
            self.assertEqual(code, 0)
            self.assertTrue(bodies)
            self.assertEqual({b["snippet"]["defaultLanguage"] for b in bodies}, {"hi"})   # Hindi only
            after = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            en = [i for i in after["items"] if i["channel"] == "english"]
            self.assertEqual(sorted(i["status"] for i in en), ["rendered", "scheduled"])
            self.assertEqual({i["publish_at"] for i in en}, {i["publish_at"] for i in m["items"] if i["channel"] == "english"})
            self.assertIn("https://studio.youtube.com/video/already/edit", out.getvalue())
            # a re-made video is no longer held: it goes up, and the old upload is named for a person to remove
            m2 = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            old = next(i for i in m2["items"] if i["channel"] == "english" and i["status"] == "scheduled")
            slot = {"id": old["id"], "kind": "short", "publish_at": mf.parse_iso(old["publish_at"])}
            again = Path(tmp) / "again.mp4"
            again.write_bytes(b"\x01" * 10)
            mf.upsert(m2, {**mf.make_item(ch["english"], slot, fixture("english_short", ch["english"]),
                                          drive_file_id=drive.upload(again, "weeks/2027-W02/english")), "remade": True})
            drive.upload_json(m2, "weeks/2027-W02", "weekly_manifest.json")
            bodies.clear()
            with mock.patch.object(yp, "youtube_session", return_value=FakeYT()), \
                    mock.patch.object(yp.config, "load_channels", return_value=ch), \
                    mock.patch.object(yp.config, "load_factory", return_value=factory), redirect_stdout(io.StringIO()):
                yp.main(["--local-drive", tmp, "--now", "2027-01-11T06:00:00Z"])
            self.assertEqual(bodies, [])          # `true`: a version that is being made again; wait for it
            m2 = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            next(i for i in m2["items"] if i["id"] == old["id"])["remade"] = "visuals@2027-01-11T05:00:00Z"
            drive.upload_json(m2, "weeks/2027-W02", "weekly_manifest.json")
            bodies.clear()
            out = io.StringIO()
            with mock.patch.object(yp, "youtube_session", return_value=FakeYT()), \
                    mock.patch.object(yp.config, "load_channels", return_value=ch), \
                    mock.patch.object(yp.config, "load_factory", return_value=factory), redirect_stdout(out):
                yp.main(["--local-drive", tmp, "--now", "2027-01-11T06:00:00Z"])
            self.assertEqual([b["snippet"]["defaultLanguage"] for b in bodies], ["en"], out.getvalue())
            self.assertIn("this replaces https://studio.youtube.com/video/already/edit", out.getvalue())

    def test_batch_save_does_not_undo_a_moved_slot(self):
        """The batch writes only its new item, so a slot the publisher moved stays moved."""
        m = mf.new_manifest("2027-W02")
        ch = config.load_channels()
        slots = mf.plan_slots(ch["english"], "2027-W02")
        a = mf.make_item(ch["english"], slots[5], fixture("english_short", ch["english"]), drive_file_id="a")
        b = mf.make_item(ch["english"], slots[6], fixture("english_short", ch["english"]), drive_file_id="b")
        mf.upsert(m, a)
        with tempfile.TemporaryDirectory() as tmp:
            drive = drive_sync.LocalDrive(Path(tmp))
            remote = json.loads(json.dumps(m))
            remote["items"][0]["publish_at"] = mf.iso(slots[1]["publish_at"])   # moved by --bring-forward
            drive.upload_json(remote, "weeks/2027-W02", "weekly_manifest.json")
            batch = runner.Batch.__new__(runner.Batch)
            batch.storage, batch.week, batch.work, batch.manifest = drive, "2027-W02", Path(tmp), m
            mf.upsert(batch.manifest, b)
            batch.save_manifest(b)
            after = {i["id"]: i["publish_at"] for i in drive.read_json("weeks/2027-W02", "weekly_manifest.json")["items"]}
        self.assertEqual(after[a["id"]], mf.iso(slots[1]["publish_at"]))
        self.assertEqual(after[b["id"]], b["publish_at"])

    def test_publisher_stops_on_quota(self):
        from publisher import youtube_publisher as yp
        with tempfile.TemporaryDirectory() as tmp:
            drive = drive_sync.LocalDrive(Path(tmp))
            video = Path(tmp) / "v.mp4"
            video.write_bytes(b"\x00" * 10)
            ch = config.load_channels()
            m = mf.new_manifest("2027-W02")
            for idx in (0, 1):
                slot = mf.plan_slots(ch["english"], "2027-W02")[idx]
                mf.upsert(m, mf.make_item(ch["english"], slot, fixture("english_short", ch["english"]),
                                          drive_file_id=drive.upload(video, "weeks/2027-W02/english")))
            drive.upload_json(m, "weeks/2027-W02", "weekly_manifest.json")
            calls = []

            class QuotaYT:
                def request(self, method, url, **kw):
                    if method == "GET" and str(url).endswith("/channels"):   # verify_channel
                        return own_channels_response()
                    calls.append(method)
                    resp = mock.Mock(status_code=403)
                    resp.json.return_value = {"error": {"errors": [{"reason": "quotaExceeded"}]}}
                    raise yp.requests.HTTPError("quota", response=resp)

            with mock.patch.object(yp, "youtube_session", return_value=QuotaYT()):
                yp.main(["--local-drive", tmp, "--now", "2027-01-13T00:00:00Z"])
            self.assertEqual(calls, ["POST"])  # stopped after the first quota error
            after = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            self.assertEqual([i["status"] for i in after["items"]], ["failed", "rendered"])

    def test_publisher_skips_channel_without_token(self):
        """A channel not connected yet (Study) must not block or fail the others."""
        from publisher import youtube_publisher as yp
        with tempfile.TemporaryDirectory() as tmp:
            drive = drive_sync.LocalDrive(Path(tmp))
            video = Path(tmp) / "v.mp4"
            video.write_bytes(b"\x00" * 10)
            ch = config.load_channels()
            m = mf.new_manifest("2027-W02")
            for channel, name in (("study", "study_rate_limiter_short"), ("english", "english_short")):
                slot = next(s for s in mf.plan_slots(ch[channel], "2027-W02") if s["kind"] == "short")
                mf.upsert(m, mf.make_item(ch[channel], slot, fixture(name, ch[channel]),
                                          drive_file_id=drive.upload(video, "weeks/2027-W02/" + channel)))
            drive.upload_json(m, "weeks/2027-W02", "weekly_manifest.json")
            posts = []

            class FakeYT:
                def request(self, method, url, **kw):
                    if method == "GET" and str(url).endswith("/channels"):   # verify_channel
                        return own_channels_response()
                    resp = mock.Mock(status_code=200)
                    if method == "POST":
                        posts.append(1)
                        resp.headers = {"Location": "https://upload.example/s"}
                    else:
                        resp.json.return_value = {"id": "vidE"}
                    return resp

            def session_for(channel_cfg):
                if channel_cfg["name"] == ch["study"]["name"]:
                    raise yp.oauth.AuthError("no YouTube credential for study")
                return FakeYT()

            with mock.patch.object(yp, "youtube_session", side_effect=session_for):
                code = yp.main(["--local-drive", tmp, "--now", "2027-01-11T23:30:00Z"])
            self.assertEqual(code, 0)
            self.assertEqual(len(posts), 1)
            after = {i["channel"]: i for i in drive.read_json("weeks/2027-W02", "weekly_manifest.json")["items"]}
            self.assertEqual(after["english"]["status"], "uploaded")
            self.assertEqual(after["study"]["status"], "rendered")  # untouched, no attempt used
            self.assertEqual(int(after["study"].get("attempts", 0)), 0)


    def test_study_token_must_be_its_own_channel(self):
        """Study never borrows YOUTUBE_REFRESH_TOKEN, and a token for another channel is refused."""
        from publisher import youtube_publisher as yp
        ch = config.load_channels()
        self.assertEqual(ch["study"]["youtube"]["channel_id"], "UCxZKABETk0hY3-2LGvrtkpA")
        for name in ("english", "hindi", "study"):          # every channel goes public on its schedule
            self.assertTrue(ch[name]["youtube"]["use_publish_at"], name)
        env = {"YOUTUBE_REFRESH_TOKEN": "shared-token", "YOUTUBE_CLIENT_SECRET": "{}"}
        with mock.patch.dict(os.environ, env, clear=False):
            for k in ("YOUTUBE_UPLOAD_TOKEN_JSON_STUDY", "YOUTUBE_REFRESH_TOKEN_STUDY"):
                os.environ.pop(k, None)
            with self.assertRaises((yp.oauth.AuthError, yp.secret_store.MissingSecret)):
                yp.youtube_session(ch["study"])

        def fake(ids=None, error=False):
            class S:
                def request(self, method, url, **kw):
                    if error:
                        raise yp.requests.HTTPError("403 insufficientPermissions")
                    resp = mock.Mock(status_code=200)
                    resp.json.return_value = {"items": [{"id": i} for i in ids]}
                    return resp
            return S()

        yp.verify_channel(fake(["UCxZKABETk0hY3-2LGvrtkpA"]), ch["study"])       # the right channel
        with self.assertRaises(yp.oauth.AuthError):
            yp.verify_channel(fake(["UCsomeOtherChannel"]), ch["study"])        # wrong channel picked
        with self.assertRaises(yp.oauth.AuthError):
            yp.verify_channel(fake(error=True), ch["study"])                    # can't tell: don't upload
        self.assertEqual(ch["english"]["youtube"]["channel_id"], "UC4bg7VQIzTFXU_fpD-Da0Mg")   # Dhruv11
        yp.verify_channel(fake(["UC4bg7VQIzTFXU_fpD-Da0Mg"]), ch["english"])
        with self.assertRaises(yp.oauth.AuthError):
            yp.verify_channel(fake(["UCsomeOtherChannel"]), ch["english"])      # e.g. the old MiloSketchTales key
        yp.verify_channel(fake(error=True), ch["hindi"])                        # no channel_id: no check


class TestHandOverToDailyShort(unittest.TestCase):
    """The older Daily Short pipeline makes only what the factory has not scheduled, and never the same time."""

    def test_next_slot_counts_factory_shorts_and_upload_skips_their_times(self):
        import importlib
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            next_slot = importlib.import_module("next_slot")
        finally:
            sys.path.pop(0)
        from pipeline import youtube_upload as yu
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "data").mkdir()
            f = Path(tmp) / "data" / "factory_schedule.json"
            f.write_text(json.dumps({"slots": [
                {"channel": "english", "secret": "YOUTUBE_UPLOAD_TOKEN_JSON_US", "publish_at": "2027-01-11T21:00:00Z"},
                {"channel": "hindi", "secret": "YOUTUBE_UPLOAD_TOKEN_JSON_HI", "publish_at": "2027-01-11T14:30:00Z"}]}))
            with mock.patch.object(next_slot, "ROOT", Path(tmp)):
                self.assertEqual(next_slot.done_today("2027-01-11"), {"science": 1, "hindi": 1})
                self.assertEqual(next_slot.done_today("2027-01-12"), {})
            ledger = Path(tmp) / "data" / "youtube_uploads.json"
            ledger.write_text("{}")
            channel = {"publish": {"tz": "Asia/Kolkata", "times": ["17:00", "20:00"]}}
            with mock.patch.object(yu, "LEDGER", ledger):
                now = datetime(2027, 1, 11, 10, 0, tzinfo=timezone.utc)  # 15:30 IST
                # 17:00 IST is free; 20:00 IST belongs to the factory
                self.assertEqual(yu.next_publish_time(channel, "YOUTUBE_UPLOAD_TOKEN_JSON_HI", now), "2027-01-11T11:30:00Z")
                later = datetime(2027, 1, 11, 12, 0, tzinfo=timezone.utc)  # 17:30 IST: 20:00 IST belongs to the factory
                self.assertEqual(yu.next_publish_time(channel, "YOUTUBE_UPLOAD_TOKEN_JSON_HI", later), "2027-01-12T11:30:00Z")


class TestSecretsKernelWorkflows(unittest.TestCase):
    def test_secret_store_reads_dataset_file_and_names_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "factory_secrets.json"
            f.write_text(json.dumps({"GEMINI_API_KEY": "k-123"}))
            with mock.patch.dict(os.environ, {"FACTORY_SECRETS_FILE": str(f)}):
                secret_store._file_secrets.cache_clear()
                os.environ.pop("GEMINI_API_KEY", None)
                self.assertEqual(secret_store.get("GEMINI_API_KEY"), "k-123")
                with self.assertRaises(secret_store.MissingSecret) as ctx:
                    secret_store.require("NOPE_TOKEN", "NOPE_FALLBACK")
                self.assertIn("NOPE_FALLBACK", str(ctx.exception))
            secret_store._file_secrets.cache_clear()

    def test_oauth_credential_shapes(self):
        au = json.dumps({"client_id": "c", "client_secret": "s", "refresh_token": "r", "type": "authorized_user"})
        self.assertEqual(oauth.parse_credentials(au)["refresh_token"], "r")
        cs = json.dumps({"installed": {"client_id": "c2", "client_secret": "s2"}})
        self.assertEqual(oauth.parse_credentials("1//refresh", cs)["client_id"], "c2")
        with self.assertRaises(oauth.AuthError):
            oauth.parse_credentials(json.dumps({"refresh_token": "r"}))

    def test_kernel_bundle_is_self_contained_and_secret_free(self):
        import sys
        sys.path.insert(0, str(ROOT / "kaggle_kernel"))
        import build_kernel
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "SECRET-VALUE-XYZ"}):
                out = build_kernel.build("someone", Path(tmp), ["--setup"], secrets_dataset=False)
            code = (out / "factory_kernel.py").read_text()
            meta = json.loads((out / "kernel-metadata.json").read_text())
            self.assertEqual(meta["id"], "someone/content-factory-weekly")
            self.assertTrue(meta["enable_gpu"] and meta["enable_internet"] and meta["is_private"])
            compile(code, "kernel", "exec")
            blob = code.split('BUNDLE = "', 1)[1].split('"', 1)[0]
            names = zipfile.ZipFile(io.BytesIO(base64.b64decode(blob))).namelist()
            for need in ("kaggle_pipeline/runner.py", "kaggle_pipeline/manim_scenes/topic_scene.py",
                         "kaggle_pipeline/blender_scene_builder.py", "config/channels/hindi.yaml",
                         "config/study_curriculum.yaml", "kaggle_pipeline/visual_router.py",
                         "kaggle_pipeline/retention_guard.py", "kaggle_pipeline/llm_router.py"):
                self.assertIn(need, names)
            self.assertFalse(any("token" in n.lower() and n.endswith(".json") for n in names))
            self.assertNotIn("SECRET-VALUE-XYZ", code)
            meta2 = build_kernel.metadata("someone", config.load_factory(), secrets_dataset=True)
            self.assertEqual(meta2["dataset_sources"], ["someone/content-factory-secrets"])
            # the CPU fallback is a separate notebook: no GPU, no T4 shape, runner gets --cpu
            cpu_out = build_kernel.build("someone", Path(tmp) / "cpu", ["--setup"], secrets_dataset=True, cpu=True)
            cmeta = json.loads((cpu_out / "kernel-metadata.json").read_text())
            self.assertEqual((cmeta["id"], cmeta["enable_gpu"]), ("someone/content-factory-cpu", False))
            self.assertNotIn("machine_shape", cmeta)
            self.assertEqual(cmeta["dataset_sources"], ["someone/content-factory-secrets"])
            self.assertIn("ARGS = ['--setup', '--cpu']", (cpu_out / "factory_kernel.py").read_text())
            tmeta = build_kernel.metadata("someone", config.load_factory(), True, cpu=True, slug="content-factory-cpu-test")
            self.assertEqual((tmeta["id"], tmeta["title"]), ("someone/content-factory-cpu-test", "Content Factory Cpu Test"))

    def test_kaggle_batch_runs_in_pinned_python(self):
        """Kaggle's image Python moved past what kokoro supports; the kernel re-runs in a pinned 3.12 venv."""
        from kaggle_pipeline import pyenv
        self.assertEqual(pyenv.PYTHON, "3.12")
        self.assertTrue(any(t.startswith("torch==") for t in pyenv.TORCH))
        with mock.patch.dict(os.environ, {"FACTORY_USE_VENV": "0"}):
            self.assertIsNone(pyenv.reexec_runner(["--dry-run"]))      # off Kaggle: run in place
        with mock.patch.dict(os.environ, {"FACTORY_USE_VENV": "1", "FACTORY_IN_VENV": "1"}):
            self.assertIsNone(pyenv.reexec_runner(["--dry-run"]))      # already inside the venv
        with mock.patch.dict(os.environ, {"FACTORY_UV": "/opt/uv"}):
            self.assertEqual(pyenv.pip_install(["kokoro"])[:3], ["/opt/uv", "pip", "install"])
        sys.path.insert(0, str(ROOT / "kaggle_kernel"))
        try:
            import build_kernel
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            build_kernel.build("someone", Path(tmp), ["--setup"], secrets_dataset=True)
            code = (Path(tmp) / "factory_kernel.py").read_text()
            self.assertIn("pyenv.reexec_runner(ARGS)", code)
        from kaggle_pipeline import setup_env
        self.assertIn("transformers<5", setup_env.PIP)

    def test_setup_steps_are_logged_and_failures_carry_output(self):
        from kaggle_pipeline import setup_env
        lines = []
        with mock.patch.object(setup_env, "LOG", lines.append):
            setup_env.run(["true"])
            with self.assertRaises(RuntimeError) as ctx:
                setup_env.run(["sh", "-c", "echo pip says no; exit 3"])
            self.assertIn("pip says no", str(ctx.exception))
            with self.assertRaises(RuntimeError) as ctx:
                setup_env.run(["sleep", "5"], timeout=1)
            self.assertIn("timed out", str(ctx.exception))
        self.assertTrue(any("done in" in l for l in lines))

    def test_trigger_build_command_parses(self):
        """Runner args start with '--', so they must be passed as --args=VALUE (argparse rejects '--args --setup')."""
        text = (ROOT / ".github" / "workflows" / "weekly_kaggle_trigger.yml").read_text()
        lines = [l for l in text.splitlines() if "build_kernel.py" in l and "--args" in l]
        self.assertGreaterEqual(len(lines), 3)                    # GPU, CPU fallback, CPU timing test
        for line in lines:
            self.assertRegex(line, r'--args="\$(RUNNER_ARGS|CPU_TEST_ARGS)"')
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, str(ROOT / "kaggle_kernel" / "build_kernel.py"), "--owner", "someone",
                                  "--out", tmp, "--args=--setup --limit 3", "--secrets-dataset"],
                                 capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("ARGS = ['--setup', '--limit', '3']", (Path(tmp) / "factory_kernel.py").read_text())

    def test_watchdog_pushes_only_an_unfinished_idle_week(self):
        from kaggle_pipeline import watchdog as wd
        q = '***/content-factory-weekly has status "KernelWorkerStatus.QUEUED"'
        err = 'x has status "KernelWorkerStatus.ERROR"'
        done = {"week": "2027-W02", "complete": True, "pending": 0, "plan_version": 3, "dry_run": False}
        self.assertEqual(wd.kernel_state(q), "queued")
        self.assertTrue(wd.decide(None, q, 0, 3)[0])                                     # stuck queue: replace it
        self.assertFalse(wd.decide(None, 'has status "KernelWorkerStatus.RUNNING"', 0, 3)[0])
        self.assertFalse(wd.decide(done, err, 0, 3)[0])                                  # week finished
        self.assertTrue(wd.decide(dict(done, plan_version=2), err, 0, 3)[0])             # config changed since
        self.assertTrue(wd.decide(dict(done, complete=False, pending=5), err, 1, 3)[0])  # cut short: resume
        self.assertTrue(wd.decide({"week": "2027-W02", "failures": 0}, err, 0, 3)[0])    # old runner, no marker
        self.assertTrue(wd.decide(None, "", 0, 3)[0])                                    # nothing ran yet
        go, why = wd.decide(None, err, wd.MAX_PUSHES, 3)
        self.assertFalse(go)
        self.assertIn(f"already pushed {wd.MAX_PUSHES}", why)                            # cap per week
        self.assertTrue(wd.decide(dict(done, dry_run=True), err, 0, 3)[0])               # a dry run doesn't count

    def test_trigger_has_daily_watchdog(self):
        text = (ROOT / ".github" / "workflows" / "weekly_kaggle_trigger.yml").read_text()
        wf = yaml.safe_load(text)
        crons = [c["cron"] for c in wf[True]["schedule"]]
        self.assertIn("41 3 * * *", crons)
        steps = wf["jobs"]["push-kernel"]["steps"]
        watch = next(i for i, st in enumerate(steps) if st.get("id") == "watch")
        for st in steps[watch + 1:]:
            self.assertIn("steps.watch.outputs.go == 'true'", st.get("if", ""), st.get("name"))
        push = next(st for st in steps if st.get("name", "").startswith("Push"))["run"]
        self.assertIn("maximum batch gpu session count", push)
        # a run Kaggle keeps queued for 5 minutes is dropped (delete while QUEUED only) and pushed again, 5 tries
        self.assertIn('QUEUE_WAIT_SECONDS: "300"', text)
        self.assertIn('QUEUE_TRIES: "5"', text)
        self.assertIn('if [ "$(state)" = "QUEUED" ]; then', push)
        self.assertEqual(push.count("kaggle kernels delete"), 1)
        self.assertIn("RUNNING|COMPLETE)", push)            # only a run that really started ends the retries
        # CPU fallback after the GPU tries: the queued GPU run is dropped first, then the CPU notebook is pushed
        tail = push.split("Kaggle did not start the GPU run", 1)[1]
        self.assertLess(tail.index("drop_queued"), tail.index("push_kernel build/kernel_cpu"))
        build = next(st for st in steps if st.get("name") == "Build kernel")["run"]
        self.assertIn("--out build/kernel_cpu --cpu", build)
        # while the CPU run is queued or running, no other run starts
        watch_run = steps[watch]["run"]
        self.assertIn("KernelWorkerStatus\\.(RUNNING|QUEUED)", watch_run)
        self.assertIn('echo "go=false"', watch_run)
        self.assertIn("cpu_test", wf[True]["workflow_dispatch"]["inputs"]["action"]["options"])

    def test_factory_workflows_are_gated_and_light(self):
        for name in ("weekly_kaggle_trigger.yml", "daily_youtube_publisher.yml"):
            wf = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
            job = next(iter(wf["jobs"].values()))
            self.assertTrue(job["if"].startswith("vars.FACTORY_ENABLED != 'false'"))  # on unless switched off
            # the trigger may wait up to 5 x 5 minutes for Kaggle to start a queued run
            self.assertLessEqual(job["timeout-minutes"], 42 if name.startswith("weekly") else 20)
            text = (ROOT / ".github" / "workflows" / name).read_text()
            self.assertNotIn("${{ inputs.", "\n".join(l for l in text.splitlines() if l.strip().startswith("run:")))
            self.assertNotIn("echo $", text)


class TestFactoryV2(unittest.TestCase):
    """Kimi K3 routing, retention guard, dead air, visual router, planner versioning."""

    def setUp(self):
        self.ch = config.load_channels()
        self.fac = config.load_factory()

    # ---------------------------------------------------------------- llm_router / Kimi K3
    def _nim(self, responses):
        calls, sleeps = [], []

        class Resp:
            def __init__(self, status, payload=None, headers=None):
                self.status_code, self._p, self.headers = status, payload or {}, headers or {}
                self.text = json.dumps(self._p)

            def json(self):
                return self._p

        class Session:
            def get(self, url, **kw):
                return Resp(200, {"data": [{"id": "moonshotai/kimi-k3"}, {"id": "openai/gpt-oss-120b"}]})

            def post(self, url, json=None, **kw):
                calls.append(dict(json))
                status, payload, headers = responses.pop(0)
                return Resp(status, payload, headers)

        cfg = dict(self.fac["llm"]["nvidia"])
        with mock.patch.dict(os.environ, {"NVIDIA_API_KEY": "test-key"}):
            nim = llm.NvidiaNIM(cfg, ["gpt-oss"], session=Session(), sleep=sleeps.append)
        return nim, calls, sleeps

    def test_kimi_k3_requests_never_carry_sampling_params(self):
        ok = (200, {"choices": [{"message": {"content": '{"a": 1}'}, "finish_reason": "stop"}]}, {})
        nim, calls, _ = self._nim([ok])
        self.assertEqual(nim.models[0], "moonshotai/kimi-k3")
        self.assertEqual(llm.extract_json(nim.complete("sys", "prompt", 0.9)), {"a": 1})
        body = calls[0]
        for banned in ("temperature", "top_p", "seed"):
            self.assertNotIn(banned, body)
        self.assertEqual(body["max_completion_tokens"], self.fac["llm"]["nvidia"]["max_completion_tokens"])
        self.assertEqual(self.fac["llm"]["providers"][0], "nvidia")
        # the owner's Claude subscription writes scripts; Kimi K3 is the first fallback
        self.assertEqual(self.fac["llm"]["routing"]["script"][:2], ["claude_cli", "nvidia"])
        self.assertEqual(self.fac["llm"]["routing"]["topics"][0], "claude_cli")
        for quick in ("scene", "fact_check"):   # a hanging NVIDIA call must not hold these up
            self.assertEqual(self.fac["llm"]["routing"][quick][-1], "nvidia")

    def test_hindi_prompt_tokenizer_falls_back_to_sentencepiece_load(self):
        from kaggle_pipeline import hindi_tts_worker as w
        calls = []

        class Auto:
            @staticmethod
            def from_pretrained(name, **kw):
                calls.append(kw)
                if not kw:
                    raise ImportError("cannot import name 'runtime_version' from 'google.protobuf'")
                return "tok"
        self.assertEqual(w.prompt_tokenizer(Auto, "ai4bharat/indic-parler-tts"), "tok")
        self.assertEqual(calls, [{}, {"use_fast": False, "legacy": True}])

    def test_manim_failure_reports_the_exception_line(self):
        from kaggle_pipeline.manim_renderer import error_line
        boxed = ("╭──── Traceback ────╮\n│ 205 │   return tree      │\n╰───────────────────╯\n"
                 "KeyError: 'nodes'\n")
        self.assertEqual(error_line(boxed), "KeyError: 'nodes'")
        self.assertEqual(error_line("just some text\nlast words"), "last words")
        self.assertEqual(error_line(""), "no output")

    def test_parallel_manim_segments_get_their_own_media_folder(self):
        """Segments render at the same time; one shared media folder let them overwrite each other's
        partial clips (uncached_00000.mp4), which failed Study videos on Kaggle."""
        from kaggle_pipeline import manim_renderer as mr
        dirs = []

        def fake_run(cmd, **kw):
            media = Path(cmd[cmd.index("--media_dir") + 1])
            dirs.append(media)
            name = cmd[cmd.index("-o") + 1]
            (media / "videos").mkdir(parents=True)
            (media / "videos" / f"{name}.mp4").write_bytes(b"x")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(mr.subprocess, "run", side_effect=fake_run):
            outs = [mr.render_segment({"index": i, "path": str(Path(tmp) / f"j{i}.json")}, 1080, 1920, 30, Path(tmp))
                    for i in (0, 1)]
            self.assertEqual(len(set(dirs)), 2)
            self.assertTrue(all(o.exists() for o in outs))

    def test_short_pulse_groups_any_mobject(self):
        """The Shorts emphasis pulse wraps everything on screen; VGroup rejects non-vector mobjects."""
        src = (ROOT / "kaggle_pipeline" / "manim_scenes" / "topic_scene.py").read_text()
        pulse = src[src.index("def pulse"):src.index("def wait_until")]
        self.assertIn("Group(*content)", pulse)
        self.assertNotIn("VGroup(*content)", pulse)

    def test_topic_ideas_are_routed_as_topics(self):
        seen = []

        class Routed:
            def json(self, system, prompt, temperature=None, task=None):
                seen.append(task)
                return {"topics": ["Why do onions make you cry"]}
        out = se.pick_topics(self.ch["english"], 1, [], llm=Routed(), seed="w")
        self.assertEqual(seen, ["topics"])
        self.assertIn("Why do onions make you cry", out)
        self.assertNotEqual(self.fac["llm"]["routing"]["fact_check"][0], "claude_cli")  # independent checker

    def test_claude_cli_takes_its_settings_from_factory_yaml(self):
        with mock.patch.object(llm.secret_store, "get", return_value="tok"), \
                mock.patch.object(llm.secret_store, "export_to_env"), \
                mock.patch.object(llm.shutil, "which", return_value="/usr/bin/claude"):
            c = llm._FACTORY["claude_cli"]({"claude_cli": {"model": "opus", "max_calls": 7, "timeout_seconds": 90}}, [])
            d = llm._FACTORY["claude_cli"]({}, [])
        self.assertEqual((c.models, c.max_calls, c.timeout), (["opus"], 7, 90))
        self.assertEqual((d.models, d.max_calls, d.timeout), (["sonnet"], llm.ClaudeCLI.max_calls, 300))

    def test_kimi_k3_retries_rate_limits_with_retry_after(self):
        ok = (200, {"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]}, {})
        nim, calls, sleeps = self._nim([(429, {}, {"Retry-After": "7"}), (503, {}, {}), ok])
        self.assertEqual(llm.extract_json(nim.complete("s", "p", 0.5)), {"ok": True})
        self.assertEqual(len(calls), 3)
        self.assertIn(7.0, sleeps)
        long = (200, {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}, {})
        nim2, calls2, _ = self._nim([long, ok])
        nim2.complete("s", "p", 0.5)
        self.assertGreater(calls2[1]["max_completion_tokens"], calls2[0]["max_completion_tokens"])
        nim3, _, _ = self._nim([(401, {}, {})])
        with self.assertRaises(llm.LLMUnavailable):
            nim3.complete("s", "p", 0.5)
        self.assertTrue(nim3.down)

    def test_slow_nvidia_gives_up_within_its_call_budget(self):
        """A slow Kimi endpoint must not stall the batch: one call gets call_budget_seconds, then NVIDIA rests."""
        timeout = (504, {}, {})
        nim, calls, _ = self._nim([timeout] * 20)
        now = [0.0]
        nim.clock = lambda: now[0]
        nim.limiter.wait = lambda: now.__setitem__(0, now[0] + 280)   # every attempt costs ~a 300 s timeout
        self.assertEqual((nim.call_budget, nim.cooldown), (600, 900))
        with self.assertRaises(llm.LLMUnavailable) as ctx:
            nim.complete("s", "p", 0.5)
        self.assertIn("no answer within 600s", str(ctx.exception))
        self.assertLessEqual(len(calls), 3)                    # not 2 models x 6 attempts
        with self.assertRaises(llm.LLMUnavailable) as ctx:       # resting: the router goes straight to Gemini
            nim.complete("s", "p", 0.5)
        self.assertIn("resting", str(ctx.exception))
        n = len(calls)
        now[0] += 901
        ok = (200, {"choices": [{"message": {"content": '{"ok": 1}'}, "finish_reason": "stop"}]}, {})
        nim.limiter.wait = lambda: None
        nim.http = type("S", (), {"post": lambda self, url, json=None, **kw: type("R", (), {
            "status_code": 200, "headers": {}, "json": lambda self: ok[1]})()})()
        self.assertEqual(llm.extract_json(nim.complete("s", "p", 0.5)), {"ok": 1})   # back after the rest
        self.assertEqual(len(calls), n)
        self.assertEqual(nim.slow_calls, 0)                    # an answer resets the count
        # two slow calls in a row: off for the rest of the session
        nim.http = type("S", (), {"post": lambda self, url, json=None, **kw: type("R", (), {
            "status_code": 504, "headers": {}, "json": lambda self: {}})()})()
        nim.limiter.wait = lambda: now.__setitem__(0, now[0] + 280)
        for _ in range(2):
            now[0] = max(now[0], nim.rest_until) + 1
            with self.assertRaises(llm.LLMUnavailable):
                nim.complete("s", "p", 0.5)
        self.assertIn("2 calls in a row", nim.down)

    def test_rate_limiter_keeps_40_per_minute(self):
        now = [0.0]
        waits = []

        def sleep(s):
            waits.append(s)
            now[0] += s
        lim = llm.RateLimiter(40, clock=lambda: now[0], sleep=sleep)
        for _ in range(41):
            lim.wait()
        self.assertGreaterEqual(now[0], 40 * 1.5 - 1e-6)   # spaced 1.5 s apart, 41st call after a minute

    def test_router_orders_providers_per_task(self):
        class P:
            def __init__(self, name):
                self.name, self.down = name, ""
        r = llm.Router.__new__(llm.Router)
        r.cfg = {"providers": ["nvidia", "gemini", "groq"], "routing": {"fact_check": ["gemini", "nvidia"]}}
        r.providers = [P("nvidia"), P("gemini"), P("groq")]
        self.assertEqual([p.name for p in r.order("script")], ["nvidia", "gemini", "groq"])
        self.assertEqual([p.name for p in r.order("fact_check")], ["gemini", "nvidia", "groq"])

    # ---------------------------------------------------------------- retention guard
    def test_guard_rewrites_filler_hooks_or_rejects_them(self):
        f = rg.settings(self.fac)["filler_openers"]
        self.assertEqual(rg.strip_filler("Did you know ice floats on water?", f), "Ice floats on water?")
        self.assertEqual(rg.strip_filler("Hello everyone! Ice should sink.", f), "Ice should sink.")
        self.assertIsNone(rg.strip_filler("Today we'll learn why ice floats.", f))
        self.assertIsNone(rg.strip_filler("Welcome back to the channel", f))
        self.assertEqual(rg.strip_filler("Ice should sink.", f), "Ice should sink.")
        self.assertEqual(rg.filler_opener("क्या आप जानते हैं कि बर्फ तैरती है?", f), "क्या आप जानते हैं")

    def test_guard_enforces_hook_text_loop_bridge_and_keywords(self):
        ch = self.ch["english"]
        s = fixture("english_short", ch)
        self.assertTrue(rg.check_script(s, ch, self.fac).ok)
        bad = json.loads(json.dumps(s))
        bad["beats"][0]["text"] = "Did you know ice should sink?"
        for k in ("on_screen_hook_text", "loop_bridge"):
            bad.pop(k)
        bad["on_screen_hook_text"] = "this is far too many words on screen"
        bad["title"] = "This Is Why Water Is So Strange And Ice Floats Up"
        bad["description"] = "Water is weird. Ice floats because of hydrogen bonds."
        errs = rg.check_script(bad, ch, self.fac).errors
        for needle in ("filler", "on_screen_hook_text", "loop_bridge", "Title opens vaguely", "front-load",
                       "first sentence"):
            self.assertTrue(any(needle in e for e in errs), (needle, errs))
        fixed = rg.enforce(bad, ch, self.fac, log=lambda *_: None)
        self.assertEqual(fixed.script["beats"][0]["text"], "Ice should sink?")
        self.assertLessEqual(len(fixed.script["on_screen_hook_text"].split()), 6)
        self.assertTrue(fixed.script["loop_bridge"])
        self.assertTrue(fixed.script["description"].lower().startswith("ice floats"))
        self.assertFalse(fixed.ok)   # the vague, keyword-less title still needs the writer
        self.assertTrue(all("Title" in e for e in fixed.errors), fixed.errors)

    def test_guard_tightens_long_scripts_and_rejects_over_42s(self):
        ch = self.ch["english"]
        s = fixture("english_short", ch)
        long = json.loads(json.dumps(s))
        extra = {"role": "curiosity", "text": " ".join(["more words about ice and water"] * 4),
                 "visual": s["beats"][2]["visual"], "sfx": "none"}
        long["beats"][2:2] = [extra, dict(extra)]
        self.assertGreater(rg.estimate_seconds(long, ch), 42)
        self.assertTrue(any("Too long" in e for e in rg.check_script(long, ch, self.fac).errors))
        res = rg.enforce(long, ch, self.fac, log=lambda *_: None)
        self.assertLessEqual(res.estimate, 40.0 + 1e-6)
        self.assertTrue(res.ok, res.errors)
        self.assertTrue(any("tighten" in f for f in res.fixes))
        silly = json.loads(json.dumps(s))
        silly["beats"][1]["text"] = " ".join(["stakes"] * 120)   # nothing safe to drop
        self.assertFalse(rg.enforce(silly, ch, self.fac, log=lambda *_: None).ok)

    def test_tighten_never_drops_a_short_below_its_minimum(self):
        ch = self.ch["english"]
        s = fixture("english_short", ch)
        lo = rg.limits(ch, "short")[0]
        out, _ = rg.tighten(s, ch, target=1.0, factory=self.fac)   # an impossible target
        self.assertGreaterEqual(rg.estimate_seconds(out, ch, self.fac), lo)

    def test_slightly_short_narration_is_slowed_not_thrown_away(self):
        import numpy as np
        from kaggle_pipeline import audio_utils, tts_engine
        with tempfile.TemporaryDirectory() as tmp:
            sr = tts_engine.SR
            wav = Path(tmp) / "narration.wav"
            audio_utils.write_wav(wav, (0.2 * np.sin(np.arange(25 * sr) / sr * 2 * np.pi * 200)).astype(np.float32), sr)
            timing = {"duration": 25.0, "segments": [{"start": 0.0, "end": 25.0}], "words": [{"start": 24.0, "end": 25.0}]}
            out = tts_engine.speed_up(Path(tmp), timing, 25.0 / 28)       # asks 10.7% slower: capped at 8%
            self.assertEqual(out["tempo"], 0.92)
            self.assertAlmostEqual(out["duration"], 25.0 / 0.92, delta=0.1)
            self.assertAlmostEqual(out["words"][0]["end"], 25.0 / 0.92, delta=0.01)

    def test_assembled_short_has_no_pause_the_render_check_would_flag(self):
        """A quiet line's soft tail is silence against the whole narration: squeeze it there too."""
        import numpy as np
        from kaggle_pipeline import tts_engine
        sr = tts_engine.SR
        t = np.arange(int(1.0 * sr)) / sr
        loud = (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        # a quiet line (peak 0.1) whose soft 0.5 s tail is speech by its own measure (rms 0.006 >
        # 0.004) but silence against the whole narration (threshold 4% of the 0.5 peak = 0.02)
        quiet = np.concatenate([(0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32),
                                (0.0085 * np.sin(2 * np.pi * 220 * t[:int(0.5 * sr)])).astype(np.float32)])
        ch = self.ch["hindi"]
        audio, segs = tts_engine.assemble([quiet, loud, loud], ["hook", "curiosity", "payoff"], ["a", "b", "c"], ch,
                                          -16.0, -1.5, kind="short", retention=self.fac.get("retention"))
        rep = rg.pause_report(audio, sr)
        self.assertLessEqual(rep["longest_pause"], rg.settings(self.fac)["max_pause_seconds"] + 0.08)
        self.assertTrue(all(a["end"] <= b["start"] for a, b in zip(segs, segs[1:])))
        self.assertLessEqual(segs[-1]["end"], len(audio) / sr)

    def test_dead_air_is_compressed(self):
        import numpy as np
        sr = 24000
        tone = (0.3 * np.sin(np.arange(int(0.5 * sr)) / sr * 2 * np.pi * 220)).astype(np.float32)
        gap = np.zeros(int(0.9 * sr), np.float32)
        audio = np.concatenate([np.zeros(int(0.6 * sr), np.float32), tone, gap, tone, np.zeros(int(0.7 * sr), np.float32)])
        before = rg.pause_report(audio, sr)
        self.assertGreater(before["longest_pause"], 0.8)
        out, cuts = rg.compress_dead_air(audio, sr, max_pause=0.25, edge=0.05)
        after = rg.pause_report(out, sr)
        self.assertLessEqual(after["longest_pause"], 0.27)
        self.assertLessEqual(after["leading"], 0.07)
        self.assertLessEqual(after["trailing"], 0.07)
        self.assertAlmostEqual(len(out) / sr, 0.05 + 0.5 + 0.25 + 0.5 + 0.05, delta=0.03)
        self.assertAlmostEqual(rg.remap_time(1.2, cuts), 0.05 + 0.5 + 0.1, delta=0.03)
        with tempfile.TemporaryDirectory() as tmp:   # whole-pipeline: narration has no pause over the cap
            s = fixture("english_short", self.ch["english"])
            t = tts_engine.synthesize(s, self.ch["english"], self.fac, Path(tmp), dry_run=True)
            wav, sr2 = tts_engine.audio_utils.read_wav(Path(tmp) / "narration.wav")
            res = rg.check_render(s, t, self.ch["english"], self.fac, audio=wav, sr=sr2,
                                  shots=vr.plan_shots(s, t, self.ch["english"]))
            self.assertTrue(res.ok, res.errors)

    def test_render_check_rejects_slow_shots_and_missing_hook_text(self):
        s = fixture("english_short", self.ch["english"])
        timing = {"duration": 36.0, "segments": [], "words": []}
        shots = [{"start": 0, "end": 2.0}, {"start": 2.0, "end": 6.5}, {"start": 6.5, "end": 36.0}]
        s.pop("on_screen_hook_text")
        errs = rg.check_render(s, timing, self.ch["english"], self.fac, shots=shots).errors
        self.assertTrue(any("on_screen_hook_text" in e for e in errs))
        self.assertTrue(any("must change every" in e for e in errs))
        self.assertTrue(any("over the 42s" in e for e in rg.check_render(
            s, {**timing, "duration": 44.0}, self.ch["english"], self.fac).errors))

    # ---------------------------------------------------------------- visuals
    def test_parallax_frames_move_with_depth_and_particles(self):
        import numpy as np
        h, w = 64, 36
        img = (np.random.default_rng(1).uniform(0, 255, (h, w, 3))).astype(np.uint8)
        depth = vr.heuristic_depth(h, w)
        frames = list(vr.parallax_frames(img, depth, 6, "push_in", "embers", seed=3, fps=30))
        self.assertEqual(len(frames), 6)
        self.assertEqual(frames[0].shape, (h, w, 3))
        self.assertGreater(float(np.abs(frames[-1].astype(int) - frames[0].astype(int)).mean()), 1.0)
        for m in vr.MOTIONS:
            z, dx, dy = vr.camera_at(m, 0.5)
            self.assertTrue(0.9 < z < 1.2 and abs(dx) < 0.1 and abs(dy) < 0.1)
        with self.assertRaises(ValueError):
            vr.load_depth_model("depth-anything/Depth-Anything-V2-Large-hf")   # CC-BY-NC

    @unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
    def test_parallax_clip_renders_without_a_gpu(self):
        from PIL import Image
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "key.png"
            Image.fromarray(np.full((96, 54, 3), 120, np.uint8)).save(key)
            out = vr.render_parallax(key, Path(tmp) / "c.mp4", 1.0, 30, (54, 96), "pan_left", "dust", 1,
                                     use_model=False, log=lambda *_: None, crf=35)
            dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                  str(out)], capture_output=True, text=True, check=True).stdout
            self.assertAlmostEqual(float(dur), 1.0, delta=0.1)

    def test_scene_director_output_is_validated(self):
        ch = blender_template(self.ch["english"])
        s = fixture("english_short", ch)

        class FakeLLM:
            def __init__(self, reply):
                self.reply = reply

            def json(self, system, prompt, temperature=None, task=None):
                assert task == "scene"
                return self.reply
        good = {"palette": "cool_dusk", "beats": [{"shots": [{"camera": "orbit", "hero": "ice", "mode": "blender_3d",
                                                              "motion": "rise", "particles": "snow"}]}
                                                  for _ in s["beats"]]}
        scene = vr.direct_scene(FakeLLM(good), s, ch, log=lambda *_: None)
        self.assertIsNotNone(scene)
        self.assertLessEqual(sum(sh["mode"] == "blender_3d" for b in scene["beats"] for sh in b["shots"]), 3)
        self.assertIsNone(vr.direct_scene(FakeLLM({"beats": [{"shots": []}]}), s, ch, log=lambda *_: None))
        with tempfile.TemporaryDirectory() as tmp:
            t = tts_engine.synthesize(s, ch, self.fac, Path(tmp), dry_run=True)
        shots = vr.plan_shots(s, t, ch, scene)
        self.assertEqual(shots[1]["particles"], "snow")
        self.assertEqual(rg.check_shots(shots, (2.0, 3.0), total=t["duration"]), [])

    def test_gpu_slot_keeps_one_heavy_model(self):
        from kaggle_pipeline import gpu
        slot = gpu.ModelSlot(log=lambda *_: None)
        slot.get("depth", lambda: object())
        slot.get("whisper", lambda: object())
        self.assertEqual(set(slot.models), {"depth", "whisper"})
        slot.get("ltx", lambda: object(), heavy=True)
        self.assertEqual(set(slot.models), {"ltx"})
        slot.get("depth", lambda: object())
        self.assertEqual(set(slot.models), {"depth"})
        self.assertEqual(gpu.DTYPE_NAME, "float16")

    def test_hook_text_overlay_is_burned_in(self):
        ass = captions.build_ass([{"word": "ice", "start": 0.05, "end": 0.4, "segment": 0}],
                                 self.ch["english"]["captions"], 1080, 1920, "short", 36.0, "Ice should sink")
        hook = [ln for ln in ass.splitlines() if ln.startswith("Dialogue: 1")]
        self.assertEqual(len(hook), 1)
        self.assertIn("0:00:00.00,0:00:02.00,Hook", hook[0])
        self.assertIn("ICE SHOULD SINK", hook[0])
        long = captions.build_ass([], self.ch["study"]["captions"], 1920, 1080, "long", 600.0, "Rate limiter")
        self.assertNotIn("Dialogue: 1", long)

    # ---------------------------------------------------------------- runner plumbing
    def test_changed_plan_version_replans_unstarted_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(dry_run=True, llm=False, preview=False, week="2027-W02", channels="english,hindi,study",
                                      limit=None, hours=None, out=tmp, replan=False, setup=False, verbose=False,
                                      gpu_budget_minutes=90)
            batch = runner.Batch(args)
            self.assertAlmostEqual(batch.guard.budget, 90 * 60)
            items = batch.plan()
            old = [dict(i, focus="old focus") for i in items] + [{**items[-1], "id": "2027-w02-study-short-5"}]
            batch.ckpt.data.update(plan=old, plan_version=1)
            batch.ckpt.mark(old[0]["id"], "script")
            batch.ckpt.data["items"].setdefault(old[1]["id"], {"stages": {}})
            new = batch.plan()
            self.assertEqual(len(new), 33)
            self.assertEqual(new[0]["focus"], "old focus")     # started: kept as it was
            self.assertNotEqual(new[1].get("focus"), "old focus")
            self.assertEqual(batch.ckpt.data["plan_version"], self.fac["quality"]["plan_version"])
            batch.ckpt.reset(old[0]["id"], "script")
            self.assertFalse(batch.ckpt.done(old[0]["id"], "script"))

    def test_cpu_session_uses_lighter_visuals_and_its_own_budget(self):
        from kaggle_pipeline import visual_router
        with tempfile.TemporaryDirectory() as tmp:
            base = dict(dry_run=True, llm=False, preview=False, week="2027-W02", channels=None, limit=None,
                        hours=None, out=tmp, replan=False, setup=False, verbose=False, gpu_budget_minutes=None)
            gpu_b = runner.Batch(argparse.Namespace(**base))
            cpu_b = runner.Batch(argparse.Namespace(**base, cpu=True, timing_test=False))
            prof = config.cpu_profile(self.fac)
            self.assertTrue(prof["enabled"])
            self.assertAlmostEqual(cpu_b.guard.budget, prof["time_budget_hours"] * 3600)   # not the 9 h GPU budget
            self.assertEqual(cpu_b.channels["hindi"], gpu_b.channels["hindi"])           # stick figures: unchanged
            for name in ("english",):
                vis, bl = cpu_b.channels[name]["visuals"], cpu_b.channels[name]["blender"]
                self.assertEqual(vis["allowed_modes"], ["parallax_25d"])
                self.assertEqual((vis["still_samples"], bl["samples"]), (16, 8))
                self.assertFalse((vis.get("ai_video_hook") or {}).get("enabled"))
                # the scene director or beat_modes may ask for an animated Cycles shot: a CPU session draws 2.5D
                self.assertEqual(visual_router.mode_for("hook", {"mode": "blender_3d"}, {}, vis, 0.0), "parallax_25d")
                self.assertEqual(visual_router.mode_for("hook", {}, {}, blender_template(gpu_b.channels[name])["visuals"],
                                                        0.0), "blender_3d")
                self.assertEqual(visual_router.mode_for("hook", {}, {}, gpu_b.channels[name]["visuals"], 0.0),
                                 "parallax_25d")   # AI pictures: no animated 3D-prop shots
            self.assertEqual(cpu_b.channels["study"], gpu_b.channels["study"])           # Manim: unchanged
            self.assertEqual(config.load_channels()["english"]["visuals"]["beat_modes"]["hook"], "blender_3d")
            item = gpu_b.plan()[0]
            ch = item["channel"]
            self.assertGreater(cpu_b.estimate(item, cpu_b.channels[ch]), gpu_b.estimate(item, gpu_b.channels[ch]))

    def test_cpu_timing_test_schedules_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = runner.main(["--dry-run", "--cpu", "--timing-test", "--week", "2030-W01",
                                "--channels", "english,hindi", "--limit", "3", "--out", tmp])
            self.assertEqual(code, 0)
            drive = drive_sync.LocalDrive(Path(tmp) / "drive")
            self.assertIsNone(drive.read_json("weeks/2030-W01", "weekly_manifest.json"))   # publisher sees nothing
            self.assertFalse((drive.read_json("state", "history.json") or {}).get("topics"))
            summary = drive.read_json("state/2030-W01", "summary.json")
            self.assertEqual((summary["device"], summary["timing_test"], summary["failures"]), ("cpu", True, 0))
            self.assertEqual(len(summary["items"]), 3)
            self.assertTrue(all("seconds" in i for i in summary["items"]))
            modes = {s["mode"] for f in Path(tmp).rglob("shots.json") for s in json.loads(f.read_text())}
            self.assertEqual(modes, {"parallax_25d"})

    def test_second_daily_slot_keeps_started_item_by_slot(self):
        """Going from 1 to 2 Shorts a day renumbers ids; a started item keeps its slot and id, nothing collides."""
        with tempfile.TemporaryDirectory() as tmp:
            args = argparse.Namespace(dry_run=True, llm=False, preview=False, week="2027-W02", channels=None,
                                      limit=None, hours=None, out=tmp, replan=False, setup=False, verbose=False,
                                      gpu_budget_minutes=None)
            batch = runner.Batch(args)
            items = batch.plan()
            en = [i for i in items if i["channel"] == "english"]
            self.assertEqual(len(en), 14)
            self.assertEqual(len([i for i in items if i["channel"] == "hindi"]), 14)
            tue_1600 = en[2]                                   # Mon 16:00, Mon 20:00, Tue 16:00
            # the old one-a-day plan called Tuesday's Short "short-2", and it had started
            old_item = dict(tue_1600, id="2027-w02-english-short-2", topic="old topic")
            batch.ckpt.data.update(plan=[old_item], plan_version=2)
            batch.ckpt.mark(old_item["id"], "script")
            new = batch.plan()
            ids = [i["id"] for i in new]
            self.assertEqual(len(ids), len(set(ids)))
            kept = next(i for i in new if i["id"] == "2027-w02-english-short-2")
            self.assertEqual((kept["publish_at"], kept["topic"]), (tue_1600["publish_at"], "old topic"))
            self.assertIn("2027-w02-english-short-2-r", ids)    # Monday 20:00 got a fresh id
            self.assertNotIn("2027-w02-english-short-3", [i["id"] for i in new if i["publish_at"] == tue_1600["publish_at"]
                                                           and i["channel"] == "english"])

    def test_validate_configs_guards_the_spec(self):
        bad_ch = json.loads(json.dumps(self.ch))
        bad_ch["english"]["visuals"]["depth_model"] = "depth-anything/Depth-Anything-V2-Large-hf"
        bad_ch["hindi"]["video"]["max_seconds"] = 55
        bad_fac = json.loads(json.dumps(self.fac))
        bad_fac["llm"]["nvidia"]["temperature"] = 0.7
        with mock.patch.object(config, "load_channels", return_value=bad_ch), \
                mock.patch.object(config, "load_factory", return_value=bad_fac):
            errs = runner.validate_configs()
        self.assertTrue(any("CC-BY-NC" in e for e in errs))
        self.assertTrue(any("hindi: Shorts must be 28-40" in e for e in errs))
        self.assertTrue(any("must not receive temperature" in e for e in errs))

    def test_study_short_description_leads_with_keyword_and_cta(self):
        ch = self.ch["study"]
        s = fixture("study_rate_limiter_short", ch, "short")
        s["cta"] = "Full Rate Limiter lesson on the channel."
        slot = next(x for x in mf.plan_slots(ch, "2027-W02") if x["kind"] == "short")
        it = mf.make_item(ch, slot, s, drive_file_id="f", duration=34)
        self.assertTrue(it["description"].lower().startswith("the token bucket"))
        self.assertIn("Full Rate Limiter lesson", it["description"])
        self.assertNotIn("Chapters:", it["description"])


if __name__ == "__main__":
    unittest.main()


class TestPausedChannels(unittest.TestCase):
    """factory.yaml paused_channels: the Kaggle factory skips those channels' items unless named with --channels."""

    def test_paused_study_items_are_not_made_or_pending(self):
        from types import SimpleNamespace
        from kaggle_pipeline import runner
        self.assertIn("study", config.load_factory().get("paused_channels") or [])
        items = [{"id": "a", "channel": "english"}, {"id": "b", "channel": "study"}, {"id": "c", "channel": "hindi"}]
        b = runner.Batch.__new__(runner.Batch)
        b.factory = {"paused_channels": ["study"]}
        b._plan = lambda: items
        b.args = SimpleNamespace(channels=None)
        self.assertEqual([i["id"] for i in b.plan()], ["a", "c"])
        b.args = SimpleNamespace(channels="study")          # named explicitly: made
        self.assertEqual([i["id"] for i in b.plan()], ["a", "b", "c"])
        b.factory = {}
        b.args = SimpleNamespace(channels=None)
        self.assertEqual(len(b.plan()), 3)

    def test_w01_system_design_study_is_held(self):
        hold = config.load_factory()["publisher"]["hold"]
        self.assertIn("2027-W01/study", hold)


class TestSharedWeekState(unittest.TestCase):
    """Kaggle (English, Hindi) and the GitHub Study runners share one week plan and progress file on Drive."""

    def test_a_study_only_plan_gets_the_other_channels_planned(self):
        from types import SimpleNamespace
        from kaggle_pipeline import runner
        b = runner.Batch.__new__(runner.Batch)
        b.factory = {"quality": {"plan_version": 3}}
        b.channels = {"english": {}, "hindi": {}, "study": {}}
        saved = [{"id": "w-study-long-1", "channel": "study", "publish_at": "2027-01-11T17:00:00Z"}]
        b.ckpt = SimpleNamespace(data={"plan": list(saved), "plan_version": 3}, save=lambda: None)
        b.args = SimpleNamespace(channels=None, replan=False)
        b.log = lambda *_: None
        asked = []

        def fresh(channels=None):
            asked.append(channels)
            return [{"id": f"w-{c}-short-1", "channel": c, "publish_at": "2027-01-11T13:00:00Z"} for c in channels]
        b.fresh_plan = fresh
        items = b._plan()
        self.assertEqual(asked, [["english", "hindi"]])
        self.assertEqual({i["channel"] for i in items}, {"english", "hindi", "study"})
        self.assertEqual(items[-1]["id"], "w-study-long-1")          # publish order
        asked.clear()
        b.args = SimpleNamespace(channels="study", replan=False)    # the Study runners: nothing else is planned
        b.ckpt.data["plan"] = list(saved)
        self.assertEqual(b._plan(), saved)
        self.assertEqual(asked, [])

    def test_saving_merges_with_the_drive_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = {"items": {"study-1": {"stages": {"upload": {"done": True}}, "updated": 200.0},
                                "eng-1": {"stages": {"script": {"done": True}}, "updated": 50.0}},
                      "plan": [{"id": "study-1", "publish_at": "2027-01-11T17:00:00Z"}]}
            pushed = []
            ck = checkpoint.Checkpoint(Path(tmp) / "p.json", push=pushed.append, pull=lambda: remote)
            ck.data["plan"] = [{"id": "eng-1", "publish_at": "2027-01-10T08:00:00Z"}]
            ck.data["items"]["study-1"] = {"stages": {"script": {"done": True}}, "updated": 100.0}   # stale copy
            ck.mark("eng-1", "audio")
            out = pushed[-1]
            self.assertTrue(out["items"]["study-1"]["stages"]["upload"]["done"])   # the newer remote record wins
            self.assertIn("audio", out["items"]["eng-1"]["stages"])                # my newer record wins
            self.assertEqual([i["id"] for i in out["plan"]], ["eng-1", "study-1"])
            self.assertNotIn("upload", ck.data["items"]["study-1"]["stages"])      # local state is not rewritten

    def test_a_reset_is_not_undone_by_the_drive_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = {"items": {"x": {"stages": {"script": {"done": True}, "audio": {"done": True}}, "updated": 10.0}}}
            pushed = []
            ck = checkpoint.Checkpoint(Path(tmp) / "p.json", push=pushed.append, pull=lambda: remote, initial=remote)
            ck.reset("x", "script")
            self.assertEqual(pushed[-1]["items"]["x"]["stages"], {})
