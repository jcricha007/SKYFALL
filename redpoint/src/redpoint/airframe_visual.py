"""Pin a linked visual for native launches without editing the saved scenario."""
from copy import deepcopy
import os
from pathlib import Path
import tempfile

from .model import resolve
from .visual_identity import capture, resolved_cg_flags, sha256

VISUAL_FLAGS = {'-oxcartstl', '-oxcartscale', '-redpointcgx', '-redpointcgy',
                '-redpointcgz', '-redpointvulcanvisual'}


def cache_mesh(airframe, directory):
    directory = Path(directory).absolute()
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (airframe.mesh_hash + '.stl')
    if not target.exists():
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(airframe.binary)
        try:
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    if target.is_symlink() or not target.is_file() or sha256(target) != airframe.mesh_hash:
        raise ValueError('Cached HELIX visual changed. Restore the recorded STL before launching.')
    return target


def attach_visual(scenario, airframe, directory):
    command = scenario.get('viewer_command', [])
    if not command:
        return scenario
    if len(command) < 2:
        raise ValueError('Open native setup to configure the Unreal viewer.')
    if airframe is None:
        raise ValueError('Wait for the HELIX mesh or deselect it under Airframe & Geometry.')
    model, _ = resolve(scenario)
    mesh = cache_mesh(airframe, directory)
    result = deepcopy(scenario)
    command = command[:2] + [arg for arg in command[2:]
                             if arg.partition('=')[0].lower() not in VISUAL_FLAGS]
    command += ['-OxcartStl=' + str(mesh), '-OxcartScale=1']
    command += resolved_cg_flags(model)
    if capture(command)['sha256'] != airframe.mesh_hash:
        raise ValueError('Visual changed while preparing the flight.')
    result['viewer_command'] = command
    return result
