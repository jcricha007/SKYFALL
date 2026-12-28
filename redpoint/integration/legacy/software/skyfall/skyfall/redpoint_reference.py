"""Read-only reference telemetry boundary, separate from native prepared runs."""
import json
from time import monotonic
from .bounded_resources import ResourceAccess
from .redpoint_inspection import RedpointRunInspection, CheckedResources, READ_LIMITS


class RedpointReferenceInspection(RedpointRunInspection):
    source_name = 'reference.json'
    source_limit = 16*1024**2

    def inspect_run(self, cancel):
        # Shared panel interface; this is explicitly NOT native run inspection.
        deadline = monotonic()+120
        def checkpoint():
            self.check_scope()
            if cancel.is_set() or monotonic() >= deadline:
                raise InterruptedError('Reference inspection canceled or deadline reached')
        checkpoint(); self.validate_disk()
        from redpoint import scoped_reference as native
        if type(getattr(native, 'REFERENCE_INSPECTION_PROTOCOL', None)) is not int or native.REFERENCE_INSPECTION_PROTOCOL != 1:
            raise ValueError('Paired REDPOINT reference inspection protocol 1 unavailable')
        resources = ResourceAccess(project_root=self.native_root, packaged_roots={}, **READ_LIMITS)
        report = native.inspect_reference(CheckedResources(resources, checkpoint, self.source_revision, self.source_name), checkpoint=checkpoint)
        checkpoint(); self.validate_disk()
        if (type(report) is not dict or type(report.get('protocol')) is not int or report['protocol'] != 1
                or report.get('kind') != 'redpoint-cayley-reference-inspection'
                or report.get('source_sha256') != self.source_revision.removeprefix('sha256:')
                or report.get('physics_authority') != 'cayley-reference-only'
                or any(report.get(key) is not False for key in ('simulation_performed','playback_performed','native_run'))
                or any(report.get(key) != 'not_assessed' for key in ('physical','numerical','mission_success'))):
            raise ValueError('Unbound or incompatible REDPOINT reference report')
        encoded = json.dumps(report, allow_nan=False, ensure_ascii=True)
        if len(encoded.encode()) > 1024**2: raise ValueError('Reference report exceeds display budget')
        return dict(reference_id=self.reference_id, accepted_revision=self.source_revision,
            source_binding='matched_accepted_bytes_at_capture_only', engineering_qualified=False,
            current_execution_performed=False, resource_bytes_charged=resources.consumed_bytes,
            resource_bytes_scope='native_capture_and_recheck_only_excludes_host_and_delivery_checks',
            max_read_bytes_including_delivery=92*1024**2,
            native_report=json.loads(encoded))
