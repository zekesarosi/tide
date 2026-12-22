"""Golden Gate surge forecast for the tide app: research/tide-models/scripts/surge_feed.py, unchanged (docs/SURGE_FEED.md).

Its weather comes from Open-Meteo, whose free tier counts requests by address, and cloud addresses are shared: someone
else can use up the day's allowance. If our own run fails, the copy GitHub built is published instead when it is newer."""
import json, os, subprocess, tempfile
from datetime import datetime
from .base import ROOT, Job, get, script

PATH = "v1/tide/surge-feed.json"
SPARE = os.environ.get("SURGE_SPARE_URL", "https://github.com/zekesarosi/tide/releases/download/surge-feed/surge-feed.json")



def issued(body):
    st = next(iter(json.loads(body)["stations"].values()))
    if len(st["residual"]["p500"]) < 168:
        raise ValueError("surge feed is short")
    return datetime.fromisoformat(st["issued"].replace("Z", "+00:00"))


def build(store, now):
    try:
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "surge-feed.json")
            script(["scripts/surge_feed.py", "--out", out], os.path.join(ROOT, "research/tide-models"))
            body = open(out, "rb").read()
    except subprocess.SubprocessError as e:
        print("surge: our run failed:", e, flush=True)
        body, have = get(SPARE), store.get(PATH)
        if have and issued(body) <= issued(have):
            raise
        print("surge: publishing GitHub's newer copy", flush=True)
    t = issued(body)
    return {PATH: body, t.strftime("archive/tide/surge/%Y/%m/%Y-%m-%dT%HZ.json"): body}, t.timestamp()


JOB = Job("surge", "7-day Golden Gate surge forecast, every 3 h", build, every_s=3 * 3600)
