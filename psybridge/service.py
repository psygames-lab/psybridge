import asyncio
import json
import re
import time
import uuid

from websockets.protocol import State
from collections import Counter
from copy import copy

from websockets.exceptions import ConnectionClosed

from .capture import target_for

from .devices import MarkerOutput, Recorder, check_devices

VERSION = "0.1"
CLOCK = "bridge_perf_counter"
QUEUE_SIZE = 256


def now():
    return time.perf_counter_ns() // 1000


def message(kind, sid, rid, body):
    return {"v": VERSION, "type": kind, "session_id": sid, "request_id": rid, "body": body}


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[\w-][\w.-]{0,159}", value) and not value.endswith(".")


class Session:
    def __init__(self, cfg, ws, sid, clock, options):
        self.cfg, self.ws, self.sid = cfg, ws, sid
        self.folder = cfg.output / sid
        self.queue = asyncio.Queue(QUEUE_SIZE + 1)  # reserve one shutdown sentinel
        self.requests = {}
        self.counts = Counter()
        self.stop_reason = None
        self.stop_monitor = asyncio.Event()
        self.worker = self.monitor = self.recorder = self.output = self.log = None
        self.report = dict(session_id=sid, v=VERSION, source_clock=clock, clock_id=CLOCK,
                           driver=options["driver"], catalog=options.get("catalog"),
                           status="opening", counts=self.counts)
        self.record = options["record"]
        self.feed = None

    def save(self):
        temp = self.folder / "bridge.tmp"
        temp.write_text(json.dumps(self.report, ensure_ascii=False, indent=2), encoding="utf8")
        temp.replace(self.folder / "bridge.json")

    def check_active(self):
        if self.stop_reason or self.ws.state != State.OPEN:
            self.stop_reason = self.stop_reason or "disconnected"
            raise RuntimeError(self.stop_reason)

    async def open(self):
        self.check_active()
        source = self.sid
        if self.report["driver"] == "lsl":
            # Session filenames contain a participant code. Never advertise it on the LAN.
            source = self.report["lsl_source_id"] = uuid.uuid4().hex
        self.folder.mkdir(parents=True, exist_ok=True)
        self.log = (self.folder / "markers.jsonl").open("x", encoding="utf8")
        self.save()
        self.output = await asyncio.to_thread(MarkerOutput, self.report["driver"], source,
                                              self.cfg.serial_port, self.cfg.baud)
        if self.output.driver == "lsl":
            print(f"Waiting for LSL consumer: PsyGames / {source} (15s)", flush=True)
            deadline = time.monotonic() + 15
            while True:
                self.check_active()
                if await asyncio.to_thread(self.output.out.wait_for_consumers, 0.2):
                    break
                if time.monotonic() >= deadline:
                    raise RuntimeError("lsl_no_consumer")
        self.check_active()
        if self.record:
            self.recorder = await asyncio.to_thread(Recorder, self.cfg.obs_port)
            self.report["obs"] = {"status": "starting"}
            self.check_active()
            self.report["obs"] = await asyncio.to_thread(self.recorder.start, self.cfg.target, self.check_active)
            self.check_active()
            self.monitor = asyncio.create_task(self.watch_obs())
        self.report["status"] = "active"
        self.save()
        self.worker = asyncio.create_task(self.process())
        print(f"Active {self.sid} - {self.folder.resolve()}", flush=True)

    async def interrupt(self, reason):
        self.stop_reason = reason
        await self.ws.close(1011, reason)

    async def watch_obs(self):
        try:
            while not self.stop_monitor.is_set():
                try:
                    await asyncio.wait_for(self.stop_monitor.wait(), timeout=1)
                except asyncio.TimeoutError:
                    if await asyncio.to_thread(self.recorder.is_paused):
                        await self.interrupt("obs_paused")
                        return
                    if await asyncio.to_thread(self.recorder.scene_changed):
                        await self.interrupt("scene_changed")
                        return
        except Exception:
            await self.interrupt("obs_lost")

    def audit(self, packet):
        self.log.write(json.dumps(packet, ensure_ascii=False) + "\n")
        self.log.flush()

    def marker(self, rid, body, received):
        if rid in self.requests:
            original, reply = self.requests[rid]
            if original != body:
                return message("error", self.sid, rid, {"reason": "id_conflict"})
            return reply
        code = body.get("code")
        src, req = body.get("source_usec"), body.get("requested_usec")
        reason = None
        if self.report["driver"] == "none":
            reason = "markers_disabled"
        elif type(code) is not int or not 1 <= code <= 255:
            reason = "invalid_code"
        elif not (valid_id(body.get("event_id")) and isinstance(body.get("event_tag"), str)
                  and body.get("clock_id") == self.report["source_clock"]
                  and type(src) is int and type(req) is int and 0 <= src <= req):
            reason = "invalid_source"
        elif self.queue.qsize() >= QUEUE_SIZE:
            reason = "queue_full"
        state = "rejected" if reason else "accepted"
        self.counts[state] += 1
        details = dict(clock_id=CLOCK, received_usec=received)
        if reason:
            details["reason"] = reason
        reply = message("marker." + state, self.sid, rid, details)
        self.requests[rid] = (body, reply)
        self.audit(message("marker.request", self.sid, rid, body))
        self.audit(reply)
        if not reason:
            self.queue.put_nowait((rid, body))
        elif self.feed:
            self.feed.add(body, state, received, reason)
        return reply

    def dispatch(self, code):
        start = now()
        if self.stop_reason or self.ws.state != State.OPEN:
            return dict(status="cancelled", reason=self.stop_reason or "disconnected")
        try:
            result = self.output.send(code)
        except Exception as exc:
            result = dict(status="failed", reason=type(exc).__name__)
        return dict(result, send_started_usec=start, send_returned_usec=now())

    async def process(self):
        try:
            await self.drain()
        except OSError:
            await self.interrupt("audit_failed")

    async def drain(self):
        while (item := await self.queue.get()) is not None:
            rid, body = item
            if self.stop_reason:
                result = dict(status="cancelled", reason=self.stop_reason)
            else:
                result = await asyncio.to_thread(self.dispatch, body["code"])
            self.counts[result["status"]] += 1
            result.update(driver=self.report["driver"], clock_id=CLOCK)
            reply = message("marker.result", self.sid, rid, result)
            self.requests[rid] = (body, reply)
            self.audit(reply)
            if self.feed:
                self.feed.add(body, result["status"], result.get("send_started_usec", now()), result.get("reason", ""))
            try:
                await self.ws.send(json.dumps(reply))
            except ConnectionClosed:
                self.stop_reason = self.stop_reason or "disconnected"
            if result["status"] == "failed":
                await self.interrupt("driver_failed")

    async def close(self, reason=None):
        if self.monitor:
            self.stop_monitor.set()
            await self.monitor
        self.stop_reason = self.stop_reason or reason
        if self.worker:
            self.queue.put_nowait(None)
            await self.worker
        if self.output:
            try:
                await asyncio.to_thread(self.output.close)
            except Exception:
                self.stop_reason = self.stop_reason or "device_close_failed"
        if self.recorder:
            try:
                archive = await asyncio.to_thread(self.recorder.close, self.folder)
                self.report["obs"].update(archive or {"status": "failed"})
                if archive and archive.get("scene_changed"):
                    self.stop_reason = "scene_changed"
                elif archive and archive.get("paused"):
                    self.stop_reason = "obs_paused"
            except Exception as exc:
                self.stop_reason = "archive_failed"
                self.report["obs"] = dict(status="failed", reason=type(exc).__name__)
        try:
            self.log.close()
        except OSError:
            self.stop_reason = "audit_failed"
        self.report["status"] = "interrupted" if self.stop_reason else "closed"
        if self.stop_reason:
            self.report["reason"] = self.stop_reason
        self.save()
        print(f"{self.sid} {self.report['status']} {dict(self.counts)} {self.stop_reason or ''}", flush=True)
        return self.report


class Bridge:
    def __init__(self, cfg, token, desktop=None):
        self.cfg, self.token = cfg, token
        self.desktop = desktop
        self.active = None

    @property
    def busy(self):
        return self.active is not None

    async def authorize(self, ws, body):
        cfg = copy(self.cfg)
        cfg.target = None
        if self.desktop:
            cfg = await self.desktop.authorize(ws, body, cfg, self.token)
        elif body.get("token") != self.token:
            return None
        if cfg and (self.desktop or cfg.managed):
            cfg.target = target_for(body)
        return cfg

    async def handle(self, ws):
        if ws.request.path != "/v1":
            await ws.close(1008, "invalid_path")
            return
        paired = session = None
        owns = False
        try:
            async for raw in ws:
                received = now()
                try:
                    packet = json.loads(raw)
                except ValueError:
                    packet = {}
                if not isinstance(packet, dict):
                    packet = {}
                sid, rid, kind, body = (packet.get(k) for k in ("session_id", "request_id", "type", "body"))

                async def reply(name, data):
                    await ws.send(json.dumps(message(name, sid, rid, data)))

                error = None
                if ws.state != State.OPEN or (session and session.stop_reason):
                    break
                if packet.get("v") != VERSION:
                    error = "unsupported_version"
                elif not valid_id(sid) or not valid_id(rid) or not isinstance(body, dict):
                    error = "invalid_request"
                elif not paired:
                    if kind != "hello":
                        error = "pairing_failed"
                    elif not valid_id(body.get("clock_id")):
                        error = "invalid_clock"
                    elif not (cfg := await self.authorize(ws, body)):
                        error = "site_denied" if self.desktop else "pairing_failed"
                    else:
                        paired = (sid, body["clock_id"])
                        info = dict(clock_id=CLOCK, driver=cfg.driver, record=cfg.obs)
                        check = body.get("check")
                        if isinstance(check, dict):
                            if self.busy:
                                info["check"] = "busy"
                            elif check.get("record") and (self.desktop or cfg.managed) and not cfg.target:
                                info["check"] = "window_missing"
                            else:
                                info["check"] = await asyncio.to_thread(
                                    check_devices, cfg, check.get("driver"), check.get("record") is True)
                        await reply("hello.ok", info)
                elif sid != paired[0]:
                    error = "session_mismatch"
                elif kind == "clock.ping" and type(body.get("t0_usec")) is int:
                    await reply("clock.pong", dict(t0_usec=body["t0_usec"], t1_usec=received,
                                                  t2_usec=now(), clock_id=CLOCK))
                elif kind == "session.open" and not session:
                    if self.busy:
                        error = "busy"
                    elif body.get("driver") not in ("none", cfg.driver) or type(body.get("record")) is not bool or (body["record"] and not cfg.obs):
                        error = "unsupported_capability"
                    elif body["record"] and (self.desktop or cfg.managed) and not cfg.target:
                        error = "window_missing"
                    else:
                        owns = True
                        self.active = session = Session(cfg, ws, sid, paired[1], body)
                        try:
                            await session.open()
                        except FileExistsError:
                            session = None
                            error = "session_exists"
                        except Exception as exc:
                            if not session.log:
                                session = None
                            error = str(exc) if str(exc) in ("obs_busy", "obs_audio", "window_missing", "lsl_no_consumer") else "device_open_failed"
                            if session:
                                session.stop_reason = session.stop_reason or error
                            print("Device open failed:", type(exc).__name__, flush=True)
                        else:
                            if self.desktop:
                                self.desktop.watch(session)
                            await reply("session.ready", session.report)
                elif kind == "marker.request" and session:
                    response = session.marker(rid, body, received)
                    await ws.send(json.dumps(response))
                elif kind == "session.close" and session:
                    session.report["sdk_counts"] = body.get("counts")
                    closing, session = session, None
                    result = await closing.close()
                    self.active = None
                    owns = False
                    await reply("session.closed", result)
                    break
                else:
                    error = "invalid_state"
                if error:
                    await reply("error", {"reason": error})
                    break
            # The client closes after reading the final reply. Godot discards
            # queued packets when it observes a close frame in the same poll.
            if session:
                closing, session = session, None
                await closing.close("disconnected")
                self.active = None
                owns = False
            try:
                await asyncio.wait_for(ws.wait_closed(), timeout=2)
            except asyncio.TimeoutError:
                pass
        except ConnectionClosed:
            pass
        except OSError:
            if session:
                session.stop_reason = "audit_failed"
            await ws.close(1011, "audit_failed")
        finally:
            try:
                if session:
                    await session.close("disconnected")
            finally:
                if owns:
                    self.active = None
