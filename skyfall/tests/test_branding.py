"""Check the standalone flight identity and the local image fallback."""
from hashlib import sha256
import struct
import sys
import tkinter as tk
import tomllib

import pytest
from pathlib import Path
import importlib.util

# The identity module is UI-toolkit lazy and independent of native solver imports.
spec = importlib.util.spec_from_file_location("skyfall_branding", Path(__file__).parents[1] / "src/skyfall/branding.py")
branding = importlib.util.module_from_spec(spec)
spec.loader.exec_module(branding)


def test_installed_flight_identity():
    app = Path(__file__).parents[1]
    project = tomllib.loads((app / "pyproject.toml").read_text(encoding="utf8"))["project"]
    assert project["name"] == "skyfall-flight"
    assert project["scripts"] == {"skyfall": "skyfall.cli:main"}
    assert branding.LOGO == app / "src/skyfall/resources/branding/skyfall.png"
    assert not branding.LOGO.with_name("redpoint.png").exists()
    assert not (app / "scripts/Start-Redpoint.ps1").exists()
    assert (app / "scripts/Start-Skyfall.ps1").is_file()


def test_selected_skyfall_logo_is_unchanged():
    data = branding.LOGO.read_bytes()
    assert data.startswith(b'\x89PNG\r\n\x1a\n')
    assert struct.unpack('>II', data[16:24]) == branding.LOGO_SIZE == (192, 190)
    assert sha256(data).hexdigest() == "ce4dc592b8bdb836e9bf5bef97747e049bf4ebd99830a6c3686976f68c08886c"


def test_command_uses_the_flight_application(monkeypatch, capsys):
    from skyfall.cli import main
    monkeypatch.setattr(sys, 'argv', ['skyfall', '--help'])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert "SKYFALL standalone simulation workbench" in help_text
    assert "redpoint" not in help_text.lower()


def luminance(color):
    channels = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return sum(v*w for v,w in zip(linear, (.2126, .7152, .0722)))


@pytest.mark.parametrize('foreground,background', [
    (branding.TEXT, branding.BACKGROUND), (branding.MUTED, branding.PANEL),
    (branding.ACCENT, branding.BACKGROUND), (branding.TEXT, branding.SELECTED),
])
def test_text_contrast(foreground, background):
    a, b = sorted((luminance(foreground), luminance(background)))
    assert (b + .05) / (a + .05) >= 4.5


@pytest.fixture
def root():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f'Actual Tk display required: {exc}')
    yield root
    root.destroy()


def test_logo_fallback(root, tmp_path, monkeypatch):
    logo = branding.load_logo(root, width=96, height=96)
    assert (logo.width(), logo.height()) == (96, 95)
    monkeypatch.setattr(branding, 'LOGO', tmp_path / 'missing.png')
    assert branding.load_logo(root) is None
    branding.LOGO.write_bytes(b'corrupt')
    assert branding.load_logo(root) is None


def test_icon_is_scoped_to_its_window(root, monkeypatch):
    calls = []
    image = branding.load_logo(root, width=48, height=48)
    assert image is not None
    monkeypatch.setattr(branding, 'load_logo', lambda master, width, height: image)
    monkeypatch.setattr(root, 'iconphoto', lambda *args: calls.append(args))
    assert branding.window_logo(root) is image
    assert calls == [(False, image)]
