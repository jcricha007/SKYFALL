"""Local development bootstrap. Place beside the staged redpoint source directory."""
import os
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
source = here / "redpoint/src"
if not (source / "redpoint/valinor_live.py").is_file():
    raise SystemExit("Use the staged REDPOINT directory.")
sys.path.insert(0, str(source))
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
os.environ["PYTHONPATH"] = str(source)

if sys.argv[1:] == ["--workbench"]:
    from redpoint.valinor_live import run
    run()
elif sys.argv[1:] == ["--standalone"]:
    os.environ["REDPOINT_VALINOR_BRIDGE"] = str(here / "SkyfallBridge.exe")
    os.chdir(Path.home())
    from redpoint.desktop import main
    main()
elif sys.argv[1:] == ["--probe"]:
    import tkinter
    import matplotlib
    import numpy
    import yaml
    import jsbsim
    import psutil
    import pymavlink
    from redpoint import __version__, desktop, valinor_bundle
    from redpoint.snapshot import verify_snapshot
    from redpoint.cayley_lab import verify_snapshot as verify_cayley
    from redpoint.model import resolve
    from redpoint.scenario import default_scenario
    verify_snapshot()
    verify_cayley()
    resolve(default_scenario())
    print(valinor_bundle.OWNER, __version__)
else:
    raise SystemExit("Expected --probe, --standalone or --workbench.")
