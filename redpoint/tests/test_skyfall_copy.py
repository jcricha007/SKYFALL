"""Legacy portable setup recovery without a host installation."""
import hashlib
import io
import json
from zipfile import ZipFile

import pytest

from redpoint import aircraft_project as aircraft
from redpoint.scenario import default_scenario
from redpoint.valinor import transfer
from redpoint.valinor_bundle import NATIVE


def packet(entries, *, corrupt=None):
    target = io.BytesIO()
    manifest = {}
    with ZipFile(target, "w") as archive:
        for name, data in entries.items():
            pin = hashlib.sha256(data).hexdigest()
            manifest[name] = {"size": len(data), "sha256": pin}
            archive.writestr("payload/" + pin, data if name != corrupt else b"?" * len(data))
        archive.writestr("manifest.json", json.dumps(dict(format="skyfall-project", version=1, entries=manifest)))
    return target.getvalue()


def setup(raw):
    entry = dict(id="flight", tool="REDPOINT", path="Flight.redpoint.json",
                 revision="sha256:" + hashlib.sha256(raw).hexdigest())
    return packet({"workspace.manifest": json.dumps(dict(schema_version=1, project_id="suite",
                                                         native_files=[entry], artifacts=[])).encode(),
                   "workspace.index": b'{"Flight.redpoint.json":"input.0"}', "input.0": raw})


@pytest.mark.parametrize("nested", [False, True])
def test_portable_recovery(tmp_path, nested):
    raw = json.dumps(aircraft.create("One", default_scenario())).encode()
    data = setup(raw)
    if nested:
        data = packet({"suite.host": data, "suite.index": b'{"version":1}', "other": b"kept"})
    source = tmp_path / "study.skyfall"
    source.write_bytes(data)
    transfer("legacy", source=source, output=tmp_path / "recovered")
    assert source.read_bytes() == data
    assert (tmp_path / "recovered" / NATIVE).read_bytes() == raw


def test_corrupt_unrelated_snapshot_stops_recovery(tmp_path):
    data = setup(json.dumps(aircraft.create("Two", default_scenario())).encode())
    source = tmp_path / "study.skyfall"
    source.write_bytes(packet({"suite.host": data, "suite.index": b"{}", "other": b"bytes"}, corrupt="other"))
    with pytest.raises(ValueError, match="changed"):
        transfer("legacy", source=source, output=tmp_path / "failed")
    assert not (tmp_path / "failed").exists()
