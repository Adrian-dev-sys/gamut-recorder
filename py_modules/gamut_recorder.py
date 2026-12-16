"""Gamut Recorder: play sessions on the Deck, served read-only to Gamut on the PC (docs/steamdeck.md)."""
import glob
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

VERSION = 2
PORT = 47615
# A heartbeat gap this long means the Deck slept or Steam stopped: the session ended at the last beat.
GAP = 120
# Shorter sessions are launch hiccups, not play.
MIN_SESSION = 60
CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
PAGE = 2000


def new_code():
    c = "".join(secrets.choice(CODE_CHARS) for _ in range(12))
    return f"{c[:4]}-{c[4:8]}-{c[8:]}"


def is_shortcut(appid):
    return int(appid) >= 0x80000000


class Recorder:
    def __init__(self, folder, clock=time.time):
        self.dir = folder
        self.clock = clock
        self.lock = threading.Lock()
        os.makedirs(folder, exist_ok=True)
        self.state = self._load("state.json", {})
        self.apps = self._load("apps.json", {})
        changed = False
        for k, v in (("device", lambda: str(uuid.uuid4())), ("code", new_code), ("first_at", lambda: int(self.clock())), ("seq", lambda: 0), ("open", dict)):
            if k not in self.state:
                self.state[k] = v()
                changed = True
        self.saved_at = 0
        # A crash between writing a session and saving state must not reuse its seq.
        last = self._last_seq()
        if last > self.state["seq"]:
            self.state["seq"] = last
            changed = True
        # Sessions left open by a crash or power-off end at their last heartbeat.
        self.sweep()
        if changed:
            self._save_state()

    def _path(self, name):
        return os.path.join(self.dir, name)

    def _load(self, name, default):
        try:
            with open(self._path(name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return default

    def _write(self, name, data):
        tmp = self._path(name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._path(name))

    def _last_seq(self):
        last = 0
        try:
            with open(self._path("sessions.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        last = max(last, int(json.loads(line).get("seq", 0)))
                    except (ValueError, AttributeError):
                        continue
        except OSError:
            pass
        return last

    def _save_state(self):
        self._write("state.json", self.state)
        self.saved_at = self.clock()

    def _close(self, key, end):
        o = self.state["open"].pop(key)
        start = int(o["start"])
        end = int(end)
        if end - start < MIN_SESSION:
            return
        info = self.apps.get(key, {})
        self.state["seq"] += 1
        line = {
            "seq": self.state["seq"],
            "id": str(uuid.uuid4()),
            "app_id": int(key),
            "name": o.get("name") or info.get("name", ""),
            "shortcut": is_shortcut(key),
            "exe": info.get("exe", ""),
            "launch": info.get("launch", ""),
            "start_dir": info.get("start_dir", ""),
            "start": start,
            "end": end,
        }
        # State first: a crash after it loses this session at worst, never records it twice.
        self._save_state()
        path = self._path("sessions.jsonl")
        # A line torn by a power-off must not swallow this one.
        torn = False
        try:
            with open(path, "rb") as f:
                f.seek(0, os.SEEK_END)
                if f.tell() > 0:
                    f.seek(-1, os.SEEK_END)
                    torn = f.read(1) != b"\n"
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as f:
            f.write(("\n" if torn else "") + json.dumps(line) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def sweep(self, now=None):
        """Ends sessions whose heartbeat stopped (sleep, Steam closed, plugin reloaded)."""
        now = self.clock() if now is None else now
        with self.lock:
            stale = [k for k, o in self.state["open"].items() if now - o["last"] > GAP]
            for k in stale:
                self._close(k, self.state["open"][k]["last"])
            if stale:
                self._save_state()

    def tick(self, running):
        """`running`: [{"appid": int, "name": str}] Steam says are running now."""
        now = self.clock()
        self.sweep(now)
        with self.lock:
            open_ = self.state["open"]
            seen = set()
            changed = False
            for a in running:
                key = str(int(a.get("appid") or 0))
                if key == "0":
                    continue
                seen.add(key)
                if key in open_:
                    open_[key]["last"] = now
                else:
                    open_[key] = {"name": a.get("name", ""), "start": now, "last": now}
                    changed = True
            for k in [k for k in open_ if k not in seen]:
                self._close(k, now)
                changed = True
            # Heartbeats are saved once a minute; a power-off loses at most that.
            if changed or now - self.saved_at >= 60:
                self._save_state()

    def app_info(self, appid, name, exe, launch, start_dir):
        with self.lock:
            self.apps[str(int(appid))] = {"name": name or "", "exe": exe or "", "launch": launch or "", "start_dir": start_dir or ""}
            self._write("apps.json", self.apps)

    def needs_info(self, ids):
        with self.lock:
            return [int(i) for i in ids if is_shortcut(i) and str(int(i)) not in self.apps]

    def new_code(self):
        with self.lock:
            self.state["code"] = new_code()
            self._save_state()
            return self.state["code"]

    def status(self):
        with self.lock:
            return {
                "code": self.state["code"],
                "seq": self.state["seq"],
                "open": [o.get("name", "") for o in self.state["open"].values()],
                "first_at": self.state["first_at"],
            }

    def sessions_after(self, seq, limit=PAGE):
        out = []
        try:
            with open(self._path("sessions.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        s = json.loads(line)
                    except ValueError:
                        continue  # a line torn by a power-off
                    if s.get("seq", 0) > seq:
                        out.append(s)
                        if len(out) >= limit:
                            break
        except OSError:
            pass
        return out


def merge_rows(rows, gap=300):
    """PlayTime rows (game, start, seconds) split at midnight and on sleep → sessions (game, start, end)."""
    rows = sorted(rows)
    out = []
    for game, start, secs in rows:
        end = start + secs
        if out and out[-1][0] == game and start <= out[-1][2] + gap:
            out[-1][2] = max(out[-1][2], end)
        else:
            out.append([game, start, end])
    return [tuple(r) for r in out]


def local_epoch(text):
    """PlayTime's `date_time` as a unix time: naive ones are the Deck's local time, a "Z" one UTC."""
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def read_playtime(db):
    """(rows, names) from a PlayTime storage.db, opened from a copy so its live WAL file is never touched."""
    tmp = tempfile.mkdtemp(prefix="gamut-pt-")
    try:
        for suffix in ("", "-wal"):
            if os.path.exists(db + suffix):
                shutil.copyfile(db + suffix, os.path.join(tmp, "storage.db" + suffix))
        con = sqlite3.connect(os.path.join(tmp, "storage.db"))
        try:
            names = dict(con.execute("SELECT game_id, name FROM game_dict").fetchall())
            rows = []
            # `migrated` rows are manual corrections stamped when made, not play.
            for dt, dur, game in con.execute("SELECT date_time, duration, game_id FROM play_time WHERE migrated IS NULL AND duration > 0"):
                try:
                    rows.append((str(game), local_epoch(dt), int(dur)))
                except (ValueError, TypeError):
                    continue
            return rows, names
        finally:
            con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def playtime_dbs(decky_home):
    """PlayTime databases: the per-user ones, or the old single one when there are none."""
    users = glob.glob(os.path.join(decky_home, "data", "*", "users", "*", "storage.db"))
    if users:
        return users
    return glob.glob(os.path.join(decky_home, "data", "*", "storage.db"))


def playtime_history(decky_home, before):
    """PlayTime's sessions ending before `before` (when this recorder started), merged."""
    out = {}
    for db in playtime_dbs(decky_home):
        # An unreadable database is an error (Gamut tries again), not an empty history.
        try:
            rows, names = read_playtime(db)
        except sqlite3.Error as e:
            raise OSError(f"PlayTime database {db}: {e}") from e
        for game, start, end in merge_rows(rows):
            if start >= before or end - start < MIN_SESSION:
                continue
            uid = f"pt-{game}-{start}"
            out[uid] = {"id": uid, "app_id": int(game), "name": names.get(game, ""), "shortcut": is_shortcut(game), "start": start, "end": min(end, before)}
    return sorted(out.values(), key=lambda s: s["start"])


ART = {"cover": "{}p", "hero": "{}_hero", "logo": "{}_logo", "wide": "{}"}
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


def find_art(user_home, appid, kind):
    """A shortcut's custom art from Steam's grid folders."""
    stem = ART[kind].format(int(appid))
    for grid in glob.glob(os.path.join(user_home, ".local", "share", "Steam", "userdata", "*", "config", "grid")):
        for ext in TYPES:
            p = os.path.join(grid, stem + ext)
            if os.path.isfile(p):
                return p
    return None


SHOT_NAME = re.compile(r"^[\w.\- ]+\.(jpg|jpeg|png|webp)$", re.IGNORECASE)


def shot_dirs(user_home, appid="*"):
    return glob.glob(os.path.join(user_home, ".local", "share", "Steam", "userdata", "*", "760", "remote", str(appid), "screenshots"))


def list_shots(user_home):
    """Every screenshot Steam keeps on the Deck: app id (the folder), file, size, mtime."""
    out = []
    for d in shot_dirs(user_home):
        app = os.path.basename(os.path.dirname(d))
        if not app.isdigit():
            continue
        for f in sorted(os.listdir(d)):
            p = os.path.join(d, f)
            if SHOT_NAME.match(f) and os.path.isfile(p):
                st = os.stat(p)
                out.append({"app_id": int(app), "file": f, "size": st.st_size, "mtime": int(st.st_mtime)})
    return out


def find_shot(user_home, appid, name):
    if not SHOT_NAME.match(name):
        return None
    for d in shot_dirs(user_home, int(appid)):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    return None


class Server:
    """Read-only HTTP API for Gamut; every request needs the pairing code."""

    def __init__(self, rec, decky_home, user_home, host_name, port=PORT):
        self.rec = rec
        self.decky_home = decky_home
        self.user_home = user_home
        self.host_name = host_name
        self.fails = {}
        self.fails_lock = threading.Lock()
        handler = self._handler()
        self.httpd = ThreadingHTTPServer(("0.0.0.0", port), handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def _limited(self, ip):
        with self.fails_lock:
            n, last = self.fails.get(ip, (0, 0))
            return n >= 20 and time.time() - last < 600

    def _failed(self, ip):
        # Counted from the latest wrong code: 10 quiet minutes clear it.
        with self.fails_lock:
            n, last = self.fails.get(ip, (0, 0))
            if time.time() - last > 600:
                n = 0
            self.fails[ip] = (n + 1, time.time())

    def _handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                ip = self.client_address[0]
                if srv._limited(ip):
                    return self._send(429, {"error": "too many attempts"})
                given = (self.headers.get("X-Gamut-Code") or "").replace("-", "").upper()
                want = srv.rec.status()["code"].replace("-", "")
                if not hmac.compare_digest(given.encode(), want.encode()):
                    srv._failed(ip)
                    return self._send(401, {"error": "wrong pairing code"})
                url = urlparse(self.path)
                q = parse_qs(url.query)
                parts = [unquote(p) for p in url.path.split("/") if p]
                try:
                    if parts == ["v1", "info"]:
                        st = srv.rec.status()
                        return self._send(200, {"version": VERSION, "device": srv.rec.state["device"], "name": srv.host_name, "first_at": st["first_at"], "seq": st["seq"]})
                    if parts == ["v1", "sessions"]:
                        after = int(q.get("after", ["0"])[0])
                        return self._send(200, {"sessions": srv.rec.sessions_after(after)})
                    if parts == ["v1", "apps"]:
                        return self._send(200, srv.rec.apps)
                    if parts == ["v1", "playtime"]:
                        return self._send(200, {"sessions": playtime_history(srv.decky_home, srv.rec.state["first_at"])})
                    if parts == ["v1", "shots"]:
                        return self._send(200, {"shots": list_shots(srv.user_home)})
                    if len(parts) == 4 and parts[:2] == ["v1", "shot"]:
                        p = find_shot(srv.user_home, int(parts[2]), parts[3])
                        if not p:
                            return self._send(404, {"error": "no such screenshot"})
                        with open(p, "rb") as f:
                            return self._send(200, f.read(), TYPES[os.path.splitext(p)[1].lower()])
                    if len(parts) == 4 and parts[:2] == ["v1", "art"] and parts[3] in ART:
                        p = find_art(srv.user_home, int(parts[2]), parts[3])
                        if not p:
                            return self._send(404, {"error": "no art"})
                        with open(p, "rb") as f:
                            return self._send(200, f.read(), TYPES[os.path.splitext(p)[1].lower()])
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                except OSError as e:
                    return self._send(503, {"error": str(e)})
                return self._send(404, {"error": "unknown path"})

        return Handler
