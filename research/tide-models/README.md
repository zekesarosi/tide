# Tide + surge models for San Francisco (research)

Research-grade evaluation of total-water-level forecasts at **NOAA CO-OPS 9414290
(San Francisco, Golden Gate)**, 1980–2026, separate from the app. Every model
forecasts the non-tidal residual *r = observed − NOAA tide table* from 1 to 168 h
ahead; total water level is tide table + residual forecast, so its error is the
residual error.

Open [`report.html`](report.html) for the interactive version (lead-time skill,
ranked tables, spaghetti/cone charts for six storms, drivers).

<!--FINDINGS-->

## Data

All downloads are cached under `data/` (git-ignored) by the `scripts/fetch_*.py`
scripts, with a generic User-Agent, the APIs' documented maximum ranges, and
throttling.

| Source | What | Period |
|---|---|---|
| NOAA CO-OPS data API | hourly heights (verified) + 6-min preliminary for recent months, hourly predictions, harmonic constants; SF met | 1980 – Nov 2026 |
| 20 CO-OPS gauges | SF, Alameda, Point Reyes, Richmond, Port Chicago, Redwood City, Arena Cove, Monterey, Port San Luis, Santa Monica, Los Angeles, La Jolla, San Diego, Crescent City, North Spit, South Beach, Astoria, Neah Bay, Seattle, Honolulu | 1980 – 2026 (varies) |
| ERA5 via Open-Meteo archive (`models=era5`) | hourly MSL pressure, 10 m wind at 6 points (Golden Gate, Central Bay, Point Arena offshore, Monterey offshore, 300 km offshore, Crescent City offshore) | 1979 – Nov 2026 |
| GFS via Open-Meteo previous-runs API (`gfs_global`) | the forecast actually issued 1–7 days before each valid hour, same 6 points | Jan 2024 – Nov 2026 |
| NOAA ESTOFS / STOFS-2D-Global (AWS Open Data) | operational surge guidance at SF, daily 00z cycle, `points.swl.nc` | Dec 2020 – Nov 2026 |
| NDBC 46026, 46012, 46013, 46042 | buoy pressure, wind, waves | 1980 – 2026 |
| USGS 11447650 + 11303500 | Sacramento + San Joaquin daily discharge (Delta inflow) | 1979 – 2026 |
| NOAA CPC | Oceanic Niño Index | 1950 – 2026 |

Notes: the SF gauge has a gap from Jan to early Jul 2024. Verified hourly
heights are on the hour; preliminary months use the 5-sample mean of 6-min data
around the hour. River flow and ONI are stamped when they would have been known
(flow the next morning, ONI ~10 days after its season ends).

## Evaluation design

* **Strict time blocks, never shuffled.** Main fold: train 1980–2014, validate
  2015–2019, test 2020-01 – 2026-11. Backward fold: train 1992–2015, validate
  2016–2019, test 1980–1991 (to score the 1982–83 El Niño and the January 1983
  record). 8-day purge gaps so no 168 h target window crosses a boundary.
* **Issue times** every 6 h (00/06/12/18 UTC) with an observation in the last 3 h.
  All models are scored on the identical set of issues.
* **Forcing after the issue time**
  * *perfect* (ERA5 at the valid time): an upper bound for any weather-driven model,
    the same assumption as the app's own hindcast.
  * *gfs*: the GFS forecast that had actually been issued `ceil(lead/24)` days
    before the valid hour (Jul 2024 – Nov 2026). Day-1 bias: the
    `gfs_seamless` blend switches to HRRR for day 1 (σ 1.3 hPa vs 1.0 hPa at
    day 2), so only `gfs_global` is used.
* **Metrics**: RMSE/MAE by lead (median as point forecast), MSE skill vs
  persistence and vs the app model, 80 % and 95 % interval coverage, CRPS
  (integrated pinball loss over the 9 forecast quantiles), and peak errors
  for named storms.

## Models

| Name | What it is |
|---|---|
| `tide` | NOAA tide table only |
| `persist` | tide + mean residual of the last 3 h, held |
| `damped` | tide + 30-day mean residual + per-lead regression-damped current anomaly |
| `app` | Python port of the app's `SurgeModel` (TideKit): 30-day rolling ridge on pressure@3 h, \|U\|u and \|U\|v at 3 and 18 h memories, tide level and rate; learned AR persistence of its error; hindcast blend with naive persistence; weather-skill shrinkage past 48 h; the app's own σ recipe. Refit at every issue. |
| `stofs` | NOAA ESTOFS/STOFS-2D-Global surge (00z cycle, 06z/12z issues) + NOAA tide, bias-corrected over the last 12 h |
| `ridge` | direct per-lead ridge on 88 engineered features (168 coefficient vectors) |
| `gbm` | LightGBM, one model per quantile (9), lead as a feature, same features |
| `deep` | **SurgeFormer**: transformer over 3-h patches of 72 past hours (residuals at 20 gauges + masks, ERA5 at 6 points, tide) and 168 future hours (forcing + tide), static context (30/90-day mean residual, Delta flow, ONI, season; hidden for 30 % of training samples so the model can't key on the year), 9 monotone quantiles, pinball loss, dropout 0.2, AdamW (wd 0.05), one-cycle LR 1e-3 for 5 epochs over issues every 2 h, best epoch on validation; 5-seed deep ensemble (quantiles averaged) |
| `*_aug` | trained with a real GFS-minus-ERA5 error trajectory (from Jan–Jun 2024, before the GFS test) added to each sample's future forcing, so the model learns how much to trust a forecast |
| `*_cal` | per-lead interval scale fitted on the validation block (median unchanged) |
| `deep_nowx`, `deep_sfonly` | ablations: no weather after the issue time; no gauges except SF |

Engineered features (ridge, GBM): current residual and its 3 h / 7 / 30 / 90-day
means and changes, the residual at the same hour of day and at the same M2 tidal
phase in the last three cycles before the issue time, 25 h low-passed residual at every other gauge (and 24 h earlier
for the three southern gauges, for coastal-trapped waves), pressure and wind-stress
filters now and at the valid time, pressure at all 6 points, forcing averaged over
(t, t + h], tide level/rate/spring-neap amplitude at the valid time, Delta flow,
ONI, season.

## Reproduce

```sh
cd research/tide-models
./run_all.sh          # ~2 h of downloads (Open-Meteo rate limit) + ~3 h of training on Apple silicon
```

Single steps: `scripts/build_dataset.py`, `scripts/baselines.py main early`,
`scripts/tabular.py main [--aug]`, `scripts/deep.py main [--aug] [--seeds N]`,
`scripts/evaluate.py`, `scripts/calibrate.py <model>…`, `scripts/events.py`,
`scripts/report.py`. PyTorch uses the MPS backend when available.

Committed: code, `results/*.csv|json` (scores, events, drivers, feature
importances), `figures/*.png`, `report.html`. Not committed: `data/` (raw and
derived data, forecasts) and `models/` (weights).
