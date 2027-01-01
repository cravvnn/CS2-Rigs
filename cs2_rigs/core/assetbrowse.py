"""Pure-Python Asset Showcase & Loadout Browser model, econ icon indexer, layout, and hit testing.

Zero Blender or NumPy imports (`bpy`/`bmesh`/`mathutils`/`numpy` are never imported here);
cs2_rigs/asset_browser.py draws what this module computes.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from . import uitheme as ut

# --------------------------------------------------------------------------- #
# Tabs & Categories
# --------------------------------------------------------------------------- #

TAB_LOADOUT = "loadout"
TAB_AGENTS = "agents"
TAB_WEAPONS = "weapons"
TAB_GLOVES = "gloves"
TAB_STICKERS = "stickers"
TAB_CHARMS = "charms"

TABS: tuple[str, ...] = (
    TAB_AGENTS,
    TAB_WEAPONS,
    TAB_GLOVES,
    TAB_STICKERS,
    TAB_CHARMS,
    TAB_LOADOUT,
)


def default_initial_tab(has_rig: bool) -> tuple[str, bool]:
    """Return `(initial_tab, skins_mode)` when opening Assets without an explicit tab.

    Opens Agents when no rig is in the scene, or Weapons (with Skins enabled) once
    an agent or first-person rig is already loaded.
    """
    return (TAB_WEAPONS, True) if has_rig else (TAB_AGENTS, False)


_SLOT_TARGET_TABS: dict[str, str] = {
    "agent": TAB_AGENTS,
    "gloves": TAB_GLOVES,
    "held": TAB_WEAPONS,
    "holster_primary": TAB_WEAPONS,
    "holster_pistol": TAB_WEAPONS,
    "holster_knife": TAB_WEAPONS,
}

_SLOT_PLACEHOLDER_TAGS: dict[str, str] = {
    "agent": "AGENT",
    "gloves": "GLOVES",
    "held": "HELD",
    "holster_primary": "BACK",
    "holster_pistol": "HIP",
    "holster_knife": "BELT",
    "gear": "GEAR",
}

_RARITY_BADGE_MAP: dict[str, str] = {
    "immortal": "CONTRABAND",
    "contraband": "CONTRABAND",
    "ancient": "COVERT",
    "covert": "COVERT",
    "extraordinary": "COVERT",
    "legendary": "CLASSIFIED",
    "classified": "CLASSIFIED",
    "mythical": "RESTRICTED",
    "restricted": "RESTRICTED",
    "rare": "MIL-SPEC",
    "mil-spec": "MIL-SPEC",
    "uncommon": "INDUSTRIAL",
    "common": "CONSUMER",
    "unusual": "KNIFE",
}

_WEAPON_CAT_BADGES: dict[str, str] = {
    "rifles": "RIFLE",
    "pistols": "PISTOL",
    "smgs": "SMG",
    "snipers": "SNIPER",
    "shotguns": "SHOTGUN",
    "heavy": "HEAVY",
    "knives": "KNIFE",
    "gear": "GEAR",
}


def split_card_title(title: str, fallback_eyebrow: str = "") -> tuple[str, str]:
    """Split `'AK-47 | Bloodsport'` into `('AK-47', 'Bloodsport')` for editorial card typography."""
    text = str(title or "").strip()
    if " | " in text:
        head, tail = text.split(" | ", 1)
        head, tail = head.strip(), tail.strip()
        if head and tail:
            return (head, tail)
    return (str(fallback_eyebrow or "").strip(), text)


def item_badge(item: AssetItem) -> str:
    """Short uppercase type/rarity pill label for the top-right corner of a showcase card."""
    pl = item.payload if isinstance(item.payload, dict) else {}
    kind = str(pl.get("kind") or "").lower()
    if item.tab == TAB_AGENTS:
        return item.side.upper() if item.side else "AGENT"
    if kind == "glove" or item.tab == TAB_GLOVES:
        return "GLOVES"
    if kind == "charm" or item.tab == TAB_CHARMS:
        rar = _RARITY_BADGE_MAP.get(str(pl.get("rarity") or "").strip().lower(), "")
        return rar or "CHARM"
    if kind == "sticker" or item.tab == TAB_STICKERS:
        ft = str(pl.get("finish_type") or "").strip().upper()
        return ft if ft and ft != "PAPER" else "STICKER"
    if kind == "skin":
        if item.category == "knives":
            return "KNIFE"
        rar = str(pl.get("rarity") or "").strip().lower()
        return _RARITY_BADGE_MAP.get(rar, rar.upper() if rar else "SKIN")
    if kind == "weapon" or item.tab == TAB_WEAPONS:
        return _WEAPON_CAT_BADGES.get(item.category, "WEAPON")
    return ""


def is_item_equipped(item: AssetItem, slots: Iterable[LoadoutSlot]) -> bool:
    """True when `item` matches an active equipped slot on the current agent loadout."""
    pl = item.payload if isinstance(item.payload, dict) else {}
    kind = str(pl.get("kind") or "").lower()
    for sl in slots:
        if not sl.occupied:
            continue
        if item.tab == TAB_AGENTS and sl.slot_id == "agent":
            if sl.item_key and sl.item_key == item.key:
                return True
        elif (kind == "glove" or item.tab == TAB_GLOVES) and sl.slot_id == "gloves":
            if sl.item_key and sl.item_key == item.key:
                return True
        elif kind == "skin" and sl.slot_id in ("held", "holster_primary", "holster_pistol", "holster_knife"):
            wkey = str(pl.get("weapon_key") or "")
            klabel = str(pl.get("kit_label") or "").strip().lower()
            if wkey and sl.item_key == wkey and klabel and klabel in sl.subtitle.lower():
                return True
        elif kind == "weapon" and sl.slot_id in ("held", "holster_primary", "holster_pistol", "holster_knife"):
            wkey = str(pl.get("weapon_key") or item.key)
            if wkey and sl.item_key == wkey:
                return True
    return False


def dock_slot_short_title(slot: LoadoutSlot) -> str:
    """Concise 1-2 word caption beneath a compact Loadout Dock tile."""
    if not slot.occupied:
        return _SLOT_PLACEHOLDER_TAGS.get(slot.slot_id, "Slot").title()
    if slot.slot_id == "agent":
        return slot.title.split("|", 1)[0].strip()
    if slot.slot_id == "gloves":
        return slot.title.strip()
    if slot.slot_id in ("held", "holster_primary", "holster_pistol", "holster_knife"):
        sub = slot.subtitle.split("·", 1)[0].strip()
        if sub and sub.lower() not in ("stock finish", "in hands") and not sub.lower().startswith("holstered"):
            return sub
        return slot.title.strip()
    return slot.title.split("(", 1)[0].strip() or slot.label.title()


def slot_target_tab(slot_id: str) -> str:
    """Return the browse tab to jump into when clicking an empty Loadout slot."""
    return _SLOT_TARGET_TABS.get(str(slot_id or "").strip().lower(), "")


def slot_placeholder_tag(slot_id: str) -> str:
    """Short muted badge displayed inside an unoccupied Loadout slot thumbnail."""
    return _SLOT_PLACEHOLDER_TAGS.get(str(slot_id or "").strip().lower(), "SLOT")

TAB_LABELS: dict[str, str] = {
    TAB_LOADOUT: "Loadout",
    TAB_AGENTS: "Agents",
    TAB_WEAPONS: "Weapons",
    TAB_GLOVES: "Gloves",
    TAB_STICKERS: "Stickers",
    TAB_CHARMS: "Charms",
}

ALL_CATEGORY = "all"
SCROLLBAR_GRAB = 12.0

AGENT_CATEGORIES: tuple[tuple[str, str], ...] = (
    (ALL_CATEGORY, "All Agents"),
    ("ct", "Counter-Terrorists"),
    ("t", "Terrorists"),
)

WEAPON_KIND_TO_CATEGORY: dict[str, str] = {
    "rif": "rifles",
    "pist": "pistols",
    "smg": "smgs",
    "snip": "snipers",
    "shot": "shotguns",
    "mach": "heavy",
    "knife": "knives",
    "other": "gear",
}

WEAPON_CATEGORIES: tuple[tuple[str, str], ...] = (
    (ALL_CATEGORY, "All Weapons"),
    ("rifles", "Rifles"),
    ("pistols", "Pistols"),
    ("smgs", "SMGs"),
    ("snipers", "Snipers"),
    ("shotguns", "Shotguns"),
    ("heavy", "Machine Guns"),
    ("knives", "Knives"),
    ("gear", "Grenades & Gear"),
)

GLOVE_FAMILIES: dict[str, str] = {
    "sporty_gloves": "Sport Gloves",
    "specialist_gloves": "Specialist Gloves",
    "slick_gloves": "Driver Gloves",
    "motorcycle_gloves": "Moto Gloves",
    "leather_handwraps": "Hand Wraps",
    "studded_bloodhound_gloves": "Bloodhound Gloves",
    "studded_hydra_gloves": "Hydra Gloves",
    "studded_brokenfang_gloves": "Broken Fang Gloves",
}

GLOVE_CATEGORIES: tuple[tuple[str, str], ...] = (
    (ALL_CATEGORY, "All Gloves"),
    ("sporty_gloves", "Sport Gloves"),
    ("specialist_gloves", "Specialist Gloves"),
    ("slick_gloves", "Driver Gloves"),
    ("motorcycle_gloves", "Moto Gloves"),
    ("leather_handwraps", "Hand Wraps"),
    ("studded_bloodhound_gloves", "Bloodhound Gloves"),
    ("studded_hydra_gloves", "Hydra Gloves"),
    ("studded_brokenfang_gloves", "Broken Fang Gloves"),
)

STICKER_CATEGORIES: tuple[tuple[str, str], ...] = (
    (ALL_CATEGORY, "All Stickers"),
    ("paper", "Paper"),
    ("holo", "Holo"),
    ("foil", "Foil"),
    ("glitter", "Glitter"),
    ("gold", "Gold"),
    ("lenticular", "Lenticular"),
)

LOADOUT_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("active", "Active Loadout"),
    ("presets", "Saved Presets"),
)

# Catalogue weapon key -> items_game weapon item name used in VPK econ icon paths.
WEAPON_ITEM_ALIASES: dict[str, str] = {
    "glock18": "weapon_glock",
    "m4a4": "weapon_m4a1",
    "incendiarygrenade": "weapon_incgrenade",
    "knife_bayonet": "weapon_bayonet",
    "knife_m9": "weapon_knife_m9_bayonet",
    "knife_bowie": "weapon_knife_survival_bowie",
    "knife_navaja": "weapon_knife_gypsy_jackknife",
    "knife_talon": "weapon_knife_widowmaker",
    "knife_default_ct": "weapon_knife",
    "knife_default_t": "weapon_knife_t",
}

_ITEM_TO_WEAPON_KEY: dict[str, str] = {v: k for k, v in WEAPON_ITEM_ALIASES.items()}

# Rarity accents matching CS2 inventory tier colours (sRGB 0..1).
RARITY_RGB: dict[str, tuple[float, float, float]] = {
    "default": (0.58, 0.64, 0.72),
    "common": (0.69, 0.76, 0.85),
    "uncommon": (0.37, 0.60, 0.85),
    "rare": (0.29, 0.41, 1.00),
    "mythical": (0.53, 0.28, 1.00),
    "legendary": (0.83, 0.17, 0.90),
    "ancient": (0.92, 0.29, 0.29),
    "immortal": (0.89, 0.68, 0.22),
    "unusual": (0.92, 0.74, 0.24),
    "extraordinary": (0.92, 0.29, 0.29),
}

CT_RGB: tuple[float, float, float] = (0.43, 0.55, 0.80)
T_RGB: tuple[float, float, float] = (0.87, 0.61, 0.21)
DEFAULT_ACCENT_RGB: tuple[float, float, float] = (0.43, 0.55, 0.80)

ECON_PREFIX = "panorama/images/econ/"
ECON_CHARS_PREFIX = "panorama/images/econ/characters/"
ECON_WEAPONS_PREFIX = "panorama/images/econ/weapons/base_weapons/"
ECON_GENERATED_PREFIX = "panorama/images/econ/default_generated/"
ECON_STICKERS_PREFIX = "panorama/images/econ/stickers/"
ECON_KEYCHAINS_PREFIX = "panorama/images/econ/keychains/"
ECON_SUFFIX = "_png.vtex_c"

LOADOUT_SLOT_ORDER: tuple[str, ...] = (
    "agent",
    "gloves",
    "held",
    "holster_primary",
    "holster_pistol",
    "holster_knife",
    "gear",
)


def weapon_item_name(key: str) -> str:
    """Convert a catalogue weapon key (e.g. 'm4a4', 'knife_m9') to its items_game name."""
    low = str(key or "").strip().lower()
    if not low:
        return ""
    if low.startswith("weapon_"):
        return low
    if low in WEAPON_ITEM_ALIASES:
        return WEAPON_ITEM_ALIASES[low]
    return f"weapon_{low}"


def weapon_key_from_item(item_name: str) -> str:
    """Convert an items_game weapon name (e.g. 'weapon_m4a1') to its catalogue weapon key."""
    low = str(item_name or "").strip().lower()
    if not low:
        return ""
    if low in _ITEM_TO_WEAPON_KEY:
        return _ITEM_TO_WEAPON_KEY[low]
    if low.startswith("weapon_"):
        return low[len("weapon_") :]
    return low


def rarity_rgb(rarity: str, *, fallback: tuple[float, float, float] = DEFAULT_ACCENT_RGB) -> tuple[float, float, float]:
    """Map a CS2 rarity token to an sRGB accent colour."""
    low = str(rarity or "").strip().lower()
    if low in RARITY_RGB:
        return RARITY_RGB[low]
    for token, rgb in RARITY_RGB.items():
        if token in low:
            return rgb
    return fallback


def econ_icon_key(vtex_path: str) -> str:
    """Deterministic 16-char SHA1 cache key for a VPK econ `.vtex_c` path."""
    norm = str(vtex_path or "").replace("\\", "/").strip().lstrip("/").lower()
    if not norm:
        return ""
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def econ_icon_filename(vtex_path: str) -> str:
    """Deterministic `<sha1[:16]>.png` filename for a cached econ icon."""
    key = econ_icon_key(vtex_path)
    return f"{key}.png" if key else ""


def natural_holster_slot(weapon_key: str, kind: str = "") -> str:
    """Best holster slot ('primary', 'pistol', or 'knife') for a weapon key/kind."""
    low_key = str(weapon_key or "").strip().lower()
    low_kind = str(kind or "").strip().lower()
    if low_kind == "knife" or low_key.startswith("knife_"):
        return "knife"
    if low_kind == "pist" or low_key in {
        "glock18",
        "hkp2000",
        "usp_silencer",
        "p250",
        "fiveseven",
        "tec9",
        "cz75a",
        "deagle",
        "revolver",
        "elite",
        "taser",
    }:
        return "pistol"
    return "primary"


# --------------------------------------------------------------------------- #
# Econ Icon Index
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class EconIconIndex:
    """O(1) lookup tables mapping CS2 catalogue items to real `pak01_dir.vpk` econ `.vtex_c` icons."""

    agents: dict[str, str] = field(default_factory=dict)
    agent_factions: dict[str, str] = field(default_factory=dict)
    weapons: dict[str, str] = field(default_factory=dict)
    generated: dict[str, str] = field(default_factory=dict)
    stickers: dict[str, str] = field(default_factory=dict)
    sticker_stems: dict[str, str] = field(default_factory=dict)
    charms_by_icon: dict[str, str] = field(default_factory=dict)
    charms_by_name: dict[str, str] = field(default_factory=dict)
    all_paths: dict[str, str] = field(default_factory=dict)

    def agent_icon(self, agent_key: str, faction: str = "") -> str:
        """Resolve an agent key like `ctm_sas/ctm_sas_variantf` to its econ icon `.vtex_c`."""
        raw = str(agent_key or "").replace("\\", "/").strip().lower()
        if not raw:
            return ""
        leaf = raw.rsplit("/", 1)[-1]
        fac = str(faction or (raw.split("/", 1)[0] if "/" in raw else "")).strip().lower()
        found = self.agents.get(leaf)
        if found:
            return found
        if fac:
            found = self.agents.get(fac) or self.agent_factions.get(fac)
            if found:
                return found
        # Last-resort prefix match within the same side (ctm_* / tm_*).
        if leaf.startswith("ctm_"):
            return self.agents.get("ct_map_based", "")
        if leaf.startswith("tm_"):
            return self.agents.get("t_map_based", "")
        return ""

    def weapon_icon(self, weapon_key: str) -> str:
        """Resolve a weapon catalogue key (`ak47`, `m4a4`, `knife_m9`, ...) to its base weapon econ icon."""
        low = str(weapon_key or "").strip().lower()
        if not low:
            return ""
        found = self.weapons.get(low)
        if found:
            return found
        item = weapon_item_name(low)
        if item in self.weapons:
            return self.weapons[item]
        stripped = weapon_key_from_item(low)
        return self.weapons.get(stripped, "")

    def skin_icon(self, weapon_key_or_item: str, paint_name: str) -> str:
        """Resolve `(weapon_key_or_item, paint_name)` to its painted `default_generated` econ icon."""
        paint = str(paint_name or "").strip().lower()
        if not paint:
            return self.weapon_icon(weapon_key_or_item)
        item = weapon_item_name(weapon_key_or_item)
        if item:
            found = self.generated.get(f"{item}_{paint}")
            if found:
                return found
        raw = str(weapon_key_or_item or "").strip().lower()
        if raw and raw != item:
            found = self.generated.get(f"{raw}_{paint}")
            if found:
                return found
        return ""

    def glove_icon(self, glove_item: str, paint_name: str) -> str:
        """Resolve `(glove_item, paint_name)` to its `default_generated` glove econ icon."""
        item = str(glove_item or "").strip().lower()
        paint = str(paint_name or "").strip().lower()
        if item and paint:
            found = self.generated.get(f"{item}_{paint}")
            if found:
                return found
        return ""

    def sticker_icon(self, material: str, icon_hint: str = "") -> str:
        """Resolve a sticker's material path (e.g. `stickers2/crown_foil`) to its econ icon."""
        if icon_hint:
            hint_norm = str(icon_hint).replace("\\", "/").strip().lstrip("/").lower()
            if hint_norm in self.all_paths:
                return self.all_paths[hint_norm]
            if not hint_norm.startswith("panorama/"):
                cand = f"panorama/images/{hint_norm}"
                if not cand.endswith(ECON_SUFFIX):
                    cand += ECON_SUFFIX
                if cand in self.all_paths:
                    return self.all_paths[cand]
        mat = str(material or "").replace("\\", "/").strip().lstrip("/").lower()
        if mat.startswith("stickers/"):
            mat = mat[len("stickers/") :]
        if mat.endswith(".vmat_c"):
            mat = mat[:-7]
        elif mat.endswith(".vmat"):
            mat = mat[:-5]
        if not mat:
            return ""
        found = self.stickers.get(mat)
        if found:
            return found
        stem = mat.rsplit("/", 1)[-1]
        return self.sticker_stems.get(stem, "")

    def charm_icon(
        self,
        charm_name: str,
        icon_hint: str = "",
        model_path: str = "",
        base: str = "",
    ) -> str:
        """Resolve a charm to its `panorama/images/econ/keychains/..._png.vtex_c` icon."""
        if icon_hint:
            hint = str(icon_hint).replace("\\", "/").strip().lstrip("/").lower()
            if hint in self.all_paths:
                return self.all_paths[hint]
            if hint.startswith("panorama/images/"):
                hint_rel = hint[len("panorama/images/") :]
            else:
                hint_rel = hint
            hint_rel = hint_rel.removesuffix(ECON_SUFFIX).removesuffix(".vtex_c")
            found = self.charms_by_icon.get(hint_rel)
            if found:
                return found
            cand = f"panorama/images/{hint_rel}{ECON_SUFFIX}"
            if cand in self.all_paths:
                return self.all_paths[cand]
        for candidate in (charm_name, base):
            low = str(candidate or "").strip().lower()
            if low and low in self.charms_by_name:
                return self.charms_by_name[low]
        if model_path:
            stem = str(model_path).replace("\\", "/").rsplit("/", 1)[-1].lower()
            stem = stem.removesuffix(".vmdl_c").removesuffix(".vmdl")
            if stem in self.charms_by_name:
                return self.charms_by_name[stem]
        return ""

    def has_path(self, vtex_path: str) -> bool:
        return str(vtex_path or "").replace("\\", "/").strip().lstrip("/").lower() in self.all_paths


def _iter_raw_paths(vpk_paths: Iterable[Any]) -> Iterable[str]:
    for entry in vpk_paths:
        if isinstance(entry, str):
            yield entry
        else:
            p = getattr(entry, "path", None)
            if isinstance(p, str):
                yield p


def _agent_faction_from_stem(stem: str) -> str:
    """Infer faction name (`ctm_diver`, `tm_leet`, ...) from a character icon stem."""
    low = stem.lower()
    idx = low.find("_variant")
    if idx > 0:
        return low[:idx]
    return low


def resolve_econ_icons(vpk_paths: Iterable[Any]) -> EconIconIndex:
    """Build O(1) econ icon lookup tables from VPK file paths (under `panorama/images/econ/`)."""
    agents: dict[str, str] = {}
    agent_squares: dict[str, str] = {}
    agent_factions: dict[str, str] = {}
    weapons: dict[str, str] = {}
    gen_light: dict[str, str] = {}
    gen_fallback: dict[str, str] = {}
    stickers: dict[str, str] = {}
    sticker_stems: dict[str, str] = {}
    charms_by_icon: dict[str, str] = {}
    charms_by_name: dict[str, str] = {}
    all_paths: dict[str, str] = {}

    for raw in _iter_raw_paths(vpk_paths):
        norm = raw.replace("\\", "/").strip().lstrip("/")
        low = norm.lower()
        if not (low.startswith(ECON_PREFIX) and low.endswith(".vtex_c")):
            continue
        all_paths[low] = norm

        if low.startswith(ECON_CHARS_PREFIX) and low.endswith(ECON_SUFFIX):
            stem = low[len(ECON_CHARS_PREFIX) : -len(ECON_SUFFIX)]
            if stem.startswith("customplayer_"):
                stem = stem[len("customplayer_") :]
            if stem.endswith("_square"):
                base_stem = stem[: -len("_square")]
                agent_squares.setdefault(base_stem, norm)
            else:
                agents[stem] = norm
                fac = _agent_faction_from_stem(stem)
                if fac == stem or fac not in agent_factions:
                    agent_factions[fac] = norm
            continue

        if low.startswith(ECON_WEAPONS_PREFIX) and low.endswith(ECON_SUFFIX):
            stem = low[len(ECON_WEAPONS_PREFIX) : -len(ECON_SUFFIX)]
            weapons[stem] = norm
            key = weapon_key_from_item(stem)
            if key:
                weapons[key] = norm
            continue

        if low.startswith(ECON_GENERATED_PREFIX) and low.endswith(ECON_SUFFIX):
            stem = low[len(ECON_GENERATED_PREFIX) : -len(ECON_SUFFIX)]
            if stem.endswith("_light"):
                gen_light[stem[: -len("_light")]] = norm
            elif stem.endswith("_medium"):
                gen_fallback.setdefault(stem[: -len("_medium")], norm)
            elif stem.endswith("_heavy"):
                gen_fallback.setdefault(stem[: -len("_heavy")], norm)
            else:
                gen_fallback.setdefault(stem, norm)
            continue

        if low.startswith(ECON_STICKERS_PREFIX) and low.endswith(ECON_SUFFIX):
            rel = low[len(ECON_STICKERS_PREFIX) : -len(ECON_SUFFIX)]
            stickers[rel] = norm
            leaf = rel.rsplit("/", 1)[-1]
            # Prefer clean sticker icons over `_1355_37` slab-wrapped duplicates for stem fallback.
            if not leaf.endswith("_1355_37") or leaf not in sticker_stems:
                sticker_stems[leaf] = norm
            continue

        if low.startswith(ECON_KEYCHAINS_PREFIX) and low.endswith(ECON_SUFFIX):
            rel = low[len(ECON_KEYCHAINS_PREFIX) : -len(ECON_SUFFIX)]
            charms_by_icon[f"econ/keychains/{rel}"] = norm
            leaf = rel.rsplit("/", 1)[-1]
            charms_by_name[leaf] = norm
            continue

    for base_stem, path in agent_squares.items():
        agents.setdefault(base_stem, path)
        fac = _agent_faction_from_stem(base_stem)
        agent_factions.setdefault(fac, path)

    generated = dict(gen_fallback)
    generated.update(gen_light)

    return EconIconIndex(
        agents=agents,
        agent_factions=agent_factions,
        weapons=weapons,
        generated=generated,
        stickers=stickers,
        sticker_stems=sticker_stems,
        charms_by_icon=charms_by_icon,
        charms_by_name=charms_by_name,
        all_paths=all_paths,
    )


# --------------------------------------------------------------------------- #
# Asset Items & Loadout Slots
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class AssetItem:
    """One showcase card in the unified Visual Asset & Loadout Browser."""

    tab: str
    key: str
    title: str
    subtitle: str = ""
    category: str = ALL_CATEGORY
    side: str = ""
    icon_vtex: str = ""
    icon_key: str = ""
    accent_rgb: tuple[float, float, float] = DEFAULT_ACCENT_RGB
    search_text: str = ""
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.icon_key and self.icon_vtex:
            object.__setattr__(self, "icon_key", econ_icon_key(self.icon_vtex))
        if not self.search_text:
            parts = [
                self.title,
                self.subtitle,
                self.key,
                self.category,
                self.side,
                self.tab,
            ]
            extra = self.payload.get("search_extra") if isinstance(self.payload, dict) else ""
            if extra:
                parts.append(str(extra))
            object.__setattr__(self, "search_text", " ".join(str(p) for p in parts if p).lower())


@dataclass(frozen=True)
class CategoryNode:
    """One row in the left category filter rail."""

    key: str
    label: str
    count: int = 0


@dataclass(frozen=True)
class LoadoutSlot:
    """One active inventory slot displayed on the Loadout Board."""

    slot_id: str  # "agent", "gloves", "held", "holster_primary", "holster_pistol", "holster_knife", "gear"
    label: str
    title: str
    subtitle: str = ""
    item_key: str = ""
    icon_vtex: str = ""
    accent_rgb: tuple[float, float, float] = DEFAULT_ACCENT_RGB
    can_hold: bool = False
    is_held: bool = False
    occupied: bool = False
    holster_slot: str = ""
    instance_id: str = ""


def default_loadout_slots() -> list[LoadoutSlot]:
    """Empty 7-slot inventory board when no agent is loaded in the scene."""
    return [
        LoadoutSlot("agent", "AGENT", "No Agent Loaded", "Select from Agents tab", accent_rgb=CT_RGB),
        LoadoutSlot("gloves", "GLOVES", "Default Gloves", "Select from Gloves tab", accent_rgb=(0.56, 0.56, 0.60)),
        LoadoutSlot("held", "HELD WEAPON", "Unarmed", "Select from Weapons tab", is_held=True),
        LoadoutSlot("holster_primary", "HOLSTERED PRIMARY", "Empty (Back)", "Holster a rifle/SMG/sniper", holster_slot="primary"),
        LoadoutSlot("holster_pistol", "HOLSTERED PISTOL", "Empty (Hip)", "Holster a sidearm", holster_slot="pistol"),
        LoadoutSlot("holster_knife", "HOLSTERED KNIFE", "Empty (Belt)", "Holster a knife", holster_slot="knife"),
        LoadoutSlot("gear", "GEAR (DEFUSER / C4)", "None Equipped", "Click to equip Defuser or C4", can_hold=True),
    ]


# --------------------------------------------------------------------------- #
# Catalogue Item Builders (duck-typed; zero bpy/numpy dependency)
# --------------------------------------------------------------------------- #


def _pretty_agent_title(agent: Any) -> tuple[str, str]:
    name = str(getattr(agent, "name", "") or "").strip()
    key = str(getattr(agent, "key", "") or "")
    faction = str(getattr(agent, "faction", "") or "")
    if name:
        if " | " in name:
            short, fac_label = name.split(" | ", 1)
            return short.strip(), fac_label.strip()
        return name, faction.replace("_", " ").upper()
    leaf = key.rsplit("/", 1)[-1].replace("_", " ").title()
    return leaf or key, faction.replace("_", " ").upper()


def build_agent_items(agents: Iterable[Any], icon_index: EconIconIndex) -> list[AssetItem]:
    """Build showcase items for all CS2 agents."""
    items: list[AssetItem] = []
    for agent in agents:
        key = str(getattr(agent, "key", "") or "")
        if not key:
            continue
        faction = str(getattr(agent, "faction", "") or "")
        side = str(getattr(agent, "side", "") or "")
        if not side:
            side = "CT" if faction.startswith("ctm_") else ("T" if faction.startswith("tm_") else "Other")
        title, subtitle = _pretty_agent_title(agent)
        icon_vtex = icon_index.agent_icon(key, faction)
        accent = CT_RGB if side == "CT" else (T_RGB if side == "T" else DEFAULT_ACCENT_RGB)
        full_name = str(getattr(agent, "name", "") or "")
        items.append(
            AssetItem(
                tab=TAB_AGENTS,
                key=key,
                title=title,
                subtitle=subtitle,
                category=side.lower(),
                side=side,
                icon_vtex=icon_vtex,
                accent_rgb=accent,
                payload={
                    "agent_key": key,
                    "faction": faction,
                    "full_name": full_name,
                    "model_path": str(getattr(agent, "model_path", "") or ""),
                    "search_extra": f"{full_name} {faction} {side}",
                },
            )
        )
    items.sort(key=lambda it: (0 if it.side == "CT" else 1 if it.side == "T" else 2, it.title.casefold(), it.key))
    return items


def build_weapon_items(weapons: Iterable[Any], icon_index: EconIconIndex) -> list[AssetItem]:
    """Build showcase items for all base CS2 weapons & knives."""
    items: list[AssetItem] = []
    cat_labels = dict(WEAPON_CATEGORIES)
    for weapon in weapons:
        key = str(getattr(weapon, "key", "") or "")
        if not key:
            continue
        kind = str(getattr(weapon, "kind", "other") or "other")
        cat = WEAPON_KIND_TO_CATEGORY.get(kind, "gear")
        title = str(getattr(weapon, "name", "") or getattr(weapon, "label", "") or key).strip()
        subtitle = cat_labels.get(cat, cat.title())
        icon_vtex = icon_index.weapon_icon(key)
        accent = RARITY_RGB["unusual"] if cat == "knives" else DEFAULT_ACCENT_RGB
        items.append(
            AssetItem(
                tab=TAB_WEAPONS,
                key=key,
                title=title,
                subtitle=subtitle,
                category=cat,
                side="",
                icon_vtex=icon_vtex,
                accent_rgb=accent,
                payload={
                    "kind": "weapon",
                    "weapon_key": key,
                    "weapon_kind": kind,
                    "item_name": weapon_item_name(key),
                    "holster_slot": natural_holster_slot(key, kind),
                    "model_path": str(getattr(weapon, "model_path", "") or ""),
                },
            )
        )
    cat_order = {c: idx for idx, (c, _) in enumerate(WEAPON_CATEGORIES)}
    items.sort(key=lambda it: (cat_order.get(it.category, 99), it.title.casefold(), it.key))
    return items


def build_weapon_skin_items(
    skins: Iterable[Any],
    weapons: Iterable[Any],
    icon_index: EconIconIndex,
    *,
    weapon_key: str = "",
) -> list[AssetItem]:
    """Build showcase items for painted weapon finishes (`weapon_key` narrows to one weapon if set)."""
    by_item: dict[str, Any] = {}
    for w in weapons:
        wkey = str(getattr(w, "key", "") or "")
        if wkey:
            by_item[weapon_item_name(wkey)] = w

    target_item = weapon_item_name(weapon_key) if weapon_key else ""
    items: list[AssetItem] = []
    for kit in skins:
        kit_weapons = tuple(getattr(kit, "weapons", ()) or ())
        if not kit_weapons:
            continue
        if any(w in GLOVE_FAMILIES for w in kit_weapons):
            continue
        kit_name = str(getattr(kit, "name", "") or "")
        kit_label = str(getattr(kit, "label", "") or kit_name)
        kit_id = int(getattr(kit, "id", 0) or 0)
        rarity = str(getattr(kit, "rarity", "") or "")
        wear_min = float(getattr(kit, "wear_min", 0.0) or 0.0)
        wear_max = float(getattr(kit, "wear_max", 1.0) or 1.0)
        accent = rarity_rgb(rarity)

        for item_cls in kit_weapons:
            item_low = str(item_cls).strip().lower()
            if target_item and item_low != target_item:
                continue
            wobj = by_item.get(item_low)
            if wobj is None:
                continue
            wkey = str(getattr(wobj, "key", "") or weapon_key_from_item(item_low))
            wkind = str(getattr(wobj, "kind", "other") or "other")
            wtitle = str(getattr(wobj, "name", "") or getattr(wobj, "label", "") or wkey)
            cat = WEAPON_KIND_TO_CATEGORY.get(wkind, "gear")
            icon_vtex = icon_index.skin_icon(item_low, kit_name) or icon_index.weapon_icon(wkey)
            items.append(
                AssetItem(
                    tab=TAB_WEAPONS,
                    key=f"skin:{wkey}:{kit_name}",
                    title=f"{wtitle} | {kit_label}",
                    subtitle=rarity.title() if rarity else wtitle,
                    category=cat,
                    side="",
                    icon_vtex=icon_vtex,
                    accent_rgb=accent,
                    payload={
                        "kind": "skin",
                        "weapon_key": wkey,
                        "item_name": item_low,
                        "kit_id": kit_id,
                        "kit_name": kit_name,
                        "kit_label": kit_label,
                        "rarity": rarity,
                        "wear_min": wear_min,
                        "wear_max": wear_max,
                        "search_extra": f"{wkey} {wtitle} {kit_name} {kit_label} {rarity}",
                    },
                )
            )
    items.sort(key=lambda it: (it.title.casefold(), it.key))
    return items


def build_glove_items(skins: Iterable[Any], icon_index: EconIconIndex) -> list[AssetItem]:
    """Build showcase items for all CS2 glove finishes."""
    items: list[AssetItem] = []
    for kit in skins:
        kit_weapons = tuple(getattr(kit, "weapons", ()) or ())
        glove_item = next((w for w in kit_weapons if w in GLOVE_FAMILIES), "")
        if not glove_item:
            continue
        kit_name = str(getattr(kit, "name", "") or "")
        kit_label = str(getattr(kit, "label", "") or kit_name)
        family_label = GLOVE_FAMILIES[glove_item]
        rarity = str(getattr(kit, "rarity", "") or "extraordinary")
        icon_vtex = icon_index.glove_icon(glove_item, kit_name)
        items.append(
            AssetItem(
                tab=TAB_GLOVES,
                key=kit_name,
                title=kit_label,
                subtitle=family_label,
                category=glove_item,
                side="",
                icon_vtex=icon_vtex,
                accent_rgb=rarity_rgb(rarity, fallback=RARITY_RGB["extraordinary"]),
                payload={
                    "kind": "glove",
                    "glove_item": glove_item,
                    "family_label": family_label,
                    "kit_id": int(getattr(kit, "id", 0) or 0),
                    "kit_name": kit_name,
                    "kit_label": kit_label,
                    "rarity": rarity,
                    "wear_min": float(getattr(kit, "wear_min", 0.06) or 0.06),
                    "wear_max": float(getattr(kit, "wear_max", 0.80) or 0.80),
                    "search_extra": f"{family_label} {kit_label} {kit_name} {glove_item}",
                },
            )
        )
    items.sort(key=lambda it: (it.subtitle.casefold(), it.title.casefold(), it.key))
    return items


def build_sticker_items(stickers: Iterable[Any], icon_index: EconIconIndex) -> list[AssetItem]:
    """Build showcase items for all CS2 weapon stickers."""
    items: list[AssetItem] = []
    for kit in stickers:
        mat = str(getattr(kit, "material", "") or "")
        if not mat:
            continue
        kit_id = int(getattr(kit, "id", 0) or 0)
        name = str(getattr(kit, "name", "") or mat)
        label = str(getattr(kit, "label", "") or name)
        finish_type = str(getattr(kit, "finish_type", "Paper") or "Paper")
        collection = str(getattr(kit, "collection", "") or "")
        rarity = str(getattr(kit, "rarity", "") or "")
        icon_hint = str(getattr(kit, "icon", "") or "")
        icon_vtex = icon_index.sticker_icon(mat, icon_hint)
        subtitle = f"{finish_type} · {collection}" if collection else finish_type
        items.append(
            AssetItem(
                tab=TAB_STICKERS,
                key=name,
                title=label,
                subtitle=subtitle,
                category=finish_type.lower(),
                side="",
                icon_vtex=icon_vtex,
                accent_rgb=rarity_rgb(rarity),
                payload={
                    "kind": "sticker",
                    "sticker_id": kit_id,
                    "kit_name": name,
                    "material": mat,
                    "finish_type": finish_type,
                    "collection": collection,
                    "rarity": rarity,
                    "search_extra": f"{label} {name} {mat} {finish_type} {collection}",
                },
            )
        )
    items.sort(key=lambda it: (it.title.casefold(), it.key))
    return items


def build_charm_items(charms: Iterable[Any], icon_index: EconIconIndex) -> list[AssetItem]:
    """Build showcase items for all CS2 weapon charms (keychains)."""
    items: list[AssetItem] = []
    for charm in charms:
        name = str(getattr(charm, "name", "") or "")
        if not name:
            continue
        charm_id = int(getattr(charm, "id", 0) or 0)
        label = str(getattr(charm, "label", "") or name)
        collection = str(getattr(charm, "collection", "") or "General")
        rarity = str(getattr(charm, "rarity", "") or "")
        model = str(getattr(charm, "model", "") or "")
        icon_hint = str(getattr(charm, "icon", "") or "")
        base = str(getattr(charm, "base", "") or "")
        icon_vtex = icon_index.charm_icon(name, icon_hint, model, base)
        cat_key = collection.lower().replace(" ", "_")
        items.append(
            AssetItem(
                tab=TAB_CHARMS,
                key=name,
                title=label,
                subtitle=collection,
                category=cat_key,
                side="",
                icon_vtex=icon_vtex,
                accent_rgb=rarity_rgb(rarity),
                payload={
                    "kind": "charm",
                    "charm_id": charm_id,
                    "charm_name": name,
                    "collection": collection,
                    "rarity": rarity,
                    "model": model,
                    "base": base,
                    "search_extra": f"{label} {name} {collection} {base}",
                },
            )
        )
    items.sort(key=lambda it: (it.subtitle.casefold(), it.title.casefold(), it.key))
    return items


# --------------------------------------------------------------------------- #
# Categories, Fast O(N) Filtering & Counts
# --------------------------------------------------------------------------- #


def build_categories(tab: str, items: list[AssetItem] | None = None) -> list[CategoryNode]:
    """Build the left-rail category list for `tab`."""
    if tab == TAB_LOADOUT:
        return [CategoryNode(k, lbl) for k, lbl in LOADOUT_CATEGORIES]
    if tab == TAB_AGENTS:
        return [CategoryNode(k, lbl) for k, lbl in AGENT_CATEGORIES]
    if tab == TAB_WEAPONS:
        return [CategoryNode(k, lbl) for k, lbl in WEAPON_CATEGORIES]
    if tab == TAB_GLOVES:
        return [CategoryNode(k, lbl) for k, lbl in GLOVE_CATEGORIES]
    if tab == TAB_STICKERS:
        return [CategoryNode(k, lbl) for k, lbl in STICKER_CATEGORIES]
    if tab == TAB_CHARMS:
        nodes = [CategoryNode(ALL_CATEGORY, "All Charms")]
        seen: dict[str, str] = {}
        for it in items or ():
            if it.tab == TAB_CHARMS and it.category and it.category not in seen:
                seen[it.category] = it.subtitle or it.category.replace("_", " ").title()
        for k, lbl in sorted(seen.items(), key=lambda pair: pair[1].casefold()):
            nodes.append(CategoryNode(k, lbl))
        return nodes
    return [CategoryNode(ALL_CATEGORY, "All")]


def matches_query(item: AssetItem, words: list[str]) -> bool:
    """True when every lowercased query token appears in `item.search_text`."""
    if not words:
        return True
    hay = item.search_text
    if len(words) == 1:
        return words[0] in hay
    return all(w in hay for w in words)


def filter_items(
    items: list[AssetItem],
    *,
    tab: str | None = None,
    category: str = ALL_CATEGORY,
    query: str = "",
    weapon_filter: str = "",
) -> list[AssetItem]:
    """Fast O(N) filtering by tab, category, optional weapon filter, and multi-word query."""
    words = query.lower().split()
    cat = (category or ALL_CATEGORY).lower()
    wfilt = (weapon_filter or "").strip().lower()
    check_cat = cat != ALL_CATEGORY
    out: list[AssetItem] = []

    if not words:
        for it in items:
            if tab is not None and it.tab != tab:
                continue
            if check_cat and it.category != cat:
                continue
            if wfilt and it.payload.get("weapon_key") != wfilt:
                continue
            out.append(it)
        return out

    if len(words) == 1:
        w0 = words[0]
        for it in items:
            if tab is not None and it.tab != tab:
                continue
            if check_cat and it.category != cat:
                continue
            if wfilt and it.payload.get("weapon_key") != wfilt:
                continue
            if w0 in it.search_text:
                out.append(it)
        return out

    for it in items:
        if tab is not None and it.tab != tab:
            continue
        if check_cat and it.category != cat:
            continue
        if wfilt and it.payload.get("weapon_key") != wfilt:
            continue
        text = it.search_text
        if all(w in text for w in words):
            out.append(it)
    return out


def category_counts(
    items: list[AssetItem],
    categories: list[CategoryNode],
    *,
    tab: str | None = None,
    query: str = "",
    weapon_filter: str = "",
) -> dict[str, int]:
    """Single-pass O(N) count of query-matching items per left-rail category."""
    words = query.lower().split()
    wfilt = (weapon_filter or "").strip().lower()
    total = 0
    by_cat: dict[str, int] = {}

    for it in items:
        if tab is not None and it.tab != tab:
            continue
        if wfilt and it.payload.get("weapon_key") != wfilt:
            continue
        if words:
            text = it.search_text
            if len(words) == 1:
                if words[0] not in text:
                    continue
            elif not all(w in text for w in words):
                continue
        total += 1
        by_cat[it.category] = by_cat.get(it.category, 0) + 1

    out: dict[str, int] = {}
    for node in categories:
        if node.key == ALL_CATEGORY:
            out[node.key] = total
        else:
            out[node.key] = by_cat.get(node.key, 0)
    return out


# --------------------------------------------------------------------------- #
# Layout Geometry & Hit Testing (pixels from region bottom-left)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def top(self) -> float:
        return self.y + self.h

    @property
    def right(self) -> float:
        return self.x + self.w

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px < self.right and self.y <= py < self.top

    def inset(self, dx: float, dy: float | None = None) -> Rect:
        dy = dx if dy is None else dy
        return Rect(self.x + dx, self.y + dy, max(0.0, self.w - 2 * dx), max(0.0, self.h - 2 * dy))


@dataclass(frozen=True)
class AssetLayout:
    scale: float
    panel: Rect
    header: Rect
    tab_rects: tuple[tuple[str, Rect], ...]
    search: Rect
    header_copy_btn: Rect
    header_paste_btn: Rect
    close: Rect
    gallery: Rect  # floating left-center island wrapping rail + center
    rail: Rect
    center: Rect
    toolbar: Rect
    skins_toggle: Rect
    weapon_filter_toggle: Rect
    copy_code_btn: Rect
    paste_code_btn: Rect
    save_preset_btn: Rect
    load_preset_btn: Rect
    grid: Rect
    grid_cols: int
    card_w: float
    card_h: float
    card_gap: float
    inspector: Rect  # floating right Live 3D Loadout inspector island
    stage: Rect  # pure-black (#000000), zero-grid live 3D / icon preview stage
    preview_3d_btn: Rect
    preview_icon_btn: Rect
    meta: Rect
    wear_slider: Rect
    wear_value_box: Rect
    seed_slider: Rect
    seed_value_box: Rect
    gen_btn: Rect
    secondary_btn: Rect
    primary_btn: Rect
    dock: Rect  # centered floating 7-slot loadout dock anchored tightly below main islands
    dock_slots: tuple[Rect, ...]
    footer: Rect
    row: float
    pad: float
    gap: float
    text: float
    small: float
    title: float


def compute_layout(
    width: float,
    height: float,
    scale: float = 1.0,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> AssetLayout:
    """Compute the tightly unified 4-island Floating Editorial Noir Asset & Loadout Browser layout."""
    s = max(0.5, float(scale))
    pad = round(12 * s)
    gap = round(ut.ISLAND_GAP * s)  # tight cohesive 10px island gutter
    margin = round(18 * s)
    left, bottom, right, top = covered
    if width - left - right < 720 * s:
        left = right = 0.0
    room_w = max(0.0, width - left - right)
    room_h = max(0.0, height - bottom - top)
    panel_w = max(0.0, min(room_w - 2 * margin, round(1380 * s)))
    panel_h = max(0.0, min(room_h - 2 * margin, round(790 * s)))
    panel = Rect(
        round(left + (room_w - panel_w) / 2),
        round(bottom + (room_h - panel_h) / 2),
        panel_w,
        panel_h,
    )

    # Island 1: Floating top pill navigation bar (exact width of the floating cluster).
    header_h = round(46 * s)
    footer_h = round(18 * s)
    header = Rect(panel.x, panel.top - header_h, panel.w, header_h)
    footer = Rect(panel.x, panel.y, panel.w, footer_h)

    pill_h = round(28 * s)
    pill_y = header.y + (header.h - pill_h) / 2
    pill_gap = round(6 * s)

    close_w = round(28 * s)
    close = Rect(header.right - pad - close_w, pill_y, close_w, pill_h)
    paste_w = min(round(60 * s), max(round(44 * s), header.w * 0.048))
    copy_w = min(round(92 * s), max(round(62 * s), header.w * 0.075))
    header_paste_btn = Rect(max(header.x + pad, close.x - paste_w - round(8 * s)), pill_y, paste_w, pill_h)
    header_copy_btn = Rect(max(header.x + pad, header_paste_btn.x - copy_w - pill_gap), pill_y, copy_w, pill_h)

    # Pre-compute right inspector X so the top-right controls (`Search | Copy CS2L1 | Paste | ×`) align cleanly above it.
    insp_w_hdr = min(round(408 * s), max(round(268 * s), panel.w * 0.31))
    insp_x_hdr = panel.x + max(0.0, panel.w - insp_w_hdr - gap) + gap
    search_right = header_copy_btn.x - round(8 * s)
    search_x = min(insp_x_hdr + pad, max(header.x + pad, search_right - round(156 * s)))
    search = Rect(
        max(header.x + pad, search_x),
        pill_y,
        max(48.0, search_right - max(header.x + pad, search_x)),
        pill_h,
    )

    tabs_avail_w = max(0.0, search.x - (header.x + pad) - round(12 * s))
    n_tabs = len(TABS)
    max_pill_w = min(round(88 * s), max(round(44 * s), (tabs_avail_w - pill_gap * (n_tabs - 1)) / max(1, n_tabs)))
    tx = header.x + pad
    tab_rects_list: list[tuple[str, Rect]] = []
    for tab_id in TABS:
        tab_rects_list.append((tab_id, Rect(tx, pill_y, max_pill_w, pill_h)))
        tx += max_pill_w + pill_gap

    # Island 4: Centered floating 7-slot Loadout Dock anchored tightly beneath the middle islands.
    dock_h = round(78 * s) if panel_h >= round(580 * s) else round(64 * s)
    dock_w = min(panel.w, max(min(panel.w, round(620 * s)), round(panel.w * 0.62)))
    dock_x = round(panel.x + (panel.w - dock_w) * 0.5)
    dock_y = footer.top + round(4 * s)
    dock = Rect(dock_x, dock_y, dock_w, dock_h)

    n_dock = 7
    dock_pad_x = round(10 * s)
    dock_pad_y = round(8 * s)
    dock_gap = round(8 * s)
    dock_tile_h = max(24.0 * s, dock.h - 2 * dock_pad_y)
    dock_tile_w = max(20.0 * s, (dock.w - 2 * dock_pad_x - dock_gap * (n_dock - 1)) / n_dock)
    dock_slots_list: list[Rect] = []
    dx = dock.x + dock_pad_x
    for _ in range(n_dock):
        dock_slots_list.append(Rect(dx, dock.y + dock_pad_y, dock_tile_w, dock_tile_h))
        dx += dock_tile_w + dock_gap

    # Middle row: Island 2 (Gallery = sidebar + cards) | tight 10px gap | Island 3 (Live 3D Inspector).
    mid_y = dock.top + gap
    mid_h = max(0.0, header.y - gap - mid_y)
    insp_w = min(round(408 * s), max(round(268 * s), panel.w * 0.31))
    gallery_w = max(0.0, panel.w - insp_w - gap)

    gallery = Rect(panel.x, mid_y, gallery_w, mid_h)
    inspector = Rect(gallery.right + gap, mid_y, insp_w, mid_h)

    # Inside Island 2 (Gallery): slim left category rail + clean editorial gallery grid.
    rail_w = min(round(172 * s), max(round(124 * s), gallery.w * 0.205))
    inner_y = gallery.y + pad
    inner_h = max(0.0, gallery.h - 2 * pad)
    rail = Rect(gallery.x + pad, inner_y, rail_w, inner_h)
    center_x = rail.right + round(14 * s)
    center_w = max(0.0, gallery.right - pad - center_x)
    center = Rect(center_x, inner_y, center_w, inner_h)

    # Center toolbar (Skins toggle under Weapons, or Loadout action strip under Loadout).
    tb_h = round(28 * s)
    tb_gap = round(10 * s)
    toolbar = Rect(center.x, center.top - tb_h, center.w, tb_h)
    grid = Rect(center.x, center.y, center.w, max(0.0, center.h - tb_h - tb_gap))

    skins_w = min(round(98 * s), center.w * 0.34)
    wfilt_w = min(round(144 * s), center.w * 0.44)
    skins_toggle = Rect(toolbar.x, toolbar.y, skins_w, tb_h)
    weapon_filter_toggle = Rect(skins_toggle.right + round(6 * s), toolbar.y, wfilt_w, tb_h)

    lo_gap = round(6 * s)
    lo_btn_w = max(0.0, (toolbar.w - 3 * lo_gap) / 4.0)
    copy_code_btn = Rect(toolbar.x, toolbar.y, lo_btn_w, tb_h)
    paste_code_btn = Rect(copy_code_btn.right + lo_gap, toolbar.y, lo_btn_w, tb_h)
    save_preset_btn = Rect(paste_code_btn.right + lo_gap, toolbar.y, lo_btn_w, tb_h)
    load_preset_btn = Rect(save_preset_btn.right + lo_gap, toolbar.y, lo_btn_w, tb_h)

    # Editorial card grid metrics (clean spacious 3x3 on standard screens, 4x3 on ultrawide).
    card_gap = round(10 * s)
    usable_grid_w = max(1.0, grid.w - SCROLLBAR_GRAB * s - 2 * s)
    target_card_w = round(192 * s)
    grid_cols = max(2, min(4, int((usable_grid_w + card_gap) // max(1.0, target_card_w + card_gap))))
    card_w = max(48.0 * s, (usable_grid_w - card_gap * (grid_cols - 1)) / grid_cols)
    card_h = round(card_w * 0.86)

    # Inside Island 3 (Right Live 3D Inspector, laid out cleanly bottom-up):
    #   1. Secondary / Primary CTA buttons
    #   2. Slim editorial Wear / Seed sliders (label + value above slim white thumb track)
    #   3. Bold editorial metadata block (eyebrow / large title / rarity dot + detail)
    #   4. Pure-black (#000000) Live 3D Loadout / Item Preview stage with 3D|Icon pills
    ix = inspector.x + pad
    iw = max(0.0, inspector.w - 2 * pad)
    btn_h = round(32 * s)
    btn_gap = round(8 * s)
    slider_h = round(34 * s)
    val_w = min(round(64 * s), max(round(48 * s), iw * 0.28))
    val_h = round(18 * s)

    primary_y = inspector.y + pad
    sec_w = max(0.0, (iw - btn_gap) * 0.43)
    pri_w = max(0.0, iw - btn_gap - sec_w)
    secondary_btn = Rect(ix, primary_y, sec_w, btn_h)
    primary_btn = Rect(secondary_btn.right + btn_gap, primary_y, pri_w, btn_h)

    gen_btn = header_paste_btn

    seed_y = primary_btn.top + round(10 * s)
    seed_slider = Rect(ix, seed_y, iw, slider_h)
    seed_value_box = Rect(seed_slider.right - val_w, seed_slider.top - val_h, val_w, val_h)

    wear_y = seed_slider.top + round(6 * s)
    wear_slider = Rect(ix, wear_y, iw, slider_h)
    wear_value_box = Rect(wear_slider.right - val_w, wear_slider.top - val_h, val_w, val_h)

    top_space_y = wear_slider.top + round(10 * s)
    avail_top = max(0.0, inspector.top - pad - top_space_y)
    meta_h = min(avail_top * 0.30, round(68 * s))
    stage_gap = round(10 * s) if avail_top > meta_h + round(44 * s) else 0.0
    max_stage_h = max(0.0, avail_top - meta_h - stage_gap)
    stage_h = min(max_stage_h, round(iw * 0.90))
    stage = Rect(ix, inspector.top - pad - stage_h, iw, stage_h)
    meta_y = max(top_space_y, stage.y - stage_gap - meta_h)
    meta = Rect(ix, meta_y, iw, max(0.0, stage.y - stage_gap - meta_y))

    pt_h = round(22 * s)
    pt_w = round(42 * s)
    pt_gap = round(4 * s)
    pt_y = stage.top - pt_h - round(9 * s)
    preview_icon_btn = Rect(stage.right - pt_w - round(9 * s), pt_y, pt_w, pt_h)
    preview_3d_btn = Rect(preview_icon_btn.x - pt_w - pt_gap, pt_y, pt_w, pt_h)

    return AssetLayout(
        scale=s,
        panel=panel,
        header=header,
        tab_rects=tuple(tab_rects_list),
        search=search,
        header_copy_btn=header_copy_btn,
        header_paste_btn=header_paste_btn,
        close=close,
        gallery=gallery,
        rail=rail,
        center=center,
        toolbar=toolbar,
        skins_toggle=skins_toggle,
        weapon_filter_toggle=weapon_filter_toggle,
        copy_code_btn=copy_code_btn,
        paste_code_btn=paste_code_btn,
        save_preset_btn=save_preset_btn,
        load_preset_btn=load_preset_btn,
        grid=grid,
        grid_cols=grid_cols,
        card_w=card_w,
        card_h=card_h,
        card_gap=card_gap,
        inspector=inspector,
        stage=stage,
        preview_3d_btn=preview_3d_btn,
        preview_icon_btn=preview_icon_btn,
        meta=meta,
        wear_slider=wear_slider,
        wear_value_box=wear_value_box,
        seed_slider=seed_slider,
        seed_value_box=seed_value_box,
        gen_btn=gen_btn,
        secondary_btn=secondary_btn,
        primary_btn=primary_btn,
        dock=dock,
        dock_slots=tuple(dock_slots_list),
        footer=footer,
        row=round(28 * s),
        pad=pad,
        gap=gap,
        text=round(12 * s),
        small=round(10 * s),
        title=round(16 * s),
    )


# --------------------------------------------------------------------------- #
# Scroll & Grid / Loadout Slot Coordinate Math
# --------------------------------------------------------------------------- #


def max_scroll(total_h: float, view_h: float) -> float:
    return max(0.0, total_h - view_h)


def clamp_scroll(scroll: float, total_h: float, view_h: float) -> float:
    return min(max(0.0, scroll), max_scroll(total_h, view_h))


def rail_row_rect(view: Rect, row_h: float, scroll: float, index: int) -> Rect:
    return Rect(view.x, view.top - (index + 1) * row_h + scroll, view.w, row_h)


def rail_row_at(view: Rect, row_h: float, scroll: float, rows: int, py: float) -> int:
    if row_h <= 0:
        return -1
    idx = int((view.top - py + scroll) // row_h)
    return idx if 0 <= idx < rows else -1


def grid_total_height(lay: AssetLayout, count: int) -> float:
    if count <= 0:
        return 0.0
    rows = math.ceil(count / max(1, lay.grid_cols))
    return rows * lay.card_h + max(0, rows - 1) * lay.card_gap


def grid_card_rect(lay: AssetLayout, index: int, scroll: float) -> Rect:
    cols = max(1, lay.grid_cols)
    r = index // cols
    c = index % cols
    x = lay.grid.x + c * (lay.card_w + lay.card_gap)
    y = lay.grid.top - (r + 1) * lay.card_h - r * lay.card_gap + scroll
    return Rect(x, y, lay.card_w, lay.card_h)


def grid_card_at(lay: AssetLayout, px: float, py: float, count: int, scroll: float) -> int:
    if count <= 0 or not lay.grid.contains(px, py):
        return -1
    cols = max(1, lay.grid_cols)
    step_x = lay.card_w + lay.card_gap
    step_y = lay.card_h + lay.card_gap
    if step_x <= 0 or step_y <= 0:
        return -1
    col = int((px - lay.grid.x) // step_x)
    row = int((lay.grid.top - py + scroll) // step_y)
    if col < 0 or col >= cols or row < 0:
        return -1
    idx = row * cols + col
    if idx < 0 or idx >= count:
        return -1
    rect = grid_card_rect(lay, idx, scroll)
    return idx if rect.contains(px, py) else -1


def scroll_to_show_card(lay: AssetLayout, scroll: float, index: int) -> float:
    cols = max(1, lay.grid_cols)
    r = index // cols
    top = r * (lay.card_h + lay.card_gap)
    bottom = top + lay.card_h
    if top < scroll:
        return top
    if bottom > scroll + lay.grid.h:
        return bottom - lay.grid.h
    return scroll


def loadout_slot_rects(
    lay: AssetLayout,
    slots: list[LoadoutSlot],
    scroll: float = 0.0,
) -> list[tuple[Rect, Rect]]:
    """Compute `(card_rect, hold_button_rect)` for every slot on the Loadout Board."""
    s = lay.scale
    view = lay.grid
    gap = round(8 * s)
    usable_w = max(1.0, view.w - SCROLLBAR_GRAB * s - 2 * s)
    cols = 2 if usable_w >= round(440 * s) else 1
    slot_w = max(120.0 * s, (usable_w - gap * (cols - 1)) / cols)
    slot_h = round(86 * s)
    btn_w = round(68 * s)
    btn_h = round(24 * s)

    out: list[tuple[Rect, Rect]] = []
    for idx, slot in enumerate(slots):
        r = idx // cols
        c = idx % cols
        x = view.x + c * (slot_w + gap)
        y = view.top - (r + 1) * slot_h - r * gap + scroll
        card = Rect(x, y, slot_w, slot_h)
        if slot.can_hold:
            btn = Rect(card.right - btn_w - round(8 * s), card.y + round(8 * s), btn_w, btn_h)
        else:
            btn = Rect(0.0, 0.0, 0.0, 0.0)
        out.append((card, btn))
    return out


def loadout_total_height(lay: AssetLayout, count: int) -> float:
    if count <= 0:
        return 0.0
    s = lay.scale
    gap = round(8 * s)
    usable_w = max(1.0, lay.grid.w - SCROLLBAR_GRAB * s - 2 * s)
    cols = 2 if usable_w >= round(440 * s) else 1
    rows = math.ceil(count / cols)
    slot_h = round(86 * s)
    return rows * slot_h + max(0, rows - 1) * gap


def thumb(view: Rect, total_h: float, scroll: float, scale: float) -> Rect | None:
    """Scrollbar thumb rectangle for a scrollable column/grid, or None when everything fits."""
    if total_h <= view.h or view.h <= 0:
        return None
    h = max(22.0 * scale, view.h * view.h / total_h)
    y = view.top - h - (view.h - h) * scroll / max(1.0, total_h - view.h)
    return Rect(view.right - SCROLLBAR_GRAB * scale, y, SCROLLBAR_GRAB * scale, h)


def scroll_for_thumb(view: Rect, total_h: float, scale: float, thumb_top: float) -> float:
    bar = thumb(view, total_h, 0.0, scale)
    if bar is None:
        return 0.0
    travel = view.h - bar.h
    part = (view.top - thumb_top) / travel if travel > 0 else 0.0
    return clamp_scroll(part * max_scroll(total_h, view.h), total_h, view.h)


def slider_fraction(r: Rect, px: float) -> float:
    if r.w <= 0:
        return 0.0
    return min(1.0, max(0.0, (px - r.x) / r.w))


def format_wear_value(wear: float) -> str:
    """Format wear float for display (`0.080` normally, preserving 4th decimal like `0.0015`)."""
    val = min(1.0, max(0.0, float(wear)))
    r4 = round(val, 4)
    r3 = round(val, 3)
    if abs(r4 - r3) >= 5e-5:
        return f"{r4:.4f}"
    return f"{r3:.3f}"


def sanitize_numeric_edit(current: str, char: str, *, allow_decimal: bool, max_len: int = 7) -> str:
    """Append one typed character into a numeric slider input buffer, filtering invalid chars."""
    if not char:
        return current
    ch = "." if (allow_decimal and char == ",") else char
    if ch == ".":
        if not allow_decimal or "." in current:
            return current
        prefix = "0" if not current else current
        return (prefix + ".")[:max_len]
    if ch.isdigit():
        if len(current) >= max_len:
            return current
        return current + ch
    return current


def parse_wear_input(text: str, *, fallback: float, min_wear: float = 0.0, max_wear: float = 1.0) -> float:
    """Parse user-typed wear/scrape text into a clamped float (up to 4 decimals)."""
    raw = (text or "").strip().replace(",", ".")
    if not raw or raw == ".":
        return float(fallback)
    try:
        val = float(raw)
    except ValueError:
        return float(fallback)
    if not math.isfinite(val):
        return float(fallback)
    clamped = min(float(max_wear), max(float(min_wear), val))
    return round(clamped, 4)


def parse_seed_input(text: str, *, fallback: int, max_seed: int = 1000) -> int:
    """Parse user-typed seed/pattern text into a clamped integer in `[0, max_seed]`."""
    raw = (text or "").strip().replace(",", ".")
    if not raw or raw == ".":
        return int(fallback)
    try:
        val = int(round(float(raw)))
    except ValueError:
        return int(fallback)
    return min(max(0, int(max_seed)), max(0, val))


def hit_test(
    lay: AssetLayout,
    x: float,
    y: float,
    *,
    tab: str = TAB_LOADOUT,
    rail_rows: int = 0,
    rail_scroll: float = 0.0,
    item_count: int = 0,
    grid_scroll: float = 0.0,
    loadout_slots: list[LoadoutSlot] | None = None,
    loadout_mode: str = "active",
    show_sliders: bool = False,
    has_selection: bool = True,
    show_skins_toggle: bool = False,
    show_weapon_filter: bool = False,
    has_secondary: bool = False,
    show_gen_btn: bool = True,
    show_preview_toggle: bool = True,
    show_dock: bool = True,
) -> tuple[str, int]:
    """Identify the interactive UI target under `(x, y)` in the Asset & Loadout Browser."""
    if not ut.point_in_hull(x, y, (lay.header, lay.gallery, lay.inspector, lay.dock)):
        return ("outside", -1)
    if lay.close.contains(x, y):
        return ("close", -1)
    if lay.header_copy_btn.contains(x, y):
        return ("header_copy", -1)
    if show_gen_btn and lay.header_paste_btn.contains(x, y):
        return ("header_paste", -1)
    for idx, (_tid, trect) in enumerate(lay.tab_rects):
        if trect.contains(x, y):
            return ("tab", idx)
    if lay.search.contains(x, y):
        return ("search", -1)

    # Left rail scrollbar + rows.
    rail_total = rail_rows * lay.row
    if (
        lay.rail.contains(x, y)
        and x >= lay.rail.right - SCROLLBAR_GRAB * lay.scale
        and thumb(lay.rail, rail_total, rail_scroll, lay.scale)
    ):
        return ("rail_bar", -1)
    if lay.rail.contains(x, y):
        idx = rail_row_at(lay.rail, lay.row, rail_scroll, rail_rows, y)
        return ("rail", idx) if idx >= 0 else ("panel", -1)

    # Center toolbar controls.
    if tab == TAB_LOADOUT:
        if lay.copy_code_btn.contains(x, y):
            return ("copy_code", -1)
        if lay.paste_code_btn.contains(x, y):
            return ("paste_code", -1)
        if lay.save_preset_btn.contains(x, y):
            return ("save_preset", -1)
        if lay.load_preset_btn.contains(x, y):
            return ("load_preset", -1)
    elif tab == TAB_WEAPONS and show_skins_toggle:
        if lay.skins_toggle.contains(x, y):
            return ("skins_toggle", -1)
        if show_weapon_filter and lay.weapon_filter_toggle.contains(x, y):
            return ("weapon_filter_toggle", -1)

    # Center scrollable grid or Loadout Board.
    is_loadout_board = tab == TAB_LOADOUT and loadout_mode == "active"
    total_grid_h = (
        loadout_total_height(lay, len(loadout_slots or ()))
        if is_loadout_board
        else grid_total_height(lay, item_count)
    )
    if (
        lay.grid.contains(x, y)
        and x >= lay.grid.right - SCROLLBAR_GRAB * lay.scale
        and thumb(lay.grid, total_grid_h, grid_scroll, lay.scale)
    ):
        return ("grid_bar", -1)

    if lay.grid.contains(x, y):
        if is_loadout_board:
            slots = loadout_slots or []
            rects = loadout_slot_rects(lay, slots, grid_scroll)
            for idx, (card, btn) in enumerate(rects):
                if btn.w > 0 and btn.contains(x, y):
                    return ("slot_hold", idx)
                if card.contains(x, y):
                    return ("slot", idx)
            return ("panel", -1)
        idx = grid_card_at(lay, x, y, item_count, grid_scroll)
        return ("card", idx) if idx >= 0 else ("panel", -1)

    # Right Live Loadout Studio pane controls.
    if show_preview_toggle:
        if lay.preview_3d_btn.contains(x, y):
            return ("preview_3d", -1)
        if lay.preview_icon_btn.contains(x, y):
            return ("preview_icon", -1)
    if lay.stage.contains(x, y):
        return ("stage", -1)
    if show_sliders:
        if lay.wear_value_box.contains(x, y):
            return ("wear_input", -1)
        if lay.seed_value_box.contains(x, y):
            return ("seed_input", -1)
        if lay.wear_slider.contains(x, y):
            return ("wear_slider", -1)
        if lay.seed_slider.contains(x, y):
            return ("seed_slider", -1)
    if show_dock:
        for idx, drect in enumerate(lay.dock_slots):
            if drect.contains(x, y):
                return ("dock_slot", idx)
    if has_selection:
        if has_secondary:
            if lay.secondary_btn.contains(x, y):
                return ("secondary_btn", -1)
            if lay.primary_btn.contains(x, y):
                return ("primary_btn", -1)
        else:
            full_pri = Rect(
                lay.secondary_btn.x,
                lay.primary_btn.y,
                lay.primary_btn.right - lay.secondary_btn.x,
                lay.primary_btn.h,
            )
            if full_pri.contains(x, y):
                return ("primary_btn", -1)
    if lay.inspector.contains(x, y):
        return ("inspector", -1)
    return ("panel", -1)
