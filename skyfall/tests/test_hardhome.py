"""Local HARDHOME import and generated viewer regressions. No supplied CAD in the repo."""
import json
import os
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pytest

from skyfall import flight_case as fc, hardhome as hh, native_viewer, workspace_viewer
from test_desktop import workbench, pump_until
from test_flight_workspace import mesh


def test_only_deployed_model_is_read(tmp_path, monkeypatch):
    data = b"fixture"
    path = tmp_path / "example.zip"
    with ZipFile(path, "w") as z:
        z.writestr(hh.MEMBER, data)
        z.writestr("FW05_A/CAD/FW05_Packed.step", b"packed")
        z.writestr("../unrelated", b"do not extract")
        z.writestr("FW05_A/Source/build_fw05.py", b"raise ValueError()")
    with pytest.raises(ValueError, match="revision"):
        hh.deployed_step(path)
    monkeypatch.setattr(hh, "STEP_SHA256", hh.pin(data))
    assert hh.deployed_step(path) == data
    assert list(tmp_path.iterdir()) == [path]
    with ZipFile(path, "w") as z:
        z.writestr("FW05_A/CAD/FW05_Vulcan_A.step", data)
    with pytest.raises(ValueError, match="deployed"):
        hh.deployed_step(path)


def test_failed_replacement_keeps_visual_and_rejects_external_viewer(tmp_path, monkeypatch):
    root = tmp_path / "app"
    folder = root / ".runtime" / "viewer"
    folder.mkdir(parents=True)
    manifest = folder / "redpoint-viewer.json"
    project = folder / "UEReferenceApp.uproject"
    monkeypatch.setattr(workspace_viewer, "native_profile",
                        lambda _: {"viewer_command": ["Unreal", str(project)]})
    with pytest.raises(ValueError, match="Rebuild"):
        hh.viewer_asset(root)
    manifest.write_text('{"hardhome_fw05":1}')
    old = folder / hh.MESH
    old.write_bytes(b"retained")
    source = root / "new.step"
    source.write_bytes(b"unknown")
    with pytest.raises(ValueError, match="revision"):
        hh.install(source, root)
    assert old.read_bytes() == b"retained"
    monkeypatch.setattr(hh, "ground_mesh", lambda _: b"replacement")
    assert hh.install(source, root) == old
    assert old.read_bytes() == b"replacement"
    project = tmp_path / "foreign" / "UEReferenceApp.uproject"
    with pytest.raises(ValueError, match="runtime"):
        hh.install(source, root)


def test_only_the_matching_skin_and_datum_get_the_vulcan_fit(tmp_path, monkeypatch):
    binary = mesh()
    monkeypatch.setattr(fc, "VULCAN_STL_SHA256", hh.pin(binary))
    for n, (visual, x, rotary, expected) in enumerate([
            (binary, 900, False, True), (mesh(40.), 900, False, False),
            (binary, 880, False, False), (binary, 900, True, False)], 1):
        workspace_viewer.request_mesh(tmp_path, n, (visual, [x, 0, 0], rotary))
        msg = json.loads((tmp_path / "viewer-frames.csv.load").read_bytes())
        assert msg.get("vulcan_fit", False) is expected
        assert (tmp_path / f"viewer-frames.csv.{n}.stl").read_bytes() == visual


def test_launcher_replaces_cube_in_generated_viewer(tmp_path):
    module = tmp_path / "Source/UEReferenceApp"
    module.mkdir(parents=True)
    (module / "UEReferenceApp.Build.cs").write_text(
        'public class UEReferenceApp : ModuleRules { public UEReferenceApp(ReadOnlyTargetRules Target) : base(Target) { } }')
    (tmp_path / "UEReferenceApp.uproject").write_text("{}")
    native_viewer.install_overlay(tmp_path)
    source = module / "OxcartPlane.cpp"
    text = source.read_text(encoding="utf-8")
    assert "Ramp->" not in text and 'TEXT("Ramp")' not in text
    assert "Launcher->SetAbsolute(true, true, true)" in text
    assert "Launcher->SetVisibility(false)" in text
    assert "Ok && !Rotary && ShowHardhome()" in text
    assert hh.MESH in text and hh.HEADER.decode() in text
    assert 'Launcher->SetCollisionEnabled(ECollisionEnabled::NoCollision)' in text
    native_viewer.install_cesium_overlay(tmp_path)
    assert '!RedpointWorld->Enabled) ShowHardhome()' in source.read_text()


def test_launcher_menu_preserves_case_and_replay(workbench, tmp_path, monkeypatch):
    desk = workbench.flight_workspace(start_viewer=False)
    desk.install(fc.Draft(fc.FIXED, "Skin", mesh()))
    built, run = object(), tmp_path / "flight"
    desk.built, desk.run = built, run
    recorded = []
    monkeypatch.setattr("tkinter.filedialog.askopenfilename", lambda **kw: "test.zip")
    monkeypatch.setattr(hh, "install", recorded.append)
    before = desk.viewer.generation
    desk.load_launcher()
    pump_until(workbench, lambda: not desk.working, 10)
    assert recorded == ["test.zip"] and desk.viewer.generation == before + 1
    assert desk.run == run and desk.built is built
    assert "Visual only" in desk.notice.get()
    desk.close()


def test_replay_panel_ignores_late_live_status(workbench):
    desk = workbench.flight_workspace(start_viewer=False)
    panel = desk.panel
    panel.observe("HEARTBEAT", {"custom_mode": 2})
    panel.observe("STATUSTEXT", {"text": "stale"})
    panel.reset("Replay")
    panel.poll(True, None)
    assert panel.link.get() == "Replay    /    Saved recording"
    assert "Recorded poses" in panel.message.get() and panel.seen is None
    desk.close()


@pytest.mark.skipif(not os.getenv("SKYFALL_FW05_ZIP"), reason="local HARDHOME package required")
def test_local_revision_a_assembly():
    data = hh.ground_mesh(Path(os.environ["SKYFALL_FW05_ZIP"]))
    triangles = np.frombuffer(data, hh.TRIANGLE, offset=84)
    assert data.startswith(hh.HEADER) and set(triangles["attr"]) == {0, 1}
    xyz = triangles["points"]
    assert np.allclose(xyz.min(axis=(0, 1)), [-2, -300, 0], atol=.3)
    assert np.allclose(xyz.max(axis=(0, 1)), [2988.76, 300, 601.90], atol=.3)
