"""Real loopback transport and source/freshness tests; not Unreal rendering tests."""
import json
import socket
import threading
from types import SimpleNamespace

import pytest

from redpoint import session, viewer_status
from redpoint.mission import ObservedConnection
from redpoint.scenario import default_scenario, validate_scenario


def test_context_starts_unknown_and_ages_do_not_follow_simulation_time():
    clock = [100.]
    state = viewer_status.ViewerStatus("a"*32, clock=lambda: clock[0])
    packet = state.packet()
    assert packet["heartbeat_age_s"] == -1 and packet["mission_seq"] == -1
    assert packet["mode"] == "UNKNOWN" and not packet["gcs_ready"]
    state.observe("HEARTBEAT", {"base_mode": 128, "custom_mode": 10})
    state.observe("STATUSTEXT", {"severity": 4, "text": "Radio failsafe"})
    state.observe("MISSION_CURRENT", {"seq": 3})
    state.observe("MISSION_COUNT", {"count": 7})
    state.uploaded()
    clock[0] += 4
    packet = state.packet()
    assert packet["mode"] == "AUTO" and packet["armed"]
    assert packet["heartbeat_age_s"] == packet["text_age_s"] == 4
    assert packet["mission_seq"] == 3 and packet["mission_count"] == 7 and packet["gcs_ready"]
    state.observe("HEARTBEAT", {"base_mode": 0, "custom_mode": 11})
    packet = state.packet()
    assert packet["mode"] == "RTL" and not packet["armed"]
    assert packet["heartbeat_age_s"] == 0 and packet["text_age_s"] == 4


def test_actual_mavlink_duplicate_heartbeat_refreshes_display_but_not_journal():
    from pymavlink import mavutil
    raw = mavutil.mavlink_connection("udpin:127.0.0.1:0", source_system=254)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    class Wire:
        def write(self, data): sock.sendto(data, raw.port.getsockname())
    wire = mavutil.mavlink.MAVLink(Wire(), srcSystem=1, srcComponent=1)
    clock = [0.]
    state = viewer_status.ViewerStatus("b"*32, clock=lambda: clock[0])
    events = []
    link = ObservedConnection(raw, threading.Event(), lambda k, d: events.append(d), on_observation=state.observe)
    try:
        wire.heartbeat_send(1, 3, 128, 10, 4)
        assert link.wait_heartbeat(timeout=2)
        clock[0] = 2
        wire.srcSystem, wire.srcComponent = 255, 190
        wire.heartbeat_send(6, 8, 0, 0, 0)
        wire.statustext_send(0, b"Foreign critical text")
        wire.srcSystem, wire.srcComponent = 1, 1
        wire.heartbeat_send(1, 3, 128, 10, 4)
        assert link.wait_heartbeat(timeout=2)
        assert len(events) == 1  # State transition journal stays deduplicated.
        packet = state.packet()
        assert packet["armed"] and packet["mode"] == "AUTO" and packet["heartbeat_age_s"] == 0
        assert packet["text"] == ""
        wire.statustext_send(4, b"Radio failsafe")
        assert link.recv_match(type="STATUSTEXT", blocking=True, timeout=2)
        assert state.packet()["text"] == "Radio failsafe"
        assert "id" not in events[-1]["fields"]  # v1 class id is not a payload field.
        from pymavlink.dialects.v20 import ardupilotmega
        # Exercise a v2 decoder as well; a v1 dialect omits extension payloads.
        raw.mav = ardupilotmega.MAVLink(raw, srcSystem=254)
        wire_v2 = ardupilotmega.MAVLink(Wire(), srcSystem=1, srcComponent=1)
        wire_v2.statustext_send(4, b"First long-message chunk", id=42, chunk_seq=0)
        assert link.recv_match(type="STATUSTEXT", blocking=True, timeout=2)
        assert state.packet()["text"] == "[chunk 0] First long-message chunk"
        assert events[-1]["fields"]["id"] == 42
    finally:
        link.close(); sock.close()


@pytest.mark.parametrize("fields", [{"base_mode": True, "custom_mode": 10},
    {"base_mode": 128, "custom_mode": float("nan")}, {"base_mode": 256, "custom_mode": 10}])
def test_invalid_heartbeat_cannot_fabricate_observed_state(fields):
    state = viewer_status.ViewerStatus("a"*32)
    state.observe("HEARTBEAT", fields)
    assert state.packet()["heartbeat_age_s"] == -1


@pytest.mark.parametrize("chunk", [0, 1])
def test_display_text_is_bounded_sanitized_and_identifies_partial_chunks(chunk):
    state = viewer_status.ViewerStatus("c"*32)
    state.observe("STATUSTEXT", {"severity": 3, "text": "\0\nContinued\t" + "\u2603"*200, "id": 42, "chunk_seq": chunk})
    packet = state.packet()
    assert packet["text"].startswith(f"[chunk {chunk}] Continued ")
    assert len(packet["text"]) == 180 and packet["text"].isprintable()
    assert packet["severity"] == 3


def test_udp_publisher_is_read_only_bounded_and_closes_socket(monkeypatch):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.bind(("127.0.0.1", 0)); receiver.settimeout(2)
        monkeypatch.setattr(viewer_status, "PORT", receiver.getsockname()[1])
        state = viewer_status.ViewerStatus("d"*32)
        publisher = viewer_status.StatusPublisher(state)
        try:
            publisher.send()
            raw, sender = receiver.recvfrom(4097)
            first = json.loads(raw)
            assert len(raw) <= 4096 and sender[0] == "127.0.0.1"
            assert first["kind"] == "redpoint-viewer-status" and first["session"] == "d"*32
            state.observe("HEARTBEAT", {"base_mode": 0, "custom_mode": 999})
            publisher.send()
            second = json.loads(receiver.recvfrom(4097)[0])
            assert second["mode"] == "MODE 999" and second["sequence"] == first["sequence"]+1
            assert publisher.sent == 2 and publisher.errors == 0
        finally: publisher.close()
        publisher.send()  # Failed display send is counted, not promoted to flight control.
        assert publisher.errors == 1 and publisher.socket.fileno() == -1


def test_native_readiness_requires_both_pose_and_context_listeners():
    running = SimpleNamespace(poll=lambda: None)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as poses:
        poses.bind(("127.0.0.1", 9003))
        with pytest.raises(TimeoutError): session.wait_for_viewer(running, threading.Event(), timeout=0, viewer_status=True)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as context:
            context.bind(("127.0.0.1", 9006))
            assert session.wait_for_viewer(running, threading.Event(), timeout=0, viewer_status=True)
            with pytest.raises(OSError, match="9006"):
                session.ports_available(timeout=0, viewer_status=True)
    session.ports_available(timeout=0, viewer=True, viewer_status=True)


@pytest.mark.parametrize("value", ["yes", 1, True])
def test_context_requires_an_explicit_native_viewer(value):
    scenario = default_scenario(); scenario["viewer_status"] = value
    with pytest.raises(ValueError): validate_scenario(scenario)
