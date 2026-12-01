"""Score every saved forecast: RMSE/MAE by lead, skill, 80/95 % coverage, CRPS, events.

All models are compared on the same issue times (intersection of issues with a
finite forecast), with the median as the point forecast.

    python scripts/evaluate.py
"""
from __future__ import annotations

import json
from collections import defaultdict

import numpy as np
import pandas as pd

from common import DATA, RESULTS, TARGET
from features import NWP_SOURCES, EVAL_LEADS, H, LEADS, QUANTILES, load, targets

TAU = np.linspace(0.005, 0.995, 100)


def dense_quantiles(q):
    """Interpolate [.., Q] quantiles to the TAU grid (linear, extrapolated in the tails)."""
    qs = QUANTILES
    out = np.empty(q.shape[:-1] + (len(TAU),), np.float32)
    k = np.clip(np.searchsorted(qs, TAU) - 1, 0, len(qs) - 2)
    w = (TAU - qs[k]) / (qs[k + 1] - qs[k])
    for i in range(len(TAU)):
        out[..., i] = q[..., k[i]] + w[i] * (q[..., k[i] + 1] - q[..., k[i]])
    return out


def crps(q, y):
    """CRPS from quantiles = 2 * mean pinball over a dense quantile grid. q [n,H,Q], y [n,H]."""
    d = dense_quantiles(q)
    e = y[..., None] - d
    return 2 * np.mean(np.maximum(TAU * e, (TAU - 1) * e), -1)


def discover():
    runs = defaultdict(dict)
    for f in sorted((DATA / "forecasts").glob("*.npz")):
        model, fold, forcing = f.stem.split("__")
        runs[(fold, forcing)][model] = f
    return runs


def score_set(df, files, ref_names=("tide", "persist", "app")):
    fc = {m: np.load(f) for m, f in files.items()}
    issues = None
    for m, z in fc.items():
        ok = np.isfinite(z["q"]).all((1, 2))
        s = set(z["issue"][ok].tolist())
        issues = s if issues is None else issues & s
    issues = np.array(sorted(issues))
    if len(issues) == 0:
        return None
    Y = targets(df, issues)
    per_lead, summary = {}, {}
    for m, z in fc.items():
        pos = {v: i for i, v in enumerate(z["issue"].tolist())}
        q = z["q"][[pos[i] for i in issues]].astype(np.float64)
        med = q[..., len(QUANTILES) // 2]
        e = Y - med
        ok = ~np.isnan(Y)
        rmse = np.sqrt(np.nanmean(e ** 2, 0))
        mae = np.nanmean(np.abs(e), 0)
        lo80, hi80 = q[..., list(QUANTILES).index(0.1)], q[..., list(QUANTILES).index(0.9)]
        lo95, hi95 = q[..., 0], q[..., -1]
        cov80 = np.nansum((Y >= lo80) & (Y <= hi80), 0) / ok.sum(0)
        cov95 = np.nansum((Y >= lo95) & (Y <= hi95), 0) / ok.sum(0)
        c = np.where(ok, crps(q, np.nan_to_num(Y)), np.nan)
        crps_l = np.nanmean(c, 0)
        width80 = np.nanmean(hi80 - lo80, 0)
        per_lead[m] = {"rmse": rmse, "mae": mae, "cov80": cov80, "cov95": cov95, "crps": crps_l, "width80": width80}
        summary[m] = {"rmse_1_24": np.sqrt(np.mean(rmse[:24] ** 2)), "rmse_25_72": np.sqrt(np.mean(rmse[24:72] ** 2)),
                      "rmse_73_168": np.sqrt(np.mean(rmse[72:] ** 2)), "rmse_all": np.sqrt(np.mean(rmse ** 2)),
                      "mae_all": mae.mean(), "crps_all": crps_l.mean(), "cov80": cov80.mean(), "cov95": cov95.mean(),
                      "width80": width80.mean()}
    for ref in ref_names:
        if ref in per_lead:
            for m in summary:
                r = per_lead[ref]["rmse"]
                summary[m][f"skill_vs_{ref}"] = 1 - np.mean(per_lead[m]["rmse"] ** 2) / np.mean(r ** 2)
    return issues, per_lead, summary


def main():
    df = load()
    runs = discover()
    allsum = []
    lead_tables = {}
    # Operational guidance only has 06z/12z issues: score it against the other models on those.
    for (fold, forcing) in list(runs):
        if forcing == "official":
            runs[(fold, "official_vs_perfect")] = {**runs[(fold, "perfect")], **runs[(fold, forcing)]}
            if (fold, "gfs") in runs:
                runs[(fold, "official_vs_gfs")] = {**runs[(fold, "gfs")], **runs[(fold, forcing)]}
            del runs[(fold, forcing)]
    # Forecast-source comparison: each model under every archived NWP forcing, on common issues
    # ("ridge@ecmwf" etc.). nwp_compare uses GFS + ECMWF IFS; nwp_compare_aifs adds AIFS (shorter record).
    for fold in {f for f, _ in runs}:
        for name, srcs in (("nwp_compare", NWP_SOURCES[:2]), ("nwp_compare_aifs", NWP_SOURCES)):
            if all((fold, s) in runs for s in srcs):
                common = set.intersection(*(set(runs[(fold, s)]) for s in srcs)) - {"tide", "persist", "damped"}
                runs[(fold, name)] = {f"{m}@{s}": runs[(fold, s)][m] for s in srcs for m in common}
    for (fold, forcing), files in sorted(runs.items()):
        if forcing.endswith("_val"):
            continue
        out = score_set(df, files)
        if out is None:
            continue
        issues, per_lead, summary = out
        rows = []
        for m, s in summary.items():
            rows.append({"fold": fold, "forcing": forcing, "model": m, "n_issues": len(issues), **s})
        allsum += rows
        lt = {m: {k: v.tolist() for k, v in d.items()} for m, d in per_lead.items()}
        lead_tables[f"{fold}__{forcing}"] = lt
        tab = pd.DataFrame({m: d["rmse"][np.array(EVAL_LEADS) - 1] for m, d in per_lead.items()}, index=EVAL_LEADS).T * 100
        tab.columns = [f"{c}h" for c in tab.columns]
        tab = tab.sort_values("24h")
        tab.round(2).to_csv(RESULTS / f"rmse_by_lead_cm__{fold}__{forcing}.csv")
        print(f"\n== {fold} / {forcing}: {len(issues)} issues; RMSE (cm) by lead")
        print(tab.round(1).to_string())
    S = pd.DataFrame(allsum)
    S.to_csv(RESULTS / "summary.csv", index=False, float_format="%.4f")
    (DATA / "lead_tables.json").write_text(json.dumps(lead_tables))
    cols = ["fold", "forcing", "model", "rmse_1_24", "rmse_25_72", "rmse_73_168", "crps_all", "cov80", "cov95", "skill_vs_persist", "skill_vs_app"]
    print("\n", S[[c for c in cols if c in S]].round(4).to_string(index=False))


if __name__ == "__main__":
    main()
