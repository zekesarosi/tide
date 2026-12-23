"""Log of the ridgetop and base stations at Alpine Meadows / Palisades, and of the federal (NRCS SNOTEL) snow stations
around them and Page Meadows, which measure snow depth. NWS keeps only about a week; the log
lets us score the forecasts of the time (places.py archives those). One JSON line per
reading, one file per month: {"id","t","temp" °F,"wind","gust" mph,"dir","rh"}, or {"id","t","temp","depth" inches} for a
snow station; null where the station sent nothing."""
import json, time
from datetime import datetime
from .base import Job, get_json

IDS = ("SUMAM", "SIBSV", "RHBAM")       # Ward ridge, Siberia ridge, Alpine Meadows base
SNOW = {"784:CA:SNTL": "SNTL784", "809:CA:SNTL": "SNTL809", "848:CA:SNTL": "SNTL848"}    # Palisades Tahoe 8,010 ft, Tahoe City Cross 6,760, Ward Creek #3 6,750
AWDB = "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data?duration=HOURLY&elements=TOBS,SNWD&stationTriplets="
KEEP_H = 24


def number(p, k, f):
    v = (p.get(k) or {}).get("value")
    return None if v is None else round(f(v), 1)


def reading(p):
    t = datetime.fromisoformat(p["timestamp"].replace("Z", "+00:00")).timestamp()
    mph = lambda v: v / 1.609344
    return {"id": p["stationId"], "t": int(t), "temp": number(p, "temperature", lambda v: v * 1.8 + 32),
            "wind": number(p, "windSpeed", mph), "gust": number(p, "windGust", mph),
            "dir": number(p, "windDirection", float), "rh": number(p, "relativeHumidity", float)}


def snow_readings(now):
    """The snow stations' last two days. Their hours are Pacific Standard Time all year."""
    day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t - 8 * 3600))
    out = {}
    for s in get_json(AWDB + ",".join(SNOW) + f"&beginDate={day(now - 86400)}&endDate={day(now + 86400)}"):
        for e in s["data"]:
            k = {"TOBS": "temp", "SNWD": "depth"}[e["stationElement"]["elementCode"]]
            for v in e["values"]:
                t = int(datetime.fromisoformat(v["date"].replace(" ", "T") + ":00-08:00").timestamp())
                i = SNOW[s["stationTriplet"]]
                out.setdefault((i, t), {"id": i, "t": t, "temp": None, "depth": None})[k] = v.get("value")
    return list(out.values())


def month(t):
    return time.strftime("archive/weather/stations/%Y-%m.jsonl", time.gmtime(t))


def build(store, now):
    seen, logs, new = set(), {}, []
    for m in {month(now), month(now - 8 * 86400)}:
        logs[m] = store.get(m) or b""
        for line in logs[m].splitlines():
            r = json.loads(line)
            seen.add((r["id"], r["t"]))
    failed = 0

    def add(r):
        if (r["id"], r["t"]) not in seen and r["t"] <= now + 600 and any(r.get(k) is not None for k in ("temp", "wind", "gust", "depth")):
            seen.add((r["id"], r["t"]))
            new.append(r)
    for sid in IDS:
        try:                                            # the first run, or one after an outage, takes all NWS has
            back = min(500, 12 if any(i == sid and t > now - 2 * 3600 for i, t in seen) else 500)
            got = get_json(f"https://api.weather.gov/stations/{sid}/observations?limit={back}")["features"]
        except OSError as e:
            print(f"stations: {sid} failed: {e}")
            failed += 1
            continue
        for f in got:
            add(reading(f["properties"]))
    try:
        for r in snow_readings(now):
            add(r)
    except (OSError, ValueError, KeyError) as e:
        print(f"stations: snow stations failed: {e}")
        failed += 1
    if failed == len(IDS) + 1:
        raise OSError("no station answered")
    changed = {}
    for r in sorted(new, key=lambda r: r["t"]):
        m = month(r["t"])
        if m in logs:
            changed[m] = changed.get(m, logs[m]) + json.dumps(r, separators=(",", ":")).encode() + b"\n"
    day = [json.loads(x) for m in logs for x in changed.get(m, logs[m]).splitlines()]
    day = sorted((r for r in day if r["t"] > now - KEEP_H * 3600), key=lambda r: r["t"])
    if not day:
        raise ValueError("no reading in the last day")
    rows = lambda s, *keys: [[r[k] for k in keys] for r in day if r["id"] == s]
    out = {"made": int(now), "stations": {s: rows(s, "t", "temp", "wind", "gust", "dir") for s in IDS},
           "snow": {s: rows(s, "t", "temp", "depth") for s in SNOW.values()}}
    return {"v1/weather/alpine-stations.json": json.dumps(out, separators=(",", ":")).encode(), **changed}, day[-1]["t"]


JOB = Job("stations", "Alpine Meadows / Palisades and nearby snow station readings: last 24 h, and a permanent log, every 15 min", build, every_s=900)
