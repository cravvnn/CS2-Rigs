"""Full-viewport Combat FX Browser drawn over the 3D View with a pure-black, gridless preview stage.

core/vfxbrowse.py computes the item list, category tree, filtering, layout, and hit targets;
this module draws them with gpu and blf and runs the modal operator.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import bpy
import gpu
from bpy.app.handlers import persistent

from . import clip_browser, combat_vfx, importer, session, studio_browser
from .core import combat_vfx as vfx_core
from .core import log as log_mod
from .core import vfxbrowse as vb

# Pure black, zero-grid preview canvas.
STAGE_BG: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
_DOUBLE_CLICK_SEC = 0.38

COLORS = dict(clip_browser.COLORS)
COLORS.update(
    {
        "stage": STAGE_BG,
        "btn": (0.20, 0.30, 0.50, 1.0),
        "btn-hot": (0.28, 0.42, 0.68, 1.0),
        "btn-sec": (0.22, 0.22, 0.22, 1.0),
        "btn-sec-hot": (0.30, 0.30, 0.30, 1.0),
        "badge-preset": (0.95, 0.66, 0.26, 1.0),
        "badge-weapon": (0.45, 0.76, 0.90, 1.0),
        "badge-taser": (0.32, 0.86, 1.0, 1.0),
    }
)


def _baseline(r: vb.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


@dataclass
class VfxBrowser:
    """State of the open Combat FX Browser, independent of the modal operator."""

    items: list[vb.VfxItem]
    presets_by_key: dict[str, vfx_core.VfxPreset]
    profiles_by_key: dict[str, vfx_core.WeaponVfxProfile]
    active_weapon_key: str = ""
    query: str = ""
    node: int = 0
    tree_scroll: float = 0.0
    list_scroll: float = 0.0
    hover: tuple[str, int] = ("outside", -1)
    dragging: tuple[str, float] | None = None
    focus: int = 0
    shown: vb.VfxItem | None = None
    message: str = ""
    _last_click_time: float = 0.0
    _last_click_index: int = -1

    def __post_init__(self) -> None:
        self.tree = vb.build_tree(self.items)
        self.refilter()
        if self.visible and self.shown is None:
            self.focus = 0
            self.shown = self.visible[0]

    def refilter(self) -> None:
        self.visible = vb.filter_items(self.items, self.tree[self.node], self.query)
        self.counts = vb.counts(self.items, self.tree, self.query)
        if not self.visible:
            self.focus = -1
        else:
            self.focus = max(0, min(self.focus, len(self.visible) - 1))

    def show(self, item: vb.VfxItem | None) -> None:
        if item is not None:
            self.shown = item


def draw_browser(
    p: clip_browser.Painter,
    b: VfxBrowser,
    width: float,
    height: float,
    scale: float,
    now: float,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> vb.Layout:
    """Draw the Combat FX Browser into a region of `(width, height)`."""
    lay = vb.compute_layout(width, height, scale, covered)
    s = lay.scale
    p.rect(vb.Rect(0, 0, width, height), COLORS["shade"])
    p.rect(
        vb.Rect(lay.panel.x - 2 * s, lay.panel.y - 4 * s, lay.panel.w + 4 * s, lay.panel.h + 4 * s),
        (0.0, 0.0, 0.0, 0.35),
        10 * s,
    )
    p.rect(lay.panel, COLORS["panel"], 8 * s)
    _draw_header(p, b, lay)
    _draw_tree(p, b, lay)
    _draw_search(p, b, lay, now)
    _draw_list(p, b, lay)
    _draw_preview(p, b, lay)
    _draw_footer(p, b, lay)
    p.flush()
    gpu.state.blend_set("NONE")
    return lay


def _draw_header(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout) -> None:
    s, h = lay.scale, lay.header
    p.rect(h, COLORS["header"], 8 * s)
    p.rect(vb.Rect(h.x, h.y, h.w, h.h / 2), COLORS["header"])
    p.rect(vb.Rect(h.x, h.y, h.w, max(1, round(s))), COLORS["rule"])
    x = h.x + lay.pad + 4 * s
    title = "Combat VFX Browser"
    p.text(x, _baseline(h, lay.title), title, lay.title, COLORS["text"])
    x += p.width(title, lay.title) + 14 * s
    n_presets = sum(1 for item in b.items if item.kind == "preset")
    n_weapons = sum(1 for item in b.items if item.kind == "weapon")
    summary = f"{n_presets} FX presets · {n_weapons} weapon profiles"
    p.text(x, _baseline(h, lay.small), summary, lay.small, COLORS["dim"])

    hot = b.hover[0] == "close"
    c = lay.close
    if hot:
        p.rect(c.inset(5 * s), COLORS["hover"], 4 * s)
    arm = 5 * s
    colour = COLORS["text"] if hot else COLORS["dim"]
    cx, cy = c.x + c.w / 2, c.y + c.h / 2
    p.segment((cx - arm, cy - arm), (cx + arm, cy + arm), 1.6 * s, colour)
    p.segment((cx - arm, cy + arm), (cx + arm, cy - arm), 1.6 * s, colour)


def _draw_tree(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout) -> None:
    s, view = lay.scale, lay.tree
    with p.clipped(view):
        for index, node in enumerate(b.tree):
            r = vb.row_rect(view, lay.row, b.tree_scroll, index)
            if r.top < view.y or r.y > view.top:
                continue
            if index == b.node:
                p.rect(r, COLORS["selected"], 4 * s)
                p.rect(vb.Rect(r.x, r.y + 4 * s, 3 * s, r.h - 8 * s), COLORS["ct"], 1.5 * s)
            elif b.hover == ("tree", index):
                p.rect(r, COLORS["hover"], 4 * s)
            count = b.counts.get(node.key, 0)
            group = node.depth == 0
            colour = COLORS["faint"] if node.dimmed else COLORS["text"] if group or count else COLORS["dim"]
            x = r.x + (8 + 14 * node.depth) * s
            number = str(count)
            number_w = p.width(number, lay.small)
            p.text(
                r.right - 8 * s - number_w,
                _baseline(r, lay.small),
                number,
                lay.small,
                COLORS["faint"] if not count else COLORS["dim"],
            )
            room = r.right - 8 * s - number_w - x - 10 * s
            label = node.label.upper() if group else node.label
            size = lay.small if group else lay.text
            p.text(x, _baseline(r, size), p.fit(label, size, room), size, colour)
    _scrollbar(p, b, lay, "tree", view, len(b.tree), b.tree_scroll)


def _draw_search(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout, now: float) -> None:
    s, r = lay.scale, lay.search
    p.rect(r, COLORS["rule"], 5 * s)
    p.rect(r.inset(max(1, round(s))), COLORS["field"], 4 * s)
    cx, cy = r.x + 13 * s, r.y + r.h / 2 + 1 * s
    p.ring(cx, cy, 4.2 * s, 1.4 * s, COLORS["dim"])
    p.segment((cx + 3.2 * s, cy - 3.2 * s), (cx + 6.5 * s, cy - 6.5 * s), 1.6 * s, COLORS["dim"])
    x = r.x + 26 * s
    shown = f"{len(b.visible)} shown"
    shown_w = p.width(shown, lay.small)
    p.text(r.right - 8 * s - shown_w, _baseline(r, lay.small), shown, lay.small, COLORS["dim"])
    room = r.right - 16 * s - shown_w - x
    if b.query:
        text = p.fit(b.query, lay.text, room)
        p.text(x, _baseline(r, lay.text), text, lay.text, COLORS["text"])
        x += p.width(text, lay.text) + 1 * s
    else:
        p.text(x, _baseline(r, lay.text), p.fit("Type to search presets & weapons", lay.text, room), lay.text, COLORS["faint"])
    if now % 1.0 < 0.6:
        p.rect(vb.Rect(x, r.y + 6 * s, max(1, round(1.2 * s)), r.h - 12 * s), COLORS["ct"])


def _badge_color(item: vb.VfxItem) -> tuple[float, float, float, float]:
    if item.kind == "preset":
        return COLORS["badge-preset"]
    if item.category == "taser":
        return COLORS["badge-taser"]
    return COLORS["badge-weapon"]


def _draw_list(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout) -> None:
    s, view = lay.scale, lay.list
    with p.clipped(view):
        if not b.visible:
            node = b.tree[b.node]
            message = f"No items match '{b.query}'" if b.query else (node.reason or "No items in this category")
            p.text(view.x + 10 * s, view.top - 28 * s, p.fit(message, lay.text, view.w - 20 * s), lay.text, COLORS["dim"])
        top = vb.row_at(view, lay.row, b.list_scroll, len(b.visible), view.top - 1)
        for index in range(max(0, top), len(b.visible)):
            r = vb.row_rect(view, lay.row, b.list_scroll, index)
            if r.top < view.y:
                break
            item = b.visible[index]
            if index == b.focus:
                p.rect(r, COLORS["selected"], 4 * s)
            elif b.hover == ("list", index):
                p.rect(r, COLORS["hover"], 4 * s)

            x = r.x + 10 * s
            if item.swatches:
                sw_w = 5 * s
                sw_h = 12 * s
                sw_y = r.y + (r.h - sw_h) / 2
                for idx, rgb in enumerate(item.swatches[:3]):
                    p.rect(vb.Rect(x + idx * (sw_w + 1.5 * s), sw_y, sw_w, sw_h), (*rgb, 1.0), 1.2 * s)
                x += len(item.swatches[:3]) * (sw_w + 1.5 * s) + 6 * s

            right = r.right - 16 * s
            if item.badge:
                size = round(lay.small * 0.85)
                bw = p.width(item.badge, size) + 10 * s
                bh = round(15 * s)
                br = vb.Rect(right - bw, r.y + (r.h - bh) / 2, bw, bh)
                p.rect(br, COLORS["badge"], bh / 2)
                p.text(br.x + 5 * s, _baseline(br, size), item.badge, size, _badge_color(item))
                right = br.x - 8 * s

            name = p.fit(item.label, lay.text, max(20 * s, right - x))
            p.text(x, _baseline(r, lay.text), name, lay.text, COLORS["text"])
            x += p.width(name, lay.text) + 10 * s
            if item.subtitle and right - x > 36 * s:
                p.text(x, _baseline(r, lay.small), p.fit(item.subtitle, lay.small, right - x), lay.small, COLORS["faint"])
    _scrollbar(p, b, lay, "list", view, len(b.visible), b.list_scroll)


def _scrollbar(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout, name: str, view: vb.Rect, rows: int, scroll: float) -> None:
    bar = vb.thumb(view, lay.row, scroll, rows, lay.scale)
    if bar is None:
        return
    s = lay.scale
    hot = b.hover[0] == f"{name}_bar" or (b.dragging is not None and b.dragging[0] == name)
    w = (6 if hot else 4) * s
    p.rect(vb.Rect(view.right - w - 1 * s, bar.y, w, bar.h), COLORS["bar-hot" if hot else "bar"], w / 2)


def _draw_vfx_stage_graphic(
    p: clip_browser.Painter,
    stage: vb.Rect,
    s: float,
    lay: vb.Layout,
    *,
    flash_rgb: tuple[float, float, float],
    tracer_rgb: tuple[float, float, float],
    smoke_rgb: tuple[float, float, float],
    muzzle_on: bool,
    tracer_on: bool,
    shells_on: bool,
    smoke_on: bool,
    taser: bool = False,
    pellets: int = 1,
    telemetry: tuple[str, ...] | list[str] = (),
) -> None:
    """Clean, pure-black (0,0,0,1) gridless Combat FX visualization + telemetry."""
    mx = stage.x + stage.w * 0.28
    my = stage.y + stage.h * 0.60

    # Minimal barrel silhouette on left (no grid!).
    p.segment((stage.x + 18 * s, my), (mx - 6 * s, my), 5.0 * s, (0.28, 0.30, 0.34, 1.0))

    if smoke_on:
        for i in range(3):
            sx = mx + (16 + i * 20) * s
            sy = my + (10 + i * 10) * s
            p.circle(sx, sy, (11 + i * 5) * s, (*smoke_rgb, 0.22 - i * 0.05))

    if muzzle_on:
        # Soft radial halo + starburst rays.
        p.circle(mx + 6 * s, my, 24 * s, (*flash_rgb, 0.22))
        p.circle(mx + 4 * s, my, 12 * s, (*flash_rgb, 0.55))
        p.circle(mx + 2 * s, my, 5.5 * s, (1.0, 0.98, 0.92, 0.95))
        for deg, length in ((-38, 22), (-14, 34), (0, 42), (14, 34), (38, 22)):
            rad = math.radians(deg)
            p.segment(
                (mx + 2 * s, my),
                (mx + (2 + length * math.cos(rad)) * s, my + (length * math.sin(rad)) * s),
                2.2 * s,
                (*flash_rgb, 0.85),
            )

    if tracer_on:
        end_x = stage.right - 20 * s
        if taser:
            # Electric cyan zigzag arc.
            pts = []
            segs = 7
            for i in range(segs + 1):
                t = i / segs
                px = mx + 8 * s + (end_x - mx - 8 * s) * t
                jitter = (10 * s if i % 2 == 1 else -10 * s) * math.sin(t * math.pi)
                pts.append((px, my + jitter))
            for i in range(segs):
                p.segment(pts[i], pts[i + 1], 2.4 * s, (*tracer_rgb, 0.95))
        elif pellets > 1:
            n_draw = min(pellets, 7)
            for i in range(n_draw):
                frac = (i / max(1, n_draw - 1)) - 0.5
                dy = frac * 48 * s
                p.segment((mx + 24 * s, my + dy * 0.15), (end_x, my + dy), 1.6 * s, (*tracer_rgb, 0.82))
        else:
            p.segment((mx + 26 * s, my), (end_x, my), 2.4 * s, (*tracer_rgb, 0.90))
            p.circle(end_x, my, 2.8 * s, (1.0, 0.98, 0.88, 1.0))

    if shells_on and not taser:
        brass = (0.90, 0.72, 0.30, 0.95)
        for idx, (dx, dy) in enumerate(((-22, 18), (-34, 28), (-48, 20))):
            p.segment(
                (mx + dx * s - 3 * s, my + dy * s - 1.5 * s),
                (mx + dx * s + 3 * s, my + dy * s + 1.5 * s),
                2.6 * s,
                brass if idx == 0 else (*brass[:3], 0.55),
            )

    # Telemetry readout near bottom of pure-black stage.
    ty = stage.y + 28 * s
    for line in reversed(telemetry[:3]):
        p.text(stage.x + 12 * s, ty, p.fit(line, lay.small, stage.w - 24 * s), lay.small, COLORS["dim"])
        ty += 15 * s

    # Bottom 3-swatch palette strip.
    strip_h = 7 * s
    strip_y = stage.y + 9 * s
    strip_w = min(stage.w - 24 * s, 180 * s)
    strip_x = stage.x + (stage.w - strip_w) / 2
    palette = (flash_rgb, tracer_rgb, smoke_rgb)
    seg_w = strip_w / len(palette)
    for idx, rgb in enumerate(palette):
        clamped = tuple(max(0.0, min(1.0, c)) for c in rgb)
        p.rect(vb.Rect(strip_x + idx * seg_w, strip_y, seg_w - 2 * s, strip_h), (*clamped, 1.0), 2 * s)


def _draw_preview(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout) -> None:
    s, pane, stage, caption = lay.scale, lay.preview, lay.stage, lay.caption
    p.rect(pane, COLORS["pane"], 6 * s)
    # Pure black (#000000), ZERO-grid preview stage!
    p.rect(stage, STAGE_BG, 4 * s)

    item = b.shown
    if item is None:
        msg = "Select a preset or weapon profile"
        p.text(stage.x + (stage.w - p.width(msg, lay.text)) / 2, stage.y + stage.h / 2, msg, lay.text, COLORS["dim"])
        return

    if item.kind == "preset":
        preset = b.presets_by_key.get(item.key, vfx_core.get_preset(item.key))
        prof = b.profiles_by_key.get(b.active_weapon_key) if b.active_weapon_key else None
        flash_rgb = prof.flash_color if prof is not None else (preset.swatches[0] if preset.swatches else (1.0, 0.72, 0.28))
        tracer_rgb = prof.tracer_color if prof is not None else (preset.swatches[1] if len(preset.swatches) > 1 else (1.0, 0.86, 0.44))
        smoke_rgb = prof.smoke_color if prof is not None else (preset.swatches[2] if len(preset.swatches) > 2 else (0.62, 0.62, 0.64))
        mode_lbl = f"Burst ({preset.burst_count}x)" if preset.mode == vfx_core.MODE_BURST else f"Freeze (phase {preset.shot_phase:.2f})"
        telemetry = [
            f"Mode: {mode_lbl} · Intensity {preset.intensity:.2f} · Scale {preset.scale:.2f}",
            f"FX: {'Flash ' if preset.muzzle_on else ''}{'Light ' if preset.light_on else ''}{'Shells ' if preset.shells_on else ''}{'Tracer ' if preset.tracer_on is not False else ''}{'Smoke' if preset.smoke_on else ''}".strip(),
        ]
        _draw_vfx_stage_graphic(
            p,
            stage,
            s,
            lay,
            flash_rgb=flash_rgb,
            tracer_rgb=tracer_rgb,
            smoke_rgb=smoke_rgb,
            muzzle_on=preset.muzzle_on,
            tracer_on=preset.tracer_on is not False,
            shells_on=preset.shells_on,
            smoke_on=preset.smoke_on,
            taser=(prof is not None and prof.tracer_style == "taser_arc"),
            pellets=(prof.num_pellets if prof is not None else 1),
            telemetry=telemetry,
        )
    else:
        prof = b.profiles_by_key.get(item.key) or vfx_core.fallback_profile(item.key)
        casing = prof.shell_model.rsplit("/", 1)[-1].removesuffix("_c").removesuffix(".vmdl") if prof.shell_model else "None"
        telemetry = [
            f"Rate: {prof.rpm} RPM ({prof.cycle_time:.3f}s) · Pellets: {prof.num_pellets}",
            f"Shell: {casing} · Silencer: {prof.silencer_type}",
            f"Tracer: {prof.tracer_style.replace('_', ' ')} · Light: {prof.light_power:.0f} W",
        ]
        _draw_vfx_stage_graphic(
            p,
            stage,
            s,
            lay,
            flash_rgb=prof.flash_color,
            tracer_rgb=prof.tracer_color,
            smoke_rgb=prof.smoke_color,
            muzzle_on=True,
            tracer_on=prof.default_tracer or prof.tracer_style == "taser_arc",
            shells_on=bool(prof.shell_model),
            smoke_on=True,
            taser=(prof.tracer_style == "taser_arc"),
            pellets=prof.num_pellets,
            telemetry=telemetry,
        )

    # Caption area below stage.
    y = caption.top - lay.title * 0.9
    p.text(caption.x, y, p.fit(item.label, lay.title, caption.w), lay.title, COLORS["text"])
    y -= 18 * s
    p.text(caption.x, y, p.fit(item.subtitle, lay.small, caption.w), lay.small, _badge_color(item))
    y -= 18 * s
    words = item.description.split()
    line = ""
    lines_drawn = 0
    for word in words:
        cand = f"{line} {word}".strip()
        if p.width(cand, lay.small) <= caption.w:
            line = cand
        else:
            if line:
                p.text(caption.x, y, line, lay.small, COLORS["dim"])
                y -= 15 * s
                lines_drawn += 1
                if lines_drawn >= 3:
                    line = ""
                    break
            line = word
    if line and lines_drawn < 3:
        p.text(caption.x, y, p.fit(line, lay.small, caption.w), lay.small, COLORS["dim"])

    # Action buttons: Apply and Apply & Close.
    hot_apply = b.hover[0] == "apply"
    p.rect(lay.apply_btn, COLORS["btn-sec-hot"] if hot_apply else COLORS["btn-sec"], 4 * s)
    lbl_apply = "Apply"
    p.text(
        lay.apply_btn.x + (lay.apply_btn.w - p.width(lbl_apply, lay.text)) / 2,
        _baseline(lay.apply_btn, lay.text),
        lbl_apply,
        lay.text,
        COLORS["text"],
    )

    hot_close = b.hover[0] == "apply_close"
    p.rect(lay.apply_close_btn, COLORS["btn-hot"] if hot_close else COLORS["btn"], 4 * s)
    lbl_close = "Apply & Close"
    p.text(
        lay.apply_close_btn.x + (lay.apply_close_btn.w - p.width(lbl_close, lay.text)) / 2,
        _baseline(lay.apply_close_btn, lay.text),
        lbl_close,
        lay.text,
        COLORS["text"],
    )


def _draw_footer(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout) -> None:
    s, f = lay.scale, lay.footer
    p.rect(vb.Rect(f.x + lay.pad, f.top - 1, f.w - 2 * lay.pad, max(1, round(s))), COLORS["rule"])
    if b.message:
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(b.message, lay.small, f.w * 0.55), lay.small, COLORS["warn"])
    else:
        hint = "Click Apply to audition live · Double-click or Enter to apply & close"
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(hint, lay.small, f.w * 0.55), lay.small, COLORS["dim"])
    keys = "Up/Down · Enter · Esc closes"
    p.text(f.right - lay.pad - 4 * s - p.width(keys, lay.small), _baseline(f, lay.small), keys, lay.small, COLORS["faint"])


# Active modal browser state.
_open: dict = {}
_PASS = clip_browser._PASS


def _draw_callback() -> None:
    browser = _open.get("browser")
    area = bpy.context.area
    if browser is None or area is None or area.as_pointer() != _open.get("area"):
        return
    region = bpy.context.region
    draw_browser(
        clip_browser.Painter(),
        browser,
        region.width,
        region.height,
        clip_browser._ui_scale(bpy.context),
        time.monotonic(),
        clip_browser._covered(area, region),
    )


def close_browser() -> None:
    """Close the Combat FX Browser cleanly."""
    if not _open:
        return
    handler = _open.get("handler")
    timer = _open.get("timer")
    window = _open.get("window")
    _open.clear()
    if handler is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handler, "WINDOW")
        except ValueError:
            pass
    if timer is not None:
        try:
            bpy.context.window_manager.event_timer_remove(timer)
        except (ReferenceError, ValueError, RuntimeError):
            pass
    for screen_window in bpy.context.window_manager.windows if window is not None else ():
        for area in screen_window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


@persistent
def _on_load_pre(*_args) -> None:
    close_browser()


def _apply_item(context: bpy.types.Context, browser: VfxBrowser, item: vb.VfxItem) -> bool:
    """Apply a Combat FX preset or weapon profile live to the active weapon."""
    try:
        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target) if target is not None else None
        if root is None:
            browser.message = "Select or hold a firearm first."
            return False
        if importer.is_holstered_weapon(root):
            browser.message = "Combat VFX is only available on held or standalone firearms (not holstered)."
            return False

        wkey = importer.weapon_key(root)
        if not combat_vfx.is_firearm(wkey):
            browser.message = f"{wkey or root.name} does not support Combat VFX."
            return False

        sess = session.get()
        profile = sess.vfx_profile(wkey)
        wm = context.window_manager
        existing = combat_vfx.fx_state(root)

        if item.kind == "preset":
            base = existing if existing is not None else vfx_core.default_state(profile, fire_frame=combat_vfx.sync_fire_frame(context, root))
            new_state = vfx_core.apply_preset_to_state(base, profile, item.key)
            combat_vfx.apply_fx(context, sess, root, new_state)
            browser.message = f"Applied preset: {item.label}"
        else:
            # Weapon profile selected: apply active preset to the active weapon.
            preset_key = existing.preset if existing is not None else str(getattr(wm, "cs2rig_vfx_preset", "authentic") or "authentic")
            base = existing if existing is not None else vfx_core.default_state(profile, fire_frame=combat_vfx.sync_fire_frame(context, root))
            new_state = vfx_core.apply_preset_to_state(base, profile, preset_key)
            combat_vfx.apply_fx(context, sess, root, new_state)
            if item.key != wkey:
                browser.message = f"Applied {preset_key} to active {profile.label} (previewed {item.label})"
            else:
                browser.message = f"Applied Combat FX to {profile.label}"

        import sys

        pkg = sys.modules.get(__package__)
        if pkg is not None and hasattr(pkg, "_sync_vfx_controls"):
            pkg._sync_vfx_controls(context)
        return True
    except Exception as exc:
        log_mod.logger.exception("applying combat VFX item %s failed", item.key)
        browser.message = str(exc).splitlines()[0] if str(exc) else "Could not apply Combat FX."
        return False


class CS2RIG_OT_browse_combat_vfx(bpy.types.Operator):
    bl_idname = "cs2rig.browse_combat_vfx"
    bl_label = "Browse Combat FX"
    bl_description = "Browse Combat VFX presets and real CS2 weapon firing profiles with live auditioning"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        close_browser()
        clip_browser.close_browser()
        studio_browser.close_browser()

        profiles: dict[str, vfx_core.WeaponVfxProfile] = {}
        try:
            sess = session.get()
            profiles = sess.vfx_profiles()
        except RuntimeError:
            profiles = {k: vfx_core.fallback_profile(k) for k in vfx_core._FALLBACK_SPECS}

        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target) if target is not None else None
        active_wkey = importer.weapon_key(root) if root is not None else ""

        preset_list = [vfx_core.PRESETS[k] for k in vfx_core.PRESET_ORDER]
        items = vb.build_items(preset_list, profiles)
        browser = VfxBrowser(
            items=items,
            presets_by_key=vfx_core.PRESETS,
            profiles_by_key=profiles,
            active_weapon_key=active_wkey,
        )

        wm = context.window_manager
        _open.update(
            browser=browser,
            area=context.area.as_pointer(),
            window=context.window,
            handler=bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_PIXEL"),
            timer=wm.event_timer_add(0.25, window=context.window),
        )
        self._region = clip_browser._window_region(context.area)
        wm.modal_handler_add(self)
        context.area.tag_redraw()
        log_mod.logger.info("combat VFX browser opened, %d items", len(items))
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        browser = _open.get("browser")
        region = self._region
        if browser is None or region is None or context.area is None:
            close_browser()
            return {"CANCELLED"}
        try:
            region.width
        except ReferenceError:
            close_browser()
            return {"CANCELLED"}
        if event.type in _PASS:
            if event.type == "TIMER":
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        lay = vb.compute_layout(
            region.width,
            region.height,
            clip_browser._ui_scale(context),
            clip_browser._covered(context.area, region),
        )
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        target = vb.hit_test(
            lay,
            x,
            y,
            len(browser.tree),
            browser.tree_scroll,
            len(browser.visible),
            browser.list_scroll,
            has_selection=browser.shown is not None,
        )
        context.area.tag_redraw()
        return self._handle(context, event, browser, lay, target)

    def _column(self, browser: VfxBrowser, lay: vb.Layout, name: str):
        if name == "tree":
            return lay.tree, len(browser.tree), browser.tree_scroll
        return lay.list, len(browser.visible), browser.list_scroll

    def _drag(self, event, browser: VfxBrowser, lay: vb.Layout):
        name, grab = browser.dragging
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            browser.dragging = None
            return {"RUNNING_MODAL"}
        view, rows, _scroll = self._column(browser, lay, name)
        y = event.mouse_y - self._region.y
        new_scroll = vb.scroll_for_thumb(view, lay.row, rows, lay.scale, y + grab)
        if name == "tree":
            browser.tree_scroll = new_scroll
        else:
            browser.list_scroll = new_scroll
        return {"RUNNING_MODAL"}

    def _handle(self, context, event, browser: VfxBrowser, lay: vb.Layout, target: tuple[str, int]):
        kind, index = target
        browser.hover = target
        if browser.dragging is not None:
            return self._drag(event, browser, lay)
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return {"RUNNING_MODAL"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN"}:
            step = 3 * lay.row * (-1 if event.type == "WHEELUPMOUSE" else 1)
            if event.type == "TRACKPADPAN":
                step = event.mouse_prev_y - event.mouse_y
            if kind in {"tree", "tree_bar"}:
                browser.tree_scroll = vb.clamp_scroll(browser.tree_scroll + step, len(browser.tree), lay.row, lay.tree)
            else:
                browser.list_scroll = vb.clamp_scroll(browser.list_scroll + step, len(browser.visible), lay.row, lay.list)
            return {"RUNNING_MODAL"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            close_browser()
            return {"CANCELLED"}
        if event.type == "LEFTMOUSE":
            if kind in {"close", "outside"}:
                close_browser()
                return {"CANCELLED"}
            if kind in {"tree_bar", "list_bar"}:
                name = kind.removesuffix("_bar")
                view, rows, scroll = self._column(browser, lay, name)
                bar = vb.thumb(view, lay.row, scroll, rows, lay.scale)
                if bar is not None:
                    y = event.mouse_y - self._region.y
                    grab = bar.top - y if bar.y <= y <= bar.top else bar.h / 2
                    browser.dragging = (name, grab)
                    return self._drag(event, browser, lay)
                return {"RUNNING_MODAL"}
            if kind == "tree" and 0 <= index < len(browser.tree):
                browser.node = index
                browser.list_scroll = 0.0
                browser.focus = 0
                browser.refilter()
                if browser.visible:
                    browser.show(browser.visible[0])
                return {"RUNNING_MODAL"}
            if kind == "list" and 0 <= index < len(browser.visible):
                now = time.monotonic()
                is_double = index == browser._last_click_index and (now - browser._last_click_time) <= _DOUBLE_CLICK_SEC
                browser._last_click_time = now
                browser._last_click_index = index
                browser.focus = index
                browser.show(browser.visible[index])
                if is_double:
                    if _apply_item(context, browser, browser.visible[index]):
                        close_browser()
                        return {"FINISHED"}
                return {"RUNNING_MODAL"}
            if kind == "apply" and browser.shown is not None:
                _apply_item(context, browser, browser.shown)
                return {"RUNNING_MODAL"}
            if kind == "apply_close" and browser.shown is not None:
                if _apply_item(context, browser, browser.shown):
                    close_browser()
                    return {"FINISHED"}
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}
        if event.type in {"UP_ARROW", "DOWN_ARROW"} and browser.visible:
            step = -1 if event.type == "UP_ARROW" else 1
            browser.focus = min(max(0, browser.focus + step), len(browser.visible) - 1)
            browser.list_scroll = vb.scroll_to_show(browser.list_scroll, browser.focus, lay.row, lay.list)
            browser.show(browser.visible[browser.focus])
            return {"RUNNING_MODAL"}
        if event.type in {"RET", "NUMPAD_ENTER"} and browser.shown is not None:
            if _apply_item(context, browser, browser.shown):
                close_browser()
                return {"FINISHED"}
            return {"RUNNING_MODAL"}
        if event.type == "BACK_SPACE":
            browser.query = "" if event.ctrl else browser.query[:-1]
            browser.list_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.show(browser.visible[0])
            return {"RUNNING_MODAL"}
        if event.unicode and event.unicode.isprintable() and not (event.ctrl or event.alt or event.oskey):
            browser.query += event.unicode
            browser.list_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.show(browser.visible[0])
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}


def register() -> None:
    bpy.utils.register_class(CS2RIG_OT_browse_combat_vfx)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister() -> None:
    close_browser()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_browse_combat_vfx)
