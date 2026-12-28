# Numerical regression cases migrated from PRISM at 0db8e38.
"""Known engineering examples and persisted identity acceptance checks."""
from copy import deepcopy
import json
import math
import numpy as np
import pytest
import yaml
from redpoint.engineering.conventions.units import convert, to_si
from redpoint.engineering.conventions.frames import RigidTransform, convert_frame
from redpoint.engineering.integrated.model import new_project, save_project, load_project, validate_project, WorkflowProjectError
from redpoint.engineering.integrated.geometry import build_aircraft_geometry

@pytest.mark.parametrize('value,unit,dimension,expected', [(250, 'mm', 'length', 0.25), (12, 'in', 'length', 0.3048), (2500, 'g', 'mass', 2.5), (1, 'lb', 'mass', 0.45359237), (180, 'deg', 'angle', math.pi), (2, 'min', 'time', 120), (1000000.0, 'mm2', 'area', 1), (1000000000.0, 'mm3', 'volume', 1), (1000000000.0, 'g*mm2', 'inertia', 1), (1, 'g/cm3', 'density', 1000)])
def test_known_si_conversions(value, unit, dimension, expected):
    assert to_si(value, unit, dimension=dimension) == pytest.approx(expected)

def test_units_reject_dimension_errors_and_nonfinite_values():
    for args in [(1, 'm', 'kg'), (1, 'unknown', 'm'), (float('nan'), 'm', 'mm')]:
        with pytest.raises(ValueError):
            convert(*args)
    with pytest.raises(ValueError):
        to_si(1, 'deg', dimension='length')
    np.testing.assert_allclose(convert([0, 1000, 2000], 'mm', 'm'), [0, 1, 2])

def test_aircraft_frame_conversion_preserves_handedness_and_distances():
    points = np.array([[1, 2, 3], [-4, 5, -6]])
    body = convert_frame(points, 'geometry_aru', 'body_frd')
    np.testing.assert_array_equal(body, [[-1, 2, -3], [4, 5, 6]])
    np.testing.assert_array_equal(convert_frame(body, 'body_frd', 'geometry_aru'), points)
    basis = convert_frame(np.eye(3), 'geometry_aru', 'body_frd')
    np.testing.assert_array_equal(np.cross(basis[0], basis[1]), basis[2])
    assert np.linalg.norm(points[0] - points[1]) == pytest.approx(np.linalg.norm(body[0] - body[1]))
    with pytest.raises(ValueError):
        convert_frame(points, 'unspecified', 'body_frd')
    with pytest.raises(ValueError):
        convert_frame([1, 2], 'geometry_aru', 'body_frd')

def test_active_rotation_translation_vectors_and_inertia():
    q = (math.sqrt(0.5), 0, 0, math.sqrt(0.5))
    transform = RigidTransform((10, 20, 30), q)
    np.testing.assert_allclose(transform.points_to_parent([1, 0, 0]), [10, 21, 30])
    np.testing.assert_allclose(transform.vectors_to_parent([1, 0, 0]), [0, 1, 0], atol=1e-15)
    points = np.array([[1, 2, 3], [-4, 0, 2]])
    np.testing.assert_allclose(transform.points_to_local(transform.points_to_parent(points)), points, atol=1e-14)
    np.testing.assert_allclose(transform.tensor_to_parent(np.diag([1, 2, 3])), np.diag([2, 1, 3]), atol=1e-14)
    with pytest.raises(ValueError):
        RigidTransform(quaternion_wxyz=(2, 0, 0, 0))
    with pytest.raises(ValueError):
        RigidTransform(translation_m=(float('inf'), 0, 0))

def test_identity_survives_rename_save_reload_and_geometry_changes(tmp_path):
    project = new_project()
    identity = deepcopy(project['engineering'])
    project['project']['name'] = 'Renamed aircraft'
    project['engineering']['component_slots']['wing.left']['name'] = 'Port wing'
    project['geometry']['horizontal_tail']['enabled'] = False
    save_project(project, tmp_path / 'first.yaml')
    restored = load_project(tmp_path / 'first.yaml')
    save_project(restored, tmp_path / 'moved.yaml')
    moved = load_project(tmp_path / 'moved.yaml')
    assert moved == restored
    assert moved['engineering']['project_id'] == identity['project_id']
    assert moved['engineering']['component_slots']['wing.left']['id'] == identity['component_slots']['wing.left']['id']
    assert moved['engineering']['component_slots']['wing.left']['name'] == 'Port wing'
    assert new_project()['engineering']['project_id'] != identity['project_id']

def test_legacy_load_is_repeatable_and_saved_ids_survive_move(tmp_path):
    legacy = new_project()
    legacy.pop('engineering')
    path = tmp_path / 'legacy.yaml'
    path.write_text(yaml.safe_dump(legacy))
    a, b = (load_project(path), load_project(path))
    assert a['engineering'] == b['engineering']
    save_project(a, tmp_path / 'upgraded.yaml')
    assert load_project(tmp_path / 'upgraded.yaml')['engineering'] == a['engineering']
    assert 'engineering' not in yaml.safe_load(path.read_text())

@pytest.mark.parametrize('kind', ['duplicate', 'unit', 'frame', 'reference', 'uuid', 'geometry_frame'])
def test_invalid_metadata_is_rejected(kind, tmp_path):
    project = new_project()
    engineering = project['engineering']
    if kind == 'duplicate':
        engineering['component_slots']['wing.left']['id'] = engineering['component_slots']['wing.right']['id']
    elif kind == 'unit':
        engineering['display_units']['length'] = 'kg'
    elif kind == 'frame':
        engineering['conventions']['body_frame'] = 'unknown'
    elif kind == 'reference':
        engineering['moment_reference']['point_m'] = [float('nan'), 0, 0]
    elif kind == 'uuid':
        engineering['project_id'] = 'bad-id'
    else:
        project['geometry']['coordinate_system']['x_axis'] = 'forward'
    with pytest.raises(WorkflowProjectError):
        validate_project(project)
    with pytest.raises(WorkflowProjectError):
        save_project(project, tmp_path / 'bad.yaml')
    assert not (tmp_path / 'bad.yaml').exists()
