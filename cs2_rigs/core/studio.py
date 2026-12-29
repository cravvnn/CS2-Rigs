"""Pure-Python geometry, lighting presets, camera framing, turntable math, and preset persistence for the Studio Kit."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from . import cache as cache_mod
from . import hdri as hdri_mod
from . import proc

Vec3 = tuple[float, float, float]

DEFAULT_FORWARD: Vec3 = (0.0, -1.0, 0.0)
DEFAULT_FOCAL_LENGTH_MM = 65.0
DEFAULT_SENSOR_WIDTH_MM = 36.0
DEFAULT_FILL_RATIO = 0.82
DEFAULT_AZIMUTH_DEG = -24.0
DEFAULT_ELEVATION_DEG = 5.0
REFERENCE_DISTANCE = 3.0

BACKDROP_MODES: tuple[str, ...] = ("bowl", "reflective", "shadow_catcher", "off")
BACKDROP_MODE_LABELS: dict[str, str] = {
    "bowl": "Studio Bowl",
    "reflective": "Reflective Floor",
    "shadow_catcher": "Shadow Catcher",
    "off": "Off",
}

TURNTABLE_MODES: tuple[str, ...] = ("camera", "lights")

STUDIO_PRESET_SCHEMA_VERSION = 1
STUDIO_PRESET_NAME_LIMIT = 80
DEFAULT_BG_COLOR: Vec3 = (0.02, 0.024, 0.032)


class StudioPresetError(ValueError):
    """A saved Studio preset that cannot be created or validated."""


def normalize_backdrop_mode(value) -> str:
    """Normalize a backdrop mode enum or legacy bool into one of BACKDROP_MODES."""
    if isinstance(value, bool):
        return "bowl" if value else "off"
    if value is None:
        return "bowl"
    text = str(value).strip().lower()
    if text in BACKDROP_MODES:
        return text
    return "bowl"


@dataclass(frozen=True)
class Bounds:
    """Axis-aligned world-space bounding box of a subject."""

    min_xyz: Vec3
    max_xyz: Vec3

    @property
    def center(self) -> Vec3:
        return (
            0.5 * (self.min_xyz[0] + self.max_xyz[0]),
            0.5 * (self.min_xyz[1] + self.max_xyz[1]),
            0.5 * (self.min_xyz[2] + self.max_xyz[2]),
        )

    @property
    def size(self) -> Vec3:
        return (
            max(0.0, self.max_xyz[0] - self.min_xyz[0]),
            max(0.0, self.max_xyz[1] - self.min_xyz[1]),
            max(0.0, self.max_xyz[2] - self.min_xyz[2]),
        )

    @property
    def width(self) -> float:
        return self.size[0]

    @property
    def depth(self) -> float:
        return self.size[1]

    @property
    def height(self) -> float:
        return self.size[2]

    @property
    def span(self) -> float:
        return max(self.width, self.depth, self.height)

    @property
    def radius(self) -> float:
        sx, sy, sz = self.size
        return 0.5 * math.sqrt(sx * sx + sy * sy + sz * sz)

    @property
    def floor_z(self) -> float:
        return self.min_xyz[2]

    @property
    def is_valid(self) -> bool:
        return self.span > 1e-4

    def corners(self) -> tuple[Vec3, ...]:
        x0, y0, z0 = self.min_xyz
        x1, y1, z1 = self.max_xyz
        return (
            (x0, y0, z0),
            (x1, y0, z0),
            (x0, y1, z0),
            (x1, y1, z0),
            (x0, y0, z1),
            (x1, y0, z1),
            (x0, y1, z1),
            (x1, y1, z1),
        )


# Standard standing CS2 agent dimensions, used when adding a studio to an empty scene.
DEFAULT_BOUNDS = Bounds((-0.45, -0.35, 0.0), (0.45, 0.35, 1.85))


@dataclass(frozen=True)
class CameraPlacement:
    """Computed studio camera transform and lens settings."""

    location: Vec3
    target: Vec3
    rotation_euler: Vec3
    focal_length_mm: float
    sensor_width_mm: float
    clip_start: float
    clip_end: float
    distance: float


@dataclass(frozen=True)
class FramingPreset:
    """Camera angle, lens, fill ratio, and vertical crop for a named framing."""

    key: str
    label: str
    description: str
    azimuth_deg: float
    elevation_deg: float
    focal_mm: float
    fill_ratio: float
    z_min_frac: float = 0.0
    z_max_frac: float = 1.0


FRAMING_ORDER: tuple[str, ...] = ("full", "portrait", "hero", "weapon", "gloves")

FRAMING_PRESETS: dict[str, FramingPreset] = {
    "full": FramingPreset(
        key="full",
        label="Full Body",
        description="Classic 3/4 standing frame showing the full subject head to toe",
        azimuth_deg=-24.0,
        elevation_deg=5.0,
        focal_mm=65.0,
        fill_ratio=0.82,
        z_min_frac=0.0,
        z_max_frac=1.0,
    ),
    "portrait": FramingPreset(
        key="portrait",
        label="Upper / Portrait",
        description="Tight chest-up portrait framing with 85mm compression",
        azimuth_deg=-18.0,
        elevation_deg=4.0,
        focal_mm=85.0,
        fill_ratio=0.80,
        z_min_frac=0.54,
        z_max_frac=1.02,
    ),
    "hero": FramingPreset(
        key="hero",
        label="3/4 Hero Low",
        description="Low-angle wide heroic perspective",
        azimuth_deg=-32.0,
        elevation_deg=-4.0,
        focal_mm=50.0,
        fill_ratio=0.84,
        z_min_frac=0.0,
        z_max_frac=1.0,
    ),
    "weapon": FramingPreset(
        key="weapon",
        label="Weapon Inspect",
        description="Clean side-angled weapon showcase framing",
        azimuth_deg=-14.0,
        elevation_deg=8.0,
        focal_mm=75.0,
        fill_ratio=0.85,
        z_min_frac=0.0,
        z_max_frac=1.0,
    ),
    "gloves": FramingPreset(
        key="gloves",
        label="Glove Close-Up",
        description="Elevated close-up angle tailored for gloves and viewmodel hands",
        azimuth_deg=-28.0,
        elevation_deg=12.0,
        focal_mm=85.0,
        fill_ratio=0.84,
        z_min_frac=0.0,
        z_max_frac=1.0,
    ),
}


def get_framing(key: str) -> FramingPreset:
    return FRAMING_PRESETS.get(key, FRAMING_PRESETS["full"])


@dataclass(frozen=True)
class LightSpec:
    """Subject-relative definition of one area light in a lighting preset."""

    role: str
    label: str
    azimuth_deg: float  # degrees around +Z from the subject's front direction
    elevation_deg: float  # degrees above horizontal
    distance_scale: float  # multiplied by subject span
    size_scale: float  # softbox width as multiple of subject span
    size_y_scale: float  # softbox height as multiple of subject span
    energy: float  # Watts at REFERENCE_DISTANCE
    color: Vec3  # linear RGB
    spread_deg: float  # area light beam spread in degrees


@dataclass(frozen=True)
class LightPlacement:
    """World-space placement and intensity for one studio area light."""

    role: str
    label: str
    location: Vec3
    target: Vec3
    rotation_euler: Vec3
    size: float
    size_y: float
    energy: float
    color: Vec3
    spread_rad: float


@dataclass(frozen=True)
class ReflectionDomeSpec:
    """Procedural 360-degree studio softbox dome seen by glossy and transmission rays."""

    strength: float  # overall reflection dome brightness
    base_color: Vec3  # dark ambient base for specular contrast
    horizon_color: Vec3  # eye-level studio band for vertical metals and stickers
    overhead_color: Vec3  # overhead softbox strip
    warm_panel_color: Vec3  # warm key-side softbox panel
    cool_panel_color: Vec3  # cool fill/rim-side softbox panel


DEFAULT_REFLECTION_DOME = ReflectionDomeSpec(
    strength=1.25,
    base_color=(0.08, 0.09, 0.11),
    horizon_color=(0.48, 0.50, 0.56),
    overhead_color=(1.20, 1.16, 1.10),
    warm_panel_color=(1.60, 1.42, 1.16),
    cool_panel_color=(0.95, 1.18, 1.46),
)


@dataclass(frozen=True)
class WorldSpec:
    """Studio ambient backdrop color and non-camera procedural reflection dome."""

    color: Vec3  # linear RGB
    strength: float
    reflection: ReflectionDomeSpec = DEFAULT_REFLECTION_DOME


@dataclass(frozen=True)
class BackdropSpec:
    """Surface appearance of the studio cyclorama."""

    color: Vec3  # linear RGB
    roughness: float
    specular: float


@dataclass(frozen=True)
class LightingPreset:
    """A complete lighting, world and backdrop look."""

    key: str
    label: str
    description: str
    lights: tuple[LightSpec, ...]
    world: WorldSpec
    backdrop: BackdropSpec
    recommended_hdri: str = ""
    default_backdrop_mode: str = "bowl"
    swatches: tuple[Vec3, ...] = ()


@dataclass(frozen=True)
class CycloramaSpec:
    """Dimensions of the 360-degree seamless studio cyclorama bowl."""

    center_xy: tuple[float, float]
    floor_z: float
    floor_radius: float
    cove_radius: float
    wall_height: float
    radial_segments: int = 64
    cove_segments: int = 16


PRESET_ORDER: tuple[str, ...] = (
    "studio",
    "dark",
    "rim",
    "inspect",
    "showcase",
    "esports",
    "noir",
    "clean_white",
    "golden",
)

PRESETS: dict[str, LightingPreset] = {
    "studio": LightingPreset(
        key="studio",
        label="Studio",
        description="Balanced 3-point softbox lighting on a clean neutral studio backdrop",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=36.0,
                elevation_deg=30.0,
                distance_scale=1.75,
                size_scale=0.90,
                size_y_scale=1.20,
                energy=250.0,
                color=(1.0, 0.96, 0.91),
                spread_deg=125.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-54.0,
                elevation_deg=18.0,
                distance_scale=1.95,
                size_scale=1.30,
                size_y_scale=1.30,
                energy=95.0,
                color=(0.88, 0.94, 1.0),
                spread_deg=140.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-148.0,
                elevation_deg=34.0,
                distance_scale=1.65,
                size_scale=0.65,
                size_y_scale=1.35,
                energy=210.0,
                color=(0.94, 0.97, 1.0),
                spread_deg=85.0,
            ),
        ),
        world=WorldSpec(
            color=(0.075, 0.085, 0.10),
            strength=0.22,
            reflection=ReflectionDomeSpec(
                strength=1.35,
                base_color=(0.12, 0.13, 0.16),
                horizon_color=(0.56, 0.58, 0.64),
                overhead_color=(1.28, 1.24, 1.18),
                warm_panel_color=(1.62, 1.46, 1.22),
                cool_panel_color=(1.04, 1.22, 1.46),
            ),
        ),
        backdrop=BackdropSpec(color=(0.058, 0.064, 0.074), roughness=0.90, specular=0.06),
        recommended_hdri="",
        default_backdrop_mode="bowl",
        swatches=((1.0, 0.96, 0.91), (0.88, 0.94, 1.0), (0.24, 0.26, 0.30)),
    ),
    "dark": LightingPreset(
        key="dark",
        label="Dark",
        description="High-contrast moody studio lighting on a deep charcoal backdrop",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=42.0,
                elevation_deg=34.0,
                distance_scale=1.70,
                size_scale=0.62,
                size_y_scale=1.05,
                energy=270.0,
                color=(1.0, 0.95, 0.89),
                spread_deg=72.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-58.0,
                elevation_deg=14.0,
                distance_scale=2.10,
                size_scale=1.20,
                size_y_scale=1.20,
                energy=30.0,
                color=(0.76, 0.86, 1.0),
                spread_deg=115.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-142.0,
                elevation_deg=30.0,
                distance_scale=1.55,
                size_scale=0.45,
                size_y_scale=1.30,
                energy=280.0,
                color=(0.82, 0.91, 1.0),
                spread_deg=64.0,
            ),
        ),
        world=WorldSpec(
            color=(0.022, 0.026, 0.036),
            strength=0.05,
            reflection=ReflectionDomeSpec(
                strength=1.25,
                base_color=(0.06, 0.07, 0.09),
                horizon_color=(0.46, 0.48, 0.54),
                overhead_color=(1.22, 1.16, 1.06),
                warm_panel_color=(1.75, 1.50, 1.16),
                cool_panel_color=(0.88, 1.12, 1.46),
            ),
        ),
        backdrop=BackdropSpec(color=(0.010, 0.012, 0.016), roughness=0.92, specular=0.03),
        recommended_hdri="",
        default_backdrop_mode="bowl",
        swatches=((1.0, 0.95, 0.89), (0.82, 0.91, 1.0), (0.08, 0.09, 0.12)),
    ),
    "rim": LightingPreset(
        key="rim",
        label="Rim",
        description="Dramatic dual-rim edge lighting with a soft frontal fill for weapon and silhouette showcase",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=126.0,
                elevation_deg=24.0,
                distance_scale=1.55,
                size_scale=0.45,
                size_y_scale=1.40,
                energy=380.0,
                color=(1.0, 0.74, 0.45),
                spread_deg=56.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-10.0,
                elevation_deg=20.0,
                distance_scale=2.05,
                size_scale=1.15,
                size_y_scale=1.10,
                energy=42.0,
                color=(0.94, 0.97, 1.0),
                spread_deg=110.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-128.0,
                elevation_deg=26.0,
                distance_scale=1.55,
                size_scale=0.45,
                size_y_scale=1.40,
                energy=360.0,
                color=(0.45, 0.78, 1.0),
                spread_deg=56.0,
            ),
        ),
        world=WorldSpec(
            color=(0.020, 0.026, 0.038),
            strength=0.05,
            reflection=ReflectionDomeSpec(
                strength=1.30,
                base_color=(0.05, 0.06, 0.09),
                horizon_color=(0.40, 0.44, 0.52),
                overhead_color=(1.12, 1.12, 1.18),
                warm_panel_color=(1.90, 1.32, 0.78),
                cool_panel_color=(0.74, 1.24, 1.85),
            ),
        ),
        backdrop=BackdropSpec(color=(0.012, 0.015, 0.022), roughness=0.92, specular=0.03),
        recommended_hdri="",
        default_backdrop_mode="bowl",
        swatches=((1.0, 0.74, 0.45), (0.45, 0.78, 1.0), (0.09, 0.11, 0.15)),
    ),
    "inspect": LightingPreset(
        key="inspect",
        label="CS2 Inspect",
        description="Clean neutral-cool inspect room lighting tuned for accurate skins, stickers, and metallic wear",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=28.0,
                elevation_deg=36.0,
                distance_scale=1.80,
                size_scale=1.10,
                size_y_scale=1.10,
                energy=240.0,
                color=(0.98, 0.99, 1.0),
                spread_deg=120.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-48.0,
                elevation_deg=22.0,
                distance_scale=2.00,
                size_scale=1.40,
                size_y_scale=1.25,
                energy=115.0,
                color=(0.86, 0.93, 1.0),
                spread_deg=140.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-152.0,
                elevation_deg=32.0,
                distance_scale=1.65,
                size_scale=0.75,
                size_y_scale=1.30,
                energy=195.0,
                color=(0.92, 0.96, 1.0),
                spread_deg=90.0,
            ),
        ),
        world=WorldSpec(
            color=(0.048, 0.058, 0.072),
            strength=0.18,
            reflection=ReflectionDomeSpec(
                strength=1.42,
                base_color=(0.10, 0.12, 0.15),
                horizon_color=(0.60, 0.64, 0.70),
                overhead_color=(1.36, 1.38, 1.40),
                warm_panel_color=(1.42, 1.40, 1.34),
                cool_panel_color=(1.12, 1.28, 1.50),
            ),
        ),
        backdrop=BackdropSpec(color=(0.032, 0.038, 0.048), roughness=0.88, specular=0.08),
        recommended_hdri="inspect_agents",
        default_backdrop_mode="bowl",
        swatches=((0.98, 0.99, 1.0), (0.86, 0.93, 1.0), (0.16, 0.19, 0.24)),
    ),
    "showcase": LightingPreset(
        key="showcase",
        label="Showcase",
        description="Sleek product-photography studio with broad overhead strips and a glossy reflective floor",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=32.0,
                elevation_deg=44.0,
                distance_scale=1.65,
                size_scale=1.25,
                size_y_scale=0.70,
                energy=295.0,
                color=(1.0, 0.97, 0.93),
                spread_deg=96.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-62.0,
                elevation_deg=16.0,
                distance_scale=2.05,
                size_scale=1.35,
                size_y_scale=1.15,
                energy=65.0,
                color=(0.82, 0.90, 1.0),
                spread_deg=125.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-145.0,
                elevation_deg=38.0,
                distance_scale=1.55,
                size_scale=0.85,
                size_y_scale=1.20,
                energy=275.0,
                color=(0.94, 0.98, 1.0),
                spread_deg=72.0,
            ),
        ),
        world=WorldSpec(
            color=(0.018, 0.022, 0.030),
            strength=0.06,
            reflection=ReflectionDomeSpec(
                strength=1.50,
                base_color=(0.05, 0.06, 0.08),
                horizon_color=(0.54, 0.58, 0.65),
                overhead_color=(1.55, 1.52, 1.48),
                warm_panel_color=(1.80, 1.62, 1.36),
                cool_panel_color=(1.00, 1.24, 1.56),
            ),
        ),
        backdrop=BackdropSpec(color=(0.014, 0.016, 0.022), roughness=0.90, specular=0.05),
        recommended_hdri="nuke_softbox",
        default_backdrop_mode="reflective",
        swatches=((1.0, 0.97, 0.93), (0.94, 0.98, 1.0), (0.10, 0.12, 0.16)),
    ),
    "esports": LightingPreset(
        key="esports",
        label="Esports Broadcast",
        description="High-energy stage lighting with electric cyan key and warm amber arena rim",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=44.0,
                elevation_deg=26.0,
                distance_scale=1.65,
                size_scale=0.72,
                size_y_scale=1.35,
                energy=310.0,
                color=(0.48, 0.84, 1.0),
                spread_deg=76.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-26.0,
                elevation_deg=22.0,
                distance_scale=2.05,
                size_scale=1.25,
                size_y_scale=1.15,
                energy=72.0,
                color=(0.94, 0.96, 1.0),
                spread_deg=120.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-136.0,
                elevation_deg=28.0,
                distance_scale=1.55,
                size_scale=0.55,
                size_y_scale=1.40,
                energy=340.0,
                color=(1.0, 0.66, 0.28),
                spread_deg=62.0,
            ),
        ),
        world=WorldSpec(
            color=(0.018, 0.024, 0.038),
            strength=0.06,
            reflection=ReflectionDomeSpec(
                strength=1.40,
                base_color=(0.04, 0.06, 0.10),
                horizon_color=(0.38, 0.48, 0.62),
                overhead_color=(1.18, 1.24, 1.36),
                warm_panel_color=(1.92, 1.26, 0.62),
                cool_panel_color=(0.64, 1.36, 1.92),
            ),
        ),
        backdrop=BackdropSpec(color=(0.016, 0.020, 0.032), roughness=0.90, specular=0.04),
        recommended_hdri="",
        default_backdrop_mode="reflective",
        swatches=((0.48, 0.84, 1.0), (1.0, 0.66, 0.28), (0.10, 0.13, 0.20)),
    ),
    "noir": LightingPreset(
        key="noir",
        label="Noir",
        description="Stark low-key chiaroscuro lighting with a focused side key and razor silver rim",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=68.0,
                elevation_deg=28.0,
                distance_scale=1.60,
                size_scale=0.38,
                size_y_scale=0.95,
                energy=320.0,
                color=(0.98, 0.96, 0.93),
                spread_deg=48.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-64.0,
                elevation_deg=14.0,
                distance_scale=2.20,
                size_scale=1.10,
                size_y_scale=1.10,
                energy=14.0,
                color=(0.74, 0.80, 0.92),
                spread_deg=105.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-152.0,
                elevation_deg=34.0,
                distance_scale=1.50,
                size_scale=0.32,
                size_y_scale=1.35,
                energy=260.0,
                color=(0.90, 0.94, 1.0),
                spread_deg=46.0,
            ),
        ),
        world=WorldSpec(
            color=(0.008, 0.009, 0.012),
            strength=0.02,
            reflection=ReflectionDomeSpec(
                strength=1.10,
                base_color=(0.03, 0.03, 0.04),
                horizon_color=(0.34, 0.36, 0.40),
                overhead_color=(1.12, 1.12, 1.14),
                warm_panel_color=(1.55, 1.50, 1.44),
                cool_panel_color=(0.86, 0.94, 1.10),
            ),
        ),
        backdrop=BackdropSpec(color=(0.005, 0.005, 0.007), roughness=0.94, specular=0.02),
        recommended_hdri="",
        default_backdrop_mode="bowl",
        swatches=((0.98, 0.96, 0.93), (0.74, 0.80, 0.92), (0.04, 0.04, 0.06)),
    ),
    "clean_white": LightingPreset(
        key="clean_white",
        label="Clean White",
        description="Bright high-key commercial cyclorama with soft wrap-around daylight softboxes",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=32.0,
                elevation_deg=34.0,
                distance_scale=1.80,
                size_scale=1.25,
                size_y_scale=1.35,
                energy=265.0,
                color=(1.0, 0.99, 0.97),
                spread_deg=135.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-52.0,
                elevation_deg=22.0,
                distance_scale=1.90,
                size_scale=1.45,
                size_y_scale=1.40,
                energy=155.0,
                color=(0.95, 0.98, 1.0),
                spread_deg=150.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-150.0,
                elevation_deg=36.0,
                distance_scale=1.70,
                size_scale=0.90,
                size_y_scale=1.35,
                energy=200.0,
                color=(1.0, 1.0, 1.0),
                spread_deg=105.0,
            ),
        ),
        world=WorldSpec(
            color=(0.76, 0.78, 0.80),
            strength=0.42,
            reflection=ReflectionDomeSpec(
                strength=1.45,
                base_color=(0.24, 0.25, 0.28),
                horizon_color=(0.74, 0.76, 0.80),
                overhead_color=(1.42, 1.42, 1.40),
                warm_panel_color=(1.56, 1.50, 1.42),
                cool_panel_color=(1.32, 1.42, 1.54),
            ),
        ),
        backdrop=BackdropSpec(color=(0.72, 0.74, 0.76), roughness=0.88, specular=0.05),
        recommended_hdri="",
        default_backdrop_mode="bowl",
        swatches=((1.0, 0.99, 0.97), (0.95, 0.98, 1.0), (0.78, 0.80, 0.82)),
    ),
    "golden": LightingPreset(
        key="golden",
        label="Golden Hour",
        description="Warm low-angle sunset key balanced against a cool twilight sky fill",
        lights=(
            LightSpec(
                role="key_light",
                label="CS2 Studio Key",
                azimuth_deg=52.0,
                elevation_deg=18.0,
                distance_scale=1.75,
                size_scale=0.85,
                size_y_scale=1.15,
                energy=285.0,
                color=(1.0, 0.76, 0.48),
                spread_deg=92.0,
            ),
            LightSpec(
                role="fill_light",
                label="CS2 Studio Fill",
                azimuth_deg=-62.0,
                elevation_deg=26.0,
                distance_scale=2.00,
                size_scale=1.40,
                size_y_scale=1.30,
                energy=88.0,
                color=(0.56, 0.72, 1.0),
                spread_deg=140.0,
            ),
            LightSpec(
                role="rim_light",
                label="CS2 Studio Rim",
                azimuth_deg=-138.0,
                elevation_deg=22.0,
                distance_scale=1.60,
                size_scale=0.58,
                size_y_scale=1.35,
                energy=255.0,
                color=(1.0, 0.82, 0.56),
                spread_deg=74.0,
            ),
        ),
        world=WorldSpec(
            color=(0.052, 0.042, 0.038),
            strength=0.14,
            reflection=ReflectionDomeSpec(
                strength=1.35,
                base_color=(0.10, 0.08, 0.08),
                horizon_color=(0.64, 0.48, 0.36),
                overhead_color=(0.94, 1.04, 1.24),
                warm_panel_color=(1.96, 1.38, 0.80),
                cool_panel_color=(0.76, 0.98, 1.46),
            ),
        ),
        backdrop=BackdropSpec(color=(0.036, 0.028, 0.024), roughness=0.90, specular=0.05),
        recommended_hdri="golden_sunset",
        default_backdrop_mode="bowl",
        swatches=((1.0, 0.76, 0.48), (0.56, 0.72, 1.0), (0.20, 0.15, 0.13)),
    ),
}


def get_preset(key: str) -> LightingPreset:
    return PRESETS.get(key, PRESETS["studio"])


def _sub(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a: Vec3, b: Vec3) -> Vec3:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(v: Vec3, s: float) -> Vec3:
    return (v[0] * s, v[1] * s, v[2] * s)


def _dot(a: Vec3, b: Vec3) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a: Vec3, b: Vec3) -> Vec3:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _length(v: Vec3) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _normalize(v: Vec3, fallback: Vec3 = DEFAULT_FORWARD) -> Vec3:
    mag = _length(v)
    if mag <= 1e-8:
        return fallback
    return (v[0] / mag, v[1] / mag, v[2] / mag)


def _rotate_z(v: Vec3, angle_rad: float) -> Vec3:
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    return (v[0] * c - v[1] * s, v[0] * s + v[1] * c, v[2])


def _finite_float(value, default: float, *, minimum: float | None = None, maximum: float | None = None) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    if minimum is not None and num < minimum:
        num = minimum
    if maximum is not None and num > maximum:
        num = maximum
    return num


def _rgb_tuple(value, default: Vec3 | None = None) -> Vec3 | None:
    if value is None:
        return default
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            vals = (float(value[0]), float(value[1]), float(value[2]))
            if all(math.isfinite(v) for v in vals):
                return (
                    max(0.0, min(1.0, vals[0])),
                    max(0.0, min(1.0, vals[1])),
                    max(0.0, min(1.0, vals[2])),
                )
        except (TypeError, ValueError):
            pass
    return default


def compute_bounds(points) -> Bounds:
    """Compute a world-space AABB from an iterable of 3D points, falling back to DEFAULT_BOUNDS."""
    it = iter(points)
    first = next(it, None)
    if first is None:
        return DEFAULT_BOUNDS
    min_x = max_x = float(first[0])
    min_y = max_y = float(first[1])
    min_z = max_z = float(first[2])
    for pt in it:
        x, y, z = float(pt[0]), float(pt[1]), float(pt[2])
        if x < min_x:
            min_x = x
        elif x > max_x:
            max_x = x
        if y < min_y:
            min_y = y
        elif y > max_y:
            max_y = y
        if z < min_z:
            min_z = z
        elif z > max_z:
            max_z = z
    bounds = Bounds((min_x, min_y, min_z), (max_x, max_y, max_z))
    return bounds if bounds.is_valid else DEFAULT_BOUNDS


def crop_bounds_z(bounds: Bounds, z_min_frac: float, z_max_frac: float) -> Bounds:
    """Crop a bounding box along Z using fractions of its height (e.g. 0.54..1.02 for portrait)."""
    lo = _finite_float(z_min_frac, 0.0)
    hi = _finite_float(z_max_frac, 1.0)
    if hi <= lo + 1e-4 or bounds.height <= 1e-4:
        return bounds
    z0 = bounds.min_xyz[2] + lo * bounds.height
    z1 = bounds.min_xyz[2] + hi * bounds.height
    return Bounds(
        (bounds.min_xyz[0], bounds.min_xyz[1], z0),
        (bounds.max_xyz[0], bounds.max_xyz[1], z1),
    )


def normalize_forward_xy(vec: Vec3 | None) -> Vec3:
    """Project a direction onto the XY ground plane and normalize it."""
    if vec is None:
        return DEFAULT_FORWARD
    return _normalize((float(vec[0]), float(vec[1]), 0.0), DEFAULT_FORWARD)


def look_at_euler_xyz(location: Vec3, target: Vec3, up: Vec3 = (0.0, 0.0, 1.0)) -> Vec3:
    """Blender XYZ Euler angles for a camera or area light at `location` aiming along -Z at `target`."""
    z_axis = _normalize(_sub(location, target), (0.0, -1.0, 0.0))
    # Handle near-vertical look directions cleanly.
    ref_up = up if abs(_dot(z_axis, up)) < 0.999 else (0.0, 1.0, 0.0)
    x_axis = _normalize(_cross(ref_up, z_axis), (1.0, 0.0, 0.0))
    y_axis = _normalize(_cross(z_axis, x_axis), (0.0, 0.0, 1.0))

    # Rotation matrix columns are [x_axis, y_axis, z_axis]; decompose R = Rz @ Ry @ Rx.
    r20 = x_axis[2]
    sin_y = max(-1.0, min(1.0, -r20))
    ry = math.asin(sin_y)
    if abs(math.cos(ry)) > 1e-6:
        rx = math.atan2(y_axis[2], z_axis[2])
        rz = math.atan2(x_axis[1], x_axis[0])
    else:
        rx = math.atan2(-z_axis[1], y_axis[1])
        rz = 0.0
    return (rx, ry, rz)


def camera_fov(focal_mm: float, sensor_width_mm: float, aspect_ratio: float) -> tuple[float, float]:
    """Horizontal and vertical field of view in radians, matching Blender's AUTO sensor fit."""
    focal = max(1.0, float(focal_mm))
    sensor = max(1.0, float(sensor_width_mm))
    aspect = max(0.1, float(aspect_ratio))
    if aspect >= 1.0:
        sensor_w = sensor
        sensor_h = sensor / aspect
    else:
        sensor_h = sensor
        sensor_w = sensor * aspect
    hfov = 2.0 * math.atan(sensor_w / (2.0 * focal))
    vfov = 2.0 * math.atan(sensor_h / (2.0 * focal))
    return hfov, vfov


def subject_target(bounds: Bounds) -> Vec3:
    """Optical focus center of the subject (slightly above geometric mid-height)."""
    cx, cy, _ = bounds.center
    target_z = bounds.floor_z + 0.52 * bounds.height
    return (cx, cy, target_z)


def _direction_from_angles(forward: Vec3, azimuth_deg: float, elevation_deg: float) -> Vec3:
    """Unit vector pointing from target toward a camera or light at (azimuth, elevation) relative to `forward`."""
    horiz = _rotate_z(normalize_forward_xy(forward), math.radians(azimuth_deg))
    elev = math.radians(elevation_deg)
    cos_e, sin_e = math.cos(elev), math.sin(elev)
    return _normalize((horiz[0] * cos_e, horiz[1] * cos_e, sin_e), DEFAULT_FORWARD)


def frame_camera(
    bounds: Bounds,
    forward: Vec3 = DEFAULT_FORWARD,
    *,
    focal_mm: float = DEFAULT_FOCAL_LENGTH_MM,
    sensor_width_mm: float = DEFAULT_SENSOR_WIDTH_MM,
    aspect_ratio: float = 16.0 / 9.0,
    fill_ratio: float = DEFAULT_FILL_RATIO,
    azimuth_deg: float = DEFAULT_AZIMUTH_DEG,
    elevation_deg: float = DEFAULT_ELEVATION_DEG,
) -> CameraPlacement:
    """Place a studio camera so every corner of `bounds` fits cleanly inside `fill_ratio` of the frame."""
    fill = max(0.2, min(0.95, float(fill_ratio)))
    target = subject_target(bounds)
    to_cam = _direction_from_angles(forward, azimuth_deg, elevation_deg)
    # Camera basis: z_axis points from target toward camera; x_axis is right, y_axis is up.
    up = (0.0, 0.0, 1.0)
    ref_up = up if abs(_dot(to_cam, up)) < 0.999 else (0.0, 1.0, 0.0)
    right = _normalize(_cross(ref_up, to_cam), (1.0, 0.0, 0.0))
    cam_up = _normalize(_cross(to_cam, right), (0.0, 0.0, 1.0))

    hfov, vfov = camera_fov(focal_mm, sensor_width_mm, aspect_ratio)
    tan_h = math.tan(0.5 * hfov) * fill
    tan_v = math.tan(0.5 * vfov) * fill

    # Require every corner (rx, ry, rz in camera coords relative to target) to stay inside the frustum.
    distance = max(bounds.span * 0.8, 0.35)
    for corner in bounds.corners():
        rel = _sub(corner, target)
        rx = abs(_dot(rel, right))
        ry = abs(_dot(rel, cam_up))
        rz = _dot(rel, to_cam)  # positive when corner is closer to camera than target
        req_h = rz + rx / tan_h
        req_v = rz + ry / tan_v
        distance = max(distance, req_h, req_v)

    location = _add(target, _scale(to_cam, distance))
    rotation = look_at_euler_xyz(location, target)
    clip_start = max(0.01, min(0.1, distance * 0.02))
    clip_end = max(100.0, distance * 25.0)
    return CameraPlacement(
        location=location,
        target=target,
        rotation_euler=rotation,
        focal_length_mm=focal_mm,
        sensor_width_mm=sensor_width_mm,
        clip_start=clip_start,
        clip_end=clip_end,
        distance=distance,
    )


def frame_camera_preset(
    bounds: Bounds,
    forward: Vec3 = DEFAULT_FORWARD,
    framing_key: str = "full",
    *,
    focal_mm: float | None = None,
    sensor_width_mm: float = DEFAULT_SENSOR_WIDTH_MM,
    aspect_ratio: float = 16.0 / 9.0,
) -> CameraPlacement:
    """Place a studio camera according to a named `FramingPreset`."""
    preset = get_framing(framing_key)
    cropped = crop_bounds_z(bounds, preset.z_min_frac, preset.z_max_frac)
    lens = preset.focal_mm if focal_mm is None else _finite_float(focal_mm, preset.focal_mm, minimum=12.0, maximum=300.0)
    return frame_camera(
        cropped,
        forward,
        focal_mm=lens,
        sensor_width_mm=sensor_width_mm,
        aspect_ratio=aspect_ratio,
        fill_ratio=preset.fill_ratio,
        azimuth_deg=preset.azimuth_deg,
        elevation_deg=preset.elevation_deg,
    )


def place_lights(
    preset: LightingPreset,
    bounds: Bounds,
    forward: Vec3 = DEFAULT_FORWARD,
    *,
    rig_rotation_deg: float = 0.0,
    exposure: float = 1.0,
    key_scale: float = 1.0,
    fill_scale: float = 1.0,
    rim_scale: float = 1.0,
) -> list[LightPlacement]:
    """Compute world-space 3-point light placements scaled to `bounds` with inverse-square energy scaling."""
    span = max(bounds.span, 0.6)
    target = subject_target(bounds)
    rot_deg = _finite_float(rig_rotation_deg, 0.0)
    exp = _finite_float(exposure, 1.0, minimum=0.0)
    role_scales = {
        "key_light": _finite_float(key_scale, 1.0, minimum=0.0),
        "fill_light": _finite_float(fill_scale, 1.0, minimum=0.0),
        "rim_light": _finite_float(rim_scale, 1.0, minimum=0.0),
    }

    placements: list[LightPlacement] = []
    for spec in preset.lights:
        direction = _direction_from_angles(forward, spec.azimuth_deg + rot_deg, spec.elevation_deg)
        distance = span * spec.distance_scale
        location = _add(target, _scale(direction, distance))
        # Ensure lights stay comfortably above the studio floor.
        min_z = bounds.floor_z + 0.35 * span
        if location[2] < min_z:
            location = (location[0], location[1], min_z)
        actual_dist = max(0.25, _length(_sub(location, target)))
        energy = spec.energy * (actual_dist / REFERENCE_DISTANCE) ** 2 * exp * role_scales.get(spec.role, 1.0)
        placements.append(
            LightPlacement(
                role=spec.role,
                label=spec.label,
                location=location,
                target=target,
                rotation_euler=look_at_euler_xyz(location, target),
                size=span * spec.size_scale,
                size_y=span * spec.size_y_scale,
                energy=energy,
                color=spec.color,
                spread_rad=math.radians(spec.spread_deg),
            )
        )
    return placements


def cyclorama_spec(bounds: Bounds, camera_distance: float) -> CycloramaSpec:
    """Size a 360-degree seamless studio bowl so camera and lights stay inside the flat floor."""
    span = max(bounds.span, 1.0)
    cx, cy, _ = bounds.center
    floor_radius = max(camera_distance * 1.45, span * 3.2)
    cove_radius = max(span * 1.35, floor_radius * 0.32)
    wall_height = max(span * 4.2, cove_radius + span * 2.5)
    return CycloramaSpec(
        center_xy=(cx, cy),
        floor_z=bounds.floor_z - 0.001,
        floor_radius=floor_radius,
        cove_radius=cove_radius,
        wall_height=wall_height,
    )


def cyclorama_mesh_data(spec: CycloramaSpec) -> tuple[list[Vec3], list[tuple[int, ...]]]:
    """Generate vertices and faces (in local coordinates around (0, 0, 0)) for a 360-degree studio bowl.

    Face winding produces normals pointing upward on the floor and inward on the cove and wall.
    """
    n_rad = max(12, int(spec.radial_segments))
    n_cove = max(4, int(spec.cove_segments))

    # Build (radius, z) profile rings from inner floor out through the quarter-circle cove up the wall.
    rings: list[tuple[float, float]] = [
        (spec.floor_radius * 0.35, 0.0),
        (spec.floor_radius * 0.72, 0.0),
        (spec.floor_radius, 0.0),
    ]
    for step in range(1, n_cove + 1):
        angle = (0.5 * math.pi) * (step / n_cove)
        r = spec.floor_radius + spec.cove_radius * math.sin(angle)
        z = spec.cove_radius * (1.0 - math.cos(angle))
        rings.append((r, z))
    outer_r = spec.floor_radius + spec.cove_radius
    if spec.wall_height > spec.cove_radius + 1e-4:
        rings.append((outer_r, spec.wall_height))

    vertices: list[Vec3] = [(0.0, 0.0, 0.0)]  # center floor vertex (index 0)
    cos_sin = [
        (math.cos(2.0 * math.pi * j / n_rad), math.sin(2.0 * math.pi * j / n_rad))
        for j in range(n_rad)
    ]
    for radius, z in rings:
        for c, s in cos_sin:
            vertices.append((radius * c, radius * s, z))

    faces: list[tuple[int, ...]] = []
    # Center fan (normals point +Z).
    for j in range(n_rad):
        j_next = (j + 1) % n_rad
        faces.append((0, 1 + j, 1 + j_next))

    # Quad strips between consecutive rings (normals point +Z on floor, inward on cove and wall).
    for ring_idx in range(len(rings) - 1):
        base0 = 1 + ring_idx * n_rad
        base1 = 1 + (ring_idx + 1) * n_rad
        for j in range(n_rad):
            j_next = (j + 1) % n_rad
            faces.append((base0 + j, base1 + j, base1 + j_next, base0 + j_next))

    return vertices, faces


def flat_floor_mesh_data(radius: float, segments: int = 64) -> tuple[list[Vec3], list[tuple[int, ...]]]:
    """Generate a flat circular floor disc centered at (0, 0, 0) with upward (+Z) normals.

    Used for Shadow Catcher mode so no vertical cyclorama walls catch stray shadows.
    """
    r = _finite_float(radius, 3.0, minimum=0.1)
    n_seg = max(12, int(segments))
    vertices: list[Vec3] = [(0.0, 0.0, 0.0)]
    for j in range(n_seg):
        angle = 2.0 * math.pi * j / n_seg
        vertices.append((r * math.cos(angle), r * math.sin(angle), 0.0))
    faces: list[tuple[int, ...]] = [(0, 1 + j, 1 + (j + 1) % n_seg) for j in range(n_seg)]
    return vertices, faces


def turntable_keyframes(
    frame_start: int,
    frame_end: int,
    *,
    turns: float = 1.0,
    clockwise: bool = False,
) -> list[tuple[int, float]]:
    """Keyframes (frame, z_radians) for a seamless linear 360-degree loop across [frame_start, frame_end].

    The end key sits at `frame_end + 1` so looping back to `frame_start` has no duplicate frame.
    """
    start = int(frame_start)
    end = int(frame_end)
    if end <= start:
        end = start + 119
    direction = -1.0 if clockwise else 1.0
    total_angle = direction * 2.0 * math.pi * float(turns)
    return [(start, 0.0), (end + 1, total_angle)]


def turntable_angle_at(
    frame: float,
    frame_start: int,
    frame_end: int,
    *,
    turns: float = 1.0,
    clockwise: bool = False,
) -> float:
    """Linear turntable Z-angle in radians at `frame`."""
    (f0, a0), (f1, a1) = turntable_keyframes(frame_start, frame_end, turns=turns, clockwise=clockwise)
    t = (float(frame) - f0) / (f1 - f0)
    return a0 + t * (a1 - a0)


@dataclass(frozen=True)
class StudioPreset:
    """User-saved Studio & HDRI configuration persisted in `studio_presets.json`."""

    name: str
    lighting_preset: str = "studio"
    backdrop_mode: str = "bowl"
    backdrop_color: Vec3 | None = None
    floor_roughness: float = 0.08
    exposure: float = 1.0
    rig_rotation: float = 0.0
    key_scale: float = 1.0
    fill_scale: float = 1.0
    rim_scale: float = 1.0
    framing: str = "full"
    focal_length: float = DEFAULT_FOCAL_LENGTH_MM
    dof_enabled: bool = False
    dof_fstop: float = 2.8
    hdri_key: str = ""
    hdri_file: str = ""
    hdri_strength: float = 1.0
    hdri_rotation: float = 0.0
    hdri_temperature: float = hdri_mod.DEFAULT_TEMPERATURE
    bg_mode: str = "hdri"
    bg_blur: float = 0.35
    bg_color: Vec3 = DEFAULT_BG_COLOR
    turntable: bool = False
    turntable_mode: str = "camera"
    turntable_clockwise: bool = False

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if not name:
            raise StudioPresetError("A studio preset needs a name.")
        if name.upper() == "NONE":
            raise StudioPresetError("'NONE' is reserved; choose another preset name.")
        if any(ch in name for ch in "\r\n\t"):
            raise StudioPresetError("Studio preset names cannot contain line breaks or tabs.")
        if len(name) > STUDIO_PRESET_NAME_LIMIT:
            raise StudioPresetError(f"Studio preset names are at most {STUDIO_PRESET_NAME_LIMIT} characters.")

        object.__setattr__(self, "name", name)
        object.__setattr__(
            self,
            "lighting_preset",
            self.lighting_preset if self.lighting_preset in PRESETS else "studio",
        )
        object.__setattr__(self, "backdrop_mode", normalize_backdrop_mode(self.backdrop_mode))
        object.__setattr__(self, "backdrop_color", _rgb_tuple(self.backdrop_color, None))
        object.__setattr__(self, "floor_roughness", _finite_float(self.floor_roughness, 0.08, minimum=0.0, maximum=1.0))
        object.__setattr__(self, "exposure", _finite_float(self.exposure, 1.0, minimum=0.0, maximum=10.0))
        object.__setattr__(self, "rig_rotation", _finite_float(self.rig_rotation, 0.0, minimum=-360.0, maximum=360.0))
        object.__setattr__(self, "key_scale", _finite_float(self.key_scale, 1.0, minimum=0.0, maximum=5.0))
        object.__setattr__(self, "fill_scale", _finite_float(self.fill_scale, 1.0, minimum=0.0, maximum=5.0))
        object.__setattr__(self, "rim_scale", _finite_float(self.rim_scale, 1.0, minimum=0.0, maximum=5.0))
        object.__setattr__(self, "framing", self.framing if self.framing in FRAMING_PRESETS else "full")
        object.__setattr__(
            self,
            "focal_length",
            _finite_float(self.focal_length, DEFAULT_FOCAL_LENGTH_MM, minimum=12.0, maximum=300.0),
        )
        object.__setattr__(self, "dof_enabled", bool(self.dof_enabled))
        object.__setattr__(self, "dof_fstop", _finite_float(self.dof_fstop, 2.8, minimum=0.7, maximum=32.0))
        object.__setattr__(self, "hdri_key", str(self.hdri_key or "").strip())
        object.__setattr__(self, "hdri_file", str(self.hdri_file or "").strip())
        object.__setattr__(self, "hdri_strength", _finite_float(self.hdri_strength, 1.0, minimum=0.0, maximum=20.0))
        object.__setattr__(
            self,
            "hdri_rotation",
            _finite_float(self.hdri_rotation, 0.0, minimum=-360.0, maximum=360.0),
        )
        object.__setattr__(
            self,
            "hdri_temperature",
            _finite_float(
                self.hdri_temperature,
                hdri_mod.DEFAULT_TEMPERATURE,
                minimum=hdri_mod.MIN_TEMPERATURE,
                maximum=hdri_mod.MAX_TEMPERATURE,
            ),
        )
        object.__setattr__(
            self,
            "bg_mode",
            self.bg_mode if self.bg_mode in hdri_mod.BACKGROUND_MODES else "hdri",
        )
        object.__setattr__(self, "bg_blur", _finite_float(self.bg_blur, 0.35, minimum=0.0, maximum=1.0))
        bg = _rgb_tuple(self.bg_color, DEFAULT_BG_COLOR)
        object.__setattr__(self, "bg_color", bg if bg is not None else DEFAULT_BG_COLOR)
        object.__setattr__(self, "turntable", bool(self.turntable))
        object.__setattr__(
            self,
            "turntable_mode",
            self.turntable_mode if self.turntable_mode in TURNTABLE_MODES else "camera",
        )
        object.__setattr__(self, "turntable_clockwise", bool(self.turntable_clockwise))

    def to_dict(self) -> dict:
        return {
            "lighting_preset": self.lighting_preset,
            "backdrop_mode": self.backdrop_mode,
            "backdrop_color": [round(v, 5) for v in self.backdrop_color] if self.backdrop_color is not None else None,
            "floor_roughness": round(self.floor_roughness, 5),
            "exposure": round(self.exposure, 5),
            "rig_rotation": round(self.rig_rotation, 5),
            "key_scale": round(self.key_scale, 5),
            "fill_scale": round(self.fill_scale, 5),
            "rim_scale": round(self.rim_scale, 5),
            "framing": self.framing,
            "focal_length": round(self.focal_length, 3),
            "dof_enabled": self.dof_enabled,
            "dof_fstop": round(self.dof_fstop, 3),
            "hdri_key": self.hdri_key,
            "hdri_file": self.hdri_file,
            "hdri_strength": round(self.hdri_strength, 5),
            "hdri_rotation": round(self.hdri_rotation, 5),
            "hdri_temperature": round(self.hdri_temperature, 2),
            "bg_mode": self.bg_mode,
            "bg_blur": round(self.bg_blur, 5),
            "bg_color": [round(v, 5) for v in self.bg_color],
            "turntable": self.turntable,
            "turntable_mode": self.turntable_mode,
            "turntable_clockwise": self.turntable_clockwise,
        }

    @classmethod
    def from_dict(cls, name: str, data: dict) -> "StudioPreset":
        if not isinstance(data, dict):
            data = {}
        return cls(
            name=name,
            lighting_preset=str(data.get("lighting_preset", "studio")),
            backdrop_mode=normalize_backdrop_mode(data.get("backdrop_mode", "bowl")),
            backdrop_color=_rgb_tuple(data.get("backdrop_color"), None),
            floor_roughness=data.get("floor_roughness", 0.08),
            exposure=data.get("exposure", 1.0),
            rig_rotation=data.get("rig_rotation", 0.0),
            key_scale=data.get("key_scale", 1.0),
            fill_scale=data.get("fill_scale", 1.0),
            rim_scale=data.get("rim_scale", 1.0),
            framing=str(data.get("framing", "full")),
            focal_length=data.get("focal_length", DEFAULT_FOCAL_LENGTH_MM),
            dof_enabled=bool(data.get("dof_enabled", False)),
            dof_fstop=data.get("dof_fstop", 2.8),
            hdri_key=str(data.get("hdri_key", "")),
            hdri_file=str(data.get("hdri_file", "")),
            hdri_strength=data.get("hdri_strength", 1.0),
            hdri_rotation=data.get("hdri_rotation", 0.0),
            hdri_temperature=data.get("hdri_temperature", hdri_mod.DEFAULT_TEMPERATURE),
            bg_mode=str(data.get("bg_mode", "hdri")),
            bg_blur=data.get("bg_blur", 0.35),
            bg_color=_rgb_tuple(data.get("bg_color"), DEFAULT_BG_COLOR) or DEFAULT_BG_COLOR,
            turntable=bool(data.get("turntable", False)),
            turntable_mode=str(data.get("turntable_mode", "camera")),
            turntable_clockwise=bool(data.get("turntable_clockwise", False)),
        )


def default_studio_presets_path(cache_root: Path | None = None) -> Path:
    """studio_presets.json in the cache root, or in the default cs2-rigs folder."""
    root = Path(cache_root) if cache_root is not None else cache_mod.default_cache_root()
    return root / "studio_presets.json"


class StudioPresetStore:
    """Named Studio & HDRI presets persisted atomically in one JSON file."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else default_studio_presets_path()

    def load(self) -> dict[str, StudioPreset]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        rows = data.get("presets")
        if not isinstance(rows, dict):
            return {}
        presets: dict[str, StudioPreset] = {}
        for name, row in rows.items():
            if isinstance(name, str) and isinstance(row, dict):
                try:
                    presets[name] = StudioPreset.from_dict(name, row)
                except (TypeError, ValueError):
                    continue
        return presets

    def names(self) -> list[str]:
        return sorted(self.load(), key=str.casefold)

    def get(self, name: str) -> StudioPreset | None:
        return self.load().get(name)

    def save(self, preset: StudioPreset) -> None:
        presets = self.load()
        presets[preset.name] = preset
        self._write(presets)

    def delete(self, name: str) -> bool:
        presets = self.load()
        if name not in presets:
            return False
        del presets[name]
        self._write(presets)
        return True

    def _write(self, presets: dict[str, StudioPreset]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "schema_version": STUDIO_PRESET_SCHEMA_VERSION,
            "presets": {
                name: preset.to_dict()
                for name, preset in sorted(presets.items(), key=lambda row: row[0].casefold())
            },
        }
        tmp = proc.temp_name(self.path)
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="\n")
        proc.replace_file(tmp, self.path)
