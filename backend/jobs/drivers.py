"""What is pushing San Francisco's water above or below the tide table: now, over the past 90 days and for the next 7,
split into causes. The split was fitted on 1980-2025 (research/tide-models/scripts/export_drivers.py).

v1/tide/drivers-9414290.json: metres, Unix seconds
  station, issued, unit
  now       t (the hour), total, parts {id: value}
  hourly    start, step 3600, observed_until, total [...], parts {id: [...]}: 14 days back to 7 days ahead, 505 values
  daily     start, step 86400, total, parts: means of the last 90 whole days in San Francisco's current UTC offset
  context   pressure_hpa, wind_u, wind_v (m/s, towards east and north) just outside the Golden Gate, not smoothed, on the
            hours of "hourly"; nino34, nino12 (deg C above 1991-2020, week centred on nino_week, YYYY-MM-DD); outflow_m3s
            (Delta inflow, latest day)
  sigma     {id: 1 sd of that part now}, from refits on resampled years. It says how well the cause is told apart; it is
            not a forecast error
  notes     [...] what was held, filled in or replaced in this run; empty when nothing was
Parts add up to total in every step:
  sealevel  1.94 mm a year since the tide table's epoch (1983-2001)
  ocean     El Niño (weekly index, 15 and 60 days before) and the coast-wide signal: what San Diego, Los Angeles and Port
            San Luis show beyond their own weather
  river, wind, pressure
  other     the rest
Every level is a 25-h mean centred on its hour, as in the fit, so the daily tide's own errors are out of it. Total is
observed - NOAA tide up to observed_until, then the published forecast - NOAA tide; smoothing runs across the two, so the
last 12 observed hours already lean on the forecast and there is no step. Where the gauge has a gap of over half a day,
total and other are null. The coast-wide signal is held from 12 h before the southern gauges' last reading."""
import json, os, sys, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import numpy as np
from . import forecast
from .base import ROOT, Job
sys.path.append(os.path.join(ROOT, "research", "tide-models", "scripts"))

PATH = f"v1/tide/drivers-{forecast.STATION}.json"
NINO = "https://www.cpc.ncep.noaa.gov/data/indices/wksst9120.for"
IDS = ("sealevel", "ocean", "river", "wind", "pressure", "other")
BACK_H, AHEAD_H, DAYS = 14 * 24, 7 * 24, 90
GAUGE_DAYS = DAYS + 5           # two days of lags, the smoothing and the start of a local day
WARM_H = 15 * 24                # the wind's memory starts from the mean of this,
WEATHER_DAYS = GAUGE_DAYS + 70  # and has forgotten it (1%) by the first day shown
HELD_DAYS = {"gauges": 3, "river": 10, "nino": 45}      # an input older than this: no new file


def coops(product, code, a, b, **extra):
    """One request; None if NOAA has nothing. Spaced out: it blocks an address that sends bursts."""
    from surge_feed import coops_csv, parse_coops_csv
    s = parse_coops_csv(coops_csv(product, code, a, b, **extra), {"predictions": "Prediction"}.get(product, "Water Level"))
    time.sleep(.8)
    return None if s is None else s.dropna()


def residual(code, now, index, end):
    """(observed - NOAA tide, NOAA tide), hourly: surge_feed.fetch_coops with 6-minute data only after the verified hours."""
    from surge_feed import coops_frame
    a = now - timedelta(days=GAUGE_DAYS)
    obs = coops("hourly_height", code, a, now)
    six, d = [], a if obs is None or obs.empty else obs.index[-1].to_pydatetime()
    while d < now:
        six.append(coops("water_level", code, d, min(d + timedelta(days=30), now)))
        d += timedelta(days=30)
    pred = coops("predictions", code, a, end, interval="h")
    some = lambda x: [s for s in x if s is not None and len(s)]
    f = coops_frame(code, some([obs]), some(six), some([pred]), index)
    return f[f"res_{code}"], f[f"tide_{code}"]


def weather(now, index, notes):
    """Hourly pressure and wind at the split's points: ERA5, then the forecast model's own hours. Two requests."""
    from surge_feed import (ERA5_LAG_DAYS, ERA5_POINTS, ERA5_VARS, NWP_MODELS, hourly_json_frame, http_get, met_point_frame,
                            om_host)
    from tide_drivers import POINTS
    import pandas as pd
    where = {k: ",".join(str(ERA5_POINTS[p][i]) for p in POINTS) for i, k in enumerate(("latitude", "longitude"))}

    def fetch(kind, path, **q):
        p = {**where, "hourly": ",".join(ERA5_VARS), "cell_selection": "sea", "wind_speed_unit": "ms", "timezone": "GMT", **q}
        if os.environ.get("OPEN_METEO_API_KEY"):
            p["apikey"] = os.environ["OPEN_METEO_API_KEY"]
        got = json.loads(http_get(om_host(kind) + path, p, retries=3, backoff=5))
        if not isinstance(got, list) or len(got) != len(POINTS):
            raise RuntimeError(f"Open-Meteo {kind}: {str(got)[:200]}")
        return [hourly_json_frame([g["hourly"]]).dropna() for g in got]
    era = fetch("archive", "/v1/archive", models="era5", start_date=f"{index[0]:%Y-%m-%d}",
                end_date=f"{now - timedelta(days=ERA5_LAG_DAYS):%Y-%m-%d}")
    for i, (name, model) in enumerate(NWP_MODELS.items()):
        try:
            ahead, out = fetch("forecast", "/v1/forecast", models=model, past_days=14, forecast_days=9), {}
            for q, e, f in zip(POINTS, era, ahead):
                out.update(met_point_frame(q, pd.concat([e, f[f.index > e.index[-1]]]), index))
            out = pd.DataFrame(out, index=index).interpolate(limit=3, limit_area="inside")
            if out.isna().any().any():
                raise ValueError("the weather has gaps")
            if i:
                notes.append(f"Weather from {name.upper()}: the usual model was not available.")
            return out
        except Exception:
            if i == len(NWP_MODELS) - 1:
                raise


def river(now, index, notes):
    """Delta inflow, m3/s: the sum of two daily gauges, each held after its last day."""
    from surge_feed import flow_hourly, http_get, usgs_json_series
    total = 0
    for site, param, name in (("11447650", "72137", "Sacramento"), ("11303500", "00060", "San Joaquin")):
        s = usgs_json_series(json.loads(http_get("https://waterservices.usgs.gov/nwis/dv/", {
            "format": "json", "sites": site, "parameterCd": param, "siteStatus": "all", "startDT": f"{index[0] - timedelta(days=15):%Y-%m-%d}",
            "endDT": f"{now:%Y-%m-%d}"}, retries=3))).dropna()
        total = total + held(flow_hourly(s, index), s.index[-1] if len(s) else None, now, f"{name} River flow", "river", 4, notes)
    return total


def held(s, last, now, what, kind, note_days, notes):
    """s with its last value held, if that is recent enough."""
    age = (now - last).total_seconds() / 86400 if last is not None else 1e9
    if age > HELD_DAYS[kind]:
        raise ValueError(f"{what}: nothing newer than {last}")
    if age > note_days:
        notes.append(f"{what}: last value from {last:%Y-%m-%d}, held.")
    s = s.ffill()
    if s.isna().to_numpy().any():
        raise ValueError(f"{what}: starts too late")
    return s


def nino_weeks(text):
    """CPC's weekly table: anomalies in the El Niño 1+2 and 3.4 regions. Columns touch when a value is negative."""
    import pandas as pd
    rows = {}
    for line in text.splitlines():
        try:
            t = datetime.strptime(line[1:10], "%d%b%Y").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        v = [float(x) for x in line[10:].replace("-", " -").split()]
        if len(v) == 8:
            rows[t] = (v[1], v[5])
    return pd.DataFrame(rows.values(), index=pd.DatetimeIndex(list(rows)), columns=["n12", "n34"]).sort_index()


def nino_hourly(w, now, index, notes):
    """Monthly means, as the split was fitted on, but running ones: 5 weeks centred on each week."""
    w = w[w.index >= index[0] - timedelta(days=60)]
    if len(w) < 10 or not (w.abs() < 8).all().all():
        raise ValueError("El Niño table is implausible")
    m = w.rolling(5, center=True, min_periods=3).mean()
    m = m.reindex(m.index.union(index)).interpolate("time").reindex(index)
    return held(m, w.index[-1], now, "El Niño index", "nino", 21, notes)


def southern(split, res, now, notes):
    """(smoothed southern gauges without gaps, the last hour they are good for)."""
    import pandas as pd
    from tide_drivers import GAUGES, smooth
    names = {"sd": "San Diego", "la": "Los Angeles", "psl": "Port San Luis"}
    seen = {g: s.last_valid_index() for g, s in res.items()}
    newest = max((t for t in seen.values() if t is not None), default=None)
    if newest is None or now - newest > timedelta(days=HELD_DAYS["gauges"]):
        raise ValueError("no recent reading at the southern gauges")
    end = newest - timedelta(hours=12)
    s = pd.DataFrame({g: smooth(res[g]).interpolate(limit=24, limit_area="inside") for g in GAUGES})[:end]
    s = s[now - timedelta(days=GAUGE_DAYS - 1):]
    for g in GAUGES:
        n = int(s[g].isna().sum())
        if n:
            notes.append(f"{names[g]}: {n} h without readings, estimated from the other southern gauges.")
    s = split.fill(s)
    if s.isna().any().any():
        raise ValueError("the southern gauges share a gap")
    if now - newest > timedelta(hours=24):
        notes.append(f"Coast-wide ocean signal held since {end:%Y-%m-%d %H:%M} UTC.")
    return s, end


def ahead(f, tide, now):
    """The published forecast above the tide table, on the hours it covers."""
    import pandas as pd
    if now.timestamp() - f["issued"] > 6 * 3600:
        raise ValueError("the published forecast is old")
    t, v = zip(*f["total"])
    x = tide.index.as_unit("s").asi8
    return pd.Series(np.where((x >= t[0]) & (x <= t[-1]), np.interp(x, t, v), np.nan), tide.index) - tide


def split_up(split, met, nino, res, tide, f, now, notes):
    """Everything on the hours of met: (total, {id: part} but "other", {id: sd now}, last observed hour)."""
    import pandas as pd
    from tide_drivers import inputs, smooth, years
    sf = res["sf"]
    last = sf[:now].last_valid_index()
    if last is None or now - last > timedelta(hours=6):
        raise ValueError("San Francisco has no recent reading")
    total = smooth(sf[:last].reindex(sf.index).combine_first(ahead(f, tide, now)[last + timedelta(hours=1):]))
    if f["surge_from"] != "feed":
        notes.append("The forecast ahead is the app's simpler one: the Golden Gate model was not available.")
    south, end = southern(split, {g: s for g, s in res.items() if g != "sf"}, now, notes)
    x = inputs(met, nino, south.reindex(met.index), split.clim, WARM_H)
    p = {g: split.part(x, g) for g in ("nino", "coast", "river", "wind", "pressure")}
    ocean = p["nino"] + p["coast"].where(met.index <= end).ffill()
    parts = {"sealevel": split.sealevel(met.index), "ocean": ocean, "river": p["river"], "wind": p["wind"], "pressure": p["pressure"]}
    here = min(end, now)
    d = {g: split.draws(x, g, here if g == "coast" else now) for g in p}
    d = {"ocean": d["nino"] + d["coast"], **{g: d[g] for g in ("river", "wind", "pressure")}}
    sd = {g: float(np.std(v)) for g, v in d.items()}
    sd["sealevel"] = split.m["sealevel"]["sd"] * float(years(pd.DatetimeIndex([now]))[0])
    sd["other"] = float(np.hypot(np.std(sum(d.values())), sd["sealevel"]))      # it takes up what the others get wrong
    return total, parts, sd, last


def table(total, parts):
    """Rounded, with "other" as what is left, so that the parts add up."""
    num = lambda v: round(float(v), 4) if np.isfinite(v) else None
    total, parts = [num(v) for v in total], {g: [num(v) for v in parts[g]] for g in IDS if g != "other"}
    if any(v is None for p in parts.values() for v in p):
        raise ValueError("a part has gaps")
    parts["other"] = [None if v is None else round(v - sum(x), 4) for v, *x in zip(total, *parts.values())]
    return {"total": total, "parts": parts}


def body(total, parts, sd, last, met, weeks, flow, now, issued, notes):
    import pandas as pd
    t = int(now.timestamp())
    hours = pd.date_range(now - timedelta(hours=BACK_H), now + timedelta(hours=AHEAD_H), freq="h")
    offset = int(now.astimezone(ZoneInfo("America/Los_Angeles")).utcoffset().total_seconds())
    day0 = (t + offset) // 86400 * 86400 - offset - DAYS * 86400
    day = lambda s: s[pd.Timestamp(day0, unit="s", tz="UTC"):][:DAYS * 24].to_numpy().reshape(DAYS, 24)

    def means(s):
        d = day(s)
        n = np.isfinite(d).sum(1)
        return np.where(n >= 12, np.nansum(d, 1) / np.maximum(n, 1), np.nan)
    hourly = table(total.reindex(hours), {g: p.reindex(hours) for g, p in parts.items()})
    daily = table(means(total), {g: means(p) for g, p in parts.items()})
    if None in hourly["total"][BACK_H:] or max(abs(v) for v in hourly["total"] if v is not None) > 2:
        raise ValueError("implausible or incomplete total")
    if None in hourly["total"] + daily["total"]:
        notes.append("San Francisco's gauge has gaps: no total there.")
    one = lambda c: [round(float(v), 1) for v in met[c].reindex(hours)]
    return {"station": forecast.STATION, "issued": int(issued), "unit": "m",
            "now": {"t": t, "total": hourly["total"][BACK_H], "parts": {g: v[BACK_H] for g, v in hourly["parts"].items()}},
            "hourly": {"start": t - BACK_H * 3600, "step": 3600, "observed_until": int(last.timestamp()), **hourly},
            "daily": {"start": day0, "step": 86400, **daily},
            "context": {"pressure_hpa": one("gg_p"), "wind_u": one("gg_u"), "wind_v": one("gg_v"),
                        "nino34": float(weeks.n34.iloc[-1]), "nino12": float(weeks.n12.iloc[-1]),
                        "nino_week": f"{weeks.index[-1]:%Y-%m-%d}", "outflow_m3s": round(float(flow[now]))},
            "sigma": {g: round(sd[g], 4) for g in IDS}, "notes": notes}


def build(store, now):
    import pandas as pd
    from surge_feed import http_get
    from tide_drivers import GAUGES, Split
    raw = store.get(forecast.PATH)
    if not raw:
        raise ValueError("no published forecast yet")
    f, issued, notes = json.loads(raw), now, []
    now = datetime.fromtimestamp(int(now) // 3600 * 3600, timezone.utc)
    index = pd.date_range((now - timedelta(days=WEATHER_DAYS)).replace(hour=0), now + timedelta(hours=AHEAD_H + 13), freq="h")
    weeks = nino_weeks(http_get(NINO, retries=3).decode())
    nino = nino_hourly(weeks, now, index, notes)
    met = weather(now, index, notes)
    met["flow"] = river(now, index, notes)
    sf, tide = residual(forecast.STATION, now, index, index[-1] + timedelta(days=1))
    res = {"sf": sf}
    for g, code in GAUGES.items():
        try:
            res[g] = residual(code, now, index, now)[0]
        except Exception as e:                          # the other gauges can stand in, with a note
            print(f"drivers: gauge {code}: {e}", flush=True)
            res[g] = pd.Series(np.nan, index)
    total, parts, sd, last = split_up(Split(), met, nino, res, tide, f, now, notes)
    return {PATH: forecast.pack(body(total, parts, sd, last, met, weeks, met["flow"], now, issued, notes))}, last.timestamp()


JOB = Job("drivers", "What pushes San Francisco's water above or below the tide table, by cause, every 3 h", build, every_s=3 * 3600)
