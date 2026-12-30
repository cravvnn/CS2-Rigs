"""Interactive CS2 Radar Minimap popout drawn over the 3D View with pure-black gridless styling.

`core/mapradar.py` parses `resource/overviews/<map>.txt`, maps coordinates between radar UVs,
Source units and Blender meters, and computes the popout layout/hit targets; this module
caches radar PNGs on demand, draws the GPU overlay, and handles click-to-teleport and drag-to-crop.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import bpy
import gpu
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import clip_browser, importer, mapcrop, mapnav, maps
from .core import log as log_mod
from .core import mapradar as mr

# Pure black, zero-grid preview canvas matching clip/prop/studio popouts.
STAGE_BG: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
_RADAR_IMG_PROP = "cs2rig_map_radar_preview"
_DRAG_THRESHOLD_PX = 8.0
_RAYCAST_TOP_Z = 500.0
_RAYCAST_MAX_DIST = 1000.0
_RAYCAST_LOCAL_HEADROOM = 2.8
_RAYCAST_LOCAL_DEPTH = 12.0
_RAYCAST_MAX_STEPS = 16
_RAYCAST_STEP_EPS = 0.02
_WALKABLE_NORMAL_Z = 0.25

COLORS = dict(clip_browser.COLORS)
COLORS.update(
    {
        "stage": STAGE_BG,
        "btn": (0.18, 0.18, 0.20, 1.0),
        "btn-hot": (0.26, 0.26, 0.30, 1.0),
        "btn-active": (0.22, 0.38, 0.66, 1.0),
        "btn-warn": (0.44, 0.22, 0.18, 1.0),
        "btn-warn-hot": (0.58, 0.28, 0.22, 1.0),
        "pin-ct": (0.36, 0.64, 0.96, 1.0),
        "pin-t": (0.94, 0.68, 0.24, 1.0),
        "pin-bomb": (0.92, 0.28, 0.24, 1.0),
        "pin-callout": (0.76, 0.78, 0.82, 0.85),
        "marker-cam": (0.28, 0.92, 0.66, 1.0),
        "marker-agent": (0.96, 0.84, 0.28, 1.0),
        "crop-fill": (0.24, 0.64, 1.0, 0.16),
        "crop-edge": (0.34, 0.78, 1.0, 0.92),
        "crosshair": (1.0, 1.0, 1.0, 0.32),
    }
)


def _baseline(r: mr.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


def _draw_textured_rect(r: mr.Rect, texture) -> None:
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


def _draw_rect_outline(p: clip_browser.Painter, r: mr.Rect, width: float, color) -> None:
    if r.w <= 0 or r.h <= 0:
        return
    p.segment((r.x, r.y), (r.right, r.y), width, color)
    p.segment((r.right, r.y), (r.right, r.top), width, color)
    p.segment((r.right, r.top), (r.x, r.top), width, color)
    p.segment((r.x, r.top), (r.x, r.y), width, color)


def _radar_packages(session, map_name: str, extra_package: Path | str | None = None) -> list[Path]:
    """Candidate VPK packages to search for a map's overview and radar texture."""
    pkgs: list[Path] = []
    if extra_package:
        p = Path(extra_package)
        if p.is_file():
            pkgs.append(p)
    if session is not None:
        install = getattr(session, "install", None)
        if install is not None:
            map_vpk = Path(install.maps_dir) / f"{map_name}.vpk"
            if map_vpk.is_file():
                pkgs.append(map_vpk)
            ws_dir = getattr(install, "workshop_dir", None)
            if ws_dir is not None and Path(ws_dir).is_dir():
                from .core import catalog as catalog_mod

                for ws_map in catalog_mod.workshop_maps_from_dir(Path(ws_dir)):
                    if ws_map.name.lower() == map_name.lower():
                        ws_p = Path(ws_map.package)
                        if ws_p.is_file() and ws_p not in pkgs:
                            pkgs.insert(0, ws_p)
                        break
            main_pkg = Path(install.main_package)
            if main_pkg.is_file() and main_pkg not in pkgs:
                pkgs.append(main_pkg)
    return pkgs


def ensure_radar_png(
    session,
    overview: mr.RadarOverview,
    source_package: Path | None,
    *,
    level: str = mr.LEVEL_UPPER,
) -> Path | None:
    """Export and cache the map's radar PNG under `cache.version_dir / 'radars'`."""
    if session is None or source_package is None or not Path(source_package).is_file():
        return None
    vtex = overview.lower_radar_vtex if level == mr.LEVEL_LOWER else overview.radar_vtex
    if not vtex:
        return None
    radar_dir = Path(session.cache.version_dir) / "radars"
    try:
        return session.converter.export_texture(Path(source_package), vtex, radar_dir, suffix=".png")
    except Exception as exc:
        log_mod.logger.warning("could not export radar %s (%s): %s", overview.map_name, level, exc)
        return None


def _raycast_candidates(context: bpy.types.Context, map_name: str) -> list[bpy.types.Object]:
    """Visible, evaluated map mesh objects for raycasting (supports cropped and full maps)."""
    scene = context.scene
    collection = mapnav.map_collections(scene).get(map_name)
    if collection is None:
        return []

    crop_coll = (
        mapcrop.crop_collection(scene, map_name)
        if mapcrop.crop_state(context, map_name) is not None
        else None
    )
    if crop_coll is not None:
        raw_objs = list(crop_coll.all_objects)
    else:
        raw_objs = list(collection.all_objects)
        raw_objs.extend(mapcrop.crop_proxies(scene, map_name))

    view_layer = getattr(context, "view_layer", None)
    seen: set[int] = set()
    candidates: list[bpy.types.Object] = []
    for obj in raw_objs:
        ptr = obj.as_pointer()
        if ptr in seen:
            continue
        seen.add(ptr)
        if obj.type != "MESH" or obj.data is None or obj.hide_viewport:
            continue
        if view_layer is not None:
            try:
                if not obj.visible_get(view_layer=view_layer):
                    continue
            except RuntimeError:
                continue
        candidates.append(obj)
    return candidates


def _cast_down_hits(
    candidates: list[bpy.types.Object],
    bx: float,
    by: float,
    origin_z: float,
    max_dist: float,
) -> tuple[list[float], list[float]]:
    """Cast straight down at `(bx, by)` from `origin_z`, separating walkable floors from ceilings."""
    direction = Vector((0.0, 0.0, -1.0))
    walkable_hits: list[float] = []
    fallback_hits: list[float] = []

    for obj in candidates:
        try:
            inv = obj.matrix_world.inverted()
        except ValueError:
            continue
        local_dir = inv.to_3x3() @ direction
        dir_len = local_dir.length
        if dir_len <= 1e-9:
            continue
        local_dir_norm = local_dir / dir_len
        world_rot = obj.matrix_world.to_3x3()

        cur_z = origin_z
        traveled = 0.0
        for _step in range(_RAYCAST_MAX_STEPS):
            remaining = max_dist - traveled
            if remaining <= 1e-4:
                break
            local_origin = inv @ Vector((bx, by, cur_z))
            try:
                hit, location, normal, _index = obj.ray_cast(
                    local_origin,
                    local_dir_norm,
                    distance=remaining * dir_len,
                )
            except RuntimeError:
                break
            if not hit:
                break
            world_hit = obj.matrix_world @ location
            hit_z = float(world_hit.z)
            if hit_z > origin_z + 0.1 or hit_z < origin_z - max_dist - 0.1:
                break
            world_normal = world_rot @ normal
            if world_normal.length > 1e-9:
                world_normal.normalize()
            if world_normal.z > _WALKABLE_NORMAL_Z:
                walkable_hits.append(hit_z)
            else:
                fallback_hits.append(hit_z)
            next_z = hit_z - _RAYCAST_STEP_EPS
            if next_z >= cur_z - 1e-5:
                break
            traveled = origin_z - next_z
            cur_z = next_z

    return walkable_hits, fallback_hits


def _raycast_map_z(
    context: bpy.types.Context,
    map_name: str,
    bx: float,
    by: float,
    *,
    start_z: float | None = None,
    fallback_z: float = 0.0,
) -> float:
    """Raycast straight down onto the map's meshes at Blender `(bx, by)` to find the walkable floor Z."""
    candidates = _raycast_candidates(context, map_name)
    if not candidates:
        return fallback_z

    # First cast in a local band just above `fallback_z` so indoor rooms, tunnels,
    # underpasses and multi-level lower floors land on the walkable floor instead of roofs.
    local_origin_z = float(fallback_z) + _RAYCAST_LOCAL_HEADROOM
    if start_z is not None:
        local_origin_z = min(local_origin_z, float(start_z))
    local_walkable, local_fallback = _cast_down_hits(
        candidates, bx, by, local_origin_z, _RAYCAST_LOCAL_DEPTH
    )
    if local_walkable:
        return min(local_walkable, key=lambda z: abs(z - fallback_z))

    # Fall back to a full top-down raycast (still strictly preferring upward-facing floors).
    top_origin_z = _RAYCAST_TOP_Z if start_z is None else float(start_z)
    top_walkable, top_fallback = _cast_down_hits(
        candidates, bx, by, top_origin_z, _RAYCAST_MAX_DIST
    )
    if top_walkable:
        return max(top_walkable)
    if local_fallback:
        return min(local_fallback, key=lambda z: abs(z - fallback_z))
    if top_fallback:
        return max(top_fallback)
    return fallback_z


def _fallback_z(context: bpy.types.Context, overview: mr.RadarOverview, pins: list[mr.RadarPin], u: float, v: float, level: str) -> float:
    pin = mr.nearest_pin(pins, u, v, max_uv_dist=0.35, level=level)
    if pin is not None:
        return pin.blender_z
    if level == mr.LEVEL_LOWER and overview.lower_altitude is not None:
        return (overview.lower_altitude - 128.0) * mr.UNIT
    eye, _key, _label = mapcrop.view_location(context)
    return float(eye.z)


def _teleport_viewport_or_camera(context: bpy.types.Context, bx: float, by: float, bz: float) -> str:
    """Move the 3D Viewport camera (or active Scene Camera if in camera view) to `(bx, by, bz + eye)`."""
    eye_z = bz + mapnav.EYE_HEIGHT
    scene = context.scene
    rv3d = mapcrop._active_region_3d(context)

    if rv3d is not None and rv3d.view_perspective == "CAMERA" and scene.camera is not None:
        cam = scene.camera
        cam.location = Vector((bx, by, eye_z))
        context.view_layer.update()
        return f"Camera -> ({bx:.1f}, {by:.1f}, {eye_z:.1f}) m"

    if rv3d is not None:
        rv3d.view_location = Vector((bx, by, eye_z))
        if rv3d.view_distance > 18.0:
            rv3d.view_distance = 12.0
        return f"Viewport -> ({bx:.1f}, {by:.1f}, {eye_z:.1f}) m"

    if scene.camera is not None:
        scene.camera.location = Vector((bx, by, eye_z))
        context.view_layer.update()
        return f"Camera -> ({bx:.1f}, {by:.1f}, {eye_z:.1f}) m"

    return f"Moved -> ({bx:.1f}, {by:.1f}, {eye_z:.1f}) m"


def _teleport_agent(context: bpy.types.Context, bx: float, by: float, bz: float) -> str:
    """Move the active imported CS2 agent to `(bx, by, bz)`."""
    agent = importer.find_agent_armature(context)
    if agent is None:
        return "No imported agent in scene to teleport"
    mat = agent.matrix_world.copy()
    mat.translation = Vector((bx, by, bz))
    agent.matrix_world = mat
    context.view_layer.update()
    return f"Agent '{agent.name}' -> ({bx:.1f}, {by:.1f}, {bz:.1f}) m"


@dataclass
class RadarState:
    """Live state of the open CS2 Radar Minimap overlay."""

    map_name: str
    overview: mr.RadarOverview
    source_package: Path | None
    session: object
    pins: list[mr.RadarPin] = field(default_factory=list)
    mode: str = mr.MODE_CAMERA
    level: str = mr.LEVEL_UPPER
    hover: tuple[str, str] = ("outside", "")
    hover_uv: tuple[float, float] | None = None
    drag_start_px: tuple[float, float] | None = None
    drag_start_uv: tuple[float, float] | None = None
    drag_curr_uv: tuple[float, float] | None = None
    drag_is_crop: bool = False
    message: str = ""
    _images: dict[str, bpy.types.Image | None] = field(default_factory=dict)
    _textures: dict[str, object] = field(default_factory=dict)

    def texture_for_level(self, level: str):
        if level in self._textures:
            return self._textures[level]
        if level in self._images and self._images[level] is None:
            return None
        png_path = ensure_radar_png(self.session, self.overview, self.source_package, level=level)
        if png_path is None or not png_path.is_file():
            self._images[level] = None
            return None
        try:
            img = bpy.data.images.load(str(png_path), check_existing=False)
            try:
                img.colorspace_settings.name = "Non-Color"
            except (TypeError, ValueError):
                pass
            img[_RADAR_IMG_PROP] = True
            tex = gpu.texture.from_image(img)
            self._images[level] = img
            self._textures[level] = tex
            return tex
        except (RuntimeError, OSError):
            self._images[level] = None
            return None

    def cleanup(self) -> None:
        self._textures.clear()
        for img in list(self._images.values()):
            if img is not None:
                try:
                    bpy.data.images.remove(img)
                except ReferenceError:
                    pass
        self._images.clear()
        for img in [i for i in bpy.data.images if i.get(_RADAR_IMG_PROP)]:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass


def draw_radar(
    p: clip_browser.Painter,
    state: RadarState,
    context: bpy.types.Context,
    width: float,
    height: float,
    scale: float,
    covered: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
) -> mr.RadarLayout:
    """Draw the pure-black gridless CS2 Radar Minimap overlay."""
    lay = mr.layout(width, height, scale, has_lower=state.overview.has_lower, covered=covered)
    s = lay.scale
    ov = state.overview

    # Dim backdrop + elevated panel.
    p.rect(mr.Rect(0.0, 0.0, width, height), COLORS["shade"])
    p.rect(
        mr.Rect(lay.panel.x - 2 * s, lay.panel.y - 4 * s, lay.panel.w + 4 * s, lay.panel.h + 4 * s),
        (0.0, 0.0, 0.0, 0.42),
        10 * s,
    )
    p.rect(lay.panel, COLORS["panel"], 8 * s)

    _draw_header(p, state, lay)
    _draw_toolbar(p, state, lay)

    # Pure-black (#000000) gridless radar stage.
    p.rect(lay.stage, STAGE_BG, 6 * s)
    p.flush()

    tex = state.texture_for_level(state.level)
    if tex is not None:
        _draw_textured_rect(lay.radar, tex)
    else:
        p.text(
            lay.radar.x + lay.radar.w * 0.5 - p.width("Radar image unavailable", lay.body) * 0.5,
            lay.radar.y + lay.radar.h * 0.5,
            "Radar image unavailable",
            lay.body,
            COLORS["dim"],
        )

    _draw_crop_overlay(p, state, context, lay)
    _draw_pins(p, state, lay)
    _draw_live_markers(p, state, context, lay)
    _draw_hover_crosshair(p, state, lay)
    _draw_footer(p, state, context, lay)

    p.flush()
    gpu.state.blend_set("NONE")
    return lay


def _draw_header(p: clip_browser.Painter, state: RadarState, lay: mr.RadarLayout) -> None:
    s, h = lay.scale, lay.header
    p.rect(h, COLORS["header"], 8 * s)
    p.rect(mr.Rect(h.x, h.y, h.w, h.h * 0.5), COLORS["header"])
    p.rect(mr.Rect(h.x, h.y, h.w, max(1.0, round(s))), COLORS["rule"])

    x = h.x + lay.pad + 2 * s
    title = f"CS2 Radar · {state.map_name}"
    p.text(x, _baseline(h, lay.title), title, lay.title, COLORS["text"])
    x += p.width(title, lay.title) + 12 * s
    level_note = "Lower Level" if state.level == mr.LEVEL_LOWER else "Upper Level"
    if state.overview.has_lower:
        p.text(x, _baseline(h, lay.small), level_note, lay.small, COLORS["dim"])

    hot = state.hover[0] == "close"
    c = lay.close
    if hot:
        p.rect(c.inset(5 * s), COLORS["hover"], 4 * s)
    arm = 5 * s
    colour = COLORS["text"] if hot else COLORS["dim"]
    cx, cy = c.x + c.w * 0.5, c.y + c.h * 0.5
    p.segment((cx - arm, cy - arm), (cx + arm, cy + arm), 1.6 * s, colour)
    p.segment((cx - arm, cy + arm), (cx + arm, cy - arm), 1.6 * s, colour)


def _draw_toolbar(p: clip_browser.Painter, state: RadarState, lay: mr.RadarLayout) -> None:
    s, tb = lay.scale, lay.toolbar
    p.rect(tb, COLORS["pane"])
    p.rect(mr.Rect(tb.x, tb.y, tb.w, max(1.0, round(s))), COLORS["rule"])

    labels = dict(mr.MODES)
    for mode_key, rect in lay.mode_buttons:
        active = state.mode == mode_key
        hot = state.hover == ("mode", mode_key)
        bg = COLORS["btn-active"] if active else (COLORS["btn-hot"] if hot else COLORS["btn"])
        p.rect(rect, bg, 4 * s)
        lbl = labels[mode_key]
        tw = p.width(lbl, lay.small)
        p.text(rect.x + (rect.w - tw) * 0.5, _baseline(rect, lay.small), lbl, lay.small, COLORS["text"])

    for level_key, rect in lay.level_buttons:
        active = state.level == level_key
        hot = state.hover == ("level", level_key)
        bg = COLORS["btn-active"] if active else (COLORS["btn-hot"] if hot else COLORS["btn"])
        p.rect(rect, bg, 4 * s)
        lbl = "Upper" if level_key == mr.LEVEL_UPPER else "Lower"
        tw = p.width(lbl, lay.small)
        p.text(rect.x + (rect.w - tw) * 0.5, _baseline(rect, lay.small), lbl, lay.small, COLORS["text"])

    hot_reset = state.hover[0] == "reset_crop"
    rb = lay.reset_crop_btn
    p.rect(rb, COLORS["btn-warn-hot"] if hot_reset else COLORS["btn-warn"], 4 * s)
    lbl = "Reset Crop"
    tw = p.width(lbl, lay.small)
    p.text(rb.x + (rb.w - tw) * 0.5, _baseline(rb, lay.small), lbl, lay.small, COLORS["text"])


def _draw_crop_overlay(
    p: clip_browser.Painter,
    state: RadarState,
    context: bpy.types.Context,
    lay: mr.RadarLayout,
) -> None:
    s = lay.scale
    ov = state.overview

    # Active crop box on the map.
    crop = mapcrop.crop_state(context, state.map_name)
    if crop is not None:
        cx, cy = crop.center[0], crop.center[1]
        r = crop.radius
        u0, v0 = mr.blender_xy_to_radar_uv(ov, cx - r, cy - r)
        u1, v1 = mr.blender_xy_to_radar_uv(ov, cx + r, cy + r)
        x0, y0 = mr.uv_to_screen(lay.radar, min(u0, u1), max(v0, v1))
        x1, y1 = mr.uv_to_screen(lay.radar, max(u0, u1), min(v0, v1))
        box = mr.Rect(
            max(lay.radar.x, x0),
            max(lay.radar.y, y0),
            min(lay.radar.right, x1) - max(lay.radar.x, x0),
            min(lay.radar.top, y1) - max(lay.radar.y, y0),
        )
        if box.w > 1.0 and box.h > 1.0:
            p.rect(box, COLORS["crop-fill"])
            _draw_rect_outline(p, box, 1.8 * s, COLORS["crop-edge"])

    # Live drag box preview.
    if state.drag_is_crop and state.drag_start_uv is not None and state.drag_curr_uv is not None:
        u0, v0 = state.drag_start_uv
        u1, v1 = state.drag_curr_uv
        x0, y0 = mr.uv_to_screen(lay.radar, min(u0, u1), max(v0, v1))
        x1, y1 = mr.uv_to_screen(lay.radar, max(u0, u1), min(v0, v1))
        box = mr.Rect(x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0))
        p.rect(box, (0.24, 0.72, 1.0, 0.24))
        _draw_rect_outline(p, box, 2.2 * s, (0.45, 0.88, 1.0, 1.0))
        _center, radius = mr.drag_box_to_crop(ov, (u0, v0), (u1, v1))
        lbl = f"Crop R={radius:.0f}m"
        p.text(box.x + 6 * s, box.top + 5 * s, lbl, lay.small, COLORS["text"], mono=True)


def _draw_pins(p: clip_browser.Painter, state: RadarState, lay: mr.RadarLayout) -> None:
    s = lay.scale
    ov = state.overview

    # Built-in overview anchors if no spot pins were loaded.
    drawn_anchors: list[tuple[str, str, float, float]] = []
    if not state.pins:
        for label, kind, pair in (
            ("CT", "ct_spawn", ov.ct_spawn),
            ("T", "t_spawn", ov.t_spawn),
            ("A", "bombsite", ov.bomb_a),
            ("B", "bombsite", ov.bomb_b),
        ):
            if pair is not None:
                drawn_anchors.append((label, kind, pair[0], pair[1]))

    for label, kind, u, v in drawn_anchors:
        px, py = mr.uv_to_screen(lay.radar, u, v)
        col = COLORS["pin-ct"] if kind == "ct_spawn" else (COLORS["pin-t"] if kind == "t_spawn" else COLORS["pin-bomb"])
        p.circle(px, py, 6.0 * s, (0.0, 0.0, 0.0, 0.78))
        p.circle(px, py, 4.5 * s, col)
        p.text(px + 7 * s, py - 4 * s, label, lay.small, COLORS["text"])

    hovered_pin = (
        mr.nearest_pin(state.pins, state.hover_uv[0], state.hover_uv[1], level=state.level)
        if state.hover_uv is not None
        else None
    )
    for pin in state.pins:
        if state.overview.has_lower and pin.level != state.level:
            continue
        px, py = mr.uv_to_screen(lay.radar, pin.u, pin.v)
        if not lay.radar.contains(px, py):
            continue
        if pin.kind == "ct_spawn":
            col, rad, short = COLORS["pin-ct"], 5.0 * s, "CT"
        elif pin.kind == "t_spawn":
            col, rad, short = COLORS["pin-t"], 5.0 * s, "T"
        elif pin.kind == "bombsite":
            col, rad = COLORS["pin-bomb"], 5.5 * s
            short = pin.label.replace("Bombsite ", "").strip() or "Site"
        else:
            col, rad, short = COLORS["pin-callout"], 2.8 * s, ""

        is_hot = hovered_pin is pin
        if is_hot:
            p.ring(px, py, rad + 4.0 * s, 1.5 * s, COLORS["text"])
        p.circle(px, py, rad + 1.2 * s, (0.0, 0.0, 0.0, 0.80))
        p.circle(px, py, rad, col)
        if short or is_hot:
            lbl = pin.label if is_hot else short
            p.text(px + rad + 4 * s, py - 4 * s, lbl, lay.small, COLORS["text"])


def _draw_live_markers(
    p: clip_browser.Painter,
    state: RadarState,
    context: bpy.types.Context,
    lay: mr.RadarLayout,
) -> None:
    s = lay.scale
    ov = state.overview

    # Active viewport / camera marker.
    eye, _src, _lbl = mapcrop.view_location(context)
    cu, cv = mr.blender_xy_to_radar_uv(ov, float(eye.x), float(eye.y))
    if 0.0 <= cu <= 1.0 and 0.0 <= cv <= 1.0:
        px, py = mr.uv_to_screen(lay.radar, cu, cv)
        p.circle(px, py, 6.5 * s, (0.0, 0.0, 0.0, 0.85))
        p.ring(px, py, 6.0 * s, 1.8 * s, COLORS["marker-cam"])
        p.circle(px, py, 2.5 * s, COLORS["marker-cam"])

    # Active agent marker (if present).
    agent = importer.find_agent_armature(context)
    if agent is not None:
        loc = agent.matrix_world.translation
        au, av = mr.blender_xy_to_radar_uv(ov, float(loc.x), float(loc.y))
        if 0.0 <= au <= 1.0 and 0.0 <= av <= 1.0:
            px, py = mr.uv_to_screen(lay.radar, au, av)
            p.circle(px, py, 6.0 * s, (0.0, 0.0, 0.0, 0.85))
            p.circle(px, py, 4.2 * s, COLORS["marker-agent"])
            p.text(px + 7 * s, py - 4 * s, "Agent", lay.small, COLORS["marker-agent"])


def _draw_hover_crosshair(p: clip_browser.Painter, state: RadarState, lay: mr.RadarLayout) -> None:
    if state.hover_uv is None or state.hover[0] != "radar":
        return
    u, v = state.hover_uv
    if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
        return
    px, py = mr.uv_to_screen(lay.radar, u, v)
    s = lay.scale
    p.segment((lay.radar.x, py), (lay.radar.right, py), 1.0 * s, COLORS["crosshair"])
    p.segment((px, lay.radar.y), (px, lay.radar.top), 1.0 * s, COLORS["crosshair"])


def _draw_footer(
    p: clip_browser.Painter,
    state: RadarState,
    context: bpy.types.Context,
    lay: mr.RadarLayout,
) -> None:
    s, f = lay.scale, lay.footer
    p.rect(f, COLORS["header"], 8 * s)
    p.rect(mr.Rect(f.x, f.y + f.h * 0.5, f.w, f.h * 0.5), COLORS["header"])
    p.rect(mr.Rect(f.x, f.top - max(1.0, round(s)), f.w, max(1.0, round(s))), COLORS["rule"])

    left_text = state.message
    if state.hover_uv is not None and state.hover[0] == "radar":
        u, v = state.hover_uv
        bx, by = mr.radar_uv_to_blender_xy(state.overview, u, v)
        sx, sy = mr.radar_uv_to_source_xy(state.overview, u, v)
        pin = mr.nearest_pin(state.pins, u, v, level=state.level)
        spot_note = f" · {pin.label}" if pin is not None else ""
        left_text = f"World ({bx:.1f}, {by:.1f}) m · Source ({sx:.0f}, {sy:.0f}){spot_note}"
    elif not left_text:
        crop = mapcrop.crop_state(context, state.map_name)
        left_text = crop.status_line() if crop is not None else "Click radar to teleport · Shift+Drag to crop"

    hint = "Shift+Drag: Crop · Esc: Close"
    hint_w = p.width(hint, lay.small)
    room = max(40.0, f.w - lay.pad * 3.0 - hint_w)
    fitted = p.fit(left_text, lay.small, room, mono=True)
    p.text(f.x + lay.pad, _baseline(f, lay.small), fitted, lay.small, COLORS["text"], mono=True)
    p.text(f.right - lay.pad - hint_w, _baseline(f, lay.small), hint, lay.small, COLORS["dim"])


_active_state: RadarState | None = None
_active_handle = None
_active_area = None


def _finish_active() -> None:
    global _active_state, _active_handle, _active_area
    if _active_handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_active_handle, "WINDOW")
        except Exception:
            pass
        _active_handle = None
    if _active_state is not None:
        _active_state.cleanup()
        _active_state = None
    if _active_area is not None:
        try:
            _active_area.tag_redraw()
        except Exception:
            pass
        _active_area = None


def _close_other_popouts() -> None:
    """Close any other open CS2 Rigs GPU popout so overlays never stack."""
    clip_browser.close_browser()
    for mod_name in ("studio_browser", "vfx_browser", "prop_browser", "asset_browser", "map_browser"):
        try:
            mod = __import__(f"{__package__}.{mod_name}", fromlist=["close_browser"])
            close_fn = getattr(mod, "close_browser", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            pass


def close_browser() -> None:
    """Close the active CS2 Radar Minimap popout if open."""
    _finish_active()


@persistent
def _on_load_pre(_dummy=None) -> None:
    _finish_active()


def _build_radar_state(
    context: bpy.types.Context,
    session,
    map_name: str,
    extra_package: Path | str | None = None,
) -> RadarState:
    pkgs = _radar_packages(session, map_name, extra_package=extra_package)
    loaded = mr.load_overview(map_name, pkgs)
    if loaded is None:
        raise RuntimeError(f"No CS2 radar overview found for '{map_name}'.")
    overview, source_pkg = loaded
    spots = mapnav.cached_spots(context, map_name)
    if not spots and session is not None:
        spots = mapnav.ensure_spots(session, map_name)
    pins = mr.pins_from_spots(overview, spots)
    return RadarState(
        map_name=map_name,
        overview=overview,
        source_package=source_pkg,
        session=session,
        pins=pins,
    )


class CS2RIG_OT_map_radar(bpy.types.Operator):
    """Open the interactive CS2 Radar Minimap popout for teleporting and visual crop selection."""

    bl_idname = "cs2rig.map_radar"
    bl_label = "CS2 Radar Minimap"
    bl_options = {"INTERNAL"}

    map_name: bpy.props.StringProperty(name="Map Name", default="")

    _state: RadarState | None = None
    _handle = None
    _area = None
    _layout: mr.RadarLayout | None = None

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        if context is None:
            return False
        area = getattr(context, "area", None)
        has_3d = area is not None and area.type == "VIEW_3D"
        if not has_3d:
            screen = getattr(context, "screen", None)
            has_3d = bool(screen and any(a.type == "VIEW_3D" for a in screen.areas))
        if not has_3d:
            return False
        scene = getattr(context, "scene", None)
        if scene is None:
            return False
        return bool(maps.maps_in_scene(scene))

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        global _active_state, _active_handle, _active_area
        _finish_active()
        _close_other_popouts()

        name = self.map_name.strip() or mapcrop.target_map_name(context)
        if not name:
            self.report({"WARNING"}, "Load a CS2 map in the scene first.")
            return {"CANCELLED"}

        from . import session as session_mod

        try:
            sess = session_mod.get()
        except Exception:
            sess = None

        try:
            self._state = _build_radar_state(context, sess, name)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        area = context.area
        if area is None or area.type != "VIEW_3D":
            area = next((a for a in context.screen.areas if a.type == "VIEW_3D"), None) if context.screen else None
        if area is None:
            self._state.cleanup()
            self._state = None
            self.report({"WARNING"}, "Open a 3D Viewport to use the CS2 Radar Minimap.")
            return {"CANCELLED"}

        self._area = area
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (context,), "WINDOW", "POST_PIXEL")
        _active_state = self._state
        _active_handle = self._handle
        _active_area = self._area
        context.window_manager.modal_handler_add(self)
        area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _draw(self, context: bpy.types.Context) -> None:
        if self._state is None:
            return
        region = context.region
        if region is None:
            return
        scale = float(context.preferences.system.ui_scale)
        painter = clip_browser.Painter()
        self._layout = draw_radar(painter, self._state, context, region.width, region.height, scale)

    def _close(self) -> set[str]:
        global _active_state, _active_handle, _active_area
        if self._handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._handle, "WINDOW")
            except Exception:
                pass
            self._handle = None
        if self._state is not None:
            self._state.cleanup()
            self._state = None
        if self._area is not None:
            try:
                self._area.tag_redraw()
            except Exception:
                pass
            self._area = None
        _active_state = None
        _active_handle = None
        _active_area = None
        return {"FINISHED"}

    def _redraw(self) -> None:
        if self._area is not None:
            self._area.tag_redraw()

    def _apply_click_teleport(self, context: bpy.types.Context, u: float, v: float) -> None:
        state = self._state
        if state is None:
            return
        u = max(0.0, min(1.0, u))
        v = max(0.0, min(1.0, v))
        bx, by = mr.radar_uv_to_blender_xy(state.overview, u, v)
        start_z = (
            state.overview.lower_altitude * mr.UNIT
            if state.level == mr.LEVEL_LOWER and state.overview.lower_altitude is not None
            else None
        )
        fb_z = _fallback_z(context, state.overview, state.pins, u, v, state.level)
        bz = _raycast_map_z(context, state.map_name, bx, by, start_z=start_z, fallback_z=fb_z)

        if state.mode == mr.MODE_AGENT:
            state.message = _teleport_agent(context, bx, by, bz)
        else:
            state.message = _teleport_viewport_or_camera(context, bx, by, bz)

    def _apply_crop_drag(self, context: bpy.types.Context, uv0: tuple[float, float], uv1: tuple[float, float]) -> None:
        state = self._state
        if state is None:
            return
        (center_bx, center_by), radius = mr.drag_box_to_crop(state.overview, uv0, uv1)
        mid_u = 0.5 * (uv0[0] + uv1[0])
        mid_v = 0.5 * (uv0[1] + uv1[1])
        start_z = (
            state.overview.lower_altitude * mr.UNIT
            if state.level == mr.LEVEL_LOWER and state.overview.lower_altitude is not None
            else None
        )
        fb_z = _fallback_z(context, state.overview, state.pins, mid_u, mid_v, state.level)
        bz = _raycast_map_z(context, state.map_name, center_bx, center_by, start_z=start_z, fallback_z=fb_z)
        try:
            crop = mapcrop.crop_map_at(
                context,
                state.map_name,
                (center_bx, center_by, bz),
                radius,
                spot_key="radar",
                spot_label="Radar Box",
            )
            state.message = crop.status_line()
        except Exception as exc:
            state.message = f"Crop failed: {exc}"

    def modal(self, context: bpy.types.Context, event: bpy.types.Event):
        state = self._state
        if state is None:
            return self._close()

        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            return self._close()

        lay = self._layout
        if lay is None and context.region is not None:
            lay = mr.layout(
                context.region.width,
                context.region.height,
                float(context.preferences.system.ui_scale),
                has_lower=state.overview.has_lower,
            )
            self._layout = lay

        if lay is None:
            return {"RUNNING_MODAL"}

        mx, my = float(event.mouse_region_x), float(event.mouse_region_y)

        if event.type == "MOUSEMOVE":
            state.hover = mr.hit_test(lay, mx, my)
            if lay.radar.contains(mx, my):
                state.hover_uv = mr.screen_to_uv(lay.radar, mx, my)
            else:
                state.hover_uv = None
            if state.drag_start_px is not None:
                dist = math.hypot(mx - state.drag_start_px[0], my - state.drag_start_px[1])
                if state.drag_is_crop or dist >= _DRAG_THRESHOLD_PX:
                    if state.mode == mr.MODE_CROP or event.shift:
                        state.drag_is_crop = True
                    if state.drag_is_crop:
                        u, v = mr.screen_to_uv(lay.radar, mx, my)
                        state.drag_curr_uv = (max(0.0, min(1.0, u)), max(0.0, min(1.0, v)))
            self._redraw()
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            zone, target = mr.hit_test(lay, mx, my)
            state.hover = (zone, target)
            if zone in ("outside", "close"):
                return self._close()
            if zone == "mode":
                state.mode = target
                state.message = f"Mode: {dict(mr.MODES).get(target, target)}"
                self._redraw()
                return {"RUNNING_MODAL"}
            if zone == "level":
                state.level = target
                state.message = f"Level: {'Lower' if target == mr.LEVEL_LOWER else 'Upper'}"
                self._redraw()
                return {"RUNNING_MODAL"}
            if zone == "reset_crop":
                reset_ok = mapcrop.reset_crop(context, state.map_name)
                state.message = "Crop reset to whole map" if reset_ok else "Map is not cropped"
                self._redraw()
                return {"RUNNING_MODAL"}
            if zone == "radar":
                uv = mr.screen_to_uv(lay.radar, mx, my)
                state.drag_start_px = (mx, my)
                state.drag_start_uv = uv
                state.drag_curr_uv = uv
                state.drag_is_crop = bool(state.mode == mr.MODE_CROP or event.shift)
                self._redraw()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if state.drag_start_px is not None and state.drag_start_uv is not None:
                dist = math.hypot(mx - state.drag_start_px[0], my - state.drag_start_px[1])
                uv_start = state.drag_start_uv
                u_end, v_end = mr.screen_to_uv(lay.radar, mx, my)
                uv_end = (max(0.0, min(1.0, u_end)), max(0.0, min(1.0, v_end)))
                was_crop = state.drag_is_crop
                state.drag_start_px = None
                state.drag_start_uv = None
                state.drag_curr_uv = None
                state.drag_is_crop = False

                if was_crop and dist >= _DRAG_THRESHOLD_PX:
                    self._apply_crop_drag(context, uv_start, uv_end)
                elif not was_crop:
                    self._apply_click_teleport(context, uv_end[0], uv_end[1])
                self._redraw()
            return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}


def open_radar(context: bpy.types.Context, session, map_name: str) -> set[str]:
    """Entry point for opening the interactive CS2 Radar Minimap popout."""
    name = (map_name or "").strip() or mapcrop.target_map_name(context)
    if not name:
        return {"CANCELLED"}
    if not hasattr(bpy.ops.cs2rig, "map_radar"):
        try:
            bpy.utils.register_class(CS2RIG_OT_map_radar)
        except Exception:
            pass
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)
    return bpy.ops.cs2rig.map_radar("INVOKE_DEFAULT", map_name=name)


def register() -> None:
    bpy.utils.register_class(CS2RIG_OT_map_radar)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister() -> None:
    _finish_active()
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_map_radar)
