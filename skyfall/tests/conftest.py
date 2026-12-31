"""Retire destroyed Tk/Python cycles on the test's UI thread between cases."""
import gc
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import pytest


def _configure_helix():
    selected = os.getenv("SKYFALL_HELIX_ROOT") or os.getenv("REDPOINT_HELIX_ROOT")
    if not selected:
        return
    source = Path(selected) / "software/prism/src"
    if not source.is_absolute() or not (source / "prism/integrated/model.py").is_file():
        raise pytest.UsageError("SKYFALL_HELIX_ROOT must point at a HELIX source checkout.")
    sys.path.insert(0, str(source.resolve()))


_configure_helix()


@pytest.fixture(autouse=True)
def collect_retired_ui_cycles_on_main_thread():
    # Application references disappear after each test returns. Tk destroy()
    # alone cannot retire those Python cycles before the next interpreter starts.
    # Do not alter production GC policy or catch/skip Tk initialization errors.
    assert threading.current_thread() is threading.main_thread()
    gc.collect()
    yield
    assert threading.current_thread() is threading.main_thread()
    gc.collect()


@pytest.fixture
def compile_cpp(tmp_path):
    """Build a single header probe in the test directory, including under VS DevShell."""
    from skyfall.scenario import PACKAGE

    def build(source, *, syntax_only=False):
        compiler = shutil.which("g++") or shutil.which("clang++")
        msvc = shutil.which("cl.exe") if sys.platform == "win32" else None
        exe = tmp_path / (source.stem + (".exe" if sys.platform == "win32" else ""))
        headers = str(PACKAGE / "resources")
        if compiler:
            args = [compiler, "-std=c++17", "-Werror", "-I", headers, str(source)]
            args.extend(["-Wmismatched-tags", "-fsyntax-only"] if syntax_only else
                        ["-Wall", "-Wextra", "-o", str(exe)])
        elif msvc:
            args = [msvc, "/nologo", "/std:c++17", "/EHsc", "/W4", "/WX",
                    "/I" + headers, str(source)]
            args.extend(["/we4099", "/Zs"] if syntax_only else ["/Fe:" + str(exe)])
        elif syntax_only:
            return None  # The declaration text is checked even without a compiler.
        else:
            pytest.skip("C++17 compiler unavailable. On Windows run in a Visual Studio developer shell.")
        subprocess.run(args, cwd=tmp_path, check=True)
        return exe

    return build
