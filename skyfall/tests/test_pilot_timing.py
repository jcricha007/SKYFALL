import json
import struct
from types import SimpleNamespace

import pytest

from skyfall.pilot_timing import control_path, pause_timing
from skyfall.workspace_viewer import WorkspaceViewer


def test_pause_edges_bound_to_next_finish_and_aircraft(tmp_path):
    viewer = WorkspaceViewer(None)
    viewer.process = SimpleNamespace(poll=lambda:None)
    viewer.running = True
    viewer.ack = 1
    viewer.sequence = 2
    wire = []
    sock = SimpleNamespace(send=wire.append)
    viewer.pause(sock, 1, .5, True)
    with pytest.raises(RuntimeError):
        viewer.pause(sock, 1, .5, True)
    with pytest.raises(RuntimeError):
        viewer.pause(sock, 2, .5, False)
    viewer.pause(sock, 1, .5, False)
    assert wire == [struct.pack("<4sIIIf", b"SFP1", 1, 3, i, .5) for i in (1,2)]


@pytest.mark.parametrize("case", ["paired", "unknown", "moved", "foreign", "partial", "gap"])
def test_only_exact_frozen_hold_may_be_excluded(tmp_path, case):
    frames = tmp_path/"viewer-frames.csv"
    def row(i):
        t = min(i,60) if i<160 else i-100
        age = .02*(i-59) if 60<=i<160 else (.51 if i==180 and case=="gap" else 0.)
        return f"{i},0.02,{age},0.03,{(t+int(case=='moved' and i>=130))*.02},0,960,540\n"
    frames.write_text("frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n" +
                      "".join(map(row, range(240))))
    frames.with_suffix(".csv.pauses").write_text("1 2 1 60 1.2\n" +
        ("" if case=="partial" else f"{3 if case=='foreign' else 1} 2 2 160 1.2\n"))
    report = pause_timing(frames, dict(generation=1, sequence=2, frames=[0,240],
                                       pause_edges=0 if case=="unknown" else 2))
    assert report["raw"]["status"] == "failed"
    assert report["pause_aware"]["status"] == {"paired":"passed", "gap":"failed",
                                               "unknown":"failed"}.get(case, "inconclusive")


def test_paths_use_measured_first_selection(tmp_path):
    (tmp_path/"controls.jsonl").write_text(json.dumps(dict(t=.02,timing=dict(
        accepted_ns=20000000, applied_ns=22000000, pose_sent_ns=23000000))))
    path = tmp_path/"viewer-frames.csv"
    path.with_suffix(".csv.samples").write_text("1,1,2,.02,.024,.074,.02\n1,1,3,.02,.024,.1,.03\n")
    data = control_path(tmp_path, path, dict(generation=1, sequence=1, frames=[2,4]))
    assert data["selected"] == 1
    assert data["ms"]["accept_to_selection"]["median"] == 54
