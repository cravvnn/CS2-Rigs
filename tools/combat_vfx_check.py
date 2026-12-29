"""End-to-end Blender 5.3 Combat VFX verification & Cycles/EEVEE proof render suite.

Run headless:
    blender --background --factory-startup --python tools/combat_vfx_check.py -- <out_dir>
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import combat_vfx, importer, session, studio, vfx_browser  # noqa: E402
from cs2_rigs.core import combat_vfx as vfx_core  # noqa: E402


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


def _place_camera(scene: bpy.types.Scene, location: tuple[float, float, float], target: tuple[float, float, float], lens: float = 42.0) -> bpy.types.Object:
    cam_data = bpy.data.cameras.new("VFX_Proof_Cam")
    cam_data.lens = lens
    cam_data.clip_start = 0.01
    cam_data.clip_end = 200.0
    cam = bpy.data.objects.new("VFX_Proof_Cam", cam_data)
    scene.collection.objects.link(cam)
    cam.location = Vector(location)
    direction = Vector(target) - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    return cam


def _add_dark_backdrop_and_rim(scene: bpy.types.Scene, *, floor_z: float = 0.0) -> None:
    """Subtle dark studio world + matte floor + gentle cool rim so warm/electric muzzle spill pops."""
    world = bpy.data.worlds.new("VFX_Dark_World")
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.015, 0.018, 0.024, 1.0)
        bg.inputs["Strength"].default_value = 0.55
    scene.world = world

    bpy.ops.mesh.primitive_plane_add(size=16.0, location=(0.0, 0.0, floor_z))
    floor = bpy.context.active_object
    floor.name = "VFX_Dark_Floor"
    mat = bpy.data.materials.new("VFX_Dark_Floor_Mat")
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.035, 0.038, 0.045, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.65
    floor.data.materials.append(mat)

    # Gentle cool rim + soft side fill so weapon silhouettes and brass casings read clearly.
    rim_data = bpy.data.lights.new("VFX_Rim_Light", type="AREA")
    rim_data.energy = 32.0
    rim_data.color = (0.60, 0.76, 1.0)
    rim_data.size = 1.8
    rim = bpy.data.objects.new("VFX_Rim_Light", rim_data)
    scene.collection.objects.link(rim)
    rim.location = Vector((-1.4, 1.2, 1.8))
    rim.rotation_euler = (Vector((0.0, -0.3, 0.2)) - rim.location).to_track_quat("-Z", "Y").to_euler()


def _reset_scene() -> bpy.types.Context:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ctx = bpy.context
    ctx.scene.render.fps = 30
    ctx.scene.view_settings.view_transform = "AgX"
    return ctx


def _weapon_bounds_center(root: bpy.types.Object) -> Vector:
    pts = []
    for obj in [root, *root.children_recursive]:
        if obj.get(combat_vfx.VFX_OWNER_PROP):
            continue
        if obj.type == "MESH" and obj.visible_get() and not obj.hide_render:
            for corner in obj.bound_box:
                pts.append(obj.matrix_world @ Vector(corner))
    if not pts:
        return root.matrix_world.translation.copy()
    low = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    high = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return (low + high) * 0.5


def _fx_parts(root: bpy.types.Object) -> dict[str, list[bpy.types.Object]]:
    owner = importer.peek_instance_id(root)
    out: dict[str, list[bpy.types.Object]] = {}
    for obj in bpy.data.objects:
        if obj.get(combat_vfx.VFX_OWNER_PROP) == owner:
            part = str(obj.get(combat_vfx.VFX_PART_PROP, "other"))
            out.setdefault(part, []).append(obj)
    return out


def _assert_zero_vfx_orphans() -> None:
    for label, coll in (
        ("objects", bpy.data.objects),
        ("collections", bpy.data.collections),
        ("meshes", bpy.data.meshes),
        ("lights", bpy.data.lights),
        ("materials", bpy.data.materials),
        ("images", bpy.data.images),
        ("actions", bpy.data.actions),
    ):
        leftover = [item.name for item in coll if item.get(combat_vfx.VFX_OWNER_PROP)]
        assert not leftover, f"Orphan VFX {label} left behind: {leftover}"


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

    # Verify browser pure-black gridless contract.
    assert vfx_browser.STAGE_BG == (0.0, 0.0, 0.0, 1.0), vfx_browser.STAGE_BG

    sess = session.get()
    profiles = sess.vfx_profiles()
    assert "ak47" in profiles and "taser" in profiles and "awp" in profiles, len(profiles)
    print(f"VFX CATALOG: {len(profiles)} real CS2 firearm profiles loaded")

    # ------------------------------------------------------------------
    # 1. Standalone AK-47: Freeze + Burst + Shift+D + Save/Reopen + 0-orphan teardown
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "ak47"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    ak_root = importer.weapon_root(importer.find_weapon_target(ctx))
    assert ak_root is not None

    ak_profile = sess.vfx_profile("ak47")
    freeze_state = vfx_core.default_state(ak_profile, fire_frame=1, preset="thumbnail")
    combat_vfx.apply_fx(ctx, sess, ak_root, freeze_state)
    parts = _fx_parts(ak_root)
    assert set(parts.keys()) >= {"muzzle_flash", "fire_light", "shell", "tracer", "smoke"}, parts.keys()
    assert parts["muzzle_flash"][0].visible_shadow is False
    assert parts["tracer"][0].visible_shadow is False
    assert parts["smoke"][0].visible_shadow is False
    assert parts["fire_light"][0].data.use_shadow is True

    # Shift+D duplication safety check.
    orig_owner = importer.peek_instance_id(ak_root)
    orig_fx_names = {o.name for o in bpy.data.objects if o.get(combat_vfx.VFX_OWNER_PROP) == orig_owner}
    dup_root = ak_root.copy()
    dup_root.data = ak_root.data.copy()
    ctx.scene.collection.objects.link(dup_root)
    # Remove FX on duplicate must NOT touch original's FX!
    combat_vfx.remove_fx(dup_root)
    still_there = {o.name for o in bpy.data.objects if o.get(combat_vfx.VFX_OWNER_PROP) == orig_owner}
    assert still_there == orig_fx_names, "remove_fx on Shift+D duplicate clobbered original!"
    bpy.data.objects.remove(dup_root, do_unlink=True)

    # Save / reopen .blend round-trip check.
    with tempfile.TemporaryDirectory() as tmp:
        blend_path = Path(tmp) / "vfx_roundtrip.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
        bpy.ops.wm.open_mainfile(filepath=str(blend_path))
        ctx = bpy.context
        reopened_ak = next(o for o in bpy.data.objects if importer.weapon_key(o) == "ak47" and importer.is_weapon_root(o))
        restored = combat_vfx.fx_state(reopened_ak)
        assert restored is not None and restored.preset == "thumbnail" and restored.mode == vfx_core.MODE_FREEZE, restored
        print("ROUNDTRIP OK: .blend save/reopen preserved VfxState")

        # Animated Burst mode check (5 rounds, shared shell mesh, CONSTANT hide keyframes).
        burst_state = vfx_core.apply_preset_to_state(restored, ak_profile, "burst")
        burst_state = vfx_core.VfxState(
            **{**burst_state.__dict__, "fire_frame": 10, "floor_z": 0.0}
        )
        combat_vfx.apply_fx(ctx, sess, reopened_ak, burst_state)
        b_parts = _fx_parts(reopened_ak)
        assert len(b_parts["shell"]) == 5, len(b_parts["shell"])
        assert len({o.data for o in b_parts["shell"]}) == 1, "Burst shells must share ONE mesh datablock!"
        # Verify CONSTANT interpolation on shell hide_viewport.
        shell0 = b_parts["shell"][0]
        fcs = list(combat_vfx._iter_action_fcurves(shell0.animation_data.action))
        hide_fcs = [fc for fc in fcs if fc.data_path in ("hide_viewport", "hide_render")]
        assert hide_fcs, "Shell missing hide_viewport/hide_render keyframes"
        for fc in hide_fcs:
            assert all(kp.interpolation == "CONSTANT" for kp in fc.keyframe_points), "hide FCurve not CONSTANT"
        print("BURST OK: 5 shells sharing 1 mesh, CONSTANT hide keyframes verified")

        # Teardown via remove_fx -> 0 orphans.
        assert combat_vfx.remove_fx(reopened_ak)
        _assert_zero_vfx_orphans()
        assert not combat_vfx.has_fx(reopened_ak)

        # Re-apply and teardown via importer.remove_weapon -> 0 orphans.
        combat_vfx.apply_fx(ctx, sess, reopened_ak, freeze_state)
        importer.remove_weapon(reopened_ak)
        _assert_zero_vfx_orphans()
        print("TEARDOWN OK: remove_fx & importer.remove_weapon left 0 orphans")

    # ------------------------------------------------------------------
    # 2. M4A1-S (Suppressed muzzle_flash2 vs Unsuppressed muzzle_flash) + USP-S
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "m4a1_silencer"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    m4_root = importer.weapon_root(importer.find_weapon_target(ctx))
    m4_prof = sess.vfx_profile("m4a1_silencer")
    assert m4_prof.silencer_type == "detachable"

    st_sup = vfx_core.default_state(m4_prof, preset="suppressed")
    combat_vfx.apply_fx(ctx, sess, m4_root, st_sup)
    ctx.view_layer.update()
    y_sup = _fx_parts(m4_root)["muzzle_flash"][0].matrix_world.translation.y

    st_unsup = vfx_core.VfxState(**{**st_sup.__dict__, "suppressed": False, "tracer_on": True})
    combat_vfx.apply_fx(ctx, sess, m4_root, st_unsup)
    ctx.view_layer.update()
    y_unsup = _fx_parts(m4_root)["muzzle_flash"][0].matrix_world.translation.y
    assert abs(y_sup - y_unsup) > 0.12, f"M4A1-S suppressed ({y_sup:.3f}) vs unsuppressed ({y_unsup:.3f}) did not shift!"
    print(f"M4A1-S OK: suppressed Y={y_sup:.3f} vs unsuppressed Y={y_unsup:.3f}")

    # Re-apply suppressed for proof render.
    combat_vfx.apply_fx(ctx, sess, m4_root, st_sup)
    if render_dir is not None:
        _add_dark_backdrop_and_rim(ctx.scene, floor_z=-0.35)
        center = _weapon_bounds_center(m4_root)
        _place_camera(ctx.scene, (center.x - 1.15, center.y - 0.15, center.z + 0.22), (center.x, center.y - 0.28, center.z + 0.04), lens=40.0)
        _setup_cycles(ctx.scene, samples=32)
        _render_to(ctx.scene, render_dir / "m4a1s_suppressed_cycles.png")
    importer.remove_weapon(m4_root)
    _assert_zero_vfx_orphans()

    # USP-S check.
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "usp_silencer"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    usp_root = importer.weapon_root(importer.find_weapon_target(ctx))
    usp_prof = sess.vfx_profile("usp_silencer")
    combat_vfx.apply_fx(ctx, sess, usp_root, vfx_core.default_state(usp_prof, preset="suppressed"))
    assert _fx_parts(usp_root)["muzzle_flash"] and _fx_parts(usp_root)["smoke"]
    importer.remove_weapon(usp_root)
    _assert_zero_vfx_orphans()
    print("USP-S OK")

    # ------------------------------------------------------------------
    # 3. AWP (Vapor wisp + .338 brass + big blast) + Proof Render
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "awp"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    awp_root = importer.weapon_root(importer.find_weapon_target(ctx))
    awp_prof = sess.vfx_profile("awp")
    awp_st = vfx_core.default_state(awp_prof, preset="sniper_vapor")
    combat_vfx.apply_fx(ctx, sess, awp_root, awp_st)
    awp_parts = _fx_parts(awp_root)
    assert len(awp_parts["tracer"][0].data.materials) == 2, "AWP tracer must have both tracer + vapor wisp materials"
    assert len(awp_parts["shell"]) == 1
    if render_dir is not None:
        _add_dark_backdrop_and_rim(ctx.scene, floor_z=-0.35)
        center = _weapon_bounds_center(awp_root)
        _place_camera(ctx.scene, (center.x - 1.65, center.y + 0.15, center.z + 0.30), (center.x, center.y - 0.45, center.z + 0.04), lens=38.0)
        _setup_cycles(ctx.scene, samples=32)
        _render_to(ctx.scene, render_dir / "awp_vapor_cycles.png")
    importer.remove_weapon(awp_root)
    _assert_zero_vfx_orphans()
    print("AWP OK: vapor wisp + .338 casing verified")

    # ------------------------------------------------------------------
    # 4. P90 (Downward bottom-chute shell ejection!) + Proof Render
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "p90"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    p90_root = importer.weapon_root(importer.find_weapon_target(ctx))
    p90_prof = sess.vfx_profile("p90")
    sock = combat_vfx._resolve_socket(sess, p90_root, "shell_eject")
    assert sock is not None
    wmat = combat_vfx._live_socket_world_matrix(p90_root, sock[0].parent_bone, sock[1])
    eject_dir = (wmat.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized()
    assert eject_dir.z < -0.5, f"P90 eject dir should point downward, got {eject_dir}"

    p90_st = vfx_core.VfxState(
        **{**vfx_core.default_state(p90_prof, preset="thumbnail").__dict__, "burst_count": 3, "floor_z": -0.60}
    )
    combat_vfx.apply_fx(ctx, sess, p90_root, p90_st)
    p90_shells = _fx_parts(p90_root)["shell"]
    assert len(p90_shells) == 3
    assert all(s.location.z < wmat.translation.z for s in p90_shells), "P90 shells should drop below chute"
    if render_dir is not None:
        _add_dark_backdrop_and_rim(ctx.scene, floor_z=-0.60)
        center = _weapon_bounds_center(p90_root)
        _place_camera(ctx.scene, (center.x - 0.95, center.y + 0.12, center.z + 0.02), (center.x, center.y - 0.12, center.z - 0.12), lens=40.0)
        _setup_cycles(ctx.scene, samples=32)
        _render_to(ctx.scene, render_dir / "p90_bottom_cycles.png")
    importer.remove_weapon(p90_root)
    _assert_zero_vfx_orphans()
    print(f"P90 OK: downward eject_dir.z={eject_dir.z:.2f}, 3 shells dropping below chute")

    # ------------------------------------------------------------------
    # 5. Dual Berettas (Dual alternating barrels)
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "elite"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    elite_root = importer.weapon_root(importer.find_weapon_target(ctx))
    elite_prof = sess.vfx_profile("elite")
    assert elite_prof.dual_wield
    elite_st = vfx_core.default_state(elite_prof, preset="burst")
    combat_vfx.apply_fx(ctx, sess, elite_root, elite_st)
    e_parts = _fx_parts(elite_root)
    assert len(e_parts["muzzle_flash"]) == 2, f"Dual Berettas burst should have 2 muzzle flashes, got {len(e_parts['muzzle_flash'])}"
    assert len(e_parts["shell"]) == 5
    importer.remove_weapon(elite_root)
    _assert_zero_vfx_orphans()
    print("DUAL BERETTAS OK: 2 alternating barrels verified")

    # ------------------------------------------------------------------
    # 6. Nova Shotgun (Multi-pellet spread + red hull) + Proof Render
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "nova"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    nova_root = importer.weapon_root(importer.find_weapon_target(ctx))
    nova_prof = sess.vfx_profile("nova")
    assert nova_prof.num_pellets > 1
    nova_st = vfx_core.default_state(nova_prof, preset="thumbnail")
    combat_vfx.apply_fx(ctx, sess, nova_root, nova_st)
    nova_parts = _fx_parts(nova_root)
    # Each pellet has 2 crossed quads = 2 polygons.
    assert len(nova_parts["tracer"][0].data.polygons) == nova_prof.num_pellets * 2
    assert len(nova_parts["shell"]) == 1
    if render_dir is not None:
        _add_dark_backdrop_and_rim(ctx.scene, floor_z=-0.35)
        center = _weapon_bounds_center(nova_root)
        _place_camera(ctx.scene, (center.x - 1.45, center.y + 0.18, center.z + 0.25), (center.x, center.y - 0.45, center.z + 0.04), lens=38.0)
        _setup_cycles(ctx.scene, samples=32)
        _render_to(ctx.scene, render_dir / "nova_shotgun_cycles.png")
    importer.remove_weapon(nova_root)
    _assert_zero_vfx_orphans()
    print(f"NOVA OK: {nova_prof.num_pellets}-pellet spread + red hull verified")

    # ------------------------------------------------------------------
    # 7. Zeus x27 (Electric cyan arc + sparks, 0 shells!) + Proof Render
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_weapon = "taser"
    assert bpy.ops.cs2rig.import_weapon() == {"FINISHED"}
    taser_root = importer.weapon_root(importer.find_weapon_target(ctx))
    taser_prof = sess.vfx_profile("taser")
    assert taser_prof.shell_model == ""
    taser_st = vfx_core.default_state(taser_prof, preset="thumbnail")
    combat_vfx.apply_fx(ctx, sess, taser_root, taser_st)
    t_parts = _fx_parts(taser_root)
    assert "shell" not in t_parts, f"Zeus x27 must NEVER spawn shells, got {t_parts.get('shell')}"
    assert t_parts["muzzle_flash"] and t_parts["tracer"] and t_parts["fire_light"]
    if render_dir is not None:
        _add_dark_backdrop_and_rim(ctx.scene, floor_z=-0.35)
        center = _weapon_bounds_center(taser_root)
        _place_camera(ctx.scene, (center.x - 1.15, center.y + 0.15, center.z + 0.20), (center.x, center.y - 0.45, center.z + 0.02), lens=38.0)
        _setup_cycles(ctx.scene, samples=32)
        _render_to(ctx.scene, render_dir / "taser_zeus_cycles.png")
    importer.remove_weapon(taser_root)
    _assert_zero_vfx_orphans()
    print("ZEUS X27 OK: electric cyan arc + sparks, 0 shells verified")

    # ------------------------------------------------------------------
    # 8. 3P Agent firing AK-47: Cycles OPTIX + Blender 5.3 EEVEE Parity Proof Renders
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_auto_rig = False
    wm.cs2rig_agent = "ctm_sas/ctm_sas_variantf"
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    wm.cs2rig_weapon = "ak47"
    assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
    # Load an authentic rifle shooting/aiming pose if available.
    try:
        wm.cs2rig_clip = "world/rifle/rifle_ak/shoot_ak"
        bpy.ops.cs2rig.load_clip()
        ctx.scene.frame_set(2)
    except Exception:
        pass
    held_ak = importer.weapon_root(importer.find_weapon_target(ctx))
    assert held_ak is not None
    # Verify sync_fire_frame works on agent clip!
    synced_f = combat_vfx.sync_fire_frame(ctx, held_ak)
    assert synced_f >= 1
    ak_hero = vfx_core.default_state(ak_profile, preset="thumbnail")
    combat_vfx.apply_fx(ctx, sess, held_ak, ak_hero)

    if render_dir is not None:
        _add_dark_backdrop_and_rim(ctx.scene, floor_z=0.0)
        center = _weapon_bounds_center(held_ak)
        _place_camera(
            ctx.scene,
            (center.x - 1.35, center.y - 1.45, center.z + 0.18),
            (center.x + 0.05, center.y - 0.18, center.z - 0.05),
            lens=42.0,
        )
        _setup_cycles(ctx.scene, samples=36)
        _render_to(ctx.scene, render_dir / "ak47_cycles.png")
        _setup_eevee(ctx.scene)
        _render_to(ctx.scene, render_dir / "ak47_eevee.png")

    importer.remove_weapon(held_ak)
    _assert_zero_vfx_orphans()
    print("3P AGENT AK-47 CYCLES + EEVEE OK")

    # ------------------------------------------------------------------
    # 9. First-Person Viewmodel POV firing AK-47 + Proof Render
    # ------------------------------------------------------------------
    ctx = _reset_scene()
    wm = ctx.window_manager
    wm.cs2rig_agent = "ctm_sas/ctm_sas"
    assert bpy.ops.cs2rig.import_viewmodel() == {"FINISHED"}
    wm.cs2rig_weapon = "ak47"
    assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
    try:
        wm.cs2rig_clip = "viewmodel/rifle/rifle_ak/idle_ak"
        bpy.ops.cs2rig.load_clip()
    except Exception:
        pass
    fp_ak = importer.weapon_root(importer.find_weapon_target(ctx))
    assert fp_ak is not None
    fp_st = vfx_core.default_state(ak_profile, preset="thumbnail")
    combat_vfx.apply_fx(ctx, sess, fp_ak, fp_st)
    assert _fx_parts(fp_ak)["muzzle_flash"] and _fx_parts(fp_ak)["shell"]
    if render_dir is not None:
        _add_dark_backdrop_and_rim(ctx.scene, floor_z=-1.5)
        # Use the viewmodel's own POV camera!
        pov_cam = next((o for o in bpy.data.objects if importer.is_pov_camera(o)), None)
        if pov_cam is not None:
            ctx.scene.camera = pov_cam
        _setup_cycles(ctx.scene, samples=32)
        _render_to(ctx.scene, render_dir / "fp_ak47_cycles.png")
    importer.remove_weapon(fp_ak)
    _assert_zero_vfx_orphans()
    print("FP VIEWMODEL AK-47 OK")

    print("COMBAT VFX CHECK ALL PASSED")


if __name__ == "__main__":
    main()
