"""Full-viewport Look & HDRI Browser drawn over the 3D View with a pure-black, gridless preview stage.

core/studiobrowse.py computes the item list, category tree, filtering, layout, and hit targets;
this module draws them with gpu and blf and runs the modal operator.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

import bpy
import gpu
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader

from . import clip_browser, hdri, session, studio, ui_kit
from .core import hdri as hdri_core
from .core import log as log_mod
from .core import studio as studio_core
from .core import studiobrowse as sb
from .core import uitheme as ut

# Pure black, zero-grid preview canvas.
STAGE_BG: tuple[float, float, float, float] = ut.STAGE_BG
_PREVIEW_IMG_PROP = "cs2rig_studio_browser_preview"
_DOUBLE_CLICK_SEC = 0.38
_THUMB_CACHE_MAX = 48

COLORS = ut.noir_palette(
    **{
        "stage": STAGE_BG,
        "badge-studio": (0.55, 0.72, 0.94, 1.0),
        "badge-saved": (0.90, 0.66, 0.28, 1.0),
        "badge-hdri": (0.45, 0.78, 0.66, 1.0),
    }
)


def _baseline(r: sb.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


def _draw_textured_rect(r: sb.Rect, texture) -> None:
    """Draw a GPU texture inside `r` using Blender's built-in IMAGE shader."""
    if r.w <= 0 or r.h <= 0 or texture is None:
        return
    shader = gpu.shader.from_builtin("IMAGE")
    pos = [(r.x, r.y), (r.right, r.y), (r.right, r.top), (r.x, r.top)]
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": pos, "texCoord": uvs})
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_sampler("image", texture)
    batch.draw(shader)


@dataclass
class StudioBrowser:
    """State of the open Look & HDRI Browser, independent of the modal operator."""

    items: list[sb.LookItem]
    user_presets: dict[str, studio_core.StudioPreset]
    hdris_by_key: dict[str, hdri_core.Skybox]
    hdri_cache_dir: Path | None = None
    thumb_dir: Path | None = None
    query: str = ""
    node: int = 0
    tree_scroll: float = 0.0
    list_scroll: float = 0.0
    hover: tuple[str, int] = ("outside", -1)
    dragging: tuple[str, float] | None = None
    focus: int = 0
    shown: sb.LookItem | None = None
    message: str = ""
    _last_click_time: float = 0.0
    _last_click_index: int = -1
    _thumb_images: dict[str, bpy.types.Image | None] = field(default_factory=dict)
    _thumb_textures: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.tree = sb.build_tree(self.items)
        self.refilter()
        if self.visible and self.shown is None:
            self.focus = 0
            self.shown = self.visible[0]

    def refilter(self) -> None:
        self.visible = sb.filter_items(self.items, self.tree[self.node], self.query)
        self.counts = sb.counts(self.items, self.tree, self.query)
        if not self.visible:
            self.focus = -1
        else:
            self.focus = max(0, min(self.focus, len(self.visible) - 1))

    def show(self, item: sb.LookItem | None) -> None:
        if item is not None:
            self.shown = item

    def _source_hdri_on_disk(self, sky: hdri_core.Skybox) -> Path | None:
        if sky.source_kind == "file" and sky.file_path:
            p = Path(sky.file_path)
            return p if p.is_file() else None
        if self.hdri_cache_dir is None:
            return None
        manifest = self.hdri_cache_dir / sky.key / hdri_core.MANIFEST_NAME
        if not manifest.is_file():
            return None
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            sky_obj = data.get("sky") if isinstance(data.get("sky"), dict) else data
            file_str = str(sky_obj.get("file", ""))
            if file_str:
                p = Path(file_str)
                if p.is_file():
                    return p
        except (OSError, ValueError):
            pass
        return None

    def thumbnail_texture(self, key: str):
        """Return a GPU texture for cached HDRI `key`, generating a cached PNG if the EXR is already on disk."""
        if not key:
            return None
        if key in self._thumb_textures:
            return self._thumb_textures[key]
        if key in self._thumb_images and self._thumb_images[key] is None:
            return None
        if self.thumb_dir is None:
            return None

        thumb_path = self.thumb_dir / f"{key}.png"
        if not thumb_path.is_file():
            sky = self.hdris_by_key.get(key)
            src = self._source_hdri_on_disk(sky) if sky is not None else None
            if src is not None:
                hdri.ensure_thumbnail(src, thumb_path)
        if not thumb_path.is_file():
            return None

        if len(self._thumb_images) >= _THUMB_CACHE_MAX:
            oldest_key = next(iter(self._thumb_images))
            self._drop_thumb(oldest_key)
        try:
            img = bpy.data.images.load(str(thumb_path), check_existing=False)
            try:
                img.colorspace_settings.name = "Non-Color"
            except (TypeError, ValueError):
                pass
            img[_PREVIEW_IMG_PROP] = True
            tex = gpu.texture.from_image(img)
            self._thumb_images[key] = img
            self._thumb_textures[key] = tex
            return tex
        except (RuntimeError, OSError):
            self._thumb_images[key] = None
            return None

    def invalidate_thumbnail(self, key: str) -> None:
        self._drop_thumb(key)

    def _drop_thumb(self, key: str) -> None:
        self._thumb_textures.pop(key, None)
        img = self._thumb_images.pop(key, None)
        if img is not None:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass

    def cleanup_thumbnails(self) -> None:
        """Free all GPU textures and temporary preview images (0 orphan images)."""
        for key in list(self._thumb_images.keys()):
            self._drop_thumb(key)
        self._thumb_textures.clear()
        self._thumb_images.clear()
        for img in [i for i in bpy.data.images if i.get(_PREVIEW_IMG_PROP)]:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass


def draw_browser(
    p: clip_browser.Painter,
    b: StudioBrowser,
    width: float,
    height: float,
    scale: float,
    now: float,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> sb.BrowseLayout:
    """Draw the Look & HDRI Browser as tightly unified Floating Editorial Noir islands."""
    lay = sb.layout(width, height, scale, covered)
    s = lay.scale
    p.rect(sb.Rect(0, 0, width, height), COLORS["shade"])

    ui_kit.draw_island(p, lay.header, s, radius=min(lay.header.h * 0.36, 13 * s))
    ui_kit.draw_island(p, lay.main, s)
    div_x = lay.tree.right + (lay.list.x - lay.tree.right) * 0.5
    p.rect(sb.Rect(div_x, lay.main.y + lay.pad, max(1.0, round(s)), max(0.0, lay.main.h - 2 * lay.pad)), COLORS["rule"])
    ui_kit.draw_island(p, lay.preview, s)

    _draw_header(p, b, lay)
    _draw_search(p, b, lay, now)
    _draw_tree(p, b, lay)
    _draw_list(p, b, lay)
    _draw_preview(p, b, lay)
    _draw_footer(p, b, lay)
    p.flush()
    gpu.state.blend_set("NONE")
    return lay


def _draw_header(p: clip_browser.Painter, b: StudioBrowser, lay: sb.BrowseLayout) -> None:
    s, h = lay.scale, lay.header
    x = h.x + lay.pad + 2 * s
    title = "Studio Looks & HDRIs"
    p.text(x, _baseline(h, lay.title), title, lay.title, COLORS["text"])
    x += p.width(title, lay.title) + 12 * s
    n_studio = sum(1 for item in b.items if item.kind == "studio")
    n_hdri = sum(1 for item in b.items if item.kind == "hdri")
    summary = f"{n_studio} studio looks · {n_hdri} HDRIs"
    max_sum_w = max(0.0, lay.search.x - x - 14 * s)
    if max_sum_w > 40 * s:
        p.text(x, _baseline(h, lay.small), p.fit(summary, lay.small, max_sum_w), lay.small, COLORS["dim"])
    ui_kit.draw_close_button(p, lay.close, hot=b.hover[0] == "close", scale=s)


def _draw_tree(p: clip_browser.Painter, b: StudioBrowser, lay: sb.BrowseLayout) -> None:
    s, view = lay.scale, lay.tree
    has_bar = sb.thumb(view, lay.row, b.tree_scroll, len(b.tree), s) is not None
    right_pad = (sb.SCROLLBAR_GRAB + 3) * s if has_bar else 2 * s
    with p.clipped(view):
        for index, node in enumerate(b.tree):
            r = sb.row_rect(view, lay.row, b.tree_scroll, index)
            if r.top < view.y or r.y > view.top:
                continue
            row_pill = sb.Rect(r.x, r.y + 1.5 * s, max(12.0, r.w - right_pad), max(4.0, r.h - 3 * s))
            active = index == b.node
            if active:
                p.rect(row_pill, COLORS["selected"], 7 * s)
            elif b.hover == ("tree", index):
                p.rect(row_pill, COLORS["hover"], 7 * s)
            count = b.counts.get(node.key, 0)
            group = node.depth == 0
            colour = COLORS["selected-text"] if active else (COLORS["faint"] if node.dimmed else COLORS["text"] if group or count else COLORS["dim"])
            x = row_pill.x + (9 + 14 * node.depth) * s
            pill_left = ui_kit.draw_count_pill(
                p,
                row_pill.right - 7 * s,
                r.y + r.h * 0.5,
                str(count),
                max(8, round(lay.small * 0.90)),
                active=active,
                scale=s,
            )
            room = max(12.0, pill_left - x - 10 * s)
            label = node.label.upper() if group else node.label
            size = lay.small if group else lay.text
            p.text(x, _baseline(r, size), p.fit(label, size, room), size, colour)
    _scrollbar(p, b, lay, "tree", view, len(b.tree), b.tree_scroll)


def _draw_search(p: clip_browser.Painter, b: StudioBrowser, lay: sb.BrowseLayout, now: float) -> None:
    s, r = lay.scale, lay.search
    search_active = bool(b.query or b.hover[0] == "search")
    ui_kit.draw_search_field(
        p,
        r,
        b.query,
        "Search looks & HDRIs...",
        lay.small,
        focused=search_active,
        caret_visible=(now % 1.0 < 0.6),
        right_label=f"{len(b.visible)} shown",
        right_size=lay.small,
        scale=s,
    )


def _badge_color(item: sb.LookItem) -> tuple[float, float, float, float]:
    if item.kind == "studio":
        return COLORS["badge-studio"]
    if item.kind == "user_preset":
        return COLORS["badge-saved"]
    return COLORS["badge-hdri"]


def _draw_list(p: clip_browser.Painter, b: StudioBrowser, lay: sb.BrowseLayout) -> None:
    s, view = lay.scale, lay.list
    has_bar = sb.thumb(view, lay.row, b.list_scroll, len(b.visible), s) is not None
    right_pad = (sb.SCROLLBAR_GRAB + 3) * s if has_bar else 2 * s
    with p.clipped(view):
        if not b.visible:
            node = b.tree[b.node]
            message = f"No items match '{b.query}'" if b.query else (node.reason or "No items in this category")
            p.text(view.x + 10 * s, view.top - 28 * s, p.fit(message, lay.text, view.w - 20 * s), lay.text, COLORS["dim"])
        top = sb.row_at(view, lay.row, b.list_scroll, len(b.visible), view.top - 1)
        for index in range(max(0, top), len(b.visible)):
            r = sb.row_rect(view, lay.row, b.list_scroll, index)
            if r.top < view.y:
                break
            item = b.visible[index]
            row_pill = sb.Rect(r.x, r.y + 1.5 * s, max(12.0, r.w - right_pad), max(4.0, r.h - 3 * s))
            focused = index == b.focus
            if focused:
                ui_kit.draw_bordered_rect(p, row_pill, COLORS["row-focus"], COLORS["row-focus-border"], 7 * s, max(1.0, round(s)))
            elif b.hover == ("list", index):
                p.rect(row_pill, COLORS["hover"], 7 * s)

            x = row_pill.x + 10 * s
            if item.swatches:
                sw_w = 5 * s
                sw_h = 11 * s
                sw_y = r.y + (r.h - sw_h) / 2
                for idx, rgb in enumerate(item.swatches[:3]):
                    p.rect(sb.Rect(x + idx * (sw_w + 1.5 * s), sw_y, sw_w, sw_h), (*rgb, 1.0), 2 * s)
                x += len(item.swatches[:3]) * (sw_w + 1.5 * s) + 7 * s

            right = row_pill.right - 8 * s
            if item.badge:
                size = round(lay.small * 0.84)
                tw = p.width(item.badge, size)
                bw = tw + 16 * s
                bh = round(17 * s)
                br = sb.Rect(right - bw, r.y + (r.h - bh) / 2, bw, bh)
                p.rect(br, COLORS["badge"], bh / 2)
                p.text(br.x + (br.w - tw) * 0.5, _baseline(br, size), item.badge, size, _badge_color(item))
                right = br.x - 8 * s

            name = p.fit(item.label, lay.text, max(20 * s, right - x))
            p.text(x, _baseline(r, lay.text), name, lay.text, COLORS["text"])
            x += p.width(name, lay.text) + 10 * s
            if item.subtitle and right - x > 36 * s:
                sub_col = COLORS["dim"] if focused else COLORS["faint"]
                p.text(x, _baseline(r, lay.small), p.fit(item.subtitle, lay.small, right - x), lay.small, sub_col)
    _scrollbar(p, b, lay, "list", view, len(b.visible), b.list_scroll)


def _scrollbar(p: clip_browser.Painter, b: StudioBrowser, lay: sb.BrowseLayout, name: str, view: sb.Rect, rows: int, scroll: float) -> None:
    bar = sb.thumb(view, lay.row, scroll, rows, lay.scale)
    if bar is None:
        return
    hot = b.hover[0] == f"{name}_bar" or (b.dragging is not None and b.dragging[0] == name)
    ui_kit.draw_scrollbar(p, sb.Rect(view.right - 8 * lay.scale, view.y, 8 * lay.scale, view.h), bar, hot=hot, scale=lay.scale)


def _draw_studio_diagram(
    p: clip_browser.Painter,
    stage: sb.Rect,
    s: float,
    preset: studio_core.LightingPreset,
    *,
    rig_rotation_deg: float = 0.0,
    backdrop_color: tuple[float, float, float] | None = None,
    framing_key: str = "full",
) -> None:
    """Clean top-down lighting rig visualization on the pure-black, gridless stage."""
    cx = stage.x + stage.w * 0.5
    cy = stage.y + stage.h * 0.54
    radius = min(stage.w, stage.h) * 0.31

    # Subject circle in center (no grid!).
    p.circle(cx, cy, 12 * s, (0.14, 0.16, 0.20, 1.0))
    p.ring(cx, cy, 12 * s, 1.8 * s, COLORS["centre"])

    # Camera direction indicator (front is -Y in top-down view, so angle -90 deg).
    framing = studio_core.get_framing(framing_key)
    cam_ang = math.radians(-90.0 + framing.azimuth_deg)
    cam_x = cx + radius * 1.08 * math.cos(cam_ang)
    cam_y = cy + radius * 1.08 * math.sin(cam_ang)
    p.circle(cam_x, cam_y, 4.5 * s, COLORS["ct"])
    p.text(cam_x + 7 * s, cam_y - 3 * s, "CAM", round(9 * s), COLORS["dim"])

    # Softbox lights placed at their actual azimuths around the subject.
    role_short = {"key_light": "KEY", "fill_light": "FILL", "rim_light": "RIM"}
    for spec in preset.lights:
        ang = math.radians(-90.0 + spec.azimuth_deg + rig_rotation_deg)
        lx = cx + radius * math.cos(ang)
        ly = cy + radius * math.sin(ang)
        # Tangent vector for softbox bar.
        tx, ty = -math.sin(ang), math.cos(ang)
        half_len = max(8.0 * s, min(22.0 * s, spec.size_scale * 16.0 * s))
        col = (*spec.color, 1.0)
        p.segment((lx - tx * half_len, ly - ty * half_len), (lx + tx * half_len, ly + ty * half_len), 5.0 * s, col)
        # Soft light ray hint toward subject.
        p.segment((lx, ly), (cx + (lx - cx) * 0.35, cy + (ly - cy) * 0.35), 1.2 * s, (*spec.color, 0.35))
        tag = role_short.get(spec.role, "")
        if tag:
            tx_pos = cx + (radius + 17 * s) * math.cos(ang)
            ty_pos = cy + (radius + 15 * s) * math.sin(ang)
            tw = p.width(tag, round(9 * s))
            p.text(tx_pos - tw / 2, ty_pos - 3 * s, tag, round(9 * s), col)

    # Bottom swatch strip showing backdrop + reflection dome palette.
    strip_h = 8 * s
    strip_y = stage.y + 8 * s
    strip_w = min(stage.w - 20 * s, 180 * s)
    strip_x = stage.x + (stage.w - strip_w) / 2
    bd = backdrop_color if backdrop_color is not None else preset.backdrop.color
    palette = [bd, preset.world.reflection.warm_panel_color, preset.world.reflection.cool_panel_color]
    seg_w = strip_w / len(palette)
    for idx, rgb in enumerate(palette):
        clamped = tuple(max(0.0, min(1.0, c)) for c in rgb)
        p.rect(sb.Rect(strip_x + idx * seg_w, strip_y, seg_w - 2 * s, strip_h), (*clamped, 1.0), 2 * s)


def _draw_preview(p: clip_browser.Painter, b: StudioBrowser, lay: sb.BrowseLayout) -> None:
    s, stage, caption = lay.scale, lay.stage, lay.caption
    # Pure black (#000000), ZERO-grid preview stage!
    ui_kit.draw_stage(p, stage, s)

    item = b.shown
    if item is None:
        msg = "Select a look or HDRI to preview"
        p.text(stage.x + (stage.w - p.width(msg, lay.text)) / 2, stage.y + stage.h / 2, msg, lay.text, COLORS["dim"])
        return

    if item.kind == "studio":
        preset = studio_core.get_preset(item.key)
        _draw_studio_diagram(p, stage, s, preset)
    elif item.kind == "user_preset":
        saved = b.user_presets.get(item.key)
        if saved is not None:
            preset = studio_core.get_preset(saved.lighting_preset)
            _draw_studio_diagram(
                p,
                stage,
                s,
                preset,
                rig_rotation_deg=saved.rig_rotation,
                backdrop_color=saved.backdrop_color,
                framing_key=saved.framing,
            )
    else:
        tex = b.thumbnail_texture(item.thumb_key or item.key)
        if tex is not None:
            p.flush()
            pad = 6 * s
            avail_w = max(1.0, stage.w - 2 * pad)
            avail_h = max(1.0, stage.h - 2 * pad)
            if avail_w / avail_h >= 2.0:
                img_h = avail_h
                img_w = img_h * 2.0
            else:
                img_w = avail_w
                img_h = img_w / 2.0
            img_rect = sb.Rect(
                stage.x + (stage.w - img_w) / 2,
                stage.y + (stage.h - img_h) / 2,
                img_w,
                img_h,
            )
            _draw_textured_rect(img_rect, tex)
        else:
            if item.swatches:
                sw_w = min(140 * s, stage.w * 0.5)
                sw_h = 10 * s
                sw_x = stage.x + (stage.w - sw_w) / 2
                sw_y = stage.y + stage.h * 0.56
                seg_w = sw_w / len(item.swatches)
                for idx, rgb in enumerate(item.swatches):
                    p.rect(sb.Rect(sw_x + idx * seg_w, sw_y, seg_w - 2 * s, sw_h), (*rgb, 1.0), 2 * s)
            note = "Click Apply to extract & cache preview"
            p.text(
                stage.x + (stage.w - p.width(note, lay.small)) / 2,
                stage.y + stage.h * 0.40,
                note,
                lay.small,
                COLORS["dim"],
            )

    # Editorial caption below the stage.
    y = caption.top - lay.title * 0.9
    p.text(caption.x, y, p.fit(item.label, lay.title, caption.w), lay.title, COLORS["text"])
    y -= 18 * s
    ui_kit.draw_dot(p, caption.x + 3.5 * s, y + lay.small * 0.38, _badge_color(item), s, 3.0)
    p.text(caption.x + 11 * s, y, p.fit(item.subtitle, lay.small, max(12.0, caption.w - 11 * s)), lay.small, COLORS["dim"])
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

    # Action buttons: matte dark Apply + crisp pure-white Apply & Close.
    ui_kit.draw_pill(p, lay.apply_btn, "Apply", lay.text, variant="sec", hot=b.hover[0] == "apply", scale=s, radius=8 * s)
    ui_kit.draw_pill(p, lay.apply_close_btn, "Apply & Close", lay.text, variant="primary", hot=b.hover[0] == "apply_close", scale=s, radius=8 * s)


def _draw_footer(p: clip_browser.Painter, b: StudioBrowser, lay: sb.BrowseLayout) -> None:
    s, f = lay.scale, lay.footer
    if b.message:
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(b.message, lay.small, f.w * 0.55), lay.small, COLORS["warn"])
    else:
        hint = "Click Apply to audition live · Double-click or Enter to apply & close"
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(hint, lay.small, f.w * 0.55), lay.small, COLORS["hint"])
    keys = "Up/Down · Enter · Esc closes"
    p.text(f.right - 6 * s - p.width(keys, lay.small), _baseline(f, lay.small), keys, lay.small, COLORS["hint"])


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
    """Close the Look & HDRI Browser cleanly and remove all preview images."""
    if not _open:
        return
    browser = _open.get("browser")
    handler = _open.get("handler")
    timer = _open.get("timer")
    window = _open.get("window")
    _open.clear()
    if browser is not None:
        browser.cleanup_thumbnails()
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


def _apply_item(context: bpy.types.Context, browser: StudioBrowser, item: sb.LookItem) -> bool:
    """Apply a LookItem live to the scene. Returns True on success."""
    try:
        if item.kind == "studio":
            preset = studio_core.get_preset(item.key)
            if studio.has_studio(context.scene):
                studio.apply_studio_look(
                    context,
                    preset.key,
                    backdrop_mode=preset.default_backdrop_mode,
                    backdrop_color=None,
                )
            else:
                studio.add_or_update_studio(
                    context,
                    preset_key=preset.key,
                    backdrop_mode=preset.default_backdrop_mode,
                    backdrop_color=None,
                )
            browser.message = f"Applied studio look: {preset.label}"
        elif item.kind == "user_preset":
            saved = browser.user_presets.get(item.key)
            if saved is None:
                browser.message = f"Saved preset '{item.key}' not found."
                return False
            sess = None
            try:
                sess = session.get()
            except RuntimeError:
                pass
            studio.apply_preset(context, sess, saved)
            browser.message = f"Applied saved preset: {saved.name}"
        else:
            skybox = browser.hdris_by_key.get(item.key)
            if skybox is None:
                browser.message = f"HDRI '{item.label}' is not available."
                return False
            sess = None
            try:
                sess = session.get()
            except RuntimeError:
                pass
            if sess is not None:
                sky = sess.extract_hdri(skybox)
            elif skybox.source_kind == "file" and skybox.file_path:
                fp = Path(skybox.file_path)
                sky = hdri_core.extract(None, fp, skybox, fp.parent)
                if browser.thumb_dir is not None:
                    hdri.ensure_thumbnail(fp, browser.thumb_dir / f"{sky.key}.png")
            else:
                raise RuntimeError("CS2 install is required to extract built-in game HDRIs.")
            hdri.apply(context.scene, sky)
            browser.invalidate_thumbnail(sky.key)
            browser.message = f"Applied HDRI: {sky.label}"

        # Sync N-panel controls if the add-on module is loaded.
        import sys

        pkg = sys.modules.get(__package__)
        if pkg is not None and hasattr(pkg, "_sync_to_scene"):
            pkg._sync_to_scene(context)
        return True
    except Exception as exc:
        log_mod.logger.exception("applying look item %s failed", item.key)
        browser.message = str(exc).splitlines()[0] if str(exc) else "Could not apply item."
        return False


class CS2RIG_OT_browse_studio(bpy.types.Operator):
    bl_idname = "cs2rig.browse_studio"
    bl_label = "Browse Looks & HDRIs"
    bl_description = "Browse studio lighting looks, saved presets, and CS2/custom HDRIs with live auditioning"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        clip_browser.close_all_browsers()

        user_presets: dict[str, studio_core.StudioPreset] = {}
        hdris: list[hdri_core.Skybox] = []
        hdri_cache_dir: Path | None = None
        thumb_dir: Path | None = None

        try:
            sess = session.get()
            user_presets = sess.studio_presets().load()
            hdris = sess.hdris()
            hdri_cache_dir = sess.cache.hdri_dir
            thumb_dir = sess.cache.hdri_thumb_dir
        except RuntimeError:
            # Still allow browsing built-in Studio presets, saved presets, and custom HDRIs without a CS2 install.
            store = studio_core.StudioPresetStore(session.cache_root() / "studio_presets.json")
            user_presets = store.load()
            custom_dir = session.custom_hdri_dir()
            hdris = hdri_core.scan_custom_hdris(custom_dir)
            thumb_dir = session.cache_root() / "hdri_thumbs"

        studio_list = [studio_core.PRESETS[key] for key in studio_core.PRESET_ORDER]
        items = sb.build_items(studio_list, user_presets, hdris)
        browser = StudioBrowser(
            items=items,
            user_presets=user_presets,
            hdris_by_key={sky.key: sky for sky in hdris},
            hdri_cache_dir=hdri_cache_dir,
            thumb_dir=thumb_dir,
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
        log_mod.logger.info("studio browser opened, %d items", len(items))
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
        lay = sb.layout(region.width, region.height, clip_browser._ui_scale(context), clip_browser._covered(context.area, region))
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        target = sb.hit(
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

    def _column(self, browser: StudioBrowser, lay: sb.BrowseLayout, name: str):
        if name == "tree":
            return lay.tree, len(browser.tree), browser.tree_scroll
        return lay.list, len(browser.visible), browser.list_scroll

    def _drag(self, event, browser: StudioBrowser, lay: sb.BrowseLayout):
        name, grab = browser.dragging
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            browser.dragging = None
            return {"RUNNING_MODAL"}
        view, rows, _scroll = self._column(browser, lay, name)
        y = event.mouse_y - self._region.y
        new_scroll = sb.scroll_for_thumb(view, lay.row, rows, lay.scale, y + grab)
        if name == "tree":
            browser.tree_scroll = new_scroll
        else:
            browser.list_scroll = new_scroll
        return {"RUNNING_MODAL"}

    def _handle(self, context, event, browser: StudioBrowser, lay: sb.BrowseLayout, target: tuple[str, int]):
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
            if kind == "tree":
                browser.tree_scroll = sb.clamp_scroll(browser.tree_scroll + step, len(browser.tree), lay.row, lay.tree)
            else:
                browser.list_scroll = sb.clamp_scroll(browser.list_scroll + step, len(browser.visible), lay.row, lay.list)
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
                bar = sb.thumb(view, lay.row, scroll, rows, lay.scale)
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
            browser.list_scroll = sb.scroll_to_show(browser.list_scroll, browser.focus, lay.row, lay.list)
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
    bpy.utils.register_class(CS2RIG_OT_browse_studio)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister() -> None:
    close_browser()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_browse_studio)
