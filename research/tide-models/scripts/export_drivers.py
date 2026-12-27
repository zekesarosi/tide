"""Fit the split of San Francisco's water level into causes and export it to feed/drivers_sf.json for the live feed.

Two ridge regressions on 1980-2025, on 25-h means every 6 h (tide_drivers.py has the inputs). First the level less
sea-level rise on El Niño, pressure, wind and river; then what is left on what the southern gauges show beyond their own
El Niño, weather and river: the coast-wide ocean signal. Each part is made relative to its 1983-2001 mean, the tide
table's epoch. The spread comes from refits on resampled years.

    python scripts/export_drivers.py [--table data/hourly.parquet] [--ersst FILE] [--out feed/drivers_sf.json]
"""
from __future__ import annotations

import argparse
import io
import itertools
import json
from pathlib import Path

import numpy as np
import pandas as pd

from common import DATA, TARGET, http_get
from tide_drivers import GAUGES, GROUPS, POINTS, SPLIT, columns, inputs, season, seasonal_inputs, smooth, years

RIDGE = 30.0
DRAWS = 60
TREND, TREND_SD = 0.00194, 0.000097     # m a year: San Francisco's record less NOAA's tide, 1900-2025, and its standard error
ERSST = "https://www.cpc.ncep.noaa.gov/data/indices/ersst5.nino.mth.91-20.ascii"
LOCAL = ("nino", "pressure", "wind", "river")


def nino_monthly(text: str, t: pd.DatetimeIndex) -> pd.DataFrame:
    e = pd.read_csv(io.StringIO(text), sep=r"\s+")
    e.index = pd.to_datetime(dict(year=e.YR, month=e.MON, day=16)).dt.tz_localize("UTC")
    n = pd.DataFrame({"n12": e.iloc[:, 3], "n34": e.iloc[:, 9]})
    return n.reindex(n.index.union(t)).interpolate("time").reindex(t)


def fit(A0, S0, y, rows, groups, ep, ep_coast):
    """{part: [constant, weights...]} in cm, linear in the raw inputs."""
    mu, sd = A0[rows].mean(0), A0[rows].std(0)
    A = (A0[rows] - mu) / sd
    K = np.linalg.inv(A.T @ A + RIDGE * np.eye(A.shape[1]))
    b = K @ (A.T @ (y[rows] - y[rows].mean()))
    S = S0[rows] - S0[rows].mean(0)
    G = K @ (A.T @ S)
    C = S - A @ G
    bb = np.linalg.solve(C.T @ C + RIDGE * np.eye(C.shape[1]), C.T @ (y[rows] - y[rows].mean() - A @ b))
    w = b / sd
    out = {g: np.append(-ep[i] @ w[i], w[i]) for g, i in groups.items()}
    wc = np.append(-(G @ bb) / sd, bb)
    out["coast"] = np.append(-ep_coast @ wc, wc)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", default=DATA / "hourly.parquet")
    ap.add_argument("--ersst", help="CPC's monthly El Niño table (default: download it)")
    ap.add_argument("--out", default=SPLIT)
    a = ap.parse_args()
    cols = [f"{q}_{k}" for q in POINTS for k in "puv"] + [f"res_{c}" for c in (TARGET, *GAUGES.values())] + ["sac_q", "sj_q"]
    m = pd.read_parquet(a.table, columns=cols)[:"2025-12-31 23:00"].astype(float)
    t = m.index
    m["flow"] = m.sac_q + m.sj_q
    met = m[[f"{q}_{k}" for q in POINTS for k in "puv"] + ["flow"]].ffill()
    base = (t.year >= 1983) & (t.year <= 2001)
    clim = {}
    for k, s in seasonal_inputs(met).items():
        ok = base & s.notna().to_numpy()
        clim[k] = np.linalg.lstsq(season(t[ok]), s[ok].to_numpy(), rcond=None)[0].tolist()
    gauges = pd.DataFrame({g: smooth(m[f"res_{c}"]) for g, c in GAUGES.items()})
    nino = nino_monthly(Path(a.ersst).read_text() if a.ersst else http_get(ERSST).decode(), t)
    x = inputs(met, nino, gauges, clim)

    A0 = pd.concat([x[g] for g in LOCAL], axis=1).to_numpy()
    S0 = 100 * x["gauges"].to_numpy()       # the ridge was chosen for centimetres
    y = 100 * (smooth(m[f"res_{TARGET}"]).to_numpy() - TREND * years(t))
    sizes = np.cumsum([0] + [x[g].shape[1] for g in LOCAL])
    groups = {g: np.arange(sizes[i], sizes[i + 1]) for i, g in enumerate(LOCAL)}
    good = np.isfinite(A0).all(1) & np.isfinite(S0).all(1)
    rows = np.flatnonzero(good & np.isfinite(y) & (t.year >= 1980) & (np.arange(len(t)) % 6 == 0))
    ep, ep_coast = A0[base].mean(0), np.concatenate([A0, S0], axis=1)[base & good].mean(0)
    best = fit(A0, S0, y, rows, groups, ep, ep_coast)
    rng = np.random.default_rng(0)
    ys = np.unique(t.year[rows])
    by = {v: rows[t.year[rows] == v] for v in ys}
    boot = [fit(A0, S0, y, np.concatenate([by[v] for v in rng.choice(ys, len(ys))]), groups, ep, ep_coast) for _ in range(DRAWS)]

    def metres(g, w):                       # weights of the gauges: metres per metre
        w = w / 100
        if g == "coast":
            w[-S0.shape[1]:] *= 100
        return w
    sig = lambda v, n: [float(f"{k:.{n}g}") for k in v]
    parts, fitted = {}, 0
    for g in GROUPS:
        w = metres(g, best[g])
        c = columns(x, g)
        fitted = fitted + w[0] + c.to_numpy() @ w[1:]
        parts[g] = {"names": list(c.columns), "constant": sig(w[:1], 8)[0], "weights": sig(w[1:], 8),
                    "draws": [sig(metres(g, d[g]) - w, 4) for d in boot]}
    fill = {}
    for g in GAUGES:
        others = [o for o in GAUGES if o != g]
        fill[g] = {}
        for use in (others, others[:1], others[1:]):
            z = gauges.iloc[rows]
            c = np.linalg.lstsq(np.column_stack([np.ones(len(z)), z[use]]), z[g].to_numpy(), rcond=None)[0]
            fill[g]["+".join(use)] = sig(c, 6)
    r2 = 1 - np.var(y[rows] / 100 - fitted[rows]) / np.var(y[rows] / 100)
    out = {"format": "drivers-v1", "target": TARGET, "trained_on": "1980-2025", "r2": round(float(r2), 4),
           "sealevel": {"m_per_year": TREND, "sd": TREND_SD, "zero": "1992-07-01"},
           "climatology": {k: sig(v, 9) for k, v in clim.items()}, "parts": parts, "gauge_fill": fill}
    Path(a.out).write_text(json.dumps(out, separators=(",", ":"), allow_nan=False) + "\n")
    print(f"{len(rows)} rows, R2 {r2:.3f}, {Path(a.out).stat().st_size / 1024:.0f} KB; gauge fill {fill}")


if __name__ == "__main__":
    main()
