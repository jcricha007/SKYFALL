"""Wire compatibility with the repository's Unreal overlay; SI / NED / radians."""
from dataclasses import dataclass, asdict
import math
import struct

POSE = struct.Struct("<12fi")
# Private worker -> recorder message. Never sent to Unreal or saved as a pose.
STREAM_END = struct.Struct("<4s16sf")
PHASES = ("HOLD", "RAMP", "FLIGHT", "CRASHED")


@dataclass(frozen=True)
class Pose:
    t: float
    north: float
    east: float
    down: float
    roll: float
    pitch: float
    yaw: float
    airspeed: float
    aileron: float
    elevator: float
    rudder: float
    throttle: float
    phase: int

    @classmethod
    def decode(cls, packet):
        if len(packet) != POSE.size: raise ValueError("Expected a 52-byte Unreal pose")
        values = POSE.unpack(packet)
        if not all(math.isfinite(v) for v in values[:-1]): raise ValueError("Nonfinite pose")
        if values[-1] not in range(4) or values[0] < 0: raise ValueError("Invalid pose phase/time")
        return cls(*values)

    def encode(self): return POSE.pack(*asdict(self).values())
    def dict(self): return asdict(self)


def servo_packet(data):
    """Reject bad rates/lengths before entering the legacy integration step."""
    if len(data) < 8: raise ValueError("Truncated servo header")
    magic, rate, frame = struct.unpack_from("<HHI", data)
    channels = {18458: 16, 29569: 32}.get(magic)
    if channels is None or not 1 <= rate <= 2000 or len(data) != 8 + channels * 2:
        raise ValueError("Invalid ArduPilot JSON servo packet")
    pwm = list(struct.unpack_from(f"<{channels}H", data, 8))
    return rate, frame, pwm
