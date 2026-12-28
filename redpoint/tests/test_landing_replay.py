import json
import threading

import pytest

from redpoint import landing_replay as replay
from test_assessment import recorded, rewrite, snapshot


def test_selected_window_reports_real_samples_not_contact(recorded):
    run, _ = recorded

    def edit(rows):
        rows[-2].update(down=-5, pitch=0)
        rows[-1].update(down=-3, pitch=.1)

    rewrite(run, edit)
    before = snapshot(run)
    result = replay.review_landing_window(run, 4, 5, max_gap_s=1.1)
    assert result["status"] == "observations_available"
    assert result["observations"]["sample_count"] == 2
    assert result["observations"]["pitch_change_deg"] == pytest.approx(5.729578)
    assert result["samples"][0]["average_down_rate_mps_from_previous"] is None
    assert result["samples"][-1]["average_down_rate_mps_from_previous"] == 2
    assert result["model_status"] == "estimated-unvalidated"
    assert "touchdown" not in result["observations"] and "passed" not in result
    assert len(result["input_sha256"]["poses.jsonl"]) == 64
    assert snapshot(run) == before


@pytest.mark.parametrize("kind", ["gap", "duplicate", "coverage", "one_sample"])
def test_sparse_window_refuses_summary(recorded, kind):
    run, _ = recorded
    start, end, gap = 3, 5, 1.1
    if kind == "gap":
        rewrite(run, lambda rows: rows.pop(-2))
    elif kind == "duplicate":
        rewrite(run, lambda rows: rows[-2].update(t=rows[-3]["t"]))
    elif kind == "coverage":
        start, end = 3, 7
    elif kind == "one_sample":
        start = 4.25
    result = replay.review_landing_window(run, start, end, max_gap_s=gap)
    assert result["status"] == "inconclusive"
    assert result["observations"] is None and result["issues"]


def test_phase_change_never_reports_rate_at_contact(recorded):
    run, _ = recorded
    rewrite(run, lambda rows: rows[-1].update(phase=3))
    result = replay.review_landing_window(run, 4, 5, max_gap_s=1.1)
    assert result["observations"]["recorded_crash_in_window"]
    assert result["samples"][-1]["average_down_rate_mps_from_previous"] is None
    assert result["samples"][-1]["phase"] == "CRASHED"


def test_changed_evidence_discards_samples(recorded, monkeypatch):
    run, _ = recorded
    original = replay._fingerprints
    calls = 0

    def fingerprints(*args):
        nonlocal calls
        calls += 1
        value = original(*args)
        if calls == 2:
            value["poses.jsonl"] = "changed"
        return value

    monkeypatch.setattr(replay, "_fingerprints", fingerprints)
    result = replay.review_landing_window(run, 4, 5, max_gap_s=1.1)
    assert result["status"] == "inconclusive" and result["samples"] == []


def test_cancel_before_processing_returns_no_samples(recorded):
    run, _ = recorded
    stop = threading.Event()
    stop.set()
    result = replay.review_landing_window(run, 4, 5, max_gap_s=1.1, stop_event=stop)
    assert result["issues"][0]["code"] == "cancelled" and result["samples"] == []


@pytest.mark.parametrize("start,end,gap", [(True, 5, 1.1), (4, 3, 1.1), (0, 300, 1.1), (0, 5, float("nan"))])
def test_invalid_bounds_are_rejected(recorded, start, end, gap):
    run, _ = recorded
    with pytest.raises(ValueError):
        replay.review_landing_window(run, start, end, max_gap_s=gap)


def test_cli_exports_only_new_file_outside_source(tmp_path, recorded, capsys):
    run, _ = recorded
    args = [str(run), "--start-s", "4", "--end-s", "5", "--max-gap-s", "1.1", "--output"]
    out = tmp_path / "landing.json"
    assert replay.main([*args, str(out)]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(out.read_text())
    with pytest.raises(SystemExit) as existing:
        replay.main([*args, str(out)])
    assert existing.value.code == 2
    with pytest.raises(SystemExit) as inside:
        replay.main([*args, str(run / "extra.json")])
    assert inside.value.code == 2
    assert not (run / "extra.json").exists()


def test_inconsistent_recording_never_enters_window_review(recorded, monkeypatch):
    run, _ = recorded
    manifest = run / "run.json"
    data = json.loads(manifest.read_text())
    data["state"] = "running"
    manifest.write_text(json.dumps(data))

    def no_window_pass(_):
        pytest.fail("An active run never qualifies for the window pass")

    monkeypatch.setattr(replay, "read_poses", no_window_pass)
    result = replay.review_landing_window(run, 4, 5, max_gap_s=1.1)
    assert result["status"] == "inconclusive" and result["samples"] == []
    assert any(issue["code"] == "lifecycle" for issue in result["issues"])


def test_partial_window_does_not_interpolate(recorded):
    run, _ = recorded
    result = replay.review_landing_window(run, 3.25, 5.10, max_gap_s=1.1)
    assert result["status"] == "observations_available"
    assert result["observations"]["observed_interval_s"] == [4, 5]
    assert [point["time_s"] for point in result["samples"]] == [4, 5]
