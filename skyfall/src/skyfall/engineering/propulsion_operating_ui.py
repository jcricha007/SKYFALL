"""Declared engine-map editing and captured propulsion assessments."""
from copy import deepcopy
import csv
import io
import tkinter as tk
from tkinter import ttk, filedialog
from tkinter.scrolledtext import ScrolledText

from .mass_sizing_ui import MassSizingPanel
from .mass_cases import get_budget, _configuration, _number
from .phase5_cli import read_json, write_new_json
from .propulsion_operating import (PropulsionCasesAdapter, get_operating_map, set_operating_map,
                                   validate_map, read_propulsion_run, format_propulsion)

POINT_COLUMNS = ['altitude_m', 'true_airspeed_m_s', 'installed_net_thrust_per_engine_n', 'fuel_flow_per_engine_kg_s']


def map_points(data):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(POINT_COLUMNS)
    if data is not None:
        for i, altitude in enumerate(data['altitudes_m']):
            for j, speed in enumerate(data['speeds_m_s']):
                writer.writerow([altitude, speed, data['net_thrust_n'][i][j], data['fuel_flow_kg_s'][i][j]])
    return stream.getvalue()


def map_from_points(text, *, name, source, power_setting, reduction):
    if len(text) > 100000:
        raise ValueError('Map point table is too large')
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != POINT_COLUMNS:
        raise ValueError('Keep the four operating-point column headings shown in the editor')
    points = {}
    for row in reader:
        if len(points) >= 256 or set(row) != set(POINT_COLUMNS) or any(v is None for v in row.values()):
            raise ValueError('Map table requires complete rows and at most 256 points')
        values = [float(row[key]) for key in POINT_COLUMNS]
        for value in values:
            _number(value, 'Operating point', minimum=0)
        if (values[0], values[1]) in points:
            raise ValueError('Duplicate altitude/airspeed operating point')
        points[values[0], values[1]] = values[2:]
    if not points:
        raise ValueError('Enter at least one declared operating point')
    altitudes = sorted({x[0] for x in points})
    speeds = sorted({x[1] for x in points})
    if len(points) != len(altitudes) * len(speeds):
        raise ValueError('Enter every altitude/airspeed combination; the map must be rectangular')
    data = {'schema_version': 1, 'name': name.strip(), 'source': source.strip(), 'power_setting': power_setting.strip(),
            'basis': 'per_engine_installed_net', 'altitudes_m': altitudes, 'speeds_m_s': speeds,
            'net_thrust_n': [[points[a, s][0] for s in speeds] for a in altitudes],
            'fuel_flow_kg_s': [[points[a, s][1] for s in speeds] for a in altitudes],
            'thrust_reduction_fraction': float(reduction)}
    validate_map(data)
    return data


class PropulsionCasesPanel(MassSizingPanel):
    tab_name = 'Propulsion Cases'
    adapter_type = PropulsionCasesAdapter
    read_run = staticmethod(read_propulsion_run)
    format_report = staticmethod(format_propulsion)
    show_inventory = False

    def _build_inputs(self, row):
        ttk.Checkbutton(row, text='Reuse verified results', variable=self.reuse).pack(side='left', padx=4)
        self.configuration_picker.bind('<<ComboboxSelected>>', lambda _e: self.refresh_saved())
        ttk.Checkbutton(self, variable=self.confirm,
            text='I reviewed the whole-aircraft budget, body/SI/nose locations, map source, power setting and per-engine installed-net basis.').pack(anchor='w', pady=5)
        ttk.Label(self, text='Uses the Mass Cases budget for this configuration. Map thrust already includes installation losses. No extrapolation or automatic static-thrust fallback.', wraplength=1000).pack(anchor='w')

    def _build_editor(self):
        row = ttk.Frame(self)
        row.pack(fill='x', pady=5)
        for label, command in [('Edit operating map', self.edit_map), ('Import map JSON…', self.import_map),
                               ('Export map JSON…', self.export_map), ('Remove map', self.remove_map)]:
            ttk.Button(row, text=label, command=command).pack(side='left', padx=3)
        self.map_summary = tk.StringVar(self)
        ttk.Label(self, textvariable=self.map_summary, wraplength=1000).pack(anchor='w', pady=4)

    def _refresh_editor(self):
        project, configuration = self.get_project(), self.configuration.get()
        data = get_operating_map(project, configuration)
        from .aircraft import resolve_configuration
        basis = (project['engineering']['project_id'], _configuration(project, configuration)['id'],
                 get_budget(project, configuration), data, resolve_configuration(project, configuration)['propulsion'])
        if getattr(self, '_review_basis', None) != basis:
            self.confirm.set(False)
            self._review_basis = deepcopy(basis)
        self.map_summary.set('No operating map declared.' if data is None else
            f"{data['name']} | {data['power_setting']} | {len(data['altitudes_m'])} altitude × {len(data['speeds_m_s'])} TAS nodes | thrust reduction {data['thrust_reduction_fraction']:.1%}\nSource: {data['source']}")

    def _owner(self, configuration):
        project = self.get_project()
        return project['engineering']['project_id'], _configuration(project, configuration)['id']

    def _commit_map(self, data, previous, configuration, owner):
        if not self.can_write():
            return False
        if self._owner(configuration) != owner or get_operating_map(self.get_project(), configuration) != previous:
            raise ValueError('Project, configuration or map changed while editing; reopen the editor')
        self.set_project(set_operating_map(self.get_project(), data, configuration), status='Operating map edited; save project to keep changes')
        self.confirm.set(False)
        self.refresh_saved()
        return True

    def edit_map(self):
        if not self.can_write():
            return
        configuration = self.configuration.get()
        previous = get_operating_map(self.get_project(), configuration)
        owner = self._owner(configuration)
        dialog = tk.Toplevel(self)
        dialog.title('Declared propulsion operating map')
        dialog.transient(self.winfo_toplevel())
        dialog.geometry('880x630')
        body = ttk.Frame(dialog, padding=12)
        body.pack(fill='both', expand=True)
        variables = {}
        for index, (key, label, default) in enumerate([
            ('name', 'Map name', ''), ('source', 'Source / test or manufacturer reference', ''),
            ('power_setting', 'Power setting (all points use this setting)', ''),
            ('thrust_reduction_fraction', 'Declared thrust reduction [fraction, 0–<1]', 0.0)]):
            ttk.Label(body, text=label).grid(row=index, column=0, sticky='w', pady=3)
            var = tk.StringVar(dialog, value=(previous or {}).get(key, default))
            variables[key] = var
            ttk.Entry(body, textvariable=var, width=65).grid(row=index, column=1, sticky='ew', pady=3)
        ttk.Label(body, text='One row per declared point; comma-separated SI values. Include every altitude/TAS combination.\nThrust is installed net per engine [N]; fuel flow is per engine [kg/s]. One-node axes cover only that exact condition.', wraplength=830).grid(row=4, column=0, columnspan=2, sticky='w', pady=8)
        points = ScrolledText(body, wrap='none', height=15)
        points.grid(row=5, column=0, columnspan=2, sticky='nsew')
        points.insert('1.0', map_points(previous))
        status = tk.StringVar(dialog)
        ttk.Label(body, textvariable=status, wraplength=830).grid(row=6, column=0, columnspan=2, sticky='w', pady=5)
        body.rowconfigure(5, weight=1)
        body.columnconfigure(1, weight=1)

        def apply():
            try:
                data = map_from_points(points.get('1.0', 'end'), name=variables['name'].get(), source=variables['source'].get(),
                    power_setting=variables['power_setting'].get(), reduction=variables['thrust_reduction_fraction'].get())
                if self._commit_map(data, previous, configuration, owner):
                    dialog.destroy()
            except Exception as exc:
                status.set(str(exc))
        row = ttk.Frame(body)
        row.grid(row=7, column=0, columnspan=2, pady=6)
        ttk.Button(row, text='Apply map to draft project', command=apply).pack(side='left', padx=4)
        ttk.Button(row, text='Cancel', command=dialog.destroy).pack(side='left', padx=4)
        dialog.map_fields, dialog.map_points, dialog.map_apply, dialog.map_status = variables, points, apply, status
        return dialog

    def import_map(self):
        if not self.can_write():
            return
        configuration = self.configuration.get()
        previous = get_operating_map(self.get_project(), configuration)
        owner = self._owner(configuration)
        path = filedialog.askopenfilename(title='Import declared operating map JSON', filetypes=[('JSON', '*.json')], parent=self.winfo_toplevel())
        if path:
            try:
                self._commit_map(read_json(path), previous, configuration, owner)
            except Exception as exc:
                self._error(exc)

    def export_map(self):
        try:
            data = get_operating_map(self.get_project(), self.configuration.get())
            if data is None:
                raise ValueError('Declare an operating map first')
            path = filedialog.asksaveasfilename(title='Export map to a new JSON file', defaultextension='.json', parent=self.winfo_toplevel())
            if path:
                write_new_json(path, data)
        except Exception as exc:
            self._error(exc)

    def remove_map(self):
        if not self.can_write():
            return
        try:
            configuration = self.configuration.get()
            self._commit_map(None, get_operating_map(self.get_project(), configuration), configuration, self._owner(configuration))
        except Exception as exc:
            self._error(exc)

    def run(self):
        if self.busy() or not self.can_write():
            return
        try:
            self.job = self.workspace.submit_propulsion_cases(self.get_project(), configuration=self.configuration.get(),
                confirm_budget=self.confirm.get(), use_cache=self.reuse.get())
            self.message.set('Running captured operating map and loading cases.')
            self._poll()
        except Exception as exc:
            self._error(exc)
