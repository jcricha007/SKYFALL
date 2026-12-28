# Numerical regression cases migrated from PRISM at 0db8e38.
"""Independent source-area balances, bounded lookup and frozen-table lifecycle."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import pytest
from redpoint.engineering.aero_tables import evaluate_drag_table, drag_table_template
from redpoint.engineering.aircraft import add_configuration, update_configuration, remove_configuration
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import compare_request
from redpoint.engineering.integrated.model import new_project, save_project, load_project, validate_project
from redpoint.engineering.mass_cases import set_budget
from legacy_fixtures import example_budget
from redpoint.engineering.performance_cases import validate_aero_definition, get_aero_definition, set_aero_definition, make_performance_request, assess_performance, read_performance_run, performance_csv, format_performance, PerformanceCasesAdapter
from redpoint.engineering.phase5_cli import parse_json
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture
def table():
    return {'schema_version': 1, 'name': 'Synthetic wind-axis table', 'source': 'Synthetic test data', 'applicability': 'Arithmetic only; no physical validity claim', 'model': 'tabulated_total_drag', 'force_basis': 'whole_aircraft_wind_axes', 'reference_area_basis': 'declared_fixed_area', 'reference_area_m2': 4.0, 'mach_values': [0.5, 1.5], 'lift_coefficient_values': [0.0, 0.6], 'total_drag_coefficients': [[0.02, 0.04], [0.06, 0.1]], 'drag_multiplier': 1.2, 'maximum_dynamic_pressure_pa': 150000.0}

def test_independent_midpoint_converts_both_cl_and_cd_and_preserves_forces(table):
    result = evaluate_drag_table(table, 1.0, 0.6, 2.0, lift_ok=True)
    q = result['quantities']
    assert result['status'] == 'available'
    assert q['source_required_lift_coefficient']['value'] == pytest.approx(0.3)
    assert q['source_total_drag_coefficient']['value'] == pytest.approx(0.055)
    assert q['total_drag_coefficient']['value'] == pytest.approx(0.11)
    assert 1000 * 2 * q['total_drag_coefficient']['value'] == pytest.approx(1000 * 4 * 0.055)
    assert 0.6 / q['total_drag_coefficient']['value'] == pytest.approx(0.3 / 0.055)
    assert result['interpolation'] == {'mach_indices': [0, 1], 'lift_coefficient_indices': [0, 1], 'mach_fraction': 0.5, 'lift_coefficient_fraction': 0.5, 'source_to_generated_area_ratio': 2.0}

@pytest.mark.parametrize('mach,cl,expected', [(0.5, 0.0, 0.02), (0.5, 0.6, 0.04), (1.5, 0.0, 0.06), (1.5, 0.6, 0.1), (1.0, 0.0, 0.04), (1.0, 0.6, 0.07), (0.5, 0.3, 0.03), (1.5, 0.3, 0.08)])
def test_nodes_edges_and_interiors_are_inclusive_without_extrapolation(table, mach, cl, expected):
    result = evaluate_drag_table(table, mach, cl, 4.0, lift_ok=True)
    assert result['status'] == 'available'
    assert result['quantities']['source_total_drag_coefficient']['value'] == pytest.approx(expected)

@pytest.mark.parametrize('mach,cl,lift_ok,expected', [(0.5 - 1e-10, 0.3, True, 'outside_declared_mach_range'), (1.5 + 1e-10, 0.3, True, 'outside_declared_mach_range'), (1.0, 0.6 + 1e-10, True, 'outside_declared_lift_range'), (1.0, 0.3, False, 'lift_limit_exceeded')])
def test_uncovered_or_lift_limited_table_has_no_drag(table, mach, cl, lift_ok, expected):
    result = evaluate_drag_table(table, mach, cl, 4.0, lift_ok=lift_ok)
    assert result['status'] == expected and result['interpolation'] is None
    assert 'total_drag_coefficient' not in result['quantities']

def test_source_lower_cl_bound_and_source_area_are_used_before_coverage(table):
    table['lift_coefficient_values'] = [0.2, 0.6]
    assert evaluate_drag_table(table, 1.0, 0.3, 2.0, lift_ok=True)['status'] == 'outside_declared_lift_range'

@pytest.mark.parametrize('key,value', [('schema_version', True), ('model', 'cfd_auto'), ('source', ''), ('applicability', ' '), ('applicability', 'a' * 2001), ('force_basis', 'body_axis'), ('force_basis', 'section_2d'), ('reference_area_basis', 'frontal_guess'), ('reference_area_m2', 0), ('reference_area_m2', True), ('reference_area_m2', float('inf')), ('reference_area_m2', 10 ** 1000), ('drag_multiplier', 0.99), ('drag_multiplier', True), ('maximum_dynamic_pressure_pa', 0), ('mach_values', [0.5]), ('mach_values', [0.5] * 65), ('mach_values', [0.5, 0.5]), ('mach_values', [1.5, 0.5]), ('mach_values', [-0.1, 1.0]), ('mach_values', [True, 1.0]), ('mach_values', [0.5, float('nan')]), ('lift_coefficient_values', [0.0]), ('lift_coefficient_values', [-0.1, 0.6]), ('lift_coefficient_values', [0.0, float('inf')]), ('lift_coefficient_values', '0,1'), ('total_drag_coefficients', [[0.1, 0.2]]), ('total_drag_coefficients', [[0.1], [0.2]]), ('total_drag_coefficients', [[0.1, None], [0.1, 0.2]]), ('total_drag_coefficients', [[0.0, 0.2], [0.1, 0.2]]), ('total_drag_coefficients', [[-0.1, 0.2], [0.1, 0.2]]), ('total_drag_coefficients', [[True, 0.2], [0.1, 0.2]]), ('total_drag_coefficients', [[float('nan'), 0.2], [0.1, 0.2]])])
def test_rejects_ambiguous_nonfinite_incomplete_and_unbounded_tables(table, key, value):
    table[key] = value
    with pytest.raises(ValueError):
        validate_aero_definition(table)

def test_incomplete_template_and_extra_fields_cannot_be_applied(table):
    with pytest.raises(ValueError):
        validate_aero_definition(drag_table_template())
    table['extra_wave_drag'] = 0.1
    with pytest.raises(ValueError):
        validate_aero_definition(table)
    with pytest.raises(ValueError, match='Duplicate'):
        parse_json('{"model":1,"model":2}')
    with pytest.raises(ValueError, match='2 MiB'):
        parse_json(' ' * 2097153)

@pytest.mark.parametrize('source_area,generated_area', [(1e+308, 1e-308), (1e-308, 1e+308)])
def test_unrepresentable_area_conversion_is_rejected(table, source_area, generated_area):
    table['reference_area_m2'] = source_area
    with pytest.raises(ValueError):
        evaluate_drag_table(table, 1.0, 0.3, generated_area, lift_ok=True)
