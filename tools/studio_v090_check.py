"""End-to-end Blender 5.x verification for CS2 Rigs v0.9.0 Phase 1 (Studio, HDRI & Look Browser).

    blender --background --factory-startup --python-exit-code 1 --python tools/studio_v090_check.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cs2_rigs  # noqa: E402
from cs2_rigs import hdri, session, studio, studio_browser  # noqa: E402
from cs2_rigs.core import hdri as hdri_core  # noqa: E402
from cs2_rigs.core import studio as studio_core  # noqa: E402
from cs2_rigs.core import studiobrowse as sb  # noqa: E402


def _read_png_rgba(path: Path) -> np.ndarray:
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape(h, w, 4)
    finally:
        bpy.data.images.remove(img)


def _snapshot_datablocks() -> dict[str, set[str]]:
    return {
        "objects": {o.name for o in bpy.data.objects},
        "collections": {c.name for c in bpy.data.collections},
        "meshes": {m.name for m in bpy.data.meshes},
        "lights": {l.name for l in bpy.data.lights},
        "cameras": {c.name for c in bpy.data.cameras},
        "materials": {m.name for m in bpy.data.materials},
        "worlds": {w.name for w in bpy.data.worlds},
        "actions": {a.name for a in bpy.data.actions},
        "images": {i.name for i in bpy.data.images},
        "lightprobes": {p.name for p in bpy.data.lightprobes},
    }


def _assert_no_leaks(before: dict[str, set[str]], label: str) -> None:
    after = _snapshot_datablocks()
    leaks = {k: sorted(after[k] - before[k]) for k in before if after[k] - before[k]}
    assert not leaks, f"{label}: orphan datablocks leaked: {leaks}"


def main() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    cs2_rigs.register()
    context = bpy.context
    scene = context.scene
    wm = context.window_manager

    # Create a simple test subject cube so bounding-box framing, reflections, and shadows are real.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
    subject = context.active_object
    subject.name = "TestSubject"

    base_world = bpy.data.worlds.new("UserBaseWorld")
    scene.world = base_world
    scene.render.film_transparent = False
    baseline = _snapshot_datablocks()

    with tempfile.TemporaryDirectory(prefix="cs2rig_v090_") as tmp_str:
        tmp = Path(tmp_str)
        session.STUDIO_PRESET_PATH = tmp / "studio_presets.json"
        try:
            # 1. Verify all 9 curated studio presets.
            for key in studio_core.PRESET_ORDER:
                studio.add_or_update_studio(context, preset_key=key, backdrop_mode="bowl")
                assert studio.has_studio(scene), f"studio missing for {key}"
                assert studio.studio_preset(scene) == key
                lights = [o for o in scene.objects if o.get(studio.STUDIO_ROLE_PROP, "").endswith("_light")]
                assert len(lights) == 3, f"expected 3 lights for {key}, got {len(lights)}"
            print("CHECK 1/9: all 9 studio presets OK")

            # 2. Verify all 4 backdrop modes + real pixel alpha of Shadow Catcher in BOTH Cycles and EEVEE.
            for mode in studio_core.BACKDROP_MODES:
                studio.apply_studio_look(context, "showcase", backdrop_mode=mode)
                assert studio.studio_backdrop_mode(scene) == mode
                bd = studio.find_studio_object(scene, studio.ROLE_BACKDROP)
                assert bd is not None
                if mode == "shadow_catcher":
                    assert bd.is_shadow_catcher is True
                    assert scene.render.film_transparent is True
                elif mode == "off":
                    assert bd.hide_render is True
                    assert scene.render.film_transparent is False
                else:
                    assert bd.hide_render is False
                    assert bd.is_shadow_catcher is False
                    assert scene.render.film_transparent is False

            # Render Shadow Catcher in BOTH Cycles and EEVEE and verify real transparent background + opaque subject.
            studio.add_or_update_studio(context, preset_key="studio", backdrop_mode="shadow_catcher")
            scene.render.resolution_x = 128
            scene.render.resolution_y = 96
            scene.render.resolution_percentage = 100
            scene.render.image_settings.file_format = "PNG"
            scene.render.image_settings.color_mode = "RGBA"

            for engine in ("CYCLES", "BLENDER_EEVEE"):
                scene.render.engine = engine
                if engine == "CYCLES":
                    scene.cycles.device = "CPU"
                    scene.cycles.samples = 8
                else:
                    scene.eevee.taa_render_samples = 8
                out_png = tmp / f"sc_{engine.lower()}.png"
                scene.render.filepath = str(out_png)
                bpy.ops.render.render(write_still=True)
                rgba = _read_png_rgba(out_png)
                alpha = rgba[:, :, 3]
                corner_alpha = float(alpha[2, 2])
                center_alpha = float(alpha[rgba.shape[0] // 2, rgba.shape[1] // 2])
                assert corner_alpha < 0.05, f"{engine}: expected transparent corner, got alpha={corner_alpha:.3f}"
                assert center_alpha > 0.95, f"{engine}: expected opaque subject center, got alpha={center_alpha:.3f}"
                print(f"  Shadow Catcher {engine}: corner_alpha={corner_alpha:.3f}, center_alpha={center_alpha:.3f} OK")

            # Switching back to bowl restores film_transparent = False.
            studio.apply_studio_look(context, "studio", backdrop_mode="bowl")
            assert scene.render.film_transparent is False
            print("CHECK 2/9: all 4 backdrop modes + Cycles & EEVEE shadow catcher alpha OK")

            # 3. Verify 5 framings, focal length, auto-DoF, exposure/rot/scales, and camera vs lights turntable.
            for framing_key in studio_core.FRAMING_ORDER:
                assert studio.frame_subject(context, framing_key=framing_key)
                assert studio.studio_framing(scene) == framing_key
            studio.apply_camera_settings(context, focal_length=85.0, dof_enabled=True, dof_fstop=2.0)
            assert abs(studio.studio_focal_length(scene) - 85.0) < 1e-4
            assert studio.studio_dof(scene) == (True, 2.0)
            cam = studio.find_studio_object(scene, studio.ROLE_CAMERA)
            assert cam.data.dof.focus_object is studio.find_studio_object(scene, studio.ROLE_TARGET)

            studio.apply_studio_look(
                context, "studio", backdrop_mode="reflective",
                floor_roughness=0.12, exposure=1.5, rig_rotation=45.0,
                key_scale=1.2, fill_scale=0.8, rim_scale=1.4,
            )
            assert abs(studio.studio_floor_roughness(scene) - 0.12) < 1e-4
            assert abs(studio.studio_exposure(scene) - 1.5) < 1e-4
            assert abs(studio.studio_rig_rotation(scene) - 45.0) < 1e-4
            assert studio.studio_light_scales(scene) == (1.2, 0.8, 1.4)

            assert studio.set_turntable(context, True, mode="lights", clockwise=True)
            assert studio.has_turntable(scene)
            assert studio.studio_turntable_mode(scene) == "lights"
            assert studio.studio_turntable_clockwise(scene) is True
            lights_pivot = studio.find_studio_object(scene, studio.ROLE_LIGHTS_PIVOT)
            assert lights_pivot.animation_data is not None and lights_pivot.animation_data.action is not None
            assert studio.set_turntable(context, True, mode="camera", clockwise=False)
            assert studio.set_turntable(context, False)
            assert not studio.has_turntable(scene)
            print("CHECK 3/9: framings, focal/DoF, exposure/rot/scales, camera & lights turntable OK")

            # 4. Extract real CS2 Inspect & Map-VPK HDRIs + cached 256x128 thumbnails.
            sess = session.get()
            all_hdris = {s.key: s for s in sess.hdris()}
            for required_key in ("inspect_agents", "nuke_softbox", "pool_day"):
                assert required_key in all_hdris, f"missing expected HDRI '{required_key}'"
                sky = sess.extract_hdri(all_hdris[required_key])
                assert Path(sky.file).is_file(), f"extracted file missing for {required_key}"
                thumb = sess.cache.hdri_thumb_dir / f"{sky.key}.png"
                assert thumb.is_file(), f"thumbnail missing for {required_key}"
                thumb_rgba = _read_png_rgba(thumb)
                assert thumb_rgba.shape == (128, 256, 4), f"unexpected thumb shape {thumb_rgba.shape}"
                print(f"  Extracted {required_key} ({sky.width}x{sky.height}) + 256x128 thumb OK")
            print("CHECK 4/9: CS2 Inspect + Nuke Softbox + Pool Day HDRI extraction & thumbnails OK")

            # 5. All 4 HDRI Background Modes + temperature tint + blurred image cleanup.
            sky_inspect = sess.extract_hdri(all_hdris["inspect_agents"])
            hdri.apply(scene, sky_inspect)
            assert hdri.has_hdri(scene)
            assert hdri.set_temperature(scene, 4200.0)
            assert abs(hdri.temperature(scene) - 4200.0) < 1e-3

            for bgm in hdri_core.BACKGROUND_MODES:
                assert hdri.set_bg_mode(scene, bgm)
                assert hdri.bg_mode(scene) == bgm
                if bgm == "blurred":
                    assert hdri.set_bg_blur(scene, 0.7)
                    assert abs(hdri.bg_blur(scene) - 0.7) < 1e-4
                    blur_imgs = [i for i in bpy.data.images if i.get(hdri.HDRI_BLUR_IMAGE_PROP)]
                    assert len(blur_imgs) == 2, f"expected 2 blur images (light+heavy), got {len(blur_imgs)}"
                elif bgm == "solid":
                    assert hdri.set_bg_color(scene, (0.04, 0.06, 0.10))
                    assert tuple(round(c, 3) for c in hdri.bg_color(scene)) == (0.04, 0.06, 0.10)
                elif bgm == "transparent":
                    assert scene.render.film_transparent is True
            assert hdri.set_bg_mode(scene, "hdri")
            assert scene.render.film_transparent is False
            print("CHECK 5/9: all 4 HDRI background modes + temperature + blur image OK")

            # 6. Custom .exr file loading.
            custom_exr = tmp / "my_custom_studio.exr"
            shutil.copy2(sky_inspect.file, custom_exr)
            custom_skybox = hdri_core.Skybox(
                key="custom_my_custom_studio",
                label="My Custom Studio",
                category="custom",
                source_kind="file",
                file_path=str(custom_exr),
            )
            custom_sky = sess.extract_hdri(custom_skybox)
            assert custom_sky.source_kind == "file"
            hdri.apply(scene, custom_sky)
            assert hdri.key(scene.world) == "custom_my_custom_studio"
            print("CHECK 6/9: custom .exr loading OK")

            # 7. Save / Load / Delete Studio Preset roundtrip + Save / Reopen .blend survival.
            hdri.apply(scene, sky_inspect)
            hdri.set_bg_mode(scene, "blurred")
            hdri.set_bg_blur(scene, 0.55)
            hdri.set_temperature(scene, 5200.0)
            captured = studio.capture_preset(context, "Phase1 Verification Look")
            store = session.studio_presets_store()
            store.save(captured)
            assert "Phase1 Verification Look" in store.names()

            # Save & reopen .blend to confirm full persistence.
            blend_path = tmp / "studio_v090_reopen.blend"
            bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
            bpy.ops.wm.open_mainfile(filepath=str(blend_path))
            scene = bpy.context.scene
            assert studio.has_studio(scene)
            assert studio.studio_backdrop_mode(scene) == "reflective"
            assert hdri.has_hdri(scene)
            assert hdri.bg_mode(scene) == "blurred"
            assert abs(hdri.temperature(scene) - 5200.0) < 1e-2

            # Apply saved preset from clean state, then delete it.
            studio.remove_studio(bpy.context)
            hdri.remove(bpy.context.scene)
            loaded_preset = store.get("Phase1 Verification Look")
            assert loaded_preset is not None
            studio.apply_preset(bpy.context, sess, loaded_preset)
            assert studio.has_studio(bpy.context.scene)
            assert studio.studio_backdrop_mode(bpy.context.scene) == "reflective"
            assert hdri.bg_mode(bpy.context.scene) == "blurred"
            assert store.delete("Phase1 Verification Look")
            assert "Phase1 Verification Look" not in store.names()
            print("CHECK 7/9: preset Save/Load/Delete roundtrip + .blend reopen survival OK")

            # 8. Studio Browser instantiation, pure-black stage check, hit-testing, and clean teardown.
            assert studio_browser.STAGE_BG == (0.0, 0.0, 0.0, 1.0), f"stage not pure black: {studio_browser.STAGE_BG}"
            studio_list = [studio_core.PRESETS[k] for k in studio_core.PRESET_ORDER]
            items = sb.build_items(studio_list, {}, list(all_hdris.values()))
            browser = studio_browser.StudioBrowser(
                items=items,
                user_presets={},
                hdris_by_key=all_hdris,
                hdri_cache_dir=sess.cache.hdri_dir,
                thumb_dir=sess.cache.hdri_thumb_dir,
            )
            assert len(browser.items) == len(studio_list) + len(all_hdris)
            lay = sb.layout(1280, 720, 1.0)
            assert sb.hit(lay, lay.apply_btn.x + 4, lay.apply_btn.y + 4, len(browser.tree), 0, len(browser.visible), 0) == ("apply", -1)
            assert sb.hit(lay, lay.apply_close_btn.x + 4, lay.apply_close_btn.y + 4, len(browser.tree), 0, len(browser.visible), 0) == ("apply_close", -1)
            assert sb.hit(lay, lay.close.x + 4, lay.close.y + 4, len(browser.tree), 0, len(browser.visible), 0) == ("close", -1)
            assert sb.hit(lay, 1, 1, len(browser.tree), 0, len(browser.visible), 0) == ("outside", -1)
            browser.cleanup_thumbnails()
            assert not [i for i in bpy.data.images if i.get(studio_browser._PREVIEW_IMG_PROP)]
            print("CHECK 8/9: Studio Browser pure-black stage, hit-testing & clean teardown OK")

            # 9. Studio -> HDRI -> Remove Studio -> Remove HDRI handoff & 0 orphan datablocks.
            bpy.ops.wm.read_factory_settings(use_empty=True)
            scene = bpy.context.scene
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.5))
            base_world = bpy.data.worlds.new("UserBaseWorld")
            scene.world = base_world
            scene.render.film_transparent = False
            clean_before = _snapshot_datablocks()

            studio.add_or_update_studio(bpy.context, preset_key="showcase", backdrop_mode="shadow_catcher")
            assert scene.render.film_transparent is True
            hdri.apply(scene, sky_inspect)
            hdri.set_bg_mode(scene, "blurred")
            studio.remove_studio(bpy.context)
            assert not studio.has_studio(scene)
            assert scene.render.film_transparent is False
            assert hdri.remove(scene)
            assert scene.world is base_world
            assert scene.render.film_transparent is False
            _assert_no_leaks(clean_before, "Studio -> HDRI -> Remove Studio -> Remove HDRI")
            print("CHECK 9/9: handoff & 0 orphan datablocks OK")
        finally:
            session.STUDIO_PRESET_PATH = None

    print("STUDIO_V090_CHECK ALL PASSED")


if __name__ == "__main__":
    main()
