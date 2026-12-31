"""Pure-Python weapon combat VFX profiles, presets, physics, and envelopes.

No Blender imports here; cs2_rigs/combat_vfx.py builds the Blender objects from
what this module computes.
"""

from __future__ import annotations

import json
import math
import random
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from . import proc
from .converter import Converter
from .skins import ITEM_NAMES

CATALOGUE_VERSION = 1
WEAPONS_VDATA = "scripts/weapons.vdata_c"

VFX_ROLE = "combat_vfx"
VFX_STATE_PROP = "cs2rig_combat_vfx"
VFX_PART_PROP = "cs2rig_vfx_part"
VFX_OWNER_PROP = "cs2rig_vfx_owner"

MODE_FREEZE = "freeze"
MODE_BURST = "burst"
MODES: tuple[tuple[str, str, str], ...] = (
    (
        MODE_FREEZE,
        "Freeze Frame",
        "Instant mid-shot flash, flying shell and tracer on the current frame for stills and thumbnails",
    ),
    (
        MODE_BURST,
        "Animated Burst",
        "Keyframed single shot or rapid-fire burst synced to the weapon's real CS2 fire rate",
    ),
)

FIRE_MODE_SINGLE = "single"
FIRE_MODE_BURST3 = "burst3"
FIRE_MODE_SPRAY = "spray"
FIRE_MODE_FULL_AUTO = "full_auto"
FIRE_MODES: tuple[tuple[str, str, str], ...] = (
    (
        FIRE_MODE_SINGLE,
        "Single Tap",
        "Single precision shot synced to the weapon's real CS2 profile with clean recoil recovery",
    ),
    (
        FIRE_MODE_BURST3,
        "3-Round Burst",
        "Tight 3-round burst synced to the weapon's real CS2 RPM",
    ),
    (
        FIRE_MODE_SPRAY,
        "8-Round Spray",
        "Controlled 8-round spray with progressive climb, brass rain and barrel smoke",
    ),
    (
        FIRE_MODE_FULL_AUTO,
        "Full-Auto Mag",
        "Sustained full-auto fire with RPM-synced brass, tracer cadence and spray recoil",
    ),
)
MAX_RPM_BURST_SHOTS = 30
_FIRE_MODE_DEFAULT_SHOTS: dict[str, int] = {
    FIRE_MODE_SINGLE: 1,
    FIRE_MODE_BURST3: 3,
    FIRE_MODE_SPRAY: 8,
    FIRE_MODE_FULL_AUTO: 15,
}
_VALID_FIRE_MODES: frozenset[str] = frozenset(_FIRE_MODE_DEFAULT_SHOTS.keys())

# Real CS2 VFX textures (verified in pak01_dir.vpk).
TEX_MUZZLE_STAR = "materials/effects/muzzleflashx.vtex_c"
TEX_MUZZLE_CORE = "materials/effects/muzzleflash2.vtex_c"
TEX_MUZZLE_FLAME = "materials/effects/muzzleflash4.vtex_c"
TEX_FLARE = "materials/particle/particle_flares/particle_flare_004.vtex_c"
TEX_GLOW = "materials/particle/particle_glow_04.vtex_c"
TEX_TRACER = "materials/particle/effects/bullet_tracer_seq.vtex_c"
TEX_SPARK = "materials/effects/spark.vtex_c"
TEX_VAPOR = "materials/particle/beam_smoke_01.vtex_c"
TEX_TASER_ARC = "materials/particle/beam_energy_01.vtex_c"
TEX_SMOKE = "materials/particle/smoke1/smoke1.vtex_c"

# Real CS2 3D shell casing models (all oriented with length along local +Y).
SHELL_RIFLE = "weapons/models/shared/shells/ak47/ak47_casing.vmdl_c"
SHELL_9MM = "weapons/models/shared/shells/glock/glock_casing.vmdl_c"
SHELL_DEAGLE = "weapons/models/shared/shells/deagle/deagle_casing.vmdl_c"
SHELL_AWP = "weapons/models/shared/shells/awp/awp_casing.vmdl_c"
SHELL_P90 = "weapons/models/shared/shells/p90/p90_casing.vmdl_c"
SHELL_XM1014 = "weapons/models/shared/shells/shotgun/xm1014_casing.vmdl_c"
SHELL_NOVA = "weapons/models/shared/shells/shotgun/nova_casing.vmdl_c"
SHELL_MAG7 = "weapons/models/shared/shells/shotgun/mag7_casing.vmdl_c"

# Reverse map from CS2 item names (e.g. "weapon_glock") to CS2 Rigs keys (e.g. "glock18").
_ITEM_TO_WEAPON_KEY: dict[str, str] = {item: key for key, item in ITEM_NAMES.items()}

_FIREARM_TYPES: dict[str, str] = {
    "WEAPONTYPE_RIFLE": "rifle",
    "WEAPONTYPE_PISTOL": "pistol",
    "WEAPONTYPE_SUBMACHINEGUN": "smg",
    "WEAPONTYPE_SNIPER_RIFLE": "sniper",
    "WEAPONTYPE_SHOTGUN": "shotgun",
    "WEAPONTYPE_MACHINEGUN": "lmg",
    "WEAPONTYPE_TASER": "taser",
}

_SILENCER_MAP: dict[str, str] = {
    "WEAPONSILENCER_NONE": "none",
    "WEAPONSILENCER_DETACHABLE": "detachable",
    "WEAPONSILENCER_INTEGRATED": "integrated",
}

_WEAPON_LABELS: dict[str, str] = {
    "ak47": "AK-47",
    "aug": "AUG",
    "awp": "AWP",
    "bizon": "PP-Bizon",
    "cz75a": "CZ75-Auto",
    "deagle": "Desert Eagle",
    "elite": "Dual Berettas",
    "famas": "FAMAS",
    "fiveseven": "Five-SeveN",
    "g3sg1": "G3SG1",
    "galilar": "Galil AR",
    "glock18": "Glock-18",
    "hkp2000": "P2000",
    "m249": "M249",
    "m4a1_silencer": "M4A1-S",
    "m4a4": "M4A4",
    "mac10": "MAC-10",
    "mag7": "MAG-7",
    "mp5sd": "MP5-SD",
    "mp7": "MP7",
    "mp9": "MP9",
    "negev": "Negev",
    "nova": "Nova",
    "p250": "P250",
    "p90": "P90",
    "revolver": "R8 Revolver",
    "sawedoff": "Sawed-Off",
    "scar20": "SCAR-20",
    "sg556": "SG 553",
    "ssg08": "SSG 08",
    "taser": "Zeus x27",
    "tec9": "Tec-9",
    "ump45": "UMP-45",
    "usp_silencer": "USP-S",
    "xm1014": "XM1014",
}

FIREARM_KEYS: frozenset[str] = frozenset(_WEAPON_LABELS.keys())

_WEAPON_SHELL_OVERRIDES: dict[str, str] = {
    "deagle": SHELL_DEAGLE,
    "revolver": SHELL_DEAGLE,
    "awp": SHELL_AWP,
    "p90": SHELL_P90,
    "xm1014": SHELL_XM1014,
    "sawedoff": SHELL_XM1014,
    "nova": SHELL_NOVA,
    "mag7": SHELL_MAG7,
    "taser": "",
}

_CLASS_DEFAULTS: dict[str, dict] = {
    "rifle": {
        "shell_model": SHELL_RIFLE,
        "tracer_style": "standard",
        "flash_color": (1.0, 0.72, 0.28),
        "light_color": (1.0, 0.68, 0.30),
        "tracer_color": (1.0, 0.84, 0.44),
        "smoke_color": (0.64, 0.63, 0.62),
        "flash_length": 0.24,
        "flash_radius": 0.15,
        "flash_strength": 16.0,
        "light_power": 45.0,
        "light_radius": 0.06,
        "shell_speed": 2.2,
        "shell_spin": 24.0,
        "tracer_length": 1.8,
        "tracer_width": 0.018,
        "smoke_opacity": 0.22,
        "smoke_scale": 0.14,
    },
    "pistol": {
        "shell_model": SHELL_9MM,
        "tracer_style": "standard",
        "flash_color": (1.0, 0.76, 0.34),
        "light_color": (1.0, 0.72, 0.36),
        "tracer_color": (1.0, 0.86, 0.48),
        "smoke_color": (0.66, 0.65, 0.64),
        "flash_length": 0.14,
        "flash_radius": 0.09,
        "flash_strength": 13.0,
        "light_power": 28.0,
        "light_radius": 0.05,
        "shell_speed": 1.8,
        "shell_spin": 26.0,
        "tracer_length": 1.3,
        "tracer_width": 0.015,
        "smoke_opacity": 0.20,
        "smoke_scale": 0.11,
    },
    "smg": {
        "shell_model": SHELL_9MM,
        "tracer_style": "standard",
        "flash_color": (1.0, 0.74, 0.32),
        "light_color": (1.0, 0.70, 0.34),
        "tracer_color": (1.0, 0.84, 0.46),
        "smoke_color": (0.64, 0.63, 0.62),
        "flash_length": 0.17,
        "flash_radius": 0.11,
        "flash_strength": 14.0,
        "light_power": 32.0,
        "light_radius": 0.055,
        "shell_speed": 2.0,
        "shell_spin": 28.0,
        "tracer_length": 1.5,
        "tracer_width": 0.016,
        "smoke_opacity": 0.22,
        "smoke_scale": 0.12,
    },
    "sniper": {
        "shell_model": SHELL_RIFLE,
        "tracer_style": "sniper_wisp",
        "flash_color": (1.0, 0.68, 0.22),
        "light_color": (1.0, 0.64, 0.26),
        "tracer_color": (1.0, 0.88, 0.56),
        "smoke_color": (0.72, 0.74, 0.76),
        "flash_length": 0.34,
        "flash_radius": 0.21,
        "flash_strength": 22.0,
        "light_power": 75.0,
        "light_radius": 0.075,
        "shell_speed": 2.5,
        "shell_spin": 20.0,
        "tracer_length": 2.8,
        "tracer_width": 0.032,
        "smoke_opacity": 0.34,
        "smoke_scale": 0.21,
    },
    "shotgun": {
        "shell_model": SHELL_XM1014,
        "tracer_style": "shotgun",
        "flash_color": (1.0, 0.64, 0.20),
        "light_color": (1.0, 0.60, 0.22),
        "tracer_color": (1.0, 0.80, 0.38),
        "smoke_color": (0.62, 0.61, 0.60),
        "flash_length": 0.28,
        "flash_radius": 0.20,
        "flash_strength": 20.0,
        "light_power": 65.0,
        "light_radius": 0.07,
        "shell_speed": 2.1,
        "shell_spin": 18.0,
        "tracer_length": 1.6,
        "tracer_width": 0.014,
        "smoke_opacity": 0.34,
        "smoke_scale": 0.18,
    },
    "lmg": {
        "shell_model": SHELL_RIFLE,
        "tracer_style": "standard",
        "flash_color": (1.0, 0.68, 0.22),
        "light_color": (1.0, 0.64, 0.24),
        "tracer_color": (1.0, 0.82, 0.38),
        "smoke_color": (0.62, 0.61, 0.60),
        "flash_length": 0.30,
        "flash_radius": 0.19,
        "flash_strength": 19.0,
        "light_power": 60.0,
        "light_radius": 0.07,
        "shell_speed": 2.4,
        "shell_spin": 24.0,
        "tracer_length": 2.0,
        "tracer_width": 0.020,
        "smoke_opacity": 0.26,
        "smoke_scale": 0.16,
    },
    "taser": {
        "shell_model": "",
        "tracer_style": "taser_arc",
        "flash_color": (0.28, 0.82, 1.0),
        "light_color": (0.25, 0.78, 1.0),
        "tracer_color": (0.35, 0.88, 1.0),
        "smoke_color": (0.58, 0.68, 0.76),
        "flash_length": 0.18,
        "flash_radius": 0.12,
        "flash_strength": 24.0,
        "light_power": 55.0,
        "light_radius": 0.05,
        "shell_speed": 0.0,
        "shell_spin": 0.0,
        "tracer_length": 2.2,
        "tracer_width": 0.055,
        "smoke_opacity": 0.12,
        "smoke_scale": 0.10,
    },
    "silenced": {
        "shell_model": SHELL_RIFLE,
        "tracer_style": "suppressed",
        "flash_color": (0.95, 0.80, 0.56),
        "light_color": (0.95, 0.78, 0.54),
        "tracer_color": (0.92, 0.86, 0.74),
        "smoke_color": (0.68, 0.68, 0.68),
        "flash_length": 0.08,
        "flash_radius": 0.05,
        "flash_strength": 7.0,
        "light_power": 8.0,
        "light_radius": 0.045,
        "shell_speed": 1.9,
        "shell_spin": 24.0,
        "tracer_length": 1.2,
        "tracer_width": 0.012,
        "smoke_opacity": 0.42,
        "smoke_scale": 0.18,
    },
}

_WEAPON_TUNING_OVERRIDES: dict[str, dict] = {
    "awp": {
        "flash_length": 0.36,
        "flash_radius": 0.22,
        "flash_strength": 24.0,
        "light_power": 85.0,
        "shell_speed": 2.6,
        "smoke_scale": 0.22,
    },
    "deagle": {
        "flash_length": 0.21,
        "flash_radius": 0.13,
        "flash_strength": 18.0,
        "light_power": 46.0,
        "shell_speed": 2.1,
    },
    "revolver": {
        "flash_length": 0.23,
        "flash_radius": 0.14,
        "flash_strength": 19.0,
        "light_power": 50.0,
        "shell_speed": 2.0,
    },
    "p90": {
        "shell_speed": 1.2,
        "shell_spin": 20.0,
    },
}

_FALLBACK_SPECS: dict[str, dict] = {
    "ak47": {"weapon_class": "rifle", "cycle_time": 0.1},
    "aug": {"weapon_class": "rifle", "cycle_time": 0.1},
    "famas": {"weapon_class": "rifle", "cycle_time": 0.09},
    "galilar": {"weapon_class": "rifle", "cycle_time": 0.09},
    "m4a1_silencer": {"weapon_class": "rifle", "cycle_time": 0.1, "silencer_type": "detachable", "default_tracer": False},
    "m4a4": {"weapon_class": "rifle", "cycle_time": 0.09},
    "sg556": {"weapon_class": "rifle", "cycle_time": 0.11},
    "cz75a": {"weapon_class": "pistol", "cycle_time": 0.1},
    "deagle": {"weapon_class": "pistol", "cycle_time": 0.225},
    "elite": {"weapon_class": "pistol", "cycle_time": 0.12, "dual_wield": True},
    "fiveseven": {"weapon_class": "pistol", "cycle_time": 0.15},
    "glock18": {"weapon_class": "pistol", "cycle_time": 0.15},
    "hkp2000": {"weapon_class": "pistol", "cycle_time": 0.17},
    "p250": {"weapon_class": "pistol", "cycle_time": 0.15},
    "revolver": {"weapon_class": "pistol", "cycle_time": 0.5},
    "tec9": {"weapon_class": "pistol", "cycle_time": 0.12},
    "usp_silencer": {"weapon_class": "pistol", "cycle_time": 0.17, "silencer_type": "detachable", "default_tracer": False},
    "bizon": {"weapon_class": "smg", "cycle_time": 0.08},
    "mac10": {"weapon_class": "smg", "cycle_time": 0.075},
    "mp5sd": {"weapon_class": "smg", "cycle_time": 0.08, "silencer_type": "integrated", "default_tracer": False},
    "mp7": {"weapon_class": "smg", "cycle_time": 0.08},
    "mp9": {"weapon_class": "smg", "cycle_time": 0.07},
    "p90": {"weapon_class": "smg", "cycle_time": 0.07},
    "ump45": {"weapon_class": "smg", "cycle_time": 0.09},
    "awp": {"weapon_class": "sniper", "cycle_time": 1.455},
    "g3sg1": {"weapon_class": "sniper", "cycle_time": 0.25},
    "scar20": {"weapon_class": "sniper", "cycle_time": 0.25},
    "ssg08": {"weapon_class": "sniper", "cycle_time": 1.25},
    "mag7": {"weapon_class": "shotgun", "cycle_time": 0.85, "num_pellets": 8},
    "nova": {"weapon_class": "shotgun", "cycle_time": 0.88, "num_pellets": 9},
    "sawedoff": {"weapon_class": "shotgun", "cycle_time": 0.85, "num_pellets": 8},
    "xm1014": {"weapon_class": "shotgun", "cycle_time": 0.35, "num_pellets": 6},
    "m249": {"weapon_class": "lmg", "cycle_time": 0.08},
    "negev": {"weapon_class": "lmg", "cycle_time": 0.075},
    "taser": {"weapon_class": "taser", "cycle_time": 0.15},
}


@dataclass(frozen=True)
class WeaponVfxProfile:
    weapon_key: str
    label: str
    weapon_class: str  # rifle | silenced | pistol | smg | sniper | shotgun | lmg | taser
    cycle_time: float
    num_pellets: int
    silencer_type: str  # none | detachable | integrated
    dual_wield: bool
    shell_model: str
    tracer_style: str  # standard | sniper_wisp | shotgun | taser_arc | suppressed
    default_tracer: bool
    flash_color: tuple[float, float, float]
    light_color: tuple[float, float, float]
    tracer_color: tuple[float, float, float]
    smoke_color: tuple[float, float, float]
    flash_length: float
    flash_radius: float
    flash_strength: float
    light_power: float
    light_radius: float
    shell_speed: float
    shell_spin: float
    tracer_length: float
    tracer_width: float
    smoke_opacity: float
    smoke_scale: float

    @property
    def rpm(self) -> int:
        return round(60.0 / self.cycle_time) if self.cycle_time > 0.0 else 0


@dataclass(frozen=True)
class VfxPreset:
    key: str
    label: str
    description: str
    badge: str
    mode: str
    burst_count: int
    shot_phase: float
    intensity: float
    scale: float
    muzzle_on: bool
    light_on: bool
    shells_on: bool
    tracer_on: bool | None
    smoke_on: bool
    suppressed: bool | None
    swatches: tuple[tuple[float, float, float], ...]


PRESET_ORDER: tuple[str, ...] = (
    "authentic",
    "thumbnail",
    "burst",
    "single_anim",
    "suppressed",
    "sniper_vapor",
    "shells_only",
    "flash_light",
)

PRESETS: dict[str, VfxPreset] = {
    "authentic": VfxPreset(
        key="authentic",
        label="CS2 Authentic",
        description="Exact in-game proportions, muzzle light, brass arc and tracer",
        badge="FREEZE",
        mode=MODE_FREEZE,
        burst_count=1,
        shot_phase=0.18,
        intensity=1.0,
        scale=1.0,
        muzzle_on=True,
        light_on=True,
        shells_on=True,
        tracer_on=None,
        smoke_on=True,
        suppressed=None,
        swatches=((1.0, 0.72, 0.28), (0.86, 0.68, 0.30), (0.58, 0.58, 0.60)),
    ),
    "thumbnail": VfxPreset(
        key="thumbnail",
        label="Cinematic Thumbnail",
        description="Punchy hero freeze-frame with bold flash, crisp flying shell and dramatic tracer",
        badge="HERO",
        mode=MODE_FREEZE,
        burst_count=1,
        shot_phase=0.22,
        intensity=1.45,
        scale=1.22,
        muzzle_on=True,
        light_on=True,
        shells_on=True,
        tracer_on=True,
        smoke_on=True,
        suppressed=None,
        swatches=((1.0, 0.62, 0.16), (1.0, 0.88, 0.44), (0.28, 0.22, 0.18)),
    ),
    "burst": VfxPreset(
        key="burst",
        label="Rapid Spray Burst",
        description="Keyframed 5-round burst synced to the weapon's real CS2 RPM",
        badge="ANIM",
        mode=MODE_BURST,
        burst_count=5,
        shot_phase=0.18,
        intensity=1.0,
        scale=1.0,
        muzzle_on=True,
        light_on=True,
        shells_on=True,
        tracer_on=None,
        smoke_on=True,
        suppressed=None,
        swatches=((1.0, 0.68, 0.22), (0.94, 0.78, 0.34), (0.44, 0.44, 0.48)),
    ),
    "single_anim": VfxPreset(
        key="single_anim",
        label="Single Shot (Animated)",
        description="Keyframed single shot with flash decay, shell bounce and lingering smoke",
        badge="ANIM",
        mode=MODE_BURST,
        burst_count=1,
        shot_phase=0.18,
        intensity=1.0,
        scale=1.0,
        muzzle_on=True,
        light_on=True,
        shells_on=True,
        tracer_on=None,
        smoke_on=True,
        suppressed=None,
        swatches=((1.0, 0.76, 0.34), (0.76, 0.66, 0.44), (0.52, 0.54, 0.58)),
    ),
    "suppressed": VfxPreset(
        key="suppressed",
        label="Suppressed Stealth",
        description="Subtle suppressor-tip puff, gentle warm glow, elevated gunsmoke and quiet brass drop",
        badge="STEALTH",
        mode=MODE_FREEZE,
        burst_count=1,
        shot_phase=0.20,
        intensity=0.75,
        scale=0.92,
        muzzle_on=True,
        light_on=True,
        shells_on=True,
        tracer_on=False,
        smoke_on=True,
        suppressed=True,
        swatches=((0.88, 0.78, 0.62), (0.64, 0.66, 0.70), (0.26, 0.28, 0.32)),
    ),
    "sniper_vapor": VfxPreset(
        key="sniper_vapor",
        label="Heavy Blast & Vapor",
        description="High-energy blast with bright light spill and prominent vapor trail",
        badge="HEAVY",
        mode=MODE_FREEZE,
        burst_count=1,
        shot_phase=0.24,
        intensity=1.35,
        scale=1.25,
        muzzle_on=True,
        light_on=True,
        shells_on=True,
        tracer_on=True,
        smoke_on=True,
        suppressed=False,
        swatches=((1.0, 0.64, 0.18), (0.84, 0.90, 0.96), (0.46, 0.50, 0.56)),
    ),
    "shells_only": VfxPreset(
        key="shells_only",
        label="Brass Rain (Shells Only)",
        description="Pure 3D tumbling CS2 shell casings with no muzzle flash or tracer",
        badge="SHELLS",
        mode=MODE_BURST,
        burst_count=6,
        shot_phase=0.25,
        intensity=1.0,
        scale=1.0,
        muzzle_on=False,
        light_on=False,
        shells_on=True,
        tracer_on=False,
        smoke_on=False,
        suppressed=None,
        swatches=((0.90, 0.72, 0.30), (0.72, 0.54, 0.22), (0.34, 0.28, 0.20)),
    ),
    "flash_light": VfxPreset(
        key="flash_light",
        label="Muzzle Flash & Light",
        description="Clean muzzle flash and dynamic weapon lighting with no shells or tracer",
        badge="CLEAN",
        mode=MODE_FREEZE,
        burst_count=1,
        shot_phase=0.14,
        intensity=1.15,
        scale=1.05,
        muzzle_on=True,
        light_on=True,
        shells_on=False,
        tracer_on=False,
        smoke_on=True,
        suppressed=None,
        swatches=((1.0, 0.74, 0.28), (1.0, 0.92, 0.68), (0.32, 0.28, 0.24)),
    ),
}


@dataclass(frozen=True)
class VfxState:
    weapon_key: str
    preset: str = "authentic"
    mode: str = MODE_FREEZE
    fire_frame: int = 1
    burst_count: int = 1
    shot_phase: float = 0.18
    intensity: float = 1.0
    scale: float = 1.0
    floor_z: float = 0.0
    seed: int = 0
    suppressed: bool = False
    muzzle_on: bool = True
    light_on: bool = True
    shells_on: bool = True
    tracer_on: bool = True
    smoke_on: bool = True
    fire_mode: str = FIRE_MODE_BURST3
    recoil_kick: bool = True
    tracer_every: int = 0

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_json(cls, raw: str | dict | None, fallback_weapon: str = "ak47") -> VfxState:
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
        mode = str(data.get("mode", MODE_FREEZE))
        if mode not in (MODE_FREEZE, MODE_BURST):
            mode = MODE_FREEZE
        preset = str(data.get("preset", "authentic"))
        if preset not in PRESETS:
            preset = "authentic"
        fire_mode = str(data.get("fire_mode", FIRE_MODE_BURST3))
        if fire_mode not in _VALID_FIRE_MODES:
            fire_mode = FIRE_MODE_BURST3
        return cls(
            weapon_key=str(data.get("weapon_key") or fallback_weapon),
            preset=preset,
            mode=mode,
            fire_frame=max(1, _as_int(data.get("fire_frame"), 1)),
            burst_count=max(1, min(64, _as_int(data.get("burst_count"), 1))),
            shot_phase=max(0.0, min(1.0, _as_float(data.get("shot_phase"), 0.18))),
            intensity=max(0.0, min(10.0, _as_float(data.get("intensity"), 1.0))),
            scale=max(0.1, min(5.0, _as_float(data.get("scale"), 1.0))),
            floor_z=_as_float(data.get("floor_z"), 0.0),
            seed=_as_int(data.get("seed"), 0),
            suppressed=bool(data.get("suppressed", False)),
            muzzle_on=bool(data.get("muzzle_on", True)),
            light_on=bool(data.get("light_on", True)),
            shells_on=bool(data.get("shells_on", True)),
            tracer_on=bool(data.get("tracer_on", True)),
            smoke_on=bool(data.get("smoke_on", True)),
            fire_mode=fire_mode,
            recoil_kick=bool(data.get("recoil_kick", True)),
            tracer_every=max(0, min(MAX_RPM_BURST_SHOTS, _as_int(data.get("tracer_every"), 0))),
        )


@dataclass(frozen=True)
class ShellKeyframe:
    frame: int
    time_s: float
    position: tuple[float, float, float]
    rotation_euler: tuple[float, float, float]
    bounced: bool


@dataclass(frozen=True)
class ShotEvent:
    index: int
    fire_frame: float
    barrel: int  # 0 = primary, 1 = secondary (Dual Berettas)


@dataclass(frozen=True)
class RpmShotEvent:
    index: int
    frame: float
    time_sec: float
    has_tracer: bool
    recoil_pitch_deg: float
    recoil_kick_m: float
    recoil_yaw_deg: float
    barrel: int = 0  # 0 = primary, 1 = secondary (Dual Berettas)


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


# ---------------------------------------------------------------------------
# KV3 weapons.vdata parser
# ---------------------------------------------------------------------------

_WANTED_VDATA_FIELDS = frozenset(
    {
        "_base",
        "_not_pickable",
        "m_flCycleTime",
        "m_nNumBullets",
        "m_eSilencerType",
        "m_nTracerFrequency",
        "m_WeaponType",
        "m_szTracerParticle",
        "m_szName",
    }
)

_NUM_RE = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")
_QUOTED_RE = re.compile(r'"([^"]*)"')


def _strip_kv3_comments(text: str) -> str:
    """Remove KV3 header comments, // line comments, and /* ... */ block comments without touching strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            if nl == -1:
                break
            out.append("\n")
            i = nl + 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                break
            i = end + 2
            continue
        if ch == "<" and text.startswith("<!--", i):
            end = text.find("-->", i + 4)
            if end == -1:
                break
            i = end + 3
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _find_matching(text: str, start: int, open_ch: str, close_ch: str) -> int:
    """Return index of the matching `close_ch` for `open_ch` at `start`, skipping quoted strings."""
    depth = 0
    in_str = False
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _parse_kv3_top_blocks(text: str) -> dict[str, str]:
    """Return {block_name: inner_body} for every top-level `{ ... }` entry inside the root KV3 object."""
    clean = _strip_kv3_comments(text)
    root_open = clean.find("{")
    if root_open == -1:
        return {}
    root_close = _find_matching(clean, root_open, "{", "}")
    if root_close == -1:
        root_close = len(clean)
    body = clean[root_open + 1 : root_close]

    blocks: dict[str, str] = {}
    i = 0
    n = len(body)
    while i < n:
        # Skip whitespace and commas.
        while i < n and body[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break
        # Read key (quoted or bare identifier).
        if body[i] == '"':
            end_q = body.find('"', i + 1)
            if end_q == -1:
                break
            key = body[i + 1 : end_q]
            i = end_q + 1
        else:
            start_k = i
            while i < n and body[i] not in " \t\r\n={}[]":
                i += 1
            key = body[start_k:i]
        if not key:
            i += 1
            continue
        while i < n and body[i] in " \t\r\n":
            i += 1
        if i >= n or body[i] != "=":
            # Skip to next line.
            nl = body.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        i += 1  # consume '='
        while i < n and body[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        if body[i] == "{":
            close_idx = _find_matching(body, i, "{", "}")
            if close_idx == -1:
                break
            blocks[key] = body[i + 1 : close_idx]
            i = close_idx + 1
        elif body[i] == "[":
            close_idx = _find_matching(body, i, "[", "]")
            i = n if close_idx == -1 else close_idx + 1
        else:
            # Scalar value: advance to end of line (respecting quotes).
            in_str = False
            while i < n:
                ch = body[i]
                if in_str:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                elif ch == '"':
                    in_str = True
                elif ch == "\n":
                    break
                i += 1
    return blocks


def _parse_block_fields(body: str) -> dict[str, str]:
    """Extract direct `key = raw_value` assignments from a KV3 block body, skipping nested `{ ... }` blocks."""
    fields: dict[str, str] = {}
    i = 0
    n = len(body)
    while i < n:
        while i < n and body[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break
        if body[i] == '"':
            end_q = body.find('"', i + 1)
            if end_q == -1:
                break
            key = body[i + 1 : end_q]
            i = end_q + 1
        else:
            start_k = i
            while i < n and body[i] not in " \t\r\n={}[]":
                i += 1
            key = body[start_k:i]
        if not key:
            i += 1
            continue
        while i < n and body[i] in " \t\r\n":
            i += 1
        if i >= n or body[i] != "=":
            nl = body.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        i += 1
        while i < n and body[i] in " \t\r\n":
            i += 1
        if i >= n:
            break
        if body[i] == "{":
            close_idx = _find_matching(body, i, "{", "}")
            i = n if close_idx == -1 else close_idx + 1
        elif body[i] == "[":
            close_idx = _find_matching(body, i, "[", "]")
            if close_idx == -1:
                break
            if key in _WANTED_VDATA_FIELDS:
                fields[key] = body[i : close_idx + 1].strip()
            i = close_idx + 1
        else:
            val_start = i
            in_str = False
            while i < n:
                ch = body[i]
                if in_str:
                    if ch == "\\" and i + 1 < n:
                        i += 2
                        continue
                    if ch == '"':
                        in_str = False
                elif ch == '"':
                    in_str = True
                elif ch in "\r\n":
                    break
                i += 1
            if key in _WANTED_VDATA_FIELDS:
                fields[key] = body[val_start:i].strip().rstrip(",")
    return fields


def _unquote(raw: str) -> str:
    m = _QUOTED_RE.search(raw)
    if m:
        return m.group(1)
    return raw.strip().strip('"')


def _parse_float_or_first(raw: str, fallback: float) -> float:
    nums = _NUM_RE.findall(raw)
    if not nums:
        return fallback
    return _as_float(nums[0], fallback)


def _parse_int_pair(raw: str, fallback: int) -> tuple[int, int]:
    nums = _NUM_RE.findall(raw)
    if not nums:
        return (fallback, fallback)
    first = int(round(_as_float(nums[0], float(fallback))))
    second = int(round(_as_float(nums[1], float(first)))) if len(nums) >= 2 else first
    return (first, second)


def parse_weapons_vdata(text: str) -> dict[str, dict]:
    """Parse every top-level `weapon_*` entry in CS2 `scripts/weapons.vdata` KV3 text.

    Resolves `_base` inheritance chains (e.g. `rifle` -> `primary` -> `weapon_base`)
    so omitted fields inherit their parent defaults cleanly.
    """
    raw_blocks = _parse_kv3_top_blocks(text)
    parsed_raw: dict[str, dict[str, str]] = {
        name: _parse_block_fields(body) for name, body in raw_blocks.items()
    }

    def _resolve(name: str, seen: set[str]) -> dict[str, str]:
        if name in seen or name not in parsed_raw:
            return {}
        seen.add(name)
        own = parsed_raw[name]
        base_raw = own.get("_base")
        merged: dict[str, str] = {}
        if base_raw:
            base_name = _unquote(base_raw)
            if base_name and base_name in parsed_raw:
                merged.update(_resolve(base_name, seen))
        merged.update(own)
        return merged

    weapons: dict[str, dict] = {}
    for name in parsed_raw:
        if not name.startswith("weapon_") or name == "weapon_base":
            continue
        if parsed_raw[name].get("_not_pickable") == "1":
            continue
        merged = _resolve(name, set())
        cycle_time = _parse_float_or_first(merged.get("m_flCycleTime", ""), 0.15)
        num_bullets = max(1, int(round(_parse_float_or_first(merged.get("m_nNumBullets", ""), 1.0))))
        silencer_raw = _unquote(merged.get("m_eSilencerType", "WEAPONSILENCER_NONE")) or "WEAPONSILENCER_NONE"
        tracer_primary, tracer_alt = _parse_int_pair(merged.get("m_nTracerFrequency", ""), 0)
        weapon_type = _unquote(merged.get("m_WeaponType", ""))
        tracer_particle = _unquote(merged.get("m_szTracerParticle", ""))
        sz_name = _unquote(merged.get("m_szName", "")) or name

        entry: dict = {
            "m_flCycleTime": cycle_time,
            "m_nNumBullets": num_bullets,
            "m_eSilencerType": silencer_raw,
            "m_nTracerFrequency": tracer_primary,
            "m_nTracerFrequency_alt": tracer_alt,
            "m_WeaponType": weapon_type,
            "m_szTracerParticle": tracer_particle,
            "m_szName": sz_name,
        }
        if "_base" in parsed_raw[name]:
            entry["_base"] = _unquote(parsed_raw[name]["_base"])
        weapons[name] = entry
    return weapons


def _weapon_key_from_item(item_name: str) -> str:
    if item_name in _ITEM_TO_WEAPON_KEY:
        return _ITEM_TO_WEAPON_KEY[item_name]
    return item_name.removeprefix("weapon_")


def _weapon_label(weapon_key: str) -> str:
    return _WEAPON_LABELS.get(weapon_key, weapon_key.replace("_", " ").upper())


def _build_profile_from_fields(
    weapon_key: str,
    weapon_class: str,
    *,
    cycle_time: float,
    num_pellets: int = 1,
    silencer_type: str = "none",
    dual_wield: bool = False,
    default_tracer: bool = True,
) -> WeaponVfxProfile:
    base_cls = "silenced" if silencer_type == "integrated" else weapon_class
    defaults = dict(_CLASS_DEFAULTS.get(base_cls, _CLASS_DEFAULTS["rifle"]))
    overrides = _WEAPON_TUNING_OVERRIDES.get(weapon_key)
    if overrides:
        defaults.update(overrides)
    shell_model = _WEAPON_SHELL_OVERRIDES.get(weapon_key, defaults["shell_model"])
    if weapon_key == "mp5sd":
        shell_model = SHELL_9MM

    return WeaponVfxProfile(
        weapon_key=weapon_key,
        label=_weapon_label(weapon_key),
        weapon_class=weapon_class,
        cycle_time=max(0.01, float(cycle_time)),
        num_pellets=max(1, int(num_pellets)),
        silencer_type=silencer_type,
        dual_wield=bool(dual_wield),
        shell_model=shell_model,
        tracer_style=str(defaults["tracer_style"]),
        default_tracer=bool(default_tracer),
        flash_color=tuple(defaults["flash_color"]),
        light_color=tuple(defaults["light_color"]),
        tracer_color=tuple(defaults["tracer_color"]),
        smoke_color=tuple(defaults["smoke_color"]),
        flash_length=float(defaults["flash_length"]),
        flash_radius=float(defaults["flash_radius"]),
        flash_strength=float(defaults["flash_strength"]),
        light_power=float(defaults["light_power"]),
        light_radius=float(defaults["light_radius"]),
        shell_speed=float(defaults["shell_speed"]),
        shell_spin=float(defaults["shell_spin"]),
        tracer_length=float(defaults["tracer_length"]),
        tracer_width=float(defaults["tracer_width"]),
        smoke_opacity=float(defaults["smoke_opacity"]),
        smoke_scale=float(defaults["smoke_scale"]),
    )


def build_profiles(
    weapons_vdata_text: str,
    items_game_doc: dict | None = None,
) -> dict[str, WeaponVfxProfile]:
    """Build `WeaponVfxProfile` entries for every CS2 firearm from `weapons.vdata`."""
    del items_game_doc  # reserved for future prefab overrides; weapons.vdata holds all core metrics
    parsed = parse_weapons_vdata(weapons_vdata_text)
    profiles: dict[str, WeaponVfxProfile] = {}

    for item_name, fields in parsed.items():
        weapon_type = fields.get("m_WeaponType", "")
        weapon_class = _FIREARM_TYPES.get(weapon_type)
        if weapon_class is None:
            continue

        weapon_key = _weapon_key_from_item(item_name)
        silencer_type = _SILENCER_MAP.get(fields.get("m_eSilencerType", ""), "none")
        cycle_time = _as_float(fields.get("m_flCycleTime"), 0.15)
        num_pellets = max(1, _as_int(fields.get("m_nNumBullets"), 1))
        dual_wield = weapon_key == "elite"

        tracer_primary = _as_int(fields.get("m_nTracerFrequency"), 1)
        tracer_alt = _as_int(fields.get("m_nTracerFrequency_alt"), tracer_primary)
        if silencer_type == "integrated":
            default_tracer = tracer_primary > 0
        elif silencer_type == "detachable":
            default_tracer = tracer_alt > 0
        else:
            default_tracer = tracer_primary > 0

        profiles[weapon_key] = _build_profile_from_fields(
            weapon_key,
            weapon_class,
            cycle_time=cycle_time,
            num_pellets=num_pellets,
            silencer_type=silencer_type,
            dual_wield=dual_wield,
            default_tracer=default_tracer,
        )

    return dict(sorted(profiles.items()))


def _profiles_to_json(profiles: dict[str, WeaponVfxProfile]) -> dict[str, dict]:
    return {key: asdict(profile) for key, profile in profiles.items()}


def _profiles_from_json(data: dict[str, dict]) -> dict[str, WeaponVfxProfile]:
    out: dict[str, WeaponVfxProfile] = {}
    for key, row in data.items():
        out[key] = WeaponVfxProfile(
            weapon_key=str(row["weapon_key"]),
            label=str(row["label"]),
            weapon_class=str(row["weapon_class"]),
            cycle_time=float(row["cycle_time"]),
            num_pellets=int(row["num_pellets"]),
            silencer_type=str(row["silencer_type"]),
            dual_wield=bool(row["dual_wield"]),
            shell_model=str(row["shell_model"]),
            tracer_style=str(row["tracer_style"]),
            default_tracer=bool(row["default_tracer"]),
            flash_color=tuple(float(c) for c in row["flash_color"]),
            light_color=tuple(float(c) for c in row["light_color"]),
            tracer_color=tuple(float(c) for c in row["tracer_color"]),
            smoke_color=tuple(float(c) for c in row["smoke_color"]),
            flash_length=float(row["flash_length"]),
            flash_radius=float(row["flash_radius"]),
            flash_strength=float(row["flash_strength"]),
            light_power=float(row["light_power"]),
            light_radius=float(row["light_radius"]),
            shell_speed=float(row["shell_speed"]),
            shell_spin=float(row["shell_spin"]),
            tracer_length=float(row["tracer_length"]),
            tracer_width=float(row["tracer_width"]),
            smoke_opacity=float(row["smoke_opacity"]),
            smoke_scale=float(row["smoke_scale"]),
        )
    return out


def load_or_build_catalogue(
    converter: Converter,
    package: Path,
    cache_file: Path,
    *,
    items_game=None,
) -> dict[str, WeaponVfxProfile]:
    """Load cached combat VFX weapon profiles or build them from `scripts/weapons.vdata_c`."""
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if cached.get("version") == CATALOGUE_VERSION and isinstance(cached.get("profiles"), dict):
            return _profiles_from_json(cached["profiles"])
    except (OSError, ValueError, KeyError, TypeError):
        pass

    vdata_text = converter.dump_block(package, WEAPONS_VDATA, "DATA")
    profiles = build_profiles(vdata_text, items_game_doc=items_game if isinstance(items_game, dict) else None)

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = proc.temp_name(cache_file)
    tmp.write_text(
        json.dumps({"version": CATALOGUE_VERSION, "profiles": _profiles_to_json(profiles)}),
        encoding="utf-8",
    )
    proc.replace_file(tmp, cache_file)
    return profiles


def fallback_profile(weapon_key: str) -> WeaponVfxProfile:
    """Deterministic safe fallback profile when a weapon key is absent from `weapons.vdata`."""
    key = weapon_key.strip().lower()
    spec = _FALLBACK_SPECS.get(key)
    if spec is not None:
        return _build_profile_from_fields(
            key,
            spec["weapon_class"],
            cycle_time=spec["cycle_time"],
            num_pellets=spec.get("num_pellets", 1),
            silencer_type=spec.get("silencer_type", "none"),
            dual_wield=spec.get("dual_wield", False),
            default_tracer=spec.get("default_tracer", True),
        )
    return _build_profile_from_fields(key or "rifle", "rifle", cycle_time=0.1)


def effective_profile(profile: WeaponVfxProfile, suppressed: bool) -> WeaponVfxProfile:
    """Return profile tuned for suppressed vs unsuppressed firing."""
    use_silenced = suppressed or profile.silencer_type == "integrated"
    if use_silenced:
        if profile.weapon_class == "taser":
            return profile
        sil = _CLASS_DEFAULTS["silenced"]
        return replace(
            profile,
            tracer_style="suppressed",
            flash_color=tuple(sil["flash_color"]),
            light_color=tuple(sil["light_color"]),
            tracer_color=tuple(sil["tracer_color"]),
            smoke_color=tuple(sil["smoke_color"]),
            flash_length=min(profile.flash_length * 0.42, float(sil["flash_length"])),
            flash_radius=min(profile.flash_radius * 0.42, float(sil["flash_radius"])),
            flash_strength=min(profile.flash_strength * 0.45, float(sil["flash_strength"])),
            light_power=min(profile.light_power * 0.25, float(sil["light_power"])),
            light_radius=min(profile.light_radius, float(sil["light_radius"])),
            smoke_opacity=max(profile.smoke_opacity, float(sil["smoke_opacity"])),
            smoke_scale=max(profile.smoke_scale, float(sil["smoke_scale"])),
        )
    # Unsuppressed: if the base profile was already unsuppressed, return it directly.
    if profile.tracer_style != "suppressed":
        return profile
    cls_def = _CLASS_DEFAULTS.get(profile.weapon_class, _CLASS_DEFAULTS["rifle"])
    return replace(
        profile,
        tracer_style=str(cls_def["tracer_style"]),
        flash_color=tuple(cls_def["flash_color"]),
        light_color=tuple(cls_def["light_color"]),
        tracer_color=tuple(cls_def["tracer_color"]),
        smoke_color=tuple(cls_def["smoke_color"]),
        flash_length=float(cls_def["flash_length"]),
        flash_radius=float(cls_def["flash_radius"]),
        flash_strength=float(cls_def["flash_strength"]),
        light_power=float(cls_def["light_power"]),
        light_radius=float(cls_def["light_radius"]),
        smoke_opacity=float(cls_def["smoke_opacity"]),
        smoke_scale=float(cls_def["smoke_scale"]),
    )


def muzzle_socket_name(profile: WeaponVfxProfile, suppressed: bool, barrel: int = 0) -> str:
    """Attachment socket name for muzzle flash / tracer on this weapon."""
    if profile.dual_wield and barrel == 1:
        return "muzzle_flash2"
    if profile.silencer_type == "detachable" and suppressed:
        return "muzzle_flash2"
    return "muzzle_flash"


def shell_socket_name(profile: WeaponVfxProfile, barrel: int = 0) -> str:
    """Attachment socket name for shell ejection, or '' for shell-less weapons like Zeus x27."""
    if not profile.shell_model:
        return ""
    if profile.dual_wield and barrel == 1:
        return "shell_eject2"
    return "shell_eject"


def get_preset(key: str) -> VfxPreset:
    return PRESETS.get(key, PRESETS["authentic"])


def default_state(
    profile: WeaponVfxProfile,
    *,
    fire_frame: int = 1,
    preset: str = "authentic",
) -> VfxState:
    """Build the default `VfxState` for a weapon and preset."""
    base = VfxState(
        weapon_key=profile.weapon_key,
        preset=preset if preset in PRESETS else "authentic",
        fire_frame=max(1, int(fire_frame)),
        suppressed=profile.silencer_type in ("detachable", "integrated"),
        tracer_on=profile.default_tracer,
    )
    return apply_preset_to_state(base, profile, base.preset)


def apply_preset_to_state(
    state: VfxState,
    profile: WeaponVfxProfile,
    preset_key: str,
) -> VfxState:
    """Return a new `VfxState` with `preset_key` applied while preserving weapon/frame/floor/seed."""
    p = get_preset(preset_key)
    if profile.silencer_type == "integrated":
        suppressed = True
    elif profile.silencer_type == "detachable":
        suppressed = p.suppressed if p.suppressed is not None else True
    else:
        suppressed = False
    if p.tracer_on is not None:
        tracer_on = p.tracer_on
    else:
        tracer_on = False if suppressed else profile.default_tracer
    return replace(
        state,
        weapon_key=profile.weapon_key,
        preset=p.key,
        mode=p.mode,
        burst_count=p.burst_count,
        shot_phase=p.shot_phase,
        intensity=p.intensity,
        scale=p.scale,
        suppressed=suppressed,
        muzzle_on=p.muzzle_on,
        light_on=p.light_on,
        shells_on=p.shells_on,
        tracer_on=tracer_on,
        smoke_on=p.smoke_on,
    )


# ---------------------------------------------------------------------------
# Envelopes, tracers, pellet spread, burst timing, and shell physics
# ---------------------------------------------------------------------------


def flash_envelope(age_s: float, duration_s: float = 0.065) -> float:
    """Normalized muzzle flash intensity [0, 1] at `age_s` seconds after firing."""
    if age_s < 0.0 or duration_s <= 0.0 or age_s >= duration_s:
        return 0.0
    t = age_s / duration_s
    if t <= 0.15:
        return 1.0
    return ((1.0 - t) / 0.85) ** 1.8


def light_envelope(age_s: float, duration_s: float = 0.085) -> float:
    """Normalized muzzle light intensity [0, 1] at `age_s` seconds after firing."""
    if age_s < 0.0 or duration_s <= 0.0 or age_s >= duration_s:
        return 0.0
    t = age_s / duration_s
    if t <= 0.12:
        return 1.0
    return ((1.0 - t) / 0.88) ** 1.6


def smoke_envelope(age_s: float, duration_s: float = 0.60) -> float:
    """Normalized muzzle smoke opacity [0, 1] at `age_s` seconds after firing."""
    if age_s < 0.0 or duration_s <= 0.0 or age_s >= duration_s:
        return 0.0
    t = age_s / duration_s
    if t <= 0.15:
        return t / 0.15
    return ((1.0 - t) / 0.85) ** 1.3


def tracer_span(
    age_s: float,
    speed_mps: float,
    length_m: float,
    max_dist_m: float = 18.0,
) -> tuple[float, float, float]:
    """Animated tracer `(tail_dist, head_dist, opacity)` along barrel forward (`-Y`)."""
    if age_s < 0.0 or speed_mps <= 0.0 or length_m <= 0.0 or max_dist_m <= 0.0:
        return (0.0, 0.0, 0.0)
    head = age_s * speed_mps
    tail = max(0.0, head - length_m)
    if tail >= max_dist_m:
        return (max_dist_m, max_dist_m, 0.0)
    head_clamped = min(head, max_dist_m)
    if head_clamped <= tail:
        return (tail, tail, 0.0)
    fade_in = min(1.0, head / max(0.15, length_m * 0.25))
    fade_out = max(0.0, min(1.0, (max_dist_m - tail) / max(length_m, 0.5)))
    return (tail, head_clamped, fade_in * fade_out)


def freeze_tracer_span(
    phase: float,
    length_m: float,
    *,
    taser: bool = False,
) -> tuple[float, float, float]:
    """Freeze-frame tracer `(tail_dist, head_dist, opacity)` for `phase` in `[0, 1]`."""
    p = max(0.0, min(1.0, float(phase)))
    length = max(0.1, float(length_m))
    if taser:
        head = max(0.4, length * (0.45 + 0.55 * p))
        opacity = max(0.25, 1.0 - 0.55 * p)
        return (0.0, head, opacity)
    tail = 0.06 + p * length * 1.4
    head = tail + length
    opacity = max(0.15, 1.0 - 0.5 * p)
    return (tail, head, opacity)


def pellet_directions(
    num_pellets: int,
    spread_rad: float = 0.055,
    seed: int = 0,
) -> list[tuple[float, float, float]]:
    """Deterministic unit vectors around `(0, -1, 0)` for shotgun pellet fans."""
    count = max(1, int(num_pellets))
    if count == 1 or spread_rad <= 0.0:
        return [(0.0, -1.0, 0.0)]
    rng = random.Random(seed * 1000003 + count * 97 + 13)
    dirs: list[tuple[float, float, float]] = []
    # Center pellet + deterministic golden-angle ring distribution with subtle jitter.
    dirs.append((0.0, -1.0, 0.0))
    golden = math.pi * (3.0 - math.sqrt(5.0))
    base_angle = rng.uniform(0.0, math.tau)
    for i in range(1, count):
        frac = math.sqrt(i / (count - 0.35))
        r = spread_rad * frac * rng.uniform(0.85, 1.08)
        theta = base_angle + i * golden + rng.uniform(-0.18, 0.18)
        dx = math.sin(r) * math.cos(theta)
        dz = math.sin(r) * math.sin(theta)
        dy = -math.cos(r)
        inv = 1.0 / math.sqrt(dx * dx + dy * dy + dz * dz)
        dirs.append((dx * inv, dy * inv, dz * inv))
    return dirs


def shot_schedule(
    fire_frame: int,
    burst_count: int,
    cycle_time_s: float,
    fps: float,
    *,
    dual_wield: bool = False,
) -> list[ShotEvent]:
    """Build deterministic shot timing events for a single shot or rapid-fire burst."""
    count = max(1, int(burst_count))
    step_frames = max(0.01, float(cycle_time_s)) * max(1.0, float(fps))
    events: list[ShotEvent] = []
    for i in range(count):
        events.append(
            ShotEvent(
                index=i,
                fire_frame=float(fire_frame) + i * step_frames,
                barrel=(i % 2) if dual_wield else 0,
            )
        )
    return events


# Per-class procedural recoil profiles: (base_pitch_deg, climb_max_deg, base_kick_m, yaw_sway_deg).
_CLASS_RECOIL_SPEC: dict[str, tuple[float, float, float, float]] = {
    "rifle": (2.4, 6.5, 0.018, 1.6),
    "silenced": (1.6, 4.4, 0.012, 1.1),
    "smg": (1.5, 4.6, 0.011, 1.8),
    "pistol": (2.8, 5.2, 0.014, 0.9),
    "sniper": (5.8, 7.0, 0.032, 0.6),
    "shotgun": (5.4, 7.2, 0.028, 1.0),
    "lmg": (2.6, 7.2, 0.020, 2.3),
    "taser": (1.0, 1.5, 0.006, 0.3),
}

_WEAPON_RECOIL_OVERRIDES: dict[str, tuple[float, float, float, float]] = {
    "deagle": (5.0, 7.5, 0.024, 1.1),
    "revolver": (5.2, 7.6, 0.025, 1.0),
    "ak47": (2.7, 7.2, 0.020, 1.9),
    "m4a4": (2.2, 6.0, 0.017, 1.5),
    "m4a1_silencer": (1.6, 4.4, 0.012, 1.1),
    "mp9": (1.4, 4.4, 0.010, 1.9),
    "p90": (1.5, 4.8, 0.011, 2.0),
    "awp": (6.2, 7.4, 0.034, 0.6),
}


def default_shots_for_mode(fire_mode: str) -> int:
    """Return the default shot count for `fire_mode` (1..MAX_RPM_BURST_SHOTS)."""
    return _FIRE_MODE_DEFAULT_SHOTS.get(str(fire_mode), 3)


def _effective_tracer_cadence(profile: WeaponVfxProfile, shots: int, tracer_every: int) -> int:
    if int(tracer_every) > 0:
        return int(tracer_every)
    if shots <= 1:
        return 1
    if profile.weapon_class in ("rifle", "smg"):
        return 3
    return 1


def build_rpm_burst_plan(
    profile: WeaponVfxProfile,
    *,
    start_frame: float = 1.0,
    fps: float = 30.0,
    fire_mode: str = FIRE_MODE_BURST3,
    shots: int | None = None,
    tracer_every: int = 0,
    seed: int = 0,
) -> list[RpmShotEvent]:
    """Build an exact RPM-synced full-auto / burst firing plan for `profile`.

    Uses `profile.cycle_time * fps` for frame spacing, authentic CS2 tracer cadence
    (`tracer_every=0`), and deterministic progressive vertical climb with subtle
    alternating horizontal spray sway.
    """
    mode = str(fire_mode) if str(fire_mode) in _VALID_FIRE_MODES else FIRE_MODE_BURST3
    raw_shots = default_shots_for_mode(mode) if shots is None else int(shots)
    count = max(1, min(MAX_RPM_BURST_SHOTS, raw_shots))
    fps_val = max(1.0, float(fps))
    cycle_s = max(0.01, float(profile.cycle_time))
    step_frames = cycle_s * fps_val
    start_f = float(start_frame)
    cadence = _effective_tracer_cadence(profile, count, tracer_every)

    recoil_key = "silenced" if profile.tracer_style == "suppressed" else profile.weapon_class
    base_pitch, climb_max, base_kick, yaw_amp = _WEAPON_RECOIL_OVERRIDES.get(
        profile.weapon_key,
        _CLASS_RECOIL_SPEC.get(recoil_key, _CLASS_RECOIL_SPEC["rifle"]),
    )
    if profile.tracer_style == "suppressed" and profile.weapon_key in _WEAPON_RECOIL_OVERRIDES:
        base_pitch *= 0.78
        climb_max *= 0.78
        base_kick *= 0.78
        yaw_amp *= 0.78

    rng = random.Random(int(seed) * 1000003 + count * 131 + 29)
    sway_phase = rng.uniform(0.0, math.tau)

    events: list[RpmShotEvent] = []
    for i in range(count):
        climb_frac = 1.0 - math.exp(-i / 4.5)
        pitch_deg = (base_pitch + (climb_max - base_pitch) * climb_frac) * rng.uniform(0.93, 1.07)
        kick_m = base_kick * (1.0 + 0.35 * climb_frac) * rng.uniform(0.92, 1.08)
        sway_env = 0.15 if i == 0 else min(1.0, i / 4.0)
        # Alternating CS2-style S-pattern spray sway once sustained fire climbs.
        yaw_deg = yaw_amp * sway_env * (math.sin(i * 0.85 + sway_phase) + rng.uniform(-0.18, 0.18))
        events.append(
            RpmShotEvent(
                index=i,
                frame=start_f + i * step_frames,
                time_sec=i * cycle_s,
                has_tracer=(i % cadence == 0),
                recoil_pitch_deg=round(pitch_deg, 4),
                recoil_kick_m=round(kick_m, 6),
                recoil_yaw_deg=round(yaw_deg, 4),
                barrel=(i % 2) if profile.dual_wield else 0,
            )
        )
    return events


def recoil_curve_samples(
    events: list[RpmShotEvent],
    *,
    cycle_time: float,
    fps: float = 30.0,
) -> list[tuple[float, float, float, float]]:
    """Build `(frame, pitch_rad, yaw_rad, kick_y_m)` keyframes with sharp per-shot kick and smooth recovery."""
    if not events:
        return []
    fps_val = max(1.0, float(fps))
    cycle_s = max(0.01, float(cycle_time))
    samples: list[tuple[float, float, float, float]] = []

    first_f = float(events[0].frame)
    pre_f = first_f - min(1.0, max(0.5, cycle_s * fps_val * 0.4))
    samples.append((pre_f, 0.0, 0.0, 0.0))

    for idx, ev in enumerate(events):
        f = float(ev.frame)
        pitch = math.radians(ev.recoil_pitch_deg)
        yaw = math.radians(ev.recoil_yaw_deg)
        kick = float(ev.recoil_kick_m)
        samples.append((f, pitch, yaw, kick))

        if idx + 1 < len(events):
            next_f = float(events[idx + 1].frame)
            gap = next_f - f
            if gap >= 1.5:
                gap_s = gap / fps_val
                if gap_s >= 0.45:
                    # Slow-cycling weapon (e.g., AWP / shotgun): recover fully before next round.
                    mid_f = f + min(gap * 0.35, 0.12 * fps_val)
                    rest_f = f + min(gap * 0.72, 0.32 * fps_val)
                    samples.append((mid_f, pitch * 0.35, yaw * 0.35, kick * 0.30))
                    samples.append((rest_f, 0.0, 0.0, 0.0))
                    if next_f - rest_f > 1.2:
                        samples.append((next_f - 1.0, 0.0, 0.0, 0.0))
                else:
                    # Rapid-fire weapon: crisp partial dip between rounds so recoil visibly chatters.
                    dip_f = f + gap * 0.65
                    decay = max(0.28, min(0.72, math.exp(-(gap_s * 0.65) / 0.16)))
                    samples.append((dip_f, pitch * decay, yaw * decay, kick * (decay * 0.85)))

    last = events[-1]
    last_f = float(last.frame)
    last_pitch = math.radians(last.recoil_pitch_deg)
    last_yaw = math.radians(last.recoil_yaw_deg)
    last_kick = float(last.recoil_kick_m)

    mid_rec_f = last_f + max(2.0, round(0.10 * fps_val, 2))
    end_rec_f = last_f + max(5.0, round(0.28 * fps_val, 2))
    samples.append((mid_rec_f, last_pitch * 0.32, last_yaw * 0.25, last_kick * 0.25))
    samples.append((end_rec_f, 0.0, 0.0, 0.0))
    return samples


def rpm_summary(profile: WeaponVfxProfile, shots: int, fps: float = 30.0) -> str:
    """One-line RPM & burst timing readout, e.g. 'AK-47 · 600 RPM (3.0 fr/shot · 15 shots = 1.5s)'."""
    count = max(1, min(MAX_RPM_BURST_SHOTS, int(shots)))
    fps_val = max(1.0, float(fps))
    cycle_s = max(0.01, float(profile.cycle_time))
    fr_per_shot = cycle_s * fps_val
    duration_s = count * cycle_s
    unit = "shot" if count == 1 else "shots"
    return f"{profile.label} · {profile.rpm} RPM ({fr_per_shot:.1f} fr/shot · {count} {unit} = {duration_s:.1f}s)"


def _normalize(v: tuple[float, float, float], fallback: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if length < 1e-9:
        return fallback
    return (v[0] / length, v[1] / length, v[2] / length)


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def simulate_shell_trajectory(
    origin: tuple[float, float, float],
    eject_dir: tuple[float, float, float],
    up_dir: tuple[float, float, float],
    *,
    speed: float,
    spin_rad_s: float,
    duration_s: float = 1.4,
    fps: float = 30.0,
    start_frame: int = 1,
    floor_z: float = 0.0,
    gravity: float = 9.81,
    bounce: float = 0.42,
    friction: float = 0.55,
    seed: int = 0,
) -> list[ShellKeyframe]:
    """Simulate a deterministic 3D tumbling shell casing arc with floor bounce and settling."""
    edir = _normalize(eject_dir, (-0.92, 0.0, 0.40))
    udir = _normalize(up_dir, (0.0, 0.0, 1.0))

    # Build orthonormal basis (edir, side, ortho_up) for small angular jitter.
    side = _cross(edir, udir)
    if math.sqrt(side[0] ** 2 + side[1] ** 2 + side[2] ** 2) < 1e-5:
        alt = (1.0, 0.0, 0.0) if abs(edir[0]) < 0.9 else (0.0, 1.0, 0.0)
        side = _cross(edir, alt)
    side = _normalize(side, (1.0, 0.0, 0.0))
    ortho_up = _normalize(_cross(side, edir), (0.0, 0.0, 1.0))

    rng = random.Random(seed * 2654435761 + 17)
    spd = max(0.0, float(speed)) * (1.0 + rng.uniform(-0.08, 0.08))
    j_side = rng.uniform(-0.06, 0.06)
    j_up = rng.uniform(-0.05, 0.07)
    launch = _normalize(
        (
            edir[0] + side[0] * j_side + ortho_up[0] * j_up,
            edir[1] + side[1] * j_side + ortho_up[1] * j_up,
            edir[2] + side[2] * j_side + ortho_up[2] * j_up,
        ),
        edir,
    )

    vx = launch[0] * spd
    vy = launch[1] * spd
    vz = launch[2] * spd

    spin = float(spin_rad_s)
    wx = spin * rng.uniform(0.7, 1.15) * rng.choice((-1.0, 1.0))
    wy = spin * rng.uniform(0.25, 0.55) * rng.choice((-1.0, 1.0))
    wz = spin * rng.uniform(0.5, 0.95) * rng.choice((-1.0, 1.0))

    px, py, pz = float(origin[0]), float(origin[1]), float(origin[2])
    rx = rng.uniform(-0.25, 0.25)
    ry = rng.uniform(-0.25, 0.25)
    rz = rng.uniform(-0.25, 0.25)

    min_z = float(floor_z) + 0.006  # casing radius clearance above floor plane
    fps_val = max(1.0, float(fps))
    dt = 1.0 / fps_val
    steps = max(1, int(round(max(0.0, float(duration_s)) * fps_val)))
    sub_steps = 4
    sub_dt = dt / sub_steps
    restitution = max(0.0, min(0.95, float(bounce)))
    tangential_keep = max(0.0, min(1.0, 1.0 - float(friction)))

    bounced = False
    keyframes: list[ShellKeyframe] = [
        ShellKeyframe(
            frame=int(start_frame),
            time_s=0.0,
            position=(px, py, pz),
            rotation_euler=(rx, ry, rz),
            bounced=False,
        )
    ]

    for step in range(1, steps + 1):
        for _ in range(sub_steps):
            vz -= gravity * sub_dt
            px += vx * sub_dt
            py += vy * sub_dt
            pz += vz * sub_dt
            rx += wx * sub_dt
            ry += wy * sub_dt
            rz += wz * sub_dt

            if pz <= min_z:
                pz = min_z
                if vz < 0.0:
                    bounced = True
                    vz = -vz * restitution
                    if abs(vz) < 0.12:
                        vz = 0.0
                    vx *= tangential_keep
                    vy *= tangential_keep
                    wx *= 0.42
                    wy *= 0.42
                    wz *= 0.42
                else:
                    # Resting / rolling on floor: damp residual slide and tumble smoothly.
                    roll_damp = max(0.0, 1.0 - 6.0 * sub_dt)
                    spin_damp = max(0.0, 1.0 - 10.0 * sub_dt)
                    vx *= roll_damp
                    vy *= roll_damp
                    wx *= spin_damp
                    wy *= spin_damp
                    wz *= spin_damp
                    if abs(vx) < 0.005:
                        vx = 0.0
                    if abs(vy) < 0.005:
                        vy = 0.0
                    if abs(wx) < 0.05:
                        wx = 0.0
                    if abs(wy) < 0.05:
                        wy = 0.0
                    if abs(wz) < 0.05:
                        wz = 0.0

        keyframes.append(
            ShellKeyframe(
                frame=int(start_frame) + step,
                time_s=step * dt,
                position=(px, py, pz),
                rotation_euler=(rx, ry, rz),
                bounced=bounced,
            )
        )

    return keyframes


# ---------------------------------------------------------------------------
# Animation clip fire-frame detection & exported texture resolution
# ---------------------------------------------------------------------------

_NON_FIRE_TOKENS = (
    "dryfire",
    "dry_fire",
    "reload",
    "inspect",
    "deploy",
    "draw",
    "idle",
    "walk",
    "run",
    "sprint",
    "crouch",
    "jump",
    "silencer",
    "detach",
    "attach",
    "holster",
    "lookat",
)
_FIRE_TOKENS = ("shoot", "fire", "attack")


def detect_fire_frames(clip_entries: list[tuple[str, float, float]]) -> list[int]:
    """Return sorted unique integer fire start frames for shooting clips."""
    frames: set[int] = set()
    for name, frame_start, _frame_end in clip_entries:
        low = str(name).lower()
        if any(tok in low for tok in _NON_FIRE_TOKENS):
            continue
        if any(tok in low for tok in _FIRE_TOKENS):
            frames.add(int(round(float(frame_start))))
    return sorted(frames)


_SEQ_SINGLE_RE = re.compile(r"^(.+)_seq(\d+)$", re.IGNORECASE)
_SEQ_PAIR_RE = re.compile(r"^(.+)_seq(\d+)_(\d+)$", re.IGNORECASE)


def pick_exported_texture(out_dir: Path, vtex_path: str, frame: int = 0) -> Path | None:
    """Resolve an exported `.vtex_c` PNG: either `<stem>.png` or `<stem>_seq<N>.png` / `<stem>_seq<S>_<F>.png`."""
    norm = vtex_path.replace("\\", "/").removesuffix("_c")
    rel = Path(norm)
    stem = rel.stem
    search_dirs = [Path(out_dir) / rel.parent]
    if Path(out_dir) != search_dirs[0]:
        search_dirs.append(Path(out_dir))

    for folder in search_dirs:
        if not folder.is_dir():
            continue
        direct = folder / f"{stem}.png"
        if direct.is_file():
            return direct

        seq_files: list[tuple[int, int, str, Path]] = []
        stem_low = stem.lower()
        for candidate in folder.iterdir():
            if not candidate.is_file() or candidate.suffix.lower() != ".png":
                continue
            cand_stem = candidate.stem
            m_pair = _SEQ_PAIR_RE.match(cand_stem)
            if m_pair and m_pair.group(1).lower() == stem_low:
                seq_files.append((int(m_pair.group(2)), int(m_pair.group(3)), candidate.name, candidate))
                continue
            m_single = _SEQ_SINGLE_RE.match(cand_stem)
            if m_single and m_single.group(1).lower() == stem_low:
                seq_files.append((0, int(m_single.group(2)), candidate.name, candidate))

        if seq_files:
            seq_files.sort(key=lambda item: (item[0], item[1], item[2]))
            idx = int(frame) % len(seq_files)
            return seq_files[idx][3]

    return None
