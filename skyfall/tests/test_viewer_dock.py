import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import tkinter as tk
import pytest
import json
from skyfall.viewer_dock import ViewerDock, Windows, poll_window_receipt


def test_transient_unreal_receipt_lock_retries_inside_original_deadline(tmp_path):
    request = dict(receipt=tmp_path/"window.json", process=object(), deadline=100.)
    def locked(*args):
        raise PermissionError(13, "Receipt still open")
    api = SimpleNamespace(reported_window=locked)
    assert poll_window_receipt(api, request, 1.) is None
    assert poll_window_receipt(api, request, 1.9) is None
    with pytest.raises(PermissionError):
        poll_window_receipt(api, request, 2.)
    api.reported_window = lambda *args: 42
    assert poll_window_receipt(api, request, 2.) == 42
    assert "receipt_retry_until" not in request
    api.reported_window = locked
    assert poll_window_receipt(api, request, 99.9) is None
    with pytest.raises(PermissionError):
        poll_window_receipt(api, request, 100.)
    assert request["deadline"] == 100.


def test_receipt_rejects_foreign_stale_and_oversized_handles(tmp_path):
    api=Windows.__new__(Windows);api.owns=lambda handle,process:handle==42
    process=SimpleNamespace(pid=12,poll=lambda:None);path=tmp_path/'window.json'
    assert api.reported_window(path,process) is None
    path.write_text('{');assert api.reported_window(path,process) is None
    good=dict(schema_version=1,kind='redpoint-viewer-window',pid=12,handle='42')
    for field,value in [('pid',13),('pid',True),('handle','43'),('handle','-1'),('handle','0'),('handle','9'*21),('handle','42.0')]:
        path.write_text(json.dumps({**good,field:value}))
        with pytest.raises(ValueError):api.reported_window(path,process)
    path.write_text(json.dumps(good));assert api.reported_window(path,process)==42
    path.write_text(' '*4097)
    with pytest.raises(ValueError,match='4 KiB'):api.reported_window(path,process)


def test_cancel_during_parenting_restores_window(tmp_path):
    root=tk.Tk();root.withdraw();parent=tk.Frame(root);parent.pack()
    stop=threading.Event();restored=[];errors=[]
    api=SimpleNamespace(reported_window=lambda *a:42,attach=lambda *a:{'parent':1},
        resize=lambda *a:stop.set() or True,restore=lambda *a:restored.append(a))
    dock=ViewerDock(parent,api=api);process=SimpleNamespace(pid=12,poll=lambda:None)
    def attach():
        try:dock.attach(process,stop,tmp_path/'window.json')
        except Exception as exc:errors.append(exc)
    worker=threading.Thread(target=attach);worker.start()
    try:
        pump(root,lambda:not worker.is_alive())
        assert errors and len(restored)==1 and dock.current is None
    finally:stop.set();root.destroy();worker.join(2)


def pump(root,condition,seconds=5):
    deadline=time.monotonic()+seconds
    while not condition() and time.monotonic()<deadline:root.update();time.sleep(.01)
    assert condition()


def test_cancelled_or_stale_requests_never_attach_a_window(tmp_path):
    root=tk.Tk();root.withdraw();parent=tk.Frame(root);parent.pack()
    api=SimpleNamespace(reported_window=lambda *args:pytest.fail('Cancelled request searched for a window'))
    dock=ViewerDock(parent,api=api);stop=threading.Event();errors=[]
    process=SimpleNamespace(pid=12,poll=lambda:None)
    def attach():
        try:dock.attach(process,stop,tmp_path/'window.json')
        except Exception as exc:errors.append(exc)
    worker=threading.Thread(target=attach);worker.start()
    try:
        stop.set();pump(root,lambda:not worker.is_alive())
        assert errors and dock.current is None
    finally:root.destroy();worker.join(2)


def test_ownership_and_dpi_refused_before_window_mutation():
    api=Windows.__new__(Windows);api.owns=lambda *a:False
    with pytest.raises(RuntimeError,match='ownership'):api.attach(1,2,object())
    api.owns=lambda *a:True
    api.api=SimpleNamespace(GetWindowDpiAwarenessContext=lambda handle:handle,AreDpiAwarenessContextsEqual=lambda *a:False)
    with pytest.raises(RuntimeError,match='DPI'):api.attach(1,2,object())


@pytest.mark.skipif(sys.platform!='win32',reason='Windows child-window API')
def test_real_owned_process_embeds_resizes_and_restores(tmp_path):
    child=tmp_path/'owned_window.py'
    child.write_text("""import tkinter as tk
import ctypes,json,os,sys
from pathlib import Path
r=tk.Tk();r.title('SKYFALL owned embedding fixture');r.geometry('320x240')
tk.Label(r,text='Owned native window').pack();r.update()
u=ctypes.WinDLL('user32');u.GetParent.argtypes=[ctypes.c_void_p];u.GetParent.restype=ctypes.c_void_p
handle=u.GetParent(r.winfo_id())
Path(sys.argv[1]).write_text(json.dumps(dict(schema_version=1,kind='redpoint-viewer-window',pid=os.getpid(),handle=str(handle))))
r.after(20000,r.destroy);r.mainloop()
""")
    root=tk.Tk();root.geometry('640x400');parent=tk.Frame(root);parent.pack(fill='both',expand=True)
    parent.rowconfigure(0,weight=1);parent.columnconfigure(0,weight=1)
    dock=ViewerDock(parent);stop=threading.Event();result=[];errors=[]
    with (tmp_path/'child.log').open('w') as log:
        process=subprocess.Popen([sys._base_executable,str(child),str(tmp_path/'window.json')],stdout=log,stderr=log)
        def attach():
            try:result.append(dock.attach(process,stop,tmp_path/'window.json'))
            except Exception as exc:errors.append(exc)
        worker=threading.Thread(target=attach);worker.start()
        try:
            pump(root,lambda:not worker.is_alive(),10)
            assert not errors,errors
            handle=result[0]['window'];api=dock.api
            assert api.pid(handle)==process.pid and api.api.GetParent(handle)==dock.surface.winfo_id()
            assert api.api.GetWindowLongPtrW(handle,-16)&0x40000000
            root.geometry('820x520');root.update();dock.resize()
            from ctypes import byref
            from ctypes.wintypes import RECT
            outer=RECT();inner=RECT()
            assert api.api.GetClientRect(dock.surface.winfo_id(),byref(outer)) and api.api.GetClientRect(handle,byref(inner))
            assert (outer.right,outer.bottom)==(inner.right,inner.bottom)
            previous=dock.current['previous']['parent'];dock.destroy();root.update()
            assert api.api.GetParent(handle)==previous and stop.is_set()
            assert process.poll() is None # Hosting never kills a process.
        finally:
            stop.set()
            if process.poll() is None:process.terminate()
            process.wait(timeout=5);worker.join(2);root.destroy()
