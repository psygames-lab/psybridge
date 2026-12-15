"""Windows tray and operator controls. The device loop never waits for Tk."""
import asyncio
import ctypes
import os
import sys
import threading
import winreg
from pathlib import Path
from tkinter import BooleanVar, filedialog, messagebox, ttk

import customtkinter as ui
import pystray
from PIL import Image, ImageTk
from serial.tools.list_ports import comports

from .desktop import Marker, mock_receivers
from .devices import check_devices

ASSETS = Path(__file__).with_name("assets")
PAPER, INK, PURPLE = "#fffbf3", "#310965", "#53069a"
SOFT, RULE, GOLD = "#f0e3ff", "#d9bff0", "#ffc735"
MUTED, WHITE, ERROR = "#715886", "#ffffff", "#aa2344"
DRIVERS = {"mock": "Mock", "lsl": "LSL", "serial": "Serial", "loop": "Serial loopback", "none": "Off"}
RESULTS = {"simulated": "Simulated", "driver_returned": "Driver returned", "echo": "Echo verified", "failed": "Failed",
           "rejected": "Rejected", "cancelled": "Cancelled"}


def font(size, bold=False):
    return ("Nunito Black" if bold else "Nunito Medium", size)


def row(parent, **pack):
    box = ui.CTkFrame(parent, fg_color="transparent", corner_radius=0)
    box.pack(fill="x", **pack)
    return box


def label(parent, text, size=15, color=INK, bold=False, **kwargs):
    return ui.CTkLabel(parent, text=text, text_color=color, font=font(size, bold), anchor="w",
                       height=size + 5, **kwargs)


def button(parent, text, action, primary=False, **kwargs):
    return ui.CTkButton(parent, text=text, command=action, font=font(14, True),
                        text_color=WHITE if primary else INK, width=90, height=34, corner_radius=10,
                        fg_color=PURPLE if primary else SOFT, hover_color=INK if primary else RULE, **kwargs)


def combo(parent, values, width, **options):
    return ui.CTkComboBox(parent, values=values, width=width, height=35, border_width=1,
                          font=font(15), state="readonly", fg_color=WHITE, border_color=RULE,
                          button_color=SOFT, button_hover_color=RULE, text_color=INK, **options)


PROTOCOL = r"Software\Classes\psybridge"
COMMAND = PROTOCOL + r"\shell\open\command"


def set_browser_launch(enabled):
    # The executable always starts the same local service. No URL arguments are executed.
    if enabled:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, PROTOCOL) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:PsyBridge")
            winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, COMMAND) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, f'"{sys.executable}"')
    else:
        for key in [COMMAND, PROTOCOL + r"\shell\open", PROTOCOL + r"\shell", PROTOCOL]:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)


class Panel:
    def __init__(self, state):
        self.state = state
        self.loop = asyncio.new_event_loop()
        for path in ASSETS.glob("*.ttf"):
            ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, 0)
        ui.set_appearance_mode("light")
        self.root = root = ui.CTk(fg_color=PAPER)
        root.title("PsyBridge Desktop")
        root.geometry("720x608")
        root.minsize(650, 590)
        root.protocol("WM_DELETE_WINDOW", root.withdraw)
        mark = Image.open(ASSETS / "psybridge.png")
        self.logo = ui.CTkImage(mark, size=(60, 60))
        self.icon = ImageTk.PhotoImage(mark.resize((64, 64), Image.Resampling.LANCZOS))
        root.after(300, lambda: root.iconphoto(True, self.icon))
        self.tray = pystray.Icon("PsyBridge", mark, "PsyBridge Desktop", pystray.Menu(
            pystray.MenuItem("Show PsyBridge", lambda: root.after(0, self.show), default=True),
            pystray.MenuItem("Open recordings", lambda: root.after(0, self.open_output)),
            pystray.MenuItem("Quit", lambda: root.after(0, self.quit))))
        self.prompt = self.site_list = self.last_session = self.error = None
        self.closing = False
        self.latest = 0
        self.rows = {}
        self.settings_open = False

        head = row(root, padx=22, pady=(8, 4))
        ui.CTkLabel(head, text="", image=self.logo).pack(side="left")
        label(head, "PsyBridge", 29, bold=True).pack(side="left", padx=9)
        self.switch = button(head, "Settings", self.toggle_settings)
        self.switch.pack(side="right")
        self.status = label(head, "Starting…", 14, PURPLE, True)
        self.status.pack(side="right", padx=18)
        ui.CTkFrame(root, height=2, fg_color=RULE).pack(fill="x")

        self.trust = ui.CTkFrame(root, fg_color="#ffefb5", corner_radius=13)
        self.allow = button(self.trust, "Trust site", lambda: self.answer(True), True)
        self.allow.pack(side="right", padx=(0, 12))
        self.deny = button(self.trust, "Deny", lambda: self.answer(False))
        self.deny.pack(side="right", padx=8)
        self.request = label(self.trust, "", 14, bold=True, wraplength=378, justify="left")
        self.request.pack(side="left", padx=14, pady=10)
        self.main = ui.CTkFrame(root, fg_color="transparent")
        self.main.pack(fill="both", expand=True, padx=24, pady=(14, 16))
        self.settings = ui.CTkFrame(root, fg_color="transparent")
        self.build_monitor()
        self.build_settings()

    def build_monitor(self):
        bar = row(self.main, pady=(0, 13))
        self.session = label(bar, "Waiting for a game", 17, bold=True)
        button(bar, "Open folder", self.open_output).pack(side="right")
        self.session.pack(side="left")
        self.stop = button(bar, "Stop session", self.stop_session)
        card = ui.CTkFrame(self.main, fg_color=WHITE, corner_radius=18, border_width=2, border_color=INK)
        card.pack(fill="x")
        top = row(card, padx=18, pady=(16, 12))
        self.code = ui.CTkLabel(top, text="–", font=font(34, True), text_color=INK,
                                fg_color=GOLD, width=86, height=69, corner_radius=14)
        self.code.pack(side="left", padx=(0, 16))
        self.follow = button(top, "Latest", self.follow_latest, True)
        self.preview = button(top, "Preview 243", self.preview_marker, True)
        self.tag = label(top, "Waiting for markers", 21, bold=True)
        self.tag.pack(anchor="w", pady=(6, 2))
        self.detail = label(top, "", 14, MUTED)
        self.detail.pack(anchor="w")
        self.receivers = ui.CTkFrame(card, fg_color=SOFT, corner_radius=12)
        self.receivers.pack(fill="x", padx=14, pady=(0, 14))
        self.receivers.columnconfigure((0, 1, 2), weight=1)
        for index, text in enumerate(("LSL · int32", "Serial · byte", "TTL · D7 to D0")):
            label(self.receivers, text, 13, PURPLE, True).grid(row=0, column=index, sticky="w", padx=18, pady=(10, 0))
        self.lsl = label(self.receivers, "–", 19, bold=True)
        self.serial = label(self.receivers, "–", 19, bold=True)
        self.lsl.grid(row=1, column=0, sticky="w", padx=18, pady=(0, 10))
        self.serial.grid(row=1, column=1, sticky="w", padx=18, pady=(0, 10))
        pins = ui.CTkFrame(self.receivers, fg_color="transparent")
        pins.grid(row=1, column=2, sticky="w", padx=18, pady=(0, 10))
        self.bits = [ui.CTkLabel(pins, text="·", text_color=INK, font=font(14, True), fg_color=WHITE,
                                 width=21, height=24, corner_radius=5) for _ in range(8)]
        for pin in self.bits:
            pin.pack(side="left", padx=1)

        bar = row(self.main, pady=(18, 7))
        label(bar, "Marker history", 18, bold=True).pack(side="left")
        self.count = label(bar, "0 events", 14, MUTED)
        self.count.pack(side="right")
        self.build_table()

    def build_table(self):
        scale = ui.ScalingTracker.get_widget_scaling(self.main)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", font=("Nunito Medium", -round(15 * scale)), foreground=INK,
                        background=PAPER, fieldbackground=PAPER, rowheight=round(31 * scale),
                        borderwidth=0, lightcolor=PAPER, darkcolor=PAPER)
        style.map("Treeview", background=[("selected", SOFT)], foreground=[("selected", INK)])
        style.configure("Treeview.Heading", font=("Nunito Black", -round(14 * scale)),
                        background=SOFT, foreground=PURPLE, borderwidth=0, padding=(4, 5))
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        columns = {"Elapsed": 95, "Event": 210, "Code": 70, "Result": 155}
        self.table = table = ttk.Treeview(self.main, columns=list(columns), show="headings",
                                          height=3, selectmode="browse")
        for name, width in columns.items():
            table.heading(name, text=name, anchor="w")
            table.column(name, width=round(width * scale), anchor="w")
        table.tag_configure("problem", foreground=ERROR)
        scroll = ui.CTkScrollbar(self.main, command=table.yview, button_color=RULE, button_hover_color=PURPLE)
        table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        table.pack(fill="both", expand=True)
        table.bind("<<TreeviewSelect>>", lambda event: self.display_marker())

    def build_settings(self):
        pane = self.settings
        label(pane, "Marker output", 18, bold=True).pack(anchor="w")
        bar = row(pane, pady=(6, 7))
        self.driver = combo(bar, [DRIVERS[key] for key in ("mock", "loop", "lsl", "serial")],
                            166, command=self.refresh_ports)
        self.driver.set(DRIVERS[self.state.cfg.driver])
        self.driver.pack(side="left")
        self.port = combo(bar, [], 110)
        self.port.set(self.state.cfg.serial_port or "")
        self.refresh_ports()
        button(bar, "Apply", self.apply, True).pack(side="left", padx=10)
        self.check = button(bar, "Check devices", self.diagnose)
        self.check.pack(side="left")
        self.health = label(pane, "Mock simulates LSL, serial and TTL receivers locally.", 14, MUTED)
        self.health.pack(anchor="w")
        label(pane, "Trusted websites", 18, bold=True).pack(anchor="w", pady=(20, 6))
        bar = row(pane)
        self.sites = combo(bar, [], 375)
        self.sites.pack(side="left")
        self.remove = button(bar, "Revoke", self.revoke)
        self.remove.pack(side="left", padx=10)
        if getattr(sys, "frozen", False):
            try:
                command = winreg.QueryValue(winreg.HKEY_CURRENT_USER, COMMAND)
            except FileNotFoundError:
                command = ""
            self.launch = BooleanVar(value=command == f'"{sys.executable}"')
            ui.CTkCheckBox(pane, text="Allow browser launch for this Windows user", variable=self.launch,
                           command=lambda: set_browser_launch(self.launch.get()), font=font(14),
                           fg_color=PURPLE, hover_color=INK, border_color=PURPLE, text_color=INK,
                           checkbox_height=19, checkbox_width=19, border_width=2).pack(anchor="w", pady=(12, 0))
        label(pane, "Web recordings", 18, bold=True).pack(anchor="w", pady=(20, 4))
        self.folder = label(pane, str(self.state.cfg.output), 14, MUTED, wraplength=565, justify="left")
        self.folder.pack(anchor="w")
        button(pane, "Change folder", self.choose_output).pack(anchor="w", pady=9)
        bar = row(pane, pady=16)
        label(bar, f"127.0.0.1:{self.state.cfg.port}", 14, MUTED).pack(side="left")
        button(bar, "Quit", self.quit).pack(side="right")
        button(bar, "Hide to tray", self.root.withdraw).pack(side="right", padx=10)

    def toggle_settings(self):
        self.settings_open = not self.settings_open
        self.switch.configure(text="Monitor" if self.settings_open else "Settings")
        self.main.pack_forget()
        self.settings.pack_forget()
        pane = self.settings if self.settings_open else self.main
        pane.pack(fill="both", expand=True, padx=24, pady=(16, 14))

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(500, lambda: self.root.attributes("-topmost", False))

    def refresh_ports(self, value=None):
        if self.driver.get() == "Serial":
            self.port.configure(values=[p.device for p in comports()])
            self.port.pack(side="left", after=self.driver, padx=(8, 0))
        else:
            self.port.pack_forget()

    def apply(self):
        cfg = self.state.cfg
        if self.driver.get() == "Serial" and not self.port.get().strip():
            self.health.configure(text="Choose a serial port first.")
            return
        cfg.driver = next(key for key, name in DRIVERS.items() if name == self.driver.get())
        cfg.serial_port = self.port.get().strip()
        self.state.save()
        if not self.state.feed:
            self.refresh_feed(None)
        self.health.configure(text=f"Saved for the next connection · {cfg.driver}")

    def diagnose(self):
        self.check.configure(state="disabled")
        self.health.configure(text="Checking OBS and marker output…")

        def probe():
            cfg = self.state.cfg
            marker = check_devices(cfg, cfg.driver, False)
            video = check_devices(cfg, "none", True)
            self.root.after(0, lambda: self.health.configure(text=f"{cfg.driver} · {marker}     OBS · {video}"))
            self.root.after(0, lambda: self.check.configure(state="normal"))

        threading.Thread(target=probe, daemon=True).start()

    def open_output(self):
        folder = self.last_session.folder if self.last_session else self.state.cfg.output
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def choose_output(self):
        folder = filedialog.askdirectory(parent=self.root)
        if folder:
            self.state.cfg.output = Path(folder)
            self.folder.configure(text=folder)
            self.state.save()

    def answer(self, allow):
        answer = self.prompt[1]
        self.loop.call_soon_threadsafe(lambda: None if answer.done() else answer.set_result(allow))

    def revoke(self):
        if self.sites.get():
            asyncio.run_coroutine_threadsafe(self.state.revoke(self.sites.get()), self.loop)

    def stop_session(self):
        session = self.state.bridge.active
        if session:
            asyncio.run_coroutine_threadsafe(session.interrupt("operator_stop"), self.loop)

    def quit(self):
        if self.state.bridge.busy and not messagebox.askyesno("Quit", "Interrupt the active session and finish saving?"):
            return
        self.closing = True
        self.loop.call_soon_threadsafe(self.state.stop.set)

    def preview_marker(self):
        self.draw_marker(Marker(0, "test_marker", 243, "simulated", "", mock_receivers(243)), "Local preview")
        self.preview.pack_forget()

    def follow_latest(self):
        self.table.selection_remove(*self.table.selection())
        self.table.yview_moveto(0)
        self.display_marker()

    def display_marker(self):
        selected = self.table.selection()
        if selected and selected[0] in self.rows:
            marker = self.rows[selected[0]]
            self.follow.pack(side="right", before=self.tag)
        else:
            self.follow.pack_forget()
            marker = next(reversed(self.rows.values()), None)
        if marker:
            self.draw_marker(marker, f"{marker.elapsed:.3f} s")

    def draw_marker(self, marker, source):
        self.code.configure(text=str(marker.code) if marker.code is not None else "–")
        self.tag.configure(text=(marker.tag or "Unknown event")[:30])
        result = RESULTS[marker.result]
        if marker.receivers:
            result = "Mock receivers · No hardware"
        elif marker.reason:
            result += " · " + marker.reason
        self.detail.configure(text=f"{source}   /   {result}", text_color=ERROR if marker.reason else MUTED)
        self.show_receivers(marker.receivers)

    def show_receivers(self, values):
        sample, serial, lines = values or (None, None, [None] * 8)
        self.lsl.configure(text=f"[{sample[0]}]" if sample else "–")
        self.serial.configure(text=f"0x{serial.hex().upper()}" if serial else "–")
        for pin, bit in zip(self.bits, lines):
            pin.configure(text="·" if bit is None else str(bit), fg_color=PURPLE if bit else WHITE,
                          text_color=WHITE if bit else INK)

    def refresh_feed(self, feed):
        if not feed or self.last_session is not feed:
            self.last_session = feed
            self.latest = 0
            self.rows.clear()
            self.table.delete(*self.table.get_children())
            self.count.configure(text="0 events")
            self.follow.pack_forget()
            self.preview.pack_forget()
            self.code.configure(text="–")
            self.tag.configure(text="Waiting for markers")
            self.show_receivers(None)
            self.detail.configure(text="Send a marker from Study Tools.", text_color=MUTED)
        driver = feed.report["driver"] if feed else self.state.cfg.driver
        if driver == "mock":
            if not self.receivers.winfo_manager():
                self.receivers.pack(fill="x", padx=14, pady=(0, 14))
            if not feed:
                self.preview.pack(side="right", before=self.tag)
        else:
            self.receivers.pack_forget()
            self.preview.pack_forget()
        if not feed or self.latest == feed.total:
            return
        snapshot = list(feed.rows)
        total = snapshot[0][0]
        for number, marker in reversed(snapshot[:total - self.latest]):
            key = str(number)
            self.rows[key] = marker
            result = RESULTS[marker.result]
            values = (f"{marker.elapsed:.3f} s", marker.tag, marker.code if marker.code is not None else "–", result)
            self.table.insert("", 0, iid=key, values=values, tags=("problem",) if marker.reason else ())
        while len(self.rows) > feed.rows.maxlen:
            oldest = next(iter(self.rows))
            self.table.delete(oldest)
            del self.rows[oldest]
        self.latest = total
        self.count.configure(text=f"Latest 100 of {total}" if total > 100 else f"{total} event" + ("s" if total != 1 else ""))
        self.display_marker()

    def update(self):
        state = self.state
        if not self.worker.is_alive():
            self.tray.stop()
            if self.error:
                messagebox.showerror("PsyBridge Desktop", self.error)
            self.root.destroy()
            return
        status = "Finishing…" if self.closing else "●  Online" if state.ready else "Starting…"
        if status != self.status.cget("text"):
            self.status.configure(text=status)
        if state.pending is not self.prompt:
            self.prompt = state.pending
            if self.prompt:
                if self.settings_open:
                    self.toggle_settings()
                self.request.configure(text=f"Trust {self.prompt[0]}?\nAllow recording and markers until revoked.")
                self.trust.pack(fill="x", before=self.main, padx=24, pady=(12, 0))
                self.show()
            else:
                self.trust.pack_forget()
        feed = state.feed
        if feed is not self.last_session or (feed and feed.total != self.latest):
            self.refresh_feed(feed)
        if feed:
            name = feed.label.removeprefix("http://").removeprefix("https://")
            if len(name) > 24:
                name = name[:23] + "…"
            info = f"{name}   /   {feed.report['status'].capitalize()}   ·   {DRIVERS[feed.report['driver']]}"
            if feed.video:
                info += " + Video"
        else:
            info = "Waiting for a game   ·   " + DRIVERS[state.cfg.driver]
        if info != self.session.cget("text"):
            self.session.configure(text=info)
        if state.bridge.busy and not self.stop.winfo_manager():
            self.stop.pack(side="right", padx=8, before=self.session)
        elif not state.bridge.busy and self.stop.winfo_manager():
            self.stop.pack_forget()
        sites = sorted(state.sites.copy())
        if self.site_list != sites:
            self.sites.configure(values=sites or ["No trusted websites"])
            self.sites.set(sites[0] if sites else "No trusted websites")
            self.remove.configure(state="normal" if sites else "disabled")
            self.site_list = sites
        self.root.after(100, self.update)

    def serve(self):
        try:
            self.loop.run_until_complete(self.state.run())
        except OSError as exc:
            self.error = f"Could not start PsyBridge. Check whether another service is running.\n{exc}"
        finally:
            self.loop.close()

    def run(self):
        self.refresh_feed(None)
        self.worker = threading.Thread(target=self.serve, daemon=True)
        self.worker.start()
        self.tray.run_detached()
        self.root.after(120, self.update)
        self.root.mainloop()
