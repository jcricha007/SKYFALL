from copy import deepcopy
import csv
import io
import json
from pathlib import Path

import numpy as np
import pytest

from redpoint.flight_environment import (default_environment,validate_environment,WindField,
    SensorChannel,terrain_height,EnvironmentRuntime)
from redpoint.scenario import default_scenario
from redpoint.model import prepare,resolve
from redpoint.physics_cases import engine,initialize
from redpoint.session import run_session


def test_gust_direction_and_seeded_field_independent_of_call_order():
    e=default_environment();e['gusts']=[dict(start_s=2,duration_s=4,amplitude_ned_mps=[2,-4,1])]
    w=WindField(e,[1,2,3])
    assert w.at(2,0)==[1,2,3] and w.at(6,0)==[1,2,3]
    assert w.at(4,0)==[3,-2,4]
    e['turbulence'].update(model='spectral-disturbance',sigma_ned_mps=[1,2,3])
    a,b=WindField(e,[0,0,0]),WindField(e,[0,0,0])
    for t in [1.,.5,2.,1.]:assert a.at(t,10)==b.at(t,10)
    other=deepcopy(e);other['seed']=2
    assert a.at(1,10)!=WindField(other,[0,0,0]).at(1,10)


def test_sensor_clock_bias_delay_freeze_and_truth_isolation():
    e=default_environment();e['sensors'].update(sample_hz=10,delay_s=.2,gyro_bias_rad_s=[1,2,3],airspeed_bias_mps=4)
    c=SensorChannel(e)
    original=dict(timestamp=0.,imu=dict(gyro=[0,0,0],accel_body=[0,0,-9.8]),
                  position=[1,2,3],attitude=[0,0,0],velocity=[0,0,0],airspeed=10.)
    raw=deepcopy(original)
    first=c.apply(original)
    assert original==raw and first['imu']['gyro']==[1,2,3] and first['airspeed']==14
    for i in range(1,6):
        p=deepcopy(raw);p['timestamp']=i*.1;p['airspeed']=10+i
        result=c.apply(p)
    assert result['timestamp']==.5 and result['position']==raw['position']
    assert c.sample_time==pytest.approx(.3) and result['airspeed']==17
    with pytest.raises(RuntimeError,match='clock'):c.apply(p)
    e['sensors']['dropout_probability']=1.;frozen=SensorChannel(e)
    assert frozen.apply(raw)['airspeed']==14
    p['timestamp']=1.;p['airspeed']=100
    assert frozen.apply(p)['airspeed']==14 and frozen.freezes==1


@pytest.mark.parametrize('change',[
    lambda e:e.update(seed=True),lambda e:e.update(temperature_offset_c=float('nan')),
    lambda e:e['sensors'].update(sample_hz=0),lambda e:e['sensors'].update(delay_s=3),
    lambda e:e['turbulence'].update(model='Dryden'),
])
def test_invalid_environment_fails_before_run(change):
    e=default_environment();change(e)
    with pytest.raises(ValueError):validate_environment(e)


def test_terrain_height_bounds_and_native_ground_elevation(tmp_path):
    terrain=dict(north_m=[-100,100],east_m=[-100,100,200,400],
                 values=[[0,0,10,10],[0,0,10,10]],source='synthetic level patches')
    assert terrain_height(terrain,0,150)==5
    with pytest.raises(RuntimeError,match='coverage'):terrain_height(terrain,101,0)
    e=default_environment();e['terrain']=terrain;validate_environment(e)
    run=prepare(default_scenario(),tmp_path/'r');f,p=engine(run,.004)
    initialize(f,p,altitude=p['environment']['home']['alt_m']+20)
    lon=p['environment']['home']['lon']+300/(111319.5*np.cos(np.radians(p['environment']['home']['lat'])))
    f['ic/long-gc-deg']=lon;f.run_ic()
    env=EnvironmentRuntime(e,p);env.configure(f);env.before_step(f,0)
    assert env.last_ground==pytest.approx(10)
    assert f['position/terrain-elevation-asl-ft']*.3048==pytest.approx(p['environment']['home']['alt_m']+10,abs=1e-6)
    # A slope close to contact fails visibly instead of using a horizontal normal.
    f['ic/long-gc-deg']=p['environment']['home']['lon']+150/(111319.5*np.cos(np.radians(p['environment']['home']['lat'])))
    f['ic/h-sl-ft']=(p['environment']['home']['alt_m']+6)/.3048;f.run_ic()
    with pytest.raises(RuntimeError,match='Sloped'):env.before_step(f,0)


def test_weather_native_reproducibility_and_sensor_evidence(tmp_path):
    s=default_scenario();e=default_environment();s['flight_environment']=e
    e['gusts']=[dict(start_s=1,duration_s=5,amplitude_ned_mps=[2,-1,1])]
    e['turbulence'].update(model='spectral-disturbance',sigma_ned_mps=[.1,.2,.1])
    e['temperature_offset_c']=20
    e['sensors'].update(sample_hz=250,airspeed_bias_mps=3,gyro_bias_rad_s=[.01,0,0])
    a=run_session(s,tmp_path/'a',smoke=True);b=run_session(s,tmp_path/'b',smoke=True)
    assert (a/'truth.csv').read_bytes()==(b/'truth.csv').read_bytes()
    assert (a/'sensor-output.csv').read_bytes()==(b/'sensor-output.csv').read_bytes()
    truth=list(csv.DictReader((a/'truth.csv').open()));sensed=list(csv.DictReader((a/'sensor-output.csv').open()))
    assert len(truth)==len(sensed)
    for t,m in zip(truth,sensed):
        assert float(m['airspeed_mps'])-float(t['airspeed'])==pytest.approx(3)
        assert float(m['gyro_x'])-float(t['p'])==pytest.approx(.01)
    from redpoint.wind_check import check_wind
    result=check_wind(a)
    assert result['status']=='matched' and result['wind_basis']=='recorded-per-sample'
    plain=default_scenario();plain['flight_environment']=default_environment()
    c=run_session(plain,tmp_path/'c',smoke=True)
    assert (a/'truth.csv').read_bytes()!=(c/'truth.csv').read_bytes()


def test_native_atmosphere_properties_and_level_contact(tmp_path):
    run=prepare(default_scenario(),tmp_path/'r');f,p=engine(run,.004)
    initialize(f,p,altitude=p['environment']['home']['alt_m']+.04,speed=0,alpha=0,elevator=0,throttle=0)
    temperature=f['atmosphere/T-R'];density=f['atmosphere/rho-slugs_ft3']
    assert abs(f['forces/fbz-gear-lbs'])>1
    e=default_environment();e['temperature_offset_c']=20;e['pressure_sl_pa']=95000
    env=EnvironmentRuntime(e,p);env.configure(f);f.run_ic()
    assert f['atmosphere/T-R']-temperature==pytest.approx(36,abs=1e-6)
    assert f['atmosphere/P-sl-psf']*47.88025898==pytest.approx(95000,abs=1e-6)
    assert f['atmosphere/rho-slugs_ft3']<density


def test_saddle_terrain_cannot_masquerade_as_level_contact(tmp_path):
    run=prepare(default_scenario(),tmp_path/'r');f,p=engine(run,.004)
    initialize(f,p,altitude=p['environment']['home']['alt_m']+1,speed=0,alpha=0,elevator=0,throttle=0)
    e=default_environment()
    e['terrain']=dict(north_m=[-1,1],east_m=[-1,1],values=[[1,-1],[-1,1]],source='synthetic saddle')
    validate_environment(e)
    with pytest.raises(RuntimeError,match='Sloped'):EnvironmentRuntime(e,p).before_step(f,0)


def test_recorded_xml_and_scenario_hashes_detect_mutation(tmp_path):
    from redpoint.inspection import inspect_run
    run=run_session(default_scenario(),tmp_path/'r',smoke=True)
    assert inspect_run(run)['consistent']
    path=run/'scenario.json';original=path.read_bytes();path.write_bytes(original+b' ')
    assert not inspect_run(run)['consistent'];path.write_bytes(original)
    path=next((run/'jsbsim_root/aircraft').glob('*/*.xml'));path.write_text(path.read_text()+'\n')
    assert not inspect_run(run)['consistent']
