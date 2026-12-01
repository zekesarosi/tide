"""Python port of the app's surge model (TideKit/Sources/TideKit/Surge/SurgeModel.swift).

At every issue time it does what the app does on each refresh:
1. ridge-regress the last 30 days of hourly residuals on pressure@3h, |U|u and
   |U|v at 3 h and 18 h memories, tide level and tide rate (lambda by blocked CV);
2. learn AR persistence (phi, anchor window) of the regression error over 6-48 h;
3. hindcast on the last 30 % to pick a model-vs-naive-persistence blend weight;
4. forecast with weather skill shrinkage past 48 h and the app's sigma recipe.

Differences from the app, recorded on purpose: forcing is ERA5 (or archived
GFS) at a point just outside the Golden Gate instead of Open-Meteo's
best-match forecast at the gauge; filter states run continuously instead of
from 33 days back (the 48 h warm-up makes these nearly identical); the NWS
blend is evaluated separately (STOFS baseline).
"""
from __future__ import annotations

import multiprocessing as mp

import numpy as np

from features import H, LEADS

FEATS = [("p", 3), ("tx", 3), ("ty", 3), ("tx", 18), ("ty", 18), ("tide", 0), ("rate", 0)]
MET = 5  # first five features are meteorological
LAMBDAS = [0.001, 0.01, 0.05, 0.2, 1.0]
PHIS = np.array([0, 0.7, 0.85, 0.9, 0.94, 0.97, 0.98, 0.99, 0.995, 0.998, 1.0])
WINDOWS = [1, 3, 6, 13, 25]
EVAL_LEADS = [1, 3, 6, 12, 24, 48, 72, 96, 120]
TRAIN_H = 720


def ridge(X, y, lam):
    """Standardised ridge, unpenalised intercept (column 0), back-transformed."""
    mu = X[:, 1:].mean(0)
    sd = X[:, 1:].std(0)
    sd[sd < 1e-9] = 1
    Z = np.column_stack([np.ones(len(X)), (X[:, 1:] - mu) / sd])
    A = Z.T @ Z
    A[1:, 1:] += lam * len(X) * np.eye(Z.shape[1] - 1)
    try:
        w = np.linalg.solve(A, Z.T @ y)
    except np.linalg.LinAlgError:
        return None
    beta = np.empty_like(w)
    beta[1:] = w[1:] / sd
    beta[0] = w[0] - np.sum(w[1:] * mu / sd)
    return beta


def choose_lambda(X, y, folds=4):
    n = len(X)
    best, best_mse = LAMBDAS[1], np.inf
    for lam in LAMBDAS:
        sse, cnt = 0.0, 0
        for f in range(folds):
            lo, hi = f * n // folds, (f + 1) * n // folds
            keep = np.r_[0:max(lo - 24, 0), min(hi + 24, n):n]
            if len(keep) <= 48:
                continue
            b = ridge(X[keep], y[keep], lam)
            if b is None:
                continue
            e = y[lo:hi] - X[lo:hi] @ b
            sse += e @ e
            cnt += hi - lo
        mse = sse / cnt if cnt else np.inf
        if mse < best_mse:
            best, best_mse = lam, mse
    return best


def anchor_means(e, w):
    """Mean of e over [i-w+1, i] where at least max(1, w//2) values exist, per grid hour."""
    v = np.nan_to_num(e)
    c = (~np.isnan(e)).astype(float)
    cs, cc = np.concatenate([np.zeros(w), np.cumsum(v)]), np.concatenate([np.zeros(w), np.cumsum(c)])
    s = cs[w:] - cs[:-w]
    k = cc[w:] - cc[:-w]
    return np.where(k >= max(1, w // 2), s / np.maximum(k, 1), np.nan)


def learn_persistence(e, step=3, start=25):
    """e: errors on the hourly grid (NaN where missing). Returns phi, window, lead RMS dict."""
    n = len(e)
    anchors = np.arange(start, n, step)
    scoring = [6, 12, 24, 48]

    def score(phi, w, leads):
        e0 = anchor_means(e, w)[anchors]
        out = {}
        for L in leads:
            j = anchors + L
            ok = (j < n) & ~np.isnan(e0)
            jj = j[ok]
            tgt = e[jj]
            m = ~np.isnan(tgt)
            err = tgt[m] - e0[ok][m] * phi ** L
            out[L] = (err @ err, m.sum())
        return out

    best = (0.9, 3, np.inf)
    for phi in PHIS:
        for w in WINDOWS:
            s = score(phi, w, scoring)
            if any(s[L][1] == 0 for L in scoring):
                continue
            mse = np.mean([s[L][0] / s[L][1] for L in scoring])
            if mse < best[2]:
                best = (phi, w, mse)
    phi, w, _ = best
    s = score(phi, w, EVAL_LEADS)
    lead = [(L, np.sqrt(s[L][0] / s[L][1])) for L in EVAL_LEADS if s[L][1] >= 5]
    for i in range(1, len(lead)):
        if lead[i][1] < lead[i - 1][1]:
            lead[i] = (lead[i][0], lead[i - 1][1])
    if not lead:
        lead = [(1, float(np.sqrt(np.nanmean(e ** 2))))]
    return phi, w, lead


def hindcast(X, y, ok, lam):
    """Out-of-sample blend weight on the last 30 % (grid arrays; ok = rows with data)."""
    rows = np.flatnonzero(ok)
    split_row = rows[len(rows) * 7 // 10] if len(rows) else 0
    tr = rows[rows < split_row]
    if len(tr) <= 96 or len(rows) - len(tr) <= 60:
        return None
    beta = ridge(X[tr], y[tr], lam)
    if beta is None:
        return None
    e = np.where(ok, y - X @ beta, np.nan)
    phi, w, _ = learn_persistence(np.where(np.arange(len(e)) < split_row, e, np.nan)[:split_row])
    e0 = anchor_means(e, w)
    r0 = anchor_means(np.where(ok, y, np.nan), w)
    n = len(e)
    me, pe = {}, {}
    for L in (12, 24, 48):
        a = np.arange(split_row, n, 3)
        j = a + L
        m = (j < n)
        a, j = a[m], j[m]
        m = ~np.isnan(e0[a]) & ok[j]
        a, j = a[m], j[m]
        me[L] = y[j] - (X[j] @ beta + e0[a] * phi ** L)
        pe[L] = y[j] - r0[a]
    if len(me[24]) < 6:
        return None
    best_w, best_sse = 1.0, np.inf
    for wt in np.arange(0, 1.0001, 0.1):
        sse = sum(np.sum((wt * me[L] + (1 - wt) * pe[L]) ** 2) for L in me)
        if sse < best_sse - 1e-12:
            best_w, best_sse = wt, sse
    rms = lambda x: float(np.sqrt(np.mean(x ** 2)))
    return {"model24": rms(me[24]), "blended24": rms(best_w * me[24] + (1 - best_w) * pe[24]), "weight": best_w}


def weather_skill(lead):
    return np.exp(-np.maximum(0, lead - 48.0) / 120.0)


def error_sigma(lead_errors, k):
    L = np.array([a for a, _ in lead_errors], float)
    r = np.array([b for _, b in lead_errors], float)
    return np.interp(k, L, r)  # flat beyond the ends, as in the app


def fit_and_forecast(X_past, y_past, X_future):
    """X_past [720, 8] (col 0 = 1), y_past [720] (NaN = missing), X_future [H, 8].
    Returns mean [H], sigma [H], diagnostics dict."""
    ok = ~np.isnan(y_past) & ~np.isnan(X_past).any(1)
    if ok.sum() < 120:
        return None
    X, y = X_past[ok], y_past[ok]
    lam = choose_lambda(X, y)
    beta = ridge(X, y, lam)
    if beta is None:
        return None
    Xg = np.nan_to_num(X_past)
    yg = np.where(ok, y_past, 0.0)
    e = np.where(ok, yg - Xg @ beta, np.nan)
    phi, window, lead_err = learn_persistence(e)
    met_part = X[:, 1:1 + MET] @ beta[1:1 + MET]
    signal_sigma = float(np.std(met_part, ddof=1))
    hc = hindcast(Xg, yg, ok, lam)
    weight = hc["weight"] if hc else 1.0
    if hc and weight < 1:
        ratio = min(1.0, hc["blended24"] / hc["model24"]) if hc["model24"] > 0 else 1.0
        lead_err = [(L, r * ratio if L >= 6 else r) for L, r in lead_err]

    # Forecast (anchor at the issue hour = last row of the past window).
    total_past = Xg @ beta
    recent = np.arange(TRAIN_H - window, TRAIN_H)
    recent = recent[ok[recent]]
    if len(recent):
        e0 = float(np.mean(y_past[recent] - total_past[recent]))
        r_recent = float(np.mean(y_past[recent]))
        anchor = recent[-1]
        wt = weight
    else:
        e0, r_recent, anchor, wt = 0.0, 0.0, TRAIN_H - 1, 1.0
    pressure = X_future[:, 1] * beta[1]
    wind = X_future[:, 2:6] @ beta[2:6]
    tide = X_future[:, 6:8] @ beta[6:8]
    offset = beta[0]
    total_future = offset + pressure + wind + tide
    k = (TRAIN_H - 1 - anchor) + LEADS.astype(float)
    persistence = wt * e0 * phi ** k + (1 - wt) * (r_recent - total_future)
    skill = weather_skill(LEADS.astype(float))
    weather = pressure + wind
    model_sigma = error_sigma(lead_err, k) if len(recent) else np.full(H, lead_err[-1][1])
    forcing_sigma = signal_sigma * np.minimum(LEADS / 120.0, 1)
    distrusted = (1 - skill) * np.abs(weather)
    sigma = np.maximum(np.sqrt(model_sigma ** 2 + forcing_sigma ** 2 + distrusted ** 2), 0.02)
    mean = offset + tide + skill * weather + persistence
    diag = {"lambda": lam, "phi": phi, "window": window, "weight": weight, "ib": beta[1] * 100}
    return mean, sigma, diag


# ---------------------------------------------------------------------------------
# Batch driver


def build_raw(df):
    """Hourly raw features (ERA5 at the GG point + NOAA tide) and their filtered versions."""
    from features import ema, met_frame
    m = met_frame(df)
    tide = df["tide_9414290"].to_numpy(np.float64)
    rate = np.gradient(tide)
    raw = {"p": m["gg_p"], "tx": m["gg_tx"], "ty": m["gg_ty"]}
    cols = [np.ones(len(df))]
    for kind, tau in FEATS:
        if kind == "tide":
            cols.append(tide)
        elif kind == "rate":
            cols.append(rate)
        else:
            cols.append(ema(raw[kind], tau))
    return np.column_stack(cols), raw


def future_features_gfs(df, X_all, issue_idx, src="gfs"):
    """Replace the meteorological future columns by forecast-forced filters (src = gfs, ecmwf, aifs),
    continued from each issue's state."""
    from features import gfs_forcing
    gp = gfs_forcing(df, "gg", "p", issue_idx, src) - 1013.25
    gu = gfs_forcing(df, "gg", "u", issue_idx, src)
    gv = gfs_forcing(df, "gg", "v", issue_idx, src)
    s = np.hypot(gu, gv)
    raw = {"p": gp, "tx": s * gu, "ty": s * gv}
    Xf = X_all[issue_idx[:, None] + LEADS[None, :]].copy()  # [n, H, 8]
    for c, (kind, tau) in enumerate(FEATS[:MET], start=1):
        state = X_all[issue_idx, c].copy()
        a = 1 - np.exp(-1 / tau)
        for j in range(H):
            v = raw[kind][:, j]
            state = np.where(np.isnan(v), state, state + a * (v - state))
            Xf[:, j, c] = state
    ok = ~np.isnan(gp).any(1) & ~np.isnan(gu).any(1)
    return Xf, ok


_G = {}


def _work(args):
    i, Xf = args
    X_all, y = _G["X"], _G["y"]
    Xp = X_all[i - TRAIN_H + 1:i + 1]
    yp = y[i - TRAIN_H + 1:i + 1]
    r = fit_and_forecast(Xp, yp, Xf)
    if r is None:
        return np.full(H, np.nan), np.full(H, np.nan), None
    return r


def run(df, issue_idx, forcing="perfect", procs=12):
    from features import target_series
    X_all, _ = build_raw(df)
    y = target_series(df)
    if forcing != "perfect":
        Xf_all, ok = future_features_gfs(df, X_all, issue_idx, forcing)
    else:
        Xf_all = X_all[issue_idx[:, None] + LEADS[None, :]]
        ok = np.ones(len(issue_idx), bool)
    _G["X"], _G["y"] = X_all, y
    with mp.get_context("fork").Pool(procs) as pool:
        res = pool.map(_work, [(i, Xf_all[k]) for k, i in enumerate(issue_idx)], chunksize=64)
    mean = np.array([r[0] for r in res])
    sigma = np.array([r[1] for r in res])
    diags = [r[2] for r in res]
    mean[~ok] = np.nan
    return mean, sigma, diags
