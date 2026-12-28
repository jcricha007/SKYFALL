"""SKYFALL flight documents for VALINOR. Only the official project library writes .valinor."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import aircraft_project as aircraft
from . import valinor_bundle as bundle
from .scenario_capsule import local


def _bridge():
    default = (Path(__file__).resolve().parents[2] / "integration/valinor/bin/Release"
               / "net10.0-windows/SkyfallBridge.exe")
    path = Path(os.getenv("SKYFALL_VALINOR_BRIDGE") or os.getenv("REDPOINT_VALINOR_BRIDGE") or str(default))
    if not path.is_absolute() or not local(path).is_file():
        raise ValueError("Build SkyfallBridge or set SKYFALL_VALINOR_BRIDGE to its trusted absolute path.")
    return path


def _exchange(action, **arguments):
    result = subprocess.run([str(_bridge()), "--exchange"], capture_output=True,
                            input=json.dumps(dict(action=action, **arguments)).encode(), timeout=180)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf8", "replace").strip()[:1000] or "VALINOR transfer failed.")
    return json.loads(result.stdout)


def transfer(action, *, source=None, output=None, aircraft_file=None, expected=None,
             document=None, revision=None, geometry=None):
    if action == "legacy":
        from .skyfall_copy import recover
        return recover(source, output, document=document)
    if action == "flight":
        from .helix_exchange import export_flight
        return export_flight(source, output)
    if action == "design":
        from .helix_exchange import import_design
        return import_design(source, output, geometry=geometry)
    if action == "pack":
        return bundle.pack_native(aircraft_file, output)
    if action == "unpack":
        return bundle.unpack(source, output)[1]
    if action == "preview":
        path = local(aircraft_file)
        if path.suffix.lower() in (bundle.EXTENSION, bundle.LEGACY_EXTENSION):
            with TemporaryDirectory() as temp:
                return bundle.unpack(path, Path(temp) / "check")[1]
        doc = aircraft.load(path)
        return bundle.summary(bundle.validate(doc), aircraft._file_hash(path), path.stat().st_size)
    request = dict(source=str(local(source)) if source else None,
                   expected=expected, id=document, revision=revision)
    if action == "list":
        return _exchange(action, **request)
    if action != "create" and not expected:
        raise ValueError("Inspect the project and supply its snapshot before transfer.")
    target = local(output)
    if target.exists():
        raise FileExistsError("Choose a new output path.")
    if action in ("extract", "helix") and not document:
        raise ValueError("Choose a document ID.")
    with TemporaryDirectory() as temp:
        path = Path(temp) / "transfer.redpoint"
        if action == "extract":
            pin = _exchange(action, output=str(path), **request)["sha256"]
            return bundle.unpack(path, target, expected=pin)[1]
        if action == "helix":
            from .helix_exchange import import_design
            path = path.with_suffix(".helix")
            pin = _exchange(action, output=str(path), **request)["sha256"]
            return import_design(path, target, expected=pin, geometry=geometry)
        if action not in ("create", "add", "revise"):
            raise ValueError("Unknown exchange action.")
        if revision or (action == "revise" and not document):
            raise ValueError("Select a current flight document for revision.")
        info = bundle.pack_native(aircraft_file, path)
        if action == "revise":
            previous = Path(temp) / "previous.redpoint"
            pin = _exchange("extract", output=str(previous), **request)["sha256"]
            old, _ = bundle.unpack(previous, Path(temp) / "check", expected=pin)
            if old["id"] != info["aircraft_id"]:
                raise ValueError("Use add for a different aircraft. Revise requires the original aircraft ID.")
        name = Path(aircraft_file).name
        for suffix in (".skyfall.json", ".redpoint.json", ".json"):
            if name.lower().endswith(suffix):
                name = name[:-len(suffix)]
                break
        name = (name or "Aircraft") + bundle.EXTENSION
        return _exchange(action, output=str(target), payload=str(path), hash=info["sha256"],
                         name=name, **request)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("preview", "pack", "unpack", "create", "list", "add", "revise", "extract",
                   "helix", "design", "flight", "legacy"):
        command = commands.add_parser(action)
        if action not in ("preview", "pack", "create"):
            command.add_argument("source", type=Path)
        if action in ("preview", "pack", "create", "add", "revise"):
            command.add_argument("aircraft_file", type=Path)
        if action not in ("preview", "list"):
            command.add_argument("output", type=Path)
        if action in ("list", "extract", "helix"):
            command.add_argument("--revision", help="Historical VALINOR revision ID")
        if action in ("design", "helix"):
            command.add_argument("--geometry", type=Path, help="Matching aircraft.step alongside its STL and visual manifest")
        if action in ("extract", "revise", "helix"):
            command.add_argument("--document", required=True)
        if action == "legacy":
            command.add_argument("--document", help="Flight setup ID in a legacy suite workspace")
        if action in ("add", "revise", "extract", "helix"):
            command.add_argument("--expected", required=True, help="Snapshot SHA-256 from list")
    args = parser.parse_args(argv)
    try:
        result = transfer(**vars(args))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
