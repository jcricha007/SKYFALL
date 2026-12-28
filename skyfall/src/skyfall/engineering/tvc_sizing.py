"""Low-order thrust-vectoring vane sizing for Project PRISM.

The vehicle is treated as a *free rigid body*, not as an inverted pendulum
pivoted at the EDF.  Gravity therefore produces no attitude moment about the
vehicle centre of mass.  Each controlled axis is sized from a rest-to-rest
attitude correction plus an explicit user-supplied disturbance/trim moment::

    alpha_req = 4 theta / t_correct^2
    M_req     = SF (I alpha_req + abs(M_disturbance))

The factor four is the peak constant acceleration of a symmetric bang-bang
rest-to-rest manoeuvre: accelerate for half the available time and decelerate
for the other half.  This is deliberately a transparent screening model; it
does not replace a closed-loop 6-DOF simulation.

Vane area uses an empirical momentum-flux relation at the specified vane
deflection::

    F_vane = eta (T_eff / A_duct) A_vane sin(delta)

``eta`` is an effectiveness/calibration factor.  This relation is useful for
preliminary comparisons but should be replaced by measured jet-vane force data
or CFD before hardware is frozen.  Axial thrust loss is likewise only an ideal
turning-loss estimate based on projected blockage.

Axis naming follows Tool 3's body frame: X forward along the thrust axis, Y
right, Z down; roll is about X, pitch about Y, and yaw about Z.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import yaml

from .aircraft_profile import load_tool_config
from .console import print_report
from .runtime import CONFIG_ROOT, resolve_output_path


GRAVITY_M_S2 = 9.81
MODEL_VERSION = 2

CONFIGURATIONS = ("internal", "external")


def _require_finite_positive(name: str, value: float, *, allow_zero: bool = False) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    if allow_zero:
        if number < 0.0:
            raise ValueError(f"{name} cannot be negative.")
    elif number <= 0.0:
        raise ValueError(f"{name} must be greater than zero.")
    return number


def rest_to_rest_angular_acceleration(angle_deg: float, time_s: float) -> float:
    """Peak acceleration for a symmetric rest-to-rest angular manoeuvre.

    The body accelerates at ``+alpha`` for half the requested time and at
    ``-alpha`` for the second half, starting and ending at zero angular rate.
    """

    angle = _require_finite_positive("correction angle", angle_deg, allow_zero=True)
    time = _require_finite_positive("correction time", time_s)
    return 4.0 * math.radians(angle) / (time**2)


def _vane_area_from_force(
    force_n: float,
    *,
    effective_thrust_n: float,
    duct_area_m2: float,
    deflection_rad: float,
    effectiveness: float,
) -> tuple[float, float, float]:
    """Return planform area, projected area and projected duct fraction.

    This is the low-order relation documented in the module docstring.  The
    returned planform area is the physical vane area used for sizing; projected
    area is only used for the blockage/thrust-loss screen.
    """

    area = force_n * duct_area_m2 / (
        effective_thrust_n * effectiveness * math.sin(deflection_rad)
    )
    projected = area * math.sin(deflection_rad)
    return area, projected, projected / duct_area_m2


def _turning_loss_thrust(
    effective_thrust_n: float, projected_fraction: float, deflection_rad: float
) -> float:
    """Idealized axial thrust after redirecting a projected plume fraction."""

    return effective_thrust_n * (
        1.0 - projected_fraction * (1.0 - math.cos(deflection_rad))
    )


def compute_vane_sizing_external(
    # Vehicle
    mass_kg: float,
    d_m: float,
    L_arm_m: float,
    I_pitch_kgm2: float,
    I_yaw_kgm2: float,

    # Worst-case scenario
    theta_max_deg: float,
    t_correct_s: float,

    # EDF
    thrust_N: float,
    duct_diameter_m: float,

    # Vane
    delta_deg: float,

    # Safety factors
    SF_moment: float = 1.5,
    eta_vane: float = 0.65,
    g: float = GRAVITY_M_S2,
    pitch_disturbance_Nm: float = 0.0,
    yaw_disturbance_Nm: float = 0.0,
    installed_thrust_factor: float = 1.0,
    max_blockage_fraction: float = 1.0,
    minimum_control_twr: float = 1.0,
) -> dict:
    """Size three external deflectors for pitch/yaw free-flight control.

    ``d_m`` is retained as the Tool-3 CoM/gimbal geometry reference but is not
    used to invent a gravity moment.  External disturbances must be supplied
    explicitly with ``pitch_disturbance_Nm`` / ``yaw_disturbance_Nm``.
    """

    mass_kg = _require_finite_positive("mass_kg", mass_kg)
    d_m = _require_finite_positive("d_m", d_m, allow_zero=True)
    L_arm_m = _require_finite_positive("L_arm_m", L_arm_m)
    I_pitch_kgm2 = _require_finite_positive("I_pitch_kgm2", I_pitch_kgm2)
    I_yaw_kgm2 = _require_finite_positive("I_yaw_kgm2", I_yaw_kgm2)
    thrust_N = _require_finite_positive("thrust_N", thrust_N)
    duct_diameter_m = _require_finite_positive("duct_diameter_m", duct_diameter_m)
    SF_moment = _require_finite_positive("SF_moment", SF_moment)
    eta_vane = _require_finite_positive("eta_vane", eta_vane)
    if eta_vane > 1.0:
        raise ValueError("eta_vane cannot exceed 1.0.")
    installed_thrust_factor = _require_finite_positive(
        "installed_thrust_factor", installed_thrust_factor
    )
    if installed_thrust_factor > 1.0:
        raise ValueError("installed_thrust_factor cannot exceed 1.0.")
    max_blockage_fraction = _require_finite_positive(
        "max_blockage_fraction", max_blockage_fraction
    )
    if max_blockage_fraction > 1.0:
        raise ValueError("max_blockage_fraction cannot exceed 1.0.")
    minimum_control_twr = _require_finite_positive("minimum_control_twr", minimum_control_twr)
    g = _require_finite_positive("g", g)
    pitch_disturbance_Nm = _require_finite_positive(
        "pitch_disturbance_Nm", pitch_disturbance_Nm, allow_zero=True
    )
    yaw_disturbance_Nm = _require_finite_positive(
        "yaw_disturbance_Nm", yaw_disturbance_Nm, allow_zero=True
    )

    alpha = rest_to_rest_angular_acceleration(theta_max_deg, t_correct_s)
    delta_rad = math.radians(delta_deg)
    if not 0.0 < delta_deg < 90.0:
        raise ValueError("delta_deg must be between 0 and 90 degrees.")

    effective_thrust = thrust_N * installed_thrust_factor
    A_total = math.pi * (duct_diameter_m / 2.0) ** 2

    M_raw_pitch = I_pitch_kgm2 * alpha + pitch_disturbance_Nm
    M_raw_yaw = I_yaw_kgm2 * alpha + yaw_disturbance_Nm
    M_ctrl_pitch = M_raw_pitch * SF_moment
    M_ctrl_yaw = M_raw_yaw * SF_moment

    if M_ctrl_pitch >= M_ctrl_yaw:
        worst_axis = "pitch"
        I_worst = I_pitch_kgm2
        M_disturbance = pitch_disturbance_Nm
        M_raw = M_raw_pitch
        M_ctrl = M_ctrl_pitch
    else:
        worst_axis = "yaw"
        I_worst = I_yaw_kgm2
        M_disturbance = yaw_disturbance_Nm
        M_raw = M_raw_yaw
        M_ctrl = M_ctrl_yaw

    F_side = M_ctrl / L_arm_m
    A_fin, A_projected, A_fraction = _vane_area_from_force(
        F_side,
        effective_thrust_n=effective_thrust,
        duct_area_m2=A_total,
        deflection_rad=delta_rad,
        effectiveness=eta_vane,
    )
    T_net = _turning_loss_thrust(effective_thrust, A_fraction, delta_rad)
    TWR_net = T_net / (mass_kg * g)
    blockage_feasible = A_fraction <= max_blockage_fraction
    twr_feasible = TWR_net >= minimum_control_twr

    return {
        "model_version": MODEL_VERSION,
        "configuration": "external",
        "mass_kg": mass_kg,
        "d_m": d_m,
        "L_arm_m": L_arm_m,
        "I_pitch_kgm2": I_pitch_kgm2,
        "I_yaw_kgm2": I_yaw_kgm2,
        "theta_max_deg": theta_max_deg,
        "t_correct_s": t_correct_s,
        "thrust_N": thrust_N,
        "duct_diameter_m": duct_diameter_m,
        "delta_deg": delta_deg,
        "SF_moment": SF_moment,
        "eta_vane": eta_vane,
        "pitch_disturbance_Nm": pitch_disturbance_Nm,
        "yaw_disturbance_Nm": yaw_disturbance_Nm,
        "installed_thrust_factor": installed_thrust_factor,
        "effective_thrust_N": effective_thrust,
        "max_blockage_fraction": max_blockage_fraction,
        "minimum_control_twr": minimum_control_twr,

        "I_worst_kgm2": I_worst,
        "worst_axis": worst_axis,
        "M_disturbance_Nm": M_disturbance,
        "alpha_rad_s2": alpha,
        "M_raw_pitch_Nm": M_raw_pitch,
        "M_raw_yaw_Nm": M_raw_yaw,
        "M_ctrl_pitch_Nm": M_ctrl_pitch,
        "M_ctrl_yaw_Nm": M_ctrl_yaw,
        "M_raw_Nm": M_raw,
        "M_ctrl_Nm": M_ctrl,
        "A_total_m2": A_total,

        "F_side_N": F_side,
        "A_intercepted_m2": A_projected,
        "A_projected_m2": A_projected,
        "A_fin_m2": A_fin,
        "A_fraction": A_fraction,
        "T_net_N": T_net,
        "TWR_net": TWR_net,

        "area_feasible": blockage_feasible,
        "blockage_feasible": blockage_feasible,
        "hover_feasible": twr_feasible,
        "twr_feasible": twr_feasible,
        "screening_feasible": blockage_feasible and twr_feasible,
    }


def compute_vane_sizing_internal(
    # Vehicle
    mass_kg: float,
    d_m: float,
    L_arm_m: float,

    # Moments of inertia -- one per controlled movement
    I_pitch_kgm2: float,   # about the pitch axis (transverse)
    I_yaw_kgm2: float,     # about the yaw axis   (transverse)
    I_roll_kgm2: float,    # about the roll axis  (longitudinal / thrust axis)

    # Worst-case tilt scenario (pitch & yaw)
    theta_max_deg: float,
    t_correct_s: float,

    # EDF
    thrust_N: float,
    duct_diameter_m: float,

    # Vane
    delta_deg: float,
    roll_arm_m: float,     # radius at which a vane's tangential force acts

    # Roll authority
    roll_authority_factor: float = 2.0,  # required roll moment = factor * I_roll

    # Sizing mode
    combine_axes: bool = False,  # True = size for simultaneous transverse+roll

    # Safety factors
    SF_moment: float = 1.5,
    eta_vane: float = 0.65,

    g: float = GRAVITY_M_S2,
    roll_correction_angle_deg: float | None = None,
    roll_correction_time_s: float | None = None,
    pitch_disturbance_Nm: float = 0.0,
    yaw_disturbance_Nm: float = 0.0,
    roll_disturbance_Nm: float = 0.0,
    installed_thrust_factor: float = 1.0,
    max_blockage_fraction: float = 1.0,
    minimum_control_twr: float = 1.0,
) -> dict:
    """Size four internal jet vanes for pitch, yaw and roll.

    New configurations should specify a roll correction angle/time.  The old
    ``roll_authority_factor`` is retained only so existing saved YAML files can
    still run; it is interpreted as a roll angular acceleration [rad/s^2].
    """

    mass_kg = _require_finite_positive("mass_kg", mass_kg)
    d_m = _require_finite_positive("d_m", d_m, allow_zero=True)
    L_arm_m = _require_finite_positive("L_arm_m", L_arm_m)
    I_pitch_kgm2 = _require_finite_positive("I_pitch_kgm2", I_pitch_kgm2)
    I_yaw_kgm2 = _require_finite_positive("I_yaw_kgm2", I_yaw_kgm2)
    I_roll_kgm2 = _require_finite_positive("I_roll_kgm2", I_roll_kgm2)
    thrust_N = _require_finite_positive("thrust_N", thrust_N)
    duct_diameter_m = _require_finite_positive("duct_diameter_m", duct_diameter_m)
    roll_arm_m = _require_finite_positive("roll_arm_m", roll_arm_m)
    if roll_arm_m > duct_diameter_m / 2.0:
        raise ValueError("roll_arm_m cannot exceed the duct radius.")
    SF_moment = _require_finite_positive("SF_moment", SF_moment)
    eta_vane = _require_finite_positive("eta_vane", eta_vane)
    if eta_vane > 1.0:
        raise ValueError("eta_vane cannot exceed 1.0.")
    installed_thrust_factor = _require_finite_positive(
        "installed_thrust_factor", installed_thrust_factor
    )
    if installed_thrust_factor > 1.0:
        raise ValueError("installed_thrust_factor cannot exceed 1.0.")
    max_blockage_fraction = _require_finite_positive(
        "max_blockage_fraction", max_blockage_fraction
    )
    if max_blockage_fraction > 1.0:
        raise ValueError("max_blockage_fraction cannot exceed 1.0.")
    minimum_control_twr = _require_finite_positive("minimum_control_twr", minimum_control_twr)
    g = _require_finite_positive("g", g)
    pitch_disturbance_Nm = _require_finite_positive(
        "pitch_disturbance_Nm", pitch_disturbance_Nm, allow_zero=True
    )
    yaw_disturbance_Nm = _require_finite_positive(
        "yaw_disturbance_Nm", yaw_disturbance_Nm, allow_zero=True
    )
    roll_disturbance_Nm = _require_finite_positive(
        "roll_disturbance_Nm", roll_disturbance_Nm, allow_zero=True
    )

    alpha = rest_to_rest_angular_acceleration(theta_max_deg, t_correct_s)
    delta_rad = math.radians(delta_deg)
    if not 0.0 < delta_deg < 90.0:
        raise ValueError("delta_deg must be between 0 and 90 degrees.")

    A_total = math.pi * (duct_diameter_m / 2.0) ** 2
    effective_thrust = thrust_N * installed_thrust_factor

    def force_to_area(F_vane: float) -> tuple[float, float, float]:
        return _vane_area_from_force(
            F_vane,
            effective_thrust_n=effective_thrust,
            duct_area_m2=A_total,
            deflection_rad=delta_rad,
            effectiveness=eta_vane,
        )

    # Free-flight transverse control. Gravity acts through the CoM and creates
    # no attitude moment; trim/disturbance moments are explicit inputs.
    M_raw_pitch = I_pitch_kgm2 * alpha + pitch_disturbance_Nm
    M_ctrl_pitch = M_raw_pitch * SF_moment
    F_vane_pitch = M_ctrl_pitch / (2.0 * L_arm_m)        # opposing pair shares

    M_raw_yaw = I_yaw_kgm2 * alpha + yaw_disturbance_Nm
    M_ctrl_yaw = M_raw_yaw * SF_moment
    F_vane_yaw = M_ctrl_yaw / (2.0 * L_arm_m)            # opposing pair shares

    if (roll_correction_angle_deg is None) != (roll_correction_time_s is None):
        raise ValueError("roll correction angle and time must be supplied together.")
    if roll_correction_angle_deg is not None:
        alpha_roll = rest_to_rest_angular_acceleration(
            roll_correction_angle_deg, float(roll_correction_time_s)
        )
        roll_requirement_mode = "rest-to-rest"
        roll_angle_in_t_deg = float(roll_correction_angle_deg)
    else:
        alpha_roll = _require_finite_positive("roll_authority_factor", roll_authority_factor)
        roll_requirement_mode = "legacy angular-acceleration input"
        roll_angle_in_t_deg = math.degrees(0.5 * alpha_roll * t_correct_s**2)

    M_roll_raw = I_roll_kgm2 * alpha_roll + roll_disturbance_Nm
    M_roll = M_roll_raw * SF_moment
    F_vane_roll = M_roll / (4.0 * roll_arm_m)            # 4 vanes share the couple

    A_fin_pitch, A_proj_pitch, _ = force_to_area(F_vane_pitch)
    A_fin_yaw, A_proj_yaw, _ = force_to_area(F_vane_yaw)
    A_fin_roll, A_proj_roll, _ = force_to_area(F_vane_roll)

    # All four vanes are identical, so size to the largest per-vane force any
    # single vane must produce.
    if combine_axes:
        # A transverse-pair vane must make its transverse force AND its share
        # of the roll couple at once; both act tangentially, so they add.
        if F_vane_pitch >= F_vane_yaw:
            F_vane_gov, governing_movement = F_vane_pitch + F_vane_roll, "pitch+roll"
        else:
            F_vane_gov, governing_movement = F_vane_yaw + F_vane_roll, "yaw+roll"
    else:
        demands = {"pitch": F_vane_pitch, "yaw": F_vane_yaw, "roll": F_vane_roll}
        governing_movement = max(demands, key=demands.get)
        F_vane_gov = demands[governing_movement]

    A_fin_gov, A_proj_gov, _ = force_to_area(F_vane_gov)

    # Axial thrust loss. The vanes sit 90 degrees apart, so a transverse axis is
    # served by ONE opposing pair; only a roll uses all four. The plume area a
    # vane intercepts scales with the force it makes in that manoeuvre, not with
    # how big the (identical) vane is.
    A_proj_total_pitch = 2.0 * A_proj_pitch              # 0/180 pair active
    A_proj_total_yaw = 2.0 * A_proj_yaw                  # 90/270 pair active
    A_proj_total_roll = 4.0 * A_proj_roll                # all four at roll force

    if combine_axes:
        # Exact signed pair allocation: one vane adds roll to the transverse
        # demand and its opposite vane subtracts it.  The orthogonal pair
        # supplies roll only.  This avoids double-counting the roll demand.
        F_trans = max(F_vane_pitch, F_vane_yaw)
        simultaneous_force_sum = (
            F_trans + F_vane_roll
            + abs(F_trans - F_vane_roll)
            + 2.0 * F_vane_roll
        )
        _, A_proj_total_worst, _ = force_to_area(simultaneous_force_sum)
    else:
        A_proj_total_worst = max(
            A_proj_total_pitch, A_proj_total_yaw, A_proj_total_roll
        )

    A_frac_pitch = A_proj_total_pitch / A_total
    A_frac_yaw = A_proj_total_yaw / A_total
    A_frac_roll = A_proj_total_roll / A_total
    A_frac_worst = A_proj_total_worst / A_total

    T_net_pitch = _turning_loss_thrust(effective_thrust, A_frac_pitch, delta_rad)
    T_net_yaw = _turning_loss_thrust(effective_thrust, A_frac_yaw, delta_rad)
    T_net_roll = _turning_loss_thrust(effective_thrust, A_frac_roll, delta_rad)
    T_net_worst = _turning_loss_thrust(effective_thrust, A_frac_worst, delta_rad)
    TWR_net = T_net_worst / (mass_kg * g)
    blockage_feasible = A_frac_worst <= max_blockage_fraction
    twr_feasible = TWR_net >= minimum_control_twr

    return {
        "model_version": MODEL_VERSION,
        "configuration": "internal",
        "mass_kg": mass_kg,
        "d_m": d_m,
        "L_arm_m": L_arm_m,
        "I_pitch_kgm2": I_pitch_kgm2,
        "I_yaw_kgm2": I_yaw_kgm2,
        "I_roll_kgm2": I_roll_kgm2,
        "theta_max_deg": theta_max_deg,
        "t_correct_s": t_correct_s,
        "thrust_N": thrust_N,
        "duct_diameter_m": duct_diameter_m,
        "delta_deg": delta_deg,
        "roll_arm_m": roll_arm_m,
        "roll_authority_factor": roll_authority_factor,
        "combine_axes": combine_axes,
        "SF_moment": SF_moment,
        "eta_vane": eta_vane,
        "pitch_disturbance_Nm": pitch_disturbance_Nm,
        "yaw_disturbance_Nm": yaw_disturbance_Nm,
        "roll_disturbance_Nm": roll_disturbance_Nm,
        "installed_thrust_factor": installed_thrust_factor,
        "effective_thrust_N": effective_thrust,
        "max_blockage_fraction": max_blockage_fraction,
        "minimum_control_twr": minimum_control_twr,
        "roll_correction_angle_deg": roll_correction_angle_deg,
        "roll_correction_time_s": roll_correction_time_s,

        "A_total_m2": A_total,
        "alpha_rad_s2": alpha,

        "M_raw_pitch_Nm": M_raw_pitch,
        "M_ctrl_pitch_Nm": M_ctrl_pitch,
        "F_vane_pitch_N": F_vane_pitch,
        "A_fin_pitch_m2": A_fin_pitch,

        "M_raw_yaw_Nm": M_raw_yaw,
        "M_ctrl_yaw_Nm": M_ctrl_yaw,
        "F_vane_yaw_N": F_vane_yaw,
        "A_fin_yaw_m2": A_fin_yaw,

        "roll_requirement_mode": roll_requirement_mode,
        "M_roll_raw_Nm": M_roll_raw,
        "M_roll_Nm": M_roll,
        "alpha_roll_rad_s2": alpha_roll,
        "roll_angle_in_t_deg": roll_angle_in_t_deg,
        "F_vane_roll_N": F_vane_roll,
        "A_fin_roll_m2": A_fin_roll,

        "governing_movement": governing_movement,
        "F_vane_gov_N": F_vane_gov,
        "A_intercepted_m2": A_proj_gov,
        "A_projected_m2": A_proj_gov,
        "A_fin_m2": A_fin_gov,

        "A_frac_pitch": A_frac_pitch,
        "A_frac_yaw": A_frac_yaw,
        "A_frac_roll": A_frac_roll,
        "A_frac_worst": A_frac_worst,
        "T_net_pitch_N": T_net_pitch,
        "T_net_yaw_N": T_net_yaw,
        "T_net_roll_N": T_net_roll,
        "T_net_N": T_net_worst,
        "TWR_net": TWR_net,

        "area_feasible": blockage_feasible,
        "blockage_feasible": blockage_feasible,
        "hover_feasible": twr_feasible,
        "twr_feasible": twr_feasible,
        "screening_feasible": blockage_feasible and twr_feasible,
    }


def _check(ok: bool, message_ok: str, message_fail: str) -> str:
    return f"  {'✓' if ok else '✗'}  {message_ok if ok else message_fail}"


def format_report_external(r: dict) -> str:
    """Render the external three-vane sizing report."""

    separator = "=" * 62
    lines = [
        separator,
        "  EDF VTOL ROCKET — EXTERNAL 3-VANE SIZING REPORT",
        "  free-flight pitch + yaw control",
        separator,
        "",
        "── INPUTS ──────────────────────────────────────────────────",
        f"  Vehicle mass              : {r['mass_kg']:.3f} kg",
        f"  CoM to gimbal reference   : {r['d_m']:.3f} m  (not a gravity arm)",
        f"  Vane to CoM (L_arm)       : {r['L_arm_m']:.3f} m",
        f"  I about PITCH axis        : {r['I_pitch_kgm2']:.4f} kg·m²",
        f"  I about YAW axis          : {r['I_yaw_kgm2']:.4f} kg·m²",
        f"  Correction angle          : {r['theta_max_deg']:.1f} °",
        f"  Rest-to-rest time         : {r['t_correct_s']:.2f} s",
        f"  Pitch disturbance moment  : {r['pitch_disturbance_Nm']:.4f} N·m",
        f"  Yaw disturbance moment    : {r['yaw_disturbance_Nm']:.4f} N·m",
        f"  Bench/static thrust       : {r['thrust_N']:.2f} N",
        f"  Installed thrust factor   : {r['installed_thrust_factor']:.3f}",
        f"  Effective thrust          : {r['effective_thrust_N']:.2f} N",
        f"  EDF duct diameter         : {r['duct_diameter_m'] * 1000:.1f} mm",
        f"  Vane deflection angle (δ) : {r['delta_deg']:.1f} °",
        f"  Moment safety factor      : {r['SF_moment']:.2f}×",
        f"  Vane effectiveness (η)    : {r['eta_vane']:.2f}",
        "",
        "── FREE-FLIGHT CONTROL REQUIREMENT ───────────────────────────",
        "  Gravity moment about CoM  : 0 N·m (free rigid body)",
        f"  Peak angular accel.       : {r['alpha_rad_s2']:.4f} rad/s²  (rest-to-rest)",
        f"  Worst controlled axis     : {r['worst_axis'].upper()}",
        f"  Applied disturbance       : {r['M_disturbance_Nm']:.4f} N·m",
        f"  Raw required moment       : {r['M_raw_Nm']:.4f} N·m",
        f"  Design moment (w/ SF)     : {r['M_ctrl_Nm']:.4f} N·m",
        "",
        "── OUTPUTS ─────────────────────────────────────────────────",
        f"  Required side force       : {r['F_side_N']:.4f} N",
        f"  Physical vane planform    : {r['A_fin_m2']:.6f} m²",
        f"  Projected blockage area   : {r['A_projected_m2']:.6f} m²",
        f"  Projected duct fraction   : {r['A_fraction'] * 100:.1f} %",
        f"  Ideal-loss axial thrust   : {r['T_net_N']:.3f} N",
        f"  Ideal-loss control TWR    : {r['TWR_net']:.3f}",
        "",
        "── SCREENING CHECKS ─────────────────────────────────────────",
        _check(
            r["blockage_feasible"],
            f"Projected blockage {r['A_fraction'] * 100:.1f}% ≤ limit {r['max_blockage_fraction'] * 100:.1f}%",
            f"Projected blockage {r['A_fraction'] * 100:.1f}% exceeds limit {r['max_blockage_fraction'] * 100:.1f}%",
        ),
        _check(
            r["twr_feasible"],
            f"Control TWR {r['TWR_net']:.3f} ≥ required {r['minimum_control_twr']:.3f}",
            f"Control TWR {r['TWR_net']:.3f} < required {r['minimum_control_twr']:.3f}",
        ),
        "",
        "  NOTE: vane effectiveness and turning loss are screening models;",
        "        validate with measured jet-vane force data or CFD.",
        separator,
    ]
    return "\n".join(lines)


def format_report_internal(r: dict) -> str:
    """Render the internal four-vane sizing report."""

    separator = "=" * 62
    mode = (
        "SIMULTANEOUS (transverse + roll summed)"
        if r["combine_axes"]
        else "WORST SINGLE movement"
    )
    lines = [
        separator,
        "  EDF VTOL ROCKET — INTERNAL 4-VANE SIZING REPORT",
        "  free-flight pitch + yaw + roll control",
        separator,
        "",
        "── INPUTS ──────────────────────────────────────────────────",
        f"  Vehicle mass              : {r['mass_kg']:.3f} kg",
        f"  CoM to gimbal reference   : {r['d_m']:.3f} m  (not a gravity arm)",
        f"  Vane to CoM (L_arm)       : {r['L_arm_m']:.3f} m  (pitch/yaw arm)",
        f"  I about PITCH axis        : {r['I_pitch_kgm2']:.4f} kg·m²  → pitch",
        f"  I about YAW axis          : {r['I_yaw_kgm2']:.4f} kg·m²  → yaw",
        f"  I about ROLL axis         : {r['I_roll_kgm2']:.4f} kg·m²  → roll",
        f"  Pitch/yaw correction      : {r['theta_max_deg']:.1f} ° in {r['t_correct_s']:.2f} s",
        f"  Pitch/Yaw disturbances    : {r['pitch_disturbance_Nm']:.4f} / {r['yaw_disturbance_Nm']:.4f} N·m",
        f"  Roll disturbance          : {r['roll_disturbance_Nm']:.4f} N·m",
        f"  Bench/static thrust       : {r['thrust_N']:.2f} N",
        f"  Installed thrust factor   : {r['installed_thrust_factor']:.3f}",
        f"  Effective thrust          : {r['effective_thrust_N']:.2f} N",
        f"  EDF duct diameter         : {r['duct_diameter_m'] * 1000:.1f} mm",
        f"  Vane deflection angle (δ) : {r['delta_deg']:.1f} °",
        f"  Roll moment arm           : {r['roll_arm_m'] * 1000:.1f} mm",
        f"  Roll requirement mode     : {r['roll_requirement_mode']}",
        f"  Moment safety factor      : {r['SF_moment']:.2f}×  (all axes)",
        f"  Vane effectiveness (η)    : {r['eta_vane']:.2f}",
        "",
        "── PITCH  (opposing pair, same direction) ──────────────────",
        "  Gravity moment about CoM  : 0 N·m",
        f"  Peak angular accel.       : {r['alpha_rad_s2']:.4f} rad/s²",
        f"  Raw required moment       : {r['M_raw_pitch_Nm']:.4f} N·m",
        f"  Design moment (w/ SF)     : {r['M_ctrl_pitch_Nm']:.4f} N·m",
        f"  Force per vane (÷2)       : {r['F_vane_pitch_N']:.4f} N",
        f"  Vane area per vane        : {r['A_fin_pitch_m2']:.6f} m²",
        "",
        "── YAW  (opposing pair, same direction) ────────────────────",
        f"  Raw required moment       : {r['M_raw_yaw_Nm']:.4f} N·m",
        f"  Design moment (w/ SF)     : {r['M_ctrl_yaw_Nm']:.4f} N·m",
        f"  Force per vane (÷2)       : {r['F_vane_yaw_N']:.4f} N",
        f"  Vane area per vane        : {r['A_fin_yaw_m2']:.6f} m²",
        "",
        "── ROLL  (all 4 vanes, opposing directions) ────────────────",
        f"  Peak roll ang. accel.     : {r['alpha_roll_rad_s2']:.4f} rad/s²",
        f"  Raw required roll moment  : {r['M_roll_raw_Nm']:.4f} N·m",
        f"  Design roll moment        : {r['M_roll_Nm']:.4f} N·m",
        f"  Force per vane (÷4)       : {r['F_vane_roll_N']:.4f} N",
        f"  Vane area per vane        : {r['A_fin_roll_m2']:.6f} m²",
        "",
        "── GOVERNING VANE (all 4 identical) ────────────────────────",
        f"  Sizing mode               : {mode}",
        f"  Driving movement          : {r['governing_movement'].upper()}",
        f"  Governing force per vane  : {r['F_vane_gov_N']:.4f} N",
        f"  Physical vane planform    : {r['A_fin_m2']:.6f} m²",
        f"  Projected area (gov vane) : {r['A_projected_m2']:.6f} m²",
        f"  EDF exit area             : {r['A_total_m2']:.6f} m²",
        "",
        "── AXIAL THRUST LOSS ───────────────────────────────────────",
        f"  Pitch (2 vanes)           : {r['A_frac_pitch'] * 100:.1f}% projected → T_net {r['T_net_pitch_N']:.3f} N",
        f"  Yaw   (2 vanes)           : {r['A_frac_yaw'] * 100:.1f}% projected → T_net {r['T_net_yaw_N']:.3f} N",
        f"  Roll  (4 vanes)           : {r['A_frac_roll'] * 100:.1f}% projected → T_net {r['T_net_roll_N']:.3f} N",
        f"  Worst case                : {r['A_frac_worst'] * 100:.1f}% projected → T_net {r['T_net_N']:.3f} N",
        f"  Net TWR (worst case)      : {r['TWR_net']:.3f}",
        "",
        "── SCREENING CHECKS ─────────────────────────────────────────",
        _check(
            r["blockage_feasible"],
            f"Projected blockage {r['A_frac_worst'] * 100:.1f}% ≤ limit {r['max_blockage_fraction'] * 100:.1f}%",
            f"Projected blockage {r['A_frac_worst'] * 100:.1f}% exceeds limit {r['max_blockage_fraction'] * 100:.1f}%",
        ),
        _check(
            r["twr_feasible"],
            f"Control TWR {r['TWR_net']:.3f} ≥ required {r['minimum_control_twr']:.3f}",
            f"Control TWR {r['TWR_net']:.3f} < required {r['minimum_control_twr']:.3f}",
        ),
        "",
        "  NOTE: vane effectiveness and turning loss are screening models;",
        "        validate with measured jet-vane force data or CFD.",
        separator,
    ]
    return "\n".join(lines)


def format_report(result: dict) -> str:
    """Render the report matching the configuration the result came from."""

    if result["configuration"] == "internal":
        return format_report_internal(result)
    return format_report_external(result)


def thrust_from_config(config: dict[str, Any]) -> float:
    """Return the EDF thrust in newtons, accepting newtons or grams-force."""

    propulsion = config["propulsion"]
    has_n = propulsion.get("thrust_n") is not None
    has_gf = propulsion.get("thrust_gf") is not None
    if has_n and has_gf:
        raise ValueError("propulsion must define only one of thrust_n or thrust_gf.")
    if has_n:
        return float(propulsion["thrust_n"])
    if has_gf:
        return float(propulsion["thrust_gf"]) * GRAVITY_M_S2 / 1000.0
    raise ValueError("propulsion needs either thrust_n or thrust_gf.")


def run_sizing(config: dict[str, Any]) -> dict:
    """Run the configured vane sizing model."""

    vehicle = config["vehicle"]
    inertia = config["inertia"]
    scenario = config["scenario"]
    propulsion = config["propulsion"]
    vane = config["vane"]
    margins = config["margins"]
    thrust_n = thrust_from_config(config)

    if str(config["configuration"]) == "internal":
        roll_angle = scenario.get("roll_correction_angle_deg")
        roll_time = scenario.get("roll_correction_time_s")
        return compute_vane_sizing_internal(
            mass_kg=float(vehicle["mass_kg"]),
            d_m=float(vehicle["com_to_gimbal_m"]),
            L_arm_m=float(vehicle["vane_arm_m"]),
            I_pitch_kgm2=float(inertia["pitch_kg_m2"]),
            I_yaw_kgm2=float(inertia["yaw_kg_m2"]),
            I_roll_kgm2=float(inertia["roll_kg_m2"]),
            theta_max_deg=float(scenario["maximum_tilt_deg"]),
            t_correct_s=float(scenario["correction_time_s"]),
            thrust_N=thrust_n,
            duct_diameter_m=float(propulsion["duct_diameter_m"]),
            delta_deg=float(vane["deflection_deg"]),
            roll_arm_m=float(vane["roll_arm_m"]),
            roll_authority_factor=float(margins.get("roll_authority_factor", 2.0)),
            combine_axes=bool(margins.get("combine_axes", False)),
            SF_moment=float(margins["moment_safety_factor"]),
            eta_vane=float(vane["efficiency"]),
            roll_correction_angle_deg=None if roll_angle is None else float(roll_angle),
            roll_correction_time_s=None if roll_time is None else float(roll_time),
            pitch_disturbance_Nm=float(scenario.get("pitch_disturbance_moment_nm", 0.0)),
            yaw_disturbance_Nm=float(scenario.get("yaw_disturbance_moment_nm", 0.0)),
            roll_disturbance_Nm=float(scenario.get("roll_disturbance_moment_nm", 0.0)),
            installed_thrust_factor=float(propulsion.get("installed_thrust_factor", 1.0)),
            max_blockage_fraction=float(margins.get("maximum_projected_blockage_fraction", 1.0)),
            minimum_control_twr=float(margins.get("minimum_control_twr", 1.0)),
        )
    return compute_vane_sizing_external(
        mass_kg=float(vehicle["mass_kg"]),
        d_m=float(vehicle["com_to_gimbal_m"]),
        L_arm_m=float(vehicle["vane_arm_m"]),
        I_pitch_kgm2=float(inertia["pitch_kg_m2"]),
        I_yaw_kgm2=float(inertia["yaw_kg_m2"]),
        theta_max_deg=float(scenario["maximum_tilt_deg"]),
        t_correct_s=float(scenario["correction_time_s"]),
        thrust_N=thrust_n,
        duct_diameter_m=float(propulsion["duct_diameter_m"]),
        delta_deg=float(vane["deflection_deg"]),
        SF_moment=float(margins["moment_safety_factor"]),
        eta_vane=float(vane["efficiency"]),
        pitch_disturbance_Nm=float(scenario.get("pitch_disturbance_moment_nm", 0.0)),
        yaw_disturbance_Nm=float(scenario.get("yaw_disturbance_moment_nm", 0.0)),
        installed_thrust_factor=float(propulsion.get("installed_thrust_factor", 1.0)),
        max_blockage_fraction=float(margins.get("maximum_projected_blockage_fraction", 1.0)),
        minimum_control_twr=float(margins.get("minimum_control_twr", 1.0)),
    )


def _positive(name: str, value: Any, *, allow_zero: bool = False) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number.")
    if allow_zero and number < 0.0:
        raise ValueError(f"{name} cannot be negative.")
    if not allow_zero and number <= 0.0:
        raise ValueError(f"{name} must be greater than zero.")
    return number


def load_config(path: Path) -> dict[str, Any]:
    """Load and validate a TVC vane sizing YAML configuration."""

    config = load_tool_config(path, "tvc_sizing")
    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a mapping.")
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    """Validate the configuration for the selected vane arrangement."""

    if "model_version" in config and int(config["model_version"]) != MODEL_VERSION:
        raise ValueError(f"Unsupported TVC model_version {config['model_version']!r}; expected {MODEL_VERSION}.")
    if str(config.get("configuration", "")) not in CONFIGURATIONS:
        raise ValueError(f"configuration must be one of {CONFIGURATIONS}.")
    for section in ("vehicle", "inertia", "scenario", "propulsion", "vane", "margins", "outputs"):
        if section not in config or not isinstance(config[section], dict):
            raise ValueError(f"Missing configuration section: {section}")

    vehicle = config["vehicle"]
    _positive("vehicle.mass_kg", vehicle["mass_kg"])
    _positive("vehicle.com_to_gimbal_m", vehicle["com_to_gimbal_m"], allow_zero=True)
    _positive("vehicle.vane_arm_m", vehicle["vane_arm_m"])

    inertia = config["inertia"]
    _positive("inertia.pitch_kg_m2", inertia["pitch_kg_m2"])
    _positive("inertia.yaw_kg_m2", inertia["yaw_kg_m2"])
    if str(config["configuration"]) == "internal":
        _positive("inertia.roll_kg_m2", inertia["roll_kg_m2"])

    scenario = config["scenario"]
    tilt = _positive("scenario.maximum_tilt_deg", scenario["maximum_tilt_deg"], allow_zero=True)
    if tilt >= 90.0:
        raise ValueError("scenario.maximum_tilt_deg must be below 90 degrees.")
    _positive("scenario.correction_time_s", scenario["correction_time_s"])
    for key in (
        "pitch_disturbance_moment_nm",
        "yaw_disturbance_moment_nm",
        "roll_disturbance_moment_nm",
    ):
        if key in scenario:
            _positive(f"scenario.{key}", scenario[key], allow_zero=True)

    roll_angle = scenario.get("roll_correction_angle_deg")
    roll_time = scenario.get("roll_correction_time_s")
    if (roll_angle is None) != (roll_time is None):
        raise ValueError("scenario roll correction angle and time must be supplied together.")
    if str(config["configuration"]) == "internal" and roll_angle is not None:
        _positive("scenario.roll_correction_angle_deg", roll_angle, allow_zero=True)
        _positive("scenario.roll_correction_time_s", roll_time)

    _positive("propulsion.duct_diameter_m", config["propulsion"]["duct_diameter_m"])
    _positive("propulsion thrust", thrust_from_config(config))
    installed_factor = _positive(
        "propulsion.installed_thrust_factor",
        config["propulsion"].get("installed_thrust_factor", 1.0),
    )
    if installed_factor > 1.0:
        raise ValueError("propulsion.installed_thrust_factor cannot exceed 1.0.")

    vane = config["vane"]
    deflection = _positive("vane.deflection_deg", vane["deflection_deg"])
    if deflection >= 90.0:
        raise ValueError("vane.deflection_deg must be below 90 degrees.")
    efficiency = _positive("vane.efficiency", vane["efficiency"])
    if efficiency > 1.0:
        raise ValueError("vane.efficiency cannot exceed 1.0.")
    if str(config["configuration"]) == "internal":
        roll_arm = _positive("vane.roll_arm_m", vane["roll_arm_m"])
        if roll_arm > float(config["propulsion"]["duct_diameter_m"]) / 2.0:
            raise ValueError("vane.roll_arm_m cannot exceed the duct radius.")

    margins = config["margins"]
    _positive("margins.moment_safety_factor", margins["moment_safety_factor"])
    if "combine_axes" in margins and not isinstance(margins["combine_axes"], bool):
        raise ValueError("margins.combine_axes must be true or false.")
    if str(config["configuration"]) == "internal" and roll_angle is None:
        _positive("margins.roll_authority_factor", margins.get("roll_authority_factor", 2.0))
    blockage = _positive(
        "margins.maximum_projected_blockage_fraction",
        margins.get("maximum_projected_blockage_fraction", 1.0),
    )
    if blockage > 1.0:
        raise ValueError("margins.maximum_projected_blockage_fraction cannot exceed 1.0.")
    _positive("margins.minimum_control_twr", margins.get("minimum_control_twr", 1.0))

    if "directory" not in config["outputs"]:
        raise ValueError("outputs.directory is required.")
    if not isinstance(config["outputs"]["directory"], str) or not config["outputs"]["directory"].strip():
        raise ValueError("outputs.directory must be a non-empty path string.")


def _default_config_path() -> Path:
    return CONFIG_ROOT / "tvc_sizing_baseline.yaml"


def resolve_output_directory(config: dict[str, Any], config_path: Path) -> Path:
    """Resolve the configured output directory relative to the package root."""

    return resolve_output_path(config["outputs"]["directory"], config_path)


def write_result_files(result: dict[str, Any], output_directory: Path) -> dict[str, Path]:
    """Write the human-readable report and machine-readable result JSON."""

    output_directory.mkdir(parents=True, exist_ok=True)
    report_path = output_directory / "tvc_sizing_report.txt"
    json_path = output_directory / "tvc_sizing_results.json"
    report_path.write_text(format_report(result) + "\n", encoding="utf-8")
    json_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {"report": report_path, "json": json_path}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Project PRISM thrust-vectoring vane sizing model."
    )
    parser.add_argument("--config", type=Path, default=_default_config_path())
    parser.add_argument(
        "--configuration",
        choices=CONFIGURATIONS,
        default=None,
        help="override the vane arrangement in the configuration file",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config_path = args.config.resolve()
    config = load_config(config_path)
    if args.configuration is not None:
        config["configuration"] = args.configuration
        validate_config(config)

    result = run_sizing(config)
    report = format_report(result)

    output_directory = resolve_output_directory(config, config_path)
    write_result_files(result, output_directory)
    print_report(report)
    print(f"Results: {output_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

