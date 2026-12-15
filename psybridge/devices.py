"""Only the service operator selects device endpoints."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from .capture import WindowScene


def check_devices(config, driver, record):
    """Authenticated readiness probe. Never send a marker or start a recording."""
    if driver not in ("none", config.driver):
        return "driver_mismatch"
    try:
        if driver == "serial":
            from serial.tools.list_ports import comports

            if config.serial_port not in [p.device for p in comports()]:
                return "serial_missing"
        elif driver == "lsl":
            from pylsl import library_version

            library_version()
        elif driver == "loop":
            MarkerOutput("loop", "", None, config.baud).close()
    except Exception:
        return "driver_unavailable"
    if record:
        if not config.obs:
            return "obs_disabled"
        try:
            recorder = Recorder(config.obs_port)
            try:
                if recorder.client.get_record_status().output_active:
                    return "obs_busy"
                if target := getattr(config, "target", None):
                    recorder.scene.prepare(target, activate=False)
            finally:
                recorder.disconnect()
        except RuntimeError as exc:
            return str(exc) if str(exc) in ("window_missing", "obs_busy", "obs_audio") else "obs_unavailable"
        except ImportError:
            return "obs_dependency_missing"
        except (ConnectionRefusedError, TimeoutError):
            return "obs_unreachable"
        except Exception:
            return "obs_unavailable"
    return "ready"


class MarkerOutput:
    def __init__(self, driver, sid, port, baud):
        self.driver = driver
        self.out = None
        if driver == "lsl":
            from pylsl import StreamInfo, StreamOutlet, local_clock

            self.clock = local_clock
            self.out = StreamOutlet(StreamInfo("PsyGames", "Markers", 1, 0, "int32", sid))
        elif driver == "serial":
            from serial import Serial

            self.out = Serial(port, baud, write_timeout=0.5)
        elif driver == "loop":
            from serial import serial_for_url

            self.out = serial_for_url("loop://", timeout=0.5, write_timeout=0.5)

    def send(self, code):
        if self.driver == "lsl":
            if not self.out.have_consumers():
                raise RuntimeError("lsl_no_consumer")
            stamp = self.clock()
            self.out.push_sample([code], timestamp=stamp)
            return {"status": "driver_returned", "lsl_seconds": stamp}
        if self.driver in ("serial", "loop"):
            value = bytes([code])
            if self.out.write(value) != 1:
                raise IOError("short_write")
            if self.driver == "serial":
                return {"status": "driver_returned"}
            if self.out.read(1) != value:
                raise IOError("loopback_mismatch")
        return {"status": "simulated"}

    def close(self):
        if self.driver in ("serial", "loop"):
            self.out.close()
        self.out = None


def connect_obs(port):
    from obsws_python import ReqClient

    # Only managed launches without explicit OBS settings request discovery.
    local = os.getenv("LOCALAPPDATA")
    if port is None and local:
        root = Path(local) / "PsyGodotCapture/obs"
        binary = root / "bin/64bit/obs64.exe"
        config = root / "config/obs-studio/plugin_config/obs-websocket/config.json"
        portable = binary.is_file() and config.is_file()
        if not portable and os.getenv("APPDATA"):
            config = Path(os.environ["APPDATA"]) / "obs-studio/plugin_config/obs-websocket/config.json"
        if config.is_file():
            settings = json.loads(config.read_text(encoding="utf-8-sig"))
            if not settings.get("server_enabled"):
                raise ConnectionRefusedError("OBS WebSocket disabled")

            def connect():
                return ReqClient(host="127.0.0.1", port=int(settings["server_port"]),
                                 password=settings.get("server_password", ""), timeout=5)

            try:
                return connect()
            except ConnectionRefusedError:
                if not portable:
                    raise
            subprocess.Popen([str(binary), "--portable", "--minimize-to-tray",
                              "--disable-shutdown-check", "--disable-updater"],
                             cwd=binary.parent, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 9
            while time.monotonic() < deadline:
                time.sleep(0.25)
                try:
                    return connect()
                except ConnectionRefusedError:
                    continue
            raise TimeoutError("Portable OBS did not start")
    return ReqClient(host="127.0.0.1", port=port or 4455,
                     password=os.getenv("PSY_OBS_PASSWORD", ""), timeout=5)


class Recorder:
    def __init__(self, port):
        self.client = connect_obs(port)
        self.owned = False
        self.scene = WindowScene(self.client)

    def disconnect(self):
        try:
            self.scene.restore()
        finally:
            self.client.disconnect()

    def start(self, target=None, check_active=None):
        if self.client.get_record_status().output_active:
            raise RuntimeError("obs_busy")
        if target:
            self.scene.prepare(target, activate=True)
        scene = self.client.get_current_program_scene().scene_name
        if target and scene != self.scene.name:
            raise RuntimeError("window_missing")
        if check_active:
            check_active()
        self.client.start_record()
        self.owned = True
        for _ in range(50):
            if self.client.get_record_status().output_active:
                return {"scene": scene, "status": "recording"}
            time.sleep(0.1)
        raise RuntimeError("obs_timeout")

    def is_paused(self):
        status = self.client.get_record_status()
        if not status.output_active:
            self.owned = False
            raise RuntimeError("obs_stopped")
        return status.output_paused

    def scene_changed(self):
        return self.scene.created and self.client.get_current_program_scene().scene_name != self.scene.name

    def close(self, folder):
        try:
            if self.owned:
                paused = self.is_paused()
                changed = self.scene_changed()
                source = Path(self.client.stop_record().output_path)
                self.owned = False
                target = folder / (folder.name + "_gameplay" + source.suffix)
                for i in range(51):
                    try:
                        # Wait for OBS to release the muxer before a cross-volume move.
                        staged = source.with_name(folder.name + source.suffix)
                        if staged != source:
                            if staged.exists():
                                raise FileExistsError(staged)
                            source.rename(staged)
                        break
                    except PermissionError:
                        if i == 50:
                            raise
                        time.sleep(0.1)
                if target.exists() and staged != target:
                    raise FileExistsError(target)
                if staged != target:
                    shutil.move(staged, target)
                if not target.stat().st_size:
                    raise IOError("empty_recording")
                return {"status": "archived", "video": target.name, "paused": paused, "scene_changed": changed}
        finally:
            self.disconnect()
