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


def test_short_route_retains_speed_and_turns_exactly_at_selected_leg():
    assert route_pose(60, 60).north == 3000
    assert route_pose(59, 60).north == route_pose(61, 60).north == 2950
    assert route_pose(120, 60).north == 0
    for t, leg in ((121, 60), (1, 19), (1, 601), (1, 90.5)):
        with pytest.raises(ValueError):
            route_pose(t, leg)
