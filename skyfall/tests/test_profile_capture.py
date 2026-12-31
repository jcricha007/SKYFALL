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
