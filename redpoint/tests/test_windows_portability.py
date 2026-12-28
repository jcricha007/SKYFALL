"""Regression checks for the failures reported by the Windows verification run."""
import errno
import json
from pathlib import Path
import shutil
import socket
import subprocess
import threading

import pytest

from redpoint.network import DatagramSender
from redpoint.protocol import Pose
from redpoint.scenario import VENDOR
from redpoint.session import ports_available
from redpoint.snapshot import git_blob_sha, verify_snapshot
from redpoint.telemetry import Recorder, read_poses


def test_existing_crlf_snapshot_keeps_original_provenance(tmp_path):
    manifest = json.loads((VENDOR / "SNAPSHOT.json").read_text())
    (tmp_path / "SNAPSHOT.json").write_text(json.dumps(manifest))
    for item in manifest["files"]:
        source = (VENDOR / item["vendored_path"]).read_bytes()
        destination = tmp_path / item["vendored_path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(source.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert verify_snapshot(tmp_path) == manifest

    # Accepting a Windows checkout must not hide a source-code change.
    modified = tmp_path / "tools/gen_jsbsim.py"
    modified.write_bytes(modified.read_bytes() + b"# changed code\r\n")
    with pytest.raises(ValueError, match="Pinned source snapshot changed: tools/gen_jsbsim.py"):
        verify_snapshot(tmp_path)


def test_fresh_autocrlf_checkout_preserves_snapshot_bytes(tmp_path):
    git = shutil.which("git")
    if git is None:
        pytest.skip("Git is needed to exercise checkout attributes")
    project = Path(__file__).resolve().parents[1]
    manifest = json.loads((VENDOR / "SNAPSHOT.json").read_text())
    tree = tmp_path / "redpoint"
    vendor = tree / "src/redpoint/_vendor/oxcart"
    tree.mkdir()
    shutil.copyfile(project / ".gitattributes", tree / ".gitattributes")
    for item in manifest["files"]:
        destination = vendor / item["vendored_path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Reconstruct the canonical LF blobs even when this test is itself
        # running from an older CRLF checkout.
        content = (VENDOR / item["vendored_path"]).read_bytes().replace(b"\r\n", b"\n")
        assert git_blob_sha(content) == item["git_blob_sha"]
        destination.write_bytes(content)
    def command(*args):
        return subprocess.run([git, "-c", "core.autocrlf=true", "-c", "core.safecrlf=false", *args],
                              cwd=tmp_path, check=True, capture_output=True, text=True)
    command("init", "--quiet")
    command("add", "redpoint")
    for item in manifest["files"]:
        (vendor / item["vendored_path"]).unlink()
    command("checkout-index", "--all")
    for item in manifest["files"]:
        assert git_blob_sha((vendor / item["vendored_path"]).read_bytes()) == item["git_blob_sha"]
    # Pulling attributes into an older checkout should not make an otherwise
    # unchanged CRLF file appear as a source modification in Git.
    older = vendor / "tools/gen_jsbsim.py"
    older.write_bytes(older.read_bytes().replace(b"\n", b"\r\n"))
    command("diff", "--exit-code", "--", "redpoint/src/redpoint/_vendor/oxcart")


class OutputSocket:
    def __init__(self, error):
        self.error = error
        self.closed = False
        self.calls = 0

    def sendto(self, packet, _):
        self.calls += 1
        if self.calls == 1:
            raise self.error
        return len(packet)

    def close(self):
        self.closed = True


@pytest.mark.parametrize("code", [10054, 10061, errno.ECONNRESET, errno.ECONNREFUSED])
def test_optional_udp_output_recovers_when_viewer_is_absent(code):
    error = OSError(code, "No viewer listening")
    if code in (10054, 10061):
        error.winerror = code
    sender = DatagramSender()
    sender.sock.close()
    sender.sock = OutputSocket(error)
    with sender:
        assert sender.sendto(b"pose", ("127.0.0.1", 9003)) == 0
        assert sender.sendto(b"pose", ("127.0.0.1", 9003)) == 4
    assert sender.sock.closed


def test_optional_udp_output_does_not_hide_local_socket_errors():
    sender = DatagramSender()
    sender.sock.close()
    sender.sock = OutputSocket(OSError(errno.EBADF, "Closed socket"))
    with sender, pytest.raises(OSError):
        sender.sendto(b"pose", ("127.0.0.1", 9003))


def test_recording_continues_without_a_viewer_and_releases_both_sockets(tmp_path):
    # A recently closed localhost port produces ICMP Port Unreachable. On
    # Windows the next socket operation can surface that as WinError 10054.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as absent:
        absent.bind(("127.0.0.1", 0))
        viewer_port = absent.getsockname()[1]
    received = []
    arrived = threading.Event()
    def record(pose):
        received.append(pose)
        arrived.set()
    recorder = Recorder(tmp_path, record, port=0, viewer_port=viewer_port)
    assert recorder.viewer.sock is not recorder.sock
    recorder.start()
    try:
        destination = recorder.sock.getsockname()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as source:
            for i in range(5):
                arrived.clear()
                pose = Pose(float(i), 0, 0, -3, 0, 0, 0, 10, 0, 0, 0, .5, 2)
                source.sendto(pose.encode(), destination)
                assert arrived.wait(2), f"Missing pose {i}; recorder error: {recorder.error}"
        assert recorder.error is None
        assert len(received) == 5
    finally:
        recorder.close()
    assert not recorder.thread.is_alive()
    assert recorder.sock.fileno() == -1
    assert recorder.viewer.sock.fileno() == -1
    assert len(list(read_poses(tmp_path / "poses.jsonl"))) == 5


def test_port_preflight_waits_for_transient_windows_release(monkeypatch):
    calls = []
    class Probe:
        def __init__(self, *args): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def bind(self, address):
            calls.append(address[1])
            if len(calls) == 1:
                error = OSError("Winsock cleanup pending")
                error.winerror = 10048
                raise error
    monkeypatch.setattr("redpoint.session.socket.socket", Probe)
    ports_available(timeout=.2)
    assert calls == [9002, 9002, 19003, 5760, 5762, 5763]


def test_busy_port_diagnostic_identifies_endpoint():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as busy:
        busy.bind(("127.0.0.1", 19003))
        with pytest.raises(OSError, match=r"UDP 127\.0\.0\.1:19003 is unavailable"):
            ports_available(timeout=0)
