import json
from queue import Queue
from types import SimpleNamespace
import threading

from redpoint import performance_scorecard_ui as ui


def test_ui_defers_work_and_exports_on_worker(monkeypatch, tmp_path):
    run = tmp_path / 'run'; run.mkdir()
    targets = tmp_path / 'targets.json'
    targets.write_text(json.dumps([dict(metric='elapsed_s', unit='s', expected=5,
        tolerance=1, source='Synthetic', condition='Whole recording')]))
    output = tmp_path / 'score.json'
    work = []
    owner = SimpleNamespace(task_active=False, stop=threading.Event(), events=Queue(), task=work.append)
    monkeypatch.setattr(ui.filedialog, 'askdirectory', lambda **k: str(run))
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **k: str(targets))
    monkeypatch.setattr(ui.filedialog, 'asksaveasfilename', lambda **k: str(output))
    ui.open_scorecard(owner)
    assert len(work) == 1 and not output.exists()
    assert 'inconclusive' in work[0]()
    assert output.exists() and owner.events.get()[0] == 'log'


def test_busy_ui_never_opens_dialog(monkeypatch):
    notices = []
    monkeypatch.setattr(ui.messagebox, 'showinfo', lambda *a: notices.append(a))
    ui.open_scorecard(SimpleNamespace(task_active=True))
    assert notices


def test_run_review_callback_calls_scorecard(monkeypatch):
    from redpoint.desktop import Workbench
    calls = []
    monkeypatch.setattr(ui, 'open_scorecard', calls.append)
    owner = object()
    Workbench.score_saved_run(owner)
    assert calls == [owner]


def test_cancelled_worker_does_not_export(monkeypatch, tmp_path):
    run = tmp_path / 'run'; run.mkdir()
    targets = tmp_path / 'targets.json'; targets.write_text(json.dumps([dict(metric='elapsed_s',
        unit='s', expected=5, tolerance=1, source='Synthetic', condition='Recording')]))
    output = tmp_path / 'score.json'
    work = []
    owner = SimpleNamespace(task_active=False, stop=threading.Event(), events=Queue(), task=work.append)
    monkeypatch.setattr(ui.filedialog, 'askdirectory', lambda **k: str(run))
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **k: str(targets))
    monkeypatch.setattr(ui.filedialog, 'asksaveasfilename', lambda **k: str(output))
    ui.open_scorecard(owner)
    owner.stop.set()
    assert 'cancelled' in work[0]()
    assert not output.exists()


def test_missing_target_is_reported_without_worker(monkeypatch, tmp_path):
    errors = []; work = []
    owner = SimpleNamespace(task_active=False, task=work.append)
    monkeypatch.setattr(ui.filedialog, 'askdirectory', lambda **k: str(tmp_path / 'run'))
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **k: str(tmp_path / 'missing.json'))
    monkeypatch.setattr(ui.filedialog, 'asksaveasfilename', lambda **k: str(tmp_path / 'report.json'))
    monkeypatch.setattr(ui.messagebox, 'showerror', lambda *a: errors.append(a))
    ui.open_scorecard(owner)
    assert errors and not work


def test_existing_report_is_never_replaced(monkeypatch, tmp_path):
    targets = tmp_path / 'targets.json'; targets.write_text(json.dumps([dict(metric='elapsed_s',
        unit='s', expected=5, tolerance=1, source='Synthetic', condition='Recording')]))
    output = tmp_path / 'score.json'; output.write_text('earlier evidence')
    errors = []; work = []
    owner = SimpleNamespace(task_active=False, task=work.append)
    monkeypatch.setattr(ui.filedialog, 'askdirectory', lambda **k: str(tmp_path / 'run'))
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **k: str(targets))
    monkeypatch.setattr(ui.filedialog, 'asksaveasfilename', lambda **k: str(output))
    monkeypatch.setattr(ui.messagebox, 'showerror', lambda *a: errors.append(a))
    ui.open_scorecard(owner)
    assert errors and not work and output.read_text() == 'earlier evidence'
