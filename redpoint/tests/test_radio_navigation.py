import copy
import json
import math
from pathlib import Path

import pytest
from redpoint.protocol import Pose
from redpoint.radio_navigation import Receiver, NM, load_recording, main, validate_profile


def profile():
    return json.loads((Path(__file__).parents[1]/'src/redpoint/resources/navigation-profile-example.json').read_text())


def pose(t=0, north=0, east=0, altitude=500, yaw=0):
    return Pose(t, north, east, -altitude, .1, .2, yaw, 25, 0, 0, 0, .5, 2)


def test_vor_to_from_and_sign():
    r = Receiver(profile())
    out = r.update(pose(), nav_khz=113000, obs_deg=0)['nav']
    assert out['valid'] and out['to_from']=='TO' and out['dots']==0
    right = r.update(pose(east=100), nav_khz=113000, obs_deg=0)['nav']
    assert right['dots'] < 0
    out = r.update(pose(north=20000), nav_khz=113000, obs_deg=0)['nav']
    assert out['to_from']=='FROM'


def test_vor_cone_dme_independent():
    out = Receiver(profile()).update(pose(north=10000), nav_khz=113000)['nav']
    assert not out['valid'] and out['reason']=='cone_of_confusion'
    assert out['dots'] is None
    assert out['dme_nm']==pytest.approx(500/NM)


def test_dme_closing_and_loss_and_retuning():
    r=Receiver(profile())
    r.update(pose(), nav_khz=113000)
    out=r.update(pose(t=1,north=100), nav_khz=113000)['nav']
    assert out['dme_closing_mps']>90 and out['dme_minutes']>0
    assert r.update(pose(t=2,north=200),nav_khz=114000)['nav']['dme_nm'] is None
    assert r.update(pose(t=3,north=300),nav_khz=113000)['nav']['dme_closing_mps'] is None


def test_service_range_and_horizon():
    p=profile(); p['stations'][0]['range_nm']=1
    assert not Receiver(p).update(pose(),nav_khz=113000)['nav']['valid']
    p=profile(); p['stations'][0]['mast_m']=0
    assert not Receiver(p).update(pose(altitude=0),nav_khz=113000)['nav']['valid']


def test_nearest_same_frequency():
    p=profile(); other=copy.deepcopy(p['stations'][0]); other.update(ident='NEAR',north_m=1000)
    p['stations'].append(other)
    assert Receiver(p).update(pose(altitude=100),nav_khz=113000)['nav']['ident']=='NEAR'


def test_variation_and_altitude():
    p=profile(); p['variation_deg']=10; p['home_altitude_m']=123
    p['stations'][0]['variation_deg']=15
    out=Receiver(p).update(pose(yaw=math.pi/2),nav_khz=113000)
    assert out['nav']['radial_magnetic_deg']==165
    assert out['instruments']['heading_magnetic_deg']==80
    assert out['instruments']['altitude_msl_m']==623
    assert out['instruments']['qnh_altimeter_m'] is None
    assert out['instruments']['airspeed_kind']=='unspecified-pose-channel'


def test_adf_relative_not_magnetic_heading():
    out=Receiver(profile()).update(pose(yaw=math.pi/2),adf_khz=350)['adf']
    assert out['valid'] and out['relative_deg']==315 and out['bearing_magnetic_deg']==45
    assert not Receiver(profile()).update(pose(north=5000,east=5000),adf_khz=350)['adf']['valid']


def test_ils_on_glide_and_off_course():
    r=Receiver(profile())
    alt=10000*math.tan(math.radians(3))
    out=r.update(pose(altitude=alt),nav_khz=108100)['nav']
    assert out['valid'] and out['gs_valid'] and out['synthetic']
    assert out['dots']==0 and abs(out['gs_dots'])<1e-10
    out=r.update(pose(east=100,altitude=alt+50),nav_khz=108100)['nav']
    assert out['dots']<0 and out['gs_dots']<0
    out=r.update(pose(north=12000),nav_khz=108100)['nav']
    assert not out['valid'] and not out['gs_valid']
    out=r.update(pose(north=-50000,altitude=1000),nav_khz=108100)['nav']
    assert not out['valid']


def test_glideslope_independent_flag():
    out=Receiver(profile()).update(pose(altitude=0),nav_khz=108100)['nav']
    assert out['valid'] and not out['gs_valid'] and out['gs_dots'] is None


def test_gps_direct_to_cross_track_and_rates():
    r=Receiver(profile()); out=r.update(pose(),gps_ident='DEMO-FIX')['gps']
    assert out['distance_nm']==pytest.approx(20000/NM)
    assert out['desired_track_true_deg']==0 and out['ete_minutes'] is None
    out=r.update(pose(t=1,north=100,east=20),gps_ident='DEMO-FIX')
    assert out['gps']['cross_track_nm']>0 and out['gps']['dots']<0
    assert out['gps']['ete_minutes']>0
    assert out['instruments']['groundspeed_mps']==pytest.approx(math.hypot(100,20))
    assert r.update(pose(t=4,north=200),gps_ident='DEMO-FIX')['instruments']['groundspeed_mps'] is None
    assert r.update(pose(t=0),gps_ident='DEMO-FIX')['instruments']['vertical_speed_mps'] is None


def test_duplicate_paused_clock_no_fabricated_rates():
    r=Receiver(profile()); r.update(pose(),nav_khz=113000)
    out=r.update(pose(),nav_khz=113000)
    assert out['instruments']['groundspeed_mps'] is None
    assert out['nav']['dme_closing_mps'] is None


def test_distance_only():
    p=profile(); p['stations'][0]['kind']='dme'
    out=Receiver(p).update(pose(),nav_khz=113000)['nav']
    assert out['dme_nm']>0 and not out['valid'] and out['reason']=='distance_only'


@pytest.mark.parametrize('value',[float('nan'),float('inf'),True,'10',10**1000])
def test_invalid_profile_number(value):
    p=profile(); p['home_altitude_m']=value
    with pytest.raises(ValueError): validate_profile(p)


@pytest.mark.parametrize('mutation',[
    lambda p:p.update(extra=1),
    lambda p:p.update(schema_version=True),
    lambda p:p['stations'][2].update(synthetic=False),
    lambda p:p['stations'][0].update(frequency_khz=350),
    lambda p:p['stations'][1].update(frequency_khz=113000),
    lambda p:p['stations'][0].update(north_m=300001),
    lambda p:p['fixes'].append(p['fixes'][0]),
])
def test_profile_rejects_ambiguous_or_bad_inputs(mutation):
    p=profile(); mutation(p)
    with pytest.raises(ValueError): validate_profile(p)


def test_bad_tuning_and_pose():
    r=Receiver(profile())
    with pytest.raises(ValueError):r.update(pose(),obs_deg=float('nan'))
    with pytest.raises(ValueError):r.update(pose(),gps_ident='MISSING')
    with pytest.raises(ValueError):r.update(pose(north=300001))
    with pytest.raises(ValueError):r.update(pose(yaw=float('nan')))


def test_loading_and_cli(tmp_path,capsys):
    source=tmp_path/'poses.jsonl'; source.write_text('\n'.join(json.dumps(pose(t=i,north=i*10).dict()) for i in range(2)))
    config=tmp_path/'profile.json'; config.write_text(json.dumps(profile()))
    assert len(load_recording(source))==2
    assert main([str(source),str(config),'--nav-khz','113000'])==0
    rows=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert rows[0]['control_authority']=='none'
    assert rows[1]['nav']['valid'] and rows[2]['nav']['dme_closing_mps']>0
    source.write_text('')
    with pytest.raises(ValueError): load_recording(source)


def test_tk_readout_lifecycle():
    import tkinter as tk
    from redpoint.radio_navigation_ui import Cockpit
    try: root=tk.Tk()
    except tk.TclError: pytest.skip('Tk display unavailable')
    root.withdraw()
    try:
        c=Cockpit(root,[pose(),pose(t=.01,north=1)],profile(),'test-recording')
        c.nav.set('113000'); c.retune(); assert c.receiver.last_tuning[0]==113000
        c.nav.set('bad'); c.retune(); assert 'convert' in c.output.get('1.0','end')
        c.nav.set('113000'); c.retune(); c.toggle(); root.update(); c.close(); root.update()
        assert not c.playing and c.timer is None
    finally: root.destroy()


def test_vertical_teleport_drops_rates():
    r=Receiver(profile()); r.update(pose(),nav_khz=113000)
    out=r.update(pose(t=.1,altitude=10000),nav_khz=113000)
    assert out['instruments']['vertical_speed_mps'] is None
    assert out['nav']['dme_closing_mps'] is None


def test_direct_to_current_position_no_fabricated_track():
    out=Receiver(profile()).update(pose(north=20000),gps_ident='DEMO-FIX')['gps']
    assert out['arrived'] and out['bearing_true_deg'] is None
    assert out['desired_track_true_deg'] is None and out['dots'] is None
