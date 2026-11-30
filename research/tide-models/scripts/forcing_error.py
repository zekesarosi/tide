"""How wrong is the weather forecast? GFS minus ERA5 at the Golden Gate point, by lead day.

Writes results/forcing_error.json (pressure, wind components and the SF-relevant
along-shore wind stress), Jan 2024 - Nov 2026.
"""
from __future__ import annotations

import json

import numpy as np

from common import RESULTS
from features import load


def main():
    df = load()["2024-01-02":]
    out = {}
    for k in range(1, 8):
        row = {}
        for v in ("p", "u", "v"):
            c = f"gfs_gg_{v}_d{k}"
            if c not in df:
                continue
            e = (df[c] - df[f"gg_{v}"]).to_numpy(np.float64)
            row[v] = {"bias": float(np.nanmean(e)), "rmse": float(np.sqrt(np.nanmean(e ** 2)))}
        if row:
            out[f"day{k}"] = row
    (RESULTS / "forcing_error.json").write_text(json.dumps(out, indent=1))
    for k, r in out.items():
        print(k, {v: f"{x['rmse']:.2f}" for v, x in r.items()})


if __name__ == "__main__":
    main()
