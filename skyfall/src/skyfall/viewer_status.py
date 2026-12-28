"""Read-only native-viewer context from the supervisor's existing MAVLink reader.

The UDP display stream never sends commands or opens another MAVLink connection.
Receipt ages are host wall time, separate from pose/simulation time.
"""
import json
import socket
import threading
import time

PORT = 9006
SCHEMA = 1


def _integer(value, low=0, high=65535):
    return type(value) is int and low <= value <= high


class ViewerStatus:
    def __init__(self, session_id, *, clock=time.monotonic):
        if len(session_id) != 32 or any(c not in "0123456789abcdef" for c in session_id):
            raise ValueError("Viewer session id must be 32 lowercase hexadecimal characters")
        self.session_id, self.clock = session_id, clock
        self.lock = threading.Lock()
        self.heartbeat_at = self.text_at = None
        self.mode = "UNKNOWN"
        self.armed = False
        self.mission_seq = self.mission_count = -1
        self.text, self.severity = "", 6
        self.gcs_ready = False
        self.sequence = 0

    def uploaded(self):
        with self.lock: self.gcs_ready = True

    def observe(self, kind, fields):
        """Only source-filtered messages from ObservedConnection enter here."""
        now = self.clock()
        with self.lock:
            if kind == "HEARTBEAT":
                base, mode = fields.get("base_mode"), fields.get("custom_mode")
                if not _integer(base, high=255) or not _integer(mode, high=2**32-1): return
                from pymavlink import mavutil
                self.mode = mavutil.mode_mapping_apm.get(mode, f"MODE {mode}")
                self.armed, self.heartbeat_at = bool(base & 128), now
            elif kind == "MISSION_CURRENT" and _integer(fields.get("seq")):
                self.mission_seq = fields["seq"]
            elif kind == "MISSION_COUNT" and _integer(fields.get("count")):
                self.mission_count = fields["count"]
            elif kind == "STATUSTEXT" and _integer(fields.get("severity"), high=7):
                raw = fields.get("text")
                if not isinstance(raw, str): return
                # Each MAVLink chunk is displayed as observed, never presented as
                # an assembled long message or a new failsafe interpretation.
                chunk = fields.get("chunk_seq", 0)
                message_id = fields.get("id", 0)
                multipart = (_integer(message_id) and message_id > 0) or (_integer(chunk) and chunk > 0)
                prefix = f"[chunk {chunk}] " if multipart and _integer(chunk) else ""
                self.text = (prefix + " ".join("".join(c if c.isprintable() else " " for c in raw).split()))[:180]
                self.severity, self.text_at = fields["severity"], now

    def packet(self):
        with self.lock:
            now = self.clock()
            def age(at): return -1. if at is None else min(1e6, max(0., now - at))
            self.sequence += 1
            return {"schema_version": SCHEMA, "kind": "redpoint-viewer-status",
                    "session": self.session_id, "sequence": self.sequence,
                    "heartbeat_age_s": age(self.heartbeat_at), "mode": self.mode,
                    "armed": self.armed, "mission_seq": self.mission_seq,
                    "mission_count": self.mission_count, "gcs_ready": self.gcs_ready,
                    "text": self.text, "severity": self.severity, "text_age_s": age(self.text_at)}


class StatusPublisher:
    def __init__(self, state):
        self.state = state
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.setblocking(False)
        self.sent = self.errors = 0

    def send(self):
        data = json.dumps(self.state.packet(), ensure_ascii=True, allow_nan=False,
                          separators=(",", ":")).encode("ascii")
        if len(data) > 4096: raise ValueError("Viewer status packet exceeds 4096 bytes")
        try:
            self.socket.sendto(data, ("127.0.0.1", PORT))
            self.sent += 1
        except OSError:
            # Loss of display context must not become a flight-control command.
            # The viewer independently marks stale context; counts remain in run.json.
            self.errors += 1

    def close(self): self.socket.close()
