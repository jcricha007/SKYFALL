"""Native desktop styles shared by SKYFALL and its embedded tools."""
import tkinter as tk
import sys
from tkinter import font as tkfont
from tkinter import ttk

from .branding import (BACKGROUND as BG, PANEL, INSET, TEXT, MUTED, ACCENT, SELECTED,
                       BORDER as LINE, NAVY, ACTION, ACTION_HOVER, HOVER, DISABLED)

FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"


def apply_theme(root):
    root.configure(bg=BG)
    tkfont.nametofont("TkDefaultFont", root=root).configure(family=FONT, size=10)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=(FONT, 10), background=BG, foreground=TEXT, bordercolor=LINE,
                    lightcolor=LINE, darkcolor=LINE, focuscolor=ACCENT, troughcolor=INSET,
                    selectbackground=SELECTED, selectforeground=TEXT)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=PANEL)
    style.configure("Header.TFrame", background=NAVY)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Card.TLabel", background=PANEL)
    style.configure("CardMuted.TLabel", background=PANEL, foreground=MUTED)
    style.configure("Header.TLabel", background=NAVY, foreground=TEXT)
    style.configure("HeaderMuted.TLabel", background=NAVY, foreground=ACCENT)
    style.configure("Title.TLabel", font=(FONT, 21, "bold"))
    style.configure("Section.TLabel", font=(FONT, 12, "bold"))
    style.configure("Step.TLabel", foreground=ACCENT, font=(FONT, 10, "bold"))
    for name in ("TButton", "TMenubutton"):
        style.configure(name, background=PANEL, foreground=TEXT, padding=(13, 9),
                        borderwidth=0, arrowcolor=TEXT)
        style.map(name, background=[("disabled", INSET), ("pressed", SELECTED), ("active", HOVER)],
                  foreground=[("disabled", DISABLED)], focuscolor=[("focus", ACCENT)])
    for name in ("Accent.TButton", "Selected.Nav.TButton"):
        style.configure(name, background=ACTION, foreground=TEXT, font=(FONT, 10, "bold"))
        style.map(name, background=[("disabled", PANEL), ("pressed", NAVY), ("active", ACTION_HOVER)],
                  foreground=[("disabled", DISABLED)])
    style.configure("Nav.TButton", anchor="w", padding=(12, 12), background=BG)
    style.configure("Header.TButton", background=SELECTED, padding=(13, 8))
    style.configure("Header.TMenubutton", background=SELECTED, padding=(12, 8))
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, fieldbackground=INSET, foreground=TEXT, insertcolor=TEXT,
                        background=PANEL, padding=6, arrowsize=14, arrowcolor=MUTED)
        style.map(name, fieldbackground=[("disabled", BG), ("readonly", INSET)],
                  foreground=[("disabled", DISABLED), ("readonly", TEXT)],
                  bordercolor=[("focus", ACCENT), ("active", MUTED)],
                  background=[("active", HOVER)], arrowcolor=[("active", TEXT)])
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(13, 9))
    style.map("TNotebook.Tab", background=[("selected", SELECTED), ("active", HOVER)],
              foreground=[("selected", TEXT), ("active", TEXT)])
    style.configure("TLabelframe", background=BG, bordercolor=LINE)
    style.configure("TLabelframe.Label", foreground=ACCENT, background=BG)
    style.configure("Treeview", background=INSET, fieldbackground=INSET, foreground=TEXT,
                    rowheight=30, borderwidth=0)
    style.map("Treeview", background=[("selected", SELECTED)], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background=NAVY, foreground=TEXT, padding=8,
                    font=(FONT, 9, "bold"))
    style.map("Treeview.Heading", background=[("active", SELECTED)])
    for name in ("TCheckbutton", "TRadiobutton"):
        style.configure(name, background=BG, foreground=TEXT, indicatorbackground=INSET,
                        indicatorforeground=TEXT, indicatormargin=(0, 2, 7, 2))
        style.map(name, background=[("active", BG)], foreground=[("disabled", DISABLED)],
                  indicatorbackground=[("disabled", PANEL), ("selected", ACTION), ("active", HOVER)])
    style.configure("TSeparator", background=LINE)
    for orientation in ("Vertical", "Horizontal"):
        style.configure(orientation+".TScrollbar", background=PANEL, troughcolor=INSET,
                        bordercolor=BG, arrowcolor=MUTED, arrowsize=12)
        style.map(orientation+".TScrollbar", background=[("active", HOVER), ("pressed", SELECTED)])
        style.configure(orientation+".TScale", background=HOVER, troughcolor=INSET)
        style.configure(orientation+".TProgressbar", background=ACTION_HOVER, troughcolor=INSET)
    for widget in ("Text", "Listbox", "Menu"):
        for option, color in (("background", INSET), ("foreground", TEXT), ("selectBackground", SELECTED),
                              ("selectForeground", TEXT), ("activeBackground", SELECTED),
                              ("activeForeground", TEXT), ("disabledForeground", DISABLED)):
            root.option_add(f"*{widget}.{option}", color)
    root.option_add("*Text.insertBackground", TEXT)
    root.option_add("*Canvas.background", INSET)
    root.option_add("*Toplevel.background", BG)
    return style


def text_area(parent, **kwargs):
    options = dict(bg=INSET, fg=TEXT, insertbackground=TEXT, selectforeground=TEXT,
                   selectbackground=SELECTED, highlightthickness=1,
                   highlightbackground=LINE, highlightcolor=ACCENT, relief="flat", padx=14, pady=12)
    options.update(kwargs)
    return tk.Text(parent, **options)
