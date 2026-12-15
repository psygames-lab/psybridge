import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import InvalidStatus

from psybridge.__main__ import parse_args
from psybridge.capture import target_for
from psybridge.devices import MarkerOutput, check_devices, connect_obs
from psybridge.service import Bridge, Session, message


class ServiceTest(unittest.IsolatedAsyncioTestCase):
    def test_native_capture_requires_a_window_handle(self):
        for sdk in ("psygodot", "psyunreal", "psyunity"):
            for window in (None, 0, -1, True, "123"):
                self.assertIsNone(target_for(dict(sdk=sdk, window=window)))
            self.assertEqual(target_for(dict(sdk=sdk, window=123)), 123)
        self.assertIsNone(target_for(dict(sdk="unknown", window=123)))

    async def test_managed_unity_video_rejects_missing_handle(self):
        self.cfg.managed = self.cfg.obs = True
        self.ws = await self.enterAsyncContext(connect(self.url))
        await self.ask("hello", dict(token="test-key", clock_id="stopwatch", sdk="psyunity"))
        with patch("psybridge.service.Recorder") as recorder:
            reply = await self.ask("session.open", dict(driver="none", record=True))
            self.assertEqual(reply["body"]["reason"], "window_missing")
            recorder.assert_not_called()

    async def test_managed_unreal_video_targets_only_the_game(self):
        self.cfg.managed = self.cfg.obs = True
        self.ws = await self.enterAsyncContext(connect(self.url))
        with patch("psybridge.service.Recorder") as recorder:
            client = recorder.return_value
            client.start.return_value = {"status": "recording"}
            client.close.return_value = {"status": "archived", "video": "sample.mkv"}
            await self.ask("hello", dict(token="test-key", clock_id="ue.platform_time",
                                         sdk="psyunreal", sdk_version="0.3.0", window=123))
            ready = await self.ask("session.open", dict(driver="mock", record=True))
            self.assertEqual(ready["type"], "session.ready")
            self.assertEqual(client.start.call_args.args[0], 123)
            closed = await self.ask("session.close", dict(counts={}))
            self.assertEqual(closed["body"]["obs"]["status"], "archived")
            client.close.assert_called_once_with(self.folder / "s1")

    async def asyncSetUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = parse_args(["--output", str(self.folder)])
        self.bridge = Bridge(self.cfg, "test-key")
        self.server = await self.enterAsyncContext(serve(self.bridge.handle, "127.0.0.1", 0,
                                                        origins=[None, self.cfg.origin]))
        self.url = f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/v1"
        self.request = dict(event_id="e1", event_tag="hit", clock_id="game",
                            source_usec=55, requested_usec=72, code=17)

    async def ask(self, kind, body, rid=None):
        packet = message(kind, "s1", rid or kind, body)
        await self.ws.send(json.dumps(packet))
        return await self.receive()

    async def receive(self):
        return json.loads(await asyncio.wait_for(self.ws.recv(), 3))

    async def pair(self, token="test-key"):
        self.ws = await self.enterAsyncContext(connect(self.url))
        return await self.ask("hello", dict(token=token, clock_id="game", sdk="test", sdk_version="0.1"))

    async def start(self):
        self.assertEqual((await self.pair())["type"], "hello.ok")
        ready = await self.ask("session.open", dict(driver=self.cfg.driver, record=False))
        self.assertEqual(ready["type"], "session.ready")

    async def test_preflight_does_not_start_a_session(self):
        self.cfg.obs = True
        self.ws = await self.enterAsyncContext(connect(self.url))
        body = dict(token="test-key", clock_id="game", sdk="test", sdk_version="0.1",
                    check={"driver": "mock", "record": True})
        with patch("psybridge.devices.Recorder") as recorder:
            client = recorder.return_value.client
            client.get_record_status.return_value.output_active = False
            reply = await self.ask("hello", body)
            self.assertEqual(reply["body"]["check"], "ready")
            recorder.return_value.disconnect.assert_called_once()
            recorder.return_value.start.assert_not_called()
        self.assertFalse(self.bridge.busy)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_no_device_probe_before_authorization(self):
        self.ws = await self.enterAsyncContext(connect(self.url))
        with patch("psybridge.service.check_devices") as check:
            reply = await self.ask("hello", dict(token="bad", clock_id="game", sdk="test",
                                                 sdk_version="0.1", check={"driver":"mock", "record":True}))
            self.assertEqual(reply["body"]["reason"], "pairing_failed")
            check.assert_not_called()

    async def test_auth_busy_and_device_selection(self):
        with self.assertRaises(InvalidStatus):
            async with connect(self.url, origin="http://example.invalid"):
                pass
        self.assertEqual((await self.pair("bad"))["body"]["reason"], "pairing_failed")
        await self.pair()
        denied = await self.ask("session.open", dict(driver="lsl", record=False))
        self.assertEqual(denied["body"]["reason"], "unsupported_capability")
        await self.start()
        await self.pair()
        busy = await self.ask("session.open", dict(driver="mock", record=False))
        self.assertEqual(busy["body"]["reason"], "busy")

    async def test_repeated_codes_duplicate_request_and_drain(self):
        await self.start()
        first = await self.ask("marker.request", self.request, "r1")
        self.assertEqual(first["type"], "marker.accepted")
        result = await self.receive()
        self.assertEqual(result["body"]["status"], "simulated")
        self.assertEqual(await self.ask("marker.request", self.request, "r1"), result)
        rejected = await self.ask("marker.request", dict(self.request, code=0), "bad")
        self.assertEqual(rejected["body"]["reason"], "invalid_code")
        await self.ask("marker.request", dict(self.request, event_id="e2"), "r2")
        self.assertEqual((await self.ask("session.close", {"counts": {"sent": 3}}))["type"], "marker.result")
        closed = await self.receive()
        self.assertEqual(closed["body"]["counts"], {"accepted": 2, "rejected": 1, "simulated": 2})
        audit = (self.folder / "s1/markers.jsonl").read_text()
        self.assertEqual(audit.count("marker.request"), 3)
        self.assertNotIn("test-key", audit)

    async def test_disconnect_releases_session(self):
        await self.start()
        await self.ws.close()
        for _ in range(100):
            if not self.bridge.busy:
                break
            await asyncio.sleep(0.01)
        report = json.loads((self.folder / "s1/bridge.json").read_text())
        self.assertEqual(report["status"], "interrupted")
        await self.pair()
        reply = await self.ask("session.open", dict(driver="mock", record=False))
        self.assertEqual(reply["body"]["reason"], "session_exists")

    async def test_device_error_is_terminal(self):
        with patch.object(MarkerOutput, "send", side_effect=IOError):
            await self.start()
            await self.ask("marker.request", self.request)
            self.assertEqual((await self.receive())["body"]["status"], "failed")
            await self.ws.wait_closed()
        self.assertTrue((self.folder / "s1/markers.jsonl").read_text().count("failed"))

    async def test_audit_failure_releases_recording_and_marker_device(self):
        original = Session.audit

        def fail_result(session, packet):
            if packet["type"] == "marker.result":
                raise OSError("storage full")
            original(session, packet)

        with patch("psybridge.service.Recorder") as obs, patch.object(MarkerOutput, "close") as release, \
                patch.object(Session, "audit", fail_result):
            obs.return_value.start.return_value = {"status": "recording"}
            obs.return_value.close.return_value = {"status": "archived"}
            self.cfg.obs = True
            await self.pair()
            await self.ask("session.open", dict(driver="mock", record=True))
            await self.ask("marker.request", self.request)
            await asyncio.wait_for(self.ws.wait_closed(), 2)
            for _ in range(100):
                if not self.bridge.busy:
                    break
                await asyncio.sleep(0.01)
            obs.return_value.close.assert_called_once()
            release.assert_called_once()
            report = json.loads((self.folder / "s1/bridge.json").read_text())
            self.assertEqual(report["reason"], "audit_failed")

    async def test_waits_for_obs_status_before_stopping_recording(self):
        checking = threading.Event()
        release = threading.Event()

        def check():
            checking.set()
            release.wait(3)

        with patch("psybridge.service.Recorder") as obs:
            recorder = obs.return_value
            recorder.start.return_value = {"status": "recording"}
            recorder.is_paused.side_effect = check
            recorder.scene_changed.return_value = False
            recorder.close.return_value = {"status": "archived"}
            self.cfg.obs = True
            await self.pair()
            await self.ask("session.open", dict(driver="none", record=True))
            self.assertTrue(await asyncio.to_thread(checking.wait, 2))
            closing = asyncio.create_task(self.ask("session.close", {"counts": {}}))
            await asyncio.sleep(0.05)
            recorder.close.assert_not_called()
            release.set()
            self.assertEqual((await closing)["body"]["obs"]["status"], "archived")

    async def test_paused_obs_is_stopped_and_session_fails(self):
        with patch("obsws_python.ReqClient") as client:
            obs = client.return_value
            status = obs.get_record_status.return_value
            status.output_active = False
            status.output_paused = False
            obs.start_record.side_effect = lambda: setattr(status, "output_active", True)
            obs.get_current_program_scene.return_value.scene_name = "test"
            source = self.folder / "test.mkv"
            source.write_bytes(b"partial")
            obs.stop_record.return_value.output_path = str(source)
            self.cfg.obs = True
            await self.pair()
            await self.ask("session.open", dict(driver="none", record=True))
            status.output_paused = True
            result = await self.ask("session.close", {"counts": {}})
            obs.stop_record.assert_called_once()
            self.assertEqual(result["body"]["reason"], "obs_paused")
            self.assertEqual(result["body"]["status"], "interrupted")
            self.assertEqual((self.folder / "s1/s1_gameplay.mkv").read_bytes(), b"partial")

    async def test_occupied_obs_not_stopped(self):
        with patch("obsws_python.ReqClient") as client:
            client.return_value.get_record_status.return_value.output_active = True
            self.cfg.obs = True
            await self.pair()
            result = await self.ask("session.open", dict(driver="none", record=True))
            self.assertEqual(result["body"]["reason"], "obs_busy")
            await self.ws.close()
            await asyncio.sleep(0.05)
            client.return_value.stop_record.assert_not_called()


class DeviceTest(unittest.TestCase):
    def test_obs_preflight_matches_managed_and_never_records(self):
        with patch.dict("os.environ", {"PSY_OBS_PASSWORD": ""}):
            cfg = parse_args(["--check-obs"])
            self.assertIsNone(cfg.obs_port)
            self.assertEqual(parse_args(["--check-obs", "--obs-port", "4457"]).obs_port, 4457)
        with patch("psybridge.devices.Recorder") as recorder:
            client = recorder.return_value.client
            client.get_record_status.return_value.output_active = False
            self.assertEqual(check_devices(cfg, "none", True), "ready")
            client.get_record_status.return_value.output_active = True
            self.assertEqual(check_devices(cfg, "none", True), "obs_busy")
            self.assertEqual(recorder.return_value.disconnect.call_count, 2)
            client.start_record.assert_not_called()
            client.stop_record.assert_not_called()

    def test_managed_obs_launch_and_reuse(self):
        with tempfile.TemporaryDirectory() as local, patch.dict("os.environ", {"LOCALAPPDATA": local, "PSY_OBS_PASSWORD": ""}):
            root = Path(local) / "PsyGodotCapture/obs"
            binary = root / "bin/64bit/obs64.exe"
            binary.parent.mkdir(parents=True)
            binary.touch()
            path = root / "config/obs-studio/plugin_config/obs-websocket/config.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(server_enabled=True, server_port=4456, server_password="fixture")))
            cfg = parse_args(["--managed", "--obs"])
            with patch("obsws_python.ReqClient") as client, patch("subprocess.Popen") as launch, patch("time.sleep"):
                connected = client.return_value
                connected.get_record_status.return_value.output_active = False
                client.side_effect = [ConnectionRefusedError(), connected, connected, connected]
                self.assertEqual(check_devices(cfg, "none", True), "ready")
                self.assertEqual(check_devices(cfg, "mock", True), "ready")
                launch.assert_called_once()
                self.assertNotIn("fixture", str(launch.call_args))
                client.assert_called_with(host="127.0.0.1", port=4456, password="fixture", timeout=5)
                connected.start_record.assert_not_called()
                connected.stop_record.assert_not_called()
                connect_obs(parse_args(["--managed", "--obs", "--obs-port", "4555"]).obs_port)
                client.assert_called_with(host="127.0.0.1", port=4555, password="", timeout=5)

    def test_missing_obs_client_is_distinct_from_unreachable_server(self):
        cfg = parse_args(["--obs"])
        with patch("psybridge.devices.Recorder", side_effect=ImportError):
            self.assertEqual(check_devices(cfg, "none", True), "obs_dependency_missing")
        with patch("psybridge.devices.Recorder", side_effect=ConnectionRefusedError):
            self.assertEqual(check_devices(cfg, "none", True), "obs_unreachable")

    def test_serial_loopback(self):
        output = MarkerOutput("loop", "test", None, 115200)
        try:
            self.assertEqual(output.send(42)["status"], "simulated")
        finally:
            output.close()

    def test_lsl_receives_repeated_codes(self):
        import pylsl
        import uuid
        sid = str(uuid.uuid4())
        output = MarkerOutput("lsl", sid, None, 115200)
        try:
            inlet = pylsl.StreamInlet(pylsl.resolve_byprop("source_id", sid, timeout=3)[0])
            inlet.open_stream(timeout=3)
            self.assertTrue(output.out.wait_for_consumers(3))
            for code in (17, 17, 242):
                reply = output.send(code)
                sample, stamp = inlet.pull_sample(timeout=2)
                self.assertEqual(sample, [code])
                self.assertAlmostEqual(stamp, reply["lsl_seconds"])
            inlet.close_stream()
        finally:
            output.close()
