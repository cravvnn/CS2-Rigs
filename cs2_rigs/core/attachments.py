"""CS2 charms, weapon attachment points and agent holster points. No Blender imports here.

The weapon attachment points come from the compiled model's MDAT block, which is
where Source 2 stores them; the DATA block of a ``.vmdl_c`` holds only keyvalues.
The values are the game's own: inches for offsets and XYZW quaternions for
rotations, relative to the attachment's parent bone.
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import proc
from . import skins as skins_mod
from .converter import Converter

CATALOGUE_VERSION = 1
ATTACHMENT_CACHE_VERSION = 1
MAX_KILLS = 999999
CHARM_SLOT = 0
CHARM_PATTERN_MAX = 100000
STATTRAK_DIGIT_CELL = 0.0625
STATTRAK_DIGITS = 6

_CHARM_LUMINANCE = np.array([0.2125, 0.7154, 0.0721], dtype=np.float32)
_EXPR_FUNCTIONS = {
    "lerp": lambda a, b, t: a + (b - a) * t,
    "clamp": lambda x, low, high: min(max(x, low), high),
    "frac": lambda x: x - math.floor(x),
    "pow": math.pow,
    "sin": math.sin,
    "cos": math.cos,
    "abs": abs,
}
_EXPR_VECTORS = {"float2", "float3", "float4"}
_EXPR_OPERATORS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b if b else 0.0,
}
_EXPR_COMPARISONS = {
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
}

CHARM_PROP = "cs2rig_charm"
STAT_TRAK_PROP = "cs2rig_stattrak"
NAME_TAG_PROP = "cs2rig_nametag"
HOLSTERED_PROP = "cs2rig_holstered"

WEAPON_ATTACHMENTS = ("keychain", "stattrak", "nametag", "weapon_holster_center")
HOLSTER_SLOTS = ("primary", "pistol", "knife")

# The folder a charm's model sits in is the closest thing buying menus call a collection.
_COLLECTION_NAMES = {
    "missinglink": "Missing Link",
    "drboom": "Dr. Boom's",
    "weapon_1": "Weapon Charms",
    "workshop_blanks": "Workshop Charms",
    "sticker_display_case": "Sticker Display Case",
    "aus2025": "Austin 2025",
    "bud2025": "Budapest 2025",
    "cologne2026": "Cologne 2026",
}

_STRING_RE = re.compile(r'"([^"]*)"')


@dataclass(frozen=True)
class Charm:
    id: int
    name: str
    label: str
    model: str  # "weapons/keychains/missinglink/vmdl/kc_missinglink_banana.vmdl"
    rarity: str
    collection: str
    icon: str = ""
    material: str = ""
    seed: int = 0
    base: str = ""  # the charm whose model and material a highlight reel reuses

    @property
    def vmdl_c(self) -> str:
        return self.model if self.model.endswith("_c") else self.model + "_c"


@dataclass(frozen=True)
class AttachmentPoint:
    name: str
    parent_bone: str
    origin: tuple[float, float, float]  # game inches
    rotation: tuple[float, float, float, float]  # game XYZW quaternion
    ignore_rotation: bool = False

    @property
    def origin_m(self) -> tuple[float, float, float]:
        return (self.origin[0] * 0.0254, self.origin[1] * 0.0254, self.origin[2] * 0.0254)

    @property
    def rotation_wxyz(self) -> tuple[float, float, float, float]:
        x, y, z, w = self.rotation
        return (w, x, y, z)


@dataclass(frozen=True)
class AttachedCharm:
    name: str
    label: str
    model: str
    slot: int = CHARM_SLOT
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0)  # centimetres from the keychain point
    scale: float = 1.0
    pattern: int = 0
    wrapped_sticker: int = 0
    physics: bool = True
    damping: float = 0.35


GAME_INCH_TO_METRE = 0.0254
STICKER_SLAB_ID = 37
STICKER_SLAB_NAME = "kc_sticker_display_case"


def is_sticker_slab(charm: Charm | AttachedCharm | None) -> bool:
    """True when `charm` is CS2's Sticker Slab display case that wraps a sticker inside."""
    if charm is None:
        return False
    if getattr(charm, "id", 0) == STICKER_SLAB_ID:
        return True
    name = str(getattr(charm, "name", "") or "").lower()
    model = str(getattr(charm, "model", "") or "").lower()
    return name == STICKER_SLAB_NAME or "sticker_display_case" in model


def game_charm_point(position: tuple[float, float, float]) -> tuple[float, float, float]:
    """A CS2 charm position (keychain x/y/z in inches, Source 2 axes) in glTF-space metres.

    G2, inspect data and cs2inspects all store the charm's position in the weapon
    model's own space in inches: x points down the barrel, y across it and z up.
    The exported model is glTF (Y up), where those become (y, z, x) / 39.37.
    """
    values = (list(position) + [0.0, 0.0, 0.0])[:3]
    x, y, z = (float(value) for value in values)
    return (GAME_INCH_TO_METRE * y, GAME_INCH_TO_METRE * z, GAME_INCH_TO_METRE * x)


def is_default_charm_position(position: tuple[float, float, float]) -> bool:
    """True when a code leaves the charm at its model's own keychain point."""
    values = list(position)[:3] + [0.0, 0.0, 0.0]
    return all(abs(float(values[index])) <= 1e-6 for index in range(3))


@dataclass(frozen=True)
class AttachedStatTrak:
    kills: int = 0


@dataclass(frozen=True)
class AttachedNameTag:
    text: str = ""


@dataclass(frozen=True)
class HolsteredWeapon:
    key: str
    slot: str


def _items_root(data: dict) -> dict:
    inner = data.get("items_game")
    return inner if isinstance(inner, dict) else data


def _definitions(items_game: dict) -> dict:
    section = _items_root(items_game).get("keychain_definitions")
    return section if isinstance(section, dict) else {}


def _collection_label(model: str) -> str:
    parts = model.replace("\\", "/").split("/")
    folder = parts[2] if len(parts) > 2 and parts[0] == "weapons" and parts[1] == "keychains" else ""
    if not folder:
        return "Charms"
    return _COLLECTION_NAMES.get(folder, folder.replace("_", " ").title())


def _resolve_fields(fields: dict, by_name: dict[str, dict]) -> dict:
    """A highlight reel charm inherits its model and look from the charm it is built on."""
    chain = [fields]
    seen = {id(fields)}
    current = fields
    while current.get("base"):
        parent = by_name.get(str(current["base"]))
        if parent is None or id(parent) in seen:
            break
        chain.append(parent)
        seen.add(id(parent))
        current = parent
    merged: dict = {}
    for entry in reversed(chain):
        merged.update(entry)
    return merged


def keychain_definitions(items_game: dict, english: dict[str, str]) -> list[Charm]:
    """Every charm in items_game.txt, including the highlight reels that reuse a base model."""
    definitions = _definitions(items_game)
    by_name = {
        str(fields.get("name", "")): fields
        for fields in definitions.values()
        if isinstance(fields, dict) and fields.get("name")
    }
    charms: list[Charm] = []
    for raw_id, fields in definitions.items():
        if not isinstance(fields, dict) or not fields.get("name"):
            continue
        try:
            charm_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        merged = _resolve_fields(fields, by_name)
        model = str(merged.get("pedestal_display_model", "")).replace("\\", "/").strip()
        if not model:
            continue
        tag = str(fields.get("loc_name") or merged.get("loc_name") or "").strip()
        name = str(fields["name"])
        label = english.get(tag.lstrip("#").lower(), name) if tag else name
        try:
            seed = int(merged.get("display_seed") or 0)
        except (TypeError, ValueError):
            seed = 0
        charms.append(
            Charm(
                id=charm_id,
                name=name,
                label=label,
                model=model,
                rarity=str(merged.get("item_rarity", "")).strip(),
                collection=_collection_label(model),
                icon=str(merged.get("image_inventory", "")).strip(),
                material=str(merged.get("keychain_material", "")).replace("\\", "/").strip(),
                seed=seed,
                base=str(fields.get("base", "")).strip(),
            )
        )
    charms.sort(key=lambda charm: (charm.label.casefold(), charm.id))
    return charms


def search_charms(
    charms: list[Charm],
    query: str = "",
    *,
    collection: str = "",
    rarity: str = "",
    limit: int = 0,
) -> list[Charm]:
    """Case-insensitive multi-term search across charm labels, names and collections."""
    terms = [term for term in query.lower().split() if term]
    collection_filter = collection.strip().lower()
    rarity_filter = rarity.strip().lower()
    found: list[Charm] = []
    for charm in charms:
        if collection_filter and collection_filter not in charm.collection.lower():
            continue
        if rarity_filter and charm.rarity.lower() != rarity_filter:
            continue
        if terms:
            haystack = f"{charm.label} {charm.name} {charm.collection} {charm.rarity}".lower()
            if not all(term in haystack for term in terms):
                continue
        found.append(charm)
        if limit > 0 and len(found) >= limit:
            break
    return found


def to_json(charms: list[Charm]) -> list[dict]:
    return [asdict(charm) for charm in charms]


def from_json(rows: list[dict]) -> list[Charm]:
    return [Charm(**row) for row in rows]


def load_or_build_catalogue(
    converter: Converter,
    package: Path,
    cache_file: Path,
    items_game=None,
    english=None,
) -> list[Charm]:
    """Read the charm catalogue from cache_file, or build it from items_game.txt and cache it."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == CATALOGUE_VERSION:
            return from_json(data["charms"])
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
    charms = keychain_definitions(parsed_items, parsed_english)

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = proc.temp_name(cache_file)
    tmp.write_text(json.dumps({"version": CATALOGUE_VERSION, "charms": to_json(charms)}), encoding="utf-8")
    proc.replace_file(tmp, cache_file)
    return charms


def _first_string(body: str) -> str:
    match = _STRING_RE.search(body)
    return match.group(1) if match else ""


def _first_vector(body: str) -> tuple[float, ...] | None:
    """The first nested [...] vector of a KV3 array, as floats."""
    start = body.find("[")
    if start < 0:
        return None
    depth = 0
    for index in range(start, len(body)):
        char = body[index]
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                inner = body[start + 1:index]
                if "[" in inner:
                    nested_start = inner.find("[")
                    nested_end = inner.find("]", nested_start)
                    inner = inner[nested_start + 1:nested_end]
                values = re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", inner)
                return tuple(float(value) for value in values[:4])
    return None


def _matching_brace(text: str, start: int) -> int:
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _matching_bracket(text: str, start: int) -> int:
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "[":
            depth += 1
        elif text[index] == "]":
            depth -= 1
            if depth == 0:
                return index
    return -1


def parse_model_attachments(text: str) -> dict[str, AttachmentPoint]:
    """Attachment points from a Source 2 model's MDAT block, by name.

    The block repeats the list once per render mesh, so the first definition wins.
    """
    key = text.find("m_attachments")
    if key < 0:
        return {}
    array_start = text.find("[", key)
    if array_start < 0:
        return {}
    array_end = _matching_bracket(text, array_start)
    section = text[:array_end] if array_end > array_start else text

    points: dict[str, AttachmentPoint] = {}
    cursor = array_start
    while True:
        key_match = re.search(r'key\s*=\s*"([^"]+)"', section[cursor:])
        if key_match is None:
            break
        name = key_match.group(1)
        key_at = cursor + key_match.start()
        value_at = section.find("value", key_at)
        if value_at < 0:
            break
        brace = section.find("{", value_at)
        if brace < 0:
            break
        end = _matching_brace(section, brace)
        if end < 0:
            break
        body = section[brace + 1:end]
        parent = _first_string(body[body.find("m_influenceNames"):]) if "m_influenceNames" in body else ""
        offsets = _first_vector(body[body.find("m_vInfluenceOffsets"):]) if "m_vInfluenceOffsets" in body else None
        rotations = _first_vector(body[body.find("m_vInfluenceRotations"):]) if "m_vInfluenceRotations" in body else None
        if offsets and len(offsets) >= 3 and parent:
            rotation = rotations[:4] if rotations and len(rotations) >= 4 else (0.0, 0.0, 0.0, 1.0)
            length = sum(value * value for value in rotation) ** 0.5
            if length > 1e-8:
                rotation = tuple(value / length for value in rotation)
            else:
                rotation = (0.0, 0.0, 0.0, 1.0)
            if name not in points:
                points[name] = AttachmentPoint(
                    name=name,
                    parent_bone=parent,
                    origin=(offsets[0], offsets[1], offsets[2]),
                    rotation=rotation,  # type: ignore[arg-type]
                    ignore_rotation=bool(re.search(r"m_bIgnoreRotation\s*=\s*true", body)),
                )
        cursor = end + 1
    return points


def attachment(name: str, points: dict[str, AttachmentPoint], *, legacy: bool = False) -> AttachmentPoint | None:
    """The named point, falling back to its legacy-model variant."""
    if legacy and f"{name}_legacy" in points:
        return points[f"{name}_legacy"]
    return points.get(name)


def _cache_path(folder: Path, model_path: str) -> Path:
    digest = hashlib.sha1(model_path.encode("utf-8")).hexdigest()[:16]
    return folder / f"{digest}.json"


def read_model_attachments(folder: Path, model_path: str) -> dict[str, AttachmentPoint] | None:
    try:
        data = json.loads(_cache_path(folder, model_path).read_text(encoding="utf-8"))
        if data.get("version") != ATTACHMENT_CACHE_VERSION or data.get("path") != model_path:
            return None
        return {
            row["name"]: AttachmentPoint(
                name=str(row["name"]),
                parent_bone=str(row["parent_bone"]),
                origin=tuple(float(value) for value in row["origin"]),  # type: ignore[arg-type]
                rotation=tuple(float(value) for value in row["rotation"]),  # type: ignore[arg-type]
                ignore_rotation=bool(row.get("ignore_rotation", False)),
            )
            for row in data["points"]
        }
    except (OSError, ValueError, KeyError, TypeError):
        return None


def store_model_attachments(folder: Path, model_path: str, points: dict[str, AttachmentPoint]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = _cache_path(folder, model_path)
    payload = {
        "version": ATTACHMENT_CACHE_VERSION,
        "path": model_path,
        "points": [asdict(point) for point in points.values()],
    }
    tmp = proc.temp_name(target)
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    proc.replace_file(tmp, target)


def load_or_build_model_attachments(
    converter: Converter,
    package: Path,
    folder: Path,
    model_path: str,
) -> dict[str, AttachmentPoint]:
    """The model's attachment points, read from its MDAT block and cached on disk."""
    path = model_path.replace("\\", "/")
    if not path.endswith("_c"):
        path += "_c"
    cached = read_model_attachments(folder, path)
    if cached is not None:
        return cached
    try:
        text = converter.dump_block(package, path, "MDAT")
    except RuntimeError:
        return {}
    points = parse_model_attachments(text)
    try:
        store_model_attachments(folder, path, points)
    except OSError:
        pass
    return points


def clamp_kills(value: int) -> int:
    return max(0, min(MAX_KILLS, int(value)))


def format_kills(value: int) -> str:
    """The six LED cells, zero padded, as the game's display reads."""
    return f"{clamp_kills(value):06d}"


def stattrak_cell(value: int, position: int) -> int:
    """The atlas cell shown by one of the six digits, the leftmost being position 0."""
    clamped = clamp_kills(value)
    above = clamped // 10 ** (STATTRAK_DIGITS - 1 - position)
    return int(above != 0 or position == STATTRAK_DIGITS - 1) + above % 10


def stattrak_u(base_u: float, value: int) -> float:
    """The U a digit vertex samples. Its whole part says which digit the vertex belongs to."""
    whole = math.floor(base_u) - 1.0
    position = min(max(int(whole), 0), STATTRAK_DIGITS - 1)
    return base_u - whole * STATTRAK_DIGIT_CELL + stattrak_cell(value, position) * STATTRAK_DIGIT_CELL


def clamp_pattern(pattern: int) -> int:
    return max(0, min(CHARM_PATTERN_MAX, int(pattern)))


def keychain_seed(seed: int) -> float:
    """The client's $KeychainSeed: the recorded pattern number over 100000."""
    return min(max(float(seed) / float(CHARM_PATTERN_MAX), 0.0), 1.0)


def dynamic_expressions(vmat_text: str) -> dict[str, str]:
    """The expressions of a decompiled material's DynamicParams block, by parameter name."""
    if not vmat_text:
        return {}
    block = re.search(r'"DynamicParams"\s*\{(.*?)\n[ \t]*\}', vmat_text.replace("\r\n", "\n"), re.S)
    if not block:
        return {}
    return dict(re.findall(r'^\s*"([^"]+)"\s+"(.*?)"\s*$', block.group(1), re.M | re.S))


def evaluate_expression(source: str, variables: dict[str, float]) -> float | tuple[float, ...] | None:
    """Evaluate a material's dynamic expression safely, or return None if unsupported."""
    values = {name.lstrip("$"): float(value) for name, value in variables.items()}

    def walk(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd):
            return +walk(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _EXPR_OPERATORS:
            return _EXPR_OPERATORS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _EXPR_COMPARISONS:
            return float(_EXPR_COMPARISONS[type(node.ops[0])](walk(node.left), walk(node.comparators[0])))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            arguments = [walk(argument) for argument in node.args]
            if node.func.id in _EXPR_VECTORS:
                return tuple(arguments)
            return _EXPR_FUNCTIONS[node.func.id](*arguments)
        raise KeyError(ast.dump(node))

    try:
        for statement in source.replace("\\n", "\n").replace("$", "").split(";"):
            statement = statement.strip()
            if not statement:
                continue
            returns = statement.startswith("return ")
            name, separator, body = (None, True, statement[7:]) if returns else statement.partition("=")
            if not separator:
                return None
            result = walk(ast.parse(body.strip(), mode="eval").body)
            if returns:
                return result
            values[name.strip()] = result
    except (KeyError, SyntaxError, ValueError, TypeError, OverflowError):
        return None
    return None


def adjust_charm_color(
    color,
    mask,
    brightness: float = 1.0,
    contrast: float = 1.0,
    saturation: float = 1.0,
    hue: float = 0.0,
):
    """Source 2 AdjustCharacterColor on linear RGB: contrast, brightness, hue turn, saturation, masked."""
    color = np.asarray(color, dtype=np.float32)
    adjusted = np.clip((0.5 + (color - 0.5) * float(contrast)) * float(brightness), 0.0, 1.0)
    angle = math.radians(float(hue))
    axis = np.full(3, 1.0 / math.sqrt(3.0), dtype=np.float32)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    turned = (
        adjusted * cos_a
        + np.cross(np.broadcast_to(axis, adjusted.shape), adjusted) * sin_a
        + axis * (adjusted @ axis)[..., None] * (1.0 - cos_a)
    )
    high, low = adjusted.max(axis=-1), adjusted.min(axis=-1)
    colorfulness = np.divide(high - low, high, out=np.zeros_like(high), where=high > 0.0)
    gray = (adjusted @ _CHARM_LUMINANCE)[..., None]
    turned = gray + (turned - gray) * (colorfulness ** 0.125)[..., None]
    gray = (turned @ _CHARM_LUMINANCE)[..., None]
    result = np.clip(gray + (turned - gray) * float(saturation), 0.0, 1.0)
    weight = np.asarray(mask, dtype=np.float32)[..., None]
    return color + (result - color) * weight


def resolve_charm_adjustments(values: dict, vmat_text: str, pattern: int) -> dict | None:
    """Resolve charm color adjustment parameters for a material and pattern seed, or None if unchanged."""
    if not values or not values.get("F_ENABLE_ADJUSTMENTS"):
        return None
    resolved = dict(values)
    variables = {"$KeychainSeed": keychain_seed(clamp_pattern(pattern))}
    for parameter, source in dynamic_expressions(vmat_text).items():
        result = evaluate_expression(source, variables)
        if result is not None:
            resolved[parameter] = result
    brightness = float(resolved.get("g_fBrightness", 1.0))
    contrast = float(resolved.get("g_fContrast", 1.0))
    saturation = float(resolved.get("g_fSaturation", 1.0))
    hue = float(resolved.get("g_fHueShift", 0.0))
    tint_mask = str(resolved.get("g_tTintMask", "")) if resolved.get("F_TINT_MASK") else ""
    if (
        abs(brightness - 1.0) < 1e-6
        and abs(contrast - 1.0) < 1e-6
        and abs(saturation - 1.0) < 1e-6
        and abs(hue) < 1e-6
    ):
        return None
    return {
        "brightness": brightness,
        "contrast": contrast,
        "saturation": saturation,
        "hue": hue,
        "tint_mask": tint_mask,
    }


def holster_slot_for_kind(kind: str) -> str:
    if kind == "pist":
        return "pistol"
    if kind == "knife":
        return "knife"
    return "primary"


def serialize_charm(charm: AttachedCharm) -> str:
    return json.dumps(
        {
            "name": charm.name,
            "label": charm.label,
            "model": charm.model,
            "slot": int(charm.slot),
            "offset": [round(float(value), 4) for value in charm.offset],
            "scale": round(float(charm.scale), 4),
            "pattern": clamp_pattern(charm.pattern),
            "wrapped_sticker": int(charm.wrapped_sticker),
            "physics": bool(charm.physics),
            "damping": round(max(0.02, min(1.0, float(charm.damping))), 4),
        }
    )


def deserialize_charm(raw: str) -> AttachedCharm | None:
    if not raw:
        return None
    try:
        row = json.loads(raw)
        if not isinstance(row, dict) or not row.get("model"):
            return None
        offset = row.get("offset") or [0.0, 0.0, 0.0]
        raw_damping = row.get("damping", 0.35)
        try:
            damping = max(0.02, min(1.0, float(raw_damping)))
        except (TypeError, ValueError):
            damping = 0.35
        return AttachedCharm(
            name=str(row.get("name", "")),
            label=str(row.get("label", "")),
            model=str(row["model"]),
            slot=int(row.get("slot", CHARM_SLOT)),
            offset=(float(offset[0]), float(offset[1]), float(offset[2])),
            scale=float(row.get("scale", 1.0)),
            pattern=clamp_pattern(int(row.get("pattern", 0) or 0)),
            wrapped_sticker=int(row.get("wrapped_sticker", 0) or 0),
            physics=bool(row.get("physics", True)),
            damping=damping,
        )
    except (TypeError, ValueError, IndexError, KeyError):
        return None


def serialize_stattrak(state: AttachedStatTrak) -> str:
    return json.dumps({"kills": clamp_kills(state.kills)})


def deserialize_stattrak(raw: str) -> AttachedStatTrak | None:
    if not raw:
        return None
    try:
        row = json.loads(raw)
        return AttachedStatTrak(kills=clamp_kills(int(row.get("kills", 0))))
    except (TypeError, ValueError):
        return None


def serialize_name_tag(state: AttachedNameTag) -> str:
    return json.dumps({"text": str(state.text)[:64]})


def deserialize_name_tag(raw: str) -> AttachedNameTag | None:
    if not raw:
        return None
    try:
        row = json.loads(raw)
        return AttachedNameTag(text=str(row.get("text", ""))[:64])
    except (TypeError, ValueError):
        return None


def serialize_holstered(items: list[HolsteredWeapon]) -> str:
    return json.dumps([{"key": item.key, "slot": item.slot} for item in items])


def deserialize_holstered(raw: str) -> list[HolsteredWeapon]:
    if not raw:
        return []
    try:
        rows = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    found: list[HolsteredWeapon] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("key"):
            continue
        slot = str(row.get("slot", "primary"))
        if slot not in HOLSTER_SLOTS:
            continue
        found.append(HolsteredWeapon(key=str(row["key"]), slot=slot))
    return found


read_attachments = read_model_attachments
store_attachments = store_model_attachments
