"""Standalone headless Blender 5.3 EEVEE 3D prop thumbnail renderer & persistent warm daemon.

One-shot CLI mode:
    blender --background --factory-startup --python prop_preview_build.py -- <job.json>

Persistent warm daemon mode (stdin/stdout JSONL):
    blender --background --factory-startup --python prop_preview_build.py -- --daemon <config.json>
"""

from __future__ import annotations

import importlib
import json
import math
import os
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

_ADDON_DIR = Path(__file__).resolve().parent
if str(_ADDON_DIR.parent) not in sys.path:
    sys.path.insert(0, str(_ADDON_DIR.parent))
_package = _ADDON_DIR.name
converter_mod = importlib.import_module(f"{_package}.core.converter")
propbrowse = importlib.import_module(f"{_package}.core.propbrowse")
proc_mod = importlib.import_module(f"{_package}.core.proc")
world_props_mod = importlib.import_module(f"{_package}.world_props")

THUMB_W = 320
THUMB_H = 240
EEVEE_SAMPLES = 8


def _emit(payload: dict) -> None:
    print(json.dumps(payload, separators=(",", ":")), flush=True)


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


def _harden_materials(objects: list[bpy.types.Object], new_images: set[bpy.types.Image] | None = None) -> None:
    """Harden materials for EEVEE/Cycles and pack textures so baked `.blend` assets are self-contained."""
    seen: set[int] = set()
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or id(mat) in seen:
                continue
            seen.add(id(mat))
            if mat.node_tree is None:
                continue
            shader = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if shader is not None:
                alpha = shader.inputs.get("Alpha")
                opaque = alpha is None or (not alpha.is_linked and float(alpha.default_value) >= 0.999)
                if opaque:
                    if hasattr(mat, "use_backface_culling_shadow"):
                        mat.use_backface_culling_shadow = False
                    if hasattr(mat, "use_transparent_shadow"):
                        mat.use_transparent_shadow = False
                    if hasattr(mat, "use_transparency_overlap"):
                        mat.use_transparency_overlap = False
                    if hasattr(mat, "show_transparent_back"):
                        mat.show_transparent_back = False
                    if alpha is not None:
                        alpha.default_value = 1.0
                for sock_name in ("Transmission Weight", "Subsurface Weight"):
                    sock = shader.inputs.get(sock_name)
                    if sock is not None and not sock.is_linked:
                        sock.default_value = 0.0
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None:
                    if new_images is None or node.image in new_images:
                        if node.image.packed_file is None:
                            try:
                                node.image.pack()
                            except RuntimeError:
                                pass


def _world_bounds(context: bpy.types.Context, objects: list[bpy.types.Object]) -> tuple[Vector, Vector] | None:
    """Vectorized NumPy world-space `(low, high)` bounds across all mesh vertices."""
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
            n_verts = len(mesh.vertices) if mesh is not None else 0
            if mesh is not None and n_verts > 0:
                buf = np.empty(n_verts * 3, dtype=np.float32)
                mesh.vertices.foreach_get("co", buf)
                pts = buf.reshape(-1, 3)
                mat = np.asarray(mw, dtype=np.float64)
                world_pts = pts @ mat[:3, :3].T + mat[:3, 3]
                lo = world_pts.min(axis=0)
                hi = world_pts.max(axis=0)
                if float(lo[0]) < min_x:
                    min_x = float(lo[0])
                if float(lo[1]) < min_y:
                    min_y = float(lo[1])
                if float(lo[2]) < min_z:
                    min_z = float(lo[2])
                if float(hi[0]) > max_x:
                    max_x = float(hi[0])
                if float(hi[1]) > max_y:
                    max_y = float(hi[1])
                if float(hi[2]) > max_z:
                    max_z = float(hi[2])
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


def _create_persistent_stage(
    scene: bpy.types.Scene,
) -> tuple[bpy.types.Object, tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object]]:
    """Create ONE persistent camera and 3 persistent Area lights once for warm EEVEE rendering."""
    cam_data = bpy.data.cameras.new("PropThumb_Cam")
    cam_data.lens = 50.0
    cam_data.sensor_width = 36.0
    cam = bpy.data.objects.new("PropThumb_Cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam

    lights: list[bpy.types.Object] = []
    for name, color in (
        ("PropThumb_Key", (1.0, 0.98, 0.95)),
        ("PropThumb_Fill", (0.88, 0.93, 1.0)),
        ("PropThumb_Rim", (0.78, 0.88, 1.0)),
    ):
        ldata = bpy.data.lights.new(name, type="AREA")
        ldata.shape = "DISK"
        ldata.color = color
        lobj = bpy.data.objects.new(name, ldata)
        scene.collection.objects.link(lobj)
        lights.append(lobj)

    return cam, (lights[0], lights[1], lights[2])


def _frame_stage(
    cam: bpy.types.Object,
    lights: tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object],
    low: Vector,
    high: Vector,
) -> None:
    """Reposition the existing camera and 3 Area lights to frame `(low, high)` cleanly."""
    center = (low + high) * 0.5
    extent = high - low
    radius = max(extent.length * 0.5, 0.025)

    view_dir = Vector((0.68, -0.74, 0.42)).normalized()
    world_up = Vector((0.0, 0.0, 1.0))
    right = world_up.cross(view_dir).normalized()
    up = view_dir.cross(right).normalized()

    cam_data = cam.data
    cam_data.lens = 50.0
    cam_data.sensor_width = 36.0
    cam_data.clip_start = max(0.001, radius * 0.01)
    cam_data.clip_end = max(100.0, radius * 50.0)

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
        pz = c.dot(view_dir)
        req_x = (px / max(1e-5, tan_x * fill_ratio)) + pz
        req_y = (py / max(1e-5, tan_y * fill_ratio)) + pz
        if req_x > dist:
            dist = req_x
        if req_y > dist:
            dist = req_y

    cam.location = center + view_dir * dist
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()

    scale2 = radius * radius
    key_pos = center + (right * 1.4 + view_dir * 1.8 + up * 1.6).normalized() * (radius * 3.4)
    fill_pos = center + (-right * 2.0 + view_dir * 1.3 + up * 0.7).normalized() * (radius * 3.8)
    rim_pos = center + (-right * 1.0 - view_dir * 2.2 + up * 1.8).normalized() * (radius * 3.4)

    key_light, fill_light, rim_light = lights
    for lobj, pos, energy, size in (
        (key_light, key_pos, 135.0 * scale2, radius * 2.2),
        (fill_light, fill_pos, 55.0 * scale2, radius * 3.0),
        (rim_light, rim_pos, 95.0 * scale2, radius * 1.8),
    ):
        lobj.data.size = max(0.05, float(size))
        lobj.data.energy = float(energy)
        lobj.location = pos
        lobj.rotation_euler = (center - pos).to_track_quat("-Z", "Y").to_euler()


def _resolve_pkg(main_package: Path, maps_dir: Path | None, package_name: str) -> Path | None:
    pkg_path = main_package if not package_name else (Path(maps_dir) / package_name if maps_dir else main_package)
    return pkg_path if pkg_path.is_file() else None


def _export_batch_for_items(
    conv: converter_mod.Converter,
    main_package: Path,
    maps_dir: Path | None,
    cache_dir: Path,
    items: list[dict],
) -> dict[tuple[str, str], Path]:
    """Group items by package and batch-export all uncached `.glb` models once per package."""
    by_pkg: dict[Path, list[tuple[str, str]]] = {}
    for item in items:
        model_path = str(item["model_path"])
        package_name = str(item.get("package", "") or "")
        pkg_path = _resolve_pkg(main_package, maps_dir, package_name)
        if pkg_path is None:
            continue
        by_pkg.setdefault(pkg_path, []).append((package_name, model_path))

    exported: dict[tuple[str, str], Path] = {}
    for pkg_path, pairs in by_pkg.items():
        paths = [mp for _pkg, mp in pairs]
        batch_res = conv.export_models_batch(
            pkg_path,
            paths,
            lambda mp: cache_dir / "world_props" / propbrowse.prop_cache_digest(mp),
            materials=True,
        )
        for pkg_name, mp in pairs:
            if mp in batch_res:
                exported[(pkg_name, mp)] = batch_res[mp]
    return exported


def _render_item_warm(
    scene: bpy.types.Scene,
    cam: bpy.types.Object,
    lights: tuple[bpy.types.Object, bpy.types.Object, bpy.types.Object],
    glb: Path,
    blend_path: Path,
    target_png: Path,
) -> bool:
    """Import `glb` into the warm scene, pre-bake `.blend` asset, render PNG, and purge temp datablocks."""
    need_blend = not (blend_path.is_file() and blend_path.stat().st_size > 0)
    need_png = not (target_png.is_file() and target_png.stat().st_size > 0)
    if not need_blend and not need_png:
        return True

    objs_before = set(bpy.data.objects)
    meshes_before = set(bpy.data.meshes)
    arms_before = set(bpy.data.armatures)
    mats_before = set(bpy.data.materials)
    imgs_before = set(bpy.data.images)
    ngs_before = set(bpy.data.node_groups)
    acts_before = set(bpy.data.actions)

    try:
        bpy.ops.import_scene.gltf(filepath=str(glb), import_shading="NORMALS", disable_bone_shape=True)
        objects = [obj for obj in bpy.data.objects if obj not in objs_before]
        if not objects:
            return False

        for obj in objects:
            if obj.animation_data is not None and obj.animation_data.action is not None:
                obj.animation_data.action = None
            if obj.type == "ARMATURE" and obj.pose is not None:
                for pbone in obj.pose.bones:
                    pbone.matrix_basis.identity()

        new_images = {img for img in bpy.data.images if img not in imgs_before}
        _harden_materials(objects, new_images)

        bounds = _world_bounds(bpy.context, objects)
        if bounds is None:
            return False
        low, high = bounds

        if need_blend:
            try:
                world_props_mod.save_prop_asset_blend(objects, blend_path, low, high)
            except OSError:
                pass

        if not need_png:
            return True

        _frame_stage(cam, lights, low, high)
        target_png.parent.mkdir(parents=True, exist_ok=True)
        tmp_png = target_png.parent / f".{target_png.stem}.{os.getpid()}.tmp.png"
        scene.render.filepath = str(tmp_png)
        bpy.ops.render.render(write_still=True)
        if tmp_png.is_file() and tmp_png.stat().st_size > 0:
            proc_mod.replace_file(tmp_png, target_png)
            return True
        if tmp_png.exists():
            tmp_png.unlink(missing_ok=True)
        return False
    finally:
        for obj in [o for o in bpy.data.objects if o not in objs_before]:
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in [m for m in bpy.data.meshes if m not in meshes_before and m.users == 0]:
            bpy.data.meshes.remove(mesh)
        for arm in [a for a in bpy.data.armatures if a not in arms_before and a.users == 0]:
            bpy.data.armatures.remove(arm)
        for mat in [m for m in bpy.data.materials if m not in mats_before and m.users == 0]:
            bpy.data.materials.remove(mat)
        for img in [i for i in bpy.data.images if i not in imgs_before and i.type != "RENDER_RESULT" and i.users == 0]:
            bpy.data.images.remove(img)
        for ng in [g for g in bpy.data.node_groups if g not in ngs_before]:
            if ng.use_fake_user and ng.users == 1:
                ng.use_fake_user = False
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        for act in [a for a in bpy.data.actions if a not in acts_before and a.users == 0]:
            bpy.data.actions.remove(act)


def run(job: dict) -> int:
    """One-shot CLI mode: render all items in `job` using a single warm scene."""
    conv = converter_mod.Converter(Path(job["cli"]))
    main_package = Path(job["main_package"])
    maps_dir = Path(job["maps_dir"]) if job.get("maps_dir") else None
    cache_dir = Path(job["cache_dir"])
    thumb_dir = Path(job["thumb_dir"])
    items = list(job.get("items", []))
    if not items:
        return 0

    scene = _reset_scene()
    _configure_world_black(scene)
    _configure_eevee(scene)
    cam, lights = _create_persistent_stage(scene)

    need_export: list[dict] = []
    for item in items:
        model_path = str(item["model_path"])
        thumb_name = str(item.get("thumb_name") or propbrowse.prop_thumb_name(model_path))
        target_png = thumb_dir / thumb_name
        blend_path = world_props_mod.prop_asset_blend_path(cache_dir, model_path)
        if not (target_png.is_file() and target_png.stat().st_size > 0) or not (
            blend_path.is_file() and blend_path.stat().st_size > 0
        ):
            need_export.append(item)

    exported = _export_batch_for_items(conv, main_package, maps_dir, cache_dir, need_export) if need_export else {}
    rendered = 0

    for item in items:
        model_path = str(item["model_path"])
        package_name = str(item.get("package", "") or "")
        thumb_name = str(item.get("thumb_name") or propbrowse.prop_thumb_name(model_path))
        target_png = thumb_dir / thumb_name
        blend_path = world_props_mod.prop_asset_blend_path(cache_dir, model_path)
        if (target_png.is_file() and target_png.stat().st_size > 0) and (
            blend_path.is_file() and blend_path.stat().st_size > 0
        ):
            rendered += 1
            continue
        glb = exported.get((package_name, model_path))
        if glb is None or not glb.is_file():
            continue
        try:
            if _render_item_warm(scene, cam, lights, glb, blend_path, target_png):
                rendered += 1
        except Exception as exc:
            print(f"PROP_THUMB_ERR {model_path}: {exc}", flush=True)
    return rendered


def run_daemon(config: dict) -> None:
    """Persistent warm daemon mode reading JSONL commands from stdin and emitting JSONL events to stdout."""
    conv = converter_mod.Converter(Path(config["cli"]))
    main_package = Path(config["main_package"])
    maps_dir = Path(config["maps_dir"]) if config.get("maps_dir") else None
    cache_dir = Path(config["cache_dir"])
    thumb_dir = Path(config["thumb_dir"])

    scene = _reset_scene()
    _configure_world_black(scene)
    _configure_eevee(scene)
    cam, lights = _create_persistent_stage(scene)

    _emit({"event": "ready"})

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        cmd = msg.get("cmd")
        if cmd == "quit":
            break
        if cmd != "render":
            continue

        items = list(msg.get("items", []))
        if not items:
            continue

        to_export: list[dict] = []
        for item in items:
            model_path = str(item["model_path"])
            thumb_name = str(item.get("thumb_name") or propbrowse.prop_thumb_name(model_path))
            target_png = thumb_dir / thumb_name
            blend_path = world_props_mod.prop_asset_blend_path(cache_dir, model_path)
            if not (target_png.is_file() and target_png.stat().st_size > 0) or not (
                blend_path.is_file() and blend_path.stat().st_size > 0
            ):
                to_export.append(item)

        exported = _export_batch_for_items(conv, main_package, maps_dir, cache_dir, to_export) if to_export else {}

        for item in items:
            model_path = str(item["model_path"])
            package_name = str(item.get("package", "") or "")
            thumb_name = str(item.get("thumb_name") or propbrowse.prop_thumb_name(model_path))
            target_png = thumb_dir / thumb_name
            blend_path = world_props_mod.prop_asset_blend_path(cache_dir, model_path)

            if (target_png.is_file() and target_png.stat().st_size > 0) and (
                blend_path.is_file() and blend_path.stat().st_size > 0
            ):
                _emit({"event": "done", "thumb_name": thumb_name, "ok": True})
                continue

            glb = exported.get((package_name, model_path))
            if glb is None or not glb.is_file():
                _emit({"event": "done", "thumb_name": thumb_name, "ok": False})
                continue

            ok = False
            try:
                ok = _render_item_warm(scene, cam, lights, glb, blend_path, target_png)
            except Exception as exc:
                print(f"PROP_THUMB_ERR {model_path}: {exc}", flush=True)
                ok = False
            _emit({"event": "done", "thumb_name": thumb_name, "ok": bool(ok)})


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if not argv:
        raise SystemExit("Usage: prop_preview_build.py -- <job.json> | --daemon <config.json>")
    if argv[0] == "--daemon":
        if len(argv) < 2:
            raise SystemExit("Usage: prop_preview_build.py -- --daemon <config.json>")
        cfg_data = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        run_daemon(cfg_data)
    else:
        job_data = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        count = run(job_data)
        print(f"PROP_THUMBS DONE {count}", flush=True)
