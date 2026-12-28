"""Captured 6-DOF experiments and read-only 3D replay in the shared workspace."""
from .prescribed_loads import draft_point_load_definition
import json
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog
from tkinter.scrolledtext import ScrolledText

from .attitude_response_ui import AttitudeResponsePanel
from .phase5_cli import parse_json
from .six_dof import SixDOFAdapter,validate_six_dof_definition,read_six_dof_run,format_six_dof


class SixDOFPanel(AttitudeResponsePanel):
    tab_name='6-DOF Trajectory'
    scroll_controls=True
    adapter_type=SixDOFAdapter
    read_run=staticmethod(read_six_dof_run)
    format_report=staticmethod(format_six_dof)
    initial_message='Choose a captured layout, review local NED, gravity and explicit body point loads/free couples, then simulate.'
    error_title='6-DOF experiment unavailable'

    def __init__(self,*a,**kw):
        self.replay_windows=[];self._reviewed_inputs=None;super().__init__(*a,**kw)
        for row in self.content.winfo_children():
            for child in row.winfo_children():
                if isinstance(child, ttk.Button):
                    if child.cget('text')=='Check current inputs':child.configure(text='Verify captured trajectory')
                    elif child.cget('text').startswith('Open run folder'):child.configure(text='Open run folder...')
        self.get_project_identity=lambda:self.get_project()['engineering']['project_id']
        self.confirm.trace_add('write', self._review_changed)
        self.definition_editor.bind('<<Modified>>', self._definition_changed)
        self.definition_editor.edit_modified(False)

    def _build_inputs(self,row):
        for child in row.winfo_children():child.pack_forget()
        ttk.Button(row,text='Choose captured layout assessment...',command=self.choose_source).pack(side='left',padx=4)
        ttk.Checkbutton(row,text='Reuse verified results',variable=self.reuse).pack(side='left')
        ttk.Button(row,text='3D replay...',command=self.replay).pack(side='left',padx=4)
        ttk.Checkbutton(self.content,text='I reviewed the captured mass, frames, loads, controller, actuator and force-provider assumptions.',variable=self.confirm).pack(anchor='w',pady=6)
        ttk.Label(self.content,text='Captured fixed-mass plant with declared loads, aircraft forces and actuator models. Review source coverage and numerical status before interpreting results.',wraplength=950).pack(anchor='w')

    def _build_editor(self):
        ttk.Button(self.content,text='Replace editor with attitude-controlled draft...',command=self.controlled_draft).pack(anchor='w')
        ttk.Button(self.content,text='Replace editor with uniform-air drag draft...',command=self.drag_draft).pack(anchor='w')
        ttk.Button(self.content,text='Replace editor with installed-engine draft...',command=self.propulsion_draft).pack(anchor='w')
        ttk.Button(self.content,text='Replace editor with lift/drag and engine draft...',command=self.aircraft_draft).pack(anchor='w')
        ttk.Button(self.content,text='Replace editor with lift/drag/pitch moment draft...',command=self.pitch_moment_draft).pack(anchor='w')
        ttk.Button(self.content,text='Replace editor with three-axis moment draft...',command=self.three_axis_moment_draft).pack(anchor='w')
        ttk.Button(self.content,text='Replace editor with force-channel actuation draft...',command=self.force_actuated_draft).pack(anchor='w')
        ttk.Button(self.content,text='Replace editor with surface/TVC angle draft...',command=self.physical_draft).pack(anchor='w')
        io_row=ttk.Frame(self.content);io_row.pack(anchor='w')
        ttk.Button(io_row,text='Import trajectory JSON...',command=self.import_definition).pack(side='left')
        ttk.Button(io_row,text='Export trajectory JSON...',command=self.export_definition).pack(side='left')
        ttk.Button(io_row,text='Preview initial physical authority',command=self.preview_authority).pack(side='left')
        csv_row=ttk.Frame(self.content);csv_row.pack(anchor='w')
        ttk.Button(csv_row,text='Import polar CSV...',command=self.import_polar_csv).pack(side='left')
        ttk.Button(csv_row,text='Export polar CSV...',command=self.export_polar_csv).pack(side='left')
        self.definition_editor=ScrolledText(self.content,wrap='word',height=10);self.definition_editor.pack(fill='x',pady=5)
        self.definition_editor.insert('1.0',json.dumps(draft_point_load_definition(),indent=2))

    def _signature(self):
        return json.dumps([self.source_capture, parse_json(self.definition_editor.get('1.0','end'))], sort_keys=True, allow_nan=False)

    def _review_changed(self, *_):
        self._reviewed_inputs=None
        if self.confirm.get():
            try:self._reviewed_inputs=self._signature()
            except (ValueError,TypeError):pass

    def _definition_changed(self, _event=None):
        if self.definition_editor.edit_modified():
            try:same=self._signature()==self._reviewed_inputs
            except (ValueError,TypeError):same=False
            if not same:self.confirm.set(False)
            self.definition_editor.edit_modified(False)

    def physical_draft(self):
        if self.busy() or not self.can_write():return
        from .physical_actuation import draft_physical_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_physical_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Synthetic incremental surface and full constant-thrust gimbal. Review angle allocation, CG arms, tables, lag/rate/deadband and failed modes. Do not count the same engine twice.')

    def import_definition(self):
        if self.busy() or not self.can_write():return
        path=filedialog.askopenfilename(parent=self,title='Import reviewed trajectory',filetypes=[('JSON','*.json')])
        if not path:return
        try:
            from .phase5_cli import read_json
            d=validate_six_dof_definition(read_json(path))
            self.definition_editor.delete('1.0','end');self.definition_editor.insert('1.0',json.dumps(d,indent=2))
            self.confirm.set(False);self.message.set('Trajectory imported. Review the captured source and all model inputs before confirming.')
        except Exception as exc:self._error(exc)

    def export_definition(self):
        if self.busy() or not self.can_write():return
        try:
            from .phase5_cli import write_new_json
            d=validate_six_dof_definition(parse_json(self.definition_editor.get('1.0','end')))
            path=filedialog.asksaveasfilename(parent=self,title='Export trajectory to a new JSON file',defaultextension='.json',filetypes=[('JSON','*.json')])
            if path:write_new_json(path,d);self.message.set('Trajectory definition exported; captured mass source remains separate.')
        except Exception as exc:self._error(exc)

    def preview_authority(self):
        if self.busy() or not self.can_write():return
        try:
            import numpy as np
            from .physical_actuation import AngleChannels, validate_physical_definition
            d=validate_physical_definition(parse_json(self.definition_editor.get('1.0','end')));channels=AngleChannels(d)
            y=np.array(d['initial_orientation_wxyz']+d['initial_body_rate_rad_s']+d['initial_cg_position_ned_m']+d['initial_velocity_ned_m_s'])
            report=channels.authority(y,channels.initial)
            self.summary.configure(state='normal');self.summary.delete('1.0','end');self.summary.insert('1.0',json.dumps(report,indent=2));self.summary.configure(state='disabled')
            self.directory=None
            self.message.set('Initial local moment derivative only. No simulation or measured authority/stability qualification. Preview clears the selected result.')
        except Exception as exc:self._error(exc)

    def controlled_draft(self):
        if self.busy() or not self.can_write():return
        from .controlled_trajectory import draft_controlled_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_controlled_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Controller draft replaces the editor. Review ideal CG torque/slew limits and exact-state feedback; attitude-only, no position/altitude control.')

    def drag_draft(self):
        if self.busy() or not self.can_write():return
        from .dynamic_forces import draft_drag_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_drag_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Drag draft replaces the editor. Review constant air density, wind velocity toward NED, isotropic Cd*A and body arms from CG; controller is attitude-only.')

    def propulsion_draft(self):
        if self.busy() or not self.can_write():return
        from .aircraft_forces import draft_propulsion_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_propulsion_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Example engine draft replaces the editor. Review map provenance/coverage, altitude origin, body thrust direction and CG arm. Fuel flow does not change fixed mass.')

    def aircraft_draft(self):
        if self.busy() or not self.can_write():return
        from .aircraft_forces import draft_aircraft_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_aircraft_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Synthetic lift/drag and engine draft. Review polar source, reference area, alpha/speed/sideslip coverage, engine map and CG arms. No aircraft calibration or trim is implied.')

    def pitch_moment_draft(self):
        if self.busy() or not self.can_write():return
        from .aircraft_forces import draft_pitch_moment_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_pitch_moment_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Synthetic pitch-moment polar and engine draft. Review Cm source, chord, area, body axes, coverage and CG arm. No aircraft calibration or trim is implied.')

    def three_axis_moment_draft(self):
        if self.busy() or not self.can_write():return
        from .aircraft_forces import draft_three_axis_moment_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_three_axis_moment_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Synthetic roll/pitch/yaw alpha-only polar. Review Cl_roll/Cm/Cn_yaw, span/chord/area, axes and coverage. No stability derivatives or trim are inferred.')

    def _polar_draft(self):
        from .point_polar_csv import provider_ids
        d=parse_json(self.definition_editor.get('1.0','end'))
        ids=provider_ids(d)
        if not ids:raise ValueError('Choose a schema-6 through 10 point-polar draft or declare a supported provider first')
        identifier=ids[0] if len(ids)==1 else simpledialog.askstring('Polar provider', 'Enter provider id: '+', '.join(ids),parent=self)
        return d,identifier

    def force_actuated_draft(self):
        if self.busy() or not self.can_write():return
        from .force_actuation import draft_force_actuated_trajectory_definition
        self.definition_editor.delete('1.0','end')
        self.definition_editor.insert('1.0',json.dumps(draft_force_actuated_trajectory_definition(),indent=2))
        self.confirm.set(False)
        self.message.set('Synthetic force pair with pitch authority only. Review allocation, fixed body directions, CG arms, signed force limits and slew. Controller forces also affect translation.')

    def import_polar_csv(self):
        if self.busy() or not self.can_write():return
        try:
            from .point_polar_csv import read_polar_csv
            d,identifier=self._polar_draft()
            if identifier is None:return
            path=filedialog.askopenfilename(parent=self,title='Import supplied polar coefficient table',filetypes=[('CSV table','*.csv')])
            if not path:return
            updated=read_polar_csv(d,identifier,path)
            self.definition_editor.delete('1.0','end')
            self.definition_editor.insert('1.0',json.dumps(updated,indent=2))
            self.confirm.set(False)
            self.message.set('Supplied coefficients imported with file checksum. Review source, area, span/chord and all supplied moments, speed/sideslip limits and force assumptions before confirming. No run was started.')
        except Exception as exc:self._error(exc)

    def export_polar_csv(self):
        if self.busy() or not self.can_write():return
        try:
            from .point_polar_csv import export_polar_csv
            from pathlib import Path
            d,identifier=self._polar_draft()
            if identifier is None:return
            payload=export_polar_csv(d,identifier)
            path=filedialog.asksaveasfilename(parent=self,title='Export coefficients to a new CSV file',defaultextension='.csv',filetypes=[('CSV table','*.csv')])
            if not path:return
            with Path(path).open('x',encoding='utf-8',newline='') as stream:stream.write(payload)
            self.message.set('Coefficient CSV exported. Keep the trajectory JSON for source, reference area, axes, coverage and CG arm metadata.')
        except Exception as exc:self._error(exc)

    def run(self):
        if self.busy() or not self.can_write():return
        try:
            if self.source_capture is None:raise ValueError('Choose a captured layout source first')
            d=validate_six_dof_definition(parse_json(self.definition_editor.get('1.0','end')))
            from .tvc_assessment import verify_mass_source
            if verify_mass_source(self.source_capture)['request']['project_id']!=self.get_project_identity():
                raise ValueError('Captured source belongs to a different project')
            if not self.confirm.get() or self._signature()!=self._reviewed_inputs:
                self.confirm.set(False);raise ValueError('Review and confirm the current trajectory inputs')
            self.job=self.workspace.submit_six_dof(self.source_capture,d,confirmed=self.confirm.get(),use_cache=self.reuse.get())
            self.message.set('Integrating captured CG trajectory and full-inertia rotation; live design edits do not alter these inputs.');self._poll()
        except Exception as exc:self._error(exc)

    def _display(self,directory):
        super()._display(directory);self.message.set('Captured 6-DOF evidence verified. Review numerical status and source screening separately; history is not current-input freshness.')

    def replay(self):
        if self.busy() or not self.can_write() or self.directory is None:return
        try:
            from .six_dof_replay import SixDOFReplay
            window=SixDOFReplay(self,self.read_run(self.directory));self.replay_windows.append(window)
        except Exception as exc:self._error(exc)

    def close(self):
        super().close()
        for window in self.replay_windows:
            try:
                if window.winfo_exists():window.destroy()
            except tk.TclError:pass
        self.replay_windows=[]
