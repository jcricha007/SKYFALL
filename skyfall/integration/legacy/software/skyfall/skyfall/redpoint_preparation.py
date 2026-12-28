"""Explicit saved-scenario preparation under the native owned-process boundary.

A saved reference is data, never a command. No REDPOINT import, runtime discovery
or writes occur during module import or session construction. Host registration
is a separate UI-owner confirmation after cleanup and receipt verification.
"""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import PurePosixPath
import re
import stat
from threading import Event, get_ident
from time import monotonic
from uuid import uuid4

from .bounded_resources import ResourceAccess
from .contracts import Artifact, InputRevision, NativeFile
from .helix_save import _admit_local
from .save_journal import journal_present
from .workspace import ProjectWorkspace

DIRECTORY = '.skyfall-redpoint'
PROTOCOL = 1


def _encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)+'\n').encode()


def _digest(raw): return sha256(raw).hexdigest()


def _read(root, relative, limit):
    return ResourceAccess(project_root=root, packaged_roots={}, max_file_bytes=limit,
        max_total_bytes=limit+1).read_bytes(relative)


def _native():
    from redpoint import owned_scenario as native
    if type(getattr(native, 'OWNED_SCENARIO_PROTOCOL', None)) is not int or native.OWNED_SCENARIO_PROTOCOL != PROTOCOL:
        raise ValueError('Compatible REDPOINT owned-scenario protocol 1 is required')
    return native


def _once(path, raw):
    with path.open('xb') as stream:
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())


def _demo_bytes():
    """Capture the installed package's demonstration input, never invent one."""
    from importlib.resources import files
    _native()  # Require the reviewed preparation boundary, but do not probe/launch.
    from redpoint.scenario_admission import admit_scenario
    with files('redpoint').joinpath('resources/default.json').open('rb') as stream:
        raw = stream.read(1024**2+1)
    admit_scenario(raw, operation='prepare')
    data = json.loads(raw)
    if type(data.get('fidelity')) is not dict or data['fidelity'].get('status') != 'estimated-unvalidated':
        raise ValueError('Only the explicitly unvalidated demonstration template is supported')
    return raw


class RedpointDemoScenario:
    """One explicit owner action creating a demo source and saving its reference."""
    def __init__(self, workspace):
        if type(workspace) is not ProjectWorkspace or workspace.path is None or workspace.dirty or workspace._disk_revision is None:
            raise ValueError('Open a clean saved SKYFALL project first')
        self.workspace, self.scope = workspace, workspace.scope_snapshot()
        self.host_revision = workspace._disk_revision
        self.owner, self.used = get_ident(), False
        self.reference_id = 'rpd_'+uuid4().hex
        self.relative = DIRECTORY+'/scenarios/'+self.reference_id+'.json'
        self.destination = workspace.root / self.relative
        self.check()
        self.raw = _demo_bytes()
        self.template_sha256 = _digest(self.raw)

    def check(self):
        if get_ident() != self.owner: raise ValueError('Demo creation requires UI owner')
        current = self.workspace.scope_snapshot()
        if (current[0] != self.scope[0] or current[1] is not self.scope[1] or current[2] != self.scope[2]
                or self.workspace.dirty or self.workspace._disk_revision != self.host_revision):
            raise ValueError('Demo creation scope changed')
        if journal_present(self.workspace.path): raise ValueError('Resolve interrupted Save first')
        if 'sha256:'+_digest(_read(self.workspace.root,self.workspace.path.name,4*1024**2)) != self.host_revision:
            raise ValueError('Saved host changed')

    def create_and_save(self):
        self.check()
        if self.used: raise ValueError('Demo creation action is single-use')
        self.used = True
        if type(self.raw) is not bytes or _digest(self.raw) != self.template_sha256:
            raise ValueError('Confirmed template bytes changed')
        with self.workspace.scope_guard(self.scope[0]):
            self.check()
            for directory in (self.workspace.root/DIRECTORY, self.destination.parent):
                _admit_local(directory,allow_missing=True);directory.mkdir(exist_ok=True);_admit_local(directory)
            _once(self.destination,self.raw)
            if _read(self.workspace.root,self.relative,1024**2) != self.raw:
                raise ValueError('New demo file changed before registration')
            self.check()
            prior = self.workspace.manifest
            item = NativeFile(self.reference_id,'REDPOINT',self.relative,'sha256:'+self.template_sha256)
            self.workspace.manifest = replace(prior,native_files=(*prior.native_files,item))
            try:self.workspace.save()
            except Exception:
                self.workspace.manifest = prior
                raise
        return self.reference_id


@dataclass(frozen=True)
class RegistrationProof:
    operation_id: str
    receipt_sha256: str
    source_revision: str
    host_revision: str
    generation: int
    inventory: tuple
    cancel: Event


def _output_identity(root, checkpoint=lambda: None):
    entries = []; count = 0; total = 0
    def visit(path, depth):
        nonlocal count, total
        checkpoint(); _, info = _admit_local(path)
        count += 1
        if count > 1025 or depth > 12: raise ValueError('Registration inventory exceeds bound')
        kind = 'directory' if stat.S_ISDIR(info.st_mode) else 'file'
        if kind == 'file':
            if info.st_nlink != 1 or info.st_size > 64*1024**2: raise ValueError('Registration output is not a bounded single-link file')
            total += info.st_size
            if total > 128*1024**2: raise ValueError('Registration inventory exceeds byte budget')
        entries.append((path.relative_to(root).as_posix(), kind, info.st_dev, info.st_ino,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        if kind == 'directory':
            with os.scandir(path) as children:
                for child in children: visit(path/child.name, depth+1)
    visit(root, 0)
    return tuple(sorted(entries))


class RedpointScenarioPreparation:
    def __init__(self, workspace, reference_id, operation='prepare'):
        if type(workspace) is not ProjectWorkspace or workspace.path is None or workspace.dirty or workspace._disk_revision is None:
            raise ValueError('Open a clean saved SKYFALL project first')
        if operation not in ('prepare', 'engine-check'):
            raise ValueError('Unsupported REDPOINT operation')
        if journal_present(workspace.path): raise ValueError('Resolve interrupted Save first')
        source = workspace._native(reference_id)
        if (source.tool != 'REDPOINT' or PurePosixPath(source.path).suffix.lower() != '.json'
                or PurePosixPath(source.path).name.casefold() == 'run.json'):
            raise ValueError('Select an accepted REDPOINT scenario JSON, not a run manifest')
        self.workspace, self.scope = workspace, workspace.scope_snapshot()
        self.source, self.reference_id, self.operation = source, reference_id, operation
        self.host_revision = workspace._disk_revision
        self.owner = get_ident(); self.revoked = Event(); self._started = False
        self.report = None; self.receipt_sha256 = None; self._registration_proof = None
        self.operation_id = 'rp_' + uuid4().hex
        self.relative = DIRECTORY+'/'+self.operation_id
        self.directory = workspace.root / self.relative
        self.capsule = self.directory / 'capsule'
        self.intent = dict(protocol=PROTOCOL, kind='skyfall-redpoint-operation', operation=operation,
            operation_id=self.operation_id, created_at=datetime.now(timezone.utc).isoformat(),
            host_project_id=workspace.manifest.project_id, host_revision=self.host_revision,
            source_id=source.id, source_path=source.path, source_revision=source.revision)
        self.intent_bytes = _encoded(self.intent)
        if len(self.intent_bytes) > 32768: raise ValueError('Operation intent exceeds bound')

    def revoke(self):
        self.revoked.set(); self._registration_proof = None

    def discard_registration(self): self._registration_proof = None

    def check_scope(self):
        current = self.workspace.scope_snapshot()
        if (self.revoked.is_set() or current[0] != self.scope[0] or current[1] is not self.scope[1]
                or current[2] != self.scope[2] or self.workspace.dirty
                or self.workspace._disk_revision != self.host_revision):
            self.revoke(); raise ValueError('REDPOINT preparation authority changed')
        if journal_present(self.workspace.path): raise ValueError('Interrupted Save blocks REDPOINT operation')

    def check_source(self):
        self.check_scope()
        host = _read(self.workspace.root, self.workspace.path.name, 4*1024**2)
        source = _read(self.workspace.root, self.source.path, 1024**2)
        if ('sha256:'+_digest(host) != self.host_revision or 'sha256:'+_digest(source) != self.source.revision):
            raise ValueError('Saved host or accepted scenario changed')
        self.check_scope()

    def validate_delivery(self):
        if get_ident() != self.owner: raise ValueError('Delivery requires UI owner')
        self.check_source()

    def execute(self, cancel, on_progress=lambda report: None):
        if self._started: raise ValueError('Operation sessions are single-use; never replay a launch')
        self._started = True
        def guard():
            if cancel.is_set(): raise InterruptedError('REDPOINT operation cancelled')
            self.check_source()
        guard(); native = _native(); native.require_owned_scenario()
        parent = self.workspace.root / DIRECTORY
        _admit_local(parent, allow_missing=True); parent.mkdir(exist_ok=True); _admit_local(parent)
        self.directory.mkdir(); _admit_local(self.directory)
        _once(self.directory/'intent.json', self.intent_bytes)
        guard()
        report = native.execute_scenario(self.workspace.root / self.source.path, self.capsule,
            operation=self.operation, expected_source_sha256=self.source.revision.removeprefix('sha256:'),
            cancel=cancel, pre_launch_guard=guard, on_progress=on_progress)
        raw = _encoded(report)
        if len(raw) > 65536: raise ValueError('Native operation report exceeds limit')
        report = json.loads(raw)
        if (type(report) is not dict or type(report.get('protocol')) is not int or report['protocol'] != PROTOCOL
                or report.get('operation') != self.operation
                or report.get('source_sha256') != self.source.revision.removeprefix('sha256:')
                or report.get('cleanup_confirmed') is not True):
            raise ValueError('Native cleanup or source binding unconfirmed')
        for key in ('receipt_sha256',):
            if type(report.get(key)) is not str or not re.fullmatch('[0-9a-f]{64}', report[key]):
                raise ValueError('Native completion receipt is not pinned')
        # Preserve the returned receipt pin even when cancellation/selection later
        # withholds UI delivery. This is not an automatic recovery/launch token.
        _once(self.directory/'returned-receipt.json', _encoded(dict(protocol=PROTOCOL,
            receipt_sha256=report['receipt_sha256'], state=report.get('state'))))
        guard()
        verified = native.verify_scenario_result(self.capsule,
            expected_source_sha256=self.source.revision.removeprefix('sha256:'), operation=self.operation,
            expected_receipt_sha256=report['receipt_sha256'])
        guard()
        if verified != report: raise ValueError('Native completion replay differs from captured report')
        if report.get('state') == 'completed':
            if type(report.get('prepared_run_sha256')) is not str or not re.fullmatch('[0-9a-f]{64}', report['prepared_run_sha256']):
                raise ValueError('Completed preparation has no pinned run')
        self.receipt_sha256, self.report = report['receipt_sha256'], report
        return report

    def verify_registration(self, cancel):
        self._registration_proof = None
        deadline = monotonic()+120
        def guard():
            if cancel.is_set() or monotonic() >= deadline: raise InterruptedError('Registration verification canceled or timed out')
            self.check_source()
        guard()
        if self.report is None or self.report.get('state') != 'completed':
            raise ValueError('A completed owned operation is required')
        before = _output_identity(self.capsule/'outputs', guard)
        verified = _native().verify_scenario_result(self.capsule,
            expected_source_sha256=self.source.revision.removeprefix('sha256:'), operation=self.operation,
            expected_receipt_sha256=self.receipt_sha256, checkpoint=guard)
        after = _output_identity(self.capsule/'outputs', guard)
        if before != after or verified != self.report: raise ValueError('Completed output changed during registration verification')
        expected = verified.get('report', {}).get('output_sha256')
        if type(expected) is not dict or set(expected) != {x[0] for x in after if x[1]=='file'}:
            raise ValueError('Verified output inventory differs')
        guard()
        proof = RegistrationProof(self.operation_id, self.receipt_sha256, self.source.revision,
            self.host_revision, self.scope[0], after, cancel)
        self._registration_proof = proof
        return proof

    def register_and_save(self, proof):
        if get_ident() != self.owner: raise ValueError('Registration requires UI owner')
        if proof is not self._registration_proof or type(proof) is not RegistrationProof:
            raise ValueError('Fresh registration verification required')
        self._registration_proof = None
        if proof.cancel.is_set(): raise ValueError('Registration verification was canceled')
        self.validate_delivery()
        if (proof.operation_id != self.operation_id or proof.receipt_sha256 != self.receipt_sha256
                or proof.source_revision != self.source.revision or proof.host_revision != self.host_revision
                or proof.generation != self.scope[0]):
            raise ValueError('Registration proof authority changed')
        if self.report is None or self.report.get('state') != 'completed':
            raise ValueError('Only a reviewed completed operation can be registered')
        if _read(self.workspace.root, self.relative+'/intent.json', 32768) != self.intent_bytes:
            raise ValueError('Operation intent changed')
        run_path = self.relative+'/capsule/outputs/run/run.json'
        receipt_path = self.relative+'/capsule/completion.json'
        if (_digest(_read(self.workspace.root, run_path, 1024**2)) != self.report['prepared_run_sha256']
                or _digest(_read(self.workspace.root, receipt_path, 65536)) != self.receipt_sha256):
            raise ValueError('Captured completed output changed; no registration')
        native = NativeFile(self.operation_id+'-run', 'REDPOINT', run_path,
            'sha256:'+self.report['prepared_run_sha256'])
        artifact = Artifact(self.operation_id, 'sha256:'+self.receipt_sha256, 'REDPOINT',
            'owned-scenario-v1', (InputRevision(self.source.id, self.source.revision),), receipt_path,
            self.intent['created_at'], (('receipt','dimensionless'),), 'not-applicable',
            (self.source.id,), _encoded(dict(operation=self.operation, physical='not_assessed',
                mission_success='not_assessed')).decode(), 'unvalidated')
        prior = self.workspace.manifest
        if any(x.id in (native.id, artifact.id) for x in (*prior.native_files, *prior.artifacts)):
            raise ValueError('Operation registration already exists; no duplicate save')
        with self.workspace.scope_guard(self.scope[0]):
            self.check_source()
            if _output_identity(self.capsule/'outputs') != proof.inventory:
                raise ValueError('Output identity changed after verification')
            if proof.cancel.is_set(): raise ValueError('Registration verification was canceled')
            self.workspace.manifest = replace(prior, native_files=(*prior.native_files,native),
                artifacts=(*prior.artifacts,artifact))
            try: self.workspace.save()
            except Exception:
                self.workspace.manifest = prior
                raise
        self.revoke()
        return 'registered'
