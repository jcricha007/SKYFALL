"""Inspection digests identify the exact captured manifest, not the whole archive."""
import hashlib
import json

from redpoint.cli import main


def test_digest_tracks_exact_manifest_bytes_and_does_not_promote_evidence(tmp_path, capsys):
    run = tmp_path / "fixture"
    run.mkdir()
    manifest = run / "run.json"
    assert main(["inspect", str(run)]) == 1
    assert json.loads(capsys.readouterr().out)["manifest_sha256"] is None

    for raw in (b'{\n', b'{}\n', b'{}\r\n'):
        manifest.write_bytes(raw)
        assert main(["inspect", str(run)]) == 1
        result = json.loads(capsys.readouterr().out)
        assert not result["consistent"]
        assert result["manifest_sha256"] == hashlib.sha256(raw).hexdigest()
        assert manifest.read_bytes() == raw
