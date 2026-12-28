from pathlib import Path
from types import SimpleNamespace
import json
import struct

import pytest

from redpoint.aircraft_definition import attach,capture
from redpoint.flight_environment import default_environment
from redpoint.model import resolve
from redpoint.scenario import default_scenario
from redpoint.physics_runtime import send_actual_pose
from redpoint.world import viewer_command,apply_site,scene_document,validate_viewer


def test_pose_surface_channels_report_actuators_and_keep_protocol():
    packets=[]
    p,_=resolve(default_scenario())
    f={'fcs/aileron-pos-rad':.05,'fcs/elevator-pos-rad':.1,'fcs/rudder-pos-rad':-.02,'propulsion/edf-throttle':.3}
    bridge=SimpleNamespace(phase='FLIGHT',t=1,last_viz=0,P=p,fdm=f,pos=[1,2,-3],phi=0,theta=0,psi=0,airspeed=20,
                           viz=(('127.0.0.1',9003),SimpleNamespace(sendto=lambda data,addr:packets.append(data))))
    send_actual_pose(bridge)
    assert len(packets[0])==52
    values=struct.unpack('<12fi',packets[0])
    assert values[8]==pytest.approx(.05/(25*3.141592653589793/180))
    assert values[11]==pytest.approx(.3) and values[12]==2
    send_actual_pose(bridge);assert len(packets)==1


def test_native_cg_binding_requires_capability_and_uses_resolved_inputs(tmp_path):
    s=default_scenario();d=capture(s);d['mass']['cg_structural_m']=[.4,.01,.02];s=attach(s,d)
    project=tmp_path/'viewer/UEReferenceApp.uproject';project.parent.mkdir();project.write_text('{}')
    s['viewer_command']=['UnrealEditor.exe',str(project)]
    with pytest.raises(ValueError,match='Rebuild'):validate_viewer(s)
    (project.parent/'redpoint-viewer.json').write_text(json.dumps(dict(fidelity_version=1)))
    p,_=resolve(s);cmd,context=viewer_command(s,tmp_path,p)
    assert '-RedpointCgX=400' in cmd and '-RedpointCgY=10' in cmd and '-RedpointCgZ=20' in cmd
    assert '-RedpointPlaybackDelay=0.05' in cmd and context is None


def test_scene_freezes_physical_grid_independent_of_streamed_terrain():
    s=apply_site(default_scenario(),'dix-park');e=default_environment();s['flight_environment']=e
    e['terrain']=dict(north_m=[-100,100],east_m=[-100,100],values=[[0,0],[0,0]],source='synthetic level grid')
    p,_=resolve(s);scene=scene_document(s,p)
    assert scene['physics_ground']=='bounded-elevation-grid'
    assert scene['flight_environment']==e and scene['visual_terrain_only']
    e['terrain']['values'][0][0]=10
    assert scene['flight_environment']['terrain']['values'][0][0]==0
