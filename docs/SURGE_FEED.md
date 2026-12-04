# Golden Gate surge model: the feed

San Francisco's surge (the non-tidal residual) for the next 7 days comes from a
model trained offline on 35 years of data, run every 3 hours by a workflow and
published as one small JSON file. The app uses it where it applies and keeps its
on-device `SurgeModel` as the fallback and for every other station. The research
behind it (data, evaluation, other models tried) is in
[research/tide-models](../research/tide-models/README.md).

## Model

* **Target:** the hourly residual at NOAA 9414290, r = observed − NOAA tide prediction
  (MLLW), forecast 1–168 h ahead from the latest observation.
* **Model:** a direct per-lead ridge regression (168 coefficient vectors over 92 features),
  trained on 1980–2014 and validated on 2015–19:
  * residuals at 20 CO-OPS gauges (San Diego to Seattle, and Honolulu): now, means over
    3 h to 90 days, recent changes;
  * the residual at the same hour of day and the same M2 phase in recent cycles;
  * weather at 6 points (Golden Gate, Central Bay, Point Arena, Monterey, 300 km offshore,
    Crescent City): pressure and wind stress now and over the forecast;
  * the tide at the valid time, Delta inflow, the Oceanic Niño Index, and the season.

  Weights: `research/tide-models/feed/ridge_sf.json` (`scripts/export_feed_model.py`).
* **Weather:** ECMWF AIFS through Open-Meteo, falling back to NOAA GFS.
  AIFS gave the best surge forecasts of the archived sources, ahead of GFS and ECMWF IFS.
* **Online bias correction:** every run re-forecasts the last 150 days with the archived
  runs of the same weather model, scores them, and subtracts the mean miss by lead over the
  last 90 days. This removes the slow drift of sea level (ENSO, the trend) that a model
  trained on 1980–2014 under-forecasts.
* **Uncertainty:** Gaussian, σ by lead from the validation block. In the test it covered
  80 % of outcomes with AIFS forcing.

Test, Mar 2025 – Nov 2026, with the archived AIFS forecasts actually issued
(RMSE, cm):

| Lead | 1 h | 24 h | 72 h | 120 h | 168 h | all |
|---|---|---|---|---|---|---|
| Golden Gate model | 1.7 | 2.4 | 3.7 | 4.4 | 5.3 | 4.0 |
| On-device `SurgeModel` | 3.1 | 3.9 | 5.3 | 6.4 | 7.1 | 5.6 |

## Feed: `surge-feed.json`, version 1

Published by `.github/workflows/surge-feed.yml` every 3 hours as the asset
`surge-feed.json` on the release tagged `surge-feed`
(`research/tide-models/scripts/surge_feed.py`). Times are UTC ISO 8601, levels in metres.

```json
{
  "version": 1,
  "generated": "2026-12-01T06:31:00Z",
  "stations": {
    "noaa-coops:9414290": {
      "station": "noaa-coops:9414290", "name": "San Francisco",
      "issued": "2026-12-01T06:00:00Z",          // latest observation used
      "model": "ridge-main", "forcing": "aifs",   // or "gfs"
      "start": "2026-12-01T07:00:00Z", "step_seconds": 3600,
      "residual": { "p025": [...168], "p100": [...], "p500": [...], "p900": [...], "p975": [...] },
      "tide_prediction": [...168],               // NOAA prediction, MLLW (reference only)
      "observed_residual": { "start": "...", "values": [...48] },  // NOAA basis, hourly
      "bias_correction_m": [...168],             // already included in residual
      "nudge_kernel": [[...168] x 12],
      "verification": { "window_days": 60, "issues": 240, "leads": [6, 24, 72, 120, 168],
                        "rmse_m": [...], "raw_rmse_m": [...], "bias_m": [...], "coverage80": 0.67 }
    }
  }
}
```

`nudge_kernel[k-1][L-1]` is the expected miss at lead L per unit of the miss seen at
lead k (k = 1…12). It is fitted on the validation block: a forecast's miss fades within
hours but comes back a day later, because its errors in the daily cycle repeat.

## In the app

`ForecastService` fetches the feed when `TIDE_SURGE_FEED_URL` is set (Info.plist
`TideSurgeFeedURL`, in the app and the widget; `-SurgeFeedURL <url>` in Debug builds),
with a 15-minute cache. `TotalWaterLevelForecaster` uses it when it covers the station
and was issued less than 12 hours ago (`SurgeFeedBlend`):

1. **Alignment:** the feed's residual is measured against NOAA's prediction and the app's
   against its own harmonic prediction. Their median difference over the feed's last 48 h
   (a few mm) is added.
2. **Nudge:** the miss at the latest reading (raw readings minus the tide over the last
   half hour) is carried forward with the feed's kernel.
3. **Replace, then hand back:** for the feed's 7 days its surge and σ replace the on-device
   surge and the NWS blend. After that the on-device forecast takes over, offset by the
   gap at the hand-over, which decays with a 24 h e-folding time.

Anything else falls back to the on-device model: no URL configured, a failed fetch, a
station the feed doesn't cover, a feed older than 12 h, or a non-tidal station. The
forecast records the feed in `WaterLevelForecast.surgeFeed`, and each `SurgeForecastPoint`
records `feedWeight` and `onDeviceSurge`. The UI shows these in the model details, the
surge drivers (a "Golden Gate model adjustment"), and a step of *How this forecast works*.

## Operating it

* **Setup:** point `TIDE_SURGE_FEED_URL` at
  `https://github.com/OWNER/REPO/releases/download/surge-feed/surge-feed.json`
  (Config/Secrets.xcconfig; see the example there). The workflow needs Actions enabled
  and `contents: write` for its release upload. It uses Open-Meteo's free tier, so set
  an `OPEN_METEO_API_KEY` repository secret for commercial use.
* **Scheduling:** GitHub's scheduler drops most cron runs (about one a day gets
  through), which isn't enough to keep the feed under 12 hours old. Dispatch the workflow
  every 3 hours from a machine you control as well, e.g. a crontab entry
  `20 */3 * * * gh workflow run surge-feed.yml -R OWNER/REPO` (with a token that may run
  workflows). The run that arrives second finds a feed under 2 hours old and skips;
  dispatch with `-f force=true` to run anyway.
* **Archive:** each published feed is also committed to the branch `surge-feed-archive`
  as `archive/YYYY/MM/<issued>.json`, so past forecasts can be scored against the gauge.
* **Failures:** a failed run leaves the previous file in place. The app stops using a file
  more than 12 hours old, so missing 3 runs in a row means the on-device model.
* **Retraining:** `research/tide-models` (`run_all.sh`, then `scripts/export_feed_model.py`).
  Commit the new `feed/ridge_sf.json`. `scripts/check_feed.py` checks that the export
  reproduces the research forecasts. Given a table saved with
  `surge_feed.py --table`, it also checks that the live inputs match the training data.
