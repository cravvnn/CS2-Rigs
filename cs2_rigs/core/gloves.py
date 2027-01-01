"""Glove finishes: which glove model a finish is for, and the textures it paints. No Blender imports here.

Gloves use the game's `csgo_customglove` compositing shader, which has two
generations controlled by `F_BACKWARDS_COMPATIBILITY`:

- Generation 1 (`F_BACKWARDS_COMPATIBILITY = 0`, 72 older finishes): a layer mask
  blends four textile layers (`g_tDetail1..4`, `g_tGrunge1..4`, detail/damage
  normals) and stores a 3-bit tint index in alpha that picks from eight sRGB
  tints (`g_vColorTint1..8`) and an optional pattern (`g_tPattern`).
- Generation 2 (`F_BACKWARDS_COMPATIBILITY = 1`, 22 newer finishes): a layer id
  texture blends four height-blended surface/substrate layers with colour
  correction matrices, burnishing, damage bevels, grime, tint-id palettes and
  optional dyed or painted patterns.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass

import numpy as np

from . import composite
from .composite import fit, linear_to_srgb, luma, mix, sample, saturate, smoothstep, srgb_to_linear

VERSION = 4  # raise when results change, so textures composed earlier are not reused
SEPARATOR = " | "
RECIPE_FOLDER = "gloves/paints/"
LAYERS = 4
TINTS = 8

# 9-tap Gaussian kernel from csgo_customglove (Source1 layout) for tint-mask anti-aliasing.
_TINT_KERNEL = (
    (0.0, 0.0, 0.3197279),
    (-1.0, -1.0, 0.0510204),
    (-1.0, 0.0, 0.1190476),
    (-1.0, 1.0, 0.0510204),
    (0.0, -1.0, 0.1190476),
    (0.0, 1.0, 0.1190476),
    (1.0, -1.0, 0.0510204),
    (1.0, 0.0, 0.1190476),
    (1.0, 1.0, 0.0510204),
)
_CORNER_OFFSETS = ((-1.0, -1.0), (-1.0, 1.0), (1.0, 1.0), (1.0, -1.0))
_GRID_3X3 = (
    (-1.0, -1.0), (0.0, -1.0), (1.0, -1.0),
    (-1.0, 0.0),  (0.0, 0.0),  (1.0, 0.0),
    (-1.0, 1.0),  (0.0, 1.0),  (1.0, 1.0),
)
_TEXTILE_LEVELS = np.array((0.045, -1.4427 * math.log(0.4), 1.0), dtype=np.float32)
_METALLIC_TEXTILE_LEVELS = np.array((0.08, -1.4427 * math.log(0.4), 0.92), dtype=np.float32)
_DEFAULT_TINTS = (
    (0.15, 0.11, 0.08),
    (0.23, 0.16, 0.26),
    (0.16, 0.16, 0.28),
    (0.20, 0.30, 0.30),
    (0.09, 0.16, 0.10),
    (0.29, 0.26, 0.11),
    (0.32, 0.22, 0.12),
    (0.21, 0.12, 0.09),
)
_LUMA_30_59_11 = np.array((0.30, 0.59, 0.11), dtype=np.float32)
_GRAY_AXIS = np.float32(0.577)
SHEEN_SCALE = 0.667  # the shader's g_flSheenScale when a finish leaves it out

# item name in items_game.txt -> (name shown, model that wears the finish)
GLOVES = {
    "studded_bloodhound_gloves": ("Bloodhound Gloves", "agents/models/shared/arms/glove_bloodhound/glove_bloodhound.vmdl_c"),
    "studded_brokenfang_gloves": ("Broken Fang Gloves", "agents/models/shared/arms/glove_brokenfang/glove_brokenfang.vmdl_c"),
    "studded_hydra_gloves": ("Hydra Gloves", "agents/models/shared/arms/glove_hydra/glove_hydra.vmdl_c"),
    "leather_handwraps": ("Hand Wraps", "agents/models/shared/arms/glove_handwrap/glove_handwrap.vmdl_c"),
    "motorcycle_gloves": ("Moto Gloves", "agents/models/shared/arms/glove_motorcycle/glove_motorcycle.vmdl_c"),
    "slick_gloves": ("Driver Gloves", "agents/models/shared/arms/glove_slick/glove_slick.vmdl_c"),
    "specialist_gloves": ("Specialist Gloves", "agents/models/shared/arms/glove_specialist/glove_specialist.vmdl_c"),
    "sporty_gloves": ("Sport Gloves", "agents/models/shared/arms/glove_sporty/glove_sporty.vmdl_c"),
}


def glove_item(kit) -> str:
    """The glove a finish is offered on, or '' when it is not a glove finish."""
    return next((item for item in kit.weapons if item in GLOVES), "")


def is_glove_kit(kit) -> bool:
    return bool(glove_item(kit))


def glove_kits(kits) -> list:
    """Glove finishes, sorted by glove and then by name."""
    found = [kit for kit in kits if is_glove_kit(kit)]
    return sorted(found, key=lambda kit: (GLOVES[glove_item(kit)][0], kit.label, kit.id))


def label(kit) -> str:
    """'Sport Gloves | Vice'."""
    return f"{GLOVES[glove_item(kit)][0]}{SEPARATOR}{kit.label}"


def model_path(kit) -> str:
    return GLOVES[glove_item(kit)][1]


def recipe_for(kit, recipes) -> str | None:
    """The recipe of a glove finish in `recipes`, or None when the game has none for it.

    Newer finishes name their recipe. Older ones have one next to their paint
    material, called after the finish.
    """
    named = kit.fields.get("composite_material_path", "")
    if named:
        return named if named in recipes else None
    path = f"{RECIPE_FOLDER}{kit.name}.vcompmat"
    return path if path in recipes else None


def is_left(material_name: str) -> bool:
    """Whether a glove material is for the left hand, going by the game's file name ('..._left.vmat')."""
    return os.path.basename(material_name).removesuffix(".vmat").endswith("_left")


def attributes(left: bool) -> dict:
    """What the game's glove materials say about their hand: the left one has 'left', the right one a seed offset."""
    return {"left": 1} if left else {"seed_offset": 1}


def generation(values: dict) -> int:
    """1 for Source1-layout finishes (`g_tLayerMask`), 2 for Source2 height-blended finishes (`g_tLayerId`)."""
    return 2 if "g_tLayerId" in values else 1


def _uses_pattern_gen2(values: dict) -> bool:
    if "F_PATTERN" in values:
        return bool(values["F_PATTERN"])
    return any(values.get(f"g_bId{i}Pattern") for i in range(1, TINTS + 1))


def texture_names(values: dict) -> list[str]:
    """The textures of a resolved finish that `compose` reads, by shader name."""
    if generation(values) == 2:
        names = ["g_tLayerId", "g_tTintId", "g_tObjectProperties", "g_tNormal"]
        names += [
            f"g_t{kind}{i}"
            for i in range(1, LAYERS + 1)
            for kind in ("Surface", "SurfaceNormal", "SurfaceProperties", "Substrate", "SubstrateNormal", "SubstrateProperties", "Damage", "Grime")
        ]
        if _uses_pattern_gen2(values):
            names.append("g_tPattern")
            if values.get("F_PATTERN_PAINT"):
                names.append("g_tPatternProperties")
    else:
        names = ["g_tLayerMask", "g_tSurface", "g_tNoise", "g_tNormal"]
        names += [
            f"g_t{kind}{i}"
            for i in range(1, LAYERS + 1)
            for kind in ("Detail", "Grunge", "DetailNormal", "DamageNormal")
        ]
        if values.get("F_PATTERN"):
            names.append("g_tPattern")
    return [name for name in names if values.get(name)]


def raw_texture_names(values: dict) -> set[str]:
    """Shader texture names that must be exported with `--texture_decode_flags none`.

    Generation-2 surface and substrate normal maps use `HemiOctAnisoRoughness`
    (R=roughX, G=octY, B=roughY, A=octW), which Source2Viewer's automatic
    decoder misreads as `HemiOctIsoRoughness` (RG normal + B roughness).
    """
    if generation(values) != 2:
        return set()
    return {f"g_t{kind}{i}" for i in range(1, LAYERS + 1) for kind in ("SurfaceNormal", "SubstrateNormal") if values.get(f"g_t{kind}{i}")}


CLOTH_PROPERTIES = ("g_fDetailCloth", "g_fDamageCloth")
ANISOTROPY_PROPERTIES = ("g_fDetailAnisotropyScalar", "g_fDamageBevelAnisotropy")
LAYER_MATERIAL_KEY = "layer_name_{index}"


def layer_materials(values: dict) -> dict[int, str]:
    """The textile material behind each of a glove finish's four layers.

    A paint material names the textile it was composed from in `layer_name_1`
    .. `layer_name_4` string attributes; those materials carry the cloth and
    anisotropy switches the layer is shaded with.
    """
    found: dict[int, str] = {}
    for index in range(1, LAYERS + 1):
        path = values.get(LAYER_MATERIAL_KEY.format(index=index))
        if isinstance(path, str) and path:
            found[index] = path.replace("\\", "/").removesuffix("_c")
    return found


def _layer_number(material: dict, base: str) -> float | None:
    """One property from a textile material: the layer it feeds is always layer 1 there."""
    for suffix in (1, ""):
        value = material.get(f"{base}{suffix}")
        if value is not None:
            try:
                return float(value[0] if isinstance(value, (tuple, list)) else value)
            except (TypeError, ValueError):
                return None
    return None


def apply_layer_materials(values: dict, materials: dict) -> dict:
    """Fold each layer's textile cloth and anisotropy into a resolved glove finish.

    The paint material stores its own layer values, but cloth is authored on the
    textile material and Valve's composed paints leave the paint copy at zero.
    A textile that says a layer is cloth therefore supplies the value when the
    paint does not already ask for cloth; an explicit non-zero paint value wins.
    """
    out = dict(values)
    for index, path in layer_materials(values).items():
        material = materials.get(path)
        if not isinstance(material, dict):
            continue
        for base in CLOTH_PROPERTIES:
            key = f"{base}{index}"
            source = _layer_number(material, base)
            if source is not None and source > 0.0 and float(out.get(key, 0.0) or 0.0) <= 0.0:
                out[key] = source
        for base in ANISOTROPY_PROPERTIES:
            key = f"{base}{index}"
            if key not in out:
                source = _layer_number(material, base)
                if source is not None:
                    out[key] = source
        if material.get("F_ANISOTROPIC_GLOSS"):
            out["F_ANISOTROPIC_GLOSS"] = 1
        if "g_flSheenScale" not in out:
            source = _layer_number(material, "g_flSheenScale")
            if source is not None:
                out["g_flSheenScale"] = source
    return out


@dataclass(frozen=True)
class Sheen:
    """The soft cloth lobe a glove finish asks for, from its own material values."""

    enabled: bool
    cloth_mode: bool
    sheen_scale: float
    weight: float
    coat: float
    anisotropy: float

    @property
    def coat_roughness(self) -> float:
        return 0.42 if self.enabled else 0.0


def shader_sheen(values: dict) -> Sheen:
    """Read a glove finish's sheen, coat and anisotropy strengths.

    `g_flSheenScale` is the same scale the game multiplies the sheen colour by
    (`sqrt(albedo) * g_flSheenScale`). Its usual range is 0.292-2.5, so a scale
    of about 2 fills the sheen lobe. Coat is only added where the finish is
    drawn with cloth shading, and anisotropy only where the finish or one of
    its textiles enables `F_ANISOTROPIC_GLOSS` or authors a layer anisotropy.
    """
    cloth_mode = bool(values.get("F_CLOTH_SHADING"))
    scale = max(0.0, _number(values, "g_flSheenScale", SHEEN_SCALE))
    weight = min(1.0, scale / 2.0) if cloth_mode else 0.0
    coat = min(0.08, max(0.0, (scale - 1.0) * 0.06)) if cloth_mode else 0.0
    scalars = [abs(_number(values, f"{base}{index}", 0.0)) for base in ANISOTROPY_PROPERTIES for index in range(1, LAYERS + 1)]
    strongest = min(1.0, max(scalars, default=0.0))
    if values.get("F_ANISOTROPIC_GLOSS"):
        anisotropy = 0.55 + 0.45 * strongest
    else:
        anisotropy = 0.45 * strongest
    return Sheen(
        enabled=cloth_mode and weight > 0.0,
        cloth_mode=cloth_mode,
        sheen_scale=round(scale, 4),
        weight=round(weight, 4),
        coat=round(coat, 4),
        anisotropy=round(min(0.9, anisotropy), 4),
    )


def _number(params, name, default=0.0) -> float:
    value = params.get(name, default)
    if isinstance(value, (tuple, list)):
        value = value[0] if value else default
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _vector(params, name, default=(1.0, 1.0, 1.0)):
    value = params.get(name)
    if not isinstance(value, (tuple, list)) or len(value) < len(default):
        return np.asarray(default, dtype=np.float32)
    return np.asarray(value[: len(default)], dtype=np.float32)


def _with_alpha(image):
    if image.shape[-1] == 3:
        return np.concatenate((image, np.ones_like(image[..., :1])), axis=-1)
    return image


def _linear_rgba(image):
    """Apply `SrgbRead(true)`: linearise RGB while keeping alpha untouched."""
    image = _with_alpha(image)
    return np.concatenate((srgb_to_linear(image[..., :3]), image[..., 3:4].astype(np.float32)), axis=-1)


def _point_sample(image, u, v):
    """Nearest-texel wrap lookup, matching `g_sPoint`."""
    height, width = image.shape[:2]
    x = np.floor(u * np.float32(width)).astype(np.int32)
    y = np.floor(v * np.float32(height)).astype(np.int32)
    if width & (width - 1) == 0:
        x &= np.int32(width - 1)
    else:
        x %= np.int32(width)
    if height & (height - 1) == 0:
        y &= np.int32(height - 1)
    else:
        y %= np.int32(height)
    return image[y, x]


def _normalize(v, eps: float = 1e-7):
    length = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(length, np.float32(eps))


def _decode_normal(image):
    """Tangent-space unit normal from an auto-decoded RGB normal texture."""
    return _normalize(image[..., :3] * np.float32(2.0) - np.float32(1.0))


def _decode_hemioct_aniso(rgba):
    """Decode raw `HemiOctAnisoRoughness` into unit normal `(x, y, z)` and `(rough_x, rough_y)`."""
    ox = (rgba[..., 3] + rgba[..., 1]) - np.float32(1.0039216)
    oy = rgba[..., 3] - rgba[..., 1]
    oz = np.float32(1.0) - np.abs(ox) - np.abs(oy)
    normal = _normalize(np.stack((ox, oy, oz), axis=-1))
    rough = np.stack((rgba[..., 0], rgba[..., 2]), axis=-1)
    return normal, rough


def _mix4(a, b, c, d, mr, mg, mb):
    """Sequential four-layer blend matching `mix(mix(mix(a, b, r), c, g), d, b)`."""
    ndim = max(np.asarray(x).ndim for x in (a, b, c, d))
    if ndim == 1 or ndim > mr.ndim:
        mr, mg, mb = mr[..., None], mg[..., None], mb[..., None]
    return mix(mix(mix(a, b, mr), c, mg), d, mb)


def _dfdx(arr):
    return np.roll(arr, -1, axis=1) - arr


def _dfdy(arr):
    return np.roll(arr, -1, axis=0) - arr


def _xform_gen1(rotation_deg: float, scale: float, offset) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Exact Source1 glove UV transform from `csgo_customglove.vfx`."""
    angle = rotation_deg * 3.14159 / 180.0
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    half = 0.5 / (scale if scale != 0.0 else 1.0)
    v5, v6 = math.cos(-angle), math.sin(-angle)
    v7 = half * v5 - half * v6
    v8 = v7 * v6 + half * v5
    row0 = (cos_a * scale, -sin_a * scale, scale * cos_a * v7 - scale * sin_a * v8 + (float(offset[0]) - 0.5))
    row1 = (sin_a * scale, cos_a * scale, scale * sin_a * v7 + scale * cos_a * v8 + (float(offset[1]) - 0.5))
    return row0, row1


def _xform_gen2(rotation_deg: float, scale, offset, center=(0.5, 0.5)) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Exact Source2 glove UV transform from `csgo_customglove.vfx` VS expressions."""
    angle = rotation_deg * 3.1415927 / 180.0
    cos_a, sin_a = math.cos(angle), math.sin(angle)
    sx, sy = float(scale[0]), float(scale[1])
    cx, cy = float(center[0]), float(center[1])
    ox, oy = float(offset[0]), float(offset[1])
    row0 = (cos_a * sx, -sin_a * sy, cx + ox + sin_a * cy - cos_a * cx)
    row1 = (sin_a * sx, cos_a * sy, cy + oy - (sin_a * cx + cos_a * cy))
    return row0, row1


def _apply_xform(rows, u, v):
    (a, b, c), (d, e, f) = rows
    return a * u + b * v + c, d * u + e * v + f


def _adjust_saturation(base_rgb, hue_src, amount, target_luma=None):
    """Exact saturation adjustment from `csgo_customglove` (Source1 layout)."""
    base_luma = luma(base_rgb) if target_luma is None else target_luma
    hue_luma = luma(hue_src)
    v = _normalize(hue_src * hue_luma[..., None]) - _GRAY_AXIS
    sat_hue = saturate(_normalize(v) * np.float32(2.0) + np.float32(1.0))
    sat_luma = np.maximum(luma(sat_hue), np.float32(1e-6))
    boosted = sat_hue * (base_luma / sat_luma)[..., None]
    factor = saturate(amount * np.power(np.abs(np.sum(v * _GRAY_AXIS, axis=-1)), np.float32(0.2)))
    pos = mix(base_rgb, boosted, factor[..., None])
    neg = mix(base_rgb, luma(base_rgb)[..., None], (-amount)[..., None])
    return np.where((amount > 0.0)[..., None], pos, neg)


def _luminance_rotation() -> tuple[np.ndarray, np.ndarray]:
    """Normalized Rec.709 luminance axis and row-vector rotation taking it to +Z."""
    lum = composite.LUMA / np.linalg.norm(composite.LUMA)
    axis = np.cross(lum, np.array((0.0, 0.0, 1.0), dtype=np.float32))
    sin_a = float(np.linalg.norm(axis))
    cos_a = float(lum[2])
    axis = axis / max(sin_a, 1e-7)
    x, y, z = float(axis[0]), float(axis[1]), float(axis[2])
    omc = 1.0 - cos_a
    # Row-vector axis-angle rotation (matches System.Numerics.Matrix4x4.CreateFromAxisAngle).
    rot = np.array(
        (
            (cos_a + x * x * omc, x * y * omc + z * sin_a, x * z * omc - y * sin_a, 0.0),
            (x * y * omc - z * sin_a, cos_a + y * y * omc, y * z * omc + x * sin_a, 0.0),
            (x * z * omc + y * sin_a, y * z * omc - x * sin_a, cos_a + z * z * omc, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        ),
        dtype=np.float32,
    )
    return lum.astype(np.float32), rot


_LUM_NORM, _LUM_ROT = _luminance_rotation()


def _translate4(v) -> np.ndarray:
    m = np.eye(4, dtype=np.float32)
    m[3, :3] = v
    return m


def _scale4(v) -> np.ndarray:
    m = np.eye(4, dtype=np.float32)
    m[0, 0], m[1, 1], m[2, 2] = v[0], v[1], v[2]
    return m


def matrix_color_correct2(contrast: float, saturation: float, brightness: float, pivot) -> np.ndarray:
    """Row-vector 4x4 colour correction matrix matching Source 2 `MatrixColorCorrect2`."""
    pivot = np.asarray(pivot, dtype=np.float32)[:3]
    lum_scale = _scale4(_LUM_NORM)
    inv_lum_scale = _scale4(1.0 / _LUM_NORM)
    res = _translate4(-pivot) @ _scale4((contrast, contrast, contrast)) @ _translate4(pivot)
    res = res @ _scale4((brightness, brightness, brightness))
    res = res @ lum_scale @ _LUM_ROT @ _scale4((saturation, saturation, 1.0)) @ _LUM_ROT.T @ inv_lum_scale
    return res.astype(np.float32)


def matrix_color_tint2(rgb, strength: float = 1.0) -> np.ndarray:
    """Row-vector 4x4 luminance-preserving tint matrix matching Source 2 `MatrixColorTint2`."""
    rgb = np.asarray(rgb, dtype=np.float32)[:3]
    hi, lo = float(rgb.max()), float(rgb.min())
    sat = 0.0 if hi == 0.0 else (hi - lo) / hi
    lum_scale = _scale4(_LUM_NORM)
    inv_lum_scale = _scale4(1.0 / _LUM_NORM)
    gray = (np.array((rgb[0], rgb[1], rgb[2], 1.0), dtype=np.float32) @ (lum_scale @ _LUM_ROT))[:3]
    desat_xy = 1.0 - sat
    sat_factor = 1.0 - sat * sat * strength
    res = lum_scale @ _LUM_ROT
    res = res @ _translate4((-gray[0], -gray[1], 0.0))
    res = res @ _scale4((desat_xy, desat_xy, sat_factor))
    res = res @ _translate4((gray[0], gray[1], (1.0 - sat_factor) * gray[2]))
    res = res @ _LUM_ROT.T @ inv_lum_scale
    return res.astype(np.float32)


def color_adjust_matrix(tint, contrast: float, saturation: float, brightness: float, avg_rgb) -> np.ndarray:
    """Combined row-vector colour adjust matrix `MatrixMultiply(MatrixColorTint2, MatrixColorCorrect2)`."""
    return (matrix_color_correct2(contrast, saturation, brightness, avg_rgb) @ matrix_color_tint2(tint, 1.0)).astype(np.float32)


def _apply_weighted_matrix(rgb, matrices, weights):
    """Apply a layer-weighted sum of `(4, 4)` row-vector colour matrices without allocating `(H, W, 4, 4)`."""
    out = np.zeros_like(rgb)
    for mat, w in zip(matrices, weights):
        if mat is None:
            continue
        out += (rgb @ mat[:3, :3] + mat[3, :3]) * w[..., None]
    return out


def _tint_by_luma_gen2(adjusted_rgb, tint_rgb, tint_a, metalness):
    """Exact Source2 tint-application curve from `csgo_customglove` (`F_BACKWARDS_COMPATIBILITY=1`)."""
    hi = np.maximum(tint_rgb[..., 0], np.maximum(tint_rgb[..., 1], tint_rgb[..., 2]))
    lo = np.minimum(tint_rgb[..., 0], np.minimum(tint_rgb[..., 1], tint_rgb[..., 2]))
    sat = np.where(hi == 0.0, np.float32(0.0), (hi - lo) / np.maximum(hi, np.float32(1e-7)))
    tl = luma(tint_rgb)
    cl = np.maximum(adjusted_rgb @ _LUMA_30_59_11, np.float32(0.001))
    low_lim = mix(np.float32(0.03), np.float32(0.134), metalness) / cl
    high_lim = mix(np.float32(0.90), np.float32(0.98), metalness) / cl
    luma_scale = mix(np.float32(1.0), np.minimum(np.maximum(np.float32(1.0) + np.float32(4.0) * (tl - np.float32(0.5)), low_lim), high_lim), tint_a)
    v = _normalize(tint_rgb) - _GRAY_AXIS
    sat_hue = saturate(_normalize(v) * np.float32(2.0) + np.float32(1.0))
    sat_luma = np.maximum(luma(sat_hue), np.float32(1e-6))
    hue_col = sat_hue * (tl / sat_luma)[..., None]
    hue_blend = saturate(sat * np.power(np.abs(np.sum(v * _GRAY_AXIS, axis=-1)), np.float32(0.2))) * tint_a
    tinted = mix(adjusted_rgb * luma_scale[..., None], hue_col, hue_blend[..., None])
    return np.where((tl > 0.0)[..., None], tinted, adjusted_rgb)


def _emboss_normal(height_field, strength, size: int, has_halo: bool = False):
    """Tangent-space height-gradient normal from `cross(dFdy(pos), dFdx(pos))`."""
    inv = np.float32(1.0 / max(size, 1))
    if has_halo:
        dh_dx = _dfdx(height_field[:-1])
        dh_dy = height_field[1:] - height_field[:-1]
        strength = strength[:-1]
    else:
        dh_dx = _dfdx(height_field)
        dh_dy = _dfdy(height_field)
    n = _normalize(np.stack((-dh_dx, dh_dy, np.full_like(dh_dx, inv)), axis=-1))
    base = np.zeros_like(n)
    base[..., 2] = 1.0
    return _normalize(mix(base, base + n, strength[..., None]))


def _fit_rows(image, size: int, row_indices: np.ndarray, u: np.ndarray, v: np.ndarray):
    """Rows `row_indices` of `fit(image, size)` without materializing the full frame."""
    h, w = image.shape[:2]
    if h == size and w == size:
        return image[row_indices]
    factor = 1
    while h >= 2 * size and w >= 2 * size and h % 2 == 0 and w % 2 == 0:
        h //= 2
        w //= 2
        factor *= 2
    if factor > 1 and h == size and w == size:
        offsets = np.arange(factor, dtype=np.int32)
        src_rows = (row_indices[:, None] * factor + offsets[None, :]).reshape(-1)
        sub = image[src_rows]
        steps = factor.bit_length() - 1
        for _ in range(steps):
            sub = (sub[0::2, 0::2] + sub[1::2, 0::2] + sub[0::2, 1::2] + sub[1::2, 1::2]) * np.float32(0.25)
        return sub
    if factor > 1:
        src = image
        steps = factor.bit_length() - 1
        for _ in range(steps):
            src = (src[0::2, 0::2] + src[1::2, 0::2] + src[0::2, 1::2] + src[1::2, 1::2]) * np.float32(0.25)
        return composite._sample_st(src, u, v, composite.CLAMP, composite.CLAMP)
    return composite._sample_st(image, u, v, composite.CLAMP, composite.CLAMP)


_STRIP_ROWS = 32


def compose(values: dict, textures: dict, size: int, wear: float = 0.0) -> dict:
    """Colour, roughness, metalness, normal and occlusion for one glove of one finish.

    `values` is the resolved finish (shader values by their game names, textures
    as package paths) and `textures` maps the names `texture_names` lists to
    images. Returns `colour` (sRGB encoded), `roughness`, `metalness`,
    `occlusion`, `normal` (tangent-space RGB in `[0, 1]`), `cloth` and
    `sheen` (see `sheen`), sized `size`, with row 0 at the top.
    """
    wear = float(min(max(wear, 0.0), 1.0))
    shape = (size, size)
    out = {
        "colour": np.empty(shape + (3,), dtype=np.float32),
        "roughness": np.empty(shape, dtype=np.float32),
        "metalness": np.empty(shape, dtype=np.float32),
        "normal": np.empty(shape + (3,), dtype=np.float32),
        "occlusion": np.empty(shape, dtype=np.float32),
        "cloth": np.empty(shape, dtype=np.float32),
        "sheen": np.empty(shape + (3,), dtype=np.float32),
    }
    build = _newer_tiled if generation(values) == 2 else _older_tiled
    build(values, textures, size, wear, out)
    return out


def _write_strip_out(values: dict, out: dict, y0: int, y1: int, colour, rough, metal, normal, occlusion, cloth) -> None:
    shape = (y1 - y0, out["roughness"].shape[1])
    colour = np.broadcast_to(colour, shape + (3,))
    cloth_out, tint = sheen(values, colour, np.broadcast_to(cloth, shape))
    out["colour"][y0:y1] = linear_to_srgb(colour)
    out["roughness"][y0:y1] = saturate(np.broadcast_to(rough, shape))
    out["metalness"][y0:y1] = saturate(np.broadcast_to(metal, shape))
    out["normal"][y0:y1] = saturate(np.broadcast_to(normal, shape + (3,)) * np.float32(0.5) + np.float32(0.5))
    out["occlusion"][y0:y1] = saturate(np.broadcast_to(occlusion, shape))
    out["cloth"][y0:y1] = cloth_out
    out["sheen"][y0:y1] = tint


def sheen(values: dict, colour, cloth):
    """Where a glove is cloth, and the colour of its sheen there.

    Finishes with `F_CLOTH_SHADING` are drawn by the game's character shader
    in cloth mode: where the cloth mask is set, the usual specular gives way to
    a velvety sheen coloured `sqrt(albedo) * g_flSheenScale`. Takes the linear
    colour and returns the mask and the (linear) sheen colour.
    """
    if not values.get("F_CLOTH_SHADING"):
        cloth = np.zeros_like(cloth)
    scale = np.float32(_number(values, "g_flSheenScale", SHEEN_SCALE))
    tint = saturate(np.sqrt(np.maximum(colour, np.float32(0.0))) * scale)
    return saturate(cloth).astype(np.float32), tint.astype(np.float32)


def _older_tiled(p, textures, size, wear, out, strip_rows: int | None = None):
    """Source1-layout glove shader (`csgo_customglove`, `F_BACKWARDS_COMPATIBILITY = 0`), strip-tiled."""
    if strip_rows is None:
        strip_rows = _STRIP_ROWS
    centres = (np.arange(size, dtype=np.float32) + np.float32(0.5)) / np.float32(size)
    raw_mask = _with_alpha(textures["g_tLayerMask"])
    mask_a = np.ascontiguousarray(raw_mask[..., 3])
    mask_rgb_tex = composite._pre_downsample(raw_mask, size)
    surface_tex = composite._pre_downsample(_with_alpha(textures["g_tSurface"]), size) if "g_tSurface" in textures else None
    base_n_tex = composite._pre_downsample(textures.get("g_tNormal"), size)

    wear_prog = np.float32(wear ** max(_number(p, "g_fWearExponent", 1.0), 0.05))
    flip = -1.0 if p.get("g_bFlipFixup") else 1.0

    bp = [np.float32(_number(p, f"g_fDetailBlackPoint{i}", 0.047)) for i in range(1, LAYERS + 1)]
    detail_flats = [composite._prepare_flat(_with_alpha(textures[f"g_tDetail{i}"])) if f"g_tDetail{i}" in textures else None for i in range(1, LAYERS + 1)]

    grunge_rot = _number(p, "g_fGrungeTexCoordRotation", 0.0)
    grunge_scale = _number(p, "g_fGrungeTexCoordScale", 2.5)
    grunge_offset = _vector(p, "g_fGrungeTexCoordOffset", (0.0, 0.0))
    grunge_xform = _xform_gen1(grunge_rot, grunge_scale, grunge_offset)
    grunge_rot_xform = _xform_gen1(-grunge_rot, 1.0, (0.0, 0.0))
    grunge_lin = [_linear_rgba(textures[f"g_tGrunge{i}"]) if f"g_tGrunge{i}" in textures else None for i in range(1, LAYERS + 1)]
    grunge_flats = [composite._prepare_flat(img) if img is not None else None for img in grunge_lin]
    grunge_alpha_flats = [composite._prepare_flat(img[..., 3:4]) if img is not None else None for img in grunge_lin]
    noise_flat = composite._prepare_flat(_linear_rgba(textures["g_tNoise"])) if "g_tNoise" in textures else None

    detail_n_flats = [composite._prepare_flat(textures[f"g_tDetailNormal{i}"]) if f"g_tDetailNormal{i}" in textures else None for i in range(1, LAYERS + 1)]
    damage_n_flats = [composite._prepare_flat(textures[f"g_tDamageNormal{i}"]) if f"g_tDamageNormal{i}" in textures else None for i in range(1, LAYERS + 1)]

    blur = np.float32(_number(p, "g_fColorMaskBlur", 2.0) / 1024.0)
    palette_srgb = [_vector(p, f"g_vColorTint{i}", _DEFAULT_TINTS[i - 1])[:3] for i in range(1, TINTS + 1)]
    palette_arr = np.asarray(palette_srgb, dtype=np.float32)
    palette_kw = [palette_arr * np.float32(kw) for _ox, _oy, kw in _TINT_KERNEL]
    has_pattern = bool(p.get("F_PATTERN")) and "g_tPattern" in textures
    pat_mode = int(_number(p, "g_nPatternMode", 0))
    replace_idx = min(max(int(_number(p, "g_nPatternReplaceIndex", 1)) - 1, 0), TINTS - 1)
    need_pat_mask = has_pattern and pat_mode not in (1, 3)

    paint_thickness = np.float32(_number(p, "g_fPaintThickness", 1.0))
    pat_rot = _number(p, "g_fPatternTexCoordRotation", 0.0)
    pat_scale = _number(p, "g_fPatternTexCoordScale", 2.5)
    pat_offset = _vector(p, "g_fPatternTexCoordOffset", (0.0, 0.0))
    pat_xform = _xform_gen1(-pat_rot if flip < 0.0 else pat_rot, pat_scale, pat_offset)
    pat_rot_xform = _xform_gen1(pat_rot if flip < 0.0 else -pat_rot, 1.0, (0.0, 0.0))
    pat_img = _with_alpha(textures["g_tPattern"]) if has_pattern else None
    pat_flat = composite._prepare_flat(pat_img) if has_pattern else None
    pat_h = pat_img.shape[0] if pat_img is not None else 1

    # Pre-read per-layer scalar/vec2 parameters once.
    p_detail_metal = [np.float32(_number(p, f"g_fDetailMetalness{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_dmg_levels = [_vector(p, f"g_vDamageLevels{i}", (0.0, 1.0)) for i in range(1, LAYERS + 1)]
    p_dmg_sat = [np.float32(_number(p, f"g_fDamageSaturation{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_dmg_edge_w = [np.float32(_number(p, f"g_fDamageNormalEdgeWidth{i}", 1.0)) for i in range(1, LAYERS + 1)]
    p_detail_grunge = [np.float32(_number(p, f"g_fDetailGrunge{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_grime_sat = [np.float32(_number(p, f"g_fGrimeSaturation{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_curv_power = [np.float32(_number(p, f"g_fCurvaturePower{i}", 1.0)) for i in range(1, LAYERS + 1)]
    p_detail_scale = [np.float32(_number(p, f"g_fDetailScale{i}", 4.0)) for i in range(1, LAYERS + 1)]
    p_detail_rough_c = [np.float32(_number(p, f"g_fDetailRoughnessContrast{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_detail_rough_b = [np.float32(_number(p, f"g_fDetailRoughnessBrightness{i}", 1.0)) for i in range(1, LAYERS + 1)]
    p_curv_wear_boost = [np.float32(_number(p, f"g_fCurvatureWearBoost{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_wear_bleach = [np.float32(_number(p, f"g_fWearBleaching{i}", 0.25)) for i in range(1, LAYERS + 1)]
    p_dmg_bleach = [np.float32(_number(p, f"g_fDamageBleaching{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_grime_bright = [np.float32(_number(p, f"g_fGrimeBrightness{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_dmg_bright = [np.float32(_number(p, f"g_fDamageBrightness{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_grunge_max = [np.float32(_number(p, f"g_fGrungeMax{i}", 1.0)) for i in range(1, LAYERS + 1)]
    p_norm_contrast = [np.float32(_number(p, f"g_fDetailNormalContrast{i}", 1.0)) for i in range(1, LAYERS + 1)]
    p_dmg_metal = [np.float32(_number(p, f"g_fDamageMetalness{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_dmg_edge_metal = [np.float32(_number(p, f"g_fDamageEdgeMetalness{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_dmg_rough_c = [np.float32(_number(p, f"g_fDamageRoughnessContrast{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_dmg_rough_b = [np.float32(_number(p, f"g_fDamageRoughnessBrightness{i}", 1.0)) for i in range(1, LAYERS + 1)]
    p_grunge_rough_b = [np.float32(_number(p, f"g_fGrungeRoughnessBrightness{i}", 0.8)) for i in range(1, LAYERS + 1)]
    p_dmg_edge_rough = [np.float32(_number(p, f"g_fDamageEdgeRoughness{i}", 0.8)) for i in range(1, LAYERS + 1)]
    p_detail_cloth = [np.float32(_number(p, f"g_fDetailCloth{i}", 0.0)) for i in range(1, LAYERS + 1)]
    p_dmg_cloth = [np.float32(_number(p, f"g_fDamageCloth{i}", 0.0)) for i in range(1, LAYERS + 1)]

    pat_detail_inf = np.float32(_number(p, "g_fPatternDetailInfluence", 0.0))
    paint_durability = np.float32(_number(p, "g_fPaintDurability", 0.5))
    pat_rough_bright = np.float32(_number(p, "g_fPatternRoughnessBrightness", 1.0))
    pat_metalness = np.float32(_number(p, "g_fPatternMetalness", 0.0))
    pat_indices = [min(max(int(i), 1), TINTS) - 1 for i in p.get("g_vPatternPaletteIndices", (5, 6, 7, 8))][:4]
    while len(pat_indices) < 4:
        pat_indices.append(0)

    def run_strip(y0: int, y1: int, has_halo: bool) -> None:
        sh = y1 - y0
        if has_halo:
            row_indices = np.arange(y0, y1 + 1, dtype=np.int32)
            row_indices[-1] %= size
        else:
            row_indices = np.arange(y0, y1, dtype=np.int32)
        h_ext = len(row_indices)
        shape_ext = (h_ext, size)
        shape = (sh, size)
        u_ext = np.broadcast_to(centres[None, :], shape_ext)
        v_ext = np.broadcast_to(centres[row_indices, None], shape_ext)

        mask = _fit_rows(mask_rgb_tex, size, row_indices, u_ext, v_ext)
        mr, mg, mb = mask[..., 0], mask[..., 1], mask[..., 2]

        # Which layers have non-zero weight anywhere in this strip.
        mb_lt1 = mb < 1.0
        mg_lt1 = mg < 1.0
        active = (
            bool(((mr < 1.0) & mg_lt1 & mb_lt1).any()),
            bool(((mr > 0.0) & mg_lt1 & mb_lt1).any()),
            bool(((mg > 0.0) & mb_lt1).any()),
            bool((mb > 0.0).any()),
        )

        def mix4_vals(vals, r=mr, g=mg, b=mb):
            return _mix4(vals[0], vals[1], vals[2], vals[3], r, g, b)

        detail_metal = mix4_vals(p_detail_metal)
        dmg_levels = mix4_vals(p_dmg_levels)
        curv_power = mix4_vals(p_curv_power)
        detail_scale = mix4_vals(p_detail_scale)
        detail_rough_contrast = mix4_vals(p_detail_rough_c)
        detail_rough_bright = mix4_vals(p_detail_rough_b)

        if surface_tex is not None:
            surface = _fit_rows(surface_tex, size, row_indices, u_ext, v_ext)
        else:
            surface = np.broadcast_to(np.array((0.5, 1.0, 0.0, 0.5), dtype=np.float32), shape_ext + (4,))
        curv_raw, ao_raw, bleach_mask, wear_mask = surface[..., 0], surface[..., 1], surface[..., 2], surface[..., 3]
        curv_pow = np.power(np.maximum(curv_raw, np.float32(0.0)), curv_power)

        du, dv = u_ext * detail_scale, v_ext * detail_scale
        default_detail = np.broadcast_to(np.array((0.5, 0.5, 1.0, 1.0), dtype=np.float32), shape_ext + (4,))
        details = []
        for idx in range(LAYERS):
            if not active[idx]:
                details.append(np.float32(0.0))
                continue
            df = detail_flats[idx]
            d = composite._sample_flat(*df, du, dv, composite.WRAP, composite.WRAP) if df is not None else default_detail.copy()
            d_xy = bp[idx] + d[..., :2] * (np.float32(1.0) - bp[idx])
            details.append(np.concatenate((d_xy, d[..., 2:4]), axis=-1))
        detail = _mix4(details[0], details[1], details[2], details[3], mr, mg, mb)
        del details
        detail_r = bp[0] + detail[..., 0] * (np.float32(1.0) - bp[0])
        detail_g = bp[0] + detail[..., 1] * (np.float32(1.0) - bp[0])
        detail_b = detail[..., 2]
        inv_gloss = np.float32(1.0) - detail[..., 3]
        del detail
        detail_rough = saturate((detail_rough_contrast * (inv_gloss * inv_gloss * np.float32(0.85) - np.float32(0.35)) + np.float32(0.5)) * detail_rough_bright)

        gu, gv = _apply_xform(grunge_xform, u_ext, v_ext)
        default_grunge = np.full(shape_ext + (4,), 0.5, dtype=np.float32)
        grunges = [
            (composite._sample_flat(*grunge_flats[idx], gu, gv, composite.WRAP, composite.WRAP) if grunge_flats[idx] is not None else default_grunge)
            if active[idx]
            else np.float32(0.0)
            for idx in range(LAYERS)
        ]
        grunge = _mix4(grunges[0], grunges[1], grunges[2], grunges[3], mr, mg, mb)
        del grunges
        grunge_rgb, grunge_a = grunge[..., :3], grunge[..., 3]
        del grunge

        # Pattern and tint need halo row only for detail_g_pat/wear_mask_adj/damage_detail -> compute on shape_ext.
        base_tint_srgb = np.zeros(shape_ext + (3,), dtype=np.float32)
        replace_weight = np.zeros(shape_ext, dtype=np.float32) if need_pat_mask else None
        for (ox, oy, kw), p_kw in zip(_TINT_KERNEL, palette_kw):
            sampled_a = _point_sample(mask_a, u_ext + np.float32(ox) * blur, v_ext + np.float32(oy) * blur)
            tid = np.clip(np.floor(sampled_a * np.float32(8.0)).astype(np.int32), 0, TINTS - 1)
            base_tint_srgb += p_kw[tid]
            if need_pat_mask:
                replace_weight += np.where(tid == replace_idx, np.float32(kw), np.float32(0.0))
        base_tint_lin = srgb_to_linear(base_tint_srgb)

        flat_n = np.broadcast_to(np.array((0.0, 0.0, 1.0), dtype=np.float32), shape + (3,))
        if has_pattern:
            nudge = ((detail_g * np.float32(2.0) - np.float32(1.0)) * np.float32(1.0 / 1024.0)) * pat_detail_inf
            pu, pv = _apply_xform(pat_xform, u_ext * np.float32(flip), v_ext)
            pu, pv = pu + nudge, pv + nudge
            pat_mask = replace_weight if need_pat_mask else np.ones(shape_ext, dtype=np.float32)
            pat = composite._sample_flat(*pat_flat, pu, pv, composite.WRAP, composite.WRAP)
            if pat_mode < 2:
                pr, pg, pb = pat[..., 0], pat[..., 1], pat[..., 2]
                pat_sum = pr + pg + pb
                if paint_thickness > 0.0:
                    shadow_power = np.float32(max(0.01, float(paint_thickness) * 0.15))
                    step = np.float32((0.5 + 0.1 * float(paint_thickness)) / max(pat_h, 1))
                    pu_c, pv_c = (pu[:-1], pv[:-1]) if has_halo else (pu, pv)
                    pat_c = pat[:-1] if has_halo else pat
                    blurred = (
                        pat_c
                        + composite._sample_flat(*pat_flat, pu_c + step, pv_c, composite.WRAP, composite.WRAP)
                        + composite._sample_flat(*pat_flat, pu_c - step, pv_c, composite.WRAP, composite.WRAP)
                        + composite._sample_flat(*pat_flat, pu_c, pv_c + step, composite.WRAP, composite.WRAP)
                        + composite._sample_flat(*pat_flat, pu_c, pv_c - step, composite.WRAP, composite.WRAP)
                    ) * np.float32(0.2)
                    pr_c, pg_c, pb_c = pat_c[..., 0], pat_c[..., 1], pat_c[..., 2]
                    pm_c = pat_mask[:-1] if has_halo else pat_mask
                    s_prod = (
                        mix(np.power(np.maximum(np.float32(1.0) - blurred[..., 0], np.float32(0.0)), shadow_power), np.float32(1.0), pr_c)
                        * mix(np.power(np.maximum(np.float32(1.0) - blurred[..., 1], np.float32(0.0)), shadow_power), np.float32(1.0), pg_c)
                        * mix(np.power(np.maximum(np.float32(1.0) - blurred[..., 2], np.float32(0.0)), shadow_power), np.float32(1.0), pb_c)
                    )
                    paint_shadow = np.power(np.maximum(mix(np.float32(1.0), s_prod, pm_c), np.float32(0.0)), np.float32(0.2))
                else:
                    paint_shadow = np.ones(shape, dtype=np.float32)
                paint_cover = saturate(pat_sum) * pat_mask * saturate(paint_thickness - detail_b * (wear_prog ** 4))
                paint_thick = paint_cover * np.float32(min(1.0, float(paint_thickness)))
                wear_mask_adj = wear_mask - paint_thick * paint_durability
                detail_g_pat = mix(detail_g, np.float32(0.5), paint_cover)
                paint_height = pat_sum * paint_thickness
                pat_srgb = mix(
                    mix(mix(palette_srgb[pat_indices[0]], palette_srgb[pat_indices[1]], pr[..., None]), palette_srgb[pat_indices[2]], pg[..., None]),
                    palette_srgb[pat_indices[3]],
                    pb[..., None],
                )
                rough_pat = detail_rough * mix(np.float32(1.0), pat_rough_bright, paint_thick)
            else:
                wear_mask_adj = wear_mask
                detail_g_pat = detail_g
                paint_thick = None
                paint_height = np.ones(shape_ext, dtype=np.float32)
                paint_shadow = np.ones(shape, dtype=np.float32)
                pat_srgb = pat[..., :3]
                rough_pat = detail_rough
            metal_base = mix(detail_metal, pat_metalness, pat_mask)
            pat_lin = srgb_to_linear(pat_srgb)
        else:
            pu = pv = None
            paint_thick = None
            metal_base = detail_metal
            wear_mask_adj = wear_mask
            detail_g_pat = detail_g
            pat_mask = np.ones(shape_ext, dtype=np.float32)
            paint_height = np.ones(shape_ext, dtype=np.float32)
            paint_shadow = np.ones(shape, dtype=np.float32)
            pat_lin = np.zeros(shape_ext + (3,), dtype=np.float32)
            rough_pat = detail_rough

        # Wear and damage masks.
        wear_curv_base = curv_pow * wear_mask_adj
        wear_curv_boost = mix4_vals(p_curv_wear_boost) * curv_pow
        wear_drive = saturate(wear_curv_base * grunge_a + wear_curv_boost)
        dmg_lo, dmg_hi = dmg_levels[..., 0], dmg_levels[..., 1]
        damage = smoothstep(dmg_lo, dmg_hi, wear_drive * wear_prog)

        # Micro-detail edge sharpening (uses _dfdx and _dfdy — consumes halo row here!).
        a_curv = detail_g_pat * curv_pow
        b_curv = detail_r * curv_pow
        surf_sum = curv_raw + ao_raw + bleach_mask
        if has_halo:
            adx, ady = np.abs(_dfdx(a_curv[:-1])), np.abs(a_curv[1:] - a_curv[:-1])
            bdx, bdy = np.abs(_dfdx(b_curv[:-1])), np.abs(b_curv[1:] - b_curv[:-1])
            sdx, sdy = saturate(np.abs(_dfdx(surf_sum[:-1]))), saturate(np.abs(surf_sum[1:] - surf_sum[:-1]))
            # Drop halo row from all arrays used below!
            mr, mg, mb = mr[:-1], mg[:-1], mb[:-1]
            curv_raw, ao_raw, bleach_mask = curv_raw[:-1], ao_raw[:-1], bleach_mask[:-1]
            curv_pow = curv_pow[:-1]
            detail_r, detail_g_pat, detail_b = detail_r[:-1], detail_g_pat[:-1], detail_b[:-1]
            rough_pat = rough_pat[:-1]
            du, dv = du[:-1], dv[:-1]
            gu, gv = gu[:-1], gv[:-1]
            grunge_rgb = grunge_rgb[:-1]
            base_tint_lin = base_tint_lin[:-1]
            pat_lin, pat_mask = pat_lin[:-1], pat_mask[:-1]
            paint_height = paint_height[:-1]
            if paint_thick is not None:
                paint_thick = paint_thick[:-1]
            if pu is not None:
                pu, pv = pu[:-1], pv[:-1]
            metal_base = metal_base[:-1]
            wear_curv_base, wear_curv_boost = wear_curv_base[:-1], wear_curv_boost[:-1]
            dmg_lo, dmg_hi = dmg_lo[:-1], dmg_hi[:-1]
            damage = damage[:-1]
            u_c, v_c = u_ext[:-1], v_ext[:-1]
            row_c = row_indices[:-1]
        else:
            adx, ady = np.abs(_dfdx(a_curv)), np.abs(_dfdy(a_curv))
            bdx, bdy = np.abs(_dfdx(b_curv)), np.abs(_dfdy(b_curv))
            sdx, sdy = saturate(np.abs(_dfdx(surf_sum))), saturate(np.abs(_dfdy(surf_sum)))
            u_c, v_c = u_ext, v_ext
            row_c = row_indices

        inv_damage = np.float32(1.0) - damage
        wear_drive_c = saturate(wear_curv_base * (grunge_a[:-1] if has_halo else grunge_a) + wear_curv_boost)
        damage_detail = saturate(damage + saturate(smoothstep(dmg_lo, dmg_hi, wear_drive_c * (wear_prog * np.float32(4.0)))) * inv_damage * detail_b)

        tint_lin = mix(base_tint_lin, mix(pat_lin, base_tint_lin, damage_detail[..., None]), pat_mask[..., None]) if has_pattern else base_tint_lin
        tint_luma = luma(tint_lin)

        sharp_a = (np.float32(1.0) - adx) * (np.float32(1.0) - ady) * saturate(adx + ady)
        sharp_b = (np.float32(1.0) - bdx) * (np.float32(1.0) - bdy) * saturate(bdx + bdy)
        detail_val = np.minimum(
            np.float32(1.0),
            mix(detail_g_pat, detail_r, damage_detail) + mix(sharp_a, sharp_b, damage) * (np.float32(1.0) - sdx) * (np.float32(1.0) - sdy),
        )

        # Base, detail and damage normals (computed on `shape` without halo row!).
        base_n = _decode_normal(_fit_rows(base_n_tex, size, row_c, u_c, v_c)) if base_n_tex is not None else flat_n
        detail_normals = [
            (_decode_normal(composite._sample_flat(*detail_n_flats[idx], du, dv, composite.WRAP, composite.WRAP)) if detail_n_flats[idx] is not None else flat_n)
            if active[idx]
            else np.float32(0.0)
            for idx in range(LAYERS)
        ]
        detail_n = _normalize(_mix4(detail_normals[0], detail_normals[1], detail_normals[2], detail_normals[3], mr, mg, mb))
        del detail_normals
        detail_n_pat = mix(detail_n, flat_n, paint_thick[..., None]) if paint_thick is not None else detail_n
        damage_normals = [
            (_decode_normal(composite._sample_flat(*damage_n_flats[idx], du, dv, composite.WRAP, composite.WRAP)) if damage_n_flats[idx] is not None else flat_n)
            if active[idx]
            else np.float32(0.0)
            for idx in range(LAYERS)
        ]
        damage_n = _normalize(_mix4(damage_normals[0], damage_normals[1], damage_normals[2], damage_normals[3], mr, mg, mb))
        del damage_normals

        if noise_flat is not None:
            noise = composite._sample_flat(*noise_flat, u_c * np.float32(2.0), v_c * np.float32(2.0), composite.WRAP, composite.WRAP)
        else:
            noise = np.broadcast_to(np.array((0.5, 0.5, 0.5, 1.0), dtype=np.float32), shape + (4,))

        grunge_luma = luma(grunge_rgb)
        detail_grunge = mix4_vals(p_detail_grunge, mr, mg, mb)
        grime_sat = mix4_vals(p_grime_sat, mr, mg, mb)
        dmg_sat = mix4_vals(p_dmg_sat, mr, mg, mb)
        dmg_edge_width = mix4_vals(p_dmg_edge_w, mr, mg, mb)

        tint_boost = np.maximum(tint_lin, tint_lin * (np.float32(1.0) + curv_pow * np.float32(0.5))[..., None])
        tint_norm = _normalize(np.maximum(tint_boost, np.float32(0.001)))
        tint_max = np.maximum(tint_boost[..., 0], np.maximum(tint_boost[..., 1], tint_boost[..., 2]))
        albedo = saturate(tint_norm * np.minimum(detail_val / np.maximum(luma(tint_norm), np.float32(1e-6)), np.float32(3.0) * detail_val * tint_max)[..., None])

        wear_bleach = mix4_vals(p_wear_bleach, mr, mg, mb)
        dmg_bleach = mix4_vals(p_dmg_bleach, mr, mg, mb)
        bleach = mix(wear_prog * bleach_mask * wear_bleach * mix(detail_b, np.float32(0.0), saturate(paint_height - np.float32(1.0))), dmg_bleach, damage)
        grime_col = _adjust_saturation(grunge_rgb, grunge_rgb, grime_sat, target_luma=grunge_luma)
        albedo_grunge = albedo * grunge_rgb * np.float32(2.0)
        grime_bright = mix4_vals(p_grime_bright, mr, mg, mb)
        albedo_mixed = mix(
            mix(albedo, albedo_grunge, (detail_grunge * (np.float32(1.0) + wear_prog * detail_grunge) * inv_damage)[..., None]),
            grime_col * ((np.float32(1.0) + grime_bright) * detail_val)[..., None],
            bleach[..., None],
        )
        dmg_bright = mix4_vals(p_dmg_bright, mr, mg, mb)
        dmg_col = _adjust_saturation(albedo_mixed, tint_lin, dmg_sat) * (np.float32(1.0) + dmg_bright)[..., None]
        albedo_dmg = mix(albedo_mixed, dmg_col, damage[..., None])

        grunge_max = mix4_vals(p_grunge_max, mr, mg, mb)
        crevice_grunge = smoothstep(np.float32(0.45), np.float32(0.75), (np.float32(1.0) - curv_raw * ao_raw * ao_raw) * wear_prog) * (np.float32(1.0) - tint_luma * np.float32(0.5)) * grunge_max
        albedo_crev = mix(albedo_dmg, grunge_rgb * albedo_dmg, crevice_grunge[..., None])

        half_luma = luma(albedo_crev) * np.float32(0.5)
        r_dom = (albedo_crev[..., 0] > albedo_crev[..., 1]) & (albedo_crev[..., 0] > albedo_crev[..., 2])
        g_dom = (~r_dom) & (albedo_crev[..., 1] > albedo_crev[..., 0]) & (albedo_crev[..., 1] > albedo_crev[..., 2])
        warm_base = np.array((0.6, 1.0, 0.0), dtype=np.float32)
        cool_base = np.array((0.2, 0.6, 1.0), dtype=np.float32)
        zxy = albedo_crev[..., (2, 0, 1)]
        zyx = albedo_crev[..., (2, 1, 0)]
        yzx = albedo_crev[..., (1, 2, 0)]
        warm_hue = np.where((r_dom | g_dom)[..., None], warm_base + zxy, warm_base)
        cool_hue = np.where(r_dom[..., None], cool_base + zyx, np.where(g_dom[..., None], cool_base + yzx, cool_base))
        noise_sat = np.power(np.maximum(np.float32(1.0) - tint_luma, np.float32(0.0)), np.float32(3.5)) * np.float32(0.3) + (
            np.linalg.norm(albedo_crev - half_luma[..., None], axis=-1) * np.float32(0.15) + np.float32(0.05)
        )
        ao8 = np.power(np.maximum(ao_raw, np.float32(0.0)), np.float32(8.0))
        cool_col = _adjust_saturation(albedo_crev, cool_hue, noise_sat, target_luma=half_luma)
        warm_col = _adjust_saturation(albedo_crev, warm_hue, noise_sat, target_luma=half_luma)
        albedo_varied = saturate(mix(mix(cool_col, warm_col, saturate(ao8 * noise[..., 0])[..., None]), albedo_crev, saturate(noise[..., 2] * (np.float32(0.5) + ao8 * np.float32(0.5)))[..., None]))

        # Damage-edge gradient normal and edge mask (4-tap corner difference on grunge.a).
        edge_grad = np.zeros(shape + (2,), dtype=np.float32)
        edge_abs = np.zeros(shape, dtype=np.float32)
        if wear > 0.0:
            edge_step = (np.float32(1.0 / 1024.0) * dmg_edge_width) * (np.float32(1.0) + paint_height)
            for cx, cy in _CORNER_OFFSETS:
                su, sv = gu + np.float32(cx) * edge_step, gv + np.float32(cy) * edge_step
                ga = [
                    (composite._sample_flat(*grunge_alpha_flats[idx], su, sv, composite.WRAP, composite.WRAP)[..., 0] if grunge_alpha_flats[idx] is not None else np.float32(0.5))
                    if active[idx]
                    else np.float32(0.0)
                    for idx in range(LAYERS)
                ]
                ga_mix = _mix4(ga[0], ga[1], ga[2], ga[3], mr, mg, mb)
                diff = damage - smoothstep(dmg_lo, dmg_hi, saturate(ga_mix * wear_curv_base + wear_curv_boost) * wear_prog)
                edge_grad[..., 0] -= np.float32(cx) * diff
                edge_grad[..., 1] -= np.float32(cy) * diff
                edge_abs += np.abs(diff)
        edge_mask = edge_abs * np.float32(0.25)
        edge_vec = edge_grad * (dmg_edge_width * np.float32(0.25))[..., None]
        rot_edge_x = -(edge_vec[..., 0] * np.float32(grunge_rot_xform[0][0]) + edge_vec[..., 1] * np.float32(grunge_rot_xform[0][1]))
        rot_edge_y = edge_vec[..., 0] * np.float32(grunge_rot_xform[1][0]) + edge_vec[..., 1] * np.float32(grunge_rot_xform[1][1])

        paint_emboss = np.zeros(shape + (2,), dtype=np.float32)
        if has_pattern and pat_mode < 2 and paint_thickness > 0.0:
            p_step = (np.float32(1.0 / 1024.0) * paint_thickness) * (np.float32(1.0) - edge_mask) * np.float32(2.0)
            acc = np.zeros(shape + (2,), dtype=np.float32)
            cover = saturate(inv_damage) * pat_mask
            for cx, cy in _CORNER_OFFSETS:
                sp = composite._sample_flat(*pat_flat, pu + np.float32(cx) * p_step, pv + np.float32(cy) * p_step, composite.WRAP, composite.WRAP)
                sr, sg, sb = sp[..., 0], sp[..., 1], sp[..., 2]
                dh = paint_height - (sr + sg + sb) * paint_thickness
                overlap = np.float32(1.0) - np.minimum(np.minimum(sr, sb - np.minimum(sr, sg)), sg - sr)
                w_tap = dh * cover * overlap * np.float32(0.5)
                acc[..., 0] -= np.float32(cx) * w_tap
                acc[..., 1] -= np.float32(cy) * w_tap
            px = acc[..., 0] * np.float32(pat_rot_xform[0][0]) + acc[..., 1] * np.float32(pat_rot_xform[0][1])
            py = acc[..., 0] * np.float32(pat_rot_xform[1][0]) + acc[..., 1] * np.float32(pat_rot_xform[1][1])
            paint_emboss[..., 0] = -px * np.float32(flip)
            paint_emboss[..., 1] = py

        micro_n = mix(detail_n_pat, damage_n, damage[..., None])
        normal_contrast = mix4_vals(p_norm_contrast, mr, mg, mb)
        combined_xy = base_n[..., :2] + micro_n[..., :2] * normal_contrast[..., None] - np.stack((rot_edge_x, rot_edge_y), axis=-1) + paint_emboss
        normal_out = _normalize(np.concatenate((combined_xy, base_n[..., 2:3]), axis=-1))

        metal = mix(mix(metal_base, mix4_vals(p_dmg_metal, mr, mg, mb), damage), mix4_vals(p_dmg_edge_metal, mr, mg, mb), edge_mask)
        inv_detail_r = np.float32(1.0) - detail_r
        dmg_rough = saturate(
            (mix4_vals(p_dmg_rough_c, mr, mg, mb) * (inv_detail_r * inv_detail_r * np.float32(0.85) - np.float32(0.35)) + np.float32(0.5))
            * mix4_vals(p_dmg_rough_b, mr, mg, mb)
        )
        surf_rough = mix(np.minimum(np.float32(1.0), rough_pat), (np.float32(1.0) - grunge_luma) + mix4_vals(p_grunge_rough_b, mr, mg, mb), bleach)
        rough = mix(mix(surf_rough, dmg_rough, damage), mix4_vals(p_dmg_edge_rough, mr, mg, mb), edge_mask)
        occlusion = ao_raw * np.power(np.maximum(micro_n[..., 2], np.float32(0.0)), np.float32(0.2)) * (np.float32(1.0) - edge_abs * np.float32(0.05)) * mix(paint_shadow, np.float32(1.0), damage)

        levels = mix(_TEXTILE_LEVELS, _METALLIC_TEXTILE_LEVELS, metal[..., None])
        hue_out = _normalize(np.maximum(albedo_varied, np.float32(0.0003)))
        ref_luma = luma(mix(albedo, albedo_grunge, detail_grunge[..., None]))
        albedo_max = np.maximum(albedo_varied[..., 0], np.maximum(albedo_varied[..., 1], albedo_varied[..., 2]))
        hue_max = np.maximum(hue_out[..., 0], np.maximum(hue_out[..., 1], hue_out[..., 2]))
        leveled_val = mix(np.minimum(levels[..., 0], ref_luma), levels[..., 2], saturate(np.power(np.maximum(albedo_max, np.float32(0.0)), levels[..., 1])))
        leveled = hue_out * (leveled_val / np.maximum(hue_max, np.float32(1e-6)))[..., None]
        colour = mix(albedo_varied, leveled, wear_prog)
        cloth = mix(mix4_vals(p_detail_cloth, mr, mg, mb), mix4_vals(p_dmg_cloth, mr, mg, mb), np.maximum(damage_detail, edge_mask)) * (np.float32(1.0) - metal)
        _write_strip_out(p, out, y0, y1, colour, rough, metal, normal_out, occlusion, cloth)

    if size <= 256 and strip_rows >= size:
        run_strip(0, size, False)
    elif size <= 256 and strip_rows == _STRIP_ROWS:
        run_strip(0, size, False)
    else:
        strips = [(y0, min(y0 + strip_rows, size)) for y0 in range(0, size, strip_rows)]
        for done in [composite._pool().submit(run_strip, y0, y1, True) for y0, y1 in strips]:
            done.result()


def _newer_tiled(p, textures, size, wear, out, strip_rows: int | None = None):
    """Source2 height-blended glove shader (`csgo_customglove`, `F_BACKWARDS_COMPATIBILITY = 1`), strip-tiled."""
    if strip_rows is None:
        strip_rows = _STRIP_ROWS
    centres = (np.arange(size, dtype=np.float32) + np.float32(0.5)) / np.float32(size)
    lid_tex = composite._pre_downsample(textures["g_tLayerId"], size)
    obj_tex = composite._pre_downsample(_with_alpha(textures["g_tObjectProperties"]), size) if "g_tObjectProperties" in textures else None
    base_n_tex = composite._pre_downsample(textures.get("g_tNormal"), size)

    use_tint_id = bool(p.get("F_TINT_ID", 1)) and "g_tTintId" in textures
    tint_tex = np.ascontiguousarray(textures["g_tTintId"][..., 0]) if use_tint_id else None
    tint_pat_flags = [bool(p.get(f"g_bId{index + 1}Pattern", 1)) for index in range(TINTS)]
    tint_col_lin_a = []
    tint_a_vals = []
    for index in range(TINTS):
        col_srgb = _vector(p, f"g_vId{index + 1}Color", (1.0, 1.0, 1.0, 1.0))
        ca = np.float32(col_srgb[3])
        tint_col_lin_a.append(srgb_to_linear(col_srgb[:3]) * ca)
        tint_a_vals.append(ca)

    dmg_xform = _xform_gen2(_number(p, "g_fDamageTexCoordRotation", 0.0), (1.0, 1.0), _vector(p, "g_vDamageTexCoordOffset", (0.0, 0.0)))
    grime_xform = _xform_gen2(_number(p, "g_fGrimeTexCoordRotation", 0.0), (1.0, 1.0), _vector(p, "g_vGrimeTexCoordOffset", (0.0, 0.0)))

    # Pre-linearise source textures, compute global averages, and build colour matrices ONCE.
    surf_flats = [None] * LAYERS
    sub_flats = [None] * LAYERS
    surf_prop_flats = [None] * LAYERS
    sub_prop_flats = [None] * LAYERS
    surf_norm_flats = [None] * LAYERS
    sub_norm_flats = [None] * LAYERS
    dmg_flats = [None] * LAYERS
    grime_flats = [None] * LAYERS

    m_surf = [None] * LAYERS
    m_sub = [None] * LAYERS
    m_dmg = [None] * LAYERS
    m_surf_burn = [None] * LAYERS
    m_sub_burn = [None] * LAYERS

    layer_params = []
    for i in range(1, LAYERS + 1):
        idx = i - 1
        if f"g_tSurface{i}" in textures:
            s_src = _linear_rgba(textures[f"g_tSurface{i}"])
            s_avg = s_src[..., :3].reshape(-1, 3).mean(axis=0)
            surf_flats[idx] = composite._prepare_flat(s_src)
        else:
            s_avg = np.ones(3, dtype=np.float32)
        if f"g_tSubstrate{i}" in textures:
            b_src = _linear_rgba(textures[f"g_tSubstrate{i}"])
            b_avg = b_src[..., :3].reshape(-1, 3).mean(axis=0)
            sub_flats[idx] = composite._prepare_flat(b_src)
        else:
            b_avg = s_avg
        if f"g_tSurfaceProperties{i}" in textures:
            surf_prop_flats[idx] = composite._prepare_flat(_with_alpha(textures[f"g_tSurfaceProperties{i}"]))
        if f"g_tSubstrateProperties{i}" in textures:
            sub_prop_flats[idx] = composite._prepare_flat(_with_alpha(textures[f"g_tSubstrateProperties{i}"]))
        if f"g_tSurfaceNormal{i}" in textures:
            surf_norm_flats[idx] = composite._prepare_flat(_with_alpha(textures[f"g_tSurfaceNormal{i}"]))
        if f"g_tSubstrateNormal{i}" in textures:
            sub_norm_flats[idx] = composite._prepare_flat(_with_alpha(textures[f"g_tSubstrateNormal{i}"]))
        if f"g_tDamage{i}" in textures:
            dmg_flats[idx] = composite._prepare_flat(_with_alpha(textures[f"g_tDamage{i}"]))
        if f"g_tGrime{i}" in textures:
            grime_flats[idx] = composite._prepare_flat(_linear_rgba(textures[f"g_tGrime{i}"]))

        s_tint = srgb_to_linear(_vector(p, f"g_vSurfaceColorTint{i}", (1.0, 1.0, 1.0))[:3])
        b_tint = srgb_to_linear(_vector(p, f"g_vSubstrateColorTint{i}", (1.0, 1.0, 1.0))[:3])
        d_tint = srgb_to_linear(_vector(p, f"g_vDamageBevelColorTint{i}", (1.0, 1.0, 1.0))[:3])
        u_tint = srgb_to_linear(_vector(p, f"g_vBurnishingColorTint{i}", (1.0, 1.0, 1.0))[:3])
        m_surf[idx] = color_adjust_matrix(s_tint, _number(p, f"g_fSurfaceColorContrast{i}", 1.0), _number(p, f"g_fSurfaceColorSaturation{i}", 1.0), _number(p, f"g_fSurfaceColorBrightness{i}", 1.0), s_avg)
        m_sub[idx] = color_adjust_matrix(b_tint, _number(p, f"g_fSubstrateColorContrast{i}", 1.0), _number(p, f"g_fSubstrateColorSaturation{i}", 1.0), _number(p, f"g_fSubstrateColorBrightness{i}", 1.0), b_avg)
        m_dmg[idx] = color_adjust_matrix(d_tint, _number(p, f"g_fDamageBevelColorContrast{i}", 1.0), _number(p, f"g_fDamageBevelColorSaturation{i}", 1.0), _number(p, f"g_fDamageBevelColorBrightness{i}", 1.0), s_avg)
        b_c, b_s, b_b = _number(p, f"g_fBurnishingColorContrast{i}", 1.0), _number(p, f"g_fBurnishingColorSaturation{i}", 1.0), _number(p, f"g_fBurnishingColorBrightness{i}", 1.0)
        m_surf_burn[idx] = color_adjust_matrix(u_tint, b_c, b_s, b_b, s_avg)
        m_sub_burn[idx] = color_adjust_matrix(u_tint, b_c, b_s, b_b, b_avg)

        h_soft = max(_number(p, f"g_fDamageHeightBlendSoftness{i}", 0.01), 0.001)
        b_soft = max(_number(p, f"g_fDamageBevelBlendSoftness{i}", 0.5) + h_soft, 0.001)
        layer_params.append({
            "uv_scale": _vector(p, f"g_vUvScale{i}", (4.0, 4.0)),
            "uv_offset": _vector(p, f"g_vUvOffset{i}", (0.0, 0.0)),
            "d_scale": np.float32(_number(p, f"g_fDamageUvScale{i}", 4.0)),
            "g_scale": np.float32(_number(p, f"g_fGrimeUvScale{i}", 4.0)),
            "g_trans": np.float32(_number(p, f"g_fGrimeTranslucency{i}", 0.5)),
            "sub_trans": np.float32(_number(p, f"g_fSubstrateCompositeColorTranslucency{i}", 0.5)),
            "dmg_soft": np.float32(h_soft),
            "bevel_soft": np.float32(b_soft),
            "bevel_emboss": np.float32(_number(p, f"g_fDamageBevelEmboss{i}", 1.0)),
            "bevel_rough": np.float32(_number(p, f"g_fDamageBevelRoughnessBrightness{i}", 1.0)),
            "bevel_aniso": np.float32(_number(p, f"g_fDamageBevelAnisotropy{i}", 0.0)),
            "bevel_metal": np.float32(_number(p, f"g_fDamageBevelMetalness{i}", 0.0)),
            "bevel_cloth": np.float32(_number(p, f"g_fDamageBevelCloth{i}", 0.0)),
            "burn_cloth": np.float32(_number(p, f"g_fBurnishingCloth{i}", 0.0)),
            "bevel_to_sub": np.float32(1.0 if p.get(f"g_bDamageBevelBlendToSubstrate{i}") else 0.0),
            "burn_metal": np.float32(_number(p, f"g_fBurnishingMetalness{i}", 0.0)),
            "burn_grime": np.float32(_number(p, f"g_fBurnishingGrime{i}", 0.5)),
            "grime_rough": np.float32(_number(p, f"g_fGrimeRoughnessBrightness{i}", 1.0)),
            "burn_n_scale": np.float32(_number(p, f"g_fBurnishingNormalScale{i}", 1.0)),
            "surf_burn_rough": np.float32(_number(p, f"g_fSurfaceBurnishingRoughnessBrightness{i}", 1.0)),
            "sub_burn_rough": np.float32(_number(p, f"g_fSubstrateBurnishingRoughnessBrightness{i}", 1.0)),
            "dmg_mm": _vector(p, f"g_vDamageMinMax{i}", (0.0, 1.0)),
            "surf_burn_mm": _vector(p, f"g_vSurfaceBurnishingMinMax{i}", (0.0, 1.0)),
            "sub_burn_mm": _vector(p, f"g_vSubstrateBurnishingMinMax{i}", (0.0, 1.0)),
            "surf_grime_mm": _vector(p, f"g_vSurfaceGrimeMinMax{i}", (0.0, 1.0)),
            "sub_grime_mm": _vector(p, f"g_vSubstrateGrimeMinMax{i}", (0.0, 1.0)),
            "bevel_use_tint": np.float32(1.0 if p.get(f"g_bDamageBevelUseTintMask{i}") else 0.0),
        })

    has_pattern = _uses_pattern_gen2(p) and "g_tPattern" in textures
    is_paint_layer = bool(p.get("F_PATTERN_PAINT")) if "F_PATTERN_PAINT" in p else (has_pattern and "F_PATTERN" not in p)
    is_puffy = bool(p.get("F_PUFFY_PAINT"))
    respect_tint_mask = bool(p.get("g_fPatternPaintRespectsTintMask"))
    pat_flat = pat_prop_flat = pat_xform = pat_distort = None
    if has_pattern:
        pat_scale = _vector(p, "g_vPatternTexCoordScale", (1.0, 1.0))
        pat_offset = _vector(p, "g_vPatternTexCoordOffset", (0.0, 0.0))
        pat_center = _vector(p, "g_vPatternTexCoordCenter", (0.5, 0.5))
        pat_rot = _number(p, "g_fPatternTexCoordRotation", 0.0)
        pat_xform = _xform_gen2(pat_rot, pat_scale, pat_offset, pat_center)
        pat_distort = np.float32(_number(p, "g_fPatternNormalDistortion", 0.0) * 0.1) * pat_scale
        pat_flat = composite._prepare_flat(_linear_rgba(textures["g_tPattern"]))
        if "g_tPatternProperties" in textures:
            pat_prop_flat = composite._prepare_flat(_with_alpha(textures["g_tPatternProperties"]))
    puffy_thresh = np.float32(_number(p, "g_fPatternTranslucencyThreshold", 0.01))
    puffy_emboss_str = np.float32(_number(p, "g_fPatternEmboss", 0.5))
    pat_cloth_val = np.float32(_number(p, "g_fPatternCloth", 0.0))
    rcb = _vector(p, "g_vPatternRoughnessContrastBrightness", (1.0, 0.0))
    wear_prog = np.float32(linear_to_srgb(wear))
    flip_fixup = bool(p.get("g_bFlipFixup"))

    def run_strip(y0: int, y1: int, has_halo: bool) -> None:
        sh = y1 - y0
        if has_halo:
            row_indices = np.arange(y0, y1 + 1, dtype=np.int32)
            row_indices[-1] %= size
        else:
            row_indices = np.arange(y0, y1, dtype=np.int32)
        h_ext = len(row_indices)
        shape_ext = (h_ext, size)
        shape = (sh, size)
        u = np.broadcast_to(centres[None, :], shape_ext)
        v = np.broadcast_to(centres[row_indices, None], shape_ext)

        lid = _fit_rows(lid_tex, size, row_indices, u, v)[..., :3]
        sum_rgb = lid[..., 0] + lid[..., 1] + lid[..., 2]
        w4 = np.maximum(np.float32(0.0), np.float32(1.0) - sum_rgb)
        total = np.maximum(sum_rgb + w4, np.float32(1e-6))
        weights = [lid[..., 0] / total, lid[..., 1] / total, lid[..., 2] / total, w4 / total]

        if use_tint_id:
            th, tw = tint_tex.shape[:2]
            du_t, dv_t = np.float32(1.0 / tw), np.float32(1.0 / th)
            samples_id = [
                np.clip(np.ceil(_point_sample(tint_tex, u + np.float32(ox) * du_t, v + np.float32(oy) * dv_t) * np.float32(7.0)).astype(np.int32), 0, TINTS - 1)
                for ox, oy in _GRID_3X3
            ]
            pat_id_mask = np.zeros(shape_ext, dtype=np.float32)
            acc_rgb = np.zeros(shape_ext + (3,), dtype=np.float32)
            acc_a = np.zeros(shape_ext, dtype=np.float32)
            for index in range(TINTS):
                b = [s == index for s in samples_id]
                if not any(arr.any() for arr in b):
                    continue
                b4 = b[4]
                vert = (b4 == b[1]) & (b4 == b[7])
                horiz = (b4 == b[3]) & (b4 == b[5])
                c1 = b[0].astype(np.uint8)
                c1 += b[2]
                c1 += b[6]
                c1 += b[8]
                c2 = b[2].astype(np.uint8)
                c2 += b[3]
                c2 += b[5]
                c2 += b[7]
                aa = (c1 + np.uint8(3) * c2 + np.uint8(16) * b4).astype(np.float32) * np.float32(0.03125)
                w_id = np.where(vert | horiz, b4.astype(np.float32), aa)
                if tint_pat_flags[index]:
                    pat_id_mask += w_id
                acc_rgb += tint_col_lin_a[index] * w_id[..., None]
                acc_a += tint_a_vals[index] * w_id
            tint_rgb = np.where((acc_a > 0.0)[..., None], acc_rgb / np.maximum(acc_a, np.float32(1e-6))[..., None], np.float32(1.0))
            tint_a = acc_a
        else:
            pat_id_mask = np.ones(shape_ext, dtype=np.float32)
            tint_rgb = np.ones(shape_ext + (3,), dtype=np.float32)
            tint_a = np.zeros(shape_ext, dtype=np.float32)

        du_base, dv_base = _apply_xform(dmg_xform, u, v)
        gu_base, gv_base = _apply_xform(grime_xform, u, v)

        surf_rgba = np.zeros(shape_ext + (4,), dtype=np.float32)
        sub_rgba = np.zeros(shape_ext + (4,), dtype=np.float32)
        surf_props = np.zeros(shape_ext + (4,), dtype=np.float32)
        sub_props = np.zeros(shape_ext + (4,), dtype=np.float32)
        surf_norm_raw = np.zeros(shape_ext + (4,), dtype=np.float32)
        sub_norm_raw = np.zeros(shape_ext + (4,), dtype=np.float32)
        dmg_val = np.zeros(shape_ext, dtype=np.float32)
        grime_rgba = np.zeros(shape_ext + (4,), dtype=np.float32)

        scalars = {k: np.zeros(shape_ext, dtype=np.float32) for k in (
            "sub_trans", "dmg_soft", "bevel_soft", "bevel_emboss", "bevel_rough",
            "bevel_aniso", "bevel_metal", "bevel_cloth", "burn_cloth", "bevel_to_sub",
            "burn_metal", "burn_grime", "grime_rough", "burn_n_scale", "surf_burn_rough", "sub_burn_rough",
        )}
        vec2s = {k: np.zeros(shape_ext + (2,), dtype=np.float32) for k in (
            "dmg_mm", "surf_burn_mm", "sub_burn_mm", "surf_grime_mm", "sub_grime_mm",
        )}
        bevel_use_tint = np.zeros(shape_ext, dtype=np.float32)

        default_albedo = np.broadcast_to(np.array((1.0, 1.0, 1.0, 1.0), dtype=np.float32), shape_ext + (4,))
        default_surf_props = np.broadcast_to(np.array((1.0, 0.0, 0.0, 0.8), dtype=np.float32), shape_ext + (4,))
        default_sub_props = np.broadcast_to(np.array((1.0, 0.0, 0.0, 0.2), dtype=np.float32), shape_ext + (4,))
        default_norm_raw = np.broadcast_to(np.array((0.5, 0.5, 0.5, 0.5), dtype=np.float32), shape_ext + (4,))
        default_grime = np.full(shape_ext + (3,), 0.5, dtype=np.float32)

        active_layers = [False] * LAYERS
        for idx in range(LAYERS):
            w = weights[idx]
            if not w.any():
                continue
            active_layers[idx] = True
            lp = layer_params[idx]
            w3 = w[..., None]
            lu, lv = u * lp["uv_scale"][0] + lp["uv_offset"][0], v * lp["uv_scale"][1] + lp["uv_offset"][1]

            s_tex = composite._sample_flat(*surf_flats[idx], lu, lv, composite.WRAP, composite.WRAP) if surf_flats[idx] is not None else default_albedo
            b_tex = composite._sample_flat(*sub_flats[idx], lu, lv, composite.WRAP, composite.WRAP) if sub_flats[idx] is not None else s_tex
            surf_rgba += s_tex * w3
            sub_rgba += b_tex * w3
            surf_props += (composite._sample_flat(*surf_prop_flats[idx], lu, lv, composite.WRAP, composite.WRAP) if surf_prop_flats[idx] is not None else default_surf_props) * w3
            sub_props += (composite._sample_flat(*sub_prop_flats[idx], lu, lv, composite.WRAP, composite.WRAP) if sub_prop_flats[idx] is not None else default_sub_props) * w3
            surf_norm_raw += (composite._sample_flat(*surf_norm_flats[idx], lu, lv, composite.WRAP, composite.WRAP) if surf_norm_flats[idx] is not None else default_norm_raw) * w3
            sub_norm_raw += (composite._sample_flat(*sub_norm_flats[idx], lu, lv, composite.WRAP, composite.WRAP) if sub_norm_flats[idx] is not None else default_norm_raw) * w3

            if dmg_flats[idx] is not None:
                dmg_val += composite._sample_flat(*dmg_flats[idx], du_base * lp["d_scale"], dv_base * lp["d_scale"], composite.WRAP, composite.WRAP)[..., 0] * w
            else:
                dmg_val += np.float32(0.5) * w

            if grime_flats[idx] is not None:
                g_rgb = composite._sample_flat(*grime_flats[idx], gu_base * lp["g_scale"], gv_base * lp["g_scale"], composite.WRAP, composite.WRAP)[..., :3]
            else:
                g_rgb = default_grime
            grime_rgba[..., :3] += g_rgb * w3
            grime_rgba[..., 3] += lp["g_trans"] * w

            for k in scalars:
                scalars[k] += lp[k] * w
            for k in vec2s:
                vec2s[k] += lp[k] * w3
            bevel_use_tint += lp["bevel_use_tint"] * w

        surf_n, surf_rough_xy = _decode_hemioct_aniso(surf_norm_raw)
        sub_n, sub_rough_xy = _decode_hemioct_aniso(sub_norm_raw)

        if has_pattern:
            u_flip = -u if flip_fixup else u
            pu_base, pv_base = _apply_xform(pat_xform, u_flip, v)
            pu_s, pv_s = pu_base - pat_distort[0] * surf_n[..., 0], pv_base - pat_distort[1] * surf_n[..., 1]
            pu_b, pv_b = pu_base - pat_distort[0] * sub_n[..., 0], pv_base - pat_distort[1] * sub_n[..., 1]
            pat_surf = composite._sample_flat(*pat_flat, pu_s, pv_s, composite.WRAP, composite.WRAP)
            pat_sub = composite._sample_flat(*pat_flat, pu_b, pv_b, composite.WRAP, composite.WRAP)
            if pat_prop_flat is not None:
                pat_props = composite._sample_flat(*pat_prop_flat, pu_s, pv_s, composite.WRAP, composite.WRAP)
            else:
                pat_props = np.broadcast_to(np.array((0.0, 0.5, 0.0, 1.0), dtype=np.float32), shape_ext + (4,))
            raw_pat_a = pat_surf[..., 3]
            if is_puffy:
                pat_surf = np.concatenate((pat_surf[..., :3], smoothstep(puffy_thresh, puffy_thresh + np.float32(0.04), raw_pat_a)[..., None]), axis=-1)
                puffy_height = saturate(raw_pat_a * (np.float32(1.0) + puffy_thresh) - puffy_thresh)
            else:
                puffy_height = raw_pat_a
        else:
            pat_surf = np.zeros(shape_ext + (4,), dtype=np.float32)
            pat_sub = pat_surf
            pat_props = np.broadcast_to(np.array((0.0, 0.5, 0.0, 1.0), dtype=np.float32), shape_ext + (4,))
            puffy_height = np.zeros(shape_ext, dtype=np.float32)

        active_m_surf = [m_surf[idx] if active_layers[idx] else None for idx in range(LAYERS)]
        active_m_sub = [m_sub[idx] if active_layers[idx] else None for idx in range(LAYERS)]
        active_m_dmg = [m_dmg[idx] if active_layers[idx] else None for idx in range(LAYERS)]
        active_m_surf_burn = [m_surf_burn[idx] if active_layers[idx] else None for idx in range(LAYERS)]
        active_m_sub_burn = [m_sub_burn[idx] if active_layers[idx] else None for idx in range(LAYERS)]

        surf_height = surf_props[..., 3]
        sub_height = sub_props[..., 3]

        # Puffy paint modifies surf_height, dmg_soft, bevel_soft, bevel_emboss (all needed with halo for bevel_u)
        # and surf_n (only needed without halo for comb_xy).
        puffy_n = None
        if has_pattern and is_paint_layer and is_puffy:
            surf_mask_t_ext = surf_rgba[..., 3]
            paint_cov_ext = (pat_id_mask * pat_surf[..., 3]) * (surf_mask_t_ext if respect_tint_mask else np.float32(1.0))
            puffy_h = saturate(puffy_height - puffy_thresh) * paint_cov_ext
            puffy_n = _emboss_normal(puffy_height, puffy_emboss_str * paint_cov_ext * np.float32(size / 2048.0), size, has_halo=has_halo)
            if puffy_emboss_str >= 0.0:
                surf_height = surf_height + puffy_h
            scalars["dmg_soft"] = mix(scalars["dmg_soft"], np.float32(0.0), puffy_h)
            scalars["bevel_soft"] = mix(scalars["bevel_soft"], np.float32(0.01), puffy_h)
            scalars["bevel_emboss"] = mix(scalars["bevel_emboss"], np.float32(max(0.0, float(puffy_emboss_str))), puffy_h)

        # Height-based damage & bevel (computed with halo so bevel_u has h+1 rows for _emboss_normal).
        if obj_tex is not None:
            obj = _fit_rows(obj_tex, size, row_indices, u, v)
        else:
            obj = np.broadcast_to(np.array((1.0, 0.5, 0.0, 0.0), dtype=np.float32), shape_ext + (4,))
        height_diff = surf_height - sub_height
        dmg_thresh = wear_prog * (vec2s["dmg_mm"][..., 1] - vec2s["dmg_mm"][..., 0]) + vec2s["dmg_mm"][..., 0]
        h = (np.float32(2.0) - dmg_thresh - dmg_val - obj[..., 1] - surf_height) + height_diff
        dmg_soft = np.maximum(scalars["dmg_soft"], np.float32(1e-4))
        surf_mask = smoothstep(-dmg_soft, dmg_soft, (h * height_diff) / dmg_soft)
        bevel_soft = np.maximum(scalars["bevel_soft"], np.float32(1e-4))
        bevel_u = h / bevel_soft
        bevel_mask = smoothstep(np.float32(1.0) + bevel_soft, np.float32(1.0) - bevel_soft, bevel_u)

        eff_height = np.maximum(np.minimum(surf_height, saturate(h)), sub_height)
        burn_raw = saturate((wear_prog - np.float32(1.0)) + obj[..., 2]) * (eff_height + wear_prog)
        burn_sat = saturate(burn_raw)
        n_scale = mix(np.float32(1.0), scalars["burn_n_scale"], burn_sat)
        emboss_w = smoothstep(-bevel_soft, bevel_soft, bevel_u) * bevel_mask * n_scale * scalars["bevel_emboss"] * np.float32(size / 2048.0) * height_diff
        bevel_n = _emboss_normal(bevel_u, emboss_w, size, has_halo=has_halo)

        # Drop halo row for all remaining pointwise work!
        if has_halo:
            weights = [w[:-1] for w in weights]
            surf_rgba, sub_rgba = surf_rgba[:-1], sub_rgba[:-1]
            surf_props, sub_props = surf_props[:-1], sub_props[:-1]
            surf_n, surf_rough_xy = surf_n[:-1], surf_rough_xy[:-1]
            sub_n, sub_rough_xy = sub_n[:-1], sub_rough_xy[:-1]
            grime_rgba = grime_rgba[:-1]
            pat_id_mask, tint_rgb, tint_a = pat_id_mask[:-1], tint_rgb[:-1], tint_a[:-1]
            pat_surf, pat_sub, pat_props = pat_surf[:-1], pat_sub[:-1], pat_props[:-1]
            scalars = {k: val[:-1] for k, val in scalars.items()}
            vec2s = {k: val[:-1] for k, val in vec2s.items()}
            bevel_use_tint = bevel_use_tint[:-1]
            surf_height = surf_height[:-1]
            obj = obj[:-1]
            dmg_soft = dmg_soft[:-1]
            surf_mask = surf_mask[:-1]
            bevel_u, bevel_mask = bevel_u[:-1], bevel_mask[:-1]
            eff_height, burn_raw, burn_sat = eff_height[:-1], burn_raw[:-1], burn_sat[:-1]
            n_scale, emboss_w = n_scale[:-1], emboss_w[:-1]
            u_c, v_c, row_c = u[:-1], v[:-1], row_indices[:-1]
        else:
            u_c, v_c, row_c = u, v, row_indices

        if puffy_n is not None:
            surf_n = _normalize(np.concatenate((surf_n[..., :2] + puffy_n[..., :2], surf_n[..., 2:3]), axis=-1))

        surf_adj = _apply_weighted_matrix(surf_rgba[..., :3], active_m_surf, weights)
        sub_adj = _apply_weighted_matrix(sub_rgba[..., :3], active_m_sub, weights)
        dmg_adj = _apply_weighted_matrix(surf_rgba[..., :3], active_m_dmg, weights)
        surf_burn_col = _apply_weighted_matrix(surf_rgba[..., :3], active_m_surf_burn, weights)
        sub_burn_col = _apply_weighted_matrix(sub_rgba[..., :3], active_m_sub_burn, weights)

        surf_ao, surf_metal = surf_props[..., 0], surf_props[..., 1]
        sub_ao, sub_metal = sub_props[..., 0], sub_props[..., 1]
        surf_cloth = surf_props[..., 2] * (np.float32(1.0) - surf_metal)
        sub_cloth = sub_props[..., 2] * (np.float32(1.0) - sub_metal)
        bevel_rough_xy = surf_rough_xy * scalars["bevel_rough"][..., None]
        bevel_rough_xy = np.stack((bevel_rough_xy[..., 0], mix(bevel_rough_xy[..., 0], bevel_rough_xy[..., 1], scalars["bevel_aniso"])), axis=-1)

        if has_pattern and not is_paint_layer:
            pat_cov = pat_id_mask * pat_surf[..., 3]
            no_tint = (tint_a == 0.0).astype(np.float32)
            ratio = np.where(tint_a > 0.0, saturate(pat_surf[..., 3] / np.maximum(tint_a, np.float32(1e-6))), no_tint)
            s_tint_rgb = mix(tint_rgb, pat_surf[..., :3], (ratio * pat_cov)[..., None])
            s_tint_a = np.maximum(tint_a, pat_surf[..., 3] * pat_cov)
            b_tint_rgb = mix(tint_rgb, pat_sub[..., :3], (np.maximum(no_tint, pat_sub[..., 3]) * pat_cov)[..., None])
            b_tint_a = np.maximum(tint_a, pat_sub[..., 3] * pat_cov)
            surf_mask_t = surf_rgba[..., 3] if respect_tint_mask else np.maximum(surf_rgba[..., 3], pat_cov)
            sub_mask_t = sub_rgba[..., 3] if respect_tint_mask else np.maximum(sub_rgba[..., 3], pat_cov)
            surf_col = mix(surf_rgba[..., :3], _tint_by_luma_gen2(surf_adj, s_tint_rgb, s_tint_a, surf_metal), surf_mask_t[..., None])
            sub_col = mix(sub_rgba[..., :3], _tint_by_luma_gen2(sub_adj, b_tint_rgb, b_tint_a * scalars["sub_trans"], sub_metal), sub_mask_t[..., None])
            bevel_tinted = _tint_by_luma_gen2(dmg_adj, b_tint_rgb, b_tint_a * scalars["sub_trans"], scalars["bevel_metal"])
            bevel_col = mix(surf_col, bevel_tinted, mix(np.float32(1.0), surf_mask_t, bevel_use_tint)[..., None])
            pat_rough = saturate(((surf_rough_xy - np.float32(0.5)) + rcb[1]) * rcb[0] + np.float32(0.5))
            surf_rough_xy = mix(surf_rough_xy, pat_rough, (pat_cov * surf_mask_t)[..., None])
            bevel_burn_col = _apply_weighted_matrix(bevel_col, active_m_surf_burn, weights)
        else:
            surf_mask_t = surf_rgba[..., 3]
            sub_mask_t = sub_rgba[..., 3]
            surf_col = mix(surf_rgba[..., :3], _tint_by_luma_gen2(surf_adj, tint_rgb, tint_a, surf_metal), surf_mask_t[..., None])
            sub_col = mix(sub_rgba[..., :3], _tint_by_luma_gen2(sub_adj, tint_rgb, tint_a * scalars["sub_trans"], sub_metal), sub_mask_t[..., None])
            bevel_tinted = _tint_by_luma_gen2(dmg_adj, tint_rgb, tint_a * scalars["sub_trans"], scalars["bevel_metal"])
            bevel_col = mix(surf_col, bevel_tinted, mix(np.float32(1.0), surf_mask_t, bevel_use_tint)[..., None])
            bevel_burn_col = _apply_weighted_matrix(bevel_col, active_m_surf_burn, weights)

            if has_pattern and is_paint_layer:
                paint_cov = (pat_id_mask * pat_surf[..., 3]) * (surf_mask_t if respect_tint_mask else np.float32(1.0))
                surf_col = mix(surf_col, pat_surf[..., :3], paint_cov[..., None])
                surf_metal = mix(surf_metal, pat_props[..., 0], paint_cov)
                surf_cloth = mix(surf_cloth, pat_cloth_val, paint_cov)
                surf_rough_xy = mix(surf_rough_xy, pat_props[..., 1:2], paint_cov[..., None])
                if is_puffy:
                    bevel_col = mix(surf_col, pat_surf[..., :3], paint_cov[..., None])

        bevel_t = saturate(bevel_u)
        sub_burn = smoothstep(vec2s["sub_burn_mm"][..., 0], vec2s["sub_burn_mm"][..., 1], burn_raw)
        surf_burn = smoothstep(vec2s["surf_burn_mm"][..., 0], vec2s["surf_burn_mm"][..., 1], burn_raw)

        crevice_ao = saturate(
            np.float32(1.0)
            - saturate((eff_height + np.float32(0.01)) / dmg_soft)
            * (np.float32(1.0) - saturate((eff_height - np.float32(0.01)) / dmg_soft))
            * surf_mask
            * surf_height
            * np.float32(0.75)
        )
        occlusion = obj[..., 0] * mix(mix(sub_ao, surf_ao, surf_mask) * crevice_ao, np.float32(1.0), sub_burn)

        flat_n = np.broadcast_to(np.array((0.0, 0.0, 1.0), dtype=np.float32), shape + (3,))
        base_n = _decode_normal(_fit_rows(base_n_tex, size, row_c, u_c, v_c)) if base_n_tex is not None else flat_n
        comb_xy = base_n[..., :2] + mix(sub_n[..., :2], surf_n[..., :2], surf_mask[..., None]) * n_scale[..., None]
        comb_n = _normalize(np.concatenate((comb_xy, base_n[..., 2:3]), axis=-1))
        normal_out = _normalize(mix(comb_n, comb_n + bevel_n - flat_n, np.clip(np.abs(emboss_w), 0.0, 1.0)[..., None]))

        rough_xy = mix(sub_rough_xy, mix(surf_rough_xy, bevel_rough_xy, bevel_mask[..., None]), surf_mask[..., None]) * mix(
            np.float32(1.0), mix(scalars["sub_burn_rough"], scalars["surf_burn_rough"], bevel_t), burn_sat
        )[..., None]
        grime_drive = eff_height * occlusion * (wear_prog * np.float32(2.0))
        grime_base = mix(
            smoothstep(vec2s["sub_grime_mm"][..., 0], vec2s["sub_grime_mm"][..., 1], grime_drive),
            smoothstep(vec2s["surf_grime_mm"][..., 0], vec2s["surf_grime_mm"][..., 1], grime_drive),
            mix(surf_mask, np.float32(1.0) - bevel_mask, scalars["bevel_to_sub"]),
        ) * (np.float32(1.0) - np.minimum(rough_xy[..., 0], rough_xy[..., 1]))
        grime_amt = mix(grime_base, np.maximum(grime_base, scalars["burn_grime"]), burn_sat) * grime_rgba[..., 3]
        rough = mix(rough_xy[..., 0], rough_xy[..., 0] * scalars["grime_rough"], grime_amt)
        metal = mix(mix(sub_metal, mix(surf_metal, scalars["bevel_metal"], bevel_mask), surf_mask), scalars["burn_metal"], burn_sat) * (np.float32(1.0) - grime_amt)
        cloth = mix(mix(sub_cloth, mix(surf_cloth, scalars["bevel_cloth"], bevel_mask), surf_mask), scalars["burn_cloth"], burn_sat) * (np.float32(1.0) - metal)

        sub_final = mix(sub_col, sub_burn_col, sub_burn[..., None])
        surf_final = mix(surf_col, surf_burn_col, surf_burn[..., None])
        bevel_final = mix(mix(bevel_col, bevel_burn_col, surf_burn[..., None]), sub_final, (scalars["bevel_to_sub"] * (np.float32(1.0) - bevel_t))[..., None])
        combined = mix(sub_final, mix(surf_final, bevel_final, bevel_mask[..., None]), surf_mask[..., None])
        colour = mix(combined, grime_rgba[..., :3], grime_amt[..., None])
        _write_strip_out(p, out, y0, y1, colour, rough, metal, normal_out, occlusion, cloth)

    if size <= 256 and strip_rows >= size:
        run_strip(0, size, False)
    elif size <= 256 and strip_rows == _STRIP_ROWS:
        run_strip(0, size, False)
    else:
        strips = [(y0, min(y0 + strip_rows, size)) for y0 in range(0, size, strip_rows)]
        for done in [composite._pool().submit(run_strip, y0, y1, True) for y0, y1 in strips]:
            done.result()


# --------------------------------------------------------------------------- #
# glove cuff fit
# --------------------------------------------------------------------------- #
MIN_CUFF_SCALE = 0.74
MAX_CUFF_SCALE = 1.05  # snug cap so muscular bare cuffs never puff out bloated
MAX_CUFF_STRETCH = 1.05
CUFF_CLEARANCE = 0.0012  # metres (~1.2 mm) of snug gap outside the bare wrist's radial contour
SLEEVE_CUFF_CLEARANCE = 0.0075  # metres (7.5 mm) clearance inside a sleeve's true 3D outer wall
SLEEVE_CUFF_MAX_T = 1.125  # covers extended dress-shirt & SWAT tactical cuffs while protecting knuckles/thumb
BARE_WRIST_MAX_RADIUS = 0.044  # metres: bare wrist skin threshold (sleeves sit at or above 4.4 cm)
ARM_WEIGHT_MIN = 0.50  # minimum combined arm/hand bone weight for a body vertex to count as arm geometry
BARE_ARM_ISLAND_T_MIN = 0.55  # forearm skin tubes extend proximally below t=0.55; watches/bracelets sit above
SLEEVE_MAX_T_BARE = 1.12  # sleeves extending far past the wrist (e.g. SWAT R t=1.23) are never bare arms
TUCK_COLLAR_MARGIN_T = 0.006  # axial margin strictly past local per-angle cuff lip
TUCK_RAMP_SPAN_T = 0.030  # maximum smooth axial ramp width inside the glove interior cavity
TUCK_WALL_CLEARANCE = 0.0055  # keep interior bare-arm stub at least 5.5 mm inside the exact 3D glove inner wall
TUCK_MIN_RADIUS_RATIO = 0.65  # never collapse any tucked interior vertex below 65% of its rest radius
CUFF_INNER_MIN_RADIUS = 0.015  # metres: ignore tiny inner-hand/thumb-loop vertices (e.g. Hand Wraps)
CUFF_ARM_ORDER = 4  # Fourier harmonics of the smooth wrist contour
CUFF_SHAPE_ORDER = 4  # Fourier harmonics of the cuff's smooth inner contour
CUFF_PROFILE_SAMPLES = 360
CUFF_INNER_SECTORS = 24


def triangle_barycentric(p, p0, p1, p2) -> tuple[float, float, float]:
    """Clamped barycentric coordinates `(b0, b1, b2)` of 3D point `p` projected onto triangle `(p0, p1, p2)`."""
    a = np.asarray(p0, dtype=np.float64)
    b = np.asarray(p1, dtype=np.float64)
    c = np.asarray(p2, dtype=np.float64)
    q = np.asarray(p, dtype=np.float64)
    v0 = b - a
    v1 = c - a
    v2 = q - a
    d00 = float(np.dot(v0, v0))
    d01 = float(np.dot(v0, v1))
    d11 = float(np.dot(v1, v1))
    d20 = float(np.dot(v2, v0))
    d21 = float(np.dot(v2, v1))
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    w1 = (d11 * d20 - d01 * d21) / denom
    w2 = (d00 * d21 - d01 * d20) / denom
    w0 = 1.0 - w1 - w2
    w0 = max(0.0, w0)
    w1 = max(0.0, w1)
    w2 = max(0.0, w2)
    total = w0 + w1 + w2
    if total <= 1e-12:
        return (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
    return (w0 / total, w1 / total, w2 / total)


def interpolate_triangle_weights(
    w0: dict[str, float],
    w1: dict[str, float],
    w2: dict[str, float],
    bary: tuple[float, float, float],
    side: str,
) -> dict[str, float]:
    """Barycentrically interpolate arm/hand bone weights across a triangle and filter strictly to `side`."""
    b0, b1, b2 = bary
    merged: dict[str, float] = {}
    for w_dict, factor in ((w0, b0), (w1, b1), (w2, b2)):
        if factor <= 1e-6 or not w_dict:
            continue
        for name, val in w_dict.items():
            merged[name] = merged.get(name, 0.0) + float(val) * factor
    return filter_cuff_weights(merged, side)


def radial_tuck_shift(
    r_vert: float,
    r_wall: float,
    t_vert: float,
    t_start: float,
    ramp_span: float,
    *,
    clearance: float = TUCK_WALL_CLEARANCE,
    min_ratio: float = TUCK_MIN_RADIUS_RATIO,
) -> float:
    """Compute a strictly-inward (`<= 0`) radial shift in metres for a hidden interior bare-arm vertex."""
    if t_vert <= t_start or r_vert <= 1e-6 or not math.isfinite(r_wall):
        return 0.0
    r_limit = float(r_wall) - float(clearance)
    if r_vert <= r_limit:
        return 0.0
    span = max(1e-4, float(ramp_span))
    if t_vert >= t_start + span:
        ramp = 1.0
    else:
        u = (t_vert - t_start) / span
        ramp = u * u * (3.0 - 2.0 * u)
    r_goal = max(r_vert * float(min_ratio), r_limit)
    if r_goal >= r_vert:
        return 0.0
    return (r_goal - r_vert) * ramp


def per_angle_rim_table(
    t_vals: np.ndarray,
    u_vals: np.ndarray,
    v_vals: np.ndarray,
    *,
    center: tuple[float, float] = (0.0, 0.0),
    percentile: float = 5.0,
    n_sectors: int = CUFF_INNER_SECTORS,
    min_radius: float = CUFF_INNER_MIN_RADIUS,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Build periodic `(ext_angles, ext_t)` lookup table of a cuff/sleeve boundary around `center`."""
    t_arr = np.asarray(t_vals, dtype=np.float64)
    du = np.asarray(u_vals, dtype=np.float64) - float(center[0])
    dv = np.asarray(v_vals, dtype=np.float64) - float(center[1])
    r_arr = np.hypot(du, dv)
    valid = np.isfinite(t_arr) & np.isfinite(r_arr) & (r_arr >= float(min_radius))
    if int(np.sum(valid)) < 8:
        return None
    t_v = t_arr[valid]
    ang = np.arctan2(dv[valid], du[valid])
    edges = np.linspace(-math.pi, math.pi, n_sectors + 1)
    centres = 0.5 * (edges[:-1] + edges[1:])
    sec = np.clip(np.floor((ang + math.pi) / (2.0 * math.pi) * n_sectors).astype(np.int32), 0, n_sectors - 1)
    sec_t = np.full(n_sectors, np.nan, dtype=np.float64)
    for s in range(n_sectors):
        vals = t_v[sec == s]
        if len(vals) > 0:
            sec_t[s] = float(np.percentile(vals, percentile))
    ok = np.isfinite(sec_t)
    if int(np.sum(ok)) < 4:
        return None
    if not np.all(ok):
        va = centres[ok]
        vt = sec_t[ok]
        ext_a = np.concatenate((va - 2.0 * math.pi, va, va + 2.0 * math.pi))
        ext_t = np.concatenate((vt, vt, vt))
        sec_t = np.interp(centres, ext_a, ext_t)
    ext_centres = np.concatenate((centres - 2.0 * math.pi, centres, centres + 2.0 * math.pi))
    ext_vals = np.concatenate((sec_t, sec_t, sec_t))
    return ext_centres, ext_vals


def sleeved_cuff_bounds(t_sleeve_end: float) -> tuple[float, float, float, float]:
    """Return `(t_geom_full, t_geom_fade, t_w_full, t_w_fade)` covering tight dress sleeves up to `SLEEVE_CUFF_MAX_T`."""
    t_end = float(t_sleeve_end)
    t_geom_full = min(t_end - 0.005, SLEEVE_CUFF_MAX_T)
    t_geom_fade = min(t_geom_full + 0.025, SLEEVE_CUFF_MAX_T + 0.025)
    t_w_full = min(t_end - 0.015, SLEEVE_CUFF_MAX_T - 0.015)
    t_w_fade = min(t_end + 0.010, SLEEVE_CUFF_MAX_T + 0.010)
    return t_geom_full, t_geom_fade, t_w_full, t_w_fade


def sleeved_cuff_shifts(
    glove_t: np.ndarray,
    glove_u: np.ndarray,
    glove_v: np.ndarray,
    sleeve_t: np.ndarray,
    sleeve_u: np.ndarray,
    sleeve_v: np.ndarray,
    t_rim: float,
    t_sleeve_end: float,
    *,
    clearance: float = SLEEVE_CUFF_CLEARANCE,
    n_sectors: int = 16,
    min_radius: float = 0.018,
) -> tuple[np.ndarray, tuple[float, float]]:
    """Per-vertex radial inward shifts (<= 0) keeping a glove cuff cleanly inside an overlapping sleeve.

    Measures the sleeve's actual per-angle inner radius `r_sleeve(theta)` around
    its tessellation-invariant bounding-box midpoint and per-angle distal reach
    `t_end(theta)` (so angled dress-shirt cuffs like Number K / Getaway Sally
    stay clear even under 60-degree wrist bends without pinching), and shrinks
    ONLY glove vertices covered by the sleeve whose radius exceeds
    `r_sleeve(theta) - clearance`.
    """
    gt = np.asarray(glove_t, dtype=np.float64)
    gu = np.asarray(glove_u, dtype=np.float64)
    gv = np.asarray(glove_v, dtype=np.float64)
    shifts = np.zeros(len(gt), dtype=np.float64)
    if len(gt) == 0:
        return shifts, (0.0, 0.0)

    st = np.asarray(sleeve_t, dtype=np.float64)
    su = np.asarray(sleeve_u, dtype=np.float64)
    sv = np.asarray(sleeve_v, dtype=np.float64)
    band = np.isfinite(st) & np.isfinite(su) & np.isfinite(sv) & (st >= float(t_rim) - 0.03) & (st <= float(t_sleeve_end) + 0.030)
    if int(np.sum(band)) < 6:
        band = np.isfinite(st) & np.isfinite(su) & np.isfinite(sv)
    if int(np.sum(band)) < 6:
        return shifts, (0.0, 0.0)
    st_b, su_b, sv_b = st[band], su[band], sv[band]

    # Bounding-box midpoint of the distal sleeve hem: immune to dense button/placket
    # tessellation (e.g. Number K / Getaway Sally's 50-vertex cuff placket) that
    # would otherwise skew np.median() off-center by 10+ mm.
    distal = st_b >= float(t_sleeve_end) - 0.08
    if int(np.sum(distal)) >= 6:
        cu = 0.5 * (float(np.min(su_b[distal])) + float(np.max(su_b[distal])))
        cv = 0.5 * (float(np.min(sv_b[distal])) + float(np.max(sv_b[distal])))
    else:
        cu = 0.5 * (float(np.min(su_b)) + float(np.max(su_b)))
        cv = 0.5 * (float(np.min(sv_b)) + float(np.max(sv_b)))

    sr = np.hypot(su_b - cu, sv_b - cv)
    valid_s = sr >= min_radius
    if int(np.sum(valid_s)) < 6:
        return shifts, (cu, cv)
    st_b, su_b, sv_b, sr = st_b[valid_s], su_b[valid_s], sv_b[valid_s], sr[valid_s]
    s_theta = np.arctan2(sv_b - cv, su_b - cu)
    s_sec = np.clip(np.floor((s_theta + math.pi) / (2.0 * math.pi) * n_sectors).astype(np.int32), 0, n_sectors - 1)

    # Per-sector inner cuff radius and per-sector distal reach (handles angled shirt cuffs).
    distal_mask = st_b >= float(t_sleeve_end) - 0.08
    sector_edges = np.linspace(-math.pi, math.pi, n_sectors + 1)
    sector_centres = 0.5 * (sector_edges[:-1] + sector_edges[1:])
    sector_clear = np.full(n_sectors, np.nan, dtype=np.float64)
    sector_t_end = np.full(n_sectors, np.nan, dtype=np.float64)
    for s in range(n_sectors):
        in_s = s_sec == s
        vals_all = sr[in_s]
        vals_dist = sr[in_s & distal_mask]
        cands = []
        if len(vals_all) > 0:
            cands.append(float(np.percentile(vals_all, 15)))
        if len(vals_dist) > 0:
            cands.append(float(np.percentile(vals_dist, 15)))
        if cands:
            sector_clear[s] = max(min_radius, min(cands) - float(clearance))
        if int(np.sum(in_s)) >= 2:
            sector_t_end[s] = min(float(np.percentile(st_b[in_s], 95)), SLEEVE_CUFF_MAX_T)

    # Periodically interpolate any sparse/empty angular sectors so no sharp step or buckle pinch occurs.
    valid_r = np.isfinite(sector_clear)
    if not np.any(valid_r):
        return shifts, (cu, cv)
    if not np.all(valid_r):
        va = sector_centres[valid_r]
        vr = sector_clear[valid_r]
        ext_a = np.concatenate((va - 2.0 * math.pi, va, va + 2.0 * math.pi))
        ext_r = np.concatenate((vr, vr, vr))
        sector_clear = np.interp(sector_centres, ext_a, ext_r)
    valid_t = np.isfinite(sector_t_end)
    if np.any(valid_t) and not np.all(valid_t):
        va = sector_centres[valid_t]
        vt = sector_t_end[valid_t]
        ext_a = np.concatenate((va - 2.0 * math.pi, va, va + 2.0 * math.pi))
        ext_t = np.concatenate((vt, vt, vt))
        sector_t_end = np.interp(sector_centres, ext_a, ext_t)
    elif not np.any(valid_t):
        sector_t_end[:] = min(float(t_sleeve_end), SLEEVE_CUFF_MAX_T)

    # Smooth adjacent sectors conservatively so no thin gap opens between sparse sleeve polygons.
    smooth_clear = sector_clear.copy()
    smooth_t_end = sector_t_end.copy()
    for s in range(n_sectors):
        prev_s = (s - 1) % n_sectors
        next_s = (s + 1) % n_sectors
        smooth_clear[s] = min(sector_clear[s], 0.5 * (sector_clear[prev_s] + sector_clear[next_s]) + 0.002)
        smooth_t_end[s] = max(sector_t_end[s], 0.5 * (sector_t_end[prev_s] + sector_t_end[next_s]))

    # Periodic interpolation tables for smooth continuous per-angle lookup (zero sector seams).
    ext_centres = np.concatenate((sector_centres - 2.0 * math.pi, sector_centres, sector_centres + 2.0 * math.pi))
    ext_clear = np.concatenate((smooth_clear, smooth_clear, smooth_clear))
    ext_t_end = np.concatenate((smooth_t_end, smooth_t_end, smooth_t_end))

    t_geom_full_global, t_geom_fade_global, _t_w_full, _t_w_fade = sleeved_cuff_bounds(t_sleeve_end)
    for idx in range(len(gt)):
        t = float(gt[idx])
        if t > t_geom_fade_global + 0.015:
            continue
        ar = float(gu[idx]) - cu
        br = float(gv[idx]) - cv
        r0 = math.hypot(ar, br)
        if r0 < CUFF_INNER_MIN_RADIUS:
            continue
        ang = math.atan2(br, ar)
        b_idx = int(((ang + math.pi) / (2.0 * math.pi)) * n_sectors) % n_sectors
        sec_full = min(float(np.interp(ang, ext_centres, ext_t_end)) + 0.006, SLEEVE_CUFF_MAX_T)
        sec_fade = min(sec_full + 0.025, SLEEVE_CUFF_MAX_T + 0.025)
        t_full = max(t_geom_full_global, sec_full)
        t_fade = max(t_geom_fade_global, sec_fade)
        if t > t_fade:
            continue
        if t <= t_full:
            geom_w = 1.0
        else:
            x = 1.0 - (t - t_full) / max(t_fade - t_full, 1e-6)
            geom_w = x * x * (3.0 - 2.0 * x)
        if geom_w <= 1e-4:
            continue
        clear_r = float(np.interp(ang, ext_centres, ext_clear))
        local_slice = (s_sec == b_idx) & (np.abs(st_b - t) <= 0.045)
        if int(np.sum(local_slice)) >= 2:
            r_local = float(np.percentile(sr[local_slice], 15)) - float(clearance)
            clear_r = max(min_radius, min(clear_r, r_local))
        if r0 > clear_r:
            shift = (clear_r - r0) * geom_w
            if shift < -1e-6:
                shifts[idx] = shift
    return shifts, (cu, cv)


def accessory_overlaps_cuff_rim(t_min: float, t_max: float, t_rim: float) -> bool:
    """True when a watch or bracelet island genuinely overlaps the glove's cuff rim."""
    return float(t_max) > float(t_rim) + 0.008 and float(t_min) <= float(t_rim) + 0.05


def is_interior_wrist_cap(
    t_min: float,
    wrist_radii,
    t_rim: float,
    *,
    shares_forearm_mat: bool,
    max_bare_radius: float = BARE_WRIST_MAX_RADIUS,
) -> bool:
    """True for a small disconnected hem/cap ring strictly inside the glove sharing the forearm material."""
    if not shares_forearm_mat or float(t_min) < float(t_rim) + 0.015:
        return False
    radii = np.asarray(wrist_radii, dtype=np.float64)
    radii = radii[np.isfinite(radii)]
    if len(radii) == 0:
        return False
    return float(np.median(radii)) < float(max_bare_radius)


def slice_arm_edges_at_t(
    edges: np.ndarray,
    t_vals: np.ndarray,
    u_vals: np.ndarray,
    v_vals: np.ndarray,
    t_plane: float,
    valid_mask: np.ndarray | None = None,
) -> list[tuple[int, int, float, float, float]]:
    """Intersect mesh edges straddling `t = t_plane`; return `(v0, v1, alpha, u, v)` tuples."""
    if len(edges) == 0:
        return []
    v0 = edges[:, 0]
    v1 = edges[:, 1]
    if valid_mask is not None:
        keep = valid_mask[v0] & valid_mask[v1]
        if not np.any(keep):
            return []
        v0 = v0[keep]
        v1 = v1[keep]
    t0 = t_vals[v0]
    t1 = t_vals[v1]
    dt = t1 - t0
    tp = float(t_plane)
    straddle = ((t0 - tp) * (t1 - tp) <= 0.0) & (np.abs(dt) > 1e-6)
    if not np.any(straddle):
        return []
    sv0 = v0[straddle]
    sv1 = v1[straddle]
    st0 = t0[straddle]
    sdt = dt[straddle]
    alphas = np.clip((tp - st0) / sdt, 0.0, 1.0)
    su = u_vals[sv0] * (1.0 - alphas) + u_vals[sv1] * alphas
    sv = v_vals[sv0] * (1.0 - alphas) + v_vals[sv1] * alphas
    return [
        (int(i0), int(i1), float(a), float(ua), float(va))
        for i0, i1, a, ua, va in zip(sv0, sv1, alphas, su, sv)
    ]


def is_arm_hand_bone(bone_name: str, side: str) -> bool:
    """True when `bone_name` belongs strictly to `side`'s lower-arm, hand, or finger chain."""
    if side not in ("L", "R") or not bone_name:
        return False
    if bone_name == f"hand_{side}" or bone_name == f"arm_lower_{side}" or bone_name.startswith(f"arm_lower_{side}_"):
        return True
    return bone_name.startswith("finger_") and bone_name.endswith(f"_{side}")


def is_cuff_harmonize_bone(bone_name: str, side: str) -> bool:
    """True when `bone_name` is allowed to be written onto a glove cuff rim vertex on `side`."""
    if side not in ("L", "R") or not bone_name:
        return False
    return bone_name == f"hand_{side}" or bone_name == f"arm_lower_{side}" or bone_name.startswith(f"arm_lower_{side}_")


def arm_hand_weight(weights: dict[str, float], side: str) -> float:
    """Combined vertex weight on `side`'s lower-arm, hand, and finger bones."""
    return sum(float(w) for name, w in weights.items() if w > 0.0 and is_arm_hand_bone(name, side))


def filter_cuff_weights(
    weights: dict[str, float],
    side: str,
    *,
    max_bones: int = 4,
    min_weight: float = 0.004,
) -> dict[str, float]:
    """Keep ONLY `side`'s forearm/hand bone weights (`arm_lower_*`, `hand_*`) and re-normalize to 1.0."""
    allowed = [(name, float(val)) for name, val in weights.items() if val > 0.0 and is_cuff_harmonize_bone(name, side)]
    if not allowed:
        return {}
    total_raw = sum(val for _name, val in allowed)
    if total_raw <= 0.0:
        return {}
    ranked = sorted(((name, val / total_raw) for name, val in allowed), key=lambda item: -item[1])
    chosen = {name: val for name, val in ranked[:max_bones] if val > min_weight}
    norm = sum(chosen.values())
    if norm <= 0.0:
        return {}
    return {name: val / norm for name, val in chosen.items()}


def blend_cuff_weights(
    old_weights: dict[str, float],
    target_weights: dict[str, float],
    blend: float,
    side: str,
    *,
    max_bones: int = 4,
    min_weight: float = 0.001,
) -> dict[str, float]:
    """Blend a glove cuff vertex's weights toward `target_weights`, strictly rejecting non-arm bones."""
    t = max(0.0, min(1.0, float(blend)))
    safe_old = {name: float(val) for name, val in old_weights.items() if val > 1e-5 and is_arm_hand_bone(name, side)}
    old_norm = sum(safe_old.values())
    if old_norm > 0.0:
        safe_old = {name: val / old_norm for name, val in safe_old.items()}
    safe_target = filter_cuff_weights(target_weights, side, max_bones=max_bones)
    if not safe_target:
        return safe_old
    combined = {}
    for name in set(safe_old) | set(safe_target):
        val = safe_old.get(name, 0.0) * (1.0 - t) + safe_target.get(name, 0.0) * t
        if val > min_weight:
            combined[name] = val
    ranked = sorted(combined.items(), key=lambda item: -item[1])[:max_bones]
    total = sum(val for _name, val in ranked)
    if total <= 0.0:
        return safe_old
    return {name: val / total for name, val in ranked}


def classify_wrist_island(
    t_min: float,
    t_max: float,
    wrist_radii,
    *,
    is_bare_arm_mat: bool = False,
    max_bare_radius: float = BARE_WRIST_MAX_RADIUS,
) -> str:
    """Classify an arm-weighted mesh island near the wrist as `'bare_arm'`, `'accessory'`, or `'sleeve'`.

    - Bare forearms are continuous forearm tubes (`t_min <= 0.55`) with slim wrist
      cross-sections (`median_r < 4.4 cm`) that terminate near the wrist (`t_max < 1.12`).
    - Watches, bracelets, and bangles are localized rings/props (`t_min > 0.55`)
      that do not extend back up the forearm toward the elbow.
    - Jacket/shirt sleeves are either thick tubes (`median_r >= 4.4 cm`), long
      sleeves reaching past the hand (`t_max >= 1.12`), or thick separate cuff
      islands (`t_min > 0.55`, `median_r >= 4.4 cm`, `t_max >= 1.02`).
    """
    radii = np.asarray(wrist_radii, dtype=np.float64)
    radii = radii[np.isfinite(radii)]
    if len(radii) == 0:
        return "accessory"
    med_r = float(np.median(radii))
    if is_bare_arm_mat and med_r < max_bare_radius and t_max < SLEEVE_MAX_T_BARE:
        return "bare_arm"
    if t_min > BARE_ARM_ISLAND_T_MIN:
        if med_r >= max_bare_radius and t_max >= 1.02:
            return "sleeve"
        return "accessory"
    if med_r >= max_bare_radius or t_max >= SLEEVE_MAX_T_BARE:
        return "sleeve"
    return "bare_arm"


def interior_tuck_shifts(
    body_t: np.ndarray,
    body_u: np.ndarray,
    body_v: np.ndarray,
    glove_t: np.ndarray,
    glove_u: np.ndarray,
    glove_v: np.ndarray,
    *,
    center: tuple[float, float] = (0.0, 0.0),
    collar_margin_t: float = TUCK_COLLAR_MARGIN_T,
    ramp_span_t: float | None = None,
    wall_clearance: float = TUCK_WALL_CLEARANCE,
    min_radius_ratio: float = TUCK_MIN_RADIUS_RATIO,
    n_sectors: int = CUFF_INNER_SECTORS,
) -> np.ndarray:
    """Per-vertex radial inward shifts (metres, <= 0) for strictly hidden bare-arm stub vertices.

    Computes the glove's actual per-angle collar opening `t_rim_local(theta)` so
    visible forearm skin outside or at the glove opening is 100% untouched (zero
    pencil-wrist pinching). Only bare-arm vertices strictly inside the glove
    cavity (`t > t_rim_local(theta) + collar_margin_t`) whose radial distance
    exceeds the fitted glove's local inner wall minus `wall_clearance` are gently
    nudged inward, ramping adaptively before `t_arm_end`, and never below
    `min_radius_ratio` of their rest radius.
    """
    bt = np.asarray(body_t, dtype=np.float64)
    bu = np.asarray(body_u, dtype=np.float64) - float(center[0])
    bv = np.asarray(body_v, dtype=np.float64) - float(center[1])
    shifts = np.zeros(len(bt), dtype=np.float64)
    if len(bt) == 0:
        return shifts

    gt = np.asarray(glove_t, dtype=np.float64)
    gu = np.asarray(glove_u, dtype=np.float64) - float(center[0])
    gv = np.asarray(glove_v, dtype=np.float64) - float(center[1])
    gr = np.hypot(gu, gv)
    valid_g = np.isfinite(gt) & np.isfinite(gr) & (gr >= CUFF_INNER_MIN_RADIUS)
    if int(np.sum(valid_g)) < 8:
        return shifts
    gt, gu, gv, gr = gt[valid_g], gu[valid_g], gv[valid_g], gr[valid_g]
    g_theta = np.arctan2(gv, gu)

    # Per-angle local collar opening t_rim_local(theta).
    sector_edges = np.linspace(-math.pi, math.pi, n_sectors + 1)
    sector_centres = 0.5 * (sector_edges[:-1] + sector_edges[1:])
    g_sec = np.clip(np.floor((g_theta + math.pi) / (2.0 * math.pi) * n_sectors).astype(np.int32), 0, n_sectors - 1)
    sector_t_rim = np.full(n_sectors, np.nan, dtype=np.float64)
    for s in range(n_sectors):
        vals = gt[g_sec == s]
        if len(vals) > 0:
            sector_t_rim[s] = float(np.percentile(vals, 5))
    valid_sec = np.isfinite(sector_t_rim)
    if int(np.sum(valid_sec)) < 4:
        return shifts
    if not np.all(valid_sec):
        va = sector_centres[valid_sec]
        vt = sector_t_rim[valid_sec]
        ext_a = np.concatenate((va - 2.0 * math.pi, va, va + 2.0 * math.pi))
        ext_t = np.concatenate((vt, vt, vt))
        sector_t_rim = np.interp(sector_centres, ext_a, ext_t)

    # Periodic interpolation table for smooth per-vertex t_rim_local(theta).
    ext_centres = np.concatenate((sector_centres - 2.0 * math.pi, sector_centres, sector_centres + 2.0 * math.pi))
    ext_rims = np.concatenate((sector_t_rim, sector_t_rim, sector_t_rim))

    br = np.hypot(bu, bv)
    b_theta = np.arctan2(bv, bu)
    local_rim = np.interp(b_theta, ext_centres, ext_rims)
    t_start = local_rim + float(collar_margin_t)

    cand = np.flatnonzero(np.isfinite(bt) & np.isfinite(br) & (br > 1e-5) & (bt > t_start) & (bt <= 1.25))
    if len(cand) == 0:
        return shifts

    if ramp_span_t is None:
        t_arm_end = float(np.max(bt[cand]))
        t_rim_med = float(np.median(sector_t_rim))
        eff_ramp = min(TUCK_RAMP_SPAN_T, max(0.012, (t_arm_end - t_rim_med) * 0.55))
    else:
        eff_ramp = max(1e-4, float(ramp_span_t))

    ang_window = math.pi / 6.0  # +/- 30 degrees around vertex angle
    t_window = 0.035
    for idx in cand:
        ti = float(bt[idx])
        ri = float(br[idx])
        th = float(b_theta[idx])
        ang_diff = np.abs(np.arctan2(np.sin(g_theta - th), np.cos(g_theta - th)))
        near = (np.abs(gt - ti) <= t_window) & (ang_diff <= ang_window)
        if not near.any():
            continue
        r_wall = float(np.percentile(gr[near], 35))
        r_limit = r_wall - float(wall_clearance)
        if ri <= r_limit:
            continue  # already safely inside the fitted glove wall
        ts = float(t_start[idx])
        te = ts + eff_ramp
        if ti >= te:
            ramp = 1.0
        else:
            u = (ti - ts) / max(te - ts, 1e-6)
            ramp = u * u * (3.0 - 2.0 * u)
        r_goal = max(ri * float(min_radius_ratio), r_limit)
        if r_goal < ri:
            shifts[idx] = (r_goal - ri) * ramp
    return shifts


@dataclass(frozen=True)
class CuffFit:
    """Radial scale around the forearm axis that fits a glove cuff onto a wrist."""

    scale: float
    arm_radius: float
    cuff_radius: float


@dataclass(frozen=True)
class CuffProfileFit:
    """Per-angle radial fit that wraps a glove cuff around an elliptical bare wrist."""

    arm_coeffs: tuple[float, ...]  # Fourier coefficients of the fitted wrist contour (with clearance)
    cuff_coeffs: tuple[float, ...]  # Fourier coefficients of the cuff's smooth inner contour
    clearance: float
    scale: float  # median per-angle scale, for logging
    arm_radius: float
    cuff_radius: float
    min_scale: float = MIN_CUFF_SCALE
    max_scale: float = MAX_CUFF_SCALE
    center: tuple[float, float] = (0.0, 0.0)  # local 2D wrist centroid (u0, v0) in forearm (u, v) space

    def target_radius(self, theta: float) -> float:
        """Radial distance from `center` the cuff's inner wall should sit at."""
        return max(1e-4, _fourier_eval(self.arm_coeffs, theta))

    def cuff_radius_at(self, theta: float) -> float:
        """Estimated rest inner-wall radius of the cuff from `center` at angle `theta`."""
        return max(1e-4, _fourier_eval(self.cuff_coeffs, theta))

    def scale_at(self, theta: float) -> float:
        """Radial scale factor for a cuff vertex at angle `theta` (never exceeds `max_scale`)."""
        cuff = self.cuff_radius_at(theta)
        return min(self.max_scale, max(self.min_scale, self.target_radius(theta) / cuff))

    def delta_at(self, theta: float) -> float:
        """Thickness-preserving radial shift in metres at angle `theta` (<= 0 when `max_scale <= 1.0`)."""
        cuff = self.cuff_radius_at(theta)
        return cuff * (self.scale_at(theta) - 1.0)


def _fourier_design(theta: np.ndarray, order: int) -> np.ndarray:
    columns = [np.ones_like(theta)]
    for k in range(1, order + 1):
        columns.append(np.cos(k * theta))
        columns.append(np.sin(k * theta))
    return np.column_stack(columns)


def _fourier_fit(radii: np.ndarray, theta: np.ndarray, order: int) -> np.ndarray:
    coeffs, *_ = np.linalg.lstsq(_fourier_design(theta, order), radii, rcond=None)
    return coeffs


def _fourier_values(coeffs, theta: np.ndarray) -> np.ndarray:
    order = (len(coeffs) - 1) // 2
    return _fourier_design(theta, order) @ np.asarray(coeffs, dtype=np.float64)


def _fourier_eval(coeffs, theta: float) -> float:
    value = float(coeffs[0])
    for k in range(1, (len(coeffs) - 1) // 2 + 1):
        value += float(coeffs[2 * k - 1]) * math.cos(k * theta) + float(coeffs[2 * k]) * math.sin(k * theta)
    return value


def _convex_hull(points: np.ndarray) -> np.ndarray:
    """2D convex hull (monotonic chain) of points, counter-clockwise."""
    pts = sorted({(round(float(p[0]), 9), round(float(p[1]), 9)) for p in points})
    if len(pts) <= 2:
        return np.asarray(pts, dtype=np.float64)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0.0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0.0:
            upper.pop()
        upper.append(p)
    return np.asarray(lower[:-1] + upper[:-1], dtype=np.float64)


def _hull_radial(hull: np.ndarray, theta: np.ndarray) -> np.ndarray:
    """Distance from the origin to a convex polygon along rays at `theta`."""
    out = np.full(len(theta), np.nan, dtype=np.float64)
    if len(hull) < 3 or len(theta) == 0:
        return out
    dx = np.cos(theta)[:, None]
    dy = np.sin(theta)[:, None]
    x1 = hull[:, 0][None, :]
    y1 = hull[:, 1][None, :]
    nxt = np.roll(hull, -1, axis=0)
    ex = (nxt[:, 0] - hull[:, 0])[None, :]
    ey = (nxt[:, 1] - hull[:, 1])[None, :]
    den = dx * ey - dy * ex
    valid_den = np.abs(den) >= 1e-12
    safe_den = np.where(valid_den, den, 1.0)
    t = (x1 * ey - y1 * ex) / safe_den
    u = (x1 * dy - y1 * dx) / safe_den
    hit = valid_den & (t > 0.0) & (u >= -1e-9) & (u <= 1.0 + 1e-9)
    best = np.max(np.where(hit, t, -np.inf), axis=1)
    return np.where(np.isfinite(best), best, np.nan)


def cuff_fit(
    arm_points,
    cuff_points,
    *,
    clearance: float = CUFF_CLEARANCE,
    min_scale: float = MIN_CUFF_SCALE,
    max_scale: float = 1.0,
) -> CuffFit | None:
    """How much to shrink a glove cuff around a bare wrist, or None when it fits."""
    arm = np.asarray(arm_points, dtype=np.float64)
    cuff = np.asarray(cuff_points, dtype=np.float64)
    if arm.ndim != 2 or cuff.ndim != 2 or arm.shape[1] != 3 or cuff.shape[1] != 3:
        return None
    arm = arm[np.all(np.isfinite(arm), axis=1)]
    cuff = cuff[np.all(np.isfinite(cuff), axis=1)]
    if len(arm) < 4 or len(cuff) < 4:
        return None
    arm_radius = float(np.max(np.hypot(arm[:, 1], arm[:, 2])))
    cuff_radius = float(np.max(np.hypot(cuff[:, 1], cuff[:, 2])))
    if cuff_radius <= 1e-6 or arm_radius <= 1e-6:
        return None
    ratio = (arm_radius + clearance) / cuff_radius
    if ratio >= max_scale:
        return None
    scale = round(max(min_scale, ratio), 4)
    return CuffFit(scale=scale, arm_radius=round(arm_radius, 5), cuff_radius=round(cuff_radius, 5))


def filter_bare_wrist_points(
    arm_points,
    *,
    max_radius: float = BARE_WRIST_MAX_RADIUS,
) -> tuple[np.ndarray, tuple[float, float]] | None:
    """Reject jacket sleeves and watch/bracelet outliers; return `(clean_arm, (u0, v0))` or None.

    `arm_points` are `(t, u, v)` samples at the cuff rim slice. Uses distance from
    the forearm bone axis `(0, 0)` to reliably distinguish thick jacket sleeves
    (`median_r_bone >= max_radius`) from bare wrists, rejects radial watch/bracelet
    outliers, and requires a full-ring angular span before computing the local 2D
    wrist centroid `(u0, v0)`.
    """
    arm = np.asarray(arm_points, dtype=np.float64)
    if arm.ndim != 2 or arm.shape[1] != 3:
        return None
    arm = arm[np.all(np.isfinite(arm), axis=1)]
    if len(arm) < 4:
        return None
    r_bone = np.hypot(arm[:, 1], arm[:, 2])
    med_r_bone = float(np.median(r_bone))
    if med_r_bone >= max_radius:
        return None  # thick jacket sleeve: leave untouched
    # Reject watch/bracelet/sleeve-edge radial outliers protruding far past bare skin.
    outlier_cap = min(max_radius, max(med_r_bone * 1.35 + 0.004, 0.01))
    clean = arm[r_bone <= outlier_cap]
    if len(clean) < 4:
        return None
    # Bounding-box midpoint of the clean skin contour (robust to uneven tessellation).
    u0 = 0.5 * (float(np.min(clean[:, 1])) + float(np.max(clean[:, 1])))
    v0 = 0.5 * (float(np.min(clean[:, 2])) + float(np.max(clean[:, 2])))
    # Check angular coverage around (u0, v0) so a one-sided partial slice never collapses.
    angles = np.sort(np.arctan2(clean[:, 2] - v0, clean[:, 1] - u0))
    gaps = np.diff(np.concatenate((angles, [angles[0] + 2.0 * math.pi])))
    if float(np.max(gaps)) > math.radians(160.0):
        return None
    # Re-verify median radius around the local centroid too.
    if float(np.median(np.hypot(clean[:, 1] - u0, clean[:, 2] - v0))) >= max_radius:
        return None
    return clean, (u0, v0)


def _cuff_inner_contour(cuff_uv: np.ndarray, grid: np.ndarray) -> np.ndarray | None:
    """Estimate the cuff's smooth cuff-wall radial contour around the origin at `grid` angles.

    Uses the per-sector median (`p50`) rather than low inner-fold percentiles so
    inner wrist-liner creases do not mask oversized outer bell collars on Sport,
    Driver, and Moto gloves.
    """
    cuff_r = np.hypot(cuff_uv[:, 0], cuff_uv[:, 1])
    cuff_theta = np.arctan2(cuff_uv[:, 1], cuff_uv[:, 0])
    n_sectors = CUFF_INNER_SECTORS
    sector_edges = np.linspace(-math.pi, math.pi, n_sectors + 1)
    sector_centres = 0.5 * (sector_edges[:-1] + sector_edges[1:])
    sector_r = np.full(n_sectors, np.nan, dtype=np.float64)
    idx = np.clip(np.floor((cuff_theta + math.pi) / (2.0 * math.pi) * n_sectors).astype(np.int32), 0, n_sectors - 1)
    for s in range(n_sectors):
        vals = cuff_r[idx == s]
        if len(vals) > 0:
            sector_r[s] = float(np.percentile(vals, 50))
    valid = np.isfinite(sector_r)
    if int(np.sum(valid)) < 4:
        return None
    if not np.all(valid):
        # Periodic linear interpolation across any empty angular sectors.
        v_angles = sector_centres[valid]
        v_radii = sector_r[valid]
        ext_angles = np.concatenate((v_angles - 2.0 * math.pi, v_angles, v_angles + 2.0 * math.pi))
        ext_radii = np.concatenate((v_radii, v_radii, v_radii))
        sector_r = np.interp(sector_centres, ext_angles, ext_radii)
    order = min(CUFF_SHAPE_ORDER, max(1, (int(np.sum(valid)) - 1) // 2))
    coeffs = _fourier_fit(sector_r, sector_centres, order)
    if float(np.min(_fourier_values(coeffs, grid))) <= 1e-6:
        return None
    return coeffs


def cuff_profile_fit(
    arm_points,
    cuff_points,
    *,
    clearance: float = CUFF_CLEARANCE,
    min_scale: float = MIN_CUFF_SCALE,
    max_scale: float = MAX_CUFF_SCALE,
    stretch: float = MAX_CUFF_STRETCH,
    arm_order: int = CUFF_ARM_ORDER,
    cuff_order: int = CUFF_SHAPE_ORDER,
) -> CuffProfileFit | None:
    """Per-angle radial fit of a glove cuff onto a bare wrist (inward taper or capped expansion).

    `arm_points` are bare-wrist skin samples `(t, u, v)` at the cuff rim slice;
    `cuff_points` are cuff rim samples. Watches/bracelets/sleeves are rejected
    via `filter_bare_wrist_points`, the wrist contour is fitted around its local
    2D centroid `(u0, v0)`, tiny inner-hand/thumb-loop vertices (`r < 1.5 cm`)
    are excluded from the cuff wall contour, and per-angle scale is bounded to
    `[min_scale, min(max_scale, stretch)]` so slim wrists taper oversized bell
    collars inward while thick muscular wrists expand smoothly without ballooning.
    """
    filtered = filter_bare_wrist_points(arm_points)
    if filtered is None:
        return None
    arm, (u0, v0) = filtered
    cuff = np.asarray(cuff_points, dtype=np.float64)
    if cuff.ndim != 2 or cuff.shape[1] != 3:
        return None
    cuff = cuff[np.all(np.isfinite(cuff), axis=1)]
    if len(cuff) < 4:
        return None

    arm_uv = np.column_stack((arm[:, 1] - u0, arm[:, 2] - v0))
    cuff_uv_all = np.column_stack((cuff[:, 1] - u0, cuff[:, 2] - v0))
    cuff_r_all = np.hypot(cuff_uv_all[:, 0], cuff_uv_all[:, 1])
    cuff_uv = cuff_uv_all[cuff_r_all >= CUFF_INNER_MIN_RADIUS]
    if len(cuff_uv) < 4:
        return None

    arm_r = np.hypot(arm_uv[:, 0], arm_uv[:, 1])
    arm_theta = np.arctan2(arm_uv[:, 1], arm_uv[:, 0])
    arm_radius = float(np.percentile(arm_r, 95))
    cuff_r = np.hypot(cuff_uv[:, 0], cuff_uv[:, 1])
    cuff_radius = float(np.percentile(cuff_r, 95))
    if arm_radius <= 1e-6 or cuff_radius <= 1e-6:
        return None

    cap = min(float(max_scale), float(stretch))
    grid = np.linspace(-math.pi, math.pi, CUFF_PROFILE_SAMPLES, endpoint=False)
    arm_hull = _convex_hull(arm_uv)
    arm_hull_radial = _hull_radial(arm_hull, grid)
    if np.all(np.isfinite(arm_hull_radial)) and np.all(arm_hull_radial > 1e-6):
        order = min(arm_order, 2)
        arm_coeffs = _fourier_fit(arm_hull_radial, grid, order)
        hull_pred = _fourier_values(arm_coeffs, grid)
        extra = max(0.0, float(np.max(arm_hull_radial + clearance - hull_pred)))
        vert_pred = _fourier_values(arm_coeffs, arm_theta)
        extra = max(extra, float(np.max(arm_r + clearance - vert_pred)))
    else:
        order = min(arm_order, max(1, (len(arm) - 1) // 2))
        arm_coeffs = _fourier_fit(arm_r, arm_theta, order)
        predicted = _fourier_values(arm_coeffs, arm_theta)
        extra = max(0.0, float(np.max(arm_r + clearance - predicted)))
    arm_coeffs = arm_coeffs.copy()
    arm_coeffs[0] += extra

    cuff_coeffs = _cuff_inner_contour(cuff_uv, grid)
    if cuff_coeffs is None:
        return None
    target = _fourier_values(arm_coeffs, grid)
    shape = _fourier_values(cuff_coeffs, grid)
    ratios = np.clip(target / shape, min_scale, cap)
    if float(np.max(np.abs(ratios - 1.0))) < 0.01:
        return None  # cuff wall is already a close fit at every angle
    return CuffProfileFit(
        arm_coeffs=tuple(float(value) for value in arm_coeffs),
        cuff_coeffs=tuple(float(value) for value in cuff_coeffs),
        clearance=float(clearance),
        scale=round(float(np.median(ratios)), 4),
        arm_radius=round(arm_radius, 5),
        cuff_radius=round(cuff_radius, 5),
        min_scale=float(min_scale),
        max_scale=float(cap),
        center=(round(u0, 6), round(v0, 6)),
    )


# --------------------------------------------------------------------------- #
# forearm & upper-arm skinning repair (Valve authoring bug detection + LBS twist split)
# --------------------------------------------------------------------------- #
FOREARM_TWIST_RAMP_START_T = 0.22
FOREARM_TWIST_RAMP_END_T = 0.96
FOREARM_TWIST_RAMP_MAX = 0.85


@dataclass(frozen=True)
class ForearmRepairPlan:
    """Data-driven skinning repair flags for one arm side of a third-person agent."""

    swap_lower: bool = False
    swap_upper: bool = False
    missing_wrist_twist1: bool = False
    zero_twist0: bool = False
    stiff_forearm: bool = False

    @property
    def needs_repair(self) -> bool:
        return (
            self.swap_lower
            or self.swap_upper
            or self.missing_wrist_twist1
            or self.zero_twist0
        )


def detect_forearm_anomalies(
    *,
    prox_n: int,
    prox_lower: float,
    prox_twist1: float,
    mid_n: int,
    mid_lower: float,
    mid_twist0: float,
    wrist_n: int,
    wrist_twist0: float,
    wrist_twist1: float,
    wrist_hand: float,
    dist_upper_n: int = 0,
    dist_upper: float = 1.0,
    dist_upper_twist1: float = 0.0,
    has_twists: bool = True,
) -> ForearmRepairPlan:
    """Detect Valve arm-skinning defects strictly from per-side bone-weight averages.

    Catches three verified CS2 third-person body authoring bugs without hardcoding
    agent names:
    - `swap_lower`: `arm_lower_*_TWIST1` painted onto the proximal forearm/elbow
      where `arm_lower_*` belongs (`prox_twist1 > 0.60`, `prox_lower < 0.10`), e.g.
      Crasswater & Arno right arm.
    - `swap_upper`: `arm_upper_*_TWIST1` dominating the distal bicep/elbow
      (`dist_upper_twist1 > 0.42` and `> dist_upper`), e.g. Crasswater & Arno R,
      Jungle Raider `varianta` L.
    - `missing_wrist_twist1`: 3-DOF `hand_*` painted onto the bare wrist with
      virtually no `arm_lower_*_TWIST1` (`wrist_hand > 0.35`, `wrist_twist1 < 0.05`).
    - `zero_twist0` / `stiff_forearm`: intermediate 50% `arm_lower_*_TWIST` left
      unweighted (`mid_twist0 < 0.02`, `wrist_twist0 < 0.05`), causing severe LBS
      candy-wrapper collapse on wrist twists (e.g. `tm_professional`, `tm_phoenix`,
      `tm_balkan`, `tm_jungle_raider_variantd..f`).
    """
    swap_lower = prox_n >= 10 and prox_twist1 > 0.60 and prox_lower < 0.10
    swap_upper = (
        dist_upper_n >= 10
        and dist_upper_twist1 > 0.42
        and dist_upper_twist1 > dist_upper
    )
    # After a lower-arm swap moves TWIST1 -> arm_lower, the wrist has ~0 TWIST1 left.
    eff_wrist_twist1 = 0.0 if swap_lower else wrist_twist1
    missing_wrist_twist1 = (
        has_twists
        and wrist_n >= 10
        and wrist_hand > 0.35
        and eff_wrist_twist1 < 0.05
    )
    zero_twist0 = (
        has_twists
        and mid_n >= 10
        and mid_twist0 < 0.02
        and (wrist_n == 0 or wrist_twist0 < 0.05)
    )
    eff_mid_lower = (1.0 - mid_twist0) if swap_lower else mid_lower
    stiff_forearm = zero_twist0 and eff_mid_lower > 0.60
    return ForearmRepairPlan(
        swap_lower=swap_lower,
        swap_upper=swap_upper,
        missing_wrist_twist1=missing_wrist_twist1,
        zero_twist0=zero_twist0,
        stiff_forearm=stiff_forearm,
    )


def target_forearm_twist_frac(
    t: float,
    native_frac: float,
    *,
    stiff: bool,
    ramp_start: float = FOREARM_TWIST_RAMP_START_T,
    ramp_end: float = FOREARM_TWIST_RAMP_END_T,
    ramp_max: float = FOREARM_TWIST_RAMP_MAX,
) -> float:
    """Target forearm twist share in `[0, 1]` at axial position `t`.

    - When `stiff=False` (smooth Valve forearm that merely skipped the 50% `TWIST`
      bone, such as `tm_balkan`), preserves `native_frac` verbatim so routing
      through `split_forearm_twist_weights` eliminates LBS collapse without changing
      the twist curve.
    - When `stiff=True` (Valve left 75%+ of the forearm rigid on `arm_lower`,
      forcing all twist into the last few centimetres of the cuff/wrist), applies
      a smooth monotonic ramp from `ramp_start` to `ramp_end` taking `max` with
      `native_frac`.
    """
    clamped = min(1.0, max(0.0, float(native_frac)))
    if not stiff:
        return clamped
    span = max(1e-6, float(ramp_end) - float(ramp_start))
    u = min(1.0, max(0.0, (float(t) - float(ramp_start)) / span))
    ramp = u * float(ramp_max)
    return min(1.0, max(clamped, ramp))


def split_forearm_twist_weights(pool: float, twist_frac: float) -> tuple[float, float, float]:
    """Split forearm weight `pool` across adjacent `(arm_lower, TWIST, TWIST1)` bones only.

    Keeping every vertex blended exclusively between adjacent twist bones halves
    the maximum inter-bone rotation gap (`theta / 2` instead of `theta`), reducing
    LBS candy-wrapper radius collapse at 110 deg from ~43% down to ~11% while
    conserving `w_lower + w_twist0 + w_twist1 == pool` exactly.
    """
    p = max(0.0, float(pool))
    if p <= 0.0:
        return (0.0, 0.0, 0.0)
    s = min(1.0, max(0.0, float(twist_frac)))
    if s <= 0.5:
        w_t0 = p * (s * 2.0)
        return (p - w_t0, w_t0, 0.0)
    w_t1 = p * ((s - 0.5) * 2.0)
    return (0.0, p - w_t1, w_t1)
