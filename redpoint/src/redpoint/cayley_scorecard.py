"""Run source-faithful Cayley headless probes and retain every reported miss.

The upstream validation and systems scripts can exit zero with failed rows.
Trim is a diagnostic, not a pass/fail suite. No deterministic-repeatability claim
is made: upstream physics includes unseeded random effects.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess

SOURCE_REVISION = '2d52a5b76208c19d9dcd18ac1a3f954e859f6948'
MANIFEST_SHA256 = '76c4d567913904c2341da6e4e3f2689867497b8b062ab88a6585b9978b09d329'
VENDOR = Path(__file__).parent / '_vendor' / 'cayley'
SUITES = {'validation': ['test/validate.mjs', 'all', '--json'],
          'systems': ['test/systems.mjs'], 'navigation': ['test/nav.mjs'],
          'trim': ['test/trim.mjs']}


def parse_validation(stdout):
    payload = json.loads(stdout)
    if not isinstance(payload, dict) or not payload:
        raise ValueError('Validation returned no aircraft')
    passed = total = 0
    for aircraft in payload.values():
        if not isinstance(aircraft, dict) or not isinstance(aircraft.get('rows'), list) or not aircraft['rows']:
            raise ValueError('Validation aircraft has no rows')
        for row in aircraft['rows']:
            if not isinstance(row, dict) or not {'name', 'got', 'want', 'tol', 'unit', 'ok'} <= row.keys():
                raise ValueError('Malformed validation row')
            if (type(row['ok']) is not bool or
                any(type(row[k]) not in (int, float) or not math.isfinite(row[k]) for k in ('got', 'want', 'tol')) or row['tol'] < 0):
                raise ValueError('Invalid validation values')
            calculated = abs(row['got'] - row['want']) <= row['tol']
            if row['ok'] != calculated:
                raise ValueError('Upstream status disagrees with measured tolerance')
            total += 1
            passed += int(row['ok'])
    return {'status': 'passed' if passed == total else 'failed', 'passed': passed,
            'total': total, 'missed': total - passed, 'aircraft': payload}


def parse_totals(stdout):
    totals = re.findall(r'^\s*(\d+)/(\d+)(?: as expected)?\s*$', stdout, re.MULTILINE)
    if len(totals) != 1:
        raise ValueError('Missing or ambiguous upstream suite totals')
    passed, total = map(int, totals[0])
    rows = [line for line in stdout.splitlines() if re.match(r'^\s*(?:ok|MISS)\s+', line)]
    misses = [line.strip() for line in rows if line.lstrip().startswith('MISS ')]
    if not 0 <= passed <= total or not total or len(rows) != total or len(misses) != total - passed:
        raise ValueError('Upstream totals disagree with individual rows')
    return {'status': 'passed' if passed == total else 'failed', 'passed': passed,
            'total': total, 'missed': total - passed, 'misses': misses, 'rows': rows}


def _hashes(root):
    # Runtime source plus source metadata; exclude git metadata and generated output.
    files = [p for prefix in ('js', 'test') for p in (root / prefix).rglob('*') if p.is_file()]
    files += [root / name for name in ('package.json', 'LICENSE') if (root / name).is_file()]
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}


def verify_source(source):
    """Bind the executable source to the reviewed manifest, not a directory label."""
    source = Path(source).resolve()
    raw = (source / 'SNAPSHOT.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError('Cayley snapshot manifest differs from the reviewed pinned manifest')
    manifest = json.loads(raw)
    if manifest.get('commit') != SOURCE_REVISION:
        raise ValueError('Cayley snapshot revision mismatch')
    names = set()
    for entry in manifest['files']:
        name = entry['path']
        path = source / name
        if name in names or path.is_symlink() or not path.resolve().is_relative_to(source):
            raise ValueError('Unsafe or duplicate Cayley snapshot path')
        names.add(name)
        data = path.read_bytes()
        if len(data) != entry['size'] or hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError(f'Cayley source checksum mismatch: {name}')
    actual = {p.relative_to(source).as_posix() for p in source.rglob('*') if p.is_file()}
    if actual != names | {'SNAPSHOT.json'}:
        raise ValueError('Cayley snapshot has missing or unlisted files')
    return {'commit': SOURCE_REVISION, 'manifest_sha256': MANIFEST_SHA256, 'files_verified': len(names)}


def run_suites(source=VENDOR, *, node='node', timeout=300):
    source = Path(source).resolve()
    before = {}
    report = {'schema_version': 1, 'kind': 'redpoint-cayley-headless-scorecard',
              'created_utc': datetime.now(timezone.utc).isoformat(), 'source': str(source),
              'expected_source_revision': SOURCE_REVISION, 'input_sha256': before,
              'status': 'inconclusive', 'suites': {}, 'aircraft_accuracy': 'unvalidated',
              'limitations': ['Manifest and source hashes establish reviewed snapshot identity, not physical accuracy.',
                  'Upstream unseeded random effects mean results are not promised deterministic.',
                  'Trim output is diagnostic only, with no pass/fail assertions.',
                  'These are upstream model probes, not REDPOINT JSBSim, SITL, Windows or Unreal acceptance.',
                  'Published handbook comparisons are retained individually and do not establish physical validation.']}
    try:
        report['verified_source'] = verify_source(source)
        before = _hashes(source)
        report['input_sha256'] = before
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report['error'] = str(exc)
        return report
    try:
        version = subprocess.run([node, '--version'], capture_output=True, text=True, timeout=10, check=False)
        if version.returncode != 0:
            report['error'] = f'Node version check exited with status {version.returncode}'
            return report
        label = version.stdout.strip()
        if not label or len(label) > 128 or not label.isprintable():
            report['error'] = 'Node version check did not provide a usable version label'
            return report
        report['node_version'] = label
    except (OSError, subprocess.TimeoutExpired) as exc:
        report['error'] = str(exc)
        return report
    for name, arguments in SUITES.items():
        command = [node, *arguments]
        result = {'command': command, 'status': 'inconclusive'}
        report['suites'][name] = result
        try:
            proc = subprocess.run(command, cwd=source, capture_output=True, text=True,
                                  encoding='utf-8', errors='replace', timeout=timeout, check=False)
            result.update(returncode=proc.returncode, stdout=proc.stdout, stderr=proc.stderr)
            if name == 'trim':
                result['status'] = 'diagnostic' if proc.returncode == 0 and proc.stdout.strip() else 'failed'
            else:
                result.update(parse_validation(proc.stdout) if name == 'validation' else parse_totals(proc.stdout))
                if proc.returncode != 0:
                    result['status'] = 'failed'
        except subprocess.TimeoutExpired as exc:
            def decoded(value):
                return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else value or ''
            result.update(error=f'Timed out after {timeout} seconds', stdout=decoded(exc.stdout), stderr=decoded(exc.stderr))
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            result['error'] = str(exc)
    try:
        verify_source(source)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report['error'] = str(exc)
        return report
    if before != _hashes(source):
        report['error'] = 'Source changed during execution'
        return report
    statuses = [s['status'] for s in report['suites'].values()]
    report['status'] = ('inconclusive' if 'inconclusive' in statuses else
                        'failed' if 'failed' in statuses else 'passed')
    return report


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New JSON report; never overwrite existing evidence')
    parser.add_argument('--source', type=Path, default=VENDOR)
    parser.add_argument('--node', default='node')
    parser.add_argument('--timeout', type=float, default=300)
    args = parser.parse_args(argv)
    if args.output.resolve().is_relative_to(args.source.resolve()):
        parser.error('Output must be outside the Cayley source snapshot')
    if args.timeout <= 0 or not math.isfinite(args.timeout):
        parser.error('Timeout must be finite and positive')
    if args.output.exists():
        parser.error('Output already exists')
    report = run_suites(args.source, node=args.node, timeout=args.timeout)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write('\n')
    print(f"{report['status']}: {args.output}")
    return {'passed': 0, 'failed': 1, 'inconclusive': 2}[report['status']]


if __name__ == '__main__':
    raise SystemExit(main())
