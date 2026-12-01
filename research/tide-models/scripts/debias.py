"""Online bias correction ("<model>_db"): at issue t and lead L, shift every quantile by the
model's mean error at that lead over the issues t' in [t - W, t - L], i.e. the forecasts already
verified at the issue time. Needs no future information, so an app can do the same with its own
recent forecasts.

The sea level at SF moves by several cm over months (ENSO, the trend), which models trained on
1980-2014 under-forecast at long leads; this removes that drift, and any constant bias of a forcing
source, per source. The window W is chosen on the validation block (perfect_val) per model.

    python scripts/debias.py model1 model2 ...
"""
from __future__ import annotations

import json
import sys

import numpy as np

from common import DATA, RESULTS
from features import FOLDS, NWP_SOURCES, QUANTILES, load, save_forecast, targets

MID = len(QUANTILES) // 2
WINDOWS = (7, 14, 30, 60, 90)
MIN_N = 20


def correction(issues: np.ndarray, med: np.ndarray, y: np.ndarray, window_days: int) -> np.ndarray:
    """[n, H] additive correction from verified errors in the trailing window (issues sorted)."""
    err = y - med
    H = med.shape[1]
    ok = ~np.isnan(err)
    cs = np.vstack([np.zeros((1, H)), np.cumsum(np.where(ok, err, 0.0), 0)])
    cn = np.vstack([np.zeros((1, H)), np.cumsum(ok, 0)])
    out = np.zeros_like(med)
    lo = np.searchsorted(issues, issues - window_days * 24, side="left")
    for j in range(H):
        hi = np.searchsorted(issues, issues - (j + 1), side="right")
        n = cn[hi, j] - cn[lo, j]
        out[:, j] = np.where(n >= MIN_N, (cs[hi, j] - cs[lo, j]) / np.maximum(n, 1), 0.0)
    return out


def apply(df, z, window_days):
    order = np.argsort(z["issue"])
    iss = z["issue"][order]
    q = z["q"][order].astype(np.float64)
    c = correction(iss, q[..., MID], targets(df, iss), window_days)
    mem = z["members"][:, order] + c[None] if "members" in z else None  # members: [member, issue, lead]
    return iss, q + c[..., None], mem


def main():
    df = load()
    chosen = {}
    for model in sys.argv[1:]:
        for fold in FOLDS:
            fv = DATA / "forecasts" / f"{model}__{fold}__perfect_val.npz"
            if not fv.exists():
                continue
            zv = np.load(fv)
            y = targets(df, np.sort(zv["issue"]))
            scores = {}
            for w in WINDOWS:
                _, qd, _ = apply(df, zv, w)
                scores[w] = float(np.sqrt(np.nanmean((y - qd[..., MID]) ** 2)))
            raw = float(np.sqrt(np.nanmean((targets(df, zv["issue"]) - zv["q"][..., MID]) ** 2)))
            w = min(scores, key=scores.get)
            chosen[f"{model}__{fold}"] = {"window_days": w, "val_rmse_cm": {str(k): round(v * 100, 3) for k, v in scores.items()},
                                          "val_rmse_raw_cm": round(raw * 100, 3)}
            print(f"{model} {fold}: val RMSE raw {raw * 100:.2f} cm, by window "
                  + ", ".join(f"{k}d {v * 100:.2f}" for k, v in scores.items()) + f" -> {w} d", flush=True)
            for forcing in ("perfect_val", "perfect", *NWP_SOURCES):
                f = DATA / "forecasts" / f"{model}__{fold}__{forcing}.npz"
                if f.exists():
                    iss, qd, mem = apply(df, np.load(f), w)
                    save_forecast(f"{model}_db", fold, forcing, iss, qd, mem)
    path = RESULTS / "debias_windows.json"
    old = json.loads(path.read_text()) if path.exists() else {}
    path.write_text(json.dumps({**old, **chosen}, indent=1))


if __name__ == "__main__":
    main()
