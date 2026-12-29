"""Run only inside the installed Unreal Editor Python commandlet."""
import json
import math
from pathlib import Path
import socket
import struct
import time

import unreal


def load_edf(actors, path):
    # The baseline EDF registration matches the native viewer (STL mm to UE cm).
    if not 84 < path.stat().st_size <= 84 + 50 * 500000:
        raise ValueError("Expected a bounded binary EDF mesh")
    data = path.read_bytes()
    count, = struct.unpack_from("<I", data, 80)
    if len(data) != 84 + count * 50:
        raise ValueError("Invalid EDF triangle count")
    vertices = []
    for face in struct.iter_unpack("<12x9f2x", memoryview(data)[84:]):
        if not all(map(math.isfinite, face)):
            raise ValueError("Invalid vertex")
        for i in (0, 3, 6):
            vertices.append(unreal.Vector((393.9 - face[i]) / 10, face[i+1] / 10, (face[i+2] - 8) / 10))
    actor = actors.spawn_actor_from_class(unreal.DynamicMeshActor, unreal.Vector(0, 0, 0))
    mesh = actor.dynamic_mesh_component.get_dynamic_mesh()
    buffers = unreal.GeometryScriptSimpleMeshBuffers()
    buffers.vertices = vertices
    buffers.triangles = [unreal.IntVector(i, i+1, i+2) for i in range(0, len(vertices), 3)]
    mesh.append_buffers_to_mesh(buffers)
    if mesh.get_triangle_count() != count:
        raise ValueError("Unreal did not import every triangle")
    return actor, count


def depth_check(actors, actor):
    pos = actor.get_actor_location()
    camera = actors.spawn_actor_from_class(unreal.SceneCapture2D, unreal.Vector(pos.x, pos.y, pos.z + 100),
                                          unreal.Rotator(roll=0, pitch=-90, yaw=0))
    capture = camera.capture_component2d
    render = unreal.RenderingLibrary
    target = render.create_render_target2d(camera, 128, 128, unreal.TextureRenderTargetFormat.RTF_RGBA16F)
    capture.set_editor_property("capture_every_frame", False)
    capture.set_editor_property("texture_target", target)
    capture.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_SCENE_DEPTH)

    def depths():
        capture.capture_scene()
        return [pixel.r for pixel in render.read_render_target_raw(camera, target, False)]

    foreground = depths()
    actors.destroy_actor(actor)
    background = depths()
    hits = [d for d, empty in zip(foreground, background) if 40 < d < 160 and empty > 500]
    if len(foreground) != 128 * 128 or len(background) != len(foreground) or len(hits) < 100:
        raise ValueError("Insufficient visible aircraft pixels in the final depth frame")
    return dict(visible_pixels=len(hits), nearest_cm=min(hits), farthest_cm=max(hits))


def receive(folder):
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    stl = folder / "baseline.stl"
    if stl.exists():
        actor, triangles = load_edf(actors, stl)
    else:
        actor = actors.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0))
        component = actor.static_mesh_component
        component.set_mobility(unreal.ComponentMobility.MOVABLE)
        component.set_static_mesh(unreal.load_asset("/Engine/BasicShapes/Cube"))
    points = []
    packet = struct.Struct("<12fi")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.bind(("127.0.0.1", 9003))
        listener.settimeout(1)
        (folder / "ready").touch()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and len(points) < 2000:
            try:
                data = listener.recv(1024)
            except socket.timeout:
                if points:
                    break
                continue
            p = packet.unpack(data)
            if not all(map(math.isfinite, p)) or p[-1] not in range(4):
                raise ValueError("Invalid SKYFALL pose")
            location = unreal.Vector(100 * p[1], 100 * p[2], -100 * p[3])
            rotation = unreal.Rotator(roll=math.degrees(p[4]), pitch=math.degrees(p[5]), yaw=math.degrees(p[6]))
            actor.set_actor_location_and_rotation(location, rotation, False, True)
            pos, rot = actor.get_actor_location(), actor.get_actor_rotation()
            points.append([p[0], pos.x, pos.y, pos.z, rot.roll, rot.pitch, rot.yaw, p[-1]])
    receipt = dict(engine=unreal.SystemLibrary.get_engine_version(), world=world.get_name(),
                   actor=actor.get_name(), points=points)
    if not points:
        raise RuntimeError("Unreal received no loopback poses")
    if stl.exists():
        receipt.update(triangles=triangles, depth=depth_check(actors, actor))
    (folder / "unreal.json").write_text(json.dumps(receipt, allow_nan=False), encoding="utf8")


if __name__ == "__main__":
    receive(Path(__file__).resolve().parent)
