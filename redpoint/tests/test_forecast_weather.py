"""Synthetic fixtures test integration, not weather accuracy."""
from datetime import datetime, timedelta
import json
import pytest
from redpoint import forecast_weather as w
from redpoint.aircraft_definition import digest
from redpoint.scenario import default_scenario
from redpoint.model import resolve, prepare
from redpoint.flight_environment import EnvironmentRuntime, default_environment, validate_environment


def snapshot():
    home=resolve(default_scenario())[0]['environment']['home']
    values={k:[float(max(lo,0))]*48 for k,(_,lo,hi) in w.FIELDS.items()}
    values.update(temperature_2m=[15.]*48,pressure_msl=[1013.25]*48,wind_speed_10m=[10.]*48,wind_direction_10m=[350.]*48)
    for i,p in enumerate(w.LEVELS):
        values[f'geopotential_height_{p}hPa']=[home['alt_m']+100+2000*i]*48
        values[f'wind_speed_{p}hPa']=[20.]*48
        values[f'wind_direction_{p}hPa']=[10.]*48
    values['time']=[(datetime(2026,1,1)+timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in range(48)]
    raw=dict(latitude=home['lat'],longitude=home['lon'],elevation=home['alt_m'],utc_offset_seconds=0,
             hourly_units={k:v[0] for k,v in w.FIELDS.items()},hourly=values)
    return w.make_snapshot(raw,w.query(home['lat'],home['lon']),'2026-01-01T12:00Z')


def test_vectors_intervals_coverage():
    item=snapshot();c=w.conditions(item);base=c['profile_min_asl_m']
    midpoint=w.wind_at_altitude(item,base+55)
    assert midpoint==pytest.approx([(a+b)/2 for a,b in zip(c['wind_ned_mps'],c['profile'][2]['wind_ned_mps'])])
    assert midpoint[0]<-14
    intervals=c['visual_intervals']
    assert intervals['rain_mm']['start_utc']=='2026-01-01T11:00:00+00:00'
    assert intervals['gust_max_mps']['statistic']=='max'
    assert intervals['shortwave_w_m2']['statistic']=='mean'
    assert intervals['visibility_m']['start_utc']==intervals['visibility_m']['end_utc']
    assert c['upper_air_temperature_applied'] is False
    for height in (base-1,c['profile_max_asl_m']+1):
        with pytest.raises(RuntimeError,match='coverage'):w.wind_at_altitude(item,height)


@pytest.mark.parametrize('field',['wind_speed_10m','pressure_msl','geopotential_height_700hPa','wind_speed_700hPa','wind_direction_700hPa'])
def test_missing_selected_required(field):
    item=snapshot();item['response']['hourly'][field][12]=None;item['response_sha256']=digest(item['response'])
    with pytest.raises(ValueError,match='Missing'):w.conditions(item)


def test_optional_missing_and_below_ground():
    item=snapshot();raw=item['response']
    raw['hourly']['rain'][12]=None;raw['hourly']['temperature_700hPa'][12]=None
    raw['hourly']['wind_speed_10m'][0]=None
    raw['hourly']['geopotential_height_1000hPa']=[raw['elevation']-100.]*48
    raw['hourly']['wind_speed_1000hPa']=[None]*48
    item['response_sha256']=digest(raw);c=w.conditions(item)
    assert c['visual']['rain_mm'] is None
    assert c['profile'][2]['pressure_hpa']==925


@pytest.mark.parametrize('mutation',[
    lambda x:x['response']['hourly_units'].update(wind_speed_10m='km/h'),
    lambda x:x['response']['hourly']['time'].reverse(),
    lambda x:x['response'].update(utc_offset_seconds=3600),
    lambda x:x['request'].update(models='best_match'),
    lambda x:x.update(selected_sample_utc='2026-01-01T12:00'),
    lambda x:x['response']['hourly'].update(geopotential_height_700hPa=[0.]*48)])
def test_bad_metadata(mutation):
    item=snapshot();mutation(item);item['response_sha256']=digest(item['response'])
    with pytest.raises(ValueError):w.conditions(item)


def test_hash_and_exclusivity():
    item=snapshot();item['response']['elevation']+=1
    with pytest.raises(ValueError,match='hash'):w.conditions(item)
    env=default_environment();env.update(forecast_weather=snapshot(),historical_weather={})
    with pytest.raises(ValueError,match='exclusive'):validate_environment(env)
    scenario=default_scenario();scenario['flight_environment']=env
    with pytest.raises(ValueError,match='Remove historical'):w.attach(scenario,snapshot())


def test_offline_native_asl_replay(monkeypatch,tmp_path):
    monkeypatch.setattr(w,'urlopen',lambda *a,**kw:pytest.fail('Replay accessed network'))
    item=snapshot();scenario=w.attach(default_scenario(),item);model,_=resolve(scenario)
    runtime=EnvironmentRuntime(scenario['flight_environment'],model);home=model['environment']['home']
    class Engine(dict):
        def get_sim_time(self):return 0.
    engine=Engine({'position/lat-geod-deg':home['lat'],'position/long-gc-deg':home['lon'],'position/h-sl-meters':home['alt_m']+500})
    runtime.configure(engine);runtime.before_step(engine,0)
    assert runtime.last_wind==w.wind_at_altitude(item,home['alt_m']+500)
    assert engine['atmosphere/wind-north-fps']==pytest.approx(runtime.last_wind[0]/.3048)
    assert runtime.wind.at(0,100,home['alt_m']+500)==runtime.wind.at(900,100,home['alt_m']+500)
    with pytest.raises(ValueError,match='ASL'):runtime.wind.at(0,500)
    run=prepare(scenario,tmp_path/'run')
    assert json.loads((run/'flight-environment.json').read_text())['forecast_weather']==item
    assert 'Frozen GFS' in ' '.join(json.loads((run/'run.json').read_text())['limitations'])


def test_explicit_fetch_cli(monkeypatch,tmp_path):
    item=snapshot();calls=[]
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,size):
            assert size==2_000_001
            return json.dumps(item['response']).encode()
    def opener(url,timeout):calls.append((url,timeout));return Response()
    monkeypatch.setattr(w,'urlopen',opener)
    result=w.fetch(item['request']['latitude'],item['request']['longitude'],item['selected_sample_utc'])
    assert result['response_sha256']==item['response_sha256']
    assert 'models=gfs_global' in calls[0][0] and calls[0][1]==30
    path=tmp_path/'snapshot.json';path.write_text(json.dumps(item));output=tmp_path/'scenario.json'
    from redpoint.cli import main
    assert main(['forecast-attach',str(path),str(output)])==0
    assert main(['forecast-attach',str(path),str(output)])==1
    assert len(calls)==1

def test_real_jsbsim_repeated_smoke(tmp_path):
    pytest.importorskip('jsbsim')
    from redpoint.session import run_session
    scenario=w.attach(default_scenario(),snapshot())
    a=run_session(scenario,tmp_path/'a',smoke=True)
    b=run_session(scenario,tmp_path/'b',smoke=True)
    assert (a/'truth.csv').read_bytes()==(b/'truth.csv').read_bytes()
    from redpoint.wind_check import check_wind
    assert check_wind(a)['status']=='matched'


def test_network_failure_and_size_bound(monkeypatch):
    def fail(*a,**kw):raise OSError('offline')
    monkeypatch.setattr(w,'urlopen',fail)
    with pytest.raises(OSError,match='offline'):w.fetch(0,0,'2026-01-01T12:00Z')
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,size):return b'x'*size
    monkeypatch.setattr(w,'urlopen',lambda *a,**kw:Response())
    with pytest.raises(ValueError,match='2 MB'):w.fetch(0,0,'2026-01-01T12:00Z')

@pytest.mark.parametrize('surface_delta,accepted', [(-50.,True),(0.,True),(1.,False)])
def test_home_vs_returned_surface_is_explicit(surface_delta,accepted):
    item=snapshot();item['response']['elevation']+=surface_delta
    item['response_sha256']=digest(item['response'])
    if accepted:
        attached=w.attach(default_scenario(),item)
        assert attached['flight_environment']['forecast_weather']['response']['elevation']==item['response']['elevation']
    else:
        with pytest.raises(RuntimeError,match='altitude coverage'):
            w.attach(default_scenario(),item)


@pytest.mark.parametrize('sample',['2025-12-31T23:00Z','2026-01-03T00:00Z','2026-01-01T12:30Z'])
def test_selection_must_be_returned_hour(sample):
    item=snapshot();item['selected_sample_utc']=sample
    with pytest.raises(ValueError,match='outside forecast coverage'):w.conditions(item)
