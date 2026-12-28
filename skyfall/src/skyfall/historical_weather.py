"""Frozen Open-Meteo ERA5 surface-weather scenarios, never live flight inputs."""
from copy import deepcopy
from datetime import date, datetime, timezone
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from .aircraft_definition import digest, _object
from .scenario import number

ENDPOINT = 'https://archive-api.open-meteo.com/v1/archive'
FIELDS = {'temperature_2m': '°C', 'pressure_msl': 'hPa',
          'wind_speed_10m': 'm/s', 'wind_direction_10m': '°'}
LIMITATIONS = ('ERA5 reanalysis, not a station observation or aircraft validation. '
    'One UTC hourly surface sample is held constant over the entire flight and area. '
    '10 m wind is extended uniformly with altitude before optional synthetic shear/gusts; '
    'no upper-air profile, precipitation, humidity or qualified turbulence is modeled.')


def query(latitude, longitude, day):
    number(latitude, 'Weather latitude', -85, 85)
    number(longitude, 'Weather longitude', -180, 180)
    parsed = date.fromisoformat(day)
    if parsed.isoformat() != day or parsed >= datetime.now(timezone.utc).date():
        raise ValueError('Weather date must be a past ISO YYYY-MM-DD date')
    return dict(latitude=latitude, longitude=longitude, start_date=day, end_date=day,
                hourly=','.join(FIELDS), wind_speed_unit='ms', timezone='GMT', models='era5')


def make_snapshot(response, request, hour):
    snapshot = dict(schema_version=1, provider='Open-Meteo', model='ERA5',
                    request=request, selected_hour_utc=hour, response=response,
                    response_sha256=digest(response), retrieved_utc=datetime.now(timezone.utc).isoformat())
    conditions(snapshot)
    return snapshot


def conditions(snapshot):
    """Validate all provenance and derive constants from retained provider response."""
    _object(snapshot, 'Historical weather', ('schema_version','provider','model','request',
        'selected_hour_utc','response','response_sha256','retrieved_utc'))
    if type(snapshot['schema_version']) is not int or snapshot['schema_version'] != 1 or snapshot['provider'] != 'Open-Meteo' or snapshot['model'] != 'ERA5':
        raise ValueError('Unsupported historical weather source/schema')
    request = snapshot['request']
    if not isinstance(request, dict): raise ValueError('Weather request must be an object')
    try:
        expected = query(request['latitude'], request['longitude'], request['start_date'])
        if request != expected: raise ValueError('Weather request parameters do not match fixed ERA5 UTC query')
        stamp = datetime.fromisoformat(snapshot['retrieved_utc'])
        if stamp.tzinfo is None: raise ValueError('Retrieval timestamp must include timezone')
        raw = snapshot['response']
        if digest(raw) != snapshot['response_sha256']: raise ValueError('Weather response hash mismatch')
        if raw['utc_offset_seconds'] != 0: raise ValueError('Weather response must use UTC')
        for key, low, high in [('latitude',-90,90),('longitude',-180,180),('elevation',-500,9000)]:
            number(raw[key],key,low,high)
        # ERA5's coarse cell can differ from requested coordinates; reject unrelated locations.
        if abs(raw['latitude']-request['latitude']) > 1 or abs((raw['longitude']-request['longitude']+180)%360-180) > 1:
            raise ValueError('Weather grid location is too far from requested coordinates')
        for field, unit in FIELDS.items():
            if raw['hourly_units'][field] != unit: raise ValueError('Unexpected weather units for '+field)
        hourly=raw['hourly']; times=hourly['time']
        expected_times=[request['start_date']+f'T{hour:02}:00' for hour in range(24)]
        if times != expected_times: raise ValueError('Weather response needs exactly 24 ordered UTC hours')
        hour=snapshot['selected_hour_utc']
        if type(hour) is not int or not 0 <= hour <= 23: raise ValueError('UTC hour must be an integer 0-23')
        limits={'temperature_2m':(-90,60),'pressure_msl':(800,1100),
                'wind_speed_10m':(0,100),'wind_direction_10m':(0,360)}
        for field, bounds in limits.items():
            values=hourly[field]
            if not isinstance(values,list) or len(values)!=24: raise ValueError('Incomplete hourly '+field)
            # Missing values anywhere in the archived day are rejected, not replaced with calm.
            for value in values: number(value,field,*bounds)
        speed=hourly['wind_speed_10m'][hour]; angle=math.radians(hourly['wind_direction_10m'][hour])
        offset=hourly['temperature_2m'][hour]-(15.-.0065*raw['elevation'])
        number(offset,'Derived ISA temperature offset',-60,60)
        return dict(wind_ned_mps=[-speed*math.cos(angle),-speed*math.sin(angle),0.],
                    temperature_offset_c=offset, pressure_sl_pa=hourly['pressure_msl'][hour]*100.,
                    sample_utc=times[hour]+'Z')
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError('Malformed historical weather response or metadata') from exc


def fetch(latitude, longitude, day, hour):
    if type(hour) is not int or not 0 <= hour <= 23:
        raise ValueError('UTC hour must be an integer 0-23')
    request=query(latitude,longitude,day)
    # Fixed provider and parameters: no user-controlled URL or credential support.
    with urlopen(ENDPOINT+'?'+urlencode(request),timeout=30) as stream:
        data=stream.read(1_000_001)
    if len(data)>1_000_000: raise ValueError('Weather response exceeds 1 MB')
    return make_snapshot(json.loads(data),request,hour)


def load(path):
    path=Path(path)
    if path.stat().st_size>1_000_000: raise ValueError('Weather snapshot exceeds 1 MB')
    snapshot=json.loads(path.read_text(encoding='utf-8-sig'))
    conditions(snapshot)
    return snapshot


def attach(scenario,snapshot):
    from .flight_environment import default_environment
    from .model import resolve
    conditions(snapshot)
    result=deepcopy(scenario)
    environment=result.get('flight_environment') or default_environment()
    environment['historical_weather']=deepcopy(snapshot)
    result['flight_environment']=environment
    resolve(result)
    return result


def validate_home(snapshot,home):
    request=snapshot['request']
    number(home['lat'], 'Simulation home latitude', -85, 85)
    number(home['lon'], 'Simulation home longitude', -180, 180)
    if abs(request['latitude']-home['lat'])>1e-6 or abs((request['longitude']-home['lon']+180)%360-180)>1e-6:
        raise ValueError('Historical weather requested location must match simulation home; fetch a new snapshot')


def select_hour(snapshot, hour):
    """Select another frozen hour without fetching or altering source provenance."""
    conditions(snapshot)
    result = deepcopy(snapshot)
    result['selected_hour_utc'] = hour
    conditions(result)
    return result
