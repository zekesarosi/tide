"""Stacked blend: per-lead convex weights over several models, fitted on the validation block.

The weights minimise validation MSE of the blended median (grid over the simplex
in steps of 0.05, then smoothed across leads). The blended quantiles are the
weighted average of the members' quantiles; run calibrate.py on the result to
fix the interval width.

    python scripts/blend.py NAME model1 model2 [model3] [--gfs-members m1 m2 m3]

With --gfs-members, the same weights are applied to those models' GFS-forced
forecasts (e.g. the forecast-error-trained variants), saved as NAME for forcing gfs.
"""
from __future__ import annotations

import itertools
import json
import sys

import numpy as np

from common import DATA, RESULTS
from features import NWP_SOURCES, FOLDS, H, QUANTILES, load, save_forecast, targets

MID = len(QUANTILES) // 2


def common_issues(zs):
    s = None
    for z in zs:
        ok = np.isfinite(z["q"]).all((1, 2))
        t = set(z["issue"][ok].tolist())
        s = t if s is None else s & t
    return np.array(sorted(s))


def take(z, issues):
    pos = {v: i for i, v in enumerate(z["issue"].tolist())}
    return z["q"][[pos[i] for i in issues]].astype(np.float64)


def simplex(k, step=0.05):
    n = int(round(1 / step))
    for c in itertools.product(range(n + 1), repeat=k - 1):
        if sum(c) <= n:
            yield np.array(list(c) + [n - sum(c)]) / n


def main():
    args = sys.argv[1:]
    gfs_members = None
    if "--gfs-members" in args:
        i = args.index("--gfs-members")
        gfs_members = args[i + 1:]
        args = args[:i]
    name, members = args[0], args[1:]
    df = load()
    out = {}
    for fold in FOLDS:
        files = [DATA / "forecasts" / f"{m}__{fold}__perfect_val.npz" for m in members]
        if not all(f.exists() for f in files):
            continue
        zs = [np.load(f) for f in files]
        iss = common_issues(zs)
        Y = targets(df, iss)
        Q = [take(z, iss) for z in zs]
        W = np.zeros((H, len(members)))
        grid = list(simplex(len(members)))
        for j in range(H):
            m = ~np.isnan(Y[:, j])
            best, bw = np.inf, None
            meds = np.stack([q[m, j, MID] for q in Q], 1)
            for w in grid:
                e = np.mean((Y[m, j] - meds @ w) ** 2)
                if e < best:
                    best, bw = e, w
            W[j] = bw
        k = np.ones(9) / 9
        W = np.stack([np.convolve(np.pad(W[:, c], 4, mode="edge"), k, mode="valid") for c in range(len(members))], 1)
        W /= W.sum(1, keepdims=True)
        out[fold] = {m: [round(float(x), 3) for x in W[[0, 5, 11, 23, 47, 71, 119, 167], c]] for c, m in enumerate(members)}
        print(name, fold, "weights at 1/6/12/24/48/72/120/168 h:", out[fold])
        for forcing, mem in (("perfect_val", members), ("perfect", members), *((s, gfs_members) for s in NWP_SOURCES)):
            if mem is None:
                continue
            fs = [DATA / "forecasts" / f"{m}__{fold}__{forcing}.npz" for m in mem]
            if not all(f.exists() for f in fs):
                continue
            zz = [np.load(f) for f in fs]
            ii = common_issues(zz)
            qb = sum(W[None, :, c, None] * take(z, ii) for c, z in enumerate(zz))
            save_forecast(name, fold, forcing, ii, qb)
    (RESULTS / f"blend_{name}_weights.json").write_text(json.dumps({"members": members, "gfs_members": gfs_members, "weights": out}, indent=1))


if __name__ == "__main__":
    main()
