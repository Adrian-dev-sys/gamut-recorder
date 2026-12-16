import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "py_modules"))
import gamut_recorder as gr  # noqa: E402


class Clock:
    def __init__(self, t=1_000_000):
        self.t = t

    def __call__(self):
        return self.t


class RecorderTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = Clock()
        self.rec = gr.Recorder(self.dir, self.clock)

    def play(self, apps, seconds, step=15):
        for _ in range(seconds // step):
            self.rec.tick(apps)
            self.clock.t += step
        self.rec.tick(apps)

    def test_session_from_start_to_stop(self):
        self.play([{"appid": 10, "name": "A"}], 600)
        self.rec.tick([])
        s = self.rec.sessions_after(0)
        self.assertEqual(len(s), 1)
        self.assertEqual((s[0]["app_id"], s[0]["name"], s[0]["end"] - s[0]["start"]), (10, "A", 600))
        self.assertFalse(s[0]["shortcut"])

    def test_sleep_splits_and_does_not_count(self):
        a = [{"appid": 3000000000, "name": "Rom"}]
        self.play(a, 300)
        self.clock.t += 3600  # asleep
        self.play(a, 300)
        self.rec.tick([])
        s = self.rec.sessions_after(0)
        self.assertEqual([x["end"] - x["start"] for x in s], [300, 300])
        self.assertTrue(s[0]["shortcut"])

    def test_short_sessions_are_dropped_and_seq_pages(self):
        self.play([{"appid": 5, "name": "x"}], 30)
        self.rec.tick([])
        self.play([{"appid": 6, "name": "y"}], 120)
        self.rec.tick([])
        s = self.rec.sessions_after(0)
        self.assertEqual([x["app_id"] for x in s], [6])
        self.assertEqual(self.rec.sessions_after(s[0]["seq"]), [])

    def test_power_off_ends_at_last_beat(self):
        self.play([{"appid": 7, "name": "z"}], 300)
        self.clock.t += 5000
        rec = gr.Recorder(self.dir, self.clock)
        s = rec.sessions_after(0)
        self.assertEqual(len(s), 1)
        self.assertLessEqual(s[0]["end"] - s[0]["start"], 300)
        self.assertGreaterEqual(s[0]["end"] - s[0]["start"], 240)

    def test_shortcut_info_is_kept_on_sessions(self):
        sc = 3123456789
        self.assertEqual(self.rec.needs_info([sc, 10]), [sc])
        self.rec.app_info(sc, "Persona 3 FES", "/usr/bin/flatpak", 'run net.pcsx2.PCSX2 "/home/deck/Emulation/roms/ps2/P3 FES.chd"', "")
        self.assertEqual(self.rec.needs_info([sc]), [])
        self.play([{"appid": sc, "name": "Persona 3 FES"}], 120)
        self.rec.tick([])
        s = self.rec.sessions_after(0)[0]
        self.assertIn("P3 FES.chd", s["launch"])

    def test_merge_rows(self):
        rows = [("1", 0, 100), ("1", 100, 50), ("1", 1000, 60), ("2", 50, 10)]
        self.assertEqual(gr.merge_rows(rows), [("1", 0, 150), ("1", 1000, 1060), ("2", 50, 60)])

    def test_torn_line_and_seq_after_a_crash(self):
        self.play([{"appid": 5, "name": "A"}], 120)
        self.play([], 15)
        path = os.path.join(self.dir, "sessions.jsonl")
        # Power cut: a half line, and state.json from before the session.
        with open(path, "a", encoding="utf-8") as f:
            f.write('{"seq": 2, "id": "x"')
        with open(os.path.join(self.dir, "state.json"), encoding="utf-8") as f:
            st = json.load(f)
        st["seq"] = 0
        with open(os.path.join(self.dir, "state.json"), "w", encoding="utf-8") as f:
            json.dump(st, f)
        rec = gr.Recorder(self.dir, self.clock)
        self.assertEqual(rec.status()["seq"], 1)
        self.rec = rec
        self.play([{"appid": 6, "name": "B"}], 120)
        self.play([], 15)
        got = rec.sessions_after(1)
        self.assertEqual([(s["seq"], s["name"]) for s in got], [(2, "B")])

    def test_utc_and_local_times(self):
        self.assertEqual(gr.local_epoch("2025-03-01T10:00:00Z"), 1740823200)
        self.assertEqual(gr.local_epoch("2025-03-01T10:00:00"), int(datetime(2025, 3, 1, 10).timestamp()))

    def test_unreadable_playtime_is_an_error(self):
        home = tempfile.mkdtemp()
        folder = os.path.join(home, "data", "SDH-PlayTime", "users", "765")
        os.makedirs(folder)
        with open(os.path.join(folder, "storage.db"), "wb") as f:
            f.write(b"not a database" * 100)
        with self.assertRaises(OSError):
            gr.playtime_history(home, before=2_000_000_000)

    def test_playtime_history(self):
        home = tempfile.mkdtemp()
        folder = os.path.join(home, "data", "SDH-PlayTime", "users", "765")
        os.makedirs(folder)
        con = sqlite3.connect(os.path.join(folder, "storage.db"))
        con.executescript("CREATE TABLE play_time(date_time TEXT, duration INT, game_id TEXT, migrated TEXT);"
                          "CREATE TABLE game_dict(game_id TEXT PRIMARY KEY, name TEXT);")
        t = datetime(2025, 3, 1, 23, 0, 0)
        con.execute("INSERT INTO game_dict VALUES ('3000000001', 'Fan Game')")
        con.execute("INSERT INTO play_time VALUES (?, 3600, '3000000001', NULL)", (t.isoformat(),))
        con.execute("INSERT INTO play_time VALUES (?, 1800, '3000000001', NULL)", (datetime(2025, 3, 2, 0, 0, 0).isoformat(),))
        con.execute("INSERT INTO play_time VALUES (?, 99999, '3000000001', 'manual')", (t.isoformat(),))
        con.commit()
        con.close()
        got = gr.playtime_history(home, before=int(datetime(2030, 1, 1).timestamp()))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["start"], int(t.timestamp()))
        self.assertEqual(got[0]["end"] - got[0]["start"], 5400)
        self.assertEqual(got[0]["name"], "Fan Game")
        self.assertEqual(gr.playtime_history(home, before=int(t.timestamp())), [])


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.rec = gr.Recorder(tempfile.mkdtemp())
        self.srv = gr.Server(self.rec, tempfile.mkdtemp(), tempfile.mkdtemp(), "steamdeck", port=0)
        self.srv.start()
        self.base = f"http://127.0.0.1:{self.srv.httpd.server_address[1]}"

    def tearDown(self):
        self.srv.stop()

    def get(self, path, code):
        req = urllib.request.Request(self.base + path, headers={"X-Gamut-Code": code})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_needs_the_code(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get("/v1/info", "WRONG")
        self.assertEqual(e.exception.code, 401)
        code = self.rec.status()["code"]
        info = self.get("/v1/info", code.lower().replace("-", ""))
        self.assertEqual(info["name"], "steamdeck")
        self.assertEqual(self.get("/v1/sessions?after=0", code)["sessions"], [])

    def test_screenshots(self):
        d = os.path.join(self.srv.user_home, ".local", "share", "Steam", "userdata", "123", "760", "remote", "3505704110", "screenshots")
        os.makedirs(os.path.join(d, "thumbnails"))
        for f in ["20241103123456_1.jpg", "notes.txt"]:
            with open(os.path.join(d, f), "wb") as fh:
                fh.write(b"jpg")
        code = self.rec.status()["code"]
        shots = self.get("/v1/shots", code)["shots"]
        self.assertEqual([(s["app_id"], s["file"], s["size"]) for s in shots], [(3505704110, "20241103123456_1.jpg", 3)])
        req = urllib.request.Request(self.base + "/v1/shot/3505704110/20241103123456_1.jpg", headers={"X-Gamut-Code": code})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual((r.read(), r.headers["Content-Type"]), (b"jpg", "image/jpeg"))
        for bad in ["/v1/shot/3505704110/..%2F..%2Fx.jpg", "/v1/shot/3505704110/notes.txt", "/v1/shot/1/20241103123456_1.jpg"]:
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.get(bad, code)
            self.assertEqual(e.exception.code, 404, bad)

    def test_escaped_names(self):
        d = os.path.join(self.srv.user_home, ".local", "share", "Steam", "userdata", "1", "760", "remote", "42", "screenshots")
        os.makedirs(d)
        with open(os.path.join(d, "boss fight.jpg"), "wb") as fh:
            fh.write(b"jpg")
        req = urllib.request.Request(self.base + "/v1/shot/42/boss%20fight.jpg", headers={"X-Gamut-Code": self.rec.status()["code"]})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.read(), b"jpg")

    def test_too_many_wrong_codes_lock_out(self):
        for _ in range(20):
            with self.assertRaises(urllib.error.HTTPError):
                self.get("/v1/info", "WRONG")
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.get("/v1/info", self.rec.status()["code"])
        self.assertEqual(e.exception.code, 429)


if __name__ == "__main__":
    unittest.main()
