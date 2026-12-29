"""Crop a loaded map down to a light area around one of its map locations.

A built map is the whole level: thousands of objects and millions of triangles
the camera never sees when a rig is composed on one bombsite. A crop keeps only
the geometry inside a box of the chosen radius around a `mapnav` location,
cutting the large surfaces that cross the boundary back to it, and keeps the
map's interior lights near the location. Every sun light and the map's own HDR
sky world stay exactly as they were.

How the crop is held
--------------------
Blender does not let a linked object be hidden or modified for good, so the
crop never touches the map's own data:

- every kept object is *also* linked into a small local `<map> Crop`
  collection, and the map's own collection is excluded from this view layer.
  Objects that appear in an excluded and a shown collection evaluate once,
  from the shown one, so the crop is what the viewport and Cycles see.
- the objects that cross the crop boundary get a local cut copy (a proxy) of
  their mesh with the faces outside the box removed, and the linked original
  stays hidden with the rest of the map. The copy keeps the material slots,
  UV maps, colour attributes and custom split normals, and shadows the same
  way as the original.
- the kept lights go into a local `<map> Crop Lights` child collection, so the
  existing Map Sky & Lights switch can hide and show them like the full set.

Everything that makes the crop is local to the scene, so a linked map's
library file is never written to, an appended map behaves the same way, and
`reset_crop` is exact: the local collection and its proxies are deleted and
the map's own excluded collection is shown again. The state is a small JSON
custom property on the scene, so a saved file reopens cropped and can still be
reset.

Cutting the boundary
--------------------
A face is kept when its own bounding box still touches the crop box (grown by
`FACE_MARGIN`), so no face that reaches inside the radius is ever lost and the
cut sits a hair outside it instead of a hair inside. Faces are tested in the
object's local space through the crop box's own local bounding box, which can
only keep extra faces, never drop one that is inside.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace

import bmesh
import bpy
import numpy as np
from mathutils import Vector

from .core import mapcrop as crop_core
from .core import maplive as maplive_core
from .core.maplive import ENV_ONLY_PROP
from .map_build import MAP_NAME_PROP

CROP_SUFFIX = " Crop"
CROP_LIGHTS_SUFFIX = " Lights"
CROP_PROXY_SUFFIX = " [crop]"
CROP_MAP_PROP = "cs2rig_crop_map"
CROP_PROXY_PROP = "cs2rig_crop_proxy"
CROP_LIGHTS_PROP = "cs2rig_crop_lights"
CROP_EXCLUDED_PROP = "cs2rig_crop_excluded"
CROP_STATE_PROP = "cs2rig_crop_state"  # one JSON object of every cropped map, on the scene
FACE_MARGIN = 0.35  # metres of faces kept past the crop box, so no inside face is lost
LIVE_INTERVAL = 0.12  # seconds between live view-distance checks (~8 Hz)


@dataclass
class _LiveSession:
    scene_name: str
    map_name: str
    radius: float
    mesh_objs: list[bpy.types.Object]
    mesh_aabbs: np.ndarray  # (N, 6) float32: [min_x, min_y, min_z, max_x, max_y, max_z]
    mesh_faces: np.ndarray  # (N,) int32
    lights: list[tuple[bpy.types.Object, str, tuple[float, float, float]]]
    total_objects: int
    total_triangles: int
    total_lights: int
    linked_meshes: set[bpy.types.Object] = field(default_factory=set)
    linked_lights: set[bpy.types.Object] = field(default_factory=set)
    last_center: tuple[float, float, float] | None = None
    last_radius: float = 0.0
    last_label: str = "Viewport"


_live_session: _LiveSession | None = None


def map_collection(scene: bpy.types.Scene, map_name: str) -> bpy.types.Collection | None:
    """The map's own collection in this scene, linked or appended."""
    for collection in scene.collection.children_recursive:
        if collection.get(MAP_NAME_PROP) == map_name:
            return collection
    return None


def _skipped_objects(scene: bpy.types.Scene, collection: bpy.types.Collection) -> set:
    """Objects a crop must leave out: animated props and anything in a local Live * collection."""
    skipped = set()
    for child in collection.children_recursive:
        if child is collection:
            continue
        if maplive_core.is_animated_collection(child) or child.get("cs2rig_live_map"):
            skipped.update(child.all_objects)
    map_name = collection.get(MAP_NAME_PROP)
    for top in scene.collection.children:
        if top is not collection and top.get("cs2rig_live_map") == map_name:
            skipped.update(top.all_objects)
    return skipped


def crop_collection(scene: bpy.types.Scene, map_name: str) -> bpy.types.Collection | None:
    """The local collection a crop keeps its visible objects in."""
    for collection in scene.collection.children:
        if collection.get(CROP_MAP_PROP) == map_name and not collection.get(CROP_LIGHTS_PROP):
            return collection
    return None


def crop_lights_collection(scene: bpy.types.Scene, map_name: str) -> bpy.types.Collection | None:
    """The local collection a crop keeps its lights in, for the map's light switch."""
    crop = crop_collection(scene, map_name)
    if crop is None:
        return None
    return next((child for child in crop.children if child.get(CROP_LIGHTS_PROP)), None)


def crop_proxies(scene: bpy.types.Scene, map_name: str) -> list[bpy.types.Object]:
    """The local cut copies a crop made of the map's boundary objects."""
    collection = crop_collection(scene, map_name)
    if collection is None:
        return []
    return [obj for obj in collection.objects if obj.get(CROP_PROXY_PROP)]


def crop_state(context: bpy.types.Context, map_name: str) -> crop_core.CropState | None:
    """The active crop of this map, or None when it is not cropped."""
    scene = context.scene
    states = _read_states(scene)
    state = states.get(map_name)
    if state is None:
        return None
    if crop_collection(scene, map_name) is None:
        # The collection went away behind our back: forget the stale state.
        del states[map_name]
        try:
            _write_states(scene, states)
        except AttributeError:
            pass
        return None
    if state.is_live and not is_live_active(context, map_name):
        return replace(state, mode=crop_core.MODE_CROP)
    return state


def reconcile_live_state(scene: bpy.types.Scene) -> int:
    """Downgrade any persisted Live View state whose streaming timer is no longer running."""
    if scene is None:
        return 0
    states = _read_states(scene)
    changed = 0
    for map_name, state in list(states.items()):
        crop = crop_collection(scene, map_name)
        if crop is None:
            del states[map_name]
            changed += 1
            continue
        active = _live_session is not None and _live_session.scene_name == scene.name and _live_session.map_name == map_name
        if state.is_live and not active:
            downgraded = replace(state, mode=crop_core.MODE_CROP)
            states[map_name] = downgraded
            crop[CROP_STATE_PROP] = downgraded.to_json()
            changed += 1
    if changed:
        _write_states(scene, states)
    return changed


def cropped_maps(context: bpy.types.Context) -> dict[str, crop_core.CropState]:
    """Every map in the scene with an active crop, by name."""
    found = {}
    for name in _read_states(context.scene):
        state = crop_state(context, name)
        if state is not None:
            found[name] = state
    return found


def _active_region_3d(context: bpy.types.Context):
    """The active 3D viewport's RegionView3D, even when called from the N-panel or a timer."""
    region_data = getattr(context, "region_data", None)
    if region_data is not None and hasattr(region_data, "view_matrix"):
        return region_data
    space_data = getattr(context, "space_data", None)
    if space_data is not None and getattr(space_data, "type", "") == "VIEW_3D":
        rv3d = getattr(space_data, "region_3d", None)
        if rv3d is not None:
            return rv3d
    best = None
    best_pixels = -1
    wm = getattr(context, "window_manager", None)
    for window in (wm.windows if wm is not None else ()):
        screen = getattr(window, "screen", None)
        if screen is None:
            continue
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            pixels = int(area.width) * int(area.height)
            if pixels > best_pixels:
                for space in area.spaces:
                    if space.type == "VIEW_3D" and space.region_3d is not None:
                        best = space.region_3d
                        best_pixels = pixels
                        break
    return best


def view_location(context: bpy.types.Context) -> tuple[Vector, str, str]:
    """Current camera/viewport eye position as `(world_point, source_key, label)`.

    Uses the active Scene Camera when looking through it (or in background mode),
    the 3D viewport camera eye in perspective / Walk-Fly mode, and the viewport
    pivot in orthographic mode.
    """
    scene = getattr(context, "scene", None)
    camera = scene.camera if scene is not None else None
    rv3d = _active_region_3d(context)
    if rv3d is not None:
        if rv3d.view_perspective == "CAMERA" and camera is not None:
            return camera.matrix_world.translation.copy(), "camera", "Camera"
        if rv3d.view_perspective == "ORTHO":
            return rv3d.view_location.copy(), "view", "Viewport"
        eye = rv3d.view_location + (rv3d.view_rotation @ Vector((0.0, 0.0, rv3d.view_distance)))
        return eye, "view", "Viewport"
    if camera is not None:
        return camera.matrix_world.translation.copy(), "camera", "Camera"
    active = getattr(context, "active_object", None)
    if active is not None:
        return active.matrix_world.translation.copy(), "view", "View"
    return Vector((0.0, 0.0, 0.0)), "view", "View"


def target_map_name(context: bpy.types.Context, preferred: str = "") -> str:
    """The map in this scene a view crop or Live View should act on."""
    from . import maps as maps_mod

    names = list(maps_mod.maps_in_scene(context.scene))
    if not names:
        return ""
    if preferred and preferred in names:
        return preferred
    if len(names) == 1:
        return names[0]
    if _live_session is not None and _live_session.map_name in names:
        return _live_session.map_name
    cropped = [name for name in cropped_maps(context) if name in names]
    if len(cropped) == 1:
        return cropped[0]
    return names[0]


def crop_map_at(
    context: bpy.types.Context,
    map_name: str,
    center,
    radius: float,
    *,
    spot_key: str = "view",
    spot_label: str = "Viewport",
) -> crop_core.CropState:
    """Keep only what is within `radius` metres of `center`, cutting boundary meshes cleanly.

    Returns the state the panel shows. Cropping a map that is already cropped
    (or in Live View) replaces the old crop, starting from the whole map again.
    """
    scene = context.scene
    collection = map_collection(scene, map_name)
    if collection is None:
        raise RuntimeError(f"{map_name} is not in this scene.")
    if collection.get(ENV_ONLY_PROP):
        raise RuntimeError(f"{map_name} is an environment-only map with no geometry to crop.")
    if _live_session is not None and _live_session.map_name == map_name:
        stop_live_crop(context, restore=False)
    radius = crop_core.clamp_radius(radius)
    if crop_collection(scene, map_name) is not None or crop_state(context, map_name) is not None:
        reset_crop(context, map_name)
    context.view_layer.update()

    centre = Vector((float(center[0]), float(center[1]), float(center[2])))
    volume = crop_core.crop_volume(centre, radius)
    skipped = _skipped_objects(scene, collection)

    crop = _make_crop_collection(scene, map_name)
    lights = _make_lights_collection(crop, map_name)
    top = _layer_collection(context, collection)
    prev_excluded = bool(top.exclude) if top is not None else False
    from . import maps as maps_mod

    map_lights_shown = (
        maps_mod.map_lights_visible(collection) if _map_lights_collection(collection) is not None else True
    )
    try:
        if top is not None:
            crop[CROP_EXCLUDED_PROP] = prev_excluded
            top.exclude = True

        kept = cut = kept_triangles = total_triangles = 0
        total = 0
        for obj in list(collection.all_objects):
            if obj in skipped or obj.type != "MESH" or obj.data is None:
                continue
            total += 1
            faces = len(obj.data.polygons)
            total_triangles += faces
            if obj.hide_viewport:
                continue
            decision = crop_core.classify(_world_bounds(obj), volume)
            if decision == crop_core.CULL:
                continue
            if decision == crop_core.CUT:
                proxy, removed = _cut_object(obj, volume)
                if proxy is None and removed:
                    continue  # everything the box caught was outside it
                if proxy is not None:
                    crop.objects.link(proxy)
                    kept += 1
                    cut += 1
                    kept_triangles += len(proxy.data.polygons)
                    continue
            crop.objects.link(obj)
            kept += 1
            kept_triangles += faces

        kept_lights = 0
        total_lights = 0
        for obj in list(collection.all_objects):
            if obj in skipped or obj.type != "LIGHT" or obj.data is None:
                continue
            total_lights += 1
            if not crop_core.keep_light(obj.data.type, obj.matrix_world.translation, centre, radius):
                continue
            lights.objects.link(obj)
            kept_lights += 1
        if len(lights.objects):
            if _map_lights_collection(collection) is not None:
                lights.hide_viewport = not map_lights_shown
                lights.hide_render = not map_lights_shown

        state = crop_core.CropState(
            map_name=map_name,
            spot_key=str(spot_key or ""),
            spot_label=str(spot_label or "") or "Viewport",
            radius=radius,
            center=tuple(float(value) for value in centre),
            kept_objects=kept,
            total_objects=total,
            cut_objects=cut,
            kept_lights=kept_lights,
            total_lights=total_lights,
            kept_triangles=kept_triangles,
            total_triangles=total_triangles,
            mode=crop_core.MODE_CROP,
        )
        crop[CROP_STATE_PROP] = state.to_json()
        _store_state(scene, state)
        from . import maplive as maplive_mod

        maplive_mod.sync_crop_sources(scene, map_name, collection)
        context.view_layer.update()
        return state
    except Exception:
        if top is not None:
            top.exclude = prev_excluded
        _drop_crop_collections(crop)
        _forget_state(scene, map_name)
        context.view_layer.update()
        raise


def crop_map(
    context: bpy.types.Context,
    map_name: str,
    spot,
    radius: float,
) -> crop_core.CropState:
    """Keep only what is within `radius` metres of a map location."""
    from . import mapnav as mapnav_mod

    centre = mapnav_mod.spot_location(context, map_name, spot, snap_floor=True)
    return crop_map_at(
        context,
        map_name,
        centre,
        radius,
        spot_key=str(getattr(spot, "key", "")),
        spot_label=str(getattr(spot, "label", "")) or "Map location",
    )


def crop_map_to_view(
    context: bpy.types.Context,
    map_name: str,
    radius: float,
) -> crop_core.CropState:
    """Crop the map within `radius` metres of the current 3D viewport eye or active Camera."""
    centre, source_key, label = view_location(context)
    return crop_map_at(
        context,
        map_name,
        centre,
        radius,
        spot_key=source_key,
        spot_label=label,
    )


def is_live_active(context: bpy.types.Context | None = None, map_name: str | None = None) -> bool:
    """True while Live View distance streaming is running for the scene (and optional map)."""
    if _live_session is None:
        return False
    if context is not None and context.scene is not None and _live_session.scene_name != context.scene.name:
        return False
    if map_name is not None and _live_session.map_name != map_name:
        return False
    return True


def _tag_ui_redraw() -> None:
    wm = getattr(bpy.context, "window_manager", None)
    for window in (wm.windows if wm is not None else ()):
        screen = getattr(window, "screen", None)
        if screen is None:
            continue
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _live_timer_tick() -> float | None:
    global _live_session
    if _live_session is None:
        return None
    context = bpy.context
    if context is None or context.scene is None or context.scene.name != _live_session.scene_name:
        stop_live_crop(None, restore=False)
        return None
    try:
        updated = update_live_crop(context)
        if updated:
            _tag_ui_redraw()
    except ReferenceError:
        stop_live_crop(None, restore=False)
        return None
    except Exception:
        return LIVE_INTERVAL
    return LIVE_INTERVAL if _live_session is not None else None


def start_live_crop(
    context: bpy.types.Context,
    map_name: str,
    radius: float,
    *,
    center_override=None,
) -> crop_core.CropState:
    """Stream nearby map geometry and lights smoothly as the viewport or Walk/Fly camera moves.

    Caches static world AABBs once and performs fast differential link/unlink
    updates (no boundary face cutting while flying) so navigation stays smooth.
    """
    global _live_session
    scene = context.scene
    collection = map_collection(scene, map_name)
    if collection is None:
        raise RuntimeError(f"{map_name} is not in this scene.")
    if collection.get(ENV_ONLY_PROP):
        raise RuntimeError(f"{map_name} is an environment-only map with no geometry to crop.")
    if _live_session is not None:
        stop_live_crop(context, restore=True)
    if crop_collection(scene, map_name) is not None or crop_state(context, map_name) is not None:
        reset_crop(context, map_name)
    context.view_layer.update()

    radius = crop_core.clamp_radius(radius)
    skipped = _skipped_objects(scene, collection)
    mesh_objs: list[bpy.types.Object] = []
    mesh_aabb_rows: list[tuple[float, float, float, float, float, float]] = []
    mesh_face_counts: list[int] = []
    lights_index: list[tuple[bpy.types.Object, str, tuple[float, float, float]]] = []
    total_objects = 0
    total_triangles = 0
    total_lights = 0
    for obj in list(collection.all_objects):
        if obj in skipped:
            continue
        if obj.type == "MESH" and obj.data is not None:
            total_objects += 1
            faces = len(obj.data.polygons)
            total_triangles += faces
            if not obj.hide_viewport:
                box = _world_bounds(obj)
                mesh_objs.append(obj)
                mesh_aabb_rows.append((*box.minimum, *box.maximum))
                mesh_face_counts.append(faces)
        elif obj.type == "LIGHT" and obj.data is not None:
            total_lights += 1
            pos = obj.matrix_world.translation
            lights_index.append((obj, str(obj.data.type), (float(pos.x), float(pos.y), float(pos.z))))

    mesh_aabbs = (
        np.asarray(mesh_aabb_rows, dtype=np.float32)
        if mesh_aabb_rows
        else np.empty((0, 6), dtype=np.float32)
    )
    mesh_faces = np.asarray(mesh_face_counts, dtype=np.int32)

    crop = _make_crop_collection(scene, map_name)
    lights = _make_lights_collection(crop, map_name)
    top = _layer_collection(context, collection)
    prev_excluded = bool(top.exclude) if top is not None else False
    from . import maps as maps_mod

    map_lights_shown = (
        maps_mod.map_lights_visible(collection) if _map_lights_collection(collection) is not None else True
    )
    try:
        if top is not None:
            crop[CROP_EXCLUDED_PROP] = prev_excluded
            top.exclude = True
        if _map_lights_collection(collection) is not None:
            lights.hide_viewport = not map_lights_shown
            lights.hide_render = not map_lights_shown

        _live_session = _LiveSession(
            scene_name=scene.name,
            map_name=map_name,
            radius=radius,
            mesh_objs=mesh_objs,
            mesh_aabbs=mesh_aabbs,
            mesh_faces=mesh_faces,
            lights=lights_index,
            total_objects=total_objects,
            total_triangles=total_triangles,
            total_lights=total_lights,
        )
        update_live_crop(context, radius=radius, force=True, center_override=center_override)
        if not bpy.app.timers.is_registered(_live_timer_tick):
            bpy.app.timers.register(_live_timer_tick, first_interval=LIVE_INTERVAL, persistent=False)
        from . import maplive as maplive_mod

        maplive_mod.sync_crop_sources(scene, map_name, collection)
        state = crop_state(context, map_name)
        assert state is not None
        return state
    except Exception:
        _live_session = None
        if top is not None:
            top.exclude = prev_excluded
        _drop_crop_collections(crop)
        _forget_state(scene, map_name)
        context.view_layer.update()
        raise


def update_live_crop(
    context: bpy.types.Context,
    *,
    radius: float | None = None,
    force: bool = False,
    center_override=None,
) -> bool:
    """Apply one differential streaming pass for the active Live View session.

    Returns True when the linked object set or state changed.
    """
    session = _live_session
    if session is None:
        return False
    scene = context.scene
    if scene is None or scene.name != session.scene_name:
        stop_live_crop(None, restore=False)
        return False
    crop = crop_collection(scene, session.map_name)
    lights = crop_lights_collection(scene, session.map_name)
    if crop is None or lights is None or map_collection(scene, session.map_name) is None:
        stop_live_crop(None, restore=False)
        return False

    new_radius = crop_core.clamp_radius(radius if radius is not None else session.radius)
    if center_override is not None:
        centre_tuple = (float(center_override[0]), float(center_override[1]), float(center_override[2]))
        source_key, label = "view", session.last_label or "Viewport"
    else:
        centre_vec, source_key, label = view_location(context)
        centre_tuple = (float(centre_vec.x), float(centre_vec.y), float(centre_vec.z))

    if not force and not crop_core.live_needs_update(session.last_center, centre_tuple, session.last_radius, new_radius):
        return False

    if session.mesh_objs:
        centre_arr = np.asarray(centre_tuple, dtype=np.float32)
        clamped = np.clip(centre_arr, session.mesh_aabbs[:, :3], session.mesh_aabbs[:, 3:])
        diff = centre_arr - clamped
        dist_sq = np.einsum("ij,ij->i", diff, diff)
        r = max(0.0, float(new_radius))
        hit_indices = np.flatnonzero(dist_sq <= np.float32(r * r))
        wanted_meshes: set[bpy.types.Object] = {session.mesh_objs[i] for i in hit_indices}
        kept_triangles = int(session.mesh_faces[hit_indices].sum())
    else:
        wanted_meshes = set()
        kept_triangles = 0

    to_add = wanted_meshes - session.linked_meshes
    to_remove = session.linked_meshes - wanted_meshes
    for obj in to_remove:
        try:
            crop.objects.unlink(obj)
        except RuntimeError:
            pass
    for obj in to_add:
        try:
            crop.objects.link(obj)
        except RuntimeError:
            pass
    session.linked_meshes = wanted_meshes

    wanted_lights: set[bpy.types.Object] = set()
    for obj, kind, pos in session.lights:
        if crop_core.keep_light(kind, pos, centre_tuple, new_radius):
            wanted_lights.add(obj)

    lights_add = wanted_lights - session.linked_lights
    lights_remove = session.linked_lights - wanted_lights
    for obj in lights_remove:
        try:
            lights.objects.unlink(obj)
        except RuntimeError:
            pass
    for obj in lights_add:
        try:
            lights.objects.link(obj)
        except RuntimeError:
            pass
    session.linked_lights = wanted_lights

    session.radius = new_radius
    session.last_radius = new_radius
    session.last_center = centre_tuple
    session.last_label = label

    state = crop_core.CropState(
        map_name=session.map_name,
        spot_key=source_key,
        spot_label=label,
        radius=new_radius,
        center=centre_tuple,
        kept_objects=len(wanted_meshes),
        total_objects=session.total_objects,
        cut_objects=0,
        kept_lights=len(wanted_lights),
        total_lights=session.total_lights,
        kept_triangles=kept_triangles,
        total_triangles=session.total_triangles,
        mode=crop_core.MODE_LIVE,
    )
    crop[CROP_STATE_PROP] = state.to_json()
    _store_state(scene, state)
    if lights_add or lights_remove:
        from . import maplive as maplive_mod

        maplive_mod.sync_crop_sources(scene, session.map_name, map_collection(scene, session.map_name))
    return True


def set_live_radius(context: bpy.types.Context, radius: float) -> bool:
    """Update the active Live View bubble immediately when the Crop Radius slider moves."""
    if not is_live_active(context):
        return False
    return update_live_crop(context, radius=radius, force=True)


def stop_live_crop(context: bpy.types.Context | None = None, *, restore: bool = True) -> bool:
    """Stop Live View streaming and optionally restore the whole map."""
    global _live_session
    session = _live_session
    _live_session = None
    if bpy.app.timers.is_registered(_live_timer_tick):
        bpy.app.timers.unregister(_live_timer_tick)
    if session is None:
        return False
    if restore and context is not None and context.scene is not None and context.scene.name == session.scene_name:
        reset_crop(context, session.map_name)
    return True


def reset_crop(context: bpy.types.Context, map_name: str) -> bool:
    """Show the whole map again and drop everything the crop made."""
    if _live_session is not None and _live_session.map_name == map_name:
        stop_live_crop(context, restore=False)
    scene = context.scene
    crop = crop_collection(scene, map_name)
    if crop is None:
        _forget_state(scene, map_name)
        return False
    collection = map_collection(scene, map_name)
    excluded = bool(crop.get(CROP_EXCLUDED_PROP, False))
    if collection is not None:
        top = _layer_collection(context, collection)
        if top is not None:
            top.exclude = excluded
    _drop_crop_collections(crop)
    _forget_state(scene, map_name)
    from . import maplive as maplive_mod

    maplive_mod.sync_crop_sources(scene, map_name, collection)
    context.view_layer.update()
    return True


def forget_map(scene: bpy.types.Scene, map_name: str) -> None:
    """Drop a removed map's crop, without touching the map's own data."""
    if _live_session is not None and _live_session.map_name == map_name:
        stop_live_crop(None, restore=False)
    crop = crop_collection(scene, map_name)
    if crop is not None:
        _drop_crop_collections(crop)
    _forget_state(scene, map_name)


def set_lights_visible(map_name: str, on: bool, collection: bpy.types.Collection | None = None) -> bool:
    """Show or hide a cropped map's kept lights; False when it has no crop lights.

    `collection` is the map's own collection the switch was asked about, so a
    map placed in two scenes only has the crop in that scene's copy changed.
    """
    scenes = list(bpy.data.scenes)
    if collection is not None:
        scenes = [scene for scene in scenes if map_collection(scene, map_name) is collection]
    found = False
    for scene in scenes:
        lights = crop_lights_collection(scene, map_name)
        if lights is None:
            continue
        lights.hide_viewport = not on
        lights.hide_render = not on
        found = True
    return found


def _make_crop_collection(scene: bpy.types.Scene, map_name: str) -> bpy.types.Collection:
    crop = bpy.data.collections.new(f"{map_name}{CROP_SUFFIX}")
    crop[CROP_MAP_PROP] = map_name
    scene.collection.children.link(crop)
    return crop


def _make_lights_collection(crop: bpy.types.Collection, map_name: str) -> bpy.types.Collection:
    lights = bpy.data.collections.new(f"{map_name}{CROP_SUFFIX}{CROP_LIGHTS_SUFFIX}")
    lights[CROP_MAP_PROP] = map_name
    lights[CROP_LIGHTS_PROP] = True
    crop.children.link(lights)
    return lights


def _drop_crop_collections(crop: bpy.types.Collection) -> None:
    """Delete a crop's proxies and meshes, unlink the map's objects, drop the collections."""
    for obj in list(crop.objects):
        if obj.get(CROP_PROXY_PROP):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh is not None and mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        else:
            # The map's own object stays where it belongs; only the crop link goes.
            crop.objects.unlink(obj)
    for child in list(crop.children):
        for obj in list(child.objects):
            child.objects.unlink(obj)
        bpy.data.collections.remove(child)
    bpy.data.collections.remove(crop)


def _map_lights_collection(collection: bpy.types.Collection) -> bpy.types.Collection | None:
    return next((child for child in collection.children if child.name.endswith("_lights")), None)


def _layer_collection(context: bpy.types.Context, collection: bpy.types.Collection):
    """The view layer entry of a collection, which is what the crop excludes."""

    def walk(layer):
        if layer.collection is collection:
            return layer
        for child in layer.children:
            found = walk(child)
            if found is not None:
                return found
        return None

    return walk(context.view_layer.layer_collection)


def _world_bounds(obj: bpy.types.Object) -> crop_core.AABB:
    corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    return crop_core.AABB.from_points(corners)


def _cut_object(obj: bpy.types.Object, volume: crop_core.AABB) -> tuple[bpy.types.Object | None, bool]:
    """A local copy of a mesh with the faces outside the crop box removed.

    Returns `(proxy, removed_any)`. With no face outside the box the pair is
    `(None, False)` and the object should be kept whole; with no face inside
    it is `(None, True)` and nothing should be kept.
    """
    source = obj.data
    n_polys = len(source.polygons)
    if n_polys == 0:
        return None, False

    inverse = obj.matrix_world.inverted_safe()
    corners = [
        inverse @ Vector((x, y, z))
        for x in (volume.minimum[0], volume.maximum[0])
        for y in (volume.minimum[1], volume.maximum[1])
        for z in (volume.minimum[2], volume.maximum[2])
    ]
    local = crop_core.AABB.from_points(corners).expanded(FACE_MARGIN)

    n_verts = len(source.vertices)
    n_loops = len(source.loops)
    coords = np.empty(n_verts * 3, dtype=np.float32)
    source.vertices.foreach_get("co", coords)
    coords = coords.reshape(n_verts, 3)

    loop_verts = np.empty(n_loops, dtype=np.int32)
    source.loops.foreach_get("vertex_index", loop_verts)
    loop_coords = coords[loop_verts]

    loop_totals = np.empty(n_polys, dtype=np.int32)
    source.polygons.foreach_get("loop_total", loop_totals)
    if n_loops == n_polys * 3 and bool(np.all(loop_totals == 3)):
        tri_coords = loop_coords.reshape(n_polys, 3, 3)
        face_low = tri_coords.min(axis=1)
        face_high = tri_coords.max(axis=1)
    else:
        loop_starts = np.empty(n_polys, dtype=np.int32)
        source.polygons.foreach_get("loop_start", loop_starts)
        face_low = np.minimum.reduceat(loop_coords, loop_starts, axis=0)
        face_high = np.maximum.reduceat(loop_coords, loop_starts, axis=0)

    local_min = np.asarray(local.minimum, dtype=np.float64)
    local_max = np.asarray(local.maximum, dtype=np.float64)
    keep = np.all((face_low <= local_max) & (face_high >= local_min), axis=1)
    doomed_indices = np.flatnonzero(~keep)

    if doomed_indices.size == 0:
        return None, False
    if doomed_indices.size == n_polys:
        return None, True

    mesh = source.copy()
    mesh.name = f"{source.name}{CROP_PROXY_SUFFIX}"
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    doomed = [bm.faces[int(idx)] for idx in doomed_indices]
    bmesh.ops.delete(bm, geom=doomed, context="FACES")
    bm.to_mesh(mesh)
    bm.free()

    proxy = bpy.data.objects.new(f"{obj.name}{CROP_PROXY_SUFFIX}", mesh)
    proxy.matrix_world = obj.matrix_world.copy()
    proxy[CROP_PROXY_PROP] = obj.name
    proxy.visible_shadow = obj.visible_shadow
    for index, slot in enumerate(obj.material_slots):
        if slot.link == "OBJECT" and slot.material is not None and index < len(proxy.material_slots):
            proxy.material_slots[index].link = "OBJECT"
            proxy.material_slots[index].material = slot.material
    return proxy, True


def _state_data(scene: bpy.types.Scene) -> dict:
    raw = scene.get(CROP_STATE_PROP)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_states(scene: bpy.types.Scene) -> dict[str, crop_core.CropState]:
    states = {}
    for name, item in _state_data(scene).items():
        try:
            state = crop_core.CropState.from_dict(item) if isinstance(item, dict) else None
        except (TypeError, ValueError):
            state = None
        if state is not None and state.map_name == name:
            states[name] = state
    return states


def _write_states(scene: bpy.types.Scene, states: dict[str, crop_core.CropState]) -> None:
    if not states:
        if CROP_STATE_PROP in scene.keys():
            del scene[CROP_STATE_PROP]
        return
    scene[CROP_STATE_PROP] = json.dumps(
        {name: state.as_dict() for name, state in states.items()}, separators=(",", ":")
    )


def _store_state(scene: bpy.types.Scene, state: crop_core.CropState) -> None:
    states = _read_states(scene)
    states[state.map_name] = state
    _write_states(scene, states)


def _forget_state(scene: bpy.types.Scene, map_name: str) -> None:
    states = _read_states(scene)
    if map_name in states:
        del states[map_name]
        _write_states(scene, states)
