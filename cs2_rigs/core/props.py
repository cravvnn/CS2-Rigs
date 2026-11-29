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

from . import proc
from .converter import Converter, PackageEntry

CATALOGUE_VERSION = 1

PROP_ROLE = "prop"  # the value of core.targets.ROLE_PROP on every imported prop object
PROP_KEY_PROP = "cs2rig_prop_key"
PROP_STATE_PROP = "cs2rig_prop"
PROP_ROOT_PROP = "cs2rig_prop_root"
PROP_LED_PROP = "cs2rig_prop_led"

KIND_C4 = "c4"
KIND_GRENADE = "grenade"
KIND_EQUIPMENT = "equipment"
KIND_CHICKEN = "chicken"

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
    PropSpec("taser", "Zeus x27", KIND_EQUIPMENT, ("weapon_pist_taser",), ("weapons/models/taser",)),
    PropSpec("chicken", "Chicken", KIND_CHICKEN, ("chicken",), ("models/chicken",)),
)

PROP_KEYS = tuple(spec.key for spec in PROP_SPECS)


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


def to_json(props: list[Prop]) -> list[dict]:
    return [asdict(prop) for prop in props]


def from_json(rows: list[dict]) -> list[Prop]:
    return [Prop(key=str(row["key"]), label=str(row["label"]), kind=str(row["kind"]), model=str(row["model"])) for row in rows]


def load_or_build_props(
    converter: Converter,
    package: Path,
    cache_file: Path,
    entries=None,
) -> list[Prop]:
    """The prop list from cache_file, or built from the package listing and cached."""
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("version") == CATALOGUE_VERSION:
            return from_json(data["props"])
    except (OSError, ValueError, KeyError, TypeError):
        pass

    listing = entries() if callable(entries) else entries
    if listing is None:
        listing = converter.list_package(package)
    props = resolve_props(listing)

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = proc.temp_name(cache_file)
    tmp.write_text(json.dumps({"version": CATALOGUE_VERSION, "props": to_json(props)}), encoding="utf-8")
    proc.replace_file(tmp, cache_file)
    return props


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


def c4_led_pixels(text: str | int, width: int = C4_LED_WIDTH, height: int = C4_LED_HEIGHT) -> list[float]:
    """The LED image as Blender wants it: RGBA floats, bottom row first.

    Each lit dot of the 5x7 glyphs becomes a square block of red, with a dim
    neighbour around it so the digits pick up a little bloom in a render.
    """
    width = max(8, int(width))
    height = max(8, int(height))
    pixels = list(C4_LED_OFF) * (width * height)
    rows = c4_led_rows(text)
    columns = len(rows[0]) if rows else 0
    if not columns:
        return pixels

    # Fill as much of the panel as the glyphs allow, keeping the digits' shape.
    dot = max(1, int(height * 0.86) // 7)
    widest = max(1, int(width * 0.92) // columns)
    dot = max(1, min(dot, widest))
    glyph_width = columns * dot
    glyph_height = 7 * dot
    left = (width - glyph_width) // 2
    bottom = (height - glyph_height) // 2

    def put(x: int, y: int) -> None:
        if 0 <= x < width and 0 <= y < height:
            index = (y * width + x) * 4
            pixels[index:index + 4] = list(C4_LED_COLOR)

    for row_index, line in enumerate(rows):
        for column_index, bit in enumerate(line):
            if bit != "1":
                continue
            base_x = left + column_index * dot
            base_y = bottom + (6 - row_index) * dot
            for y in range(base_y, base_y + dot):
                for x in range(base_x, base_x + dot):
                    put(x, y)
            # A dim ring gives the LED a little spill, as a real display has.
            for y in range(base_y - 1, base_y + dot + 1):
                for x in range(base_x - 1, base_x + dot + 1):
                    if not (0 <= x < width and 0 <= y < height):
                        continue
                    if base_x <= x < base_x + dot and base_y <= y < base_y + dot:
                        continue
                    index = (y * width + x) * 4
                    if pixels[index] < C4_LED_GLOW[0]:
                        pixels[index:index + 4] = list(C4_LED_GLOW)
    return pixels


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
