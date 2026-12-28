"""Source-labelled tolerance scorecards over existing REDPOINT evidence.

No dynamics are run here. A scorecard is not an aircraft or engine validation.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

from .assessment import assess_run, save_assessment

UNITS = {'elapsed_s': 's', 'max_sample_gap_s': 's', 'duplicate_timestamps': 'count',
         'max_altitude_m': 'm', 'max_airspeed_mps': 'm/s', 'final_land_distance_m': 'm',
         'final_land_altitude_error_m': 'm'}


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def validate_targets(targets):
    """Each target explicitly declares metric, unit, reference and test condition."""
    if not isinstance(targets, list) or not targets:
        raise ValueError('At least one explicit scorecard target is required')
    ids = set()
    for target in targets:
        keys = {'metric', 'unit', 'expected', 'tolerance', 'source', 'condition'}
        if not isinstance(target, dict) or set(target) != keys:
            raise ValueError('Target requires metric, unit, expected, tolerance, source and condition')
        for key in ('metric', 'unit', 'source', 'condition'):
            if not isinstance(target[key], str) or not target[key].strip():
                raise ValueError(f'Target {key} must be a nonempty string')
        if target['metric'] in ids:
            raise ValueError('Duplicate target metric')
        ids.add(target['metric'])
        if not _finite(target['expected']) or not _finite(target['tolerance']) or target['tolerance'] < 0:
            raise ValueError('Expected value and nonnegative tolerance must be finite numbers')
    return deepcopy(targets)


def score_quantities(quantities, targets, *, eligible=True):
    """Compare scalar quantities only; never turn a missing metric into a pass."""
    rows = []
    for target in validate_targets(targets):
        quantity = quantities.get(target['metric'])
        value = quantity.get('value') if isinstance(quantity, dict) else None
        reason = None
        if not eligible:
            reason = 'evidence_inconclusive'
        elif not isinstance(quantity, dict) or not _finite(value):
            reason = 'missing_or_nonfinite_metric'
        elif quantity.get('unit') != target['unit']:
            reason = 'unit_mismatch'
        error = value - target['expected'] if reason is None else None
        if error is not None and not math.isfinite(error):
            error, reason = None, 'numeric_overflow'
        status = 'inconclusive' if reason else 'passed' if abs(error) <= target['tolerance'] else 'failed'
        rows.append({**target, 'measured': value if _finite(value) else None,
                     'error': error, 'status': status, 'reason': reason})
    return rows


def _report(rows, provenance):
    # Incomplete evidence never makes a complete scorecard, even with known misses.
    status = ('inconclusive' if any(r['status'] == 'inconclusive' for r in rows) else
              'failed' if any(r['status'] == 'failed' for r in rows) else 'passed')
    return {'schema_version': 1, 'kind': 'redpoint-performance-scorecard', 'status': status,
            'aircraft_accuracy': 'unvalidated', 'rows': rows, 'provenance': provenance,
            'limitations': [
                'Passing means only that selected metrics meet declared tolerances.',
                'Reference source and condition labels are user declarations, not independently verified.',
                'This does not validate the aircraft model, engine, autopilot, or rendering.',
                'Native peak airspeed is not cruise speed; final position is not touchdown performance.',
                'No automatic condition matching, interpolation, unit conversion or tolerance fitting occurs.']}


def score_native_run(run, targets, *, profile=None, stop_event=None):
    """Reuse the canonical saved-run assessment and its evidence consistency gate."""
    targets = validate_targets(targets)
    assessment = assess_run(run, profile=profile, stop_event=stop_event)
    quantities = {key: {'value': value, 'unit': UNITS[key]}
                  for key, value in assessment.get('metrics', {}).items() if key in UNITS}
    rows = score_quantities(quantities, targets, eligible=assessment['status'] != 'inconclusive')
    result = _report(rows, {'kind': 'native-run', 'input_sha256': assessment['input_sha256'],
                            'assessment_profile_sha256': assessment['profile_sha256'],
                            'model': 'sim/model_resolved.json',
                            'assessment_status': assessment['status']})
    result.update(run=assessment['run'], assessment=assessment)
    result['targets_sha256'] = hashlib.sha256(json.dumps(targets, sort_keys=True, allow_nan=False).encode()).hexdigest()
    return result


def score_performance_run(run, targets, *, case_id):
    """Reuse verified performance capture/readers, not a parallel performance solver.

    The existing comparison capture retains model, configuration, source hashes and
    conditions. Case/segment selection is explicit; aggregate quantities are not
    silently substituted for missing per-condition observations.
    """
    from .engineering.performance_comparison import capture_run, verify_capture, _rows, _source
    targets = validate_targets(targets)
    capture = capture_run(run)
    details = verify_capture(capture)
    cases = _rows(details['report'])
    case = cases.get(case_id)
    eligible = bool(case and case['status'] in ('margins_met', 'attention', 'completed')
                    and case.get('aerodynamic_status', 'available') == 'available'
                    and case.get('propulsion_status', 'available') == 'available')
    rows = score_quantities(case['quantities'] if case else {}, targets, eligible=eligible)
    result = _report(rows, {'kind': 'engineering-performance', 'source': _source(details, capture),
                            'case_id': case_id, 'case': deepcopy(case)})
    result.update(run=str(Path(run).resolve()), capture=capture)
    return result


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', type=Path)
    parser.add_argument('targets', type=Path, help='JSON list of explicit metric targets')
    parser.add_argument('output', type=Path, help='New JSON file outside source run')
    parser.add_argument('--performance-case', help='Existing engineering case/segment ID instead of native recording')
    args = parser.parse_args(argv)
    targets = json.loads(args.targets.read_text(encoding='utf-8'))
    result = (score_performance_run(args.run, targets, case_id=args.performance_case)
              if args.performance_case else score_native_run(args.run, targets))
    save_assessment(result, args.output)
    print(f"{result['status']}: {args.output}")
    return {'passed': 0, 'failed': 1, 'inconclusive': 2}[result['status']]


if __name__ == '__main__':
    raise SystemExit(main())
