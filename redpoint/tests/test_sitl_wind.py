import csv
import io

import pytest

from redpoint.scenario import default_scenario
from redpoint.session import run_session
from redpoint.wind_check import check_wind


@pytest.mark.parametrize("wind", [[0, 0, 0], [3, -2, 1], [-3, 2, -1]])
def test_steady_wind_axes_against_real_engine_and_corrupted_trace(tmp_path, wind):
    scenario = default_scenario()
    scenario["overrides"] = {"environment": {"wind_mps": wind}}
    run = run_session(scenario, tmp_path / "engine", smoke=True)
    path = run / "truth.csv"
    source = path.read_bytes()
    result = check_wind(run)
    assert result["status"] == "matched" and result["samples"] >= 50
    assert result["wind_ned_mps"] == wind and path.read_bytes() == source
    rows = list(csv.DictReader(io.StringIO(source.decode())))
    flight = next(row for row in rows if row["phase"] == "FLIGHT")
    flight["airspeed"] = str(float(flight["airspeed"]) + 1)
    def write_rows():
        with path.open("w", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
    write_rows()
    assert check_wind(run)["status"] == "mismatch"
    flight["vD"] = "nan"
    write_rows()
    assert check_wind(run)["status"] == "inconclusive"
    path.write_text("t,phase,vN,vE,vD,airspeed\n0,HOLD,0,0,0,0\n")
    assert check_wind(run)["status"] == "inconclusive"
