import json
import struct

import pytest

from skyfall.viewer_package import LAUNCHER, REQUIRED, finalize, verify_game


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
    return project, binary, game


@pytest.mark.parametrize("change", ("launcher", "content", "binary"))
def test_stage_and_detect_changed_game_files(archive, change):
    project, binary, game = archive
    result = finalize(project, binary)
    assert verify_game(binary) == result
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
