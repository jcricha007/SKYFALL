import json
import math
import threading
import pytest
from redpoint import cayley_headless as h


@pytest.mark.parametrize('aircraft', h.AIRCRAFT)
def test_actual_source_aircraft(aircraft):
    request = h.default_request(aircraft)
    request['duration_s'] = .1
    result = h.run(request)
    assert result['origin']['aircraft'] == aircraft
    assert result['physics_authority'] == 'cayley-reference-only'
    assert len(result['samples']) == 3
    assert all(math.isfinite(v) for r in result['samples'] for v in r.values())
    assert result['samples'][-1]['t'] == pytest.approx(.0001 + 23/240)
    assert result['samples'][0]['altitude_msl'] == pytest.approx(1000, abs=.001)


def test_controls_and_elevated_origin():
    request = h.default_request()
    request['duration_s'] = .2
    request['origin']['elevation_m'] = 482
    request['events'] = [{'time_s': .05, 'controls': {'pitch': .2}}]
    result = h.run(request)
    assert result['origin']['elevation_m'] == 482
    assert result['samples'][0]['altitude_msl'] > 999


@pytest.mark.parametrize('field,value', [('duration_s',float('nan')),('duration_s',121),('speed_mps',True),('aircraft','evil'),('altitude_msl',10)])
def test_reject_request(field,value):
    request = h.default_request()
    request[field] = value
    with pytest.raises(ValueError): h.run(request)


def test_events_and_capability_gates():
    request = h.default_request('ask21')
    request['controls']['throttle'] = .1
    with pytest.raises(ValueError): h.validate_request(request)
    request = h.default_request()
    request['events'] = [{'time_s':1,'controls':{'pitch':0}}, {'time_s':1,'controls':{'pitch':1}}]
    with pytest.raises(ValueError): h.validate_request(request)


def test_conversion_report_no_invented_models():
    report = h.conversion_report()
    assert {a['id'] for a in report['aircraft']} == set(h.AIRCRAFT)
    assert report['status'] == 'native-conversion-blocked'
    assert next(a for a in report['aircraft'] if a['id']=='ask21')['engine'] is None
    assert all(a['inertia']['Ixx']>0 for a in report['aircraft'])


def test_cancel_and_exclusive_save(tmp_path):
    cancel = threading.Event(); cancel.set()
    with pytest.raises(RuntimeError, match='canceled'): h.run(h.default_request(), cancel=cancel)
    path = tmp_path / 'recording.json'
    h.save(path, {'test':1})
    with pytest.raises(FileExistsError): h.save(path, {'test':2})
    assert json.loads(path.read_text()) == {'test':1}


def test_control_response_and_repeatability():
    request = h.default_request('ask21')
    request['duration_s'] = 1
    neutral = h.run(request)
    assert neutral == h.run(request)
    request['events'] = [{'time_s': 0, 'controls': {'pitch': .5, 'roll': .2}}]
    controlled = h.run(request)
    assert controlled['samples'][-1]['pitch'] > neutral['samples'][-1]['pitch']
    assert controlled['samples'][-1]['roll'] > neutral['samples'][-1]['roll']
    assert controlled['request']['events'] == request['events']


def test_huge_integer_rejected_as_value_error():
    request = h.default_request()
    request['duration_s'] = 10 ** 1000
    with pytest.raises(ValueError): h.validate_request(request)
    request = h.default_request()
    request['controls']['pitch'] = -(10 ** 1000)
    with pytest.raises(ValueError): h.validate_request(request)


@pytest.mark.parametrize('t', [-.1, 10.0001, 10 ** 1000])
def test_result_timestamp_bound(monkeypatch, t):
    row = dict(t=t,north=0,east=0,altitude_msl=1000,roll=0,pitch=0,heading_true=0,ias=30,tas=30)
    monkeypatch.setattr(h, '_execute', lambda *a, **k: {'samples':[row]})
    with pytest.raises(ValueError): h.run(h.default_request())


def test_bounded_duplicate_free_request(tmp_path):
    path = tmp_path/'request.json'
    path.write_text('{"schema_version":1,"schema_version":1}')
    with pytest.raises(ValueError, match='Duplicate'): h.load_request(path)
    path.write_bytes(b' ' * (h.MAX_REQUEST_BYTES + 1))
    with pytest.raises(ValueError, match='64 KiB'): h.load_request(path)
    path.write_text(json.dumps(h.default_request()))
    assert h.load_request(path) == h.default_request()


def test_nonintegral_duration_never_overshoots():
    request = h.default_request('ask21')
    request['duration_s'] = .051
    result = h.run(request)
    assert 0 <= result['samples'][-1]['t'] <= .051


def test_event_after_last_integrated_step_rejected():
    request = h.default_request()
    request['duration_s'] = .1
    request['events'] = [{'time_s': .099, 'controls': {'roll': .5}}]
    with pytest.raises(ValueError, match='event time'): h.validate_request(request)
