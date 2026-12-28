"""Desktop resources must be reclaimed on the Tk/main thread between UI tests."""
import gc

import pytest


@pytest.fixture(autouse=True)
def collect_desktop_resources(request, monkeypatch):
    desktop = request.node.path.name.endswith('_ui.py') or request.node.path.name == 'test_application_shell.py'
    was_enabled = gc.isenabled()
    if desktop:
        gc.collect()
        # Tk objects in cycles must never be finalized by a background job.
        # Collect explicitly on this thread after the test drops its locals.
        gc.disable()
    yield
    if desktop:
        # Test replacements can keep closed panels/images reachable after root.destroy.
        # Drop those references before collecting, while still on the main thread.
        monkeypatch.undo()
        gc.collect()
        if was_enabled: gc.enable()
