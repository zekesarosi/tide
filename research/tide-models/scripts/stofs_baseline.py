"""NOAA operational guidance baseline: ESTOFS / STOFS-2D-Global surge + NOAA tide.

For an issue hour t we use the 00z cycle of that day, allowing 6 h for it to be
published, so only 06z and 12z issues have a full 168 h of guidance (the cycle
runs to +180 h). The surge-only water level (swl) is bias-corrected with the
mean (observed residual - swl) over the 12 h before t from the same cycle, which
puts the mean-sea-level anomaly (absent from the model) back in, as NWS does.
Intervals: Gaussian with the per-lead RMSE over the scored period itself
(in-sample, so its coverage is optimistic by construction).

Saved as forcing "official"; evaluate.py scores it against the other models
on the same 06z/12z issues.
"""
from __future__ import annotations

import glob

import numpy as np
import pandas as pd

from common import RAW, TARGET
from features import FOLDS, H, LEADS, gaussian_quantiles, hour_index, issue_times, load, save_forecast, target_series, targets


def main():
    df = load()
    r = target_series(df)
    t0 = df.index[0].timestamp()
    te = issue_times(df, *FOLDS["main"].test)
    hours = df.index.hour.values[te]
    te = te[(hours == 6) | (hours == 12)]
    cycles = {}
    for f in sorted(glob.glob(str(RAW / "stofs" / "swl_*.npz"))):
        z = np.load(f)
        codes = list(z["codes"])
        if TARGET not in codes:
            continue
        tt = z["time"]
        zeta = z["zeta"][codes.index(TARGET)]
        on_hour = np.abs((tt - t0) / 3600 - np.round((tt - t0) / 3600)) < 1e-3
        hi = np.round((tt[on_hour] - t0) / 3600).astype(int)
        day = pd.Timestamp(f.split("_")[-1][:8], tz="UTC")
        cycles[int(hour_index(df, day)[0])] = (hi, zeta[on_hour])
    mean = np.full((len(te), H), np.nan)
    for k, i in enumerate(te):
        c = i - (i % 24)  # same day's 00z
        if c not in cycles:
            continue
        hi, z = cycles[c]
        s = pd.Series(z, index=hi)
        s = s[~s.index.duplicated()]
        past = s.reindex(np.arange(i - 12, i + 1)).to_numpy()
        obs = r[i - 12:i + 1]
        m = ~np.isnan(past) & ~np.isnan(obs)
        if m.sum() < 6:
            continue
        bias = np.mean(obs[m] - past[m])
        fut = s.reindex(i + LEADS).to_numpy()
        mean[k] = fut + bias
    ok = ~np.isnan(mean).any(1)
    te, mean = te[ok], mean[ok]
    Y = targets(df, te)
    sig = np.sqrt(np.nanmean((Y - mean) ** 2, 0))
    save_forecast("stofs", "main", "official", te, gaussian_quantiles(mean, np.broadcast_to(sig, mean.shape)))
    print(f"stofs: {len(te)} issues from {df.index[te[0]]} to {df.index[te[-1]]}; RMSE 24h {sig[23] * 100:.1f} cm, 72h {sig[71] * 100:.1f} cm")


if __name__ == "__main__":
    main()
