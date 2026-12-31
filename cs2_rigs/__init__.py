"""CS2 Rigs: Counter-Strike 2 agents, clips and maps for Blender, built from your install."""

from __future__ import annotations

import atexit
from dataclasses import replace as dc_replace
import functools
import platform
import shutil
import time
import tomllib
from pathlib import Path

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from . import asset_browser, attachments as attachment_mod
from . import campath as campath_mod
from . import clip_browser, clip_previews, combat_vfx, econ_icons, eyes, fp_rig, fx_previews, gloves, hdri, importer, loadouts, map_browser, map_radar, mapcrop as mapcrop_mod, maplive as maplive_mod, mapnav, maps, nla, paint, patches, prop_browser, props as props_mod, rig, session, stickers, studio, studio_browser, updater, vfx_browser, viewmodel, weapon_rig, weather_coat, world_fx, world_props
from .core import attachments as attachments_core
from .core import cache as cache_mod
from .core import campath as campath_core
from .core import clipdata as clipdata_mod
from .core import combat_vfx as vfx_core
from .core import hdri as hdri_core
from .core import loadouts as loadouts_core
from .core import log as log_mod
from .core import catalog as catalog_mod
from .core import gloves as gloves_mod
from .core import mapcrop as crop_core
from .core import maplive as maplive_core
from .core import nla as nla_core
from .core import patches as patches_core
from .core import proc
from .core import props as props_core
from .core import skins as skins_mod
from .core import stickers as stickers_mod
from .core import studio as studio_core
from .core import ui_layout
from .core import viewmodel as vm_core
from .core import world_fx as wf_core
from .core.download import CLI_VERSION
from .map_build import MAP_NAME_PROP, PROBE_INDEX_PROP, PROBE_LABEL_PROP, WORLD_KIND_PROP

# Filled by Read Game Files. Blender's enum callbacks need the item lists kept alive here.
_agent_items: list[tuple[str, str, str]] = []
_agents: dict[str, catalog_mod.Agent] = {}
_agent_shorts: dict[str, str] = {}
_weapon_items: list[tuple[str, str, str]] = []
_map_items: list[tuple[str, str, str]] = []
_map_items_filtered: list[tuple[str, str, str]] = []
_map_source_items: list[tuple[str, str, str]] = [
    ("all", "All", "Show both official CS2 maps and subscribed Steam Workshop maps"),
    ("official", "Official", "Show only official CS2 maps"),
    ("workshop", "Workshop", "Show only subscribed Steam Workshop maps"),
]
_weapons: dict[str, catalog_mod.Weapon] = {}
_maps: dict[str, catalog_mod.GameMap] = {}
_clip_labels: list[str] = []
_kits: dict[str, skins_mod.PaintKit] = {}
_paintable: set[str] = set()  # kits whose recipe is in the game files
_skin_items: dict[str, list[tuple[str, str, str]]] = {}  # per weapon key
_glove_items: list[tuple[str, str, str]] = []
_stickers_by_search: dict[str, stickers_mod.StickerKit] = {}
_stickers_by_material: dict[str, stickers_mod.StickerKit] = {}
_sticker_search_by_material: dict[str, str] = {}
_charms_by_search: dict[str, attachments_core.Charm] = {}
_charms: list[attachments_core.Charm] = []
_patches_by_search: dict[str, patches_core.PatchKit] = {}
_patches: list[patches_core.PatchKit] = []
_patch_slot_items: list[tuple[str, str, str]] = []
_patch_slot_cache: dict[tuple[str, tuple[str, ...]], list[tuple[str, str, str]]] = {}
_NO_PATCH_SLOTS: list[tuple[str, str, str]] = [
    ("NONE", "No patch slots", "The selected agent's outfit has no patch slots")
]
_hdri_items: list[tuple[str, str, str]] = []
_hdri_skies: dict[str, hdri_core.Skybox] = {}
_prop_items: list[tuple[str, str, str]] = []
_prop_utility_items: list[tuple[str, str, str]] = []
_prop_chicken_items: list[tuple[str, str, str]] = []
_prop_category_items: list[tuple[str, str, str]] = [
    ("utility", "Utility & Gear", "C4, grenades, defuse kit, handheld defuser, and Zeus x27"),
    ("chickens", "Chickens", "CS2 chicken breeds, chick, roasted chicken, egg, and all CS2 chicken skins"),
]
_chicken_skins: dict[str, props_core.ChickenSkin] = {}
_chicken_skins_by_breed: dict[str, list[tuple[str, str, str]]] = {}
_chicken_skin_enum_items: list[tuple[str, str, str]] = [
    ("DEFAULT", "Default", "Use the breed's default CS2 skin"),
]
_map_job: maps.BuildJob | None = None
_preview_job: clip_previews.PreviewJob | None = None
_thumb_count_cache: tuple[float, tuple[int, int] | None] | None = None
_THUMB_COUNT_TTL = 2.0
_glove_job: gloves.GloveJob | None = None
_finish_job: paint.FinishJob | None = None


def _job_active(job) -> bool:
    if job is None:
        return False
    return bool(job.active) if hasattr(job, "active") else not bool(job.cancelled)
_exit_hooked = False
_syncing_studio = False
_syncing_pov = False
_syncing_sticker = False
_syncing_attachment = False
_syncing_hdri = False
_syncing_prop = False
_syncing_live = False
_syncing_vfx = False
_syncing_eyes = False
_syncing_nla = False
_syncing_world_fx = False
_syncing_weather = False
_syncing_lamp = False
_vfx_preset_items: list[tuple[str, str, str]] = [
    (vfx_core.PRESETS[key].key, vfx_core.PRESETS[key].label, vfx_core.PRESETS[key].description)
    for key in vfx_core.PRESET_ORDER
]
_vfx_mode_items: list[tuple[str, str, str]] = list(vfx_core.MODES)
_vfx_fire_mode_items: list[tuple[str, str, str]] = list(vfx_core.FIRE_MODES)
_DEFAULT_NLA_LAYER_MASKS: tuple[tuple[str, str, str], ...] = (
    ("upper", "Upper Body", "Layer clip onto spine, chest, arms and head over the base clip"),
    ("lower", "Lower Body", "Layer clip onto pelvis and legs over the base clip"),
    ("arms", "Arms Only", "Layer clip onto shoulders, arms and hands only"),
    ("head", "Head & Neck", "Layer clip onto neck and head only"),
)


def _build_nla_mask_items() -> list[tuple[str, str, str]]:
    raw = getattr(nla_core, "LAYER_MASKS", None)
    if isinstance(raw, (list, tuple)) and raw and isinstance(raw[0], (list, tuple)) and len(raw[0]) >= 3:
        return [(str(a), str(b), str(c)) for a, b, c, *_ in raw]
    if isinstance(raw, dict):
        fallback = {k: (lbl, desc) for k, lbl, desc in _DEFAULT_NLA_LAYER_MASKS}
        out = []
        for key in raw:
            lbl, desc = fallback.get(str(key), (str(key).replace("_", " ").title(), f"Layer clip on {key} bones"))
            out.append((str(key), lbl, desc))
        if out:
            return out
    return list(_DEFAULT_NLA_LAYER_MASKS)


_nla_mask_items: list[tuple[str, str, str]] = _build_nla_mask_items()
_util_fx_kind_items: list[tuple[str, str, str]] = [
    (wf_core.UTILITY_SPECS[key].key, wf_core.UTILITY_SPECS[key].label, wf_core.UTILITY_SPECS[key].description)
    for key in wf_core.UTILITY_ORDER
]
_util_fx_mode_items: list[tuple[str, str, str]] = list(wf_core.MODES)
_util_smoke_style_items: list[tuple[str, str, str]] = list(wf_core.SMOKE_STYLES)
_util_smoke_tint_items: list[tuple[str, str, str]] = list(wf_core.TEAM_TINTS)
_weather_kind_items: list[tuple[str, str, str]] = [
    (wf_core.WEATHER_SPECS[key].key, wf_core.WEATHER_SPECS[key].label, wf_core.WEATHER_SPECS[key].description)
    for key in wf_core.WEATHER_ORDER
]
_sticker_slot_items: list[tuple[str, str, str]] = [
    (str(i), f"Slot {i + 1}", f"Weapon sticker slot {i + 1}")
    for i in range(stickers_mod.MAX_SLOTS)
]
_studio_preset_items: list[tuple[str, str, str]] = [
    (studio_core.PRESETS[key].key, studio_core.PRESETS[key].label, studio_core.PRESETS[key].description)
    for key in studio_core.PRESET_ORDER
]
_studio_backdrop_mode_items: list[tuple[str, str, str]] = [
    (key, studio_core.BACKDROP_MODE_LABELS[key], f"Studio backdrop mode: {studio_core.BACKDROP_MODE_LABELS[key]}")
    for key in studio_core.BACKDROP_MODES
]
_studio_framing_items: list[tuple[str, str, str]] = [
    (studio_core.FRAMING_PRESETS[key].key, studio_core.FRAMING_PRESETS[key].label, studio_core.FRAMING_PRESETS[key].description)
    for key in studio_core.FRAMING_ORDER
]
_studio_turntable_mode_items: list[tuple[str, str, str]] = [
    ("camera", "Orbit Camera", "Orbit the studio camera and lights 360 degrees around the subject"),
    ("lights", "Spin Lights", "Keep the camera fixed and spin the studio lighting rig 360 degrees"),
]
_hdri_bg_mode_items: list[tuple[str, str, str]] = [
    (key, hdri_core.BACKGROUND_MODE_LABELS[key], f"Camera background mode: {hdri_core.BACKGROUND_MODE_LABELS[key]}")
    for key in hdri_core.BACKGROUND_MODES
]
_studio_saved_items: list[tuple[str, str, str]] = [
    ("NONE", "No preset", "Choose a saved studio preset to load")
]
_pov_preset_items: list[tuple[str, str, str]] = [
    (vm_core.PRESETS[key].key, vm_core.PRESETS[key].label, vm_core.PRESETS[key].description)
    for key in vm_core.PRESET_ORDER
]
_live_preset_items: list[tuple[str, str, str]] = [
    (maplive_core.PRESETS[key].key, maplive_core.PRESETS[key].label, maplive_core.PRESETS[key].description)
    for key in maplive_core.PRESET_ORDER
]
_probe_enum_items: list[tuple[str, str, str]] = []
_spot_enum_items: list[tuple[str, str, str]] = []
_spot_choices: dict[str, tuple[str, object]] = {}


def _on_studio_preset_changed(self, context) -> None:
    """Apply a newly selected lighting preset live and reset any custom backdrop color override."""
    global _syncing_studio
    if _syncing_studio or context is None or context.scene is None:
        return
    preset = studio_core.get_preset(self.cs2rig_studio_preset)
    _syncing_studio = True
    try:
        self.cs2rig_studio_backdrop_color = preset.backdrop.color
    finally:
        _syncing_studio = False
    if studio.has_studio(context.scene):
        studio.apply_studio_look(
            context,
            preset.key,
            backdrop_mode=self.cs2rig_studio_backdrop_mode,
            backdrop_color=None,
            floor_roughness=self.cs2rig_studio_floor_roughness,
            exposure=self.cs2rig_studio_exposure,
            rig_rotation=self.cs2rig_studio_rig_rotation,
            key_scale=self.cs2rig_studio_key_scale,
            fill_scale=self.cs2rig_studio_fill_scale,
            rim_scale=self.cs2rig_studio_rim_scale,
        )


def _on_studio_setting_changed(self, context) -> None:
    """Update studio lighting, exposure, light rotation, scales and backdrop mode live."""
    global _syncing_studio
    if _syncing_studio or context is None or context.scene is None:
        return
    _syncing_studio = True
    try:
        self.cs2rig_studio_backdrop = self.cs2rig_studio_backdrop_mode != "off"
    finally:
        _syncing_studio = False
    if studio.has_studio(context.scene):
        studio.apply_studio_look(
            context,
            self.cs2rig_studio_preset,
            backdrop_mode=self.cs2rig_studio_backdrop_mode,
            floor_roughness=self.cs2rig_studio_floor_roughness,
            exposure=self.cs2rig_studio_exposure,
            rig_rotation=self.cs2rig_studio_rig_rotation,
            key_scale=self.cs2rig_studio_key_scale,
            fill_scale=self.cs2rig_studio_fill_scale,
            rim_scale=self.cs2rig_studio_rim_scale,
        )


def _on_studio_legacy_backdrop_changed(self, context) -> None:
    """Keep legacy cs2rig_studio_backdrop bool synchronized with cs2rig_studio_backdrop_mode."""
    global _syncing_studio
    if _syncing_studio or context is None or context.scene is None:
        return
    new_mode = "bowl" if self.cs2rig_studio_backdrop else "off"
    _syncing_studio = True
    try:
        self.cs2rig_studio_backdrop_mode = new_mode
    finally:
        _syncing_studio = False
    if studio.has_studio(context.scene):
        studio.apply_studio_look(context, self.cs2rig_studio_preset, backdrop_mode=new_mode)


def _on_studio_backdrop_color_changed(self, context) -> None:
    if _syncing_studio or context is None or context.scene is None:
        return
    if studio.has_studio(context.scene):
        studio.apply_studio_look(
            context,
            self.cs2rig_studio_preset,
            backdrop_mode=self.cs2rig_studio_backdrop_mode,
            backdrop_color=tuple(float(c) for c in self.cs2rig_studio_backdrop_color),
        )


def _on_studio_framing_changed(self, context) -> None:
    global _syncing_studio
    if _syncing_studio or context is None or context.scene is None:
        return
    preset = studio_core.get_framing(self.cs2rig_studio_framing)
    _syncing_studio = True
    try:
        self.cs2rig_studio_focal = preset.focal_mm
    finally:
        _syncing_studio = False
    if studio.has_studio(context.scene):
        studio.frame_subject(context, framing_key=preset.key, focal_mm=preset.focal_mm)


def _on_studio_camera_changed(self, context) -> None:
    if _syncing_studio or context is None or context.scene is None:
        return
    if studio.has_studio(context.scene):
        studio.apply_camera_settings(
            context,
            focal_length=self.cs2rig_studio_focal,
            dof_enabled=self.cs2rig_studio_dof,
            dof_fstop=self.cs2rig_studio_dof_fstop,
        )


def _on_studio_turntable_option_changed(self, context) -> None:
    if _syncing_studio or context is None or context.scene is None:
        return
    if not studio.has_studio(context.scene):
        return
    if studio.has_turntable(context.scene):
        studio.set_turntable(
            context,
            True,
            mode=self.cs2rig_studio_turntable_mode,
            clockwise=self.cs2rig_studio_turntable_cw,
        )
    else:
        studio.set_turntable_options(
            context,
            mode=self.cs2rig_studio_turntable_mode,
            clockwise=self.cs2rig_studio_turntable_cw,
        )


def _on_hdri_strength_changed(self, context) -> None:
    """Drive the active CS2 sky's strength live, on a standalone HDRI, map sky or cubemap probe."""
    if _syncing_hdri or context is None or context.scene is None:
        return
    if hdri.has_hdri(context.scene):
        hdri.set_strength(context.scene, self.cs2rig_hdri_strength)


def _on_hdri_rotation_changed(self, context) -> None:
    """Drive the active CS2 sky's rotation live, on a standalone HDRI, map sky or cubemap probe."""
    if _syncing_hdri or context is None or context.scene is None:
        return
    if hdri.has_hdri(context.scene):
        hdri.set_rotation(context.scene, self.cs2rig_hdri_rotation)


def _on_hdri_temperature_changed(self, context) -> None:
    if _syncing_hdri or context is None or context.scene is None:
        return
    if hdri.has_hdri(context.scene):
        hdri.set_temperature(context.scene, self.cs2rig_hdri_temperature)


def _on_hdri_bg_mode_changed(self, context) -> None:
    if _syncing_hdri or context is None or context.scene is None:
        return
    if hdri.has_hdri(context.scene):
        hdri.set_bg_mode(context.scene, self.cs2rig_hdri_bg_mode)


def _on_hdri_bg_blur_changed(self, context) -> None:
    if _syncing_hdri or context is None or context.scene is None:
        return
    if hdri.has_hdri(context.scene):
        hdri.set_bg_blur(context.scene, self.cs2rig_hdri_bg_blur)


def _on_hdri_bg_color_changed(self, context) -> None:
    if _syncing_hdri or context is None or context.scene is None:
        return
    if hdri.has_hdri(context.scene):
        hdri.set_bg_color(context.scene, tuple(float(c) for c in self.cs2rig_hdri_bg_color))


def _target_live_map(context) -> str:
    """The map the Live Environment controls act on: the chosen location's map, else the crop target."""
    if context is None or getattr(context, "scene", None) is None:
        return ""
    chosen = _chosen_spot(context)
    preferred = chosen[0] if chosen is not None else ""
    return mapcrop_mod.target_map_name(context, preferred=preferred)


def _live_controls(wm) -> dict:
    """The Live Environment slider values as live state keys."""
    return {
        "azimuth": float(wm.cs2rig_sun_azimuth),
        "elevation": float(wm.cs2rig_sun_elevation),
        "sun_strength": float(wm.cs2rig_sun_strength),
        "kelvin": float(wm.cs2rig_sun_temperature),
        "sky_strength": float(wm.cs2rig_sky_strength),
        "interior": float(wm.cs2rig_interior_lights),
        "fog_on": bool(wm.cs2rig_fog_on),
        "fog_density": float(wm.cs2rig_fog_density),
        "fog_max_opacity": float(wm.cs2rig_fog_max_opacity),
        "fog_start": float(wm.cs2rig_fog_start),
        "fog_end": float(wm.cs2rig_fog_end),
        "fog_color": tuple(float(channel) for channel in wm.cs2rig_fog_color),
        "lightmap_on": bool(wm.cs2rig_lightmap_on),
        "lightmap_strength": float(wm.cs2rig_lightmap_strength),
    }


def _sync_live_controls(context, name: str = "") -> None:
    """Point the Live Environment sliders at the target map's stored state (no converter calls)."""
    global _syncing_live
    if context is None or getattr(context, "scene", None) is None:
        return
    wm = context.window_manager
    target = name or _target_live_map(context)
    if not target:
        return
    collection = maps.maps_in_scene(context.scene).get(target)
    if collection is None:
        return
    st = maplive_mod.state(context.scene, target, collection)
    _syncing_live = True
    try:
        preset = str(st.get("preset") or "default")
        if preset not in maplive_core.PRESETS:
            preset = "default"
        wm.cs2rig_live_preset = preset
        wm.cs2rig_sun_azimuth = float(st.get("azimuth", 0.0))
        wm.cs2rig_sun_elevation = float(st.get("elevation", 35.0))
        wm.cs2rig_sun_strength = float(st.get("sun_strength", 1.0))
        wm.cs2rig_sun_temperature = float(st.get("kelvin", 6500.0))
        wm.cs2rig_sky_strength = float(st.get("sky_strength", 1.0))
        wm.cs2rig_interior_lights = float(st.get("interior", 1.0))
        wm.cs2rig_fog_on = bool(st.get("fog_on", False))
        wm.cs2rig_fog_density = float(st.get("fog_density", 1.0))
        wm.cs2rig_fog_max_opacity = float(st.get("fog_max_opacity", 0.5))
        wm.cs2rig_fog_start = float(st.get("fog_start", 10.0))
        wm.cs2rig_fog_end = float(st.get("fog_end", 250.0))
        fog_color = tuple(
            float(channel) for channel in st.get("fog_color", maplive_core.FOG_FALLBACK_COLOR)
        )
        wm.cs2rig_fog_color = fog_color
        wm.cs2rig_fog_red, wm.cs2rig_fog_green, wm.cs2rig_fog_blue = fog_color
        wm.cs2rig_wetness = maplive_mod.wetness(context.scene)
        wm.cs2rig_props_on = bool(st.get("props_on", True))
        wm.cs2rig_props_speed = float(st.get("props_speed", 1.0))
        wm.cs2rig_lightmap_on = bool(st.get("lightmap_on", False))
        wm.cs2rig_lightmap_strength = float(st.get("lightmap_strength", 1.0))
    finally:
        _syncing_live = False


def _on_live_changed(self, context) -> None:
    """Apply a Live Environment slider change to the target map immediately."""
    if _syncing_live or context is None or getattr(context, "scene", None) is None:
        return
    scene = context.scene
    wm = context.window_manager
    name = _target_live_map(context)
    collection = maps.maps_in_scene(scene).get(name) if name else None
    if collection is None:
        return
    try:
        maplive_mod.apply_live(scene, name, collection, **_live_controls(wm))
    except Exception as exc:
        log_mod.logger.exception("applying live map controls for %s failed", name)
        wm.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not apply live map controls."
        try:
            maplive_mod.reset(scene, name, collection)
        except Exception:
            pass
    _sync_live_controls(context, name)
    _sync_hdri_controls(context)


def _on_live_preset_changed(self, context) -> None:
    """Apply a time-of-day preset when the Preset dropdown changes."""
    if _syncing_live or context is None or getattr(context, "scene", None) is None:
        return
    scene = context.scene
    wm = context.window_manager
    name = _target_live_map(context)
    collection = maps.maps_in_scene(scene).get(name) if name else None
    if collection is None:
        return
    try:
        maplive_mod.apply_preset(scene, name, str(self.cs2rig_live_preset), collection)
    except Exception as exc:
        log_mod.logger.exception("applying live preset for %s failed", name)
        wm.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not apply the lighting preset."
        try:
            maplive_mod.reset(scene, name, collection)
        except Exception:
            pass
    _sync_live_controls(context, name)
    _sync_hdri_controls(context)


def _on_wetness_changed(self, context) -> None:
    """Drive the shared CS2_Live_Wetness shader group through the view layer attribute."""
    if _syncing_live or context is None or getattr(context, "scene", None) is None:
        return
    maplive_mod.set_wetness(context.scene, self.cs2rig_wetness)


def _on_fog_part_changed(self, context) -> None:
    """Combine the three compact fog colour sliders into the fog colour property."""
    if _syncing_live:
        return
    self.cs2rig_fog_color = (
        float(self.cs2rig_fog_red),
        float(self.cs2rig_fog_green),
        float(self.cs2rig_fog_blue),
    )


def _on_props_changed(self, context) -> None:
    """Pause/show animated map props or change their playback speed."""
    if _syncing_live or context is None or getattr(context, "scene", None) is None:
        return
    scene = context.scene
    wm = context.window_manager
    name = _target_live_map(context)
    collection = maps.maps_in_scene(scene).get(name) if name else None
    if collection is None:
        return
    ok = maplive_mod.set_props(
        scene, name, collection, bool(wm.cs2rig_props_on), float(wm.cs2rig_props_speed)
    )
    if not ok:
        wm.cs2rig_error = f"Rebuild {name} to enable animated props."
    _sync_live_controls(context, name)


def _on_live_target_changed(self, context) -> None:
    """Show the newly chosen map's live settings in the sliders."""
    if _syncing_live or context is None or getattr(context, "scene", None) is None:
        return
    _sync_live_controls(context)


def _selected_map_lamp(context) -> tuple[str, str, bpy.types.Object | None] | None:
    """Return ``(map_name, lamp_name, lamp_obj)`` when a CS2 map lamp is active, else ``None``."""
    fn = getattr(maplive_mod, "selected_map_lamp", None)
    if fn is None or context is None:
        return None
    try:
        res = fn(context)
    except Exception:
        return None
    if res is None:
        return None
    if isinstance(res, tuple) and len(res) >= 2:
        map_name = str(res[0] or "")
        second = res[1]
        if isinstance(second, str):
            lamp_name = second
            lamp_obj = getattr(context, "active_object", None)
        else:
            lamp_obj = second
            lamp_name = str(getattr(second, "name", "") or "")
        return (map_name, lamp_name, lamp_obj) if (map_name and lamp_name) else None
    lamp_name = str(getattr(res, "name", "") or "")
    map_name = _target_live_map(context)
    return (map_name, lamp_name, res) if (map_name and lamp_name) else None


def _sync_lamp_controls(context) -> None:
    """Sync the per-lamp power slider to the active CS2 map lamp (zero I/O)."""
    global _syncing_lamp
    if context is None or getattr(context, "scene", None) is None or getattr(context, "window_manager", None) is None:
        return
    sel = _selected_map_lamp(context)
    if sel is None:
        return
    fn = getattr(maplive_mod, "lamp_scale", None)
    if fn is None:
        return
    map_name, lamp_name, _lamp_obj = sel
    _syncing_lamp = True
    try:
        scale = float(fn(context.scene, map_name, lamp_name))
        context.window_manager.cs2rig_lamp_scale = max(0.0, min(4.0, scale))
    except Exception:
        pass
    finally:
        _syncing_lamp = False


def _on_lamp_scale_changed(self, context) -> None:
    """Update the selected CS2 map lamp's intensity multiplier live."""
    if _syncing_lamp or context is None or getattr(context, "scene", None) is None:
        return
    sel = _selected_map_lamp(context)
    if sel is None:
        return
    fn = getattr(maplive_mod, "set_lamp_scale", None)
    if fn is None:
        return
    map_name, lamp_name, _lamp_obj = sel
    try:
        fn(context.scene, map_name, lamp_name, float(self.cs2rig_lamp_scale), context=context)
    except TypeError:
        fn(context.scene, map_name, lamp_name, float(self.cs2rig_lamp_scale))
    except Exception as exc:
        log_mod.logger.exception("updating lamp scale for %s/%s failed", map_name, lamp_name)
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update map lamp power."


def _hdri_enum(self, context):
    return _hdri_items or [("NONE", "No CS2 skies", "Read the game files to list the game's skies")]


def _studio_saved_enum(self, context):
    names = session.studio_presets_store().names()
    items = [("NONE", "No preset", "Choose a saved studio preset to load")]
    items += [(name, name, "A saved studio preset") for name in names]
    _studio_saved_items[:] = items
    return _studio_saved_items


def _refresh_custom_hdris() -> None:
    try:
        current = session.get()
    except RuntimeError:
        return
    _fill_hdri(current)


def _fill_charms(context: bpy.types.Context, charm_list: list[attachments_core.Charm]) -> None:
    """Populate the searchable charm collection for prop_search."""
    wm = context.window_manager
    coll = wm.cs2rig_charms
    coll.clear()
    _charms_by_search.clear()
    _charms[:] = charm_list
    label_counts: dict[str, int] = {}
    for charm in charm_list:
        label_counts[charm.label] = label_counts.get(charm.label, 0) + 1
    for charm in charm_list:
        display = f"{charm.label} [{charm.id}]" if label_counts[charm.label] > 1 else charm.label
        _charms_by_search[display] = charm
        coll.add().name = display


def _fill_patches(context: bpy.types.Context, patch_list: list[patches_core.PatchKit]) -> None:
    """Populate the searchable agent patch collection for prop_search."""
    wm = context.window_manager
    coll = wm.cs2rig_patches
    coll.clear()
    _patches_by_search.clear()
    _patches[:] = patch_list
    label_counts: dict[str, int] = {}
    for patch in patch_list:
        label_counts[patch.label] = label_counts.get(patch.label, 0) + 1
    for patch in patch_list:
        display = f"{patch.label} [{patch.id}]" if label_counts[patch.label] > 1 else patch.label
        _patches_by_search[display] = patch
        coll.add().name = display


def _patch_search_name(name: str) -> str:
    for search, candidate in _patches_by_search.items():
        if candidate.name == name:
            return search
    return name


def _agent_material_signature(agent: bpy.types.Object) -> tuple[str, ...]:
    paths: list[str] = []
    for obj in [agent, *agent.children_recursive]:
        if obj.type != "MESH" or obj.data is None:
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None:
                continue
            vmat = mat.get("vmat") or mat.name
            paths.append(str(vmat))
    return tuple(paths)


def _patch_slots_for(context: bpy.types.Context) -> list[tuple[str, str, str]]:
    """The active agent's own patch slots, cached and kept alive for Blender's RNA."""
    if context is None:
        return []
    try:
        agent = importer.find_agent_armature(context)
        if agent is None:
            return []
        key = (importer.peek_instance_id(agent) or agent.name, _agent_material_signature(agent))
        cached = _patch_slot_cache.get(key)
        if cached is None:
            cached = list(patches.slot_items(session.get(), agent))
            _patch_slot_cache[key] = cached
        _patch_slot_items[:] = cached
        return _patch_slot_items
    except Exception:
        return []


def _patch_slot_enum(self, context):
    return _patch_slots_for(context) or _NO_PATCH_SLOTS


def _on_patch_slot_changed(self, context) -> None:
    """Point the patch field at the patch already in the chosen slot."""
    global _syncing_attachment
    if _syncing_attachment or context is None:
        return
    agent = importer.find_agent_armature(context)
    material, slot = patches_core.split_slot_key(self.cs2rig_patch_slot)
    if agent is None or slot < 0:
        return
    applied = patches.slot_patch(agent, slot, material)
    if applied is not None:
        self.cs2rig_patch = _patch_search_name(applied.name)


def _sync_sticker_controls(context) -> None:
    """Sync the Stickers controls to the currently selected slot on the active weapon."""
    global _syncing_sticker
    if context is None:
        return
    wm = context.window_manager
    target = importer.find_weapon_target(context)
    slot = int(wm.cs2rig_sticker_slot)
    applied = stickers.slot_sticker(target, slot) if target is not None else None
    _syncing_sticker = True
    try:
        if applied is not None:
            search_name = _sticker_search_by_material.get(applied.material, applied.label or applied.material)
            wm.cs2rig_sticker = search_name
            wm.cs2rig_sticker_wear = applied.wear
            off_x, off_y, scale, rot_deg = (
                applied.offset[0] if applied.offset is not None else 0.0,
                applied.offset[1] if applied.offset is not None else -0.4,
                applied.scale if applied.scale is not None else 14.1,
                applied.rotation_deg if applied.rotation_deg is not None else 0.0,
            )
            body, _kind = stickers._active_body(target) if target is not None else (None, "current")
            if body is not None:
                for ms in body.material_slots:
                    mat = ms.material
                    if mat is None or mat.node_tree is None:
                        continue
                    node = next(
                        (n for n in mat.node_tree.nodes if n.type == "GROUP" and n.get(stickers.STICKER_SLOT_PROP) == slot),
                        None,
                    )
                    if node is not None:
                        off_x = float(node.inputs["Offset X"].default_value)
                        off_y = float(node.inputs["Offset Y"].default_value)
                        scale = float(node.inputs["Scale"].default_value)
                        rot_deg = float(node.inputs["Rotation Turns"].default_value) * 360.0
                        break
            wm.cs2rig_sticker_offset_x = off_x
            wm.cs2rig_sticker_offset_y = off_y
            wm.cs2rig_sticker_scale = scale
            wm.cs2rig_sticker_rotation = rot_deg
        else:
            wm.cs2rig_sticker_wear = 0.0
            wm.cs2rig_sticker_offset_x = 0.0
            wm.cs2rig_sticker_offset_y = -0.4
            wm.cs2rig_sticker_scale = 14.1
            wm.cs2rig_sticker_rotation = 0.0
    finally:
        _syncing_sticker = False


def _on_sticker_slot_changed(self, context) -> None:
    if not _syncing_sticker:
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)


def _on_sticker_param_changed(self, context) -> None:
    """Update the active sticker slot's shader inputs live (<1 ms) when sliders change."""
    if _syncing_sticker or context is None:
        return
    target = importer.find_weapon_target(context)
    if target is None:
        return
    slot = int(self.cs2rig_sticker_slot)
    if stickers.slot_sticker(target, slot) is None:
        return
    stickers.update_slot_live(
        target,
        slot,
        wear=self.cs2rig_sticker_wear,
        offset=(self.cs2rig_sticker_offset_x, self.cs2rig_sticker_offset_y),
        scale=self.cs2rig_sticker_scale,
        rotation_deg=self.cs2rig_sticker_rotation,
    )


def _charm_search_name(charm: attachments_core.Charm) -> str:
    for search, candidate in _charms_by_search.items():
        if candidate.name == charm.name:
            return search
    return charm.label


def _sticker_search_name_by_id(sticker_id: int) -> str:
    if int(sticker_id or 0) <= 0:
        return ""
    for search, kit in _stickers_by_search.items():
        if kit.id == int(sticker_id):
            return search
    return ""


def _sticker_label_by_id(sticker_id: int) -> str:
    if int(sticker_id or 0) <= 0:
        return ""
    for kit in _stickers_by_search.values():
        if kit.id == int(sticker_id):
            return kit.label or kit.name
    return f"Sticker #{int(sticker_id)}"


def _resolve_sticker_query(query: str):
    chosen = query.strip()
    kit = _stickers_by_search.get(chosen) or _stickers_by_material.get(chosen)
    if kit is None and chosen:
        hits = stickers_mod.search_stickers(list(_stickers_by_search.values()), chosen, limit=1)
        kit = hits[0] if hits else None
    return kit


def _sync_attachment_controls(context) -> None:
    """Point the Attachments controls at what the active weapon and agent already carry."""
    global _syncing_attachment
    if context is None:
        return
    wm = context.window_manager
    target = importer.find_weapon_target(context)
    agent = importer.find_character_rig(context)
    _syncing_attachment = True
    try:
        charm = attachment_mod.charm_state(target)
        if charm is not None:
            wm.cs2rig_charm = _charm_search_name(charm)
            wm.cs2rig_charm_offset_x, wm.cs2rig_charm_offset_y, wm.cs2rig_charm_offset_z = charm.offset
            wm.cs2rig_charm_scale = charm.scale
            wm.cs2rig_charm_pattern = charm.pattern
            wm.cs2rig_charm_physics = charm.physics
            if attachments_core.is_sticker_slab(charm):
                wm.cs2rig_slab_sticker = _sticker_search_name_by_id(charm.wrapped_sticker)
            else:
                wm.cs2rig_slab_sticker = ""
        else:
            wm.cs2rig_slab_sticker = ""
        stat = attachment_mod.stat_trak_state(target)
        if stat is not None:
            wm.cs2rig_stattrak_kills = stat.kills
        name = attachment_mod.name_tag_state(target)
        if name is not None:
            wm.cs2rig_nametag_text = name.text
        if agent is not None and not importer.is_viewmodel_arms(agent):
            holstered = attachment_mod.holstered_weapons(agent)
            if holstered:
                if any(item[0] == holstered[-1].key for item in _weapon_items):
                    wm.cs2rig_holster_weapon = holstered[-1].key
                wm.cs2rig_holster_slot = holstered[-1].slot
            applied = patches.applied_patches(agent)
            if applied:
                items = _patch_slots_for(context)
                key = patches_core.slot_key(applied[0].material, applied[0].slot)
                if key in {item[0] for item in items}:
                    wm.cs2rig_patch_slot = key
                wm.cs2rig_patch = _patch_search_name(applied[0].name)
    finally:
        _syncing_attachment = False


def _on_charm_placement_changed(self, context) -> None:
    """Move an attached charm live when its offset or scale changes."""
    if _syncing_attachment or context is None:
        return
    target = importer.find_weapon_target(context)
    if target is None or attachment_mod.charm_state(target) is None:
        return
    try:
        attachment_mod.set_charm_placement(
            session.get(),
            target,
            offset=(self.cs2rig_charm_offset_x, self.cs2rig_charm_offset_y, self.cs2rig_charm_offset_z),
            scale=self.cs2rig_charm_scale,
        )
    except RuntimeError as exc:
        self.cs2rig_error = str(exc)


def _on_charm_pattern_changed(self, context) -> None:
    """Recolor an attached charm live when its pattern seed changes."""
    if _syncing_attachment or context is None:
        return
    target = importer.find_weapon_target(context)
    if target is None or attachment_mod.charm_state(target) is None:
        return
    try:
        attachment_mod.set_charm_pattern(session.get(), target, self.cs2rig_charm_pattern)
    except RuntimeError as exc:
        self.cs2rig_error = str(exc)


def _on_charm_physics_changed(self, context) -> None:
    """Toggle gravity and pendulum physics on the attached charm live."""
    if _syncing_attachment or context is None:
        return
    target = importer.find_weapon_target(context)
    if target is None or attachment_mod.charm_state(target) is None:
        return
    attachment_mod.set_charm_physics(target, bool(self.cs2rig_charm_physics))


def _on_stattrak_kills_changed(self, context) -> None:
    if _syncing_attachment or context is None:
        return
    target = importer.find_weapon_target(context)
    if target is not None:
        attachment_mod.update_stat_trak_kills(target, self.cs2rig_stattrak_kills)


def _on_nametag_text_changed(self, context) -> None:
    if _syncing_attachment or context is None:
        return
    target = importer.find_weapon_target(context)
    if target is not None:
        attachment_mod.update_name_tag(target, self.cs2rig_nametag_text)


def _on_c4_code_changed(self, context) -> None:
    """Rewrite the C4's LED as the code is typed."""
    if _syncing_prop or context is None:
        return
    root = props_mod.find_prop(context)
    if root is None:
        target = importer.find_weapon_target(context)
        if target is not None and props_mod.is_c4(target):
            root = target
    if root is not None:
        props_mod.update_c4_code(root, self.cs2rig_c4_code)


def _on_cable_sag_changed(self, context) -> None:
    """Re-hang the defuser's cables as the Cable Sag slider moves."""
    if _syncing_prop or context is None:
        return
    props_mod.set_defusers_sag(context, self.cs2rig_cable_sag)


def _vfx_state_from_wm(wm, weapon_key: str) -> vfx_core.VfxState:
    return vfx_core.VfxState(
        weapon_key=weapon_key,
        preset=str(wm.cs2rig_vfx_preset),
        mode=str(wm.cs2rig_vfx_mode),
        fire_frame=int(wm.cs2rig_vfx_fire_frame),
        burst_count=int(wm.cs2rig_vfx_burst_count),
        shot_phase=float(wm.cs2rig_vfx_shot_phase),
        intensity=float(wm.cs2rig_vfx_intensity),
        scale=float(wm.cs2rig_vfx_scale),
        floor_z=float(wm.cs2rig_vfx_floor_z),
        seed=int(wm.cs2rig_vfx_seed),
        suppressed=bool(wm.cs2rig_vfx_suppressed),
        muzzle_on=bool(wm.cs2rig_vfx_muzzle),
        light_on=bool(wm.cs2rig_vfx_light),
        shells_on=bool(wm.cs2rig_vfx_shells),
        tracer_on=bool(wm.cs2rig_vfx_tracer),
        smoke_on=bool(wm.cs2rig_vfx_smoke),
        fire_mode=str(wm.cs2rig_vfx_fire_mode),
        recoil_kick=bool(wm.cs2rig_vfx_recoil_kick),
    )


def _sync_vfx_controls(context) -> None:
    """Sync the Combat VFX sliders to the active weapon's stored state (zero converter I/O)."""
    global _syncing_vfx
    if context is None or getattr(context, "window_manager", None) is None:
        return
    wm = context.window_manager
    target = importer.find_weapon_target(context)
    st = combat_vfx.fx_state(target) if target is not None else None
    if st is None:
        return
    _syncing_vfx = True
    try:
        wm.cs2rig_vfx_preset = st.preset if st.preset in vfx_core.PRESETS else "authentic"
        wm.cs2rig_vfx_mode = st.mode if st.mode in (vfx_core.MODE_FREEZE, vfx_core.MODE_BURST) else vfx_core.MODE_FREEZE
        wm.cs2rig_vfx_fire_frame = max(1, int(st.fire_frame))
        wm.cs2rig_vfx_burst_count = max(1, min(vfx_core.MAX_RPM_BURST_SHOTS, int(st.burst_count)))
        wm.cs2rig_vfx_shot_phase = max(0.0, min(1.0, float(st.shot_phase)))
        wm.cs2rig_vfx_intensity = max(0.0, min(5.0, float(st.intensity)))
        wm.cs2rig_vfx_scale = max(0.2, min(3.0, float(st.scale)))
        wm.cs2rig_vfx_floor_z = float(st.floor_z)
        wm.cs2rig_vfx_seed = int(st.seed)
        wm.cs2rig_vfx_suppressed = bool(st.suppressed)
        wm.cs2rig_vfx_muzzle = bool(st.muzzle_on)
        wm.cs2rig_vfx_light = bool(st.light_on)
        wm.cs2rig_vfx_shells = bool(st.shells_on)
        wm.cs2rig_vfx_tracer = bool(st.tracer_on)
        wm.cs2rig_vfx_smoke = bool(st.smoke_on)
        valid_fm = {item[0] for item in _vfx_fire_mode_items}
        wm.cs2rig_vfx_fire_mode = st.fire_mode if st.fire_mode in valid_fm else vfx_core.FIRE_MODE_BURST3
        wm.cs2rig_vfx_recoil_kick = bool(st.recoil_kick)
    finally:
        _syncing_vfx = False


def _on_vfx_preset_changed(self, context) -> None:
    """Apply a newly selected Combat VFX preset to the controls and rebuild live if FX is active."""
    global _syncing_vfx
    if _syncing_vfx or context is None:
        return
    target = importer.find_weapon_target(context)
    root = importer.weapon_root(target) if target is not None else None
    wkey = importer.weapon_key(root) if root is not None else "ak47"
    try:
        profile = session.get().vfx_profile(wkey)
    except RuntimeError:
        profile = vfx_core.fallback_profile(wkey)
    current = _vfx_state_from_wm(self, wkey)
    updated = vfx_core.apply_preset_to_state(current, profile, str(self.cs2rig_vfx_preset))
    _syncing_vfx = True
    try:
        self.cs2rig_vfx_mode = updated.mode
        self.cs2rig_vfx_burst_count = max(1, min(vfx_core.MAX_RPM_BURST_SHOTS, updated.burst_count))
        self.cs2rig_vfx_shot_phase = updated.shot_phase
        self.cs2rig_vfx_intensity = updated.intensity
        self.cs2rig_vfx_scale = updated.scale
        self.cs2rig_vfx_suppressed = updated.suppressed
        self.cs2rig_vfx_muzzle = updated.muzzle_on
        self.cs2rig_vfx_light = updated.light_on
        self.cs2rig_vfx_shells = updated.shells_on
        self.cs2rig_vfx_tracer = updated.tracer_on
        self.cs2rig_vfx_smoke = updated.smoke_on
    finally:
        _syncing_vfx = False
    if root is not None and not importer.is_holstered_weapon(root) and combat_vfx.has_fx(root):
        try:
            combat_vfx.apply_fx(context, session.get(), root, updated)
        except Exception as exc:
            log_mod.logger.exception("updating combat VFX preset failed")
            self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update Combat VFX."


def _on_vfx_setting_changed(self, context) -> None:
    """Rebuild active Combat VFX live when any toggle or slider changes."""
    if _syncing_vfx or context is None:
        return
    target = importer.find_weapon_target(context)
    root = importer.weapon_root(target) if target is not None else None
    if root is None or importer.is_holstered_weapon(root) or not combat_vfx.has_fx(root):
        return
    wkey = importer.weapon_key(root) or "ak47"
    state = _vfx_state_from_wm(self, wkey)
    try:
        combat_vfx.apply_fx(context, session.get(), root, state)
    except Exception as exc:
        log_mod.logger.exception("updating combat VFX settings failed")
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update Combat VFX."


def _on_vfx_live_changed(self, context) -> None:
    _on_vfx_setting_changed(self, context)


def _on_vfx_fire_mode_changed(self, context) -> None:
    """Update default shot count for the chosen RPM fire mode and refresh live burst FX."""
    global _syncing_vfx
    if _syncing_vfx or context is None:
        return
    default_shots = vfx_core.default_shots_for_mode(str(self.cs2rig_vfx_fire_mode))
    _syncing_vfx = True
    try:
        self.cs2rig_vfx_burst_count = max(1, min(vfx_core.MAX_RPM_BURST_SHOTS, default_shots))
    finally:
        _syncing_vfx = False
    _on_vfx_setting_changed(self, context)


def _agent_has_posable_eyes(armature: bpy.types.Object | None) -> bool:
    """True when `armature` is a third-person agent with posable eyes (guarded for standalone Track 3)."""
    if armature is None or armature.type != "ARMATURE" or importer.is_viewmodel_arms(armature):
        return False
    fn = getattr(eyes, "has_posable_eyes", None)
    if callable(fn):
        try:
            return bool(fn(armature))
        except Exception:
            return False
    bones = armature.data.bones
    return eyes.EYE_BONES["L"] in bones and eyes.EYE_BONES["R"] in bones


def _sync_eye_controls(context) -> None:
    """Sync the 3D Eye Posing sliders to the active agent's eye state (zero I/O, guarded)."""
    global _syncing_eyes
    if context is None or getattr(context, "window_manager", None) is None:
        return
    arm = importer.find_agent_armature(context)
    if arm is None:
        return
    wm = context.window_manager
    _syncing_eyes = True
    try:
        gaze_fn = getattr(eyes, "eye_gaze", None) or getattr(eyes, "get_eye_gaze", None)
        if callable(gaze_fn):
            res = gaze_fn(arm)
            if isinstance(res, (tuple, list)) and len(res) >= 2:
                wm.cs2rig_eye_yaw = max(-35.0, min(35.0, float(res[0])))
                wm.cs2rig_eye_pitch = max(-25.0, min(25.0, float(res[1])))
        ov_fn = getattr(rig, "eye_override", None) or getattr(eyes, "eye_override", None)
        if callable(ov_fn):
            wm.cs2rig_eye_override = bool(ov_fn(arm))
    except Exception:
        pass
    finally:
        _syncing_eyes = False


def _on_eye_gaze_changed(self, context) -> None:
    """Drive the active agent's 3D eye gaze live when yaw/pitch sliders move."""
    if _syncing_eyes or context is None:
        return
    arm = importer.find_agent_armature(context)
    if arm is None:
        return
    fn = getattr(eyes, "set_eye_gaze", None)
    if not callable(fn):
        return
    yaw = float(self.cs2rig_eye_yaw)
    pitch = float(self.cs2rig_eye_pitch)
    try:
        fn(arm, yaw, pitch)
    except TypeError:
        try:
            fn(context, arm, yaw, pitch)
        except Exception as exc:
            log_mod.logger.exception("updating eye gaze failed")
            self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update eye gaze."
    except Exception as exc:
        log_mod.logger.exception("updating eye gaze failed")
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update eye gaze."


def _on_eye_override_changed(self, context) -> None:
    """Toggle whether 3D eye posing stays active over a playing game clip."""
    if _syncing_eyes or context is None:
        return
    arm = importer.find_agent_armature(context)
    if arm is None:
        return
    fn = getattr(rig, "set_eye_override", None) or getattr(eyes, "set_eye_override", None)
    if not callable(fn):
        return
    on = bool(self.cs2rig_eye_override)
    try:
        fn(arm, on)
    except TypeError:
        try:
            fn(context, arm, on)
        except Exception as exc:
            log_mod.logger.exception("updating eye clip override failed")
            self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update eye override."
    except Exception as exc:
        log_mod.logger.exception("updating eye clip override failed")
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update eye override."


def _sync_nla_layer_controls(context) -> None:
    """Sync the NLA body-layer influence slider to the active agent's layered strips (guarded)."""
    global _syncing_nla
    if context is None or getattr(context, "window_manager", None) is None:
        return
    arm = importer.find_agent_armature(context)
    if arm is None:
        return
    fn = getattr(nla, "layer_influence", None)
    if not callable(fn):
        return
    _syncing_nla = True
    try:
        val = fn(arm)
        if val is not None:
            context.window_manager.cs2rig_nla_layer_influence = max(0.0, min(1.0, float(val)))
    except Exception:
        pass
    finally:
        _syncing_nla = False


def _on_nla_layer_influence_changed(self, context) -> None:
    """Adjust the blend influence of active upper/lower-body NLA layers live."""
    if _syncing_nla or context is None:
        return
    arm = importer.find_agent_armature(context)
    if arm is None:
        return
    inf = max(0.0, min(1.0, float(self.cs2rig_nla_layer_influence)))
    fn = getattr(nla, "set_layer_influence", None)
    if callable(fn):
        try:
            fn(arm, inf)
        except TypeError:
            try:
                fn(arm, str(self.cs2rig_nla_mask), inf)
            except Exception as exc:
                log_mod.logger.exception("updating NLA layer influence failed")
                self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update layer influence."
        except Exception as exc:
            log_mod.logger.exception("updating NLA layer influence failed")
            self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update layer influence."
        return
    strips_fn = getattr(nla, "layer_strips", None)
    if callable(strips_fn):
        try:
            for strip in strips_fn(arm):
                strip.use_animated_influence = False
                strip.influence = inf
        except Exception:
            pass


def _util_state_from_wm(wm, fx_type: str | None = None, *, base: wf_core.UtilityFxState | None = None) -> wf_core.UtilityFxState:
    key = fx_type or str(getattr(wm, "cs2rig_util_fx_kind", "smoke_grenade") or "smoke_grenade")
    spec = wf_core.UTILITY_SPECS.get(key, wf_core.UTILITY_SPECS["smoke_grenade"])
    return wf_core.UtilityFxState(
        fx_type=spec.key,
        mode=str(getattr(wm, "cs2rig_util_fx_mode", wf_core.MODE_FREEZE) or wf_core.MODE_FREEZE),
        start_frame=max(1, int(getattr(wm, "cs2rig_util_start_frame", 1))),
        phase=float(getattr(wm, "cs2rig_util_phase", spec.default_phase)),
        scale=float(getattr(wm, "cs2rig_util_scale", 1.0)),
        radius=base.radius if base is not None else spec.default_radius,
        density=base.density if base is not None else spec.default_density,
        intensity=float(getattr(wm, "cs2rig_util_intensity", spec.default_intensity)),
        smoke_style=str(getattr(wm, "cs2rig_util_smoke_style", wf_core.SMOKE_STYLE_VOLUMETRIC) or wf_core.SMOKE_STYLE_VOLUMETRIC),
        team_tint=str(getattr(wm, "cs2rig_util_smoke_tint", wf_core.TEAM_TINT_NEUTRAL) or wf_core.TEAM_TINT_NEUTRAL),
        light_on=base.light_on if base is not None else True,
        dissipate=base.dissipate if base is not None else False,
        reactive_agents=bool(getattr(wm, "cs2rig_util_reactive_agents", True)),
        seed=int(getattr(wm, "cs2rig_util_seed", 0)),
    )


def _sync_world_fx_controls(context, root: bpy.types.Object | None = None) -> None:
    """Sync Utility FX sliders to the selected utility FX root (zero converter I/O)."""
    global _syncing_world_fx
    if context is None or getattr(context, "window_manager", None) is None:
        return
    target = root if root is not None else world_fx.utility_fx_root(getattr(context, "active_object", None))
    st = world_fx.utility_fx_state(target) if target is not None else None
    if st is None:
        return
    wm = context.window_manager
    _syncing_world_fx = True
    try:
        wm.cs2rig_util_fx_kind = st.fx_type if st.fx_type in wf_core.UTILITY_SPECS else "smoke_grenade"
        wm.cs2rig_util_fx_mode = st.mode if st.mode in (wf_core.MODE_FREEZE, wf_core.MODE_ANIMATED) else wf_core.MODE_FREEZE
        wm.cs2rig_util_smoke_style = st.smoke_style if st.smoke_style in (wf_core.SMOKE_STYLE_VOLUMETRIC, wf_core.SMOKE_STYLE_SPRITE) else wf_core.SMOKE_STYLE_VOLUMETRIC
        wm.cs2rig_util_smoke_tint = st.team_tint if st.team_tint in wf_core.SMOKE_TINT_COLORS else wf_core.TEAM_TINT_NEUTRAL
        wm.cs2rig_util_reactive_agents = bool(st.reactive_agents)
        wm.cs2rig_util_phase = max(0.0, min(1.0, float(st.phase)))
        wm.cs2rig_util_start_frame = max(1, int(st.start_frame))
        wm.cs2rig_util_intensity = max(0.05, min(6.0, float(st.intensity)))
        wm.cs2rig_util_scale = max(0.15, min(5.0, float(st.scale)))
        wm.cs2rig_util_seed = int(st.seed)
    finally:
        _syncing_world_fx = False


def _on_util_fx_field_changed(self, context, field_name: str, value) -> None:
    """Update ONLY `field_name` on the selected Utility FX root so stale sliders never clobber other fields."""
    if _syncing_world_fx or context is None:
        return
    root = world_fx.utility_fx_root(getattr(context, "active_object", None))
    if root is None:
        return
    existing = world_fx.utility_fx_state(root)
    if existing is not None:
        state = dc_replace(existing, **{field_name: value})
    else:
        state = _util_state_from_wm(self)
    try:
        sess = session.get()
    except RuntimeError:
        sess = None
    try:
        world_fx.update_utility_fx(context, sess, root, state)
        _sync_world_fx_controls(context, root=root)
    except Exception as exc:
        log_mod.logger.exception("updating utility FX settings failed")
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update Utility FX."


def _on_util_fx_setting_changed(self, context) -> None:
    """Fallback rebuild callback when no single field name is specified."""
    if _syncing_world_fx or context is None:
        return
    root = world_fx.utility_fx_root(getattr(context, "active_object", None))
    if root is None:
        return
    existing = world_fx.utility_fx_state(root)
    state = _util_state_from_wm(self, fx_type=existing.fx_type if existing is not None else None, base=existing)
    try:
        sess = session.get()
    except RuntimeError:
        sess = None
    try:
        world_fx.update_utility_fx(context, sess, root, state)
    except Exception as exc:
        log_mod.logger.exception("updating utility FX settings failed")
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update Utility FX."


_MSGBUS_OWNER = object()


def _on_active_object_changed() -> None:
    """Sync Utility FX, Combat VFX & per-lamp controls whenever the active object changes."""
    context = bpy.context
    if context is None or getattr(context, "window_manager", None) is None:
        return
    active = getattr(context, "active_object", None)
    if active is not None and world_fx.utility_fx_root(active) is not None:
        _sync_world_fx_controls(context)
    if active is not None and importer.weapon_root(active) is not None:
        _sync_vfx_controls(context)
    if active is not None and importer.find_agent_armature(context) is not None:
        _sync_eye_controls(context)
        _sync_nla_layer_controls(context)
    if active is not None and _selected_map_lamp(context) is not None:
        _sync_lamp_controls(context)


def _subscribe_selection_msgbus() -> None:
    bpy.msgbus.clear_by_owner(_MSGBUS_OWNER)
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.LayerObjects, "active"),
        owner=_MSGBUS_OWNER,
        args=(),
        notify=_on_active_object_changed,
    )


def _weather_state_from_wm(wm, *, base: wf_core.WeatherState | None = None) -> wf_core.WeatherState:
    wtype = str(getattr(wm, "cs2rig_weather_kind", "rain") or "rain")
    spec = wf_core.WEATHER_SPECS.get(wtype, wf_core.WEATHER_SPECS["rain"])
    return wf_core.WeatherState(
        weather_type=spec.key,
        freeze_mode=bool(getattr(wm, "cs2rig_weather_freeze", False)),
        phase=base.phase if base is not None else 0.25,
        intensity=float(getattr(wm, "cs2rig_weather_intensity", spec.default_intensity)),
        density=spec.default_density,
        wind_speed=float(getattr(wm, "cs2rig_weather_wind_speed", spec.default_wind_speed)),
        wind_angle=float(getattr(wm, "cs2rig_weather_wind_angle", spec.default_wind_angle)),
        particle_size=float(getattr(wm, "cs2rig_weather_drop_size", spec.default_particle_size)),
        bounds_radius=float(getattr(wm, "cs2rig_weather_bounds", spec.default_bounds_radius)),
        bounds_height=base.bounds_height if base is not None else spec.default_bounds_height,
        floor_z=base.floor_z if base is not None else 0.0,
        color=spec.default_color,
        anisotropy=spec.default_anisotropy,
        splashes=spec.default_splashes,
        auto_wetness=bool(getattr(wm, "cs2rig_weather_auto_wet", spec.default_auto_wetness)),
        affect_characters=bool(getattr(wm, "cs2rig_weather_affect_chars", True)),
        seed=base.seed if base is not None else 0,
    )


def _sync_weather_controls(context) -> None:
    """Sync Weather controls and Character/Weapon surface weather sliders (zero I/O)."""
    global _syncing_weather
    if context is None or getattr(context, "window_manager", None) is None or getattr(context, "scene", None) is None:
        return
    wm = context.window_manager
    st = world_fx.weather_state(context.scene)
    char_rain, char_snow = weather_coat.get_surface_weather(context.scene)
    _syncing_weather = True
    try:
        wm.cs2rig_char_rain = char_rain
        wm.cs2rig_char_snow = char_snow
        if st is not None:
            wm.cs2rig_weather_kind = st.weather_type if st.weather_type in wf_core.WEATHER_SPECS else "rain"
            wm.cs2rig_weather_intensity = max(0.05, min(5.0, float(st.intensity)))
            wm.cs2rig_weather_wind_speed = max(0.0, min(20.0, float(st.wind_speed)))
            wm.cs2rig_weather_wind_angle = float(st.wind_angle) % 360.0
            wm.cs2rig_weather_drop_size = max(0.2, min(4.0, float(st.particle_size)))
            wm.cs2rig_weather_bounds = max(2.0, min(80.0, float(st.bounds_radius)))
            wm.cs2rig_weather_freeze = bool(st.freeze_mode)
            wm.cs2rig_weather_auto_wet = bool(st.auto_wetness)
            wm.cs2rig_weather_affect_chars = bool(st.affect_characters)
    finally:
        _syncing_weather = False


def _on_surface_weather_changed(self, context) -> None:
    """Update live Character & Weapon Rain Droplets / Snow Dusting shaders."""
    if _syncing_weather or context is None or getattr(context, "scene", None) is None:
        return
    try:
        weather_coat.apply_surface_weather(
            context.scene,
            rain=float(self.cs2rig_char_rain),
            snow=float(self.cs2rig_char_snow),
        )
    except Exception as exc:
        log_mod.logger.exception("updating character surface weather failed")
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update Surface Weather."


def _on_weather_kind_changed(self, context) -> None:
    """Load default parameters for the chosen weather kind and update live if weather is active."""
    global _syncing_weather
    if _syncing_weather or context is None or getattr(context, "scene", None) is None:
        return
    spec = wf_core.WEATHER_SPECS.get(str(self.cs2rig_weather_kind), wf_core.WEATHER_SPECS["rain"])
    _syncing_weather = True
    try:
        self.cs2rig_weather_intensity = spec.default_intensity
        self.cs2rig_weather_wind_speed = spec.default_wind_speed
        self.cs2rig_weather_wind_angle = spec.default_wind_angle
        self.cs2rig_weather_drop_size = spec.default_particle_size
        self.cs2rig_weather_bounds = spec.default_bounds_radius
        self.cs2rig_weather_auto_wet = spec.default_auto_wetness
    finally:
        _syncing_weather = False
    if world_fx.has_weather(context.scene):
        _on_weather_setting_changed(self, context)


def _on_weather_setting_changed(self, context) -> None:
    """Update the active scene Weather system live when any slider changes."""
    if _syncing_weather or context is None or getattr(context, "scene", None) is None:
        return
    if not world_fx.has_weather(context.scene):
        return
    existing = world_fx.weather_state(context.scene)
    state = _weather_state_from_wm(self, base=existing)
    try:
        world_fx.apply_weather(context, state)
        _sync_weather_controls(context)
        _sync_live_controls(context)
    except Exception as exc:
        log_mod.logger.exception("updating weather settings failed")
        self.cs2rig_error = str(exc).splitlines()[0] if str(exc) else "Could not update Weather."


def _prop_category_for_key(key: str) -> str:
    spec = props_core.spec_for(key)
    if spec is not None and props_core.is_chicken_prop(spec):
        return "chickens"
    return "utility"


def _prop_enum(self, context):
    if not _prop_items:
        return [("NONE", "No props", "Read the game files to list the CS2 utility models")]
    # In the 3D Viewport N-panel, filter the Prop dropdown cleanly by the 2-button category toggle;
    # keep all 16 identifiers valid for headless/scripted assignment.
    if context is not None and getattr(context, "area", None) is not None and context.area.type == "VIEW_3D":
        cat = str(getattr(self, "cs2rig_prop_category", "utility") or "utility")
        if cat == "chickens" and _prop_chicken_items:
            return _prop_chicken_items
        if cat == "utility" and _prop_utility_items:
            return _prop_utility_items
    return _prop_items


def _chicken_skin_enum(self, context):
    prop_key = str(getattr(self, "cs2rig_prop", "") or "")
    items: list[tuple[str, str, str]] = [("DEFAULT", "Default", "Use the breed's default CS2 skin")]
    items.extend(_chicken_skins_by_breed.get(prop_key, ()))
    _chicken_skin_enum_items[:] = items
    return _chicken_skin_enum_items


def _on_prop_category_changed(self, context) -> None:
    global _syncing_prop
    if _syncing_prop:
        return
    cat = str(getattr(self, "cs2rig_prop_category", "utility") or "utility")
    target_items = _prop_chicken_items if cat == "chickens" else _prop_utility_items
    if not target_items:
        return
    valid = {item[0] for item in target_items}
    _syncing_prop = True
    try:
        if getattr(self, "cs2rig_prop", "") not in valid:
            self.cs2rig_prop = target_items[0][0]
        self.cs2rig_chicken_skin = "DEFAULT"
    finally:
        _syncing_prop = False


def _on_prop_changed(self, context) -> None:
    global _syncing_prop
    if _syncing_prop:
        return
    key = str(getattr(self, "cs2rig_prop", "") or "")
    _syncing_prop = True
    try:
        want_cat = _prop_category_for_key(key)
        if getattr(self, "cs2rig_prop_category", "utility") != want_cat:
            self.cs2rig_prop_category = want_cat
        self.cs2rig_chicken_skin = "DEFAULT"
    finally:
        _syncing_prop = False


def _sync_prop_controls(context) -> None:
    """Point the Props dropdown, C4 code and Cable Sag slider at the prop being acted on."""
    global _syncing_prop
    if context is None:
        return
    wm = context.window_manager
    root = props_mod.find_prop(context)
    _syncing_prop = True
    try:
        if root is None:
            target = importer.find_weapon_target(context)
            if target is not None and props_mod.is_c4(target):
                wm.cs2rig_c4_code = props_mod.c4_code(target)
            return
        key = props_mod.prop_key(root)
        wm.cs2rig_prop_category = _prop_category_for_key(key)
        _choose(wm, "cs2rig_prop", key, _prop_items)
        if key == "c4":
            wm.cs2rig_c4_code = props_mod.c4_code(root)
        elif key == props_mod.DEFUSER_KEY:
            wm.cs2rig_cable_sag = props_mod.defuser_sag(root)
        elif _chicken_skins_by_breed.get(key):
            skin_key = props_mod.chicken_skin_key(root)
            valid_skins = {"DEFAULT", *(item[0] for item in _chicken_skins_by_breed.get(key, ()))}
            wm.cs2rig_chicken_skin = skin_key if skin_key in valid_skins else "DEFAULT"
    finally:
        _syncing_prop = False


def _on_pov_preset_changed(self, context) -> None:
    """Apply a Classic or Desktop viewmodel preset live to the active first-person rig."""
    global _syncing_pov
    if _syncing_pov or context is None or context.scene is None:
        return
    preset = self.cs2rig_pov_preset
    if preset in ("classic", "desktop"):
        p = vm_core.get_preset(preset)
        _syncing_pov = True
        try:
            self.cs2rig_pov_fov = p.fov
            self.cs2rig_pov_offset_x, self.cs2rig_pov_offset_y, self.cs2rig_pov_offset_z = p.offset
        finally:
            _syncing_pov = False
    armature = importer.find_viewmodel_arms(context)
    if armature is not None:
        viewmodel.apply_pov_settings(
            armature,
            preset,
            self.cs2rig_pov_fov,
            self.cs2rig_pov_offset_x,
            self.cs2rig_pov_offset_y,
            self.cs2rig_pov_offset_z,
        )


def _on_pov_slider_changed(self, context) -> None:
    """Update POV camera FOV and arms offset live when the user adjusts a slider."""
    global _syncing_pov
    if _syncing_pov or context is None or context.scene is None:
        return
    detected = vm_core.detect_preset(
        self.cs2rig_pov_fov,
        self.cs2rig_pov_offset_x,
        self.cs2rig_pov_offset_y,
        self.cs2rig_pov_offset_z,
    )
    if self.cs2rig_pov_preset != detected:
        _syncing_pov = True
        try:
            self.cs2rig_pov_preset = detected
        finally:
            _syncing_pov = False
    armature = importer.find_viewmodel_arms(context)
    if armature is not None:
        viewmodel.apply_pov_settings(
            armature,
            detected,
            self.cs2rig_pov_fov,
            self.cs2rig_pov_offset_x,
            self.cs2rig_pov_offset_y,
            self.cs2rig_pov_offset_z,
        )


def _cancel_jobs() -> None:
    """Stop every running job, so no converter or background Blender outlives Blender."""
    for job in (_map_job, _preview_job, _glove_job, _finish_job):
        if job is not None:
            job.cancel()
    fx_previews.cancel_all()
    proc.kill_all()


def _remember_error(context, message: str) -> None:
    """Keep the last failure in the panel, where it stays readable after the status bar clears."""
    wm = getattr(context, "window_manager", None)
    if wm is not None and hasattr(wm, "cs2rig_error"):
        wm.cs2rig_error = message.splitlines()[0]


def _clear_error(context) -> None:
    wm = getattr(context, "window_manager", None)
    if wm is not None and getattr(wm, "cs2rig_error", ""):
        wm.cs2rig_error = ""


def _report_error(operator, context, message: str) -> None:
    """Report an error in Blender and keep it in the panel until the next successful step."""
    _remember_error(context, message)
    operator.report({"ERROR"}, message)


_PRESS_REFRESH = [("NONE", "Read Game Files first", "Read the lists from the game first")]


def _reports_errors(execute):
    """Show a failed step as an error in Blender and in the panel, instead of a traceback, and write each run to the log."""

    @functools.wraps(execute)
    def wrapper(self, context):
        started = time.monotonic()
        try:
            result = execute(self, context)
        except (RuntimeError, OSError, loadouts_core.LoadoutError) as exc:  # setup, converter, download, import, loadout and file problems
            log_mod.logger.error("%s failed: %s (%s)", _op_name(self), exc, _selection(context, _op_name(self)))
            _report_error(self, context, str(exc))
            return {"CANCELLED"}
        except Exception:
            log_mod.logger.exception("%s stopped with an unexpected error (%s)", _op_name(self), _selection(context, _op_name(self)))
            _remember_error(context, f"{_op_name(self)} stopped with an unexpected error.")
            raise
        log_mod.logger.info("%s %s in %.1f s", _op_name(self), ", ".join(sorted(result)).lower(), time.monotonic() - started)
        _clear_error(context)
        return result

    return wrapper


def _op_name(operator) -> str:
    """cs2rig.apply_skin rather than the CS2RIG_OT_apply_skin Blender stores once registered."""
    prefix, _, name = operator.bl_idname.partition("_OT_")
    return f"{prefix.lower()}.{name}" if name else operator.bl_idname


def _selection(context, operator) -> str:
    """What was chosen in the panel for this step, for the log."""
    wm = context.window_manager
    names = ("map",) if "map" in operator else ("agent", "weapon", "skin", "glove", "clip")
    chosen = []
    for name in names:
        value = getattr(wm, f"cs2rig_{name}", "")
        if value and value != "NONE":
            chosen.append(f"{name} {value}")
            if name == "skin":
                chosen.append(f"wear {wm.cs2rig_wear:.2f} seed {wm.cs2rig_seed}")
    return ", ".join(chosen) or "nothing chosen"


def _addon_version() -> str:
    try:
        with open(Path(__file__).with_name("blender_manifest.toml"), "rb") as handle:
            return tomllib.load(handle).get("version", "?")
    except (OSError, tomllib.TOMLDecodeError):
        return "?"


def _log_dir_setting() -> Path | None:
    addon = bpy.context.preferences.addons.get(__package__)
    value = addon.preferences.log_dir if addon else ""
    return Path(bpy.path.abspath(value)) if value else None


def _start_log() -> None:
    log_mod.configure(_log_dir_setting())
    log_mod.logger.info(
        "CS2 Rigs %s, Blender %s, %s %s", _addon_version(), bpy.app.version_string, platform.system(), platform.release()
    )


def _building() -> maps.BuildJob | None:
    """The map build in progress. A finished job whose operator went away (a file was loaded) does not count."""
    return _map_job if _map_job is not None and _map_job.running else None


def _held_weapon(armature: bpy.types.Object | None) -> catalog_mod.Weapon | None:
    return _weapons.get(importer.held_weapon_key(armature)) if armature else None


def _active_weapon(target: bpy.types.Object | None) -> catalog_mod.Weapon | None:
    return _weapons.get(importer.weapon_key(target)) if target is not None else None


def _skin_enum(self, context):
    """Finishes for the active weapon (held by an agent or standalone)."""
    target = importer.find_weapon_target(context)
    key = importer.weapon_key(target) if target is not None else ""
    if key not in _skin_items:
        offered = skins_mod.kits_for(list(_kits.values()), skins_mod.item_name(key))
        _skin_items[key] = [
            (kit.name, kit.label, f"{kit.rarity.title()} finish" if kit.rarity else "Finish")
            for kit in offered
            if kit.name in _paintable
        ]
    return _skin_items[key] or [("NONE", "No finishes", "This weapon has no finish that can be shown")]


def _glove_enum(self, context):
    return _glove_items or [("NONE", "No gloves", "Read the game files to list the glove finishes")]


def _preset_enum(self, context):
    names = loadouts.preset_store().names()
    items = [("NONE", "No preset", "Choose a saved loadout to apply")]
    items += [(name, name, "A saved loadout") for name in names]
    return items


def _fill_clips(context: bpy.types.Context) -> None:
    """List the clips to choose from: viewmodel clips for a first-person rig, world clips for a third-person agent."""
    wm = context.window_manager
    clips = wm.cs2rig_clips
    clips.clear()
    rig_target = importer.find_character_rig(context)
    if importer.is_viewmodel_arms(rig_target):
        paths = [catalog_mod.CLIP_PREFIX + label for label in _clip_labels]
        weapon = _held_weapon(rig_target) if wm.cs2rig_match_clips else None
        labels = [catalog_mod.clip_label(path) for path in vm_core.clips_for_fp_weapon(paths, weapon)]
    elif wm.cs2rig_match_clips:
        paths = [catalog_mod.CLIP_PREFIX + label for label in _clip_labels]
        weapon = _held_weapon(rig_target)
        labels = [catalog_mod.clip_label(path) for path in catalog_mod.clips_for_weapon(paths, weapon)]
    else:
        labels = _clip_labels
    for label in labels:
        clips.add().name = label
    if wm.cs2rig_clip and wm.cs2rig_clip not in clips:
        wm.cs2rig_clip = ""  # hidden by the filter, so Load Clip must not load it


def _fill_lists(context: bpy.types.Context, current: session.Session) -> None:
    """Read the agent, weapon, finish, glove, clip and map lists. Instant once the game files have been read."""
    _patch_slot_cache.clear()
    _patch_slot_items.clear()
    data = current.catalog()
    # The props are read while the package listing is still in memory, so the first
    # refresh does not read the whole package a second time.
    _fill_props(context, current)
    agents = catalog_mod.catalog_agents(data)
    _agents.clear()
    _agents.update({agent.key: agent for agent in agents})
    _agent_shorts.clear()
    _agent_shorts.update(zip((agent.key for agent in agents), catalog_mod.short_names([a.name or a.label for a in agents])))
    _agent_items[:] = [
        (agent.key, f"{agent.side}  {_agent_shorts[agent.key]}", agent.name or f"{agent.side} agent") for agent in agents
    ]
    _weapons.clear()
    _weapons.update({weapon.key: weapon for weapon in catalog_mod.catalog_weapons(data)})
    _weapon_items[:] = [
        (weapon.key, weapon.name or weapon.label, _KIND_LABELS.get(weapon.kind, "Weapon")) for weapon in _weapons.values()
    ]
    _maps.clear()
    for game_map in catalog_mod.maps_in(current.install.maps_dir):
        _maps[game_map.name] = game_map
    ws_dir = getattr(current.install, "workshop_dir", None)
    if ws_dir is not None and ws_dir.is_dir():
        try:
            for ws_map in catalog_mod.workshop_maps_from_dir(ws_dir):
                if ws_map.name not in _maps:
                    _maps[ws_map.name] = ws_map
        except Exception as exc:
            log_mod.logger.warning("scanning Steam Workshop maps failed: %s", exc)
    _map_items[:] = [
        (
            m.name,
            f"{m.name}  (workshop)" if m.source == "workshop" else (f"{m.name}  (backdrop)" if m.is_backdrop else m.name),
            f"Steam Workshop map ({m.workshop_id})" if m.source == "workshop" else ("Backdrop scene" if m.is_backdrop else "Playable map"),
        )
        for m in _maps.values()
    ]
    _clip_labels[:] = [catalog_mod.clip_label(clip) for clip in sorted(data.get("clips", []), key=catalog_mod.clip_order)]
    _kits.clear()
    _kits.update({kit.name: kit for kit in current.skins()})
    try:
        current.defindexes()  # the !gen item table, read once and cached with the other catalogues
    except (RuntimeError, OSError) as exc:
        log_mod.logger.warning("listing item defindexes failed: %s", exc)
    _paintable.clear()
    _paintable.update(kit.name for kit in _kits.values() if current.can_apply(kit))
    _skin_items.clear()
    _glove_items[:] = [
        (kit.name, gloves_mod.label(kit), f"{kit.rarity.title()} finish" if kit.rarity else "Glove finish")
        for kit in gloves_mod.glove_kits(_kits.values())
        if kit.name in _paintable
    ]
    _fill_stickers(context, current.stickers())
    _fill_charms(context, current.charms())
    _fill_patches(context, current.patches())
    _fill_hdri(current)
    _fill_clips(context)
    try:
        mapnav.ensure_scene_spots(context, current)
    except Exception:
        log_mod.logger.exception("reading the map locations after filling the lists failed")


def _fill_hdri(current: session.Session) -> None:
    """List CS2 skies, curated direct EXRs, optional map-VPK skies, and custom user HDRIs."""
    try:
        skies = current.hdris()
    except (RuntimeError, OSError) as exc:  # the rest of the panel still works without skies
        log_mod.logger.warning("listing the CS2 skies failed: %s", exc)
        return
    _hdri_skies.clear()
    _hdri_skies.update({sky.key: sky for sky in skies})
    _hdri_items[:] = [
        (
            sky.key,
            sky.label,
            (
                sky.file_path
                if sky.source_kind == "file"
                else (sky.texture or sky.material) + (f", the sky {sky.map} uses" if sky.map else "")
            ),
        )
        for sky in skies
    ]


def _fill_props(context: bpy.types.Context, current: session.Session) -> None:
    """List the utility models and CS2 chicken skins the game ships."""
    try:
        found = props_mod.available_props(current)
    except (RuntimeError, OSError) as exc:  # the rest of the panel still works without props
        log_mod.logger.warning("listing the CS2 utility props failed: %s", exc)
        return
    _prop_items[:] = [(prop.key, prop.label, prop.model) for prop in found]
    _prop_utility_items[:] = [(prop.key, prop.label, prop.model) for prop in found if props_core.is_utility_prop(prop)]
    _prop_chicken_items[:] = [(prop.key, prop.label, prop.model) for prop in found if props_core.is_chicken_prop(prop)]

    _chicken_skins.clear()
    _chicken_skins_by_breed.clear()
    try:
        skins = props_mod.available_chicken_skins(current)
    except (RuntimeError, OSError) as exc:
        log_mod.logger.warning("listing the CS2 chicken skins failed: %s", exc)
        skins = []
    for skin in skins:
        _chicken_skins[skin.key] = skin
        _chicken_skins_by_breed.setdefault(skin.breed_key, []).append(
            (skin.key, skin.short_label, skin.material_path)
        )

    if context is not None:
        wm = context.window_manager
        wm.cs2rig_prop_category = "utility"
        _choose(wm, "cs2rig_prop", "c4", _prop_items)
        wm.cs2rig_chicken_skin = "DEFAULT"


def _fill_stickers(context: bpy.types.Context, sticker_list: list[stickers_mod.StickerKit]) -> None:
    """Populate the searchable sticker collection for prop_search."""
    wm = context.window_manager
    coll = wm.cs2rig_stickers
    coll.clear()
    _stickers_by_search.clear()
    _stickers_by_material.clear()
    _sticker_search_by_material.clear()

    label_counts: dict[str, int] = {}
    for kit in sticker_list:
        label_counts[kit.label] = label_counts.get(kit.label, 0) + 1

    for kit in sticker_list:
        display = f"{kit.label} [{kit.id}]" if label_counts[kit.label] > 1 else kit.label
        _stickers_by_search[display] = kit
        _stickers_by_material[kit.material] = kit
        _sticker_search_by_material[kit.material] = display
        coll.add().name = display


def _agent_short(key: str) -> str:
    """The agent's name as it fits a dropdown."""
    agent = _agents.get(key)
    return _agent_shorts.get(key) or (agent.label if agent is not None else key.rsplit("/", 1)[-1])


def _agent_title(armature: bpy.types.Object) -> str:
    """'B Squadron Officer (CT)', for the main panel and the Agent header."""
    key = armature.get(importer.AGENT_KEY_PROP, "")
    agent = _agents.get(key)
    if agent is None:
        return armature.name.removesuffix(".skeleton")
    return f"{_agent_short(key)} ({agent.side})" if agent.side != "Other" else _agent_short(key)


def _weapon_title(weapon: catalog_mod.Weapon | None) -> str:
    if weapon is None:
        return "the held weapon"
    return weapon.name or weapon.label


def _standalone_title(root: bpy.types.Object) -> str:
    weapon = _active_weapon(root)
    if weapon is not None:
        return weapon.name or weapon.label
    return root.name.removesuffix(".weapon")


def _choose(wm, name: str, value, items) -> None:
    """Point a dropdown at `value` when it is one of its items."""
    if value and value in {item[0] for item in items}:
        setattr(wm, name, value)


def _sync_hdri_controls(context: bpy.types.Context) -> None:
    """Point the HDRI dropdown and sliders at the CS2 sky the scene is using."""
    global _syncing_hdri
    if context is None or not hdri.has_hdri(context.scene):
        return
    wm = context.window_manager
    _syncing_hdri = True
    try:
        _choose(wm, "cs2rig_hdri", hdri.key(context.scene.world), _hdri_items)
        wm.cs2rig_hdri_strength = hdri.strength(context.scene)
        wm.cs2rig_hdri_rotation = hdri.rotation_offset(context.scene)
        wm.cs2rig_hdri_temperature = hdri.temperature(context.scene)
        _choose(wm, "cs2rig_hdri_bg_mode", hdri.bg_mode(context.scene), _hdri_bg_mode_items)
        wm.cs2rig_hdri_bg_blur = hdri.bg_blur(context.scene)
        wm.cs2rig_hdri_bg_color = hdri.bg_color(context.scene)
    finally:
        _syncing_hdri = False


def _sync_studio_controls(context: bpy.types.Context) -> None:
    """Point the Studio sliders and dropdowns at the active studio collection."""
    global _syncing_studio
    if context is None or not studio.has_studio(context.scene):
        return
    wm = context.window_manager
    scene = context.scene
    _syncing_studio = True
    try:
        _choose(wm, "cs2rig_studio_preset", studio.studio_preset(scene), _studio_preset_items)
        mode = studio.studio_backdrop_mode(scene)
        _choose(wm, "cs2rig_studio_backdrop_mode", mode, _studio_backdrop_mode_items)
        wm.cs2rig_studio_backdrop = mode != "off"
        wm.cs2rig_studio_backdrop_color = studio.studio_backdrop_color(scene)
        wm.cs2rig_studio_floor_roughness = studio.studio_floor_roughness(scene)
        wm.cs2rig_studio_exposure = studio.studio_exposure(scene)
        wm.cs2rig_studio_rig_rotation = studio.studio_rig_rotation(scene)
        ks, fs, rs = studio.studio_light_scales(scene)
        wm.cs2rig_studio_key_scale = ks
        wm.cs2rig_studio_fill_scale = fs
        wm.cs2rig_studio_rim_scale = rs
        _choose(wm, "cs2rig_studio_framing", studio.studio_framing(scene), _studio_framing_items)
        wm.cs2rig_studio_focal = studio.studio_focal_length(scene)
        dof_on, dof_fstop = studio.studio_dof(scene)
        wm.cs2rig_studio_dof = dof_on
        wm.cs2rig_studio_dof_fstop = dof_fstop
        _choose(wm, "cs2rig_studio_turntable_mode", studio.studio_turntable_mode(scene), _studio_turntable_mode_items)
        wm.cs2rig_studio_turntable_cw = studio.studio_turntable_clockwise(scene)
    finally:
        _syncing_studio = False


def _sync_to_scene(context: bpy.types.Context) -> None:
    """Point the panel at what the scene has: studio settings, HDRI, agent/FP rig, weapon, finish, gloves and clip."""
    global _syncing_pov
    wm = context.window_manager
    if studio.has_studio(context.scene):
        _sync_studio_controls(context)
    if hdri.has_hdri(context.scene):
        _sync_hdri_controls(context)
    armature = importer.find_character_rig(context)
    if armature is not None:
        _choose(wm, "cs2rig_agent", armature.get(importer.AGENT_KEY_PROP), _agent_items)
        _fill_clips(context)  # the clips depend on the rig type and held weapon
        nla.sync_in_place(armature)
        if importer.is_viewmodel_arms(armature):
            preset, fov, ox, oy, oz = viewmodel.read_pov_settings(armature)
            _syncing_pov = True
            try:
                _choose(wm, "cs2rig_pov_preset", preset, _pov_preset_items)
                wm.cs2rig_pov_fov = fov
                wm.cs2rig_pov_offset_x, wm.cs2rig_pov_offset_y, wm.cs2rig_pov_offset_z = ox, oy, oz
            finally:
                _syncing_pov = False
        glove = gloves.worn_glove_settings(armature)
        if glove is not None:
            _choose(wm, "cs2rig_glove", glove[0], _glove_items)
            wm.cs2rig_glove_wear, wm.cs2rig_glove_seed = glove[1], glove[2]
        action = armature.animation_data.action if armature.animation_data else None
        clip = action.get(importer.CLIP_KEY_PROP) if action is not None else None
        if clip and catalog_mod.clip_label(clip) in wm.cs2rig_clips:
            wm.cs2rig_clip = catalog_mod.clip_label(clip)
        if not importer.is_viewmodel_arms(armature):
            _sync_eye_controls(context)
            _sync_nla_layer_controls(context)
    target = importer.find_weapon_target(context)
    if target is not None:
        _choose(wm, "cs2rig_weapon", importer.weapon_key(target), _weapon_items)
        skin = paint.worn_skin_settings(target)
        if skin is not None:
            _choose(wm, "cs2rig_skin", skin[0], _skin_enum(None, context))
            wm.cs2rig_wear, wm.cs2rig_seed = skin[1], skin[2]
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)
        _sync_vfx_controls(context)
    elif armature is not None:
        _sync_attachment_controls(context)
    if props_mod.find_prop(context) is not None:
        _sync_prop_controls(context)
    maplive_mod.validate(context.scene)
    maplive_mod.sync_lightmaps(context.scene)
    _sync_live_controls(context)
    _sync_world_fx_controls(context)
    _sync_weather_controls(context)


@bpy.app.handlers.persistent
def _on_file_loaded(*_args) -> None:
    """After a file opens, relink maps and fill the lists from the cache when it is already there."""
    global _glove_job, _finish_job
    _subscribe_selection_msgbus()
    _patch_slot_cache.clear()
    _patch_slot_items.clear()
    _invalidate_thumbnail_count()
    maps.invalidate_ui_caches()
    if _glove_job is not None and _glove_job.cancelled and not _glove_job.busy:
        _glove_job = None
    if _finish_job is not None and _finish_job.cancelled and not _finish_job.busy:
        _finish_job = None
    context = bpy.context
    try:
        relinked = maps.relink_linked_maps(session.cache_root() / "maps")
        if relinked:
            log_mod.logger.info("relinked %d map(s) to the maps folder", relinked)
        mapcrop_mod.reconcile_live_state(context.scene)
        lists_ready = bool(_agent_items)
        if not lists_ready and session.setup_problem() is None:
            current = session.get()
            if current.has_lists():
                _fill_lists(context, current)
                lists_ready = True
        if lists_ready:
            _sync_to_scene(context)
        else:
            armature = importer.find_character_rig(context)
            if armature is not None:
                nla.sync_in_place(armature)
            maplive_mod.validate(context.scene)
            maplive_mod.sync_lightmaps(context.scene)
            _sync_live_controls(context)
            _sync_studio_controls(context)
            _sync_vfx_controls(context)
            _sync_world_fx_controls(context)
            _sync_weather_controls(context)
            _sync_hdri_controls(context)
    except Exception:  # never stop a file from opening
        log_mod.logger.exception("filling the lists after opening a file failed")


_NEEDS_REFRESH = "Read the game files first"
_KIND_LABELS = {
    "rif": "Rifle",
    "pist": "Pistol",
    "smg": "SMG",
    "snip": "Sniper rifle",
    "shot": "Shotgun",
    "mach": "Machine gun",
    "knife": "Knife",
    "other": "Weapon",
}


class CS2RIG_Preferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    game_dir: StringProperty(
        name="Game Folder",
        subtype="DIR_PATH",
        description="The 'Counter-Strike Global Offensive' folder. Leave empty to find it through Steam",
        update=lambda self, context: session.reset(),
    )
    converter_path: StringProperty(
        name="Source2Viewer-CLI",
        subtype="FILE_PATH",
        description="Path to Source2Viewer-CLI, which reads the game files",
        update=lambda self, context: session.reset(),
    )
    cache_dir: StringProperty(
        name="Cache Folder",
        subtype="DIR_PATH",
        description="Where converted game files are kept. Leave empty for the default",
        update=lambda self, context: session.reset(),
    )
    hdri_dir: StringProperty(
        name="Custom HDRI Folder",
        subtype="DIR_PATH",
        description="Folder containing custom .exr or .hdr environment maps. Leave empty for the default",
        update=lambda self, context: _refresh_custom_hdris(),
    )
    log_dir: StringProperty(
        name="Log Folder",
        subtype="DIR_PATH",
        description=f"Where {log_mod.LOG_NAME} is written. Leave empty for the default, next to the cache",
        update=lambda self, context: _start_log(),
    )

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "game_dir")
        layout.prop(self, "converter_path")
        layout.prop(self, "cache_dir")
        row = layout.row()
        row.operator("cs2rig.clear_cache", text="Clear Old Game Versions").everything = False
        row.operator("cs2rig.clear_cache", text="Clear All Converted Files").everything = True
        layout.prop(self, "hdri_dir")
        layout.prop(self, "log_dir")
        row = layout.row()
        row.operator("cs2rig.open_log_folder", icon="FILE_FOLDER")
        log_file = log_mod.current_file()
        row.label(text=log_mod.private(str(log_file)) if log_file else "The log folder cannot be written.")


class CS2RIG_ClipName(bpy.types.PropertyGroup):
    pass  # the clip path is stored in the built-in `name`


class CS2RIG_StickerName(bpy.types.PropertyGroup):
    pass  # the sticker search label is stored in the built-in `name`


class CS2RIG_CharmName(bpy.types.PropertyGroup):
    pass  # the charm search label is stored in the built-in `name`


class CS2RIG_PatchName(bpy.types.PropertyGroup):
    pass  # the patch search label is stored in the built-in `name`


def _no_active_jobs() -> bool:
    """True when no background map, preview, glove or finish job is currently running."""
    if _building() is not None:
        return False
    if _preview_job is not None and _preview_job.running:
        return False
    if _glove_job is not None and (_job_active(_glove_job) or _glove_job.busy):
        return False
    if _finish_job is not None and (_job_active(_finish_job) or _finish_job.busy):
        return False
    return True


def _on_converter_ready() -> None:
    _invalidate_thumbnail_count()
    maps.invalidate_ui_caches()
    wm = getattr(bpy.context, "window_manager", None)
    if wm is not None and "converter" in getattr(wm, "cs2rig_error", "").lower():
        wm.cs2rig_error = ""


class CS2RIG_OT_download_converter(bpy.types.Operator):
    bl_idname = "cs2rig.download_converter"
    bl_label = "Download Converter (65 MB)"
    bl_description = (
        f"Download Source2Viewer-CLI {CLI_VERSION} from its GitHub release in the background. "
        "Needs online access in Preferences > System"
    )

    @_reports_errors
    def execute(self, context):
        if not bpy.app.online_access:
            _report_error(self, context, "Blender is set to work offline. Allow online access in Preferences > System.")
            return {"CANCELLED"}
        if bpy.app.background:
            session.download_converter()
            self.report({"INFO"}, "The converter is ready.")
            return {"FINISHED"}
        started = session.start_converter_download(
            asked=True,
            can_switch=_no_active_jobs,
            on_ready=_on_converter_ready,
        )
        if started:
            self.report({"INFO"}, f"Downloading converter {CLI_VERSION} in the background.")
        else:
            self.report({"INFO"}, "The converter is ready.")
        return {"FINISHED"}


class CS2RIG_OT_check_update(bpy.types.Operator):
    bl_idname = "cs2rig.check_update"
    bl_label = "Check for Updates"
    bl_description = "Ask GitHub whether a newer CS2 Rigs is out. Nothing is downloaded until you choose to update"

    def execute(self, context):
        if not updater.start_check(_addon_version(), asked=True):
            _report_error(self, context, "Blender is set to work offline. Allow online access in Preferences > System.")
            return {"CANCELLED"}
        if bpy.app.background:
            updater.wait()
        return {"FINISHED"}


class CS2RIG_OT_install_update(bpy.types.Operator):
    bl_idname = "cs2rig.install_update"
    bl_label = "Update Available!"
    bl_description = "Download the newer CS2 Rigs from GitHub and install it over this one. Restart Blender afterwards"

    @classmethod
    def poll(cls, context):
        return updater.status == "available" and updater.release is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self,
            event,
            title=f"Update to CS2 Rigs {updater.release.version}",
            message=f"Download CS2 Rigs {updater.release.version} from GitHub and install it over {_addon_version()}? Restart Blender afterwards.",
            confirm_text="Update",
        )

    @_reports_errors
    def execute(self, context):
        version = updater.release.version
        package_file = updater.download()
        updater.install_soon(package_file, __package__, version)
        self.report({"INFO"}, f"Installing CS2 Rigs {version}. Restart Blender when it is done.")
        return {"FINISHED"}


class CS2RIG_OT_show_preferences(bpy.types.Operator):
    bl_idname = "cs2rig.show_preferences"
    bl_label = "Set Game Folder..."
    bl_description = "Open the add-on preferences to choose the Counter-Strike Global Offensive folder"

    def execute(self, context):
        bpy.ops.preferences.addon_show(module=__package__)
        return {"FINISHED"}


class CS2RIG_OT_open_log_folder(bpy.types.Operator):
    bl_idname = "cs2rig.open_log_folder"
    bl_label = "Open Log Folder"
    bl_description = f"Show the folder with {log_mod.LOG_NAME}, to attach to a bug report"

    @_reports_errors
    def execute(self, context):
        log_file = log_mod.current_file()
        if log_file is None:
            _report_error(self, context, "The log folder cannot be written. Choose another Log Folder.")
            return {"CANCELLED"}
        bpy.ops.wm.path_open(filepath=str(log_file.parent))
        return {"FINISHED"}


class CS2RIG_OT_clear_cache(bpy.types.Operator):
    bl_idname = "cs2rig.clear_cache"
    bl_label = "Clear Converted Files"
    bl_description = "Delete converted game files. They are converted again when next needed; built maps take minutes each"

    everything: BoolProperty()

    def invoke(self, context, event):
        if self.everything:
            return context.window_manager.invoke_confirm(
                self,
                event,
                title="Clear All Converted Files",
                message=(
                    "Delete every converted file, built maps included? Saved files that link a map "
                    "lose it until it is built again, which takes minutes per map."
                ),
                confirm_text="Delete",
                icon="WARNING",
            )
        return context.window_manager.invoke_confirm(
            self,
            event,
            title="Clear Old Game Versions",
            message="Delete files converted for older game versions? Built maps are kept, since saved files may link to them.",
            confirm_text="Delete",
        )

    @_reports_errors
    def execute(self, context):
        if _building() is not None:
            _report_error(self, context, "A map is being built. Wait for it to finish.")
            return {"CANCELLED"}
        if _preview_job is not None and _preview_job.running:
            _report_error(self, context, "Clip previews are being built. Wait for them to finish.")
            return {"CANCELLED"}
        if _glove_job is not None and (_job_active(_glove_job) or _glove_job.busy):
            _report_error(self, context, "Gloves are being made. Wait for them to finish.")
            return {"CANCELLED"}
        if _finish_job is not None and (_job_active(_finish_job) or _finish_job.busy):
            _report_error(self, context, "A finish is being made. Wait for it to finish.")
            return {"CANCELLED"}
        cache = session.get().cache
        if self.everything:
            targets, kept = cache.stale_dirs() + ([cache.version_dir] if cache.version_dir.is_dir() else []), []
            if cache.map_root.is_dir():
                targets += [cache.map_root]
        else:
            targets, kept = cache_mod.without_maps(cache.stale_dirs(), cache.map_root)
            maps.relink_linked_maps(cache.map_root)  # the open file links the moved maps
        before = sum(cache_mod.folder_size(target) for target in targets)
        for target in targets:
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
        freed = before - sum(cache_mod.folder_size(target) for target in targets if target.exists())
        session.reset()
        _invalidate_thumbnail_count()
        maps.invalidate_ui_caches()
        note = f" Kept {len(kept)} built map(s) that saved files may link to." if kept else ""
        self.report({"INFO"}, f"Freed {freed / 1e9:.1f} GB.{note}")
        return {"FINISHED"}


class CS2RIG_OT_refresh(bpy.types.Operator):
    bl_idname = "cs2rig.refresh"
    bl_label = "Read Game Files"
    bl_description = (
        "Read the agent, weapon, finish, glove, clip and map lists from the installed game. "
        "About 30 seconds the first time, then instant"
    )

    @classmethod
    def poll(cls, context):
        problem = session.setup_problem()
        if problem is not None:
            cls.poll_message_set(problem[1])
            return False
        return True

    @_reports_errors
    def execute(self, context):
        if session.check_game_version():
            log_mod.logger.info("the game was updated; reading its files again")
        current = session.get()
        _invalidate_thumbnail_count()
        maps.invalidate_ui_caches()
        _fill_lists(context, current)
        _sync_to_scene(context)
        log_mod.logger.info("game files %s, %d finishes can be applied", current.cache.version_dir.name, len(_paintable))
        self.report({"INFO"}, f"Found {len(_agent_items)} agents, {len(_clip_labels)} clips and {len(_maps)} maps.")
        return {"FINISHED"}


class CS2RIG_OT_import_agent(bpy.types.Operator):
    bl_idname = "cs2rig.import_agent"
    bl_label = "Import Agent"
    bl_description = "Convert the chosen agent from the game files and add it to the scene"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(_agent_items)

    @_reports_errors
    def execute(self, context):
        current = session.get()
        wm = context.window_manager
        agent = current.agent(wm.cs2rig_agent)
        armature = importer.import_agent(context, current, agent)
        if wm.cs2rig_auto_rig:
            rig.build(armature)
        _fill_clips(context)
        self.report({"INFO"}, f"Imported {agent.label}.")
        return {"FINISHED"}


class CS2RIG_OT_import_viewmodel(bpy.types.Operator):
    bl_idname = "cs2rig.import_viewmodel"
    bl_label = "Import First-Person"
    bl_description = "Import first-person viewmodel arms with the chosen agent's sleeves, gloves and a calibrated POV camera"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(_agent_items)

    @_reports_errors
    def execute(self, context):
        current = session.get()
        wm = context.window_manager
        agent = current.agent(wm.cs2rig_agent)
        preset = wm.cs2rig_pov_preset if wm.cs2rig_pov_preset in ("classic", "desktop") else "classic"
        viewmodel.import_viewmodel(context, current, agent, preset=preset)
        _sync_to_scene(context)
        self.report({"INFO"}, f"Imported first-person arms for {agent.label}.")
        return {"FINISHED"}


class CS2RIG_OT_look_through_pov(bpy.types.Operator):
    bl_idname = "cs2rig.look_through_pov"
    bl_label = "Look Through POV Camera"
    bl_description = "Set the first-person POV camera as the scene camera and switch the viewport to look through it"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return importer.find_viewmodel_arms(context) is not None

    @_reports_errors
    def execute(self, context):
        armature = importer.find_viewmodel_arms(context)
        cam = viewmodel.look_through_pov_camera(context, armature)
        self.report({"INFO"}, f"Active camera set to {cam.name}.")
        return {"FINISHED"}


class _AgentOperator(bpy.types.Operator):
    """Base for operators that act only on a third-person agent."""

    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return importer.find_agent_armature(context) is not None


class _CharacterOperator(bpy.types.Operator):
    """Base for operators that act on either a third-person agent or a first-person arms rig."""

    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return importer.find_character_rig(context) is not None


class CS2RIG_OT_fix_eyes(_AgentOperator):
    bl_idname = "cs2rig.fix_eyes"
    bl_label = "Rebuild Eye Materials"
    bl_description = (
        "Rebuild the eye materials on the selected agent. Only agents imported with 0.1.0 need this; "
        "new imports already have them"
    )

    @_reports_errors
    def execute(self, context):
        agents_fixed, materials_rebuilt = eyes.fix_selected_eyes(context, session.get())
        if materials_rebuilt:
            self.report({"INFO"}, f"Rebuilt {materials_rebuilt} eye material(s) on {agents_fixed} agent(s).")
        else:
            self.report({"INFO"}, "No eye materials found on the selected agent(s).")
        return {"FINISHED"}


class CS2RIG_OT_eye_look_at_camera(_AgentOperator):
    bl_idname = "cs2rig.eye_look_at_camera"
    bl_label = "Look at Camera"
    bl_description = "Aim the agent's 3D eyes directly at the active scene camera"

    @_reports_errors
    def execute(self, context):
        arm = importer.find_agent_armature(context)
        if arm is None:
            _report_error(self, context, "Select a third-person agent first.")
            return {"CANCELLED"}
        fn = getattr(eyes, "look_at_camera", None)
        if not callable(fn):
            self.report({"INFO"}, "Eye look-at camera is not available on this eyes runtime.")
            return {"FINISHED"}
        res = fn(context, arm)
        if not (isinstance(res, (tuple, list)) and len(res) >= 2):
            _sync_eye_controls(context)
            self.report({"WARNING"}, "No active camera or posable eyes on this agent.")
            return {"CANCELLED"}
        global _syncing_eyes
        _syncing_eyes = True
        try:
            context.window_manager.cs2rig_eye_yaw = max(-35.0, min(35.0, float(res[0])))
            context.window_manager.cs2rig_eye_pitch = max(-25.0, min(25.0, float(res[1])))
        finally:
            _syncing_eyes = False
        self.report({"INFO"}, "Aimed eyes at the active camera.")
        return {"FINISHED"}


class CS2RIG_OT_eye_reset(_AgentOperator):
    bl_idname = "cs2rig.eye_reset"
    bl_label = "Reset Eyes"
    bl_description = "Reset the agent's eye gaze straight ahead"

    @_reports_errors
    def execute(self, context):
        global _syncing_eyes
        arm = importer.find_agent_armature(context)
        if arm is None:
            _report_error(self, context, "Select a third-person agent first.")
            return {"CANCELLED"}
        fn = getattr(eyes, "reset_eye_gaze", None)
        if callable(fn):
            fn(arm)
        _syncing_eyes = True
        try:
            context.window_manager.cs2rig_eye_yaw = 0.0
            context.window_manager.cs2rig_eye_pitch = 0.0
        finally:
            _syncing_eyes = False
        self.report({"INFO"}, "Reset eye gaze to neutral.")
        return {"FINISHED"}


class CS2RIG_OT_load_clip(_CharacterOperator):
    bl_idname = "cs2rig.load_clip"
    bl_label = "Load Clip"
    bl_description = "Convert the chosen game animation and play it on the selected agent or first-person rig"

    @classmethod
    def poll(cls, context):
        if not _clip_labels:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        return super().poll(context)

    @_reports_errors
    def execute(self, context):
        label = context.window_manager.cs2rig_clip
        if not label:
            _report_error(self, context, "Choose a clip first.")
            return {"CANCELLED"}
        armature = importer.find_character_rig(context)
        had_chain = nla.has_chain(armature)
        with importer.working_on(context, armature):
            if had_chain:
                nla.clear(armature, context.scene)
            action = importer.load_clip(context, session.get(), armature, catalog_mod.CLIP_PREFIX + label)
        weapon = _held_weapon(armature)
        is_fp = importer.is_viewmodel_arms(armature)
        clip_fam = vm_core.viewmodel_family_of_clip(label) if is_fp else catalog_mod.family_of_clip(label)
        fits = (
            weapon is None
            or not clip_fam
            or clip_fam in (catalog_mod.clip_family(weapon), catalog_mod.SHARED_CLIP_FAMILY, "arms")
        )
        note = " The NLA chain was cleared." if had_chain else ""
        if action.get(importer.COMPOSED_PROP):
            self.report(
                {"WARNING"},
                f"Loaded {label}. It is additive: the game plays it on top of another clip, so here it is shown over the rest pose.{note}",
            )
        elif fits:
            self.report({"INFO"}, f"Loaded {label}.{note}")
        else:
            # The weapon bone sits where this clip holds its own kind of weapon.
            self.report(
                {"WARNING"},
                f"Loaded {label}, a {clip_fam} clip. "
                f"The {weapon.label} will not sit in the hands; use a {catalog_mod.clip_family(weapon)} clip.{note}",
            )
        return {"FINISHED"}


class CS2RIG_OT_append_clip_nla(_CharacterOperator):
    bl_idname = "cs2rig.append_clip_nla"
    bl_label = "Append to NLA"
    bl_description = "Load the chosen clip and add it after the current CS2 Rigs NLA chain, smoothly blending the join"

    @classmethod
    def poll(cls, context):
        if not _clip_labels:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        return super().poll(context)

    @_reports_errors
    def execute(self, context):
        label = context.window_manager.cs2rig_clip
        if not label:
            _report_error(self, context, "Choose a clip first.")
            return {"CANCELLED"}
        armature = importer.find_character_rig(context)
        with importer.working_on(context, armature):
            nla.append_clip(
                context,
                session.get(),
                armature,
                catalog_mod.CLIP_PREFIX + label,
                context.window_manager.cs2rig_blend_frames,
            )
        summary = nla.chain_summary(armature)
        if summary is not None:
            count, start, end = summary
            self.report({"INFO"}, f"Appended {label}. NLA: {count} clips · {start}–{end}.")
        else:
            self.report({"INFO"}, f"Appended {label}.")
        return {"FINISHED"}


class CS2RIG_OT_clear_nla(_CharacterOperator):
    bl_idname = "cs2rig.clear_nla"
    bl_label = "Clear NLA"
    bl_description = "Remove the CS2 Rigs NLA chain and play the chain's first clip on its own again"

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        removed = nla.clear(armature, context.scene)
        if removed:
            self.report({"INFO"}, f"Cleared {removed} CS2 Rigs NLA track(s). The first clip now plays on its own.")
        else:
            self.report({"INFO"}, "There is no CS2 Rigs NLA chain to clear.")
        return {"FINISHED"}


class CS2RIG_OT_layer_clip_nla(_AgentOperator):
    bl_idname = "cs2rig.layer_clip_nla"
    bl_label = "Layer Clip"
    bl_description = "Layer the chosen clip onto a masked body region (Upper / Lower / Arms / Head) over the base animation"

    @classmethod
    def poll(cls, context):
        if not _clip_labels:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        return super().poll(context)

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        label = wm.cs2rig_clip
        if not label:
            _report_error(self, context, "Choose a clip first.")
            return {"CANCELLED"}
        armature = importer.find_agent_armature(context)
        if armature is None:
            _report_error(self, context, "Import a third-person agent first.")
            return {"CANCELLED"}
        fn = getattr(nla, "layer_clip", None)
        if not callable(fn):
            self.report({"INFO"}, "Body layering is not available on this NLA runtime.")
            return {"FINISHED"}
        with importer.working_on(context, armature):
            fn(
                context,
                session.get(),
                armature,
                catalog_mod.CLIP_PREFIX + label,
                mask=str(wm.cs2rig_nla_mask),
                blend_frames=int(wm.cs2rig_blend_frames),
                influence=float(wm.cs2rig_nla_layer_influence),
            )
        self.report({"INFO"}, f"Layered {label} ({wm.cs2rig_nla_mask}).")
        return {"FINISHED"}


class CS2RIG_OT_clear_nla_layers(_AgentOperator):
    bl_idname = "cs2rig.clear_nla_layers"
    bl_label = "Clear Layers"
    bl_description = "Remove all upper/lower-body masked NLA layers from the agent"

    @_reports_errors
    def execute(self, context):
        armature = importer.find_agent_armature(context)
        if armature is None:
            _report_error(self, context, "Import a third-person agent first.")
            return {"CANCELLED"}
        fn = getattr(nla, "clear_layers", None)
        if not callable(fn):
            self.report({"INFO"}, "There are no NLA body layers to clear.")
            return {"FINISHED"}
        removed = fn(armature)
        if removed:
            self.report({"INFO"}, f"Cleared {removed} NLA body layer(s).")
        else:
            self.report({"INFO"}, "There are no NLA body layers to clear.")
        return {"FINISHED"}


class CS2RIG_OT_toggle_in_place(_AgentOperator):
    bl_idname = "cs2rig.toggle_in_place"
    bl_label = "In-Place"
    bl_description = (
        "Lock the agent's horizontal root motion so it animates in place on a turntable or in a loop; "
        "the vertical bob, stride and upper-body motion stay"
    )

    on: BoolProperty(name="On", default=True)

    @_reports_errors
    def execute(self, context):
        armature = importer.find_agent_armature(context)
        nla.set_in_place(context, armature, self.on)
        if self.on:
            self.report({"INFO"}, "In-Place on: the agent stays over its root, with its bob and limbs still moving.")
        else:
            self.report({"INFO"}, "In-Place off: full root motion is back.")
        return {"FINISHED"}


class CS2RIG_OT_build_clip_previews(bpy.types.Operator):
    bl_idname = "cs2rig.build_clip_previews"
    bl_label = "Build Clip Thumbnails"
    bl_description = (
        "Check every agent clip once and save a stick-figure thumbnail for the clip browser. "
        "About ten minutes, in the background"
    )
    bl_options = {"REGISTER"}

    _timer = None
    _job = None

    @classmethod
    def poll(cls, context):
        return bool(_agent_items) and (_preview_job is None or not _preview_job.running)

    def _start(self, context) -> clip_previews.PreviewJob:
        global _preview_job
        current = session.get()
        armature = importer.find_agent_armature(context)
        agent = current.agent(armature[importer.AGENT_KEY_PROP] if armature else _agent_items[0][0])
        _preview_job = clip_previews.PreviewJob(current, agent)
        _invalidate_thumbnail_count()
        log_mod.logger.info("building clip previews on %s", agent.key)
        return _preview_job

    def _finish(self, context, job) -> set[str]:
        global _preview_job
        if _preview_job is job:
            _preview_job = None
        _invalidate_thumbnail_count()
        if job.cancelled:
            log_mod.logger.info("clip previews cancelled after %d clips", job.done)
            self.report({"INFO"}, "Stopped building clip previews.")
            return {"CANCELLED"}
        if job.error:
            log_mod.logger.error("building clip previews failed: %s", job.error)
            _report_error(self, context, job.error)
            return {"CANCELLED"}
        log_mod.logger.info("built clip previews: %d clips checked", job.done)
        self.report({"INFO"}, f"Checked {job.done} clips and saved their previews.")
        return {"FINISHED"}

    @_reports_errors
    def execute(self, context):
        # Used by scripts and background runs: wait for the job.
        job = self._start(context)
        while job.running:
            time.sleep(1.0)
        return self._finish(context, job)

    def invoke(self, context, event):
        try:
            self._job = self._start(context)
        except RuntimeError as exc:
            _report_error(self, context, str(exc))
            return {"CANCELLED"}
        self._timer = context.window_manager.event_timer_add(1.0, window=context.window)
        context.window_manager.modal_handler_add(self)
        self.report({"INFO"}, "Building clip previews in the background. Blender stays usable.")
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        job = self._job
        if job is None or _preview_job is not job:
            context.window_manager.event_timer_remove(self._timer)
            return {"CANCELLED"}
        _invalidate_thumbnail_count()
        for area in context.screen.areas if context.screen else ():
            if area.type == "VIEW_3D":
                area.tag_redraw()
        if job.running:
            return {"PASS_THROUGH"}
        context.window_manager.event_timer_remove(self._timer)
        return self._finish(context, job)


class CS2RIG_OT_cancel_clip_previews(bpy.types.Operator):
    bl_idname = "cs2rig.cancel_clip_previews"
    bl_label = "Cancel Clip Previews"
    bl_description = "Stop building clip previews now and close the background Blender"

    @classmethod
    def poll(cls, context):
        return _preview_job is not None and _preview_job.running

    @_reports_errors
    def execute(self, context):
        if _preview_job is not None:
            _preview_job.cancel()
        _invalidate_thumbnail_count()
        self.report({"INFO"}, "Stopping the clip previews.")
        return {"FINISHED"}


class CS2RIG_OT_cancel_map_build(bpy.types.Operator):
    bl_idname = "cs2rig.cancel_map_build"
    bl_label = "Cancel Map Build"
    bl_description = "Stop building the map now and remove its partial files"

    @classmethod
    def poll(cls, context):
        return _building() is not None

    @_reports_errors
    def execute(self, context):
        job = _building()
        if job is not None:
            job.cancel()
        self.report({"INFO"}, "Stopping the map build.")
        return {"FINISHED"}


class CS2RIG_OT_cancel_gloves(bpy.types.Operator):
    bl_idname = "cs2rig.cancel_gloves"
    bl_label = "Cancel Gloves"
    bl_description = "Stop making the glove finish now and remove the half-made images"

    @classmethod
    def poll(cls, context):
        return _job_active(_glove_job)

    @_reports_errors
    def execute(self, context):
        if _glove_job is not None:
            _glove_job.cancel()
        self.report({"INFO"}, "Stopping the gloves.")
        return {"FINISHED"}


class CS2RIG_OT_cancel_finish(bpy.types.Operator):
    bl_idname = "cs2rig.cancel_finish"
    bl_label = "Cancel Finish"
    bl_description = "Stop making the finish now and remove the half-made images"

    @classmethod
    def poll(cls, context):
        return _job_active(_finish_job)

    @_reports_errors
    def execute(self, context):
        if _finish_job is not None:
            _finish_job.cancel()
        self.report({"INFO"}, "Stopping the finish.")
        return {"FINISHED"}


class CS2RIG_OT_import_weapon(bpy.types.Operator):
    bl_idname = "cs2rig.import_weapon"
    bl_label = "Import Weapon"
    bl_description = "Convert the chosen weapon or knife from the game files and add it to the scene on its own"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _weapons:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        return True

    @_reports_errors
    def execute(self, context):
        weapon = _weapons.get(context.window_manager.cs2rig_weapon)
        if weapon is None:
            _report_error(self, context, "Choose a weapon first.")
            return {"CANCELLED"}
        root = importer.import_weapon(context, session.get(), weapon)
        if weapon.key == "c4":
            props_mod.auto_connect_defusers(context, root)
        self.report({"INFO"}, f"Imported {_weapon_title(weapon)}.")
        return {"FINISHED"}


class CS2RIG_OT_attach_weapon(_CharacterOperator):
    bl_idname = "cs2rig.attach_weapon"
    bl_label = "Hold Weapon"
    bl_description = "Convert the chosen weapon and put it in the selected agent's or first-person rig's hands, replacing the current one"

    @classmethod
    def poll(cls, context):
        if not _weapons:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        return super().poll(context)

    @_reports_errors
    def execute(self, context):
        weapon = _weapons.get(context.window_manager.cs2rig_weapon)
        if weapon is None:
            _report_error(self, context, "Choose a weapon first.")
            return {"CANCELLED"}
        armature = importer.find_character_rig(context)
        with importer.working_on(context, armature):
            root = importer.attach_weapon(context, session.get(), armature, weapon)
        if weapon.key == "c4":
            props_mod.auto_connect_defusers(context, root)
        _fill_clips(context)
        self.report({"INFO"}, f"Holding {weapon.label}.")
        return {"FINISHED"}


class CS2RIG_OT_remove_weapon(bpy.types.Operator):
    bl_idname = "cs2rig.remove_weapon"
    bl_label = "Remove Weapon"
    bl_description = "Remove the held weapon from the selected rig, or delete the selected standalone weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and bool(importer.weapon_key(target))

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        was_rig = importer.is_character_rig(target)
        importer.remove_weapon(target)
        if was_rig:
            _fill_clips(context)
        return {"FINISHED"}


class CS2RIG_OT_apply_skin(bpy.types.Operator):
    bl_idname = "cs2rig.apply_skin"
    bl_label = "Apply Finish"
    bl_description = (
        "Put the chosen finish on the weapon, with the Weapon Wear and Weapon Seed above. "
        "About 10 seconds the first time"
    )
    bl_options = {"REGISTER", "UNDO"}

    _timer = None
    _job = None

    @classmethod
    def poll(cls, context):
        if not _kits:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        target = importer.find_weapon_target(context)
        # A job cancelled by opening a file may still be finishing on its thread.
        chosen = context.window_manager.cs2rig_skin
        return (
            target is not None
            and bool(importer.weapon_key(target))
            and chosen not in ("", "NONE")
            and (_finish_job is None or (not _job_active(_finish_job) and not _finish_job.busy))
        )

    def _start(self, context) -> paint.FinishJob | None:
        global _finish_job
        wm = context.window_manager
        kit = _kits.get(wm.cs2rig_skin)
        if kit is None:
            _report_error(self, context, "Choose a finish first.")
            return None
        if _finish_job is not None:
            _finish_job.cancel()
        _finish_job = paint.FinishJob(session.get(), importer.find_weapon_target(context), kit, wm.cs2rig_wear, wm.cs2rig_seed)
        return _finish_job

    def _finish(self, context, job: paint.FinishJob) -> set[str]:
        global _finish_job
        if _finish_job is job:
            _finish_job = None
        if job.cancelled:
            return {"CANCELLED"}
        _clear_error(context)
        log_mod.logger.info(
            "finish %s wear %.3f seed %d%s",
            job.kit.name, job.wear, job.seed, f", without {', '.join(job.missing)}" if job.missing else "",
        )
        if job.missing:
            self.report({"WARNING"}, f"Applied {job.kit.label}, without its {' and '.join(job.missing)}.")
        else:
            self.report({"INFO"}, f"Applied {job.kit.label}.")
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)
        return {"FINISHED"}

    def _step(self, context, job: paint.FinishJob) -> bool:
        target = job.target()
        if target is None:
            return job.step(context)  # reports that the weapon is gone
        with importer.working_on(context, target):
            return job.step(context)

    @_reports_errors
    def execute(self, context):
        # Used by scripts and background runs: wait for the job.
        job = self._start(context)
        if job is None:
            return {"CANCELLED"}
        try:
            while not self._step(context, job):
                job.wait()
        except BaseException:
            global _finish_job
            if _finish_job is job:
                _finish_job = None
            raise
        return self._finish(context, job)

    def invoke(self, context, event):
        try:
            started = self._start(context)
        except RuntimeError as exc:
            log_mod.logger.error("apply_skin failed: %s", exc)
            _report_error(self, context, str(exc))
            return {"CANCELLED"}
        if started is None:
            return {"CANCELLED"}
        self._job = started
        self._timer = context.window_manager.event_timer_add(0.25, window=context.window)
        context.window_manager.modal_handler_add(self)
        _redraw_panels(context)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        global _finish_job
        job = self._job
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if job is None or job.cancelled:
            context.window_manager.event_timer_remove(self._timer)
            # Keep the job while its thread lives, so Apply Finish stays disabled.
            if job is not None and _finish_job is job and not job.busy:
                _finish_job = None
            return {"CANCELLED"}
        try:
            done = self._step(context, job)
        except Exception as exc:
            context.window_manager.event_timer_remove(self._timer)
            if _finish_job is job:
                _finish_job = None
            log_mod.logger.exception("applying a finish failed")
            _report_error(self, context, str(exc))
            _redraw_panels(context)
            return {"CANCELLED"}
        _redraw_panels(context)
        if not done:
            return {"PASS_THROUGH"}
        context.window_manager.event_timer_remove(self._timer)
        return self._finish(context, job)


class CS2RIG_OT_remove_skin(bpy.types.Operator):
    bl_idname = "cs2rig.remove_skin"
    bl_label = "Remove Finish"
    bl_description = "Give the weapon its stock look back"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and bool(paint.worn_skin(target))

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        current = session.get() if stickers.applied_stickers(target) else None
        paint.remove_skin(target, session=current)
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)
        return {"FINISHED"}


class CS2RIG_OT_apply_sticker(bpy.types.Operator):
    bl_idname = "cs2rig.apply_sticker"
    bl_label = "Apply Sticker"
    bl_description = "Apply the chosen sticker onto the active weapon's selected slot"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _stickers_by_search:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        target = importer.find_weapon_target(context)
        return target is not None and bool(importer.weapon_key(target))

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        chosen = wm.cs2rig_sticker.strip()
        kit = _stickers_by_search.get(chosen) or _stickers_by_material.get(chosen)
        if kit is None and chosen:
            hits = stickers_mod.search_stickers(list(_stickers_by_search.values()), chosen, limit=1)
            kit = hits[0] if hits else None
        if kit is None:
            _report_error(self, context, "Choose a sticker first.")
            return {"CANCELLED"}
        target = importer.find_weapon_target(context)
        slot = int(wm.cs2rig_sticker_slot)
        stickers.apply_sticker(session.get(), target, kit, slot, wear=wm.cs2rig_sticker_wear)
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Applied {kit.label} to Slot {slot + 1}.")
        return {"FINISHED"}


class CS2RIG_OT_remove_sticker(bpy.types.Operator):
    bl_idname = "cs2rig.remove_sticker"
    bl_label = "Remove Sticker"
    bl_description = "Remove the sticker from the selected slot"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        if target is None or not importer.weapon_key(target):
            return False
        slot = int(context.window_manager.cs2rig_sticker_slot)
        return stickers.slot_sticker(target, slot) is not None

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        slot = int(context.window_manager.cs2rig_sticker_slot)
        stickers.remove_sticker(session.get(), target, slot)
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Removed sticker from Slot {slot + 1}.")
        return {"FINISHED"}


class CS2RIG_OT_clear_stickers(bpy.types.Operator):
    bl_idname = "cs2rig.clear_stickers"
    bl_label = "Clear All"
    bl_description = "Remove all stickers from the active weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and bool(stickers.applied_stickers(target))

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        stickers.clear_stickers(target)
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)
        self.report({"INFO"}, "Cleared all stickers.")
        return {"FINISHED"}


class CS2RIG_OT_reset_sticker_transform(bpy.types.Operator):
    bl_idname = "cs2rig.reset_sticker_transform"
    bl_label = "Reset Placement"
    bl_description = "Reset Offset, Scale and Rotation for the selected slot to the weapon's default"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        if target is None or not importer.weapon_key(target):
            return False
        slot = int(context.window_manager.cs2rig_sticker_slot)
        return stickers.slot_sticker(target, slot) is not None

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        slot = int(context.window_manager.cs2rig_sticker_slot)
        stickers.reset_slot_transform(session.get(), target, slot)
        _sync_sticker_controls(context)
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Reset Slot {slot + 1} placement.")
        return {"FINISHED"}


class CS2RIG_OT_apply_gen_code(bpy.types.Operator):
    bl_idname = "cs2rig.apply_gen_code"
    bl_label = "Apply Link / !gen"
    bl_description = (
        "Apply a CS2 inspect link, !gen/!g/!s/!gengl code, or CS2L1: loadout share code. "
        "Imports the weapon when the scene has none, then applies its finish, wear, seed, stickers and charm"
    )
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Mode",
        description="Where to place the weapon: Auto (active target), Standalone, or Holster on Agent",
        items=(
            ("auto", "Auto", "Apply to the active weapon, agent hands, or import standalone"),
            ("standalone", "Standalone", "Always import the weapon standalone without changing the agent"),
            ("holster", "Holster", "Add the weapon directly onto the agent's chosen holster slot"),
        ),
        default="auto",
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        if not _kits:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        return bool(context.window_manager.cs2rig_gen_code.strip())

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        raw_code = wm.cs2rig_gen_code.strip()
        if loadouts_core.is_share_code(raw_code):
            preset = loadouts_core.decode_share_code(raw_code)
            result = loadouts.apply_preset(context, session.get(), preset)
            _sync_to_scene(context)
            _sync_sticker_controls(context)
            for warning in result.warnings:
                self.report({"WARNING"}, warning)
            self.report({"INFO"}, f"Applied loadout: {result.summary}.")
            return {"FINISHED"}
        result = loadouts.apply_code(
            context,
            session.get(),
            raw_code,
            mode=self.mode,
            holster_slot=wm.cs2rig_holster_slot,
        )
        _sync_to_scene(context)
        _sync_sticker_controls(context)
        for warning in result.warnings:
            self.report({"WARNING"}, warning)
        self.report({"INFO"}, f"Applied {result.summary}.")
        return {"FINISHED"}


class CS2RIG_OT_copy_gen_code(bpy.types.Operator):
    bl_idname = "cs2rig.copy_gen_code"
    bl_label = "Copy !gen"
    bl_description = "Copy the active weapon's finish, wear, seed, stickers and charm as a !gen code"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and bool(importer.weapon_key(target))

    @_reports_errors
    def execute(self, context):
        code = loadouts.copy_code(context, session.get())
        context.window_manager.clipboard = code
        context.window_manager.cs2rig_gen_code = code
        self.report({"INFO"}, "Copied the !gen code.")
        return {"FINISHED"}


class CS2RIG_OT_copy_share_code(bpy.types.Operator):
    bl_idname = "cs2rig.copy_share_code"
    bl_label = "Copy Loadout Code"
    bl_description = "Copy the full agent, gloves, weapons, skins, stickers and charms as a shareable CS2L1: code"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return (
            bool(_agent_items)
            and (importer.find_weapon_target(context) is not None or importer.find_character_rig(context) is not None)
        )

    @_reports_errors
    def execute(self, context):
        code = asset_browser.copy_loadout_share_code(context, sess=session.get())
        self.report({"INFO"}, f"Copied CS2L1: loadout share code ({len(code)} chars).")
        return {"FINISHED"}


class CS2RIG_OT_paste_share_code(bpy.types.Operator):
    bl_idname = "cs2rig.paste_share_code"
    bl_label = "Paste Loadout Code"
    bl_description = "Paste a CS2L1: community loadout code from the clipboard and apply it to the scene"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(_kits)

    @_reports_errors
    def execute(self, context):
        result = asset_browser.paste_loadout_share_code(context, sess=session.get())
        _sync_to_scene(context)
        _sync_sticker_controls(context)
        for warning in result.warnings:
            self.report({"WARNING"}, warning)
        self.report({"INFO"}, f"Applied loadout: {result.summary}.")
        return {"FINISHED"}


class CS2RIG_OT_swap_held_weapon(bpy.types.Operator):
    bl_idname = "cs2rig.swap_held_weapon"
    bl_label = "Hold"
    bl_description = "Equip this holstered weapon into the agent's hands and auto-holster the previously held weapon"
    bl_options = {"REGISTER", "UNDO"}

    slot: StringProperty(default="")
    instance: StringProperty(default="")

    @classmethod
    def poll(cls, context):
        agent = importer.find_agent_armature(context)
        return agent is not None and not importer.is_viewmodel_arms(agent)

    @_reports_errors
    def execute(self, context):
        msg = asset_browser.swap_held_weapon(
            context,
            self.slot,
            instance_id=self.instance,
            sess=session.get(),
        )
        _sync_to_scene(context)
        _sync_sticker_controls(context)
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class CS2RIG_OT_save_preset(bpy.types.Operator):
    bl_idname = "cs2rig.save_preset"
    bl_label = "Save"
    bl_description = "Save the current agent, weapon, finish, gloves and stickers as a named loadout preset"
    bl_options = {"REGISTER"}

    name: StringProperty(name="Preset Name", description="The name to save this loadout under")

    @classmethod
    def poll(cls, context):
        if not _agent_items:
            return False
        return importer.find_weapon_target(context) is not None or importer.find_character_rig(context) is not None

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        name = self.name.strip() or wm.cs2rig_preset_name.strip()
        if not name and wm.cs2rig_preset not in ("", "NONE"):
            name = wm.cs2rig_preset
        if not name:
            _report_error(self, context, "Type a preset name first.")
            return {"CANCELLED"}
        preset = loadouts.capture_preset(context, session.get(), name)
        loadouts.preset_store().save(preset)
        wm.cs2rig_preset_name = preset.name
        self.report({"INFO"}, f"Saved the loadout preset '{preset.name}'.")
        return {"FINISHED"}


class CS2RIG_OT_load_preset(bpy.types.Operator):
    bl_idname = "cs2rig.load_preset"
    bl_label = "Load"
    bl_description = "Apply a saved loadout preset to the scene"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Preset Name", description="The saved loadout to apply")

    @classmethod
    def poll(cls, context):
        return bool(_agent_items) and bool(loadouts.preset_store().names())

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        name = self.name.strip() or wm.cs2rig_preset
        if not name or name == "NONE":
            _report_error(self, context, "Choose a saved preset first.")
            return {"CANCELLED"}
        preset = loadouts.preset_store().get(name)
        if preset is None:
            _report_error(self, context, f"The preset '{name}' is no longer there.")
            return {"CANCELLED"}
        result = loadouts.apply_preset(context, session.get(), preset)
        _sync_to_scene(context)
        _sync_sticker_controls(context)
        for warning in result.warnings:
            self.report({"WARNING"}, warning)
        self.report({"INFO"}, f"Loaded the loadout preset '{preset.name}'.")
        return {"FINISHED"}


class CS2RIG_OT_delete_preset(bpy.types.Operator):
    bl_idname = "cs2rig.delete_preset"
    bl_label = "Delete Preset"
    bl_description = "Delete a saved loadout preset"
    bl_options = {"REGISTER"}

    name: StringProperty(name="Preset Name", description="The saved loadout to delete")

    @classmethod
    def poll(cls, context):
        return bool(loadouts.preset_store().names())

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        name = self.name.strip() or wm.cs2rig_preset
        if not name or name == "NONE":
            _report_error(self, context, "Choose a saved preset first.")
            return {"CANCELLED"}
        if not loadouts.preset_store().delete(name):
            _report_error(self, context, f"The preset '{name}' is no longer there.")
            return {"CANCELLED"}
        if wm.cs2rig_preset == name:
            wm.cs2rig_preset = "NONE"
        self.report({"INFO"}, f"Deleted the loadout preset '{name}'.")
        return {"FINISHED"}


def _charm_target_error(self, context) -> bool:
    if not _charms_by_search:
        _report_error(self, context, _NEEDS_REFRESH)
        return True
    return False


def _chosen_charm():
    wm = bpy.context.window_manager
    chosen = wm.cs2rig_charm.strip()
    charm = _charms_by_search.get(chosen)
    if charm is None and chosen:
        hits = attachments_core.search_charms(list(_charms_by_search.values()), chosen, limit=1)
        charm = hits[0] if hits else None
    return charm


def _chosen_patch():
    wm = bpy.context.window_manager
    chosen = wm.cs2rig_patch.strip()
    patch = _patches_by_search.get(chosen)
    if patch is None and chosen:
        hits = patches_core.search_patches(list(_patches_by_search.values()), chosen, limit=1)
        patch = hits[0] if hits else None
    return patch


def _chosen_patch_slot(context) -> tuple[str, int]:
    """(material, slot) the patch controls point at, falling back to the first real slot."""
    wm = context.window_manager
    material, slot = patches_core.split_slot_key(wm.cs2rig_patch_slot)
    if slot < 0:
        for key, _label, _description in _patch_slots_for(context):
            material, slot = patches_core.split_slot_key(key)
            if slot >= 0:
                return material, slot
        return "", -1
    return material, slot


class CS2RIG_OT_attach_charm(bpy.types.Operator):
    bl_idname = "cs2rig.attach_charm"
    bl_label = "Attach Charm"
    bl_description = "Put the chosen CS2 charm on the active weapon's own keychain point"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and bool(importer.weapon_key(target))

    @_reports_errors
    def execute(self, context):
        if _charm_target_error(self, context):
            return {"CANCELLED"}
        charm = _chosen_charm()
        if charm is None:
            _report_error(self, context, "Choose a charm first.")
            return {"CANCELLED"}
        wm = context.window_manager
        target = importer.find_weapon_target(context)
        attachment_mod.attach_charm(
            session.get(),
            context,
            target,
            charm,
            offset=(wm.cs2rig_charm_offset_x, wm.cs2rig_charm_offset_y, wm.cs2rig_charm_offset_z),
            scale=wm.cs2rig_charm_scale,
            pattern=wm.cs2rig_charm_pattern,
            physics=bool(wm.cs2rig_charm_physics),
        )
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Attached {charm.label}.")
        return {"FINISHED"}


class CS2RIG_OT_bake_charm_physics(bpy.types.Operator):
    bl_idname = "cs2rig.bake_charm_physics"
    bl_label = "Bake Physics"
    bl_description = "Simulate and bake smooth pendulum swing keyframes onto the attached charm across the scene frame range"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and attachment_mod.charm_state(target) is not None

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        frames = attachment_mod.bake_charm_physics(context, target)
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Baked charm physics across {frames} frame(s).")
        return {"FINISHED"}


class CS2RIG_OT_clear_charm_physics(bpy.types.Operator):
    bl_idname = "cs2rig.clear_charm_physics"
    bl_label = "Reset Hang"
    bl_description = "Clear baked charm keyframes and reset the charm to a clean gravity hang"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and attachment_mod.charm_state(target) is not None

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        attachment_mod.clear_charm_physics(target)
        _sync_attachment_controls(context)
        self.report({"INFO"}, "Reset charm hang.")
        return {"FINISHED"}


class CS2RIG_OT_remove_charm(bpy.types.Operator):
    bl_idname = "cs2rig.remove_charm"
    bl_label = "Remove Charm"
    bl_description = "Take the charm off the active weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and attachment_mod.charm_state(target) is not None

    @_reports_errors
    def execute(self, context):
        attachment_mod.remove_charm(importer.find_weapon_target(context))
        _sync_attachment_controls(context)
        self.report({"INFO"}, "Removed the charm.")
        return {"FINISHED"}


class CS2RIG_OT_set_slab_sticker(bpy.types.Operator):
    bl_idname = "cs2rig.set_slab_sticker"
    bl_label = "Set Slab Sticker"
    bl_description = "Put the chosen CS2 sticker inside the attached Sticker Slab charm"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _stickers_by_search:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        target = importer.find_weapon_target(context)
        charm = attachment_mod.charm_state(target)
        return charm is not None and attachments_core.is_sticker_slab(charm)

    @_reports_errors
    def execute(self, context):
        kit = _resolve_sticker_query(context.window_manager.cs2rig_slab_sticker)
        if kit is None:
            _report_error(self, context, "Choose a sticker for the Sticker Slab first.")
            return {"CANCELLED"}
        target = importer.find_weapon_target(context)
        if not attachment_mod.set_slab_sticker(session.get(), target, kit):
            _report_error(self, context, "Attach a Sticker Slab charm first.")
            return {"CANCELLED"}
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Placed {kit.label} inside the Sticker Slab.")
        return {"FINISHED"}


class CS2RIG_OT_clear_slab_sticker(bpy.types.Operator):
    bl_idname = "cs2rig.clear_slab_sticker"
    bl_label = "Clear Slab Sticker"
    bl_description = "Remove the wrapped sticker from the attached Sticker Slab charm"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        charm = attachment_mod.charm_state(target)
        return charm is not None and attachments_core.is_sticker_slab(charm) and charm.wrapped_sticker > 0

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        attachment_mod.set_slab_sticker(session.get(), target, None)
        _sync_attachment_controls(context)
        self.report({"INFO"}, "Cleared the Sticker Slab.")
        return {"FINISHED"}


class CS2RIG_OT_attach_stattrak(bpy.types.Operator):
    bl_idname = "cs2rig.attach_stattrak"
    bl_label = "Attach StatTrak"
    bl_description = "Put the game's StatTrak module on the active weapon and light its counter with the kill count"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and bool(importer.weapon_key(target))

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        attachment_mod.attach_stat_trak(session.get(), context, target, context.window_manager.cs2rig_stattrak_kills)
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Attached StatTrak at {context.window_manager.cs2rig_stattrak_kills} kills.")
        return {"FINISHED"}


class CS2RIG_OT_remove_stattrak(bpy.types.Operator):
    bl_idname = "cs2rig.remove_stattrak"
    bl_label = "Remove StatTrak"
    bl_description = "Take the StatTrak module off the active weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and attachment_mod.stat_trak_state(target) is not None

    @_reports_errors
    def execute(self, context):
        attachment_mod.remove_stat_trak(importer.find_weapon_target(context))
        _sync_attachment_controls(context)
        self.report({"INFO"}, "Removed the StatTrak module.")
        return {"FINISHED"}


class CS2RIG_OT_attach_nametag(bpy.types.Operator):
    bl_idname = "cs2rig.attach_nametag"
    bl_label = "Attach Name Tag"
    bl_description = "Put the game's name tag plate on the active weapon with custom engraved text"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and bool(importer.weapon_key(target))

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        attachment_mod.attach_name_tag(session.get(), context, target, context.window_manager.cs2rig_nametag_text)
        _sync_attachment_controls(context)
        self.report({"INFO"}, "Attached the name tag.")
        return {"FINISHED"}


class CS2RIG_OT_remove_nametag(bpy.types.Operator):
    bl_idname = "cs2rig.remove_nametag"
    bl_label = "Remove Name Tag"
    bl_description = "Take the name tag plate off the active weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and attachment_mod.name_tag_state(target) is not None

    @_reports_errors
    def execute(self, context):
        attachment_mod.remove_name_tag(importer.find_weapon_target(context))
        _sync_attachment_controls(context)
        self.report({"INFO"}, "Removed the name tag.")
        return {"FINISHED"}


class CS2RIG_OT_holster_weapon(bpy.types.Operator):
    bl_idname = "cs2rig.holster_weapon"
    bl_label = "Holster Weapon"
    bl_description = (
        "Add the chosen weapon onto the selected agent's back, hip or belt holster point. "
        "Multiple weapons can be stacked on the same slot and moved individually"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        agent = importer.find_agent_armature(context)
        return agent is not None and bool(_weapons)

    @_reports_errors
    def execute(self, context):
        agent = importer.find_agent_armature(context)
        weapon = _weapons.get(context.window_manager.cs2rig_holster_weapon)
        if agent is None or weapon is None:
            _report_error(self, context, "Select a third-person agent and a weapon first.")
            return {"CANCELLED"}
        slot = context.window_manager.cs2rig_holster_slot
        root = attachment_mod.holster_weapon_root(session.get(), context, agent, weapon, slot, replace=False)
        importer._make_active(context, root)
        _sync_to_scene(context)
        self.report({"INFO"}, f"Holstered {weapon.label} ({_HOLSTER_SLOT_LABELS.get(slot, slot)}).")
        return {"FINISHED"}


class CS2RIG_OT_holster_active_weapon(bpy.types.Operator):
    bl_idname = "cs2rig.holster_active_weapon"
    bl_label = "Holster Active"
    bl_description = (
        "Move the currently held or standalone weapon (keeping its finish, stickers, charm, StatTrak and name tag) "
        "onto the agent's chosen holster slot"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        agent = importer.find_agent_armature(context)
        if agent is None:
            return False
        target = importer.find_weapon_target(context)
        if target is None or not importer.weapon_key(target):
            return False
        return True

    @_reports_errors
    def execute(self, context):
        agent = importer.find_agent_armature(context)
        target = importer.find_weapon_target(context)
        if agent is None or target is None or not importer.weapon_key(target):
            _report_error(self, context, "Select a third-person agent and a weapon first.")
            return {"CANCELLED"}
        slot = context.window_manager.cs2rig_holster_slot
        root = attachment_mod.holster_existing_weapon(session.get(), context, agent, target, slot)
        _sync_to_scene(context)
        label = _weapon_title(_weapons.get(importer.weapon_key(root)))
        self.report({"INFO"}, f"Moved {label} to {_HOLSTER_SLOT_LABELS.get(slot, slot)}.")
        return {"FINISHED"}


class CS2RIG_OT_select_holstered(bpy.types.Operator):
    bl_idname = "cs2rig.select_holstered"
    bl_label = "Select Holstered Weapon"
    bl_description = "Select this holstered weapon so you can move it or apply finishes, !gen codes, stickers and charms"
    bl_options = {"REGISTER", "UNDO"}

    instance: StringProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return importer.find_agent_armature(context) is not None

    @_reports_errors
    def execute(self, context):
        agent = importer.find_agent_armature(context)
        root = importer.find_instance(self.instance) if self.instance else None
        if root is None or not importer.is_holstered_weapon(root):
            _report_error(self, context, "That holstered weapon is no longer in the scene.")
            return {"CANCELLED"}
        current = importer.find_weapon_target(context)
        if current is root and agent is not None:
            importer._make_active(context, agent)
        else:
            importer._make_active(context, root)
        _sync_to_scene(context)
        return {"FINISHED"}


class CS2RIG_OT_remove_holstered(bpy.types.Operator):
    bl_idname = "cs2rig.remove_holstered"
    bl_label = "Remove Holstered"
    bl_description = "Remove one holstered weapon, a holster slot, or all holstered weapons from the agent"
    bl_options = {"REGISTER", "UNDO"}

    instance: StringProperty(options={"SKIP_SAVE"})
    all_slots: BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        agent = importer.find_agent_armature(context)
        return agent is not None and bool(attachment_mod.holstered_weapons(agent))

    @_reports_errors
    def execute(self, context):
        agent = importer.find_agent_armature(context)
        if self.instance:
            removed = 1 if attachment_mod.remove_holstered_instance(agent, self.instance) else 0
        elif self.all_slots:
            removed = attachment_mod.remove_holstered(agent, "")
        else:
            slot = context.window_manager.cs2rig_holster_slot
            removed = attachment_mod.remove_holstered(agent, slot)
            if not removed:
                self.report({"WARNING"}, f"No holstered weapon in the {_HOLSTER_SLOT_LABELS.get(slot, slot)} slot.")
                return {"CANCELLED"}
        if agent is not None:
            importer._make_active(context, agent)
        _sync_to_scene(context)
        self.report({"INFO"}, f"Removed {removed} holstered weapon(s).")
        return {"FINISHED"}


class CS2RIG_OT_apply_patch(bpy.types.Operator):
    bl_idname = "cs2rig.apply_patch"
    bl_label = "Attach Patch"
    bl_description = "Put the chosen CS2 agent patch in the selected patch slot on the agent's own outfit"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return importer.find_agent_armature(context) is not None and bool(_patches_by_search)

    @_reports_errors
    def execute(self, context):
        if not _patches_by_search:
            _report_error(self, context, _NEEDS_REFRESH)
            return {"CANCELLED"}
        patch = _chosen_patch()
        if patch is None:
            _report_error(self, context, "Choose a patch first.")
            return {"CANCELLED"}
        agent = importer.find_agent_armature(context)
        material, slot = _chosen_patch_slot(context)
        if slot < 0:
            _report_error(self, context, "This agent's outfit has no patch slots.")
            return {"CANCELLED"}
        patches.apply_patch(session.get(), context, agent, patch, slot=slot, material=material)
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Attached {patch.label} to slot {slot + 1}.")
        return {"FINISHED"}


class CS2RIG_OT_remove_patch(bpy.types.Operator):
    bl_idname = "cs2rig.remove_patch"
    bl_label = "Remove Patch"
    bl_description = "Take the agent patch out of the selected patch slot"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        agent = importer.find_agent_armature(context)
        return agent is not None and bool(patches.applied_patches(agent))

    @_reports_errors
    def execute(self, context):
        agent = importer.find_agent_armature(context)
        material, slot = _chosen_patch_slot(context)
        if agent is None or slot < 0:
            _report_error(self, context, "This agent's outfit has no patch slots.")
            return {"CANCELLED"}
        if not patches.remove_patch(agent, slot, material, session=session.get()):
            self.report({"WARNING"}, f"No patch in slot {slot + 1}.")
            return {"CANCELLED"}
        _sync_attachment_controls(context)
        self.report({"INFO"}, f"Removed the patch from slot {slot + 1}.")
        return {"FINISHED"}


class CS2RIG_OT_import_prop(bpy.types.Operator):
    bl_idname = "cs2rig.import_prop"
    bl_label = "Import Prop"
    bl_description = (
        "Import the chosen CS2 utility model: upright, standing on the floor in a collection of its own. "
        "The C4 gets a glowing LED showing its bomb code"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(_prop_items) and context.window_manager.cs2rig_prop not in ("", "NONE")

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        prop_key = wm.cs2rig_prop
        skin_key = getattr(wm, "cs2rig_chicken_skin", "DEFAULT")
        skin = _chicken_skins.get(skin_key) if skin_key not in ("", "DEFAULT") else None
        if skin is not None and skin.breed_key != prop_key:
            skin = None
        root = props_mod.import_prop(context, session.get(), prop_key, skin=skin)
        _sync_prop_controls(context)
        self.report({"INFO"}, f"Imported {props_mod.prop_label(root)}.")
        return {"FINISHED"}


class CS2RIG_OT_remove_prop(bpy.types.Operator):
    bl_idname = "cs2rig.remove_prop"
    bl_label = "Remove Prop"
    bl_description = "Remove the active prop, its LED readout and its collection"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return props_mod.find_prop(context) is not None

    @_reports_errors
    def execute(self, context):
        root = props_mod.find_prop(context)
        label = props_mod.prop_label(root)
        if not props_mod.remove_prop(root):
            self.report({"WARNING"}, "There is no prop to remove.")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Removed {label}.")
        return {"FINISHED"}


class CS2RIG_OT_attach_defuser(bpy.types.Operator):
    bl_idname = "cs2rig.attach_defuser"
    bl_label = "Attach to Hand"
    bl_description = (
        "Put the handheld defuser in the selected agent's left hand, with its two cables hanging "
        "to the C4 when one is in the scene (or resting on the floor in front of the agent)"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = props_mod.find_prop(context)
        return (
            props_mod.defuser_is(root)
            and not props_mod.defuser_attached(root)
            and importer.find_agent_armature(context) is not None
        )

    @_reports_errors
    def execute(self, context):
        root = props_mod.find_prop(context)
        agent = importer.find_agent_armature(context)
        if not props_mod.attach_defuser(context, session.get(), root, agent, sag=context.window_manager.cs2rig_cable_sag):
            self.report({"WARNING"}, "Select a handheld defuser and an imported agent first.")
            return {"CANCELLED"}
        _sync_prop_controls(context)
        self.report({"INFO"}, f"Put {props_mod.prop_label(root)} in {agent.name}'s left hand.")
        return {"FINISHED"}


class CS2RIG_OT_detach_defuser(bpy.types.Operator):
    bl_idname = "cs2rig.detach_defuser"
    bl_label = "Detach from Hand"
    bl_description = "Take the handheld defuser out of the agent's hand and stand it on the floor beside them"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = props_mod.find_prop(context)
        return props_mod.defuser_is(root) and props_mod.defuser_attached(root)

    @_reports_errors
    def execute(self, context):
        root = props_mod.find_prop(context)
        label = props_mod.prop_label(root)
        if not props_mod.detach_defuser(context, root):
            self.report({"WARNING"}, "There is no held defuser to detach.")
            return {"CANCELLED"}
        _sync_prop_controls(context)
        self.report({"INFO"}, f"Set {label} down on the floor.")
        return {"FINISHED"}


class CS2RIG_OT_connect_defuser_c4(bpy.types.Operator):
    bl_idname = "cs2rig.connect_defuser_c4"
    bl_label = "Connect to C4"
    bl_description = "Snap the defuser's cable target onto the C4 and follow the bomb wherever it goes"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = props_mod.find_prop(context)
        return props_mod.defuser_is(root) and bool(props_mod.c4_roots())

    @_reports_errors
    def execute(self, context):
        root = props_mod.find_prop(context)
        c4 = props_mod.preferred_c4(props_mod.defuser_agent(root))
        if c4 is None or not props_mod.connect_defuser_to_c4(context, root, c4):
            self.report({"WARNING"}, "Import or hold a C4 first.")
            return {"CANCELLED"}
        _sync_prop_controls(context)
        self.report({"INFO"}, "Connected the defuser's cables to the C4.")
        return {"FINISHED"}


class CS2RIG_OT_disconnect_defuser_c4(bpy.types.Operator):
    bl_idname = "cs2rig.disconnect_defuser_c4"
    bl_label = "Disconnect from C4"
    bl_description = "Unplug the defuser's cable target from the C4, leaving it where it is"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        root = props_mod.find_prop(context)
        return props_mod.defuser_is(root) and props_mod.defuser_c4(root) is not None

    @_reports_errors
    def execute(self, context):
        root = props_mod.find_prop(context)
        props_mod.disconnect_defuser_from_c4(context, root)
        _sync_prop_controls(context)
        self.report({"INFO"}, "Unplugged the defuser's cables from the C4.")
        return {"FINISHED"}


class CS2RIG_OT_defuse_pose(bpy.types.Operator):
    bl_idname = "cs2rig.defuse_pose"
    bl_label = "Defuse Pose"
    bl_description = "Put the agent into CS2's defuse animation (crouching or standing) so the handheld multimeter sits cleanly"
    bl_options = {"REGISTER", "UNDO"}

    standing: BoolProperty(
        name="Standing",
        description="Use the standing defuse pose instead of crouching",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        root = props_mod.find_prop(context)
        agent = props_mod.defuser_agent(root) if props_mod.defuser_is(root) else None
        if agent is None:
            agent = importer.find_agent_armature(context)
        return agent is not None

    @_reports_errors
    def execute(self, context):
        root = props_mod.find_prop(context)
        agent = props_mod.defuser_agent(root) if props_mod.defuser_is(root) else None
        if agent is None:
            agent = importer.find_agent_armature(context)
        if agent is None:
            _report_error(self, context, "Import a third-person agent first.")
            return {"CANCELLED"}
        try:
            clip = props_mod.load_defuse_pose(context, session.get(), agent, standing=self.standing)
        except TypeError:
            clip = props_mod.load_defuse_pose(context, session.get(), agent)
        _sync_to_scene(context)
        self.report({"INFO"}, f"Loaded {catalog_mod.clip_label(clip)}.")
        return {"FINISHED"}


class CS2RIG_OT_apply_gloves(_CharacterOperator):
    bl_idname = "cs2rig.apply_gloves"
    bl_label = "Apply Gloves"
    bl_description = (
        "Put the chosen glove finish on the selected agent's or first-person rig's hands, with the Glove Wear and Glove Seed above. "
        "Made in the background the first time"
    )

    _timer = None
    _job = None

    @classmethod
    def poll(cls, context):
        if not _glove_items:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        chosen = context.window_manager.cs2rig_glove
        # A job cancelled by opening a file may still be finishing on its thread.
        return (
            super().poll(context)
            and chosen not in ("", "NONE")
            and (_glove_job is None or (not _job_active(_glove_job) and not _glove_job.busy))
        )

    def _start(self, context) -> gloves.GloveJob | None:
        global _glove_job
        wm = context.window_manager
        kit = _kits.get(wm.cs2rig_glove)
        if kit is None:
            _report_error(self, context, "Choose gloves first.")
            return None
        armature = importer.find_character_rig(context)
        if _glove_job is not None:
            _glove_job.cancel()
        _glove_job = gloves.GloveJob(session.get(), armature, kit, wm.cs2rig_glove_wear, wm.cs2rig_glove_seed)
        return _glove_job

    def _finish(self, context, job: gloves.GloveJob) -> set[str]:
        global _glove_job
        if _glove_job is job:
            _glove_job = None
        if job.cancelled:
            return {"CANCELLED"}
        _clear_error(context)
        log_mod.logger.info("gloves %s wear %.2f seed %d", job.kit.name, job.wear, job.seed)
        self.report({"INFO"}, f"Applied {gloves_mod.label(job.kit)}.")
        return {"FINISHED"}

    def _step(self, context, job: gloves.GloveJob) -> bool:
        armature = job.armature()
        if armature is None:
            return job.step(context)  # reports that the agent is gone
        with importer.working_on(context, armature):
            return job.step(context)

    @_reports_errors
    def execute(self, context):
        # Used by scripts and background runs: wait for the job.
        job = self._start(context)
        if job is None:
            return {"CANCELLED"}
        try:
            while not self._step(context, job):
                job.wait()
        except BaseException:
            global _glove_job
            if _glove_job is job:
                _glove_job = None
            raise
        return self._finish(context, job)

    def invoke(self, context, event):
        try:
            started = self._start(context)
        except RuntimeError as exc:
            log_mod.logger.error("apply_gloves failed: %s", exc)
            _report_error(self, context, str(exc))
            return {"CANCELLED"}
        if started is None:
            return {"CANCELLED"}
        self._job = started
        self._timer = context.window_manager.event_timer_add(0.25, window=context.window)
        context.window_manager.modal_handler_add(self)
        _redraw_panels(context)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        global _glove_job
        job = self._job
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if job is None or job.cancelled:
            context.window_manager.event_timer_remove(self._timer)
            # Keep the job while its thread lives, so Apply Gloves stays disabled.
            if job is not None and _glove_job is job and not job.busy:
                _glove_job = None
            return {"CANCELLED"}
        try:
            done = self._step(context, job)
        except Exception as exc:
            context.window_manager.event_timer_remove(self._timer)
            if _glove_job is job:
                _glove_job = None
            log_mod.logger.exception("applying gloves failed")
            _report_error(self, context, str(exc))
            _redraw_panels(context)
            return {"CANCELLED"}
        _redraw_panels(context)
        if not done:
            return {"PASS_THROUGH"}
        context.window_manager.event_timer_remove(self._timer)
        return self._finish(context, job)


def _redraw_panels(context) -> None:
    for area in context.screen.areas if context.screen else ():
        if area.type == "VIEW_3D":
            area.tag_redraw()


@bpy.app.handlers.persistent
def _forget_glove_job(*_args) -> None:
    """A file being opened ends a glove job: its agent belongs to the file being closed."""
    global _glove_job
    job = _glove_job
    if job is not None:
        job.cancel()
        if not job.busy:
            _glove_job = None


@bpy.app.handlers.persistent
def _forget_finish_job(*_args) -> None:
    """A file being opened ends a finish job: its weapon belongs to the file being closed."""
    global _finish_job
    job = _finish_job
    if job is not None:
        job.cancel()
        if not job.busy:
            _finish_job = None


@bpy.app.handlers.persistent
def _forget_map_job(*_args) -> None:
    """A file being opened ends a map build: its result belongs to the file being closed."""
    global _map_job
    maps.invalidate_ui_caches()
    job, _map_job = _map_job, None
    if job is not None:
        job.cancel()


@bpy.app.handlers.persistent
def _forget_preview_job(*_args) -> None:
    """A file being opened ends clip previews: the old window manager's modal operator is gone."""
    global _preview_job
    job, _preview_job = _preview_job, None
    if job is not None:
        job.cancel()


@bpy.app.handlers.persistent
def _forget_live_crop(*_args) -> None:
    """A file being opened stops Live View streaming before the current scene goes away."""
    mapcrop_mod.stop_live_crop(None, restore=False)


def _on_crop_radius_changed(self, context) -> None:
    """Resize the Live View distance bubble immediately when the Crop Radius slider moves."""
    if context is None:
        return
    mapcrop_mod.set_live_radius(context, self.cs2rig_crop_radius)


class CS2RIG_OT_remove_gloves(_CharacterOperator):
    bl_idname = "cs2rig.remove_gloves"
    bl_label = "Remove Gloves"
    bl_description = "Give the agent or first-person rig its default gloves back"

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and bool(gloves.worn_gloves(armature))

    @_reports_errors
    def execute(self, context):
        gloves.remove_gloves(importer.find_character_rig(context))
        return {"FINISHED"}


class CS2RIG_OT_build_rig(_CharacterOperator):
    bl_idname = "cs2rig.build_rig"
    bl_label = "Add Pose Controls"
    bl_description = (
        "Add the control rig: IK arms with calibrated poles and per-finger curl; full-body agents "
        "also get legs, spine, head and eye tracking. Game clips keep working"
    )

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and not (rig.has_rig(armature) or fp_rig.has_rig(armature))

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        importer.require_visible(armature)
        module = _pose_rig(armature)
        limbs = module.build_rig(context, armature)
        self.report({"INFO"}, f"Added controls to {len(limbs)} limbs.")
        return {"FINISHED"}


class CS2RIG_OT_remove_rig(_CharacterOperator):
    bl_idname = "cs2rig.remove_rig"
    bl_label = "Remove Pose Controls"
    bl_description = "Remove the pose controls from the selected agent or first-person arms. Limbs under IK go back to the game clip"

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and (
            rig.RIG_VERSION_PROP in armature.keys() or fp_rig.FP_RIG_VERSION_PROP in armature.keys()
        )

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        importer.require_visible(armature)
        module = _pose_rig(armature)
        module.remove_rig(context, armature)
        return {"FINISHED"}


class CS2RIG_OT_pose_mode(bpy.types.Operator):
    bl_idname = "cs2rig.pose_mode"
    bl_label = "Switch to Pose Mode"
    bl_description = "Show the rig's pose controls, where they can be moved"

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and _pose_rig(armature).has_rig(armature) and context.mode != "POSE"

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        importer.require_visible(armature)
        module = _pose_rig(armature)
        if module.clip_mode(armature):
            module.enter_rig_mode(armature)
        importer._make_active(context, armature)
        bpy.ops.object.mode_set(mode="POSE")
        return {"FINISHED"}


def _limb_name(limb: str, side: str) -> str:
    return f"{'left' if side == 'L' else 'right'} {limb}"


class CS2RIG_OT_clip_mode(_CharacterOperator):
    bl_idname = "cs2rig.clip_mode"
    bl_label = "Clip Mode"
    bl_description = (
        "Play game clips on the raw skeleton (Clip Mode), or hand the character back to the "
        "controls (Rig Mode). Switching back to Rig Mode keeps the pose the clip is showing"
    )

    clip: BoolProperty()

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and _pose_rig(armature).has_rig(armature)

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        module = _pose_rig(armature)
        if self.clip:
            module.set_clip_mode(armature, True)
        else:
            module.enter_rig_mode(armature)
        return {"FINISHED"}


class CS2RIG_OT_select_controls(_CharacterOperator):
    bl_idname = "cs2rig.select_controls"
    bl_label = "Select Controls"
    bl_description = "Select every control bone, so they can be moved together"

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and _pose_rig(armature).has_rig(armature)

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        importer.require_visible(armature)
        module = _pose_rig(armature)
        if module.clip_mode(armature):
            module.enter_rig_mode(armature)
        importer._make_active(context, armature)
        if context.mode != "POSE":
            bpy.ops.object.mode_set(mode="POSE")
        for pose_bone in armature.pose.bones:
            pose_bone.select = pose_bone.name.startswith(rig.CTL)
        return {"FINISHED"}


class CS2RIG_OT_snap_limb(_CharacterOperator):
    bl_idname = "cs2rig.snap_limb"
    bl_label = "Switch Limb"
    bl_description = "Switch this limb between the game pose (FK) and its IK control without moving it"

    limb: StringProperty()
    side: StringProperty()
    to_ik: BoolProperty()

    @classmethod
    def description(cls, context, properties):
        name = _limb_name(properties.limb, properties.side)
        if properties.to_ik:
            return f"Switch the {name} to its IK control without moving it"
        return f"Return the {name} to the game clip without moving it"

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and _pose_rig(armature).has_rig(armature)

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        module = _pose_rig(armature)
        if (self.limb, self.side) not in module.rigged_limbs(armature):
            _report_error(self, context, "This limb has no IK controls.")
            return {"CANCELLED"}
        snap = module.snap_ik_to_fk if self.to_ik else module.snap_fk_to_ik
        snap(context, armature, self.limb, self.side)
        return {"FINISHED"}


class CS2RIG_OT_set_follow(_CharacterOperator):
    bl_idname = "cs2rig.set_follow"
    bl_label = "Follow"
    bl_description = "Make the weapon follow the right hand, or the left hand follow the weapon, without moving anything"

    prop: StringProperty()
    on: BoolProperty()

    @classmethod
    def poll(cls, context):
        armature = importer.find_character_rig(context)
        return armature is not None and _pose_rig(armature).has_rig(armature)

    @_reports_errors
    def execute(self, context):
        armature = importer.find_character_rig(context)
        module = _pose_rig(armature)
        if self.prop not in module.follows(armature):
            _report_error(self, context, "This rig has no such control.")
            return {"CANCELLED"}
        module.set_follow(context, armature, self.prop, self.on)
        return {"FINISHED"}


class CS2RIG_OT_build_part_rig(bpy.types.Operator):
    bl_idname = "cs2rig.build_part_rig"
    bl_label = "Add Part Controls"
    bl_description = (
        "Add a control to every moving part of the selected weapon - magazine, bolt, slide, trigger, "
        "suppressor, blade and the rest - without touching the game's own bones"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and not weapon_rig.has_rig(target) and bool(weapon_rig.parts(target))

    @_reports_errors
    def execute(self, context):
        root = importer.weapon_root(importer.find_weapon_target(context))
        importer.require_visible(root)
        bones = weapon_rig.build(root)
        self.report({"INFO"}, f"Added {len(bones)} part controls.")
        return {"FINISHED"}


class CS2RIG_OT_remove_part_rig(bpy.types.Operator):
    bl_idname = "cs2rig.remove_part_rig"
    bl_label = "Remove Part Controls"
    bl_description = "Remove the weapon's part controls, leaving the weapon exactly as it was imported"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and weapon_rig.has_rig(target)

    @_reports_errors
    def execute(self, context):
        root = importer.weapon_root(importer.find_weapon_target(context))
        importer.require_visible(root)
        weapon_rig.remove(root)
        return {"FINISHED"}


class CS2RIG_OT_part_clip_mode(bpy.types.Operator):
    bl_idname = "cs2rig.part_clip_mode"
    bl_label = "Part Clip Mode"
    bl_description = (
        "Play the weapon's clip on its raw bones (Clip Mode), or hand it back to the part controls "
        "(Rig Mode). Switching back keeps the pose the clip is showing"
    )

    clip: BoolProperty()

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and weapon_rig.has_rig(target)

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        if not weapon_rig.set_clip_mode(target, self.clip):
            _report_error(self, context, "This weapon has no part controls.")
            return {"CANCELLED"}
        return {"FINISHED"}


class CS2RIG_OT_select_parts(bpy.types.Operator):
    bl_idname = "cs2rig.select_parts"
    bl_label = "Select Parts"
    bl_description = "Show the weapon's Pose Mode and select every part control, so they can be moved together"

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and weapon_rig.has_rig(target)

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        count = weapon_rig.select_controls(context, target)
        if not count:
            _report_error(self, context, "This weapon has no part controls.")
            return {"CANCELLED"}
        return {"FINISHED"}


class CS2RIG_OT_add_map(bpy.types.Operator):
    bl_idname = "cs2rig.add_map"
    bl_label = "Add Map"
    bl_description = (
        "Bring the chosen map into the scene. The first time, the map is converted and built "
        "into its own file, which takes a few minutes and about 1 GB of disk"
    )
    bl_options = {"REGISTER", "UNDO"}

    # Set by a row's Rebuild button only; never remembered for the plain Add Map button.
    name: StringProperty(options={"SKIP_SAVE"})
    rebuild: BoolProperty(options={"SKIP_SAVE"})
    _timer = None

    @classmethod
    def poll(cls, context):
        if _building() is not None or not _maps:
            return False
        wm = getattr(context, "window_manager", None)
        return wm is not None and getattr(wm, "cs2rig_map", "") not in ("", "NONE")

    def _chosen(self, context) -> catalog_mod.GameMap:
        game_map = _maps.get(self.name) or _maps.get(context.window_manager.cs2rig_map)
        if game_map is None:
            raise RuntimeError("Choose a map first.")
        if game_map.name in maps.maps_in_scene(context.scene) and not self.rebuild:
            raise RuntimeError(f"{game_map.name} is already in this scene.")
        return game_map

    def _add(self, context, library, game_map):
        if self.rebuild and game_map.name in maps.maps_in_scene(context.scene):
            if mapcrop_mod.crop_state(context, game_map.name) is not None:
                # The crop links objects from the library that is about to reload.
                mapcrop_mod.reset_crop(context, game_map.name)
            maplive_mod.reset(context.scene, game_map.name)
            if not maps.reload_map(game_map.name):
                self.report({"WARNING"}, f"Rebuilt {game_map.name}. The copy in this scene is unchanged.")
                return {"FINISHED"}
            maplive_mod.initialize(context.scene, game_map.name)
            _sync_live_controls(context)
            _sync_hdri_controls(context)
            self.report({"INFO"}, f"Rebuilt {game_map.name}.")
            return {"FINISHED"}
        link = context.window_manager.cs2rig_map_link
        use_map = context.window_manager.cs2rig_map_sky
        collection = maps.add_map(context, library, game_map.name, link)
        if collection is None:
            self.report({"INFO"}, f"Linked {game_map.name} to its new file.")
            _sync_live_controls(context)
            return {"FINISHED"}
        maps.add_sky(context.scene, game_map.name, library, collection, link, use_map)
        try:
            mapnav.ensure_spots(session.get(), game_map.name, collection)
        except Exception:
            log_mod.logger.exception("reading the map locations of %s failed", game_map.name)
        probes = maps.probe_worlds(collection)
        if probes:
            context.window_manager.cs2rig_map_probe = f"{game_map.name}|{int(probes[0]['index'])}"
        _sync_live_controls(context)
        _sync_hdri_controls(context)
        world = context.scene.world
        real = world is not None and world.get(MAP_NAME_PROP) == game_map.name
        if not use_map:
            sky = " Map sky and lights left off."
        elif real:
            sky = " Real CS2 sky and map lights applied."
        elif context.scene.world is not None:
            sky = " Map lights applied; the scene already had a sky."
        else:
            sky = " A plain sky was added for light."
        self.report({"INFO"}, f"{'Linked' if link else 'Appended'} {game_map.name}.{sky}")
        return {"FINISHED"}

    @_reports_errors
    def execute(self, context):
        # Used by scripts and background runs: wait for the build.
        game_map = self._chosen(context)
        res_8k = bool(context.window_manager.cs2rig_lightmap_8k)
        library = maps.build_library(session.get(), game_map, bpy.app.binary_path, force=self.rebuild, res_8k=res_8k)
        return self._add(context, library, game_map)

    def invoke(self, context, event):
        global _map_job
        try:
            game_map = self._chosen(context)
            current = session.get()
            library = maps.prepare_library(current, game_map)
            maps.relink_linked_maps(current.cache.map_root)  # other scenes may link the old place
            if library.is_file() and not self.rebuild:
                return self._add(context, library, game_map)
        except RuntimeError as exc:
            log_mod.logger.error("%s failed: %s", _op_name(self), exc)
            _report_error(self, context, str(exc))
            return {"CANCELLED"}
        res_8k = bool(context.window_manager.cs2rig_lightmap_8k)
        _map_job = maps.BuildJob(current, game_map, force=self.rebuild, res_8k=res_8k)
        log_mod.logger.info("%s %s", "rebuilding" if self.rebuild else "building", game_map.name)
        self._timer = context.window_manager.event_timer_add(1.0, window=context.window)
        context.window_manager.modal_handler_add(self)
        self.report({"INFO"}, f"Building {game_map.name}. Blender stays usable; this takes a few minutes.")
        return {"RUNNING_MODAL"}
    def modal(self, context, event):
        global _map_job
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if _map_job is None:
            context.window_manager.event_timer_remove(self._timer)
            return {"CANCELLED"}
        for area in context.screen.areas if context.screen else ():
            if area.type == "VIEW_3D":
                area.tag_redraw()  # keeps the elapsed time in the panel moving
        if _map_job.running:
            return {"PASS_THROUGH"}
        job, _map_job = _map_job, None
        context.window_manager.event_timer_remove(self._timer)
        if job.cancelled:
            log_mod.logger.info("stopped building %s", job.game_map.name)
            self.report({"INFO"}, f"Stopped building {job.game_map.name}.")
            return {"CANCELLED"}
        if job.error:
            log_mod.logger.error("building %s failed: %s", job.game_map.name, job.error)
            _report_error(self, context, job.error)
            return {"CANCELLED"}
        log_mod.logger.info("built %s", job.game_map.name)
        try:
            return self._add(context, job.library, job.game_map)
        except RuntimeError as exc:
            log_mod.logger.error("%s failed: %s", _op_name(self), exc)
            _report_error(self, context, str(exc))
            return {"CANCELLED"}


class CS2RIG_OT_add_map_environment(bpy.types.Operator):
    bl_idname = "cs2rig.add_map_environment"
    bl_label = "Add Map Environment"
    bl_description = (
        "Add this map's real HDR sky, sun, interior lights, distance fog, indoor cubemap probes "
        "and teleport locations in a few seconds, without building map geometry"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if _building() is not None or not _maps:
            return False
        wm = getattr(context, "window_manager", None)
        return wm is not None and getattr(wm, "cs2rig_map", "") not in ("", "NONE")

    @_reports_errors
    def execute(self, context):
        game_map = _maps.get(context.window_manager.cs2rig_map)
        if game_map is None:
            raise RuntimeError("Choose a map first.")
        started = time.monotonic()
        top = maplive_mod.add_map_environment(context, session.get(), game_map)
        seconds = time.monotonic() - started
        log_mod.logger.info("added %s environment in %.1f s", game_map.name, seconds)
        probes = maps.probe_worlds(top)
        if probes:
            context.window_manager.cs2rig_map_probe = f"{game_map.name}|{int(probes[0]['index'])}"
        _sync_hdri_controls(context)
        _sync_live_controls(context)
        self.report(
            {"INFO"},
            f"Added {game_map.name} environment: {int(top.get('cs2rig_light_count', 0))} lights, "
            f"{len(probes)} indoor cubemaps in {seconds:.1f} s.",
        )
        return {"FINISHED"}


class CS2RIG_OT_reset_map_default(bpy.types.Operator):
    bl_idname = "cs2rig.reset_map_default"
    bl_label = "Reset to Default"
    bl_description = (
        "Remove live lighting, fog, animated prop and wetness changes for this map "
        "and put its own sky, sun and lights back"
    )
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(default="")

    @classmethod
    def poll(cls, context):
        return bool(maps.maps_in_scene(context.scene))

    @_reports_errors
    def execute(self, context):
        name = self.name or _target_live_map(context)
        collection = maps.maps_in_scene(context.scene).get(name)
        if collection is None:
            raise RuntimeError("No map in this scene to reset.")
        maplive_mod.reset(context.scene, name, collection)
        _sync_live_controls(context, name)
        _sync_hdri_controls(context)
        self.report({"INFO"}, f"Restored {name} to its map default.")
        return {"FINISHED"}


class CS2RIG_OT_remove_map(bpy.types.Operator):
    bl_idname = "cs2rig.remove_map"
    bl_label = "Remove Map"
    bl_description = "Take this map out of the scene. Its built file stays, so adding it again is quick"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty()

    @_reports_errors
    def execute(self, context):
        if self.name in maps.maps_in_scene(context.scene):
            maps.remove_map(context.scene, self.name)
        else:
            maps.remove_missing_map(self.name)
        _sync_live_controls(context)
        return {"FINISHED"}


class CS2RIG_OT_upgrade_map_lightmaps(bpy.types.Operator):
    bl_idname = "cs2rig.upgrade_map_lightmaps"
    bl_label = "Upgrade Map for Lightmaps"
    bl_description = (
        "Add baked CS2 irradiance lightmaps to this map's cached library in place, "
        "without re-exporting its geometry"
    )
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(default="")

    @classmethod
    def poll(cls, context):
        return bool(maps.maps_in_scene(context.scene))

    @_reports_errors
    def execute(self, context):
        name = self.name or _target_live_map(context)
        collection = maps.maps_in_scene(context.scene).get(name)
        if collection is None:
            raise RuntimeError("No map in this scene to upgrade.")
        if maps.is_environment_only(collection):
            raise RuntimeError(f"{name} is an environment-only map with no geometry to lightmap.")
        current = session.get()
        game_map = _maps.get(name)
        if game_map is None:
            game_map = catalog_mod.GameMap(name, str(Path(current.install.maps_dir) / f"{name}.vpk"))
        res_8k = bool(context.window_manager.cs2rig_lightmap_8k)
        started = time.monotonic()
        maps.upgrade_map_lightmaps(current, game_map, bpy.app.binary_path, res_8k=res_8k)
        reloaded = collection.library is not None
        if reloaded:
            if not maps.reload_map(name):
                self.report({"WARNING"}, f"Upgraded {name}, but its library could not be reloaded.")
                return {"FINISHED"}
            collection = maps.maps_in_scene(context.scene).get(name)
            if collection is not None and maplive_mod.has_state(context.scene, name):
                maplive_mod.apply_live(context.scene, name, collection)
        else:
            self.report(
                {"WARNING"},
                f"Upgraded the cached {name} library, but the map in this scene is a copy; rebuild it to get lightmaps.",
            )
        _sync_live_controls(context, name)
        _sync_hdri_controls(context)
        res = maplive_mod.lightmap_res(collection) if collection is not None else 0
        label = f"{res} x {res} " if res else ""
        self.report({"INFO"}, f"Added {label}baked lightmaps to {name} in {time.monotonic() - started:.0f} s.")
        return {"FINISHED"}


class CS2RIG_OT_apply_map_sky(bpy.types.Operator):
    bl_idname = "cs2rig.apply_map_sky"
    bl_label = "Apply Map Sky and Lights"
    bl_description = "Put this map's real CS2 sky in the scene and show its lights again"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty()

    @_reports_errors
    def execute(self, context):
        collection = maps.maps_in_scene(context.scene).get(self.name)
        if collection is None:
            _report_error(self, context, f"{self.name} is not in this scene.")
            return {"CANCELLED"}
        library = maps.library_path(session.get(), _maps[self.name]) if self.name in _maps else None
        if not maps.apply_map_sky(context.scene, self.name, library, collection):
            _report_error(self, context, f"{self.name} was built without a sky. Rebuild it to get one.")
            return {"CANCELLED"}
        _sync_live_controls(context)
        _sync_hdri_controls(context)
        self.report({"INFO"}, f"Applied {self.name}'s sky and lights.")
        return {"FINISHED"}


class CS2RIG_OT_apply_map_probes(bpy.types.Operator):
    bl_idname = "cs2rig.apply_map_probes"
    bl_label = "Apply Indoor Cubemap"
    bl_description = (
        "Light the scene with one of this map's baked indoor cubemap HDR probes. "
        "Pick which one in the Cubemap Probe list"
    )
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty()
    index: IntProperty(default=-1)  # -1: the probe picked in the panel, else the map's best one

    @_reports_errors
    def execute(self, context):
        collection = maps.maps_in_scene(context.scene).get(self.name)
        if collection is None:
            _report_error(self, context, f"{self.name} is not in this scene.")
            return {"CANCELLED"}
        index = self.index if self.index >= 0 else _chosen_probe(context, self.name)
        if not maps.probe_worlds(collection):
            _report_error(self, context, f"{self.name} has no baked indoor cubemap probes.")
            return {"CANCELLED"}
        library = maps.library_path(session.get(), _maps[self.name]) if self.name in _maps else None
        applied = maps.apply_map_probes(context.scene, self.name, library, collection, index if index >= 0 else None)
        if applied is None:
            _report_error(self, context, f"{self.name}'s cubemap probe could not be loaded. Rebuild the map.")
            return {"CANCELLED"}
        context.window_manager.cs2rig_map_probe = f"{self.name}|{applied}"
        _sync_live_controls(context)
        _sync_hdri_controls(context)
        self.report({"INFO"}, f"Applied {self.name}'s indoor cubemap {applied}.")
        return {"FINISHED"}


class CS2RIG_OT_teleport_to_spot(bpy.types.Operator):
    bl_idname = "cs2rig.teleport_to_spot"
    bl_label = "Teleport"
    bl_description = (
        "Move the active agent, first-person root, studio or camera to this map location, "
        "standing on the map floor and facing the map's own yaw"
    )
    bl_options = {"REGISTER", "UNDO"}

    target: StringProperty(
        name="Target",
        description="What to move. Auto uses the active agent, first-person rig, studio or camera",
        default="auto",
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        return bool(_spot_choices) or bool(mapnav.spots_in_scene(context))

    @_reports_errors
    def execute(self, context):
        chosen = _chosen_spot(context)
        if chosen is None:
            _report_error(self, context, "Choose a map location first. Add a map to read its locations.")
            return {"CANCELLED"}
        map_name, spot = chosen
        kind, _obj, _location = mapnav.teleport(context, map_name, spot, self.target)
        self.report({"INFO"}, f"Moved the {kind} to {spot.label} in {map_name}.")
        return {"FINISHED"}


class CS2RIG_OT_map_camera_view(bpy.types.Operator):
    bl_idname = "cs2rig.map_camera_view"
    bl_label = "Camera View"
    bl_description = "Put the scene camera at this map camera's exact position, angles and FOV"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        chosen = _chosen_spot(context)
        return chosen is not None and chosen[1].kind == "camera"

    @_reports_errors
    def execute(self, context):
        chosen = _chosen_spot(context)
        if chosen is None or chosen[1].kind != "camera":
            _report_error(self, context, "Choose a map camera first.")
            return {"CANCELLED"}
        map_name, spot = chosen
        camera = mapnav.snap_camera(context, map_name, spot)
        context.scene.camera = camera
        self.report({"INFO"}, f"Scene camera is at {spot.label} in {map_name}.")
        return {"FINISHED"}


class CS2RIG_OT_crop_map_view(bpy.types.Operator):
    bl_idname = "cs2rig.crop_map_view"
    bl_label = "Crop Around View"
    bl_description = (
        "Keep only the map geometry, interior lights and sun within the crop radius of your "
        "current 3D view or active Camera (including after Walk/Fly mode), cutting boundary "
        "surfaces cleanly for renders. The map's real HDR sky stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(maps.maps_in_scene(context.scene))

    @_reports_errors
    def execute(self, context):
        map_name = _target_crop_map(context)
        if not map_name:
            _report_error(self, context, "Add a map to the scene first.")
            return {"CANCELLED"}
        radius = context.window_manager.cs2rig_crop_radius
        state = mapcrop_mod.crop_map_to_view(context, map_name, radius)
        self.report(
            {"INFO"},
            f"Cropped {map_name} around {state.spot_label}: {state.kept_objects:,} of {state.total_objects:,} objects.",
        )
        return {"FINISHED"}


class CS2RIG_OT_toggle_live_crop(bpy.types.Operator):
    bl_idname = "cs2rig.toggle_live_crop"
    bl_label = "Live View"
    bl_description = (
        "Stream nearby map objects and interior lights within the crop radius as you orbit, "
        "walk/fly, or move through a Camera. Press Crop Around View anytime to cut cleanly for renders"
    )

    @classmethod
    def poll(cls, context):
        return bool(maps.maps_in_scene(context.scene))

    @_reports_errors
    def execute(self, context):
        if mapcrop_mod.is_live_active(context):
            mapcrop_mod.stop_live_crop(context, restore=True)
            self.report({"INFO"}, "Live View off: the whole map is back.")
            return {"FINISHED"}
        map_name = _target_crop_map(context)
        if not map_name:
            _report_error(self, context, "Add a map to the scene first.")
            return {"CANCELLED"}
        radius = context.window_manager.cs2rig_crop_radius
        state = mapcrop_mod.start_live_crop(context, map_name, radius)
        self.report(
            {"INFO"},
            f"Live View on for {map_name} ({state.kept_objects:,} of {state.total_objects:,} objects).",
        )
        return {"FINISHED"}


class CS2RIG_OT_crop_map_area(bpy.types.Operator):
    bl_idname = "cs2rig.crop_map_area"
    bl_label = "Crop to Location"
    bl_description = (
        "Keep only the map geometry, interior lights and sun within the crop radius of this "
        "location, so the viewport and renders only evaluate the area being composed on. "
        "The map's real HDR sky stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _chosen_spot(context) is not None

    @_reports_errors
    def execute(self, context):
        chosen = _chosen_spot(context)
        if chosen is None:
            _report_error(self, context, "Choose a map location first. Add a map to read its locations.")
            return {"CANCELLED"}
        map_name, spot = chosen
        radius = context.window_manager.cs2rig_crop_radius
        state = mapcrop_mod.crop_map(context, map_name, spot, radius)
        self.report(
            {"INFO"},
            f"Cropped {map_name} to {spot.label}: {state.kept_objects:,} of {state.total_objects:,} objects.",
        )
        return {"FINISHED"}


class CS2RIG_OT_reset_map_crop(bpy.types.Operator):
    bl_idname = "cs2rig.reset_map_crop"
    bl_label = "Reset Crop"
    bl_description = "Bring the whole map back, with every object, face and light the crop hid"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty()

    @classmethod
    def poll(cls, context):
        return bool(mapcrop_mod.cropped_maps(context))

    @_reports_errors
    def execute(self, context):
        name = self.name or _crop_map_name(context)
        if not name:
            _report_error(self, context, "No map in this scene is cropped.")
            return {"CANCELLED"}
        if not mapcrop_mod.reset_crop(context, name):
            _report_error(self, context, f"{name} is not cropped.")
            return {"CANCELLED"}
        self.report({"INFO"}, f"The whole of {name} is back.")
        return {"FINISHED"}


class CS2RIG_OT_import_campath(bpy.types.Operator, ImportHelper):
    bl_idname = "cs2rig.import_campath"
    bl_label = "Import Camera Path"
    bl_description = (
        "Import an HLAE campath XML or BVH, or a SourceMVM-compatible campath.json, "
        "as a camera keyframed at the scene's frame rate"
    )
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: StringProperty(default="*.xml;*.bvh;*.json", options={"HIDDEN"})
    start_frame: IntProperty(
        name="Start Frame",
        description="The scene frame the first camera path key lands on",
        default=1,
        min=0,
    )
    fov: FloatProperty(
        name="BVH FOV",
        description="Field of view for a BVH camera export, which does not store one",
        default=90.0,
        min=campath_core.MIN_FOV,
        max=campath_core.MAX_FOV,
    )
    tick_rate: FloatProperty(
        name="JSON Tick Rate",
        description="Demo ticks per second for a campath.json's DemoTick values",
        default=campath_core.DEFAULT_TICK_RATE,
        min=1.0,
        max=1000.0,
    )

    @_reports_errors
    def execute(self, context):
        if not self.filepath:
            _report_error(self, context, "Choose a camera path file first.")
            return {"CANCELLED"}
        path = campath_core.load(Path(self.filepath), tick_rate=self.tick_rate)
        camera, first, last = campath_mod.import_path(
            context,
            path,
            start_frame=self.start_frame,
            fov=self.fov if path.kind == "hlae-bvh" else None,
        )
        self.report(
            {"INFO"},
            f"Imported {Path(self.filepath).name} as {camera.name}: frames {first} to {last} at {campath_mod.scene_fps(context.scene):g} FPS.",
        )
        return {"FINISHED"}


class CS2RIG_OT_apply_hdri(bpy.types.Operator):
    bl_idname = "cs2rig.apply_hdri"
    bl_label = "Apply HDRI"
    bl_description = (
        "Light the scene with the chosen CS2 or custom HDRI, in one click. It takes about a second the first time, "
        "then it is instant; Strength, Rotation, Temperature and Background adjust it live"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _hdri_skies:
            cls.poll_message_set(_NEEDS_REFRESH)
            return False
        return context.scene is not None

    @_reports_errors
    def execute(self, context):
        skybox = _hdri_skies.get(context.window_manager.cs2rig_hdri)
        if skybox is None:
            _report_error(self, context, "Choose a CS2 HDRI first.")
            return {"CANCELLED"}
        current = session.get()
        sky = current.extract_hdri(skybox)
        hdri.apply(context.scene, sky)
        _sync_hdri_controls(context)
        self.report({"INFO"}, f"Lit with {sky.label}. Adjust it with Strength, Rotation, Temperature and Background.")
        return {"FINISHED"}


class CS2RIG_OT_load_custom_hdri(bpy.types.Operator, ImportHelper):
    bl_idname = "cs2rig.load_custom_hdri"
    bl_label = "Load HDRI File"
    bl_description = "Load any local .exr or .hdr environment map onto the scene"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".exr"
    filter_glob: StringProperty(default="*.exr;*.hdr", options={"HIDDEN"})

    @_reports_errors
    def execute(self, context):
        path = Path(bpy.path.abspath(self.filepath))
        if not path.is_file():
            _report_error(self, context, f"HDRI file not found: {path}")
            return {"CANCELLED"}
        skybox = hdri_core.Skybox(
            key=hdri_core.custom_hdri_key(path),
            label=path.stem,
            category="custom",
            source_kind="file",
            file_path=str(path),
        )
        sky = hdri_core.extract(None, path, skybox, path.parent)
        hdri.apply(context.scene, sky)
        try:
            current = session.get()
            hdri.ensure_thumbnail(path, current.cache.hdri_thumb_dir / f"{sky.key}.png")
        except RuntimeError:
            pass
        _sync_hdri_controls(context)
        self.report({"INFO"}, f"Loaded custom HDRI: {sky.label}.")
        return {"FINISHED"}


class CS2RIG_OT_remove_hdri(bpy.types.Operator):
    bl_idname = "cs2rig.remove_hdri"
    bl_label = "Remove HDRI"
    bl_description = "Take the CS2 sky off the scene and put back the world it replaced"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.scene is not None and hdri.is_standalone_hdri(context.scene.world)

    @_reports_errors
    def execute(self, context):
        if not hdri.remove(context.scene):
            _report_error(self, context, "The scene has no CS2 HDRI to remove.")
            return {"CANCELLED"}
        self.report({"INFO"}, "Removed the CS2 HDRI.")
        return {"FINISHED"}


class CS2RIG_OT_add_studio(bpy.types.Operator):
    bl_idname = "cs2rig.add_studio"
    bl_label = "Add Studio"
    bl_description = "Add 3-point studio lights, a backdrop and a camera framed to the active agent or selection"
    bl_options = {"REGISTER", "UNDO"}

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        preset = studio_core.get_preset(wm.cs2rig_studio_preset)
        studio.add_or_update_studio(
            context,
            preset.key,
            backdrop_mode=wm.cs2rig_studio_backdrop_mode,
            framing=wm.cs2rig_studio_framing,
            focal_length=wm.cs2rig_studio_focal,
            dof_enabled=wm.cs2rig_studio_dof,
            dof_fstop=wm.cs2rig_studio_dof_fstop,
            exposure=wm.cs2rig_studio_exposure,
            rig_rotation=wm.cs2rig_studio_rig_rotation,
            key_scale=wm.cs2rig_studio_key_scale,
            fill_scale=wm.cs2rig_studio_fill_scale,
            rim_scale=wm.cs2rig_studio_rim_scale,
            floor_roughness=wm.cs2rig_studio_floor_roughness,
        )
        _sync_studio_controls(context)
        self.report({"INFO"}, f"Studio ready ({preset.label}).")
        return {"FINISHED"}


class CS2RIG_OT_remove_studio(bpy.types.Operator):
    bl_idname = "cs2rig.remove_studio"
    bl_label = "Remove Studio"
    bl_description = "Remove the studio lights, backdrop, camera and turntable without touching anything else"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return studio.has_studio(context.scene)

    @_reports_errors
    def execute(self, context):
        studio.remove_studio(context)
        self.report({"INFO"}, "Removed the studio.")
        return {"FINISHED"}


class CS2RIG_OT_frame_studio(bpy.types.Operator):
    bl_idname = "cs2rig.frame_studio"
    bl_label = "Frame Subject"
    bl_description = "Re-frame the studio camera, lights and backdrop around the active agent or selected object"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return studio.has_studio(context.scene)

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        studio.frame_subject(context, framing_key=wm.cs2rig_studio_framing, focal_mm=wm.cs2rig_studio_focal)
        _sync_studio_controls(context)
        self.report({"INFO"}, "Framed the studio on the subject.")
        return {"FINISHED"}


class CS2RIG_OT_toggle_turntable(bpy.types.Operator):
    bl_idname = "cs2rig.toggle_turntable"
    bl_label = "Turntable"
    bl_description = "Orbit the studio camera or lights 360 degrees across the scene frame range without altering agent animation"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return studio.has_studio(context.scene)

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        enable = not studio.has_turntable(context.scene)
        studio.set_turntable(
            context,
            enable,
            mode=wm.cs2rig_studio_turntable_mode,
            clockwise=wm.cs2rig_studio_turntable_cw,
        )
        self.report({"INFO"}, "Added 360° turntable." if enable else "Removed turntable.")
        return {"FINISHED"}


class CS2RIG_OT_save_studio_preset(bpy.types.Operator):
    bl_idname = "cs2rig.save_studio_preset"
    bl_label = "Save"
    bl_description = "Save the current Studio and HDRI setup as a named preset"
    bl_options = {"REGISTER"}

    name: StringProperty(name="Preset Name", description="The name to save this studio preset under")

    @classmethod
    def poll(cls, context):
        return context.scene is not None and (studio.has_studio(context.scene) or hdri.has_hdri(context.scene))

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        name = self.name.strip() or wm.cs2rig_studio_saved_name.strip()
        if not name and wm.cs2rig_studio_saved not in ("", "NONE"):
            name = wm.cs2rig_studio_saved
        if not name:
            _report_error(self, context, "Type a studio preset name first.")
            return {"CANCELLED"}
        preset = studio.capture_preset(context, name)
        session.studio_presets_store().save(preset)
        wm.cs2rig_studio_saved_name = preset.name
        _choose(wm, "cs2rig_studio_saved", preset.name, _studio_saved_enum(None, context))
        self.report({"INFO"}, f"Saved studio preset '{preset.name}'.")
        return {"FINISHED"}


class CS2RIG_OT_load_studio_preset(bpy.types.Operator):
    bl_idname = "cs2rig.load_studio_preset"
    bl_label = "Load"
    bl_description = "Apply a saved Studio and HDRI preset to the scene"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Preset Name", description="The saved studio preset to apply")

    @classmethod
    def poll(cls, context):
        return bool(session.studio_presets_store().names())

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        name = self.name.strip() or wm.cs2rig_studio_saved
        if not name or name == "NONE":
            _report_error(self, context, "Choose a saved studio preset first.")
            return {"CANCELLED"}
        preset = session.studio_presets_store().get(name)
        if preset is None:
            _report_error(self, context, f"Studio preset '{name}' is no longer there.")
            return {"CANCELLED"}
        sess = None
        try:
            sess = session.get()
        except RuntimeError:
            pass
        studio.apply_preset(context, sess, preset)
        _sync_to_scene(context)
        self.report({"INFO"}, f"Loaded studio preset '{preset.name}'.")
        return {"FINISHED"}


class CS2RIG_OT_delete_studio_preset(bpy.types.Operator):
    bl_idname = "cs2rig.delete_studio_preset"
    bl_label = "Delete Studio Preset"
    bl_description = "Delete a saved Studio preset"
    bl_options = {"REGISTER"}

    name: StringProperty(name="Preset Name", description="The saved studio preset to delete")

    @classmethod
    def poll(cls, context):
        return bool(session.studio_presets_store().names())

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        name = self.name.strip() or wm.cs2rig_studio_saved
        if not name or name == "NONE":
            _report_error(self, context, "Choose a saved studio preset first.")
            return {"CANCELLED"}
        if not session.studio_presets_store().delete(name):
            _report_error(self, context, f"Studio preset '{name}' is no longer there.")
            return {"CANCELLED"}
        if wm.cs2rig_studio_saved == name:
            wm.cs2rig_studio_saved = "NONE"
        self.report({"INFO"}, f"Deleted studio preset '{name}'.")
        return {"FINISHED"}


class CS2RIG_OT_apply_combat_vfx(bpy.types.Operator):
    bl_idname = "cs2rig.apply_combat_vfx"
    bl_label = "Add Shot FX"
    bl_description = "Add or update muzzle flash, fire light, 3D ejected shells, bullet tracer and barrel smoke on the active weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target) if target is not None else None
        return (
            root is not None
            and not importer.is_holstered_weapon(root)
            and combat_vfx.is_firearm(importer.weapon_key(root))
        )

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target)
        if root is None:
            _report_error(self, context, "Select or hold a firearm first.")
            return {"CANCELLED"}
        wkey = importer.weapon_key(root)
        sess = session.get()
        profile = sess.vfx_profile(wkey)
        if combat_vfx.has_fx(root):
            state = _vfx_state_from_wm(wm, wkey)
        else:
            fire_frame = combat_vfx.sync_fire_frame(context, root)
            base = vfx_core.default_state(profile, fire_frame=fire_frame, preset=str(wm.cs2rig_vfx_preset))
            state = vfx_core.VfxState(
                weapon_key=base.weapon_key,
                preset=base.preset,
                mode=str(wm.cs2rig_vfx_mode),
                fire_frame=fire_frame,
                burst_count=base.burst_count if str(wm.cs2rig_vfx_mode) == base.mode else max(1, int(wm.cs2rig_vfx_burst_count)),
                shot_phase=base.shot_phase,
                intensity=base.intensity,
                scale=base.scale,
                floor_z=float(wm.cs2rig_vfx_floor_z),
                seed=int(wm.cs2rig_vfx_seed),
                suppressed=base.suppressed,
                muzzle_on=base.muzzle_on,
                light_on=base.light_on,
                shells_on=base.shells_on,
                tracer_on=base.tracer_on,
                smoke_on=base.smoke_on,
                fire_mode=str(wm.cs2rig_vfx_fire_mode),
                recoil_kick=bool(wm.cs2rig_vfx_recoil_kick),
            )
        combat_vfx.apply_fx(context, sess, root, state)
        _sync_vfx_controls(context)
        self.report({"INFO"}, f"Applied Combat VFX ({vfx_core.get_preset(state.preset).label}) to {profile.label}.")
        return {"FINISHED"}


class CS2RIG_OT_fire_rpm_burst(bpy.types.Operator):
    bl_idname = "cs2rig.fire_rpm_burst"
    bl_label = "Fire RPM Burst"
    bl_description = "Keyframes an RPM-synced burst or full-auto spray starting on the current frame with procedural recoil and pooled 3D shells"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target) if target is not None else None
        return (
            root is not None
            and not importer.is_holstered_weapon(root)
            and combat_vfx.is_firearm(importer.weapon_key(root))
        )

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target)
        if root is None:
            _report_error(self, context, "Select or hold a firearm first.")
            return {"CANCELLED"}
        sess = session.get()
        wkey = importer.weapon_key(root)
        profile = sess.vfx_profile(wkey)
        persisted = combat_vfx.apply_rpm_burst(
            context,
            sess,
            root,
            fire_mode=str(wm.cs2rig_vfx_fire_mode),
            shots=max(1, min(vfx_core.MAX_RPM_BURST_SHOTS, int(wm.cs2rig_vfx_burst_count))),
            start_frame=max(1, int(context.scene.frame_current)),
            recoil_kick=bool(wm.cs2rig_vfx_recoil_kick),
            floor_z=float(wm.cs2rig_vfx_floor_z),
            intensity=float(wm.cs2rig_vfx_intensity),
            scale=float(wm.cs2rig_vfx_scale),
            seed=int(wm.cs2rig_vfx_seed),
        )
        _sync_vfx_controls(context)
        fps = float(context.scene.render.fps) / max(1e-6, float(context.scene.render.fps_base))
        self.report({"INFO"}, vfx_core.rpm_summary(profile, persisted.burst_count, fps=fps))
        return {"FINISHED"}


class CS2RIG_OT_remove_combat_vfx(bpy.types.Operator):
    bl_idname = "cs2rig.remove_combat_vfx"
    bl_label = "Remove FX"
    bl_description = "Remove all Combat VFX from the active weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        return target is not None and combat_vfx.has_fx(target)

    @_reports_errors
    def execute(self, context):
        target = importer.find_weapon_target(context)
        combat_vfx.remove_fx(target)
        self.report({"INFO"}, "Removed Combat VFX.")
        return {"FINISHED"}


class CS2RIG_OT_sync_vfx_fire_frame(bpy.types.Operator):
    bl_idname = "cs2rig.sync_vfx_fire_frame"
    bl_label = "Sync to Fire Clip"
    bl_description = "Set Fire Frame from the active shooting clip on the agent or weapon"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        target = importer.find_weapon_target(context)
        root = importer.weapon_root(target) if target is not None else None
        return (
            root is not None
            and not importer.is_holstered_weapon(root)
            and combat_vfx.is_firearm(importer.weapon_key(root))
        )

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        target = importer.find_weapon_target(context)
        frame = combat_vfx.sync_fire_frame(context, target)
        wm.cs2rig_vfx_fire_frame = frame
        self.report({"INFO"}, f"Synced Combat VFX fire frame to frame {frame}.")
        return {"FINISHED"}


class CS2RIG_OT_spawn_utility_fx(bpy.types.Operator):
    bl_idname = "cs2rig.spawn_utility_fx"
    bl_label = "Add at 3D Cursor"
    bl_description = "Spawn the selected CS2 Utility FX (Smoke, Molotov, Incendiary, HE Blast, or Flashbang) at the 3D cursor"
    bl_options = {"REGISTER", "UNDO"}

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        try:
            sess = session.get()
        except RuntimeError:
            sess = None
        fx_type = str(wm.cs2rig_util_fx_kind or "smoke_grenade")
        mode = str(wm.cs2rig_util_fx_mode or wf_core.MODE_FREEZE)
        state = wf_core.default_utility_state(
            fx_type,
            start_frame=max(1, context.scene.frame_current),
            mode=mode,
            smoke_style=str(wm.cs2rig_util_smoke_style or wf_core.SMOKE_STYLE_VOLUMETRIC),
            team_tint=str(wm.cs2rig_util_smoke_tint or wf_core.TEAM_TINT_NEUTRAL),
            reactive_agents=bool(wm.cs2rig_util_reactive_agents),
            seed=int(wm.cs2rig_util_seed),
        )
        root = world_fx.spawn_utility_fx(context, sess, state)
        if context.mode == "OBJECT" and root.name in context.view_layer.objects:
            for obj in list(context.selected_objects):
                obj.select_set(False)
            root.select_set(True)
            context.view_layer.objects.active = root
        _sync_world_fx_controls(context, root=root)
        spec = wf_core.UTILITY_SPECS[state.fx_type]
        self.report({"INFO"}, f"Added {spec.label} at 3D cursor.")
        return {"FINISHED"}


class CS2RIG_OT_remove_utility_fx(bpy.types.Operator):
    bl_idname = "cs2rig.remove_utility_fx"
    bl_label = "Remove Selected"
    bl_description = "Remove the selected CS2 Utility FX and all its owned datablocks"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return world_fx.utility_fx_root(getattr(context, "active_object", None)) is not None

    @_reports_errors
    def execute(self, context):
        root = world_fx.utility_fx_root(getattr(context, "active_object", None))
        if root is None:
            return {"CANCELLED"}
        name = root.name
        world_fx.remove_utility_fx(root)
        self.report({"INFO"}, f"Removed {name}.")
        return {"FINISHED"}


class CS2RIG_OT_clear_world_fx(bpy.types.Operator):
    bl_idname = "cs2rig.clear_world_fx"
    bl_label = "Clear All Utility FX"
    bl_description = "Remove every CS2 Utility FX in the current scene with zero leftover datablocks"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(world_fx.list_utility_fx_roots(getattr(context, "scene", None)))

    @_reports_errors
    def execute(self, context):
        roots = list(world_fx.list_utility_fx_roots(context.scene))
        removed = sum(1 for r in roots if world_fx.remove_utility_fx(r))
        self.report({"INFO"}, f"Removed {removed} Utility FX.")
        return {"FINISHED"}


class CS2RIG_OT_apply_weather(bpy.types.Operator):
    bl_idname = "cs2rig.apply_weather"
    bl_label = "Add Weather"
    bl_description = "Add or update scene-level CS2 Weather (Rain, Heavy Storm, Snowfall, Blizzard, Atmospheric Fog, or Embers)"
    bl_options = {"REGISTER", "UNDO"}

    @_reports_errors
    def execute(self, context):
        wm = context.window_manager
        existing = world_fx.weather_state(context.scene)
        state = _weather_state_from_wm(wm, base=existing)
        world_fx.apply_weather(context, state)
        _sync_weather_controls(context)
        _sync_live_controls(context)
        spec = wf_core.WEATHER_SPECS[state.weather_type]
        self.report({"INFO"}, f"Applied {spec.label}.")
        return {"FINISHED"}


class CS2RIG_OT_remove_weather(bpy.types.Operator):
    bl_idname = "cs2rig.remove_weather"
    bl_label = "Remove Weather"
    bl_description = "Remove the scene-level CS2 Weather system with zero leftover datablocks"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return world_fx.has_weather(getattr(context, "scene", None))

    @_reports_errors
    def execute(self, context):
        world_fx.remove_weather(context.scene)
        _sync_weather_controls(context)
        self.report({"INFO"}, "Removed Weather.")
        return {"FINISHED"}


class CS2RIG_OT_reset_surface_weather(bpy.types.Operator):
    bl_idname = "cs2rig.reset_surface_weather"
    bl_label = "Reset Surface"
    bl_description = "Reset character and weapon rain droplets and snow dusting to 0"
    bl_options = {"REGISTER", "UNDO"}

    @_reports_errors
    def execute(self, context):
        weather_coat.clear_surface_weather(context.scene)
        _sync_weather_controls(context)
        self.report({"INFO"}, "Reset character and weapon surface weather.")
        return {"FINISHED"}


class CS2RIG_OT_remove_world_prop(bpy.types.Operator):
    bl_idname = "cs2rig.remove_world_prop"
    bl_label = "Remove World Prop"
    bl_description = "Remove the selected CS2 World Prop and all its owned datablocks"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return world_props.world_prop_root(getattr(context, "active_object", None)) is not None

    @_reports_errors
    def execute(self, context):
        root = world_props.world_prop_root(getattr(context, "active_object", None))
        if root is None:
            return {"CANCELLED"}
        name = root.name
        world_props.remove_world_prop(root)
        self.report({"INFO"}, f"Removed {name}.")
        return {"FINISHED"}


class CS2RIG_OT_build_fx_previews(bpy.types.Operator):
    bl_idname = "cs2rig.build_fx_previews"
    bl_label = "Build FX Previews"
    bl_description = "Render looping 12-frame EEVEE preview strips for the Live FX Browser in the background"

    @_reports_errors
    def execute(self, context):
        try:
            preview_dir = session.get().cache.vfx_preview_dir
        except RuntimeError:
            preview_dir = session.cache_root() / "vfx_previews"
        job = fx_previews.start_batch_build(preview_dir)
        self.report({"INFO"}, f"Building {job.total} FX preview strips in the background.")
        return {"FINISHED"}


class CS2RIG_OT_cancel_fx_previews(bpy.types.Operator):
    bl_idname = "cs2rig.cancel_fx_previews"
    bl_label = "Cancel FX Previews"
    bl_description = "Stop the background FX preview strip build"

    def execute(self, context):
        fx_previews.cancel_batch()
        self.report({"INFO"}, "Cancelled FX preview build.")
        return {"FINISHED"}


class CS2RIG_OT_switch_ui_tab(bpy.types.Operator):
    bl_idname = "cs2rig.switch_ui_tab"
    bl_label = "Switch Workspace"
    bl_description = "Switch the active CS2 Rigs workspace tab"

    tab: StringProperty(default=ui_layout.TAB_CHARACTER)

    @classmethod
    def description(cls, context, props):
        for tab_id, _label, desc, _icon, _num in ui_layout.TAB_ITEMS:
            if tab_id == props.tab:
                return desc
        return cls.bl_description

    def execute(self, context):
        wm = context.window_manager
        if self.tab in ui_layout.TAB_ORDER:
            wm.cs2rig_ui_tab = self.tab
        wm.cs2rig_ui_all = False
        return {"FINISHED"}


class CS2RIG_OT_toggle_lamp_mute(bpy.types.Operator):
    bl_idname = "cs2rig.toggle_lamp_mute"
    bl_label = "Mute Lamp"
    bl_description = "Mute or unmute the selected CS2 map lamp"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return (
            _selected_map_lamp(context) is not None
            and getattr(maplive_mod, "toggle_lamp_mute", None) is not None
        )

    @_reports_errors
    def execute(self, context):
        sel = _selected_map_lamp(context)
        fn = getattr(maplive_mod, "toggle_lamp_mute", None)
        if sel is None or fn is None:
            return {"CANCELLED"}
        map_name, lamp_name, _obj = sel
        try:
            fn(context.scene, map_name, lamp_name, context=context)
        except TypeError:
            fn(context.scene, map_name, lamp_name)
        _sync_lamp_controls(context)
        return {"FINISHED"}


class CS2RIG_OT_toggle_lamp_solo(bpy.types.Operator):
    bl_idname = "cs2rig.toggle_lamp_solo"
    bl_label = "Solo Lamp"
    bl_description = "Solo or unsolo the selected CS2 map lamp"
    bl_options = {"UNDO"}

    @classmethod
    def poll(cls, context):
        return (
            _selected_map_lamp(context) is not None
            and getattr(maplive_mod, "set_lamp_solo", None) is not None
        )

    @_reports_errors
    def execute(self, context):
        sel = _selected_map_lamp(context)
        fn = getattr(maplive_mod, "set_lamp_solo", None)
        if sel is None or fn is None:
            return {"CANCELLED"}
        map_name, lamp_name, _obj = sel
        try:
            fn(context.scene, map_name, lamp_name, context=context)
        except TypeError:
            fn(context.scene, map_name, lamp_name)
        _sync_lamp_controls(context)
        return {"FINISHED"}


class CS2RIG_OT_unmute_all_lamps(bpy.types.Operator):
    bl_idname = "cs2rig.unmute_all_lamps"
    bl_label = "Unmute All"
    bl_description = "Unmute all lamps and clear solo in the active CS2 map"
    bl_options = {"UNDO"}

    name: StringProperty(default="")

    @classmethod
    def poll(cls, context):
        return (
            bool(_target_live_map(context))
            and getattr(maplive_mod, "unmute_all_lamps", None) is not None
        )

    @_reports_errors
    def execute(self, context):
        map_name = self.name or _target_live_map(context)
        fn = getattr(maplive_mod, "unmute_all_lamps", None)
        if not map_name or fn is None:
            return {"CANCELLED"}
        try:
            fn(context.scene, map_name, context=context)
        except TypeError:
            fn(context.scene, map_name)
        _sync_lamp_controls(context)
        return {"FINISHED"}


def _draw_update(layout) -> None:
    """The top row: whether a newer CS2 Rigs is out. Updating is always the user's choice."""
    if updater.status == "available":
        row = layout.row()
        row.alert = True
        row.scale_y = 1.4
        row.operator("cs2rig.install_update", text="Update Available!", icon="IMPORT")
        layout.label(text=f"CS2 Rigs {updater.release.version} is out; you have {_addon_version()}.")
    elif updater.status == "current":
        layout.label(text="CS2-Rigs is Updated", icon="CHECKMARK")
    elif updater.status == "installed":
        layout.label(text="Restart Blender to finish updating.", icon="FILE_REFRESH")
    elif updater.status == "checking":
        layout.label(text="Checking for updates...", icon="TIME")
    else:
        layout.operator("cs2rig.check_update", icon="URL")


def _agent(context) -> bpy.types.Object | None:
    return importer.find_agent_armature(context)


def _weapon_target(context) -> bpy.types.Object | None:
    return importer.find_weapon_target(context)


def _next_hint(
    context,
    armature: bpy.types.Object | None,
    standalone: bpy.types.Object | None = None,
    scene_maps: dict[str, bpy.types.Collection] | None = None,
    *,
    wkey: str | None = None,
) -> str:
    """One line that says what to do next in the state the panel is in."""
    if not _agent_items:
        dl_status = session.converter_download_state()[0]
        if dl_status in ("downloading", "pending_switch") and session.setup_problem() is not None:
            return f"Next: waiting for converter {CLI_VERSION} to finish downloading."
        return "Next: read the game files, then import an agent or weapon."
    if standalone is not None:
        if not paint.worn_skin(standalone):
            return "Next: choose a finish and press Apply Finish."
        if scene_maps if scene_maps is not None else maps.maps_in_scene(context.scene):
            return "Next: adjust finish or import an agent."
        return "Next: add a map or import another weapon."
    if armature is None:
        return "Next: import an agent or a weapon."
    has_held = bool(wkey) if wkey is not None else bool(importer.held_weapon_key(armature))
    if not has_held:
        return "Next: choose a weapon and press Hold Weapon."
    if not nla.has_chain(armature):
        action = armature.animation_data.action if armature.animation_data else None
        if action is None or not action.get(importer.CLIP_KEY_PROP):
            return "Next: choose a clip and press Load Clip."
    if importer.is_viewmodel_arms(armature):
        if not fp_rig.has_rig(armature):
            return "Next: add pose controls, or adjust the POV Camera."
        return "Next: adjust POV Camera, or add a map."
    if not rig.has_rig(armature):
        return "Next: add pose controls, or add a map."
    if scene_maps if scene_maps is not None else maps.maps_in_scene(context.scene):
        return "Next: browse clips or adjust pose."
    return "Next: add a map or browse clips."


def _wear_text(wear: float) -> str:
    return f"{wear:.2f}".rstrip("0").rstrip(".") or "0"


def _applied_line(target: bpy.types.Object) -> str:
    settings = paint.worn_skin_settings(target)
    if settings is None:
        return ""
    kit = _kits.get(settings[0])
    label = kit.label if kit is not None else settings[0]
    return f"Applied: {label} · wear {_wear_text(settings[1])} · seed {settings[2]}"


def _wearing_line(armature: bpy.types.Object) -> str:
    settings = gloves.worn_glove_settings(armature)
    if settings is None:
        return ""
    kit = _kits.get(settings[0])
    label = gloves_mod.label(kit) if kit is not None else settings[0]
    return f"Wearing: {label} · wear {_wear_text(settings[1])} · seed {settings[2]}"


def _parts_summary(target: bpy.types.Object | None) -> str:
    """The dim line under the Weapon section's part controls."""
    root = importer.weapon_root(target) if target is not None else None
    if root is None or root.type != "ARMATURE":
        return ""
    found = weapon_rig.parts(root)
    if not found:
        return ""
    if not weapon_rig.has_rig(root):
        if weapon_rig.has_animated_clip(root):
            return f"{len(found)} parts · Auto-animated by clip"
        return f"{len(found)} moveable parts"
    return f"{len(found)} controls · {'Clip' if weapon_rig.clip_mode(root) else 'Rig'} Mode"


def _weapon_header(target: bpy.types.Object | None) -> str:
    weapon = _active_weapon(target)
    if weapon is None:
        return "None"
    settings = paint.worn_skin_settings(target)
    kit = _kits.get(settings[0]) if settings is not None else None
    return f"{_weapon_title(weapon)} · {kit.label}" if kit is not None else _weapon_title(weapon)


def _stickers_header(target: bpy.types.Object | None, applied: list | None = None) -> str:
    if applied is None:
        applied = stickers.applied_stickers(target) if target is not None else []
    if not applied:
        return "None"
    return "1 sticker" if len(applied) == 1 else f"{len(applied)} stickers"


def _gloves_header(armature: bpy.types.Object) -> str:
    settings = gloves.worn_glove_settings(armature)
    if settings is None:
        return "None"
    kit = _kits.get(settings[0])
    return gloves_mod.label(kit) if kit is not None else settings[0]


def _clip_header(armature: bpy.types.Object) -> str:
    summary = nla.chain_summary(armature)
    if summary is not None:
        count = summary[0]
        return f"NLA · {count} {'clip' if count == 1 else 'clips'}"
    action = armature.animation_data.action if armature.animation_data else None
    if action is None:
        return "None"
    clip = action.get(importer.CLIP_KEY_PROP)
    label = catalog_mod.clip_label(clip) if clip else action.name
    return label.rsplit("/", 1)[-1]


def _map_header(
    context: bpy.types.Context,
    collections: dict[str, bpy.types.Collection] | None = None,
    missing_dict: dict[str, bpy.types.Library] | None = None,
) -> str:
    names = list(collections if collections is not None else maps.maps_in_scene(context.scene))
    missing = len(missing_dict if missing_dict is not None else maps.missing_maps())
    if missing:
        names.append(f"{missing} missing")
    world = context.scene.world
    if world is not None and world.get(WORLD_KIND_PROP) == "probe" and world.get(MAP_NAME_PROP) in names:
        label = str(world.get(PROBE_LABEL_PROP) or f"Cubemap {int(world.get(PROBE_INDEX_PROP, 0))}")
        return f"{world.get(MAP_NAME_PROP)} · {label}"
    if len(names) == 1:
        state = mapcrop_mod.crop_state(context, names[0])
        if state is not None:
            return f"{names[0]} · {state.header_summary()}"
    return ", ".join(names) if names else "None"


def _target_crop_map(context: bpy.types.Context) -> str:
    """The map a view crop or Live View toggle acts on."""
    chosen = _chosen_spot(context)
    preferred = chosen[0] if chosen is not None else ""
    return mapcrop_mod.target_map_name(context, preferred=preferred)


def _crop_map_name(context: bpy.types.Context) -> str:
    """The map a Reset Crop button acts on: the chosen location's map, or the only cropped one."""
    chosen = _chosen_spot(context)
    if chosen is not None and mapcrop_mod.crop_state(context, chosen[0]) is not None:
        return chosen[0]
    cropped = list(mapcrop_mod.cropped_maps(context))
    return cropped[0] if len(cropped) == 1 else ""


def _chosen_probe(context: bpy.types.Context, name: str) -> int:
    """The probe picked in the panel when it belongs to this map, else -1 for the map's best."""
    map_name, _, index = context.window_manager.cs2rig_map_probe.partition("|")
    return int(index) if map_name == name and index.isdigit() else -1


def _probe_items(self, context) -> list[tuple[str, str, str]]:
    """Every indoor cubemap probe of every map in the scene, by map."""
    if context is None or getattr(context, "scene", None) is None:
        return _PRESS_REFRESH
    items = []
    for name, collection in maps.maps_in_scene(context.scene).items():
        for probe in maps.probe_worlds(collection):
            index = int(probe.get("index", -1))
            if index < 0:
                continue
            label = str(probe.get("label") or f"Cubemap {index}")
            items.append((f"{name}|{index}", f"{name} · {label}", f"{name}: {label}"))
    _probe_enum_items[:] = items or _PRESS_REFRESH
    return _probe_enum_items


def _spot_items(self, context) -> list[tuple[str, str, str]]:
    """Every map location of every map in the scene, by map."""
    if context is None or getattr(context, "scene", None) is None:
        return _PRESS_REFRESH
    items = []
    choices = {}
    for name, spots in mapnav.spots_in_scene(context).items():
        for spot in spots:
            identifier = f"{name}|{spot.key}"
            label = f"{spot.label}  ·  {name}"
            items.append((identifier, label, f"{name}: {spot.detail or spot.kind}"))
            choices[identifier] = (name, spot)
    _spot_choices.clear()
    _spot_choices.update(choices)
    _spot_enum_items[:] = items or [("NONE", "No map locations", "Add a map; its spawns, cameras and callouts are read when it is added")]
    return _spot_enum_items


def _chosen_spot(context: bpy.types.Context):
    """The map and spot picked in the Map Location list, or None."""
    if context is None or getattr(context, "scene", None) is None:
        return None
    value = context.window_manager.cs2rig_map_spot
    if not value or value == "NONE":
        return None
    chosen = _spot_choices.get(value)
    if chosen is None:
        _spot_items(None, context)
        chosen = _spot_choices.get(value)
    return chosen


def _studio_header(context: bpy.types.Context) -> str:
    if not studio.has_studio(context.scene):
        return f"HDRI {hdri.label(context.scene.world)}" if hdri.has_hdri(context.scene) else "Off"
    label = studio_core.get_preset(studio.studio_preset(context.scene)).label
    return f"{label} · Turntable" if studio.has_turntable(context.scene) else label


def _newer_build(game_map: catalog_mod.GameMap) -> bool:
    try:
        return maps.newer_build_possible(session.get(), game_map)
    except (RuntimeError, OSError):
        return False


def _invalidate_thumbnail_count() -> None:
    global _thumb_count_cache
    _thumb_count_cache = None


def _thumbnail_count() -> tuple[int, int] | None:
    """How many clip thumbnails are saved, and how many agent clips there are."""
    global _thumb_count_cache
    if not _clip_labels:
        return None
    now = time.monotonic()
    if _thumb_count_cache is not None and (now - _thumb_count_cache[0]) < _THUMB_COUNT_TTL:
        return _thumb_count_cache[1]
    try:
        current = session.get()
    except RuntimeError:
        return None
    status = clipdata_mod.read_status(current.cache.clip_status_file())
    if status:
        total = sum(1 for entry in status["clips"].values() if entry.get("verdict") != "other-skeleton")
    else:
        total = sum(1 for label in _clip_labels if label.startswith(("world/", "ui_anims/")))
    made = 0
    folder = current.cache.clip_preview_dir()
    if folder.is_dir():
        for path in folder.glob("*.json"):
            try:
                if path.stat().st_size:
                    made += 1
            except OSError:
                continue
    result = (made, total)
    _thumb_count_cache = (now, result)
    return result


def _section(layout, idname: str, title: str, summary: str = "", *, default_closed: bool = False):
    """Collapsible section: title stays left-aligned; dimmed summary appears on the right only when collapsed."""
    header, body = layout.panel(idname, default_closed=default_closed)
    header.use_property_split = False
    if body is None and summary:
        row = header.row()
        left = row.row()
        left.alignment = "LEFT"
        left.label(text=title)
        right = row.row()
        right.alignment = "RIGHT"
        right.enabled = False
        right.label(text=summary)
    else:
        header.label(text=title)
    return body


def _pov_header(armature: bpy.types.Object) -> str:
    preset, fov, *_ = viewmodel.read_pov_settings(armature)
    label = vm_core.get_preset(preset).label
    return f"{label} · {fov:g}°"


def _draw_agent(layout, context, armature: bpy.types.Object | None) -> None:
    if armature is not None and importer.is_viewmodel_arms(armature):
        summary = f"FP · {_agent_title(armature)}"
    elif armature is not None:
        summary = _agent_title(armature)
    else:
        summary = "None"
    body = _section(layout, "cs2rig_agent", "Agent", summary)
    if body is None:
        return
    body.use_property_split = True
    body.prop(context.window_manager, "cs2rig_agent")
    body.operator("cs2rig.import_agent", icon="ARMATURE_DATA")
    arow = body.row()
    arow.use_property_split = False
    arow.prop(context.window_manager, "cs2rig_auto_rig")
    body.operator("cs2rig.import_viewmodel", icon="VIEW_CAMERA")
    if not _agent_items:
        body.label(text="Read the game files first.", icon="INFO")
    elif armature is None:
        body.label(text="Select an imported agent.", icon="INFO")


def _draw_parts(body, context, target: bpy.types.Object | None) -> None:
    """The compact part controls block inside Weapon: add/remove, modes, select."""
    root = importer.weapon_root(target) if target is not None else None
    if root is None or root.type != "ARMATURE":
        return
    found = weapon_rig.parts(root)
    added = weapon_rig.has_rig(root)
    if not found and not added:
        return
    body.separator()
    body.label(text="Part Controls", icon="BONE_DATA")
    if not added:
        body.operator("cs2rig.build_part_rig", icon="CON_KINEMATIC")
        body.label(text=_parts_summary(target), icon="INFO")
        return
    clip = weapon_rig.clip_mode(root)
    row = body.row(align=True)
    op = row.operator("cs2rig.part_clip_mode", text="Rig Mode", depress=not clip, icon="ARMATURE_DATA")
    op.clip = False
    op = row.operator("cs2rig.part_clip_mode", text="Clip Mode", depress=clip, icon="ACTION")
    op.clip = True
    body.operator("cs2rig.select_parts", icon="BONE_DATA")
    body.operator("cs2rig.remove_part_rig", icon="X")
    body.label(text=_parts_summary(target), icon="INFO")
    if not clip and weapon_rig.has_animated_clip(root):
        body.label(text="Switch to Clip Mode to play gun parts.", icon="ACTION")
    if context.mode != "POSE":
        body.label(text="Pose Mode shows the part controls.", icon="INFO")


def _draw_weapon_parts_section(layout, context, target: bpy.types.Object | None) -> None:
    """Standalone Weapon Parts card shown in the Animate workspace tab."""
    root = importer.weapon_root(target) if target is not None else None
    if root is None or root.type != "ARMATURE":
        return
    found = weapon_rig.parts(root)
    added = weapon_rig.has_rig(root)
    if not found and not added:
        return
    body = _section(layout, "cs2rig_weapon_parts", "Weapon Parts", _parts_summary(target) or "None")
    if body is None:
        return
    if not added:
        body.operator("cs2rig.build_part_rig", icon="CON_KINEMATIC")
        body.label(text=_parts_summary(target), icon="INFO")
        return
    clip = weapon_rig.clip_mode(root)
    row = body.row(align=True)
    op = row.operator("cs2rig.part_clip_mode", text="Rig Mode", depress=not clip, icon="ARMATURE_DATA")
    op.clip = False
    op = row.operator("cs2rig.part_clip_mode", text="Clip Mode", depress=clip, icon="ACTION")
    op.clip = True
    body.operator("cs2rig.select_parts", icon="BONE_DATA")
    body.operator("cs2rig.remove_part_rig", icon="X")
    body.label(text=_parts_summary(target), icon="INFO")
    if not clip and weapon_rig.has_animated_clip(root):
        body.label(text="Switch to Clip Mode to play gun parts.", icon="ACTION")
    if context.mode != "POSE":
        body.label(text="Pose Mode shows the part controls.", icon="INFO")


_HOLSTER_SLOT_LABELS = {
    "primary": "Back",
    "pistol": "Hip",
    "knife": "Belt",
}


def _holstered_title(root: bpy.types.Object) -> str:
    weapon = _weapons.get(importer.weapon_key(root))
    title = _weapon_title(weapon) if weapon is not None else (importer.weapon_key(root) or root.name)
    slot = _HOLSTER_SLOT_LABELS.get(str(root.get(attachment_mod.HOLSTER_SLOT_PROP, "")), "")
    return f"{title} ({slot})" if slot else title


def _draw_holster_block(body, context, target: bpy.types.Object | None, agent: bpy.types.Object | None) -> None:
    if agent is None or importer.is_viewmodel_arms(agent) or not _weapons:
        return
    wm = context.window_manager
    body.separator()
    body.label(text="Holster on Agent", icon="ARMATURE_DATA")
    row = body.row(align=True)
    row.prop(wm, "cs2rig_holster_weapon", text="")
    row.prop(wm, "cs2rig_holster_slot", text="")
    row = body.row(align=True)
    row.operator("cs2rig.holster_weapon", text="Holster", icon="ADD")
    row.operator("cs2rig.holster_active_weapon", text="Holster Active", icon="IMPORT")
    roots = attachment_mod.holstered_roots(agent)
    if roots:
        for root in roots:
            slot = _HOLSTER_SLOT_LABELS.get(str(root.get(attachment_mod.HOLSTER_SLOT_PROP, "")), "")
            weapon = _weapons.get(importer.weapon_key(root))
            label = _weapon_title(weapon) if weapon is not None else importer.weapon_key(root)
            skin = paint.worn_skin_settings(root)
            if skin is not None:
                kit = _kits.get(skin[0])
                label = f"{label} | {kit.label if kit is not None else skin[0]}"
            row = body.row(align=True)
            selected = target is root
            op = row.operator(
                "cs2rig.select_holstered",
                text=f"{slot} · {label}" if slot else label,
                depress=selected,
                icon="CHECKMARK" if selected else "OBJECT_DATA",
            )
            root_inst = importer.peek_instance_id(root) or importer.instance_id(root)
            op.instance = root_inst
            raw_slot = str(root.get(attachment_mod.HOLSTER_SLOT_PROP, ""))
            hold_op = row.operator("cs2rig.swap_held_weapon", text="Hold", icon="VIEW_PAN")
            hold_op.slot = raw_slot
            hold_op.instance = root_inst
            rem = row.operator("cs2rig.remove_holstered", text="", icon="X")
            rem.instance = root_inst
        if len(roots) > 1:
            clear = body.operator("cs2rig.remove_holstered", text="Clear All Holstered", icon="TRASH")
            clear.all_slots = True
        body.label(text="Click a holstered weapon to move it or edit its finish & stickers.", icon="INFO")


def _draw_weapon(
    layout,
    context,
    target: bpy.types.Object | None,
    armature: bpy.types.Object | None = None,
    *,
    wkey: str | None = None,
    wroot: bpy.types.Object | None = None,
) -> None:
    eff = wroot if wroot is not None else target
    body = _section(layout, "cs2rig_weapon", "Weapon", _weapon_header(eff))
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    gcol = body.column(align=True)
    gcol.use_property_split = False
    gcol.label(text="Inspect Link / !gen")
    gcol.prop(wm, "cs2rig_gen_code", text="")
    row = body.row(align=True)
    row.operator("cs2rig.apply_gen_code", icon="IMPORT").mode = "auto"
    row.operator("cs2rig.copy_gen_code", icon="COPYDOWN")
    row = body.row(align=True)
    row.operator("cs2rig.apply_gen_code", text="Import Standalone", icon="ADD").mode = "standalone"
    if armature is not None and not importer.is_viewmodel_arms(armature):
        row.operator("cs2rig.apply_gen_code", text="Holster Link", icon="ARMATURE_DATA").mode = "holster"
    body.separator()
    body.prop(wm, "cs2rig_weapon")
    acting_on_holstered = target is not None and importer.is_holstered_weapon(target)
    acting_on_rig = target is not None and importer.is_character_rig(target)
    has_rig = armature is not None
    row = body.row(align=True)
    if acting_on_rig:
        row.operator("cs2rig.attach_weapon", icon="ADD")
        row.operator("cs2rig.remove_weapon", text="", icon="X")
        body.operator("cs2rig.import_weapon", text="Import Standalone", icon="IMPORT")
    elif acting_on_holstered:
        row.operator("cs2rig.attach_weapon", icon="ADD")
        row.operator("cs2rig.remove_weapon", text="", icon="X")
        body.operator("cs2rig.import_weapon", text="Import Standalone", icon="IMPORT")
        body.label(text=f"Editing holstered: {_holstered_title(target)}", icon="OBJECT_DATA")
    else:
        if has_rig:
            row.operator("cs2rig.attach_weapon", icon="ADD")
            row.operator("cs2rig.remove_weapon", text="", icon="X")
            body.operator("cs2rig.import_weapon", text="Import Standalone", icon="IMPORT")
        else:
            row.operator("cs2rig.import_weapon", icon="IMPORT")
            row.operator("cs2rig.remove_weapon", text="", icon="X")
    if wkey is None:
        wkey = importer.weapon_key(eff) if eff is not None else ""
    if target is None or not wkey:
        if acting_on_rig:
            body.label(text="No weapon held.", icon="INFO")
        elif any(importer.is_standalone_weapon(obj) for obj in context.scene.objects):
            body.label(text="Select an imported weapon.", icon="INFO")
        else:
            body.label(text="No weapon imported.", icon="INFO")
        _draw_holster_block(body, context, target, armature)
        return
    body.prop(wm, "cs2rig_skin")
    body.prop(wm, "cs2rig_wear", slider=True)
    body.prop(wm, "cs2rig_seed")
    row = body.row(align=True)
    if _job_active(_finish_job):
        row.label(text=f"{_finish_job.stage}...", icon="TIME")
        row.operator("cs2rig.cancel_finish", text="Cancel", icon="X")
    else:
        row.operator("cs2rig.apply_skin", icon="BRUSH_DATA")
        row.operator("cs2rig.remove_skin", text="", icon="X")
    applied = _applied_line(eff)
    if applied:
        body.label(text=applied, icon="CHECKMARK")
    if props_mod.is_c4(eff):
        body.prop(wm, "cs2rig_c4_code")
        body.label(text="The LED shows this code live on the C4's screen.", icon="LIGHT")
    _draw_parts(body, context, eff)
    _draw_holster_block(body, context, target, armature)


def _draw_loadouts(layout, context) -> None:
    wm = context.window_manager
    selected = wm.cs2rig_preset if wm.cs2rig_preset != "NONE" else ""
    body = _section(layout, "cs2rig_loadouts", "Loadouts", selected or "None", default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    op = body.operator("cs2rig.browse_assets", text="Open Loadout & Asset Showcase", icon="ASSET_MANAGER")
    op.initial_tab = "loadout"
    srow = body.row(align=True)
    srow.operator("cs2rig.copy_share_code", text="Copy Code", icon="COPYDOWN")
    srow.operator("cs2rig.paste_share_code", text="Paste Code", icon="PASTEDOWN")
    body.separator()
    body.prop(wm, "cs2rig_preset")
    body.prop(wm, "cs2rig_preset_name")
    row = body.row(align=True)
    row.operator("cs2rig.save_preset", icon="FILE_TICK")
    row.operator("cs2rig.load_preset", icon="FILEBROWSER")
    row.operator("cs2rig.delete_preset", text="", icon="X")
    if not loadouts.preset_store().names():
        body.label(text="No saved loadouts yet.", icon="INFO")
    elif selected:
        preset = loadouts.preset_store().get(selected)
        if preset is not None:
            parts = []
            if preset.agent:
                parts.append(preset.agent.rsplit("/", 1)[-1])
            if preset.weapon:
                parts.append(preset.weapon)
            if preset.holstered:
                n = len(preset.holstered)
                parts.append(f"{n} holstered")
            if parts:
                body.label(text=" · ".join(parts), icon="INFO")


def _draw_stickers(layout, context, target: bpy.types.Object) -> None:
    applied = stickers.applied_stickers(target)
    body = _section(layout, "cs2rig_stickers", "Stickers", _stickers_header(target, applied), default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    body.prop(wm, "cs2rig_sticker_slot")
    body.prop_search(wm, "cs2rig_sticker", wm, "cs2rig_stickers", text="Sticker", icon="IMAGE_DATA")
    row = body.row(align=True)
    row.operator("cs2rig.apply_sticker", icon="ADD")
    row.operator("cs2rig.remove_sticker", text="", icon="X")
    slot = int(wm.cs2rig_sticker_slot)
    active = next((s for s in applied if s.slot == slot), None)
    if active is not None:
        body.label(text=f"Slot {slot + 1}: {active.label or active.material}", icon="CHECKMARK")
        body.prop(wm, "cs2rig_sticker_wear", slider=True)
        body.prop(wm, "cs2rig_sticker_offset_x")
        body.prop(wm, "cs2rig_sticker_offset_y")
        body.prop(wm, "cs2rig_sticker_scale")
        body.prop(wm, "cs2rig_sticker_rotation")
        body.operator("cs2rig.reset_sticker_transform", icon="LOOP_BACK")
    if applied:
        body.operator("cs2rig.clear_stickers", icon="TRASH")


def _attachments_header(
    target: bpy.types.Object | None,
    armature: bpy.types.Object | None,
    *,
    applied_patches: list | None = None,
) -> str:
    parts = []
    charm = attachment_mod.charm_state(target)
    if charm is not None:
        parts.append(charm.label)
    stat = attachment_mod.stat_trak_state(target)
    if stat is not None:
        parts.append(f"StatTrak {stat.kills:,}")
    if attachment_mod.name_tag_state(target) is not None:
        parts.append("Name Tag")
    if armature is not None and not importer.is_viewmodel_arms(armature):
        applied = applied_patches if applied_patches is not None else patches.applied_patches(armature)
        if applied:
            parts.append("1 patch" if len(applied) == 1 else f"{len(applied)} patches")
    return " · ".join(parts) or "None"


def _draw_attachments(
    layout,
    context,
    target: bpy.types.Object | None,
    armature: bpy.types.Object | None,
    *,
    has_weapon: bool | None = None,
    applied_patches: list | None = None,
    patch_slots: list[tuple[str, str, str]] | None = None,
) -> None:
    body = _section(
        layout,
        "cs2rig_attachments",
        "Attachments",
        _attachments_header(target, armature, applied_patches=applied_patches),
        default_closed=True,
    )
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    if has_weapon is None:
        has_weapon = target is not None and bool(importer.weapon_key(target))

    if has_weapon:
        body.label(text="Charm", icon="BOOKMARKS")
        row = body.row(align=True)
        row.prop_search(wm, "cs2rig_charm", wm, "cs2rig_charms", text="")
        row.operator("cs2rig.attach_charm", text="", icon="ADD")
        row.operator("cs2rig.remove_charm", text="", icon="X")
        charm = attachment_mod.charm_state(target)
        if charm is not None:
            if attachments_core.is_sticker_slab(charm):
                row = body.row(align=True)
                row.prop_search(wm, "cs2rig_slab_sticker", wm, "cs2rig_stickers", text="Slab Sticker", icon="IMAGE_DATA")
                row.operator("cs2rig.set_slab_sticker", text="", icon="ADD")
                row.operator("cs2rig.clear_slab_sticker", text="", icon="X")
                if charm.wrapped_sticker > 0:
                    body.label(text=f"Slab: {_sticker_label_by_id(charm.wrapped_sticker)}", icon="CHECKMARK")
            body.prop(wm, "cs2rig_charm_pattern")
            body.prop(wm, "cs2rig_charm_offset_x")
            body.prop(wm, "cs2rig_charm_offset_y")
            body.prop(wm, "cs2rig_charm_offset_z")
            body.prop(wm, "cs2rig_charm_scale")
            body.prop(wm, "cs2rig_charm_physics")
            row = body.row(align=True)
            row.operator("cs2rig.bake_charm_physics", icon="PHYSICS")
            row.operator("cs2rig.clear_charm_physics", icon="LOOP_BACK")

        body.label(text="StatTrak", icon="MOD_HUE_SATURATION")
        row = body.row(align=True)
        row.prop(wm, "cs2rig_stattrak_kills", text="Kills")
        row.operator("cs2rig.attach_stattrak", text="", icon="ADD")
        row.operator("cs2rig.remove_stattrak", text="", icon="X")

        body.label(text="Name Tag", icon="TEXT")
        row = body.row(align=True)
        row.prop(wm, "cs2rig_nametag_text", text="")
        row.operator("cs2rig.attach_nametag", text="", icon="ADD")
        row.operator("cs2rig.remove_nametag", text="", icon="X")
    else:
        body.label(text="Hold or import a weapon to use charms, StatTrak and name tags.", icon="INFO")

    if armature is not None and not importer.is_viewmodel_arms(armature):
        body.label(text="Agent Patch", icon="MOD_CLOTH")
        slot_items = patch_slots if patch_slots is not None else _patch_slots_for(context)
        if not any(item[0] != "NONE" for item in slot_items):
            body.label(text="This agent's outfit has no patch slots.", icon="INFO")
        else:
            body.prop(wm, "cs2rig_patch_slot")
            body.prop_search(wm, "cs2rig_patch", wm, "cs2rig_patches", text="Patch", icon="IMAGE_DATA")
            row = body.row(align=True)
            row.operator("cs2rig.apply_patch", icon="ADD")
            row.operator("cs2rig.remove_patch", text="", icon="X")
            for applied in (applied_patches if applied_patches is not None else patches.applied_patches(armature)):
                body.label(text=f"Slot {applied.slot + 1}: {applied.label or applied.name}", icon="CHECKMARK")


def _combat_vfx_header(target: bpy.types.Object | None) -> str:
    st = combat_vfx.fx_state(target)
    if st is None:
        return "Off"
    label = vfx_core.get_preset(st.preset).label
    if st.mode == vfx_core.MODE_BURST:
        return f"{label} · {st.burst_count}x"
    return f"{label} · Freeze"


def _peek_vfx_profile(wkey: str) -> vfx_core.WeaponVfxProfile:
    """Return cached firearm VFX profile without triggering converter I/O during panel redraws."""
    try:
        sess = session._session
        cached = getattr(sess, "_vfx_profiles", None) if sess is not None else None
        if isinstance(cached, dict) and wkey in cached:
            return cached[wkey]
    except Exception:
        pass
    return vfx_core.fallback_profile(wkey)


def _draw_combat_vfx(layout, context, target: bpy.types.Object | None, wkey: str) -> None:
    body = _section(layout, "cs2rig_combat_vfx", "Combat VFX", _combat_vfx_header(target), default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    prof = _peek_vfx_profile(wkey)
    fps = float(context.scene.render.fps) / max(1e-6, float(context.scene.render.fps_base))
    op = body.operator("cs2rig.browse_combat_vfx", text="Browse Live FX", icon="VIEWZOOM")
    op.initial_tab = "weapon"
    body.prop(wm, "cs2rig_vfx_preset")
    body.prop(wm, "cs2rig_vfx_mode")
    active = combat_vfx.has_fx(target)
    row = body.row(align=True)
    row.operator("cs2rig.apply_combat_vfx", text="Update FX" if active else "Add Shot FX", icon="LIGHT_SUN")
    if active:
        row.operator("cs2rig.remove_combat_vfx", text="", icon="X")

    rpm_box = body.box()
    rpm_box.use_property_split = True
    rpm_box.label(text=vfx_core.rpm_summary(prof, int(wm.cs2rig_vfx_burst_count), fps=fps), icon="TIME")
    rpm_box.prop(wm, "cs2rig_vfx_fire_mode")
    rpm_box.prop(wm, "cs2rig_vfx_burst_count", text="Shots", slider=True)
    rpm_box.prop(wm, "cs2rig_vfx_recoil_kick")
    rpm_box.operator("cs2rig.fire_rpm_burst", icon="PLAY")

    if not active:
        return
    body.separator()
    body.prop(wm, "cs2rig_vfx_muzzle")
    body.prop(wm, "cs2rig_vfx_light")
    body.prop(wm, "cs2rig_vfx_shells")
    body.prop(wm, "cs2rig_vfx_tracer")
    body.prop(wm, "cs2rig_vfx_smoke")
    if wkey in ("m4a1_silencer", "usp_silencer"):
        body.prop(wm, "cs2rig_vfx_suppressed")
    body.separator()
    if wm.cs2rig_vfx_mode == vfx_core.MODE_FREEZE:
        body.prop(wm, "cs2rig_vfx_shot_phase", slider=True)
    else:
        body.prop(wm, "cs2rig_vfx_fire_frame")
        body.prop(wm, "cs2rig_vfx_floor_z")
        body.operator("cs2rig.sync_vfx_fire_frame", icon="TIME")
    body.prop(wm, "cs2rig_vfx_intensity", slider=True)
    body.prop(wm, "cs2rig_vfx_scale", slider=True)
    body.prop(wm, "cs2rig_vfx_seed")


def _draw_gloves(layout, context, armature: bpy.types.Object) -> None:
    body = _section(layout, "cs2rig_gloves", "Gloves", _gloves_header(armature), default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    body.prop(wm, "cs2rig_glove")
    body.prop(wm, "cs2rig_glove_wear", slider=True)
    body.prop(wm, "cs2rig_glove_seed")
    row = body.row(align=True)
    if _job_active(_glove_job):
        row.label(text=f"{_glove_job.stage}...", icon="TIME")
        row.operator("cs2rig.cancel_gloves", text="Cancel", icon="X")
    else:
        row.operator("cs2rig.apply_gloves", icon="MOD_CLOTH")
        row.operator("cs2rig.remove_gloves", text="", icon="X")
    wearing = _wearing_line(armature)
    if wearing:
        body.label(text=wearing, icon="CHECKMARK")


def _draw_animation(
    layout,
    context,
    armature: bpy.types.Object,
    *,
    held_wkey: str | None = None,
) -> None:
    body = _section(layout, "cs2rig_animation", "Animation", _clip_header(armature))
    if body is None:
        return
    wm = context.window_manager
    weapon = _weapons.get(held_wkey) if held_wkey is not None else _held_weapon(armature)
    body.prop(wm, "cs2rig_match_clips", text=f"Only clips for {_weapon_title(weapon)}")
    body.prop_search(wm, "cs2rig_clip", wm, "cs2rig_clips", text="Clip", icon="ACTION")
    row = body.row(align=True)
    row.operator("cs2rig.load_clip", icon="PLAY")
    row.operator("cs2rig.browse_clips", icon="VIEWZOOM")
    body.prop(wm, "cs2rig_blend_frames", slider=True)
    chain = nla.chain_summary(armature)
    row = body.row(align=True)
    row.operator("cs2rig.append_clip_nla", icon="NLA")
    if chain is not None:
        row.operator("cs2rig.clear_nla", text="Clear NLA", icon="X")
        body.label(text=nla_core.summary_text(*chain), icon="NLA")
    if not importer.is_viewmodel_arms(armature):
        on = nla.in_place_on(armature)
        op = body.operator(
            "cs2rig.toggle_in_place",
            text="In-Place",
            depress=on,
            icon="CHECKBOX_HLT" if on else "CHECKBOX_DEHLT",
        )
        op.on = not on

        layer_box = body.box()
        layer_box.label(text="Body Layering (Upper / Lower)", icon="MOD_MASK")
        layer_summary_fn = getattr(nla, "layer_summary", None)
        if callable(layer_summary_fn):
            try:
                lsum = layer_summary_fn(armature)
                if lsum:
                    layer_box.label(text=str(lsum), icon="NLA")
            except Exception:
                pass
        layer_box.prop(wm, "cs2rig_nla_mask")
        lrow = layer_box.row(align=True)
        lrow.operator("cs2rig.layer_clip_nla", icon="ADD")
        lrow.operator("cs2rig.clear_nla_layers", text="Clear Layers", icon="X")
        layer_box.prop(wm, "cs2rig_nla_layer_influence", slider=True)


def _draw_pov(layout, context, armature: bpy.types.Object) -> None:
    body = _section(layout, "cs2rig_pov", "POV Camera", _pov_header(armature))
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    body.prop(wm, "cs2rig_pov_preset")
    body.prop(wm, "cs2rig_pov_fov", slider=True)
    body.prop(wm, "cs2rig_pov_offset_x", slider=True)
    body.prop(wm, "cs2rig_pov_offset_y", slider=True)
    body.prop(wm, "cs2rig_pov_offset_z", slider=True)
    body.operator("cs2rig.look_through_pov", icon="CAMERA_DATA")


def _pose_rig(armature: bpy.types.Object):
    """The module that builds the pose controls this character needs."""
    if importer.is_viewmodel_arms(armature):
        return fp_rig
    return rig


def _draw_eye_controls(body, context, armature: bpy.types.Object, *, rigged: bool) -> None:
    """Draw compact 3D Eye Posing controls (works in both Rig Mode and Clip Mode)."""
    if not _agent_has_posable_eyes(armature):
        return
    wm = context.window_manager
    eye_box = body.box()
    eye_box.label(text="Eyes", icon="HIDE_OFF")
    eye_box.prop(wm, "cs2rig_eye_yaw", slider=True)
    eye_box.prop(wm, "cs2rig_eye_pitch", slider=True)
    blink = rig.blink_key(armature)
    if blink is not None:
        eye_box.prop(blink, "value", text="Eye Blink", slider=True)
    erow = eye_box.row(align=True)
    erow.operator("cs2rig.eye_look_at_camera", icon="CAMERA_DATA")
    erow.operator("cs2rig.eye_reset", text="Reset", icon="LOOP_BACK")
    if rigged:
        eye_box.prop(wm, "cs2rig_eye_override")


def _draw_pose(layout, context, armature: bpy.types.Object) -> None:
    module = _pose_rig(armature)
    added = module.has_rig(armature)
    clip = module.clip_mode(armature) if added else False
    summary = ("Clip Mode" if clip else "On") if added else "Off"
    body = _section(layout, "cs2rig_pose", "Pose Controls", summary, default_closed=True)
    if body is None:
        return
    if not added:
        body.operator("cs2rig.build_rig", icon="CON_KINEMATIC")
        _draw_eye_controls(body, context, armature, rigged=False)
        return
    row = body.row(align=True)
    op = row.operator("cs2rig.clip_mode", text="Rig Mode", depress=not clip, icon="ARMATURE_DATA")
    op.clip = False
    op = row.operator("cs2rig.clip_mode", text="Clip Mode", depress=clip, icon="ACTION")
    op.clip = True
    if clip:
        body.label(text="Game clips play on the raw skeleton.", icon="INFO")
    if context.mode != "POSE":
        body.operator("cs2rig.pose_mode", icon="ARMATURE_DATA")
        body.label(text="Pose Mode shows the controls.", icon="INFO")
    for limb, side in module.rigged_limbs(armature):
        switch = module.switch_prop(limb, side)
        active = armature.get(switch, 0.0) >= 0.5
        row = body.row(align=True)
        row.prop(armature, f'["{switch}"]', text=f"{'Left' if side == 'L' else 'Right'} {limb.title()}", slider=True)
        op = row.operator("cs2rig.snap_limb", text="IK", depress=active)
        op.limb, op.side, op.to_ik = limb, side, True
        op = row.operator("cs2rig.snap_limb", text="FK", depress=not active)
        op.limb, op.side, op.to_ik = limb, side, False
    for prop in module.follows(armature):
        on = armature[prop] >= 0.5
        op = body.operator(
            "cs2rig.set_follow",
            text=module.FOLLOWS[prop][2],
            depress=on,
            icon="CHECKBOX_HLT" if on else "CHECKBOX_DEHLT",
        )
        op.prop, op.on = prop, not on
    if _agent_has_posable_eyes(armature):
        _draw_eye_controls(body, context, armature, rigged=True)
    else:
        blink = rig.blink_key(armature) if not importer.is_viewmodel_arms(armature) else None
        if blink is not None:
            row = body.row()
            row.prop(blink, "value", text="Eye Blink", slider=True)
    body.operator("cs2rig.select_controls", icon="BONE_DATA")
    body.operator("cs2rig.remove_rig", icon="X")


def _props_header(context, root: bpy.types.Object | None = None) -> str:
    if root is None:
        root = props_mod.find_prop(context)
    if root is None:
        wprop = world_props.world_prop_root(getattr(context, "active_object", None))
        if wprop is not None:
            return wprop.name
        return "None"
    label = props_mod.prop_label(root)
    if props_mod.defuser_is(root):
        if props_mod.defuser_attached(root):
            return f"{label} · In Hand"
        if props_mod.defuser_c4(root) is not None:
            return f"{label} · Cables to C4"
        return label
    code = props_mod.c4_code(root)
    return f"{label} · {code}" if code else label


def _draw_defuser_props(body, context, root: bpy.types.Object) -> None:
    wm = context.window_manager
    attached = props_mod.defuser_attached(root)
    agent = props_mod.defuser_agent(root)
    if attached:
        pose_row = body.row(align=True)
        op_crouch = pose_row.operator("cs2rig.defuse_pose", text="Crouch Defuse", icon="PLAY")
        op_crouch.standing = False
        op_stand = pose_row.operator("cs2rig.defuse_pose", text="Stand Defuse", icon="PLAY")
        op_stand.standing = True
        body.operator("cs2rig.detach_defuser", icon="X")
        name = agent.name if agent is not None else "the agent"
        body.label(text=f"Held in {name}'s left hand.", icon="CHECKMARK")
    else:
        body.operator("cs2rig.attach_defuser", icon="ARMATURE_DATA")
        body.label(text="On the floor. Attach it to an agent's left hand.", icon="INFO")
    body.prop(wm, "cs2rig_cable_sag", slider=True)
    c4 = props_mod.defuser_c4(root)
    has_c4 = bool(props_mod.c4_roots())
    row = body.row(align=True)
    row.operator("cs2rig.connect_defuser_c4", icon="CON_KINEMATIC")
    if c4 is not None:
        row.operator("cs2rig.disconnect_defuser_c4", text="", icon="X")
    if c4 is not None:
        body.label(text="Cables connected to the C4.", icon="CHECKMARK")
    elif has_c4:
        body.label(text="Cables rest on the floor. Connect to C4 to plug them in.", icon="INFO")
    else:
        body.label(text="No C4 in the scene: the cable ends rest on the floor.", icon="INFO")


def _draw_props(layout, context) -> None:
    root = props_mod.find_prop(context)
    wprop = world_props.world_prop_root(getattr(context, "active_object", None))
    if root is None and wprop is None and not _prop_items:
        return
    body = _section(layout, "cs2rig_props", "Props", _props_header(context, root), default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    body.operator("cs2rig.browse_world_props", text="Browse All CS2 Props", icon="VIEWZOOM")
    if wprop is not None:
        row = body.row(align=True)
        row.label(text=wprop.name, icon="OBJECT_DATA")
        row.operator("cs2rig.remove_world_prop", text="Remove World Prop", icon="X")
    if _prop_items:
        cat_row = body.row(align=True)
        cat_row.use_property_split = False
        cat_row.prop(wm, "cs2rig_prop_category", expand=True)
        body.prop(wm, "cs2rig_prop")
        if _chicken_skins_by_breed.get(wm.cs2rig_prop):
            body.prop(wm, "cs2rig_chicken_skin")
        row = body.row(align=True)
        row.operator("cs2rig.import_prop", icon="IMPORT")
        row.operator("cs2rig.remove_prop", text="", icon="X")
    if root is None:
        if wprop is None:
            body.label(text="C4, grenades, defuse kit, handheld defuser, Zeus x27 and the chicken.", icon="INFO")
        return
    if props_mod.is_c4(root):
        body.prop(wm, "cs2rig_c4_code")
        body.label(text="The LED shows this code live on the C4's screen.", icon="LIGHT")
    elif props_mod.defuser_is(root):
        _draw_defuser_props(body, context, root)
    else:
        body.label(text=f"{props_mod.prop_label(root)} is in the scene.", icon="OBJECT_DATA")


def _world_fx_header(context) -> str:
    util_roots = world_fx.list_utility_fx_roots(context.scene)
    w_state = world_fx.weather_state(context.scene)
    parts: list[str] = []
    if len(util_roots) == 1:
        st = world_fx.utility_fx_state(util_roots[0])
        if st is not None and st.fx_type in wf_core.UTILITY_SPECS:
            parts.append(wf_core.UTILITY_SPECS[st.fx_type].label)
        else:
            parts.append("1 Utility FX")
    elif len(util_roots) > 1:
        parts.append(f"{len(util_roots)} Utility FX")
    if w_state is not None and w_state.weather_type in wf_core.WEATHER_SPECS:
        parts.append(wf_core.WEATHER_SPECS[w_state.weather_type].label)
    return " · ".join(parts) if parts else "Off"


def _draw_world_fx(layout, context) -> None:
    body = _section(layout, "cs2rig_world_fx", "World FX & Weather", _world_fx_header(context), default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    op = body.operator("cs2rig.browse_combat_vfx", text="Browse Live FX", icon="VIEWZOOM")
    op.initial_tab = "utility"

    # Utility Grenades / World FX.
    body.prop(wm, "cs2rig_util_fx_kind")
    body.prop(wm, "cs2rig_util_fx_mode")
    body.operator("cs2rig.spawn_utility_fx", text="Add at 3D Cursor", icon="ADD")

    sel_root = world_fx.utility_fx_root(getattr(context, "active_object", None))
    if sel_root is not None:
        st = world_fx.utility_fx_state(sel_root)
        body.label(text=sel_root.name, icon="EMPTY_AXIS")
        if st is not None:
            if st.fx_type == "smoke_grenade":
                body.prop(wm, "cs2rig_util_smoke_style")
                body.prop(wm, "cs2rig_util_smoke_tint")
                body.prop(wm, "cs2rig_util_reactive_agents")
            if st.mode == wf_core.MODE_FREEZE:
                body.prop(wm, "cs2rig_util_phase", slider=True)
            else:
                body.prop(wm, "cs2rig_util_start_frame")
            body.prop(wm, "cs2rig_util_intensity", slider=True)
            body.prop(wm, "cs2rig_util_scale", slider=True)
            body.prop(wm, "cs2rig_util_seed")
        body.operator("cs2rig.remove_utility_fx", text="Remove Selected", icon="X")

    if world_fx.list_utility_fx_roots(context.scene):
        body.operator("cs2rig.clear_world_fx", text="Clear All Utility FX", icon="TRASH")

    # Weather System.
    body.separator()
    body.prop(wm, "cs2rig_weather_kind")
    w_active = world_fx.has_weather(context.scene)
    row = body.row(align=True)
    row.operator("cs2rig.apply_weather", text="Update Weather" if w_active else "Add Weather", icon="MOD_FLUIDSIM")
    if w_active:
        row.operator("cs2rig.remove_weather", text="", icon="X")
        body.prop(wm, "cs2rig_weather_intensity", slider=True)
        body.prop(wm, "cs2rig_weather_wind_speed", slider=True)
        body.prop(wm, "cs2rig_weather_wind_angle", slider=True)
        body.prop(wm, "cs2rig_weather_drop_size", slider=True)
        body.prop(wm, "cs2rig_weather_bounds", slider=True)
        wcol = body.column(align=True)
        wcol.use_property_split = False
        wcol.prop(wm, "cs2rig_weather_freeze")
        if wm.cs2rig_weather_kind in ("rain", "heavy_storm"):
            wcol.prop(wm, "cs2rig_weather_auto_wet")
        if wm.cs2rig_weather_kind in ("rain", "heavy_storm", "snow", "blizzard"):
            wcol.prop(wm, "cs2rig_weather_affect_chars")

    # Live Character & Weapon Surface Weather (Rain Droplets + Snow Dusting).
    body.separator()
    shead = body.row(align=True)
    shead.label(text="Character & Weapon Surface", icon="MATFLUID")
    if wm.cs2rig_char_rain > 0.001 or wm.cs2rig_char_snow > 0.001:
        shead.operator("cs2rig.reset_surface_weather", text="Reset", icon="X")
    body.prop(wm, "cs2rig_char_rain", slider=True)
    body.prop(wm, "cs2rig_char_snow", slider=True)


def _draw_map(
    layout,
    context,
    collections: dict[str, bpy.types.Collection] | None = None,
) -> None:
    if collections is None:
        collections = maps.maps_in_scene(context.scene)
    missing_dict = maps.missing_maps()
    body = _section(layout, "cs2rig_map", "Map", _map_header(context, collections, missing_dict), default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager
    body.operator("cs2rig.browse_maps", text="Browse Maps", icon="VIEWZOOM")
    if any(m.source == "workshop" for m in _maps.values()):
        src_row = body.row(align=True)
        src_row.prop(wm, "cs2rig_map_source", expand=True)
    body.prop(wm, "cs2rig_map")
    mcol = body.column(align=True)
    mcol.use_property_split = False
    mcol.prop(wm, "cs2rig_map_link")
    mcol.prop(wm, "cs2rig_map_sky")
    mcol.prop(wm, "cs2rig_lightmap_8k")
    if any(maps.probe_worlds(collection) for collection in collections.values()):
        body.prop(wm, "cs2rig_map_probe")
    job = _building()
    if job is not None:
        row = body.row(align=True)
        row.label(text=f"Building {job.game_map.name}  {job.elapsed}", icon="TIME")
        row.operator("cs2rig.cancel_map_build", text="Cancel", icon="X")
    else:
        body.operator("cs2rig.add_map", icon="WORLD")
        body.operator("cs2rig.add_map_environment", icon="WORLD")
    for name, collection in collections.items():
        row = body.row(align=True)
        if maps.is_environment_only(collection):
            kind = "environment"
        else:
            kind = "linked" if collection.library is not None else "copied"
        row.label(text=f"{name} · {kind}", icon="OUTLINER_COLLECTION")
        row.operator("cs2rig.apply_map_sky", text="", icon="LIGHT").name = name
        if maps.probe_worlds(collection):
            row.operator("cs2rig.apply_map_probes", text="", icon="IMAGE_DATA").name = name
        row.operator("cs2rig.remove_map", text="", icon="X").name = name
        game_map = _maps.get(name)
        if game_map is not None and _newer_build(game_map):
            op = body.operator("cs2rig.add_map", text=f"Rebuild {name}", icon="FILE_REFRESH")
            op.name, op.rebuild = name, True
    scene_spots = mapnav.spots_in_scene(context)
    if scene_spots:
        body.prop(wm, "cs2rig_map_spot")
        row = body.row(align=True)
        row.operator("cs2rig.teleport_to_spot", icon="ORIENTATION_GLOBAL")
        chosen = _chosen_spot(context)
        if chosen is not None and chosen[1].kind == "camera":
            row.operator("cs2rig.map_camera_view", text="Camera View", icon="CAMERA_DATA")
    if collections:
        radar_target = _target_live_map(context) or next(iter(collections))
        rop = body.operator("cs2rig.map_radar", text="Open Radar Minimap", icon="TRACKING")
        rop.map_name = radar_target
        body.prop(wm, "cs2rig_crop_radius")
        row = body.row(align=True)
        row.operator("cs2rig.crop_map_view", icon="VIEW_CAMERA")
        live_on = mapcrop_mod.is_live_active(context)
        row.operator(
            "cs2rig.toggle_live_crop",
            text="Live View",
            depress=live_on,
            icon="CHECKBOX_HLT" if live_on else "CHECKBOX_DEHLT",
        )
        cropped = _crop_map_name(context)
        state = mapcrop_mod.crop_state(context, cropped) if cropped else None
        has_spots = bool(scene_spots)
        if has_spots or state is not None:
            row = body.row(align=True)
            if has_spots:
                row.operator("cs2rig.crop_map_area", icon="MESH_CUBE")
            if state is not None:
                row.operator("cs2rig.reset_map_crop", text="Reset Crop", icon="X").name = cropped
        if state is not None:
            body.label(text=state.status_line(), icon="MESH_CUBE")
            body.label(text=state.detail_line())
        target = _target_live_map(context)
        if target:
            target_collection = collections.get(target)
            box = body.box()
            live_col = box.column(use_property_split=True)
            header = live_col.row(align=True)
            header.label(text="Live Environment", icon="LIGHT_SUN")
            header.operator("cs2rig.reset_map_default", text="Reset to Default", icon="X").name = target
            live_col.prop(wm, "cs2rig_live_preset")
            live_col.prop(wm, "cs2rig_sun_azimuth")
            live_col.prop(wm, "cs2rig_sun_elevation")
            live_col.prop(wm, "cs2rig_sun_strength")
            live_col.prop(wm, "cs2rig_sun_temperature")
            live_col.prop(wm, "cs2rig_sky_strength")
            live_col.prop(wm, "cs2rig_interior_lights")
            lamp_summary_fn = getattr(maplive_mod, "lamp_summary", None)
            if lamp_summary_fn is not None:
                try:
                    raw_summary = lamp_summary_fn(context.scene, target)
                except Exception:
                    raw_summary = None
                scale_count_fn = getattr(maplive_mod, "lamp_override_count", None)
                dimmed_count = 0
                if scale_count_fn is not None:
                    try:
                        dimmed_count = int(scale_count_fn(context.scene, target) or 0)
                    except Exception:
                        dimmed_count = 0
                summary_text = ""
                if isinstance(raw_summary, dict):
                    solo_name = str(raw_summary.get("solo") or "")
                    muted_count = int(raw_summary.get("muted") or 0)
                    if solo_name:
                        summary_text = f"Solo: {solo_name}"
                    elif muted_count > 0:
                        summary_text = f"{muted_count} muted"
                    elif dimmed_count > 0:
                        summary_text = f"{dimmed_count} dimmed"
                elif isinstance(raw_summary, (tuple, list)) and len(raw_summary) >= 3:
                    muted_count = int(raw_summary[1] or 0)
                    solo_name = str(raw_summary[2] or "")
                    if solo_name:
                        summary_text = f"Solo: {solo_name}"
                    elif muted_count > 0:
                        summary_text = f"{muted_count} muted"
                    elif dimmed_count > 0:
                        summary_text = f"{dimmed_count} dimmed"
                elif isinstance(raw_summary, str):
                    summary_text = raw_summary
                if summary_text:
                    lrow = live_col.row(align=True)
                    lrow.label(text=summary_text, icon="LIGHT")
                    op = lrow.operator("cs2rig.unmute_all_lamps", text="Reset Lamps", icon="HIDE_OFF")
                    op.name = target
            sel_lamp = _selected_map_lamp(context)
            if sel_lamp is not None and sel_lamp[0] == target:
                map_name, lamp_name, _lamp_obj = sel_lamp
                muted_fn = getattr(maplive_mod, "is_lamp_muted", None)
                solo_fn = getattr(maplive_mod, "solo_lamp", None)
                is_muted = bool(muted_fn(context.scene, map_name, lamp_name)) if muted_fn is not None else False
                is_solo = (solo_fn(context.scene, map_name) == lamp_name) if solo_fn is not None else False
                live_col.label(text=f"Lamp: {lamp_name}", icon="LIGHT")
                lrow = live_col.row(align=True)
                lrow.operator(
                    "cs2rig.toggle_lamp_mute",
                    text="Unmute" if is_muted else "Mute",
                    depress=is_muted,
                    icon="HIDE_ON" if is_muted else "HIDE_OFF",
                )
                lrow.operator(
                    "cs2rig.toggle_lamp_solo",
                    text="Unsolo" if is_solo else "Solo",
                    depress=is_solo,
                    icon="SOLO_ON" if is_solo else "SOLO_OFF",
                )
                live_col.prop(wm, "cs2rig_lamp_scale", slider=True)
            live_col.prop(wm, "cs2rig_fog_on")
            fog_col = live_col.column(use_property_split=True)
            fog_col.enabled = bool(wm.cs2rig_fog_on)
            for prop_name in (
                "cs2rig_fog_density",
                "cs2rig_fog_max_opacity",
                "cs2rig_fog_start",
                "cs2rig_fog_end",
            ):
                fog_col.prop(wm, prop_name)
            fog_col.label(text="Color")
            color_row = fog_col.row(align=True)
            for part in ("cs2rig_fog_red", "cs2rig_fog_green", "cs2rig_fog_blue"):
                color_row.prop(wm, part, text="")
            env_only = maps.is_environment_only(target_collection)
            if not env_only:
                if maplive_mod.has_lightmap(target_collection):
                    live_col.prop(wm, "cs2rig_lightmap_on")
                    lm_row = live_col.row(align=True)
                    lm_row.enabled = bool(wm.cs2rig_lightmap_on)
                    lm_row.prop(wm, "cs2rig_lightmap_strength")
                    res = maplive_mod.lightmap_res(target_collection)
                    if res:
                        live_col.label(text=f"Lightmap: {res} x {res} baked EXR")
                else:
                    live_col.label(text="Baked lightmaps not in this build", icon="INFO")
                    op = live_col.operator(
                        "cs2rig.upgrade_map_lightmaps",
                        text="Upgrade Map (Lightmaps & Shaders)",
                        icon="IMAGE_DATA",
                    )
                    op.name = target
                if maplive_mod.has_wetness(target_collection):
                    live_col.prop(wm, "cs2rig_wetness")
                else:
                    live_col.label(text="Rebuild map to enable wetness", icon="INFO")
                if maplive_mod.has_animated_props(target_collection):
                    live_col.prop(wm, "cs2rig_props_on")
                    speed_row = live_col.row(align=True)
                    speed_row.enabled = bool(wm.cs2rig_props_on)
                    speed_row.prop(wm, "cs2rig_props_speed")
                elif not maplive_mod.has_wetness(target_collection):
                    live_col.label(text="Rebuild map to enable animated props", icon="INFO")
    body.operator("cs2rig.import_campath", icon="IMPORT")
    for name in missing_dict:
        row = body.row(align=True)
        row.alert = True
        row.label(text=f"{name}: file missing", icon="ERROR")
        row.operator("cs2rig.remove_map", text="", icon="X").name = name


def _draw_studio(layout, context) -> None:
    body = _section(layout, "cs2rig_studio", "Studio", _studio_header(context), default_closed=True)
    if body is None:
        return
    body.use_property_split = True
    wm = context.window_manager

    body.operator("cs2rig.browse_studio", icon="VIEWZOOM")

    # HDRI environment controls.
    body.prop(wm, "cs2rig_hdri")
    row = body.row(align=True)
    row.operator("cs2rig.apply_hdri", icon="WORLD")
    row.operator("cs2rig.load_custom_hdri", text="", icon="FILE_FOLDER")
    row.operator("cs2rig.remove_hdri", text="", icon="X")
    hdri_live = hdri.has_hdri(context.scene) and not maplive_mod.is_live_world(context.scene.world)
    standalone_hdri = hdri.is_standalone_hdri(context.scene.world)
    if hdri_live:
        sliders = body.column()
        sliders.use_property_split = True
        sliders.prop(wm, "cs2rig_hdri_strength")
        sliders.prop(wm, "cs2rig_hdri_rotation")
        if standalone_hdri:
            sliders.prop(wm, "cs2rig_hdri_temperature")
            sliders.prop(wm, "cs2rig_hdri_bg_mode")
            if wm.cs2rig_hdri_bg_mode == "blurred":
                sliders.prop(wm, "cs2rig_hdri_bg_blur", slider=True)
            elif wm.cs2rig_hdri_bg_mode == "solid":
                sliders.prop(wm, "cs2rig_hdri_bg_color")

    # Studio stage controls.
    body.separator()
    body.prop(wm, "cs2rig_studio_preset")
    body.prop(wm, "cs2rig_studio_backdrop_mode")
    if not studio.has_studio(context.scene):
        body.operator("cs2rig.add_studio", icon="LIGHT_AREA")
    else:
        body.prop(wm, "cs2rig_studio_exposure")
        body.prop(wm, "cs2rig_studio_rig_rotation")
        mode = wm.cs2rig_studio_backdrop_mode
        if mode == "reflective":
            body.prop(wm, "cs2rig_studio_floor_roughness", slider=True)
        if mode in ("bowl", "reflective"):
            body.prop(wm, "cs2rig_studio_backdrop_color")
        body.prop(wm, "cs2rig_studio_framing")
        body.operator("cs2rig.frame_studio", icon="CAMERA_DATA")

        detail_hdr, detail_body = body.panel("cs2rig_studio_detail", default_closed=True)
        detail_hdr.label(text="Camera & Lights")
        if detail_body is not None:
            detail_body.use_property_split = True
            detail_body.prop(wm, "cs2rig_studio_focal")
            detail_body.prop(wm, "cs2rig_studio_dof")
            if wm.cs2rig_studio_dof:
                detail_body.prop(wm, "cs2rig_studio_dof_fstop")
            detail_body.prop(wm, "cs2rig_studio_key_scale")
            detail_body.prop(wm, "cs2rig_studio_fill_scale")
            detail_body.prop(wm, "cs2rig_studio_rim_scale")
            turntable = studio.has_turntable(context.scene)
            detail_body.operator(
                "cs2rig.toggle_turntable",
                text="Turntable",
                depress=turntable,
                icon="CHECKBOX_HLT" if turntable else "CHECKBOX_DEHLT",
            )
            detail_body.prop(wm, "cs2rig_studio_turntable_mode")
            detail_body.prop(wm, "cs2rig_studio_turntable_cw")

        body.operator("cs2rig.remove_studio", icon="X")

    # Saved Studio presets (matching Loadouts UX).
    body.separator()
    body.prop(wm, "cs2rig_studio_saved")
    body.prop(wm, "cs2rig_studio_saved_name")
    prow = body.row(align=True)
    prow.operator("cs2rig.save_studio_preset", icon="FILE_TICK")
    prow.operator("cs2rig.load_studio_preset", icon="FILEBROWSER")
    prow.operator("cs2rig.delete_studio_preset", text="", icon="X")


def _draw_tools(layout, context) -> None:
    body = _section(layout, "cs2rig_tools", "Tools", default_closed=True)
    if body is None:
        return
    count = _thumbnail_count()
    if count is not None:
        made, total = count
        body.label(text=f"Clip thumbnails: {made:,} of {total:,}", icon="IMAGE_DATA")
    if _preview_job is not None and _preview_job.running:
        row = body.row(align=True)
        row.label(text=_preview_job.progress, icon="TIME")
        row.operator("cs2rig.cancel_clip_previews", text="Cancel", icon="X")
    else:
        body.operator("cs2rig.build_clip_previews", icon="IMAGE_DATA")
    fx_job = fx_previews.batch_job()
    if fx_job is not None and fx_job.running:
        row = body.row(align=True)
        row.label(text=fx_job.progress, icon="TIME")
        row.operator("cs2rig.cancel_fx_previews", text="Cancel", icon="X")
    else:
        body.operator("cs2rig.build_fx_previews", icon="RENDER_ANIMATION")
    body.operator("cs2rig.fix_eyes", icon="MATERIAL")
    body.operator("cs2rig.open_log_folder", icon="FILE_FOLDER")


class CS2RIG_PT_main(bpy.types.Panel):
    bl_idname = "CS2RIG_PT_main"
    bl_label = "CS2 Rigs"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CS2 Rigs"

    def draw_header(self, context):
        if _agent_items:
            self.layout.operator("cs2rig.refresh", text="", icon="FILE_REFRESH")

    def draw(self, context):
        layout = self.layout
        wm = context.window_manager
        _draw_update(layout)
        problem = session.setup_problem()
        dl_status, _dl_done, _dl_total, dl_err, _dl_updating = session.converter_download_state()
        if dl_status in ("downloading", "pending_switch"):
            layout.label(text=session.converter_progress_text(), icon="TIME")
        if problem is not None and problem[0] == "game":
            col = layout.column()
            col.alert = True
            col.label(text=problem[1], icon="ERROR")
            layout.operator("cs2rig.show_preferences", icon="PREFERENCES")
        elif problem is not None:
            if dl_status == "failed":
                col = layout.column()
                col.alert = True
                col.label(text=dl_err or f"Could not download converter {CLI_VERSION}.", icon="ERROR")
                layout.operator("cs2rig.download_converter", text="Retry Converter Download", icon="IMPORT")
            elif dl_status not in ("downloading", "pending_switch"):
                layout.label(text="The converter is needed once (65 MB).", icon="INFO")
                layout.operator("cs2rig.download_converter", icon="IMPORT")
        elif dl_status == "failed":
            row = layout.row(align=True)
            row.label(text=f"Converter update to {CLI_VERSION} failed.", icon="ERROR")
            row.operator("cs2rig.download_converter", text="Retry", icon="FILE_REFRESH")
        elif dl_status == "idle":
            fallback = session.fallback_converter_version()
            if fallback:
                row = layout.row(align=True)
                row.label(text=f"Using converter {fallback}; {CLI_VERSION} available.", icon="INFO")
                row.operator("cs2rig.download_converter", text="Update", icon="IMPORT")
        if not _agent_items and problem is None:
            col = layout.column()
            col.scale_y = 1.4
            col.operator("cs2rig.refresh", icon="FILE_REFRESH")
            layout.label(text="About 30 seconds the first time.", icon="TIME")
        armature = importer.find_character_rig(context)
        is_fp = armature is not None and importer.is_viewmodel_arms(armature)
        weapon_target = _weapon_target(context)
        standalone = weapon_target if weapon_target is not None and importer.is_standalone_weapon(weapon_target) else None
        holstered_target = weapon_target if weapon_target is not None and importer.is_holstered_weapon(weapon_target) else None
        active = getattr(context, "active_object", None)
        sel_lamp = _selected_map_lamp(context)
        util_fx = world_fx.utility_fx_root(active) if active is not None else None
        w_root = world_fx.weather_root(context.scene)
        is_weather_active = (
            active is not None
            and w_root is not None
            and (active is w_root or active.parent is w_root)
        )
        wprop = world_props.world_prop_root(active) if active is not None else None
        prop_active = None
        if active is not None:
            if active.get(props_mod.PROP_ROOT_PROP):
                prop_active = active
            elif active.parent is not None and active.parent.get(props_mod.PROP_ROOT_PROP):
                prop_active = active.parent

        selection_kind = "none"
        selection_label = ""
        status_text = ""
        status_icon = "NONE"
        if sel_lamp is not None:
            selection_kind = "map_lamp"
            selection_label = sel_lamp[1]
            status_text = f"Acting on Lamp · {sel_lamp[1]}"
            status_icon = "LIGHT"
        elif util_fx is not None:
            selection_kind = "utility_fx"
            selection_label = util_fx.name
            status_text = f"Acting on FX · {util_fx.name}"
            status_icon = "SHADERFX"
        elif is_weather_active:
            selection_kind = "weather"
            selection_label = w_root.name
            status_text = "Acting on Weather"
            status_icon = "SHADERFX"
        elif wprop is not None:
            selection_kind = "world_prop"
            selection_label = wprop.name
            status_text = f"Acting on World Prop · {wprop.name}"
            status_icon = "MESH_CUBE"
        elif prop_active is not None:
            selection_kind = "prop"
            selection_label = props_mod.prop_label(prop_active)
            status_text = f"Acting on Prop · {selection_label}"
            status_icon = "MESH_CUBE"
        elif holstered_target is not None:
            selection_kind = "holstered"
            selection_label = _holstered_title(holstered_target)
            status_text = f"Acting on Holstered · {selection_label}"
            status_icon = "OBJECT_DATA"
        elif standalone is not None:
            selection_kind = "weapon"
            selection_label = _standalone_title(standalone)
            status_text = f"Acting on {selection_label}"
            status_icon = "OBJECT_DATA"
        elif is_fp:
            selection_kind = "fp_arms"
            selection_label = _agent_title(armature)
            status_text = f"Acting on First-Person · {selection_label}"
            status_icon = "VIEW_CAMERA"
        elif armature is not None:
            selection_kind = "agent"
            selection_label = _agent_title(armature)
            status_text = f"Acting on {selection_label}"
            status_icon = "ARMATURE_DATA"

        scene_maps = maps.maps_in_scene(context.scene)
        wroot = importer.weapon_root(weapon_target) if weapon_target is not None else None
        wkey = importer.weapon_key(wroot) if wroot is not None else ""
        held_wkey = wkey if (armature is not None and weapon_target is armature) else None

        status_box = layout.box() if _agent_items else layout
        if status_text:
            srow = status_box.row(align=True)
            srow.label(text=status_text, icon=status_icon)
            if _agent_items:
                jump = ui_layout.context_jump_target(
                    wm.cs2rig_ui_tab,
                    show_all=bool(wm.cs2rig_ui_all),
                    selection_kind=selection_kind,
                    selection_label=selection_label,
                )
                if jump is not None:
                    op = srow.operator("cs2rig.switch_ui_tab", text=jump[1], icon="FORWARD")
                    op.tab = jump[0]
        status_box.label(text=_next_hint(context, armature, standalone, scene_maps, wkey=held_wkey), icon="INFO")

        if armature is not None and _pose_rig(armature).has_rig(armature) and _pose_rig(armature).clip_mode(armature):
            box = layout.box()
            box.label(text="Clip Mode: playing game animation.", icon="ACTION")
            op = box.operator("cs2rig.clip_mode", text="Switch to Rig Mode to Pose", icon="ARMATURE_DATA")
            op.clip = False
        if wm.cs2rig_error:
            col = layout.column()
            col.alert = True
            col.label(text=wm.cs2rig_error, icon="ERROR")
            layout.operator("cs2rig.open_log_folder", icon="FILE_FOLDER")
        if not _agent_items:
            return

        # 2x2 workspace mode grid + full-label All & Tools row so labels stay readable in narrow N-panels.
        show_all = bool(wm.cs2rig_ui_all)
        active_tab = wm.cs2rig_ui_tab
        nav = layout.column(align=True)
        for left, right in (
            (ui_layout.TAB_ITEMS[0], ui_layout.TAB_ITEMS[1]),
            (ui_layout.TAB_ITEMS[2], ui_layout.TAB_ITEMS[3]),
        ):
            trow = nav.row(align=True)
            for tab_id, label, _desc, icon, _num in (left, right):
                op = trow.operator(
                    "cs2rig.switch_ui_tab",
                    text=ui_layout.TAB_TITLES.get(tab_id, label),
                    icon=icon,
                    depress=(not show_all and active_tab == tab_id),
                )
                op.tab = tab_id
        toggles = nav.row(align=True)
        toggles.prop(wm, "cs2rig_ui_all", text="Show All", icon="ALIGN_JUSTIFY", toggle=True)
        toggles.prop(wm, "cs2rig_ui_tools", text="Tools", icon="PREFERENCES", toggle=True)

        # 2x3 Quick Browsers grid: every popout label stays readable at Blender's default N-panel width.
        browsers = layout.column(align=True)
        brow1 = browsers.row(align=True)
        brow1.operator("cs2rig.browse_assets", text="Assets", icon="ASSET_MANAGER")
        brow1.operator("cs2rig.browse_clips", text="Clips", icon="ACTION")
        brow1.operator("cs2rig.browse_combat_vfx", text="Live FX", icon="SHADERFX")
        brow2 = browsers.row(align=True)
        brow2.operator("cs2rig.browse_world_props", text="Props", icon="MESH_CUBE")
        brow2.operator("cs2rig.browse_maps", text="Maps", icon="WORLD")
        brow2.operator("cs2rig.browse_studio", text="Looks", icon="LIGHT_SUN")

        has_weapon = bool(wkey)
        eff_weapon = wroot if wroot is not None else weapon_target
        sections = ui_layout.visible_sections(
            active_tab,
            show_all=show_all,
            show_tools=bool(wm.cs2rig_ui_tools),
        )

        if not show_all and active_tab == ui_layout.TAB_ANIMATE and armature is None and not has_weapon:
            empty_box = layout.box()
            empty_box.label(text="Import an agent or weapon first", icon="INFO")
            op = empty_box.operator("cs2rig.switch_ui_tab", text="Open Character", icon="USER")
            op.tab = ui_layout.TAB_CHARACTER

        for sec in sections:
            if sec == "agent":
                _draw_agent(layout, context, armature)
            elif sec == "weapon":
                _draw_weapon(layout, context, weapon_target, armature, wkey=wkey, wroot=wroot)
            elif sec == "loadouts":
                _draw_loadouts(layout, context)
            elif sec == "stickers":
                if has_weapon:
                    _draw_stickers(layout, context, eff_weapon)
            elif sec == "attachments":
                applied_patches = patches.applied_patches(armature) if (armature is not None and not is_fp) else []
                patch_slots = _patch_slots_for(context) if (armature is not None and not is_fp) else None
                patch_agent = (
                    armature is not None
                    and not is_fp
                    and (
                        bool(applied_patches)
                        or (patch_slots is not None and any(item[0] != "NONE" for item in patch_slots))
                    )
                )
                if has_weapon or patch_agent:
                    _draw_attachments(
                        layout,
                        context,
                        eff_weapon,
                        armature,
                        has_weapon=has_weapon,
                        applied_patches=applied_patches,
                        patch_slots=patch_slots,
                    )
            elif sec == "combat_vfx":
                if has_weapon and not holstered_target and combat_vfx.is_firearm(wkey):
                    _draw_combat_vfx(layout, context, eff_weapon, wkey)
                elif not show_all:
                    note = layout.box()
                    note.label(text="Select a firearm to add Weapon Shot FX", icon="INFO")
            elif sec == "gloves":
                if armature is not None:
                    _draw_gloves(layout, context, armature)
            elif sec == "animation":
                if armature is not None:
                    _draw_animation(layout, context, armature, held_wkey=held_wkey)
            elif sec == "pov":
                if armature is not None and is_fp:
                    _draw_pov(layout, context, armature)
            elif sec == "pose":
                if armature is not None:
                    _draw_pose(layout, context, armature)
            elif sec == "weapon_parts":
                if has_weapon:
                    _draw_weapon_parts_section(layout, context, eff_weapon)
            elif sec == "props":
                _draw_props(layout, context)
            elif sec == "world_fx":
                _draw_world_fx(layout, context)
            elif sec == "map":
                _draw_map(layout, context, scene_maps)
            elif sec == "studio":
                _draw_studio(layout, context)
            elif sec == "tools":
                _draw_tools(layout, context)


_classes = (
    CS2RIG_Preferences,
    CS2RIG_ClipName,
    CS2RIG_StickerName,
    CS2RIG_CharmName,
    CS2RIG_PatchName,
    CS2RIG_OT_download_converter,
    CS2RIG_OT_check_update,
    CS2RIG_OT_install_update,
    CS2RIG_OT_show_preferences,
    CS2RIG_OT_open_log_folder,
    CS2RIG_OT_clear_cache,
    CS2RIG_OT_refresh,
    CS2RIG_OT_import_agent,
    CS2RIG_OT_import_viewmodel,
    CS2RIG_OT_look_through_pov,
    CS2RIG_OT_fix_eyes,
    CS2RIG_OT_eye_look_at_camera,
    CS2RIG_OT_eye_reset,
    CS2RIG_OT_load_clip,
    CS2RIG_OT_append_clip_nla,
    CS2RIG_OT_clear_nla,
    CS2RIG_OT_layer_clip_nla,
    CS2RIG_OT_clear_nla_layers,
    CS2RIG_OT_toggle_in_place,
    CS2RIG_OT_build_clip_previews,
    CS2RIG_OT_cancel_clip_previews,
    CS2RIG_OT_cancel_map_build,
    CS2RIG_OT_cancel_gloves,
    CS2RIG_OT_cancel_finish,
    CS2RIG_OT_import_weapon,
    CS2RIG_OT_attach_weapon,
    CS2RIG_OT_remove_weapon,
    CS2RIG_OT_apply_skin,
    CS2RIG_OT_remove_skin,
    CS2RIG_OT_apply_sticker,
    CS2RIG_OT_remove_sticker,
    CS2RIG_OT_clear_stickers,
    CS2RIG_OT_reset_sticker_transform,
    CS2RIG_OT_apply_gen_code,
    CS2RIG_OT_copy_gen_code,
    CS2RIG_OT_copy_share_code,
    CS2RIG_OT_paste_share_code,
    CS2RIG_OT_swap_held_weapon,
    CS2RIG_OT_save_preset,
    CS2RIG_OT_load_preset,
    CS2RIG_OT_delete_preset,
    CS2RIG_OT_attach_charm,
    CS2RIG_OT_remove_charm,
    CS2RIG_OT_bake_charm_physics,
    CS2RIG_OT_clear_charm_physics,
    CS2RIG_OT_set_slab_sticker,
    CS2RIG_OT_clear_slab_sticker,
    CS2RIG_OT_attach_stattrak,
    CS2RIG_OT_remove_stattrak,
    CS2RIG_OT_attach_nametag,
    CS2RIG_OT_remove_nametag,
    CS2RIG_OT_holster_weapon,
    CS2RIG_OT_holster_active_weapon,
    CS2RIG_OT_select_holstered,
    CS2RIG_OT_remove_holstered,
    CS2RIG_OT_apply_patch,
    CS2RIG_OT_remove_patch,
    CS2RIG_OT_import_prop,
    CS2RIG_OT_remove_prop,
    CS2RIG_OT_attach_defuser,
    CS2RIG_OT_detach_defuser,
    CS2RIG_OT_connect_defuser_c4,
    CS2RIG_OT_disconnect_defuser_c4,
    CS2RIG_OT_defuse_pose,
    CS2RIG_OT_apply_gloves,
    CS2RIG_OT_remove_gloves,
    CS2RIG_OT_build_rig,
    CS2RIG_OT_remove_rig,
    CS2RIG_OT_pose_mode,
    CS2RIG_OT_clip_mode,
    CS2RIG_OT_select_controls,
    CS2RIG_OT_snap_limb,
    CS2RIG_OT_set_follow,
    CS2RIG_OT_build_part_rig,
    CS2RIG_OT_remove_part_rig,
    CS2RIG_OT_part_clip_mode,
    CS2RIG_OT_select_parts,
    CS2RIG_OT_add_map,
    CS2RIG_OT_add_map_environment,
    CS2RIG_OT_reset_map_default,
    CS2RIG_OT_remove_map,
    CS2RIG_OT_apply_map_sky,
    CS2RIG_OT_upgrade_map_lightmaps,
    CS2RIG_OT_apply_map_probes,
    CS2RIG_OT_teleport_to_spot,
    CS2RIG_OT_map_camera_view,
    CS2RIG_OT_crop_map_view,
    CS2RIG_OT_toggle_live_crop,
    CS2RIG_OT_crop_map_area,
    CS2RIG_OT_reset_map_crop,
    CS2RIG_OT_import_campath,
    CS2RIG_OT_apply_hdri,
    CS2RIG_OT_load_custom_hdri,
    CS2RIG_OT_remove_hdri,
    CS2RIG_OT_add_studio,
    CS2RIG_OT_remove_studio,
    CS2RIG_OT_frame_studio,
    CS2RIG_OT_toggle_turntable,
    CS2RIG_OT_save_studio_preset,
    CS2RIG_OT_load_studio_preset,
    CS2RIG_OT_delete_studio_preset,
    CS2RIG_OT_apply_combat_vfx,
    CS2RIG_OT_fire_rpm_burst,
    CS2RIG_OT_remove_combat_vfx,
    CS2RIG_OT_sync_vfx_fire_frame,
    CS2RIG_OT_spawn_utility_fx,
    CS2RIG_OT_remove_utility_fx,
    CS2RIG_OT_clear_world_fx,
    CS2RIG_OT_apply_weather,
    CS2RIG_OT_remove_weather,
    CS2RIG_OT_reset_surface_weather,
    CS2RIG_OT_remove_world_prop,
    CS2RIG_OT_build_fx_previews,
    CS2RIG_OT_cancel_fx_previews,
    CS2RIG_OT_switch_ui_tab,
    CS2RIG_OT_toggle_lamp_mute,
    CS2RIG_OT_toggle_lamp_solo,
    CS2RIG_OT_unmute_all_lamps,
    CS2RIG_PT_main,
)


def register():
    global _exit_hooked
    for cls in _classes:
        bpy.utils.register_class(cls)
    if not _exit_hooked:
        atexit.register(_cancel_jobs)
        _exit_hooked = True
    clip_browser.register()
    studio_browser.register()
    vfx_browser.register()
    prop_browser.register()
    asset_browser.register()
    map_browser.register()
    map_radar.register()
    attachment_mod.register_handlers()
    world_fx.register_handlers()
    if _forget_glove_job not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_forget_glove_job)
    if _forget_finish_job not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_forget_finish_job)
    if _forget_map_job not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_forget_map_job)
    if _forget_preview_job not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_forget_preview_job)
    if _forget_live_crop not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_forget_live_crop)
    if _on_file_loaded not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_file_loaded)
    _subscribe_selection_msgbus()
    _start_log()
    updater.start_check(_addon_version())
    session.start_converter_download(can_switch=_no_active_jobs, on_ready=_on_converter_ready)
    wm = bpy.types.WindowManager
    wm.cs2rig_agent = EnumProperty(name="Agent", description="The agent to import. CT agents are listed first", items=lambda self, context: _agent_items or _PRESS_REFRESH)
    wm.cs2rig_auto_rig = BoolProperty(
        name="Auto-Add Pose Controls",
        description="Automatically add the full-body control rig when importing a third-person agent",
        default=True,
    )
    wm.cs2rig_weapon = EnumProperty(name="Weapon", description="The weapon or knife to import, or put in the selected agent's hands", items=lambda self, context: _weapon_items or _PRESS_REFRESH)
    wm.cs2rig_skin = EnumProperty(name="Finish", description="The finish for the selected or held weapon. Only finishes made for this weapon are listed", items=_skin_enum)
    wm.cs2rig_wear = FloatProperty(
        name="Weapon Wear",
        description="How worn the weapon finish is, from 0 (factory new) to 1 (battle-scarred). Kept inside the range the finish allows",
        min=0.0,
        max=1.0,
        default=0.0,
    )
    wm.cs2rig_seed = IntProperty(
        name="Weapon Seed",
        description="Pattern seed, 0 to 1000. Places the pattern, wear and grime where the game puts them",
        min=0,
        max=1000,
        default=0,
    )
    wm.cs2rig_stickers = CollectionProperty(type=CS2RIG_StickerName)
    wm.cs2rig_sticker_slot = EnumProperty(
        name="Slot",
        description="Weapon sticker slot (1 to 5)",
        items=_sticker_slot_items,
        default="0",
        update=_on_sticker_slot_changed,
    )
    wm.cs2rig_sticker = StringProperty(
        name="Sticker",
        description="Search and choose a weapon sticker to apply to the selected slot",
    )
    wm.cs2rig_sticker_wear = FloatProperty(
        name="Scrape",
        description="How scraped the sticker is, from 0 (fresh) to 1 (heavily scraped). Updates live",
        min=0.0,
        max=1.0,
        default=0.0,
        update=_on_sticker_param_changed,
    )
    wm.cs2rig_sticker_offset_x = FloatProperty(
        name="Offset X",
        description="Horizontal placement offset in sticker UV space. Updates live",
        min=-0.5,
        max=0.5,
        default=0.0,
        step=0.5,
        precision=3,
        update=_on_sticker_param_changed,
    )
    wm.cs2rig_sticker_offset_y = FloatProperty(
        name="Offset Y",
        description="Vertical placement offset in sticker UV space. Updates live",
        min=-0.5,
        max=0.5,
        default=-0.4,
        step=0.5,
        precision=3,
        update=_on_sticker_param_changed,
    )
    wm.cs2rig_sticker_scale = FloatProperty(
        name="Scale",
        description="Inverse sticker size in sticker UV space (smaller value = larger sticker). Updates live",
        min=1.0,
        max=40.0,
        default=14.1,
        step=10.0,
        precision=2,
        update=_on_sticker_param_changed,
    )
    wm.cs2rig_sticker_rotation = FloatProperty(
        name="Rotation",
        description="Sticker rotation in degrees. Updates live",
        min=-180.0,
        max=180.0,
        default=0.0,
        step=100.0,
        precision=1,
        update=_on_sticker_param_changed,
    )
    wm.cs2rig_charms = CollectionProperty(type=CS2RIG_CharmName)
    wm.cs2rig_charm = StringProperty(
        name="Charm",
        description="Search and choose a CS2 charm to hang from the weapon's keychain point",
    )
    wm.cs2rig_charm_offset_x = FloatProperty(
        name="Offset X",
        description="Charm placement offset along the weapon's side, in centimetres. Updates live",
        min=-50.0,
        max=50.0,
        soft_min=-25.0,
        soft_max=25.0,
        default=0.0,
        step=10,
        precision=2,
        update=_on_charm_placement_changed,
    )
    wm.cs2rig_charm_offset_y = FloatProperty(
        name="Offset Y",
        description="Charm placement offset across the weapon, in centimetres. Updates live",
        min=-50.0,
        max=50.0,
        soft_min=-25.0,
        soft_max=25.0,
        default=0.0,
        step=10,
        precision=2,
        update=_on_charm_placement_changed,
    )
    wm.cs2rig_charm_offset_z = FloatProperty(
        name="Offset Z",
        description="Charm placement offset along the weapon's length, in centimetres. Updates live",
        min=-50.0,
        max=50.0,
        soft_min=-25.0,
        soft_max=25.0,
        default=0.0,
        step=10,
        precision=2,
        update=_on_charm_placement_changed,
    )
    wm.cs2rig_charm_scale = FloatProperty(
        name="Scale",
        description="Charm size. 1 is the game's size. Updates live",
        min=0.2,
        max=5.0,
        default=1.0,
        step=10,
        precision=2,
        update=_on_charm_placement_changed,
    )
    wm.cs2rig_charm_pattern = IntProperty(
        name="Pattern",
        description="Charm pattern seed (0 to 100000). Updates live for pattern-sensitive charms",
        min=0,
        max=attachments_core.CHARM_PATTERN_MAX,
        default=0,
        update=_on_charm_pattern_changed,
    )
    wm.cs2rig_charm_physics = BoolProperty(
        name="Physics",
        description="Hang the charm with world gravity and swing dynamically during timeline playback",
        default=True,
        update=_on_charm_physics_changed,
    )
    wm.cs2rig_slab_sticker = StringProperty(
        name="Slab Sticker",
        description="Search and choose a CS2 sticker to display inside an attached Sticker Slab charm",
    )
    wm.cs2rig_stattrak_kills = IntProperty(
        name="Kills",
        description="The kill count shown on the StatTrak LED readout, 0 to 999999. Updates live",
        min=0,
        max=999999,
        default=0,
        update=_on_stattrak_kills_changed,
    )
    wm.cs2rig_nametag_text = StringProperty(
        name="Name",
        description="The custom text engraved on the name tag plate. Updates live",
        maxlen=20,
        update=_on_nametag_text_changed,
    )
    wm.cs2rig_holster_weapon = EnumProperty(
        name="Weapon",
        description="The weapon to hang on the selected agent's back, hip or belt",
        items=lambda self, context: _weapon_items or _PRESS_REFRESH,
    )
    wm.cs2rig_holster_slot = EnumProperty(
        name="Slot",
        description="Which of the agent's own holster points to use",
        items=(
            ("primary", "Back", "The agent's primary rifle holster point"),
            ("pistol", "Hip", "The agent's pistol holster point"),
            ("knife", "Belt", "The agent's knife holster point"),
        ),
        default="primary",
    )
    wm.cs2rig_patches = CollectionProperty(type=CS2RIG_PatchName)
    wm.cs2rig_patch = StringProperty(
        name="Patch",
        description="Search and choose a CS2 agent patch to put on the agent's outfit",
    )
    wm.cs2rig_patch_slot = EnumProperty(
        name="Patch Slot",
        description="Which of the agent outfit's own patch slots to use",
        items=_patch_slot_enum,
        update=_on_patch_slot_changed,
    )
    wm.cs2rig_prop_category = EnumProperty(
        name="Prop Category",
        description="Switch between Utility & Gear props and CS2 Chickens",
        items=_prop_category_items,
        default="utility",
        update=_on_prop_category_changed,
    )
    wm.cs2rig_prop = EnumProperty(
        name="Prop",
        description="The CS2 utility model to import: C4, a grenade, the defuse kit, Zeus x27 or a chicken",
        items=_prop_enum,
        update=_on_prop_changed,
    )
    wm.cs2rig_chicken_skin = EnumProperty(
        name="Skin",
        description="CS2 chicken skin material to apply when importing this breed",
        items=_chicken_skin_enum,
    )
    wm.cs2rig_c4_code = StringProperty(
        name="C4 Code",
        description="The digits the C4's LED shows, up to eight. CS2's own bomb code is 7355608",
        maxlen=8,
        default=props_core.DEFAULT_C4_CODE,
        update=_on_c4_code_changed,
    )
    wm.cs2rig_cable_sag = FloatProperty(
        name="Cable Sag",
        description="How far the defuser's two cables hang below the straight line from the hand to the target, in metres",
        min=props_core.CABLE_SAG_MIN,
        max=props_core.CABLE_SAG_MAX,
        default=props_core.DEFAULT_CABLE_SAG,
        precision=3,
        update=_on_cable_sag_changed,
    )
    wm.cs2rig_glove = EnumProperty(name="Gloves", description="The glove finish to put on the selected agent's hands", items=_glove_enum)
    wm.cs2rig_glove_wear = FloatProperty(
        name="Glove Wear",
        description="How worn the gloves are, from 0 (factory new) to 1 (battle-scarred). Kept inside the range the finish allows",
        min=0.0,
        max=1.0,
        default=0.0,
    )
    wm.cs2rig_glove_seed = IntProperty(
        name="Glove Seed",
        description="Varies where the pattern and wear fall, 0 to 1000. The placement is not the one the game gives that seed",
        min=0,
        max=1000,
        default=0,
    )
    wm.cs2rig_gen_code = StringProperty(
        name="Inspect Link / !gen",
        description="A CS2 inspect link, !gen/!g/!s/!gengl code, or CS2L1: loadout share code",
    )
    wm.cs2rig_preset = EnumProperty(
        name="Preset",
        description="A saved loadout to apply, or the one to save over",
        items=_preset_enum,
    )
    wm.cs2rig_preset_name = StringProperty(
        name="Preset Name",
        description="The name to save the current loadout under",
    )
    wm.cs2rig_map_source = EnumProperty(
        name="Map Source",
        description="Filter maps by Official CS2 install or subscribed Steam Workshop maps",
        items=_map_source_items,
        default="all",
    )

    def _filtered_map_enum(self, context):
        if not _map_items:
            return _PRESS_REFRESH
        src = str(getattr(self, "cs2rig_map_source", "all") or "all")
        if src == "all":
            return _map_items
        _map_items_filtered[:] = [
            item for item in _map_items if (_maps.get(item[0]) is not None and _maps[item[0]].source == src)
        ]
        return _map_items_filtered or [("NONE", f"No {src} maps", f"No {src} maps found")]

    wm.cs2rig_map = EnumProperty(name="Map", description="The map to add to the scene. Backdrop scenes are the small scenes behind the game's menus", items=_filtered_map_enum)
    wm.cs2rig_map_link = BoolProperty(
        name="Link to Map File",
        description="Keep the map in its own file and link to it, so this file stays small. Turn off to copy the map into this file",
        default=True,
    )
    wm.cs2rig_map_sky = BoolProperty(
        name="Map Sky & Lights",
        description="Use the map's real CS2 sky and its calibrated lights. Turn off for the plain fallback sky and no map lights",
        default=True,
    )
    wm.cs2rig_lightmap_8k = BoolProperty(
        name="8K Lightmaps",
        description="Encode baked map lightmaps at 8192 x 8192 (about 55 MB) instead of 4096 x 4096 (about 22 MB)",
        default=False,
    )
    wm.cs2rig_map_probe = EnumProperty(
        name="Cubemap Probe",
        description="Which baked indoor cubemap of the maps in this scene to use for its lighting",
        items=_probe_items,
    )
    wm.cs2rig_map_spot = EnumProperty(
        name="Map Location",
        description="A spawn, bombsite, map camera or callout of a map in this scene. Teleport moves the active subject there",
        items=_spot_items,
        update=_on_live_target_changed,
    )
    wm.cs2rig_crop_radius = FloatProperty(
        name="Crop Radius",
        description=(
            "How far around the current 3D view, Camera or chosen Map Location a crop or Live View "
            "keeps geometry and interior lights, in metres. The map's sun and real HDR sky are always kept"
        ),
        min=crop_core.MIN_RADIUS,
        max=crop_core.MAX_RADIUS,
        default=crop_core.DEFAULT_RADIUS,
        subtype="DISTANCE",
        step=10,
        precision=1,
        update=_on_crop_radius_changed,
    )
    wm.cs2rig_live_preset = EnumProperty(
        name="Preset",
        description="Time-of-day lighting preset based on this map's own sun and sky",
        items=_live_preset_items,
        default="default",
        update=_on_live_preset_changed,
    )
    wm.cs2rig_sun_azimuth = FloatProperty(
        name="Sun Azimuth",
        description="Turn the sun around the map in degrees. The HDR sky turns with it",
        min=-180.0,
        max=180.0,
        default=0.0,
        step=10,
        precision=1,
        update=_on_live_changed,
    )
    wm.cs2rig_sun_elevation = FloatProperty(
        name="Sun Elevation",
        description="Height of the sun above the horizon in degrees",
        min=-5.0,
        max=85.0,
        default=35.0,
        step=10,
        precision=1,
        update=_on_live_changed,
    )
    wm.cs2rig_sun_strength = FloatProperty(
        name="Sun Strength",
        description="Brightness of the sun relative to the map's own sun",
        min=0.0,
        max=10.0,
        soft_max=3.0,
        default=1.0,
        precision=2,
        update=_on_live_changed,
    )
    wm.cs2rig_sun_temperature = FloatProperty(
        name="Warmth (K)",
        description="Colour temperature of the sun in Kelvin: 6500 is the map's own neutral sun, lower is warmer",
        min=2000.0,
        max=12000.0,
        default=6500.0,
        step=100,
        precision=0,
        update=_on_live_changed,
    )
    wm.cs2rig_sky_strength = FloatProperty(
        name="Sky Strength",
        description="Brightness of the map's HDR sky relative to its own",
        min=0.0,
        max=10.0,
        soft_max=3.0,
        default=1.0,
        precision=2,
        update=_on_live_changed,
    )
    wm.cs2rig_interior_lights = FloatProperty(
        name="Interior Lights",
        description="Brightness multiplier for the map's non-sun lamps",
        min=0.0,
        max=5.0,
        default=1.0,
        precision=2,
        update=_on_live_changed,
    )
    wm.cs2rig_fog_on = BoolProperty(
        name="Distance Fog",
        description="Blend distant map geometry into the map's real CS2 fog. The HDR sky stays untouched",
        default=False,
        update=_on_live_changed,
    )
    wm.cs2rig_fog_density = FloatProperty(
        name="Fog Density",
        description="Multiplier on the map's fog strength",
        min=0.0,
        max=5.0,
        default=1.0,
        precision=2,
        update=_on_live_changed,
    )
    wm.cs2rig_fog_max_opacity = FloatProperty(
        name="Fog Opacity",
        description="Strongest fog opacity at the far end of the fog range",
        min=0.0,
        max=1.0,
        default=0.5,
        precision=2,
        update=_on_live_changed,
    )
    wm.cs2rig_fog_start = FloatProperty(
        name="Fog Start",
        description="Distance in metres where fog begins",
        min=0.0,
        max=5000.0,
        default=10.0,
        step=100,
        precision=1,
        update=_on_live_changed,
    )
    wm.cs2rig_fog_end = FloatProperty(
        name="Fog End",
        description="Distance in metres where fog reaches full strength",
        min=1.0,
        max=5000.0,
        default=250.0,
        step=100,
        precision=1,
        update=_on_live_changed,
    )
    wm.cs2rig_fog_color = FloatVectorProperty(
        name="Fog Color",
        description="Linear RGB colour distant geometry blends into",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=maplive_core.FOG_FALLBACK_COLOR,
        update=_on_live_changed,
    )
    wm.cs2rig_fog_red = FloatProperty(
        name="Fog Red",
        description="Red channel of the distance fog colour",
        min=0.0,
        max=1.0,
        default=maplive_core.FOG_FALLBACK_COLOR[0],
        precision=3,
        update=_on_fog_part_changed,
    )
    wm.cs2rig_fog_green = FloatProperty(
        name="Fog Green",
        description="Green channel of the distance fog colour",
        min=0.0,
        max=1.0,
        default=maplive_core.FOG_FALLBACK_COLOR[1],
        precision=3,
        update=_on_fog_part_changed,
    )
    wm.cs2rig_fog_blue = FloatProperty(
        name="Fog Blue",
        description="Blue channel of the distance fog colour",
        min=0.0,
        max=1.0,
        default=maplive_core.FOG_FALLBACK_COLOR[2],
        precision=3,
        update=_on_fog_part_changed,
    )
    wm.cs2rig_wetness = FloatProperty(
        name="Wetness",
        description="Puddles and wet, darker, glossier floors. Needs a rebuilt map",
        min=0.0,
        max=1.0,
        default=0.0,
        precision=2,
        update=_on_wetness_changed,
    )
    wm.cs2rig_props_on = BoolProperty(
        name="Animated Props",
        description="Play the map's animated props (ceiling fans, cloth and flags). Needs a rebuilt map",
        default=True,
        update=_on_props_changed,
    )
    wm.cs2rig_props_speed = FloatProperty(
        name="Prop Speed",
        description="Playback speed of the map's animated props",
        min=0.05,
        max=5.0,
        default=1.0,
        precision=2,
        update=_on_props_changed,
    )
    wm.cs2rig_lightmap_on = BoolProperty(
        name="Baked Lightmaps",
        description=(
            "Use the map's baked CS2 irradiance lightmap: warm sky, bounce and static lamp GI "
            "with the live sun kept on for crisp shadows. Off keeps the original lighting exactly"
        ),
        default=False,
        update=_on_live_changed,
    )
    wm.cs2rig_lightmap_strength = FloatProperty(
        name="Lightmap Strength",
        description="Brightness of the baked lightmap in Hybrid mode",
        min=0.0,
        max=2.0,
        soft_max=1.5,
        default=1.0,
        precision=2,
        update=_on_live_changed,
    )
    wm.cs2rig_clips = CollectionProperty(type=CS2RIG_ClipName)
    wm.cs2rig_clip = StringProperty(name="Clip", description="The game animation to load on the selected agent")
    wm.cs2rig_match_clips = BoolProperty(
        name="Only clips for the held weapon",
        description="List only clips made for the kind of weapon the agent holds, so it sits in the hands. Untick to see every clip",
        default=True,
        update=lambda self, context: _fill_clips(context),
    )
    wm.cs2rig_blend_frames = IntProperty(
        name="Blend Frames",
        description="Frames a clip appended to the NLA chain takes to blend in from the clip before it",
        min=0,
        max=30,
        default=nla_core.DEFAULT_BLEND_FRAMES,
    )
    wm.cs2rig_studio_preset = EnumProperty(
        name="Lighting",
        description="Studio lighting and backdrop mood",
        items=_studio_preset_items,
        default="studio",
        update=_on_studio_preset_changed,
    )
    wm.cs2rig_studio_backdrop = BoolProperty(
        name="Backdrop",
        description="Show the seamless curved studio backdrop behind the subject",
        default=True,
        update=_on_studio_legacy_backdrop_changed,
    )
    wm.cs2rig_studio_backdrop_mode = EnumProperty(
        name="Backdrop",
        description="Studio backdrop style: matte bowl, glossy reflective floor, transparent shadow catcher, or off",
        items=_studio_backdrop_mode_items,
        default="bowl",
        update=_on_studio_setting_changed,
    )
    wm.cs2rig_studio_backdrop_color = FloatVectorProperty(
        name="Backdrop Color",
        description="Custom backdrop tint override. Updates live",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.058, 0.064, 0.074),
        update=_on_studio_backdrop_color_changed,
    )
    wm.cs2rig_studio_floor_roughness = FloatProperty(
        name="Floor Roughness",
        description="Glossiness of the reflective studio floor (0 = mirror, 1 = matte). Updates live",
        min=0.0,
        max=1.0,
        default=0.08,
        precision=2,
        update=_on_studio_setting_changed,
    )
    wm.cs2rig_studio_exposure = FloatProperty(
        name="Exposure",
        description="Overall brightness multiplier for all three studio softboxes. Updates live",
        min=0.0,
        max=10.0,
        soft_max=3.0,
        default=1.0,
        precision=2,
        update=_on_studio_setting_changed,
    )
    wm.cs2rig_studio_rig_rotation = FloatProperty(
        name="Light Rotation",
        description="Rotate the 3-point studio light rig around the subject in degrees. Updates live",
        min=-360.0,
        max=360.0,
        default=0.0,
        step=100,
        precision=1,
        update=_on_studio_setting_changed,
    )
    wm.cs2rig_studio_key_scale = FloatProperty(
        name="Key Light",
        description="Relative brightness multiplier for the Key softbox. Updates live",
        min=0.0,
        max=5.0,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=_on_studio_setting_changed,
    )
    wm.cs2rig_studio_fill_scale = FloatProperty(
        name="Fill Light",
        description="Relative brightness multiplier for the Fill softbox. Updates live",
        min=0.0,
        max=5.0,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=_on_studio_setting_changed,
    )
    wm.cs2rig_studio_rim_scale = FloatProperty(
        name="Rim Light",
        description="Relative brightness multiplier for the Rim softbox. Updates live",
        min=0.0,
        max=5.0,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=_on_studio_setting_changed,
    )
    wm.cs2rig_studio_framing = EnumProperty(
        name="Framing",
        description="Camera angle and crop preset for Frame Subject",
        items=_studio_framing_items,
        default="full",
        update=_on_studio_framing_changed,
    )
    wm.cs2rig_studio_focal = FloatProperty(
        name="Focal Length",
        description="Studio camera lens focal length in millimetres. Updates live",
        min=12.0,
        max=300.0,
        soft_min=24.0,
        soft_max=135.0,
        default=studio_core.DEFAULT_FOCAL_LENGTH_MM,
        step=100,
        precision=1,
        update=_on_studio_camera_changed,
    )
    wm.cs2rig_studio_dof = BoolProperty(
        name="Depth of Field",
        description="Auto-focus studio camera Depth of Field on the subject target",
        default=False,
        update=_on_studio_camera_changed,
    )
    wm.cs2rig_studio_dof_fstop = FloatProperty(
        name="f-Stop",
        description="Aperture f-stop for studio Depth of Field (lower = stronger background blur)",
        min=0.7,
        max=32.0,
        soft_min=1.2,
        soft_max=11.0,
        default=2.8,
        precision=1,
        update=_on_studio_camera_changed,
    )
    wm.cs2rig_studio_turntable_mode = EnumProperty(
        name="Turntable Mode",
        description="Orbit the camera and lights around the subject, or keep the camera locked and spin only the lights",
        items=_studio_turntable_mode_items,
        default="camera",
        update=_on_studio_turntable_option_changed,
    )
    wm.cs2rig_studio_turntable_cw = BoolProperty(
        name="Clockwise",
        description="Reverse turntable orbit direction",
        default=False,
        update=_on_studio_turntable_option_changed,
    )
    wm.cs2rig_studio_saved = EnumProperty(
        name="Saved Preset",
        description="A saved Studio and HDRI preset to load or delete",
        items=_studio_saved_enum,
    )
    wm.cs2rig_studio_saved_name = StringProperty(
        name="Preset Name",
        description="Name to save the current Studio and HDRI setup under",
    )
    wm.cs2rig_hdri = EnumProperty(
        name="CS2 HDRI",
        description="A real in-game CS2 sky, inspect cubemap, or custom HDRI to light this scene with",
        items=_hdri_enum,
    )
    wm.cs2rig_hdri_strength = FloatProperty(
        name="HDRI Strength",
        description="Brightness of the active CS2 sky. Updates live, on a standalone HDRI or a map's own sky",
        min=0.0,
        max=50.0,
        soft_max=8.0,
        default=1.0,
        step=10,
        precision=2,
        update=_on_hdri_strength_changed,
    )
    wm.cs2rig_hdri_rotation = FloatProperty(
        name="HDRI Rotation",
        description="Turn the active CS2 sky about Z, in degrees from the direction its material gives it. Updates live",
        min=-360.0,
        max=360.0,
        default=0.0,
        step=100,
        precision=1,
        update=_on_hdri_rotation_changed,
    )
    wm.cs2rig_hdri_temperature = FloatProperty(
        name="Temperature (K)",
        description="White-balance temperature tint for the HDRI (6500K is neutral, lower is warmer, higher is cooler)",
        min=hdri_core.MIN_TEMPERATURE,
        max=hdri_core.MAX_TEMPERATURE,
        default=hdri_core.DEFAULT_TEMPERATURE,
        step=100,
        precision=0,
        update=_on_hdri_temperature_changed,
    )
    wm.cs2rig_hdri_bg_mode = EnumProperty(
        name="Background",
        description="What the camera sees behind the subject while the HDRI keeps lighting and reflecting",
        items=_hdri_bg_mode_items,
        default="hdri",
        update=_on_hdri_bg_mode_changed,
    )
    wm.cs2rig_hdri_bg_blur = FloatProperty(
        name="Background Blur",
        description="Amount of smooth bokeh blur on the HDRI camera background (0 = sharp, 1 = soft)",
        min=0.0,
        max=1.0,
        default=hdri.DEFAULT_BG_BLUR,
        precision=2,
        update=_on_hdri_bg_blur_changed,
    )
    wm.cs2rig_hdri_bg_color = FloatVectorProperty(
        name="BG Color",
        description="Solid camera backdrop color while keeping full HDRI lighting and reflections",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=hdri.DEFAULT_BG_COLOR,
        update=_on_hdri_bg_color_changed,
    )
    wm.cs2rig_pov_preset = EnumProperty(
        name="Preset",
        description="CS2 viewmodel camera preset",
        items=_pov_preset_items,
        default="classic",
        update=_on_pov_preset_changed,
    )
    wm.cs2rig_pov_fov = FloatProperty(
        name="Viewmodel FOV",
        description="Source 2 4:3 Hor+ viewmodel_fov (CS2 standard 54 to 68 degrees; extended creative range 30 to 120)",
        min=vm_core.FOV_HARD_MIN,
        max=vm_core.FOV_HARD_MAX,
        soft_min=vm_core.FOV_MIN,
        soft_max=90.0,
        default=vm_core.DEFAULT_FOV,
        step=10,
        precision=1,
        update=_on_pov_slider_changed,
    )
    wm.cs2rig_pov_offset_x = FloatProperty(
        name="Offset X",
        description="viewmodel_offset_x in inches (CS2 standard -2.0 to 2.5; extended creative range -20 to 20, positive moves right)",
        min=-20.0,
        max=20.0,
        soft_min=-8.0,
        soft_max=8.0,
        default=2.5,
        step=10,
        precision=2,
        update=_on_pov_slider_changed,
    )
    wm.cs2rig_pov_offset_y = FloatProperty(
        name="Offset Y",
        description="viewmodel_offset_y in inches (CS2 standard -2.0 to 2.0; extended creative range -20 to 20, positive moves forward)",
        min=-20.0,
        max=20.0,
        soft_min=-8.0,
        soft_max=8.0,
        default=0.0,
        step=10,
        precision=2,
        update=_on_pov_slider_changed,
    )
    wm.cs2rig_pov_offset_z = FloatProperty(
        name="Offset Z",
        description="viewmodel_offset_z in inches (CS2 standard -2.0 to 2.0; extended creative range -20 to 20, positive moves up)",
        min=-20.0,
        max=20.0,
        soft_min=-8.0,
        soft_max=8.0,
        default=-1.5,
        step=10,
        precision=2,
        update=_on_pov_slider_changed,
    )
    wm.cs2rig_vfx_preset = EnumProperty(
        name="FX Preset",
        description="Combat VFX firing style preset",
        items=_vfx_preset_items,
        default="authentic",
        update=_on_vfx_preset_changed,
    )
    wm.cs2rig_vfx_mode = EnumProperty(
        name="FX Mode",
        description="Freeze Frame for instant stills/thumbnails, or Animated Burst synced to the weapon's real CS2 RPM",
        items=_vfx_mode_items,
        default=vfx_core.MODE_FREEZE,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_fire_frame = IntProperty(
        name="Fire Frame",
        description="Frame on which the shot or burst begins",
        min=1,
        max=100000,
        default=1,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_burst_count = IntProperty(
        name="Burst Count",
        description="Number of rounds in an RPM-synced burst or full-auto spray (1–30)",
        min=1,
        max=vfx_core.MAX_RPM_BURST_SHOTS,
        default=3,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_fire_mode = EnumProperty(
        name="Fire Mode",
        description="RPM-synced firing pattern (Single Tap, 3-Round Burst, 8-Round Spray, Full-Auto Mag)",
        items=_vfx_fire_mode_items,
        default=vfx_core.FIRE_MODE_BURST3,
        update=_on_vfx_fire_mode_changed,
    )
    wm.cs2rig_vfx_recoil_kick = BoolProperty(
        name="Recoil Kick",
        description="Procedural weapon recoil kickback and muzzle climb synced to exact RPM shot frames",
        default=True,
        update=_on_vfx_live_changed,
    )
    wm.cs2rig_vfx_shot_phase = FloatProperty(
        name="Shot Phase",
        description="Mid-shot freeze progression (0 = ignition, 1 = shell & tracer further out). Updates live",
        min=0.0,
        max=1.0,
        default=0.18,
        precision=2,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_intensity = FloatProperty(
        name="Intensity",
        description="Overall brightness multiplier for muzzle flash, fire light, tracer and smoke. Updates live",
        min=0.0,
        max=5.0,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_scale = FloatProperty(
        name="Scale",
        description="Overall scale multiplier for muzzle flash, shell casings, tracer and smoke. Updates live",
        min=0.2,
        max=3.0,
        soft_min=0.5,
        soft_max=2.0,
        default=1.0,
        precision=2,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_floor_z = FloatProperty(
        name="Floor Z",
        description="World Z height where ejected 3D shells bounce and settle, in metres",
        min=-1000.0,
        max=1000.0,
        default=0.0,
        precision=2,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_seed = IntProperty(
        name="Seed",
        description="Random seed for flash rotation, shell tumble and shotgun pellet spread. Updates live",
        min=0,
        max=10000,
        default=0,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_suppressed = BoolProperty(
        name="Suppressed",
        description="Fire from the suppressor tip (muzzle_flash2) with subtle flash and elevated smoke",
        default=True,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_muzzle = BoolProperty(
        name="Muzzle Flash",
        description="Show the multi-angle 3D muzzle flash mesh",
        default=True,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_light = BoolProperty(
        name="Fire Light",
        description="Cast dynamic muzzle fire light across the weapon, hands, agent and scene",
        default=True,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_shells = BoolProperty(
        name="Ejected Shells",
        description="Spawn real CS2 3D tumbling shell casings from the ejection port",
        default=True,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_tracer = BoolProperty(
        name="Bullet Tracer",
        description="Show bullet tracer, shotgun pellet fan, AWP vapor wisp or Zeus electric arc",
        default=True,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_vfx_smoke = BoolProperty(
        name="Barrel Smoke",
        description="Show soft lit gunsmoke wisps drifting from the barrel",
        default=True,
        update=_on_vfx_setting_changed,
    )
    wm.cs2rig_util_fx_kind = EnumProperty(
        name="Utility FX",
        description="CS2 Utility Grenade or world effect to spawn at the 3D cursor",
        items=_util_fx_kind_items,
        default="smoke_grenade",
    )
    wm.cs2rig_util_fx_mode = EnumProperty(
        name="Utility Mode",
        description="Freeze Frame for stills/thumbnails, or Animated for keyframed bloom/detonation",
        items=_util_fx_mode_items,
        default=wf_core.MODE_FREEZE,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "mode", str(self.cs2rig_util_fx_mode)),
    )
    wm.cs2rig_util_smoke_style = EnumProperty(
        name="Smoke Style",
        description="Volumetric Dome (fast Cycles & EEVEE) or CS2 Sprite Cloud (authentic billboard cluster)",
        items=_util_smoke_style_items,
        default=wf_core.SMOKE_STYLE_VOLUMETRIC,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "smoke_style", str(self.cs2rig_util_smoke_style)),
    )
    wm.cs2rig_util_smoke_tint = EnumProperty(
        name="Smoke Tint",
        description="CS2 team tint for Smoke Grenades (Neutral, CT Cool, or T Warm)",
        items=_util_smoke_tint_items,
        default=wf_core.TEAM_TINT_NEUTRAL,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "team_tint", str(self.cs2rig_util_smoke_tint)),
    )
    wm.cs2rig_util_phase = FloatProperty(
        name="Phase",
        description="Freeze-frame progression (0 = ignition/pop, 1 = full bloom/smoke). Updates live",
        min=0.0,
        max=1.0,
        default=0.65,
        precision=2,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "phase", float(self.cs2rig_util_phase)),
    )
    wm.cs2rig_util_start_frame = IntProperty(
        name="Start Frame",
        description="Timeline frame where the animated Utility FX begins",
        min=1,
        max=100000,
        default=1,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "start_frame", max(1, int(self.cs2rig_util_start_frame))),
    )
    wm.cs2rig_util_intensity = FloatProperty(
        name="Intensity",
        description="Brightness and density multiplier for the selected Utility FX. Updates live",
        min=0.05,
        max=6.0,
        soft_max=3.0,
        default=1.0,
        precision=2,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "intensity", float(self.cs2rig_util_intensity)),
    )
    wm.cs2rig_util_scale = FloatProperty(
        name="Scale",
        description="Overall size multiplier for the selected Utility FX. Updates live",
        min=0.15,
        max=5.0,
        soft_min=0.4,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "scale", float(self.cs2rig_util_scale)),
    )
    wm.cs2rig_util_seed = IntProperty(
        name="Seed",
        description="Random variation seed for smoke lobes, flames, embers, and shrapnel. Updates live",
        min=0,
        max=10000,
        default=0,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "seed", int(self.cs2rig_util_seed)),
    )
    wm.cs2rig_weather_kind = EnumProperty(
        name="Weather",
        description="Scene-level CS2 Weather preset (Cycles & Blender 5.3 EEVEE)",
        items=_weather_kind_items,
        default="rain",
        update=_on_weather_kind_changed,
    )
    wm.cs2rig_weather_intensity = FloatProperty(
        name="Intensity",
        description="Density and brightness multiplier for the active Weather system. Updates live",
        min=0.05,
        max=5.0,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_weather_wind_speed = FloatProperty(
        name="Wind Speed",
        description="Lateral wind velocity in metres per second. Updates live",
        min=0.0,
        max=20.0,
        soft_max=10.0,
        default=2.4,
        precision=2,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_weather_wind_angle = FloatProperty(
        name="Wind Angle",
        description="Wind direction angle in degrees around Z. Updates live",
        min=0.0,
        max=360.0,
        default=25.0,
        precision=1,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_weather_drop_size = FloatProperty(
        name="Drop Size",
        description="Particle scale multiplier for rain streaks, snowflakes, or embers. Updates live",
        min=0.2,
        max=4.0,
        soft_min=0.4,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_weather_bounds = FloatProperty(
        name="Bounds Radius",
        description="Horizontal radius of the weather volume around the scene anchor, in metres",
        min=2.0,
        max=80.0,
        soft_min=4.0,
        soft_max=32.0,
        default=14.0,
        precision=1,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_weather_freeze = BoolProperty(
        name="Freeze Motion",
        description="Freeze weather particles in place for crisp still renders",
        default=False,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_util_reactive_agents = BoolProperty(
        name="Reactive Agents",
        description="Part billowing smoke around agents standing inside the cloud (Cycles & EEVEE)",
        default=True,
        update=lambda self, ctx: _on_util_fx_field_changed(self, ctx, "reactive_agents", bool(self.cs2rig_util_reactive_agents)),
    )
    wm.cs2rig_weather_auto_wet = BoolProperty(
        name="Auto Map Wetness",
        description="Automatically dial up Live Map surface wetness when Rain or Heavy Storm is active",
        default=True,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_weather_affect_chars = BoolProperty(
        name="Wet/Snow Characters",
        description="Automatically drive beaded rain droplets or top-surface snow dusting on agents, gloves and weapons",
        default=True,
        update=_on_weather_setting_changed,
    )
    wm.cs2rig_char_rain = FloatProperty(
        name="Rain Droplets",
        description="Live beaded rain droplets and wet specular sheen on agents, gloves and weapons",
        min=0.0,
        max=1.0,
        default=0.0,
        precision=2,
        update=_on_surface_weather_changed,
    )
    wm.cs2rig_char_snow = FloatProperty(
        name="Snow Dusting",
        description="Live top-surface powdery snow accumulation on agents, shoulders, helmets and weapons",
        min=0.0,
        max=1.0,
        default=0.0,
        precision=2,
        update=_on_surface_weather_changed,
    )
    wm.cs2rig_ui_tab = EnumProperty(
        name="Workspace",
        items=ui_layout.TAB_ITEMS,
        default=ui_layout.TAB_CHARACTER,
        options={"SKIP_SAVE"},
    )
    wm.cs2rig_ui_all = BoolProperty(
        name="Show All",
        description="Show every CS2 Rigs section stacked in one column (Classic layout)",
        default=False,
        options={"SKIP_SAVE"},
    )
    wm.cs2rig_ui_tools = BoolProperty(
        name="Tools",
        description="Show the Tools drawer (updates, cache and logs)",
        default=False,
        options={"SKIP_SAVE"},
    )
    wm.cs2rig_lamp_scale = FloatProperty(
        name="Lamp Power",
        description="Intensity multiplier for the selected map lamp",
        min=0.0,
        max=4.0,
        soft_max=2.5,
        default=1.0,
        precision=2,
        update=_on_lamp_scale_changed,
        options={"SKIP_SAVE"},
    )
    wm.cs2rig_eye_yaw = FloatProperty(
        name="Look Left / Right",
        description="Horizontal 3D eye gaze angle in degrees",
        min=-35.0,
        max=35.0,
        default=0.0,
        subtype="NONE",
        precision=1,
        update=_on_eye_gaze_changed,
    )
    wm.cs2rig_eye_pitch = FloatProperty(
        name="Look Up / Down",
        description="Vertical 3D eye gaze angle in degrees",
        min=-25.0,
        max=25.0,
        default=0.0,
        subtype="NONE",
        precision=1,
        update=_on_eye_gaze_changed,
    )
    wm.cs2rig_eye_override = BoolProperty(
        name="Pose Eyes Over Clip",
        description="Keep 3D eye controls active even while a game clip is playing",
        default=True,
        update=_on_eye_override_changed,
    )
    wm.cs2rig_nla_mask = EnumProperty(
        name="Body Mask",
        description="Body region driven by a layered NLA clip (Upper, Lower, Arms, Head)",
        items=_nla_mask_items,
        default=_nla_mask_items[0][0],
    )
    wm.cs2rig_nla_layer_influence = FloatProperty(
        name="Layer Influence",
        description="Blend weight of active upper/lower-body NLA layers",
        min=0.0,
        max=1.0,
        default=1.0,
        subtype="FACTOR",
        precision=2,
        update=_on_nla_layer_influence_changed,
    )
    wm.cs2rig_error = StringProperty(name="Last Error")


def unregister():
    global _exit_hooked, _map_job, _preview_job, _glove_job, _finish_job
    map_radar.unregister()
    map_browser.unregister()
    asset_browser.unregister()
    prop_browser.unregister()
    vfx_browser.unregister()
    studio_browser.unregister()
    clip_browser.unregister()
    econ_icons.cancel_all()
    fx_previews.cancel_all()
    world_fx.unregister_handlers()
    attachment_mod.unregister_handlers()
    if _forget_glove_job in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_forget_glove_job)
    if _forget_finish_job in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_forget_finish_job)
    if _forget_map_job in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_forget_map_job)
    if _forget_preview_job in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_forget_preview_job)
    if _forget_live_crop in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_forget_live_crop)
    if _on_file_loaded in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_file_loaded)
    bpy.msgbus.clear_by_owner(_MSGBUS_OWNER)
    mapcrop_mod.stop_live_crop(None, restore=False)
    session.stop_converter_download()
    _cancel_jobs()
    _map_job = _preview_job = _glove_job = _finish_job = None
    if _exit_hooked:
        atexit.unregister(_cancel_jobs)
        _exit_hooked = False
    wm = bpy.types.WindowManager
    for name in (
        "cs2rig_error",
        "cs2rig_nla_layer_influence",
        "cs2rig_nla_mask",
        "cs2rig_eye_override",
        "cs2rig_eye_pitch",
        "cs2rig_eye_yaw",
        "cs2rig_char_snow",
        "cs2rig_char_rain",
        "cs2rig_weather_affect_chars",
        "cs2rig_util_reactive_agents",
        "cs2rig_map_source",
        "cs2rig_lamp_scale",
        "cs2rig_ui_tools",
        "cs2rig_ui_all",
        "cs2rig_ui_tab",
        "cs2rig_weather_auto_wet",
        "cs2rig_weather_freeze",
        "cs2rig_weather_bounds",
        "cs2rig_weather_drop_size",
        "cs2rig_weather_wind_angle",
        "cs2rig_weather_wind_speed",
        "cs2rig_weather_intensity",
        "cs2rig_weather_kind",
        "cs2rig_util_seed",
        "cs2rig_util_scale",
        "cs2rig_util_intensity",
        "cs2rig_util_start_frame",
        "cs2rig_util_phase",
        "cs2rig_util_smoke_tint",
        "cs2rig_util_smoke_style",
        "cs2rig_util_fx_mode",
        "cs2rig_util_fx_kind",
        "cs2rig_vfx_smoke",
        "cs2rig_vfx_tracer",
        "cs2rig_vfx_shells",
        "cs2rig_vfx_light",
        "cs2rig_vfx_muzzle",
        "cs2rig_vfx_suppressed",
        "cs2rig_vfx_seed",
        "cs2rig_vfx_floor_z",
        "cs2rig_vfx_scale",
        "cs2rig_vfx_intensity",
        "cs2rig_vfx_shot_phase",
        "cs2rig_vfx_burst_count",
        "cs2rig_vfx_recoil_kick",
        "cs2rig_vfx_fire_mode",
        "cs2rig_vfx_fire_frame",
        "cs2rig_vfx_mode",
        "cs2rig_vfx_preset",
        "cs2rig_lightmap_strength",
        "cs2rig_lightmap_on",
        "cs2rig_lightmap_8k",
        "cs2rig_props_speed",
        "cs2rig_props_on",
        "cs2rig_wetness",
        "cs2rig_fog_blue",
        "cs2rig_fog_green",
        "cs2rig_fog_red",
        "cs2rig_fog_color",
        "cs2rig_fog_end",
        "cs2rig_fog_start",
        "cs2rig_fog_max_opacity",
        "cs2rig_fog_density",
        "cs2rig_fog_on",
        "cs2rig_interior_lights",
        "cs2rig_sky_strength",
        "cs2rig_sun_temperature",
        "cs2rig_sun_strength",
        "cs2rig_sun_elevation",
        "cs2rig_sun_azimuth",
        "cs2rig_live_preset",
        "cs2rig_patch_slot",
        "cs2rig_patch",
        "cs2rig_patches",
        "cs2rig_auto_rig",
        "cs2rig_pov_offset_z",
        "cs2rig_pov_offset_y",
        "cs2rig_pov_offset_x",
        "cs2rig_pov_fov",
        "cs2rig_pov_preset",
        "cs2rig_hdri_bg_color",
        "cs2rig_hdri_bg_blur",
        "cs2rig_hdri_bg_mode",
        "cs2rig_hdri_temperature",
        "cs2rig_hdri_rotation",
        "cs2rig_hdri_strength",
        "cs2rig_hdri",
        "cs2rig_studio_saved_name",
        "cs2rig_studio_saved",
        "cs2rig_studio_turntable_cw",
        "cs2rig_studio_turntable_mode",
        "cs2rig_studio_dof_fstop",
        "cs2rig_studio_dof",
        "cs2rig_studio_focal",
        "cs2rig_studio_framing",
        "cs2rig_studio_rim_scale",
        "cs2rig_studio_fill_scale",
        "cs2rig_studio_key_scale",
        "cs2rig_studio_rig_rotation",
        "cs2rig_studio_exposure",
        "cs2rig_studio_floor_roughness",
        "cs2rig_studio_backdrop_color",
        "cs2rig_studio_backdrop_mode",
        "cs2rig_studio_backdrop",
        "cs2rig_studio_preset",
        "cs2rig_preset_name",
        "cs2rig_preset",
        "cs2rig_gen_code",
        "cs2rig_c4_code",
        "cs2rig_cable_sag",
        "cs2rig_chicken_skin",
        "cs2rig_prop",
        "cs2rig_prop_category",
        "cs2rig_holster_slot",
        "cs2rig_holster_weapon",
        "cs2rig_nametag_text",
        "cs2rig_stattrak_kills",
        "cs2rig_slab_sticker",
        "cs2rig_charm_physics",
        "cs2rig_charm_pattern",
        "cs2rig_charm_scale",
        "cs2rig_charm_offset_z",
        "cs2rig_charm_offset_y",
        "cs2rig_charm_offset_x",
        "cs2rig_charm",
        "cs2rig_charms",
        "cs2rig_glove_seed",
        "cs2rig_glove_wear",
        "cs2rig_glove",
        "cs2rig_sticker_rotation",
        "cs2rig_sticker_scale",
        "cs2rig_sticker_offset_y",
        "cs2rig_sticker_offset_x",
        "cs2rig_sticker_wear",
        "cs2rig_sticker",
        "cs2rig_sticker_slot",
        "cs2rig_stickers",
        "cs2rig_seed",
        "cs2rig_wear",
        "cs2rig_skin",
        "cs2rig_blend_frames",
        "cs2rig_match_clips",
        "cs2rig_clip",
        "cs2rig_clips",
        "cs2rig_crop_radius",
        "cs2rig_map_spot",
        "cs2rig_map_probe",
        "cs2rig_map_sky",
        "cs2rig_map_link",
        "cs2rig_map",
        "cs2rig_weapon",
        "cs2rig_agent",
    ):
        delattr(wm, name)
    _patch_slot_cache.clear()
    _patch_slot_items.clear()
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
    session.reset()
    log_mod.close()
