"""Run the Project PRISM competition-aircraft transonic screening sweep."""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import yaml

from .aircraft_profile import load_tool_config
from .aerodynamics import drag_breakdown, required_net_thrust_n
from .atmosphere import standard_atmosphere
from .runtime import CONFIG_ROOT, resolve_output_path


@dataclass(frozen=True)
class AnalysisPoint:
    altitude_m: float
    mach: float
    true_airspeed_m_s: float
    temperature_k: float
    pressure_pa: float
    density_kg_m3: float
    speed_of_sound_m_s: float
    dynamic_pressure_pa: float
    lift_coefficient: float
    zero_lift_drag_coefficient: float
    induced_drag_coefficient: float
    wave_drag_coefficient: float
    total_drag_coefficient: float
    zero_lift_drag_n: float
    induced_drag_n: float
    wave_drag_n: float
    total_drag_n: float
    required_net_thrust_n: float


def load_config(path: Path) -> dict[str, Any]:
    """Load and minimally validate a YAML analysis configuration."""

    config = load_tool_config(path, "transonic_sizing")

    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a mapping.")

    for section in ("aircraft", "analysis", "aerodynamics", "outputs"):
        if section not in config or not isinstance(config[section], dict):
            raise ValueError(f"Missing configuration section: {section}")

    wave_drag = config["aerodynamics"].get("wave_drag")
    if not isinstance(wave_drag, dict):
        raise ValueError("aerodynamics.wave_drag must be a mapping.")

    return config


def run_sweep(config: dict[str, Any]) -> list[AnalysisPoint]:
    """Evaluate the configured Mach and altitude grid."""

    aircraft = config["aircraft"]
    analysis = config["analysis"]
    aero = config["aerodynamics"]
    wave = aero["wave_drag"]

    mach_values = np.linspace(
        float(analysis["mach_start"]),
        float(analysis["mach_end"]),
        int(analysis["mach_points"]),
    )

    results: list[AnalysisPoint] = []
    for altitude_m in analysis["altitudes_m"]:
        atmosphere = standard_atmosphere(float(altitude_m))

        for mach in mach_values:
            true_airspeed = float(mach) * atmosphere.speed_of_sound_m_s
            drag = drag_breakdown(
                mass_kg=float(aircraft["mass_kg"]),
                density_kg_m3=atmosphere.density_kg_m3,
                velocity_m_s=true_airspeed,
                mach=float(mach),
                wing_area_m2=float(aircraft["wing_area_m2"]),
                aspect_ratio=float(aircraft["aspect_ratio"]),
                oswald_efficiency=float(aero["oswald_efficiency"]),
                zero_lift_drag_coefficient=float(
                    aero["zero_lift_drag_coefficient"]
                ),
                wave_drag_onset_mach=float(wave["onset_mach"]),
                wave_drag_peak_mach=float(wave["peak_mach"]),
                wave_drag_end_mach=float(wave["end_mach"]),
                wave_drag_peak_delta_cd=float(wave["peak_delta_cd"]),
            )
            thrust = required_net_thrust_n(
                total_drag_n=drag.total_drag_n,
                mass_kg=float(aircraft["mass_kg"]),
                target_acceleration_m_s2=float(
                    analysis.get("target_acceleration_m_s2", 0.0)
                ),
                flight_path_angle_deg=float(
                    analysis.get("flight_path_angle_deg", 0.0)
                ),
            )

            results.append(
                AnalysisPoint(
                    altitude_m=atmosphere.altitude_m,
                    mach=float(mach),
                    true_airspeed_m_s=true_airspeed,
                    temperature_k=atmosphere.temperature_k,
                    pressure_pa=atmosphere.pressure_pa,
                    density_kg_m3=atmosphere.density_kg_m3,
                    speed_of_sound_m_s=atmosphere.speed_of_sound_m_s,
                    dynamic_pressure_pa=drag.dynamic_pressure_pa,
                    lift_coefficient=drag.lift_coefficient,
                    zero_lift_drag_coefficient=(
                        drag.zero_lift_drag_coefficient
                    ),
                    induced_drag_coefficient=drag.induced_drag_coefficient,
                    wave_drag_coefficient=drag.wave_drag_coefficient,
                    total_drag_coefficient=drag.total_drag_coefficient,
                    zero_lift_drag_n=drag.zero_lift_drag_n,
                    induced_drag_n=drag.induced_drag_n,
                    wave_drag_n=drag.wave_drag_n,
                    total_drag_n=drag.total_drag_n,
                    required_net_thrust_n=thrust,
                )
            )

    return results


def write_csv(results: list[AnalysisPoint], path: Path) -> None:
    """Write all analysis points to a traceable CSV file."""

    if not results:
        raise ValueError("No analysis results were produced.")

    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(asdict(results[0]).keys())
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(asdict(point) for point in results)


def _group_by_altitude(
    results: list[AnalysisPoint],
) -> dict[float, list[AnalysisPoint]]:
    grouped: dict[float, list[AnalysisPoint]] = {}
    for point in results:
        grouped.setdefault(point.altitude_m, []).append(point)
    return grouped


def write_plots(results: list[AnalysisPoint], output_directory: Path) -> None:
    """Write the four initial TS-001 Rev. 0.2 support plots."""

    output_directory.mkdir(parents=True, exist_ok=True)
    grouped = _group_by_altitude(results)

    plot_specs = (
        (
            "required_net_thrust_n",
            "Required aircraft net thrust [N]",
            "required_net_thrust_vs_mach.png",
        ),
        (
            "total_drag_n",
            "Total drag [N]",
            "total_drag_vs_mach.png",
        ),
        (
            "dynamic_pressure_pa",
            "Dynamic pressure [Pa]",
            "dynamic_pressure_vs_mach.png",
        ),
        (
            "lift_coefficient",
            "Required lift coefficient",
            "required_cl_vs_mach.png",
        ),
    )

    for attribute, ylabel, filename in plot_specs:
        figure, axis = plt.subplots(figsize=(9, 5.5))
        for altitude, points in sorted(grouped.items()):
            axis.plot(
                [point.mach for point in points],
                [getattr(point, attribute) for point in points],
                label=f"{altitude / 1000:.0f} km",
            )
        axis.set_xlabel("Mach number")
        axis.set_ylabel(ylabel)
        axis.set_title(ylabel + " versus Mach")
        axis.grid(True, alpha=0.35)
        axis.legend(title="Altitude")
        figure.tight_layout()
        figure.savefig(output_directory / filename, dpi=160)
        plt.close(figure)


def _default_config_path() -> Path:
    return CONFIG_ROOT / "competition_baseline.yaml"


def _resolve_output_directory(config: dict[str, Any], config_path: Path) -> Path:
    return resolve_output_path(config["outputs"]["directory"], config_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Project PRISM transonic screening model."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=_default_config_path(),
        help="Path to the YAML configuration file.",
    )
    parser.add_argument(
        "--no-plots",
        action="store_true",
        help="Write CSV output only.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config_path = args.config.resolve()
    config = load_config(config_path)
    results = run_sweep(config)

    output_directory = _resolve_output_directory(config, config_path)
    csv_path = output_directory / "transonic_sizing.csv"
    write_csv(results, csv_path)

    should_plot = bool(config["outputs"].get("write_plots", True)) and not args.no_plots
    if should_plot:
        write_plots(results, output_directory)

    peak_thrust = max(point.required_net_thrust_n for point in results)
    peak_q = max(point.dynamic_pressure_pa for point in results)
    print(f"Wrote {len(results)} analysis points to {csv_path}")
    print(f"Peak required net thrust: {peak_thrust:.2f} N")
    print(f"Peak dynamic pressure: {peak_q:.0f} Pa")
    print("Results are preliminary screening outputs, not validated design data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

