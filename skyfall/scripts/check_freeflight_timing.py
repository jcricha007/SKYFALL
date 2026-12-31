"""Measure a synthetic USB reader through local Freeflight. No hardware is opened."""
import argparse
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, action="store_true")
    parser.add_argument("--duration", type=int, choices=(10,60,600), default=10)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root/"src"))
    from skyfall.cli import run_path
    from skyfall.deployment import deploy
    from skyfall.flight_case import FREEFLIGHT, build, vulcan_aircraft
    from skyfall.freeflight import Axis, PilotLink, USB
    from skyfall.freeflight_input import Radio
    from skyfall.pilot_timing import review
    from skyfall.viewer_dock import prepare_process, ViewerDock
    from skyfall.workspace_viewer import WorkspaceViewer
    import tkinter as tk

    folder = run_path()
    draft = vulcan_aircraft(root/".runtime/samples")
    case = build(draft, folder/"case", FREEFLIGHT, args.duration, allow_estimates=True)
    (folder/"input-source.json").write_text(json.dumps(dict(simulated=True, hardware=False)),encoding="ascii")
    throttle = case.verify()["trim"]["throttle_norm"]
    raw = dict(x=32768, y=32768, r=32768, z=round(throttle*65535))
    radio = Radio()
    radio.caps = dict(device_id=0, manufacturer=0, product=0, name="Synthetic",
                      registry_key="", driver="probe", axes=list(raw))
    radio.reader = SimpleNamespace(read=lambda:dict(raw), capabilities=lambda:radio.caps)
    radio.bindings = {k:Axis(v,0,32768,65535,.0,False) for k,v in
                      zip(("roll","pitch","yaw","throttle"),("x","y","r","z"))}
    prepare_process()
    window = tk.Tk()
    window.title("SKYFALL · Simulated USB timing check")
    window.geometry("1100x650")
    dock = ViewerDock(window, persistent=True)
    dock.pack(fill="both", expand=True)
    viewer = WorkspaceViewer(dock)
    viewer.select(draft.selection(),draft.parts)
    viewer.start()
    stop = threading.Event()
    pilot = PilotLink(USB,"Gentle",throttle)
    run = folder/"flight"
    state = dict(t=0.)
    failures = []
    def fly():
        try:
            deploy(case, run, viewer, stop, lambda p:state.update(t=p.t),
                   print, None, pilot=pilot)
        except Exception as exc:
            failures.append(str(exc))
    worker = threading.Thread(target=fly)
    window.protocol("WM_DELETE_WINDOW", stop.set)
    try:
        deadline = time.monotonic()+600
        while not viewer.ready:
            window.update()
            if stop.is_set() or time.monotonic()>deadline or not viewer.thread.is_alive():
                raise RuntimeError("Viewer unavailable")
            time.sleep(.01)
        if not viewer.pause_supported:
            raise RuntimeError("Rebuild the viewer for pause receipts.")
        pilot.resume(radio.sample(),radio.read_ns)
        worker.start()
        deadline = time.monotonic()+args.duration*2+60
        paused = resumed = False
        while worker.is_alive() and not stop.is_set():
            window.update()
            if time.monotonic()>deadline:
                raise TimeoutError("Pilot probe timed out")
            sample = radio.sample()
            if state["t"]>=3 and not paused:
                pilot.pause("Test pause")
                held_at = time.monotonic()
                paused = True
            elif paused and not resumed and time.monotonic()-held_at>=2:
                pilot.resume(sample,radio.read_ns)
                resumed = True
            elif pilot.status()[0] == "Input timed out":
                raise RuntimeError("The input watchdog tripped.")
            else:
                pilot.update(sample,radio.read_ns)
            time.sleep(.018)
    finally:
        stop.set()
        if worker.ident is not None:
            worker.join(timeout=5)
        while not viewer.close():
            window.update()
            time.sleep(.02)
        window.destroy()
    if failures or worker.is_alive() or state["t"] < args.duration-.01 or not resumed:
        raise RuntimeError(f"Pilot probe incomplete {failures}")
    result = review(run)
    result.update(source="Synthetic reader", shutdown=viewer.shutdown)
    (folder/"pilot-timing.json").write_text(json.dumps(result,indent=2),encoding="ascii")
    print("Evidence",folder)
    print("Raw",result["raw"]["status"],"pause-aware",result["pause_aware"]["status"],
          "control timing",result["controls"],"shutdown",viewer.shutdown)
    return int(result["pause_aware"]["status"] != "passed"
               or result["pause_aware"].get("held_frames",0)==0
               or result["controls"]["selected"]==0 or viewer.shutdown["status"]!="graceful"
               or not viewer.shutdown["released"])


if __name__=="__main__":
    raise SystemExit(main())
