"""Application-owned approved identity; no SKYFALL runtime dependency."""
from pathlib import Path

BACKGROUND = '#141619'
PANEL = '#202328'
INSET = '#191c20'
TEXT = '#eceff2'
MUTED = '#b8bec6'
ACCENT = '#c6d0dc'
SELECTED = '#414c5a'
BORDER = '#555555'
LOGO = Path(__file__).parent / 'resources' / 'branding' / 'redpoint.png'
LOGO_SIZE = (295, 90)


def load_logo(master, width=120, height=88):
    """No dependency on SKYFALL, global image cache, or project asset paths."""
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


