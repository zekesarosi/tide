"""Export the served surge models: ridge3.py's to feed/ridge_sf.json, deep3.py's ensemble to feed/former_sf.npz.

The JSON holds what surge_feed.py needs besides live data: feature names (checked against the feature code
at run time), standardisation, the 168 coefficient vectors, the per-lead sigma the error bands start from,
and the nudge kernel.

Nudge kernel: once the forecast is k hours old (k = 1..12), its miss at lead k is known; the
expected miss at a later lead is kernel[k-1][lead-1] times it (least squares on the bias-corrected
validation forecasts, 2015-19). It decays within hours but returns at +24 h and +48 h: the
model's daily-cycle errors repeat within a forecast. The app applies it to the latest reading.

    python scripts/export_feed_model.py
"""
from __future__ import annotations

import json
import pickle

import numpy as np

from common import DATA, ERA5_POINTS, MODELS, ROOT, TARGET
from features import H, QUANTILES, load, targets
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
    old = pickle.load(open(MODELS / "ridge_main.pkl", "rb"))    # sigma: from its validation years, 2015-19
    m = pickle.load(open(MODELS / "ridge3.pkl", "rb"))
    f32 = lambda x: [float(np.float32(v)) for v in np.ravel(x)]
    out = {
        "format": "ridge-v2",
        "name": "ridge3",
        "target": TARGET,
        "trained_on": m["trained"],
        "stations": STATIONS,
        "points": {k: list(v) for k, v in ERA5_POINTS.items()},
        "names": list(m["names"]),
        "mu": f32(m["mu"]),
        "sd": f32(m["sd"]),
        "coef_shape": list(m["coef"].shape),
        "coef": f32(m["coef"]),
        "sigma": f32(old["sigma"]),
        "nudge_kernel": [[round(float(v), 4) for v in row] for row in nudge_kernel("ridge", "main")],
        "forcing": "aifs",
        "fallback_forcing": "gfs",
    }
    FEED.mkdir(exist_ok=True)
    (FEED / "ridge_sf.json").write_text(json.dumps(out, separators=(",", ":")))
    export_former()


def export_former(seeds: int = 4) -> None:
    import torch

    from deep import standardize
    from deep3 import fold_v3
    from features import hour_index, target_series
    from former_np import raw_inputs
    from tide_refit import TideRefit
    df = load()
    rows = np.arange(*hour_index(df, list(fold_v3().train)))
    x = raw_inputs(df, TideRefit(target_series(df), df.index))
    z = {"seeds": seeds}
    for k in ("gauges", "met", "tide", "static"):
        z[f"mu_{k}"], z[f"sd_{k}"] = (a.astype(np.float32) for a in standardize(x[k], rows))
    for s in range(seeds):
        for k, v in torch.load(MODELS / f"v3_s{s}.pt", map_location="cpu").items():
            z[f"s{s}/{k}"] = v.numpy().astype(np.float16)       # 0.05 mm at most
    np.savez_compressed(FEED / "former_sf.npz", **z)


if __name__ == "__main__":
    main()
