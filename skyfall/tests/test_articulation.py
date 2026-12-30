from contextlib import nullcontext
from types import SimpleNamespace
import json
import struct
import threading

import pytest

from skyfall import articulation as parts, flight_case as fc, rotary
from skyfall.deployment import save_workspace
from skyfall.flight_cad import pin
from skyfall.workspace_viewer import request_mesh
from test_flight_workspace import mesh, rotor_model


def mapping(**overrides):
    part = dict(first=0, end=1, channel="main", axis=[0,0,1], travel_deg=1,
                pivot_mm=[20,40,30], rgb=[0,.4,1])
    return dict(schema=parts.SCHEMA, stl_sha256=pin(mesh()), parts=[dict(part, **overrides)])


@pytest.mark.parametrize("invalid", [dict(end=2),dict(first=True),dict(axis=[1,0,1]),
                                    dict(rgb=[1,-.1,1]),dict(channel="bad"),dict(travel_deg=361)])
def test_ranges(invalid):
    with pytest.raises(ValueError):
        parts.checked(mapping(**invalid),mesh(),True)


def test_identity_and_axes(tmp_path):
    with pytest.raises(ValueError, match="mesh"):
        parts.checked(mapping(),mesh(40),True)
    with pytest.raises(ValueError, match="channel"):
        parts.checked(mapping(),mesh(),False)
    duplicate = mapping()
    duplicate["parts"] *= 2
    with pytest.raises(ValueError, match="overlapping"):
        parts.checked(duplicate,mesh(),True)
    request_mesh(tmp_path,4,(mesh(), [10,20,0],True),mapping())
    row, = json.loads((tmp_path/"viewer-frames.csv.4.stl.parts").read_bytes())
    assert row == [0,1,1,-1,2,3,0,0,1,1,0,.4,1]


def test_phase_is_continuous_and_signed():
    angles = parts.RotorAngles({"plant":{"main":{"spin":1}}})
    angles.packet(3,0,[400,600])
    value = angles.packet(3,.5,[600,1000])
    assert struct.unpack("<4sIfff",value) == (b"SFR1",3,.5,1500,-2400)
    with pytest.raises(ValueError):
        angles.packet(3,.1,[400,500])


def test_replay_recorded_loads_and_refuse_tampering(tmp_path):
    config = tmp_path/"parts.json"
    config.write_text(json.dumps(mapping()))
    draft = fc.Draft(fc.ROTARY,mesh=mesh(),rotor=rotor_model()).with_input(config)
    case = fc.build(draft,tmp_path/"case",rotary.CLIMB,.1)
    folder = tmp_path/"run"
    stop = threading.Event()
    original, replayed, packets, finishes = [], [], [], []
    rotary.simulate(draft.rotor,rotary.CLIMB,.1,folder,stop,original.append,realtime=False)
    viewer = SimpleNamespace(selection=draft.selection(), parts=draft.parts, ready=True,
                             parts_supported=True, generation=4, directory=tmp_path,
                             sender=lambda:nullcontext(SimpleNamespace(send=packets.append)),
                             process=SimpleNamespace(pid=1),finish=lambda _,t:finishes.append(t))
    save_workspace(folder,case,case.verify(),viewer,4,None)
    parts.replay(case,folder,viewer,stop,replayed.append)
    assert len(finishes)==1 and len(original)>0
    assert [p.encode() for p in original] == [p.encode() for p in replayed]
    assert packets[1::2] == [p.encode() for p in original]
    assert all(p.startswith(b"SFR1") for p in packets[::2])
    (folder/"rotor-loads.jsonl").write_bytes(b"")
    with pytest.raises(ValueError, match="Recording changed"):
        parts.replay(case,folder,viewer,stop,replayed.append)
