import tkinter as tk
import pytest
from redpoint.desktop import Workbench
from redpoint import aircraft_project as p


def test_scenario_picker_preserves_edits_and_exposes_exact_design(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        d=p.create('Scenarios',w.scenario(),design_id='HELIX',design_revision='2',design_sha256='a'*64)
        panel=w.aircraft_project;panel.install(d)
        monkeypatch.setattr('redpoint.aircraft_project_ui.simpledialog.askstring',lambda *a,**k:'Approach')
        panel.add_scenario();assert panel.document['active_scenario']=='Approach'
        current=w.scenario();current['name']='Approach edit';w.configuration.set(current)
        panel.selected_scenario.set('Default');panel.switch_scenario()
        assert panel.document['scenarios']['Approach']['name']=='Approach edit'
        assert w.configuration.engineering_inputs.get_design()==d['design']
        panel.selected_scenario.set('Approach');panel.switch_scenario();assert w.scenario()['name']=='Approach edit'
        monkeypatch.setattr('redpoint.aircraft_project_ui.filedialog.asksaveasfilename',lambda **k:str(tmp_path/'project.json'))
        panel.save();assert p.load(tmp_path/'project.json')['active_scenario']=='Approach'
    finally:w._project_close_accepted=True;w.close()


def test_project_save_and_failed_replacement(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        original=w.scenario();d=p.create('Test',original);w.aircraft_project.install(d)
        path=tmp_path/'test.redpoint.json'
        monkeypatch.setattr('redpoint.aircraft_project_ui.filedialog.asksaveasfilename',lambda **k:str(path))
        w.aircraft_project.save();assert p.load(path)['id']==d['id']
        assert w.aircraft_project.can_replace()
        assert w.aircraft_project.flight_binding(w.scenario())['project_id']==d['id']
        real=w.configuration.set
        def fail(value):
            if value.get('name')=='bad':raise ValueError('injected')
            real(value)
        monkeypatch.setattr(w.configuration,'set',fail)
        candidate=p.create('Replacement',original);candidate['scenario']['name']='bad'
        with pytest.raises(ValueError):w.aircraft_project.install(candidate)
        assert w.scenario()==original and w.aircraft_project.document['id']==d['id']
    finally:w._project_close_accepted=True;w.close()


def test_attached_file_marks_unsaved_and_save_as_copies_assets(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        d=p.create('Portable',w.scenario());w.aircraft_project.install(d)
        original=tmp_path/'original';original.mkdir();copy=tmp_path/'copy';copy.mkdir()
        monkeypatch.setattr('redpoint.aircraft_project_ui.filedialog.asksaveasfilename',lambda **k:str(original/'p.json'))
        w.aircraft_project.save()
        asset=tmp_path/'design.stl';asset.write_bytes(b'fixture')
        monkeypatch.setattr('redpoint.aircraft_project_ui.filedialog.askopenfilename',lambda **k:str(asset))
        w.aircraft_project.attach()
        monkeypatch.setattr('redpoint.aircraft_project_ui.messagebox.askyesno',lambda *a,**k:False)
        assert not w.aircraft_project.can_replace()
        assert w.aircraft_project.flight_binding(w.scenario())['unsaved_changes']
        monkeypatch.setattr('redpoint.aircraft_project_ui.filedialog.asksaveasfilename',lambda **k:str(copy/'p.json'))
        w.aircraft_project.save(True)
        saved=p.load(copy/'p.json');assert len(saved['assets'])==1
        assert w.aircraft_project.can_replace()
        (copy/saved['assets'][0]['path']).write_bytes(b'changed')
        with pytest.raises(ValueError,match='Asset changed'):w.aircraft_project.flight_binding(w.scenario())
    finally:w._project_close_accepted=True;w.close()


def test_standalone_scenario_clears_prior_project_identity(tmp_path,monkeypatch):
    import json
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        d=p.create('Previous design',w.scenario());w.aircraft_project.install(d)
        other=dict(w.scenario(),name='Standalone');path=tmp_path/'scenario.json';path.write_text(json.dumps(other))
        monkeypatch.setattr('redpoint.aircraft_project_ui.messagebox.askyesno',lambda *a,**k:True)
        w.load_scenario(path)
        assert w.aircraft_project.document is None
        assert w.aircraft_project.flight_binding(w.scenario()) is None
        assert w.scenario()['name']=='Standalone'
    finally:w._project_close_accepted=True;w.close()


def test_invalid_draft_can_be_discarded_and_failed_replace_preserves_it(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        d=p.create('original',w.scenario());w.aircraft_project.install(d)
        w.configuration.editor.delete('1.0','end');w.configuration.editor.insert('1.0','{broken')
        monkeypatch.setattr('redpoint.aircraft_project_ui.messagebox.askyesno',lambda *a,**k:False)
        assert not w.aircraft_project.can_replace()
        real=w.configuration.set
        replacement=p.create('new',dict(d['scenario'],name='replacement'))
        def fail(value):
            if value['name']=='replacement':raise ValueError('injected')
            real(value)
        monkeypatch.setattr(w.configuration,'set',fail)
        with pytest.raises(ValueError,match='injected'):w.aircraft_project.install(replacement)
        assert w.configuration.editor.get('1.0','end-1c')=='{broken'
        assert w.aircraft_project.document['id']==d['id']
        monkeypatch.setattr(w.configuration,'set',real)
        w.aircraft_project.install(replacement)
        assert w.scenario()['name']=='replacement'
    finally:w._project_close_accepted=True;w.close()
