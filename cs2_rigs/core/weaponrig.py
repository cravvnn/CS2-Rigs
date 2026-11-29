"""Which bones of a CS2 weapon move on their own, and what to call them. No Blender imports here.

Every weapon model carries a small skeleton: a ``weapon`` root, a
``weapon_offset`` the game animates, and one bone per part that can move -
magazines, bolts and slides, triggers, suppressors, knife blades, hammers,
revolvers' cylinders, and the handles and pins of grenades. The names are the
game's own and they are not spelled the same on every weapon (``clip`` on an
AK-47, ``magazine`` on a Galil, ``mag`` on an MP5-SD), so the part a bone is
comes from its name and a table of the names the game uses.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import rigdata

CTL = rigdata.CTL
MCH = rigdata.MCH

KIND_MAGAZINE = "magazine"
KIND_BOLT = "bolt"
KIND_BOLT_HANDLE = "bolt_handle"
KIND_TRIGGER = "trigger"
KIND_SILENCER = "silencer"
KIND_BLADE = "blade"
KIND_HANDLE = "handle"
KIND_HAMMER = "hammer"
KIND_DRUM = "drum"
KIND_CYLINDER = "cylinder"
KIND_OTHER = "other"

KIND_ORDER = (
    KIND_MAGAZINE,
    KIND_BOLT,
    KIND_BOLT_HANDLE,
    KIND_TRIGGER,
    KIND_SILENCER,
    KIND_BLADE,
    KIND_HANDLE,
    KIND_HAMMER,
    KIND_CYLINDER,
    KIND_DRUM,
    KIND_OTHER,
)

KIND_LABELS = {
    KIND_MAGAZINE: "Magazine",
    KIND_BOLT: "Bolt",
    KIND_BOLT_HANDLE: "Bolt Handle",
    KIND_TRIGGER: "Trigger",
    KIND_SILENCER: "Suppressor",
    KIND_BLADE: "Blade",
    KIND_HANDLE: "Handle",
    KIND_HAMMER: "Hammer",
    KIND_DRUM: "Drum",
    KIND_CYLINDER: "Cylinder",
    KIND_OTHER: "Part",
}

# Anchors and helpers that hold or place the weapon and never move with its mechanism.
STATIC_BONES = frozenset(
    {
        "weapon",
        "weapon_offset",
        "weapon_l",
        "weapon_r",
        "elite_holster",
        "root",
        "root_motion",
        "wpn",
    }
)

# Bones the rig itself adds, so building twice cannot mistake them for game bones.
RIG_PREFIXES = (CTL, MCH, rigdata.IKB, rigdata.HELPER)

# The game's name for each moving part, by the base name of its bone.
_BASE_KINDS = {
    "clip": KIND_MAGAZINE,
    "clip1": KIND_MAGAZINE,
    "clip2": KIND_MAGAZINE,
    "magazine": KIND_MAGAZINE,
    "magazine2": KIND_MAGAZINE,
    "mag": KIND_MAGAZINE,
    "bolt": KIND_BOLT,
    "slide": KIND_BOLT,
    "chamber": KIND_BOLT,
    "pump": KIND_BOLT,
    "loader": KIND_BOLT,
    "crane": KIND_BOLT,
    "release": KIND_BOLT,
    "shelleject": KIND_BOLT,
    "bolt_action": KIND_BOLT_HANDLE,
    "bolt_handle": KIND_BOLT_HANDLE,
    "charging_handle": KIND_BOLT_HANDLE,
    "chargehandle": KIND_BOLT_HANDLE,
    "trigger": KIND_TRIGGER,
    "silencer": KIND_SILENCER,
    "blade": KIND_BLADE,
    "front": KIND_BLADE,
    "rear": KIND_BLADE,
    "lock": KIND_BLADE,
    "handle": KIND_HANDLE,
    "pin": KIND_HANDLE,
    "ring": KIND_HANDLE,
    "hammer": KIND_HAMMER,
    "drum": KIND_DRUM,
    "ammobox": KIND_DRUM,
    "cylinder": KIND_CYLINDER,
}

_BASE_LABELS = {
    "clip": "Magazine",
    "clip1": "Magazine",
    "clip2": "Magazine 2",
    "magazine": "Magazine",
    "magazine2": "Magazine 2",
    "mag": "Magazine",
    "bolt": "Bolt",
    "slide": "Slide",
    "chamber": "Chamber",
    "pump": "Pump",
    "loader": "Loader",
    "crane": "Crane",
    "release": "Release",
    "shelleject": "Shell Ejector",
    "bolt_action": "Bolt Handle",
    "bolt_handle": "Bolt Handle",
    "charging_handle": "Charging Handle",
    "chargehandle": "Charging Handle",
    "trigger": "Trigger",
    "silencer": "Suppressor",
    "blade": "Blade",
    "front": "Front Handle",
    "rear": "Rear Handle",
    "lock": "Lock",
    "handle": "Handle",
    "pin": "Pin",
    "ring": "Ring",
    "hammer": "Hammer",
    "drum": "Drum",
    "ammobox": "Ammo Box",
    "cylinder": "Cylinder",
    "plate": "Plate",
    "sight": "Sight",
    "tophinge": "Top Hinge",
    "detonator_switch": "Detonator Switch",
    "switch_cover": "Switch Cover",
    "taser_meter": "Charge Meter",
    "liquid_surface": "Liquid Surface",
    "molotov_rag_jiggle": "Rag",
    "lighter": "Lighter",
    "lighter_flame": "Lighter Flame",
    "lighter_hinge": "Lighter Hinge",
    "lighter_lever": "Lighter Lever",
    "molotov": "Bottle",
    "needle_enclosure": "Needle Enclosure",
    "cap": "Cap",
    "button": "Button",
    "wing1": "Wing",
    "wing2": "Wing",
}

_SIDE_NAMES = frozenset({"slide", "hammer", "magazine", "trigger", "clip", "mag", "weapon"})


@dataclass(frozen=True)
class Part:
    """One bone of a weapon that can be posed, with the name people use for it."""

    bone: str  # the game's bone name, e.g. "clip"
    kind: str  # one of KIND_ORDER
    label: str  # e.g. "Magazine", "Slide L"

    @property
    def control(self) -> str:
        return CTL + self.bone

    @property
    def mechanism(self) -> str:
        return MCH + self.bone

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, KIND_LABELS[KIND_OTHER])


def is_static(name: str) -> bool:
    """True for a bone that holds, places or organises the weapon rather than moving with it."""
    lowered = name.casefold()
    if lowered in STATIC_BONES:
        return True
    # Hand grips, the game's attachment helpers, and the rig's own bones.
    if lowered.startswith(("weapon_hand", "ag1_", "weapon_holster")):
        return True
    return name.startswith(RIG_PREFIXES)


def split_side(name: str) -> tuple[str, str]:
    """'slide_l' -> ('slide', 'L'); a name that carries no side is returned unchanged."""
    lowered = name.casefold()
    if len(lowered) > 2 and lowered[-2] == "_" and lowered[-1] in ("l", "r"):
        base = name[:-2]
        if base.casefold() in _SIDE_NAMES:
            return base, lowered[-1].upper()
    return name, ""


def _number(name: str, prefix: str) -> str:
    """'bullet03' with prefix 'bullet' -> '03', or '' when the name is not numbered."""
    tail = name[len(prefix):]
    return tail if tail.isdigit() else ""


def part_kind(name: str) -> str:
    """Which kind of moving part a bone is."""
    base, _side = split_side(name)
    lowered = base.casefold()
    if lowered in _BASE_KINDS:
        return _BASE_KINDS[lowered]
    # Numbered families: revolver rounds, belt rounds and links, shotgun shells.
    if lowered.startswith("cylbullet"):
        return KIND_CYLINDER
    return KIND_OTHER


def part_label(name: str) -> str:
    """A short name an animator reads at a glance: 'Magazine', 'Slide L', 'Round 03'."""
    base, side = split_side(name)
    lowered = base.casefold()
    label = _BASE_LABELS.get(lowered)
    if label is None:
        label = _numbered_label(lowered)
    if label is None:
        label = lowered.replace("_", " ").title()
    return f"{label} {side}" if side else label


def _numbered_label(lowered: str) -> str | None:
    number = _number(lowered, "cylbullet")
    if number:
        return f"Cylinder Round {number}"
    number = _number(lowered, "bullet_scaffold")
    if number:
        return f"Belt Link {number}"
    number = _number(lowered, "bullet")
    if number:
        return f"Round {number}"
    number = _number(lowered, "shell")
    if number:
        return f"Shell {number}"
    number = _number(lowered, "strap")
    if number:
        return f"Strap {number}"
    if lowered.startswith("strap") and lowered.endswith("_hd"):
        digit = lowered[len("strap"):-len("_hd")]
        if digit.isdigit():
            return f"Strap {digit} (HD)"
    return None


def _depth(name: str, parents: dict[str, str], kept: set[str]) -> int:
    """How many moving parts are above this one, so a parent is posed before its children."""
    depth = 0
    seen = {name}
    parent = parents.get(name)
    while parent in kept and parent not in seen:
        seen.add(parent)
        depth += 1
        parent = parents.get(parent)
    return depth


def parts_from_bones(bones: list[str], parents: dict[str, str] | None = None) -> list[Part]:
    """Every moving part of a weapon, parents first, in the order the model lists its bones.

    ``parents`` maps a bone to its parent's name; with it, a part always comes after
    the part it hangs from, which is the order the controls are built and posed in.
    """
    kept = [name for name in bones if name and not is_static(name)]
    if parents:
        kept_set = set(kept)
        kept = sorted(kept, key=lambda name: _depth(name, parents, kept_set))
    return [Part(bone=name, kind=part_kind(name), label=part_label(name)) for name in kept]


def part_bones(parts: list[Part]) -> list[str]:
    return [part.bone for part in parts]


def summary(parts: list[Part]) -> str:
    """'1 magazine · 1 bolt · 1 trigger', for a dim line in the panel."""
    counts: dict[str, int] = {}
    for part in parts:
        counts[part.kind] = counts.get(part.kind, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: KIND_ORDER.index(item[0]) if item[0] in KIND_ORDER else len(KIND_ORDER))
    pieces = []
    for kind, count in ordered:
        label = KIND_LABELS.get(kind, KIND_LABELS[KIND_OTHER]).lower()
        pieces.append(f"{count} {label}" if count == 1 else f"{count} {label}s")
    return " · ".join(pieces)
