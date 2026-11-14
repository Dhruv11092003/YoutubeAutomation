# The Hidden Mind — research-driven psychology Shorts, produced automatically

**@WatchHiddenMind** · psychology and human behaviour for a US audience · original, evidence-based, art-directed.

Each day this repository's GitHub Actions workflow works like a small production team:
1. **Topic.** It researches and selects a psychology topic that has genuine, peer-reviewed evidence behind it.
2. **Script.** It writes a specific, story-driven script with a scriptwriting model.
3. **Fact-check.** Every factual sentence is checked against the real study: the DOI must resolve, and the supporting
   sentence must appear in the abstract.
4. **Storyboard.** It plans every scene: licensed footage where people are needed, original animated graphics where
   ideas are explained.
5. **Production.** It narrates with a natural American voice, scores the video with original music, and edits a branded
   1080×1920 Short with kinetic subtitles.
6. **Quality and safety gates.** It checks quality, originality and advertiser suitability, then delivers the video and
   a ready-to-paste `upload.txt` to **Google Drive**.

**You** spend about two minutes a day: watch, upload by hand, and paste the link into the "Register uploaded video"
workflow. The system then collects YouTube performance and learns which topics, hooks and formats work. It adjusts
future videos within strict limits, and never at the expense of accuracy, originality or advertiser suitability.

It is free to run: GitHub Actions, the Gemini free tier, Pexels and local open-source tools.

## Start here
| I want to… | Read |
|---|---|
| Set it up (once) | [SETUP.md](SETUP.md) |
| Know my daily routine | [docs/DAILY_WORKFLOW.md](docs/DAILY_WORKFLOW.md) |
| Fix something that failed | [docs/FAILURE_RECOVERY.md](docs/FAILURE_RECOVERY.md) |
| Understand the safeguards | [docs/MONETIZATION_SAFEGUARDS.md](docs/MONETIZATION_SAFEGUARDS.md) |
| Understand the learning | [docs/SELF_LEARNING.md](docs/SELF_LEARNING.md) |
| See how it is built | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/TECH_STACK.md](docs/TECH_STACK.md) · [docs/COST_ANALYSIS.md](docs/COST_ANALYSIS.md) |
| Get API keys | [docs/API_SETUP.md](docs/API_SETUP.md) · [docs/GOOGLE_DRIVE_SETUP.md](docs/GOOGLE_DRIVE_SETUP.md) · [docs/GITHUB_SECRETS.md](docs/GITHUB_SECRETS.md) |
| Run the tests | [docs/TESTING.md](docs/TESTING.md) |
| See progress | [docs/PROJECT_CHECKLIST.md](docs/PROJECT_CHECKLIST.md) · [docs/PROJECT_AUDIT.md](docs/PROJECT_AUDIT.md) |

## Workflows (GitHub → Actions)
| Workflow | When | What |
|---|---|---|
| **Daily Short** | 02:17 UTC daily (only once `samples_approved` is true) and on demand | Produces Shorts and delivers them to Drive. Inputs: count, pillar, format, topic, resume ID. |
| **Register uploaded video** | after each manual upload | Links the YouTube video to its production so tracking starts |
| **Analytics and learning** | daily, with learning on Mondays | Collects performance snapshots and updates the strategy and reports |
| **CI** | every push | Runs all tests, including a full offline render |

## Command line (optional, on your computer)
```bash
pip install -r requirements.txt
```
```bash
python tools/check_setup.py
```
```bash
python -m pipeline.make_short
```
```bash
python hiddenmind.py learn
```
Copy `.env.example` to `.env` for local keys. `.env` is git-ignored.

## Principles
AI is the researcher, production assistant and analyst. Editorial quality, accuracy, originality and the channel's
identity come first. Nothing is ever published automatically.
