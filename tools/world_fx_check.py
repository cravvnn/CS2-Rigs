"""End-to-end Blender 5.3 World FX (Utility FX & Weather) verification & Cycles/EEVEE proof renders.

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
from cs2_rigs import session, vfx_pool, world_fx  # noqa: E402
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
    cam_data.clip_start = 0.05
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
) -> None:
    """Create a clean matte tactical floor, optional reference crates, and lighting."""
    world = bpy.data.worlds.new("WFX_Stage_World")
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        if daylight:
            bg.inputs["Color"].default_value = (0.14, 0.19, 0.27, 1.0)
            bg.inputs["Strength"].default_value = 0.95
        else:
            bg.inputs["Color"].default_value = (0.012, 0.016, 0.024, 1.0)
            bg.inputs["Strength"].default_value = 0.45
    scene.world = world

    # Matte floor via data API (mode-safe).
    f_mesh = bpy.data.meshes.new("WFX_Floor_Mesh")
    s = 28.0
    f_mesh.from_pydata([(-s, -s, 0.0), (s, -s, 0.0), (s, s, 0.0), (-s, s, 0.0)], [], [(0, 1, 2, 3)])
    f_mat = bpy.data.materials.new("WFX_Floor_Mat")
    if bpy.app.version < (5, 0, 0):
        f_mat.use_nodes = True
    bsdf = f_mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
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

    if daylight:
        sun_d = bpy.data.lights.new("WFX_Sun", type="SUN")
        sun_d.energy = 3.8
        sun_d.color = (1.0, 0.96, 0.88)
        sun_d.angle = math.radians(2.5)
        sun = bpy.data.objects.new("WFX_Sun", sun_d)
        sun.rotation_euler = (math.radians(48.0), math.radians(18.0), math.radians(-35.0))
        scene.collection.objects.link(sun)
    else:
        rim_d = bpy.data.lights.new("WFX_Rim", type="AREA")
        rim_d.energy = 260.0
        rim_d.color = (0.58, 0.76, 1.0)
        rim_d.size = 4.0
        rim = bpy.data.objects.new("WFX_Rim", rim_d)
        rim.location = Vector((-5.5, 5.5, 6.0))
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
        sp.location = Vector((5.0, 3.5, 6.5))
        sp.rotation_euler = (Vector((0.0, 0.0, 0.5)) - sp.location).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(sp)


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

    # Spawn 3 coexisting Utility FX + Weather while in POSE mode!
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

        # 0-orphan teardown of everything!
        removed = world_fx.remove_all_world_fx(ctx.scene)
        assert removed == 4, removed
        _assert_zero_world_fx_orphans()
        print("0-ORPHAN TEARDOWN OK (including 0 leaked node_groups)")

    # ------------------------------------------------------------------
    # 2. Weather Continuous Motion (frames 1 -> 15 -> 30) + Freeze + All Presets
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

    # Verify freeze_mode holds particles static across frames.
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
    print("WEATHER FREEZE MODE & TEARDOWN OK")

    # ------------------------------------------------------------------
    # 2B. Zero-Rebuild Live Sliders: Weather (rain, snow, fog_volume) & Utility FX (smoke, molotov)
    # ------------------------------------------------------------------
    ctx = _reset_scene()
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
            assert wr1 is wr0
            fog1 = next(o for o in wr1.children if o.get(world_fx.WEATHER_PART_PROP) == "fog_volume")
            assert fog1.as_pointer() == fog_ptr, "Fog live slider rebuilt object!"
            assert abs(fog1.scale.x - 22.0) < 1e-5 and abs(fog1.scale.z - 14.0) < 1e-5
            assert dt_ms < 2.0, f"Fog live slider too slow: {dt_ms:.2f}ms"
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
            assert wr1 is wr0
            em1 = next(o for o in wr1.children if o.get(world_fx.WEATHER_PART_PROP, "").startswith("weather_"))
            assert em1.as_pointer() == em_ptr, f"{wkey} live slider rebuilt emitter!"
            assert em1.modifiers["CS2WeatherGN"].node_group.as_pointer() == ng_ptr, f"{wkey} rebuilt GN node_group!"
            assert dt_ms < 2.0, f"{wkey} live slider too slow: {dt_ms:.2f}ms"
            print(f"WEATHER LIVE SLIDER OK ({wkey}): {dt_ms:.3f}ms (0 rebuild)")
    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    # Utility FX live slider fast path (smoke_grenade tint/scale/density + animated molotov intensity/scale + pooled tex sharing).
    st_sm0 = wf_core.default_utility_state("smoke_grenade", team_tint="neutral")
    r_sm = world_fx.spawn_utility_fx(ctx, sess, st_sm0, location=(0.0, 0.0, 0.0))
    sm_kids_before = [c.as_pointer() for c in r_sm.children]
    t0 = time.perf_counter()
    st_sm1 = wf_core.UtilityFxState(**{**st_sm0.__dict__, "scale": 1.35, "density": 1.5, "team_tint": "ct"})
    world_fx.update_utility_fx(ctx, sess, r_sm, st_sm1)
    dt_sm_ms = (time.perf_counter() - t0) * 1000.0
    assert [c.as_pointer() for c in r_sm.children] == sm_kids_before, "Smoke live update rebuilt children!"
    assert abs(r_sm.scale.x - 1.35) < 1e-5
    vol_obj = next(c for c in r_sm.children if c.get(world_fx.WORLD_FX_PART_PROP) == "smoke_volume")
    tint_val = vol_obj.data.materials[0].node_tree.nodes[world_fx._TINT_NODE_NAME].outputs[0].default_value
    ct_rgb = wf_core.smoke_tint_rgb("ct")
    assert abs(tint_val[0] - ct_rgb[0]) < 1e-4 and abs(tint_val[2] - ct_rgb[2]) < 1e-4

    st_mo0 = wf_core.default_utility_state("molotov", mode=wf_core.MODE_ANIMATED, start_frame=1)
    r_mo1 = world_fx.spawn_utility_fx(ctx, sess, st_mo0, location=(5.0, 0.0, 0.0))
    imgs_after_mo1 = sum(1 for i in bpy.data.images if i.get(vfx_pool.VFX_POOL_PROP))
    r_mo2 = world_fx.spawn_utility_fx(ctx, sess, st_mo0, location=(-5.0, 0.0, 0.0))
    imgs_after_mo2 = sum(1 for i in bpy.data.images if i.get(vfx_pool.VFX_POOL_PROP))
    assert imgs_after_mo2 == imgs_after_mo1, f"Molotov pooled images doubled: {imgs_after_mo1} -> {imgs_after_mo2}"

    mo_kids_before = [c.as_pointer() for c in r_mo1.children]
    flame_obj = next(c for c in r_mo1.children if c.get(world_fx.WORLD_FX_PART_PROP) == "fire_flames")
    assert flame_obj.animation_data is not None and flame_obj.animation_data.action is not None
    t0 = time.perf_counter()
    st_mo1 = wf_core.UtilityFxState(**{**st_mo0.__dict__, "intensity": 1.85, "scale": 1.25})
    world_fx.update_utility_fx(ctx, sess, r_mo1, st_mo1)
    dt_mo_ms = (time.perf_counter() - t0) * 1000.0
    assert [c.as_pointer() for c in r_mo1.children] == mo_kids_before, "Animated Molotov live update rebuilt children!"
    assert flame_obj.animation_data is not None and flame_obj.animation_data.action is not None
    assert abs(r_mo1.scale.x - 1.25) < 1e-5
    print(f"UTILITY LIVE SLIDER OK: smoke={dt_sm_ms:.3f}ms, molotov_anim={dt_mo_ms:.3f}ms, shared_imgs={imgs_after_mo1}")

    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # ------------------------------------------------------------------
    # 3. Utility FX & Weather Proof Renders (Cycles OPTIX + Blender 5.3 EEVEE)
    # ------------------------------------------------------------------
    if render_dir is None:
        print("WORLD FX CHECK PASSED (no render_dir passed)")
        return

    render_dir.mkdir(parents=True, exist_ok=True)

    # 3A. Smoke Grenade — Volumetric (Cycles + EEVEE)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=True, add_crates=True)
    _place_camera(ctx.scene, (0.0, -9.2, 2.3), (0.0, 0.0, 1.35), lens=36.0)
    st_sv = wf_core.default_utility_state("smoke_grenade", smoke_style=wf_core.SMOKE_STYLE_VOLUMETRIC, team_tint="neutral")
    world_fx.spawn_utility_fx(ctx, sess, st_sv, location=(0.0, 0.0, 0.0))
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "smoke_vol_cycles.png")
    _setup_eevee(ctx.scene)
    _render_to(ctx.scene, render_dir / "smoke_vol_eevee.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3B. Smoke Grenade — Sprite Cloud (Cycles)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=True, add_crates=True)
    _place_camera(ctx.scene, (0.0, -9.2, 2.3), (0.0, 0.0, 1.35), lens=36.0)
    st_ss = wf_core.default_utility_state("smoke_grenade", smoke_style=wf_core.SMOKE_STYLE_SPRITE, team_tint="ct")
    world_fx.spawn_utility_fx(ctx, sess, st_ss, location=(0.0, 0.0, 0.0))
    assert ctx.scene.cycles.transparent_max_bounces >= 32
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "smoke_sprite_cycles.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3C. Molotov Fire (Cycles + EEVEE)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True)
    _place_camera(ctx.scene, (0.0, -7.2, 2.3), (0.0, 0.0, 0.85), lens=36.0)
    world_fx.spawn_utility_fx(ctx, sess, wf_core.default_utility_state("molotov"), location=(0.0, 0.0, 0.0))
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "molotov_cycles.png")
    _setup_eevee(ctx.scene)
    _render_to(ctx.scene, render_dir / "molotov_eevee.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3D. Incendiary Fire (CT blue base + orange tips, Cycles)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True)
    _place_camera(ctx.scene, (0.0, -7.2, 2.3), (0.0, 0.0, 0.85), lens=36.0)
    world_fx.spawn_utility_fx(ctx, sess, wf_core.default_utility_state("incendiary"), location=(0.0, 0.0, 0.0))
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "incendiary_cycles.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3E. HE Grenade Blast (peak fireball + sparks + dark smoke, Cycles)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True)
    _place_camera(ctx.scene, (0.0, -8.2, 2.4), (0.0, 0.0, 1.45), lens=36.0)
    st_he_peak = wf_core.UtilityFxState(**{**wf_core.default_utility_state("he_explosion").__dict__, "phase": 0.25})
    world_fx.spawn_utility_fx(ctx, sess, st_he_peak, location=(0.0, 0.0, 0.0))
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "he_explosion_cycles.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3F. Flashbang Detonation (Cycles)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True)
    _place_camera(ctx.scene, (0.0, -6.5, 1.9), (0.0, 0.0, 1.05), lens=36.0)
    st_fb = wf_core.UtilityFxState(**{**wf_core.default_utility_state("flashbang").__dict__, "phase": 0.12})
    world_fx.spawn_utility_fx(ctx, sess, st_fb, location=(0.0, 0.0, 0.0))
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "flashbang_cycles.png")
    world_fx.remove_all_world_fx(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3G. Rain Weather (Cycles + EEVEE)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True, add_spot=True)
    _place_camera(ctx.scene, (0.0, -7.8, 2.2), (0.0, 0.0, 1.5), lens=35.0)
    st_rain = wf_core.WeatherState(**{**wf_core.default_weather_state("rain").__dict__, "bounds_radius": 9.0, "bounds_height": 8.0, "density": 1.35})
    world_fx.apply_weather(ctx, st_rain, location=(0.0, 0.0, 0.0))
    ctx.scene.frame_set(12)
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "rain_cycles.png")
    _setup_eevee(ctx.scene)
    _render_to(ctx.scene, render_dir / "rain_eevee.png")
    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3H. Snow Weather (Cycles)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True, add_spot=True)
    _place_camera(ctx.scene, (0.0, -7.8, 2.2), (0.0, 0.0, 1.5), lens=35.0)
    st_snow = wf_core.WeatherState(**{**wf_core.default_weather_state("snow").__dict__, "bounds_radius": 9.0, "bounds_height": 8.0, "density": 1.3})
    world_fx.apply_weather(ctx, st_snow, location=(0.0, 0.0, 0.0))
    ctx.scene.frame_set(12)
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "snow_cycles.png")
    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    # 3I. Atmospheric Fog Volume (Cycles)
    ctx = _reset_scene()
    _add_stage(ctx.scene, daylight=False, add_crates=True, add_spot=True)
    _place_camera(ctx.scene, (0.0, -8.5, 2.4), (0.0, 0.0, 1.6), lens=35.0)
    st_fog = wf_core.WeatherState(**{**wf_core.default_weather_state("fog_volume").__dict__, "bounds_radius": 12.0, "bounds_height": 8.0, "density": 1.35, "anisotropy": 0.62})
    world_fx.apply_weather(ctx, st_fog, location=(0.0, 0.0, 0.0))
    _setup_cycles(ctx.scene, samples=32)
    _render_to(ctx.scene, render_dir / "fog_volume_cycles.png")
    world_fx.remove_weather(ctx.scene)
    _assert_zero_world_fx_orphans()

    print("ALL WORLD FX E2E CHECKS & 12 PROOF RENDERS PASSED!")


if __name__ == "__main__":
    main()
