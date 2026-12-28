"""Native aircraft definition editing within Mission setup."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .aircraft_definition import attach, capture, digest, load_definition, validate_definition
from .model import resolve


class AircraftEditor(ttk.Frame):
    def __init__(self, parent, get_scenario, set_scenario):
        super().__init__(parent, padding=12)
        self.get_scenario, self.set_scenario = get_scenario, set_scenario
        self.base_digest = None
        self.status = tk.StringVar(self)
        ttk.Label(self, text="Native aircraft definition", style="Section.TLabel").pack(anchor="w")
        ttk.Label(self, text="Mass and inertia about CG · structural locations aft/right/up · body tensor forward/right/down.\n"
                  "Import measured inputs or edit the captured demonstration model. Source labels do not establish flight accuracy.",
                  wraplength=850).pack(anchor="w", pady=8)
        row = ttk.Frame(self); row.pack(fill="x")
        for text, command in (("Capture current aircraft", self.capture), ("Import definition…", self.load),
                              ("Apply definition", self.apply), ("Export draft…", self.export)):
            ttk.Button(row, text=text, command=command).pack(side="left", padx=(0, 6))
        ttk.Label(self, textvariable=self.status, wraplength=850).pack(anchor="w", pady=8)
        host = ttk.Frame(self); host.pack(fill="both", expand=True)
        self.editor = tk.Text(host, wrap="none", undo=True, height=12)
        scroll = ttk.Scrollbar(host, orient="vertical", command=self.editor.yview)
        self.editor.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y"); self.editor.pack(fill="both", expand=True)

    def populate(self, scenario):
        definition = scenario.get("aircraft_definition")
        self.base_digest = digest(scenario)
        self.editor.delete("1.0", "end")
        if definition:
            self.editor.insert("1.0", json.dumps(definition, indent=2))
            self.status.set(f"{definition['name']} · revision {definition['revision']} · {digest(definition)[:12]} · aircraft accuracy unvalidated")
        else:
            self.status.set("Inherited demonstration model. Capture to create a REDPOINT-owned definition.")

    def draft(self):
        return validate_definition(json.loads(self.editor.get("1.0", "end")))

    def _error(self, action):
        try: action()
        except (ValueError, OSError, KeyError, TypeError) as exc:
            messagebox.showerror("Aircraft definition", str(exc), parent=self)

    def capture(self):
        def action():
            scenario = self.get_scenario()
            definition = capture(scenario)
            self.populate(scenario)
            self.editor.delete("1.0", "end"); self.editor.insert("1.0", json.dumps(definition, indent=2))
            self.status.set("Draft captured. Review values and sources, then Apply definition.")
        self._error(action)

    def apply(self):
        def action():
            scenario = self.get_scenario()
            if self.base_digest != digest(scenario):
                raise ValueError("Scenario changed while this draft was open. Export the draft, then reload/capture before applying.")
            definition = deepcopy(self.draft())
            previous = scenario.get("aircraft_definition")
            if previous and previous["id"] == definition["id"] and digest(previous) != digest(definition):
                definition["revision"] = max(previous["revision"]+1, definition["revision"])
            candidate = attach(scenario, definition)
            resolve(candidate)
            self.set_scenario(candidate)
        self._error(action)

    def load(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("Aircraft JSON", "*.json")])
        if not path: return
        def action():
            definition = load_definition(path)
            self.base_digest = digest(self.get_scenario())
            self.editor.delete("1.0", "end"); self.editor.insert("1.0", json.dumps(definition, indent=2))
            self.status.set("Imported draft. Apply to use it in this scenario; save the scenario to retain it.")
        self._error(action)

    def export(self):
        def action():
            definition = self.draft()
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", filetypes=[("Aircraft JSON", "*.json")])
            if path: Path(path).write_text(json.dumps(definition, indent=2, allow_nan=False)+"\n", encoding="utf-8")
        self._error(action)
