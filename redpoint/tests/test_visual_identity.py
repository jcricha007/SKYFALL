import pytest
import struct
from redpoint.visual_identity import capture,verify


def binary_mesh():
    return b'\0'*80+struct.pack('<I12fH',1,0,0,1,0,0,0,1000,0,0,0,1000,0,0)


def test_changed_mesh_and_registration_refused(tmp_path):
    mesh=tmp_path/'mesh.stl';mesh.write_bytes(b'first')
    command=['viewer','project','-OxcartStl='+str(mesh),'-OxcartScale=1','-RedpointCgX=2']
    identity=capture(command);verify(identity,command)
    with pytest.raises(ValueError): verify(identity,[*command,'-RedpointCgY=3'])
    mesh.write_bytes(b'second')
    with pytest.raises(ValueError,match='changed'): verify(identity,command)


def test_legacy_missing_and_ambiguous():
    assert capture(['viewer','project']) is None
    with pytest.raises(ValueError): capture(['viewer','project','-OxcartStl=x','-OxcartStl=y'])


def test_preparation_pins_visual_bytes_and_cg_unknown_is_not_zero(tmp_path):
    import json,hashlib
    from redpoint.model import prepare
    from redpoint.scenario import default_scenario
    mesh=tmp_path/'mesh.stl';mesh.write_bytes(b'synthetic-mesh')
    scenario=default_scenario();scenario['viewer_command']=['viewer','project','-OxcartStl='+str(mesh)]
    run=prepare(scenario,tmp_path/'run')
    raw=(run/'visual-identity.json').read_bytes()
    assert json.loads(raw)['cg_stl_mm']==[None,None,None]
    assert json.loads((run/'run.json').read_text())['visual_identity_sha256']==hashlib.sha256(raw).hexdigest()


def test_registration_reader_rejects_duplicate_and_oversized_data(tmp_path):
    from redpoint.visual_identity import load_identity
    path=tmp_path/'visual.json';path.write_text('{"aircraft":"c172s","aircraft":"c152"}')
    with pytest.raises(ValueError,match='Duplicate'):load_identity(path)
    path.write_bytes(b' '*65537)
    with pytest.raises(ValueError,match='64 KiB'):load_identity(path)


def test_registration_requires_explicit_finite_cg_and_matching_reference(tmp_path):
    from redpoint.visual_identity import register
    from redpoint.reference_viewer import viewer_command
    mesh=tmp_path/'mesh.stl';mesh.write_bytes(binary_mesh())
    identity=register('c172s',mesh,[1.,2.,3.],.5)
    command=viewer_command({'viewer_command':['viewer','project']},identity,'c172s')
    assert '-RedpointCgX=1.0' in command and '-OxcartScale=0.5' in command
    for cg in ([None,0,0],[True,0,0],[float('nan'),0,0],[]):
        with pytest.raises(ValueError):register('c172s',mesh,cg)
    with pytest.raises(ValueError,match='does not match'):viewer_command({'viewer_command':['viewer','project']},identity,'c152')


def test_desktop_registration_saves_explicit_cg_without_cli(tmp_path,monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from types import SimpleNamespace
    from redpoint.reference_viewer_ui import VisualOptions
    from redpoint.visual_identity import load_identity
    root=tk.Tk();root.withdraw()
    workbench=SimpleNamespace(task_active=False,reference_setup=SimpleNamespace(get=lambda:{'aircraft':'c172s'}),
        scenario=lambda:{'viewer_command':['viewer','project']})
    panel=VisualOptions(root,workbench)
    mesh=tmp_path/'plane.stl';mesh.write_bytes(binary_mesh());saved=tmp_path/'identity.json'
    monkeypatch.setattr('redpoint.reference_viewer_ui.filedialog.askopenfilename',lambda **k:str(mesh))
    monkeypatch.setattr('redpoint.reference_viewer_ui.filedialog.asksaveasfilename',lambda **k:str(saved))
    try:
        panel.register_mesh()
        dialog=next(w for w in panel.winfo_children() if isinstance(w,tk.Toplevel))
        entries=[w for w in dialog.winfo_children() if isinstance(w,ttk.Entry)]
        for widget,value in zip(entries,['123','-4','5','1.5']):widget.delete(0,'end');widget.insert(0,value)
        next(w for w in dialog.winfo_children() if isinstance(w,ttk.Button) and w.cget('text')=='Save and select').invoke()
        assert panel.identity==load_identity(saved)
        assert panel.identity['visual']['cg_stl_mm']==[123.,-4.,5.] and panel.identity['visual']['scale']==1.5
    finally:root.destroy()


def test_registration_refuses_unrenderable_stl(tmp_path):
    from redpoint.visual_identity import register
    mesh=tmp_path/'invalid.stl'
    for raw in (b'solid ascii\nendsolid\n',binary_mesh()[:-1],binary_mesh()+b'extra',
                b'\0'*80+struct.pack('<I12fH',1,*([float('nan')]*12),0)):
        mesh.write_bytes(raw)
        with pytest.raises(ValueError):register('c172s',mesh,[0,0,0])
