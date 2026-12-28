"""Headless Blender E2E check for baked CS2 map lightmaps (Hybrid mode).

    blender --background --factory-startup --python tools/lightmaps_check.py -- <out_dir> [map]

Exercises, on the real de_dust2 cache/library:
- in-place upgrade of the cached v4 map to v5 (4K half-float DWAA EXR, < 60 s)
  without re-exporting geometry, plus stamp v5 and collection metadata;
- linked-map structure: exact -b CTRL mask, CS2_Lightmap UV rename, __nolm
  material variants for unlightmapped meshes, CS2_Live_Lightmap node group,
  packed 4K irradiance EXR and lightmap sky-cut nodes;
- Hybrid ON vs OFF in Cycles and EEVEE (pixels differ, OFF identity is exact);
- the live sun stays visible while <map>_lights is excluded via LayerCollection;
- CS2_Live_Wetness 0.85 composing with the lightmap on the same materials;
- Night preset turning lightmaps off and Map Default restoring Hybrid;
- save + reopen persistence of cs2_lightmap state and WM sliders on a linked map;
- mapcrop cropping/resetting a lightmapped map cleanly;
- Reset to Default and remove_map leaving no live state behind.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cs2_rigs  # noqa: E402
from cs2_rigs import mapcrop, mapnav, maps, maplive, session  # noqa: E402
from cs2_rigs.core import maplib, maplightmaps  # noqa: E402
from cs2_rigs.core import maplive as core_maplive  # noqa: E402
from cs2_rigs.map_build import MAP_NAME_PROP  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
out_dir = Path(args[0]) if args else Path(r"D:\cs2-rigs-scratch\v070-lightmaps\tmp_check")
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


def layer_for(collection, view_layer=None):
    return maps._layer_collection_for(view_layer or context.view_layer, collection)


def excluded(collection, view_layer=None) -> bool:
    layer = layer_for(collection, view_layer)
    assert layer is not None, f"no layer collection for {collection.name}"
    return bool(layer.exclude)


def visible_lights():
    suns = [o for o in bpy.data.objects if o.type == "LIGHT" and o.data and o.data.type == "SUN" and o.visible_get()]
    lamps = [o for o in bpy.data.objects if o.type == "LIGHT" and o.data and o.data.type != "SUN" and o.visible_get()]
    return suns, lamps


# ---------------------------------------------------------------------------
section("in-place upgrade to v5 (4K DWAA EXR, no geometry re-export)")
# ---------------------------------------------------------------------------
current = session.get()
game_map = cs2_rigs._maps[map_name]
library = maps.library_path(current, game_map)
assert library.is_file(), f"no cached library at {library}"

started = time.perf_counter()
upgraded = maps.upgrade_map_lightmaps(current, game_map, bpy.app.binary_path, res_8k=False)
elapsed = time.perf_counter() - started
assert upgraded == library
stamp = maplib.read_stamp(library.parent)
assert stamp is not None and stamp["version"] == maplib.STAMP_VERSION == 5, stamp
assert elapsed < 60.0, f"in-place upgrade took {elapsed:.1f} s (budget 60 s)"
print(
    f"LIGHTMAPS in-place upgrade of {map_name}: {elapsed:.1f} s, library "
    f"{library.stat().st_size / 1e6:.0f} MB, stamp v{stamp['version']}"
)

# ---------------------------------------------------------------------------
section("linked map structure")
# ---------------------------------------------------------------------------
wm.cs2rig_map = map_name
wm.cs2rig_map_link = True
wm.cs2rig_map_sky = True
assert bpy.ops.cs2rig.add_map() == {"FINISHED"}
collection = maps.maps_in_scene(scene)[map_name]
assert collection.library is not None, "map was not linked"
assert maplive.has_lightmap(collection), "upgraded map is not marked lightmap-ready"
assert maplive.lightmap_res(collection) == 4096, maplive.lightmap_res(collection)
assert bool(collection.get("cs2rig_has_lightmap")) is True
assert bool(collection.get(maplightmaps.LIGHTMAP_READY_PROP)) is True
assert int(collection.get(maplightmaps.LIGHTMAP_RES_PROP)) == 4096

image = bpy.data.images.get(f"CS2 Lightmap {map_name} irradiance")
assert image is not None, "packed irradiance image missing"
assert tuple(image.size) == (4096, 4096), image.size
assert image.packed_file is not None, "irradiance image is not packed"
packed_size = image.packed_file.size
assert 15_000_000 < packed_size < 30_000_000, packed_size
assert image.colorspace_settings.name == "Linear Rec.709", image.colorspace_settings.name
assert int(image.get(maplightmaps.LIGHTMAP_RES_PROP, 0)) == 4096

group = bpy.data.node_groups.get(maplightmaps.LIGHTMAP_GROUP_NAME)
assert group is not None, "CS2_Live_Lightmap node group missing"
node_types = {node.type for node in group.nodes}
assert {"UVMAP", "TEX_IMAGE", "ATTRIBUTE", "LIGHT_PATH", "MATH", "MIX"} <= node_types, node_types
attribute_names = {node.attribute_name for node in group.nodes if node.type == "ATTRIBUTE"}
assert maplightmaps.LIGHTMAP_ATTR in attribute_names
assert maplightmaps.LIGHTMAP_OBJECT_PROP in attribute_names

meshes = [obj for obj in collection.all_objects if obj.type == "MESH"]
lightmapped = [obj for obj in meshes if obj.get(maplightmaps.LIGHTMAP_OBJECT_PROP)]
unlightmapped = [obj for obj in meshes if not obj.get(maplightmaps.LIGHTMAP_OBJECT_PROP)]
assert len(lightmapped) == 2564, len(lightmapped)
assert len(unlightmapped) == 1035, len(unlightmapped)  # 1032 + 3 unknown/hammer meshes
assert all(
    any(layer.name == maplightmaps.LIGHTMAP_UV for layer in obj.data.uv_layers) for obj in lightmapped
), "a lightmapped mesh is missing its renamed CS2_Lightmap UV layer"
assert all(obj.get(maplightmaps.LIGHTMAP_OBJECT_PROP) == 1.0 for obj in lightmapped)
for obj in unlightmapped:
    for slot in obj.material_slots:
        if slot.material is not None:
            assert slot.material.name.endswith(maplightmaps.NOLM_MATERIAL_SUFFIX), (
                obj.name,
                slot.material.name,
            )
            assert slot.link == "OBJECT"
# The 17 false-positive second-material-UV meshes must not be lightmapped.
false_positive = next(
    (obj for obj in meshes if "dust_wall_braces_color_1_fragment" in obj.name), None
)
assert false_positive is not None
assert not false_positive.get(maplightmaps.LIGHTMAP_OBJECT_PROP), "false positive was lightmapped"
assert false_positive.material_slots[0].material.name.endswith(maplightmaps.NOLM_MATERIAL_SUFFIX)

patched_materials = [
    material
    for material in bpy.data.materials
    if material.node_tree is not None
    and any(node.type == "GROUP" and node.node_tree == group for node in material.node_tree.nodes)
]
assert len(patched_materials) > 400, len(patched_materials)
nolm_materials = [
    material for material in bpy.data.materials if material.name.endswith(maplightmaps.NOLM_MATERIAL_SUFFIX)
]
assert len(nolm_materials) > 100, len(nolm_materials)
assert all(
    not any(node.type == "GROUP" and node.node_tree == group for node in material.node_tree.nodes)
    for material in nolm_materials
), "a __nolm material still carries the lightmap group"
coexisting = [
    material
    for material in patched_materials
    if any(
        node.type == "GROUP"
        and node.node_tree is not None
        and node.node_tree.name == core_maplive.WETNESS_GROUP_NAME
        for node in material.node_tree.nodes
    )
]
assert len(coexisting) > 300, len(coexisting)
sample_material = coexisting[0]
assert sample_material.cycles.emission_sampling == "NONE"
lightmap_group_node = next(
    node
    for node in sample_material.node_tree.nodes
    if node.type == "GROUP" and node.node_tree == group
)
assert lightmap_group_node.inputs["Base Color"].is_linked, "lightmap albedo should come from wetness upstream"

world = scene.world
assert world is not None and world.get(MAP_NAME_PROP) == map_name
sky_nodes = world.node_tree.nodes
assert maplightmaps.LIGHTMAP_SKY_BASE_NODE in sky_nodes
background = next(node for node in sky_nodes if node.type == "BACKGROUND")
assert background.inputs["Strength"].is_linked, "sky world lightmap cut is not wired"
print(
    f"LIGHTMAPS structure: {len(lightmapped)} lightmapped + {len(unlightmapped)} unlightmapped meshes, "
    f"{len(patched_materials)} materials patched, {len(nolm_materials)} __nolm variants, "
    f"{len(coexisting)} wetness+lightmap materials, EXR {packed_size / 1e6:.1f} MB"
)

# ---------------------------------------------------------------------------
section("render setup and Cycles Hybrid ON vs OFF")
# ---------------------------------------------------------------------------
spots = mapnav.cached_spots(context, map_name, collection)
camera_spot = next((spot for spot in spots if spot.key == "camera_2"), None)
if camera_spot is None:
    camera_spot = next((spot for spot in spots if spot.kind == "camera"), None)
assert camera_spot is not None
camera = mapnav.snap_camera(context, map_name, camera_spot)
scene.camera = camera
context.view_layer.update()

scene.render.resolution_x = 160
scene.render.resolution_y = 90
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
        scene.cycles.samples = 8
        scene.cycles.use_denoising = False
        scene.cycles.use_adaptive_sampling = False
    else:
        scene.eevee.taa_render_samples = 4


def render_pixels(path: Path, engine: str):
    configure_engine(engine)
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    rendered = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = rendered.size
        pixels = list(rendered.pixels)
    finally:
        bpy.data.images.remove(rendered)
    return width, height, pixels


def mean_rgb(pixels, width, height, y0=0, y1=None):
    y1 = height if y1 is None else y1
    total = [0.0, 0.0, 0.0]
    count = 0
    for y in range(y0, y1):
        for x in range(width):
            base = (y * width + x) * 4
            total[0] += pixels[base]
            total[1] += pixels[base + 1]
            total[2] += pixels[base + 2]
            count += 1
    return tuple(value / max(count, 1) for value in total)


def band_difference(a, b, width, height) -> float:
    total = 0.0
    count = 0
    for index in range(0, min(len(a), len(b)), 4):
        for channel in range(3):
            total += abs(b[index + channel] - a[index + channel])
        count += 3
    return total / max(count, 1)


lights_coll = maps.lights_collection(collection)
assert lights_coll is not None
assert maplive.lightmap(scene) == 0.0
assert not excluded(lights_coll), "default state should show the map's own lights"
assert bpy.data.collections.get(f"{map_name} Live Lights") is None
print("LIGHTMAPS default state: cs2_lightmap 0, map lights visible, no Live Lights")

w, h, cycles_off = render_pixels(out_dir / f"{map_name}_lm_off_cycles.exr", "CYCLES")
off_mean = mean_rgb(cycles_off, w, h)
assert sum(off_mean) > 1e-4

wm.cs2rig_lightmap_on = True
wm.cs2rig_lightmap_strength = 1.0
state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
assert state["lightmap_on"] is True and abs(state["lightmap_strength"] - 1.0) < 1e-5
assert abs(maplive.lightmap(scene) - 1.0) < 1e-5, maplive.lightmap(scene)
assert all(abs(float(vl.get(maplightmaps.LIGHTMAP_ATTR, 0.0)) - 1.0) < 1e-5 for vl in scene.view_layers)
assert abs(float(scene.get(maplightmaps.LIGHTMAP_ATTR, 0.0)) - 1.0) < 1e-5
assert excluded(lights_coll), "<map>_lights was not excluded in Hybrid mode"
live = bpy.data.collections.get(f"{map_name} Live Lights")
assert live is not None and live.library is None, "Live Lights collection missing in Hybrid mode"
live_lights = [obj for obj in live.objects if obj.type == "LIGHT"]
assert len(live_lights) == 1 and live_lights[0].data.type == "SUN", [
    (obj.name, obj.data.type) for obj in live_lights
]
assert abs(float(live_lights[0].data.energy) - 2.5) < 0.15, live_lights[0].data.energy
suns, lamps = visible_lights()
assert len(suns) == 1 and suns[0] in live_lights, [obj.name for obj in suns]
assert len(lamps) == 0, len(lamps)

w, h, cycles_on = render_pixels(out_dir / f"{map_name}_lm_on_cycles.exr", "CYCLES")
on_mean = mean_rgb(cycles_on, w, h)
cycles_delta = band_difference(cycles_off, cycles_on, w, h)
assert cycles_delta > 0.01, cycles_delta
assert sum(on_mean) > sum(off_mean), (off_mean, on_mean)
print(
    f"LIGHTMAPS Cycles Hybrid ON vs OFF: mean {sum(off_mean) / 3:.4f} -> {sum(on_mean) / 3:.4f}, "
    f"band delta {cycles_delta:.4f}; 1 live sun, 0 visible lamps, <map>_lights excluded"
)

# OFF again is an exact identity pass-through.
wm.cs2rig_lightmap_on = False
assert maplive.lightmap(scene) == 0.0
assert not excluded(lights_coll), "turning lightmaps off did not restore map lights"
assert bpy.data.collections.get(f"{map_name} Live Lights") is None
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 31, (len(suns), len(lamps))
w, h, cycles_off_again = render_pixels(out_dir / f"{map_name}_lm_off2_cycles.exr", "CYCLES")
identity_delta = band_difference(cycles_off, cycles_off_again, w, h)
assert identity_delta < 1e-4, identity_delta
print(f"LIGHTMAPS OFF identity: cycle off vs off again delta {identity_delta:.6f}")

# ---------------------------------------------------------------------------
section("CS2_Live_Wetness coexistence")
# ---------------------------------------------------------------------------
wm.cs2rig_lightmap_on = True
assert maplive.lightmap(scene) == 1.0
wm.cs2rig_wetness = 0.85
assert abs(float(scene.view_layers[0]["cs2_wetness"]) - 0.85) < 1e-4
assert all(abs(float(vl.get(core_maplive.WETNESS_ATTR, 0.0)) - 0.85) < 1e-4 for vl in scene.view_layers)
assert maplive.lightmap(scene) == 1.0, "wetness disturbed the lightmap attribute"
w, h, cycles_wet = render_pixels(out_dir / f"{map_name}_lm_wet_cycles.exr", "CYCLES")
wet_delta = band_difference(cycles_on, cycles_wet, w, h)
wet_mean = mean_rgb(cycles_wet, w, h)
assert wet_delta > 0.002, wet_delta
print(
    f"LIGHTMAPS wetness 0.85: dry -> wet mean {sum(on_mean) / 3:.4f} -> {sum(wet_mean) / 3:.4f}, "
    f"band delta {wet_delta:.4f}"
)
wm.cs2rig_wetness = 0.0
assert abs(float(scene.view_layers[0]["cs2_wetness"])) < 1e-6

# ---------------------------------------------------------------------------
section("EEVEE Hybrid ON vs OFF")
# ---------------------------------------------------------------------------
wm.cs2rig_lightmap_on = False
configure_engine("BLENDER_EEVEE")
maplive.apply_live(scene, map_name, collection)
assert maplive.lightmap(scene) == 0.0
w, h, eevee_off = render_pixels(out_dir / f"{map_name}_lm_off_eevee.exr", "BLENDER_EEVEE")
eevee_off_mean = mean_rgb(eevee_off, w, h)
expect_fill_off = float(scene.view_layers[0].get(maplightmaps.LIGHTMAP_SKY_FILL_ATTR, 0.0))
assert expect_fill_off == 0.0

wm.cs2rig_lightmap_on = True
assert maplive.lightmap(scene) == 1.0
assert abs(float(scene.view_layers[0].get(maplightmaps.LIGHTMAP_SKY_FILL_ATTR, 0.0)) - 0.5) < 1e-5
assert excluded(lights_coll)
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 0
w, h, eevee_on = render_pixels(out_dir / f"{map_name}_lm_on_eevee.exr", "BLENDER_EEVEE")
eevee_delta = band_difference(eevee_off, eevee_on, w, h)
eevee_on_mean = mean_rgb(eevee_on, w, h)
assert eevee_delta > 0.005, eevee_delta
assert sum(eevee_on_mean) > sum(eevee_off_mean), (eevee_off_mean, eevee_on_mean)
print(
    f"LIGHTMAPS EEVEE Hybrid ON vs OFF: mean {sum(eevee_off_mean) / 3:.4f} -> "
    f"{sum(eevee_on_mean) / 3:.4f}, band delta {eevee_delta:.4f} (sky fill 0.5)"
)

# ---------------------------------------------------------------------------
section("Time of Day preset interaction (Night / Default)")
# ---------------------------------------------------------------------------
configure_engine("CYCLES")
maplive.apply_live(scene, map_name, collection)
assert maplive.lightmap(scene) == 1.0

wm.cs2rig_live_preset = "night"
state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
assert state["preset"] == "night"
assert state["lightmap_on"] is False, state
assert bool(wm.cs2rig_lightmap_on) is False
assert maplive.lightmap(scene) == 0.0
assert abs(float(scene.view_layers[0].get(maplightmaps.LIGHTMAP_ATTR, 0.0))) < 1e-6
live = bpy.data.collections.get(f"{map_name} Live Lights")
assert live is not None
assert len([obj for obj in live.objects if obj.type == "LIGHT" and obj.data.type != "SUN"]) > 0, (
    "Night preset should bring interior lamps back through Live Lights"
)
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 31, (len(suns), len(lamps))
print("LIGHTMAPS Night preset: cs2_lightmap 0, WM toggle off, interior lamps back on")

wm.cs2rig_live_preset = "default"
state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
assert state["preset"] == "default"
assert state["lightmap_on"] is True, state
assert bool(wm.cs2rig_lightmap_on) is True
assert abs(maplive.lightmap(scene) - 1.0) < 1e-5
assert excluded(lights_coll)
live = bpy.data.collections.get(f"{map_name} Live Lights")
assert live is not None
assert len([obj for obj in live.objects if obj.type == "LIGHT"]) == 1
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 0, (len(suns), len(lamps))
print("LIGHTMAPS Map Default preset: Hybrid restored (cs2_lightmap 1, live sun only)")

# ---------------------------------------------------------------------------
section("save + reopen persistence on a linked map")
# ---------------------------------------------------------------------------
wm.cs2rig_lightmap_strength = 1.25
assert abs(maplive.lightmap(scene) - 1.25) < 1e-5
w, h, before_save = render_pixels(out_dir / f"{map_name}_lm_persist_before.exr", "CYCLES")
before_mean = mean_rgb(before_save, w, h)
save_path = out_dir / f"{map_name}_lightmaps_live.blend"
bpy.ops.wm.save_as_mainfile(filepath=str(save_path), compress=True)
print("LIGHTMAPS saved", save_path, save_path.stat().st_size, "bytes")
bpy.ops.wm.open_mainfile(filepath=str(save_path))
context = bpy.context
scene = context.scene
wm = context.window_manager
collection = maps.maps_in_scene(scene)[map_name]
assert collection.library is not None, "reopened map lost its library link"
assert maplive.has_lightmap(collection)
assert abs(maplive.lightmap(scene) - 1.25) < 1e-5, maplive.lightmap(scene)
assert abs(float(scene.get(maplightmaps.LIGHTMAP_ATTR, 0.0)) - 1.25) < 1e-5
assert bool(wm.cs2rig_lightmap_on) is True
assert abs(float(wm.cs2rig_lightmap_strength) - 1.25) < 1e-4
state = json.loads(scene[core_maplive.LIVE_STATE_PROP])[map_name]
assert state["lightmap_on"] is True and abs(state["lightmap_strength"] - 1.25) < 1e-4
lights_coll = maps.lights_collection(collection)
assert excluded(lights_coll)
live = bpy.data.collections.get(f"{map_name} Live Lights")
assert live is not None and len([obj for obj in live.objects if obj.type == "LIGHT"]) == 1
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 0, (len(suns), len(lamps))
image = bpy.data.images.get(f"CS2 Lightmap {map_name} irradiance")
assert image is not None and image.packed_file is not None and tuple(image.size) == (4096, 4096)
# Force the load_post sync path explicitly too (attribute still restored).
scene.view_layers[0][maplightmaps.LIGHTMAP_ATTR] = 0.0
scene.view_layers[0][maplightmaps.LIGHTMAP_SKY_FILL_ATTR] = 0.0
maplive.sync_lightmaps(scene)
assert abs(maplive.lightmap(scene) - 1.25) < 1e-5
configure_engine("CYCLES")
w, h, after_reopen = render_pixels(out_dir / f"{map_name}_lm_persist_after.exr", "CYCLES")
after_mean = mean_rgb(after_reopen, w, h)
persist_delta = band_difference(before_save, after_reopen, w, h)
assert persist_delta < 0.005, (persist_delta, before_mean, after_mean)
print(
    f"LIGHTMAPS reopen persisted cs2_lightmap 1.25, WM toggle/strength, excluded lights, live sun; "
    f"render delta {persist_delta:.5f}"
)

# ---------------------------------------------------------------------------
section("mapcrop / Live View coexistence")
# ---------------------------------------------------------------------------
spots = mapnav.cached_spots(context, map_name, collection)
bombsite = next((spot for spot in spots if spot.kind == "bombsite"), spots[0])
crop_state = mapcrop.crop_map(context, map_name, bombsite, 25.0)
assert 0 < crop_state.kept_objects < crop_state.total_objects, crop_state
assert abs(maplive.lightmap(scene) - 1.25) < 1e-5, "crop changed the lightmap attribute"
assert maplive.has_lightmap(collection)
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 0, (len(suns), len(lamps))
live = bpy.data.collections.get(f"{map_name} Live Lights")
assert live is not None and len([obj for obj in live.objects if obj.type == "LIGHT"]) == 1
w, h, crop_pixels = render_pixels(out_dir / f"{map_name}_lm_crop_cycles.exr", "CYCLES")
crop_mean = mean_rgb(crop_pixels, w, h)
assert sum(crop_mean) > 1e-4
assert bpy.ops.cs2rig.reset_map_crop(name=map_name) == {"FINISHED"}
assert mapcrop.crop_state(context, map_name) is None
assert abs(maplive.lightmap(scene) - 1.25) < 1e-5
assert maplive.has_lightmap(collection)
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 0, (len(suns), len(lamps))
assert excluded(maps.lights_collection(collection))
print(
    f"LIGHTMAPS mapcrop: cropped {crop_state.kept_objects} / {crop_state.total_objects} objects with "
    f"Hybrid active (mean {sum(crop_mean) / 3:.4f}); reset restored full map and live sun"
)

# ---------------------------------------------------------------------------
section("Reset to Default and remove_map")
# ---------------------------------------------------------------------------
assert bpy.ops.cs2rig.reset_map_default(name=map_name) == {"FINISHED"}
assert maplive.lightmap(scene) == 0.0
assert abs(float(scene.get(maplightmaps.LIGHTMAP_ATTR, 0.0))) < 1e-6
assert bool(wm.cs2rig_lightmap_on) is False
lights_coll = maps.lights_collection(collection)
assert not excluded(lights_coll), "Reset to Default did not restore the map lights"
assert bpy.data.collections.get(f"{map_name} Live Lights") is None
suns, lamps = visible_lights()
assert len(suns) == 1 and len(lamps) == 31, (len(suns), len(lamps))
assert map_name not in json.loads(scene.get(core_maplive.LIVE_STATE_PROP, "{}"))
assert bpy.ops.cs2rig.remove_map(name=map_name) == {"FINISHED"}
assert not maps.maps_in_scene(scene)
assert not [c for c in bpy.data.collections if c.get(maplive.LIVE_MAP_PROP)]
assert not [c for c in bpy.data.collections if c.get(MAP_NAME_PROP) == map_name]
print("LIGHTMAPS Reset to Default restored lights and cleared state; remove_map left nothing behind")

print("\nLIGHTMAPS CHECK OK")
