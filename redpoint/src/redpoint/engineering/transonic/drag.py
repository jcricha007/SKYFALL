"""Drag from user-supplied CFD results, plus the transonic drag-rise shape.

The user always supplies CFD drag — either C_D·A directly, or C_D with its
reference area.  The tool never estimates C_D.  A +12% CFD-to-flight adder
(roughness, excrescences, trim) is applied in the background and reported.

The user's C_D·A is the PEAK over M 0.90–1.05.  For sprint integration,
C_D·A(M) follows a standard transonic shape built from named constants in
constants.py:

    - flat subsonic plateau at DRAG_SUBSONIC_FRACTION of peak below M 0.85
    - smooth cosine ramp to 100% of peak across M 0.85–1.00
    - hold at peak to M 1.05
    - cosine ease down to DRAG_POST_PEAK_FRACTION of peak by M 1.10
"""

import math
from dataclasses import dataclass

from . import constants as c
from .atmosphere import Atmosphere


@dataclass(frozen=True)
class DragModel:
    cda_cfd_m2: float     # user-entered peak C_D·A from CFD, m²

    @property
    def cda_flight_m2(self) -> float:
        """Peak C_D·A with the +12% CFD-to-flight adder applied."""
        return self.cda_cfd_m2 * c.CFD_TO_FLIGHT_ADDER

    def cda_at_mach(self, mach: float) -> float:
        """C_D·A (flight, m²) at a given Mach via the transonic shape."""
        return self.cda_flight_m2 * drag_shape_fraction(mach)

    def force(self, atm: Atmosphere, mach: float) -> float:
        """F_drag = q · C_D·A(M), newtons."""
        return atm.dynamic_pressure(mach) * self.cda_at_mach(mach)


def drag_shape_fraction(mach: float) -> float:
    """Fraction of peak C_D·A at a given Mach (the transonic drag-rise shape)."""
    if mach < c.DRAG_M_SUBSONIC_END:
        return c.DRAG_SUBSONIC_FRACTION
    if mach < c.DRAG_M_PEAK_START:
        # cosine ramp from the subsonic plateau up to 100% of peak
        x = (mach - c.DRAG_M_SUBSONIC_END) / (c.DRAG_M_PEAK_START - c.DRAG_M_SUBSONIC_END)
        ramp = 0.5 * (1.0 - math.cos(math.pi * x))
        return c.DRAG_SUBSONIC_FRACTION + (1.0 - c.DRAG_SUBSONIC_FRACTION) * ramp
    if mach <= c.DRAG_M_PEAK_END:
        return 1.0
    if mach < c.DRAG_M_DECAY_END:
        # cosine ease from peak down to the post-peak level
        x = (mach - c.DRAG_M_PEAK_END) / (c.DRAG_M_DECAY_END - c.DRAG_M_PEAK_END)
        ease = 0.5 * (1.0 - math.cos(math.pi * x))
        return 1.0 - (1.0 - c.DRAG_POST_PEAK_FRACTION) * ease
    return c.DRAG_POST_PEAK_FRACTION

