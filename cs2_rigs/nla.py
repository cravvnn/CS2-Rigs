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
from mathutils import Matrix, Quaternion, Vector

from . import importer, weapon_rig
from .core import clipdata
from .core import nla as nla_core
from .core.targets import held_weapon_root, is_viewmodel_arms
from .session import Session

TRACK_NAME = nla_core.TRACK_NAME
LAYER_TRACK_PREFIX = nla_core.LAYER_TRACK_PREFIX
LAYER_MASK_PROP = nla_core.LAYER_MASK_PROP
LAYER_SOURCE_PROP = nla_core.LAYER_SOURCE_PROP
LAYER_MASKS = nla_core.LAYER_MASKS
IN_PLACE_CONSTRAINT = nla_core.IN_PLACE_CONSTRAINT
IN_PLACE_WEAPON_CONSTRAINT = nla_core.IN_PLACE_WEAPON_CONSTRAINT
IN_PLACE_PROP = nla_core.IN_PLACE_PROP
DEFAULT_BLEND_FRAMES = nla_core.DEFAULT_BLEND_FRAMES


def is_layer_track(track: bpy.types.NlaTrack) -> bool:
    """True for bone-masked CS2 Rigs animation layer tracks."""
    return track.name == LAYER_TRACK_PREFIX or track.name.startswith(LAYER_TRACK_PREFIX + " ")


def layer_tracks(obj: bpy.types.Object) -> list[bpy.types.NlaTrack]:
    anim = obj.animation_data if obj is not None else None
    return [track for track in anim.nla_tracks if is_layer_track(track)] if anim is not None else []


def is_chain_track(track: bpy.types.NlaTrack) -> bool:
    """True for the base CS2 Rigs chain tracks (excluding upper/lower layer tracks)."""
    return (track.name == TRACK_NAME or track.name.startswith(TRACK_NAME + " ")) and not is_layer_track(track)


def chain_tracks(obj: bpy.types.Object) -> list[bpy.types.NlaTrack]:
    anim = obj.animation_data if obj is not None else None
    return [track for track in anim.nla_tracks if is_chain_track(track)] if anim is not None else []


def _new_track(obj: bpy.types.Object) -> bpy.types.NlaTrack:
    """A fresh base track below any layer tracks: CS2 Rigs, CS2 Rigs 2, CS2 Rigs 3..."""
    anim = obj.animation_data or obj.animation_data_create()
    used = {track.name for track in anim.nla_tracks}
    existing_chain = chain_tracks(obj)
    has_layer = bool(layer_tracks(obj))
    number = 1
    while True:
        name = TRACK_NAME if number == 1 else f"{TRACK_NAME} {number}"
        if name not in used:
            if has_layer and existing_chain:
                track = anim.nla_tracks.new(prev=existing_chain[-1])
            else:
                track = anim.nla_tracks.new()
            track.name = name
            return track
        number += 1


def _new_layer_track(obj: bpy.types.Object, mask: str) -> bpy.types.NlaTrack:
    """A fresh bone-masked layer track on top of the stack, above all base chain tracks."""
    anim = obj.animation_data or obj.animation_data_create()
    used = {track.name for track in anim.nla_tracks}
    number = 1
    while True:
        name = nla_core.layer_track_name(mask, number)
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
    push_start = max(0, int(cursor))
    start = max(push_start, _push_active(armature, push_start))

    weapon = held_weapon_root(armature)
    if weapon is not None and weapon.type == "ARMATURE":
        start = max(start, _push_active(weapon, push_start))

    action = importer.load_clip(context, session, armature, clip, fit_range=False)
    action_slot = anim.action_slot
    weapon_action = weapon.animation_data.action if weapon is not None and weapon.animation_data else None
    weapon_slot = (
        weapon.animation_data.action_slot
        if weapon_action is not None and weapon is not None and weapon.animation_data is not None
        else None
    )

    _clear_active(armature)
    _clear_active(weapon)

    # Align quaternion hemispheres against the outgoing strip's pose at `start` so NLA crossfades never spin 180 deg.
    if chain_tracks(armature):
        action = _align_chained_action(context, armature, action, start)
    if weapon is not None and weapon_action is not None and chain_tracks(weapon):
        weapon_action = _align_chained_action(context, weapon, weapon_action, start)

    track = _new_track(armature)
    _place_strip(track, action, start, action_slot)

    if weapon_action is not None:
        weapon_track = _new_track(weapon)
        _place_strip(weapon_track, weapon_action, start, weapon_slot)

    if weapon is not None and weapon_rig.has_rig(weapon):
        has_weapon_clip = bool(chain_tracks(weapon) or layer_tracks(weapon))
        weapon_rig.set_clip_mode(weapon, has_weapon_clip)

    _apply_blends(armature, blend_frames)
    if weapon is not None:
        _apply_blends(weapon, blend_frames)
    _fit_chain_scene(context.scene, armature)
    if armature.get(IN_PLACE_PROP):
        sync_in_place(armature)
    context.view_layer.update()
    return action


def clear(armature: bpy.types.Object, scene: bpy.types.Scene | None = None) -> int:
    """Remove all CS2 Rigs chain and layer tracks and restore the chain's first clip as a single action.

    Returns how many tracks were removed. Other NLA tracks (the base clips the
    glTF importer leaves behind) are left alone.
    """
    removed = clear_layers(armature)
    first_action = None
    first_slot = None
    strips = chain_strips(armature)
    if strips:
        first_action, first_slot = strips[0].action, strips[0].action_slot
    discarded: set[bpy.types.Action] = set()
    for track in chain_tracks(armature):
        for strip in track.strips:
            if strip.action is not None:
                discarded.add(strip.action)
        armature.animation_data.nla_tracks.remove(track)
        removed += 1

    weapon = held_weapon_root(armature)
    if weapon is not None and weapon.type == "ARMATURE":
        for track in chain_tracks(weapon):
            for strip in track.strips:
                if strip.action is not None:
                    discarded.add(strip.action)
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
    _cleanup_unused_actions(discarded)
    return removed


# --- Bone-masked NLA layering ------------------------------------------------


def _action_fcurve_collections(action: bpy.types.Action) -> list:
    """Return every F-curve collection on a Blender 5.3 layered Action (with legacy fallback)."""
    collections: list = []
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    fcurves = getattr(bag, "fcurves", None)
                    if fcurves is not None:
                        collections.append(fcurves)
    if not collections:
        legacy = getattr(action, "fcurves", None)
        if legacy is not None:
            collections.append(legacy)
    return collections


def _mask_action(source: bpy.types.Action, mask: str, clip: str) -> bpy.types.Action:
    """Clone `source` and keep only F-curves targeting bones in `mask`."""
    masked = source.copy()
    short = _strip_name(source)
    masked.name = f"{short} [{mask}]"
    masked[LAYER_MASK_PROP] = mask
    masked[LAYER_SOURCE_PROP] = clip
    masked[importer.CLIP_KEY_PROP] = clip
    if importer.AGENT_KEY_PROP in masked.keys():
        del masked[importer.AGENT_KEY_PROP]
    if importer.ROLE_PROP in masked.keys():
        del masked[importer.ROLE_PROP]
    masked.use_fake_user = False

    f_start, f_end = source.frame_range
    masked.use_frame_range = True
    masked.frame_start = float(f_start)
    masked.frame_end = float(f_end)

    for fcurves in _action_fcurve_collections(masked):
        doomed = [
            fc
            for fc in list(fcurves)
            if not nla_core.bone_in_mask(nla_core.fcurve_bone_name(fc.data_path), mask)
        ]
        for fc in doomed:
            fcurves.remove(fc)
    return masked


def _rewrite_bone_curves(
    action: bpy.types.Action,
    bone_name: str,
    frames: list[int],
    *,
    rotations: list | None = None,
    locations: list | None = None,
) -> None:
    """Replace rotation_quaternion and/or location F-curves for `bone_name` on `action`."""
    collections = _action_fcurve_collections(action)
    if not collections:
        return
    fcurves = collections[0]
    rot_path = f'pose.bones["{bone_name}"].rotation_quaternion'
    loc_path = f'pose.bones["{bone_name}"].location'

    def _write_channel(data_path: str, count: int, values_per_frame) -> None:
        for coll in collections:
            for fc in [c for c in list(coll) if c.data_path == data_path]:
                coll.remove(fc)
        for axis in range(count):
            fc = fcurves.new(data_path, index=axis)
            fc.keyframe_points.add(len(frames))
            for idx, (frame, vec) in enumerate(zip(frames, values_per_frame)):
                kp = fc.keyframe_points[idx]
                kp.co = (float(frame), float(vec[axis]))
                kp.interpolation = "LINEAR"
            fc.update()

    if rotations is not None:
        _write_channel(rot_path, 4, rotations)
    if locations is not None:
        _write_channel(loc_path, 3, locations)


def _negate_fcurve_values(fc) -> None:
    """Negate every keyframe value and Bezier Y-handle on an F-curve (`-q` == `+q` in SO(3))."""
    for kp in fc.keyframe_points:
        kp.co.y = -kp.co.y
        kp.handle_left.y = -kp.handle_left.y
        kp.handle_right.y = -kp.handle_right.y
    fc.update()


def _bone_quat_fcurves(action: bpy.types.Action) -> dict[str, list]:
    """Return `{bone_name: [fc_w, fc_x, fc_y, fc_z]}` for every bone with complete quaternion curves."""
    by_bone: dict[str, dict[int, object]] = {}
    for coll in _action_fcurve_collections(action):
        for fc in coll:
            if not fc.data_path.endswith(".rotation_quaternion"):
                continue
            bn = nla_core.fcurve_bone_name(fc.data_path)
            if bn and 0 <= fc.array_index < 4:
                by_bone.setdefault(bn, {})[fc.array_index] = fc
    return {
        bn: [axes[0], axes[1], axes[2], axes[3]]
        for bn, axes in by_bone.items()
        if len(axes) == 4
    }


def _ensure_action_quat_continuity(action: bpy.types.Action) -> None:
    """Fix any internal frame-to-frame quaternion sign jumps inside `action`."""
    for curves in _bone_quat_fcurves(action).values():
        counts = [len(fc.keyframe_points) for fc in curves]
        if counts[0] <= 1 or len(set(counts)) != 1:
            continue
        raw = [
            (
                curves[0].keyframe_points[i].co.y,
                curves[1].keyframe_points[i].co.y,
                curves[2].keyframe_points[i].co.y,
                curves[3].keyframe_points[i].co.y,
            )
            for i in range(counts[0])
        ]
        fixed = nla_core.ensure_quat_continuity(raw)
        changed = False
        for i, (orig, cur) in enumerate(zip(raw, fixed)):
            if nla_core.quat_dot(orig, cur) < 0.0:
                changed = True
                for axis in range(4):
                    kp = curves[axis].keyframe_points[i]
                    kp.co.y = -kp.co.y
                    kp.handle_left.y = -kp.handle_left.y
                    kp.handle_right.y = -kp.handle_right.y
        if changed:
            for fc in curves:
                fc.update()


def _align_action_quaternions_to_base(
    action: bpy.types.Action,
    base_quats_by_bone: dict[str, list[tuple[float, float, float, float]]],
    sample_frames: list[float],
) -> int:
    """Flip any bone's quaternion F-curves in `action` whose hemisphere opposes the base stack.

    Returns the number of bones whose quaternion signs were flipped.
    """
    _ensure_action_quat_continuity(action)
    flipped = 0
    for bone_name, curves in _bone_quat_fcurves(action).items():
        ref_quats = base_quats_by_bone.get(bone_name)
        if not ref_quats:
            continue
        track_quats = [
            tuple(fc.evaluate(frame) for fc in curves)
            for frame in sample_frames
        ]
        if nla_core.should_flip_quat_track(track_quats, ref_quats):
            for fc in curves:
                _negate_fcurve_values(fc)
            flipped += 1
    return flipped


def _align_chained_action(
    context: bpy.types.Context,
    obj: bpy.types.Object,
    action: bpy.types.Action,
    start: int,
) -> bpy.types.Action:
    """Return `action` (or an unshared copy) with quaternion hemispheres matched to `obj` at `start`."""
    anim = obj.animation_data
    if anim is None or obj.type != "ARMATURE":
        return action
    scene = context.scene
    saved_frame = scene.frame_current
    saved_subframe = scene.frame_subframe
    saved_action = anim.action
    saved_slot = anim.action_slot
    saved_mutes = [(track, track.mute) for track in anim.nla_tracks]
    saved_ip = _mute_in_place_constraints(obj)

    try:
        anim.action = None
        for track, _was_muted in saved_mutes:
            track.mute = is_layer_track(track)
        scene.frame_set(start)
        context.view_layer.update()
        base_quats = {
            pb.name: [tuple(pb.rotation_quaternion)]
            for pb in obj.pose.bones
        }
    finally:
        _restore_in_place_constraints(saved_ip)
        for track, was_muted in saved_mutes:
            track.mute = was_muted
        anim.action = saved_action
        if saved_action is not None and saved_slot is not None:
            anim.action_slot = saved_slot
        scene.frame_set(saved_frame, subframe=saved_subframe)
        context.view_layer.update()

    f_start = float(action.frame_range[0])
    needs_flip = False
    for bone_name, curves in _bone_quat_fcurves(action).items():
        ref = base_quats.get(bone_name)
        if not ref:
            continue
        cur = tuple(fc.evaluate(f_start) for fc in curves)
        if nla_core.should_flip_quat_track([cur], ref):
            needs_flip = True
            break
    if not needs_flip:
        return action

    aligned = action.copy()
    aligned.name = f"{_strip_name(action)} [aligned]"
    aligned.use_fake_user = False
    _align_action_quaternions_to_base(aligned, base_quats, [f_start])
    return aligned


def _track_matches_mask(track: bpy.types.NlaTrack, mask: str) -> bool:
    prefix = nla_core.layer_track_name(mask, 1)
    prefix_sp = prefix + " "
    return (
        track.name == prefix
        or track.name.startswith(prefix_sp)
        or any(
            strip.action is not None and strip.action.get(LAYER_MASK_PROP) == mask
            for strip in track.strips
        )
    )


def _compensate_and_align_layer(
    context: bpy.types.Context,
    armature: bpy.types.Object,
    source_action: bpy.types.Action,
    source_slot,
    masked_action: bpy.types.Action,
    mask: str,
    start: int,
    length: int,
    *,
    replace: bool = True,
) -> None:
    """Keep pelvis/torso/weapon aligned across ALL masks and align quaternion hemispheres to the base stack.

    1. `MASK_UPPER`: counter-rotates `spine_0` against the underlying `pelvis` and tracks
       `wpnPivot` (parented to `root_motion` in CS2) with `spine_0`'s new position.
    2. `MASK_ARMS`: re-expresses `wpnPivot` rigidly relative to the underlying chest (`spine_3`)
       so arms layered onto crouched/inair/leaning bases keep the weapon locked in both hands.
    3. `MASK_LOWER`: counter-rotates `spine_0` against the layered `pelvis` and translates
       `wpnPivot` by the exact pelvis height/position delta so standing upper bodies keep their
       weapon locked in hand when layered over crouching/inair legs.
    4. All masks (`upper`, `lower`, `arms`, `head`): aligns every bone's quaternion F-curves to
       the underlying NLA stack's quaternion hemisphere so blend-in, blend-out, and partial
       influence never trigger a 180-degree antipodal flip (e.g. `clavicle_L` or `wpnPivot`).
    """
    bones = armature.data.bones
    pose_bones = armature.pose.bones
    anim = armature.animation_data
    if anim is None or not chain_tracks(armature):
        return

    has_pelvis_spine0 = (
        "pelvis" in bones
        and "spine_0" in bones
        and bones["spine_0"].parent is not None
        and bones["spine_0"].parent.name == "pelvis"
    )
    has_spine3 = "spine_3" in bones and "spine_3" in pose_bones
    has_wpn_pivot = "wpnPivot" in bones and "wpnPivot" in pose_bones

    scene = context.scene
    saved_frame = scene.frame_current
    saved_subframe = scene.frame_subframe
    saved_action = anim.action
    saved_slot = anim.action_slot
    saved_nla_states = [(track, track.mute) for track in anim.nla_tracks]
    saved_ip = _mute_in_place_constraints(armature)

    if has_pelvis_spine0:
        rest_pelvis = bones["pelvis"].matrix_local
        rest_spine0 = bones["spine_0"].matrix_local
        pelvis_to_spine0 = rest_pelvis.inverted() @ rest_spine0
        pelvis_to_spine0_3x3_inv = pelvis_to_spine0.to_3x3().inverted()
    else:
        pelvis_to_spine0 = None
        pelvis_to_spine0_3x3_inv = None

    if has_wpn_pivot:
        wpn_parent_bone = bones["wpnPivot"].parent
        rest_wpn_parent = wpn_parent_bone.matrix_local if wpn_parent_bone is not None else Matrix.Identity(4)
        wpn_parent_to_pivot_inv = (rest_wpn_parent.inverted() @ bones["wpnPivot"].matrix_local).inverted()
        wpn_parent_name = wpn_parent_bone.name if wpn_parent_bone is not None else ""
    else:
        wpn_parent_to_pivot_inv = None
        wpn_parent_name = ""

    n_frames = max(1, int(length))
    frames = list(range(0, n_frames + 1))
    need_compensation = (
        (mask == nla_core.MASK_UPPER and has_pelvis_spine0)
        or (mask == nla_core.MASK_LOWER and has_pelvis_spine0)
        or (mask == nla_core.MASK_ARMS and has_spine3 and has_wpn_pivot)
    )
    sample_indices = sorted({0, min(2, n_frames), n_frames // 2, max(0, n_frames - 2), n_frames})
    sample_frames = [float(i) for i in sample_indices]
    sample_index_set = set(sample_indices)

    tracked_bones = set(_bone_quat_fcurves(masked_action).keys())
    if has_pelvis_spine0:
        tracked_bones.add("spine_0")
    if has_wpn_pivot:
        tracked_bones.add("wpnPivot")

    base_pelvis_mats: list[Matrix] = []
    base_spine0_mats: list[Matrix] = []
    base_spine0_loc_bases: list[Vector] = []
    base_spine3_mats: list[Matrix] = []
    base_wpn_mats: list[Matrix] = []
    base_wpn_parent_mats: list[Matrix] = []
    base_quats_by_bone: dict[str, list[tuple[float, float, float, float]]] = {bn: [] for bn in tracked_bones}

    new_spine0_rots = []
    new_wpn_locs = []
    new_wpn_rots = []

    try:
        # 1. Sample the underlying NLA stack (muting only tracks of `mask` that will be replaced).
        anim.action = None
        for track, was_muted in saved_nla_states:
            if is_layer_track(track) and replace and _track_matches_mask(track, mask):
                track.mute = True
            else:
                track.mute = was_muted

        eval_frames = frames if need_compensation else sample_indices
        for frame in eval_frames:
            scene.frame_set(start + frame)
            context.view_layer.update()
            if frame in sample_index_set:
                for bn in tracked_bones:
                    pb = pose_bones.get(bn)
                    if pb is not None:
                        base_quats_by_bone[bn].append(tuple(pb.rotation_quaternion))
            if need_compensation:
                if has_pelvis_spine0:
                    base_pelvis_mats.append(pose_bones["pelvis"].matrix.copy())
                    base_spine0_mats.append(pose_bones["spine_0"].matrix.copy())
                    base_spine0_loc_bases.append(pose_bones["spine_0"].location.copy())
                if has_spine3:
                    base_spine3_mats.append(pose_bones["spine_3"].matrix.copy())
                if has_wpn_pivot:
                    base_wpn_mats.append(pose_bones["wpnPivot"].matrix.copy())
                    base_wpn_parent_mats.append(
                        pose_bones[wpn_parent_name].matrix.copy() if wpn_parent_name else Matrix.Identity(4)
                    )

        # 2. Sample the source clip alone to compute skeleton-aware compensation curves.
        if need_compensation:
            for track, _was_muted in saved_nla_states:
                track.mute = True
            anim.action = source_action
            chosen = _slot_for(source_action, source_slot)
            if chosen is not None:
                anim.action_slot = chosen

            # Seed quaternion hemisphere directly from the underlying NLA stack's frame-0 pose!
            s0_seed = base_quats_by_bone.get("spine_0")
            wpn_seed = base_quats_by_bone.get("wpnPivot")
            prev_s0_q = Quaternion(s0_seed[0]) if s0_seed else None
            prev_wpn_q = Quaternion(wpn_seed[0]) if wpn_seed else None

            for idx, frame in enumerate(frames):
                scene.frame_set(frame)
                context.view_layer.update()

                if mask == nla_core.MASK_UPPER and has_pelvis_spine0:
                    src_spine0_mat = pose_bones["spine_0"].matrix.copy()
                    src_spine0_loc_basis = pose_bones["spine_0"].location.copy()
                    base_pelvis_mat = base_pelvis_mats[idx]

                    rot_basis_3x3 = pelvis_to_spine0_3x3_inv @ base_pelvis_mat.to_3x3().inverted() @ src_spine0_mat.to_3x3()
                    s0_q = rot_basis_3x3.to_quaternion().normalized()
                    if prev_s0_q is not None and s0_q.dot(prev_s0_q) < 0.0:
                        s0_q = -s0_q
                    prev_s0_q = s0_q
                    new_spine0_rots.append((s0_q.w, s0_q.x, s0_q.y, s0_q.z))

                    if has_wpn_pivot:
                        comp_spine0_head = (
                            base_pelvis_mat @ pelvis_to_spine0 @ Matrix.Translation(src_spine0_loc_basis)
                        ).translation
                        delta_pos = comp_spine0_head - src_spine0_mat.translation
                        src_wpn_mat = pose_bones["wpnPivot"].matrix.copy()
                        target_wpn_mat = Matrix.Translation(delta_pos) @ src_wpn_mat
                        basis_wpn = wpn_parent_to_pivot_inv @ base_wpn_parent_mats[idx].inverted() @ target_wpn_mat
                        w_loc = basis_wpn.to_translation()
                        w_q = basis_wpn.to_quaternion().normalized()
                        if prev_wpn_q is not None and w_q.dot(prev_wpn_q) < 0.0:
                            w_q = -w_q
                        prev_wpn_q = w_q
                        new_wpn_locs.append((w_loc.x, w_loc.y, w_loc.z))
                        new_wpn_rots.append((w_q.w, w_q.x, w_q.y, w_q.z))

                elif mask == nla_core.MASK_ARMS and has_spine3 and has_wpn_pivot:
                    src_spine3_mat = pose_bones["spine_3"].matrix.copy()
                    src_wpn_mat = pose_bones["wpnPivot"].matrix.copy()
                    rel_chest_to_wpn = src_spine3_mat.inverted() @ src_wpn_mat
                    target_wpn_mat = base_spine3_mats[idx] @ rel_chest_to_wpn
                    basis_wpn = wpn_parent_to_pivot_inv @ base_wpn_parent_mats[idx].inverted() @ target_wpn_mat
                    w_loc = basis_wpn.to_translation()
                    w_q = basis_wpn.to_quaternion().normalized()
                    if prev_wpn_q is not None and w_q.dot(prev_wpn_q) < 0.0:
                        w_q = -w_q
                    prev_wpn_q = w_q
                    new_wpn_locs.append((w_loc.x, w_loc.y, w_loc.z))
                    new_wpn_rots.append((w_q.w, w_q.x, w_q.y, w_q.z))

                elif mask == nla_core.MASK_LOWER and has_pelvis_spine0:
                    layer_pelvis_mat = pose_bones["pelvis"].matrix.copy()
                    base_spine0_mat = base_spine0_mats[idx]
                    base_spine0_loc = base_spine0_loc_bases[idx]

                    rot_basis_3x3 = pelvis_to_spine0_3x3_inv @ layer_pelvis_mat.to_3x3().inverted() @ base_spine0_mat.to_3x3()
                    s0_q = rot_basis_3x3.to_quaternion().normalized()
                    if prev_s0_q is not None and s0_q.dot(prev_s0_q) < 0.0:
                        s0_q = -s0_q
                    prev_s0_q = s0_q
                    new_spine0_rots.append((s0_q.w, s0_q.x, s0_q.y, s0_q.z))

                    if has_wpn_pivot:
                        layer_wpn_parent_mat = (
                            pose_bones[wpn_parent_name].matrix.copy() if wpn_parent_name else Matrix.Identity(4)
                        )
                        comp_spine0_head = (
                            layer_pelvis_mat @ pelvis_to_spine0 @ Matrix.Translation(base_spine0_loc)
                        ).translation
                        delta_pos = comp_spine0_head - base_spine0_mat.translation
                        target_wpn_mat = Matrix.Translation(delta_pos) @ base_wpn_mats[idx]
                        basis_wpn = wpn_parent_to_pivot_inv @ layer_wpn_parent_mat.inverted() @ target_wpn_mat
                        w_loc = basis_wpn.to_translation()
                        w_q = basis_wpn.to_quaternion().normalized()
                        if prev_wpn_q is not None and w_q.dot(prev_wpn_q) < 0.0:
                            w_q = -w_q
                        prev_wpn_q = w_q
                        new_wpn_locs.append((w_loc.x, w_loc.y, w_loc.z))
                        new_wpn_rots.append((w_q.w, w_q.x, w_q.y, w_q.z))
    finally:
        _restore_in_place_constraints(saved_ip)
        for track, was_muted in saved_nla_states:
            track.mute = was_muted
        anim.action = saved_action
        if saved_action is not None and saved_slot is not None:
            anim.action_slot = saved_slot
        scene.frame_set(saved_frame, subframe=saved_subframe)
        context.view_layer.update()

    if new_spine0_rots:
        _rewrite_bone_curves(masked_action, "spine_0", frames, rotations=new_spine0_rots)
    if has_wpn_pivot and new_wpn_locs:
        _rewrite_bone_curves(masked_action, "wpnPivot", frames, locations=new_wpn_locs, rotations=new_wpn_rots)

    # Align ALL bones in `masked_action` (clavicle_L, arm_upper_L, leg_upper_R, wpnPivot, etc.) to base hemispheres.
    _align_action_quaternions_to_base(masked_action, base_quats_by_bone, sample_frames)


def _apply_strip_influence(strip: bpy.types.NlaStrip, influence: float) -> None:
    """Apply a live layer influence (0..1) compatible with Blender 5.3 NLA evaluation."""
    val = max(0.0, min(1.0, float(influence)))
    if val >= 0.9999:
        strip.use_animated_influence = False
        strip.influence = 1.0
        return
    strip.use_animated_influence = True
    fcurve = strip.fcurves.find("influence")
    if fcurve is not None:
        fcurve.keyframe_points.clear()
    strip.influence = val


def _read_strip_influence(strip: bpy.types.NlaStrip) -> float:
    if not strip.use_animated_influence:
        return 1.0
    return max(0.0, min(1.0, float(strip.influence)))


def _place_layer_strip(
    track: bpy.types.NlaTrack,
    action: bpy.types.Action,
    start: int,
    length: int,
    *,
    repeat: float = 1.0,
    blend: int = 0,
    influence: float = 1.0,
    slot=None,
) -> bpy.types.NlaStrip:
    """Place a bone-masked layer strip with REPLACE + NOTHING extrapolation and symmetric blends."""
    strip = track.strips.new(_strip_name(action), int(start), action)
    chosen = _slot_for(action, slot)
    if chosen is not None:
        strip.action_slot = chosen
    strip.blend_type = "REPLACE"
    strip.extrapolation = "NOTHING"
    strip.use_auto_blend = False
    strip.scale = 1.0
    strip.repeat = max(1.0, float(repeat))
    strip.frame_start = float(start)
    strip.frame_end = float(start) + float(max(1, int(length))) * strip.repeat
    strip.blend_in = float(max(0, int(blend)))
    strip.blend_out = float(max(0, int(blend)))
    _apply_strip_influence(strip, influence)
    return strip


def _layer_strips(obj: bpy.types.Object | None) -> list[bpy.types.NlaStrip]:
    if obj is None:
        return []
    return [strip for track in layer_tracks(obj) for strip in track.strips]


def _track_mask_key(track: bpy.types.NlaTrack, strip: bpy.types.NlaStrip) -> str:
    action = strip.action
    if action is not None:
        prop = str(action.get(LAYER_MASK_PROP, "") or "").strip().lower()
        if prop:
            return prop
    suffix = track.name.removeprefix(LAYER_TRACK_PREFIX).strip()
    token = suffix.split()[0].lower() if suffix else ""
    return token or nla_core.MASK_UPPER


def has_layers(armature: bpy.types.Object) -> bool:
    """True when the armature has at least one bone-masked CS2 Rigs layer strip."""
    return bool(_layer_strips(armature))


def layer_summary(armature: bpy.types.Object) -> str:
    """Human-readable summary of active NLA layers on `armature`, or '' when there are none."""
    entries: list[tuple[str, str, float]] = []
    for track in layer_tracks(armature):
        for strip in track.strips:
            mask = _track_mask_key(track, strip)
            source = ""
            if strip.action is not None:
                source = str(strip.action.get(LAYER_SOURCE_PROP, "") or "")
            clip_name = source or strip.name
            entries.append((mask, clip_name, _read_strip_influence(strip)))
    return nla_core.layer_summary_text(entries)


def layer_influence(armature: bpy.types.Object) -> float:
    """Current influence (0..1) of the top layer strip on `armature`, default 1.0."""
    strips = _layer_strips(armature)
    if not strips:
        return 1.0
    return _read_strip_influence(strips[-1])


def set_layer_influence(armature: bpy.types.Object, influence: float) -> int:
    """Update influence (0..1) on all layer strips for `armature` (and its held weapon) live."""
    val = max(0.0, min(1.0, float(influence)))
    updated = 0
    for strip in _layer_strips(armature):
        _apply_strip_influence(strip, val)
        updated += 1
    weapon = held_weapon_root(armature)
    if weapon is not None and weapon.type == "ARMATURE":
        for strip in _layer_strips(weapon):
            _apply_strip_influence(strip, val)
            updated += 1
        if updated:
            weapon.update_tag()
    if updated:
        armature.update_tag()
        scene = getattr(bpy.context, "scene", None)
        if scene is not None:
            scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
    return updated


def _cleanup_unused_actions(candidates: set[bpy.types.Action]) -> int:
    """Remove 0-user actions from `candidates` plus any 0-user masked layer clones."""
    removed = 0
    to_check = set(candidates)
    for action in list(bpy.data.actions):
        if action.get(LAYER_MASK_PROP):
            to_check.add(action)
    for action in list(to_check):
        try:
            if action.users == 0 and not action.use_fake_user:
                bpy.data.actions.remove(action)
                removed += 1
        except ReferenceError:
            continue
    return removed


def clear_layers(armature: bpy.types.Object) -> int:
    """Remove only bone-masked layer tracks and free 0-user masked actions, keeping the base chain intact."""
    removed = 0
    discarded: set[bpy.types.Action] = set()
    for track in layer_tracks(armature):
        for strip in track.strips:
            if strip.action is not None:
                discarded.add(strip.action)
        armature.animation_data.nla_tracks.remove(track)
        removed += 1

    weapon = held_weapon_root(armature)
    if weapon is not None and weapon.type == "ARMATURE":
        for track in layer_tracks(weapon):
            for strip in track.strips:
                if strip.action is not None:
                    discarded.add(strip.action)
            weapon.animation_data.nla_tracks.remove(track)
            removed += 1
        wanim = weapon.animation_data
        has_weapon_clip = bool(
            wanim is not None
            and (wanim.action is not None or any(t.strips for t in wanim.nla_tracks))
        )
        if not has_weapon_clip:
            _rest_pose(weapon)
        if weapon_rig.has_rig(weapon):
            weapon_rig.set_clip_mode(weapon, has_weapon_clip)
        if removed:
            weapon.update_tag()

    _cleanup_unused_actions(discarded)
    if removed:
        armature.update_tag()
        scene = getattr(bpy.context, "scene", None)
        if scene is not None:
            scene.frame_set(scene.frame_current, subframe=scene.frame_subframe)
        view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is not None:
            view_layer.update()
    return removed


def _remove_mask_layer_tracks(obj: bpy.types.Object | None, mask: str) -> None:
    """Remove existing bone-masked layer tracks for `mask` on `obj` and purge 0-user masked actions."""
    if obj is None or obj.animation_data is None:
        return
    anim = obj.animation_data
    prefix = nla_core.layer_track_name(mask, 1)
    prefix_sp = prefix + " "
    freed_actions: list[bpy.types.Action] = []
    for track in list(layer_tracks(obj)):
        matches_mask = (
            track.name == prefix
            or track.name.startswith(prefix_sp)
            or any(
                strip.action is not None and strip.action.get(LAYER_MASK_PROP) == mask
                for strip in track.strips
            )
        )
        if not matches_mask:
            continue
        for strip in list(track.strips):
            if strip.action is not None and strip.action.get(LAYER_MASK_PROP):
                freed_actions.append(strip.action)
        anim.nla_tracks.remove(track)
    for act in freed_actions:
        try:
            if act.users == 0 and not act.use_fake_user:
                bpy.data.actions.remove(act)
        except ReferenceError:
            pass


def layer_clip(
    context: bpy.types.Context,
    session: Session,
    armature: bpy.types.Object,
    clip: str,
    *,
    mask: str = nla_core.MASK_UPPER,
    start_frame: int | None = None,
    blend_frames: int = DEFAULT_BLEND_FRAMES,
    influence: float = 1.0,
    match_base_length: bool = True,
    replace: bool = True,
) -> bpy.types.Action:
    """Layer a bone-masked clip on a dedicated NLA track above the base locomotion chain."""
    if mask not in nla_core.VALID_LAYER_MASKS:
        raise ValueError(f"Unknown NLA layer mask {mask!r}; expected one of {sorted(nla_core.VALID_LAYER_MASKS)}.")
    if armature is None or armature.type != "ARMATURE":
        raise RuntimeError("Select an imported third-person agent armature before layering clips.")
    if is_viewmodel_arms(armature):
        raise RuntimeError("Upper/Lower NLA layering is for third-person agent rigs, not first-person arms.")

    anim = armature.animation_data or armature.animation_data_create()
    weapon = held_weapon_root(armature)
    if weapon is not None and weapon.type != "ARMATURE":
        weapon = None

    # Push any single active base clip onto the base CS2 Rigs track first so locomotion keeps playing underneath.
    if not chain_tracks(armature) and anim.action is not None:
        base_start_push = max(0, math.floor(anim.action.frame_range[0]))
        _push_active(armature, base_start_push)
        if weapon is not None:
            _push_active(weapon, base_start_push)

    summary = chain_summary(armature)
    if summary is not None:
        _count, base_start, base_end = summary
        base_span = max(1, base_end - base_start)
    else:
        base_start, base_span = 0, 0

    action = importer.load_clip(context, session, armature, clip, fit_range=False)
    source_slot = anim.action_slot
    layer_length = _clip_length(action)

    weapon_action = (
        weapon.animation_data.action
        if weapon is not None and weapon.animation_data is not None
        else None
    )
    weapon_slot = (
        weapon.animation_data.action_slot
        if weapon_action is not None and weapon is not None and weapon.animation_data is not None
        else None
    )

    masked = _mask_action(action, mask, clip)
    _clear_active(armature)
    _clear_active(weapon)

    start = int(base_start) if start_frame is None else max(0, int(start_frame))
    if chain_tracks(armature):
        _compensate_and_align_layer(
            context,
            armature,
            action,
            source_slot,
            masked,
            mask,
            start,
            layer_length,
            replace=replace,
        )
    if mask in (nla_core.MASK_UPPER, nla_core.MASK_ARMS) and weapon is not None and weapon_action is not None and chain_tracks(weapon):
        weapon_action = _align_chained_action(context, weapon, weapon_action, start)
    should_repeat = bool(match_base_length) and base_span > 0 and nla_core.is_looping_clip(clip)
    repeat = nla_core.compute_layer_repeat(base_span, layer_length, match_base=should_repeat)
    total_length = max(1, int(round(layer_length * repeat)))
    blend = nla_core.clamp_layer_blend(blend_frames, total_length)

    if replace:
        _remove_mask_layer_tracks(armature, mask)
        if mask in (nla_core.MASK_UPPER, nla_core.MASK_ARMS) and weapon is not None:
            _remove_mask_layer_tracks(weapon, mask)

    track = _new_layer_track(armature, mask)
    strip = _place_layer_strip(
        track,
        masked,
        start,
        layer_length,
        repeat=repeat,
        blend=blend,
        influence=influence,
        slot=source_slot,
    )

    # Sync secondary weapon-part tracks (e.g. AK magazine & bolt) onto a matching weapon layer track.
    if mask in (nla_core.MASK_UPPER, nla_core.MASK_ARMS) and weapon is not None and weapon_action is not None:
        weapon_track = _new_layer_track(weapon, mask)
        _place_layer_strip(
            weapon_track,
            weapon_action,
            start,
            layer_length,
            repeat=repeat,
            blend=blend,
            influence=influence,
            slot=weapon_slot,
        )
        if weapon_rig.has_rig(weapon):
            weapon_rig.set_clip_mode(weapon, True)
        weapon.update_tag()

    context.scene.frame_start = min(context.scene.frame_start, math.floor(strip.frame_start))
    context.scene.frame_end = max(context.scene.frame_end, math.ceil(strip.frame_end))
    if armature.get(IN_PLACE_PROP):
        sync_in_place(armature)
    armature.update_tag()
    context.scene.frame_set(context.scene.frame_current, subframe=context.scene.frame_subframe)
    context.view_layer.update()
    return masked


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


def in_place_weapon_constraint(armature: bpy.types.Object) -> bpy.types.Constraint | None:
    if armature is None or armature.type != "ARMATURE":
        return None
    wpn_pivot = armature.pose.bones.get("wpnPivot")
    if wpn_pivot is None:
        return None
    return next((item for item in wpn_pivot.constraints if item.name == IN_PLACE_WEAPON_CONSTRAINT), None)


def _mute_in_place_constraints(armature: bpy.types.Object) -> list[tuple[bpy.types.Constraint, bool]]:
    saved: list[tuple[bpy.types.Constraint, bool]] = []
    for con in (in_place_constraint(armature), in_place_weapon_constraint(armature)):
        if con is not None:
            saved.append((con, bool(con.mute)))
            con.mute = True
    return saved


def _restore_in_place_constraints(saved: list[tuple[bpy.types.Constraint, bool]]) -> None:
    for con, was_muted in saved:
        try:
            con.mute = was_muted
        except ReferenceError:
            pass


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


def _install_weapon_in_place_drivers(
    armature: bpy.types.Object,
    con: bpy.types.Constraint,
) -> None:
    """Drive `wpnPivot`'s `In-Place Weapon Offset` by `anchor_xy - unconstrained_pelvis_xy`.

    In CS2's worldmodel skeleton, `wpnPivot` is a sibling of `pelvis` under
    `root_motion` rather than a child of `pelvis`. Shifting `wpnPivot` by the
    exact horizontal delta `LIMIT_LOCATION` applies to `pelvis` keeps the held
    weapon locked to the hands to 0.000 mm across locomotion clips, NLA chains,
    and layers — using pure-arithmetic C++ simple expressions that evaluate even
    when Blender's Auto-Run Python Scripts is disabled.
    """
    bones = armature.data.bones
    pose_bones = armature.pose.bones
    if "pelvis" not in bones or "root_motion" not in bones or "root_motion" not in pose_bones:
        return
    pr = pose_bones["root_motion"]
    m_eff = pr.matrix @ bones["root_motion"].matrix_local.inverted() @ bones["pelvis"].matrix_local
    expr_x, cols_x = nla_core.in_place_axis_expression(m_eff[0], "ax")
    expr_y, cols_y = nla_core.in_place_axis_expression(m_eff[1], "ay")

    for prop_name, expr, anchor_var, anchor_attr, used_cols in (
        ("to_min_x", expr_x, "ax", "min_x", cols_x),
        ("to_min_y", expr_y, "ay", "min_y", cols_y),
    ):
        try:
            con.driver_remove(prop_name)
        except (TypeError, RuntimeError):
            pass
        fc = con.driver_add(prop_name)
        drv = fc.driver
        drv.type = "SCRIPTED"
        v_anchor = drv.variables.new()
        v_anchor.name = anchor_var
        v_anchor.type = "SINGLE_PROP"
        v_anchor.targets[0].id = armature
        v_anchor.targets[0].data_path = (
            f'pose.bones["pelvis"].constraints["{IN_PLACE_CONSTRAINT}"].{anchor_attr}'
        )
        for col in used_cols:
            v_loc = drv.variables.new()
            v_loc.name = f"p{col}"
            v_loc.type = "SINGLE_PROP"
            v_loc.targets[0].id = armature
            v_loc.targets[0].data_path = f'pose.bones["pelvis"].location[{col}]'
        drv.expression = expr


def _sync_weapon_in_place(armature: bpy.types.Object, bone: bpy.types.PoseBone, on: bool) -> None:
    """Keep `wpnPivot` synchronized with `pelvis`'s In-Place horizontal lock on third-person rigs."""
    wpn_pivot = armature.pose.bones.get("wpnPivot")
    if wpn_pivot is None or bone.name != "pelvis" or "root_motion" not in armature.pose.bones:
        return
    con = in_place_weapon_constraint(armature)
    if not on:
        if con is not None:
            con.mute = True
            con.influence = 0.0
        return
    if con is None:
        con = wpn_pivot.constraints.new("TRANSFORM")
        con.name = IN_PLACE_WEAPON_CONSTRAINT
        con.target = armature
        con.subtarget = "root_motion"
        con.target_space = "POSE"
        con.owner_space = "POSE"
        con.map_from = "LOCATION"
        con.map_to = "LOCATION"
        con.mix_mode = "ADD"
        con.use_motion_extrapolate = False
        # Place above any RIG_COPY constraint so Rig Mode controls override it cleanly.
        if len(wpn_pivot.constraints) > 1:
            wpn_pivot.constraints.move(len(wpn_pivot.constraints) - 1, 0)
    _install_weapon_in_place_drivers(armature, con)
    con.mute = False
    con.influence = 1.0


def set_in_place(context: bpy.types.Context, armature: bpy.types.Object, on: bool) -> bool:
    """Lock the rig's horizontal root translation (and held weapon pivot) without touching its vertical bob.

    The anchor is the root bone's current armature-space X/Y, so switching it on
    never moves the character. On third-person agents, `wpnPivot` gets a paired
    additive Pose-space offset driven by `anchor_xy - unconstrained_pelvis_xy`
    so the held weapon stays locked in both hands across every clip and NLA strip.
    """
    bone = in_place_bone(armature)
    if bone is None:
        raise RuntimeError(f"{armature.name} has no pelvis or root_motion bone to hold in place.")
    constraint = next((item for item in bone.constraints if item.name == IN_PLACE_CONSTRAINT), None)
    wpn_con = in_place_weapon_constraint(armature)
    already_on = bool(armature.get(IN_PLACE_PROP, False)) and constraint is not None and not constraint.mute

    if on:
        if constraint is None:
            constraint = _new_constraint(bone)
        if not already_on:
            constraint.mute = True  # read the unconstrained pose at this frame
            if wpn_con is not None:
                wpn_con.mute = True
            context.view_layer.update()
            _set_anchor(constraint, bone.head.x, bone.head.y)
        constraint.mute = False
        constraint.influence = 1.0
        _sync_weapon_in_place(armature, bone, True)
        armature[IN_PLACE_PROP] = True
    else:
        if constraint is not None:
            constraint.mute = True
            constraint.influence = 0.0
        _sync_weapon_in_place(armature, bone, False)
        armature[IN_PLACE_PROP] = False
    armature.update_tag()
    context.view_layer.update()
    return on


def sync_in_place(armature: bpy.types.Object) -> bool:
    """Make the saved In-Place state match its pelvis and weapon constraints after a file is opened."""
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
        _sync_weapon_in_place(armature, bone, False)
        return False
    if constraint is None:
        rest = armature.data.bones[bone.name].head_local
        constraint = _new_constraint(bone)
        _set_anchor(constraint, rest.x, rest.y)
    constraint.mute = False
    constraint.influence = 1.0
    _sync_weapon_in_place(armature, bone, True)
    return True
