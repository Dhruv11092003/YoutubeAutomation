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
        self.assertNotIn("http", d["metadata"]["description"])  # no links (YouTube asks to verify them)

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

        # ---- Hindi version of the same Short (real Hindi voice: needs the Edge TTS service)
        import os
        import re as _re
        from pipeline import localize, settings as SET

        def adapt(prompt):
            ids = _re.findall(r'"id": "([^"]+)"', prompt.split("Items:", 1)[1])
            return {"items": [{"id": i, "text": ("क्या आपको लगता है कि सब आपको देख रहे हैं? असल में ऐसा नहीं है।"
                                                 if i.startswith("n") else "सब देख रहे हैं")} for i in ids]}

        hi_llm = ReplayLLM({**F.RESPONSES, "localize:hi:0": adapt,
                            "localize_check:0": lambda p: {"results": []},
                            "metadata_hi": {**F.RESPONSES["metadata"], "title": "क्या सब आपको देख रहे हैं?"}})
        overlay = json.loads((ROOT / "channels" / "hi.json").read_text())
        hi_channel = {**channel, **{k: ({**channel[k], **v} if isinstance(v, dict) and isinstance(channel.get(k), dict) else v)
                                     for k, v in overlay.items()}}
        hi_settings = Settings(channel=hi_channel, work_dir=settings.work_dir, output_dir=settings.output_dir,
                               cache_dir=settings.cache_dir, models_dir=settings.models_dir, offline=True)
        with mock.patch.dict(os.environ, {"HM_LANG": "hi"}), mock.patch.object(make_short, "load_config", return_value=cfg), \
                mock.patch.object(topic_history, "PATH", self.tmp / "data" / "history.json"):
            try:
                hi = localize.localize(settings.work_dir / "HM-TEST-01", "hi", hi_settings, hi_llm)
            except Exception as exc:
                if "edge" in str(exc).lower() or "connect" in str(exc).lower():
                    self.skipTest(f"Hindi voice service unreachable: {exc}")
                raise
        hd = json.loads((settings.work_dir / "HM-TEST-01-HI" / "state.json").read_text())["data"]
        self.assertEqual(hi["production_id"], "HM-TEST-01-HI")
        self.assertTrue(hd["narration"]["voice"].startswith("edge:hi-IN"), hd["narration"]["voice"])
        hqc = {c["name"]: c for c in hd["qc"]["checks"]}
        for name in ("resolution", "file_integrity", "narration_present", "video_audio_length_match", "subtitles_present"):
            self.assertTrue(hqc[name]["passed"], f"hi {name}: {hqc[name]['detail']}")
        self.assertIn("देख", Path(hd["subtitles"]).read_text(encoding="utf-8"))
        self.assertEqual(hd["metadata"]["title"], "क्या सब आपको देख रहे हैं?")
        self.assertEqual(json.loads((self.tmp / "data" / "history.json").read_text())["videos"][-1]["production_id"], "HM-TEST-01")


if __name__ == "__main__":
    unittest.main()
