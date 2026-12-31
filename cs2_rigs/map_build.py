"""Turn a converted map .glb into a library .blend. Runs inside a background Blender:

    blender --background --factory-startup --python map_build.py -- <map.glb> <out.blend> <name> [extras.json]

A map is millions of triangles and hundreds of textures, so it is built once into
its own file and scenes link to it instead of carrying a copy.

`extras.json` is written by `core.maplights.extract`: it names the map's real sky
EXR and lists its calibrated lights, its fog parameters and its animated props.
The sky image is packed into the library, the lights go into a `<name>_lights`
sub-collection, fog metadata is stored on the map collection, matched animated
props go into `<name>_animated` with looping clip actions, and every eligible map
material gets the shared `CS2_Live_Wetness` node group.
"""

from __future__ import annotations

import ctypes
import gc
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

if __package__:
    from .core import maplightmaps, maplights, maplive, mapshaders
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from core import maplightmaps, maplights, maplive, mapshaders  # noqa: E402

MAP_NAME_PROP = "cs2rig_map"
SKY_WORLD_PROP = "cs2rig_sky_world"
SKY_EXPOSURE_EV_PROP = "cs2rig_sky_exposure_ev"
SKY_DIFFUSE_SCALE_PROP = "cs2rig_sky_diffuse_scale"
SKY_CYCLES_ATTR = "cs2_sky_cycles"
SKY_INDIRECT_NODE_NAME = "CS2 Sky Indirect Scale"
PROBE_WORLDS_PROP = "cs2rig_probe_worlds"
WORLD_KIND_PROP = "cs2rig_world_kind"
PROBE_INDEX_PROP = "cs2rig_probe_index"
PROBE_LABEL_PROP = "cs2rig_probe_label"
LIGHT_CLASS_PROP = "cs2rig_light_class"
LIGHT_TARGET_PROP = "cs2rig_light_target"
MAP_EXTRAS_VERSION = maplights.MANIFEST_VERSION
EXTRAS_VERSIONS = (2, 3, 4)

SHADERS_READY_PROP = mapshaders.SHADERS_READY_PROP
SHADER_STATS_PROP = mapshaders.SHADER_STATS_PROP
SNOW_GLINT_GROUP_NAME = mapshaders.SNOW_GLINT_GROUP_NAME
GLASS_GROUP_NAME = mapshaders.GLASS_GROUP_NAME
WATER_GROUP_NAME = mapshaders.WATER_GROUP_NAME
LAYER_BLEND_GROUP_NAME = mapshaders.LAYER_BLEND_GROUP_NAME
BLEND_ATTR_NAME = mapshaders.BLEND_ATTR_NAME
TINT_NODE_NAME = mapshaders.TINT_NODE_NAME
NORMALS_CLEANED_PROP = mapshaders.NORMALS_CLEANED_PROP
MAP_SHADER_KIND_PROP = "cs2rig_shader_kind"
UV2_DETAIL_NODE_NAME = "CS2_Map_UV2_Detail"

ANIMATED_SUFFIX = maplive.ANIMATED_SUFFIX
ANIMATED_COLLECTION_PROP = maplive.ANIMATED_COLLECTION_PROP
ANIMATED_COUNT_PROP = maplive.ANIMATED_COUNT_PROP
ANIMATED_PROPS_PROP = maplive.ANIMATED_PROPS_PROP
PROP_MODEL_PROP = maplive.PROP_MODEL_PROP
PROP_CLIP_PROP = maplive.PROP_CLIP_PROP
PROP_LOOP_PROP = maplive.PROP_LOOP_PROP
FOG_PROP = maplive.FOG_PROP
WETNESS_GROUP_NAME = maplive.WETNESS_GROUP_NAME
WETNESS_ATTR = maplive.WETNESS_ATTR
WETNESS_READY_PROP = maplive.WETNESS_READY_PROP
WETNESS_MATERIAL_PROP = maplive.WETNESS_MATERIAL_PROP
LIGHTMAP_GROUP_NAME = maplightmaps.LIGHTMAP_GROUP_NAME
LIGHTMAP_ATTR = maplightmaps.LIGHTMAP_ATTR
LIGHTMAP_SKY_FILL_ATTR = maplightmaps.LIGHTMAP_SKY_FILL_ATTR
LIGHTMAP_GAIN_ATTR = maplightmaps.LIGHTMAP_GAIN_ATTR
LIGHTMAP_BOUNCE_ATTR = maplightmaps.LIGHTMAP_BOUNCE_ATTR
LIGHTMAP_UV = maplightmaps.LIGHTMAP_UV
LIGHTMAP_OBJECT_PROP = maplightmaps.LIGHTMAP_OBJECT_PROP
LIGHTMAP_RES_PROP = maplightmaps.LIGHTMAP_RES_PROP
LIGHTMAP_READY_PROP = maplightmaps.LIGHTMAP_READY_PROP
LIGHTMAP_MATERIAL_PROP = maplightmaps.LIGHTMAP_MATERIAL_PROP
NOLM_MATERIAL_SUFFIX = maplightmaps.NOLM_MATERIAL_SUFFIX
NOLM_MATERIAL_PROP = maplightmaps.NOLM_MATERIAL_PROP
LIGHTMAP_SKY_BASE_NODE = maplightmaps.LIGHTMAP_SKY_BASE_NODE
LIGHTMAP_SKY_FACTOR_NODE = maplightmaps.LIGHTMAP_SKY_FACTOR_NODE
LIGHTMAP_GROUP_VERSION = maplightmaps.LIGHTMAP_GROUP_VERSION
LIGHTMAP_GROUP_VERSION_PROP = maplightmaps.LIGHTMAP_GROUP_VERSION_PROP

# Collections inside a map, in display order. The lights collection is named
# `<map>_lights` and animated props `<map>_animated`, so they are easy to hide
# for a fast geometry-only render.
GEOMETRY, OVERLAYS, LIGHTS, ANIMATED = "Geometry", "Overlays", "Lights", "Animated"
LIGHTS_SUFFIX = "_lights"
# The converter names decal-like meshes after the overlay they came from.
OVERLAY_MARKER = "_overlay"
WETNESS_SKIP_WORDS = ("overlay", "decal", "glass", "water", "sky", "transparent")

PLAIN_SKY_COLOUR = (0.45, 0.62, 0.85)
PLAIN_SKY_STRENGTH = 0.3


def collection_name(name: str, group: str) -> str:
    if group == LIGHTS:
        return f"{name}{LIGHTS_SUFFIX}"
    if group == ANIMATED:
        return f"{name}{ANIMATED_SUFFIX}"
    return f"{name} {group}"


def _group_for(obj: bpy.types.Object, animated_members: set[bpy.types.Object] | None = None) -> str:
    if animated_members and obj in animated_members:
        return ANIMATED
    if obj.type == "LIGHT":
        return LIGHTS
    if OVERLAY_MARKER in obj.name:
        return OVERLAYS
    return GEOMETRY


def _read_extras(path: Path | None) -> dict | None:
    if path is None:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") in EXTRAS_VERSIONS else None


_TBBMALLOC_LIB = None
_TBBMALLOC_SEARCHED = False


def _load_tbbmalloc():
    global _TBBMALLOC_LIB, _TBBMALLOC_SEARCHED
    if _TBBMALLOC_SEARCHED:
        return _TBBMALLOC_LIB
    _TBBMALLOC_SEARCHED = True
    try:
        root = Path(bpy.app.binary_path).parent
        names = ("tbbmalloc.dll",) if sys.platform == "win32" else ("libtbbmalloc.so.2", "libtbbmalloc.so")
        dll = None
        for name in names:
            for candidate in (root / "blender.shared" / name, root / name, root / "lib" / name):
                if candidate.is_file():
                    dll = candidate
                    break
            if dll is not None:
                break
        if dll is None:
            for name in names:
                dll = next(root.rglob(name), None)
                if dll is not None:
                    break
        if dll is None:
            return None
        lib = ctypes.CDLL(str(dll))
        lib.scalable_allocation_mode.argtypes = [ctypes.c_int, ctypes.c_size_t]
        lib.scalable_allocation_mode.restype = ctypes.c_int
        lib.scalable_allocation_command.argtypes = [ctypes.c_int, ctypes.c_void_p]
        lib.scalable_allocation_command.restype = ctypes.c_int
        _TBBMALLOC_LIB = lib
        return lib
    except Exception:
        return None


def _set_allocator_soft_limit(limit_bytes: int = 2 << 30) -> bool:
    """Hint tbbmalloc to return freed arenas to the OS during large map builds."""
    try:
        lib = _load_tbbmalloc()
        if lib is None:
            return False
        return lib.scalable_allocation_mode(1, int(limit_bytes)) == 0
    except Exception:
        return False


def _clean_allocator_buffers() -> bool:
    """Release cached tbbmalloc thread/global buffers back to the OS (TBBMALLOC_CLEAN_ALL_BUFFERS=1)."""
    try:
        lib = _load_tbbmalloc()
        if lib is None:
            return False
        return lib.scalable_allocation_command(1, None) == 0
    except Exception:
        return False


def _flush_memory() -> None:
    gc.collect()
    _clean_allocator_buffers()


def _clean_and_sharpen_map_normals(
    objects: list[bpy.types.Object],
    *,
    crease_angle_deg: float = 42.0,
) -> dict[str, int]:
    """Remove zero-area stitch faces and sharpen architectural creases on defective map meshes.

    Intact meshes with valid finite unit normals and no zero-area stitch faces are
    left untouched so authored smooth/custom glTF normals on props stay intact.
    """
    stats = {
        "meshes_scanned": 0,
        "meshes_repaired": 0,
        "degenerate_faces": 0,
        "sharp_edges": 0,
    }
    seen: set[int] = set()
    cos_thresh = math.cos(math.radians(float(crease_angle_deg)))

    for obj in objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        mesh = obj.data
        if mesh.library is not None:
            continue
        ptr = mesh.as_pointer()
        if ptr in seen:
            continue
        seen.add(ptr)
        poly_count = len(mesh.polygons)
        if poly_count == 0:
            continue
        stats["meshes_scanned"] += 1

        areas = np.empty(poly_count, dtype=np.float32)
        mesh.polygons.foreach_get("area", areas)
        degen_count = int(np.count_nonzero(areas < 1e-10))

        invalid_normals = 0
        loop_count = len(mesh.loops)
        if loop_count > 0 and hasattr(mesh, "corner_normals"):
            n_buf = np.empty(loop_count * 3, dtype=np.float32)
            mesh.corner_normals.foreach_get("vector", n_buf)
            n_vec = n_buf.reshape(-1, 3)
            finite = np.isfinite(n_vec).all(axis=1)
            norms_sq = np.einsum("ij,ij->i", n_vec, n_vec)
            invalid_normals = int(np.count_nonzero((~finite) | (norms_sq < 1e-8)))

        if degen_count == 0 and invalid_normals == 0:
            continue

        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            before_faces = len(bm.faces)
            bmesh.ops.dissolve_degenerate(bm, dist=1e-5, edges=list(bm.edges))
            zero_faces = [face for face in bm.faces if face.calc_area() < 1e-10]
            if zero_faces:
                bmesh.ops.delete(bm, geom=zero_faces, context="FACES")
            removed = max(degen_count, max(0, before_faces - len(bm.faces)))
            bm.normal_update()
            for face in bm.faces:
                face.smooth = True

            sharp_marked = 0
            for edge in bm.edges:
                if len(edge.link_faces) == 2:
                    n0 = edge.link_faces[0].normal
                    n1 = edge.link_faces[1].normal
                    if n0.length_squared > 1e-12 and n1.length_squared > 1e-12 and n0.dot(n1) <= cos_thresh:
                        edge.smooth = False
                        sharp_marked += 1
                    else:
                        edge.smooth = True

            bm.to_mesh(mesh)
        finally:
            bm.free()

        custom_attr = mesh.attributes.get("custom_normal")
        if custom_attr is not None:
            try:
                mesh.attributes.remove(custom_attr)
            except Exception:
                pass
        mesh.update()
        stats["meshes_repaired"] += 1
        stats["degenerate_faces"] += removed
        stats["sharp_edges"] += sharp_marked

    return stats


def build(glb: Path, out: Path, name: str, extras_path: Path | None = None) -> dict[str, int]:
    _set_allocator_soft_limit()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb), import_shading="NORMALS", disable_bone_shape=True)
    _flush_memory()
    scene = bpy.context.scene
    extras = _read_extras(extras_path)

    if extras is not None and extras.get("lights"):
        # The glTF exporter only carries light_environment, and its node is a
        # stand-in for the entity lump. The entities know every lamp, so the
        # proxy is replaced rather than doubled.
        _remove_gltf_lights()

    objects = list(scene.objects)
    if not any(obj.type == "MESH" for obj in objects):
        raise RuntimeError(f"{glb.name} has no geometry.")

    normals_cleaned = False
    try:
        normal_stats = _clean_and_sharpen_map_normals(objects)
        normals_cleaned = True
        print("MAP normals:", normal_stats)
    except Exception as exc:
        print("MAP normals skipped:", exc)

    animated_members: set[bpy.types.Object] = set()
    animated_armatures = 0
    animated_props: list[dict] = []
    if extras is not None:
        try:
            animated_members, animated_armatures, animated_props = _apply_animations(objects, extras)
        except Exception as exc:  # a single bad prop must never fail a map build
            print("MAP animations skipped:", exc)
    _flush_memory()

    top = bpy.data.collections.new(name)
    top[MAP_NAME_PROP] = name
    scene.collection.children.link(top)
    groups: dict[str, bpy.types.Collection] = {}
    counts: dict[str, int] = {}

    def group_for(group: str) -> bpy.types.Collection:
        if group not in groups:
            collection = bpy.data.collections.new(collection_name(name, group))
            top.children.link(collection)
            if group == ANIMATED:
                collection[ANIMATED_COLLECTION_PROP] = True
            groups[group] = collection
        return groups[group]

    for obj in objects:
        group = _group_for(obj, animated_members)
        target = group_for(group)
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        target.objects.link(obj)
        counts[group] = counts.get(group, 0) + 1

    # Overlays are thin decals lying on other surfaces; their shadows only add noise.
    for obj in groups[OVERLAYS].objects if OVERLAYS in groups else ():
        obj.visible_shadow = False

    sun_energy = 0.0
    if extras is not None and extras.get("lights"):
        counts[LIGHTS] = _add_lights(group_for(LIGHTS), extras["lights"])
        sun_energy = max(
            (float(light.get("energy") or 0.0) for light in extras["lights"] if light.get("kind") == "sun"),
            default=0.0,
        )

    world = _add_sky_world(
        extras.get("sky") if extras is not None else None,
        name,
        sun_energy=sun_energy,
        exposure_info=extras.get("exposure") if extras is not None else None,
    )
    if world is not None:
        top[SKY_WORLD_PROP] = world.name
        top[SKY_EXPOSURE_EV_PROP] = float(world.get(SKY_EXPOSURE_EV_PROP, 0.0))
    probe_worlds = _add_probe_worlds(extras.get("probes") if extras is not None else None, name)
    if probe_worlds:
        top[PROBE_WORLDS_PROP] = json.dumps(probe_worlds, separators=(",", ":"))
    top["cs2rig_light_count"] = counts.get(LIGHTS, 0)
    top[ANIMATED_COUNT_PROP] = int(animated_armatures)
    top[ANIMATED_PROPS_PROP] = json.dumps(animated_props, separators=(",", ":"))
    if extras is not None and extras.get("fog"):
        top[FOG_PROP] = json.dumps(extras["fog"], separators=(",", ":"))
    if normals_cleaned:
        top[NORMALS_CLEANED_PROP] = True
    try:
        wet_count = _add_wetness(top)
        print("MAP wetness:", wet_count, "materials")
    except Exception as exc:  # wetness must never fail a map build
        print("MAP wetness skipped:", exc)
    _flush_memory()
    if extras is not None and extras.get("lightmaps"):
        try:
            stats = _apply_lightmaps(top, extras, name)
            print("MAP lightmaps:", stats)
        except Exception as exc:  # lightmaps must never fail a map build
            print("MAP lightmaps skipped:", exc)
        _flush_memory()
    try:
        shader_stats = _apply_map_shaders(top, extras)
        print("MAP shaders:", shader_stats)
    except Exception as exc:  # shaders must never fail a map build
        print("MAP shaders skipped:", exc)
    _flush_memory()

    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".partial")
    _flush_memory()
    # Textures stay as files next to the .glb; relative paths keep the folder movable.
    bpy.ops.wm.save_as_mainfile(filepath=str(partial), compress=True, relative_remap=True)
    partial.replace(out)
    return counts


def _remove_gltf_lights() -> None:
    for obj in [obj for obj in bpy.context.scene.objects if obj.type == "LIGHT"]:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users == 0:
            bpy.data.lights.remove(data)


# ---------------------------------------------------------------------------
# Animated map props
# ---------------------------------------------------------------------------


def _action_slot(action: bpy.types.Action):
    slots = list(getattr(action, "slots", ()) or ())
    return next((slot for slot in slots if slot.target_id_type == "OBJECT"), slots[0] if slots else None)


def _add_cycles_modifiers(action: bpy.types.Action, slot) -> int:
    """Add CYCLES modifiers to every F-curve of a Blender 5.3 layered action."""
    if action is None or slot is None:
        return 0
    added = 0
    for layer in getattr(action, "layers", ()) or ():
        for strip in getattr(layer, "strips", ()) or ():
            try:
                channelbag = strip.channelbag(slot, ensure=False)
            except TypeError:
                channelbag = strip.channelbag(slot)
            if channelbag is None:
                continue
            for fcurve in channelbag.fcurves:
                if not any(modifier.type == "CYCLES" for modifier in fcurve.modifiers):
                    fcurve.modifiers.new(type="CYCLES")
                    added += 1
    return added


def _set_action_range(action: bpy.types.Action, loop: bool) -> None:
    try:
        frame_range = action.curve_frame_range
    except Exception:
        return
    try:
        action.use_frame_range = True
        action.frame_start = float(frame_range[0])
        action.frame_end = float(frame_range[1])
    except Exception:
        pass
    if hasattr(action, "use_cyclic"):
        try:
            action.use_cyclic = bool(loop)
        except Exception:
            pass


def _import_actions(file: Path) -> dict[str, bpy.types.Action]:
    """Import one prop .glb just to take its actions, then remove its temporary objects."""
    before_objects = set(bpy.data.objects)
    before_actions = set(bpy.data.actions)
    before_armatures = set(bpy.data.armatures)
    before_meshes = set(bpy.data.meshes)
    before_materials = set(bpy.data.materials)
    before_images = set(bpy.data.images)
    before_node_groups = set(bpy.data.node_groups)
    bpy.ops.import_scene.gltf(filepath=str(file), import_shading="NORMALS", disable_bone_shape=True)
    new_objects = [obj for obj in bpy.data.objects if obj not in before_objects]
    actions: dict[str, bpy.types.Action] = {}
    for action in [action for action in bpy.data.actions if action not in before_actions]:
        action.use_fake_user = True  # keep while the temporary objects are removed
        actions[action.name] = action
        if "|" in action.name:
            actions.setdefault(action.name.rsplit("|", 1)[-1], action)
    for obj in new_objects:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is None or getattr(data, "users", 1) > 0:
            continue
        for store_name in ("armatures", "meshes", "cameras", "lights", "curves", "lattices", "speakers"):
            store = getattr(bpy.data, store_name, None)
            if store is None or data.name not in store:
                continue
            try:
                store.remove(data)
            except Exception:
                pass
            break
    for store, before in (
        (bpy.data.armatures, before_armatures),
        (bpy.data.meshes, before_meshes),
        (bpy.data.materials, before_materials),
        (bpy.data.images, before_images),
        (bpy.data.node_groups, before_node_groups),
    ):
        for item in list(store):
            if item in before or getattr(item, "users", 0) > 0:
                continue
            try:
                store.remove(item)
            except Exception:
                pass
    return actions


def _apply_animations(objects: list[bpy.types.Object], extras: dict) -> tuple[set[bpy.types.Object], int, list[dict]]:
    """Assign real skeletal clips to matched animated prop armatures.

    Returns `(animated_members, animated_armature_count, prop_summary_list)`.
    Unmatched props stay static in Geometry; an export/clip failure is skipped.
    """
    raw_props = extras.get("animated_props") if isinstance(extras, dict) else None
    if not raw_props:
        return set(), 0, []
    props: list[maplive.AnimatedProp] = []
    for data in raw_props:
        prop = maplive.AnimatedProp.from_dict(data) if isinstance(data, dict) else None
        if prop is not None and prop.model:
            props.append(prop)
    if not props:
        return set(), 0, []

    action_maps: dict[str, dict[str, bpy.types.Action]] = {}
    imported_names: set[str] = set()
    for model in maplive.unique_prop_models(props):
        file = next((prop.file for prop in props if prop.model == model and prop.file), "")
        if not file:
            continue
        path = Path(file)
        if not path.is_file():
            continue
        actions = _import_actions(path)
        imported_names.update(action.name for action in actions.values())
        if actions:
            action_maps[model] = actions
    if not action_maps:
        return set(), 0, []

    candidates = [(obj.name, tuple(obj.matrix_world.translation)) for obj in objects if obj.type == "ARMATURE"]
    matches = maplive.match_props(props, candidates)
    members: set[bpy.types.Object] = set()
    summaries: list[dict] = []
    assigned_names: set[str] = set()
    armature_count = 0
    for prop_index, armature_name in matches:
        prop = props[prop_index]
        actions = action_maps.get(prop.model)
        if not actions:
            continue
        chosen = maplive.choose_clip(list(actions.keys()), prop.clip)
        if chosen is None:
            print("MAP prop clip not found:", prop.model, prop.clip)
            continue
        armature = bpy.data.objects.get(armature_name)
        if armature is None or armature.type != "ARMATURE":
            continue
        action = actions[chosen]
        animation_data = armature.animation_data_create()
        for track in list(getattr(animation_data, "nla_tracks", ())):
            animation_data.nla_tracks.remove(track)
        animation_data.action = action
        slot = _action_slot(action)
        if slot is not None:
            animation_data.action_slot = slot
        if prop.loop:
            _add_cycles_modifiers(action, animation_data.action_slot)
        _set_action_range(action, prop.loop)
        armature[PROP_MODEL_PROP] = prop.model
        armature[PROP_CLIP_PROP] = action.name
        armature[PROP_LOOP_PROP] = bool(prop.loop)
        members.add(armature)
        for child in armature.children_recursive:
            members.add(child)
        assigned_names.add(action.name)
        armature_count += 1
        summary = prop.as_dict()
        summary["armature"] = armature.name
        summary["action"] = action.name
        summaries.append(summary)
    for action in list(bpy.data.actions):
        if action.name not in imported_names:
            continue
        action.use_fake_user = False
        if action.name in assigned_names:
            continue
        if getattr(action, "users", 0) == 0:
            try:
                bpy.data.actions.remove(action)
            except Exception:
                pass
    summaries.sort(key=lambda item: str(item.get("armature", "")))
    return members, armature_count, summaries


# ---------------------------------------------------------------------------
# Shared CS2_Live_Wetness node group
# ---------------------------------------------------------------------------


def _output(node: bpy.types.Node, *names: str):
    for name in names:
        socket = node.outputs.get(name)
        if socket is not None:
            return socket
    raise KeyError(names[0])


def _mix_socket(sockets, identifier: str):
    for socket in sockets:
        if socket.identifier == identifier:
            return socket
    raise KeyError(identifier)


def _make_wetness_group() -> bpy.types.ShaderNodeTree:
    """Build the single shared ShaderNodeTree that drives every wet map surface.

    Implements VRF wetness.slang DarkenWetAlbedo, puddle roughness (0.02), and
    water dielectric reflectance (0.035 -> Specular IOR Level 0.4375), while
    remaining exact mathematical identity when cs2_wetness == 0.0.
    """
    group = bpy.data.node_groups.new(WETNESS_GROUP_NAME, "ShaderNodeTree")
    group.use_fake_user = True
    interface = group.interface
    sockets = (
        ("Base Color", "NodeSocketColor"),
        ("Roughness", "NodeSocketFloat"),
        ("Normal", "NodeSocketVector"),
        ("Coat Weight", "NodeSocketFloat"),
        ("Specular IOR Level", "NodeSocketFloat"),
    )
    defaults = {
        "Base Color": (0.8, 0.8, 0.8, 1.0),
        "Roughness": 0.5,
        "Normal": (0.0, 0.0, 1.0),
        "Coat Weight": 0.0,
        "Specular IOR Level": 0.5,
    }
    for name, kind in sockets:
        socket = interface.new_socket(name=name, in_out="INPUT", socket_type=kind)
        try:
            socket.default_value = defaults[name]
        except (AttributeError, TypeError, ValueError):
            pass
    for name, kind in sockets:
        interface.new_socket(name=name, in_out="OUTPUT", socket_type=kind)

    nodes = group.nodes
    links = group.links
    group_in = nodes.new("NodeGroupInput")
    group_in.name = "Wetness Inputs"
    group_in.location = (-1020, 0)
    group_out = nodes.new("NodeGroupOutput")
    group_out.name = "Wetness Outputs"
    group_out.location = (960, 0)

    # wet = clamp(View Layer "cs2_wetness", 0, 1)
    attribute = nodes.new("ShaderNodeAttribute")
    attribute.name = "Wetness Attribute"
    attribute.attribute_type = "VIEW_LAYER"
    attribute.attribute_name = WETNESS_ATTR
    attribute.location = (-840, 340)
    wet_clamp = nodes.new("ShaderNodeClamp")
    wet_clamp.name = "Wetness Clamp"
    wet_clamp.location = (-640, 340)
    wet_clamp.inputs["Min"].default_value = 0.0
    wet_clamp.inputs["Max"].default_value = 1.0
    links.new(_output(attribute, "Factor", "Fac"), wet_clamp.inputs["Value"])
    wet = wet_clamp.outputs["Result"]

    geometry = nodes.new("ShaderNodeNewGeometry")
    geometry.name = "Wetness Geometry"
    geometry.location = (-840, -100)

    # up_mask: floor-only MapRange on world-space N.z (0.82..0.96)
    normal_sep = nodes.new("ShaderNodeSeparateXYZ")
    normal_sep.name = "Wetness Normal Z"
    normal_sep.location = (-640, -40)
    links.new(geometry.outputs["Normal"], normal_sep.inputs["Vector"])
    up_range = nodes.new("ShaderNodeMapRange")
    up_range.name = "Wetness Up Mask"
    up_range.clamp = True
    up_range.location = (-440, -40)
    up_range.inputs["From Min"].default_value = 0.82
    up_range.inputs["From Max"].default_value = 0.96
    up_range.inputs["To Min"].default_value = 0.0
    up_range.inputs["To Max"].default_value = 1.0
    links.new(normal_sep.outputs["Z"], up_range.inputs["Value"])
    up_mask = up_range.outputs["Result"]

    # puddle: world-space noise mask above 0.52..0.62, on upward faces while wet
    noise = nodes.new("ShaderNodeTexNoise")
    noise.name = "Wetness Puddle Noise"
    noise.noise_dimensions = "3D"
    noise.location = (-640, -360)
    noise.inputs["Scale"].default_value = 0.35
    noise.inputs["Detail"].default_value = 2.0
    noise.inputs["Roughness"].default_value = 0.5
    links.new(geometry.outputs["Position"], noise.inputs["Vector"])
    puddle_range = nodes.new("ShaderNodeMapRange")
    puddle_range.name = "Wetness Puddle Mask"
    puddle_range.clamp = True
    puddle_range.location = (-440, -360)
    puddle_range.inputs["From Min"].default_value = 0.52
    puddle_range.inputs["From Max"].default_value = 0.62
    puddle_range.inputs["To Min"].default_value = 0.0
    puddle_range.inputs["To Max"].default_value = 1.0
    links.new(_output(noise, "Factor", "Fac"), puddle_range.inputs["Value"])
    puddle_noise = puddle_range.outputs["Result"]

    wet_floor = nodes.new("ShaderNodeMath")
    wet_floor.name = "Wetness Wet Floor"
    wet_floor.operation = "MULTIPLY"
    wet_floor.location = (-200, -120)
    links.new(wet, wet_floor.inputs[0])
    links.new(up_mask, wet_floor.inputs[1])
    puddle = nodes.new("ShaderNodeMath")
    puddle.name = "Wetness Puddle"
    puddle.operation = "MULTIPLY"
    puddle.location = (0, -240)
    links.new(puddle_noise, puddle.inputs[0])
    links.new(wet_floor.outputs[0], puddle.inputs[1])
    puddle_fac = puddle.outputs[0]

    # Base Color: VRF wetness.slang DarkenWetAlbedo
    # mix(albedo, pow(max(albedo, 0), 1.3) * 0.8, clamp(pow(max(albedo, 0), 0.25) * wet * roughness * 8.0, 0, 1))
    wet_rough = nodes.new("ShaderNodeMath")
    wet_rough.name = "Wetness Wet Roughness Scale"
    wet_rough.operation = "MULTIPLY"
    wet_rough.location = (-420, 560)
    links.new(wet, wet_rough.inputs[0])
    links.new(group_in.outputs["Roughness"], wet_rough.inputs[1])
    wet_rough_8 = nodes.new("ShaderNodeMath")
    wet_rough_8.name = "Wetness Darken Scale"
    wet_rough_8.operation = "MULTIPLY"
    wet_rough_8.location = (-220, 560)
    links.new(wet_rough.outputs[0], wet_rough_8.inputs[0])
    wet_rough_8.inputs[1].default_value = 8.0

    alb_sep = nodes.new("ShaderNodeSeparateColor")
    alb_sep.name = "Wetness Albedo Split"
    alb_sep.location = (-420, 400)
    links.new(group_in.outputs["Base Color"], alb_sep.inputs["Color"])
    alb_comb = nodes.new("ShaderNodeCombineColor")
    alb_comb.name = "Wetness Base Color"
    alb_comb.location = (560, 420)
    for idx, ch in enumerate(("Red", "Green", "Blue")):
        y = 520 - idx * 110
        pos = nodes.new("ShaderNodeMath")
        pos.operation = "MAXIMUM"
        pos.location = (-200, y)
        links.new(alb_sep.outputs[ch], pos.inputs[0])
        pos.inputs[1].default_value = 0.0

        pow_dark = nodes.new("ShaderNodeMath")
        pow_dark.operation = "POWER"
        pow_dark.location = (0, y + 30)
        links.new(pos.outputs[0], pow_dark.inputs[0])
        pow_dark.inputs[1].default_value = 1.3

        dark_val = nodes.new("ShaderNodeMath")
        dark_val.operation = "MULTIPLY"
        dark_val.location = (180, y + 30)
        links.new(pow_dark.outputs[0], dark_val.inputs[0])
        dark_val.inputs[1].default_value = 0.8

        pow_fac = nodes.new("ShaderNodeMath")
        pow_fac.operation = "POWER"
        pow_fac.location = (0, y - 30)
        links.new(pos.outputs[0], pow_fac.inputs[0])
        pow_fac.inputs[1].default_value = 0.25

        fac_mul = nodes.new("ShaderNodeMath")
        fac_mul.operation = "MULTIPLY"
        fac_mul.use_clamp = True
        fac_mul.location = (180, y - 30)
        links.new(pow_fac.outputs[0], fac_mul.inputs[0])
        links.new(wet_rough_8.outputs[0], fac_mul.inputs[1])

        ch_mix = nodes.new("ShaderNodeMix")
        ch_mix.data_type = "FLOAT"
        ch_mix.clamp_factor = True
        ch_mix.location = (360, y)
        links.new(fac_mul.outputs[0], _mix_socket(ch_mix.inputs, "Factor_Float"))
        links.new(alb_sep.outputs[ch], _mix_socket(ch_mix.inputs, "A_Float"))
        links.new(dark_val.outputs[0], _mix_socket(ch_mix.inputs, "B_Float"))
        links.new(_mix_socket(ch_mix.outputs, "Result_Float"), alb_comb.inputs[ch])
    links.new(alb_comb.outputs["Color"], group_out.inputs["Base Color"])

    # Roughness: Mix(FLOAT, puddle, Mix(FLOAT, wet*0.85, Roughness, 0.08), 0.02)
    rough_factor = nodes.new("ShaderNodeMath")
    rough_factor.name = "Wetness Rough Factor"
    rough_factor.operation = "MULTIPLY"
    rough_factor.location = (-200, 120)
    links.new(wet, rough_factor.inputs[0])
    rough_factor.inputs[1].default_value = 0.85
    rough_inner = nodes.new("ShaderNodeMix")
    rough_inner.name = "Wetness Wet Roughness"
    rough_inner.data_type = "FLOAT"
    rough_inner.location = (40, 120)
    links.new(rough_factor.outputs[0], _mix_socket(rough_inner.inputs, "Factor_Float"))
    links.new(group_in.outputs["Roughness"], _mix_socket(rough_inner.inputs, "A_Float"))
    _mix_socket(rough_inner.inputs, "B_Float").default_value = 0.08
    rough_outer = nodes.new("ShaderNodeMix")
    rough_outer.name = "Wetness Puddle Roughness"
    rough_outer.data_type = "FLOAT"
    rough_outer.location = (460, 120)
    links.new(puddle_fac, _mix_socket(rough_outer.inputs, "Factor_Float"))
    links.new(_mix_socket(rough_inner.outputs, "Result_Float"), _mix_socket(rough_outer.inputs, "A_Float"))
    _mix_socket(rough_outer.inputs, "B_Float").default_value = 0.02
    links.new(_mix_socket(rough_outer.outputs, "Result_Float"), group_out.inputs["Roughness"])

    # Normal: Mix(VECTOR, Factor=puddle, A=Normal, B=Geometry.Normal) in WORLD space
    normal_mix = nodes.new("ShaderNodeMix")
    normal_mix.name = "Wetness Flat Normal"
    normal_mix.data_type = "VECTOR"
    normal_mix.location = (460, -180)
    links.new(puddle_fac, _mix_socket(normal_mix.inputs, "Factor_Float"))
    links.new(group_in.outputs["Normal"], _mix_socket(normal_mix.inputs, "A_Vector"))
    links.new(geometry.outputs["Normal"], _mix_socket(normal_mix.inputs, "B_Vector"))
    links.new(_mix_socket(normal_mix.outputs, "Result_Vector"), group_out.inputs["Normal"])

    # Coat Weight: Maximum(Coat Weight, wet*0.35)
    coat_factor = nodes.new("ShaderNodeMath")
    coat_factor.name = "Wetness Coat Factor"
    coat_factor.operation = "MULTIPLY"
    coat_factor.location = (-200, -540)
    links.new(wet, coat_factor.inputs[0])
    coat_factor.inputs[1].default_value = 0.35
    coat_max = nodes.new("ShaderNodeMath")
    coat_max.name = "Wetness Coat Weight"
    coat_max.operation = "MAXIMUM"
    coat_max.location = (460, -540)
    links.new(group_in.outputs["Coat Weight"], coat_max.inputs[0])
    links.new(coat_factor.outputs[0], coat_max.inputs[1])
    links.new(coat_max.outputs[0], group_out.inputs["Coat Weight"])

    # Specular IOR Level: pull toward water reflectance 0.035 (0.035 / 0.08 = 0.4375) when wet
    spec_mix = nodes.new("ShaderNodeMix")
    spec_mix.name = "Wetness Specular IOR Level"
    spec_mix.data_type = "FLOAT"
    spec_mix.clamp_factor = True
    spec_mix.location = (460, -700)
    links.new(wet, _mix_socket(spec_mix.inputs, "Factor_Float"))
    links.new(group_in.outputs["Specular IOR Level"], _mix_socket(spec_mix.inputs, "A_Float"))
    _mix_socket(spec_mix.inputs, "B_Float").default_value = 0.4375
    links.new(_mix_socket(spec_mix.outputs, "Result_Float"), group_out.inputs["Specular IOR Level"])
    return group


def _inject_wetness(material: bpy.types.Material, group: bpy.types.ShaderNodeTree) -> bool:
    if material is None or material.get(WETNESS_MATERIAL_PROP):
        return False
    if material.get(MAP_SHADER_KIND_PROP) in ("glass", "water"):
        return False
    lowered = material.name.lower()
    if any(word in lowered for word in WETNESS_SKIP_WORDS):
        return False
    if getattr(material, "surface_render_method", "") == "BLENDED":
        return False
    tree = material.node_tree
    if tree is None:
        return False
    principled = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if principled is None:
        return False
    transmission = principled.inputs.get("Transmission Weight")
    if transmission is not None and (transmission.is_linked or float(transmission.default_value) > 0.0):
        return False
    alpha = principled.inputs.get("Alpha")
    if alpha is not None and alpha.is_linked:
        return False
    if any(node.type == "GROUP" and node.node_tree == group for node in tree.nodes):
        return False

    node = tree.nodes.new("ShaderNodeGroup")
    node.name = WETNESS_GROUP_NAME
    node.label = WETNESS_GROUP_NAME
    node.node_tree = group
    node.location = (principled.location.x - 260.0, principled.location.y)
    links = tree.links
    for socket_name in ("Base Color", "Roughness", "Normal", "Coat Weight", "Specular IOR Level"):
        target = principled.inputs.get(socket_name)
        source_in = node.inputs.get(socket_name)
        source_out = node.outputs.get(socket_name)
        if target is None or source_in is None or source_out is None:
            continue
        if target.is_linked:
            link = target.links[0]
            upstream = link.from_socket
            links.remove(link)
            links.new(upstream, source_in)
        elif socket_name == "Base Color":
            constant = tree.nodes.new("ShaderNodeRGB")
            constant.name = "Wetness Input Base Color"
            constant.location = (principled.location.x - 500.0, principled.location.y + 120.0)
            values = tuple(target.default_value)
            if len(values) == 3:
                values = (*values, 1.0)
            constant.outputs[0].default_value = values
            links.new(constant.outputs[0], source_in)
        elif socket_name == "Roughness":
            constant = tree.nodes.new("ShaderNodeValue")
            constant.name = "Wetness Input Roughness"
            constant.location = (principled.location.x - 500.0, principled.location.y)
            constant.outputs[0].default_value = float(target.default_value)
            links.new(constant.outputs[0], source_in)
        elif socket_name == "Normal":
            constant = tree.nodes.new("ShaderNodeNewGeometry")
            constant.name = "Wetness Input Normal"
            constant.location = (principled.location.x - 500.0, principled.location.y - 120.0)
            links.new(constant.outputs["Normal"], source_in)
        elif socket_name == "Coat Weight":
            constant = tree.nodes.new("ShaderNodeValue")
            constant.name = "Wetness Input Coat Weight"
            constant.location = (principled.location.x - 500.0, principled.location.y - 240.0)
            constant.outputs[0].default_value = float(target.default_value)
            links.new(constant.outputs[0], source_in)
        elif socket_name == "Specular IOR Level":
            constant = tree.nodes.new("ShaderNodeValue")
            constant.name = "Wetness Input Specular IOR Level"
            constant.location = (principled.location.x - 500.0, principled.location.y - 360.0)
            constant.outputs[0].default_value = float(target.default_value)
            links.new(constant.outputs[0], source_in)
        else:
            continue
        links.new(source_out, target)
    material[WETNESS_MATERIAL_PROP] = 1
    return True


def _add_wetness(top: bpy.types.Collection) -> int:
    group = _make_wetness_group()
    injected = 0
    for material in list(bpy.data.materials):
        try:
            if _inject_wetness(material, group):
                injected += 1
        except Exception as exc:
            print("MAP wetness material skipped:", material.name, exc)
    top[WETNESS_READY_PROP] = True
    return injected


# ---------------------------------------------------------------------------
# Shared CS2_Live_Lightmap node group and baked lightmap pass
# ---------------------------------------------------------------------------


def _math(nodes, links, operation: str, a=None, b=None, c=None, *, name: str = "", label: str = ""):
    node = nodes.new("ShaderNodeMath")
    node.operation = operation
    if name:
        node.name = name
    if label:
        node.label = label
    for index, value in enumerate((a, b, c)):
        if value is None:
            continue
        if isinstance(value, (int, float)):
            node.inputs[index].default_value = float(value)
        else:
            links.new(value, node.inputs[index])
    return node.outputs[0]


def _view_layer_attr(nodes, name: str, attr_name: str, *, label: str = ""):
    node = nodes.new("ShaderNodeAttribute")
    node.name = name
    node.label = label or name
    node.attribute_type = "VIEW_LAYER"
    node.attribute_name = attr_name
    return _output(node, "Fac", "Factor")


def _value(nodes, name: str, value: float, *, label: str = "", location: tuple[float, float] | None = None):
    node = nodes.new("ShaderNodeValue")
    node.name = name
    node.label = label or name
    node.outputs[0].default_value = float(value)
    if location is not None:
        node.location = location
    return node.outputs[0]


def _lightmap_group_interface(group: bpy.types.ShaderNodeTree) -> None:
    """Keep the stable group sockets and add the tangent-space normal input."""
    sockets = (
        ("Base Color", "NodeSocketColor", (0.8, 0.8, 0.8, 1.0), "INPUT"),
        ("Alpha", "NodeSocketFloat", 1.0, "INPUT"),
        ("Normal TS", "NodeSocketVector", (0.0, 0.0, 1.0), "INPUT"),
        ("Emission", "NodeSocketColor", None, "OUTPUT"),
        ("Strength", "NodeSocketFloat", None, "OUTPUT"),
    )
    existing = {
        (item.in_out, item.name)
        for item in group.interface.items_tree
        if getattr(item, "item_type", "SOCKET") == "SOCKET"
    }
    for name, kind, default, in_out in sockets:
        if (in_out, name) in existing:
            continue
        socket = group.interface.new_socket(name=name, in_out=in_out, socket_type=kind)
        if default is not None:
            try:
                socket.default_value = default
            except (AttributeError, TypeError, ValueError):
                pass


def _build_lightmap_group(group: bpy.types.ShaderNodeTree, image: bpy.types.Image, directional_image=None) -> None:
    """(Re)build the shared `CS2_Live_Lightmap` nodes in place.

    `Emission = Base Color * Irradiance * DirectionalShade * ContactAO`, with
    `Strength = gain * calibration * cs2_lightmap * cs2rig_has_lightmap * Alpha * ray gate`.
    The directional shade uses CS2's directional_irradiance atlas so normal maps
    and micro-detail shade from the baked dominant light (exactly 1 for a flat
    normal map). At `cs2_lightmap == 0` the strength is exactly 0, so the
    material is mathematically identical to the unpatched one.
    """
    nodes = group.nodes
    links = group.links
    nodes.clear()
    group_in = nodes.new("NodeGroupInput")
    group_in.name = "Lightmap Inputs"
    group_in.location = (-980.0, 160.0)
    group_out = nodes.new("NodeGroupOutput")
    group_out.name = "Lightmap Outputs"
    group_out.location = (1020.0, 80.0)

    # UV -> packed irradiance EXR
    uv = nodes.new("ShaderNodeUVMap")
    uv.name = "Lightmap UV"
    uv.uv_map = LIGHTMAP_UV
    uv.location = (-760.0, 360.0)
    texture = nodes.new("ShaderNodeTexImage")
    texture.name = "Lightmap Irradiance"
    texture.label = "CS2 Irradiance"
    texture.image = image
    texture.interpolation = "Linear"
    texture.extension = "EXTEND"
    texture.location = (-520.0, 360.0)
    links.new(uv.outputs["UV"], texture.inputs["Vector"])
    shaded = texture.outputs["Color"]

    # Directional irradiance: Valve's normal-aware shade for game version 2.
    if directional_image is not None:
        directional = nodes.new("ShaderNodeTexImage")
        directional.name = "Lightmap Directional"
        directional.label = "CS2 Directional"
        directional.image = directional_image
        directional.interpolation = "Linear"
        directional.extension = "EXTEND"
        directional.location = (-520.0, 720.0)
        links.new(uv.outputs["UV"], directional.inputs["Vector"])
        sep = nodes.new("ShaderNodeSeparateColor")
        sep.name = "Lightmap Direction Split"
        sep.location = (-280.0, 720.0)
        links.new(directional.outputs["Color"], sep.inputs[0])
        dir_x = _math(nodes, links, "MULTIPLY_ADD", sep.outputs[0], 2.0, -1.0, name="Lightmap Dir X")
        dir_y = _math(nodes, links, "MULTIPLY_ADD", sep.outputs[1], 2.0, -1.0, name="Lightmap Dir Y")
        x2 = _math(nodes, links, "MULTIPLY", dir_x, dir_x, name="Lightmap Dir X2")
        y2 = _math(nodes, links, "MULTIPLY", dir_y, dir_y, name="Lightmap Dir Y2")
        xy2 = _math(nodes, links, "ADD", x2, y2, name="Lightmap Dir XY2")
        one_minus = _math(nodes, links, "SUBTRACT", 1.0, xy2, name="Lightmap Dir 1-XY2")
        dir_z2 = _math(nodes, links, "MAXIMUM", one_minus, 1e-4, name="Lightmap Dir Z2")
        dir_z = _math(nodes, links, "SQRT", dir_z2, name="Lightmap Dir Z")
        normal_split = nodes.new("ShaderNodeSeparateXYZ")
        normal_split.name = "Lightmap Normal Split"
        normal_split.location = (-280.0, 480.0)
        links.new(group_in.outputs["Normal TS"], normal_split.inputs[0])
        dot_x = _math(nodes, links, "MULTIPLY", dir_x, normal_split.outputs[0], name="Lightmap Dot X")
        dot_xy = _math(nodes, links, "MULTIPLY_ADD", dir_y, normal_split.outputs[1], dot_x, name="Lightmap Dot XY")
        dot = _math(nodes, links, "MULTIPLY_ADD", dir_z, normal_split.outputs[2], dot_xy, name="Lightmap Dot")
        dot_pos = _math(nodes, links, "MAXIMUM", dot, 0.0, name="Lightmap Dot Positive")
        ratio = _math(nodes, links, "DIVIDE", dot_pos, dir_z, name="Lightmap Dir Ratio")
        one_minus_d = _math(nodes, links, "SUBTRACT", 1.0, sep.outputs[2], name="Lightmap Dir One Minus D")
        weighted_ratio = _math(nodes, links, "MULTIPLY", sep.outputs[2], ratio, name="Lightmap Dir Weighted Ratio")
        shade = _math(nodes, links, "ADD", one_minus_d, weighted_ratio, name="Lightmap Dir Shade Raw")
        lo, hi = maplightmaps.LIGHTMAP_DIRECTIONAL_CLAMP
        shade = _math(nodes, links, "MINIMUM", shade, hi, name="Lightmap Dir Shade Max")
        shade = _math(nodes, links, "MAXIMUM", shade, lo, name="Lightmap Dir Shade Clamped")
        direction_strength = _value(
            nodes,
            "Lightmap Direction Strength",
            maplightmaps.LIGHTMAP_DIRECTIONAL_STRENGTH,
            location=(-280.0, 980.0),
        )
        shade_minus_one = _math(nodes, links, "SUBTRACT", shade, 1.0, name="Lightmap Dir Shade Minus1")
        shade = _math(nodes, links, "MULTIPLY_ADD", shade_minus_one, direction_strength, 1.0, name="Lightmap Dir Shade")
        shade_rgb = nodes.new("ShaderNodeCombineColor")
        shade_rgb.name = "Lightmap Dir Shade RGB"
        shade_rgb.mode = "RGB"
        shade_rgb.location = (-40.0, 760.0)
        for index in range(3):
            links.new(shade, shade_rgb.inputs[index])
        directional_mix = nodes.new("ShaderNodeMix")
        directional_mix.name = "Lightmap Directional Apply"
        directional_mix.data_type = "RGBA"
        directional_mix.blend_type = "MULTIPLY"
        directional_mix.clamp_factor = True
        directional_mix.location = (140.0, 580.0)
        _mix_socket(directional_mix.inputs, "Factor_Float").default_value = 1.0
        links.new(texture.outputs["Color"], _mix_socket(directional_mix.inputs, "A_Color"))
        links.new(shade_rgb.outputs[0], _mix_socket(directional_mix.inputs, "B_Color"))
        shaded = _mix_socket(directional_mix.outputs, "Result_Color")

    # Emission colour = Base Color * Irradiance * Directional Shade
    multiply = nodes.new("ShaderNodeMix")
    multiply.name = "Lightmap Albedo x Irradiance"
    multiply.data_type = "RGBA"
    multiply.blend_type = "MULTIPLY"
    multiply.clamp_factor = True
    multiply.location = (360.0, 360.0)
    _mix_socket(multiply.inputs, "Factor_Float").default_value = 1.0
    links.new(group_in.outputs["Base Color"], _mix_socket(multiply.inputs, "A_Color"))
    links.new(shaded, _mix_socket(multiply.inputs, "B_Color"))
    emission = _mix_socket(multiply.outputs, "Result_Color")

    # Contact AO grounds small details and dynamic objects on top of the bake.
    ao = nodes.new("ShaderNodeAmbientOcclusion")
    ao.name = "Lightmap Contact AO"
    ao.label = "CS2 Contact AO"
    ao.samples = 8
    ao.inside = False
    ao.only_local = False
    ao.inputs["Distance"].default_value = maplightmaps.LIGHTMAP_AO_DISTANCE
    ao.location = (360.0, 40.0)
    ao_factor = _value(nodes, "Lightmap AO Factor", maplightmaps.LIGHTMAP_AO_FACTOR, location=(360.0, -180.0))
    ao_base = _math(nodes, links, "SUBTRACT", 1.0, ao_factor, name="Lightmap AO Base")
    ao_term = _math(nodes, links, "MULTIPLY_ADD", _output(ao, "AO"), ao_factor, ao_base, name="Lightmap AO Term")
    ao_rgb = nodes.new("ShaderNodeCombineColor")
    ao_rgb.name = "Lightmap AO RGB"
    ao_rgb.mode = "RGB"
    ao_rgb.location = (580.0, 60.0)
    for index in range(3):
        links.new(ao_term, ao_rgb.inputs[index])
    ao_mix = nodes.new("ShaderNodeMix")
    ao_mix.name = "Lightmap AO Apply"
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    ao_mix.clamp_factor = True
    ao_mix.location = (760.0, 300.0)
    _mix_socket(ao_mix.inputs, "Factor_Float").default_value = 1.0
    links.new(emission, _mix_socket(ao_mix.inputs, "A_Color"))
    links.new(ao_rgb.outputs[0], _mix_socket(ao_mix.inputs, "B_Color"))
    links.new(_mix_socket(ao_mix.outputs, "Result_Color"), group_out.inputs["Emission"])

    # Strength = calibration * cs2_lightmap * has_lightmap * Alpha * ray gate
    view_strength = _view_layer_attr(nodes, "Lightmap Strength Attribute", LIGHTMAP_ATTR)
    object_mask = nodes.new("ShaderNodeAttribute")
    object_mask.name = "Lightmap Object Mask"
    object_mask.attribute_type = "OBJECT"
    object_mask.attribute_name = LIGHTMAP_OBJECT_PROP
    object_mask.location = (-860.0, -120.0)
    mask = _output(object_mask, "Fac", "Factor")
    s1 = _math(nodes, links, "MULTIPLY", view_strength, mask, name="Lightmap Masked Strength")
    s2 = _math(nodes, links, "MULTIPLY", s1, group_in.outputs["Alpha"], name="Lightmap Alpha Strength")

    light_path = nodes.new("ShaderNodeLightPath")
    light_path.name = "Lightmap Ray Gate"
    light_path.location = (-860.0, -360.0)
    bounce = _view_layer_attr(nodes, "Lightmap Bounce Attribute", LIGHTMAP_BOUNCE_ATTR)
    diffuse = _math(
        nodes,
        links,
        "MULTIPLY",
        _output(light_path, "Is Diffuse Ray"),
        bounce,
        name="Lightmap Diffuse Bounce",
    )
    rays = _math(
        nodes,
        links,
        "ADD",
        _output(light_path, "Is Camera Ray"),
        _output(light_path, "Is Glossy Ray"),
        name="Lightmap Camera and Glossy",
    )
    ray_sum = _math(nodes, links, "ADD", rays, diffuse, name="Lightmap Ray Sum")
    gate = _math(nodes, links, "MINIMUM", ray_sum, 1.0, name="Lightmap Ray Gate Value")
    strength = _math(nodes, links, "MULTIPLY", s2, gate, name="Lightmap Final Strength")
    calibration = _value(
        nodes,
        "Lightmap Calibration",
        maplightmaps.LIGHTMAP_CALIBRATION,
        location=(120.0, -620.0),
    )
    calibrated = _math(nodes, links, "MULTIPLY", strength, calibration, name="Lightmap Calibrated Strength")
    # Engine gain: 1.0 in Cycles; EEVEE sets LIGHTMAP_GAIN_ATTR higher because it has no bounce GI.
    # A missing attribute reads 0 from VIEW_LAYER, so treat <= 0 as the neutral 1.0.
    gain_attr = _view_layer_attr(nodes, "Lightmap Gain Attribute", LIGHTMAP_GAIN_ATTR)
    gain_set = _math(nodes, links, "GREATER_THAN", gain_attr, 1e-4, name="Lightmap Gain Set")
    gain_default = _math(nodes, links, "SUBTRACT", 1.0, gain_set, name="Lightmap Gain Default")
    gain = _math(nodes, links, "ADD", gain_attr, gain_default, name="Lightmap Gain")
    gained = _math(nodes, links, "MULTIPLY", calibrated, gain, name="Lightmap Final Output Strength")
    links.new(gained, group_out.inputs["Strength"])


def _make_lightmap_group(image: bpy.types.Image, directional_image=None) -> bpy.types.ShaderNodeTree:
    """Create and build the shared CS2 live lightmap node group."""
    group = bpy.data.node_groups.new(LIGHTMAP_GROUP_NAME, "ShaderNodeTree")
    group.use_fake_user = True
    _lightmap_group_interface(group)
    _build_lightmap_group(group, image, directional_image)
    group[LIGHTMAP_GROUP_VERSION_PROP] = int(LIGHTMAP_GROUP_VERSION)
    return group


def _rebuild_lightmap_group(group: bpy.types.ShaderNodeTree, image: bpy.types.Image, directional_image=None) -> None:
    """Refresh an existing group in place so linked materials keep pointing at it."""
    group.use_fake_user = True
    _lightmap_group_interface(group)
    _build_lightmap_group(group, image, directional_image)
    group[LIGHTMAP_GROUP_VERSION_PROP] = int(LIGHTMAP_GROUP_VERSION)


def _pack_directional_image(image_name: str, source_path: Path) -> bpy.types.Image:
    """Pack S2V's raw directional-irradiance PNG (RG = tangent direction, B = weight)."""
    image = bpy.data.images.load(str(source_path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
    except TypeError:
        pass
    old = bpy.data.images.get(image_name)
    if old is not None and old != image:
        try:
            old.user_remap(image)
        except Exception:
            pass
        try:
            bpy.data.images.remove(old)
        except Exception:
            pass
    image.name = image_name
    image.pack()
    return image


def _encode_irradiance(image_name: str, source_path: Path, res: int) -> bpy.types.Image:
    """Re-encode S2V's float32 irradiance EXR as a half-float DWAA EXR and pack it."""
    encoded_path = Path(source_path).with_name(f"irradiance_{int(res)}_half_dwaa.exr")
    source = bpy.data.images.load(str(source_path), check_existing=False)
    try:
        try:
            source.colorspace_settings.name = "Linear Rec.709"
        except TypeError:
            pass
        width, height = source.size
        if width != res or height != res:
            image = source.copy()
            image.scale(int(res), int(res))
            bpy.data.images.remove(source)
            source = None
        else:
            image = source
        scene = bpy.context.scene
        settings = scene.render.image_settings
        previous = (
            settings.file_format,
            settings.color_mode,
            settings.color_depth,
            settings.exr_codec,
        )
        settings.file_format = "OPEN_EXR"
        settings.color_mode = "RGB"
        settings.color_depth = "16"
        settings.exr_codec = "DWAA"
        try:
            image.save_render(str(encoded_path), scene=scene)
        finally:
            settings.file_format, settings.color_mode, settings.color_depth, settings.exr_codec = previous
    finally:
        for leftover in (source,):
            if leftover is not None:
                try:
                    bpy.data.images.remove(leftover)
                except Exception:
                    pass
        try:
            if "image" in locals() and image is not None:
                bpy.data.images.remove(image)
        except Exception:
            pass
    encoded = bpy.data.images.load(str(encoded_path), check_existing=False)
    try:
        encoded.colorspace_settings.name = "Linear Rec.709"
    except TypeError:
        pass
    old = bpy.data.images.get(image_name)
    if old is not None and old != encoded:
        try:
            old.user_remap(encoded)
        except Exception:
            pass
        try:
            bpy.data.images.remove(old)
        except Exception:
            pass
    encoded.name = image_name
    encoded[LIGHTMAP_RES_PROP] = int(res)
    encoded.pack()
    return encoded


def _nolm_material(material: bpy.types.Material) -> bpy.types.Material:
    """A lightmap-free copy of a material for an unlightmapped mesh."""
    if material.name.endswith(NOLM_MATERIAL_SUFFIX):
        return material
    target = f"{material.name}{NOLM_MATERIAL_SUFFIX}"
    existing = bpy.data.materials.get(target)
    if existing is not None and existing != material:
        return existing
    copy = material.copy()
    copy.name = target
    copy.use_fake_user = False
    copy[NOLM_MATERIAL_PROP] = True
    return copy


def _normal_map_color_socket(principled):
    """The tangent-space normal colour socket feeding the Principled normal."""
    normal = principled.inputs.get("Normal") if principled is not None else None
    if normal is None or not normal.is_linked:
        return None
    stack = [normal.links[0].from_socket]
    seen = set()
    while stack:
        socket = stack.pop()
        node = socket.node
        key = (node.name, socket.identifier or socket.name)
        if key in seen:
            continue
        seen.add(key)
        if node.type == "NORMAL_MAP":
            color = node.inputs.get("Color")
            if color is not None and color.is_linked:
                return color.links[0].from_socket
            return None
        if node.type == "GROUP":
            # A shared group (CS2_Live_Wetness) forwards the matching input.
            candidate = node.inputs.get(socket.name)
            if candidate is not None and candidate.is_linked:
                stack.append(candidate.links[0].from_socket)
            continue
        if node.type == "REROUTE":
            if node.inputs and node.inputs[0].is_linked:
                stack.append(node.inputs[0].links[0].from_socket)
            continue
        for inp in node.inputs:
            if inp.is_linked:
                stack.append(inp.links[0].from_socket)
    return None


def _wire_lightmap_normal(material: bpy.types.Material, group: bpy.types.ShaderNodeTree) -> bool:
    """Feed the material's tangent-space normal map into the lightmap group's normal input."""
    tree = material.node_tree
    if tree is None:
        return False
    group_node = next((n for n in tree.nodes if n.type == "GROUP" and n.node_tree == group), None)
    if group_node is None:
        return False
    target = group_node.inputs.get("Normal TS")
    if target is None:
        return False
    if target.is_linked:
        return True
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    source = _normal_map_color_socket(principled)
    if source is None:
        return False
    decode = tree.nodes.get("CS2 Lightmap Normal Decode")
    if decode is None:
        decode = tree.nodes.new("ShaderNodeVectorMath")
        decode.name = "CS2 Lightmap Normal Decode"
        decode.label = "Normal RGB x 2"
        decode.operation = "MULTIPLY"
        decode.inputs[1].default_value = (2.0, 2.0, 2.0)
        decode.location = (group_node.location.x - 420.0, group_node.location.y - 240.0)
    bias = tree.nodes.get("CS2 Lightmap Normal Bias")
    if bias is None:
        bias = tree.nodes.new("ShaderNodeVectorMath")
        bias.name = "CS2 Lightmap Normal Bias"
        bias.label = "Normal 2c - 1"
        bias.operation = "ADD"
        bias.inputs[1].default_value = (-1.0, -1.0, -1.0)
        bias.location = (group_node.location.x - 240.0, group_node.location.y - 240.0)
    for link in list(decode.inputs[0].links):
        tree.links.remove(link)
    for link in list(bias.inputs[0].links):
        tree.links.remove(link)
    tree.links.new(source, decode.inputs[0])
    tree.links.new(decode.outputs[0], bias.inputs[0])
    tree.links.new(bias.outputs[0], target)
    return True


def _inject_lightmap_material(material: bpy.types.Material, group: bpy.types.ShaderNodeTree) -> bool:
    if material is None or material.get(NOLM_MATERIAL_PROP) or material.name.endswith(NOLM_MATERIAL_SUFFIX):
        return False
    if material.get(MAP_SHADER_KIND_PROP) in ("glass", "water"):
        return False
    if getattr(material, "surface_render_method", "") == "BLENDED":
        return False
    tree = material.node_tree
    if tree is None:
        return False
    if any(node.type == "GROUP" and node.node_tree == group for node in tree.nodes):
        return False
    principled = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    output = next(
        (
            node
            for node in tree.nodes
            if node.type == "OUTPUT_MATERIAL"
            and node.inputs.get("Surface") is not None
            and node.inputs["Surface"].is_linked
        ),
        None,
    )
    if principled is None or output is None:
        return False
    node = tree.nodes.new("ShaderNodeGroup")
    node.name = "CS2 Live Lightmap"
    node.label = LIGHTMAP_GROUP_NAME
    node.node_tree = group
    node.location = (principled.location.x - 280.0, principled.location.y + 160.0)

    base = principled.inputs.get("Base Color")
    if base is not None:
        target = node.inputs.get("Base Color")
        if base.is_linked:
            tree.links.new(base.links[0].from_socket, target)
        else:
            values = tuple(base.default_value)
            if len(values) == 3:
                values = (*values, 1.0)
            try:
                target.default_value = values
            except (TypeError, ValueError):
                pass
    alpha = principled.inputs.get("Alpha")
    if alpha is not None:
        target = node.inputs.get("Alpha")
        if alpha.is_linked:
            tree.links.new(alpha.links[0].from_socket, target)
        else:
            try:
                target.default_value = float(alpha.default_value)
            except (TypeError, ValueError):
                pass

    emission = tree.nodes.new("ShaderNodeEmission")
    emission.name = "CS2 Lightmap Emission"
    emission.label = "CS2 Lightmap Emission"
    emission.location = (principled.location.x + 140.0, principled.location.y - 280.0)
    add = tree.nodes.new("ShaderNodeAddShader")
    add.name = "CS2 Lightmap Add"
    add.label = "CS2 Lightmap Add"
    add.location = (output.location.x - 180.0, output.location.y)
    tree.links.new(node.outputs["Emission"], emission.inputs["Color"])
    tree.links.new(node.outputs["Strength"], emission.inputs["Strength"])
    surface = output.inputs["Surface"]
    upstream = surface.links[0].from_socket
    tree.links.new(upstream, add.inputs[0])
    tree.links.new(emission.outputs["Emission"], add.inputs[1])
    tree.links.new(add.outputs["Shader"], surface)
    try:
        material.cycles.emission_sampling = "NONE"
    except Exception:
        pass
    try:
        _wire_lightmap_normal(material, group)
    except Exception:
        pass
    material[LIGHTMAP_MATERIAL_PROP] = 1
    return True


def _patch_lightmap_worlds(name: str) -> int:
    """Add the Hybrid sky cut to the map's own sky worlds (identity at cs2_lightmap 0)."""
    patched = 0
    for world in bpy.data.worlds:
        if world.get(MAP_NAME_PROP) != name:
            continue
        if world.get(WORLD_KIND_PROP, "sky") != "sky":
            continue
        tree = world.node_tree
        if tree is None:
            continue
        existing = tree.nodes.get(LIGHTMAP_SKY_BASE_NODE)
        if existing is not None:
            # v5 libraries cut the sky for every non-camera ray (including glossy
            # reflections). Keep the cut diffuse-only so wet/metallic reflections
            # still see the real sky.
            cut = tree.nodes.get("CS2 Lightmap Sky Cut")
            light_path = tree.nodes.get("CS2 Lightmap Sky Light Path")
            diffuse = _output(light_path, "Is Diffuse Ray") if light_path is not None else None
            if cut is not None and diffuse is not None and cut.inputs[1].is_linked:
                link = cut.inputs[1].links[0]
                if link.from_node.name == "CS2 Lightmap Sky NonCamera":
                    tree.links.remove(link)
                    tree.links.new(diffuse, cut.inputs[1])
                    try:
                        tree.nodes.remove(link.from_node)
                    except Exception:
                        pass
                    patched += 1
            indirect_mix = tree.nodes.get("CS2 Sky Indirect Mix")
            light_path_ind = tree.nodes.get("CS2 Sky Light Path")
            if (
                indirect_mix is not None
                and light_path_ind is not None
                and tree.nodes.get("CS2 Sky Hybrid Bypass") is None
            ):
                d_scale = float(world.get(SKY_DIFFUSE_SCALE_PROP, 0.25))
                c_scale = maplights.calibrate_sky_cycles_diffuse_scale(d_scale)
                _wire_sky_diffuse_controls(tree, light_path_ind, indirect_mix, d_scale, c_scale)
                world["cs2rig_sky_cycles_diffuse_scale"] = float(c_scale)
                patched += 1
            continue
        background = next((node for node in tree.nodes if node.type == "BACKGROUND"), None)
        if background is None:
            continue
        strength_input = background.inputs.get("Strength")
        if strength_input is None or strength_input.is_linked:
            continue
        base_strength = float(strength_input.default_value)
        nodes = tree.nodes
        links = tree.links
        lm_attr = nodes.new("ShaderNodeAttribute")
        lm_attr.name = "CS2 Lightmap Sky Attribute"
        lm_attr.attribute_type = "VIEW_LAYER"
        lm_attr.attribute_name = LIGHTMAP_ATTR
        lm_clamp = nodes.new("ShaderNodeClamp")
        lm_clamp.name = "CS2 Lightmap Sky Clamp"
        lm_clamp.inputs["Min"].default_value = 0.0
        lm_clamp.inputs["Max"].default_value = 1.0
        links.new(_output(lm_attr, "Fac", "Factor"), lm_clamp.inputs["Value"])

        fill_attr = nodes.new("ShaderNodeAttribute")
        fill_attr.name = "CS2 Lightmap Sky Fill Attribute"
        fill_attr.attribute_type = "VIEW_LAYER"
        fill_attr.attribute_name = LIGHTMAP_SKY_FILL_ATTR
        fill_clamp = nodes.new("ShaderNodeClamp")
        fill_clamp.name = "CS2 Lightmap Sky Fill Clamp"
        fill_clamp.inputs["Min"].default_value = 0.0
        fill_clamp.inputs["Max"].default_value = 1.0
        links.new(_output(fill_attr, "Fac", "Factor"), fill_clamp.inputs["Value"])

        keep_fill = _math(nodes, links, "SUBTRACT", 1.0, fill_clamp.outputs["Result"], name="CS2 Lightmap Sky Keep")
        amount = _math(
            nodes, links, "MULTIPLY", lm_clamp.outputs["Result"], keep_fill, name="CS2 Lightmap Sky Amount"
        )
        light_path = nodes.new("ShaderNodeLightPath")
        light_path.name = "CS2 Lightmap Sky Light Path"
        diffuse_rays = _output(light_path, "Is Diffuse Ray")
        cut = _math(nodes, links, "MULTIPLY", amount, diffuse_rays, name="CS2 Lightmap Sky Cut")
        factor = _math(nodes, links, "SUBTRACT", 1.0, cut, name="CS2 Lightmap Sky Factor")
        base = nodes.new("ShaderNodeValue")
        base.name = LIGHTMAP_SKY_BASE_NODE
        base.label = LIGHTMAP_SKY_BASE_NODE
        base.outputs[0].default_value = base_strength
        final = _math(
            nodes,
            links,
            "MULTIPLY",
            base.outputs[0],
            factor,
            name=LIGHTMAP_SKY_FACTOR_NODE,
            label=LIGHTMAP_SKY_FACTOR_NODE,
        )
        links.new(final, strength_input)
        patched += 1
    return patched


def _apply_lightmaps(top: bpy.types.Collection, extras: dict, name: str) -> dict[str, int]:
    """Encode/pack the irradiance atlas, mask meshes and inject the lightmap node group."""
    data = extras.get("lightmaps") if isinstance(extras, dict) else None
    if not isinstance(data, dict):
        raise RuntimeError("no lightmap manifest in extras")
    raw = str(data.get("irradiance") or "")
    if not raw or not Path(raw).is_file():
        raise RuntimeError(f"the lightmap irradiance file is missing: {raw}")
    res = int(data.get("res") or data.get("resolution") or maplightmaps.DEFAULT_LIGHTMAP_RES)
    models: dict[str, int] = {}
    for key, value in (data.get("models") or {}).items():
        try:
            models[str(key).lower()] = int(value)
        except (TypeError, ValueError):
            continue
    image = _encode_irradiance(maplightmaps.irradiance_image_name(name), Path(raw), res)
    directional_raw = str(data.get("directional") or "")
    directional_image = None
    if directional_raw and Path(directional_raw).is_file():
        try:
            directional_image = _pack_directional_image(
                maplightmaps.directional_image_name(name), Path(directional_raw)
            )
        except Exception as exc:
            print("MAP lightmap directional skipped:", exc)
    if directional_image is None:
        directional_image = bpy.data.images.get(maplightmaps.directional_image_name(name))
    group = bpy.data.node_groups.get(LIGHTMAP_GROUP_NAME)
    if group is None:
        group = _make_lightmap_group(image, directional_image)
    else:
        _rebuild_lightmap_group(group, image, directional_image)

    stats = {
        "lightmapped": 0,
        "unlightmapped": 0,
        "unknown": 0,
        "mismatch": 0,
        "materials": 0,
        "nolm": 0,
        "worlds": 0,
        "directional": 1 if directional_image is not None else 0,
    }
    lightmapped: list[bpy.types.Object] = []
    others: list[bpy.types.Object] = []
    for obj in top.all_objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        kind, index = maplightmaps.classify_mesh(obj.name, len(obj.data.uv_layers), models)
        stats[kind] += 1
        if kind == "lightmapped" and index is not None:
            layer = obj.data.uv_layers[index]
            if layer.name != LIGHTMAP_UV:
                try:
                    layer.name = LIGHTMAP_UV
                except Exception:
                    pass
            obj[LIGHTMAP_OBJECT_PROP] = 1.0
            lightmapped.append(obj)
        else:
            if LIGHTMAP_OBJECT_PROP in obj.keys():
                try:
                    del obj[LIGHTMAP_OBJECT_PROP]
                except Exception:
                    pass
            others.append(obj)

    # Every unlightmapped mesh points at a clean ...__nolm material variant, copied
    # before the lightmapped originals receive the lightmap group. A shared material
    # therefore never samples a flat atlas corner on a non-lightmapped prop.
    variants: dict[bpy.types.Material, bpy.types.Material] = {}
    for obj in others:
        for slot in obj.material_slots:
            material = slot.material
            if material is None:
                continue
            variant = variants.get(material)
            if variant is None:
                variant = _nolm_material(material)
                variants[material] = variant
                if variant != material:
                    stats["nolm"] += 1
            if slot.link != "OBJECT" or slot.material != variant:
                try:
                    slot.link = "OBJECT"
                    slot.material = variant
                except Exception:
                    pass

    materials: dict[bpy.types.Material, None] = {}
    for obj in lightmapped:
        for slot in obj.material_slots:
            if slot.material is not None:
                materials[slot.material] = None
    for material in materials:
        try:
            if _inject_lightmap_material(material, group):
                stats["materials"] += 1
            else:
                _wire_lightmap_normal(material, group)
        except Exception as exc:
            print("MAP lightmap material skipped:", material.name, exc)

    stats["worlds"] = _patch_lightmap_worlds(name)
    top[LIGHTMAP_READY_PROP] = True
    top[LIGHTMAP_RES_PROP] = int(res)
    top["cs2rig_has_lightmap"] = True
    return stats


# ---------------------------------------------------------------------------
# Lights, sky and probes
# ---------------------------------------------------------------------------


def _add_lights(collection: bpy.types.Collection, lights: list[dict]) -> int:
    added = 0
    for light in lights:
        data = _light_data(light)
        if data is None:
            continue
        obj = bpy.data.objects.new(str(light.get("name") or light.get("classname") or "light"), data)
        collection.objects.link(obj)
        obj.location = maplights.blender_position(tuple(light.get("origin") or (0.0, 0.0, 0.0)))
        x, y, z = maplights.blender_light_axes(tuple(light.get("angles") or (0.0, 0.0, 0.0)))
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = Matrix((x, y, z)).transposed().to_quaternion()
        obj[LIGHT_CLASS_PROP] = str(light.get("classname") or "")
        if light.get("name"):
            obj[LIGHT_TARGET_PROP] = str(light["name"])
        added += 1
    return added


def _light_data(light: dict) -> bpy.types.Light | None:
    kind = light.get("kind")
    name = str(light.get("name") or light.get("classname") or "light")
    size = light.get("size") or (0.0, 0.0)
    size_x, size_y = float(size[0]), float(size[1])
    soft = min(0.25, max(0.001, min(size_x, size_y) * 0.5))
    cutoff = max(0.0, float(light.get("cutoff") or 0.0))

    if kind == "sun":
        data = bpy.data.lights.new(name, type="SUN")
        data.angle = math.radians(max(0.0, float(light.get("angular_diameter") or 0.53)))
    elif kind == "area":
        data = bpy.data.lights.new(name, type="AREA")
        data.shape = _area_shape(light)
        data.size = max(size_x, size_y)
        data.size_y = size_y
    elif kind == "spot":
        data = bpy.data.lights.new(name, type="SPOT")
        data.spot_size = math.radians(max(1.0, min(179.0, float(light.get("spot_size") or 45.0))))
        data.spot_blend = max(0.0, min(1.0, float(light.get("spot_blend") or 0.0)))
        data.shadow_soft_size = soft
    else:
        data = bpy.data.lights.new(name, type="POINT")
        data.shadow_soft_size = soft

    data.energy = max(0.0, float(light.get("energy") or 0.0))
    data.color = tuple(light.get("color") or (1.0, 1.0, 1.0))[:3]
    data.use_shadow = bool(light.get("shadow", True))
    if hasattr(data, "cutoff_distance") and kind != "sun":
        data.cutoff_distance = cutoff
    return data


def _area_shape(light: dict) -> str:
    shape = int(light.get("area_shape") or 0)
    if shape == 1:
        return "ELLIPSE"
    if shape == 2:
        return "DISK"
    if shape == 3:
        return "SQUARE"
    return "RECTANGLE"


def _load_equirect(path: Path, image_name: str) -> bpy.types.Image | None:
    """Load a 2:1 image and pack it, or return None when the file is missing or the wrong shape."""
    if not path.is_file():
        return None
    try:
        image = bpy.data.images.load(str(path), check_existing=False)
    except RuntimeError:
        return None
    width, height = image.size
    if width != height * 2:
        # Only lat-long images can drive Blender's equirectangular environment.
        bpy.data.images.remove(image)
        print("MAP IMAGE skipped: not a 2:1 equirectangular image", width, height)
        return None
    image.name = image_name
    try:
        image.colorspace_settings.name = "Linear Rec.709"
    except TypeError:
        pass
    image.pack()
    return image


def _sky_exr_mean_luminance(image: bpy.types.Image) -> float:
    """Fast strided Rec.709 mean luminance of a loaded HDR sky image."""
    try:
        width, height = int(image.size[0]), int(image.size[1])
        if width <= 0 or height <= 0:
            return 1.0
        buf = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buf)
        step = max(1, (width * height) // 65536)
        rgb = buf.reshape(-1, 4)[::step, :3]
        lum = 0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2]
        valid = lum[np.isfinite(lum) & (lum >= 0.0)]
        if valid.size == 0:
            return 1.0
        return float(valid.mean())
    except Exception:
        return 1.0


def _wire_sky_diffuse_controls(
    tree: bpy.types.NodeTree,
    light_path: bpy.types.Node,
    indirect_mix: bpy.types.Node,
    diffuse_scale: float,
    cycles_diffuse_scale: float,
) -> None:
    """Wire EEVEE vs Cycles diffuse scaling and Hybrid Lightmap bypass into `CS2 Sky Indirect Mix`."""
    nodes = tree.nodes
    links = tree.links
    base_x = indirect_mix.location.x
    base_y = indirect_mix.location.y

    is_cycles_depth = nodes.new("ShaderNodeMath")
    is_cycles_depth.name = "CS2 Sky Is Cycles Diffuse"
    is_cycles_depth.operation = "GREATER_THAN"
    is_cycles_depth.inputs[1].default_value = 0.5
    is_cycles_depth.location = (base_x - 540.0, base_y - 160.0)
    links.new(_output(light_path, "Diffuse Depth"), is_cycles_depth.inputs[0])

    cycles_attr = nodes.new("ShaderNodeAttribute")
    cycles_attr.name = "CS2 Sky Cycles Attr"
    cycles_attr.attribute_type = "VIEW_LAYER"
    cycles_attr.attribute_name = SKY_CYCLES_ATTR
    cycles_attr.location = (base_x - 540.0, base_y - 40.0)

    is_cycles = nodes.new("ShaderNodeMath")
    is_cycles.name = "CS2 Sky Cycles Active"
    is_cycles.operation = "MAXIMUM"
    is_cycles.use_clamp = True
    is_cycles.location = (base_x - 360.0, base_y - 120.0)
    links.new(is_cycles_depth.outputs[0], is_cycles.inputs[0])
    links.new(_output(cycles_attr, "Fac", "Factor"), is_cycles.inputs[1])

    cycles_mix = nodes.new("ShaderNodeMix")
    cycles_mix.name = "CS2 Sky Cycles Diffuse"
    cycles_mix.data_type = "FLOAT"
    cycles_mix.clamp_factor = True
    cycles_mix.location = (base_x - 180.0, base_y - 160.0)
    links.new(is_cycles.outputs[0], _mix_socket(cycles_mix.inputs, "Factor_Float"))
    _mix_socket(cycles_mix.inputs, "A_Float").default_value = float(diffuse_scale)
    _mix_socket(cycles_mix.inputs, "B_Float").default_value = float(cycles_diffuse_scale)

    lm_attr = nodes.new("ShaderNodeAttribute")
    lm_attr.name = "CS2 Sky Hybrid Attr"
    lm_attr.attribute_type = "VIEW_LAYER"
    lm_attr.attribute_name = LIGHTMAP_ATTR
    lm_attr.location = (base_x - 540.0, base_y - 340.0)

    lm_clamp = nodes.new("ShaderNodeClamp")
    lm_clamp.name = "CS2 Sky Hybrid Clamp"
    lm_clamp.inputs["Min"].default_value = 0.0
    lm_clamp.inputs["Max"].default_value = 1.0
    lm_clamp.location = (base_x - 360.0, base_y - 340.0)
    links.new(_output(lm_attr, "Fac", "Factor"), lm_clamp.inputs["Value"])

    bypass = nodes.new("ShaderNodeMix")
    bypass.name = "CS2 Sky Hybrid Bypass"
    bypass.data_type = "FLOAT"
    bypass.clamp_factor = True
    bypass.location = (base_x - 180.0, base_y - 340.0)
    links.new(lm_clamp.outputs["Result"], _mix_socket(bypass.inputs, "Factor_Float"))
    links.new(_mix_socket(cycles_mix.outputs, "Result_Float"), _mix_socket(bypass.inputs, "A_Float"))
    _mix_socket(bypass.inputs, "B_Float").default_value = 1.0

    a_sock = _mix_socket(indirect_mix.inputs, "A_Float")
    a_sock.default_value = float(diffuse_scale)
    for old_link in list(a_sock.links):
        links.remove(old_link)
    links.new(_mix_socket(bypass.outputs, "Result_Float"), a_sock)


def _inject_sky_indirect_split(
    world: bpy.types.World,
    diffuse_scale: float,
    glossy_scale: float,
    camera_scale: float = 1.0,
) -> bool:
    """Split Camera vs Glossy vs Diffuse sky intensity so EEVEE never washes out shadows/interiors.

    Keeps the single Background node and its Strength socket intact so `maplive.py`,
    `CS2 Lightmap Sky Base`, and `CS2 Lightmap Sky Strength` stay 100% compatible.
    In Cycles (`Diffuse Depth > 0`), uses a gentler diffuse floor so shadows are never crushed.
    When Hybrid Lightmaps is active (`cs2_lightmap -> 1`), blends the diffuse multiplier back
    to 1.0 so `CS2 Lightmap Sky Cut` alone controls Hybrid sky fill without double-attenuation.
    """
    tree = world.node_tree
    if tree is None:
        return False
    cycles_diffuse_scale = maplights.calibrate_sky_cycles_diffuse_scale(diffuse_scale)
    if tree.nodes.get(SKY_INDIRECT_NODE_NAME) is not None:
        if tree.nodes.get("CS2 Sky Hybrid Bypass") is None:
            indirect_mix = tree.nodes.get("CS2 Sky Indirect Mix")
            light_path = tree.nodes.get("CS2 Sky Light Path")
            if indirect_mix is not None and light_path is not None:
                _wire_sky_diffuse_controls(tree, light_path, indirect_mix, diffuse_scale, cycles_diffuse_scale)
                world[SKY_DIFFUSE_SCALE_PROP] = float(diffuse_scale)
                world["cs2rig_sky_cycles_diffuse_scale"] = float(cycles_diffuse_scale)
                return True
        return False
    background = next((n for n in tree.nodes if n.type == "BACKGROUND"), None)
    if background is None:
        return False
    color_in = background.inputs.get("Color")
    if color_in is None or not color_in.is_linked:
        return False

    nodes = tree.nodes
    links = tree.links
    upstream = color_in.links[0].from_socket
    links.remove(color_in.links[0])

    light_path = nodes.new("ShaderNodeLightPath")
    light_path.name = "CS2 Sky Light Path"
    light_path.location = (background.location.x - 620.0, background.location.y - 260.0)

    indirect_mix = nodes.new("ShaderNodeMix")
    indirect_mix.name = "CS2 Sky Indirect Mix"
    indirect_mix.data_type = "FLOAT"
    indirect_mix.clamp_factor = True
    indirect_mix.location = (background.location.x - 420.0, background.location.y - 260.0)
    links.new(_output(light_path, "Is Glossy Ray"), _mix_socket(indirect_mix.inputs, "Factor_Float"))
    _mix_socket(indirect_mix.inputs, "A_Float").default_value = float(diffuse_scale)
    _mix_socket(indirect_mix.inputs, "B_Float").default_value = float(glossy_scale)
    _wire_sky_diffuse_controls(tree, light_path, indirect_mix, diffuse_scale, cycles_diffuse_scale)

    ray_scale = nodes.new("ShaderNodeMix")
    ray_scale.name = "CS2 Sky Ray Scale"
    ray_scale.data_type = "FLOAT"
    ray_scale.clamp_factor = True
    ray_scale.location = (background.location.x - 240.0, background.location.y - 220.0)
    links.new(_output(light_path, "Is Camera Ray"), _mix_socket(ray_scale.inputs, "Factor_Float"))
    links.new(_mix_socket(indirect_mix.outputs, "Result_Float"), _mix_socket(ray_scale.inputs, "A_Float"))
    _mix_socket(ray_scale.inputs, "B_Float").default_value = float(camera_scale)

    scale_node = nodes.new("ShaderNodeVectorMath")
    scale_node.name = SKY_INDIRECT_NODE_NAME
    scale_node.label = SKY_INDIRECT_NODE_NAME
    scale_node.operation = "SCALE"
    scale_node.location = (background.location.x - 120.0, background.location.y)
    links.new(upstream, scale_node.inputs[0])
    links.new(_mix_socket(ray_scale.outputs, "Result_Float"), scale_node.inputs["Scale"])
    links.new(scale_node.outputs["Vector"], color_in)
    world[SKY_DIFFUSE_SCALE_PROP] = float(diffuse_scale)
    world["cs2rig_sky_cycles_diffuse_scale"] = float(cycles_diffuse_scale)
    return True


def _environment_world(
    world: bpy.types.World,
    image: bpy.types.Image,
    rotation: float,
    strength: float,
    tint: tuple[float, float, float] | None = None,
    *,
    diffuse_scale: float | None = None,
    glossy_scale: float | None = None,
    camera_scale: float = 1.0,
) -> None:
    """Point a world at an equirectangular image, turned to Blender's u = 0.5 at +X."""
    nodes = world.node_tree.nodes
    links = world.node_tree.links
    nodes.clear()

    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.vector_type = "VECTOR"
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(rotation))
    environment = nodes.new("ShaderNodeTexEnvironment")
    environment.projection = "EQUIRECTANGULAR"
    environment.interpolation = "Linear"
    environment.image = image
    background = nodes.new("ShaderNodeBackground")
    background.inputs["Strength"].default_value = strength
    output = nodes.new("ShaderNodeOutputWorld")

    links.new(coord.outputs["Generated"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], environment.inputs["Vector"])
    if tint is not None and any(abs(channel - 1.0) > 1e-3 for channel in tint):
        multiply = nodes.new("ShaderNodeVectorMath")
        multiply.operation = "MULTIPLY"
        multiply.inputs[1].default_value = tint
        links.new(environment.outputs["Color"], multiply.inputs[0])
        links.new(multiply.outputs["Vector"], background.inputs["Color"])
    else:
        links.new(environment.outputs["Color"], background.inputs["Color"])
    links.new(background.outputs["Background"], output.inputs["Surface"])

    if diffuse_scale is not None and diffuse_scale < 0.999:
        g_scale = float(glossy_scale) if glossy_scale is not None else max(float(diffuse_scale), 0.34)
        _inject_sky_indirect_split(world, float(diffuse_scale), g_scale, float(camera_scale))


def _add_sky_world(
    sky: dict | None,
    name: str,
    *,
    sun_energy: float = 0.0,
    exposure_info: dict | None = None,
) -> bpy.types.World | None:
    """Build and pack the map's real sky, or return None when it has none."""
    if not sky or not sky.get("file"):
        return None
    image = _load_equirect(Path(str(sky["file"])), f"CS2 Sky {name}")
    if image is None:
        return None

    strength = float(sky.get("strength") or 1.0)
    mean_lum = _sky_exr_mean_luminance(image)
    eff_mean = mean_lum * max(0.01, strength)
    diffuse_scale = maplights.calibrate_sky_diffuse_scale(eff_mean)
    glossy_scale = max(diffuse_scale, maplights.calibrate_sky_glossy_scale(eff_mean))
    exposure_ev = maplights.calibrate_sky_exposure_ev(eff_mean, sun_energy, exposure_info)
    camera_scale = maplights.calibrate_sky_camera_scale(exposure_ev)

    world = bpy.data.worlds.new(f"CS2 Sky {name}")
    world.use_fake_user = True  # the library must keep it without a scene using it
    world[MAP_NAME_PROP] = name
    world[WORLD_KIND_PROP] = "sky"
    world["cs2rig_sky_material"] = str(sky.get("material") or "")
    world["cs2rig_sky_texture"] = str(sky.get("texture") or "")
    world["cs2rig_sky_rotation"] = float(sky.get("rotation") or 0.0)
    world["cs2rig_sky_strength"] = strength
    world[SKY_EXPOSURE_EV_PROP] = float(exposure_ev)
    world[SKY_DIFFUSE_SCALE_PROP] = float(diffuse_scale)
    _environment_world(
        world,
        image,
        float(sky.get("rotation") or 0.0),
        strength,
        tuple(sky.get("tint") or (1.0, 1.0, 1.0))[:3],
        diffuse_scale=diffuse_scale,
        glossy_scale=glossy_scale,
        camera_scale=camera_scale,
    )
    return world


def _add_probe_worlds(probes: list[dict] | None, name: str) -> list[dict]:
    """Build, pack and list the map's indoor cubemap worlds."""
    worlds = []
    for probe in probes or ():
        if not probe.get("file"):
            continue
        index = int(probe.get("index", -1))
        if index < 0:
            continue
        image = _load_equirect(Path(str(probe["file"])), f"CS2 Probe {name} {index}")
        if image is None:
            continue
        world = bpy.data.worlds.new(f"CS2 Probe {name} {index}")
        world.use_fake_user = True  # the library must keep it without a scene using it
        world[MAP_NAME_PROP] = name
        world[WORLD_KIND_PROP] = "probe"
        world[PROBE_INDEX_PROP] = index
        world[PROBE_LABEL_PROP] = str(probe.get("label") or f"Cubemap {index}")
        probe_rot = float(probe.get("rotation") or 0.0)
        probe_str = float(probe.get("strength") or 1.0)
        world["cs2rig_sky_rotation"] = probe_rot
        world["cs2rig_sky_strength"] = probe_str
        _environment_world(world, image, probe_rot, probe_str)
        worlds.append(
            {
                "index": index,
                "label": str(probe.get("label") or f"Cubemap {index}"),
                "world": world.name,
                "strength": float(probe.get("strength") or 1.0),
                "indoor": int(probe.get("indoor", 0)),
                "origin": list(probe.get("origin") or (0.0, 0.0, 0.0)),
            }
        )
    return worlds


# ---------------------------------------------------------------------------
# VRF MIT Map Shader Node Groups (Snow Glint, Glass, Water, Tint / UV2)
# ---------------------------------------------------------------------------


def _ensure_material_nodes(material: bpy.types.Material) -> bpy.types.NodeTree | None:
    if bpy.app.version < (5, 0, 0) and not material.use_nodes:
        material.use_nodes = True
    return material.node_tree


def _make_snow_glint_group() -> bpy.types.ShaderNodeTree:
    """Build the shared CS2_Map_SnowGlint micro-crystal sparkle node group (Cycles + EEVEE)."""
    existing = bpy.data.node_groups.get(SNOW_GLINT_GROUP_NAME)
    if existing is not None:
        return existing
    group = bpy.data.node_groups.new(SNOW_GLINT_GROUP_NAME, "ShaderNodeTree")
    group.use_fake_user = True
    interface = group.interface
    in_sockets = (
        ("Base Color", "NodeSocketColor", (0.85, 0.88, 0.92, 1.0)),
        ("Roughness", "NodeSocketFloat", 0.45),
        ("Normal", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("Coat Weight", "NodeSocketFloat", 0.0),
        ("Glint Strength", "NodeSocketFloat", 0.85),
    )
    out_sockets = (
        ("Base Color", "NodeSocketColor"),
        ("Roughness", "NodeSocketFloat"),
        ("Normal", "NodeSocketVector"),
        ("Coat Weight", "NodeSocketFloat"),
        ("Sparkle BSDF", "NodeSocketShader"),
    )
    for name, kind, default in in_sockets:
        sock = interface.new_socket(name=name, in_out="INPUT", socket_type=kind)
        try:
            sock.default_value = default
        except (AttributeError, TypeError, ValueError):
            pass
    for name, kind in out_sockets:
        interface.new_socket(name=name, in_out="OUTPUT", socket_type=kind)

    nodes = group.nodes
    links = group.links
    group_in = nodes.new("NodeGroupInput")
    group_in.name = "Snow Inputs"
    group_in.location = (-1040, 0)
    group_out = nodes.new("NodeGroupOutput")
    group_out.name = "Snow Outputs"
    group_out.location = (880, 0)

    geom = nodes.new("ShaderNodeNewGeometry")
    geom.name = "Snow Geometry"
    geom.location = (-1040, -280)

    # High-frequency 3D world-space Voronoi micro-crystal facets (view-angle independent physical glint)
    voronoi = nodes.new("ShaderNodeTexVoronoi")
    voronoi.name = "Snow Crystal Voronoi"
    voronoi.voronoi_dimensions = "3D"
    voronoi.feature = "F1"
    voronoi.inputs["Scale"].default_value = 190.0
    voronoi.location = (-820, -260)
    links.new(geom.outputs["Position"], voronoi.inputs["Vector"])

    # Full upper-hemisphere random ice-crystal orientation: reflect downward vectors across the
    # tangent plane so every crystal spans 0..79 deg around Geometry.Normal without ever facing
    # inward. Fed into an additive Glossy BSDF so crystals gleam crisp white under sunlight from
    # ANY angle, never darken the diffuse snow ("pepper dots"), and stay 0.000000 in total shadow.
    v_scale = nodes.new("ShaderNodeVectorMath")
    v_scale.operation = "SCALE"
    v_scale.inputs["Scale"].default_value = 2.0
    v_scale.location = (-620, -260)
    links.new(voronoi.outputs["Color"], v_scale.inputs[0])

    v_bias = nodes.new("ShaderNodeVectorMath")
    v_bias.operation = "ADD"
    v_bias.inputs[1].default_value = (-1.0, -1.0, -1.0)
    v_bias.location = (-440, -260)
    links.new(v_scale.outputs["Vector"], v_bias.inputs[0])

    v_rand = nodes.new("ShaderNodeVectorMath")
    v_rand.operation = "NORMALIZE"
    v_rand.location = (-280, -260)
    links.new(v_bias.outputs["Vector"], v_rand.inputs[0])

    v_dot = nodes.new("ShaderNodeVectorMath")
    v_dot.operation = "DOT_PRODUCT"
    v_dot.location = (-120, -160)
    links.new(v_rand.outputs["Vector"], v_dot.inputs[0])
    links.new(geom.outputs["Normal"], v_dot.inputs[1])

    dot_neg = _math(nodes, links, "MINIMUM", v_dot.outputs["Value"], 0.0, name="Snow Dot Neg")
    flip_k = _math(nodes, links, "MULTIPLY", dot_neg, -2.0, name="Snow Flip K")
    flip_vec = nodes.new("ShaderNodeVectorMath")
    flip_vec.operation = "SCALE"
    flip_vec.location = (40, -160)
    links.new(geom.outputs["Normal"], flip_vec.inputs[0])
    links.new(flip_k, flip_vec.inputs["Scale"])

    v_hemi = nodes.new("ShaderNodeVectorMath")
    v_hemi.operation = "ADD"
    v_hemi.location = (200, -260)
    links.new(v_rand.outputs["Vector"], v_hemi.inputs[0])
    links.new(flip_vec.outputs["Vector"], v_hemi.inputs[1])

    n_bias = nodes.new("ShaderNodeVectorMath")
    n_bias.operation = "SCALE"
    n_bias.inputs["Scale"].default_value = 0.18
    n_bias.location = (200, -120)
    links.new(geom.outputs["Normal"], n_bias.inputs[0])

    v_up = nodes.new("ShaderNodeVectorMath")
    v_up.operation = "ADD"
    v_up.location = (360, -220)
    links.new(v_hemi.outputs["Vector"], v_up.inputs[0])
    links.new(n_bias.outputs["Vector"], v_up.inputs[1])

    n_micro = nodes.new("ShaderNodeVectorMath")
    n_micro.operation = "NORMALIZE"
    n_micro.location = (520, -220)
    links.new(v_up.outputs["Vector"], n_micro.inputs[0])

    # Sparse crystal pinpoint mask (Voronoi cell center * per-cell probability)
    cell_sep = nodes.new("ShaderNodeSeparateXYZ")
    cell_sep.name = "Snow Crystal Hash"
    cell_sep.location = (-440, -480)
    links.new(voronoi.outputs["Color"], cell_sep.inputs["Vector"])

    cell_gate = nodes.new("ShaderNodeMapRange")
    cell_gate.name = "Snow Crystal Gate"
    cell_gate.interpolation_type = "SMOOTHSTEP"
    cell_gate.clamp = True
    cell_gate.location = (-220, -480)
    cell_gate.inputs["From Min"].default_value = 0.35
    cell_gate.inputs["From Max"].default_value = 0.55
    cell_gate.inputs["To Min"].default_value = 0.0
    cell_gate.inputs["To Max"].default_value = 1.0
    links.new(cell_sep.outputs["X"], cell_gate.inputs["Value"])

    dist_mask = nodes.new("ShaderNodeMapRange")
    dist_mask.name = "Snow Crystal Pinpoint"
    dist_mask.interpolation_type = "SMOOTHSTEP"
    dist_mask.clamp = True
    dist_mask.location = (-220, -700)
    dist_mask.inputs["From Min"].default_value = 0.0
    dist_mask.inputs["From Max"].default_value = 0.42
    dist_mask.inputs["To Min"].default_value = 1.0
    dist_mask.inputs["To Max"].default_value = 0.0
    links.new(voronoi.outputs["Distance"], dist_mask.inputs["Value"])

    sparkle_mask = _math(
        nodes,
        links,
        "MULTIPLY",
        cell_gate.outputs["Result"],
        dist_mask.outputs["Result"],
        name="Snow Crystal Mask",
    )

    # Melt sparkle smoothly when cs2_wetness rises
    wet_attr = _view_layer_attr(nodes, "Snow Wetness Attr", WETNESS_ATTR)
    wet_clamp = nodes.new("ShaderNodeClamp")
    wet_clamp.inputs["Min"].default_value = 0.0
    wet_clamp.inputs["Max"].default_value = 1.0
    links.new(wet_attr, wet_clamp.inputs["Value"])
    wet_scale = _math(nodes, links, "MULTIPLY", wet_clamp.outputs["Result"], 0.85, name="Snow Wet Melt")
    dry_factor = _math(nodes, links, "SUBTRACT", 1.0, wet_scale, name="Snow Dry Factor")

    strength_dry = _math(nodes, links, "MULTIPLY", group_in.outputs["Glint Strength"], dry_factor, name="Snow Effective Strength")
    glint = _math(nodes, links, "MULTIPLY", sparkle_mask, strength_dry, name="Snow Glint Final")

    # Base Color: subtle cool-white frost lift on sparkling crystals (never darkens diffuse snow)
    col_fac = _math(nodes, links, "MULTIPLY", glint, 0.14, name="Snow Color Lift Fac")
    col_mix = nodes.new("ShaderNodeMix")
    col_mix.name = "Snow Glint Color"
    col_mix.data_type = "RGBA"
    col_mix.clamp_factor = True
    col_mix.location = (620, 260)
    links.new(col_fac, _mix_socket(col_mix.inputs, "Factor_Float"))
    links.new(group_in.outputs["Base Color"], _mix_socket(col_mix.inputs, "A_Color"))
    _mix_socket(col_mix.inputs, "B_Color").default_value = (0.98, 0.99, 1.0, 1.0)
    links.new(_mix_socket(col_mix.outputs, "Result_Color"), group_out.inputs["Base Color"])

    # Roughness & Normal pass cleanly so powdery diffuse snow stays bright and unblemished
    links.new(group_in.outputs["Roughness"], group_out.inputs["Roughness"])
    links.new(group_in.outputs["Normal"], group_out.inputs["Normal"])

    # Coat Weight: gentle powdery frost sheen when dry
    base_coat = _math(nodes, links, "MULTIPLY", strength_dry, 0.08, name="Snow Frost Coat")
    coat_out = _math(nodes, links, "MAXIMUM", group_in.outputs["Coat Weight"], base_coat, name="Snow Coat Out")
    links.new(coat_out, group_out.inputs["Coat Weight"])

    # Additive micro-crystal Glossy BSDF: pure passive specular reflection (0.0 in total dark,
    # crisp white pinpoint diamond sparkles under direct sunlight in both Cycles and EEVEE).
    sparkle_weight = _math(nodes, links, "MULTIPLY", glint, 0.90, name="Snow Sparkle Weight")
    sparkle_r = _math(nodes, links, "MULTIPLY", sparkle_weight, 0.94, name="Snow Sparkle R")
    sparkle_g = _math(nodes, links, "MULTIPLY", sparkle_weight, 0.98, name="Snow Sparkle G")
    sparkle_rgb = nodes.new("ShaderNodeCombineColor")
    sparkle_rgb.name = "Snow Sparkle Color"
    sparkle_rgb.mode = "RGB"
    sparkle_rgb.location = (560, -420)
    links.new(sparkle_r, sparkle_rgb.inputs["Red"])
    links.new(sparkle_g, sparkle_rgb.inputs["Green"])
    links.new(sparkle_weight, sparkle_rgb.inputs["Blue"])

    sparkle_bsdf = nodes.new("ShaderNodeBsdfGlossy")
    sparkle_bsdf.name = "Snow Crystal Sparkle BSDF"
    sparkle_bsdf.inputs["Roughness"].default_value = 0.08
    sparkle_bsdf.location = (700, -340)
    links.new(sparkle_rgb.outputs["Color"], sparkle_bsdf.inputs["Color"])
    links.new(n_micro.outputs["Vector"], sparkle_bsdf.inputs["Normal"])
    links.new(sparkle_bsdf.outputs["BSDF"], group_out.inputs["Sparkle BSDF"])
    return group


def _make_glass_group() -> bpy.types.ShaderNodeTree:
    """Build the shared CS2_Map_Glass Snell/Beer-Lambert refractive group with shadow bypass."""
    existing = bpy.data.node_groups.get(GLASS_GROUP_NAME)
    if existing is not None:
        return existing
    group = bpy.data.node_groups.new(GLASS_GROUP_NAME, "ShaderNodeTree")
    group.use_fake_user = True
    interface = group.interface
    in_sockets = (
        ("Dust Color", "NodeSocketColor", (0.8, 0.8, 0.8, 1.0)),
        ("Dust Alpha", "NodeSocketFloat", 0.0),
        ("Normal", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("Tint Color", "NodeSocketColor", (0.94, 0.97, 0.99, 1.0)),
        ("Transmission", "NodeSocketFloat", 0.90),
        ("Roughness", "NodeSocketFloat", 0.04),
        ("IOR", "NodeSocketFloat", 1.52),
        ("No Shadow", "NodeSocketFloat", 1.0),
    )
    for name, kind, default in in_sockets:
        sock = interface.new_socket(name=name, in_out="INPUT", socket_type=kind)
        try:
            sock.default_value = default
        except (AttributeError, TypeError, ValueError):
            pass
    interface.new_socket(name="Shader", in_out="OUTPUT", socket_type="NodeSocketShader")

    nodes = group.nodes
    links = group.links
    group_in = nodes.new("NodeGroupInput")
    group_in.name = "Glass Inputs"
    group_in.location = (-980, 0)
    group_out = nodes.new("NodeGroupOutput")
    group_out.name = "Glass Outputs"
    group_out.location = (860, 0)

    # Beer-Lambert grazing path-length attenuation: 1 / max(0.25, 1 - Facing)
    lw = nodes.new("ShaderNodeLayerWeight")
    lw.name = "Glass Layer Weight"
    lw.inputs["Blend"].default_value = 0.5
    lw.location = (-740, 260)
    links.new(group_in.outputs["Normal"], lw.inputs["Normal"])

    cos_theta = _math(nodes, links, "SUBTRACT", 1.0, lw.outputs["Facing"], name="Glass CosTheta")
    cos_clamped = _math(nodes, links, "MAXIMUM", cos_theta, 0.25, name="Glass CosClamped")
    path_len = _math(nodes, links, "DIVIDE", 1.0, cos_clamped, name="Glass PathLength")
    path_excess = _math(nodes, links, "SUBTRACT", path_len, 1.0, name="Glass PathExcess")
    beer_fac = _math(nodes, links, "MULTIPLY", path_excess, 0.35, name="Glass BeerFac")

    tint_sq = nodes.new("ShaderNodeMix")
    tint_sq.name = "Glass Tint Squared"
    tint_sq.data_type = "RGBA"
    tint_sq.blend_type = "MULTIPLY"
    tint_sq.clamp_factor = True
    tint_sq.location = (-460, 140)
    _mix_socket(tint_sq.inputs, "Factor_Float").default_value = 1.0
    links.new(group_in.outputs["Tint Color"], _mix_socket(tint_sq.inputs, "A_Color"))
    links.new(group_in.outputs["Tint Color"], _mix_socket(tint_sq.inputs, "B_Color"))

    beer_tint = nodes.new("ShaderNodeMix")
    beer_tint.name = "Glass Beer Tint"
    beer_tint.data_type = "RGBA"
    beer_tint.clamp_factor = True
    beer_tint.location = (-240, 180)
    links.new(beer_fac, _mix_socket(beer_tint.inputs, "Factor_Float"))
    links.new(group_in.outputs["Tint Color"], _mix_socket(beer_tint.inputs, "A_Color"))
    links.new(_mix_socket(tint_sq.outputs, "Result_Color"), _mix_socket(beer_tint.inputs, "B_Color"))

    # Physical dielectric Fresnel glass (Transparent + Glossy by Fresnel IOR)
    # Gives crisp reflections, Beer-Lambert tinted transmission, and 100% Cycles + EEVEE parity.
    fresnel = nodes.new("ShaderNodeFresnel")
    fresnel.name = "Glass Fresnel"
    fresnel.location = (-240, -20)
    links.new(group_in.outputs["IOR"], fresnel.inputs["IOR"])
    links.new(group_in.outputs["Normal"], fresnel.inputs["Normal"])

    transp_body = nodes.new("ShaderNodeBsdfTransparent")
    transp_body.name = "Glass Transmission BSDF"
    transp_body.location = (0, 240)
    links.new(_mix_socket(beer_tint.outputs, "Result_Color"), transp_body.inputs["Color"])

    glossy_body = nodes.new("ShaderNodeBsdfGlossy")
    glossy_body.name = "Glass Reflection BSDF"
    glossy_body.location = (0, 60)
    glossy_body.inputs["Color"].default_value = (0.98, 0.99, 1.0, 1.0)
    links.new(group_in.outputs["Roughness"], glossy_body.inputs["Roughness"])
    links.new(group_in.outputs["Normal"], glossy_body.inputs["Normal"])

    # Physical dielectric Fresnel reflection (IOR ~ 1.52 -> ~4% head-on, rising at grazing angles)
    # with only a subtle frosted reflection lift so architectural glass stays crystal clear, never solid white.
    opacity = _math(nodes, links, "SUBTRACT", 1.0, group_in.outputs["Transmission"], name="Glass Opacity")
    refl_boost = _math(nodes, links, "MULTIPLY", opacity, 0.12, name="Glass Opacity Boost")
    refl_raw = _math(nodes, links, "ADD", fresnel.outputs["Fac"], refl_boost, name="Glass Refl Raw")
    refl_clamp = nodes.new("ShaderNodeClamp")
    refl_clamp.name = "Glass Refl Fac"
    refl_clamp.inputs["Min"].default_value = 0.04
    refl_clamp.inputs["Max"].default_value = 0.92
    links.new(refl_raw, refl_clamp.inputs["Value"])
    glass_bsdf = nodes.new("ShaderNodeMixShader")
    glass_bsdf.name = "Glass Fresnel Mix"
    glass_bsdf.location = (180, 160)
    links.new(refl_clamp.outputs["Result"], glass_bsdf.inputs["Fac"])
    links.new(transp_body.outputs["BSDF"], glass_bsdf.inputs[1])
    links.new(glossy_body.outputs["BSDF"], glass_bsdf.inputs[2])

    # Optional dusty grime overlay
    dust_bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    dust_bsdf.name = "Glass Dust BSDF"
    dust_bsdf.location = (0, -240)
    links.new(group_in.outputs["Dust Color"], dust_bsdf.inputs["Base Color"])
    dust_rough = _math(nodes, links, "MAXIMUM", group_in.outputs["Roughness"], 0.45, name="Glass Dust Roughness")
    links.new(dust_rough, dust_bsdf.inputs["Roughness"])
    links.new(group_in.outputs["Normal"], dust_bsdf.inputs["Normal"])

    dust_clamp = nodes.new("ShaderNodeClamp")
    dust_clamp.inputs["Min"].default_value = 0.0
    dust_clamp.inputs["Max"].default_value = 0.95
    links.new(group_in.outputs["Dust Alpha"], dust_clamp.inputs["Value"])

    surface_mix = nodes.new("ShaderNodeMixShader")
    surface_mix.name = "Glass Dust Mix"
    surface_mix.location = (380, 80)
    links.new(dust_clamp.outputs["Result"], surface_mix.inputs["Fac"])
    links.new(glass_bsdf.outputs["Shader"], surface_mix.inputs[1])
    links.new(dust_bsdf.outputs["BSDF"], surface_mix.inputs[2])

    # Transparent shadow bypass so sunlight passes cleanly through windows
    light_path = nodes.new("ShaderNodeLightPath")
    light_path.name = "Glass Light Path"
    light_path.location = (120, -480)

    no_shadow_clamp = nodes.new("ShaderNodeClamp")
    no_shadow_clamp.inputs["Min"].default_value = 0.0
    no_shadow_clamp.inputs["Max"].default_value = 1.0
    links.new(group_in.outputs["No Shadow"], no_shadow_clamp.inputs["Value"])

    shadow_fac = _math(
        nodes,
        links,
        "MULTIPLY",
        _output(light_path, "Is Shadow Ray"),
        no_shadow_clamp.outputs["Result"],
        name="Glass Shadow Gate",
    )
    transp = nodes.new("ShaderNodeBsdfTransparent")
    transp.name = "Glass Shadow Transparent"
    transp.location = (360, -280)
    links.new(group_in.outputs["Tint Color"], transp.inputs["Color"])

    final_mix = nodes.new("ShaderNodeMixShader")
    final_mix.name = "Glass Shadow Bypass"
    final_mix.location = (620, 0)
    links.new(shadow_fac, final_mix.inputs["Fac"])
    links.new(surface_mix.outputs["Shader"], final_mix.inputs[1])
    links.new(transp.outputs["BSDF"], final_mix.inputs[2])
    links.new(final_mix.outputs["Shader"], group_out.inputs["Shader"])
    return group


def _make_water_group() -> bpy.types.ShaderNodeTree:
    """Build the shared CS2_Map_Water physical Fresnel + Beer-Lambert + ripple group."""
    existing = bpy.data.node_groups.get(WATER_GROUP_NAME)
    if existing is not None:
        return existing
    group = bpy.data.node_groups.new(WATER_GROUP_NAME, "ShaderNodeTree")
    group.use_fake_user = True
    interface = group.interface
    in_sockets = (
        ("Normal", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("Has Normal", "NodeSocketFloat", 0.0),
        ("Fog Color", "NodeSocketColor", (0.04, 0.34, 0.42, 1.0)),
        ("Decay Color", "NodeSocketColor", (0.55, 0.78, 0.80, 1.0)),
        ("Ripple Strength", "NodeSocketFloat", 0.55),
        ("Decay Strength", "NodeSocketFloat", 10.0),
    )
    for name, kind, default in in_sockets:
        sock = interface.new_socket(name=name, in_out="INPUT", socket_type=kind)
        try:
            sock.default_value = default
        except (AttributeError, TypeError, ValueError):
            pass
    interface.new_socket(name="Shader", in_out="OUTPUT", socket_type="NodeSocketShader")

    nodes = group.nodes
    links = group.links
    group_in = nodes.new("NodeGroupInput")
    group_in.name = "Water Inputs"
    group_in.location = (-1080, 0)
    group_out = nodes.new("NodeGroupOutput")
    group_out.name = "Water Outputs"
    group_out.location = (960, 0)

    geom = nodes.new("ShaderNodeNewGeometry")
    geom.name = "Water Geometry"
    geom.location = (-1080, -320)

    # Base normal: use incoming normal map if present, else Geometry.Normal
    base_norm_mix = nodes.new("ShaderNodeMix")
    base_norm_mix.name = "Water Base Normal"
    base_norm_mix.data_type = "VECTOR"
    base_norm_mix.clamp_factor = True
    base_norm_mix.location = (-820, -140)
    links.new(group_in.outputs["Has Normal"], _mix_socket(base_norm_mix.inputs, "Factor_Float"))
    links.new(geom.outputs["Normal"], _mix_socket(base_norm_mix.inputs, "A_Vector"))
    links.new(group_in.outputs["Normal"], _mix_socket(base_norm_mix.inputs, "B_Vector"))

    # Dual-scale 3D world-space ripples (broad swell + fine ripples)
    swell = nodes.new("ShaderNodeTexNoise")
    swell.name = "Water Broad Swell"
    swell.noise_dimensions = "3D"
    swell.inputs["Scale"].default_value = 3.5
    swell.inputs["Detail"].default_value = 3.0
    swell.inputs["Roughness"].default_value = 0.5
    swell.location = (-820, -380)
    links.new(geom.outputs["Position"], swell.inputs["Vector"])

    fine = nodes.new("ShaderNodeTexNoise")
    fine.name = "Water Fine Ripples"
    fine.noise_dimensions = "3D"
    fine.inputs["Scale"].default_value = 14.0
    fine.inputs["Detail"].default_value = 4.0
    fine.inputs["Roughness"].default_value = 0.55
    fine.location = (-820, -600)
    links.new(geom.outputs["Position"], fine.inputs["Vector"])

    swell_w = _math(nodes, links, "MULTIPLY", _output(swell, "Fac", "Factor"), 0.6, name="Water Swell Weight")
    height = _math(nodes, links, "MULTIPLY_ADD", _output(fine, "Fac", "Factor"), 0.4, swell_w, name="Water Ripple Height")

    bump_str_raw = _math(nodes, links, "MULTIPLY", group_in.outputs["Ripple Strength"], 0.22, name="Water Bump Raw")
    bump_str = nodes.new("ShaderNodeClamp")
    bump_str.inputs["Min"].default_value = 0.02
    bump_str.inputs["Max"].default_value = 0.45
    links.new(bump_str_raw, bump_str.inputs["Value"])

    bump = nodes.new("ShaderNodeBump")
    bump.name = "Water Wave Bump"
    bump.inputs["Distance"].default_value = 0.03
    bump.location = (-440, -320)
    links.new(bump_str.outputs["Result"], bump.inputs["Strength"])
    links.new(height, bump.inputs["Height"])
    links.new(_mix_socket(base_norm_mix.outputs, "Result_Vector"), bump.inputs["Normal"])
    wave_normal = bump.outputs["Normal"]

    # Shoreline foam edge from _TEXCOORD_4 attribute (0 when absent)
    shore_attr = nodes.new("ShaderNodeAttribute")
    shore_attr.name = "Water Shoreline Attribute"
    shore_attr.attribute_type = "GEOMETRY"
    shore_attr.attribute_name = "_TEXCOORD_4"
    shore_attr.location = (-820, 340)
    shore_sep = nodes.new("ShaderNodeSeparateXYZ")
    shore_sep.location = (-620, 340)
    links.new(shore_attr.outputs["Vector"], shore_sep.inputs["Vector"])
    foam_range = nodes.new("ShaderNodeMapRange")
    foam_range.name = "Water Foam Mask"
    foam_range.clamp = True
    foam_range.location = (-420, 340)
    foam_range.inputs["From Min"].default_value = 0.25
    foam_range.inputs["From Max"].default_value = 0.85
    foam_range.inputs["To Min"].default_value = 0.0
    foam_range.inputs["To Max"].default_value = 0.45
    links.new(shore_sep.outputs["X"], foam_range.inputs["Value"])
    foam = foam_range.outputs["Result"]

    # Beer-Lambert underwater depth tint (Decay Color head-on -> Fog Color at grazing)
    lw = nodes.new("ShaderNodeLayerWeight")
    lw.name = "Water Layer Weight"
    lw.inputs["Blend"].default_value = 0.55
    lw.location = (-420, 120)
    links.new(wave_normal, lw.inputs["Normal"])

    water_tint = nodes.new("ShaderNodeMix")
    water_tint.name = "Water Beer Tint"
    water_tint.data_type = "RGBA"
    water_tint.clamp_factor = True
    water_tint.location = (-180, 140)
    links.new(lw.outputs["Facing"], _mix_socket(water_tint.inputs, "Factor_Float"))
    links.new(group_in.outputs["Decay Color"], _mix_socket(water_tint.inputs, "A_Color"))
    links.new(group_in.outputs["Fog Color"], _mix_socket(water_tint.inputs, "B_Color"))

    # Water body: Beer-Lambert tinted transmission + underwater volume scatter + Fresnel sky mirror
    # Transparent + Diffuse + Glossy Fresnel gives 100% Cycles + Blender 5.3 EEVEE parity!
    water_transp = nodes.new("ShaderNodeBsdfTransparent")
    water_transp.name = "Water Transmission BSDF"
    water_transp.location = (80, 260)
    links.new(_mix_socket(water_tint.outputs, "Result_Color"), water_transp.inputs["Color"])

    water_deep = nodes.new("ShaderNodeBsdfDiffuse")
    water_deep.name = "Water Deep Fog BSDF"
    water_deep.location = (80, 100)
    links.new(group_in.outputs["Fog Color"], water_deep.inputs["Color"])
    links.new(wave_normal, water_deep.inputs["Normal"])

    # Grazing depth absorption mixes subtle fog scatter into the transmitted water
    fog_fac = _math(nodes, links, "MULTIPLY", lw.outputs["Facing"], 0.45, name="Water Fog Absorption")
    water_body = nodes.new("ShaderNodeMixShader")
    water_body.name = "Water Body Mix"
    water_body.location = (280, 180)
    links.new(fog_fac, water_body.inputs["Fac"])
    links.new(water_transp.outputs["BSDF"], water_body.inputs[1])
    links.new(water_deep.outputs["BSDF"], water_body.inputs[2])

    fresnel = nodes.new("ShaderNodeFresnel")
    fresnel.name = "Water Fresnel"
    fresnel.inputs["IOR"].default_value = 1.333
    fresnel.location = (20, -140)
    links.new(wave_normal, fresnel.inputs["Normal"])

    glossy = nodes.new("ShaderNodeBsdfGlossy")
    glossy.name = "Water Sky Reflection"
    glossy.inputs["Color"].default_value = (0.96, 0.99, 1.0, 1.0)
    glossy.inputs["Roughness"].default_value = 0.035
    glossy.location = (220, -220)
    links.new(wave_normal, glossy.inputs["Normal"])

    refl_fac = _math(nodes, links, "MULTIPLY_ADD", fresnel.outputs["Fac"], 0.85, 0.06, name="Water Refl Fac")
    refl_clamp = nodes.new("ShaderNodeClamp")
    refl_clamp.inputs["Min"].default_value = 0.04
    refl_clamp.inputs["Max"].default_value = 0.95
    links.new(refl_fac, refl_clamp.inputs["Value"])

    water_surface = nodes.new("ShaderNodeMixShader")
    water_surface.name = "Water Fresnel Mix"
    water_surface.location = (460, 80)
    links.new(refl_clamp.outputs["Result"], water_surface.inputs["Fac"])
    links.new(water_body.outputs["Shader"], water_surface.inputs[1])
    links.new(glossy.outputs["BSDF"], water_surface.inputs[2])

    # Shoreline foam overlay (0 when _TEXCOORD_4 is absent)
    foam_bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    foam_bsdf.name = "Water Foam BSDF"
    foam_bsdf.inputs["Base Color"].default_value = (0.92, 0.96, 0.98, 1.0)
    foam_bsdf.inputs["Roughness"].default_value = 0.35
    foam_bsdf.location = (280, -40)
    links.new(wave_normal, foam_bsdf.inputs["Normal"])

    water_mix = nodes.new("ShaderNodeMixShader")
    water_mix.name = "Water Foam Mix"
    water_mix.location = (600, 60)
    links.new(foam, water_mix.inputs["Fac"])
    links.new(water_surface.outputs["Shader"], water_mix.inputs[1])
    links.new(foam_bsdf.outputs["BSDF"], water_mix.inputs[2])

    # Shadow ray bypass: tinted Transparent BSDF so canal floor receives crisp sunlight
    light_path = nodes.new("ShaderNodeLightPath")
    light_path.name = "Water Light Path"
    light_path.location = (280, -480)

    shadow_tint = nodes.new("ShaderNodeMix")
    shadow_tint.name = "Water Shadow Tint"
    shadow_tint.data_type = "RGBA"
    shadow_tint.clamp_factor = True
    shadow_tint.location = (280, -340)
    _mix_socket(shadow_tint.inputs, "Factor_Float").default_value = 0.35
    links.new(group_in.outputs["Decay Color"], _mix_socket(shadow_tint.inputs, "A_Color"))
    _mix_socket(shadow_tint.inputs, "B_Color").default_value = (1.0, 1.0, 1.0, 1.0)

    transp = nodes.new("ShaderNodeBsdfTransparent")
    transp.name = "Water Shadow Transparent"
    transp.location = (520, -260)
    links.new(_mix_socket(shadow_tint.outputs, "Result_Color"), transp.inputs["Color"])

    final_mix = nodes.new("ShaderNodeMixShader")
    final_mix.name = "Water Shadow Bypass"
    final_mix.location = (740, 0)
    links.new(_output(light_path, "Is Shadow Ray"), final_mix.inputs["Fac"])
    links.new(water_mix.outputs["Shader"], final_mix.inputs[1])
    links.new(transp.outputs["BSDF"], final_mix.inputs[2])
    links.new(final_mix.outputs["Shader"], group_out.inputs["Shader"])
    return group


def _set_transmissive_material_flags(material: bpy.types.Material) -> None:
    """Configure Blender 5.3 EEVEE + Cycles transparency/refraction flags without warnings."""
    if hasattr(material, "surface_render_method"):
        try:
            material.surface_render_method = "BLENDED"
        except Exception:
            pass
    if hasattr(material, "use_backface_culling"):
        try:
            material.use_backface_culling = False
        except Exception:
            pass
    if hasattr(material, "use_raytrace_refraction"):
        try:
            material.use_raytrace_refraction = True
        except Exception:
            pass
    if hasattr(material, "use_transparent_shadow"):
        try:
            material.use_transparent_shadow = True
        except Exception:
            pass


def _apply_snow_shader(material: bpy.types.Material, spec: mapshaders.MapMaterialShader, group: bpy.types.ShaderNodeTree) -> bool:
    tree = _ensure_material_nodes(material)
    if tree is None:
        return False
    if any(n.type == "GROUP" and n.node_tree == group for n in tree.nodes):
        return False
    # Insert upstream of CS2_Live_Wetness if already present, else upstream of Principled BSDF.
    target_node = next(
        (n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None and n.node_tree.name == WETNESS_GROUP_NAME),
        None,
    )
    if target_node is None:
        target_node = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if target_node is None:
        return False

    node = tree.nodes.new("ShaderNodeGroup")
    node.name = SNOW_GLINT_GROUP_NAME
    node.label = SNOW_GLINT_GROUP_NAME
    node.node_tree = group
    node.location = (target_node.location.x - 260.0, target_node.location.y + 40.0)
    node.inputs["Glint Strength"].default_value = float(spec.snow_glint or 0.85)
    links = tree.links

    for socket_name in ("Base Color", "Roughness", "Normal", "Coat Weight"):
        target = target_node.inputs.get(socket_name)
        src_in = node.inputs.get(socket_name)
        src_out = node.outputs.get(socket_name)
        if target is None or src_in is None or src_out is None:
            continue
        if target.is_linked:
            link = target.links[0]
            upstream = link.from_socket
            links.remove(link)
            links.new(upstream, src_in)
        elif socket_name == "Normal":
            geom = tree.nodes.new("ShaderNodeNewGeometry")
            geom.name = "Snow Input Normal"
            geom.location = (node.location.x - 220.0, node.location.y - 120.0)
            links.new(geom.outputs["Normal"], src_in)
        elif socket_name == "Base Color":
            vals = tuple(target.default_value)
            if len(vals) == 3:
                vals = (*vals, 1.0)
            src_in.default_value = vals
        else:
            src_in.default_value = float(target.default_value)
        links.new(src_out, target)

    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    sparkle_out = node.outputs.get("Sparkle BSDF")
    if principled is not None and sparkle_out is not None and tree.nodes.get("CS2 Snow Sparkle Add") is None:
        bsdf_out = principled.outputs.get("BSDF")
        if bsdf_out is not None and bsdf_out.is_linked:
            downstream = [l.to_socket for l in list(bsdf_out.links)]
            for l in list(bsdf_out.links):
                links.remove(l)
            add_shader = tree.nodes.new("ShaderNodeAddShader")
            add_shader.name = "CS2 Snow Sparkle Add"
            add_shader.label = "CS2 Snow Sparkle Add"
            add_shader.location = (principled.location.x + 260.0, principled.location.y)
            links.new(bsdf_out, add_shader.inputs[0])
            links.new(sparkle_out, add_shader.inputs[1])
            for dst in downstream:
                links.new(add_shader.outputs["Shader"], dst)

    material[MAP_SHADER_KIND_PROP] = "snow"
    return True


def _strip_wetness_and_lightmap(material: bpy.types.Material) -> None:
    """Remove any injected wetness/lightmap nodes before replacing a glass/water material."""
    tree = material.node_tree
    if tree is None:
        return
    links = tree.links
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    for node in list(tree.nodes):
        if node.type == "GROUP" and node.node_tree is not None and node.node_tree.name == WETNESS_GROUP_NAME:
            if principled is not None:
                for sock_name in ("Base Color", "Roughness", "Normal", "Coat Weight", "Specular IOR Level"):
                    in_sock = node.inputs.get(sock_name)
                    target = principled.inputs.get(sock_name)
                    if target is None or in_sock is None:
                        continue
                    if any(l.from_node == node for l in target.links):
                        for l in list(target.links):
                            links.remove(l)
                        if in_sock.is_linked:
                            links.new(in_sock.links[0].from_socket, target)
            tree.nodes.remove(node)
        elif (
            (node.type == "GROUP" and node.node_tree is not None and node.node_tree.name == LIGHTMAP_GROUP_NAME)
            or node.name
            in (
                "CS2 Live Lightmap",
                "CS2 Lightmap Emission",
                "CS2 Lightmap Add",
                "CS2 Lightmap Normal Decode",
                "CS2 Lightmap Normal Bias",
            )
        ):
            tree.nodes.remove(node)


def _apply_glass_shader(material: bpy.types.Material, spec: mapshaders.MapMaterialShader, group: bpy.types.ShaderNodeTree) -> bool:
    tree = _ensure_material_nodes(material)
    if tree is None:
        return False
    if any(n.type == "GROUP" and n.node_tree == group for n in tree.nodes):
        _set_transmissive_material_flags(material)
        material[MAP_SHADER_KIND_PROP] = "glass"
        return False
    _strip_wetness_and_lightmap(material)
    output = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputMaterial")
        output.location = (420, 0)
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)

    dust_color_sock = None
    dust_alpha_sock = None
    normal_sock = None
    if principled is not None:
        base_in = principled.inputs.get("Base Color")
        if base_in is not None and base_in.is_linked:
            dust_color_sock = base_in.links[0].from_socket
        alpha_in = principled.inputs.get("Alpha")
        if alpha_in is not None and alpha_in.is_linked:
            dust_alpha_sock = alpha_in.links[0].from_socket
        norm_in = principled.inputs.get("Normal")
        if norm_in is not None and norm_in.is_linked:
            normal_sock = norm_in.links[0].from_socket

    node = tree.nodes.new("ShaderNodeGroup")
    node.name = GLASS_GROUP_NAME
    node.label = GLASS_GROUP_NAME
    node.node_tree = group
    node.location = (output.location.x - 280.0, output.location.y)

    if dust_color_sock is not None:
        tree.links.new(dust_color_sock, node.inputs["Dust Color"])
    if dust_alpha_sock is not None:
        tree.links.new(dust_alpha_sock, node.inputs["Dust Alpha"])
    else:
        node.inputs["Dust Alpha"].default_value = 0.0
    if normal_sock is not None:
        tree.links.new(normal_sock, node.inputs["Normal"])
    else:
        geom = tree.nodes.new("ShaderNodeNewGeometry")
        geom.name = "Glass Input Normal"
        geom.location = (node.location.x - 220.0, node.location.y - 120.0)
        tree.links.new(geom.outputs["Normal"], node.inputs["Normal"])

    node.inputs["Tint Color"].default_value = (*spec.glass_tint, 1.0)
    node.inputs["Transmission"].default_value = float(spec.glass_transmission)
    node.inputs["Roughness"].default_value = float(spec.glass_roughness)
    node.inputs["IOR"].default_value = float(spec.glass_ior)
    node.inputs["No Shadow"].default_value = 1.0 if spec.glass_no_shadow else 0.0

    for link in list(output.inputs["Surface"].links):
        tree.links.remove(link)
    tree.links.new(node.outputs["Shader"], output.inputs["Surface"])

    _set_transmissive_material_flags(material)
    material[MAP_SHADER_KIND_PROP] = "glass"
    if WETNESS_MATERIAL_PROP in material.keys():
        del material[WETNESS_MATERIAL_PROP]
    if LIGHTMAP_MATERIAL_PROP in material.keys():
        del material[LIGHTMAP_MATERIAL_PROP]
    return True


def _apply_water_shader(material: bpy.types.Material, spec: mapshaders.MapMaterialShader, group: bpy.types.ShaderNodeTree) -> bool:
    tree = _ensure_material_nodes(material)
    if tree is None:
        return False
    if any(n.type == "GROUP" and n.node_tree == group for n in tree.nodes):
        _set_transmissive_material_flags(material)
        material[MAP_SHADER_KIND_PROP] = "water"
        return False
    _strip_wetness_and_lightmap(material)
    output = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputMaterial")
        output.location = (420, 0)
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)

    normal_sock = None
    if principled is not None:
        norm_in = principled.inputs.get("Normal")
        if norm_in is not None and norm_in.is_linked:
            normal_sock = norm_in.links[0].from_socket

    node = tree.nodes.new("ShaderNodeGroup")
    node.name = WATER_GROUP_NAME
    node.label = WATER_GROUP_NAME
    node.node_tree = group
    node.location = (output.location.x - 280.0, output.location.y)

    if normal_sock is not None:
        tree.links.new(normal_sock, node.inputs["Normal"])
        node.inputs["Has Normal"].default_value = 1.0
    else:
        node.inputs["Has Normal"].default_value = 0.0

    node.inputs["Fog Color"].default_value = (*spec.water_fog_color, 1.0)
    node.inputs["Decay Color"].default_value = (*spec.water_decay_color, 1.0)
    node.inputs["Ripple Strength"].default_value = float(spec.water_ripple_strength)
    node.inputs["Decay Strength"].default_value = float(spec.water_decay_strength)

    for link in list(output.inputs["Surface"].links):
        tree.links.remove(link)
    tree.links.new(node.outputs["Shader"], output.inputs["Surface"])

    _set_transmissive_material_flags(material)
    material[MAP_SHADER_KIND_PROP] = "water"
    if WETNESS_MATERIAL_PROP in material.keys():
        del material[WETNESS_MATERIAL_PROP]
    if LIGHTMAP_MATERIAL_PROP in material.keys():
        del material[LIGHTMAP_MATERIAL_PROP]
    return True


def _apply_map_tint_and_uv2(
    material: bpy.types.Material,
    spec: mapshaders.MapMaterialShader,
    uv2_map_name: str | None = None,
) -> bool:
    """Wire real non-white material g_vColorTint and optional UV2 detail contrast.

    NEVER touches _COLOR_0 (which stores foliage/cloth wind flutter weights with G=0).
    """
    tree = _ensure_material_nodes(material)
    if tree is None:
        return False
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if principled is None:
        return False
    blend_node = next(
        (n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None and n.node_tree.name == LAYER_BLEND_GROUP_NAME),
        None,
    )
    if blend_node is not None and blend_node.inputs.get("Base Color 1") is not None:
        base = blend_node.inputs["Base Color 1"]
    else:
        target_node = next(
            (n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None and n.node_tree.name == SNOW_GLINT_GROUP_NAME),
            None,
        )
        if target_node is None:
            target_node = next(
                (n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None and n.node_tree.name == WETNESS_GROUP_NAME),
                principled,
            )
        base = target_node.inputs.get("Base Color")
        if base is None:
            base = principled.inputs.get("Base Color")
    if base is None:
        return False
    changed = False

    if spec.color_tint is not None and tree.nodes.get(TINT_NODE_NAME) is None:
        already_baked = False
        if not base.is_linked:
            cur = tuple(base.default_value)[:3]
            if all(abs(cur[i] - spec.color_tint[i]) < 0.03 for i in range(3)):
                already_baked = True
        if not already_baked:
            mul = tree.nodes.new("ShaderNodeVectorMath")
            mul.name = TINT_NODE_NAME
            mul.label = TINT_NODE_NAME
            mul.operation = "MULTIPLY"
            mul.inputs[1].default_value = tuple(spec.color_tint)
            mul.location = (principled.location.x - 180.0, principled.location.y + 180.0)
            if base.is_linked:
                link = base.links[0]
                upstream = link.from_socket
                tree.links.remove(link)
                tree.links.new(upstream, mul.inputs[0])
            else:
                rgb = tree.nodes.new("ShaderNodeRGB")
                rgb.name = "CS2_Map_Tint_Base"
                rgb.location = (mul.location.x - 200.0, mul.location.y)
                vals = tuple(base.default_value)
                rgb.outputs[0].default_value = (*vals[:3], 1.0)
                tree.links.new(rgb.outputs[0], mul.inputs[0])
            tree.links.new(mul.outputs["Vector"], base)
            changed = True

    if spec.uv2_detail_blend > 0.01 and uv2_map_name and tree.nodes.get(UV2_DETAIL_NODE_NAME) is None:
        uv_node = tree.nodes.new("ShaderNodeUVMap")
        uv_node.name = "CS2_Map_UV2_Map"
        uv_node.uv_map = uv2_map_name
        uv_node.location = (principled.location.x - 760.0, principled.location.y + 340.0)

        mapping = tree.nodes.new("ShaderNodeMapping")
        mapping.name = "CS2_Map_UV2_Scale"
        mapping.inputs["Scale"].default_value = (spec.uv2_detail_scale[0], spec.uv2_detail_scale[1], 1.0)
        mapping.location = (principled.location.x - 560.0, principled.location.y + 340.0)
        tree.links.new(uv_node.outputs["UV"], mapping.inputs["Vector"])

        noise = tree.nodes.new("ShaderNodeTexNoise")
        noise.name = "CS2_Map_UV2_Noise"
        noise.noise_dimensions = "2D"
        noise.inputs["Scale"].default_value = 8.0
        noise.inputs["Detail"].default_value = 3.0
        noise.location = (principled.location.x - 360.0, principled.location.y + 340.0)
        tree.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

        amp = min(0.20, float(spec.uv2_detail_blend) * 0.22)
        mod = tree.nodes.new("ShaderNodeMapRange")
        mod.name = "CS2_Map_UV2_Range"
        mod.clamp = True
        mod.inputs["To Min"].default_value = 1.0 - amp
        mod.inputs["To Max"].default_value = 1.0 + amp
        mod.location = (principled.location.x - 180.0, principled.location.y + 340.0)
        tree.links.new(_output(noise, "Fac", "Factor"), mod.inputs["Value"])

        scale_node = tree.nodes.new("ShaderNodeVectorMath")
        scale_node.name = UV2_DETAIL_NODE_NAME
        scale_node.label = UV2_DETAIL_NODE_NAME
        scale_node.operation = "SCALE"
        scale_node.location = (principled.location.x - 180.0, principled.location.y + 80.0)
        if base.is_linked:
            link = base.links[0]
            upstream = link.from_socket
            tree.links.remove(link)
            tree.links.new(upstream, scale_node.inputs[0])
        else:
            vals = tuple(base.default_value)[:3]
            scale_node.inputs[0].default_value = vals
        tree.links.new(mod.outputs["Result"], scale_node.inputs["Scale"])
        tree.links.new(scale_node.outputs["Vector"], base)
        changed = True

    if changed and MAP_SHADER_KIND_PROP not in material.keys():
        material[MAP_SHADER_KIND_PROP] = "tint"
    return changed


def _secondary_uv_by_material(top: bpy.types.Collection) -> dict[bpy.types.Material, str]:
    """Find a secondary non-lightmap UV layer name per material, if any mesh carries one."""
    found: dict[bpy.types.Material, str] = {}
    for obj in top.all_objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        uvs = [layer.name for layer in obj.data.uv_layers if layer.name != LIGHTMAP_UV]
        if len(uvs) < 2:
            continue
        uv2 = uvs[1]
        for slot in obj.material_slots:
            if slot.material is not None and slot.material not in found:
                found[slot.material] = uv2
    return found


def _make_layer_blend_group() -> bpy.types.ShaderNodeTree:
    """Build the shared CS2_Map_LayerBlend group driven by `_TEXCOORD_4` (VertexPaintBlendParams).

    NEVER reads `_COLOR_0` (foliage/cloth wind weights). When `_TEXCOORD_4` is absent
    on a mesh, Blender evaluates it to (0, 0, 0, 0) -> exact Layer 1 identity.
    """
    existing = bpy.data.node_groups.get(LAYER_BLEND_GROUP_NAME)
    if existing is not None:
        return existing
    group = bpy.data.node_groups.new(LAYER_BLEND_GROUP_NAME, "ShaderNodeTree")
    group.use_fake_user = True
    interface = group.interface
    in_sockets = (
        ("Base Color 1", "NodeSocketColor", (0.5, 0.5, 0.5, 1.0)),
        ("Base Color 2", "NodeSocketColor", (0.5, 0.5, 0.5, 1.0)),
        ("Normal 1", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("Normal 2", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("Has Normal 2", "NodeSocketFloat", 0.0),
    )
    for name, kind, default in in_sockets:
        sock = interface.new_socket(name=name, in_out="INPUT", socket_type=kind)
        try:
            sock.default_value = default
        except (AttributeError, TypeError, ValueError):
            pass
    interface.new_socket(name="Base Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    interface.new_socket(name="Normal", in_out="OUTPUT", socket_type="NodeSocketVector")

    nodes = group.nodes
    links = group.links
    group_in = nodes.new("NodeGroupInput")
    group_in.name = "Blend Inputs"
    group_in.location = (-780, 0)
    group_out = nodes.new("NodeGroupOutput")
    group_out.name = "Blend Outputs"
    group_out.location = (560, 0)

    attr = nodes.new("ShaderNodeAttribute")
    attr.name = "Blend Weight Attribute"
    attr.attribute_type = "GEOMETRY"
    attr.attribute_name = BLEND_ATTR_NAME
    attr.location = (-780, 320)

    sep = nodes.new("ShaderNodeSeparateColor")
    sep.name = "Blend Weight Split"
    sep.location = (-560, 320)
    links.new(attr.outputs["Color"], sep.inputs["Color"])

    # Gentle smoothstep for natural masonry/plaster/soil transitions without hard jagged seams.
    weight_map = nodes.new("ShaderNodeMapRange")
    weight_map.name = "Blend Weight Curve"
    weight_map.interpolation_type = "SMOOTHSTEP"
    weight_map.clamp = True
    weight_map.location = (-340, 320)
    weight_map.inputs["From Min"].default_value = 0.05
    weight_map.inputs["From Max"].default_value = 0.95
    weight_map.inputs["To Min"].default_value = 0.0
    weight_map.inputs["To Max"].default_value = 1.0
    links.new(sep.outputs["Red"], weight_map.inputs["Value"])
    w2 = weight_map.outputs["Result"]

    col_mix = nodes.new("ShaderNodeMix")
    col_mix.name = "Blend Base Color"
    col_mix.data_type = "RGBA"
    col_mix.clamp_factor = True
    col_mix.location = (180, 140)
    links.new(w2, _mix_socket(col_mix.inputs, "Factor_Float"))
    links.new(group_in.outputs["Base Color 1"], _mix_socket(col_mix.inputs, "A_Color"))
    links.new(group_in.outputs["Base Color 2"], _mix_socket(col_mix.inputs, "B_Color"))
    links.new(_mix_socket(col_mix.outputs, "Result_Color"), group_out.inputs["Base Color"])

    norm_fac = _math(nodes, links, "MULTIPLY", w2, group_in.outputs["Has Normal 2"], name="Blend Normal Weight")
    norm_mix = nodes.new("ShaderNodeMix")
    norm_mix.name = "Blend Normal"
    norm_mix.data_type = "VECTOR"
    norm_mix.clamp_factor = True
    norm_mix.location = (180, -140)
    links.new(norm_fac, _mix_socket(norm_mix.inputs, "Factor_Float"))
    links.new(group_in.outputs["Normal 1"], _mix_socket(norm_mix.inputs, "A_Vector"))
    links.new(group_in.outputs["Normal 2"], _mix_socket(norm_mix.inputs, "B_Vector"))
    links.new(_mix_socket(norm_mix.outputs, "Result_Vector"), group_out.inputs["Normal"])
    return group


def _load_packed_blend_image(
    file_path: str,
    *,
    is_normal: bool,
    image_cache: dict[str, bpy.types.Image],
) -> bpy.types.Image | None:
    if not file_path:
        return None
    key = f"{file_path}|{'N' if is_normal else 'C'}"
    cached = image_cache.get(key)
    if cached is not None:
        return cached
    p = Path(file_path)
    if not p.is_file():
        return None
    try:
        img = bpy.data.images.load(str(p), check_existing=False)
    except RuntimeError:
        return None
    try:
        img.colorspace_settings.name = "Non-Color" if is_normal else "sRGB"
    except TypeError:
        pass
    try:
        img.pack()
    except Exception:
        pass
    image_cache[key] = img
    return img


def _apply_blend_shader(
    material: bpy.types.Material,
    spec: mapshaders.MapMaterialShader,
    group: bpy.types.ShaderNodeTree,
    image_cache: dict[str, bpy.types.Image],
) -> bool:
    """Wire Layer 2 albedo & optional normal into a `csgo_environment_blend.vfx` material."""
    if not spec.blend_color2_file:
        return False
    tree = _ensure_material_nodes(material)
    if tree is None:
        return False
    if any(n.type == "GROUP" and n.node_tree == group for n in tree.nodes):
        material[MAP_SHADER_KIND_PROP] = "blend"
        return False

    img_col2 = _load_packed_blend_image(spec.blend_color2_file, is_normal=False, image_cache=image_cache)
    if img_col2 is None:
        return False

    target_node = next(
        (n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None and n.node_tree.name == WETNESS_GROUP_NAME),
        None,
    )
    if target_node is None:
        target_node = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if target_node is None:
        return False

    base_in = target_node.inputs.get("Base Color")
    if base_in is None:
        return False
    norm_in = target_node.inputs.get("Normal")

    links = tree.links
    node = tree.nodes.new("ShaderNodeGroup")
    node.name = LAYER_BLEND_GROUP_NAME
    node.label = LAYER_BLEND_GROUP_NAME
    node.node_tree = group
    node.location = (target_node.location.x - 280.0, target_node.location.y + 40.0)

    # Layer 1 Base Color
    if base_in.is_linked:
        link = base_in.links[0]
        upstream = link.from_socket
        links.remove(link)
        links.new(upstream, node.inputs["Base Color 1"])
    else:
        vals = tuple(base_in.default_value)
        node.inputs["Base Color 1"].default_value = (*vals[:3], 1.0)
    links.new(node.outputs["Base Color"], base_in)

    # Layer 2 UV (scaled by g_vTexCoordScale2)
    uv_coord = tree.nodes.new("ShaderNodeTexCoord")
    uv_coord.name = "CS2_Blend_UV"
    uv_coord.location = (node.location.x - 740.0, node.location.y - 260.0)
    uv_out = uv_coord.outputs["UV"]
    sx, sy = spec.blend_scale2
    if abs(sx - 1.0) > 1e-3 or abs(sy - 1.0) > 1e-3:
        mapping = tree.nodes.new("ShaderNodeMapping")
        mapping.name = "CS2_Blend_UV2_Scale"
        mapping.inputs["Scale"].default_value = (float(sx), float(sy), 1.0)
        mapping.location = (node.location.x - 560.0, node.location.y - 260.0)
        links.new(uv_out, mapping.inputs["Vector"])
        uv_out = mapping.outputs["Vector"]

    tex_c2 = tree.nodes.new("ShaderNodeTexImage")
    tex_c2.name = "CS2_Blend_Color2"
    tex_c2.image = img_col2
    tex_c2.location = (node.location.x - 380.0, node.location.y - 200.0)
    links.new(uv_out, tex_c2.inputs["Vector"])
    c2_out = tex_c2.outputs["Color"]
    if spec.blend_tint2 is not None:
        tint2 = tree.nodes.new("ShaderNodeVectorMath")
        tint2.name = "CS2_Blend_Tint2"
        tint2.operation = "MULTIPLY"
        tint2.inputs[1].default_value = tuple(spec.blend_tint2)
        tint2.location = (node.location.x - 160.0, node.location.y - 200.0)
        links.new(c2_out, tint2.inputs[0])
        c2_out = tint2.outputs["Vector"]
    links.new(c2_out, node.inputs["Base Color 2"])

    # Layer 1 & Layer 2 Normals
    img_n2 = _load_packed_blend_image(spec.blend_normal2_file, is_normal=True, image_cache=image_cache) if spec.blend_normal2_file else None
    if norm_in is not None:
        if norm_in.is_linked:
            nlink = norm_in.links[0]
            n_up = nlink.from_socket
            links.remove(nlink)
            links.new(n_up, node.inputs["Normal 1"])
        else:
            geom = tree.nodes.new("ShaderNodeNewGeometry")
            geom.name = "CS2_Blend_BaseNormal"
            geom.location = (node.location.x - 220.0, node.location.y - 360.0)
            links.new(geom.outputs["Normal"], node.inputs["Normal 1"])
        if img_n2 is not None:
            tex_n2 = tree.nodes.new("ShaderNodeTexImage")
            tex_n2.name = "CS2_Blend_Normal2_Tex"
            tex_n2.image = img_n2
            tex_n2.location = (node.location.x - 420.0, node.location.y - 460.0)
            links.new(uv_out, tex_n2.inputs["Vector"])
            nmap2 = tree.nodes.new("ShaderNodeNormalMap")
            nmap2.name = "CS2_Blend_Normal2"
            nmap2.location = (node.location.x - 200.0, node.location.y - 460.0)
            links.new(tex_n2.outputs["Color"], nmap2.inputs["Color"])
            links.new(nmap2.outputs["Normal"], node.inputs["Normal 2"])
            node.inputs["Has Normal 2"].default_value = 1.0
        else:
            node.inputs["Has Normal 2"].default_value = 0.0
        links.new(node.outputs["Normal"], norm_in)

    material[MAP_SHADER_KIND_PROP] = "blend"
    return True


def _apply_opaque_window_shader(
    material: bpy.types.Material,
    spec: mapshaders.MapMaterialShader,
) -> bool:
    """Keep parallax/opaque painted windows opaque and rich (never transparent white holes)."""
    if material.get(MAP_SHADER_KIND_PROP) == "opaque_window":
        return False
    tree = _ensure_material_nodes(material)
    if tree is None:
        return False
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if principled is None:
        return False

    # Add realistic architectural glass clearcoat sheen over the painted interior texture.
    coat = principled.inputs.get("Coat Weight")
    if coat is not None and not coat.is_linked and float(coat.default_value) < 0.65:
        coat.default_value = 0.65
    coat_rough = principled.inputs.get("Coat Roughness")
    if coat_rough is not None and not coat_rough.is_linked:
        coat_rough.default_value = 0.06
    rough = principled.inputs.get("Roughness")
    if rough is not None and not rough.is_linked and float(rough.default_value) > 0.35:
        rough.default_value = 0.25

    # Prevent over-bright self-illum masks from blowing opaque windows into solid white quads.
    if spec.emissive_clamp is not None:
        em = principled.inputs.get("Emission Strength")
        if em is not None and not em.is_linked and float(em.default_value) > spec.emissive_clamp:
            em.default_value = float(spec.emissive_clamp)

    material[MAP_SHADER_KIND_PROP] = "opaque_window"
    return True


def _apply_map_shaders(top: bpy.types.Collection, extras: dict | None = None) -> dict[str, int]:
    """Upgrade eligible CS2 map materials with snow glint, refractive glass, water, blends, windows & tint/UV2."""
    raw_specs = extras.get("shaders") if isinstance(extras, dict) else None
    spec_map: dict[str, mapshaders.MapMaterialShader] = {}
    if isinstance(raw_specs, dict):
        for key, value in raw_specs.items():
            spec = mapshaders.MapMaterialShader.from_dict(value)
            if spec is not None:
                spec_map[mapshaders.normalize_material_name(key)] = spec

    stats: dict[str, int] = {"snow": 0, "glass": 0, "water": 0, "tint": 0}
    blend_count = 0
    opaque_window_count = 0
    snow_group = None
    glass_group = None
    water_group = None
    blend_group = None
    blend_image_cache: dict[str, bpy.types.Image] = {}
    uv2_lookup = _secondary_uv_by_material(top)

    materials: dict[bpy.types.Material, None] = {}
    for obj in top.all_objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        for slot in obj.material_slots:
            if slot.material is not None and slot.material.library is None:
                materials[slot.material] = None
    if not materials:
        for mat in bpy.data.materials:
            if mat.library is None:
                materials[mat] = None

    for material in materials:
        stem = mapshaders.normalize_material_name(material.name)
        spec = spec_map.get(stem)
        if spec is None:
            spec = mapshaders.classify_material_name(material.name)
        if spec is None:
            continue
        try:
            if spec.kind == "glass":
                if glass_group is None:
                    glass_group = _make_glass_group()
                if _apply_glass_shader(material, spec, glass_group):
                    stats["glass"] += 1
            elif spec.kind == "opaque_window":
                if _apply_opaque_window_shader(material, spec):
                    opaque_window_count += 1
            elif spec.kind == "water":
                if water_group is None:
                    water_group = _make_water_group()
                if _apply_water_shader(material, spec, water_group):
                    stats["water"] += 1
            elif spec.kind == "snow":
                if snow_group is None:
                    snow_group = _make_snow_glint_group()
                if _apply_snow_shader(material, spec, snow_group):
                    stats["snow"] += 1
                if spec.color_tint is not None or spec.uv2_detail_blend > 0.01:
                    if _apply_map_tint_and_uv2(material, spec, uv2_lookup.get(material)):
                        stats["tint"] += 1
            elif spec.kind == "blend":
                if spec.color_tint is not None or spec.uv2_detail_blend > 0.01:
                    if _apply_map_tint_and_uv2(material, spec, uv2_lookup.get(material)):
                        stats["tint"] += 1
                if spec.blend_color2_file:
                    if blend_group is None:
                        blend_group = _make_layer_blend_group()
                    if _apply_blend_shader(material, spec, blend_group, blend_image_cache):
                        blend_count += 1
            elif spec.kind == "tint":
                if _apply_map_tint_and_uv2(material, spec, uv2_lookup.get(material)):
                    stats["tint"] += 1
        except Exception as exc:
            print("MAP shader material skipped:", material.name, exc)

    if blend_count > 0:
        stats["blend"] = blend_count
    if opaque_window_count > 0:
        stats["opaque_window"] = opaque_window_count

    top[SHADERS_READY_PROP] = True
    top[SHADER_STATS_PROP] = json.dumps(stats, separators=(",", ":"))
    return stats


def upgrade(existing: Path, out: Path, name: str, extras_path: Path) -> dict[str, int]:
    """Add baked lightmaps and VRF map shaders to an already built map library."""
    _set_allocator_soft_limit()
    bpy.ops.wm.open_mainfile(filepath=str(existing), load_ui=False)
    extras = _read_extras(extras_path)
    if extras is None:
        raise RuntimeError(f"could not read lightmap extras: {extras_path}")
    top = next((c for c in bpy.data.collections if c.get(MAP_NAME_PROP) == name), None)
    if top is None:
        raise RuntimeError(f"{existing.name} does not hold the map '{name}'.")
    if not top.get(NORMALS_CLEANED_PROP):
        try:
            normal_stats = _clean_and_sharpen_map_normals(list(top.all_objects))
            top[NORMALS_CLEANED_PROP] = True
            print("MAP normals during upgrade:", normal_stats)
        except Exception as exc:
            print("MAP normals skipped during upgrade:", exc)
        _flush_memory()
    if not top.get(WETNESS_READY_PROP):
        try:
            _add_wetness(top)
        except Exception as exc:
            print("MAP wetness skipped during upgrade:", exc)
    _flush_memory()
    stats = _apply_lightmaps(top, extras, name)
    _flush_memory()
    for world in bpy.data.worlds:
        if world.get(MAP_NAME_PROP) == name and world.get(WORLD_KIND_PROP, "sky") == "sky":
            env = next((n for n in world.node_tree.nodes if n.type == "TEX_ENVIRONMENT" and n.image), None) if world.node_tree else None
            if env is not None:
                strength = float(world.get("cs2rig_sky_strength") or 1.0)
                eff_mean = _sky_exr_mean_luminance(env.image) * max(0.01, strength)
                d_scale = maplights.calibrate_sky_diffuse_scale(eff_mean)
                g_scale = max(d_scale, maplights.calibrate_sky_glossy_scale(eff_mean))
                _inject_sky_indirect_split(world, d_scale, g_scale)
                sun_energy = max(
                    (
                        float(o.data.energy)
                        for o in top.all_objects
                        if o.type == "LIGHT" and o.data is not None and o.data.type == "SUN"
                    ),
                    default=0.0,
                )
                ev = maplights.calibrate_sky_exposure_ev(eff_mean, sun_energy, extras.get("exposure"))
                world[SKY_EXPOSURE_EV_PROP] = float(ev)
                top[SKY_EXPOSURE_EV_PROP] = float(ev)
    try:
        shader_stats = _apply_map_shaders(top, extras)
        print("MAP shaders during upgrade:", shader_stats)
    except Exception as exc:
        print("MAP shaders skipped during upgrade:", exc)
    _flush_memory()
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True, relative_remap=True)
    return stats


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :]
    if args and args[0] == "--lightmaps-only":
        existing, out, name = Path(args[1]), Path(args[2]), args[3]
        extras_path = Path(args[4]) if len(args) > 4 else None
        if extras_path is None:
            raise RuntimeError("--lightmaps-only needs a lightmap extras JSON file.")
        result = upgrade(existing, out, name, extras_path)
        print("MAP UPGRADED", result)
    else:
        result = build(Path(args[0]), Path(args[1]), args[2], Path(args[3]) if len(args) > 3 else None)
        print("MAP BUILT", result)
