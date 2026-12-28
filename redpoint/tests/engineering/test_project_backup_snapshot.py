"""The rolling backup retains the exact prior project revision it validated."""

from pathlib import Path

import pytest

from redpoint.engineering.integrated.model import (
    load_project,
    new_project,
    project_backup_path,
    save_project,
)
from redpoint.engineering.persistence import recover_project


@pytest.mark.parametrize("extension", [".prism", ".yaml"])
def test_backup_copies_the_validated_snapshot_if_other_editor_changes_file(
    tmp_path, monkeypatch, extension
):
    primary = tmp_path / f"project{extension}"
    project = new_project()
    project["project"]["name"] = "Previously saved"
    save_project(project, primary)
    prior = primary.read_bytes()
    read_text = Path.read_text
    read_bytes = Path.read_bytes
    changed = False

    def after_read(path):
        nonlocal changed
        if path == primary and not changed:
            changed = True
            # Another editor changes the primary on disk after the first read.
            path.write_bytes(b"incomplete project")

    def text_then_edit(path, *args, **kwargs):
        value = read_text(path, *args, **kwargs)
        after_read(path)
        return value

    def bytes_then_edit(path, *args, **kwargs):
        value = read_bytes(path, *args, **kwargs)
        after_read(path)
        return value

    monkeypatch.setattr(Path, "read_text", text_then_edit)
    monkeypatch.setattr(Path, "read_bytes", bytes_then_edit)
    project["project"]["name"] = "Newly saved"
    save_project(project, primary)

    assert changed
    assert project_backup_path(primary).read_bytes() == prior
    assert load_project(primary)["project"]["name"] == "Newly saved"
    assert load_project(recover_project(primary))["project"]["name"] == "Previously saved"


def test_save_does_not_replace_a_valid_backup_with_a_corrupt_primary(tmp_path):
    primary = tmp_path / "project.prism"
    project = new_project()
    project["project"]["name"] = "Previously saved"
    save_project(project, primary)
    prior = primary.read_bytes()
    project["project"]["name"] = "Newly saved"
    save_project(project, primary)
    primary.write_bytes(b"incomplete project")

    save_project(project, primary)

    assert project_backup_path(primary).read_bytes() == prior
    assert load_project(recover_project(primary))["project"]["name"] == "Previously saved"
