import json
from redpoint import tk_check
import pytest


def test_partial_initialization_failure_is_retained_and_never_reported_passed(tmp_path,monkeypatch):
    class Root:
        def __init__(self):self.tk=self
        def call(self,*args):return 'test runtime'
        def withdraw(self):pass
        def update_idletasks(self):pass
        def destroy(self):pass
    calls=[]
    def create():
        calls.append(1)
        if len(calls)==2:raise tk_check.tk.TclError('missing auto.tcl')
        return Root()
    monkeypatch.setattr(tk_check.tk,'Tk',create)
    monkeypatch.setattr(tk_check,'runtime_files',lambda:[{'path':'auto.tcl','sha256':'a'*64}])
    path=tmp_path/'result.json';report=tk_check.check(path,3)
    assert report['status']=='failed' and len(report['attempts'])==3
    assert report['attempts'][1]['error']=='missing auto.tcl'
    assert report==json.loads(path.read_text())
    with pytest.raises(FileExistsError):tk_check.check(path,3)
    assert len(calls)==3
