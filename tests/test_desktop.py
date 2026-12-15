import asyncio
import json
import tempfile
import threading
from unittest.mock import patch
import unittest
from pathlib import Path

from websockets.asyncio.client import connect

from psybridge.__main__ import parse_args
from psybridge.desktop import Desktop
from psybridge.service import message


class DesktopTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = parse_args(["--desktop", "--port", "0", "--output", str(self.root / "web")])
        self.app = Desktop(self.cfg, self.root)
        self.task = asyncio.create_task(self.app.run())
        async with asyncio.timeout(3):
            while not self.app.ready:
                await asyncio.sleep(0.01)
        self.url = f"ws://127.0.0.1:{self.cfg.port}/v1"
        self.origin = "https://games.example"

    async def asyncTearDown(self):
        self.app.stop.set()
        await self.task
        self.assertFalse(self.app.discovery.exists())

    async def hello(self, origin, **options):
        ws = await self.enterAsyncContext(connect(self.url, origin=origin))
        body = dict(sdk="psyweb", desktop=True, clock_id="web", driver="mock")
        body.update(options)
        await ws.send(json.dumps(message("hello", "game", "hello", body)))
        return ws

    async def answer(self, allowed):
        async with asyncio.timeout(2):
            while not self.app.pending:
                await asyncio.sleep(0.01)
        site, future = self.app.pending
        self.assertEqual(site, self.origin)
        future.set_result(allowed)

    async def test_unity_video_uses_native_session_folder_and_window(self):
        info = json.loads(self.app.discovery.read_text())
        self.assertIn("psyunity", info["native_windows"])
        folder = self.root / "Unity"
        ws = await self.hello(None, sdk="psyunity", desktop=False, token=info["token"],
                              window=123, output=str(folder), driver="none")
        self.assertEqual(json.loads(await ws.recv())["type"], "hello.ok")
        with patch("psybridge.service.Recorder") as recorder:
            client = recorder.return_value
            client.start.return_value = {"status": "recording"}
            client.close.return_value = {"status": "archived", "video": "game_gameplay.mkv"}
            await ws.send(json.dumps(message("session.open", "game", "open", dict(driver="none", record=True))))
            self.assertEqual(json.loads(await ws.recv())["type"], "session.ready")
            self.assertEqual(client.start.call_args.args[0], 123)
            await ws.send(json.dumps(message("session.close", "game", "close", dict(counts={}))))
            self.assertEqual(json.loads(await ws.recv())["body"]["obs"]["status"], "archived")
            client.close.assert_called_once_with(folder / "game")

    async def test_native_video_check_requires_the_same_window_as_open(self):
        with patch("psybridge.service.target_for", return_value=None):
            ws = await self.hello(None, sdk="psygodot", desktop=False, token=self.app.bridge.token,
                                  check={"driver": "mock", "record": True})
            self.assertEqual(json.loads(await ws.recv())["body"]["check"], "window_missing")
            await ws.send(json.dumps(message("session.open", "game", "open", dict(driver="mock", record=True))))
            self.assertEqual(json.loads(await ws.recv())["body"]["reason"], "window_missing")

    async def test_revoke_while_waiting_for_lsl_does_not_start_obs(self):
        self.cfg.driver = "lsl"
        self.app.sites.add(self.origin)
        waiting, release = threading.Event(), threading.Event()

        def subscribe(timeout):
            waiting.set()
            return release.wait(2)

        with patch("psybridge.service.target_for", return_value="game"), \
                patch("psybridge.service.MarkerOutput") as output, patch("psybridge.service.Recorder") as recorder:
            output.return_value.driver = "lsl"
            output.return_value.out.wait_for_consumers.side_effect = subscribe
            ws = await self.hello(self.origin, driver="lsl")
            await ws.recv()
            await ws.send(json.dumps(message("session.open", "game", "open", dict(driver="lsl", record=True))))
            self.assertTrue(await asyncio.to_thread(waiting.wait, 2))
            await self.app.revoke(self.origin)
            release.set()
            async with asyncio.timeout(3):
                while self.app.bridge.busy:
                    await asyncio.sleep(0.01)
            recorder.assert_not_called()
            report = json.loads((self.root / "web/game/bridge.json").read_text())
            self.assertEqual(report["reason"], "site_revoked")
            self.assertNotEqual(report["lsl_source_id"], "game")
            self.assertEqual(output.call_args.args[1], report["lsl_source_id"])

    async def test_remember_revoke_and_ignore_web_output_path(self):
        ws = await self.hello(self.origin)
        await self.answer(True)
        self.assertEqual(json.loads(await ws.recv())["type"], "hello.ok")
        await ws.close()
        self.assertEqual(Desktop(self.cfg, self.root).sites, {self.origin})
        ws = await self.hello(self.origin, output=str(self.root / "other"))
        self.assertEqual(json.loads(await ws.recv())["type"], "hello.ok")
        await ws.send(json.dumps(message("session.open", "game", "open", dict(driver="mock", record=False))))
        self.assertEqual(json.loads(await ws.recv())["type"], "session.ready")
        await self.app.revoke(self.origin)
        await ws.wait_closed()
        self.assertEqual(ws.close_reason, "site_revoked")
        self.assertFalse((self.root / "other").exists())
        self.assertTrue((self.root / "web/game/bridge.json").exists())
        self.assertFalse(Desktop(self.cfg, self.root).sites)

    async def test_short_mock_session_keeps_unique_results_and_rejections(self):
        ws = await self.hello(None, token=self.app.bridge.token, sdk="psygodot")
        await ws.recv()

        async def send(kind, rid, body):
            await ws.send(json.dumps(message(kind, "game", rid, body)))
            return json.loads(await ws.recv())

        await send("session.open", "open", dict(driver="mock", record=False))
        marker = dict(code=243, event_id="e1", event_tag="sync_pulse", clock_id="web",
                      source_usec=1, requested_usec=2)
        await send("marker.request", "r1", marker)
        result = json.loads(await ws.recv())
        self.assertEqual(result["body"]["status"], "simulated")
        self.assertEqual(await send("marker.request", "r1", marker), result)
        await send("marker.request", "r2", dict(marker, code=256))
        await send("session.close", "close", {})
        feed = self.app.feed
        self.assertEqual(feed.total, 2)
        self.assertEqual(feed.report["status"], "closed")
        rejected, sent = [row for _, row in feed.rows]
        self.assertEqual(rejected.reason, "invalid_code")
        self.assertIsNone(rejected.receivers)
        self.assertEqual((sent.tag, sent.code), ("sync_pulse", 243))
        self.assertEqual(sent.receivers, ((243,), b"\xf3", (1, 1, 1, 1, 0, 0, 1, 1)))

    async def test_denied_site_and_native_credentials(self):
        ws = await self.hello(self.origin, token=self.app.bridge.token)
        await self.answer(False)
        self.assertEqual(json.loads(await ws.recv())["body"]["reason"], "site_denied")
        self.assertFalse(self.app.sites)
        native = await self.hello(None, sdk="psygodot")
        self.assertEqual(json.loads(await native.recv())["type"], "error")
        info = json.loads(self.app.discovery.read_text())
        native = await self.hello(None, sdk="psygodot", token=info["token"])
        self.assertEqual(json.loads(await native.recv())["type"], "hello.ok")
