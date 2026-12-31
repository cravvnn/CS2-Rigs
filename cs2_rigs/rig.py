"""Full-body animation controls added on top of the game skeleton.

The 94 game bones are never renamed, re-parented or re-oriented: their names,
parents, rest matrices and skin weights are what the clip pipeline and the game
export depend on. The rig adds controls and mechanism bones *on top* and drives
the game bones with constraints.

How a game bone is driven
-------------------------
Source bones have fake lengths (``root_motion`` is 1.09 m, ``ankle_L`` 0.16 m)
and arbitrary rolls - the upper-arm bone points forward, the finger bones point
sideways. A control with those axes is horrible to animate, and
``Copy Transforms`` only reproduces a pose exactly when owner and target share a
rest matrix. So every driven game bone gets two layers::

    CTL_<bone>   anatomical control (Y down the limb, Z forward) - what you grab
      MCH_<bone> rest matrix of the game bone, parented to the control
        <bone>   Copy Transforms from MCH_<bone>  -> the pose is exact

IK needs bones whose head/tail sit on real joints, so the IK chain is a third
set of ``IK_*`` bones, and it drives a second ``MCH_<bone>_IK`` which the game
bone blends to with ``Copy Transforms`` influence. Switching FK/IK therefore
never touches the game hierarchy.

Twist bones are separate: the game turns them itself and clips carry nothing
for them, so they get constraints that are always on (also in Clip Mode) and
follow the real wrist/forearm twist.

Clip Mode
---------
The rig overrides every bone it touches, so a game clip loaded on top looks
frozen unless every ``RIG_`` constraint is muted *and* the game's eye-look
morphs are handed back. ``set_clip_mode(ob, True)`` does both; ``False``
restores the controls. Switching back captures the clip pose onto the controls
first, so the character does not jump.
"""

from __future__ import annotations

import json
import math

import bpy
from mathutils import Vector

from . import rig_layout
from .core import eyes as eyes_core
from .core import rigdata

CTL = rigdata.CTL
MCH = rigdata.MCH
IKB = rigdata.IKB
RIG_CON = rigdata.RIG_CON
RIG_VERSION = rigdata.RIG_VERSION
RIG_VERSION_PROP = rigdata.RIG_VERSION_PROP
CONSTRAINT_PREFIX = rigdata.CONSTRAINT_PREFIX
PARENT_CONSTRAINT = rigdata.PARENT_CONSTRAINT
TWIST_CONSTRAINT = rigdata.TWIST_CONSTRAINT
PROP_IK = rigdata.PROP_IK
PROP_CLIP = rigdata.PROP_CLIP
SIDES = rigdata.SIDES
SPINE = rigdata.SPINE
FINGERS = rigdata.FINGERS
FOLLOWS = rigdata.FOLLOWS
TWISTS = rigdata.TWISTS
LIMBS = rigdata.LIMBS
EYE_TARGET = rigdata.EYE_TARGET
EYE_LOCK_PROP = rigdata.EYE_LOCK_PROP
EYE_OVERRIDE_PROP = rigdata.EYE_OVERRIDE_PROP
EYE_TARGET_DISTANCE = rigdata.EYE_TARGET_DISTANCE
BLINK_KEY = rigdata.BLINK_KEY
switch_prop = rigdata.switch_prop
limb_bones = rigdata.limb_bones
is_rig_bone = rigdata.is_rig_bone

FORWARD = Vector((0.0, -1.0, 0.0))
UP = Vector((0.0, 0.0, 1.0))
EYE_LOOK_PREFIX = "look"
EYE_AIM_BONE = "MCH_eye_aim_r"
COLL_EYE = "CS2 Eye Control"
_EYE_OVERRIDE_BONES = frozenset(
    {
        EYE_TARGET,
        f"{CTL}{EYE_TARGET}",
        "MCH_eye_aim_l",
        "MCH_eye_aim_r",
        "eyeball_l",
        "eyeball_r",
    }
)
IK_CHAIN_NEXT = rigdata.CHAIN_NEXT


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def has_rig(ob) -> bool:
    return bool(
        ob
        and ob.type == "ARMATURE"
        and ob.get(RIG_VERSION_PROP) in (5, RIG_VERSION)
        and any(b.name.startswith(CTL) for b in ob.data.bones)
    )


def eye_override(ob) -> bool:
    """True when eye controls stay active even while playing a Clip Mode animation."""
    if not has_rig(ob):
        return False
    default_on = int(ob.get(RIG_VERSION_PROP, 0)) >= RIG_VERSION
    return bool(ob.get(EYE_OVERRIDE_PROP, default_on))


def set_eye_override(ob, enabled: bool) -> bool:
    """Enable or disable posing eyes on top of Clip Mode clips."""
    if not has_rig(ob):
        return False
    ob[EYE_OVERRIDE_PROP] = bool(enabled)
    if clip_mode(ob):
        set_clip_mode(ob, True)
    else:
        eye_coll = ob.data.collections.get(COLL_EYE)
        if eye_coll is not None:
            eye_coll.is_visible = True
        ob.update_tag()
        bpy.context.view_layer.update()
    return True


def _is_eye_override_constraint(bone_name: str, constraint_name: str) -> bool:
    if bone_name not in _EYE_OVERRIDE_BONES:
        return False
    if bone_name == f"{CTL}{EYE_TARGET}" and constraint_name == PARENT_CONSTRAINT:
        return True
    return constraint_name in (RIG_CON + "EYE", RIG_CON + "EYE_LIMIT")


def rigged_limbs(armature) -> list[tuple[str, str]]:
    """The limbs this rig has IK controls for, in panel order."""
    return [
        (limb, side)
        for limb in LIMBS
        for side in SIDES
        if f"{CTL}{'hand' if limb == 'arm' else 'foot'}_ik_{side}" in armature.pose.bones
    ]


def _points(arm):
    heads = {b.name: b.head_local.copy() for b in arm.bones}
    tails = {b.name: b.tail_local.copy() for b in arm.bones}
    mats = {b.name: b.matrix_local.copy() for b in arm.bones}
    parents = {b.name: (b.parent.name if b.parent else None) for b in arm.bones}
    return heads, tails, mats, parents


def _set_active(ob):
    if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    ob.hide_set(False)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob


def _store_originals(ob, heads, tails, mats, parents):
    ob["cs2rig_originals"] = json.dumps(
        {
            name: {
                "parent": parents[name],
                "head": list(heads[name]),
                "tail": list(tails[name]),
                "matrix": [list(row) for row in mats[name]],
            }
            for name in heads
        }
    )


def original_bones(ob) -> dict:
    raw = ob.get("cs2rig_originals")
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def pole_point(shoulder, elbow, tip, distance=0.30):
    """Pole target in the rest chain plane, on the joint's bump side.

    Keeps the IK chain able to reproduce its rest pose exactly once the pole
    angle is right, instead of pulling it a couple of degrees off plane.
    """
    shoulder, elbow, tip = Vector(shoulder), Vector(elbow), Vector(tip)
    axis = tip - shoulder
    if axis.length < 1e-6:
        return elbow + Vector((0.0, distance, 0.0))
    axis.normalize()
    bump = (elbow - shoulder) - (elbow - shoulder).dot(axis) * axis
    if bump.length < 1e-6:
        return elbow + Vector((0.0, distance, 0.0))
    return elbow + bump.normalized() * distance


def _drive(armature, path: str, prop: str, expression: str = "ik") -> None:
    """Drive a property from an armature switch, with a simple expression only.

    Simple expressions are evaluated without Python scripts, so the rig works
    on a factory-settings Blender.
    """
    curve = armature.driver_add(path)
    driver = curve.driver
    variable = driver.variables.new()
    variable.name = "ik"
    variable.type = "SINGLE_PROP"
    variable.targets[0].id = armature
    variable.targets[0].data_path = f'["{prop}"]'
    driver.type = "SCRIPTED"
    driver.expression = expression


def _switch_ui(armature, prop: str, description: str, default: float) -> None:
    armature[prop] = float(default)
    try:
        armature.id_properties_ui(prop).update(
            min=0.0,
            max=1.0,
            soft_min=0.0,
            soft_max=1.0,
            default=float(default),
            subtype="FACTOR",
            description=description,
        )
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# removal
# --------------------------------------------------------------------------- #
def remove(ob, quiet=False) -> None:
    """Strip every trace of the control rig. The game skeleton is untouched."""
    if ob is None or ob.type != "ARMATURE":
        return
    _set_active(ob)

    for pose_bone in ob.pose.bones:
        for constraint in list(pose_bone.constraints):
            if constraint.name == TWIST_CONSTRAINT:
                continue
            if constraint.name.startswith((RIG_CON, CONSTRAINT_PREFIX)):
                pose_bone.constraints.remove(constraint)

    animation = ob.animation_data
    if animation is not None:
        for curve in list(animation.drivers):
            path = curve.data_path
            if (
                RIG_CON in path
                or PROP_IK in path
                or CONSTRAINT_PREFIX in path
                or '["ik_' in path
            ):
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

    set_eye_look_keys(ob, False)
    _clear_look_drivers(ob)
    _reset_face_keys(ob)
    restored = restore_eyes(ob)
    if restored and not quiet:
        print("[cs2rig] eye weights restored:", restored)

    doomed_keys = [
        key
        for key in ob.keys()
        if key in FOLLOWS
        or key.startswith("ik_")
        or key in (RIG_VERSION_PROP, PROP_CLIP, EYE_OVERRIDE_PROP, "cs2rig_version", "cs2rig_originals")
    ]
    for key in doomed_keys:
        del ob[key]

    rig_layout.remove_shapes(ob)
    eye_coll = ob.data.collections.get(COLL_EYE)
    if eye_coll is not None:
        ob.data.collections.remove(eye_coll)
    rig_layout.cleanup(ob)
    try:
        ob.data.display_type = "OCTAHEDRAL"
    except Exception:
        pass
    try:
        ob.show_in_front = False
    except Exception:
        pass

    if not quiet:
        print(f"[cs2rig] removed {len(doomed)} rig bones")


# --------------------------------------------------------------------------- #
# build
# --------------------------------------------------------------------------- #
def build(ob, ik_default=True, make_widgets=True):
    """Build the full-body control rig on an agent armature. Idempotent."""
    if ob is None or ob.type != "ARMATURE":
        raise ValueError("Select the agent armature first")

    remove(ob, quiet=True)

    arm = ob.data
    heads, tails, mats, parents = _points(arm)
    for needed in ("root_motion", "pelvis", "spine_0", "head_0"):
        if needed not in heads:
            raise ValueError(f"Not a CS2 agent skeleton - '{needed}' is missing")

    _store_originals(ob, heads, tails, mats, parents)
    _set_active(ob)

    ik_chain = []  # (chain end bone, rest elbow, rest tip, pole control, target control)
    switches = []  # (IK control, [(game bone, constraint), ...])

    def direction(game):
        next_name = IK_CHAIN_NEXT.get(game)
        if next_name and next_name in heads and (heads[next_name] - heads[game]).length > 1e-4:
            return (heads[next_name] - heads[game]).normalized(), (heads[next_name] - heads[game]).length
        if game == "head_0":
            return UP, 0.12
        if game.startswith("ball_"):
            return FORWARD, 0.08
        if game == "root_motion":
            return UP, 0.25
        return (mats[game].to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized(), 0.08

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
        delta, length = direction(game)
        if tail is None:
            tail = heads[game] + delta * max(min(length * scale, 0.15), 0.03)
        ref = Vector(ref)
        if game.startswith("finger_"):
            # local X = curl axis, so +X rotation always bends toward the palm
            side = game[-1]
            wrist = heads.get("hand_" + side)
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

    # --- root / pelvis / spine -------------------------------------------- #
    control("root_motion", None, tail=heads["root_motion"] + UP * 0.25, ref=FORWARD)
    control("pelvis", CTL + "root_motion", tail=heads["pelvis"] + direction("pelvis")[0] * 0.12)

    spine_parent = CTL + "pelvis"
    for name in SPINE:
        if name not in heads:
            continue
        control(name, spine_parent)
        spine_parent = CTL + name

    # --- arms -------------------------------------------------------------- #
    palm_normal = {}
    for side in SIDES:
        clavicle, upper = f"clavicle_{side}", f"arm_upper_{side}"
        lower, hand = f"arm_lower_{side}", f"hand_{side}"
        if upper not in heads:
            continue

        if clavicle in heads:
            control(clavicle, CTL + "spine_3")
            control(upper, CTL + clavicle)
        else:
            control(upper, CTL + "spine_3")
        control(lower, CTL + upper)
        control(hand, CTL + lower, tail=heads[f"finger_middle_meta_{side}"])

        across = heads[f"finger_index_meta_{side}"] - heads[f"finger_pinky_meta_{side}"]
        hand_dir = heads[f"finger_middle_meta_{side}"] - heads[hand]
        if across.length > 1e-5 and hand_dir.length > 1e-5:
            palm_normal[side] = across.cross(hand_dir).normalized()

        shoulder, elbow, tip = heads[upper], heads[lower], heads[hand]
        pole = pole_point(shoulder, elbow, tip, 0.30)
        ctl(
            f"CTL_elbow_pole_{side}",
            pole,
            pole + (pole - elbow).normalized() * 0.12,
            CTL + "spine_3",
        )

        ik_bone(IKB + upper, shoulder, elbow, CTL + (clavicle if clavicle in heads else "spine_3"))
        ik_bone(IKB + lower, elbow, tip, IKB + upper)
        xform(MCH + upper + "_IK", upper, IKB + upper)
        xform(MCH + lower + "_IK", lower, IKB + lower)

        ctl(f"CTL_hand_ik_{side}", tip, tip + (tip - elbow).normalized() * 0.09, CTL + "root_motion")
        xform(f"MCH_hand_{side}_IK", hand, f"CTL_hand_ik_{side}")

        ik_chain.append((IKB + lower, elbow, tip, f"CTL_elbow_pole_{side}", f"CTL_hand_ik_{side}"))

        # fingers hang off the *game* hand so they follow IK and FK alike
        for finger, count in FINGERS:
            if count == 4:
                sequence = [
                    f"finger_{finger}_meta_{side}",
                    f"finger_{finger}_0_{side}",
                    f"finger_{finger}_1_{side}",
                    f"finger_{finger}_2_{side}",
                ]
            else:
                sequence = [
                    f"finger_{finger}_0_{side}",
                    f"finger_{finger}_1_{side}",
                    f"finger_{finger}_2_{side}",
                ]
            parent = hand
            for bone in sequence:
                if bone not in heads:
                    continue
                control(bone, parent, ref=palm_normal.get(side, FORWARD), scale=0.7)
                parent = CTL + bone

    # --- legs -------------------------------------------------------------- #
    for side in SIDES:
        upper, lower = f"leg_upper_{side}", f"leg_lower_{side}"
        ankle, ball = f"ankle_{side}", f"ball_{side}"
        if upper not in heads:
            continue

        control(upper, CTL + "pelvis")
        control(lower, CTL + upper)
        control(ankle, CTL + lower)

        ik_bone(IKB + upper, heads[upper], heads[lower], CTL + "pelvis")
        ik_bone(IKB + lower, heads[lower], heads[ankle], IKB + upper)
        xform(MCH + upper + "_IK", upper, IKB + upper)
        xform(MCH + lower + "_IK", lower, IKB + lower)

        ctl(f"CTL_foot_ik_{side}", heads[ankle], heads[ankle] + FORWARD * 0.12, CTL + "root_motion")
        xform(f"MCH_ankle_{side}_IK", ankle, f"CTL_foot_ik_{side}")

        knee_pole = pole_point(heads[upper], heads[lower], heads[ankle], 0.45)
        ctl(
            f"CTL_knee_pole_{side}",
            knee_pole,
            knee_pole + (knee_pole - heads[lower]).normalized() * 0.12,
            CTL + "pelvis",
        )

        # the toe follows the resolved ankle in both modes
        control(ball, ankle, ref=UP, scale=0.8)

        ik_chain.append(
            (IKB + lower, heads[lower], heads[ankle], f"CTL_knee_pole_{side}", f"CTL_foot_ik_{side}")
        )

    # --- eyes -------------------------------------------------------------- #
    eye_target_head = None
    if EYE_TARGET in heads:
        if "eyeball_l" in heads and "eyeball_r" in heads:
            eyes_mid = (heads["eyeball_l"] + heads["eyeball_r"]) * 0.5
            eye_target_head = eyes_mid + FORWARD * EYE_TARGET_DISTANCE
        else:
            eye_target_head = heads[EYE_TARGET]
        # Unparented at rest; a CHILD_OF(head_0) constraint driven by
        # (1 - eye_world_lock) makes it follow the real head bone identically in
        # both Rig Mode and Clip Mode, and stay locked with zero drift when
        # eye_world_lock is switched on.
        ctl(f"CTL_{EYE_TARGET}", eye_target_head, eye_target_head + FORWARD * 0.10, None)

    for eye_side in rigdata.EYES:
        eye = f"eyeball_{eye_side}"
        if eye not in heads or EYE_TARGET not in heads:
            continue
        aim = f"MCH_eye_aim_{eye_side}"
        # Parent to the real game bone `head_0` so eye tracking rides `head_0`
        # identically in both Rig Mode and Clip Mode with zero drift.
        ctl(aim, heads[eye], heads[eye] + FORWARD * 0.07, "head_0", ref=UP)
        xform(MCH + eye, eye, aim)

    bpy.ops.object.mode_set(mode="OBJECT")

    # --- constraints ------------------------------------------------------- #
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

    if EYE_TARGET in pose_bones:
        for constraint in list(pose_bones[EYE_TARGET].constraints):
            if constraint.name.startswith(RIG_CON):
                pose_bones[EYE_TARGET].constraints.remove(constraint)
        constraint = pose_bones[EYE_TARGET].constraints.new("COPY_LOCATION")
        constraint.name = RIG_CON + "EYE"
        constraint.target = ob
        constraint.subtarget = f"CTL_{EYE_TARGET}"
        constraint.target_space = "WORLD"
        constraint.owner_space = "WORLD"

    for side in SIDES:
        upper, lower, hand = f"arm_upper_{side}", f"arm_lower_{side}", f"hand_{side}"
        if upper not in pose_bones:
            continue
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

        leg_upper, leg_lower, ankle = f"leg_upper_{side}", f"leg_lower_{side}", f"ankle_{side}"
        if leg_upper not in pose_bones:
            continue
        ik_leg_upper = copy_tr(leg_upper, MCH + leg_upper + "_IK", RIG_CON + "IK")
        ik_leg_lower = copy_tr(leg_lower, MCH + leg_lower + "_IK", RIG_CON + "IK")
        ik_ankle = copy_tr(ankle, f"MCH_ankle_{side}_IK", RIG_CON + "IK")
        solver = pose_bones[IKB + leg_lower].constraints.new("IK")
        solver.name = RIG_CON + "IK"
        solver.target, solver.subtarget = ob, f"CTL_foot_ik_{side}"
        solver.pole_target, solver.pole_subtarget = ob, f"CTL_knee_pole_{side}"
        solver.chain_count = 2
        solver.use_stretch = False
        switches.append(
            (
                f"CTL_foot_ik_{side}",
                [(leg_upper, ik_leg_upper), (leg_lower, ik_leg_lower), (ankle, ik_ankle)],
            )
        )

    # eyes: an anatomical aim bone tracks the target, and the eyeball follows
    # it through its rest-preserving child, so the Source eye roll never
    # matters and the gaze is exact
    for eye_side in rigdata.EYES:
        eye = f"eyeball_{eye_side}"
        aim = f"MCH_eye_aim_{eye_side}"
        if aim in pose_bones and EYE_TARGET in pose_bones:
            constraint = pose_bones[aim].constraints.new("DAMPED_TRACK")
            constraint.name = RIG_CON + "EYE"
            constraint.target = ob
            constraint.subtarget = EYE_TARGET
            constraint.track_axis = "TRACK_Y"
            limit = pose_bones[aim].constraints.new("LIMIT_ROTATION")
            limit.name = RIG_CON + "EYE_LIMIT"
            limit.owner_space = "LOCAL"
            limit.use_limit_x = True
            limit.min_x = math.radians(-25.0)
            limit.max_x = math.radians(25.0)
            limit.use_limit_z = True
            limit.min_z = math.radians(-35.0)
            limit.max_z = math.radians(35.0)
            limit.use_transform_limit = False
        if MCH + eye in pose_bones:
            copy_tr(eye, MCH + eye, RIG_CON + "EYE")

    # --- switch properties + drivers --------------------------------------- #
    for control_name, constraints in switches:
        limb, side = ("arm" if "hand" in control_name else "leg"), control_name[-1]
        prop = switch_prop(limb, side)
        _switch_ui(
            ob,
            prop,
            f"{'Arm' if limb == 'arm' else 'Leg'} {side}: 0 = FK, 1 = IK",
            1.0 if ik_default else 0.0,
        )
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
                _drive(ob, path, prop)
            except Exception as exc:  # pragma: no cover
                print(f"[cs2rig] driver failed on {path}: {exc}")
        try:
            # mirror the switch on the control, where animators look for it
            _drive(ob, f'pose.bones["{control_name}"]["{PROP_IK}"]', prop)
        except Exception as exc:  # pragma: no cover
            print(f"[cs2rig] mirror driver failed on {control_name}: {exc}")

    eye_follow_constraint = None
    for prop, (owner_name, target_name, label) in FOLLOWS.items():
        if owner_name not in pose_bones:
            continue
        if prop == EYE_LOCK_PROP:
            head_bone = "head_0"
            if head_bone not in pose_bones:
                continue
            _switch_ui(ob, prop, label, 0.0)
            constraint = pose_bones[owner_name].constraints.new("CHILD_OF")
            constraint.name = PARENT_CONSTRAINT
            constraint.target = ob
            constraint.subtarget = head_bone
            path = f'pose.bones["{owner_name}"].constraints["{PARENT_CONSTRAINT}"].influence'
            _drive(ob, path, prop, "1.0 - ik")
            eye_follow_constraint = (constraint, head_bone)
            continue
        if target_name not in pose_bones:
            continue
        _switch_ui(ob, prop, label, 0.0)
        constraint = pose_bones[owner_name].constraints.new("CHILD_OF")
        constraint.name = PARENT_CONSTRAINT
        constraint.target = ob
        constraint.subtarget = target_name
        path = f'pose.bones["{owner_name}"].constraints["{PARENT_CONSTRAINT}"].influence'
        _drive(ob, path, prop, "ik")

    ob.update_tag()
    bpy.context.view_layer.update()
    if eye_follow_constraint is not None:
        constraint, head_ctl = eye_follow_constraint
        constraint.inverse_matrix = pose_bones[head_ctl].matrix.inverted()
        ob.update_tag()
        bpy.context.view_layer.update()

    # --- twist distribution ------------------------------------------------- #
    _add_twists(ob)

    # --- pole angles -------------------------------------------------------- #
    _solve_poles(ob, ik_chain)

    # --- display ------------------------------------------------------------ #
    rig_layout.organise(ob)
    if f"{CTL}{EYE_TARGET}" in arm.bones:
        eye_coll = arm.collections.get(COLL_EYE) or arm.collections.new(COLL_EYE)
        eye_coll.is_visible = True
        eye_coll.assign(arm.bones[f"{CTL}{EYE_TARGET}"])
    if make_widgets:
        try:
            rig_layout.add_shapes(ob)
        except Exception as exc:
            print(f"[cs2rig] widget setup skipped: {exc}")

    has_shader_eye_frames = (
        len(
            {
                child.get("cs2rig_eye_frame")
                for child in ob.children
                if child.type == "EMPTY" and child.get("cs2rig_eye_frame") in ("L", "R")
            }
        )
        == 2
    )
    if has_shader_eye_frames:
        # CS2 agents use csgo_eyeball.vfx with bone-parented shader projection
        # frames over shallow front-cap eyeball meshes. Rotating those caps off
        # head_0 opens dark/white socket voids on vertical pitch; keeping the
        # mesh seated on head_0 while driving the look_up/look_down eyelid
        # morphs from MCH_eye_aim_r matches the game's CBoneConstraintDotToMorph
        # seamlessly across every gaze angle.
        bound = {}
    else:
        bound = bind_eyes(ob)
        if bound:
            print("[cs2rig] eyeballs bound:", bound)
    if eyes_core.eyes_bound(bound):
        set_eye_look_keys(ob, True)
    else:
        set_eye_look_keys(ob, False)
        driven = drive_eye_look_keys(ob)
        if driven:
            print("[cs2rig] eye look morphs driven:", driven)

    ob[RIG_VERSION_PROP] = RIG_VERSION
    ob[PROP_CLIP] = False
    ob[EYE_OVERRIDE_PROP] = True
    ob.update_tag()
    bpy.context.view_layer.update()
    return ob


def _twist_about_axis(pose_bone, rest_matrix):
    """Signed rotation of a pose bone about its own rest length axis."""
    axis = (rest_matrix.to_3x3() @ Vector((0.0, 1.0, 0.0))).normalized()
    delta = pose_bone.matrix.to_3x3() @ rest_matrix.to_3x3().inverted()
    quaternion = delta.to_quaternion()
    return 2.0 * math.atan2(Vector((quaternion.x, quaternion.y, quaternion.z)).dot(axis), quaternion.w)


def _solve_poles(ob, ik_chain):
    """Find the pole angle that does not roll the limb.

    The chain rest pose is nearly straight, so calibrating there is useless:
    every pole angle gives the same positions and the roll is ambiguous. The
    chain is therefore bent into three test poses, and the angle that keeps the
    upper bone free of twist about its own axis is kept.
    """
    view_layer = bpy.context.view_layer
    bones = ob.data.bones
    for end_bone, _rest_elbow, _rest_tip, _pole, target_name in ik_chain:
        solver = next((c for c in ob.pose.bones[end_bone].constraints if c.type == "IK"), None)
        if solver is None:
            continue
        target = ob.pose.bones[target_name]
        start = ob.pose.bones[end_bone].parent
        if start is None:
            continue
        saved = target.matrix.copy()
        rest_head = target.head.copy()
        shoulder = start.head.copy()
        start_rest = bones[start.name].matrix_local
        poses = []
        for factor in (0.62, 0.44, 0.30):
            bend = saved.copy()
            bend.translation = shoulder + (rest_head - shoulder) * factor
            poses.append(bend)

        def error(degrees):
            solver.pole_angle = math.radians(degrees)
            total = 0.0
            for bend in poses:
                target.matrix = bend
                view_layer.update()
                evaluated = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
                total += abs(_twist_about_axis(evaluated.pose.bones[start.name], start_rest))
            return total

        coarse = min(range(-180, 180, 10), key=error)
        fine = min((coarse + i * 0.25 for i in range(-40, 41)), key=error)
        # A second, narrow pass takes the grid quantisation out of the rest pose.
        fine = min((fine + i * 0.03 for i in range(-7, 8)), key=error)
        solver.pole_angle = math.radians(fine)
        target.matrix = saved
        view_layer.update()
    view_layer.update()


# --------------------------------------------------------------------------- #
# twists (also used by the first-person arms)
# --------------------------------------------------------------------------- #
def _axis_along(bone, direction_vec):
    """The bone's local axis closest to a direction, and whether it points with or against it."""
    local = bone.matrix_local.to_3x3().inverted() @ direction_vec
    index = max(range(3), key=lambda i: abs(local[i]))
    return "xyz"[index], 1.0 if local[index] > 0 else -1.0


def _add_twists(armature) -> int:
    """Share wrist/forearm twist with the game's twist bones, always on.

    Idempotent: replaces any existing twist constraint on each twist bone so
    calling this on import and again during rig build never duplicates them.
    The game turns its twist bones itself and clips carry nothing for them, so
    these constraints are not part of the rig-mode only set: they work on a raw
    game clip too, which is what unrigged agents and first-person arms rely on.
    """
    bones, pose_bones = armature.data.bones, armature.pose.bones
    count = 0
    for side in SIDES:
        for twist_name, source_name, share in TWISTS:
            twist_name, source_name = twist_name.format(side=side), source_name.format(side=side)
            if twist_name not in bones or source_name not in bones or bones[twist_name].parent is None:
                continue
            twist, source = bones[twist_name], bones[source_name]
            along = twist.head_local - twist.parent.head_local  # twist bones sit part-way down the limb
            if along.length < 1e-5:
                continue
            pose_bone = pose_bones[twist_name]
            for existing in [c for c in pose_bone.constraints if c.name == TWIST_CONSTRAINT]:
                pose_bone.constraints.remove(existing)
            from_axis, from_sign = _axis_along(source, along)
            to_axis, to_sign = _axis_along(twist, along)
            turn = math.pi * share * from_sign * to_sign
            constraint = pose_bone.constraints.new("TRANSFORM")
            constraint.name = TWIST_CONSTRAINT
            constraint.target = armature
            constraint.subtarget = source_name
            constraint.target_space = constraint.owner_space = "LOCAL"
            constraint.map_from = constraint.map_to = "ROTATION"
            constraint.from_rotation_mode = f"SWING_TWIST_{from_axis.upper()}"
            constraint.use_motion_extrapolate = True
            setattr(constraint, f"from_min_{from_axis}_rot", -math.pi)
            setattr(constraint, f"from_max_{from_axis}_rot", math.pi)
            setattr(constraint, f"map_to_{to_axis}_from", from_axis.upper())
            setattr(constraint, f"to_min_{to_axis}_rot", -turn)
            setattr(constraint, f"to_max_{to_axis}_rot", turn)
            count += 1
    return count


def ensure_twists(armature) -> int:
    """Install (or refresh) the game's always-on forearm/upper-limb twist constraints."""
    return _add_twists(armature)


# --------------------------------------------------------------------------- #
# eyes
# --------------------------------------------------------------------------- #
def _mesh_components(mesh):
    """Vertex islands, as lists of vertex indices."""
    neighbours = [[] for _ in range(len(mesh.vertices))]
    for edge in mesh.edges:
        a, b = edge.vertices
        neighbours[a].append(b)
        neighbours[b].append(a)
    seen = [False] * len(mesh.vertices)
    islands = []
    for start in range(len(mesh.vertices)):
        if seen[start]:
            continue
        stack = [start]
        seen[start] = True
        island = []
        while stack:
            vertex = stack.pop()
            island.append(vertex)
            for neighbour in neighbours[vertex]:
                if not seen[neighbour]:
                    seen[neighbour] = True
                    stack.append(neighbour)
        islands.append(island)
    return islands


def _agent_meshes(ob):
    return [
        obj
        for obj in bpy.data.objects
        if obj.type == "MESH"
        and (obj.parent is ob or any(m.type == "ARMATURE" and m.object is ob for m in obj.modifiers))
    ]


def _look_keys(ob):
    """Every look-up/down morph on the agent: (mesh, shape key, 'up' or 'down')."""
    found = []
    for mesh in _agent_meshes(ob):
        shape = mesh.data.shape_keys
        if shape is None:
            continue
        for key in shape.key_blocks:
            direction = eyes_core.look_morph_direction(key.name)
            if direction is not None:
                found.append((mesh, key, direction))
    return found


def _is_look_driver(fcurve) -> bool:
    """True for a shape-key driver this rig added for the eye-aim bone."""
    driver = getattr(fcurve, "driver", None)
    if driver is None:
        return False
    return any(
        variable.type == "TRANSFORMS"
        and variable.targets
        and (variable.targets[0].bone_target or "").startswith("MCH_eye_aim")
        for variable in driver.variables
    )


def _clear_look_drivers(ob) -> int:
    """Remove the eye-look drivers this rig added and drop empty shape-key animation data."""
    removed = 0
    for mesh in _agent_meshes(ob):
        shape = mesh.data.shape_keys
        animation = shape.animation_data if shape is not None else None
        if animation is None:
            continue
        for fcurve in list(animation.drivers):
            if _is_look_driver(fcurve):
                animation.drivers.remove(fcurve)
                removed += 1
        if animation.action is None and not animation.drivers:
            shape.animation_data_clear()
    return removed


def _mute_look_drivers(ob, muted: bool) -> int:
    """Mute or unmute the eye-look drivers in Clip Mode / Rig Mode."""
    count = 0
    for mesh in _agent_meshes(ob):
        shape = mesh.data.shape_keys
        animation = shape.animation_data if shape is not None else None
        if animation is None:
            continue
        for fcurve in animation.drivers:
            if _is_look_driver(fcurve):
                fcurve.mute = bool(muted)
                count += 1
    return count


def _reset_face_keys(ob) -> None:
    """Put the game's eye morphs back to rest when the controls are removed."""
    for mesh in _agent_meshes(ob):
        shape = mesh.data.shape_keys
        if shape is None:
            continue
        for key in shape.key_blocks:
            lowered = key.name.lower()
            if lowered == BLINK_KEY or lowered.startswith(EYE_LOOK_PREFIX):
                key.value = 0.0


def drive_eye_look_keys(ob, aim_bone: str = EYE_AIM_BONE) -> int:
    """Drive `look_up*`/`look_down*` morphs from the eye-aim bone's vertical pitch.

    Welded-eye agents have no separate eyeball islands for `bind_eyes` to bind,
    so the game's look morphs are what move the eyes and lids. In Rig Mode the
    eye-aim bone turns toward `eye_target`; a simple-expression driver turns
    its local X rotation (positive = looking up) into the 0..1 morph weights
    the game's `CBoneConstraintDotToMorph` uses (20 degrees = full morph).
    Returns the number of morphs driven.
    """
    if ob is None or aim_bone not in ob.pose.bones:
        return 0
    _clear_look_drivers(ob)
    count = 0
    for mesh, key, direction in _look_keys(ob):
        shape = mesh.data.shape_keys
        key.mute = False
        fcurve = shape.driver_add(f'key_blocks["{key.name}"].value')
        driver = fcurve.driver
        driver.type = "SCRIPTED"
        variable = driver.variables.new()
        variable.name = "pitch"
        variable.type = "TRANSFORMS"
        target = variable.targets[0]
        target.id = ob
        target.bone_target = aim_bone
        target.transform_type = "ROT_X"
        target.transform_space = "LOCAL_SPACE"
        driver.expression = eyes_core.look_morph_expression(direction)
        count += 1
    if count:
        ob.update_tag()
    return count


def set_eye_look_keys(ob, muted) -> int:
    """Mute the game's eye-look morphs so they never stack on the rig.

    CS2 moves eyes with morphs; when the rig drives the eyeballs the morphs
    must be off, otherwise both apply and the eyes double up.
    """
    count = 0
    for mesh in _agent_meshes(ob):
        if not mesh.data.shape_keys:
            continue
        for key in mesh.data.shape_keys.key_blocks:
            if key.name.lower().startswith(EYE_LOOK_PREFIX):
                key.mute = bool(muted)
                count += 1
    return count


def restore_eyes(ob) -> dict:
    """Put the eyeball weights back exactly as they were before Bind Eyes."""
    restored = {}
    for mesh in _agent_meshes(ob):
        raw = mesh.get("cs2rig_eye_backup")
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            continue
        for index, weights in data.items():
            vertex = int(index)
            for group in mesh.vertex_groups:
                group.remove([vertex])
            for name, weight in weights:
                group = mesh.vertex_groups.get(name)
                if group is not None:
                    group.add([vertex], weight, "REPLACE")
        restored[mesh.name] = len(data)
        del mesh["cs2rig_eye_backup"]
    bpy.context.view_layer.update()
    return restored


def bind_eyes(ob, radius=0.03, max_faces=250, min_vertices=eyes_core.MIN_EYE_ISLAND_VERTICES) -> dict:
    """Weight the eyeball islands to eyeball_l/r.

    CS2 agents keep the eye geometry on head_0 and move it with morphs, so the
    eyeball bones in the skeleton do nothing. This finds the eyeball islands
    (small, centred on the bone) and binds them rigidly to the bones, which is
    what makes an eye-target rig work. A welded-eye agent with no separate eye
    geometry (or with only a few 3-vertex specks near the bone, which are not
    an eyeball) returns an empty dict.
    """
    arm = ob.data
    if "eyeball_l" not in arm.bones:
        return {}
    meshes = _agent_meshes(ob)
    result = {}
    for side in rigdata.EYES:
        bone = arm.bones[f"eyeball_{side}"]
        centre_target = bone.head_local
        best = None
        for mesh in meshes:
            group = mesh.vertex_groups.get(f"eyeball_{side}")
            if group is None:
                continue
            for island in _mesh_components(mesh.data):
                if len(island) > max_faces or len(island) < min_vertices:
                    continue
                centre = sum((mesh.data.vertices[i].co for i in island), Vector()) / len(island)
                distance = (centre - centre_target).length
                if distance > radius:
                    continue
                if best is None or distance < best[0]:
                    best = (distance, mesh, group, island)
        if best is None:
            continue
        _, mesh, group, island = best
        backup = {}
        if "cs2rig_eye_backup" in mesh:
            try:
                backup = json.loads(mesh["cs2rig_eye_backup"])
            except (TypeError, ValueError):
                backup = {}
        for index in island:
            if str(index) in backup:
                continue
            backup[str(index)] = [
                [mesh.vertex_groups[group.group].name, round(group.weight, 6)]
                for group in mesh.data.vertices[index].groups
            ]
        mesh["cs2rig_eye_backup"] = json.dumps(backup)
        for vertex_group in mesh.vertex_groups:
            vertex_group.remove(island)
        group.add(island, 1.0, "REPLACE")
        result[side] = (mesh.name, len(island))
    bpy.context.view_layer.update()
    return result


def blink_key(ob):
    """The body mesh's ``blink_eyes`` shape key, or None when the agent has no eyes."""
    for mesh in _agent_meshes(ob):
        keys = mesh.data.shape_keys
        if keys and BLINK_KEY in keys.key_blocks:
            return keys.key_blocks[BLINK_KEY]
    return None


# --------------------------------------------------------------------------- #
# clip mode / snapping
# --------------------------------------------------------------------------- #
def clip_mode(ob) -> bool:
    return bool(ob and ob.get(PROP_CLIP, False))


def _refresh_follows(ob) -> None:
    """Keep every switched-on follow where it is after the constraints come back."""
    pose_bones = ob.pose.bones
    for prop, (owner_name, target_name, _label) in FOLLOWS.items():
        if prop == EYE_LOCK_PROP:
            # CTL_eye_target's head-follow constraint already rides CTL_head_0
            # from its own offset; overwriting its inverse after capture_pose
            # would pull the rest gaze off-axis whenever the head is reset.
            continue
        if ob.get(prop, 0.0) < 0.5:
            continue
        if owner_name not in pose_bones or target_name not in pose_bones:
            continue
        constraint = pose_bones[owner_name].constraints.get(PARENT_CONSTRAINT)
        if constraint is not None:
            constraint.inverse_matrix = pose_bones[target_name].matrix.inverted()


def set_clip_mode(ob, clip) -> None:
    """Mute rig constraints so imported game clips play untouched, while optionally keeping eyes posable.

    When `clip=True` and `eye_override(ob)` is True, the eye tracking constraints
    (`RIG_EYE` / `RIG_EYE_LIMIT`), `CTL_eye_target`'s head follow constraint, look
    morph drivers, and `CTL_eye_target` visibility remain active so the animator
    can direct eye gaze on top of any CS2 clip. When `eye_override(ob)` is False,
    they are muted so raw clip eye motion plays untouched.
    """
    if ob is None or not has_rig(ob):
        return
    if not clip:
        _refresh_follows(ob)
    keep_eyes = bool(clip) and eye_override(ob)
    for pose_bone in ob.pose.bones:
        for constraint in pose_bone.constraints:
            if constraint.name.startswith(RIG_CON) or constraint.name == PARENT_CONSTRAINT:
                if keep_eyes and _is_eye_override_constraint(pose_bone.name, constraint.name):
                    constraint.mute = False
                else:
                    constraint.mute = bool(clip)
    driven = _mute_look_drivers(ob, bool(clip) and not keep_eyes)
    set_eye_look_keys(ob, (not clip or keep_eyes) and not driven)
    ctrl_coll = ob.data.collections.get(rig_layout.COLL_CTRL)
    if ctrl_coll is not None:
        ctrl_coll.is_visible = not bool(clip)
    eye_coll = ob.data.collections.get(COLL_EYE)
    if eye_coll is not None:
        eye_coll.is_visible = (not bool(clip)) or keep_eyes
    ob[PROP_CLIP] = bool(clip)
    ob.update_tag()
    bpy.context.view_layer.update()


def _world_delta(ob, bone_name):
    rest = ob.data.bones[bone_name].matrix_local
    return ob.pose.bones[bone_name].matrix @ rest.inverted()


def _depth(pose_bone) -> int:
    return len(pose_bone.parent_recursive)


def has_active_clip(ob) -> bool:
    """True when the armature has a live CS2 game clip on its action or NLA tracks."""
    animation = ob.animation_data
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


_has_active_clip = has_active_clip  # the 0.5.0 internal name


def capture_pose(ob) -> int:
    """Put the pose the clip is currently showing onto the controls.

    Called when leaving Clip Mode with a game clip or NLA chain loaded: the rig
    then holds the frame instead of snapping back to the bind pose. Without a
    clip there is nothing to capture and the controls are left alone.
    """
    if not _has_active_clip(ob):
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

    for limb, end, pole in (
        ("arm", "hand", "elbow_pole"),
        ("leg", "ankle", "knee_pole"),
    ):
        for side in SIDES:
            control_name = f"CTL_{'hand' if limb == 'arm' else 'foot'}_ik_{side}"
            if control_name not in pose_bones:
                continue
            if ob[switch_prop(limb, side)] < 0.5:
                continue
            if f"{end}_{side}" not in deltas:
                continue
            pose_bones[control_name].matrix = (
                deltas[f"{end}_{side}"] @ ob.data.bones[control_name].matrix_local
            )
            upper = pose_bones[f"{'arm' if limb == 'arm' else 'leg'}_upper_{side}"]
            lower = pose_bones[f"{'arm' if limb == 'arm' else 'leg'}_lower_{side}"]
            tip = pose_bones[f"{end}_{side}"]
            point = pole_point(upper.head, lower.head, tip.head, 0.30 if limb == "arm" else 0.45)
            pole_bone = pose_bones[f"CTL_{pole}_{side}"]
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
    """Switch FK <-> IK for one limb without moving the character."""
    if limb == "hand":
        game = [f"arm_upper_{side}", f"arm_lower_{side}", f"hand_{side}"]
        switch = switch_prop("arm", side)
        target = f"CTL_hand_ik_{side}"
        pole = f"CTL_elbow_pole_{side}"
    else:
        game = [f"leg_upper_{side}", f"leg_lower_{side}", f"ankle_{side}"]
        switch = switch_prop("leg", side)
        target = f"CTL_foot_ik_{side}"
        pole = f"CTL_knee_pole_{side}"

    pose_bones = ob.pose.bones
    if to_ik:
        shoulder = pose_bones[game[0]].head.copy()
        elbow = pose_bones[game[1]].head.copy()
        tip = pose_bones[game[2]].head.copy()
        point = pole_point(shoulder, elbow, tip, 0.30 if limb == "hand" else 0.45)
        matrix = pose_bones[pole].matrix.copy()
        matrix.translation = point
        pose_bones[pole].matrix = matrix
        bpy.context.view_layer.update()

        delta = _world_delta(ob, game[2])
        rest_target = ob.data.bones[target].matrix_local
        pose_bones[target].matrix = delta @ rest_target
        ob[switch] = 1.0
        ob.update_tag()
    else:
        # Read the pose the IK is showing before the drivers switch back: in
        # background mode a depsgraph update can lag the switch, so the deltas
        # must be taken while the IK result is still live.
        deltas = {name: _world_delta(ob, name) for name in game}
        ob[switch] = 0.0
        ob.update_tag()
        bpy.context.view_layer.update()
        for name in game:
            ctl_name = CTL + name
            pose_bones[ctl_name].matrix = deltas[name] @ ob.data.bones[ctl_name].matrix_local
            bpy.context.view_layer.update()
    bpy.context.view_layer.update()


def snap_ik_to_fk(context, armature, limb, side) -> None:
    """Move the IK control onto the current pose and switch the limb to IK."""
    snap(armature, "hand" if limb == "arm" else "foot", side, True)


def snap_fk_to_ik(context, armature, limb, side) -> None:
    """Copy the IK result onto the FK controls and switch the limb back to FK."""
    snap(armature, "hand" if limb == "arm" else "foot", side, False)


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
    if prop == EYE_LOCK_PROP:
        # CTL_eye_target is unparented and follows head_0 (or CTL_head_0 on v5
        # rigs) via CHILD_OF when eye_world_lock == 0.0 (influence = 1 - ik).
        # Turning lock ON sets influence = 0.0 so no head, spine, pelvis or root
        # bone motion moves it.
        owner = pose_bones[owner_name]
        kept = owner.matrix.copy()
        constraint = owner.constraints.get(PARENT_CONSTRAINT)
        if constraint is None:
            raise RuntimeError(f"{owner_name} has no world lock constraint")
        head_subtarget = constraint.subtarget or "head_0"
        target = pose_bones.get(head_subtarget) or pose_bones[CTL + "head_0"]
        if not on:
            constraint.inverse_matrix = target.matrix.inverted()
        armature[prop] = 1.0 if on else 0.0
        armature.update_tag()
        context.view_layer.update()
        owner.matrix = kept
        context.view_layer.update()
        return
    owner, target = pose_bones[owner_name], pose_bones[target_name]
    if on and owner_name == f"{CTL}hand_ik_L":
        # The hand control only matters under IK; bring it onto the hand first.
        if armature[switch_prop("arm", "L")] < 0.5:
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


def eye_world_lock(armature) -> bool:
    """True when the eye target is pinned in place instead of riding the head."""
    return bool(armature.get(EYE_LOCK_PROP, 0.0) >= 0.5)


def set_eye_world_lock(context, armature, on) -> None:
    """Pin the eye target where it is while the head turns, or hand it back to the head.

    Turning it on releases the head constraint while preserving the target's
    position, so nothing moves; turning it off re-attaches the target to the
    head from where both bones are now, so nothing moves either.
    """
    if EYE_LOCK_PROP not in armature.keys():
        raise RuntimeError(f"{armature.name} has no eye target to lock.")
    set_follow(context, armature, EYE_LOCK_PROP, on)


# --------------------------------------------------------------------------- #
# panel-facing wrappers (the 0.3.x names)
# --------------------------------------------------------------------------- #
def build_rig(context, armature) -> list[tuple[str, str]]:
    """Add the control rig to an imported agent. Returns the limbs that got IK."""
    if not has_rig(armature):
        build(armature)
    return rigged_limbs(armature)


def remove_rig(context, armature) -> None:
    """Take the controls off again, leaving the game skeleton and its animation as imported."""
    remove(armature)
