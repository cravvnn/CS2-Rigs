"""Pure-Python CS2 radar overview parser, coordinate transforms, layout and hit testing.

No Blender or NumPy imports here; `cs2_rigs/map_radar.py` renders what this module computes.

Coordinates
-----------
CS2's `resource/overviews/<map>.txt` defines a 1024x1024 orthographic top-down radar:
- `pos_x, pos_y`: Source world coordinate of the radar's TOP-LEFT pixel `(u=0, v=0)`.
- `scale`: Source units per radar pixel, so the full 1024px image spans `1024 * scale` units.
- Normalized radar UV `(u, v)` has `u in [0, 1]` left-to-right and `v in [0, 1]` top-to-bottom:

    sx = pos_x + u * 1024 * scale
    sy = pos_y - v * 1024 * scale

CS2 -> Blender glTF coordinate mapping (`core.maplights.UNIT = 0.0254`):

    bx =  sy * 0.0254
    by = -sx * 0.0254
    bz =  sz * 0.0254
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import mapcrop, maplights, vpk

UNIT = maplights.UNIT
RADAR_SIZE = 1024.0

MODE_CAMERA = "camera"
MODE_AGENT = "agent"
MODE_CROP = "crop"
MODES: tuple[tuple[str, str], ...] = (
    (MODE_CAMERA, "Teleport Camera"),
    (MODE_AGENT, "Teleport Agent"),
    (MODE_CROP, "Drag Crop Box"),
)

LEVEL_UPPER = "upper"
LEVEL_LOWER = "lower"

_KV_PAIR_RE = re.compile(r'"([^"]+)"\s+"([^"]*)"')
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")


@dataclass(frozen=True)
class RadarOverview:
    """Parsed `resource/overviews/<map>.txt` metadata and VPK radar texture paths."""

    map_name: str
    pos_x: float
    pos_y: float
    scale: float
    rotate: int = 0
    ct_spawn: tuple[float, float] | None = None
    t_spawn: tuple[float, float] | None = None
    bomb_a: tuple[float, float] | None = None
    bomb_b: tuple[float, float] | None = None
    lower_altitude: float | None = None
    radar_vtex: str = ""
    lower_radar_vtex: str = ""

    @property
    def has_lower(self) -> bool:
        return bool(self.lower_radar_vtex)

    @property
    def world_span_units(self) -> float:
        return RADAR_SIZE * self.scale

    @property
    def world_span_meters(self) -> float:
        return self.world_span_units * UNIT


@dataclass(frozen=True)
class RadarPin:
    """One labeled marker drawn over the radar (spawn, bombsite, or callout)."""

    key: str
    label: str
    kind: str  # "ct_spawn" | "t_spawn" | "bombsite" | "callout" | "camera"
    u: float
    v: float
    blender_z: float = 0.0
    level: str = LEVEL_UPPER


@dataclass(frozen=True)
class Rect:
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

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= self.right and self.y <= py <= self.top

    def inset(self, dx: float, dy: float | None = None) -> Rect:
        dy = dx if dy is None else dy
        return Rect(self.x + dx, self.y + dy, max(0.0, self.w - 2 * dx), max(0.0, self.h - 2 * dy))


@dataclass(frozen=True)
class RadarLayout:
    """Geometry of the modal radar popout in Blender region pixels (origin at bottom-left)."""

    scale: float
    panel: Rect
    header: Rect
    close: Rect
    toolbar: Rect
    mode_buttons: tuple[tuple[str, Rect], ...]
    level_buttons: tuple[tuple[str, Rect], ...]
    reset_crop_btn: Rect
    stage: Rect
    radar: Rect
    footer: Rect
    pad: float
    title: float
    body: float
    small: float
    top_island: Rect = Rect(0.0, 0.0, 0.0, 0.0)
    radar_island: Rect = Rect(0.0, 0.0, 0.0, 0.0)
    gap: float = 10.0


def _strip_comments(text: str) -> str:
    return _LINE_COMMENT_RE.sub("", text)


def _float_val(mapping: dict[str, str], key: str) -> float | None:
    raw = mapping.get(key.lower())
    if raw is None:
        return None
    try:
        return float(raw.strip())
    except ValueError:
        return None


def _int_val(mapping: dict[str, str], key: str, default: int = 0) -> int:
    val = _float_val(mapping, key)
    return int(round(val)) if val is not None else default


def _pair_val(mapping: dict[str, str], x_key: str, y_key: str) -> tuple[float, float] | None:
    x = _float_val(mapping, x_key)
    y = _float_val(mapping, y_key)
    if x is None or y is None:
        return None
    return (x, y)


def _parse_lower_altitude(cleaned_text: str) -> float | None:
    """Extract the upper/lower split altitude (Source Z) from `verticalsections`."""
    low = cleaned_text.lower()
    idx = low.find('"verticalsections"')
    if idx < 0:
        return None
    brace = cleaned_text.find("{", idx)
    if brace < 0:
        return None
    # Walk balanced braces for the verticalsections block.
    depth = 0
    end = brace
    for pos in range(brace, len(cleaned_text)):
        ch = cleaned_text[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = pos
                break
    section_text = cleaned_text[brace : end + 1]
    # Prefer the `"lower"` sub-block's AltitudeMax; fallback to `"default"` AltitudeMin.
    for sub_name, alt_key in (("lower", "altitudemax"), ("lower1", "altitudemax"), ("default", "altitudemin")):
        sub_m = re.search(rf'"{sub_name}"\s*\{{([^}}]*)\}}', section_text, re.IGNORECASE | re.DOTALL)
        if not sub_m:
            continue
        sub_kv = {m.group(1).lower(): m.group(2) for m in _KV_PAIR_RE.finditer(sub_m.group(1))}
        val = _float_val(sub_kv, alt_key)
        if val is not None:
            return val
    return None


def parse_overview(
    map_name: str,
    text: str,
    *,
    radar_vtex: str = "",
    lower_radar_vtex: str = "",
) -> RadarOverview | None:
    """Parse `resource/overviews/<map>.txt` into a `RadarOverview`."""
    if not text or not map_name:
        return None
    cleaned = _strip_comments(text)
    kv: dict[str, str] = {}
    for match in _KV_PAIR_RE.finditer(cleaned):
        key = match.group(1).strip().lower()
        val = match.group(2).strip()
        if key not in kv:
            kv[key] = val

    pos_x = _float_val(kv, "pos_x")
    pos_y = _float_val(kv, "pos_y")
    scale = _float_val(kv, "scale")
    if pos_x is None or pos_y is None or scale is None or scale <= 0.0:
        return None

    return RadarOverview(
        map_name=map_name,
        pos_x=pos_x,
        pos_y=pos_y,
        scale=scale,
        rotate=_int_val(kv, "rotate", 0),
        ct_spawn=_pair_val(kv, "CTSpawn_x", "CTSpawn_y"),
        t_spawn=_pair_val(kv, "TSpawn_x", "TSpawn_y"),
        bomb_a=_pair_val(kv, "bombA_x", "bombA_y"),
        bomb_b=_pair_val(kv, "bombB_x", "bombB_y"),
        lower_altitude=_parse_lower_altitude(cleaned),
        radar_vtex=radar_vtex,
        lower_radar_vtex=lower_radar_vtex,
    )


def find_radar_vtex(entries: list[vpk.PackageEntry], map_name: str) -> tuple[str, str]:
    """Locate `(primary_vtex, lower_vtex)` under `panorama/images/overheadmaps/`."""
    stem = map_name.strip().lower()
    if not stem:
        return ("", "")

    primary_exact = (
        f"panorama/images/overheadmaps/{stem}_radar_psd.vtex_c",
        f"panorama/images/overheadmaps/{stem}_radar_tga.vtex_c",
        f"panorama/images/overheadmaps/{stem}_radar.vtex_c",
    )
    lower_exact = (
        f"panorama/images/overheadmaps/{stem}_lower_radar_psd.vtex_c",
        f"panorama/images/overheadmaps/{stem}_lower_radar_tga.vtex_c",
        f"panorama/images/overheadmaps/{stem}_lower1_radar_psd.vtex_c",
        f"panorama/images/overheadmaps/{stem}_lower1_radar_tga.vtex_c",
        f"panorama/images/overheadmaps/{stem}_lower_radar.vtex_c",
    )

    by_low: dict[str, str] = {}
    prefix = f"panorama/images/overheadmaps/{stem}"
    fallback_primary: list[str] = []
    fallback_lower: list[str] = []

    for entry in entries:
        rel = entry.path.replace("\\", "/")
        low = rel.lower()
        if not low.startswith(prefix) or not low.endswith(".vtex_c"):
            continue
        by_low[low] = rel
        rest = low[len(prefix) :]
        if not rest.startswith("_"):
            continue
        if "spectate" in rest or "preview" in rest:
            continue
        if "lower" in rest and "radar" in rest:
            fallback_lower.append(rel)
        elif rest.startswith("_radar"):
            fallback_primary.append(rel)

    primary = next((by_low[p] for p in primary_exact if p in by_low), "")
    if not primary and fallback_primary:
        fallback_primary.sort(key=lambda p: (len(p), p.lower()))
        primary = fallback_primary[0]

    lower = next((by_low[p] for p in lower_exact if p in by_low), "")
    if not lower and fallback_lower:
        fallback_lower.sort(key=lambda p: (len(p), p.lower()))
        lower = fallback_lower[0]

    return (primary, lower)


def load_overview(
    map_name: str,
    packages: Iterable[Path | str],
) -> tuple[RadarOverview, Path | None] | None:
    """Read `resource/overviews/<map>.txt` and match its radar `.vtex_c` across VPK packages.

    Returns `(overview, radar_vtex_package)` or `None` if no overview text is found.
    Checks packages in order (e.g. workshop VPK first, then `pak01_dir.vpk`).
    """
    rel_txt = f"resource/overviews/{map_name}.txt"
    valid_pkgs: list[Path] = []
    seen: set[str] = set()
    for raw in packages:
        if not raw:
            continue
        p = Path(raw)
        key = str(p).lower()
        if key in seen or not p.is_file():
            continue
        seen.add(key)
        valid_pkgs.append(p)

    overview_text: str | None = None
    for pkg in valid_pkgs:
        try:
            overview_text = vpk.read_text(pkg, rel_txt)
            break
        except (FileNotFoundError, vpk.VpkError, OSError):
            continue
    if not overview_text:
        return None

    radar_vtex = ""
    lower_vtex = ""
    vtex_pkg: Path | None = None
    for pkg in valid_pkgs:
        try:
            entries = vpk.list_entries(pkg, path_filter="panorama/images/overheadmaps/", extensions="vtex_c")
        except (vpk.VpkError, OSError):
            continue
        prim, low = find_radar_vtex(entries, map_name)
        if prim and not radar_vtex:
            radar_vtex = prim
            vtex_pkg = pkg
        if low and not lower_vtex:
            lower_vtex = low
            if vtex_pkg is None:
                vtex_pkg = pkg
        if radar_vtex and (lower_vtex or "lower" not in overview_text.lower()):
            break

    overview = parse_overview(
        map_name,
        overview_text,
        radar_vtex=radar_vtex,
        lower_radar_vtex=lower_vtex,
    )
    if overview is None:
        return None
    return (overview, vtex_pkg)


# ---------------------------------------------------------------------------
# Coordinate transforms
# ---------------------------------------------------------------------------


def radar_uv_to_source_xy(overview: RadarOverview, u: float, v: float) -> tuple[float, float]:
    """Convert normalized radar UV `(u, v)` (0..1, top-left origin) to Source `(sx, sy)` units."""
    span = RADAR_SIZE * overview.scale
    sx = overview.pos_x + float(u) * span
    sy = overview.pos_y - float(v) * span
    return (sx, sy)


def source_xy_to_radar_uv(overview: RadarOverview, sx: float, sy: float) -> tuple[float, float]:
    """Convert Source `(sx, sy)` units to normalized radar UV `(u, v)` (0..1, top-left origin)."""
    span = RADAR_SIZE * overview.scale
    if span <= 0.0:
        return (0.5, 0.5)
    u = (float(sx) - overview.pos_x) / span
    v = (overview.pos_y - float(sy)) / span
    return (u, v)


def source_xy_to_blender_xy(sx: float, sy: float) -> tuple[float, float]:
    """Convert Source `(sx, sy)` units to Blender `(bx, by)` meters (`(sy, -sx) * 0.0254`)."""
    return (float(sy) * UNIT, -float(sx) * UNIT)


def blender_xy_to_source_xy(bx: float, by: float) -> tuple[float, float]:
    """Convert Blender `(bx, by)` meters to Source `(sx, sy)` units (`(-by, bx) / 0.0254`)."""
    return (-float(by) / UNIT, float(bx) / UNIT)


def radar_uv_to_blender_xy(overview: RadarOverview, u: float, v: float) -> tuple[float, float]:
    """Convert normalized radar UV `(u, v)` directly to Blender `(bx, by)` meters."""
    sx, sy = radar_uv_to_source_xy(overview, u, v)
    return source_xy_to_blender_xy(sx, sy)


def blender_xy_to_radar_uv(overview: RadarOverview, bx: float, by: float) -> tuple[float, float]:
    """Convert Blender `(bx, by)` meters directly to normalized radar UV `(u, v)`."""
    sx, sy = blender_xy_to_source_xy(bx, by)
    return source_xy_to_radar_uv(overview, sx, sy)


def drag_box_to_crop(
    overview: RadarOverview,
    uv0: tuple[float, float],
    uv1: tuple[float, float],
) -> tuple[tuple[float, float], float]:
    """Convert a radar UV drag rectangle into Blender `(center_bx, center_by)` and clamped crop radius (m)."""
    u_min, u_max = sorted((max(0.0, min(1.0, float(uv0[0]))), max(0.0, min(1.0, float(uv1[0])))))
    v_min, v_max = sorted((max(0.0, min(1.0, float(uv0[1]))), max(0.0, min(1.0, float(uv1[1])))))
    bx0, by0 = radar_uv_to_blender_xy(overview, u_min, v_min)
    bx1, by1 = radar_uv_to_blender_xy(overview, u_max, v_max)
    center_bx = 0.5 * (bx0 + bx1)
    center_by = 0.5 * (by0 + by1)
    half_x = 0.5 * abs(bx1 - bx0)
    half_y = 0.5 * abs(by1 - by0)
    radius = mapcrop.clamp_radius(max(half_x, half_y))
    return ((center_bx, center_by), radius)


def level_for_source_z(overview: RadarOverview, sz: float) -> str:
    """Return `LEVEL_LOWER` when a map has a lower section and `sz` lies below `lower_altitude`."""
    if overview.has_lower and overview.lower_altitude is not None and sz < overview.lower_altitude:
        return LEVEL_LOWER
    return LEVEL_UPPER


def pins_from_spots(overview: RadarOverview, spots: Iterable) -> list[RadarPin]:
    """Project `core.mapnav.Spot` objects onto radar UV pins."""
    pins: list[RadarPin] = []
    for spot in spots:
        kind = str(getattr(spot, "kind", "callout"))
        if kind == "camera":
            continue
        origin = getattr(spot, "origin", None)
        if not origin or len(origin) < 3:
            continue
        sx, sy, sz = float(origin[0]), float(origin[1]), float(origin[2])
        u, v = source_xy_to_radar_uv(overview, sx, sy)
        if not (-0.05 <= u <= 1.05 and -0.05 <= v <= 1.05):
            continue
        key = str(getattr(spot, "key", ""))
        label = str(getattr(spot, "label", key))
        pin_kind = kind
        if kind == "spawn":
            low = key.lower()
            if "ct" in low:
                pin_kind = "ct_spawn"
            elif low.startswith("t_") or "t_spawn" in low:
                pin_kind = "t_spawn"
        pins.append(
            RadarPin(
                key=key,
                label=label,
                kind=pin_kind,
                u=u,
                v=v,
                blender_z=sz * UNIT,
                level=level_for_source_z(overview, sz),
            )
        )
    return pins


def nearest_pin(
    pins: Iterable[RadarPin],
    u: float,
    v: float,
    *,
    max_uv_dist: float = 0.045,
    level: str | None = None,
) -> RadarPin | None:
    """Find the closest radar pin within `max_uv_dist` of `(u, v)`."""
    best: RadarPin | None = None
    best_d = max_uv_dist
    for pin in pins:
        if level is not None and pin.level != level:
            continue
        d = math.hypot(pin.u - u, pin.v - v)
        if d <= best_d:
            best = pin
            best_d = d
    return best


# ---------------------------------------------------------------------------
# Modal popout layout & hit-testing (pure-black gridless popout aesthetic)
# ---------------------------------------------------------------------------


def layout(
    width: float,
    height: float,
    scale: float = 1.0,
    *,
    has_lower: bool = False,
    covered: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
) -> RadarLayout:
    """Compute the pure-black gridless radar popout rectangles inside a 3D View region."""
    s = max(0.75, float(scale or 1.0))
    cov_left, cov_right, cov_bottom, cov_top = covered
    avail_w = max(320.0 * s, width - cov_left - cov_right - 36.0 * s)
    avail_h = max(360.0 * s, height - cov_bottom - cov_top - 36.0 * s)

    pad = 12.0 * s
    gap = round(10.0 * s)
    header_h = 38.0 * s
    toolbar_h = 36.0 * s
    footer_h = 30.0 * s
    chrome_h = header_h + toolbar_h + footer_h + 2.0 * gap + pad * 2.0

    # Square radar stage sized to fit comfortably in the viewport.
    target_square = min(avail_w - pad * 2.0, avail_h - chrome_h, 740.0 * s)
    target_square = max(220.0 * s, target_square)
    panel_w = max(min(avail_w, target_square + pad * 2.0), min(avail_w, 540.0 * s))
    panel_h = min(avail_h, target_square + chrome_h)

    px = cov_left + (width - cov_left - cov_right - panel_w) * 0.5
    py = cov_bottom + (height - cov_bottom - cov_top - panel_h) * 0.5
    panel = Rect(px, py, panel_w, panel_h)

    header = Rect(panel.x, panel.top - header_h, panel.w, header_h)
    close_sz = min(28.0 * s, max(16.0, header_h - 10.0 * s))
    close = Rect(header.right - pad - close_sz, header.y + (header.h - close_sz) * 0.5, close_sz, close_sz)

    toolbar = Rect(panel.x, header.y - toolbar_h, panel.w, toolbar_h)
    top_island = Rect(panel.x, toolbar.y, panel.w, header_h + toolbar_h)
    footer = Rect(panel.x, panel.y, panel.w, footer_h)

    radar_island = Rect(
        panel.x,
        footer.top + gap,
        panel.w,
        max(64.0, top_island.y - gap - (footer.top + gap)),
    )
    stage = Rect(
        radar_island.x + pad,
        radar_island.y + pad,
        max(64.0, radar_island.w - pad * 2.0),
        max(64.0, radar_island.h - pad * 2.0),
    )
    side = min(stage.w, stage.h)
    radar = Rect(
        stage.x + (stage.w - side) * 0.5,
        stage.y + (stage.h - side) * 0.5,
        side,
        side,
    )

    # Toolbar buttons: 3 mode toggles on the left, Reset Crop on the right, Upper/Lower before Reset Crop.
    btn_h = toolbar_h - 10.0 * s
    btn_y = toolbar.y + (toolbar.h - btn_h) * 0.5
    btn_gap = 6.0 * s
    cursor_x = toolbar.x + pad

    mode_widths = {
        MODE_CAMERA: 112.0 * s,
        MODE_AGENT: 102.0 * s,
        MODE_CROP: 104.0 * s,
    }
    mode_buttons: list[tuple[str, Rect]] = []
    for mode_key, _label in MODES:
        bw = mode_widths[mode_key]
        mode_buttons.append((mode_key, Rect(cursor_x, btn_y, bw, btn_h)))
        cursor_x += bw + btn_gap

    reset_w = 82.0 * s
    reset_crop_btn = Rect(toolbar.right - pad - reset_w, btn_y, reset_w, btn_h)

    level_buttons: list[tuple[str, Rect]] = []
    if has_lower:
        lw = 54.0 * s
        lower_rect = Rect(reset_crop_btn.x - btn_gap - lw, btn_y, lw, btn_h)
        upper_rect = Rect(lower_rect.x - 2.0 * s - lw, btn_y, lw, btn_h)
        level_buttons = [(LEVEL_UPPER, upper_rect), (LEVEL_LOWER, lower_rect)]

    return RadarLayout(
        scale=s,
        panel=panel,
        header=header,
        close=close,
        toolbar=toolbar,
        mode_buttons=tuple(mode_buttons),
        level_buttons=tuple(level_buttons),
        reset_crop_btn=reset_crop_btn,
        stage=stage,
        radar=radar,
        footer=footer,
        pad=pad,
        title=14.0 * s,
        body=12.0 * s,
        small=11.0 * s,
        top_island=top_island,
        radar_island=radar_island,
        gap=gap,
    )


def screen_to_uv(radar_rect: Rect, mx: float, my: float) -> tuple[float, float]:
    """Convert Blender region pixel `(mx, my)` inside `radar_rect` to top-down radar UV `(u, v)`."""
    if radar_rect.w <= 0.0 or radar_rect.h <= 0.0:
        return (0.5, 0.5)
    u = (mx - radar_rect.x) / radar_rect.w
    v = (radar_rect.top - my) / radar_rect.h
    return (u, v)


def uv_to_screen(radar_rect: Rect, u: float, v: float) -> tuple[float, float]:
    """Convert top-down radar UV `(u, v)` to Blender region pixel `(px, py)` inside `radar_rect`."""
    px = radar_rect.x + float(u) * radar_rect.w
    py = radar_rect.top - float(v) * radar_rect.h
    return (px, py)


def hit_test(lay: RadarLayout, mx: float, my: float) -> tuple[str, str]:
    """Return `(zone, target_id)` under `(mx, my)`."""
    if not lay.panel.contains(mx, my):
        return ("outside", "")
    if lay.close.contains(mx, my):
        return ("close", "")
    for mode_key, rect in lay.mode_buttons:
        if rect.contains(mx, my):
            return ("mode", mode_key)
    for level_key, rect in lay.level_buttons:
        if rect.contains(mx, my):
            return ("level", level_key)
    if lay.reset_crop_btn.contains(mx, my):
        return ("reset_crop", "")
    if lay.radar.contains(mx, my):
        return ("radar", "")
    return ("panel", "")
