from types import SimpleNamespace

from redpoint import tk_check


def test_runtime_inventory_uses_loaded_toolkit_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(tk_check, "sys", SimpleNamespace(base_prefix=tmp_path))
    monkeypatch.setattr(tk_check, "tk", SimpleNamespace(TclVersion=9.0, TkVersion=9.1))
    expected = ["tcl/tcl9.0/init.tcl", "tcl/tcl9.0/auto.tcl",
                "tcl/tk9.1/tk.tcl", "tcl/tk9.1/ttk/a.tcl", "tcl/tk9.1/ttk/z.tcl"]
    for relative in reversed(expected):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic", encoding="utf-8")
    rows = tk_check.runtime_files()
    assert [row["path"] for row in rows] == [str(tmp_path / value) for value in expected]
    assert all(row["bytes"] == 9 and "sha256" in row for row in rows)
