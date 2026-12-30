"""A bounded-height native controls column; wheel bindings stay scoped to it."""
from .branding import BACKGROUND
import tkinter as tk
from tkinter import ttk


class ScrollPanel(ttk.Frame):
    def __init__(self,parent,*,width=300):
        super().__init__(parent)
        self.canvas=tk.Canvas(self,width=width,height=200,highlightthickness=0,background=BACKGROUND)
        bar=ttk.Scrollbar(self,orient='vertical',command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set);bar.pack(side='right',fill='y');self.canvas.pack(side='left',fill='both',expand=True)
        self.body=ttk.Frame(self.canvas);self.window=self.canvas.create_window(0,0,anchor='nw',window=self.body)
        self.body.bind('<Configure>',lambda _:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(self.window,width=e.width))
        self.top = self.winfo_toplevel()
        self._wheel_remainder = 0
        self._wheel_quantum = 1 if self.tk.call("tk", "windowingsystem") == "aqua" else 120
        self.wheel_bindings = [("<MouseWheel>", self.top.bind("<MouseWheel>", self.wheel, add="+"))]
        if self.tk.call("tk", "windowingsystem") == "x11":
            for sequence in ("<Button-4>", "<Button-5>"):
                self.wheel_bindings.append((sequence, self.top.bind(sequence, self.wheel, add="+")))
        self.bind('<Destroy>',self.destroyed,add='+')

    def wheel(self,event):
        widget=event.widget
        while widget is not None:
            if widget is self:
                button = getattr(event, "num", None)
                if button in (4, 5):
                    units = -1 if button == 4 else 1
                else:
                    delta = int(event.delta)
                    if not delta:
                        return None
                    if self._wheel_remainder * delta < 0:
                        self._wheel_remainder = 0
                    total = self._wheel_remainder + delta
                    magnitude, remainder = divmod(abs(total), self._wheel_quantum)
                    direction = -1 if total < 0 else 1
                    self._wheel_remainder = direction * remainder
                    units = -direction * magnitude
                if units:
                    self.canvas.yview_scroll(units, "units")
                return "break"
            widget=getattr(widget,'master',None)

    def destroyed(self,event):
        if event.widget is not self:
            return
        bindings, self.wheel_bindings = self.wheel_bindings, []
        for sequence, token in bindings:
            try:
                self.top.unbind(sequence, token)
            except tk.TclError:
                pass  # The containing Tk window may already be tearing down.
