"""Optional flight snapshots inside v1 aircraft assets. No launcher authority."""
from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from . import aircraft_project as project
from . import flight_case as fc
from . import valinor_bundle as bundle
from .flight_cad import pin, validate_mesh
from .helix_revision import refresh_design_document
from .producer_inputs import decode, read
from .scenario import number, validate_scenario

FORMAT = "skyfall-workspace/1"
LABEL = {fc.FIXED:"fixed",fc.ROTARY:"rotary"}
LIMIT = 32 << 20


def roles(kind):
    name = "skyfall-" + LABEL[kind]
    return name+"-review-v1", name+"-mesh-v1"


def portable(value):
    if isinstance(value,dict):
        for k,v in value.items():
            if k.casefold() in {"viewer_command","mission_planner_command","sitl_executable",
                                 "native_setup","ion_token","access_token","api_key"}:
                raise ValueError("Remove machine commands and credentials before pinning.")
            portable(k)
            portable(v)
    elif isinstance(value,list):
        for v in value:
            portable(v)
    elif isinstance(value,str) and PureWindowsPath(value).anchor:
        raise ValueError("Use portable references instead of local paths.")


def reconstruct(document, payload, mesh, kind):
    if payload["schema"]!=FORMAT or payload["project_id"]!=document["id"]:
        raise ValueError("Flight snapshot belongs to another project.")
    if payload["design"]!=document["design"]:
        raise ValueError("Project design changed. Rebuild and pin the matching aircraft.")
    portable(payload)
    data = payload["case"]
    if (data["schema"]!="skyfall-flight-case/1" or data["kind"]!=kind or
            data["estimated_unvalidated"] is not True or data["mesh_sha256"]!=pin(validate_mesh(mesh))):
        raise ValueError("Wrong case type or mesh digest.")
    draft = fc.Draft(kind, name=data["aircraft"], mesh=mesh, origins=payload["origins"],
                     pins=data["source_pins"], evidence=data["evidence"], parts=data.get("parts"),
                     trim_speed_mps=number(data["trim_speed_mps"],"trim speed",1.,500.))
    if kind==fc.FIXED:
        if data["profile"] not in fc.FIXED_PROFILES or data["rotary"] or data["observe_heli"]:
            raise ValueError("Invalid fixed-wing profile.")
        number(data["duration_s"],"duration",1.,86400.)
        draft.scenario = data["scenario"]
        bundle.check_portable_commands(draft.scenario)
        validate_scenario(draft.scenario)
        if payload["helix"] is not None:
            draft.helix = refresh_design_document(payload["helix"])
            if draft.pins.get("HELIX", draft.helix["snapshot"]) != draft.helix["snapshot"]:
                raise ValueError("HELIX revision does not match the flight snapshot.")
        elif "HELIX" in draft.pins or "Vulcan STEP" in draft.pins:
            raise ValueError("Missing HELIX design snapshot.")
        identity = document["design"]["sha256"]
        if identity and (not draft.helix or draft.helix["snapshot"]!=identity):
            raise ValueError("Flight case and linked HELIX project differ.")
        from .engineering_inputs import validate_snapshot
        validate_snapshot(draft.scenario)
        if "engineering_inputs" in draft.scenario:
            from .helix_properties import identity, configuration
            key = draft.scenario["engineering_inputs"]["bundle"]["configuration_id"]
            if key.startswith("display-mesh:") and key!="display-mesh:"+data["mesh_sha256"]:
                raise ValueError("Engineering inputs are for a different mesh.")
            if key.startswith("redpoint-design:") and (
                    not draft.helix or key!=configuration(identity(draft.helix))):
                raise ValueError("Engineering inputs are for a different design revision.")
    else:
        if data["scenario"] is not None or payload["helix"] or data["profile"] not in fc.ROTOR_PROFILES:
            raise ValueError("Invalid rotary profile.")
        number(data["duration_s"],"duration",.1,300.)
        draft.rotor = data["rotary"]
        if draft.rotor.get("stl_sha256")!=data["mesh_sha256"]:
            raise ValueError("Rotor data and mesh differ.")
        if "plant" in draft.rotor:
            fc.validate_plant(draft.rotor["plant"],draft.rotor)
        fc.rotary.RotorFlight(draft.rotor,data["profile"])
    if draft.selection()[1]!=data["cg_mm"] or [asdict(row) for row in draft.rows()]!=data["params"]:
        raise ValueError("Registration or reviewed inputs changed. Rebuild the source case.")
    return draft, data["profile"], data["duration_s"]


def attach(document, root, case, draft):
    """Pin only the selected case and display mesh. Keep other modes and unrelated assets."""
    doc = bundle.validate(document)
    project.verify_assets(doc,root)
    data = case.verify()
    kind = draft.kind
    payload = dict(schema=FORMAT, project_id=doc["id"], design=doc["design"],
                   case=data, origins=draft.origins, helix=draft.helix)
    raw = json.dumps(payload,ensure_ascii=True,allow_nan=False).encode()
    if len(raw)>LIMIT:
        raise ValueError("Review snapshot exceeds 32 MiB.")
    if draft.mesh is None or pin(draft.mesh)!=data["mesh_sha256"]:
        raise ValueError("Rebuild the active aircraft before pinning.")
    reconstruct(doc,decode(raw),draft.mesh,kind)
    review, geometry = roles(kind)
    old = [a for a in doc["assets"] if a["role"] in (review,geometry)]
    if sorted((a["role"],a["sha256"]) for a in old)==sorted(
            [(review,pin(raw)),(geometry,data["mesh_sha256"])]):
        return doc
    doc["assets"] = [a for a in doc["assets"] if a["role"] not in (review,geometry)]
    with TemporaryDirectory() as directory:
        base = Path(directory)/("flight-"+LABEL[kind])
        for role, ext, content in ((review,".json",raw),(geometry,".stl",draft.mesh)):
            source = base.with_suffix(ext)
            source.write_bytes(content)
            doc = project.attach_asset(doc,source,root,role=role)
    # Publish both pins as one revision. Never expose a half-attached pair to the host.
    revision = project.revise(document)
    revision["assets"] = doc["assets"]
    return bundle.validate(revision)


def restore(document,root,kind):
    doc = bundle.validate(document)
    project.verify_assets(doc,root)

    def asset(role,limit):
        entries = [a for a in doc["assets"] if a["role"]==role]
        if len(entries)!=1:
            raise ValueError("Expected one pinned "+kind.lower()+" case. Build and pin it first.")
        item = entries[0]
        raw = read(Path(root)/item["path"],limit)
        if pin(raw)!=item["sha256"]:
            raise ValueError("Flight asset changed during reopen.")
        return raw
    review,geometry = roles(kind)
    return reconstruct(doc,decode(asset(review,LIMIT)),asset(geometry,50000084),kind)
