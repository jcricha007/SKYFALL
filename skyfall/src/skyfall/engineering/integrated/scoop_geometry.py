"""Mounted scoops and reference boundary-layer splitter plates."""
from __future__ import annotations
import math

SCOOP_DEFAULTS = {
    'enabled': False, 'center_x_fraction': .32, 'center_z_m': 0.,
    'side': 'both', 'length_m': .30, 'width_m': .16, 'height_m': .07,
    'throat_diameter_m': .14, 'duct_to_engine': True, 'section_count': 5,
}
DIVERTER_DEFAULTS = {'enabled': False, 'gap_m': .012, 'thickness_m': .003,
                     'length_m': .10, 'leading_extension_m': .03}


def skin_normal(profiles, x, tangent, sign, axis):
    from .geometry import _interpolate_fuselage_profile, _fuselage_skin_z
    if axis == 'z':
        return _fuselage_skin_z(profiles, x, tangent, sign)
    profile = _interpolate_fuselage_profile(profiles, x)
    if profile is None:
        raise ValueError('Side scoop station lies outside the fuselage length.')
    width, upper, lower, exponent = profile
    radius = upper if tangent >= 0 else lower
    ratio = abs(tangent) / radius
    if ratio >= 1:
        raise ValueError('Side scoop vertical envelope lies outside the fuselage height.')
    return sign * width * (1 - ratio**exponent)**(1/exponent)


def append_mounted_scoop(curves, *, name, settings, normal_sign, body_length_m,
                         fuselage_profiles, engine_front_x_m, engine_z_m,
                         engine_duct_diameter_m, ring_count, duct_section_count=5,
                         axis='z', engine_y_m=0.):
    from .geometry import Curve3D, _finite, _positive, _integer, _circular_ring
    label = 'geometry.' + name
    center = _finite(settings['center_x_fraction'], label+'.center_x_fraction') * body_length_m
    tangent = _finite(settings.get('center_y_m' if axis == 'z' else 'center_z_m', 0), label+'.tangential_offset')
    length = _positive(settings['length_m'], label+'.length_m')
    width = _positive(settings['width_m'], label+'.width_m')
    height = _positive(settings['height_m'], label+'.height_m')
    diameter = _positive(settings['throat_diameter_m'], label+'.throat_diameter_m')
    count = _integer(settings['section_count'], label+'.section_count', minimum=4)
    if count > 65:
        raise ValueError(label+'.section_count must be from 4 through 65.')
    start, end = center-length/2, center+length/2
    duct_start = start+.28*length
    if start <= 0 or end >= body_length_m:
        raise ValueError(label+' must remain within the fuselage length.')
    if settings['duct_to_engine'] and engine_front_x_m <= duct_start:
        raise ValueError(label+' duct start must be forward of the engine face.')
    diverter = settings['diverter']
    gap = thickness = 0.
    if diverter['enabled']:
        gap = _positive(diverter['gap_m'], label+'.diverter.gap_m')
        thickness = _positive(diverter['thickness_m'], label+'.diverter.thickness_m')
        plate_length = _positive(diverter['length_m'], label+'.diverter.length_m')
        extension = _positive(diverter['leading_extension_m'], label+'.diverter.leading_extension_m', allow_zero=True)
        if start-extension <= 0 or plate_length > .5*length:
            raise ValueError(label+' diverter must stay within the fuselage and end within the forward half of the scoop.')
    def point(x, t, distance, half_span):
        # Planar transverse splitter/cowl sections follow the axial skin envelope.
        # Use the outermost skin in the occupied span: the specified gap is a
        # minimum clearance, rather than a constant gap over a curved surface.
        nearest = min(max(0., tangent-half_span), tangent+half_span)
        skin_normal(fuselage_profiles, x, tangent-half_span, normal_sign, axis)
        skin_normal(fuselage_profiles, x, tangent+half_span, normal_sign, axis)
        n = skin_normal(fuselage_profiles, x, nearest, normal_sign, axis) + normal_sign*distance
        return (x,t,n) if axis == 'z' else (x,n,t)
    def append(prefix, category, sections, marker):
        for i, points in enumerate(sections):
            curves.append(Curve3D(f'{prefix}.{marker}.{i:02d}', points, category, closed=True))
        for i in range(0, ring_count, max(1, ring_count//4)):
            curves.append(Curve3D(f'{prefix}.guide.{i:02d}', tuple(s[i] for s in sections), category))
    from .inlet_fidelity import _stations
    if diverter['enabled']:
        xs = _stations((start-extension, start, start+plate_length),
            (profile[0] for profile in fuselage_profiles if start-extension < profile[0] < start+plate_length))
        sections = []
        # A thin elliptical splitter cross-section following the axial skin, distinct from the cowl.
        for x in xs:
            sections.append(tuple(point(x, tangent+.44*width*math.cos(2*math.pi*i/ring_count),
                                        gap+.5*thickness*(1+math.sin(2*math.pi*i/ring_count)), .44*width)
                                  for i in range(ring_count)))
        append(name+'_diverter', 'diverter', sections, 'section')
    sections = []
    cowl_xs = _stations((start+i*length/(count-1) for i in range(count)),
        (profile[0] for profile in fuselage_profiles if start < profile[0] < end))
    for x in cowl_xs:
        t = (x-start)/length
        envelope = .88+.12*math.sin(math.pi*t/1.1) if t <= .55 else max(.025,(1-t)/.45)
        stand_off = (gap+thickness) * (1 if t <= .55 else (1-t)/.45)
        sections.append(tuple(point(start+t*length, tangent+.5*width*envelope*math.cos(2*math.pi*j/ring_count),
                                    stand_off+.5*height*envelope*(1+math.sin(2*math.pi*j/ring_count)), .5*width*envelope)
                              for j in range(ring_count)))
    append(name, 'scoop', sections, 'section')
    if settings['duct_to_engine']:
        center_point = point(duct_start, tangent, gap+thickness+.35*height, .44*width)
        sections = []
        for i in range(duct_section_count):
            t = i/(duct_section_count-1); smooth = t*t*(3-2*t)
            x = duct_start+t*(engine_front_x_m-duct_start)
            y = center_point[1]+smooth*(engine_y_m-center_point[1])
            z = center_point[2]+smooth*(engine_z_m-center_point[2])
            r = .5*(diameter+smooth*(engine_duct_diameter_m-diameter))
            sections.append(tuple((a,b+y,c) for a,b,c in _circular_ring(x,r,z,ring_count)))
        append(name+'_duct', 'duct', sections, 'station')
    return width*height

