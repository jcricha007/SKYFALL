"""Run an offline response study or compare two completed studies."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from skyfall.flight_case import BuiltCase
from skyfall.studies import run, compare, correlate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode",required=True)
    study = modes.add_parser("run")
    study.add_argument("case",type=Path)
    study.add_argument("sha256",help="expected full SHA-256 of the reviewed case.json")
    study.add_argument("--samples",type=int,default=4)
    study.add_argument("--seed",type=int,default=1)
    study.add_argument("--speed",type=float,help="nominal fixed-wing speed in m/s")
    delta = modes.add_parser("compare")
    delta.add_argument("first",type=Path)
    delta.add_argument("second",type=Path)
    errors = modes.add_parser("correlate")
    errors.add_argument("folder",type=Path)
    errors.add_argument("maneuver")
    errors.add_argument("csv",type=Path)
    for command in (study,delta,errors):
        command.add_argument("output",type=Path)
    args = parser.parse_args()
    if args.mode=="run":
        report = run(BuiltCase(args.case,args.sha256),args.output,
                     samples=args.samples,seed=args.seed,speed=args.speed)
        print(report["state"],report["complete"],"of",len(report["planned"]),args.output)
        return 0 if report["state"]=="complete" else 2
    result = (compare(args.first,args.second) if args.mode=="compare"
              else correlate(args.folder,args.maneuver,args.csv))
    with args.output.open("x",encoding="utf8") as stream:
        json.dump(result,stream,allow_nan=False,indent=2)
    return 0


if __name__=="__main__":
    sys.exit(main())
