"""Hourly feature matrix, time-based splits and the common forecast format.

Every model forecasts the SF non-tidal residual r = observed - NOAA tide
prediction for leads 1..168 h from an issue hour t, using data up to t (the
residuals and other observations) plus *forcing* over t+1..t+168:

* "perfect" forcing: ERA5 (re-analysis) at the valid time, an upper bound on
  what a weather forecast can give, like the app's own hindcast.
* "gfs" forcing (2024+ only): the GFS forecast that was actually issued
  about lead/24 days before the valid time (Open-Meteo previous-runs archive).

The total water level forecast is tide + residual forecast, so its error is
the residual error.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from common import COOPS_STATIONS, DATA, ERA5_POINTS, TARGET

H = 168
LEADS = np.arange(1, H + 1)
QUANTILES = np.array([0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.975])
EVAL_LEADS = [1, 3, 6, 12, 24, 36, 48, 72, 96, 120, 144, 168]


@dataclass(frozen=True)
class Fold:
    name: str
    train: tuple[str, str]
    val: tuple[str, str]
    test: tuple[str, str]


# Strict time blocks; 8-day purge gaps so no target window crosses a boundary.
FOLDS = {
    "main": Fold("main", ("1980-01-08", "2014-12-23"), ("2015-01-01", "2019-12-23"), ("2020-01-01", "2026-11-21")),
    # Backward fold: learn from 1992-2015, test on 1980-1991 (Jan 1983 storms, 1982-83 El Nino).
    "early": Fold("early", ("1992-01-01", "2015-12-23"), ("2016-01-01", "2019-12-23"), ("1980-01-08", "1991-12-23")),
}

_DF: pd.DataFrame | None = None


def load() -> pd.DataFrame:
    global _DF
    if _DF is None:
        _DF = pd.read_parquet(DATA / "hourly.parquet")
    return _DF


def hour_index(df: pd.DataFrame, ts) -> np.ndarray:
    t0 = df.index[0]
    return ((pd.DatetimeIndex(np.atleast_1d(pd.to_datetime(ts, utc=True))) - t0) / pd.Timedelta(hours=1)).astype(int).values


def ema(x: np.ndarray, tau: float) -> np.ndarray:
    """Exponential memory with e-folding tau hours (NaN-tolerant: holds through gaps)."""
    a = 1 - np.exp(-1 / tau)
    out = np.empty_like(x, dtype=np.float64)
    s = np.nan
    for i, v in enumerate(x):
        if np.isnan(v):
            out[i] = s
            continue
        s = v if np.isnan(s) else s + a * (v - s)
        out[i] = s
    return out


def rolling_mean(x: np.ndarray, n: int, min_frac: float = 0.5) -> np.ndarray:
    """Trailing mean over n hours ending at i (inclusive), NaN-aware."""
    v = np.nan_to_num(x)
    c = (~np.isnan(x)).astype(float)
    cs, cc = np.concatenate([[0], np.cumsum(v)]), np.concatenate([[0], np.cumsum(c)])
    s = cs[n:] - cs[:-n]
    k = cc[n:] - cc[:-n]
    out = np.full(len(x), np.nan)
    m = np.where(k >= max(1, min_frac * n), s / np.maximum(k, 1), np.nan)
    out[n - 1:] = m
    return out


def met_frame(df: pd.DataFrame, source: str = "era5") -> dict[str, np.ndarray]:
    """Per point: pressure anomaly, u, v and quadratic stress |U|u, |U|v (ERA5)."""
    out = {}
    for name in ERA5_POINTS:
        if f"{name}_p" not in df:
            continue
        p, u, v = (df[f"{name}_{k}"].to_numpy(np.float64) for k in "puv")
        s = np.hypot(u, v)
        out[f"{name}_p"] = p - 1013.25
        out[f"{name}_u"], out[f"{name}_v"] = u, v
        out[f"{name}_tx"], out[f"{name}_ty"] = s * u, s * v
    return out


NWP_SOURCES = ("gfs", "ecmwf", "aifs")  # archived forecast forcings (2024+)


def gfs_forcing(df: pd.DataFrame, name: str, var: str, issue_idx: np.ndarray, src: str = "gfs") -> np.ndarray:
    """[n_issue, H] forecast (src = gfs, ecmwf or aifs) of var at point `name` for valid times t+1..t+H
    as issued ~lead days before; day bin k = ceil(lead/24) (k=1 for leads 1-24, ..., 7 for 145-168)."""
    out = np.full((len(issue_idx), H), np.nan)
    for j, L in enumerate(LEADS):
        k = int(np.ceil(L / 24))
        col = f"{src}_{name}_{var}_d{k}"
        if col in df:
            out[:, j] = df[col].to_numpy(np.float64)[issue_idx + L]
    return out


def target_series(df: pd.DataFrame) -> np.ndarray:
    return df[f"res_{TARGET}"].to_numpy(np.float64)


def issue_times(df: pd.DataFrame, start: str, end: str, step: int = 6, require_obs: bool = True) -> np.ndarray:
    """Issue hours (indices) at 00/06/12/18 UTC (step 6) with a valid residual in the last 3 h."""
    i0, i1 = hour_index(df, [start, end])
    idx = np.arange(i0, i1 + 1)
    hours = df.index.hour.values[idx]
    idx = idx[hours % step == 0] if step > 1 else idx
    if require_obs:
        r = target_series(df)
        ok = (~np.isnan(r[idx])) & (~np.isnan(r[idx - 1]) | ~np.isnan(r[idx - 2]))
        idx = idx[ok]
    return idx


def targets(df: pd.DataFrame, issue_idx: np.ndarray) -> np.ndarray:
    r = target_series(df)
    return r[issue_idx[:, None] + LEADS[None, :]]


def gaussian_quantiles(mean: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    from scipy.stats import norm
    z = norm.ppf(QUANTILES)
    return mean[..., None] + sigma[..., None] * z


def save_forecast(model: str, fold: str, forcing: str, issue_idx: np.ndarray, q: np.ndarray,
                  members: np.ndarray | None = None) -> None:
    """q: [n_issue, H, len(QUANTILES)] residual quantiles; members: [n_members, n_issue, H]."""
    d = DATA / "forecasts"
    d.mkdir(exist_ok=True)
    q = np.sort(q, axis=-1).astype(np.float32)
    kw = {"members": members.astype(np.float32)} if members is not None else {}
    np.savez(d / f"{model}__{fold}__{forcing}.npz", issue=issue_idx, q=q, quantiles=QUANTILES, **kw)


def load_forecast(model: str, fold: str, forcing: str):
    return np.load(DATA / "forecasts" / f"{model}__{fold}__{forcing}.npz")
