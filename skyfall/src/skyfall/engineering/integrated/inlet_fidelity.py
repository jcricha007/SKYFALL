"""Shared inlet geometry and geometric screening, in metres and SI flow units."""
from __future__ import annotations

import math


class InletStationsError(ValueError):
    """The inlet throat, exit, and engine face are not in axial order."""


def resolve_inlet_type(geometry):
    """Resolve explicit selection on a private normalized geometry copy."""
    selection = str(geometry['inlet'].get('type', 'legacy')).strip().lower()
    if selection not in {'legacy', 'pitot', 'hood_scoop', 'belly_scoop', 'side_scoop', 'axisymmetric_spike'}:
        raise ValueError('geometry.inlet.type must be legacy, pitot, hood_scoop, belly_scoop, side_scoop, or axisymmetric_spike.')
    from .geometry import _integer
    count = _integer(geometry['inlet'].get('section_count',9), 'geometry.inlet.section_count', minimum=3)
    if count > 65:
        raise ValueError('geometry.inlet.section_count must be from 3 through 65.')
    if selection != 'legacy':
        geometry['nose']['mode'] = 'front_inlet' if selection in {'pitot', 'axisymmetric_spike'} else 'rounded'
        for name in ('hood_scoop', 'belly_scoop', 'side_scoop'):
            geometry[name]['enabled'] = selection == name
        geometry['inlet']['aerospike']['enabled'] = selection == 'axisymmetric_spike'
    mode = str(geometry['inlet'].get('passage_mode', 'throat')).strip().lower()
    geometry['inlet']['passage_mode'] = mode
    if mode == 'straight':
        geometry['inlet']['aerospike']['enabled'] = False
    return selection


def _stations(required, sampled):
    values=list(required)
    for x in sampled:
        if not any(math.isclose(x,v,abs_tol=1e-10,rel_tol=0) for v in values):
            values.append(x)
    return sorted(values)


def append_front_inlet(curves, *, settings, capture_diameter_m, exit_diameter_m,
                       engine_front_x_m, engine_z_m, engine_face_diameter_m, ring_count):
    from .geometry import Curve3D, _positive, _finite, _integer, _circular_ring
    mode = str(settings.get('passage_mode', 'throat')).strip().lower()
    if mode not in {'throat', 'direct', 'straight'}:
        raise ValueError('geometry.inlet.passage_mode must be throat, direct, or straight.')
    throat_x = throat_d = None
    if mode == 'straight':
        if engine_front_x_m <= 0:
            raise InletStationsError('A straight inlet needs the engine face aft of the nose.')
        capture_diameter_m = exit_diameter_m = engine_face_diameter_m
        # Split the same bore into inlet and duct reference lofts; no area change.
        exit_x = engine_front_x_m / 2
    else:
        exit_x = _positive(settings.get('exit_x_m'), 'geometry.inlet.exit_x_m')
    if mode == 'throat':
        throat_x = _positive(settings.get('throat_x_m'), 'geometry.inlet.throat_x_m')
        throat_d = _positive(settings.get('throat_diameter_m'), 'geometry.inlet.throat_diameter_m')
    if mode == 'throat' and not 0 < throat_x < exit_x < engine_front_x_m:
        raise InletStationsError(
            "Inlet stations are out of order. Positions measured aft from the nose: "
            f"throat {throat_x:.4g} m; inlet exit {exit_x:.4g} m; "
            f"engine front {engine_front_x_m:.4g} m. "
            "Required order: nose, throat, inlet exit, engine front. "
            "The inlet exit must be ahead of the engine face."
        )
    if mode == 'direct' and not 0 < exit_x < engine_front_x_m:
        raise InletStationsError('The direct inlet exit must be ahead of the engine face and aft of the nose.')
    if throat_d is not None and throat_d > min(capture_diameter_m, exit_diameter_m):
        raise ValueError('geometry.inlet.throat_diameter_m must not exceed the capture or exit diameter.')
    count = _integer(settings.get('section_count', 9), 'geometry.inlet.section_count', minimum=3)
    if count > 65:
        raise ValueError('geometry.inlet.section_count must be from 3 through 65.')
    cy = 0.0 if mode == 'straight' else _finite(settings.get('center_y_m', 0), 'geometry.inlet.center_y_m')
    cz = engine_z_m / 2 if mode == 'straight' else _finite(settings.get('center_z_m', 0), 'geometry.inlet.center_z_m')
    def wall(x):
        if mode != 'throat':
            return (capture_diameter_m + x / exit_x * (exit_diameter_m - capture_diameter_m)) / 2
        if x <= throat_x:
            t = x / throat_x
            return (capture_diameter_m + t * (throat_d-capture_diameter_m)) / 2
        t = (x-throat_x)/(exit_x-throat_x)
        return (throat_d + t * (exit_diameter_m-throat_d)) / 2
    def center(x):
        if mode == 'straight':
            return 0.0, engine_z_m * x / engine_front_x_m
        # Capture stays on the nose centerline; offset is reached at the throat.
        t = min(1, x/(throat_x if throat_x is not None else exit_x))
        t = t*t*(3-2*t)
        return cy*t, cz*t
    def ring(x, radius, y, z):
        return tuple((a, b+y, c) for a,b,c in _circular_ring(x, radius, z, ring_count))
    def append(prefix, category, definitions):
        rings = [ring(x,r,y,z) for name,x,r,y,z in definitions]
        for (name,*_), points in zip(definitions, rings):
            curves.append(Curve3D(prefix+'.station.'+name, points, category, closed=True))
        for index in range(0, ring_count, max(1,ring_count//4)):
            curves.append(Curve3D(prefix+f'.guide.{index:02d}', tuple(r[index] for r in rings), category))
    spike = settings['aerospike']
    enabled = bool(spike.get('enabled')) and mode != 'straight'
    required = (0.0, throat_x, exit_x) if throat_x is not None else (0.0, exit_x)
    xs = _stations(required, (exit_x*i/(count-1) for i in range(count)))
    if enabled:
        tip = _positive(spike.get('tip_x_m'), 'geometry.inlet.aerospike.tip_x_m', allow_zero=True)
        length = _positive(spike.get('length_m'), 'geometry.inlet.aerospike.length_m')
        tip_r = _positive(spike.get('tip_radius_m'), 'geometry.inlet.aerospike.tip_radius_m')
        base_r = _positive(spike.get('base_diameter_m'), 'geometry.inlet.aerospike.base_diameter_m')/2
        exponent = _finite(spike.get('profile_exponent',1), 'geometry.inlet.aerospike.profile_exponent')
        if not .5 <= exponent <= 3:
            raise ValueError('Aerospike profile exponent must be from 0.5 through 3.')
        if not 0 <= tip < tip+length <= exit_x:
            raise ValueError('Aerospike tip and base must lie inside the inlet.')
        if not 0 < tip_r < base_r:
            raise ValueError('Aerospike tip radius must be smaller than its base radius.')
        spike_xs = _stations((tip, tip+length/2, tip+length),
            (tip+length*i/(count-1) for i in range(count)))
        if throat_x is not None and tip < throat_x < tip+length:
            spike_xs = _stations((throat_x,), spike_xs)
        xs = _stations(xs, spike_xs)
        spike_defs = []
        for i,x in enumerate(sorted(spike_xs)):
            r = tip_r+(base_r-tip_r)*((x-tip)/length)**exponent
            if r >= wall(x):
                raise ValueError('Aerospike must fit inside the inlet at every section.')
            name = 'tip' if x == tip else 'base' if x == tip+length else 'mid' if x == tip+length/2 else f'{i:02d}'
            spike_defs.append((name,x,r,*center(x)))
        append('aerospike', 'aerospike', spike_defs)
    definitions=[]
    for i,x in enumerate(sorted(xs)):
        name='capture' if x==0 else 'throat' if x==throat_x else 'exit' if x==exit_x else f'{i:02d}'
        definitions.append((name,x,wall(x),*center(x)))
    append('inlet', 'inlet', definitions)
    definitions=[]
    for i in range(count):
        t=i/(count-1); smooth=t if mode == 'straight' else t*t*(3-2*t)
        x=exit_x+t*(engine_front_x_m-exit_x)
        r=(exit_diameter_m+smooth*(engine_face_diameter_m-exit_diameter_m))/2
        name='inlet' if i==0 else 'engine_face' if i==count-1 else f'{i:02d}'
        definitions.append((name,x,r,cy*(1-smooth),cz+smooth*(engine_z_m-cz)))
    append('duct','duct',definitions)
    return {'inlet_passage_mode':mode, 'inlet_throat_x_m':throat_x, 'inlet_throat_diameter_m':throat_d,
            'inlet_exit_x_m':exit_x, 'aerospike_enabled':enabled}


def _section(curve):
    points=curve.points_m
    # Rings omit the duplicated closing point in canonical geometry.
    y=(min(p[1] for p in points)+max(p[1] for p in points))/2
    z=(min(p[2] for p in points)+max(p[2] for p in points))/2
    r=max(math.hypot(p[1]-y,p[2]-z) for p in points)
    return points[0][0],y,z,r


def inlet_report(curves, geometry, *, engine_count, engine_face_diameter_m, inlet_type, fuselage_profiles):
    from .geometry import _positive, _finite
    settings=geometry['inlet']
    target=_positive(settings.get('mass_flow_target_kg_s',0),'geometry.inlet.mass_flow_target_kg_s',allow_zero=True)
    density=_positive(settings.get('flow_density_kg_m3',1.225),'geometry.inlet.flow_density_kg_m3')
    velocity=_positive(settings.get('capture_velocity_m_s',0),'geometry.inlet.capture_velocity_m_s',allow_zero=True)
    limit=_finite(settings.get('max_diffuser_half_angle_deg',7),'geometry.inlet.max_diffuser_half_angle_deg')
    if not 0 < limit < 90:
        raise ValueError('Diffuser half-angle screening limit must be between 0 and 90 degrees.')
    checks=[]; paths=[]
    def check(code,passed,message):
        checks.append({'code':code,'status':'pass' if passed else 'warning','message':message})
    sections={}
    for c in curves:
        if c.closed and '.station.' in c.name and c.category in {'inlet','duct','aerospike'}:
            sections.setdefault(c.name.split('.station.')[0],[]).append(_section(c))
    spike=sorted(sections.get('aerospike',[]))
    def spike_radius(x):
        if not spike or x < spike[0][0] or x > spike[-1][0]:
            return 0.0
        for a,b in zip(spike,spike[1:]):
            if a[0] <= x <= b[0]:
                return a[3]+(x-a[0])/(b[0]-a[0])*(b[3]-a[3])
        return spike[-1][3]
    for name,values in sorted(sections.items()):
        if name=='aerospike':
            continue
        values=sorted(values)
        areas=[math.pi*(r*r-(spike_radius(x)**2 if name=='inlet' else 0)) for x,y,z,r in values]
        angles=[math.degrees(math.atan2(max(0,b[3]-a[3]),b[0]-a[0])) for a,b in zip(values,values[1:])]
        bends=[math.degrees(math.atan2(math.hypot(b[1]-a[1],b[2]-a[2]),b[0]-a[0])) for a,b in zip(values,values[1:])]
        row={'name':name,'capture_area_m2':areas[0],'minimum_flow_area_m2':min(areas),
             'exit_area_m2':areas[-1],'contraction_ratio':areas[0]/min(areas),
             'diffuser_area_ratio':areas[-1]/min(areas),'length_m':values[-1][0]-values[0][0],
             'max_diffuser_half_angle_deg':max(angles,default=0),'max_centerline_angle_deg':max(bends,default=0)}
        if name=='inlet':
            row['minimum_radial_clearance_m']=min(r-spike_radius(x) for x,y,z,r in values)
        row['minimum_flow_area_x_m']=values[areas.index(min(areas))][0]
        if name=='inlet' and settings.get('passage_mode', 'throat') == 'throat':
            throat_x=float(settings['throat_x_m'])
            row['throat_area_m2']=areas[next(i for i,v in enumerate(values) if math.isclose(v[0],throat_x,abs_tol=1e-10))]
            row['diffuser_length_m']=float(settings['exit_x_m'])-throat_x
        elif name == 'inlet':
            row['throat_area_m2'] = None
            row['diffuser_length_m'] = 0.0 if settings['passage_mode'] == 'straight' else row['length_m']
        paths.append(row)
        check(name+'_diffuser_angle',row['max_diffuser_half_angle_deg']<=limit,
              f"{name} maximum sampled diffuser half-angle {row['max_diffuser_half_angle_deg']:.2f} deg; screening limit {limit:.2f} deg.")
        if name != 'inlet':
            delta=abs(2*values[-1][3]-engine_face_diameter_m)
            check(name+'_engine_face',delta<=1e-7,f'{name} engine-face diameter mismatch {delta:.6f} m.')
    capture_area=0.0
    effective_area=0.0
    if 'inlet' in sections:
        capture_area=math.pi*min(sections['inlet'])[3]**2
        effective_area=next(p['capture_area_m2'] for p in paths if p['name']=='inlet')
        from .geometry import _interpolate_fuselage_profile
        utilization=0.0
        for curve in curves:
            if curve.category!='inlet' or not curve.closed:
                continue
            for x,y,z in curve.points_m:
                profile=_interpolate_fuselage_profile(fuselage_profiles,x)
                if profile is None:
                    utilization=math.inf
                    break
                width,upper,lower,power=profile
                height=upper if z>=0 else lower
                utilization=max(utilization,(abs(y)/width)**power+(abs(z)/height)**power)
        check('inlet_internal_clearance',utilization<=1+1e-7,
              'Sampled inlet flow envelope '+('fits inside' if utilization<=1+1e-7 else 'extends outside')+' the fuselage reference skin.')
    diverters=[]
    for name in ('hood_scoop','belly_scoop','side_scoop'):
        if geometry[name]['enabled']:
            # Gross rectangular capture projection; skin/cowl do not define a CFD throat.
            mounts = 2 if name == 'side_scoop' and geometry[name]['side'] == 'both' else 1
            area=mounts*float(geometry[name]['width_m'])*float(geometry[name]['height_m'])
            d=geometry[name]['diverter']
            diverters.append({'scoop':name,'mount_count':mounts,'enabled':bool(d['enabled']),
                'gap_m':float(d['gap_m']) if d['enabled'] else 0.,
                'thickness_m':float(d['thickness_m']) if d['enabled'] else 0.,
                'length_m':float(d['length_m']) if d['enabled'] else 0.,
                'leading_extension_m':float(d['leading_extension_m']) if d['enabled'] else 0.})
            capture_area+=area
            effective_area+=area
    if geometry['side_scoop']['enabled'] and engine_count == 2 and geometry['side_scoop']['side'] != 'both':
        check('side_intake_engine_coverage',False,'Only one side intake is active for twin engines; no side-intake duct is routed to the opposite engine.')
    available=density*velocity*effective_area
    if target>0:
        check('inlet_mass_flow',available>=target,
              f'Capture rho*V*A estimate {available:.3f} kg/s; total installation target {target:.3f} kg/s.')
    engine_inlets=[_section(c) for c in curves if c.category=='engine' and c.closed and c.name.endswith('00_inlet_flange')]
    engine_inlet_diameter=2*engine_inlets[0][3] if engine_inlets else None
    if engine_inlet_diameter is not None and paths:
        mismatch=abs(engine_face_diameter_m-engine_inlet_diameter)
        check('inlet_engine_envelope_compatibility',mismatch<=1e-7,
              f'Configured duct face {engine_face_diameter_m:.6f} m versus modeled engine inlet flange {engine_inlet_diameter:.6f} m; diameter mismatch {mismatch:.6f} m.')
    if not capture_area:
        check('inlet_capture_missing',False,'No active capture inlet is modeled.')
    return {'schema_version':1,'units':'SI','type':inlet_type,'passage_mode':settings.get('passage_mode', 'throat'),
            'paths':paths,'checks':checks,'diverters':diverters,
            'gross_capture_area_m2':capture_area,'effective_capture_area_m2':effective_area,'engine_count':engine_count,
            'configured_engine_face_diameter_m':engine_face_diameter_m,
            'modeled_engine_inlet_diameter_m':engine_inlet_diameter,
            'total_engine_face_area_m2':engine_count*math.pi*(engine_face_diameter_m/2)**2,
            'mass_flow_target_kg_s':target,'capture_flow_estimate_kg_s':available,
            'limitations':['Geometric screening only; no pressure recovery, choking, boundary-layer, shock or flow-balance prediction.',
                           'Scoop capture area is a gross width*height projection; diverter bypass gap is excluded.',
                           'Diverters are stand-off reference splitter plates; boundary-layer rejection and pressure recovery are unverified.',
                           'Side ducts route to the shared single engine or corresponding twin engine; splitter/flow balance is unverified.',
                           'Solid CAD clears the inlet, modeled internal engine case, and aft passage through the tail outlet; flow and keep-out envelopes remain construction references. Engine internals and manufactured wall thickness are not modeled.']}

