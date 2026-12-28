"""Read-only receivers over REDPOINT NED pose recordings, never flight controls.

Receiver geometry adapted from Cayley js/nav.js, MIT (c) 2026 Lionel Mora.
See THIRD_PARTY_NOTICES.md and the unchanged Cayley LICENSE. Local station data
and magnetic variation are operator declarations, not certified navigation data.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

from .protocol import Pose
from .telemetry import read_poses

NM = 1852.0
SOURCE_COMMIT = '2d52a5b76208c19d9dcd18ac1a3f954e859f6948'
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_POSES = 100000


def number(value, name, low=-1e7, high=1e7):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and low <= value <= high
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f'{name} must be finite in [{low}, {high}]')
    return value


def exact(obj, keys, name):
    if not isinstance(obj, dict) or set(obj) != set(keys.split()):
        raise ValueError(f'{name} requires exactly: {keys}')


def label(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 240:
        raise ValueError(f'{name} must be a nonempty string of at most 240 characters')


def validate_profile(profile):
    exact(profile, 'schema_version frame_note home_altitude_m variation_deg source stations fixes', 'Navigation profile')
    if type(profile['schema_version']) is not int or profile['schema_version'] != 1:
        raise ValueError('Unsupported navigation profile version')
    for key in ('frame_note', 'source'):
        label(profile[key], key)
    number(profile['home_altitude_m'], 'home altitude', -500, 9000)
    number(profile['variation_deg'], 'east-positive magnetic variation', -180, 180)
    for group in ('stations', 'fixes'):
        if not isinstance(profile[group], list) or len(profile[group]) > 256:
            raise ValueError(f'{group} must be a list of at most 256 records')
        seen = set()
        for item in profile[group]:
            common = 'ident north_m east_m'
            keys = common if group == 'fixes' else common + ' altitude_m kind frequency_khz range_nm mast_m variation_deg synthetic course_true_deg gs_angle_deg'
            exact(item, keys, group)
            label(item['ident'], 'ident')
            if item['ident'] in seen:
                raise ValueError('Duplicate identifier')
            seen.add(item['ident'])
            for field in ('north_m', 'east_m'):
                number(item[field], field, -300000, 300000)
            if math.hypot(item['north_m'], item['east_m']) > 300000:
                raise ValueError('Navigation points must stay within 300 km of home')
            if group == 'fixes':
                continue
            if item['kind'] not in ('vor', 'vor-dme', 'dme', 'ndb', 'ils'):
                raise ValueError('Unsupported station kind')
            if type(item['synthetic']) is not bool:
                raise ValueError('synthetic must be boolean')
            if item['kind'] == 'ils' and not item['synthetic']:
                raise ValueError('Only explicitly synthetic ILS is supported')
            number(item['frequency_khz'], 'frequency', 150, 117950)
            frequency = item['frequency_khz']
            if item['kind'] == 'ndb':
                if not 150 <= frequency < 1800:
                    raise ValueError('NDB frequency must be 150..<1800 kHz')
            elif not (108000 <= frequency <= 117950 and frequency % 50 == 0):
                raise ValueError('VHF frequency must be a 50 kHz channel from 108000..117950 kHz')
            number(item['altitude_m'], 'station MSL altitude', -500, 9000)
            number(item['range_nm'], 'declared service range', .01, 200)
            number(item['mast_m'], 'mast height', 0, 1000)
            number(item['variation_deg'], 'station variation', -180, 180)
            number(item['course_true_deg'], 'ILS inbound true course', 0, 360)
            number(item['gs_angle_deg'], 'ILS glide angle', 1, 10)
    return deepcopy(profile)


def wrap(value):
    return value % 360


def signed(value):
    return (value + 180) % 360 - 180


def dots(error, full_scale):
    return max(-5, min(5, -5 * error / full_scale))


def _received(station, north, east, altitude):
    distance = math.hypot(north - station['north_m'], east - station['east_m'])
    if distance > station['range_nm'] * NM:
        return False
    if station['kind'] != 'ndb':
        # Cayley's smooth-earth 4/3 refraction approximation. No terrain mask.
        datum = min(altitude, station['altitude_m'])
        horizon = 4122 * (math.sqrt(max(0, altitude - datum)) +
                          math.sqrt(max(0, station['altitude_m'] + station['mast_m'] - datum)))
        if distance > horizon:
            return False
    return True


class Receiver:
    """Stateful direct-to origin and finite-difference instruments; no IO/control.

    New receivers start new epochs. Clock reversal, >1 s gaps, tuning changes and
    implausible position jumps discard rates. Scrubbing should use a new receiver.
    """
    def __init__(self, profile):
        self.profile = validate_profile(profile)
        self.previous = None
        self.gps_origin = None
        self.last_target = None
        self.last_tuning = None
        self.last_dme = None

    def update(self, pose, *, nav_khz=0, adf_khz=0, obs_deg=0, gps_ident=None):
        if not isinstance(pose, Pose):
            raise ValueError('Expected REDPOINT Pose')
        for key, value in pose.dict().items():
            number(value, key, -1e8, 1e8)
        if pose.t < 0 or type(pose.phase) is not int or pose.phase not in range(4):
            raise ValueError('Invalid pose time or phase')
        if math.hypot(pose.north, pose.east) > 300000:
            raise ValueError('Pose exceeds 300 km local navigation frame')
        number(nav_khz, 'NAV tuning', 0, 117950)
        number(adf_khz, 'ADF tuning', 0, 1800)
        number(obs_deg, 'OBS', 0, 360)
        if gps_ident is not None and not any(f['ident'] == gps_ident for f in self.profile['fixes']):
            raise ValueError('Unknown GPS fix')
        p = self.profile
        altitude = p['home_altitude_m'] - pose.down
        prev = self.previous
        dt = pose.t - prev.t if prev else 0
        distance = math.hypot(pose.north - prev.north, pose.east - prev.east) if prev else 0
        jump = math.hypot(distance, pose.down-prev.down) if prev else 0
        continuous = prev is not None and 0 < dt <= 1 and jump <= 150 * dt + 20
        gs = distance / dt if continuous else None
        vsi = (prev.down - pose.down) / dt if continuous else None
        if prev and not continuous and pose.t != prev.t:
            self.gps_origin = None
        self.previous = pose
        heading = wrap(math.degrees(pose.yaw))
        result = {'schema_version': 1, 't_s': pose.t, 'authority': 'read-only-pose-instruments',
                  'instruments': {'roll_deg': math.degrees(pose.roll), 'pitch_deg': math.degrees(pose.pitch),
                      'heading_true_deg': heading, 'heading_magnetic_deg': wrap(heading - p['variation_deg']),
                      'altitude_msl_m': altitude, 'height_above_home_m': -pose.down,
                      'airspeed_channel_mps': pose.airspeed, 'airspeed_kind': 'unspecified-pose-channel',
                      'groundspeed_mps': gs, 'vertical_speed_mps': vsi,
                      'qnh_altimeter_m': None, 'turn_rate_deg_s': None, 'slip_ball': None},
                  'nav': {'valid': False, 'reason': 'no_reception', 'ident': None, 'dots': None,
                          'dme_nm': None, 'dme_closing_mps': None, 'dme_minutes': None,
                          'gs_valid': False, 'gs_dots': None},
                  'adf': {'valid': False, 'ident': None, 'relative_deg': None, 'bearing_magnetic_deg': None},
                  'gps': {'valid': False, 'ident': None}}
        stations = p['stations']
        def pick(khz, kinds):
            candidates = [s for s in stations if s['kind'] in kinds and s['frequency_khz'] == khz
                          and _received(s, pose.north, pose.east, altitude)]
            return min(candidates, key=lambda s: math.hypot(pose.north-s['north_m'], pose.east-s['east_m'])) if candidates else None
        s = pick(nav_khz, ('vor', 'vor-dme', 'dme', 'ils'))
        tuning = (nav_khz, s['ident'] if s else None)
        o = result['nav']
        slant = None
        if s:
            rn, re = pose.north-s['north_m'], pose.east-s['east_m']
            horizontal = math.hypot(rn, re)
            radial = wrap(math.degrees(math.atan2(re, rn)) - s['variation_deg'])
            o.update(ident=s['ident'], kind=s['kind'], synthetic=s['synthetic'], radial_magnetic_deg=radial,
                     bearing_magnetic_deg=wrap(radial+180), obs_magnetic_deg=obs_deg)
            if s['kind'] in ('vor', 'vor-dme'):
                delta = signed(radial - obs_deg)
                error = delta if abs(delta) <= 90 else math.copysign(180-abs(delta), delta)
                valid = horizontal > 0 and math.degrees(math.atan2(altitude-s['altitude_m'], horizontal)) < 60
                o.update(valid=valid, reason=None if valid else 'cone_of_confusion',
                         dots=dots(error, 10) if valid else None,
                         to_from='FROM' if abs(delta)<85 else 'TO' if abs(delta)>95 else 'AMBIGUOUS')
            elif s['kind'] == 'ils':
                course = math.radians(s['course_true_deg'])
                along = rn*math.cos(course) + re*math.sin(course)
                right = re*math.cos(course) - rn*math.sin(course)
                off = math.degrees(math.atan2(abs(right), abs(along)))
                # Deliberately front-course-only. Synthetic station is a shared
                # LOC/GS/DME reference, not a surveyed multi-aerial installation.
                valid = along < 0 and ((off <= 10 and horizontal <= 25*NM) or
                                               (off <= 35 and horizontal <= 17*NM))
                angle = math.degrees(math.atan2(altitude-s['altitude_m'], horizontal))
                path = s['gs_angle_deg']
                gs_valid = valid and off <= 8 and horizontal <= 10*NM and .45*path <= angle <= 1.75*path
                o.update(valid=valid, reason=None if valid else 'outside_front_course',
                         course_true_deg=s['course_true_deg'],
                         dots=dots(math.copysign(off, right), 2.5) if valid else None,
                         gs_valid=gs_valid, gs_dots=dots(angle-path, .7) if gs_valid else None,
                         to_from='TO' if valid else None)
            else:
                o.update(reason='distance_only')
            if s['kind'] in ('vor-dme', 'dme', 'ils'):
                slant = math.hypot(horizontal, altitude-s['altitude_m'])
                closing = (self.last_dme-slant)/dt if continuous and self.last_dme is not None and tuning == self.last_tuning else None
                o.update(dme_nm=slant/NM, dme_closing_mps=closing,
                         dme_minutes=slant/closing/60 if closing is not None and closing>2.5 else None)
        self.last_tuning, self.last_dme = tuning, slant
        s = pick(adf_khz, ('ndb',))
        if s:
            bearing = wrap(math.degrees(math.atan2(s['east_m']-pose.east, s['north_m']-pose.north)))
            dist = math.hypot(s['east_m']-pose.east, s['north_m']-pose.north)
            result['adf'].update(valid=dist>0, ident=s['ident'],
                relative_deg=wrap(bearing-heading) if dist>0 else None,
                bearing_magnetic_deg=wrap(bearing-s['variation_deg']) if dist>0 else None)
        if gps_ident != self.last_target:
            self.gps_origin = None
        self.last_target = gps_ident
        if gps_ident:
            target = next(f for f in p['fixes'] if f['ident'] == gps_ident)
            if self.gps_origin is None:
                self.gps_origin = (pose.north, pose.east)
            dn, de = target['north_m']-pose.north, target['east_m']-pose.east
            distance = math.hypot(dn, de)
            fn, fe = self.gps_origin
            leg_valid = math.hypot(target['east_m']-fe, target['north_m']-fn) >= 1
            leg = math.atan2(target['east_m']-fe, target['north_m']-fn)
            right = -de*math.cos(leg) + dn*math.sin(leg)
            remaining = dn*math.cos(leg) + de*math.sin(leg)
            bearing = wrap(math.degrees(math.atan2(de, dn)))
            result['gps'].update(valid=True, ident=gps_ident, arrived=distance<1,
                bearing_true_deg=bearing if distance>=1 else None,
                bearing_magnetic_deg=wrap(bearing-p['variation_deg']) if distance>=1 else None,
                desired_track_true_deg=wrap(math.degrees(leg)) if leg_valid else None, distance_nm=distance/NM,
                cross_track_nm=right/NM if leg_valid else None, dots=dots(right, NM) if leg_valid else None,
                to_from=('TO' if remaining>=0 else 'FROM') if leg_valid else None,
                ete_minutes=distance/gs/60 if gs is not None and gs>5 else None)
        return result


def load_recording(path):
    path = Path(path)
    if path.stat().st_size > MAX_INPUT_BYTES:
        raise ValueError('Cockpit recording exceeds 32 MiB')
    poses = []
    for pose in read_poses(path):
        poses.append(pose)
        if len(poses) > MAX_POSES:
            raise ValueError('Cockpit recording exceeds 100,000 poses; select a shorter recording')
    if not poses:
        raise ValueError('Recording is empty')
    return poses


def load_profile(path):
    path = Path(path)
    if path.stat().st_size > 1024*1024:
        raise ValueError('Navigation profile exceeds 1 MiB')
    return validate_profile(json.loads(path.read_text(encoding='utf-8-sig')))


def main(argv=None):
    parser = argparse.ArgumentParser(description='Read-only REDPOINT pose navigation instruments; not real navigation')
    parser.add_argument('poses', type=Path)
    parser.add_argument('profile', type=Path)
    parser.add_argument('--nav-khz', type=float, default=0)
    parser.add_argument('--adf-khz', type=float, default=0)
    parser.add_argument('--obs', type=float, default=0)
    parser.add_argument('--gps')
    parser.add_argument('--cockpit', action='store_true')
    args = parser.parse_args(argv)
    profile, poses = load_profile(args.profile), load_recording(args.poses)
    if args.cockpit:
        import tkinter as tk
        from .radio_navigation_ui import Cockpit
        root = tk.Tk(); root.withdraw()
        window = Cockpit(root, poses, profile, str(args.poses), initial=dict(
            nav_khz=args.nav_khz, adf_khz=args.adf_khz, obs_deg=args.obs, gps_ident=args.gps))
        window.window.protocol('WM_DELETE_WINDOW', root.destroy)
        root.mainloop()
    else:
        receiver = Receiver(profile)
        print(json.dumps({'kind': 'redpoint-navigation-recording', 'schema_version': 1,
            'pose_sha256': hashlib.sha256(args.poses.read_bytes()).hexdigest(),
            'profile': profile, 'receiver_reference_commit': SOURCE_COMMIT,
            'aircraft_accuracy': 'unvalidated', 'control_authority': 'none'}))
        for pose in poses:
            print(json.dumps(receiver.update(pose, nav_khz=args.nav_khz, adf_khz=args.adf_khz,
                                             obs_deg=args.obs, gps_ident=args.gps), allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
