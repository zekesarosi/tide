"""Post-hoc interval calibration on the validation block.

For a model with validation forecasts (forcing "perfect_val"), find per lead the
factor s_h that scales every quantile's distance from the median so the 80 %
interval covers 80 % of validation outcomes (then smooth s_h over leads), and
save "<model>_cal" for the test sets. The median is unchanged, so point
errors are identical; only coverage and CRPS move.

    python scripts/calibrate.py deep gbm ...
"""
from __future__ import annotations

import sys

import numpy as np

from common import DATA
from features import NWP_SOURCES, FOLDS, QUANTILES, load, load_forecast, save_forecast, targets

MID = len(QUANTILES) // 2
I10, I90 = list(QUANTILES).index(0.1), list(QUANTILES).index(0.9)


def fit_scale(q, y):
    med = q[..., MID]
    lo, hi = med - q[..., I10], q[..., I90] - med
    s = np.ones(q.shape[1])
    for j in range(q.shape[1]):
        m = ~np.isnan(y[:, j])
        a, b = 0.2, 5.0
        for _ in range(40):
            c = 0.5 * (a + b)
            cov = np.mean((y[m, j] >= med[m, j] - c * lo[m, j]) & (y[m, j] <= med[m, j] + c * hi[m, j]))
            a, b = (c, b) if cov < 0.8 else (a, c)
        s[j] = 0.5 * (a + b)
    k = np.ones(9) / 9
    return np.convolve(np.pad(s, 4, mode="edge"), k, mode="valid")


def main():
    df = load()
    for model in sys.argv[1:]:
        for fold in FOLDS:
            f = DATA / "forecasts" / f"{model}__{fold}__perfect_val.npz"
            if not f.exists():
                continue
            z = np.load(f)
            s = fit_scale(z["q"].astype(np.float64), targets(df, z["issue"]))
            print(model, fold, "scale at 1/24/72/168 h:", np.round(s[[0, 23, 71, 167]], 2))
            for forcing in ("perfect", *NWP_SOURCES):
                g = DATA / "forecasts" / f"{model}__{fold}__{forcing}.npz"
                if not g.exists():
                    continue
                t = np.load(g)
                q = t["q"].astype(np.float64)
                med = q[..., MID:MID + 1]
                qc = med + (q - med) * s[None, :, None]
                save_forecast(f"{model}_cal", fold, forcing, t["issue"], qc, t["members"] if "members" in t else None)


if __name__ == "__main__":
    main()
