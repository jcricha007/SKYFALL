"""Mass and sizing desktop controls over the existing job and archive services."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

from .analysis_history import analysis_history, archive_analysis, saved_analysis
from .mass_sizing import read_sizing_run, format_assessment, MassSizingAdapter


class MassSizingPanel(ttk.Frame):
    tab_name = 'Mass & Sizing'
    adapter_type = MassSizingAdapter
    read_run = staticmethod(read_sizing_run)
    format_report = staticmethod(format_assessment)
    show_inventory = True
    allow_feedback = True
    initial_message = 'Capture mass, solved wing area and installed static thrust without changing the aircraft.'
    error_title = 'Mass and sizing unavailable'

    def __init__(self, notebook, *, workspace, get_project, get_path, set_project, can_write):
        super().__init__(notebook, padding=10)
        notebook.add(self, text=self.tab_name)
        self.workspace, self.get_project, self.get_path = workspace, get_project, get_path
        self.set_project, self.can_write = set_project, can_write
        self.configuration = tk.StringVar(self, value='baseline')
        self.basis = tk.StringVar(self, value='design')
        self.confirm = tk.BooleanVar(self, value=False)
        self.reuse = tk.BooleanVar(self, value=True)
        self.saved = tk.StringVar(self)
        self.message = tk.StringVar(self, value=self.initial_message)
        self.directory = self.job = None
        self._poll_id = None
        self._choices = {}
        self.content = self
        if getattr(self, 'scroll_controls', False):
            canvas = tk.Canvas(self, highlightthickness=0)
            scroll = ttk.Scrollbar(self, command=canvas.yview); scroll.pack(side='right', fill='y')
            canvas.pack(fill='both', expand=True); canvas.configure(yscrollcommand=scroll.set)
            self.content = ttk.Frame(canvas)
            item = canvas.create_window((0, 0), window=self.content, anchor='nw')
            self.content.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
            canvas.bind('<Configure>', lambda e: canvas.itemconfigure(item, width=e.width))
        row = ttk.Frame(self.content); row.pack(fill='x')
        ttk.Label(row, text='Configuration:').pack(side='left')
        self.configuration_picker = ttk.Combobox(row, textvariable=self.configuration, state='readonly', width=23)
        self.configuration_picker.pack(side='left', padx=4)
        self._build_inputs(row)
        self._build_editor()
        row = ttk.Frame(self.content); row.pack(fill='x', pady=5)
        actions = [(getattr(self,'run_label','Run captured assessment'), self.run), ('Cancel', self.cancel), ('Open run folder…', self.open),
                   ('Retain with project', self.retain), ('Check current inputs', self.compare)]
        if self.allow_feedback:
            actions.append(('Review design mass…', self.review_feedback))
        columns=getattr(self,'action_columns',3)
        for index, (label, command) in enumerate(actions):
            row.columnconfigure(index % columns, weight=1)
            ttk.Button(row, text=label, command=command).grid(row=index // columns, column=index % columns, sticky='ew', padx=3, pady=2)
        row = ttk.Frame(self.content); row.pack(fill='x', pady=4)
        row.columnconfigure(1, weight=1)
        ttk.Label(row, text='Saved assessments:').grid(row=0, column=0, sticky='w')
        self.saved_picker = ttk.Combobox(row, textvariable=self.saved, state='readonly', width=25)
        self.saved_picker.grid(row=0, column=1, sticky='ew', padx=4)
        compact=getattr(self,'scroll_controls',False)
        ttk.Button(row, text='Open saved', command=self.open_saved).grid(row=1 if compact else 0, column=0 if compact else 2)
        ttk.Button(row, text='Refresh', command=self.refresh_saved).grid(row=1 if compact else 0, column=1 if compact else 3, padx=3)
        ttk.Label(self.content, textvariable=self.message, wraplength=350 if getattr(self,'scroll_controls',False) else 950).pack(anchor='w', pady=5)
        self.summary = ScrolledText(self.content, wrap='word', height=19 if self.show_inventory else 12); self.summary.pack(fill='both', expand=True)
        self.summary.configure(state='disabled')
        self.ledger = None
        if self.show_inventory:
            self.ledger = ttk.Treeview(self.content, columns=('slot', 'name', 'mass'), show='headings', height=5)
            for key,label,width in [('slot','Physical slot',190),('name','Component',260),('mass','Assigned mass [kg]',150)]:
                self.ledger.heading(key,text=label);self.ledger.column(key,width=width)
            self.ledger.pack(fill='x', pady=4)
        self.bind('<Destroy>', self._destroyed, add='+')

    def review_feedback(self):
        from .design_feedback_ui import open_feedback_review
        return open_feedback_review(self)

    def _build_inputs(self, row):
        ttk.Label(row, text='Mass basis:').pack(side='left')
        ttk.Combobox(row, textvariable=self.basis, values=('design', 'layout'), state='readonly', width=12).pack(side='left', padx=4)
        ttk.Checkbutton(row, text='Reuse verified results', variable=self.reuse).pack(side='left', padx=4)
        ttk.Checkbutton(self, text='For layout mass: I confirm body axes (X forward, Y right, Z down), SI units and PRISM nose origin.',
                        variable=self.confirm).pack(anchor='w', pady=5)
        ttk.Label(self, text='To change the captured layout, use Import CoM Layout in PRISM and export a new handoff. The assessment reads the selected configuration.', wraplength=950).pack(anchor='w')

    def _build_editor(self): pass

    def _refresh_editor(self): pass

    def _destroyed(self, event):
        if event.widget is self: self.close()

    def busy(self): return self.job is not None and (not self.job.done() or self._poll_id is not None)

    def _error(self, exc): messagebox.showerror(self.error_title, str(exc), parent=self.winfo_toplevel())

    def _display(self, directory):
        details = self.read_run(directory)
        self.directory = Path(details['directory'])
        self.summary.configure(state='normal');self.summary.delete('1.0','end')
        self.summary.insert('1.0', self.format_report(details['report']));self.summary.configure(state='disabled')
        if self.ledger is not None:
            for item in self.ledger.get_children(): self.ledger.delete(item)
            for row in details['report']['mass_inventory']['entries']:
                self.ledger.insert('', 'end', values=(row['slot'], row['name'], 'unknown' if row['mass_kg'] is None else f"{row['mass_kg']:.6g}"))
        self.message.set(f"Captured assessment: {details['report']['screening_status']}. Current input match has not been checked.")

    def run(self):
        if self.busy() or not self.can_write(): return
        try:
            self.job = self.workspace.submit_sizing(self.get_project(), configuration=self.configuration.get(),
                mass_basis=self.basis.get(), confirm_layout_body_frame=self.basis.get() == 'layout' and self.confirm.get(), use_cache=self.reuse.get())
            self.message.set('Running captured assessment; later edits cannot change its inputs.')
            self._poll()
        except Exception as exc: self._error(exc)

    def _poll(self):
        self._poll_id = None
        if self.busy(): self._poll_id = self.after(100, self._poll)
        elif self.job is not None:
            state = self.job.snapshot()
            if state['status'] == 'succeeded':
                try:
                    self._display(self.job.directory)
                    self.message.set(f"Assessment complete; cache {'reused' if state['cache_hit'] else 'not reused'}. Screening margins are shown separately.")
                except Exception as exc: self._error(exc)
            else: self.message.set('Assessment ' + state['status'] + '. Previous report stays selected; inspect diagnostics in Background Jobs.')

    def cancel(self):
        if self.job is not None: self.job.cancel()

    def close(self):
        if self._poll_id is not None:
            self.after_cancel(self._poll_id);self._poll_id = None

    def open(self):
        if self.busy() or not self.can_write(): return
        path = filedialog.askdirectory(title='Open an assessment run or retained archive folder', parent=self.winfo_toplevel())
        if path:
            try: self._display(path)
            except Exception as exc: self._error(exc)

    def retain(self):
        if self.busy() or self.directory is None or not self.can_write(): return
        if self.get_path() is None:
            messagebox.showinfo('Save project first', 'Save the project before retaining an assessment.', parent=self.winfo_toplevel());return
        try:
            self.read_run(self.directory)
            project, identifier = archive_analysis(self.get_project(), self.get_path(), self.directory)
            self.set_project(project, status=self.tab_name + ' assessment retained')
            self.refresh_saved()
            self.saved.set(next(k for k,v in self._choices.items() if v == identifier))
        except Exception as exc: self._error(exc)

    def refresh_saved(self):
        try:
            names = [item['name'] for item in self.get_project()['design_configurations']['items']]
            self.configuration_picker.configure(values=names)
            if self.configuration.get() not in names: self.configuration.set('baseline')
            self._refresh_editor()
            self._choices = {}
            if self.get_path() is not None:
                for item in analysis_history(self.get_project(), self.get_path()):
                    if item.get('adapter_id') == self.adapter_type.capabilities.id:
                        label = f"{item['captured_configuration']} — {item['comparison']} [{item['reference_id']}]"
                        self._choices[label] = item['reference_id']
            self.saved_picker.configure(values=list(self._choices))
            if self.saved.get() not in self._choices: self.saved.set('')
        except Exception as exc: self.message.set('Saved assessment history unavailable: ' + str(exc))

    def open_saved(self):
        identifier = self._choices.get(self.saved.get())
        if not identifier or self.busy() or not self.can_write(): return
        try:
            details = saved_analysis(self.get_project(), self.get_path(), identifier)
            self._display(details['directory'])
            self.message.set('Saved assessment; current inputs: ' + details['comparison'])
        except Exception as exc: self._error(exc)

    def compare(self):
        if self.directory is None or self.busy() or not self.can_write(): return
        try:
            from .analysis_contracts import AnalysisRequest
            from .analysis_history import compare_request
            details = self.read_run(self.directory)
            match = compare_request(AnalysisRequest.from_document(details['request']), self.get_project())
            self.message.set('Current input comparison: ' + match + '. Captured assessment is unchanged.')
        except Exception as exc: self._error(exc)

