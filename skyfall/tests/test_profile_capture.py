import pytest

from skyfall.profile_capture import capture, presented, verify_capture


def test_capture_is_opt_in_and_requires_measured_size(tmp_path, monkeypatch):
    args = ["Editor", "-NoTrace", "-ResX=1100", "-ExecCmds=t.MaxFPS 60"]
    assert capture(args, tmp_path)==args
    monkeypatch.setenv("SKYFALL_BENCH_SIZE", "1440p")
    monkeypatch.setenv("SKYFALL_BENCH_TRACE", "1")
    monkeypatch.setenv("SKYFALL_BENCH_ORBIT", "1")
    profile = capture(args, tmp_path)
    assert "-NoTrace" not in profile and "-SkyfallOrbit" in profile
    assert "-ResX=2560" in profile and "-ResY=1440" in profile
    with pytest.raises(ValueError, match="viewport"):
        verify_capture(tmp_path, [dict(metrics=dict(resolutions=[(626,442)]))])
    with pytest.raises(ValueError, match="Insights"):
        verify_capture(tmp_path, [dict(metrics=dict(resolutions=[(2560,1440)]))])


def test_presentation_requires_matching_process_and_display_change(tmp_path):
    path = tmp_path/"present.csv"
    path.write_text("ProcessID,SwapChainAddress,MsBetweenPresents\n1,abc,16\n")
    with pytest.raises(ValueError):
        presented(path,1,"abc")
    path.write_text("ProcessID,SwapChainAddress,MsBetweenDisplayChange\n"
                    +"1,abc,16\n"*118+"1,abc,42\n"*2+"1,other,100\n2,abc,500\n")
    result = presented(path,1,"abc")
    assert result["displayed"] == 120 and result["p99_ms"] == 42
    assert result["over_budget"] == 2 and not result["intervals_in_target"]


def test_shadow_trial_preserves_resolution_and_does_not_change_defaults(tmp_path, monkeypatch):
    command = ["Editor", "-ExecCmds=t.MaxFPS 60", "-ResX=1100"]
    monkeypatch.setenv("SKYFALL_BENCH_SIZE", "1440p")
    monkeypatch.setenv("SKYFALL_BENCH_NO_SHADOWS", "1")
    args = capture(command, tmp_path)
    assert "-ResX=2560" in args and "-ResY=1440" in args
    assert "r.ShadowQuality 0" in args[1] and "r.ScreenPercentage 100" in args[1]
    monkeypatch.delenv("SKYFALL_BENCH_NO_SHADOWS")
    assert "ShadowQuality" not in " ".join(capture(command, tmp_path))


def test_route_counters_prove_actual_terrain_work(tmp_path):
    import json
    from types import SimpleNamespace
    from skyfall.profile_capture import record_run

    args = SimpleNamespace(size="1440p", orbit=True, trace=False, flat=False, no_shadows=False,
                           route_rate=12, leg=600, swaps=0, cooked=None)
    path = tmp_path/"viewer-frames.csv.terrain"
    with pytest.raises(ValueError, match="counters"):
        record_run(tmp_path, 19, args)
    terrain = dict(pid=19, flat=False, published=100, slices=245, discarded=0,
                   max_slice_ms=2, max_submit_ms=3, max_poll_ms=145, reply_retries=0)
    path.write_text(json.dumps(terrain))
    record_run(tmp_path, 19, args)
    assert json.loads((tmp_path/"benchmark.json").read_bytes())["terrain"] == terrain
    with pytest.raises(ValueError, match="counters"):
        record_run(tmp_path, 20, args)
    path.write_text(json.dumps(dict(terrain, published=81)))
    with pytest.raises(ValueError, match="initial grid"):
        record_run(tmp_path, 19, args)
    args.flat = True
    path.write_text(json.dumps(dict(terrain, flat=True)))
    with pytest.raises(ValueError, match="Flat comparison"):
        record_run(tmp_path, 19, args)
    path.write_text(json.dumps(dict(terrain, flat=True, published=0, slices=0)))
    record_run(tmp_path, 19, args)


def test_actor_start_follows_settled_terrain_and_stable_frames(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("SKYFALL_BENCH_SIZE", "embedded")
    monkeypatch.delenv("SKYFALL_BENCH_TRACE", raising=False)
    path = tmp_path/"benchmark.json"
    path.write_text(json.dumps({"terrain":{"first_grid_frame":126, "flat":False}}))
    for tick in (38, 126, 149):
        with pytest.raises(ValueError, match="24 stable"):
            verify_capture(tmp_path, [{"frames":[tick, 380]}])
    verify_capture(tmp_path, [{"frames":[150, 410]}])
    path.write_text(json.dumps({"terrain":{"first_grid_frame":-1, "flat":True}}))
    verify_capture(tmp_path, [{"frames":[28, 300]}])
