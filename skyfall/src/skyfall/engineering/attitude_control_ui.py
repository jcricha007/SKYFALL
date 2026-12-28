"""Captured control experiments through the shared desktop job lifecycle."""
import json
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .attitude_response_ui import AttitudeResponsePanel
from .phase5_cli import parse_json
from .attitude_control import ControlAdapter,draft_control_definition,validate_control_definition,read_control_run,format_control


class AttitudeControlPanel(AttitudeResponsePanel):
    tab_name='Attitude Control'
    adapter_type=ControlAdapter
    read_run=staticmethod(read_control_run)
    format_report=staticmethod(format_control)
    initial_message='Choose a captured layout and review the simulated controller and declared net CG torque limits.'
    error_title='Attitude control experiment unavailable'

    def _build_inputs(self,row):
        for child in row.winfo_children():child.pack_forget()
        ttk.Button(row,text='Choose captured layout assessment…',command=self.choose_source).pack(side='left',padx=4)
        ttk.Checkbutton(row,text='Reuse verified results',variable=self.reuse).pack(side='left')
        ttk.Checkbutton(self,text='I reviewed fixed inertia, exact-state feedback, stationary target, gains and assumed net CG torque/slew limits.',variable=self.confirm).pack(anchor='w',pady=6)
        ttk.Label(self,text='Simulation only. Controller sampling, numerical resolution and terminal tracking are separate. No vane allocation or flight-controller export.',wraplength=950).pack(anchor='w')

    def _build_editor(self):
        self.definition_editor=ScrolledText(self,wrap='word',height=10);self.definition_editor.pack(fill='x',pady=5)
        self.definition_editor.insert('1.0',json.dumps(draft_control_definition(),indent=2))

    def run(self):
        if self.busy() or not self.can_write():return
        try:
            if self.source_capture is None:raise ValueError('Choose a captured layout source first')
            d=validate_control_definition(parse_json(self.definition_editor.get('1.0','end')))
            self.job=self.workspace.submit_control(self.source_capture,d,confirmed=self.confirm.get(),use_cache=self.reuse.get())
            self.message.set('Simulating captured sampled feedback and torque ramps; no live design values are applied.')
            self._poll()
        except Exception as exc:self._error(exc)

    def _display(self,directory):
        super()._display(directory)
        self.message.set('Captured control experiment verified. Review numerical and terminal statuses separately; historical evidence is not current design freshness.')
