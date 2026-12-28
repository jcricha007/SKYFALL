"""Synthetic API-shaped fixtures test plumbing, not meteorological accuracy."""
from copy import deepcopy
import json
import math
import pytest

from redpoint.aircraft_definition import digest
from redpoint.historical_weather import conditions, make_snapshot, query, attach, load, fetch
from redpoint.flight_environment import default_environment, validate_environment, WindField, EnvironmentRuntime
from redpoint.model import resolve, prepare
from redpoint.scenario import default_scenario


def snapshot():
    home=resolve(default_scenario())[0]['environment']['home']
    request=query(home['lat'],home['lon'],'2025-01-15')
    raw=dict(latitude=home['lat'],longitude=home['lon'],elevation=100.,utc_offset_seconds=0,
        hourly_units={'temperature_2m':'°C','pressure_msl':'hPa','wind_speed_10m':'m/s','wind_direction_10m':'°'},
        hourly=dict(time=[f'2025-01-15T{i:02}:00' for i in range(24)],
            temperature_2m=[20.]*24,pressure_msl=[1000.]*24,
            wind_speed_10m=[10.]*24,wind_direction_10m=[90.]*24))
    return make_snapshot(raw,request,12)


def test_surface_conversion_and_native_wiring():
    item=snapshot(); values=conditions(item)
    assert values['wind_ned_mps']==pytest.approx([0,-10,0],abs=1e-12)
    assert values['temperature_offset_c']==pytest.approx(5.65)
    assert values['pressure_sl_pa']==100000
    scenario=attach(default_scenario(),item); model,_=resolve(scenario)
    assert model['environment']['wind_mps']==pytest.approx([0,-10,0],abs=1e-12)
    runtime=EnvironmentRuntime(scenario['flight_environment'],model)
    fake={};runtime.configure(fake)
    assert fake['atmosphere/delta-T']==pytest.approx(5.65*1.8)
    assert fake['atmosphere/P-sl-psf']==pytest.approx(100000/47.88025898)
    assert runtime.wind.at(0,0)==runtime.wind.at(500,1000)


@pytest.mark.parametrize('direction,expected',[(0,[-10,0,0]),(90,[0,-10,0]),(180,[10,0,0]),(270,[0,10,0]),(360,[-10,0,0])])
def test_meteorological_from_direction(direction,expected):
    item=snapshot(); item['response']['hourly']['wind_direction_10m']=[direction]*24
    item['response_sha256']=digest(item['response'])
    assert conditions(item)['wind_ned_mps']==pytest.approx(expected,abs=1e-12)


def test_replay_no_network_and_frozen_inputs(tmp_path,monkeypatch):
    import redpoint.historical_weather as weather
    monkeypatch.setattr(weather,'urlopen',lambda *a,**k:pytest.fail('Replay must not access network'))
    item=snapshot(); path=tmp_path/'snapshot.json';path.write_text(json.dumps(item))
    scenario=attach(default_scenario(),load(path)); item['selected_hour_utc']=13
    run=prepare(scenario,tmp_path/'run')
    saved=json.loads((run/'flight-environment.json').read_text())
    assert saved['historical_weather']['selected_hour_utc']==12
    assert saved['historical_weather']['response_sha256']==digest(saved['historical_weather']['response'])
    assert 'ERA5' in ' '.join(json.loads((run/'run.json').read_text())['limitations'])


@pytest.mark.parametrize('field,value',[('wind_speed_10m',None),('wind_speed_10m',-1),('pressure_msl',100000),('temperature_2m',float('nan'))])
def test_missing_or_out_of_range_values_rejected(field,value):
    item=snapshot();item['response']['hourly'][field][0]=value
    with pytest.raises(ValueError):
        item['response_sha256']=digest(item['response']);conditions(item)


def test_tampering_units_time_and_location_rejected():
    original=snapshot()
    for mutate in [lambda x:x['response']['hourly_units'].update(wind_speed_10m='km/h'),
                   lambda x:x['response'].update(utc_offset_seconds=3600),
                   lambda x:x['response']['hourly']['time'].reverse(),
                   lambda x:x.update(selected_hour_utc=True),
                   lambda x:x['request'].update(models='best_match')]:
        item=deepcopy(original);mutate(item);item['response_sha256']=digest(item['response'])
        with pytest.raises(ValueError):conditions(item)
    item=deepcopy(original);item['response']['elevation']=101
    with pytest.raises(ValueError,match='hash'):conditions(item)
    scenario=default_scenario();scenario['overrides'].setdefault('environment',{}).setdefault('home',{})['lat']=0
    with pytest.raises(ValueError,match='home'):attach(scenario,original)


def test_manual_environment_backwards_compatible_and_synthetic_effects_separate():
    env=default_environment();validate_environment(env)
    assert WindField(env,[1,2,3]).at(0,0)==[1,2,3]
    env['historical_weather']=snapshot();env['shear_ned_per_m']=[.01,0,0]
    assert WindField(env,[99,99,99]).at(5,100)==pytest.approx([1,-10,0],abs=1e-12)


def test_fetch_bounded_fixed_provider(monkeypatch):
    import redpoint.historical_weather as weather
    item=snapshot();calls=[]
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,size):
            assert size==1_000_001
            return json.dumps(item['response']).encode()
    def opener(url,timeout):calls.append((url,timeout));return Response()
    monkeypatch.setattr(weather,'urlopen',opener)
    request=item['request']; result=fetch(request['latitude'],request['longitude'],'2025-01-15',12)
    assert result['response_sha256']==item['response_sha256']
    assert calls[0][0].startswith(weather.ENDPOINT+'?')
    assert 'models=era5' in calls[0][0] and calls[0][1]==30


def test_network_failure_never_becomes_calm(monkeypatch):
    import redpoint.historical_weather as weather
    def fail(*args,**kwargs):raise OSError('offline')
    monkeypatch.setattr(weather,'urlopen',fail)
    with pytest.raises(OSError,match='offline'):fetch(35,-78,'2025-01-15',12)


def test_native_step_writes_ned_wind():
    scenario=attach(default_scenario(),snapshot()); model,_=resolve(scenario)
    runtime=EnvironmentRuntime(scenario['flight_environment'],model);home=model['environment']['home']
    class Engine(dict):
        def get_sim_time(self):return 0.
    engine=Engine({'position/lat-geod-deg':home['lat'],'position/long-gc-deg':home['lon'],
                   'position/h-sl-meters':home['alt_m']+100})
    runtime.before_step(engine,0)
    assert engine['atmosphere/wind-east-fps']==pytest.approx(-10/.3048)
    assert engine['atmosphere/wind-down-fps']==0


def test_real_jsbsim_atmosphere_and_repeated_native_smoke(tmp_path):
    from redpoint.physics_cases import engine, initialize
    from redpoint.session import run_session
    scenario=attach(default_scenario(),snapshot())
    prepared=prepare(scenario,tmp_path/'prepared'); f,model=engine(prepared,.004)
    initialize(f,model,altitude=model['environment']['home']['alt_m']+100)
    temperature=f['atmosphere/T-R'];density=f['atmosphere/rho-slugs_ft3']
    runtime=EnvironmentRuntime(scenario['flight_environment'],model);runtime.configure(f);f.run_ic()
    assert f['atmosphere/T-R']-temperature==pytest.approx(5.65*1.8,abs=1e-6)
    assert f['atmosphere/rho-slugs_ft3']<density
    a=run_session(scenario,tmp_path/'a',smoke=True);b=run_session(scenario,tmp_path/'b',smoke=True)
    assert (a/'truth.csv').read_bytes()==(b/'truth.csv').read_bytes()
    from redpoint.wind_check import check_wind
    assert check_wind(a)['status']=='matched'


def test_viewer_reports_effective_atmosphere_without_mutating_manual_settings():
    from redpoint.world import scene_document
    scenario=attach(default_scenario(),snapshot());model,_=resolve(scenario)
    scenario['world']=dict(schema_version=1,mode='cesium-ion',site_id='custom',ion_asset_id=2275207,
                           origin_height_ellipsoid_m=0,height_reference='synthetic test')
    scene=scene_document(scenario,model)
    assert scene['flight_environment']['temperature_offset_c']==pytest.approx(5.65)
    assert scene['flight_environment']['pressure_sl_pa']==100000
    assert scenario['flight_environment']['temperature_offset_c']==0


def test_weather_ui_import_apply_remove_and_cancel(tmp_path,monkeypatch):
    import tkinter as tk
    from redpoint.scenario_ui import ScenarioEditor
    root=tk.Tk();root.withdraw()
    try:
        form=ScenarioEditor(root,default_scenario());env=form.physics_environment
        path=tmp_path/'weather.json';path.write_text(json.dumps(snapshot()))
        errors=[]
        monkeypatch.setattr('redpoint.environment_ui.messagebox.showerror',lambda *a,**k:errors.append(a[1]))
        monkeypatch.setattr('redpoint.environment_ui.filedialog.askopenfilename',lambda **k:str(path))
        assert env.weather_import_button.cget('text')=='Import historical weather...'
        env.weather_import_button.invoke()
        import time
        deadline=time.monotonic()+5
        while env.weather_pending and time.monotonic()<deadline:
            root.update();time.sleep(.01)
        assert not env.weather_pending
        assert form.get().get('flight_environment') is None
        assert 'ERA5' in env.status.get() and '2025-01-15T12:00Z' in env.status.get()
        env.apply();assert not errors and form.get()['flight_environment']['historical_weather']
        before=env.editor.get('1.0','end')
        monkeypatch.setattr('redpoint.environment_ui.filedialog.askopenfilename',lambda **k:'')
        env.weather_import_button.invoke();assert env.editor.get('1.0','end')==before
        env.weather_remove_button.invoke();env.apply()
        assert not errors and 'historical_weather' not in form.get()['flight_environment']
    finally:root.destroy()


def test_cli_offline_attach_exclusive_output(tmp_path,capsys):
    from redpoint.cli import main
    source=tmp_path/'weather.json';source.write_text(json.dumps(snapshot()))
    output=tmp_path/'scenario.json'
    assert main(['weather-attach',str(source),str(output)])==0
    saved=output.read_bytes()
    assert main(['weather-attach',str(source),str(output)])==1
    assert output.read_bytes()==saved
    result=json.loads(saved)
    assert result['flight_environment']['historical_weather']['selected_hour_utc']==12


def test_select_frozen_hour_preserves_provenance_and_source(monkeypatch):
    import redpoint.historical_weather as weather
    monkeypatch.setattr(weather,'urlopen',lambda *a,**k:pytest.fail('Hour selection must stay offline'))
    item=snapshot();item['response']['hourly']['wind_direction_10m'][23]=270
    item['response']['hourly']['temperature_2m'][23]=10
    item['response_sha256']=digest(item['response']);original=deepcopy(item)
    selected=weather.select_hour(item,23)
    assert conditions(selected)['sample_utc']=='2025-01-15T23:00Z'
    assert conditions(selected)['wind_ned_mps']==pytest.approx([0,10,0],abs=1e-12)
    assert conditions(selected)['temperature_offset_c']==pytest.approx(-4.35)
    assert item==original
    assert {k:v for k,v in selected.items() if k!='selected_hour_utc'}=={k:v for k,v in item.items() if k!='selected_hour_utc'}
    selected['response']['hourly']['temperature_2m'][0]=0
    assert item==original
    for invalid in (-1,24,True,12.5,'12'):
        with pytest.raises(ValueError):weather.select_hour(item,invalid)
    item['response']['elevation']=200
    with pytest.raises(ValueError,match='hash'):weather.select_hour(item,2)


def test_weather_hour_review_stages_only_and_rejects_stale_draft(monkeypatch):
    import tkinter as tk
    from redpoint.scenario_ui import ScenarioEditor
    root=tk.Tk();root.withdraw()
    errors=[]
    monkeypatch.setattr('redpoint.environment_ui.messagebox.showerror',lambda *a,**k:errors.append(a[1]))
    monkeypatch.setattr('redpoint.historical_weather.urlopen',lambda *a,**k:pytest.fail('Review must stay offline'))
    try:
        form=ScenarioEditor(root,attach(default_scenario(),snapshot()));env=form.physics_environment
        original=form.get();draft=env.editor.get('1.0','end')
        env.weather_review_button.invoke()
        assert len(env.weather_hours.get_children())==24
        assert env.weather_hours.selection()==('12',)
        assert env.weather_hours.item('12')['values'][0]=='12:00'
        first=env.weather_review
        env.weather_review_button.invoke()
        assert not first.winfo_exists()
        env.weather_hours.selection_set('23');env.weather_stage_button.invoke()
        assert not errors and form.get()==original
        assert json.loads(env.editor.get('1.0','end'))['historical_weather']['selected_hour_utc']==23
        assert '2025-01-15T23:00Z' in env.status.get() and 'N/E/D wind' in env.status.get()
        env.apply();assert form.get()['flight_environment']['historical_weather']['selected_hour_utc']==23
        env.weather_review_button.invoke();env.weather_hours.selection_set('0')
        env.weather_review.destroy()
        assert form.get()['flight_environment']['historical_weather']['selected_hour_utc']==23
        env.weather_review_button.invoke();env.weather_hours.selection_set('0')
        env.remove_weather();removed=env.editor.get('1.0','end')
        env.weather_stage_button.invoke()
        assert 'draft changed' in errors[-1] and env.editor.get('1.0','end')==removed
        env.weather_review.destroy();env.weather_review_button.invoke()
        assert 'Import historical weather' in errors[-1]
    finally:root.destroy()


@pytest.mark.parametrize('interruption',['none','cancel','edit','scenario','reload','remove','remove_apply','disable','disable_apply','destroy','error'])
def test_weather_import_responsive_and_late_result_safe(tmp_path,monkeypatch,interruption):
    import threading
    import time
    import tkinter as tk
    import redpoint.historical_weather as weather
    from redpoint.scenario_ui import ScenarioEditor
    root=tk.Tk();root.withdraw()
    release=threading.Event();started=threading.Event();finished=threading.Event()
    errors=[];calls=[];ticks=[];sample=snapshot()
    monkeypatch.setattr('redpoint.environment_ui.messagebox.showerror',lambda *a,**k:errors.append(a[1]))
    monkeypatch.setattr('redpoint.environment_ui.filedialog.askopenfilename',lambda **k:'synthetic.json')
    def slow_load(path):
        calls.append(threading.get_ident());started.set()
        try:
            assert release.wait(5)
            if interruption=='error':raise OSError('synthetic unreadable file')
            return sample
        finally:finished.set()
    monkeypatch.setattr(weather,'load',slow_load)
    try:
        form=ScenarioEditor(root,default_scenario());env=form.physics_environment
        original=form.get();before=env.editor.get('1.0','end')
        env.weather_import_button.invoke()
        assert started.wait(2) and env.weather_pending
        env.weather();assert len(calls)==1
        root.after(1,lambda:ticks.append(True))
        deadline=time.monotonic()+1
        while not ticks and time.monotonic()<deadline:
            root.update();time.sleep(.005)
        assert ticks and env.weather_pending
        assert calls[0]!=threading.get_ident()
        env.apply();assert 'pending weather' in errors.pop()
        assert form.get()==original and env.editor.get('1.0','end')==before
        if interruption=='cancel':env.weather_cancel_button.invoke()
        elif interruption=='edit':env.editor.insert('end',' ')
        elif interruption=='scenario':
            changed=deepcopy(original);changed['name']='new scenario'
            env.get_scenario=lambda:changed
        elif interruption=='reload':env.reload()
        elif interruption in ('remove','remove_apply'):env.weather_remove_button.invoke()
        elif interruption in ('disable','disable_apply'):env.disable()
        elif interruption=='destroy':env.destroy()
        if interruption in ('cancel','reload','remove_apply','disable_apply'):
            env.apply();assert not errors
        expected=form.get()
        retained=None if interruption=='destroy' else env.editor.get('1.0','end')
        release.set();assert finished.wait(2)
        deadline=time.monotonic()+3
        while interruption!='destroy' and env.weather_pending and time.monotonic()<deadline:
            root.update();time.sleep(.01)
        root.update()
        assert form.get()==expected
        if interruption=='destroy':
            assert env.weather_poll is None
        else:
            assert not env.weather_pending
            assert str(env.weather_import_button.cget('state'))=='normal'
            if interruption=='none':
                assert json.loads(env.editor.get('1.0','end'))['historical_weather']==sample
                env.apply();assert form.get()['flight_environment']['historical_weather']
            else:assert env.editor.get('1.0','end')==retained
        if interruption=='error':assert errors==['synthetic unreadable file']
        else:assert not errors
    finally:
        release.set();finished.wait(2);root.destroy()
