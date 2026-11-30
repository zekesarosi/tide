"""Download CO-OPS hourly heights, hourly predictions, harmonic constants and SF met.

The data API serves at most one year of hourly data per request, so each
station-year is a separate cached CSV. Recent months that are not yet verified
are filled from preliminary 6-minute data (31-day requests), sampled on the hour.

    python scripts/fetch_coops.py [station ...]
"""
from __future__ import annotations

import sys
import time
from datetime import date, timedelta

from common import COOPS_STATIONS, END_DATE, RAW, START_YEAR, http_get

API = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
MDAPI = "https://api.tidesandcurrents.noaa.gov/mdapi/prod/webapi/stations"


def get_csv(params: dict) -> str:
    p = {"units": "metric", "time_zone": "gmt", "format": "csv", "application": "tide_research", **params}
    return http_get(API, p).decode()


def ok(text: str) -> bool:
    return text.startswith("Date Time") and text.count("\n") > 2


def fetch_station(code: str) -> None:
    out = RAW / "coops" / code
    out.mkdir(parents=True, exist_ok=True)
    end = date.fromisoformat(END_DATE)
    harcon = out / "harcon.json"
    if not harcon.exists():
        try:
            harcon.write_bytes(http_get(f"{MDAPI}/{code}/harcon.json", {"units": "metric"}))
        except Exception as e:
            print(code, "harcon failed", e)
    datum = "MLLW"
    for year in range(START_YEAR, end.year + 1):
        b = f"{year}0101"
        e = f"{year}1231" if year < end.year else end.strftime("%Y%m%d")
        for product in ("hourly_height", "predictions"):
            f = out / f"{product}_{year}.csv"
            if f.exists():
                continue
            params = {"product": product, "station": code, "begin_date": b, "end_date": e, "datum": datum}
            if product == "predictions":
                params["interval"] = "h"
            try:
                text = get_csv(params)
            except Exception as ex:
                print(code, product, year, "error", ex)
                continue
            # Empty years are cached as a marker so reruns are fast.
            f.write_text(text if ok(text) else "")
            time.sleep(0.25)
    # Preliminary 6-minute data for the last ~120 days (hourly_height lags verification).
    start = end - timedelta(days=120)
    d = start
    while d <= end:
        d2 = min(d + timedelta(days=30), end)
        f = out / f"water_level_{d:%Y%m%d}.csv"
        if not f.exists() or d2 >= end - timedelta(days=2):
            try:
                text = get_csv({"product": "water_level", "station": code, "begin_date": f"{d:%Y%m%d}",
                                "end_date": f"{d2:%Y%m%d}", "datum": datum})
                f.write_text(text if ok(text) else "")
            except Exception as ex:
                print(code, "water_level", d, "error", ex)
            time.sleep(0.25)
        d = d2 + timedelta(days=1)
    print(code, "done", flush=True)


def fetch_sf_met() -> None:
    """Hourly CO-OPS met at SF (pressure, wind) where it exists."""
    out = RAW / "coops" / "9414290"
    end = date.fromisoformat(END_DATE)
    for year in range(1990, end.year + 1):
        for product in ("air_pressure", "wind"):
            f = out / f"{product}_{year}.csv"
            if f.exists():
                continue
            e = f"{year}1231" if year < end.year else end.strftime("%Y%m%d")
            try:
                text = get_csv({"product": product, "station": "9414290", "begin_date": f"{year}0101",
                                "end_date": e, "interval": "h"})
            except Exception as ex:
                print("met", product, year, ex)
                continue
            f.write_text(text if ok(text) else "")
            time.sleep(0.25)
    print("sf met done", flush=True)


if __name__ == "__main__":
    codes = sys.argv[1:] or list(COOPS_STATIONS)
    for c in codes:
        fetch_station(c)
    if not sys.argv[1:]:
        fetch_sf_met()
