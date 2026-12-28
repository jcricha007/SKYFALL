"""Desktop authoring and review of bounded, captured actuator studies."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog
from tkinter.scrolledtext import ScrolledText

from .tvc_assessment_ui import TVCAssessmentPanel
from .tvc_assessment import verify_mass_source
from .phase5_cli import parse_json, read_json
from .force_actuation import draft_force_actuated_trajectory_definition, validate_force_actuated_definition
from .actuation_study import validate_plan, case_definitions, study_csv
from .actuation_study_jobs import ActuationStudyAdapter, read_study_run

FIELDS = (
    ('force_limit_factors', 'Force limit factors (comma separated)', '0.5, 1, 2'),
    ('slew_factors', 'Force slew factors (comma separated)', '0.5, 1'),
    ('maximum_attitude_error_rad', 'Maximum terminal attitude error [rad]', '0.1'),
    ('maximum_rate_rad_s', 'Maximum terminal rate magnitude [rad/s]', '0.1'),
    ('maximum_torque_residual_nm', 'Maximum terminal torque residual [N m]', '0.1'),
)


class ActuationStudyPanel(TVCAssessmentPanel):
    tab_name = 'Actuator Studies'
    adapter_type = ActuationStudyAdapter
    read_run = staticmethod(read_study_run)
    scroll_controls = True
    run_label = 'Run captured study'
    error_title = 'Actuator study unavailable'
    initial_message = 'Choose a captured layout, review the trajectory and study limits, then preview the cases.'

    def __init__(self, *args, **kwargs):
        self.details = None
        self.replay_windows = []
        self._confirmed_inputs = None
        super().__init__(*args, **kwargs)
        for row in self.content.winfo_children():
            for child in row.winfo_children():
                if isinstance(child, ttk.Button):
                    if child.cget('text') == 'Check current inputs': child.configure(text='Verify captured study')
                    elif child.cget('text').startswith('Open run folder'): child.configure(text='Open run folder...')
        self.confirm.trace_add('write', self._confirmation_changed)
        self.definition_editor.bind('<<Modified>>', self._definition_changed)
        self.definition_editor.edit_modified(False)

    def _build_inputs(self, row):
        for child in row.winfo_children(): child.pack_forget()
        ttk.Button(row, text='Choose captured layout...', command=self.choose_source).pack(anchor='w')
        ttk.Checkbutton(row, text='Reuse verified results', variable=self.reuse).pack(anchor='w')
        ttk.Label(self.content, text='Up to 16 cases. Factors scale declared force bounds and slew only. '
                  'Initial force, geometry and controller remain fixed. Feasibility uses terminal constraints '
                  'and numerical resolution; engineering validity is not assessed.', wraplength=650).pack(anchor='w', pady=5)

    def _build_editor(self):
        self.fields = {}
        form = ttk.Frame(self.content); form.pack(fill='x')
        form.columnconfigure(1, weight=1)
        for row, (key, label, value) in enumerate(FIELDS):
            var = tk.StringVar(self, value=value); self.fields[key] = var
            ttk.Label(form, text=label).grid(row=row, column=0, sticky='w', padx=3, pady=2)
            ttk.Entry(form, textvariable=var).grid(row=row, column=1, sticky='ew', padx=3)
            var.trace_add('write', lambda *_: self.confirm.set(False))
        bar = ttk.Frame(self.content); bar.pack(fill='x', pady=4)
        for label, command in [('Example trajectory', self.example), ('Import trajectory JSON...', self.import_definition),
                               ('Use displayed study inputs', self.load_displayed_inputs)]:
            ttk.Button(bar, text=label, command=command).pack(side='left', padx=2)
        ttk.Label(self.content, text='Captured trajectory definition (SI units)').pack(anchor='w')
        self.definition_editor = ScrolledText(self.content, wrap='word', height=8)
        self.definition_editor.pack(fill='x')
        self.definition_editor.insert('1.0', json.dumps(draft_force_actuated_trajectory_definition(), indent=2))
        ttk.Checkbutton(self.content, text='I reviewed the captured source, trajectory, factors and terminal constraints.',
                        variable=self.confirm).pack(anchor='w', pady=4)
        bar = ttk.Frame(self.content); bar.pack(fill='x')
        for label, command in [('Preview cases', self.preview), ('Replay selected result...', self.replay),
                               ('Export results CSV...', self.export_csv)]:
            ttk.Button(bar, text=label, command=command).pack(side='left', padx=2)
        columns = ('id', 'force', 'slew', 'status', 'rank', 'error')
        self.cases = ttk.Treeview(self.content, columns=columns, show='headings', height=6, selectmode='browse')
        for key, label, width in zip(columns, ('Case', 'Force factor', 'Slew factor', 'Status', 'Rank', 'Error / terminal attitude [rad]'), (90, 80, 80, 115, 50, 240)):
            self.cases.heading(key, text=label); self.cases.column(key, width=width)
        self.cases.pack(fill='x', pady=4)

    def _draft(self):
        definition = validate_force_actuated_definition(parse_json(self.definition_editor.get('1.0', 'end')))
        plan = {key: [float(v.strip()) for v in var.get().split(',')] if key.endswith('factors') else float(var.get())
                for key, var in self.fields.items()}
        return definition, validate_plan(plan)

    def _signature(self):
        definition, plan = self._draft()
        return json.dumps([self.source_capture, definition, plan], sort_keys=True, allow_nan=False)

    def _confirmation_changed(self, *_):
        self._confirmed_inputs = None
        if self.confirm.get():
            try: self._confirmed_inputs = self._signature()
            except (ValueError, TypeError): pass

    def _definition_changed(self, _event=None):
        if self.definition_editor.edit_modified():
            # Compare the reviewed snapshot: queued Tk events cannot authorize later edits.
            try: unchanged = self._signature() == self._confirmed_inputs
            except (ValueError, TypeError): unchanged = False
            if not unchanged: self.confirm.set(False)
            self.definition_editor.edit_modified(False)

    def _replace_definition(self, definition):
        self.definition_editor.delete('1.0', 'end')
        self.definition_editor.insert('1.0', json.dumps(definition, indent=2))
        self.confirm.set(False)

    def example(self):
        if self.busy() or not self.can_write(): return
        self._replace_definition(draft_force_actuated_trajectory_definition())
        self.message.set('Synthetic pitch-force pair loaded. Review all inputs before confirming.')

    def import_definition(self):
        if self.busy() or not self.can_write(): return
        path = filedialog.askopenfilename(parent=self, title='Import force-actuated trajectory', filetypes=[('JSON', '*.json')])
        if not path: return
        try:
            definition = validate_force_actuated_definition(read_json(path))
            self._replace_definition(definition)
            self.message.set('Trajectory imported; review and confirm the combined study inputs.')
        except Exception as exc: self._error(exc)

    def _fill_cases(self, rows):
        self.cases.delete(*self.cases.get_children())
        for identifier, values in rows: self.cases.insert('', 'end', iid=identifier, values=values)

    def preview(self):
        if self.busy() or not self.can_write(): return
        try:
            definition, plan = self._draft(); rows = []
            for name, force, slew, candidate in case_definitions(definition, plan):
                error = ''
                try: validate_force_actuated_definition(candidate)
                except ValueError as exc: error = str(exc)
                rows.append((name, (name, force, slew, 'invalid input' if error else 'not run', '', error)))
            self._fill_cases(rows)
            # A preview must never replay/export a previously displayed result as these new cases.
            self.details = None; self.directory = None
            self.summary.configure(state='normal'); self.summary.delete('1.0', 'end'); self.summary.configure(state='disabled')
            self.message.set(f'{len(rows)} cases previewed; no simulation started. Runtime coverage and feasibility are evaluated during the study.')
        except Exception as exc: self._error(exc)

    def run(self):
        if self.busy() or not self.can_write(): return
        try:
            if self.source_capture is None: raise ValueError('Choose a captured layout source first')
            source = verify_mass_source(self.source_capture)
            if source['request']['project_id'] != self.get_project()['engineering']['project_id']:
                raise ValueError('Captured source belongs to a different project; choose a source for this project')
            definition, plan = self._draft()
            if not self.confirm.get() or self._signature() != self._confirmed_inputs:
                self.confirm.set(False)
                raise ValueError('Review and confirm the current study inputs before running')
            self.job = self.workspace.submit_actuation_study(self.source_capture, definition, plan, confirmed=True, use_cache=self.reuse.get())
            self.message.set('Evaluating captured candidates. Progress and cancellation are available in Background Jobs.')
            self._poll()
        except Exception as exc: self._error(exc)

    def _display(self, directory):
        details = self.read_run(directory); study = details['study']
        rows = []
        for case in study['cases']:
            metric = case.get('metrics', {})
            status = 'failed' if case['status'] == 'failed' else 'feasible' if metric['feasible'] else 'infeasible'
            rank = study['ranking'].index(case['id']) + 1 if case['id'] in study['ranking'] else ''
            rows.append((case['id'], (case['id'], case['force_limit_factor'], case['slew_factor'], status, rank,
                                     case.get('error', metric.get('attitude_error_rad', '')))))
        self._fill_cases(rows); self.details = details; self.directory = Path(details['directory'])
        report = (f"{len(study['cases'])} candidates; {len(study['ranking'])} feasible.\n"
                  f"Ranking: {', '.join(study['ranking']) or 'No feasible candidate'}\n"
                  'Objective: minimum terminal attitude error among feasible cases.\n'
                  'Engineering validity: not assessed. Design feedback: not applied.\n'
                  'Displayed results use their captured inputs, independently of the editable draft.\n\n'
                  + json.dumps({'constraints_and_axes': study['plan'], 'cases': study['cases']}, indent=2))
        self.summary.configure(state='normal'); self.summary.delete('1.0', 'end')
        self.summary.insert('1.0', report); self.summary.configure(state='disabled')
        self.message.set('Captured study verified. Historical evidence does not assert current Design freshness.')

    def _poll(self):
        super()._poll()
        if self.job is not None and not self.busy() and self.job.snapshot()['status'] == 'succeeded':
            self.message.set('Study complete; cache ' + ('reused' if self.job.snapshot()['cache_hit'] else 'not reused') +
                             '. Review feasible, infeasible and failed cases separately; engineering validity is not assessed.')

    def compare(self):
        if self.directory is None or self.busy() or not self.can_write(): return
        try:
            self.read_run(self.directory)
            self.message.set('Captured study verified. Historical evidence; current Design freshness is not asserted.')
        except Exception as exc: self._error(exc)

    def load_displayed_inputs(self):
        if self.directory is None or self.busy() or not self.can_write(): return
        try:
            study = self.read_run(self.directory)['study']
            self.source_capture = deepcopy(study['source_mass'])
            self._replace_definition(study['definition'])
            for key, value in study['plan'].items():
                self.fields[key].set(', '.join(map(str, value)) if isinstance(value, list) else str(value))
            self.message.set('Historical inputs copied into the draft. Review and confirm before a new run; the source must belong to this project.')
        except Exception as exc: self._error(exc)

    def replay(self):
        if self.directory is None or self.busy() or not self.can_write(): return
        try:
            selected = self.cases.selection()
            if not selected: raise ValueError('Select a successful result case first')
            details = self.read_run(self.directory)
            case = next(c for c in details['study']['cases'] if c['id'] == selected[0])
            if case['status'] != 'succeeded': raise ValueError('Failed cases have no trajectory replay')
            from .six_dof import read_six_dof_run
            from .six_dof_replay import SixDOFReplay
            summary = next(a for a in details['result']['artifacts'] if Path(a['path']).name == 'study.json')
            folder = (self.directory / summary['path']).parent / case['id']
            self.replay_windows.append(SixDOFReplay(self, read_six_dof_run(folder)))
        except Exception as exc: self._error(exc)

    def export_csv(self):
        if self.directory is None or self.busy() or not self.can_write(): return
        try:
            payload = study_csv(self.read_run(self.directory)['study'])
            path = filedialog.asksaveasfilename(parent=self, title='Export verified study results to a new CSV', defaultextension='.csv', filetypes=[('CSV', '*.csv')])
            if not path: return
            with Path(path).open('x', encoding='utf-8', newline='') as stream: stream.write(payload)
            self.message.set('Verified candidate results exported. Captured study history retains the full input evidence.')
        except Exception as exc: self._error(exc)

    def close(self):
        super().close()
        for window in self.replay_windows:
            try:
                if window.winfo_exists(): window.destroy()
            except tk.TclError: pass
        self.replay_windows = []
