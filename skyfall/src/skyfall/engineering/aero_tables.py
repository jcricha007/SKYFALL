"""Declared whole-aircraft drag tables; bounded interpolation, no fitted physics."""
from .analysis_contracts import quantity
from .mass_cases import _name, _number
from .propulsion_operating import _bracket

MAX_AXIS = 64


def validate_drag_table(data):
    try:
        _validate_drag_table(data)
    except OverflowError as exc:
        raise ValueError('Aerodynamic table numbers must be finite and representable') from exc


def _validate_drag_table(data):
    fields = {'schema_version', 'name', 'source', 'applicability', 'model', 'force_basis',
              'reference_area_basis', 'reference_area_m2', 'mach_values', 'lift_coefficient_values',
              'total_drag_coefficients', 'drag_multiplier', 'maximum_dynamic_pressure_pa'}
    if (not isinstance(data, dict) or set(data) != fields or
            type(data['schema_version']) is not int or data['schema_version'] != 1 or
            data['model'] != 'tabulated_total_drag'):
        raise ValueError('Unsupported tabulated aerodynamic definition schema')
    _name(data['name'])
    for key in ('source', 'applicability'):
        if not isinstance(data[key], str) or not data[key].strip() or len(data[key]) > 2000:
            raise ValueError('Declare aerodynamic ' + key + ' (1–2000 characters)')
    if (data['force_basis'] != 'whole_aircraft_wind_axes' or
            data['reference_area_basis'] != 'declared_fixed_area'):
        raise ValueError('Table requires whole_aircraft_wind_axes forces and declared_fixed_area for both CL and CD')
    for key in ('reference_area_m2', 'maximum_dynamic_pressure_pa'):
        if _number(data[key], key, minimum=0) <= 0:
            raise ValueError(key + ' must be positive')
    _number(data['drag_multiplier'], 'Drag allowance multiplier', minimum=1)
    for key in ('mach_values', 'lift_coefficient_values'):
        axis = data[key]
        if not isinstance(axis, list) or not 2 <= len(axis) <= MAX_AXIS:
            raise ValueError('Each aerodynamic table axis requires 2–64 sorted distinct nodes')
        for value in axis:
            _number(value, key, minimum=0)
        if any(a >= b for a, b in zip(axis, axis[1:])):
            raise ValueError('Aerodynamic table axes must be strictly increasing')
    matrix = data['total_drag_coefficients']
    if not isinstance(matrix, list) or len(matrix) != len(data['mach_values']):
        raise ValueError('Drag table requires one row per Mach node')
    for row in matrix:
        if not isinstance(row, list) or len(row) != len(data['lift_coefficient_values']):
            raise ValueError('Drag table requires a complete rectangular Mach/CL grid')
        for value in row:
            if _number(value, 'Total drag coefficient', minimum=0) <= 0:
                raise ValueError('Total drag coefficients must be positive')


def drag_table_template():
    """Incomplete editor template. Missing coefficients/area can never run."""
    return {'schema_version': 1, 'name': 'Declared whole-aircraft drag table', 'source': '',
        'applicability': '', 'model': 'tabulated_total_drag', 'force_basis': 'whole_aircraft_wind_axes',
        'reference_area_basis': 'declared_fixed_area', 'reference_area_m2': None,
        'mach_values': [0.3, 1.2], 'lift_coefficient_values': [0.0, 1.0],
        'total_drag_coefficients': [[None, None], [None, None]],
        'drag_multiplier': 1.0, 'maximum_dynamic_pressure_pa': 50000.0}


def evaluate_drag_table(data, mach, required_cl, generated_area_m2, *, lift_ok):
    """Convert lift to source-area CL before lookup, and CD back after lookup."""
    validate_drag_table(data)
    if type(lift_ok) is not bool:
        raise ValueError('Captured aircraft lift-limit check must be boolean')
    _number(mach, 'Mach', minimum=0)
    _number(required_cl, 'Required lift coefficient', minimum=0)
    if _number(generated_area_m2, 'Generated exposed wing area', minimum=0) <= 0:
        raise ValueError('Generated exposed wing area must be positive')
    ratio = data['reference_area_m2'] / generated_area_m2
    if _number(ratio, 'Source/generated area ratio', minimum=0) <= 0:
        raise ValueError('Source/generated area ratio must be positive')
    source_cl = _number(required_cl / ratio, 'Source-area required lift coefficient', minimum=0)
    mach_bracket = _bracket(data['mach_values'], mach)
    lift_bracket = _bracket(data['lift_coefficient_values'], source_cl)
    status = ('outside_declared_mach_range' if mach_bracket is None else
              'lift_limit_exceeded' if not lift_ok else
              'outside_declared_lift_range' if lift_bracket is None else 'available')
    result = {'status': status, 'quantities': {'source_required_lift_coefficient': quantity(source_cl, '1')},
              'interpolation': None}
    if status != 'available':
        return result
    a, b, t = mach_bracket
    c, d, u = lift_bracket
    grid = data['total_drag_coefficients']
    lower = (1 - u) * grid[a][c] + u * grid[a][d]
    upper = (1 - u) * grid[b][c] + u * grid[b][d]
    source_cd = (1 - t) * lower + t * upper
    cd = _number(source_cd * ratio, 'Generated-area total drag coefficient', minimum=0)
    if cd <= 0:
        raise ValueError('Converted total drag coefficient must be positive')
    result['quantities'].update(source_total_drag_coefficient=quantity(source_cd, '1'),
                                total_drag_coefficient=quantity(cd, '1'))
    result['interpolation'] = {'mach_indices': [a, b], 'lift_coefficient_indices': [c, d],
        'mach_fraction': t, 'lift_coefficient_fraction': u, 'source_to_generated_area_ratio': ratio}
    return result
