"""Log of the ridgetop and base stations at Alpine Meadows / Palisades. NWS keeps only about a week, and correcting the
forecast there needs a season of readings beside the forecasts of the time (sierra.py archives those). One JSON line per
reading, one file per month: {"id","t","temp" °F,"wind","gust" mph,"dir","rh"}, null where the station sent nothing."""
import json, time
from datetime import datetime
from .base import Job, get_json

IDS = ("SUMAM", "SIBSV", "RHBAM")       # Ward ridge, Siberia ridge, Alpine Meadows base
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
    for sid in IDS:
        try:                                            # the first run, or one after an outage, takes all NWS has
            back = min(500, 12 if any(i == sid and t > now - 2 * 3600 for i, t in seen) else 500)
            got = get_json(f"https://api.weather.gov/stations/{sid}/observations?limit={back}")["features"]
        except OSError as e:
            print(f"stations: {sid} failed: {e}")
            failed += 1
            continue
        for f in got:
            r = reading(f["properties"])
            if (r["id"], r["t"]) not in seen and r["t"] <= now + 600 and any(r[k] is not None for k in ("temp", "wind", "gust")):
                seen.add((r["id"], r["t"]))
                new.append(r)
    if failed == len(IDS):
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
    out = {"made": int(now), "stations": {s: [[r["t"], r["temp"], r["wind"], r["gust"], r["dir"]] for r in day if r["id"] == s] for s in IDS}}
    return {"v1/weather/alpine-stations.json": json.dumps(out, separators=(",", ":")).encode(), **changed}, day[-1]["t"]


JOB = Job("stations", "Alpine Meadows / Palisades station readings: last 24 h, and a permanent log, hourly", build, every_s=3600)
