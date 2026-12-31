"""CS2 utility and prop models, and the C4's LED readout. No Blender imports here.

The game keeps C4, grenades, the defuse kit, the Zeus x27 and the chicken in
different corners of the package, and the catalogue of holdable weapons leaves
some of them out entirely. This module finds their real ``.vmdl_c`` paths in the
package listing, so a model is still found when its folder is renamed, and it
draws the C4's seven-digit code as a 5x7 bitmap the LED material can emit.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from . import proc
from .converter import Converter, PackageEntry

CATALOGUE_VERSION = 4

PROP_ROLE = "prop"  # the value of core.targets.ROLE_PROP on every imported prop object
PROP_KEY_PROP = "cs2rig_prop_key"
PROP_STATE_PROP = "cs2rig_prop"
PROP_ROOT_PROP = "cs2rig_prop_root"
PROP_LED_PROP = "cs2rig_prop_led"
CHICKEN_SKIN_PROP = "cs2rig_chicken_skin"

KIND_C4 = "c4"
KIND_GRENADE = "grenade"
KIND_EQUIPMENT = "equipment"
KIND_CHICKEN = "chicken"
KIND_UTILITY = "utility"
UTILITY_KINDS = (KIND_C4, KIND_GRENADE, KIND_EQUIPMENT)

CHICKEN_MATERIALS_PREFIX = "materials/models/chicken/"
CHICKEN_BREED_ORDER = ("chicken", "chicken_polish", "chicken_silkie", "chicken_roasted")
CHICKEN_BREED_LABELS = {
    "chicken": "Catalan",
    "chicken_polish": "Polish",
    "chicken_silkie": "Silkie",
    "chicken_roasted": "Roasted",
}
_CHICKEN_SKIN_PREFIXES = (
    ("chicken_catalana_", "chicken", "Catalan"),
    ("chicken_catalan_", "chicken", "Catalan"),
    ("chicken_polish_", "chicken_polish", "Polish"),
    ("chicken_silkie_", "chicken_silkie", "Silkie"),
    ("chicken_roasted_", "chicken_roasted", "Roasted"),
)

# The handheld defuse multimeter: its 22-bone skeleton has the body on the
# `multimeter` root bone and two ten-bone cable chains, `cable_a000`..`009`
# and `cable_b000`..`009`, leaving the body through the ports at their roots.
DEFUSER_KEY = "defuser_multimeter"
DEFUSER_C4_KEY = "c4"
DEFUSER_HAND_BONE = "hand_L"
DEFUSER_BODY_BONE = "multimeter"
DEFUSER_CABLE_SIDES = ("a", "b")
DEFUSER_CABLE_SEGMENTS = 10
DEFAULT_CABLE_SAG = 0.20
CABLE_SAG_MIN = 0.0
CABLE_SAG_MAX = 1.0
# Where the cable target rests on the floor when there is no C4 to plug into.
DEFUSER_TARGET_GROUND_Z = 0.03

_RIFLE_DEFUSE_KINDS = frozenset({"rif", "smg", "snip", "shot", "mach"})
_PISTOL_DEFUSE_KEYS = frozenset({"taser"})


def choose_defuse_clip(
    clips,
    held_weapon_key: str = "",
    held_weapon_kind: str = "",
    *,
    standing: bool = False,
) -> str:
    """Pick the CS2 defuse loop clip matching the agent's held weapon and stance.

    CS2 ships crouching defuse loops for empty hands, rifles/SMGs/shotguns/snipers,
    pistols, knives, and the Talon Knife, plus standing loops for armed hands.
    When `standing=True` with empty hands (which has no standalone standing clip in
    CS2), this falls back cleanly to `defuse_crouch_loop`.
    """
    clip_list = [str(c) for c in (clips or ()) if c]
    if not clip_list:
        return ""

    key = str(held_weapon_key or "").strip().lower()
    kind = str(held_weapon_kind or "").strip().lower()

    if key == "knife_talon" or ("talon" in key and (kind == "knife" or key.startswith("knife"))):
        suffixes = ("_knife_talon", "_knife", "")
    elif kind == "knife" or key.startswith("knife"):
        suffixes = ("_knife", "")
    elif kind == "pist" or key in _PISTOL_DEFUSE_KEYS:
        suffixes = ("_pistol", "")
    elif kind in _RIFLE_DEFUSE_KINDS:
        suffixes = ("_rifle", "")
    else:
        suffixes = ("",)

    bases = ("defuse_loop", "defuse_crouch_loop") if standing else ("defuse_crouch_loop",)

    def _find_exact(stem: str) -> str:
        suffix = "/" + stem
        for clip in clip_list:
            if clip == stem or clip.endswith(suffix):
                return clip
        return ""

    for base in bases:
        for suf in suffixes:
            found = _find_exact(base + suf)
            if found:
                return found

    for token in ("defuse_loop", "defuse_crouch_loop") if standing else ("defuse_crouch_loop", "defuse_loop"):
        for clip in clip_list:
            if token in clip:
                return clip
    return ""

# CS2's own bomb code, the one the display shows in game.
DEFAULT_C4_CODE = "7355608"
C4_CODE_MAX_LEN = 8
C4_LED_WIDTH = 512
C4_LED_HEIGHT = 108
C4_LED_COLOR = (1.0, 0.11, 0.004, 1.0)
C4_LED_GLOW = (0.16, 0.018, 0.001, 1.0)
C4_LED_OFF = (0.002, 0.0015, 0.001, 1.0)

# The shapes a real seven-segment LED makes, five columns by seven rows.
DIGITS = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
}


@dataclass(frozen=True)
class PropSpec:
    """One utility model the panel offers, and the names it may be stored under."""

    key: str
    label: str
    kind: str
    forms: tuple[str, ...]  # model file stems, without '.vmdl_c'
    folders: tuple[str, ...] = ()  # where the game keeps it now, tried first


@dataclass(frozen=True)
class Prop:
    key: str
    label: str
    kind: str
    model: str  # the real path in the package, e.g. "weapons/models/c4/weapon_c4.vmdl_c"

    @property
    def stem(self) -> str:
        return self.model.rsplit("/", 1)[-1].removesuffix(".vmdl_c")

    @property
    def is_c4(self) -> bool:
        return self.kind == KIND_C4


@dataclass(frozen=True)
class PropState:
    """What a prop in the scene is, kept on its root object so a reopen still knows."""

    key: str
    label: str
    model: str
    code: str = ""

    @property
    def is_c4(self) -> bool:
        return self.key == "c4"


@dataclass(frozen=True)
class ChickenSkin:
    """One CS2 chicken skin material discovered from pak01_dir.vpk."""

    key: str  # e.g. "chicken_silkie_leopard"
    label: str  # e.g. "Silkie · Leopard"
    breed_key: str  # "chicken", "chicken_polish", "chicken_silkie", "chicken_roasted"
    material_path: str  # e.g. "materials/models/chicken/chicken_silkie_leopard.vmat_c"

    @property
    def short_label(self) -> str:
        """Variant name without the breed prefix, e.g. 'Leopard'."""
        return self.label.split(" · ", 1)[-1] if " · " in self.label else self.label

    @property
    def breed_label(self) -> str:
        return CHICKEN_BREED_LABELS.get(self.breed_key, self.breed_key)


PROP_SPECS = (
    PropSpec("c4", "C4 Explosive", KIND_C4, ("weapon_c4",), ("weapons/models/c4",)),
    PropSpec("hegrenade", "HE Grenade", KIND_GRENADE, ("weapon_hegrenade",), ("weapons/models/grenade/hegrenade",)),
    PropSpec("flashbang", "Flashbang", KIND_GRENADE, ("weapon_flashbang",), ("weapons/models/grenade/flashbang",)),
    PropSpec("smokegrenade", "Smoke Grenade", KIND_GRENADE, ("weapon_smokegrenade",), ("weapons/models/grenade/smokegrenade",)),
    PropSpec("molotov", "Molotov", KIND_GRENADE, ("weapon_molotov",), ("weapons/models/grenade/molotov",)),
    PropSpec(
        "incendiarygrenade",
        "Incendiary Grenade",
        KIND_GRENADE,
        ("weapon_incendiarygrenade",),
        ("weapons/models/grenade/incendiary",),
    ),
    PropSpec("decoy", "Decoy Grenade", KIND_GRENADE, ("weapon_decoy",), ("weapons/models/grenade/decoy",)),
    PropSpec("defuser", "Defuse Kit", KIND_EQUIPMENT, ("defuser",), ("weapons/models/defuser",)),
    PropSpec(
        "defuser_multimeter",
        "Defuser (Handheld)",
        KIND_EQUIPMENT,
        ("defuse_multimeter",),
        ("weapons/models/c4",),
    ),
    PropSpec("taser", "Zeus x27", KIND_EQUIPMENT, ("weapon_pist_taser",), ("weapons/models/taser",)),
    PropSpec("chicken", "Chicken", KIND_CHICKEN, ("chicken",), ("models/chicken",)),
    PropSpec("chicken_polish", "Chicken (Polish)", KIND_CHICKEN, ("chicken_polish",), ("models/chicken",)),
    PropSpec("chicken_silkie", "Chicken (Silkie)", KIND_CHICKEN, ("chicken_silkie",), ("models/chicken",)),
    PropSpec("chick", "Chick", KIND_CHICKEN, ("chick",), ("models/chicken",)),
    PropSpec("chicken_roasted", "Roasted Chicken", KIND_CHICKEN, ("chicken_roasted",), ("models/chicken",)),
    PropSpec("chicken_egg", "Chicken Egg", KIND_CHICKEN, ("egg_pristine",), ("models/chicken",)),
)

PROP_KEYS = tuple(spec.key for spec in PROP_SPECS)


def prop_group(kind: str) -> str:
    """Top-level category for a curated prop kind: KIND_UTILITY or KIND_CHICKEN."""
    return KIND_CHICKEN if kind == KIND_CHICKEN else KIND_UTILITY


def is_utility_prop(prop: Prop | PropSpec) -> bool:
    return prop.kind in UTILITY_KINDS


def is_chicken_prop(prop: Prop | PropSpec) -> bool:
    return prop.kind == KIND_CHICKEN


def utility_specs() -> tuple[PropSpec, ...]:
    return tuple(spec for spec in PROP_SPECS if spec.kind in UTILITY_KINDS)


def chicken_specs() -> tuple[PropSpec, ...]:
    return tuple(spec for spec in PROP_SPECS if spec.kind == KIND_CHICKEN)


def spec_for(key: str) -> PropSpec | None:
    return next((spec for spec in PROP_SPECS if spec.key == key), None)


def _stem_of(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".vmdl_c")


def _depth(path: str) -> int:
    return path.count("/")


def _candidates(spec: PropSpec) -> list[str]:
    return [f"{folder}/{form}.vmdl_c" for folder in spec.folders for form in spec.forms]


def resolve_prop(spec: PropSpec, paths: list[str], by_stem: dict[str, list[str]]) -> str:
    """The model's real path: the folder the game uses now, else one with the same file name.

    A model that has moved is still found by its stem, which the game keeps
    unique enough for this (``weapon_c4``, ``weapon_hegrenade``, ``defuser``,
    ``chicken``). Materials are never models, so they are skipped.
    """
    existing = set(paths)
    for candidate in _candidates(spec):
        if candidate in existing:
            return candidate
    found: list[str] = []
    for form in spec.forms:
        for path in by_stem.get(form.casefold(), []):
            if "/materials/" in path or path.rsplit("/", 1)[-1].startswith("."):
                continue
            found.append(path)
    return sorted(set(found), key=lambda path: (_depth(path), path))[0] if found else ""


def resolve_props(entries: list[PackageEntry]) -> list[Prop]:
    """Every prop the package actually holds, in panel order."""
    paths = [entry.path for entry in entries if entry.path.endswith(".vmdl_c")]
    by_stem: dict[str, list[str]] = {}
    for path in paths:
        by_stem.setdefault(_stem_of(path).casefold(), []).append(path)
    found = []
    for spec in PROP_SPECS:
        model = resolve_prop(spec, paths, by_stem)
        if model:
            found.append(Prop(key=spec.key, label=spec.label, kind=spec.kind, model=model))
    return found


def _entry_path(entry) -> str:
    return entry if isinstance(entry, str) else getattr(entry, "path", "")


def _clean_skin_variant(variant: str) -> str:
    tokens = [tok for tok in variant.split("_") if tok]
    if not tokens:
        return "Default"
    return " ".join(tok[:1].upper() + tok[1:].lower() for tok in tokens)


def discover_chicken_skins(entries) -> list[ChickenSkin]:
    """Discover every real CS2 chicken skin `.vmat_c` under `materials/models/chicken/`."""
    found: list[ChickenSkin] = []
    seen: set[str] = set()
    breed_rank = {k: i for i, k in enumerate(CHICKEN_BREED_ORDER)}

    for raw_entry in entries:
        path = _entry_path(raw_entry).replace("\\", "/").lstrip("/")
        low = path.lower()
        if not low.startswith(CHICKEN_MATERIALS_PREFIX):
            continue
        if low.endswith(".vmat_c"):
            compiled = path
            stem = low[len(CHICKEN_MATERIALS_PREFIX) : -len(".vmat_c")]
        elif low.endswith(".vmat"):
            compiled = path + "_c"
            stem = low[len(CHICKEN_MATERIALS_PREFIX) : -len(".vmat")]
        else:
            continue
        if not stem or "/" in stem or stem in seen:
            continue
        for prefix, breed_key, breed_label in _CHICKEN_SKIN_PREFIXES:
            if stem.startswith(prefix) and len(stem) > len(prefix):
                variant = stem[len(prefix) :]
                seen.add(stem)
                found.append(
                    ChickenSkin(
                        key=stem,
                        label=f"{breed_label} · {_clean_skin_variant(variant)}",
                        breed_key=breed_key,
                        material_path=compiled,
                    )
                )
                break

    found.sort(key=lambda skin: (breed_rank.get(skin.breed_key, 99), skin.label.casefold(), skin.key))
    return found


def skins_for_breed(skins: list[ChickenSkin], breed_key: str) -> list[ChickenSkin]:
    return [skin for skin in skins if skin.breed_key == breed_key]


def skin_by_key(skins: list[ChickenSkin], key: str) -> ChickenSkin | None:
    low = str(key or "").strip().lower()
    if not low:
        return None
    return next((skin for skin in skins if skin.key.lower() == low), None)


def skin_by_material(skins: list[ChickenSkin], material_path: str) -> ChickenSkin | None:
    norm = str(material_path or "").replace("\\", "/").strip().lstrip("/").lower()
    if not norm:
        return None
    if norm.endswith(".vmat"):
        norm += "_c"
    return next((skin for skin in skins if skin.material_path.lower() == norm), None)


def to_json(props: list[Prop]) -> list[dict]:
    return [asdict(prop) for prop in props]


def from_json(rows: list[dict]) -> list[Prop]:
    return [Prop(key=str(row["key"]), label=str(row["label"]), kind=str(row["kind"]), model=str(row["model"])) for row in rows]


def skins_to_json(skins: list[ChickenSkin]) -> list[dict]:
    return [asdict(skin) for skin in skins]


def skins_from_json(rows: list[dict]) -> list[ChickenSkin]:
    return [
        ChickenSkin(
            key=str(row["key"]),
            label=str(row["label"]),
            breed_key=str(row["breed_key"]),
            material_path=str(row["material_path"]),
        )
        for row in rows
    ]


def _write_catalogue(cache_file: Path, props: list[Prop], skins: list[ChickenSkin]) -> None:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = proc.temp_name(cache_file)
    tmp.write_text(
        json.dumps({"version": CATALOGUE_VERSION, "props": to_json(props), "chicken_skins": skins_to_json(skins)}),
        encoding="utf-8",
    )
    proc.replace_file(tmp, cache_file)


def load_or_build_props(
    converter: Converter,
    package: Path,
    cache_file: Path,
    entries=None,
) -> list[Prop]:
    """The prop list from cache_file, or built from the package listing and cached."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == CATALOGUE_VERSION and "props" in data:
            return from_json(data["props"])
    except (OSError, ValueError, KeyError, TypeError):
        pass

    listing = entries() if callable(entries) else entries
    if listing is None:
        listing = converter.list_package(package)
    props = resolve_props(listing)
    skins = discover_chicken_skins(listing)
    _write_catalogue(cache_file, props, skins)
    return props


def load_or_build_chicken_skins(
    converter: Converter,
    package: Path,
    cache_file: Path,
    entries=None,
) -> list[ChickenSkin]:
    """The CS2 chicken skin list from cache_file, or discovered from the package listing and cached."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == CATALOGUE_VERSION and isinstance(data.get("chicken_skins"), list):
            return skins_from_json(data["chicken_skins"])
    except (OSError, ValueError, KeyError, TypeError):
        pass

    listing = entries() if callable(entries) else entries
    if listing is None:
        listing = converter.list_package(package)
    props = resolve_props(listing)
    skins = discover_chicken_skins(listing)
    _write_catalogue(cache_file, props, skins)
    return skins


# --------------------------------------------------------------------------- #
# C4 LED code
# --------------------------------------------------------------------------- #
def format_c4_code(text: str | int) -> str:
    """The code as the LED shows it: digits only, at most eight, CS2's 7355608 when blank."""
    digits = "".join(char for char in str(text if text is not None else "") if char in "0123456789")
    return digits[:C4_CODE_MAX_LEN] or DEFAULT_C4_CODE


def c4_led_rows(text: str | int) -> list[str]:
    """The code as a 5x7 bitmap: seven rows of '0'/'1', one blank column between digits."""
    code = format_c4_code(text)
    rows = [""] * 7
    for index, char in enumerate(code):
        glyph = DIGITS.get(char)
        if glyph is None:
            continue
        if index:
            rows = [row + "0" for row in rows]
        rows = [row + line for row, line in zip(rows, glyph)]
    return rows


def _c4_led_state(text: str | int, width: int, height: int) -> np.ndarray | None:
    """Per-pixel LED state grid (0 = off, 1 = glow, 2 = lit), bottom row first."""
    rows = c4_led_rows(text)
    columns = len(rows[0]) if rows else 0
    if not columns:
        return None

    # Fill as much of the panel as the glyphs allow, keeping the digits' shape.
    dot = max(1, int(height * 0.86) // 7)
    widest = max(1, int(width * 0.92) // columns)
    dot = max(1, min(dot, widest))
    glyph_width = columns * dot
    glyph_height = 7 * dot
    left = (width - glyph_width) // 2
    bottom = (height - glyph_height) // 2

    # Build the 7 x columns bitmap flipped vertically (row 0 is top -> highest y).
    glyph = np.array([[bit == "1" for bit in line] for line in reversed(rows)], dtype=bool)
    upsampled = np.repeat(np.repeat(glyph, dot, axis=0), dot, axis=1)

    lit = np.zeros((height, width), dtype=bool)
    src_y0 = max(0, -bottom)
    src_x0 = max(0, -left)
    dst_y0 = max(0, bottom)
    dst_x0 = max(0, left)
    copy_h = min(glyph_height - src_y0, height - dst_y0)
    copy_w = min(glyph_width - src_x0, width - dst_x0)
    if copy_h > 0 and copy_w > 0:
        lit[dst_y0 : dst_y0 + copy_h, dst_x0 : dst_x0 + copy_w] = upsampled[
            src_y0 : src_y0 + copy_h, src_x0 : src_x0 + copy_w
        ]

    # A dim 1-pixel ring around every lit dot gives the LED a little spill.
    padded = np.zeros((height + 2, width + 2), dtype=bool)
    padded[1:-1, 1:-1] = lit
    dilated = (
        padded[:-2, :-2]
        | padded[:-2, 1:-1]
        | padded[:-2, 2:]
        | padded[1:-1, :-2]
        | padded[1:-1, 2:]
        | padded[2:, :-2]
        | padded[2:, 1:-1]
        | padded[2:, 2:]
    )
    # 0 = off, 1 = glow, 2 = lit
    state = dilated.astype(np.uint8)
    state[lit] = 2
    return state


def c4_led_pixels_array(text: str | int, width: int = C4_LED_WIDTH, height: int = C4_LED_HEIGHT) -> np.ndarray:
    """Flat float32 RGBA pixel buffer for Blender's `Image.pixels.foreach_set`, bottom row first."""
    width = max(8, int(width))
    height = max(8, int(height))
    state = _c4_led_state(text, width, height)
    if state is None:
        return np.tile(np.asarray(C4_LED_OFF, dtype=np.float32), width * height)
    palette = np.asarray((C4_LED_OFF, C4_LED_GLOW, C4_LED_COLOR), dtype=np.float32)
    return palette[state].ravel()


def c4_led_pixels(text: str | int, width: int = C4_LED_WIDTH, height: int = C4_LED_HEIGHT) -> list[float]:
    """The LED image as Blender wants it: RGBA floats, bottom row first.

    Each lit dot of the 5x7 glyphs becomes a square block of red, with a dim
    neighbour around it so the digits pick up a little bloom in a render.
    """
    width = max(8, int(width))
    height = max(8, int(height))
    state = _c4_led_state(text, width, height)
    if state is None:
        return list(C4_LED_OFF) * (width * height)

    off_c = list(C4_LED_OFF)
    glow_c = list(C4_LED_GLOW)
    lit_c = list(C4_LED_COLOR)
    off_row = off_c * width
    colors = (off_c, glow_c, lit_c)

    row_cache: dict[bytes, list[float]] = {}
    pixels: list[float] = []
    extend = pixels.extend
    for y in range(height):
        row = state[y]
        key = row.tobytes()
        cached = row_cache.get(key)
        if cached is None:
            if not row.any():
                cached = off_row
            else:
                changes = np.flatnonzero(row[1:] != row[:-1]) + 1
                bounds = [0, *changes.tolist(), width]
                vals = row[bounds[:-1]].tolist()
                cached = []
                cext = cached.extend
                for start, end, val in zip(bounds, bounds[1:], vals):
                    cext(colors[val] * (end - start))
            row_cache[key] = cached
        extend(cached)
    return pixels


# --------------------------------------------------------------------------- #
# defuser cable curve math
# --------------------------------------------------------------------------- #
def clamp_cable_sag(sag) -> float:
    """The Cable Sag slider value in metres, kept inside its usable range."""
    try:
        value = float(sag)
    except (TypeError, ValueError):
        return DEFAULT_CABLE_SAG
    if value != value:  # NaN
        return DEFAULT_CABLE_SAG
    return max(CABLE_SAG_MIN, min(CABLE_SAG_MAX, value))


def cable_sag(sag) -> float:
    """How far the middle of the cable hangs below the straight chord, in metres."""
    return clamp_cable_sag(sag)


def _point(start, end, t: float) -> tuple[float, float, float]:
    return (
        start[0] + (end[0] - start[0]) * t,
        start[1] + (end[1] - start[1]) * t,
        start[2] + (end[2] - start[2]) * t,
    )


def cable_control_points(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    sag=DEFAULT_CABLE_SAG,
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """The three points of a hanging cable spline: port, sagging middle, target.

    Blender's Bezier spline runs through each of these points, so the middle
    point is the straight chord's midpoint dropped by exactly ``sag`` metres.
    With zero sag all three points lie on the straight chord.
    """
    p0 = (float(start[0]), float(start[1]), float(start[2]))
    p2 = (float(end[0]), float(end[1]), float(end[2]))
    middle = _point(p0, p2, 0.5)
    return (
        p0,
        (middle[0], middle[1], middle[2] - cable_sag(sag)),
        p2,
    )


def cable_curve_control(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    sag=DEFAULT_CABLE_SAG,
) -> tuple[float, float, float]:
    """The quadratic Bezier control point matching the three-point hanging spline.

    A quadratic curve `(1-t)^2 P0 + 2t(1-t) Q + t^2 P2` passes through the dropped
    middle point at t = 0.5 when `Q = 2 * middle - chord_midpoint`.
    """
    p0, middle, p2 = cable_control_points(start, end, sag)
    chord_mid = _point(p0, p2, 0.5)
    return (
        2.0 * middle[0] - chord_mid[0],
        2.0 * middle[1] - chord_mid[1],
        2.0 * middle[2] - chord_mid[2],
    )


def cable_point_at(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    t: float,
    sag=DEFAULT_CABLE_SAG,
) -> tuple[float, float, float]:
    """A point on the smoothly sagging cable at parameter t in [0, 1]."""
    p0 = (float(start[0]), float(start[1]), float(start[2]))
    p2 = (float(end[0]), float(end[1]), float(end[2]))
    control = cable_curve_control(p0, p2, sag)
    t = max(0.0, min(1.0, float(t)))
    u = 1.0 - t
    return (
        u * u * p0[0] + 2.0 * u * t * control[0] + t * t * p2[0],
        u * u * p0[1] + 2.0 * u * t * control[1] + t * t * p2[1],
        u * u * p0[2] + 2.0 * u * t * control[2] + t * t * p2[2],
    )


def cable_sag_at_midpoint(start, end, sag=DEFAULT_CABLE_SAG) -> float:
    """How far the curve's middle hangs below the straight chord's middle."""
    chord_mid = _point(
        (float(start[0]), float(start[1]), float(start[2])),
        (float(end[0]), float(end[1]), float(end[2])),
        0.5,
    )
    middle = cable_control_points(start, end, sag)[1]
    return chord_mid[2] - middle[2]


# --------------------------------------------------------------------------- #
# metadata
# --------------------------------------------------------------------------- #
def serialize_state(state: PropState) -> str:
    return json.dumps(
        {
            "key": state.key,
            "label": state.label,
            "model": state.model,
            "code": format_c4_code(state.code) if state.is_c4 else "",
        }
    )


def deserialize_state(raw: str) -> PropState | None:
    if not raw:
        return None
    try:
        row = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(row, dict) or not row.get("key") or not row.get("model"):
        return None
    key = str(row["key"])
    return PropState(
        key=key,
        label=str(row.get("label", key)),
        model=str(row["model"]),
        code=format_c4_code(row.get("code", "")) if key == "c4" else "",
    )


def state_for(prop: Prop, code: str | int = "") -> PropState:
    return PropState(
        key=prop.key,
        label=prop.label,
        model=prop.model,
        code=format_c4_code(code) if prop.is_c4 else "",
    )


# --------------------------------------------------------------------------- #
# character detail layer (chicken faces and the like)
# --------------------------------------------------------------------------- #
DETAIL_TEXTURE = "g_tDetail"
DETAIL_SCALE = "g_vDetailTexCoordScale"
DETAIL_OFFSET = "g_vDetailTexCoordOffset"
TEXCOORD_CENTER = "g_vTexCoordCenter"
DETAIL_BLEND = "g_fDetailBlendFactor"


@dataclass(frozen=True)
class DetailLayer:
    """A character material's second colour texture and how it overlays the first.

    `materials/models/chicken/*.vmat` carry a real-colour face atlas in
    `g_tDetail` (red combs, yellow beaks, dark eyes) multiplied over a neutral
    base colour. Source2Viewer's glTF export writes only the base colour, so
    without this layer the comb, wattle, beak and eye rings render flat grey.
    The shader picks one cell of the atlas with a UV transform around the
    texture centre: `(uv - center) * scale + center + offset` in Source 2's
    V-down UV space. Blender's image UVs are V-up, so the V offset flips sign.
    """

    texture: str
    scale: tuple[float, float]
    location: tuple[float, float]  # Mapping node Location (POINT) for V-up Blender UVs
    blend: float = 1.0


def _pair(values: dict, name: str, default: tuple[float, float]) -> tuple[float, float]:
    value = values.get(name)
    if isinstance(value, (str, bytes)):
        return default
    try:
        if len(value) >= 2:
            return float(value[0]), float(value[1])
    except (TypeError, ValueError, KeyError):
        pass
    return default


def detail_layer(values: dict) -> DetailLayer | None:
    """The detail colour layer of a character material, or None when it has none."""
    texture = values.get(DETAIL_TEXTURE)
    if not isinstance(texture, str) or not texture.strip():
        return None
    if "default_detail" in texture.lower():
        return None
    scale = _pair(values, DETAIL_SCALE, (1.0, 1.0))
    offset = _pair(values, DETAIL_OFFSET, (0.0, 0.0))
    center = _pair(values, TEXCOORD_CENTER, (0.5, 0.5))
    # Blender V-up coordinates: center V flips and the V offset flips sign.
    center_u, center_v = center[0], 1.0 - center[1]
    offset_u, offset_v = offset[0], -offset[1]
    scale_u = scale[0] if scale[0] != 0.0 else 1.0
    scale_v = scale[1] if scale[1] != 0.0 else 1.0
    location_u = center_u * (1.0 - scale_u) + offset_u
    location_v = center_v * (1.0 - scale_v) + offset_v
    try:
        blend = float(values.get(DETAIL_BLEND, 1.0))
    except (TypeError, ValueError):
        blend = 1.0
    return DetailLayer(
        texture=texture.replace("\\", "/").removesuffix("_c"),
        scale=(round(scale_u, 6), round(scale_v, 6)),
        location=(round(location_u, 6), round(location_v, 6)),
        blend=max(0.0, min(1.0, blend)),
    )
