# Daily operating procedure (about 2 minutes)

## Every day
1. **Open Google Drive -> `HiddenMind/ready_to_upload/`.** A new folder `HM-YYYYMMDD-NN` appears each morning
   (the job runs at 02:17 UTC = 9:17 PM US Eastern the evening before).
2. **Open `HM-..._upload.txt`.** Title, description, tags, pinned comment, suggested posting time, disclosure line
   and a 6-point checklist.
3. **Watch the MP4 once, with sound.** Tick the checklist mentally (voice, subtitles, visuals, claim, title, disclosure).
4. **Upload in YouTube Studio** (Create -> Upload). Paste title/description/tags from upload.txt. If the disclosure line
   says YES, switch on *Altered or synthetic content*. Schedule for the suggested time or publish.
5. **Register it for tracking:** GitHub -> Actions -> **Register uploaded video** -> **Run workflow** -> paste the
   Production ID (from upload.txt) and the video link -> Run. (Works from the GitHub mobile app too.)
6. Move the video's Drive folder to `HiddenMind/archive/`.

If something is wrong with a video, don't upload it. Move it to `needs_review/` and tell me what was wrong
(or open an issue) — that feedback is how the editorial rules get better.

## Folders you may see
* `needs_review/` — the system was not confident (fact-check, QC or monetization screening flagged something).
  The reasons are at the bottom of upload.txt and in the two report files. You decide: fix, upload anyway, or discard.
* `failed_generations/` — a run crashed. Nothing to do; see FAILURE_RECOVERY.md if it repeats.

## Weekly (Mondays, automatic)
`reports/weekly_performance_report.md` and `reports/dashboard.html` update in the repository after the analytics run.
Read the "five questions" at the end (2 minutes). The monthly strategy report updates on the 1st.

## When the system asks for a decision (Level 3)
`data/pending_approvals.json` (also listed in the monthly report) — e.g. "consider retiring a pillar". The system
never acts on these by itself. Run `python hiddenmind.py approvals approve L3-001` (or `reject`) or ask me.

## First week only
1. Review the three sample Shorts (`reports/SAMPLE_REVIEW.md`, files in Drive or `output/`).
2. Decide the narrator-voice disclosure policy: in `channel.json` set
   `disclosure_policy.synthetic_narrator_voice` to `"not_required"` or `"disclose"`.
3. Optional: run `python tools/voice_audition.py` and pick a different voice in `channel.json`.
4. When the samples meet your bar, set `"samples_approved": true` in `channel.json` and commit. Daily generation starts
   with the next scheduled run. Until then the schedule does nothing (manual runs still work).

## Changing how many videos per day
GitHub -> Actions -> Daily Short -> Run workflow -> `count`. Or set `videos_per_run` in `channel.json`.
Quality gates never relax to hit a number: a day with no good topic produces nothing rather than a weak video.
