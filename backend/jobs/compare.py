"""Another service's San Francisco forecast, kept as it was issued, to compare with ours once the tide has happened.

compare/YYYY-MM-DD/HHMMZ.json.gz in the private store (PRIVATE_STORE), never among the published files: it isn't ours to
publish. COMPARE_URL is the service's API; it is a setting so that it stays out of this repository. Without both settings
the job doesn't exist.
  captured  Unix s;  run  the time of its model run, if it says;  days  how far ahead was asked for
  rows      as the service gives them (feet above MLLW), only the fields in KEEP: every step for 48 h, then on the hour
Each UTC day's first capture keeps 60 days, the others 14."""
import calendar, gzip, json, os, time, urllib.parse
from .base import Job, get

GAUGE = "9414290"
KEEP = ("time", "predictedAstro", "forecastV1", "forecastV2", "forecastV3", "observedActual", "ofsSurgeFt", "outlookFt")
LONG, SHORT, FULL_H = 60, 14, 48


def unix(s):
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"))


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def ask(path, **query):
    """The error must not name the service: deploys print the log in public."""
    try:
        b = get(os.environ["COMPARE_URL"].rstrip("/") + path + ("?" + urllib.parse.urlencode(query) if query else ""),
                {"Accept-Encoding": "gzip"}, timeout=60)
        return json.loads(gzip.decompress(b) if b[:2] == b"\x1f\x8b" else b)
    except Exception as e:
        raise RuntimeError(f"no answer: {type(e).__name__} {getattr(e, 'code', '')}".strip()) from None


def keep(t, now, days):
    """Inside the horizon; past FULL_H only the sample nearest each whole hour."""
    return t <= now + days * 86400 and (t <= now + FULL_H * 3600 or abs(t - round(t / 3600) * 3600) < 180)


def build(store, now):
    folder = time.strftime("compare/%Y-%m-%d/", time.gmtime(now))
    days = SHORT if store.list(folder) else LONG
    got = ask("/water-levels", start=iso(now - 6 * 3600), end=iso(now + days * 86400 + 3600))
    rows = [{k: r[k] for k in KEEP if r.get(k) is not None} for r in got if r.get("stationId") == GAUGE and keep(unix(r["time"]), now, days)]
    ahead = [unix(r["time"]) for r in rows if "forecastV3" in r and unix(r["time"]) > now]
    if not ahead or max(ahead) < now + 7 * 86400:
        raise ValueError("no forecast for the week ahead")
    try:
        run = ask("/forecast").get("time")
    except (RuntimeError, AttributeError):
        run = None                      # nice to have
    body = json.dumps({"captured": now, "run": run, "days": days, "units": "ft MLLW", "rows": rows}, separators=(",", ":"))
    return {folder + time.strftime("%H%MZ.json.gz", time.gmtime(now)): gzip.compress(body.encode(), 9, mtime=0)}, now


JOB = Job("compare", "another service's forecast, kept privately to compare with ours", build, every_s=3 * 3600, private=True)
