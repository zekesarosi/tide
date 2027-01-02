"""python3 -m unittest discover backend/test     (needs numpy; no network)"""
import gzip, json, os, struct, subprocess, sys, tempfile, threading, unittest, urllib.parse, zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np                                      # noqa: E402
import run, store                                       # noqa: E402
from jobs import bay, compare, drivers, forecast, pacific, scores, surge  # noqa: E402
from jobs.base import Job                               # noqa: E402

H = 3600


class Due(unittest.TestCase):
    every = Job("a", "", None, every_s=3 * H)
    model = Job("b", "", None, cycle_h=6, offset_s=3 * H, delay_s=100 * 60)     # like the bay: 03, 09, 15, 21 UTC

    def test_every(self):
        self.assertTrue(run.due(self.every, {}, 1e9))
        self.assertFalse(run.due(self.every, {"ok": 1e9 - 2 * H}, 1e9))
        self.assertTrue(run.due(self.every, {"ok": 1e9 - 3 * H + 5}, 1e9))

    def test_model(self):
        day = 20000 * 86400
        st = {"ok": day + 5 * H, "data": day + 3 * H}
        self.assertFalse(run.due(self.model, st, day + 10 * H))                  # the 09 run isn't out until 10:40
        self.assertTrue(run.due(self.model, st, day + 10 * H + 41 * 60))
        self.assertFalse(run.due(self.model, {"ok": day + 10.7 * H, "data": day + 3 * H}, day + 10.8 * H))   # was late
        self.assertTrue(run.due(self.model, {"ok": day + 10.7 * H, "data": day + 3 * H}, day + 11.3 * H))

    def test_backoff(self):
        for fails, wait in ((1, 15), (2, 30), (3, 60), (4, 120), (9, 120)):
            st = {"fails": fails, "tried": 1e9}
            self.assertFalse(run.due(self.every, st, 1e9 + (wait - 2) * 60))
            self.assertTrue(run.due(self.every, st, 1e9 + wait * 60))


class Tick(unittest.TestCase):
    def test_failure_keeps_the_last_file_and_the_others(self):
        ok = [True]

        def flaky(s, now):
            if not ok[0]:
                raise OSError("https://x.test/?apikey=SECRET")
            return {"v1/a.json": b"good"}, now
        old = run.ALL
        run.ALL = [Job("flaky", "", flaky, every_s=H), Job("fine", "", lambda s, now: ({"v1/b.json": b"b"}, now), every_s=H)]
        try:
            with tempfile.TemporaryDirectory() as d:
                self.assertEqual(run.main(["tick", "--store", d]), 0)
                ok[0] = False
                self.assertEqual(run.main(["run", "flaky", "fine", "--store", d]), 1)
                self.assertEqual(store.Folder(d).get("v1/a.json"), b"good")
                raw = store.Folder(d).get(run.STATUS)
                self.assertNotIn(b"SECRET", raw)
                s = json.loads(raw)["jobs"]
                self.assertEqual((s["flaky"]["_"]["fails"], s["fine"]["_"]["fails"], s["flaky"]["late"]), (1, 0, False))
        finally:
            run.ALL = old


class Fake(BaseHTTPRequestHandler):
    files, broken, tokens = {}, False, 0

    def log_message(self, *a):
        pass

    def reply(self, code, body=b"{}"):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/token":
            Fake.tokens += 1
            return self.reply(200 if self.headers["Metadata-Flavor"] == "Google" else 403, b'{"access_token":"t%d"}' % Fake.tokens)
        if Fake.broken:
            return self.reply(503)
        if self.headers["Authorization"] == "Bearer t1":        # an expired token: the store must fetch another
            return self.reply(401)
        if "/o?" in self.path:                                  # a listing, one name to a page
            q = dict(urllib.parse.parse_qsl(self.path.split("?")[1]))
            names, i = sorted(n for n in Fake.files if n.startswith(q["prefix"])), int(q.get("pageToken", 0))
            page = {"items": [{"name": n} for n in names[i:i + 1]]} if names else {}
            return self.reply(200, json.dumps({**page, **({"nextPageToken": str(i + 1)} if i + 1 < len(names) else {})}).encode())
        name = urllib.parse.unquote(self.path.split("/o/")[1].split("?")[0])
        self.reply(200, Fake.files[name][1]) if name in Fake.files else self.reply(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        b = b"--" + self.headers["Content-Type"].split("boundary=")[1].encode()
        _, meta, data, end = body.split(b)
        meta = json.loads(meta.split(b"\r\n\r\n", 1)[1])
        Fake.files[meta["name"]] = (meta, data.split(b"\r\n\r\n", 1)[1][:-2])
        self.reply(200)


class Cloud(unittest.TestCase):
    def test_bucket(self):
        srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % srv.server_port
        b = store.open_store("gs://feeds/")
        b.API, b.TOKEN = base, base + "/token"
        self.assertIsNone(b.get("v1/none.json"))
        data = bytes(range(256)) * 9 + b"\r\n--tide-backend-part\r\n"
        b.put("v1/tide/x.bin", data)
        self.assertEqual(b.get("v1/tide/x.bin"), data)
        self.assertEqual(Fake.files["v1/tide/x.bin"][0]["cacheControl"], "public, max-age=300")
        b.put("v1/tide/y.json", b"{}")
        self.assertEqual(b.list("v1/tide/"), ["v1/tide/x.bin", "v1/tide/y.json"])
        self.assertEqual(b.list("v2/"), [])
        Fake.broken = True
        with self.assertRaises(OSError):                # an outage is not "no file"
            b.get("v1/tide/x.bin")
        srv.shutdown()


class Feeds(unittest.TestCase):
    def test_surge_learns_only_from_known_misses(self):
        sys.path.append(os.path.join(forecast.ROOT, "research/tide-models/scripts"))
        import surge_feed as f
        iss = np.arange(0, 24 * 100, 6)
        ridge, former = np.zeros((len(iss), f.H)), np.zeros((len(iss), f.H))
        y, prior = np.full((len(iss), f.H), .05), np.full(f.H, .03)
        mean, sigma, _ = f.combine(iss, ridge, former, y, prior)
        self.assertEqual(mean[0].tolist(), [0] * f.H)                       # nothing verified yet
        self.assertTrue((abs(mean[-1] - .05) < .008).all())                 # a steady miss is taken out
        n = 200                                                             # what happens after issue n can't matter
        y2 = np.where(iss[:, None] + f.LEADS > iss[n], 9.0, y)
        again = f.combine(iss, ridge, former, y2, prior)
        self.assertTrue(np.allclose(again[0][n], mean[n]) and np.allclose(again[1][n], sigma[n]))

    def test_surge_spare(self):
        feed = lambda h: json.dumps({"stations": {"x": {"issued": "2026-12-22T%02d:00:00Z" % h, "residual": {"p500": [0] * 168}}}}).encode()
        old = surge.script, surge.get

        def fail(*a):
            raise subprocess.CalledProcessError(1, "x")
        surge.script, surge.get = fail, lambda url: feed(20)
        try:
            with tempfile.TemporaryDirectory() as d:
                s = store.Folder(d)
                self.assertEqual(surge.build(s, 0)[0][surge.PATH], feed(20))
                s.put(surge.PATH, feed(20))
                with self.assertRaises(subprocess.CalledProcessError):      # not newer than ours: a real failure
                    surge.build(s, 0)
        finally:
            surge.script, surge.get = old

    def test_bay_cycle(self):
        z = zlib.compressobj(9, zlib.DEFLATED, -15)
        raw = struct.pack("<4sHHIIdddI4x", b"TRES", 1, 55, 9, 9, 100.0, 3600.0, 21700.0, 3) + bytes(5000)
        self.assertEqual(bay.cycle(z.compress(raw) + z.flush()), 21700.0)


class Tide(unittest.TestCase):
    T0 = 1797984000                                                             # on the hour

    def feed(self, issued, miss=0.0):
        iso = lambda t: scores.time.strftime("%Y-%m-%dT%H:%M:%SZ", scores.time.gmtime(t))
        band = {"p025": -.02, "p100": -.01, "p500": 0, "p900": .01, "p975": .02}
        return {"issued": iso(issued), "start": iso(issued + H), "observed_residual": {"values": [None, .1, .1]},
                "residual": {k: [.3 + miss + v] * 168 for k, v in band.items()}}

    def test_surge_scores(self):
        seen = {self.T0 + k * H: .3 for k in range(1, 25)}                      # a day of readings after the first issue
        s = scores.score_surge({self.T0: self.feed(self.T0, .015), self.T0 + 12 * H: self.feed(self.T0 + 12 * H, -.005)}, seen)
        self.assertEqual({k: v["n"] for k, v in s.items()}, {"1": 2, "6": 2, "12": 2, "24": 1, "all": 36})
        self.assertEqual((s["24"]["bias"], s["24"]["rmse"], s["24"]["inside80"], s["24"]["inside95"]), (.015, .015, 0, 1))
        self.assertEqual((s["1"]["bias"], s["1"]["mae"], s["1"]["inside80"]), (.005, .01, .5))
        self.assertEqual((s["24"]["persistence"], s["24"]["tide_only"], s["24"]["skill"]), (.2, .3, round(1 - (.015 / .2) ** 2, 3)))

    def test_water_scores(self):
        import math
        tide = lambda t: math.cos((t - self.T0) / (12.4 * H) * 2 * math.pi)     # high at T0 + 12.4 h
        level = {t: tide(t) for t in range(self.T0 - H, self.T0 + 30 * H, 360)}
        high = self.T0 + int(12.4 * H)
        w = {"issued": self.T0, "surge_from": "feed", "start": self.T0 + H, "total": [tide(self.T0 + k * H) + .1 for k in range(1, 169)],
             "events": [[high + 720, "high", 1.1, .05], [self.T0 + 100 * H, "low", 0, .05]]}
        s = scores.score_water([w, dict(w, surge_from="device")], level, scores.hourly(level))
        self.assertEqual((s["issues"], s["leads"]["24"]["n"], list(s["turns"])), (1, 1, ["1"]))
        self.assertAlmostEqual(s["leads"]["24"]["bias"], .1, places=2)
        self.assertAlmostEqual(s["turns"]["1"]["bias"], .1, places=2)
        self.assertAlmostEqual(s["turns"]["1"]["bias_min"], 12, delta=6)
        del level[high // 360 * 360]                                            # a gap at the peak: no guess
        self.assertIsNone(scores.turn(level, high, "high"))

    def test_archive_window(self):
        with tempfile.TemporaryDirectory() as d:
            s = store.Folder(d)
            name = lambda days: scores.time.strftime(scores.SURGE + "%Y/%m/%Y-%m-%dT%HZ.json", scores.time.gmtime(self.T0 - days * 86400))
            for days in (0, 30, 59, 61):
                s.put(name(days), b"%d" % days)
            self.assertEqual(scores.recent(s, scores.SURGE, self.T0), [b"59", b"30", b"0"])

    def test_forecast(self):
        """Through a stand-in tide-cli: it must be able to read the feed, and its JSON is published whole."""
        fake = """#!%s
import json, os, sys, urllib.request
try: print("Note: Surge from the Golden Gate model" if urllib.request.urlopen(os.environ["TIDE_SURGE_FEED_URL"]).read() == b"feed" else "?")
except OSError: print("no feed")
t = %d
json.dump({"station": sys.argv[1], "datum": sys.argv[2], "issued": t + 60.5, "extra": 1, "total": [[t + 60.5 + k * 600, 1 + k / 6e4] for k in range(6 * 2160)],
           "events": [{"t": t + 9 + k * 22000, "kind": "high", "total": 1.0, "sigma": 0.1} for k in range(350)]}, open(os.environ["TIDE_JSON"], "w"))
""" % (sys.executable, self.T0)
        old = os.environ.get("TIDE_CLI")
        try:
            with tempfile.TemporaryDirectory() as d:
                os.environ["TIDE_CLI"] = os.path.join(d, "cli")
                with open(os.environ["TIDE_CLI"], "w") as f:
                    f.write(fake)
                os.chmod(os.environ["TIDE_CLI"], 0o755)
                s = store.Folder(d)
                self.assertEqual(json.loads(forecast.build(s, self.T0)[0][forecast.PATH])["surge_from"], "device")
                s.put(surge.PATH, b"feed")
                files, t = forecast.build(s, self.T0)
                f = json.loads(files.pop(forecast.PATH))
                self.assertEqual((f["surge_from"], f["extra"], t), ("feed", 1, self.T0 + 60.5))
                (path, week), = files.items()
                week = json.loads(week)
                self.assertTrue(path.startswith("archive/tide/forecast/2026/12/"))
                self.assertEqual((len(week["total"]), week["start"], week["events"][0][0]), (168, self.T0 + H, self.T0 + 22009))
                self.assertAlmostEqual(week["total"][99], 1 + 100 * 6 / 6e4, places=3)      # its hour, between two steps
                with self.assertRaises(ValueError):                             # an old forecast isn't passed off as new
                    forecast.build(s, self.T0 + 7200)
        finally:
            os.environ.pop("TIDE_CLI")
            if old:
                os.environ["TIDE_CLI"] = old

    def full(self, issued):
        """What tide-cli exports, from a made-up tide: 90 days ahead, 48 h back."""
        import math
        w = 2 * math.pi / (12.4 * H)
        tide = lambda t: 1 + math.cos((t - self.T0) * w)
        grid = [issued + k * 600 for k in range(-288, 6 * 2160)]
        turns = [self.T0 + k * 6.2 * H for k in range(-60, 400)]
        return {"station": "9414290", "name": "San Francisco", "latitude": 37.8, "longitude": -122.47, "timeZone": "America/Los_Angeles",
                "datum": "MLLW", "method": "calibrated", "issued": issued, "thresholds": None,
                "astronomical": [[t, tide(t)] for t in grid], "observed": [[t, tide(t) + .1] for t in grid if t <= issued],
                "total": [[t, tide(t) + .1] for t in grid if t >= issued - 1800],
                "surge": [[issued + k * H, .1, .03] for k in range(2160)],
                "events": [{"t": t, "kind": "high" if tide(t) > 1 else "low", "astro": tide(t), "total": tide(t) + .1, "sigma": .03}
                           for t in turns if issued < t < issued + 2160 * H]}

    def test_presto(self):
        first = forecast.presto(self.full(self.T0), None)
        snap, cal = json.loads(first[forecast.PRESTO]), json.loads(first[forecast.CALENDAR])
        self.assertEqual((snap["v"], snap["id"], snap["utcoff"], snap["issued"]), (1, "noaa-coops:9414290", -8 * H, self.T0))
        self.assertEqual(snap["t0"], self.T0 - 24 * H)
        self.assertGreaterEqual(snap["t0"] + (len(snap["total"]) - 1) * snap["dt"], self.T0 + 167 * H)
        at = (self.T0 - snap["t0"]) // 600 + 6                                   # an hour from now
        self.assertEqual((snap["total"][at] - snap["astro"][at], snap["surge"][at], snap["sigma"][at]), (10, 10, 3))
        self.assertEqual((cal["v"], len(cal["days"])), (1, 94))
        self.assertTrue(all(3 <= len(d[8]) <= 5 for d in cal["days"][3:-1]))     # today and on: whole days
        self.assertLess(max(len(b) for b in first.values()), 25000)             # the board holds each in memory

    def test_presto_keeps_past_turns(self):
        """tide-cli sees two days back: older highs and lows come from the calendar before."""
        last = None
        for day in range(4):
            out = forecast.presto(self.full(self.T0 + day * 24 * H), last)
            alone = forecast.presto(self.full(self.T0 + day * 24 * H), None)
            last = out[forecast.CALENDAR]
        n = lambda b: [len(d[8]) for d in json.loads(b)["days"][:3]]
        self.assertGreater(sum(n(last)), sum(n(alone[forecast.CALENDAR])))
        t = [e[0] for d in json.loads(last)["days"] for e in d[8]]
        self.assertEqual(t, sorted(t))
        self.assertGreater(min(b - a for a, b in zip(t, t[1:])), 5 * H)         # none twice
        self.assertLess(len(last), 25000)                                       # and it doesn't grow

    def test_presto_failure_keeps_the_forecast(self):
        """Something wrong with the Presto's files: the forecast goes out as before, without what was only for them."""
        for f, extra in ((self.full(self.T0), 2), (dict(self.full(self.T0), astronomical=[]), 0)):
            f["events"] = (f["events"] * 2)[:350]
            real, forecast.engine = forecast.engine, lambda feed: (f, "from the Golden Gate model")
            try:
                with tempfile.TemporaryDirectory() as d:
                    files, _ = forecast.build(store.Folder(d), self.T0)
            finally:
                forecast.engine = real
            self.assertEqual(sum(p in files for p in (forecast.PRESTO, forecast.CALENDAR)), extra)
            self.assertFalse(set(json.loads(files[forecast.PATH])) & set(forecast.FOR_PRESTO))


class Drivers(unittest.TestCase):
    """The whole job on made-up answers from every source."""
    NOW = 1797984000 + 1500                                                     # 25 minutes past an hour
    T = NOW // H * H

    def setUp(self):
        sys.path.append(os.path.join(forecast.ROOT, "research/tide-models/scripts"))
        import surge_feed
        self.f, self.real, self.sleep = surge_feed, surge_feed.http_get, drivers.time.sleep
        surge_feed.http_get, drivers.time.sleep = self.answer, lambda s: None    # one time module: surge_feed's too
        self.asked, self.down, self.gap, self.river_end, self.jump = [], set(), {}, self.T - 86400, 0.0

    def tearDown(self):
        self.f.http_get, drivers.time.sleep = self.real, self.sleep

    def level(self, code, t):
        import math
        slow = math.sin(t / (9 * 86400)) * .05
        return .2 + slow + {"9410170": .01, "9410660": .02, "9412110": -.01}.get(code, .03)

    def tide(self, t):
        import math
        return 1 + .8 * math.cos(t / (12.42 * H) * 2 * math.pi)

    def answer(self, url, p=None, **kw):
        import calendar, math
        p = p or {}
        what = p.get("station") or p.get("models") or p.get("sites") or "nino"
        self.asked.append((what, p.get("product")))
        if what in self.down:
            raise RuntimeError("down")
        gm = scores.time.gmtime
        fmt = lambda t, f: scores.time.strftime(f, gm(t))
        day = lambda x, f="%Y-%m-%d": calendar.timegm(scores.time.strptime(x, f))
        if what == "nino":
            wed = self.T // 86400 * 86400 - 6 * 86400
            row = lambda t: " " + fmt(t, "%d%b%Y").upper() + "     20.0-0.5     24.0-0.8     26.0 1.1     28.5 0.6"
            return "\n".join(["  Weekly SST data", *(row(wed - k * 7 * 86400) for k in range(60, -1, -1))]).encode()
        if "station" in p:
            a, b = day(p["begin_date"], "%Y%m%d"), day(p["end_date"], "%Y%m%d") + 86400
            pred, six = p["product"] == "predictions", p["product"] == "water_level"
            if p["product"] == "hourly_height":
                b = min(b, self.T - 40 * 86400)                                 # verified weeks later
            lo, hi = self.gap.get(what, (0, 0))
            rows = [f"{fmt(t, '%Y-%m-%d %H:%M')},{self.tide(t) + (0 if pred else self.level(what, t)):.4f}"
                    for t in range(a, b if pred else min(b, self.NOW), 360 if six else H) if pred or not lo <= t < hi]
            return "\n".join(["Date Time, " + ("Prediction" if pred else "Water Level"), *rows]).encode()
        if "sites" in p:
            days = range(day(p["startDT"]), min(day(p["endDT"]), self.river_end) + 1, 86400)
            return json.dumps({"value": {"timeSeries": [{"values": [{"value": [
                {"dateTime": fmt(t, "%Y-%m-%dT00:00:00"), "value": "9000"} for t in days]}]}]}}).encode()
        t0 = self.T // 86400 * 86400
        a, b = (day(p["start_date"]), day(p["end_date"]) + 86400) if "start_date" in p else (t0 - p["past_days"] * 86400, t0 + p["forecast_days"] * 86400)
        ts = range(a, b, H)
        one = {"time": [fmt(t, "%Y-%m-%dT%H:%M") for t in ts], "pressure_msl": [1016 + 9 * math.sin(t / 2e5) for t in ts],
               "wind_speed_10m": [6 + 4 * math.sin(t / 1.3e5) for t in ts], "wind_direction_10m": [300 + 40 * math.sin(t / 3e5) for t in ts]}
        return json.dumps([{"hourly": one}] * len(p["latitude"].split(","))).encode()

    def run_it(self, **change):
        f = {"issued": self.NOW - 1200, "surge_from": "feed", **change}
        f.setdefault("total", [[f["issued"] + k * 600, self.tide(f["issued"] + k * 600) + self.level("9414290", f["issued"] + k * 600) + self.jump]
                               for k in range(9 * 144)])
        with tempfile.TemporaryDirectory() as d:
            s = store.Folder(d)
            s.put(forecast.PATH, json.dumps(f).encode())
            files, t = drivers.build(s, self.NOW)
        return json.loads(files[drivers.PATH])

    def test_format_and_sum(self):
        d = self.run_it()
        self.assertEqual((d["station"], d["issued"], d["unit"], d["notes"]), ("9414290", self.NOW, "m", []))
        h, day = d["hourly"], d["daily"]
        self.assertEqual((h["start"], h["observed_until"], d["now"]["t"]), (self.T - 14 * 86400, self.T, self.T))
        self.assertEqual(day["start"] % 86400, 8 * H)                           # midnight in San Francisco
        self.assertTrue(0 <= self.T - (day["start"] + 90 * 86400) < 86400)
        for x, n in ((h, 505), (day, 90), ({"total": [d["now"]["total"]], "parts": {k: [v] for k, v in d["now"]["parts"].items()}}, 1)):
            self.assertEqual((len(x["total"]), {len(v) for v in x["parts"].values()}, set(x["parts"])), (n, {n}, set(drivers.IDS)))
            for k, total in enumerate(x["total"]):
                self.assertAlmostEqual(sum(v[k] for v in x["parts"].values()), total, places=6)
        self.assertEqual(h["total"][336], d["now"]["total"])
        self.assertAlmostEqual(h["total"][300], self.level("9414290", self.T - 36 * H), places=2)     # the tide is out of it
        self.assertEqual({len(d["context"][k]) for k in ("pressure_hpa", "wind_u", "wind_v")}, {505})
        self.assertEqual((d["context"]["nino12"], d["context"]["nino34"], d["context"]["outflow_m3s"]), (-.5, 1.1, 510))
        self.assertEqual(set(d["sigma"]), set(drivers.IDS))
        self.assertTrue(all(0 < v < .1 for v in d["sigma"].values()))
        weather = [a for a in self.asked if a[0] in ("era5", "ecmwf_aifs025_single", "gfs_global")]
        self.assertEqual(len(weather), 2)                                       # Open-Meteo counts them

    def test_no_step_at_now(self):
        self.jump = .2                                                          # the forecast starts far from the gauge
        t = self.run_it()["hourly"]["total"]
        self.assertLess(max(abs(b - a) for a, b in zip(t[310:360], t[311:361])), .02)
        self.assertAlmostEqual(t[400] - self.level("9414290", self.T + 64 * H), .2, places=2)

    def test_missing_inputs(self):
        whole = self.run_it()
        self.down = {"9410170"}                                                 # San Diego: the others stand in, and it says so
        d = self.run_it()
        self.assertIn("San Diego", " ".join(d["notes"]))
        self.assertLess(max(abs(a - b) for a, b in zip(d["hourly"]["parts"]["ocean"], whole["hourly"]["parts"]["ocean"])), .02)
        self.down = {"ecmwf_aifs025_single"}
        self.assertIn("GFS", " ".join(self.run_it()["notes"]))
        for gone in ({"9410170", "9410660", "9412110"}, {"9414290"}, {"era5"}, {"11447650"}, {"nino"}, {"ecmwf_aifs025_single", "gfs_global"}):
            self.down = gone
            with self.assertRaises(Exception, msg=gone):                        # never a zero part
                self.run_it()

    def test_old_inputs(self):
        self.river_end = self.T - 7 * 86400
        d = self.run_it()
        self.assertEqual((len(d["notes"]), d["context"]["outflow_m3s"]), (2, 510))     # both rivers, held
        self.river_end = self.T - 13 * 86400
        with self.assertRaises(ValueError):
            self.run_it()
        self.river_end = self.T
        with self.assertRaises(ValueError):                                     # an old forecast
            self.run_it(issued=self.NOW - 7 * H)
        self.assertEqual(len(self.run_it(surge_from="device")["notes"]), 1)
        with self.assertRaises(ValueError), tempfile.TemporaryDirectory() as d:
            drivers.build(store.Folder(d), self.NOW)                            # none at all

    def test_gauge_gap(self):
        self.gap = {"9414290": (self.T - 5 * 86400, self.T - 3 * 86400)}
        d = self.run_it()
        h = d["hourly"]
        self.assertEqual([v is None for v in h["total"]], [v is None for v in h["parts"]["other"]])
        self.assertTrue(20 < h["total"].count(None) < 49 and None not in h["parts"]["ocean"] and len(d["notes"]) == 1)
        self.gap = {"9414290": (self.T - 8 * H, self.NOW)}                      # silent for 8 h: no idea what now is
        with self.assertRaises(ValueError):
            self.run_it()

    def test_coast_held(self):
        """The southern gauges have no future: their signal stays, and doesn't follow the forecast weather."""
        end = self.T - 30 * H
        self.gap = {g: (end, self.NOW) for g in ("9410170", "9410660", "9412110")}
        d = self.run_it()
        self.assertIn("held since", " ".join(d["notes"]))
        ocean = d["hourly"]["parts"]["ocean"][(end - 11 * H - d["hourly"]["start"]) // H:]
        self.assertLess(max(ocean) - min(ocean), .002)                          # what is left is El Niño's slow change


class Pacific(unittest.TestCase):
    DAY = 86400
    LAST = 20812 * 86400                                                        # not divisible by 5

    def setUp(self):
        self.real, pacific.get = pacific.get, self.answer
        self.have = [self.LAST - k * self.DAY for k in range(110, -1, -1)]
        self.asked, self.down, self.blank, self.shift = [], set(), False, 0.0

    def tearDown(self):
        pacific.get = self.real

    def answer(self, url, **kw):
        """ERDDAP, with a height that tells where and when it is; a block of land; one lone cell in the middle of it."""
        import netCDF4, re
        kind, q = urllib.parse.unquote(url.split("noaacwBLENDEDsshDaily.")[1]).split("?")
        if kind == "csv":
            return ("time\nUTC\n" + "\n".join(pacific.iso(t) for t in self.have)).encode()
        t, a, b, west, east = re.fullmatch(r"sla\[\((.*?)\)\]\[\((.*?)\):1:\((.*?)\)\]\[\((.*?)\):1:\((.*?)\)\]", q).groups()
        t = scores.unix(t)
        self.asked.append(t)
        if t in self.down:
            raise OSError("down")
        lat, lon = (np.arange(float(x), float(y) + .1, .25) for x, y in ((a, b), (west, east)))
        x = lon % 360
        v = lat[:, None] / 200 + (x - 200) / 1000 + (t - self.LAST) / self.DAY / 1000 + self.shift
        v[np.ix_(lat > 50, x > 200)] = np.nan
        v[np.ix_(abs(lat - 55.125) < .01, abs(x - 250.125) < .01)] = .1
        if self.blank:
            v[:] = np.nan
        d = netCDF4.Dataset("x.nc", "w", format="NETCDF3_CLASSIC", memory=1000)
        for name, val in (("time", [t]), ("latitude", lat), ("longitude", lon)):
            d.createDimension(name, len(val))
            d.createVariable(name, "f8", (name,))[:] = val
        d.createVariable("sla", "f8", ("time", "latitude", "longitude"), fill_value=-3.2767)[:] = np.ma.masked_invalid(v[None])
        return bytes(d.close())

    def test_format(self):
        with tempfile.TemporaryDirectory() as d:
            files, t = pacific.build(store.Folder(d), self.LAST + 1.5 * self.DAY)
        raw = zlib.decompress(files[pacific.PATH], -15)
        n, = struct.unpack("<I", raw[:4])
        h = json.loads(raw[4:4 + n])
        self.assertEqual((t, h["times"][-1], len(h["times"])), (self.LAST, self.LAST, 19))
        self.assertEqual({(x // self.DAY) % 5 for x in h["times"][:-1]}, {0})
        self.assertTrue(h["times"][0] >= self.LAST - 90 * self.DAY and h["times"] == sorted(h["times"]))
        self.assertEqual((h["width"], h["height"], len(raw)), (341, 161, 4 + n + 19 * 341 * 161))
        at = lambda k, lat, lon: struct.unpack_from("b", raw, 4 + n + (k * 161 + int((lat + 20) * 2)) * 341 + int((lon - 120) * 2))[0]
        for lat, lon in ((37.5, 236.5), (-20, 120), (0, 180), (10, 180.5), (0, 290)):     # both sides of the date line, and the corners
            self.assertAlmostEqual(at(18, lat, lon) * h["unit_m"], lat / 200 + (lon - 200) / 1000, delta=.0026)
        self.assertAlmostEqual((at(18, 0, 250) - at(0, 0, 250)) * h["unit_m"], (self.LAST - h["times"][0]) / self.DAY / 1000, delta=.0051)
        self.assertEqual((at(18, 58, 250), at(18, 55, 250)), (-128, 20))         # land, and a cell with one value in it

    def test_reuse(self):
        with tempfile.TemporaryDirectory() as d:
            s = store.Folder(d)
            def go(now):
                self.asked = []
                files, _ = pacific.build(s, now)
                s.put(pacific.PATH, files[pacific.PATH])
                return sorted(set(self.asked)), sorted(pacific.decode(files[pacific.PATH]))
            now = self.LAST + self.DAY
            self.assertEqual(len(go(now)[0]), 19)
            self.assertEqual(go(now)[0], [])                                    # nothing new
            for k in range(1, 8):                                               # a week of days: the 5th stays, fetched again once
                self.have.append(self.LAST + k * self.DAY)
                asked, times = go(now + k * self.DAY)
                before = self.have[-2]
                self.assertEqual(asked, [before, self.have[-1]] if before // self.DAY % 5 == 0 else [self.have[-1]])
                self.assertEqual(times, pacific.wanted(self.have))
            s.put(pacific.PATH, b"rubbish")
            self.assertEqual(len(go(now + 7 * self.DAY)[0]), len(times))

    def test_missing_days(self):
        gone = self.LAST - 2 * self.DAY                                         # the last "5th" day
        self.assertEqual(gone // self.DAY % 5, 0)
        self.have.remove(gone)
        self.assertIn(gone - self.DAY, pacific.wanted(self.have))
        self.down = {gone - self.DAY}                                           # one old day fails: the rest goes out
        with tempfile.TemporaryDirectory() as d:
            body = pacific.build(store.Folder(d), self.LAST)[0][pacific.PATH]
        self.assertEqual(len(pacific.decode(body)), 18)

    def test_doubtful(self):
        with tempfile.TemporaryDirectory() as d:
            fails = lambda now: self.assertRaises(Exception, pacific.build, store.Folder(d), now)
            fails(self.LAST + 11 * self.DAY)                                    # old
            self.down = {self.LAST}
            fails(self.LAST)
            self.down, self.blank = set(), True
            fails(self.LAST)
            self.blank, self.shift = False, .9
            fails(self.LAST)



class Compare(unittest.TestCase):
    NOW = 1.8e9 // 86400 * 86400 + 600

    def serve(self, days=61, fail=None):
        def get(url, headers=None, tries=3, timeout=40):
            self.asked.append(url)
            if fail or url.endswith("/forecast"):
                raise OSError("secret-host.test")
            rows = [{"stationId": "9414290", "time": compare.iso(self.NOW - 6 * H + k * 360), "forecastV3": 5.0, "errorV3": 1, "forecastV2": None}
                    for k in range((days * 24 + 6) * 10)]
            return gzip.compress(json.dumps(rows + [{"stationId": "1", "time": compare.iso(self.NOW)}]).encode())
        return get

    def setUp(self):
        self.asked, self.old = [], (compare.get, run.ALL, dict(os.environ))
        os.environ["COMPARE_URL"] = "https://secret-host.test/api/"
        run.ALL = [compare.JOB]

    def tearDown(self):
        compare.get, run.ALL, env = self.old
        os.environ.clear()
        os.environ.update(env)

    def test_kept_privately(self):
        with tempfile.TemporaryDirectory() as pub, tempfile.TemporaryDirectory() as priv:
            os.environ["PRIVATE_STORE"] = priv
            compare.get = self.serve()
            st = {}
            self.assertTrue(run.run(compare.JOB, store.Folder(pub), st, self.NOW))
            self.assertTrue(run.run(compare.JOB, store.Folder(pub), st, self.NOW + 3 * H))
            self.assertEqual([f for _, _, fs in os.walk(pub) for f in fs], [])
            self.assertEqual(st["compare"]["files"], [])                        # status.json is public
            a, b = [json.loads(gzip.decompress(store.Folder(priv).get(p))) for p in store.Folder(priv).list("compare/")]
            self.assertEqual((a["days"], b["days"], a["run"]), (60, 14, None))
            self.assertEqual(set(a["rows"][0]), {"time", "forecastV3"})
            self.assertEqual(len(a["rows"]), 54 * 10 + 1 + 58 * 24)             # 6 h back to 48 h ahead at 6 min, then hourly

    def test_doubtful(self):
        with tempfile.TemporaryDirectory() as d:
            compare.get = self.serve(days=3)
            with self.assertRaises(ValueError):
                compare.build(store.Folder(d), self.NOW)
            compare.get = self.serve(fail=True)
            with self.assertRaises(RuntimeError) as e:
                compare.build(store.Folder(d), self.NOW)
            self.assertNotIn("secret-host", str(e.exception))
            self.assertTrue(e.exception.__suppress_context__)


if __name__ == "__main__":
    unittest.main()
