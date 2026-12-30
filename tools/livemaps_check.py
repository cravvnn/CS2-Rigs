"""Headless Blender E2E check for v0.7.0 Track B: live map environments.

    blender --background --factory-startup --python tools/livemaps_check.py -- <out_dir> [map]

Exercises, on real CS2 map libraries from the local build cache:
- Live Sun, sky sync, warmth, interior lights and ToD presets on a linked map,
  with the HDR sky EXR staying library-linked and the map library untouched;
- save + reopen persistence: `load_post` restores every WindowManager slider;
- Reset to Default: original linked sky, `<map>_lights` shown, no live datablocks;
- Distance Fog: compositor graph with Mist/Depth sky mask, sky pixels unchanged,
  mid-distance geometry blended toward fog colour in Cycles and EEVEE;
- Wetness slider 0.0 -> 0.85 driving `view_layer["cs2_wetness"]`;
- Animated Props on de_mirage: pause, NLA 2.0x speed in `<map> Live Props`, and
  back to 1.0x exactly;
- cropped map + Live Lights: never double-illuminated, crop lights stay hidden
  while Live Lights are active and come back on Reset to Default / Reset Crop;
- Map Environment Only: added cold in <10 s from the VPK, timed, with HDR sky,
  sun, 32 lamps, 4 indoor cubemap probes, fog cache and teleport spots, no mesh
  geometry; Teleport, Apply Indoor Cubemap, live preset+fog and clean remove_map.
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
from cs2_rigs import importer, mapcrop, mapnav, maps, maplive, session  # noqa: E402
from cs2_rigs.core import maplib, maplive as core_maplive  # noqa: E402
from cs2_rigs.core import mapcrop as crop_core  # noqa: E402
from cs2_rigs.core import mapnav as nav_core  # noqa: E402
from cs2_rigs.map_build import MAP_NAME_PROP  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
out_dir = Path(args[0]) if args else Path(r"D:\cs2-rigs-scratch\v070-livemaps\tmp_check")
map_name = args[1] if len(args) > 1 else "de_dust2"
out_dir.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
scene = context.scene
wm = context.window_manager
wm.cs2rig_auto_rig = False
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}


def section(title: str) -> None:
    print(f"\n== {title} ==")


def ensure_v4(name: str) -> None:
    """Rebuild a map library once if it predates Track A's v4 features."""
    game_map = cs2_rigs._maps[name]
    library = maps.library_path(session.get(), game_map)
    stamp = maplib.read_stamp(library.parent)
    stale = stamp is None or int(stamp.get("version", 0)) < 4 or not library.is_file()
    if stale:
        print("LIVEMAPS building", name, "v4 library (one time)...")
        started = time.time()
        maps.build_library(session.get(), game_map, bpy.app.binary_path, force=True)
        print("LIVEMAPS built", name, "in", round(time.time() - started, 1), "s")


ensure_v4(map_name)
if map_name != "de_mirage":
    ensure_v4("de_mirage")


def layer_for(collection):
    return maps._layer_collection_for(context.view_layer, collection)


def excluded(collection) -> bool:
    layer = layer_for(collection)
    assert layer is not None, f"no layer collection for {collection.name}"
    return bool(layer.exclude)


def world_env(world):
    return next((node for node in world.node_tree.nodes if node.type == "TEX_ENVIRONMENT"), None)


def world_mapping(world):
    return next((node for node in world.node_tree.nodes if node.type == "MAPPING"), None)


def world_background(world):
    return next((node for node in world.node_tree.nodes if node.type == "BACKGROUND"), None)


def lights_collection(collection):
    return maps.lights_collection(collection)


def light_values(collection):
    lights = lights_collection(collection)
    values = {}
    for obj in lights.all_objects:
        if obj.type != "LIGHT" or obj.data is None:
            continue
        values[obj.name] = (obj.data.type, float(obj.data.energy), tuple(round(c, 5) for c in obj.data.color[:3]))
    return values


def base_sun_axes(sun_obj):
    axes = sun_obj.matrix_world.to_3x3().normalized()
    return tuple(axes @ Vector((0.0, 0.0, 1.0)))


def quat_angle(a, b) -> float:
    length_a = math.sqrt(sum(x * x for x in a))
    length_b = math.sqrt(sum(x * x for x in b))
    if length_a <= 1e-12 or length_b <= 1e-12:
        return 0.0
    dot = abs(sum(x * y for x, y in zip(a, b)) / (length_a * length_b))
    dot = max(-1.0, min(1.0, dot))
    return 2.0 * math.acos(dot)


def live_lights_layers():
    coll = bpy.data.collections.get(f"{map_name} Live Lights")
    if coll is None:
        return None, []
    suns = [o for o in coll.objects if o.type == "LIGHT" and o.data and o.data.type == "SUN"]
    lamps = [o for o in coll.objects if o.type == "LIGHT" and o.data and o.data.type != "SUN"]
    return coll, suns, lamps


# ---------------------------------------------------------------------------
section("linked map, live sun and sky sync")
# ---------------------------------------------------------------------------
wm.cs2rig_map = map_name
wm.cs2rig_map_link = True
wm.cs2rig_map_sky = True
assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
collection = maps.maps_in_scene(scene)[map_name]
assert collection.library is not None, "map was not linked"
library_path = Path(bpy.path.abspath(collection.library.filepath))
library_stamp = (library_path.stat().st_size, library_path.stat().st_mtime)

base_world = scene.world
assert base_world is not None and base_world.library is not None, "map sky did not link"
assert base_world.name == f"CS2 Sky {map_name}", base_world.name
base_env = world_env(base_world)
assert base_env is not None and base_env.image is not None
base_image_name = base_env.image.name
base_width, base_height = base_env.image.size
assert base_width == base_height * 2 and base_width > 0
base_rotation = math.degrees(float(world_mapping(base_world).inputs["Rotation"].default_value[2]))
base_strength = float(world_background(base_world).inputs["Strength"].default_value)
base_light_values = light_values(collection)
base_sun = next(obj for obj in lights_collection(collection).all_objects if obj.type == "LIGHT" and obj.data.type == "SUN")
context.view_layer.update()
base_azimuth, base_elevation = core_maplive.sun_angles_from_z_axis(base_sun_axes(base_sun))
base_sun_energy = float(base_sun.data.energy)
base_sun_ratio = base_sun.data.color[0] / max(base_sun.data.color[2], 1e-5)
print(
    f"LIVEMAPS base sky {base_width}x{base_height} rot {base_rotation:.1f} strength {base_strength:.3f}; "
    f"sun az {base_azimuth:.1f} el {base_elevation:.1f} energy {base_sun.data.energy:.2f}; "
    f"{len(base_light_values)} map lights"
)
# At default state nothing live has been created yet.
assert scene.world is base_world and not excluded(lights_collection(collection))

wm.cs2rig_sun_azimuth = 90.0
wm.cs2rig_sun_elevation = 20.0
wm.cs2rig_sun_strength = 1.5
wm.cs2rig_sun_temperature = 3500.0
wm.cs2rig_sky_strength = 0.8
wm.cs2rig_interior_lights = 2.0
context.view_layer.update()

live_world = scene.world
assert live_world is not None and live_world.library is None, "live sky world is not local"
assert live_world.name == f"CS2 Live Sky {map_name}", live_world.name
live_env = world_env(live_world)
assert live_env is not None and live_env.image is not None
assert live_env.image.library is not None, "packed EXR stopped being library-linked"
assert live_env.image.name == base_image_name
expected_rotation = core_maplive.sky_mapping_z(base_rotation, 90.0)
got_rotation = math.degrees(float(world_mapping(live_world).inputs["Rotation"].default_value[2]))
assert abs(got_rotation - expected_rotation) < 0.05, (got_rotation, expected_rotation)
got_strength = float(world_background(live_world).inputs["Strength"].default_value)
assert abs(got_strength - base_strength * 0.8) < 1e-3, (got_strength, base_strength * 0.8)
assert live_world.node_tree.nodes.get(maplive.SKY_NODE_TINT) is not None, "sky tint node missing"
assert excluded(lights_collection(collection)), "map's own lights were not excluded"

live_coll, live_suns, live_lamps = live_lights_layers()
assert live_coll is not None and len(live_suns) == 1, live_coll
assert len(live_lamps) == len(base_light_values) - 1, (len(live_lamps), len(base_light_values))
assert live_coll.library is None
sun_copy = live_suns[0]
assert sun_copy.library is None and sun_copy.data.library is None
expected_dir = core_maplive.sun_direction(base_azimuth + 90.0, 20.0)
got_dir = base_sun_axes(sun_copy)
dot = sum(a * b for a, b in zip(got_dir, expected_dir))
assert dot > 0.999, (got_dir, expected_dir, dot)
assert abs(sun_copy.data.energy - base_sun.data.energy * 1.5) < 1e-3
assert sun_copy.data.color[0] / max(sun_copy.data.color[2], 1e-5) > base_sun_ratio, "3500 K did not warm the sun"
for lamp in live_lamps:
    source = base_light_values[lamp.name.removesuffix(" Live")]
    assert abs(lamp.data.energy - source[1] * 2.0) < 1e-3, (lamp.name, lamp.data.energy, source[1])
state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
assert abs(state["azimuth"] - 90.0) < 1e-4 and abs(state["kelvin"] - 3500.0) < 1e-4
print(
    f"LIVEMAPS live sun: sky rot {got_rotation:.1f} deg (base {base_rotation:.1f}), strength {got_strength:.3f}; "
    f"1 sun + {len(live_lamps)} lamps cloned; sun energy {sun_copy.data.energy:.2f}"
)

wm.cs2rig_wetness = 0.0
for view_layer in scene.view_layers:
    assert abs(float(view_layer.get("cs2_wetness", 0.0))) < 1e-6
wm.cs2rig_wetness = 0.85
for view_layer in scene.view_layers:
    assert abs(float(view_layer["cs2_wetness"]) - 0.85) < 1e-4, view_layer["cs2_wetness"]
print("LIVEMAPS wetness 0.0 -> 0.85 on view_layer['cs2_wetness']")

assert (library_path.stat().st_size, library_path.stat().st_mtime) == library_stamp, "map library was written to"

# ---------------------------------------------------------------------------
section("save and reopen persistence")
# ---------------------------------------------------------------------------
save_path = out_dir / f"{map_name}_live.blend"
before = {
    "world": scene.world.name,
    "rotation": math.degrees(float(world_mapping(scene.world).inputs["Rotation"].default_value[2])),
    "strength": float(world_background(scene.world).inputs["Strength"].default_value),
    "sun_energy": float(sun_copy.data.energy),
    "sun_color": tuple(sun_copy.data.color[:3]),
    "sliders": (
        wm.cs2rig_sun_azimuth,
        wm.cs2rig_sun_elevation,
        wm.cs2rig_sun_strength,
        wm.cs2rig_sun_temperature,
        wm.cs2rig_sky_strength,
        wm.cs2rig_interior_lights,
        wm.cs2rig_wetness,
    ),
}
bpy.ops.wm.save_as_mainfile(filepath=str(save_path), compress=True)
print("LIVEMAPS saved", save_path, save_path.stat().st_size, "bytes")
bpy.ops.wm.open_mainfile(filepath=str(save_path))
context = bpy.context
scene = context.scene
wm = context.window_manager
collection = maps.maps_in_scene(scene)[map_name]
assert scene.world is not None and scene.world.name == before["world"] and scene.world.library is None
assert world_env(scene.world).image.library is not None, "reopened sky lost its linked EXR"
assert abs(math.degrees(float(world_mapping(scene.world).inputs["Rotation"].default_value[2])) - before["rotation"]) < 0.05
assert abs(float(world_background(scene.world).inputs["Strength"].default_value) - before["strength"]) < 1e-3
assert excluded(lights_collection(collection))
live_coll, live_suns, live_lamps = live_lights_layers()
assert live_coll is not None and len(live_suns) == 1 and len(live_lamps) == len(base_light_values) - 1
sun_copy = live_suns[0]
assert abs(sun_copy.data.energy - before["sun_energy"]) < 1e-3
assert all(abs(a - b) < 1e-4 for a, b in zip(sun_copy.data.color[:3], before["sun_color"]))
restored = (
    wm.cs2rig_sun_azimuth,
    wm.cs2rig_sun_elevation,
    wm.cs2rig_sun_strength,
    wm.cs2rig_sun_temperature,
    wm.cs2rig_sky_strength,
    wm.cs2rig_interior_lights,
    wm.cs2rig_wetness,
)
assert all(abs(a - b) < 1e-3 for a, b in zip(restored, before["sliders"])), (restored, before["sliders"])
assert abs(float(scene.view_layers[0]["cs2_wetness"]) - 0.85) < 1e-4
print("LIVEMAPS reopen restored world, live lights, wetness and WM sliders:", tuple(round(v, 2) for v in restored))

# ---------------------------------------------------------------------------
section("ToD presets and Reset to Default")
# ---------------------------------------------------------------------------
wm.cs2rig_live_preset = "golden"
state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
assert state["preset"] == "golden"
assert abs(state["elevation"] - 12.0) < 1e-4 and abs(float(wm.cs2rig_sun_elevation) - 12.0) < 1e-4
assert abs(float(wm.cs2rig_sun_temperature) - 3200.0) < 1e-3 and abs(float(wm.cs2rig_sky_strength) - 0.7) < 1e-4
assert abs(float(wm.cs2rig_interior_lights) - 1.5) < 1e-4
live_coll, live_suns, live_lamps = live_lights_layers()
sun_copy = live_suns[0]
assert abs(sun_copy.data.energy - base_sun_energy * 1.10) < 1e-3
assert abs(sun_copy.data.angle - math.radians(1.5)) < 1e-4
assert abs(float(world_background(scene.world).inputs["Strength"].default_value) - base_strength * 0.70) < 1e-3
assert abs(math.degrees(float(world_mapping(scene.world).inputs["Rotation"].default_value[2])) - core_maplive.sky_mapping_z(base_rotation, -25.0)) < 0.05
for lamp in live_lamps:
    source = base_light_values[lamp.name.removesuffix(" Live")]
    assert abs(lamp.data.energy - source[1] * 1.5) < 1e-3
print("LIVEMAPS preset golden: el 12, 3200K, sky x0.70, interior x1.5, sun energy", round(sun_copy.data.energy, 3))

wm.cs2rig_live_preset = "overcast"
live_coll, live_suns, live_lamps = live_lights_layers()
sun_copy = live_suns[0]
assert abs(sun_copy.data.energy - base_sun_energy * 0.35) < 1e-3
assert abs(sun_copy.data.angle - math.radians(12.0)) < 1e-4
assert abs(float(wm.cs2rig_sun_strength) - 0.35) < 1e-4
print("LIVEMAPS preset overcast: sun x0.35, angular diameter 12 deg")

wm.cs2rig_live_preset = "night"
state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
live_coll, live_suns, live_lamps = live_lights_layers()
sun_copy = live_suns[0]
assert abs(state["sun_strength"] - 0.12) < 1e-4 and abs(state["kelvin"] - 9000.0) < 1e-3
assert abs(state["sky_strength"] - 0.08) < 1e-4 and abs(state["interior"] - 2.5) < 1e-4
assert abs(sun_copy.data.energy - base_sun_energy * 0.12) < 1e-3
assert abs(sun_copy.data.angle - math.radians(1.2)) < 1e-4
bg_tint = scene.world.node_tree.nodes[maplive.SKY_NODE_TINT]
sky_tint = bg_tint.inputs[[s.identifier for s in bg_tint.inputs].index("B_Color")].default_value
assert sky_tint[2] > sky_tint[0], "night sky tint is not cool"
for lamp in live_lamps:
    source = base_light_values[lamp.name.removesuffix(" Live")]
    assert abs(lamp.data.energy - source[1] * 2.5) < 1e-3
print("LIVEMAPS preset night: sun x0.12, 9000K, sky x0.08, interior x2.5")

wm.cs2rig_live_preset = "default"
assert scene.world is not None and scene.world.library is not None and scene.world.name == f"CS2 Sky {map_name}"
assert not excluded(lights_collection(collection))
assert bpy.data.collections.get(f"{map_name} Live Lights") is None
assert abs(float(wm.cs2rig_sun_azimuth)) < 1e-4 and abs(float(wm.cs2rig_sky_strength) - 1.0) < 1e-4
print("LIVEMAPS preset default returned to the map's linked sky and own lights")

# Leave a dirty state and use the Reset to Default operator.
wm.cs2rig_live_preset = "golden"
assert scene.world.library is None
assert bpy.ops.cs2rig.reset_map_default(name=map_name) == {"FINISHED"}
assert scene.world is not None and scene.world.library is not None and scene.world.name == f"CS2 Sky {map_name}", scene.world
assert bpy.data.worlds.get(f"CS2 Live Sky {map_name}") is None, "live sky world leaked"
assert bpy.data.collections.get(f"{map_name} Live Lights") is None, "live lights collection leaked"
assert not excluded(lights_collection(collection))
stored = json.loads(scene.get(core_maplive.LIVE_STATE_PROP, "{}"))
assert map_name not in stored, stored
assert abs(float(wm.cs2rig_sun_azimuth)) < 1e-4 and abs(float(wm.cs2rig_sky_strength) - 1.0) < 1e-4
assert abs(float(wm.cs2rig_wetness)) < 1e-4
print("LIVEMAPS Reset to Default restored linked sky, own lights, dry wetness and cleared state")

# ---------------------------------------------------------------------------
section("Distance Fog compositor (Cycles + EEVEE)")
# ---------------------------------------------------------------------------
spots = mapnav.cached_spots(context, map_name, collection)
camera_spot = next((spot for spot in spots if spot.kind == "camera"), None)
assert camera_spot is not None, "map has no camera spot to aim the fog check"
expected_fog = maplive.cached_fog(scene, map_name, collection)
assert expected_fog is not None and expected_fog.source == "env_cubemap_fog"
camera = mapnav.snap_camera(context, map_name, camera_spot)
scene.camera = camera
context.view_layer.update()

scene.render.resolution_x = 96
scene.render.resolution_y = 54
scene.render.resolution_percentage = 100
scene.render.film_transparent = False
scene.render.image_settings.file_format = "OPEN_EXR"
scene.render.image_settings.color_mode = "RGB"
scene.render.image_settings.color_depth = "32"
scene.view_settings.view_transform = "Standard"
try:
    scene.view_settings.look = "None"
except TypeError:
    pass


def configure_engine(engine: str) -> None:
    scene.render.engine = engine
    if engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = 4
        scene.cycles.use_denoising = False
        scene.cycles.use_adaptive_sampling = False


def render_pixels(path: Path, engine: str):
    configure_engine(engine)
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = list(image.pixels)
    finally:
        bpy.data.images.remove(image)
    return width, height, pixels


def region_mean(pixels, width, height, y0, y1, x0=0, x1=None):
    x1 = width if x1 is None else x1
    total = [0.0, 0.0, 0.0]
    count = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            base = (y * width + x) * 4
            total[0] += pixels[base]
            total[1] += pixels[base + 1]
            total[2] += pixels[base + 2]
            count += 1
    return tuple(value / max(count, 1) for value in total)


def band_difference(pixels_a, pixels_b, width, y0, y1, x0=0, x1=None):
    x1 = width if x1 is None else x1
    total = 0.0
    directed = 0.0
    count = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            base = (y * width + x) * 4
            for channel in range(3):
                delta = pixels_b[base + channel] - pixels_a[base + channel]
                total += abs(delta)
            count += 1
    return total / max(count * 3, 1)


fog_colors = {}
for engine in ("CYCLES", "BLENDER_EEVEE"):
    label = "cycles" if engine == "CYCLES" else "eevee"
    wm.cs2rig_fog_on = False
    wm.cs2rig_fog_density = 1.0
    assert scene.compositing_node_group is None, "fog off left a compositor group"
    assert not any(view_layer.use_pass_mist or view_layer.use_pass_z for view_layer in scene.view_layers)
    w, h, off = render_pixels(out_dir / f"fog_off_{label}.exr", engine)
    wm.cs2rig_fog_on = True
    state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
    assert state["fog_on"] is True and state.get("_fog_loaded") is True
    assert abs(state["fog_start"] - expected_fog.start) < 0.02, state["fog_start"]
    assert abs(state["fog_end"] - expected_fog.end) < 0.1, state["fog_end"]
    assert abs(state["fog_max_opacity"] - expected_fog.max_opacity) < 1e-4
    assert abs(state["fog_falloff"] - expected_fog.falloff) < 1e-4
    if engine == "CYCLES":
        fog_cache = Path(session.get().cache.map_dir(map_name)) / core_maplive.FOG_CACHE_NAME
        assert fog_cache.is_file(), f"fog cache missing: {fog_cache}"
        fog_data = json.loads(fog_cache.read_text(encoding="utf-8"))
        assert fog_data["fog"]["source"] == expected_fog.source
        assert abs(fog_data["fog"]["start"] - expected_fog.start) < 0.02
        assert abs(fog_data["fog"]["end"] - expected_fog.end) < 0.1
        group = scene.compositing_node_group
        assert group is not None and group.name == f"{maplive.LIVE_FOG_GROUP_PREFIX}{map_name}", group
        assert group.bl_idname == "CompositorNodeTree"
        tagged = [node for node in group.nodes if node.get(maplive.LIVE_FOG_NODE_PROP) == map_name]
        names = {node.name for node in tagged}
        assert {
            maplive.FOG_NODE_RL,
            maplive.FOG_NODE_SKY_MASK,
            maplive.FOG_NODE_MIST_CLAMPED,
            maplive.FOG_NODE_MIST_SHAPED,
            maplive.FOG_NODE_DENSITY,
            maplive.FOG_NODE_OPACITY,
            maplive.FOG_NODE_FACTOR,
            maplive.FOG_NODE_COLOR,
            maplive.FOG_NODE_MIX,
        } <= names, names
        sky_mask = group.nodes[maplive.FOG_NODE_SKY_MASK]
        assert sky_mask.operation == "LESS_THAN"
        assert sky_mask.inputs[0].links and sky_mask.inputs[0].links[0].from_socket.name == "Depth"
        assert 1.0e4 < float(sky_mask.inputs[1].default_value) <= 1.0e8
        assert group.nodes[maplive.FOG_NODE_MIST_CLAMPED].clamp is True
        assert group.nodes[maplive.FOG_NODE_MIST_SHAPED].operation == "POWER"
        assert abs(float(group.nodes[maplive.FOG_NODE_MIST_SHAPED].inputs[1].default_value) - expected_fog.falloff) < 1e-4
        assert abs(float(group.nodes[maplive.FOG_NODE_OPACITY].inputs[1].default_value) - expected_fog.max_opacity) < 1e-4
        assert group.nodes[maplive.FOG_NODE_FACTOR].use_clamp is True
        mix = group.nodes[maplive.FOG_NODE_MIX]
        assert mix.data_type == "RGBA" and mix.blend_type == "MIX"
        assert group.nodes[maplive.FOG_NODE_COLOR].type == "RGB"
        world = scene.world
        assert abs(world.mist_settings.start - expected_fog.start) < 0.02
        assert abs(world.mist_settings.depth - (expected_fog.end - expected_fog.start)) < 0.1
        assert world.mist_settings.falloff == "LINEAR"
        for view_layer in scene.view_layers:
            assert view_layer.use_pass_mist and view_layer.use_pass_z
        fog_colors = tuple(state["fog_color"])
        print(
            f"LIVEMAPS fog graph: {len(tagged)} tagged nodes in {group.name}; mist start "
            f"{world.mist_settings.start:.2f}, depth {world.mist_settings.depth:.1f}; fog color "
            f"{tuple(round(v, 3) for v in fog_colors)}"
        )
    w, h, on = render_pixels(out_dir / f"fog_on_{label}.exr", engine)
    # The HDR sky band (top of frame) must be untouched by fog.
    sky_off = region_mean(off, w, h, int(h * 0.78), h)
    sky_on = region_mean(on, w, h, int(h * 0.78), h)
    sky_delta = max(abs(a - b) for a, b in zip(sky_off, sky_on))
    assert sky_delta < 1.5e-3, (engine, sky_off, sky_on, sky_delta)
    # Mid-distance geometry blends toward the fog colour.
    diff = band_difference(off, on, w, int(h * 0.20), int(h * 0.75))
    assert diff > 1.5e-3, (engine, diff)
    # Fog density increases the change further.
    wm.cs2rig_fog_density = 2.5
    w, h, dense = render_pixels(out_dir / f"fog_dense_{label}.exr", engine)
    dense_diff = band_difference(off, dense, w, int(h * 0.20), int(h * 0.75))
    assert dense_diff > diff, (engine, diff, dense_diff)
    print(
        f"LIVEMAPS fog {label}: sky band delta {sky_delta:.6f}, geometry band delta {diff:.4f} "
        f"(density 2.5: {dense_diff:.4f})"
    )

# Fog off removes the compositor, passes and group.
wm.cs2rig_fog_density = 1.0
wm.cs2rig_fog_on = False
assert scene.compositing_node_group is None
assert bpy.data.node_groups.get(f"{maplive.LIVE_FOG_GROUP_PREFIX}{map_name}") is None
assert not any(view_layer.use_pass_mist or view_layer.use_pass_z for view_layer in scene.view_layers)
print("LIVEMAPS fog off removed compositor group and render passes")

# ---------------------------------------------------------------------------
section("crop + Live Lights non-doubling")
# ---------------------------------------------------------------------------
bombsite = next((spot for spot in spots if spot.kind == "bombsite"), spots[0])
wm.cs2rig_sun_azimuth = 55.0
wm.cs2rig_sun_strength = 1.4
assert bpy.data.collections.get(f"{map_name} Live Lights") is not None
crop_state = mapcrop.crop_map(context, map_name, bombsite, 25.0)
context.view_layer.update()
crop_lights = mapcrop.crop_lights_collection(scene, map_name)
assert crop_lights is not None and len(crop_lights.objects) > 0
live_coll, live_suns, live_lamps = live_lights_layers()
assert live_coll is not None, "live lights disappeared after crop"
crop_names = sorted(obj.name for obj in crop_lights.objects if obj.type == "LIGHT")
live_sources = json.loads(live_coll[maplive.LIVE_SOURCES_PROP])
assert live_sources[0] == "crop", live_sources
assert sorted(live_sources[1]) == crop_names, (live_sources[1], crop_names)
assert crop_lights.hide_viewport and crop_lights.hide_render, "crop lights were left visible under Live Lights"
assert not live_coll.hide_viewport, "Live Lights were hidden"
assert excluded(lights_collection(collection)), "map's own lights came back"
visible_suns = [
    obj
    for obj in bpy.data.objects
    if obj.type == "LIGHT" and obj.data is not None and obj.data.type == "SUN" and obj.visible_get()
]
assert len(visible_suns) == 1 and visible_suns[0] in live_suns, (
    "expected exactly one visible sun (Live Lights), got",
    [obj.name for obj in visible_suns],
)
assert maps.map_lights_visible(collection)
assert maps.show_map_lights(collection, False)
assert live_coll.hide_viewport and crop_lights.hide_viewport
assert maps.show_map_lights(collection, True)
assert not live_coll.hide_viewport and crop_lights.hide_viewport
print(
    f"LIVEMAPS crop {crop_state.status_line()}: Live Lights cloned {len(crop_names)} crop lights; "
    "crop lights stay hidden; 1 sun visible"
)

assert bpy.ops.cs2rig.reset_map_default(name=map_name) == {"FINISHED"}
assert bpy.data.collections.get(f"{map_name} Live Lights") is None
assert crop_lights.hide_viewport is False and crop_lights.hide_render is False, "crop lights not restored"
assert maps.map_lights_visible(collection)
assert bpy.ops.cs2rig.reset_map_crop(name=map_name) == {"FINISHED"}
assert mapcrop.crop_state(context, map_name) is None
assert not excluded(lights_collection(collection)), "map's own lights stayed excluded after reset crop"
print("LIVEMAPS Reset to Default restored crop lights; Reset Crop restored whole map")

# ---------------------------------------------------------------------------
section("animated props + 2.0x NLA speed on de_mirage")
# ---------------------------------------------------------------------------
if map_name == "de_mirage":
    maps.remove_map(scene, map_name)
    current_name = None
else:
    maps.remove_map(scene, map_name)
    current_name = "de_mirage"
assert not maps.maps_in_scene(scene)
assert scene.get(core_maplive.LIVE_STATE_PROP) is None
assert bpy.data.worlds.get(f"CS2 Live Sky {map_name}") is None
assert bpy.data.node_groups.get(f"{maplive.LIVE_FOG_GROUP_PREFIX}{map_name}") is None
print("LIVEMAPS removed", map_name, "cleanly:", len(bpy.data.objects), "objects remain")

wm.cs2rig_map = "de_mirage"
wm.cs2rig_map_link = True
wm.cs2rig_map_sky = True
assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
mirage = maps.maps_in_scene(scene)["de_mirage"]
assert mirage.library is not None
assert maplive.has_wetness(mirage), "de_mirage is not a v4 wetness build"
assert maplive.has_animated_props(mirage), "de_mirage has no animated props"
animated = next(
    child for child in mirage.children_recursive if core_maplive.is_animated_collection(child)
)
armatures = [obj for obj in animated.all_objects if obj.type == "ARMATURE"]
assert len(armatures) == 4, [obj.name for obj in armatures]
fan = next(obj for obj in armatures if "fan" in str(obj.get(maplive.PROP_MODEL_PROP, "")).lower())
assert fan.data is not None
assert not excluded(animated), "animated collection hidden at default"
assert bpy.data.collections.get("de_mirage Live Props") is None


def bone_world_quat(armature, bone_name: str, frame: int):
    scene.frame_set(frame)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = armature.evaluated_get(depsgraph)
    pose_bone = evaluated.pose.bones.get(bone_name)
    assert pose_bone is not None, (bone_name, [b.name for b in evaluated.pose.bones])
    location, rotation, _scale = evaluated.matrix_world.decompose()
    return tuple(rotation), tuple(pose_bone.matrix.to_quaternion())


def mesh_world_vertices(obj, frame: int):
    scene.frame_set(frame)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        return [evaluated.matrix_world @ vertex.co for vertex in mesh.vertices]
    finally:
        evaluated.to_mesh_clear()


def max_point_delta(a, b) -> float:
    assert len(a) == len(b), (len(a), len(b))
    return max(((p - q).length for p, q in zip(a, b)), default=0.0)


fan_action = fan.animation_data.action if fan.animation_data else None
assert fan_action is not None
action_start = float(fan_action.frame_range[0])
fan_mesh = next(child for child in fan.children_recursive if child.type == "MESH")


def expected_base_frame(timeline_frame: float) -> int:
    return int(round(action_start + (timeline_frame - action_start) * 2.0))


base_q1 = bone_world_quat(fan, "fan", 1)
base_q12 = bone_world_quat(fan, "fan", 12)
base_q_speed1 = bone_world_quat(fan, "fan", expected_base_frame(1))
base_q_speed12 = bone_world_quat(fan, "fan", expected_base_frame(12))
base_q_speed16 = bone_world_quat(fan, "fan", expected_base_frame(16))
base_mesh_speed1 = mesh_world_vertices(fan_mesh, expected_base_frame(1))
base_mesh_speed12 = mesh_world_vertices(fan_mesh, expected_base_frame(12))
base_mesh_speed16 = mesh_world_vertices(fan_mesh, expected_base_frame(16))
assert quat_angle(base_q1[1], base_q12[1]) > 0.15, (base_q1, base_q12)
assert max_point_delta(base_mesh_speed1, base_mesh_speed16) > 0.1, "real fan mesh is not skinned to its animated bones"
print(
    "LIVEMAPS de_mirage fan frame 1 -> 12 rotates",
    round(math.degrees(quat_angle(base_q1[1], base_q12[1])), 1),
    "deg (default speed)",
)

# Pause animated props.
wm.cs2rig_props_on = False
assert excluded(animated), "Animated Props off did not exclude <map>_animated"
assert bpy.data.collections.get("de_mirage Live Props") is None
assert json.loads(scene[core_maplive.LIVE_STATE_PROP])["de_mirage"]["props_on"] is False
wm.cs2rig_props_on = True
assert not excluded(animated), "Animated Props on did not restore <map>_animated"
print("LIVEMAPS Animated Props pause/resume toggles <map>_animated exclude")

# 2.0x NLA speed.
wm.cs2rig_props_on = True
wm.cs2rig_props_speed = 2.0
live_props = bpy.data.collections.get("de_mirage Live Props")
assert live_props is not None and live_props.library is None, "Live Props collection missing"
assert excluded(animated), "original animated collection not excluded while Live Props active"
assert json.loads(scene[core_maplive.LIVE_STATE_PROP])["de_mirage"]["props_speed"] == 2.0
live_arms = [obj for obj in live_props.objects if obj.type == "ARMATURE"]
live_meshes = [obj for obj in live_props.objects if obj.type == "MESH"]
assert len(live_arms) == len(armatures), (len(live_arms), len(armatures))
assert len(live_meshes) >= len(armatures), (len(live_meshes), len(armatures))
for arm in live_arms:
    assert arm.library is None and arm.data.library is not None, "Live Props armature is not a local copy"
    ad = arm.animation_data
    assert ad is not None and ad.action is None, "NLA copy still has an active action"
    strips = [strip for track in ad.nla_tracks for strip in track.strips]
    assert len(strips) == 1, strips
    strip = strips[0]
    assert abs(strip.scale - 0.5) < 1e-6, strip.scale
    assert strip.action_slot is not None and strip.action_slot.target_id_type == "OBJECT"
    assert strip.repeat >= 100.0
for obj in live_meshes:
    assert obj.library is None and obj.data.library is not None and obj.parent is not None
    assert obj.parent.type == "ARMATURE"
live_fan = next(obj for obj in live_arms if obj.get(maplive.LIVE_SOURCE_ARM_PROP) == fan.name)
live_q1 = bone_world_quat(live_fan, "fan", 1)
live_q12 = bone_world_quat(live_fan, "fan", 12)
live_q16 = bone_world_quat(live_fan, "fan", 16)
assert quat_angle(live_q1[1], base_q_speed1[1]) < 0.02, (live_q1, base_q_speed1)
assert quat_angle(live_q12[1], base_q_speed12[1]) < 0.02, (live_q12, base_q_speed12)
assert quat_angle(live_q16[1], base_q_speed16[1]) < 0.02, (live_q16, base_q_speed16)
assert quat_angle(live_q1[1], live_q12[1]) > 0.15
live_fan_mesh = next(obj for obj in live_props.objects if obj.type == "MESH" and obj.parent == live_fan)
live_mesh_1 = mesh_world_vertices(live_fan_mesh, 1)
live_mesh_12 = mesh_world_vertices(live_fan_mesh, 12)
live_mesh_16 = mesh_world_vertices(live_fan_mesh, 16)
assert max_point_delta(live_mesh_1, base_mesh_speed1) < 0.03, "Live Props mesh does not follow its armature at frame 1"
assert max_point_delta(live_mesh_12, base_mesh_speed12) < 0.03, "Live Props mesh does not follow its armature at frame 12"
assert max_point_delta(live_mesh_16, base_mesh_speed16) < 0.03, "Live Props mesh does not match 2.0x speed at frame 16"
assert max_point_delta(live_mesh_1, live_mesh_12) > 0.2, "Live Props fan blades did not move"
print(
    "LIVEMAPS NLA 2.0x: frame 16 pose matches default frame",
    expected_base_frame(16),
    "(delta",
    round(math.degrees(quat_angle(live_q16[1], base_q_speed16[1])), 3),
    "deg); 4 armatures +",
    len(live_meshes),
    "meshes copied locally",
)

# Save + reopen keeps the local NLA copy, its mesh deformation and the speed sliders.
fan_name = fan.name
props_save = out_dir / "de_mirage_live_props.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(props_save), compress=True)
bpy.ops.wm.open_mainfile(filepath=str(props_save))
context = bpy.context
scene = context.scene
wm = context.window_manager
mirage = maps.maps_in_scene(scene)["de_mirage"]
animated = next(
    child for child in mirage.children_recursive if core_maplive.is_animated_collection(child)
)
live_props = bpy.data.collections.get("de_mirage Live Props")
assert live_props is not None and live_props.library is None, "Live Props did not reopen"
assert excluded(animated), "reopened original animated collection is not excluded"
assert bool(wm.cs2rig_props_on) is True and abs(float(wm.cs2rig_props_speed) - 2.0) < 1e-4, (
    wm.cs2rig_props_on,
    wm.cs2rig_props_speed,
)
reopened_fan = next(
    obj
    for obj in live_props.objects
    if obj.type == "ARMATURE" and obj.get(maplive.LIVE_SOURCE_ARM_PROP) == fan_name
)
reopened_mesh = next(
    obj for obj in live_props.objects if obj.type == "MESH" and obj.parent == reopened_fan
)
assert max_point_delta(mesh_world_vertices(reopened_mesh, 16), base_mesh_speed16) < 0.03, (
    "reopened Live Props NLA mesh does not match 2.0x speed at frame 16"
)
print("LIVEMAPS reopened speed 2.0x: Live Props, NLA deformation and WM prop sliders persisted")

wm.cs2rig_props_speed = 1.0
assert bpy.data.collections.get("de_mirage Live Props") is None, "Live Props not removed at 1.0x"
assert not excluded(animated), "original animated collection not restored at 1.0x"
print("LIVEMAPS NLA speed back to 1.0x removed Live Props and restored <map>_animated")

# ---------------------------------------------------------------------------
section("Map Environment Only (cold, timed < 10 s)")
# ---------------------------------------------------------------------------
maps.remove_map(scene, "de_mirage")
assert not maps.maps_in_scene(scene)
assert scene.get(core_maplive.LIVE_STATE_PROP) is None

env_name = map_name
current = session.get()
env_dir = Path(current.cache.map_dir(env_name)) / "env"
shutil.rmtree(env_dir, ignore_errors=True)
wm.cs2rig_map = env_name
started = time.perf_counter()
assert bpy.ops.cs2rig.add_map_environment() == {"FINISHED"}
elapsed = time.perf_counter() - started
print(f"LIVEMAPS Environment-Only cold add of {env_name}: {elapsed:.2f} s")
assert elapsed < 10.0, f"Environment-Only took {elapsed:.2f} s (budget 10 s)"
assert elapsed < 8.0, f"Environment-Only took {elapsed:.2f} s (cold target 8 s)"

top = maps.maps_in_scene(scene)[env_name]
assert maps.is_environment_only(top) and top.get(core_maplive.ENV_ONLY_PROP) is True
assert not [obj for obj in top.all_objects if obj.type in {"MESH", "ARMATURE", "CURVE", "SURFACE"}], "env-only has geometry"
env_lights = lights_collection(top)
assert env_lights is not None and len(env_lights.objects) >= 20
assert int(top.get("cs2rig_light_count", 0)) == len(env_lights.objects)
assert sum(1 for obj in env_lights.objects if obj.data.type == "SUN") == 1
assert all(obj.library is None and obj.data.library is None for obj in env_lights.objects)
env_world = scene.world
assert env_world is not None and env_world.library is None
assert env_world.get(MAP_NAME_PROP) == env_name and env_world.get("cs2rig_world_kind", "sky") == "sky"
env_image = world_env(env_world).image
assert env_image is not None and env_image.packed_file is not None
width, height = env_image.size
assert width == height * 2 and width > 0
probes = maps.probe_worlds(top)
assert len(probes) == 4, len(probes)
for probe in probes:
    probe_world = bpy.data.worlds.get(str(probe["world"]))
    assert probe_world is not None and probe_world.library is None
    assert probe_world.get("cs2rig_world_kind") == "probe"
    probe_image = world_env(probe_world).image
    assert probe_image is not None and probe_image.packed_file is not None
    pw, ph = probe_image.size
    assert pw == ph * 2 and pw > 0
env_spots = mapnav.spots_in_scene(context).get(env_name, [])
assert len(env_spots) >= 20, len(env_spots)
assert json.loads(top[core_maplive.FOG_PROP])["source"] == "env_cubemap_fog"
fog_cache = Path(current.cache.map_dir(env_name)) / core_maplive.FOG_CACHE_NAME
assert fog_cache.is_file()
assert (Path(current.cache.map_dir(env_name)) / "spots.json").is_file()
print(
    f"LIVEMAPS env-only content: {len(env_lights.objects)} lights, {len(probes)} probes, "
    f"{len(env_spots)} spots, sky {width}x{height}, 0 geometry objects"
)

# Teleport to a map location (no floor geometry: authored height is used).
bombsite = next((spot for spot in env_spots if spot.kind == "bombsite"), env_spots[0])
wm.cs2rig_map_spot = f"{env_name}|{bombsite.key}"
camera_data = bpy.data.cameras.new("Env Check Camera")
camera = bpy.data.objects.new("Env Check Camera", camera_data)
scene.collection.objects.link(camera)
bpy.context.view_layer.objects.active = camera
camera.select_set(True)
assert bpy.ops.cs2rig.teleport_to_spot(target="camera") == {"FINISHED"}
expected = nav_core.blender_position(bombsite.origin)
expected_camera = (expected[0], expected[1], expected[2] + mapnav.EYE_HEIGHT)
context.view_layer.update()
assert (camera.matrix_world.translation - Vector(expected_camera)).length < 0.01, (
    tuple(camera.matrix_world.translation), expected_camera
)
print("LIVEMAPS env-only teleport to", bombsite.label, "at", tuple(round(v, 2) for v in expected_camera))

# Cropping an env-only map is rejected cleanly.
try:
    mapcrop.crop_map(context, env_name, bombsite, 25.0)
except RuntimeError as exc:
    assert "environment-only" in str(exc).lower(), exc
else:
    raise AssertionError("cropping an environment-only map did not raise")
print("LIVEMAPS crop rejects environment-only map cleanly")

# Apply one of the four indoor cubemaps, then return to the map's own sky.
first_probe = probes[0]
wm.cs2rig_map_probe = f"{env_name}|{int(first_probe['index'])}"
assert bpy.ops.cs2rig.apply_map_probes(name=env_name) == {"FINISHED"}
probe_world = scene.world
assert probe_world is not None and probe_world.get("cs2rig_world_kind") == "probe"
assert int(probe_world.get("cs2rig_probe_index", -1)) == int(first_probe["index"])
assert mapnav.spots_in_scene(context).get(env_name)
assert bpy.ops.cs2rig.apply_map_sky(name=env_name) == {"FINISHED"}
assert scene.world is not None and scene.world.get("cs2rig_world_kind", "sky") == "sky"
assert scene.world.get(MAP_NAME_PROP) == env_name
print("LIVEMAPS env-only cubemap probe applied:", first_probe["label"], "; own sky restored")

# Live controls work on the env-only map too.
wm.cs2rig_live_preset = "golden"
wm.cs2rig_fog_on = True
assert scene.world.name == f"CS2 Live Sky {env_name}"
assert scene.compositing_node_group is not None
assert abs(float(wm.cs2rig_sun_elevation) - 12.0) < 1e-4
assert bpy.ops.cs2rig.reset_map_default(name=env_name) == {"FINISHED"}
assert scene.world.name == f"CS2 Sky {env_name}" and scene.world.library is None
assert scene.compositing_node_group is None
print("LIVEMAPS env-only live preset + fog and Reset to Default work")

# Per-lamp mute/solo/dim also works on Map Environment Only.
env_lamp_names = maplive.map_lamp_names(scene, env_name)
assert len(env_lamp_names) >= 2, env_lamp_names
env_lamp_0 = env_lamp_names[0]
assert maplive.toggle_lamp_mute(scene, env_name, env_lamp_0, context=context) is True
assert bpy.data.collections.get(f"{env_name} Live Lights") is not None
assert maplive.is_lamp_muted(scene, env_name, env_lamp_0) is True
assert maplive.unmute_all_lamps(scene, env_name) == 1
assert bpy.data.collections.get(f"{env_name} Live Lights") is None
print("LIVEMAPS env-only per-lamp mute and unmute_all_lamps work cleanly")

assert bpy.ops.cs2rig.remove_map(name=env_name) == {"FINISHED"}
assert not maps.maps_in_scene(scene), "map still in scene"
assert not [c for c in bpy.data.collections if c.get(MAP_NAME_PROP) == env_name]
assert not [c for c in bpy.data.collections if c.get(maplive.LIVE_MAP_PROP)]
assert not [w for w in bpy.data.worlds if w.get(MAP_NAME_PROP) == env_name], [
    w.name for w in bpy.data.worlds if w.get(MAP_NAME_PROP) == env_name
]
assert not [
    img
    for img in bpy.data.images
    if img.library is None and (img.name == f"CS2 Sky {env_name}" or img.name.startswith(f"CS2 Probe {env_name} "))
], "env-only packed images leaked"
assert bpy.data.node_groups.get(f"{maplive.LIVE_FOG_GROUP_PREFIX}{env_name}") is None
assert scene.get(core_maplive.LIVE_STATE_PROP) is None
assert scene.world is None
print("LIVEMAPS env-only remove_map left no collections, worlds, images, fog or state")

# ---------------------------------------------------------------------------
section("Per-Lamp Mute, Solo, Dim, Selection & Cycles Render")
# ---------------------------------------------------------------------------
wm.cs2rig_map = map_name
wm.cs2rig_map_link = True
wm.cs2rig_map_sky = True
assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
collection = maps.maps_in_scene(scene)[map_name]
assert collection.library is not None
lamp_lib_path = Path(bpy.path.abspath(collection.library.filepath))
lamp_lib_stamp = (lamp_lib_path.stat().st_size, lamp_lib_path.stat().st_mtime)

lamp_names = maplive.map_lamp_names(scene, map_name)
assert len(lamp_names) >= 2, f"expected >=2 lamps on {map_name}, got {lamp_names}"
assert maplive.lamp_summary(scene, map_name) == (len(lamp_names), 0, "")
assert bpy.data.collections.get(f"{map_name} Live Lights") is None

# selected_map_lamp resolves linked _lights objects and rejects SUN + Studio lights.
src_lights_coll = lights_collection(collection)
src_lamps = [o for o in src_lights_coll.all_objects if o.type == "LIGHT" and o.data and o.data.type != "SUN"]
src_sun = next(o for o in src_lights_coll.all_objects if o.type == "LIGHT" and o.data and o.data.type == "SUN")
assert len(src_lamps) >= 2
# Pick two lamps with non-zero base energy for meaningful energy assertions.
src_lamps_sorted = sorted(src_lamps, key=lambda o: float(o.data.energy), reverse=True)
lamp_a_obj = src_lamps_sorted[0]
lamp_b_obj = src_lamps_sorted[1]
lamp_a = core_maplive.canonical_lamp_name(lamp_a_obj.name)
lamp_b = core_maplive.canonical_lamp_name(lamp_b_obj.name)
lamp_a_base = float(lamp_a_obj.data.energy)
lamp_b_base = float(lamp_b_obj.data.energy)
assert lamp_a_base > 0.0 and lamp_b_base > 0.0

context.view_layer.objects.active = lamp_a_obj
sel_linked = maplive.selected_map_lamp(context, scene)
assert sel_linked is not None and sel_linked[0] == map_name and sel_linked[1] == lamp_a and sel_linked[2] == lamp_a_obj

context.view_layer.objects.active = src_sun
assert maplive.selected_map_lamp(context, scene) is None, "SUN should not be treated as a map lamp"

studio_light_data = bpy.data.lights.new("Studio Test Light", type="POINT")
studio_light = bpy.data.objects.new("Studio Test Light", studio_light_data)
scene.collection.objects.link(studio_light)
context.view_layer.objects.active = studio_light
assert maplive.selected_map_lamp(context, scene) is None, "Studio light should not be treated as a map lamp"
bpy.data.objects.remove(studio_light, do_unlink=True)
bpy.data.lights.remove(studio_light_data)

# 1. Mute lamp_a on default linked map -> auto-materializes Live Lights!
context.view_layer.objects.active = lamp_a_obj
assert maplive.toggle_lamp_mute(scene, map_name, lamp_a, context=context) is True
assert maplive.is_lamp_muted(scene, map_name, lamp_a) is True
assert maplive.lamp_summary(scene, map_name) == (len(lamp_names), 1, "")
assert excluded(src_lights_coll), "original lights should be excluded after muting a lamp"
live_coll, live_suns, live_lamps = live_lights_layers()
assert live_coll is not None and len(live_lamps) == len(src_lamps)
live_by_canon = {
    str(o.get(core_maplive.LIVE_LAMP_SOURCE_PROP)): o for o in live_lamps
}
assert lamp_a in live_by_canon and lamp_b in live_by_canon
assert live_by_canon[lamp_a].data.energy == 0.0
assert live_by_canon[lamp_a].hide_render is True
assert live_by_canon[lamp_a].hide_viewport is False
assert abs(live_by_canon[lamp_b].data.energy - lamp_b_base) < 1e-3
assert live_by_canon[lamp_b].hide_render is False
# Selection seamlessly moved to the local live copy, and selected_map_lamp resolves it.
assert context.view_layer.objects.active == live_by_canon[lamp_a]
sel_live = maplive.selected_map_lamp(context, scene)
assert sel_live is not None and sel_live[0] == map_name and sel_live[1] == lamp_a and sel_live[2] == live_by_canon[lamp_a]
assert (lamp_lib_path.stat().st_size, lamp_lib_path.stat().st_mtime) == lamp_lib_stamp, "linked library touched!"
print(f"LIVEMAPS per-lamp mute: {lamp_a} muted (energy=0, hide_render=True, hide_viewport=False)")

# 2. Solo lamp_a (overrides its mute!) -> lamp_a lit, all others silenced.
assert maplive.set_lamp_solo(scene, map_name, lamp_a, context=context) == lamp_a
assert maplive.solo_lamp(scene, map_name) == lamp_a
assert abs(live_by_canon[lamp_a].data.energy - lamp_a_base) < 1e-3
assert live_by_canon[lamp_a].hide_render is False
for cname, lobj in live_by_canon.items():
    if cname != lamp_a:
        assert lobj.data.energy == 0.0 and lobj.hide_render is True
# Toggle solo off -> returns to previous muted state on lamp_a.
assert maplive.set_lamp_solo(scene, map_name, lamp_a, context=context) == ""
assert maplive.solo_lamp(scene, map_name) == ""
assert live_by_canon[lamp_a].data.energy == 0.0 and live_by_canon[lamp_a].hide_render is True
assert abs(live_by_canon[lamp_b].data.energy - lamp_b_base) < 1e-3 and live_by_canon[lamp_b].hide_render is False
print(f"LIVEMAPS per-lamp solo: {lamp_a} soloed then un-soloed cleanly")

# 3. Per-lamp dim & boost + ToD preset preservation.
assert abs(maplive.set_lamp_scale(scene, map_name, lamp_b, 0.25, context=context) - 0.25) < 1e-4
assert abs(maplive.lamp_scale(scene, map_name, lamp_b) - 0.25) < 1e-4
assert abs(live_by_canon[lamp_b].data.energy - lamp_b_base * 0.25) < 1e-3
assert abs(maplive.set_lamp_scale(scene, map_name, lamp_b, 2.0, context=context) - 2.0) < 1e-4
assert abs(live_by_canon[lamp_b].data.energy - lamp_b_base * 2.0) < 1e-3
wm.cs2rig_live_preset = "night"
live_coll, live_suns, live_lamps = live_lights_layers()
live_by_canon = {str(o.get(core_maplive.LIVE_LAMP_SOURCE_PROP)): o for o in live_lamps}
assert maplive.is_lamp_muted(scene, map_name, lamp_a) is True
assert abs(maplive.lamp_scale(scene, map_name, lamp_b) - 2.0) < 1e-4
assert live_by_canon[lamp_a].data.energy == 0.0
assert abs(live_by_canon[lamp_b].data.energy - lamp_b_base * 2.5 * 2.0) < 1e-2
print(f"LIVEMAPS per-lamp dim/boost: {lamp_b} x2.0 preserved across Night preset (interior x2.5)")

# 4. Save + reopen preserves muted/soloed/dimmed state.
lamp_save = out_dir / f"{map_name}_lamps.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(lamp_save), compress=True)
bpy.ops.wm.open_mainfile(filepath=str(lamp_save))
context = bpy.context
scene = context.scene
wm = context.window_manager
assert maplive.is_lamp_muted(scene, map_name, lamp_a) is True
assert abs(maplive.lamp_scale(scene, map_name, lamp_b) - 2.0) < 1e-4
live_coll, live_suns, live_lamps = live_lights_layers()
live_by_canon = {str(o.get(core_maplive.LIVE_LAMP_SOURCE_PROP)): o for o in live_lamps}
assert live_by_canon[lamp_a].data.energy == 0.0 and live_by_canon[lamp_a].hide_render is True
assert abs(live_by_canon[lamp_b].data.energy - lamp_b_base * 2.5 * 2.0) < 1e-2
print("LIVEMAPS save + reopen preserved muted & dimmed lamp overrides")

# 5. 2-frame Cycles comparison render proving visible lighting difference!
render_lamps_dir = Path(r"D:\cs2-rigs-scratch\v0110-overnight\renders_lamps")
render_lamps_dir.mkdir(parents=True, exist_ok=True)
# Aim camera at the area illuminated by lamp_a under Night preset (interior lamps dominate).
lamp_a_loc = live_by_canon[lamp_a].matrix_world.translation.copy()
cam_data = bpy.data.cameras.new("Lamp Check Camera")
cam_obj = bpy.data.objects.new("Lamp Check Camera", cam_data)
scene.collection.objects.link(cam_obj)
cam_obj.location = lamp_a_loc + Vector((3.5, -3.5, -0.5))
direction = (lamp_a_loc - Vector((0.0, 0.0, 1.0))) - cam_obj.location
cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
scene.camera = cam_obj
scene.render.resolution_x = 160
scene.render.resolution_y = 90
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.color_mode = "RGB"
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 8
scene.cycles.use_denoising = False
scene.cycles.use_adaptive_sampling = False

# Frame 1: all lamps on (unmute_all_lamps while keeping Night preset).
cleared = maplive.unmute_all_lamps(scene, map_name)
assert cleared >= 2, cleared
default_png = render_lamps_dir / "default_lamps.png"
scene.render.filepath = str(default_png)
bpy.ops.render.render(write_still=True)

# Frame 2: mute lamp_a and solo lamp_b (silencing lamp_a completely).
maplive.toggle_lamp_mute(scene, map_name, lamp_a)
maplive.set_lamp_solo(scene, map_name, lamp_b)
solo_png = render_lamps_dir / "lamp_solo_muted.png"
scene.render.filepath = str(solo_png)
bpy.ops.render.render(write_still=True)

img_a = bpy.data.images.load(str(default_png), check_existing=False)
img_b = bpy.data.images.load(str(solo_png), check_existing=False)
try:
    pix_a = list(img_a.pixels)
    pix_b = list(img_b.pixels)
    mean_diff = sum(abs(a - b) for a, b in zip(pix_a, pix_b)) / max(len(pix_a), 1)
finally:
    bpy.data.images.remove(img_a)
    bpy.data.images.remove(img_b)
bpy.data.objects.remove(cam_obj, do_unlink=True)
bpy.data.cameras.remove(cam_data)
assert mean_diff > 1e-4, f"renders did not visibly differ (mean_diff={mean_diff})"
print(f"LIVEMAPS Cycles 2-frame lamp render diff: {mean_diff:.5f} ({default_png} vs {solo_png})")

# 6. unmute_all_lamps + reset_map_default + remove_map leave 0 orphans!
assert maplive.unmute_all_lamps(scene, map_name) >= 2
assert bpy.ops.cs2rig.reset_map_default(name=map_name) == {"FINISHED"}
assert bpy.data.collections.get(f"{map_name} Live Lights") is None
assert maplive.lamp_summary(scene, map_name) == (len(lamp_names), 0, "")
assert bpy.ops.cs2rig.remove_map(name=map_name) == {"FINISHED"}
assert not maps.maps_in_scene(scene)
assert not [c for c in bpy.data.collections if c.get(maplive.LIVE_MAP_PROP)]
assert not [o for o in bpy.data.objects if o.get(maplive.LIVE_MAP_PROP)]
assert scene.get(core_maplive.LIVE_STATE_PROP) is None
print("LIVEMAPS per-lamp reset + remove_map left 0 orphans")

print("\nLIVEMAPS CHECK OK")
