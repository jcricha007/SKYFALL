"""Import only REDPOINT setup bytes from legacy portable SKYFALL workspace snapshots."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from . import aircraft_project as aircraft
from .producer_inputs import decode
from .scenario_capsule import local
from .valinor_bundle import NATIVE, validate


def _checked(archive):
    infos = archive.infolist()
    files = {entry.filename: entry for entry in infos}
    if (len(files) != len(infos) or len(files) > 129 or "manifest.json" not in files or
            files["manifest.json"].file_size > 65536 or
            any(i.compress_type != ZIP_STORED or i.file_size != i.compress_size or
                i.file_size > 512 << 20 or i.flag_bits & 1 for i in infos)):
        raise ValueError("Unsupported SKYFALL archive structure.")
    manifest = decode(archive.read("manifest.json"))
    if (not isinstance(manifest, dict) or manifest.get("format") != "skyfall-project" or
            type(manifest.get("version")) is not int or manifest["version"] != 1 or
            not isinstance(manifest.get("entries"), dict) or len(manifest["entries"]) > 128):
        raise ValueError("Expected a SKYFALL v1 package.")
    entries = {}
    for key, info in manifest["entries"].items():
        if (not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,95}", key) or not isinstance(info, dict)
                or not isinstance(info.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", info["sha256"])
                or type(info.get("size")) is not int):
            raise ValueError("Invalid SKYFALL inventory.")
        name = "payload/" + info["sha256"]
        if name not in files or files[name].file_size != info["size"]:
            raise ValueError("Invalid SKYFALL payload size.")
        entries[key] = name
    if set(files) != {"manifest.json", *entries.values()}:
        raise ValueError("Unexpected SKYFALL members.")
    for name in set(entries.values()):
        with archive.open(name) as stream:
            h = sha256()
            for block in iter(lambda: stream.read(1 << 20), b""):
                h.update(block)
            if name != "payload/" + h.hexdigest():
                raise ValueError("SKYFALL payload changed.")
    return entries


def _sources(stream, outer=True):
    with ZipFile(stream) as archive:
        names = _checked(archive)

        def read(key, limit):
            if key not in names or archive.getinfo(names[key]).file_size > limit:
                raise ValueError("Missing or oversized SKYFALL setup.")
            return archive.read(names[key])

        if outer and "suite.index" in names:
            if "suite.host" not in names:
                raise ValueError("No embedded host workspace. Use the original .redpoint.json aircraft file.")
            return _sources(BytesIO(read("suite.host", 512 << 20)), False)
        index = decode(read("workspace.index", 4 << 20))
        manifest = decode(read("workspace.manifest", 4 << 20))
        if (not isinstance(index, dict) or not all(isinstance(k, str) for k in index.values())
                or len(index) != len(set(index.values()))
                or set(names) != {"workspace.index", "workspace.manifest", *index.values()}
                or not isinstance(manifest, dict) or manifest.get("schema_version") != 1
                or not isinstance(manifest.get("native_files"), list)):
            raise ValueError("Invalid SKYFALL workspace.")
        selected = {}
        for entry in manifest["native_files"]:
            if entry["tool"] != "REDPOINT":
                continue
            key = entry["id"]
            # Resolve only a manifest key. No host-supplied path is opened on disk.
            if (not isinstance(key, str) or not key or key in selected or
                    not entry["path"].lower().endswith(".redpoint.json")):
                raise ValueError("Ambiguous REDPOINT setup reference.")
            raw = read(index[entry["path"]], aircraft.MAX_BYTES)
            if "sha256:" + sha256(raw).hexdigest() != entry["revision"]:
                raise ValueError("REDPOINT setup revision differs from the host manifest.")
            doc = validate(aircraft._decode_json(raw))
            if doc["assets"] or doc["compiled_binding"] is not None:
                raise ValueError("Recover imported assets or compiled state from the native aircraft folder.")
            selected[key] = raw
        return selected


def sources(source):
    try:
        with local(source).open("rb") as stream:
            return _sources(stream)
    except (BadZipFile, KeyError, TypeError, AttributeError, RuntimeError, EOFError) as exc:
        raise ValueError("Invalid SKYFALL setup package.") from exc


def recover(source, destination, *, document=None):
    available = sources(source)
    if not available:
        raise ValueError("No embedded REDPOINT setups. Select a native aircraft instead.")
    if document is None and len(available) == 1:
        document = next(iter(available))
    if document not in available:
        raise ValueError("Select a REDPOINT setup by ID with --document. Available IDs are " +
                         ", ".join(available))
    target = local(destination)
    if target.exists():
        raise FileExistsError("Use a new aircraft folder.")
    with TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "recovered"
        stage.mkdir()
        (stage / NATIVE).write_bytes(available[document])
        aircraft.load(stage / NATIVE)
        stage.rename(target)
    return dict(document=document, aircraft=str(target / NATIVE), sha256=sha256(available[document]).hexdigest())
