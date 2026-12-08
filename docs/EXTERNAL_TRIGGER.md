# Reliable daily start (free external trigger)

GitHub's own `schedule:` timer is unreliable for this repository: on 2026-12-07 and 2026-12-08 it started only one
run per day out of eight. Each start chains through every Short still missing that day, but if no start comes after
the Hindi window opens (08:15 UTC, after Gemini's daily reset) the Hindi Shorts are never made.

A free external scheduler (cron-job.org) can start the workflow at exact times through GitHub's API. Each start runs
`tools/next_slot.py`; when nothing is missing it stops after about 20 seconds.

## 1. A GitHub token that can only start this workflow
GitHub → profile picture → **Settings → Developer settings → Personal access tokens → Fine-grained tokens →
Generate new token**
- Repository access: **Only select repositories → YoutubeAutomation**
- Permissions → Repository permissions → **Actions: Read and write** (nothing else)
- Expiration: up to 1 year (set a reminder to renew it)
Copy the token; it is shown once. Never put it in the repository or in a chat.

## 2. The scheduled request (cron-job.org, free account)
Create a cron job:
- URL: `https://api.github.com/repos/Dhruv11092003/YoutubeAutomation/actions/workflows/daily-short.yml/dispatches`
- Schedule: custom, time zone **Asia/Kolkata**, at **14:00, 16:00, 18:30 and 22:30** every day
- Advanced → Request method: **POST**
- Headers:
  - `Accept: application/vnd.github+json`
  - `Authorization: Bearer <the token>`
  - `X-GitHub-Api-Version: 2022-11-28`
- Request body: `{"ref":"main","inputs":{"auto":"true"}}`
- Save, then **Test run**: GitHub → Actions → Daily Short should show a new run. A successful dispatch returns
  HTTP 204 (empty response).

Why these times: 14:00 IST is just after the Hindi window opens (Gemini resets at 13:30 IST), so both Hindi Shorts
can be scheduled for 17:00 and 20:00 IST the same day; 16:00 and 18:30 retry anything postponed; 22:30 IST makes the
English Short in time for the US day.
