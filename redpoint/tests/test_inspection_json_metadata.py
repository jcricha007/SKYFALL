"""Synthetic metadata review tests; never starts a run."""
import hashlib
import json

import pytest

from redpoint.cli import main


@pytest.mark.parametrize("fragment", ['"state":"prepared","state":"prepared"',
                                      '"state":"prepared","notes":{"key":1,"key":1}'])
def test_inspect_run_refuses_ambiguous_json(tmp_path, capsys, fragment):
    run = tmp_path / "synthetic"
    (run / "sim").mkdir(parents=True)
    model = b"{}\n"
    (run / "sim" / "model_resolved.json").write_bytes(model)
    common = {
        "schema_version": 1,
        "model_status": "estimated-unvalidated",
        "model_sha256": hashlib.sha256(model).hexdigest(),
    }
    manifest = run / "run.json"
    valid = json.dumps({**common, "state": "prepared"}).encode()
    manifest.write_bytes(valid)
    assert main(["inspect", str(run)]) == 0
    assert json.loads(capsys.readouterr().out)["consistent"]
    ambiguous = (json.dumps(common)[:-1] + "," + fragment + "}").encode()
    manifest.write_bytes(ambiguous)
    assert main(["inspect", str(run)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["consistent"]
    assert report["issues"] == [{"code": "manifest", "message": "run.json: Duplicate field in retained JSON"}]
    assert manifest.read_bytes() == ambiguous


@pytest.mark.parametrize(("raw", "message"), [
    (b'{\n  "state":\n}', "run.json: Expecting value (line 3, column 1)"),
    (b'{"state":"\xff"}', "run.json: invalid UTF-8 at byte offset 10"),
])
def test_inspection_diagnostic_points_to_retained_source(tmp_path, capsys, raw, message):
    run = tmp_path / "synthetic"
    run.mkdir()
    manifest = run / "run.json"
    manifest.write_bytes(raw)

    assert main(["inspect", str(run)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["issues"] == [{"code": "manifest", "message": message}]
    assert main(["inspect", str(run), "--brief"]) == 1
    assert f"[manifest] {message}" in capsys.readouterr().out
    assert manifest.read_bytes() == raw
