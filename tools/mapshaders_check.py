"""Headless Blender 5.3 verification for Track 1 map shaders, normals, and allocator.

Run with:
    blender --background --factory-startup --python tools/mapshaders_check.py
"""

from __future__ import annotations

import math
import shutil
import sys
import time
import warnings
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from cs2_rigs import map_build  # noqa: E402
from cs2_rigs.core import mapshaders  # noqa: E402

SCRATCH_ROOT = Path(r"D:\cs2-rigs-scratch\v0110-overnight")
RENDER_DIR = SCRATCH_ROOT / "renders_shaders"
ANUBIS_SRC = Path(r"C:\Users\Andrew\AppData\Local\cs2-rigs\maps\de_anubis\de_anubis.blend")
ANUBIS_COPY_DIR = SCRATCH_ROOT / "anubis_copy"


def _set_eevee_engine(scene: bpy.types.Scene) -> str:
    for engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            scene.render.engine = engine
            return engine
        except TypeError:
            continue
    raise RuntimeError("No EEVEE render engine available")


def _configure_render(scene: bpy.types.Scene, width: int = 960, height: int = 540) -> None:
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "AgX"


def _render_both(scene: bpy.types.Scene, prefix: str) -> tuple[Path, Path]:
    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    cycles_path = RENDER_DIR / f"{prefix}_cycles.png"
    eevee_path = RENDER_DIR / f"{prefix}_eevee.png"

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.cycles.use_denoising = True
    scene.render.filepath = str(cycles_path)
    bpy.ops.render.render(write_still=True)

    _set_eevee_engine(scene)
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 32
    if hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = True
    scene.render.filepath = str(eevee_path)
    bpy.ops.render.render(write_still=True)
    return cycles_path, eevee_path


def check_allocator() -> None:
    soft = map_build._set_allocator_soft_limit(2 << 30)
    clean = map_build._clean_allocator_buffers()
    print(f"[ALLOCATOR] soft_limit={soft}, clean_buffers={clean}")


def check_normals_cleaning() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # 1. Defective architectural box with degenerate zero-area stitch triangles
    mesh_box = bpy.data.meshes.new("DefectiveBox")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    # Add two zero-area degenerate stitch triangles (collinear vertices)
    v0 = bm.verts.new((1.0, 0.0, 0.0))
    v1 = bm.verts.new((1.0, 0.5, 0.0))
    v2 = bm.verts.new((1.0, 1.0, 0.0))
    bm.faces.new((v0, v1, v2))
    v3 = bm.verts.new((-1.0, 0.0, 0.0))
    v4 = bm.verts.new((-1.0, 0.0, 0.0))
    v5 = bm.verts.new((-1.0, 1.0, 0.0))
    bm.faces.new((v3, v4, v5))
    bm.to_mesh(mesh_box)
    bm.free()
    obj_box = bpy.data.objects.new("DefectiveBox", mesh_box)
    scene.collection.objects.link(obj_box)

    # 2. Intact smooth UV sphere (must remain untouched)
    mesh_sphere = bpy.data.meshes.new("IntactSphere")
    bm_s = bmesh.new()
    bmesh.ops.create_uvsphere(bm_s, u_segments=16, v_segments=8, radius=1.0)
    for f in bm_s.faces:
        f.smooth = True
    bm_s.to_mesh(mesh_sphere)
    bm_s.free()
    obj_sphere = bpy.data.objects.new("IntactSphere", mesh_sphere)
    obj_sphere.location = (4.0, 0.0, 0.0)
    scene.collection.objects.link(obj_sphere)

    sphere_polys_before = len(mesh_sphere.polygons)
    stats = map_build._clean_and_sharpen_map_normals([obj_box, obj_sphere], crease_angle_deg=42.0)
    print(f"[NORMALS] stats={stats}")

    assert stats["meshes_scanned"] == 2
    assert stats["meshes_repaired"] == 1
    assert stats["degenerate_faces"] >= 2
    assert stats["sharp_edges"] >= 12
    assert len(mesh_sphere.polygons) == sphere_polys_before

    # Verify all box corner normals are finite unit vectors and no zero-area faces remain
    areas = np.empty(len(mesh_box.polygons), dtype=np.float32)
    mesh_box.polygons.foreach_get("area", areas)
    assert np.all(areas >= 1e-6), f"Degenerate faces remained: min area={areas.min()}"
    n_buf = np.empty(len(mesh_box.loops) * 3, dtype=np.float32)
    mesh_box.corner_normals.foreach_get("vector", n_buf)
    norms = np.linalg.norm(n_buf.reshape(-1, 3), axis=1)
    assert np.all(np.isfinite(norms)) and np.allclose(norms, 1.0, atol=1e-3)
    print("[NORMALS] PASS: degenerate faces removed, 90-deg creases sharpened, smooth sphere untouched")


def _new_material(name: str, base_color=(0.8, 0.8, 0.8, 1.0), roughness=0.5) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    tree = mat.node_tree
    bsdf = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = base_color
    bsdf.inputs["Roughness"].default_value = roughness
    return mat


def _make_checker_material(name: str) -> bpy.types.Material:
    mat = bpy.data.materials.new(name)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    tree = mat.node_tree
    bsdf = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    chk = tree.nodes.new("ShaderNodeTexChecker")
    chk.inputs["Scale"].default_value = 14.0
    chk.inputs["Color1"].default_value = (0.82, 0.76, 0.65, 1.0)
    chk.inputs["Color2"].default_value = (0.28, 0.36, 0.42, 1.0)
    tree.links.new(chk.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.55
    return mat


def check_showcase_scene() -> tuple[Path, Path]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    top = bpy.data.collections.new("showcase")
    top[map_build.MAP_NAME_PROP] = "showcase"
    scene.collection.children.link(top)

    # Sky world
    world = bpy.data.worlds.new("ShowcaseSky")
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    wtree = world.node_tree
    bg = next(n for n in wtree.nodes if n.type == "BACKGROUND")
    sky = wtree.nodes.new("ShaderNodeTexSky")
    for sky_mode in ("MULTIPLE_SCATTERING", "SINGLE_SCATTERING", "NISHITA"):
        try:
            sky.sky_type = sky_mode
            break
        except TypeError:
            continue
    sky.sun_elevation = math.radians(32.0)
    sky.sun_rotation = math.radians(35.0)
    wtree.links.new(sky.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 0.14
    scene.world = world

    # Sun light
    sun_data = bpy.data.lights.new("Sun", type="SUN")
    sun_data.energy = 2.0
    sun_data.angle = math.radians(1.0)
    sun_obj = bpy.data.objects.new("Sun", sun_data)
    sun_obj.rotation_euler = (math.radians(52.0), math.radians(10.0), math.radians(-35.0))
    top.objects.link(sun_obj)

    # Floor
    bpy.ops.mesh.primitive_plane_add(size=18.0, location=(0.0, 0.0, 0.0))
    floor = bpy.context.active_object
    floor.name = "Floor"
    floor.data.materials.append(_make_checker_material("floor_checker"))
    scene.collection.objects.unlink(floor)
    top.objects.link(floor)

    # 1. Snow mound
    bpy.ops.mesh.primitive_uv_sphere_add(segments=48, ring_count=24, radius=1.35, location=(-3.2, 0.4, 0.25))
    snow_obj = bpy.context.active_object
    snow_obj.name = "SnowMound"
    snow_obj.scale = (1.15, 1.0, 0.45)
    for p in snow_obj.data.polygons:
        p.use_smooth = True
    snow_mat = _new_material("snow_footsteps_1", (0.86, 0.90, 0.95, 1.0), roughness=0.45)
    snow_obj.data.materials.append(snow_mat)
    scene.collection.objects.unlink(snow_obj)
    top.objects.link(snow_obj)

    # 2. Glass pane (standing between sun and checker floor -> tinted transparent shadow!)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-0.6, 0.2, 1.15))
    glass_obj = bpy.context.active_object
    glass_obj.name = "GlassPane"
    glass_obj.scale = (1.8, 0.05, 2.2)
    glass_mat = _new_material("cs_office_glass_01", (0.7, 0.85, 0.95, 1.0), roughness=0.05)
    glass_obj.data.materials.append(glass_mat)
    scene.collection.objects.unlink(glass_obj)
    top.objects.link(glass_obj)

    # 3. Water canal pool (water plane suspended above lit tiled floor)
    bpy.ops.mesh.primitive_plane_add(size=2.6, location=(2.4, 0.2, 0.55))
    water_obj = bpy.context.active_object
    water_obj.name = "WaterCanal"
    water_mat = _new_material("anubis_water_canal", (0.5, 0.5, 0.5, 1.0), roughness=0.5)
    water_obj.data.materials.append(water_mat)
    scene.collection.objects.unlink(water_obj)
    top.objects.link(water_obj)

    # 4. Tinted + UV2 architectural block
    bpy.ops.mesh.primitive_cube_add(size=1.4, location=(0.2, 2.8, 0.7))
    tint_obj = bpy.context.active_object
    tint_obj.name = "TintedBlock"
    tint_obj.data.uv_layers.new(name="UVMap.001")
    tint_mat = _new_material("plaster_warm", (0.85, 0.85, 0.85, 1.0), roughness=0.65)
    tint_obj.data.materials.append(tint_mat)
    scene.collection.objects.unlink(tint_obj)
    top.objects.link(tint_obj)

    extras = {
        "version": 4,
        "shaders": {
            "cs_office_glass_01": mapshaders.MapMaterialShader(
                name="cs_office_glass_01",
                shader="csgo_glass.vfx",
                kind="glass",
                glass_tint=(0.78, 0.93, 0.98),
                glass_transmission=0.92,
                glass_roughness=0.03,
                glass_no_shadow=True,
            ).as_dict(),
            "anubis_water_canal": mapshaders.MapMaterialShader(
                name="anubis_water_canal",
                shader="csgo_water_fancy.vfx",
                kind="water",
                water_fog_color=(0.004, 0.416, 0.502),
                water_decay_color=(0.596, 0.812, 0.827),
                water_ripple_strength=0.75,
            ).as_dict(),
            "plaster_warm": mapshaders.MapMaterialShader(
                name="plaster_warm",
                shader="csgo_environment.vfx",
                kind="tint",
                color_tint=(0.92, 0.72, 0.52),
                uv2_detail_blend=0.45,
                uv2_detail_scale=(5.0, 5.0),
            ).as_dict(),
        },
    }

    stats1 = map_build._apply_map_shaders(top, extras)
    stats2 = map_build._apply_map_shaders(top, extras)
    print(f"[SHOWCASE] pass1={stats1}, pass2_idempotent={stats2}")
    assert stats1 == {"snow": 1, "glass": 1, "water": 1, "tint": 1}, f"Unexpected stats: {stats1}"
    assert stats2 == {"snow": 0, "glass": 0, "water": 0, "tint": 0}, f"Not idempotent: {stats2}"

    # Verify wetness skips glass & water cleanly
    wet_count = map_build._add_wetness(top)
    assert map_build.WETNESS_MATERIAL_PROP not in glass_mat.keys()
    assert map_build.WETNESS_MATERIAL_PROP not in water_mat.keys()
    print(f"[SHOWCASE] wetness_injected={wet_count} (glass & water skipped)")

    # Camera framing all 4 showcase objects
    cam_data = bpy.data.cameras.new("Cam")
    cam_data.lens = 35.0
    cam_obj = bpy.data.objects.new("Cam", cam_data)
    cam_obj.location = (0.0, -7.2, 3.6)
    direction = Vector((0.0, 0.6, 0.85)) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    _configure_render(scene, 960, 540)
    paths = _render_both(scene, "showcase")
    print(f"[SHOWCASE] rendered: {paths[0]} & {paths[1]}")
    return paths


def check_real_anubis() -> tuple[Path, Path] | None:
    if not ANUBIS_SRC.is_file():
        print(f"[ANUBIS] skipped (not found at {ANUBIS_SRC})")
        return None

    ANUBIS_COPY_DIR.mkdir(parents=True, exist_ok=True)
    copy_path = ANUBIS_COPY_DIR / "de_anubis.blend"
    t_copy = time.perf_counter()
    shutil.copy2(ANUBIS_SRC, copy_path)
    print(f"[ANUBIS] copied to scratch {copy_path} in {time.perf_counter() - t_copy:.2f}s")

    bpy.ops.wm.open_mainfile(filepath=str(copy_path), load_ui=False)
    top = next((c for c in bpy.data.collections if c.get(map_build.MAP_NAME_PROP) == "de_anubis"), None)
    assert top is not None, "de_anubis collection not found"

    t0 = time.perf_counter()
    normal_stats = map_build._clean_and_sharpen_map_normals(list(top.all_objects))
    t_norm = time.perf_counter() - t0

    t1 = time.perf_counter()
    shader_stats1 = map_build._apply_map_shaders(top, None)
    t_shad1 = time.perf_counter() - t1

    t2 = time.perf_counter()
    shader_stats2 = map_build._apply_map_shaders(top, None)
    t_shad2 = time.perf_counter() - t2

    print(f"[ANUBIS] normals ({t_norm:.2f}s): {normal_stats}")
    print(f"[ANUBIS] shaders pass1 ({t_shad1:.2f}s): {shader_stats1}")
    print(f"[ANUBIS] shaders pass2 ({t_shad2:.2f}s): {shader_stats2}")

    assert t_shad1 < 3.0, f"Shader upgrade too slow: {t_shad1:.2f}s"
    assert shader_stats2 == {"snow": 0, "glass": 0, "water": 0, "tint": 0}, f"Not idempotent: {shader_stats2}"

    # Verify expected Anubis materials upgraded
    for mat_name, expected in (
        ("anubis_water_canal", "water"),
        ("anubis_water_coast", "water"),
    ):
        matches = [m for m in bpy.data.materials if mapshaders.normalize_material_name(m.name) == mat_name]
        assert matches, f"Expected material {mat_name} in Anubis"
        for m in matches:
            assert m.get(map_build.MAP_SHADER_KIND_PROP) == expected, f"{m.name} not upgraded to {expected}"

    # Verify frames/bars were NOT misclassified as glass
    for m in bpy.data.materials:
        low = m.name.lower()
        if "frame" in low or "bars" in low or "opaque" in low:
            assert m.get(map_build.MAP_SHADER_KIND_PROP) != "glass", f"Misclassified {m.name} as glass!"

    # Position camera overlooking anubis_water_canal
    scene = bpy.context.scene
    sky_world = next((w for w in bpy.data.worlds if w.get(map_build.WORLD_KIND_PROP) == "sky"), None)
    if sky_world is not None:
        scene.world = sky_world

    canal_obj = None
    for obj in top.all_objects:
        if obj.type != "MESH":
            continue
        if any(
            s.material is not None and "anubis_water_canal" in s.material.name.lower()
            for s in obj.material_slots
        ):
            canal_obj = obj
            break
    assert canal_obj is not None, "No mesh with anubis_water_canal found"

    bbox = [canal_obj.matrix_world @ Vector(corner) for corner in canal_obj.bound_box]
    center = sum(bbox, Vector((0.0, 0.0, 0.0))) / 8.0
    water_z = max(v.z for v in bbox)
    cam_data = bpy.data.cameras.new("AnubisWaterCam")
    cam_data.lens = 28.0
    cam_data.clip_end = 500.0
    cam_obj = bpy.data.objects.new("AnubisWaterCam", cam_data)
    cam_obj.location = Vector((center.x, center.y + 1.5, water_z + 2.4))
    direction = Vector((center.x, center.y + 8.5, water_z - 0.1)) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    _configure_render(scene, 960, 540)
    paths = _render_both(scene, "anubis_water")
    print(f"[ANUBIS] rendered: {paths[0]} & {paths[1]}")
    return paths


def main() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        check_allocator()
        check_normals_cleaning()
        check_showcase_scene()
        check_real_anubis()

    dep_warnings = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    if dep_warnings:
        for w in dep_warnings:
            print(f"[WARN] {w.filename}:{w.lineno}: {w.message}")
        raise AssertionError(f"Caught {len(dep_warnings)} DeprecationWarning(s)")
    print("[MAPSHADERS_CHECK] ALL CHECKS PASSED WITH 0 DEPRECATION WARNINGS")


if __name__ == "__main__":
    main()
