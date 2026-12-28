import hashlib
import json
import struct

import pytest

from redpoint.aircraft_definition import digest
from redpoint.airframe_link import AirframeLink, load_pair


def pair(root, project=None):
    path = root/'aircraft.step'
    raw = bytes(80) + struct.pack('<I12fH', 1, 0, 0, 1, 0, 0, 0, 10, 0, 0, 0, 10, 0, 0)
    path.write_bytes(b'step fixture')
    path.with_suffix('.stl').write_bytes(raw)
    info = dict(version=1, units='mm', frame='geometry_aru', project=digest(project or {}),
                mesh=hashlib.sha256(raw).hexdigest(), step=hashlib.sha256(path.read_bytes()).hexdigest())
    path.with_suffix('.visual.json').write_text(json.dumps(info))
    return path


def test_changed_mesh_project_or_step_cannot_bind(tmp_path):
    path = pair(tmp_path)
    assert load_pair(path, {}).triangles.shape == (1, 3, 3)
    with pytest.raises(ValueError):
        load_pair(path, {'wing': {}})
    for suffix in ['.stl', '.step']:
        pair(tmp_path).with_suffix(suffix).write_bytes(b'changed')
        with pytest.raises(ValueError):
            load_pair(path, {})


def test_slow_results_cannot_restore_a_previous_aircraft(tmp_path):
    link = AirframeLink()
    item = load_pair(pair(tmp_path), {})
    link.receive(dict(domains=dict(geometry='first')))
    link.results.put((link.generation, item, ''))
    link.receive(dict(domains=dict(geometry='second')))
    link.poll()
    assert link.asset is None
    link.results.put((link.generation, item, ''))
    link.poll()
    link.receive(dict(domains=dict(geometry='second'), revision='new mission'))
    assert link.asset is item
