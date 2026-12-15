import argparse
import asyncio
import json
import os
import secrets
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from websockets.asyncio.server import serve

from .devices import check_devices
from .service import Bridge


def parse_args(args=None):
    p = argparse.ArgumentParser(description="Local PsyGames WebSocket service")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--desktop", action="store_true", help="Run the Windows tray app")
    mode.add_argument("--check-obs", action="store_true", help="Check managed video readiness and exit without recording")
    mode.add_argument("--managed", action="store_true", help="Private launcher pipe, stop on stdin EOF")
    p.add_argument("--port", type=int, default=18761)
    p.add_argument("--output", type=Path, default=Path("output"))
    p.add_argument("--origin", default="http://127.0.0.1:8000")
    p.add_argument("--driver", choices=["mock", "loop", "lsl", "serial"], default="mock")
    p.add_argument("--serial-port")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--obs", action="store_true", help="Enable OBS access, including portable startup in managed mode")
    p.add_argument("--obs-port", type=int, help="Use an existing OBS on this port instead of portable startup")
    config = p.parse_args(args)
    if config.check_obs or config.desktop:
        config.obs = True
    discover_obs = (config.managed or config.check_obs or config.desktop) and not os.getenv("PSY_OBS_PASSWORD")
    if config.obs_port is None and not discover_obs:
        config.obs_port = 4455
    if config.driver == "serial" and not config.serial_port:
        p.error("--serial-port is required for serial")
    return config


async def run(config):
    if config.managed:
        if sys.stdin.isatty() or sys.stdout.isatty():
            raise SystemExit("--managed requires launcher pipes")
        config.port = 0
        token = secrets.token_urlsafe(24)
    else:
        token = os.getenv("PSY_TOKEN") or secrets.token_urlsafe(16)
    bridge = Bridge(config, token)
    async with serve(bridge.handle, "127.0.0.1", config.port,
                     origins=[None, config.origin], max_size=16384) as server:
        port = server.sockets[0].getsockname()[1]
        if config.managed:
            print(json.dumps({"port": port, "token": token}), flush=True)
            # The parent keeps stdin open for the lifetime of its private service.
            # The parent only reads the startup line. Keep later logs from filling the pipes.
            with open(os.devnull, "w") as sink, redirect_stdout(sink), redirect_stderr(sink):
                await asyncio.to_thread(sys.stdin.readline)
            return
        print(f"ws://127.0.0.1:{port}/v1  driver={config.driver}  OBS={config.obs}"
              f"  output={config.output.resolve()}", flush=True)
        if not os.getenv("PSY_TOKEN"):
            print(f"Pairing code (this run): {token}", flush=True)
        await asyncio.Future()


def main():
    config = parse_args()
    if config.desktop:
        from .desktop import launch
        return launch(config)
    if config.check_obs:
        with open(os.devnull, "w") as sink, redirect_stderr(sink):
            status = check_devices(config, "none", True)
        guidance = {
            "ready": "OBS is connected and idle.",
            "obs_busy": "OBS is already recording.",
            "obs_dependency_missing": "Install psybridge[obs] in the Bridge environment.",
            "obs_unreachable": "Install OBS Studio from https://obsproject.com/download if needed. Start OBS and enable WebSocket.",
            "obs_unavailable": "Check the OBS WebSocket port and password.",
        }
        print(status, guidance[status])
        raise SystemExit(0 if status == "ready" else 1)
    try:
        asyncio.run(run(config))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
