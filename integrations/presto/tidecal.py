#!/usr/bin/env python3
"""Build the tide calendar for the board (/tide/cal.json) from tide-cli's TIDE_JSON export.

    tidecal.py FORECAST.json CAL.json HISTORY.json [--trim HOURS TRIMMED.json]

The snapshot (snapshot.py) carries a 10-minute grid for the next week;
this file carries only the tide table, highs and lows, from 3 days back to 90 days ahead, so the
calendar and day views stay small. tide-cli can't look back further than ~2 days, so past highs/lows are
kept in HISTORY.json between runs (the backend takes them from the calendar it published before). --trim also writes a copy of the forecast cut to HOURS
for snapshot.py.

cal.json (v 1). Heights are integer cm above the datum, times Unix seconds (UTC).
  v, issued, name, datum, lo, hi (cm: range of all heights, for a fixed scale),
  fc_end  last time the forecast total (surge included) is meaningful; after it, tide table only
  days   [[y, m, d, weekday 0=Mon, midnight, next midnight, rise, set, [[t, "H"|"L", astro, total|null, minute of day], ...]], ...]
"""
import json
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from snapshot import sun_times

BACK_DAYS, FWD_DAYS = 3, 90
FC_DAYS = 7          # the surge forecast is worth showing this far; beyond it tide-cli just holds the last surge


def cm(v):
    return None if v is None else int(round(v * 100))


def past_turns(astro, obs, before):
    """Highs/lows from the astronomical series before `before`, refined with a parabola, and the observed
    level at each (the observed extreme within 75 min) when there is one."""
    out = []
    for i in range(1, len(astro) - 1):
        t, a = astro[i]
        if t >= before:
            break
        a0, a2 = astro[i - 1][1], astro[i + 1][1]
        if (a > a0 and a >= a2) or (a < a0 and a <= a2):
            kind = "H" if a > a0 else "L"
            den = a0 - 2 * a + a2
            k = 0.5 * (a0 - a2) / den if den else 0.0
            dt = astro[i + 1][0] - t
            tt, aa = t + k * dt, a - 0.25 * (a0 - a2) * k
            near = [p[1] for p in obs if abs(p[0] - tt) <= 4500]
            tot = (max(near) if kind == "H" else min(near)) if near else None
            out.append([int(tt), kind, cm(aa), cm(tot)])
    return out


def turns(cal):
    """The highs and lows of a calendar that were over when it was made: the next one's history."""
    return [e[:4] for d in cal["days"] for e in d[8] if e[0] < cal["issued"]]


def trim(d, hours):
    """The forecast's first hours: what snapshot.build() takes."""
    end = int(d["issued"]) + hours * 3600
    t = dict(d)
    for k in ("astronomical", "total", "surge", "observed"):
        if k in t:
            t[k] = [p for p in t[k] if p[0] <= end]
    t["events"] = [e for e in d["events"] if e["t"] <= end]
    return t


def build(d, hist):
    """(the calendar of a forecast, the history for the next one). hist: [[t, "H"|"L", astro, total|null], ...]"""
    issued = int(d["issued"])
    tz = ZoneInfo(d.get("timeZone") or "UTC")
    fc_end = issued + FC_DAYS * 86400

    future = [[int(e["t"]), "H" if e["kind"] == "high" else "L", cm(e["astro"]),
               cm(e["total"]) if e["t"] <= fc_end else None] for e in d["events"]]
    first = future[0][0] if future else issued
    past = past_turns(d["astronomical"], d.get("observed") or [], first - 1800)

    # history: past turns from earlier runs, for the days tide-cli no longer covers
    known = past + future
    for h in hist:
        if h[0] < first and not any(abs(h[0] - e[0]) < 3 * 3600 and h[1] == e[1] for e in known):
            known.append(h)
    known.sort()
    keep_from = issued - (BACK_DAYS + 2) * 86400
    hist = [e for e in known if keep_from <= e[0] < first]

    today = datetime.fromtimestamp(issued, tz).date()
    days = []
    lo, hi = 10 ** 6, -10 ** 6
    for n in range(-BACK_DAYS, FWD_DAYS + 1):
        day = today + timedelta(days=n)
        mid = datetime(day.year, day.month, day.day, tzinfo=tz)
        nxt = mid + timedelta(days=1)
        m0, m1 = int(mid.timestamp()), int(nxt.timestamp())
        noon_utc = int(mid.replace(hour=12).timestamp()) // 86400 * 86400
        rise, sset = sun_times(noon_utc, d["latitude"], d["longitude"])
        ev = []
        for e in known:
            if m0 <= e[0] < m1:
                lt = datetime.fromtimestamp(e[0], tz)
                ev.append(e + [lt.hour * 60 + lt.minute])
                for v in (e[2], e[3]):
                    if v is not None:
                        lo, hi = min(lo, v), max(hi, v)
        days.append([day.year, day.month, day.day, day.weekday(), m0, m1, rise, sset, ev])

    cal = {"v": 1, "issued": issued, "name": d.get("name", d["station"]), "datum": d["datum"], "lo": lo, "hi": hi, "fc_end": fc_end, "days": days}
    return cal, hist


def main(src, dst, hist_path, cut=None):
    d = json.load(open(src))
    try:
        hist = json.load(open(hist_path))
    except (OSError, ValueError):
        hist = []
    cal, hist = build(d, hist)
    days = cal["days"]
    with open(hist_path, "w") as f:
        json.dump(hist, f)
    with open(dst, "w") as f:
        json.dump(cal, f, separators=(",", ":"))
    with_ev = [x for x in days if x[8]]
    print(f"{dst}: {len(days)} days ({len(with_ev)} with highs/lows, from {with_ev[0][:3] if with_ev else '-'}), "
          f"{sum(len(x[8]) for x in days)} turns")

    if cut:
        with open(cut[1], "w") as f:
            json.dump(trim(d, cut[0]), f)


if __name__ == "__main__":
    a = sys.argv[1:]
    cut = None
    if "--trim" in a:
        i = a.index("--trim")
        cut = (int(a[i + 1]), a[i + 2])
        a = a[:i] + a[i + 3:]
    main(*a, cut=cut)
