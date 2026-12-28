"""Mission schedule authoring and frozen reports over shared jobs/history."""
from copy import deepcopy
import json
import tkinter as tk
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

from .aircraft import resolve_configuration
from .mass_cases import get_budget, _configuration
from .mass_sizing_ui import MassSizingPanel
from .mission_performance import (MissionPerformanceAdapter, draft_mission_plan, get_mission_plan,
    set_mission_plan, read_mission_run, format_mission)
from .performance_cases import get_aero_definition
from .phase5_cli import parse_json, read_json, write_new_json
from .propulsion_operating import get_operating_map


class MissionPerformancePanel(MassSizingPanel):
    tab_name = 'Mission Performance'
    adapter_type = MissionPerformanceAdapter
    read_run = staticmethod(read_mission_run)
    format_report = staticmethod(format_mission)
    show_inventory = False
    allow_feedback = False
    initial_message = 'Capture a prescribed schedule with pooled fuel accounting; no trajectory or automatic design edits.'
    error_title = 'Mission schedule unavailable'

    def _build_inputs(self, row):
        ttk.Checkbutton(row, text='Reuse verified results', variable=self.reuse).pack(side='left', padx=4)
        self.configuration_picker.bind('<<ComboboxSelected>>', lambda _e: self.refresh_saved())
        ttk.Checkbutton(self, variable=self.confirm, text='I reviewed the initial loading case, pooled fuel/unusable/reserve, prescribed segments,\naerodynamic applicability and declared installed-net engine setting.').pack(anchor='w', pady=5)
        ttk.Label(self, text='Fixed-altitude/TAS level segments; transitions, trim and throttle matching are excluded. Missing coverage stops credit and blocks later segments.', wraplength=650).pack(anchor='w')

    def _build_editor(self):
        row = ttk.Frame(self)
        row.pack(fill='x', pady=5)
        for index, (label, command) in enumerate([('Edit mission schedule…', self.edit_plan), ('Import JSON…', self.import_plan),
            ('Export JSON…', self.export_plan), ('Remove', self.remove_plan)]):
            ttk.Button(row, text=label, command=command).grid(row=index//3, column=index%3, sticky='ew', padx=3, pady=2)
        self.plan_summary = tk.StringVar(self)
        ttk.Label(self, textvariable=self.plan_summary, wraplength=650).pack(anchor='w', pady=4)
        self.segment_table = ttk.Treeview(self, columns=('name', 'duration', 'credited', 'fuel', 'margin', 'status'), show='headings', height=4)
        for key, label, width in [('name','Captured segment',140), ('duration','Requested [s]',90),
            ('credited','Credited [s]',90), ('fuel','End fuel [kg]',90), ('margin','Min T−D [N]',90), ('status','Completion',100)]:
            self.segment_table.heading(key, text=label)
            self.segment_table.column(key, width=width, minwidth=35, stretch=True)
        self.segment_table.pack(fill='x')
        ttk.Label(self, text='Frozen report. Blank cells mean uncredited/unavailable; live edits do not recalculate the table.', wraplength=650).pack(anchor='w', pady=2)

    def _owner(self, configuration):
        return self.get_project()['engineering']['project_id'], _configuration(self.get_project(), configuration)['id']

    def _refresh_editor(self):
        project, config = self.get_project(), self.configuration.get()
        data = get_mission_plan(project, config)
        effective = resolve_configuration(project, config)
        basis = (self._owner(config), data, get_budget(project, config), get_aero_definition(project, config),
            get_operating_map(project, config), *[effective.get(key) for key in ('aircraft', 'geometry', 'wing', 'aerodynamics', 'propulsion', 'mass_properties', 'nozzle')])
        if getattr(self, '_review_basis', None) != basis:
            self.confirm.set(False)
            self._review_basis = deepcopy(basis)
        if data is None:
            self.plan_summary.set('No mission schedule declared. Uses Mass Cases, Performance Cases and the optional Propulsion Cases map.')
        else:
            source = ' '.join(data['source'].split())
            brief = source if len(source)<=160 else source[:157]+'…'
            self.plan_summary.set(f"{data['name']} | {len(data['segments'])} ordered segment(s) | {sum(x['duration_s'] for x in data['segments']):g} s requested\n"
                f"Unusable {data['unusable_fuel_kg']:g} kg; reserve {data['reserve_fuel_kg']:g} kg (checked separately)\nSource: {brief}")

    def _commit_plan(self, data, previous, configuration, owner):
        if not self.can_write():
            return False
        if self._owner(configuration) != owner or get_mission_plan(self.get_project(), configuration) != previous:
            raise ValueError('Project, configuration or mission schedule changed while editing; reopen the editor')
        self.set_project(set_mission_plan(self.get_project(), data, configuration), status='Mission schedule edited; save project to keep changes')
        self.confirm.set(False)
        self.refresh_saved()
        return True

    def edit_plan(self):
        if not self.can_write():
            return
        try:
            config = self.configuration.get()
            previous, owner = get_mission_plan(self.get_project(), config), self._owner(config)
            draft = deepcopy(previous) if previous is not None else draft_mission_plan(self.get_project(), config)
            budget = get_budget(self.get_project(), config)
            if budget is None:
                raise ValueError('Create a Mass Cases budget first')
            choices = {f"{x['name']} [{x['id']}]":x['id'] for x in budget['cases']}
            dialog = tk.Toplevel(self)
            dialog.title('Prescribed mission schedule')
            dialog.transient(self.winfo_toplevel()); dialog.grab_set()
            ttk.Label(dialog, text='Initial loading case:').pack(anchor='w', padx=10, pady=(8,2))
            selected = tk.StringVar(dialog, value=next((key for key,value in choices.items() if value==draft['initial_case_id']), ''))
            ttk.Combobox(dialog, textvariable=selected, values=list(choices), state='readonly', width=85).pack(fill='x', padx=10)
            draft.pop('initial_case_id')
            ttk.Label(dialog, text='Edit name/source, fuel limits and ordered segments below. Each segment requires a unique UUID/name,\nduration [s], altitude [m] and TAS [m/s]. Fuel flow stays at the declared map setting; transitions are excluded.', wraplength=750).pack(fill='x', padx=10, pady=8)
            editor = ScrolledText(dialog, width=90, height=25, wrap='word')
            editor.insert('1.0', json.dumps(draft, indent=2, allow_nan=False))
            editor.pack(fill='both', expand=True, padx=10)
            self.plan_json_editor = editor
            self.initial_case_choice = selected
            def apply():
                try:
                    data = parse_json(editor.get('1.0','end'))
                    if not isinstance(data, dict) or 'initial_case_id' in data:
                        raise ValueError('Choose the initial case above; the JSON body must omit initial_case_id')
                    data['initial_case_id'] = choices[selected.get()]
                    current = get_budget(self.get_project(), config)
                    if current is None or not any(x['id']==data['initial_case_id'] for x in current['cases']):
                        raise ValueError('Selected initial loading case changed; reopen the editor')
                    if self._commit_plan(data, previous, config, owner):
                        dialog.destroy()
                except Exception as exc:
                    self._error(exc)
            buttons = ttk.Frame(dialog); buttons.pack(pady=8)
            ttk.Button(buttons, text='Apply to draft project', command=apply).pack(side='left', padx=4)
            ttk.Button(buttons, text='Cancel', command=dialog.destroy).pack(side='left', padx=4)
            return dialog
        except Exception as exc:
            self._error(exc)

    def import_plan(self):
        if not self.can_write(): return
        config = self.configuration.get()
        previous, owner = get_mission_plan(self.get_project(), config), self._owner(config)
        path = filedialog.askopenfilename(title='Import mission schedule JSON', filetypes=[('JSON','*.json')], parent=self.winfo_toplevel())
        if path:
            try: self._commit_plan(read_json(path), previous, config, owner)
            except Exception as exc: self._error(exc)

    def export_plan(self):
        if not self.can_write(): return
        try:
            data = get_mission_plan(self.get_project(), self.configuration.get())
            if data is None: raise ValueError('Declare a mission schedule first')
            path = filedialog.asksaveasfilename(title='Export schedule to a new JSON file', defaultextension='.json', parent=self.winfo_toplevel())
            if path: write_new_json(path, data)
        except Exception as exc: self._error(exc)

    def remove_plan(self):
        if not self.can_write(): return
        try:
            config = self.configuration.get()
            self._commit_plan(None, get_mission_plan(self.get_project(), config), config, self._owner(config))
        except Exception as exc: self._error(exc)

    def _display(self, directory):
        super()._display(directory)
        report = self.read_run(directory)['report']
        for item in self.segment_table.get_children(): self.segment_table.delete(item)
        for row in report['segments']:
            q = row['quantities']
            values = [f"{q[key]['value']:.5g}" if key in q else '' for key in ('credited_duration','end_fuel','minimum_lower_thrust_margin')]
            self.segment_table.insert('', 'end', iid=row['id'], values=(row['name'], f"{row['duration_s']:g}", *values, row['status']))

    def run(self):
        if self.busy() or not self.can_write(): return
        try:
            self.job = self.workspace.submit_mission(self.get_project(), configuration=self.configuration.get(),
                confirm_inputs=self.confirm.get(), use_cache=self.reuse.get())
            self.message.set('Running captured prescribed mission schedule.')
            self._poll()
        except Exception as exc: self._error(exc)
