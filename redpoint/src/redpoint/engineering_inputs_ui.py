"""Review frozen engineering inputs without running solvers on the UI thread."""
from copy import deepcopy
import gc
import json
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .aircraft_definition import digest


def reviewed_candidate(current, base_digest, candidate, *, busy=False):
    """Apply only the exact reviewed candidate to the unchanged, idle scenario."""
    if busy:
        raise ValueError("Stop the active task/session before applying engineering inputs.")
    if candidate is None:
        raise ValueError("Import and review engineering inputs first.")
    if digest(current) != base_digest:
        raise ValueError("Scenario changed after review. Import again to review the new combination.")
    return deepcopy(candidate)


class EngineeringInputsEditor(ttk.Frame):
    def __init__(self, parent, get_scenario, set_scenario, is_busy=lambda: False):
        super().__init__(parent, padding=12)
        self.get_scenario, self.set_scenario, self.is_busy = get_scenario, set_scenario, is_busy
        self.candidate = None
        self.get_design=lambda:None
        self.review_design=None
        self.shared_document = lambda: None
        self.commit_link = None
        self.review_link = None
        self.solver_review = False
        self.base_digest = None
        self.generation = 0
        self.pending = False
        self.poll_token = None
        self.bind("<Destroy>", self._destroyed, add="+")
        self.status = tk.StringVar(self, value="Import a bundle to review its effects before applying.")
        ttk.Label(self, text="Engineering inputs", style="Section.TLabel").pack(anchor="w")
        ttk.Label(self, text="Supply mapped JSON inputs from CAD, aerodynamics or structures individually or together. "
                  "Only explicitly mapped native fields change rigid-body flight dynamics. "
                  "Missing data retain the baseline; structural evidence does not add flexible-body or aeroelastic dynamics. "
                  "Imported sources do not establish aircraft accuracy.", wraplength=900).pack(anchor="w", pady=8)
        row = ttk.Frame(self); row.pack(fill="x")
        self.import_button = ttk.Button(row, text="Import and review bundle...", command=self.load)
        self.import_button.pack(side="left", padx=(0, 8))
        self.apply_button = ttk.Button(row, text="Apply reviewed inputs", command=self.apply, state="disabled")
        self.apply_button.pack(side="left", padx=(0, 8))
        ttk.Button(row, text="Discard review", command=self.discard).pack(side="left")
        solver = ttk.Frame(self)
        solver.pack(fill="x", pady=(6, 0))
        self.solver_button = ttk.Button(solver, text="Review WHISPER / ANVIL…", command=self.solvers)
        self.solver_button.pack(side="left", padx=(0, 8))
        self.replace_mass = tk.BooleanVar(self, value=False)
        ttk.Checkbutton(solver, text="Use ANVIL mass in place of HELIX mass",
                        variable=self.replace_mass).pack(side="left")
        ttk.Label(self, textvariable=self.status, wraplength=900).pack(anchor="w", pady=8)
        host = ttk.Frame(self); host.pack(fill="both", expand=True)
        self.report = tk.Text(host, wrap="word", height=16, state="disabled")
        scroll = ttk.Scrollbar(host, command=self.report.yview)
        self.report.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y"); self.report.pack(fill="both", expand=True)

    def _destroyed(self, event):
        if event.widget is self and self.poll_token is not None:
            self.after_cancel(self.poll_token)
            self.poll_token = None

    def show_report(self, value):
        self.report.configure(state="normal")
        self.report.delete("1.0", "end")
        self.report.insert("1.0", value)
        self.report.configure(state="disabled")

    def discard(self):
        self.generation += 1
        self.candidate = None
        self.base_digest = None
        self.apply_button.configure(state="disabled")
        self.show_report("")
        self.status.set("Review discarded. The scenario was not changed.")

    def populate(self, scenario):
        self.discard()
        if scenario.get("engineering_inputs"):
            from .engineering_inputs import fidelity_report
            self.show_report(json.dumps(fidelity_report(scenario), indent=2, allow_nan=False))
            self.status.set("Applied input evidence. Save the scenario to retain this frozen configuration.")
        else:
            self.status.set("No engineering bundle applied. Import to review supported mappings and baseline fallbacks.")

    def load(self):
        if self.pending:
            return
        if self.is_busy():
            messagebox.showerror("Engineering inputs", "Stop the active task/session before importing engineering inputs.", parent=self)
            return
        path = filedialog.askopenfilename(parent=self, title="Review engineering input bundle",
                                         filetypes=[("Engineering bundle JSON", "*.json")])
        if path:
            self.review(path=path)

    def solvers(self):
        if self.pending or self.is_busy():
            return
        paths = filedialog.askopenfilenames(parent=self, title="Choose one or both reviewed solver mappings",
                                            filetypes=[("REDPOINT producer mappings", "*.json")])
        if paths:
            self.review(solvers=tuple(paths))

    def review(self, *, path=None, linked=False, solvers=()):
        if self.pending or self.is_busy():
            return
        from .helix_properties import identity
        document = self.shared_document() if linked or solvers else None
        replace_mass = self.replace_mass.get()
        try:
            scenario = deepcopy(self.get_scenario())
            design=deepcopy(self.get_design())
            base_digest = digest(scenario)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            messagebox.showerror("Engineering inputs", str(exc), parent=self)
            return
        self.discard()
        generation = self.generation
        result = queue.Queue(maxsize=1)
        self.pending = True
        self.import_button.configure(state="disabled")
        self.solver_button.configure(state="disabled")
        self.status.set("Compiling a review snapshot in the background. The active scenario is unchanged.")

        def work():
            try:
                from .engineering_inputs import compile_inputs, load_bundle, fidelity_report
                if solvers:
                    from .solver_review import review_solvers
                    if document and design != identity(document):
                        raise ValueError("Apply the current HELIX properties before reviewing solver results.")
                    candidate = review_solvers(scenario, design, solvers, replace_mass=replace_mass)
                elif linked:
                    from .helix_properties import review_helix
                    candidate = review_helix(scenario, document)
                else:
                    candidate = compile_inputs(scenario, load_bundle(path), **({'design': design} if design else {}))
                report = fidelity_report(candidate)
                if solvers:
                    inputs = candidate["engineering_inputs"]["bundle"]["inputs"]
                    report = dict(reviewed_solver_inputs={k: inputs[k] for k in ("aero", "structures") if k in inputs},
                                  **report)
                if linked:
                    cad = candidate['engineering_inputs']['bundle']['inputs']['cad']
                    report = dict(proposed_HELIX_properties=cad, **report)
                result.put((candidate, json.dumps(report, indent=2, allow_nan=False), None))
            except Exception as exc:
                result.put((None, None, str(exc)))

        def poll():
            if not self.winfo_exists():
                return
            try:
                candidate, report, error = result.get_nowait()
            except queue.Empty:
                self.poll_token = self.after(50, poll)
                return
            self.poll_token = None
            self.pending = False
            self.import_button.configure(state="normal")
            self.solver_button.configure(state="normal")
            if generation != self.generation:
                return
            if error:
                self.status.set("Import failed. The scenario was not changed.")
                messagebox.showerror("Engineering inputs", error, parent=self)
                return
            self.candidate, self.base_digest = candidate, base_digest
            self.review_design=design
            self.review_link = identity(document)
            self.solver_review = bool(solvers)
            self.review_replace_mass = replace_mass
            self.show_report(report)
            self.apply_button.configure(state="normal")
            self.status.set("Review mappings, sources and fallbacks below, then Apply. No live session is changed.")

        # Collect stale Tk wrapper cycles on the GUI thread before starting work.
        gc.collect()
        threading.Thread(target=work, daemon=True, name="redpoint-input-review").start()
        self.poll_token = self.after(50, poll)

    def apply(self):
        try:
            if self.get_design()!=self.review_design:raise ValueError('Project design changed after review. Import again.')
            candidate = reviewed_candidate(self.get_scenario(), self.base_digest, self.candidate, busy=self.is_busy())
            if self.solver_review and self.review_replace_mass != self.replace_mass.get():
                raise ValueError("Mass selection changed. Review the solver mappings again.")
            if self.review_link is not None:
                from .helix_properties import identity
                if identity(self.shared_document()) != self.review_link:
                    raise ValueError('HELIX changed after review. Review the current design again.')
                if not self.commit_link(candidate, self.review_link):
                    return
            else:
                self.set_scenario(candidate)
            self.replace_mass.set(False)
            self.populate(candidate)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            messagebox.showerror("Engineering inputs", str(exc), parent=self)
