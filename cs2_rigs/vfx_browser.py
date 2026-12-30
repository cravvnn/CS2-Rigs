"""Full-viewport Live Animated FX Browser drawn over the 3D View with a pure-black, gridless stage.

Unifies Weapon Combat FX presets, CS2 weapon profiles, Utility Grenades, and Weather.
Plays real 12-frame EEVEE horizontal contact-sheet strips live on the GPU at ~12 fps,
automatically queuing lazy background strip renders when an uncached item is viewed.
"""

from __future__ import annotations

import sys
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.props import StringProperty
from gpu_extras.batch import batch_for_shader

from . import clip_browser, combat_vfx, fx_previews, importer, session, studio_browser, world_fx
from .core import combat_vfx as vfx_core
from .core import log as log_mod
from .core import vfxbrowse as vb
from .core import world_fx as wf_core

# Pure black, zero-grid preview canvas.
STAGE_BG: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
_PREVIEW_IMG_PROP = "cs2rig_vfx_browser_preview"
_DOUBLE_CLICK_SEC = 0.38
_STRIP_CACHE_MAX = 24
_PLAYBACK_FPS = 10.0
_TIMER_INTERVAL = 0.08

COLORS = dict(clip_browser.COLORS)
COLORS.update(
    {
        "stage": STAGE_BG,
        "btn": (0.20, 0.30, 0.50, 1.0),
        "btn-hot": (0.28, 0.42, 0.68, 1.0),
        "btn-sec": (0.22, 0.22, 0.22, 1.0),
        "btn-sec-hot": (0.30, 0.30, 0.30, 1.0),
        "badge-preset": (0.95, 0.66, 0.26, 1.0),
        "badge-utility": (0.92, 0.48, 0.28, 1.0),
        "badge-weather": (0.42, 0.72, 0.96, 1.0),
        "badge-weapon": (0.45, 0.76, 0.90, 1.0),
        "badge-taser": (0.32, 0.86, 1.0, 1.0),
    }
)


def _baseline(r: vb.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


def _draw_strip_frame(r: vb.Rect, texture, frame_idx: int, total_frames: int = vb.STRIP_FRAMES) -> None:
    """Draw one horizontal slice `[frame_idx / N, (frame_idx + 1) / N]` of a GPU contact-sheet strip."""
    if r.w <= 0 or r.h <= 0 or texture is None or total_frames <= 0:
        return
    idx = int(frame_idx) % int(total_frames)
    u0 = idx / float(total_frames)
    u1 = (idx + 1) / float(total_frames)
    shader = gpu.shader.from_builtin("IMAGE")
    pos = [(r.x, r.y), (r.right, r.y), (r.right, r.top), (r.x, r.top)]
    uvs = [(u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0)]
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": pos, "texCoord": uvs})
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_sampler("image", texture)
    batch.draw(shader)


@dataclass
class VfxBrowser:
    """State of the open Live FX Browser, independent of the modal operator."""

    items: list[vb.VfxItem]
    presets_by_key: dict[str, vfx_core.VfxPreset]
    profiles_by_key: dict[str, vfx_core.WeaponVfxProfile]
    preview_dir: Path | None = None
    active_weapon_key: str = ""
    initial_tab: str = "all"
    query: str = ""
    node: int = 0
    tree_scroll: float = 0.0
    list_scroll: float = 0.0
    hover: tuple[str, int] = ("outside", -1)
    dragging: tuple[str, float] | None = None
    focus: int = 0
    shown: vb.VfxItem | None = None
    message: str = ""
    started: float = field(default_factory=time.monotonic)
    _last_click_time: float = 0.0
    _last_click_index: int = -1
    _strip_images: OrderedDict[str, bpy.types.Image | None] = field(default_factory=OrderedDict)
    _strip_textures: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.tree = vb.build_tree(self.items)
        self.node = vb.initial_node_index(self.tree, self.initial_tab)
        self.refilter()
        if self.visible and self.shown is None:
            self.focus = 0
            self.show(self.visible[0])

    def refilter(self) -> None:
        self.visible = vb.filter_items(self.items, self.tree[self.node], self.query)
        self.counts = vb.counts(self.items, self.tree, self.query)
        if not self.visible:
            self.focus = -1
        else:
            self.focus = max(0, min(self.focus, len(self.visible) - 1))

    def show(self, item: vb.VfxItem | None) -> None:
        if item is not None:
            if self.shown is None or (self.shown.kind, self.shown.key) != (item.kind, item.key):
                self.started = time.monotonic()
            self.shown = item
            if self.preview_dir is not None and not fx_previews.has_strip(self.preview_dir, item.kind, item.key):
                fx_previews.request_preview(self.preview_dir, item.kind, item.key)

    def strip_texture(self, item: vb.VfxItem):
        """Return cached GPU texture for `item`'s 12-frame strip, or queue background rendering."""
        fname = vb.strip_filename(item.kind, item.key)
        if fname in self._strip_textures:
            self._strip_images.move_to_end(fname)
            return self._strip_textures[fname]
        if self.preview_dir is None:
            return None
        path = self.preview_dir / fname
        if not (path.is_file() and path.stat().st_size > 0):
            fx_previews.request_preview(self.preview_dir, item.kind, item.key)
            return None

        while len(self._strip_images) >= _STRIP_CACHE_MAX:
            oldest_key = next(iter(self._strip_images))
            self._drop_strip_image(oldest_key)

        try:
            img = bpy.data.images.load(str(path), check_existing=False)
            try:
                img.colorspace_settings.name = "Non-Color"
            except (TypeError, ValueError):
                pass
            img[_PREVIEW_IMG_PROP] = True
            tex = gpu.texture.from_image(img)
            self._strip_images[fname] = img
            self._strip_textures[fname] = tex
            return tex
        except (RuntimeError, OSError):
            return None

    def _drop_strip_image(self, key: str) -> None:
        self._strip_textures.pop(key, None)
        img = self._strip_images.pop(key, None)
        if img is not None:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass

    def cleanup_previews(self) -> None:
        """Free all temporary preview strip images from `bpy.data.images` (0 orphans)."""
        for key in list(self._strip_images.keys()):
            self._drop_strip_image(key)
        self._strip_textures.clear()
        self._strip_images.clear()
        for img in [i for i in bpy.data.images if i.get(_PREVIEW_IMG_PROP)]:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass


def draw_browser(
    p: clip_browser.Painter,
    b: VfxBrowser,
    width: float,
    height: float,
    scale: float,
    now: float,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> vb.Layout:
    """Draw the unified Live FX Browser into a region of `(width, height)`."""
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
    _draw_preview(p, b, lay, now)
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
    title = "Live FX Browser"
    p.text(x, _baseline(h, lay.title), title, lay.title, COLORS["text"])
    x += p.width(title, lay.title) + 14 * s

    n_presets = sum(1 for item in b.items if item.kind == "preset")
    n_util = sum(1 for item in b.items if item.kind == "utility")
    n_weather = sum(1 for item in b.items if item.kind == "weather")
    n_weapons = sum(1 for item in b.items if item.kind == "weapon")
    summary = f"{n_presets} presets · {n_util} utility · {n_weather} weather · {n_weapons} weapons"
    max_summary_w = max(0.0, lay.build_preview_btn.x - x - 12 * s)
    if max_summary_w > 40 * s:
        p.text(x, _baseline(h, lay.small), p.fit(summary, lay.small, max_summary_w), lay.small, COLORS["dim"])

    # "Build All Previews" / live progress Cancel button.
    bp = lay.build_preview_btn
    hot_bp = b.hover[0] == vb.BUILD_PREVIEW_BTN
    job = fx_previews.batch_job()
    if job is not None and job.running:
        bp_label = f"Cancel ({job.done}/{job.total})"
        p.rect(bp, COLORS["btn-hot"] if hot_bp else COLORS["btn"], 4 * s)
    else:
        bp_label = "Build All Previews"
        p.rect(bp, COLORS["btn-sec-hot"] if hot_bp else COLORS["btn-sec"], 4 * s)
    p.text(
        bp.x + (bp.w - p.width(bp_label, lay.small)) / 2,
        _baseline(bp, lay.small),
        p.fit(bp_label, lay.small, bp.w - 8 * s),
        lay.small,
        COLORS["text"],
    )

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
        p.text(
            x,
            _baseline(r, lay.text),
            p.fit("Search weapon FX, grenades, weather...", lay.text, room),
            lay.text,
            COLORS["faint"],
        )
    if now % 1.0 < 0.6:
        p.rect(vb.Rect(x, r.y + 6 * s, max(1, round(1.2 * s)), r.h - 12 * s), COLORS["ct"])


def _badge_color(item: vb.VfxItem) -> tuple[float, float, float, float]:
    if item.kind == "preset":
        return COLORS["badge-preset"]
    if item.kind == "utility":
        return COLORS["badge-utility"]
    if item.kind == "weather":
        return COLORS["badge-weather"]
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


def _telemetry_line(b: VfxBrowser, item: vb.VfxItem) -> str:
    if item.kind == "preset":
        preset = b.presets_by_key.get(item.key, vfx_core.get_preset(item.key))
        mode_lbl = f"Burst ({preset.burst_count}x)" if preset.mode == vfx_core.MODE_BURST else f"Freeze ({preset.shot_phase:.2f})"
        return f"Weapon FX · {mode_lbl} · Intensity {preset.intensity:.2f} · Scale {preset.scale:.2f}"
    if item.kind == "weapon":
        prof = b.profiles_by_key.get(item.key) or vfx_core.fallback_profile(item.key)
        return f"{prof.rpm} RPM · {prof.num_pellets} pellet{'s' if prof.num_pellets != 1 else ''} · {prof.tracer_style.replace('_', ' ')}"
    if item.kind == "utility":
        if item.key == "smoke_sprite":
            return "Utility · CS2 Sprite Cloud · 3.4m Dome · Cycles & EEVEE"
        spec = wf_core.UTILITY_SPECS.get(item.key)
        if spec is not None:
            return f"Utility · Radius {spec.default_radius:.1f}m · Duration {spec.duration_s:.1f}s · Cycles & EEVEE"
        return "Utility FX · Cycles & EEVEE"
    spec = wf_core.WEATHER_SPECS.get(item.key)
    if spec is not None:
        return f"Weather · {spec.kind.title()} · Wind {spec.default_wind_speed:.1f} m/s · Bounds {spec.default_bounds_radius:.0f}m"
    return "Weather · Cycles & EEVEE"


def _draw_preview(p: clip_browser.Painter, b: VfxBrowser, lay: vb.Layout, now: float) -> None:
    s, pane, stage, caption = lay.scale, lay.preview, lay.stage, lay.caption
    p.rect(pane, COLORS["pane"], 6 * s)
    # Pure black (#000000), ZERO-grid preview stage!
    p.rect(stage, STAGE_BG, 4 * s)

    item = b.shown
    if item is None:
        msg = "Select an effect to preview"
        p.text(stage.x + (stage.w - p.width(msg, lay.text)) / 2, stage.y + stage.h / 2, msg, lay.text, COLORS["dim"])
        return

    telemetry_h = 22 * s
    tex = b.strip_texture(item)
    if tex is not None:
        p.flush()
        pad = 6 * s
        avail_w = max(1.0, stage.w - 2 * pad)
        avail_h = max(1.0, stage.h - telemetry_h - 2 * pad)
        aspect = vb.STRIP_FRAME_W / float(vb.STRIP_FRAME_H)
        if avail_w / avail_h >= aspect:
            img_h = avail_h
            img_w = img_h * aspect
        else:
            img_w = avail_w
            img_h = img_w / aspect
        img_rect = vb.Rect(
            stage.x + (stage.w - img_w) / 2,
            stage.y + telemetry_h + (avail_h - img_h) / 2 + pad,
            img_w,
            img_h,
        )
        frame_idx = int((now - b.started) * _PLAYBACK_FPS) % vb.STRIP_FRAMES
        _draw_strip_frame(img_rect, tex, frame_idx, vb.STRIP_FRAMES)
    else:
        if fx_previews.has_failed(item.kind, item.key):
            status = "Live preview unavailable"
        else:
            dots = "." * (int(now * 2.5) % 4)
            status = f"Rendering live animated preview{dots}"
        p.text(
            stage.x + (stage.w - p.width(status, lay.small)) / 2,
            stage.y + telemetry_h + (stage.h - telemetry_h) * 0.5,
            status,
            lay.small,
            COLORS["dim"],
        )

    # Clean telemetry readout along bottom of the pure-black stage.
    telemetry = _telemetry_line(b, item)
    p.text(
        stage.x + 10 * s,
        stage.y + 6 * s,
        p.fit(telemetry, lay.small, stage.w - 20 * s),
        lay.small,
        COLORS["faint"],
    )

    # Caption area below stage.
    y = caption.top - lay.title * 0.9
    p.text(caption.x, y, p.fit(item.label, lay.title, caption.w), lay.title, COLORS["text"])
    y -= 18 * s
    p.text(caption.x, y, p.fit(item.subtitle, lay.small, caption.w), lay.small, _badge_color(item))
    y -= 17 * s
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
                y -= 14 * s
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
    lbl_apply = "Add at Cursor" if item.kind == "utility" else "Apply"
    p.text(
        lay.apply_btn.x + (lay.apply_btn.w - p.width(lbl_apply, lay.text)) / 2,
        _baseline(lay.apply_btn, lay.text),
        lbl_apply,
        lay.text,
        COLORS["text"],
    )

    hot_close = b.hover[0] == "apply_close"
    p.rect(lay.apply_close_btn, COLORS["btn-hot"] if hot_close else COLORS["btn"], 4 * s)
    lbl_close = "Add & Close" if item.kind == "utility" else "Apply & Close"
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
    job = fx_previews.batch_job()
    if b.message:
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(b.message, lay.small, f.w * 0.58), lay.small, COLORS["warn"])
    elif job is not None and job.running:
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(job.progress, lay.small, f.w * 0.58), lay.small, COLORS["dim"])
    else:
        hint = "Click Apply to audition live · Double-click or Enter to apply & close"
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(hint, lay.small, f.w * 0.58), lay.small, COLORS["dim"])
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
    """Close the Live FX Browser cleanly and free all temporary preview strip textures."""
    if not _open:
        return
    browser = _open.get("browser")
    handler = _open.get("handler")
    timer = _open.get("timer")
    window = _open.get("window")
    _open.clear()
    if browser is not None:
        browser.cleanup_previews()
    fx_previews.cancel_worker()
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
    try:
        windows = bpy.context.window_manager.windows if window is not None else ()
    except AttributeError:
        windows = ()
    for screen_window in windows:
        for area in screen_window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


@persistent
def _on_load_pre(*_args) -> None:
    close_browser()
    fx_previews.cancel_all()


def _apply_item(context: bpy.types.Context, browser: VfxBrowser, item: vb.VfxItem) -> bool:
    """Unified Apply dispatching to Weapon Combat FX, Utility Grenades, or Weather."""
    try:
        pkg = sys.modules.get(__package__)

        if item.kind == "utility":
            try:
                sess = session.get()
            except RuntimeError:
                sess = None
            if item.key == "smoke_sprite":
                state = wf_core.default_utility_state(
                    "smoke_grenade",
                    start_frame=context.scene.frame_current,
                    smoke_style=wf_core.SMOKE_STYLE_SPRITE,
                )
            else:
                state = wf_core.default_utility_state(
                    item.key,
                    start_frame=context.scene.frame_current,
                )
            root = world_fx.spawn_utility_fx(context, sess, state)
            if context.mode == "OBJECT" and root.name in context.view_layer.objects:
                for obj in list(context.selected_objects):
                    obj.select_set(False)
                root.select_set(True)
                context.view_layer.objects.active = root
            browser.message = f"Spawned {item.label}: {root.name}"
            if pkg is not None and hasattr(pkg, "_sync_world_fx_controls"):
                pkg._sync_world_fx_controls(context, root=root)
            return True

        if item.kind == "weather":
            state = wf_core.default_weather_state(item.key)
            world_fx.apply_weather(context, state)
            browser.message = f"Applied weather: {item.label}"
            if pkg is not None and hasattr(pkg, "_sync_weather_controls"):
                pkg._sync_weather_controls(context)
            return True

        # Weapon Combat FX ("preset" or "weapon").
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
            preset_key = existing.preset if existing is not None else str(getattr(wm, "cs2rig_vfx_preset", "authentic") or "authentic")
            base = existing if existing is not None else vfx_core.default_state(profile, fire_frame=combat_vfx.sync_fire_frame(context, root))
            new_state = vfx_core.apply_preset_to_state(base, profile, preset_key)
            combat_vfx.apply_fx(context, sess, root, new_state)
            if item.key != wkey:
                browser.message = f"Applied {preset_key} to active {profile.label} (previewed {item.label})"
            else:
                browser.message = f"Applied Combat FX to {profile.label}"

        if pkg is not None and hasattr(pkg, "_sync_vfx_controls"):
            pkg._sync_vfx_controls(context)
        return True
    except Exception as exc:
        log_mod.logger.exception("applying FX browser item %s:%s failed", item.kind, item.key)
        browser.message = str(exc).splitlines()[0] if str(exc) else "Could not apply FX."
        return False


class CS2RIG_OT_browse_combat_vfx(bpy.types.Operator):
    bl_idname = "cs2rig.browse_combat_vfx"
    bl_label = "Browse Live FX"
    bl_description = "Browse Weapon Combat FX, Utility Grenades, and Weather with live looping EEVEE previews"

    initial_tab: StringProperty(
        name="Initial Tab",
        description="Category to focus when opening ('all', 'weapon', 'utility', or 'weather')",
        default="all",
    )

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        close_browser()
        clip_browser.close_browser()
        studio_browser.close_browser()
        from . import map_browser, prop_browser

        prop_browser.close_browser()
        map_browser.close_browser()

        profiles: dict[str, vfx_core.WeaponVfxProfile] = {}
        preview_dir: Path | None = None
        try:
            sess = session.get()
            profiles = sess.vfx_profiles()
            preview_dir = sess.cache.vfx_preview_dir
        except RuntimeError:
            profiles = {k: vfx_core.fallback_profile(k) for k in vfx_core._FALLBACK_SPECS}
            preview_dir = session.cache_root() / "vfx_previews"

        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target) if target is not None else None
        active_wkey = importer.weapon_key(root) if root is not None else ""

        preset_list = [vfx_core.PRESETS[k] for k in vfx_core.PRESET_ORDER]
        items = vb.build_items(preset_list, profiles, include_world_fx=True)
        browser = VfxBrowser(
            items=items,
            presets_by_key=vfx_core.PRESETS,
            profiles_by_key=profiles,
            preview_dir=preview_dir,
            active_weapon_key=active_wkey,
            initial_tab=self.initial_tab,
        )

        wm = context.window_manager
        _open.update(
            browser=browser,
            area=context.area.as_pointer(),
            window=context.window,
            handler=bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_PIXEL"),
            timer=wm.event_timer_add(_TIMER_INTERVAL, window=context.window),
        )
        self._region = clip_browser._window_region(context.area)
        wm.modal_handler_add(self)
        context.area.tag_redraw()
        log_mod.logger.info("live FX browser opened (%s), %d items", self.initial_tab, len(items))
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
            if kind == vb.BUILD_PREVIEW_BTN:
                if fx_previews.batch_running():
                    fx_previews.cancel_batch()
                    browser.message = "Cancelled background preview build."
                elif browser.preview_dir is not None:
                    fx_previews.start_batch_build(browser.preview_dir)
                    browser.message = "Building live FX previews in the background..."
                return {"RUNNING_MODAL"}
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
    fx_previews.cancel_all()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_browse_combat_vfx)
