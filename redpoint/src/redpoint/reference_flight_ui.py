"""Reference aircraft setup and playback inside the REDPOINT workbench."""
from __future__ import annotations

import math
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk

from . import cayley_headless
from .cayley_bridge import validate


CONFIGURED_AIRCRAFT = "Configured HELIX / native aircraft"
AIRCRAFT_LABELS = {
    "Cessna 172S": "c172s",
    "Cessna 152": "c152",
    "Piper PA-28-181": "pa28",
    "Robin DR400": "dr400",
    "Cessna 182T": "c182t",
    "Cirrus SR22": "sr22",
    "Piper J-3": "j3",
    "Extra 300L": "extra300",
    "Schleicher ASK 21": "ask21",
}


class ReferenceFlightSetup(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.columnconfigure(1, weight=1)
        self.request = cayley_headless.default_request()
        self.fields = {}
        definitions = (
            ("duration_s", "Duration (s)", 10),
            ("altitude_msl", "Altitude MSL (m)", 1000),
            ("speed_mps", "True airspeed (m/s)", 30),
            ("heading_deg", "True heading (degrees)", 0),
            ("pitch_deg", "Initial pitch (degrees)", 0),
            ("throttle", "Throttle (0–1)", .6),
        )
        for row, (key, label, default) in enumerate(definitions):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=6)
            value = tk.StringVar(self, value=str(default))
            self.fields[key] = value
            ttk.Entry(self, textvariable=value, width=16).grid(row=row, column=1, sticky="w", pady=6)
        self.detail = tk.StringVar(self)
        ttk.Label(self, textvariable=self.detail, wraplength=720).grid(
            row=len(definitions), column=0, columnspan=2, sticky="w", pady=16)
        self.set_aircraft("c172s")

    def set_aircraft(self, aircraft):
        self.request = cayley_headless.default_request(aircraft)
        self.set_request(self.request)

    def set_request(self, request):
        self.request = cayley_headless.validate_request(request)
        for key in ("duration_s", "altitude_msl", "speed_mps"):
            self.fields[key].set(str(self.request[key]))
        self.fields["heading_deg"].set(str(math.degrees(self.request["heading_true"])))
        self.fields["pitch_deg"].set(str(math.degrees(self.request["pitch"])))
        self.fields["throttle"].set(str(self.request["controls"]["throttle"]))
        origin = self.request["origin"]
        self.detail.set(
            f"Still-air ISA · flat ground · airborne start\n"
            f"Origin {origin['airport']} · {origin['latitude']:g}°, {origin['longitude']:g}° · "
            f"elevation {origin['elevation_m']:g} m MSL\n"
            f"{len(self.request['events'])} scheduled control changes. "
            "Load a flight request to edit origin and the complete control schedule. "
            "Flight is computed first, then played at recorded speed."
        )

    def get(self, *, live=False):
        request = dict(self.request)
        for key in ("duration_s", "altitude_msl", "speed_mps"):
            request[key] = float(self.fields[key].get())
        request["heading_true"] = math.radians(float(self.fields["heading_deg"].get()))
        request["pitch"] = math.radians(float(self.fields["pitch_deg"].get()))
        request["controls"] = {**request["controls"], "throttle": float(self.fields["throttle"].get())}
        return cayley_headless.validate_request(request,max_duration_s=600 if live else 120)


def play_reference(document, *, callback, stop_event):
    """Play validated poses on the worker thread using their simulation clock."""
    poses = validate(document)
    wall_start = time.monotonic()
    first_time = poses[0].t
    for pose in poses:
        delay = pose.t - first_time - (time.monotonic() - wall_start)
        if stop_event.wait(max(0, delay)):
            return
        callback(pose)


def run_reference(request, output, *, callback, stop_event, emit):
    try:
        result = cayley_headless.run(request, cancel=stop_event)
    except RuntimeError:
        if stop_event.is_set():
            return "Reference flight stopped."
        raise
    validate(result)
    if stop_event.is_set():
        return "Reference flight stopped before saving."
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    recording = output / "reference.json"
    cayley_headless.save(recording, result)
    emit(f"Cayley recording saved at {recording}")
    emit("Playing computed reference flight · TAS · actuator positions unavailable")
    play_reference(result, callback=callback, stop_event=stop_event)
    return f"Reference flight {'playback stopped' if stop_event.is_set() else 'complete'}. Recording: {recording}"
