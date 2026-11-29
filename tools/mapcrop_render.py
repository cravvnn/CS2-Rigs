"""Render the cropped bombsite: an elevated diorama and a SAS agent on the site.

    blender --background --factory-startup --python tools/mapcrop_render.py -- <out_dir> [map] [radius] [preset]

Cycles on the OPTIX GPU, 1920x1080, 128 samples, OpenImageDenoise, AgX Medium
High Contrast. Both shots use the cropped map, so they show exactly what a
cropped scene renders.
"""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import mapcrop, mapnav, maps  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
out_dir = Path(args[0])
name = args[1] if len(args) > 1 else "de_dust2"
radius = float(args[2]) if len(args) > 2 else 25.0
preset = args[3] if len(args) > 3 else "both"
resolution = (int(args[4]), int(args[5])) if len(args) > 5 else (1920, 1080)
samples = int(args[6]) if len(args) > 6 else 128
out_dir.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
scene = context.scene
wm = context.window_manager
wm.cs2rig_auto_rig = False
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}

wm.cs2rig_map = name
wm.cs2rig_map_link = True
wm.cs2rig_map_sky = True
assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
collection = maps.maps_in_scene(scene)[name]
spots = mapnav.cached_spots(context, name, collection)
spot = next((item for item in spots if item.kind == "bombsite"), None) or spots[0]
state = mapcrop.crop_map(context, name, spot, radius)
print("MAPCROP RENDER", state.status_line())
print("MAPCROP RENDER", state.detail_line())


def set_cycles():
    scene.render.engine = "CYCLES"
    preferences = context.preferences.addons["cycles"].preferences
    preferences.compute_device_type = "OPTIX"
    preferences.get_devices()
    for device in preferences.devices:
        device.use = device.type == "OPTIX"
    scene.cycles.device = "GPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.use_adaptive_sampling = True
    scene.render.resolution_x, scene.render.resolution_y = resolution
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass
    print("MAPCROP RENDER cycles:", scene.cycles.device, preferences.compute_device_type, "look", scene.view_settings.look)


def new_camera():
    for old in [obj for obj in scene.objects if obj.type == "CAMERA"]:
        bpy.data.objects.remove(old, do_unlink=True)
    camera = bpy.data.objects.new("Crop Camera", bpy.data.cameras.new("Crop Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.clip_start = 0.05
    camera.data.clip_end = 5000.0
    return camera


def look_at(camera, target):
    direction = Vector(target) - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def render(path):
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    print("MAPCROP RENDER wrote", path)


set_cycles()
centre = Vector(state.center)
box = radius

if preset in ("both", "overview"):
    scene.view_settings.exposure = -0.5
    camera = new_camera()
    camera.data.lens = 30.0
    # Outside one corner of the crop box and above it, so the cut reads as a
    # diorama while the site, its materials and the HDR sky stay in view.
    camera.location = centre + Vector((-box * 1.9, -box * 2.3, box * 1.5))
    target = centre + Vector((0.0, 0.0, 2.0))
    look_at(camera, target)
    print("MAPCROP RENDER overview camera", tuple(round(v, 1) for v in camera.location), "->", tuple(round(v, 1) for v in target))
    render(out_dir / "cropped_site_overview.png")

if preset in ("both", "agent"):
    wm.cs2rig_agent = "ctm_sas/ctm_sas"
    assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
    wm.cs2rig_weapon = "ak47"
    assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
    wm.cs2rig_skin = "gs_ak47_bloodsport"
    wm.cs2rig_wear, wm.cs2rig_seed = 0.15, 42
    assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
    assert bpy.ops.cs2rig.build_rig() == {"FINISHED"}
    bpy.ops.object.mode_set(mode="OBJECT")
    idle = next((label for label in cs2_rigs._clip_labels if label == "world/rifle/rifle_ak/idle_ak"), None)
    idle = idle or next(
        (label for label in cs2_rigs._clip_labels if label.startswith("world/rifle/") and label.endswith("/idle_rifle")),
        None,
    )
    if idle is not None:
        wm.cs2rig_clip = idle
        assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
        scene.frame_set(max(1, scene.frame_start + (scene.frame_end - scene.frame_start) // 2))
        print("MAPCROP RENDER clip:", idle)
    wm.cs2rig_map_spot = f"{name}|{spot.key}"
    assert bpy.ops.cs2rig.teleport_to_spot() == {"FINISHED"}
    armature = cs2_rigs.importer.find_agent_armature(context)
    context.view_layer.update()

    # The bombsite callout sits right behind the sandbag stack, so the agent
    # steps four metres onto the open site plaza; still on the cropped site.
    landing = armature.matrix_world.translation.copy()
    step_x, step_y = landing.x - 4.0, landing.y
    step_z = mapnav.floor_z(context, name, step_x, step_y, landing.z + 1.0)
    if step_z is not None:
        armature.matrix_world.translation = (step_x, step_y, step_z)
        context.view_layer.update()
        print("MAPCROP RENDER agent at", tuple(round(v, 2) for v in armature.matrix_world.translation))

    scene.view_settings.exposure = -0.2
    camera = new_camera()
    camera.data.lens = 35.0
    origin = armature.matrix_world.translation.copy()
    forward = armature.matrix_world.to_3x3() @ Vector((0.0, -1.0, 0.0))
    forward.z = 0.0
    forward.normalize()
    angle = math.radians(-35.0)
    turn = Vector(
        (
            forward.x * math.cos(angle) - forward.y * math.sin(angle),
            forward.x * math.sin(angle) + forward.y * math.cos(angle),
            0.0,
        )
    )
    distance = 4.6
    camera.location = origin + turn * distance + Vector((0.0, 0.0, 1.55))
    target = origin + Vector((0.0, 0.0, 1.02))
    look_at(camera, target)
    print("MAPCROP RENDER agent camera", tuple(round(v, 1) for v in camera.location), "->", tuple(round(v, 1) for v in target))
    render(out_dir / "cropped_site_agent.png")

print("MAPCROP RENDER OK")
