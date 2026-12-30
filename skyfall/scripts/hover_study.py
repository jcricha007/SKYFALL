"""Run the offline helicopter hover audit on a built case or DRAGONFLY handoff."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from skyfall import flight_case as fc, heli_balance
from skyfall.visual_identity import sha256


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("aircraft", type=Path, help="case.json, DRAGONFLY handoff or rotary model")
    parser.add_argument("output", type=Path, help="New directory")
    parser.add_argument("--mass", type=Path, help="Completed worksheet for the source handoff")
    parser.add_argument("--main-rpm", type=float)
    parser.add_argument("--tail-rpm", type=float)
    parser.add_argument("--trials", action="store_true", help="Compare input and virtual hover recovery")
    parser.add_argument("--limit-deg", type=float, help="Assumed maximum tilt in trials (default 8)")
    args = parser.parse_args()
    if args.limit_deg is not None and not args.trials:
        parser.error("--limit-deg requires --trials")
    with TemporaryDirectory() as temp:
        if args.aircraft.name == "case.json":
            if args.mass:
                parser.error("Add mass inputs before building a case or supply the original handoff.")
            case = fc.BuiltCase(args.aircraft.parent, sha256(args.aircraft))
        else:
            draft = fc.load_cad(args.aircraft, fc.ROTARY)
            if args.mass:
                draft = draft.with_input(args.mass)
            case = fc.build(draft, Path(temp)/"case", fc.rotary.RELEASE, 10)
        engine = heli_balance
        options = dict(main_rpm=args.main_rpm, tail_rpm=args.tail_rpm)
        if args.trials:
            from skyfall import heli_response
            engine = heli_response
            if args.limit_deg is not None:
                options["limit_deg"] = args.limit_deg
        result = engine.run(case, args.output, **options)
        print(engine.headline(result))
        print(args.output/"summary.md")
        if result["blocked"]:
            return 2
        return 3 if any(r["state"] in ("failed", "blocked") for r in result.get("trials", [])) else 0


if __name__ == "__main__":
    sys.exit(main())
