"""CS2 agent patches and the patch slots on an agent's outfit. No Blender imports here.

Agent patches are real CS2 items: ``sticker_kits`` entries that carry a
``patch_material``. An agent's body material draws them through its own patch
decal slots: the ``F_PATCHES`` shader flag, then for each slot a square in the
outfit texture's UV space with the game's offset, rotation, scale, squash and
backing scale, plus the patch's art, backing, normal and surface textures.

The slot values below are the game's own. Keeping the maths here means the
Blender layer only has to sample textures at the coordinates this module
works out, exactly as the outfit shader does.
"""

from __future__ import annotations

import json
import math
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from . import proc
from . import skins as skins_mod
from .catalog import package_entries
from .converter import Converter

CATALOGUE_VERSION = 1
MAX_SLOTS = 3  # the csgo_character shader has Patch0, Patch1 and Patch2
PATCH_FOLDER = "patches"
PATCH_PROP = "cs2rig_patches"

# The folders patches ship in, as the game's own item names call them.
_COLLECTION_NAMES = {
    "case01": "Patch Pack",
    "casehlalyx": "Half-Life: Alyx",
    "case_op11": "Operation 11",
    "case_skillgroups": "Skill Groups",
    "stockh2021": "Stockholm 2021",
}


@dataclass(frozen=True)
class PatchKit:
    id: int
    name: str
    label: str
    material: str  # "case01/patch_banana"
    rarity: str
    collection: str
    tournament_id: int = 0
    icon: str = ""  # panorama/images/econ/patches/<material>_png.vtex_c

    @property
    def vmat_path(self) -> str:
        return f"{PATCH_FOLDER}/{self.material}.vmat"


@dataclass(frozen=True)
class PatchSlot:
    """One patch decal square on an outfit material, in the outfit texture's UV space."""

    index: int
    offset: tuple[float, float] = (0.0, 0.0)
    rotation: float = 0.0  # radians
    scale: float = 1.0
    squash: float = 1.0
    backing_scale: float = 0.0
    color: str = ""  # the art the outfit shows until a patch is applied
    backing: str = ""

    @property
    def usable(self) -> bool:
        return self.scale > 0.0


@dataclass(frozen=True)
class PatchSlots:
    slots: dict[int, PatchSlot]

    def get(self, index: int) -> PatchSlot | None:
        return self.slots.get(int(index))

    def indices(self) -> list[int]:
        return sorted(self.slots)


@dataclass(frozen=True)
class PatchTextures:
    """The textures a patch material draws with."""

    color: str = ""  # g_tPatch0
    backing: str = ""  # g_tPatch0Backing
    normal: str = ""  # g_tNormal
    ambient_occlusion: str = ""  # g_tAmbientOcclusion
    metalness: str = ""  # g_tMetalness


@dataclass(frozen=True)
class PatchSlotRef:
    """One patch slot on one outfit material, as the panel and presets name it."""

    material: str  # the outfit vmat, e.g. "characters/models/ctm_fbi/materials/ctm_fbi_v2_body_variantf.vmat"
    slot: int
    scale: float = 1.0

    @property
    def key(self) -> str:
        return slot_key(self.material, self.slot)

    @property
    def label(self) -> str:
        return slot_label(self.slot)


@dataclass(frozen=True)
class AppliedPatch:
    slot: int
    name: str
    label: str = ""
    material: str = ""  # the agent outfit vmat the slot belongs to


def _number(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _pair(value) -> tuple[float, float]:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return (float(value[0]), float(value[1]))
        except (TypeError, ValueError):
            return (0.0, 0.0)
    return (0.0, 0.0)


def _collection_name(material: str, tournament_id: int, english: dict[str, str]) -> str:
    if tournament_id > 0:
        for token in (
            f"csgo_tournament_event_name_{tournament_id}",
            f"csgo_tournament_event_nameshort_{tournament_id}",
        ):
            found = english.get(token)
            if found:
                return found
        return f"Tournament {tournament_id}"
    folder = material.split("/", 1)[0] if "/" in material else ""
    if not folder:
        return "Agent Patches"
    return _COLLECTION_NAMES.get(folder, folder.replace("_", " ").title())


def patch_kits(
    items_game: dict,
    english: dict[str, str],
    package_paths=None,
) -> list[PatchKit]:
    """Every agent patch in items_game.txt, by its ``patch_material``."""
    root = items_game.get("items_game")
    section = (root if isinstance(root, dict) else items_game).get("sticker_kits")
    if not isinstance(section, dict):
        return []

    entry_set: set[str] | None = None
    if package_paths is not None:
        entry_set = {path.replace("\\", "/").lower() for path in package_paths}

    kits: list[PatchKit] = []
    for raw_id, fields in section.items():
        if not isinstance(fields, dict):
            continue
        try:
            kit_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        material = str(fields.get("patch_material", "")).strip().replace("\\", "/")
        if not material:
            continue
        if entry_set is not None and f"{PATCH_FOLDER}/{material}.vmat_c".lower() not in entry_set:
            continue
        name = str(fields.get("name", "")).strip() or material.rsplit("/", 1)[-1]
        tag = str(fields.get("item_name", "")).strip()
        label = english.get(tag.lstrip("#").lower(), name) if tag else name
        try:
            tournament_id = int(fields.get("tournament_event_id") or 0)
        except (TypeError, ValueError):
            tournament_id = 0
        icon_candidate = f"panorama/images/econ/patches/{material}_png.vtex_c".lower()
        icon = icon_candidate if (entry_set is None or icon_candidate in entry_set) else ""
        kits.append(
            PatchKit(
                id=kit_id,
                name=name,
                label=label,
                material=material,
                rarity=str(fields.get("item_rarity", "")).strip(),
                collection=_collection_name(material, tournament_id, english),
                tournament_id=tournament_id,
                icon=icon,
            )
        )
    kits.sort(key=lambda kit: (kit.label.casefold(), kit.id))
    return kits


def search_patches(
    kits: list[PatchKit],
    query: str = "",
    *,
    collection: str = "",
    rarity: str = "",
    limit: int = 0,
) -> list[PatchKit]:
    """Case-insensitive multi-term search across patch labels, names and collections."""
    terms = [term for term in query.lower().split() if term]
    collection_filter = collection.strip().lower()
    rarity_filter = rarity.strip().lower()
    found: list[PatchKit] = []
    for kit in kits:
        if collection_filter and collection_filter not in kit.collection.lower():
            continue
        if rarity_filter and rarity_filter != kit.rarity.lower():
            continue
        if terms:
            haystack = f"{kit.label} {kit.name} {kit.material} {kit.collection}".lower()
            if not all(term in haystack for term in terms):
                continue
        found.append(kit)
        if limit > 0 and len(found) >= limit:
            break
    return found


def to_json(kits: list[PatchKit]) -> list[dict]:
    return [asdict(kit) for kit in kits]


def from_json(rows: list[dict]) -> list[PatchKit]:
    return [PatchKit(**row) for row in rows]


def load_or_build_catalogue(
    converter: Converter,
    package: Path,
    cache_file: Path,
    entries=None,
    items_game=None,
    english=None,
) -> list[PatchKit]:
    """Read the patch catalogue from cache_file, or build it from items_game.txt and cache it."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == CATALOGUE_VERSION:
            return from_json(data["patches"])
    except (OSError, ValueError, KeyError, TypeError):
        pass

    parsed_items = items_game() if callable(items_game) else items_game
    parsed_english = english() if callable(english) else english
    if parsed_items is None or parsed_english is None:
        with tempfile.TemporaryDirectory() as work_dir:
            if parsed_items is None:
                parsed_items = skins_mod.parse_keyvalues(converter.read_text(package, skins_mod.ITEMS_GAME, Path(work_dir)))
            if parsed_english is None:
                parsed_english = skins_mod.parse_localisation(converter.read_text(package, skins_mod.ENGLISH, Path(work_dir)))
    paths = [entry.path for entry in package_entries(converter, package, entries)]
    kits = patch_kits(parsed_items, parsed_english, paths)

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = proc.temp_name(cache_file)
    tmp.write_text(json.dumps({"version": CATALOGUE_VERSION, "patches": to_json(kits)}), encoding="utf-8", newline="\n")
    proc.replace_file(tmp, cache_file)
    return kits


def parse_patch_slots(values: dict) -> PatchSlots | None:
    """The patch decal slots of one outfit material, or None when it has none.

    ``F_PATCHES`` is the shader flag that says the material can draw patches at
    all; a slot whose scale is zero is not laid out and is left out.
    """
    if not values.get("F_PATCHES"):
        return None
    slots: dict[int, PatchSlot] = {}
    for index in range(MAX_SLOTS):
        scale = _number(values.get(f"g_flPatch{index}Scale"))
        if scale <= 0.0:
            continue
        slots[index] = PatchSlot(
            index=index,
            offset=_pair(values.get(f"g_vPatch{index}Offset")),
            rotation=_number(values.get(f"g_flPatch{index}Rotation")),
            scale=scale,
            squash=max(_number(values.get(f"g_flPatch{index}Squash"), 1.0), 1e-3),
            backing_scale=_number(values.get(f"g_flPatch{index}BackingScale")),
            color=str(values.get(f"g_tPatch{index}", "") or ""),
            backing=str(values.get(f"g_tPatch{index}Backing", "") or ""),
        )
    return PatchSlots(slots=slots) if slots else None


def parse_patch_textures(values: dict) -> PatchTextures:
    """The textures a patch material's own slots draw with."""
    return PatchTextures(
        color=str(values.get("g_tPatch0", "") or ""),
        backing=str(values.get("g_tPatch0Backing", "") or ""),
        normal=str(values.get("g_tNormal", "") or ""),
        ambient_occlusion=str(values.get("g_tAmbientOcclusion", "") or ""),
        metalness=str(values.get("g_tMetalness", "") or ""),
    )


def patch_uv(
    uv: tuple[float, float],
    slot: PatchSlot,
) -> tuple[float, float]:
    """The patch art's texture coordinate for an outfit texture coordinate.

    The outfit shader works in Source 2's top-down UV space: the slot centre is
    ``0.5 + offset``, the square is scaled and squashed around the patch art's
    centre, and rotated by the slot's rotation. Returns the patch art coordinate
    in that same top-down space.
    """
    u, v = float(uv[0]), float(uv[1])
    centered_u = (u - 0.5 - slot.offset[0]) * slot.scale
    centered_v = (v - 0.5 - slot.offset[1]) * slot.scale / max(abs(slot.squash), 1e-3)
    cos_angle = math.cos(slot.rotation)
    sin_angle = math.sin(slot.rotation)
    return (
        centered_u * cos_angle - centered_v * sin_angle + 0.5,
        centered_u * sin_angle + centered_v * cos_angle + 0.5,
    )


def slot_bounds(uv: tuple[float, float], slot: PatchSlot) -> bool:
    """Whether an outfit texture coordinate falls inside the slot's square."""
    patch_u, patch_v = patch_uv(uv, slot)
    epsilon = 1e-6
    return -epsilon <= patch_u <= 1.0 + epsilon and -epsilon <= patch_v <= 1.0 + epsilon


def slot_label(index: int) -> str:
    return f"Slot {int(index) + 1}"


def slot_refs(materials: dict[str, PatchSlots]) -> list[PatchSlotRef]:
    """Every usable slot across a set of outfit materials, in a stable order."""
    refs: list[PatchSlotRef] = []
    for material in sorted(materials):
        for index, slot in sorted(materials[material].slots.items()):
            if slot.usable:
                refs.append(PatchSlotRef(material=material, slot=index, scale=slot.scale))
    return refs


def slot_key(material: str, slot: int) -> str:
    """A patch slot as one string, for a dropdown and a preset."""
    return f"{material}|{int(slot)}"


def split_slot_key(key: str) -> tuple[str, int]:
    """(material, slot) from a slot key, or ('', -1) when it is not one."""
    material, _, slot = str(key).rpartition("|")
    try:
        return material, int(slot)
    except ValueError:
        return "", -1


def serialize_applied(items: list[AppliedPatch]) -> str:
    rows = [
        {"slot": int(item.slot), "name": item.name, "label": item.label, "material": item.material}
        for item in sorted(items, key=lambda item: (item.material, item.slot))
    ]
    return json.dumps(rows)


def deserialize_applied(raw: str) -> list[AppliedPatch]:
    if not raw:
        return []
    try:
        rows = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    out: list[AppliedPatch] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        try:
            slot = int(row["slot"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= slot < MAX_SLOTS:
            continue
        out.append(
            AppliedPatch(
                slot=slot,
                name=str(row["name"]),
                label=str(row.get("label", "")),
                material=str(row.get("material", "")),
            )
        )
    out.sort(key=lambda item: (item.material, item.slot))
    return out
