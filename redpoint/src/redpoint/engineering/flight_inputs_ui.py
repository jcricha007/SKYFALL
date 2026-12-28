"""Flight inputs editor in the REDPOINT engineering workspace."""
import tkinter as tk
from tkinter import ttk

from .flight_inputs import FIELDS, get_profile, profile_basis, set_profile


class FlightInputsPanel(ttk.Frame):
    def __init__(self, notebook, *, workspace, get_project, get_path, set_project, can_write):
        super().__init__(notebook, padding=12)
        notebook.add(self, text='Flight Inputs')
        self.get_project, self.get_path = get_project, get_path
        self.set_project, self.can_write, self.workspace = set_project, can_write, workspace
        self.configuration = tk.StringVar(self, value='baseline')
        self.message = tk.StringVar(self)
        self.variables = {}
        self.metrics=tk.StringVar(self)
        self._basis = self._loaded_configuration = None
        ttk.Label(self, text='Flight Inputs', font=('TkDefaultFont', 16, 'bold')).pack(anchor='w')
        ttk.Label(self, text='REDPOINT owns these screening inputs. The received HELIX snapshot seeds this workspace once. '
                  'The Screening pipeline uses baseline values; named configurations retain their own study overrides.',
                  wraplength=820).pack(anchor='w', pady=(6, 12))
        row = ttk.Frame(self); row.pack(fill='x')
        ttk.Label(row, text='Aircraft configuration:').pack(side='left')
        self.configuration_picker = ttk.Combobox(row, textvariable=self.configuration, state='readonly', width=28)
        self.configuration_picker.pack(side='left', padx=8)
        self.configuration_picker.bind('<<ComboboxSelected>>', self.choose_configuration)
        ttk.Label(self,textvariable=self.metrics,wraplength=840).pack(anchor='w',pady=6)
        self.form = ttk.Frame(self); self.form.pack(anchor='w', pady=14)
        for index, (label, path, _) in enumerate(FIELDS):
            ttk.Label(self.form, text=label).grid(row=index, column=0, sticky='w', padx=(0, 24), pady=4)
            variable = tk.StringVar(self)
            self.variables[path] = variable
            ttk.Entry(self.form, textvariable=variable, width=24).grid(row=index, column=1, sticky='ew', pady=4)
        actions = ttk.Frame(self); actions.pack(anchor='w', pady=6)
        self.save_button = ttk.Button(actions, text='Save flight inputs', command=self.apply)
        self.save_button.pack(side='left', padx=(0, 8))
        ttk.Button(actions, text='Discard edits / reload', command=self.refresh_saved).pack(side='left')
        ttk.Label(self, textvariable=self.message, wraplength=840).pack(anchor='w', pady=10)
        ttk.Separator(self).pack(fill='x', pady=10)
        ttk.Label(self, text='Baseline edits flow to configurations without an override. Editing a configuration changes only '
                  'that configuration. Existing studies keep their captured inputs and freshness checks.', wraplength=840).pack(anchor='w')
        ttk.Label(self, text='Mission Performance owns the prescribed segment schedule. Mission setup owns the native '
                  'ArduPlane route, launch and wind. Saving this profile does not change either of those definitions '
                  'or the JSBSim aircraft model.', wraplength=840).pack(anchor='w', pady=12)

    def dirty(self):
        return self._basis is not None and any(self.variables[path].get() != text for path, text in self._shown.items())

    def choose_configuration(self, _event=None):
        if self.dirty():
            self.configuration.set(self._loaded_configuration)
            self.message.set('Save or discard the current edits before switching configurations.')
            return
        self.refresh_saved()

    def refresh_saved(self):
        try:
            project = self.get_project()
            names = [item['name'] for item in project['design_configurations']['items']]
            self.configuration_picker.configure(values=names)
            if self.configuration.get() not in names:
                self.configuration.set('baseline')
            config = self.configuration.get()
            values = get_profile(project, config)
            self._basis = profile_basis(project, config)
            self._loaded_configuration = config
            # repr preserves round-trip float precision for untouched controls.
            self._shown = {path: str(value) for path, value in values.items()}
            for path, text in self._shown.items():
                self.variables[path].set(text)
            from .aircraft.configurations import resolve_configuration
            from .integrated.geometry import build_aircraft_geometry
            from .integrated.design_metrics import aerodynamic_summary
            effective=resolve_configuration(project,config)
            self.metrics.set(aerodynamic_summary(effective,build_aircraft_geometry(effective)))
            self.message.set('Stored in REDPOINT: ' + str(self.get_path()))
        except (ValueError, KeyError, TypeError) as exc:
            self._basis = None
            self.message.set('Profile unavailable: ' + str(exc))

    def apply(self):
        if not self.can_write() or not self.workspace.ready_to_close():
            self.message.set('Wait for active engineering studies before saving the flight inputs.')
            return False
        try:
            project, config = self.get_project(), self.configuration.get()
            if config != self._loaded_configuration or self._basis != profile_basis(project, config):
                raise ValueError('Project or flight inputs changed; reload before applying these edits')
            values = {}
            for label, path, _ in FIELDS:
                try:
                    values[path] = float(self.variables[path].get())
                except ValueError as exc:
                    raise ValueError(label + ' must be a number') from exc
            updated = set_profile(project, values, config)
            self.set_project(updated, status='Flight inputs saved in REDPOINT')
            self.refresh_saved()
            self.message.set('Flight inputs saved in REDPOINT. Dependent screening results use freshness checks.')
            return True
        except (ValueError, OSError, KeyError, TypeError) as exc:
            self.message.set('Flight inputs not saved: ' + str(exc))
            return False

    def close(self):
        pass  # No worker or scheduled callbacks are owned by this editor.

