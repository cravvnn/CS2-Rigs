"""Live map environments: editable sun, sky, lamps, distance fog, props and wetness.

Nothing in a built map library is ever modified. Every edit works on local data:

- the map's HDR sky is cloned with ``world.copy()`` so the packed EXR stays
  library-linked while its Mapping, tint and Background nodes become editable;
- the map's sun and interior lamps are copied into a local ``<map> Live Lights``
  collection and the map's own ``<map>_lights`` collection is excluded through
  the view layer's ``LayerCollection.exclude``;
- animated props are played at another speed by copying their armatures and
  child meshes into a local ``<map> Live Props`` collection with an NLA strip
  whose ``scale`` sets the speed;
- distance fog is a Blender 5.3 compositor node group using the Mist and Depth
  passes, so the HDR sky stays untouched while geometry fades into fog colour;
- wetness is a value on every view layer (``cs2_wetness``) read by the shared
  ``CS2_Live_Wetness`` shader group built into the map library.

Map Environment Only mode builds a map's real sky, sun, lamps, fog, indoor
cubemap probes and teleport spots straight from the game files in a few
seconds, with no map geometry.
"""

from __future__ import annotations

import json
import math
import shutil
import tempfile
from dataclasses import asdict
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from .core import log as log_mod
from .core import maplib, maplightmaps
from .core import maplights
from .core import maplive as core_maplive
from .core.maplightmaps import (
    LIGHTMAP_ATTR,
    LIGHTMAP_EEVEE_GAIN,
    LIGHTMAP_GAIN_ATTR,
    LIGHTMAP_READY_PROP,
    LIGHTMAP_RES_PROP,
    LIGHTMAP_SKY_BASE_NODE,
    LIGHTMAP_SKY_FILL_ATTR,
)
from .core.maplive import (
    ANIMATED_COLLECTION_PROP,
    ANIMATED_SUFFIX,
    ENV_ONLY_PROP,
    FOG_CACHE_NAME,
    FOG_FALLBACK_COLOR,
    FOG_PROP,
    LIVE_FOG_GROUP_PREFIX,
    LIVE_LAMP_SOURCE_PROP,
    LIVE_LIGHTS_SUFFIX,
    LIVE_PROPS_SUFFIX,
    LIVE_SKY_PREFIX,
    LIVE_STATE_PROP,
    PROP_LOOP_PROP,
    PROP_MODEL_PROP,
    WETNESS_ATTR,
    WETNESS_READY_PROP,
    FogParams,
)
from .map_build import (
    LIGHT_CLASS_PROP,
    LIGHT_TARGET_PROP,
    MAP_NAME_PROP,
    PROBE_INDEX_PROP,
    PROBE_LABEL_PROP,
    PROBE_WORLDS_PROP,
    SKY_CYCLES_ATTR,
    SKY_EXPOSURE_EV_PROP,
    SKY_INDIRECT_NODE_NAME,
    SKY_WORLD_PROP,
    WORLD_KIND_PROP,
)

# Local runtime markers (never written onto library datablocks).
LIVE_MAP_PROP = "cs2rig_live_map"
LIVE_INDIRECT_SHIM_PROP = "cs2rig_indirect_shim"  # local copy created solely to inject indirect sky split
LIVE_KIND_PROP = "cs2rig_live_kind"  # "lights" | "props" | "sun" | "lamp"
LIVE_BASE_WORLD_PROP = "cs2rig_live_base_world"
LIVE_BASE_WORLD_LIB_PROP = "cs2rig_live_base_world_library"
LIVE_BASE_ROTATION_PROP = "cs2rig_live_base_rotation"  # degrees
LIVE_BASE_STRENGTH_PROP = "cs2rig_live_base_strength"
LIVE_BASE_TINT_PROP = "cs2rig_live_base_tint"
LIVE_BASE_AZIMUTH_PROP = "cs2rig_live_base_azimuth"
LIVE_BASE_ELEVATION_PROP = "cs2rig_live_base_elevation"
LIVE_BASE_ENERGY_PROP = "cs2rig_live_base_energy"
LIVE_BASE_COLOR_PROP = "cs2rig_live_base_color"
LIVE_BASE_ANGLE_PROP = "cs2rig_live_base_angle"
LIVE_HID_SOURCE_PROP = "cs2rig_live_hid_source"  # "lights" | "crop"
LIVE_SOURCES_PROP = "cs2rig_live_sources"
LIVE_SOURCE_ARM_PROP = "cs2rig_live_source_armature"
LIVE_PREV_EXCLUDE_PROP = "cs2rig_live_prev_exclude"
LIVE_PREV_HIDDEN_PROP = "cs2rig_live_prev_hidden"
LIVE_PREV_CROP_PROP = "cs2rig_live_prev_crop"
LIVE_LIGHTMAP_PROP = "cs2rig_live_lightmap"
LIVE_FOG_NODE_PROP = "cs2rig_live_fog"
LIVE_FOG_OWNER_PROP = "cs2rig_live_fog_owner"
LIVE_FOG_PREV_USE_PROP = "cs2rig_live_fog_prev_use_compositing"
LIVE_FOG_PREV_RECORDED_PROP = "cs2rig_live_fog_prev_recorded"
ENV_SOURCE_PROP = "cs2rig_env_source"

SKY_NODE_TINT = "CS2 Live Sky Tint"
FOG_NODE_RL = "CS2 Fog Render Layers"
FOG_NODE_SKY_MASK = "CS2 Fog Sky Mask"
FOG_NODE_MIST_CLAMPED = "CS2 Fog Mist Clamped"
FOG_NODE_MIST_SHAPED = "CS2 Fog Mist Shaped"
FOG_NODE_DENSITY = "CS2 Fog Density"
FOG_NODE_OPACITY = "CS2 Fog Opacity"
FOG_NODE_FACTOR = "CS2 Fog Factor"
FOG_NODE_COLOR = "CS2 Fog Color"
FOG_NODE_MIX = "CS2 Fog Mix"

FOG_TAG_NODES = (
    FOG_NODE_RL,
    FOG_NODE_SKY_MASK,
    FOG_NODE_MIST_CLAMPED,
    FOG_NODE_MIST_SHAPED,
    FOG_NODE_DENSITY,
    FOG_NODE_OPACITY,
    FOG_NODE_FACTOR,
    FOG_NODE_COLOR,
    FOG_NODE_MIX,
)


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _as_rgb3(value, default: tuple[float, float, float]) -> tuple[float, float, float]:
    try:
        return (float(value[0]), float(value[1]), float(value[2]))
    except (TypeError, ValueError, IndexError):
        return default


# ---------------------------------------------------------------------------
# Scene state JSON
# ---------------------------------------------------------------------------


def _read_states(scene: bpy.types.Scene) -> dict:
    raw = scene.get(LIVE_STATE_PROP) if scene is not None else None
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_states(scene: bpy.types.Scene, states: dict) -> None:
    if scene is None:
        return
    if states:
        scene[LIVE_STATE_PROP] = json.dumps(states, separators=(",", ":"))
    elif LIVE_STATE_PROP in scene.keys():
        del scene[LIVE_STATE_PROP]


def store_state(scene: bpy.types.Scene, name: str, data: dict | None) -> None:
    """Write one map's live state into the scene JSON, or drop it when None."""
    states = _read_states(scene)
    if data is None:
        if name in states:
            del states[name]
            _write_states(scene, states)
    else:
        states[name] = data
        _write_states(scene, states)


def has_state(scene: bpy.types.Scene, name: str) -> bool:
    return name in _read_states(scene)


def validate(scene: bpy.types.Scene) -> None:
    """Drop live state entries for maps that are no longer in the scene."""
    if scene is None:
        return
    states = _read_states(scene)
    if not states:
        return
    from . import maps as maps_mod

    present = set(maps_mod.maps_in_scene(scene))
    kept = {name: data for name, data in states.items() if name in present}
    if len(kept) != len(states):
        _write_states(scene, kept)


# ---------------------------------------------------------------------------
# Map / collection helpers
# ---------------------------------------------------------------------------


def _collection(scene: bpy.types.Scene, name: str):
    from . import maps as maps_mod

    return maps_mod.maps_in_scene(scene).get(name) if scene is not None else None


def _layer_collection_for(view_layer, collection):
    from . import maps as maps_mod

    if view_layer is None or collection is None:
        return None
    return maps_mod._layer_collection_for(view_layer, collection)


def _set_layer_exclude(scene, collection, exclude: bool) -> bool:
    if scene is None or collection is None:
        return False
    found = False
    for view_layer in scene.view_layers:
        layer = _layer_collection_for(view_layer, collection)
        if layer is None:
            continue
        layer.exclude = bool(exclude)
        found = True
    return found


def _layer_excluded(scene, collection, default: bool = False) -> bool:
    for view_layer in scene.view_layers if scene is not None else ():
        layer = _layer_collection_for(view_layer, collection)
        if layer is not None:
            return bool(layer.exclude)
    return default


def _live_collection(scene, name: str, suffix: str):
    if scene is None:
        return None
    child = scene.collection.children.get(f"{name}{suffix}")
    if child is not None and child.get(LIVE_MAP_PROP) == name:
        return child
    for candidate in scene.collection.children:
        if candidate.get(LIVE_MAP_PROP) == name and candidate.name.endswith(suffix):
            return candidate
    return None


def _ensure_live_collection(scene, name: str, suffix: str, kind: str, marker: str | None = None):
    coll = _live_collection(scene, name, suffix)
    if coll is not None:
        return coll
    coll = bpy.data.collections.new(f"{name}{suffix}")
    coll[LIVE_MAP_PROP] = name
    coll[LIVE_KIND_PROP] = kind
    if marker:
        coll[marker] = True
    scene.collection.children.link(coll)
    return coll


def _remove_collection_objects(coll, *, remove_local_data: bool = True) -> None:
    """Remove every object in a local collection and any local data it owned."""
    if coll is None:
        return
    for obj in list(coll.objects):
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if remove_local_data and data is not None and data.library is None and data.users == 0:
            for attr in ("lights", "meshes", "armatures", "cameras", "curves", "lattices", "speakers"):
                store = getattr(bpy.data, attr, None)
                if store is None:
                    continue
                try:
                    if data.name in store and store[data.name] == data:
                        store.remove(data)
                        break
                except Exception:
                    pass


def _remove_live_collection(scene, name: str, suffix: str) -> None:
    coll = _live_collection(scene, name, suffix)
    if coll is None:
        return
    _remove_collection_objects(coll)
    try:
        bpy.data.collections.remove(coll)
    except Exception:
        pass


def _animated_collection(collection):
    if collection is None:
        return None
    for child in collection.children_recursive:
        if child is collection:
            continue
        if core_maplive.is_animated_collection(child):
            return child
    return None


def has_animated_props(collection) -> bool:
    animated = _animated_collection(collection)
    if animated is None:
        return False
    return any(obj.type == "ARMATURE" for obj in animated.all_objects)


def has_wetness(collection) -> bool:
    return bool(collection is not None and collection.get(WETNESS_READY_PROP))


def has_lightmap(collection) -> bool:
    """True when a built map carries baked lightmaps (a v5+ library)."""
    return bool(collection is not None and collection.get(LIGHTMAP_READY_PROP))


def lightmap_res(collection) -> int:
    """The baked lightmap resolution of a map (4096 or 8192), or 0."""
    if collection is None:
        return 0
    try:
        return int(collection.get(LIGHTMAP_RES_PROP, 0))
    except (TypeError, ValueError):
        return 0


def is_env_only(collection) -> bool:
    return bool(collection is not None and collection.get(ENV_ONLY_PROP))


def env_library(collection) -> Path | None:
    """The built map library next to an environment-only collection, when present."""
    if collection is None:
        return None
    stored = str(collection.get("cs2rig_env_library") or "")
    if stored:
        path = Path(bpy.path.abspath(stored))
        if path.is_file():
            return path
    # Fall back to the cache path of a map with this name.
    try:
        from . import session as session_mod

        root = session_mod.cache_root() / "maps"
        name = str(collection.get(MAP_NAME_PROP) or "")
        path = root / name / f"{name}.blend"
        if name and path.is_file():
            return path
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Fog metadata & cache
# ---------------------------------------------------------------------------


def _fog_from_collection(collection) -> FogParams | None:
    if collection is None:
        return None
    raw = collection.get(FOG_PROP)
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    return FogParams.from_dict(data) if isinstance(data, dict) else None


def _fog_cache_paths(name: str, collection=None) -> list[Path]:
    paths: list[Path] = []
    if collection is not None and collection.library is not None:
        try:
            lib = Path(bpy.path.abspath(collection.library.filepath))
            paths.append(lib.parent / FOG_CACHE_NAME)
        except Exception:
            pass
    lib = env_library(collection) if is_env_only(collection) else None
    if lib is not None:
        paths.append(lib.parent / FOG_CACHE_NAME)
    try:
        from . import session as session_mod

        cache = session_mod.cache_root() / "maps" / name / FOG_CACHE_NAME
        if cache not in paths:
            paths.append(cache)
    except Exception:
        pass
    return paths


def cached_fog(scene_or_context, name: str, collection=None) -> FogParams | None:
    """The map's fog from collection metadata, then its fog.json sidecar. Never runs the converter."""
    if collection is None and bpy.context is not None and getattr(bpy.context, "scene", None) is not None:
        collection = _collection(bpy.context.scene, name)
    fog = _fog_from_collection(collection)
    if fog is not None:
        return fog
    for path in _fog_cache_paths(name, collection):
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        fog = core_maplive.load_fog_cache(path)
        if fog is not None:
            return fog
    return None


def ensure_fog(context_or_scene, name: str, collection=None) -> FogParams | None:
    """Read the map's real CS2 fog, writing the fog.json sidecar when missing."""
    if collection is None:
        scene = getattr(context_or_scene, "scene", context_or_scene)
        collection = _collection(scene, name) if scene is not None and hasattr(scene, "collection") else None
    fog = cached_fog(context_or_scene, name, collection)
    try:
        from . import session as session_mod

        current = session_mod.get()
    except Exception:
        current = None
    if current is None:
        return fog

    from . import maps as maps_mod

    game_map = maps_mod.find_game_map(current, name)
    package = Path(game_map.package) if game_map is not None else (Path(current.install.maps_dir) / f"{name}.vpk")
    cache_path = Path(current.cache.map_dir(name)) / FOG_CACHE_NAME
    if fog is not None:
        if package.is_file() and not cache_path.is_file():
            try:
                core_maplive.write_fog_cache(cache_path, fog, package, current.cache.game_version)
            except Exception as exc:
                log_mod.logger.warning("could not write fog cache for %s: %s", name, exc)
        return fog
    if not package.is_file():
        return None
    try:
        if game_map is not None and game_map.source == "workshop":
            with tempfile.TemporaryDirectory(prefix="cs2rig_fog_") as tmp_dir:
                resolved_pkg = maps_mod._resolve_map_package(game_map, Path(tmp_dir))
                fog = core_maplive.extract_fog(current.converter, resolved_pkg, name)
        else:
            fog = core_maplive.extract_fog(current.converter, package, name)
    except Exception:
        fog = None
    if fog is None:
        return None
    try:
        core_maplive.write_fog_cache(cache_path, fog, package, current.cache.game_version)
    except Exception as exc:
        log_mod.logger.warning("could not write fog cache for %s: %s", name, exc)
    return fog


def _sample_horizon_color(world) -> tuple[float, float, float]:
    """Average linear RGB of the sky's horizon band, without touching the packed image."""
    if world is not None and getattr(world, "node_tree", None) is not None:
        environment = next(
            (node for node in world.node_tree.nodes if node.type == "TEX_ENVIRONMENT" and node.image is not None),
            None,
        )
        image = environment.image if environment is not None else None
        if image is not None:
            try:
                copy = image.copy()
                try:
                    copy.scale(16, 8)
                    pixels = list(copy.pixels)
                    totals = [0.0, 0.0, 0.0]
                    count = 0
                    for y in (3, 4):
                        for x in range(16):
                            base = (y * 16 + x) * 4
                            if base + 2 >= len(pixels):
                                continue
                            totals[0] += pixels[base]
                            totals[1] += pixels[base + 1]
                            totals[2] += pixels[base + 2]
                            count += 1
                    if count:
                        return tuple(_clamp(total / count, 0.0, 1.0) for total in totals)
                finally:
                    try:
                        bpy.data.images.remove(copy)
                    except Exception:
                        pass
            except Exception:
                pass
    return tuple(FOG_FALLBACK_COLOR)


def resolve_fog_color(fog: FogParams | None, world=None) -> tuple[float, float, float]:
    """Fog colour: the authored gradient colour, or the horizon average for cubemap fog."""
    if fog is not None and fog.color is not None:
        return tuple(fog.color)
    return _sample_horizon_color(world)


# ---------------------------------------------------------------------------
# Base values from the map's own sun, sky and fog
# ---------------------------------------------------------------------------


def _find_base_sky_world(scene, name: str, collection=None):
    """The map's own (non-live) sky world in this file."""
    candidates = []
    for world in bpy.data.worlds:
        if world.get(MAP_NAME_PROP) != name:
            continue
        if world.get(WORLD_KIND_PROP, "sky") != "sky":
            continue
        if world.get(LIVE_MAP_PROP):
            continue
        if world.name.startswith(LIVE_SKY_PREFIX):
            continue
        candidates.append(world)
    if candidates:
        for world in candidates:
            if collection is not None and collection.library is not None and world.library is not None:
                try:
                    if Path(bpy.path.abspath(world.library.filepath)) == Path(
                        bpy.path.abspath(collection.library.filepath)
                    ):
                        return world
                except Exception:
                    pass
        for world in candidates:
            if world.library is None:
                return world
        return candidates[0]
    if collection is None:
        return None
    try:
        from . import maps as maps_mod

        library = env_library(collection) if is_env_only(collection) else None
        if collection.library is not None:
            library = Path(bpy.path.abspath(collection.library.filepath))
        if library is None and maps_mod is not None:
            try:
                from . import session as session_mod

                library = session_mod.cache_root() / "maps" / name / f"{name}.blend"
            except Exception:
                library = None
        return maps_mod._map_world(
            name,
            Path(library) if library is not None else None,
            collection,
            collection.library is not None,
        )
    except Exception:
        return None


def _source_sun(scene, name: str, collection=None):
    """The map's original SUN object (from <map>_lights, not a live copy)."""
    from . import mapcrop as mapcrop_mod
    from . import maps as maps_mod

    if collection is None:
        collection = _collection(scene, name)
    if collection is None:
        return None
    lights_coll = maps_mod.lights_collection(collection)
    if lights_coll is not None:
        for obj in lights_coll.all_objects:
            if obj.type == "LIGHT" and obj.data is not None and obj.data.type == "SUN":
                return obj
    crop_lights = mapcrop_mod.crop_lights_collection(scene, name) if scene is not None else None
    if crop_lights is not None:
        for obj in crop_lights.objects:
            if obj.type == "LIGHT" and obj.data is not None and obj.data.type == "SUN":
                return obj
        for obj in crop_lights.all_objects:
            if obj.type == "LIGHT" and obj.data is not None and obj.data.type == "SUN":
                return obj
    return None


def base_sun_angles(scene, name: str, collection=None) -> tuple[float, float]:
    """(azimuth, elevation) degrees of the map's own sun, with no live edits."""
    sun = _source_sun(scene, name, collection)
    if sun is None:
        return 0.0, 35.0
    try:
        axes = sun.matrix_world.to_3x3().normalized()
        z_axis = tuple(axes @ Vector((0.0, 0.0, 1.0)))
        return core_maplive.sun_angles_from_z_axis(z_axis)
    except Exception:
        return 0.0, 35.0


def default_state_for(scene, name: str, collection=None) -> dict:
    """The neutral live state for this map, from its own sun and cached fog."""
    if collection is None:
        collection = _collection(scene, name)
    _az, elevation = base_sun_angles(scene, name, collection)
    fog = cached_fog(scene, name, collection)
    return core_maplive.default_state(elevation, fog)


def state(scene: bpy.types.Scene, name: str, collection=None) -> dict:
    """The map's live state, merged over its defaults. Never writes or runs the converter."""
    if collection is None:
        collection = _collection(scene, name)
    defaults = default_state_for(scene, name, collection)
    entry = _read_states(scene).get(name) if scene is not None else None
    if not isinstance(entry, dict):
        return defaults
    merged = dict(defaults)
    for key, value in entry.items():
        if key in merged or key.startswith("_") or key in ("fog_base_color", "fog_tint", "sky_tint"):
            merged[key] = value
    return merged


def _ensure_fog_state(st: dict, scene, name: str, collection) -> None:
    """Load the map's real CS2 fog into the state the first time fog is switched on."""
    if st.get("_fog_loaded"):
        return
    fog = ensure_fog(scene, name, collection)
    if fog is not None:
        st["fog_start"] = float(fog.start)
        st["fog_end"] = float(fog.end)
        st["fog_max_opacity"] = float(fog.max_opacity)
        st["fog_falloff"] = float(fog.falloff)
        world = scene.world if scene is not None else None
        if world is None or world.get(MAP_NAME_PROP) != name or world.get(WORLD_KIND_PROP, "sky") != "sky":
            world = _find_base_sky_world(scene, name, collection)
        base_color = resolve_fog_color(fog, world)
    else:
        defaults = core_maplive.FOG_DEFAULT
        st["fog_start"] = float(defaults["start"])
        st["fog_end"] = float(defaults["end"])
        st["fog_max_opacity"] = float(defaults["max_opacity"])
        st["fog_falloff"] = float(defaults["falloff"])
        base_color = tuple(FOG_FALLBACK_COLOR)
    st["fog_base_color"] = [float(channel) for channel in base_color]
    st["fog_tint"] = [float(channel) for channel in st.get("fog_tint", (1.0, 1.0, 1.0))]
    st["fog_color"] = list(core_maplive.apply_tint(tuple(base_color), tuple(st["fog_tint"])))
    st["_fog_loaded"] = True


# ---------------------------------------------------------------------------
# Live sky world
# ---------------------------------------------------------------------------


def is_live_world(world) -> bool:
    return bool(world is not None and world.get(LIVE_MAP_PROP) and not world.get(LIVE_INDIRECT_SHIM_PROP))


def _live_world_for(scene, name: str):
    world = scene.world if scene is not None else None
    if world is not None and world.get(LIVE_MAP_PROP) == name:
        return world
    return None


def _find_node_upstream(socket, wanted: tuple[str, ...], depth: int = 10):
    node = socket.links[0].from_node if socket is not None and socket.is_linked else None
    while node is not None and depth > 0:
        if node.type in wanted:
            return node
        following = None
        for entry in node.inputs:
            if entry.is_linked:
                following = entry.links[0].from_node
                break
        node = following
        depth -= 1
    return None


def _world_nodes(world):
    tree = world.node_tree if world is not None else None
    if tree is None:
        return None, None, None, None
    output = next((node for node in tree.nodes if node.type == "OUTPUT_WORLD"), None)
    background = None
    if output is not None:
        socket = output.inputs.get("Surface")
        if socket is not None and socket.is_linked:
            background = _find_node_upstream(socket, ("BACKGROUND",))
    if background is None:
        background = next((node for node in tree.nodes if node.type == "BACKGROUND"), None)
    environment = next((node for node in tree.nodes if node.type == "TEX_ENVIRONMENT"), None)
    mapping = None
    if environment is not None:
        socket = environment.inputs.get("Vector")
        if socket is not None and socket.is_linked:
            mapping = _find_node_upstream(socket, ("MAPPING",))
    if mapping is None:
        mapping = next((node for node in tree.nodes if node.type == "MAPPING"), None)
    return tree, mapping, environment, background


def _background_inputs(world):
    tree, mapping, environment, background = _world_nodes(world)
    return background


def _capture_world_base(local, base) -> None:
    """Record the copied world's own rotation, strength and tint before editing."""
    tree, mapping, _environment, background = _world_nodes(local)
    rotation = None
    if mapping is not None:
        try:
            rotation = math.degrees(float(mapping.inputs["Rotation"].default_value[2]))
        except Exception:
            rotation = None
    if rotation is None:
        rotation = float(base.get("cs2rig_sky_rotation", -90.0)) if base is not None else -90.0
    strength = None
    if background is not None and tree is not None:
        base_node = tree.nodes.get(LIGHTMAP_SKY_BASE_NODE)
        if base_node is not None:
            try:
                strength = float(base_node.outputs[0].default_value)
            except Exception:
                strength = None
    if strength is None and background is not None and not background.inputs["Strength"].is_linked:
        try:
            strength = float(background.inputs["Strength"].default_value)
        except Exception:
            strength = None
    if strength is None:
        strength = float(base.get("cs2rig_sky_strength", 1.0)) if base is not None else 1.0
    base_tint = (1.0, 1.0, 1.0)
    if background is not None and background.inputs["Color"].is_linked:
        upstream = background.inputs["Color"].links[0].from_node
        if upstream.type == "VECT_MATH" and upstream.operation == "MULTIPLY":
            try:
                base_tint = _as_rgb3(upstream.inputs[1].default_value, (1.0, 1.0, 1.0))
            except Exception:
                pass
    local[LIVE_BASE_ROTATION_PROP] = float(rotation)
    local[LIVE_BASE_STRENGTH_PROP] = float(strength)
    local[LIVE_BASE_TINT_PROP] = [float(channel) for channel in base_tint]


def _sky_needs_indirect_split(world) -> bool:
    """True for a map sky world lacking the EEVEE/Cycles indirect sky split."""
    if world is None or getattr(world, "node_tree", None) is None:
        return False
    tree = world.node_tree
    if (
        tree.nodes.get(SKY_INDIRECT_NODE_NAME) is not None
        and tree.nodes.get("CS2 Sky Indirect Mix") is not None
    ):
        return False
    env = next((n for n in tree.nodes if n.type == "TEX_ENVIRONMENT" and n.image is not None), None)
    bg = next((n for n in tree.nodes if n.type == "BACKGROUND"), None)
    return env is not None and bg is not None and bg.inputs["Color"].is_linked


def _inject_legacy_sky_indirect(scene, name: str, collection, world) -> bool:
    """Inject the indirect sky split and exposure calibration onto a local legacy sky world."""
    if world is None or world.library is not None or not _sky_needs_indirect_split(world):
        return False
    from . import map_build as build_mod
    from . import maps as maps_mod

    tree = world.node_tree
    env = next((n for n in tree.nodes if n.type == "TEX_ENVIRONMENT" and n.image is not None), None)
    bg = next((n for n in tree.nodes if n.type == "BACKGROUND"), None)
    if env is None or bg is None:
        return False

    base_strength = None
    if LIVE_BASE_STRENGTH_PROP in world.keys():
        try:
            base_strength = float(world[LIVE_BASE_STRENGTH_PROP])
        except (TypeError, ValueError):
            base_strength = None
    if base_strength is None and "cs2rig_sky_strength" in world.keys():
        try:
            base_strength = float(world["cs2rig_sky_strength"])
        except (TypeError, ValueError):
            base_strength = None
    if base_strength is None:
        base_node = tree.nodes.get(LIGHTMAP_SKY_BASE_NODE)
        if base_node is not None:
            try:
                base_strength = float(base_node.outputs[0].default_value)
            except Exception:
                base_strength = None
    if base_strength is None:
        try:
            base_strength = float(bg.inputs["Strength"].default_value)
        except Exception:
            base_strength = 1.0

    mean_lum = build_mod._sky_exr_mean_luminance(env.image)
    eff_mean = mean_lum * max(0.01, float(base_strength))
    diffuse_scale = maplights.calibrate_sky_diffuse_scale(eff_mean)
    glossy_scale = max(diffuse_scale, maplights.calibrate_sky_glossy_scale(eff_mean))
    if SKY_EXPOSURE_EV_PROP in world.keys():
        ev = float(world[SKY_EXPOSURE_EV_PROP])
        should_apply_ev = False
    else:
        sun_obj = _source_sun(scene, name, collection)
        sun_energy = float(sun_obj.data.energy) if (sun_obj is not None and sun_obj.data is not None) else 0.0
        ev = maplights.calibrate_sky_exposure_ev(eff_mean, sun_energy)
        world[SKY_EXPOSURE_EV_PROP] = float(ev)
        should_apply_ev = True
    camera_scale = maplights.calibrate_sky_camera_scale(ev)
    try:
        injected = build_mod._inject_sky_indirect_split(world, diffuse_scale, glossy_scale, camera_scale)
    except TypeError:
        injected = build_mod._inject_sky_indirect_split(world, diffuse_scale, glossy_scale)
    if should_apply_ev and scene is not None:
        maps_mod._apply_sky_exposure(scene, world, collection)
    return injected


def _ensure_sky_indirect_split(scene, name: str, collection=None):
    """Ensure an active map sky world has the EEVEE/Cycles indirect sky split without mutating libraries."""
    if scene is None:
        return None
    world = scene.world
    if world is None or world.get(MAP_NAME_PROP) != name or world.get(WORLD_KIND_PROP, "sky") != "sky":
        return world
    if not _sky_needs_indirect_split(world):
        return world
    if world.library is not None:
        local = _ensure_live_world(scene, name, collection, shim=True)
        if local is not None:
            _inject_legacy_sky_indirect(scene, name, collection, local)
        return local
    _inject_legacy_sky_indirect(scene, name, collection, world)
    return world


def _ensure_live_world(scene, name: str, collection=None, *, shim: bool = False):
    """A local copy of the scene's CS2 sky world for this map, with the EXR still linked."""
    if scene is None:
        return None
    existing = _live_world_for(scene, name)
    if existing is not None:
        if not shim and LIVE_INDIRECT_SHIM_PROP in existing.keys():
            del existing[LIVE_INDIRECT_SHIM_PROP]
        if _sky_needs_indirect_split(existing):
            _inject_legacy_sky_indirect(scene, name, collection, existing)
        return existing
    base = scene.world
    if base is not None and base.get(LIVE_MAP_PROP):
        base = None  # another map's live world is not this map's base
    if base is not None and base.get(MAP_NAME_PROP) not in (None, "", name):
        base = None  # another map's world
    if base is not None and base.get(MAP_NAME_PROP) == name and base.get(WORLD_KIND_PROP, "sky") != "sky":
        base = None  # a cubemap probe is not the sky
    if base is None:
        base = _find_base_sky_world(scene, name, collection)
    if base is None:
        from . import maps as maps_mod

        try:
            base = maps_mod._plain_world()
        except Exception:
            base = None
    if base is None:
        base = bpy.data.worlds.get("CS2 Rigs Sky") or bpy.data.worlds.new("CS2 Rigs Sky")
    local = base.copy()
    local.name = f"{LIVE_SKY_PREFIX}{name}"
    local.use_fake_user = False
    local[LIVE_MAP_PROP] = name
    if shim:
        local[LIVE_INDIRECT_SHIM_PROP] = True
    local[LIVE_BASE_WORLD_PROP] = base.name
    if base.library is not None:
        try:
            local[LIVE_BASE_WORLD_LIB_PROP] = bpy.path.abspath(base.library.filepath)
        except Exception:
            pass
    _capture_world_base(local, base)
    scene.world = local
    if local.get(MAP_NAME_PROP) == name and local.get(WORLD_KIND_PROP, "sky") == "sky" and _sky_needs_indirect_split(local):
        _inject_legacy_sky_indirect(scene, name, collection, local)
    return local


def _restore_world(scene, name: str, collection=None) -> bool:
    """Put the map's own (library-linked where possible) sky world back in the scene."""
    if scene is None:
        return False
    changed = False
    live = _live_world_for(scene, name)
    if live is None:
        # Remove an orphaned live copy that is no longer used by this scene.
        orphan = bpy.data.worlds.get(f"{LIVE_SKY_PREFIX}{name}")
        if orphan is not None and orphan.get(LIVE_MAP_PROP) == name and orphan.users == 0:
            try:
                bpy.data.worlds.remove(orphan)
                changed = True
            except Exception:
                pass
        return changed
    base_name = str(live.get(LIVE_BASE_WORLD_PROP) or "")
    lib_path = str(live.get(LIVE_BASE_WORLD_LIB_PROP) or "")
    base = bpy.data.worlds.get(base_name) if base_name else None
    if base is None and base_name and lib_path:
        path = Path(bpy.path.abspath(lib_path))
        if path.is_file():
            try:
                with bpy.data.libraries.load(str(path), link=True) as (source, target):
                    if base_name in source.worlds:
                        target.worlds = [base_name]
                base = target.worlds[0] if target.worlds else None
            except Exception:
                base = None
    if base is None and collection is not None:
        base = _find_base_sky_world(scene, name, collection)
    scene.world = base
    try:
        if live.users == 0:
            bpy.data.worlds.remove(live)
    except Exception:
        pass
    return True


def _apply_sky(world, st: dict) -> None:
    """Set the live world's rotation (sky sync), tint and strength from the state."""
    if world is None or getattr(world, "node_tree", None) is None:
        return
    if LIVE_INDIRECT_SHIM_PROP in world.keys():
        del world[LIVE_INDIRECT_SHIM_PROP]
    tree, mapping, environment, background = _world_nodes(world)
    if tree is None:
        return
    base_rotation = float(world.get(LIVE_BASE_ROTATION_PROP, -90.0))
    base_strength = float(world.get(LIVE_BASE_STRENGTH_PROP, 1.0))
    base_tint = _as_rgb3(world.get(LIVE_BASE_TINT_PROP, (1.0, 1.0, 1.0)), (1.0, 1.0, 1.0))
    sky_tint = _as_rgb3(st.get("sky_tint", (1.0, 1.0, 1.0)), (1.0, 1.0, 1.0))

    if mapping is not None and environment is not None:
        angle = core_maplive.sky_mapping_z(base_rotation, float(st.get("azimuth", 0.0)))
        mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(angle))
    if background is not None:
        target_strength = base_strength * float(st.get("sky_strength", 1.0))
        if not background.inputs["Strength"].is_linked:
            background.inputs["Strength"].default_value = target_strength
        else:
            # A v5 sky world links Strength to its base Value node and lightmap cut.
            # Keep the socket default mirrored too, as the panel/reports read it.
            background.inputs["Strength"].default_value = target_strength
            base_node = tree.nodes.get(LIGHTMAP_SKY_BASE_NODE)
            if base_node is not None:
                try:
                    base_node.outputs[0].default_value = target_strength
                except Exception:
                    pass
        color_input = background.inputs["Color"]
        tint_node = tree.nodes.get(SKY_NODE_TINT)
        if tint_node is None:
            upstream = color_input.links[0].from_socket if color_input.is_linked else None
            if upstream is not None:
                tint_node = tree.nodes.new("ShaderNodeMix")
                tint_node.name = SKY_NODE_TINT
                tint_node.label = "CS2 Live Sky Tint"
                tint_node.data_type = "RGBA"
                tint_node.blend_type = "MULTIPLY"
                tint_node.clamp_factor = True
                tint_node.location = (background.location.x - 220.0, background.location.y - 120.0)
                tree.links.new(_mix_out(tint_node), color_input)
                tree.links.new(upstream, _mix_socket(tint_node.inputs, "A_Color"))
                _mix_socket(tint_node.inputs, "Factor_Float").default_value = 1.0
        if tint_node is not None:
            combined = (
                _clamp(sky_tint[0], 0.0, 1.0),
                _clamp(sky_tint[1], 0.0, 1.0),
                _clamp(sky_tint[2], 0.0, 1.0),
                1.0,
            )
            _mix_socket(tint_node.inputs, "B_Color").default_value = combined
            color_input_links = color_input.links
            if not color_input_links or color_input_links[0].from_node != tint_node:
                tree.links.new(_mix_out(tint_node), color_input)


def _mix_socket(sockets, identifier: str):
    for socket in sockets:
        if socket.identifier == identifier:
            return socket
    raise KeyError(identifier)


def _mix_out(node):
    return _mix_socket(node.outputs, "Result_Color")


# ---------------------------------------------------------------------------
# Live lights
# ---------------------------------------------------------------------------


def _lights_source(scene, name: str, collection=None):
    """The active source lamps: crop lights while cropped, else the map's own lamps."""
    from . import mapcrop as mapcrop_mod
    from . import maps as maps_mod

    if collection is None:
        collection = _collection(scene, name)
    crop_lights = mapcrop_mod.crop_lights_collection(scene, name) if scene is not None else None
    if crop_lights is not None and len(crop_lights.all_objects) > 0:
        objs = [obj for obj in crop_lights.all_objects if obj.type == "LIGHT" and obj.data is not None]
        return "crop", crop_lights, [o for o in objs if o.data.type == "SUN"], [o for o in objs if o.data.type != "SUN"]
    lights_coll = maps_mod.lights_collection(collection) if collection is not None else None
    if lights_coll is not None:
        objs = [obj for obj in lights_coll.all_objects if obj.type == "LIGHT" and obj.data is not None]
        return "lights", lights_coll, [o for o in objs if o.data.type == "SUN"], [o for o in objs if o.data.type != "SUN"]
    return "", None, [], []


def _live_lights_collection(scene, name: str):
    return _live_collection(scene, name, LIVE_LIGHTS_SUFFIX)


def live_lights_collection(scene, name: str):
    return _live_lights_collection(scene, name)


def _scenes_using(collection) -> list[bpy.types.Scene]:
    scenes = []
    for scene in getattr(collection, "users_scene", ()) or ():
        if scene not in scenes:
            scenes.append(scene)
    try:
        active = bpy.context.scene if bpy.context is not None else None
    except Exception:
        active = None
    if active is not None and active not in scenes:
        scenes.append(active)
    return scenes


def live_lights_for_collection(collection):
    """The Live Lights collection currently driving a map collection, if any."""
    if collection is None:
        return None
    name = str(collection.get(MAP_NAME_PROP) or "")
    if not name:
        return None
    for scene in _scenes_using(collection):
        live = _live_lights_collection(scene, name)
        if live is not None:
            return live
    return None


def has_live_lights(collection) -> bool:
    return live_lights_for_collection(collection) is not None


def set_live_lights_visible(collection, on: bool) -> bool:
    if collection is None:
        return False
    name = str(collection.get(MAP_NAME_PROP) or "")
    found = False
    for scene in _scenes_using(collection):
        live = _live_lights_collection(scene, name)
        if live is None:
            continue
        live.hide_viewport = not on
        live.hide_render = not on
        found = True
    return found


def _lights_dirty(scene, name: str, collection, st: dict, lightmap_active: bool = False) -> bool:
    _az, base_el = base_sun_angles(scene, name, collection)
    return (
        bool(lightmap_active)
        or abs(float(st.get("azimuth", 0.0))) > 1e-4
        or abs(float(st.get("elevation", base_el)) - base_el) > 1e-3
        or abs(float(st.get("sun_strength", 1.0)) - 1.0) > 1e-4
        or abs(float(st.get("kelvin", 6500.0)) - 6500.0) > 1e-2
        or abs(float(st.get("interior", 1.0)) - 1.0) > 1e-4
        or st.get("sun_angle_deg") is not None
        or core_maplive.has_lamp_overrides(
            st.get("muted_lamps") or (),
            str(st.get("solo_lamp") or ""),
            st.get("lamp_scales") or {},
        )
    )


def _light_source_signature(kind: str, suns: list, lamps: list, lightmap_active: bool = False) -> str:
    names = [obj.name for obj in suns] + [obj.name for obj in lamps]
    if lightmap_active:
        return json.dumps([kind, names, True], separators=(",", ":"))
    return json.dumps([kind, names], separators=(",", ":"))


def _capture_source_state(scene, collection, kind: str, source_coll, live=None) -> None:
    """Record how the source lamps were shown before Live Lights hid them."""
    if kind == "crop":
        visible = not (source_coll.hide_viewport or source_coll.hide_render)
        live[LIVE_PREV_CROP_PROP] = bool(visible)
        return
    excluded = _layer_excluded(scene, source_coll, default=bool(source_coll.hide_viewport))
    live[LIVE_PREV_EXCLUDE_PROP] = bool(excluded)
    live[LIVE_PREV_HIDDEN_PROP] = bool(source_coll.hide_viewport or source_coll.hide_render)


def _hide_source_lights(scene, name: str, collection, kind: str, source_coll) -> None:
    if kind == "crop":
        from . import mapcrop as mapcrop_mod

        mapcrop_mod.set_lights_visible(name, False, collection)
    elif source_coll is not None:
        _set_layer_exclude(scene, source_coll, True)


def _restore_source_lights(scene, name: str, collection, live) -> None:
    from . import mapcrop as mapcrop_mod
    from . import maps as maps_mod

    kind = str(live.get(LIVE_HID_SOURCE_PROP) or "")
    if kind == "crop":
        crop_lights = mapcrop_mod.crop_lights_collection(scene, name)
        if crop_lights is not None:
            mapcrop_mod.set_lights_visible(name, bool(live.get(LIVE_PREV_CROP_PROP, True)), collection)
    # Restore the map's own lights layer if an earlier live build hid it, even after a crop switch.
    if LIVE_PREV_EXCLUDE_PROP in live.keys():
        lights_coll = maps_mod.lights_collection(collection) if collection is not None else None
        if lights_coll is not None:
            excluded = bool(live.get(LIVE_PREV_EXCLUDE_PROP, False))
            _set_layer_exclude(scene, lights_coll, excluded)
            if lights_coll.library is None:
                hidden = bool(live.get(LIVE_PREV_HIDDEN_PROP, False))
                lights_coll.hide_viewport = hidden
                lights_coll.hide_render = hidden


def _build_live_lights(scene, name: str, collection, st: dict, lightmap_active: bool = False) -> None:
    from . import maps as maps_mod

    kind, source_coll, suns, lamps = _lights_source(scene, name, collection)
    if not suns and not lamps:
        _remove_live_lights(scene, name, collection)
        return
    live = _live_lights_collection(scene, name)
    is_new = live is None
    was_lightmap = bool(live.get(LIVE_LIGHTMAP_PROP, False)) if live is not None else False
    was_visible = maps_mod.map_lights_visible(collection) if collection is not None else True
    crop_visible = None
    if kind == "crop" and source_coll is not None:
        crop_visible = not (source_coll.hide_viewport or source_coll.hide_render)
    if is_new:
        live = _ensure_live_collection(scene, name, LIVE_LIGHTS_SUFFIX, "lights")
        shown = was_visible
        live.hide_viewport = not shown
        live.hide_render = not shown
    kind_changed = str(live.get(LIVE_HID_SOURCE_PROP) or "") != kind
    signature = _light_source_signature(kind, suns, lamps, lightmap_active)
    cached = str(live.get(LIVE_SOURCES_PROP) or "")
    if cached != signature or not live.objects:
        _remove_collection_objects(live)
        if kind_changed:
            shown = not live.hide_viewport
            if kind == "crop":
                live[LIVE_PREV_CROP_PROP] = bool(shown)
            else:
                live[LIVE_PREV_EXCLUDE_PROP] = not bool(shown)
                live[LIVE_PREV_HIDDEN_PROP] = not bool(shown)
        if lightmap_active and (is_new or kind_changed or not was_lightmap):
            # Hybrid keeps the live Sun visible and records how the source lamps
            # were really shown before, so turning lightmaps off restores them.
            live.hide_viewport = False
            live.hide_render = False
            if kind == "crop":
                if crop_visible is not None:
                    live[LIVE_PREV_CROP_PROP] = bool(crop_visible)
            else:
                live[LIVE_PREV_EXCLUDE_PROP] = not bool(was_visible)
                if source_coll is not None:
                    live[LIVE_PREV_HIDDEN_PROP] = bool(source_coll.hide_viewport or source_coll.hide_render)
        live[LIVE_HID_SOURCE_PROP] = kind
        live[LIVE_SOURCES_PROP] = signature
        for index, src in enumerate(suns):
            copy_data = src.data.copy()
            copy_data.name = f"{name} Live Sun" if len(suns) == 1 else f"{name} Live Sun {index}"
            obj = bpy.data.objects.new(copy_data.name, copy_data)
            obj.matrix_world = src.matrix_world.copy()
            obj[LIVE_MAP_PROP] = name
            obj[LIVE_KIND_PROP] = "sun"
            try:
                axes = src.matrix_world.to_3x3().normalized()
                base_az, base_el = core_maplive.sun_angles_from_z_axis(
                    tuple(axes @ Vector((0.0, 0.0, 1.0)))
                )
            except Exception:
                base_az, base_el = 0.0, 35.0
            obj[LIVE_BASE_AZIMUTH_PROP] = float(base_az)
            obj[LIVE_BASE_ELEVATION_PROP] = float(base_el)
            obj[LIVE_BASE_ENERGY_PROP] = float(src.data.energy)
            obj[LIVE_BASE_COLOR_PROP] = [float(c) for c in src.data.color[:3]]
            obj[LIVE_BASE_ANGLE_PROP] = float(src.data.angle)
            live.objects.link(obj)
        if not lightmap_active:
            for src in lamps:
                copy_data = src.data.copy()
                copy_data.name = f"{src.data.name} Live"
                obj = bpy.data.objects.new(f"{src.name} Live", copy_data)
                obj.matrix_world = src.matrix_world.copy()
                obj[LIVE_MAP_PROP] = name
                obj[LIVE_KIND_PROP] = "lamp"
                obj[LIVE_LAMP_SOURCE_PROP] = core_maplive.canonical_lamp_name(src.name)
                obj[LIVE_BASE_ENERGY_PROP] = float(src.data.energy)
                obj[LIVE_BASE_COLOR_PROP] = [float(c) for c in src.data.color[:3]]
                live.objects.link(obj)
                _copy_light_markers(src, obj)
    _hide_source_lights(scene, name, collection, kind, source_coll)
    live[LIVE_HID_SOURCE_PROP] = kind
    live[LIVE_LIGHTMAP_PROP] = bool(lightmap_active)
    _apply_live_lights(scene, name, live, st)


def _copy_light_markers(src, dst) -> None:
    for key in (LIGHT_CLASS_PROP, LIGHT_TARGET_PROP):
        try:
            if key in src.keys():
                dst[key] = src[key]
        except Exception:
            pass


def _apply_live_lights(scene, name: str, live, st: dict) -> None:
    azimuth = float(st.get("azimuth", 0.0))
    elevation = float(st.get("elevation", 35.0))
    sun_strength = float(st.get("sun_strength", 1.0))
    kelvin = float(st.get("kelvin", 6500.0))
    tint = core_maplive.kelvin_tint(kelvin)
    interior = float(st.get("interior", 1.0))
    sun_angle = st.get("sun_angle_deg")
    muted_lamps = st.get("muted_lamps") or ()
    solo_name = str(st.get("solo_lamp") or "")
    lamp_scales = st.get("lamp_scales") or {}
    for obj in live.objects:
        if obj.type != "LIGHT" or obj.data is None:
            continue
        kind = obj.get(LIVE_KIND_PROP)
        if kind == "sun":
            base_az = float(obj.get(LIVE_BASE_AZIMUTH_PROP, 0.0))
            base_energy = float(obj.get(LIVE_BASE_ENERGY_PROP, 0.0))
            base_color = _as_rgb3(obj.get(LIVE_BASE_COLOR_PROP, (1.0, 1.0, 1.0)), (1.0, 1.0, 1.0))
            base_angle = float(obj.get(LIVE_BASE_ANGLE_PROP, math.radians(0.53)))
            axes = core_maplive.sun_axes(base_az + azimuth, elevation)
            x, y, z = axes
            rotation = Matrix(
                (
                    (x[0], y[0], z[0]),
                    (x[1], y[1], z[1]),
                    (x[2], y[2], z[2]),
                )
            )
            obj.rotation_mode = "QUATERNION"
            obj.rotation_quaternion = rotation.to_quaternion()
            obj.data.energy = max(0.0, base_energy * sun_strength)
            obj.data.color = core_maplive.apply_tint(base_color, tint)
            if sun_angle is not None:
                obj.data.angle = math.radians(max(0.0, float(sun_angle)))
            else:
                obj.data.angle = base_angle
        elif kind == "lamp":
            base_energy = float(obj.get(LIVE_BASE_ENERGY_PROP, 0.0))
            canon = str(obj.get(LIVE_LAMP_SOURCE_PROP) or core_maplive.canonical_lamp_name(obj.name))
            energy = core_maplive.effective_lamp_energy(
                base_energy,
                interior,
                canon,
                muted_lamps=muted_lamps,
                solo_lamp=solo_name,
                lamp_scales=lamp_scales,
            )
            obj.data.energy = energy
            obj.hide_viewport = False
            obj.hide_render = energy <= 1e-6


def _remove_live_lights(scene, name: str, collection=None, *, restore: bool = True) -> bool:
    live = _live_lights_collection(scene, name)
    if live is None:
        return False
    if restore and collection is not None:
        _restore_source_lights(scene, name, collection, live)
    _remove_collection_objects(live)
    try:
        bpy.data.collections.remove(live)
    except Exception:
        pass
    return True


def sync_crop_sources(scene, name: str, collection=None) -> None:
    """Keep Live Lights bound to the active lamps after a crop or Live View change."""
    if scene is None:
        return
    if collection is None:
        collection = _collection(scene, name)
    if collection is None:
        return
    live = _live_lights_collection(scene, name)
    if live is None:
        return
    st = state(scene, name, collection)
    active = _apply_lightmap(scene, name, collection, st)
    if not _lights_dirty(scene, name, collection, st, active):
        return
    try:
        _build_live_lights(scene, name, collection, st, active)
    except Exception as exc:
        log_mod.logger.warning("could not rebind live lights of %s: %s", name, exc)


def _apply_lights(scene, name: str, collection, st: dict, lightmap_active: bool = False) -> None:
    if not _lights_dirty(scene, name, collection, st, lightmap_active):
        _remove_live_lights(scene, name, collection)
        return
    _build_live_lights(scene, name, collection, st, lightmap_active)


# ---------------------------------------------------------------------------
# Per-lamp mute, solo & dim controls
# ---------------------------------------------------------------------------


def _is_map_lamp_object(obj) -> bool:
    return (
        obj is not None
        and getattr(obj, "type", None) == "LIGHT"
        and getattr(obj, "data", None) is not None
        and getattr(obj.data, "type", None) != "SUN"
        and obj.get(LIVE_KIND_PROP) != "sun"
    )


def _collection_contains_object(collection, obj) -> bool:
    if collection is None or obj is None:
        return False
    obj_colls = set(getattr(obj, "users_collection", ()) or ())
    if collection in obj_colls:
        return True
    for child in collection.children_recursive:
        if child in obj_colls:
            return True
    return False


def selected_map_lamp(context, scene=None) -> tuple[str, str, bpy.types.Object] | None:
    """Resolve the active (or first selected) CS2 map lamp to (map_name, canonical_name, obj)."""
    if scene is None:
        scene = getattr(context, "scene", None) if context is not None else None
    if scene is None:
        return None
    obj = getattr(context, "active_object", None) if context is not None else None
    if obj is None and context is not None:
        for candidate in getattr(context, "selected_objects", ()) or ():
            if _is_map_lamp_object(candidate):
                obj = candidate
                break
    if not _is_map_lamp_object(obj):
        return None

    from . import mapcrop as mapcrop_mod
    from . import maps as maps_mod

    scene_maps = maps_mod.maps_in_scene(scene)
    if not scene_maps:
        return None

    live_map = str(obj.get(LIVE_MAP_PROP) or "")
    if live_map and obj.get(LIVE_KIND_PROP) == "lamp" and live_map in scene_maps:
        canon = str(obj.get(LIVE_LAMP_SOURCE_PROP) or core_maplive.canonical_lamp_name(obj.name))
        if canon:
            return (live_map, canon, obj)

    for map_name, collection in scene_maps.items():
        lights_coll = maps_mod.lights_collection(collection)
        if _collection_contains_object(lights_coll, obj):
            canon = core_maplive.canonical_lamp_name(obj.name)
            if canon:
                return (map_name, canon, obj)
        crop_lights = mapcrop_mod.crop_lights_collection(scene, map_name)
        if _collection_contains_object(crop_lights, obj):
            canon = core_maplive.canonical_lamp_name(obj.name)
            if canon:
                return (map_name, canon, obj)
    return None


def _sync_lamp_selection(context, scene, name: str, canon: str) -> None:
    """Keep the viewport selection pointed at the active local/source lamp after toggling."""
    if context is None or scene is None or not canon:
        return
    view_layer = getattr(context, "view_layer", None)
    if view_layer is None:
        return
    target = None
    live = _live_lights_collection(scene, name)
    if live is not None:
        for obj in live.objects:
            if not _is_map_lamp_object(obj):
                continue
            obj_canon = str(obj.get(LIVE_LAMP_SOURCE_PROP) or core_maplive.canonical_lamp_name(obj.name))
            if obj_canon == canon:
                target = obj
                break
    else:
        _kind, _coll, _suns, lamps = _lights_source(scene, name)
        for obj in lamps:
            if core_maplive.canonical_lamp_name(obj.name) == canon:
                target = obj
                break
    if target is None:
        return
    try:
        if target.name in view_layer.objects:
            view_layer.objects.active = target
            target.select_set(True)
    except Exception:
        pass


def map_lamp_names(scene, name: str) -> list[str]:
    """Sorted canonical non-sun lamp names for a map in the scene."""
    if scene is None or not name:
        return []
    _kind, _coll, _suns, lamps = _lights_source(scene, name)
    return sorted(
        {
            core_maplive.canonical_lamp_name(obj.name)
            for obj in lamps
            if core_maplive.canonical_lamp_name(obj.name)
        }
    )


def is_lamp_muted(scene, name: str, lamp_name: str) -> bool:
    """True when `lamp_name` is currently muted on map `name`."""
    canon = core_maplive.canonical_lamp_name(lamp_name)
    if not canon or scene is None:
        return False
    entry = _read_states(scene).get(name)
    if not isinstance(entry, dict):
        return False
    muted = entry.get("muted_lamps") or ()
    return any(core_maplive.canonical_lamp_name(m) == canon for m in muted)


def solo_lamp(scene, name: str) -> str:
    """Canonical name of the currently soloed lamp on map `name`, or empty string."""
    if scene is None:
        return ""
    entry = _read_states(scene).get(name)
    if not isinstance(entry, dict):
        return ""
    return core_maplive.canonical_lamp_name(str(entry.get("solo_lamp") or ""))


def lamp_scale(scene, name: str, lamp_name: str) -> float:
    """Current per-lamp dim/boost multiplier (0.0..4.0, default 1.0)."""
    canon = core_maplive.canonical_lamp_name(lamp_name)
    if not canon or scene is None:
        return 1.0
    entry = _read_states(scene).get(name)
    if not isinstance(entry, dict):
        return 1.0
    scales = entry.get("lamp_scales") or {}
    if not isinstance(scales, dict):
        return 1.0
    for key, value in scales.items():
        if core_maplive.canonical_lamp_name(key) == canon:
            try:
                return _clamp(float(value), 0.0, 4.0)
            except (TypeError, ValueError):
                return 1.0
    return 1.0


def lamp_summary(scene, name: str) -> tuple[int, int, str]:
    """Fast zero-I/O summary `(total_lamps, muted_count, solo_lamp_name)` for UI draw."""
    if scene is None or not name:
        return (0, 0, "")
    names = map_lamp_names(scene, name)
    entry = _read_states(scene).get(name)
    if not isinstance(entry, dict):
        return (len(names), 0, "")
    muted_set = {
        core_maplive.canonical_lamp_name(m)
        for m in (entry.get("muted_lamps") or ())
        if core_maplive.canonical_lamp_name(m)
    }
    name_set = set(names)
    muted_count = len(muted_set & name_set) if name_set else len(muted_set)
    solo = core_maplive.canonical_lamp_name(str(entry.get("solo_lamp") or ""))
    return (len(names), muted_count, solo)


def toggle_lamp_mute(scene, name: str, lamp_name: str, *, context=None) -> bool:
    """Toggle mute on one map lamp, auto-materializing Live Lights if needed."""
    canon = core_maplive.canonical_lamp_name(lamp_name)
    if not canon or scene is None:
        return False
    collection = _collection(scene, name)
    if collection is None:
        raise RuntimeError(f"{name} is not in this scene.")
    st = state(scene, name, collection)
    muted_set = {
        core_maplive.canonical_lamp_name(m)
        for m in (st.get("muted_lamps") or ())
        if core_maplive.canonical_lamp_name(m)
    }
    if core_maplive.canonical_lamp_name(str(st.get("solo_lamp") or "")) == canon:
        st["solo_lamp"] = ""
    if canon in muted_set:
        muted_set.remove(canon)
        now_muted = False
    else:
        muted_set.add(canon)
        now_muted = True
    st["muted_lamps"] = sorted(muted_set)
    store_state(scene, name, st)
    _apply_state(scene, name, collection, st)
    _sync_lamp_selection(context, scene, name, canon)
    return now_muted


def set_lamp_solo(scene, name: str, lamp_name: str, *, context=None) -> str:
    """Toggle solo on one map lamp; returns the new canonical solo lamp name or ''."""
    canon = core_maplive.canonical_lamp_name(lamp_name)
    if scene is None:
        return ""
    collection = _collection(scene, name)
    if collection is None:
        raise RuntimeError(f"{name} is not in this scene.")
    st = state(scene, name, collection)
    current_solo = core_maplive.canonical_lamp_name(str(st.get("solo_lamp") or ""))
    new_solo = "" if (not canon or current_solo == canon) else canon
    st["solo_lamp"] = new_solo
    store_state(scene, name, st)
    _apply_state(scene, name, collection, st)
    if canon:
        _sync_lamp_selection(context, scene, name, canon)
    return new_solo


def set_lamp_scale(scene, name: str, lamp_name: str, scale: float, *, context=None) -> float:
    """Set per-lamp multiplier (0.0..4.0); removes key when within 1e-4 of 1.0."""
    canon = core_maplive.canonical_lamp_name(lamp_name)
    clamped = _clamp(float(scale), 0.0, 4.0)
    if not canon or scene is None:
        return clamped
    collection = _collection(scene, name)
    if collection is None:
        raise RuntimeError(f"{name} is not in this scene.")
    st = state(scene, name, collection)
    raw_scales = st.get("lamp_scales") or {}
    scales: dict[str, float] = {}
    if isinstance(raw_scales, dict):
        for k, v in raw_scales.items():
            ck = core_maplive.canonical_lamp_name(k)
            if not ck:
                continue
            try:
                cv = _clamp(float(v), 0.0, 4.0)
            except (TypeError, ValueError):
                continue
            if abs(cv - 1.0) > 1e-4:
                scales[ck] = cv
    if abs(clamped - 1.0) <= 1e-4:
        scales.pop(canon, None)
        clamped = 1.0
    else:
        scales[canon] = clamped
    st["lamp_scales"] = scales
    store_state(scene, name, st)
    _apply_state(scene, name, collection, st)
    _sync_lamp_selection(context, scene, name, canon)
    return clamped


def lamp_override_count(scene, name: str) -> int:
    """Fast zero-I/O count of per-lamp scale overrides (`scale != 1.0`) for UI draw."""
    if scene is None or not name:
        return 0
    entry = _read_states(scene).get(name)
    if not isinstance(entry, dict):
        return 0
    raw_scales = entry.get("lamp_scales") or {}
    if not isinstance(raw_scales, dict):
        return 0
    count = 0
    for key, val in raw_scales.items():
        if not core_maplive.canonical_lamp_name(key):
            continue
        try:
            if abs(float(val) - 1.0) > 1e-4:
                count += 1
        except (TypeError, ValueError):
            continue
    return count


def unmute_all_lamps(scene, name: str, *, context=None) -> int:
    """Clear all lamp mutes, solo, and per-lamp scales; return count of cleared overrides."""
    if scene is None:
        return 0
    collection = _collection(scene, name)
    if collection is None:
        return 0
    prev_canon = ""
    if context is not None:
        sel = selected_map_lamp(context, scene)
        if sel is not None and sel[0] == name:
            prev_canon = sel[1]
    st = state(scene, name, collection)
    muted = {
        core_maplive.canonical_lamp_name(m)
        for m in (st.get("muted_lamps") or ())
        if core_maplive.canonical_lamp_name(m)
    }
    solo = core_maplive.canonical_lamp_name(str(st.get("solo_lamp") or ""))
    raw_scales = st.get("lamp_scales") or {}
    scales = (
        {
            core_maplive.canonical_lamp_name(k): float(v)
            for k, v in raw_scales.items()
            if core_maplive.canonical_lamp_name(k) and abs(float(v) - 1.0) > 1e-4
        }
        if isinstance(raw_scales, dict)
        else {}
    )
    cleared = len(muted) + (1 if solo else 0) + len(scales)
    if cleared > 0:
        st["muted_lamps"] = []
        st["solo_lamp"] = ""
        st["lamp_scales"] = {}
        store_state(scene, name, st)
        _apply_state(scene, name, collection, st)
        if prev_canon:
            _sync_lamp_selection(context, scene, name, prev_canon)
    return cleared


# ---------------------------------------------------------------------------
# Animated props: pause and NLA speed
# ---------------------------------------------------------------------------


def _build_live_props(scene, name: str, animated, live, speed: float) -> None:
    armatures = [obj for obj in animated.all_objects if obj.type == "ARMATURE"]
    signature = json.dumps([obj.name for obj in armatures], separators=(",", ":"))
    if live.get(LIVE_SOURCES_PROP) != signature:
        _remove_collection_objects(live)
        for src in armatures:
            arm = src.copy()
            arm.name = f"{src.name} Live"
            arm[LIVE_MAP_PROP] = name
            arm[LIVE_KIND_PROP] = "prop"
            arm[LIVE_SOURCE_ARM_PROP] = src.name
            live.objects.link(arm)
            mapping = {src: arm}
            for child in src.children_recursive:
                try:
                    copy = child.copy()
                    copy.name = f"{child.name} Live"
                    parent = mapping.get(child.parent, arm)
                    copy.parent = parent
                    copy.matrix_parent_inverse = child.matrix_parent_inverse.copy()
                    copy.matrix_basis = child.matrix_basis.copy()
                    for modifier in copy.modifiers:
                        if modifier.type == "ARMATURE" and modifier.object in (src, arm):
                            modifier.object = arm
                    copy[LIVE_MAP_PROP] = name
                    copy[LIVE_SOURCE_ARM_PROP] = src.name
                    live.objects.link(copy)
                    mapping[child] = copy
                except Exception:
                    continue
        live[LIVE_SOURCES_PROP] = signature
    _apply_props_speed(live, speed)


def _apply_props_speed(live, speed: float) -> None:
    speed = max(0.01, float(speed))
    scale = 1.0 / speed
    for arm in live.objects:
        if arm.type != "ARMATURE":
            continue
        src_name = str(arm.get(LIVE_SOURCE_ARM_PROP) or "")
        src = bpy.data.objects.get(src_name) if src_name else None
        src_ad = src.animation_data if src is not None else None
        action = src_ad.action if src_ad is not None else None
        if action is None:
            continue
        src_slot = src_ad.action_slot
        if src_slot is None:
            src_slot = next((slot for slot in action.slots if slot.target_id_type == "OBJECT"), None)
        ad = arm.animation_data_create()
        for track in list(ad.nla_tracks):
            ad.nla_tracks.remove(track)
        ad.action = None
        if hasattr(ad, "action_slot"):
            try:
                ad.action_slot = None
            except Exception:
                pass
        action_range = action.frame_range
        start = float(action_range[0])
        end = float(action_range[1])
        track = ad.nla_tracks.new()
        track.name = "CS2 Live Speed"
        strip = track.strips.new(action.name, int(math.floor(start)), action)
        if src_slot is not None and hasattr(strip, "action_slot"):
            try:
                strip.action_slot = src_slot
            except Exception:
                pass
        strip.action_frame_start = start
        strip.action_frame_end = end
        strip.frame_start = start
        strip.scale = scale
        strip.repeat = 1000.0
        strip.extrapolation = "HOLD_FORWARD"


def _remove_live_props(scene, name: str) -> bool:
    live = _live_collection(scene, name, LIVE_PROPS_SUFFIX)
    if live is None:
        return False
    _remove_collection_objects(live)
    try:
        bpy.data.collections.remove(live)
    except Exception:
        pass
    return True


def _apply_props(scene, name: str, collection, st: dict) -> bool:
    animated = _animated_collection(collection)
    if animated is None:
        _remove_live_props(scene, name)
        return False
    on = bool(st.get("props_on", True))
    speed = max(0.01, float(st.get("props_speed", 1.0)))
    live = _live_collection(scene, name, LIVE_PROPS_SUFFIX)
    if not on:
        if live is not None:
            _remove_live_props(scene, name)
        _set_layer_exclude(scene, animated, True)
        return True
    if abs(speed - 1.0) < 1e-4:
        if live is not None:
            _remove_live_props(scene, name)
        _set_layer_exclude(scene, animated, False)
        return True
    _set_layer_exclude(scene, animated, True)
    live = _ensure_live_collection(scene, name, LIVE_PROPS_SUFFIX, "props")
    _build_live_props(scene, name, animated, live, speed)
    return True


def set_props(scene, name: str, collection, on: bool, speed: float) -> bool:
    """Pause/show animated props or set their playback speed. False when the map has none."""
    if scene is None or collection is None or not has_animated_props(collection):
        return False
    st = state(scene, name, collection)
    st["props_on"] = bool(on)
    st["props_speed"] = max(0.01, float(speed))
    store_state(scene, name, st)
    _apply_props(scene, name, collection, st)
    return True


# ---------------------------------------------------------------------------
# Wetness
# ---------------------------------------------------------------------------


def wetness(scene) -> float:
    if scene is None or len(scene.view_layers) == 0:
        return 0.0
    try:
        return float(scene.view_layers[0].get(WETNESS_ATTR, 0.0))
    except (TypeError, ValueError):
        return 0.0


def set_wetness(scene, value: float) -> None:
    if scene is None:
        return
    wet = _clamp(float(value), 0.0, 1.0)
    for view_layer in scene.view_layers:
        view_layer[WETNESS_ATTR] = wet


# ---------------------------------------------------------------------------
# Baked lightmaps
# ---------------------------------------------------------------------------


def lightmap(scene) -> float:
    """The active `cs2_lightmap` attribute value (0 off, > 0 hybrid strength)."""
    if scene is None:
        return 0.0
    try:
        if len(scene.view_layers):
            return float(scene.view_layers[0].get(LIGHTMAP_ATTR, 0.0))
        return float(scene.get(LIGHTMAP_ATTR, 0.0))
    except (TypeError, ValueError):
        return 0.0


def _lightmap_sky_fill(scene, active: bool) -> float:
    """Sky lighting kept in Hybrid: half in EEVEE (no screen-space GI), a quarter in Cycles.

    The Cycles fill keeps unlightmapped props, agents and rough reflections grounded;
    the sky cut itself is diffuse-only, so glossy reflections always see the real sky.
    """
    if not active or scene is None:
        return 0.0
    try:
        engine = str(scene.render.engine)
    except Exception:
        return 0.0
    return 0.5 if engine.startswith("BLENDER_EEVEE") else 0.25


def _lightmap_gain(scene, active: bool) -> float:
    """Emission gain of the lightmap in Hybrid: 1.0 in Cycles, higher in EEVEE (no GI bounce)."""
    if not active or scene is None:
        return 1.0
    try:
        engine = str(scene.render.engine)
    except Exception:
        return 1.0
    return LIGHTMAP_EEVEE_GAIN if engine.startswith("BLENDER_EEVEE") else 1.0


def _is_cycles_engine(scene) -> bool:
    if scene is None:
        return False
    try:
        return str(scene.render.engine) == "CYCLES"
    except Exception:
        return False


def set_lightmap(scene, value: float, sky_fill: float = 0.0, gain: float = 1.0) -> None:
    """Drive `CS2_Live_Lightmap` and the sky cut through the local view layer attributes."""
    if scene is None:
        return
    strength = max(0.0, float(value))
    fill = _clamp(float(sky_fill), 0.0, 1.0)
    gain_value = max(0.001, float(gain))
    cycles_flag = 1.0 if _is_cycles_engine(scene) else 0.0
    for view_layer in scene.view_layers:
        view_layer[LIGHTMAP_ATTR] = strength
        view_layer[LIGHTMAP_SKY_FILL_ATTR] = fill
        view_layer[LIGHTMAP_GAIN_ATTR] = gain_value
        view_layer[SKY_CYCLES_ATTR] = cycles_flag
    try:
        scene[LIGHTMAP_ATTR] = strength
    except Exception:
        pass


def _lightmap_active(collection, st: dict) -> tuple[bool, float]:
    if not has_lightmap(collection):
        return False, 0.0
    value = core_maplive.lightmap_value(st)
    return value > 1e-6, value


def _apply_lightmap(scene, name: str, collection, st: dict) -> bool:
    active, value = _lightmap_active(collection, st)
    if not active:
        set_lightmap(scene, 0.0, 0.0, 1.0)
        return False
    set_lightmap(scene, value, _lightmap_sky_fill(scene, True), _lightmap_gain(scene, True))
    return True


def sync_lightmaps(scene) -> None:
    """Re-apply saved `cs2_lightmap` state to the scene after reopening a file."""
    if scene is None:
        return
    from . import maps as maps_mod

    for name, collection in maps_mod.maps_in_scene(scene).items():
        if not has_state(scene, name):
            continue
        st = state(scene, name, collection)
        active, value = _lightmap_active(collection, st)
        set_lightmap(
            scene,
            value if active else 0.0,
            _lightmap_sky_fill(scene, active),
            _lightmap_gain(scene, active),
        )


# ---------------------------------------------------------------------------
# Distance fog compositor
# ---------------------------------------------------------------------------


def _fog_threshold(scene) -> float:
    clip_end = 1000.0
    try:
        camera = scene.camera
        if camera is not None and camera.data is not None:
            clip_end = float(camera.data.clip_end)
    except Exception:
        clip_end = 1000.0
    return min(max(clip_end, 1000.0) * 10.0, 1.0e8)


def _tag_fog_node(node, map_name: str) -> None:
    node[LIVE_FOG_NODE_PROP] = map_name


def _find_group_output(group):
    return next((node for node in group.nodes if node.type == "GROUP_OUTPUT"), None)


def _fog_group(scene, name: str):
    """Return (group, output_node, existing_upstream_or_None) ready to splice fog into."""
    ng = scene.compositing_node_group
    if ng is None:
        ng = bpy.data.node_groups.new(f"{LIVE_FOG_GROUP_PREFIX}{name}", "CompositorNodeTree")
        ng.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        ng[LIVE_FOG_OWNER_PROP] = name
        output = ng.nodes.new("NodeGroupOutput")
        output.name = "Group Output"
        output.location = (760.0, 0.0)
        return ng, output
    output = next(
        (node for node in ng.nodes if node.type == "GROUP_OUTPUT" and node.inputs.get("Image") is not None),
        None,
    )
    if output is None:
        output = _find_group_output(ng)
    return ng, output


def _remove_tagged_fog_nodes(group, name: str) -> None:
    """Remove our fog nodes from a compositor group, reconnecting the image upstream."""
    if group is None:
        return
    output = next((node for node in group.nodes if node.type == "GROUP_OUTPUT"), None)
    mix = group.nodes.get(FOG_NODE_MIX)
    upstream = None
    if mix is not None and mix.get(LIVE_FOG_NODE_PROP) == name:
        try:
            a_input = _mix_socket(mix.inputs, "A_Color")
            if a_input.is_linked:
                upstream = a_input.links[0].from_socket
        except Exception:
            upstream = None
    doomed = [node for node in group.nodes if node.get(LIVE_FOG_NODE_PROP) == name]
    for node in doomed:
        try:
            group.nodes.remove(node)
        except Exception:
            pass
    if output is not None and upstream is not None:
        image_input = output.inputs.get("Image")
        if image_input is not None and not image_input.is_linked:
            try:
                group.links.new(upstream, image_input)
            except Exception:
                pass


def _build_fog_graph(group, output, scene, name: str, upstream_socket) -> None:
    nodes = group.nodes
    links = group.links
    rl = nodes.new("CompositorNodeRLayers")
    rl.name = FOG_NODE_RL
    rl.label = "CS2 Fog Render Layers"
    rl.scene = scene
    try:
        rl.layer = scene.view_layers[0].name
    except Exception:
        pass
    rl.location = (-920.0, 120.0)
    _tag_fog_node(rl, name)

    image_socket = rl.outputs.get("Image")
    mist_socket = rl.outputs.get("Mist")
    depth_socket = rl.outputs.get("Depth")
    if upstream_socket is None:
        upstream_socket = image_socket

    sky_mask = nodes.new("ShaderNodeMath")
    sky_mask.name = FOG_NODE_SKY_MASK
    sky_mask.label = "CS2 Fog Sky Mask"
    sky_mask.operation = "LESS_THAN"
    sky_mask.location = (-560.0, 320.0)
    _tag_fog_node(sky_mask, name)
    if depth_socket is not None:
        links.new(depth_socket, sky_mask.inputs[0])
    sky_mask.inputs[1].default_value = _fog_threshold(scene)

    mist_clamped = nodes.new("ShaderNodeMapRange")
    mist_clamped.name = FOG_NODE_MIST_CLAMPED
    mist_clamped.label = "CS2 Fog Mist Clamped"
    mist_clamped.clamp = True
    mist_clamped.location = (-560.0, 80.0)
    _tag_fog_node(mist_clamped, name)
    if mist_socket is not None:
        links.new(mist_socket, mist_clamped.inputs[0])
    mist_clamped.inputs[1].default_value = 0.0
    mist_clamped.inputs[2].default_value = 1.0
    mist_clamped.inputs[3].default_value = 0.0
    mist_clamped.inputs[4].default_value = 1.0

    mist_shaped = nodes.new("ShaderNodeMath")
    mist_shaped.name = FOG_NODE_MIST_SHAPED
    mist_shaped.label = "CS2 Fog Falloff"
    mist_shaped.operation = "POWER"
    mist_shaped.location = (-320.0, 80.0)
    _tag_fog_node(mist_shaped, name)
    links.new(mist_clamped.outputs[0], mist_shaped.inputs[0])
    mist_shaped.inputs[1].default_value = 1.0

    density = nodes.new("ShaderNodeMath")
    density.name = FOG_NODE_DENSITY
    density.label = "CS2 Fog Density"
    density.operation = "MULTIPLY"
    density.location = (-100.0, 80.0)
    _tag_fog_node(density, name)
    links.new(mist_shaped.outputs[0], density.inputs[0])
    density.inputs[1].default_value = 1.0

    opacity = nodes.new("ShaderNodeMath")
    opacity.name = FOG_NODE_OPACITY
    opacity.label = "CS2 Fog Opacity"
    opacity.operation = "MULTIPLY"
    opacity.location = (120.0, 80.0)
    _tag_fog_node(opacity, name)
    links.new(density.outputs[0], opacity.inputs[0])
    opacity.inputs[1].default_value = 0.5

    factor = nodes.new("ShaderNodeMath")
    factor.name = FOG_NODE_FACTOR
    factor.label = "CS2 Fog Factor"
    factor.operation = "MULTIPLY"
    factor.use_clamp = True
    factor.location = (340.0, 120.0)
    _tag_fog_node(factor, name)
    links.new(opacity.outputs[0], factor.inputs[0])
    links.new(sky_mask.outputs[0], factor.inputs[1])

    color = nodes.new("CompositorNodeRGB")
    color.name = FOG_NODE_COLOR
    color.label = "CS2 Fog Color"
    color.location = (120.0, -180.0)
    _tag_fog_node(color, name)
    color.outputs[0].default_value = (*FOG_FALLBACK_COLOR, 1.0)

    mix = nodes.new("ShaderNodeMix")
    mix.name = FOG_NODE_MIX
    mix.label = "CS2 Fog Mix"
    mix.data_type = "RGBA"
    mix.blend_type = "MIX"
    mix.clamp_factor = True
    mix.location = (560.0, 40.0)
    _tag_fog_node(mix, name)
    links.new(factor.outputs[0], _mix_socket(mix.inputs, "Factor_Float"))
    if upstream_socket is not None:
        links.new(upstream_socket, _mix_socket(mix.inputs, "A_Color"))
    links.new(color.outputs[0], _mix_socket(mix.inputs, "B_Color"))
    if output is not None:
        links.new(_mix_out(mix), output.inputs["Image"])


def _update_fog_values(group, name: str, scene, st: dict) -> None:
    sky_mask = group.nodes.get(FOG_NODE_SKY_MASK)
    if sky_mask is not None:
        sky_mask.inputs[1].default_value = _fog_threshold(scene)
    shaped = group.nodes.get(FOG_NODE_MIST_SHAPED)
    if shaped is not None:
        shaped.inputs[1].default_value = max(0.25, float(st.get("fog_falloff", 1.0)))
    density = group.nodes.get(FOG_NODE_DENSITY)
    if density is not None:
        density.inputs[1].default_value = max(0.0, float(st.get("fog_density", 1.0)))
    opacity = group.nodes.get(FOG_NODE_OPACITY)
    if opacity is not None:
        opacity.inputs[1].default_value = _clamp(float(st.get("fog_max_opacity", 0.5)), 0.0, 1.0)
    color = group.nodes.get(FOG_NODE_COLOR)
    if color is not None:
        rgb = _as_rgb3(st.get("fog_color", FOG_FALLBACK_COLOR), tuple(FOG_FALLBACK_COLOR))
        color.outputs[0].default_value = (rgb[0], rgb[1], rgb[2], 1.0)


def _fog_group_has_nodes(group, name: str) -> bool:
    if group is None:
        return False
    return any(
        node.get(LIVE_FOG_NODE_PROP) == name and node.name == FOG_NODE_MIX for node in group.nodes
    )


def _attach_fog(scene, name: str, st: dict) -> None:
    for view_layer in scene.view_layers:
        view_layer.use_pass_mist = True
        view_layer.use_pass_z = True
    ng = scene.compositing_node_group
    group_owner = str(ng.get(LIVE_FOG_OWNER_PROP) or "") if ng is not None else ""
    if ng is not None and _fog_group_has_nodes(ng, name):
        _update_fog_values(ng, name, scene, st)
        scene.render.use_compositing = True
        return
    # Remove any other map's fog nodes in the same group before splicing ours in.
    if ng is not None:
        for other in list({node.get(LIVE_FOG_NODE_PROP) for node in ng.nodes if node.get(LIVE_FOG_NODE_PROP)}):
            if other and other != name:
                _remove_tagged_fog_nodes(ng, str(other))
    if ng is None:
        if not scene.get(LIVE_FOG_PREV_RECORDED_PROP):
            scene[LIVE_FOG_PREV_USE_PROP] = bool(scene.render.use_compositing)
            scene[LIVE_FOG_PREV_RECORDED_PROP] = True
    group, output = _fog_group(scene, name)
    upstream = None
    if output is not None:
        image_input = output.inputs.get("Image")
        if image_input is not None and image_input.is_linked and ng is not None:
            upstream = image_input.links[0].from_socket
    _build_fog_graph(group, output, scene, name, upstream)
    _update_fog_values(group, name, scene, st)
    scene.compositing_node_group = group
    scene.render.use_compositing = True


def _remove_fog(scene, name: str) -> bool:
    """Detach this map's fog graph and restore the compositor and passes."""
    if scene is None:
        return False
    changed = False
    ng = scene.compositing_node_group
    if ng is not None and any(node.get(LIVE_FOG_NODE_PROP) == name for node in ng.nodes):
        _remove_tagged_fog_nodes(ng, name)
        changed = True
        owner = str(ng.get(LIVE_FOG_OWNER_PROP) or "")
        remaining = any(node.get(LIVE_FOG_NODE_PROP) for node in ng.nodes)
        if owner == name and not remaining:
            scene.compositing_node_group = None
            if ng.users == 0:
                try:
                    bpy.data.node_groups.remove(ng)
                except Exception:
                    pass
    for group in list(bpy.data.node_groups):
        if group.bl_idname != "CompositorNodeTree":
            continue
        if any(node.get(LIVE_FOG_NODE_PROP) == name for node in group.nodes):
            _remove_tagged_fog_nodes(group, name)
            changed = True
            if group.get(LIVE_FOG_OWNER_PROP) == name and not any(
                node.get(LIVE_FOG_NODE_PROP) for node in group.nodes
            ):
                if scene.compositing_node_group == group:
                    scene.compositing_node_group = None
                if group.users == 0:
                    try:
                        bpy.data.node_groups.remove(group)
                    except Exception:
                        pass
    recorded = bool(scene.get(LIVE_FOG_PREV_RECORDED_PROP))
    if recorded:
        scene.render.use_compositing = bool(scene.get(LIVE_FOG_PREV_USE_PROP, True))
        if LIVE_FOG_PREV_RECORDED_PROP in scene.keys():
            del scene[LIVE_FOG_PREV_RECORDED_PROP]
        if LIVE_FOG_PREV_USE_PROP in scene.keys():
            del scene[LIVE_FOG_PREV_USE_PROP]
    if not changed and not recorded:
        return False
    active_group = scene.compositing_node_group
    if active_group is None or not any(node.get(LIVE_FOG_NODE_PROP) for node in active_group.nodes):
        for view_layer in scene.view_layers:
            view_layer.use_pass_mist = False
            view_layer.use_pass_z = False
    return True


def _prune_other_fog(scene, keep_name: str) -> None:
    """Only one map can drive the scene compositor's fog at a time."""
    states = _read_states(scene)
    changed = False
    for other, data in list(states.items()):
        if other == keep_name or not isinstance(data, dict):
            continue
        if data.get("fog_on"):
            data = dict(data)
            data["fog_on"] = False
            states[other] = data
            changed = True
            _remove_fog(scene, other)
            collection = _collection(scene, other)
            if collection is not None and not (
                abs(float(data.get("azimuth", 0.0))) > 1e-4
                or abs(float(data.get("sky_strength", 1.0)) - 1.0) > 1e-4
                or tuple(data.get("sky_tint", (1.0, 1.0, 1.0))) != (1.0, 1.0, 1.0)
            ):
                if _live_world_for(scene, other) is not None:
                    _restore_world(scene, other, collection)
    if changed:
        _write_states(scene, states)


def _apply_fog(scene, name: str, collection, st: dict) -> None:
    if st.get("fog_on"):
        _prune_other_fog(scene, name)
        world = _live_world_for(scene, name)
        if world is not None:
            start = max(0.0, float(st.get("fog_start", 10.0)))
            end = max(start + 1.0, float(st.get("fog_end", 250.0)))
            world.mist_settings.start = start
            world.mist_settings.depth = max(end - start, 1.0)
            world.mist_settings.falloff = "LINEAR"
        _attach_fog(scene, name, st)
    else:
        _remove_fog(scene, name)


# ---------------------------------------------------------------------------
# Top-level apply / preset / reset
# ---------------------------------------------------------------------------


def _sky_dirty(st: dict) -> bool:
    tint = _as_rgb3(st.get("sky_tint", (1.0, 1.0, 1.0)), (1.0, 1.0, 1.0))
    return (
        abs(float(st.get("azimuth", 0.0))) > 1e-4
        or abs(float(st.get("sky_strength", 1.0)) - 1.0) > 1e-4
        or any(abs(channel - 1.0) > 1e-4 for channel in tint)
    )


def _apply_state(scene, name: str, collection, st: dict) -> None:
    lightmap_active = _apply_lightmap(scene, name, collection, st)
    need_world = _sky_dirty(st) or bool(st.get("fog_on"))
    if need_world:
        world = _ensure_live_world(scene, name, collection)
        if world is not None:
            _apply_sky(world, st)
    else:
        _restore_world(scene, name, collection)
        _ensure_sky_indirect_split(scene, name, collection)
    _apply_lights(scene, name, collection, st, lightmap_active)
    _apply_fog(scene, name, collection, st)
    _apply_props(scene, name, collection, st)


def apply_live(scene, name: str, collection=None, **values) -> dict:
    """Merge the given controls into a map's live state and apply them live."""
    if collection is None:
        collection = _collection(scene, name)
    if collection is None:
        raise RuntimeError(f"{name} is not in this scene.")
    current = state(scene, name, collection)
    st = dict(current)
    turning_on = bool(values.get("fog_on")) and not bool(current.get("fog_on"))
    if turning_on:
        _ensure_fog_state(st, scene, name, collection)
    for key, value in values.items():
        if key in ("fog_base_color", "fog_tint", "sky_tint", "fog_color"):
            if value is None:
                continue
            rgb = _as_rgb3(value, (1.0, 1.0, 1.0))
            if turning_on and key in ("fog_base_color", "fog_color"):
                continue
            if key == "fog_color" and not turning_on:
                old = _as_rgb3(current.get("fog_color", FOG_FALLBACK_COLOR), tuple(FOG_FALLBACK_COLOR))
                if any(abs(rgb[i] - old[i]) > 1e-5 for i in range(3)):
                    st["fog_base_color"] = [float(c) for c in rgb]
                    st["fog_tint"] = [1.0, 1.0, 1.0]
            st[key] = [float(c) for c in rgb]
        elif turning_on and key in ("fog_start", "fog_end", "fog_max_opacity", "fog_falloff"):
            continue
        elif key in ("fog_on", "props_on", "lightmap_on"):
            st[key] = bool(value)
            if key == "lightmap_on" and bool(value):
                st.pop("_lightmap_restore_on", None)
        elif key in ("preset",):
            st[key] = str(value)
        elif key == "lightmap_strength":
            if value is not None:
                st[key] = max(0.0, float(value))
        elif key in ("sun_angle_deg",):
            st[key] = None if value is None else float(value)
        elif value is not None:
            st[key] = value
    store_state(scene, name, st)
    try:
        _apply_state(scene, name, collection, st)
    except Exception:
        try:
            reset(scene, name, collection)
        except Exception:
            pass
        raise
    return st


def apply_preset(scene, name: str, key: str, collection=None) -> dict:
    """Apply a named time-of-day preset on top of the map's own sun and sky."""
    if key not in core_maplive.PRESETS:
        raise ValueError(f"Unknown lighting preset: {key}")
    if collection is None:
        collection = _collection(scene, name)
    if collection is None:
        raise RuntimeError(f"{name} is not in this scene.")
    current = state(scene, name, collection)
    _az, base_elevation = base_sun_angles(scene, name, collection)
    base_color = _as_rgb3(current.get("fog_base_color", FOG_FALLBACK_COLOR), tuple(FOG_FALLBACK_COLOR))
    st = core_maplive.preset_state(key, base_elevation, base_color, current)
    # Carry over runtime-only underscore flags from current state.
    for flag, value in current.items():
        if flag.startswith("_") and flag not in st and flag != "_lightmap_restore_on":
            st[flag] = value
    if st.get("fog_on") and not st.get("_fog_loaded"):
        _ensure_fog_state(st, scene, name, collection)
        # Recompute the tinted fog colour from the resolved base and preset tint.
        base = _as_rgb3(st.get("fog_base_color", FOG_FALLBACK_COLOR), tuple(FOG_FALLBACK_COLOR))
        st["fog_color"] = list(core_maplive.apply_tint(base, tuple(st.get("fog_tint", (1.0, 1.0, 1.0)))))
    store_state(scene, name, st)
    try:
        _apply_state(scene, name, collection, st)
    except Exception:
        try:
            reset(scene, name, collection)
        except Exception:
            pass
        raise
    return st


def _remove_fog_for_name_all(scene, name: str) -> None:
    _remove_fog(scene, name)


def initialize(scene, name: str, collection=None) -> None:
    """Prepare a freshly added map for live controls without changing its look."""
    if scene is None:
        return
    if collection is None:
        collection = _collection(scene, name)
    if collection is None:
        return
    try:
        for view_layer in scene.view_layers:
            view_layer.update()
    except Exception:
        pass
    # Clear stale live artifacts from an earlier add/remove cycle of the same name.
    if (
        has_state(scene, name)
        or _live_world_for(scene, name) is not None
        or _live_lights_collection(scene, name) is not None
        or _live_collection(scene, name, LIVE_PROPS_SUFFIX) is not None
    ):
        reset(scene, name, collection, restore_indirect=False)
    cycles_flag = 1.0 if _is_cycles_engine(scene) else 0.0
    for view_layer in scene.view_layers:
        if WETNESS_ATTR not in view_layer.keys():
            view_layer[WETNESS_ATTR] = 0.0
        if LIGHTMAP_ATTR not in view_layer.keys():
            view_layer[LIGHTMAP_ATTR] = 0.0
        if LIGHTMAP_SKY_FILL_ATTR not in view_layer.keys():
            view_layer[LIGHTMAP_SKY_FILL_ATTR] = 0.0
        if LIGHTMAP_GAIN_ATTR not in view_layer.keys():
            view_layer[LIGHTMAP_GAIN_ATTR] = 1.0
        view_layer[SKY_CYCLES_ATTR] = cycles_flag
    if LIGHTMAP_ATTR not in scene.keys():
        scene[LIGHTMAP_ATTR] = 0.0
    animated = _animated_collection(collection)
    if animated is not None:
        _set_layer_exclude(scene, animated, False)
    _ensure_sky_indirect_split(scene, name, collection)


def reset(scene, name: str, collection=None, *, clear_state: bool = True, restore_indirect: bool = True) -> bool:
    """Remove every live change for this map and put its own sky, sun and lamps back."""
    if scene is None:
        return False
    if collection is None:
        collection = _collection(scene, name)
    changed = False
    if _remove_fog(scene, name):
        changed = True
    if _remove_live_lights(scene, name, collection, restore=True):
        changed = True
    if _remove_live_props(scene, name):
        changed = True
    animated = _animated_collection(collection)
    if animated is not None:
        _set_layer_exclude(scene, animated, False)
    if _restore_world(scene, name, collection):
        changed = True
    set_wetness(scene, 0.0)
    if lightmap(scene) != 0.0 or scene.get(LIGHTMAP_ATTR) not in (None, 0.0, 0):
        set_lightmap(scene, 0.0, 0.0)
        changed = True
    if clear_state and has_state(scene, name):
        store_state(scene, name, None)
        changed = True
    # Clean up any orphaned live datablocks carrying this map's marker.
    for coll in list(bpy.data.collections):
        if coll.get(LIVE_MAP_PROP) == name and coll.users == 0:
            try:
                bpy.data.collections.remove(coll)
                changed = True
            except Exception:
                pass
    for world in list(bpy.data.worlds):
        if world.get(LIVE_MAP_PROP) == name and world.name.startswith(LIVE_SKY_PREFIX) and world.users == 0:
            try:
                bpy.data.worlds.remove(world)
                changed = True
            except Exception:
                pass
    if restore_indirect:
        _ensure_sky_indirect_split(scene, name, collection)
    return changed


def forget_map(scene, name: str) -> None:
    """Tear down a removed map's live world, lights, props, fog and state."""
    if scene is None:
        return
    collection = _collection(scene, name)
    reset(scene, name, collection, clear_state=True, restore_indirect=False)
    store_state(scene, name, None)
    for suffix in (LIVE_LIGHTS_SUFFIX, LIVE_PROPS_SUFFIX):
        _remove_live_collection(scene, name, suffix)
    for group in list(bpy.data.node_groups):
        if group.bl_idname == "CompositorNodeTree" and any(
            node.get(LIVE_FOG_NODE_PROP) == name for node in group.nodes
        ):
            _remove_tagged_fog_nodes(group, name)
            if group.users == 0:
                try:
                    bpy.data.node_groups.remove(group)
                except Exception:
                    pass
    if scene.compositing_node_group is not None and scene.compositing_node_group.get(LIVE_FOG_OWNER_PROP) == name:
        scene.compositing_node_group = None


# ---------------------------------------------------------------------------
# Map Environment Only
# ---------------------------------------------------------------------------


def _env_stamp(package: Path, game: str) -> dict:
    try:
        stat = Path(package).stat()
    except OSError:
        return {"game": str(game)}
    return {"version": 2, "game": str(game), "size": int(stat.st_size), "mtime": int(stat.st_mtime)}


def _env_extras(session, game_map, env_dir: Path) -> dict:
    """Extract (or reuse) the map's sky, lamps, probes and fog for Env-Only mode."""
    from . import maps as maps_mod

    package = Path(game_map.package)
    stamp = _env_stamp(package, session.cache.game_version)
    extras_path = env_dir / "extras.json"
    try:
        data = json.loads(extras_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and data.get("stamp") == stamp and isinstance(data.get("extras"), dict):
        extras = data["extras"]
        files = []
        sky = extras.get("sky")
        if isinstance(sky, dict) and sky.get("file"):
            files.append(Path(str(sky["file"])))
        for probe in extras.get("probes") or ():
            if isinstance(probe, dict) and probe.get("file"):
                files.append(Path(str(probe["file"])))
        if all(path.is_file() for path in files):
            return extras
    sky_dir = env_dir / "sky"
    probe_dir = env_dir / "probes"
    sky_dir.mkdir(parents=True, exist_ok=True)
    probe_dir.mkdir(parents=True, exist_ok=True)
    work_dir = env_dir / "_tmp_pkg"
    shutil.rmtree(work_dir, ignore_errors=True)
    try:
        resolved_pkg = maps_mod._resolve_map_package(game_map, work_dir)
        extra_pkgs = (package,) if resolved_pkg != package and package.is_file() else ()
        extras = maplights.extract(
            session.converter,
            resolved_pkg,
            Path(session.install.main_package),
            game_map.name,
            sky_dir,
            probe_dir,
            props=False,
            shaders=False,
            extra_packages=extra_pkgs,
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    data = extras.as_dict()
    try:
        extras_path.write_text(
            json.dumps({"stamp": stamp, "extras": data}, separators=(",", ":")), encoding="utf-8"
        )
    except OSError:
        pass
    return data


def add_map_environment(context, session, game_map):
    """Add a map's real sky, sun, lamps, fog, indoor cubemaps and spots without geometry."""
    from . import mapnav, maps as maps_mod

    scene = context.scene
    name = game_map.name
    if name in maps_mod.maps_in_scene(scene):
        raise RuntimeError(f"{name} is already in this scene.")
    cache_dir = Path(session.cache.map_dir(name))
    env_dir = cache_dir / "env"
    env_dir.mkdir(parents=True, exist_ok=True)
    data = _env_extras(session, game_map, env_dir)

    fog = FogParams.from_dict(data.get("fog")) if isinstance(data.get("fog"), dict) else None
    fog_cache = cache_dir / FOG_CACHE_NAME
    if fog is not None and not fog_cache.is_file():
        try:
            core_maplive.write_fog_cache(
                fog_cache, fog, Path(game_map.package), session.cache.game_version
            )
        except OSError as exc:
            log_mod.logger.warning("could not write fog cache for %s: %s", name, exc)

    mapnav.ensure_spots(session, name)

    top = bpy.data.collections.new(f"{name} Environment")
    top[MAP_NAME_PROP] = name
    top[ENV_ONLY_PROP] = True
    top[ENV_SOURCE_PROP] = "vpk"
    scene.collection.children.link(top)
    try:
        from . import map_build as build_mod

        lights = data.get("lights") or []
        sun_energy = max(
            (float(light.get("energy") or 0.0) for light in lights if light.get("kind") == "sun"),
            default=0.0,
        )
        exposure_info = data.get("exposure") if isinstance(data.get("exposure"), dict) else None

        world = None
        sky = data.get("sky")
        if isinstance(sky, dict) and sky.get("file"):
            world = build_mod._add_sky_world(
                sky,
                name,
                sun_energy=sun_energy,
                exposure_info=exposure_info,
            )
        if world is not None:
            top[SKY_WORLD_PROP] = world.name
            top[SKY_EXPOSURE_EV_PROP] = float(world.get(SKY_EXPOSURE_EV_PROP, 0.0))

        count = 0
        if lights:
            lights_coll = bpy.data.collections.new(f"{name}_lights")
            top.children.link(lights_coll)
            count = build_mod._add_lights(lights_coll, lights)
        top["cs2rig_light_count"] = int(count)

        probes = build_mod._add_probe_worlds(data.get("probes") or [], name)
        if probes:
            top[PROBE_WORLDS_PROP] = json.dumps(probes, separators=(",", ":"))
        if fog is not None:
            top[FOG_PROP] = json.dumps(fog.as_dict(), separators=(",", ":"))
    except Exception:
        try:
            bpy.data.collections.remove(top)
        except Exception:
            pass
        raise

    maps_mod.add_sky(scene, name, None, top, link=False, use_map=True)
    if world is not None and scene.world is not world:
        # The scene already had a custom world; Env-Only always brings the map's real sky.
        prev_world = scene.world
        scene.world = world
        maps_mod._cleanup_displaced_world(scene, prev_world, world)
        maps_mod._apply_sky_exposure(scene, world, top)
        maps_mod.show_map_lights(top, True)
    initialize(scene, name, top)
    return top
