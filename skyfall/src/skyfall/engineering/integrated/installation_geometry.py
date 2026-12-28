"""Reference geometry for adaptive internal and external engine installations."""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


def installation_settings(settings: Mapping[str, Any]) -> tuple[str, float, float, float, float]:
    mode = settings.get('installation_mode', 'fixed')
    if mode not in {'fixed', 'expand_fuselage', 'external_nacelles'}:
        raise ValueError('Engine installation mode must be fixed, expand_fuselage, or external_nacelles.')
    values = []
    for name in ('installation_clearance_m', 'fuselage_blend_length_m', 'nacelle_wall_thickness_m', 'pylon_thickness_m'):
        value = float(settings[name])
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f'geometry.propulsion.{name} must be finite and greater than zero.')
        values.append(value)
    return (mode, *values)


def expand_fuselage_stations(
    stations: Sequence[Mapping[str, Any]], *, body_length_m: float, body_width_m: float,
    body_height_m: float, center_x_m: float, center_z_m: float, spacing_m: float,
    envelope_radius_m: float, envelope_length_m: float, clearance_m: float, blend_length_m: float,
) -> tuple[dict[str, Any], ...]:
    """Widen local superellipse sections before wing/tail attachment is solved.

    The original project stations stay unchanged. Smoothstep transitions join a
    conservative full-radius engine envelope to the existing nose and tail.
    """
    front = center_x_m - envelope_length_m / 2
    aft = center_x_m + envelope_length_m / 2
    if front <= 0 or aft >= body_length_m:
        raise ValueError('Fuselage expansion needs the engine/keep-out envelope inside the body length; move the engine station or increase body length.')
    start = max(0.0, front - blend_length_m)
    end = min(body_length_m, aft + blend_length_m)
    radius = envelope_radius_m + clearance_m
    offsets = {float(s['x_fraction']) * body_length_m for s in stations}
    for a, b in ((start, front), (front, aft), (aft, end)):
        offsets.update(a + (b-a)*i/8 for i in range(9))

    def original(x):
        f = x/body_length_m
        for a, b in zip(stations, stations[1:]):
            fa, fb = float(a['x_fraction']), float(b['x_fraction'])
            if fa <= f <= fb:
                t = (f-fa)/(fb-fa)
                return {key: float(a[key]) + t*(float(b[key])-float(a[key]))
                        for key in ('width_fraction', 'upper_fraction', 'lower_fraction', 'shape_exponent')}
        raise ValueError('Fuselage stations must cover the complete body length.')

    # Original fractions and generated stations can describe the same axial
    # location with different floating-point roundoff. Zero-length loft spans
    # make the CAD body invalid, so coalesce them before constructing rings.
    axial_stations = []
    for x in sorted(offsets):
        if not axial_stations or x - axial_stations[-1] > 1e-9:
            axial_stations.append(x)
    result = []
    for x in axial_stations:
        section = original(x)
        if x <= start or x >= end:
            blend = 0.0
        elif x < front:
            t = (x-start)/(front-start)
            blend = t*t*(3-2*t)
        elif x > aft:
            t = (end-x)/(end-aft)
            blend = t*t*(3-2*t)
        else:
            blend = 1.0
        upper = max(body_height_m*section['upper_fraction'], max(0.0, center_z_m)+1.2*radius)
        lower = max(body_height_m*section['lower_fraction'], max(0.0, -center_z_m)+1.2*radius)
        exponent = section['shape_exponent']
        width = body_width_m*section['width_fraction']/2
        for i in range(128):
            angle = 2*math.pi*i/128
            y = spacing_m/2 + radius*math.cos(angle)
            z = center_z_m + radius*math.sin(angle)
            height = upper if z >= 0 else lower
            allowed = (1-(abs(z)/height)**exponent)**(1/exponent)
            width = max(width, 1.02*abs(y)/allowed)
        for key, target in (('width_fraction', 2*width/body_width_m),
                            ('upper_fraction', upper/body_height_m), ('lower_fraction', lower/body_height_m)):
            section[key] += blend*(target-section[key])
        result.append({'x_fraction': x/body_length_m, **section})
    return tuple(result)


def append_external_nacelles(
    curves: list, *, engine_rings: Sequence, engine_front_x_m: float, engine_length_m: float,
    engine_z_m: float, spacing_m: float, count: int, clearance_m: float,
    wall_thickness_m: float, pylon_thickness_m: float, fuselage_profiles: Sequence,
    ring_count: int,
) -> tuple[str, ...]:
    """Add hollow nacelle section contracts and overlapping pylon attachments."""
    from .geometry import Curve3D, _circular_ring, _fuselage_boundary_y
    sides = (('left', -spacing_m/2), ('right', spacing_m/2)) if count == 2 else (('center', 0.0),)
    attachments = []
    for side, offset in sides:
        outer_name, inner_name = f'nacelle_{side}', f'nacelle_{side}_inner'
        source = list(engine_rings)
        first = source[0][1]
        # Extend the inlet lip and exhaust cowl past the engine flange.
        lip = min(0.05, engine_length_m*.1)
        definitions = [('lip', tuple((x-lip, y, z) for x,y,z in first)), *source,
                       ('exit', tuple((x+lip, y, z) for x,y,z in source[-1][1]))]
        if definitions[0][1][0][0] <= 0:
            raise ValueError('External nacelle lip must remain aft of the aircraft nose.')
        outer_sections = []
        for index, (_name, section) in enumerate(definitions):
            x = section[0][0]
            inner_radius = max(abs(p[1]) for p in section) + clearance_m
            for prefix, category, radius in ((outer_name, 'nacelle', inner_radius+wall_thickness_m),
                                              (inner_name, 'nacelle_inner', inner_radius)):
                ring = tuple((xx, yy+offset, zz) for xx,yy,zz in _circular_ring(x, radius, engine_z_m, ring_count))
                curves.append(Curve3D(f'{prefix}.station.{index:02d}', ring, category, closed=True))
                if category == 'nacelle':
                    outer_sections.append(ring)
        for index in range(0, ring_count, max(1, ring_count//4)):
            curves.append(Curve3D(f'{outer_name}.guide.{index:02d}', tuple(r[index] for r in outer_sections), 'nacelle'))
        if offset == 0:
            continue
        sign = math.copysign(1.0, offset)
        radius = max(max(abs(p[1]) for p in ring) for _,ring in engine_rings) + clearance_m + wall_thickness_m
        half_thickness = pylon_thickness_m/2
        if half_thickness >= radius*.5:
            raise ValueError('Pylon thickness must be smaller than the nacelle radius.')
        x0, x1 = engine_front_x_m + .30*engine_length_m, engine_front_x_m + .60*engine_length_m
        corners = ((x0,engine_z_m-half_thickness), (x1,engine_z_m-half_thickness),
                   (x1,engine_z_m+half_thickness), (x0,engine_z_m+half_thickness))
        boundary = min(_fuselage_boundary_y(fuselage_profiles, x, z) for x,z in corners)
        if boundary <= 0:
            raise ValueError('External pylon attachment lies outside the fuselage length/height; adjust engine station or height.')
        start = max(0.0, boundary-.005)
        end = abs(offset)-math.sqrt(radius*radius-half_thickness*half_thickness)+wall_thickness_m*.5
        if end <= start:
            continue  # Nacelle already intersects the body; no bridge is needed.
        name = f'pylon_{side}'
        for index,y in enumerate((start, end)):
            points = tuple((x, sign*y, z) for x,z in corners)
            curves.append(Curve3D(f'{name}.section.{index:02d}', points, 'pylon', closed=True))
        attachments.append(name)
    return tuple(attachments)

