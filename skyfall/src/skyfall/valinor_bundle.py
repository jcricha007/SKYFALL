"""One bounded VALINOR document containing a native aircraft and only its pinned assets."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryDirectory

from . import aircraft_project as aircraft
from .scenario_capsule import local

OWNER = "skyfall"
# Keep the v1 document identity and header readable by existing VALINOR clients.
FORMAT = "redpoint-aircraft/1"
EXTENSION = ".skyflight"
LEGACY_EXTENSION = ".redpoint"
MAGIC = b"REDPOINT\0\x01"
LIMIT = 512 << 20
ASSET_LIMIT = 256 << 20
NATIVE = "aircraft.skyfall.json"


def check_portable_commands(scenario):
    if any(scenario.get(k) for k in ("sitl_executable", "viewer_command", "mission_planner_command",
                                     "require_viewer", "viewer_status")):
        raise ValueError("Remove local SITL, viewer and planner commands from all scenarios before transfer.")


def validate(document):
    doc = aircraft.validate(document)
    # A transferred file never gets to select a local executable or its arguments.
    scenarios = doc["scenarios"].values() if doc["schema_version"] == 2 else [doc["scenario"]]
    for s in scenarios:
        check_portable_commands(s)
        bundle = s.get("engineering_inputs", {}).get("bundle")
        if bundle and bundle["configuration_id"] != aircraft.configuration_id(doc):
            raise ValueError("Review engineering inputs against the current design before transfer.")
    for asset in doc["assets"]:
        name = asset["path"]
        parts = PurePosixPath(name).parts
        if (not parts or PurePosixPath(name).as_posix() != name or
                parts[0].casefold() in {NATIVE, "aircraft.redpoint.json", ".redpoint.lock"} or
                any(any(c in '<>"|?*' or ord(c) < 32 for c in p) or
                    PureWindowsPath(p).is_reserved() for p in parts)):
            raise ValueError("Ambiguous or reserved aircraft asset name.")
    return doc


def summary(doc, sha, length):
    scenario = doc["scenario"]
    inputs = scenario.get("engineering_inputs", {}).get("bundle", {}).get("inputs", {})
    return dict(format=FORMAT, sha256=sha, bytes=length, name=doc["name"], aircraft_id=doc["id"],
                revision=doc["revision"],
                scenario=doc.get("active_scenario", "Default"), scenarios=len(aircraft.scenario_names(doc)),
                duration_s=scenario["duration_s"], speedup=scenario["speedup"],
                design=doc["design"]["sha256"], inputs=sorted(inputs), assets=len(doc["assets"]),
                compiled=doc["compiled_binding"] == aircraft.binding(doc), physical="not_assessed")


def _copy(source, target, count, whole):
    part = hashlib.sha256()
    while count:
        block = source.read(min(count, 1 << 20))
        if not block:
            raise ValueError("Truncated aircraft attachment.")
        count -= len(block)
        part.update(block)
        whole.update(block)
        target.write(block)
    return part.hexdigest()


def pack(document, folder, output, *, raw=None):
    """Keep the original JSON bytes on import. Publish only at a fresh path."""
    doc = validate(document)
    raw = raw if raw is not None else (json.dumps(doc, indent=2, allow_nan=False) + "\n").encode()
    if aircraft._decode_json(raw) != doc:
        raise ValueError("Project changed before packing.")
    root, dest = local(folder), local(output)
    aircraft.verify_assets(doc, root)
    h = hashlib.sha256()
    with dest.open("xb") as target:
        try:
            def put(data):
                h.update(data)
                target.write(data)
            put(MAGIC)
            put(len(raw).to_bytes(8, "big"))
            put(raw)
            for asset in doc["assets"]:
                path = local(root / asset["path"])
                size = path.stat().st_size
                if size > ASSET_LIMIT or target.tell() + size + 8 > LIMIT:
                    raise ValueError("Attachment or complete aircraft exceeds the transfer limit.")
                put(size.to_bytes(8, "big"))
                with path.open("rb") as source:
                    if _copy(source, target, size, h) != asset["sha256"] or source.read(1):
                        raise ValueError("Attachment changed while packing.")
            return summary(doc, h.hexdigest(), target.tell())
        except BaseException:
            target.close()
            dest.unlink(missing_ok=True)
            raise


def pack_native(source, output):
    path = local(source)
    raw = aircraft.read_raw(path)
    document = aircraft.load_captured(raw, path.parent)
    return pack(document, path.parent, output, raw=raw)


def unpack(source, destination, *, expected=None):
    """No archive paths are interpreted. Restore declared files into a fresh folder."""
    src, dest = local(source), local(destination)
    if not src.is_file() or src.stat().st_size > LIMIT or dest.exists():
        raise ValueError("Use a bounded aircraft file and a new destination directory.")
    with src.open("rb") as stream, TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "aircraft"
        stage.mkdir()
        h = hashlib.sha256()

        def take(n):
            value = stream.read(n)
            if len(value) != n:
                raise ValueError("Truncated aircraft document.")
            h.update(value)
            return value

        if take(len(MAGIC)) != MAGIC:
            raise ValueError("Expected a SKYFALL aircraft package, version 1.")
        length = int.from_bytes(take(8), "big")
        if length > aircraft.MAX_BYTES:
            raise ValueError("Aircraft project exceeds 8 MiB.")
        raw = take(length)
        doc = validate(aircraft._decode_json(raw))
        for asset in doc["assets"]:
            size = int.from_bytes(take(8), "big")
            if size > ASSET_LIMIT or stream.tell() + size > LIMIT:
                raise ValueError("Aircraft attachment exceeds size limit.")
            path = aircraft._asset_destination(stage, asset["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as target:
                if _copy(stream, target, size, h) != asset["sha256"]:
                    raise ValueError("Aircraft attachment does not match its pin.")
        if stream.read(1) or (expected is not None and h.hexdigest() != expected):
            raise ValueError("Aircraft payload changed or contains trailing bytes.")
        (stage / NATIVE).write_bytes(raw)
        aircraft.verify_assets(doc, stage)
        review = summary(doc, h.hexdigest(), stream.tell())
        stage.rename(dest)
        return doc, review
