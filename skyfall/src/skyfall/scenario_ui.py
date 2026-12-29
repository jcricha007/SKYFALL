"""Guided flight configuration over the same validated scenario used by the CLI."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
import os
import queue
import threading
from .world import MODES as WORLD_MODES, sites, apply_site, validate_world, TOKEN_ENV, LEGACY_TOKEN_ENV, ion_token

from .flight_modes import MODES, apply_aircraft_preset
from .model import resolve
from .scenario import default_scenario, validate_scenario
from .theme import BG, MUTED, TEXT, text_area

FIELDS = (
    ("mass", "Mass (kg)", ("mass", "mass_kg")),
    ("thrust", "Static thrust (N)", ("propulsion", "static_thrust_n")),
    ("ramp", "Ramp angle (°)", ("launch", "ramp_angle_deg")),
    ("length", "Ramp length (m)", ("launch", "ramp_length_m")),
    ("exit", "Launch speed (m/s)", ("launch", "exit_speed_mps")),
    ("takeoff", "Takeoff altitude (m)", ("test_mission", "takeoff_alt_m")),
    ("cruise", "Cruise airspeed (m/s)", ("autopilot", "params", "AIRSPEED_CRUISE")),
)


MISSIONS = {
    'pattern': ('Pattern flight', 'The existing four-waypoint circuit and autoland.\nKeeps the established baseline route.', None),
    'survey': ('Survey sweep', 'Three parallel 500 m legs, 80 m apart at 50 m.\nReturns to the baseline landing approach.',
               [[0, 250, 50], [0, 750, 50], [80, 750, 50], [80, 250, 50],
                [160, 250, 50], [160, 750, 50], [160, -200, 50], [0, -120, 35]]),
    'extended': ('Extended circuit', 'Longer straight legs at 40 m, then return and land.\nUses your cruise and throttle settings.',
                 [[0, 250, 40], [0, 900, 40], [260, 900, 40], [260, -200, 40], [0, -120, 35]]),
}


def apply_mission_preset(scenario, key):
    """Replace the mission only. Preserve unrelated overrides and longer runs."""
    if key not in MISSIONS:
        raise ValueError("Unknown mission preset")
    result = deepcopy(validate_scenario(scenario))
    baseline, _ = resolve(default_scenario())
    mission = deepcopy(baseline["test_mission"])
    points = MISSIONS[key][2]
    if points:
        mission.update(waypoints=deepcopy(points), takeoff_alt_m=points[0][2], timeout_s=600)
    result["overrides"]["test_mission"] = mission
    result["flight_mode"] = "mission"
    result["duration_s"] = max(result["duration_s"], mission["timeout_s"] + 60)
    resolve(result)
    return result


def form_values(scenario):
    model, _ = resolve(scenario)
    values = {"name": scenario["name"], "mode": MODES[scenario.get("flight_mode", "mission")],
              "speedup": str(scenario["speedup"]), "duration": str(scenario["duration_s"]),
              "sitl": scenario.get("sitl_executable", "")}
    for key, _, path in FIELDS:
        value = model
        for part in path: value = value[part]
        values[key] = str(value)
    for i, axis in enumerate("NED"):
        values["wind_" + axis] = str(model["environment"]["wind_mps"][i])
        values["land_" + axis] = str(model["test_mission"]["land"][i])
    world = validate_world(scenario.get("world"))
    home = model['environment']['home']
    values.update(world_mode=WORLD_MODES[world['mode']], asset=str(world.get('ion_asset_id', 2275207)),
                  ellipsoid=str(world.get('origin_height_ellipsoid_m', home['alt_m'])),
                  height_reference=world.get('height_reference', 'Nominal unsurveyed visual anchor'))
    for key in ('lat', 'lon', 'alt_m', 'heading_deg'): values['home_' + key] = str(home[key])
    return values, deepcopy(model["test_mission"]["waypoints"])


def apply_values(scenario, values, waypoints):
    result = deepcopy(scenario)
    result.update(name=values["name"].strip(), speedup=float(values["speedup"]),
                  duration_s=float(values["duration"]), sitl_executable=values["sitl"].strip(),
                  flight_mode=next(key for key, label in MODES.items() if label == values["mode"]))
    for key, label, path in FIELDS:
        if result.get("aircraft_definition") is not None and key in ("mass", "thrust"):
            continue
        group = result["overrides"]
        for part in path[:-1]: group = group.setdefault(part, {})
        try: group[path[-1]] = float(values[key])
        except ValueError as exc: raise ValueError(f"{label}: enter a number") from exc
    result["overrides"].setdefault("environment", {})["wind_mps"] = [float(values["wind_" + a]) for a in "NED"]
    result["overrides"].setdefault("test_mission", {}).update(
        waypoints=deepcopy(waypoints), land=[float(values["land_" + a]) for a in "NED"])
    if 'world_mode' in values:
        home = {key: float(values['home_' + key]) for key in ('lat', 'lon', 'alt_m', 'heading_deg')}
        result['overrides'].setdefault('environment', {})['home'] = home
        mode = next(key for key, label in WORLD_MODES.items() if label == values['world_mode'])
        if mode == 'local': result['world'] = {'schema_version': 1, 'mode': 'local'}
        else:
            site_id = scenario.get('world', {}).get('site_id', 'custom')
            if site_id in sites() and home != sites()[site_id]['home']: site_id = 'custom'
            result['world'] = dict(schema_version=1, mode=mode, site_id=site_id,
                ion_asset_id=int(values['asset']), origin_height_ellipsoid_m=float(values['ellipsoid']),
                height_reference=values['height_reference'].strip())
    validate_scenario(result)
    resolve(result)
    return result


class ScenarioEditor(ttk.Frame):
    def __init__(self, parent, scenario, on_change=lambda: None, is_busy=lambda: False):
        super().__init__(parent)
        self.on_change = on_change
        self.is_busy = is_busy
        self._scenario_revision = 0
        self._sitl_search = None
        self._sitl_timer = None
        self.session_runtime = False
        self.loading = False
        self.dirty = False
        self.serialized = ""
        self.vars = {}
        self.field_widgets = {}
        self.tabs = ttk.Notebook(self); self.tabs.pack(fill="both", expand=True)
        form = ttk.Frame(self.tabs); advanced = ttk.Frame(self.tabs)
        self.tabs.add(form, text="Flight configuration")
        environment_host = ttk.Frame(self.tabs)
        self.tabs.add(environment_host, text="Environment")
        environment_canvas = tk.Canvas(environment_host, bg=BG, highlightthickness=0)
        environment_scroll = ttk.Scrollbar(environment_host, orient='vertical', command=environment_canvas.yview)
        environment_canvas.configure(yscrollcommand=environment_scroll.set)
        environment_scroll.pack(side='right', fill='y'); environment_canvas.pack(fill='both', expand=True)
        environment = ttk.Frame(environment_canvas, padding=20)
        environment_slot = environment_canvas.create_window(0, 0, window=environment, anchor='nw')
        environment_canvas.bind('<Configure>', lambda e: environment_canvas.itemconfigure(environment_slot, width=e.width))
        environment.bind('<Configure>', lambda _: environment_canvas.configure(scrollregion=environment_canvas.bbox('all')))
        self.tabs.add(advanced, text="Advanced JSON")
        from .aircraft_ui import AircraftEditor
        self.aircraft = AircraftEditor(self.tabs, self.get, self.set)
        self.tabs.add(self.aircraft, text="Aircraft definition")
        from .engineering_inputs_ui import EngineeringInputsEditor
        def apply_engineering_inputs(scenario):
            self.set(scenario)
            self.on_change()
        self.engineering_inputs = EngineeringInputsEditor(self.tabs, self.get, apply_engineering_inputs, is_busy)
        self.tabs.add(self.engineering_inputs, text="Engineering inputs")
        from .environment_ui import EnvironmentEditor
        self.physics_environment = EnvironmentEditor(self.tabs, self.get, self.set)
        self.tabs.add(self.physics_environment, text="Flight environment")
        from .fault_ui import FaultEditor
        def apply_fault_schedule(scenario):
            self.set(scenario)
            self.on_change()
        self.faults = FaultEditor(self.tabs, self.get, apply_fault_schedule, is_busy)
        self.tabs.add(self.faults, text="Fault tests")
        canvas = tk.Canvas(form, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(form, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y"); canvas.pack(fill="both", expand=True)
        body = ttk.Frame(canvas, padding=(16, 12))
        slot = canvas.create_window(0, 0, window=body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(slot, width=e.width))
        body.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        body.columnconfigure(0, weight=1); body.columnconfigure(1, weight=1)

        def group(title, row, column, span=1):
            frame = ttk.LabelFrame(body, text=title, padding=14)
            frame.grid(row=row, column=column, columnspan=span, sticky="nsew", padx=6, pady=8)
            frame.columnconfigure(1, weight=1)
            return frame

        def field(parent, key, label, row, choices=None):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, 16), pady=5)
            variable = tk.StringVar(self)
            self.vars[key] = variable
            widget = (ttk.Combobox(parent, textvariable=variable, values=choices, state="readonly")
                      if choices else ttk.Entry(parent, textvariable=variable, width=20))
            widget.grid(row=row, column=1, sticky="ew", pady=5)
            self.field_widgets[key] = widget
            if key == "sitl":
                variable.trace_add("write", self._invalidate_sitl_search)
            else:
                variable.trace_add("write", self.changed)
            return widget

        environment.columnconfigure(1, weight=1)
        ttk.Label(environment, text="GEOGRAPHIC ENVIRONMENT", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky='w', pady=(0,12))
        preset_site = ttk.Combobox(environment, state='readonly', values=[site['name'] for site in sites().values()], width=55)
        self.site_selector = preset_site
        preset_site.set('Choose a nominal simulation site')
        preset_site.grid(row=1, column=0, columnspan=2, sticky='ew', pady=8)
        preset_site.bind('<<ComboboxSelected>>', lambda _: self.choose_site(preset_site.get()))
        for row, (key, label) in enumerate((('world_mode', 'Scenery'), ('home_lat', 'Home latitude (degrees)'),
                ('home_lon', 'Home longitude (degrees)'), ('home_alt_m', 'Simulation home elevation (m)'),
                ('home_heading_deg', 'Initial heading (degrees)'), ('ellipsoid', 'Visual home ellipsoid height (m)'),
                ('height_reference', 'Height reference'), ('asset', 'Cesium ion asset ID')), 2):
            field(environment, key, label, row, list(WORLD_MODES.values()) if key == 'world_mode' else None)
        ttk.Label(environment, text='Presets are nominal and unsurveyed. Check visual ground alignment at each site. Dynamics retain the flat ground at simulation home. Google tiles are visualization only.',
                  style='Muted.TLabel', wraplength=780).grid(row=10, column=0, columnspan=2, sticky='w', pady=12)
        self.token_status = tk.StringVar(self, value='Token available' if ion_token() else 'Token not set')
        ttk.Button(environment, text='Set token for this session…', command=self.set_token).grid(row=11, column=0, sticky='w', pady=6)
        ttk.Label(environment, textvariable=self.token_status, style='Muted.TLabel').grid(row=11, column=1, sticky='w')
        ttk.Label(environment, text='Run scripts/Configure-Cesium.ps1 once to build the Cesium viewer. Asset 2275207 selects Google Photorealistic 3D Tiles. Asset 1 selects Cesium World Terrain. Add the selected asset to your ion account.',
                  style='Muted.TLabel', wraplength=780).grid(row=12, column=0, columnspan=2, sticky='w', pady=10)
        ttk.Button(environment, text='Apply environment', style='Accent.TButton', command=self.apply).grid(row=13, column=1, sticky='e', pady=10)

        mission = group("SESSION", 0, 0)
        field(mission, "name", "Scenario name", 0)
        field(mission, "mode", "Flight mode", 1, list(MODES.values()))
        field(mission, "speedup", "Simulation speed", 2)
        field(mission, "duration", "Maximum duration (s)", 3)
        self.mode_note = ttk.Label(mission, text="", style="Muted.TLabel", wraplength=350)
        self.mode_note.grid(row=4, column=0, columnspan=2, sticky="w", pady=8)
        self.vars["mode"].trace_add("write", self.describe_mode)
        aircraft = group("AIRCRAFT & LAUNCH · ESTIMATED", 0, 1)
        preset = ttk.Combobox(aircraft, values=["EDF 0.8 kg", "EDF 1.1 kg"], state="readonly")
        preset.set("Choose aircraft preset")
        preset.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        preset.bind("<<ComboboxSelected>>", lambda _: self.preset(preset.get()))
        for row, (key, label, _) in enumerate(FIELDS[:5], 1): field(aircraft, key, label, row)
        route = group("MISSION · NORTH / EAST / ALTITUDE (m)", 1, 0)
        for row, (key, label, _) in enumerate(FIELDS[5:]): field(route, key, label, row)
        self.waypoints = ttk.Treeview(route, columns=("north", "east", "altitude"), show="headings", height=4)
        for key in ("north", "east", "altitude"):
            self.waypoints.heading(key, text=key.title() + " (m)")
            self.waypoints.column(key, width=85, stretch=True)
        self.waypoints.grid(row=2, column=0, columnspan=2, sticky="ew", pady=8)
        self.point_vars = [tk.StringVar(self, value="0"), tk.StringVar(self, value="250"), tk.StringVar(self, value="35")]
        edits = ttk.Frame(route); edits.grid(row=3, column=0, columnspan=2, sticky="ew")
        for variable in self.point_vars: ttk.Entry(edits, textvariable=variable, width=9).pack(side="left", padx=3)
        buttons = ttk.Frame(route); buttons.grid(row=4, column=0, columnspan=2, sticky="w", pady=6)
        for label, action in (("Add", self.add_point), ("Replace", self.replace_point), ("Remove", self.remove_point)):
            ttk.Button(buttons, text=label, command=action).pack(side="left", padx=2)
        presets = ttk.Menubutton(buttons, text="Route presets")
        menu = tk.Menu(presets, tearoff=False)
        for key, (title, _, _) in MISSIONS.items():
            menu.add_command(label=title, command=lambda k=key: self.choose_mission(k))
        presets.configure(menu=menu)
        presets.pack(side="left", padx=2)
        self.waypoints.bind("<<TreeviewSelect>>", self.select_point)
        for row, axis in enumerate("NED", 5): field(route, "land_" + axis, "Landing " + {"N": "north", "E": "east", "D": "AGL"}[axis] + " (m)", row)
        weather = group("WEATHER & RUNTIME", 1, 1)
        for row, axis in enumerate("NED"): field(weather, "wind_" + axis, "Wind " + {"N": "north", "E": "east", "D": "down"}[axis] + " (m/s)", row)
        ttk.Label(weather, text="Steady wind in N/E/D coordinates. Positive components blow toward that axis. Terrain is visual; dynamics use flat ground.",
                  style="Muted.TLabel", wraplength=350).grid(row=3, column=0, columnspan=2, sticky="w", pady=10)
        field(weather, "sitl", "ArduPlane executable", 4)
        sitl_actions = ttk.Frame(weather)
        sitl_actions.grid(row=5, column=1, sticky="w", pady=6)
        self.locate_sitl_button = ttk.Button(sitl_actions, text="Locate ArduPlane", command=self.choose_sitl)
        self.locate_sitl_button.pack(side="left")
        ttk.Button(sitl_actions, text="Browse…", command=self.browse_sitl).pack(side="left", padx=6)
        self.sitl_status = tk.StringVar(self, value="Locate selects the newest compatible installed ArduPlane build.")
        ttk.Label(weather, textvariable=self.sitl_status, style="Muted.TLabel", wraplength=350).grid(
            row=6, column=0, columnspan=2, sticky="w", pady=6)
        self.runtime_hint = ttk.Label(weather, style="Muted.TLabel", wraplength=350,
            text="Open your configured native scenario to retain Unreal and Mission Planner paths. Advanced JSON contains the full runtime commands and model overrides.")
        self.runtime_hint.grid(row=7, column=0, columnspan=2, sticky="w", pady=8)
        ttk.Button(body, text="Apply flight configuration", style="Accent.TButton", command=self.apply).grid(row=2, column=0, columnspan=2, sticky="e", padx=8, pady=10)
        ttk.Label(advanced, text="Edit the full scenario, then load JSON into the controls. Conflicting form/JSON edits are reported before flight.",
                  style="Muted.TLabel", padding=10).pack(anchor="w")
        self.editor = text_area(advanced, font=("Consolas", 10), undo=True, wrap="none")
        self.editor.pack(fill="both", expand=True)
        ttk.Button(advanced, text="Load JSON into controls", command=self.load_json).pack(anchor="e", pady=10)
        self.set(scenario)
        self.bind("<Destroy>", self._stop_sitl_search, add="+")

    def changed(self, *_):
        if not self.loading:
            self.dirty = True
            self.on_change()

    def describe_mode(self, *_):
        mode = self.vars["mode"].get()
        if mode == MODES["mission"]: text = "Uses the editable waypoint route below, then autoland."
        elif mode == MODES["show"]: text = "Uses the original EDF airshow route: circles, fast pass, return and autoland."
        elif mode == MODES["connectivity"]: text = "Starts a fresh local stack and measures GCS telemetry/readback. Does not arm."
        else: text = "Uses an AUTO launch to 110 m and a holding orbit. Pilot/show controls are on Flight. Allow at least 900 s for the full demo."
        self.mode_note.configure(text=text)

    def use_session_runtime(self):
        """Keep the local binary selection outside VALINOR aircraft and revisions."""
        self.session_runtime = True
        self.vars["sitl"].set("")
        self.runtime_hint.configure(text="ArduPlane selection applies only to this session. Clear the field to use the local installation. VALINOR saves no executable paths.")

    def for_launch(self, scenario):
        if not self.session_runtime:
            return scenario
        from .valinor_bundle import check_portable_commands
        check_portable_commands(scenario)
        selected = self.vars["sitl"].get().strip()
        if selected and (not Path(selected).is_absolute() or selected.startswith(("\\\\", "//"))):
            raise ValueError("Choose an absolute local ArduPlane path for this session.")
        return dict(scenario, sitl_executable=selected)

    def set(self, scenario):
        if self.session_runtime:
            from .valinor_bundle import check_portable_commands
            check_portable_commands(scenario)
        self._scenario_revision += 1
        values, points = form_values(validate_scenario(scenario))
        if self.session_runtime:
            values.pop("sitl")
        self.initial_values = dict(values)
        self.loading = True
        try:
            for key, value in values.items(): self.vars[key].set(value)
            site_id = scenario.get('world', {}).get('site_id')
            self.site_selector.set(sites()[site_id]['name'] if site_id in sites() else 'Custom / choose a nominal simulation site')
            self.waypoints.delete(*self.waypoints.get_children())
            for point in points: self.waypoints.insert("", "end", values=point)
            self.editor.delete("1.0", "end")
            self.serialized = json.dumps(scenario, indent=2)
            self.editor.insert("1.0", self.serialized)
            self.dirty = False
            self.aircraft.populate(scenario)
            self.engineering_inputs.populate(scenario)
            self.physics_environment.populate(scenario)
            self.faults.populate(scenario)
            for key in ("mass", "thrust"):
                self.field_widgets[key].configure(state="readonly" if scenario.get("aircraft_definition") else "normal")
        finally: self.loading = False

    def matches_saved(self, scenario):
        """Conservative idle check. Any form or raw JSON edit requires a full read."""
        return (not self.dirty and self.editor.get("1.0", "end").strip() == self.serialized.strip()
                and self.serialized == json.dumps(scenario, indent=2))

    def get(self):
        raw = self.editor.get("1.0", "end").strip()
        scenario = validate_scenario(json.loads(raw))
        if self.session_runtime:
            from .valinor_bundle import check_portable_commands
            check_portable_commands(scenario)
        if self.dirty:
            if raw != self.serialized.strip():
                raise ValueError("Both the form and JSON have edits. Load JSON into controls to use the JSON, or undo its edits before applying the form.")
            points = [[float(x) for x in self.waypoints.item(row, "values")] for row in self.waypoints.get_children()]
            values = {key: value.get() for key, value in self.vars.items()}
            if self.session_runtime:
                values["sitl"] = ""
            scenario = apply_values(scenario, values, points)
        resolve(scenario)
        return scenario

    def apply(self):
        try: self.set(self.get()); self.on_change()
        except (ValueError, KeyError, StopIteration) as exc: messagebox.showerror("Flight configuration", str(exc), parent=self)

    def load_json(self):
        try: self.set(validate_scenario(json.loads(self.editor.get("1.0", "end")))); self.on_change()
        except (ValueError, KeyError) as exc: messagebox.showerror("Scenario JSON", str(exc), parent=self)

    def preset(self, name):
        try: self.set(apply_aircraft_preset(self.get(), name)); self.on_change()
        except (ValueError, KeyError) as exc: messagebox.showerror("Aircraft preset", str(exc), parent=self)

    def choose_mission(self, key):
        if self.is_busy():
            return
        title, description, _ = MISSIONS[key]
        if not messagebox.askokcancel(title, description + "\n\nSwitch to Mission mode and replace "
                                     "the route, takeoff, landing and timeout? Run duration may increase.",
                                     parent=self):
            return
        if self.is_busy():
            return
        try:
            self.set(apply_mission_preset(self.get(), key))
            self.on_change()
        except (ValueError, KeyError, StopIteration) as exc:
            messagebox.showerror("Mission preset", str(exc), parent=self)

    def choose_site(self, name):
        try:
            key = next(key for key, site in sites().items() if site['name'] == name)
            self.set(apply_site(self.get(), key)); self.on_change()
        except (ValueError, KeyError) as exc: messagebox.showerror('Environment', str(exc), parent=self)

    def set_token(self):
        token = simpledialog.askstring('Cesium ion', 'Paste an asset-read token. It is held only for this app session.', show='*', parent=self)
        if token is not None:
            os.environ.pop(LEGACY_TOKEN_ENV, None)
            if token.strip(): os.environ[TOKEN_ENV] = token.strip()
            else: os.environ.pop(TOKEN_ENV, None)
            self.token_status.set('Token available' if token.strip() else 'Token not set')

    def choose_sitl(self):
        if self._sitl_search is not None:
            return
        if self.is_busy():
            self.sitl_status.set("Stop the active operation before locating another ArduPlane build.")
            return
        from .sitl_discovery import discover
        original, revision = self.vars["sitl"].get(), self._scenario_revision
        events, stop = queue.Queue(maxsize=1), threading.Event()
        self._sitl_search = (events, stop, original, revision)
        self.locate_sitl_button.configure(state="disabled")
        self.sitl_status.set("Searching installed ArduPlane builds and checking versions…")
        # No Tk objects or bound editor methods are captured by the worker.
        def search():
            try:
                events.put((True, discover(original, stop=stop)))
            except Exception as exc:
                events.put((False, str(exc)))
        threading.Thread(target=search, name="skyfall-locate-arduplane", daemon=True).start()
        self._sitl_timer = self.after(100, self._poll_sitl_search)

    def _invalidate_sitl_search(self, *_):
        self._scenario_revision += 1
        if not self.session_runtime:
            self.changed()

    def _poll_sitl_search(self):
        self._sitl_timer = None
        events, stop, original, revision = self._sitl_search
        try:
            success, result = events.get_nowait()
        except queue.Empty:
            self._sitl_timer = self.after(100, self._poll_sitl_search)
            return
        self._sitl_search = None
        self.locate_sitl_button.configure(state="normal")
        if self.is_busy() or revision != self._scenario_revision or self.vars["sitl"].get() != original:
            self.sitl_status.set("Search finished; current selection preserved because the scenario or operation changed.")
        elif not success:
            self.sitl_status.set("Search could not finish: " + result + ". Use Browse to select a build.")
        elif result.selected is None:
            self.sitl_status.set("No compatible native ArduPlane found. Current path preserved; use Browse to choose an installed build."
                                 + (" Search limit reached." if result.incomplete else ""))
        else:
            selected = result.selected
            self.vars["sitl"].set(selected.path)
            version = "version unavailable (file date used)" if selected.version == "unknown" else "v" + selected.version
            self.sitl_status.set(f"Selected ArduPlane {version} from {len(result.candidates)} compatible build(s)."
                                 + (" Search limit reached; newest among builds found." if result.incomplete else ""))

    def _stop_sitl_search(self, event):
        if event.widget is self:
            if self._sitl_search is not None:
                self._sitl_search[1].set()
            if self._sitl_timer is not None:
                self.after_cancel(self._sitl_timer)
                self._sitl_timer = None

    def browse_sitl(self):
        if self.is_busy():
            self.sitl_status.set("Stop the active operation before changing ArduPlane.")
            return
        path = filedialog.askopenfilename(parent=self, title="Choose local ArduPlane SITL")
        if path: self.vars["sitl"].set(str(Path(path)))

    def select_point(self, *_):
        selected = self.waypoints.selection()
        if selected:
            for var, value in zip(self.point_vars, self.waypoints.item(selected[0], "values")): var.set(value)

    def point(self):
        from .scenario import number
        point = [float(var.get()) for var in self.point_vars]
        for value in point: number(value, "Waypoint coordinate", -100000, 100000)
        number(point[2], "Waypoint AGL", 0)
        return point

    def add_point(self):
        try: self.waypoints.insert("", "end", values=self.point()); self.changed()
        except ValueError as exc: messagebox.showerror("Waypoint", str(exc), parent=self)

    def replace_point(self):
        selected = self.waypoints.selection()
        if not selected: return
        try: self.waypoints.item(selected[0], values=self.point()); self.changed()
        except ValueError as exc: messagebox.showerror("Waypoint", str(exc), parent=self)

    def remove_point(self):
        for row in self.waypoints.selection(): self.waypoints.delete(row)
        self.changed()
