from types import SimpleNamespace

import pytest

from skyfall.plotting import envelope
from skyfall.workspace_viewer import WorkspaceViewer
from test_desktop import workbench


def test_pixel_budget_includes_short_peaks_and_both_endpoints():
    rows = [(i, 100 if i==332 else -40 if i==333 else 1, 88 if i==335 else 0) for i in range(5000)]
    output = envelope(rows, 420, (1,2))
    assert len(output) <= 422
    assert list(output[:,0]) == sorted(set(output[:,0]))
    assert {0,332,333,335,4999}.issubset(output[:,0])
    assert len(rows) == 5000


def test_hidden_skips_and_visible_items_reused(workbench):
    app = workbench
    desk = app.flight_workspace(start_viewer=False)
    app.samples = [(i, i%7, i%9) for i in range(5000)]
    previous = len(app.stats.draws)
    app.draw(None)
    assert len(app.stats.draws) == previous
    desk.toggle_tools()
    app.draw(None)
    ids = app.chart.find_withtag("history-series")
    app.samples.pop()
    app.draw(None)
    assert len(ids) == 2 and ids == app.chart.find_withtag("history-series")
    desk.close()


def test_capacity_prevents_new_sender(tmp_path):
    v = WorkspaceViewer(None)
    v.directory = tmp_path
    v.running = True
    v.process = SimpleNamespace(poll=lambda:None)
    v.ack = v.generation
    (tmp_path/"viewer-frames.csv.capacity").touch()
    with pytest.raises(RuntimeError, match="capacity"):
        v.sender()


def test_cached_arrays_follow_rolling_history_and_changed_rows():
    from skyfall.plotting import NumericHistory
    history = NumericHistory()
    data = [(i, i**2) for i in range(20)]
    for rows in (data[:10], data[:15], data[5:18], data[6:], data[:3], [(0,9),(1,8)], [(0,9),(1,7)]):
        assert list(map(tuple,history.update(rows))) == rows


def test_background_review_ignores_changed_link(workbench, monkeypatch, tmp_path):
    from skyfall import flight_workspace as workspace
    desk = workbench.flight_workspace(start_viewer=False)
    current = desk.draft
    draft = workspace.Draft(workspace.FIXED, "Old revision")
    jobs = []
    revision = [1]
    monkeypatch.setattr(desk, "link_revision", lambda:revision[0])
    monkeypatch.setattr(workspace, "load_cad", lambda *args:draft)
    monkeypatch.setattr(desk, "submit", lambda msg, work, done:jobs.append((work,done)))
    desk.load(tmp_path/"aircraft.step")
    work,done = jobs.pop()
    result = work()
    revision[0] += 1
    done(result)
    assert desk.draft is current and "changed" in desk.notice.get()
    desk.close()
