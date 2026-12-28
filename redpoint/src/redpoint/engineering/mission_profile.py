"""REDPOINT authoring of the inherited flight/mission screening inputs.

Values stay in the existing project sections and configuration overrides so
the study adapters and dependency receipts read one source of truth. A frozen
HELIX handoff is only the initial snapshot, never a writable backing file.
"""
from copy import deepcopy
import math

from .aircraft.configurations import resolve_configuration, update_configuration
from .integrated.model import validate_project
from .lineage import refresh


# label, canonical path, whether zero is meaningful for this screening input
FIELDS = (
    ('Design altitude [m MSL]', 'flight_condition.altitude_m', True),
    ('Design Mach', 'flight_condition.mach', False),
    ('Launch speed [m/s]', 'flight_condition.launch_speed_m_s', False),
    ('Maximum stall speed [m/s]', 'flight_condition.maximum_stall_speed_m_s', False),
    ('Target acceleration [m/s²]', 'mission.target_acceleration_m_s2', False),
    ('Supersonic dwell [s]', 'mission.dwell_time_s', True),
    ('Target hold [s]', 'mission.hold_duration_s', True),
    ('Usable fuel gate [kg]', 'mission.usable_fuel_kg', False),
)
PATHS = frozenset(path for _, path, _ in FIELDS)


def get_profile(project, configuration='baseline'):
    """Read a copy, including inherited values and legacy configuration overrides."""
    effective = resolve_configuration(project, configuration)
    try:
        return {path: deepcopy(effective[section][key])
                for path in PATHS for section, key in [path.split('.')]}
    except (KeyError, TypeError) as exc:
        raise ValueError('Mission profile is incomplete: ' + str(exc)) from exc


def profile_basis(project, configuration='baseline'):
    """Include identity and inheritance when detecting a stale editor."""
    item = next((item for item in project['design_configurations']['items']
                 if item['name'] == configuration), None)
    if item is None:
        raise ValueError('Mission configuration no longer exists')
    return (project['engineering']['project_id'], item['id'], get_profile(project, configuration),
            {key: deepcopy(value) for key, value in item['overrides'].items() if key in PATHS})


def set_profile(project, values, configuration='baseline'):
    """Validate all eight controls before updating the REDPOINT working copy.

Unchanged inherited values remain inherited. Existing explicit overrides stay
explicit, including overrides equal to the baseline. Results are retained with
their dependency freshness; they are never silently recomputed or deleted.
"""
    if not isinstance(values, dict) or set(values) != PATHS:
        raise ValueError('Supply exactly the eight mission profile fields')
    checked = {}
    for label, path, allow_zero in FIELDS:
        value = values[path]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(label + ' must be a finite number')
        if value < 0 or (value == 0 and not allow_zero):
            raise ValueError(label + (' must be nonnegative' if allow_zero else ' must be greater than zero'))
        checked[path] = float(value)
    current = get_profile(project, configuration)
    updated = deepcopy(project)
    if configuration == 'baseline':
        for path, value in checked.items():
            section, key = path.split('.')
            updated[section][key] = value
    else:
        item = next(item for item in updated['design_configurations']['items'] if item['name'] == configuration)
        overrides = deepcopy(item['overrides'])
        for path, value in checked.items():
            if value != current[path] or path in overrides:
                overrides[path] = value
        updated = update_configuration(updated, configuration, overrides)
    validate_project(updated)
    return refresh(updated)
