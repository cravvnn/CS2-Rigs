"""First-person control rig for the viewmodel arms, wrists, fingers and weapon.

Same architecture as the full-body rig in ``rig.py``: the game bones are never
renamed, re-parented or re-rolled, so the viewmodel clips and the POV camera keep
working. The rig adds what an animator grabs *on top*::

    CTL_<bone>   anatomical control (Y down the limb, Z forward)
      MCH_<bone> rest matrix of the game bone, parented to the control
        <bone>   Copy Transforms from MCH_<bone>  -> the pose is exact

IK is the third layer: real ``IK_`` bones whose heads sit on the shoulder, the
elbow and the wrist, a second ``MCH_<bone>_IK`` per bone, and a driven
Copy Transforms influence that blends the game arm between the FK and IK twins.
Switching therefore never touches the game hierarchy.

Two details are specific to the viewmodel skeleton:

* The upper arm is ``armUpperShoulder_*`` (the skeleton has no usable clavicle),
  and the sleeve mesh is skinned to ``arm_upper_*``, which the game parents
  *under the forearm* as a straighten helper. ``MCH_arm_upper_*`` is parented to
  the game upper arm and drives the sleeve bone, so the sleeve follows the arm
  exactly in FK, in IK and (through the muted constraint) in Clip Mode.
* The weapon object is bone-parented to ``wpn`` by ``importer.attach_weapon``,
  so one ``CTL_wpn`` control carries it. ``wpnHand_L`` / ``wpnHand_R`` are the
  weapon's own hand mounts; the left-hand IK control follows ``wpnHand_L``.

Twist constraints are the game's, added by ``rig._add_twists`` when the arms are
imported. They are kept (and rebuilt on removal) because the forearm skin is
weighted to the twist bones, and because they work in Clip Mode too.

Clip Mode
---------
Every constraint the rig adds is named ``RIG_*``, so ``set_clip_mode`` can mute
them all and let a viewmodel clip or a CS2 Rigs NLA chain play untouched on the
raw skeleton. Switching back captures the evaluated pose onto the controls
first, so the arms do not snap back to the bind pose.
"""

from __future__ import annotations

import bpy
from mathutils import Vector

from . import rig, rig_layout
from .core import fprigdata as fpdata
from .core import rigdata, targets

CTL = rigdata.CTL
MCH = rigdata.MCH
IKB = rigdata.IKB
RIG_CON = rigdata.RIG_CON
PARENT_CONSTRAINT = rigdata.PARENT_CONSTRAINT
PROP_IK = rigdata.PROP_IK
PROP_CLIP = rigdata.PROP_CLIP
FP_RIG_VERSION = fpdata.FP_RIG_VERSION
FP_RIG_VERSION_PROP = fpdata.FP_RIG_VERSION_PROP
SIDES = fpdata.SIDES
FOLLOWS = fpdata.FOLLOWS
CONTROLS = fpdata.CONTROLS
arm_switch = fpdata.switch_prop

FORWARD = Vector((0.0, -1.0, 0.0))
UP = Vector((0.0, 0.0, 1.0))

# direction taken from the child's head (the real joint), not the fake tail
NEXT = dict(rigdata.CHAIN_NEXT)
for _side in SIDES:
    NEXT[fpdata.UPPER[_side]] = fpdata.FOREARM[_side]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def has_rig(ob) -> bool:
    return bool(
        ob
        and ob.type == "ARMATURE"
        and ob.get(FP_RIG_VERSION_PROP) == FP_RIG_VERSION
        and any(bone.name.startswith(CTL) for bone in ob.data.bones)
    )


def rigged_limbs(armature) -> list[tuple[str, str]]:
    """The limbs this rig has IK controls for, in panel order."""
    return fpdata.rigged_limbs(armature.pose.bones.keys())


def switch_prop(limb: str, side: str) -> str:
    """The armature switch for a limb, matching ``rig.switch_prop`` (arms only)."""
    if limb != "arm":
        raise ValueError("The first-person rig only has arm switches")
    return arm_switch(side)


def _world_delta(ob, bone_name):
    rest = ob.data.bones[bone_name].matrix_local
    return ob.pose.bones[bone_name].matrix @ rest.inverted()


def _depth(pose_bone) -> int:
    return len(pose_bone.parent_recursive)


def _direction(heads, mats, game):
    """The way a bone really points and the length of the joint it spans."""
    next_name = NEXT.get(game)
    if next_name and next_name in heads and (heads[next_name] - heads[game]).length > 1e-4:
        delta = heads[next_name] - heads[game]
        return delta.normalized(), delta.length
    if game == fpdata.ROOT:
        return UP, 0.25
    if game == fpdata.WEAPON:
        return (mats[game].to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized(), 0.15
    return (mats[game].to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized(), 0.08


def _reset_twists(armature) -> int:
    """Rebuild the game's twist constraints, so they are there exactly once."""
    for pose_bone in armature.pose.bones:
        for constraint in list(pose_bone.constraints):
            if constraint.name == rigdata.TWIST_CONSTRAINT:
                pose_bone.constraints.remove(constraint)
    return rig._add_twists(armature)


# --------------------------------------------------------------------------- #
# removal
# --------------------------------------------------------------------------- #
def remove(ob, quiet=False) -> None:
    """Strip every trace of the first-person rig. The game skeleton is untouched."""
    if ob is None or ob.type != "ARMATURE":
        return
    rig._set_active(ob)

    for pose_bone in ob.pose.bones:
        for constraint in list(pose_bone.constraints):
            if constraint.name.startswith(RIG_CON) or constraint.name == PARENT_CONSTRAINT:
                pose_bone.constraints.remove(constraint)

    animation = ob.animation_data
    if animation is not None:
        for curve in list(animation.drivers):
            path = curve.data_path
            if RIG_CON in path or PROP_IK in path or '["ik_' in path or PARENT_CONSTRAINT in path:
                animation.drivers.remove(curve)
    for pose_bone in list(ob.pose.bones):
        try:
            ob.driver_remove(f'pose.bones["{pose_bone.name}"].hide')
        except Exception:
            pass

    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = ob.data.edit_bones
    doomed = [
        bone
        for bone in edit_bones
        if rigdata.is_rig_bone(bone.name) or rigdata.is_old_rig_bone(bone.name)
    ]
    for bone in doomed:
        edit_bones.remove(bone)
    bpy.ops.object.mode_set(mode="OBJECT")

    # The clips rely on the game's own twist constraints, so they always end up
    # back on the stock skeleton, even if an imported file predates them.
    twists = _reset_twists(ob)

    doomed_keys = [
        key
        for key in ob.keys()
        if key in FOLLOWS or key.startswith("ik_") or key in (FP_RIG_VERSION_PROP, PROP_CLIP)
    ]
    for key in doomed_keys:
        del ob[key]

    rig_layout.remove_shapes(ob)
    rig_layout.cleanup(ob)
    try:
        ob.data.display_type = "STICK"
    except Exception:
        pass
    try:
        ob.show_in_front = False
    except Exception:
        pass

    if not quiet:
        print(f"[cs2rig] removed {len(doomed)} first-person rig bones, {twists} twist constraints kept")


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def build(ob, ik_default=True, make_widgets=True):
    """Build the control rig on first-person arms. Idempotent."""
    if ob is None or ob.type != "ARMATURE":
        raise ValueError("Select the first-person arms armature first")
    if not targets.is_viewmodel_arms(ob):
        raise ValueError("This is not an imported first-person arms armature")

    remove(ob, quiet=True)

    arm = ob.data
    heads, tails, mats, parents = rig._points(arm)
    for side in SIDES:
        for bone in fpdata.arm_chain(side):
            if bone not in heads:
                raise ValueError(f"Not a viewmodel arms skeleton - '{bone}' is missing")
    if fpdata.WEAPON not in heads:
        raise ValueError(f"Not a viewmodel arms skeleton - '{fpdata.WEAPON}' is missing")

    rig._set_active(ob)

    ik_chain = []  # (chain end bone, rest elbow, rest tip, pole control, target control)
    switches = []  # (IK control, [(game bone, constraint), ...])
    palm_normal = {}

    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = arm.edit_bones

    def ctl(name, head, tail, parent, ref=FORWARD):
        bone = edit_bones.new(name)
        bone.head = Vector(head)
        bone.tail = Vector(tail)
        if (bone.tail - bone.head).length < 1e-4:
            bone.tail = bone.head + FORWARD * 0.03
        bone.use_deform = False
        bone.use_connect = False
        if parent:
            bone.parent = edit_bones[parent]
        try:
            bone.align_roll(Vector(ref))
        except Exception:
            pass
        return bone

    def xform(name, game, parent):
        bone = edit_bones.new(name)
        bone.head = heads[game]
        bone.tail = tails[game]
        bone.align_roll(mats[game].to_3x3() @ Vector((0.0, 0.0, 1.0)))
        bone.use_deform = False
        bone.use_connect = False
        if parent:
            bone.parent = edit_bones[parent]
        return bone

    def control(game, parent, tail=None, ref=FORWARD, scale=0.6):
        """Anatomical control plus the rest-preserving bone that drives the game bone."""
        delta, length = _direction(heads, mats, game)
        if tail is None:
            tail = heads[game] + delta * max(min(length * scale, 0.15), 0.03)
        ref = Vector(ref)
        if fpdata.is_finger_bone(game):
            # local X = curl axis, so +X rotation always bends toward the palm
            side = game[-1]
            wrist = heads.get(fpdata.HAND[side])
            along = Vector(tail) - heads[game]
            if wrist is not None and along.length > 1e-6:
                axis = along.normalized().cross(wrist - heads[game])
                if axis.length > 1e-6:
                    axis.normalize()
                    ref = axis.cross(along.normalized())
        ctl(CTL + game, heads[game], tail, parent, ref)
        xform(MCH + game, game, CTL + game)
        return CTL + game

    def ik_bone(name, head, tail, parent):
        bone = edit_bones.new(name)
        bone.head = Vector(head)
        bone.tail = Vector(tail)
        bone.use_deform = False
        bone.use_connect = False
        if parent:
            bone.parent = edit_bones[parent]
        try:
            bone.align_roll(FORWARD)
        except Exception:
            pass
        return bone

    # --- root --------------------------------------------------------------- #
    control(fpdata.ROOT, None, tail=heads[fpdata.ROOT] + UP * 0.25)

    # --- arms, hands and fingers -------------------------------------------- #
    for side in SIDES:
        upper, lower, hand = fpdata.arm_chain(side)
        control(upper, CTL + fpdata.ROOT)
        control(lower, CTL + upper)
        control(hand, CTL + lower, tail=heads[f"finger_middle_meta_{side}"], scale=0.8)

        across = heads[f"finger_index_meta_{side}"] - heads[f"finger_pinky_meta_{side}"]
        hand_dir = heads[f"finger_middle_meta_{side}"] - heads[hand]
        if across.length > 1e-5 and hand_dir.length > 1e-5:
            palm_normal[side] = across.cross(hand_dir).normalized()

        shoulder, elbow, tip = heads[upper], heads[lower], heads[hand]
        pole = rig.pole_point(shoulder, elbow, tip, fpdata.POLE_DISTANCE)
        ctl(
            f"CTL_elbow_pole_{side}",
            pole,
            pole + (pole - elbow).normalized() * 0.10,
            CTL + fpdata.ROOT,
        )

        ik_bone(IKB + upper, shoulder, elbow, CTL + upper)
        ik_bone(IKB + lower, elbow, tip, IKB + upper)
        xform(MCH + upper + "_IK", upper, IKB + upper)
        xform(MCH + lower + "_IK", lower, IKB + lower)

        ctl(f"CTL_hand_ik_{side}", tip, tip + (tip - elbow).normalized() * 0.09, CTL + fpdata.ROOT)
        xform(f"MCH_hand_{side}_IK", hand, f"CTL_hand_ik_{side}")

        ik_chain.append((IKB + lower, elbow, tip, f"CTL_elbow_pole_{side}", f"CTL_hand_ik_{side}"))

        # The sleeve is a cuff skinned to arm_upper_* / the straighten helper,
        # both of which the game parents under the forearm. The cuff control is
        # parented to the *game* forearm so the cuff follows FK and IK alike,
        # and Capture can put a clip's own cuff pose back on it.
        control(
            fpdata.SLEEVE[side],
            lower,
            tail=heads[fpdata.SLEEVE[side]]
            + (mats[fpdata.SLEEVE[side]].to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized() * 0.10,
        )
        xform(fpdata.MCH_STRAIGHTEN[side], fpdata.STRAIGHTEN[side], lower)

        # fingers hang off the *game* hand so they follow IK and FK alike
        for chain in fpdata.finger_chains(side):
            parent = hand
            for bone in chain:
                control(bone, parent, ref=palm_normal.get(side, FORWARD), scale=0.7)
                parent = CTL + bone

    # --- weapon mount ------------------------------------------------------- #
    control(fpdata.WEAPON, None, tail=heads[fpdata.WEAPON] + UP * 0.15)

    # The clip animates the weapon's hand mounts too. Freezing them at their
    # rest offset on the weapon keeps Left Hand Follows Weapon meaningful when
    # the artist poses the weapon in Rig Mode.
    for side in SIDES:
        xform(fpdata.MCH + fpdata.WEAPON_HAND[side], fpdata.WEAPON_HAND[side], CTL + fpdata.WEAPON)

    bpy.ops.object.mode_set(mode="OBJECT")

    # --- constraints -------------------------------------------------------- #
    pose_bones = ob.pose.bones

    def copy_tr(bone_name, target, name=RIG_CON + "COPY"):
        constraint = pose_bones[bone_name].constraints.new("COPY_TRANSFORMS")
        constraint.name = name
        constraint.target = ob
        constraint.subtarget = target
        constraint.target_space = "WORLD"
        constraint.owner_space = "WORLD"
        constraint.mix_mode = "REPLACE"
        return constraint

    # every controlled game bone copies its rest-preserving mechanism bone
    controlled = [
        bone.name[len(CTL):]
        for bone in arm.bones
        if bone.name.startswith(CTL) and (MCH + bone.name[len(CTL):]) in arm.bones
    ]
    for game in controlled:
        copy_tr(game, MCH + game)

    for side in SIDES:
        copy_tr(fpdata.STRAIGHTEN[side], fpdata.MCH_STRAIGHTEN[side], RIG_CON + "SLEEVE")
    for side in SIDES:
        copy_tr(fpdata.WEAPON_HAND[side], fpdata.MCH + fpdata.WEAPON_HAND[side], RIG_CON + "MOUNT")

    for side in SIDES:
        upper, lower, hand = fpdata.arm_chain(side)
        ik_upper = copy_tr(upper, MCH + upper + "_IK", RIG_CON + "IK")
        ik_lower = copy_tr(lower, MCH + lower + "_IK", RIG_CON + "IK")
        ik_hand = copy_tr(hand, f"MCH_hand_{side}_IK", RIG_CON + "IK")
        solver = pose_bones[IKB + lower].constraints.new("IK")
        solver.name = RIG_CON + "IK"
        solver.target, solver.subtarget = ob, f"CTL_hand_ik_{side}"
        solver.pole_target, solver.pole_subtarget = ob, f"CTL_elbow_pole_{side}"
        solver.chain_count = 2
        solver.use_stretch = False
        switches.append(
            (f"CTL_hand_ik_{side}", [(upper, ik_upper), (lower, ik_lower), (hand, ik_hand)])
        )

    # --- switch properties + drivers --------------------------------------- #
    for control_name, constraints in switches:
        side = control_name[-1]
        prop = arm_switch(side)
        rig._switch_ui(ob, prop, f"Arm {side}: 0 = FK, 1 = IK", 1.0 if ik_default else 0.0)
        value = 1.0 if ik_default else 0.0
        pose_bones[control_name][PROP_IK] = value
        try:
            pose_bones[control_name].id_properties_ui(PROP_IK).update(
                min=0.0,
                max=1.0,
                soft_min=0.0,
                soft_max=1.0,
                default=value,
                subtype="FACTOR",
                description="0 = FK, 1 = IK (driven by the armature switch)",
            )
        except Exception:
            pass
        for bone_name, constraint in constraints:
            path = f'pose.bones["{bone_name}"].constraints["{constraint.name}"].influence'
            try:
                rig._drive(ob, path, prop)
            except Exception as exc:  # pragma: no cover
                print(f"[cs2rig] driver failed on {path}: {exc}")
        try:
            # mirror the switch on the control, where animators look for it
            rig._drive(ob, f'pose.bones["{control_name}"]["{PROP_IK}"]', prop)
        except Exception as exc:  # pragma: no cover
            print(f"[cs2rig] mirror driver failed on {control_name}: {exc}")

    for prop, (owner_name, target_name, label) in FOLLOWS.items():
        if owner_name not in pose_bones or target_name not in pose_bones:
            continue
        rig._switch_ui(ob, prop, label, 0.0)
        constraint = pose_bones[owner_name].constraints.new("CHILD_OF")
        constraint.name = PARENT_CONSTRAINT
        constraint.target = ob
        constraint.subtarget = target_name
        path = f'pose.bones["{owner_name}"].constraints["{PARENT_CONSTRAINT}"].influence'
        rig._drive(ob, path, prop, "ik")

    ob.update_tag()
    bpy.context.view_layer.update()

    # --- twist distribution ------------------------------------------------- #
    _reset_twists(ob)

    # --- pole angles -------------------------------------------------------- #
    rig._solve_poles(ob, ik_chain)

    # --- display ------------------------------------------------------------ #
    rig_layout.organise(ob)
    if make_widgets:
        try:
            rig_layout.add_shapes(ob)
        except Exception as exc:
            print(f"[cs2rig] widget setup skipped: {exc}")

    ob[FP_RIG_VERSION_PROP] = FP_RIG_VERSION
    ob[PROP_CLIP] = False
    ob.update_tag()
    bpy.context.view_layer.update()
    return ob


# --------------------------------------------------------------------------- #
# clip mode / snapping
# --------------------------------------------------------------------------- #
def clip_mode(ob) -> bool:
    return bool(ob and ob.get(PROP_CLIP, False))


def _refresh_follows(ob) -> None:
    """Keep every switched-on follow where it is after the constraints come back."""
    pose_bones = ob.pose.bones
    for prop, (owner_name, target_name, _label) in FOLLOWS.items():
        if ob.get(prop, 0.0) < 0.5:
            continue
        constraint = pose_bones[owner_name].constraints.get(PARENT_CONSTRAINT)
        if constraint is not None and target_name in pose_bones:
            constraint.inverse_matrix = pose_bones[target_name].matrix.inverted()


def set_clip_mode(ob, clip) -> None:
    """Mute every rig constraint so viewmodel clips and NLA chains play raw.

    The follow switches are muted too, so a weapon that is following a hand
    cannot be pulled away from the clip's own pose. Their state is kept, so Rig
    Mode hands them back.
    """
    if ob is None or not has_rig(ob):
        return
    if not clip:
        _refresh_follows(ob)
    for pose_bone in ob.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.name.startswith(RIG_CON) or constraint.name == PARENT_CONSTRAINT:
                constraint.mute = bool(clip)
    ctrl_coll = ob.data.collections.get(rig_layout.COLL_CTRL)
    if ctrl_coll is not None:
        ctrl_coll.is_visible = not bool(clip)
    ob[PROP_CLIP] = bool(clip)
    ob.update_tag()
    bpy.context.view_layer.update()


def capture_pose(ob) -> int:
    """Put the pose the clip is showing onto the controls.

    Called when leaving Clip Mode with a viewmodel clip or a CS2 Rigs NLA chain
    loaded: the rig then holds the frame instead of snapping back to the bind
    pose. Without a clip there is nothing to capture and the controls are left
    alone.
    """
    if not rig.has_active_clip(ob):
        return 0

    pose_bones = ob.pose.bones
    pairs = [
        (pose_bone.name, pose_bone.name[len(CTL):])
        for pose_bone in pose_bones
        if pose_bone.name.startswith(CTL)
        and pose_bone.name[len(CTL):] in ob.data.bones
        and (MCH + pose_bone.name[len(CTL):]) in ob.data.bones
    ]
    deltas = {game: _world_delta(ob, game) for _control, game in pairs}
    for control_name, game in sorted(pairs, key=lambda pair: _depth(pose_bones[pair[0]])):
        pose_bones[control_name].matrix = deltas[game] @ ob.data.bones[control_name].matrix_local
        bpy.context.view_layer.update()

    for side in SIDES:
        control_name = f"CTL_hand_ik_{side}"
        if control_name not in pose_bones:
            continue
        if ob[arm_switch(side)] < 0.5:
            continue
        hand = fpdata.hand_bone(side)
        if hand not in deltas:
            continue
        pose_bones[control_name].matrix = deltas[hand] @ ob.data.bones[control_name].matrix_local
        upper = pose_bones[fpdata.upper_bone(side)]
        lower = pose_bones[fpdata.forearm_bone(side)]
        tip = pose_bones[hand]
        point = rig.pole_point(upper.head, lower.head, tip.head, fpdata.POLE_DISTANCE)
        pole_bone = pose_bones[f"CTL_elbow_pole_{side}"]
        matrix = pole_bone.matrix.copy()
        matrix.translation = point
        pole_bone.matrix = matrix
        bpy.context.view_layer.update()
    return len(pairs)


def enter_rig_mode(ob) -> None:
    """Leave Clip Mode, keeping the clip's current pose on the controls."""
    if clip_mode(ob):
        capture_pose(ob)
    set_clip_mode(ob, False)


def snap(ob, limb, side, to_ik) -> None:
    """Switch FK <-> IK for one first-person arm without moving it."""
    if limb != "arm":
        raise ValueError("The first-person rig only has arm controls")
    upper, lower, hand = fpdata.arm_chain(side)
    switch = arm_switch(side)
    target = f"CTL_hand_ik_{side}"
    pole = f"CTL_elbow_pole_{side}"

    pose_bones = ob.pose.bones
    if to_ik:
        shoulder = pose_bones[upper].head.copy()
        elbow = pose_bones[lower].head.copy()
        tip = pose_bones[hand].head.copy()
        point = rig.pole_point(shoulder, elbow, tip, fpdata.POLE_DISTANCE)
        matrix = pose_bones[pole].matrix.copy()
        matrix.translation = point
        pose_bones[pole].matrix = matrix
        bpy.context.view_layer.update()

        delta = _world_delta(ob, hand)
        pose_bones[target].matrix = delta @ ob.data.bones[target].matrix_local
        ob[switch] = 1.0
        ob.update_tag()
    else:
        # Read the pose the IK is showing before the drivers switch back: in
        # background mode a depsgraph update can lag the switch, so the deltas
        # must be taken while the IK result is still live.
        deltas = {name: _world_delta(ob, name) for name in (upper, lower, hand)}
        ob[switch] = 0.0
        ob.update_tag()
        bpy.context.view_layer.update()
        for name in (upper, lower, hand):
            control_name = CTL + name
            pose_bones[control_name].matrix = deltas[name] @ ob.data.bones[control_name].matrix_local
            bpy.context.view_layer.update()
    bpy.context.view_layer.update()


def snap_ik_to_fk(context, armature, limb, side) -> None:
    """Move the IK control onto the current pose and switch the arm to IK."""
    snap(armature, limb, side, True)


def snap_fk_to_ik(context, armature, limb, side) -> None:
    """Copy the IK result onto the FK controls and switch the arm back to FK."""
    snap(armature, limb, side, False)


# --------------------------------------------------------------------------- #
# follow switches
# --------------------------------------------------------------------------- #
def follows(armature) -> list[str]:
    """The follow switches this rig has."""
    return [prop for prop in FOLLOWS if prop in armature.keys()]


def set_follow(context, armature, prop, on) -> None:
    """Make one bone follow another, or let it go, without moving it."""
    owner_name, target_name, _label = FOLLOWS[prop]
    pose_bones = armature.pose.bones
    owner, target = pose_bones[owner_name], pose_bones[target_name]
    if on and owner_name == f"{CTL}hand_ik_L":
        # The hand control only matters under IK; bring it onto the hand first.
        if armature[arm_switch("L")] < 0.5:
            snap_ik_to_fk(context, armature, "arm", "L")
    kept = owner.matrix.copy()
    constraint = owner.constraints.get(PARENT_CONSTRAINT)
    if constraint is None:
        raise RuntimeError(f"{owner_name} has no follow constraint")
    if on:
        # Start following from where both bones are now.
        constraint.inverse_matrix = target.matrix.inverted()
    armature[prop] = 1.0 if on else 0.0
    armature.update_tag()
    context.view_layer.update()
    if not on:
        owner.matrix = kept
        context.view_layer.update()


# --------------------------------------------------------------------------- #
# panel-facing wrappers (the 0.5.0 names)
# --------------------------------------------------------------------------- #
def build_rig(context, armature) -> list[tuple[str, str]]:
    """Add the first-person controls to imported arms. Returns the limbs that got IK."""
    if not has_rig(armature):
        build(armature)
    return rigged_limbs(armature)


def remove_rig(context, armature) -> None:
    """Take the controls off again, leaving the arms and their animation as imported."""
    remove(armature)
