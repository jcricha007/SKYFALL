# UI regression moved from PRISM to the REDPOINT owner.
import gc
import json
import tkinter as tk
from tkinter import ttk
from uuid import uuid4
import pytest
from test_tvc_assessment import source


def test_physical_authoring_review_snapshot_import_export_and_identity(source,tmp_path,monkeypatch):
    from redpoint.engineering.six_dof_ui import SixDOFPanel
    from redpoint.engineering import six_dof_ui, mass_sizing_ui
    from redpoint.engineering.workspace import ProjectWorkspace
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    root.withdraw();workspace=ProjectWorkspace(tmp_path/'jobs');errors=[];panel=None
    monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(str(a)))
    try:
        panel=SixDOFPanel(ttk.Notebook(root),workspace=workspace,get_project=lambda:source[0],get_path=lambda:None,set_project=lambda *a,**kw:None,can_write=lambda:True)
        panel.set_source(source[1]);panel.physical_draft();panel.preview_authority()
        assert 'local_rank' in panel.summary.get('1.0','end') and panel.directory is None and panel.job is None
        d=json.loads(panel.definition_editor.get('1.0','end'));panel.confirm.set(True)
        d['physical_actuation']['channels'][0]['time_constant_s']=.07
        panel.definition_editor.delete('1.0','end');panel.definition_editor.insert('1.0',json.dumps(d))
        panel.run();assert errors and panel.job is None and not panel.confirm.get();errors.clear()
        file=tmp_path/'definition.json'
        monkeypatch.setattr(six_dof_ui.filedialog,'asksaveasfilename',lambda **kw:str(file))
        panel.export_definition();assert json.loads(file.read_text())==d
        before=file.read_bytes();panel.export_definition();assert errors and file.read_bytes()==before;errors.clear()
        invalid=tmp_path/'invalid.json';invalid.write_text('{}')
        monkeypatch.setattr(six_dof_ui.filedialog,'askopenfilename',lambda **kw:str(invalid))
        panel.import_definition();assert errors and json.loads(panel.definition_editor.get('1.0','end'))==d;errors.clear()
        monkeypatch.setattr(six_dof_ui.filedialog,'askopenfilename',lambda **kw:str(file))
        panel.confirm.set(True);panel.import_definition();assert not panel.confirm.get()
        panel.get_project_identity=lambda:str(uuid4());panel.confirm.set(True);panel.run()
        assert errors and 'different project' in errors[-1] and panel.job is None
    finally:
        if panel:panel.close()
        workspace.close();root.destroy();gc.collect()
