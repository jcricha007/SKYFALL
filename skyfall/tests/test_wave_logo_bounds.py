import pytest
from skyfall import branding


@pytest.mark.parametrize("width,height", [(0, 88), (120, 0), (-1, 88), (None, 88), (120, True)])
def test_invalid_requested_size_declines_without_opening_tk(width, height, monkeypatch):
    import tkinter as tk

    def unexpected(**_):
        pytest.fail("No image should be decoded when bounds are invalid")

    monkeypatch.setattr(tk, "PhotoImage", unexpected)
    assert branding.load_logo(object(), width=width, height=height) is None


def test_valid_bounds_keep_the_packaged_logo_and_aspect(monkeypatch):
    import tkinter as tk

    class Image:
        def width(self): return 192
        def height(self): return 190
        def subsample(self, factor): return factor

    monkeypatch.setattr(tk, "PhotoImage", lambda **_: Image())
    assert branding.load_logo(object(), width=120, height=88) == 3
