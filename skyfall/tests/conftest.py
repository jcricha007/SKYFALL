"""Retire destroyed Tk/Python cycles on the test's UI thread between cases."""
import gc
import os
from pathlib import Path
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
