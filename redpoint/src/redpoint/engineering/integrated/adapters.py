"""Integrated copies of the tool front ends with explicit state propagation.

The original solvers and manual UIs remain untouched.  Each adapter below
constructs an isolated configuration from the workflow project, calls the
corresponding tested solver, and returns only named updates that are meaningful
to downstream stages.
"""

from __future__ import annotations

from .propulsion import effective_duct_diameter_m

from copy import deepcopy
from dataclasses import dataclass, field
import math
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np
import yaml

from ..atmosphere import standard_atmosphere
from ..com_layout import Component, mass_properties, read_layout
from ..constraint_mission_sizing import GRAVITY_M_S2, run_design_space, validate_config as validate_constraint
from ..drag_budget import (
    parse_engine_profiles,
    parse_study_config,
    run_study,
)
from ..lift_area import (
    design_lift_coefficient_limit,
    density_kg_m3,
    minimum_wing_area_m2,
    run_sweep as run_lift_area_sweep,
    validate_config as validate_lift_area,
)
from ..nozzle import parse_cases
from ..nozzle import run_case as run_nozzle_case
from ..transonic.config import parse_drag, parse_engine, parse_flight_condition, parse_mission
from ..transonic.feasibility import analyze as analyze_feasibility
from ..transonic.mission import plan as plan_mission
from ..transonic_sizing import run_sweep as run_transonic_sweep
from ..tvc_sizing import run_sizing as run_tvc_sizing
from ..tvc_sizing import validate_config as validate_tvc
from ..vtol_transition import run_transition
from ..vtol_transition import validate_config as validate_vtol
from ..wing_sizing import run_lift_sweep
from .geometry import geometry_with_defaults, workflow_wing
from .engine_catalog import workflow_engine_profile
from .propulsion import engine_count, installation_totals
from .model import PACKAGE_ROOT, deep_merge, to_builtin


@dataclass(frozen=True)
class AdapterResult:
    summary: str
    updates: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)
    warning: str | None = None


def _path(project: Mapping[str, Any], key: str) -> Path:
    reference = Path(str(project["workflow"]["baseline_configs"][key])).expanduser()
    return reference.resolve() if reference.is_absolute() else (PACKAGE_ROOT / reference).resolve()


def _yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping.")
    data.pop("aircraft_profile", None)
    return data


def _engine_profile_data(project: Mapping[str, Any]) -> dict[str, Any]:
    return _yaml(_path(project, "engine_profiles"))


def _nearest(items: list[Any], score: Callable[[Any], tuple | float]) -> Any:
    if not items:
        raise ValueError("The tool returned no candidate results.")
    return min(items, key=score)


def run_constraint_mission(project: Mapping[str, Any]) -> AdapterResult:
    aircraft = project["aircraft"]
    wing = project["wing"]
    flight = project["flight_condition"]
    mission = project["mission"]
    propulsion = project["propulsion"]
    aero = project["aerodynamics"]
    config = _yaml(_path(project, "constraint_mission"))
    config = deep_merge(
        config,
        {
            "geometry": {
                "aspect_ratio": float(wing["aspect_ratio"]),
                "quarter_chord_sweep_deg": float(wing["quarter_chord_sweep_deg"]),
            },
            "low_speed": {
                "altitude_m": float(flight["low_speed_altitude_m"]),
                "maximum_lift_coefficient": float(aero["maximum_lift_coefficient"]),
                "maximum_stall_speed_m_s": float(flight["maximum_stall_speed_m_s"]),
            },
            "mission": {
                "target_acceleration_m_s2": float(mission["target_acceleration_m_s2"]),
                "supersonic_dwell_time_s": float(mission["dwell_time_s"]),
                "maximum_dynamic_pressure_pa": float(
                    project["workflow"].get("maximum_dynamic_pressure_pa", 50_000.0)
                ),
            },
            "aerodynamics": {
                "zero_lift_drag_coefficient": float(aero["zero_lift_drag_coefficient"]),
                "oswald_efficiency": float(aero["oswald_efficiency"]),
                "wave_drag": {"peak_delta_cd": float(aero["peak_wave_drag_delta_cd"])},
            },
            "propulsion": {
                "available_net_thrust_n": installation_totals(project)["installed_static_thrust_n"],
                "usable_fuel_kg": float(mission["usable_fuel_kg"]),
            },
        },
    )
    fixed_dimensions = wing.get("sizing_mode") == "root_chord" or (
        wing.get("kind") == "double_delta" and project["geometry"]["wing"]["double_delta"]["chord_mode"] == "explicit"
    )
    if fixed_dimensions:
        # A trade sweep must not replace dimensions the user chose to hold.
        mass = float(aircraft["design_mass_kg"])
        loading = mass*GRAVITY_M_S2/float(wing["area_m2"])
        config["design_space"].update(
            mass_kg={"minimum": mass, "maximum": mass, "points": 1},
            wing_loading_n_m2={"minimum": loading, "maximum": loading, "points": 1})
    validate_constraint(config)
    candidates = run_design_space(config)
    dry_mass = float(aircraft["dry_mass_kg"])
    physical = [item for item in candidates if item.mass_kg >= dry_mass]
    feasible = [item for item in physical if item.overall_feasible]
    target_mass = float(aircraft["design_mass_kg"])
    target_area = float(wing["area_m2"])
    target_altitude = float(flight["altitude_m"])

    def score(item: Any) -> tuple[float, float, float]:
        return (
            abs(item.mass_kg - target_mass) / max(target_mass, 1.0),
            abs(item.wing_area_m2 - target_area) / max(target_area, 0.01),
            abs(item.altitude_m - target_altitude) / max(target_altitude, 1000.0),
        )

    selected_pool = feasible or physical
    selected = _nearest(selected_pool, score)
    warning = None if feasible else (
        "No fully feasible constraint point at or above dry mass was found; "
        "the nearest physically consistent point was retained."
    )
    updates = {
        "aircraft": {
            "design_mass_kg": selected.mass_kg,
            "operating_mass_kg": selected.mass_kg,
        },
        "wing": {
            "area_m2": selected.wing_area_m2,
            "span_m": selected.span_m,
            "semi_span_m": selected.span_m / 2.0,
        },
        "flight_condition": {"altitude_m": selected.altitude_m},
        "mission": {
            "constraint_fuel_kg": selected.mission_fuel_kg,
            "constraint_distance_m": selected.total_mission_distance_m,
        },
        "propulsion": {"required_net_thrust_n": selected.peak_required_thrust_n},
    }
    if fixed_dimensions:
        updates["wing"] = {key: wing[key] for key in ("area_m2", "span_m", "semi_span_m")}
    return AdapterResult(
        summary=(
            f"Selected {selected.mass_kg:.2f} kg, {selected.wing_area_m2:.4f} m² at "
            f"{selected.altitude_m:.0f} m; required thrust {selected.peak_required_thrust_n:.1f} N."
        ),
        updates=updates,
        outputs={
            "candidate_count": len(candidates),
            "feasible_count": len(feasible),
            "selected": to_builtin(selected),
        },
        warning=warning,
    )


def run_lift_area(project: Mapping[str, Any]) -> AdapterResult:
    aircraft = project["aircraft"]
    wing = project["wing"]
    flight = project["flight_condition"]
    aero = project["aerodynamics"]
    config = _yaml(_path(project, "lift_area"))
    current_area = float(wing["area_m2"])
    launch_speed = float(flight["launch_speed_m_s"])
    config = deep_merge(
        config,
        {
            "aircraft": {
                "mass_kg": float(aircraft["design_mass_kg"]),
                "maximum_lift_coefficient": float(aero["maximum_lift_coefficient"]),
            },
            "atmosphere": {
                "mode": "isa_altitude",
                "altitude_m": float(flight["low_speed_altitude_m"]),
            },
            "sweep": {
                "area_minimum_m2": max(0.001, min(current_area * 0.25, current_area - 0.001)),
                "area_maximum_m2": max(current_area * 1.50, current_area + 0.01),
                "velocity_minimum_m_s": min(launch_speed, float(config["sweep"]["velocity_minimum_m_s"])),
                "velocity_maximum_m_s": max(launch_speed, float(config["sweep"]["velocity_maximum_m_s"])),
            },
        },
    )
    validate_lift_area(config)
    points = run_lift_area_sweep(config)
    density = density_kg_m3(config)
    cl_design = design_lift_coefficient_limit(
        float(aero["maximum_lift_coefficient"]),
        float(config["aircraft"]["stall_speed_margin_percent"]),
    )
    required_area = minimum_wing_area_m2(
        float(aircraft["design_mass_kg"]),
        density,
        launch_speed,
        cl_design,
        load_factor=float(config["aircraft"]["load_factor"]),
    )
    fixed_dimensions = wing.get("sizing_mode") == "root_chord" or (
        wing.get("kind") == "double_delta" and project["geometry"]["wing"]["double_delta"]["chord_mode"] == "explicit")
    if fixed_dimensions and required_area > current_area:
        raise ValueError(f"Required exposed wing area is {required_area:.4f} m²; fixed wing dimensions provide {current_area:.4f} m². Increase chord/span or select area sizing.")
    selected_area = max(current_area, required_area)
    warning = None
    if required_area > current_area:
        warning = "Wing area increased to satisfy the low-speed lift constraint."
    return AdapterResult(
        summary=(
            f"Minimum exposed area at {launch_speed:.1f} m/s is {required_area:.4f} m²; "
            f"workflow area is {selected_area:.4f} m²."
        ),
        updates={
            "wing": {"area_m2": selected_area, "minimum_required_area_m2": required_area},
            "aerodynamics": {"design_lift_coefficient": cl_design},
        },
        outputs={"sweep_point_count": len(points), "air_density_kg_m3": density,
                 "area_basis": "exposed", "reference_area_m2": selected_area},
        warning=warning,
    )


def run_wing_sizing(project: Mapping[str, Any]) -> AdapterResult:
    project = geometry_with_defaults(project)
    wing = workflow_wing(project)
    planform = wing.planform
    config = deep_merge(_yaml(_path(project, "wing_sizing")), {
        "aircraft": {"mass_kg": float(project["aircraft"]["design_mass_kg"]),
                     "maximum_wing_area_m2": planform.total_area_m2},
        "lift_sweep": {"air_density_kg_m3": standard_atmosphere(float(project["flight_condition"]["low_speed_altitude_m"])).density_kg_m3,
                       "usable_lift_coefficient": float(project["aerodynamics"]["maximum_lift_coefficient"])},
    })
    sweep = run_lift_sweep(config)
    return AdapterResult(
        summary=(f"Solved {planform.kind} wing: exposed area {planform.total_area_m2:.4f} m²; "
                 f"tip-to-tip span {2*planform.semi_span_m:.3f} m; "
                 f"MAC {planform.mean_aerodynamic_chord_m:.3f} m; AR {planform.aspect_ratio:.2f}."),
        updates={"wing": {
            "area_basis": "exposed", "area_m2": planform.total_area_m2,
            "reference_area_m2": planform.total_area_m2, "gross_area_m2": wing.gross_area_m2,
            "span_m": 2*planform.semi_span_m, "semi_span_m": planform.semi_span_m,
            "aspect_ratio": planform.aspect_ratio, "root_chord_m": planform.root_chord_m,
            "tip_chord_m": planform.tip_chord_m,
            "mean_aerodynamic_chord_m": planform.mean_aerodynamic_chord_m,
            "quarter_chord_sweep_deg": planform.quarter_chord_sweep_deg,
        }},
        outputs={"lift_sweep_point_count": len(sweep), "planform": to_builtin(planform),
                 "exposed_area_m2": planform.total_area_m2,
                 "aerodynamic_reference_area_m2": planform.total_area_m2,
                 "gross_area_m2": wing.gross_area_m2,
                 "area_basis": "exposed horizontal projection of both wings",
                 "coefficient_basis": "Lift and wing-referenced drag coefficients use exposed area; no fuselage lift is credited by the area sizing calculation."},
    )


def run_transonic_sizing(project: Mapping[str, Any]) -> AdapterResult:
    aircraft = project["aircraft"]
    wing = project["wing"]
    flight = project["flight_condition"]
    mission = project["mission"]
    aero = project["aerodynamics"]
    config = _yaml(_path(project, "transonic_sizing"))
    target_mach = float(flight["mach"])
    config = deep_merge(
        config,
        {
            "aircraft": {
                "mass_kg": float(aircraft["design_mass_kg"]),
                "wing_area_m2": float(wing["area_m2"]),
                "aspect_ratio": float(wing["aspect_ratio"]),
                "quarter_chord_sweep_deg": float(wing["quarter_chord_sweep_deg"]),
            },
            "analysis": {
                "mach_start": min(0.80, target_mach),
                "mach_end": max(1.10, target_mach),
                "altitudes_m": [float(flight["altitude_m"])],
                "target_acceleration_m_s2": float(mission["target_acceleration_m_s2"]),
            },
            "aerodynamics": {
                "zero_lift_drag_coefficient": float(aero["zero_lift_drag_coefficient"]),
                "oswald_efficiency": float(aero["oswald_efficiency"]),
                "wave_drag": {"peak_delta_cd": float(aero["peak_wave_drag_delta_cd"])},
            },
        },
    )
    points = run_transonic_sweep(config)
    selected = _nearest(points, lambda item: abs(item.mach - target_mach))
    peak = max(points, key=lambda item: item.required_net_thrust_n)
    low_order_cda = selected.total_drag_coefficient * float(wing["area_m2"])
    return AdapterResult(
        summary=(
            f"At M{selected.mach:.3f}/{selected.altitude_m:.0f} m: drag "
            f"{selected.total_drag_n:.1f} N, required net thrust {selected.required_net_thrust_n:.1f} N."
        ),
        updates={
            "aerodynamics": {
                "low_order_cda_m2": low_order_cda,
                "target_dynamic_pressure_pa": selected.dynamic_pressure_pa,
                "target_lift_coefficient": selected.lift_coefficient,
            },
            "propulsion": {
                "required_net_thrust_n": selected.required_net_thrust_n,
                "peak_required_net_thrust_n": peak.required_net_thrust_n,
            },
        },
        outputs={"point_count": len(points), "target_point": to_builtin(selected), "peak_point": to_builtin(peak)},
    )


def run_drag_budget(project: Mapping[str, Any]) -> AdapterResult:
    aircraft = project["aircraft"]
    flight = project["flight_condition"]
    mission = project["mission"]
    aero = project["aerodynamics"]
    propulsion = project["propulsion"]
    data = _yaml(_path(project, "drag_budget"))
    dry_mass = float(aircraft["dry_mass_kg"])
    data = deep_merge(
        data,
        {
            "sweep": {
                "dry_mass_start_kg": dry_mass,
                "dry_mass_end_kg": dry_mass,
                "planning_dry_mass_kg": dry_mass,
                "mach_end": max(1.10, float(flight["mach"])),
            },
            "drag": {
                "target_peak_cfd_cda_cm2": float(aero["cfd_cda_m2"]) * 10_000.0,
                "cfd_to_flight_factor": float(aero["cfd_to_flight_factor"]),
            },
            "mission": {
                "minimum_acceleration_m_s2": float(mission["target_acceleration_m_s2"]),
                "dwell_mach": float(flight["mach"]),
                "dwell_time_s": float(mission["dwell_time_s"]),
                "fuel_reserve_fraction": float(mission["fuel_reserve_fraction"]),
                "max_takeoff_mass_kg": float(aircraft["maximum_takeoff_mass_kg"]),
            },
        },
    )
    config = parse_study_config(data, base_directory=PACKAGE_ROOT)
    active_profiles = (workflow_engine_profile(project),)
    result = run_study(config, active_profiles)
    recommendations = result.recommendations
    selected = max(
        recommendations,
        key=lambda item: (item.feasible, item.peak_cfd_cda_budget_m2, -item.sprint.time_s),
    )
    selected_profile = next(item for item in active_profiles if item.name == selected.engine_name)
    warning = None if selected.feasible else "No drag-budget recommendation passed every feasibility gate."
    return AdapterResult(
        summary=(
            f"{engine_count(project)} × {selected.engine_name}: selected {selected.altitude_m:.0f} m, mission fuel "
            f"{selected.mission_fuel_kg:.2f} kg, CFD C_D·A budget "
            f"{selected.peak_cfd_cda_budget_m2 * 10_000:.2f} cm²."
        ),
        updates={
            "flight_condition": {"altitude_m": selected.altitude_m},
            "aircraft": {"operating_mass_kg": selected.takeoff_mass_kg},
            "mission": {"calculated_fuel_kg": selected.mission_fuel_kg},
            "aerodynamics": {"permissible_cfd_cda_m2": selected.peak_cfd_cda_budget_m2},
            "propulsion": {
                "name": selected_profile.name,
                "selected_model": selected_profile.model,
            },
        },
        outputs={
            "installation_totals": installation_totals(project),
            "recommendation_count": len(recommendations),
            "selected": to_builtin(selected),
        },
        warning=warning,
    )


def run_transonic_feasibility(project: Mapping[str, Any]) -> AdapterResult:
    aircraft = project["aircraft"]
    flight = project["flight_condition"]
    mission = project["mission"]
    propulsion = project["propulsion"]
    aero = project["aerodynamics"]
    config = _yaml(_path(project, "transonic_feasibility"))
    engine_update = {
        "name": str(propulsion["name"]),
        "diameter_mm": float(propulsion["diameter_mm"]),
        "length_mm": float(propulsion["length_mm"]),
        "weight_g": installation_totals(project)["engine_mass_kg"] * 1000.0,
        "max_rpm": float(propulsion["max_rpm"]),
        "static_thrust_n": installation_totals(project)["static_thrust_n"],
        "installation_efficiency": float(propulsion["installed_thrust_factor"]),
        "thrust_uncertainty_fraction": float(propulsion["thrust_uncertainty_fraction"]),
        "fuel_consumption_g_min": installation_totals(project)["fuel_consumption_g_min"],
    }
    if propulsion.get("egt_c") is not None:
        engine_update["egt_c"] = float(propulsion["egt_c"])
    else:
        engine_update.pop("egt_c", None)
    config = deep_merge(
        config,
        {
            "engine": engine_update,
            "flight_condition": {"mach": float(flight["mach"]), "altitude_m": float(flight["altitude_m"])},
            "drag": {"cda_cfd_m2": float(aero["cfd_cda_m2"])},
            "mission": {
                "launch_speed_m_s": float(flight["launch_speed_m_s"]),
                "dry_mass_kg": float(aircraft["dry_mass_kg"]),
                "engine_weight_included": True,
                "target_mach": float(flight["mach"]),
                "hold_duration_s": float(mission["hold_duration_s"]),
            },
        },
    )
    config["flight_condition"].pop("altitude_ft", None)
    config["drag"].pop("cda_cfd_cm2", None)
    if propulsion.get("egt_c") is None:
        config["engine"].pop("egt_c", None)
    engine = parse_engine(config)
    mach, altitude = parse_flight_condition(config)
    drag = parse_drag(config)
    feasibility = analyze_feasibility(engine, drag, altitude, mach)
    inputs = parse_mission(config, engine, mach, altitude)
    mission_result = None if inputs is None else plan_mission(inputs, engine, drag, feasibility)
    updates: dict[str, Any] = {
        "propulsion": {
            "feasibility_verdict": feasibility.verdict.value,
            "conservative_dry_margin_n": feasibility.margin_dry_conservative_n,
            "conservative_afterburning_margin_n": feasibility.margin_ab_conservative_n,
        }
    }
    if mission_result is not None:
        updates = deep_merge(
            updates,
            {
                "mission": {"calculated_fuel_kg": mission_result.fuel_kg},
                "aircraft": {"operating_mass_kg": mission_result.gross_mass_kg},
            },
        )
    warning = None
    if feasibility.verdict.value == "redesign airframe":
        warning = "The conservative transonic feasibility screen requires redesign."
    return AdapterResult(
        summary=(
            f"{engine_count(project)} engine(s); verdict {feasibility.verdict.value}; conservative dry margin "
            f"{feasibility.margin_dry_conservative_n:.1f} N"
            + (
                f", planned fuel {mission_result.fuel_kg:.2f} kg."
                if mission_result is not None
                else "."
            )
        ),
        updates=updates,
        outputs={
            "feasibility": {
                "verdict": feasibility.verdict.value,
                "drag_n": feasibility.f_drag_n,
                "dry_thrust_n": feasibility.f_dry_conservative_n,
                "afterburning_thrust_n": feasibility.f_ab_conservative_n,
                "dry_thrust_to_drag": feasibility.td_dry_conservative,
                "afterburning_thrust_to_drag": feasibility.td_ab_conservative,
            },
            "mission": None
            if mission_result is None
            else {
                "fuel_kg": mission_result.fuel_kg,
                "gross_mass_kg": mission_result.gross_mass_kg,
                "reserve_kg": mission_result.reserve_kg,
                "total_time_s": mission_result.total_time_s,
                "converged": mission_result.converged,
            },
        },
        warning=warning,
    )


def run_mass_properties(project: Mapping[str, Any]) -> AdapterResult:
    aircraft = project["aircraft"]
    configured = project["mass_properties"]
    layout_file = configured.get("layout_file")
    if layout_file:
        path = Path(str(layout_file)).expanduser()
        path = path.resolve() if path.is_absolute() else (PACKAGE_ROOT / path).resolve()
        properties = read_layout(path)
        source = f"component layout {path.name}"
        mode = "layout"
    else:
        mass = float(aircraft["operating_mass_kg"])
        length = float(aircraft["body_length_m"])
        width = float(aircraft["body_width_m"])
        height = float(aircraft["body_height_m"])
        center = [length / 2.0, 0.0, 0.0]
        gimbal = [length * 0.95, 0.0, 0.0]
        component = Component(
            name="workflow equivalent body",
            ctype="box",
            pos=center,
            dims={"lx": length, "ly": width, "lz": height},
            mass_mode="direct",
            mass_direct=mass,
        )
        properties = mass_properties([component], gimbal)
        source = "equivalent-body estimate"
        mode = "estimate"
    inertia = np.asarray(properties["inertia_kg_m2"], dtype=float)
    center = np.asarray(properties["com_m"], dtype=float)
    gimbal = np.asarray(properties["gimbal_m"], dtype=float)
    total_mass = float(properties["total_mass_kg"])
    warning = (
        "Mass properties are an equivalent-body estimate; import a CoM layout before control release."
        if mode == "estimate"
        else None
    )
    return AdapterResult(
        summary=(
            f"{source}: {total_mass:.2f} kg, CoM x={center[0]:.3f} m, "
            f"Ixx/Iyy/Izz={inertia[0,0]:.3f}/{inertia[1,1]:.3f}/{inertia[2,2]:.3f} kg·m²."
        ),
        updates={
            "aircraft": {"operating_mass_kg": total_mass},
            "mass_properties": {
                "mode": mode,
                "total_mass_kg": total_mass,
                "center_of_mass_m": center.tolist(),
                "gimbal_m": gimbal.tolist(),
                "com_to_gimbal_m": float(properties["tvc_axial_lever_arm_m"]),
                "thrust_axis_offset_m": float(properties["thrust_axis_offset_m"]),
                "roll_kg_m2": float(inertia[0, 0]),
                "pitch_kg_m2": float(inertia[1, 1]),
                "yaw_kg_m2": float(inertia[2, 2]),
                "inertia_tensor_kg_m2": inertia.tolist(),
            },
        },
        outputs={"source": source, "mode": mode},
        warning=warning,
    )


def run_tvc(project: Mapping[str, Any]) -> AdapterResult:
    if engine_count(project) == 2:
        return AdapterResult(
            summary="Twin-engine TVC allocation is pending.",
            updates={"controls": {"tvc_screening_feasible": None, "tvc_vane_area_each_m2": None,
                                  "tvc_net_thrust_n": None, "tvc_governing_movement": None}},
            outputs={"supported": False, "engine_count": 2},
            warning="The current TVC solver assumes one nozzle. Twin-engine vane allocation and differential thrust require a separate model.",
        )
    aircraft = project["aircraft"]
    mass = project["mass_properties"]
    propulsion = project["propulsion"]
    config = _yaml(_path(project, "tvc_sizing"))
    config = deep_merge(
        config,
        {
            "vehicle": {
                "mass_kg": float(mass.get("total_mass_kg", aircraft["operating_mass_kg"])),
                "com_to_gimbal_m": max(1e-6, float(mass["com_to_gimbal_m"])),
                "vane_arm_m": max(1e-6, float(mass["com_to_gimbal_m"])),
            },
            "inertia": {
                "roll_kg_m2": float(mass["roll_kg_m2"]),
                "pitch_kg_m2": float(mass["pitch_kg_m2"]),
                "yaw_kg_m2": float(mass["yaw_kg_m2"]),
            },
            "propulsion": {
                "thrust_n": float(propulsion["static_thrust_n"]),
                "duct_diameter_m": effective_duct_diameter_m(project),
                "installed_thrust_factor": float(propulsion["installed_thrust_factor"]),
            },
        },
    )
    config["propulsion"].pop("thrust_gf", None)
    validate_tvc(config)
    result = run_tvc_sizing(config)
    warning = None if result["screening_feasible"] else "The TVC vane screening gates did not all pass."
    return AdapterResult(
        summary=(
            f"Governing {result['governing_movement']} vane area {result['A_fin_m2'] * 1e4:.2f} cm²; "
            f"net T/W {result['TWR_net']:.2f}; screening feasible={result['screening_feasible']}."
        ),
        updates={
            "controls": {
                "tvc_vane_area_each_m2": result["A_fin_m2"],
                "tvc_governing_movement": result["governing_movement"],
                "tvc_net_thrust_n": result["T_net_N"],
                "tvc_screening_feasible": result["screening_feasible"],
            }
        },
        outputs={
            key: to_builtin(result[key])
            for key in (
                "configuration",
                "governing_movement",
                "A_fin_m2",
                "A_frac_worst",
                "T_net_N",
                "TWR_net",
                "screening_feasible",
            )
        },
        warning=warning,
    )


def run_vtol(project: Mapping[str, Any]) -> AdapterResult:
    aircraft = project["aircraft"]
    wing = project["wing"]
    flight = project["flight_condition"]
    aero = project["aerodynamics"]
    propulsion = project["propulsion"]
    mass = project["mass_properties"]
    config = _yaml(_path(project, "vtol_transition"))
    area = float(wing["area_m2"])
    config = deep_merge(
        config,
        {
            "vehicle": {
                "mass_kg": float(mass.get("total_mass_kg", aircraft["operating_mass_kg"])),
                "maximum_thrust_kgf": installation_totals(project)["static_thrust_n"] / 9.80665,
                "installed_thrust_factor": float(propulsion["installed_thrust_factor"]),
                "fuselage_planform_area_m2": float(aircraft["fuselage_planform_area_m2"]),
            },
            "wing_sweep": {"area_minimum_m2": area, "area_maximum_m2": area, "area_points": 1},
            "aerodynamics": {
                "normal_force_coefficient_90": float(aero["normal_force_coefficient_90"]),
                "fixed_axial_drag_area_m2": float(aero["fixed_axial_drag_area_m2"]),
                "wing_axial_drag_coefficient": float(aero["wing_axial_drag_coefficient"]),
            },
            "atmosphere": {"mode": "isa", "altitude_m": float(flight["low_speed_altitude_m"])},
        },
    )
    validate_vtol(config)
    attitude, cases = run_transition(config)
    case = cases[0]
    warning = None if case.transition_complete else "VTOL transition did not meet the completion targets."
    return AdapterResult(
        summary=(
            f"Initial pitch {attitude.initial_pitch_deg:.1f}°, installed T/W {attitude.thrust_to_weight:.2f}; "
            + (
                f"transition in {case.transition_time_s:.2f} s over {case.transition_distance_m:.1f} m."
                if case.transition_complete
                else "transition incomplete."
            )
        ),
        updates={
            "controls": {
                "vtol_initial_pitch_deg": attitude.initial_pitch_deg,
                "vtol_thrust_to_weight": attitude.thrust_to_weight,
                "vtol_transition_complete": case.transition_complete,
                "vtol_transition_time_s": case.transition_time_s,
                "vtol_transition_distance_m": case.transition_distance_m,
                "vtol_transition_speed_m_s": case.transition_speed_m_s,
            }
        },
        outputs={
            "wing_area_m2": case.wing_area_m2,
            "transition_complete": case.transition_complete,
            "transition_time_s": case.transition_time_s,
            "transition_distance_m": case.transition_distance_m,
            "transition_speed_m_s": case.transition_speed_m_s,
            "peak_required_pitch_rate_deg_s": case.peak_required_pitch_rate_deg_s,
            "rate_limit_satisfied": case.rate_limit_satisfied,
        },
        warning=warning,
    )


def run_nozzle(project: Mapping[str, Any]) -> AdapterResult:
    flight = project["flight_condition"]
    nozzle = project["nozzle"]
    raw = _yaml(_path(project, "nozzle"))
    cases = parse_cases({"cases": raw.get("cases")}, schema_version=int(raw.get("schema_version", 1)))
    case = deepcopy(cases[0])
    overrides = {
        key: nozzle[key]
        for key in (
            "flow_sizing_mode",
            "exhaust_mass_flow_kg_s",
            "throat_area_m2",
            "total_pressure_pa",
            "total_temperature_k",
            "gamma",
            "gas_constant_j_kg_k",
            "exit_mode",
            "exit_area_ratio",
            "contour",
        )
        if key in nozzle
    }
    overrides.update(
        {
            "name": "integrated_design_point",
            "atmosphere_mode": "isa",
            "altitude_m": float(flight["altitude_m"]),
            "flight_mach": float(flight["mach"]),
        }
    )
    case.update(overrides)
    result = run_nozzle_case(case)
    solution = result["sol"]
    performance = result["performance"]
    warning = "; ".join(result["alerts"]) if result["alerts"] else None
    return AdapterResult(
        summary=(
            f"Per-engine nozzle: {solution.regime}; throat {solution.geometry.throat_diameter_m * 1000:.1f} mm, "
            f"exit {solution.geometry.exit_diameter_m * 1000:.1f} mm, gross thrust "
            f"{performance.gross_nozzle_thrust_n:.1f} N."
        ),
        updates={
            "nozzle": {
                "solved_throat_area_m2": solution.geometry.throat_area_m2,
                "solved_exit_area_m2": solution.geometry.exit_area_m2,
                "gross_thrust_n": performance.gross_nozzle_thrust_n,
                "net_stream_thrust_n": performance.net_stream_thrust_n,
                "regime": solution.regime,
            }
        },
        outputs={
            "regime": solution.regime,
            "choked": solution.choked,
            "exit_mach": solution.exit_mach,
            "throat_diameter_m": solution.geometry.throat_diameter_m,
            "exit_diameter_m": solution.geometry.exit_diameter_m,
            "engine_count": engine_count(project),
            "installation_gross_nozzle_thrust_n": engine_count(project) * performance.gross_nozzle_thrust_n,
            "gross_nozzle_thrust_n": performance.gross_nozzle_thrust_n,
            "net_stream_thrust_n": performance.net_stream_thrust_n,
            "alerts": list(result["alerts"]),
        },
        warning=warning,
    )


ADAPTERS: dict[str, Callable[[Mapping[str, Any]], AdapterResult]] = {
    "constraint_mission": run_constraint_mission,
    "lift_area": run_lift_area,
    "wing_sizing": run_wing_sizing,
    "transonic_sizing": run_transonic_sizing,
    "drag_budget": run_drag_budget,
    "transonic_feasibility": run_transonic_feasibility,
    "mass_properties": run_mass_properties,
    "tvc_sizing": run_tvc,
    "vtol_transition": run_vtol,
    "nozzle": run_nozzle,
}

