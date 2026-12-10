# New English channel (2026-12-10)

## Why a new channel
The old English channel (MiloSketchTales, formerly WatchHiddenMind) has 37 public Shorts and **75 views in total**;
the last ten got 0-1 views each. A brand-new channel normally gets a few hundred "test" views per Short even when the
Short is weak. Zero means YouTube has stopped testing this channel's Shorts at all. Its history (three name/format
changes in three weeks, many near-identical AI cartoon Shorts) is the likeliest reason. Nobody outside YouTube can
see the exact cause, and a free new channel is faster than trying to repair the old one.

Leave the old channel as it is (do not delete it, do not upload to it). The system no longer uploads there.

## What the new channel makes
3D-render explainers in three series (pipeline/explainer3d.py), told to the viewer as "you":
* **What if...** - "What If the Moon Vanished for 5 Seconds?"
* **Inside you** - "What Happens Inside You When You Swallow Gum?" (how it works, never health advice)
* **How it really works** - "Why Costco's Hot Dog Is Still $1.50", "How Do Airplane Toilets Actually Work?"

Every fact is still quoted from a paper or Wikipedia and fact-checked; the question stays on screen as a title from
the first frame, and the picture changes at least every 3 seconds. 1 Short a day for the first 2 weeks, alternating
9:00 AM ET (7:30 PM IST) and 6:00 PM ET (4:30 AM IST, scheduled automatically).

## What you need to do (about 15 minutes)
1. **Create the channel.** youtube.com -> your profile picture -> Settings -> "Add or manage your channel(s)" ->
   **Create a channel**. Name ideas (check they are free): *How It Really Works*, *Hidden Mechanics 3D*,
   *Ever Wondered 3D*, *Under The Hood 3D*.
2. **Basic settings** (YouTube Studio -> Settings):
   * Channel -> Basic info: country of residence = your real country (India). This is for tax and payments; it does
     not stop US viewers from seeing your Shorts.
   * Channel -> Advanced settings: **"No, set this channel as not made for kids"**.
   * Upload defaults: language English.
   * Add a profile picture and a one-line description, e.g. "3D answers to questions you didn't know you had."
3. **Connect it to the system:** follow docs/API_SETUP.md section 9 exactly, with two changes:
   * at step 3, when asked to choose a channel, pick the **new channel**;
   * at step 6, name the secret **`YOUTUBE_UPLOAD_TOKEN_JSON_US`** (do not touch the old `YOUTUBE_UPLOAD_TOKEN_JSON`).
4. That is all. The next English run uploads there and schedules it public at the next slot.

Until step 3 is done, English Shorts are still made every day but only saved (Google Drive and the run's
"hidden-mind-videos" artifact), so you can watch them first.

## How to judge it
* Wait 48-72 hours before judging any Short (most views come in the first 2 days).
* After 14 Shorts, look at Studio -> Analytics -> Content -> Shorts: "Viewed vs swiped away" (aim for 65%+) and
  average percentage viewed (aim for 75%+). Tell Claude the numbers; the weak series gets dropped.
* Never delete and re-upload a Short that stalled, never buy views or subscribers.

## If the log says `unauthorized_client`
Google refused the token because its refresh token was made with a different app than the `client_id` and
`client_secret` in the secret. In OAuth Playground, click the **gear** (top right) and tick **Use your own OAuth
credentials** *before* clicking Authorize APIs, then paste the same Client ID and Client secret that you put in the
secret's JSON. Make the token again (API_SETUP.md §9, signing in to the NEW channel) and update the GitHub secret
`YOUTUBE_UPLOAD_TOKEN_JSON_US`. Never paste the token into a chat.
