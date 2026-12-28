"""Small lifecycle controller for REDPOINT's optional browser reference mode."""
from tkinter import messagebox, filedialog
import webbrowser

from .cayley_lab import CayleyLab


class CayleyController:
    def __init__(self, root):
        self.root = root
        self.lab = None
        self.headless = None

    def open(self):
        """The desktop launcher always chooses offline; online is an explicit CLI opt-in."""
        try:
            if self.lab is None:
                self.lab = CayleyLab()
            url = self.lab.start()
            if not webbrowser.open(url):
                messagebox.showinfo("Cayley reference lab", f"Open this local address in your browser:\n{url}", parent=self.root)
        except (OSError, ValueError, KeyError) as exc:
            self.close()
            messagebox.showerror("Cayley reference lab", str(exc), parent=self.root)

    def open_headless(self):
        """One separate source-flight controller; never change native aircraft."""
        from .cayley_headless_ui import HeadlessWindow
        if self.headless is not None and not self.headless.closed:
            self.headless.window.lift()
            self.headless.window.focus_force()
            return
        self.headless = HeadlessWindow(self.root)

    def import_recording(self):
        """Explicit reference import only; never launch a native viewer or flight."""
        from .cayley_bridge import import_recording, load
        source = filedialog.askopenfilename(parent=self.root, title="Choose Cayley reference recording",
                                          filetypes=[("JSON recording", "*.json")])
        if not source:
            return
        try:
            load(source)  # Reject malformed input before asking for a destination.
            destination = filedialog.asksaveasfilename(parent=self.root,
                title="Name a NEW reference review folder", initialfile="cayley-reference-review")
            if not destination:
                return
            receipt = import_recording(source, destination)
            messagebox.showinfo("Cayley reference imported",
                f"{receipt['samples']} samples, {receipt['duration_s']:.1f} seconds.\n"
                f"Reference files saved in {destination}\n"
                "Separate Cayley physics, not native engineering evidence.\n"
                "poses.jsonl is available for pose review; no native viewer was launched.", parent=self.root)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            messagebox.showerror("Cayley reference import", str(exc), parent=self.root)

    def close(self):
        if self.headless is not None:
            self.headless.close()
            self.headless = None
        if self.lab is not None:
            self.lab.close()
            self.lab = None
