"""Train/serve parity checks for the surge feed.

1. The exported model (feed/ridge_sf.json) through surge_feed.RidgeModel reproduces the research
   ridge forecasts (data/forecasts/ridge__main__aifs.npz) on the training table.
2. A table assembled live by surge_feed.py (--table) matches data/hourly.parquet where they overlap:
   residuals at every gauge, the SF tide prediction, ERA5 weather, archived forecast runs, river flow
   and ONI.

    python scripts/check_feed.py [live.parquet]
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from common import DATA, TARGET
from features import load
from ml_data import future_met
from surge_feed import RidgeModel
from tabular import Context


def model_parity() -> bool:
    df = load()
    ref = np.load(DATA / "forecasts" / "ridge__main__aifs.npz")
    idx = ref["issue"][:: max(1, len(ref["issue"]) // 200)]
    ctx = Context(df)
    model = RidgeModel()
    pred = model.predict(ctx, idx, future_met(df, ctx.met, idx, "aifs"))
    pos = {v: i for i, v in enumerate(ref["issue"].tolist())}
    med = ref["q"][[pos[i] for i in idx]][..., len(ref["quantiles"]) // 2].astype(np.float64)
    d = np.abs(pred - med)
    ok = np.nanmax(d) < 1e-4
    print(f"model parity on {len(idx)} test issues: max |diff| {np.nanmax(d) * 1000:.4f} mm -> {'OK' if ok else 'FAIL'}")
    return ok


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
    ok = model_parity()
    if len(sys.argv) > 1:
        ok &= table_parity(sys.argv[1])
    sys.exit(0 if ok else 1)
