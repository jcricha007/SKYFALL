"""Place the actual wing skin's aft-most point at the fuselage tail station."""
from copy import deepcopy
from dataclasses import replace
import math


def solve_aft_alignment(project, profiles):
    from .geometry import workflow_wing, _append_horizontal_surface
    from .airfoils import resolve_airfoil

    trial = deepcopy(project)
    wing = trial['geometry']['wing']
    wing['align_aft_to_tail'] = False
    length = float(trial['aircraft']['body_length_m'])
    count = int(wing['airfoil_point_count'])
    airfoils = [resolve_airfoil(trial,wing[key],point_count=count,
        legacy_thickness_ratio=wing['airfoil_thickness_ratio']) for key in ('root_airfoil','tip_airfoil')]

    def at(root_x):
        wing['root_le_x_fraction'] = root_x/length
        solution = workflow_wing(trial,profiles=profiles)
        curves = []
        _append_horizontal_surface(curves,name='wing',category='wing',root_x_m=root_x,
            stations=solution.stations,dihedral_deg=float(wing['dihedral_deg']),
            root_incidence_deg=float(wing['root_incidence_deg']),tip_incidence_deg=float(wing['tip_incidence_deg']),
            root_airfoil=airfoils[0],tip_airfoil=airfoils[1],airfoil_count=count,
            mount_z_m=float(wing['mount_z_m']),root_clearance_m=float(wing['root_clearance_m']),
            spanwise_section_count=int(wing['spanwise_section_count']),fuselage_profiles=profiles)
        aft = max(p[0] for curve in curves if '.section.' in curve.name for p in curve.points_m)
        return replace(solution,root_x_m=root_x), aft-length

    error = ('Wing-to-tail alignment cannot fit this wing on the fuselage. Reduce wing chord/span or sweep, '
             'move its mount toward the fuselage centre, or release Align wing aft point with tail.')
    x0 = length*float(wing['root_le_x_fraction'])
    current = None
    for seed in (x0,length*.25,length*.5,0.):
        try:
            current,f0 = at(seed);x0=seed
            break
        except ValueError:
            continue
    if current is None:
        raise ValueError(error)
    if abs(f0) <= 1e-9:
        return current
    x1 = x0-f0
    for _ in range(32):
        for _ in range(16):
            try:
                candidate,f1 = at(x1)
                break
            except ValueError:
                x1=(x0+x1)/2
        else:
            raise ValueError(error)
        if abs(f1) <= 1e-9:
            return candidate
        if abs(f1-f0) < 1e-14:
            break
        target = x1-f1*(x1-x0)/(f1-f0)
        if not math.isfinite(target):
            break
        x0,f0,x1 = x1,f1,target
    raise ValueError(error)
