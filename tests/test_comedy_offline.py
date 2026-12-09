"""Offline end-to-end test of the Hindi stick-figure comedy channel (mocked LLM and research; REAL fact-check logic,
stick-figure rendering, audio mix, captions, QC, monetization guard and packaging). The Hindi voice service is
replaced by a tone track with exact word timings so the test needs no network.

Run:  python -m unittest tests.test_comedy_offline -v
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from pipeline import comedy, research, stickman, topic_history, voice
from pipeline.config import load_config
from pipeline.llm import ReplayLLM
from pipeline.settings import ROOT, Settings
from tests import fixtures_production as F

FACTS = [F.SCENES[1]["narration"], F.SCENES[2]["narration"], F.CLAIMS[2]["text"]]
SCRIPT = {"title_hi": "शर्ट पर दाग़ और पूरी दुनिया?", "scenes": [
    {"narration": "चिंटू की शर्ट पर केचप का दाग़!", "speaker": "narrator", "fact": None, "action": "shock",
     "expression": "shocked", "props": ["sweat"], "set": "room", "reaction": "ओ नो!", "camera": "punch", "sfx": "boing"},
    {"narration": "अब तो पूरा कॉलेज मुझे ही देखेगा यार!", "speaker": "hero", "fact": None, "action": "cry",
     "expression": "sad", "props": [], "set": "school", "reaction": "", "camera": "shake", "sfx": "slide_down"},
    {"narration": "एक रिसर्च में स्टूडेंट्स को अजीब टी-शर्ट पहनाकर कमरे में भेजा गया।", "speaker": "narrator",
     "fact": "F1", "action": "walk", "expression": "scared", "props": [], "set": "school", "reaction": "",
     "camera": "slow_zoom", "sfx": "whoosh"},
    {"narration": "उन्हें लगा ज़्यादा लोग शर्ट याद रखेंगे, असल में कम लोगों ने याद रखा।", "speaker": "narrator",
     "fact": "F2", "action": "think", "expression": "confused", "props": ["question"], "set": "school",
     "reaction": "भाई क्या?!", "camera": "punch", "sfx": "ding"},
    {"narration": "बेटा, किसी ने तुम्हारा दाग़ देखा ही नहीं!", "speaker": "friend", "fact": None, "action": "shrug",
     "expression": "smug", "props": [], "set": "kitchen", "with": "mummy", "with_action": "point",
     "with_expression": "happy", "reaction": "", "camera": "none", "sfx": "pop"},
    {"narration": "हम अपनी नज़र से सोचते हैं, दूसरों पर कम ध्यान देते हैं।", "speaker": "narrator",
     "fact": "F3", "action": "mind_blown", "expression": "shocked", "props": ["brain"], "set": "none",
     "reaction": "दिमाग़ हिल गया", "camera": "punch", "sfx": "crash"},
    {"narration": "तो अगली बार दाग़ लगे तो टेंशन नहीं, सब अपनी फ़िल्म के हीरो हैं।", "speaker": "narrator",
     "fact": None, "action": "dance", "expression": "happy", "props": ["stars"], "set": "outdoor", "reaction": "",
     "camera": "slow_zoom", "sfx": "ding"},
    {"narration": "बस केचप वाली शर्ट दोबारा मत पहनना चिंटू!", "speaker": "friend", "fact": None, "action": "facepalm",
     "expression": "sad", "props": [], "set": "room", "with": "dost", "with_action": "cheer", "with_expression": "happy",
     "reaction": "हाहा!", "camera": "punch", "sfx": "rimshot"},
]}
RESPONSES = {**F.RESPONSES,
             "comedy_facts": {"central_fact": FACTS[1], "facts": [{"text": t, "quote": q, "source_ids": ["S1"]} for t, q in zip(FACTS, [
                 "participants who were asked to don a T-shirt depicting either a flattering or potentially embarrassing image",
                 "overestimated the number of observers who would be able to recall what was pictured on the shirt",
                 "participants anchoring on their own phenomenological experience and insufficiently adjusting"])]},
             "comedy_script": SCRIPT, "comedy_revise": SCRIPT,
             "comedy_check": {"results": [{"scene": i, "ok": True, "problem": ""} for i in range(1, 9)]},
             "comedy_review": {"story_one_line": "Chintu thinks everyone saw his ketchup stain; research shows they did not.",
                               "answer_one_line": "People overestimate how much others notice them.", "confusing_lines": [],
                               "scores": {"hook": 4, "story": 5, "clarity": 4, "fact_kept": 5, "relatable": 4, "ending": 4},
                               "biggest_problem": "", "fixes": []},
             "comedy_answer": {"answers": True, "answer_plain": "We think others notice us much more than they do.",
                               "strength": 5},
             "comedy_story": {"outlines": [{"context": "Chintu gets a ketchup stain right before college", "problem": "he is sure everyone will stare", "question": "do people really notice?", "answer": "people notice far less than we think",
                                            "proof_moment": "mummy says nobody saw it", "payoff": "he wears the shirt again"}],
                              "best": 0, "why": "relatable"},
             "comedy_metadata": {"title": "शर्ट पर दाग़? किसी ने देखा ही नहीं! 😅", "alt_titles": ["स्पॉटलाइट इफ़ेक्ट"],
                                 "summary": "चिंटू को लगा सब उसकी शर्ट देख रहे हैं। रिसर्च कुछ और कहती है।",
                                 "hashtags": ["#hindifacts", "#comedy"], "tags": ["hindi facts", "रोचक तथ्य"],
                                 "pinned_comment": "आपके साथ कभी ऐसा हुआ है?"}}


def fake_synth_words(self, text, voice_name, wpm):
    ws = text.split()
    per = 60.0 / max(wpm, 60)
    sr = voice.SR
    n = int(len(ws) * per * sr) + int(0.1 * sr)
    t = np.arange(n) / sr
    audio = (0.2 * np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)
    return audio, [(i * per + 0.02, (i + 1) * per - 0.02) for i in range(len(ws))]


class ComedyOfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "data").mkdir()
        os.environ["HM_LANG"] = "hi"

    def tearDown(self):
        os.environ.pop("HM_LANG", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scene_spec_cleaning(self):
        sc = stickman.clean_scene({"action": "teleport", "props": ["chai", "laser", "phone", "bulb"], "with": "alien"}, 0)
        self.assertEqual(sc["action"], "shock")
        self.assertEqual(sc["props"], ["chai", "phone"])
        self.assertIsNone(sc["with"])
        scenes = comedy.clean_script({"scenes": [{"narration": "  हाय  ", "fact": "F9"}, {"narration": ""}]}, 3)
        self.assertEqual(len(scenes), 1)
        self.assertIsNone(scenes[0]["fact"])

    def test_fact_without_real_quote_is_dropped(self):
        prod = comedy.ComedyProduction.__new__(comedy.ComedyProduction)
        prod.pid = "T"
        prod.llm = ReplayLLM({"comedy_facts": {"facts": [
            {"text": "Crows remember faces for years.", "quote": "crows remember faces", "source_ids": ["S1"]},
            {"text": "x", "quote": "people overestimate the extent to which their actions", "source_ids": ["S9"]}]}})
        with self.assertRaises(comedy.TopicRejected):
            prod._fact_core({"topic": "crows"}, [F.PAPER])

    def test_render_scene_exact_frames(self):
        from pipeline.video_editor import probe
        spec = stickman.clean_scene({"action": "run", "reaction": "भाई!", "camera": "shake", "props": ["sweat"]}, 1)
        out = stickman.render_scene(spec, 1.0, [("भाई", 0.1, 0.4)], self.tmp / "s.mp4", 1)
        v = next(s for s in probe(out)["streams"] if s["codec_type"] == "video")
        self.assertEqual(int(v["nb_frames"]), 30)
        self.assertEqual((v["width"], v["height"]), (1080, 1920))

    def test_full_comedy_pipeline(self):
        from pipeline import make_short
        channel = json.loads((ROOT / "channel.json").read_text())
        for k, v in json.loads((ROOT / "channels" / "hi.json").read_text(encoding="utf-8")).items():
            channel[k] = {**channel[k], **v} if isinstance(v, dict) and isinstance(channel.get(k), dict) else v
        settings = Settings(channel=channel, work_dir=self.tmp / "work", output_dir=self.tmp / "output",
                            cache_dir=self.tmp / "cache", models_dir=ROOT / ".cache" / "models", offline=True)
        for d in (settings.work_dir, settings.output_dir):
            d.mkdir(parents=True, exist_ok=True)
        cfg = load_config(root=self.tmp)
        with mock.patch.object(research, "search", return_value=[F.PAPER]), \
             mock.patch.object(research, "crossref_by_doi", return_value=F.PAPER), \
             mock.patch.object(voice.EdgeEngine, "synth_words", fake_synth_words), \
             mock.patch.object(comedy, "HIST", self.tmp / "data" / "hi_history.json"), \
             mock.patch.object(topic_history, "PATH", self.tmp / "data" / "history.json"), \
             mock.patch.object(make_short, "load_config", return_value=cfg):
            prod = comedy.ComedyProduction("HM-TEST-01-HI", settings, ReplayLLM(RESPONSES),
                                           steer={"topic": "Spotlight effect", "content_pillar": "sleep_brain",
                                                  "search_queries": ["spotlight effect social judgment"]})
            result = prod.run()
            d = prod.state["data"]
        self.assertEqual(d["fact"]["verdict"], "pass", d["fact"])
        self.assertEqual(len(d["script"]["scenes"]), 8)
        failed = [c for c in d["qc"]["checks"] if not c["passed"]]
        print("\nQC", d["qc"]["score"], [(c["name"], c["detail"][:80]) for c in failed])
        crit = [c["name"] for c in failed if c["critical"]]
        self.assertFalse(crit, crit)
        self.assertTrue(Path(d["video"]).exists())
        self.assertIn("IST", d["metadata"]["posting_time"])
        self.assertNotIn("http", d["metadata"]["description"])  # no links (YouTube asks to verify them)
        self.assertEqual(d["youtube"]["status"].split(":")[0], "skipped")
        hist = json.loads((self.tmp / "data" / "hi_history.json").read_text())
        self.assertEqual(hist["videos"][-1]["production_id"], "HM-TEST-01-HI")
        voices = {sc["voice"] for sc in d["storyboard"]["scenes"]}
        self.assertGreaterEqual(len(voices), 3)  # narrator, hero/mummy and dost sound different
        self.assertTrue(result["status"])
        shutil.copy(d["video"], Path(os.environ.get("HM_KEEP_DIR", self.tmp)) / "comedy_test.mp4")


if __name__ == "__main__":
    unittest.main()


SCRIPT_EN = {"title_hi": "The stain nobody saw", "scenes": [
    {"narration": "Ketchup on Milo's shirt. Right before class.", "speaker": "narrator", "fact": None, "action": "shock",
     "expression": "shocked", "props": ["sweat"], "set": "room", "reaction": "OH NO", "camera": "punch", "sfx": "boing"},
    {"narration": "Now the whole school will stare at me!", "speaker": "hero", "fact": None, "action": "cry",
     "expression": "sad", "props": [], "set": "school", "reaction": "", "camera": "shake", "sfx": "slide_down"},
    {"narration": "In one study, students walked into a room in an embarrassing shirt.", "speaker": "narrator",
     "fact": "F1", "action": "walk", "expression": "scared", "props": [], "set": "school", "reaction": "",
     "camera": "slow_zoom", "sfx": "whoosh"},
    {"narration": "They expected more people to remember the shirt than actually did.", "speaker": "narrator",
     "fact": "F2", "action": "think", "expression": "confused", "props": ["question"], "set": "school",
     "reaction": "WAIT, WHAT?!", "camera": "punch", "sfx": "ding"},
    {"narration": "Honey, nobody even noticed your shirt.", "speaker": "friend", "fact": None, "action": "shrug",
     "expression": "smug", "props": [], "set": "kitchen", "with": "mummy", "with_action": "point",
     "with_expression": "happy", "reaction": "", "camera": "none", "sfx": "pop"},
    {"narration": "We judge from our own view and adjust too little for others.", "speaker": "narrator",
     "fact": "F3", "action": "mind_blown", "expression": "shocked", "props": ["brain"], "set": "none",
     "reaction": "NO WAY", "camera": "punch", "sfx": "crash"},
    {"narration": "So next time, relax. Everyone is busy starring in their own movie.", "speaker": "narrator",
     "fact": None, "action": "dance", "expression": "happy", "props": ["stars"], "set": "outdoor", "reaction": "",
     "camera": "slow_zoom", "sfx": "ding"},
    {"narration": "Still, maybe skip the ketchup before class, Milo.", "speaker": "friend", "fact": None,
     "action": "facepalm", "expression": "sad", "props": [], "set": "room", "with": "dost", "with_action": "cheer",
     "with_expression": "happy", "reaction": "HA!", "camera": "punch", "sfx": "rimshot"},
]}


class EnglishStoryOfflineTest(unittest.TestCase):
    """The same stick-figure story format in the English channel's science slot."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "data").mkdir()
        os.environ.pop("HM_LANG", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_english_story_pipeline(self):
        from pipeline import make_short
        channel = json.loads((ROOT / "channel.json").read_text())
        settings = Settings(channel=channel, work_dir=self.tmp / "work", output_dir=self.tmp / "output",
                            cache_dir=self.tmp / "cache", models_dir=ROOT / ".cache" / "models", offline=True)
        for d in (settings.work_dir, settings.output_dir):
            d.mkdir(parents=True, exist_ok=True)
        responses = {**RESPONSES, "comedy_script": SCRIPT_EN, "comedy_revise": SCRIPT_EN,
                     "comedy_metadata": {"title": "The Stain Nobody Actually Saw", "alt_titles": [],
                                         "summary": "Milo is sure everyone saw his shirt. Research says otherwise.",
                                         "hashtags": ["#psychology"], "tags": ["spotlight effect"],
                                         "pinned_comment": "When did you last feel watched?"}}
        stats = self.tmp / "data" / "channel_stats.json"
        stats.write_text(json.dumps({"X": {"videos": [{"id": "vidA", "views": 500, "privacy": "public"}]}}))
        hist = self.tmp / "data" / "en_story.json"
        topic_history.save({"version": 2, "videos": [{"production_id": "P1", "pillar": "body_funny", "youtube": "vidA"}]},
                           hist)
        w = None
        with mock.patch.object(comedy, "STATS", stats), mock.patch.object(comedy, "HIST_EN", hist):
            w = comedy.pillar_weights(comedy.history(), ["agar_aisa_ho"])
            w2 = comedy.pillar_weights(comedy.history(), ["sleep_brain"])
        self.assertEqual(set(w), set(comedy.EN_SERIES))        # English is locked to its two series
        self.assertEqual(w["agar_aisa_ho"], 0.0)                # the last series is skipped
        self.assertGreater(w2["body_funny"], w2["agar_aisa_ho"])  # what got views is favoured
        with mock.patch.object(research, "search", return_value=[F.PAPER]), \
             mock.patch.object(research, "crossref_by_doi", return_value=F.PAPER), \
             mock.patch.object(voice.EdgeEngine, "synth_words", fake_synth_words), \
             mock.patch.object(comedy, "HIST_EN", hist), mock.patch.object(comedy, "STATS", stats), \
             mock.patch.object(topic_history, "PATH", self.tmp / "data" / "history.json"), \
             mock.patch.object(make_short, "load_config", return_value=load_config(root=self.tmp)):
            prod = comedy.ComedyProduction("HM-TEST-02", settings, ReplayLLM(responses),
                                           steer={"topic": "Spotlight effect", "search_queries": ["spotlight effect"]})
            prod.run()
            d = prod.state["data"]
        self.assertEqual(prod.hero, "Milo")
        crit = [c["name"] for c in d["qc"]["checks"] if not c["passed"] and c["critical"]]
        self.assertFalse(crit, crit)
        self.assertIn("ET", d["metadata"]["posting_time"])
        self.assertIn("#science", d["metadata"]["hashtags"])
        self.assertTrue(all(sc["voice"].startswith("edge:en-US") for sc in d["storyboard"]["scenes"]))
        self.assertNotIn("http", d["metadata"]["description"])
        self.assertEqual(json.loads(hist.read_text())["videos"][-1]["production_id"], "HM-TEST-02")
