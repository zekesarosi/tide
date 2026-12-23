"""How good the forecasts really were: those that were issued, as they were issued, against the San Francisco gauge.
(The feed's own "verification" is different: today's model re-run over the past.)

v1/tide/scores.json, heights in metres, errors are forecast - observed:
  window_days, from, to   the issue times scored
  surge   the trained model's 7-day surge forecast (surge.py), at each of "leads" hours after issue and over "all":
          n, rmse, mae, bias, inside80 and inside95 (share of outcomes in the band), and the rmse on the same hours of
          two simple forecasts: "persistence" (the last 3 h of surge, held) and "tide_only" (no surge at all).
          skill = 1 - (rmse / persistence)^2: above 0 is better than persistence
  water   the full forecast (forecast.py): total level at the same leads, and "turns": highs and lows by days ahead,
          with n, rmse and bias of the height and mae_min, bias_min of the time. Only those that used the trained model.
A copy a day is kept in archive/tide/scores/. Readings are NOAA's preliminary 6-minute ones.
Our archive starts with this backend; older issues come from the branch surge-feed-archive, which GitHub's copy fills."""
import io, json, tarfile, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import numpy as np
from . import forecast
from .base import Job, get, get_json

PATH, SURGE = "v1/tide/scores.json", "archive/tide/surge/"
GITHUB = "https://codeload.github.com/zekesarosi/tide/tar.gz/refs/heads/surge-feed-archive"
COOPS = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter?"
DAYS, H = 60, 168
LEADS = (1, 6, 12, 24, 48, 72, 120, 168)


def unix(s):
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def coops(product, a, b, **extra):
    """[(unix time, metres)] from a to b."""
    day = lambda t: time.strftime("%Y%m%d %H:%M", time.gmtime(t))
    got = get_json(COOPS + urllib.parse.urlencode({
        "product": product, "station": forecast.STATION, "begin_date": day(a), "end_date": day(b), "datum": "MLLW",
        "units": "metric", "time_zone": "gmt", "format": "json", "application": "tide_backend", **extra}))
    rows = got.get("data") or got.get("predictions")
    if not rows:
        raise ValueError(f"no {product}: {str(got)[:200]}")
    return [(int(datetime.strptime(r["t"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()), float(r["v"]))
            for r in rows if r["v"] not in ("", None)]


def readings(a, b):
    """{time: level}, every 6 minutes."""
    level = {}
    while a < b:                                        # 31 days at most in one request
        level.update(coops("water_level", a, min(b, a + 30 * 86400)))
        a += 30 * 86400
    return level


def hourly(level):
    """The mean of the 5 readings around each hour, as the model was trained on."""
    out = {}
    for h in {round(t / 3600) * 3600 for t in level}:
        v = [level[h + k * 360] for k in range(-2, 3) if h + k * 360 in level]
        if len(v) >= 3:
            out[h] = sum(v) / len(v)
    return out


def issues(store, now):
    """Surge forecasts issued in the window: {issue time: station part of the feed}. Ours win over GitHub's."""
    out = {}
    def add(body):
        for st in json.loads(body)["stations"].values():
            if now - DAYS * 86400 <= unix(st["issued"]) and len(st["residual"]["p500"]) >= H:
                out[unix(st["issued"])] = st
    try:
        with tarfile.open(fileobj=io.BytesIO(get(GITHUB)), mode="r:gz") as tar:
            for m in tar:
                if m.isfile() and m.name.endswith(".json"):
                    add(tar.extractfile(m).read())
    except (OSError, tarfile.TarError) as e:
        print("scores: GitHub's archive is out of reach:", e, flush=True)
    for body in recent(store, SURGE, now):
        add(body)
    return out


def recent(store, prefix, now):
    """The archived files under prefix whose name's hour is in the window."""
    first = time.strftime("%Y-%m-%dT%H", time.gmtime(now - DAYS * 86400))
    months = sorted({time.strftime("%Y/%m/", time.gmtime(now - d * 86400)) for d in range(DAYS + 1)})
    names = [n for m in months for n in store.list(prefix + m) if n.rsplit("/", 1)[1] >= first]
    with ThreadPoolExecutor(8) as pool:
        return [b for b in pool.map(store.get, names) if b]


def rms(e):
    return float(np.sqrt(np.mean(e ** 2)))


def r4(x):
    return round(float(x), 4)


def by_lead(err, one):
    """one(rows, columns selected) for each lead, and for all of them."""
    out = {}
    for name, cols in [(str(L), [L - 1]) for L in LEADS] + [("all", list(range(H)))]:
        ok = np.isfinite(err[:, cols])
        if ok.any():
            out[name] = {"n": int(ok.sum()), **one(cols, ok)}
    return out


def score_surge(feeds, residual):
    n = len(feeds)
    obs, hold = np.full((n, H), np.nan), np.full((n, 1), np.nan)
    q = {k: np.empty((n, H)) for k in ("p025", "p100", "p500", "p900", "p975")}
    for i, (t, st) in enumerate(sorted(feeds.items())):
        start = unix(st["start"])
        obs[i] = [residual.get(start + k * 3600, np.nan) for k in range(H)]
        for k in q:
            q[k][i] = st["residual"][k][:H]
        last = [v for v in st["observed_residual"]["values"][-3:] if v is not None]
        if last:
            hold[i] = sum(last) / len(last)
    obs[np.isnan(hold[:, 0])] = np.nan                  # every forecast is scored on the same hours
    err = q["p500"] - obs

    def one(c, ok):
        e, o = err[:, c][ok], obs[:, c][ok]
        inside = lambda a, b: r4(np.mean((o >= q[a][:, c][ok]) & (o <= q[b][:, c][ok])))
        p = rms((hold - obs)[:, c][ok])
        return {"rmse": r4(rms(e)), "mae": r4(np.mean(abs(e))), "bias": r4(np.mean(e)), "inside80": inside("p100", "p900"),
                "inside95": inside("p025", "p975"), "persistence": r4(p), "tide_only": r4(rms(o)),
                "skill": round(1 - (rms(e) / p) ** 2, 3) if p else None}
    return by_lead(err, one)


def turn(level, t, kind):
    """The observed high or low nearest a forecast one: (time, height), or None if it can't be told."""
    ts = [int(round(t / 360)) * 360 + k * 360 for k in range(-20, 21)]      # 2 h either side
    v = np.array([level.get(x, np.nan) for x in ts])
    if np.isnan(v).any():
        return None
    s = np.convolve(v, np.ones(5) / 5, "valid")         # half an hour's mean: waves and seiches out
    i = int(np.argmax(s) if kind == "high" else np.argmin(s))
    return None if i in (0, len(s) - 1) else (ts[i + 2], float(s[i]))


def score_water(weeks, level, hours):
    weeks = [w for w in weeks if w["surge_from"] == "feed"]
    if not weeks:
        return {"issues": 0}
    err = np.array([[v - hours.get(w["start"] + k * 3600, np.nan) for k, v in enumerate(w["total"][:H])] for w in weeks])
    seen, days = {}, {}
    for w in weeks:
        for t, kind, total, sigma in w["events"]:
            key = (round(t / 360), kind)
            if key not in seen:
                seen[key] = turn(level, t, kind)
            if seen[key]:
                days.setdefault(int((t - w["issued"]) // 86400) + 1, []).append((total - seen[key][1], (t - seen[key][0]) / 60))
    turns = {}
    for d, x in sorted(days.items()):
        h, m = np.array(x).T
        turns[str(d)] = {"n": len(x), "rmse": r4(rms(h)), "bias": r4(np.mean(h)), "mae_min": round(float(np.mean(abs(m))), 1),
                         "bias_min": round(float(np.mean(m)), 1)}
    return {"issues": len(weeks), "leads": by_lead(err, lambda c, ok: {
        "rmse": r4(rms(err[:, c][ok])), "mae": r4(np.mean(abs(err[:, c][ok]))), "bias": r4(np.mean(err[:, c][ok]))}), "turns": turns}


def build(store, now):
    feeds = issues(store, now)
    if not feeds:
        raise ValueError("no forecast to score")
    first = min(feeds)
    level = readings(first - 3 * 3600, now)
    hours = hourly(level)
    table = dict(coops("predictions", first, now, interval="h"))
    residual = {h: v - table[h] for h, v in hours.items() if h in table}
    s = score_surge(feeds, residual)
    if "all" not in s:
        raise ValueError("no reading to score against")
    iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
    body = forecast.pack({
        "version": 1, "made": iso(now), "station": "noaa-coops:" + forecast.STATION, "window_days": DAYS, "from": iso(first),
        "to": iso(max(feeds)), "observed_to": iso(max(level)), "leads": LEADS, "surge": {"issues": len(feeds), "leads": s},
        "water": score_water([json.loads(b) for b in recent(store, forecast.ARCHIVE, now)], level, hours)})
    return {PATH: body, time.strftime("archive/tide/scores/%Y/%Y-%m-%d.json", time.gmtime(now)): body}, max(level)


JOB = Job("scores", "How the issued surge and water level forecasts compared with the gauge, every 6 h", build, every_s=6 * 3600)
