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
* **Model:** the mean of two, both trained on 1980–2024:
  * a direct per-lead ridge regression (168 coefficient vectors, `feed/ridge_sf.json`) over residuals at 20 CO-OPS
    gauges (San Diego to Seattle, and Honolulu) now, over 3 h to 90 days and at the same hour and M2 phase of recent
    cycles; pressure and wind at 6 points now and over the forecast; the tide, Delta inflow, El Niño and the season;
  * SurgeFormer v3, a 4-member transformer ensemble (`feed/former_sf.npz`, run in numpy by `scripts/former_np.py`)
    over the last 72 h and next 168 h of the same data. Its gauges are relative to their last 90 days, so a rising sea
    stays in the range it learned. Its share grows from 0 at 1 h to a half from 6 h.
* **Tide refit:** NOAA's constants are years old, so part of the residual is tide. Both models get the residual's
  tidal part, refitted each month on the last 1 and 3 years (`scripts/tide_refit.py`).
* **Weather:** ECMWF AIFS through Open-Meteo, falling back to NOAA GFS. Averaging in GFS or ECMWF IFS made the ridge worse.
* **Online bias correction:** every run re-forecasts the last 150 days with the archived runs of the same weather model
  and subtracts each model's mean miss by lead, recent misses counting most (30-day e-folding).
* **Uncertainty:** Gaussian, σ by lead from the misses of the last 60 days and the validation block.

Test: the archived AIFS forecasts actually issued, bias correction included (RMSE, cm). The choices were made on 2025;
2026 was looked at while choosing, so only December is wholly independent, and it is short (75 issues).

| Lead | 1 h | 6 h | 24 h | 72 h | 120 h | 168 h | all |
|---|---|---|---|---|---|---|---|
| May – Dec 2025 | 1.7 | 2.2 | 2.2 | 3.2 | 3.7 | 4.4 | 3.45 |
| – ridge served before | 1.7 | 2.4 | 2.3 | 3.5 | 4.0 | 4.6 | 3.73 |
| Jan – Nov 2026 | 1.7 | 2.2 | 2.2 | 3.3 | 4.2 | 5.1 | 3.68 |
| – ridge served before | 1.7 | 2.4 | 2.3 | 3.8 | 4.6 | 5.4 | 4.04 |
| December 2026 | 1.7 | 2.4 | 2.3 | 3.5 | 4.4 | 5.4 | 3.91 |
| – ridge served before | 1.6 | 2.5 | 2.2 | 3.5 | 4.6 | 6.2 | 4.07 |

Over 2025–26 the gain is 8% (95% range 5–11%). The 80 % band covers 81 % of outcomes, 79–80 % at 168 h.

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
      "model": "ridge+former-v3", "forcing": "aifs",   // or "gfs"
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
* **Retraining:** `run_all.sh` makes the data and `ridge_main`. Then `scripts/ridge3.py` and `scripts/deep3.py SEED` for
  seeds 0–3 (3 minutes each on an RTX 5090), and `scripts/export_feed_model.py`; commit both files in `feed/`.
  `scripts/check_feed.py` replays the served code over every archived issue, and checks that none of it uses later data.
  Given a table saved with `surge_feed.py --table`, it also checks that the live inputs match the training data
  (NOAA's verification of a recent month shows up there as a difference).
