"""Standalone headless Blender 5.3 EEVEE 3D prop thumbnail renderer on pure black (#000000).

Run headless:
    blender --background --factory-startup --python prop_preview_build.py -- <job.json>

Job JSON format:
    {
        "cli": "/path/to/Source2Viewer-CLI.exe",
        "main_package": "/path/to/pak01_dir.vpk",
        "maps_dir": "/path/to/maps",
        "cache_dir": "/path/to/cache/version_dir",
        "thumb_dir": "/path/to/prop_thumbs",
        "items": [
            {"model_path": "models/...", "package": "", "thumb_name": "<sha1>.png"}
        ]
    }
"""

from __future__ import annotations

import importlib
import json
import math
import os
import sys
from pathlib import Path

import bpy
from mathutils import Vector

_ADDON_DIR = Path(__file__).resolve().parent
if str(_ADDON_DIR.parent) not in sys.path:
    sys.path.insert(0, str(_ADDON_DIR.parent))
_package = _ADDON_DIR.name
converter_mod = importlib.import_module(f"{_package}.core.converter")
propbrowse = importlib.import_module(f"{_package}.core.propbrowse")
proc_mod = importlib.import_module(f"{_package}.core.proc")

THUMB_W = 320
THUMB_H = 240
EEVEE_SAMPLES = 8


def _reset_scene() -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def _configure_world_black(scene: bpy.types.Scene) -> None:
    """Pure black (#000000) world with zero grid and opaque film."""
    world = bpy.data.worlds.new("PropThumb_BlackWorld")
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    if world.node_tree is not None:
        bg = world.node_tree.nodes.get("Background")
        if bg is not None:
            bg.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
            bg.inputs["Strength"].default_value = 0.0
    scene.world = world
    scene.render.film_transparent = False


def _configure_eevee(scene: bpy.types.Scene) -> None:
    for engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            scene.render.engine = engine
            break
        except TypeError:
            continue
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = EEVEE_SAMPLES
    if hasattr(scene.eevee, "use_gtao"):
        scene.eevee.use_gtao = False
    scene.render.resolution_x = THUMB_W
    scene.render.resolution_y = THUMB_H
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    try:
        scene.view_settings.view_transform = "AgX"
    except TypeError:
        pass
    scene.view_settings.exposure = 0.2


def _harden_materials(objects: list[bpy.types.Object]) -> None:
    seen: set[int] = set()
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or id(mat) in seen:
                continue
            seen.add(id(mat))
            if not mat.use_nodes or mat.node_tree is None:
                continue
            shader = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if shader is None:
                continue
            alpha = shader.inputs.get("Alpha")
            opaque = alpha is None or (not alpha.is_linked and float(alpha.default_value) >= 0.999)
            if opaque:
                if hasattr(mat, "use_backface_culling_shadow"):
                    mat.use_backface_culling_shadow = False
                if hasattr(mat, "use_transparent_shadow"):
                    mat.use_transparent_shadow = False
                if alpha is not None:
                    alpha.default_value = 1.0
            for sock_name in ("Transmission Weight", "Subsurface Weight"):
                sock = shader.inputs.get(sock_name)
                if sock is not None and not sock.is_linked:
                    sock.default_value = 0.0


def _world_bounds(context: bpy.types.Context, objects: list[bpy.types.Object]) -> tuple[Vector, Vector] | None:
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")
    found = False

    for obj in objects:
        if obj.type != "MESH" or obj.hide_render:
            continue
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        try:
            mw = eval_obj.matrix_world
            if mesh is not None and len(mesh.vertices) > 0:
                for v in mesh.vertices:
                    co = mw @ v.co
                    if co.x < min_x:
                        min_x = co.x
                    if co.y < min_y:
                        min_y = co.y
                    if co.z < min_z:
                        min_z = co.z
                    if co.x > max_x:
                        max_x = co.x
                    if co.y > max_y:
                        max_y = co.y
                    if co.z > max_z:
                        max_z = co.z
                found = True
            else:
                for corner in eval_obj.bound_box:
                    co = mw @ Vector(corner)
                    min_x = min(min_x, co.x)
                    min_y = min(min_y, co.y)
                    min_z = min(min_z, co.z)
                    max_x = max(max_x, co.x)
                    max_y = max(max_y, co.y)
                    max_z = max(max_z, co.z)
                found = True
        finally:
            if mesh is not None:
                eval_obj.to_mesh_clear()

    if not found:
        return None
    return Vector((min_x, min_y, min_z)), Vector((max_x, max_y, max_z))


def _add_area_light(
    scene: bpy.types.Scene,
    name: str,
    location: Vector,
    target: Vector,
    *,
    energy: float,
    size: float,
    color: tuple[float, float, float],
) -> bpy.types.Object:
    ldata = bpy.data.lights.new(name, type="AREA")
    ldata.shape = "DISK"
    ldata.size = max(0.05, float(size))
    ldata.energy = float(energy)
    ldata.color = color
    lobj = bpy.data.objects.new(name, ldata)
    scene.collection.objects.link(lobj)
    lobj.location = location
    lobj.rotation_euler = (target - location).to_track_quat("-Z", "Y").to_euler()
    return lobj


def _setup_lights_and_camera(
    scene: bpy.types.Scene,
    low: Vector,
    high: Vector,
) -> bpy.types.Object:
    center = (low + high) * 0.5
    extent = high - low
    radius = max(extent.length * 0.5, 0.025)

    # Isometric 3/4 view direction (front-right-elevated).
    view_dir = Vector((0.68, -0.74, 0.42)).normalized()
    world_up = Vector((0.0, 0.0, 1.0))
    right = world_up.cross(view_dir).normalized()
    up = view_dir.cross(right).normalized()

    cam_data = bpy.data.cameras.new("PropThumb_Cam")
    cam_data.lens = 50.0
    cam_data.sensor_width = 36.0
    cam_data.clip_start = max(0.001, radius * 0.01)
    cam_data.clip_end = max(100.0, radius * 50.0)
    cam = bpy.data.objects.new("PropThumb_Cam", cam_data)
    scene.collection.objects.link(cam)

    # Project all 8 bounding-box corners onto camera right/up/view axes so the prop fills ~75% of the frame.
    aspect = THUMB_W / float(THUMB_H)
    fov_x = 2.0 * math.atan((cam_data.sensor_width * 0.5) / cam_data.lens)
    fov_y = 2.0 * math.atan(math.tan(fov_x * 0.5) / aspect)
    tan_x = math.tan(fov_x * 0.5)
    tan_y = math.tan(fov_y * 0.5)
    fill_ratio = 0.74

    corners = [
        Vector((x, y, z)) - center
        for x in (low.x, high.x)
        for y in (low.y, high.y)
        for z in (low.z, high.z)
    ]
    dist = radius * 2.5
    for c in corners:
        px = abs(c.dot(right))
        py = abs(c.dot(up))
        pz = c.dot(view_dir)  # positive = closer to camera
        req_x = (px / max(1e-5, tan_x * fill_ratio)) + pz
        req_y = (py / max(1e-5, tan_y * fill_ratio)) + pz
        if req_x > dist:
            dist = req_x
        if req_y > dist:
            dist = req_y

    cam.location = center + view_dir * dist
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    # 3-point soft neutral studio lights scaled cleanly to bounding-box radius.
    scale2 = radius * radius
    key_pos = center + (right * 1.4 + view_dir * 1.8 + up * 1.6).normalized() * (radius * 3.4)
    fill_pos = center + (-right * 2.0 + view_dir * 1.3 + up * 0.7).normalized() * (radius * 3.8)
    rim_pos = center + (-right * 1.0 - view_dir * 2.2 + up * 1.8).normalized() * (radius * 3.4)

    _add_area_light(
        scene,
        "PropThumb_Key",
        key_pos,
        center,
        energy=135.0 * scale2,
        size=radius * 2.2,
        color=(1.0, 0.98, 0.95),
    )
    _add_area_light(
        scene,
        "PropThumb_Fill",
        fill_pos,
        center,
        energy=55.0 * scale2,
        size=radius * 3.0,
        color=(0.88, 0.93, 1.0),
    )
    _add_area_light(
        scene,
        "PropThumb_Rim",
        rim_pos,
        center,
        energy=95.0 * scale2,
        size=radius * 1.8,
        color=(0.78, 0.88, 1.0),
    )
    return cam


def render_one(
    conv: converter_mod.Converter,
    main_package: Path,
    maps_dir: Path | None,
    cache_dir: Path,
    thumb_dir: Path,
    item: dict,
) -> bool:
    model_path = str(item["model_path"])
    package_name = str(item.get("package", "") or "")
    thumb_name = str(item.get("thumb_name") or propbrowse.prop_thumb_name(model_path))
    target_png = thumb_dir / thumb_name
    if target_png.is_file() and target_png.stat().st_size > 0:
        return True

    pkg_path = main_package if not package_name else (Path(maps_dir) / package_name if maps_dir else main_package)
    if not pkg_path.is_file():
        return False

    digest = propbrowse.prop_cache_digest(model_path)
    out_dir = cache_dir / "world_props" / digest
    glb = conv.export(pkg_path, model_path, out_dir, clips=(), materials=True)

    scene = _reset_scene()
    _configure_world_black(scene)
    _configure_eevee(scene)

    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(glb), import_shading="NORMALS", disable_bone_shape=True)
    objects = [obj for obj in bpy.data.objects if obj not in before]
    for obj in objects:
        if obj.animation_data is not None and obj.animation_data.action is not None:
            obj.animation_data.action = None
        if obj.type == "ARMATURE" and obj.pose is not None:
            for pbone in obj.pose.bones:
                pbone.matrix_basis.identity()

    _harden_materials(objects)
    bounds = _world_bounds(bpy.context, objects)
    if bounds is None:
        return False
    low, high = bounds
    _setup_lights_and_camera(scene, low, high)

    thumb_dir.mkdir(parents=True, exist_ok=True)
    tmp_png = thumb_dir / f".{target_png.stem}.{os.getpid()}.tmp.png"
    scene.render.filepath = str(tmp_png)
    bpy.ops.render.render(write_still=True)
    if tmp_png.is_file() and tmp_png.stat().st_size > 0:
        proc_mod.replace_file(tmp_png, target_png)
        return True
    return False


def run(job: dict) -> int:
    conv = converter_mod.Converter(Path(job["cli"]))
    main_package = Path(job["main_package"])
    maps_dir = Path(job["maps_dir"]) if job.get("maps_dir") else None
    cache_dir = Path(job["cache_dir"])
    thumb_dir = Path(job["thumb_dir"])
    items = list(job.get("items", []))
    rendered = 0

    for item in items:
        try:
            if render_one(conv, main_package, maps_dir, cache_dir, thumb_dir, item):
                rendered += 1
        except Exception as exc:
            print(f"PROP_THUMB_ERR {item.get('model_path')}: {exc}", flush=True)
    return rendered


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if not argv:
        raise SystemExit("Usage: prop_preview_build.py -- <job.json>")
    job_data = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    count = run(job_data)
    print(f"PROP_THUMBS DONE {count}", flush=True)
