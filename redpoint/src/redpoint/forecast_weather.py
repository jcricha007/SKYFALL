"""Frozen GFS forecast inputs. Only explicit fetch() uses the network."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from .aircraft_definition import digest, _object
from .scenario import number

ENDPOINT = 'https://api.open-meteo.com/v1/forecast'
MODEL = 'gfs_global'
LEVELS = (1000, 925, 850, 700, 500, 300, 200, 100)
SURFACE = {'temperature_2m': ('°C', -90, 60), 'pressure_msl': ('hPa', 800, 1100),
           'wind_speed_10m': ('m/s', 0, 100), 'wind_direction_10m': ('°', 0, 360)}
VISUAL = {
    'rain': ('rain_mm', 'mm', 0, 1000, 'sum'),
    'snowfall': ('snowfall_cm', 'cm', 0, 1000, 'sum'),
    'visibility': ('visibility_m', 'm', 0, 1000000, 'instant'),
    'cloud_cover': ('cloud_cover_pct', '%', 0, 100, 'instant'),
    'cloud_cover_low': ('cloud_low_pct', '%', 0, 100, 'instant'),
    'cloud_cover_mid': ('cloud_mid_pct', '%', 0, 100, 'instant'),
    'cloud_cover_high': ('cloud_high_pct', '%', 0, 100, 'instant'),
    'wind_gusts_10m': ('gust_max_mps', 'm/s', 0, 150, 'max'),
    'shortwave_radiation': ('shortwave_w_m2', 'W/m²', 0, 2000, 'mean'),
}
UPPER = {'wind_speed': ('m/s', 0, 150), 'wind_direction': ('°', 0, 360),
         'geopotential_height': ('m', -1000, 40000), 'temperature': ('°C', -150, 70)}
FIELDS = {**SURFACE, **{k: v[1:4] for k, v in VISUAL.items()},
          **{f'{k}_{p}hPa': spec for p in LEVELS for k, spec in UPPER.items()}}
LIMITATIONS = ('Frozen GFS model forecast, not observations or aircraft validation. Selected hourly '
    'sample and vertical profile are held constant in time and horizontally. Wind uses returned '
    'geopotential ASL heights as altitude coordinates; no extrapolation outside coverage. '
    'Surface temperature sets a uniform ISA offset; upper-air temperatures are retained but not applied. '
    'Rain, snow, visibility/fog and clouds may drive approximate native visuals; radiation and hourly gust maxima remain metadata, '
    'not precipitation forces, icing, thermals or gust time histories. Synthetic disturbances remain separate.')


def query(latitude, longitude):
    number(latitude, 'Weather latitude', -85, 85)
    number(longitude, 'Weather longitude', -180, 180)
    return dict(latitude=latitude, longitude=longitude, hourly=','.join(FIELDS),
                models=MODEL, forecast_days=2, timezone='GMT', wind_speed_unit='ms',
                temperature_unit='celsius', precipitation_unit='mm')


def _utc(value):
    if not isinstance(value, str): raise ValueError('UTC timestamp must be text')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise ValueError('Timestamp must include UTC timezone')
    return stamp


def _wind(speed, direction):
    angle = math.radians(direction)
    return [-speed * math.cos(angle), -speed * math.sin(angle), 0.]


def make_snapshot(response, request, sample_utc, retrieved_utc=None):
    snapshot = dict(schema_version=1, provider='Open-Meteo', model=MODEL,
        request=deepcopy(request), selected_sample_utc=sample_utc, response=deepcopy(response),
        response_sha256=digest(response),
        retrieved_utc=retrieved_utc or datetime.now(timezone.utc).isoformat())
    conditions(snapshot)
    return snapshot


def conditions(snapshot):
    """Validate retained response and derive metadata offline, independent of today's date."""
    _object(snapshot, 'Forecast weather', ('schema_version', 'provider', 'model', 'request',
        'selected_sample_utc', 'response', 'response_sha256', 'retrieved_utc'))
    try:
        if type(snapshot['schema_version']) is not int or snapshot['schema_version'] != 1 or snapshot['provider'] != 'Open-Meteo' or snapshot['model'] != MODEL:
            raise ValueError('Unsupported forecast weather source/schema')
        request = snapshot['request']
        if request != query(request['latitude'], request['longitude']):
            raise ValueError('Forecast request does not match fixed GFS query')
        _utc(snapshot['retrieved_utc'])
        sample = _utc(snapshot['selected_sample_utc'])
        raw = snapshot['response']
        if digest(raw) != snapshot['response_sha256']: raise ValueError('Forecast response hash mismatch')
        if raw['utc_offset_seconds'] != 0: raise ValueError('Forecast response must use UTC')
        for key, lo, hi in [('latitude', -90, 90), ('longitude', -180, 180), ('elevation', -500, 9000)]:
            number(raw[key], key, lo, hi)
        if abs(raw['latitude']-request['latitude']) > 1 or abs((raw['longitude']-request['longitude']+180)%360-180) > 1:
            raise ValueError('Forecast grid is too far from requested location')
        hourly = raw['hourly']; times = hourly['time']
        if not isinstance(times, list) or len(times) != 48: raise ValueError('Forecast requires 48 hourly samples')
        stamps = [datetime.strptime(t, '%Y-%m-%dT%H:%M').replace(tzinfo=timezone.utc) for t in times]
        if stamps[0].hour != 0 or any(b-a != timedelta(hours=1) for a,b in zip(stamps,stamps[1:])):
            raise ValueError('Forecast hours must be consecutive from UTC midnight')
        if sample not in stamps: raise ValueError('Selected sample outside forecast coverage')
        index = stamps.index(sample)
        for field, (unit, low, high) in FIELDS.items():
            if raw['hourly_units'][field] != unit: raise ValueError('Unexpected forecast units for '+field)
            values = hourly[field]
            if not isinstance(values, list) or len(values) != len(times): raise ValueError('Incomplete forecast '+field)
            for value in values:
                if value is not None: number(value, field, low, high)
        def value(key, required=True):
            result = hourly[key][index]
            if result is None and required: raise ValueError('Missing selected forecast '+key)
            return result
        wind = _wind(value('wind_speed_10m'), value('wind_direction_10m'))
        elevation = raw['elevation']
        profile = [dict(altitude_asl_m=elevation, wind_ned_mps=wind, pressure_hpa=None, temperature_c=None),
                   dict(altitude_asl_m=elevation+10., wind_ned_mps=wind, pressure_hpa=None, temperature_c=None)]
        previous = -math.inf
        for pressure in LEVELS:
            suffix = f'_{pressure}hPa'
            height = value('geopotential_height'+suffix)
            if height <= previous: raise ValueError('Pressure-level heights must increase')
            previous = height
            # Below-surface pressure levels are not physical wind anchors.
            if height <= elevation+10.: continue
            profile.append(dict(altitude_asl_m=height, pressure_hpa=pressure,
                wind_ned_mps=_wind(value('wind_speed'+suffix), value('wind_direction'+suffix)),
                temperature_c=value('temperature'+suffix, False)))
        if len(profile) < 3: raise ValueError('No above-surface upper-air coverage')
        visual = {}; intervals = {}
        for key, (name, unit, low, high, statistic) in VISUAL.items():
            visual[name] = value(key, False)
            intervals[name] = dict(start_utc=(sample-timedelta(hours=0 if statistic=='instant' else 1)).isoformat(),
                                   end_utc=sample.isoformat(), statistic=statistic, unit=unit)
        offset = value('temperature_2m') - (15.-.0065*elevation)
        number(offset, 'Derived ISA temperature offset', -60, 60)
        return dict(provider=snapshot['provider'], model=MODEL, retrieved_utc=snapshot['retrieved_utc'],
            sample_utc=sample.isoformat().replace('+00:00','Z'), response_sha256=snapshot['response_sha256'],
            temperature_offset_c=offset, pressure_sl_pa=value('pressure_msl')*100., wind_ned_mps=wind,
            profile=profile, profile_min_asl_m=profile[0]['altitude_asl_m'],
            profile_max_asl_m=profile[-1]['altitude_asl_m'], visual=visual, visual_intervals=intervals,
            upper_air_temperature_applied=False, visual_fields_applied_to_physics=False)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError('Malformed forecast weather response or metadata') from exc


def interpolate_wind(profile, altitude_asl_m):
    number(altitude_asl_m, 'Aircraft altitude ASL')
    if not profile[0]['altitude_asl_m'] <= altitude_asl_m <= profile[-1]['altitude_asl_m']:
        raise RuntimeError('Aircraft left frozen forecast altitude coverage')
    for a,b in zip(profile, profile[1:]):
        if altitude_asl_m <= b['altitude_asl_m']:
            u = (altitude_asl_m-a['altitude_asl_m'])/(b['altitude_asl_m']-a['altitude_asl_m'])
            return [(1-u)*x+u*y for x,y in zip(a['wind_ned_mps'],b['wind_ned_mps'])]
    raise RuntimeError('Invalid forecast profile')


def wind_at_altitude(snapshot, altitude_asl_m):
    return interpolate_wind(conditions(snapshot)['profile'], altitude_asl_m)


def fetch(latitude, longitude, sample_utc):
    _utc(sample_utc)
    request = query(latitude, longitude)
    with urlopen(ENDPOINT+'?'+urlencode(request), timeout=30) as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000: raise ValueError('Forecast response exceeds 2 MB')
    return make_snapshot(json.loads(data), request, sample_utc)


def load(path):
    path = Path(path)
    if path.stat().st_size > 2_000_000: raise ValueError('Forecast snapshot exceeds 2 MB')
    snapshot = json.loads(path.read_text(encoding='utf-8-sig'))
    conditions(snapshot)
    return snapshot


def validate_home(snapshot, home):
    from .historical_weather import validate_home as check_location
    check_location(snapshot, home)
    wind_at_altitude(snapshot, home['alt_m'])


def attach(scenario, snapshot):
    from .flight_environment import default_environment
    from .model import resolve
    conditions(snapshot)
    result = deepcopy(scenario)
    environment = result.get('flight_environment') or default_environment()
    if environment.get('historical_weather') is not None:
        raise ValueError('Remove historical weather before attaching forecast weather')
    environment['forecast_weather'] = deepcopy(snapshot)
    result['flight_environment'] = environment
    resolve(result)
    return result
