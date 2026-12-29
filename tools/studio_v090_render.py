"""Render Cycles + Blender 5.x EEVEE proof images for CS2 Rigs v0.9.0 Phase 1.

    blender --background --factory-startup --python-exit-code 1 --python tools/studio_v090_render.py

Outputs 10 PNGs (5 looks x Cycles & EEVEE) to D:\\cs2-rigs-scratch\\v090-studio-hdri\\renders\\.
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cs2_rigs  # noqa: E402
from cs2_rigs import hdri, session, studio  # noqa: E402

OUT_DIR = Path(r"D:\cs2-rigs-scratch\v090-studio-hdri\renders")
WIDTH = 960
HEIGHT = 540


def _configure_cycles(scene: bpy.types.Scene) -> str:
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 48
    scene.cycles.use_denoising = True
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for device_type in ("OPTIX", "CUDA", "HIP", "ONEAPI"):
            try:
                prefs.compute_device_type = device_type
                prefs.get_devices()
                gpu_devs = [d for d in prefs.devices if d.type == device_type]
                if gpu_devs:
                    for d in prefs.devices:
                        d.use = d.type == device_type
                    scene.cycles.device = "GPU"
                    return device_type
            except Exception:
                continue
    except Exception:
        pass
    scene.cycles.device = "CPU"
    return "CPU"


def _configure_eevee(scene: bpy.types.Scene) -> None:
    scene.render.engine = "BLENDER_EEVEE"
    scene.eevee.taa_render_samples = 32
    if hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = True


def _render_pair(scene: bpy.types.Scene, stem: str, *, rgba: bool = False) -> None:
    scene.render.resolution_x = WIDTH
    scene.render.resolution_y = HEIGHT
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA" if rgba else "RGB"

    dev = _configure_cycles(scene)
    cyc_path = OUT_DIR / f"{stem}_cycles.png"
    scene.render.filepath = str(cyc_path)
    bpy.ops.render.render(write_still=True)
    print(f"RENDERED {cyc_path.name} (Cycles/{dev})")

    _configure_eevee(scene)
    eevee_path = OUT_DIR / f"{stem}_eevee.png"
    scene.render.filepath = str(eevee_path)
    bpy.ops.render.render(write_still=True)
    print(f"RENDERED {eevee_path.name} (EEVEE)")


def _setup_subject(context: bpy.types.Context) -> None:
    wm = context.window_manager
    assert bpy.ops.cs2rig.refresh() == {"FINISHED"}
    wm.cs2rig_auto_rig = False
    wm.cs2rig_agent = "ctm_diver/ctm_diver_varianta"
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    wm.cs2rig_weapon = "ak47"
    assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
    wm.cs2rig_skin = "gs_ak47_bloodsport"
    wm.cs2rig_wear = 0.08
    wm.cs2rig_seed = 42
    assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}

    # Apply a Gold & a Holo sticker if available in the sticker list.
    gold_name = next((item.name for item in wm.cs2rig_stickers if "Gold" in item.name), "")
    holo_name = next((item.name for item in wm.cs2rig_stickers if "Holo" in item.name), "")
    if gold_name:
        wm.cs2rig_sticker_slot = "0"
        wm.cs2rig_sticker = gold_name
        bpy.ops.cs2rig.apply_sticker()
    if holo_name:
        wm.cs2rig_sticker_slot = "1"
        wm.cs2rig_sticker = holo_name
        bpy.ops.cs2rig.apply_sticker()


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    cs2_rigs.register()
    context = bpy.context
    scene = context.scene

    _setup_subject(context)
    sess = session.get()
    hdris = {s.key: s for s in sess.hdris()}

    # 1. Showcase preset + Reflective Floor.
    studio.add_or_update_studio(
        context,
        preset_key="showcase",
        backdrop_mode="reflective",
        floor_roughness=0.07,
        framing="full",
    )
    _render_pair(scene, "showcase_reflective")

    # 2. CS2 Agent Inspect HDRI + Blurred background + Portrait framing + DoF.
    sky_inspect = sess.extract_hdri(hdris["inspect_agents"])
    hdri.apply(scene, sky_inspect)
    hdri.set_bg_mode(scene, "blurred")
    hdri.set_bg_blur(scene, 0.75)
    studio.add_or_update_studio(
        context,
        preset_key="inspect",
        backdrop_mode="off",
        framing="portrait",
        focal_length=85.0,
        dof_enabled=True,
        dof_fstop=2.2,
        exposure=0.55,
    )
    _render_pair(scene, "inspect_blurred_dof")
    hdri.remove(scene)

    # 3. Shadow Catcher RGBA transparent PNG.
    studio.add_or_update_studio(
        context,
        preset_key="studio",
        backdrop_mode="shadow_catcher",
        framing="full",
        dof_enabled=False,
        exposure=1.0,
    )
    _render_pair(scene, "shadow_catcher", rgba=True)

    # 4. Esports Broadcast Split preset.
    studio.add_or_update_studio(
        context,
        preset_key="esports",
        backdrop_mode="reflective",
        floor_roughness=0.08,
        framing="hero",
        dof_enabled=False,
        exposure=1.0,
    )
    _render_pair(scene, "esports_split")

    # 5. Nuke Studio Softbox HDRI lighting/reflections over Solid Dark Camera Backdrop.
    sky_nuke = sess.extract_hdri(hdris["nuke_softbox"])
    hdri.apply(scene, sky_nuke)
    hdri.set_bg_mode(scene, "solid")
    hdri.set_bg_color(scene, (0.015, 0.018, 0.024))
    studio.add_or_update_studio(
        context,
        preset_key="dark",
        backdrop_mode="off",
        framing="full",
        dof_enabled=False,
        exposure=0.45,
    )
    _render_pair(scene, "nuke_softbox_solid")

    print("STUDIO_V090_RENDER ALL COMPLETE:", OUT_DIR)


if __name__ == "__main__":
    main()
