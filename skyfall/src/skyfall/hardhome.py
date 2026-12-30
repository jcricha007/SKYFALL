"""HARDHOME FW05 Rev A ground visual. Only the deployed STEP is consumed."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import BadZipFile, ZipFile

import numpy as np

from .flight_cad import MAX_BYTES, TRIANGLE, pin, validate_mesh
from .native import owned
from .producer_inputs import read

MEMBER = "FW05_A/CAD/FW05_A.step"
STEP_SHA256 = "e522c5bfa5b7174fa6439426e52de9a4c37678048355091f649b8324bf1925ef"
HEADER = b"SKYFALL FW05 A ground v1"
MESH = "SkyfallFW05.stl"


def deployed_step(source):
    """Bind assembly order and frame to the reviewed revision. Never extract the archive."""
    source = Path(source)
    if source.suffix.lower() == ".zip":
        if source.stat().st_size > 64 << 20:
            raise ValueError("FW05 package exceeds 64 MiB.")
        try:
            with ZipFile(source) as archive:
                members = [m for m in archive.infolist() if m.filename == MEMBER]
                if len(members) != 1 or members[0].file_size > 8 << 20:
                    raise ValueError("Expected one deployed FW05_A/CAD/FW05_A.step in the ZIP.")
                with archive.open(members[0]) as stream:
                    data = stream.read((8 << 20) + 1)
        except BadZipFile as exc:
            raise ValueError("Invalid HARDHOME ZIP.") from exc
    else:
        data = read(source, 8 << 20)
    if pin(data) != STEP_SHA256:
        raise ValueError("Select the deployed HARDHOME FW05_A.step revision A or its complete ZIP.")
    return data


def ground_mesh(source):
    data = deployed_step(source)
    try:
        from OCP.BRep import BRep_Builder
        from OCP.BRepMesh import BRepMesh_IncrementalMesh
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.STEPControl import STEPControl_Reader
        from OCP.StlAPI import StlAPI_Writer
        from OCP.TopoDS import TopoDS_Compound, TopoDS_Iterator
    except ImportError as exc:
        raise ValueError("Install SKYFALL with the cad extra for HARDHOME import.") from exc

    with TemporaryDirectory(prefix="skyfall-fw05-") as folder:
        path = Path(folder) / "deployed.step"
        path.write_bytes(data)
        reader = STEPControl_Reader()
        if reader.ReadFile(str(path)) != IFSelect_RetDone or not reader.TransferRoots():
            raise ValueError("Cannot read the HARDHOME assembly.")
        groups = []
        it = TopoDS_Iterator(reader.OneShape())
        while it.More():
            groups.append(it.Value())
            it.Next()
        # Five trestles, three sections per rail and the ten-piece airborne group.
        # Exclude the airborne parts so they cannot remain on the ground after departure.
        if [g.NbChildren() for g in groups] != [49]*5 + [2, 16, 2, 10, 2, 16, 2]:
            raise ValueError("Unexpected FW05 assembly structure.")
        sections = []
        for index, items in enumerate((groups[:5], groups[5:8] + groups[9:])):
            compound = TopoDS_Compound()
            builder = BRep_Builder()
            builder.MakeCompound(compound)
            for group in items:
                builder.Add(compound, group)
            mesh = BRepMesh_IncrementalMesh(compound, .25, False, .42, True)
            target = path.with_suffix(f".{index}.stl")
            writer = StlAPI_Writer()
            writer.ASCIIMode = False
            if not mesh.IsDone() or not writer.Write(compound, str(target)):
                raise ValueError("Could not tessellate the HARDHOME frame.")
            raw = validate_mesh(read(target, MAX_BYTES))
            faces = np.frombuffer(raw, TRIANGLE, offset=84).copy()
            faces["attr"] = index
            sections.append(faces)
        count = sum(len(section) for section in sections)
        result = HEADER.ljust(80, b"\0") + count.to_bytes(4, "little")
        return validate_mesh(result + b"".join(section.tobytes() for section in sections))


def viewer_asset(root=None):
    from .sitl_link import project_root
    from .workspace_viewer import native_profile
    root = Path(root or project_root()).resolve()
    command = native_profile(root).get("viewer_command") or []
    if len(command) < 2:
        raise ValueError("Configure the native viewer first.")
    project = owned(root, command[1]).parent
    capability = owned(root, project / "redpoint-viewer.json")
    if not capability.is_file() or json.loads(capability.read_bytes()).get("hardhome_fw05") != 1:
        raise ValueError("Rebuild the native viewer with HARDHOME support first.")
    target = project / MESH
    if target.is_symlink() or owned(root, target) != target:
        raise ValueError("Invalid HARDHOME destination.")
    return target


def install(source, root=None):
    target = viewer_asset(root)
    raw = ground_mesh(source)
    with NamedTemporaryFile(dir=target.parent, prefix="skyfall-fw05-", delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_bytes(raw)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target
