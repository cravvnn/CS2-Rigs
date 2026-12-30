"""Map material shader specs and VMAT parsing (snow, glass, water, tint/UV2). No Blender imports here."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from . import finish, vpk
from .converter import Converter, ConverterError

SHADERS_READY_PROP = "cs2rig_shaders_ready"
SHADER_STATS_PROP = "cs2rig_shader_stats"
SNOW_GLINT_GROUP_NAME = "CS2_Map_SnowGlint"
GLASS_GROUP_NAME = "CS2_Map_Glass"
WATER_GROUP_NAME = "CS2_Map_Water"
LAYER_BLEND_GROUP_NAME = "CS2_Map_LayerBlend"
TINT_NODE_NAME = "CS2_Map_Tint"
NORMALS_CLEANED_PROP = "cs2rig_normals_cleaned"
BLEND_ATTR_NAME = "_TEXCOORD_4"

_MAX_VMAT_CANDIDATES = 256
_MAX_BLEND_TEXTURES = 64
_BATCH_ARG_LIMIT = 3600

_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_DUPLICATE_SUFFIX = re.compile(r"\.\d{3}$")
_DUMP_HEADER = re.compile(r"(?m)^\[(\d+)/(\d+)\]\s+(.+?)\s*$")
_SHADER_NAME_RE = re.compile(r'm_shaderName\s*=\s*"([^"]+)"')
_KV_PARAM_RE = re.compile(
    r'm_name\s*=\s*"([^"]+)"\s*,?\s*(?:m_(n|fl|v)Value|m_(value))\s*=\s*(\[[^\]]*\]|"[^"]*"|[^\s,}\]]+)',
    re.DOTALL,
)

_MAP_FOLDER_ALIASES: dict[str, tuple[str, ...]] = {
    "cs_office": ("cs_office", "office"),
    "cs_italy": ("cs_italy", "hr_italy", "italy"),
    "de_dust2": ("de_dust2", "de_dust", "hr_dust", "dust_massive", "dust"),
    "de_dust": ("de_dust", "hr_dust", "dust_massive", "dust"),
    "de_anubis": ("de_anubis", "anubis"),
    "de_ancient": ("de_ancient", "ancient"),
    "de_ancient_night": ("de_ancient", "ancient"),
    "de_inferno": ("de_inferno", "hr_inferno", "hr_i", "inferno"),
    "de_mirage": ("de_mirage", "mirage"),
    "de_nuke": ("de_nuke", "hr_nuke", "nuke"),
    "de_overpass": ("de_overpass", "hr_overpass", "overpass"),
    "de_train": ("de_train", "hr_train", "train"),
    "de_vertigo": ("de_vertigo", "hr_vertigo", "vertigo"),
    "de_cbble": ("de_cbble", "cbble"),
    "de_cache": ("de_cache", "cache"),
    "ar_pool_day": ("ar_pool_day", "pool_day"),
    "ar_baggage": ("ar_baggage", "baggage"),
    "ar_shoots": ("ar_shoots", "shoots"),
}

_GLASS_EXCLUDES = frozenset(
    (
        "frame",
        "bars",
        "metal",
        "opaque",
        "unlit",
        "stained",
        "decal",
        "overlay",
        "sky",
        "tool",
        "clip",
        "nodraw",
        "trigger",
        "brick",
        "wood",
        "concrete",
        "plaster",
        "stone",
        "bottle",
        "jar",
        "cup",
        "mug",
        "lamp",
        "bulb",
        "neon",
        "sign",
        "screen",
        "monitor",
        "mirror",
        "plastic",
        "trim",
        "sill",
        "mullion",
        "railing",
        "fence",
        "grate",
        "vehicle",
        "truck",
        "car_",
        "_car",
        "van_",
        "_van",
        "bus_",
        "train",
        "trike",
        "apartment_window",
        "windows_glass",
        "windowkit",
        "parallax",
        "shutter",
    )
)

_WATER_EXACT_HINTS = (
    "water_canal",
    "water_coast",
    "water_pool",
    "water_puddle",
    "water_river",
    "water_lake",
    "water_pond",
    "pool_water",
    "ancient_water",
    "overpass_water",
    "canal_water",
    "coast_water",
    "ocean_water",
    "sea_water",
    "fountain_water",
    "water_surface",
    "water_shallow",
    "water_deep",
)

_WATER_EXCLUDES = frozenset(
    (
        "water_bottle",
        "water_tank",
        "water_heater",
        "water_pipe",
        "water_tower",
        "water_pump",
        "water_cooler",
        "water_falling",
        "waterfall",
        "boat_water",
        "skybox",
        "sky_",
        "decal",
        "overlay",
        "stain",
        "damage",
        "mark",
        "sign",
        "label",
        "hydrant",
        "hose",
        "faucet",
        "sink",
        "bucket",
        "barrel",
        "jug",
        "wheel",
        "mill",
        "melon",
        "proof",
        "drip",
        "splash",
        "spray",
        "mist",
        "steam",
        "vapor",
        "tool",
        "clip",
        "nodraw",
        "trigger",
        "bottle",
        "tank",
        "heater",
        "pipe",
        "tower",
        "pump",
        "cooler",
    )
)

_WATER_CONTEXT_TOKENS = frozenset(
    (
        "canal",
        "coast",
        "pool",
        "puddle",
        "river",
        "lake",
        "pond",
        "ocean",
        "sea",
        "fountain",
        "stream",
        "creek",
        "lagoon",
        "harbor",
        "basin",
        "sewer",
        "swamp",
        "marsh",
        "anubis",
        "ancient",
        "overpass",
        "inferno",
        "italy",
        "aztec",
    )
)

_SNOW_EXCLUDES = frozenset(
    (
        "snowball",
        "icon",
        "decal",
        "overlay",
        "sky",
        "tool",
        "clip",
        "nodraw",
        "trigger",
        "sign",
        "poster",
        "tire",
        "plow",
        "shovel",
        "boot",
        "glove",
        "jacket",
    )
)


@dataclass(frozen=True)
class MapMaterialShader:
    """Normalized shader parameters for one CS2 map material."""

    name: str
    shader: str
    kind: str  # "snow" | "glass" | "water" | "tint" | "blend" | "opaque_window" | "standard"
    snow_glint: float = 0.0
    glass_tint: tuple[float, float, float] = (0.94, 0.97, 0.99)
    glass_transmission: float = 0.90
    glass_roughness: float = 0.04
    glass_ior: float = 1.52
    glass_no_shadow: bool = True
    water_fog_color: tuple[float, float, float] = (0.04, 0.34, 0.42)
    water_decay_color: tuple[float, float, float] = (0.55, 0.78, 0.80)
    water_ripple_strength: float = 0.55
    water_decay_strength: float = 10.0
    color_tint: tuple[float, float, float] | None = None
    uv2_detail_blend: float = 0.0
    uv2_detail_scale: tuple[float, float] = (4.0, 4.0)
    blend_color2: str = ""
    blend_normal2: str = ""
    blend_color2_file: str = ""
    blend_normal2_file: str = ""
    blend_scale2: tuple[float, float] = (1.0, 1.0)
    blend_tint2: tuple[float, float, float] | None = None
    emissive_clamp: float | None = None

    def as_dict(self) -> dict:
        data = {
            "name": self.name,
            "shader": self.shader,
            "kind": self.kind,
            "snow_glint": float(self.snow_glint),
            "glass_tint": [float(c) for c in self.glass_tint],
            "glass_transmission": float(self.glass_transmission),
            "glass_roughness": float(self.glass_roughness),
            "glass_ior": float(self.glass_ior),
            "glass_no_shadow": bool(self.glass_no_shadow),
            "water_fog_color": [float(c) for c in self.water_fog_color],
            "water_decay_color": [float(c) for c in self.water_decay_color],
            "water_ripple_strength": float(self.water_ripple_strength),
            "water_decay_strength": float(self.water_decay_strength),
            "color_tint": [float(c) for c in self.color_tint] if self.color_tint is not None else None,
            "uv2_detail_blend": float(self.uv2_detail_blend),
            "uv2_detail_scale": [float(v) for v in self.uv2_detail_scale],
        }
        if self.blend_color2:
            data["blend_color2"] = self.blend_color2
        if self.blend_normal2:
            data["blend_normal2"] = self.blend_normal2
        if self.blend_color2_file:
            data["blend_color2_file"] = self.blend_color2_file
        if self.blend_normal2_file:
            data["blend_normal2_file"] = self.blend_normal2_file
        if self.blend_scale2 != (1.0, 1.0):
            data["blend_scale2"] = [float(v) for v in self.blend_scale2]
        if self.blend_tint2 is not None:
            data["blend_tint2"] = [float(c) for c in self.blend_tint2]
        if self.emissive_clamp is not None:
            data["emissive_clamp"] = float(self.emissive_clamp)
        return data

    @classmethod
    def from_dict(cls, data: dict) -> MapMaterialShader | None:
        if not isinstance(data, dict):
            return None
        name = str(data.get("name") or "").strip()
        kind = str(data.get("kind") or "").strip().lower()
        if not name or kind not in ("snow", "glass", "water", "tint", "blend", "opaque_window", "standard"):
            return None
        shader = str(data.get("shader") or "inferred")
        raw_tint = data.get("color_tint")
        color_tint = _rgb_tuple(raw_tint, None) if raw_tint is not None else None
        raw_scale = data.get("uv2_detail_scale")
        scale = _vec2_tuple(raw_scale, (4.0, 4.0))
        raw_bscale = data.get("blend_scale2")
        blend_scale2 = _vec2_tuple(raw_bscale, (1.0, 1.0)) if raw_bscale is not None else (1.0, 1.0)
        raw_btint = data.get("blend_tint2")
        blend_tint2 = _rgb_tuple(raw_btint, None) if raw_btint is not None else None
        raw_em = data.get("emissive_clamp")
        emissive_clamp = _clamp(float(raw_em), 0.0, 10.0) if raw_em is not None else None
        return cls(
            name=name,
            shader=shader,
            kind=kind,
            snow_glint=_clamp(float(data.get("snow_glint", 0.0)), 0.0, 1.0),
            glass_tint=_rgb_tuple(data.get("glass_tint"), (0.94, 0.97, 0.99)),
            glass_transmission=_clamp(float(data.get("glass_transmission", 0.90)), 0.0, 1.0),
            glass_roughness=_clamp(float(data.get("glass_roughness", 0.04)), 0.0, 1.0),
            glass_ior=_clamp(float(data.get("glass_ior", 1.52)), 1.0, 2.5),
            glass_no_shadow=bool(data.get("glass_no_shadow", True)),
            water_fog_color=_rgb_tuple(data.get("water_fog_color"), (0.04, 0.34, 0.42)),
            water_decay_color=_rgb_tuple(data.get("water_decay_color"), (0.55, 0.78, 0.80)),
            water_ripple_strength=_clamp(float(data.get("water_ripple_strength", 0.55)), 0.0, 3.0),
            water_decay_strength=_clamp(float(data.get("water_decay_strength", 10.0)), 0.05, 200.0),
            color_tint=color_tint,
            uv2_detail_blend=_clamp(float(data.get("uv2_detail_blend", 0.0)), 0.0, 1.0),
            uv2_detail_scale=scale,
            blend_color2=str(data.get("blend_color2") or ""),
            blend_normal2=str(data.get("blend_normal2") or ""),
            blend_color2_file=str(data.get("blend_color2_file") or ""),
            blend_normal2_file=str(data.get("blend_normal2_file") or ""),
            blend_scale2=blend_scale2,
            blend_tint2=blend_tint2,
            emissive_clamp=emissive_clamp,
        )


def normalize_material_name(name: str) -> str:
    """Strip Blender `.001` and `__nolm` suffixes and return lowercase material stem."""
    stem = str(name or "").strip()
    if "/" in stem or "\\" in stem:
        stem = Path(stem.replace("\\", "/")).stem
    if stem.endswith("_c"):
        stem = stem[:-2]
    if stem.lower().endswith(".vmat"):
        stem = stem[:-5]
    if stem.endswith("__nolm"):
        stem = stem[:-6]
    stem = _DUPLICATE_SUFFIX.sub("", stem)
    if stem.endswith("__nolm"):
        stem = stem[:-6]
    return stem.lower()


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _floats(value) -> list[float]:
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            try:
                out.append(float(item))
            except (TypeError, ValueError):
                return []
        return out
    if isinstance(value, str):
        return [float(m) for m in _NUMBER.findall(value)]
    return []


def _rgb_tuple(value, default: tuple[float, float, float] | None) -> tuple[float, float, float] | None:
    nums = _floats(value)
    if len(nums) < 3:
        return default
    rgb = nums[:3]
    if max(rgb) > 1.01:
        rgb = [c / 255.0 for c in rgb]
    return (_clamp(rgb[0], 0.0, 1.0), _clamp(rgb[1], 0.0, 1.0), _clamp(rgb[2], 0.0, 1.0))


def _vec2_tuple(value, default: tuple[float, float]) -> tuple[float, float]:
    nums = _floats(value)
    if len(nums) >= 2:
        return (max(0.01, abs(nums[0])), max(0.01, abs(nums[1])))
    if len(nums) == 1:
        v = max(0.01, abs(nums[0]))
        return (v, v)
    return default


def _data_block(text: str) -> str:
    body = text.partition('--- Data for block "DATA" ---')[2]
    if body:
        body = body.split("--- Data for block", 1)[0]
    else:
        body = text
    body = body.partition("-->")[2] or body
    start = body.find("{")
    return body[start:] if start >= 0 else body


def _clean_resource_path(raw) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip().removeprefix("resource_name:").removeprefix("resource:").strip().strip('"')
    text = text.replace("\\", "/")
    if not text or "/default/default_" in text.lower():
        return ""
    return text


def _extract_kv3_params(
    text: str,
) -> tuple[str, dict[str, int], dict[str, float], dict[str, list[float]], dict[str, str]]:
    """Extract shader name and int/float/vector/texture parameter dicts from a compiled VMAT dump."""
    body = _data_block(text)
    shader = ""
    int_params: dict[str, int] = {}
    float_params: dict[str, float] = {}
    vec_params: dict[str, list[float]] = {}
    tex_params: dict[str, str] = {}

    try:
        parsed = finish.parse_kv3(body)
    except ValueError:
        parsed = None

    if isinstance(parsed, dict):
        raw_shader = parsed.get("m_shaderName")
        if isinstance(raw_shader, str):
            shader = raw_shader.strip()
        for entry in parsed.get("m_intParams") or ():
            if isinstance(entry, dict) and isinstance(entry.get("m_name"), str):
                raw_v = entry.get("m_nValue", entry.get("m_value"))
                if raw_v is not None:
                    try:
                        int_params[entry["m_name"]] = int(raw_v)
                    except (TypeError, ValueError):
                        pass
        for entry in parsed.get("m_floatParams") or ():
            if isinstance(entry, dict) and isinstance(entry.get("m_name"), str):
                raw_v = entry.get("m_flValue", entry.get("m_value"))
                if raw_v is not None:
                    try:
                        float_params[entry["m_name"]] = float(raw_v)
                    except (TypeError, ValueError):
                        pass
        for entry in parsed.get("m_vectorParams") or ():
            if isinstance(entry, dict) and isinstance(entry.get("m_name"), str):
                raw_v = entry.get("m_value")
                if raw_v is None:
                    raw_v = entry.get("m_vValue")
                nums = _floats(raw_v)
                if nums:
                    vec_params[entry["m_name"]] = nums
        for entry in parsed.get("m_textureParams") or ():
            if isinstance(entry, dict) and isinstance(entry.get("m_name"), str):
                raw_p = entry.get("m_pValue", entry.get("m_value"))
                cleaned = _clean_resource_path(raw_p)
                if cleaned:
                    tex_params[entry["m_name"]] = cleaned
        return shader, int_params, float_params, vec_params, tex_params

    # Fallback regex extraction for partial or exotic KV3 blocks.
    m_shader = _SHADER_NAME_RE.search(body)
    if m_shader:
        shader = m_shader.group(1).strip()
    for match in _KV_PARAM_RE.finditer(body):
        key = match.group(1)
        kind = match.group(2) or match.group(3)
        raw = match.group(4)
        if kind == "n":
            nums = _floats(raw)
            if nums:
                int_params[key] = int(nums[0])
        elif kind == "fl":
            nums = _floats(raw)
            if nums:
                float_params[key] = float(nums[0])
        elif kind in ("v", "value"):
            nums = _floats(raw)
            if nums:
                vec_params[key] = nums
    return shader, int_params, float_params, vec_params, tex_params


def _is_nonwhite_tint(rgb: tuple[float, float, float] | None) -> bool:
    if rgb is None:
        return False
    if max(rgb) <= 0.01:
        return False
    return max(abs(c - 1.0) for c in rgb) > 0.03


def _extract_tint_and_uv2(
    int_params: dict[str, int],
    float_params: dict[str, float],
    vec_params: dict[str, list[float]],
) -> tuple[tuple[float, float, float] | None, float, tuple[float, float]]:
    tint_amount = float_params.get("g_flModelTintAmount", 1.0)
    color_tint: tuple[float, float, float] | None = None
    if tint_amount > 0.01:
        for key in ("g_vColorTint", "g_vLayer1Tint"):
            if key in vec_params:
                candidate = _rgb_tuple(vec_params[key], None)
                if _is_nonwhite_tint(candidate):
                    # Blend toward white by tint_amount when < 1.0
                    amt = _clamp(tint_amount, 0.0, 1.0)
                    color_tint = tuple(1.0 + (c - 1.0) * amt for c in candidate)
                    break

    uv2_blend = 0.0
    uv2_scale = (4.0, 4.0)
    if int_params.get("F_DETAILTEXTURE", 0) == 1 or "g_vLayer1DetailTintAndBlend" in vec_params:
        detail_vec = vec_params.get("g_vLayer1DetailTintAndBlend")
        if detail_vec and len(detail_vec) >= 4:
            uv2_blend = _clamp(float(detail_vec[3]), 0.0, 1.0)
        elif "g_flDetailBlendFactor" in float_params:
            uv2_blend = _clamp(float(float_params["g_flDetailBlendFactor"]), 0.0, 1.0)
        elif int_params.get("F_DETAILTEXTURE", 0) == 1:
            uv2_blend = 0.25
        for scale_key in ("g_vDetailTexCoordScale", "g_vLayer1DetailScale"):
            if scale_key in vec_params:
                uv2_scale = _vec2_tuple(vec_params[scale_key], (4.0, 4.0))
                break

    return color_tint, uv2_blend, uv2_scale


def parse_vmat_shader(name: str, vmat_text: str) -> MapMaterialShader | None:
    """Parse a compiled CS2 VMAT DATA block into a MapMaterialShader, or None if standard."""
    if not vmat_text or not name:
        return None
    shader, int_params, float_params, vec_params, tex_params = _extract_kv3_params(vmat_text)
    shader_low = shader.lower()
    stem = normalize_material_name(name)
    color_tint, uv2_blend, uv2_scale = _extract_tint_and_uv2(int_params, float_params, vec_params)

    # 1. Glass (`csgo_glass.vfx`)
    if shader_low == "csgo_glass.vfx" or (shader_low.endswith(".vfx") and "csgo_glass" in shader_low):
        tint_raw = _rgb_tuple(vec_params.get("GlassTintColor"), None)
        mask_raw = _rgb_tuple(vec_params.get("GlassMaskColor"), None)
        tint_valid = tint_raw if (tint_raw is not None and max(tint_raw) > 0.01) else None
        mask_valid = mask_raw if (mask_raw is not None and max(mask_raw) > 0.01) else None
        if tint_valid is not None and mask_valid is not None:
            tint = tuple(tint_valid[i] * mask_valid[i] for i in range(3))
        else:
            tint = tint_valid or mask_valid or (0.94, 0.97, 0.99)
        transmission = 0.90
        if "GlassMaskTransmission" in vec_params:
            nums = vec_params["GlassMaskTransmission"]
            transmission = sum(nums[:3]) / max(1, min(3, len(nums)))
        elif "GlassMaskTransmission" in float_params:
            transmission = float_params["GlassMaskTransmission"]
        elif "g_vTranslucencyRemap" in vec_params and len(vec_params["g_vTranslucencyRemap"]) >= 2:
            transmission = float(vec_params["g_vTranslucencyRemap"][1])
        elif "g_flTranslucencyRemap" in vec_params and len(vec_params["g_flTranslucencyRemap"]) >= 2:
            transmission = float(vec_params["g_flTranslucencyRemap"][1])
        elif "g_flTranslucencyRemap" in float_params:
            transmission = float_params["g_flTranslucencyRemap"]
        # When CS2 authors a translucency remap up to 1.0 (e.g. inferno_glass_01 has
        # GlassMaskTransmission=0.342 with g_flTranslucencyRemap=[0.3, 1.0]), keep clear
        # architectural transmission so windows never turn opaque white.
        remap = vec_params.get("g_flTranslucencyRemap") or vec_params.get("g_vTranslucencyRemap")
        if remap and len(remap) >= 2 and float(remap[1]) >= 0.85 and transmission < 0.72:
            transmission = 0.82
        roughness = float_params.get("g_flRoughness", float_params.get("GlassRoughness", 0.04))
        ior = float_params.get("g_flIOR", float_params.get("g_flIndexOfRefraction", 1.52))
        no_shadow = bool(int_params.get("F_DO_NOT_CAST_SHADOWS", 1))
        return MapMaterialShader(
            name=stem,
            shader=shader or "csgo_glass.vfx",
            kind="glass",
            glass_tint=tint,
            glass_transmission=_clamp(transmission, 0.15, 0.98),
            glass_roughness=_clamp(roughness, 0.01, 0.6),
            glass_ior=_clamp(ior, 1.05, 2.0),
            glass_no_shadow=no_shadow,
            color_tint=color_tint,
        )

    # 1b. Parallax / opaque painted fake-interior windows (NOT transparent csgo_glass.vfx!)
    if "parallax" in shader_low and shader_low.endswith(".vfx"):
        em_level = max(
            float_params.get("g_flLayer1EmissiveLevel", 0.0),
            float_params.get("g_flLayer2EmissiveLevel", 0.0),
        )
        return MapMaterialShader(
            name=stem,
            shader=shader,
            kind="opaque_window",
            color_tint=color_tint,
            emissive_clamp=0.35 if em_level > 0.5 else None,
        )
    if (
        ("window" in stem or "glass" in stem)
        and "stained" not in stem
        and int_params.get("F_SELF_ILLUM", 0) == 1
        and float_params.get("g_flSelfIllumBrightness", 0.0) >= 1.5
    ):
        return MapMaterialShader(
            name=stem,
            shader=shader or "csgo_complex.vfx",
            kind="opaque_window",
            color_tint=color_tint,
            emissive_clamp=0.35,
        )

    # 2. Water (`csgo_water_fancy.vfx`, `csgo_water.vfx`, etc.)
    if "water" in shader_low and shader_low.endswith(".vfx"):
        fog = _rgb_tuple(vec_params.get("g_vWaterFogColor"), (0.04, 0.34, 0.42))
        decay = _rgb_tuple(vec_params.get("g_vWaterDecayColor"), (0.55, 0.78, 0.80))
        ripple = float_params.get(
            "g_flWaterEffectsRippleStrength",
            float_params.get("g_flRippleStrength", 0.55),
        )
        decay_str = float_params.get("g_flWaterDecayStrength", 10.0)
        return MapMaterialShader(
            name=stem,
            shader=shader or "csgo_water_fancy.vfx",
            kind="water",
            water_fog_color=fog,
            water_decay_color=decay,
            water_ripple_strength=_clamp(ripple, 0.05, 2.5),
            water_decay_strength=_clamp(decay_str, 0.1, 100.0),
        )

    # 3. Snow (`g_bSnowLayer1/2/3 == 1` or `F_SNOW_GLINT == 1`)
    is_snow = (
        int_params.get("g_bSnowLayer1", 0) == 1
        or int_params.get("g_bSnowLayer2", 0) == 1
        or int_params.get("g_bSnowLayer3", 0) == 1
        or int_params.get("F_SNOW_GLINT", 0) == 1
        or float_params.get("g_bSnowLayer1", 0.0) >= 0.5
        or float_params.get("g_bSnowLayer2", 0.0) >= 0.5
        or float_params.get("g_bSnowLayer3", 0.0) >= 0.5
    )
    if is_snow:
        glint = _clamp(float_params.get("g_flSnowGlint", 1.0), 0.1, 1.0)
        return MapMaterialShader(
            name=stem,
            shader=shader or "csgo_environment.vfx",
            kind="snow",
            snow_glint=glint,
            color_tint=color_tint,
            uv2_detail_blend=uv2_blend,
            uv2_detail_scale=uv2_scale,
        )

    # 4. Multi-layer vertex-blended walls/ground (`csgo_environment_blend.vfx`)
    if shader_low == "csgo_environment_blend.vfx" or (shader_low.endswith(".vfx") and "environment_blend" in shader_low):
        color2 = tex_params.get("g_tColor2") or tex_params.get("g_tColorB") or ""
        normal2 = tex_params.get("g_tNormal2") or tex_params.get("g_tNormalB") or ""
        if color2:
            scale2 = _vec2_tuple(
                vec_params.get("g_vTexCoordScale2") or vec_params.get("g_vTexCoordScaleB"),
                (1.0, 1.0),
            )
            tint2_raw = _rgb_tuple(
                vec_params.get("g_vTextureColorTint2") or vec_params.get("g_vColorTint2"),
                None,
            )
            tint2 = tint2_raw if _is_nonwhite_tint(tint2_raw) else None
            return MapMaterialShader(
                name=stem,
                shader=shader or "csgo_environment_blend.vfx",
                kind="blend",
                color_tint=color_tint,
                uv2_detail_blend=uv2_blend,
                uv2_detail_scale=uv2_scale,
                blend_color2=color2,
                blend_normal2=normal2,
                blend_scale2=scale2,
                blend_tint2=tint2,
            )

    # 5. Non-white ColorTint or UV2 detail modulation
    if color_tint is not None or uv2_blend > 0.01:
        return MapMaterialShader(
            name=stem,
            shader=shader or "csgo_environment.vfx",
            kind="tint",
            color_tint=color_tint,
            uv2_detail_blend=uv2_blend,
            uv2_detail_scale=uv2_scale,
        )

    return None


def classify_material_name(name: str) -> MapMaterialShader | None:
    """Strict fallback classifier from material name for existing cached .blend upgrades."""
    stem = normalize_material_name(name)
    if not stem:
        return None
    tokens = [t for t in re.split(r"[^a-z0-9]+", stem) if t]
    token_set = set(tokens)

    # Water check (strict exclusions first)
    if "water" in stem and not any(bad in stem for bad in _WATER_EXCLUDES):
        is_exact_water = any(hint in stem for hint in _WATER_EXACT_HINTS)
        is_context_water = "water" in token_set and (
            stem == "water"
            or stem.endswith("_water")
            or bool(token_set & _WATER_CONTEXT_TOKENS)
        )
        if is_exact_water or is_context_water:
            return MapMaterialShader(
                name=stem,
                shader="inferred",
                kind="water",
            )

    # Glass check (strict exclusions: never frames, bars, opaque, stained, vehicles)
    if ("glass" in stem or "window_pane" in stem or "windowpane" in stem) and not any(
        bad in stem for bad in _GLASS_EXCLUDES
    ):
        return MapMaterialShader(
            name=stem,
            shader="inferred",
            kind="glass",
        )

    # Snow check
    if "snow" in stem and not any(bad in stem for bad in _SNOW_EXCLUDES):
        return MapMaterialShader(
            name=stem,
            shader="inferred",
            kind="snow",
            snow_glint=0.85,
        )

    return None


def _map_folder_hints(map_package: Path | None) -> tuple[str, ...]:
    if map_package is None:
        return ()
    stem = Path(map_package).stem.lower()
    if stem in _MAP_FOLDER_ALIASES:
        return _MAP_FOLDER_ALIASES[stem]
    stripped = stem.removeprefix("de_").removeprefix("cs_").removeprefix("ar_")
    return tuple(dict.fromkeys(h for h in (stem, stripped) if h))


def _path_matches_map(low_path: str, hints: tuple[str, ...]) -> bool:
    for hint in hints:
        if f"/{hint}/" in low_path or f"materials/{hint}" in low_path or f"models/{hint}" in low_path:
            return True
    return False


def _select_candidate_vmats(
    entries: list[vpk.PackageEntry],
    wanted_stems: set[str] | None,
    map_hints: tuple[str, ...] | str,
    limit: int,
    *,
    include_all: bool = False,
) -> list[str]:
    hints = (map_hints,) if isinstance(map_hints, str) and map_hints else (tuple(map_hints) if not isinstance(map_hints, str) else ())
    tier1_map_special: list[str] = []
    tier1b_map_blend_or_window: list[str] = []
    tier2_global_special: list[str] = []
    tier3_map_general: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        rel = entry.path.replace("\\", "/")
        low = rel.lower()
        if not low.endswith(".vmat_c"):
            continue
        stem = normalize_material_name(rel)
        if not stem or stem in seen:
            continue
        if wanted_stems is not None:
            if stem not in wanted_stems:
                continue
            seen.add(stem)
            tier1_map_special.append(rel)
            if len(tier1_map_special) >= limit:
                break
            continue
        in_map = True if include_all else (_path_matches_map(low, hints) if hints else False)
        is_special = classify_material_name(stem) is not None
        is_blend_or_win = ("blend" in stem or "window" in stem) and in_map
        is_shared_window = "window_opaque_" in stem or "windows_glass_" in stem
        if not in_map and not is_special and not is_shared_window:
            continue
        seen.add(stem)
        if in_map and is_special:
            tier1_map_special.append(rel)
        elif is_blend_or_win or is_shared_window:
            tier1b_map_blend_or_window.append(rel)
        elif is_special:
            tier2_global_special.append(rel)
        else:
            tier3_map_general.append(rel)
    ordered = list(tier1_map_special[:limit])
    remaining = limit - len(ordered)
    if remaining > 0:
        blend_cap = min(len(tier1b_map_blend_or_window), max(96, remaining // 2))
        ordered.extend(tier1b_map_blend_or_window[:blend_cap])
        remaining = limit - len(ordered)
    if remaining > 0:
        map_gen_cap = min(len(tier3_map_general), max(48, remaining // 2))
        ordered.extend(tier3_map_general[:map_gen_cap])
        remaining = limit - len(ordered)
        if remaining > 0:
            ordered.extend(tier2_global_special[:remaining])
            remaining = limit - len(ordered)
        if remaining > 0 and map_gen_cap < len(tier3_map_general):
            ordered.extend(tier3_map_general[map_gen_cap : map_gen_cap + remaining])
    return ordered[:limit]


def _dump_vmat_batch(converter: Converter, package: Path, paths: list[str]) -> list[tuple[str, str]]:
    """Dump DATA blocks for a list of .vmat_c paths in batched CLI calls."""
    if not paths:
        return []
    results: list[tuple[str, str]] = []
    if hasattr(converter, "_run"):
        chunks: list[list[str]] = []
        current: list[str] = []
        current_len = 0
        for path in paths:
            add_len = len(path) + (1 if current else 0)
            if current and current_len + add_len > _BATCH_ARG_LIMIT:
                chunks.append(current)
                current = [path]
                current_len = len(path)
            else:
                current.append(path)
                current_len += add_len
        if current:
            chunks.append(current)

        for chunk in chunks:
            try:
                text = converter._run(["-i", str(package), "-f", ",".join(chunk), "-b", "DATA"], timeout=60)
            except ConverterError:
                continue
            matches = list(_DUMP_HEADER.finditer(text))
            if matches:
                for idx, match in enumerate(matches):
                    rel = match.group(3).strip()
                    start = match.end()
                    end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
                    results.append((rel, text[start:end]))
            elif len(chunk) == 1 and text:
                results.append((chunk[0], text))
        return results

    # Fallback for test stubs that only implement dump_block / dump
    for path in paths:
        try:
            if hasattr(converter, "dump_block"):
                text = converter.dump_block(package, path, "DATA")
            else:
                text = converter.dump(package, path)
        except Exception:
            continue
        if text:
            results.append((path, text))
    return results


def _export_blend_textures(
    converter: Converter,
    packages: list[Path],
    shaders: dict[str, dict],
    blend_dir: Path,
    *,
    budget: int = _MAX_BLEND_TEXTURES,
) -> None:
    """Batch-export Layer 2 albedo & normal PNGs for `csgo_environment_blend.vfx` materials."""
    if not shaders or not packages or budget <= 0:
        return
    # Collect unique Layer 2 textures: prioritize color maps first, then normal maps.
    color_paths: list[str] = []
    normal_paths: list[str] = []
    seen: set[str] = set()
    for spec_dict in shaders.values():
        if spec_dict.get("kind") != "blend":
            continue
        c2 = str(spec_dict.get("blend_color2") or "").strip()
        if c2:
            compiled = c2 if c2.endswith("_c") else c2 + "_c"
            if compiled not in seen:
                seen.add(compiled)
                color_paths.append(compiled)
    for spec_dict in shaders.values():
        if spec_dict.get("kind") != "blend":
            continue
        n2 = str(spec_dict.get("blend_normal2") or "").strip()
        if n2:
            compiled = n2 if n2.endswith("_c") else n2 + "_c"
            if compiled not in seen:
                seen.add(compiled)
                normal_paths.append(compiled)

    wanted = (color_paths + normal_paths)[:budget]
    if not wanted:
        return

    exported: dict[str, Path] = {}
    remaining = list(wanted)
    out_root = Path(blend_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    for pkg in packages:
        if not remaining:
            break
        try:
            vtex_entries = {
                e.path.replace("\\", "/").lower()
                for e in vpk.list_entries(pkg, extensions="vtex_c")
            }
        except (vpk.VpkError, OSError):
            continue
        in_pkg = [p for p in remaining if p.lower() in vtex_entries]
        if not in_pkg:
            continue
        if hasattr(converter, "export_textures_batch"):
            try:
                batch = converter.export_textures_batch(
                    pkg,
                    in_pkg,
                    lambda _p: out_root,
                    lambda _p: ".png",
                    raw=False,
                )
                exported.update(batch)
            except Exception:
                pass
        else:
            for rel in in_pkg:
                try:
                    exported[rel] = converter.export_texture(pkg, rel, out_root, suffix=".png")
                except Exception:
                    continue
        remaining = [p for p in remaining if p not in exported]

    if not exported:
        return

    for spec_dict in shaders.values():
        if spec_dict.get("kind") != "blend":
            continue
        c2 = str(spec_dict.get("blend_color2") or "").strip()
        if c2:
            key = c2 if c2.endswith("_c") else c2 + "_c"
            if key in exported and Path(exported[key]).is_file():
                spec_dict["blend_color2_file"] = str(exported[key])
        n2 = str(spec_dict.get("blend_normal2") or "").strip()
        if n2:
            key = n2 if n2.endswith("_c") else n2 + "_c"
            if key in exported and Path(exported[key]).is_file():
                spec_dict["blend_normal2_file"] = str(exported[key])


def extract_map_shaders(
    converter: Converter,
    main_package: Path,
    map_package: Path | None,
    material_names: Iterable[str] | None = None,
    *,
    blend_dir: Path | None = None,
    extra_packages: tuple[Path, ...] = (),
) -> dict[str, dict]:
    """Scan VPKs for map-relevant VMATs and return `{stem_lower: spec.as_dict()}`."""
    wanted_stems: set[str] | None = None
    if material_names is not None:
        wanted_stems = {normalize_material_name(n) for n in material_names if normalize_material_name(n)}
        if not wanted_stems:
            return {}

    map_hints = _map_folder_hints(map_package)

    packages: list[Path] = []
    for raw_extra in extra_packages:
        if raw_extra is None:
            continue
        ep = Path(raw_extra)
        if ep.is_file() and ep not in packages:
            packages.append(ep)
    if map_package is not None and Path(map_package).is_file():
        mp = Path(map_package)
        if mp not in packages:
            packages.append(mp)
    main_p = Path(main_package) if main_package is not None else None
    if main_p is not None and main_p.is_file() and main_p not in packages:
        packages.append(main_p)

    shaders: dict[str, dict] = {}
    budget = _MAX_VMAT_CANDIDATES if wanted_stems is None else max(_MAX_VMAT_CANDIDATES, min(320, len(wanted_stems)))

    for pkg in packages:
        if len(shaders) >= budget:
            break
        try:
            entries = vpk.list_entries(pkg, extensions="vmat_c")
        except (vpk.VpkError, OSError):
            continue
        remaining = budget - len(shaders)
        candidates = _select_candidate_vmats(
            entries,
            wanted_stems,
            map_hints,
            remaining,
            include_all=(main_p is None or pkg != main_p),
        )
        if not candidates:
            continue
        for rel, block in _dump_vmat_batch(converter, pkg, candidates):
            stem = normalize_material_name(rel)
            if not stem or stem in shaders:
                continue
            spec = parse_vmat_shader(stem, block)
            if spec is not None:
                shaders[stem] = spec.as_dict()

    if blend_dir is not None and shaders:
        _export_blend_textures(converter, packages, shaders, Path(blend_dir))

    return shaders
