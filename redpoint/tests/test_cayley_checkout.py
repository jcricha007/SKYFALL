"""Exercise source integrity under Git's Windows checkout conversion mode."""
from pathlib import Path
import shutil
import subprocess

import pytest

from redpoint.cayley_lab import SOURCE, verify_snapshot


def test_fresh_autocrlf_checkout_preserves_complete_cayley_snapshot(tmp_path):
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git is required for the checkout regression test")
    manifest = verify_snapshot()
    project = Path(__file__).resolve().parents[1]
    tree = tmp_path / "redpoint"
    vendor = tree / "src/redpoint/_vendor/cayley"
    vendor.mkdir(parents=True)
    shutil.copyfile(project / ".gitattributes", tree / ".gitattributes")
    paths = [entry["path"] for entry in manifest["files"]] + ["SNAPSHOT.json"]
    for name in paths:
        target = vendor / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((SOURCE / name).read_bytes())

    def command(*args):
        return subprocess.run(
            [git, "-c", "core.autocrlf=true", "-c", "core.safecrlf=false", *args],
            cwd=tmp_path, check=True, capture_output=True, text=True,
        )

    command("init", "--quiet")
    command("add", "redpoint")
    for name in paths:
        (vendor / name).unlink()
    command("checkout-index", "--all")
    assert verify_snapshot(vendor) == manifest
    for name in paths:
        assert (vendor / name).read_bytes() == (SOURCE / name).read_bytes()


def test_crlf_rewrite_still_fails_authentication(tmp_path):
    # Checkout protection fixes the platform boundary, not the integrity rule.
    # A rewritten manifest must never be silently normalized by the verifier.
    raw = (SOURCE / "SNAPSHOT.json").read_bytes()
    (tmp_path / "SNAPSHOT.json").write_bytes(raw.replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="manifest identity mismatch"):
        verify_snapshot(tmp_path)
