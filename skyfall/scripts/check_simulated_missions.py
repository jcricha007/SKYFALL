"""Check the active local runtime. Use --run to execute the stock EDF SITL campaign."""
import argparse
from pathlib import Path
import sys
import uuid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true',
                        help='Start Unreal and local ArduPlane SITL for Stop, two simulated missions and replay')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / 'src'))
    from skyfall.acceptance import capture_build
    from skyfall.native_acceptance import configured_demo, run

    try:
        scenario = configured_demo(root)
        print('EDF runtime verified. Mission Planner is disabled for this check.')
        if not args.run:
            print('Preflight only. No simulation started.')
            return 0
        if not capture_build(root)['exact_clean_source']:
            raise ValueError('Use a clean git checkout for simulated mission acceptance.')
        output = root / '.runs' / ('acceptance-' + uuid.uuid4().hex)
        print('Acceptance report:', output / 'acceptance.json', flush=True)
        result = run(scenario, root, output)
    except (KeyError, IndexError, TypeError, OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    for key in ('status', 'integration_status', 'mission_status', 'viewer_lifecycle', 'viewer_timing'):
        entry = result[key]
        print(key, entry['status'] if isinstance(entry, dict) else entry)
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
