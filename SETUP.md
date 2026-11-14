# Setup (one time, about 30–45 minutes)

You don't need to read or write any code.

## 1. Secrets in GitHub
Repository → **Settings → Secrets and variables → Actions**. You already have the first three; the fourth takes 1 minute.

| Secret | How |
|---|---|
| `GEMINI_API_KEY` | already set ([how to get one](docs/API_SETUP.md#1-gemini--gemini_api_key)) |
| `PEXELS_API_KEY` | already set |
| `GDRIVE_TOKEN_JSON` | already set. If Drive uploads fail, redo [GOOGLE_DRIVE_SETUP.md](docs/GOOGLE_DRIVE_SETUP.md) |
| `OPENALEX_API_KEY` | **add this**: free at https://openalex.org/settings/api |

## 2. Make sure your Drive token won't expire weekly
In Google Cloud Console → **OAuth consent screen**: if the status is **Testing**, click **Publish app**. Details are in
[GOOGLE_DRIVE_SETUP.md](docs/GOOGLE_DRIVE_SETUP.md).

## 3. Check every integration
GitHub → **Actions → CI → Run workflow**. All tests should pass. To test the live services from your computer:
```bash
pip install -r requirements.txt
```
```bash
python tools/check_setup.py
```

## 4. Review the three sample Shorts
GitHub → Actions → **Daily Short → Run workflow** three times:
- `pillar=cognitive_biases`, `story_format=bias_demonstration`
- `pillar=psych_experiments`, `story_format=experiment_story`
- `pillar=memory_perception`, `story_format=neuroscience_explainer`

Or locally, all three plus the comparison report:
```bash
python tools/run_samples.py
```
Watch them in Drive `HiddenMind/`.

## 5. Decide two things in `channel.json` (edit on GitHub with the pencil icon)
- `disclosure_policy.synthetic_narrator_voice`: `"not_required"` or `"disclose"`. Background is in
  [MONETIZATION_SAFEGUARDS.md](docs/MONETIZATION_SAFEGUARDS.md).
- `samples_approved`: `true` once the samples meet your bar. Daily generation starts with the next schedule.

## 6. Turn on analytics (after your first upload)
Follow [API_SETUP.md §5](docs/API_SETUP.md#5-youtube-analytics-read-only--youtube_token_json-youtube_client_secret_json).
It uses read-only permissions only.

That's all. Your daily routine is in [DAILY_WORKFLOW.md](docs/DAILY_WORKFLOW.md).
