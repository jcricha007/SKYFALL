"""SKYFALL engineering studies with an isolated HELIX design/evidence copy."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .prism_handoff import receive_handoff, digest
from .engineering.integrated.model import load_project, save_project
from .engineering.integrated.pipeline import PIPELINE, run_all, run_stage
from .engineering.workspace import ProjectWorkspace

PANELS = (
    ('mission_profile_ui', 'MissionProfilePanel'),
    ('flight_inputs_ui', 'FlightInputsPanel'),
    ('mass_sizing_ui', 'MassSizingPanel'), ('mass_cases_ui', 'MassCasesPanel'),
    ('propulsion_operating_ui', 'PropulsionCasesPanel'), ('performance_cases_ui', 'PerformanceCasesPanel'),
    ('mission_performance_ui', 'MissionPerformancePanel'), ('performance_comparison_ui', 'PerformanceComparisonPanel'),
    ('tvc_assessment_ui', 'TVCAssessmentPanel'), ('attitude_response_ui', 'AttitudeResponsePanel'),
    ('attitude_control_ui', 'AttitudeControlPanel'), ('six_dof_ui', 'SixDOFPanel'),
    ('actuation_study_ui', 'ActuationStudyPanel'),
)


def open_workspace(directory):
    root = Path(directory).expanduser().resolve()
    from .engineering.phase5_cli import read_json
    receipt = read_json(root / 'receipt.json')
    manifest = read_json(root / 'handoff.json')
    if (receipt.get('format') != 'redpoint-prism-receipt' or receipt.get('schema_version') != 1
            or receipt.get('status') != 'received' or receipt.get('handoff_id') != manifest['handoff_id']
            or receipt.get('handoff_sha256') != digest(root / 'handoff.json')
            or receipt.get('bundle_sha256') != digest(root / 'source.prismbundle')):
        raise ValueError('Workspace receipt/source checksums disagree')
    path = root / 'project/project.prism'
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError('Workspace project must remain inside its owning folder')
    project = load_project(path)
    if project['engineering']['project_id'] != receipt['project_id']:
        raise ValueError('Working project belongs to a different handoff')
    return path, project, receipt


class StudyBook(ttk.Frame):
    """Notebook-compatible vertical navigation for the transferred panels."""
    def __init__(self, parent):
        super().__init__(parent)
        self.pages = {}
        self.active = None
        self.nav = ttk.Treeview(self, show='tree', selectmode='browse', height=17)
        self.nav.column('#0', width=215, stretch=False)
        self.nav.pack(side='left', fill='y', padx=(0, 10))
        # Retained study editors have wide reviewed-input controls. Keep every
        # control reachable when the unified sidebar reduces available width.
        from .theme import BG
        content = ttk.Frame(self); content.pack(side='left', fill='both', expand=True)
        self.viewport = tk.Canvas(content, bg=BG, highlightthickness=0, width=640, height=300)
        horizontal = ttk.Scrollbar(content, orient='horizontal', command=self.viewport.xview)
        horizontal.pack(side='bottom', fill='x')
        vertical = ttk.Scrollbar(content, orient='vertical', command=self.viewport.yview)
        vertical.pack(side='right', fill='y')
        self.viewport.pack(fill='both', expand=True)
        self.viewport.configure(xscrollcommand=horizontal.set, yscrollcommand=vertical.set)
        self.host = ttk.Frame(self.viewport)
        self.slot = self.viewport.create_window(0, 0, window=self.host, anchor='nw')
        self.viewport.bind('<Configure>', self.layout)
        self.nav.bind('<<TreeviewSelect>>', lambda _: self.select(self.nav.selection()[0]) if self.nav.selection() else None)

    def add(self, child, **options):
        key = str(child)
        self.pages[key] = child
        self.nav.insert('', 'end', iid=key, text=options['text'])
        child.bind('<Configure>', self.layout, add='+')

    def layout(self, event=None):
        # Some legacy panels contain a canvas whose requested width excludes
        # its 950 px labels. Preserve that editor width inside the viewport.
        width = max(self.viewport.winfo_width(), 1020, self.active.winfo_reqwidth() if self.active else 0)
        height = max(1, self.viewport.winfo_height(), self.active.winfo_reqheight() if self.active else 0)
        self.viewport.itemconfigure(self.slot, width=width, height=height)
        self.viewport.configure(scrollregion=(0, 0, width, height))

    def select(self, child=None):
        if child is None:
            return str(self.active) if self.active else ''
        child = self.pages[str(child)]
        if self.active is child:
            return
        if self.active:
            self.active.pack_forget()
        self.active = child
        child.pack(in_=self.host, fill='both', expand=True)
        self.nav.selection_set(str(child))
        self.viewport.xview_moveto(0)
        self.viewport.yview_moveto(0)
        self.layout()


class EngineeringWindow:
    def __init__(self, parent=None, *, workspace=None, embedded=False):
        self.embedded = embedded
        self.root = ttk.Frame(parent) if embedded else tk.Toplevel(parent) if parent else tk.Tk()
        if not embedded:
            from .theme import apply_theme
            apply_theme(self.root)
            self.root.title('SKYFALL | Engineering studies')
            self.root.geometry('1450x940')
            self.root.minsize(1100, 700)
        self.workspace = self.project = self.project_path = self.book = None
        self.panels = []
        self.closed = self.closing = False
        self.future = self.poll_id = None
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.message = tk.StringVar(self.root, value='Receive a HELIX handoff to begin. Engineering studies retain their declared model limits.')
        bar = ttk.Frame(self.root, padding=14); bar.pack(fill='x')
        if not embedded:
            from .branding import window_logo
            self.brand_image = window_logo(self.root)
            if self.brand_image is not None:
                ttk.Label(bar, image=self.brand_image).pack(side='left', padx=(0, 10))
            title = 'ENGINEERING' if self.brand_image else 'SKYFALL / ENGINEERING'
            ttk.Label(bar, text=title, font=('TkDefaultFont', 18, 'bold')).pack(side='left')
        for label, action in [('Receive HELIX handoff…', self.receive), ('Open workspace…', self.choose_workspace), ('Save working copy', self.save)]:
            ttk.Button(bar, text=label, command=action).pack(side='left', padx=8)
        message = ttk.Label(self.root, textvariable=self.message, wraplength=900, padding=12)
        message.pack(fill='x')
        message.bind('<Configure>', lambda e: message.configure(wraplength=max(200, e.width - 24)))
        self.body = ttk.Frame(self.root, padding=12); self.body.pack(fill='both', expand=True)
        welcome = ttk.Frame(self.body, padding=(16, 6)); welcome.pack(fill='both', expand=True)
        ttk.Label(welcome, text='Design inputs. One simulation workspace.', style='Title.TLabel').pack(anchor='w', pady=(5, 4))
        ttk.Label(welcome, text='Receive a HELIX handoff to bring the aircraft configurations, calculations and saved evidence into SKYFALL.',
                  wraplength=760, style='Muted.TLabel').pack(anchor='w', pady=10)
        for heading, detail in (
                ('01   Receive', 'Choose handoff.json exported by HELIX. SKYFALL verifies the captured files and creates a working copy.'),
                ('02   Study', 'Screen the design, mass and inertia, propulsion, mission performance, controls and 6-DOF motion.'),
                ('03   Review', 'Retain and reopen results, replay trajectories and return the receipt to HELIX.')):
            ttk.Label(welcome, text=heading, style='Section.TLabel').pack(anchor='w', pady=(10, 4))
            ttk.Label(welcome, text=detail, wraplength=760, style='Muted.TLabel').pack(anchor='w')
        ttk.Label(welcome, text='Engineering results retain their model limits. They do not automatically replace the native flight model.',
                  wraplength=760, style='Muted.TLabel').pack(anchor='w', pady=12)
        self.welcome_evidence = ttk.Treeview(welcome, columns=('state', 'detail'), show='tree headings', height=4)
        self.welcome_evidence.heading('#0', text='Claim'); self.welcome_evidence.heading('state', text='State'); self.welcome_evidence.heading('detail', text='Evidence / limitation')
        self.welcome_evidence.column('#0', width=170); self.welcome_evidence.column('state', width=110); self.welcome_evidence.column('detail', width=650)
        self.welcome_evidence.pack(fill='x', pady=(4, 10))
        self.refresh_evidence(self.welcome_evidence, None)
        if not embedded: self.root.protocol('WM_DELETE_WINDOW', self.close)
        if workspace:
            self.load(workspace)

    def busy(self):
        return self.future is not None or (self.workspace is not None and not self.workspace.ready_to_close())

    def receive(self):
        if self.busy() or self.closing:
            return
        manifest = filedialog.askopenfilename(parent=self.root, title='Choose HELIX handoff.json', filetypes=[('Handoff', '*.json')])
        if not manifest:
            return
        parent = filedialog.askdirectory(parent=self.root, title='Choose SKYFALL workspace parent folder')
        if not parent:
            return
        target = Path(parent) / ('engineering-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        self.start_task(lambda: receive_handoff(manifest, target), lambda result: self.load(result['workspace']))

    def choose_workspace(self):
        if self.busy() or self.closing:
            return
        path = filedialog.askdirectory(parent=self.root, title='Choose received workspace (containing receipt.json)')
        if path:
            try:
                self.load(path)
            except (ValueError, OSError, KeyError) as exc:
                messagebox.showerror('Workspace unavailable', str(exc), parent=self.root)

    def load(self, directory):
        if self.busy() or self.closing:
            raise ValueError('Wait for the current study before switching workspaces')
        path, project, receipt = open_workspace(directory)
        for panel in self.panels:
            panel.close()
        if self.workspace:
            self.workspace.close()
        for child in self.body.winfo_children():
            child.destroy()
        self._close_auxiliary_windows()
        self.project_path, self.project = path, project
        self.workspace = ProjectWorkspace(Path(directory) / 'jobs')
        self.book = StudyBook(self.body); self.book.pack(fill='both', expand=True)
        self.pipeline_page = ttk.Frame(self.book, padding=12)
        self.book.add(self.pipeline_page, text='Screening pipeline')
        self.evidence_page = ttk.Frame(self.book, padding=12)
        self.book.add(self.evidence_page, text='Engineering evidence')
        ttk.Label(self.evidence_page, text='SKYFALL evidence boundaries', font=('TkDefaultFont', 15, 'bold')).pack(anchor='w')
        ttk.Label(self.evidence_page, text='Handoff integrity, screening studies, native flight evidence, and physical validation remain separate claims.').pack(anchor='w', pady=(4, 10))
        self.evidence_tree = ttk.Treeview(self.evidence_page, columns=('state', 'detail'), show='tree headings', height=5)
        self.evidence_tree.heading('#0', text='Claim'); self.evidence_tree.heading('state', text='State'); self.evidence_tree.heading('detail', text='Evidence / limitation')
        self.evidence_tree.column('#0', width=180); self.evidence_tree.column('state', width=110); self.evidence_tree.column('detail', width=680)
        self.evidence_tree.pack(fill='both', expand=True)
        self.refresh_evidence(self.evidence_tree, project)
        self.stage = tk.StringVar(self.root, value=PIPELINE[0].id)
        ttk.Label(self.pipeline_page, text='Ten-stage engineering screening', font=('TkDefaultFont', 15, 'bold')).pack(anchor='w')
        ttk.Label(self.pipeline_page, text='Existing formulas and update order. Outputs affect this SKYFALL working copy only; review warnings and failed stages.').pack(anchor='w', pady=10)
        ttk.Combobox(self.pipeline_page, textvariable=self.stage, values=[s.id for s in PIPELINE], state='readonly', width=35).pack(anchor='w')
        row = ttk.Frame(self.pipeline_page); row.pack(anchor='w', pady=10)
        ttk.Button(row, text='Run selected stage', command=lambda: self.run_pipeline(False)).pack(side='left', padx=4)
        ttk.Button(row, text='Run all stages', command=lambda: self.run_pipeline(True)).pack(side='left', padx=4)
        ttk.Button(row, text='Volume wave drag…', command=self.open_wave_drag).pack(side='left', padx=4)
        ttk.Button(row, text='Mach-plane area screening…', command=self.open_area_rule).pack(side='left', padx=4)
        ttk.Label(self.pipeline_page, text='Wave and Mach-area tools capture the saved configuration selected in Mission Profile. Save edits before opening a study.', wraplength=900).pack(anchor='w')
        self.pipeline_results = ScrolledText(self.pipeline_page, height=20, wrap='word')
        self.pipeline_results.pack(fill='both', expand=True)
        self.pipeline_results.insert('1.0', json.dumps(project.get('results', {}), indent=2))
        self.jobs_page = ttk.Frame(self.book, padding=12)
        self.book.add(self.jobs_page, text='Background Jobs')
        actions = ttk.Frame(self.jobs_page); actions.pack(fill='x')
        ttk.Button(actions, text='Refresh captured job details', command=self.refresh_jobs).pack(side='left', padx=4)
        ttk.Button(actions, text='Cancel active studies', command=self.workspace.cancel_all).pack(side='left', padx=4)
        self.job_details = ScrolledText(self.jobs_page, wrap='word')
        self.job_details.pack(fill='both', expand=True, pady=8)
        self.refresh_jobs()
        self.panels = []
        from importlib import import_module
        for module, name in PANELS:
            cls = getattr(import_module('.engineering.' + module, __package__), name)
            panel = cls(self.book, workspace=self.workspace, get_project=lambda: deepcopy(self.project),
                        get_path=lambda: self.project_path, set_project=self.accept,
                        can_write=lambda: not self.closing and self.future is None)
            panel.configuration.set(receipt['configuration']['name'])
            panel.refresh_saved()
            self.panels.append(panel)
        self.book.nav.move(str(self.panels[0]), '', 0)
        self.book.select(self.panels[0])
        self.message.set('HELIX handoff received: ' + project['project']['name'] + ' | Working copy: ' + str(path))

    def open_wave_drag(self):
        if self.busy() or self.closing:return
        from .engineering.aircraft.configurations import resolve_configuration
        from .engineering.wave_drag_ui import WaveDragWindow
        panel=WaveDragWindow(self.root, resolve_configuration(self.project, self.panels[0].configuration.get()))
        self._auxiliary_windows=getattr(self,'_auxiliary_windows',[])+[panel]
        return panel

    def open_area_rule(self):
        if self.busy() or self.closing:return
        from .engineering.aircraft.configurations import resolve_configuration
        from .engineering.integrated.area_rule_ui import AreaRuleWindow
        panel=AreaRuleWindow(self.root, resolve_configuration(self.project, self.panels[0].configuration.get()))
        self._auxiliary_windows=getattr(self,'_auxiliary_windows',[])+[panel]
        return panel

    def _close_auxiliary_windows(self):
        for panel in getattr(self,'_auxiliary_windows',[]):
            if panel.window.winfo_exists():
                panel.close() if hasattr(panel,'close') else panel.window.destroy()
        self._auxiliary_windows=[]

    def refresh_jobs(self):
        rows = []
        for identifier in self.workspace.jobs:
            try:
                rows.append(self.workspace.details(identifier, self.project))
            except (ValueError, OSError) as exc:
                rows.append({'job': identifier, 'diagnostic_error': str(exc)})
        self.job_details.configure(state='normal')
        self.job_details.delete('1.0', 'end')
        self.job_details.insert('1.0', json.dumps(rows, indent=2) if rows else 'No captured jobs in this desktop session. Use each study panel to open retained historical results.')
        self.job_details.configure(state='disabled')

    def accept(self, project, *, status='Working copy updated'):
        if self.closing or self.future is not None:
            raise ValueError('Wait for the current operation before saving changes')
        # Publish in-memory state only after the atomic disk save succeeds.
        candidate = deepcopy(project)
        if self.project_path:
            save_project(candidate, self.project_path)
            candidate = load_project(self.project_path)
        self.project = candidate
        if hasattr(self, 'evidence_tree'):
            self.refresh_evidence(self.evidence_tree, self.project)
        self.message.set(status + ' — saved in SKYFALL; the HELIX source is unchanged.')

    @staticmethod
    def refresh_evidence(tree, project):
        from .engineering_evidence import summarize
        tree.delete(*tree.get_children())
        for claim, state, detail in summarize(project):
            tree.insert('', 'end', text=claim, values=(state, detail))

    def save(self):
        if self.project_path and self.future is None and not self.closing:
            save_project(self.project, self.project_path)
            self.project = load_project(self.project_path)
            self.message.set('Saved SKYFALL working copy: ' + str(self.project_path))

    def run_pipeline(self, all_stages):
        if self.busy() or self.closing or self.project is None:
            return
        captured, stage = deepcopy(self.project), self.stage.get()
        def execute():
            return run_all(captured).project if all_stages else run_stage(captured, stage)[0]
        def completed(project):
            self.accept(project, status='Screening finished; inspect each stage status')
            self.pipeline_results.delete('1.0', 'end')
            self.pipeline_results.insert('1.0', json.dumps(project['results'], indent=2))
        self.start_task(execute, completed)

    def start_task(self, execute, completed):
        self.future = self.executor.submit(execute)
        self.message.set('Working on captured inputs…')
        def poll():
            self.poll_id = None
            if not self.future.done():
                self.poll_id = self.root.after(100, poll)
                return
            future, self.future = self.future, None
            try:
                result = future.result()
                if not self.closing:
                    completed(result)
            except Exception as exc:
                self.message.set('Operation failed: ' + str(exc))
        self.poll_id = self.root.after(100, poll)

    def close(self):
        if self.closed:
            return
        self.closing = True
        if self.workspace:
            self.workspace.cancel_all()
        if self.busy():
            self.message.set('Closing: waiting for captured work and cancelling studies…')
            self.root.after(100, self.close)
            return
        for panel in self.panels:
            panel.close()
        if self.workspace:
            self.workspace.close()
        if self.poll_id:
            self.root.after_cancel(self.poll_id)
        self._close_auxiliary_windows()
        self.executor.shutdown(wait=False)
        self.closed = True
        self.root.destroy()


def main(workspace=None):
    # Keep the old command as a navigation alias into the single application.
    from .desktop import main as desktop_main
    desktop_main(workspace=workspace, page='engineering')

