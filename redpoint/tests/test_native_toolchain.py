"""Windows compiler discovery and Cesium build selection without a local VS install."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from redpoint import native, native_toolchain
from test_native import installation, put


def put_toolset(installation, version):
    directory = installation / "VC/Tools/MSVC" / version
    for name in ("bin/Hostx64/x64/cl.exe", "bin/Hostx64/x64/link.exe",
                 "include/vector", "lib/x64/msvcprt.lib"):
        put(directory / name)
    return directory


@pytest.fixture
def msvc_installation(tmp_path, monkeypatch):
    programs = tmp_path / "Program Files (x86)"
    vswhere = put(programs / "Microsoft Visual Studio/Installer/vswhere.exe")
    # Simulate a custom drive and side-by-side IDE/Build Tools installations.
    installs = [tmp_path / "Custom VS/Build Tools", tmp_path / "Other VS/Community"]
    monkeypatch.setenv("ProgramFiles(x86)", str(programs))

    def query(argv, **kwargs):
        assert argv == [str(vswhere), "-products", "*", "-version", "[17.0,18.0)", "-format", "json", "-utf8"]
        assert kwargs["check"] and kwargs["timeout"] == 20 and kwargs["encoding"] == "utf-8-sig"
        return SimpleNamespace(stdout=json.dumps([{"installationPath": str(p)} for p in installs]))

    monkeypatch.setattr(native_toolchain.subprocess, "run", query)
    return installs


def test_selects_complete_1444_across_installations_and_ignores_old_or_newer_families(msvc_installation):
    first, second = msvc_installation
    put_toolset(first, "14.38.33130")
    put_toolset(first, "14.44.35207")
    selected = put_toolset(second, "14.44.35210")
    put_toolset(second, "14.50.10000")
    incomplete = put_toolset(first, "14.44.99999")
    (incomplete / "lib/x64/msvcprt.lib").unlink()
    assert native_toolchain.find_cesium_toolchain() == {
        "compiler": "VisualStudio2022", "version": selected.name, "directory": str(selected)}


def test_old_toolset_reports_install_component_without_writing(msvc_installation):
    first, _ = msvc_installation
    put_toolset(first, "14.38.33130")
    before = {p: p.read_bytes() for p in first.rglob("*") if p.is_file()}
    with pytest.raises(ValueError, match="Microsoft.VisualStudio.Component.VC.14.44.17.14.x86.x64") as exc:
        native_toolchain.find_cesium_toolchain()
    assert "14.38.33130" in str(exc.value)
    assert {p: p.read_bytes() for p in first.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("missing", ["bin/Hostx64/x64/cl.exe", "bin/Hostx64/x64/link.exe", "include/vector", "lib/x64/msvcprt.lib"])
def test_incomplete_toolset_is_not_accepted(msvc_installation, missing):
    directory = put_toolset(msvc_installation[0], "14.44.35207")
    (directory / missing).unlink()
    with pytest.raises(ValueError, match="missing") as exc:
        native_toolchain.find_cesium_toolchain()
    assert missing in str(exc.value)


@pytest.mark.parametrize("failure", ["invalid json", '{"installationPath":"wrong shape"}', '[{}]',
                                   subprocess.CalledProcessError(1, "vswhere"),
                                   subprocess.TimeoutExpired("vswhere", 20)])
def test_discovery_errors_are_actionable_and_fail_closed(msvc_installation, monkeypatch, failure):
    def query(*_, **__):
        if isinstance(failure, Exception):
            raise failure
        return SimpleNamespace(stdout=failure)
    monkeypatch.setattr(native_toolchain.subprocess, "run", query)
    with pytest.raises(ValueError, match="Visual Studio.*14.44"):
        native_toolchain.find_cesium_toolchain()


def test_missing_vswhere_does_not_probe_path_or_launch_a_build(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    monkeypatch.setattr(native_toolchain.subprocess, "run", lambda *_, **__: pytest.fail("missing vswhere was executed"))
    assert native_toolchain.main() == 1
    output = capsys.readouterr()
    assert output.out == "" and "vswhere.exe" in output.err and "Individual components" in output.err


def test_toolset_cli_returns_json(msvc_installation, capsys):
    put_toolset(msvc_installation[0], "14.44.35207")
    assert native_toolchain.main() == 0
    output = capsys.readouterr()
    assert not output.err and json.loads(output.out)["version"] == "14.44.35207"


def test_missing_cesium_toolset_preserves_active_setup_and_fails_before_copy(installation, msvc_installation):
    root, _, env = installation
    discovery = native.discover(root, environ=env)
    setup = native.prepare_native(root, discovery)
    original = json.loads(setup.read_text())
    # The existing local viewer needs neither a compiler override nor MSVC 14.44.
    assert "toolchain" not in original["build"]
    assert not any(arg.startswith("-Compiler") for arg in original["build"]["arguments"])
    put(Path(original["project"]).parent / "Binaries/Win64/UnrealEditor-UEReferenceApp.dll")
    native.activate(root, setup)
    put(Path(discovery["paths"]["unreal"]) / "Engine/Build/Build.version", b'{"MajorVersion":5,"MinorVersion":7}')
    plugin = root / ".runtime/plugin"
    put(plugin / "CesiumForUnreal.uplugin", b'{"VersionName":"2.31.0"}')
    put_toolset(msvc_installation[0], "14.38.33130")
    before = {p: p.read_bytes() for p in (root / ".runtime").rglob("*") if p.is_file()}
    workspaces = set((root / ".runtime").iterdir())
    for prepare in (lambda: native.prepare_native(root, discovery, cesium_plugin=plugin),
                    lambda: native.prepare_refresh(root, cesium_plugin=plugin)):
        with pytest.raises(ValueError, match="14.44"):
            prepare()
    assert set((root / ".runtime").iterdir()) == workspaces
    assert {p: p.read_bytes() for p in (root / ".runtime").rglob("*") if p.is_file()} == before
