"""Responsive explicit REDPOINT saved-run inspection; never flight/replay launch."""
import json
from pathlib import PurePosixPath
from queue import Queue
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk, messagebox

from .project_mutations import project_action
from .redpoint_inspection import RedpointRunInspection
from .redpoint_reference import RedpointReferenceInspection


def _read(session, cancel, output):
    # No Tk object or closure is retained by the worker.
    try: output.put((True, session.inspect_run(cancel)))
    except Exception as exc: output.put((False, type(exc).__name__))


class RedpointEvidencePanel:
    def __init__(self, workbench, parent):
        self.workbench = workbench
        self.frame = ttk.Frame(parent, padding=4)
        self.closed = False
        self._thread = self._cancel = self._session = self._poll_id = None
        self._serial = 0; self._selection = None; self._poll_failed = False
        row = ttk.Frame(self.frame); row.pack(fill='x')
        self.inspect_button = ttk.Button(row, text='Inspect saved REDPOINT evidence', command=self.inspect_redpoint_run)
        self.inspect_button.pack(side='left')
        self.cancel_button = ttk.Button(row, text='Cancel inspection', command=self.cancel)
        self.cancel_button.pack(side='left', padx=5)
        self.detail = tk.Text(self.frame, wrap='word', state='disabled', height=5)
        self.detail.pack(fill='both', expand=True)
        self.show('Add a stopped run.json or Cayley reference.json as a REDPOINT native reference, save, select it, and inspect explicitly. Cayley recordings remain reference-only. No flight or replay starts.')

    def show(self, text):
        if self.closed: return
        self.detail.configure(state='normal'); self.detail.delete('1.0', 'end')
        self.detail.insert('1.0', text); self.detail.configure(state='disabled')

    def running(self):
        if self._poll_failed and self._thread is not None and not self._thread.is_alive():
            self._thread = self._cancel = None; self._poll_failed = False
        return self._thread is not None

    def selection_changed(self, reference):
        scope = self.workbench.workspace.scope_snapshot()
        key = (id(self.workbench.workspace), scope[0], getattr(reference, 'id', None))
        if key == self._selection: return
        self._selection = key; self._serial += 1
        if self._cancel is not None: self._cancel.set()
        if self._session is not None: self._session.revoke()
        self._session = None
        self.show('Selection changed. Inspect an explicitly accepted stopped REDPOINT run.')

    @project_action
    def inspect_redpoint_run(self, ticket):
        if self.running() or self.closed: return False
        try:
            ref = self.workbench.selected_reference()
            if ref is None: raise ValueError('No reference')
            inspection = RedpointReferenceInspection if PurePosixPath(getattr(ref, 'path', 'run.json')).name == 'reference.json' else RedpointRunInspection
            session = ticket.run(lambda: inspection(self.workbench.workspace, ref.id))
            serial = self._serial
            if not ticket.dialog(messagebox.askyesno, 'Read saved REDPOINT evidence',
                'Inspect the selected stopped run or reference recording? Cayley data stays reference-only. '
                'At most 16 MiB per evidence file; native capture permits 64 MiB plus up to 15 MiB of host/source rechecks. '
                'Reference inspection reads up to 92 MiB total including host/source rechecks and UI delivery. '
                '50,000 native trajectory rows or 36,000 reference samples. Cancellation and the 120-second deadline are cooperative. '
                'No simulation, viewer, replay, network, write or physics qualification.', parent=self.workbench.app.root): return False
            current = self.workbench.selected_reference()
            if serial != self._serial or current is None or current.id != session.reference_id: return False
            ticket.check()
            if self._session is not None: self._session.revoke()
            self._session = session; self._active_session = session
            self._serial += 1
            self._active_serial = self._serial
            self._workspace = self.workbench.workspace; self._workbench_frame = self.workbench.frame
            self._cancel = Event(); self._output = Queue(maxsize=1); self._poll_failed = False
            self._thread = Thread(target=_read, args=(session, self._cancel, self._output), daemon=True,
                name='skyfall-redpoint-evidence')
            try:
                self._thread.start()
                self.show('Inspecting saved bytes only. Waiting for bounded reads and parser checks.')
                self._poll_id = self.frame.after(50, self._poll)
            except Exception:
                self._cancel.set(); session.revoke(); self._poll_failed = True
                # A failed start has no live worker, but a scheduler failure may.
                self.running()
                raise
            return True
        except (ValueError, OSError, ImportError, RuntimeError):
            self.show('REDPOINT inspection unavailable. Save the host and select an accepted stopped run.json or reference.json; install compatible REDPOINT protocol 1 support.')
            return False

    def _poll(self):
        self._poll_id = None
        if self._thread is None: return
        if self._thread.is_alive():
            try: self._poll_id = self.frame.after(50, self._poll)
            except Exception:
                self._cancel.set(); self._active_session.revoke(); self._poll_failed = True
            return
        canceled = self._cancel.is_set()
        self._thread = self._cancel = None
        if (self.closed or self._serial != self._active_serial or self._session is None
                or self.workbench.workspace is not self._workspace or self.workbench.frame is not self._workbench_frame): return
        ref = self.workbench.selected_reference()
        if ref is None or ref.id != self._session.reference_id: return
        if canceled:
            self.show('Inspection canceled. You can inspect saved evidence again.')
            return
        try: self._session.validate_delivery()
        except Exception:
            self.show('Saved source or selection changed. No delayed report was accepted.'); return
        if self._output.empty(): self.show('Inspection ended without a report.'); return
        success, result = self._output.get_nowait()
        if success:
            heading = ('CAPTURED CAYLEY REFERENCE, NOT NATIVE FLIGHT OR PILOTING'
                       if isinstance(self._session, RedpointReferenceInspection) else 'CAPTURED REDPOINT RUN, NOT NEW FLIGHT OR PHYSICS QUALIFICATION')
            self.show(heading+'\n'+json.dumps(result, indent=2, allow_nan=False))
        else:
            self.show('Inspection refused or unavailable ('+result+'). Evidence was not promoted; check the saved run and documented limits.')

    def cancel(self):
        if self._cancel is not None:
            self._cancel.set(); self.show('Cancellation requested. Wait for the reader to acknowledge before another action.')

    def can_close(self):
        if not self.running(): return True
        serial = self._serial
        if messagebox.askyesno('REDPOINT inspection running', 'Cancel inspection? Wait for acknowledgement, then retry Home/Close.', parent=self.workbench.app.root) and serial == self._serial:
            self.cancel()
        return False

    def unmount(self):
        if self.running(): raise RuntimeError('Reader must acknowledge completion')
        self.closed = True; self._serial += 1
        if self._session is not None: self._session.revoke()
        if self._poll_id is not None: self.frame.after_cancel(self._poll_id)
        self._poll_id = None
