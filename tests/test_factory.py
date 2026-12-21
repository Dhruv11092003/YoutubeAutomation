"""Offline tests for the Kaggle content factory and the daily publisher (no GPU, no network)."""
import argparse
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

from kaggle_pipeline import (captions, checkpoint, config, drive_sync, llm, manifest as mf, oauth,  # noqa: E402
                             runner, schemas, script_engine as se, secret_store, tts_engine)

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "kaggle_pipeline" / "fixtures"
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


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
        self.assertEqual(len(en), 7)
        self.assertEqual(len(hi), 7)
        self.assertEqual(mf.iso(en[0]["publish_at"]), "2027-01-11T16:00:00-05:00")
        self.assertEqual(mf.iso(hi[0]["publish_at"]), "2027-01-11T20:00:00+05:30")
        self.assertEqual([s["kind"] for s in st].count("long"), 1)
        self.assertEqual([s["kind"] for s in st].count("short"), 5)
        long_slot = next(s for s in st if s["kind"] == "long")
        self.assertEqual(mf.iso(long_slot["publish_at"]), "2027-01-16T11:00:00-05:00")
        dst = mf.plan_slots(self.ch["english"], "2027-W11")  # US daylight time from 14 March 2027
        self.assertTrue(mf.iso(dst[0]["publish_at"]).endswith("-04:00"))
        self.assertEqual(len({s["id"] for s in en + hi + st}), 20)

    def test_target_week_is_the_next_monday(self):
        sat = datetime(2026, 12, 26, 2, 17, tzinfo=timezone.utc)
        sun = datetime(2026, 12, 27, 2, 17, tzinfo=timezone.utc)
        mon = datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)
        self.assertEqual(mf.target_week(sat), "2026-W53")
        self.assertEqual(mf.target_week(sun), "2026-W53")
        self.assertEqual(mf.target_week(mon), "2027-W01")

    def test_study_curriculum_rotates_tracks_and_skips_done(self):
        cur = config.load_curriculum()
        tracks = [se.plan_study_week(cur, w, [])["track"] for w in ("2027-W01", "2027-W02", "2027-W03", "2027-W04")]
        self.assertEqual(tracks, ["system_design", "dsa", "ml", "system_design"])
        first = se.plan_study_week(cur, "2027-W01", [])
        self.assertEqual(first["id"], "sd_rate_limiter")
        self.assertEqual(se.plan_study_week(cur, "2027-W01", ["sd_rate_limiter"])["id"], "sd_load_balancer")


class TestScripts(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()

    def test_fixtures_pass_schema_score_and_length(self):
        cases = [("english_short", "english", "short"), ("hindi_short", "hindi", "short"),
                 ("study_rate_limiter_long", "study", "long"), ("study_rate_limiter_short", "study", "short")]
        for name, chan, kind in cases:
            with self.subTest(name=name):
                ch = self.ch[chan]
                s = fixture(name, ch, kind)
                self.assertEqual(se.validate_script(s), [])
                score, notes = se.score_retention(s, ch)
                self.assertGreaterEqual(score, 7.0, notes)
                spec = config.video_spec(ch, kind)
                est = se.estimate_seconds(s, ch["script"]["words_per_second"],
                                          ch["script"].get("pause_before_reveal", 0) if kind == "long" or chan == "study" else 0)
                self.assertTrue(spec["min_seconds"] <= est <= spec["max_seconds"], (name, est))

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
        ch = self.ch["study"]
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

    def test_extract_json_tolerates_fences_and_prose(self):
        self.assertEqual(llm.extract_json('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(llm.extract_json('Sure! Here it is: {"a": {"b": "}"}} hope it helps'), {"a": {"b": "}"}})

    def test_gpt_oss_is_never_used_for_scripts(self):
        names = ["openai/gpt-oss-120b", "qwen/qwen3-32b", "minimax-m2.7"]
        ranked = llm.rank_models(names, ["gpt-oss", "minimax-m2", "qwen3-32b"], ["gpt-oss"])
        self.assertEqual(ranked, ["minimax-m2.7", "qwen/qwen3-32b"])
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "CEREBRAS_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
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
            self.assertTrue(35 <= t["duration"] <= 56, t["duration"])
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


class TestRenderPlans(unittest.TestCase):
    def setUp(self):
        self.ch = config.load_channels()
        self.fac = config.load_factory()

    def test_blender_shots_cover_the_narration_and_loop(self):
        from kaggle_pipeline import blender_renderer as br
        for chan, name in (("english", "english_short"), ("hindi", "hindi_short")):
            ch = self.ch[chan]
            s = fixture(name, ch)
            with tempfile.TemporaryDirectory() as tmp:
                t = tts_engine.synthesize(s, ch, self.fac, Path(tmp), dry_run=True)
                plan = br.shot_plan(s, t, ch, Path(tmp) / "frames")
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
            remote = {"items": {"a": {"stages": {"script": {"done": True}, "upload": {"done": True}}}}}
            cp = checkpoint.Checkpoint(Path(tmp) / "p.json", push=pushed.append, initial=remote)
            self.assertTrue(cp.item_done("a"))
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
            code = runner.main(["--dry-run", "--week", "2027-W02", "--out", tmp])
            self.assertEqual(code, 0)
            drive = drive_sync.LocalDrive(Path(tmp) / "drive")
            m = drive.read_json("weeks/2027-W02", "weekly_manifest.json")
            self.assertEqual(mf.validate(m), [])
            self.assertEqual(len(m["items"]), 20)
            self.assertEqual({i["channel"] for i in m["items"]}, {"english", "hindi", "study"})
            hist = drive.read_json("state", "history.json")
            self.assertIn("dsa_two_pointers", hist["study_done"])  # week 2 of the rotation is the DSA track
            summary = drive.read_json("state/2027-W02", "summary.json")
            self.assertEqual(summary["failures"], 0)
            # a fresh machine (local progress lost) resumes from the Drive mirror and redoes nothing
            shutil.rmtree(Path(tmp) / "work")
            batch = runner.Batch(argparse.Namespace(
                dry_run=True, llm=False, preview=False, week="2027-W02", channels=None, limit=None, hours=None,
                out=tmp, replan=False, setup=False, verbose=False))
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
                         "config/curriculum/study.yaml"):
                self.assertIn(need, names)
            self.assertFalse(any("token" in n.lower() and n.endswith(".json") for n in names))
            self.assertNotIn("SECRET-VALUE-XYZ", code)
            meta2 = build_kernel.metadata("someone", config.load_factory(), secrets_dataset=True)
            self.assertEqual(meta2["dataset_sources"], ["someone/content-factory-secrets"])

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
        line = next(l for l in text.splitlines() if "build_kernel.py" in l and "--args" in l)
        self.assertIn('--args="$RUNNER_ARGS"', line)
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run([sys.executable, str(ROOT / "kaggle_kernel" / "build_kernel.py"), "--owner", "someone",
                                  "--out", tmp, "--args=--setup --limit 3", "--secrets-dataset"],
                                 capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn("ARGS = ['--setup', '--limit', '3']", (Path(tmp) / "factory_kernel.py").read_text())

    def test_factory_workflows_are_gated_and_light(self):
        for name in ("weekly_kaggle_trigger.yml", "daily_youtube_publisher.yml"):
            wf = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())
            job = next(iter(wf["jobs"].values()))
            self.assertTrue(job["if"].startswith("vars.FACTORY_ENABLED != 'false'"))  # on unless switched off
            self.assertLessEqual(job["timeout-minutes"], 20)
            text = (ROOT / ".github" / "workflows" / name).read_text()
            self.assertNotIn("${{ inputs.", "\n".join(l for l in text.splitlines() if l.strip().startswith("run:")))
            self.assertNotIn("echo $", text)


if __name__ == "__main__":
    unittest.main()
