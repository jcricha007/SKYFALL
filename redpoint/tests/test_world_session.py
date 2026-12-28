"""Live scene/status/journal integration; external native runtimes are simulated."""
import json
import sys
import threading
from types import SimpleNamespace

import pytest

from redpoint import mission, session, world
from redpoint.flight_events import EVENT_FILE, inspect_flight_events
from redpoint.model import write_json
from redpoint.scenario import default_scenario


@pytest.mark.parametrize("site_id", ["china-lake", "dix-park"])
def test_live_world_status_is_recorded_without_interrupting_the_mission(tmp_path, monkeypatch, site_id):
    project = tmp_path / "viewer/UEReferenceApp.uproject"
    project.parent.mkdir()
    project.write_text("{}")
    write_json(project.parent / "redpoint-viewer.json", {"cesium_version": world.CESIUM_VERSION})
    scenario = world.apply_site(default_scenario(), site_id)
    scenario.update(sitl_executable=sys.executable, require_viewer=True,
                    viewer_command=[sys.executable, str(project)],
                    mission_planner_command=[sys.executable])
    monkeypatch.setenv(world.TOKEN_ENV, "private-fixture-token")
    run = tmp_path / "run"
    processes, observations = [], []
    uploaded, world_seen = threading.Event(), threading.Event()
    expected = [dict(state="starting", progress=0.), dict(state="streaming", progress=45.),
                dict(state="load-error", progress=45.), dict(state="view-loaded", progress=100.)]

    class Process:
        def __init__(self, argv, stdout, env, **_):
            self.name = ("viewer" if any(arg.startswith("-RedpointWorld=") for arg in argv)
                         else "bridge" if "redpoint.worker" in argv
                         else "sitl" if "--model" in argv else "ground-station")
            self.pid, self.returncode = len(processes) + 100, None
            processes.append(self)
            if self.name == "viewer":
                assert env[world.TOKEN_ENV] == "private-fixture-token"
            if self.name == "bridge":
                stdout.write("BRIDGE_READY\n")
                stdout.flush()
            if self.name == "ground-station":
                assert uploaded.is_set()

        def poll(self): return self.returncode
        def terminate(self): self.returncode = 0
        def wait(self, **_): self.returncode = 0; return 0

    def fly(model, stop, emit, on_uploaded, on_event):
        assert model["environment"]["home"] == world.sites()[site_id]["home"]
        on_event("mission.uploaded", {"items": 4})
        uploaded.set()
        on_uploaded()
        # Keep the mission alive while the production session polls real status files.
        for _ in range(500):
            if world_seen.is_set(): return "disarmed"
            if stop.wait(.01): return "cancelled"
        raise TimeoutError("Live session did not deliver its world observations")

    def observe(kind, data):
        if kind != "viewer.world": return
        observations.append(data)
        assert data == expected[len(observations) - 1]
        if len(observations) == len(expected):
            world_seen.set()
        else:
            scene = json.loads((run / "viewer-world.json").read_text())
            write_json(run / "viewer-state.json", dict(schema_version=1, session=scene["session"],
                       sequence=len(observations), **expected[len(observations)]))

    monkeypatch.setattr(session.subprocess, "Popen", Process)
    monkeypatch.setattr(session, "wait_for_viewer", lambda *_, **__: True)
    monkeypatch.setattr(session, "Recorder", lambda *_, viewer_port: SimpleNamespace(
        error=None, start=lambda: None, close=lambda: None))
    monkeypatch.setattr(session.socket, "create_connection", lambda *_, **__: SimpleNamespace(
        settimeout=lambda _: None, recv=lambda _: b"", shutdown=lambda _: None, close=lambda: None))
    monkeypatch.setattr(mission, "fly", fly)

    session.run_session(scenario, run, fly_mission=True, emit=lambda _: None,
                        on_director_event=observe)
    assert observations == expected
    meta = json.loads((run / "run.json").read_text())
    assert meta["state"] == "mission-ended" and meta["mission"]["status"] == "disarmed"
    assert meta["world"]["world"]["site_id"] == site_id
    assert meta["world"]["last_observation"] == expected[-1]
    assert [proc.name for proc in processes] == ["viewer", "bridge", "sitl", "ground-station"]
    assert all(proc.poll() is not None for proc in processes)
    assert meta["processes"]["viewer"]["stop_requests"] == ["terminate"]
    evidence = inspect_flight_events(run)
    assert evidence["consistent"], evidence["issues"]
    assert [row["data"] for row in evidence["timeline"] if row["kind"] == "viewer.world"] == expected
    assert "private-fixture-token" not in (run / EVENT_FILE).read_text()
    assert "private-fixture-token" not in json.dumps(meta)
