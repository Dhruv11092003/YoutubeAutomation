"""Unit tests for the self-learning subsystem.  Run:  python -m unittest discover -s tests -v"""
from __future__ import annotations

import csv
import json
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline import experiment_engine as exps
from pipeline import stats
from pipeline.analytics import collect_due_snapshots, derive_metrics, retention_diagnostics
from pipeline.config import PROJECT_ROOT, load_config
from pipeline.db import Database
from pipeline.guardrails.disclosure import evaluate_disclosure
from pipeline.guardrails.editorial import review_editorial
from pipeline.guardrails.research import check_research
from pipeline.performance_import import import_studio_csv, register_published_video
from pipeline.strategy_manager import StrategyStore, _bounded_reweight, default_strategy, protected_diff
from pipeline.youtube_data import VideoMetadata, parse_iso8601_duration, parse_video_id, required_scopes
from simulation import sample_manifests as sm


class Env(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "data").mkdir()
        shutil.copy(PROJECT_ROOT / "data" / "topic_backlog.json", self.tmp / "data" / "topic_backlog.json")
        self.cfg = load_config(root=self.tmp)
        self.db = Database(self.cfg["database_path"])

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.tmp)


class FakeYouTube:
    def __init__(self):
        self.calls = []

    def video_metadata(self, ids):
        self.calls.append(("meta", tuple(ids)))
        return [VideoMetadata(i, "t", "2026-11-01T10:00:00Z", 45, 1200, 50, 4, "public") for i in ids]

    def core_metrics(self, vid, start, end):
        self.calls.append(("core", vid))
        return {"views": 1000, "engagedViews": 600, "averageViewPercentage": 81.0, "averageViewDuration": 36,
                "likes": 40, "comments": 3, "shares": 5, "subscribersGained": 4, "subscribersLost": 1}

    def revenue_metrics(self, vid, start, end):
        return {}

    def retention_curve(self, vid, start, end):
        self.calls.append(("curve", vid))
        return [(0.05, 1.0, 0.5), (0.5, 0.7, 0.5), (1.0, 0.5, 0.5)]

    def traffic_sources(self, vid, start, end):
        self.calls.append(("traffic", vid))
        return [("SHORTS", 900, 10), ("SUBSCRIBER", 100, 1)]


class TestYouTubeHelpers(unittest.TestCase):
    def test_parse_ids(self):
        for s in ("https://www.youtube.com/shorts/abcdefghijk", "https://youtu.be/abcdefghijk",
                  "https://www.youtube.com/watch?v=abcdefghijk&t=3", "abcdefghijk"):
            self.assertEqual(parse_video_id(s), "abcdefghijk")
        with self.assertRaises(ValueError):
            parse_video_id("https://example.com/nothing")

    def test_duration(self):
        self.assertEqual(parse_iso8601_duration("PT58S"), 58)
        self.assertEqual(parse_iso8601_duration("PT1M2S"), 62)

    def test_scopes_read_only_and_minimal(self):
        cfg = load_config()
        self.assertTrue(all(s.endswith(".readonly") for s in required_scopes(cfg)))
        self.assertFalse(any("monetary" in s for s in required_scopes(cfg)))
        cfg["youtube"]["monetization_enabled"] = True
        self.assertTrue(any("monetary" in s for s in required_scopes(cfg)))


class TestDatabaseAndCollection(Env):
    def _video(self, vid="abcdefghijk", hours_ago=80):
        pub = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()
        self.db.register_video(vid, pub, {"topic": "Anchoring bias", "content_pillar": "cognitive_biases",
                                          "duration_seconds": 45}, is_synthetic=False)
        return vid

    def test_snapshots_append_only(self):
        vid = self._video()
        sid = self.db.insert_snapshot(vid, "72h", "api", {"views": 10})
        self.assertIsNotNone(sid)
        self.assertIsNone(self.db.insert_snapshot(vid, "72h", "api", {"views": 99}))  # not overwritten
        self.assertEqual(self.db.merged_snapshot(vid, "72h")["views"], 10)
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.conn.execute("UPDATE snapshots SET views = 1")
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.conn.execute("DELETE FROM snapshots")

    def test_collect_only_due(self):
        vid = self._video(hours_ago=80)  # 72h window open; 24h window still open too (24..72)
        fake = FakeYouTube()
        out = collect_due_snapshots(self.db, self.cfg, fake)
        labels = sorted(l for _, l in out["collected"])
        self.assertEqual(labels, ["72h"])  # 24h window (24-72h) has closed at 80h
        self.assertIn(("curve", vid), fake.calls)
        again = collect_due_snapshots(self.db, self.cfg, FakeYouTube())
        self.assertEqual(again["collected"], [])  # idempotent, no extra API calls
        self.assertEqual(again["api_calls"], 0)
        self.assertIn((vid, "24h"), out["missed"])  # surfaced for CSV import

    def test_csv_import_fills_studio_only_metrics(self):
        vid = self._video(hours_ago=170)
        self.db.insert_snapshot(vid, "7d", "api", {"views": 1000, "avg_view_percentage": 80})
        p = self.tmp / "t.csv"
        with open(p, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["Content", "Video title", "Viewed (vs. swiped away) (%)", "Shown in feed", "Views"])
            w.writerow(["Total", "", "", "", ""])
            w.writerow([vid, "x", "72.5", "4,100", "990"])
        out = import_studio_csv(self.db, self.cfg, p)
        self.assertEqual(out["imported"], [(vid, "7d")])
        m = self.db.merged_snapshot(vid, "7d")
        self.assertEqual(m["views"], 1000)  # API wins for API metrics
        self.assertEqual(m["viewed_rate"], 72.5)
        self.assertEqual(m["shown_in_feed"], 4100)

    def test_registration_requires_human_review(self):
        self.db.upsert_production("P1", sm.good_manifest("P1"))
        with self.assertRaises(PermissionError):
            register_published_video(self.db, self.cfg, "abcdefghijk", "P1", "2026-11-01T00:00:00Z")
        self.db.set_production_status("P1", "approved_for_upload")
        out = register_published_video(self.db, self.cfg, "https://youtube.com/shorts/abcdefghijk", "P1",
                                       "2026-11-01T00:00:00Z")
        v = self.db.get_video("abcdefghijk")
        self.assertEqual(v["hook_type"], "relatable_situation")
        self.assertEqual(v["script_structure"][0], "hook")
        self.assertEqual(self.db.get_production("P1")["status"], "published")
        self.assertEqual(out["missing_attributes"], [])


class TestStats(unittest.TestCase):
    def test_shrinkage_small_samples(self):
        small = stats.shrunk_level_estimate([2.0], [1.0], 0.0, 1.0, 6)
        big = stats.shrunk_level_estimate([2.0] * 30, [1.0] * 30, 0.0, 1.0, 6)
        self.assertLess(small["effect"], 0.5)
        self.assertGreater(big["effect"], 1.5)
        self.assertGreater(big["prob_above_baseline"], small["prob_above_baseline"])

    def test_cramers_v(self):
        self.assertAlmostEqual(stats.cramers_v(list("aabb"), list("xxyy")), 1.0)
        self.assertLess(stats.cramers_v(list("abab"), list("xxyy")), 0.01)

    def test_ridge_recovers_coefficients(self):
        X = [[1, i % 2, (i // 2) % 2] for i in range(40)]
        y = [0.5 + 2 * r[1] - 1 * r[2] for r in X]
        b = stats.ridge_regression(X, y, 1e-6)
        self.assertAlmostEqual(b[1], 2, places=3)
        self.assertAlmostEqual(b[2], -1, places=3)

    def test_robust_z_flags_outlier(self):
        z = stats.robust_z([1, 1.1, 0.9, 1.0, 1.05, 0.95, 5])
        self.assertGreater(z[-1], 3)


class TestStrategyGovernance(Env):
    def test_bounded_reweight(self):
        w = {"a": 0.25, "b": 0.25, "c": 0.25, "d": 0.25}
        out = _bounded_reweight(w, {"a": 3.0, "d": -3.0}, 1.0, 0.05, 0.08)
        self.assertAlmostEqual(sum(out.values()), 1.0, places=3)
        self.assertTrue(all(abs(out[k] - w[k]) <= 0.05 + 1e-4 for k in w))
        out2 = _bounded_reweight({"a": 0.9, "b": 0.1}, {"b": -10}, 5.0, 0.5, 0.08)
        self.assertGreaterEqual(out2["b"], 0.08 - 1e-9)  # never removed

    def test_protected_fields(self):
        store = StrategyStore(self.cfg, self.db)
        s = store.load()
        bad = json.loads(json.dumps(s))
        bad["permissions"]["publishing_mode"] = "automatic"
        self.assertEqual(protected_diff(s, bad), ["permissions"])
        with self.assertRaises(PermissionError):
            store.save_automated(s, bad, [{"level": 1, "path": "x", "reason": "t"}], "t")

    def test_versioning_and_rollback(self):
        store = StrategyStore(self.cfg, self.db)
        s1 = store.load()
        s2 = json.loads(json.dumps(s1))
        s2["preferences"]["narration"]["target_wpm"] = 155
        store.save_automated(s1, s2, [{"level": 1, "path": "preferences.narration.target_wpm", "old": 160,
                                       "new": 155, "reason": "t"}], "t")
        self.assertEqual(store.load()["version"], 2)
        r = store.rollback(1)
        self.assertEqual(r["version"], 3)
        self.assertEqual(r["preferences"]["narration"]["target_wpm"], 160)
        self.assertEqual(store.versions(), [1, 2, 3])

    def test_level3_queue(self):
        store = StrategyStore(self.cfg, self.db)
        store.load()
        item = store.propose_level3("remove_pillar", "test", {"pillar": "x"}, {})
        self.assertEqual(store.pending()[0]["status"], "pending")
        store.resolve_level3(item["id"], approve=False)
        self.assertEqual(store.pending()[0]["status"], "rejected")


class TestExperiments(Env):
    def test_validation(self):
        s = default_strategy()
        with self.assertRaises(exps.ExperimentError):
            exps.validate(self.cfg, s, "ai_disclosure", "on", "off")
        with self.assertRaises(exps.ExperimentError):
            exps.validate(self.cfg, s, "narration_voice", "kokoro:am_michael", "unknown_voice")
        exps.validate(self.cfg, s, "hook_type", "curiosity", "question")

    def test_single_concurrent(self):
        s = default_strategy()
        exps.propose(self.db, self.cfg, s, "a", "hook_type", "curiosity", "question", "h")
        exps.propose(self.db, self.cfg, s, "b", "subtitle_style", "phrase_based", "keyword_emphasis", "h")
        self.assertIsNotNone(exps.start_next(self.db, self.cfg))
        self.assertIsNone(exps.start_next(self.db, self.cfg))

    def test_decision(self):
        s = default_strategy()
        eid = exps.propose(self.db, self.cfg, s, "a", "hook_type", "curiosity", "relatable_situation", "h", videos_per_arm=4)
        exps.start_next(self.db, self.cfg)
        rows = []
        for i in range(8):
            arm = "control" if i % 2 == 0 else "variant"
            vid = f"v{i:010d}"
            self.db.register_video(vid, "2026-10-01T00:00:00Z", {"experiment_id": eid, "experiment_arm": arm})
            rows.append({"video": {"video_id": vid}, "z": {"composite": -0.8 if arm == "control" else 1.2}})
        out = exps.evaluate(self.db, self.cfg, {"rows": rows})
        self.assertEqual(out[0]["decision"], "adopt_variant")


class TestGuardrails(Env):
    def test_research(self):
        self.assertTrue(check_research(sm.good_manifest())["passed"])
        bad = sm.good_manifest()
        bad["claims"][0]["source_ids"] = []
        bad["segments"][-1]["text"] += " Science proves this cures anxiety."
        r = check_research(bad)
        codes = {i["code"] for i in r["issues"]}
        self.assertFalse(r["passed"])
        self.assertTrue({"uncited_claim", "overstatement", "medical_claim"} <= codes)

    def test_editorial_rejects_slop(self):
        s = default_strategy()
        m = sm.good_manifest()
        self.assertEqual(review_editorial(m, s, self.cfg)["issues"], [])
        m["segments"][0]["text"] = "Have you ever wondered about the shocking, mind-blowing secret of your brain? You won't believe it."
        codes = {i["code"] for i in review_editorial(m, s, self.cfg)["issues"]}
        self.assertTrue({"generic_ai_voice", "fake_suspense", "dramatic_language"} & codes)

    def test_disclosure_not_automatic(self):
        m = sm.good_manifest()
        m["ai_usage"]["voice"] = "synthetic_stylised"
        self.assertEqual(evaluate_disclosure(self.db, m)["status"], "not_required")
        m["assets"].append({"asset_id": "deepfake-1", "asset_type": "footage", "is_realistic_synthetic": True,
                            "depicts_real_person": True})
        m["segments"][0]["visual"]["asset_ids"].append("deepfake-1")
        self.assertEqual(evaluate_disclosure(self.db, m)["status"], "required")


if __name__ == "__main__":
    unittest.main()


class TestAcceptanceDemo(unittest.TestCase):
    def test_synthetic_acceptance(self):
        from simulation.acceptance_demo import run_demo
        self.assertEqual(run_demo(verbose=False), 0)
