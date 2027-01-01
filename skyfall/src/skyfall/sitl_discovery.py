"""Bounded, read-only discovery of installed native ArduPlane SITL builds.

Inspect binary metadata without executing candidates or updating checkouts.
The scenario's native launcher cannot use WSL binaries on Windows.
"""
from dataclasses import dataclass
import os
from pathlib import Path
import platform
import re
import struct
import sys
import time

_SUFFIX = rb"\s+V?(\d+)\.(\d+)\.(\d+)(?:[-.]?(dev|beta|rc)(\d*)?)?"
VERSION = re.compile(rb"ArduPlane" + _SUFFIX, re.I)
HELI_VERSION = re.compile(rb"Ardu(?:Copter|Heli)" + _SUFFIX, re.I)
SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", "site-packages",
        "content", "intermediate", "saved", "deriveddatacache", "logs", ".runs", "runs"}
MAX_BINARY_BYTES = 128 * 1024 * 1024
CYGWIN_LIBRARIES = ("cygwin1.dll", "cyggcc_s-seh-1.dll", "cygstdc++-6.dll",
                    "cygintl-8.dll", "cygiconv-2.dll", "cygatomic-1.dll")


def _cygwin_references(path):
    """Read known DLL name strings without loading or executing a Windows image."""
    if path.stat().st_size > MAX_BINARY_BYTES:
        raise ValueError("Executable exceeded inspection limit")
    with path.open("rb") as stream:
        if stream.read(2) != b"MZ":
            return set()
        references = set()
        tail = b""
        for _ in range(MAX_BINARY_BYTES // 65536):
            data = stream.read(65536)
            if not data:
                break
            block = tail + data.lower()
            references.update(name for name in CYGWIN_LIBRARIES if name.encode() + b"\0" in block)
            tail = block[-32:]
        return references


def runtime_dependencies(path):
    """Return referenced and missing Cygwin DLLs, including indirect imports."""
    path = Path(path)
    present = {name for name in CYGWIN_LIBRARIES if (path.parent / name).is_file()}
    needed = set()
    pending = [path]
    while pending:
        new = _cygwin_references(pending.pop()) - needed
        needed.update(new)
        pending.extend(path.parent / name for name in new & present)
    return needed, sorted(needed - present)


def missing_runtime_files(path):
    return runtime_dependencies(path)[1]


@dataclass(frozen=True)
class Candidate:
    path: str
    version: str
    version_key: tuple
    modified_ns: int
    cygwin: bool = False


@dataclass(frozen=True)
class Discovery:
    candidates: tuple
    incomplete: bool = False
    rejected: int = 0

    @property
    def selected(self):
        return self.candidates[0] if self.candidates else None


def search_roots(current="", *, environ=None, home=None, cwd=None):
    env = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    cwd = Path.cwd() if cwd is None else Path(cwd)
    roots = [Path(current).expanduser()] if current else []
    for name in ("SKYFALL_SITL", "ARDUPILOT_HOME", "ARDUPILOT_ROOT", "SITL_EXECUTABLE"):
        if env.get(name):
            roots.append(Path(env[name]).expanduser())
    if profile := env.get("SKYFALL_RUNTIME_ROOT"):
        # The VALINOR working directory is a project exchange directory.
        # Never crawl it, its parents or relative PATH entries for executables.
        runtime = Path(profile) / ".runtime"
        roots += [runtime / "native-windows/sitl", runtime]
        for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if env.get(key):
                roots.append(Path(env[key]) / "Mission Planner/sitl")
        return list(dict.fromkeys(p for p in roots if p.is_absolute()
                                  and not str(p).startswith(("\\\\", "//"))))
    # PATH is checked directly, never crawled recursively.
    for value in env.get("PATH", "").split(os.pathsep):
        if value:
            roots.extend(Path(value) / name for name in ("ArduPlane.exe", "arduplane"))
    bases = [cwd, cwd.parent, Path(__file__).resolve().parents[2],
             Path(__file__).resolve().parents[3], home]
    for base in (home / "Desktop", home / "Documents", home / "Downloads",
                 Path(env.get("OneDrive", str(home / "OneDrive"))) / "Desktop",
                 Path(env.get("OneDrive", str(home / "OneDrive"))) / "Documents",
                 Path("C:/workspace") if os.name == "nt" else home / "workspace",
                 Path("C:/Tools") if os.name == "nt" else home / "src"):
        try:
            with os.scandir(base) as entries:
                for index, entry in enumerate(entries):
                    if index >= 1000:
                        break
                    if entry.is_dir(follow_symlinks=False) and any(
                            word in entry.name.casefold() for word in ("skyfall", "ardupilot", "sitl")):
                        bases.append(Path(entry.path))
        except OSError:
            pass
    for base in bases:
        if "ardupilot" in base.name.casefold() or base.name.casefold() == "sitl":
            roots.append(base)
        roots.extend(base / suffix for suffix in (
            "ardupilot", ".runtime/native-windows/sitl", "skyfall/.runtime/native-windows/sitl",
            "software/Simulation/sitl", "skyfall/.runtime", ".runtime"))
    for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if env.get(key):
            roots.append(Path(env[key]) / "Mission Planner/sitl")
    return list(dict.fromkeys(roots))


def inspect_candidate(path, *, target=None, machine=None, stop=None, vehicle="ArduPlane"):
    if vehicle not in ("ArduPlane", "ArduHeli"):
        raise ValueError("Expected ArduPlane or ArduHeli")
    # The helicopter build reports an ArduCopter firmware version. Only the
    # live MAVLink type can establish that the selected model is a helicopter.
    version_pattern = VERSION if vehicle == "ArduPlane" else HELI_VERSION
    target = sys.platform if target is None else target
    machine = platform.machine().casefold() if machine is None else machine.casefold()
    path = Path(path)
    before = path.stat()
    if before.st_size > MAX_BINARY_BYTES or before.st_size < 64 or not path.is_file():
        raise ValueError("Not a bounded executable file")
    with path.open("rb") as stream:
        header = stream.read(64)
        if target == "win32":
            if header[:2] != b"MZ":
                raise ValueError("Not a native Windows executable")
            offset = struct.unpack_from("<I", header, 60)[0]
            if not 64 <= offset <= before.st_size - 6:
                raise ValueError("Invalid PE header")
            stream.seek(offset)
            pe = stream.read(6)
            cpu = struct.unpack_from("<H", pe, 4)[0]
            allowed = {0x8664, 0x14c} if machine in ("amd64", "x86_64") else {0xaa64, 0x8664, 0x14c} if machine in ("arm64", "aarch64") else {0x14c}
            if pe[:4] != b"PE\0\0" or cpu not in allowed:
                raise ValueError("Incompatible Windows executable")
        elif target.startswith("linux"):
            expected = {"x86_64": 62, "amd64": 62, "aarch64": 183, "arm64": 183}.get(machine)
            if header[:4] != b"\x7fELF" or header[5] != 1 or expected is None or struct.unpack_from("<H", header, 18)[0] != expected:
                raise ValueError("Incompatible Linux executable")
            if not os.access(path, os.X_OK):
                raise ValueError("File is not executable")
        else:
            raise ValueError("Automatic discovery currently supports Windows and Linux")
        stream.seek(0)
        tail, found, identified, count = b"", set(), False, 0
        wrong_firmware = False
        while chunk := stream.read(65536):
            count += len(chunk)
            if count > MAX_BINARY_BYTES:
                raise ValueError("Executable exceeded inspection limit")
            if stop is not None and stop.is_set():
                raise InterruptedError("Search cancelled")
            block = tail + chunk
            identified |= (b"ArduPlane" in block if vehicle == "ArduPlane"
                           else b"ArduCopter" in block or b"ArduHeli" in block)
            # Shared simulator strings include other airframe names.
            if not wrong_firmware:
                other = HELI_VERSION if vehicle == "ArduPlane" else VERSION
                wrong_firmware = other.search(block) is not None
            found.update(match.groups() for match in version_pattern.finditer(block))
            if len(found) > 64:
                raise ValueError("Ambiguous executable version metadata")
            tail = block[-128:]
    if not identified or (not found and wrong_firmware):
        raise ValueError(f"No {vehicle} identity in binary")
    cygwin = False
    if target == "win32":
        required, missing = runtime_dependencies(path)
        if missing:
            raise ValueError("Missing adjacent " + ", ".join(missing))
        cygwin = "cygwin1.dll" in required
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Executable changed during search")
    def key(parts):
        major, minor, patch, stage, number = parts
        return (int(major), int(minor), int(patch),
                {b"dev": 0, b"beta": 1, b"rc": 2, None: 3}[stage.lower() if stage else None], int(number or 0))
    best = max(found, key=key) if found else None
    version = (".".join(p.decode() for p in best[:3]) +
               ("-" + best[3].decode() + (best[4] or b"").decode() if best[3] else "")) if best else "unknown"
    return Candidate(str(path.resolve()), version, key(best) if best else (), after.st_mtime_ns, cygwin)


def discover(current="", *, roots=None, stop=None, target=None, machine=None,
             max_entries=20000, max_seconds=12):
    roots = search_roots(current) if roots is None else roots
    started = time.monotonic()
    stack = [(Path(root), 0) for root in reversed(roots)]
    seen, candidates, rejected, entries, incomplete = set(), [], 0, 0, False
    while stack:
        if (stop is not None and stop.is_set()):
            raise InterruptedError("Search cancelled")
        if entries >= max_entries or time.monotonic() - started > max_seconds:
            incomplete = True
            break
        path, depth = stack.pop()
        entries += 1
        try:
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                continue
            identity = os.path.normcase(str(path.absolute()))
            if identity in seen:
                continue
            seen.add(identity)
            if path.is_file() and path.name.casefold() in ("arduplane", "arduplane.exe"):
                try:
                    candidates.append(inspect_candidate(path, target=target, machine=machine, stop=stop))
                except ValueError:
                    rejected += 1
            elif path.is_dir() and depth < 6:
                with os.scandir(path) as children:
                    for child in children:
                        entries += 1
                        if entries >= max_entries:
                            incomplete = True
                            break
                        name = child.name.casefold()
                        if name not in SKIP and not name.startswith(("unreal-", "unrealprobeddc", "jsbsim-", "cesium-")):
                            stack.append((Path(child.path), depth + 1))
        except OSError:
            continue
    ordered = tuple(sorted(candidates, key=lambda item: (item.version_key, item.modified_ns, item.path), reverse=True))
    return Discovery(ordered, incomplete, rejected)
