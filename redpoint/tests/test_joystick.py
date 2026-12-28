import pytest
import time
from redpoint.joystick import Axis,Controller,WinMM
from redpoint.live_session import Inputs


def test_calibration_asymmetric_travel_deadzone_inversion_and_throttle():
    axis=Axis('x',100,200,500,.1,True)
    assert axis.normalize(200)==0 and axis.normalize(210)==0
    assert axis.normalize(100)==1 and axis.normalize(500)==-1
    assert axis.normalize(350)==pytest.approx(-4/9)
    assert axis.normalize(300,unipolar=True)==.5
    for bad in [float('nan'),True]:
        with pytest.raises(ValueError):axis.normalize(bad)
    with pytest.raises(ValueError):Axis('x',0,0,1)


def test_disconnect_and_focus_require_explicit_rearm():
    class Device:
        fail=False
        def read(self):
            if self.fail:raise OSError('Disconnected')
            return {'x':500,'z':500}
    device=Device();inputs=Inputs()
    c=Controller(device,{'roll':Axis('x',0,250,500),'throttle':Axis('z',0,250,500)},inputs,glider=True)
    c.arm();c.poll();assert inputs.snapshot()[0]=={'roll':1.,'throttle':0.}
    assert not c.poll(focused=False) and inputs.snapshot()[0] is None
    assert not c.poll() # focus restoration does not silently rearm
    c.arm();device.fail=True
    with pytest.raises(OSError):c.poll()
    assert not c.armed and inputs.snapshot()[0] is None
    device.fail=False;assert not c.poll()
    c.arm();assert c.poll()


def test_winmm_abi_and_duplicate_mapping_refusal():
    import ctypes
    assert ctypes.sizeof(WinMM.State)==52
    with pytest.raises(ValueError):Controller(None,{'pitch':Axis('x',0,1,2),'roll':Axis('x',0,1,2)},Inputs())


def test_stalled_ui_expires_joystick_authority_and_trim_survives_poll():
    class Device:
        def read(self):return {'x':500}
    inputs=Inputs();controller=Controller(Device(),{'roll':Axis('x',0,250,500)},inputs)
    controller.arm();controller.poll(base={'trim':.1,'flaps':.3})
    assert inputs.snapshot()[0]['trim']==.1
    time.sleep(.17)
    assert inputs.command()[0] is None


def test_calibration_profile_roundtrip_and_strict_limits(tmp_path):
    import json
    from redpoint.joystick import load_calibration,save_calibration
    axes={'roll':Axis('x',100,300,900,.1,True),'throttle':Axis('z',0,250,500)}
    path=tmp_path/'stick.json';save_calibration(path,3,axes)
    assert load_calibration(path)==(3,axes)
    before=path.read_bytes()
    with pytest.raises(FileExistsError):save_calibration(path,1,axes)
    assert path.read_bytes()==before
    doc=json.loads(before);doc['bindings']['pitch']=doc['bindings']['roll'];path.write_text(json.dumps(doc))
    with pytest.raises(ValueError,match='only one'):load_calibration(path)
    path.write_text('{"schema_version":1,"schema_version":1}')
    with pytest.raises(ValueError,match='Duplicate'):load_calibration(path)
    path.write_bytes(b' '*16385)
    with pytest.raises(ValueError,match='16 KiB'):load_calibration(path)


def test_loading_calibration_releases_without_rearming(tmp_path,monkeypatch):
    import tkinter as tk
    from redpoint.joystick import save_calibration
    from redpoint.joystick_ui import JoystickPanel
    root=tk.Tk();root.withdraw();panel=JoystickPanel(root)
    class Armed:
        released=False
        def release(self):self.released=True
    controller=Armed();panel.controller=controller
    path=tmp_path/'stick.json';save_calibration(path,2,{'roll':Axis('x',0,200,500)})
    monkeypatch.setattr('redpoint.joystick_ui.filedialog.askopenfilename',lambda **k:str(path))
    try:
        panel.load_profile()
        assert controller.released and panel.controller is None and panel.device_id==2
        assert panel.bindings['roll']==Axis('x',0,200,500)
    finally:root.destroy()
