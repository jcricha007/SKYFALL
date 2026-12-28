"""Background analysis jobs with cooperative cancellation and verified reuse.

Each manager owns one output root. Do not share that root between processes.
Adapters may implement execute_job(request, directory, context); ordinary
execute adapters remain supported but cannot be interrupted during execution.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import shutil
from threading import Event, RLock
from uuid import uuid4

from .analysis_adapters import execute_adapter
from .analysis_contracts import AnalysisRequest, AnalysisResult, result_document, validate_result

TERMINAL = frozenset({"succeeded", "failed", "unavailable", "cancelled"})


def _write(path, document):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(document, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _now():
    return datetime.now(timezone.utc).isoformat()


class JobCancelled(Exception):
    """Raised at an adapter's cooperative cancellation checkpoint."""


class JobContext:
    def __init__(self, job):
        self._job = job

    def checkpoint(self):
        if self._job._cancel.is_set():
            raise JobCancelled("Cancellation requested")

    def progress(self, fraction, message=""):
        if type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0 <= fraction <= 1:
            raise ValueError("Progress must be a finite fraction between zero and one")
        self.checkpoint()
        with self._job._lock:
            if fraction < self._job._state["progress"]:
                raise ValueError("Progress cannot move backwards")
            self._job._state.update(progress=fraction, message=str(message))
            self._job._save()
        self.log(message)

    def log(self, message):
        with self._job._lock:
            with (self._job.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"time": _now(), "message": str(message)}) + "\n")


class Job:
    def __init__(self, directory, request):
        self.directory = directory
        self.request = request
        self._lock = RLock()
        self._cancel = Event()
        self._future = None
        self._state = {"schema_version": 1, "job_id": directory.name,
                       "request_id": request.to_document()["request_id"],
                       "status": "queued", "progress": 0.0, "message": "Queued",
                       "cancel_requested": False, "cache_hit": False, "cache_source": None,
                       "created_at": _now(), "finished_at": None}
        self._save()

    def _save(self):
        _write(self.directory / "job.json", self._state)

    def snapshot(self):
        with self._lock:
            return dict(self._state)

    def cancel(self):
        """Request cancellation; running legacy adapters finish before it takes effect."""
        with self._lock:
            if self._state["status"] in TERMINAL:
                return False
            self._cancel.set()
            self._state["cancel_requested"] = True
            self._save()
            return True

    def done(self):
        """Whether the worker has finished, including final log writes."""
        return self._future is not None and self._future.done()

    def wait(self, timeout=None):
        return self._future.result(timeout=timeout)


class _ContextAdapter:
    def __init__(self, adapter, context):
        self.adapter = adapter
        self.context = context
        self.capabilities = adapter.capabilities

    def availability(self):
        return self.adapter.availability()

    def execute(self, request, directory):
        try:
            self.context.checkpoint()
            method = getattr(self.adapter, "execute_job", None)
            result = method(request, directory, self.context) if method else self.adapter.execute(request, directory)
            self.context.checkpoint()
            return result
        except JobCancelled:
            return result_document(request, "cancelled")


class JobManager:
    def __init__(self, root, *, workers=1):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="prism-job")
        self._lock = RLock()
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self, *, wait=True):
        with self._lock:
            self._closed = True
        self._pool.shutdown(wait=wait)

    def submit(self, adapter, request: AnalysisRequest, *, use_cache=True):
        with self._lock:
            if self._closed:
                raise RuntimeError("Job manager is closed")
            directory = self.root / str(uuid4())
            directory.mkdir()
            job = Job(directory, request)
            _write(directory / "request.json", request.to_document())
            _write(directory / "capabilities.json", adapter.capabilities.to_document())
            job._future = self._pool.submit(self._run, job, adapter, use_cache)
            return job

    def _cached(self, job, adapter):
        # Only completed runs are candidates; validate all source files on every hit.
        for directory in sorted(self.root.iterdir()):
            if directory == job.directory or not directory.is_dir() or directory.is_symlink():
                continue
            try:
                state = json.loads((directory / "job.json").read_text(encoding="utf-8"))
                if state["status"] != "succeeded" or state.get("cache_hit"):
                    # Reuse original executions to avoid nesting copied paths.
                    continue
                capabilities = json.loads((directory / "capabilities.json").read_text(encoding="utf-8"))
                if capabilities != adapter.capabilities.to_document():
                    continue
                source = AnalysisRequest.from_document(json.loads((directory / "request.json").read_text(encoding="utf-8")))
                if source.input_fingerprint != job.request.input_fingerprint:
                    continue
                result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
                validate_result(result, source, directory)
                if result["status"] != "succeeded":
                    continue
                verifier = getattr(adapter, 'verify_cached_run', None)
                if verifier is not None:
                    verifier(directory)
                for name, unit in adapter.capabilities.output_quantities:
                    if result["quantities"].get(name, {}).get("unit") != unit:
                        raise ValueError("Cached output units differ")
                for artifact in result["artifacts"]:
                    target = job.directory / "outputs" / artifact["path"]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(directory / artifact["path"], target)
                    artifact["path"] = "outputs/" + artifact["path"]
                rebound = result_document(job.request, "succeeded", quantities=result["quantities"],
                    artifacts=result["artifacts"], warnings=result["warnings"])
                validate_result(rebound, job.request, job.directory)
                return rebound, directory.name
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None

    def _run(self, job, adapter, use_cache):
        context = JobContext(job)
        try:
            context.checkpoint()
            with job._lock:
                job._state.update(status="running", message="Running")
                job._save()
            context.log("Started")
            # Check request compatibility even when a matching cached run exists.
            # The synchronous runner owns that validation; cache capabilities and
            # request fingerprints can only match a previously validated run.
            availability = adapter.availability()
            cached = self._cached(job, adapter) if use_cache and availability.get("available") is True else None
            context.checkpoint()
            if cached:
                document, source = cached
                with job._lock:
                    job._state.update(cache_hit=True, cache_source=source)
                context.log("Reused verified artifacts from " + source)
                result = AnalysisResult.from_document(document)
            else:
                result = execute_adapter(_ContextAdapter(adapter, context), job.request, job.directory / "execution")
                document = result.to_document()
                for artifact in document["artifacts"]:
                    artifact["path"] = "execution/" + artifact["path"]
                result = AnalysisResult.from_document(document)
            with job._lock:
                if job._cancel.is_set():
                    document = result_document(job.request, "cancelled")
                else:
                    document = result.to_document()
                validate_result(document, job.request, job.directory)
                _write(job.directory / "result.json", document)
                job._state.update(status=document["status"], progress=1.0 if document["status"] == "succeeded" else job._state["progress"],
                                  message=document["status"], finished_at=_now())
                job._save()
            context.log(document["status"])
            return AnalysisResult.from_document(document)
        except Exception as exc:
            document = result_document(job.request, "cancelled" if isinstance(exc, JobCancelled) else "failed",
                error=None if isinstance(exc, JobCancelled) else {"code": "job_execution_error", "message": f"{type(exc).__name__}: {exc}"})
            with job._lock:
                _write(job.directory / "result.json", document)
                job._state.update(status=document["status"], message=document["status"], finished_at=_now())
                job._save()
            context.log(document["status"])
            return AnalysisResult.from_document(document)

