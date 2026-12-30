"""VALINOR native workbench. One aircraft per process, all Tk calls on the main thread."""
from __future__ import annotations

from concurrent.futures import Future
import json
from pathlib import Path
import queue
import sys
from tempfile import TemporaryDirectory
import threading
import time

from . import aircraft_project as aircraft
from . import valinor_bundle as bundle
from .helix_exchange import restore_link
from .producer_inputs import decode
from .scenario_capsule import local

MAX_LINE = 16384


class Editor:
    def __init__(self, app, folder, working):
        self.app = app
        self.panel = app.aircraft_project
        self.folder = local(folder)
        self.working = local(working) / "document"
        self.ready = self.save = self.close = self.frozen = False
        self.accepted = self.pending = self.observed = None
        self.validated = None
        self.first = self.last = None
        self.request = 0

    def request_save(self, event=None):
        self.save = True
        self.app.status.set("Save requested in VALINOR")
        return "break"

    def request_close(self):
        self.close = True
        self.app.status.set("Returning to VALINOR")

    def install_design(self, original, candidate, restored):
        if aircraft.digest(self.snapshot()) != aircraft.digest(original):
            raise ValueError("Aircraft edited during HELIX transfer. Retry with the latest inputs.")
        doc, step = restored
        if doc is None:
            raise ValueError("Transferred geometry does not identify the current aircraft.")
        if candidate != original:
            self.panel.install(candidate, self.panel.path, self.panel.file_hash)
            self.panel.modified = True
        self.app.airframe_link.receive(doc, step)
        self.panel.local_link = True
        self.app.show_page("airframe")
        return dict(revision=doc["revision"], geometry=doc["domains"]["geometry"])

    def focus(self):
        self.app.root.deiconify()
        self.app.root.lift()

    def activate(self, name, document, design, geometry):
        panel = self.panel
        self.app.configuration.use_session_runtime()
        path = self.working / bundle.NATIVE
        if document is None:
            self.working.mkdir()
            document = aircraft.create(name, self.app.scenario())
            aircraft.save(path, document)
        else:
            self.accepted = aircraft.digest(document)
        panel.install(document, path, aircraft._file_hash(path))
        panel.valinor = self
        panel.buttons["New"].configure(text="Return to VALINOR", command=self.request_close)
        panel.buttons["Open"].configure(state="disabled")
        panel.buttons["Save"].configure(text="Save project", command=self.request_save)
        panel.buttons["Save as"].configure(text="Export copy")
        if design:
            self.app.airframe_link.receive(design, geometry)
            panel.local_link = True
        else:
            self.app.show_page("aircraft")
        root = self.app.root
        root.title(f"{name}  |  SKYFALL  ·  VALINOR")
        root.protocol("WM_DELETE_WINDOW", self.request_close)
        root.bind("<Control-s>", self.request_save)
        self.ready = True
        self.focus()

    def busy(self):
        desk = getattr(self.app,"workspace",None)
        return (self.app.task_active or bool(desk and desk.working) or
                any(window.busy() for window in self.app.engineering_windows))

    def snapshot(self, *, skip_unchanged=False):
        if self.busy():
            raise ValueError("Finish the active flight or study before synchronizing.")
        if self.panel.document is None or self.panel.asset_root != self.working:
            raise ValueError("The connected aircraft changed. Export a native copy.")
        doc = self.panel.document
        if (skip_unchanged and self.accepted is not None and self.validated == self.accepted
                and self.app.configuration.matches_saved(doc["scenario"])
                and aircraft.digest(doc) == self.accepted):
            # The form and JSON still match an already resolved, acknowledged
            # document. No need to regenerate JSBSim XML on the Tk thread.
            return None
        scenario = self.app.scenario()
        if aircraft.digest(scenario) != aircraft.digest(doc["scenario"]):
            doc = aircraft.revise(doc, scenario=scenario)
        return bundle.validate(doc)

    def capture(self, action):
        if action == "poll" and self.busy():
            # Polling must keep the session alive. Defer save/close requests
            # and never publish an intermediate aircraft while a job runs.
            return dict(close=False, save=False, dirty=True), None, False
        if action == "freeze" and self.app.root.grab_current() is not None:
            raise ValueError("Finish the open dialog before closing the workbench.")
        doc = self.snapshot(skip_unchanged=action == "poll" and not (self.save or self.close))
        token = self.accepted if doc is None else aircraft.digest(doc)
        self.validated = token
        dirty = token != self.accepted
        now = time.monotonic()
        if token != self.observed:
            self.observed, self.last = token, now
            if self.first is None:
                self.first = now
        if not dirty:
            self.first = None
        reply = dict(close=self.close, save=self.save, dirty=dirty)
        send = dirty and (action != "poll" or self.close or self.save or
                          now - self.last >= 1.5 or now - self.first >= 20)
        if action == "freeze":
            self.app.root.withdraw()
            self.frozen = True
        self.save = False
        return reply, doc, send

    def acknowledge(self, digest):
        if self.pending is None or self.pending[0] != digest:
            raise ValueError("Unexpected aircraft acknowledgement.")
        _, document = self.pending
        token = aircraft.digest(document)
        # Preserve edits made while the host was recording the last upload.
        try:
            unchanged = aircraft.digest(self.snapshot()) == token
        except (ValueError, KeyError, TypeError, OSError):
            unchanged = False
        if unchanged:
            self.validated = token
            self.panel.file_hash = aircraft.save(self.panel.path, document, expected_sha256=self.panel.file_hash)
            self.panel.document = document
            self.panel.modified = False
            self.panel.update_summary()
        self.accepted, self.pending, self.first = token, None, None
        self.observed = None
        self.app.status.set("Synchronized with VALINOR" if unchanged else "New edits pending")

    def resume(self):
        self.frozen = self.close = False
        self.focus()

    def capture_failed(self, action, requested_save):
        # Packing happens off the Tk thread. Keep a Save clicked either before
        # capture or while packing, without retrying a failed Close automatically.
        if requested_save:
            self.save = True
            self.app.status.set("VALINOR save pending. SKYFALL could not prepare the project update.")
        if action == "freeze":
            self.resume()

    def disconnected(self):
        if not self.ready:
            self.app._project_close_accepted = True
            self.app.close()
            return
        self.resume()
        panel = self.panel
        panel.valinor = None
        panel.path = panel.file_hash = None
        panel.modified = True
        panel.buttons["Save"].configure(text="Save native copy", command=lambda: panel.invoke(panel.save))
        panel.buttons["New"].configure(text="Close", command=self.app.close)
        self.app.root.protocol("WM_DELETE_WINDOW", self.app.close)
        self.app.root.unbind("<Control-s>")
        self.app.status.set("VALINOR disconnected. Save a native copy before closing.")

    def handle(self, request, ui):
        if not isinstance(request, dict) or type(request.get("id")) is not int or request["id"] != self.request + 1:
            raise ValueError("Out-of-order workbench request.")
        self.request += 1
        action = request["action"]
        pin = request.get("sha256")
        if action == "open":
            name = request.get("name")
            if self.request != 1 or not isinstance(name, str) or not 0 < len(name) <= 256:
                raise ValueError("Invalid workbench activation.")
            doc = review = design = geometry = None
            if pin is not None:
                doc, review = bundle.unpack(self.folder / "input.redpoint", self.working, expected=pin)
                design, geometry = restore_link(doc, self.working)
            ui(self.activate, name[:200], doc, design, geometry)
            return dict(summary=review)
        if not self.ready:
            raise ValueError("Open an aircraft first.")
        if action == "ack":
            ui(self.acknowledge, pin)
            return {}
        if action == "resume":
            ui(self.resume)
            return {}
        if self.pending:
            raise ValueError("Waiting for the previous aircraft acknowledgement.")
        if action == "quit" and self.frozen:
            if aircraft.digest(ui(self.snapshot)) != self.accepted:
                raise ValueError("Resume and synchronize the latest edits before closing.")
            return dict(quit=True)
        if self.frozen:
            raise ValueError("Resume before editing the aircraft.")
        if action == "focus":
            ui(self.focus)
            return {}
        if action == "design":
            from .helix_exchange import receive_transfer
            original = ui(self.snapshot)
            candidate, restored = receive_transfer(self.folder / f"transfer-{self.request}",
                                                    pin, original, self.working)
            return ui(self.install_design, original, candidate, restored)
        if action not in ("poll", "sync", "freeze"):
            raise ValueError("Unsupported workbench command.")
        reply, doc, send = ui(self.capture, action)
        try:
            if send:
                output = self.folder / f"update-{self.request}.redpoint"
                info = bundle.pack(doc, self.working, output)
                self.pending = info["sha256"], doc
                reply["summary"] = info
            elif action != "poll":
                aircraft.verify_assets(doc, self.working)
        except Exception:
            ui(self.capture_failed, action, reply["save"])
            raise
        return reply


def run():
    import tkinter as tk
    from .desktop import Workbench
    from .viewer_dock import prepare_process
    prepare_process()
    reader, writer = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr  # The channel carries framed responses only.
    root = tk.Tk()
    root.withdraw()
    app = Workbench(root, hosted=True)
    app.flight_workspace(start_viewer=False)
    events = queue.Queue()
    with TemporaryDirectory(prefix="skyfall-workbench-") as scratch:
        editor = Editor(app, Path.cwd(), scratch)

        def ui(fn, *args):
            result = Future()
            events.put((fn, args, result))
            return result.result()

        def serve():
            try:
                while data := reader.readline(MAX_LINE + 1):
                    if len(data) > MAX_LINE or not data.endswith(b"\n"):
                        break
                    request = decode(data)
                    if not isinstance(request, dict) or type(request.get("id")) is not int:
                        break
                    try:
                        reply = editor.handle(request, ui)
                    except Exception as exc:
                        reply = dict(error=str(exc)[:500])
                    raw = json.dumps(dict(id=request["id"], **reply), allow_nan=False).encode() + b"\n"
                    if len(raw) > MAX_LINE:
                        break
                    writer.write(raw)
                    writer.flush()
                    if reply.get("quit"):
                        events.put(None)
                        return
            except (OSError, TypeError, ValueError):
                pass
            events.put((editor.disconnected, (), None))

        def dispatch():
            try:
                job = events.get_nowait()
            except queue.Empty:
                root.after(30, dispatch)
                return
            if job is None:
                app._project_close_accepted = True
                app.close()
                return
            fn, args, result = job
            if result is None:
                fn(*args)
                return
            try:
                result.set_result(fn(*args))
            except Exception as exc:
                result.set_exception(exc)
            root.after(15, dispatch)

        threading.Thread(target=serve, name="valinor-control", daemon=True).start()
        root.after(15, dispatch)
        root.mainloop()
