"""Offline end-to-end test of the English 3D-explainer format (mocked LLM, research and voice; REAL fact gate,
shot rendering, audio mix, captions, QC, monetization guard, metadata and packaging).

Run:  python -m unittest tests.test_explainer3d -v
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from pipeline import comedy, explainer3d as E, research, topic_history, voice
from pipeline.config import load_config
from pipeline.llm import ReplayLLM
from pipeline.settings import ROOT, Settings
from tests import fixtures_production as F
from tests.test_comedy_offline import FACTS, RESPONSES, fake_synth_words


def shot(image, move="push_in", label=""):
    return {"image": image, "move": move, "label": label}


SCRIPT_3D = {"title_hi": "Does Everyone See Your Stain?", "scenes": [
    {"narration": "You walk into class with a ketchup stain.", "fact": None, "sfx": "pop",
     "shots": [shot("a student walking into a bright classroom, a big red ketchup stain on a white t-shirt, close-up", "push_in_fast")]},
    {"narration": "You are sure every single person is staring right at it.", "fact": None, "sfx": "",
     "shots": [shot("dozens of giant cartoon eyes floating around a nervous student, dramatic low angle"),
               shot("the ketchup stain glowing like a spotlight target", "pull_out", "SPOTLIGHT")]},
    {"narration": "Researchers made students wear an embarrassing shirt into a room.", "fact": "F1", "sfx": "whoosh",
     "shots": [shot("a student in a silly t-shirt stepping into a room full of seated people", "pan_right")]},
    {"narration": "They guessed far more people would remember the shirt than really did.", "fact": "F2", "sfx": "ding",
     "shots": [shot("a tall bar of guesses next to a tiny bar of real memories, 3D chart in a classroom", "tilt_up", "GUESS VS REAL"),
               shot("people in the room looking at their own phones, ignoring the shirt", "pan_left")]},
    {"narration": "Your own feelings feel huge, so you think others notice too.", "fact": "F3", "sfx": "",
     "shots": [shot("a giant glowing brain over a tiny student, warm light", "push_in")]},
    {"narration": "Nobody saw the stain. They were busy worrying about their own.", "fact": None, "sfx": "boing",
     "shots": [shot("every student in the class secretly checking their own shirt for stains", "pull_out")]},
]}
META_3D = {"title": "Why Everyone Seems to Notice Your Stain", "alt_titles": ["You Think Everyone Saw It"],
           "summary": "You walk in with a stain and feel watched. Research says almost nobody noticed.",
           "hashtags": ["#psychology"], "tags": ["spotlight effect"], "pinned_comment": "When did you last feel watched?"}


class Explainer3DTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "data").mkdir()
        os.environ.pop("HM_LANG", None)
        os.environ["HM_PARALLAX"] = "0"  # flat camera moves: fast, no model needed (parallax has its own tests)

    def tearDown(self):
        os.environ.pop("HM_PARALLAX", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_shots_are_cleaned(self):
        sh = E.clean_shots({"narration": "You fall", "shots": [{"image": "tiny", "move": "x"},
                                                               {"image": "a person falling past a giant moon", "move": "warp",
                                                                "label": "way too long label for the screen"}, {}]}, 0)
        self.assertEqual(len(sh), 1)                      # too-short image prompt dropped, max 2 shots
        self.assertIn(sh[0]["move"], E.MOVES)
        self.assertLessEqual(len(sh[0]["label"]), 22)
        self.assertEqual(E.clean_shots({"narration": "You fall into Jupiter", "shots": []}, 1)[0]["image"],
                         "3D scene showing: You fall into Jupiter")

    def test_title_and_label_drawn_in_top_safe_zone(self):
        img = Image.new("RGB", (720, 1280), (0, 0, 0))
        E.draw_title(img, "What If the Moon Vanished Tonight?", (255, 200, 40))
        E.draw_label(img, "TIDES", 1.0, (255, 200, 40))
        top = img.crop((0, 120, 720, 420)).getbbox()
        self.assertIsNotNone(top)
        self.assertIsNone(img.crop((0, 900, 720, 1280)).getbbox())   # captions zone left free

    def test_lint_catches_read_out_picture_directions_and_weak_hooks(self):
        prod = E.Explainer3DProduction.__new__(E.Explainer3DProduction)
        good = [{"narration": n, "fact": "F1" if i == 1 else None} for i, n in enumerate(
            ["You just swallowed a fly.", "It slides down in seconds.", "Your stomach acid hits it.",
             "The fly breaks apart fast.", "Nothing about it can hurt you.", "And you never even noticed."])]
        self.assertEqual(prod.lint(good), [])
        bad = [dict(sc) for sc in good]
        bad[0]["narration"] = "Did you ever swallow a fly?"
        bad[2]["narration"] = "A 3-D cutaway shows the acid."
        out = " ".join(prod.lint(bad))
        self.assertIn("Scene 1", out)
        self.assertIn("Scene 3: the narration describes the picture", out)

    def test_off_question_script_fails_the_editor(self):
        from pipeline import comedy as C
        prod = E.Explainer3DProduction.__new__(E.Explainer3DProduction)
        prod.state = {"data": {"topic": {"hook_hi": "How does a coffee vending machine work?"}}}
        prod.llm = ReplayLLM({"comedy_review:question": {"same_question": False, "answers_it": False,
                                                         "problem": "It asks why coffee wakes you up."}})
        ok = {"passed": True, "fixes": [], "biggest_problem": ""}
        with mock.patch.object(C.ComedyProduction, "_review", return_value=dict(ok)):
            ed = prod._review([{"narration": "Why does coffee wake you up?"}])
        self.assertFalse(ed["passed"])
        self.assertIn("off-question", ed["biggest_problem"])
        self.assertIn("How does a coffee vending machine work?", ed["fixes"][0])

    def test_series_rotate(self):
        prod = E.Explainer3DProduction.__new__(E.Explainer3DProduction)
        prod.history = {"videos": [{"pillar": "what_if"}, {"pillar": "inside_you"}]}
        prod.steer, prod.pid = {}, "T"
        marked = {}
        prod.mark = lambda st, **kw: marked.update(kw)
        prod.s = mock.Mock(channel=json.loads((ROOT / "channel.json").read_text()))
        prod.stage_plan()
        self.assertEqual(marked["plan"]["content_pillar"], "what_if")  # favoured series, the one made longest ago
        prod.history = {"videos": [{"pillar": "what_if"}, {"pillar": "inside_you"}, {"pillar": "how_it_works"}]}
        picks = []
        for _ in range(7):  # 'inside you' and 'what if' are favoured; 'how it works' about once in seven
            prod.stage_plan()
            picks.append(marked["plan"]["content_pillar"])
            prod.history["videos"].append({"pillar": picks[-1]})
        self.assertLessEqual(picks.count("how_it_works"), 1)
        self.assertGreaterEqual(min(picks.count("what_if"), picks.count("inside_you")), 3)

    def test_rejected_topic_blocked_for_a_week(self):
        import datetime as dt
        h = {"rejected_at": [{"topic": "Airplane toilet vacuum flush", "at": "2026-12-12"}], "rejected": []}
        today = dt.date(2026, 12, 13)
        self.assertTrue(comedy.recently_rejected("Airplane toilet vacuum flush", h, today))
        self.assertTrue(comedy.recently_rejected("Airplane toilet vacuum flushing", h, today))
        self.assertFalse(comedy.recently_rejected("Why do you get goosebumps", h, today))
        self.assertFalse(comedy.recently_rejected("Airplane toilet vacuum flush", h, dt.date(2026, 12, 25)))

    def test_full_3d_pipeline(self):
        from pipeline import make_short
        channel = json.loads((ROOT / "channel.json").read_text())
        self.assertEqual(channel["story_format"]["format"], "explainer3d")
        settings = Settings(channel=channel, work_dir=self.tmp / "work", output_dir=self.tmp / "output",
                            cache_dir=self.tmp / "cache", models_dir=ROOT / ".cache" / "models", offline=True)
        for d in (settings.work_dir, settings.output_dir):
            d.mkdir(parents=True, exist_ok=True)
        responses = {**RESPONSES, "comedy_script": SCRIPT_3D, "comedy_revise": SCRIPT_3D, "comedy_metadata": META_3D,
                     "comedy_check": {"results": [{"scene": i, "ok": True, "problem": ""} for i in range(1, 7)]},
                     "comedy_review:question": {"same_question": True, "answers_it": True, "problem": ""}}
        hist = self.tmp / "data" / "en_story.json"
        topic_history.save({"version": 2, "videos": []}, hist)
        with mock.patch.object(research, "search", return_value=[F.PAPER]), \
             mock.patch.object(research, "wikipedia", return_value=[]), \
             mock.patch.object(research, "crossref_by_doi", return_value=F.PAPER), \
             mock.patch.object(voice.EdgeEngine, "synth_words", fake_synth_words), \
             mock.patch.object(comedy, "HIST_EN", hist), \
             mock.patch.object(topic_history, "PATH", self.tmp / "data" / "history.json"), \
             mock.patch.object(make_short, "load_config", return_value=load_config(root=self.tmp)):
            prod = E.Explainer3DProduction("HM-TEST-3D", settings, ReplayLLM(responses),
                                           steer={"topic": "Spotlight effect", "search_queries": ["spotlight effect"],
                                                  "hook": "Does everyone see your stain?"})
            prod.run()
            d = prod.state["data"]
        crit = [c["name"] for c in d["qc"]["checks"] if not c["passed"] and c["critical"]]
        pace = next(c for c in d["qc"]["checks"] if c["name"] == "visual_pace")
        self.assertTrue(pace["passed"], pace)  # counts the cuts inside scenes, not just scenes
        self.assertFalse(crit, crit)
        board = d["storyboard"]
        self.assertEqual(sum(len(sc["spec"]["shots"]) for sc in board["scenes"]), 8)   # 1-2 shots per scene
        self.assertTrue(all(Path(sh["path"]).exists() for sc in board["scenes"] for sh in sc["spec"]["shots"]))
        self.assertEqual(board["title"], "Does Everyone See Your Stain?")
        self.assertEqual(d["script"]["story_format"], "explainer3d")
        self.assertEqual(d["metadata"]["title"], META_3D["title"])
        self.assertIn("#3danimation", d["metadata"]["hashtags"])
        self.assertNotIn("stick", d["metadata"]["description"].lower())
        self.assertLess(d["longest_still_s"], comedy.STILL_LIMIT)
        self.assertTrue(Path(d["render"]["video"] if "render" in d else d["video"]).exists())
        self.assertEqual(json.loads(hist.read_text())["videos"][-1]["format"], "explainer3d")


if __name__ == "__main__":
    unittest.main()


class DepthParallaxTest(unittest.TestCase):
    def test_near_pixels_move_more_than_far_ones(self):
        import numpy as np
        from pipeline import depth_parallax as DP
        W, H = 120, 200
        img = Image.fromarray((np.indices((H, W))[1] * 2 % 256).astype(np.uint8)).convert("RGB")  # vertical stripes
        depth = np.zeros((H, W), np.float32)
        depth[:, W // 2:] = 1.0  # right half near, left half far
        cam = DP.DepthCamera(depth)
        a = np.asarray(cam.warp(img, (0, 0, W, H), 0.0, "pan_right"), np.int16)
        b = np.asarray(cam.warp(img, (0, 0, W, H), 1.0, "pan_right"), np.int16)
        far, near = np.abs(a - b)[:, 5:40].mean(), np.abs(a - b)[:, 75:115].mean()
        self.assertGreater(near, far * 2)
        self.assertEqual(cam.warp(img, (0, 0, W, H), 0.5, "push_in").size, (W, H))

    def test_missing_model_offline_falls_back_to_flat_moves(self):
        from pipeline import depth_parallax as DP
        with mock.patch.object(DP, "MODEL_PATH", Path(tempfile.mkdtemp()) / "none.onnx"), \
                mock.patch.object(DP, "_session", None), mock.patch.object(DP, "_failed", False), \
                mock.patch.dict(os.environ, {"HIDDEN_MIND_OFFLINE": "1"}):
            self.assertIsNone(DP.DepthCamera.for_image(Image.new("RGB", (64, 64))))


class PictureCheckTest(unittest.TestCase):
    def _llm(self, scores):
        calls = iter(scores)

        class Models:
            def generate_content(self, model, contents, config):
                return mock.Mock(text=json.dumps(next(calls)))
        return mock.Mock(client=mock.Mock(models=Models()), fast_models=["lite"])

    def test_wrong_picture_is_replaced_by_the_scenes_matching_one(self):
        tmp = Path(tempfile.mkdtemp())
        pics = []
        for k in range(3):
            pics.append(tmp / f"p{k}.png")
            Image.new("RGB", (8, 8), (k * 60, 0, 0)).save(pics[-1])
        board = {"scenes": [
            {"scene": 1, "narration": "Caffeine blocks the sleepy signal.",
             "spec": {"shots": [{"path": str(pics[0]), "image": "a", "move": "push_in", "source": "cf"},
                                {"path": str(pics[1]), "image": "b", "move": "pan_left", "source": "cf"}]}},
            {"scene": 2, "narration": "So you feel awake.",
             "spec": {"shots": [{"path": str(pics[2]), "image": "c", "move": "tilt_up", "source": "cf"}]}}]}
        prod = E.Explainer3DProduction.__new__(E.Explainer3DProduction)
        prod.pid = "t"
        bad = {"score": 2, "problem": "shows tea", "better_prompt": ""}
        prod.llm = self._llm([{"score": 9}, bad, bad])
        fake = mock.Mock()  # google-genai's request types (not needed: the client above is a stub)
        with mock.patch.dict("sys.modules", {"google.genai": mock.Mock(types=fake), "google.genai.types": fake}):
            res = prod._check_pictures(board, "", 1, tmp)
        shots = board["scenes"][0]["spec"]["shots"]
        self.assertEqual(shots[1]["path"], str(pics[0]))          # the wrong picture now shows the right one
        self.assertNotEqual(shots[1]["move"], shots[0]["move"])   # with a different camera move
        self.assertEqual(res["mismatched_scenes"], [2])           # scene 2 has no right picture: flagged
        self.assertFalse(res["passed"])

    def test_no_vision_model_changes_nothing(self):
        self.assertIsNone(E.picture_score(None, Path("x.png"), "a", "b"))
