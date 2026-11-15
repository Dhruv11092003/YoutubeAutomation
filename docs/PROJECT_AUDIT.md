# Project audit

_Status: **partial — the existing implementation has not been made available yet.**_

## What was inspected (2026-11-14)

The brief describes an existing repository, `hidden-mind-autopilot`, containing:
- MoneyPrinterTurbo at commit `ce289ffb61a118779c56d6b4a34181905dbed2b9`;
- `pipeline/llm.py`, `pipeline/make_short.py`, `pipeline/drive.py` and `tools/get_drive_token.py`;
- `.github/workflows/daily-short.yml` (`17 2 * * *`), `channel.json` and `data/history.json`;
- the secrets `GEMINI_API_KEY`, `PEXELS_API_KEY` and `GDRIVE_TOKEN_JSON`.

| Check | Finding |
|---|---|
| `Dhruv11092003/hidden-mind-autopilot` on GitHub | **Not accessible.** It is not among the 34 repositories this session's GitHub connection can see, and a direct lookup returned "not found or no access". |
| `Dhruv11092003/YoutubeAutomation` | Accessible. Before this work it contained only a one-line README and the Part-19 self-learning engine (merged in pull request #1). |
| Existing secrets | They exist in GitHub, by your description. They cannot be read (by design), and they are reused by name. |

You chose to push the existing code to `YoutubeAutomation`. At the time of writing it hasn't arrived. **When it does, this
audit will be completed** by inspecting every file:
- Python modules, configuration, workflow, dependencies, tests;
- the Gemini, Pexels, Edge TTS and Drive integrations;
- MoneyPrinterTurbo compatibility;
- security practices.

Each will be classified as retained, replaced or improved.

## Decisions taken without the old code (and why they are safe)

| Area | Decision | Reconciliation when the old code arrives |
|---|---|---|
| `channel.json` | New file with the documented settings | Your file is backed up as `channel.json.legacy` and any custom fields are merged |
| `data/history.json` | New format `{"version": 2, "videos": [...]}` | A legacy list format is **auto-migrated on first load**, after a timestamped backup to `data/backups/` (tested) |
| `pipeline/llm.py`, `drive.py`, `make_short.py` | New implementations under the same names | The old files are compared; any working behaviour missing from the new ones (prompt wording, Drive folder IDs, naming) is ported |
| `tools/get_drive_token.py` | New version: `drive.file` scope; the token is saved to a git-ignored file and never printed | Same secret name `GDRIVE_TOKEN_JSON` and same authorised-user JSON format (`google.oauth2.credentials` `to_json()`) |
| `daily-short.yml` | Same name and same schedule `17 2 * * *`, plus manual inputs, caching and checkpoints | The old workflow is kept as `docs/legacy/daily-short.yml.bak` |
| MoneyPrinterTurbo | Removed from the production path | The pin is recorded here, so it can be restored as a fallback renderer if you want it |
| Output folder `HiddenMind/ready_to_upload` | Kept, plus the other 9 folders from the brief | Same root folder name |

## Why MoneyPrinterTurbo is not retained in the production path

- It selects stock clips by loose keywords, which conflicts with scene-specific visual storytelling.
- It produces no original motion graphics.
- It does no evidence verification.
- Its own subtitle and transition style makes per-brand control hard.

Replacing it costs less than adapting it. The new FFmpeg/Pillow editor was built and tested here, and the measured render
time is in COST_ANALYSIS.md.

## Security review of the new code

- **Secrets:** read only from the environment. Every log line passes through a redactor (unit-tested), and nothing is
  written to disk except OAuth tokens. Those are written on your machine only, with permissions 0600, and are
  git-ignored.
- **Workflow permissions:** least privilege. CI has `contents: read`. Only the state-saving workflows have
  `contents: write`, and they share a concurrency group.
- **Workflow inputs:** passed through environment variables and bash arrays, never `eval`, so they can't inject
  commands.
- **OAuth scopes:**
  - Drive uses `drive.file`, so it sees only files the app created.
  - YouTube uses read-only scopes; the monetary scope is requested only after you opt in.
  - The code refuses any write scope.

## Next step

Push the existing code, as you chose, and tell me when it's there. I'll complete this audit and merge the two.
