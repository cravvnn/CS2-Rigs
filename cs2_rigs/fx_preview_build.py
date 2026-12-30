"""Standalone headless Blender 5.3 EEVEE 12-frame contact-sheet strip renderer on pure black (#000000).

Renders 12 animated 384x216 (16:9) frames for any Weapon FX preset, CS2 Weapon profile,
Utility Grenade, or Weather system and packs them horizontally into one crisp 4608x216 RGBA PNG
using pure numpy + cs2_rigs.core.png.write() (zero external deps, atomic replace).

Run headless:
    blender --background --factory-startup --python fx_preview_build.py -- <job.json>

Job JSON format:
    {
        "preview_dir": "/path/to/vfx_previews",
        "items": [
            {"kind": "preset", "key": "suppressed"},
            {"kind": "weapon", "key": "ak47"},
            {"kind": "utility", "key": "smoke_grenade"},
            {"kind": "weather", "key": "rain"}
        ],
        "overwrite": false
    }
"""

from __future__ import annotations

import importlib
import json
import math
import os
import queue
import sys
import tempfile
import threading
from dataclasses import replace
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

_ADDON_DIR = Path(__file__).resolve().parent
if str(_ADDON_DIR.parent) not in sys.path:
    sys.path.insert(0, str(_ADDON_DIR.parent))
_package = _ADDON_DIR.name

combat_vfx = importlib.import_module(f"{_package}.combat_vfx")
combat_vfx_core = importlib.import_module(f"{_package}.core.combat_vfx")
importer = importlib.import_module(f"{_package}.importer")
png_mod = importlib.import_module(f"{_package}.core.png")
session_mod = importlib.import_module(f"{_package}.session")
vfxbrowse = importlib.import_module(f"{_package}.core.vfxbrowse")
vfx_pool = importlib.import_module(f"{_package}.vfx_pool")
world_fx = importlib.import_module(f"{_package}.world_fx")
world_fx_core = importlib.import_module(f"{_package}.core.world_fx")

STRIP_FRAMES = vfxbrowse.STRIP_FRAMES
FRAME_W = vfxbrowse.STRIP_FRAME_W
FRAME_H = vfxbrowse.STRIP_FRAME_H
STRIP_W = vfxbrowse.STRIP_W
STRIP_H = vfxbrowse.STRIP_H
EEVEE_SAMPLES = 4

_PRESET_HERO_WEAPON: dict[str, str] = {
    "suppressed": "m4a1_silencer",
    "sniper_vapor": "awp",
    "taser": "taser",
    "zeus": "taser",
}

_UTILITY_FRAMES: dict[str, tuple[int, ...]] = {
    "smoke_grenade": (1, 4, 7, 10, 14, 18, 22, 26, 30, 35, 41, 48),
    "smoke_sprite": (1, 4, 7, 10, 14, 18, 22, 26, 30, 35, 41, 48),
    "molotov": (1, 4, 7, 10, 13, 16, 19, 22, 25, 28, 31, 34),
    "incendiary": (1, 4, 7, 10, 13, 16, 19, 22, 25, 28, 31, 34),
    "he_explosion": (1, 2, 3, 5, 7, 10, 13, 16, 20, 24, 28, 33),
    "flashbang": (1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 14, 16),
}

_WEATHER_FRAMES: tuple[int, ...] = (1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23)


def build_strip_from_frames(frames: list[np.ndarray]) -> np.ndarray:
    """Pack `STRIP_FRAMES` (H, W, 4) float32 top-down RGBA arrays horizontally into (H, W*N, 4)."""
    if not frames:
        raise ValueError("build_strip_from_frames requires at least one frame")
    normalized: list[np.ndarray] = []
    for frame in frames:
        arr = np.asarray(frame, dtype=np.float32)
        if arr.ndim != 3 or arr.shape[2] not in (3, 4):
            raise ValueError(f"Expected (H, W, 3|4) frame, got {arr.shape}")
        if arr.shape[2] == 3:
            alpha = np.ones((arr.shape[0], arr.shape[1], 1), dtype=np.float32)
            arr = np.concatenate([arr, alpha], axis=2)
        normalized.append(arr)
    return np.ascontiguousarray(np.concatenate(normalized, axis=1), dtype=np.float32)


def write_strip_png(target_png: Path, frames: list[np.ndarray]) -> np.ndarray:
    """Pack frames into a horizontal RGBA contact sheet and write atomically via `core.png.write`."""
    strip = build_strip_from_frames(frames)
    target_png = Path(target_png)
    target_png.parent.mkdir(parents=True, exist_ok=True)
    png_mod.write(target_png, strip)
    return strip


def _reset_scene() -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.render.fps_base = 1.0
    return scene


def _configure_world_black(scene: bpy.types.Scene) -> None:
    """Pure black (#000000) world with zero grid and opaque film."""
    world = bpy.data.worlds.new("FxStrip_BlackWorld")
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
    if hasattr(scene.eevee, "volumetric_tile_size"):
        try:
            scene.eevee.volumetric_tile_size = "4"
        except Exception:
            pass
    if hasattr(scene.eevee, "volumetric_end"):
        scene.eevee.volumetric_end = 100.0
    scene.render.resolution_x = FRAME_W
    scene.render.resolution_y = FRAME_H
    scene.render.resolution_percentage = 100
    try:
        scene.render.image_settings.file_format = "TARGA_RAW"
    except TypeError:
        scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    try:
        scene.view_settings.view_transform = "AgX"
    except TypeError:
        pass
    scene.view_settings.exposure = 0.15


def _make_matte_material(name: str, color: tuple[float, float, float], roughness: float = 0.82) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        bsdf.inputs["Roughness"].default_value = float(roughness)
        if "Specular IOR Level" in bsdf.inputs:
            bsdf.inputs["Specular IOR Level"].default_value = 0.18
    return mat


def _add_plane(
    scene: bpy.types.Scene,
    name: str,
    size: float,
    z: float,
    mat: bpy.types.Material,
) -> bpy.types.Object:
    h = float(size) * 0.5
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata([(-h, -h, z), (h, -h, z), (h, h, z), (-h, h, z)], [], [(0, 1, 2, 3)])
    mesh.materials.append(mat)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def _add_box(
    scene: bpy.types.Scene,
    name: str,
    center: tuple[float, float, float],
    size: tuple[float, float, float],
    yaw: float,
    mat: bpy.types.Material,
) -> bpy.types.Object:
    hx, hy, hz = size[0] * 0.5, size[1] * 0.5, size[2] * 0.5
    verts = [
        (-hx, -hy, 0.0), (hx, -hy, 0.0), (hx, hy, 0.0), (-hx, hy, 0.0),
        (-hx, -hy, size[2]), (hx, -hy, size[2]), (hx, hy, size[2]), (-hx, hy, size[2]),
    ]
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7),
    ]
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(mat)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = Vector((center[0], center[1], center[2]))
    obj.rotation_euler = (0.0, 0.0, float(yaw))
    scene.collection.objects.link(obj)
    return obj


def _add_light(
    scene: bpy.types.Scene,
    name: str,
    light_type: str,
    location: Vector,
    target: Vector,
    *,
    energy: float,
    color: tuple[float, float, float],
    size: float = 1.0,
    spot_size: float = 0.85,
    spot_blend: float = 0.45,
) -> bpy.types.Object:
    ldata = bpy.data.lights.new(name, type=light_type)
    ldata.energy = float(energy)
    ldata.color = color
    if light_type == "AREA":
        ldata.shape = "DISK"
        ldata.size = max(0.05, float(size))
    elif light_type == "SPOT":
        ldata.spot_size = float(spot_size)
        ldata.spot_blend = float(spot_blend)
        ldata.shadow_soft_size = max(0.05, float(size))
    lobj = bpy.data.objects.new(name, ldata)
    scene.collection.objects.link(lobj)
    lobj.location = location
    lobj.rotation_euler = (target - location).to_track_quat("-Z", "Y").to_euler()
    return lobj


def _mesh_world_bounds(context: bpy.types.Context, objects: list[bpy.types.Object]) -> tuple[Vector, Vector]:
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    lo = Vector((float("inf"), float("inf"), float("inf")))
    hi = Vector((float("-inf"), float("-inf"), float("-inf")))
    found = False
    for obj in objects:
        if obj.type != "MESH" or obj.hide_render:
            continue
        ev = obj.evaluated_get(depsgraph)
        mw = ev.matrix_world
        for corner in ev.bound_box:
            co = mw @ Vector(corner)
            lo.x = min(lo.x, co.x)
            lo.y = min(lo.y, co.y)
            lo.z = min(lo.z, co.z)
            hi.x = max(hi.x, co.x)
            hi.y = max(hi.y, co.y)
            hi.z = max(hi.z, co.z)
            found = True
    if not found:
        return Vector((-0.3, -0.05, -0.1)), Vector((0.5, 0.05, 0.15))
    return lo, hi


def _render_frames(
    scene: bpy.types.Scene,
    frame_numbers: tuple[int, ...] | list[int],
    *,
    per_frame_hook=None,
) -> list[np.ndarray]:
    """Render each frame in `frame_numbers` and return top-down (H, W, 4) float32 numpy arrays."""
    frames: list[np.ndarray] = []
    use_tga = scene.render.image_settings.file_format == "TARGA_RAW"
    ext = ".tga" if use_tga else ".png"
    with tempfile.TemporaryDirectory(prefix="cs2rig_fx_strip_") as tmp_dir:
        tmp_frame = Path(tmp_dir) / f"frame{ext}"
        scene.render.filepath = str(tmp_frame)
        for idx, frame_no in enumerate(frame_numbers):
            scene.frame_set(int(frame_no))
            if per_frame_hook is not None:
                per_frame_hook(idx, int(frame_no))
            bpy.context.view_layer.update()
            bpy.ops.render.render(write_still=True)
            img = bpy.data.images.load(str(tmp_frame), check_existing=False)
            try:
                w, h = img.size[0], img.size[1]
                buf = np.empty(w * h * 4, dtype=np.float32)
                img.pixels.foreach_get(buf)
                arr = buf.reshape((h, w, 4))[::-1, :, :].copy()
                frames.append(arr)
            finally:
                bpy.data.images.remove(img)
    return frames


def _render_weapon_fx(sess: session_mod.Session, kind: str, key: str) -> list[np.ndarray]:
    """Side-profile hero shot of a real CS2 firearm firing across 12 frames on pure black (#000000)."""
    scene = _reset_scene()
    _configure_world_black(scene)
    _configure_eevee(scene)

    weapon_key = key if kind == "weapon" else _PRESET_HERO_WEAPON.get(key, "ak47")
    weapon = sess.weapon_by_key(weapon_key) or sess.weapon_by_key("ak47")
    if weapon is None:
        weapons = sess.weapons_list()
        if not weapons:
            raise RuntimeError("No CS2 weapons available in catalog for FX preview strip.")
        weapon = weapons[0]

    root = importer.import_weapon(bpy.context, sess, weapon)
    objs = [root, *root.children_recursive]
    lo, hi = _mesh_world_bounds(bpy.context, objs)
    center = (lo + hi) * 0.5
    extent = hi - lo
    floor_z = float(lo.z) - 0.14

    # Dark matte floor to catch muzzle firelight & tumbling shell shadows.
    floor_mat = _make_matte_material("FxStrip_FloorMat", (0.014, 0.015, 0.018), roughness=0.80)
    _add_plane(scene, "FxStrip_Floor", 12.0, floor_z, floor_mat)

    # Determine weapon forward direction and side-profile camera vector.
    profile = sess.vfx_profile(weapon.key)
    try:
        base_state = combat_vfx_core.default_state(profile, fire_frame=2)
    except Exception:
        base_state = combat_vfx_core.WeaponFxState(weapon_key=weapon.key, fire_frame=2)

    if kind == "preset":
        state = combat_vfx_core.apply_preset_to_state(base_state, profile, key)
        burst_count = 3 if key == "burst" else 1
        state = replace(
            state,
            mode=combat_vfx_core.MODE_BURST,
            fire_frame=2,
            burst_count=burst_count,
            floor_z=floor_z,
        )
    else:
        state = replace(
            base_state,
            preset="authentic",
            mode=combat_vfx_core.MODE_BURST,
            fire_frame=2,
            burst_count=1,
            floor_z=floor_z,
        )

    combat_vfx.apply_fx(bpy.context, sess, root, state)

    # Find muzzle axis from the longest horizontal axis of the gun (CS2 weapons point along +X or -Y).
    if extent.x >= extent.y:
        forward = Vector((1.0, 0.0, 0.0))
    else:
        forward = Vector((0.0, 1.0, 0.0))
    # Verify muzzle direction from any spawned muzzle/flash object if present.
    fx_parts = [
        o for o in root.children_recursive
        if o.get(combat_vfx.VFX_PART_PROP) in ("muzzle_flash", "muzzle_light", "tracer")
    ]
    if fx_parts:
        delta = fx_parts[0].matrix_world.translation - center
        delta.z = 0.0
        if delta.length > 0.05:
            forward = delta.normalized()

    world_up = Vector((0.0, 0.0, 1.0))
    # Right side of the weapon (ejection port side) so gun points to the right of frame!
    cam_side = forward.cross(world_up).normalized()
    gun_len = max(0.35, float(max(extent.x, extent.y)))
    gun_h = max(0.16, float(extent.z))

    # Shift target slightly ahead of the muzzle so flash, tracer & smoke have clean black breathing room.
    target = center + forward * (gun_len * 0.36) + Vector((0.0, 0.0, gun_h * 0.06))
    cam_dist = max(0.95, gun_len * 1.48)
    cam_pos = target + cam_side * cam_dist + Vector((0.0, 0.0, gun_h * 0.24))

    cam_data = bpy.data.cameras.new("FxStrip_Cam")
    cam_data.lens = 52.0
    cam_data.clip_start = 0.02
    cam_data.clip_end = 100.0
    cam = bpy.data.objects.new("FxStrip_Cam", cam_data)
    scene.collection.objects.link(cam)
    cam.location = cam_pos
    cam.rotation_euler = (target - cam_pos).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    # Crisp rim light + soft neutral key so the gun silhouette pops cleanly against #000000.
    _add_light(
        scene,
        "FxStrip_Rim",
        "AREA",
        center - cam_side * (cam_dist * 0.9) + Vector((0.0, 0.0, gun_len * 1.1)),
        center,
        energy=95.0,
        color=(0.78, 0.88, 1.0),
        size=gun_len * 1.4,
    )
    _add_light(
        scene,
        "FxStrip_Key",
        "AREA",
        center + cam_side * (cam_dist * 0.85) - forward * (gun_len * 0.4) + Vector((0.0, 0.0, gun_len * 0.7)),
        center,
        energy=42.0,
        color=(0.98, 0.96, 0.94),
        size=gun_len * 1.2,
    )

    frame_numbers = list(range(1, STRIP_FRAMES + 1))
    return _render_frames(scene, frame_numbers)


def _setup_wide_arena(scene: bpy.types.Scene, *, is_weather: bool = False) -> tuple[bpy.types.Object, bpy.types.Object]:
    """Wide open pure-black (#000000) arena with dark matte floor and 2 subtle flanking crates."""
    floor_mat = _make_matte_material("FxArena_FloorMat", (0.020, 0.022, 0.026), roughness=0.78)
    crate_mat = _make_matte_material("FxArena_CrateMat", (0.055, 0.058, 0.065), roughness=0.74)

    _add_plane(scene, "FxArena_Floor", 40.0, 0.0, floor_mat)
    _add_box(scene, "FxArena_Crate_L", (-3.6, 2.2, 0.0), (1.15, 1.15, 1.05), 0.28, crate_mat)
    _add_box(scene, "FxArena_Crate_R", (3.8, 2.5, 0.0), (1.35, 1.05, 0.85), -0.35, crate_mat)

    cam_data = bpy.data.cameras.new("FxArena_Cam")
    cam_data.lens = 35.0
    cam_data.clip_start = 0.05
    cam_data.clip_end = 150.0
    cam = bpy.data.objects.new("FxArena_Cam", cam_data)
    scene.collection.objects.link(cam)
    cam.location = Vector((0.0, -8.8, 3.1))
    target = Vector((0.0, 0.0, 1.45))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    # Dramatic overhead/back-rim spotlight + soft arena fill so smoke, rain, snow, fog & crates read clearly.
    spot = _add_light(
        scene,
        "FxArena_Spot",
        "SPOT",
        Vector((-2.6, 4.2, 7.6)),
        Vector((0.0, 0.0, 1.1)),
        energy=1800.0 if is_weather else 950.0,
        color=(0.86, 0.92, 1.0),
        size=0.45,
        spot_size=math.radians(56.0),
        spot_blend=0.55,
    )
    _add_light(
        scene,
        "FxArena_Key",
        "AREA",
        Vector((4.8, -4.4, 5.2)),
        Vector((0.0, 0.0, 1.2)),
        energy=260.0 if is_weather else 320.0,
        color=(1.0, 0.96, 0.90),
        size=3.2,
    )
    return cam, spot


def _render_utility_fx(sess: session_mod.Session | None, key: str) -> list[np.ndarray]:
    """Wide-arena 12-frame animation of a CS2 Utility Grenade on pure black (#000000)."""
    scene = _reset_scene()
    _configure_world_black(scene)
    _configure_eevee(scene)
    cam, _spot = _setup_wide_arena(scene, is_weather=False)

    if key == "smoke_sprite":
        state = world_fx_core.default_utility_state(
            "smoke_grenade",
            start_frame=1,
            mode=world_fx_core.MODE_ANIMATED,
            smoke_style=world_fx_core.SMOKE_STYLE_SPRITE,
        )
    else:
        fx_type = key if key in world_fx_core.UTILITY_SPECS else "smoke_grenade"
        state = world_fx_core.default_utility_state(
            fx_type,
            start_frame=1,
            mode=world_fx_core.MODE_ANIMATED,
        )

    if key in ("molotov", "incendiary"):
        cam.location = Vector((0.0, -7.2, 2.5))
        cam.rotation_euler = (Vector((0.0, 0.0, 1.0)) - cam.location).to_track_quat("-Z", "Y").to_euler()
    elif key == "flashbang":
        cam.location = Vector((0.0, -6.2, 2.1))
        cam.rotation_euler = (Vector((0.0, 0.0, 1.2)) - cam.location).to_track_quat("-Z", "Y").to_euler()

    world_fx.spawn_utility_fx(bpy.context, sess, state, location=(0.0, 0.0, 0.0))
    frame_numbers = _UTILITY_FRAMES.get(key, tuple(range(1, STRIP_FRAMES + 1)))
    return _render_frames(scene, frame_numbers)


def _render_weather_fx(key: str) -> list[np.ndarray]:
    """Wide-arena 12-frame looping animation of a CS2 Weather system on pure black (#000000)."""
    scene = _reset_scene()
    _configure_world_black(scene)
    _configure_eevee(scene)
    _cam, spot = _setup_wide_arena(scene, is_weather=True)

    wtype = key if key in world_fx_core.WEATHER_SPECS else "rain"
    base = world_fx_core.default_weather_state(wtype, floor_z=0.0, freeze_mode=False)
    state = replace(
        base,
        bounds_radius=8.5,
        bounds_height=7.5,
        density=min(3.5, base.density * 1.45),
        intensity=min(4.0, base.intensity * 1.25),
    )
    world_fx.apply_weather(bpy.context, state, location=(0.0, 0.0, 0.0))

    # For volumetric fog, gently sweep the spotlight across the 12 frames so god-rays animate live!
    def _hook(idx: int, _frame_no: int) -> None:
        if wtype == "fog_volume":
            ang = (idx / float(STRIP_FRAMES)) * math.tau
            spot.location = Vector((-2.6 + math.sin(ang) * 1.8, 4.2 + math.cos(ang) * 0.9, 7.6))
            spot.rotation_euler = (Vector((0.0, 0.0, 1.1)) - spot.location).to_track_quat("-Z", "Y").to_euler()

    return _render_frames(scene, _WEATHER_FRAMES, per_frame_hook=_hook)


def render_item_strip(
    sess: session_mod.Session | None,
    preview_dir: Path,
    kind: str,
    key: str,
    *,
    overwrite: bool = False,
) -> Path:
    """Render and atomically save one 12-frame 4608x216 RGBA PNG strip for `(kind, key)`."""
    target_png = Path(preview_dir) / vfxbrowse.strip_filename(kind, key)
    if not overwrite and target_png.is_file() and target_png.stat().st_size > 0:
        return target_png

    if kind in ("preset", "weapon"):
        if sess is None:
            sess = session_mod.get()
        frames = _render_weapon_fx(sess, kind, key)
    elif kind == "utility":
        frames = _render_utility_fx(sess, key)
    elif kind == "weather":
        frames = _render_weather_fx(key)
    else:
        raise ValueError(f"Unsupported FX strip kind: {kind!r}")

    write_strip_png(target_png, frames)
    return target_png


def run(job: dict) -> int:
    preview_dir = Path(job["preview_dir"])
    overwrite = bool(job.get("overwrite", False))
    items = list(job.get("items", []))
    rendered = 0

    sess: session_mod.Session | None = None
    try:
        sess = session_mod.get()
    except Exception:
        sess = None

    for item in items:
        kind = str(item.get("kind", "")).strip().lower()
        key = str(item.get("key", "")).strip().lower()
        if not kind or not key:
            continue
        try:
            render_item_strip(sess, preview_dir, kind, key, overwrite=overwrite)
            rendered += 1
            print(f"FX_STRIP OK {kind}:{key}", flush=True)
        except Exception as exc:
            print(f"FX_STRIP ERR {kind}:{key}: {exc}", flush=True)
    return rendered


def _sweep_unused_non_pool_datablocks() -> None:
    """Purge 0-user temporary stage datablocks while keeping `vfx_pool` assets warm in memory."""
    for coll in (
        bpy.data.meshes,
        bpy.data.lights,
        bpy.data.cameras,
        bpy.data.materials,
        bpy.data.node_groups,
        bpy.data.actions,
        bpy.data.images,
    ):
        for item in list(coll):
            try:
                if item.users == 0 and not item.get(vfx_pool.VFX_POOL_PROP):
                    coll.remove(item)
            except ReferenceError:
                pass


class _WarmStripRenderer:
    """Persistent warm Blender/EEVEE renderer that reuses Session, vfx_pool, and hero weapon across strips."""

    def __init__(self, sess: session_mod.Session | None) -> None:
        self.sess = sess
        self.scene = _reset_scene()
        _configure_world_black(self.scene)
        _configure_eevee(self.scene)
        self._weapon_key: str = ""
        self._weapon_root: bpy.types.Object | None = None
        self._stage_objs: list[bpy.types.Object] = []

        if self.sess is not None:
            try:
                self.sess.ensure_vfx_textures_batch(vfx_pool.CORE_VFX_TEXTURES)
            except Exception:
                pass

    def _clear_stage(self) -> None:
        for obj in self._stage_objs:
            try:
                if obj.name in bpy.data.objects:
                    bpy.data.objects.remove(obj, do_unlink=True)
            except ReferenceError:
                pass
        self._stage_objs.clear()

    def _clear_weapon(self) -> None:
        if self._weapon_root is not None:
            try:
                if self._weapon_root.name in bpy.data.objects:
                    combat_vfx.remove_fx(self._weapon_root)
                    importer.remove_weapon(self._weapon_root)
            except Exception:
                pass
        self._weapon_root = None
        self._weapon_key = ""

    def _clear_world_fx(self) -> None:
        world_fx.remove_all_world_fx(self.scene)

    def _render_weapon_warm(self, kind: str, key: str) -> list[np.ndarray]:
        if self.sess is None:
            self.sess = session_mod.get()
        self._clear_world_fx()
        self._clear_stage()

        weapon_key = key if kind == "weapon" else _PRESET_HERO_WEAPON.get(key, "ak47")
        weapon = self.sess.weapon_by_key(weapon_key) or self.sess.weapon_by_key("ak47")
        if weapon is None:
            weapons = self.sess.weapons_list()
            if not weapons:
                raise RuntimeError("No CS2 weapons available in catalog for FX preview strip.")
            weapon = weapons[0]

        if self._weapon_root is not None and self._weapon_key == weapon.key and self._weapon_root.name in bpy.data.objects:
            combat_vfx.remove_fx(self._weapon_root)
            root = self._weapon_root
        else:
            self._clear_weapon()
            root = importer.import_weapon(bpy.context, self.sess, weapon)
            self._weapon_root = root
            self._weapon_key = weapon.key

        objs = [root, *root.children_recursive]
        lo, hi = _mesh_world_bounds(bpy.context, objs)
        center = (lo + hi) * 0.5
        extent = hi - lo
        floor_z = float(lo.z) - 0.14

        floor_mat = _make_matte_material("FxStrip_FloorMat", (0.014, 0.015, 0.018), roughness=0.80)
        self._stage_objs.append(_add_plane(self.scene, "FxStrip_Floor", 12.0, floor_z, floor_mat))

        profile = self.sess.vfx_profile(weapon.key)
        try:
            base_state = combat_vfx_core.default_state(profile, fire_frame=2)
        except Exception:
            base_state = combat_vfx_core.VfxState(weapon_key=weapon.key, fire_frame=2)

        if kind == "preset":
            state = combat_vfx_core.apply_preset_to_state(base_state, profile, key)
            burst_count = 3 if key == "burst" else 1
            state = replace(
                state,
                mode=combat_vfx_core.MODE_BURST,
                fire_frame=2,
                burst_count=burst_count,
                floor_z=floor_z,
            )
        else:
            state = replace(
                base_state,
                preset="authentic",
                mode=combat_vfx_core.MODE_BURST,
                fire_frame=2,
                burst_count=1,
                floor_z=floor_z,
            )

        combat_vfx.apply_fx(bpy.context, self.sess, root, state)

        if extent.x >= extent.y:
            forward = Vector((1.0, 0.0, 0.0))
        else:
            forward = Vector((0.0, 1.0, 0.0))
        fx_parts = [
            o
            for o in root.children_recursive
            if o.get(combat_vfx.VFX_PART_PROP) in ("muzzle_flash", "muzzle_light", "tracer")
        ]
        if fx_parts:
            delta = fx_parts[0].matrix_world.translation - center
            delta.z = 0.0
            if delta.length > 0.05:
                forward = delta.normalized()

        world_up = Vector((0.0, 0.0, 1.0))
        cam_side = forward.cross(world_up).normalized()
        gun_len = max(0.35, float(max(extent.x, extent.y)))
        gun_h = max(0.16, float(extent.z))

        target = center + forward * (gun_len * 0.36) + Vector((0.0, 0.0, gun_h * 0.06))
        cam_dist = max(0.95, gun_len * 1.48)
        cam_pos = target + cam_side * cam_dist + Vector((0.0, 0.0, gun_h * 0.24))

        cam_data = bpy.data.cameras.new("FxStrip_Cam")
        cam_data.lens = 52.0
        cam_data.clip_start = 0.02
        cam_data.clip_end = 100.0
        cam = bpy.data.objects.new("FxStrip_Cam", cam_data)
        self.scene.collection.objects.link(cam)
        cam.location = cam_pos
        cam.rotation_euler = (target - cam_pos).to_track_quat("-Z", "Y").to_euler()
        self.scene.camera = cam
        self._stage_objs.append(cam)

        self._stage_objs.append(
            _add_light(
                self.scene,
                "FxStrip_Rim",
                "AREA",
                center - cam_side * (cam_dist * 0.9) + Vector((0.0, 0.0, gun_len * 1.1)),
                center,
                energy=95.0,
                color=(0.78, 0.88, 1.0),
                size=gun_len * 1.4,
            )
        )
        self._stage_objs.append(
            _add_light(
                self.scene,
                "FxStrip_Key",
                "AREA",
                center + cam_side * (cam_dist * 0.85) - forward * (gun_len * 0.4) + Vector((0.0, 0.0, gun_len * 0.7)),
                center,
                energy=42.0,
                color=(0.98, 0.96, 0.94),
                size=gun_len * 1.2,
            )
        )

        frames = _render_frames(self.scene, list(range(1, STRIP_FRAMES + 1)))
        combat_vfx.remove_fx(root)
        self._clear_stage()
        _sweep_unused_non_pool_datablocks()
        return frames

    def _setup_arena_warm(self, *, is_weather: bool) -> tuple[bpy.types.Object, bpy.types.Object]:
        before = set(self.scene.collection.objects)
        cam, spot = _setup_wide_arena(self.scene, is_weather=is_weather)
        for obj in self.scene.collection.objects:
            if obj not in before:
                self._stage_objs.append(obj)
        return cam, spot

    def _render_utility_warm(self, key: str) -> list[np.ndarray]:
        self._clear_weapon()
        self._clear_world_fx()
        self._clear_stage()
        cam, _spot = self._setup_arena_warm(is_weather=False)

        if key == "smoke_sprite":
            state = world_fx_core.default_utility_state(
                "smoke_grenade",
                start_frame=1,
                mode=world_fx_core.MODE_ANIMATED,
                smoke_style=world_fx_core.SMOKE_STYLE_SPRITE,
            )
        else:
            fx_type = key if key in world_fx_core.UTILITY_SPECS else "smoke_grenade"
            state = world_fx_core.default_utility_state(
                fx_type,
                start_frame=1,
                mode=world_fx_core.MODE_ANIMATED,
            )

        if key in ("molotov", "incendiary"):
            cam.location = Vector((0.0, -7.2, 2.5))
            cam.rotation_euler = (Vector((0.0, 0.0, 1.0)) - cam.location).to_track_quat("-Z", "Y").to_euler()
        elif key == "flashbang":
            cam.location = Vector((0.0, -6.2, 2.1))
            cam.rotation_euler = (Vector((0.0, 0.0, 1.2)) - cam.location).to_track_quat("-Z", "Y").to_euler()

        world_fx.spawn_utility_fx(bpy.context, self.sess, state, location=(0.0, 0.0, 0.0))
        frame_numbers = _UTILITY_FRAMES.get(key, tuple(range(1, STRIP_FRAMES + 1)))
        frames = _render_frames(self.scene, frame_numbers)
        self._clear_world_fx()
        self._clear_stage()
        _sweep_unused_non_pool_datablocks()
        return frames

    def _render_weather_warm(self, key: str) -> list[np.ndarray]:
        self._clear_weapon()
        self._clear_world_fx()
        self._clear_stage()
        _cam, spot = self._setup_arena_warm(is_weather=True)

        wtype = key if key in world_fx_core.WEATHER_SPECS else "rain"
        base = world_fx_core.default_weather_state(wtype, floor_z=0.0, freeze_mode=False)
        state = replace(
            base,
            bounds_radius=8.5,
            bounds_height=7.5,
            density=min(3.5, base.density * 1.45),
            intensity=min(4.0, base.intensity * 1.25),
        )
        world_fx.apply_weather(bpy.context, state, location=(0.0, 0.0, 0.0))

        def _hook(idx: int, _frame_no: int) -> None:
            if wtype == "fog_volume":
                ang = (idx / float(STRIP_FRAMES)) * math.tau
                spot.location = Vector((-2.6 + math.sin(ang) * 1.8, 4.2 + math.cos(ang) * 0.9, 7.6))
                spot.rotation_euler = (Vector((0.0, 0.0, 1.1)) - spot.location).to_track_quat("-Z", "Y").to_euler()

        frames = _render_frames(self.scene, _WEATHER_FRAMES, per_frame_hook=_hook)
        self._clear_world_fx()
        self._clear_stage()
        _sweep_unused_non_pool_datablocks()
        return frames

    def render_item(self, preview_dir: Path, kind: str, key: str, *, overwrite: bool = False) -> Path:
        target_png = Path(preview_dir) / vfxbrowse.strip_filename(kind, key)
        if not overwrite and target_png.is_file() and target_png.stat().st_size > 0:
            return target_png
        if kind in ("preset", "weapon"):
            frames = self._render_weapon_warm(kind, key)
        elif kind == "utility":
            frames = self._render_utility_warm(key)
        elif kind == "weather":
            frames = self._render_weather_warm(key)
        else:
            raise ValueError(f"Unsupported FX strip kind: {kind!r}")
        write_strip_png(target_png, frames)
        return target_png


def run_daemon(config: dict) -> int:
    """Persistent warm JSONL daemon: renders strips on demand without restarting Blender."""
    preview_dir = Path(config["preview_dir"])
    preview_dir.mkdir(parents=True, exist_ok=True)
    overwrite = bool(config.get("overwrite", False))
    idle_timeout = float(config.get("idle_timeout", 60.0))

    sess: session_mod.Session | None = None
    try:
        sess = session_mod.get()
    except Exception:
        sess = None

    renderer = _WarmStripRenderer(sess)

    # Read stdin lines on a tiny background thread so idle_timeout works cleanly on Windows.
    line_q: queue.Queue[str | None] = queue.Queue()

    def _stdin_reader() -> None:
        try:
            for raw in sys.stdin:
                line_q.put(raw)
        except Exception:
            pass
        finally:
            line_q.put(None)

    threading.Thread(target=_stdin_reader, daemon=True).start()
    print(json.dumps({"event": "ready"}), flush=True)

    rendered = 0
    while True:
        try:
            raw = line_q.get(timeout=idle_timeout if idle_timeout > 0 else None)
        except queue.Empty:
            break
        if raw is None:
            break
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        cmd = str(msg.get("cmd", "")).strip().lower()
        if cmd == "quit":
            break
        if cmd == "render":
            items = list(msg.get("items", []))
            for item in items:
                kind = str(item.get("kind", "")).strip().lower()
                key = str(item.get("key", "")).strip().lower()
                if not kind or not key:
                    continue
                ok = False
                try:
                    renderer.render_item(preview_dir, kind, key, overwrite=overwrite)
                    ok = True
                    rendered += 1
                except Exception as exc:
                    print(json.dumps({"event": "error", "kind": kind, "key": key, "error": str(exc)}), flush=True)
                print(json.dumps({"event": "done", "kind": kind, "key": key, "ok": ok}), flush=True)

    renderer._clear_weapon()
    renderer._clear_world_fx()
    renderer._clear_stage()
    return rendered


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    if not argv:
        raise SystemExit("Usage: fx_preview_build.py -- <job.json> | --daemon <config.json>")
    if argv[0] == "--daemon":
        if len(argv) < 2:
            raise SystemExit("Usage: fx_preview_build.py -- --daemon <config.json>")
        cfg = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        run_daemon(cfg)
    else:
        job_data = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        count = run(job_data)
        print(f"FX_STRIPS DONE {count}", flush=True)
