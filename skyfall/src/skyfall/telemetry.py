"""Record validated poses and forward the unchanged packet to Unreal."""
from __future__ import annotations
import json
import hashlib
import math
import socket
import struct
import threading
import time
import uuid
from pathlib import Path
from .protocol import Pose, STREAM_END
from .network import DatagramSender


class Recorder:
    def __init__(self, run_dir, callback=None, port=19003, viewer_port=9003, *, on_stream_end=None):
        self.run = Path(run_dir)
        self.callback = callback or (lambda pose: None)
        self.on_stream_end = on_stream_end
        self.stream_id = uuid.uuid4() if on_stream_end is not None else None
        self.viewer_port = viewer_port
        self.viewer = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind(("127.0.0.1", port))
            self.sock.settimeout(.2)
            if viewer_port:
                self.viewer = DatagramSender()
        except BaseException:
            self.sock.close()
            if self.viewer:
                self.viewer.close()
            raise
        self.stop_event = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self): self.thread.start()

    def _run(self):
        try:
            with (self.run / "poses.jsonl").open("w", buffering=1) as output:
                last_t = -1
                last_peer = None
                while not self.stop_event.is_set():
                    try: packet, peer = self.sock.recvfrom(512)
                    except socket.timeout: continue
                    if self.stream_id is not None and len(packet) == STREAM_END.size:
                        tag, identity, final_t = STREAM_END.unpack(packet)
                        if tag != b"END1" or identity != self.stream_id.bytes or peer != last_peer:
                            continue
                        if final_t != last_t:
                            raise ValueError("The recorder missed the final workspace pose")
                        self.on_stream_end()
                        return
                    try: pose = Pose.decode(packet)
                    except ValueError: continue
                    if pose.t < last_t: raise ValueError("Pose clock moved backwards")
                    last_t, last_peer = pose.t, peer
                    output.write(json.dumps(pose.dict(), allow_nan=False) + "\n")
                    if self.viewer: self.viewer.sendto(packet, ("127.0.0.1", self.viewer_port))
                    self.callback(pose)
        except Exception as exc: self.error = exc

    def close(self):
        self.stop_event.set()
        # A workspace finish can wait up to two seconds for Unreal's receipt.
        if self.thread.ident is not None: self.thread.join(timeout=3 if self.on_stream_end else 2)
        self.sock.close()
        if self.viewer: self.viewer.close()


def read_poses(path, *, digest=None):
    previous = -1
    with Path(path).open("rb") as source:
        for number, line in enumerate(source, 1):
            if digest is not None:
                digest.update(line)
            try:
                fields = json.loads(line)
                if not isinstance(fields, dict): raise ValueError("Expected a pose object")
                if any(type(value) not in (int, float) for value in fields.values()):
                    raise ValueError("Pose fields must be numeric, not booleans or strings")
                pose = Pose(**fields)
                pose = Pose.decode(pose.encode())
                if pose.t < previous: raise ValueError("Replay timestamps must be monotonic")
            except (ValueError, TypeError, OverflowError, struct.error) as exc:
                raise ValueError(f"{Path(path).name}: line {number}: {exc}") from exc
            previous = pose.t
            yield pose


def recording_digest(path, manifest=None):
    """Verify finalized runs while retaining support for standalone recordings."""
    path = Path(path)
    meta_path = path.with_name("run.json")
    if manifest is None and path.name == "poses.jsonl" and meta_path.is_file():
        from .inspection import _object
        manifest = _object(meta_path)
    with path.open("rb") as stream:
        pin = hashlib.file_digest(stream, "sha256").hexdigest()
    if manifest is not None and "poses_sha256" in manifest and manifest["poses_sha256"] != pin:
        raise ValueError("Recording bytes differ from run.json poses_sha256")
    return pin


def replay(path, speed=1., callback=None, stop_event=None, viewer_port=9003, *, expected_sha256=None):
    if not math.isfinite(speed) or speed <= 0: raise ValueError("Replay speed must be positive")
    stop_event = stop_event or threading.Event()
    from .session_contract import SessionContract
    pin = recording_digest(path)
    if expected_sha256 is not None and pin != expected_sha256:
        raise ValueError("Replay recording changed after preflight")
    contract=SessionContract('replay',dict(recording_sha256=pin,speed=speed));contract.transition('running')
    last_send = last_t = gap_at_t = None
    max_gap_s = 0.
    try:
        # Decode a bounded native recording before starting the playback clock.
        # Keep streaming large recordings and retain the final on-disk check.
        if viewer_port and expected_sha256 is not None and Path(path).stat().st_size <= 8 * 1024 * 1024:
            digest = hashlib.sha256()
            poses = []
            for pose in read_poses(path, digest=digest):
                if stop_event.is_set():
                    poses = []
                    break
                poses.append(pose)
            if not stop_event.is_set() and digest.hexdigest() != pin:
                raise ValueError("Replay recording changed during preparation")
        else:
            poses = read_poses(path)
        with DatagramSender() as sock:
            wall0 = time.perf_counter()
            t0 = None
            for pose in poses:
                if t0 is None: t0 = pose.t
                wait = (pose.t-t0)/speed - (time.perf_counter()-wall0)
                if stop_event.wait(max(0, wait)): break
                contract.sample(pose,contract.epoch)
                if viewer_port:
                    sock.sendto(pose.encode(), ("127.0.0.1", viewer_port))
                    now = time.perf_counter()
                    if last_send is not None and now - last_send > max_gap_s:
                        max_gap_s, gap_at_t = now - last_send, last_t
                    last_send, last_t = now, pose.t
                if callback: callback(pose)
        with Path(path).open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=pin:raise ValueError('Replay recording changed during playback')
        contract.transition('stopped' if stop_event.is_set() else 'completed')
    except BaseException as exc:contract.transition('failed',error=str(exc));raise
    result = contract.snapshot()
    if viewer_port:
        result.update(max_pose_send_gap_s=max_gap_s, gap_after_pose_t=gap_at_t)
    return result
