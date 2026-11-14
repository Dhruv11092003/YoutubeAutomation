# YouTube data collection — research notes and setup

_Researched 2026-11-14. Google's developer and support sites were not reachable from the build sandbox, so these notes
come from search results summarising the official pages. Re-check the official pages listed in
`config/policy_sources.json` before you rely on them (`python hiddenmind.py policy-check --fetch`)._

## APIs used (all read-only)

| API | Used for | OAuth scope |
|---|---|---|
| YouTube Data API v3 `videos.list` | publish time, duration, title, real-time public counters | `https://www.googleapis.com/auth/youtube.readonly` |
| YouTube Analytics API v2 `reports.query` | all performance metrics, retention curve, traffic sources | `https://www.googleapis.com/auth/yt-analytics.readonly` |
| (same) revenue metrics | estimated revenue, ad revenue, CPM | `https://www.googleapis.com/auth/yt-analytics-monetary.readonly`, **only requested when `youtube.monetization_enabled` is true** |

No write scope is ever requested. `pipeline/youtube_data.py` refuses non-`.readonly` scopes, and it refuses a stored
token that carries write scopes. Publishing stays manual; automatic publishing is a Level-3 decision.

## What the API can and cannot give you for Shorts

| Wanted metric | Source | Notes |
|---|---|---|
| Views | `views` | Since **2025-03-31**, Shorts views count every start or replay, with no minimum watch time. The Analytics API adopted this on 2025-04-30. |
| Engaged views | `engagedViews` | Uses the old counting method. Creator earnings for Shorts are still based on engaged views. If the API rejects the metric, the client drops it automatically and records that in `meta.unsupported_metrics`. |
| Shown in feed | **Not in the API** | Studio only. Use the CSV import. |
| Viewed vs swiped away | **Not in the API** | Studio only (the label differs between Studio versions; the importer accepts several header spellings). Use the CSV import. |
| Traffic sources | dimension `insightTrafficSourceType` | Includes a `SHORTS` (Shorts feed) value. |
| Average view duration / % viewed | `averageViewDuration`, `averageViewPercentage` | For Shorts, % viewed can exceed 100 because of loops. |
| Retention curve | dimension `elapsedVideoTimeRatio` with `audienceWatchRatio`, `relativeRetentionPerformance` | Single-video filter only. |
| Early drop-off | derived | Drop between the start of the curve and 10% of the video. |
| Rewatch | derived | `audienceWatchRatio` > 1 later in the curve, or % viewed > 100. This is an indicator, not a measured rewatch count. |
| Likes, comments, shares, subscribers gained/lost | same names | — |
| Estimated revenue / ad revenue / CPM | `estimatedRevenue`, `estimatedAdRevenue`, `cpm`, `playbackBasedCpm` | Monetary scope required. |
| RPM | **Not a documented API metric** | Derived as revenue ÷ engaged views × 1000, which is approximate. Studio CSV values are preferred when present. |

Secondary sources report that the start/replay counting rule was extended to all formats on 2026-08-24. I could not
confirm this from Google's revision history, so treat it as unverified. Either way it does not change Shorts.

**Latency.** Analytics data usually lags 24–72 hours. A `24h` snapshot therefore stores the real-time Data API counters
plus whatever Analytics has so far, and records `data_complete_through`. Learning uses the `7d` snapshot by default, and
every video is compared at the same age.

## Collection schedule (configurable, append-only)

`config/learning_config.json → snapshots.schedule`: 24h, 72h, 7d, 28d. Each snapshot has a collection window
(age .. age + tolerance). `collect` only calls the API for snapshots that are due and not yet stored. It stops at
`max_api_calls_per_run`, and every call is logged in `api_call_log`. Retention curves and traffic sources are fetched
from the 72h snapshot onwards. If a window passes without data, `missed` lists it so you can import it from a Studio
CSV. Snapshots can never be updated or deleted: database triggers block it.

## One-time setup

1. In Google Cloud Console, create a project and enable **YouTube Data API v3** and **YouTube Analytics API**.
2. Configure the OAuth consent screen (External / Testing is fine for a single channel owner) and add yourself as a
   test user.
3. Create an **OAuth client ID of type "Desktop app"**. Download the JSON to `config/client_secret.json`. It is
   git-ignored.
4. Install the client libraries:

   ```bash
   pip install -r requirements.txt
   ```

5. Authorise once in a browser. This saves `config/youtube_token.json` with permissions 0600:

   ```bash
   python hiddenmind.py auth
   ```

6. Run collection once a day, for example from cron:

   ```bash
   python hiddenmind.py collect
   ```

API quota: one `videos.list` call per 50 videos, plus 1–3 Analytics queries per due snapshot. A channel publishing daily
uses a tiny fraction of the default quota.

## Studio CSV import

In YouTube Studio, open Analytics → Advanced mode → Content, set the date range, and Export → CSV. Then:

```bash
python hiddenmind.py import-csv "Table data.csv" --as-of 2026-11-20
```

The importer reads the video ID from the `Content` column and works out each row's snapshot label from the video's
age on the `--as-of` date. It stores rows with `source='csv'`. When rows are merged, API values win for metrics the
API provides, and CSV values fill in the Studio-only metrics. Unknown or unregistered videos are skipped with a reason.
