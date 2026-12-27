"""Train SurgeFormer v3, half of the served forecast: deep.py's v2 with the inputs of former_np.raw_inputs
(relative to the last 90 days, the tide table's error removed from past and target), trained 1980-2024.
No held-out years are left to stop on, so the schedule is fixed and the last epoch is kept.

    python scripts/deep3.py SEED [--end 2024-12-20] [--epochs 5]     -> models/v3_s<SEED>.pt
"""
import argparse

import numpy as np
import torch

import deep
from common import MODELS
from deep import DEV, H, SCALE, Data, hour_index, issue_times, load, standardize, target_series, train_one
from features import Fold
from former_np import raw_inputs
from tide_refit import TideRefit, basis


class Data3(Data):
    def __init__(self, df, fold):
        super().__init__(df, fold)
        n = len(df)
        refit = TideRefit(target_series(df), df.index)
        x = raw_inputs(df, refit)
        rows = np.arange(*hour_index(df, list(fold.train)))
        t32 = lambda a: torch.tensor(np.asarray(a, np.float32), device=DEV)
        z = {}
        for k in ("gauges", "static"):
            mu, sd = standardize(x[k], rows)
            z[k] = np.nan_to_num((x[k] - mu) / sd)
        g = x["gauges"].shape[1]
        self.past[:, :g] = t32(z["gauges"])
        self.past[:, g:2 * g] = t32(np.isfinite(x["gauges"]))
        self.static, self.cs = t32(z["static"]), z["static"].shape[1]
        self.B = t32(np.concatenate([basis(np.arange(s, min(s + 50000, n))) for s in range(0, n, 50000)]))
        self.C, self.mo = t32(refit.coef[3]), torch.tensor(refit.month(np.arange(n)), device=DEV)
        self.base = t32(np.nan_to_num(x["base"]))
        self.r3, self.r = x["base"], self.r - refit.at(np.arange(n), 3)     # for the lead weights

    def batch(self, idx, fut_raw=None, aug=False, gen=None):
        p, f, st, _ = super().batch(idx, fut_raw, aug, gen)
        fi = idx[:, None] + torch.arange(1, H + 1, device=DEV)
        off = torch.einsum("ijk,ik->ij", self.B[fi], self.C[self.mo[idx]]) + self.base[idx][:, None]
        return p, f, st, (self.y[fi] - off) / SCALE


def fold_v3(end="2024-12-20"):
    return Fold("v3", ("1980-04-08", end), ("2015-01-01", "2019-12-23"), ("2025-01-01", "2026-11-21"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("seed", type=int)
    ap.add_argument("--end", default="2024-12-20")
    ap.add_argument("--epochs", type=int, default=5)
    a = ap.parse_args()
    df = load()
    fold = fold_v3(a.end)
    left = iter(range(99, 0, -1))
    deep.evaluate_loss = lambda *_: next(left)      # always "better": keeps the last epoch
    m = train_one(Data3(df, fold), issue_times(df, *fold.train, step=2), None, a.seed, a.epochs, False, v2=True)
    torch.save(m.state_dict(), MODELS / f"v3_s{a.seed}.pt")


if __name__ == "__main__":
    main()
