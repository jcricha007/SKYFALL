"""Standalone SKYFALL artwork, loaded only from the installed package."""
from pathlib import Path

BACKGROUND = '#141619'
PANEL = '#202328'
INSET = '#191c20'
TEXT = '#eceff2'
MUTED = '#b8bec6'
ACCENT = '#5fd3da'
SELECTED = '#414c5a'
BORDER = '#555555'
LOGO = Path(__file__).parent / 'resources' / 'branding' / 'skyfall.png'
LOGO_SIZE = (192, 190)
LOGO_BACKGROUND = '#01070a'


def load_logo(master, width=120, height=88):
    """Fit the packaged image to the available space without stretching it."""
    if type(width) is not int or type(height) is not int or min(width, height) < 1:
        return None
    import math
    import tkinter as tk
    try:
        source = tk.PhotoImage(master=master, file=str(LOGO))
        if (source.width(), source.height()) != LOGO_SIZE:
            return None
        factor = max(1, math.ceil(source.width() / width), math.ceil(source.height() / height))
        return source.subsample(factor)
    except (OSError, tk.TclError):
        return None


def window_logo(window, width=48, height=48):
    """Set this window's icon without overriding the host's other windows."""
    logo = load_logo(window, width, height)
    if logo is not None:
        window.iconphoto(False, logo)
    return logo


