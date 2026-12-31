"""Dedicated manual-flight section of the embedded Windows workspace."""
from __future__ import annotations

import ctypes
from functools import lru_cache
import sys
import tkinter as tk
from tkinter import filedialog, ttk

from . import joystick
from .flight_case import FREEFLIGHT
from .freeflight import KEYBOARD, USB, PilotLink, RATES
from .freeflight_display import StickDisplay
from .freeflight_input import Keyboard, Radio, identity
from .scroll_panel import ScrollPanel
from .theme import ACCENT


@lru_cache(maxsize=1)
def _window_api():
    user = ctypes.WinDLL("user32")
    user.GetForegroundWindow.restype = ctypes.c_void_p
    user.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user.GetAncestor.restype = ctypes.c_void_p
    user.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user.IsIconic.argtypes = [ctypes.c_void_p]
    return user


def foreground(root):
    """Include the embedded Unreal child while it owns camera focus."""
    if not root.winfo_viewable():
        return False
    if sys.platform != "win32":
        return root.focus_displayof() is not None
    user = _window_api()
    window = root.winfo_id()
    top = user.GetAncestor(window, 2)
    active = user.GetForegroundWindow()
    return bool(top and active and user.IsWindowVisible(window) and not user.IsIconic(top)
                and user.GetAncestor(active, 2) == top)


class FreeflightPanel(ttk.Frame):
    def __init__(self, parent, desk):
        super().__init__(parent, padding=(12, 10, 10, 10))
        self.desk, self.app = desk, desk.app
        self.visible = False
        self.link = self.timer = self.previous_case = None
        self.radio, self.keyboard = Radio(), Keyboard()
        self.source = USB
        self.devices = []
        self.rate = tk.StringVar(self, "Gentle")
        self.selected = tk.StringVar(self)
        self.last_ui = None
        self.calibration_error = ""
        self.flight_result = ""
        self.build_requested = False

        def row(parent, pady=3):
            bar = ttk.Frame(parent)
            bar.pack(fill="x", pady=pady)
            return bar

        def note(parent, style="Muted.TLabel", **kw):
            item = ttk.Label(parent, style=style, anchor="w", wraplength=365, **kw)
            item.pack(fill="x", pady=2)
            item.bind("<Configure>", lambda e: item.configure(wraplength=max(200, e.width-3)))
            return item

        def button(parent, text, fn, style="Compact.TButton"):
            item = ttk.Button(parent, text=text, command=fn, style=style)
            item.pack(side="left", fill="x", expand=True, padx=(0, 5))
            return item

        title = row(self, 0)
        ttk.Label(title, text="Freeflight", style="Title.TLabel").pack(side="left")
        self.badge = ttk.Label(title, style="Step.TLabel")
        self.badge.pack(side="right", padx=6)
        self.aircraft = note(self)

        footer = ttk.Frame(self)
        footer.pack(side="bottom", fill="x")
        ttk.Separator(footer).pack(fill="x", pady=(7, 3))
        self.message = note(footer, "TLabel", foreground=ACCENT)
        actions = row(footer, (4, 1))
        self.prepare = button(actions, "Build case", self.build)
        self.fly = button(actions, "Start flight", self.start, "Accent.TButton")
        self.pause_button = button(actions, "Pause", self.pause)
        self.stop_button = button(actions, "Stop", self.app.request_stop)

        self.scroll = ScrollPanel(self)
        self.scroll.pack(fill="both", expand=True, pady=(5, 0))
        body = self.scroll.body
        switches = row(body)
        self.usb_button = button(switches, USB, lambda: self.choose(USB))
        self.key_button = button(switches, KEYBOARD, lambda: self.choose(KEYBOARD))
        self.input_area = row(body, 0)
        self.usb = ttk.Frame(self.input_area)
        devices = row(self.usb)
        self.combo = ttk.Combobox(devices, textvariable=self.selected, state="readonly", width=16)
        self.combo.pack(side="left", expand=True, fill="x", padx=(0, 6))
        self.combo.bind("<<ComboboxSelected>>", self.select_radio)
        self.scan_button = ttk.Button(devices, text="Scan", command=self.scan, style="Compact.TButton")
        self.scan_button.pack(side="right", padx=(0, 5))
        self.radio_note = note(self.usb)
        options = row(self.usb)
        self.cal = button(options, "Calibrate", self.calibrate)
        self.load = button(options, "Load profile", self.load_profile)
        self.save = button(options, "Save profile", self.save_profile)
        self.instructions = note(self.input_area, text="Arrow keys control roll and pitch. A / D for yaw. W / S for throttle. Esc pauses. Keep the stick display focused.")
        self.instructions.pack_forget()

        self.display = StickDisplay(body)
        self.display.pack(fill="x", pady=(6, 3), padx=(0, 5))
        self.display.bind("<KeyPress>", self.key_down)
        self.display.bind("<KeyRelease>", self.key_up)
        self.display.bind("<FocusOut>", self.lost_keyboard_focus)
        self.display.bind("<Button-1>", lambda _: self.display.focus_set())
        self.escape = None
        self.travel = note(body)
        settings = row(body, (8, 4))
        ttk.Label(settings, text="Response", style="Muted.TLabel").pack(side="left")
        self.rates = ttk.Combobox(settings, state="readonly", width=8, values=tuple(RATES),
                                  textvariable=self.rate)
        self.rates.pack(side="left", padx=(7, 4), expand=True, fill="x")
        self.seconds = ttk.Entry(settings, width=6, textvariable=desk.duration)
        self.seconds.pack(side="right", padx=(7, 5))
        ttk.Label(settings, text="Seconds", style="Muted.TLabel").pack(side="right")
        self.accept = ttk.Checkbutton(body, variable=desk.accept, text="Use the marked EDF estimates for this flight")
        self.accept.pack(anchor="w", pady=5)
        self.trim_info = note(body, "Step.TLabel")
        history = row(body)
        self.replay = button(history, "Replay last flight", desk.replay)
        self.folder = button(history, "Open recording", desk.open_output)
        note(body, text="Still air · Direct JSBSim controls · Estimated model")
        self.bind("<Destroy>", self.destroyed, add="+")

    def show(self):
        self.escape = self.app.root.bind("<Escape>", self.escape_key, add="+")
        self.visible = True
        self.pack(fill="both", expand=True)
        self.scroll.canvas.yview_moveto(0.)
        self.choose(self.source)
        self.tick()

    def hide(self):
        self.app.stats.last_poll = None
        self.visible = False
        if self.escape:
            self.app.root.unbind("<Escape>", self.escape)
            self.escape = None
        self.pack_forget()
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        self.radio.guide = None
        self.radio.disconnect("")
        self.keyboard.reset(0.)

    def shutdown(self):
        if self.link:
            self.link.pause("Closing")
            self.app.stop.set()
        if self.visible:
            self.hide()

    def destroyed(self, event):
        if event.widget is self:
            if self.timer is not None:
                self.after_cancel(self.timer)
            if self.escape:
                self.app.root.unbind("<Escape>", self.escape)

    @property
    def busy(self):
        return self.app.task_active or self.desk.working or self.desk.closing

    def choose(self, source):
        if self.busy:
            return
        self.source = source
        self.last_ui = None
        self.usb_button.configure(style="Accent.TButton" if source == USB else "Compact.TButton")
        self.key_button.configure(style="Accent.TButton" if source == KEYBOARD else "Compact.TButton")
        if source == USB:
            self.instructions.pack_forget()
            self.usb.pack(fill="x")
            self.scan()
        else:
            self.usb.pack_forget()
            self.radio.guide = None
            self.radio.disconnect("")
            self.instructions.pack(fill="x", pady=6)
            self.keyboard.reset(self.target() or 0.)

    def scan(self):
        if self.link and not self.link.status()[0]:
            return
        self.radio.disconnect("")
        self.devices = []
        try:
            self.devices = [d["capabilities"] for d in joystick.discover_devices()["devices"]]
        except OSError as exc:
            self.radio.error = str(exc)
        names = [f"{c['device_id']}   {c['name']}   ·   {len(c['axes'])} axes" for c in self.devices]
        self.combo.configure(values=names)
        self.selected.set("Select a controller" if names else "No USB joystick detected")
        self.calibration_error = ""
        match = next((i for i, c in enumerate(self.devices)
                      if self.radio.caps and identity(c) == identity(self.radio.caps)), None)
        if self.link and match is None:
            self.radio.error = "Reconnect the same controller and scan, or stop this flight."
        elif match is not None or len(names) == 1:
            self.combo.current(match if match is not None else 0)
            self.select_radio()

    def select_radio(self, _=None):
        index = self.combo.current()
        if index < 0 or index >= len(self.devices):
            return
        caps = self.devices[index]
        if self.link and identity(caps) != identity(self.radio.caps):
            return
        self.calibration_error = ""
        try:
            self.radio.connect(caps)
        except (OSError, ValueError) as exc:
            self.radio.disconnect(str(exc))

    def calibrate(self):
        if self.busy or not self.radio.reader:
            return
        self.calibration_error = ""
        try:
            if self.radio.guide:
                self.radio.capture()
            else:
                self.radio.begin()
        except ValueError as exc:
            self.calibration_error = str(exc)

    def load_profile(self):
        self.calibration_error = ""
        if self.radio.guide:
            self.radio.guide = None
            return
        path = filedialog.askopenfilename(parent=self, title="Open radio calibration",
                                          filetypes=[("Calibration", "*.json")])
        if path:
            try:
                self.radio.load(path)
            except (OSError, ValueError) as exc:
                self.calibration_error = str(exc)

    def save_profile(self):
        path = filedialog.asksaveasfilename(parent=self, title="Save a new radio calibration",
                                            defaultextension=".json", filetypes=[("Calibration", "*.json")])
        if path:
            try:
                self.radio.save(path)
                self.calibration_error = ""
            except (OSError, ValueError) as exc:
                self.calibration_error = str(exc)

    def build(self):
        if self.busy:
            return
        self.flight_result = ""
        self.build_requested = True
        self.desk.build()

    def target(self):
        if self.link:
            return self.link.status()[1]
        if self.desk.built and self.desk.manual_point:
            return self.desk.manual_point["throttle_norm"]
        return None

    def sample(self):
        return self.radio.sample() if self.source == USB else self.keyboard.sample()

    def start(self):
        desk = self.desk
        if (not self.visible or desk.working or desk.closing or not desk.viewer.ready
                or not desk.built or desk.flight.get() != FREEFLIGHT or not desk.manual_point
                or (self.app.task_active and not self.link) or not desk.require_current_link()):
            return
        if self.link and (not self.app.task_active or self.app.stop.is_set()):
            return
        if not foreground(self.app.root):
            self.message.configure(text="Return to SKYFALL before starting.")
            return
        if self.source == KEYBOARD:
            self.keyboard.reset(self.target())
            self.display.focus_set()
        sticks = self.sample()
        if sticks is None:
            return
        if self.link:
            if self.link.status()[0]:
                try:
                    self.link.resume(sticks, getattr(self.radio, "read_ns", None))
                except ValueError as exc:
                    self.message.configure(text=str(exc))
            return
        if self.app.task_active:
            return
        link = PilotLink(self.source, self.rate.get(), self.target())
        try:
            link.resume(sticks, getattr(self.radio, "read_ns", None))
        except ValueError as exc:
            self.message.configure(text=str(exc))
            return
        self.flight_result = ""
        self.link = link
        self.app.footer.set("Freeflight starting")
        desk.deploy(pilot=link)
        if not self.app.task_active:
            link.close()
            self.link = None

    def pause(self, reason="Paused by pilot"):
        if self.link and self.app.task_active:
            self.link.pause(reason)
            self.keyboard.reset(self.target())

    def escape_key(self, _):
        if self.visible and self.link:
            self.pause()
            return "break"

    def lost_keyboard_focus(self, _):
        if self.source == KEYBOARD:
            self.pause("Keyboard focus lost")

    def key_down(self, event):
        if self.source == KEYBOARD and self.link and not self.link.status()[0]:
            key = event.keysym.lower()
            if key in ("left", "right", "up", "down", "w", "s", "a", "d"):
                self.keyboard.keys.add(key)
                return "break"

    def key_up(self, event):
        self.keyboard.keys.discard(event.keysym.lower())

    def tick(self):
        self.timer = None
        if not self.visible or self.desk.closing:
            return
        try:
            self.app.stats.poll()
            self.poll()
        except Exception as exc:
            self.pause("Input unavailable")
            self.message.configure(text=str(exc))
        finally:
            self.timer = self.after(20, self.tick)

    def poll(self):
        desk = self.desk
        if self.link and not self.app.task_active:
            self.link.close()
            self.link = None
            self.keyboard.reset(self.target() or 0.)
            self.flight_result = ("Ground contact. Rebuild or start again." if
                                  self.app.display_pose and self.app.display_pose.phase == 3 else
                                  "Flight stopped. Recording saved." if self.app.user_stop_requested else
                                  "Flight complete. Recording saved.")
        if self.previous_case is not desk.built:
            self.previous_case = desk.built
            self.flight_result = ""
            self.keyboard.reset(self.target() or 0.)

        sticks = self.sample()
        if self.link and not self.link.status()[0]:
            if sticks is None:
                self.pause("Radio disconnected")
            elif not foreground(self.app.root) or not self.winfo_viewable():
                self.pause("Window focus lost")
            elif self.source == KEYBOARD and self.focus_get() is not self.display:
                self.pause("Keyboard focus lost")
            else:
                self.link.update(sticks, getattr(self.radio, "read_ns", None))

        target = self.target()
        radio = self.radio
        axes = radio.caps["axes"] if radio.caps else ()
        self.display.display(sticks, target, radio.raw if self.source == USB else None, axes)
        reason = self.link.status()[0] if self.link else ""
        pickup = (sticks.pickup(target) if sticks and target is not None
                  and (not self.link or reason) else "")
        status = self.app.status.get()
        run = desk.run
        values = (self.source, self.busy, self.app.task_active, bool(self.link), reason,
                  self.selected.get(), bool(radio.reader), radio.error, radio.guide and radio.guide.index,
                  self.calibration_error, id(radio.bindings), id(desk.built), round(100*target) if target is not None else None,
                  self.build_requested, desk.name.get(),
                  desk.gaps, desk.fallbacks, desk.accept.get(), desk.viewer.ready, pickup,
                  status, run, self.flight_result, desk.notice.get(), self.app.stop.is_set())
        if values == self.last_ui:
            return
        self.last_ui = values
        active = self.app.task_active
        status_only = active and not self.link
        finishing = bool(self.link and reason == "Flight ended")
        paused = bool(self.link and reason and not finishing and not self.app.stop.is_set())
        flying = bool(self.link and not reason)
        self.aircraft.configure(text=f"{desk.name.get()}   ·   {desk.draft.trim_speed_mps:g} m/s   ·   Air start 100 m above home"
                                if desk.draft.mesh else "Choose an aircraft in Flight setup.")
        self.badge.configure(text="SAVING" if finishing else "PAUSED" if paused else "PILOT" if flying else
                             "REPLAY" if status_only else "CALIBRATE" if radio.guide else
                             "READY" if desk.built and desk.viewer.ready and sticks and not pickup else "SETUP")
        self.usb_button.configure(state="disabled" if self.busy else "normal")
        self.key_button.configure(state="disabled" if self.busy else "normal")
        self.combo.configure(state="disabled" if self.busy else "readonly")
        self.scan_button.configure(state="normal" if not self.busy or paused else "disabled")
        self.cal.configure(text="Capture" if radio.guide else "Calibrate",
                           state="normal" if radio.reader and not self.busy else "disabled")
        self.load.configure(text="Cancel" if radio.guide else "Load profile",
                            state="normal" if radio.reader and not self.busy else "disabled")
        self.save.configure(state="normal" if radio.reader and radio.bindings and not radio.guide
                            and not self.busy else "disabled")
        self.seconds.configure(state="disabled" if self.busy else "normal")
        self.rates.configure(state="disabled" if self.busy else "readonly")
        self.accept.configure(state="normal" if desk.fallbacks and not self.busy else "disabled")
        self.radio_note.configure(text=radio.error or (radio.guide.prompt if radio.guide else
            "Live stick input. Switching windows pauses the flight." if flying else
            "Match the last throttle and center steering before you resume." if paused else
            "Check each direction and center roll, pitch and yaw." if radio.reader and radio.bindings else
            "Keep throttle low. Select Calibrate and move one control at a time." if radio.reader else
            "TX16S · Use a USB data cable and choose USB Joystick (HID). Use a simulator model with RF off, then Scan."))
        if self.source == KEYBOARD:
            travel = "Click Resume after moving focus away from the keyboard."
        elif self.calibration_error:
            travel = self.calibration_error
        elif radio.guide:
            travel = "Hold the requested position and select Capture."
        elif radio.bindings and radio.reader:
            travel = "   ·   ".join(f"{key.title()} {b.axis.upper()}{'−' if b.invert else '+'}"
                                   for key, b in radio.bindings.items())
        else:
            travel = "Calibration detects channel order and direction."
        self.travel.configure(text=travel)
        self.trim_info.configure(text=f"Throttle target   {target:.0%}    ·    dashed line" if target is not None
                                 else "Build the case to calculate the starting throttle.")
        prepared = bool(desk.built and target is not None)
        can_build = not self.busy and not desk.gaps and (not desk.fallbacks or desk.accept.get())
        ready = (prepared and desk.viewer.ready and sticks is not None and not pickup
                 and (not self.busy or paused))
        self.prepare.configure(state="normal" if can_build else "disabled")
        self.fly.configure(text="Resume" if paused else "Start flight",
                           state="normal" if ready else "disabled")
        self.pause_button.configure(state="normal" if flying else "disabled")
        self.stop_button.configure(state="normal" if active else "disabled")
        self.replay.configure(state="normal" if not self.busy and run and desk.viewer.ready
                              and (run/"poses.jsonl").is_file() else "disabled")
        self.folder.configure(state="normal" if run and not self.busy and run.is_dir() else "disabled")
        if self.app.user_stop_requested and active:
            message = "Stopping simulation…"
        elif finishing:
            message = "Saving the recording…"
        elif paused:
            message = reason + ". " + ("Reconnect and scan." if sticks is None else
                                       pickup or "Select Resume to take control.")
        elif flying:
            message = "Flying with " + self.source + ". Pause or Stop to release control."
        elif status_only:
            message = "Playing recorded flight. Pilot controls are off."
        elif not desk.working and desk.gaps:
            message = "Open Flight setup to load a fixed wing and supply the missing inputs."
        elif not desk.working and desk.fallbacks and not desk.accept.get():
            message = f"Review the {desk.fallbacks} EDF estimates in Flight setup or accept them here."
        elif not desk.working and not prepared and not self.build_requested:
            message = "Choose a response and duration, then select Build case."
        elif desk.working or not prepared:
            message = desk.notice.get()
        elif status == "FAILED" and run:
            message = self.app.director_text.get()
        elif not desk.viewer.ready:
            message = "Waiting for Unreal to display this aircraft."
        elif radio.guide:
            message = self.calibration_error or radio.guide.prompt
        elif sticks is None:
            message = "Connect and calibrate the radio or select Keyboard."
        else:
            message = pickup or self.flight_result or "Ready. Select Start flight to take control."
        self.message.configure(text=message)
