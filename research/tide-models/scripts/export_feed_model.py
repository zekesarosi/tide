"""Export the served surge model (per-lead ridge, main fold) to feed/ridge_sf.json.

The JSON holds everything surge_feed.py needs besides live data: feature names (checked
against the feature code at run time), standardisation, the 168 coefficient vectors,
the per-lead residual sigma from the validation block, the online bias-correction
window chosen on validation (results/debias_windows.json), and the nudge kernel.

Nudge kernel: once the forecast is k hours old (k = 1..12), its miss at lead k is known; the
expected miss at a later lead is kernel[k-1][lead-1] times it (least squares on the bias-corrected
validation forecasts, 2015-19). It decays within hours but returns at +24 h and +48 h: the
model's daily-cycle errors repeat within a forecast. The app applies it to the latest reading.

    python scripts/export_feed_model.py [--model ridge] [--fold main]
"""
from __future__ import annotations

import argparse
import json
import pickle

import numpy as np

from common import DATA, ERA5_POINTS, MODELS, RESULTS, ROOT, TARGET
from features import FOLDS, H, QUANTILES, load, targets
from ml_data import STATIONS

FEED = ROOT / "feed"
NUDGE_MAX_K = 12


def nudge_kernel(model: str, fold: str) -> np.ndarray:
    z = np.load(DATA / "forecasts" / f"{model}_db__{fold}__perfect_val.npz")
    e = targets(load(), z["issue"]) - z["q"][..., len(QUANTILES) // 2].astype(np.float64)
    K = np.zeros((NUDGE_MAX_K, H))
    for k in range(1, NUDGE_MAX_K + 1):
        a = e[:, k - 1]
        for j in range(k, H):
            ok = np.isfinite(a) & np.isfinite(e[:, j])
            K[k - 1, j] = (a[ok] @ e[ok, j]) / (a[ok] @ a[ok])
    return K


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="ridge")
    ap.add_argument("--fold", default="main")
    a = ap.parse_args()
    with open(MODELS / f"{a.model}_{a.fold}.pkl", "rb") as f:
        m = pickle.load(f)
    windows = json.loads((RESULTS / "debias_windows.json").read_text())
    w = windows[f"{a.model}__{a.fold}"]["window_days"]
    fold = FOLDS[a.fold]
    f32 = lambda x: [float(np.float32(v)) for v in np.ravel(x)]
    out = {
        "format": "ridge-v1",
        "name": f"{a.model}-{a.fold}",
        "target": TARGET,
        "trained_on": list(fold.train),
        "validated_on": list(fold.val),
        "stations": STATIONS,
        "points": {k: list(v) for k, v in ERA5_POINTS.items()},
        "names": list(m["names"]),
        "mu": f32(m["mu"]),
        "sd": f32(m["sd"]),
        "coef_shape": list(m["coef"].shape),
        "coef": f32(m["coef"]),
        "sigma": f32(m["sigma"]),
        "quantiles": [float(q) for q in QUANTILES],
        "debias_window_days": int(w),
        "nudge_kernel": [[round(float(v), 4) for v in row] for row in nudge_kernel(a.model, a.fold)],
        "forcing": "aifs",
        "fallback_forcing": "gfs",
    }
    FEED.mkdir(exist_ok=True)
    path = FEED / "ridge_sf.json"
    path.write_text(json.dumps(out, separators=(",", ":")))
    print(f"wrote {path} ({path.stat().st_size / 1024:.0f} KB): {len(out['names'])} features, "
          f"{out['coef_shape'][0]} leads, debias window {w} d")


if __name__ == "__main__":
    main()
