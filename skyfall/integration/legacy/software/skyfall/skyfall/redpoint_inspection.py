"""Explicit saved REDPOINT evidence, independent of simulation runtimes."""
from hashlib import sha256
import json
from pathlib import PurePosixPath
from threading import Event, get_ident
from time import monotonic

from .bounded_resources import ResourceAccess
from .workspace import ProjectWorkspace

READ_LIMITS = dict(max_file_bytes=16*1024**2, max_total_bytes=64*1024**2,
                   max_metadata_operations=4096)


class RedpointInspectionInactive(ValueError): pass


class CheckedResources:
    def __init__(self, resources, checkpoint, revision, source_name='run.json'):
        self._resources, self._checkpoint, self._revision = resources, checkpoint, revision
        self._source_name = source_name

    def read_bytes(self, relative, *, scope='project'):
        self._checkpoint()
        raw = self._resources.read_bytes(relative, scope=scope)
        if relative == self._source_name and 'sha256:'+sha256(raw).hexdigest() != self._revision:
            raise RedpointInspectionInactive('Captured run differs from accepted revision')
        self._checkpoint()
        return raw


class RedpointRunInspection:
    source_name = 'run.json'
    source_limit = 1024**2

    def __init__(self, workspace, reference_id):
        if type(workspace) is not ProjectWorkspace: raise ValueError('Expected SKYFALL workspace')
        self.workspace, self.reference_id = workspace, reference_id
        self.scope = workspace.scope_snapshot()
        _, manifest, path = self.scope
        if manifest is None or path is None or workspace.dirty or workspace._disk_revision is None:
            raise ValueError('Save the SKYFALL project first')
        item = workspace._native(reference_id)
        if item.tool != 'REDPOINT' or PurePosixPath(item.path).name != self.source_name:
            raise ValueError('Select accepted REDPOINT '+self.source_name)
        self.source_path, self.source_revision = item.path, item.revision
        self.host_revision = workspace._disk_revision
        self.native_root = path.parent.joinpath(*PurePosixPath(item.path).parent.parts)
        self._owner, self._revoked = get_ident(), Event()

    def revoke(self): self._revoked.set()

    def check_scope(self):
        current = self.workspace.scope_snapshot()
        if (self._revoked.is_set() or current[0] != self.scope[0] or current[1] is not self.scope[1]
                or current[2] != self.scope[2] or self.workspace.dirty
                or self.workspace._disk_revision != self.host_revision):
            self.revoke(); raise RedpointInspectionInactive('REDPOINT inspection authority changed')

    def validate_disk(self):
        self.check_scope()
        resources = ResourceAccess(project_root=self.scope[2].parent, packaged_roots={},
            max_file_bytes=max(4*1024**2,self.source_limit), max_total_bytes=4*1024**2+self.source_limit)
        host = resources.read_bytes(self.scope[2].name)
        source = resources.read_bytes(self.source_path)
        if len(host) > 4*1024**2 or len(source) > self.source_limit or 'sha256:'+sha256(host).hexdigest() != self.host_revision or 'sha256:'+sha256(source).hexdigest() != self.source_revision:
            raise RedpointInspectionInactive('Saved host or accepted run changed')
        self.check_scope()

    def validate_delivery(self):
        if get_ident() != self._owner: raise RedpointInspectionInactive('Delivery requires UI owner')
        self.validate_disk()

    def inspect_run(self, cancel):
        deadline = monotonic()+120
        def checkpoint():
            self.check_scope()
            if cancel.is_set() or monotonic() >= deadline: raise InterruptedError('Inspection canceled or deadline reached')
        checkpoint(); self.validate_disk()
        from redpoint import scoped_inspection as native
        if type(getattr(native, 'RUN_INSPECTION_PROTOCOL', None)) is not int or native.RUN_INSPECTION_PROTOCOL != 1:
            raise ValueError('Paired REDPOINT inspection protocol 1 unavailable')
        resources = ResourceAccess(project_root=self.native_root, packaged_roots={}, **READ_LIMITS)
        report = native.inspect_run(CheckedResources(resources, checkpoint, self.source_revision), checkpoint=checkpoint)
        checkpoint(); self.validate_disk()
        if (type(report) is not dict or type(report.get('protocol')) is not int or report['protocol'] != 1
                or report.get('kind') != 'redpoint-saved-run-inspection'
                or report.get('source_sha256') != self.source_revision.removeprefix('sha256:')
                or report.get('simulation_performed') is not False
                or report.get('physical') != 'not_assessed' or report.get('numerical') != 'not_assessed'
                or report.get('mission_success') != 'not_assessed'):
            raise ValueError('Unbound or incompatible REDPOINT report')
        encoded = json.dumps(report, allow_nan=False, ensure_ascii=True)
        if len(encoded.encode()) > 1024**2: raise ValueError('Inspection report exceeds display budget')
        return dict(reference_id=self.reference_id, accepted_revision=self.source_revision,
            source_binding='matched_accepted_bytes_at_capture_only', engineering_qualified=False,
            current_execution_performed=False, resource_bytes_charged=resources.consumed_bytes,
            native_report=json.loads(encoded))
