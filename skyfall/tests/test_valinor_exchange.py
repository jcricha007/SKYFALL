"""Portable aircraft, pinned HELIX metadata, and the real optional project library."""
from hashlib import sha256
import json

import pytest

from skyfall import aircraft_project as aircraft, valinor_bundle as bundle
from skyfall.helix_exchange import VISUAL, linked_project, restore_link, load_design, receive_transfer, seed
from skyfall.helix_revision import design_document
from skyfall.helix_properties import identity, review_helix
from skyfall.scenario import default_scenario
from skyfall.valinor import transfer, _bridge
from test_airframe_link import pair


def shared():
    return design_document(
        {"project": {"name": "Demo"}, "engineering": {"project_id": "alpha"},
         "aircraft": {"design_mass_kg": 2.5}, "flight_condition": {"launch_speed_m_s": 24},
         "propulsion": {"static_thrust_n": 8, "engine_count": 2, "installed_thrust_factor": .75}},
        {"area_m2": .5, "span_m": 1.25, "chord_m": .32})


def original(folder):
    source = folder / "input.redpoint.json"
    design = shared()
    step = pair(folder, design["project"])
    project = linked_project(design, folder, geometry=step)
    project = aircraft.revise(project, scenario=review_helix(project["scenario"], design))
    aircraft.save(source, aircraft.add_scenario(project, "Approach"))
    return source


@pytest.mark.parametrize("suffix", [".skyflight", ".redpoint"])
def test_pinned_geometry_and_all_scenarios_round_trip(tmp_path, suffix):
    source = original(tmp_path)
    (tmp_path / "unrelated.txt").write_text("outside the project")
    archive = tmp_path / ("flight" + suffix)
    result = transfer("pack", aircraft_file=source, output=archive)
    assert result == transfer("preview", aircraft_file=archive)
    assert result["sha256"] == sha256(archive.read_bytes()).hexdigest()
    assert (result["assets"], result["scenarios"], result["inputs"]) == (4, 2, ["cad"])
    target = tmp_path / "restored"
    transfer("unpack", source=archive, output=target)
    assert bundle.NATIVE == "aircraft.skyfall.json"
    restored = aircraft.load(target / bundle.NATIVE)
    assert restored == aircraft.load(source)
    assert (target / bundle.NATIVE).read_bytes() == source.read_bytes()
    assert restored["design"] == identity(shared())
    assert restore_link(restored, target)[1].read_bytes() == b"step fixture"
    assert not (target / "unrelated.txt").exists()
    with pytest.raises(FileExistsError):
        bundle.pack_native(source, archive)


@pytest.mark.parametrize("change", ["short", "asset", "trailing", "wrong_digest", "magic"])
def test_invalid_transfer_leaves_no_aircraft(tmp_path, change):
    path = tmp_path / "case.redpoint"
    info = bundle.pack_native(original(tmp_path), path)
    data = path.read_bytes()
    variants = {"short": data[:20], "asset": data[:-1] + bytes([data[-1] ^ 1]),
                "trailing": data + b"!", "magic": b"?" + data[1:]}
    path.write_bytes(variants.get(change, data))
    with pytest.raises(ValueError):
        bundle.unpack(path, tmp_path / "out", expected="0" * 64 if change == "wrong_digest" else info["sha256"])
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("name", ["../other", "a//b", "C:/file", "dir/./item", ".redpoint.lock",
                                  "AIRCRAFT.SKYFALL.JSON", "AIRCRAFT.REDPOINT.JSON", "file:stream", "aux.txt", "a\\b"])
def test_reject_ambiguous_asset_names(name):
    doc = aircraft.create("Local", default_scenario())
    doc["assets"].append(dict(path=name, sha256="a" * 64, role="reference"))
    with pytest.raises(ValueError):
        bundle.validate(doc)


@pytest.mark.parametrize("key", ["sitl_executable", "mission_planner_command", "viewer_command"])
def test_reject_commands_even_in_inactive_scenario(key):
    doc = aircraft.add_scenario(aircraft.create("Local", default_scenario()), "Active")
    doc["scenarios"]["Default"][key] = "program" if key == "sitl_executable" else ["program"]
    with pytest.raises(ValueError, match="commands"):
        bundle.validate(doc)


def test_helix_revision_and_manual_flight_values(tmp_path):
    design = shared()
    path = tmp_path / "design.json"
    path.write_text(json.dumps(design))
    assert load_design(path) == design
    initial = default_scenario()
    initial["overrides"]["mass"] = {"mass_kg": 4}
    result = seed(initial, design)
    assert result["overrides"]["mass"]["mass_kg"] == 4
    assert result["overrides"]["propulsion"]["static_thrust_n"] == 12
    assert result["overrides"]["launch"]["exit_speed_mps"] == 24
    assert "propulsion" not in initial["overrides"]
    design["references"]["chord_m"] += .1
    path.write_text(json.dumps(design))
    with pytest.raises(ValueError, match="snapshot"):
        load_design(path)


def test_native_helix_uses_producer_dimension_and_snapshot(tmp_path):
    pytest.importorskip("helix.skyfall")
    from helix.skyfall import build_aircraft_geometry, load_project_document
    from prism.integrated.model import new_project, save_project
    path = save_project(new_project(), tmp_path / "input.helix")
    before = path.read_bytes()
    document = load_design(path)
    workflow = load_project_document(json.loads(before), source_path=path, verify_external_inputs=False)
    references = build_aircraft_geometry(workflow).metadata["reference_quantities"]
    assert document == design_document(workflow, references)
    assert path.read_bytes() == before


def test_flight_transfer_pins_all_three_files_and_keeps_reviewed_inputs(tmp_path):
    design = shared()
    packet = tmp_path / "incoming"
    packet.mkdir()
    step = pair(packet, design["project"])
    working = tmp_path / "editor"
    working.mkdir()
    pins = {name: sha256((packet / name).read_bytes()).hexdigest() for name in VISUAL}
    def send(doc, files, aircraft_doc, mode="--flight"):
        header = json.dumps(dict(mode=mode, source="1" * 64, design=doc, files=files)).encode()
        (packet / "design.json").write_bytes(header)
        return receive_transfer(packet, sha256(header).hexdigest(), aircraft_doc, working)
    original = aircraft.create("Bench", default_scenario())
    with pytest.raises(ValueError, match="matched"):
        send(design, {}, original)
    with pytest.raises(ValueError, match="changed"):
        send(design, dict(pins, **{"aircraft.step": "0" * 64}), original)
    current, (held, visual) = send(design, pins, original)
    assert held == design and visual.read_bytes() == step.read_bytes()
    assert len(current["assets"]) == 5 and not original["assets"]
    assert send(design, {}, current, "--conditions")[0] == current
    reviewed = aircraft.revise(current, scenario=review_helix(current["scenario"], held))
    updated = shared()
    updated["project"]["aircraft"]["design_mass_kg"] = 4
    changed = design_document(updated["project"], updated["references"])
    with pytest.raises(ValueError, match="reviewed inputs"):
        send(changed, {}, reviewed, "--conditions")
    assert restore_link(reviewed, working)[0] == held


def test_valinor_cross_revision_transfer(tmp_path):
    try:
        _bridge()
    except ValueError:
        pytest.skip("Build the optional VALINOR project bridge to test real containers")
    source = original(tmp_path)
    first = tmp_path / "first.valinor"
    receipt = transfer("create", aircraft_file=source, output=first)
    frozen = first.read_bytes()
    listing = transfer("list", source=first)
    assert listing["snapshot"] == receipt["snapshot"] == sha256(frozen).hexdigest()
    item, = listing["documents"]
    assert item["name"] == "input.skyflight"
    assert (item["owner"], item["format"], item["supported"]) == (bundle.OWNER, bundle.FORMAT, True)
    with pytest.raises(ValueError, match="changed"):
        transfer("add", source=first, aircraft_file=source, output=tmp_path / "stale.valinor", expected="0" * 64)
    assert not (tmp_path / "stale.valinor").exists()
    unrelated = tmp_path / "other.redpoint.json"
    aircraft.save(unrelated, aircraft.create("Other", default_scenario()))
    with pytest.raises(ValueError, match="different aircraft"):
        transfer("revise", aircraft_file=unrelated, source=first, expected=listing["snapshot"],
                 document=item["id"], output=tmp_path / "replace.valinor")
    assert not (tmp_path / "replace.valinor").exists()
    newer = tmp_path / "new.redpoint.json"
    aircraft.save(newer, aircraft.select_scenario(aircraft.load(source), "Default"))
    revised = tmp_path / "revised.valinor"
    result = transfer("revise", source=first, expected=listing["snapshot"], document=item["id"],
                      aircraft_file=newer, output=revised)
    assert result["document"] == item["id"] and result["sequence"] == 1
    listing = transfer("list", source=revised)
    for rev, native, directory in [(listing["history"][-1]["id"], source, "prior"), (None, newer, "current")]:
        transfer("extract", source=revised, expected=listing["snapshot"], document=item["id"],
                 revision=rev, output=tmp_path / directory)
        assert (tmp_path / directory / bundle.NATIVE).read_bytes() == native.read_bytes()
    combined = tmp_path / "combined.valinor"
    transfer("add", aircraft_file=source, source=revised, expected=listing["snapshot"], output=combined)
    assert len(transfer("list", source=combined)["documents"]) == 2
    assert first.read_bytes() == frozen
    with pytest.raises(FileExistsError):
        transfer("create", aircraft_file=source, output=first)
