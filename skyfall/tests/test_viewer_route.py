import pytest

from skyfall.protocol import Pose
from skyfall.viewer_route import route_pose


def test_continuous_outbound_and_return():
    assert route_pose(600).north == 30000
    assert route_pose(1200).north == 0
    for t in range(600):
        point = route_pose(t)
        assert point.north == route_pose(1200-t).north
        assert route_pose(t+1).north == point.north+50
        assert len(point.encode()) == 52
        assert Pose.decode(point.encode()).north == point.north
    with pytest.raises(ValueError):
        route_pose(1201)
