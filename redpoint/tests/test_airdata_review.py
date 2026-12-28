import hashlib
import json

import pytest

from redpoint.airdata_review import main, review_airdata


def fixture(path, pairs):
    path.write_text(json.dumps({
        "schema_version": 1, "source": "Civil simulator export",
        "samples": [{"time_s": t, "alpha_deg": a} for t, a in pairs],
    }), encoding="utf-8")
    return path


def review(path):
    return review_airdata(path, alpha_threshold_deg=15, max_sample_gap_s=0.5)


def test_gaps_are_not_counted_as_sustained_high_alpha(tmp_path):
    path = fixture(tmp_path / "source.json", [(0, -22), (.25, 15), (.5, 20), (3, 17), (3.25, 9)])
    original = path.read_bytes()
    result = review(path)
    assert result["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert result["maximum_observed_alpha_deg"] == 20
    assert result["maximum_observed_at_s"] == .5
    assert result["sample_count_at_or_above_threshold"] == 3
    assert result["bracketed_span_at_or_above_threshold_s"] == .25
    assert result["review_status"] == "gapped_capture"
    assert result["long_gaps"] == 1 and result["confidence"] == "not_assessed"
    assert path.read_bytes() == original


@pytest.mark.parametrize("pairs", [
    [(0, 3), (0, 5)], [(1, 3), (0, 5)], [(0, False), (1, 10)],
    [(0, float("nan")), (1, 10)], [(0, 181), (1, 10)], [(0, 10)],
])
def test_reject_invalid_samples(tmp_path, pairs):
    with pytest.raises(ValueError):
        review(fixture(tmp_path / "input.json", pairs))


def test_pitch_is_not_a_replacement_for_alpha(tmp_path):
    path = fixture(tmp_path / "input.json", [(0, 3), (1, 5)])
    path.write_text(path.read_text().replace("alpha_deg", "pitch_deg"))
    with pytest.raises(ValueError, match="alpha_deg"):
        review(path)


def test_duplicate_keys_and_oversized_capture_refused(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"source":"a","source":"b"}')
    with pytest.raises(ValueError, match="Duplicate"):
        review(path)
    path.write_bytes(b"0" * (2 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="2 MiB"):
        review(path)


def test_cli_reports_no_success_document_for_missing_capture(tmp_path, capsys):
    assert main([str(tmp_path / "missing"), "--alpha-threshold-deg", "15",
                 "--max-sample-gap-s", "0.5"]) == 2
    streams = capsys.readouterr()
    assert not streams.out and "refused" in streams.err


@pytest.mark.parametrize(("times", "expected"), [
    ([0, .5, 1], None),
    ([0, 1, 3, 5], {"before_time_s": 1, "after_time_s": 3, "duration_s": 2}),
])
def test_cli_locates_first_longest_gap_without_modifying_capture(tmp_path, capsys, times, expected):
    path = fixture(tmp_path / "sample.json", [(t, 3) for t in times])
    original = path.read_bytes()
    assert main([str(path), "--alpha-threshold-deg", "15", "--max-sample-gap-s", "0.5"]) == 0
    streams = capsys.readouterr()
    result = json.loads(streams.out)
    assert result["longest_gap"] == expected
    assert result["long_gaps"] == (0 if expected is None else 3)
    assert not streams.err
    assert path.read_bytes() == original


def test_cli_saves_exact_json_without_replacing_capture_or_report(tmp_path, capsys):
    source = fixture(tmp_path / "source.json", [(0, 3), (1, 5)])
    original = source.read_bytes()
    target = tmp_path / "out.json"
    args = [str(source), "--alpha-threshold-deg", "15", "--max-sample-gap-s", "0.5", "--output"]
    assert main([*args, str(target)]) == 0
    saved = target.read_bytes()
    assert saved.decode() == capsys.readouterr().out
    for existing in (source, target):
        assert main([*args, str(existing)]) == 2
        streams = capsys.readouterr()
        assert not streams.out and "refused" in streams.err
    assert source.read_bytes() == original
    assert target.read_bytes() == saved
