"""ArduPilot observations and an optional owned Mission Planner child beneath Unreal."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from contextlib import contextmanager
import math
import queue
import time
from .branding import BACKGROUND, SKY, GROUND
import tkinter as tk
from tkinter import ttk

from .theme import INSET, MUTED, TEXT, FONT, LINE
from .viewer_dock import Windows


@contextmanager
def mixed_host():
    """Scope mixed-DPI hosting to the native ground-station container only."""
    import sys
    setter = getattr(ctypes.WinDLL("user32"), "SetThreadDpiHostingBehavior", None) if sys.platform == "win32" else None
    previous = setter(1) if setter else -1
    try:
        yield
    finally:
        if previous != -1:
            setter(previous)


def planner_parent(api, process, handle, surface):
    """Create an empty child at the planner's DPI before checked SetParent."""
    if not api.owns(handle, process):
        raise RuntimeError("Mission Planner ownership changed.")
    user = api.api
    context = user.GetWindowDpiAwarenessContext(handle)
    if user.AreDpiAwarenessContextsEqual(context, user.GetWindowDpiAwarenessContext(surface)):
        return surface
    user.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]
    user.CreateWindowExW.restype = wt.HWND
    user.DestroyWindow.argtypes = [wt.HWND]
    user.DestroyWindow.restype = wt.BOOL
    with mixed_host():
        previous = user.SetThreadDpiAwarenessContext(context)
        if not previous:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            proxy = user.CreateWindowExW(0, "STATIC", "", 0x56000000, 0, 0, 1, 1,
                                         surface, None, None, None)
            if not proxy:
                raise ctypes.WinError(ctypes.get_last_error())
            return proxy
        finally:
            user.SetThreadDpiAwarenessContext(previous)


def planner_window(api, process):
    """Only consider the main WinForms window belonging to our exact Popen."""
    user = api.api
    callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user.EnumWindows.argtypes = [callback, wt.LPARAM]
    user.EnumWindows.restype = wt.BOOL
    user.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user.GetClassNameW.restype = ctypes.c_int
    found = []

    @callback
    def visit(handle, _):
        if api.pid(handle) == process.pid and user.IsWindowVisible(handle) and not user.GetParent(handle):
            rect = wt.RECT()
            name = ctypes.create_unicode_buffer(256)
            user.GetClassNameW(handle, name, len(name))
            if (name.value.startswith("WindowsForms10.Window") and user.GetClientRect(handle, ctypes.byref(rect))
                    and rect.right >= 760 and rect.bottom >= 460 and api.owns(handle, process)):
                found.append((rect.right*rect.bottom, handle))
        return True

    user.EnumWindows(visit, 0)
    return max(found)[1] if found else None


class ArduPilotPanel(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent, padding=(0, 7, 0, 0))
        self.inbox = queue.SimpleQueue()
        self.link = tk.StringVar(self, "Offline")
        self.message = tk.StringVar(self)
        self.planner = self.handle = self.api = self.parent_hwnd = None
        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 6))
        self.heading = ttk.Label(top, text="ArduPilot", font=(FONT, 13, "bold"))
        self.heading.pack(side="left")
        ttk.Label(top, textvariable=self.link, style="Muted.TLabel").pack(side="left", padx=15)
        self.tabs = ttk.Button(top, text="Mission Planner", command=self.toggle)
        self.tabs.pack(side="right")
        self.tabs.state(["disabled"])
        note = ttk.Label(self, textvariable=self.message, style="Muted.TLabel", anchor="w")
        note.pack(side="bottom", fill="x", pady=5)
        note.bind("<Configure>", lambda event: note.configure(wraplength=max(210, event.width-6)))
        stack = ttk.Frame(self)
        stack.pack(fill="both", expand=True)
        stack.columnconfigure(0, weight=1)
        stack.rowconfigure(0, weight=1)
        with mixed_host():
            self.surface = tk.Frame(stack, bg=INSET)
            self.surface.winfo_id()
        self.surface.grid(row=0, column=0, sticky="nsew")
        self.surface.bind("<Configure>", self.resize)
        self.chart = tk.Canvas(stack, height=167, bg=INSET, highlightthickness=0)
        self.chart.grid(row=0, column=0, sticky="nsew")
        self.reset("ArduPlane")

    def reset(self, vehicle):
        self.vehicle = vehicle
        self.heading.configure(text="Instruments" if vehicle == "Freeflight" else "ArduPilot")
        self.seen = None
        self.mode = "Waiting for heartbeat"
        self.message.set("Simulated attitude and motion only. No autopilot connected." if vehicle == "Physics"
                         else "Direct JSBSim controls. No autopilot connected." if vehicle == "Freeflight"
                         else "Recorded poses only. No live autopilot connection." if vehicle == "Replay"
                         else "Helicopter observer only. Servo outputs have no control authority." if vehicle == "ArduHeli"
                         else "Simulation telemetry appears here on deployment.")
        self.link.set(vehicle + "    ·    Offline")
        self.show_planner = False
        self.chart.tk.call("raise", self.chart)
        self.last_view = None
        self.draw(None)

    def observe(self, kind, fields):
        if kind in ("HEARTBEAT", "STATUSTEXT", "MISSION_CURRENT"):
            self.inbox.put((kind, fields))

    def own(self, process):
        self.inbox.put(("planner", process))

    def toggle(self):
        self.show_planner = not self.show_planner
        self.chart.tk.call("raise", self.surface if self.show_planner else self.chart)
        self.tabs.configure(text="Instruments" if self.show_planner else "Mission Planner")
        self.resize()

    def resize(self, *_):
        if self.handle:
            try:
                if self.parent_hwnd != self.surface.winfo_id():
                    user = self.api.api
                    rect = wt.RECT()
                    if (not user.GetClientRect(self.surface.winfo_id(), ctypes.byref(rect))
                            or not user.SetWindowPos(self.parent_hwnd, None, 0, 0, rect.right, rect.bottom, 0x14)):
                        raise ctypes.WinError(ctypes.get_last_error())
                self.api.resize(self.handle, self.parent_hwnd, self.planner)
            except (RuntimeError, OSError) as exc:
                self.message.set(str(exc))

    def clear_host(self):
        if self.parent_hwnd and self.parent_hwnd != self.surface.winfo_id():
            self.api.api.DestroyWindow(self.parent_hwnd)
        self.parent_hwnd = None
        self.handle = self.planner = None
        if self.show_planner:
            self.toggle()
        self.tabs.state(["disabled"])

    def poll(self, active, pose):
        if self.planner and self.planner.poll() is not None:
            self.clear_host()
        while not self.inbox.empty():
            kind, fields = self.inbox.get()
            if kind == "planner":
                self.planner = fields
                self.dock_deadline = time.monotonic()+60
            elif self.vehicle in ("Replay", "Freeflight"):
                continue
            elif kind == "HEARTBEAT":
                from pymavlink import mavutil
                modes = mavutil.mode_mapping_apm if self.vehicle == "ArduPlane" else mavutil.mode_mapping_acm
                self.seen = time.monotonic()
                mode = fields.get("custom_mode")
                self.mode = modes.get(mode, f"Mode {mode}") + ("    ·    Armed" if fields.get("base_mode", 0)&128 else "    ·    Disarmed")
            elif kind == "STATUSTEXT":
                self.message.set(str(fields.get("text", ""))[:125])
            elif kind == "MISSION_CURRENT":
                self.message.set(f"Mission item {fields.get('seq', '—')}")
        if self.planner:
            if self.planner.poll() is not None:
                self.clear_host()
            elif not self.handle:
                try:
                    self.api = self.api or Windows()
                    handle = planner_window(self.api, self.planner)
                    if handle:
                        self.parent_hwnd = planner_parent(self.api, self.planner, handle, self.surface.winfo_id())
                        self.api.attach(handle, self.parent_hwnd, self.planner)
                        self.handle = handle
                        self.tabs.state(["!disabled"])
                        self.toggle()
                    elif time.monotonic() > self.dock_deadline:
                        raise RuntimeError("No owned Mission Planner window was reported.")
                except (OSError, RuntimeError) as exc:
                    self.clear_host()
                    self.message.set("Using flight instruments. " + str(exc))
        if not active and self.vehicle == "Freeflight":
            state = "Session ended" if pose else "Standby"
        elif not active:
            state = "Offline" if self.seen is None else "Session ended"
        elif self.vehicle == "Freeflight":
            state = "Manual controls"
        elif self.vehicle == "Replay":
            state = "Saved recording"
        elif self.seen is None:
            state = "No autopilot · physics only" if self.vehicle == "Physics" else "Waiting for heartbeat"
        elif time.monotonic()-self.seen > 3:
            state = "Heartbeat stale"
        else:
            state = self.mode + "    ·    MAVLink"
        self.link.set(self.vehicle+"    /    "+state)
        self.draw(pose)

    def draw(self, pose):
        c = self.chart
        w, h = c.winfo_width(), c.winfo_height()
        key = (w, h, pose)
        if key == self.last_view:
            return
        self.last_view = key
        c.delete("all")
        if w < 50 or h < 30:
            return
        width = min(w*.37, h*1.9)
        cx, cy = width*.5, h*.5
        if pose is not None:
            roll, pitch = pose.roll, pose.pitch
            cs, sn = math.cos(roll), math.sin(roll)
            # Body-fixed horizon, clipped by the canvas and the readout background.
            def point(x, y):
                y += pitch*h/1.6
                return cx + x*cs + y*sn, cy - x*sn + y*cs
            size = 4*max(width, h)
            c.create_rectangle(0, 0, width, h, fill=SKY, outline="")
            c.create_polygon(*[point(x, y) for x,y in ((-size,0),(size,0),(size,size),(-size,size))],
                             outline="", fill=GROUND)
            c.create_line(*point(-size,0), *point(size,0), fill=TEXT, width=2)
            for i in (-2,-1,1,2):
                span = 18 if abs(i)==2 else 10
                c.create_line(*point(-span,i*h*.1), *point(span,i*h*.1), fill=MUTED)
            marker = (cx-46, cy, cx-10, cy, cx, cy+8, cx+10, cy, cx+46, cy)
            c.create_line(*marker, fill=BACKGROUND, width=7)
            c.create_line(*marker, fill=TEXT, width=3)
        else:
            c.create_line(18,cy,width-18,cy,fill=LINE,width=2)
            c.create_text(cx,cy-14,text="NO POSE",fill=MUTED,font=(FONT,9))
        c.create_rectangle(width,0,w,h,fill=INSET,outline="")
        values = (f"{pose.t:.1f} s", f"{-pose.down:.2f} m", f"{pose.airspeed:.1f} m/s",
                  f"{math.degrees(pose.roll):+.1f}°", f"{math.degrees(pose.pitch):+.1f}°",
                  f"{math.degrees(pose.yaw)%360:03.0f}°") if pose else ("—",)*6
        for i, (title, value) in enumerate(zip(("TIME","HEIGHT","AIRSPEED","ROLL","PITCH","HEADING"), values)):
            x = width + 15 + (w-width)*(i%3)/3
            y = h*(.25 if i < 3 else .75)
            c.create_text(x,y-12,anchor="w",text=title,fill=MUTED,font=(FONT,8))
            c.create_text(x,y+9,anchor="w",text=value,fill=TEXT,font=(FONT,13 if w>650 else 10,"bold"))
