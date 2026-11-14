# Failure recovery

Every production saves a checkpoint after each stage (`work/<ID>/state.json`). Nothing finished is redone and no API
quota is spent twice.

| Symptom | Where you see it | What to do |
|---|---|---|
| Daily run failed (red X) | GitHub Actions | Open the run -> **Re-run failed jobs**. It resumes the same production from its checkpoint. |
| `GEMINI ... all models failed or exhausted` | run log | Free daily quota used up. Wait for the reset (midnight Pacific) and re-run, or set `HM_VISION_CHECKS=0` as a repository variable to save quota. |
| `GEMINI_API_KEY is not set` | run log | Add/repair the secret (GITHUB_SECRETS.md). |
| `no verifiable peer-reviewed source found` | failed_generations/ | The chosen topic had no checkable evidence: by design it is skipped. Next run picks another topic. |
| `fact-check rejected the topic` | failed_generations/ | Same: the central claim could not be supported. Rejected topics are remembered and not proposed again. |
| `no topic ... passed research/originality checks` | run log | The candidate pool for that pillar was exhausted; next run generates new candidates. If it repeats, add `OPENALEX_API_KEY`. |
| Drive: `token refresh failed` / `invalid_grant` | run log | OAuth app in *Testing* mode (7-day tokens) or revoked access: GOOGLE_DRIVE_SETUP.md, steps 3 and 5-6. Videos are still kept as the run's checkpoint and can be re-delivered by re-running. |
| Pexels 429 / no footage | run log (warning) | Automatic: scenes fall back to original graphics. If it persists, check the key with `tools/check_setup.py pexels`. |
| Voice: Kokoro model download failed | run log (warning) | Automatic fallback to Edge TTS. Re-run later to restore the primary voice (voice consistency). |
| Video in `needs_review/` | Drive | Read the reasons at the end of upload.txt + quality/monetization reports. Upload only if you agree it's fine. |
| Wrong strategy change | weekly report | `python hiddenmind.py strategy history`, then `python hiddenmind.py strategy rollback <version>` and commit `data/`. |
| History or strategy file corrupted | run fails at start | Restore from git: `git checkout HEAD~1 -- data/history.json` (every run commits state). Legacy history migrations keep a backup in `data/backups/`. |
| Analytics shows nothing | weekly report "unknowns" | The video isn't registered (run **Register uploaded video**) or `YOUTUBE_TOKEN_JSON` is missing/expired (`python hiddenmind.py auth` again). |
| Studio-only metrics missing (viewed vs swiped) | weekly report | Export the Content table CSV from YouTube Studio and run `python hiddenmind.py import-csv "Table data.csv"`. |

## Resume a specific production manually
GitHub -> Actions -> **Daily Short** -> Run workflow -> `resume_id` = `HM-YYYYMMDD-NN`. (Resuming requires the checkpoint
cache from the original run; if it has expired after 7 days, generate a new video instead.)

Locally:
```bash
python -m pipeline.make_short --resume HM-20261115-01
```

## Nothing is ever deleted automatically
Failed runs leave a `failure.json` in Drive `failed_generations/`; performance snapshots are append-only (enforced by
database triggers); every strategy version is kept in `data/strategy_history/`.
