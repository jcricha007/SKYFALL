"""Receiving desktop owns flight inputs and wave studies without changing native scenarios."""
from copy import deepcopy
from test_desktop import workbench
from test_mission_profile_ui import profile_editor
from redpoint.engineering.flight_inputs import get_profile
from redpoint.engineering.integrated.model import load_project


def test_flight_inputs_save_and_reopen_without_mutating_native_scenario(profile_editor,workbench):
    owner,mission,path=profile_editor;panel=owner.panels[1]
    scenario=deepcopy(workbench.scenario());original=deepcopy(owner.project)
    owner.book.select(panel);workbench.root.update()
    assert panel.configuration.get()=='Cruise'
    assert 'required CL' in panel.metrics.get()
    panel.variables['aerodynamics.zero_lift_drag_coefficient'].set('.042')
    panel.save_button.invoke()
    assert 'saved in REDPOINT' in panel.message.get()
    assert get_profile(load_project(path),'Cruise')['aerodynamics.zero_lift_drag_coefficient']==.042
    assert get_profile(load_project(path))==get_profile(original)
    assert workbench.scenario()==scenario
    owner.load(path.parent)
    assert owner.panels[1].variables['aerodynamics.zero_lift_drag_coefficient'].get()=='0.042'


def test_invalid_busy_stale_flight_inputs_preserve_disk(profile_editor,monkeypatch):
    owner,mission,path=profile_editor;panel=owner.panels[1];before=path.read_bytes()
    panel.variables['propulsion.installed_thrust_factor'].set('2')
    assert not panel.apply() and path.read_bytes()==before
    panel.variables['propulsion.installed_thrust_factor'].set('.9')
    monkeypatch.setattr(panel.workspace,'ready_to_close',lambda:False)
    assert not panel.apply() and path.read_bytes()==before
    monkeypatch.setattr(panel.workspace,'ready_to_close',lambda:True)
    owner.project['propulsion']['installed_thrust_factor']=.8
    assert not panel.apply() and 'reload' in panel.message.get()
    assert path.read_bytes()==before


def test_wave_window_captures_selected_configuration_and_closes_with_owner(profile_editor):
    owner,mission,path=profile_editor;before=path.read_bytes()
    window=owner.open_wave_drag();area=owner.open_area_rule();owner.root.update()
    assert area.project['flight_condition']['mach']==.8
    area.station_count.set('21');area.mach.set('1.2');area.analyze()
    assert area.analysis is not None and area.analysis.mach_angle_deg is not None
    assert window.project['flight_condition']['mach']==.8
    owner.project['flight_condition']['mach']=1.7
    assert window.project['flight_condition']['mach']==.8
    owner._close_auxiliary_windows()
    assert not window.window.winfo_exists() and not area.window.winfo_exists() and path.read_bytes()==before
