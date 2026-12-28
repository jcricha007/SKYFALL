"""Offline checks of the validators. These fixtures never start a simulator."""
from io import BytesIO
import json
from pathlib import Path
import runpy
import struct

import pytest

scripts = Path(__file__).resolve().parents[1] / "scripts"
verify = runpy.run_path(str(scripts / "check_unreal_stream.py"))["verify"]
sitl = runpy.run_path(str(scripts / "stage_arduplane.py"))


def samples():
    rows = [dict(t=i / 40, north=i, east=-2, down=-3, roll=0, pitch=0, yaw=0,
                 phase=min(i // 80, 2)) for i in range(201)]
    points = [[p["t"], p["north"] * 100, -200, 300, 0, 0, 360, p["phase"]] for p in rows]
    return points, rows


def test_pose_transform_and_wrapped_angle():
    verify(*samples())


@pytest.mark.parametrize("column", range(8))
def test_bad_actor_readback(column):
    points, rows = samples()
    points[83][column] += .25
    with pytest.raises(ValueError, match="83"):
        verify(points, rows)


def test_invalid_reference_and_missing_sample():
    points, rows = samples()
    with pytest.raises(ValueError):
        verify(points[1:], rows)
    rows[100]["north"] = float("nan")
    with pytest.raises(ValueError, match="100"):
        verify(points, rows)
    points, rows = samples()
    rows[100]["t"] = points[100][0] = rows[99]["t"]
    with pytest.raises(ValueError):
        verify(points, rows)


def fixture(name):
    header = bytearray(128)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 64)
    header[64:70] = b"PE\0\0\x64\x86"
    header[88:90] = b"\x0b\x02"
    if name == "ArduPlane.elf":
        header.extend(b"ArduPlane V4.0.0\0cygwin1.dll\0cygstdc++-6.dll\0")
    return BytesIO(header)


def test_stage_requires_new_folder_and_records_hashes(tmp_path):
    destination = tmp_path / "sitl"
    exe = sitl["stage"](destination, fixture)
    assert exe.name == "ArduPlane.exe"
    receipt = json.loads((destination / "receipt.json").read_bytes())
    assert receipt["version"] == "4.0.0"
    assert set(receipt["sha256"]) == {exe.name, *sitl["FILES"][1:]}
    with pytest.raises(FileExistsError):
        sitl["stage"](destination, fixture)
    assert exe.read_bytes() == fixture("ArduPlane.elf").read()


@pytest.mark.parametrize("invalid", [b"<html>failure</html>", b"MZ" + bytes(128)])
def test_incomplete_bundle_never_activates(tmp_path, invalid):
    def read(name):
        return BytesIO(invalid) if name == "cygstdc++-6.dll" else fixture(name)
    with pytest.raises(ValueError):
        sitl["stage"](tmp_path / "sitl", read)
    assert not list(tmp_path.iterdir())
