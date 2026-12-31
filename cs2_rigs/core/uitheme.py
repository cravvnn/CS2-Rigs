"""Pure-Python design tokens and spatial metrics for CS2 Rigs' Floating Editorial Noir popouts.

Zero Blender or NumPy imports (`bpy`/`bmesh`/`mathutils`/`numpy` are never imported here).
All 7 in-Blender GPU popout browsers (`Assets`, `Clips`, `Live FX`, `World Props`,
`Looks & HDRIs`, `Maps`, and `Map Radar`) pull their palette, island gaps, corner radii,
and outer-hull hit helpers from this single module so every popout shares one cohesive look.
"""

from __future__ import annotations

from collections.abc import Iterable

# Pure black, zero-grid preview canvas invariant across all 7 popouts.
STAGE_BG: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)


def hex_rgba(code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    """Convert `#rrggbb` or `rrggbb` to a linear-range 0..1 RGBA tuple."""
    h = code.lstrip("#")
    if len(h) != 6:
        raise ValueError(f"Expected 6-digit hex color, got {code!r}")
    return (
        int(h[0:2], 16) / 255.0,
        int(h[2:4], 16) / 255.0,
        int(h[4:6], 16) / 255.0,
        float(alpha),
    )


# --------------------------------------------------------------------------- #
# Spatial geometry tokens (tightly unified floating islands — Mix B refined)
# --------------------------------------------------------------------------- #

# Tight cohesive gap between detached floating islands (px at 1.0 UI scale).
ISLAND_GAP: float = 10.0
ISLAND_RADIUS: float = 12.0
CARD_RADIUS: float = 9.0
STAGE_RADIUS: float = 9.0
PILL_RADIUS: float = 7.0
INPUT_RADIUS: float = 8.0
DOCK_TILE_RADIUS: float = 8.0

# Ambient drop shadow behind floating islands (subtle & tight so islands read unified).
SHADOW_SPREAD: float = 11.0
SHADOW_ALPHA: float = 0.34
SHADOW_OFFSET_Y: float = -3.0

# --------------------------------------------------------------------------- #
# Floating Editorial Noir Palette (zero color cast in chrome; pure white focus)
# --------------------------------------------------------------------------- #

NOIR_COLORS: dict[str, tuple[float, float, float, float]] = {
    # Softly dimmed Blender 3D viewport behind the floating islands.
    "shade": (0.0, 0.0, 0.0, 0.50),
    # Floating island surfaces (subtle vertical carbon elevation).
    "island": hex_rgba("121317", 0.96),
    "island-top": hex_rgba("17191e", 0.97),
    "island-border": hex_rgba("292c34", 1.0),
    "island-rim-top": (1.0, 1.0, 1.0, 0.055),
    # Legacy aliases so existing browser code stays drop-in compatible.
    "panel": hex_rgba("121317", 0.96),
    "header": hex_rgba("15171c", 0.97),
    "pane": hex_rgba("14151a", 0.96),
    "panel-border": hex_rgba("292c34", 1.0),
    "pane-border": hex_rgba("24272f", 1.0),
    "rule": hex_rgba("24272f", 1.0),
    # Pure #000000 gridless preview stage.
    "stage": STAGE_BG,
    "stage-border": hex_rgba("262930", 1.0),
    # Borderless editorial cards & interactive tiles.
    "card-bg": hex_rgba("1b1d22", 1.0),
    "card-well": hex_rgba("17191e", 1.0),
    "card-border": hex_rgba("252830", 0.72),
    "card-hover": hex_rgba("22252c", 1.0),
    "card-hover-border": hex_rgba("3a3f4b", 1.0),
    "card-sel": hex_rgba("23262e", 1.0),
    "card-sel-border": hex_rgba("f2f4f8", 0.94),
    # Sidebar active pill (Editorial Noir crisp pure-white) & calm elevated focused list rows.
    "hover": hex_rgba("202229", 1.0),
    "selected": hex_rgba("f2f4f8", 1.0),
    "selected-soft": hex_rgba("23262e", 1.0),
    "selected-text": hex_rgba("101216", 1.0),
    "row-focus": hex_rgba("232630", 1.0),
    "row-focus-border": hex_rgba("4c5263", 0.95),
    # High-contrast pure-white Primary CTA & calm dark Secondary CTA.
    "btn": hex_rgba("f2f4f8", 1.0),
    "btn-hot": hex_rgba("ffffff", 1.0),
    "btn-border": hex_rgba("ffffff", 0.95),
    "btn-text": hex_rgba("101216", 1.0),
    "btn-sec": hex_rgba("1d1f25", 1.0),
    "btn-sec-hot": hex_rgba("272a33", 1.0),
    "btn-sec-border": hex_rgba("313540", 1.0),
    "btn-sec-text": hex_rgba("e8ebf0", 1.0),
    # Subtle distinct accent for Layer Upper / destructive buttons.
    "btn-layer": hex_rgba("232830", 1.0),
    "btn-layer-hot": hex_rgba("2e3540", 1.0),
    "btn-warn": hex_rgba("3d2020", 1.0),
    "btn-warn-hot": hex_rgba("522929", 1.0),
    "btn-active": hex_rgba("f2f4f8", 1.0),
    # Toggle chips (sleek dark Noir active pill with crisp rim & dot; never competes with primary CTA).
    "toggle-on": hex_rgba("f2f4f8", 1.0),
    "toggle-on-text": hex_rgba("101216", 1.0),
    "chip-on": hex_rgba("21242d", 1.0),
    "chip-on-hot": hex_rgba("2a2e39", 1.0),
    "chip-on-border": hex_rgba("6d7486", 0.95),
    "toggle-off": hex_rgba("181a1f", 1.0),
    "toggle-off-border": hex_rgba("2a2e37", 1.0),
    # Pill search input & count pills.
    "field": hex_rgba("0e0f12", 1.0),
    "field-border": hex_rgba("272a32", 1.0),
    "field-focus": hex_rgba("6a7182", 0.95),
    "count-pill": hex_rgba("1f2229", 1.0),
    "count-pill-active": hex_rgba("101216", 0.14),
    # Editorial Noir sliders (slim track, pure-white fill & circular thumb).
    "slider-bg": hex_rgba("262932", 1.0),
    "slider-fill": hex_rgba("f2f4f8", 1.0),
    "slider-thumb": hex_rgba("ffffff", 1.0),
    "slider-thumb-ring": hex_rgba("0c0d10", 0.72),
    "slider-border": hex_rgba("2e323c", 1.0),
    # Scrollbars & badges.
    "badge": (1.0, 1.0, 1.0, 0.06),
    "badge-bg": hex_rgba("111216", 0.88),
    "bar": hex_rgba("3e424d", 0.85),
    "bar-hot": hex_rgba("707685", 0.95),
    # Typography hierarchy.
    "text": hex_rgba("f0f2f6", 1.0),
    "dim": hex_rgba("8f95a2", 1.0),
    "faint": hex_rgba("5e6470", 1.0),
    "hint": hex_rgba("9aa0ae", 0.92),
    # Restrained semantic status & CS2 team accents (used strictly for dots & live pins).
    "accent": hex_rgba("f2f4f8", 1.0),
    "accent-hot": hex_rgba("ffffff", 1.0),
    "equipped-bg": hex_rgba("132a1d", 0.94),
    "equipped-border": hex_rgba("2ea463", 0.85),
    "equipped-text": hex_rgba("6be39b", 1.0),
    "live-dot": hex_rgba("35d47a", 1.0),
    "ct": hex_rgba("6d96dc", 1.0),
    "t": hex_rgba("e2a13c", 1.0),
    "centre": hex_rgba("f2f4f7", 1.0),
    "warn": hex_rgba("e8a33d", 1.0),
    "error": hex_rgba("e0684b", 1.0),
}


def noir_palette(**overrides: tuple[float, float, float, float]) -> dict[str, tuple[float, float, float, float]]:
    """Return a copy of `NOIR_COLORS` merged with browser-specific semantic tokens."""
    out = dict(NOIR_COLORS)
    out.update(overrides)
    return out


def rect_hull(rects: Iterable[object]) -> tuple[float, float, float, float] | None:
    """Bounding `(x0, y0, x1, y1)` enclosing all non-empty rects (`x, y, right, top`)."""
    x0 = float("inf")
    y0 = float("inf")
    x1 = float("-inf")
    y1 = float("-inf")
    found = False
    for r in rects:
        if r is None:
            continue
        w = float(getattr(r, "w", 0.0))
        h = float(getattr(r, "h", 0.0))
        if w <= 0.0 or h <= 0.0:
            continue
        rx = float(getattr(r, "x", 0.0))
        ry = float(getattr(r, "y", 0.0))
        x0 = min(x0, rx)
        y0 = min(y0, ry)
        x1 = max(x1, rx + w)
        y1 = max(y1, ry + h)
        found = True
    return (x0, y0, x1, y1) if found else None


def point_in_hull(x: float, y: float, rects: Iterable[object], margin: float = 0.0) -> bool:
    """True when `(x, y)` lies inside the tight bounding hull of floating islands.

    Prevents clicks in the narrow `10px` gutter between detached floating islands
    from accidentally dismissing the popout browser.
    """
    hull = rect_hull(rects)
    if hull is None:
        return False
    x0, y0, x1, y1 = hull
    return (x0 - margin) <= x <= (x1 + margin) and (y0 - margin) <= y <= (y1 + margin)


def slider_geometry(
    x: float,
    y: float,
    w: float,
    h: float,
    t: float,
    scale: float = 1.0,
) -> tuple[float, float, float, float, float]:
    """Compute `(track_x, track_cy, track_w, track_h, thumb_cx)` for an editorial circular-thumb slider."""
    s = max(0.5, float(scale))
    pad = round(6.0 * s)
    track_x = x + pad
    track_w = max(4.0, w - 2.0 * pad)
    track_h = max(2.5, round(3.5 * s))
    track_cy = y + h * 0.5
    clamped = max(0.0, min(1.0, float(t)))
    thumb_cx = track_x + track_w * clamped
    return (track_x, track_cy, track_w, track_h, thumb_cx)


def slider_value_from_x(x: float, w: float, mx: float, scale: float = 1.0) -> float:
    """Convert mouse X coordinate to a clamped `0.0..1.0` slider value matching `slider_geometry`."""
    s = max(0.5, float(scale))
    pad = round(6.0 * s)
    track_x = x + pad
    track_w = max(1.0, w - 2.0 * pad)
    return max(0.0, min(1.0, (mx - track_x) / track_w))
