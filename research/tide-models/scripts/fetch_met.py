"""Meteorological and climate forcing.

* ERA5 (Open-Meteo archive, models=era5 so the record is homogeneous) at a few
  points around SF, in 4-year chunks, throttled well under the free tier's
  per-minute and per-hour weights.
* Archived NWP forecasts by lead day (Open-Meteo previous-runs API, 2024+), for a
  realistic-forcing test: GFS (gfs_global), ECMWF IFS 0.25 deg (ecmwf_ifs025, from ~Mar 2024)
  and ECMWF AIFS (ecmwf_aifs025_single, from ~Mar 2025).
* Open-Meteo requests ask for the nearest *sea* grid cell (common.POINT_CELLS; the Bay point
  keeps its land cell): the default picks a land cell, which put the Golden Gate point in
  Marin (GFS) or at Point Reyes (ERA5).
* NDBC buoys (annual stdmet history files + recent months).
* USGS daily discharge: Sacramento R. at Freeport (11447650; tidally filtered discharge after Sep 2015),
  San Joaquin R. near Vernalis (11303500).
* NOAA CPC Oceanic Nino Index.

    python scripts/fetch_met.py era5|gfs|ecmwf|aifs|ndbc|flow|oni|all
"""
from __future__ import annotations

import gzip
import json
import sys
import time
from datetime import date, timedelta

from common import END_DATE, ERA5_POINTS, ERA5_VARS, NDBC_BUOYS, POINT_CELLS, RAW, START_YEAR, http_get

ERA5_URL = "https://archive-api.open-meteo.com/v1/archive"
PREV_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"


def era5(points: list[str] | None = None) -> None:
    out = RAW / "era5"
    out.mkdir(parents=True, exist_ok=True)
    end = date.fromisoformat(END_DATE) - timedelta(days=6)  # ERA5 lags ~5 days
    for name in points or ERA5_POINTS:
        lat, lon = ERA5_POINTS[name]
        y = START_YEAR - 1  # one spin-up year for filters
        while y <= end.year:
            y2 = min(y + 3, end.year)
            f = out / f"{name}_{y}_{y2}.json"
            if not f.exists() and not f.with_suffix(".lock").exists():
                f.with_suffix(".lock").touch()
                e = date(y2, 12, 31) if y2 < end.year else end
                params = {"latitude": lat, "longitude": lon, "start_date": f"{y}-01-01", "end_date": e.isoformat(),
                          "hourly": ",".join(ERA5_VARS), "models": "era5", "wind_speed_unit": "ms", "timezone": "GMT",
                          "cell_selection": POINT_CELLS[name]}
                body = http_get(ERA5_URL, params, retries=8, backoff=30)
                f.write_bytes(body)
                f.with_suffix(".lock").unlink(missing_ok=True)
                print("era5", name, y, y2, len(body), flush=True)
                # ~4 years x 3 vars is ~300 weight; stay under 600/min and 5000/h.
                time.sleep(75)
            y = y2 + 1


GFS_VARS = ["pressure_msl", "wind_speed_10m", "wind_direction_10m"]


# Forecast sources: tag -> Open-Meteo model. gfs_global only, since gfs_seamless swaps in HRRR for day 1.
NWP_MODELS = {"gfs": "gfs_global", "ecmwf": "ecmwf_ifs025", "aifs": "ecmwf_aifs025_single"}


def previous_runs(tag: str) -> None:
    """Forecasts valid at each hour, as issued 1..7 days earlier, at every point."""
    for name, (lat, lon) in ERA5_POINTS.items():
        _prev_point(tag, name, lat, lon)


def _prev_point(tag: str, name: str, lat: float, lon: float) -> None:
    out = RAW / f"{tag}_prev"
    out.mkdir(parents=True, exist_ok=True)
    hourly = []
    for v in GFS_VARS:
        hourly.append(v)
        hourly += [f"{v}_previous_day{d}" for d in range(1, 8)]
    hourly = [h for h in hourly if "previous_day" in h]  # day 0 is never used (lead bins start at day 1)
    d = date(2024, 1, 1)
    end = date.fromisoformat(END_DATE)
    while d <= end:
        # Two-month requests keep the weight low.
        m2 = d.month + 2
        d2 = min(date(d.year + (m2 > 12), (m2 - 1) % 12 + 1, 1) - timedelta(days=1), end)
        f = out / f"{name}_{d:%Y%m}.json"
        if not f.exists() or d2 >= end - timedelta(days=1):
            params = {"latitude": lat, "longitude": lon, "start_date": d.isoformat(), "end_date": d2.isoformat(),
                      "hourly": ",".join(hourly), "models": NWP_MODELS[tag], "wind_speed_unit": "ms", "timezone": "GMT",
                      "cell_selection": POINT_CELLS[name]}
            f.write_bytes(http_get(PREV_URL, params, retries=8, backoff=30))
            print(tag, name, d, flush=True)
            time.sleep(8)
        d = d2 + timedelta(days=1)


def ndbc() -> None:
    out = RAW / "ndbc"
    out.mkdir(parents=True, exist_ok=True)
    end = date.fromisoformat(END_DATE)
    for buoy in NDBC_BUOYS:
        for year in range(START_YEAR, end.year):
            f = out / f"{buoy}_{year}.txt"
            if f.exists():
                continue
            url = f"https://www.ndbc.noaa.gov/data/historical/stdmet/{buoy}h{year}.txt.gz"
            try:
                body = gzip.decompress(http_get(url, retries=2))
            except Exception:
                body = b""
            f.write_bytes(body)
            time.sleep(0.3)
        # Current-year months (monthly files), then the last 45 days.
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        for m in range(1, end.month):
            f = out / f"{buoy}_{end.year}_{m:02d}.txt"
            if f.exists():
                continue
            url = f"https://www.ndbc.noaa.gov/data/stdmet/{months[m-1]}/{buoy}{m}{end.year}.txt.gz"
            try:
                body = gzip.decompress(http_get(url, retries=2))
            except Exception:
                body = b""
            f.write_bytes(body)
            time.sleep(0.3)
        try:
            (out / f"{buoy}_realtime.txt").write_bytes(http_get(f"https://www.ndbc.noaa.gov/data/realtime2/{buoy}.txt", retries=2))
        except Exception as e:
            print("ndbc realtime", buoy, e)
        print("ndbc", buoy, "done", flush=True)


def flow() -> None:
    out = RAW / "usgs"
    out.mkdir(parents=True, exist_ok=True)
    for site in ("11447650", "11303500"):
        f = out / f"{site}.json"
        params = {"format": "json", "sites": site, "parameterCd": "00060", "startDT": f"{START_YEAR - 1}-01-01",
                  "endDT": END_DATE, "siteStatus": "all"}
        f.write_bytes(http_get("https://waterservices.usgs.gov/nwis/dv/", params))
        print("usgs", site, "done", flush=True)
    # Freeport's discharge record (00060) ends 2015-09-30; it continues as tidally filtered discharge (72137).
    params = {"format": "json", "sites": "11447650", "parameterCd": "72137", "startDT": "2015-01-01",
              "endDT": END_DATE, "siteStatus": "all"}
    (out / "11447650_72137.json").write_bytes(http_get("https://waterservices.usgs.gov/nwis/dv/", params))


def oni() -> None:
    out = RAW / "climate"
    out.mkdir(parents=True, exist_ok=True)
    (out / "oni.txt").write_bytes(http_get("https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt"))
    print("oni done", flush=True)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what == "era5" and len(sys.argv) > 2:  # a subset of points, e.g. to run two fetchers
        era5(sys.argv[2:])
        sys.exit()
    jobs = {"era5": era5, **{t: (lambda t=t: previous_runs(t)) for t in NWP_MODELS}, "ndbc": ndbc, "flow": flow, "oni": oni}
    for k, fn in jobs.items():
        if what in (k, "all"):
            try:
                fn()
            except Exception as e:
                print(k, "FAILED", e, flush=True)
