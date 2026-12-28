import json
import math
import struct
import threading
import time
from types import SimpleNamespace
import pytest
from redpoint import reference_geometry as g
from redpoint.visual_identity import sha256,load_identity
from redpoint.reference_viewer import viewer_command


@pytest.mark.parametrize('aircraft',g.AIRCRAFT)
def test_real_builder_exports_all_reference_aircraft_with_finite_registered_geometry(tmp_path,aircraft):
    output=tmp_path/aircraft;identity=g.export(aircraft,output)
    assert identity==load_identity(output/'visual-identity.json')
    receipt=json.loads((output/'export.json').read_text());metadata=json.loads((output/'geometry.json').read_text())
    assert receipt['state']=='completed' and receipt['physical_qualification']=='not_assessed'
    assert all(sha256(output/name)==pin for name,pin in receipt['artifacts'].items())
    raw=(output/'aircraft.stl').read_bytes();triangles=struct.unpack_from('<I',raw,80)[0]
    assert triangles==metadata['triangles'] and len(raw)==84+50*triangles and triangles>1000
    assert all(math.isfinite(v) for row in struct.iter_unpack('<12fH',raw[84:]) for v in row[:12])
    assert metadata['compatibility']['hinge_groups_excluded_from_vector_pivot_offset']>=3
    assert all(abs(sum(x*x for x in control['axis_stl'])-1)<1e-8 for control in metadata['control_pivots'])
    assert identity['visual']['cg_stl_mm']==[0,0,0]
    viewer_command({'viewer_command':['viewer','project']},identity,aircraft)
    if aircraft=='c172s':
        assert metadata['cockpit_eye_stl_mm']==[160,-260,660]
        assert metadata['bounds_stl_mm'][1][1]-metadata['bounds_stl_mm'][0][1]==pytest.approx(11220,abs=.1)
        assert metadata['bounds_stl_mm'][0][0]<-2000 and metadata['bounds_stl_mm'][1][0]>5000
    with pytest.raises(FileExistsError):g.export(aircraft,output)


def test_cancel_and_unknown_aircraft_do_not_launch_or_create_output(tmp_path,monkeypatch):
    monkeypatch.setattr(g.subprocess,'Popen',lambda *a,**k:pytest.fail('Unexpected process'))
    stop=threading.Event();stop.set()
    with pytest.raises(InterruptedError):g.export('c172s',tmp_path/'cancelled',stop_event=stop)
    with pytest.raises(ValueError):g.export('unknown',tmp_path/'unknown')
    assert list(tmp_path.iterdir())==[]


def test_cancel_running_export_kills_only_owned_child_and_retains_failure(tmp_path,monkeypatch):
    stop=threading.Event()
    class Process:
        returncode=None;killed=False
        def poll(self):stop.set();return self.returncode
        def kill(self):self.killed=True;self.returncode=-1
        def wait(self,**kwargs):return self.returncode
    process=Process();monkeypatch.setattr(g.subprocess,'Popen',lambda *a,**k:process)
    with pytest.raises(InterruptedError):g.export('c172s',tmp_path/'cancelled',stop_event=stop)
    assert process.killed
    assert json.loads((tmp_path/'cancelled/export.json').read_text())['state']=='cancelled'


def test_failed_child_cleanup_still_retains_a_failed_receipt(tmp_path,monkeypatch):
    stop=threading.Event()
    class Process:
        def poll(self):stop.set();return None
        def kill(self):raise OSError('owned child could not be stopped')
    monkeypatch.setattr(g.subprocess,'Popen',lambda *a,**k:Process())
    with pytest.raises(RuntimeError,match='cleanup could not be confirmed'):
        g.export('c172s',tmp_path/'failed-cleanup',stop_event=stop)
    receipt=json.loads((tmp_path/'failed-cleanup/export.json').read_text())
    assert receipt['state']=='failed' and 'owned child' in receipt['cleanup_error']


@pytest.mark.parametrize('change',['unchanged','aircraft','cancel','destroy'])
def test_geometry_ui_applies_only_current_result_and_cancels_on_close(tmp_path,monkeypatch,change):
    import tkinter as tk
    from redpoint.reference_viewer_ui import VisualOptions
    root=tk.Tk();root.withdraw();selected=['c172s'];release=threading.Event();entered=threading.Event()
    workbench=SimpleNamespace(task_active=False,reference_setup=SimpleNamespace(get=lambda:{'aircraft':selected[0]}))
    panel=VisualOptions(root,workbench);old={'previous':True};panel.identity=old
    monkeypatch.setattr('redpoint.reference_viewer_ui.filedialog.askdirectory',lambda **k:str(tmp_path))
    def export(aircraft,output,*,stop_event):
        entered.set()
        while not release.wait(.01):
            if stop_event.is_set():raise InterruptedError('Cancelled')
        return {'aircraft':aircraft,'fixture':True}
    monkeypatch.setattr(g,'export',export)
    try:
        panel.generate_geometry();job=panel.geometry_job;assert entered.wait(2)
        if change=='aircraft':selected[0]='c152'
        if change=='cancel':panel.cancel_geometry()
        if change=='destroy':panel.destroy()
        release.set();job['thread'].join(2);assert not job['thread'].is_alive()
        if change=='destroy':assert job['stop'].is_set();return
        deadline=time.monotonic()+2
        while panel.geometry_job is not None and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert panel.geometry_job is None
        assert panel.identity==({'aircraft':'c172s','fixture':True} if change=='unchanged' else old)
    finally:release.set();root.destroy()
