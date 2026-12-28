import json
import time
import tkinter as tk
import pytest
pytest.importorskip('redpoint.aircraft_project',reason='Combined project/live UI requires PR499')
from redpoint.desktop import Workbench
from redpoint.reference_flight_ui import AIRCRAFT_LABELS
from redpoint import aircraft_project as p


def test_project_and_live_controls_in_real_workbench(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        d=p.create('Test project',w.scenario())
        w.aircraft_project.install(d)
        assert w.aircraft_project.flight_binding(w.scenario())['project_id']==d['id']
        path=tmp_path/'test.redpoint.json'
        monkeypatch.setattr('redpoint.aircraft_project_ui.filedialog.asksaveasfilename',lambda **k:str(path))
        w.aircraft_project.save(); assert p.load(path)['id']==d['id']
        assert w.aircraft_project.can_replace()
        w.aircraft_choice.set(next(iter(AIRCRAFT_LABELS)));w.select_aircraft();root.update()
        assert w.live_reference.winfo_manager()=='pack'
        request=w.reference_setup.get();request['duration_s']=.2;w.reference_setup.set_request(request)
        monkeypatch.setattr('redpoint.desktop.run_path',lambda:tmp_path/'run')
        w.live_reference.start()
        deadline=time.monotonic()+10
        while w.task_active and time.monotonic()<deadline: root.update();time.sleep(.01)
        assert not w.task_active
        doc=json.loads((tmp_path/'live-reference-run/reference.json').read_text())
        assert doc['execution']['live']
        assert len(w.samples)>0
    finally:
        w._project_close_accepted=True;w.close()
        if w.thread and w.thread.is_alive():w.thread.join(5)


def test_project_load_failure_preserves_editor(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        original=w.scenario();d=p.create('Test',original)
        real=w.configuration.set
        def fail(value):
            if value.get('name')=='bad': raise ValueError('injected')
            real(value)
        monkeypatch.setattr(w.configuration,'set',fail)
        d['scenario']['name']='bad'
        with pytest.raises(ValueError): w.aircraft_project.install(d)
        assert w.scenario()==original and w.aircraft_project.document is None
    finally: w.close()
