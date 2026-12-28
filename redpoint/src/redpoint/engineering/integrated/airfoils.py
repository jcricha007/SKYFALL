"""Portable airfoil definitions for the continuous aircraft workflow.

The integrated geometry must remain usable offline and inside packaged desktop
builds.  NACA four-digit profiles are therefore generated locally, while
imported Selig/Lednicer ``.dat`` coordinates are embedded in the workflow YAML.
All profiles are resampled to the same cosine-spaced loop before root-to-tip
interpolation so the preview and CAD exporters consume identical sections.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode

from ..airfoil_loft import parse_airfoil_dat


Point2D = tuple[float, float]

BUILTIN_NACA_CODES: tuple[str, ...] = (
    "0006",
    "0008",
    "0010",
    "0012",
    "0015",
    "2412",
    "4412",
)

FLEXFOIL_URL = "https://foil.flexcompute.com/flexfoil/properties"
_NACA_REFERENCE = re.compile(r"^(?:NACA\s*)?(\d{4})$", re.IGNORECASE)


@dataclass(frozen=True)
class AirfoilProfile:
    """One normalized airfoil loop, trailing edge to leading edge and back."""

    name: str
    points: tuple[Point2D, ...]
    source: str

    @property
    def maximum_thickness_fraction(self) -> float:
        upper, lower = _surface_samples(self.points, 161)
        return max(top[1] - bottom[1] for top, bottom in zip(upper, lower))

    @property
    def maximum_camber_fraction(self) -> float:
        upper, lower = _surface_samples(self.points, 161)
        return max(abs(0.5 * (top[1] + bottom[1])) for top, bottom in zip(upper, lower))


def normalize_naca_code(value: Any) -> str:
    """Return a validated four-digit NACA code."""

    text = str(value).strip()
    match = _NACA_REFERENCE.fullmatch(text)
    if match is None:
        raise ValueError("NACA profile must be four digits, for example 0008 or 2412.")
    code = match.group(1)
    camber = int(code[0]) / 100.0
    camber_location = int(code[1]) / 10.0
    thickness = int(code[2:]) / 100.0
    if camber > 0.0 and not 0.0 < camber_location < 1.0:
        raise ValueError("A cambered NACA profile must have a non-zero camber location digit.")
    if thickness <= 0.0:
        raise ValueError("NACA profile thickness must be greater than zero.")
    return code


def naca_reference(code: Any) -> str:
    """Return the canonical project reference for one NACA profile."""

    return f"NACA {normalize_naca_code(code)}"


def naca_code_from_reference(value: Any) -> str | None:
    """Return a code when ``value`` names a NACA profile, otherwise ``None``."""

    match = _NACA_REFERENCE.fullmatch(str(value).strip())
    if match is None:
        return None
    return normalize_naca_code(match.group(1))


def generate_naca_four_digit(code: Any, point_count: int = 81) -> AirfoilProfile:
    """Generate a closed-cusp NACA four-digit profile with cosine spacing."""

    normalized_code = normalize_naca_code(code)
    maximum_camber = int(normalized_code[0]) / 100.0
    camber_location = int(normalized_code[1]) / 10.0
    thickness_ratio = int(normalized_code[2:]) / 100.0
    points_per_side = max(8, (int(point_count) + 2) // 2)
    x_values = tuple(
        0.5 * (1.0 - math.cos(math.pi * index / (points_per_side - 1)))
        for index in range(points_per_side)
    )

    upper: list[Point2D] = []
    lower: list[Point2D] = []
    for x_fraction in x_values:
        thickness = 5.0 * thickness_ratio * (
            0.2969 * math.sqrt(x_fraction)
            - 0.1260 * x_fraction
            - 0.3516 * x_fraction**2
            + 0.2843 * x_fraction**3
            - 0.1036 * x_fraction**4
        )
        if maximum_camber == 0.0:
            camber = 0.0
            slope = 0.0
        elif x_fraction < camber_location:
            camber = maximum_camber / camber_location**2 * (
                2.0 * camber_location * x_fraction - x_fraction**2
            )
            slope = 2.0 * maximum_camber / camber_location**2 * (
                camber_location - x_fraction
            )
        else:
            denominator = (1.0 - camber_location) ** 2
            camber = maximum_camber / denominator * (
                1.0
                - 2.0 * camber_location
                + 2.0 * camber_location * x_fraction
                - x_fraction**2
            )
            slope = 2.0 * maximum_camber / denominator * (
                camber_location - x_fraction
            )
        angle = math.atan(slope)
        upper.append(
            (
                x_fraction - thickness * math.sin(angle),
                camber + thickness * math.cos(angle),
            )
        )
        lower.append(
            (
                x_fraction + thickness * math.sin(angle),
                camber - thickness * math.cos(angle),
            )
        )

    loop = tuple(reversed(upper)) + tuple(lower[1:-1])
    return AirfoilProfile(f"NACA {normalized_code}", _normalize_chord(loop), "naca4")


def catalog_entry_from_dat(text: str, *, fallback_name: str = "Imported airfoil") -> tuple[str, dict[str, Any]]:
    """Parse a ``.dat`` payload and return a YAML-safe catalog entry."""

    airfoil = parse_airfoil_dat(text)
    name = airfoil.name.strip() or fallback_name.strip() or "Imported airfoil"
    return name, {
        "source": "dat",
        "name": name,
        "source_format": airfoil.source_format,
        "coordinates": [[float(x_value), float(y_value)] for x_value, y_value in airfoil.points],
    }


def available_airfoil_names(project: Mapping[str, Any]) -> tuple[str, ...]:
    """Return built-in NACA names followed by embedded project catalog names."""

    names = [f"NACA {code}" for code in BUILTIN_NACA_CODES]
    geometry = project.get("geometry", {})
    if isinstance(geometry, Mapping):
        catalog = geometry.get("airfoil_catalog", {})
        if isinstance(catalog, Mapping):
            names.extend(str(name) for name in catalog if str(name) not in names)
    return tuple(names)


def resolve_airfoil(
    project: Mapping[str, Any],
    reference: Any,
    *,
    point_count: int,
    legacy_thickness_ratio: float | None = None,
) -> AirfoilProfile:
    """Resolve a NACA reference or an embedded catalog entry."""

    name = str(reference or "").strip()
    code = naca_code_from_reference(name)
    if code is not None:
        return generate_naca_four_digit(code, point_count)
    geometry = project.get("geometry", {})
    catalog = geometry.get("airfoil_catalog", {}) if isinstance(geometry, Mapping) else {}
    if name and isinstance(catalog, Mapping) and name in catalog:
        entry = catalog[name]
        if not isinstance(entry, Mapping):
            raise ValueError(f"Airfoil catalog entry {name!r} must be a mapping.")
        source = str(entry.get("source", "dat")).lower()
        if source == "naca4":
            return generate_naca_four_digit(entry.get("code", name), point_count)
        if source != "dat":
            raise ValueError(f"Airfoil catalog entry {name!r} has unsupported source {source!r}.")
        coordinates = entry.get("coordinates")
        if not isinstance(coordinates, Sequence) or isinstance(coordinates, (str, bytes)):
            raise ValueError(f"Airfoil catalog entry {name!r} has no coordinate list.")
        points: list[Point2D] = []
        for index, point in enumerate(coordinates):
            if not isinstance(point, Sequence) or isinstance(point, (str, bytes)) or len(point) != 2:
                raise ValueError(f"Airfoil {name!r} coordinate {index} must contain x and y.")
            x_value, y_value = float(point[0]), float(point[1])
            if not math.isfinite(x_value) or not math.isfinite(y_value):
                raise ValueError(f"Airfoil {name!r} coordinates must be finite.")
            points.append((x_value, y_value))
        if len(points) < 10:
            raise ValueError(f"Airfoil {name!r} must contain at least ten coordinates.")
        normalized = _normalize_chord(tuple(points))
        return AirfoilProfile(str(entry.get("name", name)), resample_airfoil(normalized, point_count), "dat")
    if legacy_thickness_ratio is not None:
        thickness_code = int(round(float(legacy_thickness_ratio) * 100.0))
        thickness_code = max(1, min(99, thickness_code))
        return generate_naca_four_digit(f"00{thickness_code:02d}", point_count)
    raise ValueError(f"Unknown airfoil reference {name!r}. Choose a NACA code or import a .dat file.")


def resample_airfoil(points: Sequence[Point2D], point_count: int) -> tuple[Point2D, ...]:
    """Resample an arbitrary loop onto a consistent cosine-spaced loop."""

    upper, lower = _surface_samples(points, max(8, (int(point_count) + 2) // 2))
    return tuple(reversed(upper)) + tuple(lower[1:-1])


def blend_airfoils(
    root: AirfoilProfile,
    tip: AirfoilProfile,
    fraction: float,
    *,
    point_count: int,
) -> tuple[Point2D, ...]:
    """Interpolate compatible root and tip loops at one span fraction."""

    blend = min(1.0, max(0.0, float(fraction)))
    root_points = resample_airfoil(root.points, point_count)
    tip_points = resample_airfoil(tip.points, point_count)
    return tuple(
        (
            root_point[0] + blend * (tip_point[0] - root_point[0]),
            root_point[1] + blend * (tip_point[1] - root_point[1]),
        )
        for root_point, tip_point in zip(root_points, tip_points)
    )


def flexfoil_url(reference: Any) -> str:
    """Return the stable FlexFoil NACA page, or its general airfoil page."""

    parameters = {"mode": "parameters", "solver": "viscous"}
    code = naca_code_from_reference(reference)
    if code is not None:
        parameters["naca"] = code
    return f"{FLEXFOIL_URL}?{urlencode(parameters)}"


def _normalize_chord(points: Sequence[Point2D]) -> tuple[Point2D, ...]:
    if len(points) < 3:
        raise ValueError("An airfoil requires at least three points.")
    minimum_x = min(point[0] for point in points)
    maximum_x = max(point[0] for point in points)
    chord = maximum_x - minimum_x
    if chord <= 0.0:
        raise ValueError("Airfoil coordinates must span a non-zero chord.")
    return tuple(((x_value - minimum_x) / chord, y_value / chord) for x_value, y_value in points)


def _surface_samples(points: Sequence[Point2D], points_per_side: int) -> tuple[tuple[Point2D, ...], tuple[Point2D, ...]]:
    """Return upper and lower surfaces, each ordered leading edge to trailing edge."""

    loop = tuple((float(x_value), float(y_value)) for x_value, y_value in points)
    leading_index = min(range(len(loop)), key=lambda index: loop[index][0])
    first = loop[: leading_index + 1]
    second = loop[leading_index:]
    first_mean = sum(point[1] for point in first) / len(first)
    second_mean = sum(point[1] for point in second) / len(second)
    upper_raw, lower_raw = (first, second) if first_mean >= second_mean else (second, first)
    upper = _interpolate_surface(upper_raw, points_per_side)
    lower = _interpolate_surface(lower_raw, points_per_side)
    return upper, lower


def _interpolate_surface(points: Sequence[Point2D], count: int) -> tuple[Point2D, ...]:
    ordered = sorted(points, key=lambda point: point[0])
    unique: list[Point2D] = []
    for point in ordered:
        if unique and math.isclose(point[0], unique[-1][0], abs_tol=1e-12):
            unique[-1] = (point[0], 0.5 * (unique[-1][1] + point[1]))
        else:
            unique.append(point)
    if len(unique) < 2:
        raise ValueError("Each airfoil surface must contain at least two distinct x positions.")
    targets = tuple(0.5 * (1.0 - math.cos(math.pi * index / (count - 1))) for index in range(count))
    samples: list[Point2D] = []
    segment = 0
    for target in targets:
        while segment + 1 < len(unique) - 1 and unique[segment + 1][0] < target:
            segment += 1
        left = unique[segment]
        right = unique[min(segment + 1, len(unique) - 1)]
        if math.isclose(right[0], left[0], abs_tol=1e-15):
            y_value = left[1]
        else:
            ratio = (target - left[0]) / (right[0] - left[0])
            y_value = left[1] + ratio * (right[1] - left[1])
        samples.append((target, y_value))
    return tuple(samples)

