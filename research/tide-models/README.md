# Tide + surge models for San Francisco (research)

Research-grade evaluation of total-water-level forecasts at **NOAA CO-OPS 9414290
(San Francisco, Golden Gate)**, 1980–2026, separate from the app. Every model
forecasts the non-tidal residual *r = observed − NOAA tide table* from 1 to 168 h
ahead; total water level is tide table + residual forecast, so its error is the
residual error.

Open [`report.html`](report.html) for the interactive version (lead-time skill,
ranked tables, spaghetti/cone charts for six storms, drivers).

## Findings

RMSE of the residual (= total water level) forecast, 1–168 h, in cm. The models
compared were trained on 1980–2014 and tuned on 2015–19, with identical issue times
within each column.

| Model | 2020–26, ERA5 weather | 2025–26, AIFS forecasts | 2024–26, GFS forecasts |
|---|---|---|---|
| Blend (ridge, LightGBM, SurgeFormer) + bias correction | **3.11** | **3.93** | 4.62 |
| SurgeFormer v2, forecast-error trained + bias correction | 3.33 | 4.03 | **4.41** |
| Direct ridge + bias correction (**served to the app**) | 3.41 | 4.01 | 5.05 |
| LightGBM + bias correction | 3.40 | 4.27 | 4.89 |
| Direct ridge, no bias correction | 4.10 | 4.80 | 6.19 |
| App's on-device model (Python port) | 5.49 | 5.62 | 5.75 |
| NOAA STOFS-2D-Global + 12 h bias fix (06z/12z issues) | – | – | 6.80 (ours 4.40) |
| Persistence | 7.82 | – | – |
| Tide table only | 11.43 | – | – |

1. **Bias correction is the largest single gain (15–25%).** San Francisco ran about 6 cm
   above the 1980–2014 mean in 2024–26 (trend plus El Niño), and every model drifted
   back toward its training mean. The correction subtracts each model's mean miss by
   lead over the last 90 days, using only forecasts already verified at the issue time
   (`scripts/debias.py`; window chosen on 2015–19). It helped every model, including
   with perfect weather (ridge 4.10 → 3.41 cm).
2. **Learned models beat the app's 30-day model by 25–45%.** The gain is largest at
   short leads (1–24 h: 3.4 → 2.3 cm) and still 15–30% at day 7. Most of the gain comes
   from information the app's model doesn't use: gauges along the coast (coastal-trapped
   waves from the south lead San Francisco by about a day), multi-week means, and the
   same hour of day and M2 phase in past cycles. Next come weather at six points and
   35 years of training data.
3. **The weather forecast matters only after about 3 days.** With the forecasts actually
   issued, the best models lose almost nothing to perfect ERA5 weather through 72 h,
   and 1–2 cm at day 7. **ECMWF AIFS is the best source** (pressure error 2.2 hPa at
   day 7 vs 2.8 for ECMWF IFS and 3.2 for GFS, against buoy 46026). Models trained on
   ERA5 also transfer to it best, since AIFS learned to reproduce ERA5. Despite better
   pressure forecasts, IFS only matched GFS.
4. **Training on forecast errors buys robustness.** The SurgeFormer trained with real
   GFS-minus-ERA5 errors added to its inputs barely changes between weather sources
   (4.0–4.4 cm). Ridge, trained on ERA5 alone, degrades badly with GFS (5.05 cm) once
   the Golden Gate point is a sea cell (see Data). The deep model is the fallback
   choice if AIFS goes away.
5. **Grid cells matter.** Open-Meteo's default picks a land cell. Our Golden Gate point
   was in Marin for GFS and at Point Reyes for ERA5. With sea cells, ERA5 is within
   0.4 hPa of buoy 46026, and GFS's apparent 1.9 m/s wind bias disappears.
6. **Quality control was a correctness fix, not a skill gain.** It masked clock errors and
   spikes (0.39% of hours, none in the main test) and moved scores by at most 0.02 cm.
7. **Uncertainty:** the bias-corrected ridge covers 80% with ERA5 or AIFS. With GFS, every
   model's 80% band covers only about 70%, because calibration used ERA5 weather. Storm
   peaks are under-forecast by all models (mean |peak error| 9–17 cm; NOAA STOFS 15 cm).
8. **A forecast's miss fades within hours but comes back a day later.** Its daily-cycle
   errors repeat. Given the miss at lead k, the expected miss later is a fixed kernel,
   fitted on validation. The app applies it to its latest reading: a miss known 6 h
   after issue cuts the 30 h error from 3.3 to 2.6 cm.

What moves the water (`results/drivers.json`), out of σ = 9.9 cm:
- **Slower than a month (51%):** the 1.8 mm/yr trend, and El Niño (+4.4 cm/°C ONI, 1-month lag).
- **Weather, 1–30 days (31%):** pressure explains 61% of this band (−1.16 cm/hPa), plus wind 80%, plus southern gauges 92%.
- **Sub-daily (11%):** modulated by Delta outflow.
- **Waves add nothing.**

**Update, December 2026:** the feed now serves the mean of a ridge and a retrained SurgeFormer, about 8% better:
see [docs/SURGE_FEED.md](../../docs/SURGE_FEED.md). What follows describes the first version.

**In the app:** a workflow publishes the bias-corrected ridge, driven by AIFS, every
3 hours as `surge-feed.json`. The app uses it for San Francisco, aligned and nudged on
the phone, with its on-device model as the fallback ([docs/SURGE_FEED.md](../../docs/SURGE_FEED.md)).
The ridge is served instead of the blend because it is as accurate with AIFS (4.01 vs 3.93 cm)
and its band covers 80%. It is also small: the feed needs only numpy and pandas, and
`scripts/check_feed.py` checks train/serve parity.
Core ML was not needed: the inputs, 20 gauges over 90 days and the model's own verified
forecasts, are what make it a server job.

Caveats:
- The Bay point's archived forecast runs were refetched with the land cell after the first
  scoring. The numbers above are from the rerun.
- The bias-correction window and the nudge kernel were chosen on 2015–19, not on the test years.
- The AIFS archive starts in early 2025, so its test has 2,565 issues.

## Data

All downloads are cached under `data/` (git-ignored) by the `scripts/fetch_*.py`
scripts, with a generic User-Agent, the APIs' documented maximum ranges, and
throttling.

| Source | What | Period |
|---|---|---|
| NOAA CO-OPS data API | hourly heights (verified) + 6-min preliminary for recent months, hourly predictions, harmonic constants; SF met | 1980 – Nov 2026 |
| 20 CO-OPS gauges | SF, Alameda, Point Reyes, Richmond, Port Chicago, Redwood City, Arena Cove, Monterey, Port San Luis, Santa Monica, Los Angeles, La Jolla, San Diego, Crescent City, North Spit, South Beach, Astoria, Neah Bay, Seattle, Honolulu | 1980 – 2026 (varies) |
| ERA5 via Open-Meteo archive (`models=era5`) | hourly MSL pressure, 10 m wind at 6 points (Golden Gate, Central Bay, Point Arena offshore, Monterey offshore, 300 km offshore, Crescent City offshore) | 1979 – Nov 2026 |
| GFS (`gfs_global`), ECMWF IFS (`ecmwf_ifs025`) and AIFS (`ecmwf_aifs025_single`) via Open-Meteo's previous-runs API | the forecast actually issued 1–7 days before each valid hour, same 6 points | 2024 (AIFS: 2025) – Nov 2026 |
| NOAA ESTOFS / STOFS-2D-Global (AWS Open Data) | operational surge guidance at SF, daily 00z cycle, `points.swl.nc` | Dec 2020 – Nov 2026 |
| NDBC 46026, 46012, 46013, 46042 | buoy pressure, wind, waves | 1980 – 2026 |
| USGS 11447650 + 11303500 | Sacramento + San Joaquin daily discharge (Delta inflow) | 1979 – 2026 |
| NOAA CPC | Oceanic Niño Index | 1950 – 2026 |

Notes: every Open-Meteo point uses its nearest sea cell (`common.POINT_CELLS`), except
the Bay point, whose ERA5 cell (37.75, −122.25) is land in ERA5's mask. The default
cell selection had put the Golden Gate point on land. SF hours flagged by
`scripts/qc_sf.py` (clock errors, spikes) are masked. The SF gauge has a gap from Jan to early Jul 2024. Verified hourly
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
| `*_db` | online bias correction: minus the model's mean miss by lead over the last 90 days of verified forecasts (`debias.py`) |
| `blend` | per-lead convex weights over SurgeFormer, LightGBM and ridge, fitted on validation (`blend.py`) |
| `deep_v2` | SurgeFormer with lead-normalised loss and a linear skip from the last 24 h of SF residuals |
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
./run_all.sh          # ~2 h of downloads (Open-Meteo rate limit) + ~1 h of training on a CUDA box
```

Training and scoring alone: `scripts/server_run.sh` (`FROM=<step>` to restart part way).
The served model: `scripts/export_feed_model.py` → `feed/ridge_sf.json`. Then `scripts/check_feed.py`
checks it, and `scripts/surge_feed.py --out out/surge-feed.json` runs the live feed once.
The split into causes: `scripts/export_drivers.py` → `feed/drivers_sf.json`, read by `backend/jobs/drivers.py`.

Single steps: `scripts/build_dataset.py`, `scripts/baselines.py main early`,
`scripts/tabular.py main [--aug]`, `scripts/deep.py main [--aug] [--seeds N]`,
`scripts/evaluate.py`, `scripts/debias.py <model>…`, `scripts/calibrate.py <model>…`, `scripts/events.py`,
`scripts/report.py`. PyTorch uses the MPS backend when available.

Committed: code, `results/*.csv|json` (scores, events, drivers, feature
importances), `figures/*.png`, `report.html`. Not committed: `data/` (raw and
derived data, forecasts) and `models/` (weights).
