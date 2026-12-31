"""Check the active local runtime. Use --run to execute the stock EDF SITL campaign."""
import argparse
from pathlib import Path
import sys
import uuid


def print_viewer_details(result):
    for name, check in result['viewer_lifecycle']['sessions'].items():
        if check['status'] != 'passed':
            print(f"{name} shutdown {check.get('shutdown') or 'unconfirmed'}, {check['error']}")
    for name, report in result['viewer_timing']['measurements'].items():
        if 'error' in report:
            print(f"{name} timing unavailable, {report['error']}")
            continue
        if not report['active_frames']:
            print(f"{name} has no active frames")
            continue
        stale = report['pose_age_diagnostics']
        gap = report.get('pose_delivery', {}).get('max_pose_send_gap_s')
        delivery = f", longest send gap {gap * 1000:.1f} ms" if isinstance(gap, (float, int)) else ""
        print(f"{name} timing {report['status']}, p95 tick {report['frame_ms']['p95']:.2f} ms, "
              f"peak pose age {report['pose_age_s']['max'] * 1000:.1f} ms{delivery}")
        if stale['over_budget_frames']:
            print(f"  Over budget on {stale['before_final_pose']} frames before the last pose "
                  f"and {stale['at_final_pose']} at the last pose. "
                  f"Worst at {stale['worst_at_rendered_s']:.3f} simulated seconds.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true',
                        help='Start Unreal and local ArduPlane SITL for Stop, two simulated missions and replay')
    parser.add_argument("--evidence", type=Path, help="Fresh output within this checkout's .runs folder.")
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
        if args.evidence is not None:
            output = args.evidence.resolve()
            if not output.is_relative_to(root/'.runs') or output.exists() or output == root/'.runs':
                raise ValueError("Choose a fresh acceptance directory under .runs.")
        print('Acceptance report:', output / 'acceptance.json', flush=True)
        result = run(scenario, root, output)
    except (KeyError, IndexError, TypeError, OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    for key in ('status', 'integration_status', 'mission_status', 'viewer_lifecycle', 'viewer_timing'):
        entry = result[key]
        print(key, entry['status'] if isinstance(entry, dict) else entry)
    print_viewer_details(result)
    return 0 if result['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
