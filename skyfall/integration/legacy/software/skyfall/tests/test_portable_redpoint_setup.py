"""Bounded, offline REDPOINT setup portability. Never run a simulator."""
from pathlib import Path
import shutil

import pytest

from skyfall.native_references import prepare_native_open
from skyfall.portable_workspace import open_workspace_package, write_workspace_package
from skyfall.project_package import ProjectPackageError
from skyfall.workspace import ProjectWorkspace


def sample():
    return {
        'schema_version': 1, 'name': 'Portable editor fixture',
        'speedup': 1.0, 'duration_s': 5.0, 'overrides': {},
    }


def save_host(folder, document):
    import json

    folder.mkdir()
    native = folder / 'tool.redpoint.json'
    native.write_text(json.dumps(document, allow_nan=False), encoding='utf-8')
    workspace = ProjectWorkspace()
    workspace.new('portable-editor-test', folder / 'editor.skyfall.json')
    workspace.add_native('editor-setup', 'REDPOINT', native)
    workspace.save()
    return workspace, native


def test_roundtrip_reopens_exact_native_editor_setup(tmp_path, monkeypatch):
    from redpoint.aircraft_project import create, load

    def no_launch(*args, **kwargs):
        raise AssertionError("Setup-only portability must not launch a process")

    monkeypatch.setattr('subprocess.Popen', no_launch)
    document = create('Example configuration', sample())
    original = tmp_path / 'original'
    host, native = save_host(original, document)
    before = native.read_bytes()
    target = tmp_path / 'portable.skyfall'
    write_workspace_package(host, target)
    shutil.rmtree(original)
    reopened = open_workspace_package(target)
    request = prepare_native_open(reopened, 'REDPOINT', 'editor-setup')
    assert Path(request.path).read_bytes() == before
    assert load(request.path) == document


@pytest.mark.parametrize('mode', ['asset', 'compiled', 'hidden-scenario', 'invalid'])
def test_unsupported_document_is_not_partially_packaged(tmp_path, mode):
    from redpoint.aircraft_project import create, validate

    document = create('Example configuration', sample())
    if mode == 'asset':
        document['assets'].append(dict(path='fixture.dat', role='fixture', sha256='a' * 64))
    elif mode == 'compiled':
        document['compiled_binding'] = 'a' * 64
    elif mode == 'hidden-scenario':
        document.update(schema_version=2, active_scenario='Default',
                        scenarios={'Default': sample(), 'Other': {
                            **sample(), 'viewer_command': ['local-viewer']}})
        validate(document)
    else:
        document['kind'] = 'unrecognized'
    workspace, _ = save_host(tmp_path / 'original', document)
    target = tmp_path / 'unsupported.skyfall'
    with pytest.raises(ProjectPackageError, match='REDPOINT setup'):
        write_workspace_package(workspace, target)
    assert not target.exists()
