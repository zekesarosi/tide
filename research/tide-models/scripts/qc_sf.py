"""Quality control of the San Francisco (9414290) hourly record. Writes results/qc_sf_mask.csv.

CO-OPS flags (inferred / limit exceeded) miss the problems found here, so the
gauge is checked against its neighbours (median residual of Alameda, Point
Reyes and Richmond) and against the tide table:

* clock errors: each UTC day, regress (SF - neighbour median) residual on the
  tide's rate of change; the slope is the clock offset (observations late by
  `offset` give residual ~ -offset * rate). Days with offset > 15 min and R2 > 0.6
  are masked (on storm days, when the neighbours' surge exceeds 25 cm, only offsets
  over 30 min, since tide-surge interaction can shift the phase for real). Negative
  offsets are not masked: they mean a neighbour runs late.
* whole-hour clock shifts: days where shifting SF's observed tide by 1-3 h
  matches the prediction > 5 cm better, while Alameda's does not need it.
* single-hour spikes: |SF - neighbours| > 25 cm and > 20 cm away from SF's own
  13-hour running median, while the neighbours are within 10 cm of theirs
  (so storms, seiches and tsunamis, which every gauge sees, are kept).

build_dataset.py applies the mask (SF water level and residual set to missing).
Run it on a dataset built without the mask: build_dataset.py --no-qc.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from common import RESULTS
from features import load

NEIGHBOURS = ["9414750", "9415020", "9414863"]


def daily_offsets(d, rate):
    rows = []
    for day, g in pd.DataFrame({"d": d, "r": rate}).groupby(d.index.floor("D")):
        g = g.dropna()
        if len(g) < 18:
            continue
        x, y = g.r - g.r.mean(), g.d - g.d.mean()
        if (x @ x) <= 0 or (y @ y) <= 0:
            continue
        b = (x @ y) / (x @ x)
        r2 = 1 - ((y - b * x) ** 2).sum() / (y @ y)
        rows.append((day, -b * 60, r2))
    return pd.DataFrame(rows, columns=["day", "offset_min", "r2"]).set_index("day")


def hour_shift_days(wl, tide, wl_ref, tide_ref):
    def scan(W, T):
        W, T = W.to_numpy(), T.to_numpy()
        n = len(W) // 24
        best, gain = np.zeros(n, int), np.zeros(n)
        for i in range(n):
            t = T[i * 24:(i + 1) * 24]
            r = {}
            for k in range(-3, 4):
                a = i * 24 + k
                if a < 0 or a + 24 > len(W):
                    continue
                o = W[a:a + 24]
                if np.isnan(o).sum() > 6:
                    continue
                r[k] = np.sqrt(np.nanmean((o - np.nanmean(o) - (t - np.nanmean(t))) ** 2))
            if 0 in r:
                kb = min(r, key=r.get)
                best[i], gain[i] = kb, r[0] - r[kb]
        return best, gain
    b, g = scan(wl, tide)
    br, gr = scan(wl_ref, tide_ref)
    days = pd.date_range(wl.index[0], periods=len(b), freq="D")
    bad = (b != 0) & (g > 0.05) & ~((br == b) & (gr > 0.03))
    return pd.DataFrame({"shift_h": b[bad], "gain_cm": g[bad] * 100}, index=days[bad])


def main():
    df = load()["1980":]
    sf = df["res_9414290"]
    nb = df[[f"res_{c}" for c in NEIGHBOURS]]
    cons = nb.median(axis=1)
    d = sf - cons
    rate = pd.Series(np.gradient(df["tide_9414290"].to_numpy()), index=df.index)

    rows = []
    off = daily_offsets(d, rate)
    # On storm days (neighbours' surge > 25 cm) tide-surge interaction can shift the tide's
    # phase inside the bay for real, so only clear clock errors (> 30 min) are masked then.
    storm = cons.abs().groupby(cons.index.floor("D")).max().reindex(off.index) > 0.25
    off["storm"] = storm.fillna(False).values
    keep = (off.offset_min > 15) & (off.r2 > 0.6) & (~off.storm | (off.offset_min > 30))
    for day, r in off[(off.offset_min > 15) & (off.r2 > 0.6) & off.storm & ~keep].iterrows():
        print(f"kept storm day {day.date()}: offset {r.offset_min:+.0f} min")
    for day, r in off[keep].iterrows():
        rows.append({"start": day, "end": day + pd.Timedelta(hours=23), "reason": "clock offset",
                     "detail": f"SF {r.offset_min:+.0f} min vs neighbours (R2 {r.r2:.2f})"})
    for day, r in hour_shift_days(df["wl_9414290"], df["tide_9414290"], df["wl_9414750"], df["tide_9414750"]).iterrows():
        rows.append({"start": day, "end": day + pd.Timedelta(hours=23), "reason": "clock offset",
                     "detail": f"observed tide {int(r.shift_h):+d} h vs prediction ({r.gain_cm:.0f} cm better)"})
    self_dev = sf - sf.rolling(13, center=True, min_periods=5).median()
    nb_dev = (nb - nb.rolling(13, center=True, min_periods=5).median()).abs().max(axis=1)
    spike = (d.abs() > 0.25) & (self_dev.abs() > 0.20) & (nb_dev < 0.10)
    for t in spike[spike].index:
        rows.append({"start": t, "end": t, "reason": "spike",
                     "detail": f"SF residual {sf[t] * 100:+.0f} cm, neighbours {cons[t] * 100:+.0f} cm"})
    M = pd.DataFrame(rows).sort_values("start")
    # One line per contiguous masked stretch (merge overlapping days / reasons).
    merged = []
    for _, r in M.iterrows():
        if merged and r.start <= merged[-1]["end"] + pd.Timedelta(hours=1):
            m = merged[-1]
            m["end"] = max(m["end"], r.end)
            if r.detail not in m["detail"]:
                m["detail"] += "; " + r.detail
            if r.reason not in m["reason"]:
                m["reason"] += " + " + r.reason
        else:
            merged.append(dict(r))
    out = pd.DataFrame(merged)
    out["hours"] = ((out.end - out.start) / pd.Timedelta(hours=1)).astype(int) + 1
    out["start"] = out.start.dt.strftime("%Y-%m-%d %H:%M")
    out["end"] = out.end.dt.strftime("%Y-%m-%d %H:%M")
    out[["start", "end", "hours", "reason", "detail"]].to_csv(RESULTS / "qc_sf_mask.csv", index=False)
    print(f"{len(out)} masked stretches, {out.hours.sum()} hours "
          f"({out.hours.sum() / sf.notna().sum() * 100:.2f}% of SF hours)")
    print(out.groupby("reason").hours.agg(["count", "sum"]).to_string())
    print(out[["start", "hours", "reason", "detail"]].to_string(index=False, max_colwidth=70))


if __name__ == "__main__":
    main()
