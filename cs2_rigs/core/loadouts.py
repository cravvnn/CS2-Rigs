"""!gen loadout codes and saved loadout presets. No Blender imports here.

A `!gen` code names one item and its finish: `!gen <defindex> <paint_id> <seed>
<wear>`, then up to five sticker slots as `<sticker_id> <scrape>` pairs. The
extended form used by CS2 sticker-placement tools adds four placement numbers
per sticker: `<sticker_id> <scrape> <x> <y> <rotation> <scale>`.

The item defindex table is read from items_game.txt and cached beside the other
catalogues. Glove defindexes (4725 and 5027-5035) identify a glove code.
"""

from __future__ import annotations

import json
import math
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import cache as cache_mod
from . import proc
from . import skins as skins_mod
from .converter import Converter

DEFINDEX_VERSION = 1
PRESET_VERSION = 1
MAX_STICKERS = 5
GEN_COMMANDS = ("gen", "g", "s", "gengl", "gl")
GLOVE_COMMANDS = ("gengl", "gl")
GLOVE_DEFINDEXES = (4725, 5027, 5028, 5029, 5030, 5031, 5032, 5033, 5034, 5035)
SEED_MIN, SEED_MAX = 0, 1000
STICKER_OFFSET_LIMIT = 1.0
STICKER_SCALE_LIMIT = 100.0
STICKER_ROTATION_LIMIT = 3600.0
PRESET_NAME_LIMIT = 80
MAX_PATCH_SLOTS = 3
NAME_TAG_LIMIT = 20
MAX_KILLS = 999999
HOLSTER_SLOTS = ("primary", "pistol", "knife")
CHARM_OFFSET_LIMIT = 5.0
CHARM_SCALE_MIN = 0.2
CHARM_SCALE_MAX = 5.0

_INT = re.compile(r"[+-]?\d+\Z")

# Items whose items_game name differs from the catalogue key. Everything else
# is 'weapon_<key>' (knives included: 'weapon_knife_karambit' -> 'knife_karambit').
_ITEM_ALIASES = {
    "weapon_glock": "glock18",
    "weapon_m4a1": "m4a4",
    "weapon_incgrenade": "incendiarygrenade",
    "weapon_bayonet": "knife_bayonet",
    "weapon_knife_m9_bayonet": "knife_m9",
    "weapon_knife_survival_bowie": "knife_bowie",
    "weapon_knife_gypsy_jackknife": "knife_navaja",
    "weapon_knife_widowmaker": "knife_talon",
    "weapon_knife": "knife_default_ct",
    "weapon_knife_t": "knife_default_t",
}


class LoadoutError(ValueError):
    """A !gen code or preset that cannot be read."""


def weapon_key(item_name: str) -> str:
    """The catalogue key of an items_game item, or '' when it is not a weapon."""
    if not item_name.startswith("weapon_"):
        return ""
    if item_name in _ITEM_ALIASES:
        return _ITEM_ALIASES[item_name]
    return item_name[len("weapon_") :]


def _is_glove(item_name: str, prefab: str) -> bool:
    return item_name.endswith("_gloves") or prefab in ("hands", "hands_paintable")


@dataclass(frozen=True)
class ItemDef:
    defindex: int
    item_name: str
    key: str = ""  # catalogue weapon key, empty for gloves and other items
    glove: str = ""  # glove item name, empty for weapons

    @property
    def is_glove(self) -> bool:
        return bool(self.glove)

    @property
    def is_weapon(self) -> bool:
        return bool(self.key)


class DefindexTable:
    """The item defindex table, read once from items_game.txt."""

    def __init__(self, entries: list[ItemDef]):
        self.entries = tuple(sorted(entries, key=lambda item: item.defindex))
        self.by_index = {item.defindex: item for item in self.entries}

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self):
        return iter(self.entries)

    def get(self, defindex: int) -> ItemDef | None:
        return self.by_index.get(int(defindex))

    def weapon(self, defindex: int) -> ItemDef | None:
        item = self.get(defindex)
        return item if item is not None and item.is_weapon else None

    def glove(self, defindex: int) -> ItemDef | None:
        item = self.get(defindex)
        return item if item is not None and item.is_glove else None

    def for_weapon(self, key: str) -> ItemDef | None:
        return next((item for item in self.entries if item.key == key), None)

    def for_glove(self, name: str) -> ItemDef | None:
        return next((item for item in self.entries if item.glove == name), None)


def parse_defindexes(items_game: dict) -> DefindexTable:
    """Build the defindex table from a parsed items_game.txt."""
    root = items_game.get("items_game") if isinstance(items_game.get("items_game"), dict) else items_game
    section = root.get("items")
    if not isinstance(section, dict):
        return DefindexTable([])

    entries: list[ItemDef] = []
    for raw_index, fields in section.items():
        try:
            defindex = int(raw_index)
        except (TypeError, ValueError):
            continue
        if not isinstance(fields, dict):
            continue
        name = str(fields.get("name", "")).strip()
        if not name:
            continue
        prefab = str(fields.get("prefab", "")).strip()
        if _is_glove(name, prefab):
            entries.append(ItemDef(defindex=defindex, item_name=name, glove=name))
            continue
        key = weapon_key(name)
        if key:
            entries.append(ItemDef(defindex=defindex, item_name=name, key=key))
    return DefindexTable(entries)


def defindexes_to_json(table: DefindexTable) -> list[dict]:
    return [
        {"defindex": item.defindex, "item_name": item.item_name, "key": item.key, "glove": item.glove}
        for item in table
    ]


def defindexes_from_json(rows: list[dict]) -> DefindexTable:
    return DefindexTable(
        [
            ItemDef(
                defindex=int(row["defindex"]),
                item_name=str(row.get("item_name", "")),
                key=str(row.get("key", "")),
                glove=str(row.get("glove", "")),
            )
            for row in rows
        ]
    )


def load_or_build_defindexes(converter: Converter, package: Path, cache_file: Path) -> DefindexTable:
    """Read the defindex table from cache_file, or parse items_game.txt and cache it."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == DEFINDEX_VERSION:
            return defindexes_from_json(data["items"])
    except (OSError, ValueError, KeyError, TypeError):
        pass

    with tempfile.TemporaryDirectory() as work_dir:
        text = converter.read_text(package, skins_mod.ITEMS_GAME, Path(work_dir))
        items_game = skins_mod.parse_keyvalues(text)
    table = parse_defindexes(items_game)

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = proc.temp_name(cache_file)
    tmp.write_text(
        json.dumps({"version": DEFINDEX_VERSION, "items": defindexes_to_json(table)}),
        encoding="utf-8",
        newline="\n",
    )
    proc.replace_file(tmp, cache_file)
    return table


@dataclass(frozen=True)
class GenSticker:
    id: int = 0
    wear: float = 0.0
    offset: tuple[float, float] | None = None
    rotation: float | None = None
    scale: float | None = None

    @property
    def placed(self) -> bool:
        return self.offset is not None or self.rotation is not None or self.scale is not None


EMPTY_STICKER = GenSticker()


@dataclass(frozen=True)
class GenCode:
    defindex: int
    paint_id: int
    seed: int
    wear: float
    item: ItemDef
    stickers: tuple[GenSticker, ...] = ()
    command: str = "gen"
    extended: bool = False

    def __post_init__(self) -> None:
        slots = list(self.stickers[:MAX_STICKERS])
        slots += [EMPTY_STICKER] * (MAX_STICKERS - len(slots))
        object.__setattr__(self, "stickers", tuple(slots))

    @property
    def is_glove(self) -> bool:
        return self.item.is_glove

    @property
    def key(self) -> str:
        return self.item.key

    @property
    def glove(self) -> str:
        return self.item.glove

    @property
    def sticker_count(self) -> int:
        return sum(1 for sticker in self.stickers if sticker.id)


def _number(token: str, label: str, *, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        value = float(token)
    except (TypeError, ValueError):
        raise LoadoutError(f"{label} must be a number, got '{token}'.") from None
    if not math.isfinite(value):
        raise LoadoutError(f"{label} must be a finite number.")
    if minimum is not None and value < minimum:
        raise LoadoutError(f"{label} must be at least {minimum:g}, got {token}.")
    if maximum is not None and value > maximum:
        raise LoadoutError(f"{label} must be at most {maximum:g}, got {token}.")
    return value


def _integer(token: str, label: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if not _INT.match(token):
        raise LoadoutError(f"{label} must be a whole number, got '{token}'.")
    value = int(token)
    if minimum is not None and value < minimum:
        raise LoadoutError(f"{label} must be at least {minimum}, got {value}.")
    if maximum is not None and value > maximum:
        raise LoadoutError(f"{label} must be at most {maximum}, got {value}.")
    return value


def _wear(token: str, label: str = "Wear") -> float:
    return _number(token, label, minimum=0.0, maximum=1.0)


def _sticker(
    sticker_id: int,
    wear: float,
    *,
    x: float = 0.0,
    y: float = 0.0,
    rotation: float = 0.0,
    scale: float = 0.0,
) -> GenSticker:
    if sticker_id == 0:
        return EMPTY_STICKER
    return GenSticker(
        id=sticker_id,
        wear=wear,
        offset=(x, y) if (x or y) else None,
        rotation=rotation or None,
        scale=scale or None,
    )


def _clean(text: str) -> str:
    body = text.strip().lstrip("\ufeff").strip()
    if len(body) >= 2 and body[0] == body[-1] and body[0] in ("'", '"'):
        body = body[1:-1].strip()
    return body


def parse_gen_code(
    text: str,
    table: DefindexTable,
    *,
    paints: dict[int, object] | set[int] | None = None,
    stickers: dict[int, object] | set[int] | None = None,
) -> GenCode:
    """Parse a !gen, !g, !s, !gengl or !gl code into its item, finish and stickers."""
    body = _clean(text)
    if not body:
        raise LoadoutError("Paste a !gen code first.")

    tokens = body.split()
    first = tokens[0].lower()
    if first.startswith("!"):
        command = first[1:]
        tokens = tokens[1:]
    elif first in GEN_COMMANDS:
        command = first
        tokens = tokens[1:]
    else:
        command = "gen"
    if command not in GEN_COMMANDS:
        raise LoadoutError(f"Unsupported command '!{command}'. Use !gen, !g, !s or !gengl.")

    if len(tokens) < 4:
        raise LoadoutError(
            "A !gen code needs at least 4 numbers: item defindex, paint id, pattern seed and wear."
        )

    defindex = _integer(tokens[0], "Item defindex", minimum=1)
    item = table.get(defindex)
    if item is None:
        hint = f"Glove defindexes are {GLOVE_DEFINDEXES[0]} and {GLOVE_DEFINDEXES[1]}-{GLOVE_DEFINDEXES[-1]}."
        raise LoadoutError(
            f"Unknown item defindex {defindex}. This is the weapon number, such as 7 for an AK-47, 9 for an AWP, "
            f"16 for an M4A4 or 60 for an M4A1-S. {hint}"
        )
    if command in GLOVE_COMMANDS and not item.is_glove:
        raise LoadoutError(
            f"!{command} takes a glove defindex ({GLOVE_DEFINDEXES[0]} or "
            f"{GLOVE_DEFINDEXES[1]}-{GLOVE_DEFINDEXES[-1]}), not {defindex} ({item.item_name})."
        )

    paint_id = _integer(tokens[1], "Paint kit id", minimum=0)
    if paint_id and paints is not None and paint_id not in paints:
        raise LoadoutError(f"Unknown paint kit id {paint_id}. Use the paint id a !gen generator shows for the finish.")
    seed = _integer(tokens[2], "Pattern seed", minimum=SEED_MIN, maximum=SEED_MAX)
    wear = _wear(tokens[3])

    trailing = tokens[4:]
    if item.is_glove:
        if trailing:
            raise LoadoutError("Glove codes do not carry stickers; remove the extra numbers.")
        return GenCode(
            defindex=defindex,
            paint_id=paint_id,
            seed=seed,
            wear=wear,
            item=item,
            command=command,
        )

    if len(trailing) in (8, 10):
        slots = []
        for index in range(0, len(trailing), 2):
            sticker_id = _integer(trailing[index], f"Sticker {index // 2 + 1} id", minimum=0)
            scrape = _wear(trailing[index + 1], f"Sticker {index // 2 + 1} wear")
            if stickers is not None and sticker_id and sticker_id not in stickers:
                raise LoadoutError(f"Unknown sticker id {sticker_id} in slot {index // 2 + 1}.")
            slots.append(_sticker(sticker_id, scrape))
        return GenCode(
            defindex=defindex,
            paint_id=paint_id,
            seed=seed,
            wear=wear,
            item=item,
            stickers=tuple(slots),
            command=command,
        )

    if trailing and len(trailing) % 6 == 0 and len(trailing) <= MAX_STICKERS * 6:
        slots = []
        for index in range(0, len(trailing), 6):
            slot = index // 6 + 1
            sticker_id = _integer(trailing[index], f"Sticker {slot} id", minimum=0)
            scrape = _wear(trailing[index + 1], f"Sticker {slot} wear")
            x = _number(
                trailing[index + 2],
                f"Sticker {slot} X offset",
                minimum=-STICKER_OFFSET_LIMIT,
                maximum=STICKER_OFFSET_LIMIT,
            )
            y = _number(
                trailing[index + 3],
                f"Sticker {slot} Y offset",
                minimum=-STICKER_OFFSET_LIMIT,
                maximum=STICKER_OFFSET_LIMIT,
            )
            rotation = _number(
                trailing[index + 4],
                f"Sticker {slot} rotation",
                minimum=-STICKER_ROTATION_LIMIT,
                maximum=STICKER_ROTATION_LIMIT,
            )
            scale = _number(trailing[index + 5], f"Sticker {slot} scale", minimum=0.0, maximum=STICKER_SCALE_LIMIT)
            if stickers is not None and sticker_id and sticker_id not in stickers:
                raise LoadoutError(f"Unknown sticker id {sticker_id} in slot {slot}.")
            slots.append(_sticker(sticker_id, scrape, x=x, y=y, rotation=rotation, scale=scale))
        return GenCode(
            defindex=defindex,
            paint_id=paint_id,
            seed=seed,
            wear=wear,
            item=item,
            stickers=tuple(slots),
            command=command,
            extended=True,
        )

    if trailing:
        raise LoadoutError(
            "After the 4 code numbers, give either 4 or 5 sticker pairs (8 or 10 numbers), "
            "or up to 5 extended sticker records of 6 numbers (id, wear, X, Y, rotation, scale)."
        )
    return GenCode(
        defindex=defindex,
        paint_id=paint_id,
        seed=seed,
        wear=wear,
        item=item,
        command=command,
    )


def format_number(value: float) -> str:
    """A compact number: 0.15, 42, -0.125."""
    if not math.isfinite(value):
        raise LoadoutError("Cannot write a non-finite number into a !gen code.")
    if value == int(value):
        return str(int(value))
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def encode_gen_code(code: GenCode) -> str:
    """Write a GenCode back as a !gen line, classic unless placement needs the extended form."""
    command = code.command if code.command in GEN_COMMANDS else "gen"
    parts = [f"!{command}", str(code.defindex), str(code.paint_id), str(code.seed), format_number(code.wear)]
    if code.is_glove:
        return " ".join(parts)

    slots = list(code.stickers) + [EMPTY_STICKER] * (MAX_STICKERS - len(code.stickers))
    extended = code.extended or any(sticker.placed for sticker in slots)
    if extended:
        for sticker in slots:
            x, y = sticker.offset if sticker.offset is not None else (0.0, 0.0)
            parts += [
                str(sticker.id),
                format_number(sticker.wear),
                format_number(x),
                format_number(y),
                format_number(sticker.rotation or 0.0),
                format_number(sticker.scale or 0.0),
            ]
        return " ".join(parts)

    count = MAX_STICKERS if slots[MAX_STICKERS - 1].id else 4
    for sticker in slots[:count]:
        parts += [str(sticker.id), format_number(sticker.wear)]
    return " ".join(parts)


@dataclass(frozen=True)
class PresetSticker:
    kit: str
    wear: float = 0.0
    offset: tuple[float, float] | None = None
    scale: float | None = None
    rotation: float | None = None

    def to_dict(self) -> dict:
        return {
            "kit": self.kit,
            "wear": self.wear,
            "offset": list(self.offset) if self.offset is not None else None,
            "scale": self.scale,
            "rotation": self.rotation,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PresetSticker":
        offset = data.get("offset")
        pair = None
        if isinstance(offset, (list, tuple)) and len(offset) >= 2:
            pair = (float(offset[0]), float(offset[1]))
        scale = data.get("scale")
        rotation = data.get("rotation")
        return cls(
            kit=str(data.get("kit", "")),
            wear=float(data.get("wear", 0.0)),
            offset=pair,
            scale=float(scale) if scale is not None else None,
            rotation=float(rotation) if rotation is not None else None,
        )


@dataclass(frozen=True)
class PresetCharm:
    """A charm and the placement the user gave it on the weapon."""

    name: str
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: float = 1.0

    def to_dict(self) -> dict:
        return {"name": self.name, "offset": [float(value) for value in self.offset], "scale": float(self.scale)}

    @classmethod
    def from_dict(cls, data: dict) -> "PresetCharm":
        offset = data.get("offset")
        triple = (0.0, 0.0, 0.0)
        if isinstance(offset, (list, tuple)) and len(offset) >= 3:
            try:
                triple = (
                    max(-CHARM_OFFSET_LIMIT, min(CHARM_OFFSET_LIMIT, float(offset[0]))),
                    max(-CHARM_OFFSET_LIMIT, min(CHARM_OFFSET_LIMIT, float(offset[1]))),
                    max(-CHARM_OFFSET_LIMIT, min(CHARM_OFFSET_LIMIT, float(offset[2]))),
                )
            except (TypeError, ValueError):
                triple = (0.0, 0.0, 0.0)
        try:
            scale = max(CHARM_SCALE_MIN, min(CHARM_SCALE_MAX, float(data.get("scale", 1.0))))
        except (TypeError, ValueError):
            scale = 1.0
        return cls(name=str(data.get("name", "")), offset=triple, scale=scale)


@dataclass(frozen=True)
class PresetHolstered:
    key: str
    slot: str = "primary"

    def to_dict(self) -> dict:
        return {"key": self.key, "slot": self.slot}

    @classmethod
    def from_dict(cls, data: dict) -> "PresetHolstered":
        return cls(key=str(data.get("key", "")), slot=str(data.get("slot", "primary")))


@dataclass(frozen=True)
class PresetPatch:
    """An agent patch in a slot, remembering which outfit material the slot is on."""

    slot: int
    name: str
    material: str = ""

    def to_dict(self) -> dict:
        return {"slot": int(self.slot), "name": self.name, "material": self.material}

    @classmethod
    def from_dict(cls, data: dict) -> "PresetPatch":
        return cls(
            slot=int(data.get("slot", 0)),
            name=str(data.get("name", "")),
            material=str(data.get("material", "")),
        )


@dataclass(frozen=True)
class LoadoutPreset:
    name: str
    agent: str = ""
    weapon: str = ""
    finish: str = ""
    wear: float = 0.0
    seed: int = 0
    glove_kit: str = ""
    glove_wear: float = 0.0
    glove_seed: int = 0
    stickers: tuple[PresetSticker | None, ...] = ()
    charm: PresetCharm | None = None
    stattrak: int | None = None
    nametag: str | None = None
    holstered: tuple[PresetHolstered, ...] = ()
    patches: tuple[PresetPatch, ...] = ()

    def __post_init__(self) -> None:
        name = self.name.strip()
        if not name:
            raise LoadoutError("A preset needs a name.")
        if name.upper() == "NONE":
            raise LoadoutError("'NONE' is reserved; choose another preset name.")
        if any(character in name for character in "\r\n\t"):
            raise LoadoutError("Preset names cannot contain line breaks or tabs.")
        if len(name) > PRESET_NAME_LIMIT:
            raise LoadoutError(f"Preset names are at most {PRESET_NAME_LIMIT} characters.")
        if not 0.0 <= float(self.wear) <= 1.0:
            raise LoadoutError("Preset wear must be between 0 and 1.")
        if not 0.0 <= float(self.glove_wear) <= 1.0:
            raise LoadoutError("Preset glove wear must be between 0 and 1.")
        slots = list(self.stickers[:MAX_STICKERS])
        slots += [None] * (MAX_STICKERS - len(slots))
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "stickers", tuple(slots))
        if self.charm is not None and not self.charm.name:
            object.__setattr__(self, "charm", None)
        if self.charm is not None:
            values = list(self.charm.offset[:3]) + [0.0, 0.0, 0.0]
            offset = tuple(
                max(-CHARM_OFFSET_LIMIT, min(CHARM_OFFSET_LIMIT, float(values[index]))) for index in range(3)
            )
            scale = max(CHARM_SCALE_MIN, min(CHARM_SCALE_MAX, float(self.charm.scale)))
            object.__setattr__(self, "charm", PresetCharm(name=self.charm.name, offset=offset, scale=scale))
        if self.stattrak is not None:
            object.__setattr__(self, "stattrak", max(0, min(MAX_KILLS, int(self.stattrak))))
        if self.nametag is not None:
            object.__setattr__(self, "nametag", str(self.nametag)[:NAME_TAG_LIMIT])
        object.__setattr__(
            self,
            "holstered",
            tuple(item for item in self.holstered if item.key and item.slot in HOLSTER_SLOTS),
        )
        object.__setattr__(
            self,
            "patches",
            tuple(item for item in self.patches if item.name and 0 <= int(item.slot) < MAX_PATCH_SLOTS),
        )

    def to_dict(self) -> dict:
        return {
            "agent": self.agent,
            "weapon": self.weapon,
            "finish": self.finish,
            "wear": self.wear,
            "seed": self.seed,
            "gloves": {"kit": self.glove_kit, "wear": self.glove_wear, "seed": self.glove_seed},
            "stickers": [sticker.to_dict() if sticker is not None else None for sticker in self.stickers],
            "charm": self.charm.to_dict() if self.charm is not None else None,
            "stattrak": self.stattrak,
            "nametag": self.nametag,
            "holstered": [item.to_dict() for item in self.holstered],
            "patches": [item.to_dict() for item in self.patches],
        }

    @classmethod
    def from_dict(cls, name: str, data: dict) -> "LoadoutPreset":
        gloves = data.get("gloves") if isinstance(data.get("gloves"), dict) else {}
        rows = data.get("stickers") if isinstance(data.get("stickers"), list) else []
        stickers = []
        for row in rows[:MAX_STICKERS]:
            stickers.append(PresetSticker.from_dict(row) if isinstance(row, dict) and row.get("kit") else None)
        charm_row = data.get("charm")
        charm = PresetCharm.from_dict(charm_row) if isinstance(charm_row, dict) and charm_row.get("name") else None
        stattrak_row = data.get("stattrak")
        try:
            stattrak = int(stattrak_row) if stattrak_row is not None else None
        except (TypeError, ValueError):
            stattrak = None
        nametag_row = data.get("nametag")
        nametag = str(nametag_row) if nametag_row is not None else None
        holstered_rows = data.get("holstered") if isinstance(data.get("holstered"), list) else []
        holstered = [
            PresetHolstered.from_dict(row) for row in holstered_rows if isinstance(row, dict) and row.get("key")
        ]
        patch_rows = data.get("patches") if isinstance(data.get("patches"), list) else []
        patches = []
        for row in patch_rows:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            try:
                patch = PresetPatch.from_dict(row)
            except (TypeError, ValueError):
                continue
            if patch.slot < 0 or patch.slot >= MAX_PATCH_SLOTS:
                continue
            patches.append(patch)
        return cls(
            name=name,
            agent=str(data.get("agent", "")),
            weapon=str(data.get("weapon", "")),
            finish=str(data.get("finish", "")),
            wear=float(data.get("wear", 0.0)),
            seed=int(data.get("seed", 0)),
            glove_kit=str(gloves.get("kit", "")),
            glove_wear=float(gloves.get("wear", 0.0)),
            glove_seed=int(gloves.get("seed", 0)),
            stickers=tuple(stickers),
            charm=charm,
            stattrak=stattrak,
            nametag=nametag,
            holstered=tuple(holstered),
            patches=tuple(patches),
        )


def default_presets_path(cache_root: Path | None = None) -> Path:
    """presets.json in the cache root, or in the default cs2-rigs folder."""
    root = Path(cache_root) if cache_root is not None else cache_mod.default_cache_root()
    return root / "presets.json"


class PresetStore:
    """Named loadout presets kept in one small JSON file."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else default_presets_path()

    def load(self) -> dict[str, LoadoutPreset]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        rows = data.get("presets")
        if not isinstance(rows, dict):
            return {}
        presets: dict[str, LoadoutPreset] = {}
        for name, row in rows.items():
            if isinstance(name, str) and isinstance(row, dict):
                try:
                    presets[name] = LoadoutPreset.from_dict(name, row)
                except (TypeError, ValueError):
                    continue
        return presets

    def names(self) -> list[str]:
        return sorted(self.load(), key=str.casefold)

    def get(self, name: str) -> LoadoutPreset | None:
        return self.load().get(name)

    def save(self, preset: LoadoutPreset) -> None:
        presets = self.load()
        presets[preset.name] = preset
        self._write(presets)

    def delete(self, name: str) -> bool:
        presets = self.load()
        if name not in presets:
            return False
        del presets[name]
        self._write(presets)
        return True

    def _write(self, presets: dict[str, LoadoutPreset]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": PRESET_VERSION,
            "presets": {name: preset.to_dict() for name, preset in sorted(presets.items(), key=lambda row: row[0].casefold())},
        }
        tmp = proc.temp_name(self.path)
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="\n")
        proc.replace_file(tmp, self.path)
