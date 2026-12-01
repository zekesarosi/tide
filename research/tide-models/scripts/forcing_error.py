"""How wrong is the weather forecast? Archived GFS, ECMWF IFS and ECMWF AIFS forecasts against
ERA5 (all six points) and against NDBC buoy 46026 (Golden Gate point), by lead day.

Every source is scored on the same valid hours: one window where GFS and IFS both exist,
one (shorter) where AIFS exists too. Writes results/forcing_error.json and prints a table.
Pressure errors are also given in cm of inverse-barometer sea level (1 hPa ~ 1 cm).
"""
from __future__ import annotations

import json

import numpy as np

from common import ERA5_POINTS, RESULTS
from features import NWP_SOURCES, load

VARS = ("p", "u", "v")
BUOY = {"gg": "sf_buoy"}


def stats(e):
    e = e[~np.isnan(e)]
    return {"n": int(e.size), "bias": round(float(e.mean()), 3), "rmse": round(float(np.sqrt((e ** 2).mean())), 3)}


def score(df, srcs):
    cols = [f"{s}_{pt}_{v}_d{k}" for s in srcs for pt in ERA5_POINTS for v in VARS for k in range(1, 8)]
    cols = [c for c in cols if c in df]
    ok = df[cols].notna().all(1)
    d = df[ok]
    out = {"window": [str(d.index[0]), str(d.index[-1])] if len(d) else None, "hours": int(ok.sum())}
    for s in srcs:
        res = {}
        for k in range(1, 8):
            row = {}
            for pt in ERA5_POINTS:
                for v in VARS:
                    row[f"{pt}_{v}"] = stats((d[f"{s}_{pt}_{v}_d{k}"] - d[f"{pt}_{v}"]).to_numpy(np.float64))
            for pt, b in BUOY.items():
                for v in VARS:
                    if f"{b}_{v}" in d:
                        row[f"{pt}_{v}_vs_buoy"] = stats((d[f"{s}_{pt}_{v}_d{k}"] - d[f"{b}_{v}"]).to_numpy(np.float64))
            # wind vector error at the Golden Gate point
            du = d[f"{s}_gg_u_d{k}"] - d["gg_u"]
            dv = d[f"{s}_gg_v_d{k}"] - d["gg_v"]
            row["gg_vec_rmse"] = round(float(np.sqrt(np.nanmean(du ** 2 + dv ** 2))), 3)
            res[f"day{k}"] = row
        out[s] = res
    # ERA5 itself against the buoy over the same hours (the reference's own error)
    for pt, b in BUOY.items():
        out[f"era5_{pt}_vs_buoy"] = {v: stats((d[f"{pt}_{v}"] - d[f"{b}_{v}"]).to_numpy(np.float64)) for v in VARS}
    return out


def main():
    df = load()["2024-01-02":]
    srcs = [s for s in NWP_SOURCES if f"{s}_gg_p_d1" in df]
    out = {"gfs_ifs": score(df, [s for s in srcs if s != "aifs"])}
    if "aifs" in srcs:
        out["all"] = score(df, srcs)
    (RESULTS / "forcing_error.json").write_text(json.dumps(out, indent=1))
    for name, o in out.items():
        print(f"== {name}: {o['hours']} common hours {o['window']}")
        print(f"  {'':6s} {'gg p RMSE (hPa)':>34s} | {'all-point p RMSE':>34s} | {'gg wind vector RMSE (m/s)':>34s}")
        for s in (x for x in srcs if x in o):
            p = [o[s][f"day{k}"]["gg_p"]["rmse"] for k in range(1, 8)]
            pa = [np.mean([o[s][f"day{k}"][f"{pt}_p"]["rmse"] for pt in ERA5_POINTS]) for k in range(1, 8)]
            w = [o[s][f"day{k}"]["gg_vec_rmse"] for k in range(1, 8)]
            print(f"  {s:6s} " + " ".join(f"{x:4.2f}" for x in p) + " | " + " ".join(f"{x:4.2f}" for x in pa)
                  + " | " + " ".join(f"{x:4.2f}" for x in w))
        for s in (x for x in srcs if x in o):
            b = [o[s][f"day{k}"].get("gg_p_vs_buoy", {}).get("bias") for k in (1, 4, 7)]
            bv = [o[s][f"day{k}"].get("gg_v_vs_buoy", {}).get("bias") for k in (1, 4, 7)]
            print(f"  {s:6s} bias vs buoy 46026, day 1/4/7: p {b}  v {bv}")
        print("  ERA5 vs buoy:", o.get("era5_gg_vs_buoy"))


if __name__ == "__main__":
    main()
