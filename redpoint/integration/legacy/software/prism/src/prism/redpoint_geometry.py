"""Build the visual from the very STEP revision delivered to REDPOINT."""
import hashlib
import json


def export_pair(project, path, progress):
    import cadquery as cq
    from .native_geometry_exports import export_application_geometry

    export_application_geometry(project, path, 'ANVIL', progress=progress)
    progress('Preparing REDPOINT display mesh')
    parts = cq.importers.importStep(str(path)).vals()
    if not parts:
        raise ValueError('No HELIX bodies available to display')
    solid = cq.Compound.makeCompound(parts)
    mesh = path.with_suffix('.stl')
    solid.exportStl(str(mesh), tolerance=0.2, angularTolerance=0.18,
                    ascii=False, relative=False)
    if not 84 < mesh.stat().st_size <= 32 * 1024**2:
        raise ValueError('REDPOINT display mesh is empty or exceeds 32 MiB')

    def pin(file):
        with file.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()

    project_bytes = json.dumps(project, sort_keys=True, separators=(',', ':'),
                               allow_nan=False).encode()
    info = dict(version=1, units='mm', frame='geometry_aru',
                project=hashlib.sha256(project_bytes).hexdigest(),
                step=pin(path), mesh=pin(mesh))
    path.with_suffix('.visual.json').write_text(json.dumps(info), encoding='utf-8')
