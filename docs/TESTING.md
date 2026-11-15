# Testing guide

Mocked tests prove the code's logic and the real rendering chain. They do **not** prove that a real API integration
works. That proof comes only from `tools/check_setup.py` and a real sample run.

| Level | Command | Needs | Proves |
|---|---|---|---|
| Compile + config | `python -m compileall -q pipeline tools tests simulation hiddenmind.py` | Python 3.11 | Code and JSON/YAML load |
| Unit tests | `python -m unittest tests.test_units -v` | nothing | LLM model ranking, embeddings, voice text handling, subtitles, evidence rules (fabricated quotes, numbers, causal wording, contested findings), storyboard number provenance, history migration, QC routing, secret redaction |
| Self-learning | `python -m unittest tests.test_self_learning -v` | nothing | Database, analytics collection (fake API), CSV import, statistics, governance, experiments, guardrails, plus the **synthetic 30-video acceptance demo** |
| End-to-end, offline | `python -m unittest tests.test_production_offline -v` | FFmpeg; Kokoro model (auto-download, ~120 MB) | The whole orchestrator: real narration, real audio mix, real render, real QC, packaging, history. Mocked: LLM answers, scholarly search, stock search |
| Live integrations | `python tools/check_setup.py` | your keys | Each real API: Gemini, Pexels, Pixabay, Crossref, PubMed, OpenAlex, Wikimedia, Kokoro, Edge TTS, Drive, YouTube |
| Real samples | `python tools/run_samples.py` | Gemini + Pexels (Drive optional) | Three real Shorts plus `reports/SAMPLE_REVIEW.md` |
| Synthetic learning demo | `python hiddenmind.py simulate` | nothing | `reports/synthetic_demo/` (**simulated data**, clearly labelled) |

CI (`.github/workflows/ci.yml`) runs the compile, config, YAML, unit, self-learning and offline end-to-end levels on
every push.

## Results in the build environment (2026-11-14, Python 3.11.x, FFmpeg 6.1.1)

- **Self-learning:** 22/22 passed, including 9/9 synthetic acceptance checks.
- **Unit tests:** 22/22 passed.
- **Offline end-to-end:** see the latest CI run. Each local run surfaced and fixed real bugs:
  - a sample-size parser bug;
  - number validation that treated layout positions as data;
  - test isolation.
- **Live:**
  - **Passed:** Crossref, PubMed, Wikimedia, Kokoro and Edge TTS.
  - **Blocked:** OpenAlex, because the keyless budget was exhausted (needs the free key).
  - **Not run yet:** Gemini, Pexels and Drive, which are waiting for credentials.
