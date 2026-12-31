"""Pure-Python data model, category tree, filtering, layout, and hit testing for the Live FX Browser.

Unifies Weapon Combat FX presets, CS2 weapon firing profiles, Utility Grenades, and Weather.
No Blender imports here; cs2_rigs/vfx_browser.py draws what this module computes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from . import combat_vfx as vfx_mod
from . import world_fx as wf_mod

ALL_NODE = "all"
PRESET_NODE = "preset"
UTILITY_NODE = "utility"
WEATHER_NODE = "weather"
WEAPON_NODE = "weapon"

BUILD_PREVIEW_BTN = "build_previews"

STRIP_FRAMES = 12
STRIP_FRAME_W = 384
STRIP_FRAME_H = 216
STRIP_W = STRIP_FRAMES * STRIP_FRAME_W
STRIP_H = STRIP_FRAME_H

WEAPON_CLASS_SUBCATEGORIES: tuple[str, ...] = (
    "rifle",
    "pistol",
    "smg",
    "sniper",
    "shotgun",
    "lmg",
    "taser",
)

WEAPON_CLASS_LABELS: dict[str, str] = {
    "rifle": "Rifles",
    "pistol": "Pistols",
    "smg": "SMGs",
    "sniper": "Snipers",
    "shotgun": "Shotguns",
    "lmg": "Machine Guns",
    "taser": "Zeus x27",
    "silenced": "Silenced",
}

SCROLLBAR_GRAB = 12.0  # strip width at a column's right edge (before UI scale) that grabs its scrollbar

_SAFE_RE = re.compile(r"[^a-z0-9_-]+")


def strip_filename(kind: str, key: str) -> str:
    """Deterministic cached PNG contact-sheet filename for `(kind, key)`."""
    safe_kind = _SAFE_RE.sub("_", str(kind).strip().lower()).strip("_") or "fx"
    safe_key = _SAFE_RE.sub("_", str(key).strip().lower()).strip("_") or "item"
    return f"{safe_kind}__{safe_key}.png"


strip_name = strip_filename


@dataclass(frozen=True)
class VfxItem:
    """One selectable entry in the unified Live FX Browser."""

    kind: str  # "preset" | "utility" | "weather" | "weapon"
    key: str
    label: str
    category: str
    subtitle: str
    description: str
    swatches: tuple[tuple[float, float, float], ...] = ()
    badge: str = ""


@dataclass(frozen=True)
class BrowseNode:
    """One row in the left category tree."""

    key: str
    label: str
    depth: int
    dimmed: bool = False
    reason: str = ""

    def holds(self, item: VfxItem) -> bool:
        if self.key == ALL_NODE:
            return True
        if self.key == PRESET_NODE:
            return item.kind == "preset"
        if self.key == UTILITY_NODE:
            return item.kind == "utility"
        if self.key == WEATHER_NODE:
            return item.kind == "weather"
        if self.key == WEAPON_NODE:
            return item.kind == "weapon"
        if self.key in WEAPON_CLASS_SUBCATEGORIES:
            return item.kind == "weapon" and item.category == self.key
        return item.category == self.key


def _weapon_badge(profile: vfx_mod.WeaponVfxProfile) -> str:
    if profile.silencer_type == "integrated":
        return "SILENCED"
    if profile.silencer_type == "detachable":
        return "SUPPRESSOR"
    if profile.dual_wield:
        return "DUAL"
    if profile.weapon_class == "taser":
        return "ARC"
    if profile.num_pellets > 1:
        return f"{profile.num_pellets} PELLETS"
    return profile.weapon_class.upper()


def _weapon_subtitle(profile: vfx_mod.WeaponVfxProfile) -> str:
    cls_label = WEAPON_CLASS_LABELS.get(profile.weapon_class, profile.weapon_class.title())
    parts = [cls_label]
    if profile.rpm > 0 and profile.weapon_class != "taser":
        parts.append(f"{profile.rpm} RPM")
    if profile.num_pellets > 1:
        parts.append(f"{profile.num_pellets} pellets")
    if profile.silencer_type != "none":
        parts.append(profile.silencer_type)
    return " · ".join(parts)


def _weapon_description(profile: vfx_mod.WeaponVfxProfile) -> str:
    parts = [f"Cycle: {profile.cycle_time:.3f}s ({profile.rpm} RPM)"]
    if profile.shell_model:
        casing = profile.shell_model.rsplit("/", 1)[-1].removesuffix("_c").removesuffix(".vmdl")
        parts.append(f"Shell: {casing}")
    else:
        parts.append("Shell: none")
    parts.append(f"Tracer: {profile.tracer_style.replace('_', ' ')}")
    return " · ".join(parts)


def build_utility_items() -> list[VfxItem]:
    """Build Utility Grenade items, exposing both Volumetric Smoke and CS2 Sprite Cloud."""
    items: list[VfxItem] = []
    for key in wf_mod.UTILITY_ORDER:
        spec = wf_mod.UTILITY_SPECS[key]
        if key == "smoke_grenade":
            items.append(
                VfxItem(
                    kind="utility",
                    key="smoke_grenade",
                    label="Smoke Grenade",
                    category="utility",
                    subtitle="Utility · Volumetric Dome",
                    description=spec.description,
                    swatches=spec.swatches,
                    badge="SMOKE",
                )
            )
            items.append(
                VfxItem(
                    kind="utility",
                    key="smoke_sprite",
                    label="Smoke Grenade (CS2 Sprite Cloud)",
                    category="utility",
                    subtitle="Utility · CS2 Sprite Cloud",
                    description="Authentic CS2 point-cloud billboard cluster of lit smokeloop puffs in a billowing dome",
                    swatches=spec.swatches,
                    badge="SPRITE",
                )
            )
        else:
            items.append(
                VfxItem(
                    kind="utility",
                    key=spec.key,
                    label=spec.label,
                    category="utility",
                    subtitle=f"Utility · {spec.badge.title()}",
                    description=spec.description,
                    swatches=spec.swatches,
                    badge=spec.badge,
                )
            )
    return items


def build_weather_items() -> list[VfxItem]:
    """Build Weather items from `core.world_fx.WEATHER_ORDER`."""
    items: list[VfxItem] = []
    for key in wf_mod.WEATHER_ORDER:
        spec = wf_mod.WEATHER_SPECS[key]
        items.append(
            VfxItem(
                kind="weather",
                key=spec.key,
                label=spec.label,
                category="weather",
                subtitle=f"Weather · {spec.kind.title()}",
                description=spec.description,
                swatches=spec.swatches,
                badge=spec.badge,
            )
        )
    return items


def build_items(
    presets: Iterable[vfx_mod.VfxPreset] | dict[str, vfx_mod.VfxPreset],
    profiles: Iterable[vfx_mod.WeaponVfxProfile] | dict[str, vfx_mod.WeaponVfxProfile],
    *,
    include_world_fx: bool = True,
) -> list[VfxItem]:
    """Build the unified list of Weapon FX presets, Utility Grenades, Weather, and CS2 weapon profiles."""
    items: list[VfxItem] = []

    preset_list = list(presets.values()) if isinstance(presets, dict) else list(presets)
    for preset in preset_list:
        mode_label = "Animated Burst" if preset.mode == vfx_mod.MODE_BURST else "Freeze Frame"
        subtitle = (
            f"Preset · {mode_label} ({preset.burst_count}x)"
            if preset.mode == vfx_mod.MODE_BURST and preset.burst_count > 1
            else f"Preset · {mode_label}"
        )
        items.append(
            VfxItem(
                kind="preset",
                key=preset.key,
                label=preset.label,
                category="preset",
                subtitle=subtitle,
                description=preset.description,
                swatches=preset.swatches,
                badge=preset.badge,
            )
        )

    if include_world_fx:
        items.extend(build_utility_items())
        items.extend(build_weather_items())

    profile_list = list(profiles.values()) if isinstance(profiles, dict) else list(profiles)
    for profile in sorted(profile_list, key=lambda p: p.label.casefold()):
        swatches = (profile.flash_color, profile.tracer_color, profile.smoke_color)
        items.append(
            VfxItem(
                kind="weapon",
                key=profile.weapon_key,
                label=profile.label,
                category=profile.weapon_class,
                subtitle=_weapon_subtitle(profile),
                description=_weapon_description(profile),
                swatches=swatches,
                badge=_weapon_badge(profile),
            )
        )

    return items


def build_tree(items: list[VfxItem]) -> list[BrowseNode]:
    """Build the left category tree for Weapon FX, Utility Grenades, Weather, and Weapon Profiles."""
    has_utility = any(item.kind == "utility" for item in items)
    has_weather = any(item.kind == "weather" for item in items)
    has_weapons = any(item.kind == "weapon" for item in items)
    present_classes = {item.category for item in items if item.kind == "weapon"}
    nodes: list[BrowseNode] = [
        BrowseNode(ALL_NODE, "All FX", 0),
        BrowseNode(PRESET_NODE, "Weapon FX Presets", 0),
        BrowseNode(
            UTILITY_NODE,
            "Utility Grenades",
            0,
            dimmed=not has_utility,
            reason="" if has_utility else "No utility grenades loaded",
        ),
        BrowseNode(
            WEATHER_NODE,
            "Weather",
            0,
            dimmed=not has_weather,
            reason="" if has_weather else "No weather presets loaded",
        ),
        BrowseNode(
            WEAPON_NODE,
            "Weapon Profiles",
            0,
            dimmed=not has_weapons,
            reason="" if has_weapons else "No weapon VFX profiles loaded",
        ),
    ]
    for cls_key in WEAPON_CLASS_SUBCATEGORIES:
        has_cls = cls_key in present_classes
        nodes.append(
            BrowseNode(
                cls_key,
                WEAPON_CLASS_LABELS[cls_key],
                1,
                dimmed=not has_cls,
                reason="" if has_cls else f"No {WEAPON_CLASS_LABELS[cls_key].lower()} loaded",
            )
        )
    return nodes


def initial_node_index(tree: list[BrowseNode], initial_tab: str) -> int:
    """Resolve an `initial_tab` ('all', 'weapon', 'preset', 'utility', 'weather') to a tree index."""
    tab = str(initial_tab or "all").strip().lower()
    target_key = {
        "all": ALL_NODE,
        "weapon": PRESET_NODE,
        "preset": PRESET_NODE,
        "weapons": WEAPON_NODE,
        "utility": UTILITY_NODE,
        "weather": WEATHER_NODE,
    }.get(tab, ALL_NODE)
    for idx, node in enumerate(tree):
        if node.key == target_key:
            return idx
    return 0


def matches(item: VfxItem, query: str) -> bool:
    """Every whitespace-separated word of `query` appears somewhere in the item's text."""
    words = query.lower().split()
    if not words:
        return True
    haystack = f"{item.label} {item.key} {item.kind} {item.category} {item.subtitle} {item.description} {item.badge}".lower()
    return all(word in haystack for word in words)


def filter_items(items: list[VfxItem], node: BrowseNode, query: str = "") -> list[VfxItem]:
    """Return items belonging to `node` that match `query`, preserving display order."""
    return [item for item in items if node.holds(item) and matches(item, query)]


def counts(items: list[VfxItem], tree: list[BrowseNode], query: str = "") -> dict[str, int]:
    """Map each tree node key to the number of search-matching items it holds."""
    matched = [item for item in items if matches(item, query)]
    return {node.key: sum(1 for item in matched if node.holds(item)) for node in tree}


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
    build_preview_btn: Rect  # "Build All Previews" / "Cancel" button in header
    close: Rect
    tree: Rect
    search: Rect
    list: Rect
    preview: Rect
    stage: Rect  # dedicated pure-black (0, 0, 0, 1), gridless preview stage inside preview
    caption: Rect  # title, subtitle, and description block below stage
    apply_btn: Rect  # live Apply button (keeps browser open)
    apply_close_btn: Rect  # Apply & Close button
    footer: Rect
    row: float  # height of a list or tree row
    pad: float
    text: float  # font sizes in pixels
    small: float
    title: float
    main: Rect = Rect(0.0, 0.0, 0.0, 0.0)
    gap: float = 10.0


BrowseLayout = Layout


def compute_layout(
    width: float,
    height: float,
    ui_scale: float = 1.0,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> Layout:
    """Place the Live FX Browser as tightly unified floating islands, dodging Region Overlap chrome."""
    s = max(0.5, float(ui_scale))
    pad = round(12 * s)
    gap = round(10 * s)
    margin = round(24 * s)
    left, bottom, right, top = covered
    if width - left - right < 600 * s:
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

    bp_h = min(round(26 * s), max(16.0, header.h - round(12 * s)))
    bp_w = min(round(132 * s), max(0.0, header.w * 0.20))
    build_preview_btn = Rect(
        max(header.x + pad, close.x - bp_w - round(8 * s)),
        header.y + round((header.h - bp_h) / 2),
        bp_w,
        bp_h,
    )

    mid_y = footer.top + footer_gap
    mid_h = max(0.0, header.y - gap - mid_y)
    preview_w = min(round(448 * s), panel.w * 0.38)
    main_w = max(0.0, panel.w - preview_w - gap)
    main = Rect(panel.x, mid_y, main_w, mid_h)
    preview = Rect(main.right + gap, mid_y, preview_w, mid_h)

    # Align header search left edge cleanly with the right preview stage (`preview.x + pad`).
    search_h = bp_h
    search_right = build_preview_btn.x - round(8 * s)
    search_x = min(preview.x + pad, max(header.x + pad, search_right - round(130 * s)))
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

    apply_w = max(0.0, (inner_w - btn_gap) * 0.44)
    apply_close_w = max(0.0, inner_w - btn_gap - apply_w)
    apply_btn = Rect(inner_x, btn_y, apply_w, btn_h)
    apply_close_btn = Rect(apply_btn.right + btn_gap, btn_y, apply_close_w, btn_h)

    caption_bottom = btn_y + btn_h + round(10 * s)
    avail_h = max(0.0, preview.top - pad - caption_bottom)
    caption_h = min(avail_h * 0.30, round(92 * s))
    stage_gap = round(12 * s) if avail_h > caption_h + round(32 * s) else 0.0
    stage_h = max(0.0, avail_h - caption_h - stage_gap)
    stage_y = preview.top - pad - stage_h
    stage = Rect(inner_x, stage_y, inner_w, stage_h)
    caption = Rect(inner_x, caption_bottom, inner_w, max(0.0, stage.y - stage_gap - caption_bottom))

    return Layout(
        scale=s,
        panel=panel,
        header=header,
        build_preview_btn=build_preview_btn,
        close=close,
        tree=tree,
        search=search,
        list=item_list,
        preview=preview,
        stage=stage,
        caption=caption,
        apply_btn=apply_btn,
        apply_close_btn=apply_close_btn,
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
    """Identify what is under `(x, y)` in the Live FX Browser."""
    if not lay.panel.contains(x, y):
        return ("outside", -1)
    if lay.close.contains(x, y):
        return ("close", -1)
    if lay.build_preview_btn.contains(x, y):
        return (BUILD_PREVIEW_BTN, -1)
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
    if has_selection and lay.apply_btn.contains(x, y):
        return ("apply", -1)
    if has_selection and lay.apply_close_btn.contains(x, y):
        return ("apply_close", -1)
    if lay.preview.contains(x, y):
        return ("preview", -1)
    return ("panel", -1)


hit = hit_test
