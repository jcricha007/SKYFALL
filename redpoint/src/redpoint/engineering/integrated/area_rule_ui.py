"""Tk window for geometry-based transonic and supersonic area-rule screening."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Mapping

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure

from .area_rule import (
    AreaRuleAnalysis,
    analyze_area_rule,
    write_area_rule_csv,
    write_area_rule_json,
)
from .geometry import build_aircraft_geometry


class AreaRuleWindow:
    """Interactive area-distribution plot tied to one workflow project snapshot."""

    def __init__(self, master: tk.Misc, project: Mapping[str, Any]) -> None:
        self.project = deepcopy(dict(project))
        self.window = tk.Toplevel(master)
        self.window.title("REDPOINT — Area Rule")
        self.window.geometry("980x720")
        self.mach = tk.StringVar(
            value=str(self.project.get("flight_condition", {}).get("mach", 1.2))
        )
        self.station_count = tk.StringVar(value="81")
        self.azimuth_count = tk.StringVar(value="8")
        self.summary = tk.StringVar(value="Ready to analyze external geometry")
        self.analysis: AreaRuleAnalysis | None = None

        controls = ttk.Frame(self.window, padding=(10, 8))
        controls.pack(fill="x")
        ttk.Label(controls, text="Mach:").pack(side="left")
        ttk.Entry(controls, textvariable=self.mach, width=8).pack(side="left", padx=(4, 12))
        ttk.Label(controls, text="Stations:").pack(side="left")
        ttk.Entry(controls, textvariable=self.station_count, width=7).pack(
            side="left", padx=(4, 12)
        )
        ttk.Label(controls, text="Mach-plane azimuths:").pack(side="left")
        ttk.Entry(controls, textvariable=self.azimuth_count, width=7).pack(
            side="left", padx=(4, 12)
        )
        ttk.Button(controls, text="Analyze", command=self.analyze).pack(side="left")
        self.export_button = ttk.Button(
            controls,
            text="Export CSV + JSON",
            command=self.export,
            state="disabled",
        )
        self.export_button.pack(side="left", padx=(8, 0))

        ttk.Label(
            self.window,
            textvariable=self.summary,
            padding=(10, 0, 10, 5),
            foreground="#444444",
        ).pack(fill="x")
        self.figure = Figure(figsize=(8.8, 6.0), dpi=100, constrained_layout=True)
        self.area_axes = self.figure.add_subplot(211)
        self.residual_axes = self.figure.add_subplot(212, sharex=self.area_axes)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self.window)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        toolbar = NavigationToolbar2Tk(self.canvas, self.window, pack_toolbar=False)
        toolbar.update()
        toolbar.pack(fill="x")
        self.window.after_idle(self.analyze)

    def analyze(self) -> None:
        try:
            mach = float(self.mach.get())
            station_count = int(self.station_count.get())
            azimuth_count = int(self.azimuth_count.get())
            self.summary.set("Analyzing external cross-sectional area…")
            self.window.update_idletasks()
            model = build_aircraft_geometry(self.project)
            self.analysis = analyze_area_rule(
                model,
                mach=mach,
                station_count=station_count,
                azimuth_count=azimuth_count,
            )
            self._draw()
            self.export_button.configure(state="normal")
        except Exception as exc:
            self.analysis = None
            self.export_button.configure(state="disabled")
            self.summary.set(f"Area-rule analysis unavailable: {exc}")
            messagebox.showerror("Area-rule analysis failed", str(exc), parent=self.window)

    def _draw(self) -> None:
        assert self.analysis is not None
        analysis = self.analysis
        self.area_axes.clear()
        self.residual_axes.clear()
        normal = analysis.normal_distribution
        self.area_axes.plot(
            normal.normalized_position,
            normal.total_area_m2,
            color="#777777",
            linestyle=":",
            linewidth=1.4,
            label="Normal sections",
        )
        if analysis.mach_distributions:
            for distribution in analysis.mach_distributions:
                self.area_axes.plot(
                    distribution.normalized_position,
                    distribution.total_area_m2,
                    color="#9ecae1",
                    linewidth=0.8,
                    alpha=0.70,
                )
        governing = analysis.governing_distribution
        self.area_axes.plot(
            governing.normalized_position,
            governing.total_area_m2,
            color="#1f77b4",
            linewidth=2.0,
            label="Governing distribution",
        )
        self.area_axes.plot(
            governing.normalized_position,
            governing.target_area_m2,
            color="#d62728",
            linestyle="--",
            linewidth=1.7,
            label="Equal-volume Sears–Haack target",
        )
        self.area_axes.set_ylabel("Cross-sectional area [m²]")
        self.area_axes.grid(True, alpha=0.25)
        self.area_axes.legend(loc="best")
        residual = [
            actual - target
            for actual, target in zip(
                governing.total_area_m2,
                governing.target_area_m2,
            )
        ]
        self.residual_axes.axhline(0.0, color="#333333", linewidth=0.8)
        self.residual_axes.plot(
            governing.normalized_position,
            residual,
            color="#9467bd",
            linewidth=1.5,
        )
        self.residual_axes.fill_between(
            governing.normalized_position,
            residual,
            0.0,
            where=[value >= 0.0 for value in residual],
            color="#ef8a62",
            alpha=0.35,
            label="Remove area",
        )
        self.residual_axes.fill_between(
            governing.normalized_position,
            residual,
            0.0,
            where=[value < 0.0 for value in residual],
            color="#67a9cf",
            alpha=0.35,
            label="Add area",
        )
        self.residual_axes.set_xlabel("Normalized longitudinal position")
        self.residual_axes.set_ylabel("Actual − target [m²]")
        self.residual_axes.grid(True, alpha=0.25)
        self.residual_axes.legend(loc="best")
        if analysis.mach_angle_deg is None:
            detail = "normal-plane transonic screening"
        else:
            detail = (
                f"Mach angle {analysis.mach_angle_deg:.2f}°; governing azimuth "
                f"{governing.azimuth_deg:.1f}°"
            )
        self.summary.set(
            f"Area-rule quality {analysis.quality_score:.1f}/100 — {detail}. "
            "Screening metric only; validate wave drag with CFD."
        )
        self.canvas.draw_idle()

    def export(self) -> None:
        if self.analysis is None:
            return
        selected = filedialog.askdirectory(
            title="Choose area-rule export directory",
            parent=self.window,
        )
        if not selected:
            return
        try:
            directory = Path(selected).resolve()
            outputs = (
                write_area_rule_csv(self.analysis, directory / "area_rule_distribution.csv"),
                write_area_rule_json(self.analysis, directory / "area_rule_analysis.json"),
            )
            messagebox.showinfo(
                "Area-rule export complete",
                "Created:\n" + "\n".join(path.name for path in outputs),
                parent=self.window,
            )
        except Exception as exc:
            messagebox.showerror("Area-rule export failed", str(exc), parent=self.window)


def open_area_rule_window(master: tk.Misc, project: Mapping[str, Any]) -> AreaRuleWindow:
    return AreaRuleWindow(master, project)

