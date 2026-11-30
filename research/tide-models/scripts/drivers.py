"""What drives the San Francisco non-tidal residual? Writes results/drivers.json.

1. Variance budget by band: >30 d (seasonal/interannual), 1-30 d (weather), sub-daily.
2. Interannual: trend, El Nino (ONI) regression.
3. Weather band: inverse barometer, local wind, and remote coastal signal from gauges to the south.
4. Lagged correlation with every other gauge (coastal-trapped waves travel poleward).
5. Delta outflow vs the residual at SF and Port Chicago.
6. Sub-daily band: how much is a fixed harmonic correction (errors in the tide table)?
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
from scipy import signal

from common import COOPS_STATIONS, RESULTS, TARGET
from features import load, rolling_mean
from ml_data import met_matrix, MET_CH


def lowpass(x, hours):
    """Centred running mean (NaN-aware, needs half the window)."""
    s = pd.Series(x)
    return s.rolling(hours, center=True, min_periods=hours // 2).mean().to_numpy()


def ols(X, y):
    m = ~np.isnan(X).any(1) & ~np.isnan(y)
    A = np.column_stack([np.ones(m.sum()), X[m]])
    b, *_ = np.linalg.lstsq(A, y[m], rcond=None)
    r2 = 1 - np.var(y[m] - A @ b) / np.var(y[m])
    return b, r2, m.sum()


def main():
    df = load()
    df = df["1980-01-01":]
    out = {}
    r = df[f"res_{TARGET}"].to_numpy(np.float64)
    lp30 = lowpass(r, 720)
    lp25 = lowpass(r, 25)
    weather = lp25 - lp30
    sub = r - lp25
    ok = ~np.isnan(r) & ~np.isnan(lp30) & ~np.isnan(lp25)
    tot = np.var(r[ok])
    out["variance_budget"] = {
        "total_std_cm": float(np.sqrt(tot) * 100),
        "slow_gt30d": {"std_cm": float(np.nanstd(lp30[ok]) * 100), "frac": float(np.var(lp30[ok]) / tot)},
        "weather_1_30d": {"std_cm": float(np.nanstd(weather[ok]) * 100), "frac": float(np.var(weather[ok]) / tot)},
        "subdaily": {"std_cm": float(np.nanstd(sub[ok]) * 100), "frac": float(np.var(sub[ok]) / tot)},
    }

    # Interannual: annual means, trend, ENSO.
    s = pd.Series(r, index=df.index)
    ann = s.groupby(s.index.year).mean()
    cov = s.groupby(s.index.year).count() / s.groupby(s.index.year).size()
    ann = ann[cov > 0.7]
    yrs = ann.index.values.astype(float)
    slope = np.polyfit(yrs, ann.values, 1)[0]
    out["trend_mm_per_yr"] = float(slope * 1000)
    mon = s.resample("MS").mean()
    clim = mon.groupby(mon.index.month).transform("mean")
    anom = mon - clim
    t = (mon.index.year + mon.index.month / 12).values
    detr = anom - np.polyval(np.polyfit(t[anom.notna()], anom.dropna(), 1), t)
    # Raw (unlagged) ONI by season-centre month, to find the physical lag.
    oni_raw = {}
    from common import RAW
    centre = {"DJF": 1, "JFM": 2, "FMA": 3, "MAM": 4, "AMJ": 5, "MJJ": 6, "JJA": 7, "JAS": 8, "ASO": 9, "SON": 10, "OND": 11, "NDJ": 12}
    for line in (RAW / "climate" / "oni.txt").read_text().splitlines()[1:]:
        p = line.split()
        if len(p) == 4 and p[0] in centre:
            oni_raw[pd.Timestamp(year=int(p[1]), month=centre[p[0]], day=1, tz="UTC")] = float(p[3])
    oni = pd.Series(oni_raw).reindex(mon.index)
    lags = {}
    for lag in range(-2, 7):
        o = oni.shift(lag)
        m = detr.notna() & o.notna()
        lags[lag] = float(np.corrcoef(detr[m], o[m])[0, 1])
    best = max(lags, key=lags.get)
    o = oni.shift(best)
    m = detr.notna() & o.notna()
    b = np.polyfit(o[m], detr[m], 1)[0]
    out["enso"] = {"corr_by_lag_months": lags, "best_lag_months": best, "cm_per_degC": float(b * 100),
                   "corr": lags[best], "monthly_anom_std_cm": float(detr.std() * 100)}
    out["annual_means_cm"] = {int(k): round(float(v) * 100, 2) for k, v in ann.items()}
    out["monthly"] = {"t": [str(x.date()) for x in mon.index], "res_cm": (mon * 100).round(2).tolist(),
                      "oni": oni.round(2).tolist()}

    # Weather band regression on local pressure and wind + remote coastal signal.
    met = met_matrix(df)
    def ch(name):
        return met[:, MET_CH.index(name)]
    p = lowpass(ch("gg_p"), 25) - lowpass(ch("gg_p"), 720)
    tx = lowpass(pd.Series(ch("gg_tx")).ewm(halflife=12).mean().to_numpy(), 25)
    ty = lowpass(pd.Series(ch("gg_ty")).ewm(halflife=12).mean().to_numpy(), 25)
    tx, ty = tx - lowpass(tx, 720), ty - lowpass(ty, 720)
    b1, r2_ib, n = ols(p[:, None], weather)
    b2, r2_w, _ = ols(np.column_stack([p, tx, ty]), weather)
    south = []
    for code in ("9410660", "9412110", "9413450"):
        x = df[f"res_{code}"].to_numpy(np.float64)
        south.append(lowpass(x, 25) - lowpass(x, 720))
    S = np.column_stack(south)
    b3, r2_all, _ = ols(np.column_stack([p, tx, ty, S]), weather)
    # Remote signal lagged 24 h (what a forecaster knows a day ahead).
    Sl = np.roll(S, 24, axis=0)
    b4, r2_lag, _ = ols(np.column_stack([p, tx, ty, Sl]), weather)
    # Waves: does offshore wave height add anything beyond pressure and wind (wave set-up)?
    waves = {}
    if "sf_buoy_hs" in df:
        hs = df["sf_buoy_hs"].to_numpy(np.float64)
        hsl = lowpass(hs, 25) - lowpass(hs, 720)
        bw, r2_wave, nw = ols(np.column_stack([p, tx, ty, hsl]), weather)
        _, r2_base_w, _ = ols(np.column_stack([p, tx, ty])[~np.isnan(hsl)], weather[~np.isnan(hsl)])
        waves = {"r2_without": r2_base_w, "r2_with_hs": r2_wave, "cm_per_m_hs": float(bw[4] * 100), "n_hours": int(nw)}
    out["waves_46026"] = waves
    out["weather_band"] = {
        "ib_cm_per_hpa": float(b1[1] * 100), "r2_pressure": r2_ib, "r2_pressure_wind": r2_w,
        "r2_plus_south_gauges": r2_all, "r2_plus_south_gauges_24h_earlier": r2_lag, "n_hours": int(n),
        "wind_stress_coef_cm": {"tx": float(b2[2] * 100), "ty": float(b2[3] * 100)},
    }

    # Lagged correlation of the weather band with other gauges (positive lag: the other gauge leads SF).
    lagc = {}
    w = weather
    for code, name in COOPS_STATIONS.items():
        if code == TARGET or f"res_{code}" not in df:
            continue
        x = df[f"res_{code}"].to_numpy(np.float64)
        xw = lowpass(x, 25) - lowpass(x, 720)
        cs = []
        for L in range(-72, 73, 3):
            a = np.roll(xw, L)
            m = ~np.isnan(a) & ~np.isnan(w)
            if L > 0:
                m[:L] = False
            elif L < 0:
                m[L:] = False
            cs.append(float(np.corrcoef(a[m], w[m])[0, 1]) if m.sum() > 1000 else np.nan)
        cs = np.array(cs)
        if np.all(np.isnan(cs)):
            continue
        k = int(np.nanargmax(cs))
        lagc[name] = {"lags": list(range(-72, 73, 3)), "corr": [None if np.isnan(c) else round(c, 3) for c in cs],
                      "best_lag_h": int(range(-72, 73, 3)[k]), "best_corr": float(cs[k]), "code": code}
    out["lag_correlation"] = lagc

    # Delta outflow.
    q = df["sac_q"].to_numpy(np.float64) + df["sj_q"].to_numpy(np.float64)
    flows = {}
    for code in (TARGET, "9415144", "9414863"):
        x = pd.Series(df[f"res_{code}"].to_numpy(np.float64), index=df.index).resample("D").mean()
        qq = pd.Series(q, index=df.index).resample("D").mean()
        xa = x - x.rolling(365, center=True, min_periods=180).mean()
        lq = np.log(qq)
        lqa = lq - lq.rolling(365, center=True, min_periods=180).mean()
        m = xa.notna() & lqa.notna() & np.isfinite(lqa)
        if m.sum() < 1000:
            continue
        b = np.polyfit(lqa[m], xa[m], 1)[0]
        flows[COOPS_STATIONS[code]] = {"cm_per_e_fold_flow": float(b * 100), "corr": float(np.corrcoef(lqa[m], xa[m])[0, 1])}
        # Effect of a flood-size flow (10x the median) vs median flow.
        flows[COOPS_STATIONS[code]]["cm_for_10x_flow"] = float(b * np.log(10) * 100)
    out["delta_outflow"] = flows
    # Sub-daily residual amplitude vs flow (river flow distorts the tide).
    subs = pd.Series(sub, index=df.index).resample("MS").std()
    qm = pd.Series(np.log(q), index=df.index).resample("MS").mean()
    m = subs.notna() & qm.notna() & np.isfinite(qm)
    out["subdaily_std_vs_logflow_corr"] = float(np.corrcoef(subs[m], qm[m])[0, 1])

    # Sub-daily: harmonic correction fitted on 2015-2019, tested on 2020-2026.
    freqs = {"M2": 12.4206012, "S2": 12.0, "N2": 12.65834751, "K1": 23.93446966, "O1": 25.81934166,
             "M4": 6.210300601, "MS4": 6.103339275, "MK3": 8.177140247, "S1": 24.0, "M3": 8.280400802,
             "MN4": 6.269173724, "2N2": 12.90537297, "L2": 12.19162085, "P1": 24.06589016, "Q1": 26.868350}
    th = (df.index - pd.Timestamp("2000-01-01", tz="UTC")) / pd.Timedelta(hours=1)
    th = th.values
    A = np.column_stack([np.ones(len(th))] + [f(2 * np.pi * th / P) for P in freqs.values() for f in (np.cos, np.sin)])
    tr = (df.index >= "2015-01-01") & (df.index < "2020-01-01") & ~np.isnan(sub)
    te = (df.index >= "2020-01-01") & ~np.isnan(sub)
    coef, *_ = np.linalg.lstsq(A[tr], sub[tr], rcond=None)
    pred = A @ coef
    out["subdaily_harmonic_correction"] = {
        "test_std_before_cm": float(np.std(sub[te]) * 100),
        "test_std_after_cm": float(np.std(sub[te] - pred[te]) * 100),
        "variance_explained_test": float(1 - np.var(sub[te] - pred[te]) / np.var(sub[te])),
        "amplitudes_cm": {k: float(np.hypot(coef[1 + 2 * i], coef[2 + 2 * i]) * 100) for i, k in enumerate(freqs)},
    }

    # Spectrum of the residual (Welch) on a long gap-free stretch.
    seg = s["1995-01-01":"2011-12-31"].interpolate(limit=6).dropna()
    f, P = signal.welch(seg.values, fs=24.0, nperseg=24 * 120)  # cycles per day
    keep = f > 0
    out["spectrum"] = {"cpd": f[keep].round(5).tolist(), "psd": P[keep].tolist()}

    (RESULTS / "drivers.json").write_text(json.dumps(out, indent=1, default=float))
    small = {k: v for k, v in out.items() if k not in ("monthly", "spectrum", "annual_means_cm")}
    small["lag_correlation"] = {k: (v["best_lag_h"], round(v["best_corr"], 2)) for k, v in out["lag_correlation"].items()}
    print(json.dumps(small, indent=1, default=float))


if __name__ == "__main__":
    main()
