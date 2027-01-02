"""What a job is, and the small helpers they share."""
import json, os, subprocess, sys, time, urllib.error, urllib.request
from dataclasses import dataclass
from typing import Callable

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
UA = "tide-backend/1"


@dataclass
class Job:
    name: str
    about: str
    build: Callable             # (store, now) -> ({path: bytes}, unix time the data is for)
    every_s: int = 0            # either this,
    cycle_h: int = 0            # or a model that runs every so many hours,
    offset_s: int = 0           # starting this long after midnight UTC,
    delay_s: int = 0            # and is out this long after the cycle
    private: bool = False       # its files go to PRIVATE_STORE, not among the published ones


def get(url, headers=None, tries=3, timeout=40):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})}), timeout=timeout) as f:
                return f.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429 or i == tries - 1:
                raise
        except OSError:
            if i == tries - 1:
                raise
        time.sleep(2 * 3 ** i)


def get_json(url):
    return json.loads(get(url, {"Accept": "application/geo+json, application/json"}))


def script(args, cwd, timeout=540):
    subprocess.run([sys.executable, *args], cwd=cwd, timeout=timeout, check=True, stdout=sys.stderr)
