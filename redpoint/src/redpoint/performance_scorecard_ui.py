"""Run-review integration using the existing Workbench asynchronous task owner."""
import json
from pathlib import Path
from tkinter import filedialog, messagebox

from .assessment import save_assessment
from .performance_scorecard import score_native_run, validate_targets


def open_scorecard(workbench):
    """Button callback: choose stopped run, declared target JSON and new report.

    Workbench.task owns cancellation, exception display and control disabling.
    Tk calls stay on the UI thread; evidence evaluation/export runs in its worker.
    """
    if workbench.task_active:
        messagebox.showinfo('Performance scorecard', 'Wait for the active task to finish first.')
        return
    run = filedialog.askdirectory(title='Score a stopped native REDPOINT recording')
    if not run:
        return
    profile = filedialog.askopenfilename(title='Choose performance targets with source and condition labels',
                                        filetypes=[('Performance targets', '*.json')])
    if not profile:
        return
    output = filedialog.asksaveasfilename(title='Export new scorecard outside source run',
                                        defaultextension='.json', filetypes=[('Scorecard', '*.json')])
    if not output:
        return
    try:
        targets = validate_targets(json.loads(Path(profile).read_text(encoding='utf-8-sig')))
        if Path(output).resolve().is_relative_to(Path(run).resolve()):
            raise ValueError('Choose an output outside the saved recording')
        if Path(output).exists():
            raise ValueError('Choose a new output filename; scorecards never overwrite evidence')
    except (ValueError, OSError) as exc:
        messagebox.showerror('Performance scorecard', str(exc))
        return

    def work():
        result = score_native_run(run, targets, stop_event=workbench.stop)
        if workbench.stop.is_set():
            return 'Performance scorecard cancelled; no report exported.'
        save_assessment(result, output)
        workbench.events.put(('log', json.dumps(result, indent=2, allow_nan=False)))
        return (f"Performance scorecard {result['status']}. Saved to {output}. "
                'Only declared metrics were compared; aircraft accuracy remains unvalidated.')
    workbench.task(work)
