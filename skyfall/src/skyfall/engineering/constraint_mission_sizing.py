"""Integrated aircraft constraint and mission sizing for Project PRISM.

The model links low-speed wing loading to a constant-acceleration transonic
mission.  It is intentionally a transparent preliminary design tool: the drag
coefficients, TSFC, and optional installed-thrust limits remain configuration
inputs until they can be replaced by validated airframe and engine data.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
import math
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import yaml

from .aircraft_profile import load_tool_config
from .aerodynamics import drag_breakdown, required_net_thrust_n
from .atmosphere import standard_atmosphere
from .runtime import CONFIG_ROOT, resolve_output_path


GRAVITY_M_S2 = 9.81
MIN_SUPPORTED_MASS_KG = 2.0
MAX_SUPPORTED_MASS_KG = 25.0


@dataclass(frozen=True)
class DesignPoint:
    """Aircraft and mission results for one mass, wing loading, and altitude."""

    mass_kg: float
    altitude_m: float
    wing_loading_n_m2: float
    wing_area_m2: float
    span_m: float
    stall_speed_m_s: float
    maximum_stall_speed_m_s: float
    acceleration_time_s: float
    acceleration_distance_m: float
    total_mission_distance_m: float
    supersonic_dwell_time_s: float
    peak_required_thrust_n: float
    peak_thrust_to_weight: float
    mission_fuel_kg: float
    peak_dynamic_pressure_pa: float
    maximum_required_lift_coefficient: float
    stall_feasible: bool
    dynamic_pressure_feasible: bool
    thrust_feasible: bool | None
    fuel_feasible: bool | None
    overall_feasible: bool


def _finite(name: str, value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    return number


def _positive(name: str, value: Any, *, allow_zero: bool = False) -> float:
    number = _finite(name, value)
    if number < 0.0 if allow_zero else number <= 0.0:
        relation = "nonnegative" if allow_zero else "positive"
        raise ValueError(f"{name} must be {relation}.")
    return number


def _range_values(
    values: dict[str, Any],
    name: str,
    *,
    hard_minimum: float | None = None,
    hard_maximum: float | None = None,
) -> np.ndarray:
    minimum = _positive(f"{name}.minimum", values["minimum"])
    maximum = _positive(f"{name}.maximum", values["maximum"])
    points = int(values["points"])
    if points < 1:
        raise ValueError(f"{name}.points must be at least 1.")
    if maximum < minimum:
        raise ValueError(f"{name}.maximum must be at least its minimum.")
    if points > 1 and maximum == minimum:
        raise ValueError(f"{name} needs distinct bounds when points is greater than 1.")
    if hard_minimum is not None and minimum < hard_minimum:
        raise ValueError(f"{name}.minimum cannot be below {hard_minimum:g}.")
    if hard_maximum is not None and maximum > hard_maximum:
        raise ValueError(f"{name}.maximum cannot exceed {hard_maximum:g}.")
    return np.linspace(minimum, maximum, points)


def load_config(path: Path) -> dict[str, Any]:
    """Load and validate an integrated-sizing YAML configuration."""

    config = load_tool_config(path, "constraint_mission")
    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a mapping.")
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    """Validate model relationships, including the controlled 2--25 kg range."""

    for section in (
        "design_space",
        "geometry",
        "low_speed",
        "mission",
        "aerodynamics",
        "propulsion",
        "outputs",
    ):
        if section not in config or not isinstance(config[section], dict):
            raise ValueError(f"Missing configuration section: {section}")

    design_space = config["design_space"]
    _range_values(
        design_space["mass_kg"],
        "design_space.mass_kg",
        hard_minimum=MIN_SUPPORTED_MASS_KG,
        hard_maximum=MAX_SUPPORTED_MASS_KG,
    )
    _range_values(
        design_space["wing_loading_n_m2"],
        "design_space.wing_loading_n_m2",
    )

    geometry = config["geometry"]
    _positive("geometry.aspect_ratio", geometry["aspect_ratio"])

    low_speed = config["low_speed"]
    _positive("low_speed.maximum_lift_coefficient", low_speed["maximum_lift_coefficient"])
    _positive("low_speed.maximum_stall_speed_m_s", low_speed["maximum_stall_speed_m_s"])
    standard_atmosphere(_finite("low_speed.altitude_m", low_speed["altitude_m"]))

    mission = config["mission"]
    mach_start = _positive("mission.mach_start", mission["mach_start"])
    mach_end = _positive("mission.mach_end", mission["mach_end"])
    if mach_end <= mach_start:
        raise ValueError("mission.mach_end must be greater than mission.mach_start.")
    if int(mission["mach_points"]) < 2:
        raise ValueError("mission.mach_points must be at least 2.")
    _positive("mission.target_acceleration_m_s2", mission["target_acceleration_m_s2"])
    _positive("mission.supersonic_dwell_time_s", mission["supersonic_dwell_time_s"], allow_zero=True)
    _positive("mission.tsfc_kg_per_n_s", mission["tsfc_kg_per_n_s"], allow_zero=True)
    _positive("mission.maximum_dynamic_pressure_pa", mission["maximum_dynamic_pressure_pa"])
    altitudes = mission["altitudes_m"]
    if not isinstance(altitudes, list) or not altitudes:
        raise ValueError("mission.altitudes_m must contain at least one altitude.")
    for altitude in altitudes:
        standard_atmosphere(_finite("mission altitude", altitude))

    aero = config["aerodynamics"]
    _positive("aerodynamics.oswald_efficiency", aero["oswald_efficiency"])
    if float(aero["oswald_efficiency"]) > 1.0:
        raise ValueError("aerodynamics.oswald_efficiency cannot exceed 1.0.")
    _positive(
        "aerodynamics.zero_lift_drag_coefficient",
        aero["zero_lift_drag_coefficient"],
        allow_zero=True,
    )
    wave = aero["wave_drag"]
    if not (
        float(wave["onset_mach"])
        < float(wave["peak_mach"])
        < float(wave["end_mach"])
    ):
        raise ValueError("Wave-drag Mach values must satisfy onset < peak < end.")
    _positive("wave_drag.peak_delta_cd", wave["peak_delta_cd"], allow_zero=True)

    propulsion = config["propulsion"]
    for key in ("available_net_thrust_n", "usable_fuel_kg"):
        if propulsion.get(key) is not None:
            _positive(f"propulsion.{key}", propulsion[key])


def wing_area_from_loading(mass_kg: float, wing_loading_n_m2: float) -> float:
    """Return reference wing area from weight divided by wing loading."""

    return _positive("mass_kg", mass_kg) * GRAVITY_M_S2 / _positive(
        "wing_loading_n_m2", wing_loading_n_m2
    )


def stall_speed_m_s(
    wing_loading_n_m2: float,
    density_kg_m3: float,
    maximum_lift_coefficient: float,
) -> float:
    """Return one-g stall speed from wing loading and maximum lift coefficient."""

    return math.sqrt(
        2.0 * _positive("wing_loading_n_m2", wing_loading_n_m2)
        / (
            _positive("density_kg_m3", density_kg_m3)
            * _positive("maximum_lift_coefficient", maximum_lift_coefficient)
        )
    )


def _mission_for_design(
    *,
    mass_kg: float,
    wing_loading_n_m2: float,
    altitude_m: float,
    config: dict[str, Any],
) -> dict[str, float]:
    """Integrate a prescribed constant-acceleration transonic mission."""

    geometry = config["geometry"]
    mission = config["mission"]
    aero = config["aerodynamics"]
    wave = aero["wave_drag"]
    atmosphere = standard_atmosphere(altitude_m)
    wing_area = wing_area_from_loading(mass_kg, wing_loading_n_m2)

    mach_values = np.linspace(
        float(mission["mach_start"]),
        float(mission["mach_end"]),
        int(mission["mach_points"]),
    )
    velocities: list[float] = []
    acceleration_thrust: list[float] = []
    dynamic_pressures: list[float] = []
    lift_coefficients: list[float] = []

    for mach in mach_values:
        velocity = float(mach) * atmosphere.speed_of_sound_m_s
        drag = drag_breakdown(
            mass_kg=mass_kg,
            density_kg_m3=atmosphere.density_kg_m3,
            velocity_m_s=velocity,
            mach=float(mach),
            wing_area_m2=wing_area,
            aspect_ratio=float(geometry["aspect_ratio"]),
            oswald_efficiency=float(aero["oswald_efficiency"]),
            zero_lift_drag_coefficient=float(aero["zero_lift_drag_coefficient"]),
            wave_drag_onset_mach=float(wave["onset_mach"]),
            wave_drag_peak_mach=float(wave["peak_mach"]),
            wave_drag_end_mach=float(wave["end_mach"]),
            wave_drag_peak_delta_cd=float(wave["peak_delta_cd"]),
        )
        thrust = required_net_thrust_n(
            drag.total_drag_n,
            mass_kg,
            float(mission["target_acceleration_m_s2"]),
            float(mission["flight_path_angle_deg"]),
        )
        velocities.append(velocity)
        acceleration_thrust.append(thrust)
        dynamic_pressures.append(drag.dynamic_pressure_pa)
        lift_coefficients.append(drag.lift_coefficient)

    acceleration = float(mission["target_acceleration_m_s2"])
    tsfc = float(mission["tsfc_kg_per_n_s"])
    elapsed_time = 0.0
    acceleration_distance = 0.0
    fuel = 0.0
    for index in range(len(velocities) - 1):
        delta_time = (velocities[index + 1] - velocities[index]) / acceleration
        elapsed_time += delta_time
        acceleration_distance += (
            0.5 * (velocities[index] + velocities[index + 1]) * delta_time
        )
        fuel += (
            0.5
            * (acceleration_thrust[index] + acceleration_thrust[index + 1])
            * delta_time
            * tsfc
        )

    final_mach = float(mach_values[-1])
    final_velocity = velocities[-1]
    final_drag = drag_breakdown(
        mass_kg=mass_kg,
        density_kg_m3=atmosphere.density_kg_m3,
        velocity_m_s=final_velocity,
        mach=final_mach,
        wing_area_m2=wing_area,
        aspect_ratio=float(geometry["aspect_ratio"]),
        oswald_efficiency=float(aero["oswald_efficiency"]),
        zero_lift_drag_coefficient=float(aero["zero_lift_drag_coefficient"]),
        wave_drag_onset_mach=float(wave["onset_mach"]),
        wave_drag_peak_mach=float(wave["peak_mach"]),
        wave_drag_end_mach=float(wave["end_mach"]),
        wave_drag_peak_delta_cd=float(wave["peak_delta_cd"]),
    )
    dwell_thrust = required_net_thrust_n(
        final_drag.total_drag_n,
        mass_kg,
        0.0,
        float(mission["flight_path_angle_deg"]),
    )
    dwell_time = float(mission["supersonic_dwell_time_s"])
    fuel += dwell_thrust * dwell_time * tsfc
    total_mission_distance = acceleration_distance + final_velocity * dwell_time

    return {
        "acceleration_time_s": elapsed_time,
        "acceleration_distance_m": acceleration_distance,
        "total_mission_distance_m": total_mission_distance,
        "peak_required_thrust_n": max(max(acceleration_thrust), dwell_thrust),
        "mission_fuel_kg": fuel,
        "peak_dynamic_pressure_pa": max(dynamic_pressures),
        "maximum_required_lift_coefficient": max(lift_coefficients),
    }


def run_design_space(config: dict[str, Any]) -> list[DesignPoint]:
    """Evaluate every configured mass, wing loading, and mission altitude."""

    validate_config(config)
    design_space = config["design_space"]
    geometry = config["geometry"]
    low_speed = config["low_speed"]
    mission = config["mission"]
    propulsion = config["propulsion"]

    masses = _range_values(
        design_space["mass_kg"],
        "design_space.mass_kg",
        hard_minimum=MIN_SUPPORTED_MASS_KG,
        hard_maximum=MAX_SUPPORTED_MASS_KG,
    )
    wing_loadings = _range_values(
        design_space["wing_loading_n_m2"],
        "design_space.wing_loading_n_m2",
    )
    low_speed_atmosphere = standard_atmosphere(float(low_speed["altitude_m"]))
    available_thrust = propulsion.get("available_net_thrust_n")
    usable_fuel = propulsion.get("usable_fuel_kg")

    results: list[DesignPoint] = []
    for mass in masses:
        for wing_loading in wing_loadings:
            area = wing_area_from_loading(float(mass), float(wing_loading))
            span = math.sqrt(float(geometry["aspect_ratio"]) * area)
            stall_speed = stall_speed_m_s(
                float(wing_loading),
                low_speed_atmosphere.density_kg_m3,
                float(low_speed["maximum_lift_coefficient"]),
            )
            stall_ok = stall_speed <= float(low_speed["maximum_stall_speed_m_s"])

            for altitude in mission["altitudes_m"]:
                mission_result = _mission_for_design(
                    mass_kg=float(mass),
                    wing_loading_n_m2=float(wing_loading),
                    altitude_m=float(altitude),
                    config=config,
                )
                q_ok = mission_result["peak_dynamic_pressure_pa"] <= float(
                    mission["maximum_dynamic_pressure_pa"]
                )
                thrust_ok = (
                    None
                    if available_thrust is None
                    else mission_result["peak_required_thrust_n"]
                    <= float(available_thrust)
                )
                fuel_ok = (
                    None
                    if usable_fuel is None
                    else mission_result["mission_fuel_kg"] <= float(usable_fuel)
                )
                overall = stall_ok and q_ok
                if thrust_ok is not None:
                    overall = overall and thrust_ok
                if fuel_ok is not None:
                    overall = overall and fuel_ok

                results.append(
                    DesignPoint(
                        mass_kg=float(mass),
                        altitude_m=float(altitude),
                        wing_loading_n_m2=float(wing_loading),
                        wing_area_m2=area,
                        span_m=span,
                        stall_speed_m_s=stall_speed,
                        maximum_stall_speed_m_s=float(
                            low_speed["maximum_stall_speed_m_s"]
                        ),
                        acceleration_time_s=mission_result["acceleration_time_s"],
                        acceleration_distance_m=mission_result[
                            "acceleration_distance_m"
                        ],
                        total_mission_distance_m=mission_result[
                            "total_mission_distance_m"
                        ],
                        supersonic_dwell_time_s=float(
                            mission["supersonic_dwell_time_s"]
                        ),
                        peak_required_thrust_n=mission_result[
                            "peak_required_thrust_n"
                        ],
                        peak_thrust_to_weight=mission_result[
                            "peak_required_thrust_n"
                        ]
                        / (float(mass) * GRAVITY_M_S2),
                        mission_fuel_kg=mission_result["mission_fuel_kg"],
                        peak_dynamic_pressure_pa=mission_result[
                            "peak_dynamic_pressure_pa"
                        ],
                        maximum_required_lift_coefficient=mission_result[
                            "maximum_required_lift_coefficient"
                        ],
                        stall_feasible=stall_ok,
                        dynamic_pressure_feasible=q_ok,
                        thrust_feasible=thrust_ok,
                        fuel_feasible=fuel_ok,
                        overall_feasible=overall,
                    )
                )
    return results


def select_recommended_points(results: list[DesignPoint]) -> list[DesignPoint]:
    """Select the lowest-peak-thrust feasible wing loading per mass and altitude."""

    grouped: dict[tuple[float, float], list[DesignPoint]] = {}
    for point in results:
        grouped.setdefault((point.mass_kg, point.altitude_m), []).append(point)
    selected: list[DesignPoint] = []
    for points in grouped.values():
        feasible = [point for point in points if point.overall_feasible]
        if feasible:
            selected.append(min(feasible, key=lambda point: point.peak_required_thrust_n))
    return sorted(selected, key=lambda point: (point.altitude_m, point.mass_kg))


def write_csv(results: list[DesignPoint], path: Path) -> None:
    """Write design points to a traceable CSV."""

    if not results:
        raise ValueError("No design points were produced.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(asdict(results[0]).keys()))
        writer.writeheader()
        writer.writerows(asdict(point) for point in results)


def write_plots(
    results: list[DesignPoint],
    recommended: list[DesignPoint],
    output_directory: Path,
) -> None:
    """Write constraint, geometry, thrust, and fuel screening plots."""

    output_directory.mkdir(parents=True, exist_ok=True)
    masses = sorted({point.mass_kg for point in results})
    representative_mass = min(masses, key=lambda mass: abs(mass - 20.0))
    representative = [point for point in results if point.mass_kg == representative_mass]

    figure, axis = plt.subplots(figsize=(9, 5.5))
    for altitude in sorted({point.altitude_m for point in representative}):
        points = sorted(
            (point for point in representative if point.altitude_m == altitude),
            key=lambda point: point.wing_loading_n_m2,
        )
        axis.plot(
            [point.wing_loading_n_m2 for point in points],
            [point.peak_thrust_to_weight for point in points],
            label=f"{altitude / 1000:g} km",
        )
    stall_points = sorted(
        (point for point in representative if point.stall_feasible),
        key=lambda point: point.wing_loading_n_m2,
    )
    if stall_points:
        axis.axvline(
            stall_points[-1].wing_loading_n_m2,
            color="black",
            linestyle="--",
            label="maximum wing loading from stall limit",
        )
    axis.set_xlabel("Wing loading W/S [N/m²]")
    axis.set_ylabel("Peak required thrust-to-weight T/W")
    axis.set_title(f"Integrated constraint chart ({representative_mass:g} kg reference)")
    axis.grid(True, alpha=0.35)
    axis.legend()
    figure.tight_layout()
    figure.savefig(output_directory / "constraint_chart.png", dpi=160)
    plt.close(figure)

    wing_loadings = sorted({point.wing_loading_n_m2 for point in results})
    indexes = sorted({0, len(wing_loadings) // 2, len(wing_loadings) - 1})
    figure, axis = plt.subplots(figsize=(9, 5.5))
    for index in indexes:
        loading = wing_loadings[index]
        axis.plot(
            masses,
            [wing_area_from_loading(mass, loading) for mass in masses],
            label=f"W/S = {loading:.0f} N/m²",
        )
    axis.set_xlabel("Aircraft mass [kg]")
    axis.set_ylabel("Wing area [m²]")
    axis.set_title("Wing area versus mass and wing loading")
    axis.grid(True, alpha=0.35)
    axis.legend()
    figure.tight_layout()
    figure.savefig(output_directory / "wing_area_vs_mass.png", dpi=160)
    plt.close(figure)

    for attribute, ylabel, filename in (
        ("peak_required_thrust_n", "Peak required net thrust [N]", "recommended_thrust_vs_mass.png"),
        ("mission_fuel_kg", "Estimated mission fuel [kg]", "recommended_fuel_vs_mass.png"),
    ):
        figure, axis = plt.subplots(figsize=(9, 5.5))
        for altitude in sorted({point.altitude_m for point in recommended}):
            points = sorted(
                (point for point in recommended if point.altitude_m == altitude),
                key=lambda point: point.mass_kg,
            )
            axis.plot(
                [point.mass_kg for point in points],
                [getattr(point, attribute) for point in points],
                label=f"{altitude / 1000:g} km",
            )
        axis.set_xlabel("Aircraft mass [kg]")
        axis.set_ylabel(ylabel)
        axis.set_title(ylabel + " for selected feasible points")
        axis.grid(True, alpha=0.35)
        if recommended:
            axis.legend()
        figure.tight_layout()
        figure.savefig(output_directory / filename, dpi=160)
        plt.close(figure)


def _default_config_path() -> Path:
    return CONFIG_ROOT / "constraint_mission_baseline.yaml"


def resolve_output_directory(config: dict[str, Any], config_path: Path) -> Path:
    """Resolve the configured output directory relative to the package root."""

    return resolve_output_path(config["outputs"]["directory"], config_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Project PRISM integrated constraint and mission sizing model."
    )
    parser.add_argument("--config", type=Path, default=_default_config_path())
    parser.add_argument("--no-plots", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config_path = args.config.resolve()
    config = load_config(config_path)
    results = run_design_space(config)
    recommended = select_recommended_points(results)
    output_directory = resolve_output_directory(config, config_path)
    write_csv(results, output_directory / "constraint_mission_design_space.csv")
    if recommended:
        write_csv(recommended, output_directory / "recommended_design_points.csv")
    if bool(config["outputs"].get("write_plots", True)) and not args.no_plots:
        write_plots(results, recommended, output_directory)

    masses = sorted({point.mass_kg for point in results})
    print(f"Evaluated {len(results)} design points from {masses[0]:g} to {masses[-1]:g} kg.")
    print(f"Selected {len(recommended)} feasible minimum-thrust design points.")
    print(f"Results: {output_directory}")
    print("Outputs are preliminary sizing data, not validated flight predictions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

