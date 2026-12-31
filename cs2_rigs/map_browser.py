"""Full-viewport Visual 3D Map Browser drawn over the 3D View with real 1080p CS2 map screenshots.

core/mapbrowse.py computes the map list, categories, VPK 1080p screenshot index, layout, and hit
targets; this module draws them with gpu and blf matching CS2 Rigs' fluent Blender-native popout
style (#2b2b2b panel, #232323 wells, #334d80 selection accent, pure-black #000000 preview stage,
Non-Color textures, zero grid drawing) and runs the modal operator `cs2rig.browse_maps`.
"""

from __future__ import annotations

import atexit
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import bpy
import gpu
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader

from . import clip_browser, econ_icons, maps as maps_rt, session
from .core import catalog as catalog_mod
from .core import log as log_mod
from .core import mapbrowse as mb
from .core import maplib
from .core import vpk as vpk_mod

# Pure black, zero-grid preview canvas.
STAGE_BG: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
_SHOT_IMG_PROP = "cs2rig_map_browser_shot"
_DOUBLE_CLICK_SEC = 0.38
_SHOT_CACHE_MAX = 64
_PREFETCH_CARDS = 8
_TIMER_INTERVAL = 0.15


def _rgba(hex_code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    h = hex_code.lstrip("#")
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0, alpha)


COLORS = dict(clip_browser.COLORS)
COLORS.update(
    {
        "shade": (0.0, 0.0, 0.0, 0.45),
        "panel": _rgba("2b2b2b"),
        "pane": _rgba("232323"),
        "panel-border": _rgba("3f4147"),
        "pane-border": _rgba("35373c"),
        "field-border": _rgba("3d3f46"),
        "selected": _rgba("334d80"),
        "stage": STAGE_BG,
        "stage-border": _rgba("34363c"),
        "card-well": STAGE_BG,
        "card-bg": _rgba("2a2b2f"),
        "card-border": _rgba("3a3c42"),
        "card-hover": _rgba("32343a"),
        "card-hover-border": _rgba("4c505a"),
        "card-sel": _rgba("2b3a55"),
        "card-sel-border": _rgba("5c84c8"),
        "btn": _rgba("334d80"),
        "btn-hot": _rgba("40609e"),
        "btn-border": _rgba("4c70b4"),
        "btn-sec": _rgba("2e3035"),
        "btn-sec-border": _rgba("41444c"),
        "btn-sec-hot": _rgba("393c42"),
        "toggle-on": _rgba("334d80"),
        "toggle-off": _rgba("1e1f23"),
        "badge-active": (0.36, 0.72, 0.94, 1.0),
        "badge-defusal": (0.50, 0.74, 0.56, 1.0),
        "badge-arms": (0.87, 0.62, 0.26, 1.0),
        "badge-vanity": (0.76, 0.54, 0.90, 1.0),
        "badge-workshop": (0.92, 0.74, 0.28, 1.0),
        "badge-built": (0.34, 0.78, 0.52, 1.0),
    }
)


def _baseline(r: mb.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


def _draw_bordered_rect(
    p: clip_browser.Painter,
    r: mb.Rect,
    fill,
    border,
    radius: float,
    thickness: float = 1.0,
) -> None:
    if r.w <= 0 or r.h <= 0:
        return
    t = max(1.0, thickness)
    p.rect(r, border, radius)
    p.rect(r.inset(t), fill, max(0.0, radius - t))


def _draw_soft_shadow(p: clip_browser.Painter, r: mb.Rect, s: float, radius: float) -> None:
    for spread, dy, alpha in ((10.0, 4.0, 0.06), (5.0, 2.0, 0.10), (2.0, 1.0, 0.14)):
        sp = spread * s
        oy = dy * s
        p.rect(
            mb.Rect(r.x - sp, r.y - sp - oy, r.w + 2.0 * sp, r.h + 2.0 * sp),
            (0.0, 0.0, 0.0, alpha),
            radius + sp * 0.5,
        )


def _draw_shot_fitted(r: mb.Rect, texture, *, pad: float = 0.0) -> None:
    """Draw a GPU map screenshot texture aspect-fitted inside `r` with alpha blending."""
    if r.w <= 0 or r.h <= 0 or texture is None:
        return
    avail_w = max(1.0, r.w - 2.0 * pad)
    avail_h = max(1.0, r.h - 2.0 * pad)
    tex_w = max(1.0, float(getattr(texture, "width", 16) or 16))
    tex_h = max(1.0, float(getattr(texture, "height", 9) or 9))
    aspect = tex_w / tex_h
    if avail_w / avail_h >= aspect:
        img_h = avail_h
        img_w = img_h * aspect
    else:
        img_w = avail_w
        img_h = img_w / aspect
    x0 = r.x + (r.w - img_w) * 0.5
    y0 = r.y + (r.h - img_h) * 0.5
    shader = gpu.shader.from_builtin("IMAGE")
    pos = [(x0, y0), (x0 + img_w, y0), (x0 + img_w, y0 + img_h), (x0, y0 + img_h)]
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": pos, "texCoord": uvs})
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_sampler("image", texture)
    batch.draw(shader)


def _category_color(category: str) -> tuple[float, float, float, float]:
    if category == mb.CAT_ACTIVE_DUTY:
        return COLORS["badge-active"]
    if category == mb.CAT_DEFUSAL_HOSTAGE:
        return COLORS["badge-defusal"]
    if category == mb.CAT_ARMS_RACE:
        return COLORS["badge-arms"]
    if category == mb.CAT_VANITY:
        return COLORS["badge-vanity"]
    if category == mb.CAT_WORKSHOP:
        return COLORS["badge-workshop"]
    return COLORS["dim"]


# --------------------------------------------------------------------------- #
# Session Builder
# --------------------------------------------------------------------------- #


def _build_screenshot_index(sess: session.Session) -> mb.MapScreenshotIndex:
    """Index 1080p screenshots, 360p fallbacks, and overhead radars from `pak01_dir.vpk`."""
    try:
        entries = list(
            vpk_mod.list_entries(
                sess.install.main_package,
                path_filter="panorama/images/map_icons/screenshots/",
                extensions="vtex_c",
            )
        )
        entries.extend(
            vpk_mod.list_entries(
                sess.install.main_package,
                path_filter="panorama/images/overheadmaps/",
                extensions="vtex_c",
            )
        )
        return mb.resolve_map_screenshots(entries)
    except Exception:
        try:
            return mb.resolve_map_screenshots(sess.entries())
        except Exception:
            return mb.MapScreenshotIndex({}, {}, {})


def _map_is_built(sess: session.Session, gm: catalog_mod.GameMap) -> bool:
    try:
        if maps_rt.library_path(sess, gm).is_file():
            return True
        return maps_rt._old_library(sess, gm.name) is not None
    except Exception:
        return False


def _map_lightmaps_ready(sess: session.Session, gm: catalog_mod.GameMap) -> bool:
    try:
        stamp = maplib.read_stamp(sess.cache.map_dir(gm.name))
        return isinstance(stamp, dict) and int(stamp.get("version", 0) or 0) >= 5
    except Exception:
        return False


def build_browser_from_session(
    sess: session.Session,
    context: bpy.types.Context | None = None,
) -> MapBrowser:
    """Build a populated `MapBrowser` from an active `Session` (safe for both modal UI and headless checks)."""
    official = catalog_mod.maps_in(sess.install.maps_dir)
    ws_dir = getattr(sess.install, "workshop_dir", None)
    workshop = catalog_mod.workshop_maps_from_dir(ws_dir) if (ws_dir is not None and Path(ws_dir).is_dir()) else []
    all_maps = [*official, *workshop]

    shot_index = _build_screenshot_index(sess)
    items = mb.build_map_items(
        all_maps,
        shot_index,
        built_check=lambda gm: _map_is_built(sess, gm),
        lightmaps_check=lambda gm: _map_lightmaps_ready(sess, gm),
    )

    shot_dir = sess.cache.version_dir / "map_screenshots"
    worker = econ_icons.get_worker(sess.converter.cli, sess.install.main_package, shot_dir)

    link_map = True
    map_sky = True
    current_map = ""
    wm = getattr(context, "window_manager", None) if context is not None else None
    if wm is not None:
        link_map = bool(getattr(wm, "cs2rig_map_link", True))
        map_sky = bool(getattr(wm, "cs2rig_map_sky", True))
        current_map = str(getattr(wm, "cs2rig_map", "") or "")

    browser = MapBrowser(
        items=items,
        shot_dir=shot_dir,
        worker=worker,
        link_map=link_map,
        map_sky=map_sky,
    )
    if current_map:
        for idx, item in enumerate(browser.visible):
            if item.name == current_map:
                browser.select_index(idx)
                break
    return browser


# --------------------------------------------------------------------------- #
# Browser State
# --------------------------------------------------------------------------- #


@dataclass
class MapBrowser:
    """State of the open Visual 3D Map Browser, independent of the modal operator."""

    items: list[mb.MapItem]
    shot_dir: Path | None = None
    worker: econ_icons.EconIconWorker | None = None
    category: str = mb.ALL_CATEGORY
    query: str = ""
    rail_scroll: float = 0.0
    grid_scroll: float = 0.0
    link_map: bool = True
    map_sky: bool = True
    hover: tuple[str, int] = ("outside", -1)
    dragging: tuple[str, float] | None = None
    focus: int = 0
    shown: mb.MapItem | None = None
    angle_index: int = 0
    message: str = ""
    _last_click_time: float = 0.0
    _last_click_index: int = -1
    _shot_images: OrderedDict[str, bpy.types.Image | None] = field(default_factory=OrderedDict)
    _shot_textures: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.categories = mb.build_categories(self.items)
        self.counts: dict[str, int] = {}
        self.visible: list[mb.MapItem] = []
        self.refilter()
        if self.visible and self.shown is None:
            self.select_index(0)

    def refilter(self) -> None:
        self.visible = mb.filter_maps(self.items, category=self.category, query=self.query)
        self.counts = mb.category_counts(self.items, self.categories, query=self.query)
        if not self.visible:
            self.focus = -1
            self.shown = None
            self.angle_index = 0
        else:
            self.focus = max(0, min(self.focus, len(self.visible) - 1))
            if self.shown is None or self.shown not in self.visible:
                self.shown = self.visible[self.focus]
                self.angle_index = 0

    def select_index(self, index: int) -> None:
        if not self.visible:
            self.focus = -1
            self.shown = None
            self.angle_index = 0
            return
        idx = max(0, min(index, len(self.visible) - 1))
        self.focus = idx
        item = self.visible[idx]
        if self.shown is None or self.shown.name != item.name:
            self.shown = item
            self.angle_index = 0
        if self.worker is not None and item.screenshots:
            self.worker.request(item.screenshots[0], priority=True)
            for extra in item.screenshots[1:]:
                self.worker.request(extra, priority=False)

    def step_angle(self, delta: int) -> None:
        if self.shown is None or len(self.shown.screenshots) <= 1:
            return
        n = len(self.shown.screenshots)
        self.angle_index = (self.angle_index + delta) % n
        if self.worker is not None:
            self.worker.request(self.shown.screenshots[self.angle_index], priority=True)

    def current_screenshot_vtex(self) -> str:
        if self.shown is None or not self.shown.screenshots:
            return ""
        idx = self.angle_index % len(self.shown.screenshots)
        return self.shown.screenshots[idx]

    def screenshot_texture(self, vtex_path: str, *, priority: bool = True):
        """Return a cached Non-Color GPU texture for `vtex_path`, or queue background extraction."""
        if not vtex_path:
            return None
        key = mb.screenshot_cache_key(vtex_path)
        if not key:
            return None
        if key in self._shot_textures:
            self._shot_images.move_to_end(key)
            return self._shot_textures[key]
        if self.shot_dir is None:
            return None

        png_path = econ_icons.icon_path(self.shot_dir, vtex_path)
        if png_path is None or not (png_path.is_file() and png_path.stat().st_size > 0):
            if self.worker is not None:
                self.worker.request(vtex_path, priority=priority)
            return None

        while len(self._shot_images) >= _SHOT_CACHE_MAX:
            oldest_key = next(iter(self._shot_images))
            self._drop_shot_image(oldest_key)

        try:
            img = bpy.data.images.load(str(png_path), check_existing=False)
            # POST_PIXEL draws directly in display sRGB; Non-Color prevents double-gamma darkening.
            try:
                img.colorspace_settings.name = "Non-Color"
            except (TypeError, ValueError):
                pass
            img[_SHOT_IMG_PROP] = True
            tex = gpu.texture.from_image(img)
            self._shot_images[key] = img
            self._shot_textures[key] = tex
            return tex
        except (RuntimeError, OSError):
            return None

    def _drop_shot_image(self, key: str) -> None:
        self._shot_textures.pop(key, None)
        img = self._shot_images.pop(key, None)
        if img is not None:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass

    def cleanup_screenshots(self) -> None:
        """Stop background screenshot extraction and free every temporary image (0 orphans)."""
        if self.worker is not None:
            self.worker.cancel()
            self.worker = None
        for key in list(self._shot_images.keys()):
            self._drop_shot_image(key)
        self._shot_textures.clear()
        self._shot_images.clear()
        for img in [i for i in bpy.data.images if i.get(_SHOT_IMG_PROP)]:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass


# --------------------------------------------------------------------------- #
# Fluent Blender-Native GPU Drawing
# --------------------------------------------------------------------------- #


def draw_browser(
    p: clip_browser.Painter,
    b: MapBrowser,
    width: float,
    height: float,
    scale: float,
    now: float,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> mb.MapLayout:
    """Draw the Visual 3D Map Browser into `(width, height)`."""
    lay = mb.compute_layout(width, height, scale, covered)
    s = lay.scale
    p.rect(mb.Rect(0, 0, width, height), COLORS["shade"])
    _draw_soft_shadow(p, lay.panel, s, 10 * s)
    _draw_bordered_rect(p, lay.panel, COLORS["panel"], COLORS["panel-border"], 9 * s, max(1.0, round(s)))

    _draw_header(p, b, lay, now)
    _draw_rail(p, b, lay)
    _draw_grid(p, b, lay)
    _draw_inspector(p, b, lay)
    _draw_footer(p, b, lay)

    p.flush()
    gpu.state.blend_set("NONE")
    return lay


def _draw_header(p: clip_browser.Painter, b: MapBrowser, lay: mb.MapLayout, now: float) -> None:
    s, h = lay.scale, lay.header
    inner_h = mb.Rect(
        h.x + max(1.0, round(s)),
        h.y,
        max(0.0, h.w - 2 * max(1.0, round(s))),
        max(0.0, h.h - max(1.0, round(s))),
    )
    p.rect(inner_h, COLORS["header"], 8 * s)
    p.rect(mb.Rect(inner_h.x, inner_h.y, inner_h.w, inner_h.h / 2), COLORS["header"])
    p.rect(mb.Rect(inner_h.x, h.y, inner_h.w, max(1, round(s))), COLORS["rule"])

    x = h.x + lay.pad + 4 * s
    title = "CS2 Maps"
    p.text(x, _baseline(h, lay.title), title, lay.title, COLORS["text"])
    x += p.width(title, lay.title) + 14 * s
    total = b.counts.get(mb.ALL_CATEGORY, len(b.items))
    built_n = sum(1 for item in b.items if item.built)
    summary = f"{total:,} maps" + (f" · {built_n} built" if built_n else "")
    p.text(x, _baseline(h, lay.small), summary, lay.small, COLORS["dim"])

    # Search box inside top header bar.
    sr = lay.search
    _draw_bordered_rect(p, sr, COLORS["field"], COLORS["field-border"], 5 * s, max(1.0, round(s)))
    cx, cy = sr.x + 12 * s, sr.y + sr.h / 2 + 1 * s
    p.ring(cx, cy, 4.0 * s, 1.3 * s, COLORS["dim"])
    p.segment((cx + 3.0 * s, cy - 3.0 * s), (cx + 6.0 * s, cy - 6.0 * s), 1.5 * s, COLORS["dim"])
    sx = sr.x + 24 * s
    room = max(10.0, sr.right - 8 * s - sx)
    if b.query:
        shown = p.fit(b.query, lay.small, room)
        p.text(sx, _baseline(sr, lay.small), shown, lay.small, COLORS["text"])
        sx += p.width(shown, lay.small) + 1 * s
    else:
        p.text(sx, _baseline(sr, lay.small), p.fit("Search CS2 & Workshop maps...", lay.small, room), lay.small, COLORS["faint"])
    if now % 1.0 < 0.6:
        p.rect(mb.Rect(sx, sr.y + 5 * s, max(1, round(1.2 * s)), sr.h - 10 * s), COLORS["ct"])

    # Close button.
    hot = b.hover[0] == "close"
    c = lay.close
    if hot:
        _draw_bordered_rect(p, c.inset(5 * s), COLORS["hover"], COLORS["card-hover-border"], 4 * s, max(1.0, round(s)))
    arm = 5 * s
    colour = COLORS["text"] if hot else COLORS["dim"]
    ccx, ccy = c.x + c.w / 2, c.y + c.h / 2
    p.segment((ccx - arm, ccy - arm), (ccx + arm, ccy + arm), 1.6 * s, colour)
    p.segment((ccx - arm, ccy + arm), (ccx + arm, ccy - arm), 1.6 * s, colour)


def _draw_rail(p: clip_browser.Painter, b: MapBrowser, lay: mb.MapLayout) -> None:
    s, view = lay.scale, lay.rail
    _draw_bordered_rect(p, view, COLORS["pane"], COLORS["pane-border"], 6 * s, max(1.0, round(s)))
    with p.clipped(view.inset(max(1.0, round(s)))):
        for idx, node in enumerate(b.categories):
            r = mb.rail_row_rect(view, lay.row, b.rail_scroll, idx)
            if r.top < view.y or r.y > view.top:
                continue
            active = node.key == b.category
            if active:
                p.rect(r.inset(3 * s, 1.5 * s), COLORS["selected"], 4 * s)
                p.rect(mb.Rect(r.x + 3 * s, r.y + 5 * s, 2.5 * s, r.h - 10 * s), COLORS["ct"], 1.2 * s)
            elif b.hover == ("rail", idx):
                p.rect(r.inset(3 * s, 1.5 * s), COLORS["hover"], 4 * s)
            count = b.counts.get(node.key, 0)
            num = f"{count:,}"
            num_w = p.width(num, lay.small)
            num_col = COLORS["text"] if active else (COLORS["dim"] if count else COLORS["faint"])
            p.text(r.right - 10 * s - num_w, _baseline(r, lay.small), num, lay.small, num_col)
            tx = r.x + 12 * s
            room = max(12.0, r.right - 14 * s - num_w - tx)
            p.text(
                tx,
                _baseline(r, lay.text),
                p.fit(node.label, lay.text, room),
                lay.text,
                COLORS["text"] if active or count else COLORS["dim"],
            )
    _draw_scrollbar(p, b, lay, "rail", view, len(b.categories) * lay.row, b.rail_scroll)


def _draw_scrollbar(
    p: clip_browser.Painter,
    b: MapBrowser,
    lay: mb.MapLayout,
    name: str,
    view: mb.Rect,
    total_h: float,
    scroll: float,
) -> None:
    bar = mb.thumb(view, total_h, scroll, lay.scale)
    if bar is None:
        return
    s = lay.scale
    hot = b.hover[0] == f"{name}_bar" or (b.dragging is not None and b.dragging[0] == name)
    w = (6 if hot else 4) * s
    p.rect(mb.Rect(view.right - w - 2 * s, bar.y, w, bar.h), COLORS["bar-hot" if hot else "bar"], w / 2)


def _draw_button(
    p: clip_browser.Painter,
    r: mb.Rect,
    label: str,
    lay: mb.MapLayout,
    *,
    bg,
    border=None,
    text_color=None,
    size: float | None = None,
) -> None:
    s = lay.scale
    sz = lay.small if size is None else size
    if border is not None:
        _draw_bordered_rect(p, r, bg, border, 5 * s, max(1.0, round(s)))
    else:
        p.rect(r, bg, 5 * s)
    fitted = p.fit(label, sz, max(10.0, r.w - 8 * s))
    tw = p.width(fitted, sz)
    p.text(r.x + (r.w - tw) * 0.5, _baseline(r, sz), fitted, sz, text_color or COLORS["text"])


def _draw_toggle(p: clip_browser.Painter, r: mb.Rect, label: str, active: bool, hot: bool, lay: mb.MapLayout) -> None:
    s = lay.scale
    _draw_bordered_rect(
        p,
        r,
        COLORS["hover"] if hot else COLORS["field"],
        COLORS["card-hover-border"] if hot else COLORS["field-border"],
        4 * s,
        max(1.0, round(s)),
    )
    box_s = round(12 * s)
    box = mb.Rect(r.x + 6 * s, r.y + (r.h - box_s) / 2, box_s, box_s)
    p.rect(box, COLORS["toggle-on"] if active else COLORS["toggle-off"], 2.5 * s)
    if active:
        p.segment((box.x + 2.5 * s, box.y + box.h * 0.48), (box.x + box.w * 0.44, box.y + 2.5 * s), 1.6 * s, COLORS["text"])
        p.segment((box.x + box.w * 0.44, box.y + 2.5 * s), (box.right - 2.2 * s, box.top - 2.5 * s), 1.6 * s, COLORS["text"])
    tx = box.right + 6 * s
    p.text(
        tx,
        _baseline(r, lay.small),
        p.fit(label, lay.small, max(10.0, r.right - tx - 4 * s)),
        lay.small,
        COLORS["text"] if active else COLORS["dim"],
    )


def _draw_grid(p: clip_browser.Painter, b: MapBrowser, lay: mb.MapLayout) -> None:
    s, view = lay.scale, lay.grid
    _draw_bordered_rect(p, view, COLORS["pane"], COLORS["pane-border"], 6 * s, max(1.0, round(s)))
    count = len(b.visible)
    total_h = mb.grid_total_height(lay, count)
    shot_draws: list[tuple[mb.Rect, Any]] = []

    with p.clipped(view.inset(max(1.0, round(s)))):
        if count == 0:
            msg = f"No maps match '{b.query}'" if b.query else "No maps in this category"
            p.text(view.x + 14 * s, view.top - 30 * s, p.fit(msg, lay.text, view.w - 28 * s), lay.text, COLORS["dim"])
        else:
            cols = max(1, lay.grid_cols)
            step_y = lay.card_h + lay.card_gap
            first_row = max(0, int(max(0.0, b.grid_scroll - lay.pad) // max(1.0, step_y)))
            last_row = int((b.grid_scroll + view.h) // max(1.0, step_y)) + 1
            start_idx = first_row * cols
            end_idx = min(count, (last_row + 1) * cols)

            for idx in range(start_idx, end_idx):
                card = mb.grid_card_rect(lay, idx, b.grid_scroll)
                if card.top < view.y or card.y > view.top:
                    continue
                item = b.visible[idx]
                selected = idx == b.focus
                hovered = b.hover == ("card", idx)
                if selected:
                    bg, border, bw = COLORS["card-sel"], COLORS["card-sel-border"], max(1.5, round(1.5 * s))
                elif hovered:
                    bg, border, bw = COLORS["card-hover"], COLORS["card-hover-border"], max(1.0, round(s))
                else:
                    bg, border, bw = COLORS["card-bg"], COLORS["card-border"], max(1.0, round(s))
                _draw_bordered_rect(p, card, bg, border, 6 * s, bw)

                # Pure-black (#000000) 16:9 screenshot well.
                label_h = round(38 * s)
                well = mb.Rect(card.x + 4 * s, card.y + label_h, card.w - 8 * s, max(1.0, card.h - label_h - 4 * s))
                p.rect(well, STAGE_BG, 4 * s)

                cat_col = _category_color(item.category)
                p.rect(mb.Rect(card.x + 5 * s, card.y + label_h - 2 * s, card.w - 10 * s, 2.0 * s), cat_col, 1.0 * s)

                vtex = item.primary_screenshot
                tex = b.screenshot_texture(vtex, priority=True) if vtex else None
                if tex is not None:
                    shot_draws.append((well, tex))
                else:
                    tag = "WORKSHOP" if item.source == "workshop" else item.name.upper()
                    tag_fit = p.fit(tag, lay.small, max(10.0, well.w - 12 * s))
                    tw = p.width(tag_fit, lay.small)
                    p.text(
                        well.x + (well.w - tw) * 0.5,
                        _baseline(well, lay.small),
                        tag_fit,
                        lay.small,
                        COLORS["faint"],
                    )

                # Built status pill on top-right of card well.
                if item.built:
                    pill_txt = "BUILT"
                    pw = p.width(pill_txt, round(lay.small * 0.85)) + 10 * s
                    ph = round(15 * s)
                    pr = mb.Rect(well.right - pw - 5 * s, well.top - ph - 5 * s, pw, ph)
                    p.rect(pr, (0.08, 0.14, 0.10, 0.85), 3 * s)
                    p.text(pr.x + 5 * s, _baseline(pr, round(lay.small * 0.85)), pill_txt, round(lay.small * 0.85), COLORS["badge-built"])

                # Card title & internal map name.
                p.text(
                    card.x + 8 * s,
                    card.y + 19 * s,
                    p.fit(item.label, lay.text, card.w - 16 * s),
                    lay.text,
                    COLORS["text"],
                )
                sub_right = f"{len(item.screenshots)} shots" if len(item.screenshots) > 1 else item.source
                sr_w = p.width(sub_right, round(lay.small * 0.9))
                p.text(
                    card.right - 8 * s - sr_w,
                    card.y + 5 * s,
                    sub_right,
                    round(lay.small * 0.9),
                    COLORS["faint"],
                )
                p.text(
                    card.x + 8 * s,
                    card.y + 5 * s,
                    p.fit(item.name, round(lay.small * 0.9), max(20.0, card.w - 20 * s - sr_w)),
                    round(lay.small * 0.9),
                    COLORS["dim"],
                )

            # Prefetch next cards below the fold.
            if b.worker is not None:
                pf_end = min(count, end_idx + _PREFETCH_CARDS)
                for idx in range(end_idx, pf_end):
                    vtex = b.visible[idx].primary_screenshot
                    if vtex:
                        b.worker.request(vtex, priority=False)

        if shot_draws:
            p.flush()
            for box, tex in shot_draws:
                _draw_shot_fitted(box, tex, pad=0.0)

    _draw_scrollbar(p, b, lay, "grid", view, total_h, b.grid_scroll)


def _draw_inspector(p: clip_browser.Painter, b: MapBrowser, lay: mb.MapLayout) -> None:
    s, pane, stage, meta = lay.scale, lay.inspector, lay.stage, lay.meta
    _draw_bordered_rect(p, pane, COLORS["pane"], COLORS["pane-border"], 6 * s, max(1.0, round(s)))

    item = b.shown
    if item is None:
        _draw_bordered_rect(p, stage, STAGE_BG, COLORS["stage-border"], 6 * s, max(1.0, round(s)))
        msg = "Select a CS2 map to preview"
        p.text(stage.x + (stage.w - p.width(msg, lay.text)) * 0.5, _baseline(stage, lay.text), msg, lay.text, COLORS["dim"])
    else:
        _draw_bordered_rect(p, stage, STAGE_BG, COLORS["stage-border"], 6 * s, max(1.0, round(s)))
        vtex = b.current_screenshot_vtex()
        tex = b.screenshot_texture(vtex, priority=True) if vtex else None
        if tex is not None:
            p.flush()
            _draw_shot_fitted(stage.inset(max(1.0, round(s))), tex, pad=0.0)
        else:
            if vtex and b.worker is not None and not b.worker.has_failed(vtex):
                status = "Loading 1080p CS2 screenshot..."
            elif item.source == "workshop":
                status = "Workshop map (no bundled VPK preview)"
            else:
                status = "No 1080p screenshot available"
            sw = p.width(status, lay.small)
            p.text(stage.x + (stage.w - sw) * 0.5, _baseline(stage, lay.small), status, lay.small, COLORS["dim"])

        # Angle cycler row when multiple screenshots exist.
        n_shots = len(item.screenshots)
        if n_shots > 1:
            _draw_button(
                p,
                lay.prev_angle_btn,
                "< Prev",
                lay,
                bg=COLORS["btn-sec-hot"] if b.hover[0] == "prev_angle" else COLORS["btn-sec"],
                border=COLORS["card-hover-border"] if b.hover[0] == "prev_angle" else COLORS["btn-sec-border"],
            )
            angle_txt = f"Angle {(b.angle_index % n_shots) + 1} / {n_shots}"
            aw = p.width(angle_txt, lay.small)
            p.text(
                lay.angle_label.x + (lay.angle_label.w - aw) * 0.5,
                _baseline(lay.angle_label, lay.small),
                angle_txt,
                lay.small,
                COLORS["dim"],
            )
            _draw_button(
                p,
                lay.next_angle_btn,
                "Next >",
                lay,
                bg=COLORS["btn-sec-hot"] if b.hover[0] == "next_angle" else COLORS["btn-sec"],
                border=COLORS["card-hover-border"] if b.hover[0] == "next_angle" else COLORS["btn-sec-border"],
            )

        # Metadata text block below angle cycler.
        y = meta.top - lay.title
        p.text(meta.x, y, p.fit(item.label, lay.title, meta.w), lay.title, COLORS["text"])
        y -= 18 * s
        cat_col = _category_color(item.category)
        src_label = "Steam Workshop" if item.source == "workshop" else "Official CS2"
        p.text(meta.x, y, p.fit(f"{item.category_label} · {src_label}", lay.small, meta.w), lay.small, cat_col)
        y -= 17 * s
        p.text(meta.x, y, p.fit(f"Map ID: {item.name}", lay.small, meta.w), lay.small, COLORS["dim"])
        y -= 17 * s
        if item.built:
            status_line = "Cached .blend Ready · Lightmaps Ready" if item.lightmaps_ready else "Cached .blend Ready"
            status_col = COLORS["badge-built"]
        else:
            status_line = "Builds once into cached .blend on first Add Map"
            status_col = COLORS["faint"]
        p.text(meta.x, y, p.fit(status_line, lay.small, meta.w), lay.small, status_col)

    # Toggles row: Link & Map Sky & Lights.
    _draw_toggle(p, lay.link_toggle, "Link", b.link_map, b.hover[0] == "link_toggle", lay)
    _draw_toggle(p, lay.sky_toggle, "Map Sky & Lights", b.map_sky, b.hover[0] == "sky_toggle", lay)

    # Action buttons: Env Only & Add Map.
    if item is not None:
        _draw_button(
            p,
            lay.env_btn,
            "Env Only",
            lay,
            bg=COLORS["btn-sec-hot"] if b.hover[0] == "env_btn" else COLORS["btn-sec"],
            border=COLORS["card-hover-border"] if b.hover[0] == "env_btn" else COLORS["btn-sec-border"],
            size=lay.text,
        )
        _draw_button(
            p,
            lay.add_btn,
            "Add Map",
            lay,
            bg=COLORS["btn-hot"] if b.hover[0] == "add_btn" else COLORS["btn"],
            border=COLORS["btn-border"],
            size=lay.text,
        )


def _draw_footer(p: clip_browser.Painter, b: MapBrowser, lay: mb.MapLayout) -> None:
    s, f = lay.scale, lay.footer
    p.rect(mb.Rect(f.x + lay.pad, f.top - 1, f.w - 2 * lay.pad, max(1, round(s))), COLORS["rule"])
    if b.message:
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(b.message, lay.small, f.w * 0.58), lay.small, COLORS["warn"])
    else:
        hint = "Double-click a map or press Enter to Add Map · [ / ] cycles 1080p angles"
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(hint, lay.small, f.w * 0.58), lay.small, COLORS["dim"])
    keys = "Arrows · [ / ] · Enter · Esc"
    p.text(f.right - lay.pad - 4 * s - p.width(keys, lay.small), _baseline(f, lay.small), keys, lay.small, COLORS["faint"])


# --------------------------------------------------------------------------- #
# Modal Operator & Lifecycle
# --------------------------------------------------------------------------- #

_open: dict[str, Any] = {}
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
    """Close the Visual 3D Map Browser cleanly, stopping workers and freeing all preview images (0 orphans)."""
    if not _open:
        return
    browser = _open.get("browser")
    handler = _open.get("handler")
    timer = _open.get("timer")
    window = _open.get("window")
    _open.clear()
    if browser is not None:
        browser.cleanup_screenshots()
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


def open_browser() -> None:
    """Invoke the Visual 3D Map Browser modal operator."""
    bpy.ops.cs2rig.browse_maps("INVOKE_DEFAULT")


@persistent
def _on_load_pre(*_args) -> None:
    close_browser()


def _invoke_map_action(context: bpy.types.Context, browser: MapBrowser, item: mb.MapItem, *, env_only: bool = False) -> bool:
    wm = context.window_manager
    try:
        if hasattr(wm, "cs2rig_map_source") and wm.cs2rig_map_source != "all":
            if (wm.cs2rig_map_source == "official" and item.source != "official") or (
                wm.cs2rig_map_source == "workshop" and item.source != "workshop"
            ):
                wm.cs2rig_map_source = "all"
        wm.cs2rig_map = item.name
        wm.cs2rig_map_link = bool(browser.link_map)
        wm.cs2rig_map_sky = bool(browser.map_sky)
    except Exception as exc:
        log_mod.logger.exception("selecting map %s failed", item.name)
        browser.message = str(exc).splitlines()[0] if str(exc) else "Could not select map."
        return False

    close_browser()
    try:
        if env_only:
            bpy.ops.cs2rig.add_map_environment("INVOKE_DEFAULT")
        else:
            bpy.ops.cs2rig.add_map("INVOKE_DEFAULT", name=item.name)
        return True
    except Exception as exc:
        log_mod.logger.exception("invoking map action for %s failed", item.name)
        return False


class CS2RIG_OT_browse_maps(bpy.types.Operator):
    bl_idname = "cs2rig.browse_maps"
    bl_label = "Browse Maps"
    bl_description = "Browse official CS2, vanity backdrop, and Steam Workshop maps with 1080p 3D screenshots"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        clip_browser.close_all_browsers()

        try:
            sess = session.get()
        except RuntimeError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        browser = build_browser_from_session(sess, context)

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
        log_mod.logger.info("map browser opened, %d maps", len(browser.items))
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

        lay = mb.compute_layout(
            region.width,
            region.height,
            clip_browser._ui_scale(context),
            clip_browser._covered(context.area, region),
        )
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        has_multi = browser.shown is not None and len(browser.shown.screenshots) > 1
        target = mb.hit_test(
            lay,
            x,
            y,
            rail_rows=len(browser.categories),
            rail_scroll=browser.rail_scroll,
            item_count=len(browser.visible),
            grid_scroll=browser.grid_scroll,
            has_selection=browser.shown is not None,
            has_multi_angles=has_multi,
        )
        context.area.tag_redraw()
        return self._handle(context, event, browser, lay, target)

    def _column(self, browser: MapBrowser, lay: mb.MapLayout, name: str):
        if name == "rail":
            return lay.rail, len(browser.categories) * lay.row, browser.rail_scroll
        return lay.grid, mb.grid_total_height(lay, len(browser.visible)), browser.grid_scroll

    def _drag(self, event, browser: MapBrowser, lay: mb.MapLayout):
        name, grab = browser.dragging
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            browser.dragging = None
            return {"RUNNING_MODAL"}
        view, total_h, _scroll = self._column(browser, lay, name)
        y = event.mouse_y - self._region.y
        new_scroll = mb.scroll_for_thumb(view, total_h, lay.scale, y + grab)
        if name == "rail":
            browser.rail_scroll = new_scroll
        else:
            browser.grid_scroll = new_scroll
        return {"RUNNING_MODAL"}

    def _handle(self, context, event, browser: MapBrowser, lay: mb.MapLayout, target: tuple[str, int]):
        kind, index = target
        browser.hover = target
        if browser.dragging is not None:
            return self._drag(event, browser, lay)
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return {"RUNNING_MODAL"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN"}:
            if kind in {"rail", "rail_bar"}:
                step = 3 * lay.row * (-1 if event.type == "WHEELUPMOUSE" else 1)
                if event.type == "TRACKPADPAN":
                    step = event.mouse_prev_y - event.mouse_y
                total_h = len(browser.categories) * lay.row
                browser.rail_scroll = mb.clamp_scroll(browser.rail_scroll + step, total_h, lay.rail.h)
            else:
                step = (lay.card_h * 0.45) * (-1 if event.type == "WHEELUPMOUSE" else 1)
                if event.type == "TRACKPADPAN":
                    step = event.mouse_prev_y - event.mouse_y
                total_h = mb.grid_total_height(lay, len(browser.visible))
                browser.grid_scroll = mb.clamp_scroll(browser.grid_scroll + step, total_h, lay.grid.h)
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
            if kind in {"rail_bar", "grid_bar"}:
                name = kind.removesuffix("_bar")
                view, total_h, scroll = self._column(browser, lay, name)
                bar = mb.thumb(view, total_h, scroll, lay.scale)
                if bar is not None:
                    y = event.mouse_y - self._region.y
                    grab = bar.top - y if bar.y <= y <= bar.top else bar.h / 2
                    browser.dragging = (name, grab)
                    return self._drag(event, browser, lay)
                return {"RUNNING_MODAL"}
            if kind == "rail" and 0 <= index < len(browser.categories):
                browser.category = browser.categories[index].key
                browser.grid_scroll = 0.0
                browser.focus = 0
                browser.refilter()
                if browser.visible:
                    browser.select_index(0)
                return {"RUNNING_MODAL"}
            if kind == "card" and 0 <= index < len(browser.visible):
                now = time.monotonic()
                is_double = index == browser._last_click_index and (now - browser._last_click_time) <= _DOUBLE_CLICK_SEC
                browser._last_click_time = now
                browser._last_click_index = index
                browser.select_index(index)
                if is_double:
                    ok = _invoke_map_action(context, browser, browser.visible[index], env_only=False)
                    return {"FINISHED"} if (ok or not _open) else {"RUNNING_MODAL"}
                return {"RUNNING_MODAL"}
            if kind == "prev_angle":
                browser.step_angle(-1)
                return {"RUNNING_MODAL"}
            if kind == "next_angle":
                browser.step_angle(1)
                return {"RUNNING_MODAL"}
            if kind == "link_toggle":
                browser.link_map = not browser.link_map
                context.window_manager.cs2rig_map_link = browser.link_map
                return {"RUNNING_MODAL"}
            if kind == "sky_toggle":
                browser.map_sky = not browser.map_sky
                context.window_manager.cs2rig_map_sky = browser.map_sky
                return {"RUNNING_MODAL"}
            if kind == "add_btn" and browser.shown is not None:
                ok = _invoke_map_action(context, browser, browser.shown, env_only=False)
                return {"FINISHED"} if (ok or not _open) else {"RUNNING_MODAL"}
            if kind == "env_btn" and browser.shown is not None:
                ok = _invoke_map_action(context, browser, browser.shown, env_only=True)
                return {"FINISHED"} if (ok or not _open) else {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        if event.type in {"LEFT_BRACKET", "RIGHT_BRACKET"} and browser.shown is not None:
            browser.step_angle(-1 if event.type == "LEFT_BRACKET" else 1)
            return {"RUNNING_MODAL"}

        if event.type in {"UP_ARROW", "DOWN_ARROW", "LEFT_ARROW", "RIGHT_ARROW", "PAGE_UP", "PAGE_DOWN"} and browser.visible:
            cols = max(1, lay.grid_cols)
            if event.type == "LEFT_ARROW":
                step = -1
            elif event.type == "RIGHT_ARROW":
                step = 1
            elif event.type == "UP_ARROW":
                step = -cols
            elif event.type == "DOWN_ARROW":
                step = cols
            elif event.type == "PAGE_UP":
                step = -cols * 2
            else:
                step = cols * 2
            new_idx = max(0, min(browser.focus + step, len(browser.visible) - 1))
            browser.select_index(new_idx)
            browser.grid_scroll = mb.scroll_to_show_card(lay, browser.grid_scroll, browser.focus)
            return {"RUNNING_MODAL"}

        if event.type in {"RET", "NUMPAD_ENTER"} and browser.shown is not None:
            ok = _invoke_map_action(context, browser, browser.shown, env_only=False)
            return {"FINISHED"} if (ok or not _open) else {"RUNNING_MODAL"}

        if event.type == "BACK_SPACE":
            browser.query = "" if event.ctrl else browser.query[:-1]
            browser.grid_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.select_index(0)
            return {"RUNNING_MODAL"}

        if event.unicode and event.unicode.isprintable() and not (event.ctrl or event.alt or event.oskey):
            if event.unicode in ("[", "]") and not browser.query:
                browser.step_angle(-1 if event.unicode == "[" else 1)
                return {"RUNNING_MODAL"}
            browser.query += event.unicode
            browser.grid_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.select_index(0)
            return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}


def _atexit_cancel() -> None:
    """Safe interpreter-exit hook: never touches bpy.data after WM_exit."""
    _open.clear()


atexit.register(_atexit_cancel)


def register() -> None:
    bpy.utils.register_class(CS2RIG_OT_browse_maps)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister() -> None:
    close_browser()
    try:
        atexit.unregister(_atexit_cancel)
    except Exception:
        pass
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_browse_maps)
