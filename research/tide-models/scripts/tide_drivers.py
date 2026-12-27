"""What pushes San Francisco's water above or below the tide table, split into causes: the inputs and the arithmetic
shared by the fit (export_drivers.py) and the live feed (backend/jobs/drivers.py).

Everything is a 25-h mean centred on the hour, so the daily tide is out of it. Weather, river flow and wind stress are
anomalies from their 1983-2001 seasonal cycle, because NOAA's tide table already holds the mean seasonal cycle of the
water. A cause's part is linear in the inputs: part = constant + sum(weight * input), in metres.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from common import ROOT
from features import ema

SPLIT = ROOT / "feed" / "drivers_sf.json"
PRESSURE = ("gg", "deep", "north")
WIND = ("gg", "offshore_n", "offshore_s", "north")
POINTS = ("gg", "offshore_n", "offshore_s", "deep", "north")
GAUGES = {"sd": "9410170", "la": "9410660", "psl": "9412110"}     # San Diego, Los Angeles, Port San Luis
MEMORY_H = (12, 72, 360)      # of the wind
GROUPS = ("nino", "pressure", "wind", "river", "coast")           # "ocean" is nino + coast
EPOCH = pd.Timestamp("1992-07-01", tz="UTC")                      # middle of the tide table's 1983-2001


def smooth(s: pd.Series) -> pd.Series:
    return s.rolling(25, center=True, min_periods=12).mean()


def season(t: pd.DatetimeIndex) -> np.ndarray:
    w = 2 * np.pi * t.dayofyear.to_numpy() / 365.25
    return np.column_stack([np.ones(len(w)), np.cos(w), np.sin(w), np.cos(2 * w), np.sin(2 * w)])


def years(t: pd.DatetimeIndex) -> np.ndarray:
    return ((t - EPOCH).total_seconds() / 86400 / 365.25).to_numpy()


def seasonal_inputs(df: pd.DataFrame) -> dict:
    """The series that have a seasonal cycle to take out."""
    x = {f"{q}_p": df[f"{q}_p"] for q in PRESSURE}
    for q in WIND:
        u, v = df[f"{q}_u"], df[f"{q}_v"]
        x[f"{q}_tx"], x[f"{q}_ty"] = np.hypot(u, v) * u, np.hypot(u, v) * v
    x["lnq"] = np.log(df["flow"].clip(lower=50))
    return x


def memory(z: pd.Series, tau: float, warm: int) -> pd.Series:
    """ema(), started from the mean of the first `warm` hours (0: from the first value, as in the long table)."""
    v = z.to_numpy(np.float64)
    return pd.Series(ema(np.append(v[:warm].mean(), v), tau)[1:] if warm else ema(v, tau), z.index)


def inputs(df: pd.DataFrame, nino: pd.DataFrame, gauges: pd.DataFrame, clim: dict, warm: int = 0) -> dict:
    """{group: its inputs}. df: hourly <point>_p, _u, _v and flow (m3/s), without gaps; nino: n12, n34 on the same hours;
    gauges: smoothed residuals (m) at GAUGES; clim: seasonal coefficients of seasonal_inputs()."""
    B = season(df.index)
    a = {k: s - B @ np.asarray(clim[k]) for k, s in seasonal_inputs(df).items()}
    p = {q: smooth(a[f"{q}_p"]) for q in PRESSURE}
    return {
        "nino": pd.DataFrame({f"{n}_{d}d": nino[n].shift(24 * d) for n in ("n12", "n34") for d in (15, 60)}),
        "pressure": pd.DataFrame({"p": p["gg"], "p_deep": p["deep"] - p["gg"], "p_1d": p["gg"].shift(24) - p["gg"]}),
        "wind": pd.DataFrame({f"{q}_{k}_{tau}h": memory(a[f"{q}_{k}"], tau, warm)
                              for q in WIND for k in ("tx", "ty") for tau in MEMORY_H}),
        "river": pd.DataFrame({"lnq": a["lnq"], "q": np.exp(a["lnq"])}),
        "gauges": pd.DataFrame({f"{g}_{d}d": gauges[g].shift(24 * d) for g in GAUGES for d in (0, 1, 2)}),
    }


def columns(x: dict, group: str) -> pd.DataFrame:
    """The inputs of one part. "coast" is what the southern gauges show beyond their own El Niño, weather and river: it
    needs all of them."""
    names = ("nino", "pressure", "wind", "river", "gauges") if group == "coast" else (group,)
    return pd.concat([x[n] for n in names], axis=1)


class Split:
    def __init__(self, path=SPLIT):
        self.m = json.loads(path.read_text())
        self.clim = self.m["climatology"]

    def part(self, x: dict, group: str) -> pd.Series:
        c, g = columns(x, group), self.m["parts"][group]
        if list(c.columns) != g["names"]:
            raise RuntimeError("inputs differ from the exported split's: re-export it")
        return pd.Series(g["constant"] + c.to_numpy() @ np.array(g["weights"]), c.index)

    def sealevel(self, t: pd.DatetimeIndex) -> pd.Series:
        return pd.Series(self.m["sealevel"]["m_per_year"] * years(t), t)

    def draws(self, x: dict, group: str, at) -> np.ndarray:
        """The part at one time from each bootstrap refit, less the part itself."""
        d = np.array(self.m["parts"][group]["draws"])
        return d[:, 0] + d[:, 1:] @ columns(x, group).loc[at].to_numpy()

    def fill(self, s: pd.DataFrame) -> pd.DataFrame:
        """Southern gauges with their missing hours estimated from the others, at the level of the hours they share."""
        out = s.copy()
        for g in GAUGES:
            others = [o for o in GAUGES if o != g]
            for use in (others, others[:1], others[1:]):
                f = self.m["gauge_fill"][g]["+".join(use)]
                est = f[0] + s[use].to_numpy() @ np.array(f[1:])
                both = s[g].to_numpy() - est
                if np.isfinite(both).any():
                    est = est + np.nanmean(both)
                out[g] = out[g].fillna(pd.Series(est, s.index))
        return out
