import threading

from redpoint import sitl_discovery
from test_desktop import workbench, pump_until


def test_locate_autofills_marks_dirty_and_preserves_new_edits(workbench, monkeypatch, tmp_path):
    app = workbench
    form = app.configuration
    selected = sitl_discovery.Candidate(str(tmp_path / "ArduPlane.exe"), "4.7.2", (4, 7, 2, 3, 0), 1)
    result = sitl_discovery.Discovery((selected,))
    entered, release = threading.Event(), threading.Event()
    release.set()
    def find(*args, **kwargs):
        assert threading.current_thread() is not threading.main_thread()
        entered.set()
        assert release.wait(5)
        return result
    monkeypatch.setattr(sitl_discovery, "discover", find)
    try:
        form.locate_sitl_button.invoke()
        pump_until(app, lambda: form._sitl_search is None)
        assert form.vars["sitl"].get() == selected.path
        assert app.scenario()["sitl_executable"] == selected.path
        assert "4.7.2" in form.sitl_status.get()
        assert form.dirty

        # An active operation blocks discovery.
        entered.clear()
        monkeypatch.setattr(form, "is_busy", lambda: True)
        form.locate_sitl_button.invoke()
        assert not entered.is_set()
        monkeypatch.setattr(form, "is_busy", lambda: False)

        # Never overwrite a path edited while the background scan was running.
        release.clear(); entered.clear()
        form.locate_sitl_button.invoke()
        pump_until(app, entered.is_set)
        form.vars["sitl"].set("my manually selected build.exe")
        release.set()
        pump_until(app, lambda: form._sitl_search is None)
        assert form.vars["sitl"].get() == "my manually selected build.exe"
        assert "preserved" in form.sitl_status.get()

        result = sitl_discovery.Discovery(())
        form.locate_sitl_button.invoke()
        pump_until(app, lambda: form._sitl_search is None)
        assert form.vars["sitl"].get() == "my manually selected build.exe"
        assert "No compatible" in form.sitl_status.get()

        # Reloading a scenario invalidates an in-flight result, even if its
        # path text happens to be unchanged.
        result = sitl_discovery.Discovery((selected,))
        release.clear(); entered.clear()
        form.locate_sitl_button.invoke()
        pump_until(app, entered.is_set)
        form.set(app.scenario())
        release.set()
        pump_until(app, lambda: form._sitl_search is None)
        assert form.vars["sitl"].get() == "my manually selected build.exe"

        finished = threading.Event()
        entered.clear()
        def wait_for_close(*args, stop, **kwargs):
            entered.set()
            assert stop.wait(5)
            finished.set()
            return result
        monkeypatch.setattr(sitl_discovery, "discover", wait_for_close)
        form.locate_sitl_button.invoke()
        pump_until(app, entered.is_set)
        form.destroy()
        pump_until(app, finished.is_set)
    finally:
        release.set()
