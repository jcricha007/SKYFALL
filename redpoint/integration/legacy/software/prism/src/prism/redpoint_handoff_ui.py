"""HELIX owns capture; REDPOINT owns the imported engineering workspace."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .redpoint_handoff import export_handoff, verify_receipt


from .scoped_ui import initialize_scope, inspection_kwargs, is_scoped, scoped_actions


@scoped_actions('export', 'check_receipt')
class RedpointHandoffPanel(ttk.Frame):
    def __init__(self, notebook, *, get_project, get_path, get_configuration, can_write, resource_access=None, artifact_prefix=''):
        initialize_scope(self, resource_access, artifact_prefix)
        super().__init__(notebook, padding=18)
        notebook.add(self, text='REDPOINT Handoff')
        self.get_project, self.get_path = get_project, get_path
        self.get_configuration, self.can_write = get_configuration, can_write
        if is_scoped(self):
            self.can_write = lambda: False
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future = self._poll_id = self.handoff = None
        self.message = tk.StringVar(self, value='Export a frozen design, solver inputs and saved evidence to REDPOINT.')
        ttk.Label(self, text='Design in HELIX. Simulate in REDPOINT.', font=('TkDefaultFont', 16, 'bold')).pack(anchor='w')
        ttk.Label(self, text='All configurations, the screening pipeline, captured studies, mass layouts and baseline '
            'configuration files travel together. Source projects remain unchanged. REDPOINT returns a receipt '
            'for the exact handoff. Import does not qualify a model or alter the native flight scenario.',
            wraplength=850, justify='left').pack(anchor='w', pady=14)
        ttk.Button(self, text='Export handoff…', command=self.export).pack(anchor='w', pady=5)
        ttk.Button(self, text='Check REDPOINT receipt…', command=self.check_receipt).pack(anchor='w', pady=5)
        ttk.Label(self, textvariable=self.message, wraplength=850, justify='left').pack(anchor='w', pady=14)
        ttk.Label(self, text='In REDPOINT: Engineering → Receive HELIX handoff. '
            'Open Mission Profile to edit flight conditions, acceleration, dwell, hold and fuel limits. '
            'Mission authoring and Internal Simulation live in REDPOINT. HELIX keeps the legacy snapshot and saved results. '
            'Receiving a new handoff creates a new workspace; it does not overwrite an existing REDPOINT profile.', wraplength=850).pack(anchor='w')

    def busy(self):
        return self.future is not None

    def export(self):
        if self.busy() or not self.can_write():
            return
        try:
            if not self.get_path():
                raise ValueError('Save the HELIX project first')
            parent = filedialog.askdirectory(parent=self.winfo_toplevel(), title='Choose handoff parent folder')
            if not parent:
                return
            destination = Path(parent) / ('redpoint-handoff-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
            captured = deepcopy(self.get_project())
            self.future = self.executor.submit(export_handoff, captured, self.get_path(), destination,
                                               configuration=self.get_configuration())
            self.message.set('Capturing solver inputs and saved evidence…')
            self._poll_id = self.after(100, self.poll)
        except (ValueError, OSError) as exc:
            messagebox.showerror('Handoff unavailable', str(exc), parent=self.winfo_toplevel())

    def poll(self):
        self._poll_id = None
        if not self.future.done():
            self._poll_id = self.after(100, self.poll)
            return
        try:
            self.handoff = self.future.result()
            self.message.set('Handoff exported: ' + str(self.handoff) + '\nOpen this handoff.json from REDPOINT Engineering.')
        except Exception as exc:
            self.message.set('Handoff failed: ' + str(exc))
        finally:
            self.future = None

    def check_receipt(self):
        if self.busy():
            return
        handoff = self.handoff or filedialog.askopenfilename(parent=self.winfo_toplevel(), title='Choose exported handoff.json')
        if not handoff:
            return
        path = filedialog.askopenfilename(parent=self.winfo_toplevel(), title='Choose REDPOINT receipt.json')
        if not path:
            return
        try:
            result = verify_receipt(handoff, path)
            self.message.set('REDPOINT received this exact handoff for ' + result['configuration']['name'] + '. Physics qualification is unchanged.')
        except (ValueError, OSError, KeyError) as exc:
            messagebox.showerror('Receipt mismatch', str(exc), parent=self.winfo_toplevel())

    def close(self):
        if self.busy():
            return
        if self._poll_id:
            self.after_cancel(self._poll_id)
            self._poll_id = None
        self.executor.shutdown(wait=False)
