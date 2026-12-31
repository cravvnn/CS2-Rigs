"""Pure-Python Visual 3D Map Browser model, 1080p screenshot resolver, layout, and hit testing.

Zero Blender or NumPy imports (`bpy`/`bmesh`/`mathutils`/`numpy` are never imported here);
cs2_rigs/map_browser.py draws what this module computes.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

# --------------------------------------------------------------------------- #
# Categories & Map Classification
# --------------------------------------------------------------------------- #

ALL_CATEGORY = "all"
CAT_ACTIVE_DUTY = "active_duty"
CAT_DEFUSAL_HOSTAGE = "defusal_hostage"
CAT_ARMS_RACE = "arms_race"
CAT_VANITY = "vanity"
CAT_WORKSHOP = "workshop"

CATEGORIES: tuple[tuple[str, str], ...] = (
    (ALL_CATEGORY, "All Maps"),
    (CAT_ACTIVE_DUTY, "Active Duty"),
    (CAT_DEFUSAL_HOSTAGE, "Defusal & Hostage"),
    (CAT_ARMS_RACE, "Arms Race & Other"),
    (CAT_VANITY, "Vanity Backdrops"),
    (CAT_WORKSHOP, "Workshop Maps"),
)

CATEGORY_LABELS: dict[str, str] = dict(CATEGORIES)
_CATEGORY_ORDER: dict[str, int] = {key: idx for idx, (key, _label) in enumerate(CATEGORIES)}

ACTIVE_DUTY_MAPS: frozenset[str] = frozenset(
    {
        "de_ancient",
        "de_anubis",
        "de_dust2",
        "de_inferno",
        "de_mirage",
        "de_nuke",
        "de_overpass",
        "de_train",
        "de_vertigo",
    }
)

_NICE_MAP_TITLES: dict[str, str] = {
    "de_ancient": "Ancient",
    "de_ancient_night": "Ancient (Night)",
    "de_anubis": "Anubis",
    "de_cache": "Cache",
    "de_cbble": "Cobblestone",
    "de_debris": "Debris",
    "de_dust2": "Dust II",
    "de_eldorado": "El Dorado",
    "de_inferno": "Inferno",
    "de_mirage": "Mirage",
    "de_nuke": "Nuke",
    "de_overpass": "Overpass",
    "de_poseidon": "Poseidon",
    "de_train": "Train",
    "de_vertigo": "Vertigo",
    "cs_italy": "Italy",
    "cs_office": "Office",
    "ar_baggage": "Baggage",
    "ar_pool_day": "Pool Day",
    "ar_shoots": "Shoots",
    "ar_shoots_night": "Shoots (Night)",
    "warehouse": "Warehouse",
}

_MAP_PREFIXES: tuple[str, ...] = ("de_", "cs_", "ar_", "dz_", "gd_", "fy_", "aim_")

SHOTS_1080P_PREFIX = "panorama/images/map_icons/screenshots/1080p/"
SHOTS_360P_PREFIX = "panorama/images/map_icons/screenshots/360p/"
OVERHEAD_PREFIX = "panorama/images/overheadmaps/"
SHOT_SUFFIX = "_png.vtex_c"
_SHOT_INDEX_RE = re.compile(r"^(?P<base>.+?)_(?P<idx>\d+)$")

SCROLLBAR_GRAB = 12.0


def is_vanity_map(name: str) -> bool:
    """True when `name` is a CS2 vanity menu backdrop or workshop preview stage."""
    low = str(name or "").strip().lower()
    return low.endswith("_vanity") or low.startswith("workshop_preview_")


def classify_map(name: str, source: str = "official") -> str:
    """Classify a CS2 map into one of the 5 Map Browser left-rail categories."""
    if str(source or "").strip().lower() == "workshop":
        return CAT_WORKSHOP
    low = str(name or "").strip().lower()
    if is_vanity_map(low):
        return CAT_VANITY
    if low in ACTIVE_DUTY_MAPS:
        return CAT_ACTIVE_DUTY
    if low.startswith(("de_", "cs_")):
        return CAT_DEFUSAL_HOSTAGE
    return CAT_ARMS_RACE


def _title_from_stem(stem: str) -> str:
    low = stem.lower()
    if low in _NICE_MAP_TITLES:
        return _NICE_MAP_TITLES[low]
    stripped = low
    for pref in _MAP_PREFIXES:
        if stripped.startswith(pref) and len(stripped) > len(pref):
            stripped = stripped[len(pref) :]
            break
    if stripped in _NICE_MAP_TITLES:
        return _NICE_MAP_TITLES[stripped]
    tokens = [tok for tok in re.split(r"[_\-\s]+", stripped) if tok]
    if not tokens:
        return stem
    return " ".join(tok.upper() if tok in {"cs", "cs2", "ii", "v2", "v3", "v4"} else tok[:1].upper() + tok[1:].lower() for tok in tokens)


def clean_map_label(name: str, *, source: str = "official") -> str:
    """Produce a clean display title like 'Dust II', 'Mirage', or 'Inferno (Vanity Backdrop)'."""
    raw = str(name or "").strip()
    if not raw:
        return "CS2 Map"
    low = raw.lower()
    if low.endswith("_vanity"):
        base = raw[: -len("_vanity")]
        return f"{_title_from_stem(base)} (Vanity Backdrop)"
    if low.startswith("workshop_preview_"):
        base = raw[len("workshop_preview_") :]
        for cand in (base, f"de_{base}", f"cs_{base}", f"ar_{base}"):
            if cand.lower() in _NICE_MAP_TITLES:
                return f"{_NICE_MAP_TITLES[cand.lower()]} (Workshop Preview)"
        return f"{_title_from_stem(base)} (Workshop Preview)"
    if low in _NICE_MAP_TITLES:
        return _NICE_MAP_TITLES[low]
    if str(source or "").lower() == "workshop":
        tokens = [tok for tok in re.split(r"[_\-\s]+", raw) if tok]
        if len(tokens) > 1 and tokens[0].lower() in {"de", "cs", "ar", "dz", "gd"}:
            tokens = tokens[1:]
        return " ".join(tok[:1].upper() + tok[1:] for tok in tokens) if tokens else raw
    return _title_from_stem(raw)


def screenshot_cache_key(vtex_path: str) -> str:
    """Deterministic 16-char SHA1 cache key matching `core.assetbrowse.econ_icon_key`."""
    norm = str(vtex_path or "").replace("\\", "/").strip().lstrip("/").lower()
    if not norm:
        return ""
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def screenshot_filename(vtex_path: str) -> str:
    """Deterministic `<sha1[:16]>.png` cache filename for an extracted map screenshot."""
    key = screenshot_cache_key(vtex_path)
    return f"{key}.png" if key else ""


# --------------------------------------------------------------------------- #
# VPK 1080p Screenshot & Radar Fallback Resolver
# --------------------------------------------------------------------------- #


def _iter_paths(entries: Iterable[Any]) -> Iterable[str]:
    for entry in entries:
        if isinstance(entry, str):
            yield entry
        else:
            p = getattr(entry, "path", None)
            if isinstance(p, str):
                yield p


@dataclass(frozen=True)
class MapScreenshotIndex:
    """Maps CS2 map names to ordered tuples of real `.vtex_c` 1080p screenshots (with 360p & radar fallbacks)."""

    shots_1080p: dict[str, tuple[str, ...]]
    shots_360p: dict[str, tuple[str, ...]]
    radars: dict[str, str]

    def _lookup_exact(self, key: str) -> tuple[str, ...]:
        low = key.lower()
        if low in self.shots_1080p:
            return self.shots_1080p[low]
        if low in self.shots_360p:
            return self.shots_360p[low]
        if low in self.radars:
            return (self.radars[low],)
        return ()

    def screenshots_for(self, map_name: str) -> tuple[str, ...]:
        """Resolve all available preview screenshots for `map_name` (hero angle first)."""
        low = str(map_name or "").strip().lower()
        if not low:
            return ()

        direct = self._lookup_exact(low)
        if direct:
            return direct

        # Vanity backdrops resolve their base map's 1080p screenshots cleanly.
        if low.endswith("_vanity"):
            base = low[: -len("_vanity")]
            for cand in (base, f"de_{base}", f"cs_{base}", f"ar_{base}"):
                found = self._lookup_exact(cand)
                if found:
                    return found

        # Workshop preview backdrops resolve their base map's 1080p screenshots cleanly.
        if low.startswith("workshop_preview_"):
            base = low[len("workshop_preview_") :]
            for cand in (base, f"de_{base}", f"cs_{base}", f"ar_{base}"):
                found = self._lookup_exact(cand)
                if found:
                    return found

        return ()


def _group_screenshots(raw_items: list[tuple[str, str]]) -> dict[str, tuple[str, ...]]:
    """Group `(stem, vtex_path)` pairs by map name with hero shot first and numbered angles sorted numerically."""
    exact_stems: set[str] = {stem for stem, _path in raw_items}
    grouped: dict[str, list[tuple[int, str]]] = {}

    for stem, vtex_path in raw_items:
        # Only split trailing `_<digits>` when `<base>` is not a numbered map name like `rush_001`
        # or when `<base>` itself exists as a hero stem (e.g. `rush_001` + `rush_001_1`).
        m = _SHOT_INDEX_RE.match(stem)
        if m is not None:
            base = m.group("base")
            idx_str = m.group("idx")
            if base in exact_stems or (len(idx_str) == 1 and base != "rush"):
                grouped.setdefault(base, []).append((int(idx_str) + 1, vtex_path))
                continue
        grouped.setdefault(stem, []).append((0, vtex_path))

    out: dict[str, tuple[str, ...]] = {}
    for map_key, entries in grouped.items():
        entries.sort(key=lambda pair: (pair[0], pair[1]))
        out[map_key] = tuple(dict.fromkeys(path for _order, path in entries))
    return out


def resolve_map_screenshots(vpk_paths: Iterable[Any]) -> MapScreenshotIndex:
    """Index 1080p screenshots, 360p fallbacks, and overhead radar maps from `pak01_dir.vpk` entries."""
    raw_1080: list[tuple[str, str]] = []
    raw_360: list[tuple[str, str]] = []
    radars_psd: dict[str, str] = {}
    radars_tga: dict[str, str] = {}

    for raw in _iter_paths(vpk_paths):
        norm = raw.replace("\\", "/").strip().lstrip("/")
        low = norm.lower()
        if not low.endswith(".vtex_c"):
            continue

        if low.startswith(SHOTS_1080P_PREFIX) and low.endswith(SHOT_SUFFIX):
            stem = low[len(SHOTS_1080P_PREFIX) : -len(SHOT_SUFFIX)]
            if stem and "/" not in stem and stem not in {"random", "lobby_mapveto"}:
                raw_1080.append((stem, norm))
            continue

        if low.startswith(SHOTS_360P_PREFIX) and low.endswith(SHOT_SUFFIX):
            stem = low[len(SHOTS_360P_PREFIX) : -len(SHOT_SUFFIX)]
            if stem and "/" not in stem and stem not in {"random", "lobby_mapveto"}:
                raw_360.append((stem, norm))
            continue

        if low.startswith(OVERHEAD_PREFIX):
            leaf = low[len(OVERHEAD_PREFIX) :]
            if "/" in leaf:
                continue
            if leaf.endswith("_lower_radar_psd.vtex_c") or leaf.endswith("_lower_radar_tga.vtex_c"):
                continue
            if leaf.endswith("_radar_psd.vtex_c"):
                mname = leaf[: -len("_radar_psd.vtex_c")]
                if mname:
                    radars_psd[mname] = norm
            elif leaf.endswith("_radar_tga.vtex_c"):
                mname = leaf[: -len("_radar_tga.vtex_c")]
                if mname:
                    radars_tga[mname] = norm

    radars = dict(radars_tga)
    radars.update(radars_psd)

    return MapScreenshotIndex(
        shots_1080p=_group_screenshots(raw_1080),
        shots_360p=_group_screenshots(raw_360),
        radars=radars,
    )


# --------------------------------------------------------------------------- #
# Map Items, Filtering & Category Counts
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class MapItem:
    """One CS2 map card in the Visual 3D Map Browser."""

    name: str
    label: str
    category: str
    source: str = "official"  # "official" | "workshop"
    built: bool = False
    lightmaps_ready: bool = False
    screenshots: tuple[str, ...] = ()
    package: str = ""
    search_text: str = ""

    def __post_init__(self) -> None:
        if not self.search_text:
            cat_lbl = CATEGORY_LABELS.get(self.category, self.category)
            flags = []
            if self.built:
                flags.append("built cached")
            if self.lightmaps_ready:
                flags.append("lightmaps")
            parts = [self.label, self.name, self.category, cat_lbl, self.source, *flags]
            object.__setattr__(self, "search_text", " ".join(p for p in parts if p).lower())

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS.get(self.category, self.category.replace("_", " ").title())

    @property
    def primary_screenshot(self) -> str:
        return self.screenshots[0] if self.screenshots else ""


@dataclass(frozen=True)
class MapCategoryNode:
    """One row in the left category rail."""

    key: str
    label: str
    count: int = 0


def build_map_items(
    game_maps: Iterable[Any],
    screenshot_index: MapScreenshotIndex,
    *,
    built_check: Callable[[Any], bool] | None = None,
    lightmaps_check: Callable[[Any], bool] | None = None,
) -> list[MapItem]:
    """Build sorted `MapItem` showcase entries from `catalog.GameMap` objects (or duck-typed dicts/objects)."""
    items: list[MapItem] = []
    seen: set[str] = set()

    for gm in game_maps:
        if isinstance(gm, dict):
            name = str(gm.get("name", "") or "")
            source = str(gm.get("source", "official") or "official")
            package = str(gm.get("package", "") or "")
        else:
            name = str(getattr(gm, "name", "") or "")
            source = str(getattr(gm, "source", "official") or "official")
            package = str(getattr(gm, "package", "") or "")
        if not name:
            continue
        low = name.lower()
        if low in seen:
            continue
        seen.add(low)

        cat = classify_map(name, source)
        label = clean_map_label(name, source=source)
        shots = screenshot_index.screenshots_for(name)
        is_built = bool(built_check(gm)) if built_check is not None else False
        lm_ready = bool(lightmaps_check(gm)) if (is_built and lightmaps_check is not None) else False

        items.append(
            MapItem(
                name=name,
                label=label,
                category=cat,
                source=source,
                built=is_built,
                lightmaps_ready=lm_ready,
                screenshots=shots,
                package=package,
            )
        )

    items.sort(key=lambda it: (_CATEGORY_ORDER.get(it.category, 99), it.label.casefold(), it.name.lower()))
    return items


def build_categories(items: Iterable[MapItem] = ()) -> list[MapCategoryNode]:
    """Build the 6 left-rail categories with live counts."""
    item_list = list(items)
    counts = category_counts(item_list, [MapCategoryNode(k, lbl) for k, lbl in CATEGORIES])
    return [MapCategoryNode(k, lbl, counts.get(k, 0)) for k, lbl in CATEGORIES]


def filter_maps(
    items: list[MapItem],
    *,
    category: str = ALL_CATEGORY,
    query: str = "",
) -> list[MapItem]:
    """Filter maps by category and multi-word search query."""
    words = query.lower().split()
    cat = category or ALL_CATEGORY
    out: list[MapItem] = []
    for item in items:
        if cat != ALL_CATEGORY and item.category != cat:
            continue
        if words:
            text = item.search_text
            if len(words) == 1:
                if words[0] not in text:
                    continue
            elif not all(w in text for w in words):
                continue
        out.append(item)
    return out


def category_counts(
    items: list[MapItem],
    categories: list[MapCategoryNode],
    *,
    query: str = "",
) -> dict[str, int]:
    """Single-pass O(N) count of query-matching maps per left-rail category."""
    words = query.lower().split()
    total = 0
    by_cat: dict[str, int] = {}

    for item in items:
        if words:
            text = item.search_text
            if len(words) == 1:
                if words[0] not in text:
                    continue
            elif not all(w in text for w in words):
                continue
        total += 1
        by_cat[item.category] = by_cat.get(item.category, 0) + 1

    out: dict[str, int] = {}
    for node in categories:
        out[node.key] = total if node.key == ALL_CATEGORY else by_cat.get(node.key, 0)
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
class MapLayout:
    scale: float
    panel: Rect
    header: Rect
    search: Rect
    close: Rect
    rail: Rect
    grid: Rect
    grid_cols: int
    card_w: float
    card_h: float
    card_gap: float
    inspector: Rect
    stage: Rect  # pure-black (#000000), gridless 16:9 3D screenshot preview stage
    prev_angle_btn: Rect
    angle_label: Rect
    next_angle_btn: Rect
    meta: Rect
    link_toggle: Rect
    sky_toggle: Rect
    env_btn: Rect
    add_btn: Rect
    footer: Rect
    row: float
    pad: float
    text: float
    small: float
    title: float
    gallery: Rect = Rect(0.0, 0.0, 0.0, 0.0)
    strip: Rect = Rect(0.0, 0.0, 0.0, 0.0)
    gap: float = 10.0


def compute_layout(
    width: float,
    height: float,
    scale: float = 1.0,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> MapLayout:
    """Compute the Visual 3D Map Browser as tightly unified floating islands, dodging Region Overlap."""
    s = max(0.5, float(scale))
    pad = round(12 * s)
    gap = round(10 * s)
    margin = round(20 * s)
    left, bottom, right, top = covered
    if width - left - right < 720 * s:
        left = right = 0.0
    room_w = max(0.0, width - left - right)
    room_h = max(0.0, height - bottom - top)
    panel_w = max(0.0, min(room_w - 2 * margin, round(1360 * s)))
    panel_h = max(0.0, min(room_h - 2 * margin, round(740 * s)))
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
    insp_w = min(round(432 * s), panel.w * 0.34)
    gallery_w = max(0.0, panel.w - insp_w - gap)
    gallery = Rect(panel.x, mid_y, gallery_w, mid_h)
    inspector = Rect(gallery.right + gap, mid_y, insp_w, mid_h)

    # Align header search left edge cleanly with the right inspector stage (`inspector.x + pad`).
    search_h = min(round(26 * s), max(16.0, header.h - round(12 * s)))
    search_right = close.x - round(10 * s)
    search_x = min(inspector.x + pad, max(header.x + pad, search_right - round(140 * s)))
    search = Rect(
        max(header.x + pad, search_x),
        header.y + round((header.h - search_h) / 2),
        max(40.0, search_right - max(header.x + pad, search_x)),
        search_h,
    )

    # Inside Gallery island: symmetric `pad` all around; grid_card_rect adds `pad` top/left so cards align with rail.top!
    rail_w = min(round(196 * s), max(round(120 * s), (gallery.w - 2 * pad) * 0.22))
    rail = Rect(gallery.x + pad, gallery.y + pad, rail_w, max(0.0, gallery.h - 2 * pad))
    div_gutter = round(10 * s)
    grid_x = rail.right + div_gutter
    grid = Rect(grid_x, gallery.y, max(0.0, gallery.right - grid_x), gallery.h)

    # 16:9 card grid metrics (3 crisp widescreen cards per row on standard screens).
    card_gap = round(10 * s)
    usable_grid_w = max(1.0, grid.w - SCROLLBAR_GRAB * s - 2 * pad)
    target_card_w = round(212 * s)
    grid_cols = max(1, min(4, int((usable_grid_w + card_gap) // max(1.0, target_card_w + card_gap))))
    card_w = max(120.0 * s, (usable_grid_w - card_gap * (grid_cols - 1)) / grid_cols)
    label_strip_h = round(40 * s)
    card_h = round((card_w - 8 * s) * (9.0 / 16.0)) + label_strip_h + round(8 * s)

    # Right inspector: 16:9 stage, angle cycler, multi-angle filmstrip, structured spec metadata, toggles, CTA buttons.
    ix = inspector.x + pad
    iw = max(0.0, inspector.w - 2 * pad)
    btn_h = round(32 * s)
    btn_gap = round(8 * s)
    toggle_h = round(24 * s)

    btn_y = inspector.y + pad
    env_w = max(0.0, (iw - btn_gap) * 0.38)
    add_w = max(0.0, iw - btn_gap - env_w)
    env_btn = Rect(ix, btn_y, env_w, btn_h)
    add_btn = Rect(env_btn.right + btn_gap, btn_y, add_w, btn_h)

    toggle_y = btn_y + btn_h + round(8 * s)
    toggle_gap = round(6 * s)
    link_w = max(0.0, (iw - toggle_gap) * 0.40)
    sky_w = max(0.0, iw - toggle_gap - link_w)
    link_toggle = Rect(ix, toggle_y, link_w, toggle_h)
    sky_toggle = Rect(link_toggle.right + toggle_gap, toggle_y, sky_w, toggle_h)

    # Hero 16:9 preview stage at top of inspector (aligns cleanly with rail.top and top row of map cards).
    stage_h = min(max(round(120 * s), round(iw * 9.0 / 16.0)), max(0.0, inspector.h * 0.44))
    stage = Rect(ix, inspector.top - pad - stage_h, iw, stage_h)

    # Angle cycler row right below the stage (`< Prev` | `Angle 1 / 5` | `Next >`).
    cyc_h = round(24 * s)
    cyc_y = stage.y - round(8 * s) - cyc_h
    cyc_btn_w = round(74 * s)
    prev_angle_btn = Rect(ix, cyc_y, cyc_btn_w, cyc_h)
    next_angle_btn = Rect(ix + iw - cyc_btn_w, cyc_y, cyc_btn_w, cyc_h)
    angle_label = Rect(
        prev_angle_btn.right + round(4 * s),
        cyc_y,
        max(0.0, next_angle_btn.x - prev_angle_btn.right - round(8 * s)),
        cyc_h,
    )

    # Clickable multi-angle 16:9 filmstrip directly beneath the angle cycler.
    meta_bottom = toggle_y + toggle_h + round(10 * s)
    room_below_cyc = max(0.0, cyc_y - round(8 * s) - meta_bottom)
    strip_h = round(50 * s) if room_below_cyc >= round(150 * s) else 0.0
    strip = Rect(ix, cyc_y - round(8 * s) - strip_h, iw, strip_h)
    meta_top = (strip.y - round(10 * s)) if strip_h > 0 else (cyc_y - round(10 * s))
    meta = Rect(ix, meta_bottom, iw, max(0.0, meta_top - meta_bottom))

    return MapLayout(
        scale=s,
        panel=panel,
        header=header,
        search=search,
        close=close,
        rail=rail,
        grid=grid,
        grid_cols=grid_cols,
        card_w=card_w,
        card_h=card_h,
        card_gap=card_gap,
        inspector=inspector,
        stage=stage,
        prev_angle_btn=prev_angle_btn,
        angle_label=angle_label,
        next_angle_btn=next_angle_btn,
        meta=meta,
        link_toggle=link_toggle,
        sky_toggle=sky_toggle,
        env_btn=env_btn,
        add_btn=add_btn,
        footer=footer,
        row=round(26 * s),
        pad=pad,
        text=round(12 * s),
        small=round(10 * s),
        title=round(14 * s),
        gallery=gallery,
        strip=strip,
        gap=gap,
    )


# --------------------------------------------------------------------------- #
# Scroll & Grid Coordinate Math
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


def grid_total_height(lay: MapLayout, count: int) -> float:
    if count <= 0:
        return 0.0
    rows = math.ceil(count / max(1, lay.grid_cols))
    return rows * lay.card_h + max(0, rows - 1) * lay.card_gap + 2 * lay.pad


def grid_card_rect(lay: MapLayout, index: int, scroll: float) -> Rect:
    cols = max(1, lay.grid_cols)
    r = index // cols
    c = index % cols
    x = lay.grid.x + lay.pad + c * (lay.card_w + lay.card_gap)
    y = lay.grid.top - lay.pad - (r + 1) * lay.card_h - r * lay.card_gap + scroll
    return Rect(x, y, lay.card_w, lay.card_h)


def grid_card_at(lay: MapLayout, px: float, py: float, count: int, scroll: float) -> int:
    if count <= 0 or not lay.grid.contains(px, py):
        return -1
    cols = max(1, lay.grid_cols)
    step_x = lay.card_w + lay.card_gap
    step_y = lay.card_h + lay.card_gap
    if step_x <= 0 or step_y <= 0:
        return -1
    col = int((px - (lay.grid.x + lay.pad)) // step_x)
    row = int((lay.grid.top - lay.pad - py + scroll) // step_y)
    if col < 0 or col >= cols or row < 0:
        return -1
    idx = row * cols + col
    if idx < 0 or idx >= count:
        return -1
    rect = grid_card_rect(lay, idx, scroll)
    return idx if rect.contains(px, py) else -1


def scroll_to_show_card(lay: MapLayout, scroll: float, index: int) -> float:
    cols = max(1, lay.grid_cols)
    r = index // cols
    top = r * (lay.card_h + lay.card_gap)
    bottom = top + lay.card_h + 2 * lay.pad
    if top < scroll:
        return top
    if bottom > scroll + lay.grid.h:
        return bottom - lay.grid.h
    return scroll


def thumb(view: Rect, total_h: float, scroll: float, scale: float) -> Rect | None:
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


def angle_strip_rects(lay: MapLayout, count: int) -> list[Rect]:
    """Compute up to 6 clickable 16:9 thumbnail slots inside `lay.strip`."""
    n = min(6, max(0, int(count)))
    if n <= 1 or lay.strip.w <= 0 or lay.strip.h <= 0:
        return []
    s = lay.scale
    gap = round(6 * s)
    slot_w = max(24.0 * s, (lay.strip.w - gap * (n - 1)) / n)
    slot_h = min(lay.strip.h, max(20.0 * s, round(slot_w * 9.0 / 16.0)))
    y = lay.strip.y + (lay.strip.h - slot_h) * 0.5
    return [Rect(lay.strip.x + i * (slot_w + gap), y, slot_w, slot_h) for i in range(n)]


def hit_test(
    lay: MapLayout,
    x: float,
    y: float,
    *,
    rail_rows: int = 0,
    rail_scroll: float = 0.0,
    item_count: int = 0,
    grid_scroll: float = 0.0,
    has_selection: bool = True,
    has_multi_angles: bool = False,
    angle_count: int = 0,
) -> tuple[str, int]:
    """Identify what is under `(x, y)` in the Visual 3D Map Browser."""
    if not lay.panel.contains(x, y):
        return ("outside", -1)
    if lay.close.contains(x, y):
        return ("close", -1)
    if lay.search.contains(x, y):
        return ("search", -1)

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

    total_grid_h = grid_total_height(lay, item_count)
    if (
        lay.grid.contains(x, y)
        and x >= lay.grid.right - SCROLLBAR_GRAB * lay.scale
        and thumb(lay.grid, total_grid_h, grid_scroll, lay.scale)
    ):
        return ("grid_bar", -1)
    if lay.grid.contains(x, y):
        idx = grid_card_at(lay, x, y, item_count, grid_scroll)
        return ("card", idx) if idx >= 0 else ("panel", -1)

    if has_selection and has_multi_angles:
        if lay.prev_angle_btn.contains(x, y):
            return ("prev_angle", -1)
        if lay.next_angle_btn.contains(x, y):
            return ("next_angle", -1)
        for idx, srect in enumerate(angle_strip_rects(lay, angle_count)):
            if srect.contains(x, y):
                return ("angle_thumb", idx)

    if lay.link_toggle.contains(x, y):
        return ("link_toggle", -1)
    if lay.sky_toggle.contains(x, y):
        return ("sky_toggle", -1)

    if has_selection:
        if lay.env_btn.contains(x, y):
            return ("env_btn", -1)
        if lay.add_btn.contains(x, y):
            return ("add_btn", -1)

    if lay.inspector.contains(x, y):
        return ("inspector", -1)
    return ("panel", -1)
