"""Retire destroyed Tk/Python cycles on the test's UI thread between cases."""
import gc
import threading
import pytest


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
