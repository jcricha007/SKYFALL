"""Persistent top-view trailing-edge constraint, independent of the UI."""

from dataclasses import replace
import math


class HorizontalTEError(ValueError):
    pass


def solve_horizontal_te(parameters, solve, body_radius):
    """Return an exposed wing; ``solve`` evaluates raw parameter overrides."""
    p = parameters
    explicit = p["kind"] == "double_delta" and p["chord_mode"] == "explicit"
    area_mode = p["sizing_mode"] == "area" and not explicit
    span = math.sqrt(float(p["area_m2"])*float(p["aspect_ratio"]))/2 if area_mode else float(p["semi_span_m"])
    root_angle, tip_angle = (math.radians(float(p[key])) for key in ("root_incidence_deg", "tip_incidence_deg"))
    error = "Horizontal TE cannot be maintained by changing span alone with these sweep, chord or incidence/twist settings. Adjust them or uncheck Horizontal TE."

    def at_span(value):
        changes = {"semi_span_m": value}
        if area_mode:
            changes["aspect_ratio"] = (2*value)**2/float(p["area_m2"])
        return solve(changes)

    def trailing_x(solved, y):
        a, b = next(((a, b) for a, b in zip(solved.stations, solved.stations[1:]) if y <= b[0]),
                    (solved.stations[-2], solved.stations[-1]))
        fraction = (y-a[0])/(b[0]-a[0])
        le, te = (a[i]+fraction*(b[i]-a[i]) for i in (1, 2))
        u = (y-solved.root_station_m)/(solved.planform.semi_span_m-solved.root_station_m)
        return le+(te-le)*(.25+.75*math.cos(root_angle+u*(tip_angle-root_angle)))

    def residual(solved):
        return trailing_x(solved, solved.planform.semi_span_m)-trailing_x(solved, solved.root_station_m)

    def finish(solved):
        root = solved.root_station_m
        length = solved.planform.semi_span_m-root
        levels = {root+length*i/64 for i in range(65)} | {s[0] for s in solved.stations}
        edge = [trailing_x(solved, y) for y in levels]
        if max(edge)-min(edge) > 1e-9*max(1, solved.planform.root_chord_m):
            raise HorizontalTEError(error)
        return solved

    if not area_mode:
        try:
            existing = at_span(span)
            if abs(residual(existing)) <= 1e-9*max(1, existing.planform.root_chord_m):
                return finish(existing)
        except ValueError:
            pass

    # Zero incidence is the usual case. Enforce the TE analytically at each
    # trial span, then solve exposed area with fixed-root evaluations. This
    # avoids a nested area/chord solve on every placement slider movement.
    if root_angle == tip_angle == 0 and p["kind"] in {"delta", "double_delta"} and not explicit:
        tip = float(p["tip_chord_m"])
        if p["kind"] == "delta":
            slope = area_slope = 4/3*math.tan(math.radians(float(p["quarter_chord_sweep_deg"])))
        else:
            f = float(p["break_fraction"])
            inner, outer = (math.tan(math.radians(float(p[key]))) for key in ("inboard_sweep_deg", "outboard_sweep_deg"))
            slope = f*inner+(1-f)*outer
            area_slope = f*f*inner+(1-f*f)*outer
        probe_span = max(span, body_radius+math.sqrt(float(p["area_m2"]))+.01)
        probe = solve({"sizing_mode": "root_chord", "semi_span_m": probe_span,
                       "root_chord_m": tip+probe_span*(abs(slope)+1)+1})
        root_y = probe.root_station_m
        if not area_mode:
            if abs(slope) < 1e-14:
                if abs(float(p["root_chord_m"])-tip) < 1e-10:
                    return finish(at_span(span))
                raise HorizontalTEError(error)
            length = (float(p["root_chord_m"])-tip)/slope
            if length <= 0:
                raise HorizontalTEError(error)
            return finish(at_span(root_y+length))
        target = float(p["area_m2"])
        if slope >= 0 and area_slope >= 0 and (tip > 0 or area_slope > 0):
            seed = target/(tip+math.sqrt(tip*tip+area_slope*target))
            low, high = 0.0, max(seed*2, .001)
            def trial(length):
                return solve({"sizing_mode": "root_chord", "root_chord_m": tip+slope*length,
                              "semi_span_m": root_y+length})
            for _ in range(24):
                result = trial(high)
                if result.planform.total_area_m2 >= target:
                    break
                high *= 2
            else:
                raise HorizontalTEError(error)
            for _ in range(38):
                mid = (low+high)/2
                result = trial(mid)
                measured = result.planform.total_area_m2
                if math.isclose(measured, target, rel_tol=1e-10, abs_tol=1e-12):
                    break
                if measured < target:
                    low = mid
                else:
                    high = mid
            if not math.isclose(measured, target, rel_tol=1e-7, abs_tol=1e-10):
                raise HorizontalTEError(error)
            panel = result.planform
            length = panel.semi_span_m-result.root_station_m
            result = replace(result, planform=replace(panel, total_area_m2=target, panel_area_m2=target/2,
                aspect_ratio=(2*panel.semi_span_m)**2/target, panel_aspect_ratio=length**2/(target/2),
                mean_chord_m=target/(2*length), sizing_mode="area"))
            return finish(result)

    # General projected/twisted and explicit-chord cases. Find a valid seed
    # even if a new area makes the previous unconstrained span impossible.
    current = None
    for value in (span, body_radius+math.sqrt(float(p["area_m2"])),
                  body_radius+math.sqrt(float(p["area_m2"]))/2):
        try:
            current = at_span(value)
            break
        except ValueError:
            continue
    if current is None:
        raise HorizontalTEError(error)
    tolerance = 1e-9*max(1, current.planform.root_chord_m)
    x0, f0 = current.planform.semi_span_m, residual(current)
    if abs(f0) <= tolerance:
        return finish(current)
    if p["kind"] == "straight" and root_angle == tip_angle:
        raise HorizontalTEError(error)
    x1 = x0*1.05
    solved = at_span(x1)
    f1 = residual(solved)
    bracket = None
    for _ in range(24):
        if abs(f1) <= tolerance:
            return finish(solved)
        if f0*f1 < 0:
            bracket = sorted(((x0, f0), (x1, f1)))
        if abs(f1-f0) <= 1e-14:
            break
        target = x1-f1*(x1-x0)/(f1-f0)
        if bracket is not None:
            (lo, flo), (hi, fhi) = bracket
            if not lo < target < hi:
                target = (lo+hi)/2
        else:
            target = max(solved.root_station_m+1e-6, min(target, x1*4))
        if abs(target-x1) < 1e-12:
            break
        for _ in range(12):
            try:
                trial = at_span(target)
                break
            except ValueError:
                target = (target+x1)/2
        else:
            break
        x0, f0, x1, solved = x1, f1, target, trial
        f1 = residual(solved)
        if bracket is not None:
            (lo, flo), (hi, fhi) = bracket
            bracket = [(lo, flo), (x1, f1)] if flo*f1 < 0 else [(x1, f1), (hi, fhi)]
    raise HorizontalTEError(error)
