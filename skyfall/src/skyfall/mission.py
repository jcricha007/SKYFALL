"""Bounded MAVLink mission transfer and normal arming for a locally owned SITL."""
import math
import time


class ObservedConnection:
    """Read all messages once so filtered waits cannot discard mission evidence."""
    FIELDS = {
        "HEARTBEAT": ("base_mode", "custom_mode", "system_status", "type", "autopilot"),
        "MISSION_CURRENT": ("seq", "total", "mission_state", "mission_mode", "mission_id"),
        "MISSION_ITEM_REACHED": ("seq",),
        "COMMAND_ACK": ("command", "result", "progress", "result_param2"),
        "MISSION_ACK": ("type", "mission_type"),
        "MISSION_COUNT": ("count", "mission_type"),
        "MISSION_REQUEST": ("seq", "mission_type"),
        "MISSION_REQUEST_INT": ("seq", "mission_type"),
        "STATUSTEXT": ("severity", "text", "id", "chunk_seq"),
    }
    TELEMETRY_FIELDS = {
        "ATTITUDE": ("time_boot_ms", "roll", "pitch", "yaw", "rollspeed", "pitchspeed", "yawspeed"),
        "VFR_HUD": ("airspeed", "groundspeed", "heading", "throttle", "alt", "climb"),
        "GLOBAL_POSITION_INT": ("time_boot_ms", "lat", "lon", "alt", "relative_alt", "vx", "vy", "vz"),
        "GPS_RAW_INT": ("fix_type", "satellites_visible"),
        "EKF_STATUS_REPORT": ("flags",),
    }

    def __init__(self, connection, stop_event, on_event=None, clock=None, heartbeat_timeout=15,
                 on_observation=None):
        self.connection, self.stop_event = connection, stop_event
        self.on_event = on_event or (lambda kind, data: None)
        self.on_observation = on_observation or (lambda kind, fields: None)
        self.clock = clock or time.monotonic
        self.heartbeat_timeout = heartbeat_timeout
        self.source = None
        self.last_heartbeat = None
        self.previous = {}

    def __getattr__(self, name): return getattr(self.connection, name)

    def wait_heartbeat(self, timeout=15):
        return self.recv_match(type="HEARTBEAT", blocking=True, timeout=timeout)

    def recv_match(self, type=None, blocking=False, timeout=1):
        wanted = {type} if isinstance(type, str) else set(type or [])
        end = self.clock() + timeout
        while True:
            if self.stop_event.is_set(): raise InterruptedError("Mission cancelled")
            now = self.clock()
            if self.last_heartbeat is not None and now - self.last_heartbeat > self.heartbeat_timeout:
                raise TimeoutError(f"SITL heartbeat silent for {self.heartbeat_timeout:g} host seconds")
            if now >= end: return None
            msg = self.connection.recv_match(blocking=blocking, timeout=min(.5, end - now))
            if msg is None:
                if not blocking: return None
                continue
            kind = msg.get_type()
            source = (msg.get_srcSystem(), msg.get_srcComponent())
            if self.source is None:
                # Bind to the autopilot heartbeat, never a routed GCS heartbeat.
                if kind != "HEARTBEAT" or source[1] != 1 or getattr(msg, "autopilot", 8) == 8:
                    continue
                self.source = source
                self.connection.target_system, self.connection.target_component = source
            if source != self.source: continue
            if kind == "HEARTBEAT": self.last_heartbeat = self.clock()
            if kind in self.FIELDS or kind in self.TELEMETRY_FIELDS:
                # Payload fields only: MAVLink 1 STATUSTEXT exposes class-level
                # `id=253`, which is not MAVLink 2's text-chunk extension field.
                payload_fields = msg.get_fieldnames()
                fields = {key: getattr(msg, key) for key in self.FIELDS.get(kind, self.TELEMETRY_FIELDS.get(kind, ())) if key in payload_fields}
                fields = {key: value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
                          for key, value in fields.items()}
                # Display freshness needs every receipt, even when the journal
                # intentionally deduplicates unchanged heartbeat/current state.
                self.on_observation(kind, fields)
                # Keep state transitions; do not fill the journal with identical 1 Hz state reports.
                if kind in self.FIELDS and (kind not in {"HEARTBEAT", "MISSION_CURRENT"} or fields != self.previous.get(kind)):
                    self.on_event("mavlink.message", {"message_type": kind, "source_system": source[0],
                                                      "source_component": source[1], "fields": fields})
                    self.previous[kind] = fields
            if not wanted or kind in wanted: return msg


def mission_items(p):
    home, mission = p["environment"]["home"], p["test_mission"]
    def item(cmd, n=0, e=0, alt=0, pitch=0):
        lat = home["lat"] + n/111319.5
        lon = home["lon"] + e/(111319.5*math.cos(math.radians(home["lat"])))
        return (cmd, pitch, round(lat*1e7), round(lon*1e7), alt)
    items = [item(16), item(22, 0, 60, mission["takeoff_alt_m"], mission["takeoff_pitch_deg"])]
    for i, point in enumerate(mission["waypoints"]):
        # The inherited baseline leaves RTL_AUTOLAND disabled. Current Plane
        # rejects normal arming if DO_LAND_START is present in that case. The
        # AUTO approach/landing needs no RTL marker; keep its coordinates intact.
        if i == len(mission["waypoints"])-1 and p["autopilot"]["params"].get("RTL_AUTOLAND", 0) != 0:
            items.append(item(189, *point))
        items.append(item(16, *point))
    items.append(item(21, *mission["land"]))
    return items


def transfer(mav, items, timeout=30, stop_event=None):
    """Accept success only after every item is requested, ACK accepted, and count read back."""
    system, component = mav.target_system, mav.target_component
    mav.mav.mission_count_send(system, component, len(items))
    end = time.monotonic() + timeout
    sent = set()
    while time.monotonic() < end:
        if stop_event is not None and stop_event.is_set(): raise InterruptedError("Mission cancelled")
        msg = mav.recv_match(type=["MISSION_REQUEST", "MISSION_REQUEST_INT", "MISSION_ACK"], blocking=True, timeout=1)
        if msg is None: continue
        if msg.get_srcSystem() != system or msg.get_srcComponent() != component: continue
        if msg.get_type() == "MISSION_ACK":
            if msg.type != 0: raise RuntimeError(f"Mission rejected, ACK={msg.type}")
            if len(sent) != len(items): raise RuntimeError("Premature mission ACK")
            break
        seq = msg.seq
        if not 0 <= seq < len(items): raise RuntimeError("Invalid mission sequence request")
        command, pitch, lat, lon, altitude, *extra = items[seq]
        p2, p3 = extra if extra else (0, 0)
        if msg.get_type() == "MISSION_REQUEST_INT":
            mav.mav.mission_item_int_send(system, component, seq, 6, command, int(seq == 1), 1,
                                         pitch, p2, p3, 0, lat, lon, altitude)
        else:
            mav.mav.mission_item_send(system, component, seq, 3, command, int(seq == 1), 1,
                                     pitch, p2, p3, 0, lat/1e7, lon/1e7, altitude)
        sent.add(seq)
    else: raise TimeoutError("Mission upload timed out; disconnect Mission Planner and retry")
    mav.mav.mission_request_list_send(system, component)
    end = time.monotonic() + min(timeout, 10)
    while time.monotonic() < end:
        if stop_event is not None and stop_event.is_set(): raise InterruptedError("Mission cancelled")
        count = mav.recv_match(type="MISSION_COUNT", blocking=True, timeout=1)
        if count and count.get_srcSystem() == system and count.get_srcComponent() == component:
            if count.count != len(items): raise RuntimeError("Mission count verification failed")
            return
    raise TimeoutError("Mission read-back timed out")


def fly(p, stop_event, emit=lambda text: None, on_uploaded=None, on_event=None, on_observation=None, director=None):
    from pymavlink import mavutil
    on_event = on_event or (lambda kind, data: None)
    def observed(kind, fields):
        if director: director.observe(kind, fields)
        if on_observation: on_observation(kind, fields)
    deadline = time.monotonic()+15
    while True:
        if stop_event.is_set(): return "cancelled"
        try:
            connection = mavutil.mavlink_connection("tcp:127.0.0.1:5763", source_system=255 if director else 254, retries=1)
            mav = ObservedConnection(connection, stop_event, on_event, on_observation=observed)
            break
        except OSError:
            if stop_event.wait(.2): return "cancelled"
            if time.monotonic() >= deadline: raise

    try:
        heartbeat = mav.wait_heartbeat(timeout=15)
        if heartbeat is None: raise TimeoutError("No SITL heartbeat")
        # The controller is reachable only on the port of the process started by the supervisor.
        mav.mav.heartbeat_send(6, 8, 0, 0, 0)
        mav.mav.request_data_stream_send(mav.target_system, mav.target_component, 0, 10, 1)
        # A TCP listener/heartbeat can appear before a fresh SITL finishes boot
        # and initializes mission storage. Wait for readiness before uploading.
        emit("Waiting for GPS/EKF readiness before mission upload")
        end = time.monotonic()+120
        ready = False
        while time.monotonic() < end and not stop_event.is_set():
            msg = mav.recv_match(type=["STATUSTEXT", "EKF_STATUS_REPORT"], blocking=True, timeout=.5)
            mav.mav.heartbeat_send(6, 8, 0, 0, 0)
            if msg and msg.get_type() == "EKF_STATUS_REPORT":
                if msg.flags & 55 == 55: ready = True; break
            elif msg:
                emit(str(msg.text))
        if stop_event.is_set(): return "cancelled"
        if not ready: raise TimeoutError("EKF did not become GPS-ready")
        if director and director.mode == "connectivity":
            return director.probe(mav, p, stop_event, emit, on_event)
        if director:
            from .flight_modes import flight_plan
            items, _ = flight_plan(p, director.mode)
        else: items = mission_items(p)
        on_event("mission.plan", {"frame": "MAV_FRAME_GLOBAL_RELATIVE_ALT_INT", "items": [
            {"seq": seq, "command": item[0], "pitch_deg": item[1],
             "latitude_e7": item[2], "longitude_e7": item[3], "altitude_m": item[4],
             "param2": item[5] if len(item) > 5 else 0, "param3": item[6] if len(item) > 6 else 0}
            for seq, item in enumerate(items)]})
        transfer(mav, items, stop_event=stop_event)
        on_event("mission.uploaded", {"count": len(items), "verification": "requests-ack-count"})
        emit("Mission uploaded and count verified")
        if on_uploaded is not None: on_uploaded()
        # Normal arm request, no force-arm magic value.
        mav.mav.command_long_send(mav.target_system, mav.target_component, 400, 0, 1, 0, 0, 0, 0, 0, 0)
        end = time.monotonic()+30
        next_arm = time.monotonic()+2
        arming_messages = []
        armed = False
        while time.monotonic() < end:
            if stop_event.is_set(): return "cancelled"
            mav.mav.heartbeat_send(6, 8, 0, 0, 0)
            if time.monotonic() >= next_arm:
                mav.mav.command_long_send(mav.target_system, mav.target_component, 400, 0, 1, 0, 0, 0, 0, 0, 0)
                next_arm = time.monotonic()+2
            msg = mav.recv_match(type=["COMMAND_ACK", "HEARTBEAT", "STATUSTEXT"], blocking=True, timeout=.5)
            if msg and msg.get_type() == "STATUSTEXT":
                arming_messages.append(str(msg.text))
                emit(str(msg.text))
            elif msg and msg.get_type() == "COMMAND_ACK" and msg.command == 400 and msg.result != 0:
                emit(f"Normal arm ACK={msg.result}; waiting for prearm readiness")
            elif msg and msg.get_type() == "HEARTBEAT" and msg.base_mode & 128:
                armed = True
                break
        if not armed: raise TimeoutError(f"Normal arming did not complete: {'; '.join(arming_messages[-5:])}")
        mav.set_mode_apm("AUTO")
        end = time.monotonic()+10
        while time.monotonic() < end:
            if stop_event.is_set(): return "cancelled"
            hb = mav.recv_match(type="HEARTBEAT", blocking=True, timeout=.5)
            if hb and hb.custom_mode == 10 and hb.base_mode & 128: break
        else: raise RuntimeError("SITL did not confirm armed AUTO mode")
        emit("Armed AUTO confirmed; flying simulation mission")
        if director:
            return director.run(mav, p, stop_event, emit, on_event)
        end = time.monotonic()+p["test_mission"]["timeout_s"]
        while time.monotonic() < end and not stop_event.is_set():
            mav.mav.heartbeat_send(6, 8, 0, 0, 0)
            msg = mav.recv_match(type=["HEARTBEAT", "STATUSTEXT"], blocking=True, timeout=.5)
            if msg and msg.get_type() == "STATUSTEXT": emit(str(msg.text))
            if msg and msg.get_type() == "HEARTBEAT" and not msg.base_mode & 128:
                return "disarmed"
        if stop_event.is_set(): return "cancelled"
        raise TimeoutError("Mission did not disarm within its configured wall-clock timeout")
    except InterruptedError:
        if stop_event.is_set(): return "cancelled"
        raise
    finally: mav.close()
