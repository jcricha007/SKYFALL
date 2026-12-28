"""Low-order constant-altitude VTOL transition analysis for Project PRISM.

The default model is a quasi-steady two-dimensional point-mass calculation.
At every forward speed it solves the pitch attitude required to balance weight
with installed thrust and an attitude-dependent aerodynamic normal force.  It
then integrates the remaining horizontal force to obtain speed and distance.

The model is deliberately transparent.  It assumes level flight, thrust along
the body axis, zero wing incidence, instantaneous attitude tracking, constant
mass and thrust, and a broadside normal-force law that must eventually be
replaced with wind-tunnel or CFD data.  A fixed-attitude drag-only mode preserves
the legacy screening calculation as a clearly labelled reference case.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Any, Callable

import numpy as np
import yaml

from .aircraft_profile import load_tool_config
from .runtime import CONFIG_ROOT, resolve_output_path
from .atmosphere import standard_atmosphere
from .console import print_report


GRAVITY_M_S2 = 9.80665
KGF_TO_N = GRAVITY_M_S2
FORCE_MODELS = ("coupled_normal_force", "fixed_attitude_drag_only")
ATMOSPHERE_MODES = ("isa", "manual")
LEGACY_DRAG_MODELS = ("sin2", "constant")


@dataclass(frozen=True)
class TransitionAttitude:
    """Vehicle and atmosphere state common to every area in the sweep."""

    weight_n: float
    bench_thrust_n: float
    installed_thrust_n: float
    installed_thrust_factor: float
    thrust_to_weight: float
    air_density_kg_m3: float
    initial_pitch_deg: float
    initial_horizontal_thrust_n: float
    force_model: str


@dataclass(frozen=True)
class ForceState:
    """Quasi-steady forces at one speed for one planform."""

    speed_m_s: float
    pitch_deg: float
    dynamic_pressure_pa: float
    normal_force_n: float
    aerodynamic_support_n: float
    vertical_thrust_n: float
    horizontal_thrust_n: float
    broadside_drag_n: float
    axial_drag_n: float
    total_drag_n: float
    horizontal_acceleration_m_s2: float

    @property
    def vertical_force_residual_n(self) -> float:
        """Vertical thrust plus aero support; weight is case-independent."""

        return self.vertical_thrust_n + self.aerodynamic_support_n


@dataclass
class TransitionCase:
    """Integrated transition history for one candidate wing area."""

    wing_area_m2: float
    total_planform_area_m2: float
    axial_drag_area_m2: float
    time_s: np.ndarray
    velocity_m_s: np.ndarray
    distance_m: np.ndarray
    pitch_deg: np.ndarray
    acceleration_m_s2: np.ndarray
    aerodynamic_support_fraction: np.ndarray
    total_drag_n: np.ndarray
    pitch_rate_deg_s: np.ndarray
    terminal_velocity_m_s: float | None
    transition_time_s: float | None
    transition_speed_m_s: float | None
    transition_distance_m: float | None
    peak_required_pitch_rate_deg_s: float
    transition_complete: bool
    rate_limit_satisfied: bool
    speed_limit_reached: bool

    @property
    def final_velocity_m_s(self) -> float:
        return float(self.velocity_m_s[-1])

    @property
    def final_time_s(self) -> float:
        return float(self.time_s[-1])

    @property
    def final_distance_m(self) -> float:
        return float(self.distance_m[-1])

    @property
    def final_pitch_deg(self) -> float:
        return float(self.pitch_deg[-1])

    @property
    def final_support_fraction(self) -> float:
        return float(self.aerodynamic_support_fraction[-1])


def _finite(name: str, value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    return number


def _positive(name: str, value: Any, *, allow_zero: bool = False) -> float:
    number = _finite(name, value)
    if allow_zero:
        if number < 0.0:
            raise ValueError(f"{name} cannot be negative.")
    elif number <= 0.0:
        raise ValueError(f"{name} must be greater than zero.")
    return number


def normalize_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return a version-2 configuration, accepting the original Tool 5 schema."""

    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a mapping.")
    normalized = deepcopy(config)
    legacy = int(normalized.get("schema_version", 1)) < 2
    normalized["schema_version"] = 2

    vehicle = normalized.setdefault("vehicle", {})
    vehicle.setdefault("installed_thrust_factor", 1.0)
    if "fuselage_planform_area_m2" not in vehicle and "fuselage_area_m2" in vehicle:
        vehicle["fuselage_planform_area_m2"] = vehicle["fuselage_area_m2"]

    aero = normalized.setdefault("aerodynamics", {})
    if "normal_force_coefficient_90" not in aero:
        aero["normal_force_coefficient_90"] = aero.get(
            "broadside_drag_coefficient", 1.16
        )
    aero.setdefault("fixed_axial_drag_area_m2", 0.0)
    aero.setdefault("wing_axial_drag_coefficient", 0.0)
    aero.setdefault(
        "force_model",
        "fixed_attitude_drag_only" if legacy else "coupled_normal_force",
    )
    aero.setdefault("legacy_drag_model", aero.get("drag_model", "sin2"))

    atmosphere = normalized.setdefault("atmosphere", {})
    if not atmosphere:
        atmosphere.update(
            {
                "mode": "manual",
                "altitude_m": 0.0,
                "air_density_kg_m3": aero.get("air_density_kg_m3", 1.225),
            }
        )
    atmosphere.setdefault("mode", "isa")
    atmosphere.setdefault("altitude_m", 0.0)
    atmosphere.setdefault("air_density_kg_m3", aero.get("air_density_kg_m3", 1.225))

    analysis = normalized.setdefault("analysis", {})
    analysis.setdefault("initial_speed_m_s", 0.0)
    analysis.setdefault("maximum_model_speed_m_s", 60.0)
    analysis.setdefault("target_pitch_deg", 10.0)
    analysis.setdefault("target_aerodynamic_support_fraction", 0.8)
    analysis.setdefault("maximum_pitch_rate_deg_s", 45.0)

    normalized.setdefault("outputs", {})
    return normalized


def resolve_air_density(config: dict[str, Any]) -> float:
    """Resolve density from ISA altitude or a manual value."""

    normalized = normalize_config(config)
    atmosphere = normalized["atmosphere"]
    if atmosphere["mode"] == "isa":
        return standard_atmosphere(float(atmosphere["altitude_m"])).density_kg_m3
    return float(atmosphere["air_density_kg_m3"])


def validate_config(config: dict[str, Any]) -> None:
    """Validate all inputs and the installed-thrust hover condition."""

    cfg = normalize_config(config)
    for section in (
        "vehicle",
        "wing_sweep",
        "aerodynamics",
        "atmosphere",
        "analysis",
        "outputs",
    ):
        if section not in cfg or not isinstance(cfg[section], dict):
            raise ValueError(f"Missing configuration section: {section}")

    vehicle = cfg["vehicle"]
    mass = _positive("vehicle.mass_kg", vehicle.get("mass_kg"))
    bench_thrust_kgf = _positive(
        "vehicle.maximum_thrust_kgf", vehicle.get("maximum_thrust_kgf")
    )
    installed_factor = _positive(
        "vehicle.installed_thrust_factor", vehicle.get("installed_thrust_factor")
    )
    if installed_factor > 1.0:
        raise ValueError("vehicle.installed_thrust_factor cannot exceed 1.0.")
    _positive(
        "vehicle.fuselage_planform_area_m2",
        vehicle.get("fuselage_planform_area_m2"),
        allow_zero=True,
    )
    installed_thrust = bench_thrust_kgf * KGF_TO_N * installed_factor
    weight = mass * GRAVITY_M_S2
    if installed_thrust <= weight:
        raise ValueError(
            f"Installed thrust ({installed_thrust:.2f} N) must exceed weight "
            f"({weight:.2f} N) to hold altitude and accelerate forward."
        )

    sweep = cfg["wing_sweep"]
    minimum_area = _positive(
        "wing_sweep.area_minimum_m2", sweep.get("area_minimum_m2"), allow_zero=True
    )
    maximum_area = _positive(
        "wing_sweep.area_maximum_m2", sweep.get("area_maximum_m2")
    )
    if maximum_area < minimum_area:
        raise ValueError("wing_sweep.area_maximum_m2 cannot be below the minimum.")
    points_float = _finite("wing_sweep.area_points", sweep.get("area_points"))
    if not points_float.is_integer() or int(points_float) < 1:
        raise ValueError("wing_sweep.area_points must be a positive integer.")
    if minimum_area + float(vehicle["fuselage_planform_area_m2"]) <= 0.0:
        raise ValueError("Total planform area must be greater than zero.")

    aero = cfg["aerodynamics"]
    if aero.get("force_model") not in FORCE_MODELS:
        raise ValueError(f"aerodynamics.force_model must be one of {FORCE_MODELS}.")
    if aero.get("legacy_drag_model") not in LEGACY_DRAG_MODELS:
        raise ValueError(
            f"aerodynamics.legacy_drag_model must be one of {LEGACY_DRAG_MODELS}."
        )
    _positive(
        "aerodynamics.normal_force_coefficient_90",
        aero.get("normal_force_coefficient_90"),
    )
    _positive(
        "aerodynamics.fixed_axial_drag_area_m2",
        aero.get("fixed_axial_drag_area_m2"),
        allow_zero=True,
    )
    _positive(
        "aerodynamics.wing_axial_drag_coefficient",
        aero.get("wing_axial_drag_coefficient"),
        allow_zero=True,
    )

    atmosphere = cfg["atmosphere"]
    if atmosphere.get("mode") not in ATMOSPHERE_MODES:
        raise ValueError(f"atmosphere.mode must be one of {ATMOSPHERE_MODES}.")
    if atmosphere["mode"] == "isa":
        standard_atmosphere(_finite("atmosphere.altitude_m", atmosphere.get("altitude_m")))
    else:
        _positive(
            "atmosphere.air_density_kg_m3", atmosphere.get("air_density_kg_m3")
        )

    analysis = cfg["analysis"]
    initial_speed = _positive(
        "analysis.initial_speed_m_s", analysis.get("initial_speed_m_s"), allow_zero=True
    )
    maximum_speed = _positive(
        "analysis.maximum_model_speed_m_s", analysis.get("maximum_model_speed_m_s")
    )
    if initial_speed >= maximum_speed:
        raise ValueError("analysis.initial_speed_m_s must be below the model speed limit.")
    _positive("analysis.duration_s", analysis.get("duration_s"))
    time_points = _finite("analysis.time_points", analysis.get("time_points"))
    if not time_points.is_integer() or int(time_points) < 2:
        raise ValueError("analysis.time_points must be an integer of at least 2.")
    target_pitch = _positive(
        "analysis.target_pitch_deg", analysis.get("target_pitch_deg"), allow_zero=True
    )
    if target_pitch >= 90.0:
        raise ValueError("analysis.target_pitch_deg must be below 90 degrees.")
    support_target = _finite(
        "analysis.target_aerodynamic_support_fraction",
        analysis.get("target_aerodynamic_support_fraction"),
    )
    if not 0.0 <= support_target <= 1.0:
        raise ValueError(
            "analysis.target_aerodynamic_support_fraction must be between 0 and 1."
        )
    _positive(
        "analysis.maximum_pitch_rate_deg_s",
        analysis.get("maximum_pitch_rate_deg_s"),
    )

    directory = cfg["outputs"].get("directory")
    if not isinstance(directory, str) or not directory.strip():
        raise ValueError("outputs.directory is required.")


def load_config(path: Path) -> dict[str, Any]:
    """Load, migrate, and validate a YAML configuration."""

    raw = load_tool_config(path, "vtol_transition")
    config = normalize_config(raw)
    validate_config(config)
    return config


def sweep_wing_areas(config: dict[str, Any]) -> np.ndarray:
    cfg = normalize_config(config)
    sweep = cfg["wing_sweep"]
    return np.linspace(
        float(sweep["area_minimum_m2"]),
        float(sweep["area_maximum_m2"]),
        int(sweep["area_points"]),
    )


def solve_attitude(config: dict[str, Any]) -> TransitionAttitude:
    """Solve the zero-speed thrust-supported pitch angle from horizontal."""

    cfg = normalize_config(config)
    validate_config(cfg)
    vehicle = cfg["vehicle"]
    weight = float(vehicle["mass_kg"]) * GRAVITY_M_S2
    bench = float(vehicle["maximum_thrust_kgf"]) * KGF_TO_N
    installed_factor = float(vehicle["installed_thrust_factor"])
    installed = bench * installed_factor
    pitch = math.asin(weight / installed)
    return TransitionAttitude(
        weight_n=weight,
        bench_thrust_n=bench,
        installed_thrust_n=installed,
        installed_thrust_factor=installed_factor,
        thrust_to_weight=installed / weight,
        air_density_kg_m3=resolve_air_density(cfg),
        initial_pitch_deg=math.degrees(pitch),
        initial_horizontal_thrust_n=installed * math.cos(pitch),
        force_model=str(cfg["aerodynamics"]["force_model"]),
    )


def _bisect_root(
    function: Callable[[float], float], lower: float, upper: float, *, iterations: int = 80
) -> float:
    f_lower = function(lower)
    f_upper = function(upper)
    if f_lower == 0.0:
        return lower
    if f_upper == 0.0:
        return upper
    if f_lower * f_upper > 0.0:
        raise ValueError("Root is not bracketed.")
    for _ in range(iterations):
        midpoint = 0.5 * (lower + upper)
        f_mid = function(midpoint)
        if f_mid == 0.0:
            return midpoint
        if f_lower * f_mid <= 0.0:
            upper = midpoint
        else:
            lower = midpoint
            f_lower = f_mid
    return 0.5 * (lower + upper)


def _coupled_pitch_rad(
    speed_m_s: float,
    planform_area_m2: float,
    attitude: TransitionAttitude,
    normal_coefficient_90: float,
) -> float:
    """Solve T sin(theta) + N cos(theta) = W for the first level-flight root."""

    q = 0.5 * attitude.air_density_kg_m3 * speed_m_s**2
    q_cna = q * normal_coefficient_90 * planform_area_m2

    def residual(theta: float) -> float:
        return (
            attitude.installed_thrust_n * math.sin(theta)
            + q_cna * math.sin(theta) * math.cos(theta)
            - attitude.weight_n
        )

    # Find the lowest root.  It is the continuation of the thrust-supported
    # hover solution and gives the most horizontal installed thrust.
    previous_theta = 0.0
    previous_value = residual(previous_theta)
    for theta in np.linspace(0.0, 0.5 * math.pi, 257)[1:]:
        value = residual(float(theta))
        if previous_value * value <= 0.0:
            return _bisect_root(residual, previous_theta, float(theta))
        previous_theta = float(theta)
        previous_value = value
    raise RuntimeError("Unable to bracket the constant-altitude pitch solution.")


def force_state(
    config: dict[str, Any],
    attitude: TransitionAttitude,
    wing_area_m2: float,
    speed_m_s: float,
) -> ForceState:
    """Return the force balance at one speed and wing area."""

    cfg = normalize_config(config)
    vehicle = cfg["vehicle"]
    aero = cfg["aerodynamics"]
    mass = float(vehicle["mass_kg"])
    fuselage_area = float(vehicle["fuselage_planform_area_m2"])
    planform_area = wing_area_m2 + fuselage_area
    normal_coefficient = float(aero["normal_force_coefficient_90"])
    q = 0.5 * attitude.air_density_kg_m3 * speed_m_s**2
    axial_drag_area = float(aero["fixed_axial_drag_area_m2"]) + float(
        aero["wing_axial_drag_coefficient"]
    ) * wing_area_m2

    if aero["force_model"] == "coupled_normal_force":
        pitch = _coupled_pitch_rad(speed_m_s, planform_area, attitude, normal_coefficient)
        normal_force = q * normal_coefficient * planform_area * math.sin(pitch)
        aerodynamic_support = normal_force * math.cos(pitch)
        broadside_drag = normal_force * math.sin(pitch)
    else:
        pitch = math.radians(attitude.initial_pitch_deg)
        normal_force = 0.0
        aerodynamic_support = 0.0
        if aero["legacy_drag_model"] == "constant":
            broadside_drag = q * normal_coefficient * planform_area * math.sin(pitch)
        else:
            broadside_drag = q * normal_coefficient * planform_area * math.sin(pitch) ** 2

    vertical_thrust = attitude.installed_thrust_n * math.sin(pitch)
    horizontal_thrust = attitude.installed_thrust_n * math.cos(pitch)
    axial_drag = q * axial_drag_area
    total_drag = broadside_drag + axial_drag
    acceleration = (horizontal_thrust - total_drag) / mass

    return ForceState(
        speed_m_s=float(speed_m_s),
        pitch_deg=math.degrees(pitch),
        dynamic_pressure_pa=q,
        normal_force_n=normal_force,
        aerodynamic_support_n=aerodynamic_support,
        vertical_thrust_n=vertical_thrust,
        horizontal_thrust_n=horizontal_thrust,
        broadside_drag_n=broadside_drag,
        axial_drag_n=axial_drag,
        total_drag_n=total_drag,
        horizontal_acceleration_m_s2=acceleration,
    )


def _terminal_velocity(
    state_at_speed: Callable[[float], ForceState], maximum_speed_m_s: float
) -> float | None:
    """Find the zero-horizontal-acceleration speed inside the model envelope."""

    lower = 0.0
    f_lower = state_at_speed(lower).horizontal_acceleration_m_s2
    for upper in np.linspace(0.0, maximum_speed_m_s, 401)[1:]:
        f_upper = state_at_speed(float(upper)).horizontal_acceleration_m_s2
        if f_lower * f_upper <= 0.0:
            return _bisect_root(
                lambda speed: state_at_speed(speed).horizontal_acceleration_m_s2,
                lower,
                float(upper),
            )
        lower = float(upper)
        f_lower = f_upper
    return None


def _integrate_case(
    config: dict[str, Any], attitude: TransitionAttitude, wing_area_m2: float
) -> TransitionCase:
    cfg = normalize_config(config)
    analysis = cfg["analysis"]
    aero = cfg["aerodynamics"]
    vehicle = cfg["vehicle"]
    duration = float(analysis["duration_s"])
    time = np.linspace(0.0, duration, int(analysis["time_points"]))
    velocity = np.empty_like(time)
    distance = np.empty_like(time)
    velocity[0] = float(analysis["initial_speed_m_s"])
    distance[0] = 0.0
    maximum_speed = float(analysis["maximum_model_speed_m_s"])
    speed_limit_reached = False
    final_index = len(time) - 1

    def state(speed: float) -> ForceState:
        return force_state(cfg, attitude, wing_area_m2, max(0.0, float(speed)))

    def acceleration(speed: float) -> float:
        if speed >= maximum_speed:
            return 0.0
        return state(speed).horizontal_acceleration_m_s2

    for index in range(1, len(time)):
        dt = float(time[index] - time[index - 1])
        v0 = float(velocity[index - 1])

        # Fourth-order Runge-Kutta for dv/dt=a(v), dx/dt=v.
        k1_v = acceleration(v0)
        k1_x = v0
        v2 = max(0.0, v0 + 0.5 * dt * k1_v)
        k2_v = acceleration(v2)
        k2_x = v2
        v3 = max(0.0, v0 + 0.5 * dt * k2_v)
        k3_v = acceleration(v3)
        k3_x = v3
        v4 = max(0.0, v0 + dt * k3_v)
        k4_v = acceleration(v4)
        k4_x = v4

        next_velocity = max(
            0.0,
            v0 + dt * (k1_v + 2.0 * k2_v + 2.0 * k3_v + k4_v) / 6.0,
        )
        if next_velocity >= maximum_speed:
            next_velocity = maximum_speed
            speed_limit_reached = True
        velocity[index] = next_velocity
        distance[index] = distance[index - 1] + dt * (
            k1_x + 2.0 * k2_x + 2.0 * k3_x + k4_x
        ) / 6.0
        if speed_limit_reached:
            final_index = index
            break

    # The speed ceiling is a validity boundary, not a commanded cruise speed.
    # End the history there instead of fabricating motion beyond the model range.
    time = time[: final_index + 1]
    velocity = velocity[: final_index + 1]
    distance = distance[: final_index + 1]

    states = [state(float(speed)) for speed in velocity]
    pitch = np.asarray([item.pitch_deg for item in states], dtype=float)
    acceleration_history = np.asarray(
        [item.horizontal_acceleration_m_s2 for item in states], dtype=float
    )
    support_fraction = np.asarray(
        [item.aerodynamic_support_n / attitude.weight_n for item in states], dtype=float
    )
    drag = np.asarray([item.total_drag_n for item in states], dtype=float)
    pitch_rate = np.gradient(pitch, time, edge_order=2 if len(time) >= 3 else 1)

    target_pitch = float(analysis["target_pitch_deg"])
    target_support = float(analysis["target_aerodynamic_support_fraction"])
    qualifying = np.flatnonzero((pitch <= target_pitch) & (support_fraction >= target_support))
    transition_index = int(qualifying[0]) if len(qualifying) else None
    if transition_index is None:
        transition_time = transition_speed = transition_distance = None
        rate_slice = pitch_rate
    else:
        transition_time = float(time[transition_index])
        transition_speed = float(velocity[transition_index])
        transition_distance = float(distance[transition_index])
        rate_slice = pitch_rate[: transition_index + 1]

    peak_rate = float(np.max(np.abs(rate_slice)))
    rate_limit_satisfied = peak_rate <= float(analysis["maximum_pitch_rate_deg_s"])
    transition_complete = transition_index is not None and rate_limit_satisfied
    terminal = _terminal_velocity(state, maximum_speed)
    planform = wing_area_m2 + float(vehicle["fuselage_planform_area_m2"])
    axial_drag_area = float(aero["fixed_axial_drag_area_m2"]) + float(
        aero["wing_axial_drag_coefficient"]
    ) * wing_area_m2

    return TransitionCase(
        wing_area_m2=float(wing_area_m2),
        total_planform_area_m2=planform,
        axial_drag_area_m2=axial_drag_area,
        time_s=time,
        velocity_m_s=velocity,
        distance_m=distance,
        pitch_deg=pitch,
        acceleration_m_s2=acceleration_history,
        aerodynamic_support_fraction=support_fraction,
        total_drag_n=drag,
        pitch_rate_deg_s=pitch_rate,
        terminal_velocity_m_s=terminal,
        transition_time_s=transition_time,
        transition_speed_m_s=transition_speed,
        transition_distance_m=transition_distance,
        peak_required_pitch_rate_deg_s=peak_rate,
        transition_complete=transition_complete,
        rate_limit_satisfied=rate_limit_satisfied,
        speed_limit_reached=speed_limit_reached,
    )


def run_transition(config: dict[str, Any]) -> tuple[TransitionAttitude, list[TransitionCase]]:
    """Run every candidate wing area through the transition model."""

    cfg = normalize_config(config)
    validate_config(cfg)
    attitude = solve_attitude(cfg)
    cases = [_integrate_case(cfg, attitude, float(area)) for area in sweep_wing_areas(cfg)]
    return attitude, cases


def _optional(value: float | None, format_spec: str = ".2f") -> str:
    return "not reached" if value is None else format(value, format_spec)


def build_report(
    config: dict[str, Any],
    attitude: TransitionAttitude,
    cases: list[TransitionCase],
) -> str:
    """Render a human-readable analysis report."""

    cfg = normalize_config(config)
    analysis = cfg["analysis"]
    aero = cfg["aerodynamics"]
    atmosphere = cfg["atmosphere"]
    separator = "=" * 96
    lines = [
        separator,
        "  VTOL TRANSITION — CONSTANT-ALTITUDE POINT-MASS SCREEN",
        separator,
        "",
        "── MODEL AND INSTALLED PROPULSION ──────────────────────────────────────────────────────",
        f"  Force model                    : {aero['force_model']}",
        f"  Vehicle mass                  : {float(cfg['vehicle']['mass_kg']):.3f} kg",
        f"  Weight                        : {attitude.weight_n:.3f} N",
        f"  Bench maximum thrust          : {attitude.bench_thrust_n:.3f} N",
        f"  Installed-thrust factor       : {attitude.installed_thrust_factor:.3f}",
        f"  Installed maximum thrust      : {attitude.installed_thrust_n:.3f} N",
        f"  Installed thrust-to-weight    : {attitude.thrust_to_weight:.3f}",
        f"  Initial pitch from horizontal : {attitude.initial_pitch_deg:.3f} deg",
        f"  Initial horizontal thrust     : {attitude.initial_horizontal_thrust_n:.3f} N",
        f"  Atmosphere mode               : {atmosphere['mode']}",
        f"  Air density                   : {attitude.air_density_kg_m3:.5f} kg/m^3",
        f"  C_N,90                        : {float(aero['normal_force_coefficient_90']):.4f}",
        f"  Model speed ceiling           : {float(analysis['maximum_model_speed_m_s']):.2f} m/s",
        "",
        "── TRANSITION ACCEPTANCE TARGETS ───────────────────────────────────────────────────────",
        f"  Pitch at or below             : {float(analysis['target_pitch_deg']):.2f} deg",
        "  Aerodynamic support at/above : "
        f"{100.0 * float(analysis['target_aerodynamic_support_fraction']):.1f}% weight",
        f"  Required pitch rate at/below  : {float(analysis['maximum_pitch_rate_deg_s']):.2f} deg/s",
        "",
        f"── PERFORMANCE BY WING AREA (requested duration {float(analysis['duration_s']):g} s; "
        "stop at speed ceiling) ─────",
        "  Wing S   Total S   CDA axial  t_end  V_end  Pitch_end  Aero support  t_transition  "
        "V_transition  x_transition  Peak rate  Verdict",
        "   [m²]     [m²]       [m²]     [s]   [m/s]     [deg]       [% W]          [s]          "
        "[m/s]          [m]       [deg/s]",
    ]
    for case in cases:
        if case.transition_complete:
            verdict = "PASS"
        elif case.transition_time_s is not None:
            verdict = "FAIL rate"
        elif case.speed_limit_reached:
            verdict = "FAIL speed limit"
        else:
            verdict = "FAIL targets"
        lines.append(
            f"  {case.wing_area_m2:7.4f}  {case.total_planform_area_m2:7.4f}  "
            f"{case.axial_drag_area_m2:10.5f}  {case.final_time_s:5.2f}  "
            f"{case.final_velocity_m_s:5.1f}  "
            f"{case.final_pitch_deg:9.2f}  {100.0 * case.final_support_fraction:11.1f}  "
            f"{_optional(case.transition_time_s):>12}  "
            f"{_optional(case.transition_speed_m_s):>12}  "
            f"{_optional(case.transition_distance_m, '.1f'):>12}  "
            f"{case.peak_required_pitch_rate_deg_s:9.2f}  {verdict}"
        )
    lines.extend(
        [
            "",
            "── INTERPRETATION ──────────────────────────────────────────────────────────────────────",
            "  PASS means both quasi-steady transition targets are reached within the simulated",
            "  time and model-speed envelope without exceeding the entered pitch-rate limit.",
            "  It is not a flight-clearance verdict. The coupled model assumes perfect constant-",
            "  altitude attitude tracking and uses an empirical broadside normal-force law.",
            "",
            "  Replace C_N,90 and axial drag area with CFD/test data. Validate attitude dynamics,",
            "  control saturation, stall/separation, propulsion variation, gusts, and full 6-DOF",
            "  coupling before using these results for final hardware or flight planning.",
            separator,
        ]
    )
    return "\n".join(lines)


def write_csv(cases: list[TransitionCase], path: Path) -> None:
    """Write one summary row per wing area."""

    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "wing_area_m2,total_planform_area_m2,axial_drag_area_m2,terminal_velocity_m_s,"
        "final_time_s,final_velocity_m_s,final_distance_m,final_pitch_deg,final_support_fraction,"
        "transition_time_s,transition_speed_m_s,transition_distance_m,"
        "peak_required_pitch_rate_deg_s,transition_complete,rate_limit_satisfied,"
        "speed_limit_reached\n"
    )
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write(header)
        for case in cases:
            values = [
                case.wing_area_m2,
                case.total_planform_area_m2,
                case.axial_drag_area_m2,
                case.terminal_velocity_m_s,
                case.final_time_s,
                case.final_velocity_m_s,
                case.final_distance_m,
                case.final_pitch_deg,
                case.final_support_fraction,
                case.transition_time_s,
                case.transition_speed_m_s,
                case.transition_distance_m,
                case.peak_required_pitch_rate_deg_s,
                case.transition_complete,
                case.rate_limit_satisfied,
                case.speed_limit_reached,
            ]
            stream.write(",".join("" if value is None else str(value) for value in values) + "\n")


def write_history_csv(cases: list[TransitionCase], path: Path) -> None:
    """Write complete state histories for audit and downstream plotting."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write(
            "wing_area_m2,time_s,velocity_m_s,distance_m,pitch_deg,acceleration_m_s2,"
            "aerodynamic_support_fraction,total_drag_n,pitch_rate_deg_s\n"
        )
        for case in cases:
            for row in zip(
                case.time_s,
                case.velocity_m_s,
                case.distance_m,
                case.pitch_deg,
                case.acceleration_m_s2,
                case.aerodynamic_support_fraction,
                case.total_drag_n,
                case.pitch_rate_deg_s,
            ):
                stream.write(
                    f"{case.wing_area_m2:.8g}," + ",".join(f"{float(value):.10g}" for value in row) + "\n"
                )


def _case_summary(case: TransitionCase) -> dict[str, Any]:
    return {
        "wing_area_m2": case.wing_area_m2,
        "total_planform_area_m2": case.total_planform_area_m2,
        "axial_drag_area_m2": case.axial_drag_area_m2,
        "terminal_velocity_m_s": case.terminal_velocity_m_s,
        "final_time_s": case.final_time_s,
        "final_velocity_m_s": case.final_velocity_m_s,
        "final_distance_m": case.final_distance_m,
        "final_pitch_deg": case.final_pitch_deg,
        "final_support_fraction": case.final_support_fraction,
        "transition_time_s": case.transition_time_s,
        "transition_speed_m_s": case.transition_speed_m_s,
        "transition_distance_m": case.transition_distance_m,
        "peak_required_pitch_rate_deg_s": case.peak_required_pitch_rate_deg_s,
        "transition_complete": case.transition_complete,
        "rate_limit_satisfied": case.rate_limit_satisfied,
        "speed_limit_reached": case.speed_limit_reached,
    }


def write_results_json(
    config: dict[str, Any],
    attitude: TransitionAttitude,
    cases: list[TransitionCase],
    path: Path,
) -> None:
    """Write machine-readable inputs and summary results."""

    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 2,
        "model": "vtol_transition",
        "config": normalize_config(config),
        "attitude": asdict(attitude),
        "cases": [_case_summary(case) for case in cases],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_plots(cases: list[TransitionCase], output_directory: Path) -> list[Path]:
    """Write speed, distance, pitch, and support histories."""

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    output_directory.mkdir(parents=True, exist_ok=True)
    figure, axes = plt.subplots(2, 2, figsize=(14, 9), sharex=True)
    for case in cases:
        label = f"Wing area = {case.wing_area_m2:.4f} m²"
        axes[0, 0].plot(case.time_s, case.velocity_m_s, linewidth=2, label=label)
        axes[0, 1].plot(case.time_s, case.distance_m, linewidth=2, label=label)
        axes[1, 0].plot(case.time_s, case.pitch_deg, linewidth=2, label=label)
        axes[1, 1].plot(
            case.time_s, 100.0 * case.aerodynamic_support_fraction, linewidth=2, label=label
        )
    titles = (
        ("Velocity", "Velocity [m/s]"),
        ("Distance", "Distance [m]"),
        ("Pitch from horizontal", "Pitch [deg]"),
        ("Aerodynamic vertical support", "Support [% weight]"),
    )
    for axis, (title, ylabel) in zip(axes.flat, titles):
        axis.set_title(title)
        axis.set_ylabel(ylabel)
        axis.grid(True)
    for axis in axes[1, :]:
        axis.set_xlabel("Time [s]")
    axes[0, 0].legend(fontsize=8)
    figure.tight_layout()
    path = output_directory / "vtol_transition.png"
    figure.savefig(path, dpi=160)
    plt.close(figure)
    return [path]


def _default_config_path() -> Path:
    return CONFIG_ROOT / "vtol_transition_baseline.yaml"


def resolve_output_directory(config: dict[str, Any], config_path: Path) -> Path:
    return resolve_output_path(normalize_config(config)["outputs"]["directory"], config_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Project PRISM constant-altitude VTOL transition screen."
    )
    parser.add_argument("--config", type=Path, default=_default_config_path())
    parser.add_argument("--no-plots", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config_path = args.config.resolve()
    config = load_config(config_path)
    attitude, cases = run_transition(config)
    output_directory = resolve_output_directory(config, config_path)
    output_directory.mkdir(parents=True, exist_ok=True)
    write_csv(cases, output_directory / "vtol_transition_summary.csv")
    write_history_csv(cases, output_directory / "vtol_transition_history.csv")
    write_results_json(
        config, attitude, cases, output_directory / "vtol_transition_results.json"
    )
    report = build_report(config, attitude, cases)
    (output_directory / "vtol_transition_report.txt").write_text(
        report + "\n", encoding="utf-8"
    )
    print_report(report)
    if bool(config["outputs"].get("write_plots", True)) and not args.no_plots:
        write_plots(cases, output_directory)
    print(f"Results: {output_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

