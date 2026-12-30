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

def test_mesh_receipt_is_not_a_frame_receipt(tmp_path):
    from skyfall.workspace_viewer import frame_cursor, rendering_after
    path = tmp_path/"frames.csv"
    def packet(start,dt=.017,stamp=-1):
        return "".join(f"{i},{dt},-1,-1,{stamp},0,760,445\n" for i in range(start,start+8))
    assert not rendering_after(path,frame_cursor(path))
    path.write_text(packet(0))
    mark = frame_cursor(path)
    assert not rendering_after(path,mark)
    path.write_text(packet(0)+packet(8,.4))
    assert not rendering_after(path,mark)
    path.write_text(packet(0)+packet(8,stamp=5))
    assert not rendering_after(path,mark)
    path.write_text(packet(0)+packet(8))
    assert rendering_after(path,mark)
