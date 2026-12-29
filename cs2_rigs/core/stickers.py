"""Weapon stickers, slot defaults, and StickerMarkup parsing. No Blender imports here."""

from __future__ import annotations

import hashlib
import json
import math
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from . import finish as finish_mod
from . import proc
from . import skins as skins_mod
from .catalog import package_entries
from .converter import Converter

CATALOGUE_VERSION = 1
MARKUP_VERSION = 1
MAX_SLOTS = 5

STICKERS_PROP = "cs2rig_stickers"
STICKER_BASE_MATERIAL_PROP = "cs2rig_sticker_base_material"
FALLBACK_OFFSET = (0.0, -0.4)
FALLBACK_SCALE = 14.1

FINISH_TYPES = ("Paper", "Holo", "Foil", "Glitter", "Gold", "Lenticular")

SCRATCHES_VTEX = "materials/default/stickers/sticker_default_scratches_psd_a9ad199b.vtex"
DEFAULT_HOLO_SPECTRUM = "materials/default/stickers/default_holospectrum_tga_e12c79bd.vtex"
DEFAULT_HOLO_MASK = "materials/default/stickers/default_holomask_tga_daef1ed1.vtex"
DEFAULT_NORMAL_ROUGHNESS = "materials/default/default_normal_tga_4c6e7391.vtex"
DEFAULT_GLITTER_NORMAL = "materials/default/stickers/squares_glitter_normal_tga_25145674.vtex"
GLITTER_SCALE_MIN = 0.05
GLITTER_SCALE_MAX = 2.0  # g_flGlitterScaleSticker0 is a 0..2 slider in csgo_weapon_sticker.vfx
GLITTER_TILE_SCALE = 2.5  # csgo_sticker_ps.slang: float scale = 2.5 * g_flGlitterScaleSticker0
GLITTER_METALLIC = 0.5  # glitter coverage contributes 0.5 metallic factor in CS2
SFX_BOOST_MIN = 0.0
SFX_BOOST_MAX = 64.0  # g_flSfxColorBoostSticker0 is a 0..64 slider
COLOR_BOOST_MIN = 0.0
COLOR_BOOST_MAX = 64.0
COLOR_BOOST_FACTOR = 63.0

# Luma weights used throughout Valve's sticker shader (csgo_weapon_sticker.vfx).
LUMA = (0.2125, 0.7154, 0.0721)
# Direction of the primary light used by the holographic spectrum phase
# (PerViewLightingConstantBufferGpu_t._m16.xyz in csgo_weapon_vulkan_50_ps.glsl).
HOLO_LIGHT_DIR = (0.38, -0.55, 0.74)


def _albedo_levels(dark: float, saturation: float, gain: float) -> tuple[float, float, float]:
    """Decode the VFX `Expression(float3(-d, -1.4427*log(1-s), 2-g))` albedo level triple."""
    return (float(dark), -1.4427 * math.log(1.0 - saturation), 2.0 - gain)


# Albedo calibration triples from csgo_weapon_sticker.vfx (g_v*AlbedoLevels).
ALBEDO_LEVELS = _albedo_levels(0.045, 0.4, 1.15)  # (0.045, 0.7369, 0.85) paper/holo/glitter
DARK_METALLIC_ALBEDO_LEVELS = _albedo_levels(0.1, 0.4, 1.08)  # (0.1, 0.7369, 0.92) dark foil pixels
HOLO_ALBEDO_LEVELS = _albedo_levels(0.05, 0.35, 1.15)  # (0.05, 0.6215, 0.85) holo spectrum
METALLIC_ALBEDO_LEVELS = _albedo_levels(0.45, 0.4, 1.08)  # (0.45, 0.7369, 0.92) foil/gold pixels
ALBEDO_PIVOT = ALBEDO_LEVELS[0]  # 0.045: dark pixels are lifted to this floor
BASE_GAIN = 1.732 / 1.06  # fixed 1.732/|dir| term after normalising and scaling by 1.06

_GRAFFITI_MARKERS = ("spray_", "_graffiti")
_KEYVALUE_TEXT_RE = re.compile(r'm_keyValueText\s*=\s*"""(.*?)"""', re.S)


@dataclass(frozen=True)
class StickerKit:
    id: int
    name: str
    label: str
    material: str  # e.g. "stickers2/crown_foil"
    rarity: str
    finish_type: str  # Paper / Holo / Foil / Glitter / Gold / Lenticular
    tournament_id: int
    collection: str  # tournament name or folder/collection name
    icon: str = ""  # panorama/images/econ/stickers/<material>_png.vtex_c

    @property
    def vmat_path(self) -> str:
        return f"stickers/{self.material}.vmat"


@dataclass(frozen=True)
class StickerSlotDefault:
    index: int
    offset: tuple[float, float]
    scale: float
    rotation_turns: float
    schema: str = ""  # SpecialIdentifier: Autograph / Team1 / Team2 / Map
    deprecated: bool = False


@dataclass(frozen=True)
class BodyStickerDefaults:
    slots: dict[int, StickerSlotDefault]
    weapon_inputs: str = ""  # g_tStickerWepInputs vtex path


@dataclass(frozen=True)
class AppliedSticker:
    slot: int
    material: str
    kit_name: str = ""
    label: str = ""
    schema: str = ""
    wear: float = 0.0
    offset: tuple[float, float] | None = None
    scale: float | None = None
    rotation_deg: float | None = None


def classify_finish_type(label: str, material: str) -> str:
    """Classify a weapon sticker into Paper, Holo, Foil, Glitter, Gold, or Lenticular."""
    low_label = label.lower()
    low_mat = material.lower()
    if "(holo)" in low_label or low_mat.endswith("_holo"):
        return "Holo"
    if "(foil)" in low_label or low_mat.endswith("_foil"):
        return "Foil"
    if "(glitter)" in low_label or low_mat.endswith("_glitter"):
        return "Glitter"
    if "(gold)" in low_label or low_mat.endswith("_gold"):
        return "Gold"
    if "(lenticular)" in low_label or "lenticular" in low_mat:
        return "Lenticular"
    return "Paper"


def _is_graffiti(name: str, material: str) -> bool:
    low_name = name.lower()
    low_mat = material.lower()
    return any(m in low_name or m in low_mat for m in _GRAFFITI_MARKERS)


def _collection_name(tournament_id: int, material: str, english: dict[str, str]) -> str:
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
    return folder.replace("_", " ").title() if folder else "General"


def sticker_kits(
    items_game: dict,
    english: dict[str, str],
    package_paths=None,
) -> list[StickerKit]:
    """Build the weapon sticker catalogue from items_game.txt, excluding graffiti and agent patches."""
    root = items_game.get("items_game")
    section = (root if isinstance(root, dict) else items_game).get("sticker_kits")
    if not isinstance(section, dict):
        return []

    entry_set: set[str] | None = None
    if package_paths is not None:
        entry_set = {p.replace("\\", "/").lower() for p in package_paths}

    kits: list[StickerKit] = []
    for raw_id, fields in section.items():
        if not isinstance(fields, dict):
            continue
        try:
            kit_id = int(raw_id)
        except ValueError:
            continue
        if fields.get("patch_material"):
            continue
        material = str(fields.get("sticker_material", "")).strip().replace("\\", "/")
        if not material:
            continue
        name = str(fields.get("name", "")).strip()
        if entry_set is not None:
            vmat_c = f"stickers/{material}.vmat_c".lower()
            if vmat_c not in entry_set:
                continue
        elif _is_graffiti(name, material):
            continue

        tag = str(fields.get("item_name", "")).strip()
        label = english.get(tag.lstrip("#").lower(), name or material) if tag else (name or material)
        rarity = str(fields.get("item_rarity", "")).strip()
        try:
            tournament_id = int(fields.get("tournament_event_id") or 0)
        except (TypeError, ValueError):
            tournament_id = 0

        icon_candidate = f"panorama/images/econ/stickers/{material}_png.vtex_c".lower()
        icon = icon_candidate if (entry_set is None or icon_candidate in entry_set) else ""

        kits.append(
            StickerKit(
                id=kit_id,
                name=name,
                label=label,
                material=material,
                rarity=rarity,
                finish_type=classify_finish_type(label, material),
                tournament_id=tournament_id,
                collection=_collection_name(tournament_id, material, english),
                icon=icon,
            )
        )
    kits.sort(key=lambda kit: (kit.label.lower(), kit.id))
    return kits


def search_stickers(
    kits: list[StickerKit],
    query: str = "",
    *,
    finish_type: str = "",
    collection: str = "",
    limit: int = 0,
) -> list[StickerKit]:
    """Fast case-insensitive multi-term substring and category search across weapon stickers."""
    terms = [t for t in query.lower().split() if t]
    ft_filter = finish_type.strip().lower()
    col_filter = collection.strip().lower()

    results: list[StickerKit] = []
    for kit in kits:
        if ft_filter and kit.finish_type.lower() != ft_filter:
            continue
        if col_filter and col_filter not in kit.collection.lower():
            continue
        if terms:
            lbl = kit.label.lower()
            nm = kit.name.lower()
            mt = kit.material.lower()
            col = kit.collection.lower()
            if not all(t in lbl or t in nm or t in mt or t in col for t in terms):
                continue
        results.append(kit)
        if limit > 0 and len(results) >= limit:
            break
    return results


def to_json(kits: list[StickerKit]) -> list[dict]:
    return [asdict(kit) for kit in kits]


def from_json(rows: list[dict]) -> list[StickerKit]:
    return [StickerKit(**row) for row in rows]


def load_or_build_catalogue(
    converter: Converter,
    package: Path,
    cache_file: Path,
    entries=None,
    items_game=None,
    english=None,
) -> list[StickerKit]:
    """Read weapon stickers from cache_file, or build from items_game.txt and cache."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == CATALOGUE_VERSION:
            return from_json(data["stickers"])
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
    kits = sticker_kits(parsed_items, parsed_english, paths)

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = proc.temp_name(cache_file)
    tmp.write_text(json.dumps({"version": CATALOGUE_VERSION, "stickers": to_json(kits)}), encoding="utf-8")
    proc.replace_file(tmp, cache_file)
    return kits


def _pair(value, default: tuple[float, float]) -> tuple[float, float]:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return (float(value[0]), float(value[1]))
        except (TypeError, ValueError):
            return default
    return default


@dataclass(frozen=True)
class StickerPlacement:
    """Shader-space placement resolved from a slot's anchor preset and CS2 deltas."""

    anchor: int  # anchor slot whose preset the sticker is relative to (-1 when none)
    offset: tuple[float, float]  # absolute shader UV offset
    scale: float  # shader inverse-size scale
    rotation_turns: float


def anchor_slot(defaults: BodyStickerDefaults | None, slot: int) -> int | None:
    """The slot whose preset anchors `slot`: its own, or the first valid preset.

    Weapons such as the M4A4 and AK-47 publish only four preset anchors (slots
    0-3). A fifth sticker (slot 4) is free-placed: CS2 anchors its offsets to
    the first slot's preset instead of having a default of its own.
    """
    if defaults is None:
        return None
    own = defaults.slots.get(slot)
    if own is not None and own.scale > 0.0:
        return slot
    candidates = sorted(
        index for index, entry in defaults.slots.items() if 0 <= index < MAX_SLOTS and entry.scale > 0.0
    )
    if candidates:
        return candidates[0]
    any_valid = sorted(index for index, entry in defaults.slots.items() if entry.scale > 0.0)
    return any_valid[0] if any_valid else None


def resolve_sticker_placement(
    defaults: BodyStickerDefaults | None,
    slot: int,
    *,
    offset: tuple[float, float] | None = None,
    scale: float | None = None,
    rotation_deg: float | None = None,
    scale_is_shader: bool = False,
    anchor: int | None = None,
    fallback_offset: tuple[float, float] = FALLBACK_OFFSET,
    fallback_scale: float = FALLBACK_SCALE,
) -> StickerPlacement:
    """Turn a sticker's CS2 placement values into absolute shader inputs.

    `offset` is a delta from the anchor preset (custom sticker placement),
    `rotation_deg` is added to the anchor's rotation and `scale` is a size
    multiplier (1.0 = preset size) unless `scale_is_shader` marks it as an
    explicit inverse-size shader scale from a legacy extended !gen code.
    `anchor` overrides the slot's own preset anchor when a code names it
    explicitly (G2, inspect data and cs2inspects `!gens` carry it per sticker).
    """
    anchor_idx = anchor_slot(defaults, slot)
    if anchor is not None and defaults is not None:
        named = defaults.slots.get(int(anchor))
        if named is not None and named.scale > 0.0:
            anchor_idx = int(anchor)
    anchor = anchor_idx
    if anchor is not None and defaults is not None:
        base = defaults.slots[anchor]
        base_offset = base.offset
        base_scale = base.scale
        base_rotation = base.rotation_turns
    else:
        anchor = -1
        base_offset = fallback_offset
        base_scale = fallback_scale
        base_rotation = 0.0
    dx, dy = offset if offset is not None else (0.0, 0.0)
    shader_offset = (float(base_offset[0]) + float(dx), float(base_offset[1]) + float(dy))
    try:
        requested = float(scale) if scale is not None else 0.0
    except (TypeError, ValueError):
        requested = 0.0
    if not math.isfinite(requested) or requested <= 0.0:
        shader_scale = float(base_scale)
    elif scale_is_shader:
        shader_scale = requested
    else:
        shader_scale = float(base_scale) / max(requested, 1e-3)
    try:
        delta_rotation = float(rotation_deg) if rotation_deg is not None else 0.0
    except (TypeError, ValueError):
        delta_rotation = 0.0
    rotation_turns = float(base_rotation) + (delta_rotation / 360.0 if math.isfinite(delta_rotation) else 0.0)
    return StickerPlacement(anchor=anchor, offset=shader_offset, scale=shader_scale, rotation_turns=rotation_turns)


def placement_to_gen_values(
    defaults: BodyStickerDefaults | None,
    slot: int,
    *,
    offset: tuple[float, float] | None = None,
    scale: float | None = None,
    rotation_deg: float | None = None,
    fallback_offset: tuple[float, float] = FALLBACK_OFFSET,
    fallback_scale: float = FALLBACK_SCALE,
) -> tuple[tuple[float, float] | None, float | None, float | None]:
    """Convert absolute shader inputs back to CS2 deltas for a !gen code."""
    anchor = anchor_slot(defaults, slot)
    if anchor is not None and defaults is not None:
        base = defaults.slots[anchor]
        base_offset = base.offset
        base_scale = base.scale
        base_rotation = base.rotation_turns
    else:
        base_offset = fallback_offset
        base_scale = fallback_scale
        base_rotation = 0.0
    delta = None
    if offset is not None:
        dx = float(offset[0]) - float(base_offset[0])
        dy = float(offset[1]) - float(base_offset[1])
        if abs(dx) > 1e-4 or abs(dy) > 1e-4:
            delta = (dx, dy)
    shader_scale = None
    if scale is not None:
        value = float(scale)
        if abs(value - float(base_scale)) > 1e-3:
            shader_scale = value
    delta_rotation = None
    if rotation_deg is not None:
        value = float(rotation_deg) - float(base_rotation) * 360.0
        if abs(value) > 1e-3:
            delta_rotation = value
    return delta, delta_rotation, shader_scale


def parse_body_vmat_slots(vmat_values: dict) -> BodyStickerDefaults:
    """Parse runtime sticker slot defaults (0..4) and weapon inputs mask from a body .vmat_c."""
    slots: dict[int, StickerSlotDefault] = {}
    for index in range(MAX_SLOTS):
        offset = _pair(vmat_values.get(f"g_vSticker{index}Offset"), (0.0, 0.0))
        scale_raw = vmat_values.get(f"g_vSticker{index}Scale", (0.0, 0.0))
        if isinstance(scale_raw, (list, tuple)) and scale_raw:
            try:
                scale = abs(float(scale_raw[0]))
            except (TypeError, ValueError):
                scale = 0.0
        else:
            try:
                scale = abs(float(scale_raw))
            except (TypeError, ValueError):
                scale = 0.0
        try:
            rotation = float(vmat_values.get(f"g_flSticker{index}Rotation", 0.0))
        except (TypeError, ValueError):
            rotation = 0.0
        slots[index] = StickerSlotDefault(
            index=index,
            offset=offset,
            scale=scale,
            rotation_turns=rotation,
        )
    weapon_inputs = str(vmat_values.get("g_tStickerWepInputs", "") or "")
    return BodyStickerDefaults(slots=slots, weapon_inputs=weapon_inputs)


def parse_sticker_markup(vmdl_data_text: str) -> dict[str, list[StickerSlotDefault]]:
    """Extract StickerMarkup per body kind ('current' / 'legacy') from a .vmdl_c DATA dump."""
    match = _KEYVALUE_TEXT_RE.search(vmdl_data_text)
    if not match:
        return {}
    inner = re.sub(r"<!--.*?-->", "", match.group(1), flags=re.S)
    start = inner.find("{")
    if start < 0:
        return {}
    try:
        parsed = finish_mod.parse_kv3(inner[start:])
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    entries = parsed.get("StickerMarkup")
    if not isinstance(entries, list):
        return {}

    grouped: dict[str, list[StickerSlotDefault]] = {"current": [], "legacy": []}
    for item in entries:
        if not isinstance(item, dict):
            continue
        mesh = str(item.get("Mesh", "")).lower()
        is_legacy = bool(item.get("LegacyModel")) or "legacy" in mesh
        kind = "legacy" if is_legacy else "current"
        try:
            index = int(item.get("Index", 0))
        except (TypeError, ValueError):
            index = 0
        offset = _pair(item.get("Offset"), (0.0, 0.0))
        try:
            scale = abs(float(item.get("Scale", 0.0)))
        except (TypeError, ValueError):
            scale = 0.0
        try:
            rotation = float(item.get("Rotation", 0.0))
        except (TypeError, ValueError):
            rotation = 0.0
        schema = str(item.get("SpecialIdentifier", "") or "").strip()
        deprecated = bool(item.get("Deprecated", False))
        grouped[kind].append(
            StickerSlotDefault(
                index=index,
                offset=offset,
                scale=scale,
                rotation_turns=rotation,
                schema=schema,
                deprecated=deprecated,
            )
        )
    return {k: v for k, v in grouped.items() if v}


def merge_body_slots(
    vmat_defaults: BodyStickerDefaults,
    markup_slots: list[StickerSlotDefault] | None,
) -> BodyStickerDefaults:
    """Merge StickerMarkup from the weapon .vmdl_c onto runtime .vmat slot defaults.

    Runtime offsets/scales/rotations come from the active body .vmat_c when it
    populates a slot (`scale > 0`), with SpecialIdentifier schemas matched from
    non-deprecated markup entries. Slots left at `scale == 0` in the .vmat_c
    (such as slot 4 on USP-S / M4A1-S suppressors, G3SG1, R8 Revolver, MP5-SD,
    and legacy models' non-deprecated index 4 like AWP) plus higher markup
    indices (5..7 on legacy models) are populated from StickerMarkup so fifth
    stickers resolve to their real anchor instead of collapsing onto slot 0.
    """
    if not markup_slots:
        return vmat_defaults

    non_deprecated = [m for m in markup_slots if not m.deprecated and m.scale > 0.0]
    current_entries = [m for m in non_deprecated if m.schema]
    by_index = {m.index: m for m in current_entries}
    markup_by_index: dict[int, StickerSlotDefault] = {}
    for entry in markup_slots:
        if entry.scale <= 0.0:
            continue
        prev = markup_by_index.get(entry.index)
        if prev is None or (prev.deprecated and not entry.deprecated):
            markup_by_index[entry.index] = entry

    merged: dict[int, StickerSlotDefault] = {}
    used_schemas: set[str] = set()
    for idx, slot in vmat_defaults.slots.items():
        if slot.scale <= 0.0:
            fill = markup_by_index.get(idx)
            if fill is not None:
                merged[idx] = StickerSlotDefault(
                    index=idx,
                    offset=fill.offset,
                    scale=fill.scale,
                    rotation_turns=fill.rotation_turns,
                    schema=fill.schema,
                    deprecated=False,
                )
                if fill.schema:
                    used_schemas.add(fill.schema)
            else:
                merged[idx] = slot
            continue
        chosen_schema = ""
        direct = by_index.get(idx)
        if direct is not None:
            dx = direct.offset[0] - slot.offset[0]
            dy = direct.offset[1] - slot.offset[1]
            if math.hypot(dx, dy) < 0.02:
                chosen_schema = direct.schema
        if not chosen_schema and current_entries:
            best = min(
                (m for m in current_entries if m.schema not in used_schemas),
                key=lambda m: math.hypot(m.offset[0] - slot.offset[0], m.offset[1] - slot.offset[1]),
                default=None,
            )
            if best is not None and math.hypot(best.offset[0] - slot.offset[0], best.offset[1] - slot.offset[1]) < 0.03:
                chosen_schema = best.schema
        if chosen_schema:
            used_schemas.add(chosen_schema)
        merged[idx] = StickerSlotDefault(
            index=slot.index,
            offset=slot.offset,
            scale=slot.scale,
            rotation_turns=slot.rotation_turns,
            schema=chosen_schema,
            deprecated=False,
        )

    for entry in non_deprecated:
        if entry.index >= MAX_SLOTS and entry.index not in merged:
            merged[entry.index] = StickerSlotDefault(
                index=entry.index,
                offset=entry.offset,
                scale=entry.scale,
                rotation_turns=entry.rotation_turns,
                schema=entry.schema,
                deprecated=False,
            )

    return BodyStickerDefaults(slots=merged, weapon_inputs=vmat_defaults.weapon_inputs)


def remap_stickers_for_body(
    applied: list[AppliedSticker],
    new_defaults: BodyStickerDefaults,
) -> list[AppliedSticker]:
    """Remap applied stickers when switching bodies (legacy <-> HD), preserving schema mapping."""
    schema_to_slot: dict[str, int] = {}
    for idx in sorted(new_defaults.slots):
        if not (0 <= idx < MAX_SLOTS):
            continue
        slot = new_defaults.slots[idx]
        if slot.schema and slot.scale > 0.0 and slot.schema not in schema_to_slot:
            schema_to_slot[slot.schema] = idx
    remapped: list[AppliedSticker] = []
    used_slots: set[int] = set()
    for item in applied:
        target_slot = item.slot
        if item.schema and item.schema in schema_to_slot:
            candidate = schema_to_slot[item.schema]
            if candidate not in used_slots:
                target_slot = candidate
        used_slots.add(target_slot)
        new_schema = item.schema or (
            new_defaults.slots[target_slot].schema if target_slot in new_defaults.slots else ""
        )
        remapped.append(
            AppliedSticker(
                slot=target_slot,
                material=item.material,
                kit_name=item.kit_name,
                label=item.label,
                schema=new_schema,
                wear=item.wear,
                offset=item.offset,
                scale=item.scale,
                rotation_deg=item.rotation_deg,
            )
        )
    remapped.sort(key=lambda s: s.slot)
    return remapped


def _sticker_flag(values: dict, name: str, default: bool = False) -> bool:
    value = values.get(name)
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "off", "no")
    try:
        return bool(float(value))
    except (TypeError, ValueError):
        return default


def _sticker_number(values: dict, name: str, default: float) -> float:
    value = values.get(name, default)
    if isinstance(value, (list, tuple)):
        value = value[0] if value else default
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def srgb_to_linear(value: float) -> float:
    """The sRGB-to-linear transfer function the VFX `SrgbGammaToLinear` expression applies."""
    v = min(max(float(value), 0.0), 1.0)
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def linear_color(rgb) -> tuple[float, float, float]:
    """A sticker material's sRGB color tint as the linear RGB the shader actually receives."""
    values = list(rgb)[:3]
    while len(values) < 3:
        values.append(1.0)
    return tuple(srgb_to_linear(channel) for channel in values)


def luma(rgb) -> float:
    """Rec. 709 luma in Valve's sticker shader weights."""
    return sum(channel * weight for channel, weight in zip(rgb, LUMA))


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _smoothstep(edge0: float, edge1: float, value: float) -> float:
    if edge0 == edge1:
        return 0.0
    t = _clamp((value - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _mix(a, b, factor: float):
    if isinstance(a, (tuple, list)):
        return tuple(x + (y - x) * factor for x, y in zip(a, b))
    return a + (b - a) * factor


def _scale(rgb, factor: float) -> tuple[float, float, float]:
    return tuple(channel * factor for channel in rgb)


def _fit_terms(work, base_x: float, levels, dark_luma: float, maximum: float, boost: float):
    """Shared tail of CS2's Automatic PBR Color Fitting given the pre-tinted work color."""
    raw = tuple(max(0.0003, channel) for channel in work)
    length = math.sqrt(sum(channel * channel for channel in raw)) or 1.0
    direction = tuple(channel / length * 1.06 for channel in raw)
    l_dir = luma(direction) or 1.0
    term1 = tuple(channel * base_x * BASE_GAIN / l_dir for channel in direction)
    exponent = _clamp((max(maximum, 0.0) * boost) ** levels[1], 0.0, 1.0)
    term2 = tuple(channel * _mix(levels[0], levels[2], exponent) for channel in direction)
    fit = tuple(max(a, b) for a, b in zip(term1, term2))
    extra = tuple(min(levels[2], channel + dark_luma) for channel in fit)
    boost_weight = max(0.0, boost - 1.0) / COLOR_BOOST_FACTOR
    inner = _mix(fit, extra, boost_weight)
    weight = _smoothstep(0.0003, base_x, dark_luma) ** 0.5
    return _mix((base_x, base_x, base_x), inner, weight)


def pbr_fit_color(
    albedo,
    *,
    metallic: float = 0.0,
    tint=(1.0, 1.0, 1.0),
    tint_saturate: float = 0.0,
    color_boost: float = 1.0,
    legacy: bool = False,
    automatic: bool = True,
) -> tuple[float, float, float]:
    """Reference port of CS2's Automatic PBR Color Fitting (csgo_weapon_sticker.vfx).

    `albedo` is the linear RGB read from the sticker texture, `tint` is already
    linear (apply `linear_color` to the VFX's sRGB tint), `tint_saturate` is the
    VFX-evaluated `1 - g_flTintSaturateSticker0`, and `metallic` is the sticker's
    metallic factor (1 for foil/gold, 0.5 * glitter coverage for glitter).
    """
    rgb = tuple(max(0.0, float(channel)) for channel in list(albedo)[:3])
    while len(rgb) < 3:
        rgb = rgb + (0.0,)
    m = _clamp(float(metallic), 0.0, 1.0)
    boost = max(float(color_boost), 0.0)
    if not automatic:
        if m <= 0.0 and not legacy:
            return rgb
        gray = (luma(rgb),) * 3
        sat = _clamp(float(tint_saturate), 0.0, 1.0)
        result = tuple((a + (b - a) * sat) * t for a, b, t in zip(rgb, gray, list(tint)[:3]))
        if legacy:
            result = _scale(result, boost)
        return result
    tint_lin = tuple(1.0 + (float(t) - 1.0) * m for t in list(tint)[:3])
    sat = _clamp(float(tint_saturate), 0.0, 1.0) * m
    if legacy:
        gray = (luma(rgb),) * 3
        mixed = tuple(a + (b - a) * sat for a, b in zip(rgb, gray))
        work = tuple(_clamp(c * t, 0.0, 1.0) for c, t in zip(mixed, tint_lin))
        source = work
    else:
        work = tuple(t * (c * (1.0 - sat) + sat) for c, t in zip(rgb, tint_lin))
        source = rgb
    dark_luma = luma(tuple(_clamp(channel * boost, 0.0, 1.0) for channel in source))
    maximum = max(source)
    dark_mix = 1.0 - _smoothstep(0.0156, 0.55, dark_luma)
    metal_levels = _mix(METALLIC_ALBEDO_LEVELS, DARK_METALLIC_ALBEDO_LEVELS, dark_mix)
    levels = _mix(ALBEDO_LEVELS, metal_levels, m)
    base_x = _mix(ALBEDO_LEVELS[0], DARK_METALLIC_ALBEDO_LEVELS[0], m)
    return _fit_terms(work, base_x, levels, dark_luma, maximum, boost)


def holo_fit_color(spectrum, *, sfx_boost: float = 1.0) -> tuple[float, float, float]:
    """Reference port of CS2's holographic spectrum albedo fit (g_vHoloAlbedoLevels)."""
    rgb = tuple(max(0.0, float(channel)) for channel in list(spectrum)[:3])
    while len(rgb) < 3:
        rgb = rgb + (0.0,)
    boost = max(float(sfx_boost), 0.0)
    luma_value = luma(tuple(_clamp(channel * boost, 0.0, 1.0) for channel in rgb))
    raw = tuple(max(0.0003, channel) for channel in rgb)
    length = math.sqrt(sum(channel * channel for channel in raw)) or 1.0
    direction = tuple(channel / length * 1.06 for channel in raw)
    l_dir = luma(direction) or 1.0
    levels = HOLO_ALBEDO_LEVELS
    term1 = tuple(channel * levels[0] * BASE_GAIN / l_dir for channel in direction)
    exponent = _clamp((max(rgb) * boost) ** levels[1], 0.0, 1.0)
    term2 = tuple(channel * _mix(levels[0], levels[2], exponent) for channel in direction)
    fit = tuple(max(a, b) for a, b in zip(term1, term2))
    extra = tuple(min(levels[2], channel + luma_value * boost) for channel in fit)
    inner = _mix(fit, extra, max(0.0, boost - 1.0) / COLOR_BOOST_FACTOR)
    weight = _smoothstep(0.0003, levels[0], luma_value) ** 0.5
    return _mix((levels[0],) * 3, inner, weight)


def sticker_finish_kind(spec: dict) -> str:
    """The sticker kind a parsed material behaves as.

    The game stores no dedicated lenticular switch: every lenticular sticker is
    a holographic one whose material path (or catalogue label) names it. Gold
    and foil both use the metallic path; the label tells them apart.
    """
    if spec.get("is_gold"):
        return "Gold"
    if spec.get("is_glitter"):
        return "Glitter"
    if spec.get("is_lenticular"):
        return "Lenticular"
    if spec.get("is_holo"):
        return "Holo"
    if spec.get("is_metallic"):
        return "Foil"
    return "Paper"


def sticker_material_spec(vmat_values: dict, material: str = "", label: str = "") -> dict:
    """Normalize a sticker .vmat_c value dict into explicit texture paths, flags, and scalars.

    `material` and `label` are the sticker's catalogue paths, used only for the
    lenticular and gold kinds, which the material itself does not flag.
    """
    tint = vmat_values.get("g_vColorTintSticker0", (1.0, 1.0, 1.0))
    if not isinstance(tint, (list, tuple)) or len(tint) < 3:
        tint = (1.0, 1.0, 1.0)
    wear_bias = _pair(vmat_values.get("g_vWearBiasSticker0"), (1.0, 1.0))
    low_material = material.lower()
    low_label = label.lower()
    is_glitter = _sticker_flag(vmat_values, "g_bGlitterSticker0")
    is_holo = _sticker_flag(vmat_values, "g_bHolographicSticker0")
    is_metallic = _sticker_flag(vmat_values, "g_bMetallicSticker0")
    is_lenticular = "lenticular" in low_material or "(lenticular)" in low_label
    is_gold = (not is_lenticular) and ("(gold)" in low_label or low_material.endswith("_gold"))
    return {
        "albedo": str(vmat_values.get("g_tSticker0", "")),
        "normal_roughness": str(vmat_values.get("g_tNormalRoughnessSticker0") or DEFAULT_NORMAL_ROUGHNESS),
        "sfx_mask": str(vmat_values.get("g_tSfxMaskSticker0") or DEFAULT_HOLO_MASK),
        "holo_spectrum": str(vmat_values.get("g_tHoloSpectrumSticker0") or DEFAULT_HOLO_SPECTRUM),
        "glitter_normal": str(vmat_values.get("g_tGlitterNormalSticker0") or DEFAULT_GLITTER_NORMAL),
        "is_metallic": is_metallic,
        "is_holo": is_holo,
        "is_glitter": is_glitter,
        "is_lenticular": is_lenticular,
        "is_gold": is_gold,
        "paper_backing": _sticker_flag(vmat_values, "g_bPaperBackingSticker0"),
        "preserve_roughness": _sticker_flag(vmat_values, "g_bPreserveRoughnessSticker0"),
        "clamp_spectrum_v": _sticker_flag(vmat_values, "g_bClampSpectrumVSticker0", True),
        "automatic_pbr": _sticker_flag(vmat_values, "g_bAutomaticPBRColorFittingSticker0"),
        "legacy_tint_multiply": _sticker_flag(vmat_values, "g_bLegacyTintMultiplySticker0"),
        "foil_uses_glitter_mask": _sticker_flag(vmat_values, "g_bFoilUsingGlitterMaskSticker0"),
        "self_illum": _sticker_flag(vmat_values, "g_bSelfIllumSticker0"),
        # The VFX evaluates Expression(SrgbGammaToLinear(this)) on the material's sRGB tint.
        "color_tint": linear_color((tint[0], tint[1], tint[2])),
        "color_boost": min(max(_sticker_number(vmat_values, "g_flColorBoostSticker0", 1.0), COLOR_BOOST_MIN), COLOR_BOOST_MAX),
        "sfx_color_boost": min(max(_sticker_number(vmat_values, "g_flSfxColorBoostSticker0", 1.0), SFX_BOOST_MIN), SFX_BOOST_MAX),
        # The VFX evaluates Expression(1 - this) on g_flTintSaturateSticker0.
        "tint_saturate": 1.0 - min(max(_sticker_number(vmat_values, "g_flTintSaturateSticker0", 1.0), 0.0), 1.0),
        "glitter_scale": min(max(_sticker_number(vmat_values, "g_flGlitterScaleSticker0", 1.0), GLITTER_SCALE_MIN), GLITTER_SCALE_MAX),
        "wear_bias": wear_bias,
        "wear_scratches": float(vmat_values.get("g_fWearScratchesSticker0", 1.0)),
    }


def serialize_applied(applied: list[AppliedSticker]) -> str:
    rows = []
    for item in sorted(applied, key=lambda s: s.slot):
        row = {
            "slot": int(item.slot),
            "material": item.material,
            "kit_name": item.kit_name,
            "label": item.label,
            "schema": item.schema,
            "wear": round(float(item.wear), 4),
        }
        if item.offset is not None:
            row["offset"] = [round(float(item.offset[0]), 5), round(float(item.offset[1]), 5)]
        if item.scale is not None:
            row["scale"] = round(float(item.scale), 4)
        if item.rotation_deg is not None:
            row["rotation_deg"] = round(float(item.rotation_deg), 3)
        rows.append(row)
    return json.dumps(rows)


def deserialize_applied(raw: str) -> list[AppliedSticker]:
    if not raw:
        return []
    try:
        rows = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    out: list[AppliedSticker] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("material"):
            continue
        try:
            slot = int(row["slot"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (0 <= slot < MAX_SLOTS):
            continue
        off_raw = row.get("offset")
        offset = (float(off_raw[0]), float(off_raw[1])) if isinstance(off_raw, (list, tuple)) and len(off_raw) >= 2 else None
        scale = float(row["scale"]) if row.get("scale") is not None else None
        rot = float(row["rotation_deg"]) if row.get("rotation_deg") is not None else None
        out.append(
            AppliedSticker(
                slot=slot,
                material=str(row["material"]),
                kit_name=str(row.get("kit_name", "")),
                label=str(row.get("label", "")),
                schema=str(row.get("schema", "")),
                wear=float(row.get("wear", 0.0)),
                offset=offset,
                scale=scale,
                rotation_deg=rot,
            )
        )
    out.sort(key=lambda s: s.slot)
    return out


def _markup_cache_path(folder: Path, model_path: str) -> Path:
    digest = hashlib.sha1(model_path.encode("utf-8")).hexdigest()[:16]
    return folder / f"{digest}.json"


def read_markup_cache(folder: Path, model_path: str) -> dict[str, list[StickerSlotDefault]] | None:
    try:
        data = json.loads(_markup_cache_path(folder, model_path).read_text(encoding="utf-8"))
        if data.get("version") != MARKUP_VERSION or data.get("path") != model_path:
            return None
        out: dict[str, list[StickerSlotDefault]] = {}
        for kind, rows in data.get("markup", {}).items():
            out[kind] = [
                StickerSlotDefault(
                    index=int(r["index"]),
                    offset=(float(r["offset"][0]), float(r["offset"][1])),
                    scale=float(r["scale"]),
                    rotation_turns=float(r["rotation_turns"]),
                    schema=str(r.get("schema", "")),
                    deprecated=bool(r.get("deprecated", False)),
                )
                for r in rows
            ]
        return out
    except (OSError, ValueError, KeyError, TypeError):
        return None


def store_markup_cache(folder: Path, model_path: str, markup: dict[str, list[StickerSlotDefault]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    target = _markup_cache_path(folder, model_path)
    payload = {
        "version": MARKUP_VERSION,
        "path": model_path,
        "markup": {kind: [asdict(s) for s in slots] for kind, slots in markup.items()},
    }
    tmp = proc.temp_name(target)
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    proc.replace_file(tmp, target)
