"""Historical Phase 6 comparisons using embedded source captures and shared jobs."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog,ttk

from .mass_sizing_ui import MassSizingPanel
from .performance_comparison import (PerformanceComparisonAdapter,capture_run,verify_capture,
                                    read_comparison_run,format_comparison)


class PerformanceComparisonPanel(MassSizingPanel):
    tab_name='Performance Comparisons'
    adapter_type=PerformanceComparisonAdapter
    read_run=staticmethod(read_comparison_run)
    format_report=staticmethod(format_comparison)
    show_inventory=False
    allow_feedback=False
    initial_message='Select two completed performance-case or mission captures. Differences describe their captured scenarios.'
    error_title='Performance comparison unavailable'

    def __init__(self,*args,**kwargs):
        self.left_capture=self.right_capture=None
        super().__init__(*args,**kwargs)
        def relabel(widget):
            for child in widget.winfo_children():
                if isinstance(child,ttk.Button) and child.cget('text')=='Check current inputs':
                    child.configure(text='Verify captured comparison')
                relabel(child)
        relabel(self)

    def _build_inputs(self,row):
        for child in row.winfo_children(): child.pack_forget()
        ttk.Button(row,text='Choose source A…',command=lambda:self.choose('left')).pack(side='left',padx=3)
        ttk.Button(row,text='Choose source B…',command=lambda:self.choose('right')).pack(side='left',padx=3)
        ttk.Checkbutton(row,text='Reuse verified results',variable=self.reuse).pack(side='left',padx=4)

    def _build_editor(self):
        self.sources_message=tk.StringVar(self,value='A: none selected\nB: none selected')
        self._labels={}
        ttk.Label(self,textvariable=self.sources_message,wraplength=650).pack(anchor='w',pady=5)
        ttk.Label(self,text='Sources are frozen when selected. The table below is the selected captured report; live design edits do not recalculate it. Deltas are B minus A.',wraplength=650).pack(anchor='w',pady=4)
        self.comparison_table=ttk.Treeview(self,columns=('a','b','conditions','status'),show='headings',height=5)
        for name,label,width in [('a','A row',160),('b','B row',160),('conditions','Conditions match',110),('status','Comparison',110)]:
            self.comparison_table.heading(name,text=label);self.comparison_table.column(name,width=width,minwidth=40,stretch=True)
        self.comparison_table.pack(fill='x')

    def choose(self,side):
        if not self.can_write(): return
        path=filedialog.askdirectory(title='Select completed capture '+('A' if side=='left' else 'B'),parent=self.winfo_toplevel())
        if path:
            try:self.set_source(side,path)
            except Exception as exc:self._error(exc)

    def set_source(self,side,path):
        if not self.can_write(): return False
        if side not in ('left','right'):raise ValueError('Select left or right source')
        capture=capture_run(path);details=verify_capture(capture)
        setattr(self,side+'_capture',capture)
        report=details['report']
        self._labels[side]=f"{report['configuration']['name']} | {details['request']['adapter_id']} | {report['screening_status']} | capture {details['request']['request_id']}"
        self.sources_message.set('A: '+self._labels.get('left','none selected')+'\nB: '+self._labels.get('right','none selected'))
        return True

    def _display(self,directory):
        details=self.read_run(directory);report=details['report']
        self.directory=Path(details['directory'])
        self.summary.configure(state='normal');self.summary.delete('1.0','end')
        self.summary.insert('1.0',self.format_report(report));self.summary.configure(state='disabled')
        self.comparison_table.delete(*self.comparison_table.get_children())
        for row in report['rows']:
            self.comparison_table.insert('','end',iid=row['id'],values=((row['left'] or {}).get('name','—'),
                (row['right'] or {}).get('name','—'),'—' if row['conditions_match'] is None else str(row['conditions_match']),row['comparison']))
        self.message.set('Captured comparison: '+report['comparison']+'. Source snapshots remain embedded and historical.')

    def run(self):
        if self.busy() or not self.can_write():return
        try:
            if self.left_capture is None or self.right_capture is None:raise ValueError('Select both source captures first')
            self.job=self.workspace.submit_performance_comparison(self.left_capture,self.right_capture,use_cache=self.reuse.get())
            self.message.set('Comparing verified embedded captures.');self._poll()
        except Exception as exc:self._error(exc)

    def compare(self):
        if self.directory is None:return
        try:
            self.read_run(self.directory)
            self.message.set('Embedded sources and comparison verified; live design freshness is separate.')
        except Exception as exc:self._error(exc)
