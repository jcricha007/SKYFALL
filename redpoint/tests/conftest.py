"""Retire destroyed Tk/Python cycles on the test's UI thread between cases."""
import gc
import os
from pathlib import Path
import sys
import threading
import pytest


def _configure_helix():
    repo = Path(__file__).resolve().parents[2]
    selected = os.environ.get("REDPOINT_HELIX_ROOT")
    roots = [Path(selected)] if selected else [repo, repo.parent / "Helix"]
    for root in roots:
        source = root / "software/prism/src"
        if (source / "prism/integrated/model.py").is_file():
            sys.path.insert(0, str(source.resolve()))
            return
    if selected:
        raise pytest.UsageError("REDPOINT_HELIX_ROOT must point at a HELIX source checkout.")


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
