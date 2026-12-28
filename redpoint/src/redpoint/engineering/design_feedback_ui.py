"""Concrete before/after feedback review shared by captured assessment panels."""
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .design_feedback import preview_feedback, apply_feedback, format_feedback


def open_feedback_review(panel):
    if panel.busy() or panel.directory is None or not panel.can_write():
        return
    existing = getattr(panel, '_feedback_dialog', None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        return existing
    try:
        details = panel.read_run(panel.directory)
        directory = panel.directory
        cases = details['report'].get('cases', [])
    except Exception as exc:
        panel._error(exc)
        return
    dialog = tk.Toplevel(panel)
    panel._feedback_dialog = dialog
    dialog.title('Review design mass change')
    dialog.transient(panel.winfo_toplevel())
    dialog.geometry('780x560')
    body = ttk.Frame(dialog, padding=12)
    body.pack(fill='both', expand=True)
    choices = {f"{x['name']} [{x['id']}]": x['id'] for x in cases}
    selected = tk.StringVar(dialog, value=next(iter(choices), ''))
    if choices:
        ttk.Label(body, text='Captured loading case:').pack(anchor='w')
        picker = ttk.Combobox(body, textvariable=selected, values=list(choices), state='readonly', width=80)
        picker.pack(fill='x')
    text = ScrolledText(body, wrap='word', height=16)
    text.pack(fill='both', expand=True, pady=8)
    reviewed = tk.BooleanVar(dialog, value=False)
    proposal = None
    status = tk.StringVar(dialog, value='Apply changes the draft project. Save Project to keep the edit and its review receipt.')
    ttk.Label(body, textvariable=status, wraplength=730).pack(anchor='w')
    ttk.Checkbutton(body, text='I reviewed the change and every affected configuration.', variable=reviewed).pack(anchor='w', pady=7)

    def display():
        text.configure(state='normal')
        text.delete('1.0', 'end')
        text.insert('1.0', format_feedback(proposal))
        text.configure(state='disabled')

    def regenerate(event=None):
        nonlocal proposal
        reviewed.set(False)
        proposal = None
        try:
            proposal = preview_feedback(panel.get_project(), directory, case_id=choices.get(selected.get()))
            display()
            status.set('Review the refreshed proposal before applying it to the draft project.')
        except Exception as exc:
            status.set(str(exc))

    def apply():
        if not reviewed.get() or proposal is None or not panel.can_write() or panel.busy():
            return
        try:
            updated = apply_feedback(panel.get_project(), proposal, confirmed=True)
            panel.set_project(updated, status='Reviewed design mass applied to draft; save project to keep the receipt')
            dialog.destroy()
        except Exception as exc:
            reviewed.set(False)
            status.set(str(exc))

    row = ttk.Frame(body)
    row.pack(fill='x')
    apply_button = ttk.Button(row, text='Apply reviewed design mass', command=apply, state='disabled')
    apply_button.pack(side='left', padx=3)
    ttk.Button(row, text='Refresh proposal', command=regenerate).pack(side='left', padx=3)
    ttk.Button(row, text='Cancel', command=dialog.destroy).pack(side='left', padx=3)
    reviewed.trace_add('write', lambda *_: apply_button.configure(state='normal' if reviewed.get() and proposal is not None else 'disabled'))
    if choices:
        picker.bind('<<ComboboxSelected>>', regenerate)
    regenerate()
    # Expose the widgets for focused Tk acceptance without depending on text positions.
    dialog.feedback_reviewed = reviewed
    dialog.feedback_apply = apply_button
    dialog.feedback_cases = selected
    dialog.feedback_refresh = regenerate
    dialog.feedback_status = status
    return dialog
