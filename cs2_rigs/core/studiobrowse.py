"""Pure-Python data model, category tree, filtering, layout, and hit testing for the Look & HDRI Browser.

No Blender imports here; cs2_rigs/studio_browser.py draws what this module computes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from . import hdri as hdri_mod
from . import studio as studio_mod

ALL_NODE = "all"
STUDIO_NODE = "studio"
USER_PRESET_NODE = "user_preset"
HDRI_INSPECT_NODE = "hdri_inspect"
HDRI_SKIES_NODE = "hdri_skies"
HDRI_INTERIOR_NODE = "hdri_interior"
HDRI_CUSTOM_NODE = "hdri_custom"

SKY_SUBCATEGORIES: tuple[str, ...] = ("competitive", "sunset", "overcast", "night")

SCROLLBAR_GRAB = 12.0  # strip width at a column's right edge (before UI scale) that grabs its scrollbar

_HDRI_CATEGORY_SWATCHES: dict[str, tuple[tuple[float, float, float], ...]] = {
    "inspect": ((0.86, 0.91, 0.98), (0.48, 0.56, 0.68), (0.14, 0.17, 0.22)),
    "competitive": ((0.96, 0.90, 0.78), (0.44, 0.68, 0.92), (0.20, 0.28, 0.36)),
    "interior": ((0.98, 0.78, 0.52), (0.58, 0.44, 0.32), (0.16, 0.14, 0.13)),
    "sunset": ((1.0, 0.64, 0.30), (0.88, 0.42, 0.36), (0.24, 0.16, 0.22)),
    "overcast": ((0.76, 0.80, 0.84), (0.52, 0.58, 0.64), (0.24, 0.28, 0.32)),
    "night": ((0.36, 0.52, 0.82), (0.16, 0.24, 0.42), (0.06, 0.08, 0.14)),
    "custom": ((0.84, 0.88, 0.92), (0.52, 0.64, 0.76), (0.18, 0.22, 0.26)),
}


@dataclass(frozen=True)
class LookItem:
    """One selectable entry in the Look & HDRI Browser."""

    kind: str  # "studio" | "user_preset" | "hdri"
    key: str
    label: str
    category: str
    subtitle: str
    description: str
    swatches: tuple[tuple[float, float, float], ...] = ()
    badge: str = ""
    thumb_key: str = ""


@dataclass(frozen=True)
class BrowseNode:
    """One row in the left category tree."""

    key: str
    label: str
    depth: int
    dimmed: bool = False
    reason: str = ""

    def holds(self, item: LookItem) -> bool:
        if self.key == ALL_NODE:
            return True
        if self.key == STUDIO_NODE:
            return item.kind == "studio"
        if self.key == USER_PRESET_NODE:
            return item.kind == "user_preset"
        if self.key == HDRI_INSPECT_NODE:
            return item.kind == "hdri" and item.category == "inspect"
        if self.key == HDRI_SKIES_NODE:
            return item.kind == "hdri" and item.category in SKY_SUBCATEGORIES
        if self.key == HDRI_INTERIOR_NODE:
            return item.kind == "hdri" and item.category == "interior"
        if self.key == HDRI_CUSTOM_NODE:
            return item.kind == "hdri" and item.category == "custom"
        if self.key in SKY_SUBCATEGORIES:
            return item.kind == "hdri" and item.category == self.key
        return item.category == self.key


def _studio_swatches(preset: studio_mod.LightingPreset) -> tuple[tuple[float, float, float], ...]:
    if preset.swatches:
        return preset.swatches
    if len(preset.lights) >= 3:
        return (preset.lights[0].color, preset.lights[2].color, preset.backdrop.color)
    return (preset.backdrop.color, preset.world.color, (0.5, 0.5, 0.5))


def _hdri_badge(sky: hdri_mod.Skybox) -> str:
    if sky.source_kind == "file":
        return "CUSTOM"
    if sky.category == "inspect":
        return "INSPECT"
    if sky.category == "interior":
        return "INTERIOR"
    if sky.package:
        return "MAP VPK"
    return "SKY"


def _hdri_description(sky: hdri_mod.Skybox) -> str:
    if sky.source_kind == "file":
        name = sky.file_path.replace("\\", "/").rsplit("/", 1)[-1] if sky.file_path else sky.label
        return f"Custom HDRI environment file ({name})"
    if sky.source_kind == "texture":
        return "Curated 2:1 equirectangular EXR from CS2 pak01_dir.vpk"
    if sky.package:
        return f"CS2 map sky from {sky.package}"
    if sky.map:
        return f"CS2 sky environment from {sky.map}"
    return "CS2 skybox equirectangular HDRI"


def build_items(
    studio_presets: Iterable[studio_mod.LightingPreset] | dict[str, studio_mod.LightingPreset],
    user_presets: Iterable[studio_mod.StudioPreset] | dict[str, studio_mod.StudioPreset],
    hdris: Iterable[hdri_mod.Skybox],
) -> list[LookItem]:
    """Build the unified list of Studio presets, saved user presets, and HDRIs."""
    items: list[LookItem] = []

    studio_list = list(studio_presets.values()) if isinstance(studio_presets, dict) else list(studio_presets)
    for preset in studio_list:
        backdrop_label = studio_mod.BACKDROP_MODE_LABELS.get(preset.default_backdrop_mode, "Studio Bowl")
        subtitle = f"Studio · {backdrop_label}"
        badge = "REFLECTIVE" if preset.default_backdrop_mode == "reflective" else "STUDIO"
        items.append(
            LookItem(
                kind="studio",
                key=preset.key,
                label=preset.label,
                category="studio",
                subtitle=subtitle,
                description=preset.description,
                swatches=_studio_swatches(preset),
                badge=badge,
                thumb_key="",
            )
        )

    user_list = list(user_presets.values()) if isinstance(user_presets, dict) else list(user_presets)
    for preset in sorted(user_list, key=lambda p: p.name.casefold()):
        base = studio_mod.get_preset(preset.lighting_preset)
        backdrop_label = studio_mod.BACKDROP_MODE_LABELS.get(preset.backdrop_mode, "Studio Bowl")
        framing_label = studio_mod.get_framing(preset.framing).label
        parts = [base.label, backdrop_label]
        if preset.hdri_key:
            parts.append(preset.hdri_key)
        subtitle = " · ".join(parts)
        desc_parts = [
            f"Lighting: {base.label}",
            f"Backdrop: {backdrop_label}",
            f"Framing: {framing_label} ({preset.focal_length:.0f}mm)",
        ]
        if preset.hdri_key:
            desc_parts.append(f"HDRI: {preset.hdri_key}")
        swatches = _studio_swatches(base)
        if preset.backdrop_color is not None and len(swatches) >= 3:
            swatches = (swatches[0], swatches[1], preset.backdrop_color)
        items.append(
            LookItem(
                kind="user_preset",
                key=preset.name,
                label=preset.name,
                category="user_preset",
                subtitle=subtitle,
                description=" · ".join(desc_parts),
                swatches=swatches,
                badge="SAVED",
                thumb_key=preset.hdri_key,
            )
        )

    for sky in hdris:
        cat_label = hdri_mod.HDRI_CATEGORY_LABELS.get(sky.category, sky.category.title())
        subtitle = f"{cat_label} ({sky.map})" if sky.map else cat_label
        swatches = _HDRI_CATEGORY_SWATCHES.get(sky.category, _HDRI_CATEGORY_SWATCHES["competitive"])
        items.append(
            LookItem(
                kind="hdri",
                key=sky.key,
                label=sky.label,
                category=sky.category,
                subtitle=subtitle,
                description=_hdri_description(sky),
                swatches=swatches,
                badge=_hdri_badge(sky),
                thumb_key=sky.key,
            )
        )

    return items


def build_tree(items: list[LookItem]) -> list[BrowseNode]:
    """Build the left category tree for Studio presets, saved presets, and HDRI categories."""
    has_user = any(item.kind == "user_preset" for item in items)
    has_custom = any(item.kind == "hdri" and item.category == "custom" for item in items)
    nodes: list[BrowseNode] = [
        BrowseNode(ALL_NODE, "All Looks & HDRIs", 0),
        BrowseNode(STUDIO_NODE, "Studio Presets", 0),
        BrowseNode(
            USER_PRESET_NODE,
            "Saved Presets",
            0,
            dimmed=not has_user,
            reason="" if has_user else "Save a studio preset from the N-panel to see it here",
        ),
        BrowseNode(HDRI_INSPECT_NODE, "CS2 Inspect", 0),
        BrowseNode(HDRI_SKIES_NODE, "CS2 Skies", 0),
        BrowseNode("competitive", hdri_mod.HDRI_CATEGORY_LABELS["competitive"], 1),
        BrowseNode("sunset", hdri_mod.HDRI_CATEGORY_LABELS["sunset"], 1),
        BrowseNode("overcast", hdri_mod.HDRI_CATEGORY_LABELS["overcast"], 1),
        BrowseNode("night", hdri_mod.HDRI_CATEGORY_LABELS["night"], 1),
        BrowseNode(HDRI_INTERIOR_NODE, "CS2 Interiors", 0),
        BrowseNode(
            HDRI_CUSTOM_NODE,
            "Custom HDRIs",
            0,
            dimmed=not has_custom,
            reason="" if has_custom else "Place .exr or .hdr files in your Custom HDRI folder",
        ),
    ]
    return nodes


def matches(item: LookItem, query: str) -> bool:
    """Every whitespace-separated word of `query` appears somewhere in the item's text."""
    words = query.lower().split()
    if not words:
        return True
    haystack = f"{item.label} {item.key} {item.category} {item.subtitle} {item.description} {item.badge}".lower()
    return all(word in haystack for word in words)


def filter_items(items: list[LookItem], node: BrowseNode, query: str = "") -> list[LookItem]:
    """Return items belonging to `node` that match `query`, preserving display order."""
    return [item for item in items if node.holds(item) and matches(item, query)]


def counts(items: list[LookItem], tree: list[BrowseNode], query: str = "") -> dict[str, int]:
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
class BrowseLayout:
    scale: float
    panel: Rect
    header: Rect
    close: Rect
    tree: Rect
    search: Rect
    list: Rect
    preview: Rect
    stage: Rect  # dedicated pure-black, gridless preview stage inside preview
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


def layout(
    width: float,
    height: float,
    scale: float = 1.0,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> BrowseLayout:
    """Place the Look & HDRI browser as tightly unified floating islands, dodging Region Overlap chrome."""
    s = max(0.5, float(scale))
    pad = round(12 * s)
    gap = round(10 * s)
    margin = round(24 * s)
    left, bottom, right, top = covered
    if width - left - right < 600 * s:
        left = right = 0.0
    room_w = max(0.0, width - left - right)
    room_h = max(0.0, height - bottom - top)
    panel_w = max(0.0, min(room_w - 2 * margin, round(1180 * s)))
    panel_h = max(0.0, min(room_h - 2 * margin, round(680 * s)))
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
    preview_w = min(round(416 * s), panel.w * 0.36)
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
    tree_w = min(round(208 * s), max(round(110 * s), (main.w - 2 * pad - gutter) * 0.30))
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
    caption_h = min(avail_h * 0.28, round(88 * s))
    stage_gap = round(12 * s) if avail_h > caption_h + round(32 * s) else 0.0
    stage_h = max(0.0, avail_h - caption_h - stage_gap)
    stage_y = preview.top - pad - stage_h
    stage = Rect(inner_x, stage_y, inner_w, stage_h)
    caption = Rect(inner_x, caption_bottom, inner_w, max(0.0, stage.y - stage_gap - caption_bottom))

    return BrowseLayout(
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


def hit(
    lay: BrowseLayout,
    x: float,
    y: float,
    tree_rows: int = 0,
    tree_scroll: float = 0.0,
    list_rows: int = 0,
    list_scroll: float = 0.0,
    *,
    has_selection: bool = True,
) -> tuple[str, int]:
    """Identify what is under `(x, y)` in the Look & HDRI Browser."""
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
    if has_selection and lay.apply_btn.contains(x, y):
        return ("apply", -1)
    if has_selection and lay.apply_close_btn.contains(x, y):
        return ("apply_close", -1)
    if lay.preview.contains(x, y):
        return ("preview", -1)
    return ("panel", -1)
