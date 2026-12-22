"""Shared paths, station lists and a polite HTTP helper for the tide-model research."""
from __future__ import annotations

import gzip
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"          # raw downloads + derived parquet (git-ignored)
RAW = DATA / "raw"
RESULTS = ROOT / "results"    # small committed tables
FIGURES = ROOT / "figures"    # committed figures
MODELS = ROOT / "models"      # weights (git-ignored)
for p in (DATA, RAW, RESULTS, FIGURES, MODELS):
    p.mkdir(parents=True, exist_ok=True)

USER_AGENT = "tide-surge-research/0.1 (open-source research script)"

START_YEAR = 1980
END_DATE = "2026-11-29"  # last full day fetched

TARGET = "9414290"  # San Francisco (Golden Gate)

# CO-OPS water-level stations: code -> short name.
COOPS_STATIONS = {
    "9414290": "san_francisco",
    "9414750": "alameda",
    "9415020": "point_reyes",
    "9414863": "richmond",
    "9415144": "port_chicago",
    "9414523": "redwood_city",
    "9416841": "arena_cove",
    "9413450": "monterey",
    "9412110": "port_san_luis",
    "9410840": "santa_monica",
    "9410660": "los_angeles",
    "9410230": "la_jolla",
    "9410170": "san_diego",
    "9419750": "crescent_city",
    "9418767": "north_spit",
    "9435380": "south_beach",
    "9439040": "astoria",
    "9443090": "neah_bay",
    "9447130": "seattle",
    "1612340": "honolulu",
}

# ERA5 points (Open-Meteo archive, models=era5): name -> (lat, lon).
ERA5_POINTS = {
    "gg": (37.75, -122.75),        # just outside the Golden Gate
    "bay": (37.75, -122.25),       # central/east bay
    "offshore_n": (39.0, -124.0),  # Point Arena offshore
    "offshore_s": (36.25, -122.5), # Monterey Bay offshore
    "deep": (37.5, -126.0),        # 300 km offshore
    "north": (41.75, -124.75),     # Crescent City offshore
}
ERA5_VARS = ["pressure_msl", "wind_speed_10m", "wind_direction_10m"]
# Open-Meteo grid cell for each point (cell_selection): the nearest sea cell, except the Bay
# point, whose ERA5 cell (37.75, -122.25) is land in ERA5's mask (the Bay is narrower than the
# grid); its nearest sea cell would be the open ocean west of the city.
POINT_CELLS = {**{name: "sea" for name in ERA5_POINTS}, "bay": "land"}

NDBC_BUOYS = {"46026": "sf_buoy", "46012": "half_moon_bay", "46013": "bodega", "46042": "monterey_buoy"}


def http_get(url: str, params: dict | None = None, retries: int = 5, timeout: int = 120, backoff: float = 5.0) -> bytes:
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except urllib.error.HTTPError as e:
            try:  # keep the provider's reason (e.g. Open-Meteo's JSON error) for the log
                body = e.read()
                if e.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                e.msg = f"{e.msg}: {body[:200].decode(errors='replace')}"
            except Exception:
                pass
            last = e
            if e.code == 404 or (e.code == 429 and "Daily" in str(e.msg)):  # a spent daily quota won't clear in minutes
                raise
            wait = backoff * (attempt + 1) * (6 if e.code == 429 else 1)
            time.sleep(wait)
        except Exception as e:  # network hiccup
            last = e
            time.sleep(backoff * (attempt + 1))
    raise RuntimeError(f"GET failed after {retries} tries: {url}: {last}")


def http_json(url: str, params: dict | None = None, **kw):
    return json.loads(http_get(url, params, **kw))
