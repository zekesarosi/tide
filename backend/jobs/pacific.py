"""Sea surface height over the Pacific from satellite altimeters, for the app's map: every 5th day of the last 90, and the
latest day.

v1/ocean/pacific-ssh.deflate: raw deflate (no zlib header, like the bay file) of
  UInt32 little-endian N, N bytes of UTF-8 JSON, then the frames, Int8, oldest first, width * height bytes each
  header    version 1, source, west and south (centre of the first cell, degrees east and north), step (degrees), width,
            height, unit_m, missing, times [Unix s, one per frame, 00:00 UTC of its day]
  frames    rows south to north, each west to east; metres = value * unit_m, clipped to +-127 units; missing: land, or no data
Days are those divisible by 5 since 1970, so that they stay put from run to run: the gap before the last frame is 1 to 5
days. A day NOAA doesn't have is replaced by a neighbour or left out: go by times.

Source: NOAA CoastWatch, daily, 0.25 degrees, near real time; 2 x 2 cells averaged here. Values are as NOAA gives them,
with no mean taken off. They are relative to the DTU15 mean sea surface (the comment on sla in the dataset's metadata, which
doesn't give its years). DTU's mean sea surfaces average 1993-2012, centred on 1 January 2003 (doi.org/10.5194/essd-15-4065-2023,
section 2). So the values hold the sea-level rise since about 2003, and the season. Another zero than NOAA's tide tables: not to be compared with a tide gauge's surge as they stand."""
import calendar, json, struct, time, urllib.parse, zlib
import numpy as np
from .base import Job, get

PATH = "v1/ocean/pacific-ssh.deflate"
ERDDAP = "https://coastwatch.noaa.gov/erddap/griddap/noaacwBLENDEDsshDaily"
WEST, SOUTH, STEP, W, H = 120, -20, .5, 341, 161        # to 290 east, 60 north
SIDES = ((119.875, 179.875), (-179.875, -69.875))       # the source's grid ends at the date line
UNIT, MISSING = .005, -128
DAY, BACK, EVERY, OLDEST = 86400, 90, 5, 10
BUDGET_S = 300              # for the older days of a first run: what doesn't fit is fetched by the next one
HEAD = {"version": 1, "source": "NOAA CoastWatch blended sea level anomaly", "west": WEST, "south": SOUTH, "step": STEP,
        "width": W, "height": H, "unit_m": UNIT, "missing": MISSING}


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def ask(kind, query):
    return get(f"{ERDDAP}.{kind}?{urllib.parse.quote(query, safe='():,')}", tries=2, timeout=120)


def days(now):
    """The days NOAA has, as Unix times."""
    rows = ask("csv", f"time[({iso(now - (BACK + 2 * OLDEST) * DAY)}):1:(last)]").decode().split()[2:]
    return [calendar.timegm(time.strptime(r, "%Y-%m-%dT%H:%M:%SZ")) for r in rows]


def wanted(have):
    """The days to show: every 5th, or the nearest there is, and the latest."""
    last, out = have[-1], {have[-1]}
    for d in range(-(-(last - BACK * DAY) // (EVERY * DAY)) * EVERY * DAY, last, EVERY * DAY):
        near = min(have, key=lambda t: (abs(t - d), t))
        if abs(near - d) <= 2 * DAY:
            out.add(near)
    return sorted(out)


def fetch(t):
    """One day on the 0.5 degree grid, in units. Two requests."""
    import netCDF4
    sides = []
    for a, b in SIDES:
        with netCDF4.Dataset("day.nc", memory=ask("nc", f"sla[({iso(t)})][({SOUTH - .125}):1:({SOUTH + H * STEP - .375})][({a}):1:({b})]")) as d:
            if int(d["time"][0]) != t or abs(d["latitude"][0] - SOUTH + .125) > .01 or abs(d["longitude"][0] - a) > .01:
                raise ValueError("not the day and place asked for")
            sides.append(np.ma.filled(d["sla"][0].astype(np.float64), np.nan))
    return pack(np.concatenate(sides, axis=1))


def pack(sla):
    q = sla.reshape(H, 2, W, 2).transpose(0, 2, 1, 3).reshape(H, W, 4)
    n = np.isfinite(q).sum(2)
    v = np.where(n > 0, np.nansum(q, 2) / np.maximum(n, 1), np.nan)
    return np.where(n > 0, np.clip(np.nan_to_num(np.round(v / UNIT)), -127, 127), MISSING).astype(np.int8)


def check(f):
    """A fifth of the area is land. The Pacific as a whole stays within decimetres of its mean, and is never flat."""
    v = f[f != MISSING] * UNIT
    if v.size < .6 * f.size:
        raise ValueError(f"mostly missing: {v.size} of {f.size} cells")
    if abs(v.mean()) > .4 or not .03 < v.std() < .4 or (abs(v) > 126 * UNIT).mean() > .05:
        raise ValueError(f"implausible: mean {v.mean():.2f} m, sd {v.std():.2f} m")
    return f


def encode(frames):
    head = json.dumps({**HEAD, "times": sorted(frames)}, separators=(",", ":")).encode()
    z = zlib.compressobj(9, zlib.DEFLATED, -15)
    return z.compress(struct.pack("<I", len(head)) + head + b"".join(frames[t].tobytes() for t in sorted(frames))) + z.flush()


def decode(body):
    """{time: frame} of a published file; nothing if its grid is another."""
    raw = zlib.decompress(body, -15)
    n = 4 + struct.unpack_from("<I", raw)[0]
    head = json.loads(raw[4:n])
    times = head.pop("times")
    if head != HEAD or len(raw) != n + len(times) * W * H:
        return {}
    return dict(zip(times, np.frombuffer(raw, np.int8, offset=n).reshape(-1, H, W)))


def build(store, now):
    have = days(now)
    if not have or not 0 <= now - have[-1] < OLDEST * DAY:
        raise ValueError(f"no recent day: the latest is {iso(have[-1]) if have else None}")
    raw = store.get(PATH)
    try:
        old = decode(raw) if raw else {}
    except (ValueError, KeyError, struct.error, zlib.error) as e:
        print("pacific: the last file can't be read:", e, flush=True)
        old = {}
    if old and max(old) != have[-1]:        # it was fetched the day it came out: once more, now that it has settled
        settling = max(old)
        spare = {settling: old.pop(settling)}
    else:
        spare = {}
    t0, frames = time.monotonic(), {}
    for t in reversed(wanted(have)):        # the latest first: without it there is no new file
        if t in old:
            frames[t] = old[t]
            continue
        try:
            if frames and time.monotonic() - t0 > BUDGET_S:
                raise TimeoutError("out of time")
            frames[t] = check(fetch(t))
        except Exception as e:
            if not frames:
                raise
            print(f"pacific: {iso(t)} left for the next run: {e}", flush=True)
            if t in spare:
                frames[t] = spare[t]
    return {PATH: encode(frames)}, have[-1]


JOB = Job("pacific", "Pacific sea surface height from satellites, 90 days, looked for every 12 h", build, every_s=12 * 3600)
