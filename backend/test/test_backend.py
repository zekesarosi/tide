"""python3 -m unittest discover backend/test     (needs numpy; no network)"""
import json, os, struct, subprocess, sys, tempfile, threading, unittest, urllib.parse, zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import numpy as np                                      # noqa: E402
import run, store                                       # noqa: E402
from jobs import ar, bay, forecast, places, radar, scores, stations, surge              # noqa: E402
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


class Weather(unittest.TestCase):
    def test_ivt(self):
        import numpy as np
        one = np.ones((len(ar.LEVELS), 1, 2))
        v = ar.ivt(one * 0.01, one * 3, one * 4, np.array([[101325.0, 101325.0]]))
        self.assertAlmostEqual(v[0, 0], 0.01 * 5 * 70000 / 9.80665, places=3)
        self.assertLess(ar.ivt(one * 0.01, one * 3, one * 4, np.array([[70000.0, 7e4]]))[0, 0], v[0, 0])

    def test_nbm_fields(self):
        rows = ["TMP:2 m above ground:6 hour fcst:", "TMP:2 m above ground:6 hour fcst:ens std dev", "WIND:10 m above ground:6 hour fcst:",
                "GUST:10 m above ground:6 hour fcst:", "SNOWLVL:0 m above mean sea level:6 hour fcst:", "APCP:surface:5-6 hour acc fcst:",
                "APCP:surface:0-6 hour acc fcst:prob >0.254:prob fcst 255/255", "APCP:surface:0-6 hour acc fcst:", "ASNOW:surface:0-6 hour acc fcst:"]
        idx = "\n".join(f"{i + 1}:{i * 100}:d=2026122300:{r}" for i, r in enumerate(rows))
        self.assertEqual(places.pick(idx, 6), {"temp": (0, 99), "wind": (200, 299), "gust": (300, 399), "snow_level": (400, 499),
                                               "pop": (600, 699), "rain": (700, 799), "snow": (800, "")})
        self.assertEqual(places.pick(idx.replace("0-6 hour", "4-5 day").replace("6 hour", "120 hour").replace("4-5 day", "114-120 hour"), 120)["rain"], (700, 799))
        with self.assertRaises(ValueError):
            places.pick("\n".join(idx.splitlines()[1:]), 6)

    def test_nbm_rows_run_both_ways(self):
        self.assertEqual([places.unfold(i, 4, 1) for i in range(12)], [0, 1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11])
        self.assertEqual(places.unfold(5, 4, 0), 5)

    def test_station_log_only_grows_once(self):
        def feature(sid, t):
            v = {"value": 10.0}
            return {"properties": {"stationId": sid, "timestamp": "2026-12-22T%02d:00:00+00:00" % t, "temperature": v, "windGust": {"value": None}}}
        old, now = stations.get_json, 1797979000 
        try:
            snow = [{"stationTriplet": "848:CA:SNTL", "data": [
                {"stationElement": {"elementCode": "TOBS"}, "values": [{"date": "2026-12-22 13:00", "value": 20.5}, {"date": "2026-12-22 14:00"}]},
                {"stationElement": {"elementCode": "SNWD"}, "values": [{"date": "2026-12-22 13:00", "value": 32}, {"date": "2026-12-22 14:00", "value": 33}]}]}]
            stations.get_json = lambda url: snow if "awdb" in url else {"features": [feature(url.split("/")[4], t) for t in (20, 21)]}
            with tempfile.TemporaryDirectory() as d:
                s = store.Folder(d)
                for _ in range(2):
                    files, t = stations.build(s, now)
                    for p, b in files.items():
                        s.put(p, b)
                log = s.get("archive/weather/stations/2026-12.jsonl").splitlines()
                self.assertEqual((len(log), json.loads(log[0])["temp"], json.loads(log[0])["gust"]), (8, 50.0, None))
                self.assertEqual(json.loads(files["v1/weather/alpine-stations.json"])["snow"]["SNTL848"], [[1797973200, 20.5, 32], [1797976800, None, 33]])
                self.assertEqual(list(files), ["v1/weather/alpine-stations.json"])      # nothing new: log not rewritten
        finally:
            stations.get_json = old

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


class Radar(unittest.TestCase):
    RUN = 1797807600                                    # 2026-12-20 23:00 UTC
    IDX = ("5:3500000:d=2026122023:REFD:4000 m above ground:7 hour fcst:\n6:4122086:d=2026122023:REFD:1000 m above ground:7 hour fcst:\n"
           "7:4642888:d=2026122023:REFD:263 K level:7 hour fcst:\n44:33190058:d=2026122023:REFD:1000 m above ground:6-7 hour max fcst:\n")

    def fields(self):
        """A model grid where the value says where it is: 10 dBZ in the west to 60 in the east; and one with no rain."""
        ny, nx = radar.GRID["Ny"], radar.GRID["Nx"]
        return np.broadcast_to(np.linspace(10, 60, nx, dtype="f4"), (ny, nx)), np.full((ny, nx), -10, "f4")

    def test_projection(self):
        # the corners as NOAA gives them for this grid
        for la, lo, x, y in ((21.138123, -122.719528, 0, 0), (21.1405, -72.2897, 1798, 0), (47.8422, -60.9168, 1798, 1058), (47.8385, -134.0955, 0, 1058)):
            gx, gy = radar.lambert(la, lo)
            self.assertLess(max(abs(gx - x), abs(gy - y)), .1)

    def test_index(self):
        self.assertEqual(radar.pick(self.IDX, 7), (4122086, 4642887))
        self.assertRaises(ValueError, radar.pick, self.IDX, 8)
        self.assertRaises(ValueError, radar.pick, self.IDX * 2, 7)
        self.assertEqual(radar.pick("1:9:d=x:REFD:1000 m above ground:7 hour fcst:", 7), (9, ""))

    def test_code(self):
        d = np.array([-10, 9.99, 10, 16.9, 23.2, 61, np.nan])
        self.assertEqual(radar.code(d).tolist(), [0, 0, 10, 16, 24, 60, 255])
        self.assertEqual(radar.code(d, True).tolist(), [0, 0, 10, 15, 20, 60, 255])

    def build(self, bad=()):
        """The job with a model of our own: every other hour has rain."""
        real = radar.newest, radar.step
        wet, dry = self.fields()
        radar.newest = lambda now: self.RUN
        radar.step = lambda run, h, at: {n: np.full(np.shape(xy[0]), np.nan) if n in bad else radar.between(wet if h % 2 else dry, *xy) for n, xy in at.items()}
        try:
            files, data = radar.build(None, self.RUN + 2 * H)
        finally:
            radar.newest, radar.step = real
        self.assertEqual(data, self.RUN)
        return files[radar.PATH]

    def test_file(self):
        """Read it as the header says, the way the board does."""
        b = self.build()
        magic, size, run_, step_s, steps, maps, places_ = struct.unpack_from("<4sIIHBBB3x", b)
        self.assertEqual((magic, size, run_, step_s, steps, maps, places_), (b"RDF1", len(b), self.RUN, 3600, 18, 3, 2))
        o = 20
        name, la, lo = struct.unpack_from("<20sff", b, o)
        self.assertEqual((name.rstrip(b"\0"), round(la, 3), round(lo, 3)), (b"Mill Valley", 37.906, -122.545))
        o += 28 * places_
        home = b[o:o + steps]
        x = 10 + 50 * radar.lambert(37.906, -122.545)[0] / 1798
        self.assertTrue(all(abs(v - x) <= 1.5 if i % 2 == 0 else v == 0 for i, v in enumerate(home)))
        o += steps * places_
        heads = [struct.unpack_from("<8sHH4i", b, o + 28 * i) for i in range(maps)]
        self.assertEqual([h[0].rstrip(b"\0") for h in heads], [b"bay", b"tahoe", b"ca"])
        o += 28 * maps
        end = o + 4 * maps * (steps + 1)
        for m, (name, w, h, *box) in enumerate(heads):
            at = struct.unpack_from("<%dI" % (steps + 1), b, o + 4 * (steps + 1) * m)
            self.assertEqual(at[0], end)
            end = at[-1]
            for i in range(steps):
                cells = np.frombuffer(zlib.decompress(b[at[i]:at[i + 1]]), "u1").reshape(h, w)
                self.assertEqual(bool(((cells > 0) & (cells < 255)).any()), i % 2 == 0)
                if i == 0:                              # west to east it gets stronger
                    self.assertGreater(int(cells[h // 4, -1]), int(cells[h // 4, w // 4]))
                self.assertEqual(bool((cells == 255).any()), name[:2] == b"ca")
        self.assertEqual(end, size)

    def test_doubtful(self):
        self.assertRaises(ValueError, self.build, ("bay",))
        real, radar.get = radar.get, lambda url, *a: self.IDX.encode() if url.endswith(".idx") else b"GRIB, cut off"
        try:
            self.assertRaises(OSError, radar.step, self.RUN, 7, {})
        finally:
            radar.get = real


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


if __name__ == "__main__":
    unittest.main()
