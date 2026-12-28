"""Stage Windows x64 SITL files for a separate, operator-initiated connection test."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from urllib.request import urlopen

from skyfall.sitl_discovery import inspect_candidate, missing_runtime_files

STABLE = "https://firmware.ardupilot.org/Tools/MissionPlanner/sitl/Stable/"
FILES = ("ArduPlane.elf", "cygwin1.dll", "cyggcc_s-seh-1.dll", "cygstdc++-6.dll",
         "cygiconv-2.dll", "cygintl-8.dll")
LIMIT = 64 * 1024 * 1024


def download(name):
    url = STABLE + name
    response = urlopen(url, timeout=45)
    if response.geturl() != url:
        response.close()
        raise ValueError(f"Unexpected download location for {name}")
    return response


def check_header(data, name):
    if len(data) > LIMIT or len(data) < 64 or data[:2] != b"MZ":
        raise ValueError(f"Invalid size or Windows image for {name}")
    offset, = struct.unpack_from("<I", data, 60)
    if (offset < 64 or offset + 26 > len(data)
            or data[offset:offset + 6] != b"PE\0\0\x64\x86"
            or data[offset + 24:offset + 26] != b"\x0b\x02"):
        raise ValueError(f"Expected a Windows x64 image for {name}")


def stage(folder, read):
    if folder.exists() or folder.is_symlink():
        raise FileExistsError(f"Choose a new folder. Preserving {folder}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    hashes = {}
    with tempfile.TemporaryDirectory(dir=folder.parent) as scratch:
        pending = Path(scratch) / "sitl"
        pending.mkdir()
        for name in FILES:
            with closing(read(name)) as source:
                expected = getattr(source, "length", None)
                data = source.read(LIMIT + 1)
                if expected is not None and len(data) != expected:
                    raise ValueError(f"Incomplete download of {name}")
            check_header(data, name)
            target = pending / ("ArduPlane.exe" if name == "ArduPlane.elf" else name)
            target.write_bytes(data)
            hashes[target.name] = hashlib.sha256(data).hexdigest()
        candidate = inspect_candidate(pending / "ArduPlane.exe", target="win32", machine="AMD64")
        for name in hashes:
            if missing := missing_runtime_files(pending / name):
                raise ValueError(f"{name} requires {', '.join(missing)}")
        receipt = dict(version=candidate.version, sha256=hashes)
        (pending / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
        pending.rename(folder)
    return folder / "ArduPlane.exe"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--download", action="store_true", help="Fetch the Windows bundle from " + STABLE)
    mode.add_argument("--source", type=Path, help="Local copy of the same stable release files")
    parser.add_argument("--output", type=Path, required=True, help="New local directory")
    args = parser.parse_args()
    read = download if args.download else lambda name: (args.source / name).open("rb")
    print(stage(args.output.absolute(), read))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"ArduPlane staging failed. {error}")
