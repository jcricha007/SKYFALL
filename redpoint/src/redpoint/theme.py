"""Shared REDPOINT desktop palette and native ttk components."""
import tkinter as tk
import sys
from tkinter import font as tkfont
from tkinter import ttk

BG, PANEL, INSET = "#101010", "#202020", "#161616"
TEXT, MUTED, RED, TEAL = "#eeeeee", "#b7b7b7", "#ff6b66", "#d1d1d1"
LINE = "#404040"
FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"


def apply_theme(root):
    root.configure(bg=BG)
    tkfont.nametofont("TkDefaultFont", root=root).configure(family=FONT, size=10)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=(FONT, 10), background=BG, foreground=TEXT)
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=PANEL)
    style.configure("TLabel", background=BG, foreground=TEXT)
    style.configure("Muted.TLabel", foreground=MUTED)
    style.configure("Card.TLabel", background=PANEL)
    style.configure("CardMuted.TLabel", background=PANEL, foreground=MUTED)
    style.configure("Title.TLabel", font=(FONT, 23, "bold"))
    style.configure("Section.TLabel", font=(FONT, 12, "bold"))
    style.configure("TButton", background=PANEL, foreground=TEXT, padding=(13, 9), borderwidth=0)
    style.map("TButton", background=[("active", "#363636"), ("disabled", INSET)],
              foreground=[("disabled", "#979797")])
    style.configure("Accent.TButton", background=RED, foreground="#101010", font=(FONT, 10, "bold"))
    style.map("Accent.TButton", background=[("active", "#ff9994"), ("disabled", "#4e3939")])
    style.configure("Nav.TButton", anchor="w", padding=(18, 14), background=BG)
    style.configure("Selected.Nav.TButton", background="#472323", foreground=TEAL)
    style.configure("TEntry", fieldbackground=INSET, foreground=TEXT, insertcolor=TEXT,
                    bordercolor=LINE, lightcolor=LINE, darkcolor=LINE, padding=7)
    style.configure("TCombobox", fieldbackground=INSET, foreground=TEXT, background=PANEL, padding=6,
                    arrowcolor=MUTED, bordercolor=LINE)
    style.map("TCombobox", fieldbackground=[("readonly", INSET)], foreground=[("readonly", TEXT)])
    style.configure("TSpinbox", fieldbackground=INSET, foreground=TEXT, arrowsize=14)
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(16, 9))
    style.map("TNotebook.Tab", background=[("selected", "#472323")], foreground=[("selected", TEXT)])
    style.configure("TLabelframe", background=BG, bordercolor=LINE)
    style.configure("TLabelframe.Label", foreground=TEAL, background=BG)
    style.configure("Treeview", background=INSET, fieldbackground=INSET, foreground=TEXT,
                    rowheight=32, borderwidth=0)
    style.map("Treeview", background=[("selected", "#642c2c")], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background=PANEL, foreground=MUTED, padding=8)
    style.configure("TCheckbutton", background=BG, foreground=TEXT)
    style.map("TCheckbutton", background=[("active", BG)])
    style.configure("TRadiobutton", background=BG, foreground=TEXT)
    style.configure("TSeparator", background=LINE)
    style.configure("Vertical.TScrollbar", background=PANEL, troughcolor=INSET,
                    bordercolor=BG, lightcolor=LINE, darkcolor=LINE, arrowcolor=MUTED, arrowsize=12)
    style.configure("Horizontal.TScrollbar", background=PANEL, troughcolor=INSET,
                    bordercolor=BG, lightcolor=LINE, darkcolor=LINE, arrowcolor=MUTED, arrowsize=12)
    style.configure("Horizontal.TScale", background=BG, troughcolor=INSET, bordercolor=LINE,
                    lightcolor=TEAL, darkcolor=TEAL)
    root.option_add("*TCombobox*Listbox.background", INSET)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*Text.background", INSET)
    root.option_add("*Text.foreground", TEXT)
    root.option_add("*Text.insertBackground", TEAL)
    root.option_add("*Text.selectBackground", "#642c2c")
    return style


def text_area(parent, **kwargs):
    options = dict(bg=INSET, fg=TEXT, insertbackground=TEAL,
                   selectbackground="#642c2c", highlightthickness=1,
                   highlightbackground=LINE, relief="flat", padx=14, pady=12)
    options.update(kwargs)
    return tk.Text(parent, **options)
