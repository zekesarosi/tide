"""Forecast radar for the Presto's weather maps: the next 18 hours, hour by hour, from each run of NOAA's HRRR (3 km, hourly),
as it publishes it: reflectivity 1 km above the ground. Nothing is adjusted: a map's cell is read between the four model
cells around it.

v1/weather/radar.bin (little endian):
  "RDF1", u32 bytes in the whole file, u32 unix time of the run, u16 seconds per step, u8 steps, u8 maps, u8 places, 3 bytes 0.
  Step i (from 0) is for run + (i + 1) * seconds per step.
  Per place, 28 bytes: name (20, zero filled), f32 lat, f32 lon. Then, per place, one byte a step: the upper quarter of the
  model's reflectivity within 4 km, so one stray cell doesn't make rain.
  Per map, 28 bytes: name (8, zero filled), u16 columns, u16 rows, i32 west, south, east, north (Web Mercator metres, the map's
  own box). Then, per map, steps + 1 times u32: where in the file each step starts, and where the last one ends.
  Then the steps, each its own zlib stream: rows from north to south, one byte a cell.
A byte is the reflectivity in dBZ, or 0 below 10 (no rain worth drawing), or 255 where the model's grid doesn't reach (only
California's southwest corner, over the ocean). To the nearest 2; California's map in steps of 5, rounded down, a quarter smaller.
The Marin map is a part of the Bay Area one. Smallest maps first: a reader in a hurry can stop there."""
import math, struct, time, zlib
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from .base import Job, get

S3 = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/"
PATH = "v1/weather/radar.bin"
LAST_H = 18
# columns, and the box of apps/weather/maps/views.json in the Presto's repository. About one cell per model cell; California: two.
MAPS = {"bay": (68, (-13735365, 4424653, -13482250, 4677768)), "tahoe": (82, (-13495834, 4553164, -13187448, 4861551)),
        "ca": (240, (-14276061, 3455970, -12351562, 5380469))}
PLACES = {"Mill Valley": (37.906, -122.545), "Alpine Meadows": (39.164, -120.239)}
NEAR_KM = 4
GRID = {"gridType": "lambert", "Nx": 1799, "Ny": 1059, "latitudeOfFirstGridPointInDegrees": 21.138123,
        "longitudeOfFirstGridPointInDegrees": 237.280472, "LoVInDegrees": 262.5, "Latin1InDegrees": 38.5, "Latin2InDegrees": 38.5,
        "DxInMetres": 3000, "DyInMetres": 3000, "iScansNegatively": 0, "jScansPositively": 1, "alternativeRowScanning": 0}
R_MERC, R_HRRR = 6378137.0, 6371229.0


def url(run, h):
    return S3 + time.strftime("hrrr.%Y%m%d/conus/hrrr.t%Hz.wrfsfcf", time.gmtime(run)) + "%02d.grib2" % h


def newest(now):
    for back in range(1, 7):
        c = int(now // 3600 - back) * 3600
        try:
            get(url(c, LAST_H) + ".idx", tries=1)
            return c
        except OSError:
            pass
    raise OSError("no complete HRRR run in the last 6 hours")


def lambert(lat, lon):
    """Columns and rows (from the south) of HRRR's grid."""
    p = math.radians(38.5)
    n = math.sin(p)
    k = R_HRRR * math.cos(p) * math.tan(math.pi / 4 + p / 2) ** n / n
    r0 = k / math.tan(math.pi / 4 + p / 2) ** n

    def xy(la, lo):
        r = k / np.tan(math.pi / 4 + np.radians(la) / 2) ** n
        a = n * np.radians((lo + 97.5 + 180) % 360 - 180)
        return r * np.sin(a), r0 - r * np.cos(a)
    x0, y0 = xy(GRID["latitudeOfFirstGridPointInDegrees"], GRID["longitudeOfFirstGridPointInDegrees"])
    x, y = xy(lat, lon)
    return (x - x0) / 3000, (y - y0) / 3000


def centres(cols, box):
    """Latitudes and longitudes of a map's cells, rows from the north."""
    w, s, e, n = box
    d = (e - w) / cols
    x, y = w + (np.arange(cols) + .5) * d, n - (np.arange(cols) + .5) * d
    return np.meshgrid(np.degrees(2 * np.arctan(np.exp(y / R_MERC)) - math.pi / 2), np.degrees(x / R_MERC), indexing="ij")


def between(a, x, y):
    """Read a between its cells; NaN where it doesn't reach."""
    i, j = (np.clip(np.floor(k).astype(int), 0, n - 2) for k, n in zip((y, x), a.shape))
    v, u = y - i, x - j
    out = (v < 0) | (u < 0) | (v > 1) | (u > 1)
    return np.where(out, np.nan, (a[i, j] * (1 - u) + a[i, j + 1] * u) * (1 - v) + (a[i + 1, j] * (1 - u) + a[i + 1, j + 1] * u) * v)


def code(dbz, five=False):
    out = np.isnan(dbz)
    v = np.where(out, 0, dbz)
    return np.where(out, 255, np.where(v < 10, 0, np.floor(v / 5) * 5 if five else np.rint(v / 2) * 2)).astype(np.uint8)


def decode(msg, run, h):
    """One message as rows from the south, after checking that it is what we asked for."""
    import eccodes as e
    m = e.codes_new_from_message(msg)
    try:
        for k, want in GRID.items():
            got = e.codes_get(m, k)
            if got != want if isinstance(want, str) else abs(float(got) - want) > 1e-4:
                raise ValueError(f"HRRR grid changed: {k} {got}")
        is_ = tuple(e.codes_get(m, k, int) for k in ("discipline", "parameterCategory", "parameterNumber", "level", "dataDate", "dataTime", "endStep"))
        if is_ != (0, 16, 195, 1000, int(time.strftime("%Y%m%d", time.gmtime(run))), int(time.strftime("%H00", time.gmtime(run))), h):
            raise ValueError(f"f{h:02d}: another field than asked for: {is_}")
        if e.codes_get(m, "numberOfMissing"):
            raise ValueError(f"f{h:02d}: holes in the field")
        a = e.codes_get_values(m).reshape(GRID["Ny"], GRID["Nx"]).astype("f4")
    finally:
        e.codes_release(m)
    if not np.isfinite(a).all() or not (-40 <= a.min() <= 0 and a.max() < 85):
        raise ValueError(f"f{h:02d}: reflectivity looks wrong: {a.min()} to {a.max()}")
    return a


def pick(idx, h):
    """(first byte, last byte or '') of the field, from a file's index."""
    lines = idx.splitlines()
    at = [i for i, x in enumerate(lines) if f":REFD:1000 m above ground:{h} hour fcst:" in x]
    if len(at) != 1:
        raise ValueError(f"f{h:02d}: {len(at)} reflectivity fields in the index")
    return int(lines[at[0]].split(":")[1]), int(lines[at[0] + 1].split(":")[1]) - 1 if at[0] + 1 < len(lines) else ""


def step(run, h, at):
    a, b = pick(get(url(run, h) + ".idx").decode(), h)
    body = get(url(run, h), {"Range": f"bytes={a}-{b}"})
    if body[:4] != b"GRIB" or body[-4:] != b"7777" or b and len(body) != b - a + 1:
        raise OSError("short read")
    f = decode(body, run, h)
    return {n: between(f, *xy) for n, xy in at.items()}


def where():
    """Grid positions of every map's cells and of the points around each place."""
    out = {n: lambert(*centres(*m)) for n, m in MAPS.items()}
    dx, dy = np.meshgrid(*2 * [np.arange(-NEAR_KM, NEAR_KM + 1) / 3])
    near = np.hypot(dx, dy) <= NEAR_KM / 3 + 1e-9
    for n, p in PLACES.items():
        x, y = lambert(*p)
        out[n] = x + dx[near], y + dy[near]
    return out


def pack(run, maps, places):
    """maps: {name: steps x rows x columns, dBZ}, places: {name: dBZ per step}"""
    steps = len(next(iter(maps.values())))
    out = [b"".join(struct.pack("<20sff", n.encode(), *PLACES[n]) for n in places), b"".join(code(np.array(v)).tobytes() for v in places.values()),
           b"".join(struct.pack("<8sHH4i", n.encode(), a.shape[2], a.shape[1], *MAPS[n][1]) for n, a in maps.items())]
    z = [[zlib.compress(code(s, n == "ca").tobytes(), 9) for s in a] for n, a in maps.items()]
    o = 20 + sum(map(len, out)) + 4 * len(z) * (steps + 1)
    for m in z:
        ends = np.cumsum([o] + [len(s) for s in m])
        out.append(ends.astype("<u4").tobytes())
        o = int(ends[-1])
    body = b"".join(out + [s for m in z for s in m])
    if o != 20 + len(body):
        raise ValueError("the offsets don't add up")
    return struct.pack("<4sIIHBBB3x", b"RDF1", o, run, 3600, steps, len(maps), len(places)) + body


def build(store, now):
    run, at = newest(now), where()
    with ThreadPoolExecutor(4) as ex:
        s = list(ex.map(lambda h: step(run, h, at), range(1, LAST_H + 1)))
    maps = {n: np.stack([x[n] for x in s]) for n in MAPS}
    for n, most in (("bay", 0), ("tahoe", 0), ("ca", .2)):
        if np.isnan(maps[n]).mean() > most:
            raise ValueError(f"{n}: the model's grid doesn't cover the map")
    places = {n: [float(np.percentile(x[n], 75)) for x in s] for n in PLACES}
    return {PATH: pack(run, maps, places)}, run


JOB = Job("radar", "Forecast radar for the weather maps, 18 hours, from each HRRR run", build, cycle_h=1, delay_s=90 * 60)
