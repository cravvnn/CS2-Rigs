"""Live map environment maths: CS2 fog, animated props, sun/sky tokens and presets.

Pure Python: this module must never import Blender. Track B's Blender runtime
imports these types and helpers; map_build.py uses them for animated prop
matching and the shared build-time constants.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from . import proc

# Shared contract constants (see v0.7.0 live maps spec).
ANIMATED_SUFFIX = "_animated"
ANIMATED_COLLECTION_PROP = "cs2rig_animated_collection"
ANIMATED_COUNT_PROP = "cs2rig_animated_count"
ANIMATED_PROPS_PROP = "cs2rig_animated_props"
PROP_MODEL_PROP = "cs2rig_prop_model"
PROP_CLIP_PROP = "cs2rig_prop_clip"
PROP_LOOP_PROP = "cs2rig_prop_loop"
FOG_PROP = "cs2rig_map_fog"
FOG_CACHE_NAME = "fog.json"
WETNESS_GROUP_NAME = "CS2_Live_Wetness"
WETNESS_ATTR = "cs2_wetness"
WETNESS_READY_PROP = "cs2rig_wetness_ready"
WETNESS_MATERIAL_PROP = "cs2rig_wetness"
ENV_ONLY_PROP = "cs2rig_env_only"
LIVE_SKY_PREFIX = "CS2 Live Sky "
LIVE_LIGHTS_SUFFIX = " Live Lights"
LIVE_PROPS_SUFFIX = " Live Props"
LIVE_FOG_GROUP_PREFIX = "CS2 Live Fog "
LIVE_STATE_PROP = "cs2rig_live_state"
LIVE_LAMP_SOURCE_PROP = "cs2rig_live_lamp_source"

FOG_CACHE_VERSION = 1
FOG_CLASSES = ("env_gradient_fog", "env_cubemap_fog")
FOG_FALLBACK_COLOR = (0.58, 0.58, 0.56)  # linear RGB fallback if no sky image
FOG_DEFAULT = {"start": 10.0, "end": 250.0, "max_opacity": 0.5, "falloff": 1.0}
PROP_CLASSES = ("prop_dynamic",)
DEFAULT_MATCH_TOLERANCE = 0.08  # metres
UNIT = 0.0254  # metres per Source unit (one inch)

_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_DUPLICATE_SUFFIX = re.compile(r"\.\d+$")


@dataclass(frozen=True)
class FogParams:
    """A map's real distance fog, calibrated for the compositor mist pass."""

    source: str  # "env_gradient_fog" | "env_cubemap_fog" | "default"
    start: float  # metres
    end: float  # metres
    max_opacity: float  # 0..1
    falloff: float = 1.0  # exponent
    color: tuple[float, float, float] | None = None  # linear RGB; None for env_cubemap_fog

    @property
    def depth(self) -> float:
        return max(self.end - self.start, 1.0)

    def as_dict(self) -> dict:
        return {
            "source": self.source,
            "start": self.start,
            "end": self.end,
            "max_opacity": self.max_opacity,
            "falloff": self.falloff,
            "color": list(self.color) if self.color is not None else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FogParams | None":
        if not isinstance(data, dict):
            return None
        try:
            source = str(data.get("source") or "default")
            start = float(data["start"])
            end = float(data["end"])
            max_opacity = float(data["max_opacity"])
        except (KeyError, TypeError, ValueError):
            return None
        falloff_value = data.get("falloff", 1.0)
        try:
            falloff = float(falloff_value)
        except (TypeError, ValueError):
            falloff = 1.0
        raw_color = data.get("color")
        color = None
        if raw_color is not None:
            try:
                channels = [float(channel) for channel in list(raw_color)[:3]]
            except (TypeError, ValueError):
                return None
            if len(channels) != 3:
                return None
            color = (channels[0], channels[1], channels[2])
        start = max(0.0, start)
        end = max(end, start + 1.0)
        return cls(
            source=source,
            start=start,
            end=end,
            max_opacity=_clamp(max_opacity, 0.0, 1.0),
            falloff=max(0.25, falloff),
            color=color,
        )


@dataclass(frozen=True)
class AnimatedProp:
    """One animated `prop_dynamic` entity, before its clip is assigned."""

    model: str  # normalized "models/.../foo.vmdl"
    clip: str  # IdleAnim if non-empty else StartingAnim
    loop: bool
    origin: tuple[float, float, float]  # Source units
    blender_origin: tuple[float, float, float]  # (y, -x, z) * 0.0254
    angles: tuple[float, float, float]
    scales: tuple[float, float, float] = (1.0, 1.0, 1.0)
    file: str = ""  # exported .glb path (filled by maplights.extract)

    @property
    def base(self) -> str:
        return Path(self.model).stem.lower()

    def as_dict(self) -> dict:
        return {
            "model": self.model,
            "clip": self.clip,
            "loop": bool(self.loop),
            "origin": list(self.origin),
            "blender_origin": list(self.blender_origin),
            "angles": list(self.angles),
            "scales": list(self.scales),
            "file": self.file,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AnimatedProp | None":
        if not isinstance(data, dict):
            return None
        model = normalize_model(data.get("model"))
        clip = _text(data.get("clip"))
        if not model or not clip:
            return None
        origin = _tuple3(data.get("origin"))
        if origin is None:
            return None
        blender_origin = _tuple3(data.get("blender_origin")) or blender_position(origin)
        angles = _tuple3(data.get("angles")) or (0.0, 0.0, 0.0)
        scales = _tuple3(data.get("scales")) or (1.0, 1.0, 1.0)
        return cls(
            model=model,
            clip=clip,
            loop=bool(data.get("loop", True)),
            origin=origin,
            blender_origin=blender_origin,
            angles=angles,
            scales=scales,
            file=_text(data.get("file")),
        )


@dataclass(frozen=True)
class TodPreset:
    """One time-of-day lighting preset, relative to the map's own sun and sky."""

    key: str  # "default" | "golden" | "overcast" | "night"
    label: str
    description: str
    azimuth: float  # delta degrees from map default
    elevation: float | None  # absolute degrees; None = map base elevation
    sun_strength: float  # multiplier
    sun_angle_deg: float | None  # optional sun angular diameter override
    kelvin: float  # 6500.0 = neutral identity
    sky_strength: float  # multiplier
    sky_tint: tuple[float, float, float]  # linear RGB multiplier
    interior: float  # non-sun lamp multiplier
    fog_density: float  # multiplier on fog factor
    fog_tint: tuple[float, float, float]  # linear RGB multiplier on base fog color
    lightmap: float = 1.0  # baked lightmap: 0 disables it for this preset


PRESET_ORDER: tuple[str, ...] = ("default", "golden", "overcast", "night")
PRESETS: dict[str, TodPreset] = {
    "default": TodPreset(
        "default",
        "Map Default",
        "Original CS2 sun, sky and interior lights",
        0.0,
        None,
        1.00,
        None,
        6500.0,
        1.00,
        (1.00, 1.00, 1.00),
        1.0,
        1.0,
        (1.00, 1.00, 1.00),
    ),
    "golden": TodPreset(
        "golden",
        "Golden Hour",
        "Low warm sunset sun with golden sky tint",
        -25.0,
        12.0,
        1.10,
        1.5,
        3200.0,
        0.70,
        (1.00, 0.82, 0.65),
        1.5,
        1.6,
        (1.00, 0.82, 0.62),
    ),
    "overcast": TodPreset(
        "overcast",
        "Overcast",
        "Soft diffused sun and cool overcast sky",
        +20.0,
        35.0,
        0.35,
        12.0,
        6800.0,
        1.20,
        (0.88, 0.93, 1.00),
        1.3,
        2.0,
        (0.90, 0.93, 0.97),
    ),
    "night": TodPreset(
        "night",
        "Night",
        "Cool moonlight with boosted interior lamps",
        0.0,
        40.0,
        0.12,
        1.2,
        9000.0,
        0.08,
        (0.30, 0.42, 0.75),
        2.5,
        1.2,
        (0.35, 0.45, 0.70),
        lightmap=0.0,
    ),
}

_LIGHTING_KEYS = frozenset(
    {
        "preset",
        "azimuth",
        "elevation",
        "sun_strength",
        "sun_angle_deg",
        "kelvin",
        "sky_strength",
        "sky_tint",
        "interior",
        "fog_density",
        "fog_tint",
        "fog_base_color",
        "fog_color",
    }
)


# ---------------------------------------------------------------------------
# Small parsing helpers (kept local so this module never imports maplights)
# ---------------------------------------------------------------------------


def _clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def clamp(value: float, low: float, high: float) -> float:
    return _clamp(float(value), float(low), float(high))


def _enabled(entity: dict) -> bool:
    return entity.get("enabled") is not False and entity.get("StartDisabled") is not True


def _text(value) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    if not isinstance(value, str):
        return str(value).strip()
    return value.removeprefix("[PR#]").strip().strip('"')


def _number(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _vector(value, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> tuple[float, float, float]:
    if isinstance(value, (list, tuple)):
        parts = list(value[:3])
    elif isinstance(value, str):
        parts = _NUMBER.findall(value.removeprefix("[PR#]"))
    else:
        return default
    if len(parts) != 3:
        return default
    try:
        return (float(parts[0]), float(parts[1]), float(parts[2]))
    except (TypeError, ValueError):
        return default


def _tuple3(value) -> tuple[float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return None
    try:
        return (float(value[0]), float(value[1]), float(value[2]))
    except (TypeError, ValueError):
        return None


def _srgb_to_linear(channel: float) -> float:
    channel = _clamp(channel, 0.0, 1.0)
    return channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4


def blender_position(origin: tuple[float, float, float]) -> tuple[float, float, float]:
    """A Source entity origin in Blender metres: (y, -x, z) * 0.0254."""
    x, y, z = origin
    return (y * UNIT, -x * UNIT, z * UNIT)


# ---------------------------------------------------------------------------
# Fog parsing and sidecar cache
# ---------------------------------------------------------------------------


def _make_fog(
    source: str,
    start: float,
    end: float,
    max_opacity: float,
    falloff: float,
    color: tuple[float, float, float] | None,
) -> FogParams:
    start = max(0.0, float(start))
    end = max(float(end), start + 1.0)
    return FogParams(
        source=source,
        start=start,
        end=end,
        max_opacity=_clamp(float(max_opacity), 0.0, 1.0),
        falloff=max(0.25, float(falloff)),
        color=color,
    )


def _fog_entity(entity: dict, classname: str) -> FogParams | None:
    if classname == "env_gradient_fog":
        start = _number(entity.get("fogstart"), FOG_DEFAULT["start"] / UNIT) * UNIT
        end = _number(entity.get("fogend"), FOG_DEFAULT["end"] / UNIT) * UNIT
        max_opacity = _number(entity.get("fogmaxopacity"), FOG_DEFAULT["max_opacity"])
        falloff = _number(entity.get("fogfalloffexponent"), FOG_DEFAULT["falloff"])
        raw_color = entity.get("fogcolor")
        if raw_color is None:
            color = FOG_FALLBACK_COLOR
        else:
            channels = _vector(raw_color, (255.0, 255.0, 255.0))
            color = tuple(_srgb_to_linear(_clamp(channel, 0.0, 255.0) / 255.0) for channel in channels)
            color = (color[0], color[1], color[2])
        return _make_fog("env_gradient_fog", start, end, max_opacity, falloff, color)
    if classname == "env_cubemap_fog":
        start = _number(entity.get("cubemapfogstartdistance"), FOG_DEFAULT["start"] / UNIT) * UNIT
        end = _number(entity.get("cubemapfogenddistance"), FOG_DEFAULT["end"] / UNIT) * UNIT
        max_opacity = _number(entity.get("cubemapfogmaxopacity"), FOG_DEFAULT["max_opacity"])
        falloff = _number(entity.get("cubemapfogfalloffexponent"), FOG_DEFAULT["falloff"])
        return _make_fog("env_cubemap_fog", start, end, max_opacity, falloff, None)
    return None


def fog_from_entities(entities: list[dict]) -> FogParams | None:
    """The map's real distance fog, preferring an enabled env_gradient_fog.

    Gradient fog carries its own authored RGB colour; cubemap fog is coloured by
    the sky and has `color=None`. Disabled entities are skipped.
    """
    for classname in FOG_CLASSES:
        for entity in entities:
            if not isinstance(entity, dict) or entity.get("classname") != classname:
                continue
            if not _enabled(entity):
                continue
            fog = _fog_entity(entity, classname)
            if fog is not None:
                return fog
    return None


def extract_fog(converter, map_package: Path, map_name: str) -> FogParams | None:
    """Dump a map's entity lump through the converter and parse its fog."""
    try:
        text = converter.dump(Path(map_package), f"maps/{map_name}/entities/default_ents.vents_c")
    except Exception:
        return None
    # Imported lazily: maplights imports this module at the top.
    from . import maplights

    try:
        entities = maplights.parse_entities(text)
    except Exception:
        return None
    return fog_from_entities(entities)


def _fog_stamp(package: Path, game: str) -> dict:
    stat = Path(package).stat()
    return {
        "version": FOG_CACHE_VERSION,
        "game": str(game),
        "size": int(stat.st_size),
        "mtime": int(stat.st_mtime),
    }


def _read_fog_json(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_fog_cache(path: Path, package: Path, game: str) -> FogParams | None:
    """Read a cached fog sidecar only when it still matches the package and game."""
    data = _read_fog_json(path)
    if data is None:
        return None
    stamp = data.get("stamp")
    if not isinstance(stamp, dict):
        return None
    try:
        expected = _fog_stamp(package, game)
        size = int(stamp.get("size"))
        mtime = int(stamp.get("mtime"))
    except (OSError, TypeError, ValueError):
        return None
    if (
        stamp.get("version") != expected["version"]
        or str(stamp.get("game")) != expected["game"]
        or size != expected["size"]
        or mtime != expected["mtime"]
    ):
        return None
    return FogParams.from_dict(data.get("fog"))


def load_fog_cache(path: Path) -> FogParams | None:
    """Read a cached fog sidecar without checking its stamp (instant file open)."""
    data = _read_fog_json(path)
    if data is None:
        return None
    return FogParams.from_dict(data.get("fog"))


def write_fog_cache(path: Path, fog: FogParams, package: Path, game: str) -> None:
    """Write the fog sidecar atomically: stamp plus FogParams.as_dict()."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"stamp": _fog_stamp(package, game), "fog": fog.as_dict()}
    partial = proc.temp_name(path)
    partial.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    proc.replace_file(partial, path)


# ---------------------------------------------------------------------------
# Animated prop entities and armature matching
# ---------------------------------------------------------------------------


def normalize_model(value) -> str:
    """A model path as a lowercase forward-slash vmdl path."""
    if not isinstance(value, str):
        return ""
    text = value.strip().strip('"').strip("'")
    if text.startswith("[PR#]"):
        text = text[len("[PR#]") :]
    if text.lower().startswith("resource_name:"):
        text = text.split(":", 1)[1].strip().strip('"').strip("'")
    text = text.replace("\\", "/")
    while "//" in text:
        text = text.replace("//", "/")
    return text.strip().lower()


def animated_props_from_entities(entities: list[dict]) -> list[AnimatedProp]:
    """Every enabled animated `prop_dynamic`, in entity order."""
    props: list[AnimatedProp] = []
    for entity in entities:
        if not isinstance(entity, dict) or entity.get("classname") not in PROP_CLASSES:
            continue
        if not _enabled(entity):
            continue
        model = normalize_model(entity.get("model"))
        if not model:
            continue
        idle = _text(entity.get("IdleAnim"))
        starting = _text(entity.get("StartingAnim"))
        if not idle and not starting:
            continue
        idle_loop = _text(entity.get("IdleAnimationLoopMode")) != "ANIM_LOOP_MODE_NOT_LOOPING"
        starting_loop = _text(entity.get("StartingAnimationLoopMode")) == "ANIM_LOOP_MODE_LOOPING"
        if idle:
            clip, loop = idle, idle_loop
        else:
            clip, loop = starting, starting_loop
        origin = _vector(entity.get("origin"))
        angles = _vector(entity.get("angles"))
        scales = _vector(entity.get("scales"), (1.0, 1.0, 1.0))
        props.append(
            AnimatedProp(
                model=model,
                clip=clip,
                loop=loop,
                origin=origin,
                blender_origin=blender_position(origin),
                angles=angles,
                scales=scales,
            )
        )
    return props


def unique_prop_models(props: list[AnimatedProp]) -> list[str]:
    """The distinct model paths an animated prop list needs, sorted."""
    return sorted({prop.model for prop in props if prop.model})


def armature_base(name: str) -> str:
    """An imported armature's base model name, without Blender's `.001` suffix."""
    text = str(name or "").strip()
    while True:
        trimmed = _DUPLICATE_SUFFIX.sub("", text)
        if trimmed == text or not trimmed:
            return trimmed
        text = trimmed


def choose_clip(available: list[str], wanted: str) -> str | None:
    """Pick the best action name for a wanted clip name, or None.

    Exact match first, then case-insensitive, then the part after a `|` action
    prefix, then prefix matches in either direction.
    """
    wanted = str(wanted or "").strip()
    if not wanted or not available:
        return None
    names = [str(name) for name in available if str(name)]
    if wanted in names:
        return wanted
    lower = wanted.lower()
    for name in names:
        if name.lower() == lower:
            return name
    for name in names:
        tail = name.rsplit("|", 1)[-1].strip().lower()
        if tail == lower:
            return name
    for name in names:
        tail = name.rsplit("|", 1)[-1].strip().lower()
        if tail.startswith(lower) or lower.startswith(tail):
            return name
    return None


def match_props(
    props: list[AnimatedProp],
    candidates: list[tuple[str, tuple[float, float, float]]],
    tolerance: float = DEFAULT_MATCH_TOLERANCE,
) -> list[tuple[int, str]]:
    """Match animated prop entities to imported armatures.

    Returns `(prop_index, armature_name)` pairs. Primary matches are same-base
    candidates within `tolerance` metres of the entity origin, taken greedily
    nearest first and one-to-one. A prop left unmatched still falls back to the
    only remaining same-base candidate when its base is unique in `props`.
    """
    remaining = {}
    for index, entry in enumerate(candidates):
        name, location = entry
        try:
            loc = (float(location[0]), float(location[1]), float(location[2]))
        except (TypeError, ValueError, IndexError):
            continue
        remaining[index] = (str(name), loc)
    matched: dict[int, str] = {}
    used: set[int] = set()
    pairs: list[tuple[float, int, int]] = []
    for prop_index, prop in enumerate(props):
        base = prop.base
        target = prop.blender_origin
        for candidate_index, (name, loc) in remaining.items():
            if armature_base(name).lower() != base:
                continue
            distance = math.sqrt(
                (loc[0] - target[0]) ** 2 + (loc[1] - target[1]) ** 2 + (loc[2] - target[2]) ** 2
            )
            if distance <= tolerance:
                pairs.append((distance, prop_index, candidate_index))
    pairs.sort(key=lambda item: (item[0], item[1], item[2]))
    for _, prop_index, candidate_index in pairs:
        if prop_index in matched or candidate_index in used:
            continue
        matched[prop_index] = remaining[candidate_index][0]
        used.add(candidate_index)
    base_counts: dict[str, int] = {}
    for prop in props:
        base_counts[prop.base] = base_counts.get(prop.base, 0) + 1
    for prop_index, prop in enumerate(props):
        if prop_index in matched or base_counts.get(prop.base, 0) != 1:
            continue
        same_base = [
            (candidate_index, name)
            for candidate_index, (name, _loc) in remaining.items()
            if candidate_index not in used and armature_base(name).lower() == prop.base
        ]
        if len(same_base) == 1:
            candidate_index, name = same_base[0]
            matched[prop_index] = name
            used.add(candidate_index)
    return sorted(matched.items())


def is_animated_collection(collection) -> bool:
    """True for `<map>_animated`, recognised by its property or name suffix."""
    if collection is None:
        return False
    getter = getattr(collection, "get", None)
    if callable(getter):
        try:
            if bool(getter(ANIMATED_COLLECTION_PROP)):
                return True
        except Exception:
            pass
    name = getattr(collection, "name", "")
    return bool(name) and str(name).endswith(ANIMATED_SUFFIX)


# ---------------------------------------------------------------------------
# Sun and sky orientation maths
# ---------------------------------------------------------------------------


def sun_direction(azimuth_deg: float, elevation_deg: float) -> tuple[float, float, float]:
    """Unit vector pointing from the ground toward the sun in Blender axes."""
    elevation = math.radians(clamp(elevation_deg, -5.0, 85.0))
    azimuth = math.radians(float(azimuth_deg))
    cos_el = math.cos(elevation)
    return (cos_el * math.cos(azimuth), cos_el * math.sin(azimuth), math.sin(elevation))


def sun_axes(
    azimuth_deg: float, elevation_deg: float
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Local X, Y, Z axes for a Blender SUN lamp at (azimuth, elevation).

    A Blender SUN emits along local -Z, so local +Z points toward the sun.
    Positive elevation puts the sun above the horizon and shines down.
    """
    z = sun_direction(azimuth_deg, elevation_deg)
    if abs(z[2]) > 0.9999:
        x = (1.0, 0.0, 0.0)
    else:
        # cross((0, 0, 1), Z)
        raw = (-z[1], z[0], 0.0)
        length = math.sqrt(raw[0] * raw[0] + raw[1] * raw[1] + raw[2] * raw[2])
        x = (raw[0] / length, raw[1] / length, raw[2] / length) if length > 1e-12 else (1.0, 0.0, 0.0)
    y = (
        z[1] * x[2] - z[2] * x[1],
        z[2] * x[0] - z[0] * x[2],
        z[0] * x[1] - z[1] * x[0],
    )
    return x, y, z


def sun_angles_from_z_axis(z_axis: tuple[float, float, float]) -> tuple[float, float]:
    """(azimuth, elevation) degrees from a SUN lamp's local +Z axis in world space."""
    x, y, z = float(z_axis[0]), float(z_axis[1]), float(z_axis[2])
    length = math.sqrt(x * x + y * y + z * z)
    if length <= 1e-12:
        return 0.0, 0.0
    x, y, z = x / length, y / length, z / length
    azimuth = math.degrees(math.atan2(y, x))
    elevation = math.degrees(math.asin(clamp(z, -1.0, 1.0)))
    return azimuth, elevation


def sky_mapping_z(base_rotation_deg: float, azimuth_delta_deg: float) -> float:
    """The sky Mapping node's Z rotation (degrees) for a sun azimuth delta."""
    return float(base_rotation_deg) - float(azimuth_delta_deg)


def _kelvin_linear(kelvin: float) -> tuple[float, float, float]:
    """Black-body colour in linear RGB, using the Tanner Helland curve."""
    temperature = max(float(kelvin), 1000.0) / 100.0
    if temperature <= 66.0:
        red = 1.0
        green = (99.4708025861 * math.log(temperature) - 161.1195681661) / 255.0
        blue = 0.0 if temperature <= 19.0 else (138.5177312231 * math.log(temperature - 10.0) - 305.0447927307) / 255.0
    else:
        red = 329.698727446 * (temperature - 60.0) ** -0.1332047592 / 255.0
        green = 288.1221695283 * (temperature - 60.0) ** -0.0755148492 / 255.0
        blue = 1.0
    return tuple(_srgb_to_linear(_clamp(channel, 0.0, 1.0)) for channel in (red, green, blue))


_KELVIN_6500 = _kelvin_linear(6500.0)


def kelvin_tint(kelvin: float) -> tuple[float, float, float]:
    """A linear RGB multiplier relative to 6500 K (exactly (1, 1, 1) at 6500 K)."""
    if abs(float(kelvin) - 6500.0) < 1e-9:
        return (1.0, 1.0, 1.0)
    color = _kelvin_linear(kelvin)
    return tuple(_clamp(color[index] / _KELVIN_6500[index], 0.0, 1.0) for index in range(3))


def apply_tint(color: tuple[float, float, float], tint: tuple[float, float, float]) -> tuple[float, float, float]:
    """Componentwise colour multiply, clamped to 0..1."""
    return tuple(_clamp(float(color[index]) * float(tint[index]), 0.0, 1.0) for index in range(3))


# ---------------------------------------------------------------------------
# Per-lamp mute, solo & dim helpers
# ---------------------------------------------------------------------------


def canonical_lamp_name(name: str) -> str:
    """Resolve a live copy or source lamp name to its canonical lamp identifier."""
    text = str(name or "").strip()
    while text.endswith(" Live"):
        text = text[: -len(" Live")].rstrip()
    return text


def _normalize_lamp_scales(lamp_scales) -> dict[str, float]:
    if not lamp_scales:
        return {}
    items = lamp_scales.items() if isinstance(lamp_scales, dict) else lamp_scales
    result: dict[str, float] = {}
    for raw_name, raw_scale in items:
        canon = canonical_lamp_name(raw_name)
        if not canon:
            continue
        try:
            scale = _clamp(float(raw_scale), 0.0, 4.0)
        except (TypeError, ValueError):
            continue
        result[canon] = scale
    return result


def has_lamp_overrides(muted_lamps=(), solo_lamp: str = "", lamp_scales=None) -> bool:
    """True when any lamp is muted, a solo lamp is set, or any scale differs from 1.0."""
    if canonical_lamp_name(solo_lamp):
        return True
    if any(canonical_lamp_name(name) for name in (muted_lamps or ())):
        return True
    for scale in _normalize_lamp_scales(lamp_scales).values():
        if abs(scale - 1.0) > 1e-4:
            return True
    return False


def effective_lamp_energy(
    base_energy: float,
    interior: float,
    lamp_name: str,
    *,
    muted_lamps=(),
    solo_lamp: str = "",
    lamp_scales: dict[str, float] | None = None,
) -> float:
    """Effective lamp energy after interior scaling and per-lamp mute/solo/dim."""
    canon = canonical_lamp_name(lamp_name)
    scales = _normalize_lamp_scales(lamp_scales)
    scale = scales.get(canon, 1.0)
    solo_canon = canonical_lamp_name(solo_lamp)
    if solo_canon:
        if canon != solo_canon:
            return 0.0
        return max(0.0, float(base_energy) * float(interior) * scale)
    muted_set = {canonical_lamp_name(m) for m in (muted_lamps or ()) if canonical_lamp_name(m)}
    if canon in muted_set:
        return 0.0
    return max(0.0, float(base_energy) * float(interior) * scale)


@dataclass(frozen=True)
class LiveEnvState:
    """Frozen, serializable live-environment state for one map."""

    preset: str = "default"
    azimuth: float = 0.0
    elevation: float = 35.0
    sun_strength: float = 1.0
    sun_angle_deg: float | None = None
    kelvin: float = 6500.0
    sky_strength: float = 1.0
    sky_tint: tuple[float, float, float] = (1.0, 1.0, 1.0)
    interior: float = 1.0
    fog_on: bool = False
    fog_density: float = 1.0
    fog_start: float = 10.0
    fog_end: float = 250.0
    fog_max_opacity: float = 0.5
    fog_falloff: float = 1.0
    fog_base_color: tuple[float, float, float] = FOG_FALLBACK_COLOR
    fog_color: tuple[float, float, float] = FOG_FALLBACK_COLOR
    fog_tint: tuple[float, float, float] = (1.0, 1.0, 1.0)
    props_on: bool = True
    props_speed: float = 1.0
    lightmap_on: bool = False
    lightmap_strength: float = 1.0
    muted_lamps: tuple[str, ...] = ()
    solo_lamp: str = ""
    lamp_scales: tuple[tuple[str, float], ...] = ()

    def as_dict(self) -> dict:
        return {
            "preset": self.preset,
            "azimuth": float(self.azimuth),
            "elevation": float(self.elevation),
            "sun_strength": float(self.sun_strength),
            "sun_angle_deg": None if self.sun_angle_deg is None else float(self.sun_angle_deg),
            "kelvin": float(self.kelvin),
            "sky_strength": float(self.sky_strength),
            "sky_tint": list(self.sky_tint),
            "interior": float(self.interior),
            "fog_on": bool(self.fog_on),
            "fog_density": float(self.fog_density),
            "fog_start": float(self.fog_start),
            "fog_end": float(self.fog_end),
            "fog_max_opacity": float(self.fog_max_opacity),
            "fog_falloff": float(self.fog_falloff),
            "fog_base_color": list(self.fog_base_color),
            "fog_color": list(self.fog_color),
            "fog_tint": list(self.fog_tint),
            "props_on": bool(self.props_on),
            "props_speed": float(self.props_speed),
            "lightmap_on": bool(self.lightmap_on),
            "lightmap_strength": float(self.lightmap_strength),
            "muted_lamps": list(self.muted_lamps),
            "solo_lamp": self.solo_lamp,
            "lamp_scales": {name: float(scale) for name, scale in self.lamp_scales},
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "LiveEnvState":
        if not isinstance(data, dict):
            return cls()
        raw_angle = data.get("sun_angle_deg")
        sun_angle = None if raw_angle is None else _number(raw_angle, 0.0)
        raw_muted = data.get("muted_lamps") or ()
        muted = tuple(sorted({canonical_lamp_name(m) for m in raw_muted if canonical_lamp_name(m)}))
        solo = canonical_lamp_name(str(data.get("solo_lamp") or ""))
        scales_map = _normalize_lamp_scales(data.get("lamp_scales"))
        scales = tuple(sorted((k, v) for k, v in scales_map.items() if abs(v - 1.0) > 1e-4))
        return cls(
            preset=str(data.get("preset") or "default"),
            azimuth=_number(data.get("azimuth"), 0.0),
            elevation=_number(data.get("elevation"), 35.0),
            sun_strength=_number(data.get("sun_strength"), 1.0),
            sun_angle_deg=sun_angle,
            kelvin=_number(data.get("kelvin"), 6500.0),
            sky_strength=_number(data.get("sky_strength"), 1.0),
            sky_tint=_tuple3(data.get("sky_tint")) or (1.0, 1.0, 1.0),
            interior=_number(data.get("interior"), 1.0),
            fog_on=bool(data.get("fog_on", False)),
            fog_density=_number(data.get("fog_density"), 1.0),
            fog_start=_number(data.get("fog_start"), FOG_DEFAULT["start"]),
            fog_end=_number(data.get("fog_end"), FOG_DEFAULT["end"]),
            fog_max_opacity=_number(data.get("fog_max_opacity"), FOG_DEFAULT["max_opacity"]),
            fog_falloff=_number(data.get("fog_falloff"), FOG_DEFAULT["falloff"]),
            fog_base_color=_tuple3(data.get("fog_base_color")) or FOG_FALLBACK_COLOR,
            fog_color=_tuple3(data.get("fog_color")) or FOG_FALLBACK_COLOR,
            fog_tint=_tuple3(data.get("fog_tint")) or (1.0, 1.0, 1.0),
            props_on=bool(data.get("props_on", True)),
            props_speed=_number(data.get("props_speed"), 1.0),
            lightmap_on=bool(data.get("lightmap_on", False)),
            lightmap_strength=_number(data.get("lightmap_strength"), 1.0),
            muted_lamps=muted,
            solo_lamp=solo,
            lamp_scales=scales,
        )


# ---------------------------------------------------------------------------
# Live state helpers
# ---------------------------------------------------------------------------


def default_state(base_elevation: float = 35.0, fog: FogParams | None = None) -> dict:
    """The neutral live-environment state for a map."""
    if fog is None:
        fog_settings = dict(FOG_DEFAULT)
        fog_color = list(FOG_FALLBACK_COLOR)
    else:
        fog_settings = {
            "start": float(fog.start),
            "end": float(fog.end),
            "max_opacity": float(fog.max_opacity),
            "falloff": float(fog.falloff),
        }
        fog_color = list(fog.color if fog.color is not None else FOG_FALLBACK_COLOR)
    return {
        "preset": "default",
        "azimuth": 0.0,
        "elevation": float(base_elevation),
        "sun_strength": 1.0,
        "sun_angle_deg": None,
        "kelvin": 6500.0,
        "sky_strength": 1.0,
        "sky_tint": [1.0, 1.0, 1.0],
        "interior": 1.0,
        "fog_on": False,
        "fog_density": 1.0,
        "fog_start": fog_settings["start"],
        "fog_end": fog_settings["end"],
        "fog_max_opacity": fog_settings["max_opacity"],
        "fog_falloff": fog_settings["falloff"],
        "fog_base_color": list(fog_color),
        "fog_color": list(fog_color),
        "fog_tint": [1.0, 1.0, 1.0],
        "props_on": True,
        "props_speed": 1.0,
        "lightmap_on": False,
        "lightmap_strength": 1.0,
        "muted_lamps": [],
        "solo_lamp": "",
        "lamp_scales": {},
    }


def lightmap_value(state: dict | None) -> float:
    """The value a map's `cs2_lightmap` view-layer attribute should have for a state."""
    if not isinstance(state, dict) or not state.get("lightmap_on", False):
        return 0.0
    try:
        strength = float(state.get("lightmap_strength", 1.0))
    except (TypeError, ValueError):
        strength = 1.0
    return max(0.0, strength)


def preset_state(
    key: str,
    base_elevation: float,
    base_fog_color: tuple[float, float, float] | None,
    current: dict | None = None,
) -> dict:
    """Apply a named time-of-day preset on top of the current state.

    Presets change lighting and fog tint/density only; fog on/off, fog distances
    and prop controls are carried over from `current`.
    """
    preset = PRESETS[key]
    state = default_state(base_elevation)
    if isinstance(current, dict):
        for name, value in current.items():
            if name not in _LIGHTING_KEYS:
                if isinstance(value, list):
                    state[name] = list(value)
                elif isinstance(value, dict):
                    state[name] = dict(value)
                else:
                    state[name] = value
    raw = base_fog_color if base_fog_color is not None else FOG_FALLBACK_COLOR
    channels = [float(channel) for channel in list(raw)[:3]]
    while len(channels) < 3:
        channels.append(0.0)
    base_rgb = (channels[0], channels[1], channels[2])
    state.update(
        {
            "preset": preset.key,
            "azimuth": float(preset.azimuth),
            "elevation": float(base_elevation if preset.elevation is None else preset.elevation),
            "sun_strength": float(preset.sun_strength),
            "sun_angle_deg": preset.sun_angle_deg,
            "kelvin": float(preset.kelvin),
            "sky_strength": float(preset.sky_strength),
            "sky_tint": list(preset.sky_tint),
            "interior": float(preset.interior),
            "fog_density": float(preset.fog_density),
            "fog_tint": list(preset.fog_tint),
            "fog_base_color": list(base_rgb),
            "fog_color": list(apply_tint(base_rgb, preset.fog_tint)),
        }
    )
    # Preset lightmap handling: Night turns baked daytime GI off (remembering that
    # the user had it on so Map Default can bring it back); other presets carry
    # the user's toggle through untouched.
    if preset.lightmap <= 0.0:
        if bool(state.get("lightmap_on", False)):
            state["_lightmap_restore_on"] = True
        state["lightmap_on"] = False
    elif key == "default" and state.get("_lightmap_restore_on"):
        state["lightmap_on"] = True
        state.pop("_lightmap_restore_on", None)
    return state
