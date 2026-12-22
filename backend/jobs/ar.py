"""Atmospheric rivers over the East Pacific: water vapour transport (IVT, kg/m/s) worked out from NOAA's GFS.

v1/weather/ar.bin (little endian): "ARG1", u16 columns, u16 rows, u16 steps, u16 hours per step, f32 west lon, f32 north
lat, f32 degrees per cell, f32 IVT per count, u32 unix time of step 0; then zlib of rows from north to south, one byte a
cell, step after step. v1/weather/ar.json: IVT series and our estimate of the AR scale (Ralph et al. 2019) at coast points.
One model run, 6-hourly: an estimate, not an official AR forecast."""
import json, struct, time, zlib
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from .base import Job, get

S3 = "https://noaa-gfs-bdp-pds.s3.amazonaws.com/"
WEST, EAST, NORTH, SOUTH, STEP_H, LAST_H, SCALE = -180, -110, 60, 15, 6, 168, 8
LEVELS = (1000, 950, 925, 900, 850, 800, 700, 600, 500, 400, 300)       # hPa
COAST = {"North Coast": (41, -125), "Bay Area coast": (38, -123), "Central Coast": (35, -121), "Southern California": (34, -119),
         "Oregon coast": (45, -124), "Washington coast": (47, -125)}


def key(cycle, h):
    return time.strftime("gfs.%Y%m%d/%H/atmos/gfs.t%Hz.pgrb2.1p00.f", time.gmtime(cycle)) + "%03d" % h


def newest(now):
    for back in range(5):
        c = int(now // 21600 - back) * 21600
        try:
            get(S3 + key(c, LAST_H) + ".idx", tries=1)
            return c
        except OSError:
            pass
    raise OSError("no complete GFS run in the last day")


def decode(msg):
    import eccodes as e
    h = e.codes_new_from_message(msg)
    try:
        ni, nj = e.codes_get(h, "Ni"), e.codes_get(h, "Nj")
        if (ni, nj, e.codes_get(h, "latitudeOfFirstGridPointInDegrees"), e.codes_get(h, "longitudeOfFirstGridPointInDegrees")) != (360, 181, 90, 0):
            raise ValueError("GFS grid changed")
        a = e.codes_get_values(h).reshape(nj, ni)
    finally:
        e.codes_release(h)
    return a[90 - NORTH:91 - SOUTH, WEST % 360:EAST % 360 + 1]


def ivt(q, u, v, ps):
    """Layers by trapezoid from 1000 to 300 hPa, leaving out what lies under the ground. Arrays: level, row, column."""
    p = np.array(LEVELS, float)[:, None, None]
    above = p * 100 <= ps
    fx, fy = q * u * above, q * v * above
    dp = (p[:-1] - p[1:]) * 100
    x, y = (((f[:-1] + f[1:]) / 2 * dp).sum(0) / 9.80665 for f in (fx, fy))
    return np.hypot(x, y)


def step(cycle, h):
    url = S3 + key(cycle, h)
    lines = [x.split(":") for x in get(url + ".idx").decode().splitlines()]
    want = {("PRES", "surface")} | {(n, f"{p} mb") for n in ("SPFH", "UGRD", "VGRD") for p in LEVELS}
    parts = {}
    for i, x in enumerate(lines):
        if (x[3], x[4]) in want and (x[3], x[4]) not in parts and "ave" not in x[5]:
            parts[x[3], x[4]] = (int(x[1]), int(lines[i + 1][1]) - 1)
    if set(parts) != want:
        raise ValueError(f"f{h:03d}: missing {sorted(want - set(parts))[:3]}")
    # read neighbours in one request
    runs = []
    for k, (a, b) in sorted(parts.items(), key=lambda z: z[1]):
        if runs and a == runs[-1][1] + 1:
            runs[-1][1] = b
            runs[-1][2].append((k, a, b))
        else:
            runs.append([a, b, [(k, a, b)]])
    f = {}
    for a, b, items in runs:
        body = get(url, {"Range": f"bytes={a}-{b}"})
        if len(body) != b - a + 1:
            raise OSError("short read")
        for k, x, y in items:
            f[k] = decode(body[x - a:y - a + 1])
    q, u, v = (np.stack([f[n, f"{p} mb"] for p in LEVELS]) for n in ("SPFH", "UGRD", "VGRD"))
    return ivt(q, u, v, f["PRES", "surface"])


def scale(series, step_h=STEP_H):
    """AR events in an IVT series: runs at or over 250 that reach category 1-5. A run that touches the end of the
    forecast is `open`: it may last longer, so it could end up higher."""
    out, i = [], 0
    while i < len(series):
        if series[i] < 250:
            i += 1
            continue
        j = i
        while j < len(series) and series[j] >= 250:
            j += 1
        hours, top = (j - i) * step_h, max(series[i:j])
        cat = min(5, int(top // 250) if top < 1250 else 5)
        cat = min(5, cat + (hours >= 48) - (hours < 24))
        if cat > 0:
            out.append({"from_h": i * step_h, "hours": hours, "peak": round(top), "cat": cat, "open": j == len(series)})
        i = j
    return out


def build(store, now):
    c = newest(now)
    hours = range(0, LAST_H + 1, STEP_H)
    with ThreadPoolExecutor(8) as ex:
        g = np.stack(list(ex.map(lambda h: step(c, h), hours)))
    if not (np.isfinite(g).all() and 300 < g.max() < 3000):
        raise ValueError(f"IVT looks wrong: max {g.max()}")
    n, ny, nx = g.shape
    cells = np.clip(np.rint(g / SCALE), 0, 255).astype(np.uint8)
    body = struct.pack("<4sHHHHffffI", b"ARG1", nx, ny, n, STEP_H, WEST, NORTH, 1, SCALE, c) + zlib.compress(cells.tobytes(), 9)
    pts = {}
    for name, (la, lo) in COAST.items():
        s = [round(float(x)) for x in g[:, NORTH - la, lo - WEST]]
        pts[name] = {"lat": la, "lon": lo, "ivt": s, "ar": scale(s)}
    js = json.dumps({"model": "GFS", "run": c, "step_h": STEP_H, "points": pts}, separators=(",", ":")).encode()
    return {"v1/weather/ar.bin": body, "v1/weather/ar.json": js,
            time.strftime("archive/weather/ar/%Y/%m/%dT%HZ.json", time.gmtime(c)): js}, c


JOB = Job("ar", "Atmospheric river map and coast forecast, 7 days, from each GFS run", build, cycle_h=6, delay_s=5 * 3600)
