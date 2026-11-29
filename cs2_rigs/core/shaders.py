"""Render-time shader effects read from the game's material values. No Blender imports here.

CS2 paints its weapons with a compositing shader whose colour and surface maps
are composed ahead of time, then adds a few effects at render time. The values
that drive them are stored on the paint material itself, so they can be read
from the finish's resolved values without guessing:

- `g_flPearlescentScale` is an angular band frequency, not an amplitude. The
  Printstream paints carry 20-25 (fine rainbow banding across the view range),
  Doppler 0.1-0.4 (one broad shift across the blade) and Fade 0.0 (no pearl
  banding at all). The sign turns the shift the other way. A non-zero value
  therefore means the finish is pearlescent; zero leaves the material alone.
- `F_PEARLESCENCE_MASK` with `g_tPearlescenceMask` limits the effect to the
  finish's pearl mask (Printstream's mask is a flat 0.75, Doppler has no mask).
- `g_bPearlescentOnMetallicOnly` limits the effect to metallic paint.
- `g_flWearAmount` fades the effect as the paint wears.

The same values feed the glove sheen (`F_CLOTH_SHADING`, `g_flSheenScale`) and
the sticker shader (`g_bGlitterSticker0`, `g_flGlitterScaleSticker0`, ...).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

PEARLESCENT_SCALE_KEYS = ("g_flPearlescentScale", "flPearlescentScale", "pearlescent")
PEARLESCENT_MASK_TEXTURE = "g_tPearlescenceMask"
PEARLESCENT_MASK_SWITCH = "F_PEARLESCENCE_MASK"
PEARLESCENT_METALLIC_ONLY = "g_bPearlescentOnMetallicOnly"
PEARLESCENT_GLITTER_NORMAL = "g_tGlitterNormal"
WEAR_VALUE = "g_flWearAmount"
# Anodized paint styles (ANODIZED, ANODIZED_MULTI, ANODIZED_AIR) coat metallic
# parts only; gating them on metalness keeps non-metallic rubber handles neutral.
ANODIZED_STYLES = (3, 4, 5)
PEARLESCENT_MAX_HUE_CYCLES = 2.2

# The scale is a frequency; this reference makes a scale of 4 count as dense
# pearl banding and keeps even a tiny non-zero scale visible.
PEARLESCENT_REFERENCE = 4.0
PEARLESCENT_MIN_STRENGTH = 0.35


def number(values: dict, name: str, default: float = 0.0) -> float:
    """One material value as a float, with tuple values read from their first channel."""
    value = values.get(name, default)
    if isinstance(value, (tuple, list)):
        value = value[0] if value else default
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def flag(values: dict, name: str, default: bool = False) -> bool:
    """One material switch: a non-zero number or the words true/on."""
    value = values.get(name)
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "off", "no")
    try:
        return bool(float(value))
    except (TypeError, ValueError):
        return default


def texture(values: dict, name: str, default: str = "") -> str:
    """One texture path from a material, or `default` when it has none."""
    value = values.get(name)
    return str(value) if isinstance(value, str) and value else default


def pearlescent_scale(values: dict) -> float:
    """The first pearlescent scale a material carries, in the game's own units."""
    for name in PEARLESCENT_SCALE_KEYS:
        if name in values:
            return number(values, name)
    return 0.0


def pearlescent_strength(scale: float) -> float:
    """A bounded effect amplitude for a raw angular band frequency.

    Zero is zero, so a finish without pearlescence is left untouched. The
    Printstream's fine banding saturates while a Doppler's single broad shift
    stays clearly visible.
    """
    scale = abs(float(scale))
    if scale <= 0.0:
        return 0.0
    density = min(1.0, (scale / PEARLESCENT_REFERENCE) ** 0.5)
    return round(PEARLESCENT_MIN_STRENGTH + (1.0 - PEARLESCENT_MIN_STRENGTH) * density, 4)


@dataclass(frozen=True)
class Pearlescent:
    """What one finish's pearlescence needs, read from its resolved values."""

    scale: float
    strength: float
    hue_cycles: float
    direction: float
    mask: str
    masked: bool
    metallic_only: bool
    style: int
    wear: float
    glitter_normal: str = ""

    @property
    def enabled(self) -> bool:
        return self.strength > 0.0 and self.scale != 0.0

    @property
    def wear_damping(self) -> float:
        """Pearl fades with paint wear, as the game's pearl layer follows the paint."""
        return round(max(0.0, 1.0 - 0.45 * min(max(self.wear, 0.0), 1.0)), 4)

    @property
    def effective_strength(self) -> float:
        return round(self.strength * self.wear_damping, 4)


def pearlescent_hue_cycles(scale: float) -> float:
    """View-angle hue cycles calibrated from the game's raw pearlescent scale.

    Compresses high Printstream scales (20-25) into ~1.9-2.0 broad pastel cycles
    instead of tight zebra stripes while preserving Doppler's gentle shift.
    """
    scale = abs(float(scale))
    if scale <= 0.0:
        return 0.0
    return round(min(PEARLESCENT_MAX_HUE_CYCLES, 0.25 + 0.38 * math.log2(1.0 + scale)), 4)


def pearlescent(values: dict) -> Pearlescent:
    """Read a finish's pearlescent values, keeping the game's own texture paths."""
    scale = pearlescent_scale(values)
    mask = texture(values, PEARLESCENT_MASK_TEXTURE)
    style = int(number(values, "F_PAINT_STYLE", 0))
    return Pearlescent(
        scale=float(scale),
        strength=pearlescent_strength(scale),
        hue_cycles=pearlescent_hue_cycles(scale),
        direction=-1.0 if scale < 0 else 1.0,
        mask=mask,
        masked=flag(values, PEARLESCENT_MASK_SWITCH) or bool(mask),
        metallic_only=flag(values, PEARLESCENT_METALLIC_ONLY) or style in ANODIZED_STYLES,
        style=style,
        wear=number(values, WEAR_VALUE),
        glitter_normal=texture(values, PEARLESCENT_GLITTER_NORMAL),
    )
