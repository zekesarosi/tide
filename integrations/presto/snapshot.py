#!/usr/bin/env python3
"""Turn tide-cli's TIDE_JSON output into the compact snapshot the Presto apps read.

    TIDE_JSON=/tmp/f.json swift run --package-path TideKit tide-cli 8518750 MLLW 168
    python3 integrations/presto/snapshot.py /tmp/f.json presto.json

Also used by the backend (backend/jobs/forecast.py), which publishes one for San Francisco every hour. The Presto's tide
app reads this format.

Snapshot (version 1). Heights are integer centimetres above the datum; times are Unix seconds (UTC).
  v, id, name, lat, lon, tz, utcoff (seconds, at issue), datum, method, issued
  thr     {action, minor, moderate, major} in cm (null when the station has none)
  t0, dt  first grid time and step (600 s); the grid runs from 24 h before issue to the horizon
  astro   astronomical tide on the grid
  total   best water level on the grid: observed (past), forecast total (future)
  surge   total - astro on the grid
  sigma   1-sigma forecast uncertainty on the grid (0 in the past)
  obs     [t, cm] observations, every 30 min, last 24 h
  events  [t, "H"|"L", astro, total, sigma] future highs/lows; past ones from the astro series
  sun     [[local midnight, rise, set], ...] one per day
  moon    [[local midnight, illuminated fraction 0..1, age in days 0..29.5], ...] one per day
"""
import bisect
import json
import math
import sys
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

DT = 600


def interp(series, t):
    """Linear interpolation in a [[t, v], ...] series; None outside it."""
    ts = [p[0] for p in series]
    i = bisect.bisect_left(ts, t)
    if i == 0:
        return series[0][1] if abs(ts[0] - t) < 1 else None
    if i >= len(series):
        return series[-1][1] if abs(ts[-1] - t) < 1 else None
    (t0, v0), (t1, v1) = series[i - 1][:2], series[i][:2]
    return v0 + (v1 - v0) * (t - t0) / (t1 - t0)


def cm(v):
    return None if v is None else int(round(v * 100))


# --- sun and moon (NOAA-style approximations, good to a minute or two) ---
def sun_times(day_utc_midnight, lat, lon):
    """Sunrise and sunset (Unix s) for the UTC day containing the local solar noon nearest this midnight."""
    jd = day_utc_midnight / 86400.0 + 2440587.5
    n = round(jd - 2451545.0 + 0.0008 - lon / 360.0)
    jstar = n - lon / 360.0
    m = math.radians((357.5291 + 0.98560028 * jstar) % 360)
    c = 1.9148 * math.sin(m) + 0.02 * math.sin(2 * m) + 0.0003 * math.sin(3 * m)
    lam = math.radians((math.degrees(m) + c + 180 + 102.9372) % 360)
    jtransit = 2451545.0 + jstar + 0.0053 * math.sin(m) - 0.0069 * math.sin(2 * lam)
    dec = math.asin(math.sin(lam) * math.sin(math.radians(23.4397)))
    phi = math.radians(lat)
    cosw = (math.sin(math.radians(-0.833)) - math.sin(phi) * math.sin(dec)) / (math.cos(phi) * math.cos(dec))
    if cosw > 1 or cosw < -1:
        return None, None
    w = math.degrees(math.acos(cosw))
    to_unix = lambda j: (j - 2440587.5) * 86400.0
    return int(to_unix(jtransit - w / 360)), int(to_unix(jtransit + w / 360))


def moon(t):
    """(illuminated fraction, age in days) from the mean synodic month; good to about a day."""
    age = ((t - 947182440) / 86400.0) % 29.530588853   # new moon 2000-01-06 18:14 UTC
    return round((1 - math.cos(2 * math.pi * age / 29.530588853)) / 2, 3), round(age, 2)


def build(d):
    """The snapshot of a forecast: tide-cli's export, cut to the hours the board needs (tidecal.trim)."""
    issued = int(d["issued"])
    tzname = d.get("timeZone") or "UTC"
    tz = ZoneInfo(tzname) if ZoneInfo else timezone.utc
    utcoff = int(datetime.fromtimestamp(issued, tz).utcoffset().total_seconds())

    astro_s, total_s, obs_s = d["astronomical"], d["total"], d.get("observed") or []
    sig_s = [[p[0], p[2]] for p in d["surge"]]
    horizon = int(total_s[-1][0])
    t0 = (issued - 24 * 3600) // DT * DT
    grid = list(range(t0, horizon + 1, DT))
    astro, total, surge, sigma = [], [], [], []
    for t in grid:
        a = interp(astro_s, t)
        if a is None:
            a = astro[-1] / 100 if astro else 0.0
        if t < issued:
            w = interp(obs_s, t) if obs_s else None
            s = 0.0
        else:
            w = interp(total_s, t)
            s = interp(sig_s, t) or 0.0
        if w is None:
            w = a + (total[-1] - astro[-1]) / 100 if total else a
        astro.append(cm(a)); total.append(cm(w)); surge.append(cm(w - a)); sigma.append(cm(s))

    # past highs/lows from the astro series, future ones from the forecast
    events = []
    first_future = min((e["t"] for e in d["events"]), default=issued)
    raw = [interp(astro_s, t) or 0.0 for t in grid]   # unrounded, so cm rounding can't make fake turns
    W = 6                                              # a turn must be the extreme within +-1 h
    for i in range(W, len(grid) - W):
        if grid[i] >= first_future - 3 * 3600:
            break
        win = raw[i - W:i + W + 1]
        kind = "H" if raw[i] == max(win) else "L" if raw[i] == min(win) else None
        if kind and not (events and events[-1][1] == kind and grid[i] - events[-1][0] < 4 * 3600):
            events.append([grid[i], kind, astro[i], total[i], 0])
    for e in d["events"]:
        events.append([int(e["t"]), "H" if e["kind"] == "high" else "L", cm(e["astro"]), cm(e["total"]), cm(e["sigma"])])

    sun, moons = [], []
    day = datetime.fromtimestamp(t0, tz).replace(hour=0, minute=0, second=0, microsecond=0)
    while day.timestamp() <= horizon:
        mid = int(day.timestamp())
        noon_utc = int(day.replace(hour=12).timestamp()) // 86400 * 86400
        rise, sset = sun_times(noon_utc, d["latitude"], d["longitude"])
        sun.append([mid, rise, sset])
        moons.append([mid, *moon(mid + 43200)])
        day = (day + timedelta(days=1, hours=2)).replace(hour=0)

    thr = d.get("thresholds") or {}
    return {
        "v": 1, "id": "noaa-coops:" + d["station"] if ":" not in d["station"] else d["station"],
        "name": d.get("name", d["station"]), "lat": d["latitude"], "lon": d["longitude"],
        "tz": tzname, "utcoff": utcoff, "datum": d["datum"], "method": d["method"], "issued": issued,
        "thr": {k: cm(thr.get(k)) for k in ("action", "minor", "moderate", "major")},
        "t0": t0, "dt": DT, "astro": astro, "total": total, "surge": surge, "sigma": sigma,
        "obs": [[int(p[0]), cm(p[1])] for p in obs_s if p[0] >= issued - 86400][::5],
        "events": events, "sun": sun, "moon": moons,
    }


def main(src, dst):
    s = build(json.load(open(src)))
    with open(dst, "w") as f:
        json.dump(s, f, separators=(",", ":"))
    print(f"{dst}: {len(s['total'])} points, {len(s['events'])} events, {len(s['sun'])} days, utcoff {s['utcoff']}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
