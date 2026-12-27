"""Live San Francisco surge forecast for the app: writes surge-feed.json.

Run every few hours by .github/workflows/surge-feed.yml; stateless, so a failed or
skipped run only leaves the previous file in place. Each run:

1. fetches the last ~250 days of hourly water levels and NOAA predictions at the 20
   CO-OPS gauges the model uses, ERA5 (older than ~6 days) and the forecast model's own
   recent hours and next 8 days at the 6 weather points (common.POINT_CELLS), its archived
   runs by lead day (Open-Meteo previous-runs API), Delta inflow (USGS) and the ONI;
2. builds the hourly table exactly as the training data was built (build_dataset.py's
   parse functions) and the model's features with the research feature code (Context);
3. refits the tide table's error at San Francisco from the last 3 years (tide_refit.py) and
   forecasts the residual (observed - NOAA tide prediction) 1-168 h ahead from its latest
   observation: the mean of a ridge (feed/ridge_sf.json) and a small transformer ensemble
   (feed/former_sf.npz, run in numpy), driven by ECMWF AIFS (GFS if AIFS is unavailable);
4. re-forecasts every 6-hourly issue of the last 150 days with the archived runs, scores
   them against what happened, subtracts each model's recent mean error by lead, and sets the
   width of the error bands from the last 60 days, reporting that verification too.

    python scripts/surge_feed.py --out out/surge-feed.json [--now 2026-11-20T12] [--forcing gfs]

Optional OPEN_METEO_API_KEY (commercial use) switches Open-Meteo to its customer hosts.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import common
from build_dataset import (coops_frame, flow_hourly, hourly_json_frame, met_point_frame, nwp_point_frame, oni_hourly,
                           parse_coops_csv, usgs_json_series)
from common import COOPS_STATIONS, ERA5_POINTS, ERA5_VARS, POINT_CELLS, ROOT, TARGET, http_get
from features import H, LEADS, issue_times, targets
from former_np import FormerModel
from ml_data import future_met
from tabular import Context
from tide_refit import TideRefit

common.USER_AGENT = "tide-surge-feed/1.0 (open-source tide app; github workflow)"

FEED_MODEL = ROOT / "feed" / "ridge_sf.json"
FORMER = ROOT / "feed" / "former_sf.npz"
NWP_MODELS = {"aifs": "ecmwf_aifs025_single", "gfs": "gfs_global"}
STATION_KEY = f"noaa-coops:{TARGET}"
HISTORY_DAYS = 150     # issues re-forecast: 90 days of bias-correction history before each verified one
VERIFY_DAYS = 60       # verification window (each issue in it has its full correction history)
LOOKBACK_DAYS = 250    # data window: history + the 90-day features of its first issue
ERA5_LAG_DAYS = 6
TIDE_YEARS = 3         # of San Francisco readings before the oldest tide refit
BIAS_DAYS = 30         # e-folding age of the misses in the bias correction
BIAS_SHRINK = 8        # pulls it to zero while few misses are known (in issues)
BAND_DAYS = 60         # the error bands follow the misses of these days,
BAND_PRIOR = 60        # and the validation sigma, which counts as this many issues
POOL_H = 12            # both are averaged over leads this many hours either side
FORMER_FROM_H = 6      # the transformer's share grows from 0 at 1 h to a half here
COOPS = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"


def om_host(kind: str) -> str:
    key = os.environ.get("OPEN_METEO_API_KEY")
    hosts = {"forecast": "api.open-meteo.com", "archive": "archive-api.open-meteo.com",
             "previous": "previous-runs-api.open-meteo.com"}
    h = hosts[kind]
    return f"https://customer-{h}" if key else f"https://{h}"


def om_get(kind: str, point: str, params: dict) -> dict:
    p = {**params, "cell_selection": POINT_CELLS[point], "wind_speed_unit": "ms", "timezone": "GMT"}
    if os.environ.get("OPEN_METEO_API_KEY"):
        p["apikey"] = os.environ["OPEN_METEO_API_KEY"]
    path = "/v1/archive" if kind == "archive" else "/v1/forecast"
    obj = json.loads(http_get(om_host(kind) + path, p, retries=4, backoff=10))
    if "hourly" not in obj:
        raise RuntimeError(f"Open-Meteo {kind}: {str(obj)[:200]}")
    return obj


def coops_csv(product: str, code: str, begin: datetime, end: datetime, **extra) -> str:
    p = {"product": product, "station": code, "begin_date": f"{begin:%Y%m%d}", "end_date": f"{end:%Y%m%d}",
         "datum": "MLLW", "units": "metric", "time_zone": "gmt", "format": "csv", "application": "tide_surge_feed", **extra}
    text = http_get(COOPS, p, retries=4).decode()
    time.sleep(0.2)
    return text if text.startswith("Date Time") else ""


def fetch_coops(code: str, start: datetime, now: datetime, end: datetime, index) -> pd.DataFrame:
    """Same combination as build_dataset.coops: verified hourly heights, else 6-min data on the hour."""
    obs = [s for s in [parse_coops_csv(coops_csv("hourly_height", code, start, now), "Water Level")] if s is not None]
    six = []
    d = now - timedelta(days=93)
    while d <= now:
        d2 = min(d + timedelta(days=30), now)
        s = parse_coops_csv(coops_csv("water_level", code, d, d2), "Water Level")
        if s is not None:
            six.append(s)
        d = d2 + timedelta(days=1)
    pred = [s for s in [parse_coops_csv(coops_csv("predictions", code, start, end, interval="h"), "Prediction")] if s is not None]
    return coops_frame(code, obs, six, pred, index)


def fetch_met(forcing: str, start: datetime, now: datetime, index) -> tuple[dict, dict]:
    """Past weather (ERA5, then the forecast model's own recent hours) and its forecast, per point,
    in the ERA5 columns; and its archived runs by lead day in <forcing>_<pt>_<var>_d<k> columns."""
    era5_end = now - timedelta(days=ERA5_LAG_DAYS)
    hist_start = now - timedelta(days=HISTORY_DAYS + 9)
    prev_vars = [f"{v}_previous_day{k}" for v in ERA5_VARS for k in range(1, 8)]
    met, prev = {}, {}
    for name, (lat, lon) in ERA5_POINTS.items():
        era = om_get("archive", name, {"latitude": lat, "longitude": lon, "start_date": f"{start:%Y-%m-%d}",
                                 "end_date": f"{era5_end:%Y-%m-%d}", "hourly": ",".join(ERA5_VARS), "models": "era5"})
        fc = om_get("forecast", name, {"latitude": lat, "longitude": lon, "hourly": ",".join(ERA5_VARS),
                                 "models": NWP_MODELS[forcing], "past_days": 10, "forecast_days": 9})
        # ERA5 where it exists (as in training), the forecast model's hours after it.
        df = hourly_json_frame([era["hourly"]]).dropna(how="all")
        f = hourly_json_frame([fc["hourly"]]).dropna(how="all")
        df = pd.concat([df, f[f.index > df.index.max()]]) if len(df) else f
        met.update(met_point_frame(name, df, index))
        pr = om_get("previous", name, {"latitude": lat, "longitude": lon, "start_date": f"{hist_start:%Y-%m-%d}",
                                 "end_date": f"{now:%Y-%m-%d}", "hourly": ",".join(prev_vars),
                                 "models": NWP_MODELS[forcing]})
        prev.update(nwp_point_frame(forcing, name, hourly_json_frame([pr["hourly"]]), index))
        time.sleep(1)
    return met, prev


def fetch_flow_oni(start: datetime, now: datetime, index) -> dict:
    out = {}
    for site, param, name in (("11447650", "72137", "sac_q"), ("11303500", "00060", "sj_q")):
        try:
            obj = json.loads(http_get("https://waterservices.usgs.gov/nwis/dv/",
                                      {"format": "json", "sites": site, "parameterCd": param, "siteStatus": "all",
                                       "startDT": f"{start - timedelta(days=15):%Y-%m-%d}", "endDT": f"{now:%Y-%m-%d}"}, retries=3))
            out[name] = flow_hourly(usgs_json_series(obj), index)
        except Exception as e:  # held forward by the feature code; logged, not fatal
            print(f"warning: USGS {site} unavailable: {e}", file=sys.stderr)
            out[name] = pd.Series(np.nan, index=index)
    try:
        out["oni"] = oni_hourly(http_get("https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt", retries=3).decode(), index)
    except Exception as e:
        print(f"warning: ONI unavailable: {e}", file=sys.stderr)
    return out


def tide_history(df: pd.DataFrame, now: datetime) -> TideRefit:
    """The tide refits the issues in df need, from San Francisco's readings of the years before."""
    begin = (now - timedelta(days=HISTORY_DAYS + 32 + int(TIDE_YEARS * 365.25))).replace(hour=0)
    split = df.index[0]
    index = pd.date_range(begin, split - pd.Timedelta(hours=1), freq="h")
    obs, pred = [], []
    d = begin
    while d < split:
        e = min(d + timedelta(days=360), split.to_pydatetime())
        for out, product, col, kw in ((obs, "hourly_height", "Water Level", {}), (pred, "predictions", "Prediction", {"interval": "h"})):
            x = parse_coops_csv(coops_csv(product, TARGET, d, e, **kw), col)
            if x is not None:
                out.append(x)
        d = e
    old = coops_frame(TARGET, obs, [], pred, index)[f"res_{TARGET}"]
    r = pd.concat([old, df[f"res_{TARGET}"]])
    if old.notna().mean() < 0.5:
        raise RuntimeError("San Francisco's readings of the last years are incomplete")
    return TideRefit(r.to_numpy(np.float64), r.index, df.index[0], since=now - timedelta(days=HISTORY_DAYS + 1))


def build_table(now: datetime, forcing: str) -> pd.DataFrame:
    start = (now - timedelta(days=LOOKBACK_DAYS)).replace(hour=0)
    end = now + timedelta(days=8)
    index = pd.date_range(start, end, freq="h", tz="UTC")
    parts = []
    for code in COOPS_STATIONS:
        try:
            parts.append(fetch_coops(code, start, now, end, index))
        except Exception as e:
            if code == TARGET:
                raise
            print(f"warning: CO-OPS {code} unavailable: {e}", file=sys.stderr)
    met, prev = fetch_met(forcing, start, now, index)
    parts.append(pd.DataFrame({**met, **prev, **fetch_flow_oni(start, now, index)}, index=index))
    df = pd.concat(parts, axis=1).astype("float32")  # as data/hourly.parquet
    df.index.name = "time"
    return df


class RidgeModel:
    def __init__(self, path: Path = FEED_MODEL):
        m = json.loads(path.read_text())
        self.meta = m
        self.names = m["names"]
        self.mu, self.sd = np.array(m["mu"]), np.array(m["sd"])
        self.coef = np.array(m["coef"]).reshape(m["coef_shape"])
        self.sigma = np.array(m["sigma"])

    def predict(self, ctx: Context, refit: TideRefit, idx: np.ndarray, fut: np.ndarray) -> np.ndarray:
        X, _, ii, jj = ctx.rows(idx, fut)
        n = len(self.mu)
        if ctx.names != self.names[:n]:
            raise RuntimeError("feature names differ from the exported model's: re-export it")
        Z = np.nan_to_num((X.astype(np.float64) - self.mu) / self.sd)
        out = np.empty((len(idx), H))
        out[ii, jj] = self.coef[jj, 0] + np.einsum("ij,ij->i", Z, self.coef[jj, 1:n + 1]) + ctx.r3[idx][ii]
        return out + np.einsum("ijk,jk->ij", refit.features(idx), self.coef[:, n + 1:])


def pooled(a: np.ndarray) -> np.ndarray:
    """Running mean over leads (last axis), the ends held."""
    k = np.ones(2 * POOL_H + 1) / (2 * POOL_H + 1)
    return np.apply_along_axis(lambda x: np.convolve(np.pad(x, POOL_H, mode="edge"), k, "valid"), -1, a)


def recent_bias(iss: np.ndarray, med: np.ndarray, y: np.ndarray) -> np.ndarray:
    """[n, H] correction: the mean miss by lead over earlier issues, weighted by exp(-age / BIAS_DAYS). Only
    misses known at each issue time count, so past forecasts are corrected as they would have been."""
    err = y - med
    ok = np.isfinite(err)
    e = np.where(ok, err, 0.0)
    age = iss[:, None] - iss[None]
    w0 = np.exp(-np.maximum(age, 0) / (24.0 * BIAS_DAYS))
    out = np.empty_like(med)
    for j in range(med.shape[1]):
        w = w0 * (age >= j + 1) * ok[None, :, j]
        out[:, j] = (w @ e[:, j]) / (w.sum(1) + BIAS_SHRINK)
    return pooled(out)


def recent_sigma(iss: np.ndarray, err: np.ndarray, prior: np.ndarray) -> np.ndarray:
    """[n, H] sigma: the rms miss by lead over the last BAND_DAYS known at each issue time, with the prior."""
    ok = np.isfinite(err)
    e2 = np.where(ok, err, 0.0) ** 2
    age = iss[:, None] - iss[None]
    out = np.empty_like(err)
    for j in range(err.shape[1]):
        w = ((age >= j + 1) & (age <= 24 * BAND_DAYS) & ok[None, :, j]).astype(float)
        out[:, j] = (w @ e2[:, j] + BAND_PRIOR * prior[j] ** 2) / (w.sum(1) + BAND_PRIOR)
    return pooled(np.sqrt(out))


def combine(iss: np.ndarray, ridge: np.ndarray, former: np.ndarray, y: np.ndarray, prior: np.ndarray):
    """Corrected mean, sigma and the correction made, for every issue."""
    w = 0.5 * np.clip((LEADS - 1) / (FORMER_FROM_H - 1), 0, 1)
    raw = ridge * (1 - w) + former * w
    mean = (ridge + recent_bias(iss, ridge, y)) * (1 - w) + (former + recent_bias(iss, former, y)) * w
    return mean, recent_sigma(iss, y - mean, prior), mean - raw


def forecast(df: pd.DataFrame, now: datetime, forcing: str, model: RidgeModel, former: FormerModel, refit: TideRefit) -> dict:
    r = df[f"res_{TARGET}"].to_numpy(np.float64)
    i_now = int(np.searchsorted(df.index, pd.Timestamp(now)))
    seen = np.flatnonzero(~np.isnan(r[: i_now + 1]))
    if not len(seen) or i_now - seen[-1] > 6:
        raise RuntimeError("San Francisco has no observation in the last 6 h")
    t0 = int(seen[-1])
    ctx = Context(df)
    issued = df.index[t0]
    hist = issue_times(df, str(issued - pd.Timedelta(days=HISTORY_DAYS)), str(issued - pd.Timedelta(hours=1)))
    if len(hist) < 100:
        raise RuntimeError(f"only {len(hist)} past issues to calibrate on")
    # Past issues with the archived runs of the same model (as in the evaluation); the live issue
    # with the newest run, held in the weather columns for the hours after the last observation.
    iss = np.append(hist, t0)
    fut = np.concatenate([future_met(df, ctx.met, hist, forcing), future_met(df, ctx.met, np.array([t0]))])
    ridge, deep = model.predict(ctx, refit, iss, fut), former.predict(df, refit, iss, fut)
    if not (np.isfinite(ridge[-1]).all() and np.isfinite(deep[-1]).all()) or np.isnan(fut[-1]).any():
        raise RuntimeError("live forecast has missing values (check the weather forecast)")
    # A past issue without its archived weather is not a fair miss to learn from.
    ridge[np.isnan(fut).any((1, 2))] = np.nan
    y = targets(df, iss)
    y[iss[:, None] + LEADS[None, :] > t0] = np.nan  # only what was known at issue time
    means, sigmas, corr = combine(iss, ridge, deep, y, model.sigma)
    mean, sigma = means[-1], sigmas[-1]

    # Verification of the corrected past forecasts, by lead.
    err = (y - means)[:-1]
    raw = (y - means + corr)[:-1]
    recent = df.index[hist] >= issued - pd.Timedelta(days=VERIFY_DAYS)
    ver = {"window_days": VERIFY_DAYS, "issues": int(recent.sum()), "leads": [6, 24, 72, 120, 168]}
    for name, e in (("rmse_m", err), ("raw_rmse_m", raw)):
        ver[name] = [round(float(np.sqrt(np.nanmean(e[recent, L - 1] ** 2))), 4) for L in ver["leads"]]
    ver["bias_m"] = [round(float(np.nanmean(err[recent, L - 1])), 4) for L in ver["leads"]]
    z80 = 1.2816
    inside = np.abs(err[recent]) <= z80 * sigmas[:-1][recent]
    ver["coverage80"] = round(float(np.nanmean(np.where(np.isnan(err[recent]), np.nan, inside))), 3)

    z = {"p025": -1.959964, "p100": -1.281552, "p500": 0.0, "p900": 1.281552, "p975": 1.959964}  # Gaussian
    q = {k: mean + v * sigma for k, v in z.items()}
    tide = df[f"tide_{TARGET}"].to_numpy(np.float64)[t0 + LEADS]
    obs_start = t0 - 47
    return {
        "station": STATION_KEY,
        "name": "San Francisco",
        "issued": issued.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": "ridge+former-v3",
        "forcing": forcing,
        "start": (issued + pd.Timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "step_seconds": 3600,
        "residual": {k: [round(float(v), 4) for v in arr] for k, arr in q.items()},
        "tide_prediction": [round(float(v), 4) if np.isfinite(v) else None for v in tide],
        "observed_residual": {
            "start": df.index[obs_start].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "values": [round(float(v), 4) if np.isfinite(v) else None for v in r[obs_start: t0 + 1]],
        },
        "bias_correction_m": [round(float(v), 4) for v in corr[-1]],
        # Expected miss at each lead per unit of the miss seen k hours after issue (k = row + 1).
        "nudge_kernel": model.meta["nudge_kernel"],
        "verification": ver,
    }


def validate(st: dict) -> None:
    p50 = np.array(st["residual"]["p500"])
    if len(p50) != H or not np.isfinite(p50).all() or np.abs(p50).max() > 2.0:
        raise RuntimeError("forecast failed sanity checks")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="out/surge-feed.json")
    ap.add_argument("--now", help="UTC hour to forecast from (default: now)")
    ap.add_argument("--forcing", choices=list(NWP_MODELS), help="weather model (default: aifs, then gfs)")
    ap.add_argument("--table", help="also save the assembled hourly table (parquet) here")
    a = ap.parse_args()
    now = (datetime.fromisoformat(a.now).replace(tzinfo=timezone.utc) if a.now
           else datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    model, former = RidgeModel(), FormerModel(FORMER)
    st, errors = None, []
    for forcing in ([a.forcing] if a.forcing else [model.meta["forcing"], model.meta["fallback_forcing"]]):
        try:
            t0 = time.time()
            df = build_table(now, forcing)
            if a.table:
                df.to_parquet(a.table)
            st = forecast(df, now, forcing, model, former, tide_history(df, now))
            validate(st)
            print(f"{forcing}: issued {st['issued']}, built in {time.time() - t0:.0f} s; "
                  f"verification RMSE {st['verification']['rmse_m']} m at {st['verification']['leads']} h")
            break
        except Exception as e:
            errors.append(f"{forcing}: {e}")
            print(f"{forcing} failed: {e}", file=sys.stderr)
            st = None
    if st is None:
        sys.exit("no forecast: " + "; ".join(errors))
    feed = {"version": 1, "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "stations": {STATION_KEY: st}}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(feed, separators=(",", ":"), allow_nan=False))
    tmp.replace(out)
    print(f"wrote {out} ({out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
