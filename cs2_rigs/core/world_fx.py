"""Pure-Python specifications, state models, envelopes, and layouts for CS2 World FX & Weather.

No Blender imports here; cs2_rigs/world_fx.py builds the Blender objects,
Cycles + Blender 5.3 EEVEE shaders, Geometry Nodes systems, and keyframes
from what this module computes.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass

# Custom-property markers & roles.
WORLD_FX_ROLE = "world_fx"
WEATHER_ROLE = "weather_fx"
WORLD_FX_OWNER_PROP = "cs2rig_world_fx_owner"
WORLD_FX_STATE_PROP = "cs2rig_world_fx"
WORLD_FX_PART_PROP = "cs2rig_world_fx_part"
WEATHER_STATE_PROP = "cs2rig_weather_fx"
WEATHER_OWNER_PROP = "cs2rig_weather_fx_owner"
WEATHER_PART_PROP = "cs2rig_weather_fx_part"

WEATHER_COLLECTION_NAME = "CS2 Weather"
WEATHER_ROOT_NAME = "CS2 Weather Root"

MODE_FREEZE = "freeze"
MODE_ANIMATED = "animated"
MODES: tuple[tuple[str, str, str], ...] = (
    (
        MODE_FREEZE,
        "Freeze Frame",
        "Sculpted single-frame utility effect controlled by Phase for stills and thumbnails",
    ),
    (
        MODE_ANIMATED,
        "Animated",
        "Keyframed bloom, fire flicker, or detonation envelope across the timeline",
    ),
)

SMOKE_STYLE_VOLUMETRIC = "volumetric"
SMOKE_STYLE_SPRITE = "sprite_cloud"
SMOKE_STYLES: tuple[tuple[str, str, str], ...] = (
    (
        SMOKE_STYLE_VOLUMETRIC,
        "Volumetric Dome",
        "Fast multi-lobe Principled Volume cloud with CS2 silhouette wisps (Cycles & EEVEE)",
    ),
    (
        SMOKE_STYLE_SPRITE,
        "CS2 Sprite Cloud",
        "Authentic CS2 point-cloud cluster of lit smokeloop billboard puffs",
    ),
)

TEAM_TINT_NEUTRAL = "neutral"
TEAM_TINT_CT = "ct"
TEAM_TINT_T = "t"
TEAM_TINTS: tuple[tuple[str, str, str], ...] = (
    (TEAM_TINT_NEUTRAL, "Neutral", "Balanced pale grey-white smoke"),
    (TEAM_TINT_CT, "CT Cool", "Subtle Counter-Terrorist cool slate-blue tint"),
    (TEAM_TINT_T, "T Warm", "Subtle Terrorist warm sandy-ochre tint"),
)

SMOKE_TINT_COLORS: dict[str, tuple[float, float, float]] = {
    TEAM_TINT_NEUTRAL: (0.86, 0.87, 0.89),
    TEAM_TINT_CT: (0.72, 0.81, 0.92),
    TEAM_TINT_T: (0.92, 0.84, 0.72),
}

# Real CS2 Utility VFX textures (verified in pak01_dir.vpk).
TEX_SMOKELOOP = "materials/particle/smoke/smokeburst/smokeloop_i_0_sc.vtex_c"
TEX_SMOKE = "materials/particle/smoke1/smoke1.vtex_c"
TEX_FIRE_SURFACE = "materials/particle/fire_onsurface/fire_onsurface.vtex_c"
TEX_FIRE_PARTICLE = "materials/particle/fire_particle_2/fire_particle_2.vtex_c"
TEX_SPARK = "materials/effects/spark.vtex_c"
TEX_HE_FLAME = "materials/particle/explosion_fireballs/flame/explosion_fireball_01_flame.vtex_c"
TEX_HE_SMOKE = "materials/particle/explosion_fireballs/smoke/explosion_fireball_01_smoke.vtex_c"
TEX_FLARE_001 = "materials/particle/particle_flares/particle_flare_001.vtex_c"
TEX_FLARE_004 = "materials/particle/particle_flares/particle_flare_004.vtex_c"
TEX_GLOW_04 = "materials/particle/particle_glow_04.vtex_c"

SMOKELOOP_FRAMES = 64
SMOKE1_FRAMES = 6
FIRE_SURFACE_FRAMES = 90
FIRE_PARTICLE_FRAMES = 18
HE_FLAME_FRAMES = 80
HE_SMOKE_FRAMES = 160


def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else hi if val > hi else val


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = _clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _as_int(value, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def _as_float(value, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _as_rgb(value, fallback: tuple[float, float, float]) -> tuple[float, float, float]:
    try:
        return (
            _clamp(float(value[0]), 0.0, 1.0),
            _clamp(float(value[1]), 0.0, 1.0),
            _clamp(float(value[2]), 0.0, 1.0),
        )
    except (TypeError, ValueError, IndexError):
        return fallback


# ---------------------------------------------------------------------------
# Utility FX Specifications & State
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class UtilityFxSpec:
    key: str
    label: str
    description: str
    badge: str
    default_radius: float
    default_height: float
    default_density: float
    default_intensity: float
    default_phase: float
    duration_s: float
    swatches: tuple[tuple[float, float, float], ...]


UTILITY_ORDER: tuple[str, ...] = (
    "smoke_grenade",
    "molotov",
    "incendiary",
    "he_explosion",
    "flashbang",
)

UTILITY_SPECS: dict[str, UtilityFxSpec] = {
    "smoke_grenade": UtilityFxSpec(
        key="smoke_grenade",
        label="Smoke Grenade",
        description="CS2 billowing smoke dome with volumetric or authentic sprite-cloud mode and CT/T team tint",
        badge="UTILITY",
        default_radius=3.4,
        default_height=2.9,
        default_density=1.0,
        default_intensity=1.0,
        default_phase=0.65,
        duration_s=2.4,
        swatches=((0.78, 0.80, 0.84), (0.58, 0.68, 0.80), (0.82, 0.74, 0.62)),
    ),
    "molotov": UtilityFxSpec(
        key="molotov",
        label="Molotov Fire",
        description="Spreading CS2 flame carpet with rising embers, heat smoke, scorched ground, and flickering firelight",
        badge="FIRE",
        default_radius=2.6,
        default_height=1.55,
        default_density=1.0,
        default_intensity=1.0,
        default_phase=0.50,
        duration_s=3.0,
        swatches=((1.0, 0.52, 0.10), (1.0, 0.82, 0.24), (0.22, 0.16, 0.14)),
    ),
    "incendiary": UtilityFxSpec(
        key="incendiary",
        label="Incendiary Fire",
        description="CT chemical flame carpet with electric-blue ground core, golden-orange tips, embers, and firelight",
        badge="CT FIRE",
        default_radius=2.6,
        default_height=1.55,
        default_density=1.0,
        default_intensity=1.0,
        default_phase=0.50,
        duration_s=3.0,
        swatches=((0.24, 0.68, 1.0), (1.0, 0.62, 0.14), (0.18, 0.24, 0.34)),
    ),
    "he_explosion": UtilityFxSpec(
        key="he_explosion",
        label="HE Grenade Blast",
        description="Expanding CS2 fireball, towering dark blast smoke, flying shrapnel sparks, shockwave ring, and flash",
        badge="BLAST",
        default_radius=2.4,
        default_height=3.6,
        default_density=1.0,
        default_intensity=1.0,
        default_phase=0.25,
        duration_s=1.8,
        swatches=((1.0, 0.68, 0.18), (0.24, 0.22, 0.22), (1.0, 0.92, 0.68)),
    ),
    "flashbang": UtilityFxSpec(
        key="flashbang",
        label="Flashbang Detonation",
        description="Blinding white-cyan CS2 starburst, volumetric glow halo, faint smoke ring, and cool-white blast light",
        badge="FLASH",
        default_radius=1.6,
        default_height=1.6,
        default_density=1.0,
        default_intensity=1.0,
        default_phase=0.14,
        duration_s=0.65,
        swatches=((0.92, 0.98, 1.0), (0.58, 0.88, 1.0), (0.32, 0.38, 0.44)),
    ),
}


@dataclass(frozen=True)
class UtilityFxState:
    fx_type: str = "smoke_grenade"
    mode: str = MODE_FREEZE
    start_frame: int = 1
    phase: float = 0.65
    scale: float = 1.0
    radius: float = 3.4
    density: float = 1.0
    intensity: float = 1.0
    smoke_style: str = SMOKE_STYLE_VOLUMETRIC
    team_tint: str = TEAM_TINT_NEUTRAL
    light_on: bool = True
    dissipate: bool = False
    reactive_agents: bool = True
    seed: int = 0

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, raw: str | dict | None, fallback_type: str = "smoke_grenade") -> UtilityFxState:
        if isinstance(raw, dict):
            data = raw
        elif isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                data = parsed if isinstance(parsed, dict) else {}
            except ValueError:
                data = {}
        else:
            data = {}
        fx_type = str(data.get("fx_type") or fallback_type)
        if fx_type not in UTILITY_SPECS:
            fx_type = fallback_type if fallback_type in UTILITY_SPECS else "smoke_grenade"
        spec = UTILITY_SPECS[fx_type]
        mode = str(data.get("mode", MODE_FREEZE))
        if mode not in (MODE_FREEZE, MODE_ANIMATED):
            mode = MODE_FREEZE
        smoke_style = str(data.get("smoke_style", SMOKE_STYLE_VOLUMETRIC))
        if smoke_style not in (SMOKE_STYLE_VOLUMETRIC, SMOKE_STYLE_SPRITE):
            smoke_style = SMOKE_STYLE_VOLUMETRIC
        team_tint = str(data.get("team_tint", TEAM_TINT_NEUTRAL))
        if team_tint not in SMOKE_TINT_COLORS:
            team_tint = TEAM_TINT_NEUTRAL
        return cls(
            fx_type=fx_type,
            mode=mode,
            start_frame=max(1, _as_int(data.get("start_frame"), 1)),
            phase=_clamp(_as_float(data.get("phase"), spec.default_phase), 0.0, 1.0),
            scale=_clamp(_as_float(data.get("scale"), 1.0), 0.15, 5.0),
            radius=_clamp(_as_float(data.get("radius"), spec.default_radius), 0.4, 12.0),
            density=_clamp(_as_float(data.get("density"), spec.default_density), 0.05, 4.0),
            intensity=_clamp(_as_float(data.get("intensity"), spec.default_intensity), 0.05, 6.0),
            smoke_style=smoke_style,
            team_tint=team_tint,
            light_on=bool(data.get("light_on", True)),
            dissipate=bool(data.get("dissipate", False)),
            reactive_agents=bool(data.get("reactive_agents", True)),
            seed=_as_int(data.get("seed"), 0),
        )


def default_utility_state(
    fx_type: str,
    *,
    start_frame: int = 1,
    mode: str = MODE_FREEZE,
    smoke_style: str = SMOKE_STYLE_VOLUMETRIC,
    team_tint: str = TEAM_TINT_NEUTRAL,
    reactive_agents: bool = True,
    seed: int = 0,
) -> UtilityFxState:
    key = fx_type if fx_type in UTILITY_SPECS else "smoke_grenade"
    spec = UTILITY_SPECS[key]
    return UtilityFxState(
        fx_type=key,
        mode=mode if mode in (MODE_FREEZE, MODE_ANIMATED) else MODE_FREEZE,
        start_frame=max(1, int(start_frame)),
        phase=spec.default_phase,
        scale=1.0,
        radius=spec.default_radius,
        density=spec.default_density,
        intensity=spec.default_intensity,
        smoke_style=smoke_style if smoke_style in (SMOKE_STYLE_VOLUMETRIC, SMOKE_STYLE_SPRITE) else SMOKE_STYLE_VOLUMETRIC,
        team_tint=team_tint if team_tint in SMOKE_TINT_COLORS else TEAM_TINT_NEUTRAL,
        light_on=True,
        dissipate=False,
        reactive_agents=bool(reactive_agents),
        seed=int(seed),
    )


# ---------------------------------------------------------------------------
# Weather Specifications & State
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WeatherSpec:
    key: str
    label: str
    description: str
    badge: str
    kind: str  # "rain" | "snow" | "fog" | "embers"
    default_intensity: float
    default_density: float
    default_wind_speed: float
    default_wind_angle: float
    default_fall_speed: float
    default_particle_size: float
    default_bounds_radius: float
    default_bounds_height: float
    default_color: tuple[float, float, float]
    default_anisotropy: float
    default_splashes: bool
    default_auto_wetness: bool
    wetness_target: float
    swatches: tuple[tuple[float, float, float], ...]


WEATHER_ORDER: tuple[str, ...] = (
    "rain",
    "heavy_storm",
    "snow",
    "blizzard",
    "fog_volume",
    "embers",
)

WEATHER_SPECS: dict[str, WeatherSpec] = {
    "rain": WeatherSpec(
        key="rain",
        label="Rain",
        description="Wind-tilted glossy raindrops with continuous wrap-around fall and optional ground splashes",
        badge="WEATHER",
        kind="rain",
        default_intensity=1.0,
        default_density=1.0,
        default_wind_speed=2.4,
        default_wind_angle=25.0,
        default_fall_speed=13.5,
        default_particle_size=1.0,
        default_bounds_radius=14.0,
        default_bounds_height=12.0,
        default_color=(0.82, 0.90, 1.0),
        default_anisotropy=0.35,
        default_splashes=True,
        default_auto_wetness=True,
        wetness_target=0.62,
        swatches=((0.56, 0.72, 0.90), (0.30, 0.42, 0.58), (0.82, 0.90, 1.0)),
    ),
    "heavy_storm": WeatherSpec(
        key="heavy_storm",
        label="Heavy Storm",
        description="Driving downpour with strong wind slant, dense rain streaks, and active ground splashes",
        badge="STORM",
        kind="rain",
        default_intensity=1.5,
        default_density=1.7,
        default_wind_speed=6.5,
        default_wind_angle=32.0,
        default_fall_speed=17.5,
        default_particle_size=1.18,
        default_bounds_radius=14.0,
        default_bounds_height=12.0,
        default_color=(0.76, 0.86, 0.98),
        default_anisotropy=0.45,
        default_splashes=True,
        default_auto_wetness=True,
        wetness_target=0.90,
        swatches=((0.34, 0.48, 0.66), (0.18, 0.26, 0.38), (0.72, 0.84, 0.96)),
    ),
    "snow": WeatherSpec(
        key="snow",
        label="Snowfall",
        description="Soft multi-sized tumbling snowflakes drifting through 3D turbulence",
        badge="WINTER",
        kind="snow",
        default_intensity=1.0,
        default_density=1.0,
        default_wind_speed=1.3,
        default_wind_angle=20.0,
        default_fall_speed=1.8,
        default_particle_size=1.0,
        default_bounds_radius=14.0,
        default_bounds_height=12.0,
        default_color=(0.94, 0.97, 1.0),
        default_anisotropy=0.25,
        default_splashes=False,
        default_auto_wetness=False,
        wetness_target=0.0,
        swatches=((0.94, 0.97, 1.0), (0.72, 0.82, 0.92), (0.42, 0.52, 0.64)),
    ),
    "blizzard": WeatherSpec(
        key="blizzard",
        label="Blizzard",
        description="Dense wind-whipped snow squall with rapid lateral drift and swirling flakes",
        badge="SQUALL",
        kind="snow",
        default_intensity=1.45,
        default_density=1.75,
        default_wind_speed=6.2,
        default_wind_angle=35.0,
        default_fall_speed=3.4,
        default_particle_size=1.15,
        default_bounds_radius=14.0,
        default_bounds_height=12.0,
        default_color=(0.90, 0.95, 1.0),
        default_anisotropy=0.35,
        default_splashes=False,
        default_auto_wetness=False,
        wetness_target=0.0,
        swatches=((0.86, 0.92, 0.98), (0.56, 0.68, 0.82), (0.28, 0.36, 0.48)),
    ),
    "fog_volume": WeatherSpec(
        key="fog_volume",
        label="Atmospheric Fog / Haze",
        description="Bounded heterogeneous Principled Volume haze with soft edge fade and god-ray anisotropy",
        badge="HAZE",
        kind="fog",
        default_intensity=1.0,
        default_density=1.0,
        default_wind_speed=0.4,
        default_wind_angle=15.0,
        default_fall_speed=0.0,
        default_particle_size=1.0,
        default_bounds_radius=16.0,
        default_bounds_height=10.0,
        default_color=(0.74, 0.80, 0.88),
        default_anisotropy=0.55,
        default_splashes=False,
        default_auto_wetness=False,
        wetness_target=0.0,
        swatches=((0.74, 0.80, 0.88), (0.48, 0.56, 0.66), (0.24, 0.28, 0.36)),
    ),
    "embers": WeatherSpec(
        key="embers",
        label="Floating Embers & Dust",
        description="Glowing orange-gold battle embers rising and swirling upward on thermal currents",
        badge="EMBERS",
        kind="embers",
        default_intensity=1.2,
        default_density=1.0,
        default_wind_speed=1.6,
        default_wind_angle=25.0,
        default_fall_speed=-1.65,  # Negative fall speed = rising upward.
        default_particle_size=1.0,
        default_bounds_radius=12.0,
        default_bounds_height=10.0,
        default_color=(1.0, 0.48, 0.10),
        default_anisotropy=0.25,
        default_splashes=False,
        default_auto_wetness=False,
        wetness_target=0.0,
        swatches=((1.0, 0.52, 0.12), (1.0, 0.82, 0.28), (0.24, 0.14, 0.10)),
    ),
}


@dataclass(frozen=True)
class WeatherState:
    weather_type: str = "rain"
    freeze_mode: bool = False
    phase: float = 0.25
    intensity: float = 1.0
    density: float = 1.0
    wind_speed: float = 2.4
    wind_angle: float = 25.0
    particle_size: float = 1.0
    bounds_radius: float = 14.0
    bounds_height: float = 12.0
    floor_z: float = 0.0
    color: tuple[float, float, float] = (0.82, 0.90, 1.0)
    anisotropy: float = 0.35
    splashes: bool = True
    auto_wetness: bool = True
    affect_characters: bool = True
    seed: int = 0

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, raw: str | dict | None, fallback_type: str = "rain") -> WeatherState:
        if isinstance(raw, dict):
            data = raw
        elif isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
                data = parsed if isinstance(parsed, dict) else {}
            except ValueError:
                data = {}
        else:
            data = {}
        wtype = str(data.get("weather_type") or fallback_type)
        if wtype not in WEATHER_SPECS:
            wtype = fallback_type if fallback_type in WEATHER_SPECS else "rain"
        spec = WEATHER_SPECS[wtype]
        return cls(
            weather_type=wtype,
            freeze_mode=bool(data.get("freeze_mode", False)),
            phase=_clamp(_as_float(data.get("phase"), 0.25), 0.0, 1.0),
            intensity=_clamp(_as_float(data.get("intensity"), spec.default_intensity), 0.05, 5.0),
            density=_clamp(_as_float(data.get("density"), spec.default_density), 0.05, 4.0),
            wind_speed=_clamp(_as_float(data.get("wind_speed"), spec.default_wind_speed), 0.0, 20.0),
            wind_angle=_as_float(data.get("wind_angle"), spec.default_wind_angle) % 360.0,
            particle_size=_clamp(_as_float(data.get("particle_size"), spec.default_particle_size), 0.2, 4.0),
            bounds_radius=_clamp(_as_float(data.get("bounds_radius"), spec.default_bounds_radius), 2.0, 80.0),
            bounds_height=_clamp(_as_float(data.get("bounds_height"), spec.default_bounds_height), 2.0, 50.0),
            floor_z=_as_float(data.get("floor_z"), 0.0),
            color=_as_rgb(data.get("color"), spec.default_color),
            anisotropy=_clamp(_as_float(data.get("anisotropy"), spec.default_anisotropy), -0.9, 0.9),
            splashes=bool(data.get("splashes", spec.default_splashes)),
            auto_wetness=bool(data.get("auto_wetness", spec.default_auto_wetness)),
            affect_characters=bool(data.get("affect_characters", True)),
            seed=_as_int(data.get("seed"), 0),
        )


def default_weather_state(
    weather_type: str,
    *,
    floor_z: float = 0.0,
    freeze_mode: bool = False,
    affect_characters: bool = True,
    seed: int = 0,
) -> WeatherState:
    key = weather_type if weather_type in WEATHER_SPECS else "rain"
    spec = WEATHER_SPECS[key]
    return WeatherState(
        weather_type=key,
        freeze_mode=bool(freeze_mode),
        phase=0.25,
        intensity=spec.default_intensity,
        density=spec.default_density,
        wind_speed=spec.default_wind_speed,
        wind_angle=spec.default_wind_angle,
        particle_size=spec.default_particle_size,
        bounds_radius=spec.default_bounds_radius,
        bounds_height=spec.default_bounds_height,
        floor_z=float(floor_z),
        color=spec.default_color,
        anisotropy=spec.default_anisotropy,
        splashes=spec.default_splashes,
        auto_wetness=spec.default_auto_wetness,
        affect_characters=bool(affect_characters),
        seed=int(seed),
    )


# ---------------------------------------------------------------------------
# Smoke Grenade Envelopes & Procedural Layouts
# ---------------------------------------------------------------------------


def smoke_tint_rgb(team_tint: str) -> tuple[float, float, float]:
    return SMOKE_TINT_COLORS.get(team_tint, SMOKE_TINT_COLORS[TEAM_TINT_NEUTRAL])


def smoke_bloom_envelope(phase: float, *, dissipate: bool = False) -> tuple[float, float]:
    """Return `(radius_scale, density_scale)` for Smoke Grenade at normalized `phase` in `[0, 1]`."""
    p = _clamp(float(phase), 0.0, 1.0)
    # Rapid initial grenade pop (0..0.38), gentle settle/breathing afterward.
    grow = _smoothstep(0.0, 0.38, p)
    radius_scale = 0.24 + 0.76 * grow + 0.04 * math.sin(p * math.tau * 1.5) * grow
    density_scale = 0.35 + 0.65 * _smoothstep(0.0, 0.25, p)
    if dissipate and p > 0.78:
        fade = 1.0 - _smoothstep(0.78, 1.0, p)
        density_scale *= fade
        radius_scale *= 1.0 + 0.12 * (1.0 - fade)
    return (max(0.15, radius_scale), max(0.0, density_scale))


def smoke_dome_lobe_offsets(seed: int = 0) -> list[tuple[float, float, float, float]]:
    """Return organic cauliflower-like lobe displacement centers `(ux, uy, uz, weight)` in unit dome space."""
    rng = random.Random(int(seed) * 7919 + 101)
    lobes: list[tuple[float, float, float, float]] = []
    # Lower rim billowing lobes hugging the ground.
    for i in range(8):
        ang = i * (math.tau / 8.0) + rng.uniform(-0.22, 0.22)
        r = rng.uniform(0.55, 0.78)
        lobes.append((math.cos(ang) * r, math.sin(ang) * r, rng.uniform(0.16, 0.34), rng.uniform(0.18, 0.28)))
    # Mid-dome shoulder lobes.
    for i in range(6):
        ang = i * (math.tau / 6.0) + 0.42 + rng.uniform(-0.25, 0.25)
        r = rng.uniform(0.36, 0.60)
        lobes.append((math.cos(ang) * r, math.sin(ang) * r, rng.uniform(0.45, 0.68), rng.uniform(0.16, 0.25)))
    # Crown cauliflower billows.
    for i in range(3):
        ang = i * (math.tau / 3.0) + rng.uniform(-0.3, 0.3)
        r = rng.uniform(0.10, 0.28)
        lobes.append((math.cos(ang) * r, math.sin(ang) * r, rng.uniform(0.76, 0.92), rng.uniform(0.14, 0.22)))
    return lobes


def smoke_sprite_puffs(
    radius: float,
    height: float,
    count: int = 148,
    seed: int = 0,
) -> list[dict]:
    """Deterministic CS2 dome-silhouette puff cluster for `smoke_style = 'sprite_cloud'`."""
    rng = random.Random(int(seed) * 4099 + 313)
    n = max(16, int(count))
    puffs: list[dict] = []
    for idx in range(n):
        # Concentrate core density while sculpting a billowing ground-hugging dome silhouette.
        u = rng.random()
        shell_bias = u ** 0.52
        ang = rng.uniform(0.0, math.tau)
        elev = rng.uniform(0.0, 1.0) ** 0.78  # More puffs near lower/mid dome, rounded crown.
        horiz_limit = math.sqrt(max(0.02, 1.0 - (elev * 0.94) ** 2))
        r_xy = radius * shell_bias * horiz_limit * rng.uniform(0.84, 1.08)
        x = math.cos(ang) * r_xy
        y = math.sin(ang) * r_xy
        # Keep puff centers slightly above z=0 so bottom hugs floor without clipping underground.
        puff_r = radius * rng.uniform(0.24, 0.38) * (1.0 - 0.18 * elev)
        z = max(puff_r * 0.38, elev * height * rng.uniform(0.86, 1.04))
        puffs.append(
            {
                "pos": (x, y, z),
                "size": puff_r,
                "roll": rng.uniform(0.0, math.tau),
                "yaw": rng.uniform(0.0, math.tau),
                "frame": rng.randrange(0, SMOKELOOP_FRAMES),
                "core_weight": 1.0 - shell_bias,
            }
        )
    return puffs


def smoke_wisp_cards(
    radius: float,
    height: float,
    count: int = 24,
    seed: int = 0,
) -> list[dict]:
    """Subtle silhouette wisp cards wrapped around the volumetric smoke dome."""
    rng = random.Random(int(seed) * 2053 + 57)
    n = max(4, int(count))
    wisps: list[dict] = []
    for idx in range(n):
        ang = idx * (math.tau / n) + rng.uniform(-0.18, 0.18)
        elev = rng.uniform(0.14, 0.82)
        horiz = math.sqrt(max(0.08, 1.0 - (elev * 0.92) ** 2))
        r_xy = radius * horiz * rng.uniform(0.86, 1.02)
        x = math.cos(ang) * r_xy
        y = math.sin(ang) * r_xy
        z = elev * height * rng.uniform(0.88, 1.02)
        wisps.append(
            {
                "pos": (x, y, max(0.32, z)),
                "size": radius * rng.uniform(0.24, 0.36),
                "yaw": ang + rng.uniform(-0.4, 0.4),
                "roll": rng.uniform(0.0, math.tau),
                "frame": rng.randrange(0, SMOKELOOP_FRAMES),
            }
        )
    return wisps


# ---------------------------------------------------------------------------
# Molotov & Incendiary Fire Layouts & Flicker
# ---------------------------------------------------------------------------


def fire_cluster_layout(
    radius: float = 2.6,
    count: int = 16,
    seed: int = 0,
) -> list[dict]:
    """Organic CS2 fire carpet of 14-18 flame plumes distributed across `radius`."""
    rng = random.Random(int(seed) * 3571 + 19)
    n = max(6, int(count))
    clusters: list[dict] = []
    # Golden-angle sunflower spiral with organic jitter for even, natural ground coverage.
    golden = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(n):
        frac = (i + 0.35) / n
        r_norm = math.sqrt(frac)
        ang = i * golden + rng.uniform(-0.32, 0.32)
        r = radius * r_norm * rng.uniform(0.82, 1.04)
        x = math.cos(ang) * r
        y = math.sin(ang) * r
        is_core = r_norm < 0.55
        height_scale = (1.15 - 0.42 * r_norm) * rng.uniform(0.82, 1.22)
        width_scale = (1.08 - 0.28 * r_norm) * rng.uniform(0.85, 1.18)
        use_surface = (i % 3) != 2
        clusters.append(
            {
                "pos": (x, y, 0.0),
                "width": width_scale * (radius * 0.46),
                "height": height_scale * 1.45,
                "yaw": rng.uniform(0.0, math.tau),
                "is_core": is_core,
                "tex": TEX_FIRE_SURFACE if use_surface else TEX_FIRE_PARTICLE,
                "frame": rng.randrange(0, FIRE_SURFACE_FRAMES if use_surface else FIRE_PARTICLE_FRAMES),
                "phase_offset": rng.uniform(0.0, math.tau),
            }
        )
    return clusters


def fire_ember_streaks(radius: float = 2.6, count: int = 28, seed: int = 0) -> list[dict]:
    """Rising glowing ember streaks floating above the fire carpet."""
    rng = random.Random(int(seed) * 5113 + 73)
    out: list[dict] = []
    for _ in range(max(4, int(count))):
        ang = rng.uniform(0.0, math.tau)
        r = radius * math.sqrt(rng.random()) * 0.92
        z0 = rng.uniform(0.25, 2.35)
        length = rng.uniform(0.10, 0.26)
        drift_x = rng.uniform(-0.14, 0.14)
        drift_y = rng.uniform(-0.14, 0.14)
        out.append(
            {
                "start": (math.cos(ang) * r, math.sin(ang) * r, z0),
                "end": (math.cos(ang) * r + drift_x, math.sin(ang) * r + drift_y, z0 + length),
                "width": rng.uniform(0.018, 0.040),
            }
        )
    return out


def fire_smoke_wisps(radius: float = 2.6, count: int = 10, seed: int = 0) -> list[dict]:
    """Translucent dark heat-smoke wisps drifting above a Molotov / Incendiary carpet."""
    rng = random.Random(int(seed) * 6229 + 41)
    out: list[dict] = []
    for i in range(max(2, int(count))):
        ang = i * (math.tau / max(1, count)) + rng.uniform(-0.35, 0.35)
        r = radius * rng.uniform(0.10, 0.68)
        out.append(
            {
                "pos": (math.cos(ang) * r, math.sin(ang) * r, rng.uniform(1.25, 2.85)),
                "size": radius * rng.uniform(0.32, 0.56),
                "yaw": rng.uniform(0.0, math.tau),
                "frame": rng.randrange(0, SMOKE1_FRAMES),
            }
        )
    return out


def fire_flicker_envelope(time_s: float, seed: int = 0) -> float:
    """Natural multi-frequency firelight flicker factor around 1.0."""
    t = float(time_s)
    ph = (int(seed) % 97) * 0.37
    wave = (
        0.14 * math.sin(t * 17.3 + ph)
        + 0.09 * math.sin(t * 29.7 + ph * 1.7)
        + 0.06 * math.cos(t * 43.1 + ph * 2.3)
    )
    return _clamp(1.0 + wave, 0.68, 1.32)


# ---------------------------------------------------------------------------
# HE Grenade Blast & Flashbang Envelopes
# ---------------------------------------------------------------------------


def he_explosion_envelopes(phase: float) -> dict[str, float]:
    """Compute normalized HE blast channels across `phase` in `[0, 1]`.

    - `phase ~ 0.05`: blinding ignition core + tight flash
    - `phase ~ 0.25`: peak expanding fireball + radial shrapnel sparks + shockwave
    - `phase ~ 0.75`: towering dark billowing blast smoke plume
    """
    p = _clamp(float(phase), 0.0, 1.0)
    flash_strength = (1.0 - _smoothstep(0.02, 0.32, p))
    light_strength = (1.0 - _smoothstep(0.05, 0.55, p)) * 0.92 + 0.08 * (1.0 - p)
    fireball_strength = _smoothstep(0.0, 0.14, p) * (1.0 - _smoothstep(0.28, 0.78, p))
    fireball_scale = 0.35 + 0.95 * _smoothstep(0.0, 0.45, p)
    smoke_opacity = _smoothstep(0.04, 0.30, p) * (1.0 - 0.35 * _smoothstep(0.82, 1.0, p))
    smoke_scale = 0.42 + 1.05 * _smoothstep(0.05, 0.85, p)
    smoke_rise = 0.35 + 1.65 * (p ** 0.75)
    spark_strength = _smoothstep(0.02, 0.12, p) * (1.0 - _smoothstep(0.32, 0.85, p))
    spark_dist = 0.35 + 2.65 * (p ** 0.68)
    ring_scale = 0.45 + 1.95 * (p ** 0.65)
    ring_opacity = _smoothstep(0.02, 0.12, p) * (1.0 - _smoothstep(0.35, 0.92, p))
    return {
        "flash_strength": _clamp(flash_strength, 0.0, 1.0),
        "light_strength": _clamp(light_strength, 0.0, 1.0),
        "fireball_strength": _clamp(fireball_strength, 0.0, 1.0),
        "fireball_scale": fireball_scale,
        "smoke_opacity": _clamp(smoke_opacity, 0.0, 1.0),
        "smoke_scale": smoke_scale,
        "smoke_rise": smoke_rise,
        "spark_strength": _clamp(spark_strength, 0.0, 1.0),
        "spark_dist": spark_dist,
        "ring_scale": ring_scale,
        "ring_opacity": _clamp(ring_opacity, 0.0, 1.0),
    }


def he_shrapnel_layout(count: int = 24, seed: int = 0) -> list[dict]:
    """Radial shrapnel/spark trajectories erupting upward and outward from an HE blast."""
    rng = random.Random(int(seed) * 8191 + 29)
    out: list[dict] = []
    for i in range(max(6, int(count))):
        ang = i * (math.tau / max(1, count)) + rng.uniform(-0.18, 0.18)
        elev = rng.uniform(0.08, 1.18)  # Hemisphere biased slightly upward above ground.
        dx = math.cos(ang) * math.cos(elev)
        dy = math.sin(ang) * math.cos(elev)
        dz = math.sin(elev)
        out.append(
            {
                "dir": (dx, dy, dz),
                "speed": rng.uniform(0.68, 1.35),
                "length": rng.uniform(0.28, 0.68),
                "width": rng.uniform(0.025, 0.055),
            }
        )
    return out


def flashbang_envelopes(phase: float) -> dict[str, float]:
    """Compute normalized Flashbang detonation channels across `phase` in `[0, 1]`."""
    p = _clamp(float(phase), 0.0, 1.0)
    core = 1.0 - _smoothstep(0.04, 0.45, p)
    star = _smoothstep(0.0, 0.06, p) * (1.0 - _smoothstep(0.18, 0.62, p)) + (1.0 - _smoothstep(0.0, 0.15, p)) * 0.85
    light = 1.0 - _smoothstep(0.02, 0.40, p)
    halo = _smoothstep(0.04, 0.22, p) * (1.0 - _smoothstep(0.55, 1.0, p))
    scale = 0.72 + 0.58 * _smoothstep(0.0, 0.35, p)
    halo_scale = 0.55 + 1.15 * _smoothstep(0.0, 0.85, p)
    return {
        "core_strength": _clamp(core, 0.0, 1.0),
        "star_strength": _clamp(star, 0.0, 1.0),
        "light_strength": _clamp(light, 0.0, 1.0),
        "halo_opacity": _clamp(halo, 0.0, 1.0),
        "scale": scale,
        "halo_scale": halo_scale,
    }


# ---------------------------------------------------------------------------
# Weather Math Helpers
# ---------------------------------------------------------------------------


def weather_wind_vector(wind_angle_deg: float, wind_speed: float) -> tuple[float, float, float]:
    """Horizontal 3D wind velocity vector `(vx, vy, 0.0)` in m/s."""
    rad = math.radians(float(wind_angle_deg))
    spd = max(0.0, float(wind_speed))
    return (math.cos(rad) * spd, math.sin(rad) * spd, 0.0)


def weather_streak_tilt_euler(wind_vx: float, wind_vy: float, fall_speed: float) -> tuple[float, float, float]:
    """Return XYZ Euler angles (radians) aligning a local +Z streak to velocity `(wind_vx, wind_vy, -fall_speed)`."""
    vz = -float(fall_speed)
    if abs(vz) < 1e-4:
        vz = -1.0
    # Direction pointing *along* streak (upward from tip to tail, opposite velocity).
    ux, uy, uz = -float(wind_vx), -float(wind_vy), -vz
    mag = math.sqrt(ux * ux + uy * uy + uz * uz)
    if mag < 1e-6:
        return (0.0, 0.0, 0.0)
    ux, uy, uz = ux / mag, uy / mag, uz / mag
    # Tilt from +Z toward (ux, uy, uz): pitch around X and roll around Y.
    rx = -math.atan2(uy, max(1e-6, math.sqrt(ux * ux + uz * uz)))
    ry = math.atan2(ux, max(1e-6, uz))
    return (rx, ry, 0.0)


def weather_particle_count(
    spec: WeatherSpec,
    density: float,
    intensity: float,
    bounds_radius: float,
) -> int:
    """Compute a responsive, viewport-friendly particle count for Geometry Nodes distribution."""
    base_map = {
        "rain": 4400,
        "snow": 2600,
        "embers": 750,
        "fog": 0,
    }
    base = base_map.get(spec.kind, 0)
    if base <= 0:
        return 0
    area_scale = _clamp((float(bounds_radius) / 14.0) ** 1.35, 0.35, 3.0)
    raw = int(round(base * max(0.1, float(density)) * (0.65 + 0.35 * max(0.1, float(intensity))) * area_scale))
    return max(120, min(14000, raw))


def weather_wetness_for_state(state: WeatherState) -> float | None:
    """Return target Live Map wetness in `[0, 1]` when auto_wetness applies, else None."""
    if not state.auto_wetness:
        return None
    spec = WEATHER_SPECS.get(state.weather_type)
    if spec is None or spec.kind != "rain":
        return None
    return _clamp(spec.wetness_target * (0.7 + 0.3 * state.intensity), 0.15, 1.0)


def weather_surface_targets(state: WeatherState) -> tuple[float, float]:
    """Return `(char_rain, char_snow)` in `[0, 1]` for character/weapon surface weather shaders."""
    if not state.affect_characters:
        return (0.0, 0.0)
    spec = WEATHER_SPECS.get(state.weather_type)
    if spec is None:
        return (0.0, 0.0)
    scale = 0.72 + 0.28 * float(state.intensity)
    if spec.kind == "rain":
        base = 0.68 if state.weather_type == "rain" else 0.94
        return (_clamp(base * scale, 0.0, 1.0), 0.0)
    if spec.kind == "snow":
        base = 0.64 if state.weather_type == "snow" else 0.94
        return (0.0, _clamp(base * scale, 0.0, 1.0))
    return (0.0, 0.0)


MAX_SMOKE_REACTIVE_AGENTS = 4


def select_smoke_reactive_agents(
    smoke_center: tuple[float, float, float],
    smoke_radius: float,
    candidates: list[tuple[str, tuple[float, float, float], float]],
    *,
    max_slots: int = MAX_SMOKE_REACTIVE_AGENTS,
) -> list[tuple[str, tuple[float, float, float], float]]:
    """Select up to `max_slots` nearest agents inside/near the smoke radius for cutout cavities.

    Each candidate is `(agent_id, (world_x, world_y, world_z), cutout_radius)`.
    Returns candidates sorted by horizontal distance to `smoke_center`, filtered to
    those within `smoke_radius + cutout_radius + 1.8` m.
    """
    sx, sy, sz = (float(smoke_center[0]), float(smoke_center[1]), float(smoke_center[2]))
    s_rad = max(0.25, float(smoke_radius))
    scored: list[tuple[float, str, tuple[float, float, float], float]] = []
    for aid, pos, c_rad in candidates:
        px, py, pz = (float(pos[0]), float(pos[1]), float(pos[2]))
        rad = _clamp(float(c_rad), 0.35, 2.2)
        d_xy = math.hypot(px - sx, py - sy)
        d_z = abs(pz - (sz + 1.0))
        if d_xy <= s_rad + rad + 1.8 and d_z <= s_rad + 2.8:
            scored.append((d_xy, str(aid), (px, py, pz), rad))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [(aid, pos, rad) for _d, aid, pos, rad in scored[: max(0, int(max_slots))]]
