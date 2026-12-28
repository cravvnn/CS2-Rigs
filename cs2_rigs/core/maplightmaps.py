"""Baked CS2 map lightmaps: world lighting metadata, vertex layouts and the exact mesh mask.

Pure Python: this module must never import Blender. A shipped CS2 map package holds
its baked lighting in `maps/<map>/lightmaps/irradiance.vtex_c` (an 8192 x 8192 BC6H
HDR atlas) and names it in `world.vwrld_c` under `m_worldLightingInfo`.

Two facts make the atlas usable on the map geometry already imported into Blender:

- Source2Viewer's glTF export keeps the lightmap UV set. It writes TEXCOORD sets in
  ascending semantic-index order, so the lightmap (`texcoord` semantic index 3) is
  the `k`-th UV layer, where `k` is the rank of index 3 among the model's TEXCOORD
  semantic indices. Some models also carry a fourth TEXCOORD (`VertexPaintBlendParams`),
  which is not a UV layer; it sorts after index 3 and does not move the rank.
- The last UV layer is not always the lightmap. A handful of models carry a second
  material UV and no lightmap at all. A single `-b CTRL` vertex-layout dump of the
  map's world nodes gives the exact per-model answer, so those meshes are never
  sampled at random atlas corners.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import finish

# Shared contract names used by map_build.py, maplive.py and the panel.
LIGHTMAP_GROUP_NAME = "CS2_Live_Lightmap"
LIGHTMAP_ATTR = "cs2_lightmap"  # VIEW_LAYER *and* scene property: 0 off, > 0 hybrid strength
LIGHTMAP_SKY_FILL_ATTR = "cs2_lightmap_sky_fill"  # VIEW_LAYER: sky lighting kept in hybrid (0..1)
LIGHTMAP_GAIN_ATTR = "cs2_lightmap_gain"  # VIEW_LAYER: extra emission gain (EEVEE has no bounce GI)
LIGHTMAP_EEVEE_GAIN = 1.65  # compensates for missing screen-space bounce in EEVEE hybrid
LIGHTMAP_BOUNCE_ATTR = "cs2_lightmap_bounce"  # VIEW_LAYER: diffuse bounce from lightmap (default 0)
LIGHTMAP_UV = "CS2_Lightmap"
LIGHTMAP_OBJECT_PROP = "cs2rig_has_lightmap"  # object float 1.0 = lightmapped
LIGHTMAP_RES_PROP = "cs2rig_lightmap_res"  # 4096 or 8192
LIGHTMAP_READY_PROP = "cs2rig_lightmap_ready"
LIGHTMAP_MATERIAL_PROP = "cs2rig_lightmap_material"
NOLM_MATERIAL_SUFFIX = "__nolm"
NOLM_MATERIAL_PROP = "cs2rig_nolm_material"
LIGHTMAP_SKY_BASE_NODE = "CS2 Lightmap Sky Base"
LIGHTMAP_SKY_FACTOR_NODE = "CS2 Lightmap Sky Strength"
LIGHTMAP_GROUP_VERSION = 2  # 2: directional normal shade + contact AO + calibrated strength
LIGHTMAP_GROUP_VERSION_PROP = "cs2rig_lightmap_group_version"
LIGHTMAP_CALIBRATION = 0.45  # hybrid fill calibration against the live sun key
LIGHTMAP_DIRECTIONAL_STRENGTH = 0.85  # blend of the normal-aware directional shade toward 1
LIGHTMAP_DIRECTIONAL_CLAMP = (0.40, 1.80)  # limits for one textured texel's directional shade
LIGHTMAP_AO_FACTOR = 0.40  # contact AO held back from the baked irradiance
LIGHTMAP_AO_DISTANCE = 0.6  # metres

DEFAULT_LIGHTMAP_RES = 4096
LIGHTMAP_8K_RES = 8192
LIGHTMAP_RESOLUTIONS = (DEFAULT_LIGHTMAP_RES, LIGHTMAP_8K_RES)
LIGHTMAP_IRRADIANCE = "lightmaps/irradiance.vtex"
LIGHTMAP_DIRECTIONAL = "lightmaps/directional_irradiance.vtex"
LIGHTMAP_MANIFEST_VERSION = 1

# `n0_lr0_agg_merge_foo_0_fragment1` and `..._foo.meshset_0` are fragments/meshesets
# of one exported world-node model; Blender may also append `.001` to duplicates.
_MODEL_SUFFIX = re.compile(r"(_fragment\d+|\.meshset_\d+)(?:\.\d+)?$", re.IGNORECASE)
_ENTRY_HEADER = re.compile(r"^\[\d+/\d+\]\s+(\S+)[ \t]*$", re.MULTILINE)


def resolution_from_flag(res_8k: bool) -> int:
    """The EXR size `cs2rig_lightmap_8k` asks for."""
    return LIGHTMAP_8K_RES if res_8k else DEFAULT_LIGHTMAP_RES


def object_model_name(name: str) -> str:
    """The world-node model stem an imported map mesh came from."""
    text = str(name or "").strip()
    text = _MODEL_SUFFIX.sub("", text)
    return text.lower()


@dataclass(frozen=True)
class WorldLighting:
    """The `m_worldLightingInfo` block of a map's world resource."""

    version: int = 0
    game_version: int = 0
    uv_scale: tuple[float, float] = (1.0, 1.0)
    has_lightmaps: bool = False
    sh_lightmaps: bool = False
    lightmaps: tuple[str, ...] = ()

    @property
    def irradiance_resource(self) -> str | None:
        """The irradiance texture path named by the world, or None."""
        for path in self.lightmaps:
            lowered = path.lower()
            if lowered.endswith("irradiance.vtex") or lowered.endswith("lightmaps/irradiance.vtex"):
                return path
        return None

    @property
    def directional_resource(self) -> str | None:
        """The directional-irradiance texture path named by the world, or None."""
        for path in self.lightmaps:
            lowered = path.lower()
            if lowered.endswith("directional_irradiance.vtex"):
                return path
        return None

    def as_dict(self) -> dict:
        return {
            "version": int(self.version),
            "game_version": int(self.game_version),
            "uv_scale": [float(self.uv_scale[0]), float(self.uv_scale[1])],
            "has_lightmaps": bool(self.has_lightmaps),
            "sh_lightmaps": bool(self.sh_lightmaps),
            "lightmaps": list(self.lightmaps),
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "WorldLighting":
        if not isinstance(data, dict):
            return cls()
        scale = data.get("uv_scale", (1.0, 1.0))
        try:
            uv_scale = (float(scale[0]), float(scale[1]))
        except (TypeError, ValueError, IndexError):
            uv_scale = (1.0, 1.0)
        lightmaps = tuple(str(item) for item in data.get("lightmaps") or () if str(item))
        return cls(
            version=_int(data.get("version"), 0),
            game_version=_int(data.get("game_version"), 0),
            uv_scale=uv_scale,
            has_lightmaps=bool(data.get("has_lightmaps", False)),
            sh_lightmaps=bool(data.get("sh_lightmaps", False)),
            lightmaps=lightmaps,
        )


@dataclass(frozen=True)
class LightmapManifest:
    """Everything map_build needs to add baked lightmaps to a map library."""

    map_name: str
    world: WorldLighting
    irradiance: str  # raw S2V-exported EXR file (float32, 8192 x 8192)
    models: dict[str, int] = field(default_factory=dict)  # model stem -> UV layer index, -1 = none
    res: int = DEFAULT_LIGHTMAP_RES
    directional: str = ""  # raw S2V-exported directional irradiance PNG (4096 x 4096)

    def as_dict(self) -> dict:
        return {
            "version": LIGHTMAP_MANIFEST_VERSION,
            "map": self.map_name,
            "world": self.world.as_dict(),
            "irradiance": self.irradiance,
            "directional": self.directional,
            "models": {str(key): int(value) for key, value in sorted(self.models.items())},
            "res": int(self.res),
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "LightmapManifest | None":
        if not isinstance(data, dict):
            return None
        models = {}
        for key, value in (data.get("models") or {}).items():
            try:
                models[str(key).lower()] = int(value)
            except (TypeError, ValueError):
                continue
        return cls(
            map_name=str(data.get("map") or ""),
            world=WorldLighting.from_dict(data.get("world")),
            irradiance=str(data.get("irradiance") or ""),
            models=models,
            res=_int(data.get("res"), DEFAULT_LIGHTMAP_RES),
            directional=str(data.get("directional") or ""),
        )


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _block_text(text: str, block: str = "DATA") -> str | None:
    """The KeyValues3 body of one block in Source2Viewer's dump output."""
    marker = f'--- Data for block "{block}" ---'
    body = text.partition(marker)[2] if marker in text else text
    if not body:
        return None
    body = body.split("--- Data for block", 1)[0]
    body = body.partition("-->")[2] or body
    start = body.find("{")
    return body[start:] if start >= 0 else None


def _parse_block(text: str, block: str = "DATA") -> dict | None:
    body = _block_text(text, block)
    if body is None:
        return None
    try:
        parsed = finish.parse_kv3(body)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def parse_world_lighting(text: str) -> WorldLighting | None:
    """The map's `m_worldLightingInfo`, or the builder copy when only that is present."""
    parsed = _parse_block(text, "DATA")
    if parsed is None:
        return None
    info = parsed.get("m_worldLightingInfo")
    if not isinstance(info, dict):
        builder = parsed.get("m_builderParams")
        info = builder.get("m_bakedLightingInfo") if isinstance(builder, dict) else None
    if not isinstance(info, dict):
        return None
    raw_scale = info.get("m_vLightmapUvScale")
    uv_scale = (1.0, 1.0)
    if isinstance(raw_scale, (list, tuple)) and len(raw_scale) >= 2:
        uv_scale = (_float(raw_scale[0], 1.0), _float(raw_scale[1], 1.0))
    lightmaps = []
    for item in info.get("m_lightMaps") or ():
        path = str(item or "").strip().strip('"').replace("\\", "/")
        if path.startswith("resource:"):
            path = path[len("resource:") :].strip('"')
        if path:
            lightmaps.append(path)
    return WorldLighting(
        version=_int(info.get("m_nLightmapVersionNumber"), 0),
        game_version=_int(info.get("m_nLightmapGameVersionNumber"), 0),
        uv_scale=uv_scale,
        has_lightmaps=bool(info.get("m_bHasLightmaps", False)),
        sh_lightmaps=bool(info.get("m_bSHLightmaps", False)),
        lightmaps=tuple(lightmaps),
    )


def parse_ctrl_dump(text: str) -> dict[str, tuple[int, ...]]:
    """Parse one `-e vmdl_c -b CTRL` dump into `{model_stem: texcoord semantic indices}`."""
    layouts: dict[str, set[int]] = {}
    matches = list(_ENTRY_HEADER.finditer(text))
    for index, match in enumerate(matches):
        path = match.group(1).replace("\\", "/")
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        block = _parse_block(text[match.end() : end], "CTRL")
        if block is None:
            continue
        name = path.rsplit("/", 1)[-1]
        lowered = name.lower()
        if lowered.endswith(".vmdl_c"):
            stem = name[: -len(".vmdl_c")]
        elif lowered.endswith(".vmdl"):
            stem = name[: -len(".vmdl")]
        else:
            stem = Path(name).stem
        stem = stem.lower()
        if not stem:
            continue
        indices = layouts.setdefault(stem, set())
        for mesh in block.get("embedded_meshes") or ():
            if not isinstance(mesh, dict):
                continue
            for buffer in mesh.get("m_vertexBuffers") or ():
                if not isinstance(buffer, dict):
                    continue
                for field in buffer.get("m_inputLayoutFields") or ():
                    if not isinstance(field, dict):
                        continue
                    semantic = str(field.get("m_pSemanticName") or "").strip().lower()
                    if semantic != "texcoord":
                        continue
                    try:
                        indices.add(int(field.get("m_nSemanticIndex")))
                    except (TypeError, ValueError):
                        continue
    return {stem: tuple(sorted(indices)) for stem, indices in layouts.items()}


def lightmap_uv_index(texcoords) -> int | None:
    """Which UV layer holds the lightmap for one model's TEXCOORD semantic indices.

    Source2Viewer renumbers TEXCOORD sets in ascending semantic order, so the
    lightmap is the rank of semantic index 3. Index 4 (`VertexPaintBlendParams`)
    is not a UV layer and sorts after 3, so it never changes the rank.
    """
    indices = sorted({int(value) for value in texcoords})
    if 3 not in indices:
        return None
    return indices.index(3)


def models_from_layouts(layouts: dict[str, tuple[int, ...]]) -> dict[str, int]:
    """`{model_stem: lightmap UV layer index}`, with -1 for models without a lightmap."""
    result = {}
    for stem, texcoords in layouts.items():
        index = lightmap_uv_index(texcoords)
        result[str(stem).lower()] = -1 if index is None else int(index)
    return result


def classify_mesh(object_name: str, uv_layer_count: int, models: dict[str, int]) -> tuple[str, int | None]:
    """Whether an imported mesh is lightmapped, and which UV layer to use.

    Returns `(kind, uv_index)` with kind one of `"lightmapped"`, `"unlightmapped"`,
    `"unknown"` (model not in the world's layouts) or `"mismatch"` (the model's
    layout has a lightmap UV that the imported mesh does not carry).
    """
    stem = object_model_name(object_name)
    if stem not in models:
        return "unknown", None
    rank = int(models[stem])
    if rank < 0:
        return "unlightmapped", None
    if rank >= max(0, int(uv_layer_count)):
        return "mismatch", None
    return "lightmapped", rank


def mask_stats(kinds: list[str] | dict[str, int]) -> dict[str, int]:
    """Counts by classification kind."""
    counts = {"lightmapped": 0, "unlightmapped": 0, "unknown": 0, "mismatch": 0}
    if isinstance(kinds, dict):
        for kind, count in kinds.items():
            counts[str(kind)] = int(count)
        return counts
    for kind in kinds:
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def irradiance_resource_path(map_name: str, world: WorldLighting | None = None) -> str:
    """The package path of the map's irradiance texture, without `_c`."""
    if world is not None:
        named = world.irradiance_resource
        if named:
            cleaned = named.strip().strip('"').replace("\\", "/").removesuffix("_c")
            if not cleaned.startswith("maps/"):
                cleaned = f"maps/{map_name}/lightmaps/{cleaned}"
            if cleaned:
                return cleaned
    return f"maps/{map_name}/{LIGHTMAP_IRRADIANCE}"


def directional_resource_path(map_name: str, world: WorldLighting | None = None) -> str:
    """The package path of the map's directional irradiance texture, without `_c`."""
    if world is not None:
        named = world.directional_resource
        if named:
            cleaned = named.strip().strip('"').replace("\\", "/").removesuffix("_c")
            if not cleaned.startswith("maps/"):
                cleaned = f"maps/{map_name}/lightmaps/{cleaned}"
            if cleaned:
                return cleaned
    return f"maps/{map_name}/{LIGHTMAP_DIRECTIONAL}"


def irradiance_image_name(map_name: str) -> str:
    """Blender image name of a map's packed irradiance atlas."""
    return f"CS2 Lightmap {map_name} irradiance"


def directional_image_name(map_name: str) -> str:
    """Blender image name of a map's packed directional irradiance atlas."""
    return f"CS2 Lightmap {map_name} directional"


def extract(
    converter,
    map_package: Path,
    map_name: str,
    out_dir: Path,
    res: int = DEFAULT_LIGHTMAP_RES,
    res_8k: bool | None = None,
) -> LightmapManifest | None:
    """Read a map's lighting metadata, layout mask and irradiance EXR.

    Returns None when the map has no baked lightmaps or the package does not
    hold them (backdrop/custom maps), so callers can keep building normally.
    The raw EXR is exported under `out_dir`; map_build re-encodes and packs it.
    """
    from .converter import ConverterError

    if res_8k is not None:
        res = resolution_from_flag(bool(res_8k))
    package = Path(map_package)
    out_dir = Path(out_dir)
    world: WorldLighting | None = None
    try:
        text = converter.dump_block(package, f"maps/{map_name}/world.vwrld_c", "DATA")
        world = parse_world_lighting(text)
    except Exception:
        world = None
    if world is not None and not world.has_lightmaps:
        return None
    if world is not None and world.lightmaps and world.irradiance_resource is None:
        return None
    try:
        ctrl_text = converter.dump_folder_block(package, f"maps/{map_name}/worldnodes/", "vmdl_c", "CTRL")
    except Exception:
        return None
    layouts = parse_ctrl_dump(ctrl_text)
    if not layouts:
        return None
    models = models_from_layouts(layouts)
    resource = irradiance_resource_path(map_name, world)
    compiled = resource if resource.endswith("_c") else resource + "_c"
    try:
        exported = converter.export_texture(package, compiled, out_dir, suffix=".exr")
    except ConverterError:
        return None
    except Exception:
        return None
    if exported is None or not Path(exported).is_file():
        return None
    try:
        size = Path(exported).stat().st_size
    except OSError:
        return None
    if size <= 0:
        return None
    directional = ""
    if world is not None and world.directional_resource:
        resource = directional_resource_path(map_name, world)
        compiled = resource if resource.endswith("_c") else resource + "_c"
        try:
            exported_directional = converter.export_texture(package, compiled, out_dir, suffix=".png")
        except Exception:
            exported_directional = None
        if exported_directional is not None:
            path = Path(exported_directional)
            try:
                if path.is_file() and path.stat().st_size > 0:
                    directional = str(path)
            except OSError:
                directional = ""
    return LightmapManifest(
        map_name=str(map_name),
        world=world if world is not None else WorldLighting(),
        irradiance=str(exported),
        models=models,
        res=_valid_res(res),
        directional=directional,
    )


def _valid_res(res) -> int:
    value = _int(res, DEFAULT_LIGHTMAP_RES)
    return value if value in LIGHTMAP_RESOLUTIONS else DEFAULT_LIGHTMAP_RES
