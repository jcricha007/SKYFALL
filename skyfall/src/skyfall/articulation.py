"""Pinned STL part ranges for the persistent viewer. No physics authority."""
from __future__ import annotations
import json
import math
import struct
from pathlib import Path

from .aircraft_definition import _object, vector
from .flight_cad import pin
from .scenario import number

DF01 = "94499a8e0f272d92f7671ea9493844b131f648a3978dd19013fc8c7c0732f46b"
CHANNELS = ("static", "main", "tail", "aileron", "elevator", "rudder", "gear")
SCHEMA = "skyfall-visual-parts/1"


def preset(mesh, model):
    if pin(mesh) != DF01 or model.get("schema") != "df01-skyfall/1":
        return None
    # Half-open triangle ranges verified on the original 200652-facet assembly.
    parts = []
    for name, first, end, axis in (("main",85488,108728,[0,0,1]),("tail",176962,189038,[0,1,0])):
        parts.append(dict(channel=name, first=first, end=end, axis=axis,
                          pivot_mm=model["rotors"][name]["shaft_mm"], travel_deg=1,
                          rgb=[.16,.20,.24] if name == "main" else [.9,.38,.08]))
    return dict(schema=SCHEMA, stl_sha256=DF01, parts=parts)


def checked(data, mesh, rotary):
    _object(data, "visual parts", ("schema","stl_sha256","parts"))
    if data["schema"] != SCHEMA or data["stl_sha256"] != pin(mesh):
        raise ValueError("Visual parts do not match the CAD mesh.")
    items = data["parts"]
    if not isinstance(items,list) or not 1 <= len(items) <= 16:
        raise ValueError("Expected one to sixteen moving or colored parts.")
    end = 0
    for part in items:
        _object(part, "part", ("first","end","axis","pivot_mm","channel","travel_deg","rgb"))
        first, stop = part["first"], part["end"]
        if type(first) is not int or type(stop) is not int or not end <= first < stop <= (len(mesh)-84)//50:
            raise ValueError("Use ordered, non-overlapping, in-range triangle intervals.")
        end = stop
        ch = part["channel"]
        if ch not in CHANNELS or (ch in ("main","tail") and not rotary):
            raise ValueError("Unsupported motion channel for this aircraft.")
        if not math.isclose(math.hypot(*vector(part["axis"], "hinge")), 1., abs_tol=1e-5):
            raise ValueError("Hinge needs a unit vector.")
        if max(map(abs,vector(part["pivot_mm"], "pivot"))) > 1e6:
            raise ValueError("Pivot exceeds mesh scale.")
        number(part["travel_deg"], "signed travel", -360., 360.)
        for v in vector(part["rgb"], "color"):
            number(v,"linear RGB",0,1)
    return data


def write_parts(path, data, mesh, cg, rotary):
    rows = []
    for p in checked(data, mesh, rotary)["parts"]:
        x,y,z = (v-c for v,c in zip(p["pivot_mm"], cg))
        a,b,c = p["axis"]
        rows.append([p["first"],p["end"],CHANNELS.index(p["channel"]),-x*.1,y*.1,z*.1,
                     -a,b,c,p["travel_deg"],*p["rgb"]])
    with Path(path).open("x",encoding="ascii") as stream:
        json.dump(rows,stream,allow_nan=False)


class RotorAngles:
    """Integrate the same RPM history for display and playback, without wrapping."""
    def __init__(self, model):
        plant = model.get("plant",{})
        self.signs = (plant.get("main",{}).get("spin",-1), -plant.get("tail",{}).get("spin",1))
        self.t = 0.
        self.phase = [0.,0.]
        self.last = None

    def packet(self, generation, t, rpm):
        number(t, "rotor time", self.t, 1e6)
        if len(rpm) != 2:
            raise ValueError("Expected two shaft speeds.")
        for i in range(2):
            value = number(rpm[i], "RPM", 0, 1e6)
            start = self.last[i] if self.last else value
            self.phase[i] += self.signs[i] * 3*(value+start)*(t-self.t)
        self.t, self.last = t, tuple(rpm)
        return struct.pack("<4sIfff", b"SFR1", generation, t, *self.phase)


def replay(case, folder, viewer, stop, receive):
    """Replay pinned local geometry and recorded channels without opening SITL."""
    from contextlib import ExitStack
    import time
    from .telemetry import read_poses
    from .visual_identity import sha256
    data = case.verify()
    folder = Path(folder)
    workspace = json.loads((folder/"workspace.json").read_bytes())
    selection = viewer.selection
    if (not viewer.ready or not selection or workspace["case_sha256"] != case.digest
            or sha256(folder/"flight-case.json") != case.digest or pin(selection[0]) != data["mesh_sha256"]
            or list(selection[1]) != data["cg_mm"] or bool(selection[2]) != bool(data["rotary"])
            or data.get("parts") != viewer.parts):
        raise ValueError("Recording and selected aircraft differ.")
    recordings = workspace.get("recordings", {})
    for name in (("poses.jsonl", "rotor-loads.jsonl") if data["rotary"] else ("poses.jsonl",)):
        if recordings.get(name) != sha256(folder / name):
            raise ValueError("Recording changed or predates pinned replay. Run the case again.")
    generation = viewer.generation
    with ExitStack() as stack:
        sock = stack.enter_context(viewer.sender())
        loads = None
        if data["rotary"]:
            loads = stack.enter_context((folder/"rotor-loads.jsonl").open("rb"))
            angles = RotorAngles(data["rotary"])
        start = last = None
        try:
            for pose in read_poses(folder/"poses.jsonl"):
                if start is None:
                    start = time.monotonic()-pose.t
                packet = None
                if loads:
                    row = json.loads(loads.readline(65536))
                    if abs(number(row["t"], "load timestamp")-pose.t) > .00005:
                        raise ValueError("Rotor loads and recorded poses disagree.")
                    if data.get("parts") and viewer.parts_supported:
                        packet = angles.packet(generation, pose.t, row["rpm"])
                if stop.wait(max(0., start+pose.t-time.monotonic())):
                    return folder
                if not viewer.ready or viewer.generation != generation:
                    raise RuntimeError("Viewer changed during replay.")
                if packet:
                    sock.send(packet)
                sock.send(pose.encode())
                last = pose.t
                receive(pose)
            if last is None or (loads and loads.read(1)):
                raise ValueError("Incomplete replay or unmatched rotor samples.")
        finally:
            if last is not None and viewer.ready and viewer.generation == generation:
                viewer.finish(sock, last)
    return folder
