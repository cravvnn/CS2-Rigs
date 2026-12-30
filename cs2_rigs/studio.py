"""One-click Blender studio setup: 9 curated looks, 4 Cycles+EEVEE backdrop modes,
5 camera framings with auto-DoF, live light controls, turntable modes, and user presets.
"""

from __future__ import annotations

import math

import bpy
from mathutils import Vector

from . import hdri, importer
from .core import hdri as hdri_core
from .core import studio as studio_core
from .core import targets

STUDIO_COLLECTION_NAME = "CS2 Rigs Studio"
STUDIO_COLLECTION_PROP = "cs2rig_studio"
STUDIO_VERSION_PROP = "cs2rig_studio_version"
STUDIO_VERSION = 2
STUDIO_PRESET_PROP = "cs2rig_studio_preset"
STUDIO_BACKDROP_PROP = "cs2rig_studio_backdrop"
STUDIO_BACKDROP_MODE_PROP = "cs2rig_studio_backdrop_mode"
STUDIO_BACKDROP_COLOR_PROP = "cs2rig_studio_backdrop_color"
STUDIO_FLOOR_ROUGHNESS_PROP = "cs2rig_studio_floor_roughness"
STUDIO_FLOOR_RADIUS_PROP = "cs2rig_studio_floor_radius"
STUDIO_EXPOSURE_PROP = "cs2rig_studio_exposure"
STUDIO_RIG_ROTATION_PROP = "cs2rig_studio_rig_rotation"
STUDIO_KEY_SCALE_PROP = "cs2rig_studio_key_scale"
STUDIO_FILL_SCALE_PROP = "cs2rig_studio_fill_scale"
STUDIO_RIM_SCALE_PROP = "cs2rig_studio_rim_scale"
STUDIO_FRAMING_PROP = "cs2rig_studio_framing"
STUDIO_FOCAL_PROP = "cs2rig_studio_focal"
STUDIO_DOF_ENABLED_PROP = "cs2rig_studio_dof_enabled"
STUDIO_DOF_FSTOP_PROP = "cs2rig_studio_dof_fstop"
STUDIO_TURNTABLE_MODE_PROP = "cs2rig_studio_turntable_mode"
STUDIO_TURNTABLE_CW_PROP = "cs2rig_studio_turntable_cw"
STUDIO_ROLE_PROP = "cs2rig_studio_role"
STUDIO_WORLD_PROP = "cs2rig_studio_world"
STUDIO_MAT_PROP = "cs2rig_studio_material"
STUDIO_ACTION_PROP = "cs2rig_studio_action"
PREV_CAMERA_PROP = "cs2rig_studio_prev_camera"
PREV_WORLD_PROP = "cs2rig_studio_prev_world"
PREV_FILM_TRANSPARENT_PROP = "cs2rig_studio_prev_film_transparent"
PREV_EEVEE_RAYTRACING_PROP = "cs2rig_studio_prev_eevee_raytracing"

STUDIO_WORLD_NAME = "CS2 Rigs Studio World"
STUDIO_MAT_NAME = "CS2 Studio Backdrop"
STUDIO_ACTION_NAME = "CS2 Studio Turntable"

ROLE_PIVOT = "pivot"
ROLE_LIGHTS_PIVOT = "lights_pivot"
ROLE_TARGET = "target"
ROLE_CAMERA = "camera"
ROLE_BACKDROP = "backdrop"
ROLE_FLOOR_PROBE = "floor_probe"

EYE_BONES = ("eyeball_l", "eyeball_r")
HEAD_BONE = "head_0"

_UNSET = object()


def find_studio_collection(scene: bpy.types.Scene) -> bpy.types.Collection | None:
    """Return the studio collection linked in `scene`, if present."""
    if scene is None:
        return None
    for collection in scene.collection.children_recursive:
        if collection.get(STUDIO_COLLECTION_PROP):
            return collection
    return None


def has_studio(scene: bpy.types.Scene) -> bool:
    return find_studio_collection(scene) is not None


def studio_preset(scene: bpy.types.Scene) -> str:
    collection = find_studio_collection(scene)
    if collection is None:
        return "studio"
    key = str(collection.get(STUDIO_PRESET_PROP, "studio"))
    return key if key in studio_core.PRESETS else "studio"


def studio_backdrop_mode(scene: bpy.types.Scene) -> str:
    collection = find_studio_collection(scene)
    if collection is None:
        return "bowl"
    if STUDIO_BACKDROP_MODE_PROP in collection.keys():
        return studio_core.normalize_backdrop_mode(collection.get(STUDIO_BACKDROP_MODE_PROP))
    return studio_core.normalize_backdrop_mode(bool(collection.get(STUDIO_BACKDROP_PROP, True)))


def studio_backdrop_enabled(scene: bpy.types.Scene) -> bool:
    return studio_backdrop_mode(scene) != "off"


def studio_has_custom_backdrop_color(scene: bpy.types.Scene) -> bool:
    collection = find_studio_collection(scene)
    if collection is None:
        return False
    val = collection.get(STUDIO_BACKDROP_COLOR_PROP)
    return val is not None and len(val) >= 3


def studio_backdrop_color(scene: bpy.types.Scene) -> studio_core.Vec3:
    collection = find_studio_collection(scene)
    if collection is not None:
        val = collection.get(STUDIO_BACKDROP_COLOR_PROP)
        if val is not None and len(val) >= 3:
            return (float(val[0]), float(val[1]), float(val[2]))
    return studio_core.get_preset(studio_preset(scene)).backdrop.color


def studio_floor_roughness(scene: bpy.types.Scene) -> float:
    collection = find_studio_collection(scene)
    if collection is None:
        return 0.08
    return float(collection.get(STUDIO_FLOOR_ROUGHNESS_PROP, 0.08))


def studio_exposure(scene: bpy.types.Scene) -> float:
    collection = find_studio_collection(scene)
    if collection is None:
        return 1.0
    return float(collection.get(STUDIO_EXPOSURE_PROP, 1.0))


def studio_rig_rotation(scene: bpy.types.Scene) -> float:
    collection = find_studio_collection(scene)
    if collection is None:
        return 0.0
    return float(collection.get(STUDIO_RIG_ROTATION_PROP, 0.0))


def studio_light_scales(scene: bpy.types.Scene) -> tuple[float, float, float]:
    collection = find_studio_collection(scene)
    if collection is None:
        return (1.0, 1.0, 1.0)
    return (
        float(collection.get(STUDIO_KEY_SCALE_PROP, 1.0)),
        float(collection.get(STUDIO_FILL_SCALE_PROP, 1.0)),
        float(collection.get(STUDIO_RIM_SCALE_PROP, 1.0)),
    )


def studio_framing(scene: bpy.types.Scene) -> str:
    collection = find_studio_collection(scene)
    if collection is None:
        return "full"
    key = str(collection.get(STUDIO_FRAMING_PROP, "full"))
    return key if key in studio_core.FRAMING_PRESETS else "full"


def studio_focal_length(scene: bpy.types.Scene) -> float:
    camera = find_studio_object(scene, ROLE_CAMERA)
    if camera is not None and camera.type == "CAMERA" and camera.data is not None:
        return float(camera.data.lens)
    collection = find_studio_collection(scene)
    if collection is None:
        return studio_core.DEFAULT_FOCAL_LENGTH_MM
    return float(collection.get(STUDIO_FOCAL_PROP, studio_core.DEFAULT_FOCAL_LENGTH_MM))


def studio_dof(scene: bpy.types.Scene) -> tuple[bool, float]:
    camera = find_studio_object(scene, ROLE_CAMERA)
    if camera is not None and camera.type == "CAMERA" and camera.data is not None:
        return (bool(camera.data.dof.use_dof), float(camera.data.dof.aperture_fstop))
    collection = find_studio_collection(scene)
    if collection is None:
        return (False, 2.8)
    return (
        bool(collection.get(STUDIO_DOF_ENABLED_PROP, False)),
        float(collection.get(STUDIO_DOF_FSTOP_PROP, 2.8)),
    )


def studio_turntable_mode(scene: bpy.types.Scene) -> str:
    collection = find_studio_collection(scene)
    if collection is None:
        return "camera"
    mode = str(collection.get(STUDIO_TURNTABLE_MODE_PROP, "camera"))
    return mode if mode in studio_core.TURNTABLE_MODES else "camera"


def studio_turntable_clockwise(scene: bpy.types.Scene) -> bool:
    collection = find_studio_collection(scene)
    if collection is None:
        return False
    return bool(collection.get(STUDIO_TURNTABLE_CW_PROP, False))


def _studio_objects(scene: bpy.types.Scene) -> list[bpy.types.Object]:
    """Every object belonging to the studio in `scene`."""
    collection = find_studio_collection(scene)
    seen: set[int] = set()
    found: list[bpy.types.Object] = []
    sources = list(collection.all_objects) if collection is not None else []
    sources.extend(obj for obj in scene.objects if STUDIO_ROLE_PROP in obj.keys())
    for obj in sources:
        ptr = obj.as_pointer()
        if ptr not in seen:
            seen.add(ptr)
            found.append(obj)
    return found


def find_studio_object(scene: bpy.types.Scene, role: str) -> bpy.types.Object | None:
    if scene is None:
        return None
    return next((obj for obj in _studio_objects(scene) if obj.get(STUDIO_ROLE_PROP) == role), None)


def is_studio_object(obj: bpy.types.Object | None) -> bool:
    if obj is None:
        return False
    if STUDIO_ROLE_PROP in obj.keys():
        return True
    return any(col.get(STUDIO_COLLECTION_PROP) for col in obj.users_collection)


def _action_fcurves(action: bpy.types.Action, slot=None):
    """Return the F-curves collection for `action` across Blender 4.x and 5.x slotted actions."""
    layers = getattr(action, "layers", None)
    if layers:
        target_slot = slot
        if target_slot is None:
            slots = getattr(action, "slots", None)
            target_slot = slots[0] if slots else None
        if target_slot is not None:
            for layer in layers:
                for strip in getattr(layer, "strips", ()):
                    bag = strip.channelbag(target_slot, ensure=False)
                    if bag is not None:
                        return bag.fcurves
    return getattr(action, "fcurves", ())


def _obj_has_studio_action(obj: bpy.types.Object | None) -> bool:
    if obj is None or obj.animation_data is None or obj.animation_data.action is None:
        return False
    return bool(obj.animation_data.action.get(STUDIO_ACTION_PROP))


def has_turntable(scene: bpy.types.Scene) -> bool:
    return _obj_has_studio_action(find_studio_object(scene, ROLE_PIVOT)) or _obj_has_studio_action(
        find_studio_object(scene, ROLE_LIGHTS_PIVOT)
    )


def _visible_meshes(roots: list[bpy.types.Object]) -> list[bpy.types.Object]:
    seen: set[int] = set()
    meshes: list[bpy.types.Object] = []
    for root in roots:
        for obj in (root, *root.children_recursive):
            ptr = obj.as_pointer()
            if ptr in seen or is_studio_object(obj):
                continue
            seen.add(ptr)
            if obj.type == "MESH" and not obj.hide_render and not obj.hide_viewport and not obj.hide_get():
                meshes.append(obj)
    return meshes


def _subject_selection(context: bpy.types.Context) -> tuple[list[bpy.types.Object], bpy.types.Object | None]:
    """Choose which objects to frame: active agent, else selected non-studio objects, else sole agent, else scene meshes."""
    active = context.active_object
    active_agent = targets.agent_above(active) if active is not None and not is_studio_object(active) else None
    if active_agent is not None:
        return _visible_meshes([active_agent]), active_agent

    selected = [obj for obj in context.selected_objects if not is_studio_object(obj)]
    if selected:
        selected_agent = next((targets.agent_above(obj) for obj in selected if targets.agent_above(obj) is not None), None)
        if selected_agent is not None:
            return _visible_meshes([selected_agent]), selected_agent
        meshes = _visible_meshes(selected)
        return (meshes if meshes else selected), None

    sole_agent = importer.find_agent_armature(context)
    if sole_agent is not None:
        return _visible_meshes([sole_agent]), sole_agent

    scene_meshes = [
        obj
        for obj in context.scene.objects
        if obj.type == "MESH" and not is_studio_object(obj) and not obj.hide_render and not obj.hide_viewport and not obj.hide_get()
    ]
    return scene_meshes, None


def _agent_forward(armature: bpy.types.Object) -> studio_core.Vec3:
    """Detect which way the agent faces on the XY ground plane."""
    mw = armature.matrix_world
    head = armature.pose.bones.get(HEAD_BONE)
    eye_l = armature.pose.bones.get(EYE_BONES[0])
    eye_r = armature.pose.bones.get(EYE_BONES[1])
    if head is not None and eye_l is not None and eye_r is not None:
        eyes_mid = 0.5 * ((mw @ eye_l.head) + (mw @ eye_r.head))
        head_pos = mw @ head.head
        fwd = eyes_mid - head_pos
        if fwd.xy.length > 1e-4:
            return studio_core.normalize_forward_xy((fwd.x, fwd.y, 0.0))
    local_front = mw.to_3x3() @ Vector(studio_core.DEFAULT_FORWARD)
    return studio_core.normalize_forward_xy((local_front.x, local_front.y, 0.0))


def subject_bounds_and_forward(context: bpy.types.Context) -> tuple[studio_core.Bounds, studio_core.Vec3]:
    """Evaluated world-space bounding box and front direction for the current subject."""
    objects, agent = _subject_selection(context)
    depsgraph = context.evaluated_depsgraph_get()
    depsgraph.update()
    points: list[studio_core.Vec3] = []
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mw = evaluated.matrix_world
        for corner in evaluated.bound_box:
            world_pt = mw @ Vector(corner)
            points.append((world_pt.x, world_pt.y, world_pt.z))
    bounds = studio_core.compute_bounds(points)
    forward = _agent_forward(agent) if agent is not None else studio_core.DEFAULT_FORWARD
    return bounds, forward


def _ensure_collection(scene: bpy.types.Scene) -> tuple[bpy.types.Collection, bool]:
    existing = find_studio_collection(scene)
    if existing is not None:
        existing[STUDIO_VERSION_PROP] = STUDIO_VERSION
        return existing, False
    collection = bpy.data.collections.new(STUDIO_COLLECTION_NAME)
    collection[STUDIO_COLLECTION_PROP] = True
    collection[STUDIO_VERSION_PROP] = STUDIO_VERSION
    scene.collection.children.link(collection)
    return collection, True


def _link_only(collection: bpy.types.Collection, obj: bpy.types.Object) -> None:
    for other in list(obj.users_collection):
        if other != collection:
            other.objects.unlink(obj)
    if obj.name not in collection.objects:
        collection.objects.link(obj)


def _set_track_to(obj: bpy.types.Object, target: bpy.types.Object) -> None:
    existing = next((c for c in obj.constraints if c.type == "TRACK_TO" and c.name == "CS2 Studio Aim"), None)
    constraint = existing or obj.constraints.new("TRACK_TO")
    constraint.name = "CS2 Studio Aim"
    constraint.target = target
    constraint.track_axis = "TRACK_NEGATIVE_Z"
    constraint.up_axis = "UP_Y"


def _ensure_node_tree(datablock) -> bpy.types.NodeTree | None:
    tree = datablock.node_tree
    if tree is None:
        try:
            datablock.use_nodes = True
        except AttributeError:
            pass
        tree = datablock.node_tree
    return tree


def _ensure_world(preset: studio_core.LightingPreset) -> bpy.types.World:
    """Build or update the studio world with a clean solid backdrop for camera/diffuse rays
    and a procedural 360-degree softbox reflection dome for glossy/transmission rays.
    """
    world = next((w for w in bpy.data.worlds if w.get(STUDIO_WORLD_PROP)), None)
    if world is None:
        world = bpy.data.worlds.new(STUDIO_WORLD_NAME)
        world[STUDIO_WORLD_PROP] = True
    world.color = preset.world.color
    tree = _ensure_node_tree(world)
    if tree is None:
        return world

    tree.nodes.clear()
    nodes = tree.nodes
    links = tree.links
    dome = preset.world.reflection

    out = nodes.new("ShaderNodeOutputWorld")
    out.location = (620, 0)

    mix_shader = nodes.new("ShaderNodeMixShader")
    mix_shader.name = "CS2 Studio Ray Mix"
    mix_shader.location = (400, 0)

    light_path = nodes.new("ShaderNodeLightPath")
    light_path.name = "CS2 Studio Light Path"
    light_path.location = (0, 280)

    # Route glossy and transmission rays to the procedural studio softbox dome,
    # while camera and diffuse rays keep the exact preset backdrop color & mood.
    spec_ray = nodes.new("ShaderNodeMath")
    spec_ray.operation = "MAXIMUM"
    spec_ray.use_clamp = True
    spec_ray.location = (200, 240)
    links.new(light_path.outputs["Is Glossy Ray"], spec_ray.inputs[0])
    links.new(light_path.outputs["Is Transmission Ray"], spec_ray.inputs[1])

    cam_bg = nodes.new("ShaderNodeBackground")
    cam_bg.name = "CS2 Studio Camera Background"
    cam_bg.location = (180, 40)
    cam_bg.inputs["Color"].default_value = (*preset.world.color, 1.0)
    cam_bg.inputs["Strength"].default_value = preset.world.strength

    # Procedural 360-degree studio softbox dome (zero external texture dependencies).
    tex_coord = nodes.new("ShaderNodeTexCoord")
    tex_coord.location = (-960, -220)

    sep = nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-760, -220)
    links.new(tex_coord.outputs["Generated"], sep.inputs["Vector"])

    # Vertical dome gradient: dark floor -> bright horizon band -> contrast gap -> overhead softbox.
    z_map = nodes.new("ShaderNodeMapRange")
    z_map.clamp = True
    z_map.inputs["From Min"].default_value = -1.0
    z_map.inputs["From Max"].default_value = 1.0
    z_map.inputs["To Min"].default_value = 0.0
    z_map.inputs["To Max"].default_value = 1.0
    z_map.location = (-560, -80)
    links.new(sep.outputs["Z"], z_map.inputs["Value"])

    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.name = "CS2 Studio Dome Elevation"
    ramp.location = (-340, -60)
    cr = ramp.color_ramp
    cr.interpolation = "B_SPLINE"
    dome_peak = max(1.0, max(dome.overhead_color), max(dome.horizon_color), max(dome.base_color))
    base_hi = tuple(min(dome_peak, c * 1.6) for c in dome.base_color)
    cr.elements[0].position = 0.0
    cr.elements[0].color = (*(c / dome_peak for c in dome.base_color), 1.0)
    cr.elements[1].position = 0.88
    cr.elements[1].color = (*(c / dome_peak for c in dome.overhead_color), 1.0)
    e1 = cr.elements.new(0.36)
    e1.color = (*(c / dome_peak for c in base_hi), 1.0)
    e2 = cr.elements.new(0.50)
    e2.color = (*(c / dome_peak for c in dome.horizon_color), 1.0)
    e3 = cr.elements.new(0.67)
    e3.color = (*(c / dome_peak for c in base_hi), 1.0)
    links.new(z_map.outputs["Result"], ramp.inputs["Fac"])

    ramp_hdr = nodes.new("ShaderNodeVectorMath")
    ramp_hdr.operation = "SCALE"
    ramp_hdr.inputs["Scale"].default_value = dome_peak
    ramp_hdr.location = (-160, -60)
    links.new(ramp.outputs["Color"], ramp_hdr.inputs[0])

    # Elevation window for side/front softbox panels.
    z_shift = nodes.new("ShaderNodeMath")
    z_shift.operation = "SUBTRACT"
    z_shift.inputs[1].default_value = 0.12
    z_shift.location = (-560, -320)
    links.new(sep.outputs["Z"], z_shift.inputs[0])

    z_abs = nodes.new("ShaderNodeMath")
    z_abs.operation = "ABSOLUTE"
    z_abs.location = (-400, -320)
    links.new(z_shift.outputs["Value"], z_abs.inputs[0])

    panel_elev = nodes.new("ShaderNodeMapRange")
    panel_elev.clamp = True
    panel_elev.interpolation_type = "SMOOTHSTEP"
    panel_elev.inputs["From Min"].default_value = 0.32
    panel_elev.inputs["From Max"].default_value = 0.82
    panel_elev.inputs["To Min"].default_value = 1.0
    panel_elev.inputs["To Max"].default_value = 0.0
    panel_elev.location = (-240, -320)
    links.new(z_abs.outputs["Value"], panel_elev.inputs["Value"])

    # Warm key softbox panel (+X / -Y diagonal).
    warm_dot = nodes.new("ShaderNodeMath")
    warm_dot.operation = "SUBTRACT"
    warm_dot.location = (-560, -520)
    links.new(sep.outputs["X"], warm_dot.inputs[0])
    links.new(sep.outputs["Y"], warm_dot.inputs[1])

    warm_band = nodes.new("ShaderNodeMapRange")
    warm_band.clamp = True
    warm_band.interpolation_type = "SMOOTHSTEP"
    warm_band.inputs["From Min"].default_value = 0.25
    warm_band.inputs["From Max"].default_value = 1.15
    warm_band.inputs["To Min"].default_value = 0.0
    warm_band.inputs["To Max"].default_value = 1.0
    warm_band.location = (-380, -520)
    links.new(warm_dot.outputs["Value"], warm_band.inputs["Value"])

    warm_mask = nodes.new("ShaderNodeMath")
    warm_mask.operation = "MULTIPLY"
    warm_mask.use_clamp = True
    warm_mask.location = (-180, -520)
    links.new(warm_band.outputs["Result"], warm_mask.inputs[0])
    links.new(panel_elev.outputs["Result"], warm_mask.inputs[1])

    # Cool fill/rim softbox panel (-X / +Y opposite diagonal).
    cool_band = nodes.new("ShaderNodeMapRange")
    cool_band.clamp = True
    cool_band.interpolation_type = "SMOOTHSTEP"
    cool_band.inputs["From Min"].default_value = -0.25
    cool_band.inputs["From Max"].default_value = -1.15
    cool_band.inputs["To Min"].default_value = 0.0
    cool_band.inputs["To Max"].default_value = 1.0
    cool_band.location = (-380, -720)
    links.new(warm_dot.outputs["Value"], cool_band.inputs["Value"])

    cool_mask = nodes.new("ShaderNodeMath")
    cool_mask.operation = "MULTIPLY"
    cool_mask.use_clamp = True
    cool_mask.location = (-180, -720)
    links.new(cool_band.outputs["Result"], cool_mask.inputs[0])
    links.new(panel_elev.outputs["Result"], cool_mask.inputs[1])

    mix_warm = nodes.new("ShaderNodeMix")
    mix_warm.data_type = "RGBA"
    mix_warm.blend_type = "MIX"
    mix_warm.location = (-40, -140)
    mix_warm.inputs["B"].default_value = (*dome.warm_panel_color, 1.0)
    links.new(warm_mask.outputs["Value"], mix_warm.inputs["Factor"])
    links.new(ramp_hdr.outputs["Vector"], mix_warm.inputs["A"])

    mix_cool = nodes.new("ShaderNodeMix")
    mix_cool.data_type = "RGBA"
    mix_cool.blend_type = "MIX"
    mix_cool.location = (120, -240)
    mix_cool.inputs["B"].default_value = (*dome.cool_panel_color, 1.0)
    links.new(cool_mask.outputs["Value"], mix_cool.inputs["Factor"])
    links.new(mix_warm.outputs["Result"], mix_cool.inputs["A"])

    refl_bg = nodes.new("ShaderNodeBackground")
    refl_bg.name = "CS2 Studio Reflection Dome"
    refl_bg.location = (220, -180)
    refl_bg.inputs["Strength"].default_value = dome.strength
    links.new(mix_cool.outputs["Result"], refl_bg.inputs["Color"])

    links.new(spec_ray.outputs["Value"], mix_shader.inputs["Fac"])
    links.new(cam_bg.outputs["Background"], mix_shader.inputs[1])
    links.new(refl_bg.outputs["Background"], mix_shader.inputs[2])
    links.new(mix_shader.outputs["Shader"], out.inputs["Surface"])
    return world


def _estimate_floor_irradiance_and_scale(
    scene: bpy.types.Scene,
    center_floor: tuple[float, float, float],
) -> tuple[float, float]:
    """Analytical unshadowed white-Diffuse ShaderToRGB luminance at center_floor and effective light distance."""
    fx, fy, fz = center_floor
    total = 0.0
    weighted_d = 0.0
    weight_sum = 0.0
    for obj in scene.objects:
        if obj.type != "LIGHT" or obj.hide_render or obj.data is None:
            continue
        ldata = obj.data
        c = ldata.color
        clum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        if ldata.type == "SUN":
            z_dir = obj.matrix_world.to_3x3().normalized() @ Vector((0.0, 0.0, 1.0))
            cos_th = max(0.0, float(z_dir.z))
            total += ldata.energy * clum * cos_th / math.pi
        else:
            lp = obj.matrix_world.translation
            to_light = Vector((lp.x - fx, lp.y - fy, lp.z - fz))
            d2 = to_light.length_squared
            if d2 < 1e-6:
                continue
            d = math.sqrt(d2)
            cos_surf = max(0.0, to_light.z / d)
            if ldata.type == "AREA":
                emit_dir = (obj.matrix_world.to_3x3().normalized() @ Vector((0.0, 0.0, -1.0))).normalized()
                to_floor = (-to_light) / d
                cos_light = max(0.0, float(emit_dir.dot(to_floor)))
                contrib = (ldata.energy * clum * cos_surf * cos_light) / (math.pi * math.pi * d2)
            else:
                contrib = (ldata.energy * clum * cos_surf) / (4.0 * math.pi * math.pi * d2)
            total += contrib
            weighted_d += contrib * d
            weight_sum += contrib
    world = scene.world
    if world is not None:
        if world.get(STUDIO_WORLD_PROP):
            preset = studio_core.get_preset(studio_preset(scene))
            wc = preset.world.color
            total += (0.2126 * wc[0] + 0.7152 * wc[1] + 0.0722 * wc[2]) * preset.world.strength
        elif hdri.has_hdri(scene):
            total += 0.35 * hdri.strength(scene)
        else:
            wc = world.color
            total += (0.2126 * wc[0] + 0.7152 * wc[1] + 0.0722 * wc[2]) * 0.5
    d0 = (weighted_d / weight_sum) if weight_sum > 1e-6 else 3.0
    return max(0.05, total), max(0.5, d0)


def _sync_floor_probe(
    scene: bpy.types.Scene,
    collection: bpy.types.Collection,
    backdrop: bpy.types.Object,
    mode: str,
    floor_radius: float,
) -> None:
    """Maintain a PLANE Light Probe over the reflective floor for crisp EEVEE 5.3 planar reflections."""
    probe_obj = find_studio_object(scene, ROLE_FLOOR_PROBE)
    if mode != "reflective":
        if probe_obj is not None:
            probe_data = probe_obj.data
            bpy.data.objects.remove(probe_obj, do_unlink=True)
            if probe_data is not None and probe_data.users == 0:
                bpy.data.lightprobes.remove(probe_data)
        return
    if probe_obj is None or probe_obj.type != "LIGHT_PROBE":
        probe_data = bpy.data.lightprobes.new("CS2 Studio Floor Probe", "PLANE")
        probe_obj = bpy.data.objects.new("CS2 Studio Floor Probe", probe_data)
        probe_obj[STUDIO_ROLE_PROP] = ROLE_FLOOR_PROBE
    _link_only(collection, probe_obj)
    if hasattr(probe_obj.data, "influence_distance"):
        probe_obj.data.influence_distance = 0.25
    probe_obj.location = (backdrop.location.x, backdrop.location.y, backdrop.location.z + 0.002)
    probe_obj.rotation_euler = (0.0, 0.0, 0.0)
    span_xy = max(0.5, float(floor_radius) * 0.75)
    probe_obj.scale = (span_xy, span_xy, 1.0)


def _ensure_backdrop_material(
    preset: studio_core.LightingPreset,
    mode: str,
    *,
    color_override: studio_core.Vec3 | None = None,
    floor_roughness: float = 0.08,
    floor_radius: float = 5.0,
    lit_ref: float = 1.0,
    light_distance: float = 3.0,
    subject_span: float = 1.85,
) -> bpy.types.Material:
    """Build or update the studio backdrop material for Cycles AND Blender 5.x EEVEE parity."""
    mat = next((m for m in bpy.data.materials if m.get(STUDIO_MAT_PROP)), None)
    if mat is None:
        mat = bpy.data.materials.new(STUDIO_MAT_NAME)
        mat[STUDIO_MAT_PROP] = True

    tree = _ensure_node_tree(mat)
    if tree is None:
        return mat
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    base_color = color_override if color_override is not None else preset.backdrop.color

    if mode == "shadow_catcher":
        # Dual-target outputs: native Cycles shadow catcher + analytical falloff-compensated EEVEE shadow catcher.
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "BLENDED"

        # Cycles branch (native is_shadow_catcher on object).
        cyc_bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        cyc_bsdf.name = "CS2 Shadow Catcher Cycles BSDF"
        cyc_bsdf.location = (-200.0, 220.0)
        cyc_bsdf.inputs["Base Color"].default_value = (0.5, 0.5, 0.5, 1.0)
        cyc_bsdf.inputs["Roughness"].default_value = 0.90
        if "Specular IOR Level" in cyc_bsdf.inputs:
            cyc_bsdf.inputs["Specular IOR Level"].default_value = 0.0

        cyc_out = nodes.new("ShaderNodeOutputMaterial")
        cyc_out.name = "CS2 Shadow Catcher Cycles Output"
        cyc_out.target = "CYCLES"
        cyc_out.location = (180.0, 220.0)
        links.new(cyc_bsdf.outputs["BSDF"], cyc_out.inputs["Surface"])

        # EEVEE branch: falloff-compensated normalized irradiance + Contact AO + subject-span fade.
        sc_coord = nodes.new("ShaderNodeTexCoord")
        sc_coord.location = (-1160.0, -320.0)
        sc_sep = nodes.new("ShaderNodeSeparateXYZ")
        sc_sep.location = (-980.0, -320.0)
        links.new(sc_coord.outputs["Object"], sc_sep.inputs["Vector"])
        sc_comb = nodes.new("ShaderNodeCombineXYZ")
        sc_comb.location = (-800.0, -320.0)
        links.new(sc_sep.outputs["X"], sc_comb.inputs["X"])
        links.new(sc_sep.outputs["Y"], sc_comb.inputs["Y"])
        sc_comb.inputs["Z"].default_value = 0.0
        sc_len = nodes.new("ShaderNodeVectorMath")
        sc_len.operation = "LENGTH"
        sc_len.location = (-620.0, -320.0)
        links.new(sc_comb.outputs["Vector"], sc_len.inputs[0])

        r_div = nodes.new("ShaderNodeMath")
        r_div.operation = "DIVIDE"
        r_div.inputs[1].default_value = max(0.5, float(light_distance))
        r_div.location = (-440.0, -240.0)
        links.new(sc_len.outputs["Value"], r_div.inputs[0])

        r_sq = nodes.new("ShaderNodeMath")
        r_sq.operation = "MULTIPLY"
        r_sq.location = (-280.0, -240.0)
        links.new(r_div.outputs["Value"], r_sq.inputs[0])
        links.new(r_div.outputs["Value"], r_sq.inputs[1])

        one_plus = nodes.new("ShaderNodeMath")
        one_plus.operation = "ADD"
        one_plus.inputs[1].default_value = 1.0
        one_plus.location = (-120.0, -240.0)
        links.new(r_sq.outputs["Value"], one_plus.inputs[0])

        falloff_comp = nodes.new("ShaderNodeMath")
        falloff_comp.operation = "POWER"
        falloff_comp.inputs[1].default_value = 1.35
        falloff_comp.location = (40.0, -240.0)
        links.new(one_plus.outputs["Value"], falloff_comp.inputs[0])

        eevee_diff = nodes.new("ShaderNodeBsdfDiffuse")
        eevee_diff.name = "CS2 Shadow Catcher EEVEE Probe"
        eevee_diff.location = (-560.0, -40.0)
        eevee_diff.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)

        to_rgb = nodes.new("ShaderNodeShaderToRGB")
        to_rgb.name = "CS2 Shadow Catcher ShaderToRGB"
        to_rgb.location = (-360.0, -40.0)
        links.new(eevee_diff.outputs["BSDF"], to_rgb.inputs["Shader"])

        bw = nodes.new("ShaderNodeRGBToBW")
        bw.location = (-160.0, -40.0)
        links.new(to_rgb.outputs["Color"], bw.inputs["Color"])

        comp_lum = nodes.new("ShaderNodeMath")
        comp_lum.operation = "MULTIPLY"
        comp_lum.location = (180.0, -80.0)
        links.new(bw.outputs["Val"], comp_lum.inputs[0])
        links.new(falloff_comp.outputs["Value"], comp_lum.inputs[1])

        ref_lum = max(0.05, float(lit_ref))
        norm_map = nodes.new("ShaderNodeMapRange")
        norm_map.name = "CS2 Shadow Catcher Ramp"
        norm_map.clamp = True
        norm_map.interpolation_type = "SMOOTHSTEP"
        norm_map.inputs["From Min"].default_value = ref_lum * 0.05
        norm_map.inputs["From Max"].default_value = ref_lum * 0.84
        norm_map.inputs["To Min"].default_value = 0.12
        norm_map.inputs["To Max"].default_value = 1.0
        norm_map.location = (340.0, -80.0)
        links.new(comp_lum.outputs["Value"], norm_map.inputs["Value"])

        span_val = max(0.4, float(subject_span))
        ao = nodes.new("ShaderNodeAmbientOcclusion")
        ao.samples = 16
        ao.inputs["Distance"].default_value = max(0.25, span_val * 0.22)
        ao.location = (180.0, -340.0)
        ao_map = nodes.new("ShaderNodeMapRange")
        ao_map.clamp = True
        ao_map.interpolation_type = "SMOOTHSTEP"
        ao_map.inputs["From Min"].default_value = 0.10
        ao_map.inputs["From Max"].default_value = 0.90
        ao_map.inputs["To Min"].default_value = 0.22
        ao_map.inputs["To Max"].default_value = 1.0
        ao_map.location = (340.0, -340.0)
        links.new(ao.outputs["AO"], ao_map.inputs["Value"])

        comb_tr = nodes.new("ShaderNodeMath")
        comb_tr.operation = "MULTIPLY"
        comb_tr.use_clamp = True
        comb_tr.location = (520.0, -160.0)
        links.new(norm_map.outputs["Result"], comb_tr.inputs[0])
        links.new(ao_map.outputs["Result"], comb_tr.inputs[1])

        sc_fade = nodes.new("ShaderNodeMapRange")
        sc_fade.clamp = True
        sc_fade.interpolation_type = "SMOOTHSTEP"
        sc_fade.inputs["From Min"].default_value = span_val * 0.85
        sc_fade.inputs["From Max"].default_value = span_val * 1.75
        sc_fade.inputs["To Min"].default_value = 0.0
        sc_fade.inputs["To Max"].default_value = 1.0
        sc_fade.location = (340.0, -560.0)
        links.new(sc_len.outputs["Value"], sc_fade.inputs["Value"])

        sc_fac = nodes.new("ShaderNodeMath")
        sc_fac.operation = "MAXIMUM"
        sc_fac.use_clamp = True
        sc_fac.location = (680.0, -240.0)
        links.new(comb_tr.outputs["Value"], sc_fac.inputs[0])
        links.new(sc_fade.outputs["Result"], sc_fac.inputs[1])

        shadow_bsdf = nodes.new("ShaderNodeBsdfDiffuse")
        shadow_bsdf.name = "CS2 Shadow Catcher Black"
        shadow_bsdf.location = (680.0, -440.0)
        shadow_bsdf.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)

        transp_bsdf = nodes.new("ShaderNodeBsdfTransparent")
        transp_bsdf.name = "CS2 Shadow Catcher Transparent"
        transp_bsdf.location = (680.0, -560.0)

        mix = nodes.new("ShaderNodeMixShader")
        mix.name = "CS2 Shadow Catcher EEVEE Mix"
        mix.location = (880.0, -300.0)
        links.new(sc_fac.outputs["Value"], mix.inputs["Fac"])
        links.new(shadow_bsdf.outputs["BSDF"], mix.inputs[1])
        links.new(transp_bsdf.outputs["BSDF"], mix.inputs[2])

        eevee_out = nodes.new("ShaderNodeOutputMaterial")
        eevee_out.name = "CS2 Shadow Catcher EEVEE Output"
        eevee_out.target = "EEVEE"
        eevee_out.location = (1080.0, -300.0)
        links.new(mix.outputs["Shader"], eevee_out.inputs["Surface"])
        return mat

    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "DITHERED"

    if mode == "reflective":
        # Two-BSDF MixShader: sleek glossy floor fading smoothly into matte cove/wall with zero mid-roughness ring.
        tex_coord = nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-920.0, 80.0)
        sep = nodes.new("ShaderNodeSeparateXYZ")
        sep.location = (-740.0, 80.0)
        links.new(tex_coord.outputs["Object"], sep.inputs["Vector"])
        comb = nodes.new("ShaderNodeCombineXYZ")
        comb.location = (-560.0, 80.0)
        links.new(sep.outputs["X"], comb.inputs["X"])
        links.new(sep.outputs["Y"], comb.inputs["Y"])
        comb.inputs["Z"].default_value = 0.0
        dist = nodes.new("ShaderNodeVectorMath")
        dist.operation = "LENGTH"
        dist.location = (-380.0, 80.0)
        links.new(comb.outputs["Vector"], dist.inputs[0])

        r_floor = max(0.5, float(floor_radius))
        mask = nodes.new("ShaderNodeMapRange")
        mask.name = "CS2 Studio Reflective Mask"
        mask.clamp = True
        mask.interpolation_type = "SMOOTHSTEP"
        mask.inputs["From Min"].default_value = r_floor * 0.20
        mask.inputs["From Max"].default_value = r_floor * 0.65
        mask.inputs["To Min"].default_value = 0.0
        mask.inputs["To Max"].default_value = 1.0
        mask.location = (-180.0, 80.0)
        links.new(dist.outputs["Value"], mask.inputs["Value"])

        geom = nodes.new("ShaderNodeNewGeometry")
        geom.location = (-560.0, -180.0)
        n_sep = nodes.new("ShaderNodeSeparateXYZ")
        n_sep.location = (-380.0, -180.0)
        links.new(geom.outputs["Normal"], n_sep.inputs["Vector"])
        flat_mask = nodes.new("ShaderNodeMapRange")
        flat_mask.clamp = True
        flat_mask.interpolation_type = "SMOOTHSTEP"
        flat_mask.inputs["From Min"].default_value = 0.96
        flat_mask.inputs["From Max"].default_value = 0.995
        flat_mask.inputs["To Min"].default_value = 1.0
        flat_mask.inputs["To Max"].default_value = 0.0
        flat_mask.location = (-180.0, -180.0)
        links.new(n_sep.outputs["Z"], flat_mask.inputs["Value"])

        matte_fac = nodes.new("ShaderNodeMath")
        matte_fac.operation = "MAXIMUM"
        matte_fac.use_clamp = True
        matte_fac.location = (20.0, 0.0)
        links.new(mask.outputs["Result"], matte_fac.inputs[0])
        links.new(flat_mask.outputs["Result"], matte_fac.inputs[1])

        floor_col = tuple(max(0.0, c * 0.55) for c in base_color)
        rough_val = max(0.0, min(1.0, float(floor_roughness)))

        glossy_bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        glossy_bsdf.name = "CS2 Studio Reflective Floor BSDF"
        glossy_bsdf.location = (200.0, 220.0)
        glossy_bsdf.inputs["Base Color"].default_value = (*floor_col, 1.0)
        glossy_bsdf.inputs["Roughness"].default_value = rough_val
        if "Specular IOR Level" in glossy_bsdf.inputs:
            glossy_bsdf.inputs["Specular IOR Level"].default_value = 1.0
        if "Coat Weight" in glossy_bsdf.inputs:
            glossy_bsdf.inputs["Coat Weight"].default_value = 0.65
        if "Coat Roughness" in glossy_bsdf.inputs:
            glossy_bsdf.inputs["Coat Roughness"].default_value = rough_val
        if "Coat IOR" in glossy_bsdf.inputs:
            glossy_bsdf.inputs["Coat IOR"].default_value = 1.85

        matte_bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        matte_bsdf.name = "CS2 Studio Reflective Wall BSDF"
        matte_bsdf.location = (200.0, -180.0)
        matte_bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
        matte_bsdf.inputs["Roughness"].default_value = preset.backdrop.roughness
        if "Specular IOR Level" in matte_bsdf.inputs:
            matte_bsdf.inputs["Specular IOR Level"].default_value = preset.backdrop.specular

        mix_sh = nodes.new("ShaderNodeMixShader")
        mix_sh.name = "CS2 Studio Reflective Mix"
        mix_sh.location = (480.0, 40.0)
        links.new(matte_fac.outputs["Value"], mix_sh.inputs["Fac"])
        links.new(glossy_bsdf.outputs["BSDF"], mix_sh.inputs[1])
        links.new(matte_bsdf.outputs["BSDF"], mix_sh.inputs[2])

        out = nodes.new("ShaderNodeOutputMaterial")
        out.location = (680.0, 40.0)
        links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])
        return mat

    # Standard matte studio bowl.
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (0.0, 0.0)
    bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
    bsdf.inputs["Roughness"].default_value = preset.backdrop.roughness
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = preset.backdrop.specular
    out = nodes.new("ShaderNodeOutputMaterial")
    out.location = (300.0, 0.0)
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _build_backdrop_mesh(mesh: bpy.types.Mesh, spec: studio_core.CycloramaSpec, mode: str) -> None:
    if mode == "shadow_catcher":
        vertices, faces = studio_core.flat_floor_mesh_data(spec.floor_radius * 1.25, segments=spec.radial_segments)
    else:
        vertices, faces = studio_core.cyclorama_mesh_data(spec)
    mesh.clear_geometry()
    mesh.from_pydata(vertices, [], faces)
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update()


def _aspect_ratio(scene: bpy.types.Scene) -> float:
    render = scene.render
    width = max(1.0, render.resolution_x * render.pixel_aspect_x)
    height = max(1.0, render.resolution_y * render.pixel_aspect_y)
    return width / height


def _parent_local_position(world_pos: studio_core.Vec3, pivot_pos: studio_core.Vec3) -> tuple[float, float, float]:
    return (world_pos[0] - pivot_pos[0], world_pos[1] - pivot_pos[1], world_pos[2] - pivot_pos[2])


def _sync_film_transparent(scene: bpy.types.Scene, collection: bpy.types.Collection, mode: str) -> None:
    """Sync transparent film across Studio shadow_catcher and standalone HDRI transparent mode."""
    if PREV_FILM_TRANSPARENT_PROP in collection.keys():
        del collection[PREV_FILM_TRANSPARENT_PROP]
    hdri.sync_film_transparent(scene, studio_shadow_catcher=(mode == "shadow_catcher"))


def _sync_eevee_raytracing(
    scene: bpy.types.Scene,
    collection: bpy.types.Collection | None,
    mode: str,
) -> None:
    """Enable EEVEE raytracing while Reflective Floor is active, restoring the user's setting after."""
    eevee = getattr(scene, "eevee", None)
    if eevee is None or not hasattr(eevee, "use_raytracing"):
        return
    if mode == "reflective":
        if collection is not None and PREV_EEVEE_RAYTRACING_PROP not in collection.keys():
            collection[PREV_EEVEE_RAYTRACING_PROP] = bool(eevee.use_raytracing)
        if not eevee.use_raytracing:
            eevee.use_raytracing = True
        rto = getattr(eevee, "ray_tracing_options", None)
        if rto is not None and hasattr(rto, "trace_max_roughness") and rto.trace_max_roughness < 0.5:
            rto.trace_max_roughness = 0.5
    elif collection is not None and PREV_EEVEE_RAYTRACING_PROP in collection.keys():
        eevee.use_raytracing = bool(collection[PREV_EEVEE_RAYTRACING_PROP])
        del collection[PREV_EEVEE_RAYTRACING_PROP]


def _configure_backdrop_object(
    scene: bpy.types.Scene,
    collection: bpy.types.Collection,
    backdrop: bpy.types.Object,
    preset: studio_core.LightingPreset,
    mode: str,
    cyc_spec: studio_core.CycloramaSpec,
    *,
    rebuild_mesh: bool = True,
    subject_span: float = 1.85,
) -> None:
    if rebuild_mesh:
        _build_backdrop_mesh(backdrop.data, cyc_spec, mode)
        backdrop.location = (cyc_spec.center_xy[0], cyc_spec.center_xy[1], cyc_spec.floor_z)
        backdrop.rotation_euler = (0.0, 0.0, 0.0)
        backdrop.scale = (1.0, 1.0, 1.0)
        collection[STUDIO_FLOOR_RADIUS_PROP] = float(cyc_spec.floor_radius)

    floor_radius = float(collection.get(STUDIO_FLOOR_RADIUS_PROP, cyc_spec.floor_radius))
    color_override = studio_backdrop_color(scene) if studio_has_custom_backdrop_color(scene) else None
    roughness = studio_floor_roughness(scene)
    lit_ref, light_dist = (1.0, 3.0)
    if mode == "shadow_catcher":
        lit_ref, light_dist = _estimate_floor_irradiance_and_scale(
            scene,
            (float(backdrop.location.x), float(backdrop.location.y), float(backdrop.location.z)),
        )
    mat = _ensure_backdrop_material(
        preset,
        mode,
        color_override=color_override,
        floor_roughness=roughness,
        floor_radius=floor_radius,
        lit_ref=lit_ref,
        light_distance=light_dist,
        subject_span=subject_span,
    )
    if backdrop.data.materials:
        backdrop.data.materials[0] = mat
    else:
        backdrop.data.materials.append(mat)

    visible = mode != "off"
    backdrop.hide_viewport = not visible
    backdrop.hide_render = not visible
    backdrop.hide_set(not visible)
    if hasattr(backdrop, "is_shadow_catcher"):
        backdrop.is_shadow_catcher = mode == "shadow_catcher"
    # Reflective mode keeps visible_glossy=True so Cycles floor rays hit the dark cyclorama wall
    # instead of leaking into the bright reflection dome; bowl/shadow_catcher stay False.
    if hasattr(backdrop, "visible_glossy"):
        backdrop.visible_glossy = mode == "reflective"
    if hasattr(backdrop, "visible_transmission"):
        backdrop.visible_transmission = False

    _sync_floor_probe(scene, collection, backdrop, mode, floor_radius)
    _sync_eevee_raytracing(scene, collection, mode)
    _sync_film_transparent(scene, collection, mode)


def _apply_dof_to_camera(camera: bpy.types.Object, target: bpy.types.Object | None, enabled: bool, fstop: float) -> None:
    if camera is None or camera.type != "CAMERA" or camera.data is None:
        return
    dof = camera.data.dof
    dof.use_dof = bool(enabled)
    if target is not None:
        dof.focus_object = target
    dof.aperture_fstop = max(0.7, min(32.0, float(fstop)))


def _ensure_lights_pivot(
    scene: bpy.types.Scene,
    collection: bpy.types.Collection,
    pivot: bpy.types.Object,
) -> bpy.types.Object:
    lights_pivot = find_studio_object(scene, ROLE_LIGHTS_PIVOT)
    if lights_pivot is None:
        lights_pivot = bpy.data.objects.new("CS2 Studio Lights Pivot", None)
        lights_pivot.empty_display_type = "PLAIN_AXES"
        lights_pivot.empty_display_size = 0.18
        lights_pivot[STUDIO_ROLE_PROP] = ROLE_LIGHTS_PIVOT
    _link_only(collection, lights_pivot)
    lights_pivot.parent = pivot
    lights_pivot.matrix_parent_inverse.identity()
    lights_pivot.location = (0.0, 0.0, 0.0)
    if not _obj_has_studio_action(lights_pivot):
        lights_pivot.rotation_euler = (0.0, 0.0, 0.0)
    return lights_pivot


def _update_lights(
    scene: bpy.types.Scene,
    collection: bpy.types.Collection,
    preset: studio_core.LightingPreset,
    bounds: studio_core.Bounds,
    forward: studio_core.Vec3,
    pivot_loc: studio_core.Vec3,
    lights_pivot: bpy.types.Object,
    target: bpy.types.Object,
) -> None:
    key_scale, fill_scale, rim_scale = studio_light_scales(scene)
    light_plans = studio_core.place_lights(
        preset,
        bounds,
        forward,
        rig_rotation_deg=studio_rig_rotation(scene),
        exposure=studio_exposure(scene),
        key_scale=key_scale,
        fill_scale=fill_scale,
        rim_scale=rim_scale,
    )
    for plan in light_plans:
        light_obj = find_studio_object(scene, plan.role)
        if light_obj is None or light_obj.type != "LIGHT":
            light_data = bpy.data.lights.new(plan.label, "AREA")
            light_obj = bpy.data.objects.new(plan.label, light_data)
            light_obj[STUDIO_ROLE_PROP] = plan.role
        _link_only(collection, light_obj)
        light_obj.parent = lights_pivot
        light_obj.matrix_parent_inverse.identity()
        light_obj.location = _parent_local_position(plan.location, pivot_loc)
        light_obj.rotation_euler = plan.rotation_euler
        ldata = light_obj.data
        ldata.type = "AREA"
        ldata.shape = "RECTANGLE"
        ldata.size = plan.size
        ldata.size_y = plan.size_y
        ldata.energy = plan.energy
        ldata.color = plan.color
        if hasattr(ldata, "spread"):
            ldata.spread = plan.spread_rad
        _set_track_to(light_obj, target)


def _apply_framing_and_lights(
    context: bpy.types.Context,
    collection: bpy.types.Collection,
    preset: studio_core.LightingPreset,
    mode: str,
    *,
    framing_key: str | None = None,
    focal_mm: float | None = None,
) -> None:
    scene = context.scene
    bounds, forward = subject_bounds_and_forward(context)
    chosen_framing = framing_key or studio_framing(scene)
    if chosen_framing not in studio_core.FRAMING_PRESETS:
        chosen_framing = "full"
    collection[STUDIO_FRAMING_PROP] = chosen_framing

    cam_plan = studio_core.frame_camera_preset(
        bounds,
        forward,
        chosen_framing,
        focal_mm=focal_mm,
        aspect_ratio=_aspect_ratio(scene),
    )
    collection[STUDIO_FOCAL_PROP] = float(cam_plan.focal_length_mm)
    cyc_spec = studio_core.cyclorama_spec(bounds, cam_plan.distance)

    pivot_loc = (bounds.center[0], bounds.center[1], bounds.floor_z)

    # Pivot empty (holds camera turntable orbit without touching the agent).
    pivot = find_studio_object(scene, ROLE_PIVOT)
    if pivot is None:
        pivot = bpy.data.objects.new("CS2 Studio Pivot", None)
        pivot.empty_display_type = "PLAIN_AXES"
        pivot.empty_display_size = 0.25
        pivot[STUDIO_ROLE_PROP] = ROLE_PIVOT
    _link_only(collection, pivot)
    pivot.location = pivot_loc
    if not _obj_has_studio_action(pivot):
        pivot.rotation_euler = (0.0, 0.0, 0.0)

    # Lights pivot (child of pivot; holds independent light-spin turntable when mode == 'lights').
    lights_pivot = _ensure_lights_pivot(scene, collection, pivot)

    # Aim target empty.
    target = find_studio_object(scene, ROLE_TARGET)
    if target is None:
        target = bpy.data.objects.new("CS2 Studio Target", None)
        target.empty_display_type = "SPHERE"
        target.empty_display_size = 0.08
        target[STUDIO_ROLE_PROP] = ROLE_TARGET
    _link_only(collection, target)
    target.parent = pivot
    target.matrix_parent_inverse.identity()
    target.location = _parent_local_position(cam_plan.target, pivot_loc)

    # Studio camera.
    camera = find_studio_object(scene, ROLE_CAMERA)
    if camera is None or camera.type != "CAMERA":
        cam_data = bpy.data.cameras.new("CS2 Studio Camera")
        camera = bpy.data.objects.new("CS2 Studio Camera", cam_data)
        camera[STUDIO_ROLE_PROP] = ROLE_CAMERA
    _link_only(collection, camera)
    camera.parent = pivot
    camera.matrix_parent_inverse.identity()
    camera.location = _parent_local_position(cam_plan.location, pivot_loc)
    camera.rotation_euler = cam_plan.rotation_euler
    camera.data.lens = cam_plan.focal_length_mm
    camera.data.sensor_width = cam_plan.sensor_width_mm
    camera.data.sensor_fit = "AUTO"
    camera.data.clip_start = cam_plan.clip_start
    camera.data.clip_end = cam_plan.clip_end
    dof_on = bool(collection.get(STUDIO_DOF_ENABLED_PROP, False))
    dof_fstop = float(collection.get(STUDIO_DOF_FSTOP_PROP, 2.8))
    _apply_dof_to_camera(camera, target, dof_on, dof_fstop)
    _set_track_to(camera, target)
    scene.camera = camera

    # Three-point studio area lights.
    _update_lights(scene, collection, preset, bounds, forward, pivot_loc, lights_pivot, target)

    # Set studio world before shadow_catcher irradiance calibration so world contribution is accurate.
    if not hdri.is_cs2_sky_world(scene.world) and (mode != "off" or scene.world is None or not scene.world.get("cs2rig_map")):
        scene.world = _ensure_world(preset)

    # Backdrop (bowl, reflective floor, flat shadow catcher disc, or hidden).
    backdrop = find_studio_object(scene, ROLE_BACKDROP)
    if backdrop is None or backdrop.type != "MESH":
        mesh = bpy.data.meshes.new("CS2 Studio Backdrop")
        backdrop = bpy.data.objects.new("CS2 Studio Backdrop", mesh)
        backdrop[STUDIO_ROLE_PROP] = ROLE_BACKDROP
    _link_only(collection, backdrop)
    _configure_backdrop_object(
        scene,
        collection,
        backdrop,
        preset,
        mode,
        cyc_spec,
        rebuild_mesh=True,
        subject_span=bounds.span,
    )


def add_or_update_studio(
    context: bpy.types.Context,
    preset_key: str = "studio",
    backdrop: bool = True,
    *,
    backdrop_mode: str | None = None,
    framing: str | None = None,
    focal_length: float | None = None,
    dof_enabled: bool | None = None,
    dof_fstop: float | None = None,
    exposure: float | None = None,
    rig_rotation: float | None = None,
    key_scale: float | None = None,
    fill_scale: float | None = None,
    rim_scale: float | None = None,
    floor_roughness: float | None = None,
    backdrop_color=_UNSET,
) -> bpy.types.Collection:
    """Add the studio rig to the active scene, or update and reframe it if already present."""
    scene = context.scene
    preset = studio_core.get_preset(preset_key)
    mode = (
        studio_core.normalize_backdrop_mode(backdrop_mode)
        if backdrop_mode is not None
        else studio_core.normalize_backdrop_mode(backdrop)
    )
    collection, created = _ensure_collection(scene)
    if created:
        prev_cam = scene.camera
        if prev_cam is not None and not is_studio_object(prev_cam):
            collection[PREV_CAMERA_PROP] = prev_cam.name
        else:
            collection[PREV_CAMERA_PROP] = ""
        prev_world = scene.world
        if prev_world is not None and not prev_world.get(STUDIO_WORLD_PROP):
            collection[PREV_WORLD_PROP] = prev_world.name
        else:
            collection[PREV_WORLD_PROP] = ""

    collection[STUDIO_PRESET_PROP] = preset.key
    collection[STUDIO_BACKDROP_MODE_PROP] = mode
    collection[STUDIO_BACKDROP_PROP] = mode != "off"
    if exposure is not None:
        collection[STUDIO_EXPOSURE_PROP] = max(0.0, float(exposure))
    elif STUDIO_EXPOSURE_PROP not in collection.keys():
        collection[STUDIO_EXPOSURE_PROP] = 1.0
    if rig_rotation is not None:
        collection[STUDIO_RIG_ROTATION_PROP] = float(rig_rotation)
    elif STUDIO_RIG_ROTATION_PROP not in collection.keys():
        collection[STUDIO_RIG_ROTATION_PROP] = 0.0
    if key_scale is not None:
        collection[STUDIO_KEY_SCALE_PROP] = max(0.0, float(key_scale))
    elif STUDIO_KEY_SCALE_PROP not in collection.keys():
        collection[STUDIO_KEY_SCALE_PROP] = 1.0
    if fill_scale is not None:
        collection[STUDIO_FILL_SCALE_PROP] = max(0.0, float(fill_scale))
    elif STUDIO_FILL_SCALE_PROP not in collection.keys():
        collection[STUDIO_FILL_SCALE_PROP] = 1.0
    if rim_scale is not None:
        collection[STUDIO_RIM_SCALE_PROP] = max(0.0, float(rim_scale))
    elif STUDIO_RIM_SCALE_PROP not in collection.keys():
        collection[STUDIO_RIM_SCALE_PROP] = 1.0
    if floor_roughness is not None:
        collection[STUDIO_FLOOR_ROUGHNESS_PROP] = max(0.0, min(1.0, float(floor_roughness)))
    elif STUDIO_FLOOR_ROUGHNESS_PROP not in collection.keys():
        collection[STUDIO_FLOOR_ROUGHNESS_PROP] = 0.08
    if backdrop_color is not _UNSET:
        if backdrop_color is None:
            if STUDIO_BACKDROP_COLOR_PROP in collection.keys():
                del collection[STUDIO_BACKDROP_COLOR_PROP]
        else:
            collection[STUDIO_BACKDROP_COLOR_PROP] = [
                max(0.0, min(1.0, float(backdrop_color[0]))),
                max(0.0, min(1.0, float(backdrop_color[1]))),
                max(0.0, min(1.0, float(backdrop_color[2]))),
            ]
    if dof_enabled is not None:
        collection[STUDIO_DOF_ENABLED_PROP] = bool(dof_enabled)
    elif STUDIO_DOF_ENABLED_PROP not in collection.keys():
        collection[STUDIO_DOF_ENABLED_PROP] = False
    if dof_fstop is not None:
        collection[STUDIO_DOF_FSTOP_PROP] = max(0.7, min(32.0, float(dof_fstop)))
    elif STUDIO_DOF_FSTOP_PROP not in collection.keys():
        collection[STUDIO_DOF_FSTOP_PROP] = 2.8

    _apply_framing_and_lights(
        context,
        collection,
        preset,
        mode,
        framing_key=framing,
        focal_mm=focal_length,
    )
    return collection


def apply_studio_look(
    context: bpy.types.Context,
    preset_key: str,
    backdrop: bool = True,
    *,
    backdrop_mode: str | None = None,
    backdrop_color=_UNSET,
    floor_roughness: float | None = None,
    exposure: float | None = None,
    rig_rotation: float | None = None,
    key_scale: float | None = None,
    fill_scale: float | None = None,
    rim_scale: float | None = None,
) -> bool:
    """Update lighting preset, light scales/rotation/exposure, world and backdrop without moving the camera."""
    scene = context.scene
    collection = find_studio_collection(scene)
    if collection is None:
        return False

    prev_mode = studio_backdrop_mode(scene)
    preset = studio_core.get_preset(preset_key)
    mode = (
        studio_core.normalize_backdrop_mode(backdrop_mode)
        if backdrop_mode is not None
        else studio_core.normalize_backdrop_mode(backdrop)
    )
    collection[STUDIO_PRESET_PROP] = preset.key
    collection[STUDIO_BACKDROP_MODE_PROP] = mode
    collection[STUDIO_BACKDROP_PROP] = mode != "off"

    if exposure is not None:
        collection[STUDIO_EXPOSURE_PROP] = max(0.0, float(exposure))
    if rig_rotation is not None:
        collection[STUDIO_RIG_ROTATION_PROP] = float(rig_rotation)
    if key_scale is not None:
        collection[STUDIO_KEY_SCALE_PROP] = max(0.0, float(key_scale))
    if fill_scale is not None:
        collection[STUDIO_FILL_SCALE_PROP] = max(0.0, float(fill_scale))
    if rim_scale is not None:
        collection[STUDIO_RIM_SCALE_PROP] = max(0.0, float(rim_scale))
    if floor_roughness is not None:
        collection[STUDIO_FLOOR_ROUGHNESS_PROP] = max(0.0, min(1.0, float(floor_roughness)))
    if backdrop_color is not _UNSET:
        if backdrop_color is None:
            if STUDIO_BACKDROP_COLOR_PROP in collection.keys():
                del collection[STUDIO_BACKDROP_COLOR_PROP]
        else:
            collection[STUDIO_BACKDROP_COLOR_PROP] = [
                max(0.0, min(1.0, float(backdrop_color[0]))),
                max(0.0, min(1.0, float(backdrop_color[1]))),
                max(0.0, min(1.0, float(backdrop_color[2]))),
            ]

    bounds, forward = subject_bounds_and_forward(context)
    pivot = find_studio_object(scene, ROLE_PIVOT)
    target = find_studio_object(scene, ROLE_TARGET)
    pivot_loc = tuple(pivot.location) if pivot is not None else (bounds.center[0], bounds.center[1], bounds.floor_z)
    lights_pivot = _ensure_lights_pivot(scene, collection, pivot) if pivot is not None else None
    if lights_pivot is not None and target is not None:
        _update_lights(scene, collection, preset, bounds, forward, pivot_loc, lights_pivot, target)

    if not hdri.is_cs2_sky_world(scene.world) and (mode != "off" or scene.world is None or not scene.world.get("cs2rig_map")):
        scene.world = _ensure_world(preset)

    backdrop_obj = find_studio_object(scene, ROLE_BACKDROP)
    if backdrop_obj is not None:
        # Rebuild geometry when switching between shadow_catcher disc and full cyclorama bowl.
        needs_mesh = (prev_mode == "shadow_catcher") != (mode == "shadow_catcher")
        cam = find_studio_object(scene, ROLE_CAMERA)
        cam_dist = (Vector(cam.location).length if cam is not None else bounds.span * 2.5)
        cyc_spec = studio_core.cyclorama_spec(bounds, max(cam_dist, bounds.span))
        _configure_backdrop_object(
            scene,
            collection,
            backdrop_obj,
            preset,
            mode,
            cyc_spec,
            rebuild_mesh=needs_mesh,
            subject_span=bounds.span,
        )
    else:
        _sync_eevee_raytracing(scene, collection, mode)
        _sync_film_transparent(scene, collection, mode)

    return True


def apply_camera_settings(
    context: bpy.types.Context,
    *,
    focal_length: float | None = None,
    dof_enabled: bool | None = None,
    dof_fstop: float | None = None,
) -> bool:
    """Update studio camera focal length and auto-DoF live without changing camera position."""
    scene = context.scene
    collection = find_studio_collection(scene)
    camera = find_studio_object(scene, ROLE_CAMERA)
    if collection is None or camera is None or camera.type != "CAMERA":
        return False
    if focal_length is not None:
        lens = max(12.0, min(300.0, float(focal_length)))
        camera.data.lens = lens
        collection[STUDIO_FOCAL_PROP] = lens
    cur_dof, cur_fstop = studio_dof(scene)
    new_dof = bool(dof_enabled) if dof_enabled is not None else cur_dof
    new_fstop = max(0.7, min(32.0, float(dof_fstop))) if dof_fstop is not None else cur_fstop
    collection[STUDIO_DOF_ENABLED_PROP] = new_dof
    collection[STUDIO_DOF_FSTOP_PROP] = new_fstop
    _apply_dof_to_camera(camera, find_studio_object(scene, ROLE_TARGET), new_dof, new_fstop)
    return True


def frame_subject(
    context: bpy.types.Context,
    framing_key: str | None = None,
    focal_mm: float | None = None,
) -> bool:
    """Re-frame the existing studio around the current agent or selected object."""
    scene = context.scene
    collection = find_studio_collection(scene)
    if collection is None:
        return False
    preset = studio_core.get_preset(studio_preset(scene))
    mode = studio_backdrop_mode(scene)
    _apply_framing_and_lights(
        context,
        collection,
        preset,
        mode,
        framing_key=framing_key,
        focal_mm=focal_mm,
    )
    return True


def _remove_unused_studio_action() -> None:
    for action in [a for a in bpy.data.actions if a.get(STUDIO_ACTION_PROP) and a.users == 0]:
        bpy.data.actions.remove(action)


def _clear_pivot_action(obj: bpy.types.Object | None) -> None:
    if obj is None:
        return
    if obj.animation_data is not None:
        obj.animation_data.action = None
        obj.animation_data_clear()
    obj.rotation_euler = (0.0, 0.0, 0.0)


def set_turntable(
    context: bpy.types.Context,
    enabled: bool,
    *,
    mode: str | None = None,
    clockwise: bool | None = None,
) -> bool:
    """Add or remove a seamless 360-degree linear turntable orbit on camera pivot or lights pivot."""
    scene = context.scene
    collection = find_studio_collection(scene)
    pivot = find_studio_object(scene, ROLE_PIVOT)
    if collection is None or pivot is None:
        return False
    lights_pivot = _ensure_lights_pivot(scene, collection, pivot)

    tt_mode = mode if mode in studio_core.TURNTABLE_MODES else studio_turntable_mode(scene)
    tt_cw = bool(clockwise) if clockwise is not None else studio_turntable_clockwise(scene)
    collection[STUDIO_TURNTABLE_MODE_PROP] = tt_mode
    collection[STUDIO_TURNTABLE_CW_PROP] = tt_cw

    _clear_pivot_action(pivot)
    _clear_pivot_action(lights_pivot)
    _remove_unused_studio_action()

    if not enabled:
        return True

    target_pivot = lights_pivot if tt_mode == "lights" else pivot
    keyframes = studio_core.turntable_keyframes(scene.frame_start, scene.frame_end, clockwise=tt_cw)
    target_pivot.rotation_mode = "XYZ"
    for frame, z_angle in keyframes:
        target_pivot.rotation_euler = (0.0, 0.0, z_angle)
        target_pivot.keyframe_insert(data_path="rotation_euler", index=2, frame=frame)

    anim = target_pivot.animation_data
    action = anim.action if anim is not None else None
    if action is not None:
        action.name = STUDIO_ACTION_NAME
        action[STUDIO_ACTION_PROP] = True
        slot = getattr(anim, "action_slot", None)
        for fcurve in _action_fcurves(action, slot):
            fcurve.extrapolation = "LINEAR"
            for kp in fcurve.keyframe_points:
                kp.interpolation = "LINEAR"
            fcurve.update()

    scene.frame_set(scene.frame_current)
    return True


def set_turntable_options(
    context: bpy.types.Context,
    *,
    mode: str | None = None,
    clockwise: bool | None = None,
) -> bool:
    """Persist turntable mode/direction onto the studio collection even while turntable is OFF."""
    scene = context.scene
    collection = find_studio_collection(scene)
    if collection is None:
        return False
    if mode is not None and mode in studio_core.TURNTABLE_MODES:
        collection[STUDIO_TURNTABLE_MODE_PROP] = mode
    if clockwise is not None:
        collection[STUDIO_TURNTABLE_CW_PROP] = bool(clockwise)
    return True


def remove_studio(context: bpy.types.Context) -> bool:
    """Remove all studio objects, collection and unused studio datablocks, restoring camera, world, and film."""
    scene = context.scene
    collection = find_studio_collection(scene)
    objects = _studio_objects(scene)
    if collection is None and not objects:
        return False

    if collection is not None:
        _sync_eevee_raytracing(scene, collection, "off")
        if PREV_FILM_TRANSPARENT_PROP in collection.keys():
            del collection[PREV_FILM_TRANSPARENT_PROP]

        if scene.camera is not None and is_studio_object(scene.camera):
            prev_cam_name = str(collection.get(PREV_CAMERA_PROP, ""))
            scene.camera = bpy.data.objects.get(prev_cam_name) if prev_cam_name else None
        if scene.world is not None and scene.world.get(STUDIO_WORLD_PROP):
            prev_world_name = str(collection.get(PREV_WORLD_PROP, ""))
            scene.world = bpy.data.worlds.get(prev_world_name) if prev_world_name else None
        elif scene.world is not None and scene.world.get(hdri.HDRI_WORLD_PROP):
            # Handoff pre-studio world to active HDRI so removing HDRI later restores the user's original world.
            hdri_prev = str(scene.world.get(hdri.HDRI_PREV_WORLD_PROP, ""))
            studio_world = next((w for w in bpy.data.worlds if w.get(STUDIO_WORLD_PROP)), None)
            if studio_world is not None and hdri_prev == studio_world.name:
                scene.world[hdri.HDRI_PREV_WORLD_PROP] = str(collection.get(PREV_WORLD_PROP, ""))

    datas = {obj.data for obj in objects if obj.data is not None}
    if objects:
        bpy.data.batch_remove(objects)
    if collection is not None:
        for obj in list(collection.objects):
            if obj.name not in scene.collection.objects:
                scene.collection.objects.link(obj)
            collection.objects.unlink(obj)
        for child in list(collection.children):
            if child.name not in scene.collection.children:
                scene.collection.children.link(child)
            collection.children.unlink(child)
        bpy.data.collections.remove(collection)

    hdri.sync_film_transparent(scene, studio_shadow_catcher=False)

    orphan_datas = [data for data in datas if data.users == 0]
    if orphan_datas:
        bpy.data.batch_remove(orphan_datas)

    for mat in [m for m in bpy.data.materials if m.get(STUDIO_MAT_PROP) and m.users == 0]:
        bpy.data.materials.remove(mat)
    for world in [w for w in bpy.data.worlds if w.get(STUDIO_WORLD_PROP) and w.users == 0]:
        bpy.data.worlds.remove(world)
    _remove_unused_studio_action()
    return True


def capture_preset(context: bpy.types.Context, name: str) -> studio_core.StudioPreset:
    """Snapshot the active scene's Studio & HDRI configuration into a `StudioPreset`."""
    scene = context.scene
    has_st = has_studio(scene)
    key_s, fill_s, rim_s = studio_light_scales(scene)
    dof_on, dof_fstop = studio_dof(scene)
    has_h = hdri.has_hdri(scene)
    world = scene.world if has_h else None

    return studio_core.StudioPreset(
        name=name,
        lighting_preset=studio_preset(scene) if has_st else "studio",
        backdrop_mode=studio_backdrop_mode(scene) if has_st else "bowl",
        backdrop_color=studio_backdrop_color(scene) if (has_st and studio_has_custom_backdrop_color(scene)) else None,
        floor_roughness=studio_floor_roughness(scene) if has_st else 0.08,
        exposure=studio_exposure(scene) if has_st else 1.0,
        rig_rotation=studio_rig_rotation(scene) if has_st else 0.0,
        key_scale=key_s,
        fill_scale=fill_s,
        rim_scale=rim_s,
        framing=studio_framing(scene) if has_st else "full",
        focal_length=studio_focal_length(scene) if has_st else studio_core.DEFAULT_FOCAL_LENGTH_MM,
        dof_enabled=dof_on,
        dof_fstop=dof_fstop,
        hdri_key=hdri.key(world) if world is not None else "",
        hdri_file=hdri.file_path(world) if world is not None else "",
        hdri_strength=hdri.strength(scene) if has_h else 1.0,
        hdri_rotation=hdri.rotation_offset(scene) if has_h else 0.0,
        hdri_temperature=hdri.temperature(scene) if has_h else hdri_core.DEFAULT_TEMPERATURE,
        bg_mode=hdri.bg_mode(scene) if has_h else "hdri",
        bg_blur=hdri.bg_blur(scene) if has_h else 0.35,
        bg_color=hdri.bg_color(scene) if has_h else studio_core.DEFAULT_BG_COLOR,
        turntable=has_turntable(scene) if has_st else False,
        turntable_mode=studio_turntable_mode(scene) if has_st else "camera",
        turntable_clockwise=studio_turntable_clockwise(scene) if has_st else False,
    )


def apply_preset(context: bpy.types.Context, sess, preset: studio_core.StudioPreset) -> None:
    """Apply a saved `StudioPreset` to the scene (HDRI or studio world, lighting, backdrop, camera, turntable)."""
    scene = context.scene

    # 1. Restore HDRI if specified, otherwise remove any active CS2 HDRI so the studio world takes over.
    if preset.hdri_key or preset.hdri_file:
        skybox = None
        if sess is not None:
            for candidate in sess.hdris():
                if preset.hdri_key and candidate.key == preset.hdri_key:
                    skybox = candidate
                    break
        if skybox is None and preset.hdri_file:
            from pathlib import Path

            p = Path(preset.hdri_file)
            if p.is_file():
                skybox = hdri_core.Skybox(
                    key=preset.hdri_key or hdri_core.custom_hdri_key(p),
                    label=p.stem,
                    category="custom",
                    source_kind="file",
                    file_path=str(p),
                )
        if skybox is not None:
            sky = None
            if sess is not None:
                sky = sess.extract_hdri(skybox)
            elif skybox.source_kind == "file" and skybox.file_path:
                from pathlib import Path

                fp = Path(skybox.file_path)
                sky = hdri_core.extract(None, fp, skybox, fp.parent)
            if sky is not None:
                hdri.apply(scene, sky)
                hdri.set_strength(scene, preset.hdri_strength)
                hdri.set_rotation(scene, preset.hdri_rotation)
                hdri.set_temperature(scene, preset.hdri_temperature)
                hdri.set_bg_blur(scene, preset.bg_blur)
                hdri.set_bg_color(scene, preset.bg_color)
                hdri.set_bg_mode(scene, preset.bg_mode)
    elif hdri.is_cs2_sky_world(scene.world) and scene.world.get(hdri.HDRI_WORLD_PROP):
        hdri.remove(scene)

    # 2. Apply studio stage, lighting, backdrop, camera framing, focal length, and DoF.
    add_or_update_studio(
        context,
        preset_key=preset.lighting_preset,
        backdrop_mode=preset.backdrop_mode,
        backdrop_color=preset.backdrop_color,
        floor_roughness=preset.floor_roughness,
        exposure=preset.exposure,
        rig_rotation=preset.rig_rotation,
        key_scale=preset.key_scale,
        fill_scale=preset.fill_scale,
        rim_scale=preset.rim_scale,
        framing=preset.framing,
        focal_length=preset.focal_length,
        dof_enabled=preset.dof_enabled,
        dof_fstop=preset.dof_fstop,
    )

    # 3. Apply turntable state.
    set_turntable(
        context,
        preset.turntable,
        mode=preset.turntable_mode,
        clockwise=preset.turntable_clockwise,
    )
