"""Captured layout/TVC controls, with no edits applied to the live aircraft."""
import json
from tkinter import ttk, filedialog
from tkinter.scrolledtext import ScrolledText

from .mass_sizing_ui import MassSizingPanel
from .phase5_cli import parse_json
from .tvc_assessment import (TVCAdapter, capture_mass_source, verify_mass_source,
    draft_tvc_definition, validate_definition, read_tvc_run, format_tvc)


class TVCAssessmentPanel(MassSizingPanel):
    tab_name='TVC Screening'
    adapter_type=TVCAdapter
    read_run=staticmethod(read_tvc_run)
    format_report=staticmethod(format_tvc)
    show_inventory=False
    allow_feedback=False
    initial_message='Choose a captured layout Mass & Sizing run, review TVC assumptions, then run a frozen assessment.'
    error_title='TVC screening unavailable'

    def __init__(self,*a,**kw):
        self.source_capture=None
        super().__init__(*a,**kw)
        for frame in self.winfo_children():
            for child in frame.winfo_children():
                if isinstance(child,ttk.Button) and child.cget('text')=='Check current inputs':
                    child.configure(text='Verify captured assessment')

    def _build_inputs(self,row):
        for child in row.winfo_children():child.pack_forget()
        ttk.Button(row,text='Choose captured layout assessment…',command=self.choose_source).pack(side='left',padx=4)
        ttk.Checkbutton(row,text='Reuse verified results',variable=self.reuse).pack(side='left')
        ttk.Checkbutton(self,text='I reviewed layout completeness, CG/body axes, the gimbal as vane-force point, single-engine plume and TVC assumptions.',variable=self.confirm).pack(anchor='w',pady=6)
        ttk.Label(self,text='Existing model 2: free-body, scalar-axis rest-to-rest screening. Coupled/offset/multiple-engine cases remain explicit. No design feedback.',wraplength=950).pack(anchor='w')

    def _build_editor(self):
        self.definition_editor=ScrolledText(self,wrap='word',height=10)
        self.definition_editor.pack(fill='x',pady=5)
        self.definition_editor.insert('1.0',json.dumps(draft_tvc_definition(),indent=2))

    def set_source(self,directory):
        capture=capture_mass_source(directory);details=verify_mass_source(capture)
        if details['report']['mass_basis']!='layout':raise ValueError('Choose a Mass & Sizing run with layout mass, CG and intrinsic inertia')
        if details['request']['project_id']!=self.get_project()['engineering']['project_id']:raise ValueError('Captured mass source belongs to a different project')
        self.source_capture=capture;self.confirm.set(False)
        self.message.set('Selected frozen layout: '+details['report']['configuration']['name']+' ['+details['request']['request_id']+']; review the definition and confirm.')

    def choose_source(self):
        if self.busy() or not self.can_write():return
        path=filedialog.askdirectory(parent=self.winfo_toplevel(),title='Choose a captured layout Mass & Sizing run or archive')
        if path:
            try:self.set_source(path)
            except Exception as exc:self._error(exc)

    def run(self):
        if self.busy() or not self.can_write():return
        try:
            if self.source_capture is None:raise ValueError('Choose a captured layout source first')
            definition=validate_definition(parse_json(self.definition_editor.get('1.0','end')))
            self.job=self.workspace.submit_tvc(self.source_capture,definition,confirmed=self.confirm.get(),use_cache=self.reuse.get())
            self.message.set('Running captured TVC screening; live design edits do not change its source.')
            self._poll()
        except Exception as exc:self._error(exc)

    def compare(self):
        if self.directory is None or self.busy() or not self.can_write():return
        try:self.read_run(self.directory);self.message.set('Captured source and TVC report verified. Historical evidence; current design freshness is not asserted.')
        except Exception as exc:self._error(exc)
