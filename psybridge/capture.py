"""Temporary window-only capture for Windows games."""
import ctypes
import re
import secrets
import time

NATIVE_WINDOWS = ("psygodot", "psyunreal", "psyunity")


def target_for(body):
    if body.get("sdk") == "psyweb":
        tag = body.get("window")
        if isinstance(tag, str) and re.fullmatch(r"PsyWeb-[a-f0-9-]{36}", tag):
            return tag
    elif (body.get("sdk") in NATIVE_WINDOWS
          and type(body.get("window")) is int and body["window"] > 0):
        return body["window"]
    return None


def choose_window(items, target):
    if isinstance(target, int):
        title = ctypes.create_unicode_buffer(1024)
        if not ctypes.windll.user32.GetWindowTextW(ctypes.c_void_p(target), title, len(title)):
            raise RuntimeError("window_missing")
        title = title.value.replace("#", "#22").replace(":", "#3A")
    else:
        title = target
    matches = []
    for item in items:
        name = item["itemValue"]
        if not item["itemEnabled"]:
            continue
        if isinstance(target, int):
            if name.startswith(title + ":"):
                matches.append(name)
        elif name.startswith(title) and name.lower().endswith((":chrome.exe", ":msedge.exe", ":firefox.exe")):
            matches.append(name)
    if len(matches) != 1:
        raise RuntimeError("window_missing")
    return matches[0]


class WindowScene:
    def __init__(self, client):
        self.client = client
        self.name = "PsyBridge " + secrets.token_hex(4)
        self.source = self.name + " window"
        self.previous = None
        self.created = False

    def prepare(self, target, *, activate):
        c = self.client
        if c.get_studio_mode_enabled().studio_mode_enabled or any(
                output["outputActive"] for output in c.get_output_list().outputs):
            raise RuntimeError("obs_busy")
        for source in c.get_input_list().inputs:
            if source["inputKind"] in ("wasapi_input_capture", "wasapi_output_capture") and not c.get_input_mute(source["inputName"]).input_muted:
                raise RuntimeError("obs_audio")
        c.create_scene(self.name)
        self.created = True
        item = c.create_input(self.name, self.source, "window_capture", {}, True)
        # Browser title changes can reach the OS after the WebSocket request.
        for attempt in range(12):
            windows = c.get_input_properties_list_property_items(self.source, "window").property_items
            try:
                window = choose_window(windows, target)
                break
            except RuntimeError:
                if attempt == 11 or isinstance(target, int):
                    raise
                time.sleep(0.12)
        if not activate:
            return
        c.set_input_settings(self.source, dict(window=window, method=2, priority=0,
                                              client_area=True, cursor=False, capture_audio=True), True)
        video = c.get_video_settings()
        c.set_scene_item_transform(self.name, item.scene_item_id, {
            "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsWidth": video.base_width,
            "boundsHeight": video.base_height, "alignment": 5, "boundsAlignment": 0})
        self.previous = c.get_current_program_scene().scene_name
        c.set_current_program_scene(self.name)
        for _ in range(40):
            time.sleep(0.1)
            transform = c.get_scene_item_transform(self.name, item.scene_item_id).scene_item_transform
            if transform["sourceWidth"] > 0 and transform["sourceHeight"] > 0:
                # Let the scene transition finish before OBS writes its first frame.
                time.sleep(max(0, c.get_current_scene_transition().transition_duration) / 1000)
                return
        raise RuntimeError("window_missing")

    def restore(self):
        if self.created:
            if self.previous and self.client.get_current_program_scene().scene_name == self.name:
                self.client.set_current_program_scene(self.previous)
            self.client.remove_scene(self.name)
            self.created = False
