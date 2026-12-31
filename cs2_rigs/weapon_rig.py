"""Pose controls for the moving parts of a weapon: magazines, bolts, slides, blades.

The game's weapon skeleton is never edited: every part bone gets a ``CTL_``
control at its rest place and a rest-preserving ``MCH_`` mechanism bone under
it, and the part bone copies the mechanism bone in world space. At rest that
reproduces the game pose exactly (``0.000`` degrees of error), which is what
lets a held weapon stay in the hand while its magazine slides out.

Rig Mode and Clip Mode work as they do on the agent: in Clip Mode the copy
constraints are muted so a weapon clip plays on the raw bones, and switching
back captures the clip's pose onto the controls first, so nothing jumps.

The controls live in the same ``CS2 Controls`` / ``CS2 MCH`` collections the
full-body rig uses, so only controls are visible in Pose Mode.
"""

from __future__ import annotations

import bpy
from mathutils import Vector

from . import importer, rig_layout
from .core import rigdata, weaponrig

CTL = rigdata.CTL
MCH = rigdata.MCH
PROP_CLIP = rigdata.PROP_CLIP

PART_CONSTRAINT = "CS2 Rigs Part"
WEAPON_RIG_VERSION = 1
WEAPON_RIG_VERSION_PROP = "cs2rig_part_rig"


def _root(target) -> bpy.types.Object | None:
    return importer.weapon_root(target)


def _set_active(ob: bpy.types.Object) -> None:
    """Make the weapon the active, visible object, in Object Mode."""
    if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    ob.hide_set(False)
    ob.hide_viewport = False
    bpy.context.view_layer.objects.active = ob
    if not ob.select_get():
        ob.select_set(True)


def parts(target) -> list[weaponrig.Part]:
    """The moving parts of a held or standalone weapon, parents first."""
    root = _root(target)
    if root is None or root.type != "ARMATURE":
        return []
    bones = root.data.bones
    parents = {bone.name: (bone.parent.name if bone.parent is not None else "") for bone in bones}
    return weaponrig.parts_from_bones([bone.name for bone in bones], parents)


def has_rig(target) -> bool:
    root = _root(target)
    return bool(
        root
        and root.type == "ARMATURE"
        and root.get(WEAPON_RIG_VERSION_PROP) == WEAPON_RIG_VERSION
        and any(bone.name.startswith(CTL) for bone in root.data.bones)
    )


def part_count(target) -> int:
    """How many controls the weapon's rig has, or how many it would get."""
    root = _root(target)
    if root is None or root.type != "ARMATURE":
        return 0
    if has_rig(root):
        return sum(1 for bone in root.data.bones if bone.name.startswith(CTL) and (MCH + bone.name[len(CTL):]) in root.data.bones)
    return len(parts(root))


def _game_bone_names(root: bpy.types.Object) -> set[str]:
    return {bone.name for bone in root.data.bones if not bone.name.startswith((CTL, MCH))}


def build(target, make_widgets: bool = True) -> list[str]:
    """Add a control for every moving part of the weapon. Idempotent."""
    root = _root(target)
    if root is None:
        raise RuntimeError("Select a held or standalone weapon first.")
    if root.type != "ARMATURE":
        raise RuntimeError(f"{root.name} has no skeleton, so it has no weapon parts to control.")

    remove(root, quiet=True)
    game_bones = _game_bone_names(root)
    parents = {bone.name: (bone.parent.name if bone.parent is not None else "") for bone in root.data.bones}
    found = weaponrig.parts_from_bones([bone.name for bone in root.data.bones], parents)
    if not found:
        raise RuntimeError(f"{root.name} has no moving parts: every bone of this weapon is a grip or an anchor.")
    part_bones = {part.bone for part in found}

    _set_active(root)
    data = root.data
    rest = {name: data.bones[name].matrix_local.copy() for name in game_bones}
    heads = {name: data.bones[name].head_local.copy() for name in game_bones}
    tails = {name: data.bones[name].tail_local.copy() for name in game_bones}

    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = data.edit_bones
    for part in found:
        if part.bone not in edit_bones:
            continue
        parent_name = parents.get(part.bone, "")
        # Follow the weapon body through the game bone that holds the part, and
        # through the control of the part it hangs from where there is one.
        control_parent = f"{CTL}{parent_name}" if parent_name in part_bones else parent_name
        if control_parent and control_parent not in edit_bones:
            control_parent = ""
        roll_axis = rest[part.bone].to_3x3() @ Vector((0.0, 0.0, 1.0))
        for name in (f"{CTL}{part.bone}", f"{MCH}{part.bone}"):
            bone = edit_bones.new(name)
            bone.head = heads[part.bone]
            bone.tail = tails[part.bone]
            if (bone.tail - bone.head).length < 1e-4:
                bone.tail = bone.head + Vector((0.0, -0.02, 0.0))
            bone.use_deform = False
            bone.use_connect = False
            parent = control_parent or None
            if name.startswith(MCH):
                parent = f"{CTL}{part.bone}"
            if parent:
                bone.parent = edit_bones[parent]
            try:
                bone.align_roll(roll_axis)
            except Exception:
                pass
    bpy.ops.object.mode_set(mode="OBJECT")

    for part in found:
        pose_bone = root.pose.bones.get(part.bone)
        if pose_bone is None:
            continue
        constraint = pose_bone.constraints.new("COPY_TRANSFORMS")
        constraint.name = PART_CONSTRAINT
        constraint.target = root
        constraint.subtarget = f"{MCH}{part.bone}"
        constraint.target_space = "WORLD"
        constraint.owner_space = "WORLD"
        constraint.mix_mode = "REPLACE"

    root[WEAPON_RIG_VERSION_PROP] = WEAPON_RIG_VERSION
    root[PROP_CLIP] = False
    rig_layout.organise(root)
    if make_widgets:
        try:
            rig_layout.add_shapes(root)
        except Exception as exc:  # pragma: no cover - display only
            print(f"[cs2rig] weapon widget setup skipped: {exc}")
    if has_animated_clip(root):
        set_clip_mode(root, True)
    else:
        root.update_tag()
        bpy.context.view_layer.update()
    return [part.bone for part in found]


def _retire_collections(root: bpy.types.Object) -> None:
    """Put the game bones back in no collection, so Remove leaves the weapon as imported."""
    data = root.data
    for name in (rig_layout.COLL_CTRL, rig_layout.COLL_MCH, rig_layout.COLL_DEFORM):
        collection = data.collections.get(name)
        if collection is None:
            continue
        for bone in list(collection.bones):
            collection.unassign(bone)
    rig_layout.cleanup(root)


def remove(target, quiet: bool = False) -> bool:
    """Take the part controls off, leaving the weapon's own skeleton and pose as they were."""
    root = _root(target)
    if root is None or root.type != "ARMATURE":
        return False
    had_rig = has_rig(root) or WEAPON_RIG_VERSION_PROP in root.keys()
    if not had_rig and not any(bone.name.startswith((CTL, MCH)) for bone in root.data.bones):
        return False

    _set_active(root)
    for pose_bone in root.pose.bones:
        for constraint in [c for c in pose_bone.constraints if c.name.startswith(PART_CONSTRAINT)]:
            pose_bone.constraints.remove(constraint)

    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = root.data.edit_bones
    doomed = [bone for bone in edit_bones if bone.name.startswith((CTL, MCH))]
    for bone in doomed:
        edit_bones.remove(bone)
    bpy.ops.object.mode_set(mode="OBJECT")

    for key in (WEAPON_RIG_VERSION_PROP, PROP_CLIP):
        if key in root.keys():
            del root[key]
    rig_layout.remove_shapes(root)
    _retire_collections(root)
    try:
        root.data.display_type = "OCTAHEDRAL"
    except Exception:
        pass
    try:
        root.show_in_front = False
    except Exception:
        pass
    root.update_tag()
    bpy.context.view_layer.update()
    if not quiet:
        print(f"[cs2rig] removed {len(doomed)} weapon part bones")
    return True


def clip_mode(target) -> bool:
    root = _root(target)
    return bool(root is not None and root.get(PROP_CLIP, False))


def _has_active_clip(root: bpy.types.Object) -> bool:
    """True when a CS2 weapon clip is on the armature's action or NLA tracks."""
    animation = root.animation_data
    if animation is None:
        return False
    action = animation.action
    if action is not None and action.get(rigdata.CLIP_PROP):
        return True
    for track in getattr(animation, "nla_tracks", ()):
        if track.mute:
            continue
        for strip in track.strips:
            if not strip.mute and strip.action is not None and strip.action.get(rigdata.CLIP_PROP):
                return True
    return False


def has_animated_clip(target) -> bool:
    """True when the weapon currently has an active clip or NLA strip with real moving part tracks."""
    root = _root(target)
    if root is None or root.animation_data is None:
        return False
    animation = root.animation_data
    action = animation.action
    if action is not None and action.get(rigdata.CLIP_PROP) and importer.action_has_weapon_part_motion(action):
        return True
    for track in getattr(animation, "nla_tracks", ()):
        if track.mute:
            continue
        for strip in track.strips:
            if (
                not strip.mute
                and strip.action is not None
                and strip.action.get(rigdata.CLIP_PROP)
                and importer.action_has_weapon_part_motion(strip.action)
            ):
                return True
    return False


def _world_delta(root: bpy.types.Object, bone_name: str):
    rest = root.data.bones[bone_name].matrix_local
    return root.pose.bones[bone_name].matrix @ rest.inverted()


def _depth(pose_bone) -> int:
    return len(pose_bone.parent_recursive)


def capture_pose(target) -> int:
    """Put the pose the weapon clip is showing onto the part controls.

    Called when leaving Clip Mode with a weapon action loaded, so the parts hold
    the frame instead of snapping back to their rest pose.
    """
    root = _root(target)
    if root is None or not has_rig(root) or not _has_active_clip(root):
        return 0
    pairs = [
        (pose_bone.name, pose_bone.name[len(CTL):])
        for pose_bone in root.pose.bones
        if pose_bone.name.startswith(CTL)
        and pose_bone.name[len(CTL):] in root.data.bones
        and (MCH + pose_bone.name[len(CTL):]) in root.data.bones
    ]
    if not pairs:
        return 0
    deltas = {game: _world_delta(root, game) for _control, game in pairs}
    for control_name, game in sorted(pairs, key=lambda pair: _depth(root.pose.bones[pair[0]])):
        root.pose.bones[control_name].matrix = deltas[game] @ root.data.bones[control_name].matrix_local
        bpy.context.view_layer.update()
    return len(pairs)


def set_clip_mode(target, clip: bool) -> bool:
    """Hand the weapon to a game clip (Clip Mode) or back to its controls (Rig Mode)."""
    root = _root(target)
    if root is None or not has_rig(root):
        return False
    clip = bool(clip)
    if not clip and clip_mode(root):
        capture_pose(root)
    for pose_bone in root.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.name.startswith(PART_CONSTRAINT):
                constraint.mute = clip
    ctrl_coll = root.data.collections.get(rig_layout.COLL_CTRL)
    if ctrl_coll is not None:
        ctrl_coll.is_visible = not clip
    root[PROP_CLIP] = clip
    root.update_tag()
    bpy.context.view_layer.update()
    return True


def enter_rig_mode(target) -> bool:
    """Leave Clip Mode, keeping the pose the weapon clip is showing."""
    return set_clip_mode(target, False)


def select_controls(context, target) -> int:
    """Select every part control, switching to Rig Mode first if muted in Clip Mode."""
    root = _root(target)
    if root is None or not has_rig(root):
        return 0
    if clip_mode(root):
        enter_rig_mode(root)
    importer.require_visible(root)
    _set_active(root)
    if context.mode != "POSE":
        bpy.ops.object.mode_set(mode="POSE")
    count = 0
    for pose_bone in root.pose.bones:
        pose_bone.select = pose_bone.name.startswith(CTL)
        count += 1 if pose_bone.select else 0
    return count


def rest_error(target) -> float:
    """The largest rotation, in degrees, between a driven part bone and its rest pose."""
    root = _root(target)
    if root is None or not has_rig(root):
        return 0.0
    worst = 0.0
    for pose_bone in root.pose.bones:
        game = pose_bone.name[len(MCH):] if pose_bone.name.startswith(MCH) else ""
        if not game or game not in root.data.bones:
            continue
        rest = root.data.bones[game].matrix_local.to_quaternion()
        delta = root.pose.bones[game].matrix.to_quaternion().rotation_difference(rest)
        worst = max(worst, abs(delta.angle))
    return worst * 57.29577951308232


def rest_offset(target) -> float:
    """The largest distance, in metres, between a driven part bone and where it rests."""
    root = _root(target)
    if root is None or not has_rig(root):
        return 0.0
    worst = 0.0
    for pose_bone in root.pose.bones:
        game = pose_bone.name[len(MCH):] if pose_bone.name.startswith(MCH) else ""
        if not game or game not in root.data.bones:
            continue
        rest = root.data.bones[game].matrix_local.translation
        worst = max(worst, (root.pose.bones[game].matrix.translation - rest).length)
    return worst
