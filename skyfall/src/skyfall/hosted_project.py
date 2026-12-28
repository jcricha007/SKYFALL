"""Explicit SKYFALL load/save bridge; native bytes remain owned by SKYFALL."""
from copy import deepcopy
import hashlib
from pathlib import Path
from . import aircraft_project as project

HOSTED_PROJECT_PROTOCOL = 1


class HostedProject:
    def __init__(self, workbench, emit):
        self.workbench = workbench
        self.panel = workbench.aircraft_project
        self.emit = emit
        self.binding = None
        self.loading = False
        self.baseline = project.digest(workbench.scenario())
        self.panel.host_listener = self.changed

    def open(self, reference_id, path, revision):
        if self.workbench.task_active:
            raise ValueError('Finish the active SKYFALL operation before loading a shared project')
        panel = self.panel
        if (panel.modified or panel.changed() or
                (panel.document is not None and panel.path is None) or
                (panel.document is None and project.digest(self.workbench.scenario()) != self.baseline)):
            raise ValueError('SKYFALL has unsaved changes; save or discard them before loading a shared project')
        path = Path(path)
        if (not path.is_absolute() or not path.name.lower().endswith(('.skyfall.json', '.redpoint.json')) or
                path.is_symlink() or not isinstance(reference_id, str) or not reference_id or
                len(reference_id) > 256 or not isinstance(revision, str) or
                len(revision) != 71 or not revision.startswith('sha256:') or
                any(c not in '0123456789abcdef' for c in revision[7:])):
            raise ValueError('Invalid shared SKYFALL project identity')
        raw = project.read_raw(path)
        pin = hashlib.sha256(raw).hexdigest()
        if revision != 'sha256:' + pin:
            raise ValueError('Shared SKYFALL project changed; accept its revision in the legacy suite first')
        document = project.load_captured(raw, path.parent)
        if project.read_raw(path) != raw:
            raise ValueError('Shared SKYFALL project changed while loading')
        previous = (deepcopy(panel.document), panel.path, panel.file_hash,
                    panel.asset_root, panel.modified, deepcopy(self.workbench.scenario()))
        self.loading = True
        try:
            panel.install(document, path, pin)
        except Exception:
            old, old_path, old_hash, old_root, modified, scenario = previous
            if old is not None:
                panel.install(old, old_path, old_hash)
                panel.asset_root, panel.modified = old_root, modified
            else:
                self.workbench.configuration.set(scenario)
                panel.detach()
            raise
        finally:
            self.loading = False
        self.binding = dict(reference_id=reference_id, path=str(path), revision=revision,
                            native_project_id=document['id'])
        return document['id']

    def changed(self, event):
        binding = self.binding
        if self.loading or binding is None:
            return
        panel = self.panel
        if (panel.document is None or panel.path is None or
                panel.document['id'] != binding['native_project_id'] or
                Path(panel.path).resolve() != Path(binding['path']).resolve()):
            self.binding = None
            self.emit('reference_detached')
            return
        if event == 'saved':
            revision = 'sha256:' + panel.file_hash
            self.emit('reference_saved', reference_id=binding['reference_id'], path=binding['path'],
                      base_revision=binding['revision'], saved_revision=revision,
                      native_project_id=binding['native_project_id'])
            binding['revision'] = revision
