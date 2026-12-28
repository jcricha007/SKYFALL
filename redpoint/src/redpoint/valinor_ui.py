"""Explicit interop commands for the standalone Aircraft page."""
from pathlib import Path
from subprocess import SubprocessError
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from uuid import uuid4

from .valinor import transfer
from .valinor_bundle import NATIVE


def choose(parent, docs):
    if not docs:
        raise ValueError("No compatible aircraft in this project.")
    if len(docs) == 1:
        return docs[0]
    rows = [f"{i}. {d['name']}  ({d['owner']}, edit {d['sequence']}, {d['id'][:8]})"
            for i, d in enumerate(docs, 1)]
    index = simpledialog.askinteger("Aircraft", "\n".join(rows) + "\n\nDocument number",
                                    minvalue=1, maxvalue=len(docs), parent=parent)
    return docs[index - 1] if index else None


def add_exchange(app):
    panel = app.aircraft_project
    bar = ttk.Frame(panel)
    bar.pack(fill="x", pady=(5, 0))

    def project():
        path = filedialog.askopenfilename(parent=panel, title="Select a saved VALINOR project",
                                          filetypes=[("VALINOR", "*.valinor")])
        if path:
            info = transfer("list", source=path)
            return dict(source=path, expected=info["snapshot"]), info["documents"]
        return None, []

    def receive(kind):
        if kind == "legacy":
            from .skyfall_copy import sources
            source = filedialog.askopenfilename(parent=panel, title="Select a portable SKYFALL setup",
                                                filetypes=[("SKYFALL project", "*.skyfall")])
            if not source:
                return
            ids = list(sources(source))
            if not ids:
                raise ValueError("No portable REDPOINT setup in this file.")
            selected = ids[0] if len(ids) == 1 else simpledialog.askstring(
                "REDPOINT setup", "Enter a setup ID from " + ", ".join(ids), parent=panel)
            if not selected:
                return
            params = dict(source=source, document=selected)
        elif kind == "design":
            source = filedialog.askopenfilename(parent=panel, title="Choose a HELIX aircraft or shared revision",
                                                filetypes=[("HELIX", "*.helix *.prism *.json")])
            if not source:
                return
            params = dict(source=source)
        else:
            params, docs = project()
            if not params:
                return
            selected = choose(panel, [d for d in docs if d["supported"] or
                                       (d["owner"], d["format"]) == ("helix", "prism-project/v1")])
            if not selected:
                return
            params["document"] = selected["id"]
            kind = "extract" if selected["supported"] else "helix"
        if kind in ("helix", "design") and messagebox.askyesno("HELIX geometry",
                "Include the matching STEP and display mesh? You can review aircraft properties without them.",
                parent=panel):
            step = filedialog.askopenfilename(parent=panel, filetypes=[("HELIX geometry", "aircraft.step")])
            if not step:
                return
            params["geometry"] = step
        parent = filedialog.askdirectory(parent=panel, title="Save a new REDPOINT aircraft folder here")
        if not parent:
            return
        folder = Path(parent) / ("Flight-" + uuid4().hex[:10])
        transfer(kind, output=folder, **params)
        panel.open_path(folder / NATIVE)
        app.log_event(f"Created REDPOINT aircraft copy in {folder}")

    def publish(action):
        if panel.document is None or not panel.path or panel.changed() or panel.modified:
            raise ValueError("Save the aircraft project before copying it to VALINOR.")
        from .aircraft_project import _file_hash
        if _file_hash(panel.path) != panel.file_hash:
            raise ValueError("The saved aircraft changed. Reopen it before transferring.")
        params = {}
        if action != "create":
            params, docs = project()
            if not params:
                return
            if action == "revise":
                selected = choose(panel, [d for d in docs if d["supported"]])
                if not selected or not messagebox.askyesno("Revise a copy",
                        f"Revise {selected['name']} ({selected['id']}) in a new project copy?", parent=panel):
                    return
                params["document"] = selected["id"]
        output = filedialog.asksaveasfilename(parent=panel, title="New VALINOR file", defaultextension=".valinor",
                                               filetypes=[("VALINOR project", "*.valinor")])
        if output:
            transfer(action, aircraft_file=panel.path, output=output, **params)
            messagebox.showinfo("VALINOR", f"Saved the project copy to\n{output}", parent=panel)

    def run(fn, action):
        if app.task_active:
            return
        try:
            fn(action)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError, ArithmeticError, SubprocessError) as error:
            messagebox.showerror("Aircraft transfer", str(error), parent=panel)

    menu = tk.Menu(bar, tearoff=False)
    for label, action in (("Open aircraft from project…", "extract"), ("Create project…", "create"),
                          ("Add aircraft to copy…", "add"), ("Revise aircraft in copy…", "revise")):
        menu.add_command(label=label, command=lambda a=action: run(receive if a == "extract" else publish, a))
    ttk.Menubutton(bar, text="VALINOR", menu=menu).pack(side="left")
    ttk.Button(bar, text="Import SKYFALL setup…", command=lambda: run(receive, "legacy")).pack(side="left", padx=6)
    ttk.Button(bar, text="Import HELIX aircraft…", command=lambda: run(receive, "design")).pack(side="left", padx=6)
    ttk.Button(app.airframe.actions, text="Import HELIX aircraft…",
               command=lambda: run(receive, "design")).pack(fill="x", pady=3)
