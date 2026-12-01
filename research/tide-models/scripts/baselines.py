"""Baseline forecasts of the SF residual for each fold's validation and test issue times.

* tide     : NOAA tide table only (residual forecast 0).
* persist  : tide + the mean residual of the last 3 h held constant.
* damped   : tide + 30-day mean residual + per-lead regression-damped current anomaly
             (coefficients fitted on the training block).
* app      : the app's 30-day ridge + learned AR persistence + blend (app_model.py),
             with its own sigma recipe.
Gaussian intervals for tide/persist/damped use per-lead RMSE on the validation block.

    python scripts/baselines.py [fold ...]
"""
from __future__ import annotations

import sys

import numpy as np

import app_model
from common import DATA
from features import NWP_SOURCES, FOLDS, H, LEADS, gaussian_quantiles, issue_times, load, rolling_mean, save_forecast, target_series, targets


def simple(df, fold):
    r = target_series(df)
    r3 = rolling_mean(r, 3, min_frac=0.3)
    r30 = rolling_mean(r, 720, min_frac=0.5)
    tr = issue_times(df, *fold.train)
    va = issue_times(df, *fold.val)
    te = issue_times(df, *fold.test)

    # Damped anomaly coefficients a_h, fitted on the training block.
    Ytr = targets(df, tr)
    dev = (r3 - r30)[tr]
    a = np.empty(H)
    for j in range(H):
        m = ~np.isnan(Ytr[:, j]) & ~np.isnan(dev) & ~np.isnan(r30[tr])
        y = Ytr[m, j] - r30[tr][m]
        x = dev[m]
        a[j] = (x @ y) / (x @ x)

    def means(idx):
        return {
            "tide": np.zeros((len(idx), H)),
            "persist": np.repeat(r3[idx][:, None], H, 1),
            "damped": r30[idx][:, None] + a[None, :] * (r3 - r30)[idx][:, None],
        }

    mv, mt = means(va), means(te)
    Yv = targets(df, va)
    for name in mv:
        sig = np.sqrt(np.nanmean((Yv - mv[name]) ** 2, axis=0))
        save_forecast(name, fold.name, "perfect", te, gaussian_quantiles(mt[name], np.broadcast_to(sig, mt[name].shape)))
        save_forecast(name, fold.name, "perfect_val", va, gaussian_quantiles(mv[name], np.broadcast_to(sig, mv[name].shape)))
    np.save(DATA / f"damped_a_{fold.name}.npy", a)
    print(fold.name, "simple baselines done", flush=True)
    return va, te


def app(df, fold, va, te):
    for forcing in ("perfect", *NWP_SOURCES):
        idx = te
        if forcing != "perfect":
            idx = te[df.index[te] >= "2024-01-02"]
            if len(idx) == 0 or f"{forcing}_gg_p_d1" not in df:
                continue
        mean, sigma, diags = app_model.run(df, idx, forcing)
        q = gaussian_quantiles(mean, sigma)
        save_forecast("app", fold.name, forcing, idx, q)
        w = np.array([d["weight"] for d in diags if d])
        ib = np.array([d["ib"] for d in diags if d])
        print(fold.name, forcing, f"app done: mean blend weight {w.mean():.2f}, IB {np.median(ib):.2f} cm/hPa", flush=True)
    mean, sigma, _ = app_model.run(df, va, "perfect")
    save_forecast("app", fold.name, "perfect_val", va, gaussian_quantiles(mean, sigma))


if __name__ == "__main__":
    df = load()
    for name in sys.argv[1:] or ["main", "early"]:
        fold = FOLDS[name]
        va, te = simple(df, fold)
        app(df, fold, va, te)
