"""Alpine Meadows / Palisades forecast, cut from NWS Reno's raw grid (~200 KB a cell, too big for a small display).
v1/weather/alpine-forecast.json, per cell: hourly from `t0`: temp °F, wind and gust mph, pop %, snow_level ft; and
`snow`, blocks of [start, hours, inches]. Each new issue is archived, to score and correct the forecast later."""
import json, re, time
from datetime import datetime
from .base import Job, get_json

# Reno's grid, not the Sacramento one the points lookup gives for Ward: closer to the ridge stations when compared.
CELLS = {"upper": "REV/27,92", "lower": "REV/27,93"}
HOURS = 120
FIELDS = {"temp": ("temperature", lambda v: v * 1.8 + 32), "wind": ("windSpeed", lambda v: v / 1.609344),
          "gust": ("windGust", lambda v: v / 1.609344), "pop": ("probabilityOfPrecipitation", float),
          "snow_level": ("snowLevel", lambda v: v * 3.28084)}


def span(valid):
    """'2026-12-22T14:00:00+00:00/P1DT6H' to (unix start, hours)."""
    a, d = valid.split("/")
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:\d+M)?)?", d)
    return int(datetime.fromisoformat(a).timestamp()), int(m[1] or 0) * 24 + int(m[2] or 0)


def hourly(values, t0, f):
    out = [None] * HOURS
    for v in values:
        s, n = span(v["validTime"])
        for h in range(max(0, (s - t0) // 3600), min(HOURS, (s - t0) // 3600 + n)):
            out[h] = None if v["value"] is None else round(f(v["value"]))
    return out


def cut(p, t0):
    c = {k: hourly(p[src]["values"], t0, f) for k, (src, f) in FIELDS.items()}
    c["snow"] = []
    for v in p["snowfallAmount"]["values"]:
        s, n = span(v["validTime"])
        if v["value"] and s + n * 3600 > t0 and s < t0 + HOURS * 3600:
            c["snow"].append([s, n, round(v["value"] / 25.4, 1)])
    c["elev_ft"] = round(p["elevation"]["value"] * 3.28084)
    c["issued"] = int(datetime.fromisoformat(p["updateTime"]).timestamp())
    return c


def build(store, now):
    t0 = int(now) // 3600 * 3600
    cells = {k: cut(get_json("https://api.weather.gov/gridpoints/" + g)["properties"], t0) for k, g in CELLS.items()}
    for k, c in cells.items():
        for f in ("temp", "wind", "gust"):
            if sum(x is not None for x in c[f][:48]) < 40:
                raise ValueError(f"{k}: {f} has gaps")
    issued = max(c["issued"] for c in cells.values())
    body = json.dumps({"made": int(now), "t0": t0, "cells": cells}, separators=(",", ":")).encode()
    files = {"v1/weather/alpine-forecast.json": body}
    old = store.get("v1/weather/alpine-forecast.json")
    if not old or max(c["issued"] for c in json.loads(old)["cells"].values()) != issued:
        files[time.strftime("archive/weather/alpine-forecast/%Y/%m/%dT%H%MZ.json", time.gmtime(issued))] = body
    return files, issued


JOB = Job("sierra", "Alpine Meadows / Palisades hourly forecast and snow level, hourly", build, every_s=3600)
