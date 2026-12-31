import json

import pytest

from skyfall.workspace_audit import audit


def test_fresh_stall_does_not_change_original_age_verdict(tmp_path):
    result = cycle(tmp_path, hitch=True)
    timing = result["intervals"][0]["metrics"]
    assert timing["status"] == "passed"
    assert timing["hitches"]["worst"] == dict(frame=57, rendered_s=1.14, ms=400., pose_age_s=0.)
    assert timing["hitches"]["over_100_ms"] == 1
    assert result["status"] == "failed"


@pytest.mark.parametrize("mode", ["ok", "early", "forced", "port", "no-endplay", "lost", "wrong", "tail"])
def test_lifecycle_and_receipt_gates_are_independent(tmp_path, mode):
    result = cycle(tmp_path, mode)
    assert (result["status"] == "passed") == (mode == "ok")
    if mode == "forced":
        assert result["endplay_frames"] == 120
    if mode in ("lost", "wrong"):
        assert "error" in result["intervals"][0]
    else:
        assert result["intervals"][0]["metrics"]["status"] == ("failed" if mode == "tail" else "passed")
    assert json.loads((tmp_path/"workspace-audit.json").read_text())["status"] == result["status"]


def cycle(path, mode="ok", hitch=False):
    log = path/"viewer-frames.csv"
    log.write_text("frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n" + "".join(
        f"{i},{.4 if hitch and i==57 else .02},{.8 if mode=='tail' and i==119 else 0},0,{i/50},1,320,240\n"
        for i in range(120)))
    if mode != "no-endplay":
        log.with_suffix(".csv.closed").write_text(json.dumps(dict(pid=11, frames=120)))
    if mode != "lost":
        (path/"intervals.jsonl").write_text(json.dumps(dict(sequence=1, generation=4 if mode=="wrong" else 2,
                                                           frames=[0,120], target_s=2.38)))
    shutdown = dict(status=mode if mode in ("early","forced") else "graceful", exit_code=0,
                    supported=True, frames=120, released=mode!="port", stop_requests=["stop-file"])
    if mode == "forced":
        del shutdown["frames"]
    return audit(path, 11, shutdown, [("A", 2, [0,120], None)])


def test_missing_first_receipt_does_not_hide_later_interval(tmp_path):
    result = cycle(tmp_path)
    (tmp_path/"intervals.jsonl").write_text(json.dumps(dict(sequence=2, generation=3,
                                                           frames=[0,120], target_s=2.38)))
    again = audit(tmp_path, 11, result["shutdown"], [("lost",2,None,None),("intact",3,[0,120],None)])
    assert again["status"] == "failed"
    assert "error" in again["intervals"][0]
    assert again["intervals"][1]["metrics"]["status"] == "passed"
