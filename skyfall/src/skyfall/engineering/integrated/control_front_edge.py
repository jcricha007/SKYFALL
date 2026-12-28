"""Unswept control hinges, with matching airfoil sections and parent cutouts."""
import math


def rotate_hinge(point, first, second, degrees):
    """Rigid rotation about a spanwise hinge using Rodrigues' formula."""
    vector = tuple(b-a for a,b in zip(first,second))
    length = math.sqrt(sum(v*v for v in vector))
    axis = tuple(v/length for v in vector)
    relative = tuple(p-a for p,a in zip(point,first))
    dot = sum(a*b for a,b in zip(axis,relative))
    cross = (axis[1]*relative[2]-axis[2]*relative[1],
             axis[2]*relative[0]-axis[0]*relative[2], axis[0]*relative[1]-axis[1]*relative[0])
    angle = math.radians(degrees)
    return tuple(origin + v*math.cos(angle) + c*math.sin(angle) + u*dot*(1-math.cos(angle))
                 for origin,v,c,u in zip(first,relative,cross,axis))


def append_perpendicular_controls(curves, *, point, surface_point, stations,
                                  root_airfoil, tip_airfoil, airfoil_count,
                                  inboard, outboard, chord_fraction, gap_m, deflection_deg):
    # Imported here because geometry calls this helper after defining Curve3D.
    from .geometry import Curve3D
    from .airfoils import blend_airfoils

    root, tip = stations[0][0], stations[-1][0]
    first, last = root+inboard*(tip-root), root+outboard*(tip-root)
    knots = {first, last, (first+last)/2,
             *(s[0] for s in stations if first < s[0] < last)}
    # Sample incidence as well as every planform break when finding a shared
    # chord interval. Never move the user's span bounds or draw off the wing.
    checks = sorted(knots | {first+(last-first)*i/64 for i in range(65)})
    forward = max(point(y,0.)[0] for y in checks)
    aft = min(point(y,1.)[0] for y in checks)
    if aft-forward <= 1e-6:
        raise ValueError('Wing control-surface perpendicular front edge cannot fit across this span. '
                         'Move the inboard control edge outboard, move the outboard edge inboard, '
                         'or reduce wing sweep; the sections need overlapping chords.')
    hinge_x = aft-chord_fraction*(aft-forward)

    def hinge(y):
        lead, trail = point(y,0.), point(y,1.)
        fraction = (hinge_x-lead[0])/(trail[0]-lead[0])
        p = point(y,fraction)
        return (hinge_x,p[1],p[2])

    hinge_first, hinge_last = hinge(first), hinge(last)

    def rotate(p):
        return rotate_hinge(p,hinge_first,hinge_last,deflection_deg)

    spans = sorted(knots)
    outline = (hinge_first,hinge_last,*(rotate(point(y,1.)) for y in reversed(spans)))
    for sign, side in ((1,'right'),(-1,'left')):
        curves.append(Curve3D('wing.control_surface.'+side,
            tuple((x,sign*y,z) for x,y,z in outline),'control_surface',closed=True))

    def intersection(branch, x):
        for a,b in zip(branch,branch[1:]):
            if (a[0]-x)*(b[0]-x) <= 1e-24:
                if abs(b[0]-a[0]) < 1e-14:
                    continue
                t = (x-a[0])/(b[0]-a[0])
                return (x,a[1]+t*(b[1]-a[1]),a[2]+t*(b[2]-a[2]))
        raise ValueError('Wing control-surface perpendicular front edge misses the airfoil skin. '
                         'Reduce control span or sweep, or increase control chord fraction.')

    for index,y in enumerate(spans):
        normalized = blend_airfoils(root_airfoil,tip_airfoil,(y-root)/(tip-root),point_count=airfoil_count)
        leading = min(range(len(normalized)),key=lambda i:normalized[i][0])
        upper = [surface_point(y,p) for p in normalized[:leading+1]]
        lower = [surface_point(y,p) for p in (*normalized[leading:],normalized[0])]
        trailing_x = upper[0][0]
        profile = tuple(intersection(upper,trailing_x+(hinge_x-trailing_x)*i/12) for i in range(13))
        profile += tuple(intersection(lower,hinge_x+(trailing_x-hinge_x)*i/12) for i in range(12))
        for sign,side in ((1,'right'),(-1,'left')):
            points = tuple((p[0],sign*p[1],p[2]) for p in map(rotate,profile))
            curves.append(Curve3D(f'wing.control_surface.section.{index}.{side}',points,
                'control_surface',closed=True,section_breaks=(12,13)))
        cut_y = y-gap_m if index == 0 else y+gap_m if index == len(spans)-1 else y
        suffix = 'inner' if index == 0 else 'outer' if index == len(spans)-1 else 'middle'
        cut_aft = max(point(s[0],1.)[0] for s in stations)+1.
        for sign,side in ((1,'right'),(-1,'left')):
            curves.append(Curve3D(f'wing.cutout.section.{index}.{suffix}.{side}',
                ((hinge_x-gap_m,sign*cut_y,-1.),(cut_aft,sign*cut_y,-1.),
                 (cut_aft,sign*cut_y,1.),(hinge_x-gap_m,sign*cut_y,1.)),
                'cutout',closed=True))
