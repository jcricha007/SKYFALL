import tkinter as tk
import pytest
from redpoint.cayley_headless_ui import HeadlessWindow


def test_busy_close_and_late_result(monkeypatch):
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip('Tk display unavailable')
    root.withdraw()
    try:
        window = HeadlessWindow(root)
        window.busy = True
        window.run()  # Repeated run ignored while busy.
        assert window.busy
        window.results.put((None, 'late worker result'))
        window.close()
        assert window.cancel.is_set()
        window.poll()  # Closed widgets never updated by late worker results.
    finally:
        root.destroy()


def test_parent_destroy_cancels_child():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip('Tk display unavailable')
    root.withdraw()
    window = HeadlessWindow(root)
    root.destroy()
    assert window.closed
    assert window.cancel.is_set()
    window.close()  # Idempotent after the parent has destroyed all widgets.


def test_desktop_controller_reuses_and_closes_source_window(monkeypatch):
    from redpoint.cayley_ui import CayleyController
    import redpoint.cayley_headless_ui as ui
    opened = []
    class Window:
        def __init__(self, parent):
            self.closed = False
            self.window = self
            self.focused = 0
            opened.append(self)
        def lift(self):
            self.focused += 1
        def focus_force(self):
            pass
        def close(self):
            self.closed = True
    monkeypatch.setattr(ui, 'HeadlessWindow', Window)
    controller = CayleyController(None)
    controller.open_headless()
    controller.open_headless()
    assert len(opened) == 1 and opened[0].focused == 1
    opened[0].close()
    controller.open_headless()
    assert len(opened) == 2
    controller.close()
    controller.close()
    assert all(w.closed for w in opened)
