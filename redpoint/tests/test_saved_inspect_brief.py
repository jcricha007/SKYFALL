"""Read-only report format tests without launching a runtime."""
import hashlib
import json

from redpoint.cli import main


def prepare_metadata(tmp_path):
    run = tmp_path / "run"
    (run / "sim").mkdir(parents=True)
    model = b"{}\n"
    (run / "sim" / "model_resolved.json").write_bytes(model)
    metadata = run / "run.json"
    metadata.write_text(json.dumps({
        "schema_version": 1, "state": "prepared", "model_status": "estimated-unvalidated",
        "model_sha256": hashlib.sha256(model).hexdigest(),
    }), encoding="utf-8")
    return run, metadata


def test_brief_pass_keeps_default_json_and_saved_bytes(tmp_path, capsys):
    run, manifest = prepare_metadata(tmp_path)
    original = manifest.read_bytes()
    assert main(["inspect", str(run)]) == 0
    assert json.loads(capsys.readouterr().out)["consistent"]
    assert main(["inspect", str(run), "--brief"]) == 0
    output = capsys.readouterr().out
    assert "Saved evidence is consistent." in output
    assert "No recording was saved" in output
    assert "no flight or engineering qualification" in output
    assert manifest.read_bytes() == original


def test_brief_attention_preserves_exit_status_and_issue(tmp_path, capsys):
    run, _ = prepare_metadata(tmp_path)
    (run / "sim" / "model_resolved.json").write_bytes(b"changed")
    assert main(["inspect", str(run), "--brief"]) == 1
    output = capsys.readouterr().out
    assert "did not pass inspection" in output
    assert "[model-hash]" in output
