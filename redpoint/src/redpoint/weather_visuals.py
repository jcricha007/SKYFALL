"""Frozen weather-to-renderer contract; visual hints never modify flight physics."""
from copy import deepcopy
from datetime import datetime, timezone


VISUAL_FIELDS = ('rain_mm', 'snowfall_cm', 'visibility_m', 'cloud_cover_pct',
                 'cloud_low_pct', 'cloud_mid_pct', 'cloud_high_pct',
                 'gust_max_mps', 'shortwave_w_m2')


def weather_visuals(environment, *, version=2):
    """Return versioned source evidence and renderer intent, with missing values null."""
    if type(version) is not int or version not in (1, 2, 3):
        raise ValueError('Unsupported weather visuals version')
    if not environment:
        return None
    historical = environment.get('historical_weather')
    forecast = environment.get('forecast_weather')
    if historical is not None and forecast is not None:
        raise ValueError('Choose historical or forecast weather, not both')
    if forecast is not None:
        from .forecast_weather import conditions
        values = conditions(forecast)
        snapshot = forecast
        visual = {key: values['visual'].get(key) for key in VISUAL_FIELDS}
        intervals = deepcopy(values['visual_intervals'])
        coverage = {'min_asl_m': values['profile_min_asl_m'],
                    'max_asl_m': values['profile_max_asl_m']}
        kind = 'forecast-model'
    elif historical is not None:
        from .historical_weather import conditions
        values = conditions(historical)
        snapshot = historical
        visual = dict.fromkeys(VISUAL_FIELDS)
        intervals = {}
        coverage = None
        kind = 'historical-reanalysis'
    else:
        return None
    stamp = datetime.fromisoformat(values['sample_utc'].replace('Z', '+00:00'))
    if stamp.tzinfo is None or stamp.utcoffset().total_seconds() != 0:
        raise ValueError('Weather renderer sample must be UTC')
    result = {'schema_version': version, 'sample_utc': stamp.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
            'time_policy': 'frozen-selected-hour',
            'source': {'kind': kind, 'provider': snapshot['provider'], 'model': snapshot['model'],
                       'retrieved_utc': snapshot['retrieved_utc'],
                       'response_sha256': snapshot['response_sha256']},
            'surface_wind_ned_mps': deepcopy(values['wind_ned_mps']),
            'upper_air_coverage': coverage, 'visual': visual, 'visual_intervals': intervals,
            'renderer': {'sun_position': 'sample-utc-at-scenario-home',
                         'rain': 'bounded-native-mesh-approximation' if visual['rain_mm'] is not None else 'unavailable',
                         'snow': 'bounded-native-mesh-approximation' if visual['snowfall_cm'] is not None else 'unavailable',
                         'fog': 'bounded-native-height-fog' if visual['visibility_m'] is not None else 'unavailable',
                         'clouds': 'bounded-native-mesh-approximation' if any(visual[k] is not None for k in ('cloud_cover_pct', 'cloud_low_pct', 'cloud_mid_pct', 'cloud_high_pct')) else 'unavailable',
                         'wind_gust_animation': 'metadata-only', 'radiation_brightness': 'metadata-only'},
            'limits': 'Frozen model/reanalysis sample, not real-time observation. Sun position is astronomical; '
                      'radiation does not calibrate lighting. Rain/snow accumulation drives bounded decorative '
                      'meshes, not instantaneous precipitation. Fog and fixed-height cloud banks are '
                      'artistic approximations, not measured visibility or cloud bases. Missing fields '
                      'remain unavailable. No Cayley shader parity, icing, gust animation or additional physics.'}

    if version == 3:
        result['renderer']['wind_gust_animation']='surface-wind-advection-with-synthetic-8s-gust-cycle'
        result['limits'] += (' V3 advects and tilts decorative rain/snow using the frozen surface wind, '
            'including at upper altitudes. An optional hourly gust maximum bounds a synthetic eight-second '
            'cycle along the mean horizontal wind; calm wind has no invented gust direction. '
            'This is not a measured gust history and never changes flight physics.')
    if version == 1:
        for field in ('rain', 'snow', 'fog', 'clouds'):
            result['renderer'][field] = 'metadata-only'
        result['limits'] = ('Frozen model/reanalysis sample, not real-time observation. Sun position is astronomical; '
                            'radiation does not calibrate lighting. Rain, snow, visibility, cloud and gust values '
                            'are preparation metadata, not rendered effects or additional physics.')
    return result
