"""Chain game clips on a dedicated NLA stack, and hold a rig's horizontal root motion.

The clip loading itself stays in `importer`: a strip is placed only after the
clip has been converted, grafted and cached exactly as Load Clip does it. The
one addition is a weapon-part strip on the held weapon's own stack, so a reload's
magazine and bolt keep playing beside the body's chain.

Each clip gets its own track in the stack. Blender's Auto Blend takes its base
from the tracks *below* a strip, not from the strip before it on the same track,
so overlapping strips on one track would fade from the rest pose. Stacking the
clips keeps the previous clip held underneath and gives a real crossfade.
"""

from __future__ import annotations

import math

import bpy

from . import importer, weapon_rig
from .core import clipdata
from .core import nla as nla_core
from .core.targets import held_weapon_root, is_viewmodel_arms
from .session import Session

TRACK_NAME = nla_core.TRACK_NAME
IN_PLACE_CONSTRAINT = nla_core.IN_PLACE_CONSTRAINT
IN_PLACE_PROP = nla_core.IN_PLACE_PROP
DEFAULT_BLEND_FRAMES = nla_core.DEFAULT_BLEND_FRAMES


def is_chain_track(track: bpy.types.NlaTrack) -> bool:
    """True for the CS2 Rigs tracks this add-on owns, and only those."""
    return track.name == TRACK_NAME or track.name.startswith(TRACK_NAME + " ")


def chain_tracks(obj: bpy.types.Object) -> list[bpy.types.NlaTrack]:
    anim = obj.animation_data
    return [track for track in anim.nla_tracks if is_chain_track(track)] if anim is not None else []


def _new_track(obj: bpy.types.Object) -> bpy.types.NlaTrack:
    """A fresh track on top of the stack: CS2 Rigs, CS2 Rigs 2, CS2 Rigs 3..."""
    anim = obj.animation_data or obj.animation_data_create()
    used = {track.name for track in anim.nla_tracks}
    number = 1
    while True:
        name = TRACK_NAME if number == 1 else f"{TRACK_NAME} {number}"
        if name not in used:
            track = anim.nla_tracks.new()
            track.name = name
            return track
        number += 1


def chain_strips(armature: bpy.types.Object) -> list[bpy.types.NlaStrip]:
    strips = [strip for track in chain_tracks(armature) for strip in track.strips]
    return sorted(strips, key=lambda strip: (strip.frame_start, strip.frame_end))


def chain_summary(armature: bpy.types.Object) -> tuple[int, int, int] | None:
    """(clips, first frame, last frame) for the agent's chain, or None when it has none."""
    strips = chain_strips(armature)
    if not strips:
        return None
    return (
        len(strips),
        math.floor(min(strip.frame_start for strip in strips)),
        math.ceil(max(strip.frame_end for strip in strips)),
    )


def summary_text(armature: bpy.types.Object) -> str:
    summary = chain_summary(armature)
    return nla_core.summary_text(*summary) if summary is not None else ""


def has_chain(armature: bpy.types.Object) -> bool:
    return bool(chain_strips(armature))


def _clip_length(action: bpy.types.Action) -> int:
    return nla_core.clip_frames(action.frame_range)


def _strip_name(action: bpy.types.Action) -> str:
    name = action.name.rsplit("/", 1)[-1] or action.name
    return name


def _slot_for(action: bpy.types.Action, preferred=None):
    """The action slot the imported action uses: the active one when it belongs to this action, else the first."""
    slots = list(getattr(action, "slots", ()))
    if not slots:
        return None
    handle = getattr(preferred, "handle", None)
    if handle is not None:
        for slot in slots:
            if slot.handle == handle:
                return slot
    return slots[0]


def _place_strip(
    track: bpy.types.NlaTrack,
    action: bpy.types.Action,
    start: int,
    slot=None,
) -> bpy.types.NlaStrip:
    """Put one action on a track at `start`, at its own length and with its own slot."""
    length = _clip_length(action)
    strip = track.strips.new(_strip_name(action), int(start), action)
    chosen = _slot_for(action, slot)
    if chosen is not None:
        strip.action_slot = chosen
    strip.extrapolation = "HOLD_FORWARD"  # hold this clip's end, never its start before the strip
    strip.frame_start = float(start)
    strip.frame_end = float(start + length)
    strip.scale = 1.0
    strip.repeat = 1.0
    return strip


def _push_active(obj: bpy.types.Object, start: int) -> int:
    """Put whatever action is playing on `obj` at the bottom of the stack, then clear it.

    Returns the next free frame. The new clip will go on a track above this one.
    """
    anim = obj.animation_data
    action = anim.action if anim is not None else None
    if action is None:
        return max(0, int(start))
    track = _new_track(obj)
    strip = _place_strip(track, action, start, anim.action_slot)
    anim.action = None
    return max(0, math.ceil(strip.frame_end))


def _clear_active(obj: bpy.types.Object | None) -> None:
    if obj is not None and obj.animation_data is not None:
        obj.animation_data.action = None


def _apply_blends(obj: bpy.types.Object, blend_frames: int) -> None:
    """Blend every clip in from the clip on the track below.

    Blender 5.3 resets a strip's automatic blend values when another strip's
    Auto Blend is touched, even on another track. The blend is therefore set
    manually (`use_auto_blend` off), which produces the same crossfade and keeps
    every strip's value.
    """
    tracks = [track for track in chain_tracks(obj) if track.strips]
    tracks.sort(key=lambda track: min(strip.frame_start for strip in track.strips))
    for index, track in enumerate(tracks):
        for strip in track.strips:
            strip.use_auto_blend = False
            if index == 0 or blend_frames <= 0:
                strip.blend_in = 0.0
                continue
            length = max(1, int(round(strip.frame_end - strip.frame_start)))
            strip.blend_in = float(nla_core.clamp_blend(blend_frames, length))
            strip.blend_out = 0.0


def _fit_chain_scene(scene: bpy.types.Scene, armature: bpy.types.Object) -> None:
    summary = chain_summary(armature)
    if summary is None:
        return
    _count, start, end = summary
    scene.frame_start = min(scene.frame_start, start)
    scene.frame_end = max(scene.frame_end, end)


def _fit_action_scene(scene: bpy.types.Scene, action: bpy.types.Action) -> None:
    start, end = action.frame_range
    scene.frame_start = math.floor(start)
    scene.frame_end = max(math.ceil(end), math.floor(start) + 1)


def _rest_pose(weapon: bpy.types.Object | None) -> None:
    """Leave a weapon in its bind pose when its chain has no action for the current clip."""
    if weapon is None or getattr(weapon, "pose", None) is None:
        return
    _clear_active(weapon)
    for bone in weapon.pose.bones:
        bone.matrix_basis.identity()


def append_clip(
    context: bpy.types.Context,
    session: Session,
    armature: bpy.types.Object,
    clip: str,
    blend_frames: int = DEFAULT_BLEND_FRAMES,
) -> bpy.types.Action:
    """Load a clip the usual way and append it to the armature's CS2 Rigs NLA stack.

    An action already playing (the clip loaded before the first append) is
    pushed onto the stack first, so the chain starts with what the user sees.
    The chosen clip is loaded through `importer.load_clip`, which also loads its
    weapon-part tracks when the held weapon has them, then both are appended at
    the same frame.
    """
    anim = armature.animation_data or armature.animation_data_create()
    strips = chain_strips(armature)
    cursor = math.ceil(max(strip.frame_end for strip in strips)) if strips else 0
    start = max(0, int(cursor))

    # The active body and weapon actions belong together: push both from the
    # same frame, then place the new pair after whichever one ends later.
    start = max(start, _push_active(armature, start))

    weapon = held_weapon_root(armature)
    if weapon is not None and weapon.type == "ARMATURE":
        start = max(start, _push_active(weapon, start))

    action = importer.load_clip(context, session, armature, clip, fit_range=False)
    track = _new_track(armature)
    _place_strip(track, action, start, anim.action_slot)

    weapon_action = weapon.animation_data.action if weapon is not None and weapon.animation_data else None
    if weapon_action is not None:
        weapon_track = _new_track(weapon)
        _place_strip(weapon_track, weapon_action, start, weapon.animation_data.action_slot)

    _clear_active(armature)
    _clear_active(weapon)

    _apply_blends(armature, blend_frames)
    if weapon is not None:
        _apply_blends(weapon, blend_frames)
    _fit_chain_scene(context.scene, armature)
    return action


def clear(armature: bpy.types.Object, scene: bpy.types.Scene | None = None) -> int:
    """Remove the CS2 Rigs tracks and put the chain's first clip back as a normal single action.

    Returns how many tracks were removed. Other NLA tracks (the base clips the
    glTF importer leaves behind) are left alone.
    """
    removed = 0
    first_action = None
    first_slot = None
    strips = chain_strips(armature)
    if strips:
        first_action, first_slot = strips[0].action, strips[0].action_slot
    for track in chain_tracks(armature):
        armature.animation_data.nla_tracks.remove(track)
        removed += 1

    weapon = held_weapon_root(armature)
    if weapon is not None and weapon.type == "ARMATURE":
        for track in chain_tracks(weapon):
            weapon.animation_data.nla_tracks.remove(track)
            removed += 1

    scene = scene or bpy.context.scene
    weapon_action = None
    if first_action is not None:
        anim = armature.animation_data or armature.animation_data_create()
        anim.action = first_action
        chosen = _slot_for(first_action, first_slot)
        if chosen is not None:
            anim.action_slot = chosen
        _fit_action_scene(scene, first_action)
        # The weapon tracks were built for the whole chain; only put back the
        # action that belongs to the clip the armature now plays.
        clip = first_action.get(importer.CLIP_KEY_PROP, "")
        key = weapon.get(importer.WEAPON_KEY_PROP, "") if weapon is not None else ""
        weapon_action = next(
            (
                action
                for action in bpy.data.actions
                if action.get(importer.CLIP_KEY_PROP) == clip and action.get(importer.WEAPON_KEY_PROP) == key
            ),
            None,
        )
        if weapon_action is not None:
            wanim = weapon.animation_data or weapon.animation_data_create()
            wanim.action = weapon_action
            chosen = _slot_for(weapon_action, None)
            if chosen is not None:
                wanim.action_slot = chosen
        else:
            _rest_pose(weapon)
    if weapon is not None and weapon_rig.has_rig(weapon):
        has_weapon_clip = (
            weapon_action is not None
            if first_action is not None
            else bool(weapon.animation_data and weapon.animation_data.action is not None)
        )
        weapon_rig.set_clip_mode(weapon, has_weapon_clip)
    return removed


# --- In-Place ----------------------------------------------------------------


def in_place_bone(armature: bpy.types.Object) -> bpy.types.PoseBone | None:
    """The pose bone whose horizontal translation moves this rig."""
    if armature is None or armature.type != "ARMATURE":
        return None
    skeleton = clipdata.VIEWMODEL if is_viewmodel_arms(armature) else clipdata.WORLDMODEL
    name = nla_core.root_motion_bone(skeleton, [bone.name for bone in armature.data.bones])
    return armature.pose.bones.get(name) if name else None


def in_place_constraint(armature: bpy.types.Object) -> bpy.types.Constraint | None:
    bone = in_place_bone(armature)
    if bone is None:
        return None
    return next((item for item in bone.constraints if item.name == IN_PLACE_CONSTRAINT), None)


def in_place_on(armature: bpy.types.Object) -> bool:
    constraint = in_place_constraint(armature)
    return bool(armature.get(IN_PLACE_PROP, False)) and constraint is not None and not constraint.mute


def _new_constraint(bone: bpy.types.PoseBone) -> bpy.types.Constraint:
    constraint = bone.constraints.new("LIMIT_LOCATION")
    constraint.name = IN_PLACE_CONSTRAINT
    constraint.owner_space = "POSE"
    constraint.use_min_x = constraint.use_max_x = True
    constraint.use_min_y = constraint.use_max_y = True
    constraint.use_min_z = constraint.use_max_z = False
    # Place above any RIG_COPY constraint so Rig Mode's CTL_pelvis overrides it
    # while Clip Mode (which mutes RIG_COPY) lets it lock pelvis XY.
    if len(bone.constraints) > 1:
        bone.constraints.move(len(bone.constraints) - 1, 0)
    return constraint


def _set_anchor(constraint: bpy.types.Constraint, x: float, y: float) -> None:
    limits = nla_core.horizontal_lock(x, y)
    for name, value in limits.items():
        setattr(constraint, name, value)


def set_in_place(context: bpy.types.Context, armature: bpy.types.Object, on: bool) -> bool:
    """Lock the rig's horizontal root translation without touching its vertical bob.

    The anchor is the root bone's current armature-space X/Y, so switching it on
    never moves the character. The constraining itself is a muted/unmuted Limit
    Location constraint: turning it off restores every channel immediately and
    the constraint stays on the rig for the next toggle.
    """
    bone = in_place_bone(armature)
    if bone is None:
        raise RuntimeError(f"{armature.name} has no pelvis or root_motion bone to hold in place.")
    constraint = next((item for item in bone.constraints if item.name == IN_PLACE_CONSTRAINT), None)
    already_on = bool(armature.get(IN_PLACE_PROP, False)) and constraint is not None and not constraint.mute

    if on:
        if constraint is None:
            constraint = _new_constraint(bone)
        if not already_on:
            constraint.mute = True  # read the unconstrained pose at this frame
            context.view_layer.update()
            _set_anchor(constraint, bone.head.x, bone.head.y)
        constraint.mute = False
        constraint.influence = 1.0
        armature[IN_PLACE_PROP] = True
    else:
        if constraint is not None:
            constraint.mute = True
            constraint.influence = 0.0
        armature[IN_PLACE_PROP] = False
    context.view_layer.update()
    return on


def sync_in_place(armature: bpy.types.Object) -> bool:
    """Make the saved In-Place state match its constraint after a file is opened."""
    on = bool(armature.get(IN_PLACE_PROP, False))
    bone = in_place_bone(armature)
    constraint = in_place_constraint(armature)
    if bone is None:
        if on:
            armature[IN_PLACE_PROP] = False
        return False
    if not on:
        if constraint is not None:
            constraint.mute = True
            constraint.influence = 0.0
        return False
    if constraint is None:
        rest = armature.data.bones[bone.name].head_local
        constraint = _new_constraint(bone)
        _set_anchor(constraint, rest.x, rest.y)
    constraint.mute = False
    constraint.influence = 1.0
    return True
