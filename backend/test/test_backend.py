"""python3 -m unittest discover backend/test     (needs numpy; no network)"""
import json, os, struct, subprocess, sys, tempfile, threading, unittest, urllib.parse, zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import run, store                                       # noqa: E402
from jobs import ar, bay, sierra, stations, surge              # noqa: E402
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

    def test_scale(self):
        cat = lambda s: [(e["cat"], e["hours"], e["open"]) for e in ar.scale(s)]
        self.assertEqual(cat([0, 300, 300, 0]), [])                             # weak and short: not on the scale
        self.assertEqual(cat([0] + [600] * 4 + [0]), [(2, 24, False)])
        self.assertEqual(cat([0] + [600] * 3 + [0]), [(1, 18, False)])
        self.assertEqual(cat([800] * 8 + [0]), [(4, 48, False)])
        self.assertEqual(cat([0] + [1300] * 9), [(5, 54, True)])

    def test_grid_hours(self):
        self.assertEqual(sierra.span("1970-01-02T00:00:00+00:00/P1DT6H"), (86400, 30))
        h = sierra.hourly([{"validTime": "1970-01-01T22:00:00+00:00/PT3H", "value": 0}, {"validTime": "1970-01-02T01:00:00+00:00/PT2H", "value": None}], 86400, lambda v: v + 7)
        self.assertEqual(h[:4], [7, None, None, None])

    def test_station_log_only_grows_once(self):
        def feature(sid, t):
            v = {"value": 10.0}
            return {"properties": {"stationId": sid, "timestamp": "2026-12-22T%02d:00:00+00:00" % t, "temperature": v, "windGust": {"value": None}}}
        old, now = stations.get_json, 1797979000 
        try:
            stations.get_json = lambda url: {"features": [feature(url.split("/")[4], t) for t in (20, 21)]}
            with tempfile.TemporaryDirectory() as d:
                s = store.Folder(d)
                for _ in range(2):
                    files, t = stations.build(s, now)
                    for p, b in files.items():
                        s.put(p, b)
                log = s.get("archive/weather/stations/2026-12.jsonl").splitlines()
                self.assertEqual((len(log), json.loads(log[0])["temp"], json.loads(log[0])["gust"]), (6, 50.0, None))
                self.assertEqual(list(files), ["v1/weather/alpine-stations.json"])      # nothing new: log not rewritten
        finally:
            stations.get_json = old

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


if __name__ == "__main__":
    unittest.main()
