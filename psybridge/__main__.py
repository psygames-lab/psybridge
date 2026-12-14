import argparse
import asyncio
import os
import secrets
from pathlib import Path

from websockets.asyncio.server import serve

from .service import Bridge


def parse_args(args=None):
    p = argparse.ArgumentParser(description="Local PsyGames WebSocket service")
    p.add_argument("--port", type=int, default=18761)
    p.add_argument("--output", type=Path, default=Path("output"))
    p.add_argument("--origin", default="http://127.0.0.1:8000")
    p.add_argument("--driver", choices=["mock", "loop", "lsl", "serial"], default="mock")
    p.add_argument("--serial-port")
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--obs", action="store_true", help="Enable access to a running OBS instance")
    p.add_argument("--obs-port", type=int, default=4455)
    config = p.parse_args(args)
    if config.driver == "serial" and not config.serial_port:
        p.error("--serial-port is required for serial")
    return config


async def run(config):
    token = os.getenv("PSY_TOKEN") or secrets.token_urlsafe(16)
    bridge = Bridge(config, token)
    async with serve(bridge.handle, "127.0.0.1", config.port,
                     origins=[None, config.origin], max_size=16384) as server:
        port = server.sockets[0].getsockname()[1]
        print(f"ws://127.0.0.1:{port}/v1  driver={config.driver}  OBS={config.obs}"
              f"  output={config.output.resolve()}", flush=True)
        if not os.getenv("PSY_TOKEN"):
            print(f"Pairing code (this run): {token}", flush=True)
        await asyncio.Future()


def main():
    try:
        asyncio.run(run(parse_args()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
