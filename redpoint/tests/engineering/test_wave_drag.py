import json

import pytest

from redpoint.engineering import wave_drag
from redpoint.engineering.integrated.model import new_project


@pytest.fixture(scope="module")
def geometry():
    return wave_drag.capture_geometry(new_project(), stations=21)


def test_shape_capture_uses_generated_exposed_area_and_external_cut_length(geometry):
    assert geometry["reference_area_m2"] == pytest.approx(.8)
    assert geometry["external_length_m"] == pytest.approx(2.4)
    assert 0 < geometry["maximum_normal_area_m2"] < geometry["reference_area_m2"]
    assert len(geometry["normal_positions_m"]) == 21
    assert geometry["equivalent_le_sweep_deg"] == pytest.approx(55.330008)


def test_missing_worker_leaves_existing_output_untouched(geometry, tmp_path, monkeypatch):
    report = tmp_path / "study.json"
    report.write_text("prior result")
    monkeypatch.setenv("REDPOINT_SUAVE_PYTHON", str(tmp_path / "missing"))
    with pytest.raises(ValueError, match="SUAVE worker unavailable"):
        wave_drag.save_report(wave_drag.compare(geometry, backends=("SUAVE",)), report)
    assert report.read_text() == "prior result"


@pytest.mark.parametrize("updates", [{"critical_mach": float("nan")}, {"volume_factor": -1}])
def test_invalid_study_inputs(geometry, updates):
    with pytest.raises(ValueError):
        wave_drag.compare(geometry, **updates)


@pytest.mark.parametrize("backend", wave_drag.BACKENDS)
def test_installed_model_anchor_scaling_and_grid(backend, geometry, tmp_path):
    if not wave_drag.worker_python(backend).is_file():
        pytest.skip(f"Install {backend} wave worker to qualify its native output")
    report = wave_drag.compare(geometry, backends=(backend,), volume_factor=1.5)
    curve = report["curves"][0]
    import math
    expected_drag_area = 1.5 * 4.5 * math.pi * (geometry["maximum_normal_area_m2"] /
                                                geometry["external_length_m"]) ** 2
    at_anchor = curve["mach"].index(1.2)
    assert curve["drag_area_m2"][at_anchor] == pytest.approx(expected_drag_area)
    if backend == "AeroSandbox":
        assert curve["drag_area_m2"][0] == 0
        assert curve["drag_area_m2"][curve["mach"].index(1.10)] > expected_drag_area
    else:
        assert curve["mach"][0] == 1.2
        assert curve["cd_volume"][-1] < curve["cd_volume"][0]
    result_file = tmp_path / "study.json"
    wave_drag.save_report(report, result_file)
    result = json.loads(result_file.read_text())
    assert result["curves"][0]["mach"] == curve["mach"]
    assert result["geometry"]["project_sha256"] == geometry["project_sha256"]
