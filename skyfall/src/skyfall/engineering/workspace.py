"""Project inspection and session jobs shared by the desktop and CLI."""
from copy import deepcopy
import json
from pathlib import Path

from .aircraft import from_workflow
from .analysis_adapters import GeometrySummaryAdapter
from .analysis_contracts import make_request, validate_result
from .integrated.model import validate_project
from .jobs import JobManager, TERMINAL
from .lineage import refresh, summary
from .persistence import artifact_report


def inspect_project(project, *, configuration="baseline", project_path=None):
    captured = refresh(project)
    validate_project(captured)
    model = from_workflow(captured, configuration=configuration).to_document()
    return {"project_id": model["project_id"], "name": captured["project"]["name"],
            "revision": captured["lineage"]["revision"], "configuration": model["configuration"],
            "configurations": deepcopy(captured["design_configurations"]["items"]),
            "conventions": deepcopy(captured["engineering"]["conventions"]),
            "components": [{"id": item["id"], "slot": item["slot"], "name": item["name"]}
                           for item in model["components"]],
            "lineage": summary(captured),
            "artifacts": artifact_report(captured, project_path) if project_path else
                [{**deepcopy(item), "status": "save_project_to_resolve"}
                 for item in captured.get("artifact_references", [])]}


class ProjectWorkspace:
    """Session-owned jobs; captured requests never overwrite the current design."""
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.jobs = {}
        self._manager = None
        self._closed = False

    def submit(self, project, *, configuration="baseline", use_cache=True):
        if self._closed:
            raise RuntimeError("Workspace is closed")
        adapter = GeometrySummaryAdapter()
        request = make_request(project, adapter.capabilities, configuration=configuration)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(adapter, request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_sizing(self, project, *, configuration='baseline', mass_basis='design', confirm_layout_body_frame=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .mass_sizing import MassSizingAdapter, make_sizing_request
        adapter = MassSizingAdapter()
        request = make_sizing_request(project, configuration=configuration, mass_basis=mass_basis,
                                      confirm_layout_body_frame=confirm_layout_body_frame)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(adapter, request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_actuation_study(self, source, definition, plan, *, confirmed=False, use_cache=True):
        if self._closed:raise RuntimeError('Workspace is closed')
        from .actuation_study_jobs import ActuationStudyAdapter, captured_study_request
        request=captured_study_request(source,definition,plan,confirmed=confirmed)
        if self._manager is None:self._manager=JobManager(self.root)
        job=self._manager.submit(ActuationStudyAdapter(),request,use_cache=use_cache)
        self.jobs[job.directory.name]=job
        return job

    def submit_six_dof(self, source, definition, *, confirmed=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .six_dof import SixDOFAdapter, captured_six_dof_request
        request = captured_six_dof_request(source, definition, confirmed=confirmed)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(SixDOFAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_control(self, source, definition, *, confirmed=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .attitude_control import ControlAdapter, captured_control_request
        request = captured_control_request(source, definition, confirmed=confirmed)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(ControlAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_attitude(self, source, definition, *, confirmed=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .attitude_response import AttitudeAdapter, captured_attitude_request
        request = captured_attitude_request(source, definition, confirmed=confirmed)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(AttitudeAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_tvc(self, source, definition, *, confirmed=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .tvc_assessment import TVCAdapter, make_tvc_request
        request = make_tvc_request(source, definition, confirmed=confirmed)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(TVCAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_mass_cases(self, project, *, configuration='baseline', confirm_budget=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .mass_cases import MassCasesAdapter, make_cases_request
        request = make_cases_request(project, configuration=configuration, confirm_budget=confirm_budget)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(MassCasesAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_propulsion_cases(self, project, *, configuration='baseline', confirm_budget=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .propulsion_operating import PropulsionCasesAdapter, make_propulsion_request
        request = make_propulsion_request(project, configuration=configuration, confirm_budget=confirm_budget)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(PropulsionCasesAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_performance_cases(self, project, *, configuration='baseline', confirm_inputs=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .performance_cases import PerformanceCasesAdapter, make_performance_request
        request = make_performance_request(project, configuration=configuration, confirm_inputs=confirm_inputs)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(PerformanceCasesAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_mission(self, project, *, configuration='baseline', confirm_inputs=False, use_cache=True):
        if self._closed:
            raise RuntimeError('Workspace is closed')
        from .mission_performance import MissionPerformanceAdapter, make_mission_request
        request = make_mission_request(project, configuration=configuration, confirm_inputs=confirm_inputs)
        if self._manager is None:
            self._manager = JobManager(self.root)
        job = self._manager.submit(MissionPerformanceAdapter(), request, use_cache=use_cache)
        self.jobs[job.directory.name] = job
        return job

    def submit_performance_comparison(self, left, right, *, use_cache=True):
        if self._closed: raise RuntimeError('Workspace is closed')
        from .performance_comparison import PerformanceComparisonAdapter, make_comparison_request
        request=make_comparison_request(left,right)
        if self._manager is None: self._manager=JobManager(self.root)
        job=self._manager.submit(PerformanceComparisonAdapter(),request,use_cache=use_cache)
        self.jobs[job.directory.name]=job
        return job

    def snapshots(self):
        return [job.snapshot() for job in self.jobs.values()]

    def compare(self, job_id, project):
        from .analysis_history import compare_request
        return compare_request(self.jobs[job_id].request, project)

    def retain(self, job_id, project, project_path):
        from .analysis_history import archive_analysis
        job = self.jobs[job_id]
        if not job.done():
            raise ValueError("Wait for the analysis job to finish before saving it")
        return archive_analysis(project, project_path, job.directory)

    def details(self, job_id, project=None):
        job = self.jobs[job_id]
        result = None
        state = job.snapshot()
        if state["status"] in TERMINAL:
            result = json.loads((job.directory / "result.json").read_text(encoding="utf-8"))
            validate_result(result, job.request, job.directory)
        path = job.directory / "events.jsonl"
        events = ""
        if path.exists():
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 65536))
                events = stream.read().decode("utf-8", errors="replace")
        source = job.request.to_document()
        return {"job": state, "directory": str(job.directory),
                "captured_configuration": source["aircraft"]["configuration"]["name"],
                "captured_revision": source["source_revision"],
                "comparison": self.compare(job_id, project) if project is not None else "not_checked",
                "result": result, "events": events}

    def cancel_all(self):
        for job in self.jobs.values():
            job.cancel()

    def ready_to_close(self):
        return all(job.done() for job in self.jobs.values())

    def close(self, *, wait=True):
        self._closed = True
        self.cancel_all()
        if self._manager:
            self._manager.close(wait=wait)

