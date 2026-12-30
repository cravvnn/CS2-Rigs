"""!gen loadout codes and saved loadout presets. No Blender imports here.

A `!gen` code names one item and its finish: `!gen <defindex> <paint_id> <seed>
<wear>`, then up to five sticker slots as `<sticker_id> <scrape>` pairs. The
extended form used by CS2 sticker-placement tools adds four placement numbers
per sticker: `<sticker_id> <scrape> <x> <y> <rotation> <scale>`.

The item defindex table is read from items_game.txt and cached beside the other
catalogues. Glove defindexes (4725 and 5027-5035) identify a glove code.
"""

from __future__ import annotations

import base64
import itertools
import json
import math
import re
import struct
import tempfile
import urllib.parse
import zlib
from dataclasses import dataclass
from pathlib import Path

from . import cache as cache_mod
from . import proc
from . import skins as skins_mod
from .converter import Converter

DEFINDEX_VERSION = 1
PRESET_VERSION = 1
SHARE_CODE_PREFIX = "CS2L1:"
SHARE_CODE_MAX_BYTES = 65536  # 64 KB decompressed cap (anti-zip-bomb guard)
MAX_STICKERS = 5
MAX_ANCHOR_SLOT = 7  # StickerMarkup indices on legacy/5+ slot models reach 7 (3-bit G2 slot)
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
CHARM_OFFSET_LIMIT = 200.0
CHARM_SCALE_MIN = 0.2
CHARM_SCALE_MAX = 5.0
STICKER_SLAB_ID = 37  # the Sticker Slab keychain shows a wrapped sticker (cs2inspects stores it in pattern)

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


def load_or_build_defindexes(
    converter: Converter,
    package: Path,
    cache_file: Path,
    items_game=None,
) -> DefindexTable:
    """Read the defindex table from cache_file, or parse items_game.txt and cache it."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == DEFINDEX_VERSION:
            return defindexes_from_json(data["items"])
    except (OSError, ValueError, KeyError, TypeError):
        pass

    parsed_items = items_game() if callable(items_game) else items_game
    if parsed_items is None:
        with tempfile.TemporaryDirectory() as work_dir:
            text = converter.read_text(package, skins_mod.ITEMS_GAME, Path(work_dir))
            parsed_items = skins_mod.parse_keyvalues(text)
    table = parse_defindexes(parsed_items)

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
    # CS2/G2 stickers carry a size multiplier (1.0 = preset size); the legacy
    # extended !gen form carries the shader's inverse-size scale directly.
    scale_is_shader: bool = False
    # Preset slot the code's offsets are measured from, when the code says so
    # (G2, inspect data and cs2inspects !gens carry the anchor preset in `slot`).
    anchor: int | None = None

    @property
    def placed(self) -> bool:
        return self.offset is not None or self.rotation is not None or self.scale is not None


EMPTY_STICKER = GenSticker()


@dataclass(frozen=True)
class GenCharm:
    """A charm from a !gen/G2/inspect code: keychain id, pattern and placement."""

    id: int
    pattern: int = 0
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    scale: float = 1.0
    wrapped_sticker: int = 0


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
    charm: GenCharm | None = None
    stattrak: int | None = None
    nametag: str | None = None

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
    scale_is_shader: bool = False,
    anchor: int | None = None,
) -> GenSticker:
    if sticker_id == 0:
        return EMPTY_STICKER
    return GenSticker(
        id=sticker_id,
        wear=wear,
        offset=(x, y) if (x or y) else None,
        rotation=rotation or None,
        scale=scale or None,
        scale_is_shader=bool(scale_is_shader and scale),
        anchor=anchor,
    )


def _clean(text: str) -> str:
    body = text.strip().lstrip("\ufeff").strip()
    if len(body) >= 2 and body[0] == body[-1] and body[0] in ("'", '"'):
        body = body[1:-1].strip()
    return body


GENS_COMMAND = "gens"
GENS_TRAILING = MAX_STICKERS * 6 + 2 + 5  # sticker records, StatTrak pair, keychain fields
INSPECT_COMMANDS = ("i", "inspect")
_G2_CODE = re.compile(r"G2:([A-Za-z0-9_+/-]+)")
_LEGACY_INSPECT = re.compile(r"S\d+A\d+D\d+", re.IGNORECASE)

def _make_crc16_table() -> tuple[int, ...]:
    table = []
    for index in range(256):
        crc = index << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
        table.append(crc)
    return tuple(table)


_CRC16_TABLE = _make_crc16_table()


def _crc16_ccitt(data: bytes) -> int:
    """CRC-16/CCITT-FALSE, the checksum at the end of a skinweb G2 code."""
    crc = 0xFFFF
    for byte in data:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC16_TABLE[((crc >> 8) ^ byte) & 0xFF]
    return crc


def _signed16(value: int) -> int:
    return value - 65536 if value > 32767 else value


class _BitReader:
    """Reads big-endian bit fields, the packing skinweb G2 codes use."""

    def __init__(self, data: bytes):
        self.data = data
        self.pos = 0

    def read(self, bits: int) -> int:
        value = 0
        for bit_index in range(bits):
            index = self.pos // 8
            shift = 7 - (self.pos % 8)
            if index < len(self.data) and (self.data[index] >> shift) & 1:
                value |= 1 << (bits - 1 - bit_index)
            self.pos += 1
        return value

    def boolean(self) -> bool:
        return self.read(1) == 1


def _paste_url_code(text: str) -> str | None:
    """The code or inspect parameter of a pasted skinweb or generator URL."""
    if not re.match(r"https?://", text, re.IGNORECASE):
        return None
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return None
    for chunk in parts.query.split("&"):
        key, _, value = chunk.partition("=")
        if key.lower() in ("code", "inspect") and value:
            return urllib.parse.unquote(value).strip()
    return None


def _unquote_if_needed(text: str) -> str:
    if "%" in text and re.search(r"%[0-9A-Fa-f]{2}", text):
        try:
            return urllib.parse.unquote(text)
        except ValueError:
            pass
    return text


def _strip_inspect_command(text: str) -> tuple[bool, str]:
    parts = text.split(None, 1)
    if parts and parts[0].startswith("!") and parts[0][1:].lower() in INSPECT_COMMANDS:
        return True, parts[1].strip() if len(parts) > 1 else ""
    return False, text


def _extract_inspect_hex(text: str) -> str | None:
    body = text.strip()
    if not body:
        return None
    match = re.search(r"csgo_econ_action_preview\s+(.+)$", body, re.IGNORECASE)
    token = match.group(1).strip() if match else body
    if _LEGACY_INSPECT.search(token):
        return None
    if token[:1] in ("S", "s") and re.fullmatch(r"[0-9A-Fa-f]+", token[1:]):
        token = token[1:]
    if not re.fullmatch(r"[0-9A-Fa-f]+", token):
        return None
    if len(token) < 10 or len(token) % 2:
        return None
    return token


def _decode_g2_base64(text: str) -> bytes | None:
    body = re.sub(r"\s+", "", text).rstrip("=")
    body = body.replace("+", "-").replace("/", "_")
    if not body or not re.fullmatch(r"[A-Za-z0-9_-]+", body):
        return None
    try:
        return base64.urlsafe_b64decode((body + "=" * (-len(body) % 4)).encode("ascii"))
    except Exception:
        return None


def _decode_g2_fields(payload: bytes) -> dict | None:
    """Decode a skinweb G2 payload (the bytes before the 2-byte checksum)."""
    if len(payload) < 4:
        return None
    reader = _BitReader(payload)
    version = reader.read(4)
    if version not in (2, 3):
        return None
    fields = {
        "version": version,
        "defindex": reader.read(16),
        "paint_id": reader.read(16),
        "seed": reader.read(10),
        "wear": reader.read(16) / 65535.0,
        "stat_trak": reader.boolean(),
        "stat_trak_kills": reader.read(20),
        "souvenir": reader.boolean(),
    }
    name_length = reader.read(8)
    if name_length > 40:
        return None
    fields["name_tag"] = "".join(chr(reader.read(8)) for _ in range(name_length))
    stickers = []
    for index in range(MAX_STICKERS):
        sticker_id = reader.read(15)
        if sticker_id:
            stickers.append(
                {
                    "id": sticker_id,
                    "wear": reader.read(8) / 255.0,
                    "slot": reader.read(3) if version >= 3 else index,
                    "x": _signed16(reader.read(16)) / 1000.0,
                    "y": _signed16(reader.read(16)) / 1000.0,
                    "rotation": _signed16(reader.read(16)) / 100.0,
                    "scale": reader.read(16) / 10000.0,
                }
            )
        else:
            stickers.append({"id": 0, "slot": index})
    keychain_id = reader.read(15)
    keychain = None
    if keychain_id:
        pattern = reader.read(17)
        keychain = {
            "id": keychain_id,
            "pattern": pattern,
            "x": _signed16(reader.read(16)) / 1000.0,
            "y": _signed16(reader.read(16)) / 1000.0,
            "z": _signed16(reader.read(16)) / 1000.0,
            "wear": reader.read(8) / 255.0,
            "scale": reader.read(16) / 1000.0,
            "rotation": _signed16(reader.read(16)) / 100.0,
            "wrapped_sticker": 0,
        }
        if keychain_id == STICKER_SLAB_ID and pattern == 0 and (len(payload) * 8 - reader.pos) >= 15:
            extra = reader.read(15)
            if extra > 0:
                keychain["wrapped_sticker"] = extra
    fields["stickers"] = stickers
    fields["keychain"] = keychain
    return fields


def _g2_plausible(fields: dict) -> bool:
    for sticker in fields["stickers"]:
        if not sticker["id"]:
            continue
        if not 0 <= sticker["slot"] <= MAX_ANCHOR_SLOT:
            return False
        if not 0.005 <= sticker["scale"] <= 20.0:
            return False
        if abs(sticker["x"]) > 33.0 or abs(sticker["y"]) > 33.0 or abs(sticker["rotation"]) > 360.0:
            return False
    return True


def _repair_g2(raw: str, table: DefindexTable) -> dict | None:
    """Recover a code that picked up a stray duplicated base64 character when it was copied."""
    text = re.sub(r"\s+", "", raw).rstrip("=")
    if len(text) > 512:
        return None
    positions = [
        index
        for index, char in enumerate(text)
        if (index > 0 and text[index - 1] == char) or (index + 1 < len(text) and text[index + 1] == char)
    ]
    seen = set()
    for remove_count in (1, 2):
        for combo in itertools.combinations(positions, remove_count):
            candidate = "".join(char for index, char in enumerate(text) if index not in combo)
            if candidate in seen:
                continue
            seen.add(candidate)
            data = _decode_g2_base64(candidate)
            if data is None or len(data) < 5:
                continue
            payload, stored = data[:-2], int.from_bytes(data[-2:], "big")
            if _crc16_ccitt(payload) != stored:
                continue
            fields = _decode_g2_fields(payload)
            if fields is None or not _g2_plausible(fields) or table.get(fields["defindex"]) is None:
                continue
            return fields
    return None


def _parse_g2_code(
    text: str,
    table: DefindexTable,
    *,
    paints: dict[int, object] | set[int] | None = None,
    stickers: dict[int, object] | set[int] | None = None,
) -> GenCode:
    match = _G2_CODE.search(text)
    if match is None:
        raise LoadoutError("This G2 code is incomplete. Paste the whole code after G2:.")
    raw = match.group(1)
    data = _decode_g2_base64(raw)
    fields = None
    if data is not None and len(data) >= 5:
        payload, stored = data[:-2], int.from_bytes(data[-2:], "big")
        if _crc16_ccitt(payload) == stored:
            fields = _decode_g2_fields(payload)
    if fields is None:
        fields = _repair_g2(raw, table)
    if fields is None:
        raise LoadoutError(
            "This G2 code is damaged or incomplete: its checksum does not match. Copy it again from the generator."
        )
    item = _item_for_code(fields["defindex"], fields["paint_id"], table, paints)
    slots = [EMPTY_STICKER] * MAX_STICKERS
    for row in fields["stickers"]:
        sticker_id = int(row["id"])
        if not sticker_id:
            continue
        anchor = int(row["slot"])
        sticker = _placed_sticker(
            sticker_id,
            max(0.0, min(1.0, float(row["wear"]))),
            x=float(row["x"]),
            y=float(row["y"]),
            rotation=float(row["rotation"]),
            scale=float(row["scale"]),
            anchor=anchor,
        )
        _claim_slot(slots, anchor, sticker)
    keychain = fields.get("keychain")
    charm = None
    if keychain and keychain.get("id"):
        charm_id = int(keychain["id"])
        pattern = int(keychain.get("pattern", 0))
        charm = GenCharm(
            id=charm_id,
            pattern=pattern,
            offset=(float(keychain["x"]), float(keychain["y"]), float(keychain["z"])),
            scale=float(keychain.get("scale") or 1.0),
            wrapped_sticker=_wrapped_sticker(charm_id, pattern, int(keychain.get("wrapped_sticker", 0) or 0)),
        )
    return _finalize_code(
        item,
        fields["paint_id"],
        fields["seed"],
        fields["wear"],
        slots,
        "gengl" if item.is_glove else "gen",
        paints=paints,
        stickers=stickers,
        charm=charm,
        stattrak=int(fields["stat_trak_kills"]) if fields.get("stat_trak") else None,
        nametag=fields.get("name_tag") or None,
    )


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while pos < len(buf):
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, pos
        shift += 7
        if shift > 70:
            raise ValueError("varint is too long")
    raise ValueError("truncated varint")


def _float_from_bits(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]


def _decode_sticker_block(buf: bytes) -> dict:
    row = {
        "slot": None,
        "id": 0,
        "wear": 0.0,
        "scale": 1.0,
        "rotation": 0.0,
        "x": 0.0,
        "y": 0.0,
        "z": 0.0,
        "pattern": 0,
        "highlight_reel": 0,
        "wrapped_sticker": 0,
    }
    pos = 0
    while pos < len(buf):
        key, pos = _read_varint(buf, pos)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _read_varint(buf, pos)
            if field == 1:
                row["slot"] = value
            elif field == 2:
                row["id"] = value
            elif field == 10:
                row["pattern"] = value
            elif field == 11:
                row["highlight_reel"] = value
            elif field == 12:
                row["wrapped_sticker"] = value
        elif wire == 5:
            if pos + 4 > len(buf):
                raise ValueError("truncated sticker field")
            value = struct.unpack_from("<f", buf, pos)[0]
            pos += 4
            if field == 3:
                row["wear"] = value
            elif field == 4:
                row["scale"] = value
            elif field == 5:
                row["rotation"] = value
            elif field == 7:
                row["x"] = value
            elif field == 8:
                row["y"] = value
            elif field == 9:
                row["z"] = value
        elif wire == 1:
            pos += 8
        elif wire == 2:
            length, pos = _read_varint(buf, pos)
            pos += length
        else:
            raise ValueError("unsupported protobuf wire type")
        if pos > len(buf):
            raise ValueError("truncated sticker block")
    return row


def _decode_preview_block(buf: bytes) -> dict:
    """Decode a CEconItemPreviewDataBlock protobuf into its item fields."""
    result = {
        "defindex": 0,
        "paintindex": 0,
        "seed": 0,
        "wear": 0.0,
        "rarity": 0,
        "quality": 0,
        "kill_eater_value": 0,
        "name_tag": "",
        "stickers": [],
        "keychains": [],
        "keychain": None,
    }
    wear_seen = False
    pos = 0
    while pos < len(buf):
        key, pos = _read_varint(buf, pos)
        field, wire = key >> 3, key & 7
        if field == 0:
            raise ValueError("invalid protobuf field")
        if wire == 0:
            value, pos = _read_varint(buf, pos)
            if field == 3:
                result["defindex"] = value
            elif field == 4:
                result["paintindex"] = value
            elif field == 5:
                result["rarity"] = value
            elif field == 6:
                result["quality"] = value
            elif field == 7:
                result["wear"] = _float_from_bits(value)
                wear_seen = True
            elif field == 8:
                result["seed"] = value
            elif field == 10:
                result["kill_eater_value"] = value
        elif wire == 5:
            if pos + 4 > len(buf):
                raise ValueError("truncated protobuf field")
            raw = buf[pos : pos + 4]
            pos += 4
            if field == 7 and not wear_seen:
                result["wear"] = struct.unpack("<f", raw)[0]
                wear_seen = True
        elif wire == 1:
            pos += 8
        elif wire == 2:
            length, pos = _read_varint(buf, pos)
            if pos + length > len(buf):
                raise ValueError("truncated protobuf message")
            sub = buf[pos : pos + length]
            pos += length
            if field == 11:
                result["name_tag"] = sub.decode("utf-8", errors="replace")
            elif field == 12:
                sticker = _decode_sticker_block(sub)
                if sticker["id"]:
                    result["stickers"].append(sticker)
            elif field == 20:
                keychain = _decode_sticker_block(sub)
                if keychain["id"]:
                    result["keychains"].append(keychain)
                    result["keychain"] = keychain
        else:
            raise ValueError("unsupported protobuf wire type")
        if pos > len(buf):
            raise ValueError("truncated protobuf block")
    return result


def _parse_inspect_hex(
    hex_code: str,
    table: DefindexTable,
    *,
    paints: dict[int, object] | set[int] | None = None,
    stickers: dict[int, object] | set[int] | None = None,
) -> GenCode:
    """Parse a Valve CEconItemPreviewDataBlock hex inspect code, masked or unmasked."""
    try:
        data = bytes.fromhex(hex_code)
    except ValueError:
        raise LoadoutError("This inspect code is not valid hexadecimal.") from None
    if len(data) < 6:
        raise LoadoutError("This inspect code is too short to hold an item.")
    candidates = []
    if data[0] == 0:
        candidates.append(data[1:-4])
        candidates.append(data[1:])
    else:
        unmasked = bytes(byte ^ data[0] for byte in data)
        candidates.append(unmasked[1:-4])
        candidates.append(unmasked[1:])
    candidates.append(data)
    fields = None
    for payload in candidates:
        if not payload:
            continue
        try:
            parsed = _decode_preview_block(payload)
        except (ValueError, IndexError, struct.error):
            continue
        if parsed["defindex"] > 0 and (
            parsed["paintindex"]
            or parsed["seed"]
            or parsed["wear"]
            or parsed["stickers"]
            or parsed["keychains"]
            or parsed["name_tag"]
        ):
            fields = parsed
            break
    if fields is None:
        raise LoadoutError("This inspect code could not be read as a CS2 item preview.")
    item = _item_for_code(fields["defindex"], fields["paintindex"], table, paints)
    slots = [EMPTY_STICKER] * MAX_STICKERS
    has_explicit_slot = any(row["slot"] is not None for row in fields["stickers"][:MAX_STICKERS])
    next_slot = 0
    for row in fields["stickers"][:MAX_STICKERS]:
        sticker_id = int(row["id"])
        if not sticker_id:
            continue
        if row["slot"] is not None:
            anchor = int(row["slot"])
            slot = anchor
        elif has_explicit_slot:
            # Protobuf3 omits scalar field 1 (`slot`) when its value is 0.
            anchor = 0
            slot = 0
        else:
            anchor = None
            slot = next_slot
        next_slot = slot + 1
        wear = float(row["wear"])
        if not math.isfinite(wear):
            wear = 0.0
        scale = float(row["scale"])
        if not math.isfinite(scale):
            scale = 1.0
        x = float(row["x"]) if math.isfinite(float(row["x"])) else 0.0
        y = float(row["y"]) if math.isfinite(float(row["y"])) else 0.0
        rotation = float(row["rotation"]) if math.isfinite(float(row["rotation"])) else 0.0
        sticker = _placed_sticker(
            sticker_id,
            max(0.0, min(1.0, wear)),
            x=x,
            y=y,
            rotation=rotation,
            scale=scale,
            anchor=anchor,
        )
        target = _claim_slot(slots, slot, sticker)
        if anchor is None:
            next_slot = max(next_slot, target + 1)
    wear = float(fields["wear"])
    if not math.isfinite(wear):
        wear = 0.0
    wear = max(0.0, min(1.0, wear))
    charm = None
    for row in fields.get("keychains") or []:
        if not row.get("id"):
            continue
        scale = float(row.get("scale", 1.0))
        if not math.isfinite(scale) or scale <= 0.0:
            scale = 1.0
        x = float(row.get("x", 0.0)) if math.isfinite(float(row.get("x", 0.0))) else 0.0
        y = float(row.get("y", 0.0)) if math.isfinite(float(row.get("y", 0.0))) else 0.0
        z = float(row.get("z", 0.0)) if math.isfinite(float(row.get("z", 0.0))) else 0.0
        charm_id = int(row["id"])
        pattern = max(0, int(row.get("pattern", 0) or 0))
        charm = GenCharm(
            id=charm_id,
            pattern=pattern,
            offset=(x, y, z),
            scale=scale,
            wrapped_sticker=_wrapped_sticker(
                charm_id,
                pattern,
                int(row.get("wrapped_sticker", 0) or 0),
                int(row.get("highlight_reel", 0) or 0),
            ),
        )
        break
    kills = int(fields.get("kill_eater_value", 0) or 0)
    stattrak = max(0, kills) if (int(fields.get("quality", 0) or 0) == 9 or kills > 0) else None
    return _finalize_code(
        item,
        int(fields["paintindex"]),
        int(fields["seed"]),
        wear,
        slots,
        "gengl" if item.is_glove else "gen",
        paints=paints,
        stickers=stickers,
        charm=charm,
        stattrak=stattrak,
        nametag=fields.get("name_tag") or None,
    )


def _item_from_paint(paint_id: int, paints, table: DefindexTable) -> ItemDef | None:
    """A cs2inspects !g code names its own code id first; the paint kit still names the weapon."""
    if not paint_id or not hasattr(paints, "get"):
        return None
    kit = paints.get(paint_id)
    if kit is None:
        return None
    matches = {}
    for class_name in getattr(kit, "weapons", ()) or ():
        name = str(class_name)
        item = table.for_glove(name)
        if item is None:
            key = weapon_key(name)
            if key:
                item = table.for_weapon(key)
        if item is not None:
            matches[item.defindex] = item
    if len(matches) == 1:
        return next(iter(matches.values()))
    return None


def _item_for_code(defindex: int, paint_id: int, table: DefindexTable, paints) -> ItemDef:
    item = table.get(defindex)
    if item is not None:
        return item
    inferred = _item_from_paint(paint_id, paints, table)
    if inferred is not None:
        return inferred
    hint = f"Glove defindexes are {GLOVE_DEFINDEXES[0]} and {GLOVE_DEFINDEXES[1]}-{GLOVE_DEFINDEXES[-1]}."
    if paints is not None and defindex > 100000:
        hint = "This looks like a cs2inspects !g code id. Paste the code's inspect link or !gens code instead."
    raise LoadoutError(
        f"Unknown item defindex {defindex}. This is the weapon number, such as 7 for an AK-47, 9 for an AWP, "
        f"16 for an M4A4 or 60 for an M4A1-S. {hint}"
    )


def _placed_sticker(
    sticker_id: int,
    wear: float,
    *,
    x: float = 0.0,
    y: float = 0.0,
    rotation: float = 0.0,
    scale: float = 1.0,
    anchor: int | None = None,
) -> GenSticker:
    if sticker_id == 0:
        return EMPTY_STICKER
    return GenSticker(
        id=sticker_id,
        wear=wear,
        offset=(x, y) if (x or y) else None,
        rotation=rotation or None,
        scale=scale if (scale > 1e-6 and abs(scale - 1.0) > 1e-4) else None,
        anchor=anchor,
    )


def _claim_slot(slots: list[GenSticker], preferred: int, sticker: GenSticker) -> int:
    """Put a sticker in its declared slot, or the next free one when codes reuse an anchor.

    G2, inspect and cs2inspects codes carry the preset anchor in each sticker's
    slot field. A free-placed sticker (or a legacy model whose non-deprecated
    StickerMarkup index is 5..7) can collide with or sit above the five shader
    slots, so it takes the first free shader slot while keeping its anchor.
    """
    if not 0 <= preferred <= MAX_ANCHOR_SLOT:
        raise LoadoutError(f"Sticker slot must be between 0 and {MAX_ANCHOR_SLOT}, got {preferred}.")
    if preferred < MAX_STICKERS and not slots[preferred].id:
        target = preferred
    else:
        target = next(
            (index for index in range(MAX_STICKERS) if not slots[index].id),
            min(preferred, MAX_STICKERS - 1),
        )
    slots[target] = sticker
    return target


def _wrapped_sticker(charm_id: int, pattern: int, wrapped: int = 0, highlight_reel: int = 0) -> int:
    """The sticker a Sticker Slab shows; inspect data carries it in field 12 (or pattern/highlight_reel)."""
    if charm_id != STICKER_SLAB_ID:
        return 0
    if wrapped > 0:
        return int(wrapped)
    if pattern > 0:
        return int(pattern)
    if highlight_reel > 0:
        return int(highlight_reel)
    return 0


def _finalize_code(
    item: ItemDef,
    paint_id: int,
    seed: int,
    wear: float,
    slots: list[GenSticker],
    command: str,
    *,
    paints: dict[int, object] | set[int] | None = None,
    stickers: dict[int, object] | set[int] | None = None,
    extended: bool = False,
    charm: GenCharm | None = None,
    stattrak: int | None = None,
    nametag: str | None = None,
) -> GenCode:
    if paint_id and paints is not None and paint_id not in paints:
        raise LoadoutError(f"Unknown paint kit id {paint_id}. Use the paint id a !gen generator shows for the finish.")
    if seed < SEED_MIN:
        raise LoadoutError(f"Pattern seed must be at least {SEED_MIN}, got {seed}.")
    if seed > SEED_MAX:
        raise LoadoutError(f"Pattern seed must be at most {SEED_MAX}, got {seed}.")
    if not math.isfinite(wear) or wear < 0.0 or wear > 1.0:
        raise LoadoutError(f"Wear must be between 0 and 1, got {wear:g}.")
    padded = list(slots[:MAX_STICKERS]) + [EMPTY_STICKER] * (MAX_STICKERS - len(slots))
    for index, sticker in enumerate(padded):
        if sticker.id and stickers is not None and sticker.id not in stickers:
            raise LoadoutError(f"Unknown sticker id {sticker.id} in slot {index + 1}.")
    if item.is_glove:
        if any(sticker.id for sticker in padded):
            raise LoadoutError("Glove codes do not carry stickers; remove the extra numbers.")
        padded = [EMPTY_STICKER] * MAX_STICKERS
        charm = None
        stattrak = None
        nametag = None
    charm_out = None
    if charm is not None and charm.id > 0:
        values = list(charm.offset[:3]) + [0.0, 0.0, 0.0]
        offset = tuple(
            max(-CHARM_OFFSET_LIMIT, min(CHARM_OFFSET_LIMIT, float(values[index]))) for index in range(3)
        )
        try:
            scale = float(charm.scale)
        except (TypeError, ValueError):
            scale = 1.0
        if not math.isfinite(scale) or scale <= 0.0:
            scale = 1.0
        scale = max(CHARM_SCALE_MIN, min(CHARM_SCALE_MAX, scale))
        charm_out = GenCharm(
            id=int(charm.id),
            pattern=max(0, int(charm.pattern)),
            offset=offset,
            scale=scale,
            wrapped_sticker=max(0, int(charm.wrapped_sticker)),
        )
    stattrak_out = None
    if stattrak is not None:
        stattrak_out = max(0, min(MAX_KILLS, int(stattrak)))
    nametag_out = None
    if nametag is not None:
        text = str(nametag).strip()
        if text:
            nametag_out = text[:NAME_TAG_LIMIT]
    return GenCode(
        defindex=item.defindex,
        paint_id=paint_id,
        seed=seed,
        wear=wear,
        item=item,
        stickers=tuple(padded),
        command=command,
        extended=extended,
        charm=charm_out,
        stattrak=stattrak_out,
        nametag=nametag_out,
    )


def _all_zero(tokens: list[str]) -> bool:
    for token in tokens:
        try:
            if float(token) != 0.0:
                return False
        except ValueError:
            return False
    return True


def _sticker_pair_slots(trailing: list[str], stickers) -> list[GenSticker]:
    slots = []
    for index in range(0, len(trailing), 2):
        slot = index // 2 + 1
        sticker_id = _integer(trailing[index], f"Sticker {slot} id", minimum=0)
        scrape = _wear(trailing[index + 1], f"Sticker {slot} wear")
        if stickers is not None and sticker_id and sticker_id not in stickers:
            raise LoadoutError(f"Unknown sticker id {sticker_id} in slot {slot}.")
        slots.append(_sticker(sticker_id, scrape))
    return slots


def _placed_sticker_slots(trailing: list[str], stickers) -> list[GenSticker]:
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
        slots.append(_sticker(sticker_id, scrape, x=x, y=y, rotation=rotation, scale=scale, scale_is_shader=True))
    return slots


def _parse_numeric(
    tokens: list[str],
    command: str,
    table: DefindexTable,
    *,
    paints=None,
    stickers=None,
) -> GenCode:
    if len(tokens) < 4:
        raise LoadoutError(
            "A !gen code needs at least 4 numbers: item defindex, paint id, pattern seed and wear."
        )
    defindex = _integer(tokens[0], "Item defindex", minimum=1)
    paint_id = _integer(tokens[1], "Paint kit id", minimum=0)
    seed = _integer(tokens[2], "Pattern seed", minimum=SEED_MIN, maximum=SEED_MAX)
    wear = _wear(tokens[3])
    item = _item_for_code(defindex, paint_id, table, paints)
    if command in GLOVE_COMMANDS and not item.is_glove:
        raise LoadoutError(
            f"!{command} takes a glove defindex ({GLOVE_DEFINDEXES[0]} or "
            f"{GLOVE_DEFINDEXES[1]}-{GLOVE_DEFINDEXES[-1]}), not {defindex} ({item.item_name})."
        )
    trailing = tokens[4:]
    if item.is_glove:
        if trailing and not _all_zero(trailing):
            raise LoadoutError("Glove codes do not carry stickers; remove the extra numbers.")
        return _finalize_code(item, paint_id, seed, wear, [], command, paints=paints, stickers=stickers)
    if not trailing:
        return _finalize_code(item, paint_id, seed, wear, [], command, paints=paints, stickers=stickers)
    if len(trailing) in (8, 10):
        slots = _sticker_pair_slots(trailing, stickers)
        return _finalize_code(item, paint_id, seed, wear, slots, command, paints=paints, stickers=stickers)
    if len(trailing) == 12 and command in ("gen", "g", "gl", "gengl"):
        # !gen / cs2inspects !g: five sticker pairs followed by keychain id and pattern.
        # For plain !gen, require charm_id > 0 so 2-sticker extended codes (12 numbers
        # where trailing[10] is rotation=0 and trailing[11] is scale=1) keep parsing as extended.
        classic = None
        try:
            charm_id = _integer(trailing[10], "Charm id", minimum=0)
            charm_pattern = _integer(trailing[11], "Charm pattern", minimum=0)
            if command != "gen" or charm_id > 0:
                classic = _sticker_pair_slots(trailing[:10], stickers)
        except LoadoutError:
            classic = None
        if classic is not None:
            charm = (
                GenCharm(
                    id=charm_id,
                    pattern=charm_pattern,
                    wrapped_sticker=_wrapped_sticker(charm_id, charm_pattern),
                )
                if charm_id
                else None
            )
            return _finalize_code(
                item, paint_id, seed, wear, classic, command, paints=paints, stickers=stickers, charm=charm
            )
    if len(trailing) == 13 and command in ("gen", "g", "gl", "gengl"):
        # !gen / cs2inspects !g with Sticker Slab: 5 sticker pairs + 37 + pattern + wrapped_sticker.
        classic = None
        try:
            charm_id = _integer(trailing[10], "Charm id", minimum=0)
            charm_pattern = _integer(trailing[11], "Charm pattern", minimum=0)
            wrapped = _integer(trailing[12], "Wrapped sticker id", minimum=0)
            if charm_id == STICKER_SLAB_ID:
                classic = _sticker_pair_slots(trailing[:10], stickers)
        except LoadoutError:
            classic = None
        if classic is not None:
            if stickers is not None and wrapped and wrapped not in stickers:
                raise LoadoutError(f"Unknown sticker id {wrapped} for Sticker Slab.")
            charm = GenCharm(
                id=charm_id,
                pattern=charm_pattern,
                wrapped_sticker=_wrapped_sticker(charm_id, charm_pattern, wrapped),
            )
            return _finalize_code(
                item, paint_id, seed, wear, classic, command, paints=paints, stickers=stickers, charm=charm
            )
    if trailing and len(trailing) % 6 == 0 and len(trailing) <= MAX_STICKERS * 6:
        slots = _placed_sticker_slots(trailing, stickers)
        return _finalize_code(
            item, paint_id, seed, wear, slots, command, paints=paints, stickers=stickers, extended=True
        )
    raise LoadoutError(
        "After the 4 code numbers, give either 4 or 5 sticker pairs (8 or 10 numbers), "
        "or up to 5 extended sticker records of 6 numbers (id, wear, X, Y, rotation, scale)."
    )


def _parse_gens(
    tokens: list[str],
    table: DefindexTable,
    *,
    paints=None,
    stickers=None,
) -> GenCode:
    """Parse cs2inspects !gens: five placed stickers, StatTrak, keychain and optional name tag."""
    if len(tokens) < 4:
        raise LoadoutError(
            "A !gens code needs at least 4 numbers: item defindex, paint id, pattern seed and wear."
        )
    defindex = _integer(tokens[0], "Item defindex", minimum=1)
    paint_id = _integer(tokens[1], "Paint kit id", minimum=0)
    seed = _integer(tokens[2], "Pattern seed", minimum=SEED_MIN, maximum=SEED_MAX)
    wear = _wear(tokens[3])
    item = _item_for_code(defindex, paint_id, table, paints)
    trailing = tokens[4:]
    if len(trailing) < GENS_TRAILING:
        raise LoadoutError(
            f"A !gens code needs {GENS_TRAILING} numbers after the 4 code numbers: five sticker records, "
            "StatTrak flag and kills, and five keychain numbers."
        )
    slots = [EMPTY_STICKER] * MAX_STICKERS
    for record in range(MAX_STICKERS):
        base = record * 6
        slot = _integer(trailing[base], f"Sticker {record + 1} slot", minimum=0, maximum=MAX_ANCHOR_SLOT)
        sticker_id = _integer(trailing[base + 1], f"Sticker {record + 1} id", minimum=0)
        scrape = _wear(trailing[base + 2], f"Sticker {record + 1} wear")
        rotation = _number(
            trailing[base + 3],
            f"Sticker {record + 1} rotation",
            minimum=-STICKER_ROTATION_LIMIT,
            maximum=STICKER_ROTATION_LIMIT,
        )
        x = _number(
            trailing[base + 4],
            f"Sticker {record + 1} X offset",
            minimum=-STICKER_OFFSET_LIMIT,
            maximum=STICKER_OFFSET_LIMIT,
        )
        y = _number(
            trailing[base + 5],
            f"Sticker {record + 1} Y offset",
            minimum=-STICKER_OFFSET_LIMIT,
            maximum=STICKER_OFFSET_LIMIT,
        )
        if not sticker_id:
            continue
        anchor = slot
        sticker = _sticker(sticker_id, scrape, x=x, y=y, rotation=rotation, anchor=anchor)
        _claim_slot(slots, slot, sticker)
    charm_id = _integer(trailing[32], "Charm id", minimum=0)
    charm_x = _number(trailing[33], "Charm X offset")
    charm_y = _number(trailing[34], "Charm Y offset")
    charm_z = _number(trailing[35], "Charm Z offset")
    charm_pattern = _integer(trailing[36], "Charm pattern", minimum=0)
    stat_flag = _integer(trailing[30], "StatTrak flag", minimum=0, maximum=1)
    stat_kills = _integer(trailing[31], "StatTrak kills", minimum=0, maximum=1048575)
    wrapped_slab = 0
    nametag_start = 37
    if (
        charm_id == STICKER_SLAB_ID
        and charm_pattern == 0
        and len(trailing) >= 38
        and _INT.match(trailing[37])
    ):
        candidate = int(trailing[37])
        if candidate > 0 and (stickers is None or candidate in stickers):
            wrapped_slab = candidate
            nametag_start = 38
    charm = (
        GenCharm(
            id=charm_id,
            pattern=charm_pattern,
            offset=(charm_x, charm_y, charm_z),
            wrapped_sticker=_wrapped_sticker(charm_id, charm_pattern, wrapped_slab),
        )
        if charm_id > 0
        else None
    )
    nametag = " ".join(trailing[nametag_start:]).strip() or None
    return _finalize_code(
        item,
        paint_id,
        seed,
        wear,
        slots,
        "gen",
        paints=paints,
        stickers=stickers,
        extended=True,
        charm=charm,
        stattrak=stat_kills if stat_flag else None,
        nametag=nametag,
    )


def parse_gen_code(
    text: str,
    table: DefindexTable,
    *,
    paints: dict[int, object] | set[int] | None = None,
    stickers: dict[int, object] | set[int] | None = None,
) -> GenCode:
    """Parse a !gen, !g, !s, !gengl, !gl, !gens, G2 or inspect code into its item, finish and stickers."""
    body = _clean(text)
    if not body:
        raise LoadoutError("Paste a !gen code first.")
    from_url = _paste_url_code(body)
    if from_url is not None:
        body = from_url
    body = _unquote_if_needed(body)

    if "G2:" in body:
        return _parse_g2_code(body, table, paints=paints, stickers=stickers)

    inspect_command, inspect_body = _strip_inspect_command(body)
    if (
        inspect_command
        or "csgo_econ_action_preview" in body.lower()
        or "csgo_econ_action_preview" in inspect_body.lower()
        or _LEGACY_INSPECT.search(inspect_body)
    ):
        if _LEGACY_INSPECT.search(inspect_body):
            raise LoadoutError(
                "This is an old Steam S...A...D... inspect link. It needs Steam's servers, so paste the "
                "inspect link's hex code or a !gen / G2 code instead."
            )
        hex_code = _extract_inspect_hex(inspect_body)
        if hex_code is not None:
            return _parse_inspect_hex(hex_code, table, paints=paints, stickers=stickers)
        if inspect_command:
            if not inspect_body:
                raise LoadoutError("Paste an inspect link or CS2 inspect hex code after !i.")
            raise LoadoutError("That !i code is not a CS2 inspect link or CS2 inspect hex code.")

    if re.fullmatch(r"[Ss]?[0-9A-Fa-f]{10,}", body) and len(body.lstrip("Ss")) % 2 == 0:
        return _parse_inspect_hex(_extract_inspect_hex(body), table, paints=paints, stickers=stickers)

    tokens = body.split()
    first = tokens[0].lower()
    if first.startswith("!"):
        command = first[1:]
        tokens = tokens[1:]
    elif first in GEN_COMMANDS or first == GENS_COMMAND:
        command = first
        tokens = tokens[1:]
    else:
        command = "gen"
    if command == GENS_COMMAND:
        return _parse_gens(tokens, table, paints=paints, stickers=stickers)
    if command not in GEN_COMMANDS:
        raise LoadoutError(f"Unsupported command '!{command}'. Use !gen, !g, !s or !gengl.")
    return _parse_numeric(tokens, command, table, paints=paints, stickers=stickers)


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
    pattern: int = 0
    wrapped_sticker: int = 0

    def to_dict(self) -> dict:
        row: dict = {
            "name": self.name,
            "offset": [float(value) for value in self.offset],
            "scale": float(self.scale),
        }
        if self.pattern:
            row["pattern"] = int(self.pattern)
        if self.wrapped_sticker:
            row["wrapped_sticker"] = int(self.wrapped_sticker)
        return row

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
        try:
            pattern = max(0, int(data.get("pattern", 0) or 0))
        except (TypeError, ValueError):
            pattern = 0
        try:
            wrapped = max(0, int(data.get("wrapped_sticker", 0) or 0))
        except (TypeError, ValueError):
            wrapped = 0
        return cls(
            name=str(data.get("name", "")),
            offset=triple,
            scale=scale,
            pattern=pattern,
            wrapped_sticker=wrapped,
        )


def _triple(value, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            vals = (float(value[0]), float(value[1]), float(value[2]))
            if all(math.isfinite(v) for v in vals):
                return vals
        except (TypeError, ValueError):
            pass
    return default


@dataclass(frozen=True)
class PresetHolstered:
    """A holstered weapon on Back/Hip/Belt, optionally with its full customization and moved offset."""

    key: str
    slot: str = "primary"
    finish: str = ""
    wear: float = 0.0
    seed: int = 0
    stickers: tuple[PresetSticker | None, ...] = ()
    charm: PresetCharm | None = None
    stattrak: int | None = None
    nametag: str | None = None
    location: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        if self.stickers:
            slots = list(self.stickers[:MAX_STICKERS])
            slots += [None] * (MAX_STICKERS - len(slots))
            object.__setattr__(self, "stickers", tuple(slots))
        if self.charm is not None and not self.charm.name:
            object.__setattr__(self, "charm", None)
        if self.stattrak is not None:
            object.__setattr__(self, "stattrak", max(0, min(MAX_KILLS, int(self.stattrak))))
        if self.nametag is not None:
            object.__setattr__(self, "nametag", str(self.nametag)[:NAME_TAG_LIMIT])
        object.__setattr__(self, "wear", max(0.0, min(1.0, float(self.wear))))
        object.__setattr__(self, "seed", max(SEED_MIN, min(SEED_MAX, int(self.seed))))
        object.__setattr__(self, "location", _triple(self.location))
        object.__setattr__(self, "rotation", _triple(self.rotation))

    def to_dict(self) -> dict:
        row: dict = {"key": self.key, "slot": self.slot}
        if self.finish:
            row["finish"] = self.finish
            row["wear"] = self.wear
            row["seed"] = self.seed
        if any(s is not None for s in self.stickers):
            row["stickers"] = [s.to_dict() if s is not None else None for s in self.stickers]
        if self.charm is not None:
            row["charm"] = self.charm.to_dict()
        if self.stattrak is not None:
            row["stattrak"] = self.stattrak
        if self.nametag is not None:
            row["nametag"] = self.nametag
        if any(abs(v) > 1e-6 for v in self.location):
            row["location"] = [round(v, 5) for v in self.location]
        if any(abs(v) > 1e-6 for v in self.rotation):
            row["rotation"] = [round(v, 5) for v in self.rotation]
        return row

    @classmethod
    def from_dict(cls, data: dict) -> "PresetHolstered":
        rows = data.get("stickers") if isinstance(data.get("stickers"), list) else []
        stickers = tuple(
            PresetSticker.from_dict(r) if isinstance(r, dict) and r.get("kit") else None
            for r in rows[:MAX_STICKERS]
        )
        charm_row = data.get("charm")
        charm = PresetCharm.from_dict(charm_row) if isinstance(charm_row, dict) and charm_row.get("name") else None
        stat_row = data.get("stattrak")
        try:
            stattrak = int(stat_row) if stat_row is not None else None
        except (TypeError, ValueError):
            stattrak = None
        nametag_row = data.get("nametag")
        nametag = str(nametag_row) if nametag_row is not None else None
        return cls(
            key=str(data.get("key", "")),
            slot=str(data.get("slot", "primary")),
            finish=str(data.get("finish", "")),
            wear=float(data.get("wear", 0.0)),
            seed=int(data.get("seed", 0)),
            stickers=stickers,
            charm=charm,
            stattrak=stattrak,
            nametag=nametag,
            location=_triple(data.get("location")),
            rotation=_triple(data.get("rotation")),
        )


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
            object.__setattr__(
                self,
                "charm",
                PresetCharm(
                    name=self.charm.name,
                    offset=offset,
                    scale=scale,
                    pattern=max(0, int(self.charm.pattern)),
                    wrapped_sticker=max(0, int(self.charm.wrapped_sticker)),
                ),
            )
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


# --------------------------------------------------------------------------- #
# Shareable Community Loadout Codes (CS2L1:)
# --------------------------------------------------------------------------- #

_SHARE_B64_RE = re.compile(r"^[A-Za-z0-9_-]+\Z")


def is_share_code(text: str) -> bool:
    """True when `text` looks like a CS2 Rigs shareable loadout code (`CS2L1:...`)."""
    if not isinstance(text, str):
        return False
    body = _clean(text)
    if not body.startswith(SHARE_CODE_PREFIX):
        return False
    payload = re.sub(r"\s+", "", body[len(SHARE_CODE_PREFIX) :]).rstrip("=")
    return bool(payload)


def encode_share_code(preset: LoadoutPreset) -> str:
    """Encode a full LoadoutPreset as a compact, shareable `CS2L1:...` code."""
    if not isinstance(preset, LoadoutPreset):
        raise LoadoutError("Expected a LoadoutPreset to encode.")
    payload = {
        "v": PRESET_VERSION,
        "name": preset.name,
        "data": preset.to_dict(),
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if len(raw) > SHARE_CODE_MAX_BYTES:
        raise LoadoutError(
            f"Loadout preset is too large to encode as a share code ({len(raw)} bytes; limit is {SHARE_CODE_MAX_BYTES})."
        )
    compressed = zlib.compress(raw, level=9)
    encoded = base64.urlsafe_b64encode(compressed).decode("ascii").rstrip("=")
    return f"{SHARE_CODE_PREFIX}{encoded}"


def decode_share_code(text: str) -> LoadoutPreset:
    """Decode a `CS2L1:...` shareable loadout code back into a validated LoadoutPreset.

    Tolerates surrounding whitespace, quotes, or line breaks, enforces a strict
    64 KB decompressed size cap against zip bombs, and raises LoadoutError on any
    malformed or corrupt input.
    """
    if not isinstance(text, str):
        raise LoadoutError("Share code must be text.")
    body = _clean(text)
    if not body:
        raise LoadoutError("Paste a CS2L1: loadout share code first.")
    if not body.startswith(SHARE_CODE_PREFIX):
        raise LoadoutError(f"Unsupported loadout share code prefix; expected '{SHARE_CODE_PREFIX}'.")

    b64_part = re.sub(r"\s+", "", body[len(SHARE_CODE_PREFIX) :]).rstrip("=")
    if not b64_part or not _SHARE_B64_RE.match(b64_part):
        raise LoadoutError("Loadout share code contains invalid characters.")
    if len(b64_part) > SHARE_CODE_MAX_BYTES * 2:
        raise LoadoutError("Loadout share code is too large.")

    padded = b64_part + "=" * (-len(b64_part) % 4)
    try:
        compressed = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception:
        raise LoadoutError("Loadout share code could not be base64-decoded.") from None

    try:
        decompressor = zlib.decompressobj()
        raw = decompressor.decompress(compressed, SHARE_CODE_MAX_BYTES + 1)
        if len(raw) > SHARE_CODE_MAX_BYTES or decompressor.unconsumed_tail:
            raise LoadoutError("Loadout share code exceeds the 64 KB safety limit.")
        tail = decompressor.flush(SHARE_CODE_MAX_BYTES + 1 - len(raw))
        raw += tail
        if (
            len(raw) > SHARE_CODE_MAX_BYTES
            or not decompressor.eof
            or decompressor.unconsumed_tail
            or decompressor.unused_data
        ):
            raise LoadoutError("Loadout share code is incomplete, has trailing data, or exceeds the 64 KB safety limit.")
    except LoadoutError:
        raise
    except zlib.error:
        raise LoadoutError("Loadout share code is corrupted or truncated.") from None

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise LoadoutError("Loadout share code did not decode to valid JSON.") from None

    if not isinstance(parsed, dict):
        raise LoadoutError("Loadout share code payload must be a JSON object.")

    version = parsed.get("v", PRESET_VERSION)
    if isinstance(version, bool) or version != PRESET_VERSION:
        raise LoadoutError(f"Unsupported loadout share code version {version!r}.")

    data = parsed.get("data") if isinstance(parsed.get("data"), dict) else parsed
    raw_name = parsed.get("name")
    name = str(raw_name).strip() if isinstance(raw_name, str) and raw_name.strip() else "Shared Loadout"

    try:
        return LoadoutPreset.from_dict(name, data)
    except LoadoutError:
        raise
    except (TypeError, ValueError, KeyError) as exc:
        raise LoadoutError(f"Loadout share code has invalid fields: {exc}") from None
