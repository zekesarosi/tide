"""Correct SFBOFS to the San Francisco tide gauge before it becomes the live residual.

SFBOFS drifts against the gauge by several centimetres over days (it read
~6 cm high at San Francisco through Nov 2026, 16–18 cm high after surges) and
its tide is ~4 % too large. Both are slow, so the last few days of
(gauge − nowcast) predict the next two days' error well. Over the days before
each cycle, the observed level is regressed on SFBOFS's own nowcast at the
gauge:

    gauge − model ≈ bias + slope · (model − model mean)

and every node's level gets `bias + slope · (η − Z0 − anomaly)`, where
`anomaly` is how far the window's mean model level at the gauge stood above
the gauge node's Z0 (so each node is rescaled about its own mean).

A walk-forward replay of Oct 25 – Nov 25 2026 (no look-ahead; settings chosen
on Nov 8–16, scored on Nov 16–25) took RMS error over leads 1–48 h from
10.7 to 6.7 cm at San Francisco, and, with the same San Francisco fit, from
11.8 to 8.1 cm at Alameda and 8.8 to 6.6 cm at Richmond. A short-term bias
that decays over the first hours added nothing and is left out.

Water levels are metres above MSL (NTDE 1983–2001), the level SFBOFS's zeta
tracks (docs/SFBAY.md). Only the standard library is needed.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

GAUGE = "9414290"                    # San Francisco (Presidio); SFBOFS station "x941-4290"
GAUGE_LATLON = (37.8063, -122.4659)
WINDOW_DAYS = 4.5                    # best of 2,000 random settings, Nov 8–16; 2.5–12 d all did well
MIN_HOURS = 72                       # of the 108 in the window
MAX_BIAS = 0.40                      # m; beyond this the gauge or the model is broken, not drifting
MAX_SLOPE = 0.12                     # |slope|; seen −0.07 … +0.01 over the month
APPLICATION = "TideForecast"         # CO-OPS asks callers to name themselves

STATIONS = ("https://opendap.co-ops.nos.noaa.gov/thredds/dodsC/NOAA/SFBOFS/MODELS/"
            "{c:%Y/%m/%d}/sfbofs.t{c:%H}z.{c:%Y%m%d}.stations.nowcast.nc")
COOPS = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
EPOCH = dt.datetime(2013, 1, 1, tzinfo=dt.timezone.utc).timestamp()   # stations-file `time` origin
CYCLE_STEP = 6 * 3600.0


def _get(url, tries=4, timeout=60):
    err = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001 - network hiccups: back off and retry
            err = e
            time.sleep(2 + 4 * attempt)
    raise RuntimeError(f"GET {url}: {err}")


def _q(s):
    return s.replace("[", "%5B").replace("]", "%5D")


def station_index(cycle, code=GAUGE):
    """Index of `code` in a cycle's stations file (names look like "x941-4290")."""
    text = _get(STATIONS.format(c=cycle) + ".ascii?" + _q("name_station"))
    names = re.findall(r'"([^"]*)"', text.split("name_station", 2)[-1])
    want = f"{code[:3]}-{code[3:]}"
    for i, n in enumerate(names):
        if want in n:
            return i
    raise RuntimeError(f"station {code} not in {STATIONS.format(c=cycle)}")


def nowcast_at_gauge(cycle, days=WINDOW_DAYS, workers=8):
    """SFBOFS nowcast zeta at the gauge over the `days` before `cycle`: (unix times, m), 6-minute.

    Each cycle's stations.nowcast covers cycle − 6 h … cycle; cycles missing on the
    server are skipped (a gap, not a failure)."""
    idx = station_index(cycle)
    n = int(np.ceil(days * 86400 / CYCLE_STEP)) + 1
    cycles = [cycle - dt.timedelta(seconds=CYCLE_STEP * k) for k in range(n)]

    def one(c):
        url = STATIONS.format(c=c) + ".ascii?" + _q(f"time[0:1:60],zeta[0:1:60][{idx}:1:{idx}]")
        try:
            text = _get(url, tries=3)
        except RuntimeError:
            return None
        tb = re.search(r"^time\[\d+\]\n(.*)$", text, re.M)
        zb = text.split("zeta[", 1)[1] if "zeta[" in text else ""
        rows = re.findall(r"^\[\d+\](?:\[\d+\])?, (.*)$", zb, re.M)
        if not tb or not rows:
            return None
        t = np.array([round((float(x) + EPOCH) / 360) * 360 for x in tb.group(1).split(",")])
        z = np.array([float(r.split(",")[0]) for r in rows])
        return (t, z) if len(t) == len(z) else None

    with ThreadPoolExecutor(workers) as ex:
        parts = [p for p in ex.map(one, cycles) if p is not None]
    if not parts:
        raise RuntimeError("no SFBOFS stations nowcast files found")
    t = np.concatenate([p[0] for p in parts])
    z = np.concatenate([p[1] for p in parts])
    order = np.argsort(t, kind="stable")       # newest cycle first in `parts`: it wins on overlap
    t, z = t[order], z[order]
    keep = np.r_[True, t[1:] != t[:-1]]
    ok = keep & np.isfinite(z) & (np.abs(z) < 10)
    return t[ok], z[ok]


def observed(begin, end, code=GAUGE):
    """CO-OPS 6-minute water level above MSL between two unix times: (times, m)."""
    fmt = "%Y%m%d %H:%M"
    q = dict(product="water_level", station=code, datum="MSL", units="metric", time_zone="gmt",
             format="json", application=APPLICATION,
             begin_date=dt.datetime.fromtimestamp(begin, dt.timezone.utc).strftime(fmt),
             end_date=dt.datetime.fromtimestamp(end, dt.timezone.utc).strftime(fmt))
    d = json.loads(_get(COOPS + "?" + urllib.parse.urlencode(q)))
    if "error" in d:
        raise RuntimeError(f"CO-OPS {code}: {d['error'].get('message', d['error'])}")
    t, v = [], []
    for r in d.get("data", []):
        if r.get("v") in (None, ""):
            continue
        t.append(dt.datetime.strptime(r["t"], "%Y-%m-%d %H:%M").replace(tzinfo=dt.timezone.utc).timestamp())
        v.append(float(r["v"]))
    return np.array(t), np.array(v)


def hourly(t, v, centres, half=720.0, min_samples=4):
    """Mean of samples within ±`half` s of each centre (NaN when too few): smooths seiche and noise."""
    i0 = np.searchsorted(t, centres - half)
    i1 = np.searchsorted(t, centres + half, side="right")
    out = np.full(len(centres), np.nan)
    for k, (a, b) in enumerate(zip(i0, i1)):
        if b - a >= min_samples:
            out[k] = v[a:b].mean()
    return out


def fit(obs_t, obs_v, model_t, model_v, end, days=WINDOW_DAYS):
    """Regress (gauge − model) on the model level over the hours in (end − days, end].

    Returns dict(bias, slope, mean, hours) with `mean` the window's mean model level,
    or raises ValueError when there is too little data or the fit is implausible."""
    # whole hours the model has a sample at (its times are on the 6-minute grid), so
    # a missing cycle is a gap rather than an interpolation across it
    hours = np.arange(end - days * 86400 + 3600, end + 1, 3600.0)
    hours = hours[np.isin(hours, model_t)]
    o = hourly(obs_t, obs_v, hours)
    m = model_v[np.searchsorted(model_t, hours)]
    ok = np.isfinite(o)
    n = int(ok.sum())
    if n < MIN_HOURS:
        raise ValueError(f"only {n} hours of gauge and model in the window (need {MIN_HOURS})")
    r, x = o[ok] - m[ok], m[ok]
    bias, mean = float(r.mean()), float(x.mean())
    var = float(np.var(x))
    slope = float(np.mean((x - mean) * (r - bias)) / var) if var > 1e-4 else 0.0
    if abs(bias) > MAX_BIAS:
        raise ValueError(f"bias {bias:+.3f} m is beyond ±{MAX_BIAS} m")
    if abs(slope) > MAX_SLOPE:
        raise ValueError(f"slope {slope:+.3f} is beyond ±{MAX_SLOPE}")
    rms_before = float(np.sqrt(np.mean(r ** 2)))
    rms_after = float(np.sqrt(np.mean((r - bias - slope * (x - mean)) ** 2)))
    return dict(bias=bias, slope=slope, mean=mean, hours=n, rms_before=rms_before, rms_after=rms_after)


def correction(f, zeta, z0, z0_gauge):
    """Per-node level correction (m) for model levels `zeta` (…, N) given node means `z0` (N,)."""
    anomaly = f["mean"] - z0_gauge
    return f["bias"] + f["slope"] * (zeta - z0 - anomaly)


def fit_for_cycle(cycle, days=WINDOW_DAYS):
    """Fetch the window's nowcast and gauge data and fit, for a cycle (datetime, UTC)."""
    end = cycle.timestamp()
    mt, mz = nowcast_at_gauge(cycle, days)
    ot, ov = observed(end - days * 86400 - 1800, end + 1800)
    return fit(ot, ov, mt, mz, end, days)
