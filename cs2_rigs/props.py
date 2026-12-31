"""Import CS2's utility models - C4, grenades, defuse kit, Zeus x27, chicken - as props.

A prop is a standalone model placed on the floor at the world origin, in a
collection of its own, tagged so the panel can find it again after a reopen.
The C4 additionally gets a crisp LED readout on its real screen: a 5x7 bitmap
of CS2's bomb code, drawn as emission on a plane flush with the model's own
display, which ``update_c4_code`` rewrites live.
"""

from __future__ import annotations

import math
import uuid

from pathlib import Path

import bpy
import numpy as np
from mathutils import Euler, Matrix, Vector

from . import importer
from .core import eyes as eyes_core
from .core import finish as finish_mod
from .core import props as props_mod
from .core import targets
from .session import Session, WEAPON_RIG_CLIP

ROLE_PROP = targets.ROLE_PROP
PROP_ROLE = props_mod.PROP_ROLE
PROP_KEY_PROP = props_mod.PROP_KEY_PROP
PROP_STATE_PROP = props_mod.PROP_STATE_PROP
PROP_ROOT_PROP = props_mod.PROP_ROOT_PROP
PROP_LED_PROP = props_mod.PROP_LED_PROP
CHICKEN_SKIN_PROP = props_mod.CHICKEN_SKIN_PROP

C4_DISPLAY_MATERIAL = "weapon_c4_digits"
C4_CODE_PROP = "cs2rig_c4_code"
LED_IMAGE_PROP = "cs2rig_c4_image"
LED_MATERIAL_PROP = "cs2rig_c4_material"
LED_BACKING_PROP = "cs2rig_c4_backing"
LED_NAME = "CS2 C4 LED"
C4_SCREEN_OFFSET = 0.00025  # metres the LED sits above the screen, so it cannot z-fight
C4_LED_STRENGTH = 4.0

# Handheld defuser: the multimeter is held in the left hand and its two coiled
# cable chains hang from the body's real ports to the C4 (or to the floor).
DEFUSER_KEY = props_mod.DEFUSER_KEY
DEFUSER_RIG_PROP = "cs2rig_defuser_rig"  # owner instance id on every helper object
DEFUSER_PART_PROP = "cs2rig_defuser_part"  # "target", "port_a", "mid_a_1", "curve_a", "rig"...
DEFUSER_AGENT_PROP = "cs2rig_defuser_agent"  # agent instance id while held in a hand
DEFUSER_C4_PROP = "cs2rig_defuser_c4"  # C4 root instance id while the target is plugged in
DEFUSER_SAG_PROP = "cs2rig_defuser_sag"  # stored Cable Sag slider value on the root
CABLE_END_OFFSETS = {"a": Vector((0.008, 0.0, 0.0)), "b": Vector((-0.008, 0.0, 0.0))}
CABLE_MID_FRACTIONS = (0.5,)
CABLE_LAST_BONE_LENGTH = 0.001  # the last helper bone only carries the tip frame
C4_PLUG_HEIGHT = 0.012  # metres above the C4's top face where the probes land
C4_PLUG_MARGIN = 0.018  # metres in from the C4's edges
# Placement of the multimeter root in the left hand's weapon_hand_l grip frame.
# In weapon_hand_l space, +X runs out the back of the hand, -X faces out of the
# palm toward the agent, +Y runs toward the wrist, -Y toward the fingertips, and
# +Z runs toward the thumb. The multimeter has its LCD screen & dial on +Z,
# cable jacks at the top (-Y), and ribbed back on -Z. Rotating by (0, -90°, 0)
# aligns +Z (LCD) with -X (up out of the palm toward the agent), +Y (bottom)
# with +Y (heel of palm, clear of the vest), -Y (cable jacks) with -Y (forward
# past the fingertips toward the C4), and +X (width) with +Z (thumb to pinky).
DEFUSER_GRIP_OFFSET = Vector((0.008, -0.062, 0.008))
DEFUSER_GRIP_TILT = Euler((0.0, -math.pi / 2.0, 0.0), "XYZ")
DEFUSER_PORT_HANDLE = 0.06  # metres along -Y so cables exit smoothly out of the jacks


# --------------------------------------------------------------------------- #
# finding things
# --------------------------------------------------------------------------- #
def _prop_root_above(obj) -> bpy.types.Object | None:
    while obj is not None:
        if obj.get(PROP_ROOT_PROP):
            return obj
        if obj.get(ROLE_PROP) == PROP_ROLE and obj.get(PROP_KEY_PROP):
            return obj  # an older prop, or a root whose marker was lost
        owner = obj.get(DEFUSER_RIG_PROP)
        if owner:
            root = importer.find_instance(str(owner))
            if root is not None and root.get(PROP_ROOT_PROP):
                return root
        obj = obj.parent
    return None


def prop_root(target) -> bpy.types.Object | None:
    """The prop root for a prop object, one of its parts, or a holder of either."""
    if target is None:
        return None
    return _prop_root_above(target)


def prop_roots() -> list[bpy.types.Object]:
    return [
        obj
        for obj in bpy.data.objects
        if obj.library is None and obj.get(PROP_ROOT_PROP) and obj.get(ROLE_PROP) == PROP_ROLE
    ]


def find_prop(context: bpy.types.Context) -> bpy.types.Object | None:
    """The prop the panel acts on: the active one, else a selected one, else the only one."""
    root = _prop_root_above(context.active_object)
    if root is not None:
        return root
    for obj in context.selected_objects:
        root = _prop_root_above(obj)
        if root is not None:
            return root
    roots = prop_roots()
    return roots[0] if len(roots) == 1 else None


def prop_state(target) -> props_mod.PropState | None:
    root = prop_root(target)
    if root is None:
        return None
    return props_mod.deserialize_state(str(root.get(PROP_STATE_PROP, "")))


def prop_key(target) -> str:
    root = prop_root(target)
    return str(root.get(PROP_KEY_PROP, "")) if root is not None else ""


def prop_label(target) -> str:
    state = prop_state(target)
    if state is not None:
        return state.label
    root = prop_root(target)
    return root.name.removesuffix(".prop") if root is not None else ""


def _held_c4_root(target) -> bpy.types.Object | None:
    """The held or standalone C4 weapon root for a weapon target, or None."""
    if target is None:
        return None
    root = importer.weapon_root(target)
    if root is not None and root.get(targets.WEAPON_KEY_PROP) == "c4":
        return root
    return None


def c4_code(target) -> str:
    root = prop_root(target)
    if root is not None:
        state = prop_state(root)
        if state is not None and state.is_c4:
            return state.code
    held = _held_c4_root(target)
    if held is not None:
        return props_mod.format_c4_code(held.get(C4_CODE_PROP, ""))
    return ""


def is_c4(target) -> bool:
    root = prop_root(target)
    if root is not None:
        state = prop_state(root)
        if state is not None and state.is_c4:
            return True
    return _held_c4_root(target) is not None


def available_props(session: Session) -> list[props_mod.Prop]:
    """Every utility model in the installed game, read from the package listing once."""
    return props_mod.load_or_build_props(
        session.converter,
        session.install.main_package,
        session.cache.props_file,
        session.entries,
    )


def available_chicken_skins(session: Session) -> list[props_mod.ChickenSkin]:
    """Every CS2 chicken skin material in the installed game, cached alongside props."""
    return props_mod.load_or_build_chicken_skins(
        session.converter,
        session.install.main_package,
        session.cache.props_file,
        session.entries,
    )


def chicken_skin_key(target) -> str:
    """The applied CS2 chicken skin key on a chicken prop root, or '' for default."""
    root = prop_root(target)
    return str(root.get(CHICKEN_SKIN_PROP, "") or "") if root is not None else ""


def _export(session: Session, prop: props_mod.Prop):
    out_dir = session.cache.model_dir(f"prop/{prop.key}")
    return session.export_model(prop.model, out_dir, [WEAPON_RIG_CLIP], materials=True)


def _unique_collection(name: str) -> bpy.types.Collection:
    base = name
    index = 1
    while name in bpy.data.collections:
        index += 1
        name = f"{base}.{index:03d}"
    collection = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(collection)
    return collection


def _prop_part(obj_name: str) -> str:
    """The mesh part an imported object holds: 'weapon_c4.vmdl_c.body_hd' -> 'body_hd'."""
    part = importer._part_name(obj_name)
    if "." in part and ".vmdl_c" not in obj_name:
        part = part.rsplit(".", 1)[-1]
    return part.strip() or "mesh"


def _import_group(context: bpy.types.Context, glb, label: str):
    actions_before = set(bpy.data.actions)
    objects = importer._import_glb(context, glb)
    for action in [action for action in bpy.data.actions if action not in actions_before]:
        bpy.data.actions.remove(action)
    collection = _unique_collection(label)
    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        collection.objects.link(obj)
    roots = [obj for obj in objects if obj.parent is None]
    if len(roots) != 1:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)
        raise RuntimeError(f"Expected one root object in {glb.name}, found {len(roots)}.")
    root = roots[0]
    pose = getattr(root, "pose", None)
    for pose_bone in pose.bones if pose is not None else []:
        pose_bone.matrix_basis.identity()
    return objects, root, collection


def _hide_unwanted(meshes: list[bpy.types.Object]) -> None:
    """Hide the old low-detail body when there is a current one, and the Dual Berettas' block."""
    has_hd = any("body_hd" in obj.name.casefold() or _prop_part(obj.name).endswith("_hd") for obj in meshes)
    for obj in meshes:
        part = _prop_part(obj.name).casefold()
        if (has_hd and "legacy" in part) or "eholster" in part:
            obj.hide_set(True)
            obj.hide_render = True


def _visible_meshes(objects) -> list[bpy.types.Object]:
    return [obj for obj in objects if obj.type == "MESH" and not obj.hide_render and not obj.hide_get()]


def _bounds(objects, context: bpy.types.Context) -> tuple[Vector, Vector] | None:
    """World-space low and high corners of the prop's visible meshes."""
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    points = []
    for obj in _visible_meshes(objects):
        evaluated = obj.evaluated_get(depsgraph)
        for corner in evaluated.bound_box:
            points.append(evaluated.matrix_world @ Vector(corner))
    if not points:
        return None
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    return low, high


def _ground(context: bpy.types.Context, root: bpy.types.Object, objects) -> None:
    """Stand the prop on the floor, centred on the origin: its lowest point is exactly z = 0."""
    found = _bounds(objects, context)
    if found is None:
        return
    low, high = found
    offset = Vector((-(low.x + high.x) * 0.5, -(low.y + high.y) * 0.5, -low.z))
    root.matrix_world = Matrix.Translation(offset) @ root.matrix_world
    root.update_tag()
    context.view_layer.update()


# --------------------------------------------------------------------------- #
# handheld defuser: in-hand attachment and live gravity-hung cable rig
# --------------------------------------------------------------------------- #
def _unique_object_name(name: str) -> str:
    base = name
    index = 1
    while name in bpy.data.objects:
        index += 1
        name = f"{base}.{index:03d}"
    return name


def _bone(armature: bpy.types.Object, name: str):
    found = armature.data.bones.get(name)
    if found is None:
        folded = name.casefold()
        found = next((bone for bone in armature.data.bones if bone.name.casefold() == folded), None)
    return found


def _parent_to_bone(obj: bpy.types.Object, armature: bpy.types.Object, bone_name: str, local_matrix: Matrix) -> bool:
    """Hang `obj` off a bone so its armature-space matrix is `local_matrix` at rest."""
    bone = _bone(armature, bone_name)
    if bone is None:
        return False
    obj.parent = armature
    obj.parent_type = "BONE"
    obj.parent_bone = bone.name
    obj.matrix_parent_inverse = (
        Matrix.Translation((0.0, -bone.length, 0.0))
        @ bone.matrix_local.inverted()
        @ local_matrix
    )
    obj.matrix_basis.identity()
    return True


def defuser_is(root) -> bool:
    return root is not None and root.get(PROP_KEY_PROP) == DEFUSER_KEY


def _defuser_owner(root) -> str:
    return importer.instance_id(root)


def _defuser_linked_rig_objects(root: bpy.types.Object, owner: str) -> list[bpy.types.Object]:
    """Collect only the rig helpers wired to this specific `root` (safe under Shift+D shared owner IDs)."""
    linked: list[bpy.types.Object] = []
    seen: set[int] = set()

    def _add(obj: bpy.types.Object | None) -> None:
        if obj is None or obj is root or obj.as_pointer() in seen:
            return
        seen.add(obj.as_pointer())
        linked.append(obj)

    root_family = {root, *root.children_recursive}
    for child in root.children_recursive:
        if child.get(DEFUSER_RIG_PROP) == owner:
            _add(child)

    # Cable Spline IK helper armature referenced by root's COPY_TRANSFORMS constraints.
    helper_arms: list[bpy.types.Object] = []
    if root.type == "ARMATURE" and root.pose is not None:
        for pbone in root.pose.bones:
            for con in pbone.constraints:
                if con.type == "COPY_TRANSFORMS" and con.target is not None and con.target.get(DEFUSER_RIG_PROP) == owner:
                    _add(con.target)
                    helper_arms.append(con.target)

    # Bezier cable curves wired via SPLINE_IK from helper_arms or Start HOOK referencing root.
    curves: list[bpy.types.Object] = []
    for h_arm in helper_arms:
        if h_arm.type == "ARMATURE" and h_arm.pose is not None:
            for pbone in h_arm.pose.bones:
                for con in pbone.constraints:
                    if con.type == "SPLINE_IK" and con.target is not None and con.target.get(DEFUSER_RIG_PROP) == owner:
                        _add(con.target)
                        curves.append(con.target)
    for obj in bpy.data.objects:
        if obj.type != "CURVE" or obj.get(DEFUSER_RIG_PROP) != owner:
            continue
        if any(mod.type == "HOOK" and getattr(mod, "object", None) in root_family for mod in obj.modifiers):
            _add(obj)
            if obj not in curves:
                curves.append(obj)

    # End target empties referenced by curve End HOOK modifiers.
    targets_set: set[bpy.types.Object] = set()
    for curve_obj in curves:
        for mod in curve_obj.modifiers:
            hook_obj = getattr(mod, "object", None) if mod.type == "HOOK" else None
            if hook_obj is not None and hook_obj not in root_family and hook_obj.get(DEFUSER_RIG_PROP) == owner:
                _add(hook_obj)
                targets_set.add(hook_obj)

    # Mid-span sag empties whose COPY_LOCATION constraints reference root's ports or target.
    anchor_objs = root_family | targets_set
    for obj in bpy.data.objects:
        if obj.as_pointer() in seen or obj.get(DEFUSER_RIG_PROP) != owner:
            continue
        if any(getattr(con, "target", None) in anchor_objs for con in obj.constraints):
            _add(obj)
    return linked


def defuser_rig_objects(root) -> list[bpy.types.Object]:
    """Every helper object (empties, curves and the cable armature) made for this defuser."""
    if root is None:
        return []
    owner = str(root.get(importer.INSTANCE_PROP, "") or "")
    if not owner:
        return []
    peers = [
        other
        for other in bpy.data.objects
        if other is not root and defuser_is(other) and other.get(importer.INSTANCE_PROP) == owner
    ]
    if not peers:
        return [obj for obj in bpy.data.objects if obj.get(DEFUSER_RIG_PROP) == owner]
    return _defuser_linked_rig_objects(root, owner)


def _defuser_part(root, part: str) -> bpy.types.Object | None:
    return next((obj for obj in defuser_rig_objects(root) if obj.get(DEFUSER_PART_PROP) == part), None)


def defuser_target(root) -> bpy.types.Object | None:
    return _defuser_part(root, "target") if defuser_is(root) else None


def defuser_sag(root) -> float:
    if root is None:
        return props_mod.DEFAULT_CABLE_SAG
    return props_mod.clamp_cable_sag(root.get(DEFUSER_SAG_PROP, props_mod.DEFAULT_CABLE_SAG))


def defuser_agent(root) -> bpy.types.Object | None:
    if root is None:
        return None
    owner = str(root.get(DEFUSER_AGENT_PROP, "") or "")
    if not owner:
        return None
    agent = importer.find_instance(owner)
    if agent is None or agent.type != "ARMATURE":
        return None
    return agent


def defuser_attached(root) -> bool:
    """True while the multimeter is bone-parented to an agent's left hand."""
    agent = defuser_agent(root)
    return agent is not None and root.parent is agent and root.parent_type == "BONE"


def defuser_c4(root) -> bpy.types.Object | None:
    """The C4 root the cable target is plugged into, if any."""
    if root is None:
        return None
    owner = str(root.get(DEFUSER_C4_PROP, "") or "")
    if not owner:
        return None
    target = defuser_target(root)
    return target.parent if target is not None and target.parent is not None else importer.find_instance(owner)


def c4_roots() -> list[bpy.types.Object]:
    """Every C4 in the scene: standalone props and held or standalone C4 weapons."""
    roots = []
    for obj in bpy.data.objects:
        if obj.get(ROLE_PROP) == targets.WEAPON_ROOT_ROLE and obj.get(targets.WEAPON_KEY_PROP) == "c4":
            roots.append(obj)
    for root in prop_roots():
        if root.get(PROP_KEY_PROP) == "c4":
            roots.append(root)
    return roots


def preferred_c4(agent: bpy.types.Object | None = None) -> bpy.types.Object | None:
    if agent is not None:
        held = importer.held_weapon_root(agent)
        if held is not None and held.get(targets.WEAPON_KEY_PROP) == "c4":
            return held
    for root in prop_roots():
        if root.get(PROP_KEY_PROP) == "c4":
            return root
    weapon_roots = [
        obj
        for obj in bpy.data.objects
        if obj.get(ROLE_PROP) == targets.WEAPON_ROOT_ROLE and obj.get(targets.WEAPON_KEY_PROP) == "c4"
    ]
    return weapon_roots[0] if weapon_roots else None


def _new_empty(
    context: bpy.types.Context,
    collection: bpy.types.Collection | None,
    name: str,
    location: Vector,
    owner: str,
    part: str,
    *,
    size: float = 0.04,
    display: str = "PLAIN_AXES",
) -> bpy.types.Object:
    obj = bpy.data.objects.new(_unique_object_name(name), None)
    (collection or context.scene.collection).objects.link(obj)
    obj.empty_display_type = display
    obj.empty_display_size = size
    obj.location = location
    obj[DEFUSER_RIG_PROP] = owner
    obj[DEFUSER_PART_PROP] = part
    return obj


def _rest_floor_matrix(root: bpy.types.Object) -> Matrix:
    """The transform that stands the multimeter on the floor, centred on the origin."""
    points = []
    for obj in root.children:
        if obj.type != "MESH" or obj.data is None or not obj.data.vertices:
            continue
        local = obj.matrix_local
        points.extend(local @ vertex.co for vertex in obj.data.vertices)
    if not points:
        return Matrix.Identity(4)
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    return Matrix.Translation(Vector((-(low.x + high.x) * 0.5, -(low.y + high.y) * 0.5, -low.z)))


def _cable_layout(armature: bpy.types.Object) -> dict[str, tuple[Vector, Vector]] | None:
    """Each cable's real port (armature-local) and the step to its next bone."""
    layout = {}
    for side in props_mod.DEFUSER_CABLE_SIDES:
        first = _bone(armature, f"cable_{side}000")
        second = _bone(armature, f"cable_{side}001")
        if first is None or second is None:
            return None
        layout[side] = (first.head_local.copy(), second.head_local - first.head_local)
    return layout


def _cable_tip_local(armature: bpy.types.Object, layout: dict[str, tuple[Vector, Vector]]) -> Vector:
    """Where the cable tips rest, in the multimeter armature's own space."""
    ports = [layout[side][0] for side in props_mod.DEFUSER_CABLE_SIDES]
    steps = [layout[side][1] for side in props_mod.DEFUSER_CABLE_SIDES]
    middle = sum(ports, Vector((0.0, 0.0, 0.0))) / len(ports)
    step = sum(steps, Vector((0.0, 0.0, 0.0))) / len(steps)
    spacing = step.length or 0.1366
    direction = step.normalized() if step.length > 1e-8 else Vector((0.0, -1.0, 0.0))
    return middle + direction * ((props_mod.DEFUSER_CABLE_SEGMENTS - 1) * spacing + 0.01)


def _add_curve_hook(
    curve_obj: bpy.types.Object,
    name: str,
    target: bpy.types.Object,
    indices: list[int],
    matrix_inverse: Matrix,
):
    modifier = curve_obj.modifiers.new(name, "HOOK")
    modifier.object = target
    modifier.vertex_indices_set(indices)
    modifier.matrix_inverse = matrix_inverse
    modifier.strength = 1.0
    modifier.falloff_type = "NONE"
    modifier.falloff_radius = 0.0
    modifier.use_apply_on_spline = True
    modifier.show_in_editmode = True
    return modifier


def _build_cable_helper(
    context: bpy.types.Context,
    root: bpy.types.Object,
    helper: bpy.types.Object,
    layout: dict[str, tuple[Vector, Vector]],
    curves: dict[str, bpy.types.Object],
) -> None:
    """Two 10-bone chains along the curves, each frame bone giving a cable bone its ring frame."""
    view_layer = context.view_layer
    selected = list(context.selected_objects)
    active = view_layer.objects.active
    previous_mode = context.mode
    segments = props_mod.DEFUSER_CABLE_SEGMENTS
    arm_world = root.matrix_world.copy()
    if previous_mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    try:
        for obj in context.selected_objects:
            obj.select_set(False)
        view_layer.objects.active = helper
        helper.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        edit = helper.data.edit_bones
        for side in props_mod.DEFUSER_CABLE_SIDES:
            port_local, step = layout[side]
            world_port = arm_world @ port_local
            unit = (arm_world.to_3x3() @ step).length or 0.1366
            previous = None
            for index in range(segments):
                length = unit if index < segments - 1 else CABLE_LAST_BONE_LENGTH
                bone = edit.new(f"ik_{side}_{index:03d}")
                bone.head = world_port + Vector((0.0, -index * unit, 0.0))
                bone.tail = bone.head + Vector((0.0, -length, 0.0))
                bone.align_roll(Vector((0.0, 0.0, 1.0)))
                bone.use_deform = False
                if previous is not None:
                    bone.parent = previous
                    bone.use_connect = True
                previous = bone
            for index in range(segments):
                frame = edit.new(f"frame_{side}_{index:03d}")
                frame.head = world_port + Vector((0.0, -index * unit, 0.0))
                frame.tail = frame.head + Vector((0.03, 0.0, 0.0))
                frame.align_roll(Vector((0.0, 0.0, 1.0)))
                frame.use_deform = False
                frame.parent = edit[f"ik_{side}_{index:03d}"]
                frame.use_connect = False
        bpy.ops.object.mode_set(mode="OBJECT")
        for side in props_mod.DEFUSER_CABLE_SIDES:
            constraint = helper.pose.bones[f"ik_{side}_{segments - 1:03d}"].constraints.new("SPLINE_IK")
            constraint.name = "Cable Spline IK"
            constraint.target = curves[side]
            constraint.chain_count = segments
            constraint.use_curve_radius = False
            constraint.use_even_divisions = False
            constraint.xz_scale_mode = "NONE"
            constraint.y_scale_mode = "FIT_CURVE"
        for side in props_mod.DEFUSER_CABLE_SIDES:
            for index in range(segments):
                pose_bone = root.pose.bones.get(f"cable_{side}{index:03d}")
                if pose_bone is None:
                    continue
                copy = pose_bone.constraints.new("COPY_TRANSFORMS")
                copy.name = "CS2 Defuser Cable"
                copy.target = helper
                copy.subtarget = f"frame_{side}_{index:03d}"
                copy.target_space = "WORLD"
                copy.owner_space = "WORLD"
    finally:
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in selected:
            if obj.name in view_layer.objects:
                obj.select_set(True)
        view_layer.objects.active = active
        if previous_mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode=previous_mode)
            except RuntimeError:
                pass


def ensure_defuser_rig(context: bpy.types.Context, root: bpy.types.Object) -> bool:
    """Build the Bezier curves, hooks, sag helpers and Spline IK drives for a defuser's cables."""
    if not defuser_is(root) or root.type != "ARMATURE":
        return False
    if _defuser_part(root, "curve_a") is not None and _defuser_part(root, "rig") is not None:
        return True
    layout = _cable_layout(root)
    if layout is None:
        return False
    owner = _defuser_owner(root)
    collection = (root.users_collection or [context.scene.collection])[0]
    context.view_layer.update()
    arm_world = root.matrix_world.copy()
    tip_local = _cable_tip_local(root, layout)

    target_pos = arm_world @ tip_local
    target = _new_empty(context, collection, "defuser.cable_target", target_pos, owner, "target", size=0.06, display="SPHERE")
    ports = {}
    for side in props_mod.DEFUSER_CABLE_SIDES:
        port_local = layout[side][0]
        port = _new_empty(context, collection, f"defuser.cable_port_{side}", arm_world @ port_local, owner, f"port_{side}", size=0.035)
        _parent_to_bone(port, root, props_mod.DEFUSER_BODY_BONE, Matrix.Translation(port_local))
        ports[side] = port

    curves: dict[str, bpy.types.Object] = {}
    sag = defuser_sag(root)
    drop = sag if defuser_attached(root) else 0.0
    for side in props_mod.DEFUSER_CABLE_SIDES:
        port_world = arm_world @ layout[side][0]
        offset = CABLE_END_OFFSETS[side]
        end_world = target_pos + offset
        points = props_mod.cable_control_points(tuple(port_world), tuple(end_world), 0.0)
        curve = bpy.data.curves.new(_unique_object_name(f"defuser.cable_{side}_curve"), "CURVE")
        curve.dimensions = "3D"
        curve.resolution_u = 12
        curve.bevel_depth = 0.0
        spline = curve.splines.new("BEZIER")
        spline.bezier_points.add(len(points) - 1)
        for index, (point, value) in enumerate(zip(spline.bezier_points, points)):
            point.co = value
            if index == 0:
                point.handle_left_type = "FREE"
                point.handle_right_type = "FREE"
                point.handle_left = point.co + Vector((0.0, DEFUSER_PORT_HANDLE * 0.5, 0.0))
                point.handle_right = point.co + Vector((0.0, -DEFUSER_PORT_HANDLE, 0.0))
            else:
                point.handle_left_type = "AUTO"
                point.handle_right_type = "AUTO"
        curve_obj = bpy.data.objects.new(curve.name, curve)
        collection.objects.link(curve_obj)
        curve_obj.hide_render = True
        curve_obj[DEFUSER_RIG_PROP] = owner
        curve_obj[DEFUSER_PART_PROP] = f"curve_{side}"
        _add_curve_hook(curve_obj, "Start", root, [0, 1, 2], arm_world.inverted())
        _add_curve_hook(curve_obj, "End", target, [6, 7, 8], Matrix.Translation(offset - end_world))
        for mid_index, fraction in enumerate(CABLE_MID_FRACTIONS):
            chord = Vector(points[mid_index + 1])
            mid = _new_empty(
                context,
                collection,
                f"defuser.cable_{side}_mid{mid_index + 1}",
                chord,
                owner,
                f"mid_{side}_{mid_index + 1}",
                size=0.03,
            )
            from_port = mid.constraints.new("COPY_LOCATION")
            from_port.name = "From Port"
            from_port.target = ports[side]
            from_port.target_space = "WORLD"
            from_port.owner_space = "WORLD"
            from_port.influence = 1.0
            along = mid.constraints.new("COPY_LOCATION")
            along.name = "Along Cable"
            along.target = target
            along.target_space = "WORLD"
            along.owner_space = "WORLD"
            along.influence = fraction
            indices = [3 * (mid_index + 1) + step for step in range(3)]
            _add_curve_hook(
                curve_obj,
                f"Mid {mid_index + 1}",
                mid,
                indices,
                Matrix.Translation(-(chord + Vector((0.0, 0.0, drop)))),
            )
        curves[side] = curve_obj

    helper_data = bpy.data.armatures.new(_unique_object_name("defuser.cable_rig"))
    helper = bpy.data.objects.new(helper_data.name, helper_data)
    collection.objects.link(helper)
    helper.hide_render = True
    helper.display_type = "WIRE"
    helper[DEFUSER_RIG_PROP] = owner
    helper[DEFUSER_PART_PROP] = "rig"
    _build_cable_helper(context, root, helper, layout, curves)
    for side in props_mod.DEFUSER_CABLE_SIDES:
        _defuser_part(root, f"mid_{side}_1").hide_set(True)
        _defuser_part(root, f"port_{side}").hide_set(True)
    helper.hide_set(True)
    root.update_tag()
    _apply_defuser_sag(root)
    context.view_layer.update()
    return True


def _apply_defuser_sag(root: bpy.types.Object) -> None:
    """Drop each cable's middle point so it hangs the stored sag below the straight chord."""
    sag = defuser_sag(root)
    drop = sag if defuser_attached(root) else 0.0
    for side in props_mod.DEFUSER_CABLE_SIDES:
        curve_obj = _defuser_part(root, f"curve_{side}")
        if curve_obj is None or curve_obj.type != "CURVE" or not curve_obj.data.splines:
            continue
        points = curve_obj.data.splines[0].bezier_points
        for modifier in curve_obj.modifiers:
            if modifier.type != "HOOK" or modifier.name != "Mid 1" or len(points) < 3:
                continue
            chord = points[1].co.copy()
            modifier.matrix_inverse = Matrix.Translation(-(chord + Vector((0.0, 0.0, drop))))
        curve_obj.update_tag()


def set_defuser_sag(root: bpy.types.Object, sag) -> float:
    """Change the stored Cable Sag for one defuser and move its curve control points live."""
    if not defuser_is(root):
        return props_mod.DEFAULT_CABLE_SAG
    value = props_mod.clamp_cable_sag(sag)
    root[DEFUSER_SAG_PROP] = float(value)
    if _defuser_part(root, "curve_a") is not None:
        _apply_defuser_sag(root)
    return value


def set_defusers_sag(context: bpy.types.Context, sag) -> int:
    """Apply the Cable Sag slider value to every defuser in the scene."""
    changed = 0
    for root in prop_roots():
        if defuser_is(root):
            set_defuser_sag(root, sag)
            changed += 1
    if context is not None:
        context.view_layer.update()
    return changed


def _agent_hand_frame(session: Session, agent: bpy.types.Object) -> Matrix:
    """The agent's left-hand grip frame in armature space, from its real weapon_hand_l point."""
    hand = _bone(agent, props_mod.DEFUSER_HAND_BONE)
    if hand is None:
        raise RuntimeError(f"{agent.name} has no '{props_mod.DEFUSER_HAND_BONE}' hand bone.")
    key = str(agent.get(importer.AGENT_KEY_PROP, ""))
    if key:
        try:
            from . import attachments as attachments_mod

            model = session.agent(key)
            point = session.model_attachments(model.model_path).get("weapon_hand_l")
            if point is not None and _bone(agent, point.parent_bone) is not None:
                return attachments_mod.attachment_matrix(attachments_mod._agent_glb(session, agent), point)
        except Exception:
            pass
    return hand.matrix_local.copy()


def _defuser_grip_local() -> Matrix:
    return Matrix.Translation(DEFUSER_GRIP_OFFSET) @ DEFUSER_GRIP_TILT.to_matrix().to_4x4()


def _hand_grip_matrix(session: Session, agent: bpy.types.Object) -> Matrix:
    """Where the multimeter root sits, in the agent armature's rest space."""
    return _agent_hand_frame(session, agent) @ _defuser_grip_local()


def _cable_target_ground(agent: bpy.types.Object) -> Vector:
    """A spot on the floor in front of the crouched agent, where the cables rest with no C4."""
    point = agent.matrix_world @ Vector((-0.05, -0.78, 0.0))
    return Vector((point.x, point.y, props_mod.DEFUSER_TARGET_GROUND_Z))


def _place_target_in_front(context: bpy.types.Context, root: bpy.types.Object, agent: bpy.types.Object) -> None:
    target = defuser_target(root)
    if target is None:
        return
    target.parent = None
    target.matrix_parent_inverse.identity()
    target.matrix_world = Matrix.Translation(_cable_target_ground(agent))
    if DEFUSER_C4_PROP in root.keys():
        del root[DEFUSER_C4_PROP]


def _place_target_at_rest(context: bpy.types.Context, root: bpy.types.Object) -> None:
    target = defuser_target(root)
    if target is None:
        return
    layout = _cable_layout(root)
    if layout is None:
        return
    target.parent = None
    target.matrix_parent_inverse.identity()
    target.matrix_world = Matrix.Translation(root.matrix_world @ _cable_tip_local(root, layout))
    if DEFUSER_C4_PROP in root.keys():
        del root[DEFUSER_C4_PROP]


def _c4_plug_world(c4_root: bpy.types.Object, near_world: Vector) -> Vector:
    """Top of the C4 nearest `near_world`, in root space, where the two probes plug in."""
    points = []
    for obj in [c4_root, *c4_root.children_recursive]:
        if obj.type != "MESH" or obj.data is None or not obj.data.vertices or obj.get(PROP_LED_PROP):
            continue
        if obj.hide_render or obj.hide_get():
            continue
        if "screen" in obj.name.casefold():
            continue
        to_root = c4_root.matrix_world.inverted() @ obj.matrix_world
        points.extend(to_root @ vertex.co for vertex in obj.data.vertices)
    if not points:
        return Vector(near_world)
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    near_local = c4_root.matrix_world.inverted() @ near_world
    x = min(max(near_local.x, low.x + C4_PLUG_MARGIN), high.x - C4_PLUG_MARGIN)
    y = min(max(near_local.y, low.y + C4_PLUG_MARGIN), high.y - C4_PLUG_MARGIN)
    z = high.z + C4_PLUG_HEIGHT
    return c4_root.matrix_world @ Vector((x, y, z))


def connect_defuser_to_c4(context: bpy.types.Context, root, c4_root=None) -> bool:
    """Snap the cable target onto the C4 and parent it there so the cables follow the bomb."""
    if not defuser_is(root):
        return False
    if c4_root is None:
        c4_root = preferred_c4(defuser_agent(root))
    if c4_root is None:
        return False
    ensure_defuser_rig(context, root)
    target = defuser_target(root)
    if target is None:
        return False
    context.view_layer.update()
    plug = _c4_plug_world(c4_root, target.matrix_world.translation)
    target.parent = None
    target.matrix_parent_inverse.identity()
    c4_world = c4_root.matrix_world.copy()
    target.matrix_world = Matrix.Translation(plug)
    target.parent = c4_root
    target.matrix_parent_inverse = c4_world.inverted() @ Matrix.Translation(plug)
    target.matrix_basis.identity()
    root[DEFUSER_C4_PROP] = importer.instance_id(c4_root)
    root.update_tag()
    context.view_layer.update()
    return True


def disconnect_defuser_from_c4(context: bpy.types.Context, root) -> bool:
    if not defuser_is(root):
        return False
    target = defuser_target(root)
    connected = DEFUSER_C4_PROP in root.keys()
    if target is not None and target.parent is not None:
        world = target.matrix_world.copy()
        target.parent = None
        target.matrix_parent_inverse.identity()
        target.matrix_world = world
        connected = True
    if DEFUSER_C4_PROP in root.keys():
        del root[DEFUSER_C4_PROP]
    if target is not None:
        target.update_tag()
    if context is not None:
        context.view_layer.update()
    return connected


def release_c4_targets(c4_root) -> None:
    """Unplug any defuser whose cable target is parented to a C4 that is about to be removed."""
    if c4_root is None:
        return
    owner = str(c4_root.get(importer.INSTANCE_PROP, "") or "")
    for root in prop_roots():
        if not defuser_is(root):
            continue
        target = defuser_target(root)
        connected = str(root.get(DEFUSER_C4_PROP, "") or "")
        same_owner = bool(owner and connected == owner)
        if target is not None and (target.parent is c4_root or same_owner):
            world = target.matrix_world.copy()
            target.parent = None
            target.matrix_parent_inverse.identity()
            target.matrix_world = world
            target.update_tag()
            if DEFUSER_C4_PROP in root.keys():
                del root[DEFUSER_C4_PROP]
        elif same_owner and DEFUSER_C4_PROP in root.keys():
            del root[DEFUSER_C4_PROP]


def auto_connect_defusers(context: bpy.types.Context, c4_root) -> None:
    """Plug every in-hand defuser whose cables are not already on a C4 into this new C4."""
    if c4_root is None:
        return
    for root in prop_roots():
        if not defuser_is(root) or not defuser_attached(root):
            continue
        existing = defuser_c4(root)
        if existing is not None:
            continue
        connect_defuser_to_c4(context, root, c4_root)


def attach_defuser(context: bpy.types.Context, session: Session, root, agent, sag=None) -> bool:
    """Put the handheld defuser in the agent's left hand and run its cables to the C4 or the floor."""
    if not defuser_is(root) or root.type != "ARMATURE":
        return False
    if agent is None or agent.type != "ARMATURE" or _bone(agent, props_mod.DEFUSER_HAND_BONE) is None:
        return False
    ensure_defuser_rig(context, root)
    grip = _hand_grip_matrix(session, agent)
    if not _parent_to_bone(root, agent, props_mod.DEFUSER_HAND_BONE, grip):
        return False
    root[DEFUSER_AGENT_PROP] = importer.instance_id(agent)
    if sag is not None:
        root[DEFUSER_SAG_PROP] = float(props_mod.clamp_cable_sag(sag))
    elif DEFUSER_SAG_PROP not in root.keys():
        root[DEFUSER_SAG_PROP] = float(props_mod.DEFAULT_CABLE_SAG)
    context.view_layer.update()
    _place_target_in_front(context, root, agent)
    context.view_layer.update()
    c4_root = preferred_c4(agent)
    if c4_root is not None:
        connect_defuser_to_c4(context, root, c4_root)
    _apply_defuser_sag(root)
    root.update_tag()
    context.view_layer.update()
    return True


def load_defuse_pose(
    context: bpy.types.Context,
    session: Session,
    agent: bpy.types.Object,
    *,
    standing: bool = False,
) -> str:
    """Put the agent into CS2's weapon-aware defuse clip so the handheld multimeter sits naturally."""
    if agent is None or agent.type != "ARMATURE" or importer.is_viewmodel_arms(agent):
        raise RuntimeError("Select a third-person agent first.")
    clips = session.catalog().get("clips", [])
    held = importer.held_weapon_root(agent)
    held_key = str(held.get(targets.WEAPON_KEY_PROP, "") or "") if held is not None else ""
    held_kind = ""
    if held_key:
        for row in session.catalog().get("weapons", ()):
            if row.get("key") == held_key:
                held_kind = str(row.get("kind", "") or "")
                break
        if not held_kind and held_key.startswith("knife"):
            held_kind = "knife"
    chosen = props_mod.choose_defuse_clip(clips, held_key, held_kind, standing=standing)
    if not chosen:
        raise RuntimeError("No defuse animation clip was found in the game files.")
    action = importer.load_clip(context, session, agent, chosen)
    start = int(round(action.frame_range[0]))
    end = int(round(action.frame_range[1]))
    context.scene.frame_set(min(end, start + 10))
    context.view_layer.update()
    for root in prop_roots():
        if not defuser_is(root):
            continue
        owner_agent = defuser_agent(root)
        if owner_agent is None:
            attach_defuser(context, session, root, agent)
            continue
        if owner_agent is agent:
            ensure_defuser_rig(context, root)
            _parent_to_bone(root, agent, props_mod.DEFUSER_HAND_BONE, _hand_grip_matrix(session, agent))
            if defuser_c4(root) is None:
                c4_root = preferred_c4(agent)
                if c4_root is not None:
                    connect_defuser_to_c4(context, root, c4_root)
                else:
                    _place_target_in_front(context, root, agent)
            _apply_defuser_sag(root)
            root.update_tag()
    context.view_layer.update()
    return chosen


def detach_defuser(context: bpy.types.Context, root) -> bool:
    """Take the multimeter out of the agent's hand and stand it on the floor with its cables flat."""
    if not defuser_is(root):
        return False
    agent = defuser_agent(root)
    disconnect_defuser_from_c4(context, root)
    root.parent = None
    root.parent_type = "OBJECT"
    root.parent_bone = ""
    base = Vector((0.0, 0.0, 0.0))
    if agent is not None:
        point = agent.matrix_world @ Vector((0.55, -0.5, 0.0))
        base = Vector((point.x, point.y, 0.0))
    root.matrix_world = Matrix.Translation(base) @ _rest_floor_matrix(root)
    root.matrix_parent_inverse.identity()
    if DEFUSER_AGENT_PROP in root.keys():
        del root[DEFUSER_AGENT_PROP]
    _place_target_at_rest(context, root)
    _apply_defuser_sag(root)
    root.update_tag()
    context.view_layer.update()
    return True


# --------------------------------------------------------------------------- #
# character detail layer (chicken combs, wattles, beaks and eye rings)
# --------------------------------------------------------------------------- #
def _load_colour_texture(session: Session, texture_path: str) -> bpy.types.Image:
    path = session.texture(texture_path)
    image = bpy.data.images.load(str(path), check_existing=True)
    image.colorspace_settings.name = "sRGB"
    image.alpha_mode = "CHANNEL_PACKED"
    if image.packed_file is None:
        image.pack()
    return image


def _apply_detail_layer(session: Session, material: bpy.types.Material | None) -> bool:
    """Multiply a `csgo_character` material's `g_tDetail` colour atlas over its base colour.

    Source2Viewer's glTF export only carries `g_tColor`; `g_tDetail` (which
    holds the real red comb, yellow beak, eye rings and feet of the chicken)
    is dropped. The game shader samples it through the material's detail UV
    transform and multiplies it over the neutral base colour.
    """
    vmat = material.get("vmat") if material is not None else None
    if vmat is None or material.node_tree is None:
        return False
    try:
        flat = eyes_core.flatten_vmat_prop(vmat)[2]
    except Exception:
        return False
    layer = props_mod.detail_layer(flat)
    if layer is None or layer.blend <= 0.0:
        return False
    tree = material.node_tree
    shader = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
    if shader is None:
        return False
    if any(node.get("cs2rig_detail_layer") for node in tree.nodes):
        return False
    base_input = shader.inputs["Base Color"]
    base_socket = base_input.links[0].from_socket if base_input.is_linked else None
    x, y = shader.location.x, shader.location.y
    uv = tree.nodes.new("ShaderNodeTexCoord")
    uv.location = (x - 920, y + 340)
    # Explicit uv * scale + offset (Mapping node ordering differs between modes).
    mapping = tree.nodes.new("ShaderNodeVectorMath")
    mapping.operation = "MULTIPLY_ADD"
    mapping.location = (x - 720, y + 340)
    mapping.inputs[1].default_value = (layer.scale[0], layer.scale[1], 1.0)
    mapping.inputs[2].default_value = (layer.location[0], layer.location[1], 0.0)
    detail = tree.nodes.new("ShaderNodeTexImage")
    detail.location = (x - 460, y + 340)
    detail.image = _load_colour_texture(session, layer.texture)
    detail.extension = "REPEAT"
    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.clamp_result = True
    mix.location = (x - 180, y + 320)
    mix.label = "Detail"
    mix.inputs[0].default_value = layer.blend
    tree.links.new(uv.outputs["UV"], mapping.inputs[0])
    tree.links.new(mapping.outputs["Vector"], detail.inputs["Vector"])
    if base_socket is not None:
        tree.links.new(base_socket, mix.inputs[6])
    else:
        mix.inputs[6].default_value = tuple(base_input.default_value)
    tree.links.new(detail.outputs["Color"], mix.inputs[7])
    tree.links.new(mix.outputs[2], base_input)
    for node in (uv, mapping, detail, mix):
        node["cs2rig_detail_layer"] = True
    return True


def _apply_detail_layers(session: Session, objects) -> int:
    seen: set[int] = set()
    applied = 0
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is None or id(material) in seen:
                continue
            seen.add(id(material))
            if _apply_detail_layer(session, material):
                applied += 1
    return applied


# --------------------------------------------------------------------------- #
# chicken skins (materials/models/chicken/*.vmat_c)
# --------------------------------------------------------------------------- #
def _is_default_vtex(path: str) -> bool:
    low = path.replace("\\", "/").strip().lower()
    return not low or "/default/default_" in low or low.startswith("materials/default/")


def _compile_vtex(path: str) -> str:
    norm = path.replace("\\", "/").strip().lstrip("/")
    return norm if norm.endswith("_c") else norm + "_c"


def _load_packed_image(png_path: Path, *, colorspace: str = "sRGB", unique_name: str = "") -> bpy.types.Image:
    image = bpy.data.images.load(str(png_path), check_existing=False)
    if unique_name:
        image.name = unique_name
    try:
        image.colorspace_settings.name = colorspace
    except (TypeError, ValueError):
        pass
    if colorspace == "sRGB":
        image.alpha_mode = "CHANNEL_PACKED"
    if image.packed_file is None:
        try:
            image.pack()
        except RuntimeError:
            pass
    return image


def _read_skin_material_values(session: Session, material_path: str) -> dict:
    try:
        return session.material(material_path)
    except Exception:
        compiled = material_path.replace("\\", "/").lstrip("/")
        if not compiled.endswith("_c"):
            compiled += "_c"
        dump = finish_mod.split_dump(session.converter.dump(session.install.main_package, compiled))
        key = compiled.removesuffix("_c")
        if key in dump:
            return finish_mod.material_values(dump[key])
        return finish_mod.material_values(next(iter(dump.values()))) if dump else {}


def _export_skin_texture(session: Session, vtex_path: str, skin_dir: Path) -> Path | None:
    if not isinstance(vtex_path, str) or _is_default_vtex(vtex_path):
        return None
    compiled = _compile_vtex(vtex_path)
    try:
        return session.converter.export_texture(session.install.main_package, compiled, skin_dir, ".png")
    except Exception:
        return None


def _strip_detail_layer(tree: bpy.types.NodeTree, shader: bpy.types.Node) -> None:
    """Remove any previously wired `cs2rig_detail_layer` nodes and restore direct Base Color."""
    detail_nodes = [node for node in tree.nodes if node.get("cs2rig_detail_layer")]
    if not detail_nodes:
        return
    base_input = shader.inputs.get("Base Color")
    mix_node = next((node for node in detail_nodes if node.type == "MIX"), None)
    upstream_socket = None
    if mix_node is not None and len(mix_node.inputs) > 6 and mix_node.inputs[6].is_linked:
        upstream_socket = mix_node.inputs[6].links[0].from_socket
    for node in detail_nodes:
        tree.nodes.remove(node)
    if base_input is not None and upstream_socket is not None:
        tree.links.new(upstream_socket, base_input)


def _attach_detail_layer_from_png(
    tree: bpy.types.NodeTree,
    shader: bpy.types.Node,
    layer: props_mod.DetailLayer,
    detail_png: Path,
    skin_key: str,
) -> bool:
    base_input = shader.inputs.get("Base Color")
    if base_input is None:
        return False
    base_socket = base_input.links[0].from_socket if base_input.is_linked else None
    x, y = shader.location.x, shader.location.y
    uv = tree.nodes.new("ShaderNodeTexCoord")
    uv.location = (x - 920, y + 340)
    mapping = tree.nodes.new("ShaderNodeVectorMath")
    mapping.operation = "MULTIPLY_ADD"
    mapping.location = (x - 720, y + 340)
    mapping.inputs[1].default_value = (layer.scale[0], layer.scale[1], 1.0)
    mapping.inputs[2].default_value = (layer.location[0], layer.location[1], 0.0)
    detail = tree.nodes.new("ShaderNodeTexImage")
    detail.location = (x - 460, y + 340)
    detail.image = _load_packed_image(detail_png, colorspace="sRGB", unique_name=f"{skin_key}_detail")
    detail.extension = "REPEAT"
    mix = tree.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.clamp_result = True
    mix.location = (x - 180, y + 320)
    mix.label = "Detail"
    mix.inputs[0].default_value = layer.blend
    tree.links.new(uv.outputs["UV"], mapping.inputs[0])
    tree.links.new(mapping.outputs["Vector"], detail.inputs["Vector"])
    if base_socket is not None:
        tree.links.new(base_socket, mix.inputs[6])
    else:
        mix.inputs[6].default_value = tuple(base_input.default_value)
    tree.links.new(detail.outputs["Color"], mix.inputs[7])
    tree.links.new(mix.outputs[2], base_input)
    for node in (uv, mapping, detail, mix):
        node["cs2rig_detail_layer"] = True
    return True


def _find_image_node_for_socket(socket) -> bpy.types.Node | None:
    if socket is None or not socket.is_linked:
        return None
    visited: set[int] = set()
    stack = [socket.links[0].from_node]
    while stack:
        node = stack.pop()
        if id(node) in visited:
            continue
        visited.add(id(node))
        if node.type == "TEX_IMAGE":
            return node
        for inp in node.inputs:
            if inp.is_linked:
                stack.append(inp.links[0].from_node)
    return None


def _is_orm_node(node: bpy.types.Node, shader: bpy.types.Node) -> bool:
    """True when `node` feeds Metallic or Roughness (channel-packed glTF ORM image)."""
    for sock_name in ("Metallic", "Roughness"):
        if _find_image_node_for_socket(shader.inputs.get(sock_name)) is node:
            return True
    return False


def apply_chicken_skin(
    session: Session,
    root: bpy.types.Object,
    skin: props_mod.ChickenSkin,
) -> bool:
    """Apply a CS2 chicken skin `.vmat_c` onto an imported chicken prop using a unique material copy."""
    if root is None or skin is None:
        return False
    values = _read_skin_material_values(session, skin.material_path)
    color_vtex = values.get("g_tColor")
    if not isinstance(color_vtex, str) or not color_vtex.strip():
        raise RuntimeError(f"Chicken skin '{skin.label}' has no g_tColor texture in {skin.material_path}.")

    skin_dir = session.cache.version_dir / "chicken_skins" / skin.key
    color_png = _export_skin_texture(session, color_vtex, skin_dir)
    if color_png is None or not color_png.is_file():
        raise RuntimeError(f"Could not export base color texture for chicken skin '{skin.label}'.")

    normal_png = _export_skin_texture(session, values.get("g_tNormal", ""), skin_dir)
    ao_png = _export_skin_texture(session, values.get("g_tAmbientOcclusion", ""), skin_dir)
    detail = props_mod.detail_layer(values)
    detail_png = _export_skin_texture(session, detail.texture, skin_dir) if (detail is not None and detail.blend > 0.0) else None

    meshes = [obj for obj in [root, *root.children_recursive] if obj.type == "MESH"]
    copied: dict[int, bpy.types.Material] = {}
    displaced: list[bpy.types.Material] = []
    applied = False

    for obj in meshes:
        for slot in obj.material_slots:
            orig = slot.material
            if orig is None:
                continue
            if id(orig) in copied:
                slot.material = copied[id(orig)]
                continue
            mat = orig.copy()
            mat.name = f"{skin.key}"
            copied[id(orig)] = mat
            displaced.append(orig)
            slot.material = mat
            if mat.node_tree is None:
                continue
            tree = mat.node_tree
            shader = next((node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
            if shader is None:
                continue
            _strip_detail_layer(tree, shader)

            # Update Base Color texture node (creating one if missing).
            base_input = shader.inputs.get("Base Color")
            base_node = _find_image_node_for_socket(base_input)
            if base_node is None:
                base_node = next(
                    (n for n in tree.nodes if n.type == "TEX_IMAGE" and n.label.upper() == "BASE COLOR"),
                    None,
                )
            if base_node is None:
                base_node = tree.nodes.new("ShaderNodeTexImage")
                base_node.label = "BASE COLOR"
                base_node.location = (shader.location.x - 420, shader.location.y + 220)
            base_node.image = _load_packed_image(color_png, colorspace="sRGB", unique_name=f"{skin.key}_color")
            if base_input is not None:
                tree.links.new(base_node.outputs["Color"], base_input)

            # Update Normal Map texture node when present.
            if normal_png is not None and normal_png.is_file():
                norm_node = _find_image_node_for_socket(shader.inputs.get("Normal"))
                if norm_node is None:
                    norm_node = next(
                        (n for n in tree.nodes if n.type == "TEX_IMAGE" and n.label.upper() == "NORMAL MAP"),
                        None,
                    )
                if norm_node is not None:
                    norm_node.image = _load_packed_image(normal_png, colorspace="Non-Color", unique_name=f"{skin.key}_normal")

            # Update standalone AO texture node only when not shared with Metallic/Roughness ORM.
            if ao_png is not None and ao_png.is_file():
                ao_node = next(
                    (
                        n
                        for n in tree.nodes
                        if n.type == "TEX_IMAGE"
                        and n.label.upper() == "OCCLUSION"
                        and not _is_orm_node(n, shader)
                    ),
                    None,
                )
                if ao_node is not None:
                    ao_node.image = _load_packed_image(ao_png, colorspace="Non-Color", unique_name=f"{skin.key}_ao")

            if detail is not None and detail.blend > 0.0 and detail_png is not None and detail_png.is_file():
                _attach_detail_layer_from_png(tree, shader, detail, detail_png, skin.key)
            elif props_mod.DETAIL_TEXTURE not in values:
                # Some CS2 chicken skin .vmat files omit g_tDetail entirely; keep the breed's default face atlas.
                _apply_detail_layer(session, mat)

            applied = True

    # Purge replaced original GLB materials and their freed images so skinned
    # chicken import/remove leaves zero orphan datablocks behind.
    freed_images: list[bpy.types.Image] = []
    for orig in displaced:
        if orig.users != 0 or orig.library is not None:
            continue
        if orig.node_tree is not None:
            for node in orig.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None and node.image not in freed_images:
                    freed_images.append(node.image)
        try:
            bpy.data.materials.remove(orig)
        except Exception:
            pass
    for img in freed_images:
        if img.library is None and img.users == 0:
            try:
                bpy.data.images.remove(img)
            except Exception:
                pass

    if applied:
        root[CHICKEN_SKIN_PROP] = skin.key
        state = prop_state(root)
        if state is not None:
            root[PROP_STATE_PROP] = props_mod.serialize_state(
                props_mod.PropState(key=state.key, label=skin.label, model=state.model, code=state.code)
            )
    return applied


# --------------------------------------------------------------------------- #
# import
# --------------------------------------------------------------------------- #
def import_prop(
    context: bpy.types.Context,
    session: Session,
    prop_key: str,
    *,
    skin: props_mod.ChickenSkin | None = None,
) -> bpy.types.Object:
    """Bring one CS2 utility model into the scene, upright, on the floor, in its own collection."""
    prop = next((item for item in available_props(session) if item.key == prop_key), None)
    if prop is None:
        raise RuntimeError(f"The game files do not hold the {prop_key} model.")
    agent = targets.find_agent_armature(context.active_object, context.selected_objects, context.scene.objects)
    glb = _export(session, prop)
    label = skin.label if skin is not None else prop.label
    objects, root, collection = _import_group(context, glb, label)
    if skin is None:
        _apply_detail_layers(session, objects)
    meshes = [obj for obj in objects if obj.type == "MESH"]
    _hide_unwanted(meshes)
    for obj in meshes:
        part = _prop_part(obj.name)
        obj.name = f"{prop.key}.{part}"
        obj[ROLE_PROP] = PROP_ROLE
        obj[PROP_KEY_PROP] = prop.key
        obj[targets.BODY_KIND_PROP] = targets.weapon_body_kind(part)
    root.name = f"{skin.key}.prop" if skin is not None else f"{prop.key}.prop"
    root[ROLE_PROP] = PROP_ROLE
    root[PROP_KEY_PROP] = prop.key
    root[PROP_ROOT_PROP] = True
    root[importer.INSTANCE_PROP] = uuid.uuid4().hex
    collection[PROP_KEY_PROP] = prop.key

    _ground(context, root, objects)

    state = props_mod.state_for(prop)
    root[PROP_STATE_PROP] = props_mod.serialize_state(state)
    if skin is not None:
        apply_chicken_skin(session, root, skin)
    if prop.is_c4:
        _build_c4_led(context, root, prop.key, state.code)

    if prop.key == DEFUSER_KEY:
        window_manager = getattr(context, "window_manager", None)
        sag = getattr(window_manager, "cs2rig_cable_sag", props_mod.DEFAULT_CABLE_SAG) if window_manager is not None else props_mod.DEFAULT_CABLE_SAG
        root[DEFUSER_SAG_PROP] = float(props_mod.clamp_cable_sag(sag))
        ensure_defuser_rig(context, root)
        if agent is not None:
            attach_defuser(context, session, root, agent)
    elif prop.is_c4:
        auto_connect_defusers(context, root)

    importer._make_active(context, root)
    context.view_layer.update()
    return root


# --------------------------------------------------------------------------- #
# C4 LED
# --------------------------------------------------------------------------- #
def _vmat_name(material: bpy.types.Material | None) -> str:
    if material is None:
        return ""
    try:
        return str(material["vmat"]["Name"])
    except (TypeError, KeyError):
        return ""


def _screen_slot(obj: bpy.types.Object, material_mark: str) -> int | None:
    for index, material in enumerate(obj.data.materials):
        if material_mark in _vmat_name(material) or material_mark in (material.name if material else ""):
            return index
    return None


def _c4_screen(root: bpy.types.Object) -> tuple[bpy.types.Object | None, int | None]:
    """The C4's own display mesh: the separate screen part, or whatever uses the digits material."""
    meshes = [obj for obj in [root, *root.children_recursive] if obj.type == "MESH"]
    for obj in meshes:
        if "screen" in obj.name.casefold():
            slot = _screen_slot(obj, C4_DISPLAY_MATERIAL)
            return obj, slot if slot is not None else (0 if obj.data.materials else None)
    for obj in meshes:
        slot = _screen_slot(obj, C4_DISPLAY_MATERIAL)
        if slot is not None:
            return obj, slot
    return None, None


def _face_bounds(root, screen, slot):
    """Low, high, outward normal, and UV +u/+v directions of the screen's faces, in the root's space."""
    mesh = screen.data
    indices = [poly.index for poly in mesh.polygons if slot is None or poly.material_index == slot]
    if not indices:
        return None
    to_root = root.matrix_world.inverted() @ screen.matrix_world
    points = [to_root @ mesh.vertices[index].co for poly in indices for index in mesh.polygons[poly].vertices]
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    normal = Vector((0.0, 0.0, 0.0))
    uv_u = Vector((0.0, 0.0, 0.0))
    uv_v = Vector((0.0, 0.0, 0.0))
    uv_layer = mesh.uv_layers.active
    for poly_index in indices:
        poly = mesh.polygons[poly_index]
        normal += to_root.to_3x3() @ poly.normal
        if uv_layer is None or len(poly.loop_indices) < 3:
            continue
        loops = poly.loop_indices
        l0 = loops[0]
        p0 = to_root @ mesh.vertices[mesh.loops[l0].vertex_index].co
        t0 = uv_layer.data[l0].uv
        for step in range(1, len(loops) - 1):
            l1, l2 = loops[step], loops[step + 1]
            p1 = to_root @ mesh.vertices[mesh.loops[l1].vertex_index].co
            p2 = to_root @ mesh.vertices[mesh.loops[l2].vertex_index].co
            t1, t2 = uv_layer.data[l1].uv, uv_layer.data[l2].uv
            dp1, dp2 = p1 - p0, p2 - p0
            du1, dv1 = t1.x - t0.x, t1.y - t0.y
            du2, dv2 = t2.x - t0.x, t2.y - t0.y
            det = du1 * dv2 - du2 * dv1
            if abs(det) <= 1e-10:
                continue
            sign = 1.0 if det > 0.0 else -1.0
            uv_u += (dp1 * dv2 - dp2 * dv1) * sign
            uv_v += (dp2 * du1 - dp1 * du2) * sign
    if normal.length < 1e-8:
        normal = Vector((0.0, 0.0, 1.0))
    return low, high, normal.normalized(), uv_u, uv_v


def _led_image(owner: str, code: str) -> bpy.types.Image:
    name = f"CS2 C4 LED {owner[:8]}"
    image = bpy.data.images.get(name)
    if image is None:
        image = bpy.data.images.new(name, props_mod.C4_LED_WIDTH, props_mod.C4_LED_HEIGHT, alpha=False, float_buffer=False)
        image[LED_IMAGE_PROP] = owner
        image.colorspace_settings.name = "sRGB"
    image.pixels.foreach_set(props_mod.c4_led_pixels_array(code))
    image.update()
    if image.packed_file is None:
        try:
            image.pack()
        except RuntimeError:
            pass
    return image


def _led_material(owner: str, image: bpy.types.Image) -> bpy.types.Material:
    name = f"CS2 C4 LED {owner[:6]}"
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    material[LED_MATERIAL_PROP] = owner
    if bpy.app.version < (5, 0, 0):
        material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.location = (100, 0)
    emission.inputs["Strength"].default_value = C4_LED_STRENGTH
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Closest"
    texture.location = (-250, 0)
    tree.links.new(texture.outputs["Color"], emission.inputs["Color"])
    tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    return material


def _black_backing(material: bpy.types.Material | None, owner: str) -> bpy.types.Material:
    """A matte black copy of the game display, so the model's own digits never show through."""
    backing = bpy.data.materials.new(f"{material.name if material else 'C4 display'}.led_backing")
    backing[LED_BACKING_PROP] = owner
    if bpy.app.version < (5, 0, 0):
        backing.use_nodes = True
    tree = backing.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = (0.004, 0.004, 0.005, 1.0)
    shader.inputs["Roughness"].default_value = 0.35
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return backing


def _build_c4_led(context: bpy.types.Context, root: bpy.types.Object, key: str, code: str) -> bpy.types.Object | None:
    """Put a crisp, glowing 5x7 LCD of the bomb code on the C4's own screen surface."""
    screen, slot = _c4_screen(root)
    if screen is None:
        print("[cs2rig] the C4 model has no screen, so no LED was added")
        return None
    found = _face_bounds(root, screen, slot)
    if found is None:
        print("[cs2rig] the C4 screen has no faces, so no LED was added")
        return None
    low, high, normal, uv_u, uv_v = found
    size = high - low
    normal_axis = max(range(3), key=lambda axis: abs(normal[axis]))
    others = [axis for axis in range(3) if axis != normal_axis]
    long_axis, short_axis = sorted(others, key=lambda axis: size[axis], reverse=True)

    u = Vector((0.0, 0.0, 0.0))
    u[long_axis] = 1.0
    v = Vector((0.0, 0.0, 0.0))
    v[short_axis] = 1.0
    if uv_u.length > 1e-8 or uv_v.length > 1e-8:
        if uv_u.length > 1e-8 and u.dot(uv_u) < 0.0:
            u.negate()
        if uv_v.length > 1e-8 and v.dot(uv_v) < 0.0:
            v.negate()
    elif u.cross(v).dot(normal) < 0.0:
        u.negate()
    centre = (low + high) * 0.5
    centre[normal_axis] = (
        high[normal_axis] + C4_SCREEN_OFFSET
        if normal[normal_axis] >= 0.0
        else low[normal_axis] - C4_SCREEN_OFFSET
    )
    half_u = size[long_axis] * 0.47
    half_v = size[short_axis] * 0.45

    owner = importer.instance_id(root)
    mesh = bpy.data.meshes.new(LED_NAME)
    vertices = [
        centre - u * half_u - v * half_v,
        centre + u * half_u - v * half_v,
        centre + u * half_u + v * half_v,
        centre - u * half_u + v * half_v,
    ]
    if u.cross(v).dot(normal) < 0.0:
        face = (0, 3, 2, 1)
        uvs = ((0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0))
    else:
        face = (0, 1, 2, 3)
        uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    mesh.from_pydata([tuple(vertex) for vertex in vertices], [], [face])
    mesh.update()
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop, (uu, vv) in zip(mesh.loops, uvs):
        uv_layer.data[loop.index].uv = (uu, vv)

    image = _led_image(owner, code)
    mesh.materials.append(_led_material(owner, image))
    if slot is not None:
        screen.data.materials[slot] = _black_backing(screen.data.materials[slot], owner)

    led = bpy.data.objects.new(LED_NAME, mesh)
    (root.users_collection or [context.scene.collection])[0].objects.link(led)
    led.parent = root
    led.matrix_parent_inverse.identity()
    led.matrix_basis.identity()
    led[ROLE_PROP] = PROP_ROLE
    led[PROP_KEY_PROP] = key
    led[PROP_LED_PROP] = owner
    return led


def setup_c4_weapon(context: bpy.types.Context, root: bpy.types.Object) -> bpy.types.Object | None:
    """Give a held or standalone C4 weapon the same live LED readout as the C4 prop.

    The model's screen material is a dynamic in-game display that exports blank;
    the LED mesh sits flush on its screen and shows CS2's 7355608 code, kept on
    the weapon root so removing or saving the weapon preserves it.
    """
    if root is None or importer.weapon_key(root) != "c4":
        return None
    if root.get(C4_CODE_PROP) in (None, ""):
        root[C4_CODE_PROP] = props_mod.DEFAULT_C4_CODE
    code = props_mod.format_c4_code(root.get(C4_CODE_PROP, ""))
    owner = importer.instance_id(root)
    existing = next(
        (obj for obj in root.children_recursive if obj.type == "MESH" and obj.get(PROP_LED_PROP) == owner),
        None,
    )
    if existing is not None:
        return existing
    return _build_c4_led(context, root, "c4", code)


def update_c4_code(target, text: str) -> bool:
    """Rewrite the C4's LED with a new code, live, and remember it on the prop or held weapon."""
    root = prop_root(target)
    held = _held_c4_root(target) if root is None else None
    if root is not None and root.get(PROP_KEY_PROP) != "c4":
        return False
    if root is None and held is None:
        return False
    source = root if root is not None else held
    owner = importer.instance_id(source)
    code = props_mod.format_c4_code(text)
    images = [image for image in bpy.data.images if image.get(LED_IMAGE_PROP) == owner]
    if images:
        pixels = props_mod.c4_led_pixels_array(code)
        for image in images:
            image.pixels.foreach_set(pixels)
            image.update()
    if root is not None:
        state = prop_state(root)
        if state is not None:
            root[PROP_STATE_PROP] = props_mod.serialize_state(props_mod.PropState(key=state.key, label=state.label, model=state.model, code=code))
    else:
        source[C4_CODE_PROP] = code
    return bool(images)


def cleanup_c4_led(root_or_owner: bpy.types.Object | str | None) -> None:
    """Remove a weapon C4's LED material and image once its objects and meshes are gone."""
    if not root_or_owner:
        return
    owner = root_or_owner if isinstance(root_or_owner, str) else importer.instance_id(root_or_owner)
    _clean_led(owner)


# --------------------------------------------------------------------------- #
# removal
# --------------------------------------------------------------------------- #
def _clean_led(owner: str) -> None:
    for material in [m for m in bpy.data.materials if m.get(LED_MATERIAL_PROP) == owner or m.get(LED_BACKING_PROP) == owner]:
        if material.users == 0:
            bpy.data.materials.remove(material)
    for image in [i for i in bpy.data.images if i.get(LED_IMAGE_PROP) == owner]:
        if image.users == 0:
            bpy.data.images.remove(image)


def remove_prop(target) -> bool:
    """Remove a prop, its cables, LED mesh, materials and images, and its now-empty collection."""
    root = prop_root(target)
    if root is None:
        return False
    if root.get(PROP_KEY_PROP) == "c4":
        release_c4_targets(root)
    # Read INSTANCE_PROP without mutating it (importer.instance_id() would mint a fresh UUID
    # when a Shift+D peer exists, breaking rig helper lookup and leaking unparented helpers).
    owner = str(root.get(importer.INSTANCE_PROP, "") or "")
    group = [root, *root.children_recursive]
    rig_objects = defuser_rig_objects(root)
    if owner and defuser_is(root):
        peers = [
            other
            for other in bpy.data.objects
            if other is not root and defuser_is(other) and other.get(importer.INSTANCE_PROP) == owner
        ]
        if peers:
            # Never delete shared rig helpers that a surviving Shift+D duplicate still references.
            peer_refs: set[int] = set()
            for peer in peers:
                for obj in _defuser_linked_rig_objects(peer, owner):
                    peer_refs.add(obj.as_pointer())
            rig_objects = [obj for obj in rig_objects if obj.as_pointer() not in peer_refs]
    group.extend(obj for obj in rig_objects if obj not in group)
    collections = {collection for obj in group for collection in obj.users_collection}
    meshes = {obj.data for obj in group if obj.type == "MESH" and obj.data is not None}
    armatures = {obj.data for obj in group if obj.type == "ARMATURE" and obj.data is not None}
    curves = {obj.data for obj in group if obj.type == "CURVE" and obj.data is not None}
    materials = {
        slot.material
        for obj in group
        if obj.type == "MESH"
        for slot in obj.material_slots
        if slot.material is not None
    }
    images = {
        node.image
        for material in materials
        if material.node_tree is not None
        for node in material.node_tree.nodes
        if node.type == "TEX_IMAGE" and node.image is not None
    }
    for obj in group:
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for armature in armatures:
        if armature.users == 0:
            bpy.data.armatures.remove(armature)
    for curve in curves:
        if curve.users == 0:
            bpy.data.curves.remove(curve)
    for material in materials:
        if material.users == 0:
            bpy.data.materials.remove(material)
    for image in images:
        if image.users == 0:
            bpy.data.images.remove(image)
    _clean_led(owner)
    scene_collection = bpy.context.scene.collection if bpy.context.scene is not None else None
    for collection in collections:
        if collection == scene_collection:
            continue
        if collection.users == 0 or (not collection.objects and not collection.children):
            bpy.data.collections.remove(collection)
    bpy.context.view_layer.update()
    return True
