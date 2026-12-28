"""Preliminary aerodynamic buildup for transonic screening.

This module intentionally implements a transparent, low-order model. The
zero-lift and wave-drag terms are assumptions for sensitivity studies; they
are not substitutes for component buildup, wind-tunnel data, or validated CFD.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import TypeAlias

import numpy as np
from numpy.typing import NDArray

Numeric: TypeAlias = float | NDArray[np.float64]
STANDARD_GRAVITY_M_S2 = 9.81


@dataclass(frozen=True)
class DragBreakdown:
    """Lift and drag terms at one flight condition."""

    dynamic_pressure_pa: float
    lift_coefficient: float
    zero_lift_drag_coefficient: float
    induced_drag_coefficient: float
    wave_drag_coefficient: float
    total_drag_coefficient: float
    zero_lift_drag_n: float
    induced_drag_n: float
    wave_drag_n: float
    total_drag_n: float


def _positive(name: str, value: float) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite positive value.")
    return number


def dynamic_pressure(density_kg_m3: float, velocity_m_s: float) -> float:
    """Return dynamic pressure, ``q = 0.5 * rho * V**2``."""

    density = _positive("density_kg_m3", density_kg_m3)
    velocity = _positive("velocity_m_s", velocity_m_s)
    return 0.5 * density * velocity**2


def required_lift_coefficient(
    mass_kg: float,
    density_kg_m3: float,
    velocity_m_s: float,
    wing_area_m2: float,
    load_factor: float = 1.0,
    gravity_m_s2: float = STANDARD_GRAVITY_M_S2,
) -> float:
    """Return the lift coefficient required for steady force balance."""

    mass = _positive("mass_kg", mass_kg)
    area = _positive("wing_area_m2", wing_area_m2)
    load = _positive("load_factor", load_factor)
    gravity = _positive("gravity_m_s2", gravity_m_s2)
    q = dynamic_pressure(density_kg_m3, velocity_m_s)
    return load * mass * gravity / (q * area)


def induced_drag_coefficient(
    lift_coefficient: float,
    aspect_ratio: float,
    oswald_efficiency: float,
) -> float:
    """Return induced drag coefficient using the parabolic polar relation."""

    cl = float(lift_coefficient)
    if not math.isfinite(cl):
        raise ValueError("lift_coefficient must be finite.")
    ar = _positive("aspect_ratio", aspect_ratio)
    efficiency = _positive("oswald_efficiency", oswald_efficiency)
    if efficiency > 1.0:
        raise ValueError("oswald_efficiency must not exceed 1.0.")
    return cl**2 / (math.pi * efficiency * ar)


def wave_drag_increment(
    mach: Numeric,
    onset_mach: float,
    peak_mach: float,
    end_mach: float,
    peak_delta_cd: float,
) -> Numeric:
    """Return a smooth, configurable transonic wave-drag increment.

    A half-cosine rise is used from onset to peak, followed by a half-cosine
    decay from peak to end. The increment is zero outside that interval.
    This curve is a screening assumption, not a validated aerodynamic model.
    """

    onset = float(onset_mach)
    peak = float(peak_mach)
    end = float(end_mach)
    amplitude = float(peak_delta_cd)

    if not (math.isfinite(onset) and math.isfinite(peak) and math.isfinite(end)):
        raise ValueError("Wave-drag Mach breakpoints must be finite.")
    if not onset < peak < end:
        raise ValueError("Wave-drag Mach points must satisfy onset < peak < end.")
    if not math.isfinite(amplitude) or amplitude < 0.0:
        raise ValueError("peak_delta_cd must be finite and nonnegative.")

    mach_array = np.asarray(mach, dtype=float)
    result = np.zeros_like(mach_array)

    rising = (mach_array > onset) & (mach_array <= peak)
    rise_fraction = (mach_array[rising] - onset) / (peak - onset)
    result[rising] = 0.5 * amplitude * (1.0 - np.cos(np.pi * rise_fraction))

    falling = (mach_array > peak) & (mach_array < end)
    fall_fraction = (mach_array[falling] - peak) / (end - peak)
    result[falling] = 0.5 * amplitude * (1.0 + np.cos(np.pi * fall_fraction))

    if np.isscalar(mach):
        return float(result)
    return result


def drag_breakdown(
    *,
    mass_kg: float,
    density_kg_m3: float,
    velocity_m_s: float,
    mach: float,
    wing_area_m2: float,
    aspect_ratio: float,
    oswald_efficiency: float,
    zero_lift_drag_coefficient: float,
    wave_drag_onset_mach: float,
    wave_drag_peak_mach: float,
    wave_drag_end_mach: float,
    wave_drag_peak_delta_cd: float,
    load_factor: float = 1.0,
) -> DragBreakdown:
    """Calculate lift coefficient and component drag forces."""

    area = _positive("wing_area_m2", wing_area_m2)
    cd0 = float(zero_lift_drag_coefficient)
    if not math.isfinite(cd0) or cd0 < 0.0:
        raise ValueError("zero_lift_drag_coefficient must be nonnegative.")

    q = dynamic_pressure(density_kg_m3, velocity_m_s)
    cl = required_lift_coefficient(
        mass_kg=mass_kg,
        density_kg_m3=density_kg_m3,
        velocity_m_s=velocity_m_s,
        wing_area_m2=area,
        load_factor=load_factor,
    )
    cd_induced = induced_drag_coefficient(cl, aspect_ratio, oswald_efficiency)
    cd_wave = float(
        wave_drag_increment(
            mach=mach,
            onset_mach=wave_drag_onset_mach,
            peak_mach=wave_drag_peak_mach,
            end_mach=wave_drag_end_mach,
            peak_delta_cd=wave_drag_peak_delta_cd,
        )
    )
    cd_total = cd0 + cd_induced + cd_wave

    return DragBreakdown(
        dynamic_pressure_pa=q,
        lift_coefficient=cl,
        zero_lift_drag_coefficient=cd0,
        induced_drag_coefficient=cd_induced,
        wave_drag_coefficient=cd_wave,
        total_drag_coefficient=cd_total,
        zero_lift_drag_n=q * area * cd0,
        induced_drag_n=q * area * cd_induced,
        wave_drag_n=q * area * cd_wave,
        total_drag_n=q * area * cd_total,
    )


def required_net_thrust_n(
    total_drag_n: float,
    mass_kg: float,
    target_acceleration_m_s2: float = 0.0,
    flight_path_angle_deg: float = 0.0,
    gravity_m_s2: float = STANDARD_GRAVITY_M_S2,
) -> float:
    """Return required aircraft net thrust for drag, acceleration, and climb."""

    drag = float(total_drag_n)
    mass = _positive("mass_kg", mass_kg)
    acceleration = float(target_acceleration_m_s2)
    gamma_rad = math.radians(float(flight_path_angle_deg))
    gravity = _positive("gravity_m_s2", gravity_m_s2)

    if not math.isfinite(drag) or drag < 0.0:
        raise ValueError("total_drag_n must be finite and nonnegative.")
    if not math.isfinite(acceleration):
        raise ValueError("target_acceleration_m_s2 must be finite.")
    if not math.isfinite(gamma_rad):
        raise ValueError("flight_path_angle_deg must be finite.")

    return drag + mass * acceleration + mass * gravity * math.sin(gamma_rad)

