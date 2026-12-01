"""Tabular direct multi-horizon models on engineered features.

* gbm   : LightGBM, one model per quantile with lead as a feature (rows are
          (issue, lead) pairs), target y(t+h) - r3(t).
* ridge : per-lead ridge regression on the same features (168 coefficient
          vectors; the "distillable" model), Gaussian intervals from validation RMSE.

    python scripts/tabular.py [fold] [--aug]
"""
from __future__ import annotations

import os
import sys
import time

import numpy as np

from common import MODELS
from features import NWP_SOURCES, FOLDS, H, LEADS, QUANTILES, ema, gaussian_quantiles, issue_times, load, rolling_mean, save_forecast, target_series
from ml_data import (MET_CH, POINTS, STATIONS, apply_error, error_library, future_met, gfs_issue_times, met_matrix,
                     slow_channels, station_residuals, tide_channels)

SOUTH = ["9410660", "9412110", "9413450"]  # LA, Port San Luis, Monterey: coastal-trapped waves travel north
GG = {v: MET_CH.index(f"gg_{v}") for v in ("p", "u", "v", "tx", "ty")}


class Context:
    def __init__(self, df):
        self.df = df
        self.r = target_series(df)
        self.R = station_residuals(df)
        self.r3 = rolling_mean(self.r, 3, 0.3)
        self.lp = np.column_stack([rolling_mean(self.R[:, k], 25, 0.5) for k in range(len(STATIONS))])
        self.R3 = np.column_stack([rolling_mean(self.R[:, k], 3, 0.3) for k in range(len(STATIONS))])
        self.met = met_matrix(df)
        self.tide = tide_channels(df)
        self.slow = slow_channels(df)
        self.ema = {}
        for v, tau in (("p", 3), ("tx", 3), ("ty", 3), ("tx", 18), ("ty", 18)):
            self.ema[(v, tau)] = ema(self.met[:, GG[v]], tau)
        self.names = None

    def future_ema(self, idx, fut, v, tau):
        a = 1 - np.exp(-1 / tau)
        state = self.ema[(v, tau)][idx].copy()
        out = np.empty((len(idx), H))
        x = fut[:, :, GG[v]]
        for j in range(H):
            state = np.where(np.isnan(x[:, j]), state, state + a * (x[:, j] - state))
            out[:, j] = state
        return out

    def rows(self, idx, fut, lead_sel=None):
        """Feature matrix for (issue, lead) pairs. lead_sel: [n, m] lead indices (0-based) or None for all."""
        n = len(idx)
        if lead_sel is None:
            lead_sel = np.broadcast_to(np.arange(H), (n, H))
        m = lead_sel.shape[1]
        ii = np.repeat(np.arange(n), m)
        jj = lead_sel.reshape(-1)
        t = idx[ii]
        tv = t + jj + 1
        cols, names = [], []

        def add(name, arr):
            names.append(name)
            cols.append(np.asarray(arr, np.float32))

        add("lead", jj + 1)
        r, r3 = self.r, self.r3
        add("r_now", r[t]); add("r3", r3[t])
        for k in ("r7", "r30", "r90"):
            add(k, self.slow[k][t])
        add("d6", r3[t] - r3[t - 6]); add("d24", r3[t] - r3[t - 24])
        # Periodic memory: the residual at the same hour of day, and at the same phase of the
        # M2 tide (12.42 h), in the most recent past cycles. Captures sea-breeze / radiational
        # (S1) signals and errors in the tide table's diurnal and semidiurnal phases.
        L = jj + 1
        for name, P in (("day", 24.0), ("m2", 12.4206)):
            k1 = np.ceil(L / P)
            vals = []
            for extra in range(3):
                lag = np.rint((k1 + extra) * P).astype(int)
                vals.append(r[t + L - lag] - r3[t])
            add(f"same_{name}", vals[0])
            add(f"same_{name}_mean3", np.nanmean(np.column_stack(vals), 1))
        sf = STATIONS.index("9414290")
        add("sf_lp", self.lp[t, sf]); add("sf_lp_m24", self.lp[t - 24, sf])
        for k, code in enumerate(STATIONS):
            if code == "9414290":
                continue
            add(f"lp_{code}", self.lp[t, k]); add(f"r3_{code}", self.R3[t, k])
        for code in SOUTH:
            k = STATIONS.index(code)
            add(f"lp_{code}_m24", self.lp[t - 24, k])
        for (v, tau), arr in self.ema.items():
            add(f"now_{v}{tau}", arr[t])
        for (v, tau) in self.ema:
            fe = self.future_ema(idx, fut, v, tau)
            add(f"fut_{v}{tau}", fe[ii, jj])
        for pt in POINTS:
            add(f"fut_{pt}_p", fut[ii, jj, MET_CH.index(f"{pt}_p")])
        for pt in ("gg", "offshore_n", "offshore_s", "north"):
            add(f"fut_{pt}_u", fut[ii, jj, MET_CH.index(f"{pt}_u")])
            add(f"fut_{pt}_v", fut[ii, jj, MET_CH.index(f"{pt}_v")])
        add("dp_gg", fut[ii, jj, GG["p"]] - self.met[t, GG["p"]])
        # Mean forcing over (t, t+h]: integrated set-up.
        for v in ("p", "tx", "ty"):
            c = np.cumsum(np.nan_to_num(fut[:, :, GG[v]]), axis=1) / np.arange(1, H + 1)
            add(f"cum_{v}", c[ii, jj])
        add("tide_f", self.tide[tv, 0]); add("rate_f", self.tide[tv, 1]); add("amp_f", self.tide[tv, 2])
        add("tide_now", self.tide[t, 0])
        add("logq", self.slow["logq"][t]); add("dlogq7", self.slow["dlogq7"][t]); add("oni", self.slow["oni"][t])
        add("doy_s", self.slow["doy_s"][tv]); add("doy_c", self.slow["doy_c"][tv])
        self.names = names
        return np.column_stack(cols), r[tv] - r3[t], ii, jj


THREADS = int(os.environ.get("TIDE_THREADS", 14))  # LightGBM threads; lower it on a shared machine


def train_issue_sample(df, fold, step=3):
    return issue_times(df, *fold.train, step=step)


def fit_gbm(ctx, fold, aug, lib, seed=0):
    import lightgbm as lgb  # here, so the feature code (Context) imports without LightGBM

    rng = np.random.default_rng(seed)
    tr = train_issue_sample(ctx.df, fold, 3)
    va = issue_times(ctx.df, *fold.val, step=12)
    sel_tr = np.sort(rng.choice(H, size=(len(tr), 24), replace=True), axis=1)
    sel_va = np.sort(rng.choice(H, size=(len(va), 24), replace=True), axis=1)
    fut_tr = future_met(ctx.df, ctx.met, tr)
    fut_va = future_met(ctx.df, ctx.met, va)
    if aug:
        fut_tr = apply_error(fut_tr, lib[rng.integers(len(lib), size=len(tr))], rng.uniform(0.5, 1.5, (len(tr), 1)))
        fut_va = apply_error(fut_va, lib[rng.integers(len(lib), size=len(va))], 1.0)
    Xtr, ytr, _, _ = ctx.rows(tr, fut_tr, sel_tr)
    Xva, yva, _, _ = ctx.rows(va, fut_va, sel_va)
    mtr, mva = ~np.isnan(ytr), ~np.isnan(yva)
    dtr = lgb.Dataset(Xtr[mtr], ytr[mtr], feature_name=ctx.names, free_raw_data=False, params={"max_bin": 127})
    dva = lgb.Dataset(Xva[mva], yva[mva], reference=dtr)
    models = {}
    for q in QUANTILES:
        t0 = time.time()
        params = {"objective": "quantile", "alpha": float(q), "learning_rate": 0.05, "num_leaves": 63,
                  "min_data_in_leaf": 300, "feature_fraction": 0.7, "bagging_fraction": 0.7, "bagging_freq": 1,
                  "lambda_l2": 1.0, "num_threads": THREADS, "verbose": -1, "seed": seed}
        b = lgb.train(params, dtr, num_boost_round=1500, valid_sets=[dva],
                      callbacks=[lgb.early_stopping(50, verbose=False)])
        models[float(q)] = b
        print(f"  q={q:.3f} rounds={b.best_iteration} {time.time() - t0:.0f}s", flush=True)
    return models


def predict_gbm(ctx, models, idx, fut, chunk=1500):
    out = np.empty((len(idx), H, len(QUANTILES)), np.float32)
    for s in range(0, len(idx), chunk):
        sl = slice(s, s + chunk)
        X, _, ii, jj = ctx.rows(idx[sl], fut[sl])
        r3 = ctx.r3[idx[sl]][ii]
        for k, q in enumerate(QUANTILES):
            out[sl][ii, jj, k] = models[float(q)].predict(X, num_threads=THREADS) + r3
    return out


def fit_ridge(ctx, fold, aug, lib, seed=0, chunk=4000):
    """Per-lead ridge via normal equations accumulated over issue chunks (rows don't fit in memory)."""
    rng = np.random.default_rng(seed)
    tr = train_issue_sample(ctx.df, fold, 3)
    G = b = mu = sd = None
    for s in range(0, len(tr), chunk):
        idx = tr[s:s + chunk]
        fut = future_met(ctx.df, ctx.met, idx)
        if aug:
            fut = apply_error(fut, lib[rng.integers(len(lib), size=len(idx))], rng.uniform(0.5, 1.5, (len(idx), 1)))
        X, y, ii, jj = ctx.rows(idx, fut)
        X = X.astype(np.float64)
        if mu is None:
            mu = np.nanmean(X, 0)
            sd = np.nanstd(X, 0)
            sd[sd < 1e-9] = 1
            F = X.shape[1] + 1
            G = np.zeros((H, F, F))
            b = np.zeros((H, F))
        A = np.column_stack([np.ones(len(X)), np.nan_to_num((X - mu) / sd)]).reshape(len(idx), H, -1)
        Y = y.reshape(len(idx), H)
        for j in range(H):
            m = ~np.isnan(Y[:, j])
            Aj = A[m, j]
            G[j] += Aj.T @ Aj
            b[j] += Aj.T @ Y[m, j]
    coefs = np.zeros_like(b)
    for j in range(H):
        Gj = G[j].copy()
        Gj[1:, 1:] += np.eye(G.shape[1] - 1) * G[j][0, 0] * 1e-3
        coefs[j] = np.linalg.solve(Gj, b[j])
    return {"mu": mu, "sd": sd, "coef": coefs, "names": ctx.names}


def predict_ridge(ctx, model, idx, fut, chunk=4000):
    out = np.empty((len(idx), H))
    for s in range(0, len(idx), chunk):
        sl = slice(s, s + chunk)
        X, _, ii, jj = ctx.rows(idx[sl], fut[sl])
        Z = np.nan_to_num((X.astype(np.float64) - model["mu"]) / model["sd"])
        pred = model["coef"][jj, 0] + np.einsum("ij,ij->i", Z, model["coef"][jj, 1:])
        out[sl][ii, jj] = pred + ctx.r3[idx[sl]][ii]
    return out


def main():
    import pickle

    from features import targets
    fold = FOLDS[sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "main"]
    aug = "--aug" in sys.argv
    tag = "_aug" if aug else ""
    df = load()
    ctx = Context(df)
    lib = error_library(df, ctx.met) if aug else None
    if aug:
        print("error library", lib.shape, flush=True)
    va = issue_times(df, *fold.val)
    te = issue_times(df, *fold.test)
    sets = [("perfect", te, future_met(df, ctx.met, te)), ("perfect_val", va, future_met(df, ctx.met, va))]
    for src in NWP_SOURCES if fold.name == "main" else ():
        gi = gfs_issue_times(df, te, src)
        if len(gi):
            sets.append((src, gi, future_met(df, ctx.met, gi, src)))

    # Ridge.
    t0 = time.time()
    rm = fit_ridge(ctx, fold, aug, lib)
    pv = predict_ridge(ctx, rm, va, sets[1][2])
    sig = np.sqrt(np.nanmean((targets(df, va) - pv) ** 2, 0))
    for forcing, idx, fut in sets:
        p = predict_ridge(ctx, rm, idx, fut)
        save_forecast(f"ridge{tag}", fold.name, forcing, idx, gaussian_quantiles(p, np.broadcast_to(sig, p.shape)))
    with open(MODELS / f"ridge{tag}_{fold.name}.pkl", "wb") as f:
        pickle.dump({**rm, "sigma": sig}, f)
    print(f"ridge done {time.time() - t0:.0f}s", flush=True)

    # LightGBM.
    models = fit_gbm(ctx, fold, aug, lib)
    for forcing, idx, fut in sets:
        save_forecast(f"gbm{tag}", fold.name, forcing, idx, predict_gbm(ctx, models, idx, fut))
    for q, b in models.items():
        b.save_model(str(MODELS / f"gbm{tag}_{fold.name}_q{q:.3f}.txt"))
    imp = sorted(zip(models[0.5].feature_importance("gain"), ctx.names), reverse=True)
    tot = sum(g for g, _ in imp)
    print("top features:", ", ".join(f"{n} {g / tot:.1%}" for g, n in imp[:25]), flush=True)
    import json
    from common import RESULTS
    (RESULTS / f"gbm{tag}_{fold.name}_importance.json").write_text(json.dumps({n: g / tot for g, n in imp}, indent=0))


if __name__ == "__main__":
    main()
