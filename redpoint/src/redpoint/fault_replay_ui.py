"""Passive Run review action; choose a saved recording and show its evidence."""

import json
from tkinter import filedialog, messagebox

from .fault_replay import review_fault_recording


def open_fault_review(workbench):
    if workbench.task_active:
        messagebox.showinfo("Fault evidence", "Wait for the active task to finish.")
        return
    parent = getattr(workbench, "root", None)
    path = filedialog.askdirectory(title="Choose a stopped REDPOINT simulator run",
                                   parent=parent, mustexist=True)
    if not path:
        return
    # A native chooser processes events. Do not replace a task that started
    # while the dialog was open, and make the refusal visible.
    if workbench.task_active:
        messagebox.showinfo("Fault evidence", "Wait for the active task to finish.",
                            parent=parent)
        return

    def work():
        try:
            result = review_fault_recording(path, stop_event=workbench.stop)
        except InterruptedError:
            return "Fault evidence review cancelled."
        if workbench.stop.is_set():
            return "Fault evidence review cancelled."
        workbench.events.put(("log", json.dumps(result, indent=2, allow_nan=False)))
        return "Retained fault records agree. This is not a controller or flight qualification."

    workbench.task(work)
