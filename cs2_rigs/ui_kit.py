"""Shared Floating Editorial Noir GPU drawing kit for all 7 CS2 Rigs popout browsers.

Draws directly through `clip_browser.Painter` (batched `SMOOTH_COLOR` triangles + `blf` text),
adding smooth ambient island drop shadows, vertical elevation gradients, crisp 1px hairlines,
subtle top-edge specular rims, pure-white Editorial Noir pills, circular-thumb sliders,
anti-aliased rarity/status dots, right-aligned count pills, and vector search/close glyphs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .core import uitheme as ut

COLORS = ut.NOIR_COLORS
STAGE_BG = ut.STAGE_BG


@dataclass(frozen=True)
class _Box:
    """Minimal duck-typed rectangle matching `.x, .y, .w, .h, .right, .top`."""

    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def top(self) -> float:
        return self.y + self.h


def _arc(cx: float, cy: float, radius: float, start: float, end: float, steps: int) -> list[tuple[float, float]]:
    return [
        (
            cx + radius * math.cos(math.radians(start + (end - start) * i / steps)),
            cy + radius * math.sin(math.radians(start + (end - start) * i / steps)),
        )
        for i in range(steps + 1)
    ]


def _rounded_points(x: float, y: float, w: float, h: float, radius: float) -> list[tuple[float, float]]:
    r = min(max(0.0, radius), w * 0.5, h * 0.5)
    if r < 1.0:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    steps = 7 if r >= 8.0 else 5
    pts: list[tuple[float, float]] = []
    for cx, cy, start in (
        (x + w - r, y + r, -90),
        (x + w - r, y + h - r, 0),
        (x + r, y + h - r, 90),
        (x + r, y + r, 180),
    ):
        pts.extend(_arc(cx, cy, r, start, start + 90, steps))
    return pts


def _lerp_color(c0, c1, t: float) -> tuple[float, float, float, float]:
    t = max(0.0, min(1.0, t))
    return (
        c0[0] + (c1[0] - c0[0]) * t,
        c0[1] + (c1[1] - c0[1]) * t,
        c0[2] + (c1[2] - c0[2]) * t,
        c0[3] + (c1[3] - c0[3]) * t,
    )


def baseline(r, size: float) -> float:
    """Vertically center `blf` text baseline inside `r`."""
    return r.y + (r.h - size * 0.72) * 0.5


def draw_vgrad_rect(p, r, top_color, bottom_color, radius: float = 0.0) -> None:
    """Draw an anti-aliased rounded rectangle with a smooth vertical GPU color gradient."""
    if r.w <= 0.0 or r.h <= 0.0:
        return
    pts = _rounded_points(r.x, r.y, r.w, r.h, radius)
    count = len(pts)
    if count < 3:
        return
    soft = 1.0 if radius >= 1.0 else 0.0001
    inner: list[tuple[float, float]] = []
    outer: list[tuple[float, float]] = []
    for i in range(count):
        ax, ay = pts[i - 1]
        bx, by = pts[i]
        cx, cy = pts[(i + 1) % count]
        d1x, d1y = bx - ax, by - ay
        l1 = math.hypot(d1x, d1y) or 1.0
        n1x, n1y = d1y / l1, -d1x / l1
        d2x, d2y = cx - bx, cy - by
        l2 = math.hypot(d2x, d2y) or 1.0
        n2x, n2y = d2y / l2, -d2x / l2
        nx, ny = n1x + n2x, n1y + n2y
        nl = math.hypot(nx, ny) or 1.0
        nx /= nl
        ny /= nl
        reach = soft * 0.5 / max(nx * n1x + ny * n1y, 0.35)
        inner.append((bx - nx * reach, by - ny * reach))
        outer.append((bx + nx * reach, by + ny * reach))

    inv_h = 1.0 / max(1e-6, r.h)

    def _col(py: float, alpha_mul: float = 1.0) -> tuple[float, float, float, float]:
        t = (py - r.y) * inv_h
        c = _lerp_color(bottom_color, top_color, t)
        return (c[0], c[1], c[2], c[3] * alpha_mul)

    in_cols = [_col(pt[1], 1.0) for pt in inner]
    out_cols = [_col(pt[1], 0.0) for pt in outer]

    c0 = inner[0]
    cc0 = in_cols[0]
    for i in range(1, count - 1):
        p._tri(c0, inner[i], inner[i + 1], cc0, in_cols[i], in_cols[i + 1])
    for i in range(count):
        j = (i + 1) % count
        p._tri(inner[i], outer[i], outer[j], in_cols[i], out_cols[i], out_cols[j])
        p._tri(inner[i], outer[j], inner[j], in_cols[i], out_cols[j], in_cols[j])


def draw_shadow(
    p,
    r,
    radius: float,
    scale: float = 1.0,
    *,
    spread: float = ut.SHADOW_SPREAD,
    alpha: float = ut.SHADOW_ALPHA,
    offset_y: float = ut.SHADOW_OFFSET_Y,
) -> None:
    """Soft 4-pass ambient drop shadow lifting a floating island above the dimmed viewport."""
    if r.w <= 0.0 or r.h <= 0.0 or alpha <= 0.0:
        return
    sp = max(2.0, spread * scale)
    dy = offset_y * scale
    # 4 smooth concentric layers sum cleanly to soft Gaussian-like ambient occlusion.
    for frac, weight in ((1.0, 0.14), (0.68, 0.22), (0.40, 0.30), (0.18, 0.36)):
        pad = sp * frac
        box = _Box(r.x - pad, r.y - pad + dy * frac, r.w + 2.0 * pad, r.h + 2.0 * pad)
        p.rect(box, (0.0, 0.0, 0.0, alpha * weight), radius + pad * 0.55)


def draw_bordered_rect(
    p,
    r,
    fill,
    border,
    radius: float,
    border_w: float = 1.0,
    *,
    top_fill=None,
) -> None:
    """Crisp rounded rectangle with a clean hairline border and optional vertical gradient fill."""
    if r.w <= 0.0 or r.h <= 0.0:
        return
    bw = max(1.0, float(border_w))
    if border is not None and border[3] > 0.0:
        p.rect(r, border, radius)
        inner = _Box(r.x + bw, r.y + bw, max(0.0, r.w - 2.0 * bw), max(0.0, r.h - 2.0 * bw))
        ir = max(0.0, radius - bw)
    else:
        inner = r
        ir = radius
    if inner.w <= 0.0 or inner.h <= 0.0:
        return
    if top_fill is not None:
        draw_vgrad_rect(p, inner, top_fill, fill, ir)
    else:
        p.rect(inner, fill, ir)


def draw_island(
    p,
    r,
    scale: float = 1.0,
    *,
    radius: float | None = None,
    shadow: bool = True,
    top_sheen: bool = True,
    border=None,
    fill=None,
    top_fill=None,
) -> None:
    """Draw a Floating Editorial Noir island: soft drop shadow + matte gradient + hairline rim."""
    if r.w <= 0.0 or r.h <= 0.0:
        return
    rad = (ut.ISLAND_RADIUS * scale) if radius is None else float(radius)
    bw = max(1.0, round(scale))
    if shadow:
        draw_shadow(p, r, rad, scale)
    draw_bordered_rect(
        p,
        r,
        COLORS["island"] if fill is None else fill,
        COLORS["island-border"] if border is None else border,
        rad,
        bw,
        top_fill=COLORS["island-top"] if top_fill is None else top_fill,
    )
    if top_sheen and r.w > 2.0 * rad + 4.0:
        inset = max(rad * 0.72, 6.0 * scale)
        p.rect(
            _Box(r.x + inset, r.top - bw - max(1.0, 0.8 * scale), r.w - 2.0 * inset, max(1.0, 0.8 * scale)),
            COLORS["island-rim-top"],
            0.0,
        )


def draw_stage(p, r, scale: float = 1.0, *, radius: float | None = None, border=None) -> None:
    """Pure `#000000` gridless preview stage framed by a whisper-clean hairline border."""
    if r.w <= 0.0 or r.h <= 0.0:
        return
    rad = (ut.STAGE_RADIUS * scale) if radius is None else float(radius)
    draw_bordered_rect(
        p,
        r,
        STAGE_BG,
        COLORS["stage-border"] if border is None else border,
        rad,
        max(1.0, round(scale)),
    )


def draw_dot(p, cx: float, cy: float, color, scale: float = 1.0, radius: float = 3.5) -> None:
    """Crisp anti-aliased semantic dot (rarity, live status, category, or active marker)."""
    rgba = (*color[:3], color[3] if len(color) > 3 else 1.0)
    p.circle(cx, cy, max(2.0, radius * scale), rgba)


def draw_pill(
    p,
    r,
    label: str,
    size: float,
    *,
    variant: str = "sec",
    active: bool = False,
    hot: bool = False,
    disabled: bool = False,
    scale: float = 1.0,
    radius: float | None = None,
    dot_color=None,
) -> None:
    """Unified Floating Editorial Noir pill button or tab.

    - `variant="primary"` or non-chip `active=True`: crisp pure-white `#f2f4f8` pill with `#101216` text.
    - `variant="sec"`: matte `#1d1f25` pill with `#313540` border and crisp light text.
    - `variant="ghost"`: borderless tab (subtle dark pill on hover, dim text at rest).
    - `variant="chip"`: compact filter/toggle pill (sleek elevated dark pill with crisp rim & emerald dot when ON, quiet dark well when OFF).
    """
    if r.w <= 0.0 or r.h <= 0.0:
        return
    rad = (ut.PILL_RADIUS * scale) if radius is None else float(radius)
    bw = max(1.0, round(scale))
    resolved_dot = dot_color

    if disabled:
        fill = COLORS["toggle-off"]
        border = COLORS["rule"]
        txt = COLORS["faint"]
    elif variant == "chip":
        if active:
            fill = COLORS["chip-on-hot"] if hot else COLORS["chip-on"]
            border = COLORS["card-sel-border"] if hot else COLORS["chip-on-border"]
            txt = COLORS["text"]
            if resolved_dot is None:
                resolved_dot = COLORS["live-dot"]
        else:
            fill = COLORS["hover"] if hot else COLORS["toggle-off"]
            border = COLORS["card-hover-border"] if hot else COLORS["toggle-off-border"]
            txt = COLORS["text"] if hot else COLORS["dim"]
    elif variant == "primary" or active:
        fill = COLORS["btn-hot"] if hot else COLORS["btn"]
        border = COLORS["btn-border"] if hot else None
        txt = COLORS["btn-text"]
    elif variant == "ghost":
        fill = COLORS["hover"] if hot else None
        border = None
        txt = COLORS["text"] if hot else COLORS["dim"]
    elif variant == "warn":
        fill = COLORS["btn-warn-hot"] if hot else COLORS["btn-warn"]
        border = COLORS["error"] if hot else COLORS["btn-sec-border"]
        txt = COLORS["text"]
    elif variant == "layer":
        fill = COLORS["btn-layer-hot"] if hot else COLORS["btn-layer"]
        border = COLORS["card-hover-border"] if hot else COLORS["btn-sec-border"]
        txt = COLORS["text"]
    else:
        fill = COLORS["btn-sec-hot"] if hot else COLORS["btn-sec"]
        border = COLORS["card-hover-border"] if hot else COLORS["btn-sec-border"]
        txt = COLORS["btn-sec-text"]

    if fill is not None:
        if border is not None:
            draw_bordered_rect(p, r, fill, border, rad, bw)
        else:
            p.rect(r, fill, rad)

    if not label:
        return
    dot_space = (11.0 * scale) if resolved_dot is not None else 0.0
    max_w = max(8.0, r.w - 12.0 * scale - dot_space)
    fitted = p.fit(label, size, max_w)
    tw = p.width(fitted, size)
    total_w = tw + dot_space
    tx = r.x + (r.w - total_w) * 0.5
    if resolved_dot is not None:
        draw_dot(p, tx + 3.0 * scale, r.y + r.h * 0.5, resolved_dot, scale, 2.7)
        tx += dot_space
    p.text(tx, baseline(r, size), fitted, size, txt)


def draw_count_pill(
    p,
    right_x: float,
    cy: float,
    text: str,
    size: float,
    *,
    active: bool = False,
    scale: float = 1.0,
) -> float:
    """Draw a compact right-aligned count badge (e.g. `335`) and return its left X edge."""
    tw = p.width(text, size)
    ph = max(14.0 * scale, size * 1.45)
    pw = max(ph, tw + 10.0 * scale)
    px = right_x - pw
    py = cy - ph * 0.5
    pill_bg = COLORS["count-pill-active"] if active else COLORS["count-pill"]
    txt_col = COLORS["selected-text"] if active else COLORS["dim"]
    p.rect(_Box(px, py, pw, ph), pill_bg, ph * 0.5)
    p.text(px + (pw - tw) * 0.5, py + (ph - size * 0.72) * 0.5, text, size, txt_col)
    return px


def draw_search_field(
    p,
    r,
    query: str,
    placeholder: str,
    size: float,
    *,
    focused: bool = False,
    caret_visible: bool | None = None,
    right_label: str = "",
    right_size: float | None = None,
    scale: float = 1.0,
) -> None:
    """Draw a dark rounded pill search input with a crisp vector magnifying-glass icon."""
    if r.w <= 0.0 or r.h <= 0.0:
        return
    rad = min(r.h * 0.5, ut.INPUT_RADIUS * scale)
    border = COLORS["field-focus"] if focused else COLORS["field-border"]
    draw_bordered_rect(p, r, COLORS["field"], border, rad, max(1.0, round(scale)))

    # Crisp minimalist vector magnifying glass on the left.
    icon_r = max(3.2, 4.2 * scale)
    icon_cx = r.x + 12.0 * scale
    icon_cy = r.y + r.h * 0.5 + 0.8 * scale
    icon_col = COLORS["text"] if (focused and query) else COLORS["dim"] if focused else COLORS["faint"]
    p.ring(icon_cx, icon_cy, icon_r, max(1.1, 1.3 * scale), icon_col)
    handle_d = icon_r * 0.72
    p.segment(
        (icon_cx + handle_d, icon_cy - handle_d),
        (icon_cx + handle_d + 3.2 * scale, icon_cy - handle_d - 3.2 * scale),
        max(1.2, 1.4 * scale),
        icon_col,
    )

    right_reserve = 0.0
    if right_label:
        rsz = max(8.0, size * 0.86) if right_size is None else float(right_size)
        rw = p.width(right_label, rsz)
        if rw + 48.0 * scale < r.w:
            p.text(r.right - 10.0 * scale - rw, baseline(r, rsz), right_label, rsz, COLORS["dim"])
            right_reserve = rw + 14.0 * scale

    show_caret = focused if caret_visible is None else bool(caret_visible)
    tx = r.x + 24.0 * scale
    avail = max(10.0, r.w - 32.0 * scale - right_reserve)
    if query:
        display = p.fit(query + ("|" if show_caret else ""), size, avail)
        p.text(tx, baseline(r, size), display, size, COLORS["text"])
    else:
        if show_caret and focused:
            p.text(tx, baseline(r, size), "|", size, COLORS["text"])
            p.text(tx + 5.0 * scale, baseline(r, size), p.fit(placeholder, size, max(8.0, avail - 5.0 * scale)), size, COLORS["faint"])
        else:
            p.text(tx, baseline(r, size), p.fit(placeholder, size, avail), size, COLORS["faint"])


def draw_close_button(p, r, *, hot: bool = False, scale: float = 1.0) -> None:
    """Crisp minimal close `×` button matching the Floating Editorial Noir header."""
    if r.w <= 0.0 or r.h <= 0.0:
        return
    rad = min(r.h * 0.5, ut.PILL_RADIUS * scale)
    if hot:
        p.rect(r, COLORS["hover"], rad)
    cx = r.x + r.w * 0.5
    cy = r.y + r.h * 0.5
    arm = max(3.5, min(r.w, r.h) * 0.22)
    col = COLORS["text"] if hot else COLORS["dim"]
    lw = max(1.3, 1.5 * scale)
    p.segment((cx - arm, cy - arm), (cx + arm, cy + arm), lw, col)
    p.segment((cx - arm, cy + arm), (cx + arm, cy - arm), lw, col)


def draw_slider(
    p,
    r,
    value_t: float,
    scale: float = 1.0,
    *,
    hot: bool = False,
    dragging: bool = False,
    fill_color=None,
) -> None:
    """Editorial Noir slim track slider with crisp pure-white fill and circular thumb knob."""
    if r.w <= 0.0 or r.h <= 0.0:
        return
    tx, cy, tw, th, thumb_cx = ut.slider_geometry(r.x, r.y, r.w, r.h, value_t, scale)
    track = _Box(tx, cy - th * 0.5, tw, th)
    p.rect(track, COLORS["slider-bg"], th * 0.5)
    fill_w = max(0.0, thumb_cx - tx)
    if fill_w > 0.5:
        p.rect(
            _Box(tx, cy - th * 0.5, fill_w, th),
            COLORS["slider-fill"] if fill_color is None else fill_color,
            th * 0.5,
        )
    thumb_r = (6.4 if (dragging or hot) else 5.4) * scale
    p.circle(thumb_cx, cy, thumb_r + 1.4 * scale, COLORS["slider-thumb-ring"])
    p.circle(thumb_cx, cy, thumb_r, COLORS["slider-thumb"])


def draw_scrollbar(p, track, thumb, *, hot: bool = False, scale: float = 1.0) -> None:
    """Ultra-slim minimal rounded scrollbar."""
    if thumb is None or thumb.w <= 0.0 or thumb.h <= 0.0:
        return
    w = min(thumb.w, max(3.5, 4.5 * scale))
    x = track.x + (track.w - w) * 0.5
    p.rect(_Box(x, thumb.y, w, thumb.h), COLORS["bar-hot"] if hot else COLORS["bar"], w * 0.5)


def draw_live_badge(p, x: float, y: float, label: str, size: float, scale: float = 1.0, *, live: bool = True) -> None:
    """Compact translucent floating `● LIVE 3D` status chip inside the pure-black preview stage."""
    dot_r = 3.0 * scale
    tw = p.width(label, size)
    pw = tw + 22.0 * scale
    ph = max(18.0 * scale, size * 1.65)
    box = _Box(x, y, pw, ph)
    draw_bordered_rect(p, box, COLORS["badge-bg"], COLORS["stage-border"], ph * 0.5, max(1.0, round(scale)))
    draw_dot(p, x + 9.0 * scale, y + ph * 0.5, COLORS["live-dot"] if live else COLORS["faint"], scale, 3.0)
    p.text(x + 16.0 * scale, baseline(box, size), label, size, COLORS["text"] if live else COLORS["dim"])
