import ctypes
import json
import sys
import threading
import pytest
from redpoint.controller_check import observe
from redpoint.joystick import DeviceError,WinMM


def test_driver_errors_keep_distinct_invalid_identifier_and_unplugged_causes():
    assert DeviceError(0,165).code==165 and 'invalid joystick identifier' in str(DeviceError(0,165))
    assert DeviceError(0,167).code==167 and 'unplugged' in str(DeviceError(0,167))
    if sys.platform=='win32':assert ctypes.sizeof(WinMM.Caps)==728


def test_observation_retains_disconnect_and_reconnect_without_claiming_acceptance(tmp_path):
    class Device:
        index=0
        def capabilities(self):return {'axes':['x'],'name':'fixture'}
        def read(self):
            self.index+=1
            if self.index==2:raise DeviceError(0,167)
            return {'x':self.index}
    path=tmp_path/'device.json';device=Device()
    result=observe(0,path,duration_s=.12,reader=device)
    assert result['state']=='observed' and result['errors'][0]['code']==167
    assert result['physical_acceptance']=='not_assessed' and result['flight_authority']=='none'
    assert result['observed_ranges']['x'][0]==1 and result['observed_ranges']['x'][1]>2
    assert json.loads(path.read_text())==result
    with pytest.raises(FileExistsError):observe(0,path,duration_s=.1,reader=device)


def test_failed_capability_read_and_cancel_preserve_evidence(tmp_path):
    class Device:
        def capabilities(self):raise DeviceError(1,6)
    path=tmp_path/'unavailable.json'
    with pytest.raises(DeviceError):observe(1,path,reader=Device())
    result=json.loads(path.read_text());assert result['state']=='failed' and 'driver unavailable' in result['error']
    stop=threading.Event();stop.set()
    class Ready:
        def capabilities(self):return {'axes':['x']}
        def read(self):pytest.fail('Cancelled check read input')
    result=observe(0,tmp_path/'stopped.json',reader=Ready(),stop_event=stop)
    assert result['state']=='stopped' and not result['samples']
