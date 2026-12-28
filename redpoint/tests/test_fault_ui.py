import gc
import json
import tkinter as tk
from redpoint.scenario import default_scenario
from redpoint.scenario_ui import ScenarioEditor


def test_fault_editor_stage_apply_stale_busy_disable(monkeypatch):
    gc.collect()
    root=tk.Tk();root.withdraw()
    errors=[];busy=[False]
    monkeypatch.setattr('redpoint.fault_ui.messagebox.showerror',lambda *a,**kw:errors.append(a[1]))
    try:
        form=ScenarioEditor(root,default_scenario(),is_busy=lambda:busy[0]);e=form.faults
        e.example();assert 'fault_schedule' not in form.get()
        e.reload();assert not json.loads(e.editor.get('1.0','end'))['events']
        e.example();e.apply();assert len(form.get()['fault_schedule']['events'])==1
        before=form.get();e.apply();assert form.get()==before
        busy[0]=True;e.disable();assert 'active' in errors[-1] and form.get()==before
        e.apply();assert 'active' in errors[-1]
        busy[0]=False;form.vars['name'].set('changed');e.apply();assert 'changed' in errors[-1]
        e.reload();e.editor.delete('1.0','end');e.editor.insert('1.0','{}');e.apply()
        assert 'requires' in errors[-1]
        e.disable();assert 'fault_schedule' not in form.get()
        e.reload();assert not json.loads(e.editor.get('1.0','end'))['events']
    finally:root.destroy()
