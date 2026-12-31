import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

import pytest

from skyfall.viewer_package import ENGINE_ASSETS, LAUNCHER, MAP, REQUIRED, finalize, verify_game


@pytest.fixture
def archive(tmp_path):
    project = tmp_path/"editor"
    project.mkdir()
    (project/"redpoint-viewer.json").write_text(json.dumps(dict.fromkeys(REQUIRED, 1)))
    (project/LAUNCHER).write_bytes(b"SKYFALL FW05 A ground v1".ljust(80,b"\0")+struct.pack("<I",1)+bytes(50))
    game = tmp_path/"Windows"/"UEReferenceApp"
    binary = game/"Binaries"/"Win64"/"UEReferenceApp.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"test fixture")
    paks = game/"Content"/"Paks"
    paks.mkdir(parents=True)
    (paks/"game.pak").write_bytes(b"test content")
    files = tmp_path/"Automation/Logs/FinalCopyWin64_UFSFiles.txt"
    files.parent.mkdir(parents=True)
    files.write_text("".join(f'"local source" "{name}"\n' for name in (MAP, *ENGINE_ASSETS)))
    return project, binary, game


@pytest.mark.parametrize("change", ("launcher", "content", "binary"))
def test_stage_and_detect_changed_game_files(archive, change):
    project, binary, game = archive
    result = finalize(project, binary)
    assert verify_game(binary) == result
    assert result["staged_assets"] == [MAP, *ENGINE_ASSETS]
    assert (game/LAUNCHER).read_bytes() == (project/LAUNCHER).read_bytes()
    assert str(project) not in json.dumps(result)
    target = {"launcher":game/LAUNCHER, "binary":binary, "content":game/"Content/Paks/game.pak"}[change]
    target.write_bytes(target.read_bytes()[:-1]+b"Z")
    with pytest.raises(ValueError, match="changed"):
        verify_game(binary)


@pytest.mark.parametrize("change", ("missing", "wrong_launcher", "truncated", "incomplete", "empty"))
def test_incomplete_game_cannot_publish_manifest(archive, change):
    project, binary, game = archive
    if change == "missing":
        (project/LAUNCHER).unlink()
    elif change == "wrong_launcher":
        (game/LAUNCHER).write_bytes(b"other")
    elif change == "truncated":
        (project/LAUNCHER).write_bytes((project/LAUNCHER).read_bytes()[:-1])
    elif change == "incomplete":
        (game/"Content/Paks/game.utoc").write_bytes(b"fixture")
    else:
        (game/"Content/Paks/game.pak").unlink()
    with pytest.raises((ValueError, OSError)):
        finalize(project, binary)
    assert not binary.with_name("redpoint-viewer.json").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows staging uses AutomationTool.bat")
def test_prebuilt_game_rejects_mismatch_and_restores_uat_environment(tmp_path):
    shell = shutil.which("pwsh.exe") or "powershell.exe"
    script = tmp_path/"scripts"/"Stage-WorkspaceViewer.ps1"
    script.parent.mkdir()
    shutil.copyfile(Path(__file__).resolve().parents[1]/"scripts"/script.name, script)
    tool = tmp_path/"src/skyfall/viewer_package.py"
    tool.parent.mkdir(parents=True)
    shutil.copyfile(Path(__file__).resolve().parents[1]/"src/skyfall/viewer_package.py", tool)
    project = tmp_path/".runtime"/"viewer"
    binaries = project/"Binaries"/"Win64"
    binaries.mkdir(parents=True)
    descriptor = project/"UEReferenceApp.uproject"
    descriptor.write_text("{}")
    (project/"redpoint-viewer.json").write_text(json.dumps(
        {"workspace_tile_budget": 1, "workspace_reply_retry": 1}))
    (project/"Source").mkdir()
    plugin = project/"Plugins"/"Example"/"Source"
    plugin.mkdir(parents=True)
    (project/LAUNCHER).write_bytes(b"fixture")
    engine = tmp_path/"UE"
    build = engine/"Engine"/"Build"
    (build/"BatchFiles").mkdir(parents=True)
    # Stop at the UAT boundary. No SDK or Unreal assets are required.
    (build/"BatchFiles"/"RunUAT.bat").write_text(
        "@echo off\necho STUB %uebp_EngineSavedFolder% %*\nexit /b 42\n")
    version = dict(MajorVersion=5, MinorVersion=9, PatchVersion=0, Changelist=17)
    (build/"Build.version").write_text(json.dumps(version))
    receipt = dict(TargetName="UEReferenceApp", Platform="Win64", TargetType="Game",
                   Configuration="Development", Project="../../UEReferenceApp.uproject",
                   Launch="$(ProjectDir)/Binaries/Win64/UEReferenceApp.exe", Version=version)
    binary = binaries/"UEReferenceApp.exe"
    binary.write_bytes(b"fixture")

    def run(**fields):
        (binaries/"UEReferenceApp.target").write_text(json.dumps({**receipt, **fields}))
        ps = ("$env:uebp_EngineSavedFolder='original'; try { & $env:TEST_SCRIPT "
              "-Project $env:TEST_DESCRIPTOR -Engine $env:TEST_ENGINE -Python $env:TEST_PYTHON -PrebuiltGame } "
              "catch { Write-Output $_.Exception.Message }; "
              "if ($env:uebp_EngineSavedFolder -ne 'original') { exit 98 }")
        result = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", ps],
                                env=dict(os.environ, TEST_SCRIPT=str(script), TEST_ENGINE=str(engine),
                                         TEST_DESCRIPTOR=str(descriptor), TEST_PYTHON=sys.executable), timeout=30, check=True,
                                text=True, capture_output=True)
        return result.stdout

    assert "matching build receipt" in run(Configuration="Shipping")
    assert "different build versions" in run(Version=dict(version, Changelist=20))
    output = run()
    assert "STUB " in output and "-skipbuild" in output and "-SkipZenStore" in output
    assert "/Engine/EngineDebugMaterials/VertexColorMaterial" in output
    assert "/Engine/BasicShapes/Cone" in output and "/Engine/BasicShapes/Cube" in output
    assert "Cook or stage failed" in output and "STUB original" not in output
    (plugin/"plugin.cpp").write_bytes(b"// newer source")
    os.utime(binary, (1_600_000_000, 1_600_000_000))
    assert "Rebuild the game" in run()


@pytest.mark.parametrize("missing", (MAP, *ENGINE_ASSETS))
def test_archive_requires_exact_runtime_asset_in_stage_destinations(archive, tmp_path, missing):
    project, binary, _ = archive
    files = tmp_path/"Automation/Logs/FinalCopyWin64_UFSFiles.txt"
    files.write_text(files.read_text().replace(
        f'"local source" "{missing}"', f'"{missing}" "Editor/Widget{missing}"'))
    with pytest.raises(ValueError, match="Missing runtime asset"):
        finalize(project, binary)
    assert not binary.with_name("redpoint-viewer.json").exists()
