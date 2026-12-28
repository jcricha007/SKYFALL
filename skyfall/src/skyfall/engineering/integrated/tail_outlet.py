"""Resolve the tail diameter from manual input or the modeled engine outlet."""
import math


def _number(value, path):
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{path} must be numeric.') from exc
    if not math.isfinite(result):
        raise ValueError(f'{path} must be finite.')
    return result


def engine_outlet_diameter_m(diameter_mm, exhaust_fraction):
    diameter = _number(diameter_mm, 'propulsion.diameter_mm')
    fraction = _number(exhaust_fraction, 'geometry.propulsion.engine_exhaust_diameter_fraction')
    if diameter <= 0:
        raise ValueError('propulsion.diameter_mm must be positive.')
    if not .2 <= fraction <= 1:
        raise ValueError('geometry.propulsion.engine_exhaust_diameter_fraction must be from 0.2 through 1.0.')
    return diameter / 1000 * fraction


def tail_outlet_diameter_m(mode, manual, offset, diameter_mm, exhaust_fraction):
    if mode == 'manual':
        return _number(manual, 'geometry.fuselage.envelope.outlet_diameter_m')
    if mode != 'match_engine':
        raise ValueError('geometry.fuselage.envelope.outlet_mode must be manual or match_engine.')
    offset = _number(offset, 'geometry.fuselage.envelope.outlet_offset_m')
    result = engine_outlet_diameter_m(diameter_mm, exhaust_fraction) + offset
    if result <= 0:
        raise ValueError('Tail outlet match: geometry.fuselage.envelope.outlet_offset_m must leave a positive tail diameter. Increase the offset.')
    return result
