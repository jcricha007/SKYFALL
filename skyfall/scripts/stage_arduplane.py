"""Stage Windows x64 SITL files for a separate, operator-initiated connection test."""
import argparse
from contextlib import closing
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from urllib.request import urlopen

from skyfall.sitl_discovery import inspect_candidate, missing_runtime_files

STABLE = "https://firmware.ardupilot.org/Tools/MissionPlanner/sitl/Stable/"
FILES = ("ArduPlane.elf", "cygwin1.dll", "cyggcc_s-seh-1.dll", "cygstdc++-6.dll",
         "cygiconv-2.dll", "cygintl-8.dll")
LIMIT = 64 * 1024 * 1024

# Offline fallback for the 2026-12-09 Mission Planner build. Archives are
# checked against Cygwin's SHA-512 manifests before reading a single member.
PLANE_SHA256 = "2ea72dd94cd6bb72d90c1f9f0ab594dc97c39b361d2b2b17461a6e4e710fae76"
PACKAGES = {
    "cygwin1.dll": ("cygwin-3.6.12-1-x86_64.tar.xz",
        "c2ceaed3f6fb6c52c30c3fc06fe0ace4b5d9c452dc0a20fd31ffbeb46fd3f98c"
        "dea82136ff2feb6d889cb56731336808925f93b85bd9315f5fd544848a2bc582"),
    "cygintl-8.dll": ("libintl8-1.0-1-x86_64.tar.xz",
        "dfd36f87ce3a9b38e0b0cd7a7fc1171100a8c6152d8738f52d6bca3c20a387d1"
        "71de50758e01e56d11464ddc8e37f92ed9e310d2d51926d697cc6671ec28b28f"),
    "cygiconv-2.dll": ("libiconv2-1.19-2-x86_64.tar.xz",
        "a1b23e24e0a495e7163923bcf40a4b933403e0826cfc0d9bde785bc92c909b8c"
        "4fb94b1e6b2c0242f4328a723855e72ff3baab9f557ef855b7fe7a7d901b0943"),
    "cyggcc_s-seh-1.dll": ("libgcc1-14.4.0-1-x86_64.tar.zst",
        "5ac8a56e5eee285efcd6dbd05a473e795e181021d7194b8a98dfe2fa201a71f0"
        "abe2908e0b4c81490eb5ef472efaeac8e56a61a5f289eee4ad6e90e52a844ff8"),
    "cygstdc++-6.dll": ("libstdc++6-14.4.0-1-x86_64.tar.zst",
        "3d86409193c952618eee7e2dea32bdeb97f22ee800e13cc46f98b5095d4d0b1b"
        "31ac4336dc5819abb2d553ad1c2151619e9f6f337dfe921ba80fda1323f6f4e3"),
}


def read_package(directory, name):
    filename, expected = PACKAGES[name]
    path = directory / filename
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT or hashlib.sha512(data).hexdigest() != expected:
        raise ValueError(f"Checksum mismatch for {filename}")
    # Pass the verified bytes to tar, never extract paths from the archive.
    tar = str(Path(os.environ["SystemRoot"]) / "System32/tar.exe") if os.name == "nt" else "tar"
    try:
        result = subprocess.run([tar, "-xOf", "-", "usr/bin/" + name], input=data,
                                capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Cannot read {filename}. Check tar support for XZ and Zstandard.") from exc
    return BytesIO(result.stdout)


def offline_bundle(directory):
    def read(name):
        if name != "ArduPlane.elf":
            return read_package(directory, name)
        with (directory / name).open("rb") as stream:
            data = stream.read(LIMIT + 1)
        if hashlib.sha256(data).hexdigest() != PLANE_SHA256:
            raise ValueError("This Cygwin package set requires the matching 2026-12-09 ArduPlane.elf")
        return BytesIO(data)
    return read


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
    mode.add_argument("--packages", type=Path, help="Directory with the pinned ArduPlane.elf and five Cygwin archives")
    parser.add_argument("--output", type=Path, required=True, help="New local directory")
    args = parser.parse_args()
    if args.packages:
        read = offline_bundle(args.packages)
    elif args.source:
        def read(name):
            return (args.source / name).open("rb")
    else:
        read = download
    print(stage(args.output.absolute(), read))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"ArduPlane staging failed. {error}")
