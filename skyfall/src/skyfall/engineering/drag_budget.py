"""Engine-agnostic transonic altitude and drag-budget analysis.

The solver evaluates one or more propulsion profiles across dry mass, altitude,
and Mach.  It reports the maximum *peak CFD* ``C_D*A`` that preserves a user-
specified acceleration margin, integrates the M0.80--1.10 sprint, checks the
supersonic dwell, and estimates mission fuel and takeoff mass.

Two engine model types are supported without code changes:

``calibrated_cycle``
    Uses the repository's existing hobby-turbojet cycle model, anchored to
    sea-level static thrust.  Results are preliminary estimates.

``thrust_deck``
    Bilinearly interpolates a rectangular Mach/altitude table.  Extrapolation
    is prohibited so missing performance data cannot silently become a design
    claim.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

from .aircraft_profile import load_tool_config
from .atmosphere import standard_atmosphere
from .runtime import (
    CONFIG_ROOT,
    configuration_base_directory,
    resolve_output_path,
)


G0 = 9.80665
CM2_PER_M2 = 10_000.0


class DragBudgetError(ValueError):
    """Raised when a controlled input is invalid or unsupported."""


@dataclass(frozen=True)
class EngineProfile:
    name: str
    model: str
    mass_kg: float
    diameter_m: float
    length_m: float
    installation_efficiency: float
    thrust_uncertainty_fraction: float
    source_note: str
    static_thrust_n: float | None = None
    fuel_flow_kg_s: float | None = None
    max_rpm: float = 100_000.0
    egt_c: float | None = None
    thrust_basis: str = "uninstalled"
    deck_altitudes_m: tuple[float, ...] = ()
    deck_mach: tuple[float, ...] = ()
    deck_thrust_n: tuple[tuple[float, ...], ...] = ()
    deck_fuel_flow_kg_s: tuple[tuple[float, ...], ...] = ()
    inlet_diameter_m: float | None = None

    @property
    def model_status(self) -> str:
        if self.model == "thrust_deck":
            return "user-supplied thrust deck"
        return "preliminary static-spec cycle estimate"


@dataclass(frozen=True)
class EnginePoint:
    nominal_installed_thrust_n: float
    conservative_installed_thrust_n: float
    fuel_flow_full_kg_s: float
    model_status: str


@dataclass(frozen=True)
class FixedPhase:
    name: str
    duration_s: float
    thrust_fraction: float
    altitude_m: float
    mach: float


@dataclass(frozen=True)
class StudyConfig:
    dry_mass_start_kg: float
    dry_mass_end_kg: float
    dry_mass_step_kg: float
    planning_dry_mass_kg: float
    altitude_start_m: float
    altitude_end_m: float
    altitude_step_m: float
    mach_start: float
    mach_end: float
    mach_step: float
    dwell_mach: float
    dwell_time_s: float
    minimum_acceleration_m_s2: float
    target_peak_cfd_cda_m2: float
    cfd_to_flight_factor: float
    reserve_fraction: float
    max_takeoff_mass_kg: float
    fixed_phases: tuple[FixedPhase, ...]
    output_directory: Path
    write_chart: bool = True


@dataclass(frozen=True)
class SprintResult:
    reached_target: bool
    end_mach: float
    time_s: float
    distance_m: float
    fuel_kg: float
    minimum_acceleration_m_s2: float
    limiting_mach: float
    reason: str = ""


@dataclass(frozen=True)
class AltitudeResult:
    engine_name: str
    dry_mass_kg: float
    altitude_m: float
    takeoff_mass_kg: float
    mission_fuel_kg: float
    peak_cfd_cda_budget_m2: float
    limiting_mach: float
    sprint: SprintResult
    dwell_margin_n: float
    dwell_fuel_kg: float
    target_drag_feasible: bool
    dwell_feasible: bool
    mtow_feasible: bool
    feasible: bool


@dataclass
class StudyResult:
    config: StudyConfig
    profiles: tuple[EngineProfile, ...]
    altitudes: list[AltitudeResult] = field(default_factory=list)
    recommendations: list[AltitudeResult] = field(default_factory=list)


def _positive(value: Any, label: str, *, allow_zero: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DragBudgetError(f"{label} must be numeric") from exc
    if not math.isfinite(number) or number < 0.0 or (number == 0.0 and not allow_zero):
        relation = "non-negative" if allow_zero else "positive"
        raise DragBudgetError(f"{label} must be finite and {relation}")
    return number


def _sequence(start: float, stop: float, step: float) -> tuple[float, ...]:
    if stop < start:
        raise DragBudgetError("sweep end must be greater than or equal to its start")
    count = int(math.floor((stop - start) / step + 1e-9))
    values = [start + index * step for index in range(count + 1)]
    if values[-1] < stop - 1e-8:
        values.append(stop)
    return tuple(values)


def _load_data(path: Path) -> Mapping[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        if path.suffix.lower() == ".json":
            data = json.load(stream)
        else:
            data = yaml.safe_load(stream)
    if not isinstance(data, Mapping):
        raise DragBudgetError(f"{path} must contain a mapping at its root")
    return data


def _rectangular_grid(
    values: Any, rows: int, columns: int, label: str
) -> tuple[tuple[float, ...], ...]:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        raise DragBudgetError(f"{label} must be a two-dimensional list")
    grid = tuple(tuple(float(item) for item in row) for row in values)
    if len(grid) != rows or any(len(row) != columns for row in grid):
        raise DragBudgetError(
            f"{label} must have {rows} altitude rows and {columns} Mach columns"
        )
    if any(not math.isfinite(item) or item < 0.0 for row in grid for item in row):
        raise DragBudgetError(f"{label} entries must be finite and non-negative")
    return grid


def parse_engine_profiles(data: Mapping[str, Any]) -> tuple[EngineProfile, ...]:
    raw_profiles = data.get("engines")
    if not isinstance(raw_profiles, Sequence) or isinstance(raw_profiles, (str, bytes)):
        raise DragBudgetError("engine profile file requires an 'engines' list")
    profiles: list[EngineProfile] = []
    names: set[str] = set()
    for raw in raw_profiles:
        if not isinstance(raw, Mapping):
            raise DragBudgetError("each engine profile must be a mapping")
        name = str(raw.get("name", "")).strip()
        if not name or name in names:
            raise DragBudgetError("engine names must be present and unique")
        names.add(name)
        model = str(raw.get("model", "")).strip()
        if model not in {"calibrated_cycle", "thrust_deck"}:
            raise DragBudgetError(
                f"{name}: model must be 'calibrated_cycle' or 'thrust_deck'"
            )
        installation = _positive(raw.get("installation_efficiency"), f"{name} installation_efficiency")
        uncertainty = _positive(
            raw.get("thrust_uncertainty_fraction"),
            f"{name} thrust_uncertainty_fraction",
            allow_zero=True,
        )
        if installation > 1.0 or uncertainty >= 1.0:
            raise DragBudgetError(f"{name}: efficiency must be <= 1 and uncertainty < 1")
        common: dict[str, Any] = dict(
            name=name,
            model=model,
            mass_kg=_positive(raw.get("mass_kg"), f"{name} mass_kg"),
            diameter_m=_positive(raw.get("diameter_mm"), f"{name} diameter_mm") / 1000.0,
            inlet_diameter_m=(None if raw.get("inlet_diameter_mm") is None else
                              _positive(raw["inlet_diameter_mm"], f"{name} inlet_diameter_mm") / 1000.0),
            length_m=_positive(raw.get("length_mm"), f"{name} length_mm") / 1000.0,
            installation_efficiency=installation,
            thrust_uncertainty_fraction=uncertainty,
            source_note=str(raw.get("source_note", "unspecified source")),
            thrust_basis=str(raw.get("thrust_basis", "uninstalled")),
        )
        if common["thrust_basis"] not in {"uninstalled", "installed"}:
            raise DragBudgetError(f"{name}: thrust_basis must be installed or uninstalled")
        if model == "calibrated_cycle":
            profiles.append(
                EngineProfile(
                    **common,
                    static_thrust_n=_positive(raw.get("static_thrust_n"), f"{name} static_thrust_n"),
                    fuel_flow_kg_s=_positive(raw.get("fuel_consumption_g_min"), f"{name} fuel_consumption_g_min") / 60_000.0,
                    max_rpm=_positive(raw.get("max_rpm", 100_000), f"{name} max_rpm"),
                    egt_c=(None if raw.get("egt_c") is None else float(raw["egt_c"])),
                )
            )
            continue
        deck = raw.get("deck")
        if not isinstance(deck, Mapping):
            raise DragBudgetError(f"{name}: thrust_deck model requires a deck mapping")
        altitudes = tuple(float(value) for value in deck.get("altitude_m", ()))
        mach = tuple(float(value) for value in deck.get("mach", ()))
        if len(altitudes) < 2 or len(mach) < 2:
            raise DragBudgetError(f"{name}: deck needs at least two altitudes and Mach values")
        if tuple(sorted(altitudes)) != altitudes or tuple(sorted(mach)) != mach:
            raise DragBudgetError(f"{name}: deck axes must be ascending")
        thrust = _rectangular_grid(deck.get("thrust_n"), len(altitudes), len(mach), f"{name} thrust_n")
        fuel = _rectangular_grid(deck.get("fuel_flow_g_min"), len(altitudes), len(mach), f"{name} fuel_flow_g_min")
        profiles.append(
            EngineProfile(
                **common,
                deck_altitudes_m=altitudes,
                deck_mach=mach,
                deck_thrust_n=thrust,
                deck_fuel_flow_kg_s=tuple(
                    tuple(value / 60_000.0 for value in row) for row in fuel
                ),
            )
        )
    if not profiles:
        raise DragBudgetError("at least one engine profile is required")
    return tuple(profiles)


def load_engine_profiles(path: str | Path) -> tuple[EngineProfile, ...]:
    return parse_engine_profiles(_load_data(Path(path)))


def parse_study_config(data: Mapping[str, Any], *, base_directory: Path) -> StudyConfig:
    sweep = data.get("sweep", {})
    mission = data.get("mission", {})
    drag = data.get("drag", {})
    outputs = data.get("outputs", {})
    if not all(isinstance(item, Mapping) for item in (sweep, mission, drag, outputs)):
        raise DragBudgetError("sweep, mission, drag, and outputs must be mappings")
    fixed_phases: list[FixedPhase] = []
    for raw in mission.get("fixed_phases", ()):
        fixed_phases.append(
            FixedPhase(
                name=str(raw["name"]),
                duration_s=_positive(raw["duration_s"], "phase duration_s"),
                thrust_fraction=_positive(raw["thrust_fraction"], "phase thrust_fraction", allow_zero=True),
                altitude_m=_positive(raw["altitude_m"], "phase altitude_m", allow_zero=True),
                mach=_positive(raw["mach"], "phase mach", allow_zero=True),
            )
        )
    if any(phase.thrust_fraction > 1.0 for phase in fixed_phases):
        raise DragBudgetError("fixed-phase thrust_fraction must not exceed 1")
    output_path = Path(str(outputs.get("directory", "results/transonic_drag_budget")))
    if not output_path.is_absolute():
        output_path = (base_directory / output_path).resolve()
    config = StudyConfig(
        dry_mass_start_kg=_positive(sweep.get("dry_mass_start_kg"), "dry_mass_start_kg"),
        dry_mass_end_kg=_positive(sweep.get("dry_mass_end_kg"), "dry_mass_end_kg"),
        dry_mass_step_kg=_positive(sweep.get("dry_mass_step_kg"), "dry_mass_step_kg"),
        planning_dry_mass_kg=_positive(sweep.get("planning_dry_mass_kg"), "planning_dry_mass_kg"),
        altitude_start_m=_positive(sweep.get("altitude_start_m"), "altitude_start_m", allow_zero=True),
        altitude_end_m=_positive(sweep.get("altitude_end_m"), "altitude_end_m", allow_zero=True),
        altitude_step_m=_positive(sweep.get("altitude_step_m"), "altitude_step_m"),
        mach_start=_positive(sweep.get("mach_start"), "mach_start"),
        mach_end=_positive(sweep.get("mach_end"), "mach_end"),
        mach_step=_positive(sweep.get("mach_step"), "mach_step"),
        dwell_mach=_positive(mission.get("dwell_mach"), "dwell_mach"),
        dwell_time_s=_positive(mission.get("dwell_time_s"), "dwell_time_s"),
        minimum_acceleration_m_s2=_positive(
            mission.get("minimum_acceleration_m_s2"),
            "minimum_acceleration_m_s2",
            allow_zero=True,
        ),
        target_peak_cfd_cda_m2=_positive(drag.get("target_peak_cfd_cda_cm2"), "target_peak_cfd_cda_cm2") / CM2_PER_M2,
        cfd_to_flight_factor=_positive(drag.get("cfd_to_flight_factor", 1.12), "cfd_to_flight_factor"),
        reserve_fraction=_positive(mission.get("fuel_reserve_fraction", 0.10), "fuel_reserve_fraction", allow_zero=True),
        max_takeoff_mass_kg=_positive(mission.get("max_takeoff_mass_kg", 25.0), "max_takeoff_mass_kg"),
        fixed_phases=tuple(fixed_phases),
        output_directory=output_path,
        write_chart=bool(outputs.get("write_chart", True)),
    )
    if config.mach_end <= config.mach_start:
        raise DragBudgetError("mach_end must exceed mach_start")
    if not config.mach_start <= config.dwell_mach <= config.mach_end:
        raise DragBudgetError("dwell_mach must lie inside the Mach sweep")
    _sequence(config.dry_mass_start_kg, config.dry_mass_end_kg, config.dry_mass_step_kg)
    _sequence(config.altitude_start_m, config.altitude_end_m, config.altitude_step_m)
    if config.altitude_end_m > 20_000.0:
        raise DragBudgetError("altitude sweep exceeds the repository ISA model's 20,000 m limit")
    return config


def load_study_config(path: str | Path) -> tuple[StudyConfig, tuple[EngineProfile, ...]]:
    config_path = Path(path).resolve()
    data = load_tool_config(config_path, "drag_budget")
    base_directory = configuration_base_directory(config_path)
    data = dict(data)
    data["outputs"] = dict(data.get("outputs") or {})
    data["outputs"]["directory"] = str(
        resolve_output_path(
            data["outputs"].get("directory", "results/transonic_drag_budget"),
            config_path,
        )
    )
    config = parse_study_config(data, base_directory=base_directory)
    profile_path = Path(str(data.get("engine_profiles_file", "configs/transonic_engine_profiles.yaml")))
    if not profile_path.is_absolute():
        profile_path = (base_directory / profile_path).resolve()
    return config, load_engine_profiles(profile_path)


def _bracket(axis: Sequence[float], value: float, label: str) -> tuple[int, int, float]:
    if value < axis[0] or value > axis[-1]:
        raise DragBudgetError(
            f"{label}={value:g} is outside the thrust deck [{axis[0]:g}, {axis[-1]:g}]; extrapolation is prohibited"
        )
    if value == axis[-1]:
        return len(axis) - 2, len(axis) - 1, 1.0
    for lower in range(len(axis) - 1):
        if axis[lower] <= value <= axis[lower + 1]:
            fraction = (value - axis[lower]) / (axis[lower + 1] - axis[lower])
            return lower, lower + 1, fraction
    raise DragBudgetError(f"could not bracket {label}")


def _bilinear(
    altitudes: Sequence[float],
    machs: Sequence[float],
    grid: Sequence[Sequence[float]],
    altitude_m: float,
    mach: float,
) -> float:
    a0, a1, fa = _bracket(altitudes, altitude_m, "altitude_m")
    m0, m1, fm = _bracket(machs, mach, "mach")
    low = grid[a0][m0] + fm * (grid[a0][m1] - grid[a0][m0])
    high = grid[a1][m0] + fm * (grid[a1][m1] - grid[a1][m0])
    return low + fa * (high - low)


def evaluate_engine(profile: EngineProfile, altitude_m: float, mach: float) -> EnginePoint:
    if profile.model == "thrust_deck":
        raw_thrust = _bilinear(
            profile.deck_altitudes_m,
            profile.deck_mach,
            profile.deck_thrust_n,
            altitude_m,
            mach,
        )
        fuel_flow = _bilinear(
            profile.deck_altitudes_m,
            profile.deck_mach,
            profile.deck_fuel_flow_kg_s,
            altitude_m,
            mach,
        )
    else:
        from .transonic.atmosphere import isa
        from .transonic.engine import Engine, flight_performance

        engine = Engine(
            name=profile.name,
            diameter_m=profile.diameter_m,
            length_m=profile.length_m,
            weight_kg=profile.mass_kg,
            max_rpm=profile.max_rpm,
            static_thrust_n=float(profile.static_thrust_n),
            fuel_consumption_kg_s=float(profile.fuel_flow_kg_s),
            egt_c=profile.egt_c,
        )
        performance = flight_performance(engine, isa(altitude_m), mach)
        raw_thrust = max(0.0, performance.thrust_dry_n)
        fuel_flow = performance.fuel_flow_max_kg_s
    nominal = raw_thrust
    if profile.thrust_basis == "uninstalled":
        nominal *= profile.installation_efficiency
    conservative = nominal * (1.0 - profile.thrust_uncertainty_fraction)
    return EnginePoint(nominal, conservative, fuel_flow, profile.model_status)


def drag_shape_fraction(mach: float) -> float:
    """Match the existing feasibility tool's controlled transonic shape."""
    from .transonic.drag import drag_shape_fraction as existing_shape

    return existing_shape(mach)


def permissible_peak_cfd_cda_m2(
    conservative_thrust_n: float,
    dynamic_pressure_pa: float,
    mach: float,
    mass_kg: float,
    minimum_acceleration_m_s2: float,
    cfd_to_flight_factor: float,
) -> float:
    available_for_drag = conservative_thrust_n - mass_kg * minimum_acceleration_m_s2
    denominator = dynamic_pressure_pa * cfd_to_flight_factor * drag_shape_fraction(mach)
    if available_for_drag <= 0.0 or denominator <= 0.0:
        return 0.0
    return available_for_drag / denominator


def _drag_force(config: StudyConfig, altitude_m: float, mach: float, peak_cda_m2: float) -> float:
    atmosphere = standard_atmosphere(altitude_m)
    speed = mach * atmosphere.speed_of_sound_m_s
    q = 0.5 * atmosphere.density_kg_m3 * speed * speed
    return q * config.cfd_to_flight_factor * peak_cda_m2 * drag_shape_fraction(mach)


def _fixed_phase_fuel(profile: EngineProfile, phases: Iterable[FixedPhase]) -> float:
    fuel = 0.0
    for phase in phases:
        point = evaluate_engine(profile, phase.altitude_m, phase.mach)
        fuel += point.fuel_flow_full_kg_s * phase.thrust_fraction * phase.duration_s
    return fuel


def integrate_sprint(
    profile: EngineProfile,
    config: StudyConfig,
    altitude_m: float,
    starting_mass_kg: float,
    peak_cda_m2: float,
) -> SprintResult:
    atmosphere = standard_atmosphere(altitude_m)
    mach = config.mach_start
    mass = starting_mass_kg
    time_s = distance_m = fuel_kg = 0.0
    minimum_acceleration = math.inf
    limiting_mach = mach
    integration_step = min(config.mach_step / 5.0, 0.002)
    while mach < config.mach_end - 1e-10:
        step = min(integration_step, config.mach_end - mach)
        point = evaluate_engine(profile, altitude_m, mach)
        drag_n = _drag_force(config, altitude_m, mach, peak_cda_m2)
        acceleration = (point.conservative_installed_thrust_n - drag_n) / mass
        if acceleration < minimum_acceleration:
            minimum_acceleration = acceleration
            limiting_mach = mach
        if acceleration <= 0.0:
            return SprintResult(False, mach, time_s, distance_m, fuel_kg, acceleration, mach, "T_available <= D")
        delta_v = atmosphere.speed_of_sound_m_s * step
        dt = delta_v / acceleration
        if time_s + dt > 600.0:
            return SprintResult(False, mach, time_s, distance_m, fuel_kg, minimum_acceleration, limiting_mach, "sprint exceeded 600 s")
        burn = point.fuel_flow_full_kg_s * dt
        fuel_kg += burn
        mass = max(0.01, mass - burn)
        average_speed = atmosphere.speed_of_sound_m_s * (mach + 0.5 * step)
        distance_m += average_speed * dt
        time_s += dt
        mach += step
    return SprintResult(True, config.mach_end, time_s, distance_m, fuel_kg, minimum_acceleration, limiting_mach)


def evaluate_altitude(
    profile: EngineProfile,
    config: StudyConfig,
    dry_mass_kg: float,
    altitude_m: float,
) -> AltitudeResult:
    fixed_fuel = _fixed_phase_fuel(profile, config.fixed_phases)
    mission_fuel = fixed_fuel * (1.0 + config.reserve_fraction)
    sprint = SprintResult(False, config.mach_start, 0.0, 0.0, 0.0, 0.0, config.mach_start)
    dwell_fuel = 0.0
    dwell_margin = -math.inf
    for _ in range(12):
        takeoff_mass = dry_mass_kg + mission_fuel
        sprint = integrate_sprint(
            profile,
            config,
            altitude_m,
            takeoff_mass,
            config.target_peak_cfd_cda_m2,
        )
        dwell_point = evaluate_engine(profile, altitude_m, config.dwell_mach)
        dwell_drag = _drag_force(
            config, altitude_m, config.dwell_mach, config.target_peak_cfd_cda_m2
        )
        dwell_margin = dwell_point.conservative_installed_thrust_n - dwell_drag
        throttle = 1.0 if dwell_point.nominal_installed_thrust_n <= 0.0 else min(
            1.0, dwell_drag / dwell_point.nominal_installed_thrust_n
        )
        dwell_fuel = dwell_point.fuel_flow_full_kg_s * throttle * config.dwell_time_s
        new_fuel = (fixed_fuel + sprint.fuel_kg + dwell_fuel) * (
            1.0 + config.reserve_fraction
        )
        if abs(new_fuel - mission_fuel) < 1e-6:
            mission_fuel = new_fuel
            break
        mission_fuel = new_fuel
    takeoff_mass = dry_mass_kg + mission_fuel

    budgets: list[tuple[float, float]] = []
    for mach in _sequence(config.mach_start, config.mach_end, config.mach_step):
        atmosphere = standard_atmosphere(altitude_m)
        speed = mach * atmosphere.speed_of_sound_m_s
        q = 0.5 * atmosphere.density_kg_m3 * speed * speed
        engine = evaluate_engine(profile, altitude_m, mach)
        budget = permissible_peak_cfd_cda_m2(
            engine.conservative_installed_thrust_n,
            q,
            mach,
            takeoff_mass,
            config.minimum_acceleration_m_s2,
            config.cfd_to_flight_factor,
        )
        budgets.append((budget, mach))
    budget, limiting_mach = min(budgets, key=lambda item: item[0])
    dwell_feasible = dwell_margin > 0.0
    target_feasible = config.target_peak_cfd_cda_m2 <= budget and sprint.reached_target
    mtow_feasible = takeoff_mass <= config.max_takeoff_mass_kg
    return AltitudeResult(
        engine_name=profile.name,
        dry_mass_kg=dry_mass_kg,
        altitude_m=altitude_m,
        takeoff_mass_kg=takeoff_mass,
        mission_fuel_kg=mission_fuel,
        peak_cfd_cda_budget_m2=budget,
        limiting_mach=limiting_mach,
        sprint=sprint,
        dwell_margin_n=dwell_margin,
        dwell_fuel_kg=dwell_fuel,
        target_drag_feasible=target_feasible,
        dwell_feasible=dwell_feasible,
        mtow_feasible=mtow_feasible,
        feasible=target_feasible and dwell_feasible and mtow_feasible,
    )


def run_study(config: StudyConfig, profiles: Sequence[EngineProfile]) -> StudyResult:
    result = StudyResult(config=config, profiles=tuple(profiles))
    masses = _sequence(config.dry_mass_start_kg, config.dry_mass_end_kg, config.dry_mass_step_kg)
    altitudes = _sequence(config.altitude_start_m, config.altitude_end_m, config.altitude_step_m)
    for profile in profiles:
        for dry_mass in masses:
            candidates = [
                evaluate_altitude(profile, config, dry_mass, altitude)
                for altitude in altitudes
            ]
            result.altitudes.extend(candidates)
            result.recommendations.append(
                max(
                    candidates,
                    key=lambda item: (
                        item.feasible,
                        item.peak_cfd_cda_budget_m2,
                        -item.sprint.time_s,
                    ),
                )
            )
    return result


def build_report(result: StudyResult) -> str:
    config = result.config
    lines = [
        "TRANSONIC ALTITUDE AND DRAG-BUDGET TOOL",
        "=" * 44,
        "Engine-agnostic performance-envelope screening",
        "",
        "Controlled interpretation:",
        "  C_D*A budget is peak CFD drag area before the configured CFD-to-flight factor.",
        "  Calibrated-cycle profiles are preliminary estimates, not manufacturer flight decks.",
        "  Thrust-deck extrapolation is prohibited.",
        "",
        f"Mach sweep: {config.mach_start:.2f} to {config.mach_end:.2f}",
        f"Altitude sweep: {config.altitude_start_m:.0f} to {config.altitude_end_m:.0f} m",
        f"Target peak CFD C_D*A: {config.target_peak_cfd_cda_m2 * CM2_PER_M2:.2f} cm^2",
        f"Minimum acceleration gate: {config.minimum_acceleration_m_s2:.2f} m/s^2",
        f"Supersonic dwell: M{config.dwell_mach:.2f} for {config.dwell_time_s:.1f} s",
        f"MTOW gate: {config.max_takeoff_mass_kg:.2f} kg",
        "",
        "RECOMMENDED ALTITUDE BY ENGINE AND DRY MASS",
        "-" * 50,
    ]
    for item in result.recommendations:
        status = "GO" if item.feasible else "NO-GO"
        lines.extend(
            [
                f"{item.engine_name} | dry mass {item.dry_mass_kg:.1f} kg | {status}",
                f"  analysis altitude: {item.altitude_m:.0f} m ({item.altitude_m / 0.3048:.0f} ft)",
                f"  permissible peak CFD C_D*A: {item.peak_cfd_cda_budget_m2 * CM2_PER_M2:.2f} cm^2",
                f"  limiting Mach: {item.limiting_mach:.3f}",
                f"  sprint: {item.sprint.time_s:.2f} s, {item.sprint.distance_m:.0f} m, minimum a={item.sprint.minimum_acceleration_m_s2:.2f} m/s^2",
                f"  mission fuel incl. reserve: {item.mission_fuel_kg:.3f} kg",
                f"  estimated takeoff mass: {item.takeoff_mass_kg:.3f} kg",
                f"  dwell thrust margin: {item.dwell_margin_n:.1f} N",
            ]
        )
    planning = [
        item
        for item in result.recommendations
        if math.isclose(item.dry_mass_kg, config.planning_dry_mass_kg, abs_tol=1e-8)
    ]
    if planning:
        best = max(planning, key=lambda item: (item.feasible, item.peak_cfd_cda_budget_m2))
        lines.extend(
            [
                "",
                "PLANNING-CASE OUTPUT",
                "-" * 20,
                f"Preferred engine within supplied profiles: {best.engine_name}",
                f"Recommended preliminary design altitude: {best.altitude_m:.0f} m ({best.altitude_m / 0.3048:.0f} ft)",
                f"Maximum permissible peak CFD C_D*A: {best.peak_cfd_cda_budget_m2 * CM2_PER_M2:.2f} cm^2",
                f"Target result: {'GO' if best.feasible else 'NO-GO'}",
            ]
        )
    lines.extend(
        [
            "",
            "LIMITATIONS",
            "-" * 11,
            "No result freezes an engine, inlet, nozzle, or outer mold line.",
            "Replace preliminary cycle profiles with manufacturer- or test-backed installed decks before propulsion freeze.",
        ]
    )
    return "\n".join(lines)


def _write_csv(path: Path, rows: Iterable[Mapping[str, Any]], fieldnames: Sequence[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_outputs(result: StudyResult) -> dict[str, Path]:
    output = result.config.output_directory
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "transonic_drag_budget_report.txt"
    report_path.write_text(build_report(result) + "\n", encoding="utf-8")
    summary_path = output / "altitude_summary.csv"
    fields = [
        "engine_name", "dry_mass_kg", "altitude_m", "takeoff_mass_kg",
        "mission_fuel_kg", "permissible_peak_cfd_cda_cm2", "limiting_mach",
        "sprint_time_s", "sprint_distance_m", "minimum_acceleration_m_s2",
        "dwell_margin_n", "target_drag_feasible", "dwell_feasible",
        "mtow_feasible", "go_no_go",
    ]
    rows = (
        {
            "engine_name": item.engine_name,
            "dry_mass_kg": item.dry_mass_kg,
            "altitude_m": item.altitude_m,
            "takeoff_mass_kg": item.takeoff_mass_kg,
            "mission_fuel_kg": item.mission_fuel_kg,
            "permissible_peak_cfd_cda_cm2": item.peak_cfd_cda_budget_m2 * CM2_PER_M2,
            "limiting_mach": item.limiting_mach,
            "sprint_time_s": item.sprint.time_s,
            "sprint_distance_m": item.sprint.distance_m,
            "minimum_acceleration_m_s2": item.sprint.minimum_acceleration_m_s2,
            "dwell_margin_n": item.dwell_margin_n,
            "target_drag_feasible": item.target_drag_feasible,
            "dwell_feasible": item.dwell_feasible,
            "mtow_feasible": item.mtow_feasible,
            "go_no_go": item.feasible,
        }
        for item in result.altitudes
    )
    _write_csv(summary_path, rows, fields)
    recommendation_path = output / "recommendations.csv"
    _write_csv(
        recommendation_path,
        (
            {
                "engine_name": item.engine_name,
                "dry_mass_kg": item.dry_mass_kg,
                "recommended_altitude_m": item.altitude_m,
                "permissible_peak_cfd_cda_cm2": item.peak_cfd_cda_budget_m2 * CM2_PER_M2,
                "estimated_takeoff_mass_kg": item.takeoff_mass_kg,
                "go_no_go": item.feasible,
            }
            for item in result.recommendations
        ),
        [
            "engine_name", "dry_mass_kg", "recommended_altitude_m",
            "permissible_peak_cfd_cda_cm2", "estimated_takeoff_mass_kg", "go_no_go",
        ],
    )
    paths = {"report": report_path, "summary": summary_path, "recommendations": recommendation_path}
    if result.config.write_chart:
        chart_path = output / "drag_budget_envelope.png"
        write_chart(result, chart_path)
        paths["chart"] = chart_path
    return paths


def write_chart(result: StudyResult, path: str | Path) -> None:
    import matplotlib.pyplot as plt

    figure, axis = plt.subplots(figsize=(9.5, 6.0))
    planning_mass = result.config.planning_dry_mass_kg
    for profile in result.profiles:
        points = sorted(
            (
                item for item in result.altitudes
                if item.engine_name == profile.name
                and math.isclose(item.dry_mass_kg, planning_mass, abs_tol=1e-8)
            ),
            key=lambda item: item.altitude_m,
        )
        if not points:
            continue
        altitudes = [point.altitude_m for point in points]
        budgets = [point.peak_cfd_cda_budget_m2 * CM2_PER_M2 for point in points]
        axis.plot(altitudes, budgets, marker="o", label=profile.name)
        axis.fill_between(altitudes, 0.0, budgets, alpha=0.10)
    axis.axhline(
        result.config.target_peak_cfd_cda_m2 * CM2_PER_M2,
        color="black",
        linestyle="--",
        label="CFD drag target",
    )
    axis.set(
        title=f"Transonic Drag-Budget Envelope — {planning_mass:g} kg Dry Mass",
        xlabel="Altitude [m]",
        ylabel="Permissible Peak CFD $C_D A$ [cm²]",
    )
    axis.grid(True, alpha=0.3)
    axis.legend()
    figure.tight_layout()
    figure.savefig(path, dpi=180)
    plt.close(figure)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "config",
        nargs="?",
        default=CONFIG_ROOT / "transonic_drag_budget_baseline.yaml",
        help="study YAML/JSON configuration",
    )
    parser.add_argument("--no-chart", action="store_true", help="skip the envelope chart")
    args = parser.parse_args(argv)
    config, profiles = load_study_config(args.config)
    if args.no_chart:
        config = StudyConfig(**{**config.__dict__, "write_chart": False})
    result = run_study(config, profiles)
    paths = write_outputs(result)
    print(build_report(result))
    print("\nOutputs:")
    for label, path in paths.items():
        print(f"  {label}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

