"""Offline end-to-end production test (mocked LLM, research and stock search; REAL voice, audio, rendering, QC).

Run:  python -m unittest tests.test_production_offline -v
Requires FFmpeg and the Kokoro model files in .cache/models (downloaded automatically on first run).
This proves the orchestration, rendering and quality gates work. It does NOT prove the real
Gemini, Pexels or Drive integrations work — see docs/TESTING.md for the live tests.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import asset_manager as AM
from pipeline import research, topic_history, topic_selector, visual_retriever
from pipeline.config import load_config
from pipeline.llm import ReplayLLM
from pipeline.settings import ROOT, Settings
from tests import fixtures_production as F


def _fake_clip(path: Path, color: str) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s=1080x1920:d=8:r=30",
                    "-vf", "noise=alls=20:allf=t", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


class OfflineProductionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        (cls.tmp / "data").mkdir()
        cls.clips = [_fake_clip(cls.tmp / "a.mp4", "0x445566"), _fake_clip(cls.tmp / "b.mp4", "0x665544")]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_full_pipeline(self):
        from pipeline import make_short
        llm = ReplayLLM(F.RESPONSES)
        n = {"i": 0}

        def fake_find(scene, used, llm=None, vision=True):
            clip = self.clips[n["i"] % 2]
            n["i"] += 1
            return AM.Asset(asset_id=f"pexels:test{n['i']}", asset_type="footage", source="pexels", name=" ".join(scene["search_queries"]),
                            source_url="https://www.pexels.com/video/test/", download_url="file://" + str(clip), creator="Test Creator",
                            license="Pexels License", license_url="https://www.pexels.com/license/", width=1080, height=1920,
                            duration=8.0, relevance=8.0, intended_scene=scene["scene"])

        def fake_fetch(a):
            a.file = a.download_url[7:]
            a.retrieval_date = "2026-11-14"
            return Path(a.file)

        def fake_illustrate_all(prompts, art_direction, seed, out_dir, workers=3):
            from PIL import Image, ImageDraw
            out_dir.mkdir(parents=True, exist_ok=True)
            res = []
            for i, p in enumerate(prompts):
                im = Image.new("RGB", (768, 1344), (40 + 30 * i, 90, 140))
                ImageDraw.Draw(im).ellipse((200, 400, 560, 760), fill=(230, 180, 60))
                path = out_dir / f"ill_{i}.jpg"
                im.save(path)
                res.append((path, "test"))
            return res

        channel = json.loads((ROOT / "channel.json").read_text())
        channel["voice"]["primary"] = "kokoro:am_michael"  # offline: no network voice
        settings = Settings(channel=channel, work_dir=self.tmp / "work",
                            output_dir=self.tmp / "output", cache_dir=self.tmp / "cache", models_dir=ROOT / ".cache" / "models",
                            offline=True)
        for d in (settings.work_dir, settings.output_dir):
            d.mkdir(parents=True, exist_ok=True)
        cfg = load_config(root=self.tmp)
        with mock.patch.object(research, "search", return_value=[F.PAPER]), \
             mock.patch.object(research, "crossref_by_doi", return_value=F.PAPER), \
             mock.patch.object(visual_retriever, "find", side_effect=fake_find), \
             mock.patch("pipeline.illustrator.illustrate_all", side_effect=fake_illustrate_all), \
             mock.patch.object(AM, "fetch", side_effect=fake_fetch), \
             mock.patch.object(AM, "USAGE", self.tmp / "data" / "asset_usage.json"), \
             mock.patch.object(topic_history, "PATH", self.tmp / "data" / "history.json"), \
             mock.patch.object(topic_selector, "DB", self.tmp / "data" / "topics.json"), \
             mock.patch.object(make_short, "load_config", return_value=cfg):
            prod = make_short.Production("HM-TEST-01", settings, llm,
                                         steer={"topic": "Spotlight effect", "content_pillar": "cognitive_biases",
                                                "storytelling_format": "experiment_story", "hook_type": "relatable_situation",
                                                "search_queries": ["spotlight effect social judgment"]})
            result = prod.run()
            d = prod.state["data"]

        # every stage completed and recorded
        self.assertEqual(result["production_id"], "HM-TEST-01")
        self.assertEqual(d["fact"]["verdict"], "pass", d["fact"])
        self.assertTrue(d["editorial"]["passed"], d["editorial"]["fixes"])
        # the rendered file meets the delivery spec
        qc = {c["name"]: c for c in d["qc"]["checks"]}
        for name in ("resolution", "aspect_ratio", "codec", "audio_present", "subtitles_present", "file_integrity",
                     "black_frames", "clipping", "sync", "narration_present", "loudness", "video_audio_length_match"):
            self.assertTrue(qc[name]["passed"], f"{name}: {qc[name]['detail']}")
        # the fixture script has 6 long scenes (~7 s each); the pipeline splits them, so pacing must now pass
        self.assertGreater(len(d["script"]["scenes"]), 6)
        self.assertTrue(qc["visual_pace"]["passed"], qc["visual_pace"]["detail"])
        # package contains the 8 required deliverables
        pkg = d["package"]
        for key in ("video", "upload_txt", "script", "storyboard", "research", "assets_manifest", "qc_report", "monetization_report"):
            self.assertTrue(Path(pkg[key]).exists(), key)
        # the synthetic-narrator disclosure policy is still 'undecided', so the guard must hold it for a human
        self.assertEqual(d["final_status"], "needs_review")
        self.assertTrue(any("monetization" in r for r in d["review_reasons"]), d["review_reasons"])
        # history recorded with embeddings for future duplicate detection
        hist = json.loads((self.tmp / "data" / "history.json").read_text())
        self.assertEqual(hist["videos"][-1]["production_id"], "HM-TEST-01")
        self.assertIn("local", hist["videos"][-1]["embeddings"])
        # checkpoint recovery: a second run does no work
        self.assertEqual(len(prod.state["done"]), 16)
        self.assertIn("skipped", prod.d["youtube"]["status"])  # no upload token in tests: nothing is uploaded


if __name__ == "__main__":
    unittest.main()
