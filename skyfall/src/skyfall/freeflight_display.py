"""Live input display, with raw-axis diagnostics before the mapping is known."""
import tkinter as tk

from .branding import ACCENT, ACTION, BORDER, INSET, MUTED, NAVY, TEXT
from .theme import FONT


class StickDisplay(tk.Canvas):
    def __init__(self, master):
        super().__init__(master, height=176, width=200, bg=INSET, bd=0,
                         highlightthickness=1, highlightbackground=BORDER, takefocus=True)
        self.previous = None

    def display(self, sticks, target, raw, axes):
        width, height = self.winfo_width(), self.winfo_height()
        state = width, height, sticks, target, tuple((a, raw[a]) for a in axes) if raw else ()
        if width < 100 or self.previous == state:
            return
        self.previous = state
        self.delete("all")

        def label(x, y, text, ink=MUTED, anchor="center", bold=False):
            self.create_text(x, y, text=text, fill=ink, anchor=anchor,
                             font=(FONT, 8, "bold" if bold else "normal"))

        if raw and sticks is None:
            label(14, 19, "USB AXES   /   RAW TRAVEL", ACCENT, "w", True)
            for i, axis in enumerate(axes):
                y = 37 + (height-45)*(i+.5)/len(axes)
                label(14, y, axis.upper(), TEXT, "w", True)
                self.create_line(45, y, width-82, y, width=7, fill=BORDER)
                x = 45 + (width-127)*raw[axis]/65535
                self.create_line(45, y, x, y, width=7, fill=ACCENT)
                label(width-14, y, str(raw[axis]), TEXT, "e")
            return

        self.create_line(width/2, 10, width/2, height-10, fill=BORDER)
        r = min((height-70)/2, width*.17)
        for n, (left, up) in enumerate((("yaw", "throttle"), ("roll", "pitch"))):
            x, y = width*(.25 if n == 0 else .75), height/2
            label(x, 16, left.upper()+"   /   "+up.upper(), ACCENT, bold=True)
            self.create_oval(x-r,y-r,x+r,y+r,fill=NAVY,outline=BORDER,width=2)
            self.create_oval(x-r*.52,y-r*.52,x+r*.52,y+r*.52,outline=ACTION)
            self.create_line(x-r-5,y,x+r+5,y,fill=BORDER)
            self.create_line(x,y-r-5,x,y+r+5,fill=BORDER)
            if n == 0 and target is not None:
                y0 = y+r*(1-2*target)
                self.create_line(x-r-7,y0,x+r+7,y0,fill=ACCENT,dash=(4,3))
            if sticks is None:
                label(x, height-16, "NO INPUT")
                continue
            a, b = getattr(sticks, left), getattr(sticks, up)
            px, py = x+r*a, y-r*(2*b-1 if n == 0 else b)
            self.create_line(x,y,px,py,fill=ACCENT,width=2)
            self.create_oval(px-6,py-6,px+6,py+6,fill=TEXT,outline=INSET,width=2)
            value = f"{b:.0%}" if n == 0 else f"{b:+.0%}"
            label(x, height-16, f"{a:+.0%}    /    {value}", TEXT, bold=True)
