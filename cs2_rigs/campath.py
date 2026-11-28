"""Camera path files turned into a keyframed Blender camera.

The file formats and the maths live in ``core.campath``; this module only
creates the camera, samples the path at the scene's frame rate and inserts the
location, quaternion rotation and horizontal FOV keys.
"""

from __future__ import annotations

import math
from pathlib import Path

import bpy
from mathutils import Matrix

from .core import campath as campath_core

CAMERA_PATH_PROP = "cs2rig_campath"
CAMERA_PATH_SOURCE_PROP = "cs2rig_campath_source"
CAMERA_PATH_FPS_PROP = "cs2rig_campath_fps"


def scene_fps(scene: bpy.types.Scene) -> float:
    return float(scene.render.fps) / float(scene.render.fps_base or 1.0)


def scene_aspect(scene: bpy.types.Scene) -> float:
    render = scene.render
    width = max(1, int(render.resolution_x))
    height = max(1, int(render.resolution_y))
    return width / height


def camera_quaternion(axes):
    """A Blender camera rotation from the three local axes in row form."""
    x, y, z = axes
    return Matrix((x, y, z)).transposed().to_quaternion()


def camera_orientation(angles: tuple[float, float, float]):
    return camera_quaternion(campath_core.camera_axes_for_angles(angles))


def _camera_name(path: campath_core.CameraPath) -> str:
    stem = Path(path.name).stem if path.name else ""
    if path.kind == "hlae-xml":
        return f"{stem} Camera" if stem else "HLAE Camera"
    if path.kind == "hlae-bvh":
        return f"{stem} Camera" if stem else "HLAE Camera"
    return f"{stem} Camera" if stem else "SourceMVM Camera"


def import_path(
    context: bpy.types.Context,
    path: campath_core.CameraPath,
    start_frame: int = 1,
    fov: float | None = None,
) -> tuple[bpy.types.Object, int, int]:
    """Key a new camera from ``path`` at the scene's FPS. Returns (camera, first, last)."""
    scene = context.scene
    fps = scene_fps(scene)
    aspect = scene_aspect(scene)

    samples = path.resample(fps)
    if fov is not None and path.kind == "hlae-bvh":
        samples = [
            campath_core.Keyframe(sample.time, sample.position, sample.rotation, fov, sample.euler)
            for sample in samples
        ]
    if len(samples) == 1:
        samples = [samples[0], samples[0]]  # a one-key path still needs a range

    camera_data = bpy.data.cameras.new(_camera_name(path))
    camera_data.sensor_fit = "HORIZONTAL"
    camera_data.sensor_width = 36.0
    camera_data.clip_start = 0.01
    camera_data.clip_end = 100000.0
    camera = bpy.data.objects.new(camera_data.name, camera_data)
    scene.collection.objects.link(camera)

    camera.rotation_mode = "QUATERNION"
    camera[CAMERA_PATH_PROP] = path.kind
    camera[CAMERA_PATH_SOURCE_PROP] = path.source or path.name
    camera[CAMERA_PATH_FPS_PROP] = fps

    first = int(start_frame)
    last = first + len(samples) - 1
    for index, sample in enumerate(samples):
        frame = first + index
        camera.location = campath_core.blender_position(sample.position)
        camera.rotation_quaternion = camera_quaternion(campath_core.camera_axes_for_quaternion(sample.rotation))
        camera_data.angle = math.radians(campath_core.source_horizontal_fov(sample.fov, aspect))
        camera.keyframe_insert("location", frame=frame, group="Camera Path")
        camera.keyframe_insert("rotation_quaternion", frame=frame, group="Camera Path")
        # Blender 5.3 does not animate Camera.angle directly; the lens is the
        # animatable property behind it, and keeping the sensor width fixed
        # makes it an exact horizontal FOV key.
        camera_data.keyframe_insert("lens", frame=frame, group="Camera Path")

    _linear_keys(camera.animation_data.action if camera.animation_data else None)
    _linear_keys(camera_data.animation_data.action if camera_data.animation_data else None)

    scene.camera = camera
    scene.frame_start = first
    scene.frame_end = last
    return camera, first, last


def _linear_keys(action: bpy.types.Action | None) -> None:
    if action is None:
        return
    for fcurve in _action_fcurves(action):
        for point in fcurve.keyframe_points:
            point.interpolation = "LINEAR"


def _action_fcurves(action: bpy.types.Action):
    layers = getattr(action, "layers", None)
    if layers:
        slots = getattr(action, "slots", None)
        slot = slots[0] if slots else None
        if slot is not None:
            for layer in layers:
                for strip in getattr(layer, "strips", ()):
                    bag = strip.channelbag(slot, ensure=False)
                    if bag is not None:
                        return bag.fcurves
    return getattr(action, "fcurves", ())


def look_through(context: bpy.types.Context, camera: bpy.types.Object) -> None:
    """Make a camera the scene camera and look through it in the 3D view."""
    context.scene.camera = camera
    for area in context.screen.areas if context.screen else ():
        if area.type != "VIEW_3D":
            continue
        for space in area.spaces:
            if space.type == "VIEW_3D":
                space.region_3d.view_perspective = "CAMERA"
