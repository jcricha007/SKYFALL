"""Parametric aircraft wireframe shared by the GUI and CAD exporters.

The geometry model deliberately contains no Tk or CAD-kernel code.  It turns
the controlled workflow project into named three-dimensional curves in metres;
renderers and exporters consume those same curves so the preview and exported
reference geometry cannot drift apart.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from functools import lru_cache
import math
from typing import Any, Mapping, Sequence

from ..wing_sizing import Planform, _planform_reference_geometry, build_planform
from .installation_geometry import installation_settings, expand_fuselage_stations, append_external_nacelles
from .propulsion import engine_count, installation_totals, effective_duct_diameter_m
from .airfoils import AirfoilProfile, blend_airfoils, resolve_airfoil
from .scoop_geometry import SCOOP_DEFAULTS, DIVERTER_DEFAULTS
from .fuselage_envelope import DEFAULT_ENVELOPE, envelope_from_project
from .fuselage_sections import base_planform, elliptical_station, fuselage_planform_area
from .aft_engine_bay import DEFAULT_AFT_BAY
from .tail_planform_edit import resolved_tail, tail_stations as vertical_tail_stations


Point3D = tuple[float, float, float]


class WingAttachmentError(ValueError):
    """A wing cannot attach to the current fuselage envelope."""


DEFAULT_GEOMETRY: dict[str, Any] = {
    "coordinate_system": {
        "origin": "nose_centerline",
        "x_axis": "aft",
        "y_axis": "right",
        "z_axis": "up",
        "units": "m",
    },
    "fuselage": {
        "base_planform": "circle",
        "profile_mode": "stations",
        "envelope": DEFAULT_ENVELOPE,
        "aft_bay": DEFAULT_AFT_BAY,
        "station_point_count": 32,
        "shape_exponent_override": None,
        "guide_count": 8,
        "stations": [
            {"x_fraction": 0.00, "width_fraction": 0.62, "upper_fraction": 0.30, "lower_fraction": 0.25, "shape_exponent": 2.2},
            {"x_fraction": 0.08, "width_fraction": 0.82, "upper_fraction": 0.42, "lower_fraction": 0.34, "shape_exponent": 2.4},
            {"x_fraction": 0.24, "width_fraction": 1.00, "upper_fraction": 0.55, "lower_fraction": 0.45, "shape_exponent": 2.7},
            {"x_fraction": 0.58, "width_fraction": 0.92, "upper_fraction": 0.52, "lower_fraction": 0.42, "shape_exponent": 2.6},
            {"x_fraction": 0.82, "width_fraction": 0.66, "upper_fraction": 0.42, "lower_fraction": 0.34, "shape_exponent": 2.3},
            {"x_fraction": 1.00, "width_fraction": 0.20, "upper_fraction": 0.18, "lower_fraction": 0.15, "shape_exponent": 2.0},
        ],
    },
    "nose": {
        "mode": "front_inlet",
        "length_fraction": 0.10,
        "tip_scale": 0.015,
        "station_count": 5,
        "inlet_lip_length_m": 0.16,
        "inlet_lip_station_count": 6,
        "inlet_lip_curvature": 1.0,
        "inlet_lip_profile": "smooth",
        "inlet_lip_shape_power": 2.0,
    },
    "hood_scoop": {
        "enabled": False,
        "center_x_fraction": 0.32,
        "center_y_m": 0.0,
        "length_m": 0.30,
        "width_m": 0.16,
        "height_m": 0.07,
        "throat_diameter_m": 0.14,
        "duct_to_engine": True,
        "section_count": 5,
        "diverter": DIVERTER_DEFAULTS,
    },
    "belly_scoop": {
        "enabled": False,
        "center_x_fraction": 0.32,
        "center_y_m": 0.0,
        "length_m": 0.30,
        "width_m": 0.16,
        "height_m": 0.07,
        "throat_diameter_m": 0.14,
        "duct_to_engine": True,
        "section_count": 5,
        "diverter": DIVERTER_DEFAULTS,
    },
    "side_scoop": {**SCOOP_DEFAULTS, "diverter": DIVERTER_DEFAULTS},
    "airfoil_catalog": {},
    "control_surfaces": {
        "vertical_tail": {
            "enabled": False,
            "inboard_span_fraction": 0.45,
            "outboard_span_fraction": 0.92,
            "chord_fraction": 0.22,
            "perpendicular_front_edge": False,
            "deflection_deg": 0.0,
            "gap_m": 0.002,
        },
        "wing": {
            "enabled": False,
            "inboard_span_fraction": 0.45,
            "outboard_span_fraction": 0.92,
            "chord_fraction": 0.22,
            "perpendicular_front_edge": False,
            "deflection_deg": 0.0,
            "gap_m": 0.002,
        },
    },
    "wing": {
        "horizontal_te": False,
        "align_aft_to_tail": False,
        "root_le_x_fraction": 0.28,
        "tip_chord_m": 0.08,
        "mount_z_m": 0.0,
        "root_clearance_m": 0.0,
        "dihedral_deg": 1.5,
        "root_incidence_deg": 0.0,
        "tip_incidence_deg": 0.0,
        "root_airfoil": "NACA 0008",
        "tip_airfoil": "NACA 0008",
        "airfoil_thickness_ratio": 0.08,
        "airfoil_point_count": 32,
        "spanwise_section_count": 7,
        "double_delta": {
            "break_fraction": 0.42,
            "inboard_sweep_deg": 62.0,
            "outboard_sweep_deg": 38.0,
            "chord_mode": "derived",
            "inboard_root_chord_m": 1.22,
            "break_chord_m": 0.47,
            "outboard_root_chord_m": 0.47,
            "break_transition_span_m": 0.01,
        },
    },
    "horizontal_tail": {
        "enabled": False,
        "root_le_x_fraction": 0.78,
        "area_m2": 0.10,
        "aspect_ratio": 4.0,
        "taper_ratio": 0.45,
        "quarter_chord_sweep_deg": 32.0,
        "dihedral_deg": 0.0,
        "incidence_deg": 0.0,
        "root_airfoil": "NACA 0008",
        "tip_airfoil": "NACA 0008",
        "airfoil_thickness_ratio": 0.08,
        "mount_z_m": 0.0,
        "root_clearance_m": 0.0,
        "root_fairing_fraction": 0.08,
        "spanwise_section_count": 6,
    },
    "vertical_tail": {
        "kind": "delta",
        "horizontal_te": False,
        "align_aft_to_tail": False,
        "double_delta": {"chord_mode":"derived", "inboard_sweep_deg":55., "outboard_sweep_deg":25.,
            "break_fraction":.5, "inboard_root_chord_m":.5, "break_chord_m":.25,
            "outboard_root_chord_m":.2, "break_transition_span_m":.02},
        "enabled": True,
        "configuration": "vertical",
        "cant_deg": 0.0,
        "count": 1,
        "root_le_x_fraction": 0.69,
        "each_area_m2": 0.075,
        "sizing_mode": "area",
        "root_chord_m": 0.32,
        "tip_chord_m": 0.12,
        "span_m": 0.34,
        "aspect_ratio": 1.55,
        "taper_ratio": 0.38,
        "quarter_chord_sweep_deg": 38.0,
        "lateral_fraction_of_semispan": 0.38,
        "root_airfoil": "NACA 0008",
        "tip_airfoil": "NACA 0008",
        "airfoil_thickness_ratio": 0.08,
        "mount_z_m": 0.0,
        "root_clearance_m": 0.0,
        "root_fairing_fraction": 0.08,
        "spanwise_section_count": 6,
    },
    "inlet": {
        "type": "legacy",
        "passage_mode": "throat",
        "section_count": 9,
        "center_y_m": 0.0,
        "center_z_m": 0.0,
        "mass_flow_target_kg_s": 0.0,
        "flow_density_kg_m3": 1.225,
        "capture_velocity_m_s": 0.0,
        "max_diffuser_half_angle_deg": 7.0,
        "throat_x_m": 0.18,
        "throat_diameter_m": 0.11,
        "exit_x_m": 0.60,
        "aerospike": {
            "enabled": False,
            "tip_x_m": 0.02,
            "length_m": 0.20,
            "tip_radius_m": 0.003,
            "base_diameter_m": 0.045,
            "profile_exponent": 1.0,
        },
    },
    "propulsion": {
        "engine_center_x_fraction": 0.72,
        "engine_center_z_m": 0.0,
        "engine_spacing_m": 0.18,
        "installation_mode": "fixed",
        "installation_clearance_m": 0.015,
        "fuselage_blend_length_m": 0.30,
        "nacelle_wall_thickness_m": 0.003,
        "pylon_thickness_m": 0.012,
        "engine_inlet_diameter_fraction": 0.78,
        "engine_exhaust_diameter_fraction": 0.62,
        "engine_case_start_fraction": 0.18,
        "engine_case_end_fraction": 0.70,
        "inlet_diameter_m": 0.22,
        "inlet_exit_diameter_m": 0.1325,
        "keepout_diameter_m": 0.16,
        "keepout_length_m": 0.45,
        "ring_point_count": 24,
    },
}


@dataclass(frozen=True)
class Curve3D:
    """One named polyline or closed loop in the aircraft coordinate system."""

    name: str
    points_m: tuple[Point3D, ...]
    category: str
    closed: bool = False
    section_breaks: tuple[int, ...] = ()

    @property
    def length_m(self) -> float:
        pairs = list(zip(self.points_m, self.points_m[1:]))
        if self.closed and len(self.points_m) > 2:
            pairs.append((self.points_m[-1], self.points_m[0]))
        return sum(math.dist(start, end) for start, end in pairs)


@dataclass(frozen=True)
class AircraftGeometry:
    """Complete wireframe and traceable values derived from one project."""

    curves: tuple[Curve3D, ...]
    metadata: Mapping[str, Any]

    @property
    def bounds_m(self) -> tuple[Point3D, Point3D]:
        points = [
            point for curve in self.curves if curve.category != "cutout"
            for point in curve.points_m
        ]
        if not points:
            raise ValueError("Aircraft geometry contains no points.")
        return (
            tuple(min(point[index] for point in points) for index in range(3)),
            tuple(max(point[index] for point in points) for index in range(3)),
        )  # type: ignore[return-value]

    def curves_in(self, category: str) -> tuple[Curve3D, ...]:
        return tuple(curve for curve in self.curves if curve.category == category)


def _curve_bounds(curves: Sequence[Curve3D]) -> tuple[Point3D, Point3D] | None:
    points = [point for curve in curves for point in curve.points_m]
    if not points:
        return None
    return (
        tuple(min(point[index] for point in points) for index in range(3)),
        tuple(max(point[index] for point in points) for index in range(3)),
    )  # type: ignore[return-value]


def _bounds_clearance(
    first: tuple[Point3D, Point3D], second: tuple[Point3D, Point3D]
) -> float:
    """Return positive AABB separation or negative minimum overlap."""

    separations = [
        max(first[0][axis] - second[1][axis], second[0][axis] - first[1][axis])
        for axis in range(3)
    ]
    positive = [value for value in separations if value > 0.0]
    if positive:
        return max(positive)
    overlaps = [
        min(first[1][axis], second[1][axis])
        - max(first[0][axis], second[0][axis])
        for axis in range(3)
    ]
    return -min(overlaps)


def _merge(base: Any, update: Any) -> Any:
    if isinstance(base, Mapping) and isinstance(update, Mapping):
        merged = deepcopy(dict(base))
        for key, value in update.items():
            merged[key] = _merge(merged[key], value) if key in merged else deepcopy(value)
        return merged
    return deepcopy(update)


def geometry_with_defaults(project: Mapping[str, Any], *, normalize_wing: bool = True) -> dict[str, Any]:
    """Return a project copy with backwards-compatible geometry defaults."""

    updated = deepcopy(dict(project))
    geometry = project.get("geometry", {})
    if geometry is not None and not isinstance(geometry, Mapping):
        raise ValueError("geometry must be a mapping.")
    geometry_update = deepcopy(dict(geometry or {}))
    old_fuselage = geometry_update.get("fuselage")
    if isinstance(old_fuselage, Mapping) and "base_planform" not in old_fuselage:
        # Preserve saved aircraft from before this selector. New baselines
        # explicitly select Circle; old smooth profiles were already elliptical.
        geometry_update["fuselage"] = dict(old_fuselage,base_planform=(
            "circle" if old_fuselage.get("profile_mode") == "nose_body_tail" else "rectangle"))
        if old_fuselage.get("profile_mode") != "nose_body_tail":
            geometry_update["fuselage"]["legacy_section_dimensions"] = True
    wing_update = geometry_update.get("wing")
    if isinstance(wing_update, Mapping) and "incidence_deg" in wing_update:
        # Projects created before spanwise twist used one incidence for every
        # wing section.  Preserve that shape unless a new root or tip value was
        # explicitly saved alongside the legacy field.
        migrated_wing = deepcopy(dict(wing_update))
        legacy_incidence = migrated_wing["incidence_deg"]
        migrated_wing.setdefault("root_incidence_deg", legacy_incidence)
        migrated_wing.setdefault("tip_incidence_deg", legacy_incidence)
        geometry_update["wing"] = migrated_wing
    updated["geometry"] = _merge(DEFAULT_GEOMETRY, geometry_update)
    if updated["geometry"]["vertical_tail"].get("enabled"):
        updated["geometry"]["vertical_tail"] = resolved_tail(updated["geometry"]["vertical_tail"])
        tail=updated['geometry']['vertical_tail']
        if tail.get('align_aft_to_tail'):
            length=float(updated['aircraft']['body_length_m'])
            tail['root_le_x_fraction']=(length-max(s[2] for s in vertical_tail_stations(tail)))/length
    # Saved v2 projects placed these fields under wing. Keep their settings
    # authoritative unless the new independent component was explicitly set.
    old_controls = geometry_update.get("wing", {})
    if isinstance(old_controls, Mapping) and isinstance(old_controls.get("control_surface"), Mapping):
        new_controls = geometry_update.get("control_surfaces", {})
        if not isinstance(new_controls, Mapping) or "wing" not in new_controls:
            updated["geometry"]["control_surfaces"]["wing"] = _merge(
                DEFAULT_GEOMETRY["control_surfaces"]["wing"],
                old_controls["control_surface"],
            )
    wing = updated.setdefault("wing", {})
    if not isinstance(wing, dict):
        raise ValueError("wing must be a mapping.")
    wing.setdefault("sizing_mode", "area")
    if "semi_span_m" not in wing:
        wing["semi_span_m"] = math.sqrt(
            float(wing["area_m2"]) * float(wing["aspect_ratio"])
        ) / 2.0
    wing_geometry = updated["geometry"]["wing"]
    double_delta = wing_geometry["double_delta"]
    if "root_chord_m" not in wing:
        migrated_planform = build_planform(
            float(wing["area_m2"]),
            float(wing["semi_span_m"]),
            kind=str(wing.get("kind", "straight")),
            tip_chord_m=float(wing_geometry["tip_chord_m"]),
            sweep_deg=float(wing.get("quarter_chord_sweep_deg", 0.0)),
            sweep_reference=str(wing.get("sweep_reference", "quarter_chord")),
            break_fraction=float(double_delta["break_fraction"]),
            inboard_sweep_deg=float(double_delta["inboard_sweep_deg"]),
            outboard_sweep_deg=float(double_delta["outboard_sweep_deg"]),
        )
        wing["root_chord_m"] = migrated_planform.root_chord_m
    propulsion = updated.setdefault("propulsion", {})
    propulsion.setdefault("engine_mode", "catalog")
    propulsion.setdefault("engine_count", 1)
    propulsion.setdefault("inlet_diameter_mm", None)
    propulsion.setdefault("use_motor_inlet_diameter", False)
    # Area inputs are always exposed projected area. Old saved results used a
    # different basis and cannot be reused under this definition.
    if wing.get("area_basis") != "exposed" or wing.get("exposure_version") != 2:
        wing["area_basis"] = "exposed"
        wing["exposure_version"] = 2
        updated["results"] = {}
    updated.setdefault("aerodynamics", {})["coefficient_area_basis"] = "exposed_wing"
    if normalize_wing:
        solution = workflow_wing(updated)
        solved = solution.planform
        if solution.root_x_m is not None:
            wing_geometry["root_le_x_fraction"] = solution.root_x_m/float(updated["aircraft"]["body_length_m"])
        wing.update(area_m2=solved.total_area_m2, aspect_ratio=solved.aspect_ratio,
                    span_m=2*solved.semi_span_m, semi_span_m=solved.semi_span_m,
                    root_chord_m=solved.root_chord_m,
                    reference_area_m2=solved.total_area_m2, gross_area_m2=solution.gross_area_m2,
                    mean_aerodynamic_chord_m=solved.mean_aerodynamic_chord_m)
    if normalize_wing:
        updated["aircraft"]["fuselage_planform_area_m2"] = fuselage_planform_area(updated)
    return updated


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a mapping.")
    return value


def _finite(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite.")
    return number


def _positive(value: Any, label: str, *, allow_zero: bool = False) -> float:
    number = _finite(value, label)
    if number < 0.0 or (number == 0.0 and not allow_zero):
        relation = "non-negative" if allow_zero else "greater than zero"
        raise ValueError(f"{label} must be {relation}.")
    return number


def _integer(value: Any, label: str, *, minimum: int) -> int:
    number = _finite(value, label)
    integer = int(number)
    if number != integer or integer < minimum:
        raise ValueError(f"{label} must be an integer no smaller than {minimum}.")
    return integer


def _superellipse_ring(
    *,
    x_m: float,
    half_width_m: float,
    upper_m: float,
    lower_m: float,
    exponent: float,
    count: int,
) -> tuple[Point3D, ...]:
    points: list[Point3D] = []
    power = 2.0 / exponent
    for index in range(count):
        angle = 2.0 * math.pi * index / count
        cosine = math.cos(angle)
        sine = math.sin(angle)
        y_m = half_width_m * math.copysign(abs(cosine) ** power, cosine)
        height = upper_m if sine >= 0.0 else lower_m
        z_m = height * math.copysign(abs(sine) ** power, sine)
        points.append((x_m, y_m, z_m))
    return tuple(points)


def _circular_ring(x_m: float, radius_m: float, z_center_m: float, count: int) -> tuple[Point3D, ...]:
    return tuple(
        (
            x_m,
            radius_m * math.cos(2.0 * math.pi * index / count),
            z_center_m + radius_m * math.sin(2.0 * math.pi * index / count),
        )
        for index in range(count)
    )


def _append_front_inlet(
    curves: list[Curve3D],
    *,
    settings: Mapping[str, Any],
    capture_diameter_m: float,
    exit_diameter_m: float,
    engine_front_x_m: float,
    engine_z_m: float,
    ring_count: int,
    engine_face_diameter_m: float,
) -> dict[str, Any]:
    from .inlet_fidelity import append_front_inlet
    return append_front_inlet(curves, settings=settings,
        capture_diameter_m=capture_diameter_m, exit_diameter_m=exit_diameter_m,
        engine_front_x_m=engine_front_x_m, engine_z_m=engine_z_m,
        engine_face_diameter_m=engine_face_diameter_m, ring_count=ring_count)


def _engine_profile_rings(
    *,
    front_x_m: float,
    length_m: float,
    maximum_radius_m: float,
    z_center_m: float,
    inlet_diameter_fraction: float,
    exhaust_diameter_fraction: float,
    case_start_fraction: float,
    case_end_fraction: float,
    count: int,
) -> tuple[tuple[str, tuple[Point3D, ...]], ...]:
    """Return a representative six-station turbine-engine outer mold line."""

    if not 0.2 <= inlet_diameter_fraction <= 1.0:
        raise ValueError(
            "geometry.propulsion.engine_inlet_diameter_fraction must be from 0.2 through 1.0."
        )
    if not 0.2 <= exhaust_diameter_fraction <= 1.0:
        raise ValueError(
            "geometry.propulsion.engine_exhaust_diameter_fraction must be from 0.2 through 1.0."
        )
    if not 0.05 <= case_start_fraction < case_end_fraction <= 0.9:
        raise ValueError(
            "Engine case start/end fractions must increase within 0.05 through 0.9."
        )
    definitions = (
        ("00_inlet_flange", 0.0, inlet_diameter_fraction),
        ("01_compressor_transition", 0.55 * case_start_fraction, 0.92),
        ("02_main_case_front", case_start_fraction, 1.0),
        ("03_main_case_aft", case_end_fraction, 1.0),
        ("04_turbine_transition", 0.5 * (case_end_fraction + 1.0), 0.86),
        ("05_exhaust_flange", 1.0, exhaust_diameter_fraction),
    )
    return tuple(
        (
            name,
            _circular_ring(
                front_x_m + axial_fraction * length_m,
                maximum_radius_m * diameter_fraction,
                z_center_m,
                count,
            ),
        )
        for name, axial_fraction, diameter_fraction in definitions
    )


def _interpolate_station_definition(
    stations: Sequence[Mapping[str, Any]], x_fraction: float
) -> dict[str, float]:
    """Interpolate one normalized fuselage station definition."""

    for left, right in zip(stations, stations[1:]):
        left_x = float(left["x_fraction"])
        right_x = float(right["x_fraction"])
        if left_x <= x_fraction <= right_x:
            blend = (x_fraction - left_x) / (right_x - left_x)
            return {
                key: float(left[key]) + blend * (float(right[key]) - float(left[key]))
                for key in (
                    "width_fraction",
                    "upper_fraction",
                    "lower_fraction",
                    "shape_exponent",
                )
            }
    raise ValueError("Nose length lies outside the controlled fuselage stations.")


def _front_inlet_stations(
    stations: Sequence[Mapping[str, Any]],
    *,
    body_length_m: float,
    body_width_m: float,
    body_height_m: float,
    inlet_diameter_m: float,
    lip_length_m: float,
    station_count: int,
    curvature: float,
    profile: str = "smooth",
    shape_power: float = 2.0,
) -> tuple[dict[str, float], ...]:
    """Create the selected expansion from a circular lip into the fuselage."""

    if not 0.0 < lip_length_m < 0.5 * body_length_m:
        raise ValueError(
            "geometry.nose.inlet_lip_length_m must be greater than zero and "
            "less than half the body length."
        )
    profile = str(profile).strip().lower()
    if profile not in {"smooth", "linear", "concave", "convex"}:
        raise ValueError("geometry.nose.inlet_lip_profile must be smooth, linear, concave, or convex.")
    if profile == "smooth" and not 0.75 <= curvature <= 3.0:
        raise ValueError(
            "geometry.nose.inlet_lip_curvature must be from 0.75 through 3.0."
        )
    if profile in {"concave", "convex"}:
        shape_power = _finite(shape_power, "geometry.nose.inlet_lip_shape_power")
        if shape_power < 1.0:
            raise ValueError("geometry.nose.inlet_lip_shape_power must be at least 1 (linear).")
    length_fraction = lip_length_m / body_length_m
    target = _interpolate_station_definition(stations, length_fraction)
    inlet_width_fraction = inlet_diameter_m / body_width_m
    inlet_height_fraction = 0.5 * inlet_diameter_m / body_height_m
    generated: list[dict[str, float]] = []
    for index in range(station_count):
        progress = index / (station_count - 1)
        # The curvature exponent biases expansion fore or aft while the
        # half-cosine retains a tangent transition at both endpoints.
        if profile == "smooth":
            blend = 0.5 - 0.5 * math.cos(math.pi * progress**curvature)
        elif profile == "concave":
            blend = progress**shape_power
        elif profile == "convex":
            blend = 1.0 - (1.0 - progress)**shape_power
        else:
            blend = progress
        generated.append(
            {
                "x_fraction": length_fraction * progress,
                "width_fraction": inlet_width_fraction
                + blend * (target["width_fraction"] - inlet_width_fraction),
                "upper_fraction": inlet_height_fraction
                + blend * (target["upper_fraction"] - inlet_height_fraction),
                "lower_fraction": inlet_height_fraction
                + blend * (target["lower_fraction"] - inlet_height_fraction),
                "shape_exponent": 2.0
                + blend * (target["shape_exponent"] - 2.0),
            }
        )
    generated.extend(
        {
            key: float(station[key])
            for key in (
                "x_fraction",
                "width_fraction",
                "upper_fraction",
                "lower_fraction",
                "shape_exponent",
            )
        }
        for station in stations
        if float(station["x_fraction"]) > length_fraction + 1e-12
    )
    return tuple(generated)


def _closed_nose_stations(
    stations: Sequence[Mapping[str, Any]],
    *,
    mode: str,
    length_fraction: float,
    tip_scale: float,
    station_count: int,
) -> tuple[dict[str, float], ...]:
    """Replace the front face with a capped, loft-safe rounded or ogive nose."""

    if mode not in {"rounded", "ogive"}:
        raise ValueError("geometry.nose.mode must be front_inlet, rounded, or ogive.")
    if not 0.01 <= length_fraction < 0.5:
        raise ValueError("geometry.nose.length_fraction must be from 0.01 up to 0.5.")
    if not 0.001 <= tip_scale <= 0.15:
        raise ValueError("geometry.nose.tip_scale must be from 0.001 through 0.15.")
    target = _interpolate_station_definition(stations, length_fraction)
    generated: list[dict[str, float]] = []
    for index in range(station_count):
        progress = index / (station_count - 1)
        if mode == "rounded":
            radius_scale = math.sin(0.5 * math.pi * progress)
        else:
            radius_scale = math.sqrt(max(0.0, 2.0 * progress - progress**2))
        radius_scale = tip_scale + (1.0 - tip_scale) * radius_scale
        generated.append(
            {
                "x_fraction": length_fraction * progress,
                "width_fraction": target["width_fraction"] * radius_scale,
                "upper_fraction": target["upper_fraction"] * radius_scale,
                "lower_fraction": target["lower_fraction"] * radius_scale,
                "shape_exponent": 2.0
                + progress * (target["shape_exponent"] - 2.0),
            }
        )
    generated.extend(
        {
            key: float(station[key])
            for key in (
                "x_fraction",
                "width_fraction",
                "upper_fraction",
                "lower_fraction",
                "shape_exponent",
            )
        }
        for station in stations
        if float(station["x_fraction"]) > length_fraction + 1e-12
    )
    return tuple(generated)


def _horizontal_section(
    normalized: Sequence[tuple[float, float]],
    *,
    leading_edge_x_m: float,
    chord_m: float,
    y_m: float,
    base_z_m: float,
    incidence_deg: float,
) -> tuple[Point3D, ...]:
    angle = math.radians(incidence_deg)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    points: list[Point3D] = []
    for x_fraction, z_fraction in normalized:
        local_x = chord_m * (x_fraction - 0.25)
        local_z = chord_m * z_fraction
        points.append(
            (
                leading_edge_x_m + 0.25 * chord_m + local_x * cosine + local_z * sine,
                y_m,
                base_z_m - local_x * sine + local_z * cosine,
            )
        )
    return tuple(points)


def _section_reference_point(
    *,
    leading_edge_x_m: float,
    chord_m: float,
    x_fraction: float,
    y_m: float,
    base_z_m: float,
    incidence_deg: float,
) -> Point3D:
    angle = math.radians(incidence_deg)
    local_x = chord_m * (x_fraction - 0.25)
    return (
        leading_edge_x_m + 0.25 * chord_m + local_x * math.cos(angle),
        y_m,
        base_z_m - local_x * math.sin(angle),
    )


def _planform_stations(planform: Planform) -> tuple[tuple[float, float, float], ...]:
    by_station: dict[float, list[float]] = {}
    for station_m, aft_m in planform.points_m:
        by_station.setdefault(float(station_m), []).append(float(aft_m))
    stations = []
    for station_m in sorted(by_station):
        coordinates = by_station[station_m]
        leading = min(coordinates)
        trailing = max(coordinates)
        if planform.kind == "double_delta" and math.isclose(
            station_m, planform.break_station_m, rel_tol=0.0, abs_tol=1e-12
        ):
            trailing = leading + planform.break_chord_m
        if planform.kind == "double_delta" and len(coordinates) == 3:
            stations.extend(((station_m, leading, coordinates[1]), (station_m, leading, coordinates[2])))
        else:
            stations.append((station_m, leading, trailing))
    return tuple(stations)


FuselageProfile = tuple[float, float, float, float, float]


def _interpolate_planform(
    stations: Sequence[tuple[float, float, float]], station_m: float
) -> tuple[float, float]:
    """Return leading and trailing offsets at one semi-span station."""

    for position in range(len(stations) - 1, -1, -1):
        if math.isclose(station_m, stations[position][0], abs_tol=1e-12):
            return stations[position][1], stations[position][2]
    if station_m <= stations[0][0]:
        return stations[0][1], stations[0][2]
    if station_m >= stations[-1][0]:
        return stations[-1][1], stations[-1][2]
    for left, right in zip(stations, stations[1:]):
        if left[0] <= station_m <= right[0]:
            fraction = (station_m - left[0]) / (right[0] - left[0])
            return (
                left[1] + fraction * (right[1] - left[1]),
                left[2] + fraction * (right[2] - left[2]),
            )
    raise ValueError("Wing station lies outside the planform definition.")


def _explicit_double_delta(planform: Planform, settings: Mapping[str, Any]) -> Planform:
    """Use separate inboard and outboard chords at the leading-edge break."""

    mode = str(settings.get("chord_mode", "derived"))
    if mode not in {"derived", "explicit"}:
        raise ValueError("geometry.wing.double_delta.chord_mode must be derived or explicit.")
    if mode == "derived":
        return planform
    b, y = planform.semi_span_m, planform.break_station_m
    root = _positive(settings.get("inboard_root_chord_m"), "geometry.wing.double_delta.inboard_root_chord_m")
    inner = _positive(settings.get("break_chord_m"), "geometry.wing.double_delta.break_chord_m")
    outer = _positive(settings.get("outboard_root_chord_m"), "geometry.wing.double_delta.outboard_root_chord_m")
    transition = _positive(settings.get("break_transition_span_m"), "geometry.wing.double_delta.break_transition_span_m")
    if y + transition >= b:
        raise ValueError("Double-delta break transition must end before the wing tip.")
    tip = planform.tip_chord_m
    break_le = y * math.tan(math.radians(planform.inboard_sweep_deg))
    tip_le = break_le + (b - y) * math.tan(math.radians(planform.outboard_sweep_deg))
    transition_le = break_le + transition * math.tan(math.radians(planform.outboard_sweep_deg))
    panel_area, mac, mac_y, mac_le = _planform_reference_geometry(
        (0.0, y, y + transition, b),
        (0.0, break_le, transition_le, tip_le),
        (root, break_le + inner, transition_le + outer, tip_le + tip),
    )
    te_sweep = math.degrees(math.atan((tip_le + tip - root) / b))
    quarter_sweep = math.degrees(math.atan((tip_le + 0.25 * tip - 0.25 * root) / b))
    return replace(
        planform, total_area_m2=2.0 * panel_area, panel_area_m2=panel_area,
        root_chord_m=root, break_chord_m=inner, tip_chord_m=tip,
        points_m=((0.0, 0.0), (y, break_le), (y + transition, transition_le),
                  (b, tip_le), (b, tip_le + tip),
                  (y + transition, transition_le + outer),
                  (y, break_le + inner), (0.0, root)),
        trailing_edge_sweep_deg=te_sweep, quarter_chord_sweep_deg=quarter_sweep,
        taper_ratio=tip / root, panel_aspect_ratio=b*b/panel_area,
        aspect_ratio=(2*b)**2/(2*panel_area), mean_chord_m=panel_area/b,
        mean_aerodynamic_chord_m=mac, mac_spanwise_station_m=mac_y,
        mac_le_offset_m=mac_le, mac_quarter_chord_offset_m=mac_le+0.25*mac,
        sizing_mode="explicit_chords",
    )


def _sample_planform_stations(
    stations: Sequence[tuple[float, float, float]],
    *,
    start_m: float,
    count: int,
) -> tuple[tuple[float, float, float], ...]:
    """Sample outboard stations, retaining corners even at minimum resolution."""

    semi_span_m = stations[-1][0]
    if not 0.0 < start_m < semi_span_m:
        raise ValueError("The fuselage consumes the available wing semi-span.")
    if count <= 1:
        positions = [semi_span_m]
    else:
        positions = [
            start_m + index * (semi_span_m - start_m) / (count - 1)
            for index in range(count)
        ]
    for control_m, _leading, _trailing in stations[1:-1]:
        if start_m < control_m < semi_span_m:
            if count <= 2 or len(stations) > 3:
                # Required corners take precedence over the requested density.
                positions.append(control_m)
                continue
            nearest = min(range(1, count - 1), key=lambda index: abs(positions[index] - control_m))
            positions[nearest] = control_m
    positions = sorted(set(positions))
    return tuple((station_m, *_interpolate_planform(stations, station_m)) for station_m in positions)


def _interpolate_fuselage_profile(
    profiles: Sequence[FuselageProfile], x_m: float
) -> tuple[float, float, float, float] | None:
    """Interpolate half-width, upper/lower height, and exponent at one x location."""

    if x_m < profiles[0][0] or x_m > profiles[-1][0]:
        return None
    if math.isclose(x_m, profiles[-1][0], rel_tol=0.0, abs_tol=1e-12):
        return profiles[-1][1:]
    for left, right in zip(profiles, profiles[1:]):
        if left[0] <= x_m <= right[0]:
            fraction = (x_m - left[0]) / (right[0] - left[0])
            return tuple(
                left[index] + fraction * (right[index] - left[index])
                for index in range(1, 5)
            )  # type: ignore[return-value]
    return None


def _fuselage_boundary_y(
    profiles: Sequence[FuselageProfile], x_m: float, z_m: float
) -> float:
    """Return the positive lateral coordinate of the interpolated fuselage skin."""

    profile = _interpolate_fuselage_profile(profiles, x_m)
    if profile is None:
        return 0.0
    half_width_m, upper_m, lower_m, exponent = profile
    height_m = upper_m if z_m >= 0.0 else lower_m
    ratio = abs(z_m) / height_m
    if ratio >= 1.0:
        return 0.0
    return half_width_m * max(0.0, 1.0 - ratio**exponent) ** (1.0 / exponent)


def _fuselage_boundary_z(
    profiles: Sequence[FuselageProfile], x_m: float, y_m: float
) -> float:
    """Return the upper vertical coordinate of the interpolated fuselage skin."""

    profile = _interpolate_fuselage_profile(profiles, x_m)
    if profile is None:
        return 0.0
    half_width_m, upper_m, _lower_m, exponent = profile
    ratio = abs(y_m) / half_width_m
    if ratio >= 1.0:
        return 0.0
    return upper_m * max(0.0, 1.0 - ratio**exponent) ** (1.0 / exponent)


def _fuselage_skin_z(
    profiles: Sequence[FuselageProfile], x_m: float, y_m: float, normal_sign: int
) -> float:
    """Return the upper or lower fuselage skin coordinate."""

    profile = _interpolate_fuselage_profile(profiles, x_m)
    if profile is None:
        raise ValueError("Scoop station lies outside the fuselage length.")
    half_width_m, upper_m, lower_m, exponent = profile
    ratio = abs(y_m) / half_width_m
    if ratio >= 1.0:
        raise ValueError("Scoop centerline lies outside the fuselage width.")
    height_m = upper_m if normal_sign > 0 else lower_m
    magnitude = height_m * max(0.0, 1.0 - ratio**exponent) ** (1.0 / exponent)
    return magnitude if normal_sign > 0 else -magnitude


def _packaging_checks(
    curves: Sequence[Curve3D], profiles: Sequence[FuselageProfile]
) -> tuple[dict[str, Any], ...]:
    """Return non-blocking engine, keep-out, duct, and airframe checks."""

    checks: list[dict[str, Any]] = []
    for category, label in (("engine", "Engine"), ("keepout", "Engine keep-out")):
        section_points = [
            point
            for curve in curves
            if curve.category == category and curve.closed
            for point in curve.points_m
        ]
        if not section_points:
            continue
        maximum_utilization = 0.0
        minimum_margin_m = math.inf
        outside = False
        for x_m, y_m, z_m in section_points:
            profile = _interpolate_fuselage_profile(profiles, x_m)
            if profile is None:
                outside = True
                maximum_utilization = math.inf
                minimum_margin_m = -math.inf
                continue
            half_width_m, upper_m, lower_m, exponent = profile
            height_m = upper_m if z_m >= 0.0 else lower_m
            utilization = (abs(y_m) / half_width_m) ** exponent + (
                abs(z_m) / height_m
            ) ** exponent
            maximum_utilization = max(maximum_utilization, utilization)
            minimum_margin_m = min(
                minimum_margin_m,
                half_width_m - abs(y_m),
                height_m - abs(z_m),
            )
            outside = outside or utilization > 1.0 + 1e-9
        checks.append(
            {
                "code": f"{category}_fuselage_containment",
                "status": "warning" if outside else "pass",
                "margin_m": minimum_margin_m,
                "utilization": maximum_utilization,
                "message": (
                    f"{label} extends outside the fuselage envelope."
                    if outside
                    else f"{label} remains inside the fuselage envelope."
                ),
            }
        )

    def component_bounds(category: str) -> tuple[tuple[Point3D, Point3D], ...]:
        groups: dict[str, list[Curve3D]] = {}
        for curve in curves:
            if curve.category != category:
                continue
            if category in {"wing", "horizontal_tail"}:
                side = "left" if curve.name.endswith(".left") else "right"
                key = f"{category}.{side}"
            elif category == "vertical_tail":
                key = curve.name.split(".section.", 1)[0].split(".guide.", 1)[0]
            elif category in {"scoop", "diverter", "duct", "engine", "keepout", "nacelle", "pylon"}:
                key = curve.name.split(".section.", 1)[0].split(".station.", 1)[0].split(".guide.", 1)[0]
            else:
                key = category
            groups.setdefault(key, []).append(curve)
        return tuple(
            bounds
            for group in groups.values()
            if (bounds := _curve_bounds(group)) is not None
        )

    categories = {
        category: component_bounds(category)
        for category in (
            "engine",
            "wing",
            "horizontal_tail",
            "vertical_tail",
            "scoop",
            "diverter",
            "duct",
            "keepout",
            "nacelle",
            "pylon",
        )
    }
    pairs = (
        ("nacelle", "wing"), ("nacelle", "horizontal_tail"), ("nacelle", "vertical_tail"),
        ("engine", "wing"),
        ("engine", "horizontal_tail"),
        ("engine", "vertical_tail"),
        ("scoop", "wing"),
        ("scoop", "horizontal_tail"),
        ("scoop", "vertical_tail"),
        ("diverter", "wing"), ("diverter", "horizontal_tail"), ("diverter", "vertical_tail"),
        ("duct", "wing"),
        ("duct", "horizontal_tail"),
        ("duct", "vertical_tail"),
        ("keepout", "wing"),
        ("keepout", "horizontal_tail"),
        ("keepout", "vertical_tail"),
    )
    for first_category, second_category in pairs:
        first_components = categories[first_category]
        second_components = categories[second_category]
        if not first_components or not second_components:
            continue
        clearance_m = min(
            _bounds_clearance(first, second)
            for first in first_components
            for second in second_components
        )
        overlap = clearance_m < 0.0
        first_label = first_category.replace("_", " ")
        second_label = second_category.replace("_", " ")
        checks.append(
            {
                "code": f"{first_category}_{second_category}_clearance",
                "status": "warning" if overlap else "pass",
                "margin_m": clearance_m,
                "message": (
                    f"{first_label.title()} and {second_label} bounding envelopes overlap."
                    if overlap
                    else f"{first_label.title()} clears {second_label}."
                ),
            }
        )
    return tuple(checks)


def _scoop_section(
    *,
    x_m: float,
    center_y_m: float,
    half_width_m: float,
    height_m: float,
    normal_sign: int,
    fuselage_profiles: Sequence[FuselageProfile],
    count: int,
) -> tuple[Point3D, ...]:
    """Create an elliptical cowl section tangent to the local fuselage skin."""

    skin_z_m = _fuselage_skin_z(
        fuselage_profiles, x_m, center_y_m, normal_sign
    )
    center_z_m = skin_z_m + normal_sign * 0.5 * height_m
    return tuple(
        (
            x_m,
            center_y_m + half_width_m * math.cos(2.0 * math.pi * index / count),
            center_z_m
            + normal_sign * 0.5 * height_m * math.sin(2.0 * math.pi * index / count),
        )
        for index in range(count)
    )


def _append_scoop_and_duct(
    curves: list[Curve3D],
    *,
    name: str,
    settings: Mapping[str, Any],
    normal_sign: int,
    body_length_m: float,
    fuselage_profiles: Sequence[FuselageProfile],
    engine_front_x_m: float,
    engine_z_m: float,
    engine_duct_diameter_m: float,
    ring_count: int,
    duct_section_count: int = 5,
) -> float:
    """Append one skin-mounted scoop shell and its optional engine duct."""

    if settings.get("diverter", {}).get("enabled"):
        from .scoop_geometry import append_mounted_scoop
        return append_mounted_scoop(curves, name=name, settings=settings, normal_sign=normal_sign,
            body_length_m=body_length_m, fuselage_profiles=fuselage_profiles,
            engine_front_x_m=engine_front_x_m, engine_z_m=engine_z_m,
            engine_duct_diameter_m=engine_duct_diameter_m, ring_count=ring_count,
            duct_section_count=duct_section_count)

    center_x_m = body_length_m * _finite(
        settings.get("center_x_fraction"), f"geometry.{name}.center_x_fraction"
    )
    center_y_m = _finite(settings.get("center_y_m"), f"geometry.{name}.center_y_m")
    length_m = _positive(settings.get("length_m"), f"geometry.{name}.length_m")
    width_m = _positive(settings.get("width_m"), f"geometry.{name}.width_m")
    height_m = _positive(settings.get("height_m"), f"geometry.{name}.height_m")
    throat_diameter_m = _positive(
        settings.get("throat_diameter_m"), f"geometry.{name}.throat_diameter_m"
    )
    section_count = _integer(
        settings.get("section_count"), f"geometry.{name}.section_count", minimum=4
    )
    inlet_x_m = center_x_m - 0.5 * length_m
    blend_x_m = center_x_m + 0.5 * length_m
    if inlet_x_m <= 0.0 or blend_x_m >= body_length_m:
        raise ValueError(f"geometry.{name} must remain within the fuselage length.")
    if bool(settings.get("duct_to_engine")) and engine_front_x_m <= inlet_x_m:
        raise ValueError(f"geometry.{name} inlet must be forward of the engine face.")

    cowl_sections: list[tuple[Point3D, ...]] = []
    for index in range(section_count):
        progress = index / (section_count - 1)
        x_m = inlet_x_m + progress * length_m
        # Retain a true inlet lip, grow the cowl, then blend to a loft-safe
        # near-point at the skin.  The final small loop is capped by solid CAD.
        if progress <= 0.55:
            envelope = 0.88 + 0.12 * math.sin(math.pi * progress / 1.1)
        else:
            envelope = max(0.025, (1.0 - progress) / 0.45)
        section = _scoop_section(
            x_m=x_m,
            center_y_m=center_y_m,
            half_width_m=0.5 * width_m * envelope,
            height_m=height_m * envelope,
            normal_sign=normal_sign,
            fuselage_profiles=fuselage_profiles,
            count=ring_count,
        )
        cowl_sections.append(section)
        curves.append(
            Curve3D(f"{name}.section.{index:02d}", section, "scoop", closed=True)
        )
    for guide_index in range(0, ring_count, max(1, ring_count // 4)):
        curves.append(
            Curve3D(
                f"{name}.guide.{guide_index:02d}",
                tuple(section[guide_index] for section in cowl_sections),
                "scoop",
            )
        )

    if bool(settings.get("duct_to_engine")):
        duct_start_x_m = inlet_x_m + 0.28 * length_m
        start_skin_z_m = _fuselage_skin_z(
            fuselage_profiles, duct_start_x_m, center_y_m, normal_sign
        )
        start_z_m = start_skin_z_m + normal_sign * 0.35 * height_m
        duct_sections: list[tuple[Point3D, ...]] = []
        for index in range(duct_section_count):
            progress = index / (duct_section_count - 1)
            smooth = progress * progress * (3.0 - 2.0 * progress)
            x_m = duct_start_x_m + progress * (engine_front_x_m - duct_start_x_m)
            z_m = start_z_m + smooth * (engine_z_m - start_z_m)
            y_m = center_y_m * (1.0 - smooth)
            diameter_m = throat_diameter_m + smooth * (
                engine_duct_diameter_m - throat_diameter_m
            )
            section = tuple(
                (x_value, y_value + y_m, z_value)
                for x_value, y_value, z_value in _circular_ring(
                    x_m, 0.5 * diameter_m, z_m, ring_count
                )
            )
            duct_sections.append(section)
            curves.append(
                Curve3D(
                    f"{name}_duct.station.{index:02d}",
                    section,
                    "duct",
                    closed=True,
                )
            )
        for guide_index in range(0, ring_count, max(1, ring_count // 4)):
            curves.append(
                Curve3D(
                    f"{name}_duct.guide.{guide_index:02d}",
                    tuple(section[guide_index] for section in duct_sections),
                    "duct",
                )
            )
    return width_m * height_m


def _spanwise_incidence_deg(
    root_incidence_deg: float,
    tip_incidence_deg: float,
    station_m: float,
    semi_span_m: float,
    root_station_m: float = 0.0,
) -> float:
    """Linearly interpolate local incidence from root to tip."""

    if semi_span_m <= root_station_m:
        return root_incidence_deg
    fraction = min(1.0, max(0.0, (station_m-root_station_m) / (semi_span_m-root_station_m)))
    return root_incidence_deg + fraction * (tip_incidence_deg - root_incidence_deg)


def _wing_surface_point(
    *,
    normalized_point: tuple[float, float],
    station_m: float,
    root_x_m: float,
    planform_stations: Sequence[tuple[float, float, float]],
    mount_z_m: float,
    dihedral_deg: float,
    root_incidence_deg: float,
    tip_incidence_deg: float,
) -> Point3D:
    leading_m, trailing_m = _interpolate_planform(planform_stations, station_m)
    chord_m = trailing_m - leading_m
    x_fraction, z_fraction = normalized_point
    incidence = math.radians(
        _spanwise_incidence_deg(
            root_incidence_deg,
            tip_incidence_deg,
            station_m,
            planform_stations[-1][0],
            planform_stations[0][0],
        )
    )
    local_x = chord_m * (x_fraction - 0.25)
    local_z = chord_m * z_fraction
    return (
        root_x_m
        + leading_m
        + 0.25 * chord_m
        + local_x * math.cos(incidence)
        + local_z * math.sin(incidence),
        station_m,
        mount_z_m
        + station_m * math.tan(math.radians(dihedral_deg))
        - local_x * math.sin(incidence)
        + local_z * math.cos(incidence),
    )


def _conformal_horizontal_root_point(
    *,
    normalized_point: tuple[float, float],
    root_x_m: float,
    planform_stations: Sequence[tuple[float, float, float]],
    fuselage_profiles: Sequence[FuselageProfile],
    mount_z_m: float,
    root_clearance_m: float,
    dihedral_deg: float,
    root_incidence_deg: float,
    tip_incidence_deg: float,
    surface_name: str = "wing",
) -> Point3D:
    """Find the first spanwise point where the wing exits the fuselage envelope."""

    semi_span_m = planform_stations[-1][0]

    def residual(station_m: float) -> tuple[float, Point3D, float]:
        point = _wing_surface_point(
            normalized_point=normalized_point,
            station_m=station_m,
            root_x_m=root_x_m,
            planform_stations=planform_stations,
            mount_z_m=mount_z_m,
            dihedral_deg=dihedral_deg,
            root_incidence_deg=root_incidence_deg,
            tip_incidence_deg=tip_incidence_deg,
        )
        boundary_m = _fuselage_boundary_y(fuselage_profiles, point[0], point[2])
        return station_m - boundary_m - root_clearance_m, point, boundary_m

    lower_m = 0.0
    lower_value, _point, center_boundary_m = residual(lower_m)
    attachment_error = WingAttachmentError if surface_name == "wing" else ValueError
    if center_boundary_m <= 0.0 or lower_value >= 0.0:
        # A wing may overlap only part of the body along its chord. Outside
        # that overlap its two halves meet at the centre plane, just as in
        # the exposed-area solver. Do not require every airfoil/root vertex
        # to intersect the body (e.g. an aft root overhanging a shortened tail).
        # Sweep/dihedral can also bring a ray into the body farther outboard.
        for index in range(1, 129):
            candidate_m = semi_span_m * index / 128.0
            candidate_value, _candidate, boundary_m = residual(candidate_m)
            if boundary_m > 0.0 and candidate_value < 0.0:
                lower_m, lower_value = candidate_m, candidate_value
                break
        else:
            return _point
    upper_m: float | None = None
    previous_m = lower_m
    previous_value = lower_value
    for index in range(1, 129):
        candidate_m = lower_m + (semi_span_m-lower_m) * index / 128.0
        candidate_value, _point, _boundary = residual(candidate_m)
        if candidate_value >= 0.0:
            lower_m = previous_m
            lower_value = previous_value
            upper_m = candidate_m
            break
        previous_m = candidate_m
        previous_value = candidate_value
    if upper_m is None:
        raise attachment_error(f"The fuselage consumes the available {surface_name.replace('_', ' ')} semi-span.")
    for _iteration in range(60):
        middle_m = 0.5 * (lower_m + upper_m)
        middle_value, _point, _boundary = residual(middle_m)
        if middle_value < 0.0:
            lower_m = middle_m
            lower_value = middle_value
        else:
            upper_m = middle_m
    station_m = 0.5 * (lower_m + upper_m)
    _value, point, _boundary = residual(station_m)
    return point


def _append_wing_control_surfaces(
    curves: list[Curve3D],
    *,
    settings: Mapping[str, Any],
    root_x_m: float,
    planform_stations: Sequence[tuple[float, float, float]],
    mount_z_m: float,
    dihedral_deg: float,
    root_incidence_deg: float,
    tip_incidence_deg: float,
    root_airfoil: AirfoilProfile,
    tip_airfoil: AirfoilProfile,
    airfoil_count: int,
    gap_m: float,
) -> None:
    """Append mirrored airfoil control bodies and the matching wing cutout."""

    if not bool(settings.get("enabled")):
        return
    inboard = _finite(
        settings.get("inboard_span_fraction"),
        "geometry.control_surfaces.wing.inboard_span_fraction",
    )
    outboard = _finite(
        settings.get("outboard_span_fraction"),
        "geometry.control_surfaces.wing.outboard_span_fraction",
    )
    chord_fraction = _finite(
        settings.get("chord_fraction"),
        "geometry.control_surfaces.wing.chord_fraction",
    )
    deflection_deg = _finite(
        settings.get("deflection_deg"),
        "geometry.control_surfaces.wing.deflection_deg",
    )
    if not 0.0 <= inboard < outboard <= 1.0:
        raise ValueError(
            "Wing control-surface span fractions must satisfy "
            "0 <= inboard < outboard <= 1."
        )
    if not 0.01 <= chord_fraction <= 0.60:
        raise ValueError(
            "geometry.control_surfaces.wing.chord_fraction must be from 0.01 through 0.60."
        )
    if not -60.0 <= deflection_deg <= 60.0:
        raise ValueError(
            "geometry.control_surfaces.wing.deflection_deg must be from -60 through 60."
        )
    if not 0.0 <= gap_m <= 0.02:
        raise ValueError("geometry.control_surfaces.wing.gap_m must be from 0 through 0.02.")

    angle = math.radians(deflection_deg)
    semi_span_m = planform_stations[-1][0]

    def point(station_m: float, x_fraction: float) -> Point3D:
        return _wing_surface_point(
            normalized_point=(x_fraction, 0.0),
            station_m=station_m,
            root_x_m=root_x_m,
            planform_stations=planform_stations,
            mount_z_m=mount_z_m,
            dihedral_deg=dihedral_deg,
            root_incidence_deg=root_incidence_deg,
            tip_incidence_deg=tip_incidence_deg,
        )

    def deflected_trailing_edge(hinge: Point3D, trailing: Point3D) -> Point3D:
        dx = trailing[0] - hinge[0]
        dz = trailing[2] - hinge[2]
        return (
            hinge[0] + dx * math.cos(angle) + dz * math.sin(angle),
            trailing[1],
            hinge[2] - dx * math.sin(angle) + dz * math.cos(angle),
        )

    exposed_root = planform_stations[0][0]
    exposed_span = semi_span_m-exposed_root
    inboard_m = exposed_root + inboard * exposed_span
    outboard_m = exposed_root + outboard * exposed_span
    locked = settings.get("perpendicular_front_edge", False)
    if not isinstance(locked, bool):
        raise ValueError("geometry.control_surfaces.wing.perpendicular_front_edge must be true or false.")
    if locked:
        from .control_front_edge import append_perpendicular_controls
        def surface_point(station, normalized):
            return _wing_surface_point(normalized_point=normalized, station_m=station,
                root_x_m=root_x_m, planform_stations=planform_stations, mount_z_m=mount_z_m,
                dihedral_deg=dihedral_deg, root_incidence_deg=root_incidence_deg,
                tip_incidence_deg=tip_incidence_deg)
        append_perpendicular_controls(curves,point=point,surface_point=surface_point,
            stations=planform_stations,root_airfoil=root_airfoil,tip_airfoil=tip_airfoil,
            airfoil_count=airfoil_count,inboard=inboard,outboard=outboard,
            chord_fraction=chord_fraction,gap_m=gap_m,deflection_deg=deflection_deg)
        return
    hinge_fraction = 1.0 - chord_fraction
    hinge_inboard = point(inboard_m, hinge_fraction)
    hinge_outboard = point(outboard_m, hinge_fraction)
    trailing_inboard = deflected_trailing_edge(hinge_inboard, point(inboard_m, 1.0))
    trailing_outboard = deflected_trailing_edge(hinge_outboard, point(outboard_m, 1.0))
    breaks=sorted({s[0] for s in planform_stations if inboard_m<s[0]<outboard_m})
    right = (hinge_inboard, *(point(y,hinge_fraction) for y in breaks), hinge_outboard,
             trailing_outboard, *(deflected_trailing_edge(point(y,hinge_fraction),point(y,1.)) for y in reversed(breaks)), trailing_inboard)
    left = tuple((x_m, -y_m, z_m) for x_m, y_m, z_m in right)
    curves.extend(
        (
            Curve3D("wing.control_surface.right", right, "control_surface", closed=True),
            Curve3D("wing.control_surface.left", left, "control_surface", closed=True),
        )
    )
    # The cutter remains at zero deflection, while the actual control body
    # rotates about its spanwise hinge. Each is independent of the wing loft.
    control_stations=sorted({inboard_m,(inboard_m+outboard_m)/2,outboard_m,*breaks})
    for index, station_m in enumerate(control_stations):
        normalized = blend_airfoils(
            root_airfoil, tip_airfoil, (station_m-exposed_root) / exposed_span,
            point_count=airfoil_count,
        )
        hinge = point(station_m, hinge_fraction)
        upper = normalized[: min(range(len(normalized)), key=lambda i: normalized[i][0]) + 1]
        lower = normalized[len(upper) - 1:] + (normalized[0],)

        def intersection(points: Sequence[tuple[float, float]], x_fraction: float) -> tuple[float, float]:
            for first, second in zip(points, points[1:]):
                if (first[0] - x_fraction) * (second[0] - x_fraction) <= 0.0:
                    fraction = (x_fraction - first[0]) / (second[0] - first[0])
                    return (x_fraction, first[1] + fraction * (second[1] - first[1]))
            raise ValueError("Control hinge lies outside the airfoil profile.")

        profile = (
            tuple(intersection(upper, 1.0 - chord_fraction * i / 12.0) for i in range(13))
            + tuple(intersection(lower, hinge_fraction + chord_fraction * i / 12.0) for i in range(12))
        )
        for sign, side in ((1, "right"), (-1, "left")):
            section: list[Point3D] = []
            for normalized_point in profile:
                x_m, y_m, z_m = _wing_surface_point(
                    normalized_point=normalized_point,
                    station_m=station_m,
                    root_x_m=root_x_m,
                    planform_stations=planform_stations,
                    mount_z_m=mount_z_m,
                    dihedral_deg=dihedral_deg,
                    root_incidence_deg=root_incidence_deg,
                    tip_incidence_deg=tip_incidence_deg,
                )
                dx, dz = x_m - hinge[0], z_m - hinge[2]
                section.append((
                    hinge[0] + dx * math.cos(angle) + dz * math.sin(angle),
                    sign * y_m,
                    hinge[2] - dx * math.sin(angle) + dz * math.cos(angle),
                ))
            curves.append(Curve3D(
                f"wing.control_surface.section.{index}.{side}",
                tuple(section), "control_surface", closed=True,
            ))
        # The cutter has a deliberately generous vertical range to pass
        # through both skins. Its spanwise ends provide a finite hinge gap.
        for offset, suffix in ((-gap_m, "inner"), (gap_m, "outer")) if index in (0, len(control_stations)-1) else ((0.0, "middle"),):
            if (index == 0 and offset > 0) or (index == len(control_stations)-1 and offset < 0):
                continue
            cut_y = station_m + offset
            cut_hinge = point(max(0.0, min(semi_span_m, cut_y)), hinge_fraction)
            aft = root_x_m + max(trailing for _station, _leading, trailing in planform_stations) + 1.0
            for sign, side in ((1, "right"), (-1, "left")):
                curves.append(Curve3D(
                    f"wing.cutout.section.{index}.{suffix}.{side}",
                    ((cut_hinge[0] - gap_m, sign * cut_y, -1.0),
                     (aft, sign * cut_y, -1.0),
                     (aft, sign * cut_y, 1.0),
                     (cut_hinge[0] - gap_m, sign * cut_y, 1.0)),
                    "cutout", closed=True,
                ))


def _append_horizontal_surface(
    curves: list[Curve3D],
    *,
    name: str,
    category: str,
    root_x_m: float,
    stations: Sequence[tuple[float, float, float]],
    dihedral_deg: float,
    root_incidence_deg: float,
    tip_incidence_deg: float,
    root_airfoil: AirfoilProfile,
    tip_airfoil: AirfoilProfile,
    airfoil_count: int,
    mount_z_m: float = 0.0,
    root_clearance_m: float = 0.0,
    root_fairing_fraction: float = 0.01,
    spanwise_section_count: int | None = None,
    fuselage_profiles: Sequence[FuselageProfile] | None = None,
    cad_sections: list[tuple[Point3D, ...]] | None = None,
) -> float | None:
    normalized = blend_airfoils(
        root_airfoil,
        tip_airfoil,
        0.0,
        point_count=airfoil_count,
    )
    full_span_m = float(stations[-1][0])
    dihedral = math.radians(dihedral_deg)
    edge_points: dict[str, dict[int, list[Point3D]]] = {
        "leading_edge": {-1: [], 1: []},
        "quarter_chord": {-1: [], 1: []},
        "trailing_edge": {-1: [], 1: []},
    }
    working_stations = tuple(stations)
    if fuselage_profiles is not None:
        right_root = tuple(
            _conformal_horizontal_root_point(
                surface_name=name,
                normalized_point=point,
                root_x_m=root_x_m,
                planform_stations=working_stations,
                fuselage_profiles=fuselage_profiles,
                mount_z_m=mount_z_m,
                root_clearance_m=root_clearance_m,
                dihedral_deg=dihedral_deg,
                root_incidence_deg=root_incidence_deg,
                tip_incidence_deg=tip_incidence_deg,
            )
            for point in normalized
        )
        if not any(_fuselage_boundary_y(fuselage_profiles, x, z) > 1e-9
                   and y > root_clearance_m+1e-9 for x,y,z in right_root):
            first_x, last_x = fuselage_profiles[0][0], fuselage_profiles[-1][0]
            xs = [p[0] for p in right_root]
            raise (WingAttachmentError if name == "wing" else ValueError)(
                f"The {name.replace('_', ' ')} has no root contact with the fuselage. "
                f"Its computed root spans x={min(xs):.3f} to {max(xs):.3f} m "
                f"({max(xs)-min(xs):.3f} m front to back); the fuselage spans "
                f"x={first_x:.3f} to {last_x:.3f} m. "
                "Move Wing placement toward the body, or bring Mount height closer to zero. "
                "In Hold exposed area mode the root chord is calculated; choose Hold root chord to set it directly."
            )
        left_root = tuple((x_m, -y_m, z_m) for x_m, y_m, z_m in right_root)
        curves.extend(
            (
                Curve3D(f"{name}.section.0.right", right_root, category, closed=True),
                Curve3D(f"{name}.section.0.left", left_root, category, closed=True),
            )
        )
        reference_roots: dict[str, Point3D] = {}
        for edge_name, fraction in (
            ("leading_edge", 0.0),
            ("quarter_chord", 0.25),
            ("trailing_edge", 1.0),
        ):
            reference_roots[edge_name] = _conformal_horizontal_root_point(
                surface_name=name,
                normalized_point=(fraction, 0.0),
                root_x_m=root_x_m,
                planform_stations=working_stations,
                fuselage_profiles=fuselage_profiles,
                mount_z_m=mount_z_m,
                root_clearance_m=root_clearance_m,
                dihedral_deg=dihedral_deg,
                root_incidence_deg=root_incidence_deg,
                tip_incidence_deg=tip_incidence_deg,
            )
            for sign in (-1, 1):
                point = reference_roots[edge_name]
                edge_points[edge_name][sign].append((point[0], sign * point[1], point[2]))
        attachment_extent_m = max(
            [point[1] for point in right_root]
            + [point[1] for point in reference_roots.values()]
        )
        section_count = spanwise_section_count or max(3, len(working_stations))
        remaining_span_m = working_stations[-1][0] - attachment_extent_m
        if not 0.0 <= root_fairing_fraction < 1.0:
            raise ValueError(f"{name} root fairing fraction must be at least zero and below one.")
        start_m = attachment_extent_m + max(1e-5, root_fairing_fraction * remaining_span_m)
        exposed_corners = [station for station, _leading, _trailing in working_stations[1:-1]
                           if attachment_extent_m < station < working_stations[-1][0]]
        if exposed_corners:
            # A small root transition must not step over an exposed corner.
            start_m = min(start_m, min(exposed_corners))
        working_stations = _sample_planform_stations(
            working_stations,
            start_m=start_m,
            count=section_count - 1,
        )
        starting_index = 1
    else:
        attachment_extent_m = None
        starting_index = 0

    if cad_sections is not None:
        # Preserve the actual clamped root and every planform corner. A
        # conformal root can expose a TE segment inboard of the LE attachment;
        # extrapolating two outboard sections erases that segment in CAD.
        positions = sorted({0.0, *(s[0] for s in stations), *(s[0] for s in working_stations)})
        # The exposed-area root can be numerically just above zero when the
        # leading edge overhangs the nose. Do not loft a zero-length interval.
        distinct = []
        for y in positions:
            if not distinct or y-distinct[-1] > 1e-9:
                distinct.append(y)
        for y in distinct:
            leading, trailing = _interpolate_planform(stations, y)
            fraction = min(1.0, max(0.0, (y-stations[0][0])/(full_span_m-stations[0][0])))
            foil = blend_airfoils(root_airfoil, tip_airfoil, fraction, point_count=airfoil_count)
            cad_sections.append(_horizontal_section(foil,
                leading_edge_x_m=root_x_m+leading, chord_m=trailing-leading, y_m=y,
                base_z_m=mount_z_m+y*math.tan(dihedral),
                incidence_deg=_spanwise_incidence_deg(root_incidence_deg, tip_incidence_deg,
                    y, full_span_m, stations[0][0])))

    for station_index, (station_m, leading_m, trailing_m) in enumerate(
        working_stations, start=starting_index
    ):
        chord_m = trailing_m - leading_m
        if chord_m <= 0.0:
            continue
        normalized = blend_airfoils(
            root_airfoil,
            tip_airfoil,
            (station_m-stations[0][0]) / (full_span_m-stations[0][0]),
            point_count=airfoil_count,
        )
        incidence_deg = _spanwise_incidence_deg(
            root_incidence_deg,
            tip_incidence_deg,
            station_m,
            full_span_m,
            stations[0][0],
        )
        section_signs = (1,) if station_m == 0.0 else (-1, 1)
        for sign in section_signs:
            y_m = sign * station_m
            z_m = mount_z_m + station_m * math.tan(dihedral)
            section = _horizontal_section(
                normalized,
                leading_edge_x_m=root_x_m + leading_m,
                chord_m=chord_m,
                y_m=y_m,
                base_z_m=z_m,
                incidence_deg=incidence_deg,
            )
            curves.append(
                Curve3D(
                    f"{name}.section.{station_index}.{'right' if sign > 0 else 'left'}",
                    section,
                    category,
                    closed=True,
                )
            )
        edge_signs = (-1, 1)
        for sign in edge_signs:
            y_m = sign * station_m
            z_m = mount_z_m + station_m * math.tan(dihedral)
            for edge_name, fraction in (("leading_edge", 0.0), ("quarter_chord", 0.25), ("trailing_edge", 1.0)):
                edge_points[edge_name][sign].append(
                    _section_reference_point(
                        leading_edge_x_m=root_x_m + leading_m,
                        chord_m=chord_m,
                        x_fraction=fraction,
                        y_m=y_m,
                        base_z_m=z_m,
                        incidence_deg=incidence_deg,
                    )
                )
    for edge_name, sides in edge_points.items():
        for sign, points in sides.items():
            if len(points) >= 2:
                curves.append(
                    Curve3D(
                        f"{name}.{edge_name}.{'right' if sign > 0 else 'left'}",
                        tuple(points),
                        category,
                    )
                )
    return attachment_extent_m


def _trapezoid_stations(
    *,
    total_area_m2: float,
    aspect_ratio: float,
    taper_ratio: float,
    quarter_chord_sweep_deg: float,
) -> tuple[tuple[float, float, float], ...]:
    semi_span_m = math.sqrt(total_area_m2 * aspect_ratio) / 2.0
    root_chord_m = total_area_m2 / (semi_span_m * (1.0 + taper_ratio))
    tip_chord_m = taper_ratio * root_chord_m
    leading_offset_m = (
        semi_span_m * math.tan(math.radians(quarter_chord_sweep_deg))
        - 0.25 * (tip_chord_m - root_chord_m)
    )
    return (
        (0.0, 0.0, root_chord_m),
        (semi_span_m, leading_offset_m, leading_offset_m + tip_chord_m),
    )


def _vertical_tail_point(
    normalized_point: tuple[float, float],
    *,
    station_m: float,
    root_x_m: float,
    lateral_m: float,
    mount_z_m: float,
    planform_stations: Sequence[tuple[float, float, float]],
    cant_deg: float = 0.0,
) -> Point3D:
    leading_m, trailing_m = _interpolate_planform(planform_stations, station_m)
    chord_m = trailing_m - leading_m
    x_fraction, thickness_fraction = normalized_point
    angle = math.radians(cant_deg)
    thickness_m = thickness_fraction * chord_m * (-1 if cant_deg < 0 else 1)
    return (
        root_x_m + leading_m + x_fraction * chord_m,
        lateral_m + thickness_m * math.cos(angle) + station_m * math.sin(angle),
        mount_z_m - thickness_m * math.sin(angle) + station_m * math.cos(angle),
    )


def _conformal_vertical_root_point(
    normalized_point: tuple[float, float],
    *,
    root_x_m: float,
    lateral_m: float,
    mount_z_m: float,
    root_clearance_m: float,
    planform_stations: Sequence[tuple[float, float, float]],
    cant_deg: float = 0.0,
    fuselage_profiles: Sequence[FuselageProfile],
) -> Point3D:
    """Find the first point along the canted span that exits the fuselage."""

    height_m = planform_stations[-1][0]

    def residual(station_m: float) -> tuple[float, Point3D, float]:
        point = _vertical_tail_point(
            normalized_point,
            station_m=station_m,
            root_x_m=root_x_m,
            lateral_m=lateral_m,
            mount_z_m=mount_z_m,
            planform_stations=planform_stations,
            cant_deg=cant_deg,
        )
        boundary_m = _fuselage_boundary_z(fuselage_profiles, point[0], point[1])
        return point[2] - boundary_m - root_clearance_m, point, boundary_m

    lower_m = 0.0
    lower_value, lower_point, center_boundary_m = residual(lower_m)
    if center_boundary_m <= mount_z_m and lower_value >= 0.0:
        return lower_point
    if lower_value >= 0.0:
        return lower_point
    upper_m: float | None = None
    previous_m = lower_m
    previous_value = lower_value
    for index in range(1, 129):
        candidate_m = height_m * index / 128.0
        candidate_value, _point, _boundary = residual(candidate_m)
        if candidate_value >= 0.0:
            lower_m = previous_m
            lower_value = previous_value
            upper_m = candidate_m
            break
        previous_m = candidate_m
        previous_value = candidate_value
    if upper_m is None:
        raise ValueError("The fuselage consumes the available vertical-tail height.")
    for _iteration in range(60):
        middle_m = 0.5 * (lower_m + upper_m)
        middle_value, _point, _boundary = residual(middle_m)
        if middle_value < 0.0:
            lower_m = middle_m
            lower_value = middle_value
        else:
            upper_m = middle_m
    station_m = 0.5 * (lower_m + upper_m)
    _value, point, _boundary = residual(station_m)
    return point


def _append_vertical_tail(
    curves: list[Curve3D],
    *,
    name: str,
    root_x_m: float,
    lateral_m: float,
    area_m2: float,
    aspect_ratio: float,
    taper_ratio: float,
    sweep_deg: float,
    root_airfoil: AirfoilProfile,
    tip_airfoil: AirfoilProfile,
    airfoil_count: int,
    mount_z_m: float,
    root_clearance_m: float,
    root_fairing_fraction: float,
    spanwise_section_count: int,
    fuselage_profiles: Sequence[FuselageProfile],
    cant_deg: float = 0.0,
    stations=None,
) -> float | None:
    height_m = math.sqrt(area_m2 * aspect_ratio)
    root_chord_m = 2.0 * area_m2 / (height_m * (1.0 + taper_ratio))
    tip_chord_m = taper_ratio * root_chord_m
    tip_le_m = height_m * math.tan(math.radians(sweep_deg)) - 0.25 * (tip_chord_m - root_chord_m)
    normalized = blend_airfoils(
        root_airfoil,
        tip_airfoil,
        0.0,
        point_count=airfoil_count,
    )
    planform_stations = stations or (
        (0.0, 0.0, root_chord_m),
        (height_m, tip_le_m, tip_le_m + tip_chord_m),
    )
    height_m=planform_stations[-1][0]
    root_chord_m=planform_stations[0][2]-planform_stations[0][1]
    if not 0.0 <= root_fairing_fraction < 1.0:
        raise ValueError(f"{name} root fairing fraction must be at least zero and below one.")

    center_boundary_m = _fuselage_boundary_z(
        fuselage_profiles, root_x_m + 0.25 * root_chord_m, lateral_m
    )
    has_conformal_root = center_boundary_m > mount_z_m
    edge_points: dict[str, list[Point3D]] = {
        "leading_edge": [],
        "quarter_chord": [],
        "trailing_edge": [],
    }
    if has_conformal_root:
        root = tuple(
            _conformal_vertical_root_point(
                point,
                root_x_m=root_x_m,
                lateral_m=lateral_m,
                mount_z_m=mount_z_m,
                root_clearance_m=root_clearance_m,
                planform_stations=planform_stations,
                cant_deg=cant_deg,
                fuselage_profiles=fuselage_profiles,
            )
            for point in normalized
        )
        curves.append(Curve3D(f"{name}.section.0", root, "vertical_tail", closed=True))
        reference_roots: dict[str, Point3D] = {}
        for edge_name, fraction in (
            ("leading_edge", 0.0),
            ("quarter_chord", 0.25),
            ("trailing_edge", 1.0),
        ):
            reference_roots[edge_name] = _conformal_vertical_root_point(
                (fraction, 0.0),
                root_x_m=root_x_m,
                lateral_m=lateral_m,
                mount_z_m=mount_z_m,
                root_clearance_m=root_clearance_m,
                planform_stations=planform_stations,
                cant_deg=cant_deg,
                fuselage_profiles=fuselage_profiles,
            )
            edge_points[edge_name].append(reference_roots[edge_name])
        attachment_height_m = max(
            [(point[1] - lateral_m) * math.sin(math.radians(cant_deg))
             + (point[2] - mount_z_m) * math.cos(math.radians(cant_deg))
             for point in (*root, *reference_roots.values())]
        )
        remaining_height_m = height_m - attachment_height_m
        start_m = attachment_height_m + max(
            1e-5, root_fairing_fraction * remaining_height_m
        )
        working_stations = _sample_planform_stations(
            planform_stations,
            start_m=start_m,
            count=spanwise_section_count - 1,
        )
        starting_index = 1
    else:
        attachment_height_m = None
        working_stations = _sample_planform_stations(planform_stations, start_m=0., count=spanwise_section_count)
        starting_index = 0

    for section_index, (station_m, _leading_m, _trailing_m) in enumerate(
        working_stations, start=starting_index
    ):
        normalized = blend_airfoils(
            root_airfoil,
            tip_airfoil,
            station_m / height_m if height_m > 0.0 else 0.0,
            point_count=airfoil_count,
        )
        section = tuple(
            _vertical_tail_point(
                point,
                station_m=station_m,
                root_x_m=root_x_m,
                lateral_m=lateral_m,
                mount_z_m=mount_z_m,
                planform_stations=planform_stations,
                cant_deg=cant_deg,
            )
            for point in normalized
        )
        curves.append(
            Curve3D(f"{name}.section.{section_index}", section, "vertical_tail", closed=True)
        )
        for edge_name, fraction in (
            ("leading_edge", 0.0),
            ("quarter_chord", 0.25),
            ("trailing_edge", 1.0),
        ):
            edge_points[edge_name].append(
                _vertical_tail_point(
                    (fraction, 0.0),
                    station_m=station_m,
                    root_x_m=root_x_m,
                    lateral_m=lateral_m,
                    mount_z_m=mount_z_m,
                    planform_stations=planform_stations,
                    cant_deg=cant_deg,
                )
            )
    for edge_name, points in edge_points.items():
        curves.append(Curve3D(f"{name}.{edge_name}", tuple(points), "vertical_tail"))
    return attachment_height_m


def _expand_twin_installation(
    curves: list[Curve3D], *, spacing_m: float, engine_face_diameter_m: float,
) -> None:
    """Mirror identical envelopes and branch the shared inlet/scoop reference ducts.

    Ducts are layout lofts; their overlapping upstream sections do not model a
    physical splitter or predict flow division.
    """
    result: list[Curve3D] = []
    ducts: dict[str, list[Curve3D]] = {}
    for curve in curves:
        if curve.category in {"engine", "keepout"}:
            prefix, suffix = curve.name.split(".", 1)
            for side, sign in (("left", -1), ("right", 1)):
                result.append(replace(curve, name=f"{prefix}_{side}.{suffix}",
                    points_m=tuple((x, y + sign * spacing_m / 2, z) for x, y, z in curve.points_m)))
        elif curve.category == "duct" and not curve.name.startswith("side_scoop_"):
            prefix = curve.name.split(".", 1)[0]
            ducts.setdefault(prefix, []).append(curve)
        else:
            result.append(curve)
    for prefix, group in ducts.items():
        sections = [curve for curve in group if curve.closed]
        start = min(point[0] for curve in sections for point in curve.points_m)
        end = max(point[0] for curve in sections for point in curve.points_m)
        for side, sign in (("left", -1), ("right", 1)):
            for curve in group:
                points = []
                for x, y, z in curve.points_m:
                    fraction = (x - start) / (end - start)
                    # The front inlet's old face ring used diffuser-exit size.
                    # Set each new branch face to the canonical engine-face size.
                    if prefix == "duct" and math.isclose(x, end, abs_tol=1e-9):
                        face = next(section for section in sections if math.isclose(section.points_m[0][0], end))
                        center_z = sum(pt[2] for pt in face.points_m) / len(face.points_m)
                        radius = max(abs(pt[1]) for pt in face.points_m)
                        scale = (engine_face_diameter_m / 2) / radius
                        y *= scale
                        z = center_z + (z - center_z) * scale
                    points.append((x, y + sign * spacing_m * fraction / 2, z))
                result.append(replace(curve, name=curve.name.replace(prefix + ".", prefix + "_" + side + ".", 1),
                                      points_m=tuple(points)))
    curves[:] = result


def _fuselage_station_definitions(project):
    """Use the same nose and engine installation envelope for sizing and CAD."""
    section_shape = base_planform(project["geometry"]["fuselage"])
    envelope = envelope_from_project(project)
    if envelope is not None:
        count = _integer(project["geometry"]["fuselage"]["envelope"]["station_count"],
                         "geometry.fuselage.envelope.station_count", minimum=9)
        return envelope.station_definitions(count)
    geometry, aircraft, propulsion = project["geometry"], project["aircraft"], project["propulsion"]
    body_length_m = _positive(aircraft.get("body_length_m"), "aircraft.body_length_m")
    body_width_m = _positive(aircraft.get("body_width_m"), "aircraft.body_width_m")
    body_height_m = _positive(aircraft.get("body_height_m"), "aircraft.body_height_m")
    prop_geometry = geometry["propulsion"]
    installation_mode, clearance_m, blend_length_m, _wall_m, _pylon_m = installation_settings(prop_geometry)
    count = engine_count(project)
    spacing_m = _positive(prop_geometry.get("engine_spacing_m"), "geometry.propulsion.engine_spacing_m", allow_zero=count == 1)
    fuselage = _mapping(geometry.get("fuselage"), "geometry.fuselage")
    station_count = _integer(fuselage.get("station_point_count"), "geometry.fuselage.station_point_count", minimum=12)
    guide_count = _integer(fuselage.get("guide_count"), "geometry.fuselage.guide_count", minimum=4)
    raw_stations = fuselage.get("stations")
    if not isinstance(raw_stations, Sequence) or isinstance(raw_stations, (str, bytes)) or len(raw_stations) < 3:
        raise ValueError("geometry.fuselage.stations must contain at least three stations.")
    station_definitions = tuple(
        _mapping(raw, f"geometry.fuselage.stations[{index}]")
        for index, raw in enumerate(raw_stations)
    )
    override = fuselage.get("shape_exponent_override")
    uniform_dimensions = section_shape == "circle" or not fuselage.get("legacy_section_dimensions",False)
    if uniform_dimensions:
        station_definitions = tuple(dict(s,upper_fraction=float(s["width_fraction"])/2,
                                        lower_fraction=float(s["width_fraction"])/2) for s in station_definitions)
    if section_shape == "circle":
        station_definitions = tuple(elliptical_station(station) for station in station_definitions)
    elif override is not None:
        exponent = _positive(override, "geometry.fuselage.shape_exponent_override")
        station_definitions = tuple(dict(station, shape_exponent=exponent) for station in station_definitions)
    nose = _mapping(geometry.get("nose"), "geometry.nose")
    nose_mode = str(nose.get("mode", "front_inlet")).strip().lower()
    if nose_mode == "front_inlet":
        prop_geometry = _mapping(geometry.get("propulsion"), "geometry.propulsion")
        working_station_definitions = _front_inlet_stations(
            station_definitions,
            body_length_m=body_length_m,
            body_width_m=body_width_m,
            body_height_m=body_height_m,
            inlet_diameter_m=effective_duct_diameter_m(project)
            if str(geometry["inlet"].get("passage_mode", "throat")).strip().lower() == "straight"
            else _positive(prop_geometry.get("inlet_diameter_m"), "geometry.propulsion.inlet_diameter_m"),
            lip_length_m=_positive(
                nose.get("inlet_lip_length_m"),
                "geometry.nose.inlet_lip_length_m",
            ),
            station_count=_integer(
                nose.get("inlet_lip_station_count"),
                "geometry.nose.inlet_lip_station_count",
                minimum=4,
            ),
            curvature=_finite(
                nose.get("inlet_lip_curvature"),
                "geometry.nose.inlet_lip_curvature",
            ),
            profile=nose.get("inlet_lip_profile", "smooth"),
            shape_power=nose.get("inlet_lip_shape_power", 2.0),
        )
    elif nose_mode in {"rounded", "ogive"}:
        working_station_definitions = _closed_nose_stations(
            station_definitions,
            mode=nose_mode,
            length_fraction=_finite(
                nose.get("length_fraction"), "geometry.nose.length_fraction"
            ),
            tip_scale=_positive(nose.get("tip_scale"), "geometry.nose.tip_scale"),
            station_count=_integer(
                nose.get("station_count"), "geometry.nose.station_count", minimum=4
            ),
        )
    else:
        raise ValueError("geometry.nose.mode must be front_inlet, rounded, or ogive.")
    if installation_mode == "expand_fuselage":
        original_sections = working_station_definitions
        working_station_definitions = expand_fuselage_stations(
            working_station_definitions, body_length_m=body_length_m, body_width_m=body_width_m,
            body_height_m=body_height_m,
            center_x_m=body_length_m*_finite(prop_geometry.get("engine_center_x_fraction"), "engine center"),
            center_z_m=_finite(prop_geometry.get("engine_center_z_m"), "engine height"),
            spacing_m=spacing_m if count == 2 else 0.0,
            envelope_radius_m=max(float(propulsion["diameter_mm"])/2000, float(prop_geometry["keepout_diameter_m"])/2),
            envelope_length_m=max(float(propulsion["length_mm"])/1000, float(prop_geometry["keepout_length_m"])),
            clearance_m=clearance_m, blend_length_m=blend_length_m,
        )
        if uniform_dimensions:
            expanded = []
            for station in working_station_definitions:
                original = _interpolate_station_definition(original_sections,station["x_fraction"])
                scale = max(float(station[key])/float(original[key]) for key in
                            ("width_fraction","upper_fraction","lower_fraction"))
                expanded.append(dict(station,**{key:float(original[key])*scale for key in
                    ("width_fraction","upper_fraction","lower_fraction")}))
            working_station_definitions = tuple(expanded)
    return working_station_definitions


def workflow_wing(project: Mapping[str, Any], *, profiles=None):
    """Solve the integrated wing using exposed area and physical tip span.

    The caller supplies geometry defaults. This shares the fuselage envelope
    with the preview, including nose shape and engine-driven expansion.
    """
    wing, geometry, aircraft = project["wing"], project["geometry"]["wing"], project["aircraft"]
    delta = geometry["double_delta"]
    if profiles is None:
        definitions = _fuselage_station_definitions(project)
        profiles = tuple((float(s["x_fraction"])*float(aircraft["body_length_m"]),
                          float(s["width_fraction"])*float(aircraft["body_width_m"])/2,
                          float(s["upper_fraction"])*float(aircraft["body_height_m"]),
                          float(s["lower_fraction"])*float(aircraft["body_height_m"]),
                          float(s.get("shape_exponent", 2))) for s in definitions)
        if any(not all(math.isfinite(v) for v in row) or min(row[1:]) <= 0 for row in profiles):
            raise ValueError("Fuselage profile dimensions and shape exponents must be finite and positive.")
        if any(b[0] <= a[0] for a,b in zip(profiles, profiles[1:])):
            raise ValueError("Fuselage x_fraction values must increase from 0 through 1.")
    alignment = geometry.get("align_aft_to_tail", False)
    if not isinstance(alignment, bool):
        raise ValueError("geometry.wing.align_aft_to_tail must be true or false.")
    if alignment:
        from .wing_aft_alignment import solve_aft_alignment
        return solve_aft_alignment(project, profiles)
    # Only solver inputs belong in the cache key, never workflow results.
    parameters = {k: wing.get(k) for k in ("area_m2", "aspect_ratio", "sizing_mode", "semi_span_m", "kind", "root_chord_m", "quarter_chord_sweep_deg")}
    parameters.update({k: geometry[k] for k in ("tip_chord_m", "mount_z_m", "root_clearance_m", "dihedral_deg", "root_incidence_deg", "tip_incidence_deg")})
    parameters.update(delta)
    horizontal_te = geometry.get("horizontal_te", False)
    if not isinstance(horizontal_te, bool):
        raise ValueError("geometry.wing.horizontal_te must be true or false.")
    parameters["horizontal_te"] = horizontal_te
    if wing["sizing_mode"] == "area" and not (wing.get("kind") == "double_delta" and delta["chord_mode"] == "explicit"):
        parameters["root_chord_m"] = 1.0
        parameters["semi_span_m"] = 0.0
    parameters["root_x_m"] = float(aircraft["body_length_m"])*float(geometry["root_le_x_fraction"])
    return _workflow_wing_cached(tuple(tuple(p) for p in profiles), tuple(sorted(parameters.items())))


@lru_cache(maxsize=128)
def _workflow_wing_cached(profiles, parameters):
    from .exposed_wing import ExposedWingSizingError, solve_exposed_wing
    p = dict(parameters)
    if p.pop("horizontal_te", False):
        from .wing_constraints import HorizontalTEError, solve_horizontal_te
        def solve(changes):
            trial = {**p, **changes}
            return _workflow_wing_cached(profiles, tuple(sorted(trial.items())))
        try:
            return solve_horizontal_te(p, solve, max(row[1] for row in profiles))
        except ValueError as exc:
            if isinstance(exc, HorizontalTEError):
                raise
            raise HorizontalTEError(f"Horizontal TE cannot be maintained: {exc}. Adjust the wing settings or uncheck Horizontal TE.") from exc
    kind, mode = str(p["kind"]), str(p["sizing_mode"]).strip().lower()
    if mode not in {"area", "root_chord"}:
        raise ValueError("wing.sizing_mode must be area or root_chord.")
    explicit = kind == "double_delta" and p["chord_mode"] == "explicit"
    if kind == "double_delta" and p["chord_mode"] not in {"derived", "explicit"}:
        raise ValueError("geometry.wing.double_delta.chord_mode must be derived or explicit.")
    area = _positive(p["area_m2"], "wing.area_m2")
    span = (_positive(p["semi_span_m"], "wing.semi_span_m") if mode == "root_chord" or explicit
            else math.sqrt(area*_positive(p["aspect_ratio"], "wing.aspect_ratio"))/2)
    root = _positive(p["inboard_root_chord_m"] if explicit else p["root_chord_m"], "wing.root_chord_m")

    def panel_factory(chord, length):
        kwargs = dict(kind=kind, tip_chord_m=float(p["tip_chord_m"]),
                      sweep_deg=_finite(p["quarter_chord_sweep_deg"], "wing sweep"), sweep_reference="quarter_chord",
                      break_fraction=_finite(p["break_fraction"], "wing break fraction"), inboard_sweep_deg=_finite(p["inboard_sweep_deg"], "inboard sweep"),
                      outboard_sweep_deg=_finite(p["outboard_sweep_deg"], "outboard sweep"))
        if explicit:
            panel = build_planform(2*length*(root+length*5), length, **kwargs)
            return _explicit_double_delta(panel, p)
        return build_planform(None, length, sizing_mode="root_chord", root_chord_m=chord, **kwargs)

    try:
        return solve_exposed_wing(profiles=profiles, semi_span_m=span, root_x_m=_finite(p["root_x_m"], "wing root placement"),
            mount_z_m=_finite(p["mount_z_m"], "wing mount height"), clearance_m=_positive(p["root_clearance_m"], "root clearance", allow_zero=True),
            dihedral_deg=_finite(p["dihedral_deg"], "wing dihedral"), root_incidence_deg=_finite(p["root_incidence_deg"], "wing root incidence"),
            tip_incidence_deg=_finite(p["tip_incidence_deg"], "wing tip incidence"), panel_factory=panel_factory,
            station_factory=_planform_stations, area_m2=area if mode == "area" and not explicit else None,
            root_chord_m=root, sizing_mode="explicit_chords" if explicit else mode)
    except ExposedWingSizingError as exc:
        raise WingAttachmentError(str(exc)) from exc


def build_aircraft_geometry(project: Mapping[str, Any]) -> AircraftGeometry:
    """Build the complete parametric wireframe for a workflow project."""

    project = geometry_with_defaults(project, normalize_wing=False)
    geometry = _mapping(project["geometry"], "geometry")
    from .inlet_fidelity import resolve_inlet_type, inlet_report
    inlet_type = resolve_inlet_type(geometry)
    aircraft = _mapping(project.get("aircraft"), "aircraft")
    wing = _mapping(project.get("wing"), "wing")
    propulsion = _mapping(project.get("propulsion"), "propulsion")

    body_length_m = _positive(aircraft.get("body_length_m"), "aircraft.body_length_m")
    body_width_m = _positive(aircraft.get("body_width_m"), "aircraft.body_width_m")
    body_height_m = _positive(aircraft.get("body_height_m"), "aircraft.body_height_m")
    curves: list[Curve3D] = []
    prop_geometry = _mapping(geometry.get("propulsion"), "geometry.propulsion")
    if geometry["nose"]["mode"] == "front_inlet" and geometry["inlet"].get("passage_mode") == "straight":
        # This is a private build copy. Keep the user's throat/capture settings
        # intact so switching back to a shaped inlet restores them.
        prop_geometry["inlet_diameter_m"] = effective_duct_diameter_m(project)
        prop_geometry["inlet_exit_diameter_m"] = effective_duct_diameter_m(project)
    installation_mode, clearance_m, blend_length_m, wall_m, pylon_m = installation_settings(prop_geometry)
    count = engine_count(project)
    spacing_m = _positive(prop_geometry.get("engine_spacing_m"), "geometry.propulsion.engine_spacing_m", allow_zero=count == 1)

    fuselage = geometry["fuselage"]
    station_count = _integer(fuselage.get("station_point_count"), "geometry.fuselage.station_point_count", minimum=12)
    guide_count = _integer(fuselage.get("guide_count"), "geometry.fuselage.guide_count", minimum=4)
    nose = geometry["nose"]
    nose_mode = str(nose["mode"]).strip().lower()
    working_station_definitions = _fuselage_station_definitions(project)
    rings: list[tuple[Point3D, ...]] = []
    fuselage_profiles: list[FuselageProfile] = []
    fractions: list[float] = []
    for index, raw in enumerate(working_station_definitions):
        station = _mapping(raw, f"geometry.fuselage.stations[{index}]")
        fraction = _finite(station.get("x_fraction"), f"geometry.fuselage.stations[{index}].x_fraction")
        if not 0.0 <= fraction <= 1.0 or (fractions and fraction <= fractions[-1]):
            raise ValueError("Fuselage x_fraction values must increase from 0 through 1.")
        fractions.append(fraction)
        half_width_m = 0.5 * body_width_m * _positive(
            station.get("width_fraction"), "fuselage width_fraction"
        )
        upper_m = body_height_m * _positive(
            station.get("upper_fraction"), "fuselage upper_fraction"
        )
        lower_m = body_height_m * _positive(
            station.get("lower_fraction"), "fuselage lower_fraction"
        )
        exponent = _positive(station.get("shape_exponent", 2.0), "fuselage shape_exponent")
        ring = _superellipse_ring(
            x_m=fraction * body_length_m,
            half_width_m=half_width_m,
            upper_m=upper_m,
            lower_m=lower_m,
            exponent=exponent,
            count=station_count,
        )
        fuselage_profiles.append(
            (fraction * body_length_m, half_width_m, upper_m, lower_m, exponent)
        )
        rings.append(ring)
        curves.append(Curve3D(f"fuselage.station.{index:02d}", ring, "fuselage", closed=True))
    if fractions[0] != 0.0 or fractions[-1] != 1.0:
        raise ValueError("Fuselage stations must begin at x_fraction 0 and end at 1.")
    for guide_index in range(guide_count):
        point_index = round(guide_index * station_count / guide_count) % station_count
        curves.append(
            Curve3D(
                f"fuselage.guide.{guide_index:02d}",
                tuple(ring[point_index] for ring in rings),
                "fuselage",
            )
        )

    wing_area_m2 = _positive(wing.get("area_m2"), "wing.area_m2")
    aspect_ratio = _positive(wing.get("aspect_ratio"), "wing.aspect_ratio")
    sizing_mode = str(wing.get("sizing_mode", "area")).strip().lower()
    if sizing_mode not in {"area", "root_chord"}:
        raise ValueError("wing.sizing_mode must be area or root_chord.")
    semi_span_m = (
        _positive(wing.get("semi_span_m"), "wing.semi_span_m")
        if sizing_mode == "root_chord"
        else math.sqrt(wing_area_m2 * aspect_ratio) / 2.0
    )
    wing_geometry = _mapping(geometry.get("wing"), "geometry.wing")
    kind = str(wing.get("kind", "straight"))
    double_delta = _mapping(wing_geometry.get("double_delta"), "geometry.wing.double_delta")
    wing_solution = workflow_wing(project, profiles=fuselage_profiles)
    planform = wing_solution.planform
    semi_span_m = planform.semi_span_m
    root_x_m = (wing_solution.root_x_m if wing_solution.root_x_m is not None else
                body_length_m * _finite(wing_geometry.get("root_le_x_fraction"), "geometry.wing.root_le_x_fraction"))
    wing_airfoil_count = _integer(
        wing_geometry.get("airfoil_point_count"),
        "geometry.wing.airfoil_point_count",
        minimum=16,
    )
    wing_root_airfoil = resolve_airfoil(
        project,
        wing_geometry.get("root_airfoil"),
        point_count=wing_airfoil_count,
        legacy_thickness_ratio=_positive(
            wing_geometry.get("airfoil_thickness_ratio"),
            "geometry.wing.airfoil_thickness_ratio",
        ),
    )
    wing_tip_airfoil = resolve_airfoil(
        project,
        wing_geometry.get("tip_airfoil"),
        point_count=wing_airfoil_count,
        legacy_thickness_ratio=_positive(
            wing_geometry.get("airfoil_thickness_ratio"),
            "geometry.wing.airfoil_thickness_ratio",
        ),
    )
    wing_root_incidence_deg = _finite(
        wing_geometry.get("root_incidence_deg"),
        "geometry.wing.root_incidence_deg",
    )
    wing_tip_incidence_deg = _finite(
        wing_geometry.get("tip_incidence_deg"),
        "geometry.wing.tip_incidence_deg",
    )
    wing_cad_sections: list[tuple[Point3D, ...]] = []
    wing_root_attachment_m = _append_horizontal_surface(
        curves,
        name="wing",
        category="wing",
        root_x_m=root_x_m,
        stations=wing_solution.stations,
        dihedral_deg=_finite(wing_geometry.get("dihedral_deg"), "geometry.wing.dihedral_deg"),
        root_incidence_deg=wing_root_incidence_deg,
        tip_incidence_deg=wing_tip_incidence_deg,
        root_airfoil=wing_root_airfoil,
        tip_airfoil=wing_tip_airfoil,
        airfoil_count=wing_airfoil_count,
        mount_z_m=_finite(wing_geometry.get("mount_z_m"), "geometry.wing.mount_z_m"),
        root_clearance_m=_positive(
            wing_geometry.get("root_clearance_m"),
            "geometry.wing.root_clearance_m",
            allow_zero=True,
        ),
        spanwise_section_count=_integer(
            wing_geometry.get("spanwise_section_count"),
            "geometry.wing.spanwise_section_count",
            minimum=3,
        ),
        fuselage_profiles=fuselage_profiles,
        cad_sections=wing_cad_sections,
    )

    wing_control_surface = _mapping(
        _mapping(geometry.get("control_surfaces"), "geometry.control_surfaces").get("wing"),
        "geometry.control_surfaces.wing",
    )
    requested_control_inboard = float(wing_control_surface["inboard_span_fraction"])
    if installation_mode == "expand_fuselage" and bool(wing_control_surface.get("enabled")):
        wing_control_surface = dict(wing_control_surface)
        exposed_root = wing_solution.root_station_m
        effective_inboard = max(requested_control_inboard,
            (max(profile[1] for profile in fuselage_profiles)-exposed_root)/(semi_span_m-exposed_root) + .02)
        if effective_inboard >= float(wing_control_surface["outboard_span_fraction"]):
            raise ValueError("Expanded fuselage consumes the wing control span; increase wing span, reduce engine spacing, or disable wing controls.")
        wing_control_surface["inboard_span_fraction"] = effective_inboard
    wing_planform_stations = wing_solution.stations
    _append_wing_control_surfaces(
        curves,
        settings=wing_control_surface,
        root_x_m=root_x_m,
        planform_stations=wing_planform_stations,
        mount_z_m=_finite(wing_geometry.get("mount_z_m"), "geometry.wing.mount_z_m"),
        dihedral_deg=_finite(
            wing_geometry.get("dihedral_deg"), "geometry.wing.dihedral_deg"
        ),
        root_incidence_deg=wing_root_incidence_deg,
        tip_incidence_deg=wing_tip_incidence_deg,
        root_airfoil=wing_root_airfoil,
        tip_airfoil=wing_tip_airfoil,
        airfoil_count=wing_airfoil_count,
        gap_m=_positive(wing_control_surface.get("gap_m"), "geometry.control_surfaces.wing.gap_m", allow_zero=True),
    )

    horizontal_tail_attachment_m: float | None = None
    horizontal_tail = _mapping(geometry.get("horizontal_tail"), "geometry.horizontal_tail")
    if bool(horizontal_tail.get("enabled")):
        horizontal_tail_airfoil_count = 28
        horizontal_tail_root_airfoil = resolve_airfoil(
            project,
            horizontal_tail.get("root_airfoil"),
            point_count=horizontal_tail_airfoil_count,
            legacy_thickness_ratio=_positive(
                horizontal_tail.get("airfoil_thickness_ratio"),
                "geometry.horizontal_tail.airfoil_thickness_ratio",
            ),
        )
        horizontal_tail_tip_airfoil = resolve_airfoil(
            project,
            horizontal_tail.get("tip_airfoil"),
            point_count=horizontal_tail_airfoil_count,
            legacy_thickness_ratio=_positive(
                horizontal_tail.get("airfoil_thickness_ratio"),
                "geometry.horizontal_tail.airfoil_thickness_ratio",
            ),
        )
        tail_stations = _trapezoid_stations(
            total_area_m2=_positive(horizontal_tail.get("area_m2"), "geometry.horizontal_tail.area_m2"),
            aspect_ratio=_positive(horizontal_tail.get("aspect_ratio"), "geometry.horizontal_tail.aspect_ratio"),
            taper_ratio=_positive(horizontal_tail.get("taper_ratio"), "geometry.horizontal_tail.taper_ratio", allow_zero=True),
            quarter_chord_sweep_deg=_finite(horizontal_tail.get("quarter_chord_sweep_deg"), "geometry.horizontal_tail.quarter_chord_sweep_deg"),
        )
        horizontal_tail_attachment_m = _append_horizontal_surface(
            curves,
            name="horizontal_tail",
            category="horizontal_tail",
            root_x_m=body_length_m * _finite(horizontal_tail.get("root_le_x_fraction"), "geometry.horizontal_tail.root_le_x_fraction"),
            stations=tail_stations,
            dihedral_deg=_finite(horizontal_tail.get("dihedral_deg"), "geometry.horizontal_tail.dihedral_deg"),
            root_incidence_deg=_finite(
                horizontal_tail.get("incidence_deg"),
                "geometry.horizontal_tail.incidence_deg",
            ),
            tip_incidence_deg=_finite(
                horizontal_tail.get("incidence_deg"),
                "geometry.horizontal_tail.incidence_deg",
            ),
            root_airfoil=horizontal_tail_root_airfoil,
            tip_airfoil=horizontal_tail_tip_airfoil,
            airfoil_count=horizontal_tail_airfoil_count,
            mount_z_m=_finite(horizontal_tail.get("mount_z_m"), "geometry.horizontal_tail.mount_z_m"),
            root_clearance_m=_positive(
                horizontal_tail.get("root_clearance_m"),
                "geometry.horizontal_tail.root_clearance_m",
                allow_zero=True,
            ),
            root_fairing_fraction=_finite(
                horizontal_tail.get("root_fairing_fraction"),
                "geometry.horizontal_tail.root_fairing_fraction",
            ),
            spanwise_section_count=_integer(
                horizontal_tail.get("spanwise_section_count"),
                "geometry.horizontal_tail.spanwise_section_count",
                minimum=3,
            ),
            fuselage_profiles=fuselage_profiles,
        )

    vertical_tail_attachment_heights_m: list[float | None] = []
    vertical_tail = _mapping(geometry.get("vertical_tail"), "geometry.vertical_tail")
    if bool(vertical_tail.get("enabled")):
        vertical_tail_airfoil_count = 28
        vertical_tail_root_airfoil = resolve_airfoil(
            project,
            vertical_tail.get("root_airfoil"),
            point_count=vertical_tail_airfoil_count,
            legacy_thickness_ratio=_positive(
                vertical_tail.get("airfoil_thickness_ratio"),
                "geometry.vertical_tail.airfoil_thickness_ratio",
            ),
        )
        vertical_tail_tip_airfoil = resolve_airfoil(
            project,
            vertical_tail.get("tip_airfoil"),
            point_count=vertical_tail_airfoil_count,
            legacy_thickness_ratio=_positive(
                vertical_tail.get("airfoil_thickness_ratio"),
                "geometry.vertical_tail.airfoil_thickness_ratio",
            ),
        )
        count = _integer(vertical_tail.get("count"), "geometry.vertical_tail.count", minimum=1)
        if count not in {1, 2}:
            raise ValueError("geometry.vertical_tail.count must be 1 or 2.")
        configuration = str(vertical_tail.get("configuration", "vertical"))
        cant_deg = _finite(vertical_tail.get("cant_deg", 0.0), "geometry.vertical_tail.cant_deg")
        if configuration not in {"vertical", "v_tail"}:
            raise ValueError("Tail configuration must be vertical or v_tail.")
        if not 0.0 <= cant_deg < 90.0:
            raise ValueError("Tail cant must be at least zero and below 90 degrees from vertical.")
        if (cant_deg > 0.0 or configuration == "v_tail") and count != 2:
            raise ValueError("Canted and V-tail configurations require two panels.")
        if configuration == "v_tail" and cant_deg == 0.0:
            raise ValueError("A V-tail requires a positive cant angle from vertical.")
        lateral = semi_span_m * _finite(
            vertical_tail.get("lateral_fraction_of_semispan"),
            "geometry.vertical_tail.lateral_fraction_of_semispan",
        )
        laterals = (0.0,) if count == 1 else (-lateral, lateral)
        vertical_stations=vertical_tail_stations(vertical_tail)
        if vertical_tail.get('align_aft_to_tail'):
            vertical_tail['root_le_x_fraction']=(body_length_m-max(s[2] for s in vertical_stations))/body_length_m
        tail_curve_start=len(curves)
        alignment_bracket=None
        previous_alignment=None
        for alignment_iteration in range(64):
            del curves[tail_curve_start:]
            vertical_tail_attachment_heights_m.clear()
            for index, lateral_m in enumerate(laterals):
                vertical_tail_attachment_heights_m.append(
                    _append_vertical_tail(
                        curves,
                        name=(f"vertical_tail.{'left' if index == 0 else 'right'}"
                              if cant_deg > 0 else f"vertical_tail.{index + 1}"),
                        cant_deg=(-cant_deg if index == 0 else cant_deg),
                        stations=vertical_stations,
                        root_x_m=body_length_m
                        * _finite(
                            vertical_tail.get("root_le_x_fraction"),
                            "geometry.vertical_tail.root_le_x_fraction",
                        ),
                        lateral_m=lateral_m,
                        area_m2=_positive(
                            vertical_tail.get("each_area_m2"),
                            "geometry.vertical_tail.each_area_m2",
                        ),
                        aspect_ratio=_positive(
                            vertical_tail.get("aspect_ratio"),
                            "geometry.vertical_tail.aspect_ratio",
                        ),
                        taper_ratio=_positive(
                            vertical_tail.get("taper_ratio"),
                            "geometry.vertical_tail.taper_ratio",
                            allow_zero=True,
                        ),
                        sweep_deg=_finite(
                            vertical_tail.get("quarter_chord_sweep_deg"),
                            "geometry.vertical_tail.quarter_chord_sweep_deg",
                        ),
                        root_airfoil=vertical_tail_root_airfoil,
                        tip_airfoil=vertical_tail_tip_airfoil,
                        airfoil_count=vertical_tail_airfoil_count,
                        mount_z_m=_finite(
                            vertical_tail.get("mount_z_m"),
                            "geometry.vertical_tail.mount_z_m",
                        ),
                        root_clearance_m=_positive(
                            vertical_tail.get("root_clearance_m"),
                            "geometry.vertical_tail.root_clearance_m",
                            allow_zero=True,
                        ),
                        root_fairing_fraction=_finite(
                            vertical_tail.get("root_fairing_fraction"),
                            "geometry.vertical_tail.root_fairing_fraction",
                        ),
                        spanwise_section_count=_integer(
                            vertical_tail.get("spanwise_section_count"),
                            "geometry.vertical_tail.spanwise_section_count",
                            minimum=3,
                        ),
                        fuselage_profiles=fuselage_profiles,
                    )
                )
            if not vertical_tail.get('align_aft_to_tail'):break
            aft=max(p[0] for c in curves[tail_curve_start:] if '.section.' in c.name for p in c.points_m)
            residual=body_length_m-aft
            if abs(residual)<1e-9:break
            x=body_length_m*vertical_tail['root_le_x_fraction']
            if previous_alignment is not None and previous_alignment[1]*residual<0:
                alignment_bracket=sorted((previous_alignment,(x,residual)))
            if alignment_bracket is not None:
                (lo,fl),(hi,fh)=alignment_bracket
                if fl*residual<0:hi,fh=x,residual
                else:lo,fl=x,residual
                alignment_bracket=[(lo,fl),(hi,fh)]
                target=(lo+hi)/2
            else:target=x+residual
            previous_alignment=x,residual
            vertical_tail['root_le_x_fraction']=target/body_length_m
        else:
            raise ValueError('Tail aft alignment could not converge. Adjust tail dimensions/mount or release Align aft edge with fuselage tail.')

    from .tail_controls import append_tail_controls
    tail_controls = append_tail_controls(curves, project, geometry["control_surfaces"]["vertical_tail"],
                                         vertical_tail, body_length_m, semi_span_m)

    prop_geometry = _mapping(geometry.get("propulsion"), "geometry.propulsion")
    engine_length_m = _positive(propulsion.get("length_mm"), "propulsion.length_mm") / 1000.0
    engine_radius_m = _positive(propulsion.get("diameter_mm"), "propulsion.diameter_mm") / 2000.0
    engine_center_x_m = body_length_m * _finite(prop_geometry.get("engine_center_x_fraction"), "geometry.propulsion.engine_center_x_fraction")
    engine_z_m = _finite(prop_geometry.get("engine_center_z_m"), "geometry.propulsion.engine_center_z_m")
    ring_count = _integer(prop_geometry.get("ring_point_count"), "geometry.propulsion.ring_point_count", minimum=12)
    engine_front_x_m = engine_center_x_m - 0.5 * engine_length_m
    engine_aft_x_m = engine_center_x_m + 0.5 * engine_length_m
    engine_rings = _engine_profile_rings(
        front_x_m=engine_front_x_m,
        length_m=engine_length_m,
        maximum_radius_m=engine_radius_m,
        z_center_m=engine_z_m,
        inlet_diameter_fraction=_finite(
            (float(propulsion["inlet_diameter_mm"]) / float(propulsion["diameter_mm"])
             if propulsion.get("inlet_diameter_mm") is not None
             else prop_geometry.get("engine_inlet_diameter_fraction")),
            "geometry.propulsion.engine_inlet_diameter_fraction",
        ),
        exhaust_diameter_fraction=_finite(
            prop_geometry.get("engine_exhaust_diameter_fraction"),
            "geometry.propulsion.engine_exhaust_diameter_fraction",
        ),
        case_start_fraction=_finite(
            prop_geometry.get("engine_case_start_fraction"),
            "geometry.propulsion.engine_case_start_fraction",
        ),
        case_end_fraction=_finite(
            prop_geometry.get("engine_case_end_fraction"),
            "geometry.propulsion.engine_case_end_fraction",
        ),
        count=ring_count,
    )
    curves.extend(
        Curve3D(f"engine.station.{name}", ring, "engine", closed=True)
        for name, ring in engine_rings
    )
    for index in range(0, ring_count, max(1, ring_count // 4)):
        curves.append(
            Curve3D(
                f"engine.guide.{index:02d}",
                tuple(ring[index] for _name, ring in engine_rings),
                "engine",
            )
        )

    duct_radius_m = effective_duct_diameter_m(project) / 2.0
    inlet_exit_radius_m = _positive(
        prop_geometry.get("inlet_exit_diameter_m", effective_duct_diameter_m(project)),
        "geometry.propulsion.inlet_exit_diameter_m",
    ) / 2.0
    inlet_metadata: dict[str, Any] = {"aerospike_enabled": False}
    if nose_mode == "front_inlet":
        inlet_metadata = _append_front_inlet(
            curves,
            settings=_mapping(geometry.get("inlet"), "geometry.inlet"),
            capture_diameter_m=_positive(
                prop_geometry.get("inlet_diameter_m"),
                "geometry.propulsion.inlet_diameter_m",
            ),
            exit_diameter_m=2.0 * inlet_exit_radius_m,
            engine_face_diameter_m=2.0 * duct_radius_m,
            engine_front_x_m=engine_front_x_m,
            engine_z_m=engine_z_m,
            ring_count=ring_count,
        )

    enabled_scoops: list[str] = []
    scoop_frontal_area_m2 = 0.0
    for scoop_name, normal_sign in (("hood_scoop", 1), ("belly_scoop", -1)):
        scoop = _mapping(geometry.get(scoop_name), f"geometry.{scoop_name}")
        if bool(scoop.get("enabled")):
            enabled_scoops.append(scoop_name)
            scoop_frontal_area_m2 += _append_scoop_and_duct(
                curves,
                name=scoop_name,
                settings=scoop,
                normal_sign=normal_sign,
                body_length_m=body_length_m,
                fuselage_profiles=fuselage_profiles,
                engine_front_x_m=engine_front_x_m,
                engine_z_m=engine_z_m,
                engine_duct_diameter_m=2.0 * duct_radius_m,
                duct_section_count=int(geometry["inlet"]["section_count"]) if inlet_type != "legacy" else 5,
                ring_count=ring_count,
            )

    side_scoop = _mapping(geometry.get("side_scoop"), "geometry.side_scoop")
    side_choice = str(side_scoop.get("side", "both"))
    if side_choice not in {"left", "right", "both"}:
        raise ValueError("geometry.side_scoop.side must be left, right, or both.")
    if side_scoop.get("enabled"):
        from .scoop_geometry import append_mounted_scoop
        for side, sign in (("left", -1), ("right", 1)):
            if side_choice not in {side, "both"}:
                continue
            name = "side_scoop_"+side
            enabled_scoops.append(name)
            scoop_frontal_area_m2 += append_mounted_scoop(curves, name=name, settings=side_scoop,
                normal_sign=sign, axis="y", body_length_m=body_length_m,
                fuselage_profiles=fuselage_profiles, engine_front_x_m=engine_front_x_m,
                engine_z_m=engine_z_m, engine_y_m=sign*spacing_m/2 if engine_count(project) == 2 else 0.,
                engine_duct_diameter_m=2*duct_radius_m, ring_count=ring_count,
                duct_section_count=int(geometry["inlet"]["section_count"]))

    keepout_radius_m = _positive(prop_geometry.get("keepout_diameter_m"), "geometry.propulsion.keepout_diameter_m") / 2.0
    keepout_length_m = _positive(prop_geometry.get("keepout_length_m"), "geometry.propulsion.keepout_length_m")
    keepout_front = engine_center_x_m - keepout_length_m / 2.0
    keepout_aft = engine_center_x_m + keepout_length_m / 2.0
    keepout_rings = (
        _circular_ring(keepout_front, keepout_radius_m, engine_z_m, ring_count),
        _circular_ring(keepout_aft, keepout_radius_m, engine_z_m, ring_count),
    )
    curves.extend(
        (
            Curve3D("keepout.station.front", keepout_rings[0], "keepout", closed=True),
            Curve3D("keepout.station.aft", keepout_rings[1], "keepout", closed=True),
        )
    )
    for index in range(0, ring_count, max(1, ring_count // 4)):
        curves.append(Curve3D(f"keepout.guide.{index:02d}", (keepout_rings[0][index], keepout_rings[1][index]), "keepout"))

    count = engine_count(project)
    if count == 2:
        _expand_twin_installation(curves, spacing_m=spacing_m, engine_face_diameter_m=2.0 * duct_radius_m)

    pylon_names = ()
    if installation_mode == "external_nacelles":
        pylon_names = append_external_nacelles(
            curves, engine_rings=engine_rings, engine_front_x_m=engine_front_x_m,
            engine_length_m=engine_length_m, engine_z_m=engine_z_m,
            spacing_m=spacing_m, count=count, clearance_m=clearance_m,
            wall_thickness_m=wall_m, pylon_thickness_m=pylon_m,
            fuselage_profiles=fuselage_profiles, ring_count=ring_count,
        )

    axis_scale = max(body_length_m, 2.0 * semi_span_m) * 0.18
    curves.extend(
        (
            Curve3D("datum.x", ((0.0, 0.0, 0.0), (axis_scale, 0.0, 0.0)), "datum"),
            Curve3D("datum.y", ((0.0, 0.0, 0.0), (0.0, axis_scale, 0.0)), "datum"),
            Curve3D("datum.z", ((0.0, 0.0, 0.0), (0.0, 0.0, axis_scale)), "datum"),
        )
    )

    inlet_fidelity = inlet_report(curves, geometry, engine_count=count,
        engine_face_diameter_m=2.0 * duct_radius_m, inlet_type=inlet_type,
        fuselage_profiles=fuselage_profiles)
    packaging_checks = _packaging_checks(curves, fuselage_profiles) + tuple(inlet_fidelity["checks"])
    wing_leading_root_m = next(curve.points_m[0][1] for curve in curves if curve.name == "wing.leading_edge.right")
    break_hidden = kind == "double_delta" and planform.break_station_m <= wing_leading_root_m
    equal_sweeps = kind == "double_delta" and math.isclose(
        planform.inboard_sweep_deg, planform.outboard_sweep_deg, abs_tol=1e-9, rel_tol=0)
    if break_hidden:
        packaging_checks += ({"code": "wing_break_inside_fuselage", "status": "warning",
                              "message": f"Double-delta break is {planform.break_station_m * 1000:.1f} mm from the centerline; "
                                         f"the exposed leading edge starts at {wing_leading_root_m * 1000:.1f} mm. "
                                         "The break lies inside the fuselage and creates no exposed kink."},)
    if equal_sweeps:
        packaging_checks += ({"code": "wing_break_equal_sweeps", "status": "warning",
                              "message": "Double-delta inboard and outboard sweep angles are equal; the leading edge is straight."},)
    if float(wing_control_surface["inboard_span_fraction"]) > requested_control_inboard:
        packaging_checks += ({"code": "wing_controls_trimmed_for_expansion", "status": "warning",
                              "message": "Control inboard span moved outward to clear the expanded fuselage; requested inputs remain saved."},)
    if installation_mode == "external_nacelles":
        packaging_checks = tuple(check for check in packaging_checks
                                 if check["code"] not in {"engine_fuselage_containment", "keepout_fuselage_containment"})
        packaging_checks += ({"code": "external_nacelle_layout", "status": "pass",
                              "message": "External nacelle mode uses separate cowl shells and pylon/body overlaps."},)
    if count == 2:
        for label, diameter in (("engine", 2 * engine_radius_m), ("keepout", 2 * keepout_radius_m)):
            margin = spacing_m - diameter
            packaging_checks += ({"code": f"twin_{label}_clearance", "status": "warning" if margin < 0 else "pass",
                                  "margin_m": margin, "message": f"Twin {label} envelope separation: {margin:.4f} m."},)
        packaging_checks += ({"code": "twin_duct_flow_unverified", "status": "warning", "margin_m": 0.0,
                              "message": "Shared inlet branches are reference lofts; splitter geometry and flow balance are unverified."},)
    totals = installation_totals(project)
    mass_margin = float(aircraft["dry_mass_kg"]) - totals["engine_mass_kg"]
    if mass_margin < 0:
        packaging_checks += ({"code": "engine_mass_exceeds_aircraft_dry_mass", "status": "warning",
                              "margin_kg": mass_margin, "message": "Total engine mass exceeds aircraft dry mass; revise the mass allocation."},)
    packaging_warning_count = sum(
        check["status"] == "warning" for check in packaging_checks
    )
    model = AircraftGeometry(
        curves=tuple(curves),
        metadata={
            "project_name": str(_mapping(project.get("project"), "project").get("name", "Aircraft")),
            "coordinate_system": deepcopy(geometry["coordinate_system"]),
            "engineering": deepcopy(project.get("engineering", {})),
            "reference_quantities": {
                "area_m2": planform.total_area_m2,
                "span_m": 2.0 * semi_span_m,
                "chord_m": planform.mean_aerodynamic_chord_m,
                "basis": "generated_wing",
                "moment_reference": deepcopy(project.get("engineering", {}).get("moment_reference",
                    {"frame": "geometry_aru", "point_m": [0.0, 0.0, 0.0]})),
            },
            "body_length_m": body_length_m,
            "body_width_m": body_width_m,
            "body_height_m": body_height_m,
            "wing_span_m": 2.0 * semi_span_m,
            "wing_root_chord_m": planform.root_chord_m,
            "wing_tip_chord_m": planform.tip_chord_m,
            "wing_area_m2": planform.total_area_m2,
            "wing_area_basis": "exposed",
            "wing_exposed_area_m2": planform.total_area_m2,
            "wing_reference_area_m2": planform.total_area_m2,
            "wing_gross_area_m2": wing_solution.gross_area_m2,
            "wing_cad_sections_right_m": tuple(wing_cad_sections),
            "wing_fore_clip_x_m": fuselage_profiles[0][0],
            "wing_area_exclusions": ["filled outer fuselage (including inlet)", "ahead of nose"],
            "wing_reference_outline_right_m": wing_solution.outline_m,
            "wing_exposed_semispan_m": semi_span_m-wing_solution.root_station_m,
            "wing_break_span_basis": "exposed_leading_edge",
            "wing_mac_m": planform.mean_aerodynamic_chord_m,
            "wing_aspect_ratio": planform.aspect_ratio,
            "wing_sizing_mode": planform.sizing_mode,
            "wing_break_station_m": planform.break_station_m,
            "wing_break_hidden_by_fuselage": break_hidden,
            "wing_break_equal_sweeps": equal_sweeps,
            "wing_leading_edge_root_station_m": wing_leading_root_m,
            "wing_break_chord_m": planform.break_chord_m,
            "wing_outboard_root_chord_m": (
                _positive(double_delta.get("outboard_root_chord_m"), "geometry.wing.double_delta.outboard_root_chord_m")
                if kind == "double_delta" and double_delta.get("chord_mode") == "explicit"
                else planform.break_chord_m
            ),
            "wing_planform_kind": planform.kind,
            "wing_root_airfoil": wing_root_airfoil.name,
            "wing_tip_airfoil": wing_tip_airfoil.name,
            "wing_root_incidence_deg": wing_root_incidence_deg,
            "wing_tip_incidence_deg": wing_tip_incidence_deg,
            "wing_twist_deg": wing_tip_incidence_deg - wing_root_incidence_deg,
            "wing_root_attachment_half_width_m": wing_root_attachment_m,
            "wing_mount_z_m": _finite(wing_geometry.get("mount_z_m"), "geometry.wing.mount_z_m"),
            "wing_spanwise_section_count": _integer(
                wing_geometry.get("spanwise_section_count"),
                "geometry.wing.spanwise_section_count",
                minimum=3,
            ),
            "wing_control_surface_enabled": bool(
                wing_control_surface.get("enabled")
            ),
            "wing_control_surface_deflection_deg": _finite(
                wing_control_surface.get("deflection_deg"),
                "geometry.control_surfaces.wing.deflection_deg",
            ),
            "inlet_diameter_m": _positive(
                prop_geometry.get("inlet_diameter_m"),
                "geometry.propulsion.inlet_diameter_m",
            ),
            "inlet_exit_diameter_m": 2.0 * inlet_exit_radius_m,
            **inlet_metadata,
            "inlet_fidelity": inlet_fidelity,
            "horizontal_tail_root_attachment_half_width_m": horizontal_tail_attachment_m,
            "vertical_tail_root_attachment_heights_m": tuple(
                vertical_tail_attachment_heights_m
            ),
            "tail_controls": tail_controls,
            "vertical_tail_planform": ({key:vertical_tail[key] for key in
                ("kind","sizing_mode","root_chord_m","tip_chord_m","span_m","each_area_m2","aspect_ratio","taper_ratio","mean_aerodynamic_chord_m")}
                if vertical_tail.get("enabled") else {}),
            "tail_configuration": str(vertical_tail.get("configuration", "vertical")),
            "tail_cant_deg": float(vertical_tail.get("cant_deg", 0.0)),
            "tail_mount_z_m": float(vertical_tail.get("mount_z_m", 0.0)),
            "tail_root_x_m": body_length_m*float(vertical_tail.get("root_le_x_fraction",.69)),
            "tail_aft_alignment_x_m": body_length_m if vertical_tail.get("enabled") and vertical_tail.get("align_aft_to_tail") else None,
            "tail_lateral_m": semi_span_m * float(vertical_tail.get("lateral_fraction_of_semispan", 0.38)),
            "engine_name": str(propulsion.get("name", "Engine")),
            "engine_mode": propulsion.get("engine_mode", "catalog"),
            "engine_installation_mode": installation_mode,
            "wing_control_inboard_span_fraction": float(wing_control_surface["inboard_span_fraction"]),
            "wing_control_chord_fraction": float(wing_control_surface["chord_fraction"]),
            "wing_control_front_edge_perpendicular": bool(wing_control_surface.get("perpendicular_front_edge", False)),
            "wing_aft_alignment_x_m": body_length_m if wing_geometry.get("align_aft_to_tail", False) else None,
            "wing_control_gap_m": float(wing_control_surface["gap_m"]),
            "fuselage_maximum_width_m": 2*max(profile[1] for profile in fuselage_profiles),
            "pylon_names": pylon_names,
            "engine_count": count,
            "engine_spacing_m": spacing_m if count == 2 else 0.0,
            "engine_centers_m": tuple((engine_center_x_m, y, engine_z_m) for y in
                                      ((-spacing_m / 2, spacing_m / 2) if count == 2 else (0.0,))),
            "installation_totals": totals,
            "engine_length_m": engine_length_m,
            "engine_diameter_m": 2.0 * engine_radius_m,
            "engine_profile_station_count": len(engine_rings),
            "nose_mode": nose_mode,
            "fuselage_base_planform": base_planform(geometry["fuselage"]),
            "fuselage_planform_area_m2": fuselage_planform_area(project),
            **({"fuselage_envelope": envelope_from_project(project).spec()}
               if geometry["fuselage"].get("profile_mode") == "nose_body_tail" else {}),
            "inlet_lip_curvature": _finite(
                nose.get("inlet_lip_curvature"),
                "geometry.nose.inlet_lip_curvature",
            ),
            "enabled_scoops": tuple(enabled_scoops),
            "scoop_frontal_area_m2": scoop_frontal_area_m2,
            "packaging_checks": packaging_checks,
            "packaging_warning_count": packaging_warning_count,
        },
    )
    minimum, maximum = model.bounds_m
    if any(not math.isfinite(value) for point in (minimum, maximum) for value in point):
        raise ValueError("Generated geometry contains a non-finite coordinate.")
    if "engineering" in project and "design_configurations" in project:
        from ..aircraft.model import model_from_geometry
        shared = model_from_geometry(project, model).to_document()
        model = replace(model, metadata={**model.metadata, "aircraft_model": shared})
    return model


def validate_geometry(project: Mapping[str, Any]) -> None:
    """Raise a useful validation error if the project cannot form a wireframe."""

    build_aircraft_geometry(project)

