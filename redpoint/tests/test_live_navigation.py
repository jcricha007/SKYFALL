import json
from pathlib import Path
import threading

import pytest
from redpoint.protocol import Pose
from redpoint.live_navigation import PoseFeed, LiveReceiver, LIMIT


def profile():
    return json.loads((Path(__file__).parents[1]/'src/redpoint/resources/navigation-profile-example.json').read_text())


def pose(t=0,north=0):
    return Pose(t,north,0,-500,0,0,0,30,0,0,0,.5,2)


def test_missing_live_stale_ended_and_replay_identity():
    feed=PoseFeed(clock=lambda:10)
    feed.begin('native-session-requested'); receiver=LiveReceiver(profile()); receiver.accept(feed.drain())
    assert receiver.snapshot(10,active=True)['telemetry_state']=='missing'
    feed.publish(pose()); receiver.accept(feed.drain())
    assert receiver.snapshot(10,active=True)['telemetry_state']=='unconfirmed-native-session'
    assert receiver.snapshot(10,active=True,autopilot={'confirmed_live':True})['telemetry_state']=='native-session-observed'
    stale=receiver.snapshot(12,active=True)
    assert stale['telemetry_state']=='stale' and stale['current_instruments'] is None
    assert receiver.snapshot(10,active=False)['current_instruments'] is None
    assert receiver.snapshot(10,active=True,stopped=True)['telemetry_state']=='session-ended'
    feed.begin('recording-replay'); feed.publish(pose()); receiver.accept(feed.drain())
    assert receiver.snapshot(10,active=True)['telemetry_state']=='replay'
    feed.begin('engine-smoke'); feed.publish(pose()); receiver.accept(feed.drain())
    assert receiver.snapshot(10,active=True)['telemetry_state']=='engine-smoke'


def test_session_reset_even_increasing_clock_and_bad_sample():
    feed=PoseFeed(clock=lambda:10); r=LiveReceiver(profile())
    feed.begin('native-session-requested'); feed.publish(pose(100)); r.accept(feed.drain())
    feed.begin('recording-replay'); r.accept(feed.drain())
    assert r.result is None and r.latest_pose is None and not r.history
    feed.publish(pose(200)); r.accept(feed.drain()); assert r.result['instruments']['groundspeed_mps'] is None
    feed.publish(pose(float('nan'))); r.accept(feed.drain())
    assert r.snapshot(10,active=True)['telemetry_state']=='invalid'
    assert r.snapshot(10,active=True)['current_instruments'] is None


def test_clock_reset_retune_and_atomic_invalid_tune():
    feed=PoseFeed(clock=lambda:10); feed.begin('native-session-requested'); r=LiveReceiver(profile())
    r.tune(nav_khz=113000,adf_khz=350,obs_deg=0,gps_ident='DEMO-FIX')
    feed.publish(pose(1)); feed.publish(pose(1.1,10)); r.accept(feed.drain())
    assert r.result['instruments']['groundspeed_mps']==pytest.approx(100)
    r.tune(nav_khz=113000,adf_khz=350,obs_deg=10,gps_ident='DEMO-FIX')
    assert r.result['instruments']['groundspeed_mps'] is None
    assert r.arrived==10 and r.snapshot(12,active=True)['telemetry_state']=='stale'
    with pytest.raises(ValueError):r.tune(nav_khz=float('nan'),adf_khz=350,obs_deg=0,gps_ident=None)
    assert r.settings['obs_deg']==10
    feed.publish(pose(0)); r.accept(feed.drain())
    assert r.clock_resets==1 and 'clock reset' in r.notice
    assert r.result['instruments']['groundspeed_mps'] is None


def test_thread_safe_bounded_feed_and_history():
    feed=PoseFeed(clock=lambda:10); feed.begin('native-session-requested'); r=LiveReceiver(profile())
    thread=threading.Thread(target=lambda:[feed.publish(pose(i*.01,i)) for i in range(LIMIT*2)])
    thread.start();thread.join()
    batch=feed.drain();assert len(batch[2])==LIMIT
    r.accept(batch); assert len(r.history)<=LIMIT and r.dropped_samples==LIMIT
    assert not feed.drain()[2]
    r.close();feed.publish(pose());r.accept(feed.drain())
    assert r.snapshot(10,active=True)['telemetry_state']=='closed' and not r.history


def test_unknown_source_not_promoted():
    feed=PoseFeed(clock=lambda:10);r=LiveReceiver(profile());feed.publish(pose());r.accept(feed.drain())
    assert r.snapshot(10,active=True)['telemetry_state']=='unidentified-source'
    assert r.snapshot(10,active=True)['current_instruments'] is None
    with pytest.raises(ValueError):feed.begin('native-but-unverified')


def test_live_tk_lifecycle_and_flags():
    import tkinter as tk
    from redpoint.live_navigation_ui import LiveCockpit
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    root.withdraw();closed=[]
    try:
        c=LiveCockpit(root,profile(),lambda window:closed.append(window))
        feed=PoseFeed(clock=lambda:10);feed.begin('native-session-requested');feed.publish(pose())
        c.refresh(feed.drain(),10,active=True,stopped=False,autopilot={'text':'ARDUPLANE MANUAL','confirmed_live':True})
        assert '30.0' in c.readouts['AIRSPEED CHANNEL'].get()
        c.refresh(feed.drain(),12,active=True,stopped=False,autopilot=None)
        assert c.readouts['AIRSPEED CHANNEL'].get()=='UNAVAILABLE'
        c.close();root.update();assert c.state.closed and closed==[c]
        second=LiveCockpit(root,profile(),lambda window:closed.append(window))
        root.destroy();assert second.state.closed and second in closed
    finally:
        try:root.destroy()
        except tk.TclError:pass
