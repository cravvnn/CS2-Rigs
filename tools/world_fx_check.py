"""End-to-end Blender 5.3 World FX (Utility FX, Weather & Surface Weather) verification & proof renders.

Run headless:
    blender --background --factory-startup --python tools/world_fx_check.py -- <out_dir>
"""

from __future__ import annotations

import math
import sys
import tempfile
import time
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import importer, session, vfx_pool, weather_coat, world_fx  # noqa: E402
from cs2_rigs.core import world_fx as wf_core  # noqa: E402


def _setup_cycles(scene: bpy.types.Scene, *, samples: int = 32, res_x: int = 960, res_y: int = 540) -> None:
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.refresh_devices()
        for dev_type in ("OPTIX", "CUDA", "HIP", "METAL"):
            try:
                prefs.compute_device_type = dev_type
                prefs.refresh_devices()
                if any(d.type == dev_type for d in prefs.devices):
                    for d in prefs.devices:
                        d.use = d.type == dev_type
                    scene.cycles.device = "GPU"
                    break
            except Exception:
                continue
        else:
            scene.cycles.device = "CPU"
    except Exception:
        scene.cycles.device = "CPU"
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"


def _setup_eevee(scene: bpy.types.Scene, *, res_x: int = 960, res_y: int = 540) -> None:
    scene.render.engine = "BLENDER_EEVEE"
    if hasattr(scene.eevee, "taa_render_samples"):
        scene.eevee.taa_render_samples = 32
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"


def _reset_scene() -> bpy.types.Context:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ctx = bpy.context
    ctx.scene.render.fps = 30
    ctx.scene.view_settings.view_transform = "AgX"
    return ctx


def _place_camera(
    scene: bpy.types.Scene,
    location: tuple[float, float, float],
    target: tuple[float, float, float],
    lens: float = 36.0,
) -> bpy.types.Object:
    cam_data = bpy.data.cameras.new("WFX_Proof_Cam")
    cam_data.lens = lens
    cam_data.clip_start = 0.02
    cam_data.clip_end = 250.0
    cam = bpy.data.objects.new("WFX_Proof_Cam", cam_data)
    scene.collection.objects.link(cam)
    cam.location = Vector(location)
    direction = Vector(target) - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    return cam


def _add_stage(
    scene: bpy.types.Scene,
    *,
    daylight: bool = False,
    add_crates: bool = True,
    add_spot: bool = False,
    wet_floor: bool = False,
    snow_floor: bool = False,
) -> None:
    """Create a clean tactical floor, optional reference crates, and cinematic lighting."""
    world = bpy.data.worlds.new("WFX_Stage_World")
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        if snow_floor:
            bg.inputs["Color"].default_value = (0.18, 0.24, 0.34, 1.0)
            bg.inputs["Strength"].default_value = 0.85
        elif daylight:
            bg.inputs["Color"].default_value = (0.14, 0.19, 0.27, 1.0)
            bg.inputs["Strength"].default_value = 0.95
        else:
            bg.inputs["Color"].default_value = (0.015, 0.022, 0.036, 1.0)
            bg.inputs["Strength"].default_value = 0.55
    scene.world = world

    f_mesh = bpy.data.meshes.new("WFX_Floor_Mesh")
    s = 28.0
    f_mesh.from_pydata([(-s, -s, 0.0), (s, -s, 0.0), (s, s, 0.0), (-s, s, 0.0)], [], [(0, 1, 2, 3)])
    f_mat = bpy.data.materials.new("WFX_Floor_Mat")
    if bpy.app.version < (5, 0, 0):
        f_mat.use_nodes = True
    bsdf = f_mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        if snow_floor:
            bsdf.inputs["Base Color"].default_value = (0.68, 0.74, 0.82, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.65
        elif wet_floor:
            bsdf.inputs["Base Color"].default_value = (0.032, 0.036, 0.042, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.12
            if "Coat Weight" in bsdf.inputs:
                bsdf.inputs["Coat Weight"].default_value = 0.6
        else:
            bsdf.inputs["Base Color"].default_value = (0.14, 0.14, 0.15, 1.0) if daylight else (0.045, 0.048, 0.055, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.55 if not daylight else 0.78
    f_mesh.materials.append(f_mat)
    floor = bpy.data.objects.new("WFX_Floor", f_mesh)
    scene.collection.objects.link(floor)

    if add_crates:
        c_mat = bpy.data.materials.new("WFX_Crate_Mat")
        if bpy.app.version < (5, 0, 0):
            c_mat.use_nodes = True
        cbsdf = c_mat.node_tree.nodes.get("Principled BSDF")
        if cbsdf is not None:
            cbsdf.inputs["Base Color"].default_value = (0.28, 0.24, 0.19, 1.0)
            cbsdf.inputs["Roughness"].default_value = 0.72
        for idx, (cx, cy, hx, hy, hz) in enumerate(((-3.4, 1.8, 0.65, 0.65, 1.3), (3.5, 1.2, 0.75, 0.75, 1.5))):
            cm = bpy.data.meshes.new(f"WFX_Crate_{idx}_Mesh")
            cm.from_pydata(
                [
                    (-hx, -hy, 0.0),
                    (hx, -hy, 0.0),
                    (hx, hy, 0.0),
                    (-hx, hy, 0.0),
                    (-hx, -hy, hz),
                    (hx, -hy, hz),
                    (hx, hy, hz),
                    (-hx, hy, hz),
                ],
                [],
                [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
            )
            cm.materials.append(c_mat)
            co = bpy.data.objects.new(f"WFX_Crate_{idx}", cm)
            co.location = Vector((cx, cy, 0.0))
            scene.collection.objects.link(co)

    if daylight or snow_floor:
        sun_d = bpy.data.lights.new("WFX_Sun", type="SUN")
        sun_d.energy = 3.2 if snow_floor else 3.8
        sun_d.color = (0.90, 0.95, 1.0) if snow_floor else (1.0, 0.96, 0.88)
        sun_d.angle = math.radians(3.5)
        sun = bpy.data.objects.new("WFX_Sun", sun_d)
        sun.rotation_euler = (math.radians(48.0), math.radians(18.0), math.radians(-35.0))
        scene.collection.objects.link(sun)
    else:
        rim_d = bpy.data.lights.new("WFX_Rim", type="AREA")
        rim_d.energy = 320.0
        rim_d.color = (0.58, 0.78, 1.0)
        rim_d.size = 3.5
        rim = bpy.data.objects.new("WFX_Rim", rim_d)
        rim.location = Vector((-4.5, 4.5, 5.2))
        rim.rotation_euler = (Vector((0.0, 0.0, 1.2)) - rim.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(rim)

    if add_spot:
        sp_d = bpy.data.lights.new("WFX_Spot", type="SPOT")
        sp_d.energy = 5500.0
        sp_d.color = (1.0, 0.90, 0.74)
        sp_d.spot_size = math.radians(48.0)
        sp_d.spot_blend = 0.35
        sp_d.shadow_soft_size = 0.25
        sp = bpy.data.objects.new("WFX_Spot", sp_d)
        sp.location = Vector((4.8, 3.2, 6.2))
        sp.rotation_euler = (Vector((0.0, 0.0, 0.9)) - sp.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(sp)


def _add_key_light(
    scene: bpy.types.Scene,
    name: str,
    location: tuple[float, float, float],
    target: tuple[float, float, float],
    *,
    energy: float = 280.0,
    color: tuple[float, float, float] = (0.86, 0.93, 1.0),
    size: float = 1.6,
) -> bpy.types.Object:
    ld = bpy.data.lights.new(name, type="AREA")
    ld.energy = energy
    ld.color = color
    ld.size = size
    lo = bpy.data.objects.new(name, ld)
    scene.collection.objects.link(lo)
    lo.location = Vector(location)
    lo.rotation_euler = (Vector(target) - lo.location).to_track_quat("-Z", "Y").to_euler()
    return lo


def _import_agent_and_weapon(
    ctx: bpy.types.Context,
    agent_key: str,
    weapon_key: str | None = None,
    *,
    clip_key: str | None = None,
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> tuple[bpy.types.Object, bpy.types.Object | None]:
    wm = ctx.window_manager
    wm.cs2rig_auto_rig = False
    wm.cs2rig_agent = agent_key
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    agent = importer.find_agent_armature(ctx)
    assert agent is not None, f"Failed to find imported agent {agent_key}"
    agent.location = Vector(location)
    weapon_root = None
    if weapon_key:
        wm.cs2rig_weapon = weapon_key
        assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
        weapon_root = importer.weapon_root(agent)
    if clip_key:
        try:
            wm.cs2rig_clip = clip_key
            bpy.ops.cs2rig.load_clip()
            ctx.scene.frame_set(2)
        except Exception:
            pass
    ctx.view_layer.update()
    return agent, weapon_root


def _bounds_center(root: bpy.types.Object) -> Vector:
    pts = []
    for obj in (root, *root.children_recursive):
        if obj.type == "MESH" and not obj.hide_viewport:
            mw = obj.matrix_world
            for c in obj.bound_box:
                pts.append(mw @ Vector(c))
    if not pts:
        return root.matrix_world.translation.copy()
    acc = Vector((0.0, 0.0, 0.0))
    for p in pts:
        acc += p
    return acc / len(pts)


def _world_min_z(obj: bpy.types.Object) -> float:
    mw = obj.matrix_world
    return min((mw @ Vector(c)).z for c in obj.bound_box)


def _assert_zero_world_fx_orphans() -> None:
    props = (world_fx.WORLD_FX_OWNER_PROP, world_fx.WEATHER_OWNER_PROP, vfx_pool.VFX_POOL_PROP)
    for label, coll in (
        ("objects", bpy.data.objects),
        ("collections", bpy.data.collections),
        ("meshes", bpy.data.meshes),
        ("lights", bpy.data.lights),
        ("materials", bpy.data.materials),
        ("images", bpy.data.images),
        ("node_groups", bpy.data.node_groups),
        ("actions", bpy.data.actions),
    ):
        leftover = [item.name for item in coll if any(item.get(p) for p in props)]
        assert not leftover, f"Orphan World FX {label} left behind: {leftover}"


def _sample_gn_instance_positions(ctx: bpy.types.Context, emitter_name: str, limit: int = 24) -> list[tuple[float, float, float]]:
    deps = ctx.evaluated_depsgraph_get()
    positions: list[tuple[float, float, float]] = []
    for inst in deps.object_instances:
        if inst.is_instance and inst.parent is not None and inst.parent.name == emitter_name:
            t = inst.matrix_world.translation
            positions.append((round(t.x, 4), round(t.y, 4), round(t.z, 4)))
            if len(positions) >= limit:
                break
    return positions


def _render_to(scene: bpy.types.Scene, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    assert path.is_file() and path.stat().st_size > 1024, f"Render failed or empty: {path}"
    print(f"RENDERED {path.name} ({path.stat().st_size // 1024} KB)")


def _render_pixels(scene: bpy.types.Scene, tmp_path: Path) -> list[float]:
    scene.render.filepath = str(tmp_path)
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(str(tmp_path), check_existing=False)
    try:
        return list(img.pixels)
    finally:
        bpy.data.images.remove(img)


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    render_dir = Path(args[0]) if args else None

    bpy.ops.wm.read_factory_settings(use_empty=True)
    cs2_rigs.register()
    assert bpy.ops.cs2rig.refresh() == {"FINISHED"}
    sess = session.get()

    # ------------------------------------------------------------------
    # 1. POSE mode preservation + Coexistence + Shift+D + Save/Reopen + 0-orphan teardown
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    arm_data = bpy.data.armatures.new("TestRigArm")
    arm_obj = bpy.data.objects.new("TestRigObj", arm_data)
    ctx.scene.collection.objects.link(arm_obj)
    ctx.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="POSE")
    assert ctx.mode == "POSE"

    st_smoke = wf_core.default_utility_state("smoke_grenade", team_tint="ct")
    st_molo = wf_core.default_utility_state("molotov", mode=wf_core.MODE_ANIMATED, start_frame=5)
    st_he = wf_core.default_utility_state("he_explosion", mode=wf_core.MODE_ANIMATED, start_frame=10)

    r_smoke = world_fx.spawn_utility_fx(ctx, sess, st_smoke, location=(-4.0, 0.0, 0.0))
    r_molo = world_fx.spawn_utility_fx(ctx, sess, st_molo, location=(0.0, 0.0, 0.0))
    r_he = world_fx.spawn_utility_fx(ctx, sess, st_he, location=(4.0, 0.0, 0.0))
    w_root = world_fx.apply_weather(ctx, wf_core.default_weather_state("rain"))

    assert ctx.mode == "POSE", f"World FX kicked user out of POSE mode into {ctx.mode}!"
    assert len(world_fx.list_utility_fx_roots(ctx.scene)) == 3
    assert world_fx.has_weather(ctx.scene)
    assert w_root is not None
    print("POSE MODE & COEXISTENCE OK: 3 utility FX + weather active while staying in POSE mode")

    # Verify grounded animated Molotov: ZERO scale/location wiggle across frames, shader time animates, lights at Z=0.35m!
    molo_flames = next(o for o in r_molo.children if o.get(world_fx.WORLD_FX_PART_PROP) == "fire_flames")
    molo_lights = [o for o in r_molo.children if o.get(world_fx.WORLD_FX_PART_PROP) == "fire_light"]
    assert molo_lights and all(abs(l.location.z - 0.35) < 1e-4 for l in molo_lights), "Fire lights not grounded at Z=0.35 m!"
    assert molo_flames.animation_data is None, "Molotov flames must NOT have object-level wiggle animation!"
    ctx.scene.frame_set(5)
    ctx.view_layer.update()
    f5_min_z = _world_min_z(molo_flames)
    f5_time = float(molo_flames.data.materials[0].node_tree.nodes[world_fx._FIRE_TIME_NODE_NAME].outputs[0].default_value)
    ctx.scene.frame_set(25)
    ctx.view_layer.update()
    f25_min_z = _world_min_z(molo_flames)
    f25_time = float(molo_flames.data.materials[0].node_tree.nodes[world_fx._FIRE_TIME_NODE_NAME].outputs[0].default_value)
    assert 0.0 <= f5_min_z <= 0.02 and 0.0 <= f25_min_z <= 0.02, f"Molotov flames floated: f5={f5_min_z}, f25={f25_min_z}"
    assert abs(f5_min_z - f25_min_z) < 1e-5, "Molotov flame base moved across frames!"
    assert f25_time > f5_time + 0.4, f"Molotov fire shader time did not advance: {f5_time} -> {f25_time}"
    assert tuple(molo_flames.scale) == (1.0, 1.0, 1.0) and tuple(molo_flames.location) == (0.0, 0.0, 0.0)
    print(f"GROUNDED MOLOTOV OK: min_z={f5_min_z:.4f}m (static), shader_time {f5_time:.2f}s -> {f25_time:.2f}s")

    # Verify CONSTANT hide keyframes on animated HE blast.
    he_fb = next(o for o in r_he.children if o.get(world_fx.WORLD_FX_PART_PROP) == "he_fireball")
    he_fcs = list(world_fx._iter_action_fcurves(he_fb.animation_data.action))
    hide_fcs = [fc for fc in he_fcs if fc.data_path in ("hide_viewport", "hide_render")]
    assert hide_fcs, "Animated HE fireball missing hide keyframes"
    for fc in hide_fcs:
        assert all(kp.interpolation == "CONSTANT" for kp in fc.keyframe_points), "hide FCurve not CONSTANT"

    # Shift+D duplication isolation test on r_smoke.
    orig_owner = str(r_smoke.get(world_fx.WORLD_FX_OWNER_PROP))
    orig_children = {o.name for o in bpy.data.objects if o.get(world_fx.WORLD_FX_OWNER_PROP) == orig_owner}
    dup_smoke = r_smoke.copy()
    ctx.scene.collection.objects.link(dup_smoke)
    assert world_fx.remove_utility_fx(dup_smoke)
    still_there = {o.name for o in bpy.data.objects if o.get(world_fx.WORLD_FX_OWNER_PROP) == orig_owner}
    assert still_there == orig_children, "Shift+D duplicate removal clobbered original utility FX!"
    print("SHIFT+D ISOLATION OK")

    # .blend save/reopen state round-trip.
    with tempfile.TemporaryDirectory() as tmp:
        blend_path = Path(tmp) / "world_fx_roundtrip.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
        bpy.ops.wm.open_mainfile(filepath=str(blend_path))
        ctx = bpy.context
        roots = world_fx.list_utility_fx_roots(ctx.scene)
        assert len(roots) == 3, len(roots)
        restored_types = {world_fx.utility_fx_state(r).fx_type for r in roots}
        assert restored_types == {"smoke_grenade", "molotov", "he_explosion"}, restored_types
        w_st = world_fx.weather_state(ctx.scene)
        assert w_st is not None and w_st.weather_type == "rain"
        print("SAVE/REOPEN ROUNDTRIP OK")

        removed = world_fx.remove_all_world_fx(ctx.scene)
        assert removed == 4, removed
        _assert_zero_world_fx_orphans()
        print("0-ORPHAN TEARDOWN OK (including 0 leaked node_groups)")

    # ------------------------------------------------------------------
    # 2. Surface Weather Shader (`weather_coat.py`): Numerical Identity at (0,0) + Idempotency + Weather Sync
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=True, add_crates=False)
    agent, usp = _import_agent_and_weapon(ctx, "ctm_sas/ctm_sas_variantg", "usp_silencer")
    _place_camera(ctx.scene, (0.0, -2.6, 1.35), (0.0, 0.0, 1.15), lens=45.0)
    ctx.scene.cycles.use_animated_seed = False
    ctx.scene.cycles.seed = 0
    _setup_cycles(ctx.scene, samples=4, res_x=128, res_y=128)
    ctx.scene.cycles.use_denoising = False

    with tempfile.TemporaryDirectory() as tmp:
        px_before = _render_pixels(ctx.scene, Path(tmp) / "id_before.png")
        n1 = weather_coat.apply_surface_weather(ctx.scene, rain=0.0, snow=0.0, inject=True)
        assert n1 >= 4, f"Expected >= 4 character/weapon materials wired, got {n1}"
        # Repeat injection must create ZERO duplicate group nodes!
        n2 = weather_coat.apply_surface_weather(ctx.scene, rain=0.0, snow=0.0, inject=True)
        assert n2 == n1
        for mat in bpy.data.materials:
            if mat.node_tree is None:
                continue
            grp_count = sum(
                1
                for node in mat.node_tree.nodes
                if node.type == "GROUP"
                and node.node_tree is not None
                and node.node_tree.name == weather_coat.SURFACE_WEATHER_GROUP_NAME
            )
            assert grp_count <= 1, f"Duplicate surface weather node on {mat.name}: {grp_count}"
            if "lens" in mat.name.lower() or mat.surface_render_method == "BLENDED":
                assert grp_count == 0, f"Skipped material got injected: {mat.name}"

        px_after_zero = _render_pixels(ctx.scene, Path(tmp) / "id_zero.png")
        max_diff = max(abs(a - b) for a, b in zip(px_before, px_after_zero))
        mean_diff = sum(abs(a - b) for a, b in zip(px_before, px_after_zero)) / max(1, len(px_before))
        assert max_diff < 0.015 and mean_diff < 0.001, f"Identity check failed at (0,0): max={max_diff}, mean={mean_diff}"
        print(f"SURFACE WEATHER IDENTITY (0,0) OK: wired={n1} mats, max_diff={max_diff:.6f}, mean_diff={mean_diff:.6f}")

    # Auto-sync from weather system (rain -> char_rain, snow -> char_snow, remove -> (0,0)).
    world_fx.apply_weather(ctx, wf_core.default_weather_state("rain"))
    cr, cs = weather_coat.get_surface_weather(ctx.scene)
    assert cr > 0.5 and cs == 0.0, (cr, cs)
    world_fx.apply_weather(ctx, wf_core.default_weather_state("snow"))
    cr, cs = weather_coat.get_surface_weather(ctx.scene)
    assert cr == 0.0 and cs > 0.5, (cr, cs)
    world_fx.remove_weather(ctx.scene)
    assert weather_coat.get_surface_weather(ctx.scene) == (0.0, 0.0)
    _assert_zero_world_fx_orphans()
    print("SURFACE WEATHER AUTO-SYNC OK (rain -> snow -> remove clears to 0,0)")

    # ------------------------------------------------------------------
    # 3. Reactive Smoke Grenade Cutout Verification (Live Drivers + Fast Toggle)
    # ------------------------------------------------------------------
    st_rsm = wf_core.default_utility_state("smoke_grenade", reactive_agents=True)
    r_rsm = world_fx.spawn_utility_fx(ctx, sess, st_rsm, location=(0.0, 0.0, 0.0))
    vol_obj = next(c for c in r_rsm.children if c.get(world_fx.WORLD_FX_PART_PROP) == "smoke_volume")
    vol_tree = vol_obj.data.materials[0].node_tree
    rad0 = float(vol_tree.nodes[f"{world_fx._AGENT_RAD_PREFIX}0"].outputs[0].default_value)
    assert rad0 > 0.6, f"Reactive smoke did not detect agent inside smoke! rad0={rad0}"
    assert vol_tree.animation_data is not None and len(vol_tree.animation_data.drivers) >= 3, "Missing live agent position drivers!"
    kids_ptr = [c.as_pointer() for c in r_rsm.children]
    world_fx.update_utility_fx(ctx, sess, r_rsm, wf_core.UtilityFxState(**{**st_rsm.__dict__, "reactive_agents": False}))
    assert [c.as_pointer() for c in r_rsm.children] == kids_ptr, "Toggling reactive_agents rebuilt smoke!"
    assert float(vol_tree.nodes[f"{world_fx._AGENT_RAD_PREFIX}0"].outputs[0].default_value) == 0.0
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()
    print(f"REACTIVE SMOKE CUTOUT OK: detected agent rad={rad0:.2f}m + live drivers + 0-rebuild toggle")

    # ------------------------------------------------------------------
    # 4. Weather Continuous Motion (frames 1 -> 15 -> 30) + Freeze + All Presets + Live Sliders
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    for wkey in wf_core.WEATHER_ORDER:
        wst = wf_core.default_weather_state(wkey)
        wr = world_fx.apply_weather(ctx, wst)
        assert wr is not None and world_fx.weather_state(ctx.scene).weather_type == wkey
        if wf_core.WEATHER_SPECS[wkey].kind != "fog":
            emitter = next(o for o in wr.children if o.get(world_fx.WEATHER_PART_PROP, "").startswith("weather_"))
            ctx.scene.frame_set(1)
            p1 = _sample_gn_instance_positions(ctx, emitter.name)
            ctx.scene.frame_set(15)
            p15 = _sample_gn_instance_positions(ctx, emitter.name)
            ctx.scene.frame_set(30)
            p30 = _sample_gn_instance_positions(ctx, emitter.name)
            assert p1 and p15 and p30, f"{wkey} produced no evaluated instances!"
            assert p1 != p15 and p15 != p30, f"{wkey} particles did not animate across frames 1->15->30!"
    print(f"ALL {len(wf_core.WEATHER_ORDER)} WEATHER PRESETS ANIMATED MOTION OK")

    wst_frozen = wf_core.default_weather_state("snow", freeze_mode=True)
    wr_f = world_fx.apply_weather(ctx, wst_frozen)
    em_f = next(o for o in wr_f.children if o.get(world_fx.WEATHER_PART_PROP, "").startswith("weather_"))
    ctx.scene.frame_set(1)
    pf1 = _sample_gn_instance_positions(ctx, em_f.name)
    ctx.scene.frame_set(20)
    pf20 = _sample_gn_instance_positions(ctx, em_f.name)
    assert pf1 == pf20 and len(pf1) > 0, "Frozen weather should remain static across frames!"
    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    for wkey in ("rain", "snow", "fog_volume"):
        wst0 = wf_core.default_weather_state(wkey)
        wr0 = world_fx.apply_weather(ctx, wst0)
        if wkey == "fog_volume":
            fog0 = next(o for o in wr0.children if o.get(world_fx.WEATHER_PART_PROP) == "fog_volume")
            fog_ptr = fog0.as_pointer()
            wst1 = wf_core.WeatherState(
                **{**wst0.__dict__, "intensity": 1.8, "bounds_radius": 22.0, "bounds_height": 14.0, "anisotropy": 0.7}
            )
            t0 = time.perf_counter()
            wr1 = world_fx.apply_weather(ctx, wst1)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            assert wr1 is wr0 and fog0.as_pointer() == fog_ptr and dt_ms < 2.0
            print(f"WEATHER LIVE SLIDER OK ({wkey}): {dt_ms:.3f}ms (0 rebuild)")
        else:
            em0 = next(o for o in wr0.children if o.get(world_fx.WEATHER_PART_PROP, "").startswith("weather_"))
            em_ptr = em0.as_pointer()
            ng_ptr = em0.modifiers["CS2WeatherGN"].node_group.as_pointer()
            wst1 = wf_core.WeatherState(
                **{
                    **wst0.__dict__,
                    "intensity": 1.6,
                    "wind_speed": 6.0,
                    "wind_angle": 110.0,
                    "particle_size": 1.5,
                    "bounds_radius": 18.0,
                    "freeze_mode": True,
                    "phase": 0.65,
                }
            )
            t0 = time.perf_counter()
            wr1 = world_fx.apply_weather(ctx, wst1)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            assert wr1 is wr0 and em0.as_pointer() == em_ptr
            assert em0.modifiers["CS2WeatherGN"].node_group.as_pointer() == ng_ptr
            assert dt_ms < 2.5, f"{wkey} live slider too slow: {dt_ms:.2f}ms"
            print(f"WEATHER LIVE SLIDER OK ({wkey}): {dt_ms:.3f}ms (0 rebuild)")
    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    # Utility FX live slider fast path + pooled image sharing.
    st_sm0 = wf_core.default_utility_state("smoke_grenade", team_tint="neutral")
    r_sm = world_fx.spawn_utility_fx(ctx, sess, st_sm0, location=(0.0, 0.0, 0.0))
    sm_kids_before = [c.as_pointer() for c in r_sm.children]
    t0 = time.perf_counter()
    st_sm1 = wf_core.UtilityFxState(**{**st_sm0.__dict__, "scale": 1.35, "density": 1.5, "team_tint": "ct"})
    world_fx.update_utility_fx(ctx, sess, r_sm, st_sm1)
    dt_sm_ms = (time.perf_counter() - t0) * 1000.0
    assert [c.as_pointer() for c in r_sm.children] == sm_kids_before

    st_mo0 = wf_core.default_utility_state("molotov", mode=wf_core.MODE_ANIMATED, start_frame=1)
    r_mo1 = world_fx.spawn_utility_fx(ctx, sess, st_mo0, location=(5.0, 0.0, 0.0))
    imgs_after_mo1 = sum(1 for i in bpy.data.images if i.get(vfx_pool.VFX_POOL_PROP))
    r_mo2 = world_fx.spawn_utility_fx(ctx, sess, st_mo0, location=(-5.0, 0.0, 0.0))
    imgs_after_mo2 = sum(1 for i in bpy.data.images if i.get(vfx_pool.VFX_POOL_PROP))
    assert imgs_after_mo2 == imgs_after_mo1
    mo_kids_before = [c.as_pointer() for c in r_mo1.children]
    t0 = time.perf_counter()
    world_fx.update_utility_fx(ctx, sess, r_mo1, wf_core.UtilityFxState(**{**st_mo0.__dict__, "intensity": 1.85, "scale": 1.25}))
    dt_mo_ms = (time.perf_counter() - t0) * 1000.0
    assert [c.as_pointer() for c in r_mo1.children] == mo_kids_before
    print(f"UTILITY LIVE SLIDER OK: smoke={dt_sm_ms:.3f}ms, molotov_anim={dt_mo_ms:.3f}ms, shared_imgs={imgs_after_mo1}")

    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    if render_dir is None:
        print("WORLD FX CHECK PASSED (no render_dir passed)")
        return

    render_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 5A. CS2 de_train Rain + USP-S Beaded Droplets & Wet Sheen (Cycles OPTIX)
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True, add_spot=True, wet_floor=True)
    agent, usp = _import_agent_and_weapon(
        ctx,
        "ctm_sas/ctm_sas_variantg",
        "usp_silencer",
        clip_key="world/pistol/pistol_usp_silencer/idle_usp_silencer",
    )
    st_rain_hero = wf_core.WeatherState(
        **{
            **wf_core.default_weather_state("rain").__dict__,
            "bounds_radius": 7.5,
            "bounds_height": 6.5,
            "density": 1.45,
            "intensity": 1.25,
            "wind_speed": 2.8,
            "wind_angle": 20.0,
        }
    )
    world_fx.apply_weather(ctx, st_rain_hero, location=(0.0, 0.0, 0.0))
    weather_coat.apply_surface_weather(ctx.scene, rain=0.95, snow=0.0, inject=True)
    ctx.scene.frame_set(12)

    # Dedicated close-up specular key + cool rim so beaded water droplets glisten across USP-S slide & suppressor!
    usp_ctr = _bounds_center(usp) if usp is not None else Vector((0.0, -0.35, 1.32))
    _add_key_light(ctx.scene, "USP_SpecKey", (usp_ctr.x - 1.1, usp_ctr.y - 0.85, usp_ctr.z + 0.95), tuple(usp_ctr), energy=140.0, color=(0.86, 0.93, 1.0), size=0.55)
    _add_key_light(ctx.scene, "USP_WarmRim", (usp_ctr.x + 1.2, usp_ctr.y + 0.65, usp_ctr.z + 0.55), tuple(usp_ctr), energy=110.0, color=(1.0, 0.80, 0.56), size=0.45)

    # Close-up USP-S + gloves beaded droplets shot.
    _place_camera(
        ctx.scene,
        (usp_ctr.x - 0.52, usp_ctr.y - 0.44, usp_ctr.z + 0.16),
        (usp_ctr.x + 0.02, usp_ctr.y - 0.02, usp_ctr.z - 0.02),
        lens=68.0,
    )
    _setup_cycles(ctx.scene, samples=48)
    _render_to(ctx.scene, render_dir / "train_rain_usps_cycles.png")

    # Medium-wide de_train cinematic agent in rain + ground splashes shot.
    _place_camera(ctx.scene, (-1.65, -3.55, 1.32), (0.0, 0.0, 1.02), lens=38.0)
    _setup_cycles(ctx.scene, samples=40)
    _render_to(ctx.scene, render_dir / "train_rain_agent_cycles.png")

    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    # ------------------------------------------------------------------
    # 5B. Snow Dusting on D Squadron Agent + AK-47 (Cycles OPTIX + Blender 5.3 EEVEE)
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=True, add_crates=True, snow_floor=True)
    agent_sn, _ak = _import_agent_and_weapon(
        ctx,
        "ctm_sas/ctm_sas_variantg",
        "ak47",
        clip_key="world/rifle/rifle_ak/idle_ak",
    )
    st_snow_hero = wf_core.WeatherState(
        **{
            **wf_core.default_weather_state("snow").__dict__,
            "bounds_radius": 8.0,
            "bounds_height": 7.0,
            "density": 1.35,
            "intensity": 1.15,
        }
    )
    world_fx.apply_weather(ctx, st_snow_hero, location=(0.0, 0.0, 0.0))
    weather_coat.apply_surface_weather(ctx.scene, rain=0.0, snow=0.92, inject=True)
    ctx.scene.frame_set(12)

    _add_key_light(ctx.scene, "Snow_Fill", (-1.8, -2.5, 2.6), (0.0, 0.0, 1.25), energy=220.0, color=(0.82, 0.90, 1.0), size=2.2)
    _place_camera(ctx.scene, (-1.15, -2.15, 1.72), (0.0, -0.08, 1.28), lens=46.0)
    _setup_cycles(ctx.scene, samples=44)
    _render_to(ctx.scene, render_dir / "snow_dusting_agent_cycles.png")
    _setup_eevee(ctx.scene)
    _render_to(ctx.scene, render_dir / "snow_dusting_agent_eevee.png")

    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    # ------------------------------------------------------------------
    # 5C. Grounded Animated Molotov beside Agent: Frame 1 vs Frame 20 (Cycles OPTIX)
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True)
    _import_agent_and_weapon(
        ctx,
        "ctm_sas/ctm_sas_variantg",
        "ak47",
        clip_key="world/rifle/rifle_ak/idle_ak",
        location=(-1.45, 0.35, 0.0),
    )
    st_molo_anim = wf_core.default_utility_state("molotov", mode=wf_core.MODE_ANIMATED, start_frame=1)
    world_fx.spawn_utility_fx(ctx, sess, st_molo_anim, location=(0.55, 0.0, 0.0))
    _place_camera(ctx.scene, (-0.35, -6.2, 1.75), (-0.15, 0.1, 0.85), lens=36.0)
    _setup_cycles(ctx.scene, samples=36)
    ctx.scene.frame_set(1)
    _render_to(ctx.scene, render_dir / "molotov_grounded_f1.png")
    ctx.scene.frame_set(20)
    _render_to(ctx.scene, render_dir / "molotov_grounded_f20.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # ------------------------------------------------------------------
    # 5D. Agent-Reactive Billowing Smoke Grenade (Cycles OPTIX + Blender 5.3 EEVEE)
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=True, add_crates=True)
    _import_agent_and_weapon(
        ctx,
        "ctm_sas/ctm_sas_variantg",
        "ak47",
        clip_key="world/rifle/rifle_ak/idle_ak",
        location=(0.0, -0.85, 0.0),
    )
    st_sm_react = wf_core.default_utility_state(
        "smoke_grenade",
        smoke_style=wf_core.SMOKE_STYLE_VOLUMETRIC,
        team_tint="ct",
        reactive_agents=True,
    )
    world_fx.spawn_utility_fx(ctx, sess, st_sm_react, location=(0.0, 0.0, 0.0))
    _place_camera(ctx.scene, (0.35, -6.4, 1.68), (0.0, -0.35, 1.18), lens=38.0)
    _setup_cycles(ctx.scene, samples=40)
    _render_to(ctx.scene, render_dir / "smoke_reactive_agent_cycles.png")
    _setup_eevee(ctx.scene)
    _render_to(ctx.scene, render_dir / "smoke_reactive_agent_eevee.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # ------------------------------------------------------------------
    # 5E. Volumetric Fog Unchanged Verification (Cycles OPTIX)
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True, add_spot=True)
    _place_camera(ctx.scene, (0.0, -8.5, 2.4), (0.0, 0.0, 1.6), lens=35.0)
    st_fog = wf_core.WeatherState(
        **{**wf_core.default_weather_state("fog_volume").__dict__, "bounds_radius": 12.0, "bounds_height": 8.0, "density": 1.35, "anisotropy": 0.62}
    )
    world_fx.apply_weather(ctx, st_fog, location=(0.0, 0.0, 0.0))
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "fog_volume_cycles.png")
    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    print("ALL WORLD FX v0.11.0 E2E CHECKS & PROOF RENDERS PASSED!")


if __name__ == "__main__":
    main()
