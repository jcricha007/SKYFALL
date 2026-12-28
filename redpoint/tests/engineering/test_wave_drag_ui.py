import json
import time
import tkinter as tk
from tkinter import ttk

import pytest

from redpoint.engineering.integrated.model import new_project
from redpoint.engineering import wave_drag, wave_drag_ui


def test_workbench_runs_and_exports_captured_study(monkeypatch, tmp_path):
    if any(not wave_drag.worker_python(name).is_file() for name in wave_drag.BACKENDS):
        pytest.skip("Both external workers are required for the desktop acceptance check")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    try:
        window = wave_drag_ui.WaveDragWindow(root, new_project())
        window.run_button.invoke()
        deadline = time.monotonic() + 120
        while window.pending is not None and time.monotonic() < deadline:
            root.update()
            time.sleep(.02)
        assert window.report is not None, window.status.get()
        assert len(window.axes.lines) == 2
        destination = tmp_path / "result.json"
        monkeypatch.setattr(wave_drag_ui.filedialog, "asksaveasfilename", lambda **kw: str(destination))
        window.export_button.invoke()
        assert len(json.loads(destination.read_text())["curves"]) == 2
        window.factor.set("1.5")
        assert window.report is None
        assert not window.axes.lines
        assert window.export_button.instate(["disabled"])
        window.close()
    finally:
        root.destroy()
