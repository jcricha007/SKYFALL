import pytest
from redpoint import viewer_metrics as metrics

HEADER = "frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n"


def test_retained_csv_rejects_unterminated_quoted_numeric_field(tmp_path):
    csv = tmp_path / "timing.csv"
    csv.write_text(HEADER + '0,0.01,0,0,0,0,1,"1')
    with pytest.raises(ValueError, match="Malformed viewer metrics CSV"):
        metrics.summarize(csv)


def test_finite_source_seconds_cannot_make_nonfinite_report(tmp_path, capsys):
    csv = tmp_path / "timing.csv"
    csv.write_text(HEADER + "0,1e308,0,0,0,0,1,1\n")
    report = tmp_path / "report.json"
    with pytest.raises(SystemExit) as raised:
        metrics.main([str(csv), "--output", str(report)])
    assert raised.value.code == 2
    assert "finite range" in capsys.readouterr().err
    assert not report.exists()


def test_regular_sample_still_reports_milliseconds(tmp_path):
    csv = tmp_path / "timing.csv"
    csv.write_text(HEADER + "0,0.012,0,0,0,0,1,1\n")
    assert metrics.summarize(csv)["frame_ms"]["p95"] == 12
