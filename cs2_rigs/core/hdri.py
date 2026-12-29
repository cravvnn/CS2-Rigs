"""The game's own sky HDRIs, curated direct EXRs, and custom environment maps. No Blender imports here.

A map build already carries its sky: `core.maplights.material_sky` names the
texture a sky material samples, and Source2Viewer writes it as a 2:1
equirectangular `.exr`. This module does the same for every sky in the game,
curated inspect/interior equirectangular textures in `pak01_dir.vpk`, optional
map-VPK skies, and user-supplied `.exr`/`.hdr` files.

Only the material and its texture are read, which takes about a second the
first time. The result is kept under `cache.version_dir / "hdri" / <key>/` and
reused from there without the converter.
"""

from __future__ import annotations

import json
import math
import re
import struct
from dataclasses import asdict, dataclass
from pathlib import Path

from . import maplights

CATALOGUE_VERSION = 3  # 3: categories, curated direct EXRs, and optional map-VPK skies
EXTRACT_VERSION = 2
SKYBOX_FOLDER = "materials/skybox"
SKYBOX_EXTENSION = "vmat_c"
CATALOGUE_NAME = "catalog.json"
MANIFEST_NAME = "sky.json"
EXR_MAGIC = 0x01312F76  # OpenEXR's 0x76 0x2f 0x31 0x01, read as a little-endian int

HDRI_CATEGORIES: tuple[str, ...] = (
    "all",
    "inspect",
    "competitive",
    "interior",
    "sunset",
    "overcast",
    "night",
    "custom",
)

HDRI_CATEGORY_LABELS: dict[str, str] = {
    "all": "All HDRIs",
    "inspect": "CS2 Inspect",
    "competitive": "Competitive Maps",
    "interior": "Interiors",
    "sunset": "Sunset & Golden",
    "overcast": "Overcast & Cloudy",
    "night": "Night",
    "custom": "Custom HDRIs",
}

BACKGROUND_MODES: tuple[str, ...] = ("hdri", "blurred", "solid", "transparent")

BACKGROUND_MODE_LABELS: dict[str, str] = {
    "hdri": "HDRI",
    "blurred": "Blurred HDRI",
    "solid": "Solid Color",
    "transparent": "Transparent (PNG)",
}

DEFAULT_TEMPERATURE = 6500.0
MIN_TEMPERATURE = 2500.0
MAX_TEMPERATURE = 12000.0
CUSTOM_HDRI_EXTENSIONS: tuple[str, ...] = (".exr", ".hdr")

# Skies shipped in `materials/skybox`, with the clean name each one deserves and
# the playable map whose `env_sky` names it. The map column was read from each
# map's entity lump on CS2 1.42.0.1: de_train's sky is `sky_overcast_01` and
# de_ancient's is `sky_hr_aztec_02_lighting`, while `sky_de_train03` belongs to
# de_overpass_vanity. The order is the order the panel lists them in.
SKY_NAMES: tuple[tuple[str, str, str, str], ...] = (
    ("dust2", "Dust II", "materials/skybox/sky_de_dust2.vmat", "de_dust2"),
    ("mirage", "Mirage", "materials/skybox/sky_de_mirage.vmat", "de_mirage"),
    ("inferno", "Inferno", "materials/skybox/test/s2_de_inferno_sky01.vmat", "de_inferno"),
    ("nuke", "Nuke", "materials/skybox/sky_de_nuke.vmat", "de_nuke"),
    ("overpass", "Overpass", "materials/skybox/sky_de_overpass_01.vmat", "de_overpass"),
    ("train", "Train", "materials/skybox/sky_overcast_01.vmat", "de_train"),
    ("ancient", "Ancient", "materials/skybox/sky_hr_aztec_02_lighting.vmat", "de_ancient"),
    ("anubis", "Anubis", "materials/skybox/sky_de_annubis.vmat", "de_anubis"),
    ("vertigo", "Vertigo", "materials/skybox/sky_de_vertigo.vmat", "de_vertigo"),
    ("italy", "Italy", "materials/skybox/cs_italy_s2_skybox_2_lighting.vmat", "cs_italy"),
    ("office", "Office", "materials/skybox/cs_office_45_0.vmat", "cs_office"),
    ("baggage", "Baggage", "materials/skybox/sky_ar_baggage_01.vmat", "ar_baggage"),
    ("cobblestone", "Cobblestone", "materials/skybox/sky_cbble_sunset.vmat", "de_cbble"),
    ("rain_night", "Rain Night", "materials/skybox/sky_rain_night_01.vmat", ""),
    ("aztec", "Aztec", "materials/skybox/sky_hr_aztec_02.vmat", ""),
    ("train_alt", "Train (Alt)", "materials/skybox/sky_de_train03.vmat", ""),
    ("ancient_vanity", "Ancient (Vanity)", "materials/skybox/sky_hr_aztec_02_v1.vmat", ""),
    ("italy_plain", "Italy (Plain)", "materials/skybox/cs_italy_s2_skybox_2.vmat", ""),
    ("rush", "Rush", "materials/skybox/rush_cloudy_01a.vmat", "rush_001"),
    ("convoy", "Convoy", "materials/skybox/convoy_sky.vmat", ""),
)

# Map-specific skies that live outside `materials/skybox`: de_cache names one,
# but its entity lump keeps `env_sky` in a child lump, so the map itself builds
# without a real sky. Cache's is too good to leave out.
MAP_SKY_NAMES: tuple[tuple[str, str, str, str], ...] = (
    ("cache", "Cache", "materials/de_cache/sky/de_cache_sky_001.vmat", "de_cache"),
)

# Clean category assignment for all 21 named material skies.
SKY_CATEGORIES: dict[str, str] = {
    "dust2": "competitive",
    "mirage": "competitive",
    "inferno": "competitive",
    "nuke": "competitive",
    "overpass": "competitive",
    "ancient": "competitive",
    "anubis": "competitive",
    "vertigo": "competitive",
    "office": "competitive",
    "baggage": "competitive",
    "cache": "competitive",
    "cobblestone": "sunset",
    "italy": "sunset",
    "italy_plain": "sunset",
    "train": "overcast",
    "train_alt": "overcast",
    "aztec": "overcast",
    "ancient_vanity": "overcast",
    "rush": "overcast",
    "convoy": "overcast",
    "rain_night": "night",
}

# Verified 2:1 equirectangular EXRs directly inside `pak01_dir.vpk` (key, label, vtex_c path, category, exposure_bias).
DIRECT_HDRIS: tuple[tuple[str, str, str, str, float], ...] = (
    ("inspect_agents", "CS2 Agent Inspect", "materials/fx/inspect_agents_custom_cubemap.vtex_c", "inspect", 0.0),
    (
        "nuke_softbox",
        "Nuke Studio Softbox",
        "materials/editor/toolscene_lighting_de_nuke_2_cubemap_exr_3c72288c.vtex_c",
        "inspect",
        0.0,
    ),
    (
        "dust2_site_a",
        "Dust II Bombsite A",
        "materials/editor/toolscene_lighting_de_dust_cubemap_exr_edd5c040.vtex_c",
        "inspect",
        0.0,
    ),
    (
        "nuke_site_a",
        "Nuke A-Site Interior",
        "materials/editor/toolscene_lighting_de_nuke_cubemap_exr_a88ebb49.vtex_c",
        "interior",
        0.0,
    ),
    (
        "cbble_warm_hall",
        "Cobblestone Warm Hall",
        "materials/cubemaps/cbble_warm_interior_1_exr_fda50cdf.vtex_c",
        "interior",
        0.0,
    ),
    (
        "cbble_armory",
        "Cobblestone Armory",
        "materials/cubemaps/cbble_warm_interior_3_exr_2faffb82.vtex_c",
        "interior",
        0.0,
    ),
    (
        "cbble_night",
        "Cobblestone Winter Night",
        "materials/cubemaps/cbble_night_exterior_exr_7101898c.vtex_c",
        "night",
        0.0,
    ),
    (
        "overpass_courtyard",
        "Overpass Courtyard",
        "materials/cubemaps/cubemap_exterior_01_exr_d8730545.vtex_c",
        "competitive",
        0.0,
    ),
    (
        "golden_sunset",
        "Golden Field Sunset",
        "materials/skybox/tests/src/lightingtest_sky_sunset_light_exr_f7b19a45.vtex_c",
        "sunset",
        0.0,
    ),
)

# Optional skies stored inside individual map VPKs (key, label, material, map, category, relative package path).
MAP_VPK_SKIES: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("pool_day", "Pool Day", "materials/skybox/poolday_skybox.vmat", "ar_pool_day", "competitive", "maps/ar_pool_day.vpk"),
)

# Materials in the skybox folder that are not a sky a scene can be lit by.
NOT_A_SKY: dict[str, str] = {
    "materials/skybox/sky_black.vmat": "a flat black sky",
    "materials/skybox/overpass_airplane_001.vmat": "an airplane prop",
    "materials/skybox/hr_dust_ground_sand_skybox.vmat": "a ground sand texture",
    "materials/skybox/sky_de_dust2vmat.vmat": "a leftover that samples Mirage's texture",
    "materials/skybox/cs_italy_s2_skybox_2_fog.vmat": "Italy's fog layer only",
    "materials/skybox/light_test_sky_default.vmat": "a lighting test sky",
    "materials/skybox/light_test_sky_sunset_light.vmat": "a lighting test sky",
    "materials/skybox/sky_csgo_cloudy01.vmat": "a cube map, which cannot be written as an equirectangular EXR",
    "materials/skybox/sky_cs15_daylight01_hdr.vmat": "a cube map, which cannot be written as an equirectangular EXR",
}
NOT_A_SKY_PREFIXES = ("materials/skybox/skymodel_",)  # reference sky models, not skies
# Map-specific skies live outside the skybox folder; they are worth listing anyway.
EXTRA_MATERIALS = frozenset(path for _key, _label, path, _map in MAP_SKY_NAMES)

DEFAULT_ROTATION = maplights.SKY_BASE_ROTATION  # Mapping Z degrees that lines the image up with Source
ACRONYMS = ("hdr", "hdri", "exr", "cs", "csgo", "cs2", "s2", "ii")
_HDR_RES_RE = re.compile(r"([+-][XY])\s+(\d+)\s+([+-][XY])\s+(\d+)")


class SkyError(RuntimeError):
    """A sky that cannot be turned into an equirectangular HDRI."""


@dataclass(frozen=True)
class Skybox:
    """One sky or HDRI environment, before anything is extracted."""

    key: str  # "dust2", used for the cache folder and the panel
    label: str  # "Dust II"
    material: str = ""  # "materials/skybox/sky_de_dust2.vmat"; empty for direct vtex / custom file
    map: str = ""  # the playable map whose env_sky names it, if any
    category: str = "competitive"
    source_kind: str = "material"  # "material" | "texture" | "file"
    texture: str = ""  # direct .vtex_c path when source_kind == "texture"
    package: str = ""  # optional relative VPK path e.g. "maps/ar_pool_day.vpk"
    file_path: str = ""  # local disk path when source_kind == "file"


@dataclass(frozen=True)
class Sky:
    """An extracted sky or custom HDRI, ready to become a Blender World."""

    key: str
    label: str
    material: str
    texture: str  # the compiled .vtex the material samples (empty for custom files)
    file: str  # the equirectangular .exr or .hdr on disk
    width: int
    height: int
    exposure_bias: float  # g_flBrightnessExposureBias
    strength: float  # Background node strength at zero offset
    rotation: float  # Mapping node Z rotation in degrees at zero offset
    map: str = ""
    category: str = "competitive"
    source_kind: str = "material"

    @property
    def is_equirectangular(self) -> bool:
        return self.height > 0 and self.width == self.height * 2


def _infer_category(key: str) -> str:
    lower = key.lower()
    if "night" in lower:
        return "night"
    if "sunset" in lower or "golden" in lower or "dusk" in lower:
        return "sunset"
    if "overcast" in lower or "cloud" in lower:
        return "overcast"
    return "competitive"


def _has_map_vpk(maps_dir: Path | None, rel_package: str) -> bool:
    if maps_dir is None:
        return False
    base = Path(maps_dir)
    if (base / rel_package).is_file():
        return True
    return (base / Path(rel_package).name).is_file()


def catalogue(paths, *, maps_dir: Path | None = None) -> list[Skybox]:
    """Every sky and curated direct HDRI among the given package paths, named and in panel order.

    `paths` are package paths such as 'materials/skybox/sky_de_dust2.vmat_c' or
    curated direct '.vtex_c' HDRI paths; anything outside a skybox folder or
    named as not-a-sky is ignored. When `maps_dir` contains optional map VPKs
    (such as `ar_pool_day.vpk`), their curated skies are included too.
    """
    known = {material: (key, label, game_map) for key, label, material, game_map in SKY_NAMES + MAP_SKY_NAMES}
    direct_by_path: dict[str, tuple[str, str, str, str, float]] = {}
    for entry in DIRECT_HDRIS:
        tex_norm = entry[2].replace("\\", "/").strip()
        direct_by_path[tex_norm] = entry
        direct_by_path[tex_norm.removesuffix("_c")] = entry

    order_keys = (
        [entry[0] for entry in SKY_NAMES + MAP_SKY_NAMES]
        + [entry[0] for entry in MAP_VPK_SKIES]
        + [entry[0] for entry in DIRECT_HDRIS]
    )
    order = {key: index for index, key in enumerate(order_keys)}

    found_materials: dict[str, Skybox] = {}
    found_direct: dict[str, Skybox] = {}
    for raw in paths:
        cleaned = str(raw).replace("\\", "/").strip()
        direct = direct_by_path.get(cleaned)
        if direct is not None:
            d_key, d_label, d_tex, d_cat, _d_bias = direct
            if d_key not in found_direct:
                found_direct[d_key] = Skybox(
                    key=d_key,
                    label=d_label,
                    material="",
                    map="",
                    category=d_cat,
                    source_kind="texture",
                    texture=d_tex,
                )
            continue

        material = normalize_material(cleaned)
        if material in found_materials or not _is_sky_material(material):
            continue
        named = known.get(material)
        if named is not None:
            key, label, game_map = named
            category = SKY_CATEGORIES.get(key, _infer_category(key))
        else:
            key, label, game_map = _invent_name(material)
            category = _infer_category(key)
        found_materials[material] = Skybox(
            key=key,
            label=label,
            material=material,
            map=game_map,
            category=category,
            source_kind="material",
        )

    found_map_vpks: list[Skybox] = []
    for m_key, m_label, m_mat, m_map, m_cat, m_pkg in MAP_VPK_SKIES:
        if m_mat in found_materials:
            continue
        if _has_map_vpk(maps_dir, m_pkg):
            found_map_vpks.append(
                Skybox(
                    key=m_key,
                    label=m_label,
                    material=m_mat,
                    map=m_map,
                    category=m_cat,
                    source_kind="material",
                    package=m_pkg,
                )
            )

    all_found = list(found_materials.values()) + found_map_vpks + list(found_direct.values())
    ordered = sorted(all_found, key=lambda sky: (order.get(sky.key, len(order)), sky.label))
    skies: list[Skybox] = []
    used: set[str] = set()
    for sky in ordered:
        key = sky.key
        index = 2
        while key in used:
            key = f"{sky.key}_{index}"
            index += 1
        used.add(key)
        if key == sky.key:
            skies.append(sky)
        else:
            skies.append(
                Skybox(
                    key=key,
                    label=sky.label,
                    material=sky.material,
                    map=sky.map,
                    category=sky.category,
                    source_kind=sky.source_kind,
                    texture=sky.texture,
                    package=sky.package,
                    file_path=sky.file_path,
                )
            )
    return skies


def catalogue_from_package(
    converter,
    package: Path,
    entries=None,
    *,
    maps_dir: Path | None = None,
) -> list[Skybox]:
    """Discover the game's skies and curated direct HDRIs from the main package, without extracting any.

    When `entries` is omitted, lists all `materials/` entries from `package` so
    both skybox `.vmat_c` materials and curated direct `.vtex_c` HDRIs are
    discovered. Map-specific skies outside `materials/skybox` are added by name,
    and optional map-VPK skies are included when their VPK exists under
    `maps_dir` (or `<package.parent>/maps`).
    """
    pkg = Path(package)
    listing = entries() if callable(entries) else entries
    if listing is None:
        listing = converter.list_package(pkg, "materials")
    paths = [entry.path for entry in listing]
    paths += [material + "_c" for material in sorted(EXTRA_MATERIALS)]

    effective_maps = maps_dir
    if effective_maps is None:
        candidate = pkg.parent / "maps"
        if candidate.is_dir():
            effective_maps = candidate
    return catalogue(paths, maps_dir=effective_maps)


def available(
    folder: Path,
    converter,
    package: Path,
    entries=None,
    *,
    maps_dir: Path | None = None,
) -> list[Skybox]:
    """The sky catalogue, read from `folder` when it was built before."""
    folder = Path(folder)
    stored = _read_catalogue(folder)
    if stored is not None:
        return stored
    skies = catalogue_from_package(converter, package, entries=entries, maps_dir=maps_dir)
    _write_catalogue(folder, skies)
    return skies


def custom_hdri_key(path: Path | str) -> str:
    """Deterministic catalogue/thumbnail key for a custom local .exr/.hdr file."""
    slug = re.sub(r"[^a-z0-9]+", "_", Path(path).stem.lower()).strip("_") or "hdri"
    return f"custom_{slug}"


def scan_custom_hdris(folder: Path | None) -> list[Skybox]:
    """Scan a user folder for custom `.exr` and `.hdr` environment maps."""
    if folder is None:
        return []
    root = Path(folder)
    if not root.is_dir():
        return []
    try:
        children = sorted(root.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        return []

    skies: list[Skybox] = []
    used: set[str] = set()
    for path in children:
        if not path.is_file() or path.suffix.lower() not in CUSTOM_HDRI_EXTENSIONS:
            continue
        words = [word for word in re.split(r"[^0-9A-Za-z]+", path.stem) if word]
        label = " ".join(_pretty(word) for word in words) or path.stem
        base_key = custom_hdri_key(path)
        key = base_key
        index = 2
        while key in used:
            key = f"{base_key}_{index}"
            index += 1
        used.add(key)
        skies.append(
            Skybox(
                key=key,
                label=label,
                material="",
                map="",
                category="custom",
                source_kind="file",
                file_path=str(path.resolve()),
            )
        )
    return skies


def _resolve_source_package(package: Path, skybox: Skybox, game_csgo_dir: Path | None) -> Path:
    if not skybox.package:
        return Path(package)
    if game_csgo_dir is not None:
        return Path(game_csgo_dir) / skybox.package
    return Path(package).parent / skybox.package


def _direct_exposure_bias(skybox: Skybox) -> float:
    for key, _label, tex_path, _cat, bias in DIRECT_HDRIS:
        if key == skybox.key or tex_path == skybox.texture:
            return bias
    return 0.0


def extract(
    converter,
    package: Path,
    skybox: Skybox,
    folder: Path,
    *,
    game_csgo_dir: Path | None = None,
) -> Sky:
    """Export this sky's texture to `folder` and describe it for a Blender World.

    Supports all three `source_kind`s:
    - `"file"`: reads a user `.exr`/`.hdr` directly from disk without caching `sky.json`.
    - `"texture"`: exports a direct `.vtex_c` equirectangular EXR from the VPK and caches `sky.json`.
    - `"material"`: dumps the `.vmat_c`, resolves `g_tSkyTexture`, exports its EXR, and caches `sky.json`.
    """
    if skybox.source_kind == "file":
        if not skybox.file_path:
            raise SkyError(f"Custom HDRI '{skybox.label}' has no file path.")
        path = Path(skybox.file_path)
        if not path.is_file():
            raise SkyError(f"Custom HDRI file not found: {path}")
        size = image_size(path)
        if size is None or size[0] <= 0 or size[1] <= 0:
            raise SkyError(f"Custom HDRI '{path.name}' is not a readable EXR or HDR image.")
        width, height = size
        return Sky(
            key=skybox.key,
            label=skybox.label,
            material="",
            texture="",
            file=str(path),
            width=width,
            height=height,
            exposure_bias=0.0,
            strength=1.0,
            rotation=0.0,
            map="",
            category=skybox.category or "custom",
            source_kind="file",
        )

    folder = Path(folder)
    cached = _read_sky(folder, skybox)
    if cached is not None:
        return cached

    src_pkg = _resolve_source_package(Path(package), skybox, game_csgo_dir)

    if skybox.source_kind == "texture":
        if not skybox.texture:
            raise SkyError(f"The game's {skybox.label} HDRI has no texture path.")
        exposure_bias = _direct_exposure_bias(skybox)
        path = _flatten(folder, converter.export_texture(src_pkg, skybox.texture, folder, suffix=".exr"))
        width, height = exr_size(path) or (0, 0)
        if height <= 0 or width != height * 2:
            raise SkyError(
                f"The game's {skybox.label} HDRI is {width} by {height}, which is not a 2:1 equirectangular image."
            )
        sky = Sky(
            key=skybox.key,
            label=skybox.label,
            material="",
            texture=skybox.texture,
            file=str(path),
            width=width,
            height=height,
            exposure_bias=exposure_bias,
            strength=default_strength(exposure_bias),
            rotation=DEFAULT_ROTATION,
            map=skybox.map,
            category=skybox.category,
            source_kind="texture",
        )
        _write_sky(folder, sky)
        return sky

    dump = converter.dump(src_pkg, skybox.material + "_c")
    found = maplights.material_sky(dump)
    if found is None:
        raise SkyError(f"The game's {skybox.label} sky has no equirectangular texture.")
    texture, exposure_bias = found
    path = _flatten(folder, converter.export_texture(src_pkg, texture, folder, suffix=".exr"))
    width, height = exr_size(path) or (0, 0)
    if height <= 0 or width != height * 2:
        raise SkyError(
            f"The game's {skybox.label} sky is {width} by {height}, which is not a 2:1 equirectangular image."
        )
    sky = Sky(
        key=skybox.key,
        label=skybox.label,
        material=skybox.material,
        texture=texture,
        file=str(path),
        width=width,
        height=height,
        exposure_bias=exposure_bias,
        strength=default_strength(exposure_bias),
        rotation=DEFAULT_ROTATION,
        map=skybox.map,
        category=skybox.category,
        source_kind="material",
    )
    _write_sky(folder, sky)
    return sky


def default_strength(exposure_bias: float) -> float:
    """The Background strength the material itself asks for, before any user offset."""
    return float(2.0 ** exposure_bias)


def _srgb_to_linear(channel: float) -> float:
    c = max(0.0, min(1.0, channel))
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def _kelvin_linear_rgb(kelvin: float) -> tuple[float, float, float]:
    """Approximate blackbody linear RGB for a color temperature in Kelvin (Tanner Helland curve)."""
    t = kelvin / 100.0
    if t <= 66.0:
        r = 1.0
        g = max(0.0, min(1.0, (99.4708025861 * math.log(max(t, 1.0)) - 161.1195681661) / 255.0))
        if t <= 19.0:
            b = 0.0
        else:
            b = max(0.0, min(1.0, (138.5177312231 * math.log(t - 10.0) - 305.0447927307) / 255.0))
    else:
        r = max(0.0, min(1.0, (329.698727446 * ((t - 60.0) ** -0.1332047592)) / 255.0))
        g = max(0.0, min(1.0, (288.1221695283 * ((t - 60.0) ** -0.0755148492)) / 255.0))
        b = 1.0
    return (_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b))


_REF_6500_LINEAR = _kelvin_linear_rgb(DEFAULT_TEMPERATURE)


def temperature_tint(kelvin: float) -> tuple[float, float, float]:
    """Linear RGB white-balance multiplier normalized to (1.0, 1.0, 1.0) at 6500K.

    Values below 6500K warm the environment (higher red, lower blue); values
    above 6500K cool it (higher blue, lower red). Luminance-normalized so
    shifting temperature preserves overall scene exposure.
    """
    try:
        k = float(kelvin)
    except (TypeError, ValueError):
        return (1.0, 1.0, 1.0)
    if not math.isfinite(k):
        return (1.0, 1.0, 1.0)
    k = max(MIN_TEMPERATURE, min(MAX_TEMPERATURE, k))
    if abs(k - DEFAULT_TEMPERATURE) < 1e-6:
        return (1.0, 1.0, 1.0)
    lr, lg, lb = _kelvin_linear_rgb(k)
    rr, rg, rb = _REF_6500_LINEAR
    r = lr / rr if rr > 1e-6 else 1.0
    g = lg / rg if rg > 1e-6 else 1.0
    b = lb / rb if rb > 1e-6 else 1.0
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    if lum > 1e-6:
        r /= lum
        g /= lum
        b /= lum
    return (r, g, b)


def _flatten(folder: Path, exported: Path) -> Path:
    """Keep the EXR directly in the sky's folder, not in the texture's package folders."""
    target = Path(folder) / Path(exported).name
    if Path(exported) == target:
        return target
    try:
        Path(exported).replace(target)
    except OSError:
        return Path(exported)
    return target


def normalize_material(path: str) -> str:
    """A package path as a material path: forward slashes, no compiled suffix."""
    text = str(path).replace("\\", "/").strip()
    return text.removesuffix("_c")


def exr_size(path: Path) -> tuple[int, int] | None:
    """The pixel size in an OpenEXR header, or None when the file is not an EXR."""
    try:
        with open(path, "rb") as handle:
            data = bytearray(handle.read(16384))
            if len(data) < 8 or struct.unpack_from("<I", data, 0)[0] != EXR_MAGIC:
                return None

            def ensure(needed: int) -> bool:
                if len(data) >= needed:
                    return True
                extra = handle.read(max(16384, needed - len(data)))
                if not extra:
                    return False
                data.extend(extra)
                return len(data) >= needed

            def find_zero(start: int) -> int:
                while True:
                    pos = data.find(b"\0", start)
                    if pos >= 0:
                        return pos
                    extra = handle.read(16384)
                    if not extra:
                        return -1
                    start = len(data)
                    data.extend(extra)

            position = 8  # the magic and the version flags
            while True:
                end = find_zero(position)
                if end < 0:
                    return None
                name = data[position:end].decode("latin-1")
                position = end + 1
                if not name:
                    return None
                end = find_zero(position)
                if end < 0:
                    return None
                kind = data[position:end].decode("latin-1")
                position = end + 1
                if not ensure(position + 4):
                    return None
                size = struct.unpack_from("<i", data, position)[0]
                position += 4
                if size < 0:
                    return None
                if name == "dataWindow" and kind == "box2i" and size == 16:
                    if not ensure(position + 16):
                        return None
                    x_min, y_min, x_max, y_max = struct.unpack_from("<4i", data, position)
                    return x_max - x_min + 1, y_max - y_min + 1
                position += size
                if not ensure(position):
                    return None
    except OSError:
        return None


def hdr_size(path: Path) -> tuple[int, int] | None:
    """The pixel size in a Radiance `.hdr` (RGBE) header, or None when invalid."""
    try:
        with open(path, "rb") as handle:
            chunk = handle.read(65536)
    except OSError:
        return None
    if not chunk.startswith((b"#?RADIANCE", b"#?RGBE")):
        return None
    # Header ends with an empty line (\n\n or \r\n\r\n), followed by the resolution line.
    lines = chunk.splitlines()
    empty_idx = -1
    for idx, raw in enumerate(lines):
        if raw.strip() == b"":
            empty_idx = idx
            break
    if empty_idx < 0 or empty_idx + 1 >= len(lines):
        return None
    res_line = lines[empty_idx + 1].decode("latin-1", errors="ignore").strip()
    match = _HDR_RES_RE.fullmatch(res_line)
    if match is None:
        return None
    axis1, val1, axis2, val2 = match.group(1), int(match.group(2)), match.group(3), int(match.group(4))
    if axis1.endswith("Y") and axis2.endswith("X"):
        width, height = val2, val1
    elif axis1.endswith("X") and axis2.endswith("Y"):
        width, height = val1, val2
    else:
        return None
    if width <= 0 or height <= 0:
        return None
    return (width, height)


def image_size(path: Path) -> tuple[int, int] | None:
    """The pixel size of an OpenEXR or Radiance HDR file, or None when unreadable."""
    size = exr_size(path)
    if size is not None:
        return size
    return hdr_size(path)


def label_for_map(name: str) -> str:
    """A playable map's clean name, or the map's own name when it has none."""
    for candidate in (name, name.removesuffix("_vanity")):
        for _key, label, _material, game_map in SKY_NAMES + MAP_SKY_NAMES:
            if game_map and game_map == candidate:
                return label
        for _key, label, _material, game_map, _cat, _pkg in MAP_VPK_SKIES:
            if game_map and game_map == candidate:
                return label
    return name


def key_for_material(material: str) -> str:
    """The catalogue key for a material path, so a map's sky world can point the dropdown at it."""
    wanted = normalize_material(material)
    for key, _label, path, _map in SKY_NAMES + MAP_SKY_NAMES:
        if path == wanted:
            return key
    for key, _label, path, _map, _cat, _pkg in MAP_VPK_SKIES:
        if path == wanted:
            return key
    return ""


def _is_sky_material(material: str) -> bool:
    if not material.endswith(".vmat"):
        return False
    if material in EXTRA_MATERIALS:
        return True
    if material in NOT_A_SKY or material.startswith(NOT_A_SKY_PREFIXES):
        return False
    return material.startswith(SKYBOX_FOLDER + "/")


def _invent_name(material: str) -> tuple[str, str, str]:
    """A clean key and label for a sky the table does not know yet."""
    stem = material.rsplit("/", 1)[-1].removesuffix(".vmat")
    words = [word for word in re.split(r"[^0-9A-Za-z]+", stem) if word]
    words = [word for word in words if word.lower() not in ("sky", "skybox", "vmat", "exr")]
    label = " ".join(_pretty(word) for word in words) or "Sky"
    key = re.sub(r"[^a-z0-9]+", "_", "_".join(words).lower()).strip("_") or "sky"
    return key, label, ""


def _pretty(word: str) -> str:
    if word.lower() in ACRONYMS:
        return word.upper()
    return word[:1].upper() + word[1:]


def _catalogue_file(folder: Path) -> Path:
    return Path(folder) / CATALOGUE_NAME


def _read_catalogue(folder: Path) -> list[Skybox] | None:
    try:
        data = json.loads(_catalogue_file(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != CATALOGUE_VERSION:
        return None
    skies = []
    for item in data.get("skies") or ():
        try:
            skies.append(Skybox(**item))
        except (TypeError, KeyError):
            return None
    return skies or None


def _write_catalogue(folder: Path, skies: list[Skybox]) -> None:
    payload = {"version": CATALOGUE_VERSION, "skies": [asdict(sky) for sky in skies]}
    try:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        _catalogue_file(folder).write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    except OSError:
        pass  # the catalogue is rebuilt next time; extracting still works


def _read_sky(folder: Path, skybox: Skybox) -> Sky | None:
    try:
        data = json.loads((Path(folder) / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != EXTRACT_VERSION:
        return None
    sky = data.get("sky")
    if not isinstance(sky, dict) or sky.get("key") != skybox.key:
        return None
    if sky.get("source_kind", "material") != skybox.source_kind:
        return None
    if skybox.source_kind == "material" and sky.get("material") != skybox.material:
        return None
    if skybox.source_kind == "texture" and sky.get("texture") != skybox.texture:
        return None
    if not Path(str(sky.get("file", ""))).is_file():
        return None
    try:
        return Sky(**sky)
    except TypeError:
        return None


def _write_sky(folder: Path, sky: Sky) -> None:
    payload = {"version": EXTRACT_VERSION, "sky": asdict(sky)}
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        (Path(folder) / MANIFEST_NAME).write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    except OSError:
        pass
