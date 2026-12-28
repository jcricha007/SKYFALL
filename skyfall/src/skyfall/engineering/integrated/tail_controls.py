"""Tail controls reuse the wing profile, hinge, gap and deflection contract."""
from copy import deepcopy
from dataclasses import replace
import math

from .geometry import Curve3D, AircraftGeometry, _append_wing_control_surfaces
from .airfoils import resolve_airfoil
from .control_front_edge import rotate_hinge
from .tail_planform_edit import tail_stations


def tail_world(point, frame):
    x, span, thickness = point
    angle = math.radians(frame['cant_deg'])
    thickness *= frame['thickness_sign']
    return (x, frame['lateral_m'] + span*math.sin(angle) + thickness*math.cos(angle),
            frame['mount_z_m'] + span*math.cos(angle) - thickness*math.sin(angle))


def tail_local(point, frame):
    x, y, z = point
    y -= frame['lateral_m']; z -= frame['mount_z_m']
    angle = math.radians(frame['cant_deg'])
    return (x, y*math.sin(angle) + z*math.cos(angle),
            frame['thickness_sign']*(y*math.cos(angle) - z*math.sin(angle)))


def append_tail_controls(curves, project, settings, tail, body_length, semi_span):
    if not settings['enabled']:
        return {}
    if not tail['enabled']:
        raise ValueError('Enable the vertical tail before enabling its controls.')
    stations=tail_stations(tail)
    height = stations[-1][0]
    prefixes = sorted({c.name.split('.section.')[0] for c in curves
                       if c.category=='vertical_tail' and '.section.' in c.name})
    profiles = [resolve_airfoil(project,tail[key],point_count=28,
                legacy_thickness_ratio=tail['airfoil_thickness_ratio']) for key in ('root_airfoil','tip_airfoil')]
    frames = {}
    for index, prefix in enumerate(prefixes):
        left = len(prefixes)==2 and index==0
        sign = -1 if left else 1
        cant = sign*tail['cant_deg']
        frame = {'cant_deg':cant, 'thickness_sign':-1 if cant<0 else 1,
                 'lateral_m':sign*semi_span*tail['lateral_fraction_of_semispan'] if len(prefixes)==2 else 0,
                 'mount_z_m':tail['mount_z_m'], 'span_m':height, 'settings':deepcopy(settings),
                 'deflection_gain':-1 if left and tail['configuration']=='v_tail' else 1}
        command = deepcopy(settings)
        # The wing's positive local command moves its trailing edge toward -z.
        # Upright rudders move toward +Y; V-tail pairs move outward/downward.
        angle = -settings['deflection_deg']*frame['deflection_gain']*frame['thickness_sign']
        temporary = []
        try:
            _append_wing_control_surfaces(temporary,settings=command,
                root_x_m=body_length*tail['root_le_x_fraction'],
                planform_stations=stations,
                mount_z_m=0,dihedral_deg=0,root_incidence_deg=0,tip_incidence_deg=0,
                root_airfoil=profiles[0],tip_airfoil=profiles[1],airfoil_count=28,gap_m=settings['gap_m'])
        except ValueError as exc:
            raise ValueError(str(exc).replace("Wing", "Tail").replace("wing", "vertical_tail")) from exc
        # Rebuild the reference profiles at neutral after validation, then
        # rotate the complete control rigidly about its actual swept hinge.
        if settings['deflection_deg']:
            neutral = deepcopy(settings)
            neutral['deflection_deg'] = 0
            temporary = []
            _append_wing_control_surfaces(temporary,settings=neutral,
                root_x_m=body_length*tail['root_le_x_fraction'],
                planform_stations=stations,
                mount_z_m=0,dihedral_deg=0,root_incidence_deg=0,tip_incidence_deg=0,
                root_airfoil=profiles[0],tip_airfoil=profiles[1],airfoil_count=28,gap_m=settings['gap_m'])
        outline = next(c for c in temporary if c.name=='wing.control_surface.right')
        hinge_first=outline.points_m[0]
        hinge_second=max(outline.points_m,key=lambda p:p[1])
        skin_root = next(c for c in curves if c.name==prefix+'.section.0')
        if settings['inboard_span_fraction']*height - settings['gap_m'] < max(tail_local(p,frame)[1] for p in skin_root.points_m):
            raise ValueError('Tail control inboard span/gap overlaps the fuselage attachment; move it outboard.')
        for curve in temporary:
            if not curve.name.endswith('.right'):
                continue
            name = curve.name.replace('wing.',prefix+'.',1).removesuffix('.right')
            points = (tuple(rotate_hinge(p,hinge_first,hinge_second,angle) for p in curve.points_m)
                      if curve.category=='control_surface' else curve.points_m)
            curves.append(replace(curve,name=name,points_m=tuple(tail_world(p,frame) for p in points)))
        frames[prefix] = frame
    return frames


def tail_preview_proxy(model, prefix):
    frame = model.metadata['tail_controls'][prefix]
    cutters = tuple(replace(c,name=c.name.replace(prefix+'.','wing.',1)+'.right',
                    points_m=tuple(tail_local(p,frame) for p in c.points_m))
                    for c in model.curves if c.name.startswith(prefix+'.cutout.'))
    return frame, AircraftGeometry(cutters,{})

