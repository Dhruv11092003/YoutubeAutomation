"""Fast unit tests for the production modules (no network, no rendering).  python -m unittest tests.test_units -v"""
from __future__ import annotations

import io
import json
import logging
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pipeline import brand_system as B
from pipeline import embeddings as E
from pipeline import evidence_validator as EV
from pipeline import fact_checker, metadata, quality_control as QC, research, storyboard, subtitles, topic_history as TH, voice
from pipeline.llm import ReplayLLM, rank_models
from pipeline.scriptwriter import banned_hits, _normalise
from pipeline.source_manager import Source, merge, norm_doi
from tests import fixtures_production as F


class TestLLMSelection(unittest.TestCase):
    def test_ranks_stable_flash_first_and_skips_special_models(self):
        names = ["models/gemini-2.5-pro", "models/gemini-2.5-flash", "models/gemini-3.5-flash", "models/gemini-3.5-flash-lite",
                 "models/gemini-3.6-flash-preview", "models/gemini-embedding-001", "models/gemini-2.5-flash-preview-tts",
                 "models/gemma-3-27b-it", "models/imagen-4"]
        r = rank_models(names)
        self.assertEqual(r[0], "gemini-3.5-flash")
        self.assertLess(r.index("gemini-3.5-flash-lite"), r.index("gemini-2.5-pro"))
        for bad in ("gemini-3.6-flash-preview", "gemini-embedding-001", "gemma-3-27b-it"):
            self.assertNotIn(bad, r)
        self.assertEqual(rank_models(names, preferred="gemini-2.5-pro")[0], "gemini-2.5-pro")


class TestEmbeddings(unittest.TestCase):
    def test_paraphrase_scores_higher_than_unrelated(self):
        a = "People overestimate how much others notice their embarrassing shirt in a room."
        b = "We think others notice our embarrassing shirt far more than they really do in the room."
        c = "Dopamine neurons fire when a reward is better than predicted."
        sab = E.cosine(E.local_embed(a), E.local_embed(b))
        sac = E.cosine(E.local_embed(a), E.local_embed(c))
        self.assertGreater(sab, sac + 0.15)


class TestVoiceText(unittest.TestCase):
    def test_pronunciation_and_symbols(self):
        t = voice.apply_pronunciation(voice.speakable("Kahneman found 45% — later."), {"Kahneman": "Kahn-uh-mun"})
        self.assertIn("Kahn-uh-mun", t)
        self.assertIn("45 percent", t)

    def test_explicit_pause_marker(self):
        s = voice.split_sentences("First line. Second line. [pause] Third line.")
        self.assertEqual(s, ["First line.", "Second line.⏸", "Third line."])

    def test_word_times_cover_sentence(self):
        w = voice._word_times("Psychology is surprisingly practical.", 1.0, 3.0)
        self.assertAlmostEqual(w[0].start, 1.0)
        self.assertAlmostEqual(w[-1].end, 3.0, places=5)
        self.assertGreater(w[0].end - w[0].start, w[1].end - w[1].start)  # 'Psychology' longer than 'is'


class TestBrandAndSubtitles(unittest.TestCase):
    def test_look_is_deterministic_and_avoids_last_accent(self):
        self.assertEqual(B.look_for("HM-1").accent_name, B.look_for("HM-1").accent_name)
        last = B.look_for("HM-1").accent_name
        self.assertNotEqual(B.look_for("HM-1", recent_accents=[last]).accent_name, last)

    def test_ass_styles(self):
        words = [("Your", 0.0, 0.3), ("brain", 0.3, 0.6), ("lies.", 0.6, 1.0), ("Nobody", 1.2, 1.6), ("noticed.", 1.6, 2.1)]
        look = B.look_for("HM-2")
        phrase = subtitles.build_ass(words, look, {"brain"}, "phrase_based")
        self.assertIn("\\kf", phrase)
        self.assertEqual(phrase.count("Dialogue:"), 2)  # breaks after "lies."
        kw = subtitles.build_ass(words, look, {"brain"}, "keyword_emphasis")
        self.assertIn("BRAIN", kw)


class TestEvidence(unittest.TestCase):
    def test_quote_must_exist_in_abstract(self):
        self.assertTrue(EV.quote_in_text("participants anchoring on their own phenomenological experience and insufficiently adjusting",
                                         F.ABSTRACT))
        self.assertFalse(EV.quote_in_text("Ninety percent of people never notice anything about others.", F.ABSTRACT))

    def test_numbers_must_be_in_source(self):
        self.assertEqual(EV.numbers_supported("They guessed 46% noticed.", "observers estimated 46 percent"), [])
        self.assertEqual(EV.numbers_supported("They guessed 46% noticed.", "observers overestimated"), ["46%"])
        self.assertEqual(EV.numbers_supported("In 2000, researchers found it.", "no number"), [])  # years checked elsewhere

    def test_design_and_sample(self):
        self.assertEqual(EV.design_of(F.PAPER)[0], "experiment")
        self.assertIsNone(EV.design_of(F.PAPER)[1])
        self.assertEqual(EV.design_of(Source(title="x", abstract="A cross-sectional survey of 1,204 adults found an association."))[1], 1204)

    def test_fabricated_support_rejected(self):
        llm = ReplayLLM({"claim_support": {"supported": True, "quote": "Ninety percent of people never notice.", "overstated": False}})
        p = Source.from_dict(F.PAPER.to_dict())
        p.bibliographic_verified = True
        cc = EV.check_claim("Nobody notices anything.", [p], llm)
        self.assertEqual(cc.status, "unsupported")
        self.assertTrue(any("fabricated" in x for x in cc.problems))

    def test_causal_wording_on_correlational_study(self):
        src = Source(title="Phone use and sleep", abstract="In a cross-sectional survey, phone use was associated with shorter sleep "
                     "in 2,000 adults. This association held after controls for age and income." * 2, doi="10.1/x",
                     bibliographic_verified=True)
        llm = ReplayLLM({"claim_support": {"supported": True, "quote": "In a cross-sectional survey, phone use was associated with "
                                           "shorter sleep in 2,000 adults.", "overstated": False, "safer_wording": "is linked to"}})
        cc = EV.check_claim("Phone use causes shorter sleep.", [src], llm)
        self.assertEqual(cc.status, "needs_hedging")

    def test_contested_topic_requires_caveat(self):
        llm = ReplayLLM({"claim_extract": {"central_claim": "Power posing changes hormones.", "assertions": []}})
        script = {"scenes": [{"narration": "Stand like a superhero and your power pose changes your hormones."}], "claims": []}
        with mock.patch.object(research, "search", return_value=[]):
            rep = fact_checker.check_script(script, [], llm, "power pose")
        self.assertNotEqual(rep.verdict, "pass")
        self.assertTrue(any("contested" in f for f in rep.fixes))


class TestBatchedEvidence(unittest.TestCase):
    def test_batch_verifies_each_claim_mechanically(self):
        p = Source.from_dict(F.PAPER.to_dict())
        p.bibliographic_verified = True
        llm = ReplayLLM({"claim_support_batch": {"main_finding": "x", "limitations": [], "results": [
            {"i": 1, "supported": True, "quote": "Study 4 provided evidence that the spotlight effect results from an anchoring-and-adjustment process, with participants anchoring on their own phenomenological experience and insufficiently adjusting.", "overstated": False},
            {"i": 2, "supported": True, "quote": "Eighty percent of people never notice anything.", "overstated": False}]}})
        out = EV.check_claims([("People anchor on their own experience and adjust too little.", [p]),
                               ("Eighty percent of people never notice anything.", [p])], llm)
        self.assertEqual(out[0].status, "supported")
        self.assertEqual(out[1].status, "unsupported")          # fabricated quote rejected
        self.assertEqual(llm.calls.count("claim_support_batch"), 1)  # one call for both claims


class TestModelTiers(unittest.TestCase):
    def test_fast_order_prefers_lite(self):
        from pipeline.llm import fast_order
        self.assertEqual(fast_order(["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"])[0], "gemini-3.5-flash-lite")


class TestGeminiFailover(unittest.TestCase):
    def _gemini(self, behaviour):
        from pipeline import llm as LLM
        g = LLM.Gemini.__new__(LLM.Gemini)
        g.models = ["gemini-3.8-flash", "gemini-3.7-flash"]
        g.exhausted, g.slow, g.no_thinking_cfg, g.temperature = set(), [], set(), 0.5
        g._call = lambda model, *a, **k: behaviour(model)
        return g

    def test_504_moves_to_next_model_and_demotes_slow_one(self):
        def behaviour(model):
            if model == "gemini-3.8-flash":
                raise RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired before operation could complete.")
            return '{"ok": true}'
        g = self._gemini(behaviour)
        with mock.patch("pipeline.llm.time.sleep"):
            self.assertEqual(g.generate("p", json_mode=True, purpose="topic_candidates", cache=False), '{"ok": true}')
        self.assertEqual(g.slow, ["gemini-3.8-flash"])

    def test_client_timeout_exception_is_transient(self):
        from pipeline.llm import is_transient
        class ReadTimeout(Exception):
            pass
        self.assertTrue(is_transient(ReadTimeout("")))
        self.assertTrue(is_transient(RuntimeError("503 UNAVAILABLE model is overloaded")))
        self.assertFalse(is_transient(RuntimeError("400 INVALID_ARGUMENT bad schema")))


class TestRelevance(unittest.TestCase):
    def test_irrelevant_papers_dropped_and_original_study_first(self):
        orig = Source(title="Failure to detect mismatches between intention and outcome in a simple decision task",
                      abstract="Participants chose the more attractive of two faces; on manipulated trials they received the face "
                               "they did not choose and most failed to notice, a phenomenon we call choice blindness.",
                      kind="journal-article", doi="10.1/orig", citations=414)
        junk = Source(title="Non-arteritic anterior ischemic optic neuropathy: a comprehensive review",
                      abstract="Sudden painless vision loss and blindness in older adults.", kind="review", doi="10.1/junk", citations=900)
        with mock.patch.object(research, "crossref", return_value=[junk, orig]), \
             mock.patch.object(research, "pubmed", return_value=[]), mock.patch.object(research, "openalex", return_value=[]), \
             mock.patch.object(research, "semantic_scholar", return_value=[]), mock.patch.object(research, "crossref_by_doi", return_value=None):
            r = research.search(["choice blindness"], topic="Choice Blindness", context="people fail to notice a swapped choice")
        self.assertEqual([x.doi for x in r], ["10.1/orig"])


class TestScoreGeneration(unittest.TestCase):
    def test_any_duration_including_partial_bars(self):
        from pipeline import audio_processor as A
        for d in (1.0, 3.7, 38.0, 41.37, 52.9):
            for style in ("ambient_minimal", "soft_piano", "low_pulse"):
                x = A.generate_score(d, style, 11, "curious")
                self.assertEqual(x.shape, (int(d * A.SR), 2))


class TestIllustrationBudget(unittest.TestCase):
    def test_refusing_provider_is_disabled_and_budget_is_respected(self):
        import time as _t
        from pipeline import illustrator as I
        calls = {"n": 0}
        def refuse(prompt, seed):
            calls["n"] += 1
            raise RuntimeError("402 Client Error: Payment Required")
        tmp = Path(tempfile.mkdtemp())
        with mock.patch.object(I, "PROVIDERS", (("pollinations", refuse),)), mock.patch.object(I, "_DISABLED", set()), \
             mock.patch.object(I, "CACHE", tmp / "cache"):
            t0 = _t.time()
            res = I.illustrate_all(["a", "b", "c", "d"], "style", 1, tmp, workers=1, budget=5, use_horde=False)
        self.assertTrue(all(p is None for p, _ in res))
        self.assertLessEqual(calls["n"], 2)        # disabled after the first refusal
        self.assertLess(_t.time() - t0, 5)
        shutil.rmtree(tmp)


class TestBareListAnswers(unittest.TestCase):
    def test_bare_list_is_wrapped_under_expected_key(self):
        from pipeline.llm import as_object
        self.assertEqual(as_object([{"i": 1}], "claim_support_batch"), {"results": [{"i": 1}]})
        self.assertEqual(as_object([{"verdict": "x"}], "editorial_rubric"), {"verdict": "x"})
        self.assertEqual(as_object({"a": 1}, "metadata"), {"a": 1})

    def test_batch_check_survives_bare_list(self):
        p = Source.from_dict(F.PAPER.to_dict())
        p.bibliographic_verified = True
        quote = ("Study 4 provided evidence that the spotlight effect results from an anchoring-and-adjustment process, "
                 "with participants anchoring on their own phenomenological experience and insufficiently adjusting.")
        llm = ReplayLLM({"claim_support_batch": [{"i": 1, "supported": True, "quote": quote, "overstated": False}]})
        out = EV.check_claims([("People anchor on their own experience and adjust too little.", [p])], llm)
        self.assertEqual(out[0].status, "supported")


class TestSourcesAndResearch(unittest.TestCase):
    def test_merge_by_doi(self):
        a = Source(title="A study", doi="https://doi.org/10.1037//0022-3514.78.2.211", found_via=["pubmed"], abstract="long abstract")
        b = Source(title="A study", doi="10.1037/0022-3514.78.2.211", found_via=["crossref"], citations=366)
        m = merge([a, b])
        self.assertEqual(len(m), 1)
        self.assertEqual(m[0].citations, 366)
        self.assertEqual(norm_doi("https://doi.org/10.1037//0022-3514.78.2.211"), "10.1037/0022-3514.78.2.211")

    def test_score_prefers_articles(self):
        art = Source(title="x", kind="journal-article", doi="10.1/a", abstract="y", citations=300)
        ref = Source(title="x", kind="reference-entry", doi="10.1/b")
        self.assertGreater(research.score_source(art), research.score_source(ref))


class TestStoryboardValidation(unittest.TestCase):
    def test_unverified_numbers_and_template_overuse(self):
        script = {"scenes": [{"narration": "a"}] * 3, "claims": [{"text": "45 percent guessed", "source_ids": []}]}
        board = {"scenes": [
            {"scene": 1, "visual_type": "graphic", "template": "stat_counter", "spec": {"value": 73, "unit": "%"}},
            {"scene": 2, "visual_type": "graphic", "template": "spectrum", "spec": {"marker_from": 0.2, "marker_to": 0.7}},
            {"scene": 3, "visual_type": "graphic", "template": "stat_counter", "spec": {"value": 45, "unit": "%"}}]}
        issues = storyboard.validate(board, script, None)
        self.assertTrue(any("73" in i for i in issues))
        self.assertFalse(any("0.2" in i or "0.7" in i for i in issues))


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_legacy_migration_with_backup(self):
        p = self.tmp / "history.json"
        p.write_text(json.dumps([{"topic": "Anchoring bias", "date": "2026-01-01"}, "Spotlight effect"]))
        data = TH.load(p)
        self.assertEqual(len(data["videos"]), 2)
        self.assertTrue(any((self.tmp / "backups").iterdir()))

    def test_duplicate_script_detected(self):
        p = self.tmp / "h.json"
        TH.add({"production_id": "A", "topic": "Spotlight effect", "hook": "You spill coffee before a meeting.",
                "script": " ".join(s["narration"] for s in F.SCENES)}, p)
        rewrite = " ".join(s["narration"] for s in F.SCENES).replace("spill", "drop").replace("students", "volunteers")
        rep = TH.similarity_report({"production_id": "B", "topic": "Spotlight effect", "hook": "You drop coffee before a meeting.",
                                    "script": rewrite}, TH.load(p))
        self.assertTrue(any(d.startswith("script") for d in rep["duplicates"]), rep)


class TestScriptAndQC(unittest.TestCase):
    def test_banned_phrases(self):
        self.assertEqual(banned_hits("Did you know your brain lies?"), ["did you know"])
        s = _normalise({"scenes": [{"narration": "Hook [S1] text."}], "claims": [{"text": "x", "source_ids": ["S1"]}]},
                       {"S1": "doi:1"}, "experiment_story", "curiosity")
        self.assertEqual(s["scenes"][0]["narration"], "Hook text.")
        self.assertEqual(s["claims"][0]["source_ids"], ["doi:1"])

    def test_qc_routes_critical_failures_to_review(self):
        good = [QC.Check("final", "codec", True, "", 2, True), QC.Check("audio", "loudness", True, "", 1)]
        self.assertEqual(QC.evaluate(good)["status"], "ready_to_upload")
        bad = good + [QC.Check("visual", "black_frames", False, "1.0-2.0", 0.1, True)]
        self.assertEqual(QC.evaluate(bad)["status"], "needs_review")

    def test_upload_txt_has_tracking_steps(self):
        meta = {"title": "T", "alt_titles": [], "description": "D", "tags": ["a"], "pinned_comment": "Q?", "posting_time": "x",
                "altered_content_disclosure": False}
        txt = metadata.upload_txt("HM-1", meta, {"status": "ready_to_upload", "score": 92}, {"risk_score": 10}, ["a.mp4"])
        self.assertIn("Register uploaded video", txt)
        self.assertIn("HM-1", txt)


class TestSecretsNeverLogged(unittest.TestCase):
    def test_redaction(self):
        from pipeline import log
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "AIzaFAKESECRET1234567890"}):
            buf = io.StringIO()
            h = logging.StreamHandler(buf)
            h.addFilter(log._Redactor())
            h.setFormatter(log._JsonFormatter())
            lg = logging.getLogger("redaction-test")
            lg.addHandler(h)
            lg.error("request failed with key AIzaFAKESECRET1234567890")
            self.assertNotIn("AIzaFAKESECRET", buf.getvalue())
            self.assertIn("***", buf.getvalue())




class TestHindiQualityGates(unittest.TestCase):
    def setUp(self):
        import os
        os.environ["HM_LANG"] = "hi"

    def tearDown(self):
        import os
        os.environ.pop("HM_LANG", None)

    def test_lint_catches_slop(self):
        from pipeline import comedy as C
        good = [{"narration": "रात भर पढ़ा, फिर भी सब भूल गए?", "reaction": ""}] + [
            {"narration": f"चिंटू कल के पेपर के लिए रात भर पढ़ रहा है {i}", "reaction": ""} for i in range(6)]
        self.assertEqual(C.lint_script(good), [])
        slow = [{"narration": "चिंटू कल के पेपर के लिए रात भर बैठकर किताबें पढ़ रहा है", "reaction": ""}] + good[1:]
        self.assertIn("hook", " ".join(C.lint_script(slow)))
        late = [dict(g) for g in good]
        late[5]["fact"] = "F1"
        self.assertIn("by scene 3", " ".join(C.lint_script(late)))
        lucky = good[:6] + [{"narration": "और फिर चिंटू एग्ज़ाम में पास हो गया", "reaction": ""}]
        self.assertIn("unearned", " ".join(C.lint_script(lucky)))
        bad = good[:6] + [{"narration": "पर ऐसा क्यों? hippocampus क्या करता है?", "reaction": ""}]
        probs = " ".join(C.lint_script(bad))
        self.assertIn("Devanagari", probs)
        self.assertIn("filler", probs)
        self.assertIn("not a question", probs)
        sci = good[:3] + [{"narration": "गरम तेल में मेलार्ड रिएक्शन शुरू होता है", "reaction": ""}] + good[4:]
        self.assertIn("मेलार्ड", " ".join(C.lint_script(sci)))   # science names in Devanagari (samosa Short)
        nobody = [good[0]] + [{"narration": f"दौड़ते समय पेट के पास तेज़ दर्द होता है {i}", "reaction": ""} for i in range(6)]
        self.assertIn("चिंटू", " ".join(C.lint_script(nobody)))  # hero and setting must arrive by scene 2

    def test_title_drops_hero_name(self):
        from pipeline import comedy as C
        sc = {"hook": "खुद को गुदगुदी करने पर हंसी क्यों नहीं आती?", "working_title": "x"}
        self.assertEqual(C.pick_title(["चिंटू का बासी सेब रहस्य 🍎", "सेब काटते ही भूरा क्यों हो जाता है? 🍎"], "चिंटू", sc),
                         "सेब काटते ही भूरा क्यों हो जाता है? 🍎")
        self.assertEqual(C.pick_title(["चिंटू की उबासी"], "चिंटू", sc), sc["hook"])
        self.assertEqual(C.clean_tags(["US audience", "The Hidden Mind", "sleep paralysis"]), ["sleep paralysis"])
        long = [{"narration": "एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह", "reaction": ""}]
        self.assertIn("too long", " ".join(C.lint_script(long)))

    def test_hindi_story_never_uses_backup_models(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import llm as LLM
        used = []

        class Gem:
            slow = []

            def generate(self, *a, lite=True, **k):
                used.append(("gemini", lite))
                raise LLM.LLMUnavailable("503 overloaded")

        class Groq:
            name = "groq"

            def complete(self, *a, only=None, **k):
                if only:  # the strong fallback asks only for Groq's large models; they are busy here
                    assert not any("gpt-oss" in o for o in only)
                    used.append(("groq-large", None))
                    raise LLM.LLMUnavailable("groq: busy")
                used.append(("groq", None))
                return '{"ok": true}'

        g = Gem()
        r = LLM.Router.__new__(LLM.Router)
        r.temperature, r.gemini, r.providers = 0.7, g, [g, Groq()]
        with mock.patch.object(LLM, "CACHE", Path(tempfile.mkdtemp())), mock.patch.object(LLM.time, "sleep"):
            with self.assertRaises(LLM.StrongModelUnavailable):
                r.generate("x", purpose="comedy_script", cache=False)
            self.assertEqual([u for u in used if u[0] == "gemini"], [("gemini", False)] * 3)   # waited and retried
            self.assertNotIn(("groq", None), used)                     # never the weak backup
            used.clear()
            from pipeline import lang as _lang
            with mock.patch.object(_lang, "is_english", return_value=True), \
                 self.assertRaises(LLM.StrongModelUnavailable):        # English 3D scripts too (2026-12-10)
                r.generate("x2", purpose="comedy_review:question", cache=False)
            self.assertNotIn(("groq", None), used)
            used.clear()
            self.assertEqual(r.generate("y", purpose="comedy_check", cache=False), '{"ok": true}')  # checks may

    def test_hindi_story_falls_back_to_gemma_only(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import llm as LLM
        asked = []

        class Gem:
            slow = []

            def generate(self, *a, **k):
                raise LLM.LLMUnavailable("429 quota")

        class OpenRouter:
            name = "openrouter"

            def complete(self, prompt, system, json_mode, temp, fast, only=None):
                asked.append(only)
                return '{"by": "gemma"}'

        class Groq:
            name = "groq"

            def complete(self, *a, only=None, **k):
                if not only or any("gpt-oss" in o for o in only):
                    raise AssertionError("the weak backup must never write Hindi scripts")
                raise LLM.LLMUnavailable("groq: busy")

        g = Gem()
        r = LLM.Router.__new__(LLM.Router)
        r.temperature, r.gemini, r.providers = 0.7, g, [g, Groq(), OpenRouter()]
        with mock.patch.object(LLM, "CACHE", Path(tempfile.mkdtemp())), mock.patch.object(LLM.time, "sleep"):
            self.assertEqual(r.generate("x", purpose="comedy_script", cache=False), '{"by": "gemma"}')
        self.assertEqual(asked, [LLM.STRONG_FALLBACK_HI])


class TestNextSlot(unittest.TestCase):
    def _ns(self, tmp, hist=None, hi=None, story=None, approved=True):
        import importlib.util, json
        from pathlib import Path
        (tmp / "data" / "hi").mkdir(parents=True)
        (tmp / "data" / "en_story").mkdir(parents=True)
        (tmp / "channels").mkdir()
        (tmp / "channel.json").write_text(json.dumps({"samples_approved": approved, "daily_slots": ["build", "science"]}))
        (tmp / "channels" / "hi.json").write_text(json.dumps({"samples_approved": True, "shorts_per_day": 2}))
        for path, vids in (("data/history.json", hist), ("data/hi/history.json", hi), ("data/en_story/history.json", story)):
            (tmp / path).write_text(json.dumps({"videos": vids or []}))
        spec = importlib.util.spec_from_file_location("next_slot", Path(__file__).resolve().parent.parent / "tools" / "next_slot.py")
        ns = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ns)
        ns.ROOT, ns.LOG = tmp, tmp / "data" / "slot_log.json"
        return ns

    def test_two_plus_two_order_counts_and_attempt_cap(self):
        import tempfile
        from pathlib import Path
        from pipeline import topic_selector
        day = "2026-11-20"
        ns = self._ns(Path(tempfile.mkdtemp()), hist=[{"pillar": "how_its_built", "generated_at": day + "T08:40:00"}],
                      hi=[{"generated_at": day + "T10:50:00"}])
        self.assertEqual(ns.BODY, set(topic_selector.GROUPS["body"]))
        self.assertEqual(ns.SCIENCE, set(topic_selector.GROUPS["science"]))
        self.assertEqual(ns.plan(), ["hindi", "build", "hindi", "science"])
        self.assertEqual(ns.group_of("how_its_built"), "build")
        self.assertEqual(ns.BUILD, set(topic_selector.GROUPS["build"]))
        self.assertEqual(ns.next_slot(day), "hindi")                # 1 of 2 Hindi done -> the second one
        for _ in range(4):
            ns.mark("hindi", day)
        self.assertEqual(ns.next_slot(day), "science")              # Hindi gave up after 2 tries per Short
        self.assertEqual(ns.next_slot("2026-11-21"), "hindi")       # a new day starts over
        ns2 = self._ns(Path(tempfile.mkdtemp()), hi=[{"generated_at": day + "T01:00:00"}] * 2, approved=False)
        self.assertEqual(ns2.next_slot(day), "none")                # English not approved, Hindi done

    def test_hindi_waits_for_gemini_reset(self):
        import json, tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        day = "2026-12-08"
        tmp = Path(tempfile.mkdtemp())
        ns = self._ns(tmp)
        (tmp / "channels" / "hi.json").write_text(json.dumps({"samples_approved": True, "shorts_per_day": 2,
                                                              "make_after_utc": "08:15"}))
        self.assertEqual(ns.next_slot(day, datetime(2026, 12, 8, 4, 20, tzinfo=timezone.utc)), "build")   # English first
        self.assertEqual(ns.next_slot(day, datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc)), "hindi")   # after reset
        (tmp / "channels" / "hi.json").write_text(json.dumps({"samples_approved": True, "shorts_per_day": 2,
                                                              "make_after_utc": None}))
        self.assertEqual(ns.next_slot(day, datetime(2026, 12, 8, 1, 41, tzinfo=timezone.utc)), "hindi")   # no wait
        real = json.loads((Path(__file__).resolve().parent.parent / "channels" / "hi.json").read_text(encoding="utf-8"))
        self.assertIsNone(real["make_after_utc"])  # owner 2026-12-16: Claude writes, so Hindi is made at the first start

    def test_postponed_is_not_a_failed_attempt(self):
        import tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        day = "2026-12-01"
        ns = self._ns(Path(tempfile.mkdtemp()))
        t0 = datetime(2026, 12, 1, 16, 0, tzinfo=timezone.utc)
        for _ in range(3):                      # 3 postponements would have used up both Hindi attempts before
            ns.mark("hindi", day)
            ns.postponed("hindi", day, t0)
        self.assertEqual(ns.next_slot(day, t0), "build")                 # skipped for now: the chain moves on
        later = datetime(2026, 12, 1, 18, 45, tzinfo=timezone.utc)
        self.assertEqual(ns.next_slot(day, later), "hindi")              # retried at a later start

    def test_actions_budget_limits_production(self):
        import tools.next_slot as ns
        from datetime import datetime, timezone
        now = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)   # 21 days left including today
        self.assertIsNone(ns.shorts_affordable(now, None))           # unknown usage: no limit
        self.assertEqual(ns.shorts_affordable(now, (900, 0)), 4)     # (2700-900)/21 = 85 min -> 4 Shorts
        self.assertEqual(ns.shorts_affordable(now, (2400, 0)), 0)    # 14 min a day left: none
        self.assertEqual(ns.shorts_affordable(now, (2700, 0)), 0)    # budget reached: stop
        self.assertEqual(ns.next_slot("2026-12-11", now, used=(2700, 0)), "none")

    def test_next_publish_time_skips_taken_and_too_soon(self):
        import json, tempfile
        from datetime import datetime, timezone
        from pathlib import Path
        from unittest import mock
        from pipeline import youtube_upload as YU
        led = Path(tempfile.mkdtemp()) / "l.json"
        led.write_text(json.dumps({"a": {"publish_at": "2026-11-20T07:00:00Z", "secret": "K"}}))
        ch = {"publish": {"tz": "Asia/Kolkata", "times": ["12:30", "19:30"]}}
        with mock.patch.object(YU, "LEDGER", led):
            now = datetime(2026, 11, 20, 5, 0, tzinfo=timezone.utc)                    # 10:30 IST
            self.assertEqual(YU.next_publish_time(ch, "K", now), "2026-11-20T14:00:00Z")  # 12:30 IST taken
            self.assertEqual(YU.next_publish_time(ch, "OTHER", now), "2026-11-20T07:00:00Z")
            late = datetime(2026, 11, 20, 13, 30, tzinfo=timezone.utc)                  # 19:00 IST: too soon
            self.assertEqual(YU.next_publish_time(ch, "K", late), "2026-11-21T07:00:00Z")
            self.assertIsNone(YU.next_publish_time({}, "K", now))
        body = YU.body_for({"title": "t", "description": "d"}, True, "2026-11-21T07:00:00Z")
        self.assertEqual((body["status"]["privacyStatus"], body["status"]["publishAt"]), ("private", "2026-11-21T07:00:00Z"))


class TestPriorityTopics(unittest.TestCase):
    def test_takes_first_matching_and_removes_it(self):
        import json, tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import make_short as M
        p = Path(tempfile.mkdtemp()) / "q.json"
        p.write_text(json.dumps([{"group": "psychology", "topic": "A"}, {"group": "body", "topic": "B"}]))
        with mock.patch.object(M, "PRIORITY", p):
            self.assertEqual(M.take_priority_topic("body")["topic"], "B")
            self.assertIsNone(M.take_priority_topic("science"))
            self.assertEqual([x["topic"] for x in json.loads(p.read_text())], ["A"])


class TestPacingAndSafety(unittest.TestCase):
    def test_cut_finds_paraphrased_unverified_claims(self):
        from pipeline.make_short import cut_sentences
        s = {"scenes": [{"scene": 1, "narration": "Tetris can block a flashback."},
                        {"scene": 2, "narration": "Volunteers watched footage. One group played Tetris for twenty minutes."},
                        {"scene": 3, "narration": "Players had fewer intrusive memories, cut by half."}], "claims": []}
        d, n = cut_sentences(s, ["Another group played Tetris for twenty minutes.",
                                 "Playing Tetris after distress reduces intrusive memories by half.",
                                 "Anatomists at the University of Sofia mapped a model."])
        self.assertEqual(n, 2)
        self.assertEqual([x["narration"] for x in d["scenes"]], ["Tetris can block a flashback.", "Volunteers watched footage."])
        self.assertEqual(d["hook"], "Tetris can block a flashback.")

    def test_long_scene_is_split_at_sentence(self):
        from pipeline.scriptwriter import split_long_scenes
        s = {"scenes": [{"scene": 1, "beat": "hook", "narration": "One two three four five six seven. Eight nine ten eleven twelve thirteen fourteen."},
                        {"scene": 2, "beat": "end", "narration": "Short line here."}]}
        out = split_long_scenes(s)
        self.assertEqual([x["narration"] for x in out["scenes"]],
                         ["One two three four five six seven.", "Eight nine ten eleven twelve thirteen fourteen.", "Short line here."])
        self.assertEqual([x["scene"] for x in out["scenes"]], [1, 2, 3])

    def test_soften_prompt(self):
        from pipeline.illustrator import soften
        self.assertNotIn("victim", soften("a lone victim in the rain").lower())


class TestPrivateUpload(unittest.TestCase):
    def test_body_is_always_private(self):
        from pipeline import youtube_upload as YU
        b = YU.body_for({"title": "x" * 150, "description": "d", "tags": ["a", "b c"]}, synthetic=True)
        self.assertEqual(b["status"]["privacyStatus"], "private")
        self.assertFalse(b["status"]["selfDeclaredMadeForKids"])
        self.assertTrue(b["status"]["containsSyntheticMedia"])
        self.assertEqual(len(b["snippet"]["title"]), 100)
        self.assertNotIn("publishAt", b["status"])

    def test_broad_scopes_refused(self):
        from pipeline import youtube_upload as YU
        YU.check_scopes({YU.UPLOAD_SCOPE})
        with self.assertRaises(YU.UploadRefused):
            YU.check_scopes({YU.UPLOAD_SCOPE, "https://www.googleapis.com/auth/youtube"})
        with self.assertRaises(YU.UploadRefused):
            YU.check_scopes({"https://www.googleapis.com/auth/youtube.force-ssl"})

    def test_blocking_failures_are_not_uploaded(self):
        from pipeline import youtube_upload as YU
        ok_qc = {"checks": [{"name": "editorial_gate", "passed": False}, {"name": "resolution", "passed": True}]}
        self.assertTrue(YU.should_upload(ok_qc, {"route": "needs_review"})[0])
        self.assertFalse(YU.should_upload({"checks": [{"name": "claim_accuracy", "passed": False}]}, {"route": "approved"})[0])
        self.assertFalse(YU.should_upload(ok_qc, {"route": "rejected"})[0])

    def test_upload_flow_private_and_deduplicated(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import youtube_upload as YU
        tmp = Path(tempfile.mkdtemp())
        vid = tmp / "v.mp4"
        vid.write_bytes(b"0" * 1000)
        calls = []

        class Req:
            def next_chunk(self):
                return None, {"id": "abcdefghijk", "status": {"privacyStatus": "private"}}

        class Videos:
            def insert(self, **kw):
                calls.append(kw)
                return Req()

        class YT:
            def videos(self):
                return Videos()

        with mock.patch.object(YU, "LEDGER", tmp / "ledger.json"), mock.patch.object(YU, "_client", lambda *a: YT()), \
                mock.patch("googleapiclient.http.MediaFileUpload", lambda *a, **k: object()):
            r1 = YU.upload_private(vid, {"title": "t", "description": "d", "tags": []}, True, "HM-X")
            r2 = YU.upload_private(vid, {"title": "t", "description": "d", "tags": []}, True, "HM-X")
        self.assertEqual(r1["video_id"], "abcdefghijk")
        self.assertEqual(r2["video_id"], "abcdefghijk")
        self.assertEqual(len(calls), 1)  # second call hit the ledger, no second upload
        self.assertEqual(calls[0]["body"]["status"]["privacyStatus"], "private")
        self.assertFalse(calls[0]["notifySubscribers"])


class TestFreeProviderRouter(unittest.TestCase):
    def _router(self, providers, gemini=None):
        from pipeline import llm as LLM
        r = LLM.Router.__new__(LLM.Router)
        r.temperature, r.gemini, r.providers = 0.5, gemini, providers
        return r

    def test_falls_back_when_gemini_exhausted(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import llm as LLM

        class Gem:
            def generate(self, *a, **k):
                raise LLM.LLMUnavailable("all Gemini models failed or exhausted")

        class Groq:
            name = "groq"

            def complete(self, prompt, system, json_mode, temperature, fast):
                return '{"ok": true, "by": "groq"}'

        g = Gem()
        r = self._router([g, Groq()], gemini=g)
        with mock.patch.object(LLM, "CACHE", Path(tempfile.mkdtemp())):
            self.assertEqual(r.json("x", purpose="setup_check"), {"ok": True, "by": "groq"})

    def test_writing_prefers_open_models_over_gemini_lite(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import llm as LLM
        seen = []

        class Gem:
            def generate(self, *a, lite=True, **k):
                seen.append(("gemini", lite))
                if not lite:
                    raise LLM.LLMUnavailable("flash quota exhausted")
                return '{"by": "lite"}'

        class Groq:
            name = "groq"

            def complete(self, *a):
                seen.append(("groq", None))
                return '{"by": "groq"}'

        g = Gem()
        r = self._router([g, Groq()], gemini=g)
        with mock.patch.object(LLM, "CACHE", Path(tempfile.mkdtemp())):
            self.assertEqual(r.json("x", purpose="script_write"), {"by": "groq"})
            self.assertEqual(seen, [("groq", None)])          # Gemini's full models are kept for Hindi scripts
            seen.clear()
            self.assertEqual(r.json("y", purpose="claim_extract"), {"by": "lite"})
            self.assertEqual(seen, [("gemini", True)])

    def test_all_fail_raises(self):
        from pipeline import llm as LLM

        class Bad:
            name = "bad"

            def complete(self, *a, **k):
                raise LLM.LLMUnavailable("nope")

        with self.assertRaises(LLM.LLMUnavailable):
            self._router([Bad()]).generate("x", cache=False)

    def test_gemini_only_features_absent_without_gemini(self):
        r = self._router([object()])
        self.assertFalse(hasattr(r, "client"))

    def test_think_tags_stripped_and_free_only_listing(self):
        from unittest import mock
        from pipeline import llm as LLM
        spec = next(s for s in LLM.PROVIDERS if s["name"] == "openrouter")
        with mock.patch.object(LLM, "secret", lambda k: "k"):
            p = LLM.OpenAICompat(spec)

        class R:
            status_code = 200
            headers = {}
            def __init__(self, data): self._d = data
            def raise_for_status(self): pass
            def json(self): return self._d

        listing = {"data": [{"id": "deepseek/deepseek-chat:free"}, {"id": "openai/gpt-5"}, {"id": "meta-llama/llama-3.3-70b-instruct:free"}]}
        answer = {"choices": [{"message": {"content": "<think>hmm</think>{\"a\": 1}"}}]}
        with mock.patch.object(p.requests, "get", lambda *a, **k: R(listing)), \
                mock.patch.object(p.requests, "post", lambda *a, **k: R(answer)):
            self.assertNotIn("openai/gpt-5", p.models)
            self.assertEqual(p.complete("q", None, True, 0.2, True), '{"a": 1}')


class TestOpenModelRanking(unittest.TestCase):
    def test_size_and_preference_ranking(self):
        from pipeline.llm import rank_open_models
        names = ["allam-2-7b", "openai/gpt-oss-20b", "inclusionai/ling-3.2-flash:free", "qwen/qwen3-235b-a22b:free",
                 "openai/gpt-oss-120b", "meta-llama/llama-3.3-70b-instruct:free", "x/some-model-preview:free"]
        out = rank_open_models(names, ("gpt-oss-120b", "llama-3.3-70b"), {"inclusionai/ling-3.2-flash:free": 128000})
        self.assertEqual(out[:2], ["openai/gpt-oss-120b", "meta-llama/llama-3.3-70b-instruct:free"])
        self.assertLess(out.index("qwen/qwen3-235b-a22b:free"), out.index("inclusionai/ling-3.2-flash:free"))
        self.assertEqual(set(out[-2:]), {"allam-2-7b", "x/some-model-preview:free"})


class TestObjectListItems(unittest.TestCase):
    def test_examples_as_objects_do_not_crash(self):
        from pipeline.topic_history import _texts
        t = _texts({"topic": "t", "examples": [{"example": "coffee spill"}, "plain"], "hook": "h", "script": "s"})
        self.assertIn("coffee spill", t["examples"])

    def test_run_number_seeds_unique_ids(self):
        import os, tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import make_short as MS
        with mock.patch.dict(os.environ, {"GITHUB_RUN_NUMBER": "215"}), mock.patch.object(MS, "ROOT", Path(tempfile.mkdtemp())):
            pid = MS.new_production_id(Path(tempfile.mkdtemp()))
        self.assertTrue(pid.endswith("-45"), pid)


class TestBusyFreeModels(unittest.TestCase):
    def test_rate_limited_model_cools_down_instead_of_being_dropped(self):
        from unittest import mock
        from pipeline import llm as LLM
        spec = next(x for x in LLM.PROVIDERS if x["name"] == "openrouter")
        with mock.patch.object(LLM, "secret", lambda k: "k"):
            p = LLM.OpenAICompat(spec)
        p._models = ["google/gemma-4-31b-it:free"]

        class R:
            status_code = 429
            headers = {}
            text = "rate-limited upstream"

        with mock.patch.object(type(p), "models", new_callable=mock.PropertyMock, return_value=p._models), \
             mock.patch.object(p.requests, "post", return_value=R()), mock.patch.object(LLM.time, "sleep"):
            with self.assertRaises(LLM.LLMUnavailable):
                p.complete("x", None, False, 0.5, False, only=("gemma-4-31b",))
        self.assertNotIn("google/gemma-4-31b-it:free", p.exhausted)          # not struck off for the run
        self.assertIn("google/gemma-4-31b-it:free", p.cooldown)              # just rests for a moment

    def test_groq_strong_model_found_beyond_top_six(self):
        from unittest import mock
        from pipeline import llm as LLM
        spec = next(x for x in LLM.PROVIDERS if x["name"] == "groq")
        with mock.patch.object(LLM, "secret", lambda k: "k"):
            p = LLM.OpenAICompat(spec)
        names = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.1-8b-instant", "a/x-70b", "b/y-70b", "c/z-70b",
                 "minimax/minimax-m2.7"]

        class Listing:
            def raise_for_status(self): pass
            def json(self): return {"data": [{"id": n} for n in names]}

        class Ok:
            status_code = 200
            def raise_for_status(self): pass
            def json(self): return {"choices": [{"message": {"content": "hi"}}]}

        with mock.patch.object(p.requests, "get", return_value=Listing()), \
             mock.patch.object(p.requests, "post", return_value=Ok()) as post:
            self.assertEqual(p.complete("x", None, False, 0.5, False, only=LLM.STRONG_FALLBACK_GROQ), "hi")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "minimax/minimax-m2.7")  # never gpt-oss


class TestTopicResearchCheck(unittest.TestCase):
    def test_only_topics_with_abstracts_pass(self):
        from unittest import mock
        from pipeline import comedy as C, research
        from pipeline.source_manager import Source
        good = [Source(title=f"Paper {i}", kind="journal-article", abstract="A real abstract. " * 20) for i in range(2)]
        bad = [Source(title="No abstract", kind="journal-article", abstract=None)]
        with mock.patch.object(research, "search", side_effect=lambda q, **k: good if "crow" in q[0] else bad):
            self.assertTrue(C.researchable({"topic": "Crows", "search_queries": ["crow face memory"]}))
            self.assertFalse(C.researchable({"topic": "Spoons", "search_queries": ["metal spoon chai"]}))


class TestNarrationSkipsEmptySentences(unittest.TestCase):
    def test_punctuation_only_sentence_is_not_sent_to_tts(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import numpy as np
        from pipeline import voice
        sent = []

        def fake(self, text, voice_name, wpm):
            import re as _re
            if not _re.search(r"\w", text):
                raise RuntimeError("Edge TTS returned no audio")
            sent.append(text)
            n = len(text.split())
            return np.zeros(int(voice.SR * 0.3 * n), dtype=np.float32), [(i * 0.3, i * 0.3 + 0.25) for i in range(n)]
        scenes = [{"narration": "—"}, {"narration": "दूसरी लाइन भी यहाँ है।"}]
        with mock.patch.object(voice.EdgeEngine, "synth_words", fake):
            nar, timing = voice.narrate(scenes, Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()),
                                        "edge:hi-IN-MadhurNeural", 150, "edge:hi-IN-SwaraNeural", "tight")
        self.assertTrue(all(t.strip() for t in sent))
        self.assertEqual(len(timing), 2)
        from pipeline import comedy as C
        self.assertEqual(len(C.clean_script({"scenes": [{"narration": " ! "}, {"narration": "ok line"}]}, 1)), 1)


class TestEdgeRetryNudgesRate(unittest.TestCase):
    def test_retry_uses_a_slightly_different_rate(self):
        """Dec 8: Edge returned no audio for 'ताकि साफ दिखे।' at exactly -3% but worked at -2%/-4%."""
        import sys
        import tempfile
        import types
        from pathlib import Path
        from unittest import mock
        from pipeline import voice
        rates = []

        class Comm:
            def __init__(self, text, name, rate, **kw):
                self.rate = rate
                rates.append(rate)

            async def stream(self):
                if self.rate == "-3%":
                    return
                yield {"type": "audio", "data": b"x"}
        fake = types.SimpleNamespace(Communicate=Comm)
        eng = voice.EdgeEngine(Path(tempfile.mkdtemp()))
        with mock.patch.dict(sys.modules, {"edge_tts": fake}), mock.patch("time.sleep"), \
                mock.patch("subprocess.run", return_value=types.SimpleNamespace(stdout=b"\0" * 8)):
            eng.synth_words("ताकि साफ दिखे।", "hi-IN-MadhurNeural", 160)
        self.assertEqual(rates[0], "-3%")
        self.assertEqual(len(rates), 2)
        self.assertNotEqual(rates[1], "-3%")


class TestStoryObjects(unittest.TestCase):
    """Owner, Dec 8: the hero must interact with the topic, not stand still making faces."""
    def test_clean_objects_keeps_valid_and_drops_junk(self):
        from pipeline import story_objects as SO
        out = SO.clean_objects({"objects": [{"kind": "bubble", "at": "hero_hand", "motion": "grow", "label": "x" * 40},
                                            {"kind": "dragon"}, {"kind": "rain", "at": "nowhere", "motion": "?"}],
                                "hero_does": "dance", "zoom": {"object": 5}})
        self.assertEqual([o["kind"] for o in out["objects"]], ["bubble", "rain"])
        self.assertEqual(out["objects"][1]["at"], "center")
        self.assertLessEqual(len(out["objects"][0]["label"]), 22)
        self.assertEqual(out["hero_does"], "point")     # invalid -> point at the object
        self.assertIsNone(out["zoom"])                  # index out of range

    def test_hero_moves_and_stays_clear_of_objects(self):
        from pipeline import story_objects as SO
        objs = SO.clean_objects({"objects": [{"kind": "bubble", "at": "right", "size": "xl"}]})["objects"]
        x0, act0, _ = SO.hero_plan(objs, "walk_to", 0.0, 3.0)
        x1, act1, _ = SO.hero_plan(objs, "walk_to", 2.9, 3.0)
        self.assertEqual(act0, "walk")
        self.assertGreater(x1, x0)
        bx = SO.ANCHORS["right"][0] * SO.W
        self.assertGreater(bx - x1, SO.SIZES["xl"])     # stops beside the bubble, not inside it
        mid = SO.clean_objects({"objects": [{"kind": "bubble", "at": "center", "size": "xl"}]})["objects"]
        self.assertLess(SO.hero_home(mid), SO.W * 0.3)

    def test_scene_with_objects_renders_and_changes_over_time(self):
        import tempfile
        from pathlib import Path
        from PIL import Image, ImageChops, ImageDraw
        from pipeline import stickman, story_objects as SO
        spec = stickman.clean_scene({"action": "talk", "set": "outdoor",
                                     "objects": [{"kind": "bubble", "at": "right", "motion": "thin", "label": "परत"}],
                                     "hero_does": "point", "zoom": {"object": 0, "label": "दो परतें"}}, 1)
        frames = []
        for t in (0.2, 2.0):
            img = Image.new("RGB", (SO.W * SO.S, SO.H * SO.S), (255, 255, 255))
            d = ImageDraw.Draw(img)
            sk = stickman.draw_figure(d, "point", "happy", SO.W * 0.3, t)
            SO.draw_objects(d, {**spec, "objects": [dict(o) for o in spec["objects"]]}, t, 3.0, sk)
            SO.draw_zoom(d, spec, t, 3.0, sk)
            frames.append(img.reduce(4))
        self.assertIsNotNone(ImageChops.difference(*frames).getbbox())
        out = Path(tempfile.mkdtemp()) / "s.mp4"
        stickman.render_scene(spec, 0.5, [], out, 1)
        self.assertGreater(out.stat().st_size, 1000)

    def test_every_object_kind_draws(self):
        from PIL import Image, ImageDraw
        from pipeline import story_objects as SO
        img = Image.new("RGB", (SO.W * SO.S, SO.H * SO.S), (255, 255, 255))
        d = ImageDraw.Draw(img)
        for k in SO.OBJECTS:
            for m in SO.MOTIONS:
                o = SO.clean_objects({"objects": [{"kind": k, "at": "center", "to": "right", "motion": m}]})["objects"]
                SO.draw_objects(d, {"objects": o}, 1.0, 2.0, None)

    def test_script_prompts_ask_for_objects_and_bare_scenes_never_block(self):
        from pipeline import comedy as C, story_objects as SO
        self.assertIn("{visuals}", C.SCRIPT_PROMPT)
        self.assertIn("{visuals}", C.SCRIPT_PROMPT_EN)
        bare = [{"narration": "एक दो तीन", "objects": []} for _ in range(6)]
        self.assertFalse(any("object" in m for m in C.lint_script(bare)))   # missing visuals never block a Short
        filled = SO.fill_objects({"narration": "x", "props": ["mosquito"]})
        self.assertEqual(filled["objects"][0]["kind"], "mosquito")
        self.assertEqual(SO.fill_objects({"narration": "x", "props": []})["objects"], [])


class TestMonetizationSafety(unittest.TestCase):
    def test_health_finance_legal_topics_are_blocked(self):
        from pipeline import comedy as C
        for bad in ("Health benefits of copper water", "Why copper bottles kill harmful bacteria", "Sleep better tips",
                    "Home remedies for a cold", "How to invest your pocket money", "Why this law exists"):
            self.assertTrue(C.risky(bad), bad)
        for ok in ("Why crows remember human faces", "Why your ears pop on a mountain road", "Why onions make you cry",
                   "Why you cannot tickle yourself", "Why ceiling fans feel cooler"):
            self.assertFalse(C.risky(ok), ok)

    def test_english_is_locked_to_two_alternating_series(self):
        import os
        from pipeline import comedy as C
        os.environ.pop("HM_LANG", None)
        self.assertEqual(C.pillar_weights({"videos": []}, ["body_funny"]), {"body_funny": 0.0, "agar_aisa_ho": 1.5})
        self.assertEqual(C.pillar_weights({"videos": []}, ["agar_aisa_ho"]), {"body_funny": 1.5, "agar_aisa_ho": 0.0})

    def test_no_doctor_persona_or_hospital(self):
        from pipeline import comedy as C
        sc = C.clean_script({"scenes": [{"narration": "line one here", "with": "doctor", "set": "hospital"}]}, 1)[0]
        self.assertEqual((sc["with"], sc["set"]), ("teacher", "school"))
        self.assertIn("never what is good or bad for you", C.TOPIC_PROMPT)
        self.assertIn("never what is good or bad for you", C.TOPIC_PROMPT_EN)


class TestProvenTopics(unittest.TestCase):
    def test_english_topics_come_from_hindi_winners(self):
        import json, tempfile
        from pathlib import Path
        from unittest import mock
        from pipeline import comedy as C, topic_history
        tmp = Path(tempfile.mkdtemp())
        stats, hist = tmp / "stats.json", tmp / "hi.json"
        stats.write_text(json.dumps({"YOUTUBE_TOKEN_JSON_HI": {"videos": [
            {"id": "a", "views": 1149, "privacy": "public"}, {"id": "b", "views": 912, "privacy": "public"},
            {"id": "c", "views": 120, "privacy": "public"}, {"id": "d", "views": 5000, "privacy": "private"}]}}))
        topic_history.save({"version": 2, "videos": [
            {"production_id": "1", "topic": "Why you cannot tickle yourself", "youtube": "a"},
            {"production_id": "2", "topic": "Crows remember human faces", "youtube": "b"},
            {"production_id": "3", "topic": "Low views topic", "youtube": "c"},
            {"production_id": "4", "topic": "Private one", "youtube": "d"}]}, hist)
        with mock.patch.object(C, "STATS", stats), mock.patch.object(C, "HIST", hist):
            self.assertEqual(C.proven_hindi_topics([]), ["Why you cannot tickle yourself", "Crows remember human faces"])
            self.assertEqual(C.proven_hindi_topics(["Why you cannot tickle yourself"]), ["Crows remember human faces"])


class TestBuildFormat(unittest.TestCase):
    def test_focus_text_keeps_intro_and_relevant_parts(self):
        from pipeline.research import focus_text
        paras = ["Intro paragraph about the castle and its parts " * 3, "Second intro paragraph for context " * 3,
                 "History of kings and wars in the twelfth century " * 3, "The moat is a deep ditch filled with water " * 3]
        out = focus_text("\n".join(paras), ["moat"], 600)
        self.assertIn("Intro paragraph", out)
        self.assertIn("moat is a deep ditch", out)
        self.assertNotIn("kings and wars", out)


    def test_topic_sources_rules_and_style(self):
        from unittest import mock
        from pipeline import build_format as BF, research, scriptwriter
        from pipeline.evidence_validator import verify_bibliographic
        from pipeline.llm import ReplayLLM
        from pipeline.source_manager import Source
        llm = ReplayLLM({"topic_candidates": {"candidates": [
            {"topic": "How a hole becomes a well", "subject": "water well", "wikipedia_queries": ["water well"],
             "key_parts": ["shaft", "casing", "bucket", "windlass"],
             "steps": 6, "visual": 9, "surprise": 7},
            {"topic": "How a ditch becomes a trench", "subject": "trench", "wikipedia_queries": ["trench"],
             "steps": 6, "visual": 9, "surprise": 9}]}})
        t = BF.select_topic(llm, {"videos": [{"topic": "How a ditch becomes a trench", "format": "build_chain"}]})
        self.assertEqual(t["topic"], "How a hole becomes a well")          # never repeats a past build topic
        self.assertEqual((t["story_format"], t["pillar"]), ("build_chain", "how_its_built"))
        wiki = Source(title="Water well", authors=["Wikipedia contributors"], url="https://en.wikipedia.org/wiki/Water_well",
                      kind="encyclopedia", abstract="A water well is an excavation ... " * 30)
        with mock.patch.object(research, "wikipedia", return_value=[wiki]):
            srcs = BF.sources_for(t)
        self.assertEqual(len(srcs), 1)
        self.assertTrue(verify_bibliographic(srcs[0]).bibliographic_verified)
        self.assertEqual(srcs[0].study_design, "reference")
        self.assertEqual(srcs[0].short_cite, "Wikipedia: Water well")
        seen = {}

        def capture(prompt):
            seen["p"] = prompt
            return {"scenes": [{"narration": "If you dig a hole, you've got a well."}] * 5, "claims": []}
        sw = ReplayLLM({"script_write": capture})
        scriptwriter.write(sw, t, srcs, {"target_duration_range": BF.DURATION, "narration_target_wpm": 160}, {})
        self.assertIn("BUILD IT STEP BY STEP", seen["p"])
        self.assertIn("11-14", seen["p"])
        self.assertIn("NO history", seen["p"])
        self.assertIn("shaft, casing, bucket, windlass", seen["p"])
        self.assertEqual(t["key_parts"], ["shaft", "casing", "bucket", "windlass"])
        board = BF.style_board({"scenes": [{"narration": "So you line it with stones. This is the casing.",
                                            "visual_type": "stock", "image_prompt": "stone lining"}]},
                               {"topic": t["topic"], "subject": "water well"})
        sc = board["scenes"][0]
        self.assertEqual((sc["visual_type"], sc["callout"]), ("illustration", "CASING"))
        self.assertIn("isometric 3D cutaway", sc["image_prompt"])


class TestMotionAndPlates(unittest.TestCase):
    """2026-12-09: scenes were one held picture on a flat colour; now a new shot about every 2.3 s, painted places."""

    def test_shot_plan_cuts_and_varies(self):
        from pipeline import stickman
        plan = stickman.shot_plan(7.0, 2, 42, friend=True)
        self.assertEqual(len(plan), 3)
        self.assertEqual(plan[0][0], 0.0)
        self.assertTrue(all(a[1] != b[1] for a, b in zip(plan, plan[1:])))
        self.assertEqual(plan, stickman.shot_plan(7.0, 2, 42, friend=True))  # audio uses the same cuts
        self.assertEqual(stickman.shot_cuts(1.5, 0, 1), [])

    def test_latin_text_gets_latin_font(self):
        from pipeline import stickman
        self.assertIn("Inter", stickman.text_font("WAIT, WHAT?!", 40).path)
        self.assertIn("Devanagari", stickman.text_font("भाई क्या?!", 40).path)

    def test_places_feed_plates(self):
        from pipeline import comedy, plates
        sc = comedy.clean_script({"scenes": [{"narration": "Why do fingers wrinkle?", "place": "  sunny  swimming pool "},
                                             {"narration": "Because of nerves.", "place": "sunny swimming pool"}]}, 0)
        self.assertEqual(sc[0]["place"], "sunny swimming pool")
        with mock.patch("pipeline.illustrator.illustrate_all", return_value=[(Path("p.jpg"), "test")]) as ill:
            out = plates.make_plates(sc, "wrinkly fingers", 1, Path(tempfile.mkdtemp()))
        self.assertEqual(out, {"sunny swimming pool": "p.jpg"})
        self.assertEqual(len(ill.call_args[0][0]), 1)
        self.assertIn("NO people", ill.call_args.kwargs["style"])


    def test_length_follows_watch_time(self):
        from pipeline import comedy
        self.assertEqual(comedy.fit_duration([20, 32], None), [20, 32])
        self.assertEqual(comedy.fit_duration([20, 32], 18), [20, 26])   # 18 s watched -> 26 s video (~70% seen)
        self.assertEqual(comedy.fit_duration([20, 32], 30), [20, 32])   # never above the configured maximum
        self.assertEqual(comedy.fit_duration([20, 32], 8), [20, 24])    # never below 20 s
        stats = {"YOUTUBE_TOKEN_JSON_HI": {"videos": [
            {"privacy": "public", "views": 400, "avg_view_seconds": s_, "published": f"2026-12-0{i}"}
            for i, s_ in enumerate([14, 18, 22, 15, 20, 99], 1)]}, "YOUTUBE_TOKEN_JSON": {"videos": []}}
        stats["YOUTUBE_TOKEN_JSON_HI"]["videos"][-1]["views"] = 3   # too few views to count
        d = Path(tempfile.mkdtemp())
        (d / "s.json").write_text(json.dumps(stats), encoding="utf-8")
        with mock.patch("pipeline.comedy.STATS", d / "s.json"):
            self.assertEqual(comedy.watch_seconds(True), 18.0)
            self.assertIsNone(comedy.watch_seconds(False))

class TestEditorialBar(unittest.TestCase):
    def test_channel_editorial_bar(self):
        from types import SimpleNamespace
        from pipeline import comedy as C
        from pipeline.llm import ReplayLLM
        review = {"story_one_line": "s", "answer_one_line": "a", "confusing_lines": [],
                  "scores": {k: 3.6 for k in ("hook", "story", "clarity", "fact", "relatable", "ending")}}
        prod = C.ComedyProduction.__new__(C.ComedyProduction)
        prod.llm = ReplayLLM({"comedy_review": review})
        scenes = [{"speaker": "narrator", "action": "talk", "narration": "x", "reaction": ""}] * 6
        prod.s = SimpleNamespace(channel={})
        self.assertFalse(prod._review(scenes)["passed"])                       # default bar 4.2
        prod.s = SimpleNamespace(channel={"editorial_bar": {"min_average": 3.5, "min_score": 3}})
        self.assertTrue(prod._review(scenes)["passed"])                        # Hindi bar 3.5
        self.assertFalse(prod._review(scenes, ["Scene 2: jargon"])["passed"])  # lint blocks by default
        prod.s = SimpleNamespace(channel={"editorial_bar": {"min_average": 3.0, "min_score": 2, "lint_blocks": False}})
        self.assertTrue(prod._review(scenes, ["Scene 2: jargon"])["passed"])   # owner 2026-12-13: guidance only
        hi = json.loads((Path(__file__).resolve().parent.parent / "channels" / "hi.json").read_text(encoding="utf-8"))
        self.assertEqual(hi["editorial_bar"]["min_average"], 3.0)
        self.assertFalse(hi["editorial_bar"]["lint_blocks"])


class TestTopicRepeat(unittest.TestCase):
    def test_repeat_topic_is_skipped_before_research(self):
        from unittest import mock
        from pipeline import comedy as C
        prod = C.ComedyProduction.__new__(C.ComedyProduction)
        prod.pid, prod.history, prod.llm = "P", {"videos": []}, object()
        dup = {"duplicates": ["topic too similar to HM-20261122-70-HI (0.95 >= 0.86)"]}
        with mock.patch.object(C.topic_history, "similarity_report", return_value=dup):
            self.assertTrue(prod._is_repeat({"topic": "The doorway effect"}))
        with mock.patch.object(C.topic_history, "similarity_report", return_value={"duplicates": ["hook too similar"]}):
            self.assertFalse(prod._is_repeat({"topic": "Why soap bubbles shine"}))
        with mock.patch.object(C.topic_history, "similarity_report", side_effect=RuntimeError("down")):
            self.assertFalse(prod._is_repeat({"topic": "x"}))   # never blocks; the final check still runs


class TestOriginalityStructure(unittest.TestCase):
    def test_positional_beats_are_not_a_repeat(self):
        from unittest import mock
        from pipeline import originality_checker as OC
        beats = ["hook", "context", "problem", "answer", "proof", "conclusion"]
        script = {"topic": "t", "scenes": [{"narration": "a b c"}] * 6, "structure": beats}
        history = {"videos": [{"structure": beats, "production_id": f"V{i}"} for i in range(3)]}
        with mock.patch.object(OC.TH, "similarity_report", return_value={"duplicates": []}), \
             mock.patch.object(OC.TH, "recent_structures", return_value=[beats, beats]), \
             mock.patch.object(OC, "load_usage", return_value={}):
            self.assertIn("beat structure repeats two recent videos",
                          OC.check("P", dict(script), {}, [], history)["issues"])
            for fmt in ("explainer3d", "stickman_comedy"):
                self.assertTrue(OC.check("P", {**script, "story_format": fmt}, {}, [], history)["passed"])



if __name__ == "__main__":
    unittest.main()


class TestClaudeWriter(unittest.TestCase):
    def _cli(self, stdout, rc=0):
        from unittest import mock
        from pipeline import llm as LLM
        with mock.patch.object(LLM, "secret", lambda k: "tok"), mock.patch("shutil.which", return_value="/bin/claude"):
            c = LLM.ClaudeCLI()
        run = mock.Mock(return_value=mock.Mock(returncode=rc, stdout=stdout, stderr=""))
        return c, run

    def test_writes_text_without_tools(self):
        import json as J
        from unittest import mock
        c, run = self._cli(J.dumps({"type": "result", "is_error": False, "result": '{"scenes": []}'}))
        with mock.patch("subprocess.run", run):
            self.assertEqual(c.complete("write", None, True, 0.8, False), '{"scenes": []}')
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")          # it can only write text
        self.assertEqual(run.call_args.kwargs["input"], "write")

    def test_plan_limit_stops_claude_for_the_run(self):
        import json as J
        from unittest import mock
        from pipeline import llm as LLM
        c, run = self._cli(J.dumps({"is_error": True, "result": "Claude usage limit reached"}), rc=1)
        with mock.patch("subprocess.run", run):
            with self.assertRaises(LLM.LLMUnavailable):
                c.complete("x", None, False, 0.8, False)
            with self.assertRaises(LLM.LLMUnavailable):
                c.complete("x", None, False, 0.8, False)
        self.assertEqual(run.call_count, 1)                              # not asked again after the limit

    def test_router_uses_claude_for_scripts_and_gemini_for_review(self):
        from unittest import mock
        from pipeline import llm as LLM
        r = LLM.Router.__new__(LLM.Router)
        r.temperature = 0.8
        r.claude = mock.Mock()
        r.claude.complete.return_value = "by claude"
        r.gemini = mock.Mock()
        r.gemini.generate.return_value = "by gemini"
        r.providers = [r.gemini]
        with mock.patch.object(LLM, "CACHE", Path(tempfile.mkdtemp())):
            self.assertEqual(r.generate("p1", purpose="comedy_script", cache=False), "by claude")
            self.assertEqual(r.generate("p2", purpose="comedy_review", cache=False), "by gemini")
            r.claude.complete.side_effect = LLM.LLMUnavailable("claude: usage limit")
            self.assertEqual(r.generate("p3", purpose="comedy_revise", cache=False), "by gemini")  # falls back


class VoiceAuditionTests(unittest.TestCase):
    def test_candidates_use_allowed_engines(self):
        from tools import audition_voices as a
        self.assertEqual(a.validate(), [])
        for ch in ("english", "study", "hindi"):
            self.assertIn(ch, a.LINES)
            self.assertGreaterEqual(len(a.CANDIDATES[ch]), 5)
        # the English and Study channels must not audition the same voices
        en = {c["voice"] for _, c in a.CANDIDATES["english"]}
        st = {c["voice"] for _, c in a.CANDIDATES["study"]}
        self.assertFalse(en & st)

    def test_clarity_score(self):
        from tools import audition_voices as a
        self.assertEqual(a.clarity("Why don't you fall out?", "why dont you fall out"), 100.0)
        self.assertEqual(a.clarity("one two three four", "one two"), 50.0)
        self.assertEqual(a.clarity(a.LINES["hindi"], a.LINES["hindi"]), 100.0)
        self.assertEqual(a.clarity("", "anything"), 0.0)


class ChannelReportScopeTests(unittest.TestCase):
    def test_upload_key_has_no_analytics(self):
        from tools import channel_report as r
        up = mock.Mock(granted_scopes=["https://www.googleapis.com/auth/youtube.upload",
                                       "https://www.googleapis.com/auth/youtube.readonly"], scopes=None)
        self.assertFalse(r.has_analytics(up))
        full = mock.Mock(granted_scopes=r.SCOPES, scopes=None)
        self.assertTrue(r.has_analytics(full))


class ObjectRendererTests(unittest.TestCase):
    """Study channel 3D: shard ranges, word timing, scene specs, models, the approved-numbers check."""

    def setUp(self):
        from kaggle_pipeline import config, object_renderer as orr
        self.orr, self.config = orr, config
        self.ch = config.load_channel("study")
        self.model = orr.load_model("microwave_oven")

    def timing_for(self, script, wps=2.25, gap=0.4):
        t, segs, words = 0.0, [], []
        for i, seg in enumerate(script["segments"]):
            start = t
            for w in seg["narration"].split():
                words.append({"word": w, "start": round(t, 3), "end": round(t + 1 / wps, 3), "segment": i})
                t += 1 / wps
            segs.append({"index": i, "start": round(start, 3), "end": round(t, 3), "text": seg["narration"]})
            t += gap
        return {"duration": round(t, 3), "segments": segs, "words": words}

    def fixture(self, kind):
        return json.loads((Path("kaggle_pipeline/fixtures") / f"study_objects_{kind}.json").read_text())

    def test_shards_cover_every_frame_once(self):
        for total, of in ((7203, 12), (889, 2), (10, 3), (5, 5)):
            ranges = [self.orr.shard_range(total, i, of) for i in range(1, of + 1)]
            self.assertEqual(ranges[0][0], 1)
            self.assertEqual(ranges[-1][1], total)
            for (a, b), (c, _) in zip(ranges, ranges[1:]):
                self.assertEqual(c, b + 1)
        with self.assertRaises(ValueError):
            self.orr.shard_range(10, 0, 3)

    def test_phrase_time_finds_the_spoken_words(self):
        timing = {"words": [{"word": "The", "start": 0.0, "segment": 0}, {"word": "magnetron,", "start": 0.4, "segment": 0},
                            {"word": "rings", "start": 0.9, "segment": 0}, {"word": "magnetron", "start": 3.0, "segment": 1}]}
        self.assertEqual(self.orr.phrase_time("the magnetron", 0, timing), 0.0)
        self.assertEqual(self.orr.phrase_time("Magnetron rings", 0, timing), 0.4)
        self.assertEqual(self.orr.phrase_time("magnetron hums", 1, timing), 3.0)   # falls back to a shorter prefix
        self.assertIsNone(self.orr.phrase_time("turntable", 0, timing))

    def test_models_are_valid(self):
        for path in sorted(self.orr.MODELS.glob("*.json")):
            model = json.loads(path.read_text())
            self.assertEqual(self.orr.validate_model(model), [], path.name)
            self.assertEqual(model["id"], path.stem)

    def test_fixtures_only_use_the_model_and_approved_numbers(self):
        import yaml
        from kaggle_pipeline import script_engine as se, study_planner as sp
        plan = sp.week_plan(yaml.safe_load(Path("config/objects_curriculum.yaml").read_text()), "2027-W02")
        for kind in ("long", "short"):
            script = self.fixture(kind)
            self.assertEqual(se.check_object_references(script, self.model), [], kind)
            self.assertEqual(se.unapproved_numbers(script, plan["facts"]), [], kind)

    def test_checks_catch_made_up_parts_and_numbers(self):
        from kaggle_pipeline import script_engine as se
        script = {"segments": [{"narration": "It spins 45 times and makes 2.45 billion waves.",
                                "visual": {"type": "object3d", "camera": {"focus": ["laser"]},
                                           "actions": [{"do": "label", "id": "magnetron", "at": "not said here"},
                                                       {"do": "wave", "id": "ripple", "at": "spins"}]}}]}
        errors = se.check_object_references(script, self.model)
        self.assertTrue(any("laser" in e for e in errors))
        self.assertTrue(any("not in the narration" in e for e in errors))
        self.assertTrue(any("ripple" in e for e in errors))
        self.assertEqual(se.unapproved_numbers(script, [{"value": "2.45 GHz"}]), ["45"])

    def test_scene_spec_follows_the_narration(self):
        script = self.fixture("short")
        timing = self.timing_for(script)
        spec = self.orr.build_spec(script, timing, self.model, self.ch, "short", self.config.video_spec(self.ch, "short"),
                                   log=lambda *_: None)
        self.assertEqual((spec["width"], spec["height"]), (1080, 1920))
        types = [e["type"] for e in spec["events"]]
        self.assertEqual(types[0], "camera")
        # the first view looks at the food, inside the case, so the shell opens by itself
        self.assertEqual(spec["events"][1]["type"], "explode")
        self.assertEqual(spec["events"][1]["ids"], self.model["shell"])
        wave = next(e for e in spec["events"] if e["type"] == "wave")
        self.assertEqual(wave["wavelength"], 0.122)
        self.assertGreaterEqual(wave["dur"], 4.0)
        callout = next(e for e in spec["events"] if e["type"] == "callout")
        said = self.orr.phrase_time("every 6 centimetres", 2, timing)
        self.assertAlmostEqual(callout["t"], said)
        self.assertEqual(callout["text"], "6 cm")
        spin = next(e for e in spec["events"] if e["type"] == "spin")
        self.assertAlmostEqual(spin["t"] + spin["dur"], spec["seconds"], places=2)   # keeps turning to the end
        self.assertGreater(spec["seconds"], timing["duration"])
        for e in spec["events"]:
            for pid in e.get("ids") or ([e["id"]] if e.get("id") and e["type"] != "wave" else []):
                self.assertIn(pid, {p["id"] for p in spec["parts"]})

    def test_unknown_ids_are_dropped_not_fatal(self):
        script = {"segments": [{"beat": "question", "narration": "Look at the laser and the magnetron.",
                                "visual": {"type": "object3d", "camera": {"focus": ["laser"]},
                                           "actions": [{"do": "label", "id": "laser", "at": "laser"},
                                                       {"do": "pulse", "ids": ["magnetron", "laser"], "at": "magnetron"}]}}]}
        seen = []
        spec = self.orr.build_spec(script, self.timing_for(script), self.model, self.ch, "long",
                                   self.config.video_spec(self.ch, "long"), log=seen.append)
        self.assertEqual([e["ids"] for e in spec["events"] if e["type"] == "pulse"], [["magnetron"]])
        self.assertFalse(any(e["type"] == "label" for e in spec["events"]))
        self.assertTrue(seen and "laser" in seen[0])

    def test_ready_chunks_needs_a_complete_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.assertIsNone(self.orr.ready_chunks(d))
            paths = self.orr.chunk_paths(d, 3)
            paths[0].parent.mkdir(parents=True)
            for p in paths[:2]:
                p.write_bytes(b"x")
            self.assertIsNone(self.orr.ready_chunks(d))
            paths[2].write_bytes(b"x")
            self.assertEqual(self.orr.ready_chunks(d), paths)

    def test_plan_matrix_lists_every_shard(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name, seconds in (("w-long-1", 300.0), ("w-short-1", 37.0)):
                (work / name).mkdir()
                (work / name / "object_spec.json").write_text(json.dumps({"seconds": seconds, "fps": 24}))
            m = self.orr.plan_matrix(work, 600)
            self.assertEqual(sum(1 for j in m if j["item"] == "w-long-1"), 12)
            self.assertEqual(sum(1 for j in m if j["item"] == "w-short-1"), 2)
            self.assertEqual(m[-1]["frames"][1], round(37.0 * 24))


class ObjectsCurriculumTests(unittest.TestCase):
    def test_objects_curriculum_is_valid_and_used(self):
        import yaml
        from kaggle_pipeline import config, study_planner as sp
        cur = config.load_curriculum()
        self.assertEqual(cur.get("kind"), "objects")
        self.assertEqual(sp.validate(cur), [])
        plan = sp.week_plan(cur, "2027-W02")
        self.assertEqual((plan["id"], plan["model"], len(plan["shorts"])), ("microwave_oven", "microwave_oven", 4))
        self.assertIn("Approved facts", sp.blueprint_text(plan))
        self.assertEqual(sp.validate(yaml.safe_load(Path("config/study_curriculum.yaml").read_text())), [])   # archive still valid

    def test_objects_prompt_carries_parts_and_facts(self):
        from kaggle_pipeline import config, script_engine as se, study_planner as sp
        cur = config.load_curriculum()
        plan = sp.week_plan(cur, "2027-W02")
        ch = config.load_channel("study")
        system, prompt = se.object_prompts(ch, plan, "long")
        self.assertIn("magnetron: Magnetron", prompt)
        self.assertIn("2.45 GHz", prompt)
        self.assertIn("never invent a figure", system)
        _, short = se.object_prompts(ch, plan, "short", plan["shorts"][0])
        self.assertIn(plan["shorts"][0]["hook"], short)

    def test_fixtures_score_well(self):
        from kaggle_pipeline import config, script_engine as se
        ch = config.load_channel("study")
        for kind in ("long", "short"):
            raw = json.loads((Path("kaggle_pipeline/fixtures") / f"study_objects_{kind}.json").read_text())
            script = se.normalise(raw, ch, f"t-{kind}", kind)
            self.assertEqual(se.validate_script(script), [], kind)
            score, notes = se.score_retention(script, ch)
            self.assertGreaterEqual(score, 8.0, (kind, notes))


class SpeakableTests(unittest.TestCase):
    def test_units_and_ranges_are_spoken_as_words(self):
        from kaggle_pipeline.tts_engine import speakable
        self.assertEqual(speakable("It runs at 2.45 GHz, about 12.2 cm."), "It runs at 2.45 gigahertz, about 12.2 centimetres.")
        self.assertEqual(speakable("700-1200 W"), "700 to 1200 watts")
        self.assertEqual(speakable("freezer at -18 °C"), "freezer at minus 18 degrees Celsius")
        self.assertEqual(speakable("a well-known 5-minute video"), "a well-known 5-minute video")
        self.assertEqual(speakable("2.45 GHz", "hi"), "2.45 GHz")


class BlenderDownloadTests(unittest.TestCase):
    def test_download_retries_a_refusal(self):
        import tempfile
        from unittest import mock
        import requests
        from kaggle_pipeline import blender_renderer as br

        class Resp:
            def __init__(self, code):
                self.code = code
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def raise_for_status(self):
                if self.code != 200:
                    raise requests.HTTPError(f"{self.code} Forbidden")
            def iter_content(self, n):
                return [b"tar"]
        codes = iter([403, 429, 200])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(br.requests, "get", lambda *a, **k: Resp(next(codes))), \
                mock.patch.object(br.time, "sleep") as sleep:
            out = Path(d) / "b.tar.xz"
            br.download("https://example.invalid/b.tar.xz", out)
            self.assertEqual(out.read_bytes(), b"tar")
            self.assertEqual(sleep.call_count, 2)


class ObjectMotionTests(unittest.TestCase):
    MODEL = {"id": "m", "unit": 0.1, "parts": [
        {"id": "body", "kind": "box", "size": [1, 1, 1]}, {"id": "key", "kind": "box", "size": [1, 0.1, 0.1]},
        {"id": "plug", "kind": "cylinder", "radius": 0.2, "depth": 1}],
        "motions": {"insert_key": {"note": "the key slides in", "steps": [{"id": "key", "by": [0.5, 0, 0]}]},
                    "turn_plug": {"steps": [{"id": "plug", "turn": ["x", 90], "dur": 0.8},
                                            {"id": "key", "turn": ["x", 90], "dur": 0.8}]}}}

    def test_motion_validation_and_catalogue(self):
        from kaggle_pipeline import object_renderer as orr
        self.assertEqual(orr.validate_model(self.MODEL), [])
        bad = {**self.MODEL, "motions": {"x": {"steps": [{"id": "nope", "by": [1, 0, 0]}, {"id": "key"}]}}}
        errs = orr.validate_model(bad)
        self.assertTrue(any("unknown part nope" in e for e in errs) and any("needs by or turn" in e for e in errs))
        self.assertIn("insert_key (the key slides in)", orr.catalogue(self.MODEL))

    def test_move_action_becomes_shift_events(self):
        from kaggle_pipeline import object_renderer as orr
        from kaggle_pipeline.script_engine import check_object_references
        script = {"segments": [{"beat": "how", "narration": "Slide the key in, then turn it.",
                                "visual": {"type": "object3d", "camera": {"focus": ["plug"]},
                                           "actions": [{"do": "move", "at": "Slide the key", "id": "insert_key"},
                                                       {"do": "move", "at": "turn it", "id": "turn_plug"}]}}]}
        self.assertEqual(check_object_references(script, self.MODEL), [])
        timing = {"duration": 4.0, "segments": [{"start": 0.0, "end": 4.0}],
                  "words": [{"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4, "segment": 0}
                            for i, w in enumerate("Slide the key in, then turn it.".split())]}
        ch = {"video": {"fps": 24}, "object3d": {}}
        spec = orr.build_spec(script, timing, self.MODEL, ch, "short", {"width": 1080, "height": 1920, "fps": 24},
                              log=lambda *a: None)
        shifts = [e for e in spec["events"] if e["type"] == "shift"]
        self.assertEqual([e["id"] for e in shifts], ["key", "plug", "key"])
        self.assertEqual(shifts[1]["turn"], ["x", 90])
        bad = {"segments": [{**script["segments"][0], "visual": {**script["segments"][0]["visual"],
                             "actions": [{"do": "move", "at": "turn it", "id": "open_door"}]}}]}
        self.assertTrue(any("mechanism 'open_door'" in e for e in check_object_references(bad, self.MODEL)))


class ObjectModelFileTests(unittest.TestCase):
    def test_every_model_file_is_valid_and_its_mechanisms_name_real_parts(self):
        import json
        from kaggle_pipeline import object_renderer as orr
        files = sorted((Path(__file__).resolve().parents[1] / "config" / "object_models").glob("*.json"))
        self.assertGreaterEqual(len(files), 4)
        for f in files:
            m = json.loads(f.read_text())
            self.assertEqual(m["id"], f.stem)
            self.assertEqual(orr.validate_model(m), [], f.name)
            spun = [p for p in m["parts"] if p.get("spin_axis")]
            self.assertTrue(all(p["spin_axis"] in ("x", "y", "z") for p in spun), f.name)


class ObjectPathPartTests(unittest.TestCase):
    def test_a_path_needs_two_points(self):
        from kaggle_pipeline import object_renderer as orr
        m = {"id": "m", "parts": [{"id": "a", "kind": "box", "size": [1, 1, 1]}, {"id": "b", "kind": "box", "size": [1, 1, 1]},
                                  {"id": "cable", "kind": "path", "points": [[0, 0, 0]]}]}
        self.assertTrue(any("cable needs at least 2 points" in e for e in orr.validate_model(m)))
        m["parts"][2]["points"].append([1, 0, 1])
        self.assertEqual(orr.validate_model(m), [])


class ObjectArcWallTests(unittest.TestCase):
    def test_arc_wall_needs_sensible_sizes(self):
        from kaggle_pipeline import object_renderer as orr
        base = [{"id": "a", "kind": "box", "size": [1, 1, 1]}, {"id": "b", "kind": "box", "size": [1, 1, 1]}]
        bad = {"id": "m", "parts": base + [{"id": "wall", "kind": "arc_wall", "radius": 0.1, "thickness": 0.2, "height": 1}]}
        self.assertTrue(any("arc_wall wall" in e for e in orr.validate_model(bad)))
        good = {"id": "m", "parts": base + [{"id": "wall", "kind": "arc_wall", "radius": 0.3, "thickness": 0.05, "height": 0.2}]}
        self.assertEqual(orr.validate_model(good), [])
