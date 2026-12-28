"""The saved inspection copy is optional and does not touch retained input."""
import hashlib
import json

from redpoint.cli import main


def make_run(tmp_path):
    run = tmp_path / "source"
    (run / "sim").mkdir(parents=True)
    (run / "sim" / "model_resolved.json").write_bytes(b'{}\n')
    (run / "run.json").write_text(json.dumps({
        "schema_version": 1, "state": "prepared", "model_status": "estimated-unvalidated",
        "model_sha256": hashlib.sha256(b'{}\n').hexdigest(),
    }), encoding="utf-8")
    return run


def test_save_inspection_json_beside_not_inside_run(tmp_path, capsys):
    run = make_run(tmp_path)
    output = tmp_path / "report.json"
    assert main(["inspect", str(run), "--brief", "--output", str(output)]) == 0
    first = capsys.readouterr()
    assert "Saved evidence is consistent" in first.out
    report = output.read_bytes()
    assert json.loads(report)["consistent"]
    assert main(["inspect", str(run), "--output", str(output)]) == 1
    assert "REDPOINT:" in capsys.readouterr().err
    assert output.read_bytes() == report

    internal = run / "forked.json"
    assert main(["inspect", str(run), "--output", str(internal)]) == 1
    assert "outside the saved-run directory" in capsys.readouterr().err
    assert not internal.exists()


def test_save_inconclusive_report_keeps_exit_signal(tmp_path, capsys):
    run = make_run(tmp_path)
    (run / "sim" / "model_resolved.json").write_bytes(b'different')
    output = tmp_path / "not-consistent.json"
    assert main(["inspect", str(run), "--output", str(output)]) == 1
    exported = json.loads(output.read_bytes())
    assert not exported["consistent"]
    assert exported == json.loads(capsys.readouterr().out)

def test_inspect_accepts_manifest_path_without_weakening_output_boundary(tmp_path, capsys):
    run = make_run(tmp_path)
    manifest = run / "run.json"
    original = manifest.read_bytes()
    assert main(["inspect", str(manifest)]) == 0
    from_manifest = json.loads(capsys.readouterr().out)
    assert main(["inspect", str(run)]) == 0
    assert json.loads(capsys.readouterr().out) == from_manifest

    internal = run / "inspection.json"
    assert main(["inspect", str(manifest), "--output", str(internal)]) == 1
    refused = capsys.readouterr()
    assert not refused.out
    assert "outside the saved-run directory" in refused.err
    assert not internal.exists()
    assert manifest.read_bytes() == original


def test_inspect_refuses_arbitrary_file_without_review_or_output(tmp_path, capsys):
    run = make_run(tmp_path)
    other = run / "report.json"
    other.write_text("{}", encoding="utf-8")
    output = tmp_path / "copy.json"
    assert main(["inspect", str(other), "--output", str(output)]) == 1
    refused = capsys.readouterr()
    assert not refused.out
    assert "Select a saved-run directory or its regular run.json file" in refused.err
    assert not output.exists()
    assert other.read_text(encoding="utf-8") == "{}"


def test_inspect_preserves_run_directory_named_like_manifest(tmp_path, capsys):
    run = make_run(tmp_path)
    renamed = run.rename(tmp_path / "run.json")
    assert main(["inspect", str(renamed)]) == 0
    assert json.loads(capsys.readouterr().out)["consistent"]
