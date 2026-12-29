"""Pure-Python visor parameter parsing and eyewear lens-disc classification. No Blender imports.

Counter-Strike 2 models agent eyewear in two ways:
1. Explicit translucent visor materials (`F_TRANSLUCENT = 1` on `csgo_character.vfx`,
   such as `ctm_st6_visor_yellow`, `ctm_gendarmerie_visor_yellow`,
   `ctm_swat_gasmask_helmet_visor*`, and `ctm_heavy_visor`), which Source2Viewer's
   glTF export turns into opaque metallic surfaces.
2. Opaque sunglasses and spectacles whose filled lens discs are separate mesh
   islands welded onto the head/shemagh material sheet right in front of
   `eyeball_l` and `eyeball_r`, alongside hollow wire-frame islands.

This module parses visor tint/opacity/roughness parameters from `vmat` metadata
and classifies symmetric filled lens-disc islands purely from mesh geometry and
eyeball positions, without importing Blender.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

Vec3 = tuple[float, float, float]
RGBA = tuple[float, float, float, float]

EYEWEAR_GLASS_PROP = "cs2rig_eyewear_glass"
EYEWEAR_STYLE_SUNGLASSES = "sunglasses"
EYEWEAR_STYLE_SPECTACLES = "spectacles"

# Geometric bounds for symmetric filled eyewear lens discs in Blender Z-up
# armature space (forward is -Y, left is +X, right is -X, up is +Z).
LENS_MIN_DY = 0.020  # metres in front of eyeball centre
LENS_MAX_DY = 0.065
LENS_MAX_DZ = 0.035  # vertical offset from eyeball midline
LENS_MIN_X = 0.018  # lateral offset from midline
LENS_MAX_X = 0.065
LENS_MIN_SPAN_X = 0.030  # width of one lens disc (excludes eyelashes/eyebrows)
LENS_MAX_SPAN_X = 0.080
LENS_MIN_SPAN_Z = 0.025  # height of one lens disc (eyelashes are <= 0.013 m)
LENS_MAX_SPAN_Z = 0.065
LENS_MAX_SPAN_Y = 0.038  # thin in Y (allows curved wrap-around sunglasses, rejects masks)
LENS_MIN_ABS_NY = 0.85  # flat front/back facing disc
LENS_SYMMETRY_TOL_X = 0.008
LENS_SYMMETRY_TOL_YZ = 0.008
LENS_BACKFACE_MAX_DY = 0.008  # max gap behind front lens for unwelded back-face polys

# Agents whose head-sheet eyewear are clear/optical spectacles rather than dark sunglasses.
SPECTACLES_MARKERS = (
    "tm_balkan_variantf",
    "tm_balkan_varianth",
    "tm_balkan_variantl",
    "tm_balkan_v2_head_varianta",
    "tm_balkan_v2_head_variantc",
    "tm_balkan_v2_head_variantl",
)


@dataclass(frozen=True)
class VisorParams:
    """Resolved translucent tinted-glass parameters for a `F_TRANSLUCENT` visor."""

    tint_color: RGBA  # transmitted colour on Transparent BSDF
    reflection_color: RGBA  # specular reflection colour on Glossy BSDF
    roughness: float
    base_reflection: float
    fresnel_weight: float
    ior: float = 1.48


@dataclass(frozen=True)
class RoughnessAdjust:
    """`g_vRoughnessAdjustBrightnessContrast = [brightness, contrast]`."""

    brightness: float
    contrast: float


@dataclass(frozen=True)
class ClothParams:
    """Resolved `F_CLOTH_SHADING` parameters from a `csgo_character` material."""

    metalness_texture: str  # Source 2 g_tMetalness path (G=Metalness, B=ClothMask, A=RimMask)
    sheen_scale: float
    sheen_tint: RGBA


@dataclass(frozen=True)
class LensClassification:
    """Result of classifying eyewear lens-disc polygons on a character body mesh."""

    polygon_indices: tuple[int, ...]
    style: str  # EYEWEAR_STYLE_SUNGLASSES or EYEWEAR_STYLE_SPECTACLES


def _truthy(value: object) -> bool:
    if isinstance(value, (tuple, list)):
        value = value[0] if value else False
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "off", "no")
    try:
        return bool(float(value))
    except (TypeError, ValueError):
        return bool(value)


def _float_param(values: Mapping[str, object], name: str, default: float) -> float:
    raw = values.get(name)
    if raw is None:
        return default
    if isinstance(raw, (tuple, list)):
        raw = raw[0] if raw else default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _vec_param(values: Mapping[str, object], name: str, default: tuple[float, ...]) -> tuple[float, ...]:
    raw = values.get(name)
    if raw is None or isinstance(raw, (str, bytes)):
        return default
    try:
        items = tuple(float(x) for x in raw)
        return items if len(items) >= len(default) else default
    except (TypeError, ValueError):
        return default


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _clean_path(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    return value.replace("\\", "/").removesuffix("_c")


def is_solid_metal_vmat(values: Mapping[str, object]) -> bool:
    """True when `TextureMetalness` is a constant vector >= 0.5 (e.g. SAS gasmask lenses)."""
    raw = values.get("TextureMetalness")
    if raw is None or isinstance(raw, (str, bytes)):
        return False
    try:
        vec = tuple(float(x) for x in raw)
    except (TypeError, ValueError):
        return False
    return bool(vec) and vec[0] >= 0.5


def extract_roughness_adjust(values: Mapping[str, object]) -> RoughnessAdjust | None:
    """Parse `g_vRoughnessAdjustBrightnessContrast` when non-identity."""
    vec = _vec_param(values, "g_vRoughnessAdjustBrightnessContrast", (0.0, 1.0))
    brightness = float(vec[0])
    contrast = float(vec[1])
    if abs(brightness) <= 1e-4 and abs(contrast - 1.0) <= 1e-4:
        return None
    return RoughnessAdjust(brightness=brightness, contrast=contrast)


def extract_cloth_params(values: Mapping[str, object]) -> ClothParams | None:
    """Parse `F_CLOTH_SHADING` parameters, skipping solid-metal lens/visor materials."""
    if not _truthy(values.get("F_CLOTH_SHADING")):
        return None
    if _truthy(values.get("F_TRANSLUCENT")):
        return None
    if is_solid_metal_vmat(values):
        return None
    tex = _clean_path(values.get("g_tMetalness"))
    if "default_metal" in tex.lower():
        tex = ""
    sheen_scale = max(0.0, _float_param(values, "g_flSheenScale", 1.0))
    tint_vec = _vec_param(values, "g_flSheenTintColor", (1.0, 1.0, 1.0))
    sheen_tint: RGBA = (
        _clamp(tint_vec[0], 0.0, 1.0),
        _clamp(tint_vec[1], 0.0, 1.0),
        _clamp(tint_vec[2], 0.0, 1.0),
        1.0,
    )
    return ClothParams(metalness_texture=tex, sheen_scale=sheen_scale, sheen_tint=sheen_tint)


def extract_visor_params(values: Mapping[str, object], material_name: str = "") -> VisorParams | None:
    """Parse translucent tinted-glass parameters for a `F_TRANSLUCENT = 1` visor material."""
    if not _truthy(values.get("F_TRANSLUCENT")):
        return None
    color_vec = _vec_param(values, "TextureColor", (0.85, 0.85, 0.85))
    trans_vec = _vec_param(values, "TextureTranslucency", (0.5, 0.5, 0.5))
    opacity_scale = _float_param(values, "g_flOpacityScale", 1.0)
    rough_vec = _vec_param(values, "TextureRoughness", (0.12, 0.12, 0.12))

    opacity = _clamp(trans_vec[0] * opacity_scale, 0.10, 0.90)
    # Transmitted colour: lift dark/zero channels slightly so yellow/blue visors
    # transmit rich colour instead of turning muddy black in Cycles and EEVEE.
    tint_strength = _clamp(0.45 + 0.45 * opacity, 0.45, 0.85)
    r = _clamp(1.0 - tint_strength + tint_strength * _clamp(color_vec[0], 0.0, 1.0), 0.15, 0.98)
    g = _clamp(1.0 - tint_strength + tint_strength * _clamp(color_vec[1], 0.0, 1.0), 0.15, 0.98)
    b = _clamp(1.0 - tint_strength + tint_strength * _clamp(color_vec[2], 0.0, 1.0), 0.15, 0.98)

    # Specular reflection picks up a bright desaturated tint of the visor colour.
    rr = _clamp(0.55 + 0.45 * _clamp(color_vec[0], 0.0, 1.0), 0.45, 1.0)
    rg = _clamp(0.55 + 0.45 * _clamp(color_vec[1], 0.0, 1.0), 0.45, 1.0)
    rb = _clamp(0.55 + 0.45 * _clamp(color_vec[2], 0.0, 1.0), 0.45, 1.0)

    roughness = _clamp(rough_vec[0] * 0.5, 0.03, 0.18)
    base_reflection = _clamp(0.08 + 0.16 * opacity, 0.10, 0.28)
    fresnel_weight = 0.68
    return VisorParams(
        tint_color=(round(r, 4), round(g, 4), round(b, 4), 1.0),
        reflection_color=(round(rr, 4), round(rg, 4), round(rb, 4), 1.0),
        roughness=round(roughness, 4),
        base_reflection=round(base_reflection, 4),
        fresnel_weight=fresnel_weight,
    )


def eyewear_glass_params(style: str) -> VisorParams:
    """Tinted glass shader parameters for detected sunglasses or spectacles lens discs."""
    if style == EYEWEAR_STYLE_SPECTACLES:
        return VisorParams(
            tint_color=(0.94, 0.96, 0.98, 1.0),
            reflection_color=(0.88, 0.94, 1.0, 1.0),
            roughness=0.025,
            base_reflection=0.05,
            fresnel_weight=0.45,
            ior=1.50,
        )
    # Sunglasses: classic smoke-tinted reflective aviator glass calibrated for
    # double-sided lens meshes so eyes remain naturally visible in Cycles & EEVEE.
    return VisorParams(
        tint_color=(0.58, 0.60, 0.62, 1.0),
        reflection_color=(0.76, 0.80, 0.86, 1.0),
        roughness=0.035,
        base_reflection=0.10,
        fresnel_weight=0.55,
        ior=1.48,
    )


def eyewear_style_for(agent_key: str = "", material_names: Sequence[str] = ()) -> str:
    """Choose spectacles vs sunglasses glass tint for a detected eyewear agent."""
    haystack = " ".join([agent_key, *material_names]).lower()
    if any(marker in haystack for marker in SPECTACLES_MARKERS):
        return EYEWEAR_STYLE_SPECTACLES
    return EYEWEAR_STYLE_SUNGLASSES


def _connected_islands(n_verts: int, polygons: Sequence[Sequence[int]]) -> list[tuple[list[int], list[int]]]:
    """Group connected vertices and polygons into mesh islands."""
    if n_verts <= 0 or not polygons:
        return []
    parent = list(range(n_verts))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for poly in polygons:
        if not poly:
            continue
        r0 = find(poly[0])
        for vi in poly[1:]:
            rv = find(vi)
            if rv != r0:
                parent[rv] = r0

    vert_groups: dict[int, list[int]] = defaultdict(list)
    for i in range(n_verts):
        vert_groups[find(i)].append(i)
    poly_groups: dict[int, list[int]] = defaultdict(list)
    for pi, poly in enumerate(polygons):
        if poly:
            poly_groups[find(poly[0])].append(pi)

    return [(verts, poly_groups[root]) for root, verts in vert_groups.items() if root in poly_groups]


@dataclass(frozen=True)
class _CandidateIsland:
    verts: tuple[int, ...]
    polys: tuple[int, ...]
    cx: float
    cy: float
    cz: float
    min_x: float
    max_x: float
    min_y: float
    max_y: float
    min_z: float
    max_z: float
    mean_ny: float


def classify_lens_islands(
    vertices: Sequence[Vec3],
    polygons: Sequence[Sequence[int]],
    poly_normals: Sequence[Vec3],
    eye_l: Vec3,
    eye_r: Vec3,
    *,
    agent_key: str = "",
    material_names: Sequence[str] = (),
) -> LensClassification | None:
    """Identify symmetric filled eyewear lens-disc polygons in front of the eyeballs.

    Pure-Python geometric classifier operating in Blender Z-up armature space
    (forward = -Y, left = +X, right = -X, up = +Z). Rejects hollow wire frames
    (`len(polys) <= len(verts)`), curved eyeballs (`|mean_ny| < 0.85`),
    eyelashes/eyebrows (`span_z < 0.025 m`), asymmetric monocles, and gasmasks.
    Also captures both welded and unwelded back-face polygons directly behind
    each detected front lens disc so eyes are visible through double-sided lenses.
    """
    n_verts = len(vertices)
    if n_verts == 0 or not polygons or len(poly_normals) != len(polygons):
        return None

    eye_y = 0.5 * (eye_l[1] + eye_r[1])
    eye_z = 0.5 * (eye_l[2] + eye_r[2])

    islands = _connected_islands(n_verts, polygons)
    candidates: list[_CandidateIsland] = []

    for verts, polys in islands:
        n_v = len(verts)
        n_p = len(polys)
        # Filled lens discs have interior triangulation (polys > verts); hollow
        # wire rims have polys <= verts.
        if n_p <= n_v or n_v < 8:
            continue

        xs = [vertices[vi][0] for vi in verts]
        ys = [vertices[vi][1] for vi in verts]
        zs = [vertices[vi][2] for vi in verts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        min_z, max_z = min(zs), max(zs)
        cx = sum(xs) / n_v
        cy = sum(ys) / n_v
        cz = sum(zs) / n_v

        dy = eye_y - cy
        if not (LENS_MIN_DY <= dy <= LENS_MAX_DY):
            continue
        if abs(cz - eye_z) > LENS_MAX_DZ:
            continue
        if not (LENS_MIN_X <= abs(cx) <= LENS_MAX_X):
            continue

        span_x = max_x - min_x
        span_y = max_y - min_y
        span_z = max_z - min_z
        if not (LENS_MIN_SPAN_X <= span_x <= LENS_MAX_SPAN_X):
            continue
        if not (LENS_MIN_SPAN_Z <= span_z <= LENS_MAX_SPAN_Z):
            continue
        if span_y > LENS_MAX_SPAN_Y:
            continue

        mean_ny = sum(poly_normals[pi][1] for pi in polys) / n_p
        if abs(mean_ny) < LENS_MIN_ABS_NY:
            continue

        candidates.append(
            _CandidateIsland(
                verts=tuple(verts),
                polys=tuple(polys),
                cx=cx,
                cy=cy,
                cz=cz,
                min_x=min_x,
                max_x=max_x,
                min_y=min_y,
                max_y=max_y,
                min_z=min_z,
                max_z=max_z,
                mean_ny=mean_ny,
            )
        )

    if len(candidates) < 2:
        return None

    # Pair symmetric left (+X) and right (-X) lens discs with matching normal sign.
    lefts = [c for c in candidates if c.cx > 0.0]
    rights = [c for c in candidates if c.cx < 0.0]
    matched: list[_CandidateIsland] = []
    used_right: set[int] = set()

    for left in lefts:
        best_idx = -1
        best_err = float("inf")
        for ri, right in enumerate(rights):
            if ri in used_right:
                continue
            if (left.mean_ny < 0.0) != (right.mean_ny < 0.0):
                continue
            if abs(len(left.polys) - len(right.polys)) > max(4, int(0.15 * len(left.polys))):
                continue
            dx = abs(left.cx + right.cx)
            dy = abs(left.cy - right.cy)
            dz = abs(left.cz - right.cz)
            if dx <= LENS_SYMMETRY_TOL_X and dy <= LENS_SYMMETRY_TOL_YZ and dz <= LENS_SYMMETRY_TOL_YZ:
                err = dx + dy + dz
                if err < best_err:
                    best_err = err
                    best_idx = ri
        if best_idx >= 0:
            used_right.add(best_idx)
            matched.append(left)
            matched.append(rights[best_idx])

    # Require at least one front-facing symmetric pair (ny < 0).
    front_matched = [c for c in matched if c.mean_ny < 0.0]
    if not front_matched:
        return None

    selected_polys: set[int] = set()
    for island in matched:
        selected_polys.update(island.polys)

    # When lenses do not have a welded back-face disc island, capture unwelded
    # back-face lens triangles (small disconnected islands with ny > +0.85,
    # e.g. Romanov's 1-poly back-face triangles) sitting strictly inside a
    # matched front lens's (X, Z) box and within a few mm behind it in Y.
    has_welded_back = any(c.mean_ny > 0.0 for c in matched)
    if not has_welded_back:
        small_island_polys = {pi for _v, ps in islands if len(ps) <= 4 for pi in ps}
        for pi in small_island_polys:
            if pi in selected_polys:
                continue
            poly = polygons[pi]
            if not poly or poly_normals[pi][1] < LENS_MIN_ABS_NY:
                continue
            inv_n = 1.0 / len(poly)
            px = sum(vertices[vi][0] for vi in poly) * inv_n
            py = sum(vertices[vi][1] for vi in poly) * inv_n
            pz = sum(vertices[vi][2] for vi in poly) * inv_n
            for front in front_matched:
                if (
                    front.min_x <= px <= front.max_x
                    and front.min_z <= pz <= front.max_z
                    and front.min_y <= py <= front.max_y + LENS_BACKFACE_MAX_DY
                ):
                    selected_polys.add(pi)
                    break

    style = eyewear_style_for(agent_key, material_names)
    return LensClassification(polygon_indices=tuple(sorted(selected_polys)), style=style)
