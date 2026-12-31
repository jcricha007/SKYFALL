"""Optional visual coverage probe. Synthetic pose track only, no contact or FDM."""
import math
import time

from .protocol import Pose


def route_pose(t, leg=600):
    if type(leg) is not int or not 20 <= leg <= 600 or not 0 <= t <= 2*leg:
        raise ValueError("Time outside visual route")
    # 600 simulation seconds per leg. Include both sides of tile seams.
    return Pose(t, 50*min(t,2*leg-t), 0., -750., 0., 0.,
                0. if t<=leg else math.pi, 50., .3*math.sin(t), 0., 0., .5, 2)


def excursion(viewer, pump, rate, leg=600):
    """Exercise terrain paging against the same listener and finish path."""
    if not 1 <= rate <= 20:
        raise ValueError("Route speed must be 1 to 20")
    route_pose(0, leg)
    last = 2*leg*50
    generation = viewer.generation
    with viewer.sender() as channel:
        start = time.perf_counter()
        frame = 0
        while frame <= last:
            pump()
            if not viewer.ready or viewer.generation != generation:
                raise RuntimeError("Viewer changed during the route.")
            due = min(last, int((time.perf_counter()-start)*rate*50))
            while frame <= due:
                channel.send(route_pose(frame/50, leg).encode())
                frame += 1
            time.sleep(.004)
        return viewer.finish(channel, float(2*leg))
