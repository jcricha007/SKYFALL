"""Source-labelled polar editing and frozen performance-case reports."""
from copy import deepcopy
import json
import tkinter as tk
from tkinter import ttk, filedialog
from tkinter.scrolledtext import ScrolledText

from .aircraft import resolve_configuration
from .mass_cases import get_budget, _configuration
from .mass_cases_ui import MassCasesPanel
from .mass_sizing_ui import MassSizingPanel
from .phase5_cli import read_json, write_new_json
from .propulsion_operating import get_operating_map
from .performance_cases import (PerformanceCasesAdapter, draft_aero_definition, get_aero_definition,
                                set_aero_definition, read_performance_run, format_performance)


class PerformanceCasesPanel(MassSizingPanel):
    tab_name = 'Performance Cases'
    adapter_type = PerformanceCasesAdapter
    read_run = staticmethod(read_performance_run)
    format_report = staticmethod(format_performance)
    show_inventory = False
    allow_feedback = False
    initial_message = 'Capture lift, declared polar/table drag and operating-thrust margins without changing design inputs.'
    error_title = 'Performance assessment unavailable'

    def _build_inputs(self, row):
        ttk.Checkbutton(row, text='Reuse verified results', variable=self.reuse).pack(side='left', padx=4)
        self.configuration_picker.bind('<<ComboboxSelected>>', lambda _e: self.refresh_saved())
        ttk.Checkbutton(self, variable=self.confirm,
            text='I reviewed the budget, aerodynamic source and area basis,\nlimits, and any installed-net operating map.').pack(anchor='w', pady=5)
        ttk.Label(self, text='Uses this configuration’s Mass Cases budget, a low-speed polar or declared whole-aircraft Mach/CL drag table, and optional Propulsion Cases map. Missing coverage stays explicit.', wraplength=650).pack(anchor='w')

    def _build_editor(self):
        row = ttk.Frame(self)
        row.pack(fill='x', pady=5)
        for index, (label, command) in enumerate([('Edit low-speed polar', self.edit_definition), ('Create/edit drag table…', self.edit_table_definition), ('Import JSON…', self.import_definition),
                               ('Export JSON…', self.export_definition), ('Remove', self.remove_definition)]):
            ttk.Button(row, text=label, command=command).grid(row=index // 3, column=index % 3, padx=3, pady=2, sticky='ew')
        self.aero_summary = tk.StringVar(self)
        ttk.Label(self, textvariable=self.aero_summary, wraplength=650).pack(anchor='w', pady=4)
        self.case_table = ttk.Treeview(self, columns=('name', 'cl', 'drag', 'thrust', 'margin', 'status'), show='headings', height=4)
        for key, label, width in [('name', 'Captured case', 130), ('cl', 'CL', 55), ('drag', 'Drag [N]', 80),
                                  ('thrust', 'Reduced T [N]', 100), ('margin', 'T−D [N]', 80), ('status', 'Screening', 100)]:
            self.case_table.heading(key, text=label)
            self.case_table.column(key, width=width, minwidth=35, stretch=True)
        self.case_table.pack(fill='x')
        ttk.Label(self, text='Table shows the selected frozen report. Blank cells mean unavailable quantities. Live edits do not recalculate it.', wraplength=650).pack(anchor='w', pady=2)

    def _display(self, directory):
        super()._display(directory)
        report = self.read_run(directory)['report']
        for item in self.case_table.get_children():
            self.case_table.delete(item)
        for row in report['cases']:
            q = row['performance']['quantities']
            values = [f"{q[key]['value']:.5g}" if key in q else '' for key in
                      ('required_lift_coefficient', 'allowed_drag', 'lower_operating_thrust', 'lower_thrust_margin')]
            self.case_table.insert('', 'end', iid=row['id'], values=(row['name'], *values, row['performance']['status']))

    def _refresh_editor(self):
        project, config = self.get_project(), self.configuration.get()
        data = get_aero_definition(project, config)
        effective = resolve_configuration(project, config)
        basis = (self._owner(config), get_budget(project, config), data, get_operating_map(project, config),
                 *[effective.get(key) for key in ('aircraft', 'geometry', 'wing', 'aerodynamics', 'propulsion', 'mass_properties', 'nozzle')])
        if getattr(self, '_review_basis', None) != basis:
            self.confirm.set(False)
            self._review_basis = deepcopy(basis)
        if data is None:
            summary = 'No aerodynamic definition declared.'
        elif data['model'] == 'tabulated_total_drag':
            def brief(value):
                text = ' '.join(value.split())
                return text if len(text) <= 160 else text[:157] + '…'
            summary = (f"{data['name']} | whole-aircraft total CD | source CL/CD area {data['reference_area_m2']:g} m2\n"
                f"Mach {data['mach_values'][0]:g}–{data['mach_values'][-1]:g}; source CL {data['lift_coefficient_values'][0]:g}–{data['lift_coefficient_values'][-1]:g}\n"
                f"Source: {brief(data['source'])}\nApplicability: {brief(data['applicability'])}\nFull notes are in the editor and captured report.")
        else:
            summary = f"{data['name']} | CD0 {data['zero_lift_drag_coefficient']:g} | e {data['oswald_efficiency']:g} | Mach {data['minimum_mach']:g}–{data['maximum_mach']:g}\nSource: {data['source']}"
        self.aero_summary.set(summary)

    def _owner(self, configuration):
        project = self.get_project()
        return project['engineering']['project_id'], _configuration(project, configuration)['id']

    def _commit_definition(self, data, previous, configuration, owner):
        if not self.can_write():
            return False
        if self._owner(configuration) != owner or get_aero_definition(self.get_project(), configuration) != previous:
            raise ValueError('Project, configuration or aerodynamic definition changed while editing; reopen the editor')
        self.set_project(set_aero_definition(self.get_project(), data, configuration), status='Aerodynamic inputs edited; save project to keep changes')
        self.confirm.set(False)
        self.refresh_saved()
        return True

    def edit_definition(self):
        if not self.can_write():
            return
        config = self.configuration.get()
        previous = get_aero_definition(self.get_project(), config)
        owner = self._owner(config)
        draft = deepcopy(previous) if previous is not None and previous['model'] == 'parabolic_polar' else draft_aero_definition(self.get_project(), config)
        labels = [('name', 'Definition name'), ('source', 'Source / assumptions (drafts are unvalidated)'),
            ('zero_lift_drag_coefficient', 'Whole-aircraft CD0, referenced to exposed wing'),
            ('oswald_efficiency', 'Oswald efficiency (0–1]'), ('drag_multiplier', 'Drag allowance multiplier [≥1]'),
            ('minimum_mach', 'Minimum supported Mach [≥0]'), ('maximum_mach', 'Maximum supported Mach [≤0.3]'),
            ('maximum_valid_lift_coefficient', 'Maximum CL supported by this polar [>0]'),
            ('maximum_dynamic_pressure_pa', 'Maximum sampled dynamic pressure [Pa]')]

        def submit(values):
            data = deepcopy(draft)
            for key, _ in labels:
                data[key] = values[key].strip() if key in ('name', 'source') else float(values[key])
            return self._commit_definition(data, previous, config, owner)
        return MassCasesPanel._form(self, 'Declared low-speed aerodynamic definition', [(k, text, None) for k, text in labels], draft, submit)

    def edit_table_definition(self):
        if not self.can_write():
            return
        from .aero_tables import drag_table_template
        config = self.configuration.get()
        previous, owner = get_aero_definition(self.get_project(), config), self._owner(config)
        draft = previous if previous is not None and previous['model'] == 'tabulated_total_drag' else drag_table_template()
        dialog = tk.Toplevel(self)
        dialog.title('Declared whole-aircraft drag table JSON')
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()
        ttk.Label(dialog, text='Rows = Mach nodes; columns = source-area CL nodes. Both CL and total wind-axis CD use the declared area.\n'
            'Fill every null and declare source/applicability. Applying replaces this configuration’s aerodynamic definition.\n'
            'Coverage is bounded; no extra induced drag or high-speed correction is added. Review before running.',
            wraplength=750).pack(fill='x', padx=10, pady=8)
        editor = ScrolledText(dialog, width=90, height=26, wrap='word')
        editor.insert('1.0', json.dumps(draft, indent=2, allow_nan=False))
        editor.pack(fill='both', expand=True, padx=10)
        self.table_json_editor = editor

        def apply():
            try:
                from .phase5_cli import parse_json
                data = parse_json(editor.get('1.0', 'end'))
                if data.get('model') != 'tabulated_total_drag':
                    raise ValueError('This editor requires model tabulated_total_drag')
                if self._commit_definition(data, previous, config, owner):
                    dialog.destroy()
            except Exception as exc:
                self._error(exc)
        row = ttk.Frame(dialog)
        row.pack(pady=8)
        ttk.Button(row, text='Apply to draft project', command=apply).pack(side='left', padx=4)
        ttk.Button(row, text='Cancel', command=dialog.destroy).pack(side='left', padx=4)
        return dialog

    def import_definition(self):
        if not self.can_write():
            return
        config = self.configuration.get()
        previous, owner = get_aero_definition(self.get_project(), config), self._owner(config)
        path = filedialog.askopenfilename(title='Import aerodynamic definition JSON', filetypes=[('JSON', '*.json')], parent=self.winfo_toplevel())
        if path:
            try:
                self._commit_definition(read_json(path), previous, config, owner)
            except Exception as exc:
                self._error(exc)

    def export_definition(self):
        if not self.can_write():
            return
        try:
            data = get_aero_definition(self.get_project(), self.configuration.get())
            if data is None:
                raise ValueError('Declare an aerodynamic definition first')
            path = filedialog.asksaveasfilename(title='Export definition to a new JSON file', defaultextension='.json', parent=self.winfo_toplevel())
            if path:
                write_new_json(path, data)
        except Exception as exc:
            self._error(exc)

    def remove_definition(self):
        if not self.can_write():
            return
        try:
            config = self.configuration.get()
            self._commit_definition(None, get_aero_definition(self.get_project(), config), config, self._owner(config))
        except Exception as exc:
            self._error(exc)

    def run(self):
        if self.busy() or not self.can_write():
            return
        try:
            self.job = self.workspace.submit_performance_cases(self.get_project(), configuration=self.configuration.get(),
                confirm_inputs=self.confirm.get(), use_cache=self.reuse.get())
            self.message.set('Running captured aerodynamic/performance cases.')
            self._poll()
        except Exception as exc:
            self._error(exc)
