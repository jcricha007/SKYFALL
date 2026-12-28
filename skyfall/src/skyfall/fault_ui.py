"""Scenario-time fault authoring; never mutates an active run."""
from copy import deepcopy
import json
import tkinter as tk
from tkinter import ttk, messagebox

from .aircraft_definition import digest
from .faults import default_faults, validate_faults, LIMITATIONS
from .model import resolve


class FaultEditor(ttk.Frame):
    def __init__(self, parent, get_scenario, set_scenario, is_busy=lambda: False):
        super().__init__(parent, padding=12)
        self.get_scenario, self.set_scenario = get_scenario, set_scenario
        self.base = None
        self.is_busy = is_busy
        ttk.Label(self, text='Native fault tests', style='Section.TLabel').pack(anchor='w')
        ttk.Label(self, text=LIMITATIONS, wraplength=850).pack(anchor='w', pady=8)
        ttk.Label(self, text='Schedule seconds are from run start, not launch. Faults apply only during FLIGHT.\n'
                  'Jam captures the current surface. Runaway moves to a normalized endpoint. '
                  'Apply, save the scenario, then start a fresh run.', wraplength=850).pack(anchor='w')
        row = ttk.Frame(self); row.pack(fill='x', pady=8)
        for label, action in [('Apply fault schedule', self.apply), ('Disable faults', self.disable),
                              ('Reload scenario', self.reload), ('Stage EDF loss example', self.example)]:
            ttk.Button(row, text=label, command=action).pack(side='left', padx=3)
        self.status = tk.StringVar(self)
        ttk.Label(self, textvariable=self.status, wraplength=850).pack(anchor='w')
        host = ttk.Frame(self); host.pack(fill='both', expand=True)
        self.editor = tk.Text(host, wrap='none', height=18, undo=True)
        scroll = ttk.Scrollbar(host, orient='vertical', command=self.editor.yview)
        self.editor.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.editor.pack(fill='both', expand=True)

    def populate(self, scenario):
        self.base = digest(scenario)
        self.editor.delete('1.0', 'end')
        self.editor.insert('1.0', json.dumps(scenario.get('fault_schedule') or default_faults(), indent=2))
        self.status.set('Fault schedule active. Save scenario to retain changes.' if scenario.get('fault_schedule')
                        else 'Fault schedule inactive. Stage and apply a schedule to enable.')

    def guarded(self, action):
        try: action()
        except (ValueError, TypeError, KeyError, OSError) as exc:
            messagebox.showerror('Native fault tests', str(exc), parent=self)

    def apply(self):
        def action():
            if self.is_busy(): raise ValueError("Cannot change fault schedule while a run is active")
            scenario = self.get_scenario()
            if digest(scenario) != self.base:
                raise ValueError('Scenario changed; reload before applying this fault draft.')
            result = deepcopy(scenario)
            result['fault_schedule'] = validate_faults(json.loads(self.editor.get('1.0', 'end')), result['duration_s'])
            resolve(result)
            self.set_scenario(result)
            self.populate(result)
        self.guarded(action)

    def disable(self):
        def action():
            if self.is_busy(): raise ValueError("Cannot change fault schedule while a run is active")
            scenario = deepcopy(self.get_scenario())
            scenario.pop('fault_schedule', None)
            self.set_scenario(scenario)
            self.populate(scenario)
        self.guarded(action)

    def reload(self):
        self.guarded(lambda: self.populate(self.get_scenario()))

    def example(self):
        example = default_faults()
        example['events'] = [dict(id='edf-loss', kind='edf-power', target='edf', start_s=10,
                                  duration_s=5, fraction=0)]
        self.editor.delete('1.0', 'end')
        self.editor.insert('1.0', json.dumps(example, indent=2))
        self.status.set('Example staged only. Review launch time and duration before Apply.')
