"""Only the service operator selects device endpoints."""
import os
import shutil
import time
from pathlib import Path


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


class Recorder:
    def __init__(self, port):
        from obsws_python import ReqClient

        self.client = ReqClient(host="127.0.0.1", port=port,
                                password=os.getenv("PSY_OBS_PASSWORD", ""), timeout=5)
        self.owned = False

    def start(self):
        if self.client.get_record_status().output_active:
            raise RuntimeError("obs_busy")
        scene = self.client.get_current_program_scene().scene_name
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

    def close(self, folder):
        try:
            if self.owned:
                paused = self.is_paused()
                source = Path(self.client.stop_record().output_path)
                self.owned = False
                target = folder / ("gameplay" + source.suffix)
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
                return {"status": "archived", "video": target.name, "paused": paused}
        finally:
            self.client.disconnect()
