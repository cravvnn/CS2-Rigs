"""Cycles OPTIX proof renders for v0.7.0 live map environments.

    blender --background --factory-startup --python tools/livemaps_render.py -- [out_dir] [width] [height] [samples]

Outputs:
- mirage_fan_frame01.png / mirage_fan_frame12.png
    Real de_mirage ceiling fan (linked v4 map) on frames 1 and 12. Its looping
    action turns 93 degrees in 11 frames, which is nearly one blade spacing on
    the four-blade fan, so the camera reads the fan through Live Props at 1.5x
    speed: frame 12 lands mid-cycle and the rotated blades read clearly.
- dust2_golden_hour_fog.png
    Linked de_dust2 map with the Golden Hour preset and the real CS2 Distance Fog.
- dust2_night_wet.png
    Linked de_dust2 map with the Night preset and wetness 0.85 puddles.
- dust2_env_only.png
    Map Environment Only mode (real HDR sky + sun + interior lights + fog + 4
    cubemap probes, no map geometry) with a posed agent on a render-only ground
    stand-in, added cold in a few seconds.

The map libraries are rebuilt once if they predate the v4 build (animated props,
wetness and fog metadata).
"""

from __future__ import annotations

import json
import math
import shutil
import sys
import time
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import importer, mapnav, maps, maplive, session  # noqa: E402
from cs2_rigs.core import maplib, maplive as core_maplive  # noqa: E402
from cs2_rigs.map_build import MAP_NAME_PROP  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
out_dir = Path(args[0]) if args else Path(r"D:\cs2-rigs-scratch\v070-livemaps\renders")
width = int(args[1]) if len(args) > 1 else 1280
height = int(args[2]) if len(args) > 2 else 720
samples = int(args[3]) if len(args) > 3 else 64
out_dir.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
bpy.context.window_manager.cs2rig_auto_rig = False
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}


def ensure_v4(name: str) -> None:
    game_map = cs2_rigs._maps[name]
    library = maps.library_path(session.get(), game_map)
    stamp = maplib.read_stamp(library.parent)
    stale = stamp is None or int(stamp.get("version", 0)) != maplib.STAMP_VERSION or not library.is_file()
    if stale:
        print("LIVEMAPS RENDER building", name, "v4 library (one time)...")
        started = time.time()
        maps.build_library(session.get(), game_map, bpy.app.binary_path, force=True)
        print("LIVEMAPS RENDER built", name, "in", round(time.time() - started, 1), "s")


ensure_v4("de_mirage")
ensure_v4("de_dust2")


def fresh_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.window_manager.cs2rig_auto_rig = False
    return bpy.context.scene, bpy.context.window_manager


def setup_cycles(scene) -> None:
    scene.render.engine = "CYCLES"
    preferences = bpy.context.preferences.addons["cycles"].preferences
    preferences.compute_device_type = "OPTIX"
    preferences.get_devices()
    for device in preferences.devices:
        device.use = device.type == "OPTIX"
    scene.cycles.device = "GPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.use_adaptive_sampling = True
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass
    print(
        "LIVEMAPS RENDER cycles:",
        scene.cycles.device,
        preferences.compute_device_type,
        f"{width}x{height}",
        samples,
        "samples",
    )


def new_camera(scene, name: str = "Render Camera"):
    for old in [obj for obj in scene.objects if obj.type == "CAMERA"]:
        bpy.data.objects.remove(old, do_unlink=True)
    camera = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.clip_start = 0.05
    camera.data.clip_end = 5000.0
    return camera


def look_at(camera, target) -> None:
    direction = Vector(target) - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def render(scene, path: Path) -> None:
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    print("LIVEMAPS RENDER wrote", path, path.stat().st_size, "bytes")


def add_map(scene, wm, name: str):
    wm.cs2rig_map = name
    wm.cs2rig_map_link = True
    wm.cs2rig_map_sky = True
    assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
    return maps.maps_in_scene(scene)[name]


def load_pixels(path: Path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = image.size
        pixels = list(image.pixels)
    finally:
        bpy.data.images.remove(image)
    return w, h, pixels


def image_difference(path_a: Path, path_b: Path) -> float:
    w, h, a = load_pixels(path_a)
    w2, h2, b = load_pixels(path_b)
    assert (w, h) == (w2, h2)
    total = 0.0
    for index in range(0, len(a), 4):
        total += abs(a[index] - b[index]) + abs(a[index + 1] - b[index + 1]) + abs(a[index + 2] - b[index + 2])
    return total / max(1, (len(a) // 4) * 3)


def image_is_not_black(path: Path) -> float:
    _w, _h, pixels = load_pixels(path)
    total = 0.0
    count = 0
    for index in range(0, len(pixels), 4):
        total += pixels[index] + pixels[index + 1] + pixels[index + 2]
        count += 3
    return total / max(count, 1)


# ---------------------------------------------------------------------------
# de_mirage ceiling fan: frames 1 and 12 at default speed
# ---------------------------------------------------------------------------
print("\n== de_mirage ceiling fan ==")
scene, wm = fresh_scene()
setup_cycles(scene)
mirage = add_map(scene, wm, "de_mirage")
context = bpy.context
context.view_layer.update()
animated = next(
    child for child in mirage.children_recursive if core_maplive.is_animated_collection(child)
)
fan_armatures = [
    obj
    for obj in animated.all_objects
    if obj.type == "ARMATURE" and "fan" in str(obj.get(maplive.PROP_MODEL_PROP, "")).lower()
]
# The first fan sits behind a wall; the second hangs in an open interior room.
fan_armature = next(
    (obj for obj in fan_armatures if obj.name.endswith(".001")), fan_armatures[0]
)


def eval_fan_hub(frame: int) -> Vector:
    scene.frame_set(frame)
    context.view_layer.update()
    evaluated = fan_armature.evaluated_get(context.evaluated_depsgraph_get())
    bone = evaluated.pose.bones.get("fan") or evaluated.pose.bones[0]
    return evaluated.matrix_world @ bone.head


# Light the interior with the map's own lamps (Live Lights) and run the fan at
# 1.5x so frame 12 lands between blade symmetry repeats instead of ~90 degrees.
wm.cs2rig_interior_lights = 5.0
wm.cs2rig_props_speed = 1.5
context.view_layer.update()
assert bpy.data.collections.get("de_mirage Live Props") is not None
assert bpy.data.collections.get("de_mirage Live Lights") is not None

hub = eval_fan_hub(1)
print("LIVEMAPS RENDER fan", fan_armature.name, "hub", tuple(round(v, 2) for v in hub))
camera = new_camera(scene, "Fan Camera")
camera.data.clip_end = 500.0
camera.data.lens = 35.0
camera.location = hub + Vector((0.0, -2.7, -0.95))
look_at(camera, hub + Vector((0.0, 0.0, -0.45)))
scene.view_settings.exposure = 4.0
fan_frame01 = out_dir / "mirage_fan_frame01.png"
fan_frame12 = out_dir / "mirage_fan_frame12.png"
scene.frame_set(1)
render(scene, fan_frame01)
scene.frame_set(12)
render(scene, fan_frame12)
fan_delta = image_difference(fan_frame01, fan_frame12)
print("LIVEMAPS RENDER fan frame 1 vs 12 pixel delta:", round(fan_delta, 4))
assert fan_delta > 0.002, f"fan frames look identical ({fan_delta})"
assert image_is_not_black(fan_frame01) > 0.02

# ---------------------------------------------------------------------------
# de_dust2: Golden Hour + Distance Fog, and Night + Wetness puddles
# ---------------------------------------------------------------------------
print("\n== de_dust2 live environment ==")
scene, wm = fresh_scene()
setup_cycles(scene)
dust2 = add_map(scene, wm, "de_dust2")
context = bpy.context
spots = mapnav.cached_spots(context, "de_dust2", dust2)
camera_spot = next((spot for spot in spots if spot.key == "camera_6"), None) or next(
    spot for spot in spots if spot.kind == "camera"
)
camera = mapnav.snap_camera(context, "de_dust2", camera_spot)
scene.camera = camera
camera.data.clip_start = 0.05
camera.data.clip_end = 5000.0
scene.view_settings.exposure = 0.0

wm.cs2rig_live_preset = "golden"
wm.cs2rig_fog_on = True
context.view_layer.update()
assert scene.compositing_node_group is not None
assert scene.world.name == "CS2 Live Sky de_dust2"
golden_path = out_dir / "dust2_golden_hour_fog.png"
render(scene, golden_path)

# Night + wetness puddles framed on Bombsite B's cobbled floor.
wm.cs2rig_fog_on = False
wm.cs2rig_live_preset = "night"
wm.cs2rig_wetness = 0.85
night_spot = next((spot for spot in spots if spot.key == "camera_2"), camera_spot)
camera = mapnav.snap_camera(context, "de_dust2", night_spot)
scene.camera = camera
camera.data.clip_start = 0.05
camera.data.clip_end = 5000.0
scene.view_settings.exposure = 0.5
context.view_layer.update()
assert abs(float(scene.view_layers[0]["cs2_wetness"]) - 0.85) < 1e-4
night_path = out_dir / "dust2_night_wet.png"
render(scene, night_path)
assert image_is_not_black(golden_path) > 0.02
assert image_is_not_black(night_path) > 0.02

# ---------------------------------------------------------------------------
# Map Environment Only + posed agent
# ---------------------------------------------------------------------------
print("\n== de_dust2 Environment Only ==")
# Clear the extracted sky/probe cache so this proves a cold Environment-Only add.
env_dir = Path(session.get().cache.map_dir("de_dust2")) / "env"
shutil.rmtree(env_dir, ignore_errors=True)
scene, wm = fresh_scene()
setup_cycles(scene)
wm.cs2rig_map = "de_dust2"
started = time.perf_counter()
assert bpy.ops.cs2rig.add_map_environment() == {"FINISHED"}
env_seconds = time.perf_counter() - started
print(f"LIVEMAPS RENDER env-only cold add in {env_seconds:.2f} s")
assert env_seconds < 10.0, f"Environment-Only add took {env_seconds:.2f} s"
context = bpy.context
top = maps.maps_in_scene(scene)["de_dust2"]
assert maps.is_environment_only(top)
assert len(maps.probe_worlds(top)) == 4
assert not [obj for obj in top.all_objects if obj.type == "MESH"]

wm.cs2rig_live_preset = "golden"
wm.cs2rig_fog_on = True
context.view_layer.update()

# Import and pose an agent with a rifle.
wm.cs2rig_agent = "ctm_sas/ctm_sas"
assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
wm.cs2rig_weapon = "ak47"
assert bpy.ops.cs2rig.attach_weapon() == {"FINISHED"}
wm.cs2rig_skin = "gs_ak47_bloodsport"
wm.cs2rig_wear, wm.cs2rig_seed = 0.12, 7
assert bpy.ops.cs2rig.apply_skin() == {"FINISHED"}
idle = next(
    (label for label in cs2_rigs._clip_labels if label == "world/rifle/rifle_ak/idle_ak"),
    None,
)
if idle is not None:
    wm.cs2rig_clip = idle
    assert bpy.ops.cs2rig.load_clip() == {"FINISHED"}
armature = importer.find_agent_armature(context)
assert armature is not None

# Teleport onto Bombsite A, then stand a render-only ground plane under the agent.
bombsite = next((spot for spot in spots if spot.key == "bombsite_a"), None) or next(
    spot for spot in spots if spot.kind == "bombsite"
)
wm.cs2rig_map_spot = f"de_dust2|{bombsite.key}"
assert bpy.ops.cs2rig.teleport_to_spot() == {"FINISHED"}
context.view_layer.update()
landing = armature.matrix_world.translation.copy()
print("LIVEMAPS RENDER env-only agent at", tuple(round(v, 2) for v in landing))

# Render-only stand-in: a matte concrete ground plane so the sun, fog gradient and
# horizon read without a 1 GB map mesh. Env-Only itself adds no geometry.
mesh = bpy.data.meshes.new("EnvOnly Ground")
size = 400.0
mesh.from_pydata(
    [(-size, -size, 0.0), (size, -size, 0.0), (size, size, 0.0), (-size, size, 0.0)],
    [],
    [(0, 1, 2, 3)],
)
mesh.update()
ground = bpy.data.objects.new("EnvOnly Ground (render stand-in)", mesh)
scene.collection.objects.link(ground)
ground.location = (landing.x, landing.y, landing.z - 0.005)
ground_material = bpy.data.materials.new("EnvOnly Concrete")
tree = ground_material.node_tree
bsdf = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
bsdf.inputs["Base Color"].default_value = (0.33, 0.29, 0.23, 1.0)
bsdf.inputs["Roughness"].default_value = 0.82
mesh.materials.append(ground_material)

scene.frame_set(max(1, scene.frame_start + (scene.frame_end - scene.frame_start) // 2))
context.view_layer.update()
scene.view_settings.exposure = 0.2 if scene.view_settings.exposure == 0.0 else scene.view_settings.exposure
camera = new_camera(scene, "Env Only Camera")
camera.data.lens = 35.0
forward = armature.matrix_world.to_3x3() @ Vector((0.0, -1.0, 0.0))
forward.z = 0.0
forward.normalize()
angle = math.radians(-32.0)
turn = Vector(
    (
        forward.x * math.cos(angle) - forward.y * math.sin(angle),
        forward.x * math.sin(angle) + forward.y * math.cos(angle),
        0.0,
    )
)
camera.location = landing + turn * 4.8 + Vector((0.0, 0.0, 1.45))
target = landing + Vector((0.0, 0.0, 1.0))
look_at(camera, target)
env_path = out_dir / "dust2_env_only.png"
render(scene, env_path)
assert image_is_not_black(env_path) > 0.02

print("\nLIVEMAPS RENDER OK")
for path in (fan_frame01, fan_frame12, golden_path, night_path, env_path):
    print("LIVEMAPS RENDER output:", path)
