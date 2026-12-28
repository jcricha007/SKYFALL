"""International Standard Atmosphere utilities for Project PRISM.

The implementation covers geometric altitudes from 0 to 20 km. That range
includes the initial altitude sweep in PRISM-TS-001 and avoids silently
extrapolating the simple two-layer model beyond its intended use.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

# ISA / ideal-gas constants in SI units.
SEA_LEVEL_TEMPERATURE_K = 288.15
SEA_LEVEL_PRESSURE_PA = 101_325.0
SEA_LEVEL_DENSITY_KG_M3 = 1.225
TROPOPAUSE_ALTITUDE_M = 11_000.0
TROPOSPHERIC_LAPSE_RATE_K_M = -0.0065
STANDARD_GRAVITY_M_S2 = 9.80665
AIR_GAS_CONSTANT_J_KG_K = 287.05287
AIR_SPECIFIC_HEAT_RATIO = 1.4
MAX_MODEL_ALTITUDE_M = 20_000.0


@dataclass(frozen=True)
class AtmosphereState:
    """Atmospheric properties at one geometric altitude."""

    altitude_m: float
    temperature_k: float
    pressure_pa: float
    density_kg_m3: float
    speed_of_sound_m_s: float


def _validate_altitude(altitude_m: float) -> float:
    altitude = float(altitude_m)
    if not math.isfinite(altitude):
        raise ValueError("Altitude must be finite.")
    if altitude < 0.0 or altitude > MAX_MODEL_ALTITUDE_M:
        raise ValueError(
            f"Altitude must be between 0 and {MAX_MODEL_ALTITUDE_M:.0f} m "
            "for this atmosphere model."
        )
    return altitude


def standard_atmosphere(altitude_m: float) -> AtmosphereState:
    """Return ISA temperature, pressure, density, and speed of sound.

    Parameters
    ----------
    altitude_m:
        Geometric altitude in metres, valid from 0 through 20,000 m.

    Notes
    -----
    The model uses a linear-temperature troposphere through 11 km and an
    isothermal lower-stratosphere layer from 11 to 20 km.
    """

    altitude = _validate_altitude(altitude_m)

    if altitude <= TROPOPAUSE_ALTITUDE_M:
        temperature = (
            SEA_LEVEL_TEMPERATURE_K
            + TROPOSPHERIC_LAPSE_RATE_K_M * altitude
        )
        exponent = -STANDARD_GRAVITY_M_S2 / (
            TROPOSPHERIC_LAPSE_RATE_K_M * AIR_GAS_CONSTANT_J_KG_K
        )
        pressure = SEA_LEVEL_PRESSURE_PA * (
            temperature / SEA_LEVEL_TEMPERATURE_K
        ) ** exponent
    else:
        tropopause_temperature = (
            SEA_LEVEL_TEMPERATURE_K
            + TROPOSPHERIC_LAPSE_RATE_K_M * TROPOPAUSE_ALTITUDE_M
        )
        exponent = -STANDARD_GRAVITY_M_S2 / (
            TROPOSPHERIC_LAPSE_RATE_K_M * AIR_GAS_CONSTANT_J_KG_K
        )
        tropopause_pressure = SEA_LEVEL_PRESSURE_PA * (
            tropopause_temperature / SEA_LEVEL_TEMPERATURE_K
        ) ** exponent
        temperature = tropopause_temperature
        pressure = tropopause_pressure * math.exp(
            -STANDARD_GRAVITY_M_S2
            * (altitude - TROPOPAUSE_ALTITUDE_M)
            / (AIR_GAS_CONSTANT_J_KG_K * temperature)
        )

    density = pressure / (AIR_GAS_CONSTANT_J_KG_K * temperature)
    speed_of_sound = math.sqrt(
        AIR_SPECIFIC_HEAT_RATIO * AIR_GAS_CONSTANT_J_KG_K * temperature
    )

    return AtmosphereState(
        altitude_m=altitude,
        temperature_k=temperature,
        pressure_pa=pressure,
        density_kg_m3=density,
        speed_of_sound_m_s=speed_of_sound,
    )

