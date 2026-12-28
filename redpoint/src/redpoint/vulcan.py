"""Import the pinned Vulcan Rev 001 CAD as a visual-only native Unreal aircraft.

Run with the existing WHISPER Python environment (gmsh). No volume mesh, solver,
flight-model rewrite, original CAD modification, or active-scenario replacement.
"""
from __future__ import annotations
import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import struct

STEP_SHA256 = '1219d169b0fa1e384f1a231692b60c99073a0d55bf17ae4d5cba7ee5c0c347cf'
CG_M = [0.9, 0.0, 0.0]  # Rev_001 aircraft_export_project.json: estimated mass properties


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_stl(path, triangles):
    """Source metres/x aft/y right/z up -> binary STL millimetres, same axes."""
    records = []
    minimum, maximum = [math.inf]*3, [-math.inf]*3
    for triangle in triangles:
        if len(triangle) != 3 or any(len(v) != 3 for v in triangle):
            raise ValueError('Expected triangular XYZ vertices')
        if not all(math.isfinite(v) for point in triangle for v in point):
            raise ValueError('Non-finite CAD coordinate')
        a,b,c = triangle
        u,v = [b[i]-a[i] for i in range(3)], [c[i]-a[i] for i in range(3)]
        n = [u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0]]
        length = math.sqrt(sum(x*x for x in n))
        if length <= 1e-16: continue
        for point in triangle:
            for i in range(3):
                minimum[i] = min(minimum[i], point[i]); maximum[i] = max(maximum[i], point[i])
        records.append(struct.pack('<12fH', *[x/length for x in n],
            *[x*1000 for point in triangle for x in point], 0))
    if not records: raise ValueError('CAD produced no nondegenerate triangles')
    # Guard metres/mm confusion against the pinned Vulcan's documented envelope.
    extents = [maximum[i]-minimum[i] for i in range(3)]
    if not (1.4 < extents[0] < 1.8 and .9 < extents[1] < 1.05 and .3 < extents[2] < .45):
        raise ValueError(f'Unexpected Vulcan bounds in metres: {extents}')
    with Path(path).open('xb') as stream:
        stream.write(b'REDPOINT Vulcan Rev001 visual only; mm x-aft y-right z-up'.ljust(80,b'\0'))
        stream.write(struct.pack('<I',len(records)))
        stream.writelines(records)
    return {'triangles':len(records), 'minimum_m':minimum, 'maximum_m':maximum}


def tessellate(step, output):
    if sha256(step) != STEP_SHA256:
        raise ValueError('Expected the hash-pinned Vulcan Rev 001 aircraft_cfd.step, not another CAD file or LFS pointer')
    try:
        import gmsh
    except ImportError as exc:
        raise ValueError('Use the existing WHISPER Python environment with gmsh installed') from exc
    if gmsh.isInitialized(): raise ValueError('Use a separate process; an existing Gmsh session is active')
    gmsh.initialize()
    try:
        gmsh.option.setNumber('General.Terminal', 0)
        gmsh.option.setString('Geometry.OCCTargetUnit', 'M')
        gmsh.model.add('Vulcan visual')
        gmsh.model.occ.importShapes(str(Path(step).resolve()))
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber('Mesh.MeshSizeMin', .002)
        gmsh.option.setNumber('Mesh.MeshSizeMax', .015)
        gmsh.option.setNumber('Mesh.MeshSizeFromCurvature', 24)
        gmsh.option.setNumber('Mesh.ElementOrder', 1)
        gmsh.model.mesh.generate(2)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        nodes = {int(t):coords[3*i:3*i+3].tolist() for i,t in enumerate(tags)}
        types, _, groups = gmsh.model.mesh.getElements(2)
        triangles = []
        for kind, group in zip(types, groups):
            if kind != 2: raise ValueError('Expected only linear surface triangles')
            triangles.extend([[nodes[int(t)] for t in group[i:i+3]] for i in range(0,len(group),3)])
        result = write_stl(output, triangles)
        result['gmsh_version'] = gmsh.__version__
        return result
    finally:
        gmsh.finalize()


def visual_scenario(scenario, stl):
    from .scenario import validate_scenario
    result = deepcopy(validate_scenario(scenario))
    command = result.get('viewer_command', [])
    if len(command) < 2: raise ValueError('Configure a native Unreal viewer first')
    capability = Path(command[1]).parent / 'redpoint-viewer.json'
    if not capability.is_file() or json.loads(capability.read_text()).get('vulcan_visual_version') != 1:
        raise ValueError('Rebuild the native viewer from this checkout before importing Vulcan')
    remove = ('-OxcartStl=', '-OxcartScale=', '-RedpointVulcanVisual')
    result['viewer_command'] = [x for x in command if not x.startswith(remove)] + [
        '-OxcartStl='+str(Path(stl).resolve()), '-OxcartScale=1', '-RedpointVulcanVisual']
    result['name'] = 'Vulcan Rev 001 visual only / ' + result['name']
    # native_setup describes the old source mesh, not this separately retained import.
    result.pop('native_setup', None)
    return validate_scenario(result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--step', type=Path, required=True)
    parser.add_argument('--scenario', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New directory; never overwrites existing work')
    args = parser.parse_args(argv)
    # Validate viewer before spending time on tessellation or writing output.
    source = json.loads(args.scenario.read_text(encoding='utf-8-sig'))
    stl = args.output.resolve() / 'vulcan-visual-mm.stl'
    scenario = visual_scenario(source, stl)
    args.output.mkdir(parents=True, exist_ok=False)
    info = tessellate(args.step, stl)
    info.update(schema_version=1, aircraft='Vulcan Rev 001', source_step=str(args.step.resolve()),
        source_sha256=STEP_SHA256, stl_sha256=sha256(stl), units='mm',
        axes='x aft, y right, z up', origin='nose centerline', visual_cg_m=CG_M,
        cg_basis='Rev_001 aircraft_export_project.json estimate, not measured CG',
        dynamics='unchanged; visual-only aircraft substitution, not Vulcan flight validation')
    for name,data in [('import.json',info),('scenario.json',scenario)]:
        (args.output / name).write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
    print(args.output.resolve() / 'scenario.json')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
