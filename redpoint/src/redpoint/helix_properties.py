"""Translate one shared HELIX revision to explicit SI flight inputs for review."""
from copy import deepcopy

from .aircraft_definition import capture, digest, vector
from .engineering_inputs import compile_inputs, validate_snapshot
from .scenario import number


def identity(document):
    if not document:
        return None
    project_id = document['project'].get('engineering', {}).get('project_id')
    return dict(id=project_id or 'HELIX', revision=document['revision'], sha256=document['snapshot'])


def configuration(design):
    return 'redpoint-design:' + digest(design)


def properties(document):
    project = document['project']
    conventions = project.get('engineering', {}).get('conventions', {})
    if (document.get('units') != 'm' or document.get('frame') != 'geometry_aru'
            or conventions.get('origin', 'nose_centerline') != 'nose_centerline'
            or conventions.get('body_frame', 'body_frd') != 'body_frd'
            or conventions.get('geometry_frame', 'geometry_aru') != 'geometry_aru'):
        raise ValueError('Review the HELIX origin, units and coordinate frames before linking.')
    for unit, expected in [('length', 'm'), ('mass', 'kg'), ('area', 'm2'), ('inertia', 'kg*m2')]:
        if conventions.get('units', {}).get(unit, expected) != expected:
            raise ValueError('HELIX properties must use SI units.')
    refs = document['references']
    dimensions = {target: number(refs.get(source), source, 1e-12)
                  for target, source in [('S_m2', 'area_m2'), ('b_m', 'span_m'), ('cbar_m', 'chord_m')]}
    props = project.get('mass_properties') or {}
    mode = props.get('mode', 'estimate')
    if mode not in ('estimate', 'layout'):
        raise ValueError('Unknown HELIX mass model.')
    if mode == 'layout' or props.get('layout_file'):
        # No filesystem access from shared project paths. An unframed layout
        # cannot establish how a tensor and CG align with native axes.
        if (props.get('frame') not in ('body_frd', 'geometry_aru')
                or props.get('tensor_reference') != 'aggregate_center_of_mass'
                or 'inertia_tensor_kg_m2' not in props or 'total_mass_kg' not in props):
            return dimensions, None
    cg = props.get('center_of_mass_m')
    tensor = props.get('inertia_tensor_kg_m2')
    mass = props.get('total_mass_kg', project.get('aircraft', {}).get('design_mass_kg'))
    if tensor is None:
        diagonal = [props.get(axis + '_kg_m2') for axis in ('roll', 'pitch', 'yaw')]
        if None in diagonal:
            return dimensions, None
        tensor = [[v if i == j else 0 for j in range(3)] for i, v in enumerate(diagonal)]
    if cg is None or mass is None:
        return dimensions, None
    cg = vector(cg, 'HELIX CG')
    if not isinstance(tensor, list) or len(tensor) != 3:
        raise ValueError('Expected a 3 by 3 HELIX inertia tensor')
    tensor = [vector(row, 'HELIX inertia') for row in tensor]
    signs = (-1, 1, -1)
    frame = props.get('frame', 'geometry_aru')
    if frame == 'body_frd':
        cg = [x*s for x, s in zip(cg, signs)]
    elif frame == 'geometry_aru':
        tensor = [[x*signs[i]*signs[j] for j, x in enumerate(row)] for i, row in enumerate(tensor)]
    else:
        raise ValueError('Unsupported HELIX mass frame')
    return dimensions, dict(mass_kg=number(mass, 'HELIX mass', 1e-6), cg_structural_m=cg,
                            inertia_body_kgm2=tensor)


def review_helix(scenario, document):
    design = identity(document)
    if design is None:
        raise ValueError('Share a HELIX design first.')
    validate_snapshot(scenario)
    base = deepcopy(scenario)
    old = base.get('engineering_inputs')
    key = configuration(design)
    replacing = bool(old and old['bundle']['configuration_id'] != key)
    if replacing:
        # Never relabel a previous revision's solver results as current.
        raise ValueError('These applied inputs belong to another revision. Open an independent baseline scenario first.')
    dimensions, mass = properties(document)
    reference = deepcopy(capture(base)['reference'])
    reference.update(dimensions)
    reference['_src'] = 'HELIX dimensions with retained aerodynamic reference and neutral point'
    source = dict(status='assumed' if mass else 'calculated',
                  reference='HELIX ' + design['revision'] + ' | Generated dimensions. '
                            'Aerodynamic reference and neutral point retained from the scenario. '
                            + ('Mass properties require review.' if mass else 'No complete framed mass input.'))
    cad = dict(reference=reference, source=source)
    if mass and not (old and 'mass' in old['bundle']['inputs'].get('structures', {})):
        cad['mass'] = mass
    bundle = dict(schema_version=1, kind='redpoint-engineering-inputs',
                  configuration_id=key, inputs=dict(cad=cad))
    return compile_inputs(base, bundle, design=design)
