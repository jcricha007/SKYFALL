import pytest
from redpoint import tk_check


def test_report_path_collision_is_clear_and_does_not_overwrite(tmp_path, capsys):
    path = tmp_path / "report.json"
    path.write_text("keep this")
    with pytest.raises(SystemExit) as raised:
        tk_check.main(["--output", str(path)])
    result = capsys.readouterr()
    assert raised.value.code == 2
    assert "Tk check could not complete:" in result.err
    assert not result.out
    assert path.read_text() == "keep this"


def test_invalid_attempt_count_does_not_create_report(tmp_path, capsys):
    path = tmp_path / "report.json"
    with pytest.raises(SystemExit) as raised:
        tk_check.main(["--output", str(path), "--attempts", "101"])
    assert raised.value.code == 2
    assert "1-100" in capsys.readouterr().err
    assert not path.exists()
