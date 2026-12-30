"""Bounded, read-only live navigation observer. No sockets or control outputs.

Producer threads publish poses; only the desktop Tk tick drains and renders.
Arrival timestamps are wall monotonic, never confused with simulator time.
"""
from collections import deque
from copy import deepcopy
import threading
import time

from .protocol import Pose
from .radio_navigation import Receiver

SOURCES = {'none', 'engine-smoke', 'native-session-requested', 'recording-replay', 'cayley-reference',
           'rotary-session', 'fixed-trim', 'freeflight'}
LIMIT = 256


class PoseFeed:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.samples = deque(maxlen=LIMIT)
        self.epoch = 0
        self.sequence = 0
        self.source = 'none'

    def begin(self, source='none'):
        if source not in SOURCES:
            raise ValueError('Unknown pose source')
        with self.lock:
            self.epoch += 1
            self.source = source
            self.samples.clear()
            self.sequence = 0

    def publish(self, pose):
        with self.lock:
            self.sequence += 1
            self.samples.append((self.sequence, pose, self.clock()))

    def drain(self):
        with self.lock:
            batch = (self.epoch, self.source, list(self.samples))
            self.samples.clear()
            return batch


class LiveReceiver:
    def __init__(self, profile):
        self.receiver = Receiver(profile)
        self.profile = self.receiver.profile
        self.settings = dict(nav_khz=0, adf_khz=0, obs_deg=0, gps_ident=None)
        self.history = deque(maxlen=LIMIT)
        self.epoch = None
        self.source = 'none'
        self.sequence = 0
        self.latest_pose = None
        self.arrived = None
        self.result = None
        self.notice = 'Waiting for telemetry'
        self.closed = False
        self.clock_resets = 0
        self.dropped_samples = 0

    def reset_receiver(self, notice):
        self.receiver = Receiver(self.profile)
        self.history.clear()
        self.result = None
        self.notice = notice

    def tune(self, **settings):
        if self.closed:
            return
        # Validate atomically before discarding a valid tune. Do not refresh the
        # receipt timestamp when merely redisplaying an old pose.
        trial = Receiver(self.profile)
        probe = self.latest_pose or Pose(0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        result = trial.update(probe, **settings)
        self.settings = dict(settings)
        self.receiver = trial
        self.history.clear()
        self.result = result if self.latest_pose else None
        self.notice = 'Retuned: new receiver epoch; rates reset'

    def accept(self, batch):
        if self.closed:
            return
        epoch, source, samples = batch
        if epoch != self.epoch:
            self.reset_receiver('New session: waiting for telemetry')
            self.epoch, self.source, self.sequence = epoch, source, 0
            self.latest_pose = self.arrived = None
            self.clock_resets = self.dropped_samples = 0
        for sequence, pose, arrived in samples:
            if sequence <= self.sequence:
                continue
            if sequence != self.sequence + 1:
                self.dropped_samples += sequence-self.sequence-1
                self.reset_receiver('Observer queue overrun: rates reset')
                self.latest_pose = None
            self.sequence = sequence
            try:
                reset = self.latest_pose is not None and pose.t < self.latest_pose.t
                if reset:
                    self.clock_resets += 1
                    self.reset_receiver('Simulation clock reset: new receiver epoch')
                result = self.receiver.update(pose, **self.settings)
            except (ValueError, TypeError, AttributeError, OverflowError) as exc:
                self.reset_receiver('Invalid telemetry: '+str(exc))
                self.latest_pose = None
                self.arrived = arrived
                continue
            if self.notice in ("Waiting for telemetry", "New session: waiting for telemetry"):
                self.notice = "Receiving telemetry"
            self.result, self.latest_pose, self.arrived = result, pose, arrived
            self.history.append(result)

    def snapshot(self, now, *, active, stopped=False, autopilot=None):
        age = None if self.arrived is None else max(0, now-self.arrived)
        state = ('closed' if self.closed else 'session-ended' if not active or stopped else
                 'missing' if self.arrived is None else 'invalid' if self.result is None else
                 'stale' if age > 1 else 'live')
        # A replay never acquires native/live physics identity by passing through
        # the observer. Frame/altitude declarations remain operator-supplied.
        if state == 'live':
            state = {'engine-smoke': 'engine-smoke', 'recording-replay': 'replay', 'cayley-reference': 'reference-playback',
                     'rotary-session': 'rotary-session', 'fixed-trim': 'fixed-trim', 'freeflight': 'freeflight',
                     'native-session-requested': 'native-session-observed' if autopilot and autopilot.get('confirmed_live') else 'unconfirmed-native-session'}.get(self.source, 'unidentified-source')
        return {'telemetry_state': state, 'source': self.source, 'age_s': age,
                'session_epoch': self.epoch, 'notice': self.notice,
                'clock_resets': self.clock_resets, 'dropped_samples': self.dropped_samples,
                'autopilot_observation': deepcopy(autopilot),
                'current_instruments': deepcopy(self.result) if state in ('native-session-observed', 'unconfirmed-native-session',
                    'engine-smoke', 'replay', 'reference-playback', 'rotary-session', 'fixed-trim', 'freeflight') else None,
                'last_sample_t_s': self.latest_pose.t if self.latest_pose else None,
                'control_authority': 'none', 'physics_authority': 'cayley-reference-only' if self.source == 'cayley-reference' else 'unchanged-source-session'}

    def close(self):
        self.closed = True
        self.history.clear()
        self.latest_pose = self.result = None
