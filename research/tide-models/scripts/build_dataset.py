"""Assemble every raw download into one hourly UTC table: data/hourly.parquet.

Columns
* wl_<code>, tide_<code>, res_<code>: observed, NOAA-predicted and residual (m, MLLW).
* <pt>_p, <pt>_u, <pt>_v: ERA5 sea-level pressure (hPa) and 10 m wind (m/s, towards east/north).
* <src>_<point>_<var>_d<k>: forecast valid at that hour issued k days earlier (2024+), src = gfs, ecmwf, aifs.
* <buoy>_p, _u, _v, _hs, _tp: NDBC buoy pressure, wind, wave height and period.
* sac_q, sj_q: daily river discharge (m3/s), stamped at the end of the day it describes.
* oni: Oceanic Nino Index, stamped one month after the 3-month season ends (when it is published).

SF hours listed in results/qc_sf_mask.csv (see qc_sf.py) are masked unless --no-qc is given.
"""
from __future__ import annotations

import io
import json
import re

import numpy as np
import pandas as pd

from common import COOPS_STATIONS, DATA, END_DATE, ERA5_POINTS, NDBC_BUOYS, RAW, START_YEAR

INDEX = pd.date_range(f"{START_YEAR - 1}-01-01", f"{END_DATE} 23:00", freq="h", tz="UTC")


# The parse_* / *_frame functions are pure (text or JSON in, frame out) so the live
# surge feed (surge_feed.py) builds its inputs exactly as the training data was built.

def read_coops_csv(path, value_col):
    return parse_coops_csv(path.read_text(), value_col)


def parse_coops_csv(text: str, value_col: str):
    if not text.strip():
        return None
    df = pd.read_csv(io.StringIO(text), skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    if value_col not in df.columns:
        return None
    t = pd.to_datetime(df["Date Time"], utc=True)
    return pd.Series(pd.to_numeric(df[value_col], errors="coerce").values, index=t)


def coops(code: str) -> pd.DataFrame:
    d = RAW / "coops" / code
    if not d.exists():
        return pd.DataFrame(index=INDEX)

    def read(pattern, col):
        return [s for f in sorted(d.glob(pattern)) if (s := read_coops_csv(f, col)) is not None]
    return coops_frame(code, read("hourly_height_*.csv", "Water Level"), read("water_level_*.csv", "Water Level"),
                       read("predictions_*.csv", "Prediction"), INDEX)


def coops_frame(code: str, obs: list, six: list, pred: list, index: pd.DatetimeIndex) -> pd.DataFrame:
    """Hourly observed level (verified hourly heights, else 6-min data on the hour), NOAA prediction, residual."""
    o = pd.concat(obs) if obs else pd.Series(dtype=float)
    if six:
        s6 = pd.concat(six)
        s6 = s6[~s6.index.duplicated()].sort_index()
        # Hourly value: mean of the 6-min samples within +-12 min of the hour (5 samples),
        # close to CO-OPS hourly heights, which are filtered values on the hour.
        h = s6.rolling("25min", center=True).mean()
        h = h[h.index.minute == 0]
        o = pd.concat([o, h[~h.index.isin(o.index)]]) if len(o) else h
    o = o[~o.index.duplicated()].sort_index().reindex(index)
    p = pd.concat(pred) if pred else pd.Series(dtype=float)
    p = p[~p.index.duplicated()].sort_index().reindex(index)
    return pd.DataFrame({f"wl_{code}": o, f"tide_{code}": p, f"res_{code}": o - p})


def hourly_json_frame(hourlies: list[dict]) -> pd.DataFrame | None:
    """Open-Meteo `hourly` blocks (one per request) -> one frame on their UTC times."""
    parts = []
    for h in hourlies:
        df = pd.DataFrame(h)
        df.index = pd.to_datetime(df.pop("time"), utc=True)
        parts.append(df)
    if not parts:
        return None
    df = pd.concat(parts).astype("float64")  # chunks before a model's archive starts are all null
    return df[~df.index.duplicated()].sort_index()


def met_point_frame(name: str, df: pd.DataFrame, index: pd.DatetimeIndex) -> dict:
    """<name>_p, _u, _v from pressure_msl, wind_speed_10m, wind_direction_10m (wind from)."""
    df = df.reindex(index)
    spd, d = df["wind_speed_10m"], np.radians(df["wind_direction_10m"])
    return {f"{name}_p": df["pressure_msl"], f"{name}_u": -spd * np.sin(d), f"{name}_v": -spd * np.cos(d)}


def era5() -> pd.DataFrame:
    cols = {}
    for name in ERA5_POINTS:
        df = hourly_json_frame([json.loads(f.read_text())["hourly"] for f in sorted((RAW / "era5").glob(f"{name}_*.json"))])
        if df is not None:
            cols.update(met_point_frame(name, df, INDEX))
    return pd.DataFrame(cols, index=INDEX)


NWP_SOURCES = ("gfs", "ecmwf", "aifs")


def nwp() -> pd.DataFrame:
    return pd.concat([nwp_point(s, n) for s in NWP_SOURCES for n in ERA5_POINTS], axis=1)


def nwp_point(src: str, name: str) -> pd.DataFrame:
    df = hourly_json_frame([json.loads(f.read_text())["hourly"] for f in sorted((RAW / f"{src}_prev").glob(f"{name}_*.json"))])
    if df is None:
        return pd.DataFrame(index=INDEX)
    return pd.DataFrame(nwp_point_frame(src, name, df, INDEX), index=INDEX)


def nwp_point_frame(src: str, name: str, df: pd.DataFrame, index: pd.DatetimeIndex) -> dict:
    """<src>_<name>_<var>_d<k> from Open-Meteo previous-runs variables."""
    df = df.reindex(index)
    out = {}
    for k in range(0, 8):
        suf = "" if k == 0 else f"_previous_day{k}"
        p, spd, dr = (df.get(f"{v}{suf}") for v in ("pressure_msl", "wind_speed_10m", "wind_direction_10m"))
        if p is None:
            continue
        r = np.radians(dr)
        out[f"{src}_{name}_p_d{k}"] = p
        out[f"{src}_{name}_u_d{k}"] = -spd * np.sin(r)
        out[f"{src}_{name}_v_d{k}"] = -spd * np.cos(r)
    return out


def parse_ndbc(text: str) -> pd.DataFrame | None:
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 3:
        return None
    header = lines[0].lstrip("#").split()
    rows = [l.split() for l in lines[1:] if not l.startswith("#")]
    rows = [r for r in rows if len(r) == len(header)]
    if not rows:
        return None
    df = pd.DataFrame(rows, columns=header).apply(pd.to_numeric, errors="coerce")
    ycol = "YYYY" if "YYYY" in df else ("YY" if "YY" in df else None)
    if ycol is None:
        return None
    y = df[ycol].astype(int)
    y = np.where(y < 100, 1900 + y, y)
    mm = df["mm"] if "mm" in df else 0
    t = pd.to_datetime(dict(year=y, month=df["MM"], day=df["DD"], hour=df["hh"], minute=mm), utc=True, errors="coerce")
    pres = df["PRES"] if "PRES" in df else df.get("BAR")
    out = pd.DataFrame({
        "wdir": df["WDIR"] if "WDIR" in df else df.get("WD"),
        "wspd": df["WSPD"], "hs": df["WVHT"], "tp": df["DPD"], "p": pres,
    })
    out.index = t
    out = out[out.index.notna()]
    for c, bad in (("wdir", 999), ("wspd", 99), ("hs", 99), ("tp", 99), ("p", 9999)):
        out.loc[out[c] >= bad, c] = np.nan
    return out


def ndbc() -> pd.DataFrame:
    cols = {}
    for buoy, name in NDBC_BUOYS.items():
        parts = []
        for f in sorted((RAW / "ndbc").glob(f"{buoy}_*.txt")):
            df = parse_ndbc(f.read_text(errors="ignore"))
            if df is not None and len(df):
                parts.append(df)
        if not parts:
            continue
        df = pd.concat(parts).sort_index()
        df = df[~df.index.duplicated()]
        # Hourly: nearest sample within 30 min of the hour.
        df.index = df.index.round("h")
        df = df.groupby(level=0).mean().reindex(INDEX)
        r = np.radians(df["wdir"])
        cols[f"{name}_p"] = df["p"]
        cols[f"{name}_u"] = -df["wspd"] * np.sin(r)
        cols[f"{name}_v"] = -df["wspd"] * np.cos(r)
        cols[f"{name}_hs"] = df["hs"]
        cols[f"{name}_tp"] = df["tp"]
    return pd.DataFrame(cols, index=INDEX)


def _usgs_series(path):
    return usgs_json_series(json.loads(path.read_text()))


def usgs_json_series(obj: dict) -> pd.Series:
    ts = obj["value"]["timeSeries"]
    if not ts:
        return pd.Series(dtype=float)
    vals = ts[0]["values"][0]["value"]
    s = pd.Series([float(v["value"]) for v in vals],
                  index=pd.to_datetime([v["dateTime"][:10] for v in vals]).tz_localize("UTC"))
    s[s < 0] = np.nan
    return s[~s.index.duplicated()]


def usgs() -> pd.DataFrame:
    cols = {}
    for site, name in (("11447650", "sac_q"), ("11303500", "sj_q")):
        f = RAW / "usgs" / f"{site}.json"
        if not f.exists():
            continue
        s = _usgs_series(f)
        alt = RAW / "usgs" / f"{site}_72137.json"
        if alt.exists():  # Freeport continues as tidally filtered discharge after Sep 2015
            s = s.combine_first(_usgs_series(alt))
        cols[name] = flow_hourly(s, INDEX)
    return pd.DataFrame(cols, index=INDEX)


def flow_hourly(s: pd.Series, index: pd.DatetimeIndex) -> pd.Series:
    """Daily discharge (cfs) -> m3/s on the hourly index, as known at the time."""
    s = s * 0.0283168  # cfs -> m3/s
    # Known at the end of the (local) day: stamp at next day 08:00 UTC.
    s.index = s.index + pd.Timedelta(hours=32)
    return s.reindex(index, method="ffill", limit=24 * 10)


SEASON_END = {"DJF": 2, "JFM": 3, "FMA": 4, "MAM": 5, "AMJ": 6, "MJJ": 7, "JJA": 8, "JAS": 9, "ASO": 10, "SON": 11, "OND": 12, "NDJ": 1}


def oni() -> pd.DataFrame:
    f = RAW / "climate" / "oni.txt"
    if not f.exists():
        return pd.DataFrame(index=INDEX)
    return pd.DataFrame({"oni": oni_hourly(f.read_text(), INDEX)}, index=INDEX)


def oni_hourly(text: str, index: pd.DatetimeIndex) -> pd.Series:
    """CPC ONI table -> hourly series stamped when each value is published."""
    rows = []
    for line in text.splitlines()[1:]:
        p = line.split()
        if len(p) == 4 and p[0] in SEASON_END:
            m = SEASON_END[p[0]]
            y = int(p[1]) + (1 if p[0] == "NDJ" else 0)
            # Published ~ the 10th of the month after the season ends.
            pub = pd.Timestamp(year=y, month=m, day=1, tz="UTC") + pd.DateOffset(months=1, days=9)
            rows.append((pub, float(p[3])))
    s = pd.Series([v for _, v in rows], index=[t for t, _ in rows]).sort_index()
    return s.reindex(index, method="ffill")


def apply_qc(df: pd.DataFrame) -> pd.DataFrame:
    """Mask SF hours listed by qc_sf.py (clock errors, spikes): level and residual become missing."""
    from common import RESULTS
    f = RESULTS / "qc_sf_mask.csv"
    if not f.exists():
        print("no QC mask yet (run qc_sf.py, then rebuild)")
        return df
    m = pd.read_csv(f)
    bad = np.zeros(len(df), bool)
    for a, b in zip(pd.to_datetime(m.start, utc=True), pd.to_datetime(m.end, utc=True)):
        bad |= (df.index >= a) & (df.index <= b)
    df.loc[bad, ["wl_9414290", "res_9414290"]] = np.nan
    print(f"QC: masked {bad.sum()} SF hours in {len(m)} stretches")
    return df


def main():
    import sys
    parts = [coops(c) for c in COOPS_STATIONS]
    parts += [era5(), nwp(), ndbc(), usgs(), oni()]
    df = pd.concat(parts, axis=1).astype("float32")
    df.index.name = "time"
    if "--no-qc" not in sys.argv:
        df = apply_qc(df)
    df.to_parquet(DATA / "hourly.parquet")
    cov = df.notna().mean()
    print(df.shape)
    print(cov[[c for c in df.columns if c.startswith(("res_", "gg_", "sf_buoy", "sac", "oni", "gfs_gg_p"))]].round(3).to_string())


if __name__ == "__main__":
    main()
