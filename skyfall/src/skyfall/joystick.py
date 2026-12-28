"""Calibrated Windows WinMM input; disconnect always revokes control authority.

ABI: https://learn.microsoft.com/windows/win32/api/joystickapi/ns-joystickapi-joyinfoex
No assumption is made about a device's physical axis direction or travel.
"""
import ctypes
import math
import sys
import json
from pathlib import Path
from dataclasses import dataclass, asdict

AXES=('x','y','z','r','u','v')
CONTROLS=('roll','pitch','yaw','throttle')
WINMM_ERRORS={2:'invalid device identifier',6:'joystick driver unavailable',
              11:'invalid API parameter',165:'invalid joystick identifier',
              166:'driver cannot complete request',167:'joystick unplugged'}


class DeviceError(OSError):
    def __init__(self,device,code):
        self.device,self.code=device,code
        super().__init__(f'Joystick {device}: {WINMM_ERRORS.get(code,"unknown driver error")} (WinMM {code})')


def calibration_document(device_id,bindings):
    if type(device_id) is not int or not 0<=device_id<=15:raise ValueError('Joystick ID must be 0..15')
    Controller(None,bindings,None)  # validate mappings without acquiring input authority
    return dict(schema_version=1,kind='redpoint-joystick-calibration',device_id=device_id,
                bindings={key:asdict(value) for key,value in bindings.items()})


def save_calibration(path,device_id,bindings):
    document=calibration_document(device_id,bindings)
    with Path(path).open('x',encoding='utf-8') as stream:
        json.dump(document,stream,indent=2,allow_nan=False)


def load_calibration(path):
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:raise ValueError('Duplicate calibration field')
            result[key]=value
        return result
    with Path(path).open('rb') as stream:raw=stream.read(16385)
    if len(raw)>16384:raise ValueError('Calibration exceeds 16 KiB')
    try:
        doc=json.loads(raw,object_pairs_hook=pairs)
        if (not isinstance(doc,dict) or set(doc)!={'schema_version','kind','device_id','bindings'} or
                type(doc['schema_version']) is not int or doc['schema_version']!=1 or
                doc['kind']!='redpoint-joystick-calibration' or not isinstance(doc['bindings'],dict)):
            raise ValueError('Unsupported joystick calibration')
        bindings={key:Axis(**value) for key,value in doc['bindings'].items()}
        calibration_document(doc['device_id'],bindings)
    except (TypeError,RecursionError) as exc:raise ValueError('Invalid joystick calibration') from exc
    return doc['device_id'],bindings


@dataclass(frozen=True)
class Axis:
    axis: str
    minimum: float
    center: float
    maximum: float
    deadzone: float=.05
    invert: bool=False

    def __post_init__(self):
        if self.axis not in AXES or type(self.invert) is not bool:
            raise ValueError('Unknown axis or inversion')
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in
               (self.minimum,self.center,self.maximum,self.deadzone)):
            raise ValueError('Calibration must be finite numbers')
        if not 0<=self.minimum<self.center<self.maximum<=65535 or not 0<=self.deadzone<.5:
            raise ValueError('Calibration requires 0 <= minimum < center < maximum <= 65535 and deadzone < 0.5')

    def normalize(self,value,*,unipolar=False):
        if type(value) not in (int,float) or not math.isfinite(value):raise ValueError('Invalid axis reading')
        if unipolar:
            result=max(0.,min(1.,(value-self.minimum)/(self.maximum-self.minimum)))
            return 1-result if self.invert else result
        result=(value-self.center)/(self.maximum-self.center if value>=self.center else self.center-self.minimum)
        result=max(-1.,min(1.,result)); magnitude=max(0.,abs(result)-self.deadzone)/(1-self.deadzone)
        result=math.copysign(magnitude,result)
        return -result if self.invert else result


class WinMM:
    class State(ctypes.Structure):
        _fields_=[(name,ctypes.c_uint32) for name in
                  ('size','flags','x','y','z','r','u','v','buttons','button_number','pov','reserved1','reserved2')]

    class Caps(ctypes.Structure):
        _fields_=[('manufacturer',ctypes.c_uint16),('product',ctypes.c_uint16),('name',ctypes.c_wchar*32)]+[
            (name,ctypes.c_uint32) for name in ('xmin','xmax','ymin','ymax','zmin','zmax','buttons',
                'period_min','period_max','rmin','rmax','umin','umax','vmin','vmax','flags','max_axes','axes','max_buttons')
        ]+[('registry_key',ctypes.c_wchar*32),('driver',ctypes.c_wchar*260)]

    def __init__(self,device=0):
        if sys.platform!='win32':raise OSError('Windows joystick input is unavailable on this platform')
        if type(device) is not int or not 0<=device<=15:raise ValueError('Joystick ID must be 0..15')
        self.device=device;self.dll=ctypes.WinDLL('winmm')
        self.dll.joyGetPosEx.argtypes=[ctypes.c_uint,ctypes.POINTER(self.State)]
        self.dll.joyGetPosEx.restype=ctypes.c_uint
        self.dll.joyGetDevCapsW.argtypes=[ctypes.c_size_t,ctypes.POINTER(self.Caps),ctypes.c_uint]
        self.dll.joyGetDevCapsW.restype=ctypes.c_uint

    def read(self):
        state=self.State();state.size=ctypes.sizeof(state);state.flags=0xff # JOY_RETURNALL
        code=self.dll.joyGetPosEx(self.device,ctypes.byref(state))
        if code:raise DeviceError(self.device,code)
        return {axis:int(getattr(state,axis)) for axis in AXES}

    def capabilities(self):
        caps=self.Caps();code=self.dll.joyGetDevCapsW(self.device,ctypes.byref(caps),ctypes.sizeof(caps))
        if code:raise DeviceError(self.device,code)
        present=['x','y']+[axis for flag,axis in ((1,'z'),(2,'r'),(4,'u'),(8,'v')) if caps.flags&flag]
        return dict(device_id=self.device,name=caps.name,manufacturer=caps.manufacturer,product=caps.product,
            registry_key=caps.registry_key,driver=caps.driver,axes=present,buttons=caps.buttons,
            driver_ranges={axis:[getattr(caps,axis+'min'),getattr(caps,axis+'max')] for axis in present},
            polling_period_ms=[caps.period_min,caps.period_max],
            identity_limit='driver/slot identity; no unique physical serial number')


def discover_devices():
    """Read driver capabilities and current connectivity; never arm controls."""
    if sys.platform!='win32':raise OSError('Windows joystick input is unavailable on this platform')
    dll=ctypes.WinDLL('winmm');dll.joyGetNumDevs.restype=ctypes.c_uint
    slots=min(16,int(dll.joyGetNumDevs()));devices=[];unavailable=[]
    for identifier in range(slots):
        try:
            reader=WinMM(identifier);caps=reader.capabilities();values=reader.read()
            devices.append(dict(capabilities=caps,values=values))
        except DeviceError as exc:unavailable.append(dict(device_id=identifier,code=exc.code,error=str(exc)))
    return dict(schema_version=1,kind='redpoint-controller-discovery',driver_slots=slots,devices=devices,
                unavailable=unavailable,physical_acceptance='not_assessed')


class Controller:
    """Explicit arm; focus loss, absent device, or invalid data needs a new arm."""
    def __init__(self,device,bindings,inputs,*,glider=False):
        if not bindings or set(bindings)-set(CONTROLS) or any(not isinstance(v,Axis) for v in bindings.values()):
            raise ValueError('Choose calibrated flight axes')
        if len({v.axis for v in bindings.values()})!=len(bindings):raise ValueError('An axis may control only one flight input')
        self.device=device;self.bindings=dict(bindings);self.inputs=inputs;self.glider=glider;self.armed=False

    def arm(self):
        self.device.read() # no authority until connectivity is checked
        self.armed=True

    def release(self):
        self.armed=False;self.inputs.release()

    def poll(self,*,focused=True,base=None):
        if not self.armed:return False
        if not focused:self.release();return False
        try:
            raw=self.device.read()
            values={**(base or {}),**{key:axis.normalize(raw[axis.axis],unipolar=key=='throttle') for key,axis in self.bindings.items()}}
            if self.glider:values['throttle']=0.
            self.inputs.set(values,valid_for_s=.15)
        except Exception:
            self.release();raise
        return True
