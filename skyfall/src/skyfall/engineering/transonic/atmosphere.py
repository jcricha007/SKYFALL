"""Standard ISA atmosphere (troposphere + lower stratosphere)."""

import math
from dataclasses import dataclass

from . import constants as c


@dataclass(frozen=True)
class Atmosphere:
    altitude_m: float
    temperature_k: float
    pressure_pa: float
    density_kg_m3: float
    speed_of_sound_m_s: float

    def flight_speed(self, mach: float) -> float:
        """V = M · a"""
        return mach * self.speed_of_sound_m_s

    def dynamic_pressure(self, mach: float) -> float:
        """q = ½ρV² = 0.7·p·M² (identical for γ = 1.4)."""
        return 0.5 * c.GAMMA_AIR * self.pressure_pa * mach * mach


def isa(altitude_m: float) -> Atmosphere:
    """ISA temperature, pressure, density and speed of sound at altitude."""
    if altitude_m < 0:
        raise ValueError(f"altitude {altitude_m} m is below sea level; not supported")
    if altitude_m <= c.TROPOPAUSE_ALT_M:
        t = c.T_SL - c.LAPSE_RATE * altitude_m
        p = c.P_SL * (t / c.T_SL) ** (c.G0 / (c.LAPSE_RATE * c.R_AIR))
    else:
        t = c.T_TROPOPAUSE
        p_trop = c.P_SL * (t / c.T_SL) ** (c.G0 / (c.LAPSE_RATE * c.R_AIR))
        p = p_trop * math.exp(
            -c.G0 * (altitude_m - c.TROPOPAUSE_ALT_M) / (c.R_AIR * t)
        )
    rho = p / (c.R_AIR * t)
    a = math.sqrt(c.GAMMA_AIR * c.R_AIR * t)
    return Atmosphere(altitude_m, t, p, rho, a)

