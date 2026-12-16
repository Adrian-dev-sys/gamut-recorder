import asyncio
import socket

import decky

from gamut_recorder import PORT, Recorder, Server


def lan_ip():
    """The Deck's address on the home network (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


class Plugin:
    async def _main(self):
        self.rec = Recorder(decky.DECKY_PLUGIN_RUNTIME_DIR)
        self.server = None
        try:
            self.server = Server(self.rec, decky.DECKY_HOME, decky.DECKY_USER_HOME, socket.gethostname())
            self.server.start()
            decky.logger.info(f"Gamut Recorder serving on port {PORT}")
        except OSError as e:
            decky.logger.error(f"Gamut Recorder: can't listen on port {PORT}: {e}")
        # Ends sessions whose heartbeat stopped while the UI was gone (Desktop Mode, Steam restart).
        while True:
            await asyncio.sleep(30)
            self.rec.sweep()

    async def _unload(self):
        if getattr(self, "server", None):
            self.server.stop()

    async def tick(self, running):
        self.rec.tick(running)

    async def app_info(self, appid, name, exe, launch, start_dir):
        self.rec.app_info(appid, name, exe, launch, start_dir)

    async def needs_info(self, ids):
        return self.rec.needs_info(ids)

    async def history_ids(self):
        """Shortcut ids in PlayTime's history, so the UI can send their exe and launch options."""
        from gamut_recorder import playtime_history
        try:
            ids = {s["app_id"] for s in playtime_history(decky.DECKY_HOME, self.rec.state["first_at"])}
        except OSError as e:
            decky.logger.warning(f"Gamut Recorder: {e}")
            return []
        return self.rec.needs_info(list(ids))

    async def status(self):
        st = self.rec.status()
        st.update({"ip": lan_ip(), "host": socket.gethostname(), "port": PORT, "listening": self.server is not None})
        return st

    async def new_code(self):
        return self.rec.new_code()
