"""Crop a real built map, check it end to end, and report the numbers.

    blender --background --factory-startup --python tools/mapcrop_check.py -- <out_dir> [map] [radius]

Checks, on a playable CS2 map from the local build cache:

- a linked map and an appended copy both crop, with a large drop in the
  objects, triangles and lights the view layer evaluates;
- the map's own HDR sky and its sun are still there, and an agent teleported
  to the cropped site stands on its floor;
- Reset Crop restores every object, face and light exactly;
- a saved crop reopens with its state and still resets;
- removing a cropped map leaves nothing behind.
"""

import sys
import time
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import mapcrop, mapnav, maps, session  # noqa: E402
from cs2_rigs.core import mapcrop as crop_core  # noqa: E402
from cs2_rigs.core import mapnav as nav_core  # noqa: E402
from cs2_rigs.map_build import MAP_NAME_PROP  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
out_dir = Path(args[0])
name = args[1] if len(args) > 1 else "de_dust2"
radius = float(args[2]) if len(args) > 2 else 25.0
out_dir.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
cs2_rigs.register()
context = bpy.context
scene = context.scene
wm = context.window_manager
wm.cs2rig_auto_rig = False
assert bpy.ops.cs2rig.refresh() == {"FINISHED"}, "could not read the game files"


def section(title):
    print(f"\n== {title} ==")


def add_map(link):
    wm.cs2rig_map = name
    wm.cs2rig_map_link = link
    wm.cs2rig_map_sky = True
    assert bpy.ops.cs2rig.add_map() == {"FINISHED"}, f"could not add {name}"
    collection = maps.maps_in_scene(scene)[name]
    assert (collection.library is not None) == link
    return collection


def choose_bombsite(collection):
    spots = mapnav.cached_spots(context, name, collection)
    spot = next((item for item in spots if item.kind == "bombsite"), None)
    if spot is None:
        spot = next((item for item in spots if item.kind == "spawn"), spots[0])
    wm.cs2rig_map_spot = f"{name}|{spot.key}"
    return spot


def scene_stats(collection):
    """What the view layer actually evaluates: kept maps objects plus cut proxies."""
    meshes = [obj for obj in collection.all_objects if obj.type == "MESH"]
    visible = [obj for obj in meshes if obj.visible_get()]
    polygons = sum(len(obj.data.polygons) for obj in visible if obj.data is not None)
    proxies = [obj for obj in mapcrop.crop_proxies(scene, name) if obj.visible_get()]
    polygons += sum(len(obj.data.polygons) for obj in proxies if obj.data is not None)
    lights = [obj for obj in collection.all_objects if obj.type == "LIGHT" and obj.visible_get()]
    return {
        "objects": len(visible) + len(proxies),
        "map_objects": len(meshes),
        "polygons": polygons,
        "lights": len(lights),
        "proxies": len(proxies),
    }


def show(label, stats):
    print(
        f"MAPCROP {label}: {stats['objects']} / {stats['map_objects']} objects, "
        f"{stats['polygons']:,} polygons, {stats['lights']} lights, {stats['proxies']} cut proxies"
    )


def assert_reduced(before, after, expected=0.6):
    for key in ("objects", "polygons", "lights"):
        if before[key] == 0:
            continue
        ratio = after[key] / before[key]
        assert ratio <= expected, f"{key} only fell to {ratio:.0%} (before {before[key]}, after {after[key]})"
        print(f"MAPCROP drop {key}: {before[key]:,} -> {after[key]:,} ({ratio:.0%} left)")


def assert_restored(before, after):
    for key in ("objects", "polygons", "lights"):
        assert before[key] == after[key], f"{key}: {before[key]} before, {after[key]} after reset"
    print("MAPCROP restored:", before["objects"], "objects,", f"{before['polygons']:,}", "polygons,", before["lights"], "lights")


def check_sky_and_sun():
    world = scene.world
    assert world is not None, "the crop dropped the map's sky"
    assert world.get(MAP_NAME_PROP) == name, world.name
    # A library built before the world kind existed reads as the sky by default.
    assert world.get("cs2rig_world_kind", "sky") == "sky", world.get("cs2rig_world_kind")
    environment = next((node for node in world.node_tree.nodes if node.type == "TEX_ENVIRONMENT"), None)
    assert environment is not None and environment.image is not None, "the sky lost its HDR image"
    width, height = environment.image.size
    assert width == height * 2 and width > 0, (width, height)
    suns = [obj for obj in bpy.data.objects if obj.type == "LIGHT" and obj.data.type == "SUN" and obj.visible_get()]
    assert suns, "the crop hid the map's sun"
    print(f"MAPCROP sky: {world.name} {width}x{height} exr, sun {suns[0].name}")


def check_proxies(collection):
    """A cut copy must keep the original's materials, UV maps and custom normals."""
    volume = crop_core.crop_volume(mapcrop.crop_state(context, name).center, radius)
    checked = 0
    for proxy in mapcrop.crop_proxies(scene, name):
        original = collection.all_objects.get(proxy.get("cs2rig_crop_proxy"))
        assert original is not None, f"{proxy.name} has no original"
        assert 0 < len(proxy.data.polygons) < len(original.data.polygons), proxy.name
        assert [slot.material for slot in proxy.material_slots] == [slot.material for slot in original.material_slots], proxy.name
        assert [layer.name for layer in proxy.data.uv_layers] == [layer.name for layer in original.data.uv_layers], proxy.name
        if "custom_normal" in original.data.attributes:
            assert "custom_normal" in proxy.data.attributes, f"{proxy.name} lost its custom normals"
        if checked < 3 and len(original.data.polygons) > 300:
            # Every face that reaches inside the crop box is still in the copy.
            matrix = original.matrix_world
            needed = 0
            for polygon in original.data.polygons:
                points = [matrix @ original.data.vertices[index].co for index in polygon.vertices]
                low = [min(point[axis] for point in points) for axis in range(3)]
                high = [max(point[axis] for point in points) for axis in range(3)]
                if all(low[axis] <= volume.maximum[axis] and high[axis] >= volume.minimum[axis] for axis in range(3)):
                    needed += 1
            assert len(proxy.data.polygons) >= needed, f"{proxy.name}: {len(proxy.data.polygons)} faces, {needed} reach inside"
            checked += 1
    print("MAPCROP proxies keep materials, UV maps and custom normals, and every inside face")


def agent_feet(armature):
    lowest = None
    for child in armature.children_recursive:
        if child.type != "MESH":
            continue
        for corner in child.bound_box:
            z = (child.matrix_world @ Vector(corner)).z
            lowest = z if lowest is None else min(lowest, z)
    return lowest


# --- a linked map ------------------------------------------------------------

section("linked map")
collection = add_map(link=True)
library_file = Path(bpy.path.abspath(collection.library.filepath))
library_before = (library_file.stat().st_size, library_file.stat().st_mtime)
spot = choose_bombsite(collection)
print("MAPCROP location:", spot.label, spot.key)
before = scene_stats(collection)
show("linked before", before)

# The agent is imported before the crop, so the teleport path sees a live rig.
wm.cs2rig_agent = "ctm_sas/ctm_sas"
assert bpy.ops.cs2rig.import_agent() == {"FINISHED"}
armature = context.active_object
assert armature is not None and armature.type == "ARMATURE"

started = time.time()
state = mapcrop.crop_map(context, name, spot, radius)
print(f"MAPCROP cropped a linked map in {time.time() - started:.1f} s")
print("MAPCROP state:", state.status_line())
print("MAPCROP detail:", state.detail_line())
after = scene_stats(collection)
show("linked after", after)
assert state.kept_objects == after["objects"], (state.kept_objects, after["objects"])
assert_reduced(before, after)
assert after["proxies"] > 0, "no boundary surface was cut"
check_sky_and_sun()
check_proxies(collection)
assert (library_file.stat().st_size, library_file.stat().st_mtime) == library_before, "the map library was written to"

# Only the crop is visible: the map's own collection is excluded from this view layer.
visible_map_objects = [obj for obj in collection.all_objects if obj.type == "MESH" and obj.visible_get()]
assert len(visible_map_objects) == state.kept_objects - after["proxies"], (len(visible_map_objects), state.kept_objects, after["proxies"])

section("teleport onto the cropped site")
assert bpy.ops.cs2rig.teleport_to_spot() == {"FINISHED"}
context.view_layer.update()
feet = agent_feet(armature)
expected = mapnav.spot_location(context, name, spot, snap_floor=True)
print("MAPCROP agent at", tuple(round(value, 2) for value in armature.matrix_world.translation), "feet", round(feet, 3))
assert abs(feet - expected[2]) <= 0.1, f"feet at {feet:.3f}, floor at {expected[2]:.3f}"
assert abs(armature.matrix_world.translation.x - expected[0]) < 0.01
assert abs(armature.matrix_world.translation.y - expected[1]) < 0.01
check_sky_and_sun()

section("reset")
assert bpy.ops.cs2rig.reset_map_crop(name=name) == {"FINISHED"}
assert mapcrop.crop_state(context, name) is None
reset = scene_stats(collection)
show("linked reset", reset)
assert_restored(before, reset)
assert [obj for obj in collection.all_objects if not obj.visible_get()] == [], "an object stayed hidden after reset"
assert not mapcrop.crop_proxies(scene, name) and not [c for c in bpy.data.collections if c.get("cs2rig_crop_map")]

section("crop again and the light switch")
assert mapcrop.reset_crop(context, name) is False, "resetting an uncropped map should do nothing"
small_state = mapcrop.crop_map(context, name, spot, 1.0)
assert small_state.radius == crop_core.MIN_RADIUS, small_state.radius
small = scene_stats(collection)
show("small crop", small)
assert small["objects"] < after["objects"], "a 5 m crop kept as much as a 25 m one"
assert maps.show_map_lights(collection, False)
assert not any(obj.visible_get() for obj in mapcrop.crop_lights_collection(scene, name).objects)
assert maps.show_map_lights(collection, True)
assert all(obj.visible_get() for obj in mapcrop.crop_lights_collection(scene, name).objects)
mid = next(item for item in mapnav.cached_spots(context, name, collection) if item.kind == "callout")
moved = mapcrop.crop_map(context, name, mid, radius)
assert moved.spot_key == mid.key and moved.spot_label == mid.label
assert len([collection for collection in scene.collection.children if collection.get("cs2rig_crop_map")]) == 1
print("MAPCROP re-crop:", moved.status_line())
assert bpy.ops.cs2rig.reset_map_crop(name=name) == {"FINISHED"}
assert_restored(before, scene_stats(collection))

# --- save and reopen ---------------------------------------------------------

section("save and reopen")
state = mapcrop.crop_map(context, name, spot, radius)
saved_state = state.as_dict()
save_path = out_dir / f"{name}_cropped.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(save_path), compress=True)
print("MAPCROP saved", save_path)
bpy.ops.wm.open_mainfile(filepath=str(save_path))
context = bpy.context
scene = context.scene
wm = context.window_manager
collection = maps.maps_in_scene(scene)[name]
reopened = mapcrop.crop_state(context, name)
assert reopened is not None, "the saved crop did not reopen"
assert reopened.as_dict() == saved_state, (reopened.as_dict(), saved_state)
show("reopened", scene_stats(collection))
assert scene_stats(collection)["objects"] == reopened.kept_objects
check_sky_and_sun()
assert bpy.ops.cs2rig.reset_map_crop(name=name) == {"FINISHED"}
assert mapcrop.crop_state(context, name) is None
assert_restored(before, scene_stats(collection))
print("MAPCROP reopen state:", reopened.status_line())

# --- removing a cropped map --------------------------------------------------

section("remove a cropped map")
mapcrop.crop_map(context, name, spot, radius)
assert maps.maps_in_scene(scene)[name] is not None
maps.remove_map(scene, name)
assert not maps.maps_in_scene(scene), "the map is still in the scene"
assert not [c for c in bpy.data.collections if c.get("cs2rig_crop_map")], "a crop collection was left behind"
assert not [o for o in bpy.data.objects if o.get("cs2rig_crop_proxy")], "a cut proxy was left behind"
assert not [m for m in bpy.data.meshes if m.name.endswith("[crop]")], "a cut mesh was left behind"
assert not [o for o in bpy.data.objects if o.library], "linked objects were left behind"
assert not mapcrop.cropped_maps(context), "the crop state was left behind"
assert not scene.get(mapcrop.CROP_STATE_PROP), "the crop state property was left behind"
print("MAPCROP removed cleanly:", len(bpy.data.objects), "objects remain")

# --- an appended copy --------------------------------------------------------

section("appended map")
wm.cs2rig_map_link = False
collection = add_map(link=False)
assert collection.library is None
spot = choose_bombsite(collection)
before_append = scene_stats(collection)
show("appended before", before_append)
started = time.time()
state = mapcrop.crop_map(context, name, spot, radius)
print(f"MAPCROP cropped an appended map in {time.time() - started:.1f} s")
print("MAPCROP state:", state.status_line())
after_append = scene_stats(collection)
show("appended after", after_append)
assert state.kept_objects == after_append["objects"], (state.kept_objects, after_append["objects"])
assert_reduced(before_append, after_append)
check_sky_and_sun()
check_proxies(collection)
assert bpy.ops.cs2rig.reset_map_crop(name=name) == {"FINISHED"}
assert_restored(before_append, scene_stats(collection))

maps.remove_map(scene, name)
assert not maps.maps_in_scene(scene)

print("\nMAPCROP OK")
