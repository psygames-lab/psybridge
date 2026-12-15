"""Per-user Desktop service. Only the native SDK reads desktop.json."""
import asyncio
import json
import os
import re
import secrets
from collections import deque
from pathlib import Path
from typing import NamedTuple

from websockets.asyncio.server import serve

from .capture import NATIVE_WINDOWS
from .service import Bridge, now

ORIGIN = re.compile(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?|http://(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]+)?")


class Marker(NamedTuple):
    elapsed: float
    tag: str
    code: int | None
    result: str
    reason: str
    receivers: tuple | None


def mock_receivers(code):
    """Model one int32 sample, a one-byte serial read and eight parallel lines."""
    sample = (code,)
    serial = bytes([code])
    lines = tuple((code >> bit) & 1 for bit in reversed(range(8)))
    return sample, serial, lines


class MarkerFeed:
    """Only the last session is retained. The full audit stays in markers.jsonl."""
    def __init__(self, session):
        self.label = session.cfg.label
        self.folder = session.folder
        self.report = session.report
        self.video = session.record
        self.start = now()
        self.rows = deque(maxlen=100)

    @property
    def total(self):
        return self.rows[0][0] if self.rows else 0

    def add(self, body, result, stamp, reason=""):
        code = body.get("code")
        tag = body.get("event_tag")
        receivers = None
        if result == "simulated" and self.report["driver"] == "mock":
            receivers = mock_receivers(code)
        if self.report["driver"] == "loop" and result == "simulated":
            result = "echo"
        marker = Marker((stamp - self.start) / 1e6, tag[:80] if isinstance(tag, str) else "",
                        code if type(code) is int else None, result, reason, receivers)
        self.rows.appendleft((self.total + 1, marker))


class Desktop:
    def __init__(self, cfg, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.discovery = directory / "desktop.json"
        self.settings = directory / "settings.json"
        self.sites = set()
        self.pending = None
        self.clients = {}
        self.feed = None
        self.stop = asyncio.Event()
        self.ready = False
        self.cfg = cfg
        if self.settings.exists():
            saved = json.loads(self.settings.read_text(encoding="utf8"))
            self.sites.update(saved["sites"])
            cfg.output = Path(saved["output"])
            cfg.driver = saved["driver"]
            cfg.serial_port = saved["serial_port"]
        self.bridge = Bridge(cfg, secrets.token_urlsafe(24), self)

    def watch(self, session):
        self.feed = session.feed = MarkerFeed(session)

    def save(self):
        data = dict(sites=sorted(self.sites), output=str(self.cfg.output),
                    driver=self.cfg.driver, serial_port=self.cfg.serial_port)
        self.settings.write_text(json.dumps(data, indent=2), encoding="utf8")

    async def authorize(self, ws, body, cfg, token):
        headers = ws.request.headers
        origin = headers.get("Origin")
        if origin is None:
            if body.get("token") != token:
                return None
            if body.get("output"):
                cfg.output = Path(body["output"])
            label = body.get("game") or "Native game"
        else:
            if (headers.get("Host") != f"127.0.0.1:{cfg.port}" or not ORIGIN.fullmatch(origin)
                    or body.get("sdk") != "psyweb" or not body.get("desktop")):
                return None
            if origin not in self.sites:
                if self.pending:
                    return None
                answer = asyncio.get_running_loop().create_future()
                self.pending = (origin, answer)
                closed = asyncio.create_task(ws.wait_closed())
                try:
                    done, _ = await asyncio.wait([answer, closed], timeout=60, return_when=asyncio.FIRST_COMPLETED)
                    if closed in done or answer not in done or not answer.result():
                        return None
                finally:
                    closed.cancel()
                    self.pending = None
                self.sites.add(origin)
                self.save()
            label = origin
        if body.get("driver") in ("mock", "loop"):
            cfg.driver = body["driver"]
        cfg.label = label
        self.clients[ws] = label
        return cfg

    async def revoke(self, origin):
        self.sites.discard(origin)
        self.save()
        session = self.bridge.active
        if session and self.clients.get(session.ws) == origin:
            session.stop_reason = "site_revoked"
        for ws, label in list(self.clients.items()):
            if label == origin:
                await ws.close(1008, "site_revoked")

    async def handle(self, ws):
        try:
            await self.bridge.handle(ws)
        finally:
            self.clients.pop(ws, None)

    async def run(self):
        async with serve(self.handle, "127.0.0.1", self.cfg.port,
                         origins=[None, ORIGIN], max_size=16384) as server:
            self.cfg.port = server.sockets[0].getsockname()[1]
            data = dict(port=self.cfg.port, token=self.bridge.token, native_windows=NATIVE_WINDOWS)
            temp = self.discovery.with_suffix(".tmp")
            temp.write_text(json.dumps(data), encoding="utf8")
            temp.replace(self.discovery)
            self.ready = True
            try:
                await self.stop.wait()
            finally:
                self.ready = False
                self.discovery.unlink(missing_ok=True)
                if self.pending and not self.pending[1].done():
                    self.pending[1].set_result(False)


def launch(cfg):
    from .panel import Panel

    cfg.output = Path.home() / "Documents" / "PsyBridge" if cfg.output == Path("output") else cfg.output.resolve()
    state = Desktop(cfg, Path(os.environ["LOCALAPPDATA"]) / "PsyBridge")
    Panel(state).run()
