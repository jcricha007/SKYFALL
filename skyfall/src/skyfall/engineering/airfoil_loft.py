"""Airfoil loft sections for the Project PRISM wing sizing tool.

The planform model in :mod:`prism.wing_sizing` fixes the wing in plan view: it
gives the leading- and trailing-edge polylines of one half panel. A CAD loft
needs the other plane too — the airfoil — repeated at a set of spanwise stations
and scaled to the local chord.

This module does that scaling. It parses a raw NACA/UIUC ``.dat`` coordinate
listing (Selig or Lednicer ordering), picks the cut stations across the panel,
interpolates the local leading-edge position and chord from the planform, and
emits one three-column ``X Y Z`` point file per station — the format SolidWorks
``Insert > Curve > Curve Through XYZ Points`` reads. The curves land already
positioned in wing coordinates, so lofting them reproduces the designed sweep
and taper without moving a single sketch.

Coordinate convention, matching the planform:

* ``X`` — chordwise, aft positive, measured from the root leading edge.
* ``Y`` — spanwise, outboard positive, zero at the root (the leftmost bound).
* ``Z`` — thickness, up positive.

Sections are untwisted and undihedralled: every profile lies in a constant-``Y``
plane with its chord line on ``Z = 0``, and the airfoil is scaled affinely, so
thickness scales with the local chord.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import Any, Sequence


# Export unit name to metres-per-unit. The writer is parameterised so a unit
# selector is a one-line change; the UI ships millimetres, which is what most
# SolidWorks part templates and the curve importer expect.
UNITS: dict[str, float] = {
    "mm": 1000.0,
    "m": 1.0,
    "in": 39.37007874015748,
}
DEFAULT_UNITS = "mm"

# Every segment is cut at both of its ends, so two sections is the floor.
MINIMUM_SECTIONS = 2
MAXIMUM_SECTIONS = 40

# The two rails a loft can be guided along: one threading the forward-most point
# of every section, one the aft-most. Two sections is already enough for both,
# which is the same floor the profiles have.
GUIDE_CURVE_EDGES: tuple[str, ...] = ("LE", "TE")

# A rail is imported as one spline, and a spline cannot hold a corner — the same
# reason a closed profile bellies out over a blunt trailing edge. A double
# delta's planform breaks at the leading-edge kink, so a rail run root to tip
# would be smoothed straight through it and the sweep change would be lost. The
# rails are therefore cut at the break into these two pieces, which share the
# break station so they meet on it exactly, and the wing is lofted as two
# features — inner profiles on the inner pair, outer on the outer pair. A
# planform with no break stays one undivided rail per edge.
GUIDE_CURVE_SEGMENTS: tuple[str, ...] = ("inner", "outer")

# A pointed tip has zero chord, which is a degenerate profile no loft can use.
# The outermost cut is pulled inboard until its chord is at least this fraction
# of the root chord; the file is still named for the station it ends up at, and
# the last stretch out to the point is lofted to a vertex in CAD.
TIP_MINIMUM_CHORD_FRACTION = 0.02
MINIMUM_SECTION_CHORD_M = 1e-6

# Stations closer together than this collapse to one section (the break station
# is shared by the two double-delta segments).
STATION_TOLERANCE_M = 1e-9

# Points repeated within this fraction of the chord are dropped: the curve
# importer rejects a curve with coincident interior points.
POINT_TOLERANCE = 1e-9

# How the trailing edge is carried into CAD.
#
# Real airfoil data does not close: the NACA polynomials leave about 0.25% chord
# of thickness at x = 1, and supercritical sections are blunter still by design.
# That is correct geometry, but it puts two right-angle corners in the profile,
# and a point file imported as one spline cannot hold a corner — a closed
# profile is smoothed straight through them and bellies out past the trailing
# edge. The three treatments are the standard ways out:
#
# ``open``      the coordinates as supplied, so the spline terminates at both
#               corners and they stay exact. The section is closed in CAD with a
#               straight line across the trailing edge. Highest fidelity.
# ``closed``    the first point repeated at the end, giving one closed curve that
#               needs no CAD work — at the cost of the corners being rounded off
#               by the spline fit.
# ``rounded``   the flat face replaced by a semicircular cap of the same
#               thickness. Also closed and also needs no CAD work, but there is
#               no corner left anywhere on the profile, so the spline has
#               nothing to round off and nothing to bulge over.
# ``sharpened`` the gap ramped shut so the surfaces meet at a point, the way
#               XFOIL's TGAP does it. Leaves a closed profile with a single cusp
#               instead of a flat face, so there is nothing to bulge over.
TRAILING_EDGE_MODES: tuple[str, ...] = ("open", "closed", "rounded", "sharpened")
DEFAULT_TRAILING_EDGE_MODE = "open"

# Arc segments in a ``rounded`` cap. The cap is a half circle, so this many
# segments leave a chordal error of r(1 - cos(90°/n)) — under 2% of the radius
# at eight, which on a trailing edge that is itself a fraction of a percent of
# chord is far below anything a CAD kernel or a mill will notice.
TRAILING_EDGE_CAP_SEGMENTS = 8

# Trailing-edge thickness is a fraction of chord, so it shrinks with the chord:
# a 0.41% trailing edge is 1.9 mm at a 460 mm root and 7 um at a 1.7 mm tip.
# Sharpening removes that thickness outright. Either way the aft of a small
# section can fall below what a CAD kernel will model — SolidWorks answers a
# sub-micron sliver with "Loft would intersect itself" — so sections thinner
# than this at the trailing edge are flagged, and a minimum thickness in
# millimetres can be held instead.
CAD_MINIMUM_FEATURE_M = 5e-5


@dataclass(frozen=True)
class Airfoil:
    """A normalised airfoil section, chord running from x = 0 to x = 1."""

    name: str
    points: tuple[tuple[float, float], ...]
    source_format: str          # "selig" or "lednicer"
    renormalised: bool          # the source was not already unit chord

    @property
    def max_thickness_fraction(self) -> float:
        """Maximum thickness as a fraction of chord (t/c)."""

        return max_thickness_fraction(self.points)

    @property
    def has_blunt_trailing_edge(self) -> bool:
        """True when the first and last points do not already coincide."""

        (first_x, first_y), (last_x, last_y) = self.points[0], self.points[-1]
        return math.hypot(last_x - first_x, last_y - first_y) > POINT_TOLERANCE


@dataclass(frozen=True)
class SectionGeometry:
    """Where one spanwise cut sits and how long its chord is."""

    station_m: float
    leading_edge_m: float
    chord_m: float


@dataclass(frozen=True)
class LoftSection:
    """One airfoil profile, scaled and placed in wing coordinates (metres)."""

    station_m: float
    leading_edge_m: float
    chord_m: float
    points_m: tuple[tuple[float, float, float], ...]
    trailing_edge_m: float = 0.0

    @property
    def below_cad_tolerance(self) -> bool:
        """True when the trailing edge is too thin for a CAD kernel to model."""

        return 0.0 < self.trailing_edge_m < CAD_MINIMUM_FEATURE_M


# -- airfoil parsing ---------------------------------------------------------


def _not_negative(name: str, value: Any) -> float:
    """Validate a length or gap. Local so this module stays free of the solver."""

    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number.")
    if number < 0.0:
        raise ValueError(f"{name} cannot be negative.")
    return number


def _parse_pair(line: str) -> tuple[float, float] | None:
    """Return the two numbers on a line, or None if it is not a pair."""

    fields = line.replace(",", " ").split()
    if len(fields) != 2:
        return None
    try:
        return float(fields[0]), float(fields[1])
    except ValueError:
        return None


def _looks_like_counts(pair: tuple[float, float]) -> bool:
    """True when a line could be a Lednicer surface-point count, e.g. "61. 61.".

    Both fields have to be whole numbers of at least three points. A coordinate
    pair from an unnormalised paste can look like this by accident, so the caller
    confirms the guess against the coordinates that follow before acting on it.
    """

    return all(
        abs(value) >= 3.0 and abs(value - round(value)) < 1e-9 for value in pair
    )


def parse_airfoil_dat(text: str) -> Airfoil:
    """Parse a pasted NACA/UIUC ``.dat`` listing into a normalised airfoil.

    Both common orderings are accepted. **Selig** files are one continuous loop
    around the section, usually trailing edge → leading edge → trailing edge.
    **Lednicer** files carry a surface-point count line, then the upper and lower
    surfaces as two blocks each running leading edge → trailing edge; those are
    stitched back into a single loop.

    The coordinates are renormalised to unit chord if the source was not already
    (an already-scaled paste still works), and the ``x`` column is taken as
    chordwise, the ``y`` column as thickness.
    """

    raw_lines = text.splitlines()
    name = ""
    blocks: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] = []
    counts: tuple[float, float] | None = None

    for line in raw_lines:
        stripped = line.strip()
        if not stripped:
            if current:
                blocks.append(current)
                current = []
            continue
        pair = _parse_pair(stripped)
        if pair is None:
            # A non-numeric line before any data is the airfoil name; one after
            # data has started is junk and ends the current block.
            if not blocks and not current and not name:
                name = stripped
            elif current:
                blocks.append(current)
                current = []
            continue
        if counts is None and not blocks and not current and _looks_like_counts(pair):
            # Possibly the Lednicer surface-point counts, e.g. "  61.  61." —
            # held aside until the coordinates that follow confirm it.
            counts = pair
            continue
        current.append(pair)
    if current:
        blocks.append(current)

    if counts is not None and len(blocks) >= 2:
        source_format = "lednicer"
        points = _stitch_lednicer(blocks[0], blocks[1])
    elif (
        counts is not None
        and len(blocks) == 1
        and int(counts[0]) + int(counts[1]) == len(blocks[0])
    ):
        # A counts line with no blank line separating the two surfaces.
        source_format = "lednicer"
        points = _stitch_lednicer(blocks[0][: int(counts[0])], blocks[0][int(counts[0]) :])
    else:
        source_format = "selig"
        # The candidate counts line was an ordinary coordinate pair after all.
        leading = [counts] if counts is not None else []
        points = leading + [point for block in blocks for point in block]

    if not points:
        raise ValueError(
            "No airfoil coordinates found. Paste the coordinate block from the "
            "airfoil .dat file, one 'x y' pair per line."
        )

    points = _drop_repeated(points)
    if len(points) < 10:
        raise ValueError(
            f"Only {len(points)} coordinate pairs were found; that is too few to "
            "describe an airfoil. Check that the whole block was pasted."
        )

    xs = [x for x, _ in points]
    lower_x, upper_x = min(xs), max(xs)
    chord = upper_x - lower_x
    if chord <= 0.0:
        raise ValueError("The pasted coordinates have no chordwise extent.")
    renormalised = abs(lower_x) > 1e-6 or abs(chord - 1.0) > 1e-6
    if renormalised:
        points = [((x - lower_x) / chord, y / chord) for x, y in points]

    return Airfoil(
        name=name or "airfoil",
        points=tuple(points),
        source_format=source_format,
        renormalised=renormalised,
    )


def _stitch_lednicer(
    upper: Sequence[tuple[float, float]], lower: Sequence[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Join two leading-edge-first surfaces into one continuous loop."""

    if len(upper) < 3 or len(lower) < 3:
        raise ValueError(
            "A Lednicer-format airfoil needs two surface blocks; only one was "
            "found. Paste the whole file, including the blank line between the "
            "upper and lower surfaces."
        )
    # Upper reversed runs trailing edge → leading edge; the lower surface then
    # carries on leading edge → trailing edge, giving Selig ordering.
    return list(reversed(list(upper))) + list(lower)


def _drop_repeated(points: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """Drop consecutive duplicate points, keeping a closing repeat intact."""

    cleaned: list[tuple[float, float]] = []
    for point in points:
        if cleaned and math.hypot(point[0] - cleaned[-1][0], point[1] - cleaned[-1][1]) <= POINT_TOLERANCE:
            continue
        cleaned.append((float(point[0]), float(point[1])))
    return cleaned


def _interpolate(chain: Sequence[tuple[float, float]], x: float) -> float:
    """Piecewise-linear value of an x-ascending polyline, clamped at the ends."""

    if x <= chain[0][0]:
        return chain[0][1]
    if x >= chain[-1][0]:
        return chain[-1][1]
    for (x0, y0), (x1, y1) in zip(chain, chain[1:]):
        if x0 <= x <= x1:
            if x1 - x0 <= 0.0:
                return y1
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return chain[-1][1]


def trailing_edge_gap(points: Sequence[tuple[float, float]]) -> float:
    """Distance between the two ends of the profile, in chords."""

    (first_x, first_y), (last_x, last_y) = points[0], points[-1]
    return math.hypot(last_x - first_x, last_y - first_y)


def _ramp_from_ends(
    points: Sequence[tuple[float, float]],
    to_first: tuple[float, float],
    to_last: tuple[float, float],
) -> tuple[tuple[float, float], ...]:
    """Move the two ends of a profile and blend the move out towards the nose.

    Each point takes the displacement belonging to the surface it sits on,
    scaled by how far aft it lies — nothing at the leading edge, all of it at
    the trailing edge. Spreading a correction over the chord this way is what
    keeps the surface smooth instead of putting a kink near the trailing edge.
    """

    leading_index = min(range(len(points)), key=lambda index: points[index][0])
    leading_x = points[leading_index][0]
    chordwise_extent = max(points[0][0], points[-1][0]) - leading_x
    if chordwise_extent <= 0.0:
        raise ValueError("The airfoil has no chordwise extent to ramp the gap over.")

    adjusted: list[tuple[float, float]] = []
    for index, (x, y) in enumerate(points):
        # Points up to the leading edge belong to the surface the profile starts
        # on; the rest belong to the one it returns along.
        shift_x, shift_y = to_first if index <= leading_index else to_last
        ramp = min(max((x - leading_x) / chordwise_extent, 0.0), 1.0)
        adjusted.append((x + shift_x * ramp, y + shift_y * ramp))
    return tuple(adjusted)


def set_trailing_edge_gap(
    points: Sequence[tuple[float, float]], target_gap: float
) -> tuple[tuple[float, float], ...]:
    """Move the trailing edge to a target gap, in chord fractions.

    Both ends are walked along the gap direction until they sit ``target_gap``
    apart about their midpoint, and every other point is moved by the same
    displacement scaled by how far aft it sits — zero at the leading edge, full
    at the trailing edge. Spreading the correction over the chord this way is
    what keeps the surface smooth instead of putting a kink near the trailing
    edge, and is the same idea as XFOIL's ``TGAP``.

    ``target_gap = 0`` sharpens to a point; a larger target than the section
    already has opens the trailing edge up, which is how a minimum thickness is
    held on a small section. Either way the thickness distribution aft is
    changed by roughly the difference between the two gaps, so on a section
    whose trailing edge is already thin this is a substantial modification, not
    a repair.
    """

    target_gap = _not_negative("trailing edge thickness", target_gap)
    current_gap = trailing_edge_gap(points)
    if abs(current_gap - target_gap) <= POINT_TOLERANCE:
        return tuple(points)

    first, last = points[0], points[-1]
    midpoint = (0.5 * (first[0] + last[0]), 0.5 * (first[1] + last[1]))
    if current_gap > POINT_TOLERANCE:
        direction = (
            (last[0] - first[0]) / current_gap,
            (last[1] - first[1]) / current_gap,
        )
    else:
        # An already-sharp trailing edge has no gap to take a direction from;
        # open it across the section, perpendicular to the chord line.
        leading_index = min(range(len(points)), key=lambda index: points[index][0])
        middle_x = (points[leading_index][0] + midpoint[0]) / 2
        first_y = _interpolate(list(reversed(points[:leading_index + 1])), middle_x)
        last_y = _interpolate(points[leading_index:], middle_x)
        # Preserve upper/lower ordering when opening a sharp edge. Always
        # moving the first end down would cross an upper-first Selig contour.
        direction = (0.0, -1.0 if first_y > last_y else 1.0)

    half = target_gap / 2.0
    to_first = (
        midpoint[0] - direction[0] * half - first[0],
        midpoint[1] - direction[1] * half - first[1],
    )
    to_last = (
        midpoint[0] + direction[0] * half - last[0],
        midpoint[1] + direction[1] * half - last[1],
    )

    return _ramp_from_ends(points, to_first, to_last)


def sharpen_trailing_edge(
    points: Sequence[tuple[float, float]],
) -> tuple[tuple[float, float], ...]:
    """Ramp a blunt trailing edge shut so the surfaces meet at a point."""

    return set_trailing_edge_gap(points, 0.0)


def round_trailing_edge(
    points: Sequence[tuple[float, float]],
    *,
    segments: int = TRAILING_EDGE_CAP_SEGMENTS,
) -> tuple[tuple[float, float], ...]:
    """Cap a blunt trailing edge with a half round, returning a closed loop.

    The flat trailing-edge face is replaced by a semicircle of the same
    thickness: the section is first drawn forward by the cap radius, and the arc
    then carries it back out to where the face was. Chord and trailing-edge
    thickness both survive, and the two right-angle corners are gone — which is
    the whole point, because a corner is the one thing a single interpolated
    spline cannot hold, and rounding it off is what makes a ``closed`` section
    belly out past the trailing edge.

    The cap is built square to the trailing-edge face rather than to the chord
    line, so a section whose trailing edge is not cut square is still capped
    square to its own edge. An already-sharp section has no face to cap and
    comes back unchanged.
    """

    if segments < 2:
        raise ValueError("A trailing-edge cap needs at least two segments.")
    gap = trailing_edge_gap(points)
    if gap <= POINT_TOLERANCE:
        return tuple(points)

    first, last = points[0], points[-1]
    radius = gap / 2.0
    face = ((last[0] - first[0]) / gap, (last[1] - first[1]) / gap)
    midpoint = (0.5 * (first[0] + last[0]), 0.5 * (first[1] + last[1]))

    # Of the two normals to the face, take the one pointing away from the nose.
    leading = min(points, key=lambda point: point[0])
    outward = (midpoint[0] - leading[0], midpoint[1] - leading[1])
    normal = (face[1], -face[0])
    if normal[0] * outward[0] + normal[1] * outward[1] < 0.0:
        normal = (-normal[0], -normal[1])

    # Draw the section forward by the radius, so the crown of the cap lands
    # exactly where the trailing edge was instead of standing proud of it.
    inset = (-radius * normal[0], -radius * normal[1])
    profile = _ramp_from_ends(points, inset, inset)

    # Take the arc from where the inset actually left the two ends rather than
    # from the nominal inset, so the cap is a true semicircle spanning them even
    # when the face is not square and the ramp treats the ends slightly
    # differently.
    start_point, end_point = profile[-1], profile[0]
    centre = (
        0.5 * (start_point[0] + end_point[0]),
        0.5 * (start_point[1] + end_point[1]),
    )
    span = math.dist(start_point, end_point)
    if span <= POINT_TOLERANCE:
        return tuple(points)
    cap_radius = span / 2.0
    start = (
        (start_point[0] - centre[0]) / cap_radius,
        (start_point[1] - centre[1]) / cap_radius,
    )

    # Sweep half a turn from the end the profile finishes on, round through the
    # normal, to the end it started on — so the loop closes on its first point.
    sense = math.copysign(1.0, start[0] * normal[1] - start[1] * normal[0])
    cap: list[tuple[float, float]] = []
    for step in range(1, segments):
        angle = sense * math.pi * step / segments
        cosine, sine = math.cos(angle), math.sin(angle)
        cap.append(
            (
                centre[0] + cap_radius * (start[0] * cosine - start[1] * sine),
                centre[1] + cap_radius * (start[0] * sine + start[1] * cosine),
            )
        )
    return profile + tuple(cap) + (profile[0],)


def target_trailing_edge_gap(
    airfoil: Airfoil, trailing_edge: str, minimum_gap: float = 0.0
) -> float:
    """The gap the chosen treatment wants, in chord fractions.

    Sharpening aims at nothing, the blunt modes keep what the data has, and a
    minimum raises either of them — so one number covers all three treatments.
    """

    if trailing_edge not in TRAILING_EDGE_MODES:
        raise ValueError(f"trailing_edge must be one of {TRAILING_EDGE_MODES}.")
    minimum_gap = _not_negative("minimum trailing edge thickness", minimum_gap)
    if trailing_edge == "sharpened":
        return minimum_gap
    return max(trailing_edge_gap(airfoil.points), minimum_gap)


def profile_points(
    airfoil: Airfoil,
    trailing_edge: str = DEFAULT_TRAILING_EDGE_MODE,
    *,
    minimum_gap: float = 0.0,
) -> tuple[tuple[float, float], ...]:
    """Return the unit-chord profile as the chosen trailing-edge mode exports it.

    ``minimum_gap`` is a floor on the trailing-edge thickness in chord
    fractions. It is a fraction rather than a length because this function works
    on the unit-chord section; the caller converts a millimetre minimum using
    each station's own chord, which is the whole point — the floor is a physical
    limit, so it means a different fraction on every section.
    """

    points = set_trailing_edge_gap(
        airfoil.points, target_trailing_edge_gap(airfoil, trailing_edge, minimum_gap)
    )
    if trailing_edge == "rounded":
        return round_trailing_edge(points)
    if trailing_edge == "closed" and trailing_edge_gap(points) > POINT_TOLERANCE:
        return points + (points[0],)
    # ``open`` emits the coordinates as supplied. A source that already closes on
    # itself stays closed — there is nothing to open without splitting the
    # profile into separate upper and lower curves.
    return points


def max_thickness_fraction(points: Sequence[tuple[float, float]], samples: int = 200) -> float:
    """Maximum thickness of a unit-chord section, as a fraction of chord."""

    leading_index = min(range(len(points)), key=lambda index: points[index][0])
    first = sorted(points[: leading_index + 1], key=lambda point: point[0])
    second = sorted(points[leading_index:], key=lambda point: point[0])
    if len(first) < 2 or len(second) < 2:
        return 0.0
    thickness = 0.0
    for step in range(samples + 1):
        x = step / samples
        thickness = max(thickness, abs(_interpolate(first, x) - _interpolate(second, x)))
    return thickness


# -- planform slicing --------------------------------------------------------


def _edge_chains(planform: Any) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Return the leading- and trailing-edge polylines, root to tip.

    ``Planform.points_m`` runs root leading edge → (break) → tip leading edge →
    tip trailing edge → root trailing edge, so the tip corner splits the loop
    into the two edges. The trailing chain is reversed to run root to tip like
    the leading one.
    """

    points = list(planform.points_m)
    semi_span = float(planform.semi_span_m)
    tip_index = next(
        index for index, (station, _) in enumerate(points) if station >= semi_span - 1e-12
    )
    leading = points[: tip_index + 1]
    trailing = list(reversed(points[tip_index + 1 :]))
    if len(leading) < 2 or len(trailing) < 2:
        raise ValueError("The planform outline is degenerate; it has no spanwise extent.")
    return leading, trailing


def section_geometry(planform: Any, station_m: float) -> SectionGeometry:
    """Local leading-edge position and chord at one spanwise station."""

    semi_span = float(planform.semi_span_m)
    station = min(max(float(station_m), 0.0), semi_span)
    leading, trailing = _edge_chains(planform)
    leading_edge = _interpolate(leading, station)
    trailing_edge = _interpolate(trailing, station)
    return SectionGeometry(
        station_m=station,
        leading_edge_m=leading_edge,
        chord_m=trailing_edge - leading_edge,
    )


def segment_bounds(planform: Any) -> tuple[tuple[float, float], ...]:
    """Return the spanwise segments the sections are distributed over.

    A double delta is cut in two at the leading-edge break, so the break station
    is always a section boundary and therefore always gets its own profile.
    Every other planform is a single segment from root to tip.
    """

    semi_span = float(planform.semi_span_m)
    if planform.kind == "double_delta":
        return ((0.0, float(planform.break_station_m)), (float(planform.break_station_m), semi_span))
    return ((0.0, semi_span),)


def segment_labels(planform: Any) -> tuple[str, ...]:
    """Human-readable names for the segments :func:`segment_bounds` returns."""

    if planform.kind == "double_delta":
        return ("Inboard sections", "Outboard sections")
    return ("Sections",)


def section_stations(planform: Any, counts: Sequence[int]) -> tuple[float, ...]:
    """Spanwise stations to cut, given a section count per segment.

    Each count includes both ends of its segment, so the root, the tip, and (for
    a double delta) the break are always cut. Stations shared by two segments
    collapse to one, and a zero-chord tip is pulled just inboard so the
    outermost profile is still a usable section.
    """

    bounds = segment_bounds(planform)
    if len(counts) != len(bounds):
        raise ValueError(
            f"This planform has {len(bounds)} segment(s); {len(counts)} section "
            "count(s) were given."
        )

    stations: list[float] = []
    for (lower, upper), count in zip(bounds, counts):
        count = max(int(count), MINIMUM_SECTIONS)
        for step in range(count):
            stations.append(lower + (upper - lower) * step / (count - 1))

    stations.sort()
    unique: list[float] = []
    for station in stations:
        if not unique or station - unique[-1] > STATION_TOLERANCE_M:
            unique.append(station)

    if (
        len(unique) >= 2
        and section_geometry(planform, unique[-1]).chord_m <= MINIMUM_SECTION_CHORD_M
    ):
        station = _usable_tip_station(planform, unique[-2])
        if station is not None and station > unique[-2] + STATION_TOLERANCE_M:
            unique[-1] = station
        else:
            unique.pop()
    return tuple(unique)


def _usable_tip_station(planform: Any, inner_station_m: float) -> float | None:
    """Outermost station on a pointed tip whose chord is still worth cutting.

    The chord falls to zero at a pointed tip, so the last cut is bisected inboard
    to where the chord first reaches :data:`TIP_MINIMUM_CHORD_FRACTION` of the
    root chord. Returns ``None`` when even the neighbouring station is thinner
    than that, in which case the caller drops the cut instead.
    """

    target = max(
        TIP_MINIMUM_CHORD_FRACTION * section_geometry(planform, 0.0).chord_m,
        MINIMUM_SECTION_CHORD_M,
    )
    inner, outer = float(inner_station_m), float(planform.semi_span_m)
    if section_geometry(planform, inner).chord_m < target:
        return None
    for _ in range(60):
        middle = 0.5 * (inner + outer)
        if section_geometry(planform, middle).chord_m >= target:
            inner = middle
        else:
            outer = middle
    return inner


# -- section building and writing --------------------------------------------


def build_loft_sections(
    planform: Any,
    airfoil: Airfoil,
    counts: Sequence[int],
    *,
    trailing_edge: str = DEFAULT_TRAILING_EDGE_MODE,
    minimum_trailing_edge_m: float = 0.0,
) -> tuple[LoftSection, ...]:
    """Scale the airfoil onto every cut station of the planform.

    Each profile is the airfoil stretched by the local chord and shifted aft to
    the local leading edge, so the returned points are already in the wing
    coordinates the planform is drawn in. ``trailing_edge`` selects one of
    :data:`TRAILING_EDGE_MODES`.

    ``minimum_trailing_edge_m`` holds a trailing-edge thickness in metres across
    the whole wing. It has to be applied station by station rather than once to
    the unit-chord section: the profile is scaled by the local chord, so a fixed
    physical thickness is a different fraction of every section, and the small
    outboard ones are exactly the sections that need it.
    """

    minimum_trailing_edge_m = _not_negative(
        "minimum trailing edge thickness", minimum_trailing_edge_m
    )
    stations = section_stations(planform, counts)
    sections: list[LoftSection] = []
    for station in stations:
        geometry = section_geometry(planform, station)
        if geometry.chord_m <= MINIMUM_SECTION_CHORD_M:
            raise ValueError(
                f"The chord at station {station:.4f} m is zero, so no section can "
                "be cut there."
            )
        profile = profile_points(
            airfoil,
            trailing_edge,
            minimum_gap=minimum_trailing_edge_m / geometry.chord_m,
        )
        points = tuple(
            (
                geometry.leading_edge_m + x * geometry.chord_m,
                station,
                y * geometry.chord_m,
            )
            for x, y in profile
        )
        sections.append(
            LoftSection(
                station_m=station,
                leading_edge_m=geometry.leading_edge_m,
                chord_m=geometry.chord_m,
                points_m=points,
                trailing_edge_m=(
                    target_trailing_edge_gap(
                        airfoil,
                        trailing_edge,
                        minimum_trailing_edge_m / geometry.chord_m,
                    )
                    * geometry.chord_m
                ),
            )
        )
    return tuple(sections)


def unit_scale(units: str) -> float:
    """Return how many output units one metre is."""

    try:
        return UNITS[units]
    except KeyError:
        raise ValueError(f"Export units must be one of {tuple(UNITS)}.") from None


def format_points(
    points: Sequence[tuple[float, float, float]],
    *,
    units: str = DEFAULT_UNITS,
    decimals: int = 6,
) -> str:
    """Render X Y Z points as the tab-separated listing the curve importer reads."""

    scale = unit_scale(units)
    lines = [
        f"{x * scale:.{decimals}f}\t{y * scale:.{decimals}f}\t{z * scale:.{decimals}f}"
        for x, y, z in points
    ]
    return "\n".join(lines) + "\n"


def format_section(section: LoftSection, *, units: str = DEFAULT_UNITS, decimals: int = 6) -> str:
    """Render one section as the tab-separated X Y Z listing CAD imports."""

    return format_points(section.points_m, units=units, decimals=decimals)


def section_file_name(station_m: float, *, units: str = DEFAULT_UNITS) -> str:
    """Name a section file after its distance from the root, zero padded.

    The padding keeps an alphabetical directory listing in spanwise order, which
    is the order the profiles have to be selected in to loft.
    """

    station = station_m * unit_scale(units)
    return f"{station:09.3f}{units}.txt"


def guide_curve_points(
    sections: Sequence[LoftSection], edge: str
) -> tuple[tuple[float, float, float], ...]:
    """One point per section, at its forward-most (``LE``) or aft-most (``TE``) point.

    A guide curve has to lie on the profiles it guides — SolidWorks refuses one
    that does not pierce every section — so the rail is built from points the
    sections actually contain, rather than from somewhere sensible-sounding like
    the middle of a blunt trailing-edge face, which on an ``open`` section is not
    on the curve at all.

    A blunt trailing edge puts two points at the same aft-most position, and the
    tie goes to whichever comes first in the profile. Every section is the same
    airfoil scaled by a positive chord, so that is the same surface the whole way
    out and the rail stays coherent — it just follows one trailing-edge corner
    rather than the centre of the face. ``rounded`` and ``sharpened`` sections
    have a single aft-most point and no such ambiguity.
    """

    if edge not in GUIDE_CURVE_EDGES:
        raise ValueError(f"edge must be one of {GUIDE_CURVE_EDGES}.")
    if not sections:
        return ()

    # min and max both return the first of any tied points, which is what keeps
    # the choice of trailing-edge corner the same on every section.
    pick = min if edge == "LE" else max
    return tuple(
        pick(section.points_m, key=lambda point: point[0]) for section in sections
    )


def guide_curve_segment_names(planform: Any) -> tuple[str, ...]:
    """The pieces each rail is cut into, or ``("",)`` when it stays whole."""

    bounds = segment_bounds(planform)
    if len(bounds) == 1:
        return ("",)
    if len(bounds) != len(GUIDE_CURVE_SEGMENTS):
        raise ValueError(
            f"A planform of {len(bounds)} segments has no guide-rail names; "
            f"{GUIDE_CURVE_SEGMENTS} covers {len(GUIDE_CURVE_SEGMENTS)}."
        )
    return GUIDE_CURVE_SEGMENTS


def guide_curve_segments(
    sections: Sequence[LoftSection], planform: Any, edge: str
) -> tuple[tuple[str, tuple[tuple[float, float, float], ...]], ...]:
    """Split one edge's rail at the planform's segment boundaries.

    Returns ``(segment name, points)`` pairs — a single pair named ``""`` for a
    planform that does not break, one ``inner`` and one ``outer`` for a double
    delta. The break station sits in both pieces, so the two rails meet on it
    exactly rather than leaving the loft a gap to bridge.
    """

    rail = guide_curve_points(sections, edge)
    bounds = segment_bounds(planform)
    names = guide_curve_segment_names(planform)
    if names == ("",):
        return (("", rail),)

    split: list[tuple[str, tuple[tuple[float, float, float], ...]]] = []
    for name, (lower, upper) in zip(names, bounds):
        points = tuple(
            point
            for point, section in zip(rail, sections)
            if lower - STATION_TOLERANCE_M
            <= section.station_m
            <= upper + STATION_TOLERANCE_M
        )
        if len(points) < MINIMUM_SECTIONS:
            raise ValueError(
                f"The {name} segment has {len(points)} section(s); a guide curve "
                f"needs at least {MINIMUM_SECTIONS}."
            )
        split.append((name, points))
    return tuple(split)


def guide_curve_file_name(edge: str, segment: str = "") -> str:
    """Name the guide-rail file for one edge, and one piece of it if it is cut.

    The names sort after the zero-padded station files, so an alphabetical
    listing still opens with the profiles in spanwise order.
    """

    if edge not in GUIDE_CURVE_EDGES:
        raise ValueError(f"edge must be one of {GUIDE_CURVE_EDGES}.")
    if segment and segment not in GUIDE_CURVE_SEGMENTS:
        raise ValueError(
            f"segment must be one of {GUIDE_CURVE_SEGMENTS}, or empty for a rail "
            "that is not cut."
        )
    return f"guide_curve_{edge}{'_' + segment if segment else ''}.txt"


def sanitise_name(name: str) -> str:
    """Turn an airfoil name into a filesystem-safe folder name."""

    cleaned = re.sub(r"[^A-Za-z0-9()\-]+", "_", name.strip()).strip("_")
    return cleaned or "airfoil"


def folder_name(airfoil: Airfoil, planform: Any) -> str:
    """Default folder name for one export."""

    return f"{sanitise_name(airfoil.name)}_{planform.kind}_sections"


def build_manifest(
    sections: Sequence[LoftSection],
    airfoil: Airfoil,
    planform: Any,
    *,
    units: str = DEFAULT_UNITS,
    trailing_edge: str = DEFAULT_TRAILING_EDGE_MODE,
) -> str:
    """Render the CSV index of what was exported, in the export units."""

    scale = unit_scale(units)
    lines = [
        f"# airfoil,{airfoil.name}",
        f"# planform,{planform.kind}",
        f"# units,{units}",
        f"# semi_span,{planform.semi_span_m * scale:.6f}",
        f"# trailing_edge,{trailing_edge}",
        f"# source_trailing_edge_gap_percent_chord,{trailing_edge_gap(airfoil.points) * 100:.4f}",
    ]
    segments = guide_curve_segment_names(planform)
    if segments != ("",):
        # The station the rails are cut at, so the folder says where the two
        # lofts have to meet.
        lines.append(f"# guide_curve_break,{planform.break_station_m * scale:.6f}")
    lines.extend(
        f"# guide_curve_{edge.lower()}{'_' + segment if segment else ''},"
        f"{guide_curve_file_name(edge, segment)}"
        for edge in GUIDE_CURVE_EDGES
        for segment in segments
    )
    lines.append(
        f"file,station_{units},chord_{units},leading_edge_{units},trailing_edge_{units},points"
    )
    for section in sections:
        lines.append(
            f"{section_file_name(section.station_m, units=units)},"
            f"{section.station_m * scale:.6f},"
            f"{section.chord_m * scale:.6f},"
            f"{section.leading_edge_m * scale:.6f},"
            f"{section.trailing_edge_m * scale:.6f},"
            f"{len(section.points_m)}"
        )
    return "\n".join(lines) + "\n"


def write_loft_sections(
    sections: Sequence[LoftSection],
    directory: Path,
    *,
    airfoil: Airfoil,
    planform: Any,
    units: str = DEFAULT_UNITS,
    trailing_edge: str = DEFAULT_TRAILING_EDGE_MODE,
) -> list[Path]:
    """Write one point file per section, the two guide rails, and a manifest."""

    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for section in sections:
        path = directory / section_file_name(section.station_m, units=units)
        path.write_text(format_section(section, units=units), encoding="utf-8")
        written.append(path)
    for edge in GUIDE_CURVE_EDGES:
        for segment, rail in guide_curve_segments(sections, planform, edge):
            path = directory / guide_curve_file_name(edge, segment)
            path.write_text(format_points(rail, units=units), encoding="utf-8")
            written.append(path)
    manifest = directory / "sections_manifest.csv"
    manifest.write_text(
        build_manifest(
            sections, airfoil, planform, units=units, trailing_edge=trailing_edge
        ),
        encoding="utf-8",
    )
    written.append(manifest)
    return written

