"""Optional visual coverage probe. Synthetic pose track only, no contact or FDM."""
import math
import time

from .protocol import Pose


def route_pose(t):
    if not 0 <= t <= 1200:
        raise ValueError("Time outside visual route")
    # 600 simulation seconds per leg. Include both sides of tile seams.
    return Pose(t, 50*min(t,1200-t), 0., -750., 0., 0.,
                0. if t<=600 else math.pi, 50., .3*math.sin(t), 0., 0., .5, 2)


def excursion(viewer, pump, rate):
    """Exercise terrain paging against the same listener and finish path."""
    if not 1 <= rate <= 20:
        raise ValueError("Route speed must be 1 to 20")
    generation = viewer.generation
    with viewer.sender() as channel:
        start = time.perf_counter()
        frame = 0
        while frame <= 60000:
            pump()
            if not viewer.ready or viewer.generation != generation:
                raise RuntimeError("Viewer changed during the route.")
            due = min(60000, int((time.perf_counter()-start)*rate*50))
            while frame <= due:
                channel.send(route_pose(frame/50).encode())
                frame += 1
            time.sleep(.004)
        return viewer.finish(channel, 1200.)
