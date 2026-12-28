"""Geometry-based transonic and supersonic area-rule screening.

The analysis deliberately reports an area-distribution quality metric rather
than claiming CFD fidelity.  Normal cuts support Whitcomb-style transonic
screening; oblique cuts at the Mach angle provide a generalized supersonic
area-rule view over multiple azimuths.
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import numpy as np

from .geometry import AircraftGeometry, Curve3D, Point3D


EXTERNAL_CATEGORIES = frozenset(
    {"fuselage", "wing", "horizontal_tail", "vertical_tail", "scoop", "diverter", "nacelle", "pylon"}
)


@dataclass(frozen=True)
class AreaDistribution:
    """Cross-sectional area history for one family of parallel cut planes."""

    label: str
    plane_normal: Point3D
    azimuth_deg: float | None
    position_m: tuple[float, ...]
    normalized_position: tuple[float, ...]
    total_area_m2: tuple[float, ...]
    target_area_m2: tuple[float, ...]
    component_area_m2: Mapping[str, tuple[float, ...]]
    equivalent_volume_m3: float
    normalized_rms_error: float
    quality_score: float


@dataclass(frozen=True)
class AreaRuleAnalysis:
    """Complete normal- and Mach-plane area-rule screening result."""

    mach: float
    mach_angle_deg: float | None
    normal_distribution: AreaDistribution
    mach_distributions: tuple[AreaDistribution, ...]
    governing_distribution: AreaDistribution
    quality_score: float


@dataclass(frozen=True)
class _MeshGroup:
    name: str
    category: str
    triangles: tuple[tuple[Point3D, Point3D, Point3D], ...]


def _surface_group(curve: Curve3D) -> str | None:
    if not curve.closed or len(curve.points_m) < 3:
        return None
    if ".section." in curve.name:
        prefix, suffix = curve.name.split(".section.", 1)
        if suffix.endswith(".left"):
            return f"{prefix}.left"
        if suffix.endswith(".right"):
            return f"{prefix}.right"
        return prefix
    if ".station." in curve.name:
        return curve.name.split(".station.", 1)[0]
    return None


def _sample_loop(points: Sequence[Point3D], count: int) -> tuple[Point3D, ...]:
    if len(points) == count:
        return tuple(points)
    return tuple(
        points[round(index * len(points) / count) % len(points)]
        for index in range(count)
    )


def _centroid(points: Sequence[Point3D]) -> Point3D:
    count = float(len(points))
    return tuple(sum(point[index] for point in points) / count for index in range(3))  # type: ignore[return-value]


def _mesh_groups(model: AircraftGeometry) -> tuple[_MeshGroup, ...]:
    sections: dict[str, list[Curve3D]] = {}
    for curve in model.curves:
        if curve.category not in EXTERNAL_CATEGORIES:
            continue
        group = _surface_group(curve)
        if group is not None:
            sections.setdefault(group, []).append(curve)

    meshes: list[_MeshGroup] = []
    for name, loops in sections.items():
        if len(loops) < 2:
            continue
        triangles: list[tuple[Point3D, Point3D, Point3D]] = []
        for first, second in zip(loops, loops[1:]):
            count = min(len(first.points_m), len(second.points_m))
            first_loop = _sample_loop(first.points_m, count)
            second_loop = _sample_loop(second.points_m, count)
            for index in range(count):
                following = (index + 1) % count
                triangles.append(
                    (
                        first_loop[index],
                        first_loop[following],
                        second_loop[following],
                    )
                )
                triangles.append(
                    (
                        first_loop[index],
                        second_loop[following],
                        second_loop[index],
                    )
                )
        for loop, reverse in ((loops[0].points_m, True), (loops[-1].points_m, False)):
            center = _centroid(loop)
            ordered = tuple(reversed(loop)) if reverse else tuple(loop)
            for index in range(len(ordered)):
                triangles.append(
                    (center, ordered[index], ordered[(index + 1) % len(ordered)])
                )
        meshes.append(_MeshGroup(name, loops[0].category, tuple(triangles)))
    if not meshes:
        raise ValueError("Area-rule analysis found no closed external geometry.")
    return tuple(meshes)


def _unit(vector: Sequence[float]) -> np.ndarray:
    value = np.asarray(vector, dtype=float)
    magnitude = float(np.linalg.norm(value))
    if magnitude <= 0.0 or not math.isfinite(magnitude):
        raise ValueError("Cut-plane normal must have finite nonzero length.")
    return value / magnitude


def _plane_basis(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    reference = (
        np.asarray((0.0, 1.0, 0.0))
        if abs(float(normal[0])) > 0.85
        else np.asarray((1.0, 0.0, 0.0))
    )
    first = _unit(np.cross(normal, reference))
    second = _unit(np.cross(normal, first))
    return first, second


def _triangle_plane_points(
    triangle: Sequence[Point3D],
    normal: np.ndarray,
    offset: float,
    tolerance: float,
) -> tuple[np.ndarray, ...]:
    vertices = tuple(np.asarray(point, dtype=float) for point in triangle)
    distances = tuple(float(np.dot(normal, point) - offset) for point in vertices)
    if all(distance > tolerance for distance in distances) or all(
        distance < -tolerance for distance in distances
    ):
        return ()
    points: list[np.ndarray] = []

    def append_unique(point: np.ndarray) -> None:
        if not any(float(np.linalg.norm(point - existing)) <= tolerance for existing in points):
            points.append(point)

    for point, distance in zip(vertices, distances):
        if abs(distance) <= tolerance:
            append_unique(point)
    for index in range(3):
        following = (index + 1) % 3
        first_distance = distances[index]
        second_distance = distances[following]
        if first_distance * second_distance < -(tolerance**2):
            blend = first_distance / (first_distance - second_distance)
            append_unique(vertices[index] + blend * (vertices[following] - vertices[index]))
    return tuple(points)


def _convex_hull(points: Iterable[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    unique = sorted(set(points))
    if len(unique) <= 2:
        return tuple(unique)

    def cross(
        origin: tuple[float, float],
        first: tuple[float, float],
        second: tuple[float, float],
    ) -> float:
        return (first[0] - origin[0]) * (second[1] - origin[1]) - (
            first[1] - origin[1]
        ) * (second[0] - origin[0])

    lower: list[tuple[float, float]] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0.0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0.0:
            upper.pop()
        upper.append(point)
    return tuple(lower[:-1] + upper[:-1])


def _polygon_area(points: Sequence[tuple[float, float]]) -> float:
    if len(points) < 3:
        return 0.0
    return 0.5 * abs(
        sum(
            points[index][0] * points[(index + 1) % len(points)][1]
            - points[(index + 1) % len(points)][0] * points[index][1]
            for index in range(len(points))
        )
    )


def _group_cut_area(
    group: _MeshGroup,
    normal: np.ndarray,
    offset: float,
    basis: tuple[np.ndarray, np.ndarray],
    tolerance: float,
) -> float:
    projected: list[tuple[float, float]] = []
    first, second = basis
    quantization = max(tolerance, 1e-10)
    for triangle in group.triangles:
        for point in _triangle_plane_points(triangle, normal, offset, tolerance):
            projected.append(
                (
                    round(float(np.dot(point, first)) / quantization) * quantization,
                    round(float(np.dot(point, second)) / quantization) * quantization,
                )
            )
    return _polygon_area(_convex_hull(projected))


def _trapezoidal_integral(
    values: Sequence[float],
    positions: Sequence[float],
) -> float:
    """Integrate samples across NumPy 1.26 and 2.x releases."""

    trapezoid = getattr(np, "trapezoid", None)
    if trapezoid is not None:
        return float(trapezoid(values, positions))
    return float(np.trapz(values, positions))


def sears_haack_area_distribution(
    normalized_position: Sequence[float],
    *,
    volume_m3: float,
    length_m: float,
) -> tuple[float, ...]:
    """Return the minimum-wave-drag body area curve for equal length and volume."""

    if length_m <= 0.0:
        raise ValueError("Reference length must be greater than zero.")
    if volume_m3 < 0.0:
        raise ValueError("Reference volume cannot be negative.")
    maximum_area_m2 = 16.0 * volume_m3 / (3.0 * math.pi * length_m)
    return tuple(
        maximum_area_m2 * max(0.0, 4.0 * value * (1.0 - value)) ** 1.5
        for value in normalized_position
    )


def _distribution(
    meshes: Sequence[_MeshGroup],
    normal: Sequence[float],
    *,
    label: str,
    azimuth_deg: float | None,
    station_count: int,
) -> AreaDistribution:
    if station_count < 21:
        raise ValueError("Area-rule station count must be at least 21.")
    unit_normal = _unit(normal)
    vertices = [
        np.asarray(point, dtype=float)
        for group in meshes
        for triangle in group.triangles
        for point in triangle
    ]
    projections = [float(np.dot(unit_normal, point)) for point in vertices]
    lower = min(projections)
    upper = max(projections)
    length_m = upper - lower
    if length_m <= 0.0:
        raise ValueError("External geometry has no extent along the cut-plane normal.")
    offsets = np.linspace(lower, upper, station_count)
    basis = _plane_basis(unit_normal)
    tolerance = max(1e-9, length_m * 1e-8)
    category_values = {
        category: np.zeros(station_count, dtype=float)
        for category in sorted(EXTERNAL_CATEGORIES)
    }
    for station_index, offset in enumerate(offsets):
        for group in meshes:
            category_values[group.category][station_index] += _group_cut_area(
                group,
                unit_normal,
                float(offset),
                basis,
                tolerance,
            )
    total = sum(category_values.values(), np.zeros(station_count, dtype=float))
    position = offsets - lower
    normalized = position / length_m
    volume_m3 = _trapezoidal_integral(total, position)
    target = np.asarray(
        sears_haack_area_distribution(
            normalized,
            volume_m3=volume_m3,
            length_m=length_m,
        ),
        dtype=float,
    )
    scale = max(float(np.max(total)), float(np.max(target)), 1e-12)
    normalized_rms_error = float(np.sqrt(np.mean((total - target) ** 2)) / scale)
    score = 100.0 * max(0.0, 1.0 - normalized_rms_error)
    return AreaDistribution(
        label=label,
        plane_normal=tuple(float(value) for value in unit_normal),  # type: ignore[arg-type]
        azimuth_deg=azimuth_deg,
        position_m=tuple(float(value) for value in position),
        normalized_position=tuple(float(value) for value in normalized),
        total_area_m2=tuple(float(value) for value in total),
        target_area_m2=tuple(float(value) for value in target),
        component_area_m2={
            category: tuple(float(value) for value in values)
            for category, values in category_values.items()
            if float(np.max(values)) > 1e-12
        },
        equivalent_volume_m3=volume_m3,
        normalized_rms_error=normalized_rms_error,
        quality_score=score,
    )


def mach_plane_normal(mach: float, azimuth_deg: float) -> Point3D:
    """Return a unit normal for a plane inclined at the Mach angle to the flow."""

    if not math.isfinite(mach) or mach <= 1.0:
        raise ValueError("Supersonic Mach-plane analysis requires Mach greater than one.")
    mach_angle = math.asin(1.0 / mach)
    azimuth = math.radians(azimuth_deg)
    return (
        math.sin(mach_angle),
        math.cos(mach_angle) * math.cos(azimuth),
        math.cos(mach_angle) * math.sin(azimuth),
    )


def analyze_area_rule(
    model: AircraftGeometry,
    *,
    mach: float,
    station_count: int = 81,
    azimuth_count: int = 8,
) -> AreaRuleAnalysis:
    """Analyze normal cuts and, when supersonic, azimuthal Mach-plane cuts."""

    if not math.isfinite(mach) or mach <= 0.0:
        raise ValueError("Area-rule Mach number must be finite and greater than zero.")
    meshes = _mesh_groups(model)
    normal = _distribution(
        meshes,
        (1.0, 0.0, 0.0),
        label="Normal sections",
        azimuth_deg=None,
        station_count=station_count,
    )
    mach_distributions: list[AreaDistribution] = []
    mach_angle_deg: float | None = None
    if mach > 1.0:
        if azimuth_count < 2:
            raise ValueError("Supersonic area-rule analysis needs at least two azimuths.")
        mach_angle_deg = math.degrees(math.asin(1.0 / mach))
        for azimuth_deg in np.linspace(0.0, 360.0, azimuth_count, endpoint=False):
            mach_distributions.append(
                _distribution(
                    meshes,
                    mach_plane_normal(mach, float(azimuth_deg)),
                    label=f"Mach plane {azimuth_deg:.1f} deg",
                    azimuth_deg=float(azimuth_deg),
                    station_count=station_count,
                )
            )
    governing = (
        min(mach_distributions, key=lambda item: item.quality_score)
        if mach_distributions
        else normal
    )
    return AreaRuleAnalysis(
        mach=mach,
        mach_angle_deg=mach_angle_deg,
        normal_distribution=normal,
        mach_distributions=tuple(mach_distributions),
        governing_distribution=governing,
        quality_score=governing.quality_score,
    )


def write_area_rule_json(analysis: AreaRuleAnalysis, path: str | Path) -> Path:
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(asdict(analysis), indent=2) + "\n", encoding="utf-8")
    return destination


def write_area_rule_csv(analysis: AreaRuleAnalysis, path: str | Path) -> Path:
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    distributions = (analysis.normal_distribution,) + analysis.mach_distributions
    categories = sorted(
        {
            category
            for distribution in distributions
            for category in distribution.component_area_m2
        }
    )
    with destination.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            (
                "distribution",
                "azimuth_deg",
                "normalized_position",
                "position_m",
                "total_area_m2",
                "target_area_m2",
                *categories,
            )
        )
        for distribution in distributions:
            for index, normalized in enumerate(distribution.normalized_position):
                writer.writerow(
                    (
                        distribution.label,
                        "" if distribution.azimuth_deg is None else distribution.azimuth_deg,
                        normalized,
                        distribution.position_m[index],
                        distribution.total_area_m2[index],
                        distribution.target_area_m2[index],
                        *(
                            distribution.component_area_m2.get(
                                category,
                                (0.0,) * len(distribution.position_m),
                            )[index]
                            for category in categories
                        ),
                    )
                )
    return destination

