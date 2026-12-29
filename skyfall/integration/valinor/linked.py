"""Local development bootstrap. Place beside the staged skyfall source directory."""
import os
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
source = here / "skyfall/src"
if not (source / "skyfall/valinor_live.py").is_file():
    raise SystemExit("Use the staged SKYFALL directory.")
sys.path.insert(0, str(source))
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
os.environ["PYTHONPATH"] = str(source)
# VALINOR's working directory is an exchange folder. Only a local operator
# setting or the trusted tool package may supply runtime commands.
if not os.environ.get("SKYFALL_RUNTIME_ROOT"):
    os.environ["SKYFALL_RUNTIME_ROOT"] = str(here / "skyfall")

if sys.argv[1:] == ["--workbench"]:
    from skyfall.valinor_live import run
    run()
elif sys.argv[1:] == ["--standalone"]:
    os.environ["SKYFALL_VALINOR_BRIDGE"] = str(here / "SkyfallBridge.exe")
    os.chdir(Path.home())
    from skyfall.desktop import main
    main()
elif sys.argv[1:] == ["--probe"]:
    import tkinter
    import matplotlib
    import numpy
    import yaml
    import jsbsim
    import psutil
    import pymavlink
    from skyfall import __version__, desktop, valinor_bundle
    from skyfall.snapshot import verify_snapshot
    from skyfall.cayley_lab import verify_snapshot as verify_cayley
    from skyfall.model import resolve
    from skyfall.scenario import default_scenario
    verify_snapshot()
    verify_cayley()
    resolve(default_scenario())
    print(valinor_bundle.OWNER, __version__)
else:
    raise SystemExit("Expected --probe, --standalone or --workbench.")
