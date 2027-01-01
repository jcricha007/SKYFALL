"""Primary desktop workflow. The display and GCS are independent of editor navigation."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import queue
import threading
from .branding import ACCENT, MUTED, NAVY, TEXT
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .branding import window_logo
from .cli import run_path
from .deployment import deploy
from .sitl_link import find_heli
from . import workspace_scene
from .flight_case import (Draft, Parameter, MassChoiceRequired, FIXED, ROTARY, TRIM, FREEFLIGHT, FIXED_PROFILES, ROTOR_PROFILES,
                          build, load_cad, no_commands)
from .flight_panel import ArduPilotPanel
from .rotary import RELEASE
from .heli_dynamics import FEEDBACK, GOVERNED
from .theme import FONT, BG, LINE
from .viewer_dock import ViewerDock
from .workspace_viewer import WorkspaceViewer


def available_runtimes():
    from .sitl_link import local_sitl_scenario
    try:
        local = local_sitl_scenario({}, allow_missing=True)
    except (KeyError, ValueError, OSError):
        local = {}
    planner = local.get("mission_planner_command") or []
    return {"ArduPlane": Path(local.get("sitl_executable") or "").is_file(),
            "ArduHeli": bool(find_heli()),
            "Mission Planner": bool(planner and Path(planner[0]).is_file())}


class FlightWorkspace:
    def __init__(self, app, shell, *, start_viewer=True):
        self.app, self.root, self.shell = app, app.root, shell
        self.jobs = queue.SimpleQueue()
        self.was_flying = False
        self.working = self.closing = self.advanced = False
        self.built = self.run = None
        self.study_stop = threading.Event()
        self.study_folder = None
        self.timer = self.last_link = None
        self.offered_link = None
        self.auto_samples = False
        self.freeflight = None
        self.manual_point = None
        self.kind = tk.StringVar(self.root, FIXED)
        self.flight = tk.StringVar(self.root, FIXED_PROFILES[0])
        self.duration = tk.StringVar(self.root, "20")
        self.accept = tk.BooleanVar(self.root, False)
        self.planner = tk.BooleanVar(self.root, False)
        self.use_heli = tk.BooleanVar(self.root, False)
        self.control_state = self.last_profile = None
        self.name = tk.StringVar(self.root)
        self.hint = tk.StringVar(self.root)
        self.summary = tk.StringVar(self.root)
        self.notice = tk.StringVar(self.root)
        self.split = tk.PanedWindow(self.root, orient="horizontal", sashwidth=5, sashrelief="flat",
                                    background=LINE, bd=0, opaqueresize=True)
        shell.pack_forget()
        bar = ttk.Frame(self.root, padding=(16, 8), style="Header.TFrame")
        bar.pack(fill="x")
        self.logo = window_logo(self.root, 44, 44)
        ttk.Label(bar, image=self.logo, style="Header.TLabel").pack(side="left")
        ttk.Label(bar, text="SKYFALL", style="Header.TLabel", font=(FONT, 15, "bold")).pack(side="left", padx=(12, 25))
        ttk.Label(bar, text="FLIGHT SIMULATOR", style="HeaderMuted.TLabel", font=(FONT, 9)).pack(side="left")
        self.page_button = ttk.Button(bar, text="Advanced tools", style="Header.TButton", command=self.toggle_tools)
        self.page_button.pack(side="right")
        menu = self.menu = ttk.Menubutton(bar, text="Flight tools", style="Header.TMenubutton")
        self.flight_tools = tk.Menu(menu, tearoff=False)
        menu.configure(menu=self.flight_tools)
        menu.pack(side="right", padx=6)
        self.free_button = ttk.Button(bar, text="Freeflight", style="Header.TButton",
                                      command=self.toggle_freeflight)
        self.free_button.pack(side="right")
        self.flight_tools.add_command(label="Replay last flight", command=self.replay)
        self.flight_tools.add_command(label="Apply Mission setup weather and site", command=self.apply_scene)
        self.flight_tools.add_separator()
        self.flight_tools.add_command(label="Check helicopter balance", command=self.hover_balance)
        self.flight_tools.add_command(label="Compare hover recovery",
                                      command=lambda: self.hover_balance(trials=True))
        self.flight_tools.add_command(label="Run response study", command=self.study)
        self.flight_tools.add_command(label="Cancel study", command=self.study_stop.set)
        self.flight_tools.add_separator()
        self.flight_tools.add_command(label="Load HARDHOME launcher…", command=self.load_launcher)
        self.flight_tools.add_command(label="Start or restart Unreal", command=self.restart_viewer)
        self.flight_tools.add_separator()
        self.flight_tools.add_command(label="Pin built case to project", command=self.pin_to_project)
        self.flight_tools.add_command(label="Restore selected type from project", command=self.restore_from_project)
        ttk.Label(bar, textvariable=app.status, style="HeaderMuted.TLabel", font=(FONT, 10, "bold")).pack(side="right", padx=20)
        self.split.pack(fill="both", expand=True)
        left = ttk.Frame(self.split)
        self.right = tk.PanedWindow(self.split, orient="vertical", sashwidth=5, bd=0,
                                    background=LINE, opaqueresize=True)
        self.setup_width = min(640, max(485, round(self.root.winfo_fpixels("1i") * 5.15)))
        self.split.add(left, minsize=415, width=self.setup_width, stretch="never")
        self.split.add(self.right, minsize=395, stretch="always")
        self.setup = ttk.Frame(left, padding=(16, 10, 14, 12))
        self.setup.pack(fill="both", expand=True)
        self.tools = ttk.Frame(left)
        self._legacy_tools()
        self.dock = ViewerDock(self.right, persistent=True)
        self.viewer = WorkspaceViewer(self.dock)
        self.dock.status.set("Unreal Engine   ·   Starting…")
        self.panel = ArduPilotPanel(self.right)
        self.right.add(self.dock, minsize=220, stretch="always")
        self.right.add(self.panel, minsize=160, height=258, stretch="never")
        self.placeholder = ttk.Label(self.dock.surface, text="Starting Unreal Engine…",
            justify="center", anchor="center", wraplength=420, style="Muted.TLabel")
        self.placeholder.place(relx=.5, rely=.45, anchor="center")
        self.restart = ttk.Button(self.dock.surface, text="Restart Unreal", command=self.viewer.start)
        self._editor()
        self.install(Draft(FIXED))
        self.notice.set("Choose a flight type, then load CAD or open a sample.")
        for variable in (self.flight, self.duration, self.accept, self.use_heli):
            variable.trace_add("write", self.changed)
        if start_viewer:
            self.viewer.start()
        else:
            self.dock.status.set("Unreal Engine   -   Standby")
            self.placeholder.configure(text="Review the project here or start Unreal for flight.")
            self.restart.configure(text="Start Unreal")
            self.restart.place(relx=.5, rely=.67, anchor="center")
        self.tick()

    def _legacy_tools(self):
        bar = ttk.Frame(self.tools)
        bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="Back to flight setup", command=self.toggle_tools).pack(side="left")
        ttk.Button(bar, text="Use current setup", command=self.use_current).pack(side="right")
        self.shell.pack(in_=self.tools, fill="both", expand=True)
        self.shell.lift()
        scroll = self.app.editor_canvas
        scroll.pack_forget()
        self.app.editor_body.pack_forget()
        x = ttk.Scrollbar(self.shell, orient="horizontal", command=scroll.xview)
        y = ttk.Scrollbar(self.shell, orient="vertical", command=scroll.yview)
        x.pack(side="bottom", fill="x")
        y.pack(side="right", fill="y")
        scroll.pack(fill="both", expand=True)
        scroll.configure(xscrollcommand=x.set, yscrollcommand=y.set)
        slot = scroll.create_window(0, 0, window=self.app.editor_body, anchor="nw")
        def resize(event):
            w, h = max(event.width, 1120), max(event.height, 760)
            scroll.itemconfigure(slot, width=w, height=h)
            scroll.configure(scrollregion=(0, 0, w, h))
        scroll.bind("<Configure>", resize)

    def toggle_freeflight(self):
        if self.working or self.app.task_active or self.closing:
            return
        if self.advanced:
            self.toggle_tools()
        if self.freeflight and self.freeflight.visible:
            self.freeflight.hide()
            self.setup.pack(fill="both", expand=True)
            self.free_button.configure(text="Freeflight")
            self.menu.state(["!disabled"])
        else:
            if self.kind.get() != FIXED:
                self.notice.set("Select Fixed wing for Freeflight. Your rotary case is unchanged.")
                return
            if self.freeflight is None:
                from .freeflight_ui import FreeflightPanel
                self.freeflight = FreeflightPanel(self.setup.master, self)
            if self.flight.get() != FREEFLIGHT:
                self.flight.set(FREEFLIGHT)
            self.setup.pack_forget()
            self.free_button.configure(text="Flight setup")
            self.menu.state(["disabled"])
            self.freeflight.show()
        self.split.sash_place(0, self.setup_width, 0)
        self.refresh_controls()

    def toggle_tools(self):
        if self.freeflight and self.freeflight.visible:
            if self.working or self.app.task_active:
                return
            self.toggle_freeflight()
        self.advanced = not self.advanced
        if self.advanced:
            self.app.schedule_redraw()
        (self.setup if self.advanced else self.tools).pack_forget()
        (self.tools if self.advanced else self.setup).pack(fill="both", expand=True)
        self.page_button.configure(text="Flight setup" if self.advanced else "Advanced tools")
        self.split.sash_place(0, max(440, self.split.winfo_width()-460) if self.advanced else self.setup_width, 0)

    def _editor(self):
        box = self.setup
        def line(parent=box, **opts):
            row = ttk.Frame(parent)
            row.pack(fill="x", **opts)
            return row
        def label(text):
            ttk.Label(box, text=text, style="Step.TLabel").pack(anchor="w", pady=(7, 8))
        label("01    AIRCRAFT")
        row = line()
        self.types = []
        for kind in (FIXED, ROTARY):
            b = ttk.Button(row, text=kind, command=lambda k=kind:self.switch(k))
            b.pack(side="left", fill="x", expand=True, padx=(0, 4))
            self.types.append(b)
        row = line(pady=(8, 5))
        self.actions = []
        for name, action in (("Load CAD…", self.open_cad), ("Add inputs…", self.add_inputs),
                             ("Sample", self.sample), ("Linked", self.use_current)):
            button = ttk.Button(row, text=name, command=action, style="Compact.TButton")
            button.pack(side="left", fill="x", expand=True, padx=(0, 4))
            self.actions.append(button)
        ttk.Label(box, textvariable=self.name, font=(FONT, 10, "bold"), wraplength=375).pack(anchor="w")
        ttk.Label(box, textvariable=self.hint, style="Muted.TLabel", wraplength=390).pack(anchor="w", pady=(1, 8))
        row = line()
        ttk.Label(row, text="02    PARAMETERS", style="Step.TLabel").pack(side="left")
        ttk.Label(row, textvariable=self.summary, foreground=ACCENT).pack(side="right")
        table = line(pady=(7, 4), expand=True)
        table.pack_configure(fill="both")
        style = ttk.Style(self.root)
        style.configure("Compact.TButton", padding=(7, 6))
        style.configure("Params.Treeview", rowheight=27, font=(FONT, 9))
        style.configure("Params.Treeview.Heading", font=(FONT, 9, "bold"), padding=(3, 5))
        self.table = ttk.Treeview(table, columns=("label", "value", "source", "state"), show="headings",
                                  height=6, selectmode="browse", style="Params.Treeview")
        for key, title, width in (("label","Parameter",130),("value","Value",92),("source","Source",106),("state","Status",76)):
            self.table.heading(key, text=title, anchor="w")
            self.table.column(key, width=width, minwidth=50)
        for state, color in (("Missing", TEXT), ("Advisory", ACCENT), ("Fallback",TEXT),
                             ("Imported",ACCENT), ("Estimated",MUTED)):
            self.table.tag_configure(state, foreground=color)
        self.table.tag_configure("Fallback", foreground=TEXT, background=NAVY)
        for state in ("Missing", "Unvalidated"):
            self.table.tag_configure(state, background=NAVY, foreground=TEXT, font=(FONT, 9, "bold"))
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.detail)
        self.fallback = ttk.Checkbutton(box, text="Use marked EDF estimates for missing inputs", variable=self.accept)
        self.fallback.pack(anchor="w")
        label("03    SIMULATION CASE")
        row = line()
        self.profiles = ttk.Combobox(row, textvariable=self.flight, state="readonly", width=20)
        self.profiles.pack(side="left", fill="x", expand=True)
        ttk.Label(row, text="Seconds", style="Muted.TLabel").pack(side="left", padx=(12,6))
        self.seconds = ttk.Entry(row, textvariable=self.duration, width=6)
        self.seconds.pack(side="right")
        row = line(pady=(6, 4))
        self.mp = ttk.Checkbutton(row, text="Mission Planner", variable=self.planner)
        self.mp.pack(side="left")
        self.check_sitl = ttk.Button(row, text="Check SITL", style="Compact.TButton", command=self.check_controller)
        self.check_sitl.pack(side="left", expand=True, padx=4)
        self.heli = ttk.Checkbutton(row, text="ArduHeli observer", variable=self.use_heli)
        self.heli.pack(side="right")
        row = line(pady=(5, 2))
        self.make = ttk.Button(row, text="Build case", command=self.build, style="Accent.TButton")
        self.fly = ttk.Button(row, text="Deploy in Unreal", command=self.deploy, style="Accent.TButton")
        self.end = ttk.Button(row, text="Stop", command=self.app.request_stop)
        for b in (self.make, self.fly, self.end):
            b.pack(side="left", expand=True, fill="x", padx=(0, 4))
        self.status = ttk.Label(box, textvariable=self.notice, wraplength=390, style="Muted.TLabel", anchor="nw")
        self.status.pack(fill="x", pady=(7, 0))
        self.status.bind("<Configure>", lambda e: self.status.configure(wraplength=max(180,e.width-2)))
        self.status.bind("<Double-Button-1>", self.open_output)

    def open_output(self, *_):
        folder = (self.study_folder or (self.run if self.run and self.run.is_dir()
                                        else self.built.directory if self.built else None))
        if folder and os.name == "nt":
            os.startfile(str(folder))

    def check_controller(self):
        from .sitl_runtime import check_local
        vehicle = "ArduPlane" if self.kind.get() == FIXED else "ArduHeli"

        def display(result):
            if result["status"] == "started":
                self.notice.set(f"{vehicle} {result['version']} started and returned help. "
                                "A live connection still requires a heartbeat.")
            else:
                self.notice.set(result["error"])

        self.submit(f"Checking {vehicle} startup without a flight.", lambda: check_local(vehicle),
                    display, keep_run=True)

    def detail(self, *_):
        selected = self.table.selection()
        if selected and not self.app.task_active:
            r = self.rows[int(selected[0])]
            self.notice.set(f"{r.label}    {r.value}    ·    {r.source}    ·    {r.state}")

    def changed(self, *_):
        self.study_folder = None
        if self.built:
            self.notice.set("Case settings changed. Build again to deploy.")
        self.built = None
        self.run = None
        profile = self.flight.get()
        if self.last_profile != profile:
            if self.last_profile in FIXED_PROFILES and profile in FIXED_PROFILES:
                if profile == FREEFLIGHT and self.duration.get() in ("20", "480"):
                    self.duration.set("600")
                elif self.last_profile == FREEFLIGHT and self.duration.get() == "600":
                    self.duration.set("20" if profile == TRIM else "480")
                elif self.last_profile == TRIM and self.duration.get() == "20":
                    self.duration.set("480")
                elif profile == TRIM and self.duration.get() == "480":
                    self.duration.set("20")
            self.last_profile = profile
        autopilot = self.autopilot()
        if self.panel.vehicle != (autopilot or "Physics"):
            self.planner.set(bool(autopilot and self.runtimes["Mission Planner"]))
        self.panel.reset(FREEFLIGHT if profile == FREEFLIGHT else autopilot or "Physics")
        if self.kind.get() == ROTARY:
            self.hint.set("Free rigid-body response. Stops at the hover limits." if self.flight.get() == RELEASE else
                          "Ideal support holds attitude and lateral position. Estimated hover data.")
            if profile in (GOVERNED, FEEDBACK):
                self.hint.set("No artificial support. Load a matching plant. " +
                              ("Local ArduHeli drives simulated servos." if profile == FEEDBACK else
                               "Governors hold initial rotor speeds."))
        elif profile == FREEFLIGHT:
            self.hint.set("Freeflight · manual JSBSim flight from 100 m above home. Open Freeflight to set up controls.")
        elif self.flight.get() == TRIM:
            self.hint.set(f"Still air at {self.draft.trim_speed_mps:g} m/s and 100 m above home. Physics only.")
        else:
            self.hint.set("HELIX, STEP or binary STL    ·    mm, X aft, Y right, Z up")
        self.refresh_controls()

    def autopilot(self):
        if self.kind.get() == ROTARY:
            return "ArduHeli" if self.use_heli.get() or self.flight.get() == FEEDBACK else None
        return None if self.flight.get() in (TRIM, FREEFLIGHT) else "ArduPlane"

    def switch(self, kind, *, load_default=True):
        if self.kind.get() == kind or self.working or self.app.task_active:
            return
        self.kind.set(kind)
        self.flight.set((FIXED_PROFILES if kind == FIXED else ROTOR_PROFILES)[0])
        self.duration.set("20")
        self.install(Draft(kind))
        self.notice.set("Load the aircraft and its matching inputs.")
        if self.auto_samples and load_default:
            self.sample(automatic=True)

    @staticmethod
    def review(draft):
        return draft, draft.selection(), draft.rows(), available_runtimes()

    def install(self, draft, *, linked=None, reviewed=None):
        _, selection, rows, runtimes = reviewed if reviewed is not None else self.review(draft)
        # Keep the mesh first and collect the actionable input gaps directly beneath it.
        rows[1:] = sorted(rows[1:], key=lambda row: {"Missing": 0, "Fallback": 1}.get(row.state, 2))
        self.draft = draft
        self.last_link = linked
        self.runtimes = runtimes
        self.control_state = None
        self.kind.set(draft.kind)
        self.accept.set(False)
        self.built = self.run = None
        fixed = draft.kind == FIXED
        self.actions[2].configure(text="Vulcan" if fixed else "DF-01")
        self.profiles.configure(values=FIXED_PROFILES if fixed else ROTOR_PROFILES)
        for b in self.types:
            b.configure(style="Accent.TButton" if b.cget("text")==draft.kind else "TButton")
        self.name.set(draft.name or "No aircraft loaded")
        self.hint.set("HELIX, STEP or binary STL    ·    mm, X aft, Y right, Z up" if fixed else
                      "DRAGONFLY handoff ZIP, model JSON, STEP or binary STL")
        self.viewer.select(selection, draft.parts)
        self.gaps = sum(r.state=="Missing" for r in rows)
        self.fallbacks = sum(r.state=="Fallback" for r in rows)
        for runtime in ("ArduPlane" if fixed else "ArduHeli", "Mission Planner"):
            exists = self.runtimes[runtime]
            rows.append(Parameter(runtime, "File found" if exists else "Missing", "Local runtime",
                                  "Available" if exists else "Advisory"))
        self.rows = rows
        self.table.delete(*self.table.get_children())
        for i,r in enumerate(rows):
            value = "-" if r.state == "Missing" else r.value
            source = r.source
            if r.state == "Fallback" and source.startswith("EDF · need "):
                source = source.removeprefix("EDF · need ")
            if len(value) > 15:
                value = value[:12].rstrip() + "…"
            self.table.insert("", "end", iid=str(i), tags=(r.state,),
                              values=(r.label, value, source, r.state))
        self.table.yview_moveto(0.)
        counts = [f"{n} {label}" for n, label in ((self.gaps, "missing"), (self.fallbacks, "fallback")) if n]
        self.summary.set("  /  ".join(counts) or "Estimated")
        if self.gaps:
            self.notice.set("Supply the missing parameters before building.")
        elif self.fallbacks:
            self.notice.set("Add the missing inputs or accept the marked EDF estimates for a screening run.")
        else:
            self.notice.set("Select a row to inspect its full value and source.")
        self.changed()

    def submit(self, message, fn, done, *, keep_run=False):
        if self.app.task_active or self.working:
            return
        self.working = True
        if not keep_run:
            self.run = None
        self.refresh_controls()
        self.notice.set(message)
        def worker():
            try:
                result = fn()
                self.jobs.put((done, result, None))
            except Exception as exc:
                self.jobs.put((None, None, str(exc)))
        threading.Thread(target=worker, name="skyfall-case", daemon=True).start()

    def open_cad(self):
        path = filedialog.askopenfilename(parent=self.root, title="Open aircraft model",
            filetypes=[("Aircraft CAD and handoffs","*.stl *.step *.stp *.json *.zip *.dfly *.helix *.prism"),("All","*.*")])
        if path:
            self.load(Path(path))

    def load(self, path):
        kind, previous = self.kind.get(), self.draft
        revision = self.link_revision()
        def read_aircraft():
            result = load_cad(path, kind)
            if previous.helix and previous.mesh is None and result.mesh and result.helix is None:
                result = result.with_helix(previous.helix)
            return self.review(result)
        def install_if_current(review):
            if (self.draft is not previous or self.kind.get() != kind
                    or self.link_revision() != revision or self.closing):
                self.notice.set("Aircraft changed during import. Select the file again.")
                return
            self.install(review[0], reviewed=review)
        self.submit("Reading CAD and checking revisions…", read_aircraft, install_if_current)

    def sample(self, *, automatic=False):
        from .sitl_link import project_root
        name = "Vulcan-Rev-001.step" if self.kind.get() == FIXED else "DF-01-SKYFALL.zip"
        path = project_root()/".runtime/samples"/name
        if path.is_file():
            self.load(path)
        elif not automatic:
            self.notice.set(f"{name} is missing. Use Load CAD to select the aircraft.")

    def add_inputs(self):
        path = filedialog.askopenfilename(parent=self.root, title="Load producer data for the selected aircraft",
                                          filetypes=[("Engineering inputs","*.json *.helix *.prism *.csv")])
        if path:
            draft = self.draft
            linked = self.last_link
            def read_inputs():
                try:
                    return self.review(draft.with_input(path))
                except MassChoiceRequired as choice:
                    return choice
            def checked(result):
                if isinstance(result, MassChoiceRequired):
                    if messagebox.askyesno("Select mass properties", str(result), parent=self.root):
                        self.submit("Checking structural mapping…",
                                    lambda:self.review(draft.with_input(path, replace_helix_mass=True)), checked)
                    else:
                        self.notice.set("Retained the current HELIX mass properties.")
                else:
                    if self.draft is draft and self.require_current_link():
                        self.install(result[0], linked=linked, reviewed=result)
            self.submit("Checking source evidence…", read_inputs, checked)

    def link_revision(self):
        link = self.app.airframe_link
        return link.generation, (link.document or {}).get("snapshot")

    def require_current_link(self):
        if self.last_link is None or self.last_link == self.link_revision():
            return True
        self.install(Draft(FIXED))
        self.notice.set("The linked aircraft changed. Select Linked and rebuild.")
        return False

    def use_current(self):
        if self.working or self.app.task_active:
            return
        link = self.app.airframe_link
        try:
            scenario = no_commands(self.app.scenario())
            design, asset = deepcopy(link.document), link.asset
            if not design and not self.advanced:
                raise ValueError("No linked HELIX aircraft. Use Load CAD or link one in Advanced tools.")
            if design and not asset:
                raise ValueError("Wait for the linked HELIX STEP and display mesh.")
            if not design and not self.draft.mesh:
                raise ValueError("Load fixed-wing CAD first or import a HELIX aircraft in Advanced tools.")
            if self.kind.get() != FIXED and not design:
                raise ValueError("Choose a HELIX design before replacing this helicopter.")
            d = Draft(FIXED, scenario["name"], asset.binary if asset else self.draft.mesh, scenario)
            for name, entry in scenario.get("aircraft_definition", {}).get("sources", {}).items():
                if entry["status"] != "assumed":
                    d.origins[name] = "Aircraft"
            if design:
                from .input_status import stale_binding
                binding = (self.app.aircraft_project.document or {}).get("design")
                if stale_binding(scenario, design, binding):
                    raise ValueError("Refresh the linked HELIX revision in Advanced tools.")
                d = d.with_helix(design, asset)
            if self.advanced:
                self.toggle_tools()
            self.switch(FIXED, load_default=False)
            self.duration.set(str(scenario["duration_s"]))
            self.install(d, linked=self.link_revision() if design else None)
        except Exception as exc:
            self.notice.set(str(exc))

    def build(self):
        if self.working or self.app.task_active or not self.require_current_link():
            return
        draft, profile, raw, accept = self.draft, self.flight.get(), self.duration.get(), self.accept.get()
        observe_heli = self.autopilot() == "ArduHeli"
        self.built = None
        def freeze():
            try:
                seconds = float(raw)
            except ValueError as exc:
                raise ValueError("Enter a numeric duration in seconds.") from exc
            case = build(draft, run_path(), profile, seconds, allow_estimates=accept, observe_heli=observe_heli)
            return case, case.verify()["trim"] if profile == FREEFLIGHT else None
        def finished(result):
            case, self.manual_point = result
            self.built = case
            self.notice.set(f"Built {case.digest[:10]}. Double-click here to open the case folder.")
            self.app.log_event(f"Built {draft.name} in {case.directory}")
        self.submit("Building the simulation case…", freeze, finished)

    def project_job(self, pinning):
        if self.app.task_active or self.working or not self.require_current_link():
            return
        from . import aircraft_project as aircraft, flight_assets
        panel = self.app.aircraft_project
        if not panel.document or not panel.asset_root:
            self.notice.set("Open a VALINOR project or save a native aircraft project first.")
            return
        if pinning and not self.built:
            self.notice.set("Build the selected case before pinning it.")
            return
        original, folder = deepcopy(panel.document), panel.asset_root
        fingerprint, link = aircraft.digest(original), self.link_revision()
        kind, case, draft = self.kind.get(), self.built, self.draft
        def work():
            if pinning:
                return flight_assets.attach(original,folder,case,draft)
            return flight_assets.restore(original,folder,kind)
        def done(value):
            if (panel.asset_root != folder or aircraft.digest(panel.document)!=fingerprint or
                    self.link_revision()!=link or self.draft is not draft or self.built is not case):
                self.notice.set("Project or selection changed. Repeat the operation.")
                return
            if pinning:
                panel.document = value
                panel.modified = True
                panel.update_summary()
                self.notice.set(f"Pinned {draft.name}. Save the project to keep the snapshot.")
            else:
                restored, profile, duration = value
                linked = None
                if restored.helix and link[1]:
                    if restored.helix["snapshot"]!=link[1]:
                        self.notice.set("Linked HELIX revision changed. Review the current design.")
                        return
                    linked = link
                self.flight.set(profile)
                self.duration.set(str(duration))
                self.planner.set(False)
                self.use_heli.set(profile==FEEDBACK)
                self.install(restored,linked=linked)
                if self.advanced:
                    self.toggle_tools()
                self.notice.set(f"Restored {restored.name}. Review inputs and rebuild before flying.")
        self.submit("Pinning reviewed inputs." if pinning else "Checking project assets.",work,done)

    def pin_to_project(self):
        self.project_job(True)

    def restore_from_project(self):
        self.project_job(False)

    def hover_balance(self, *, trials=False):
        if self.working or self.app.task_active or not self.require_current_link():
            return
        if not self.built or self.draft.kind != ROTARY:
            self.notice.set("Build a rotary case before checking balance.")
            return
        case, folder, previous = self.built, run_path(), self.run
        if trials:
            from . import heli_response as engine
            self.study_stop.clear()
            options = {"stop": self.study_stop}
            message = "Comparing hover recovery. Cancel from Flight tools."
        else:
            from . import heli_balance as engine
            options = {}
            message = "Checking helicopter balance."

        def finished(result):
            self.study_folder = folder
            self.run = previous
            self.notice.set(engine.headline(result) + " Double-click for report.")
            self.app.log_event(f"Helicopter balance report in {folder}")

        self.submit(message, lambda: engine.run(case, folder, **options), finished)

    def study(self):
        if self.working or self.app.task_active or not self.require_current_link():
            return
        if not self.built:
            self.notice.set("Build a case before running a study.")
            return
        from .studies import run
        case, folder, previous = self.built, run_path(), self.run
        self.study_stop.clear()
        def finished(result):
            self.study_folder = folder
            self.run = previous
            line = f"{result['complete']}/{len(result['planned'])} complete. Double-click for traces and limits."
            self.notice.set(line)
            self.app.log_event(f"Study {result['state']} in {folder}")
        self.submit("Running response study. Cancel from Flight tools.",
                    lambda:run(case,folder,stop=self.study_stop), finished)

    def apply_scene(self):
        if self.working or self.app.task_active or not self.require_current_link():
            return
        try:
            draft = workspace_scene.transfer(self.draft, self.app.scenario())
            self.install(draft, linked=self.last_link)
            from .flight_case import MISSION
            self.flight.set(MISSION)
            world = (draft.scenario.get("world") or {}).get("site_id", "local")
            self.notice.set(f"Mission environment applied at {world}. Review and rebuild.")
        except Exception as exc:
            self.notice.set(str(exc))

    def load_launcher(self):
        from . import hardhome
        if self.app.task_active or self.working:
            return
        if self.kind.get() != FIXED:
            self.notice.set("Choose Fixed wing to load the HARDHOME frame.")
            return
        path = filedialog.askopenfilename(parent=self.root, title="HARDHOME FW05 Rev A",
                                          filetypes=[("FW05 deployed assembly", "*.zip *.step *.stp")])
        if not path:
            return

        def installed(_):
            self.viewer.select(self.draft.selection(), self.draft.parts)
            self.notice.set("HARDHOME FW05 A loaded for fixed wings. Visual only. Flight model unchanged.")

        self.submit("Preparing the HARDHOME FW05 A ground frame…", lambda: hardhome.install(path),
                    installed, keep_run=True)

    def restart_viewer(self):
        if not self.working and not self.app.task_active:
            if self.viewer.running:
                self.notice.set("The viewer is already connected.")
                return
            self.viewer.start()

    def replay(self):
        if self.app.task_active or self.working:
            return
        if not self.run or not self.built or not self.viewer.ready or not self.require_current_link():
            self.notice.set("Run the selected case and connect Unreal before replay.")
            return
        from .articulation import replay
        case, folder = self.built, self.run
        self.study_folder = None
        self.panel.reset("Replay")
        self.app.footer.set("Playing recorded poses from the last flight.")
        self.app.task(lambda: replay(case, folder, self.viewer, self.app.stop, self.app.receive),
                      run_dir=folder, pose_source="recording-replay")

    def deploy(self, *, pilot=None):
        manual = self.flight.get() == FREEFLIGHT
        if manual and pilot is None:
            if not self.freeflight or not self.freeflight.visible:
                self.toggle_freeflight()
            return
        if pilot is not None and not manual:
            raise ValueError("Select Freeflight before starting pilot controls.")
        geo = workspace_scene.geographic(self.draft.scenario)
        if (self.working or self.app.task_active or not self.built or (not geo and not self.viewer.ready)
                or not self.require_current_link()):
            return
        case = self.built
        fixed = self.kind.get() == FIXED
        heli = find_heli() if self.autopilot() == "ArduHeli" else None
        if self.autopilot() == "ArduPlane" and not available_runtimes()["ArduPlane"]:
            self.notice.set("ArduPlane is missing. Configure SITL or select JSBSim trim flight.")
            return
        if self.autopilot() == "ArduHeli" and not heli:
            self.notice.set("ArduHeli is missing. Configure the runtime or select physics only.")
            return
        planner = self.planner.get() and bool(self.autopilot())
        directory = run_path()
        def emit(m):
            self.app.events.put(("log",m))
        if geo:
            if manual:
                self.notice.set("Freeflight requires the local Unreal scene.")
                return
            try:
                from .workspace_viewer import native_profile
                config = workspace_scene.geographic_launch(case,native_profile(),planner)
            except Exception as exc:
                self.notice.set(str(exc))
                return
            def execute():
                return workspace_scene.fly(case, config, directory, self.viewer, self.app.stop,
                    self.app.receive, emit, self.panel, lambda k,d:self.app.events.put(("director",(k,d))))
        else:
            def execute():
                return deploy(case, directory, self.viewer, self.app.stop, self.app.receive,
                              emit, self.panel, planner=planner, heli=heli, pilot=pilot)
        self.panel.reset(FREEFLIGHT if manual else self.autopilot() or "Physics")
        self.study_folder = None
        self.run = directory
        self.app.task(execute, run_dir=directory,
                      pose_source="freeflight" if manual else "fixed-trim" if self.flight.get() == TRIM else
                                  "native-session-requested" if fixed else "rotary-session")
        self.notice.set("Deploying…")
        self.refresh_controls()

    def refresh_controls(self):
        busy = self.working or self.app.task_active or self.closing
        fixed = self.kind.get() == FIXED
        manual = self.flight.get() == FREEFLIGHT
        visible = bool(self.freeflight and self.freeflight.visible)
        state = (busy, visible, self.app.task_active, fixed, self.autopilot(), self.gaps, self.fallbacks,
                 self.accept.get(), bool(self.built), self.viewer.ready, self.flight.get())
        if state == self.control_state:
            return
        self.control_state = state
        for button in (*self.actions, *self.types, self.seconds):
            button.configure(state="disabled" if busy else "normal")
        self.profiles.configure(state="disabled" if busy else "readonly")
        self.fallback.configure(state="disabled" if busy or not self.fallbacks else "normal")
        self.heli.configure(state="disabled" if busy or fixed or self.flight.get() == FEEDBACK or not self.runtimes["ArduHeli"] else "normal")
        self.mp.configure(state="normal" if not busy and self.autopilot() and self.runtimes["Mission Planner"] else "disabled")
        self.check_sitl.configure(state="disabled" if busy else "normal")
        self.make.configure(state="disabled" if busy or self.gaps or (self.fallbacks and not self.accept.get()) else "normal",
                            style="TButton" if self.built else "Accent.TButton")
        ready = self.viewer.ready or workspace_scene.geographic(self.draft.scenario)
        self.fly.configure(text="Open Freeflight" if manual else "Deploy in Unreal",
                           state="normal" if not busy and (manual or (self.built and ready)) else "disabled")
        self.free_button.configure(state="disabled" if busy else "normal")
        self.page_button.configure(state="disabled" if visible and busy else "normal")
        self.end.configure(state="normal" if self.app.task_active else "disabled")

    def tick(self):
        self.timer = None
        if self.closing:
            return
        try:
            while not self.jobs.empty():
                done, result, error = self.jobs.get()
                self.working = False
                if error:
                    self.notice.set(error)
                else:
                    done(result)
            while not self.viewer.updates.empty():
                line = self.viewer.updates.get()
                if line.startswith("Unreal unavailable"):
                    self.dock.status.set("Unreal Engine   ·   Offline")
                    self.placeholder.configure(text=line)
                    self.placeholder.place(relx=.5, rely=.45, anchor="center")
                    self.restart.place(relx=.5, rely=.67, anchor="center")
                    if self.run and self.app.task_active and not workspace_scene.geographic(self.draft.scenario):
                        self.app.request_stop()
                else:
                    self.dock.status.set(line)
                    self.restart.place_forget()
                    if self.viewer.running:
                        self.placeholder.place_forget()
            if not self.working and not self.app.task_active:
                link = self.app.airframe_link
                if not self.require_current_link():
                    self.offered_link = self.link_revision()
                elif (link.document and link.asset and not self.advanced and not self.draft.mesh
                      and not self.draft.helix and self.kind.get() == FIXED
                      and self.offered_link != self.link_revision()):
                    self.offered_link = self.link_revision()
                    self.use_current()
            self.panel.poll(self.app.task_active, self.app.display_pose if self.run else None)
            if (self.run and self.run == self.app.last_run and self.study_folder is None
                    and not self.working and (self.app.task_active or self.was_flying)):
                self.notice.set(self.app.footer.get() if self.app.task_active else
                                self.app.director_text.get()[:165])
            self.was_flying = self.app.task_active
            self.refresh_controls()
        except Exception as exc:
            self.notice.set(str(exc))
        finally:
            self.timer = self.root.after(100, self.tick)

    def close(self):
        if self.freeflight:
            self.freeflight.shutdown()
        self.study_stop.set()
        self.closing = True
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        return self.viewer.close() and (not self.working or not self.jobs.empty())
