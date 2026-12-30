"""Map spots in Blender: read them, cache them, and move things to them.

The extraction and coordinate maths are in ``core.mapnav``. This module finds
the map in the scene, keeps a small ``spots.json`` cache beside the built map,
snaps a chosen point to the map's floor with a downward ray, and places the
active agent, first-person root, studio pivot or camera there.
"""

from __future__ import annotations

import math
import tempfile
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from . import importer, studio
from .core import campath as campath_core
from .core import log as log_mod
from .core import mapnav as nav_core
from .core import targets
from .map_build import MAP_NAME_PROP

SPOTS_NAME = "spots.json"
EYE_HEIGHT = 1.65  # metres, for a plain camera teleported to a spawn or callout
FLOOR_ABOVE = 0.25  # start the ray this far above the authored point
FLOOR_BELOW = 50.0  # and look this far down for the floor

_spots_cache: dict[str, tuple[tuple[int, int], list[nav_core.Spot]]] = {}


def map_collections(scene: bpy.types.Scene) -> dict[str, bpy.types.Collection]:
    return {collection[MAP_NAME_PROP]: collection for collection in scene.collection.children_recursive if MAP_NAME_PROP in collection.keys()}


def _cache_paths(context: bpy.types.Context, name: str, collection: bpy.types.Collection | None = None) -> list[Path]:
    paths = []
    if collection is None:
        collection = map_collections(context.scene).get(name)
    if collection is not None and collection.library is not None:
        paths.append(Path(bpy.path.abspath(collection.library.filepath)).parent / SPOTS_NAME)
    try:
        from . import session as session_mod

        root = session_mod.cache_root() / "maps" / name / SPOTS_NAME
    except Exception:
        root = None
    if root is not None and root not in paths:
        paths.append(root)
    return paths


def spots_path(context: bpy.types.Context, name: str, collection: bpy.types.Collection | None = None) -> Path:
    """Where this map's spots are read from, preferring the file beside the map."""
    paths = _cache_paths(context, name, collection)
    return next((path for path in paths if path.is_file()), paths[0])


def cached_spots(context: bpy.types.Context, name: str, collection: bpy.types.Collection | None = None) -> list[nav_core.Spot]:
    """The spots already read for a map in this scene. Never runs the converter."""
    for path in _cache_paths(context, name, collection):
        try:
            st = path.stat()
        except OSError:
            continue
        key = str(path)
        sig = (st.st_mtime_ns, st.st_size)
        entry = _spots_cache.get(key)
        if entry is not None and entry[0] == sig:
            return entry[1]
        spots = nav_core.load_spots(path)
        _spots_cache[key] = (sig, spots)
        return spots
    return []


def spots_in_scene(context: bpy.types.Context) -> dict[str, list[nav_core.Spot]]:
    found = {}
    for name, collection in map_collections(context.scene).items():
        spots = cached_spots(context, name, collection)
        if spots:
            found[name] = spots
    return found


def ensure_spots(session, name: str, collection: bpy.types.Collection | None = None) -> list[nav_core.Spot]:
    """Read a map's spots if they are missing or were made from older game files."""
    from . import maps as maps_mod

    game_map = maps_mod.find_game_map(session, name)
    package = Path(game_map.package) if game_map is not None else (Path(session.install.maps_dir) / f"{name}.vpk")
    target = Path(session.cache.map_dir(name)) / SPOTS_NAME
    if not package.is_file():
        return nav_core.load_spots(target) if target.is_file() else []
    cached = nav_core.read_cache(target, package, session.cache.game_version)
    if cached is not None:
        return cached
    try:
        if game_map is not None and game_map.source == "workshop":
            with tempfile.TemporaryDirectory(prefix="cs2rig_spots_") as tmp_dir:
                resolved_pkg = maps_mod._resolve_map_package(game_map, Path(tmp_dir))
                spots = nav_core.extract(session.converter, resolved_pkg, name)
        else:
            spots = nav_core.extract(session.converter, package, name)
    except Exception as exc:
        log_mod.logger.warning("could not read the map locations of %s: %s", name, exc)
        return nav_core.load_spots(target) if target.is_file() else []
    try:
        nav_core.write_cache(target, spots, package, session.cache.game_version)
        _spots_cache.pop(str(target), None)
    except OSError as exc:
        log_mod.logger.warning("could not store the map locations of %s: %s", name, exc)
    return spots


def ensure_scene_spots(context: bpy.types.Context, session) -> int:
    """Read every map in the scene that has no current spots cache."""
    read = 0
    for name, collection in map_collections(context.scene).items():
        before = cached_spots(context, name, collection)
        spots = ensure_spots(session, name, collection)
        if spots and not before:
            read += 1
    return read


def choose_spot(context: bpy.types.Context, map_name: str, key: str) -> nav_core.Spot | None:
    return next((spot for spot in cached_spots(context, map_name) if spot.key == key), None)


def floor_z(context: bpy.types.Context, map_name: str, x: float, y: float, start_z: float) -> float | None:
    """The highest map surface below (x, y, start_z), in Blender metres."""
    collection = map_collections(context.scene).get(map_name)
    if collection is None:
        return None
    from . import mapcrop as mapcrop_mod

    # A cropped map shows only part of its own collection, and cuts the big
    # boundary meshes into local copies, so both are cast against.
    candidates = [obj for obj in collection.all_objects if obj.type == "MESH" and not obj.hide_viewport and obj.visible_get()]
    candidates.extend(mapcrop_mod.crop_proxies(context.scene, map_name))
    direction = Vector((0.0, 0.0, -1.0))
    origin = Vector((x, y, start_z + FLOOR_ABOVE))
    best = None
    for obj in candidates:
        try:
            inverse = obj.matrix_world.inverted()
        except ValueError:
            continue
        local_origin = inverse @ origin
        local_direction = inverse.to_3x3() @ direction
        if local_direction.length <= 1e-9:
            continue
        hit, location, _normal, _index = obj.ray_cast(local_origin, local_direction.normalized(), distance=FLOOR_BELOW)
        if not hit:
            continue
        world = obj.matrix_world @ location
        if world.z < start_z - FLOOR_BELOW or world.z > start_z + FLOOR_ABOVE + 1e-3:
            continue
        if best is None or world.z > best:
            best = world.z
    return best


def spot_location(
    context: bpy.types.Context,
    map_name: str,
    spot: nav_core.Spot,
    snap_floor: bool = True,
) -> tuple[float, float, float]:
    """The spot in Blender metres, snapped to the map floor for walkable places."""
    location = nav_core.blender_position(spot.origin)
    if not snap_floor:
        return location
    floor = floor_z(context, map_name, location[0], location[1], location[2])
    return (location[0], location[1], location[2] if floor is None else floor)


def _current_forward_angle(obj: bpy.types.Object) -> float | None:
    if obj.type == "ARMATURE" and targets.agent_above(obj) is obj:
        forward = studio._agent_forward(obj)
    else:
        forward = obj.matrix_world.to_3x3() @ Vector((0.0, -1.0, 0.0))
    if math.hypot(forward[0], forward[1]) <= 1e-6:
        return None
    return math.degrees(math.atan2(forward[1], forward[0]))


def _place_facing(obj: bpy.types.Object, location: tuple[float, float, float], yaw: float) -> None:
    """Move an object and turn its -Y forward to the Source yaw, keeping its up axis."""
    current = _current_forward_angle(obj)
    desired = yaw - 90.0  # Source yaw 0 is Blender -Y
    delta = yaw if current is None else desired - current
    matrix = Matrix.Rotation(math.radians(delta), 4, "Z") @ obj.matrix_world
    matrix.translation = Vector(location)
    obj.matrix_world = matrix


def _place_camera(camera: bpy.types.Object, location: tuple[float, float, float], angles: tuple[float, float, float]) -> None:
    from . import campath as campath_mod

    camera.rotation_mode = "QUATERNION"
    matrix = Matrix.Translation(Vector(location)) @ campath_mod.camera_orientation(angles).to_matrix().to_4x4()
    camera.matrix_world = matrix


def _target(context: bpy.types.Context, requested: str) -> tuple[str, bpy.types.Object]:
    scene = context.scene
    active = context.active_object
    if requested == "auto" and active is not None:
        # The object the user is working on wins over the scene-wide fallbacks.
        if active.type == "CAMERA":
            return "camera", active
        agent = targets.agent_above(active)
        if agent is not None:
            return "agent", agent
        arms = targets.viewmodel_arms_for(active)
        if arms is not None:
            root = arms.parent if arms.parent is not None and targets.is_firstperson_root(arms.parent) else arms
            return "firstperson", root
        if targets.is_firstperson_root(active):
            return "firstperson", active
        if studio.is_studio_object(active):
            pivot = studio.find_studio_object(scene, studio.ROLE_PIVOT)
            if pivot is not None:
                return "studio", pivot
    if requested in ("auto", "agent"):
        agent = importer.find_agent_armature(context)
        if agent is not None:
            return "agent", agent
        if requested == "agent":
            raise RuntimeError("There is no imported agent to move.")
    if requested in ("auto", "firstperson"):
        arms = importer.find_viewmodel_arms(context)
        if arms is not None:
            root = arms.parent if arms.parent is not None and targets.is_firstperson_root(arms.parent) else arms
            return "firstperson", root
        if requested == "firstperson":
            raise RuntimeError("There is no first-person rig to move.")
    if requested in ("auto", "studio"):
        pivot = studio.find_studio_object(scene, studio.ROLE_PIVOT)
        if pivot is not None:
            return "studio", pivot
        if requested == "studio":
            raise RuntimeError("There is no studio to move.")
    if requested in ("auto", "camera"):
        camera = active if active is not None and active.type == "CAMERA" else scene.camera
        if camera is not None:
            return "camera", camera
        if requested == "camera":
            raise RuntimeError("There is no camera to move.")
    raise RuntimeError("There is nothing in the scene to move. Import an agent, add a map camera, or add a studio.")


def teleport(
    context: bpy.types.Context,
    map_name: str,
    spot: nav_core.Spot,
    target: str = "auto",
) -> tuple[str, bpy.types.Object, tuple[float, float, float]]:
    """Move the chosen subject to a spot; returns (kind, object, Blender location)."""
    kind, obj = _target(context, target)
    location = spot_location(
        context,
        map_name,
        spot,
        snap_floor=not (kind == "camera" and spot.kind == "camera"),
    )
    if kind == "camera":
        if spot.kind == "camera":
            _place_camera(obj, location, spot.angles)
            _set_camera_fov(context, obj, spot.fov)
        else:
            location = (location[0], location[1], location[2] + EYE_HEIGHT)
            _place_camera(obj, location, (0.0, spot.yaw, 0.0))
    else:
        _place_facing(obj, location, spot.yaw)
    context.view_layer.update()
    return kind, obj, location


def _set_camera_fov(context: bpy.types.Context, camera: bpy.types.Object, fov: float) -> None:
    if camera.data is None:
        return
    render = context.scene.render
    aspect = max(1, int(render.resolution_x)) / max(1, int(render.resolution_y))
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.angle = math.radians(campath_core.source_horizontal_fov(fov or 90.0, aspect))


def snap_camera(context: bpy.types.Context, map_name: str, spot: nav_core.Spot) -> bpy.types.Object:
    """Put the scene camera at a map camera's exact viewpoint, angles and FOV."""
    if spot.kind != "camera":
        raise RuntimeError(f"{spot.label} is not a map camera.")
    camera = context.scene.camera
    if camera is None:
        data = bpy.data.cameras.new("CS2 Map Camera")
        camera = bpy.data.objects.new(data.name, data)
        context.scene.collection.objects.link(camera)
        context.scene.camera = camera
    camera.data.clip_start = 0.01
    camera.data.clip_end = 100000.0
    _place_camera(camera, nav_core.blender_position(spot.origin), spot.angles)
    _set_camera_fov(context, camera, spot.fov)
    context.scene.camera = camera
    context.view_layer.update()
    return camera
