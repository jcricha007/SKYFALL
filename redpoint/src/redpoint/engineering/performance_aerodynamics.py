"""Shared bounded aerodynamic point evaluation for captured cases and schedules."""
import math

from .aerodynamics import induced_drag_coefficient
from .analysis_contracts import quantity
from .aero_tables import evaluate_drag_table


def aerodynamic_point(model, *, mach, cl, pressure, area, aspect_ratio, lift_ok):
    """Inputs are captured/validated by the caller; no geometry or live reads."""
    tabulated = model['model'] == 'tabulated_total_drag'
    q = {'mach': quantity(mach, '1'), 'required_lift_coefficient': quantity(cl, '1'),
         'dynamic_pressure': quantity(pressure, 'Pa')}
    interpolation = None
    if tabulated:
        aero = evaluate_drag_table(model, mach, cl, area, lift_ok=lift_ok)
        status, interpolation = aero['status'], aero['interpolation']
        q.update(aero['quantities'])
    else:
        status = ('outside_declared_mach_range' if not model['minimum_mach'] <= mach <= model['maximum_mach'] else
                  'lift_limit_exceeded' if not lift_ok else
                  'outside_declared_lift_range' if cl > model['maximum_valid_lift_coefficient'] else 'available')
    if status == 'available':
        if tabulated:
            cd = q['total_drag_coefficient']['value']
        else:
            cd0 = model['zero_lift_drag_coefficient']
            induced = induced_drag_coefficient(cl, aspect_ratio, model['oswald_efficiency'])
            cd = cd0 + induced
            if not math.isfinite(cd) or cd <= 0:
                raise ValueError('Drag model produced a nonpositive or nonfinite coefficient')
            q.update(zero_lift_drag_coefficient=quantity(cd0, '1'), induced_drag_coefficient=quantity(induced, '1'),
                zero_lift_drag=quantity(pressure * area * cd0, 'N'), induced_drag=quantity(pressure * area * induced, 'N'))
        raw_drag = pressure * area * cd
        q.update(total_drag_coefficient=quantity(cd, '1'), model_drag=quantity(raw_drag, 'N'),
            allowed_drag=quantity(raw_drag * model['drag_multiplier'], 'N'),
            model_lift_to_drag=quantity(cl / cd, '1'),
            allowed_lift_to_drag=quantity(cl / (cd * model['drag_multiplier']), '1'))
    return {'status': status, 'quantities': q, 'interpolation': interpolation}
