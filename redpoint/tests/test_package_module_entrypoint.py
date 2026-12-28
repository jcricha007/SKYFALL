import importlib.util
import runpy
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock

import pytest


def test_main_module_is_import_safe_and_module_execution_dispatches(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "src" / "redpoint" / "__main__.py"
    owner = tmp_path / "entrypoint_fixture"
    owner.mkdir()
    (owner / "__init__.py").write_text("", encoding="utf-8")
    (owner / "__main__.py").write_bytes(path.read_bytes())
    launcher = ModuleType("entrypoint_fixture.cli")
    launcher.main = Mock(return_value=7)
    monkeypatch.setitem(sys.modules, launcher.__name__, launcher)
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        spec = importlib.util.find_spec("entrypoint_fixture.__main__")
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
        launcher.main.assert_not_called()
        with pytest.raises(SystemExit) as result:
            runpy.run_module("entrypoint_fixture", run_name="__main__")
        assert result.value.code == 7
        launcher.main.assert_called_once_with()
    finally:
        sys.modules.pop("entrypoint_fixture", None)
