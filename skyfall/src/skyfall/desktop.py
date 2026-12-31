"""Native desktop workbench. All simulation work runs off the Tk event thread."""
from __future__ import annotations
from collections import deque
import json
import math
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from .plotting import CanvasLayer, DesktopStats, NumericHistory, envelope
from .branding import ACCENT, SKY, GROUND, GRID
from .cli import run_path
from .inspection import inspect_run
from .assessment import assess_run, load_profile
from .model import prepare
from .protocol import PHASES
from .scenario import default_scenario, load_scenario
from .session import doctor, run_session
from .sitl_link import local_sitl_scenario, connect_scenario
from .telemetry import replay
from .flight_modes import MODES, MANEUVERS, PilotCommands
from .scenario_ui import ScenarioEditor
from .reference_flight_ui import CONFIGURED_AIRCRAFT, AIRCRAFT_LABELS, ReferenceFlightSetup
from .theme import BG, PANEL, INSET, TEXT, MUTED, LINE, FONT, apply_theme, text_area

EMPTY_METRICS = "SIM   — s       AIRSPEED   — m/s       HEIGHT / HOME   — m       PHASE   —"
HISTORY_LIMIT = 5000


class Workbench:
    def __init__(self, root, *, hosted=False):
        self.root = root
        from .airframe_link import AirframeLink
        self.airframe_link = AirframeLink()
        self.airframe_link.failed = self.report_geometry_error
        from .cayley_ui import CayleyController
        self.cayley = CayleyController(root)
        from .live_navigation_ui import LiveNavigationController
        self.live_navigation = LiveNavigationController(root)
        self.events = queue.Queue()
        self.pose_lock = threading.Lock()
        self.pending_poses = deque(maxlen=HISTORY_LIMIT)
        self.display_pose = None
        self.stats = DesktopStats()
        self.track_data, self.chart_data = NumericHistory(), NumericHistory()
        self.track = []
        self.samples = []
        self.stop = threading.Event()
        self.thread = None
        self.task_active = False
        self.user_stop_requested = False
        self.redraw_after = None
        self.tick_after = None
        self.scenario_path = None
        self.last_run = None
        self.last_pose_wall = 0
        self.last_heartbeat_wall = 0
        self.last_mav_text = "AUTOPILOT  /  OFFLINE"
        self.engineering_windows = []
        self.engineering = None
        self.pilot = PilotCommands()
        self.session_mode = None
        self.control_active = False
        self.pressed_keys = set()
        self.current_page = None
        self.pose_source = "none"
        self.aircraft_choice = tk.StringVar(root, value=CONFIGURED_AIRCRAFT)
        self.flight_source = tk.StringVar(root, value="JSBSim · configured aircraft · estimated / unvalidated")
        root.title("SKYFALL | Flight & Engineering")
        root.geometry("1540x940")
        root.minsize(1120, 760)
        apply_theme(root)
        self.status = tk.StringVar(root, value="IDLE")
        self.footer = tk.StringVar(root, value="Connect SITL to start ArduPlane and JSBSim. Open native setup for a flight with Unreal.")
        self.current_name = tk.StringVar(root, value="EDF baseline / box mission")
        self.mav_status = tk.StringVar(root, value="AUTOPILOT  /  OFFLINE")
        self.gcs_status = tk.StringVar(root, value="Mission Planner · idle")
        self.world_status = tk.StringVar(root, value="Environment · idle")
        self.director_text = tk.StringVar(root, value="Select a flight mode, check setup, then start a session.")
        self.flight_mode = tk.StringVar(root, value=MODES["mission"])
        self.throttle = tk.DoubleVar(root, value=.55)
        self.control_status = tk.StringVar(root, value="Manual input inactive")
        self.buttons = []
        # Keep every editor inside its scrolling canvas. A root-level child
        # placed inside a descendant can be obscured by the later viewer split.
        self.shell = ttk.Frame(root)
        self.shell.pack(fill="both", expand=True)
        self.editor_canvas = tk.Canvas(self.shell, bg=BG, bd=0, highlightthickness=0)
        self.editor_canvas.pack(fill="both", expand=True)
        shell = self.editor_body = ttk.Frame(self.editor_canvas)
        shell.pack(fill="both", expand=True)
        self.workspace = None
        from tkinter.font import Font
        nav_width = Font(root=root, font=(FONT, 10, "bold")).measure("Airframe & Geometry") + 54
        rail = ttk.Frame(shell, width=max(190, nav_width))
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        from .branding import LOGO_BACKGROUND, window_logo
        self.brand_image = window_logo(root, 96, 96)
        tk.Label(rail, image=self.brand_image, text="SKYFALL", bg=LOGO_BACKGROUND, fg=TEXT,
                 font=(FONT, 16, "bold"), bd=0, pady=10).pack(fill="x", pady=(0, 12))
        ttk.Label(rail, text="WORKSPACE", style="Muted.TLabel", font=(FONT, 8, "bold")).pack(anchor="w", padx=22, pady=(0, 18))
        self.pages, self.nav_buttons = {}, {}
        for key, label in (("airframe", "Airframe & Geometry"), ("sources", "Input status"),
                           ("flight", "Flight"), ("aircraft", "Aircraft"), ("cockpit", "Cockpit"),
                           ("scenario", "Mission setup"), ("engineering", "Engineering"), ("review", "Run review")):
            button = ttk.Button(rail, text=label, style="Nav.TButton", command=lambda k=key: self.show_page(k))
            button.pack(fill="x", padx=10, pady=3); self.nav_buttons[key] = button
        ttk.Frame(rail).pack(fill="both", expand=True)
        ttk.Separator(rail).pack(fill="x", padx=20, pady=14)
        ttk.Label(rail, text="MODEL STATUS", style="Muted.TLabel", font=(FONT, 8)).pack(anchor="w", padx=22)
        tk.Label(rail, text="Estimated /\nunvalidated", bg=BG, fg=ACCENT, font=(FONT, 9), justify="left", pady=8).pack(anchor="w", padx=22)
        ttk.Label(rail, text="HELIX design testing\nReference aircraft", style="Muted.TLabel", padding=(22, 6, 0, 24)).pack(anchor="w")
        ttk.Separator(shell, orient="vertical").pack(side="left", fill="y")
        main = ttk.Frame(shell, padding=(22, 14)); main.pack(side="left", fill="both", expand=True)
        header = ttk.Frame(main); header.pack(fill="x", pady=(5, 14))
        self.page_title = tk.StringVar(root, value="Flight")
        self.page_description = tk.StringVar(root)
        ttk.Label(header, textvariable=self.page_title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(header, textvariable=self.page_description, style="Muted.TLabel").pack(anchor="w", pady=(5, 0))
        context = ttk.Frame(main, style="Card.TFrame", padding=(14, 10)); context.pack(fill="x", pady=(0, 14))
        ttk.Label(context, textvariable=self.current_name, style="Card.TLabel").pack(side="left")
        tk.Label(context, textvariable=self.status, bg=PANEL, fg=ACCENT, font=(FONT, 10, "bold")).pack(side="right")
        host = ttk.Frame(main); host.pack(fill="both", expand=True)
        for key in self.nav_buttons:
            self.pages[key] = ttk.Frame(host)
        flight = self.pages["flight"]
        flight.columnconfigure(0, weight=1); flight.columnconfigure(1, minsize=270)
        flight.rowconfigure(0, weight=1)
        plots = ttk.Frame(flight); plots.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        plots.columnconfigure(0, weight=1, uniform="plots"); plots.columnconfigure(1, weight=1, uniform="plots")
        plots.rowconfigure(3, weight=1); plots.rowconfigure(4, weight=1)
        self.metrics = tk.StringVar(root, value=EMPTY_METRICS)
        self.metric_values = [tk.StringVar(root, value="—") for _ in range(4)]
        cards = ttk.Frame(plots); cards.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        for index, label in enumerate(("SIM TIME", "AIRSPEED", "HEIGHT / HOME", "FLIGHT PHASE")):
            cards.columnconfigure(index, weight=1)
            card = ttk.Frame(cards, style="Card.TFrame", padding=14)
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 4, 0))
            ttk.Label(card, text=label, style="CardMuted.TLabel", font=(FONT, 8)).pack(anchor="w")
            ttk.Label(card, textvariable=self.metric_values[index], style="Card.TLabel", font=(FONT, 17, "bold")).pack(anchor="w", pady=(6, 0))
        ttk.Label(plots, textvariable=self.mav_status, style="Muted.TLabel", padding=(0, 4)).grid(row=1, column=0, columnspan=2, sticky="w")
        caption = ttk.Label(plots, textvariable=self.director_text, style="Card.TLabel", padding=12, wraplength=750)
        caption.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 4))
        ttk.Label(plots, textvariable=self.flight_source, style="Muted.TLabel", wraplength=700).grid(row=5, column=0, columnspan=2, sticky="w", pady=6)
        caption.bind("<Configure>", lambda e: caption.configure(wraplength=max(200, e.width - 24)))
        self.attitude = tk.Canvas(plots, bg=PANEL, highlightthickness=0, width=300, height=160)
        self.attitude.grid(row=3, column=0, sticky="nsew", padx=(0, 8), pady=(6, 0))
        self.map = tk.Canvas(plots, bg=PANEL, highlightthickness=0, width=390, height=160)
        self.map.grid(row=3, column=1, sticky="nsew", pady=(6, 0))
        self.chart = tk.Canvas(plots, bg=PANEL, highlightthickness=0, height=160)
        self.chart.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        self.layers = tuple(CanvasLayer(c) for c in (self.attitude,self.map,self.chart))
        for canvas in (self.attitude, self.map, self.chart): canvas.bind("<Configure>", self.schedule_redraw)
        from .scroll_panel import ScrollPanel
        self.flight_controls = ScrollPanel(flight, width=300); self.flight_controls.grid(row=0, column=1, sticky="nsew")
        controls = self.flight_controls.body
        self.embed_viewer=tk.BooleanVar(root,value=False)
        self.viewer_dock=None
        from importlib.util import find_spec
        viewer_state='normal' if find_spec('skyfall.viewer_dock') else 'disabled'
        ttk.Checkbutton(controls,text='Embed Unreal in Flight',variable=self.embed_viewer,state=viewer_state).pack(anchor='w')
        ttk.Button(controls,text='Show embedded 3D',command=self.show_viewer,state=viewer_state).pack(fill='x',pady=(0,8))
        ttk.Label(controls, text="AIRCRAFT", style="Section.TLabel").pack(anchor="w", pady=(0, 10))
        self.aircraft_combo = ttk.Combobox(controls, textvariable=self.aircraft_choice,
            values=[CONFIGURED_AIRCRAFT, *AIRCRAFT_LABELS], state="readonly", width=30)
        self.aircraft_combo.pack(fill="x", pady=(0, 8))
        self.aircraft_combo.bind("<<ComboboxSelected>>", self.select_aircraft)
        ttk.Button(controls, text="Aircraft setup", command=lambda: self.show_page("aircraft")).pack(fill="x", pady=4)
        self.mode_combo = ttk.Combobox(controls, textvariable=self.flight_mode, values=list(MODES.values()), state="readonly", width=30)
        self.mode_combo.pack(fill="x", pady=(0, 8)); self.mode_combo.bind("<<ComboboxSelected>>", self.choose_mode)
        self.connect_button = ttk.Button(controls, text="Connect SITL", command=self.connect)
        self.connect_button.pack(fill="x", pady=4)
        self.buttons.append(self.connect_button)
        self.start_button = ttk.Button(controls, text="Start flight", style="Accent.TButton", command=self.start)
        self.start_button.pack(fill="x", pady=4); self.buttons.append(self.start_button)
        self.stop_button = ttk.Button(controls, text="Stop session", command=self.request_stop)
        self.stop_button.pack(fill="x", pady=4)
        ttk.Label(controls, textvariable=self.gcs_status, style="Muted.TLabel", wraplength=265).pack(anchor="w", pady=3)
        ttk.Label(controls, textvariable=self.world_status, style="Muted.TLabel", wraplength=265).pack(anchor="w", pady=3)
        row = ttk.Frame(controls); row.pack(fill="x", pady=4)
        self.native_buttons = [self.connect_button]
        for label, action in (("Check setup", self.check), ("Engine smoke", self.smoke)):
            button = ttk.Button(row, text=label, command=action); button.pack(side="left", expand=True, fill="x", padx=2); self.buttons.append(button); self.native_buttons.append(button)
        flight_actions = (("Mission setup", lambda: self.show_page("scenario")),) if hosted else (
            ("Open native setup", self.open_native), ("Open scenario…", self.open_scenario))
        for label, action in flight_actions:
            button = ttk.Button(controls, text=label, command=action); button.pack(fill="x", pady=4); self.buttons.append(button)
        ttk.Separator(controls).pack(fill="x", pady=15)
        pilot_host = ttk.Frame(controls); pilot_host.pack(fill="both", expand=True)
        self.pilot_host = pilot_host
        self.pilot_scroll = tk.Canvas(pilot_host, bg=BG, highlightthickness=0, width=270, height=180)
        scrollbar = ttk.Scrollbar(pilot_host, orient="vertical", command=self.pilot_scroll.yview)
        self.pilot_scroll.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y"); self.pilot_scroll.pack(fill="both", expand=True)
        controls = ttk.Frame(self.pilot_scroll, padding=(0, 0, 6, 0))
        pilot_slot = self.pilot_scroll.create_window(0, 0, window=controls, anchor="nw")
        self.pilot_scroll.bind("<Configure>", lambda e: self.pilot_scroll.itemconfigure(pilot_slot, width=e.width))
        controls.bind("<Configure>", lambda _: self.pilot_scroll.configure(scrollregion=self.pilot_scroll.bbox("all")))
        ttk.Label(controls, text="VIRTUAL PILOT", style="Section.TLabel").pack(anchor="w")
        ttk.Label(controls, textvariable=self.control_status, style="Muted.TLabel", wraplength=255).pack(anchor="w", pady=6)
        self.control_pad = tk.Canvas(controls, width=250, height=72, bg=INSET, highlightthickness=1, highlightbackground=LINE, takefocus=True)
        self.control_pad.pack(fill="x", pady=6)
        self.control_pad.create_text(125, 35, text="↑ ↓  Pitch     ← →  Roll\nQ / E  Rudder     Esc  Release", fill=MUTED, font=(FONT, 10))
        self.control_pad.bind("<FocusOut>", lambda _: self.release_controls())
        ttk.Button(controls, text="Take keyboard control", command=self.take_controls).pack(fill="x", pady=3)
        ttk.Label(controls, text="Throttle · Page Up / Page Down", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        ttk.Scale(controls, from_=0, to=1, variable=self.throttle).pack(fill="x", pady=4)
        ttk.Button(controls, text="Return to AUTO / land", command=lambda: self.pilot_command("land")).pack(fill="x", pady=4)
        self.maneuver_name = tk.StringVar(root, value=next(iter(MANEUVERS.values())))
        ttk.Combobox(controls, values=list(MANEUVERS.values()), textvariable=self.maneuver_name, state="readonly").pack(fill="x", pady=(8, 4))
        row = ttk.Frame(controls); row.pack(fill="x")
        ttk.Button(row, text="Queue maneuver", command=self.queue_maneuver).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(row, text="Finale", command=lambda: self.pilot_command("finale")).pack(side="left", padx=2)
        ttk.Button(controls, text="Repeat acro sequence", command=lambda: self.pilot_command("restart_sequence")).pack(fill="x", pady=4)
        aircraft = self.pages["aircraft"]
        from .aircraft_project_ui import ProjectPanel
        self.aircraft_project = ProjectPanel(aircraft, self)
        self.aircraft_project.pack(fill="x", pady=(0, 12))
        ttk.Label(aircraft, text="Select an aircraft on Flight, then configure it here.",
                  style="Muted.TLabel").pack(anchor="w", pady=(0, 12))
        self.native_aircraft = ttk.Frame(aircraft)
        ttk.Label(self.native_aircraft, text="Configured aircraft", style="Section.TLabel").pack(anchor="w")
        ttk.Label(self.native_aircraft, text="Receive a HELIX design in Engineering, then review and apply its supported flight inputs in Mission setup.",
                  wraplength=720).pack(anchor="w", pady=12)
        for label, action in (("Open HELIX engineering", self.open_engineering),
                              ("Open aircraft and engineering inputs", lambda: self.show_page("scenario")),
                              ("Load configured native flight", self.open_native)):
            button = ttk.Button(self.native_aircraft, text=label, command=action)
            button.pack(anchor="w", pady=4)
            self.buttons.append(button)
        self.reference_aircraft = ttk.Frame(aircraft)
        self.reference_setup = ReferenceFlightSetup(self.reference_aircraft)
        self.reference_setup.pack(fill="x")
        from .live_session_ui import LivePanel
        self.live_reference = LivePanel(self.pilot_host.master, self)
        button = ttk.Button(self.reference_aircraft, text="Load flight request…", command=self.load_reference_request)
        button.pack(anchor="w", pady=8)
        self.buttons.append(button)
        ttk.Button(self.reference_aircraft, text="Return to Flight", command=lambda: self.show_page("flight")).pack(anchor="w")
        self.native_aircraft.pack(fill="both", expand=True)
        cockpit = self.pages["cockpit"]
        toolbar = ttk.Frame(cockpit)
        toolbar.pack(fill="x", pady=(0, 10))
        ttk.Button(toolbar, text="Open navigation profile…", command=self.live_navigation.open).pack(side="left")
        ttk.Label(toolbar, text="Choose a profile whose origin matches the flight.", style="Muted.TLabel").pack(side="left", padx=12)
        self.live_navigation.host = ttk.Frame(cockpit)
        self.live_navigation.host.pack(fill="both", expand=True)
        config = self.pages["scenario"]
        actions = ttk.Frame(config); actions.pack(fill="x", pady=(0, 10))
        for label, action in (("Open scenario…", self.open_scenario), ("Save scenario…", self.save_scenario),
                              ("Prepare model", self.prepare), ("Physics checks", self.physics_checks)):
            if hosted and action == self.open_scenario:
                continue
            button = ttk.Button(actions, text=label, command=action); button.pack(side="left", padx=(0, 8)); self.buttons.append(button)
        self.configuration = ScenarioEditor(config, default_scenario(), on_change=self.refresh_summary,
                                            is_busy=lambda: self.task_active)
        self.configuration.pack(fill="both", expand=True)
        self.editor = self.configuration.editor
        logs = self.pages["review"]
        actions = ttk.Frame(logs); actions.pack(fill="x", pady=(0, 10))
        for label, action, attribute in (("Replay recording…", self.replay, "replay_button"),
                                         ("Replay in Unreal…", self.replay_unreal, "world_replay_button"),
                ("Inspect saved run…", self.inspect_saved_run, "inspect_button"),
                ("Assess flight limits…", self.assess_saved_run, "assess_button"),
                ("Review last run", self.review_last, "last_button")):
            button = ttk.Button(actions, text=label, command=action); button.pack(side="left", padx=(0, 8))
            setattr(self, attribute, button); self.buttons.append(button)
        reference_actions = ttk.Frame(logs)
        reference_actions.pack(fill="x", pady=(0, 8))
        for label, callback in (("Review reference flight…", self.replay_reference),
                                ("Import reference recording…", self.cayley.import_recording),
                                ("Open browser simulator", self.cayley.open)):
            button = ttk.Button(reference_actions, text=label, command=callback)
            button.pack(side="left", padx=(0, 8))
            self.buttons.append(button)
        ttk.Label(logs, text="Session events, recorded observations and assessment results. Consistency and flight limits are separate checks.", style="Muted.TLabel").pack(anchor="w", pady=(0, 10))
        correlation_actions = ttk.Frame(logs); correlation_actions.pack(fill='x', pady=(0,8))
        for label, callback in (('Save comparison profile…', self.save_correlation_profile),
                                ('Compare reference CSV…', self.correlate_saved_run),
                                ('Performance scorecard…', self.score_saved_run),
                                ('Recording cockpit…', self.navigation_saved_run)):
            button=ttk.Button(correlation_actions,text=label,command=callback)
            button.pack(side='left',padx=(0,8));self.buttons.append(button)
        retained_actions = ttk.Frame(logs)
        retained_actions.pack(fill="x", pady=(0, 8))
        fault_review = ttk.Button(retained_actions, text="Review fault evidence…",
                                  command=self.review_saved_faults)
        fault_review.pack(side="left", padx=(0, 8))
        self.buttons.append(fault_review)
        self.log = text_area(logs, font=("Consolas", 10), state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True)
        ttk.Label(main, textvariable=self.footer, style="Muted.TLabel", wraplength=1100, padding=(0, 12, 0, 0)).pack(anchor="w", fill="x")
        root.bind("<KeyPress>", self.key_down, add="+")
        root.bind("<KeyRelease>", self.key_up, add="+")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.tick_after = root.after(100, self.tick)
        from .airframe_view import AirframeView
        self.airframe = AirframeView(self.pages["airframe"], self)
        self.airframe.pack(fill="both", expand=True)
        from .input_status import InputStatus
        self.input_status = InputStatus(self.pages["sources"], self)
        self.input_status.pack(fill="both", expand=True)
        if not hosted:
            from .valinor_ui import add_exchange
            add_exchange(self)
        self.show_page("airframe" if hosted else "flight")
        self.draw(None)

    def flight_workspace(self, *, start_viewer=True):
        from .flight_workspace import FlightWorkspace
        if self.workspace is None:
            self.workspace = FlightWorkspace(self, self.shell, start_viewer=start_viewer)
            self.embed_viewer.set(True)
        return self.workspace

    def show_page(self, page):
        if page not in self.pages: raise ValueError("Unknown SKYFALL workspace")
        if self.current_page: self.pages[self.current_page].pack_forget()
        if page != "flight": self.release_controls()
        self.current_page = page
        self.pages[page].pack(fill="both", expand=True)
        for key, button in self.nav_buttons.items():
            button.configure(style="Selected.Nav.TButton" if key == page else "Nav.TButton")
        title, description = {
            "sources": ("Input status", "Check the configured native aircraft against the latest shared design."),
            "airframe": ("Airframe & Geometry", "Inspect the shared HELIX design and review inputs before flight."),
            "flight": ("Flight", "Run the selected aircraft and observe its recorded state."),
            "aircraft": ("Aircraft", "Configure a HELIX design or a reference aircraft for its next flight."),
            "cockpit": ("Cockpit", "Flight instruments and radio navigation from the active telemetry source."),
            "scenario": ("Mission setup", "Configure the aircraft, route, launch and steady wind."),
            "engineering": ("Engineering", "HELIX handoffs, captured studies and retained simulation results."),
            "review": ("Run review", "Inspect recorded evidence and assess a flight against declared limits."),
        }[page]
        self.page_title.set(title); self.page_description.set(description)
        if page == "engineering" and self.engineering is None:
            from .engineering_ui import EngineeringWindow
            self.engineering = EngineeringWindow(self.pages[page], embedded=True)
            self.engineering.root.pack(fill="both", expand=True)
            self.engineering_windows = [self.engineering]
        if page == "sources":
            self.input_status.refresh()
        if page == "airframe":
            self.airframe.show_binding()
        if page == "flight": self.schedule_redraw()

    def refresh_summary(self):
        if not hasattr(self, "configuration"): return
        self.current_name.set(self.configuration.vars["name"].get() if self.aircraft_choice.get() == CONFIGURED_AIRCRAFT else self.aircraft_choice.get())
        self.flight_mode.set(self.configuration.vars["mode"].get())

    def select_aircraft(self, *_):
        if self.task_active:
            return
        label = self.aircraft_choice.get()
        if label != CONFIGURED_AIRCRAFT:
            self.reference_setup.set_aircraft(AIRCRAFT_LABELS[label])
        self.sync_aircraft_controls()
        self.refresh_summary()

    def sync_aircraft_controls(self):
        reference = self.aircraft_choice.get() != CONFIGURED_AIRCRAFT
        self.aircraft_combo.configure(state="disabled" if self.task_active else "readonly")
        self.mode_combo.configure(state="disabled" if self.task_active or reference else "readonly")
        for button in self.native_buttons:
            button.configure(state="disabled" if self.task_active or reference else "normal")
        if reference:
            self.pilot_host.pack_forget()
            self.live_reference.pack(fill="x", pady=6)
        else:
            self.live_reference.pack_forget()
            self.pilot_host.pack(fill="both", expand=True)
        self.native_aircraft.pack_forget()
        self.reference_aircraft.pack_forget()
        panel = self.reference_aircraft if reference else self.native_aircraft
        panel.pack(fill="both", expand=True)

    def load_reference_request(self):
        if self.task_active:
            return
        from .cayley_headless import load_request
        path = filedialog.askopenfilename(parent=self.root, title="Open aircraft flight request",
                                          filetypes=[("Flight request", "*.json")])
        if not path:
            return
        try:
            request = load_request(path)
            label = next(label for label, key in AIRCRAFT_LABELS.items() if key == request["aircraft"])
            self.aircraft_choice.set(label)
            self.reference_setup.set_request(request)
            self.sync_aircraft_controls()
            self.refresh_summary()
        except (OSError, ValueError) as exc:
            messagebox.showerror("Flight request", str(exc), parent=self.root)

    def replay_reference(self):
        if self.task_active:
            return
        from .cayley_bridge import load
        from .reference_flight_ui import play_reference
        path = filedialog.askopenfilename(parent=self.root, title="Review reference flight",
                                          filetypes=[("Reference recording", "*.json")])
        if not path:
            return
        def work():
            _, document, _ = load(path)
            self.events.put(("log", f"Reference aircraft {document['origin']['aircraft']} · origin {document['origin']}"))
            play_reference(document, callback=self.receive, stop_event=self.stop)
            return f"Reference playback finished: {path}"
        self.task(work, pose_source="cayley-reference")
        self.show_page("flight")

    def choose_mode(self, *_):
        self.configuration.vars["mode"].set(self.flight_mode.get())
        if self.flight_mode.get() in (MODES["demo"], MODES["acro"]):
            try:
                if float(self.configuration.vars["duration"].get()) < 900:
                    self.configuration.vars["duration"].set("900")
            except ValueError: pass  # The form validator reports invalid edits on Start.

    def open_native(self):
        try:
            root = Path(__file__).resolve().parents[2]
            if not (root / ".runtime/native.json").is_file():
                root = Path.cwd() if (Path.cwd() / ".runtime/native.json").is_file() else root
            from .native import owned
            pointer = json.loads(owned(root, root / ".runtime/native.json").read_text())
            self.load_scenario(owned(root, pointer["scenario"]))
        except (ValueError, OSError, KeyError) as exc:
            messagebox.showerror("Native setup", str(exc) + "\nUse Open scenario to select your configured scenario.json.", parent=self.root)

    def review_last(self):
        if not self.last_run:
            self.log_event("No run has been captured in this session. Choose Inspect saved run to open an earlier run.")
            return
        run = self.last_run
        def inspect():
            result = inspect_run(run, stop_event=self.stop)
            self.events.put(("log", json.dumps(result, indent=2)))
            if any(issue["code"] == "cancelled" for issue in result.get("issues", [])):
                return "Inspection cancelled; saved evidence was not fully checked."
            if not result["consistent"]: raise ValueError("Saved evidence has consistency issues; see details")
            return "Saved files are consistent. Review flight limits separately."
        self.task(inspect, run_dir=run)

    def take_controls(self):
        if not self.task_active or self.session_mode not in {"manual-assist", "manual-raw"}:
            self.footer.set("Start a manual flight first. AUTO handles launch and climb before manual control.")
            return
        self.control_pad.focus_set()
        self.control_active = True
        self.control_status.set("Keyboard control requested · Esc releases")

    def release_controls(self):
        if hasattr(self, 'live_reference'): self.live_reference.release()
        self.control_active = False
        self.pressed_keys.clear()
        self.pilot.release()
        self.control_status.set("Keyboard control released")

    def key_down(self, event):
        if self.root.focus_get() is not self.control_pad or not self.control_active: return
        if event.keysym == "Escape": self.release_controls(); return "break"
        if event.keysym in {"Prior", "Next"}:
            self.throttle.set(max(0., min(1., self.throttle.get() + (.05 if event.keysym == "Prior" else -.05))))
        self.pressed_keys.add(event.keysym.lower())
        return "break"

    def key_up(self, event): self.pressed_keys.discard(event.keysym.lower())

    def pilot_command(self, command, value=None):
        if not self.task_active or self.session_mode not in {"manual-assist", "manual-raw", "acro", "demo", "show"}:
            self.footer.set("Pilot commands apply to an active manual, airshow or demo session.")
            return
        try: self.pilot.send(command, value)
        except ValueError as exc: self.log_event(str(exc))

    def queue_maneuver(self):
        key = next(key for key, label in MANEUVERS.items() if label == self.maneuver_name.get())
        self.pilot_command("maneuver", key)

    def scenario(self):
        return self.configuration.get()

    def log_event(self, text, *, latest=None):
        message = str(text)
        # Follow new output only when the reader is already at the end.
        follow_tail = self.log.yview()[1] == 1.0
        self.log.configure(state="normal")
        try:
            self.log.insert("end", message + "\n")
            # The terminal newline is not a visible message.
            last_line = int(self.log.index("end-1c").split(".", 1)[0])
            overflow = last_line - 1 - 2000
            if overflow > 0:
                self.log.delete("1.0", f"{overflow + 1}.0")
            if follow_tail:
                self.log.see("end")
        finally:
            self.log.configure(state="disabled")
        self.footer.set((message if latest is None else latest).split("\n", 1)[0][:150])

    def task(self, function, run_dir=None, *, pose_source="none"):
        if self.task_active or (self.thread and self.thread.is_alive()): return
        self.pose_source = pose_source
        source_labels = {
            "cayley-reference": "Cayley · computed reference playback · TAS · actuator positions unavailable",
            "native-session-requested": "JSBSim · native session · estimated / unvalidated",
            "engine-smoke": "Engine integration check",
            "rotary-session": "Rotary wing · rigid-body screening · estimated / unvalidated",
            "fixed-trim": "JSBSim · trim flight · estimated / unvalidated",
            "freeflight": "Freeflight · direct JSBSim controls · estimated / unvalidated",
            "recording-replay": "Saved recording playback",
        }
        self.flight_source.set(source_labels.get(pose_source, "Run review"))
        self.live_navigation.feed.begin(pose_source)
        self.release_controls()
        self.pilot = PilotCommands()
        self.stop = threading.Event()
        self.user_stop_requested = False
        self.task_active = True
        self.session_mode = None
        self.last_run = run_dir
        self.track.clear(); self.samples.clear()
        with self.pose_lock: self.pending_poses.clear()
        self.display_pose = None
        self.last_pose_wall = 0
        self.draw(None)
        self.status.set("STARTING")
        playing = pose_source == "recording-replay"
        if pose_source == "freeflight":
            self.mav_status.set("FREEFLIGHT  /  NO AUTOPILOT")
            self.director_text.set("Direct pilot controls. Flight and stick inputs are recorded.")
        elif playing:
            self.mav_status.set("AUTOPILOT  /  REPLAY  /  NO LIVE LINK")
            self.director_text.set("Playing recorded poses. Open Run review for the original session events.")
        else:
            self.mav_status.set("AUTOPILOT  /  WAITING FOR OBSERVED STATE")
            self.director_text.set("Session starting. Events and results are recorded in Run review.")
        self.last_heartbeat_wall = 0
        self.gcs_status.set("Mission Planner · idle")
        self.world_status.set("Environment · replay" if playing else "Environment · starting")
        self.aircraft_combo.configure(state="disabled")
        self.mode_combo.configure(state="disabled")
        for b in self.buttons: b.configure(state="disabled")
        def work():
            try:
                result = function()
                self.events.put(("done",str(result or "Completed")))
            except Exception as exc: self.events.put(("error",str(exc)))
        self.thread = threading.Thread(target=work,daemon=True); self.thread.start()

    def receive(self, pose):
        self.live_navigation.feed.publish(pose)
        with self.pose_lock: self.pending_poses.append(pose)

    def request_stop(self):
        if hasattr(self, 'live_reference'): self.live_reference.release()
        self.release_controls()
        if self.thread and self.thread.is_alive():
            self.user_stop_requested = True
            self.stop.set()
            self.status.set("STOPPING")

    def schedule_redraw(self, event=None):
        if self.redraw_after is None:
            self.redraw_after = self.root.after_idle(self.redraw)

    def redraw(self):
        self.redraw_after = None
        self.draw(self.display_pose)

    def open_scenario(self):
        path = filedialog.askopenfilename(filetypes=[("SKYFALL scenario","*.json")])
        if not path: return
        try:
            self.load_scenario(path)
        except Exception as exc: messagebox.showerror("Invalid scenario",str(exc))

    def load_scenario(self, path):
        if self.task_active:
            return
        if self.aircraft_project.valinor is not None:
            raise ValueError("Open a separate SKYFALL window to replace the connected aircraft.")
        if not self.aircraft_project.can_replace(): return
        scenario = load_scenario(path)
        self.configuration.set(scenario)
        self.aircraft_project.detach()
        if getattr(self.aircraft_project, 'local_link', False):
            self.airframe_link.clear()
            self.aircraft_project.local_link = False
        self.scenario_path = Path(path)
        self.aircraft_choice.set(CONFIGURED_AIRCRAFT)
        self.sync_aircraft_controls()
        self.refresh_summary()
        self.log_event(f"Opened {path}")

    def save_scenario(self):
        try: scenario = self.scenario()
        except Exception as exc: messagebox.showerror("Invalid scenario",str(exc)); return
        path = filedialog.asksaveasfilename(defaultextension=".json",filetypes=[("SKYFALL scenario","*.json")])
        if path:
            try: Path(path).write_text(json.dumps(scenario,indent=2)); self.log_event(f"Saved {path}")
            except OSError as exc: messagebox.showerror("Save failed",str(exc))

    def check(self):
        try:
            runtime = self.configuration.for_launch(self.scenario())
            self.log_event(json.dumps(doctor(local_sitl_scenario(runtime, allow_missing=True)),indent=2))
            self.show_page("review")
        except Exception as exc: messagebox.showerror("Setup",str(exc))

    def prepare(self):
        try:
            self.last_run = prepare(self.scenario(),run_path()); self.log_event(f"Prepared {self.last_run}")
        except Exception as exc: messagebox.showerror("Preparation failed",str(exc))

    def physics_checks(self):
        try:
            scenario = self.scenario()
            from .physics_cases import run_cases
            output = run_path()
            def work():
                result = run_cases(scenario, output)
                if result["status"] != "passed":
                    raise RuntimeError(f"Physics checks {result['status']}; retained report: {output}")
                return f"Physics checks passed; aircraft accuracy remains unvalidated. Results: {output}"
            self.task(work, output)
            self.show_page("review")
        except Exception as exc: messagebox.showerror("Physics checks", str(exc))

    def show_viewer(self):
        if self.viewer_dock is not None:
            self.show_page('flight')
            self.viewer_dock.grid(row=0,column=0,sticky='nsew',padx=(0,14))
            self.viewer_dock.tkraise()

    def get_viewer_host(self):
        if not self.embed_viewer.get():return None
        if self.viewer_dock is None:
            from .viewer_dock import ViewerDock
            self.viewer_dock=ViewerDock(self.pages['flight'])
        self.show_viewer()
        return self.viewer_dock.attach

    def launch(self, smoke, *, connect_only=False):
        if self.task_active:
            return
        try:
            scenario = self.scenario()
            project_binding = self.aircraft_project.flight_binding(scenario)
            if project_binding is not None:
                scenario['aircraft_project_binding'] = project_binding
            if connect_only:
                scenario = connect_scenario(self.configuration.for_launch(scenario))
            elif not smoke:
                scenario = local_sitl_scenario(self.configuration.for_launch(scenario))
        except Exception as exc: messagebox.showerror("Invalid scenario",str(exc)); return
        run = run_path()
        use_link = (not smoke and not connect_only and self.airframe_link.document is not None
                    and self.airframe.use_visual.get() and bool(scenario.get("viewer_command")))
        visual = self.airframe_link.asset
        if use_link and visual is None:
            self.show_page("airframe")
            self.footer.set("Wait for the HELIX mesh or deselect it to use the configured visual.")
            return
        if use_link:
            from .input_status import stale_binding
            design = (self.aircraft_project.document or {}).get('design')
            if stale_binding(scenario, self.airframe_link.document, design):
                self.show_page("sources")
                self.footer.set("The linked visual and flight model differ. Review the revision or deselect the HELIX mesh.")
                return
        on_viewer = None if smoke else self.get_viewer_host()

        def execute():
            from .airframe_visual import attach_visual
            prepared = attach_visual(scenario, visual, run.parent / "airframes") if use_link else scenario
            return run_session(
                prepared, run, smoke=smoke, fly_mission=not (smoke or connect_only),
                connect_only=connect_only, on_viewer=on_viewer, stop_event=self.stop,
                on_pose=self.receive, emit=lambda msg: self.events.put(("log", msg)),
                pilot_commands=self.pilot,
                on_director_event=lambda kind, data: self.events.put(("director", (kind, data))),
                on_observation=lambda kind, fields: self.events.put(("observation", (kind, fields)))
                    if kind in {"HEARTBEAT", "MISSION_CURRENT"} else None)

        self.task(execute, run_dir=run, pose_source="engine-smoke" if smoke else "native-session-requested")
        self.session_mode = "connect" if connect_only else "smoke" if smoke else scenario.get("flight_mode", "mission")

    def connect(self): self.launch(False, connect_only=True)
    def smoke(self): self.launch(True)
    def start(self):
        if self.task_active:
            return
        if self.aircraft_choice.get() == CONFIGURED_AIRCRAFT:
            self.launch(False)
            return
        from .reference_flight_ui import run_reference
        try:
            request = self.reference_setup.get()
        except ValueError as exc:
            messagebox.showerror("Aircraft setup", str(exc), parent=self.root)
            self.show_page("aircraft")
            return
        output = run_path()
        output = output.with_name("reference-" + output.name)
        self.task(lambda: run_reference(request, output, callback=self.receive,
                  stop_event=self.stop, emit=lambda message: self.events.put(("log", message))),
                  pose_source="cayley-reference")
        self.director_text.set("Computing reference flight. Playback starts when the recording is ready.")

    def replay(self):
        path = filedialog.askopenfilename(title="Open poses.jsonl",filetypes=[("SKYFALL recording","*.jsonl")])
        if path:
            self.task(lambda: replay(path,callback=self.receive,stop_event=self.stop), pose_source="recording-replay")
            self.show_page("flight")

    def replay_unreal(self):
        if self.task_active: return
        path = filedialog.askopenfilename(title="Open saved poses.jsonl for Unreal replay", filetypes=[("SKYFALL recording", "*.jsonl")])
        if not path: return
        try:
            runtime = self.scenario()
            if self.configuration.session_runtime:
                runtime = local_sitl_scenario(runtime, allow_missing=True)
        except Exception as exc: messagebox.showerror('Unreal replay', str(exc)); return
        from .world_replay import replay_in_viewer
        output = run_path()
        output = output.with_name('replay-' + output.name)
        on_viewer=self.get_viewer_host()
        self.task(lambda: replay_in_viewer(path, runtime, output, callback=self.receive, stop_event=self.stop,
                  **({'on_viewer':on_viewer} if on_viewer else {}),
                  emit=lambda text: self.events.put(('log', text)),
                  on_world=lambda data: self.events.put(('director', ('viewer.world', data)))), pose_source='recording-replay')
        self.show_page('flight')

    def inspect_saved_run(self):
        if self.task_active:
            self.log_event("Finish or stop the current task before inspecting a saved run.")
            return
        path = filedialog.askdirectory(parent=self.root, title="Inspect saved SKYFALL run (read-only)")
        if not path:
            return
        if self.task_active:
            self.log_event("Saved-run inspection was not started because another task became active.")
            return

        def inspect():
            result = inspect_run(path, stop_event=self.stop)
            self.events.put(("log", json.dumps(result, indent=2)))
            if any(issue["code"] == "cancelled" for issue in result["issues"]):
                return "Inspection cancelled; saved evidence was not fully checked."
            if not result["consistent"]:
                raise ValueError("Evidence inconsistent or incomplete; see inspection issues above")
            return "Saved files are consistent; this is not aircraft-model validation."

        self.task(inspect)

    def save_correlation_profile(self):
        from .correlation import default_profile
        path=filedialog.asksaveasfilename(title='Save editable reference-comparison profile',
                    defaultextension='.json',filetypes=[('Comparison profile','*.json')])
        if path:
            try:
                Path(path).write_text(json.dumps(default_profile(),indent=2)+'\n',encoding='utf-8')
                self.log_event('Edit reference source, column mappings, clock offset and error budgets in '+path)
            except OSError as exc:messagebox.showerror('Comparison profile',str(exc))

    def correlate_saved_run(self):
        path=filedialog.askdirectory(title='Choose a stopped SKYFALL run')
        if not path:return
        reference=filedialog.askopenfilename(title='Choose reference measurements',filetypes=[('CSV trace','*.csv')])
        if not reference:return
        profile=filedialog.askopenfilename(title='Choose declared comparison profile',filetypes=[('Comparison profile','*.json')])
        if not profile:return
        try:
            from .correlation import compare_run,validate_profile
            limits=validate_profile(json.loads(Path(profile).read_text(encoding='utf-8-sig')))
            output=run_path()
            def work():
                result=compare_run(path,reference,limits,output)
                self.events.put(('log',json.dumps(result,indent=2,allow_nan=False)))
                if result['status']!='passed':raise RuntimeError(f"Reference comparison {result['status']}. Results: {output}")
                return f'Reference comparison passed declared budgets; aircraft accuracy remains unvalidated. Results: {output}'
            self.task(work)
        except (ValueError,OSError) as exc:messagebox.showerror('Reference comparison',str(exc))

    def navigation_saved_run(self):
        from .radio_navigation_ui import open_cockpit
        open_cockpit(self)

    def score_saved_run(self):
        from .performance_scorecard_ui import open_scorecard
        open_scorecard(self)

    def review_saved_faults(self):
        from .fault_replay_ui import open_fault_review
        open_fault_review(self)

    def assess_saved_run(self):
        path = filedialog.askdirectory(title="Assess a stopped native SKYFALL flight")
        if not path: return
        profile_path = filedialog.askopenfilename(title="Choose flight assessment limits (*.json)",
            filetypes=[("Flight assessment profile", "*.json")])
        if not profile_path: return
        try:
            profile = load_profile(profile_path)
        except (ValueError, OSError) as exc:
            messagebox.showerror("Invalid flight profile", str(exc))
            return
        def assess():
            result = assess_run(path, profile, stop_event=self.stop)
            self.events.put(("log", json.dumps(result, indent=2, allow_nan=False)))
            if any(issue["code"] == "cancelled" for issue in result["issues"]):
                return "Flight assessment cancelled."
            if not result["passed"]:
                raise ValueError(f"Flight assessment {result['status']}; see checks above")
            return "Recorded flight meets the selected limits; aircraft model remains unvalidated."
        self.task(assess)

    def report_geometry_error(self, error):
        bridge = getattr(self, '_skyfall_design_bridge', None)
        if bridge is not None:
            # Report invalid geometry to the host so Resume will request a fresh pair.
            bridge.state.update(geometry=None, phase='blocked', error=error)

    def tick(self):
        self.stats.tick(self.events.qsize())
        self.airframe_link.poll()
        if self.control_active and self.task_active and self.root.focus_get() is self.control_pad:
            keys = self.pressed_keys
            self.pilot.controls(.65 * (("right" in keys) - ("left" in keys)),
                .5 * (("up" in keys) - ("down" in keys)), .35 * (("e" in keys) - ("q" in keys)), self.throttle.get())
        # Retain every pose in the visible history; coalesce only canvas drawing.
        # Engine smoke can finish before a single 100 ms UI refresh.
        with self.pose_lock:
            poses = list(self.pending_poses)
            self.pending_poses.clear()
        if poses:
            self.last_pose_wall = time.monotonic()
            self.display_pose = poses[-1]
            self.track.extend((p.east, p.north) for p in poses)
            self.samples.extend((p.t, -p.down, p.airspeed) for p in poses)
            self.track = self.track[-HISTORY_LIMIT:]
            self.samples = self.samples[-HISTORY_LIMIT:]
        # Deliver FIFO events in bounded slices so input can run during a burst.
        deadline = time.monotonic() + 0.008
        logs = []
        for index in range(64):
            if index and time.monotonic() >= deadline:
                break
            try: kind,text = self.events.get_nowait()
            except queue.Empty: break
            if kind == "director":
                name, data = text
                if name == "pilot.phase": self.director_text.set(data["text"])
                elif name == "sitl.ready":
                    self.director_text.set("Local SITL connected. ArduPlane heartbeat and JSBSim telemetry received.")
                elif name == 'viewer.world':
                    self.world_status.set(f"Environment · {data['state']} · {data['progress']:.0f}% of view")
                elif name == "gcs.transport":
                    labels = {"tcp-established": "TCP connected", "unconfirmed": "TCP unconfirmed",
                              "waiting": "waiting for TCP", "disconnected": "TCP disconnected",
                              "process-exited": "process exited", "observation-unavailable": "TCP status unavailable"}
                    self.gcs_status.set("Mission Planner · " + labels[data["state"]])
                continue
            if kind == "observation":
                message, fields = text
                if message == "HEARTBEAT":
                    from pymavlink import mavutil
                    name = mavutil.mode_mapping_apm.get(fields.get("custom_mode"), "UNKNOWN")
                    self.last_heartbeat_wall = time.monotonic()
                    self.last_mav_text = f"ARDUPLANE  /  {name}  ·  {'ARMED' if fields.get('base_mode', 0) & 128 else 'DISARMED'}"
                continue
            logs.append(str(text))
            if kind in ("done","error"):
                self.log_event("\n".join(logs), latest=logs[-1])
                logs.clear()
                self.task_active = False
                if hasattr(self, 'live_reference'): self.live_reference.finish()
                self.gcs_status.set("Mission Planner · session ended")
                self.world_status.set("Environment · session ended")
                self.status.set("FAILED" if kind=="error" else "STOPPED" if self.user_stop_requested else "COMPLETE")
                self.director_text.set(("Session failed: " if kind == "error" else "Session finished: ") + str(text).split("\n")[0])
                self.release_controls()
                self.mode_combo.configure(state="readonly")
                for b in self.buttons: b.configure(state="normal")
                self.sync_aircraft_controls()
                if self.last_run:
                    report = self.last_run / "report.json"
                    try:
                        if report.exists():
                            self.log_event(report.read_text(encoding="utf-8"))
                    except (OSError, UnicodeError) as exc:
                        # Report display is optional; a missing permission or damaged
                        # file must not prevent the next UI tick from being scheduled.
                        self.log_event(f"Could not display saved report {report}: {exc}")
        if logs:
            self.log_event("\n".join(logs), latest=logs[-1])
        if poses:
            if self.task_active and not self.user_stop_requested:
                if self.pose_source == "cayley-reference":
                    self.status.set(self.live_reference.flight_status())
                else:
                    self.status.set("REPLAY" if self.pose_source == "recording-replay" else "LIVE")
            self.draw(self.display_pose)
        elif self.task_active and not self.user_stop_requested and self.last_pose_wall and time.monotonic()-self.last_pose_wall>1:
            self.status.set("REFERENCE PAUSED" if self.live_reference.owned and self.live_reference.paused else "TELEMETRY STALE")
        if self.pose_source == "freeflight" and self.task_active and not self.user_stop_requested:
            manual = getattr(self.workspace, "freeflight", None)
            if manual and manual.link:
                self.status.set("PAUSED" if manual.link.status()[0] else "FREEFLIGHT")
        if self.last_heartbeat_wall:
            age = time.monotonic() - self.last_heartbeat_wall
            suffix = f"heartbeat {age:.1f} s ago" if self.task_active and age < 3 else "last observation · no live confirmation"
            self.mav_status.set(self.last_mav_text + "  ·  " + suffix)
        self.live_navigation.tick(active=self.task_active, stopped=self.user_stop_requested,
            autopilot={"text": self.last_mav_text,
                       "heartbeat_age_s": time.monotonic()-self.last_heartbeat_wall if self.last_heartbeat_wall else None,
                       "confirmed_live": bool(self.task_active and self.last_heartbeat_wall and time.monotonic()-self.last_heartbeat_wall < 3)})
        self.tick_after = self.root.after(10 if not self.events.empty() else 100, self.tick)

    def draw(self,p):
        if p:
            self.metrics.set(f"SIM {p.t:7.1f} s    AIRSPEED {p.airspeed:6.1f} m/s    HEIGHT/HOME {-p.down:7.1f} m    {PHASES[p.phase]}")
        else:
            self.metrics.set(EMPTY_METRICS)
        for variable, value in zip(self.metric_values, (f"{p.t:.1f} s", f"{p.airspeed:.1f} m/s", f"{-p.down:.1f} m", ("REFERENCE" if self.pose_source == "cayley-reference" else PHASES[p.phase])) if p else ("—", "—", "—", "READY")):
            variable.set(value)
        if self.current_page != "flight" or (self.workspace and not self.workspace.advanced):
            self.stats.hidden_skips += 1
            return
        started = time.perf_counter()
        attitude, track, chart = self.layers
        w,h=max(100,self.attitude.winfo_width()),max(100,self.attitude.winfo_height())
        cx,cy=w/2,h/2
        attitude.put(1, "rectangle", 0,0,w,h,fill=SKY,outline="",tags="attitude-sky")
        if p:
            slope=math.tan(max(-1.2,min(1.2,p.roll)))
            offset=p.pitch*90
            attitude.put(2, "polygon", 0,cy+offset-cx*slope,w,cy+offset+cx*slope,w,h,0,h,fill=GROUND,outline="")
            attitude.put(3, "line", 0,cy+offset-cx*slope,w,cy+offset+cx*slope,fill=TEXT,width=2)
            attitude.put(4, "text", cx,h-24,text=f"ROLL {math.degrees(p.roll):+.1f}°   PITCH {math.degrees(p.pitch):+.1f}°",fill=TEXT,font=("Consolas",11))
        marker = (cx-50, cy, cx-15, cy, cx, cy+9, cx+15, cy, cx+50, cy)
        attitude.put(5, "line", *marker, tags="marker", fill=BG, width=7)
        attitude.put(6, "line", *marker, tags="marker", fill=TEXT, width=3)
        attitude.put(7, "text", 16,18,text="ATTITUDE / schematic",anchor="w",fill=MUTED)
        mw,mh=max(100,self.map.winfo_width()),max(100,self.map.winfo_height())
        for x in range(0,mw,50): track.put((8, x), "line", x,0,x,mh,fill=GRID)
        for y in range(0,mh,50): track.put((9, y), "line", 0,y,mw,y,fill=GRID)
        track.put(10, "text", 16,18,text="GROUND TRACK  /  NORTH ↑",anchor="w",fill=MUTED)
        if self.track:
            xy = envelope(self.track_data.update(self.track), mw, (0,1))
            extent=max(100,abs(xy).max())*1.2
            scale=min(mw,mh)*.42/extent
            coords = (xy * (scale, -scale) + (mw/2, mh/2)).ravel().tolist()
            if len(coords)>2: track.put(11, "line", *coords,fill=ACCENT,width=2,tags="ground-track")
            x,y=coords[-2:]; track.put(12, "oval", x-5,y-5,x+5,y+5,fill=TEXT,outline=BG,width=2)
            track.put(13, "text", mw-15,mh-15,text=f"±{extent:.0f} m",anchor="e",fill=MUTED)
        cw,ch=max(200,self.chart.winfo_width()),max(120,self.chart.winfo_height())
        chart.put(14, "text", 16,18,text="TIME HISTORY  /  HEIGHT/HOME (m) · AIRSPEED (m/s) — independent scales",anchor="w",fill=MUTED)
        if len(self.samples) >= 2:
            series = envelope(self.chart_data.update(self.samples), cw-100, (1,2))
            t0,t1 = series[0,0],series[-1,0]
            x = 55+(series[:,0]-t0)/max(.01,t1-t0)*(cw-100)
        for idx,color,label in [(1,ACCENT,"HOME"),(2,TEXT,"V")]:
            if len(self.samples)<2: continue
            values = series[:,idx]
            low, high = min(0,values.min()), max(1,values.max())
            y = ch-35-(values-low)/max(1,high-low)*(ch-80)
            points = series[:,:2].copy()
            points[:,0], points[:,1] = x, y
            points = points.ravel().tolist()
            chart.put((15, idx), "line", *points,fill=color,width=2,dash=(6, 4) if idx == 2 else (),tags="history-series")
            chart.put((16, idx), "line", cw-183,35+idx*20,cw-153,35+idx*20,fill=color,width=2,
                                   dash=(6, 4) if idx == 2 else ())
            chart.put((17, idx), "text", cw-20,35+idx*20,text=f"{label} [{low:.0f}, {high:.0f}]",anchor="e",fill=color)
        if self.samples:
            chart.put(18, "text", 55,ch-15,text=f"{self.samples[0][0]:.1f} s",fill=MUTED)
            chart.put(19, "text", cw-55,ch-15,text=f"{self.samples[-1][0]:.1f} s",fill=MUTED)

        for layer in self.layers:
            layer.finish()
        # The horizon can be introduced after the marker on a previously empty pane.
        self.attitude.tag_raise("marker")
        self.stats.draws.append((time.perf_counter()-started)*1000)

    def open_engineering(self):
        self.show_page("engineering")

    def close(self):
        if not getattr(self, '_project_close_accepted', False):
            if not self.aircraft_project.can_replace(): return
            self._project_close_accepted = True
        if hasattr(self, "live_navigation"): self.live_navigation.close()
        if hasattr(self, "cayley"): self.cayley.close()
        self.request_stop()
        for window in self.engineering_windows:
            if not window.closing: window.close()
        pending_workspace = self.workspace is not None and not self.workspace.close()
        if pending_workspace or (self.thread and self.thread.is_alive()) or any(not w.closed for w in self.engineering_windows):
            self.status.set("STOPPING")
            self.root.after(150,self.close)
        else:
            for token in (self.tick_after, self.redraw_after):
                if token is not None: self.root.after_cancel(token)
            self.root.destroy()


def main(scenario_path=None, workspace=None, page="flight"):
    # Validate before creating a window so setup failures propagate to the CLI.
    if scenario_path: load_scenario(scenario_path)
    if workspace:
        from .engineering_ui import open_workspace
        open_workspace(workspace)
    from importlib.util import find_spec
    if find_spec('skyfall.viewer_dock'):
        from .viewer_dock import prepare_process
        prepare_process()
    root=tk.Tk(); workbench=Workbench(root)
    if scenario_path: workbench.load_scenario(scenario_path)
    if workspace:
        workbench.open_engineering()
        workbench.engineering.load(workspace)
    else: workbench.show_page(page)
    desk = workbench.flight_workspace()
    desk.auto_samples = True
    if workspace or page != "flight" or scenario_path:
        desk.toggle_tools()
    else:
        desk.sample(automatic=True)
    root.mainloop()


if __name__=="__main__": main()
