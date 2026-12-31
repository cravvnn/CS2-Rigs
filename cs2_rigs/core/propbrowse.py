"""Pure-Python CS2 world prop catalogue indexer, category tree, filtering, layout, and hit testing.

No Blender imports here; cs2_rigs/prop_browser.py draws what this module computes.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import proc, props as props_core, vpk
from .converter import PackageEntry

CATALOGUE_VERSION = 2
PROP_LIB_VERSION = 2

ALL_NODE = "all"
UTILITY_NODE = "utility"
CHICKENS_NODE = "chickens"
THEMES_NODE = "themes"
MAPS_NODE = "maps"

FEATURED_CATEGORIES: tuple[str, ...] = (
    UTILITY_NODE,
    CHICKENS_NODE,
)

FEATURED_LABELS: dict[str, str] = {
    UTILITY_NODE: "Utility & Gear",
    CHICKENS_NODE: "Chickens & Skins",
}

_EXTRA_CHICKEN_MODELS: tuple[tuple[str, str, str], ...] = (
    ("models/chicken/chicknegg.vmdl_c", "Chick & Egg", "chicken"),
    ("models/props/cs_italy/dead_chicken.vmdl_c", "Dead Chicken", "cs_italy"),
    ("models/chicken_feed/chicken_feed.vmdl_c", "Chicken Feed", "chicken_feed"),
    ("models/chicken_feed/chicken_feed_bag.vmdl_c", "Chicken Feed Bag", "chicken_feed"),
)

THEME_CATEGORIES: tuple[str, ...] = (
    "crates",
    "vehicles",
    "interiors",
    "foliage",
    "urban",
    "inventory",
    "food",
    "generic",
)

THEME_LABELS: dict[str, str] = {
    "crates": "Crates & Cover",
    "vehicles": "Vehicles",
    "interiors": "Interiors & Furniture",
    "foliage": "Foliage & Trees",
    "urban": "Urban & Industrial",
    "inventory": "Inventory & Trophies",
    "food": "Food & Clutter",
    "generic": "Generic & Shared",
}

MAP_CATEGORIES: tuple[str, ...] = (
    "de_dust",
    "de_mirage",
    "de_inferno",
    "de_nuke",
    "de_train",
    "de_ancient",
    "de_anubis",
    "de_overpass",
    "de_vertigo",
    "cs_office",
    "cs_italy",
    "de_cbble",
    "de_cache",
    "ar_baggage",
    "ar_pool_day",
    "other_maps",
)

MAP_LABELS: dict[str, str] = {
    "de_dust": "Dust II",
    "de_mirage": "Mirage",
    "de_inferno": "Inferno",
    "de_nuke": "Nuke",
    "de_train": "Train",
    "de_ancient": "Ancient",
    "de_anubis": "Anubis",
    "de_overpass": "Overpass",
    "de_vertigo": "Vertigo",
    "cs_office": "Office",
    "cs_italy": "Italy",
    "de_cbble": "Cobblestone",
    "de_cache": "Cache",
    "ar_baggage": "Baggage",
    "ar_pool_day": "Pool Day",
    "other_maps": "Other Maps",
}

CATEGORY_LABELS: dict[str, str] = {**FEATURED_LABELS, **THEME_LABELS, **MAP_LABELS}

SCROLLBAR_GRAB = 12.0  # strip width at a column's right edge (before UI scale) that grabs its scrollbar

_EXCLUDED_PATH_PARTS: tuple[str, ...] = (
    "/characters/",
    "/weapons/",
    "/player/",
    "/arms/",
    "skybox",
)

_MAP_EXCLUDED_PARTS: tuple[str, ...] = (
    "/entities/",
    "/worldnodes/",
)

_TECHNICAL_RE = re.compile(
    r"(?:_lod\d+|_gib|_broken|_shatter|_debris|_destruct|_collision|_phys|_proxy|_clip|_blocker|_temp|_test|_placeholder|_distant|_card|_2d|_sky)(?:$|[^a-z])",
    re.IGNORECASE,
)

# Map prefix aliases -> canonical MAP_CATEGORIES key.
_MAP_PREFIX_ALIASES: tuple[tuple[str, str], ...] = (
    ("de_dust2", "de_dust"),
    ("de_dust", "de_dust"),
    ("hr_dust", "de_dust"),
    ("de_mirage", "de_mirage"),
    ("de_inferno", "de_inferno"),
    ("hr_inferno", "de_inferno"),
    ("de_nuke", "de_nuke"),
    ("hr_nuke", "de_nuke"),
    ("de_train", "de_train"),
    ("hr_train", "de_train"),
    ("de_ancient", "de_ancient"),
    ("de_anubis", "de_anubis"),
    ("de_overpass", "de_overpass"),
    ("hr_overpass", "de_overpass"),
    ("de_vertigo", "de_vertigo"),
    ("hr_vertigo", "de_vertigo"),
    ("cs_office", "cs_office"),
    ("hr_office", "cs_office"),
    ("cs_italy", "cs_italy"),
    ("hr_italy", "cs_italy"),
    ("de_cbble", "de_cbble"),
    ("de_cobble", "de_cbble"),
    ("de_cache", "de_cache"),
    ("ar_baggage", "ar_baggage"),
    ("ar_pool_day", "ar_pool_day"),
    ("pool_day", "ar_pool_day"),
)

_THEME_FOLDER_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("props_crates", "crates", "props_containers"), "crates"),
    (("props_vehicles", "vehicles"), "vehicles"),
    (("props_foliage", "foliage", "props_trees", "props_plants"), "foliage"),
    (("props_interiors", "props_furniture", "props_office", "interiors", "furniture"), "interiors"),
    (("props_urban", "props_street", "props_industrial", "props_rooftop", "props_equipment", "props_pipes", "props_signs"), "urban"),
    (("inventory_items", "props_trophies", "trophies"), "inventory"),
    (("props_food", "props_kitchen", "props_clutter", "props_junk"), "food"),
)

_THEME_KEYWORD_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:^|[/_-])(crate|barrel|pallet|cardboard|box|container|sandbag|barricade)(?:$|[/_0-9-])"), "crates"),
    (re.compile(r"(?:^|[/_-])(vehicle|car|truck|van|bus|forklift|tractor|boat|helicopter|chopper|airplane|jet|suv|sedan|taxi|police_car|ambulance|bike|bicycle|motorcycle|trailer)(?:$|[/_0-9-])"), "vehicles"),
    (re.compile(r"(?:^|[/_-])(tree|bush|foliage|plant|fern|palm|ivy|grass|shrub|hedge|flower|vine|pine|oak|cypress|olive_tree|cactus|pot_plant)(?:$|[/_0-9-])"), "foliage"),
    (re.compile(r"(?:^|[/_-])(chair|table|desk|sofa|couch|bed|lamp|cabinet|shelf|bookshelf|bookcase|monitor|computer|keyboard|laptop|couch|bench|stool|wardrobe|dresser|curtain|rug|carpet|sink|toilet|bathtub|fridge|stove|oven|microwave|sofa|armchair|furniture|interior)(?:$|[/_0-9-])"), "interiors"),
    (re.compile(r"(?:^|[/_-])(trophy|medal|coin|capsule|pin|keychain|stattrak|inventory|patch|pass|souvenir|collectible)(?:$|[/_0-9-])"), "inventory"),
    (re.compile(r"(?:^|[/_-])(food|fruit|bottle|soda|mug|cup|plate|pizza|bread|coffee|snack|drink|wine|beer|can|apple|orange|banana|watermelon|melon|bowl|pot|pan|kettle|teacup)(?:$|[/_0-9-])"), "food"),
    (re.compile(r"(?:^|[/_-])(street|sign|pole|hydrant|dumpster|trash|garbage|fence|pipe|vent|ac_unit|aircon|antenna|generator|industrial|urban|traffic|bollard|lamppost|streetlight|mailbox|manhole|scaffolding|cone|barrier|ladder|electrical|transformer)(?:$|[/_0-9-])"), "urban"),
)

_ACRONYMS: dict[str, str] = {
    "ac": "AC",
    "atm": "ATM",
    "c4": "C4",
    "ct": "CT",
    "cs": "CS",
    "cs2": "CS2",
    "de": "DE",
    "hd": "HD",
    "hr": "HR",
    "hvac": "HVAC",
    "id": "ID",
    "led": "LED",
    "pc": "PC",
    "suv": "SUV",
    "tv": "TV",
    "ui": "UI",
}


@dataclass(frozen=True)
class WorldProp:
    """One CS2 prop entry in the Prop Browser (world prop, curated utility, or chicken/skin)."""

    key: str
    label: str
    model_path: str
    package: str
    group: str  # "featured" | "theme" | "map"
    category: str
    subcategory: str = ""
    is_technical: bool = False
    search_text: str = ""
    prop_kind: str = ""  # "" | "utility" | "chicken"
    curated_key: str = ""
    material_path: str = ""

    def __post_init__(self) -> None:
        if not self.search_text:
            cat_label = CATEGORY_LABELS.get(self.category, self.category)
            pkg = self.package[:-4] if self.package.endswith(".vpk") else self.package
            mat_stem = self.material_path.rsplit("/", 1)[-1].removesuffix(".vmat_c").removesuffix(".vmat") if self.material_path else ""
            text = f"{self.label} {self.category} {cat_label} {self.subcategory} {self.key} {pkg} {self.prop_kind} {self.curated_key} {mat_stem}".lower()
            object.__setattr__(self, "search_text", text)

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS.get(self.category, self.category.replace("_", " ").title())

    def to_dict(self) -> dict:
        row = {
            "key": self.key,
            "label": self.label,
            "model_path": self.model_path,
            "package": self.package,
            "group": self.group,
            "category": self.category,
            "subcategory": self.subcategory,
            "is_technical": self.is_technical,
        }
        if self.prop_kind:
            row["prop_kind"] = self.prop_kind
        if self.curated_key:
            row["curated_key"] = self.curated_key
        if self.material_path:
            row["material_path"] = self.material_path
        return row

    @classmethod
    def from_dict(cls, data: dict) -> WorldProp:
        return cls(
            key=str(data["key"]),
            label=str(data["label"]),
            model_path=str(data["model_path"]),
            package=str(data.get("package", "")),
            group=str(data.get("group", "theme")),
            category=str(data.get("category", "generic")),
            subcategory=str(data.get("subcategory", "")),
            is_technical=bool(data.get("is_technical", False)),
            prop_kind=str(data.get("prop_kind", "")),
            curated_key=str(data.get("curated_key", "")),
            material_path=str(data.get("material_path", "")),
        )


@dataclass(frozen=True)
class BrowseNode:
    """One row in the left category tree."""

    key: str
    label: str
    depth: int
    group: str = ""  # "", "featured", "theme", "map"

    def holds(self, item: WorldProp) -> bool:
        if self.key == ALL_NODE:
            return True
        if self.key == THEMES_NODE:
            return item.group == "theme"
        if self.key == MAPS_NODE:
            return item.group == "map"
        return item.category == self.key


def normalize_model_path(model_path: str) -> str:
    """Normalize a VPK model path to lowercase forward-slash `.vmdl_c`."""
    norm = model_path.replace("\\", "/").strip().lstrip("/")
    if norm.lower().endswith(".vmdl"):
        norm += "_c"
    return norm


def normalize_material_path(material_path: str) -> str:
    """Normalize a VPK material path to forward-slash `.vmat_c` (or '' when empty)."""
    norm = str(material_path or "").replace("\\", "/").strip().lstrip("/")
    if not norm:
        return ""
    if norm.lower().endswith(".vmat"):
        norm += "_c"
    return norm


def prop_cache_digest(model_path: str, material_path: str = "") -> str:
    """Deterministic 16-char SHA1 digest for a prop model (and optional override material)."""
    norm = normalize_model_path(model_path).lower()
    mat = normalize_material_path(material_path).lower()
    seed = f"{norm}|{mat}" if mat else norm
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]


def prop_thumb_name(model_path: str, material_path: str = "") -> str:
    """Deterministic `<sha1[:16]>.png` cache filename for a prop's 3D thumbnail."""
    return f"{prop_cache_digest(model_path, material_path)}.png"


def prop_blend_name(model_path: str) -> str:
    """Deterministic `<sha1[:16]>_v<N>.blend` cache filename for a prop's binary asset library."""
    return f"{prop_cache_digest(model_path)}_v{PROP_LIB_VERSION}.blend"


def clean_prop_label(model_path: str) -> str:
    """Turn a CS2 model filename into a clean, human-readable title."""
    norm = model_path.replace("\\", "/")
    stem = norm.rsplit("/", 1)[-1]
    if stem.lower().endswith(".vmdl_c"):
        stem = stem[:-7]
    elif stem.lower().endswith(".vmdl"):
        stem = stem[:-5]
    # Strip noisy leading prefixes like hr_ or prop_ when followed by a descriptive word.
    low = stem.lower()
    for prefix in ("hr_", "prop_", "props_"):
        if low.startswith(prefix) and len(stem) > len(prefix) + 2:
            stem = stem[len(prefix) :]
            low = stem.lower()
            break
    tokens = [tok for tok in re.split(r"[_\-\s.]+", stem) if tok]
    if not tokens:
        return stem or "World Prop"
    words: list[str] = []
    for tok in tokens:
        tl = tok.lower()
        if tl in _ACRONYMS:
            words.append(_ACRONYMS[tl])
        elif tok.isdigit():
            words.append(tok)
        else:
            words.append(tok[:1].upper() + tok[1:].lower())
    return " ".join(words)


def is_technical_prop(model_path: str) -> bool:
    """True when `model_path` is an LOD, gib, collision proxy, debris, or technical helper."""
    norm = model_path.replace("\\", "/").lower()
    stem = norm.rsplit("/", 1)[-1].removesuffix(".vmdl_c").removesuffix(".vmdl")
    if _TECHNICAL_RE.search(stem):
        return True
    if "/dev/" in norm or "/skybox/" in norm or "/collision/" in norm:
        return True
    return False


def _is_excluded_prop(norm_lower: str, *, from_map_vpk: bool = False) -> bool:
    if not norm_lower.startswith("models/") or not norm_lower.endswith(".vmdl_c"):
        return True
    for marker in _EXCLUDED_PATH_PARTS:
        if marker in norm_lower:
            return True
    if from_map_vpk:
        for marker in _MAP_EXCLUDED_PARTS:
            if marker in norm_lower:
                return True
    return False


def _map_category_from_name(name: str) -> str | None:
    low = name.lower()
    for prefix, canonical in _MAP_PREFIX_ALIASES:
        if prefix in low:
            return canonical
    return None


def classify_prop(model_path: str, package: str = "") -> tuple[str, str, str]:
    """Classify a CS2 world prop into `(group, category, subcategory)`."""
    norm = model_path.replace("\\", "/").lower()
    parts = norm.split("/")
    # Subcategory is the immediate parent folder (excluding generic 'models'/'props').
    subcategory = ""
    if len(parts) >= 3:
        parent = parts[-2]
        if parent not in {"models", "props"}:
            subcategory = parent

    # 1. Explicit theme folders under models/props_* or models/inventory_items/.
    for folder_names, theme_cat in _THEME_FOLDER_RULES:
        if any(folder in parts for folder in folder_names):
            return ("theme", theme_cat, subcategory)

    # 2. Explicit map folder inside the path (e.g. models/props/de_dust/..., models/de_overpass/...).
    for segment in parts[1:-1]:
        mapped = _map_category_from_name(segment)
        if mapped is not None:
            return ("map", mapped, subcategory)

    # 3. Map-exclusive prop from a map VPK (e.g. ar_pool_day.vpk).
    if package:
        pkg_stem = package.lower().removesuffix(".vpk")
        mapped = _map_category_from_name(pkg_stem)
        if mapped is not None:
            return ("map", mapped, subcategory or pkg_stem)
        return ("map", "other_maps", subcategory or pkg_stem)

    # 4. Path has another map prefix (de_*, cs_*, ar_*, dz_*, gd_*).
    for segment in parts[1:-1]:
        if re.match(r"^(?:de|cs|ar|dz|gd)_[a-z0-9_]+$", segment):
            return ("map", "other_maps", subcategory or segment)

    # 5. Theme keyword match on path / stem.
    for pattern, theme_cat in _THEME_KEYWORD_RULES:
        if pattern.search(norm):
            return ("theme", theme_cat, subcategory)

    return ("theme", "generic", subcategory)


def _entry_paths(raw_entries: Iterable) -> list[str]:
    out: list[str] = []
    for entry in raw_entries:
        if isinstance(entry, str):
            out.append(entry)
        else:
            path = getattr(entry, "path", None)
            if isinstance(path, str):
                out.append(path)
    return out


def _build_featured_props(
    all_paths: list[str],
) -> tuple[list[WorldProp], set[str]]:
    """Build curated Utility & Gear and Chickens & Skins items, returning `(items, claimed_model_keys)`."""
    pkg_entries = [PackageEntry(path=p, size=0) for p in all_paths]
    curated = props_core.resolve_props(pkg_entries)
    skins = props_core.discover_chicken_skins(pkg_entries)

    featured: list[WorldProp] = []
    claimed_keys: set[str] = set()
    curated_by_key = {p.key: p for p in curated}

    # 1. Utility & Gear (10 curated utility/gear props).
    for prop in curated:
        if not props_core.is_utility_prop(prop):
            continue
        low = prop.model.replace("\\", "/").lstrip("/").lower()
        key = low[:-2] if low.endswith("_c") else low
        claimed_keys.add(key)
        featured.append(
            WorldProp(
                key=f"curated:{prop.key}",
                label=prop.label,
                model_path=prop.model,
                package="",
                group="featured",
                category=UTILITY_NODE,
                subcategory=prop.kind,
                is_technical=False,
                prop_kind=props_core.KIND_UTILITY,
                curated_key=prop.key,
            )
        )

    # 2. Chickens & Skins: curated base chickens, extra chicken world props, and all discovered CS2 chicken skins.
    for prop in curated:
        if not props_core.is_chicken_prop(prop):
            continue
        low = prop.model.replace("\\", "/").lstrip("/").lower()
        key = low[:-2] if low.endswith("_c") else low
        claimed_keys.add(key)
        featured.append(
            WorldProp(
                key=f"curated:{prop.key}",
                label=prop.label,
                model_path=prop.model,
                package="",
                group="featured",
                category=CHICKENS_NODE,
                subcategory="Base Model",
                is_technical=False,
                prop_kind=props_core.KIND_CHICKEN,
                curated_key=prop.key,
            )
        )

    paths_lower = {p.replace("\\", "/").lstrip("/").lower(): p.replace("\\", "/").lstrip("/") for p in all_paths}
    for rel_path, label, subcat in _EXTRA_CHICKEN_MODELS:
        actual = paths_lower.get(rel_path.lower())
        if not actual:
            continue
        low = actual.lower()
        key = low[:-2] if low.endswith("_c") else low
        if key in claimed_keys:
            continue
        claimed_keys.add(key)
        featured.append(
            WorldProp(
                key=key,
                label=label,
                model_path=actual,
                package="",
                group="featured",
                category=CHICKENS_NODE,
                subcategory=subcat,
                is_technical=False,
                prop_kind=props_core.KIND_CHICKEN,
            )
        )

    for skin in skins:
        breed_prop = curated_by_key.get(skin.breed_key)
        if breed_prop is None:
            continue
        featured.append(
            WorldProp(
                key=f"chicken_skin:{skin.key}",
                label=skin.label,
                model_path=breed_prop.model,
                package="",
                group="featured",
                category=CHICKENS_NODE,
                subcategory=skin.breed_label,
                is_technical=False,
                prop_kind=props_core.KIND_CHICKEN,
                curated_key=skin.breed_key,
                material_path=skin.material_path,
            )
        )

    return featured, claimed_keys


def scan_world_props(
    main_package: Path,
    maps_dir: Path | None = None,
    *,
    main_entries: Iterable | Callable[[], Iterable] | None = None,
) -> list[WorldProp]:
    """Scan `pak01_dir.vpk` and optional `maps/*.vpk` for every CS2 prop (curated Utility, Chickens & Skins, and world props).

    Skips character, weapon, player, arms, and skybox models, and skips Hammer
    `entities/` and `worldnodes/` brush chunks from map VPKs.
    """
    main_pkg = Path(main_package)
    if main_entries is None:
        raw_models = vpk.list_entries(main_pkg, path_filter="models/", extensions="vmdl_c")
        raw_weapons = vpk.list_entries(main_pkg, path_filter="weapons/models/", extensions="vmdl_c")
        raw_chicken_mats = vpk.list_entries(main_pkg, path_filter=props_core.CHICKEN_MATERIALS_PREFIX, extensions="vmat_c")
        raw_main_paths = _entry_paths(raw_models)
        featured_paths = raw_main_paths + _entry_paths(raw_weapons) + _entry_paths(raw_chicken_mats)
    else:
        raw_main = main_entries() if callable(main_entries) else main_entries
        raw_main_paths = _entry_paths(raw_main)
        featured_paths = raw_main_paths

    props: list[WorldProp] = []
    featured, claimed_keys = _build_featured_props(featured_paths)
    props.extend(featured)
    seen_keys: set[str] = set(claimed_keys)
    seen_keys.update(it.key for it in featured)

    for rel_path in raw_main_paths:
        norm = rel_path.replace("\\", "/").lstrip("/")
        low = norm.lower()
        if _is_excluded_prop(low, from_map_vpk=False):
            continue
        key = low[:-2] if low.endswith("_c") else low
        if key in seen_keys:
            continue
        seen_keys.add(key)
        group, category, subcategory = classify_prop(norm, package="")
        props.append(
            WorldProp(
                key=key,
                label=clean_prop_label(norm),
                model_path=norm,
                package="",
                group=group,
                category=category,
                subcategory=subcategory,
                is_technical=is_technical_prop(norm),
            )
        )

    if maps_dir is not None:
        maps_path = Path(maps_dir)
        if maps_path.is_dir():
            for map_vpk in sorted(maps_path.glob("*.vpk"), key=lambda p: p.name.casefold()):
                if map_vpk.name.lower().endswith("_dir.vpk") or not vpk.is_vpk(map_vpk):
                    continue
                try:
                    map_entries = vpk.list_entries(map_vpk, path_filter="models/", extensions="vmdl_c")
                except (vpk.VpkError, OSError):
                    continue
                pkg_name = map_vpk.name
                for entry in map_entries:
                    norm = entry.path.replace("\\", "/").lstrip("/")
                    low = norm.lower()
                    if _is_excluded_prop(low, from_map_vpk=True):
                        continue
                    key = low[:-2] if low.endswith("_c") else low
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    group, category, subcategory = classify_prop(norm, package=pkg_name)
                    props.append(
                        WorldProp(
                            key=key,
                            label=clean_prop_label(norm),
                            model_path=norm,
                            package=pkg_name,
                            group=group,
                            category=category,
                            subcategory=subcategory,
                            is_technical=is_technical_prop(norm),
                        )
                    )

    featured_order = {it.key: idx for idx, it in enumerate(featured)}

    def _sort_key(item: WorldProp):
        if item.group == "featured":
            return (0, featured_order.get(item.key, 9999), item.label.casefold(), item.key)
        return (1, 0, item.label.casefold(), item.key)

    props.sort(key=_sort_key)
    return props


def _source_signature(main_package: Path, maps_dir: Path | None) -> dict:
    try:
        st = Path(main_package).stat()
        main_sig = [st.st_mtime_ns, st.st_size]
    except OSError:
        main_sig = [0, 0]
    maps_sig: list = []
    if maps_dir is not None:
        mp = Path(maps_dir)
        if mp.is_dir():
            try:
                vpks = sorted(p.name for p in mp.glob("*.vpk"))
                maps_sig = [len(vpks), mp.stat().st_mtime_ns]
            except OSError:
                maps_sig = []
    return {"main": main_sig, "maps": maps_sig}


def load_or_build_catalogue(
    main_package: Path,
    maps_dir: Path | None,
    cache_file: Path,
    *,
    main_entries: Iterable | Callable[[], Iterable] | None = None,
) -> list[WorldProp]:
    """Load the cached world prop catalogue JSON or build and cache it atomically."""
    cache_path = Path(cache_file)
    sig = _source_signature(Path(main_package), maps_dir)
    if cache_path.is_file():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(payload, dict)
                and payload.get("version") == CATALOGUE_VERSION
                and payload.get("sig") == sig
                and isinstance(payload.get("items"), list)
            ):
                return [WorldProp.from_dict(raw) for raw in payload["items"]]
        except (OSError, ValueError, KeyError, TypeError):
            pass

    items = scan_world_props(main_package, maps_dir, main_entries=main_entries)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = proc.temp_name(cache_path)
        payload = {
            "version": CATALOGUE_VERSION,
            "sig": sig,
            "items": [item.to_dict() for item in items],
        }
        tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        proc.replace_file(tmp, cache_path)
    except OSError:
        pass
    return items


def build_tree(items: list[WorldProp] | None = None) -> list[BrowseNode]:
    """Build the left category tree: All Props, Utility & Gear, Chickens & Skins, Themes, and Maps."""
    nodes: list[BrowseNode] = [
        BrowseNode(ALL_NODE, "All Props", 0),
        BrowseNode(UTILITY_NODE, FEATURED_LABELS[UTILITY_NODE], 0, group="featured"),
        BrowseNode(CHICKENS_NODE, FEATURED_LABELS[CHICKENS_NODE], 0, group="featured"),
        BrowseNode(THEMES_NODE, "Themes", 0, group="theme"),
    ]
    for cat in THEME_CATEGORIES:
        nodes.append(BrowseNode(cat, THEME_LABELS[cat], 1, group="theme"))
    nodes.append(BrowseNode(MAPS_NODE, "Maps", 0, group="map"))
    for cat in MAP_CATEGORIES:
        nodes.append(BrowseNode(cat, MAP_LABELS[cat], 1, group="map"))
    return nodes


def matches(item: WorldProp, query: str) -> bool:
    """Every whitespace-separated word of `query` appears somewhere in `item.search_text`."""
    words = query.lower().split()
    if not words:
        return True
    haystack = item.search_text
    if len(words) == 1:
        return words[0] in haystack
    return all(word in haystack for word in words)


def filter_props(
    items: list[WorldProp],
    node: BrowseNode,
    query: str = "",
    *,
    show_technical: bool = False,
) -> list[WorldProp]:
    """Return props belonging to `node` matching `query` in < 15 ms even at 13,500+ items."""
    words = query.lower().split()
    node_key = node.key

    if node_key == ALL_NODE:
        if not words:
            return list(items) if show_technical else [it for it in items if not it.is_technical]
        if len(words) == 1:
            w0 = words[0]
            if show_technical:
                return [it for it in items if w0 in it.search_text]
            return [it for it in items if not it.is_technical and w0 in it.search_text]
        if show_technical:
            return [it for it in items if all(w in it.search_text for w in words)]
        return [it for it in items if not it.is_technical and all(w in it.search_text for w in words)]

    if node_key == THEMES_NODE:
        if not words:
            if show_technical:
                return [it for it in items if it.group == "theme"]
            return [it for it in items if not it.is_technical and it.group == "theme"]
        if len(words) == 1:
            w0 = words[0]
            if show_technical:
                return [it for it in items if it.group == "theme" and w0 in it.search_text]
            return [it for it in items if not it.is_technical and it.group == "theme" and w0 in it.search_text]
        if show_technical:
            return [it for it in items if it.group == "theme" and all(w in it.search_text for w in words)]
        return [it for it in items if not it.is_technical and it.group == "theme" and all(w in it.search_text for w in words)]

    if node_key == MAPS_NODE:
        if not words:
            if show_technical:
                return [it for it in items if it.group == "map"]
            return [it for it in items if not it.is_technical and it.group == "map"]
        if len(words) == 1:
            w0 = words[0]
            if show_technical:
                return [it for it in items if it.group == "map" and w0 in it.search_text]
            return [it for it in items if not it.is_technical and it.group == "map" and w0 in it.search_text]
        if show_technical:
            return [it for it in items if it.group == "map" and all(w in it.search_text for w in words)]
        return [it for it in items if not it.is_technical and it.group == "map" and all(w in it.search_text for w in words)]

    if not words:
        if show_technical:
            return [it for it in items if it.category == node_key]
        return [it for it in items if not it.is_technical and it.category == node_key]
    if len(words) == 1:
        w0 = words[0]
        if show_technical:
            return [it for it in items if it.category == node_key and w0 in it.search_text]
        return [it for it in items if not it.is_technical and it.category == node_key and w0 in it.search_text]
    if show_technical:
        return [it for it in items if it.category == node_key and all(w in it.search_text for w in words)]
    return [it for it in items if not it.is_technical and it.category == node_key and all(w in it.search_text for w in words)]


def counts(
    items: list[WorldProp],
    tree: list[BrowseNode],
    query: str = "",
    *,
    show_technical: bool = False,
) -> dict[str, int]:
    """Single-pass O(N) count of matching props per tree node."""
    words = query.lower().split()
    total = 0
    themes = 0
    maps = 0
    by_cat: dict[str, int] = {}

    if not words:
        if show_technical:
            for it in items:
                total += 1
                if it.group == "theme":
                    themes += 1
                elif it.group == "map":
                    maps += 1
                cat = it.category
                by_cat[cat] = by_cat.get(cat, 0) + 1
        else:
            for it in items:
                if it.is_technical:
                    continue
                total += 1
                if it.group == "theme":
                    themes += 1
                elif it.group == "map":
                    maps += 1
                cat = it.category
                by_cat[cat] = by_cat.get(cat, 0) + 1
    elif len(words) == 1:
        w0 = words[0]
        for it in items:
            if not show_technical and it.is_technical:
                continue
            if w0 not in it.search_text:
                continue
            total += 1
            if it.group == "theme":
                themes += 1
            elif it.group == "map":
                maps += 1
            cat = it.category
            by_cat[cat] = by_cat.get(cat, 0) + 1
    else:
        for it in items:
            if not show_technical and it.is_technical:
                continue
            text = it.search_text
            if not all(w in text for w in words):
                continue
            total += 1
            if it.group == "theme":
                themes += 1
            elif it.group == "map":
                maps += 1
            cat = it.category
            by_cat[cat] = by_cat.get(cat, 0) + 1

    out: dict[str, int] = {}
    for node in tree:
        k = node.key
        if k == ALL_NODE:
            out[k] = total
        elif k == THEMES_NODE:
            out[k] = themes
        elif k == MAPS_NODE:
            out[k] = maps
        else:
            out[k] = by_cat.get(k, 0)
    return out


# Layout. Coordinates are pixels from the region's bottom-left corner, as Blender gives them.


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
class Layout:
    scale: float
    panel: Rect
    header: Rect
    close: Rect
    tree: Rect
    search: Rect
    list: Rect
    preview: Rect
    stage: Rect  # dedicated pure-black, gridless 3D thumbnail preview stage
    caption: Rect  # prop title, category, package, and path block
    snap_toggle: Rect  # "Snap Floor" toggle
    link_toggle: Rect  # "Link Cache" toggle
    tech_toggle: Rect  # "Technical" toggle
    import_cursor_btn: Rect  # "Import at Cursor" button (keeps browser open)
    import_close_btn: Rect  # "Import & Close" button
    footer: Rect
    row: float
    pad: float
    text: float
    small: float
    title: float
    main: Rect = Rect(0.0, 0.0, 0.0, 0.0)
    gap: float = 10.0


BrowseLayout = Layout


def compute_layout(
    width: float,
    height: float,
    scale: float = 1.0,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> Layout:
    """Place the CS2 World Prop Browser as tightly unified floating islands, dodging Region Overlap chrome."""
    s = max(0.5, float(scale))
    pad = round(12 * s)
    gap = round(10 * s)
    margin = round(24 * s)
    left, bottom, right, top = covered
    if width - left - right < 640 * s:
        left = right = 0.0
    room_w = max(0.0, width - left - right)
    room_h = max(0.0, height - bottom - top)
    panel_w = max(0.0, min(room_w - 2 * margin, round(1220 * s)))
    panel_h = max(0.0, min(room_h - 2 * margin, round(690 * s)))
    panel = Rect(
        round(left + (room_w - panel_w) / 2),
        round(bottom + (room_h - panel_h) / 2),
        panel_w,
        panel_h,
    )
    header_h = round(42 * s)
    footer_h = round(22 * s)
    footer_gap = round(8 * s)
    header = Rect(panel.x, panel.top - header_h, panel.w, header_h)
    footer = Rect(panel.x, panel.y, panel.w, footer_h)

    close_sz = min(round(28 * s), max(16.0, header.h - round(10 * s)))
    close = Rect(header.right - pad - close_sz, header.y + round((header.h - close_sz) / 2), close_sz, close_sz)

    mid_y = footer.top + footer_gap
    mid_h = max(0.0, header.y - gap - mid_y)
    preview_w = min(round(430 * s), panel.w * 0.36)
    main_w = max(0.0, panel.w - preview_w - gap)
    main = Rect(panel.x, mid_y, main_w, mid_h)
    preview = Rect(main.right + gap, mid_y, preview_w, mid_h)

    # Align header search left edge cleanly with the right preview stage (`preview.x + pad`).
    search_h = min(round(26 * s), max(16.0, header.h - round(12 * s)))
    search_right = close.x - round(10 * s)
    search_x = min(preview.x + pad, max(header.x + pad, search_right - round(140 * s)))
    search = Rect(
        max(header.x + pad, search_x),
        header.y + round((header.h - search_h) / 2),
        max(40.0, search_right - max(header.x + pad, search_x)),
        search_h,
    )

    inner_y = main.y + pad
    inner_h = max(0.0, main.h - 2 * pad)
    gutter = round(16 * s)
    tree_w = min(round(212 * s), max(round(110 * s), (main.w - 2 * pad - gutter) * 0.30))
    list_w = max(0.0, main.w - 2 * pad - tree_w - gutter)

    tree = Rect(main.x + pad, inner_y, tree_w, inner_h)
    item_list = Rect(tree.right + gutter, inner_y, list_w, inner_h)

    inner_x = preview.x + pad
    inner_w = max(0.0, preview.w - 2 * pad)

    btn_h = round(32 * s)
    btn_gap = round(8 * s)
    btn_y = preview.y + pad
    cursor_w = max(0.0, (inner_w - btn_gap) * 0.50)
    close_w = max(0.0, inner_w - btn_gap - cursor_w)
    import_cursor_btn = Rect(inner_x, btn_y, cursor_w, btn_h)
    import_close_btn = Rect(import_cursor_btn.right + btn_gap, btn_y, close_w, btn_h)

    toggle_h = round(24 * s)
    toggle_y = btn_y + btn_h + round(8 * s)
    toggle_gap = round(6 * s)
    toggle_w = max(0.0, (inner_w - 2 * toggle_gap) / 3.0)
    snap_toggle = Rect(inner_x, toggle_y, toggle_w, toggle_h)
    link_toggle = Rect(snap_toggle.right + toggle_gap, toggle_y, toggle_w, toggle_h)
    tech_toggle = Rect(
        link_toggle.right + toggle_gap,
        toggle_y,
        max(0.0, inner_w - 2 * toggle_gap - 2 * toggle_w),
        toggle_h,
    )

    controls_top = toggle_y + toggle_h + round(10 * s)
    avail_h = max(0.0, preview.top - pad - controls_top)
    # Snug 3-line metadata height (~68px) so the 3D prop stage fills the upper inspector with zero dead void.
    caption_h = min(avail_h * 0.24, round(68 * s))
    stage_gap = round(12 * s) if avail_h > caption_h + round(32 * s) else 0.0
    stage_h = max(0.0, avail_h - caption_h - stage_gap)
    stage_y = preview.top - pad - stage_h
    stage = Rect(inner_x, stage_y, inner_w, stage_h)
    caption = Rect(inner_x, controls_top, inner_w, max(0.0, stage.y - stage_gap - controls_top))

    return Layout(
        scale=s,
        panel=panel,
        header=header,
        close=close,
        tree=tree,
        search=search,
        list=item_list,
        preview=preview,
        stage=stage,
        caption=caption,
        snap_toggle=snap_toggle,
        link_toggle=link_toggle,
        tech_toggle=tech_toggle,
        import_cursor_btn=import_cursor_btn,
        import_close_btn=import_close_btn,
        footer=footer,
        row=round(26 * s),
        pad=pad,
        text=round(12 * s),
        small=round(10 * s),
        title=round(14 * s),
        main=main,
        gap=gap,
    )


layout = compute_layout


def max_scroll(rows: int, row: float, view: Rect) -> float:
    return max(0.0, rows * row - view.h)


def clamp_scroll(scroll: float, rows: int, row: float, view: Rect) -> float:
    return min(max(0.0, scroll), max_scroll(rows, row, view))


def thumb(view: Rect, row: float, scroll: float, rows: int, scale: float) -> Rect | None:
    """The scrollbar thumb of a column, or None when everything fits."""
    total = rows * row
    if total <= view.h or view.h <= 0:
        return None
    h = max(20.0 * scale, view.h * view.h / total)
    y = view.top - h - (view.h - h) * scroll / max(1.0, total - view.h)
    return Rect(view.right - SCROLLBAR_GRAB * scale, y, SCROLLBAR_GRAB * scale, h)


def scroll_for_thumb(view: Rect, row: float, rows: int, scale: float, thumb_top: float) -> float:
    """The scroll that puts the top of a column's thumb at this height."""
    bar = thumb(view, row, 0.0, rows, scale)
    if bar is None:
        return 0.0
    travel = view.h - bar.h
    part = (view.top - thumb_top) / travel if travel > 0 else 0.0
    return clamp_scroll(part * max_scroll(rows, row, view), rows, row, view)


def row_at(view: Rect, row: float, scroll: float, rows: int, py: float) -> int:
    """The row under a height in a scrolled column, or -1."""
    if row <= 0:
        return -1
    index = int((view.top - py + scroll) // row)
    return index if 0 <= index < rows else -1


def row_rect(view: Rect, row: float, scroll: float, index: int) -> Rect:
    return Rect(view.x, view.top - (index + 1) * row + scroll, view.w, row)


def scroll_to_show(scroll: float, index: int, row: float, view: Rect) -> float:
    """Scroll just enough to show a row moved to with the keyboard."""
    top, bottom = index * row, (index + 1) * row
    if top < scroll:
        return top
    if bottom > scroll + view.h:
        return bottom - view.h
    return scroll


def hit_test(
    lay: Layout,
    x: float,
    y: float,
    tree_rows: int = 0,
    tree_scroll: float = 0.0,
    list_rows: int = 0,
    list_scroll: float = 0.0,
    *,
    has_selection: bool = True,
) -> tuple[str, int]:
    """Identify what is under `(x, y)` in the CS2 World Prop Browser."""
    if not lay.panel.contains(x, y):
        return ("outside", -1)
    if lay.close.contains(x, y):
        return ("close", -1)
    for name, view, rows, scroll in (
        ("tree", lay.tree, tree_rows, tree_scroll),
        ("list", lay.list, list_rows, list_scroll),
    ):
        if (
            view.contains(x, y)
            and x >= view.right - SCROLLBAR_GRAB * lay.scale
            and thumb(view, lay.row, scroll, rows, lay.scale)
        ):
            return (f"{name}_bar", -1)
    if lay.tree.contains(x, y):
        index = row_at(lay.tree, lay.row, tree_scroll, tree_rows, y)
        return ("tree", index) if index >= 0 else ("panel", -1)
    if lay.search.contains(x, y):
        return ("search", -1)
    if lay.list.contains(x, y):
        index = row_at(lay.list, lay.row, list_scroll, list_rows, y)
        return ("list", index) if index >= 0 else ("panel", -1)
    if lay.snap_toggle.contains(x, y):
        return ("snap_floor", -1)
    if lay.link_toggle.contains(x, y):
        return ("link_cache", -1)
    if lay.tech_toggle.contains(x, y):
        return ("show_technical", -1)
    if has_selection and lay.import_cursor_btn.contains(x, y):
        return ("import_cursor", -1)
    if has_selection and lay.import_close_btn.contains(x, y):
        return ("import_close", -1)
    if lay.preview.contains(x, y):
        return ("preview", -1)
    return ("panel", -1)


hit = hit_test
