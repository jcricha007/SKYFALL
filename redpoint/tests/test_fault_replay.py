import json

import pytest

from redpoint import fault_replay as review
from redpoint.faults import FaultRuntime
from redpoint.model import prepare, write_json
from redpoint.protocol import Pose
from redpoint.scenario import default_scenario
from redpoint.session import report
from test_assessment import snapshot


@pytest.fixture
def saved_fault(tmp_path):
    scenario = default_scenario()
    request = scenario["fault_schedule"] = {"schema_version": 1, "events": [
        {"id": "hold", "kind": "control-jam", "target": "aileron", "start_s": 1, "duration_s": 2},
        {"id": "absent", "kind": "edf-power", "target": "edf", "start_s": 4, "duration_s": 1, "fraction": 0.5},
    ]}
    run = prepare(scenario, tmp_path / "run")
    poses = [Pose(t, 0, 0, -5, 0, 0, 0, 20, 0, 0, 0, .5, 2) for t in (0, 1, 2)]
    (run / "poses.jsonl").write_text("".join(json.dumps(p.dict()) + "\n" for p in poses))
    meta = json.loads((run / "run.json").read_text())
    meta.update(state="stopped", report=report(run))
    write_json(run / "run.json", meta)
    model = json.loads((run / "sim/model_resolved.json").read_text())
    runtime = FaultRuntime(request, model, run)
    engine = {"fcs/aileron-pos-rad": .1, "fcs/aileron-cmd-norm": .2}
    for t in (1, 1.5):
        runtime.before_step(engine, t, .004)
        runtime.after_step(engine, t)
    runtime.close()
    return run


def test_replays_runtime_records_and_does_not_rewrite(saved_fault):
    before = snapshot(saved_fault)
    result = review.review_fault_recording(saved_fault)
    assert result["status"] == "records_consistent"
    assert result["model_status"] == "estimated-unvalidated"
    seen, absent = result["events"]
    assert seen["samples"] == 2 and seen["unit"] == "rad"
    assert seen["min_actual_output"] == .1 and seen["last_applied_s"] == 1.5
    assert absent["observation_status"] == "not_observed"
    assert "passed" not in result and snapshot(saved_fault) == before


@pytest.mark.parametrize(("file", "old", "new", "message"), [
    ("fault-requested.json", '"hold"', '"other"', "differs"),
    ("fault-result.json", '"samples": 2', '"samples": true', "summary"),
    ("fault-output.csv", ",rad", ",lbf", "unit"),
    ("fault-output.csv", "1.5,hold", "3.0,hold", "outside"),
    ("fault-output.csv", ",0.1,rad", ",nan,rad", "Nonfinite"),
    ("scenario.json", '"hold"', '"other"', "inconsistent"),
])
def test_tampered_retained_claim_is_refused(saved_fault, file, old, new, message):
    path = saved_fault / file
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))
    with pytest.raises(ValueError, match=message):
        review.review_fault_recording(saved_fault)


def test_legacy_manifest_without_pinned_scenario_is_refused(saved_fault):
    run = saved_fault / "run.json"
    meta = json.loads(run.read_text())
    del meta["scenario_sha256"]
    write_json(run, meta)
    with pytest.raises(ValueError, match="bind"):
        review.review_fault_recording(saved_fault)


def test_mid_review_drift_and_missing_evidence(saved_fault, monkeypatch):
    original = review._hash_inputs
    observed = []

    def hashing(root, stop_event=None):
        value = original(root, stop_event)
        if observed:
            value["fault-output.csv"] = "moved"
        observed.append(value)
        return value

    monkeypatch.setattr(review, "_hash_inputs", hashing)
    with pytest.raises(ValueError, match="changed"):
        review.review_fault_recording(saved_fault)
    (saved_fault / "fault-output.csv").unlink()
    with pytest.raises(ValueError, match="Missing"):
        review.review_fault_recording(saved_fault)
