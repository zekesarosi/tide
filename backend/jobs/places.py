"""Point forecasts for the weather displays, read as published from NOAA's National Blend of Models (NBM, 2.5 km), which
NOAA has already corrected against observations. Nothing is adjusted or worked out here: only units change.

v1/weather/forecast.json, per place, one value per 3 h from `t0`: temp °F, wind and gust mph, snow_level ft; and per 6 h
ending at `t0` + 3 h + 6 h * i: rain (all precipitation, as water) and snow, inches, and pop, % chance of 0.01 inch or more.
Null where NBM gives nothing. Each run is archived."""
import json, re, time
from concurrent.futures import ThreadPoolExecutor
from .base import Job, get

S3 = "https://noaa-nbm-grib2-pds.s3.amazonaws.com/"
LAST_H = 120
PLACES = {"Ward ridge": (39.150, -120.250), "Siberia ridge": (39.180, -120.270), "Alpine Meadows base": (39.164, -120.239),
          "Page Meadows": (39.151, -120.190),
          "Truckee": (39.320, -120.140), "Middle Peak": (37.930, -122.590),
          "Mill Valley": (37.906, -122.545), "San Rafael": (37.974, -122.531),
          "Novato": (38.107, -122.570), "Stinson Beach": (37.900, -122.644)}
F, MPH, FT = (lambda v: round(v * 1.8 - 459.67)), (lambda v: round(v * 2.236936)), (lambda v: round(v * 3.28084))
NOW = {("TMP", "2 m above ground"): ("temp", F), ("WIND", "10 m above ground"): ("wind", MPH), ("GUST", "10 m above ground"): ("gust", MPH),
       ("SNOWLVL", "0 m above mean sea level"): ("snow_level", FT)}
SUMS = {("APCP", ""): ("rain", lambda v: round(v / 25.4, 2)), ("ASNOW", ""): ("snow", lambda v: round(v / .0254, 1)),
        ("APCP", "prob >0.254"): ("pop", round)}


def url(cycle, h):
    return S3 + time.strftime("blend.%Y%m%d/%H/core/blend.t%Hz.core.f", time.gmtime(cycle)) + "%03d.co.grib2" % h


def newest(now):
    for back in range(5):
        c = int(now // 21600 - back) * 21600
        try:
            get(url(c, LAST_H) + ".idx", tries=1)
            return c
        except OSError:
            pass
    raise OSError("no complete NBM run in the last day")


def pick(idx, h):
    """{name: (first byte, last byte)} of the fields we want, from a file's index."""
    lines = [x.split(":") for x in idx.splitlines() if x]
    out = {}
    for i, x in enumerate(lines):
        what, level, when, kind = x[3], x[4], x[5], x[6].strip()
        k = None
        if when == f"{h} hour fcst" and not kind:
            k = NOW.get((what, level))
        elif level == "surface" and (m := re.fullmatch(r"(\d+)-(\d+) (hour|day) acc fcst", when)):
            u = 24 if m[3] == "day" else 1
            if (int(m[1]) * u, int(m[2]) * u) == (h - 6, h):
                k = SUMS.get((what, kind))
        if k and k[0] not in out:
            out[k[0]] = (int(x[1]), int(lines[i + 1][1]) - 1 if i + 1 < len(lines) else "")
    want = {n for n, _ in NOW.values()} | ({n for n, _ in SUMS.values()} if h % 6 == 0 else set())
    if set(out) != want:
        raise ValueError(f"f{h:03d}: missing {sorted(want - set(out))}")
    return out


CONV = {n: f for n, f in [*NOW.values(), *SUMS.values()]}
cells = {}                      # {grid: index of each place's cell}: finding them is slow, and the grid doesn't change


def unfold(i, nx, alternate):
    """Where a cell's value is in the message. NBM stores every other row from east to west; eccodes' search ignores that."""
    row, col = divmod(i, nx)
    return row * nx + nx - 1 - col if alternate and row % 2 else i


def values(msg, conv):
    import eccodes as e
    h = e.codes_new_from_message(msg)
    try:
        g = tuple(e.codes_get(h, k) for k in ("Nx", "Ny", "latitudeOfFirstGridPoint", "longitudeOfFirstGridPoint"))
        if g not in cells:
            at = [e.codes_grib_find_nearest(h, *p)[0] for p in PLACES.values()]
            if max(a.distance for a in at) > 3:
                raise ValueError("a place is outside the NBM grid")
            alt = e.codes_get(h, "alternativeRowScanning")
            cells[g] = [unfold(a.index, g[0], alt) for a in at]
        e.codes_set(h, "missingValue", 1e20)
        a = e.codes_get_values(h)
        return [None if a[i] > 1e19 else conv(float(a[i])) for i in cells[g]]
    finally:
        e.codes_release(h)


def step(cycle, h):
    u = url(cycle, h)
    out = {}
    for n, (a, b) in pick(get(u + ".idx").decode(), h).items():
        body = get(u, {"Range": f"bytes={a}-{b}"})
        if body[:4] != b"GRIB" or body[-4:] != b"7777":
            raise OSError("short read")
        out[n] = values(body, CONV[n])
    return out


def build(store, now):
    c = newest(now)
    hours = range(3, LAST_H + 1, 3)
    first = step(c, 3)                              # alone, so the cells are looked up once
    with ThreadPoolExecutor(6) as ex:
        s = [first, *ex.map(lambda h: step(c, h), hours[1:])]
    places = {}
    for i, (name, (la, lo)) in enumerate(PLACES.items()):
        p = {n: [x[n][i] for x in s] for n, _ in NOW.values()}
        p |= {n: [x[n][i] for h, x in zip(hours, s) if h % 6 == 0] for n, _ in SUMS.values()}
        if any(v is None or not -60 < v < 135 for v in p["temp"]):
            raise ValueError(f"{name}: temperature missing or impossible")
        places[name] = {"lat": la, "lon": lo, **p}
    js = json.dumps({"source": "NOAA National Blend of Models", "run": c, "t0": c + 3 * 3600, "places": places}, separators=(",", ":")).encode()
    return {"v1/weather/forecast.json": js, time.strftime("archive/weather/forecast/%Y/%m/%dT%HZ.json", time.gmtime(c)): js}, c


JOB = Job("places", "Forecasts for the Sierra and Marin places on the weather displays, 5 days, from each NBM run", build, cycle_h=6, delay_s=2 * 3600)
