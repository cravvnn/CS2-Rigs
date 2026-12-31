"""Names and constants shared by the control rig, the panel and the tests.

No Blender imports here, so the naming rules can be unit tested outside Blender.
The rig itself (``cs2_rigs/rig.py``) builds these names onto a real skeleton.
"""

from __future__ import annotations

RIG_VERSION = 6
RIG_VERSION_PROP = "cs2rig_rig_version"
CLIP_PROP = "cs2rig_clip"  # must match core.targets.CLIP_KEY_PROP
PROP_IK = "ik_fk"
PROP_CLIP = "cs2rig_clip_mode"
EYE_OVERRIDE_PROP = "cs2rig_eye_override"
EYE_TARGET_DISTANCE = 0.50  # metres in front of eyeball midpoint for CTL_eye_target
BLINK_KEY = "blink_eyes"

CTL = "CTL_"
MCH = "MCH_"
IKB = "IK_"
HELPER = "T_"
RIG_CON = "RIG_"

# Constraints from 0.3.x and earlier were named with spaces; they are still
# cleaned up when an old file is upgraded.
CONSTRAINT_PREFIX = "CS2 Rigs"
PARENT_CONSTRAINT = f"{CONSTRAINT_PREFIX} Follow"
TWIST_CONSTRAINT = f"{CONSTRAINT_PREFIX} Twist"
OLD_BONE_PREFIXES = ("MCH-", "TGT-", "IK-")

SIDES = ("L", "R")
LIMBS = {
    "arm": ("arm_upper", "arm_lower", "hand", "hand", "elbow", "CTL_hand_ik", "CTL_elbow_pole"),
    "leg": ("leg_upper", "leg_lower", "ankle", "foot", "knee", "CTL_foot_ik", "CTL_knee_pole"),
}
SPINE = ("spine_0", "spine_1", "spine_2", "spine_3", "neck_0", "head_0")
FINGERS = (
    ("middle", 4),
    ("pinky", 4),
    ("index", 4),
    ("ring", 4),
    ("thumb", 3),
)
EYE_TARGET = "eye_target"
EYES = ("l", "r")

# direction taken from this child's head (the real joint), not from the fake tail
CHAIN_NEXT = {
    "root_motion": "pelvis",
    "pelvis": "spine_0",
    "spine_0": "spine_1",
    "spine_1": "spine_2",
    "spine_2": "spine_3",
    "spine_3": "neck_0",
    "neck_0": "head_0",
}
for _side in SIDES:
    CHAIN_NEXT.update(
        {
            f"clavicle_{_side}": f"arm_upper_{_side}",
            f"arm_upper_{_side}": f"arm_lower_{_side}",
            f"arm_lower_{_side}": f"hand_{_side}",
            f"hand_{_side}": f"finger_middle_meta_{_side}",
            f"leg_upper_{_side}": f"leg_lower_{_side}",
            f"leg_lower_{_side}": f"ankle_{_side}",
        }
    )
    for _finger, _count in FINGERS:
        if _count == 4:
            CHAIN_NEXT[f"finger_{_finger}_meta_{_side}"] = f"finger_{_finger}_0_{_side}"
        for _index in range(2):
            CHAIN_NEXT[f"finger_{_finger}_{_index}_{_side}"] = f"finger_{_finger}_{_index + 1}_{_side}"

# switch -> (bone that follows, bone it follows, label). The right hand carries
# the weapon, so only the left hand can be pinned to it; both ways round would
# be a loop. The left-hand owner is the IK control, which is what an animator
# grabs; set_follow() snaps the arm to IK first.
FOLLOWS = {
    "weapon_in_hand": ("wpn", "hand_R", "Weapon Follows Right Hand"),
    "hand_L_on_weapon": (f"{CTL}hand_ik_L", "wpn", "Left Hand Follows Weapon"),
    # The eye target's lock is to the armature object itself: an empty target bone,
    # so the lock holds however the head or root bone moves.
    "eye_world_lock": (f"{CTL}eye_target", "", "Eye Target Locked to World"),
}

EYE_LOCK_PROP = "eye_world_lock"

# (twist bone, bone whose twist it shares, share of that twist). A negative
# share undoes part of the parent's own twist. Matches CS2's exact compiled
# AnimConstraintTiltTwist weights in every third-person agent, first-person
# weapon_arms, and glove VMDL: arm_lower_*_TWIST1 = 1.0 locks glove cuffs 1:1
# to wrist roll with zero twist shear against hand_*.
TWISTS = (
    ("arm_lower_{side}_TWIST", "hand_{side}", 0.5),
    ("arm_lower_{side}_TWIST1", "hand_{side}", 1.0),
    ("arm_upper_{side}_TWIST", "arm_upper_{side}", -1.0),
    ("arm_upper_{side}_TWIST1", "arm_upper_{side}", -0.5),
    ("leg_upper_{side}_TWIST", "leg_upper_{side}", -1.0),
    ("leg_upper_{side}_TWIST1", "leg_upper_{side}", -0.5),
)

# Limb switches kept on the armature object, where they are easy to find and
# key, instead of on the control bones.
SWITCHES = tuple(f"ik_{limb}_{side}" for limb in LIMBS for side in SIDES)


def switch_prop(limb: str, side: str) -> str:
    return f"ik_{limb}_{side}"


def is_rig_bone(name: str) -> bool:
    return name.startswith((CTL, MCH, IKB, HELPER))


def is_old_rig_bone(name: str) -> bool:
    return name.startswith(OLD_BONE_PREFIXES)


def limb_bones(limb: str, side: str) -> dict[str, str]:
    """Names the rig gives one limb, in the 0.3.x shape plus the new controls."""
    upper, lower, end, end_ctl, joint, ik, pole = LIMBS[limb]
    names = {
        "upper": f"{upper}_{side}",
        "lower": f"{lower}_{side}",
        "end": f"{end}_{side}",
        "mch_upper": f"{MCH}{upper}_{side}",
        "mch_lower": f"{MCH}{lower}_{side}",
        "ctl_upper": f"{CTL}{upper}_{side}",
        "ctl_lower": f"{CTL}{lower}_{side}",
        "ctl_end": f"{CTL}{end}_{side}",
        "ik": f"{ik}_{side}",
        "pole": f"{pole}_{side}",
        "target": f"{ik}_{side}",
    }
    names["switch"] = switch_prop(limb, side)
    if limb == "leg":
        names.update(
            toe=f"ball_{side}",
            ctl_toe=f"{CTL}ball_{side}",
            ctl=f"{CTL}foot_ik_{side}",
        )
    else:
        names["ctl"] = f"{CTL}hand_ik_{side}"
    return names


def control_names() -> list[str]:
    """Every ``CTL_`` bone a full 94-bone CS2 skeleton gets, in creation order."""
    names = [CTL + name for name in ("root_motion", "pelvis", *SPINE)]
    for side in SIDES:
        names += [
            f"{CTL}clavicle_{side}",
            f"{CTL}arm_upper_{side}",
            f"{CTL}arm_lower_{side}",
            f"{CTL}hand_{side}",
        ]
        for finger, count in FINGERS:
            last = count - 2 if count == 4 else count - 1
            parts = [f"finger_{finger}_{index}_{side}" for index in range(last + 1)]
            if count == 4:
                parts.insert(0, f"finger_{finger}_meta_{side}")
            names += [CTL + part for part in parts]
        names += [
            f"{CTL}leg_upper_{side}",
            f"{CTL}leg_lower_{side}",
            f"{CTL}ankle_{side}",
            f"{CTL}ball_{side}",
            f"{CTL}hand_ik_{side}",
            f"{CTL}elbow_pole_{side}",
            f"{CTL}foot_ik_{side}",
            f"{CTL}knee_pole_{side}",
        ]
    names.append(CTL + EYE_TARGET)
    return names


CONTROLS = tuple(control_names())
