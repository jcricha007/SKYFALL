"""Load a structural-frame visual. Input documents can supply data, never code."""
from __future__ import annotations

import hashlib
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np

from .producer_inputs import decode, read

TRIANGLE = np.dtype([("normal", "<f4", 3), ("points", "<f4", (3, 3)), ("attr", "<u2")])
MAX_BYTES = 84 + 50 * 1_000_000


def pin(raw):
    return hashlib.sha256(raw).hexdigest()


def validate_mesh(raw):
    count = int.from_bytes(raw[80:84], "little")
    if not 1 <= count <= 1_000_000 or len(raw) != 84 + count * 50:
        raise ValueError("Choose a binary STL in mm with 1–1,000,000 triangles.")
    data = np.frombuffer(raw, TRIANGLE, offset=84)
    points = data["points"]
    if (not np.isfinite(points).all() or not np.isfinite(data["normal"]).all()
            or np.abs(points).max() > 1e6 or np.count_nonzero(np.ptp(points, axis=(0, 1))) < 2):
        raise ValueError("Invalid, collapsed or out-of-range CAD coordinates.")
    return raw


def read_mesh(path):
    path = Path(path)
    if path.suffix.lower() == ".stl":
        return validate_mesh(read(path, MAX_BYTES))
    if path.suffix.lower() not in (".step", ".stp"):
        raise ValueError("Choose STEP or binary STL.")
    try:
        from OCP.STEPControl import STEPControl_Reader
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.StlAPI import StlAPI_Writer
    except ImportError as exc:
        raise ValueError("Install the SKYFALL cad extra for STEP, or load its binary STL.") from exc
    if not 0 < path.stat().st_size <= 224 << 20:
        raise ValueError("STEP must be between 1 byte and 224 MiB.")
    with TemporaryDirectory(prefix="skyfall-step-") as folder:
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.TransferRoots():
            raise ValueError("STEP contains no transferable solids.")
        shape = reader.OneShape()
        mesh = BRepMesh_IncrementalMesh(shape, .25, False, .35, True)
        target = Path(folder) / "aircraft.stl"
        writer = StlAPI_Writer()
        writer.ASCIIMode = False
        if not mesh.IsDone() or not writer.Write(shape, str(target)):
            raise ValueError("STEP tessellation failed.")
        return validate_mesh(read(target, MAX_BYTES))


def dragonfly_handoff(path):
    """Resolve just the data members of the handoff. Never extract or run its scripts."""
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            names = archive.namelist()
            candidates = [name for name in names if name == "model/df01.json"
                          or name.endswith("/model/df01.json")]
            if len(candidates) != 1:
                raise ValueError("Expected one DRAGONFLY model/df01.json in the ZIP.")
            prefix = candidates[0][:-len("model/df01.json")]

            def get(name, limit):
                name = prefix + name
                if names.count(name) != 1 or archive.getinfo(name).file_size > limit:
                    raise ValueError("Missing, ambiguous or oversized handoff member " + name)
                with archive.open(name) as stream:
                    data = stream.read(limit + 1)
                if len(data) > limit:
                    raise ValueError("Oversized DRAGONFLY handoff member.")
                return data

            return _handoff(get)
    if path.suffix.lower() == ".dfly":
        selected = pin(read(path, 64 << 20))
        for candidate in (path.with_suffix(".zip"), path.parent.parent / "model/df01.json"):
            if candidate.is_file() and (candidate.suffix == ".zip" or path.parent.name == "source"):
                model, mesh, digest = dragonfly_handoff(candidate)
                if selected != model["source_dfly_sha256"]:
                    raise ValueError("The selected DRAGONFLY revision differs from its companion handoff.")
                return model, mesh, digest
        raise ValueError("Select a DRAGONFLY flight handoff or export the assembly as STEP/STL.")
    root = path.parent.parent
    return _handoff(lambda name, limit: read(root / name, limit))


def _handoff(get):
    import csv
    from io import TextIOWrapper
    raw = get("model/df01.json", 4 << 20)
    doc = decode(raw)
    if doc.get("schema") != "df01-skyfall/1":
        raise ValueError("Unsupported DRAGONFLY flight handoff.")
    mesh = validate_mesh(get("model/DF-01.stl", MAX_BYTES))
    if doc.get("stl_sha256") != pin(mesh) or doc.get("triangles") != (len(mesh) - 84) // 50:
        raise ValueError("DRAGONFLY mesh revision mismatch.")
    if doc["source_dfly_sha256"] != pin(get("source/DF-01-SKYFALL.dfly", 64 << 20)):
        raise ValueError("DRAGONFLY project revision mismatch.")
    ledger = decode(get("source/mass-report.json", 8 << 20))
    if (ledger["complete"] is not True or ledger["assigned"] != ledger["count"]
            or not np.isclose(ledger["total_mass_g"]*.001, doc["mass_kg"], rtol=0, atol=1e-8)
            or not np.allclose(ledger["cg_mm"], doc["cg_mm"], rtol=0, atol=1e-7)):
        raise ValueError("DRAGONFLY mass ledger is incomplete or belongs to another revision.")
    slots = decode(get("source/rotor-datums.json", 1 << 20))["slots"]
    drives = decode(get("source/powertrain.json", 1 << 20))
    for key, name in (("main", "Swept-map.csv"), ("tail", "Tail-2B-map.csv")):
        rotor = doc["rotors"][key]
        if (slots[key]["shaft_origin_mm"] != rotor["shaft_mm"]
                or slots[key]["package"]["step_sha256"] != rotor["step_sha256"]):
            raise ValueError("KATANA shaft datum or STEP revision mismatch.")
        selected = [ch["selection"] for ch in drives["channels"] if ch["slot"] == key]
        if (drives["revision"] != doc["drives"]["revision"] or len(selected) != 1
                or any(selected[0].get(field) != value for field, value in doc["drives"][key].items())):
            raise ValueError("DRAGONFLY drive selection mismatch.")
        data = get("source/" + name, 8 << 20)
        if rotor["map_sha256"] != pin(data):
            raise ValueError("VORTEX " + key + " map revision mismatch.")
        rows = list(csv.DictReader(TextIOWrapper(BytesIO(data), encoding="utf-8-sig")))
        for cell in rotor["cells"]:
            matching = [row for row in rows if row["point"] == cell["point"]]
            if (len(matching) != 1 or matching[0]["status"] != "eligible"
                    or matching[0]["case_sha256"] != cell["case_file_sha256"]
                    or any(float(matching[0][field]) != cell[field]
                           for field in ("thrust_N", "rpm", "collective_deg", "torque_Nm"))):
                raise ValueError("VORTEX cell disagrees with the eligible source data.")
    return doc, mesh, pin(raw)


def producer_settings():
    """Read only the operator's runtime configuration, never an aircraft directory."""
    from .native import owned
    from .sitl_link import project_root
    root = project_root()
    path = root / ".runtime/cad.json"
    return decode(read(owned(root, path), 16384)) if path.is_file() else {}


def cad_python(settings):
    """The operator selects a local trusted producer, never the project file."""
    value = os.getenv("SKYFALL_CAD_PYTHON", settings.get("cad_python", sys.executable))
    if not Path(value).is_absolute() or value.startswith(("//", "\\\\")) or not Path(value).is_file():
        raise ValueError("SKYFALL_CAD_PYTHON must point to a local Python installation.")
    return value


def run_producer(args, cwd):
    settings = producer_settings()
    env = os.environ.copy()
    if "helix_root" in settings:
        env.setdefault("SKYFALL_HELIX_ROOT", settings["helix_root"])
    result = subprocess.run([cad_python(settings), "-I", "-B", *args], cwd=cwd, env=env, capture_output=True,
                            timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip().splitlines()
        raise ValueError("CAD export failed. " + (detail[-1][:220] if detail else "Check the configured CAD environment."))
    return result.stdout


def helix_cad(path):
    from .helix_exchange import load_design
    from .airframe_link import load_pair
    with TemporaryDirectory(prefix="skyfall-helix-") as tmp:
        folder = Path(tmp)/"export"
        run_producer(["-c", "import sys;sys.path.insert(0,sys.argv[1]);"
                      "from skyfall.helix_exchange import export_flight;"
                      "export_flight(sys.argv[2],sys.argv[3])",
                      str(Path(__file__).resolve().parents[1]), str(path.absolute()), str(folder)], tmp)
        design = load_design(folder/"design.json")
        return design, load_pair(folder/"aircraft.step", design["project"])


def dragonfly_cad(path):
    with TemporaryDirectory(prefix="skyfall-dragonfly-") as tmp:
        project = Path(tmp)/"source.dfly"
        raw = read(path, 64 << 20)
        project.write_bytes(raw)
        command = ["-m", "dragonfly", "--open-project", str(project)]
        step = Path(tmp)/"assembly.step"
        run_producer([*command, "--step", str(step)], tmp)
        ledger = decode(run_producer([*command, "--mass-json"], tmp))
        return read_mesh(step), ledger, pin(raw)
