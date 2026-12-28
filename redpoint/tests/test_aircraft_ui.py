import json
import tkinter as tk
import pytest

from redpoint.scenario import default_scenario
from redpoint.scenario_ui import ScenarioEditor


def test_aircraft_capture_apply_revision_and_stale_draft(monkeypatch):
    root=tk.Tk()
    try:
        form=ScenarioEditor(root,default_scenario());form.pack(fill='both',expand=True)
        editor=form.aircraft
        errors=[]
        monkeypatch.setattr('redpoint.aircraft_ui.messagebox.showerror',lambda *a,**k:errors.append(a[1]))
        editor.capture();d=editor.draft();editor.apply()
        assert not errors and form.get()['aircraft_definition']==d
        d['mass']['mass_kg']=1.1
        editor.editor.delete('1.0','end');editor.editor.insert('1.0',json.dumps(d));editor.apply()
        assert form.get()['aircraft_definition']['revision']==2
        assert form.get()['aircraft_definition']['mass']['mass_kg']==1.1
        form.vars['name'].set('edited scenario')
        editor.apply()
        assert errors and 'changed' in errors[-1]
        assert form.get()['aircraft_definition']['revision']==2
    finally:root.destroy()


def test_environment_apply_and_conflicting_draft(monkeypatch):
    root=tk.Tk()
    try:
        form=ScenarioEditor(root,default_scenario())
        env=form.physics_environment
        errors=[]
        monkeypatch.setattr('redpoint.environment_ui.messagebox.showerror',lambda *a,**k:errors.append(a[1]))
        data=json.loads(env.editor.get('1.0','end'));data['temperature_offset_c']=12
        env.editor.delete('1.0','end');env.editor.insert('1.0',json.dumps(data));env.apply()
        assert not errors and form.get()['flight_environment']['temperature_offset_c']==12
        form.vars['name'].set('edited while environment open');env.apply()
        assert 'changed' in errors[-1]
        env.disable();assert 'flight_environment' not in form.get()
    finally:root.destroy()
