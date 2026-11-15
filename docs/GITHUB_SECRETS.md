# GitHub Secrets

Secrets are encrypted by GitHub, injected only into workflow runs, and masked in logs. The pipeline additionally
redacts every secret value from its own JSON logs.

## Add or update a secret (browser)
1. GitHub -> **Dhruv11092003/YoutubeAutomation** -> **Settings** -> **Secrets and variables** -> **Actions**.
2. **New repository secret** (or click an existing one -> **Update**).
3. Name: exactly as listed below. Secret: paste the value. **Add secret**.

## Or with the GitHub CLI (on your computer)
```bash
gh secret set GEMINI_API_KEY
```
(it prompts for the value — nothing is echoed or saved in shell history). For files:
```bash
gh secret set GDRIVE_TOKEN_JSON < drive_token.json
```

## Secrets used
| Name | Required | Value |
|---|---|---|
| `GEMINI_API_KEY` | yes | AI Studio key |
| `PEXELS_API_KEY` | yes | Pexels key |
| `GDRIVE_TOKEN_JSON` | yes | full JSON from `tools/get_drive_token.py` |
| `OPENALEX_API_KEY` | recommended | OpenAlex key |
| `YOUTUBE_TOKEN_JSON` | for analytics | full JSON of `config/youtube_token.json` after `python hiddenmind.py auth` |
| `YOUTUBE_CLIENT_SECRET_JSON` | for analytics | full JSON of `config/client_secret.json` (needed to refresh the token) |
| `PIXABAY_API_KEY` | optional | Pixabay key |
| `SEMANTIC_SCHOLAR_API_KEY` | optional | Semantic Scholar key |

Repository **variable** (not secret), optional: `GEMINI_MODEL` (Settings -> Secrets and variables -> Actions -> Variables).

## Rules
* Never commit `.env`, `config/client_secret.json`, `config/youtube_token.json`, `drive_token.json` (all git-ignored).
* Rotate a key immediately if it was ever pasted somewhere public: create a new key, update the secret, delete the old key.
* Workflows request the minimum GitHub permission they need (`contents: read` for CI; `contents: write` only for the
  workflows that save history/strategy back to the repository).
