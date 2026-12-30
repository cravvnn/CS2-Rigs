"""Resolve the game install, converter and cache from the add-on preferences."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import bpy

from .core import attachments as attachments_mod
from .core import catalog as catalog_mod
from .core import clipdata
from .core import combat_vfx as combat_vfx_mod
from .core import converter as converter_mod
from .core import download
from .core import finish as finish_mod
from .core import glb as glb_mod
from .core import gloves as gloves_mod
from .core import hdri as hdri_core
from .core import loadouts as loadouts_mod
from .core import log as log_mod
from .core import patches as patches_mod
from .core import proc as proc_mod
from .core import propbrowse as propbrowse_mod
from .core import skins as skins_mod
from .core import stickers as stickers_mod
from .core import studio as studio_core
from .core import viewmodel as viewmodel_mod
from .core.cache import Cache, default_cache_root
from .core.converter import CLI_NAME, Converter, exported_path, find_cli
from .core.steam import GameInstall, find_install

ENV_GAME = "CS2RIG_GAME_DIR"
ENV_CACHE = "CS2RIG_CACHE_DIR"
ENV_HDRI = "CS2RIG_HDRI_DIR"
WEAPON_RIG_CLIP = "dropped"  # any clip will do: a weapon exported without one has no skeleton

# Set by tests to keep their studio presets out of the user's real file.
STUDIO_PRESET_PATH: Path | None = None

_studio_preset_cache_key: tuple[str, int, int] | None = None
_studio_preset_cache_path: str = ""
_studio_preset_cache_at: float = 0.0
_studio_preset_cache_data: dict[str, studio_core.StudioPreset] = {}
_studio_preset_cache_names: list[str] = []
_STUDIO_PRESET_TTL = 0.5


class _CachedStudioPresetStore(studio_core.StudioPresetStore):
    """StudioPresetStore with TTL + (path, mtime_ns, size) caching so UI redraws do zero I/O."""

    def _stat_key(self) -> tuple[str, int, int]:
        try:
            st = self.path.stat()
            return (str(self.path), st.st_mtime_ns, st.st_size)
        except OSError:
            return (str(self.path), -1, -1)

    def _ensure_cache(self) -> None:
        global _studio_preset_cache_key, _studio_preset_cache_path, _studio_preset_cache_at
        global _studio_preset_cache_data, _studio_preset_cache_names
        now = time.monotonic()
        path_str = str(self.path)
        if (
            _studio_preset_cache_key is not None
            and _studio_preset_cache_path == path_str
            and (now - _studio_preset_cache_at) < _STUDIO_PRESET_TTL
        ):
            return
        key = self._stat_key()
        _studio_preset_cache_path = path_str
        _studio_preset_cache_at = now
        if key == _studio_preset_cache_key:
            return
        data = super().load()
        _studio_preset_cache_key = key
        _studio_preset_cache_data = data
        _studio_preset_cache_names = sorted(data, key=str.casefold)

    def load(self) -> dict[str, studio_core.StudioPreset]:
        self._ensure_cache()
        return dict(_studio_preset_cache_data)

    def names(self) -> list[str]:
        self._ensure_cache()
        return list(_studio_preset_cache_names)

    def get(self, name: str) -> studio_core.StudioPreset | None:
        self._ensure_cache()
        return _studio_preset_cache_data.get(name)

    def save(self, preset: studio_core.StudioPreset) -> None:
        global _studio_preset_cache_key, _studio_preset_cache_at
        super().save(preset)
        _studio_preset_cache_key = None
        _studio_preset_cache_at = 0.0

    def delete(self, name: str) -> bool:
        global _studio_preset_cache_key, _studio_preset_cache_at
        deleted = super().delete(name)
        _studio_preset_cache_key = None
        _studio_preset_cache_at = 0.0
        return deleted


class SetupError(RuntimeError):
    pass


class ConverterMissing(SetupError):
    pass


@dataclass
class Session:
    install: GameInstall
    converter: Converter
    cache: Cache
    _catalog: dict | None = None
    _skins: list | None = None
    _stickers: list | None = None
    _charms: list | None = None
    _patches: list | None = None
    _finishes: dict | None = None
    _materials: dict = field(default_factory=dict)
    _material_texts: dict = field(default_factory=dict)
    _sticker_markup: dict = field(default_factory=dict)
    _attachments: dict = field(default_factory=dict)
    _defindexes: object | None = None
    _clip_info: dict = field(default_factory=dict)
    _census: dict | None = None
    _census_loaded: bool = False
    _listing: list | None = None
    _items_game: dict | None = None
    _english: dict[str, str] | None = None
    _weapons_cache: list | None = None
    _agents_cache: list | None = None
    _weapon_by_key: dict | None = None
    _agent_by_key: dict | None = None
    _kit_by_name: dict | None = None
    _kit_by_id: dict | None = None
    _sticker_by_id: dict | None = None
    _sticker_by_name: dict | None = None
    _sticker_by_material: dict | None = None
    _charm_by_id: dict | None = None
    _charm_by_name: dict | None = None
    _patch_by_name: dict | None = None
    _cs2_hdris: list | None = None
    _custom_hdris_cache: tuple[str, int, list] | None = None
    _vfx_profiles: dict[str, combat_vfx_mod.WeaponVfxProfile] | None = None
    _world_props: list[propbrowse_mod.WorldProp] | None = None
    _vfx_tex_paths: dict[tuple[str, int], Path] = field(default_factory=dict)
    _vfx_shell_paths: dict[str, Path] = field(default_factory=dict)

    def entries(self) -> list:
        """The package's file listing, read once and shared by the lists that need it."""
        if self._listing is None:
            self._listing = self.converter.list_package(self.install.main_package)
        return self._listing

    def _get_items_game(self) -> dict:
        if self._items_game is None:
            with tempfile.TemporaryDirectory() as work_dir:
                text = self.converter.read_text(self.install.main_package, skins_mod.ITEMS_GAME, Path(work_dir))
            self._items_game = skins_mod.parse_keyvalues(text)
        return self._items_game

    def _get_english(self) -> dict[str, str]:
        if self._english is None:
            self._english = skins_mod.read_english(self.converter, self.install.main_package)
        return self._english

    def _done_with_listing(self) -> None:
        if (
            self._catalog is not None
            and self._skins is not None
            and self._stickers is not None
            and self._charms is not None
            and self._patches is not None
        ):
            self._listing = None  # the lists are built; the listing is large
            self._items_game = None
            self._english = None

    def catalog(self) -> dict:
        if self._catalog is None:
            self._catalog = catalog_mod.load_or_build_catalog(
                self.converter,
                self.install.main_package,
                self.cache.catalog_file,
                self.entries,
                english=self._get_english,
            )
            self._done_with_listing()
        return self._catalog

    def skins(self) -> list[skins_mod.PaintKit]:
        """Every weapon, knife and glove finish in the game."""
        if self._skins is None:
            self._skins = skins_mod.load_or_build_catalogue(
                self.converter,
                self.install.main_package,
                self.cache.skins_file,
                self.entries,
                items_game=self._get_items_game,
                english=self._get_english,
            )
            self._done_with_listing()
        return self._skins

    def stickers(self) -> list[stickers_mod.StickerKit]:
        """Every weapon sticker in the game, excluding graffiti and agent patches."""
        if self._stickers is None:
            self._stickers = stickers_mod.load_or_build_catalogue(
                self.converter,
                self.install.main_package,
                self.cache.stickers_file,
                self.entries,
                items_game=self._get_items_game,
                english=self._get_english,
            )
            self._done_with_listing()
        return self._stickers

    def charms(self) -> list[attachments_mod.Charm]:
        """Every CS2 charm, including the highlight reels that reuse a base model."""
        if self._charms is None:
            self._charms = attachments_mod.load_or_build_catalogue(
                self.converter,
                self.install.main_package,
                self.cache.charms_file,
                items_game=self._get_items_game,
                english=self._get_english,
            )
            self._done_with_listing()
        return self._charms

    def patches(self) -> list[patches_mod.PatchKit]:
        """Every CS2 agent patch the game can put on an outfit."""
        if self._patches is None:
            self._patches = patches_mod.load_or_build_catalogue(
                self.converter,
                self.install.main_package,
                self.cache.patches_file,
                self.entries,
                items_game=self._get_items_game,
                english=self._get_english,
            )
            self._done_with_listing()
        return self._patches

    def defindexes(self) -> loadouts_mod.DefindexTable:
        """The item defindex table !gen codes use, read from items_game.txt and cached."""
        if self._defindexes is None:
            self._defindexes = loadouts_mod.load_or_build_defindexes(
                self.converter,
                self.install.main_package,
                self.cache.defindexes_file,
                items_game=self._get_items_game,
            )
            self._done_with_listing()
        return self._defindexes

    def weapons_list(self) -> list[catalog_mod.Weapon]:
        if self._weapons_cache is None:
            self._weapons_cache = catalog_mod.catalog_weapons(self.catalog())
        return self._weapons_cache

    def agents_list(self) -> list[catalog_mod.Agent]:
        if self._agents_cache is None:
            self._agents_cache = catalog_mod.catalog_agents(self.catalog())
        return self._agents_cache

    def weapon_by_key(self, key: str) -> catalog_mod.Weapon | None:
        if self._weapon_by_key is None:
            self._weapon_by_key = {w.key: w for w in self.weapons_list()}
        return self._weapon_by_key.get(key)

    def agent_by_key(self, key: str) -> catalog_mod.Agent | None:
        if self._agent_by_key is None:
            self._agent_by_key = {a.key: a for a in self.agents_list()}
        return self._agent_by_key.get(key)

    def kit_by_name(self, name: str) -> skins_mod.PaintKit | None:
        if self._kit_by_name is None:
            self._kit_by_name = {kit.name: kit for kit in self.skins()}
        return self._kit_by_name.get(name)

    def kit_by_id(self, kit_id: int) -> skins_mod.PaintKit | None:
        if self._kit_by_id is None:
            self._kit_by_id = {kit.id: kit for kit in self.skins()}
        return self._kit_by_id.get(int(kit_id))

    def sticker_by_id(self, sticker_id: int) -> stickers_mod.StickerKit | None:
        if self._sticker_by_id is None:
            self._sticker_by_id = {kit.id: kit for kit in self.stickers()}
        return self._sticker_by_id.get(int(sticker_id))

    def sticker_by_name(self, name: str) -> stickers_mod.StickerKit | None:
        if self._sticker_by_name is None:
            self._sticker_by_name = {kit.name: kit for kit in self.stickers()}
        return self._sticker_by_name.get(name)

    def sticker_by_material(self, material: str) -> stickers_mod.StickerKit | None:
        if self._sticker_by_material is None:
            self._sticker_by_material = {kit.material: kit for kit in self.stickers()}
        return self._sticker_by_material.get(material)

    def charm_by_id(self, charm_id: int) -> attachments_mod.Charm | None:
        if self._charm_by_id is None:
            self._charm_by_id = {charm.id: charm for charm in self.charms()}
        return self._charm_by_id.get(int(charm_id))

    def charm_by_name(self, name: str) -> attachments_mod.Charm | None:
        if self._charm_by_name is None:
            self._charm_by_name = {charm.name: charm for charm in self.charms()}
        return self._charm_by_name.get(name)

    def patch_by_name(self, name: str) -> patches_mod.PatchKit | None:
        if self._patch_by_name is None:
            self._patch_by_name = {patch.name: patch for patch in self.patches()}
        return self._patch_by_name.get(name)

    def model_attachments(self, model_path: str) -> dict[str, attachments_mod.AttachmentPoint]:
        """A weapon's or agent's own attachment points, read once per model and cached on disk."""
        path = model_path.replace("\\", "/")
        if not path.endswith("_c"):
            path += "_c"
        if path not in self._attachments:
            self._attachments[path] = attachments_mod.load_or_build_model_attachments(
                self.converter, self.install.main_package, self.cache.attachments_dir, path
            )
        return self._attachments[path]

    def sticker_markup(self, model_path: str) -> dict[str, list[stickers_mod.StickerSlotDefault]]:
        """Parsed StickerMarkup slot metadata for one weapon model, cached on disk."""
        path = model_path.replace("\\", "/")
        if not path.endswith("_c"):
            path += "_c"
        if path not in self._sticker_markup:
            cached = stickers_mod.read_markup_cache(self.cache.sticker_markup_dir, path)
            if cached is None:
                try:
                    dump = self.converter.dump_block(self.install.main_package, path, "DATA")
                    cached = stickers_mod.parse_sticker_markup(dump)
                except RuntimeError:
                    cached = {}
                try:
                    stickers_mod.store_markup_cache(self.cache.sticker_markup_dir, path, cached)
                except OSError:
                    pass
            self._sticker_markup[path] = cached
        return self._sticker_markup[path]

    def finishes(self) -> dict:
        """Every finish's materials and recipes. Reading them takes a while the first time."""
        if self._finishes is None:
            self._finishes = finish_mod.load_or_build_library(self.converter, self.install.main_package, self.cache.finishes_file)
        return self._finishes

    def has_lists(self) -> bool:
        """True when the game files were read before, so the lists load without the converter."""
        stored = (
            (self.cache.catalog_file, catalog_mod.CATALOG_VERSION),
            (self.cache.skins_file, skins_mod.CATALOGUE_VERSION),
            (self.cache.stickers_file, stickers_mod.CATALOGUE_VERSION),
            (self.cache.charms_file, attachments_mod.CATALOGUE_VERSION),
            (self.cache.patches_file, patches_mod.CATALOGUE_VERSION),
            (self.cache.finishes_file, finish_mod.LIBRARY_VERSION),
        )
        return all(_stored_version(path) == version for path, version in stored)

    def can_apply(self, kit: skins_mod.PaintKit) -> bool:
        if gloves_mod.is_glove_kit(kit):
            return gloves_mod.recipe_for(kit, self.finishes()["recipes"]) is not None
        return finish_mod.recipe_path(kit.name, kit.fields.get("composite_material_path", "")) in self.finishes()["recipes"]

    def material(self, path: str) -> dict:
        """The values of one material in the game package, by name."""
        path = path.replace("\\", "/").removesuffix("_c")
        if path not in self._materials:
            values = finish_mod.read_material(self.cache.materials_dir, path)
            if values is None:
                dump = finish_mod.split_dump(self.converter.dump(self.install.main_package, path + "_c"))
                if path not in dump:
                    raise SetupError(f"The material '{path}' is not in the game files.")
                values = finish_mod.material_values(dump[path])
                try:
                    finish_mod.store_material(self.cache.materials_dir, path, values)
                except OSError:
                    pass  # the cache only makes later sessions faster
            self._materials[path] = values
        return self._materials[path]

    def material_text(self, material_path: str) -> str:
        """The decompiled text of one material (for DynamicParams expressions), cached in memory and on disk."""
        path = material_path.replace("\\", "/").removesuffix("_c")
        if path not in self._material_texts:
            out_dir = self.cache.version_dir / "material_text"
            try:
                decompiled = self.converter.decompile_file(self.install.main_package, path + "_c", out_dir)
                text = decompiled.read_text(encoding="utf-8-sig", errors="replace")
            except (RuntimeError, OSError):
                text = ""
            self._material_texts[path] = text
        return self._material_texts[path]

    def finish_values(self, kit: skins_mod.PaintKit, body_material: str, seed: int, wear: float) -> dict:
        """The shader values for a finish on the weapon body that uses `body_material`."""
        target = self.material(body_material)
        inputs = target.get("composite_inputs")
        if not inputs:
            raise SetupError("This weapon cannot take a finish: its material names no paint inputs.")
        recipe = finish_mod.recipe_path(kit.name, kit.fields.get("composite_material_path", ""))
        try:
            return finish_mod.resolve(self.finishes(), recipe, self.material(inputs), target, seed, wear)
        except KeyError as exc:
            raise SetupError(f"{kit.label} cannot be shown yet: {exc}") from exc

    def glove_values(self, kit: skins_mod.PaintKit, left: bool, seed: int, wear: float) -> dict:
        """The shader values for a glove finish on the left or the right glove."""
        recipe = gloves_mod.recipe_for(kit, self.finishes()["recipes"])
        if recipe is None:
            raise SetupError(f"{gloves_mod.label(kit)} cannot be shown yet: the game has no recipe for it.")
        try:
            values = finish_mod.resolve(self.finishes(), recipe, {}, {}, seed, wear, gloves_mod.attributes(left))
        except KeyError as exc:
            raise SetupError(f"{gloves_mod.label(kit)} cannot be shown yet: {exc}") from exc
        # Cloth and anisotropy live on the textile material each layer is made of.
        return gloves_mod.apply_layer_materials(values, self.finishes()["materials"])

    def texture(self, path: str, raw: bool = False) -> Path:
        """Convert one texture named by a material (a '.vtex' path); returns the image file."""
        path = path.replace("\\", "/").removesuffix("_c") + "_c"
        suffix = ".exr" if "_pfm_" in path.rsplit("/", 1)[-1] else ".png"
        return self.converter.export_texture(self.install.main_package, path, self.cache.texture_dir(path, raw=raw), suffix, raw=raw)

    def textures_batch(self, paths: list[str] | tuple[str, ...], raw: bool = False) -> dict[str, Path]:
        """Convert multiple textures in batched converter runs; returns {original_path: image_file}."""
        unique = list(dict.fromkeys(str(p) for p in paths))
        if not unique:
            return {}
        norm_map = {orig: orig.replace("\\", "/").removesuffix("_c") + "_c" for orig in unique}
        exported = self.converter.export_textures_batch(
            self.install.main_package,
            list(dict.fromkeys(norm_map.values())),
            lambda p: self.cache.texture_dir(p, raw=raw),
            lambda p: ".exr" if "_pfm_" in p.rsplit("/", 1)[-1] else ".png",
            raw=raw,
        )
        return {orig: exported[norm] for orig, norm in norm_map.items()}

    def agent(self, key: str) -> catalog_mod.Agent:
        agent = self.agent_by_key(key)
        if agent is None:
            raise SetupError(f"Agent '{key}' is not in the installed game.")
        return agent

    def export_model(self, model_path: str, out_dir: Path, clips: list[str], materials: bool) -> Path:
        """Convert a model from the main game package, or reuse the cached result."""
        return self.converter.export_model(self.install.main_package, model_path, out_dir, clips, materials)

    def clip_info(self, clip: str) -> dict:
        """What a clip is: its skeleton, length, and whether it is additive.

        Read from the clip census when one has been built, otherwise from the clip itself.
        """
        if clip not in self._clip_info:
            if not self._census_loaded:
                self._census = clipdata.load_census(self.cache.clip_census_file())
                self._census_loaded = True
            if self._census and clip in self._census["clips"]:
                self._clip_info[clip] = self._census["clips"][clip]
            else:
                lines = self.converter.stream(["-i", str(self.install.main_package), "-f", clip + ".vnmclip_c", "-b", "DATA"], timeout=300)
                found = dict(clipdata.parse_clip_dump(lines))
                if clip not in found:
                    raise SetupError(f"The clip '{catalog_mod.clip_label(clip)}' is not in the game files.")
                self._clip_info[clip] = found[clip]
        return self._clip_info[clip]

    def clip_census(self, progress=None) -> dict:
        """Facts about every clip in the game. Reading them takes about half a minute the first time."""
        census = clipdata.load_or_build_census(
            self.converter, self.install.main_package, self.catalog().get("clips", []), self.cache.clip_census_file(), progress
        )
        self._census = census
        self._census_loaded = True
        self._clip_info.update(census["clips"])
        return census

    def rig_export(self, agent: catalog_mod.Agent) -> Path:
        """The agent's skeleton only, which clips are put onto before Blender imports them.

        Made by stripping the model this agent was imported from, so a clip needs
        no converter run; a model that was never imported is exported once first.
        """
        out_dir = self.cache.clip_dir(agent.key, "rig")
        target = out_dir / "skeleton.glb"
        model = exported_path(self.cache.model_dir(agent.key), agent.model_path)
        if model.is_file():
            return glb_mod.strip_to_skeleton(model, target)
        rig = self.export_model(agent.model_path, out_dir, [catalog_mod.BASE_CLIP], materials=False)
        return glb_mod.strip_to_skeleton(rig, target)

    def weapon_rig_export(self, weapon: catalog_mod.Weapon) -> Path:
        """The weapon's skeleton only, which clips' weapon tracks are put onto."""
        out_dir = self.cache.clip_dir(f"weapon/{weapon.key}", "rig")
        target = out_dir / "skeleton.glb"
        model = exported_path(self.cache.model_dir(f"weapon/{weapon.key}"), weapon.model_path)
        if model.is_file():
            return glb_mod.strip_to_skeleton(model, target)
        rig = self.export_model(weapon.model_path, out_dir, [WEAPON_RIG_CLIP], materials=False)
        return glb_mod.strip_to_skeleton(rig, target)

    def fp_model_export(self) -> Path:
        """Convert the shared first-person arms model, or reuse the cached result."""
        return self.export_model(
            viewmodel_mod.WEAPON_ARMS_MODEL,
            self.cache.model_dir("viewmodel/arms"),
            [viewmodel_mod.WEAPON_ARMS_BASE_CLIP],
            materials=True,
        )

    def fp_rig_export(self) -> Path:
        """The first-person arms skeleton only, which viewmodel clips are put onto."""
        out_dir = self.cache.clip_dir("viewmodel/arms", "rig")
        target = out_dir / "skeleton.glb"
        model = exported_path(self.cache.model_dir("viewmodel/arms"), viewmodel_mod.WEAPON_ARMS_MODEL)
        if model.is_file():
            return glb_mod.strip_to_skeleton(model, target)
        rig = self.export_model(
            viewmodel_mod.WEAPON_ARMS_MODEL,
            out_dir,
            [viewmodel_mod.WEAPON_ARMS_BASE_CLIP],
            materials=False,
        )
        return glb_mod.strip_to_skeleton(rig, target)

    def export_clip(self, clip: str) -> tuple[Path, bool]:
        """Convert one clip on its own skeleton. Returns the file and whether it was composed
        over the bind pose (an additive clip the game has no full version of)."""
        source, compose = clipdata.source_clip(self.clip_info(clip))
        path = self.converter.export_clip(self.install.main_package, source or clip, self.cache.clip_export_dir(clip), compose)
        return path, compose

    def hdris(self) -> list[hdri_core.Skybox]:
        """CS2 skies, curated direct EXRs, optional map-VPK skies, and mtime-cached custom HDRIs."""
        if self._cs2_hdris is None:
            self._cs2_hdris = hdri_core.available(
                self.cache.hdri_dir,
                self.converter,
                self.install.main_package,
                entries=self.entries,
                maps_dir=self.install.maps_dir,
            )
        folder = custom_hdri_dir()
        try:
            mtime = folder.stat().st_mtime_ns if folder.is_dir() else -1
        except OSError:
            mtime = -1
        folder_key = str(folder)
        if self._custom_hdris_cache is None or self._custom_hdris_cache[0] != folder_key or self._custom_hdris_cache[1] != mtime:
            self._custom_hdris_cache = (folder_key, mtime, hdri_core.scan_custom_hdris(folder))
        custom = self._custom_hdris_cache[2]
        if not custom:
            return list(self._cs2_hdris)
        return list(self._cs2_hdris) + list(custom)

    def extract_hdri(self, skybox: hdri_core.Skybox) -> hdri_core.Sky:
        """Extract/validate an HDRI and generate its cached 256x128 preview thumbnail."""
        from . import hdri as hdri_rt

        sky = hdri_core.extract(
            self.converter,
            Path(self.install.main_package),
            skybox,
            self.cache.hdri_dir / skybox.key,
            game_csgo_dir=self.install.content_dir,
        )
        hdri_rt.ensure_thumbnail(
            Path(sky.file),
            self.cache.hdri_thumb_dir / f"{sky.key}.png",
        )
        return sky

    def studio_presets(self) -> _CachedStudioPresetStore:
        """Cached store for user-saved Studio & HDRI presets."""
        return studio_presets_store(self.cache.studio_presets_file)

    def vfx_profiles(self) -> dict[str, combat_vfx_mod.WeaponVfxProfile]:
        """Every CS2 firearm's combat VFX profile, parsed once from weapons.vdata_c and cached."""
        if self._vfx_profiles is None:
            self._vfx_profiles = combat_vfx_mod.load_or_build_catalogue(
                self.converter,
                self.install.main_package,
                self.cache.combat_vfx_file,
                items_game=self._get_items_game,
            )
        return self._vfx_profiles

    def world_props(self) -> list[propbrowse_mod.WorldProp]:
        """Every CS2 world prop from pak01_dir.vpk and maps/*.vpk, cached on disk and in memory."""
        if self._world_props is None:
            self._world_props = propbrowse_mod.load_or_build_catalogue(
                self.install.main_package,
                self.install.maps_dir,
                self.cache.world_props_file,
            )
        return self._world_props

    def vfx_profile(self, weapon_key: str) -> combat_vfx_mod.WeaponVfxProfile:
        """Combat VFX profile for `weapon_key`, falling back cleanly for unknown keys."""
        key = weapon_key.strip().lower()
        found = self.vfx_profiles().get(key)
        if found is not None:
            return found
        return combat_vfx_mod.fallback_profile(key)

    def vfx_texture(self, vtex_path: str, frame: int = 0) -> Path:
        """Export a CS2 combat VFX `.vtex_c` once (single PNG or `.mks` sequence) and return the PNG path."""
        norm = vtex_path.replace("\\", "/").removesuffix("_c") + "_c"
        cache_key = (norm, int(frame))
        cached = self._vfx_tex_paths.get(cache_key)
        if cached is not None and cached.is_file():
            return cached
        digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]
        out_dir = self.cache.vfx_dir / "textures" / digest
        existing = combat_vfx_mod.pick_exported_texture(out_dir, norm, frame=frame)
        if existing is not None:
            self._vfx_tex_paths[cache_key] = existing
            return existing
        staging = out_dir.parent / proc_mod.staging_name(converter_mod.STAGING_PREFIX)
        try:
            out_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.rmtree(staging, ignore_errors=True)
            staging.mkdir()
            self.converter._run(
                ["-i", str(self.install.main_package), "-o", str(staging), "-d", "-f", norm],
                timeout=converter_mod.EXPORT_TIMEOUT,
            )
            staged = combat_vfx_mod.pick_exported_texture(staging, norm, frame=frame)
            if staged is None:
                raise SetupError(f"The converter finished but did not export VFX texture '{norm}'.")
            try:
                staging.replace(out_dir)
            except OSError:
                if combat_vfx_mod.pick_exported_texture(out_dir, norm, frame=frame) is None:
                    shutil.copytree(staging, out_dir, dirs_exist_ok=True)
        except OSError as exc:
            raise SetupError(f"Could not store VFX texture '{norm}': {exc}") from exc
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        resolved = combat_vfx_mod.pick_exported_texture(out_dir, norm, frame=frame)
        if resolved is None:
            raise SetupError(f"VFX texture '{norm}' was not found after export.")
        self._vfx_tex_paths[cache_key] = resolved
        return resolved

    def ensure_vfx_textures_batch(self, vtex_paths: list[str] | tuple[str, ...]) -> dict[str, Path]:
        """Export multiple CS2 VFX `.vtex_c` textures in one multi-threaded CLI batch (including `.mks` sequences)."""
        unique = list(dict.fromkeys(str(p) for p in vtex_paths if p))
        if not unique:
            return {}
        results: dict[str, Path] = {}
        missing: list[tuple[str, str, Path]] = []
        seen_norms: set[str] = set()
        norm_by_orig: dict[str, str] = {}

        for orig in unique:
            norm = orig.replace("\\", "/").removesuffix("_c") + "_c"
            norm_by_orig[orig] = norm
            cached = self._vfx_tex_paths.get((norm, 0))
            if cached is not None and cached.is_file():
                results[orig] = cached
                continue
            digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]
            out_dir = self.cache.vfx_dir / "textures" / digest
            existing = combat_vfx_mod.pick_exported_texture(out_dir, norm, frame=0)
            if existing is not None:
                self._vfx_tex_paths[(norm, 0)] = existing
                results[orig] = existing
                continue
            if norm not in seen_norms:
                seen_norms.add(norm)
                missing.append((orig, norm, out_dir))

        if missing:
            n_threads = min(8, os.cpu_count() or 4)
            chunks: list[list[tuple[str, str, Path]]] = []
            current: list[tuple[str, str, Path]] = []
            current_len = 0
            for item in missing:
                item_len = len(item[1]) + (1 if current else 0)
                if current and current_len + item_len > 4000:
                    chunks.append(current)
                    current = [item]
                    current_len = len(item[1])
                else:
                    current.append(item)
                    current_len += item_len
            if current:
                chunks.append(current)

            tex_root = self.cache.vfx_dir / "textures"
            tex_root.mkdir(parents=True, exist_ok=True)
            for chunk in chunks:
                staging = tex_root / proc_mod.staging_name(converter_mod.STAGING_PREFIX)
                try:
                    shutil.rmtree(staging, ignore_errors=True)
                    staging.mkdir()
                    self.converter._run(
                        [
                            "-i",
                            str(self.install.main_package),
                            "-o",
                            str(staging),
                            "-d",
                            "-f",
                            ",".join(item[1] for item in chunk),
                            "--threads",
                            str(n_threads),
                        ],
                        timeout=converter_mod.EXPORT_TIMEOUT,
                    )
                    for orig, norm, out_dir in chunk:
                        base_rel = Path(norm.removesuffix("_c"))
                        staged_parent = staging / base_rel.parent
                        if not staged_parent.is_dir():
                            continue
                        stem_low = base_rel.stem.lower()
                        prefix_seq = f"{stem_low}_seq"
                        prefix_f = f"{stem_low}_f"
                        matched = [
                            p
                            for p in staged_parent.iterdir()
                            if p.is_file()
                            and p.suffix.lower() == ".png"
                            and (
                                p.stem.lower() == stem_low
                                or p.stem.lower().startswith(prefix_seq)
                                or p.stem.lower().startswith(prefix_f)
                            )
                        ]
                        if not matched:
                            continue
                        target_parent = out_dir / base_rel.parent
                        target_parent.mkdir(parents=True, exist_ok=True)
                        for src_file in matched:
                            dst_file = target_parent / src_file.name
                            tmp_file = proc_mod.temp_name(dst_file)
                            try:
                                shutil.copy2(src_file, tmp_file)
                                proc_mod.replace_file(tmp_file, dst_file)
                            except OSError:
                                tmp_file.unlink(missing_ok=True)
                        resolved = combat_vfx_mod.pick_exported_texture(out_dir, norm, frame=0)
                        if resolved is not None:
                            self._vfx_tex_paths[(norm, 0)] = resolved
                except Exception:
                    pass
                finally:
                    shutil.rmtree(staging, ignore_errors=True)

        # Populate results for all requested paths, falling back cleanly per-path if any missed the batch.
        for orig in unique:
            if orig in results:
                continue
            norm = norm_by_orig[orig]
            cached = self._vfx_tex_paths.get((norm, 0))
            if cached is not None and cached.is_file():
                results[orig] = cached
                continue
            try:
                results[orig] = self.vfx_texture(orig, frame=0)
            except Exception:
                continue
        return results

    def vfx_shell_glb(self, model_path: str) -> Path:
        """Export a CS2 3D shell casing `.vmdl_c` once into the VFX shell cache and return its `.glb` path."""
        norm = model_path.replace("\\", "/")
        compiled = norm if norm.endswith("_c") else norm + "_c"
        cached = self._vfx_shell_paths.get(compiled)
        if cached is not None and cached.is_file():
            return cached
        stem = Path(compiled.removesuffix("_c")).stem
        out_dir = self.cache.vfx_dir / "shells" / stem
        result = self.converter.export(self.install.main_package, compiled, out_dir, clips=(), materials=True)
        self._vfx_shell_paths[compiled] = result
        return result

    def ensure_vfx_shells_batch(self, model_paths: list[str] | tuple[str, ...]) -> dict[str, Path]:
        """Export multiple CS2 3D shell casing `.vmdl_c` models in one multi-threaded GLB CLI run."""
        unique = list(dict.fromkeys(str(p) for p in model_paths if p))
        if not unique:
            return {}
        results: dict[str, Path] = {}
        missing: list[tuple[str, str, Path, Path]] = []
        seen_compiled: set[str] = set()
        compiled_by_orig: dict[str, str] = {}

        for orig in unique:
            norm = orig.replace("\\", "/")
            compiled = norm if norm.endswith("_c") else norm + "_c"
            compiled_by_orig[orig] = compiled
            cached = self._vfx_shell_paths.get(compiled)
            if cached is not None and cached.is_file():
                results[orig] = cached
                continue
            stem = Path(compiled.removesuffix("_c")).stem
            out_dir = self.cache.vfx_dir / "shells" / stem
            target = exported_path(out_dir, compiled, ".glb")
            if target.is_file():
                self._vfx_shell_paths[compiled] = target
                results[orig] = target
                continue
            if compiled not in seen_compiled:
                seen_compiled.add(compiled)
                missing.append((orig, compiled, out_dir, target))

        if len(missing) == 1:
            orig, compiled, _out_dir, _target = missing[0]
            try:
                results[orig] = self.vfx_shell_glb(orig)
            except Exception:
                pass
        elif len(missing) > 1:
            n_threads = min(8, os.cpu_count() or 4)
            chunks: list[list[tuple[str, str, Path, Path]]] = []
            current: list[tuple[str, str, Path, Path]] = []
            current_len = 0
            for item in missing:
                item_len = len(item[1]) + (1 if current else 0)
                if current and current_len + item_len > 4000:
                    chunks.append(current)
                    current = [item]
                    current_len = len(item[1])
                else:
                    current.append(item)
                    current_len += item_len
            if current:
                chunks.append(current)

            shells_root = self.cache.vfx_dir / "shells"
            shells_root.mkdir(parents=True, exist_ok=True)
            for chunk in chunks:
                staging = shells_root / proc_mod.staging_name(converter_mod.STAGING_PREFIX)
                try:
                    shutil.rmtree(staging, ignore_errors=True)
                    staging.mkdir()
                    self.converter._run(
                        [
                            "-i",
                            str(self.install.main_package),
                            "-o",
                            str(staging),
                            "-d",
                            "-f",
                            ",".join(item[1] for item in chunk),
                            "--threads",
                            str(n_threads),
                            "--gltf_export_format",
                            "glb",
                            "--gltf_export_materials",
                            "--gltf_textures_adapt",
                        ],
                        timeout=converter_mod.EXPORT_TIMEOUT,
                    )
                    for orig, compiled, _out_dir, target in chunk:
                        staged = exported_path(staging, compiled, ".glb")
                        if not staged.is_file():
                            continue
                        target.parent.mkdir(parents=True, exist_ok=True)
                        tmp_file = proc_mod.temp_name(target)
                        try:
                            shutil.copy2(staged, tmp_file)
                            proc_mod.replace_file(tmp_file, target)
                            self._vfx_shell_paths[compiled] = target
                        except OSError:
                            tmp_file.unlink(missing_ok=True)
                except Exception:
                    pass
                finally:
                    shutil.rmtree(staging, ignore_errors=True)

        for orig in unique:
            if orig in results:
                continue
            compiled = compiled_by_orig[orig]
            cached = self._vfx_shell_paths.get(compiled)
            if cached is not None and cached.is_file():
                results[orig] = cached
                continue
            try:
                results[orig] = self.vfx_shell_glb(orig)
            except Exception:
                continue
        return results


def _stored_version(path: Path) -> int | None:
    """The version a cached list was written with, read from the start of the file."""
    try:
        with open(path, encoding="utf-8") as handle:
            match = re.match(r'\{"version":\s*(\d+)', handle.read(64))
    except OSError:
        return None
    return int(match.group(1)) if match else None


_session: Session | None = None
_session_fallback_version: str = ""
_problem_cache: tuple[float, tuple[str, str]] | None = None
_PROBLEM_CACHE_TTL = 1.0
_dl_lock = threading.Lock()
_dl_status: str = "idle"  # idle, downloading, pending_switch, failed
_dl_downloaded: int = 0
_dl_total: int | None = None
_dl_error: str = ""
_dl_thread: threading.Thread | None = None
_dl_timer_registered: bool = False
_dl_can_switch: Callable[[], bool] | None = None
_dl_on_ready: Callable[[], None] | None = None
_dl_updating_existing: bool = False


def _preferences():
    addon = bpy.context.preferences.addons.get(__package__)
    return addon.preferences if addon else None


def _setting(name: str, env: str) -> str:
    prefs = _preferences()
    value = getattr(prefs, name, "") if prefs else ""
    return bpy.path.abspath(value) if value else os.environ.get(env, "")


def reset() -> None:
    global _session, _session_fallback_version, _problem_cache, _dl_status, _dl_error
    _session = None
    _session_fallback_version = ""
    _problem_cache = None
    with _dl_lock:
        if _dl_status == "failed":
            _dl_status = "idle"
            _dl_error = ""


def cache_root() -> Path:
    """Where converted files are kept, read without needing the game itself."""
    return Path(_setting("cache_dir", ENV_CACHE) or default_cache_root())


def custom_hdri_dir() -> Path:
    """User custom HDRI folder from preferences/env, falling back to cache.user_hdri_dir."""
    configured = _setting("hdri_dir", ENV_HDRI)
    if configured:
        return Path(configured)
    return Cache(cache_root(), "").user_hdri_dir


def studio_presets_store(path: Path | None = None) -> _CachedStudioPresetStore:
    """Return the mtime-cached StudioPresetStore for `STUDIO_PRESET_PATH`, `path`, or the default cache root."""
    if STUDIO_PRESET_PATH is not None:
        return _CachedStudioPresetStore(STUDIO_PRESET_PATH)
    target = Path(path) if path is not None else Cache(cache_root(), "").studio_presets_file
    return _CachedStudioPresetStore(target)


def _tools_dir() -> Path:
    return Cache(cache_root(), "").tools_dir


def _custom_cli() -> Path | None:
    return find_cli(_setting("converter_path", "CS2RIG_S2V_CLI") or None)


def get() -> Session:
    global _session, _session_fallback_version
    if _session is not None:
        return _session
    game_dir = _setting("game_dir", ENV_GAME)
    install = find_install(game_dir or None)
    if install is None:
        if game_dir:
            raise SetupError(
                f"Counter-Strike 2 is not in {game_dir}. Set Game Folder to the 'Counter-Strike Global Offensive' folder."
            )
        raise SetupError("Counter-Strike 2 was not found. Set the game folder in the add-on preferences.")
    root = cache_root()
    tools_dir = Cache(root, install.version()).tools_dir
    custom = _custom_cli()
    pinned = None if custom is not None else download.installed_cli(tools_dir)
    fallback = None if (custom is not None or pinned is not None) else download.any_installed_cli(tools_dir)
    cli = custom or pinned or fallback
    if cli is None:
        raise ConverterMissing(
            f"{CLI_NAME} is needed to read the game files. Allow online access in Preferences > System, "
            "or set its path in the add-on preferences."
        )
    _session_fallback_version = download.cli_version_of(fallback) if fallback is not None else ""
    converter = Converter(cli)
    _session = Session(install, converter, Cache(root, install.version(), converter.tag()))
    return _session


def setup_problem() -> tuple[str, str] | None:
    """What stops the game files being read, as ("game" or "converter", message), or None.

    Never raises, and cheap enough for panel drawing.
    """
    global _problem_cache
    if _session is not None:
        _problem_cache = None
        return None
    now = time.monotonic()
    if _problem_cache is not None and (now - _problem_cache[0]) < _PROBLEM_CACHE_TTL:
        return _problem_cache[1]
    try:
        get()
    except ConverterMissing as exc:
        problem = ("converter", str(exc))
        _problem_cache = (now, problem)
        return problem
    except SetupError as exc:
        problem = ("game", str(exc))
        _problem_cache = (now, problem)
        return problem
    _problem_cache = None
    return None


def needs_converter_download() -> bool:
    """True when no custom CLI is configured and the pinned converter version is not installed."""
    if _custom_cli() is not None:
        return False
    return download.installed_cli(_tools_dir()) is None


def fallback_converter_version() -> str:
    """Version of an older managed converter currently used as fallback, or '' (zero disk I/O)."""
    return _session_fallback_version


def converter_download_state() -> tuple[str, int, int | None, str, bool]:
    """Thread-safe snapshot: (status, downloaded_bytes, total_bytes, error, updating_existing)."""
    with _dl_lock:
        return _dl_status, _dl_downloaded, _dl_total, _dl_error, _dl_updating_existing


def converter_progress_text() -> str:
    """Human-readable status line for the panel while the converter downloads or switches."""
    status, downloaded, total, _error, updating = converter_download_state()
    verb = "Updating converter to" if updating else "Downloading converter"
    if status == "pending_switch":
        return f"Converter {download.CLI_VERSION} ready (waiting for active job)..."
    if total and total > 0:
        pct = min(100, int(downloaded * 100 / total))
        return f"{verb} {download.CLI_VERSION}... {pct}% ({downloaded / 1e6:.0f} / {total / 1e6:.0f} MB)"
    if downloaded > 0:
        return f"{verb} {download.CLI_VERSION}... {downloaded / 1e6:.0f} MB"
    return f"{verb} {download.CLI_VERSION}..."


def _redraw_views() -> None:
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for window in wm.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _converter_worker(tools_dir: Path) -> None:
    global _dl_status, _dl_downloaded, _dl_total, _dl_error

    def on_progress(done: int, total: int | None) -> None:
        global _dl_downloaded, _dl_total
        with _dl_lock:
            _dl_downloaded = done
            _dl_total = total

    try:
        # Keep older versions on disk until the main thread confirms no job is using them.
        download.download_cli(tools_dir, on_progress=on_progress, cleanup_old=False)
    except Exception as exc:
        with _dl_lock:
            _dl_status = "failed"
            _dl_error = str(exc)
        log_mod.logger.warning("converter download failed: %s", exc)
        return
    with _dl_lock:
        _dl_status = "pending_switch"
        _dl_error = ""
    log_mod.logger.info("converter %s downloaded and verified", download.CLI_VERSION)


def _poll_converter_download() -> float | None:
    global _dl_status, _dl_downloaded, _dl_total, _dl_error, _dl_timer_registered
    with _dl_lock:
        status = _dl_status
        can_switch = _dl_can_switch
        on_ready = _dl_on_ready
    _redraw_views()
    if status == "downloading":
        return 0.25
    if status == "pending_switch":
        if can_switch is not None and not can_switch():
            return 1.0
        reset()
        removed = download.cleanup_old_clis(_tools_dir())
        if removed:
            log_mod.logger.info("removed old converter folder(s): %s", ", ".join(p.name for p in removed))
        with _dl_lock:
            _dl_status = "idle"
            _dl_downloaded = 0
            _dl_total = None
            _dl_error = ""
            _dl_timer_registered = False
        if on_ready is not None:
            on_ready()
        _redraw_views()
        return None
    with _dl_lock:
        _dl_timer_registered = False
    return None


def start_converter_download(
    *,
    asked: bool = False,
    can_switch: Callable[[], bool] | None = None,
    on_ready: Callable[[], None] | None = None,
) -> bool:
    """Download or update the pinned converter in the background without blocking Blender."""
    global _dl_status, _dl_downloaded, _dl_total, _dl_error, _dl_thread
    global _dl_timer_registered, _dl_can_switch, _dl_on_ready, _dl_updating_existing
    tools_dir = _tools_dir()
    if not needs_converter_download():
        with _dl_lock:
            if _dl_thread is None or not _dl_thread.is_alive():
                _dl_status = "idle"
                _dl_downloaded = 0
                _dl_total = None
                _dl_error = ""
        if can_switch is None or can_switch():
            download.cleanup_old_clis(tools_dir)
        return False
    if not bpy.app.online_access or (bpy.app.background and not asked):
        return False
    should_register = False
    with _dl_lock:
        if can_switch is not None:
            _dl_can_switch = can_switch
        if on_ready is not None:
            _dl_on_ready = on_ready
        already_running = (_dl_thread is not None and _dl_thread.is_alive()) or _dl_status == "pending_switch"
        if not already_running:
            _dl_updating_existing = download.any_installed_cli(tools_dir) is not None
            _dl_status = "downloading"
            _dl_downloaded = 0
            _dl_total = None
            _dl_error = ""
            _dl_thread = threading.Thread(
                target=_converter_worker,
                args=(tools_dir,),
                name="cs2rig-converter-download",
                daemon=True,
            )
            _dl_thread.start()
        if not bpy.app.background and not bpy.app.timers.is_registered(_poll_converter_download):
            _dl_timer_registered = True
            should_register = True
    if should_register:
        bpy.app.timers.register(_poll_converter_download, first_interval=0.25, persistent=True)
    return True


def stop_converter_download() -> None:
    """Unregister the converter download poll timer cleanly when unloading the add-on."""
    global _dl_timer_registered, _dl_can_switch, _dl_on_ready
    if bpy.app.timers.is_registered(_poll_converter_download):
        bpy.app.timers.unregister(_poll_converter_download)
    with _dl_lock:
        _dl_timer_registered = False
        _dl_can_switch = None
        _dl_on_ready = None


def check_game_version() -> bool:
    """Start again from the game files if the game was updated since they were read. True if it was."""
    if _session is None:
        return False
    if _session.install.is_valid() and _session.install.version() == _session.cache.game_version:
        return False
    reset()
    return True


def download_converter() -> Path:
    """Fetch the pinned converter synchronously into the cache's tools folder."""
    path = download.download_cli(_tools_dir(), cleanup_old=True)
    reset()
    return path
