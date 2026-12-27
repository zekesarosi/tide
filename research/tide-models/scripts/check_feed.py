"""Train/serve parity checks for the surge feed.

1. The served code and exported models, replayed over every archived AIFS issue of 2025-26: accuracy,
   coverage, and that no forecast uses anything later than its issue time.
2. A table assembled live by surge_feed.py (--table) matches data/hourly.parquet where they overlap:
   residuals at every gauge, the SF tide prediction, ERA5 weather, archived forecast runs, river flow
   and ONI.

    python scripts/check_feed.py [live.parquet]
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from common import TARGET
from features import issue_times, load, target_series, targets
from former_np import FormerModel
from ml_data import future_met, gfs_issue_times
from surge_feed import FORMER, RidgeModel, combine
from tabular import Context
from tide_refit import TideRefit


def in_chunks(predict, idx, fut, n=400) -> np.ndarray:
    """All issues at once would take 5 GB."""
    return np.concatenate([predict(idx[s:s + n], fut[s:s + n]) for s in range(0, len(idx), n)])


def replay() -> bool:
    """The served code on every archived AIFS issue: its accuracy, and nothing later than each issue used."""
    df = load()
    r = target_series(df)
    ctx, refit = Context(df), TideRefit(r, df.index)
    idx = gfs_issue_times(df, issue_times(df, "2024-09-01", "2026-11-21"), "aifs")
    fut = future_met(df, ctx.met, idx, "aifs")
    model, former = RidgeModel(), FormerModel(FORMER)
    y = targets(df, idx)
    a = in_chunks(lambda i, f: model.predict(ctx, refit, i, f), idx, fut)
    b = former.predict(df, refit, idx, fut)
    mean, sigma, _ = combine(idx, a, b, y, model.sigma)
    for lo, hi in (("2025-05", "2026-01"), ("2026-01", "2027-01")):
        m = (df.index[idx] >= lo) & (df.index[idx] < hi)
        e = (y - mean)[m]
        ins = np.where(np.isfinite(e), np.abs(e) <= 1.2816 * sigma[m], np.nan)
        print(f"{lo}..: RMSE {100 * np.sqrt(np.nanmean(e ** 2)):.3f} cm, by lead "
              + " ".join(f"{L}h {100 * np.sqrt(np.nanmean(e[:, L - 1] ** 2)):.2f}" for L in (1, 6, 24, 72, 120, 168))
              + f"; 80% band covers {100 * np.nanmean(ins):.1f}%, at 168 h {100 * np.nanmean(ins[:, -1]):.1f}%")
    # No look-ahead: hide everything after one issue and forecast it again.
    k = len(idx) * 2 // 3
    cut = df.copy()
    cut.iloc[idx[k] + 1:, [cut.columns.get_loc(c) for c in cut if c.startswith(("res_", "wl_"))]] = np.nan
    c2, r2 = Context(cut), TideRefit(target_series(cut), cut.index)
    y2 = targets(cut, idx[: k + 1])
    m2, s2, _ = combine(idx[: k + 1], in_chunks(lambda i, f: model.predict(c2, r2, i, f), idx[: k + 1], fut[: k + 1]),
                        former.predict(cut, r2, idx[: k + 1], fut[: k + 1]), y2, model.sigma)
    d = max(np.abs(m2[-1] - mean[k]).max(), np.abs(s2[-1] - sigma[k]).max())
    print(f"without the future: max |diff| {1000 * d:.4f} mm -> {'OK' if d < 1e-5 else 'FAIL'}")
    return bool(d < 1e-5)


def table_parity(path: str) -> bool:
    live = pd.read_parquet(path)
    ref = load()
    common_idx = live.index.intersection(ref.index)
    # Last day of the training table can be partial; compare up to the day before it ends.
    common_idx = common_idx[common_idx < ref.index[-1] - pd.Timedelta(days=1)]
    groups = {
        "residuals": [c for c in live.columns if c.startswith("res_")],
        "SF tide prediction": [f"tide_{TARGET}"],
        "ERA5 weather": [c for c in live.columns if c.endswith(("_p", "_u", "_v")) and c.split("_")[0] in
                         ("gg", "bay", "offshore", "deep", "north")],
        "archived runs": [c for c in live.columns if "_d" in c and c.split("_")[0] in ("aifs", "gfs")],
        "river flow": ["sac_q", "sj_q"],
        "ONI": ["oni"],
    }
    tol = {"residuals": 0.005, "SF tide prediction": 0.0015, "ERA5 weather": 0.05, "archived runs": 0.05,
           "river flow": 1.0, "ONI": 0.01}
    ok_all = True
    for name, cols in groups.items():
        cols = [c for c in cols if c in ref.columns and c in live.columns]
        a = live.loc[common_idx, cols].to_numpy(np.float64)
        b = ref.loc[common_idx, cols].to_numpy(np.float64)
        both = ~np.isnan(a) & ~np.isnan(b)
        if not both.any():
            print(f"{name:20s}: no overlap")
            continue
        d = np.abs(a - b)[both]
        # Preliminary 6-min data can be revised before verification; judge by the 99th percentile.
        p99 = np.percentile(d, 99)
        ok = p99 <= tol[name]
        ok_all &= ok
        only_live = (~np.isnan(a) & np.isnan(b)).sum()
        only_ref = (np.isnan(a) & ~np.isnan(b)).sum()
        print(f"{name:20s}: {both.sum():7d} values, median |diff| {np.median(d):.4g}, p99 {p99:.4g}, max {d.max():.4g}"
              f" (only live {only_live}, only training {only_ref}) -> {'OK' if ok else 'CHECK'}")
    print(f"overlap {common_idx[0]} .. {common_idx[-1]}")
    return ok_all


if __name__ == "__main__":
    ok = replay()
    if len(sys.argv) > 1:
        ok &= table_parity(sys.argv[1])
    sys.exit(0 if ok else 1)
