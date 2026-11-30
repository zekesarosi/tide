"""NOAA operational surge guidance at SF: ESTOFS (2020-12 .. 2023-01) and STOFS-2D-Global (2023-01 ..).

Each daily 00z cycle's station file ("points.swl.nc": surge-only water level =
combined minus tide-only run, 6-minute, -6 h .. +180 h) is downloaded from the
NOAA Open Data bucket on AWS, the stations we use are extracted to a small
.npz, and the ~20 MB file is deleted.

    python scripts/fetch_stofs.py
"""
from __future__ import annotations

import concurrent.futures as cf
import re
import tempfile
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import netCDF4
import numpy as np

from common import END_DATE, RAW, http_get

BUCKET = "https://noaa-gestofs-pds.s3.amazonaws.com"
CODES = ["9414290", "9414750", "9415020", "9414863", "9415144", "9413450", "9419750"]
OUT = RAW / "stofs"
OUT.mkdir(parents=True, exist_ok=True)
LOCK = threading.Lock()  # the netCDF C library is not thread-safe


def urls(d: date) -> list[str]:
    s = f"{d:%Y%m%d}"
    return [f"{BUCKET}/stofs_2d_glo.{s}/stofs_2d_glo.t00z.points.swl.nc",
            f"{BUCKET}/estofs.{s}/estofs.t00z.points.swl.nc"]


def parse_base(units: str) -> datetime:
    m = re.search(r"since\s+(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})", units)
    return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}").replace(tzinfo=timezone.utc)


def one(d: date) -> str:
    f = OUT / f"swl_{d:%Y%m%d}.npz"
    if f.exists():
        return "cached"
    for url in urls(d):
        try:
            body = http_get(url, retries=3, timeout=300)
        except Exception:
            continue
        with LOCK, tempfile.NamedTemporaryFile(suffix=".nc", dir=OUT) as tmp:
            tmp.write(body)
            tmp.flush()
            ds = netCDF4.Dataset(tmp.name)
            names = netCDF4.chartostring(ds["station_name"][:])
            base = parse_base(ds["time"].units)
            t = base.timestamp() + np.asarray(ds["time"][:], dtype=float)
            cols, found = [], []
            for code in CODES:
                idx = [i for i, n in enumerate(names) if f" {code} " in f" {n} "]
                if idx:
                    z = ds["zeta"][:, idx[0]]
                    cols.append(np.ma.filled(z.astype(float), np.nan))
                    found.append(code)
            ds.close()
        np.savez_compressed(f, time=t, zeta=np.array(cols), codes=np.array(found), source=url.split("/")[3].split(".")[0])
        return url.split("/")[3]
    f.with_suffix(".missing").touch()
    return "missing"


def main():
    start, end = date(2020, 12, 1), date.fromisoformat(END_DATE)
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    days = [d for d in days if not (OUT / f"swl_{d:%Y%m%d}.missing").exists()]
    with cf.ThreadPoolExecutor(6) as ex:
        for d, r in zip(days, ex.map(one, days)):
            if r != "cached":
                print(d, r, flush=True)


if __name__ == "__main__":
    main()
