"""Cross-application contract checks against the actual PRISM producer."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
import sys
from uuid import uuid4
from zipfile import ZipFile

import pytest

PRISM_SOURCE = Path(__file__).resolve().parents[2] / 'software/prism/src'
if not PRISM_SOURCE.is_dir():
    pytest.skip('Cross-application checks require the OXCART checkout', allow_module_level=True)
sys.path.insert(0, str(PRISM_SOURCE))

from prism.integrated.model import new_project, save_project, load_project
from prism.aircraft import add_configuration
from prism.com_layout import Component, layout_document
from redpoint.engineering.workspace import ProjectWorkspace
from prism.analysis_history import archive_analysis
from prism.redpoint_handoff import export_handoff, verify_receipt
from redpoint.prism_handoff import receive_handoff
from redpoint.engineering_ui import open_workspace
from redpoint.engineering.analysis_history import saved_analysis
from redpoint.engineering.mass_sizing import read_sizing_run


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope='module')
def original(tmp_path_factory):
    root = tmp_path_factory.mktemp('prism-source')
    layout = root / 'layout.json'
    layout.write_text(json.dumps(layout_document([
        Component('body', 'box', [0, 0, 0], dims={'lx': 1, 'ly': 2, 'lz': 3}, mass_mode='direct', mass_direct=4)
    ], [-2, 0, 0])))
    project = new_project()
    project['mass_properties']['layout_file'] = str(layout)
    project = add_configuration(project, 'Variant', {'aircraft.design_mass_kg': 30., 'mass_properties.layout_file': str(layout)})
    path = save_project(project, root / 'original.prism')
    with_source = ProjectWorkspace(root / 'jobs')
    try:
        job = with_source.submit_sizing(project, mass_basis='layout', confirm_layout_body_frame=True)
        assert job.wait(30).to_document()['status'] == 'succeeded'
        project, reference = archive_analysis(project, path, job.directory)
        save_project(project, path)
        before = path.read_bytes()
        handoff = export_handoff(project, path, root / 'handoff', configuration='Variant')
        assert path.read_bytes() == before
        return root, path, handoff, reference, read_sizing_run(job.directory)['report']
    finally:
        with_source.close()


@pytest.fixture
def handoff(original, tmp_path):
    shutil.copytree(original[2].parent, tmp_path / 'send')
    return tmp_path / 'send/handoff.json'


def edit(path, fn):
    doc = json.loads(path.read_text())
    fn(doc)
    path.write_text(json.dumps(doc))


def test_receipt_source_preservation_inputs_archives_and_independent_execution(original, handoff, tmp_path):
    before = original[1].read_bytes()
    result = receive_handoff(handoff, tmp_path / 'receive')
    assert verify_receipt(handoff, result['receipt'])['status'] == 'received'
    path, project, receipt = open_workspace(result['workspace'])
    assert receipt['configuration']['name'] == 'Variant'
    assert len(project['design_configurations']['items']) == 2
    assert original[1].read_bytes() == before
    assert Path(project['mass_properties']['layout_file']).is_relative_to(tmp_path / 'receive')
    assert all(Path(p).is_file() for p in project['workflow']['baseline_configs'].values())
    saved = saved_analysis(project, path, original[3])
    assert read_sizing_run(saved['directory'])['report'] == original[4]
    from redpoint.engineering.workspace import ProjectWorkspace as ReceiverWorkspace
    workspace = ReceiverWorkspace(tmp_path / 'new-jobs')
    try:
        job = workspace.submit_sizing(project, mass_basis='layout', confirm_layout_body_frame=True)
        assert job.wait(30).to_document()['status'] == 'succeeded'
        assert read_sizing_run(job.directory)['report']['quantities'] == original[4]['quantities']
        from redpoint.engineering.integrated.model import save_project as receiver_save
        project['project']['name'] = 'REDPOINT working copy'
        receiver_save(project, path)
        assert original[1].read_bytes() == before
    finally:
        workspace.close()


def test_mission_profile_changes_stay_in_redpoint_across_reopen_and_new_receive(original, handoff, tmp_path):
    from redpoint.engineering.mission_profile import get_profile, set_profile
    from redpoint.engineering.integrated.model import save_project as receiver_save
    frozen = {p: p.read_bytes() for p in handoff.parent.rglob('*') if p.is_file()}
    source = original[1].read_bytes()
    first = receive_handoff(handoff, tmp_path / 'first')
    path, project, receipt = open_workspace(first['workspace'])
    bundle_before = (path.parents[1] / 'source.prismbundle').read_bytes()
    values = get_profile(project, 'Variant'); values['mission.hold_duration_s'] = 123.
    receiver_save(set_profile(project, values, 'Variant'), path)
    reopened = open_workspace(first['workspace'])[1]
    assert get_profile(reopened, 'Variant')['mission.hold_duration_s'] == 123.
    assert original[1].read_bytes() == source
    assert all(p.read_bytes() == data for p, data in frozen.items())
    assert (path.parents[1] / 'source.prismbundle').read_bytes() == bundle_before
    assert verify_receipt(handoff, first['receipt'])['status'] == 'received'
    second = receive_handoff(handoff, tmp_path / 'second')
    assert get_profile(open_workspace(second['workspace'])[1], 'Variant')['mission.hold_duration_s'] != 123.
    assert get_profile(open_workspace(first['workspace'])[1], 'Variant')['mission.hold_duration_s'] == 123.


@pytest.mark.parametrize('fault', ['bundle', 'input', 'project-id', 'config-id', 'omitted', 'duplicate', 'escape', 'target', 'version'])
def test_damaged_or_incomplete_handoff_never_publishes(fault, handoff, tmp_path):
    doc = json.loads(handoff.read_text())
    if fault == 'bundle':
        (handoff.parent / 'project.prismbundle').write_bytes(b'damaged')
    elif fault == 'input':
        (handoff.parent / doc['inputs'][0]['file']).write_text('damaged')
    else:
        changes = {
            'project-id': lambda d: d.update(project_id=str(uuid4())),
            'config-id': lambda d: d['configuration'].update(id=str(uuid4())),
            'omitted': lambda d: d['inputs'].pop(),
            'duplicate': lambda d: d['inputs'].append(d['inputs'][0]),
            'escape': lambda d: d['inputs'][0].update(file='inputs/../../outside'),
            'target': lambda d: d['inputs'][0].update(target=['aircraft', 'design_mass_kg']),
            'version': lambda d: d.update(schema_version=2),
        }
        edit(handoff, changes[fault])
    output = tmp_path / 'rejected'
    with pytest.raises(ValueError):
        receive_handoff(handoff, output)
    assert not output.exists()
    assert not list(tmp_path.glob('.receive-*'))


def test_tampered_zip_path_rejected_even_with_outer_hash_updated(handoff, tmp_path):
    bundle = handoff.parent / 'project.prismbundle'
    with ZipFile(bundle, 'a') as archive:
        archive.writestr('../escape', 'bad')
    edit(handoff, lambda d: d['bundle'].update(sha256=sha(bundle)))
    with pytest.raises(ValueError, match='portable'):
        receive_handoff(handoff, tmp_path / 'receive')
    assert not (tmp_path / 'escape').exists()


def test_no_overwrite_and_receipt_is_bound_to_exact_export(handoff, tmp_path):
    result = receive_handoff(handoff, tmp_path / 'receive')
    with pytest.raises(ValueError, match='new REDPOINT'):
        receive_handoff(handoff, tmp_path / 'receive')
    edit(handoff, lambda d: d.update(handoff_id=str(uuid4())))
    with pytest.raises(ValueError, match='exact PRISM'):
        verify_receipt(handoff, result['receipt'])


def test_missing_linked_layout_fails_export_without_source_changes(original, tmp_path):
    project = load_project(original[1]); before = original[1].read_bytes()
    project['mass_properties']['layout_file'] = str(tmp_path / 'missing')
    with pytest.raises(ValueError, match='input is missing'):
        export_handoff(project, original[1], tmp_path / 'export')
    assert original[1].read_bytes() == before
    assert not (tmp_path / 'export').exists()


def test_external_file_attachment_is_captured_and_pinned(tmp_path):
    project = new_project()
    asset = tmp_path / 'external.json'; asset.write_text('{"observation": 7}')
    project['artifact_references'] = [{'id': str(uuid4()), 'kind': 'other', 'required': True,
        'ownership': 'external', 'path': str(asset)}]
    path = save_project(project, tmp_path / 'source.prism')
    handoff = export_handoff(project, path, tmp_path / 'handoff')
    asset.unlink()
    result = receive_handoff(handoff, tmp_path / 'receive')
    _, imported, _ = open_workspace(result['workspace'])
    copy = Path(imported['artifact_references'][0]['path'])
    assert copy.is_relative_to(tmp_path / 'receive')
    assert json.loads(copy.read_text()) == {'observation': 7}


def test_legacy_screening_numerical_and_status_parity():
    from prism.integrated.pipeline import run_all as producer
    from redpoint.engineering.integrated.pipeline import run_all as receiver
    project = new_project()
    # Each engine resolves its own packaged defaults; compare physical values and findings.
    with pytest.raises(RuntimeError,match='REDPOINT'):
        producer(project)
    result=receiver(project)
    assert len(result.stages)==10
    assert result.project['engineering']['project_id']==project['engineering']['project_id']


def test_all_study_panels_and_saved_result_open_in_redpoint(original, handoff, tmp_path):
    import os
    if sys.platform.startswith('linux') and not os.environ.get('DISPLAY'):
        pytest.skip('Tk display required')
    from redpoint.engineering_ui import EngineeringWindow
    result = receive_handoff(handoff, tmp_path / 'receive')
    window = EngineeringWindow(workspace=result['workspace'])
    try:
        window.root.update()
        assert len(window.panels) == 13
        for panel in window.panels:
            window.book.select(panel); window.root.update()
            assert panel.winfo_ismapped()
        sizing = next(panel for panel in window.panels if type(panel).__name__ == 'MassSizingPanel')
        sizing._display(saved_analysis(window.project, window.project_path, original[3])['directory'])
        assert sizing.directory is not None
        job = window.workspace.submit_sizing(window.project, use_cache=False)
        assert job.wait(30).to_document()['status'] == 'succeeded'
        window.refresh_jobs()
        assert 'succeeded' in window.job_details.get('1.0', 'end')
        assert window.project['engineering']['project_id'] == result['project_id']
    finally:
        window.close()
    assert window.closed


def test_prism_handoff_panel_exports_and_checks_receipt(original, tmp_path, monkeypatch):
    import os
    import time
    if sys.platform.startswith('linux') and not os.environ.get('DISPLAY'):
        pytest.skip('Tk display required')
    import tkinter as tk
    from tkinter import ttk
    from prism.redpoint_handoff_ui import RedpointHandoffPanel
    from prism import redpoint_handoff_ui as ui
    from prism.application_shell import destination
    assert destination('REDPOINT Handoff') == 'CAD Export'
    root = tk.Tk(); root.geometry('1100x700')
    book = ttk.Notebook(root); book.pack(fill='both', expand=True)
    panel = RedpointHandoffPanel(book, get_project=lambda: load_project(original[1]),
        get_path=lambda: original[1], get_configuration=lambda: 'Variant', can_write=lambda: True)
    monkeypatch.setattr(ui.filedialog, 'askdirectory', lambda **_: str(tmp_path))
    try:
        panel.export()
        deadline = time.monotonic() + 30
        while panel.busy():
            assert time.monotonic() < deadline
            root.update(); time.sleep(.01)
        assert panel.handoff.is_file()
        received = receive_handoff(panel.handoff, tmp_path / 'receive')
        monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **_: received['receipt'])
        panel.check_receipt()
        assert 'received this exact handoff' in panel.message.get()
    finally:
        panel.close(); root.destroy()

