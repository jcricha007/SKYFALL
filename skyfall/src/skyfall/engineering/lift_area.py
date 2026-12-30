"""User-configurable lift-coefficient and wing-area constraint study.

This is Tool 2 in the Project PRISM launcher.  It evaluates the finite-wing
coefficient required to carry a selected load factor over user-defined wing
area and true-airspeed ranges.  A separate aircraft-level ``C_L,max`` and
speed-above-stall margin turn the lift equation into an explicit design-area
constraint.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from .runtime import resolve_output_path

from .aircraft_profile import load_tool_config
from .atmosphere import STANDARD_GRAVITY_M_S2, standard_atmosphere


DENSITY_MODES = ("isa_altitude", "manual_density")


@dataclass(frozen=True)
class LiftPoint:
    wing_area_m2: float
    velocity_m_s: float
    required_lift_coefficient: float


@dataclass(frozen=True)
class SpeedSummary:
    velocity_m_s: float
    dynamic_pressure_pa: float
    required_cl_at_maximum_area: float
    minimum_design_area_m2: float
    stall_speed_at_maximum_area_m_s: float
    speed_margin_at_maximum_area_percent: float
    fits_maximum_area: bool


def _finite(name: str, value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    return number


def _positive(name: str, value: Any, *, allow_zero: bool = False) -> float:
    number = _finite(name, value)
    if allow_zero and number < 0.0:
        raise ValueError(f"{name} cannot be negative.")
    if not allow_zero and number <= 0.0:
        raise ValueError(f"{name} must be greater than zero.")
    return number


def density_kg_m3(config: dict[str, Any]) -> float:
    """Resolve density from either ISA altitude or a direct user entry."""

    atmosphere = config["atmosphere"]
    mode = str(atmosphere["mode"])
    if mode == "isa_altitude":
        return standard_atmosphere(float(atmosphere["altitude_m"])).density_kg_m3
    if mode == "manual_density":
        return _positive(
            "atmosphere.manual_density_kg_m3",
            atmosphere["manual_density_kg_m3"],
        )
    raise ValueError(f"atmosphere.mode must be one of {DENSITY_MODES}.")


def dynamic_pressure_pa(air_density_kg_m3: float, velocity_m_s: float) -> float:
    density = _positive("air_density_kg_m3", air_density_kg_m3)
    velocity = _positive("velocity_m_s", velocity_m_s)
    return 0.5 * density * velocity**2


def required_lift_coefficient(
    mass_kg: float,
    air_density_kg_m3: float,
    velocity_m_s: float,
    wing_area_m2: float | np.ndarray,
    *,
    load_factor: float = 1.0,
    gravity_m_s2: float = STANDARD_GRAVITY_M_S2,
) -> float | np.ndarray:
    """Return aircraft-level C_L needed to carry ``load_factor * weight``."""

    mass = _positive("mass_kg", mass_kg)
    density = _positive("air_density_kg_m3", air_density_kg_m3)
    velocity = _positive("velocity_m_s", velocity_m_s)
    factor = _positive("load_factor", load_factor)
    gravity = _positive("gravity_m_s2", gravity_m_s2)
    area = np.asarray(wing_area_m2, dtype=float)
    if area.ndim == 0:
        _positive("wing_area_m2", float(area))
    elif not np.all(np.isfinite(area)) or np.any(area <= 0.0):
        raise ValueError("wing_area_m2 values must be finite and greater than zero.")
    answer = 2.0 * factor * mass * gravity / (density * velocity**2 * area)
    return float(answer) if answer.ndim == 0 else answer


def design_lift_coefficient_limit(
    maximum_lift_coefficient: float,
    stall_speed_margin_percent: float,
) -> float:
    """C_L limit that preserves the requested true-speed margin above stall.

    Since ``V / V_s = sqrt(C_L,max / C_L)``, a margin factor ``m`` requires
    ``C_L <= C_L,max / m²``.
    """

    cl_max = _positive("maximum_lift_coefficient", maximum_lift_coefficient)
    margin = _positive(
        "stall_speed_margin_percent",
        stall_speed_margin_percent,
        allow_zero=True,
    )
    factor = 1.0 + margin / 100.0
    return cl_max / factor**2


def minimum_wing_area_m2(
    mass_kg: float,
    air_density_kg_m3: float,
    velocity_m_s: float,
    lift_coefficient_limit: float,
    *,
    load_factor: float = 1.0,
    gravity_m_s2: float = STANDARD_GRAVITY_M_S2,
) -> float:
    cl_limit = _positive("lift_coefficient_limit", lift_coefficient_limit)
    return float(
        2.0
        * _positive("load_factor", load_factor)
        * _positive("mass_kg", mass_kg)
        * _positive("gravity_m_s2", gravity_m_s2)
        / (
            _positive("air_density_kg_m3", air_density_kg_m3)
            * _positive("velocity_m_s", velocity_m_s) ** 2
            * cl_limit
        )
    )


def stall_speed_m_s(
    mass_kg: float,
    air_density_kg_m3: float,
    wing_area_m2: float,
    maximum_lift_coefficient: float,
    *,
    load_factor: float = 1.0,
    gravity_m_s2: float = STANDARD_GRAVITY_M_S2,
) -> float:
    return math.sqrt(
        2.0
        * _positive("load_factor", load_factor)
        * _positive("mass_kg", mass_kg)
        * _positive("gravity_m_s2", gravity_m_s2)
        / (
            _positive("air_density_kg_m3", air_density_kg_m3)
            * _positive("wing_area_m2", wing_area_m2)
            * _positive("maximum_lift_coefficient", maximum_lift_coefficient)
        )
    )


def sweep_areas(config: dict[str, Any]) -> np.ndarray:
    sweep = config["sweep"]
    return np.linspace(
        float(sweep["area_minimum_m2"]),
        float(sweep["area_maximum_m2"]),
        int(sweep["area_points"]),
    )


def sweep_velocities(config: dict[str, Any]) -> np.ndarray:
    sweep = config["sweep"]
    return np.linspace(
        float(sweep["velocity_minimum_m_s"]),
        float(sweep["velocity_maximum_m_s"]),
        int(sweep["velocity_points"]),
    )


def run_sweep(config: dict[str, Any]) -> list[LiftPoint]:
    validate_config(config)
    aircraft = config["aircraft"]
    density = density_kg_m3(config)
    areas = sweep_areas(config)
    points: list[LiftPoint] = []
    for velocity in sweep_velocities(config):
        coefficients = required_lift_coefficient(
            float(aircraft["mass_kg"]),
            density,
            float(velocity),
            areas,
            load_factor=float(aircraft["load_factor"]),
        )
        for area, coefficient in zip(areas, coefficients):
            points.append(LiftPoint(float(area), float(velocity), float(coefficient)))
    return points


def summarize_speeds(config: dict[str, Any]) -> list[SpeedSummary]:
    validate_config(config)
    aircraft = config["aircraft"]
    sweep = config["sweep"]
    density = density_kg_m3(config)
    maximum_area = float(sweep["area_maximum_m2"])
    cl_max = float(aircraft["maximum_lift_coefficient"])
    load_factor = float(aircraft["load_factor"])
    cl_design = design_lift_coefficient_limit(
        cl_max, float(aircraft["stall_speed_margin_percent"])
    )
    stall = stall_speed_m_s(
        float(aircraft["mass_kg"]),
        density,
        maximum_area,
        cl_max,
        load_factor=load_factor,
    )
    rows: list[SpeedSummary] = []
    for velocity in sweep_velocities(config):
        velocity = float(velocity)
        required = float(
            required_lift_coefficient(
                float(aircraft["mass_kg"]),
                density,
                velocity,
                maximum_area,
                load_factor=load_factor,
            )
        )
        minimum_area = minimum_wing_area_m2(
            float(aircraft["mass_kg"]),
            density,
            velocity,
            cl_design,
            load_factor=load_factor,
        )
        rows.append(
            SpeedSummary(
                velocity_m_s=velocity,
                dynamic_pressure_pa=dynamic_pressure_pa(density, velocity),
                required_cl_at_maximum_area=required,
                minimum_design_area_m2=minimum_area,
                stall_speed_at_maximum_area_m_s=stall,
                speed_margin_at_maximum_area_percent=(velocity / stall - 1.0) * 100.0,
                fits_maximum_area=minimum_area <= maximum_area,
            )
        )
    return rows


def validate_config(config: dict[str, Any]) -> None:
    for section in ("aircraft", "atmosphere", "sweep", "plot", "outputs"):
        if not isinstance(config.get(section), dict):
            raise ValueError(f"Missing configuration section: {section}")

    aircraft = config["aircraft"]
    _positive("aircraft.mass_kg", aircraft["mass_kg"])
    _positive("aircraft.load_factor", aircraft["load_factor"])
    _positive(
        "aircraft.maximum_lift_coefficient",
        aircraft["maximum_lift_coefficient"],
    )
    _positive(
        "aircraft.stall_speed_margin_percent",
        aircraft["stall_speed_margin_percent"],
        allow_zero=True,
    )

    atmosphere = config["atmosphere"]
    if str(atmosphere["mode"]) not in DENSITY_MODES:
        raise ValueError(f"atmosphere.mode must be one of {DENSITY_MODES}.")
    _finite("atmosphere.altitude_m", atmosphere["altitude_m"])
    _positive(
        "atmosphere.manual_density_kg_m3",
        atmosphere["manual_density_kg_m3"],
    )
    density_kg_m3(config)

    sweep = config["sweep"]
    area_minimum = _positive("sweep.area_minimum_m2", sweep["area_minimum_m2"])
    area_maximum = _positive("sweep.area_maximum_m2", sweep["area_maximum_m2"])
    if area_maximum <= area_minimum:
        raise ValueError("sweep.area_maximum_m2 must exceed sweep.area_minimum_m2.")
    velocity_minimum = _positive(
        "sweep.velocity_minimum_m_s", sweep["velocity_minimum_m_s"]
    )
    velocity_maximum = _positive(
        "sweep.velocity_maximum_m_s", sweep["velocity_maximum_m_s"]
    )
    if velocity_maximum < velocity_minimum:
        raise ValueError(
            "sweep.velocity_maximum_m_s cannot be below sweep.velocity_minimum_m_s."
        )
    if int(sweep["area_points"]) < 2:
        raise ValueError("sweep.area_points must be at least 2.")
    if int(sweep["velocity_points"]) < 1:
        raise ValueError("sweep.velocity_points must be at least 1.")

    plot = config["plot"]
    if not isinstance(plot["automatic_cl_limits"], bool):
        raise ValueError("plot.automatic_cl_limits must be true or false.")
    lower = _positive("plot.cl_minimum", plot["cl_minimum"], allow_zero=True)
    upper = _positive("plot.cl_maximum", plot["cl_maximum"])
    if upper <= lower:
        raise ValueError("plot.cl_maximum must exceed plot.cl_minimum.")
    if not str(config["outputs"].get("directory", "")).strip():
        raise ValueError("outputs.directory is required.")


def load_config(path: Path) -> dict[str, Any]:
    config = load_tool_config(path, "lift_area")
    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a mapping.")
    validate_config(config)
    return config


def resolve_output_directory(config: dict[str, Any], config_path: Path) -> Path:
    return resolve_output_path(config["outputs"]["directory"], config_path)


def build_report(config: dict[str, Any]) -> str:
    validate_config(config)
    aircraft = config["aircraft"]
    atmosphere = config["atmosphere"]
    density = density_kg_m3(config)
    cl_design = design_lift_coefficient_limit(
        float(aircraft["maximum_lift_coefficient"]),
        float(aircraft["stall_speed_margin_percent"]),
    )
    source = (
        f"ISA at {float(atmosphere['altitude_m']):.0f} m"
        if atmosphere["mode"] == "isa_altitude"
        else "manual density"
    )
    lines = [
        "=" * 76,
        "  LIFT & WING AREA CONSTRAINT STUDY",
        "=" * 76,
        "",
        "── INPUTS ─────────────────────────────────────────────────────────────",
        f"  All-up mass                  : {float(aircraft['mass_kg']):.3f} kg",
        f"  Standard weight              : {float(aircraft['mass_kg']) * STANDARD_GRAVITY_M_S2:.2f} N",
        f"  Design load factor, n        : {float(aircraft['load_factor']):.3f}",
        f"  Aircraft C_L,max             : {float(aircraft['maximum_lift_coefficient']):.3f}",
        f"  Required speed margin        : {float(aircraft['stall_speed_margin_percent']):.1f}%",
        f"  Design C_L limit             : {cl_design:.3f}",
        f"  Atmosphere                   : {source}",
        f"  Air density                  : {density:.5f} kg/m³",
        f"  Wing-area range              : {float(config['sweep']['area_minimum_m2']):.4f}"
        f" to {float(config['sweep']['area_maximum_m2']):.4f} m²",
        "",
        "── SPEED CONSTRAINTS ──────────────────────────────────────────────────",
        "  V [m/s]   q [Pa]   C_L @ Smax   S_design [m²]   V/Vs margin   Result",
    ]
    for row in summarize_speeds(config):
        result = "PASS" if row.fits_maximum_area else "FAIL"
        lines.append(
            f"  {row.velocity_m_s:7.2f}  {row.dynamic_pressure_pa:7.1f}"
            f"     {row.required_cl_at_maximum_area:7.3f}"
            f"        {row.minimum_design_area_m2:8.4f}"
            f"       {row.speed_margin_at_maximum_area_percent:7.1f}%   {result}"
        )
    lines += [
        "",
        "The design area includes the requested load factor and speed-above-stall",
        "margin. C_L,max is an aircraft-level input; the tool does not predict it.",
        "True airspeed and incompressible steady lift are assumed.",
        "=" * 76,
    ]
    return "\n".join(lines)


def write_csv(points: list[LiftPoint], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("wing_area_m2,velocity_m_s,required_lift_coefficient\n")
        for point in points:
            stream.write(
                f"{point.wing_area_m2:.8f},{point.velocity_m_s:.8f},"
                f"{point.required_lift_coefficient:.8f}\n"
            )


def draw_plot(config: dict[str, Any], axes: Any) -> None:
    validate_config(config)
    aircraft = config["aircraft"]
    density = density_kg_m3(config)
    areas = sweep_areas(config)
    all_coefficients: list[float] = []
    for velocity in sweep_velocities(config):
        coefficients = required_lift_coefficient(
            float(aircraft["mass_kg"]),
            density,
            float(velocity),
            areas,
            load_factor=float(aircraft["load_factor"]),
        )
        all_coefficients.extend(float(value) for value in coefficients)
        axes.plot(areas, coefficients, linewidth=2, label=f"{float(velocity):g} m/s")

    cl_max = float(aircraft["maximum_lift_coefficient"])
    cl_design = design_lift_coefficient_limit(
        cl_max, float(aircraft["stall_speed_margin_percent"])
    )
    axes.axhline(cl_max, color="#17253C", linestyle="--", label=f"C_L,max = {cl_max:.2f}")
    axes.axhline(
        cl_design,
        color="#506B8B",
        linestyle=":",
        linewidth=2,
        label=f"Design limit = {cl_design:.2f}",
    )
    axes.axhspan(0.0, cl_design, color="#506B8B", alpha=0.08)
    axes.set_title("Required aircraft lift coefficient versus total wing area")
    axes.set_xlabel("Total wing area, S [m²]")
    axes.set_ylabel("Required aircraft lift coefficient, C_L")
    axes.set_xlim(float(areas[0]), float(areas[-1]))
    if bool(config["plot"]["automatic_cl_limits"]):
        upper = max(max(all_coefficients), cl_max) * 1.05
        axes.set_ylim(0.0, upper)
    else:
        axes.set_ylim(
            float(config["plot"]["cl_minimum"]),
            float(config["plot"]["cl_maximum"]),
        )
    axes.grid(True, linestyle="--", alpha=0.55)
    axes.legend(ncols=2, fontsize=9)


def write_plot(config: dict[str, Any], path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path.parent.mkdir(parents=True, exist_ok=True)
    figure, axes = plt.subplots(figsize=(10, 6))
    draw_plot(config, axes)
    figure.tight_layout()
    figure.savefig(path, dpi=160)
    plt.close(figure)


def chart_subtitle(config: dict[str, Any]) -> str:
    """One line of provenance for the interactive chart header."""

    aircraft = config["aircraft"]
    atmosphere = config["atmosphere"]
    source = (
        f"ISA {float(atmosphere['altitude_m']):.0f} m"
        if atmosphere["mode"] == "isa_altitude"
        else "manual density"
    )
    return (
        f"{float(aircraft['mass_kg']):g} kg at n = {float(aircraft['load_factor']):g}"
        f" · {source}, ρ = {density_kg_m3(config):.5f} kg/m³"
        f" · C_L,max = {float(aircraft['maximum_lift_coefficient']):g}"
    )


def write_interactive_chart(config: dict[str, Any], path: Path) -> Path:
    """Write the same chart as a hover-readable standalone HTML page."""

    from .interactive_chart import render_interactive_html

    return render_interactive_html(
        lambda axes: draw_plot(config, axes),
        path,
        subtitle=chart_subtitle(config),
    )


def run(config_path: Path) -> Path:
    config = load_config(config_path)
    output = resolve_output_directory(config, config_path)
    output.mkdir(parents=True, exist_ok=True)
    points = run_sweep(config)
    write_csv(points, output / "lift_area_sweep.csv")
    (output / "lift_area_report.txt").write_text(
        build_report(config) + "\n", encoding="utf-8"
    )
    if bool(config["outputs"].get("write_plot", True)):
        write_plot(config, output / "required_cl_vs_area.png")
    if bool(config["outputs"].get("write_interactive_chart", True)):
        write_interactive_chart(config, output / "required_cl_vs_area.html")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    args = parser.parse_args(argv)
    output = run(args.config)
    print(build_report(load_config(args.config)))
    print(f"\nResults: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

