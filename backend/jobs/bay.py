"""San Francisco Bay live residual for the tide app: scripts/sfbay/live_residual.py, unchanged (docs/SFBAY.md)."""
import os, struct, tempfile, zlib
from .base import ROOT, Job, script


def build(store, now):
    with tempfile.TemporaryDirectory() as d:
        args = ["scripts/sfbay/live_residual.py", "--out", d, "--workers", os.environ.get("BAY_WORKERS", "4")]
        if os.environ.get("TIDE_CLI"):
            args += ["--tide-cli", os.environ["TIDE_CLI"]]
        script(args, ROOT)
        body = open(os.path.join(d, "sfbay.residual.deflate"), "rb").read()
    return {"v1/tide/sfbay.residual.deflate": body}, cycle(body)


def cycle(body):
    head = struct.unpack_from("<4sHHIIdddI4x", zlib.decompressobj(-15).decompress(body, 48))
    return head[CYCLE_FIELD]


CYCLE_FIELD = 7      # magic, version, frames, nodes, meshID, start, step, cycle, constantsID
JOB = Job("bay", "SF Bay currents and water level correction from NOAA SFBOFS, 4 a day", build, cycle_h=6,
          offset_s=3 * 3600, delay_s=100 * 60)
