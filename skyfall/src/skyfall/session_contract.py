"""Backend-neutral identity, lifecycle and telemetry contract; one physics authority."""
from copy import deepcopy
import hashlib
import json
import time
import uuid
from .protocol import Pose

CAPABILITIES={
    'native':dict(authority='JSBSim-ArduPlane',controls=['roll','pitch','yaw','throttle'],pause=False,time_scale=False),
    'engine-smoke':dict(authority='JSBSim-smoke',controls=[],pause=False,time_scale=False),
    'reference-live':dict(authority='cayley-reference-only',controls=['roll','pitch','yaw','throttle','trim','flaps'],pause=True,time_scale=True),
    'replay':dict(authority='recorded-poses-only',controls=[],pause=False,time_scale=True),
}


class SessionContract:
    def __init__(self,backend,identity):
        if backend not in CAPABILITIES:raise ValueError('Unknown session backend')
        self.backend=backend;self.identity=deepcopy(identity);self.epoch=uuid.uuid4().hex
        self.capabilities=deepcopy(CAPABILITIES[backend]);self.state='created';self.sequence=0;self.last_time=None
        if backend=='reference-live' and identity.get('aircraft')=='ask21':self.capabilities['controls'].remove('throttle')
        self.identity_hash=hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
        self.events=[]

    def transition(self,state,*,error=None):
        allowed={'created':{'running','failed','stopped'},'running':{'completed','stopped','failed'}}
        if state not in allowed.get(self.state,set()):raise ValueError('Invalid session lifecycle transition')
        self.state=state;self.events.append(dict(state=state,wall_monotonic_s=time.monotonic(),error=error))

    def sample(self,pose,epoch):
        if epoch!=self.epoch:raise ValueError('Late telemetry from a different session epoch')
        if self.state!='running':raise ValueError('Telemetry outside a running session')
        Pose.decode(pose.encode()) # unchanged, finite 52-byte compatibility boundary
        if self.last_time is not None and pose.t<self.last_time:raise ValueError('Session simulation clock regressed')
        self.last_time=pose.t;self.sequence+=1
        return dict(protocol=1,epoch=self.epoch,sequence=self.sequence,backend=self.backend,pose=pose.dict())

    def require(self,operation):
        if operation not in ('pause','time_scale') or not self.capabilities[operation]:raise ValueError('Operation unavailable for this backend')

    def snapshot(self):
        return dict(protocol=1,kind='redpoint-flight-session',backend=self.backend,epoch=self.epoch,
                    identity=deepcopy(self.identity),identity_sha256=self.identity_hash,capabilities=deepcopy(self.capabilities),
                    state=self.state,sequence=self.sequence,simulation_time_s=self.last_time,events=deepcopy(self.events),
                    physical_qualification='not_assessed')
