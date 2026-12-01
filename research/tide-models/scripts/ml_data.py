"""Inputs shared by the machine-learning models.

Hourly channels
* residuals at every CO-OPS station (and an availability mask), SF tide level/rate,
  spring-neap amplitude;
* ERA5 met at every point: pressure anomaly, u, v, |U|u, |U|v.
Future forcing for an issue hour comes from ERA5 ("perfect"), from the archived
GFS runs ("gfs"), or ERA5 plus a randomly drawn real GFS-minus-ERA5 error
trajectory ("augmented", used in training to teach models how wrong forecasts are).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from common import COOPS_STATIONS, DATA, ERA5_POINTS, TARGET
from features import H, LEADS, ema, gfs_forcing, issue_times, met_frame, rolling_mean, target_series

STATIONS = list(COOPS_STATIONS)
POINTS = list(ERA5_POINTS)
MET_VARS = ["p", "u", "v", "tx", "ty"]
MET_CH = [f"{p}_{v}" for p in POINTS for v in MET_VARS]
# Window used to build the GFS-minus-ERA5 error library (SF gauge was down then,
# and it precedes the realistic-forcing test period).
ERR_LIB = ("2024-01-02", "2024-06-24")
GFS_TEST_START = "2024-07-01"


def station_residuals(df) -> np.ndarray:
    return np.column_stack([df[f"res_{c}"].to_numpy(np.float64) if f"res_{c}" in df else np.full(len(df), np.nan)
                            for c in STATIONS])


def met_matrix(df) -> np.ndarray:
    m = met_frame(df)
    nan = np.full(len(df), np.nan)
    return np.column_stack([m.get(c, nan) for c in MET_CH])


def tide_channels(df) -> np.ndarray:
    tide = df[f"tide_{TARGET}"].to_numpy(np.float64)
    rate = np.gradient(tide)
    amp = pd.Series(tide).rolling(25, center=True, min_periods=12).std().to_numpy()
    return np.column_stack([tide, rate, amp])


def slow_channels(df) -> dict[str, np.ndarray]:
    r = target_series(df)
    # Delta inflow; NaN (not zero) when either river is missing, then held forward.
    q = df["sac_q"].to_numpy(np.float64) + df["sj_q"].to_numpy(np.float64)
    logq = np.log(pd.Series(q).ffill().to_numpy())
    doy = df.index.dayofyear.values / 365.25 * 2 * np.pi
    return {
        "r30": rolling_mean(r, 720), "r7": rolling_mean(r, 168), "r90": rolling_mean(r, 2160),
        "logq": logq, "dlogq7": logq - np.roll(logq, 168),
        "oni": df["oni"].to_numpy(np.float64) if "oni" in df else np.zeros(len(df)),
        "doy_s": np.sin(doy), "doy_c": np.cos(doy),
    }


def _with_stress(p, u, v):
    s = np.hypot(u, v)
    return [p, u, v, s * u, s * v]


def future_met(df, met: np.ndarray, issue_idx: np.ndarray, source: str = "perfect") -> np.ndarray:
    """[n, H, len(MET_CH)] future forcing in raw units."""
    if source == "perfect":
        return met[issue_idx[:, None] + LEADS[None, :]]
    out = np.empty((len(issue_idx), H, len(MET_CH)))
    for k, pt in enumerate(POINTS):
        p = gfs_forcing(df, pt, "p", issue_idx, source) - 1013.25
        u = gfs_forcing(df, pt, "u", issue_idx, source)
        v = gfs_forcing(df, pt, "v", issue_idx, source)
        for j, arr in enumerate(_with_stress(p, u, v)):
            out[:, :, k * 5 + j] = arr
    return out


def error_library(df, met: np.ndarray) -> np.ndarray:
    """Real GFS-minus-ERA5 future forcing errors (p, u, v per point), [n, H, 3*points]."""
    idx = issue_times(df, *ERR_LIB, step=6, require_obs=False)
    g = future_met(df, met, idx, "gfs")
    e = future_met(df, met, idx, "perfect")
    sel = [k * 5 + j for k in range(len(POINTS)) for j in range(3)]
    err = (g - e)[:, :, sel]
    ok = ~np.isnan(err).any((1, 2))
    return err[ok]


def apply_error(fut: np.ndarray, err: np.ndarray, scale) -> np.ndarray:
    """Add p/u/v errors to future forcing [.., H, MET] and recompute stress channels."""
    out = fut.copy()
    for k in range(len(POINTS)):
        p = fut[..., k * 5] + scale * err[..., k * 3]
        u = fut[..., k * 5 + 1] + scale * err[..., k * 3 + 1]
        v = fut[..., k * 5 + 2] + scale * err[..., k * 3 + 2]
        s = np.hypot(u, v)
        out[..., k * 5], out[..., k * 5 + 1], out[..., k * 5 + 2] = p, u, v
        out[..., k * 5 + 3], out[..., k * 5 + 4] = s * u, s * v
    return out


def gfs_issue_times(df, idx: np.ndarray, src: str = "gfs") -> np.ndarray:
    """Issue hours in the realistic-forcing test period with complete future forcing from `src`."""
    idx = idx[df.index[idx] >= GFS_TEST_START]
    if f"{src}_gg_p_d1" not in df or len(idx) == 0:
        return idx[:0]
    ok = np.ones(len(idx), bool)
    for pt in POINTS:
        if f"{src}_{pt}_p_d1" not in df:
            return idx[:0]
        for var in ("p", "u", "v"):
            ok &= ~np.isnan(gfs_forcing(df, pt, var, idx, src)).any(1)
    return idx[ok]
