import struct
from types import SimpleNamespace
import pytest

from skyfall.viewer_metrics import summarize
from skyfall.workspace_viewer import WorkspaceViewer


def test_finish_is_bound_to_aircraft_and_flight_and_keeps_v1(tmp_path, monkeypatch):
    viewer = WorkspaceViewer(None)
    assert viewer.finish(None, .2) is None
    viewer.running = viewer.finish_supported = True
    viewer.process = SimpleNamespace(poll=lambda: None)
    viewer.ack = viewer.generation
    viewer.directory = tmp_path
    receipt = tmp_path / "viewer-frames.csv.finished"
    def send(raw):
        assert struct.unpack("<4sIIf", raw) == (b"SFE1", 1, 1, .25)
        receipt.write_text("1 1 99 217")
    assert viewer.finish(SimpleNamespace(send=send), .25) == (99, 217)
    monkeypatch.setattr(viewer.stop, "wait", lambda _: viewer.stop.set())
    with pytest.raises(RuntimeError, match="final pose"):
        viewer.finish(SimpleNamespace(send=lambda _:None), .25)


def test_workspace_windows_do_not_hide_stale_samples_or_mix_clocks(tmp_path):
    csv = tmp_path / "frames.csv"
    header = "frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n"
    csv.write_text(header + "".join(
        f"{i},0.02,{.27 if i==119 else .02},.01,{i%120*.02},0,800,600\n" for i in range(240)))
    with pytest.raises(ValueError, match="regressed"):
        summarize(csv)
    result = summarize(csv, frame_range=[0,120])
    assert result["status"] == "failed"
    assert result["pose_age_diagnostics"]["at_final_pose"] == 1
    assert summarize(csv, frame_range=[120,240])["status"] == "passed"
    for bounds in [[0,241], [1,1], [True,2], [-1,4]]:
        with pytest.raises(ValueError):
            summarize(csv, frame_range=bounds)


def test_workspace_end_on_pose_socket_requires_this_run_sender_and_time(tmp_path):
    import socket
    import threading
    import uuid
    from skyfall.protocol import Pose, STREAM_END
    from skyfall.telemetry import Recorder, read_poses
    from skyfall.worker import PoseOutput

    seen = []
    completed = threading.Event()
    recorder = Recorder(tmp_path, lambda pose: seen.append(pose.t), port=0, viewer_port=None,
                        on_stream_end=completed.set)
    stream = PoseOutput(None)
    target = recorder.sock.getsockname()
    recorder.start()
    try:
        for t in (.25, .50):
            stream.sendto(Pose(t, 0, 0, -3, 0, 0, 0, 10, 0, 0, 0, .5, 2).encode(), target)
            if t == .25:
                stream.finish(target, uuid.uuid4())
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other:
                    other.sendto(STREAM_END.pack(b"END1", recorder.stream_id.bytes, t), target)
        stream.finish(target, recorder.stream_id)
        assert completed.wait(2) and seen == [.25, .5]
    finally:
        stream.close()
        recorder.close()
    assert recorder.error is None and not recorder.thread.is_alive()
    assert [pose.t for pose in read_poses(tmp_path/"poses.jsonl")] == seen


def test_workspace_missing_last_pose_never_earns_finish(tmp_path):
    from skyfall.protocol import Pose, STREAM_END
    from skyfall.telemetry import Recorder
    from skyfall.worker import PoseOutput

    finished = []
    recorder = Recorder(tmp_path, port=0, viewer_port=None, on_stream_end=lambda: finished.append(True))
    stream = PoseOutput(None)
    target = recorder.sock.getsockname()
    recorder.start()
    try:
        stream.sendto(Pose(.25, 0, 0, -3, 0, 0, 0, 10, 0, 0, 0, .5, 2).encode(), target)
        stream.recorder.sendto(STREAM_END.pack(b"END1", recorder.stream_id.bytes, .5), target)
        recorder.thread.join(timeout=2)
    finally:
        stream.close()
        recorder.close()
    assert not finished and "missed the final" in str(recorder.error)


def test_mesh_receipt_is_not_a_frame_receipt(tmp_path,monkeypatch):
    from skyfall.workspace_viewer import frame_cursor, rendering_after
    path = tmp_path/"viewer-frames.csv"
    assert not rendering_after(path,frame_cursor(path))
    path.write_bytes(b"frame,frame_s\n")
    mark = frame_cursor(path)
    assert not rendering_after(path,mark)
    path.write_bytes(b"x"*2048)
    receipt = path.with_suffix(".csv.drawn")
    original = type(path).open
    def safe_open(self,*args,**kwargs):
        assert self != path, "Never open a live Unreal metrics file during a write."
        return original(self,*args,**kwargs)
    monkeypatch.setattr(type(path),"open",safe_open)
    assert rendering_after(path,mark)
    assert not rendering_after(path,mark,5)
    for content in (b"4",b"5 1",b"",b"55"):
        receipt.write_bytes(content)
        assert not rendering_after(path,mark,5)
    receipt.write_bytes(b"5")
    assert rendering_after(path,mark,5)
