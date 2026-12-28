"""Explicit prepared-model / engine-check ownership; never flight, SITL or viewer launch."""
import json
from queue import Queue, Full, Empty
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk, messagebox

from .project_mutations import project_action
from .redpoint_preparation import RedpointScenarioPreparation, RedpointDemoScenario


def _execute(session, cancel, output, progress, mode):
    # Only thread-safe queues and plain session state cross the UI boundary.
    def update(value):
        if type(value) is not dict: return
        phase = value.get('phase', 'working')
        if type(phase) is not str: phase = 'working'
        item = (phase[:64], value.get('cleanup_pending') is True)
        try: progress.put_nowait(item)
        except Full: pass
    try:
        result = session.verify_registration(cancel) if mode == 'register' else session.execute(cancel, on_progress=update)
        output.put((True, result))
    except Exception as exc: output.put((False, type(exc).__name__))


class RedpointPreparationPanel:
    def __init__(self, workbench, parent):
        self.workbench = workbench
        self.frame = ttk.Frame(parent, padding=4)
        self.closed = False
        self._thread = self._cancel = self._session = self._poll_id = None
        self._serial = 0; self._selection = None; self._poll_failed = False
        entry = ttk.Frame(self.frame); entry.pack(fill='x')
        self.demo_button = ttk.Button(entry, text='Create demo scenario', command=self.new_redpoint_demo_scenario)
        self.demo_button.pack(side='left', pady=(0,4))
        ttk.Label(entry, text='Demonstration data only, not your aircraft or validated physics').pack(side='left', padx=8)
        row = ttk.Frame(self.frame); row.pack(fill='x')
        self.prepare_button = ttk.Button(row, text='Prepare scenario', command=self.prepare_redpoint_scenario)
        self.prepare_button.pack(side='left')
        self.engine_button = ttk.Button(row, text='Prepare + engine check', command=self.check_redpoint_engine)
        self.engine_button.pack(side='left', padx=5)
        self.register_button = ttk.Button(row, text='Register and save run', command=self.register_redpoint_run)
        self.register_button.pack(side='left', padx=5)
        self.cancel_button = ttk.Button(row, text='Cancel operation', command=self.cancel)
        self.cancel_button.pack(side='left', padx=5)
        self.detail = tk.Text(self.frame, wrap='word', state='disabled', height=5)
        self.detail.pack(fill='both', expand=True)
        self.show('Add a REDPOINT scenario JSON as a native reference, save and select it. Explicit operations create fresh evidence; no SITL, viewer, replay or flight starts.')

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
        self.show('Selection changed. Select an accepted REDPOINT scenario before preparing a new run.')

    @project_action
    def new_redpoint_demo_scenario(self, ticket):
        if self.running() or self.closed: return False
        try:
            plan = ticket.run(lambda: RedpointDemoScenario(self.workbench.workspace))
            serial = self._serial
            if not ticket.dialog(messagebox.askyesno, 'Create REDPOINT demo scenario',
                'Create the installed REDPOINT demonstration scenario at '+str(plan.destination)+' and save its reference in this SKYFALL project? '
                'This is estimated, unvalidated demo data, not your aircraft. No model generation, engine, viewer or flight starts.',
                parent=self.workbench.app.root): return False
            if serial != self._serial: return False
            ticket.check(); reference_id = plan.create_and_save()
            self.workbench.refresh()
            for row in self.workbench.table.get_children():
                if self.workbench.table.item(row,'text') == reference_id:
                    self.workbench.table.selection_set(row); break
            self.workbench.inspect_selected()
            self.show('Demo scenario saved and selected. Prepare it explicitly to test the workflow; replace demo assumptions with reviewed aircraft inputs before engineering use.')
            return True
        except (ValueError,OSError,ImportError,RuntimeError):
            self.show('Demo creation unavailable. Save the host and install compatible REDPOINT. Any created file is preserved; reopen the saved host if save acknowledgement is uncertain.')
            return False

    @project_action
    def prepare_redpoint_scenario(self, ticket):
        return self._begin(ticket, 'prepare')

    @project_action
    def check_redpoint_engine(self, ticket):
        return self._begin(ticket, 'engine-check')

    def _begin(self, ticket, operation):
        if self.running() or self.closed: return False
        try:
            ref = self.workbench.selected_reference()
            if ref is None: raise ValueError('No reference')
            session = ticket.run(lambda: RedpointScenarioPreparation(self.workbench.workspace, ref.id, operation))
            serial = self._serial
            if not ticket.dialog(messagebox.askyesno, 'Prepare REDPOINT scenario',
                'Create fresh operation evidence at '+str(session.directory)+'?\n'
                'Operation: '+operation+'. A pinned, contained native Python worker prepares the model; '
                'engine-check additionally runs a fixed short JSBSim check. No saved command is executed; '
                'no SITL, viewer, flight or physics qualification. Source files remain unchanged. '
                'Runtime capture can take time. Cancellation waits for confirmed owned-process cleanup.',
                parent=self.workbench.app.root): return False
            current = self.workbench.selected_reference()
            if serial != self._serial or current is None or current.id != session.reference_id: return False
            ticket.check()
            return self._launch(session, 'execute')
        except (ValueError, OSError, ImportError, RuntimeError):
            self.show('Preparation unavailable. Save the host and select an accepted scenario; install the compatible REDPOINT owned-operation runtime. Retained partial evidence is not a completed run.')
            return False

    def _launch(self, session, mode):
        if self._session is not None and self._session is not session: self._session.revoke()
        self._session = self._active_session = session; self._mode = mode
        self._serial += 1; self._active_serial = self._serial
        self._workspace = self.workbench.workspace; self._workbench_frame = self.workbench.frame
        self._cancel = Event(); self._output = Queue(maxsize=1); self._progress = Queue(maxsize=16); self._poll_failed = False
        self._thread = Thread(target=_execute, args=(session,self._cancel,self._output,self._progress,mode),
            daemon=False, name='skyfall-redpoint-'+mode)
        try:
            self._thread.start()
            self.show('Verifying all completed outputs before registration and save.' if mode=='register' else
                'Preparing fresh REDPOINT evidence. Runtime admission and owned cleanup must finish before navigating.')
            self._poll_id = self.frame.after(50,self._poll)
        except Exception:
            self._cancel.set(); session.revoke(); self._poll_failed = True
            self.running(); raise
        return True

    def _poll(self):
        self._poll_id = None
        if self._thread is None: return
        if self._thread.is_alive():
            latest = None
            for _ in range(16):
                try: latest = self._progress.get_nowait()
                except Empty: break
            if latest is not None and not self.closed and self._serial == self._active_serial:
                phase, pending = latest
                prefix = 'Waiting for confirmed cleanup' if pending or self._cancel.is_set() else 'REDPOINT operation'
                self.show(prefix+': '+phase+'. Navigation remains blocked until acknowledgement.')
            try: self._poll_id = self.frame.after(50, self._poll)
            except Exception:
                self._cancel.set(); self._active_session.revoke(); self._poll_failed = True
            return
        canceled = self._cancel.is_set()
        if canceled and self._mode == 'register' and self._session is not None:
            self._session.discard_registration()
        self._thread = self._cancel = None
        if (self.closed or canceled or self._serial != self._active_serial or self._session is None
                or self.workbench.workspace is not self._workspace or self.workbench.frame is not self._workbench_frame): return
        ref = self.workbench.selected_reference()
        if ref is None or ref.id != self._session.reference_id: return
        try: self._session.validate_delivery()
        except Exception:
            self.show('Saved source or selection changed. No delayed result was accepted; any created evidence remains preserved.'); return
        if self._output.empty(): self.show('Operation ended without a report. Do not treat retained files as completed.'); return
        success, result = self._output.get_nowait()
        if success and self._mode == 'register':
            try:
                # The prior explicit confirmation is bound to this exact session,
                # serial, host and source. No modal/event pumping occurs here.
                reference_id = getattr(self._session, 'operation_id', '')+'-run'
                self._session.register_and_save(result)
                self.workbench.refresh()
                self._select_registered_run(reference_id)
                self.show('Prepared run registered and host saved. Select it in REDPOINT run evidence. Engineering qualification remains not assessed.')
            except (ValueError, OSError, ImportError, RuntimeError):
                self.show('Registration refused. Evidence remains preserved; reopen the saved host if acknowledgement is uncertain.')
        elif success:
            self.show('REDPOINT OWNED OPERATION, NOT FLIGHT OR PHYSICS QUALIFICATION\n'+json.dumps(result, indent=2, allow_nan=False))
        else:
            self.show('Operation refused or unavailable ('+result+'). Any created evidence remains preserved, not registered or promoted.')

    def _select_registered_run(self, reference_id):
        table = getattr(self.workbench, 'table', None)
        if table is None: return
        for row in table.get_children():
            if table.item(row,'text') == reference_id:
                table.selection_set(row); self.workbench.inspect_selected()
                evidence = getattr(self.workbench,'redpoint_inspection_panel',None)
                if evidence is not None:
                    self.workbench.tabs.select(evidence.frame)
                    self.workbench._sync_workspace_view()
                    evidence.show('Prepared run registered. Click Inspect saved REDPOINT run to review captured model evidence. No flight or physical qualification has occurred.')
                self.workbench.report('REDPOINT prepared run registered and selected for explicit evidence review')
                break

    @project_action
    def register_redpoint_run(self, ticket):
        if self.running() or self.closed or self._session is None: return False
        session, serial = self._session, self._serial
        try:
            if not ticket.dialog(messagebox.askyesno, 'Register prepared REDPOINT run',
                'Reverify the completed output files, then save a REDPOINT run reference and unvalidated scenario-linked receipt in this unchanged SKYFALL project? '
                'This does not qualify the model or start a flight.', parent=self.workbench.app.root): return False
            ref = self.workbench.selected_reference()
            if self._session is not session or serial != self._serial or ref is None or ref.id != session.reference_id: return False
            ticket.check(); return self._launch(session, 'register')
        except (ValueError, OSError, ImportError, RuntimeError):
            self.show('Registration refused. Source and operation evidence remain preserved. Reopen the saved host if save acknowledgement is uncertain.')
            return False

    def cancel(self):
        if self._cancel is not None:
            self._cancel.set()
            if self._mode == 'register' and self._session is not None: self._session.discard_registration()
            self.show('Cancellation requested. Wait for confirmed owned-process cleanup before another action.')

    def can_close(self):
        if not self.running(): return True
        serial = self._serial
        if messagebox.askyesno('REDPOINT operation running', 'Cancel the owned operation? Wait for confirmed cleanup, then retry Home/Close.', parent=self.workbench.app.root) and serial == self._serial:
            self.cancel()
        return False

    def unmount(self):
        if self.running(): raise RuntimeError('Owned operation must acknowledge cleanup')
        self.closed = True; self._serial += 1
        if self._session is not None: self._session.revoke()
        if self._poll_id is not None: self.frame.after_cancel(self._poll_id)
        self._poll_id = None
