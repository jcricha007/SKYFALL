"""Explicit contained model preparation; no unowned execution fallback."""
from hashlib import sha256
from pathlib import Path
import re
import threading
import time
from .scenario_admission import admit_scenario, encoded
from .scenario_capsule import local, read, once, stage, build_receipt, inspect_scenario_capsule

OWNED_SCENARIO_PROTOCOL = 1
SCENARIO_EXECUTION_PROTOCOL = 1


def owner_api():
    try:
        from oxcart_owned_process import require_mesh_compatible
        require_mesh_compatible()
        from oxcart_owned_process.mesh_process import OwnedMeshProcess
        return OwnedMeshProcess
    except (ImportError,RuntimeError,AttributeError) as exc:
        raise RuntimeError('Matching owned-process 0.2.0 pinned Python owner required; no process started') from exc


def require_owned_scenario():
    """Read-only package/platform capability check; no stage or native import."""
    owner=owner_api()
    from .scenario_runtime import _layout
    _layout()
    return owner


def prepare_runtime(root,checkpoint):
    from .scenario_runtime import prepare_scenario_runtime
    return prepare_scenario_runtime(root,checkpoint=checkpoint)


def verify_runtime(root,checkpoint):
    from .scenario_runtime import verify_scenario_runtime
    return verify_scenario_runtime(root,checkpoint=checkpoint)


def process_limits():
    from oxcart_owned_process.mesh_process import MeshProcessLimits
    return MeshProcessLimits(cpu_seconds=120,memory_bytes=1024**3)


def execute_scenario(source,destination,*,operation='prepare',expected_source_sha256,cancel=None,pre_launch_guard=lambda:None,on_progress=lambda value:None):
    """Only returns after ownership cleanup; unknown cleanup remains blocking.

    Host calls this in a non-daemon worker with no Tk capture. Cancellation is
    cooperative before process creation and Job-enforced after launch. Source,
    installation and output parent must be trusted single-writer local paths.
    """
    if type(expected_source_sha256) is not str or not re.fullmatch('[0-9a-f]{64}',expected_source_sha256):
        raise ValueError('Accepted scenario SHA-256 required')
    cancel=cancel if cancel is not None else threading.Event()
    def check():
        if cancel.is_set():raise InterruptedError('Scenario operation canceled')
    source=local(source);root=local(destination)
    if source==root or source.is_relative_to(root):raise ValueError('Source and fresh output must be separate')
    check();pre_launch_guard();raw=read(source)
    if sha256(raw).hexdigest()!=expected_source_sha256:raise ValueError('Accepted scenario changed')
    admission=admit_scenario(raw,operation=operation)
    owner_type=require_owned_scenario()  # Missing ownership capability cannot create a stage.
    check();pre_launch_guard();pins=stage(admission,root,check)
    plan=prepare_runtime(root,check)
    runtime_hash=sha256(read(root/'runtime.json',4*1024**2)).hexdigest()
    def guard():
        check();pre_launch_guard();verify_runtime(root,check)
        if sha256(read(source)).hexdigest()!=expected_source_sha256:raise ValueError('Accepted source changed before native imports')
        for name,digest in pins.items():
            if sha256(read(root/name)).hexdigest()!=digest:raise ValueError('Captured admission changed')
    guard()
    owner=owner_type(plan,timeout_seconds=120,limits=process_limits(),pre_resume=guard,pre_import=guard)
    # Once construction returns an owner, no exception may abandon that owner.
    # Polling attributes, cancellation and close are treated as fallible too.
    pending_error=None;persistence_error=None;pending_written=False;last=None
    cancel_requested=False;terminal=None;phase='starting'
    phases=frozenset({'starting','running','canceling','unresolved','completed','failed','blocked','canceled','timed_out','limit_exceeded'})
    def remember(category):
        nonlocal pending_error,persistence_error,pending_written
        if pending_error is None:pending_error=category
        if not pending_written:
            pending_written=True
            try:once(root/'ownership-pending.json',encoded(dict(protocol=1,status='unresolved',cleanup_verified=False,category=pending_error)))
            except BaseException as exc:persistence_error=type(exc).__name__
    def request_cancel():
        nonlocal cancel_requested
        cancel_requested=True
        try:owner.cancel()
        except BaseException:remember('cancel_request_failed')
    while True:
        try:
            if cancel.is_set() or pending_error is not None:request_cancel()
        except BaseException:
            remember('cancellation_poll_failed');request_cancel()
        try:
            status=getattr(owner.status,'state',None)
            # Shared owned-process 0.2 uses British spelling at its boundary.
            if status == 'cancelled':status='canceled'
            phase=status if type(status) is str and status in phases else 'unresolved'
            if phase=='unresolved':
                remember('cleanup_unresolved');request_cancel()
        except BaseException:
            phase='unresolved';remember('ownership_poll_failed');request_cancel()
        # A broken diagnostic/status getter must not prevent independent cleanup
        # checks after the process has actually exited.
        finished=None
        try:finished=owner.finished
        except BaseException:
            remember('ownership_poll_failed');request_cancel()
        if finished is not False:
            try:facts=dict(owner.termination)
            except BaseException:
                remember('ownership_poll_failed');request_cancel()
            else:
                if facts.get('cleanup_verified') is True:
                    terminal=facts
                    try:owner.close()
                    except BaseException:
                        remember('owner_close_failed');request_cancel()
                    else:break
                else:
                    remember('cleanup_unconfirmed');request_cancel()
        # Never read or forward native diagnostic logs on this boundary.
        progress=dict(phase=phase,status='supervision_failed' if pending_error else phase,
                      cleanup_pending=bool(cancel_requested or pending_error or phase=='unresolved'))
        if progress!=last:
            try:on_progress(progress)
            except BaseException:pass  # A failed UI sink cannot abandon ownership.
            last=progress
        try:time.sleep(.02)
        except BaseException:
            remember('ownership_wait_interrupted');request_cancel()
    if pending_error is not None:
        terminal=dict(terminal,supervision_error=pending_error)
    try:on_progress(dict(phase='finalizing',status='failed' if pending_error else terminal.get('status','failed'),cleanup_pending=False))
    except BaseException:pass
    once(root/'terminal.json',encoded(terminal))
    receipt=build_receipt(root,terminal,expected_admission_sha256=pins['admission.json'],expected_runtime_sha256=runtime_hash)
    raw_receipt=encoded(receipt);once(root/'completion.json',raw_receipt)
    if persistence_error is not None:raise RuntimeError('Cleanup confirmed but pending-state persistence failed; retain evidence for review')
    return verify_scenario_result(root,expected_source_sha256=expected_source_sha256,operation=operation,expected_receipt_sha256=sha256(raw_receipt).hexdigest())


def verify_scenario_result(root,*,expected_source_sha256,operation,expected_receipt_sha256,checkpoint=lambda:None):
    report=inspect_scenario_capsule(root,expected_receipt_sha256=expected_receipt_sha256,checkpoint=checkpoint)
    if report['source_sha256']!=expected_source_sha256 or report['operation']!=operation:raise ValueError('Result authority differs')
    return dict(protocol=1,operation=operation,state=report['status'],cleanup_confirmed=report['cleanup_verified'],
        source_sha256=report['source_sha256'],prepared_run_sha256=report['run_manifest_sha256'],
        receipt_sha256=expected_receipt_sha256,engineering_qualified=False,physical='not_assessed',numerical='not_assessed',
        mission_success='not_assessed',report=report)
