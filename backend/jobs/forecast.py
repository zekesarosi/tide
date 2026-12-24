"""The full San Francisco water level forecast: tide + surge, highs and lows, flood odds. It is the app's own engine
(tide-cli) with the surge feed this backend has just published, corrected to the latest reading.

v1/tide/forecast-9414290.json: tide-cli's TIDE_JSON export as it is (metres above MLLW, Unix seconds), 90 days, plus
  "surge_from"  "feed": the trained Golden Gate model for its 7 days; "device": the engine's own model, because the
                feed was missing or over 12 h old
v1/tide/presto-9414290.json, presto-calendar-9414290.json: the same forecast as the Presto's tide app reads it, one week in
  detail and 90 days of highs and lows. Formats: integrations/presto/snapshot.py and tidecal.py.
Every third hour the first week is also kept in archive/tide/forecast/, for scores.py:
  issued, surge_from, start, total [m, hourly], events [[t, "high"|"low", total, sigma], ...]"""
import json, os, subprocess, sys, tempfile, threading, time, traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
import numpy as np
from . import surge
from .base import ROOT, Job
sys.path.append(os.path.join(ROOT, "integrations", "presto"))
import snapshot, tidecal                                                     # noqa: E402

STATION, HOURS, KEEP_H = "9414290", 2160, 168
PATH = f"v1/tide/forecast-{STATION}.json"
ARCHIVE = "archive/tide/forecast/"
PRESTO, CALENDAR = f"v1/tide/presto-{STATION}.json", f"v1/tide/presto-calendar-{STATION}.json"
FOR_PRESTO = ("name", "latitude", "longitude", "timeZone", "astronomical", "observed", "thresholds")    # not in PATH: 90 days of it


def serve(body):
    """tide-cli reads the feed from a URL. This one is on this machine, so it gets the file just built, not a cached one."""
    class One(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), One)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def engine(feed):
    """Run tide-cli: (its JSON, its report)."""
    srv = serve(feed)
    try:
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "forecast.json")
            env = dict(os.environ, TIDE_JSON=out, TIDE_SURGE_FEED_URL="http://127.0.0.1:%d/surge-feed.json" % srv.server_port)
            p = subprocess.run([os.environ.get("TIDE_CLI", "tide-cli"), STATION, "MLLW", str(HOURS)], env=env, timeout=240,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            if p.returncode:
                raise RuntimeError("tide-cli failed: " + p.stdout[-1500:])
            with open(out) as f:
                return json.load(f), p.stdout
    finally:
        srv.shutdown()
        srv.server_close()


def check(f, now):
    t = [p[0] for p in f["total"]]
    if f["station"] != STATION or f["datum"] != "MLLW":
        raise ValueError("not the station and datum asked for")
    if abs(f["issued"] - now) > 1800 or t[0] > now + 3600 or t[-1] < now + (HOURS - 24) * 3600:
        raise ValueError("forecast doesn't cover its 90 days")
    if not all(-3 < p[1] < 5 for p in f["total"]) or len(f["events"]) < 300:     # ~3.9 highs and lows a day
        raise ValueError("implausible forecast")


def week(f):
    """What scoring needs: the first 7 days, on the hour (the engine steps 10 minutes from the moment it ran)."""
    start = int(f["issued"]) // 3600 * 3600 + 3600
    t, v = zip(*f["total"])
    total = [round(float(x), 3) for x in np.interp([start + h * 3600 for h in range(KEEP_H)], t, v)]
    return {"issued": int(f["issued"]), "surge_from": f["surge_from"], "start": start, "total": total,
            "events": [[int(e["t"]), e["kind"], e["total"], e["sigma"]] for e in f["events"]
                       if f["issued"] < e["t"] <= f["issued"] + KEEP_H * 3600]}


def pack(x):
    return json.dumps(x, separators=(",", ":"), allow_nan=False).encode()


def presto(f, last):
    """The two files for the Presto. last: the calendar published before, for the highs and lows tide-cli can't see any more."""
    snap = snapshot.build(tidecal.trim(f, KEEP_H))
    cal, _ = tidecal.build(f, tidecal.turns(json.loads(last)) if last else [])
    n = len(snap["total"])
    if not (n == len(snap["astro"]) == len(snap["surge"]) == len(snap["sigma"]) and n > (KEEP_H + 23) * 6
            and all(-300 < v < 500 for v in snap["total"] + snap["astro"]) and len(cal["days"]) == 94):
        raise ValueError("implausible files for the Presto")
    return {PRESTO: pack(snap), CALENDAR: pack(cal)}


def build(store, now):
    f, report = engine(store.get(surge.PATH))
    f["surge_from"] = "feed" if "from the Golden Gate model" in report else "device"
    if f["surge_from"] == "device":
        print("forecast: the surge feed was not used", flush=True)
    check(f, now)
    files = {PATH: pack({k: v for k, v in f.items() if k not in FOR_PRESTO})}
    try:
        files.update(presto(f, store.get(CALENDAR)))
    except Exception:                       # the forecast itself is fine: publish it, and leave the Presto its last files
        print("forecast: no files for the Presto", flush=True)
        traceback.print_exc()
    if int(now) // 3600 % 3 == 0:
        files[time.strftime(ARCHIVE + "%Y/%m/%Y-%m-%dT%HZ.json", time.gmtime(now))] = pack(week(f))
    return files, f["issued"]


JOB = Job("forecast", "San Francisco water level, highs and lows for 90 days, hourly", build, every_s=3600)
