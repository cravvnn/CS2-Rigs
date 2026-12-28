"""Render the Dust II baked-lightmap proof PNGs in Cycles OPTIX.

    blender --background --factory-startup --python tools/lightmaps_render.py -- <out_dir> [map]

Produces 1280x720, 64 sample, OPTIX + OIDN, AgX Medium High Contrast proof renders
from the same Dust II B-site camera and posed CT agent:
- dust2_lights_only.png       baked lightmaps OFF (map sky, sun and lamps)
- dust2_hybrid_lightmap.png   Hybrid lightmaps ON (cs2_lightmap 1.0)
- dust2_hybrid_wet.png        Hybrid lightmaps ON + CS2_Live_Wetness 0.85
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import mapnav, maps  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
out_dir = Path(args[0]) if args else Path(r"D:\cs2-rigs-scratch\v070-lightmaps\renders")
map_name = args[1] if len(args) > 1 else "de_dust2"
out_dir.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
scene = context.scene
wm = context.window_manager
wm.cs2rig_auto_rig = False
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}

# Link the upgraded map and its real sky/lights.
wm.cs2rig_map = map_name
wm.cs2rig_map_link = True
wm.cs2rig_map_sky = True
assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
collection = maps.maps_in_scene(scene)[map_name]
assert collection is not None and collection.library is not None

# Import a posed CT agent with the AK-47 idle clip and weapon in hand.
wm.cs2rig_agent = "ctm_sas/ctm_sas"
assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
agent = context.active_object
assert agent is not None and agent.type == "ARMATURE"
# Floor point in front of the B-site doors (Dust II Blender metres).
floor_point = Vector((56.59, 41.44, -0.10))
mapnav._place_facing(agent, tuple(floor_point), 215.0)
context.view_layer.update()
wm.cs2rig_clip = "world/rifle/_default_rifle/idle_rifle"
assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
wm.cs2rig_weapon = "ak47"
assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
scene.frame_set(1)
context.view_layer.update()

# Dedicated camera close to the B-site floor, matching the proof composition.
camera_data = bpy.data.cameras.new("CS2 Lightmap Proof Camera")
camera = bpy.data.objects.new("CS2 Lightmap Proof Camera", camera_data)
scene.collection.objects.link(camera)
camera.location = (55.33, 45.44, 1.55)
target = Vector((floor_point.x, floor_point.y, 0.95))
camera.rotation_mode = "QUATERNION"
camera.rotation_quaternion = (target - camera.location).to_track_quat("-Z", "Y")
camera_data.sensor_fit = "HORIZONTAL"
camera_data.lens = 30.0
camera_data.clip_start = 0.05
camera_data.clip_end = 500.0
scene.camera = camera
context.view_layer.update()

# Cycles OPTIX, 64 samples, OIDN, AgX Medium High Contrast, 1280x720 PNG.
preferences = context.preferences.addons["cycles"].preferences
preferences.compute_device_type = "OPTIX"
preferences.get_devices()
for device in preferences.devices:
    device.use = device.type == "OPTIX"
scene.render.engine = "CYCLES"
scene.cycles.device = "GPU"
scene.cycles.samples = 64
scene.cycles.use_adaptive_sampling = True
scene.cycles.use_denoising = True
scene.cycles.denoiser = "OPENIMAGEDENOISE"
scene.render.resolution_x = 1280
scene.render.resolution_y = 720
scene.render.resolution_percentage = 100
scene.render.film_transparent = False
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.image_settings.color_depth = "8"
scene.render.image_settings.compression = 15
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"
scene.view_settings.exposure = 0.0


def render(name: str) -> None:
    path = out_dir / f"{name}.png"
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    print(f"LIGHTMAP RENDER {name}: {path} ({path.stat().st_size} bytes)", flush=True)


# 1. Lights only: original CS2 sky + sun + interior lamps, baked lightmaps off.
wm.cs2rig_live_preset = "default"
wm.cs2rig_lightmap_on = False
wm.cs2rig_wetness = 0.0
context.view_layer.update()
render("dust2_lights_only")

# 2. Hybrid lightmaps on, dry.
wm.cs2rig_lightmap_on = True
wm.cs2rig_lightmap_strength = 1.0
wm.cs2rig_wetness = 0.0
context.view_layer.update()
render("dust2_hybrid_lightmap")

# 3. Hybrid lightmaps on + wetness 0.85.
wm.cs2rig_lightmap_on = True
wm.cs2rig_lightmap_strength = 1.0
wm.cs2rig_wetness = 0.85
context.view_layer.update()
render("dust2_hybrid_wet")

print("LIGHTMAPS RENDERS OK")
