"""Portable OpenVSP analysis preferences, independent of native binaries."""
from copy import deepcopy
import math

DEFAULTS = {
    'executable': '', 'gui_executable': '',
    'control_preset': 'project', 'control_angle_deg': 15.0,
    'analysis_set': 'exterior', 'alpha_deg': 0.0, 'beta_deg': 0.0,
}
PRESETS = ('project', 'neutral', 'flap', 'aileron', 'pitch')
ANALYSIS_SETS = ('exterior', 'lifting_surfaces')


def normalized_settings(value):
    if not isinstance(value, dict):
        raise ValueError('workflow.openvsp must be a mapping.')
    result = deepcopy(value)
    for key, default in DEFAULTS.items():
        result.setdefault(key, default)
    for key in ('executable', 'gui_executable'):
        if not isinstance(result[key], str):
            raise ValueError(f'workflow.openvsp.{key} must be a path string or blank.')
    for key, choices in (('control_preset', PRESETS), ('analysis_set', ANALYSIS_SETS)):
        if result[key] not in choices:
            raise ValueError(f'workflow.openvsp.{key} must be one of {choices}.')
    for key in ('control_angle_deg', 'alpha_deg', 'beta_deg'):
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 90:
            raise ValueError(f'workflow.openvsp.{key} must be finite and between -90 and 90 degrees.')
    return result

