#!/usr/bin/env python3
"""The shared backend's one program. Something calls `run.py tick` every 15 minutes; it runs whatever is due.

    python3 backend/run.py tick --store out/             run the jobs that are due
    python3 backend/run.py run surge --store gs://NAME   run one job now
    python3 backend/run.py list

A job is due by what was last published, not by the clock, so a missed or failed tick is made up at the next one. A
failed job leaves the last good file in place and is retried after 15, 30, 60, then every 120 minutes. v1/status.json
says when each file was last made. Error text goes to the log only: it can contain a request's URL, and so a key.
"""
import argparse, json, os, sys, time, traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jobs import ALL                                                         # noqa: E402
from store import open_store                                                 # noqa: E402

STATUS = "v1/status.json"
START_BEFORE_S = 300        # don't start another job this long into a tick: the next one has it


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t)) if t else None


def due(job, st, now):
    fails = st.get("fails", 0)
    if fails and now - st.get("tried", 0) < min(120, 15 << min(fails - 1, 3)) * 60 - 60:
        return False
    if job.cycle_h:                                     # follows a model: due when a newer cycle should be out
        c = job.cycle_h * 3600
        newest = (now - job.offset_s - job.delay_s) // c * c + job.offset_s
        if st.get("data", 0) >= newest:
            return False
        # ran, but the source was late and only the older cycle was there: look again in 30 minutes
        return now - st.get("ok", 0) >= 1800 - 60 or st.get("data", 0) < newest - c
    return now - st.get("ok", 0) >= job.every_s - 60


def late(job, st, now):
    return now - st.get("ok", 0) > 2.5 * (job.cycle_h * 3600 or job.every_s)


def run(job, store, status, now):
    st = status.setdefault(job.name, {})
    st["tried"] = int(now)
    t = time.monotonic()
    try:
        if job.private:
            store = open_store(os.environ["PRIVATE_STORE"])
        files, data = job.build(store, now)
        if not files:
            raise ValueError("nothing built")
        for path, body in files.items():
            if path.startswith("v1/"):
                store.put(path, body)
        for path, body in files.items():
            if not path.startswith("v1/"):              # archives, after what the apps wait for
                store.put(path, body, 3600)
        st.update(ok=int(now), data=int(data), fails=0, files=sorted(p for p in files if p.startswith("v1/")))
        print(f"{job.name}: ok in {time.monotonic() - t:.0f} s, data {iso(data)}, "
              + ", ".join(f"{p} {len(b)} B" for p, b in files.items()), flush=True)
        return True
    except Exception:
        st["fails"] = st.get("fails", 0) + 1
        print(f"{job.name}: FAILED after {time.monotonic() - t:.0f} s, {st['fails']} in a row", flush=True)
        traceback.print_exc()
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("tick", "run", "list"))
    ap.add_argument("jobs", nargs="*")
    ap.add_argument("--store", default=os.environ.get("STORE", "out"))
    a = ap.parse_args(argv)
    if a.what == "list":
        for j in ALL:
            print(f"{j.name:10} {j.about}")
        return 0
    store = open_store(a.store)
    raw = store.get(STATUS)
    status = {n: s.get("_", {}) for n, s in json.loads(raw)["jobs"].items()} if raw else {}
    t0, tried, good = time.time(), 0, 0
    for job in ALL:
        now = time.time()
        if a.what == "run" and job.name not in a.jobs or a.what == "tick" and not due(job, status.get(job.name, {}), now):
            continue
        if tried and now - t0 > START_BEFORE_S and a.what == "tick":
            print("out of time, left for the next tick:", job.name)
            break
        tried += 1
        good += run(job, store, status, now)
        now = time.time()
        out = {n: {"made": iso(s.get("ok")), "data": iso(s.get("data")), "late": late(j, s, now), "files": s.get("files", []),
                   "_": s} for j in ALL for n, s in [(j.name, status.get(j.name, {}))]}
        store.put(STATUS, json.dumps({"checked": iso(now), "jobs": out}, indent=1).encode(), 60)
    unhealthy = [j.name for j in ALL if a.what == "tick" and late(j, status.get(j.name, {}), time.time())]
    if unhealthy:
        print("LATE:", ", ".join(unhealthy))
    return 1 if good < tried or unhealthy else 0        # a failed execution is what an alert can watch


if __name__ == "__main__":
    sys.exit(main())
