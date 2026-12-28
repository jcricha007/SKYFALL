"""Desktop captured rotational experiments over shared cancellable jobs."""
import json
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .tvc_assessment_ui import TVCAssessmentPanel
from .phase5_cli import parse_json
from .attitude_response import (AttitudeAdapter,draft_attitude_definition,validate_attitude_definition,
                               read_attitude_run,format_attitude)


class AttitudeResponsePanel(TVCAssessmentPanel):
    tab_name='Attitude Response'
    adapter_type=AttitudeAdapter
    read_run=staticmethod(read_attitude_run)
    format_report=staticmethod(format_attitude)
    initial_message='Choose a captured layout and prescribe net CG moments for a fixed-inertia rotational experiment.'
    error_title='Attitude response unavailable'

    def _build_inputs(self,row):
        for child in row.winfo_children():child.pack_forget()
        ttk.Button(row,text='Choose captured layout assessment…',command=self.choose_source).pack(side='left',padx=4)
        ttk.Checkbutton(row,text='Reuse verified results',variable=self.reuse).pack(side='left')
        ttk.Checkbutton(self,text='I reviewed layout completeness, fixed CG inertia, body axes, initial reference and prescribed net CG moments.',variable=self.confirm).pack(anchor='w',pady=6)
        ttk.Label(self,text='Full-tensor rotational response only. Prescribed moments are not actuator/TVC authority; numerical resolution is reported separately.',wraplength=950).pack(anchor='w')

    def _build_editor(self):
        self.definition_editor=ScrolledText(self,wrap='word',height=10)
        self.definition_editor.pack(fill='x',pady=5)
        self.definition_editor.insert('1.0',json.dumps(draft_attitude_definition(),indent=2))

    def run(self):
        if self.busy() or not self.can_write():return
        try:
            if self.source_capture is None:raise ValueError('Choose a captured layout source first')
            definition=validate_attitude_definition(parse_json(self.definition_editor.get('1.0','end')))
            self.job=self.workspace.submit_attitude(self.source_capture,definition,confirmed=self.confirm.get(),use_cache=self.reuse.get())
            self.message.set('Integrating frozen full-tensor response with half-step checks; live design edits do not change the source.')
            self._poll()
        except Exception as exc:self._error(exc)

    def _display(self,directory):
        super()._display(directory)
        self.message.set('Captured rotational response verified. Review numerical status; historical evidence does not assert current design freshness.')

    def compare(self):
        if self.directory is None or self.busy() or not self.can_write():return
        try:
            self.read_run(self.directory)
            self.message.set('Captured source and rotational response verified. Historical evidence; current design freshness is not asserted.')
        except Exception as exc:self._error(exc)
