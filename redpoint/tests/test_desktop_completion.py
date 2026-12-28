"""Completion errors must not stop the desktop's recurring event pump."""
import threading
from pathlib import Path

import pytest

from redpoint import desktop
from test_desktop import workbench, pump_until


@pytest.mark.parametrize('failure', ['unreadable', 'invalid-utf8'])
def test_report_preview_failure_preserves_event_pump(workbench, tmp_path, monkeypatch, failure):
    app = workbench
    report = tmp_path / 'report.json'
    report.write_bytes(b'\xff' if failure == 'invalid-utf8' else b'{}')
    original = Path.read_text
    if failure == 'unreadable':
        def read(path, *args, **kwargs):
            if path == report:
                raise PermissionError('report temporarily unavailable')
            return original(path, *args, **kwargs)
        monkeypatch.setattr(Path, 'read_text', read)
    app.task(lambda: 'Operation complete', run_dir=tmp_path)
    app.thread.join(timeout=2)
    assert not app.thread.is_alive()
    app.root.after_cancel(app.tick_after)
    app.tick_after = None
    app.tick()
    assert app.status.get() == 'COMPLETE'
    assert 'Could not display saved report' in app.log.get('1.0', 'end')
    assert app.tick_after is not None
    app.task(lambda: 'Next operation complete')
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == 'COMPLETE'
    assert 'Next operation complete' in app.log.get('1.0', 'end')


def test_review_last_cancellation_is_stopped(workbench, tmp_path, monkeypatch):
    app = workbench
    started = threading.Event()
    def inspect(path, stop_event):
        assert path == tmp_path
        started.set()
        assert stop_event.wait(3)
        return {'consistent': False, 'issues': [{'code': 'cancelled'}]}
    monkeypatch.setattr(desktop, 'inspect_run', inspect)
    app.last_run = tmp_path
    app.review_last()
    assert started.wait(2)
    app.request_stop()
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == 'STOPPED'
    assert 'saved evidence was not fully checked' in app.log.get('1.0', 'end')


def test_report_preview_uses_utf8(workbench, tmp_path):
    report = tmp_path / 'report.json'
    report.write_text('{"name": "Flight \u2014 \u0394"}', encoding='utf-8')
    workbench.task(lambda: 'Completed', run_dir=tmp_path)
    pump_until(workbench, lambda: not workbench.task_active)
    assert 'Flight \u2014 \u0394' in workbench.log.get('1.0', 'end')


def test_review_last_retains_real_inspection_failure(workbench, tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, 'inspect_run', lambda *a, **k: {
        'consistent': False, 'issues': [{'code': 'model_hash_mismatch'}]})
    workbench.last_run = tmp_path
    workbench.review_last()
    pump_until(workbench, lambda: not workbench.task_active)
    assert workbench.status.get() == 'FAILED'
    assert 'model_hash_mismatch' in workbench.log.get('1.0', 'end')


def test_log_burst_yields_before_ordered_completion(workbench):
    app = workbench
    app.root.after_cancel(app.tick_after)
    for index in range(180):
        app.events.put(("log", f"burst-{index:03d}"))
    app.events.put(("done", "burst-finished"))
    app.tick()
    assert app.events.qsize() >= 117
    pump_until(app, lambda: app.events.empty())
    lines = [line for line in app.log.get("1.0", "end").splitlines() if line.startswith("burst-")]
    assert lines == [f"burst-{index:03d}" for index in range(180)] + ["burst-finished"]
    assert app.footer.get() == "burst-finished"
