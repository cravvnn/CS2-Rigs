"""Bone names and rules for the first-person arms control rig.

The viewmodel arms skeleton is not the agent skeleton with a different skin, so
the rig cannot reuse the agent names: the upper arm is ``armUpperShoulder_*``
and it parents straight to ``root_motion`` with no clavicle in between, the
forearm is ``arm_lower_*``, and the visible sleeve is skinned to ``arm_upper_*``,
which the game parents *under the forearm* as a straighten helper. The weapon
hangs off ``wpn``, whose ``wpnHand_L`` / ``wpnHand_R`` children sit where the
hands hold it.

The two clavicle bones exist on the skeleton but hang off the spine, so they do
not move the arms and get no controls.

No Blender imports here, so the naming rules can be unit tested outside Blender.
``cs2_rigs/fp_rig.py`` builds them onto a real skeleton.
"""

from __future__ import annotations

from . import rigdata

FP_RIG_VERSION = 1
FP_RIG_VERSION_PROP = "cs2rig_fp_rig_version"

CTL = rigdata.CTL
MCH = rigdata.MCH
IKB = rigdata.IKB
RIG_CON = rigdata.RIG_CON
PARENT_CONSTRAINT = rigdata.PARENT_CONSTRAINT
TWIST_CONSTRAINT = rigdata.TWIST_CONSTRAINT
PROP_IK = rigdata.PROP_IK
PROP_CLIP = rigdata.PROP_CLIP
SIDES = rigdata.SIDES
FINGERS = rigdata.FINGERS

ROOT = "root_motion"
WEAPON = "wpn"

UPPER = {"L": "armUpperShoulder_L", "R": "armUpperShoulder_R"}
FOREARM = {"L": "arm_lower_L", "R": "arm_lower_R"}
HAND = {"L": "hand_L", "R": "hand_R"}
SLEEVE = {"L": "arm_upper_L", "R": "arm_upper_R"}
STRAIGHTEN = {"L": "armUpperStraighten_0_L", "R": "armUpperStraighten_0_R"}
WEAPON_HAND = {"L": "wpnHand_L", "R": "wpnHand_R"}
CLAVICLE = {"L": "clavicle_L", "R": "clavicle_R"}
MCH_SLEEVE = {side: MCH + SLEEVE[side] for side in SIDES}
MCH_STRAIGHTEN = {side: MCH + STRAIGHTEN[side] for side in SIDES}

# The elbow pole sits about two-thirds of an arm length out from the elbow.
POLE_DISTANCE = 0.20

# The right hand carries the weapon, so only the left hand can be pinned to it.
# The [CTL_hand_ik_L] control follows the weapon's own left mount point instead
# of the weapon root, so it stays on the foregrip when the weapon turns.
FOLLOWS = {
    "weapon_in_hand": (WEAPON, HAND["R"], "Weapon Follows Right Hand"),
    "hand_L_on_weapon": (f"{CTL}hand_ik_L", WEAPON_HAND["L"], "Left Hand Follows Weapon"),
}

SWITCHES = tuple(rigdata.switch_prop("arm", side) for side in SIDES)


def _checked(side: str) -> str:
    if side not in SIDES:
        raise ValueError(f"Unknown side {side!r}")
    return side


def switch_prop(side: str) -> str:
    return rigdata.switch_prop("arm", _checked(side))


def upper_bone(side: str) -> str:
    return UPPER[_checked(side)]


def forearm_bone(side: str) -> str:
    return FOREARM[_checked(side)]


def hand_bone(side: str) -> str:
    return HAND[_checked(side)]


def sleeve_bone(side: str) -> str:
    return SLEEVE[_checked(side)]


def weapon_hand_bone(side: str) -> str:
    return WEAPON_HAND[_checked(side)]


def arm_chain(side: str) -> list[str]:
    """The three game bones the IK arm solves on: shoulder, elbow, wrist."""
    return [upper_bone(side), forearm_bone(side), hand_bone(side)]


def finger_of(name: str) -> tuple[str, str]:
    """``'finger_middle_1_L'`` -> ``('middle', 'L')``; ``('', '')`` for anything else."""
    parts = name.split("_")
    if len(parts) < 4 or parts[0] != "finger" or parts[-1] not in SIDES:
        return "", ""
    finger = parts[1]
    if finger not in {item for item, _count in FINGERS}:
        return "", ""
    return finger, parts[-1]


def finger_chains(side: str) -> list[list[str]]:
    """Each finger's game bones from knuckle to tip, in the order controls nest."""
    _checked(side)
    chains = []
    for finger, count in FINGERS:
        names = []
        if count == 4:
            names.append(f"finger_{finger}_meta_{side}")
        # a four-bone finger holds meta + 3 phalanges, the thumb 3 phalanges
        names += [f"finger_{finger}_{index}_{side}" for index in range(count - 1 if count == 4 else count)]
        chains.append(names)
    return chains


def finger_bones(side: str) -> list[str]:
    return [bone for chain in finger_chains(side) for bone in chain]


def is_finger_bone(name: str) -> bool:
    return bool(finger_of(name)[0])


def is_arm_bone(name: str) -> bool:
    return any(name in (UPPER[side], FOREARM[side], HAND[side]) for side in SIDES)


def is_sleeve_bone(name: str) -> bool:
    return any(name == SLEEVE[side] for side in SIDES)


def classify(name: str) -> str:
    """What a game bone on the viewmodel arms skeleton is, from its name alone."""
    if name == ROOT:
        return "root"
    if name == WEAPON or name in WEAPON_HAND.values():
        return "weapon"
    if is_arm_bone(name):
        return "arm"
    if is_finger_bone(name):
        return "finger"
    if is_sleeve_bone(name):
        return "sleeve"
    return ""


def hand_of(name: str) -> str:
    """The side whose hand a finger or arm bone hangs off, or ''."""
    if is_finger_bone(name):
        return finger_of(name)[1]
    for side in SIDES:
        if name in (UPPER[side], FOREARM[side], HAND[side], SLEEVE[side]):
            return side
    return ""


def driven_bones() -> list[str]:
    """Every game bone the rig drives from a control, in creation order."""
    names = [ROOT]
    for side in SIDES:
        names += arm_chain(side)
        names.append(SLEEVE[side])
        names += finger_bones(side)
    names.append(WEAPON)
    return names


def control_names() -> list[str]:
    """Every ``CTL_`` bone the first-person rig gets, in creation order."""
    names = [CTL + ROOT]
    for side in SIDES:
        names += [CTL + bone for bone in arm_chain(side)]
        names.append(CTL + SLEEVE[side])
        names += [CTL + bone for bone in finger_bones(side)]
        names += [f"{CTL}hand_ik_{side}", f"{CTL}elbow_pole_{side}"]
    names.append(CTL + WEAPON)
    return names


def mechanism_names() -> list[str]:
    """Every ``MCH_`` twin and ``IK_`` chain bone the first-person rig gets."""
    names = [MCH + ROOT]
    for side in SIDES:
        names += [IKB + UPPER[side], IKB + FOREARM[side]]
        names += [MCH + UPPER[side], MCH + FOREARM[side], MCH + HAND[side]]
        names += [MCH + bone for bone in finger_bones(side)]
        names += [MCH + SLEEVE[side]]
        names += [MCH + STRAIGHTEN[side]]
        names += [MCH + UPPER[side] + "_IK", MCH + FOREARM[side] + "_IK", MCH + HAND[side] + "_IK"]
    names += [MCH + WEAPON, MCH + WEAPON_HAND["L"], MCH + WEAPON_HAND["R"]]
    return names


CONTROLS = tuple(control_names())
MECHANISMS = tuple(mechanism_names())


def limb_bones(side: str) -> dict[str, str]:
    """Names the rig gives one first-person arm, keyed like ``rigdata.limb_bones``."""
    upper, lower, end = arm_chain(side)
    return {
        "upper": upper,
        "lower": lower,
        "end": end,
        "mch_upper": MCH + upper,
        "mch_lower": MCH + lower,
        "ctl_upper": CTL + upper,
        "ctl_lower": CTL + lower,
        "ctl_end": CTL + end,
        "ik": f"{CTL}hand_ik_{side}",
        "pole": f"{CTL}elbow_pole_{side}",
        "target": f"{CTL}hand_ik_{side}",
        "ctl": f"{CTL}hand_ik_{side}",
        "switch": switch_prop(side),
        "sleeve": SLEEVE[side],
        "mch_sleeve": MCH + SLEEVE[side],
    }


def rigged_limbs(names) -> list[tuple[str, str]]:
    """The limbs a built rig has, from the bone names it left in the armature."""
    return [("arm", side) for side in SIDES if f"{CTL}hand_ik_{side}" in names]
