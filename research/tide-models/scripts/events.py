"""Historical events: forecasts issued 72/48/24/12 h before each peak, peak errors, and plot data.

Writes results/events.csv (peak total-water-level error per model, event and lead)
and data/report_events.json (trajectories for the spaghetti/cone charts).
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from common import DATA, RESULTS, TARGET
from features import H, LEADS, QUANTILES, hour_index, load

EVENTS = [
    # name, fold, peak (UTC, observed hourly max of total water level), note
    ("Jan 1983 El Nino storm", "early", "1983-01-27 18:00", "Record SF water level (2.69 m MLLW): king tide + 0.6 m surge during the 1982-83 El Nino"),
    ("Dec 1983 storm", "early", "1983-12-03 18:00", "Second-highest level on the record, strong surge on a spring tide"),
    ("Jan 2023 atmospheric rivers", "main", "2023-01-05 18:00", "Bomb cyclone in the Dec 2022 - Jan 2023 atmospheric-river series"),
    ("Dec 2024 king tide storm", "main", "2024-12-14 18:00", "King tide plus a Pacific storm, 2.47 m MLLW"),
    ("Jan 2026 king tide", "main", "2026-01-03 18:00", "Highest level of the test period (2.53 m), El Nino-raised sea level"),
    ("Nov 2026 El Nino storm", "main", "2026-11-13 20:00", "Largest surge of the test period (0.67 m) on top of a +35 cm El Nino anomaly"),
]
OFFSETS = [72, 48, 24, 12]
MODELS = ["deep", "deep_aug", "gbm", "gbm_aug", "ridge", "app", "damped", "persist", "tide", "stofs"]
Z = {q: i for i, q in enumerate(QUANTILES)}


def load_set(fold):
    out = {}
    for m in MODELS:
        for forcing in ("perfect", "official"):
            f = DATA / "forecasts" / f"{m}__{fold}__{forcing}.npz"
            if f.exists():
                z = np.load(f)
                out[m] = {"issue": z["issue"], "q": z["q"], "members": z["members"] if "members" in z else None}
    return out


def main():
    df = load()
    wl = df[f"wl_{TARGET}"].to_numpy(np.float64)
    tide = df[f"tide_{TARGET}"].to_numpy(np.float64)
    rows, plots = [], []
    for name, fold, peak, note in EVENTS:
        fc = load_set(fold)
        p = int(hour_index(df, peak)[0])
        # Peak = hourly max within +-6 h of the nominal time.
        w = np.arange(p - 6, p + 7)
        p = int(w[np.nanargmax(wl[w])])
        ev = {"name": name, "note": note, "peak": str(df.index[p])[:16], "peak_wl": float(wl[p]), "issues": []}
        lo, hi = p - 96, p + 48
        ev["t0"] = str(df.index[lo])[:16]
        ev["obs"] = [None if np.isnan(v) else round(float(v), 3) for v in wl[lo:hi + 1]]
        ev["tide"] = [round(float(v), 3) for v in tide[lo:hi + 1]]
        res = wl - tide
        ev["res_obs"] = [None if np.isnan(v) else round(float(v), 3) for v in res[lo:hi + 1]]
        ev["peak_res"] = float(res[p])
        for off in OFFSETS:
            target = p - off
            entry = {"offset": off, "models": {}}
            for m, z in fc.items():
                iss = z["issue"]
                cand = iss[(iss <= target) & (iss >= target - 6)]
                if not len(cand):
                    continue
                i = int(cand.max())
                k = int(np.searchsorted(iss, i))
                q = z["q"][k]
                total_q = q + tide[i + LEADS][:, None]
                entry.setdefault("issue", str(df.index[i])[:16])
                # Residual (surge) quantiles; the report adds the tide for the total-water-level view.
                n_in = int(min(H, hi - i))
                entry["models"][m] = {
                    "issue": str(df.index[i])[:16], "i0": i - lo,
                    **{name: q[:n_in, Z[lev]].round(3).tolist() for name, lev in
                       (("median", 0.5), ("q10", 0.1), ("q90", 0.9), ("q025", 0.025), ("q975", 0.975))},
                }
                if z["members"] is not None:
                    entry["models"][m]["members"] = z["members"][:, k, :n_in].round(3).tolist()
                # Peak error: forecast total at the observed peak hour (the tide fixes timing).
                L = p - i
                if 1 <= L <= H:
                    med = total_q[L - 1, Z[0.5]]
                    inside80 = total_q[L - 1, Z[0.1]] <= wl[p] <= total_q[L - 1, Z[0.9]]
                    fmax = np.max(total_q[max(0, L - 4):L + 3, Z[0.5]])
                    rows.append({"event": name, "model": m, "offset_h": off, "lead_h": L,
                                 "peak_obs_m": round(float(wl[p]), 3), "peak_fc_m": round(float(med), 3),
                                 "err_cm": round(float((med - wl[p]) * 100), 1),
                                 "err_max_window_cm": round(float((fmax - wl[p]) * 100), 1),
                                 "in_80": bool(inside80),
                                 "width80_cm": round(float((total_q[L - 1, Z[0.9]] - total_q[L - 1, Z[0.1]]) * 100), 1)})
            ev["issues"].append(entry)
        plots.append(ev)
    E = pd.DataFrame(rows)
    E.to_csv(RESULTS / "events.csv", index=False)
    (DATA / "report_events.json").write_text(json.dumps(plots))
    if len(E):
        piv = E.pivot_table(index=["event", "offset_h"], columns="model", values="err_cm")
        print(piv.round(1).to_string())
        print("\nmean |peak error| (cm) by model:")
        print(E.groupby("model")["err_cm"].apply(lambda x: x.abs().mean()).sort_values().round(1).to_string())
        print("\n80% interval hit rate at the peak:")
        print(E.groupby("model")["in_80"].mean().round(2).to_string())


if __name__ == "__main__":
    main()
