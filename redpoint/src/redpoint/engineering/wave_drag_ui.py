"""Interactive volume wave-drag screening of a captured draft aircraft."""
from concurrent.futures import Future
from copy import deepcopy
from threading import Thread
import tkinter as tk
from tkinter import filedialog, ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from .wave_drag import BACKENDS, LIMITS, capture_geometry, compare, save_report


class WaveDragWindow:
    def __init__(self, parent, project):
        self.project = deepcopy(project)
        self.geometry = None
        self.report = None
        self.window = tk.Toplevel(parent)
        self.window.title("REDPOINT — Volume wave drag")
        self.window.geometry("860x640")
        self.pending = None
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        controls = ttk.Frame(self.window, padding=8)
        controls.pack(fill="x")
        self.provider = tk.StringVar(self.window, "Both")
        self.factor = tk.StringVar(self.window, "1.0")
        self.critical = tk.StringVar(self.window, "0.82")
        self.inputs = []
        for label, variable in (("Models", self.provider), ("Volume factor", self.factor),
                                ("Critical Mach (AeroSandbox)", self.critical)):
            ttk.Label(controls, text=label).pack(side="left", padx=(6, 2))
            if variable is self.provider:
                widget = ttk.Combobox(controls, width=12, textvariable=variable,
                                      values=("Both", *BACKENDS), state="readonly")
            else:
                widget = ttk.Entry(controls, width=6, textvariable=variable)
            widget.pack(side="left")
            self.inputs.append(widget)
            variable.trace_add("write", self.invalidate)
        self.run_button = ttk.Button(controls, text="Run sweep", command=self.run)
        self.run_button.pack(side="left", padx=6)
        self.export_button = ttk.Button(controls, text="Save JSON…", state="disabled", command=self.export)
        self.export_button.pack(side="left")
        self.status = tk.StringVar(self.window, "Captured current design. Run a sweep to compare estimates.")
        ttk.Label(self.window, textvariable=self.status, wraplength=800, padding=8).pack(fill="x")
        figure = Figure(figsize=(7.5, 4), constrained_layout=True)
        self.axes = figure.subplots()
        self.canvas = FigureCanvasTkAgg(figure, master=self.window)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        ttk.Label(self.window, text=LIMITS, wraplength=800, padding=8).pack(fill="x")
        self.draw()

    def draw(self):
        self.axes.clear()
        if self.report:
            for row in self.report["curves"]:
                self.axes.plot(row["mach"], row["drag_area_m2"], label=row["backend"])
            self.axes.legend()
        self.axes.set(xlabel="Mach", ylabel="Volume wave drag area D/q [m²]", xlim=(.6, 2))
        self.axes.grid(alpha=.25)
        self.canvas.draw_idle()

    def invalidate(self, *_):
        self.report = None
        self.export_button.configure(state="disabled")
        self.status.set("Settings changed. Run the sweep to update the curves.")
        self.draw()

    def run(self):
        self.invalidate()
        try:
            factor = float(self.factor.get())
            critical = float(self.critical.get())
        except ValueError:
            self.status.set("Enter numeric values for the volume factor and critical Mach.")
            return
        providers = BACKENDS if self.provider.get() == "Both" else (self.provider.get(),)
        for widget in (*self.inputs, self.run_button):
            widget.configure(state="disabled")
        self.status.set("Evaluating captured aircraft geometry and running selected models…")
        future = Future()

        def evaluate():
            try:
                geometry = self.geometry or capture_geometry(self.project)
                report = compare(geometry, volume_factor=factor, critical_mach=critical, backends=providers)
                future.set_result((geometry, report))
            except Exception as exc:
                future.set_exception(exc)

        def finish():
            if not future.done():
                self.pending = self.window.after(100, finish)
                return
            self.pending = None
            for widget in (*self.inputs, self.run_button):
                widget.configure(state="normal")
            self.inputs[0].configure(state="readonly")
            try:
                self.geometry, self.report = future.result()
            except Exception as exc:
                self.status.set(str(exc))
                return
            self.draw()
            g = self.geometry
            self.status.set(f"{g['aircraft']}  |  Length {g['external_length_m']:.3f} m  |  "
                            f"Max normal area {g['maximum_normal_area_m2']:.4g} m²  |  "
                            f"Exposed wing area {g['reference_area_m2']:.4g} m²  |  "
                            f"Equivalent LE sweep {g['equivalent_le_sweep_deg']:.1f}°")
            self.export_button.configure(state="normal")

        Thread(target=evaluate, daemon=True).start()
        self.pending = self.window.after(100, finish)

    def close(self):
        if self.pending is not None:
            self.window.after_cancel(self.pending)
        self.window.destroy()

    def export(self):
        if self.report is None:
            return
        filename = filedialog.asksaveasfilename(parent=self.window, defaultextension=".json",
                                                initialfile="volume-wave-drag.json")
        if filename:
            try:
                save_report(self.report, filename)
                self.status.set(f"Saved {filename}")
            except OSError as exc:
                self.status.set(f"Could not save report: {exc}")
