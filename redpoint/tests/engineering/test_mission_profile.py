"""Mission input ownership, inheritance and retained evidence behavior."""
from copy import deepcopy

import pytest

from redpoint.engineering.aircraft import add_configuration, resolve_configuration
from redpoint.engineering.integrated.model import load_project, new_project, save_project
from redpoint.engineering.lineage import record_artifact
from redpoint.engineering.mission_profile import FIELDS, get_profile, profile_basis, set_profile


def test_profile_roundtrip_changes_only_requested_fields_and_stales_dependencies(tmp_path):
    original = record_artifact(new_project(), 'mission-screen', ['flight_condition', 'mission'])
    original = record_artifact(original, 'mass-only', ['mass_properties'])
    original['results']['old-report'] = {'status': 'complete', 'value': 42}
    before = deepcopy(original)
    values = get_profile(original)
    values['mission.hold_duration_s'] = 33.125678912345
    updated = set_profile(original, values)
    assert original == before
    assert updated['geometry'] == original['geometry']
    assert updated['mission']['fuel_reserve_fraction'] == original['mission']['fuel_reserve_fraction']
    assert updated['mission']['calculated_fuel_kg'] == original['mission']['calculated_fuel_kg']
    assert updated['lineage']['artifacts']['mission-screen']['freshness'] == 'stale'
    assert updated['lineage']['artifacts']['mass-only']['freshness'] == 'current'
    assert updated['results']['old-report']['value'] == 42
    saved = load_project(save_project(updated, tmp_path / 'mission.prism'))
    assert get_profile(saved) == values
    assert set_profile(saved, values)['lineage']['revision'] == saved['lineage']['revision']


def test_variant_edit_preserves_inheritance_other_overrides_and_stable_identity():
    project = add_configuration(new_project(), 'Cruise', {'flight_condition.mach': .8, 'propulsion.engine_count': 2})
    original = deepcopy(project)
    identity = profile_basis(project, 'Cruise')[1]
    values = get_profile(project, 'Cruise')
    values['mission.hold_duration_s'] = 60.
    updated = set_profile(project, values, 'Cruise')
    assert project == original
    assert get_profile(updated) == get_profile(original)
    assert profile_basis(updated, 'Cruise')[1] == identity
    overrides = updated['design_configurations']['items'][1]['overrides']
    assert overrides == {'flight_condition.mach': .8, 'propulsion.engine_count': 2, 'mission.hold_duration_s': 60.}
    baseline = get_profile(updated); baseline['flight_condition.altitude_m'] = 3000.
    changed = set_profile(updated, baseline)
    assert get_profile(changed, 'Cruise')['flight_condition.altitude_m'] == 3000.
    assert get_profile(changed, 'Cruise')['flight_condition.mach'] == .8
    assert resolve_configuration(changed, 'Cruise')['propulsion']['engine_count'] == 2


@pytest.mark.parametrize('label,path,allow_zero', FIELDS)
@pytest.mark.parametrize('value', [float('nan'), float('inf'), -1., True, '2', None])
def test_invalid_profile_is_rejected_without_partial_mutation(label, path, allow_zero, value):
    project = new_project(); before = deepcopy(project)
    values = get_profile(project); values[path] = value
    with pytest.raises(ValueError):
        set_profile(project, values)
    assert project == before


@pytest.mark.parametrize('label,path,allow_zero', FIELDS)
def test_zero_policy_matches_screening_inputs(label, path, allow_zero):
    project = new_project(); values = get_profile(project); values[path] = 0.
    if allow_zero:
        assert get_profile(set_profile(project, values))[path] == 0.
    else:
        with pytest.raises(ValueError, match='greater than zero'):
            set_profile(project, values)


@pytest.mark.parametrize('fault', ['missing', 'extra', 'configuration'])
def test_incomplete_or_misdirected_edits_rejected(fault):
    project = new_project(); values = get_profile(project)
    if fault == 'missing': values.pop('mission.hold_duration_s')
    if fault == 'extra': values['aircraft.design_mass_kg'] = 99
    with pytest.raises(ValueError):
        set_profile(project, values, 'absent' if fault == 'configuration' else 'baseline')
