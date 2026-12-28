import json
import time
import tkinter as tk
from redpoint.desktop import Workbench
from redpoint.reference_flight_ui import AIRCRAFT_LABELS


def test_tab_and_unmapped_keys_preserve_input_authority():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from redpoint.live_session_ui import LivePanel

    panel = Mock()
    panel.keys = set()
    for key in ('Tab', 'a'):
        assert LivePanel.key(panel, SimpleNamespace(keysym=key, type='2')) is None
    assert not panel.keys
    panel.joystick.release.assert_not_called()
    panel.publish.assert_not_called()


def test_small_window_can_scroll_to_all_controls():
    root=tk.Tk();w=Workbench(root)
    try:
        root.geometry('1000x650');w.aircraft_choice.set(next(iter(AIRCRAFT_LABELS)));w.select_aircraft();root.update()
        panel=w.flight_controls;assert panel.body.winfo_reqheight()>panel.canvas.winfo_height()
        panel.canvas.yview_moveto(1);root.update()
        assert panel.canvas.yview()[1]==1.
    finally:w.close()


def test_real_live_workbench_recording(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        w.aircraft_choice.set(next(iter(AIRCRAFT_LABELS)));w.select_aircraft();root.update()
        assert w.live_reference.winfo_manager()=='pack'
        request=w.reference_setup.get();request['duration_s']=.2;w.reference_setup.set_request(request)
        monkeypatch.setattr('redpoint.desktop.run_path',lambda:tmp_path/'run')
        w.live_reference.start();deadline=time.monotonic()+10
        while w.task_active and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert not w.task_active and len(w.samples)>0
        doc=json.loads((tmp_path/'live-reference-run/reference.json').read_text())
        assert doc['execution']['live']
    finally:w.close()


def test_pause_navigation_release_and_invalid_native_setup(tmp_path,monkeypatch):
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        w.aircraft_choice.set(next(iter(AIRCRAFT_LABELS)));w.select_aircraft()
        request=w.reference_setup.get();request['duration_s']=.4;w.reference_setup.set_request(request)
        # An unused native configuration must not block a reference-only flight.
        w.configuration.editor.delete('1.0','end');w.configuration.editor.insert('1.0','{broken')
        monkeypatch.setattr('redpoint.desktop.run_path',lambda:tmp_path/'states')
        panel=w.live_reference;panel.start();deadline=time.monotonic()+10
        while not w.samples and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert w.samples and panel.flight_status()=='REFERENCE LIVE'
        panel.pause();w.last_pose_wall=time.monotonic()-2
        root.after_cancel(w.tick_after);w.tick()
        assert w.status.get()=='REFERENCE PAUSED'
        panel.keys.add('right');panel.publish();assert panel.inputs.snapshot()[0]['roll']>0
        w.show_page('scenario');assert panel.inputs.snapshot()[0] is None
        panel.pause()
        while w.task_active and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert not w.task_active and not panel.owned and not panel.paused
    finally:w.close()
