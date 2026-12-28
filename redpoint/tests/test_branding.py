"""Owned branding is packaged, readable, and cannot recolor a host sibling."""
import hashlib
import struct
import tkinter as tk
from tkinter import ttk

import pytest
from pathlib import Path
import importlib.util

# The identity module is UI-toolkit lazy and independent of native solver imports.
spec = importlib.util.spec_from_file_location("redpoint_branding", Path(__file__).parents[1] / "src/redpoint/branding.py")
branding = importlib.util.module_from_spec(spec)
spec.loader.exec_module(branding)


def test_selected_logo_and_provenance():
    data = branding.LOGO.read_bytes()
    assert data.startswith(b'\x89PNG\r\n\x1a\n')
    assert struct.unpack('>II', data[16:24]) == branding.LOGO_SIZE
    assert hashlib.sha256(data).hexdigest() == '671167ab022562d2faed46ec453321545f23e7c98fb050dba41c030fa8924c65'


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


def test_logo_fallback_and_real_image(root, tmp_path, monkeypatch):
    image = branding.load_logo(root)
    assert image is not None
    assert image.width() <= 120 and image.height() <= 88
    monkeypatch.setattr(branding, 'LOGO', tmp_path / 'missing.png')
    assert branding.load_logo(root) is None
    branding.LOGO.write_bytes(b'corrupt')
    assert branding.load_logo(root) is None


