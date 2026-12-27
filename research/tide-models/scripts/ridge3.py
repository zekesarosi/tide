"""Train the other half of the served forecast: tabular.py's ridge plus the tide-refit features, 1980-2024.

    python scripts/ridge3.py      -> models/ridge3.pkl   (standardisation from models/ridge_main.pkl)
"""
import pickle

import numpy as np

from common import MODELS
from features import H, issue_times, load, target_series
from ml_data import future_met
from tabular import Context
from tide_refit import TideRefit

EXTRA = ["tide1_f", "tide1_now", "tide3_f", "tide3_now"]


def design(ctx, refit, idx, fut, mu, sd):
    """[n, H, 1 + features] and the target relative to the last 3 h."""
    X, y, _, _ = ctx.rows(idx, fut)
    Z = np.nan_to_num((X.astype(np.float64) - mu) / sd).reshape(len(idx), H, len(mu))
    return np.concatenate([np.ones((len(idx), H, 1)), Z, refit.features(idx)], -1), y.reshape(len(idx), H)


def main(first=1980, last=2024, lam=1e-3):
    df = load()
    ctx, refit = Context(df), TideRefit(target_series(df), df.index)
    m = pickle.load(open(MODELS / "ridge_main.pkl", "rb"))
    F = len(m["mu"]) + 1 + len(EXTRA)
    G, b = np.zeros((H, F, F)), np.zeros((H, F))
    for yr in range(first, last + 1):
        idx = issue_times(df, f"{yr}-01-08", f"{yr}-12-23", 3)
        A, Y = design(ctx, refit, idx, future_met(df, ctx.met, idx), m["mu"], m["sd"])
        for j in range(H):
            ok = np.isfinite(Y[:, j])
            G[j] += A[ok, j].T @ A[ok, j]
            b[j] += A[ok, j].T @ Y[ok, j]
    d = np.arange(1, F)
    G[:, d, d] += G[:, :1, 0] * lam
    coef = np.linalg.solve(G, b[..., None])[..., 0]
    pickle.dump({"mu": m["mu"], "sd": m["sd"], "names": [*m["names"], *EXTRA], "coef": coef, "trained": [first, last]},
                open(MODELS / "ridge3.pkl", "wb"))


if __name__ == "__main__":
    main()
