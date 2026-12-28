"""Size the exposed, horizontal projection of a wing at its fuselage boundary.

Area is measured on the zero-thickness reference surface, rather than on the
airfoil skin. The same outline supplies area, MAC and the analysis references.
"""

from dataclasses import dataclass, replace
import math
from typing import Callable

import numpy as np

from ..wing_sizing import Planform


class ExposedWingSizingError(ValueError):
    """The requested exposed area and attachment cannot be reconciled."""


@dataclass(frozen=True)
class ExposedWing:
    planform: Planform
    stations: tuple[tuple[float, float, float], ...]
    outline_m: tuple[tuple[float, float, float], ...]
    root_station_m: float
    gross_area_m2: float
    root_x_m: float | None = None


def _polygon_area(points):
    x, y = points[:, 0], points[:, 1]
    return abs(float(np.sum(x * np.roll(y, -1) - y * np.roll(x, -1)))) / 2


def _aft_of_nose(points, nose_x):
    """Clip the reference polygon before measuring area and MAC.

    The fuselage exclusion is its filled outer envelope, including the inlet.
    Outside that envelope, a root extension ahead of the nose is still excluded.
    Interpolate the crossings instead of dropping vertices (which biases area).
    """
    output=[]
    for first,second in zip(points,np.roll(points,-1,axis=0)):
        a,b=first[0]-nose_x,second[0]-nose_x
        if a>=0:output.append(first)
        if (a<0<=b) or (b<0<=a):
            output.append(first+(second-first)*(a/(a-b)))
    if len(output)<3:
        raise ExposedWingSizingError('The wing has no exposed area aft of the nose; move it aft or change its sweep/chord.')
    return np.asarray(output)


def _polygon_reference(points):
    """Integrate chords of a polygon with exact two-point strip quadrature."""
    a, b = points, np.roll(points, -1, axis=0)
    levels = np.unique(points[:, 1])
    widths = np.diff(levels)
    active = widths > 1e-12
    widths, starts = widths[active], levels[:-1][active]
    y = (starts[:, None] + widths[:, None] * np.array(
        [0.5 - 0.5 / math.sqrt(3), 0.5 + 0.5 / math.sqrt(3)])).ravel()
    dy = b[:, 1] - a[:, 1]
    crosses = (y[:, None] > np.minimum(a[:, 1], b[:, 1])) & (y[:, None] < np.maximum(a[:, 1], b[:, 1]))
    x = a[:, 0] + (y[:, None] - a[:, 1]) * (b[:, 0] - a[:, 0]) / np.where(abs(dy) > 1e-15, dy, 1)
    x = np.sort(np.where(crosses, x, np.inf), axis=1)
    if x.shape[1] % 2:
        x = np.pad(x, ((0, 0), (0, 1)), constant_values=np.inf)
    left, right = x[:, 0::2], x[:, 1::2]
    chord = np.sum(np.where(np.isfinite(right), right - np.where(np.isfinite(left), left, 0), 0), axis=1)
    leading = x[:, 0]
    weights = np.repeat(widths / 2, 2)
    area = float(np.sum(weights * chord))
    if not math.isfinite(area) or area <= 0:
        raise ExposedWingSizingError("The wing has no valid exposed projected area at this attachment.")
    mac = float(np.sum(weights * chord**2) / area)
    station = float(np.sum(weights * chord * y) / area)
    le = float(np.sum(weights * chord * leading) / area)
    return mac, station, le


def solve_exposed_wing(
    *, profiles, semi_span_m: float, root_x_m: float, mount_z_m: float,
    clearance_m: float, dihedral_deg: float, root_incidence_deg: float,
    tip_incidence_deg: float, panel_factory: Callable,
    station_factory: Callable, area_m2: float | None, root_chord_m: float,
    sizing_mode: str,
) -> ExposedWing:
    """Hold physical tip span and solve root chord for exposed projected area.

    panel_factory builds a panel from its fuselage-side LE root to its tip.
    Fuselage curvature can remove or add area relative to that root plane; the
    intersection is included in the area solve, rather than estimated as width
    times chord. Explicit chord mode and dimension mode hold their dimensions.
    """
    profiles = np.asarray(profiles, dtype=float)
    if not math.isfinite(semi_span_m) or semi_span_m <= 0:
        raise ValueError("Wing semi-span must be finite and greater than zero.")
    tangent = math.tan(math.radians(dihedral_deg))

    def boundary(x, z):
        width = np.interp(x, profiles[:, 0], profiles[:, 1])
        upper = np.interp(x, profiles[:, 0], profiles[:, 2])
        lower = np.interp(x, profiles[:, 0], profiles[:, 3])
        exponent = np.interp(x, profiles[:, 0], profiles[:, 4])
        height = np.where(z >= 0, upper, lower)
        ratio = np.minimum(abs(z) / height, 1)
        result = width * np.maximum(0, 1 - ratio**exponent)**(1 / exponent)
        return np.where((x < profiles[0, 0]) | (x > profiles[-1, 0]), 0, result)

    def candidate(chord):
        angle = math.radians(root_incidence_deg)
        leading_x = root_x_m + 0.25 * chord * (1 - math.cos(angle))
        def leading_boundary(y):
            return boundary(leading_x, mount_z_m + y * tangent + 0.25 * chord * math.sin(angle)) + clearance_m
        low, high = 0.0, semi_span_m
        if leading_boundary(high) >= high:
            raise ExposedWingSizingError("The fuselage consumes the available wing semi-span; increase span/aspect ratio or reduce fuselage width.")
        for _ in range(38):
            mid = (low + high) / 2
            if mid < leading_boundary(mid):
                low = mid
            else:
                high = mid
        root_y = (low + high) / 2
        length = semi_span_m - root_y
        panel = panel_factory(chord, length)
        stations = tuple((y + root_y, le, te) for y, le, te in station_factory(panel))
        sy, sle, ste = np.asarray(stations).T

        def point(y, fraction):
            le, te = np.interp(y, sy, sle), np.interp(y, sy, ste)
            c = te - le
            incidence = np.deg2rad(root_incidence_deg + (tip_incidence_deg - root_incidence_deg) * np.clip((y - root_y) / length, 0, 1))
            local = c * (fraction - 0.25)
            return np.array((root_x_m + le + 0.25 * c + local * np.cos(incidence),
                             np.broadcast_to(y, np.shape(local)),
                             mount_z_m + y * tangent - local * np.sin(incidence))).T

        fractions = np.linspace(0, 1, 257)
        low, high = np.zeros_like(fractions), np.full_like(fractions, semi_span_m)
        for _ in range(38):
            mid = (low + high) / 2
            p = point(mid, fractions)
            inside = mid < boundary(p[:, 0], p[:, 2]) + clearance_m
            low, high = np.where(inside, mid, low), np.where(inside, high, mid)
        root = point((low + high) / 2, fractions)
        # Include every fuselage profile junction exactly. For level wings at
        # zero incidence, the projected attachment is piecewise linear; uniform
        # chord samples alone could round off a body-width corner and bias area.
        body_x = profiles[:, 0]
        low, high = np.zeros_like(body_x), np.full_like(body_x, semi_span_m)
        for _ in range(38):
            mid = (low + high) / 2
            le, te = np.interp(mid, sy, sle), np.interp(mid, sy, ste)
            c = te-le
            incidence = np.deg2rad(root_incidence_deg + (tip_incidence_deg-root_incidence_deg)*np.clip((mid-root_y)/length, 0, 1))
            local_x = body_x-root_x_m-le-0.25*c
            z = mount_z_m+mid*tangent-local_x*np.tan(incidence)
            inside = mid < boundary(body_x, z)+clearance_m
            low, high = np.where(inside, mid, low), np.where(inside, high, mid)
        junction_y = (low+high)/2
        le, te = np.interp(junction_y, sy, sle), np.interp(junction_y, sy, ste)
        incidence = np.deg2rad(root_incidence_deg + (tip_incidence_deg-root_incidence_deg)*np.clip((junction_y-root_y)/length, 0, 1))
        u = .25+(body_x-root_x_m-le-.25*(te-le))/np.maximum((te-le)*np.cos(incidence), 1e-15)
        valid = (u > 0) & (u < 1)
        root = np.concatenate((root, point(junction_y[valid], u[valid])))
        root_u = np.concatenate((fractions, u[valid]))
        # A partial chord overlap also intersects a nose/tail end cap. Include
        # BOTH corners of that vertical edge in the projected outline. Without
        # its centre-plane corner, one sampled chord point jumping past the end
        # caused a discontinuous area and a spurious "cannot be matched" error.
        cap_corners, cap_u, priorities = [], [], []
        centre_le, centre_te = point(clearance_m, 0), point(clearance_m, 1)
        for cap_x, order in ((profiles[0,0], -1), (profiles[-1,0], 1)):
            if centre_le[0] < cap_x < centre_te[0]:
                fraction = (cap_x-centre_le[0])/(centre_te[0]-centre_le[0])
                cap_corners.append(point(clearance_m, fraction))
                cap_u.append(fraction)
                priorities.append(order)
        if cap_corners:
            root = np.concatenate((root, cap_corners))
            root_u = np.concatenate((root_u, cap_u))
            priority = np.concatenate((np.zeros(len(root)-len(cap_corners)), priorities))
            root = root[np.lexsort((priority, np.round(root_u,12)))]
        else:
            root = root[np.argsort(root_u)]
        # Incidence/twist curve the projected edges, so retain regular samples
        # as well as every exact planform corner in the reference outline.
        ys = np.unique(np.concatenate((sy, np.linspace(root_y, semi_span_m, 65))))
        leading = point(ys[ys > root[0, 1] + 1e-12], 0)
        trailing = point(ys[ys > root[-1, 1] + 1e-12][::-1], 1)
        outline = np.concatenate((root[:1], leading, trailing, root[:0:-1]))
        outline = _aft_of_nose(outline,profiles[0,0])
        area = 2 * _polygon_area(outline)
        return panel, stations, outline, root_y, area, point

    if area_m2 is None:
        result = candidate(root_chord_m)
    else:
        if not math.isfinite(area_m2) or area_m2 <= 0:
            raise ValueError("Exposed wing area must be finite and greater than zero.")
        low, high = 0.0, max(0.01, area_m2 / semi_span_m)
        result = None
        for _ in range(24):
            try:
                result = candidate(high)
            except ValueError as exc:
                # A very small root chord can make a swept panel self-cross.
                if not any(text in str(exc) for text in ("leaves no wing", "crosses", "positive area", "break chord", "no exposed area aft of the nose")):
                    raise
            if result is not None and result[4] >= area_m2:
                break
            low, high = high, high * 2
        else:
            raise ExposedWingSizingError("Cannot reach the requested exposed wing area with these dimensions.")
        # Include smaller invalid/valid panels when locating the area root.
        low = 0.0
        for _ in range(38):
            mid = (low + high) / 2
            try:
                trial = candidate(mid)
            except ValueError as exc:
                if not any(text in str(exc) for text in ("leaves no wing", "crosses", "positive area", "break chord", "no exposed area aft of the nose")):
                    raise
                low = mid
                continue
            if trial[4] < area_m2:
                low = mid
            else:
                high, result = mid, trial
        if not math.isclose(result[4], area_m2, rel_tol=1e-7, abs_tol=1e-10):
            raise ExposedWingSizingError("The requested exposed wing area cannot be matched with these chord, sweep and fuselage settings. Adjust span/aspect ratio, tip chord or placement.")
    panel, stations, outline, root_y, area, point = result
    mac, mac_y, mac_le = _polygon_reference(outline)
    if area_m2 is not None:
        # Keep the authoritative input bit-for-bit stable across save/load and
        # repeated normalization after checking the measured polygon agrees.
        area = area_m2
    # Gross outline extends the root chord to the centerline for comparison;
    # it is never used as the lift/drag reference in this workflow.
    gross_ys = np.unique(np.concatenate(([0.0], [s[0] for s in stations], np.linspace(root_y, semi_span_m, 65))))
    gross = np.concatenate((point(gross_ys, 0), point(gross_ys[::-1], 1)))
    planform = replace(panel, total_area_m2=area, panel_area_m2=area / 2,
                       semi_span_m=semi_span_m, aspect_ratio=(2 * semi_span_m)**2 / area,
                       panel_aspect_ratio=(semi_span_m-root_y)**2 / (area/2),
                       mean_chord_m=area / (2 * (semi_span_m-root_y)),
                       mean_aerodynamic_chord_m=mac, mac_spanwise_station_m=mac_y,
                       mac_le_offset_m=mac_le-root_x_m,
                       mac_quarter_chord_offset_m=mac_le-root_x_m+0.25*mac,
                       break_station_m=panel.break_station_m+root_y if panel.kind == "double_delta" else 0,
                       points_m=tuple((float(p[1]), float(p[0]-root_x_m)) for p in outline),
                       sizing_mode=sizing_mode)
    return ExposedWing(planform, stations, tuple(tuple(float(v) for v in p) for p in outline), root_y, 2 * _polygon_area(gross))
