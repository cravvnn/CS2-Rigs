"""Pure-black modal GPU Visual Asset Showcase & CS2 Loadout Browser.

Provides a unified, zero-grid `#000000` popout showcase across Loadout, Agents,
Weapons (+ Skins), Gloves, Stickers, and Charms using real CS2 econ icons
extracted lazily in the background from `pak01_dir.vpk`.

`core/assetbrowse.py` computes the data model, econ icon index, filtering,
layout, and hit testing; this module draws them with `gpu` and `blf`, drives
non-blocking icon extraction via `econ_icons.py`, and executes live Blender
scene actions (import, hold, holster, 1-click weapon swap, skins, gloves,
stickers, charms, presets, and `CS2L1:` shareable loadout codes).
"""

from __future__ import annotations

import atexit
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.props import StringProperty
from gpu_extras.batch import batch_for_shader

from . import (
    attachments,
    clip_browser,
    econ_icons,
    gloves,
    importer,
    loadouts,
    paint,
    props as props_rt,
    session,
    stickers,
    studio_browser,
)
from .core import assetbrowse as ab
from .core import attachments as attachments_core
from .core import catalog as catalog_mod
from .core import gloves as gloves_core
from .core import loadouts as loadouts_core
from .core import log as log_mod
from .core import skins as skins_core
from .core import vpk as vpk_mod

# Pure black, zero-grid preview canvas.
STAGE_BG: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 1.0)
_ICON_IMG_PROP = "cs2rig_asset_browser_icon"
_DOUBLE_CLICK_SEC = 0.38
_ICON_CACHE_MAX = 160
_PREFETCH_CARDS = 12
_TIMER_INTERVAL = 0.15

COLORS = dict(clip_browser.COLORS)
COLORS.update(
    {
        "stage": STAGE_BG,
        "card-bg": (0.05, 0.05, 0.06, 1.0),
        "card-hover": (0.11, 0.12, 0.15, 1.0),
        "card-sel": (0.13, 0.21, 0.36, 1.0),
        "tab-bg": (0.14, 0.14, 0.16, 1.0),
        "tab-hot": (0.21, 0.22, 0.26, 1.0),
        "tab-active": (0.21, 0.34, 0.58, 1.0),
        "btn": (0.20, 0.32, 0.54, 1.0),
        "btn-hot": (0.28, 0.44, 0.72, 1.0),
        "btn-sec": (0.20, 0.20, 0.22, 1.0),
        "btn-sec-hot": (0.28, 0.29, 0.33, 1.0),
        "btn-hold": (0.20, 0.46, 0.34, 1.0),
        "btn-hold-hot": (0.26, 0.58, 0.42, 1.0),
        "toggle-on": (0.23, 0.44, 0.72, 1.0),
        "toggle-off": (0.16, 0.16, 0.18, 1.0),
        "slider-bg": (0.11, 0.11, 0.13, 1.0),
        "slider-fill": (0.26, 0.46, 0.76, 1.0),
        "slot-held": (0.18, 0.36, 0.28, 1.0),
    }
)


def _baseline(r: ab.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


def _draw_icon_fitted(r: ab.Rect, texture, *, pad: float = 4.0) -> None:
    """Draw a GPU icon texture aspect-fitted inside `r` with alpha blending."""
    if r.w <= 0 or r.h <= 0 or texture is None:
        return
    avail_w = max(1.0, r.w - 2.0 * pad)
    avail_h = max(1.0, r.h - 2.0 * pad)
    tex_w = max(1.0, float(getattr(texture, "width", 1) or 1))
    tex_h = max(1.0, float(getattr(texture, "height", 1) or 1))
    aspect = tex_w / tex_h
    if avail_w / avail_h >= aspect:
        img_h = avail_h
        img_w = img_h * aspect
    else:
        img_w = avail_w
        img_h = img_w / aspect
    x0 = r.x + (r.w - img_w) * 0.5
    y0 = r.y + (r.h - img_h) * 0.5
    shader = gpu.shader.from_builtin("IMAGE")
    pos = [(x0, y0), (x0 + img_w, y0), (x0 + img_w, y0 + img_h), (x0, y0 + img_h)]
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": pos, "texCoord": uvs})
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_sampler("image", texture)
    batch.draw(shader)


# --------------------------------------------------------------------------- #
# Live Scene Introspection & Loadout Actions
# --------------------------------------------------------------------------- #


def _build_econ_icon_index(sess: session.Session) -> ab.EconIconIndex:
    """Build an EconIconIndex directly from the installed `pak01_dir.vpk`."""
    try:
        entries = vpk_mod.list_entries(
            sess.install.main_package,
            path_filter="panorama/images/econ/",
            extensions="vtex_c",
        )
        return ab.resolve_econ_icons(entries)
    except Exception:
        try:
            return ab.resolve_econ_icons(sess.entries())
        except Exception:
            return ab.EconIconIndex()


def _kit_label(sess: session.Session | None, kit_name: str) -> str:
    if not kit_name or sess is None:
        return kit_name
    kit = sess.kit_by_name(kit_name)
    return kit.label if kit is not None else kit_name


def _weapon_title(sess: session.Session | None, weapon_key: str) -> str:
    if not weapon_key:
        return ""
    if sess is not None:
        w = sess.weapon_by_key(weapon_key)
        if w is not None:
            return w.name or w.label
    return weapon_key.replace("_", " ").title()


def inspect_scene_loadout(
    context: bpy.types.Context,
    sess: session.Session | None,
    icon_index: ab.EconIconIndex,
) -> list[ab.LoadoutSlot]:
    """Read the active scene's Agent, Gloves, Held Weapon, Holstered Weapons, and Gear into 7 slots."""
    rig = importer.find_character_rig(context)
    is_agent = rig is not None and not importer.is_viewmodel_arms(rig)

    # 1. Agent slot
    if rig is not None:
        agent_key = str(rig.get(importer.AGENT_KEY_PROP, "") or "")
        if importer.is_viewmodel_arms(rig):
            agent_slot = ab.LoadoutSlot(
                slot_id="agent",
                label="AGENT / RIG",
                title="First-Person Arms",
                subtitle=rig.name,
                item_key="viewmodel_arms",
                accent_rgb=ab.CT_RGB,
                occupied=True,
            )
        else:
            agent_obj = sess.agent_by_key(agent_key) if (sess is not None and agent_key) else None
            title = (agent_obj.name if agent_obj and agent_obj.name else agent_key or rig.name)
            side = agent_obj.side if agent_obj is not None else ""
            faction = agent_obj.faction if agent_obj is not None else ""
            agent_slot = ab.LoadoutSlot(
                slot_id="agent",
                label="AGENT",
                title=title.split(" | ", 1)[0],
                subtitle=title.split(" | ", 1)[1] if " | " in title else (faction or rig.name),
                item_key=agent_key,
                icon_vtex=icon_index.agent_icon(agent_key, faction),
                accent_rgb=ab.CT_RGB if side == "CT" else (ab.T_RGB if side == "T" else ab.DEFAULT_ACCENT_RGB),
                occupied=True,
            )
    else:
        agent_slot = ab.LoadoutSlot(
            slot_id="agent",
            label="AGENT",
            title="No Agent Loaded",
            subtitle="Choose one in the Agents tab",
            accent_rgb=ab.CT_RGB,
        )

    # 2. Gloves slot
    worn_glove = gloves.worn_glove_settings(rig) if rig is not None else None
    if worn_glove is not None:
        gkit_name, gwear, gseed = worn_glove
        gkit = sess.kit_by_name(gkit_name) if sess is not None else None
        gitem = gloves_core.glove_item(gkit) if gkit is not None else ""
        gtitle = gkit.label if gkit is not None else gkit_name
        gfamily = ab.GLOVE_FAMILIES.get(gitem, "Gloves")
        glove_slot = ab.LoadoutSlot(
            slot_id="gloves",
            label="GLOVES",
            title=gtitle,
            subtitle=f"{gfamily} · Wear {gwear:.2f} · Seed {gseed}",
            item_key=gkit_name,
            icon_vtex=icon_index.glove_icon(gitem, gkit_name) if gitem else "",
            accent_rgb=ab.RARITY_RGB["extraordinary"],
            occupied=True,
        )
    else:
        glove_slot = ab.LoadoutSlot(
            slot_id="gloves",
            label="GLOVES",
            title="Default Gloves",
            subtitle="Choose a pair in the Gloves tab" if rig is not None else "Import an agent first",
            accent_rgb=(0.55, 0.57, 0.62),
        )

    # 3. Held weapon slot (or standalone weapon if no rig)
    held_root = importer.held_weapon_root(rig) if rig is not None else importer.find_standalone_weapon(context)
    if held_root is not None:
        wkey = importer.weapon_key(held_root)
        wtitle = _weapon_title(sess, wkey)
        skin = paint.worn_skin_settings(held_root)
        if skin is not None:
            fname, fwear, fseed = skin
            flabel = _kit_label(sess, fname)
            subtitle = f"{flabel} · Wear {fwear:.2f} · Seed {fseed}"
            ivtex = icon_index.skin_icon(wkey, fname) or icon_index.weapon_icon(wkey)
            fkit = sess.kit_by_name(fname) if sess is not None else None
            accent = ab.rarity_rgb(fkit.rarity if fkit is not None else "")
        else:
            subtitle = "Stock Finish · In Hands" if rig is not None else "Stock Finish · Standalone"
            ivtex = icon_index.weapon_icon(wkey)
            accent = ab.DEFAULT_ACCENT_RGB
        held_slot = ab.LoadoutSlot(
            slot_id="held",
            label="HELD WEAPON",
            title=wtitle,
            subtitle=subtitle,
            item_key=wkey,
            icon_vtex=ivtex,
            accent_rgb=accent,
            is_held=True,
            occupied=True,
        )
    else:
        held_slot = ab.LoadoutSlot(
            slot_id="held",
            label="HELD WEAPON",
            title="Unarmed",
            subtitle="Pick a weapon or click Hold on a holstered slot",
            is_held=True,
        )

    # 4-6. Holstered slots: primary (Back), pistol (Hip), knife (Belt)
    holster_by_slot: dict[str, bpy.types.Object] = {}
    if is_agent:
        for hroot in attachments.holstered_roots(rig):
            hslot = str(hroot.get(attachments.HOLSTER_SLOT_PROP, "primary"))
            holster_by_slot.setdefault(hslot, hroot)

    holster_meta = (
        ("holster_primary", "primary", "HOLSTERED PRIMARY", "Empty (Back)"),
        ("holster_pistol", "pistol", "HOLSTERED PISTOL", "Empty (Hip)"),
        ("holster_knife", "knife", "HOLSTERED KNIFE", "Empty (Belt)"),
    )
    holster_slots: list[ab.LoadoutSlot] = []
    for slot_id, hslot, label, empty_title in holster_meta:
        hroot = holster_by_slot.get(hslot)
        if hroot is not None:
            hkey = str(hroot.get(attachments.HOLSTER_KEY_PROP, "") or "")
            htitle = _weapon_title(sess, hkey)
            hskin = paint.worn_skin_settings(hroot)
            if hskin is not None:
                hfname, hfwear, _hfseed = hskin
                hsub = f"{_kit_label(sess, hfname)} · Wear {hfwear:.2f}"
                hvtex = icon_index.skin_icon(hkey, hfname) or icon_index.weapon_icon(hkey)
                hfkit = sess.kit_by_name(hfname) if sess is not None else None
                haccent = ab.rarity_rgb(hfkit.rarity if hfkit is not None else "")
            else:
                hsub = f"Holstered ({hslot.title()})"
                hvtex = icon_index.weapon_icon(hkey)
                haccent = ab.DEFAULT_ACCENT_RGB
            holster_slots.append(
                ab.LoadoutSlot(
                    slot_id=slot_id,
                    label=label,
                    title=htitle,
                    subtitle=hsub,
                    item_key=hkey,
                    icon_vtex=hvtex,
                    accent_rgb=haccent,
                    can_hold=True,
                    occupied=True,
                    holster_slot=hslot,
                    instance_id=str(hroot.get(importer.INSTANCE_PROP, "") or ""),
                )
            )
        else:
            holster_slots.append(
                ab.LoadoutSlot(
                    slot_id=slot_id,
                    label=label,
                    title=empty_title,
                    subtitle="Holster from Weapons tab",
                    holster_slot=hslot,
                )
            )

    # 7. Gear slot (Defuser / C4)
    has_defuser = False
    has_c4 = False
    for proot in props_rt.prop_roots():
        pkey = props_rt.prop_key(proot)
        if pkey == props_rt.DEFUSER_KEY:
            has_defuser = True
        elif pkey == "c4":
            has_c4 = True
    if held_root is not None and importer.weapon_key(held_root) == "c4":
        has_c4 = True
    if is_agent:
        for hroot in attachments.holstered_roots(rig):
            if str(hroot.get(attachments.HOLSTER_KEY_PROP, "")) == "c4":
                has_c4 = True

    agent_side = ""
    if is_agent and sess is not None:
        aobj = sess.agent_by_key(str(rig.get(importer.AGENT_KEY_PROP, "") or ""))
        agent_side = aobj.side if aobj is not None else ""

    if has_defuser and has_c4:
        gear_title = "Defuse Kit + C4"
        gear_sub = "Both equipped in scene"
        gear_vtex = icon_index.weapon_icon("c4")
        gear_occ = True
    elif has_defuser:
        gear_title = "Defuse Kit"
        gear_sub = "Equipped in scene · Click Hold for C4"
        gear_vtex = icon_index.weapon_icon("c4")
        gear_occ = True
    elif has_c4:
        gear_title = "C4 Explosive"
        gear_sub = "Equipped in scene"
        gear_vtex = icon_index.weapon_icon("c4")
        gear_occ = True
    else:
        gear_title = "Defuse Kit / C4"
        gear_sub = "Click Hold to equip C4 (T) or Defuser (CT)"
        gear_vtex = icon_index.weapon_icon("c4")
        gear_occ = False

    gear_slot = ab.LoadoutSlot(
        slot_id="gear",
        label="GEAR (DEFUSER / C4)",
        title=gear_title,
        subtitle=gear_sub,
        item_key="defuser" if agent_side == "CT" else "c4",
        icon_vtex=gear_vtex,
        accent_rgb=ab.CT_RGB if agent_side == "CT" else ab.T_RGB,
        can_hold=True,
        occupied=gear_occ,
    )

    return [agent_slot, glove_slot, held_slot, *holster_slots, gear_slot]


def swap_held_weapon(
    context: bpy.types.Context,
    slot: str,
    *,
    instance_id: str = "",
    sess: session.Session | None = None,
) -> str:
    """1-click swap: bring a holstered weapon into the agent's hands and auto-holster the previously held weapon.

    Preserves every skin, sticker, charm, StatTrak counter, and name tag on BOTH weapons!
    Returns a human-readable summary string.
    """
    agent = importer.find_agent_armature(context)
    if agent is None:
        raise RuntimeError("Import a third-person agent first to swap held and holstered weapons.")
    active_sess = sess if sess is not None else session.get()

    # Match strictly among this agent's own holstered weapons before deduplicating Shift+D IDs.
    roots = attachments.holstered_roots(agent)
    target_root = None
    if instance_id:
        target_root = next(
            (r for r in roots if str(r.get(importer.INSTANCE_PROP, "")) == instance_id),
            None,
        )
    if target_root is None:
        target_root = next(
            (r for r in roots if str(r.get(attachments.HOLSTER_SLOT_PROP, "")) == slot),
            None,
        )
    if target_root is None:
        raise RuntimeError(f"No holstered weapon found in the '{slot}' slot.")

    # Deduplicate Shift+D instance IDs on the agent and its holstered children so the original agent is untouched.
    attachments.ensure_agent_holster_ownership(agent)

    promote_key = str(target_root.get(attachments.HOLSTER_KEY_PROP, "") or "")
    promote_weapon = active_sess.weapon_by_key(promote_key)
    if promote_weapon is None:
        raise RuntimeError(f"Weapon '{promote_key}' is not in the installed game catalogue.")

    # 1. Capture full customization of the holstered weapon before removing it.
    (
        p_finish,
        p_wear,
        p_seed,
        p_stickers,
        p_charm,
        p_stattrak,
        p_nametag,
    ) = loadouts._capture_weapon_details(active_sess, target_root)

    # 2. Auto-holster the currently held weapon (preserving all its finishes/stickers/attachments!).
    prev_held = importer.held_weapon_root(agent)
    prev_label = ""
    if prev_held is not None:
        prev_key = importer.weapon_key(prev_held)
        prev_weapon = active_sess.weapon_by_key(prev_key)
        prev_slot = ab.natural_holster_slot(prev_key, prev_weapon.kind if prev_weapon is not None else "")
        prev_label = (prev_weapon.name or prev_weapon.label) if prev_weapon is not None else prev_key
        attachments.holster_existing_weapon(active_sess, context, agent, prev_held, prev_slot)

    # 3. Remove the holstered copy of the promoted weapon, then attach it to the agent's hands.
    attachments.remove_holstered_instance(agent, target_root)
    new_root = importer.attach_weapon(context, active_sess, agent, promote_weapon)

    # 4. Re-apply finish, stickers, charm, StatTrak, and name tag onto the newly held weapon.
    warnings: list[str] = []
    if p_finish:
        kit = active_sess.kit_by_name(p_finish)
        if kit is not None:
            paint.apply_skin(context, active_sess, new_root, kit, p_wear, p_seed)

    sticker_batch: list[stickers.AppliedSticker] = []
    for s_idx, s_row in enumerate(p_stickers):
        if s_row is None:
            continue
        skit = active_sess.sticker_by_name(s_row.kit)
        if skit is None:
            continue
        sticker_batch.append(
            stickers.AppliedSticker(
                slot=s_idx,
                material=skit.material,
                kit_name=skit.name,
                label=skit.label,
                wear=s_row.wear,
                offset=s_row.offset,
                scale=s_row.scale,
                rotation_deg=s_row.rotation,
            )
        )
    if sticker_batch:
        stickers.apply_stickers_batch(active_sess, new_root, sticker_batch, replace_all=True)

    loadouts._apply_weapon_attachments_from(
        active_sess,
        context,
        new_root,
        p_charm,
        p_stattrak,
        p_nametag,
        warnings,
    )
    importer._make_active(context, agent)
    context.view_layer.update()

    promote_name = promote_weapon.name or promote_weapon.label
    if prev_label:
        return f"Now holding {promote_name} (holstered {prev_label})"
    return f"Now holding {promote_name}"


def copy_loadout_share_code(
    context: bpy.types.Context,
    *,
    name: str = "",
    sess: session.Session | None = None,
) -> str:
    """Capture the active scene's full loadout, encode as `CS2L1:...`, and copy to clipboard."""
    active_sess = sess if sess is not None else session.get()
    preset_name = name.strip() if name.strip() else _auto_preset_name(context, active_sess)
    preset = loadouts.capture_preset(context, active_sess, preset_name)
    code = loadouts_core.encode_share_code(preset)
    wm = getattr(context, "window_manager", None)
    if wm is not None:
        wm.clipboard = code
    return code


def paste_loadout_share_code(
    context: bpy.types.Context,
    text: str | None = None,
    *,
    sess: session.Session | None = None,
) -> loadouts.AppliedLoadout:
    """Apply a `CS2L1:...` share code (or `!gen`/`G2:`/inspect link) from `text` or clipboard."""
    active_sess = sess if sess is not None else session.get()
    raw = text
    if raw is None:
        wm = getattr(context, "window_manager", None)
        raw = str(getattr(wm, "clipboard", "") or "")
    raw = raw.strip()
    if not raw:
        raise loadouts_core.LoadoutError("Clipboard is empty. Copy a CS2L1: loadout code or !gen link first.")
    if loadouts_core.is_share_code(raw):
        preset = loadouts_core.decode_share_code(raw)
        return loadouts.apply_preset(context, active_sess, preset)
    return loadouts.apply_code(context, active_sess, raw)


def _auto_preset_name(context: bpy.types.Context, sess: session.Session | None) -> str:
    rig = importer.find_character_rig(context)
    target = importer.find_weapon_target(context)
    parts: list[str] = []
    if rig is not None and not importer.is_viewmodel_arms(rig):
        akey = str(rig.get(importer.AGENT_KEY_PROP, "") or "")
        aobj = sess.agent_by_key(akey) if (sess is not None and akey) else None
        if aobj is not None and aobj.name:
            parts.append(aobj.name.split(" | ", 1)[0].strip())
        elif akey:
            parts.append(akey.rsplit("/", 1)[-1])
    wkey = importer.weapon_key(target) if target is not None else ""
    if wkey:
        parts.append(_weapon_title(sess, wkey))
    base = " - ".join(parts) if parts else "CS2 Loadout"
    return base[: loadouts_core.PRESET_NAME_LIMIT]


def _equip_gear_slot(context: bpy.types.Context, sess: session.Session) -> str:
    """Equip CT Defuse Kit (in-hand if CT agent exists) or hold C4 Explosive."""
    agent = importer.find_agent_armature(context)
    side = ""
    if agent is not None:
        aobj = sess.agent_by_key(str(agent.get(importer.AGENT_KEY_PROP, "") or ""))
        side = aobj.side if aobj is not None else ""
    if side == "CT":
        avail = props_rt.available_props(sess)
        defuser_prop = next((p for p in avail if p.key == props_rt.DEFUSER_KEY), None)
        if defuser_prop is not None:
            root = props_rt.import_prop(context, sess, defuser_prop)
            if agent is not None and hasattr(props_rt, "attach_defuser_to_agent"):
                try:
                    props_rt.attach_defuser_to_agent(context, sess, root, agent)
                except Exception:
                    pass
            return "Equipped Defuse Kit"
    c4_weapon = sess.weapon_by_key("c4")
    if c4_weapon is not None:
        rig = importer.find_character_rig(context)
        if rig is not None:
            importer.attach_weapon(context, sess, rig, c4_weapon)
            return "Agent is now holding C4 Explosive"
        importer.import_weapon(context, sess, c4_weapon)
        return "Imported C4 Explosive"
    raise RuntimeError("Neither Defuse Kit nor C4 was found in the installed game.")


# --------------------------------------------------------------------------- #
# Browser State
# --------------------------------------------------------------------------- #


@dataclass
class AssetBrowser:
    """State of the open Visual Asset Showcase & CS2 Loadout Browser."""

    icon_index: ab.EconIconIndex
    agent_items: list[ab.AssetItem]
    weapon_items: list[ab.AssetItem]
    skin_items: list[ab.AssetItem]
    glove_items: list[ab.AssetItem]
    sticker_items: list[ab.AssetItem]
    charm_items: list[ab.AssetItem]
    icon_dir: Path | None = None
    worker: econ_icons.EconIconWorker | None = None
    sess: session.Session | None = None
    tab: str = ab.TAB_LOADOUT
    category: str = ab.ALL_CATEGORY
    loadout_mode: str = "active"  # "active" | "presets"
    skins_mode: bool = False
    weapon_filter_only: bool = False
    active_weapon_key: str = ""
    query: str = ""
    wear: float = 0.08
    seed: int = 0
    rail_scroll: float = 0.0
    grid_scroll: float = 0.0
    hover: tuple[str, int] = ("outside", -1)
    dragging: tuple[str, float] | None = None  # ("rail"|"grid"|"wear"|"seed", grab)
    focus: int = 0
    shown: ab.AssetItem | None = None
    selected_slot: int = -1
    loadout_slots: list[ab.LoadoutSlot] = field(default_factory=ab.default_loadout_slots)
    preset_items: list[ab.AssetItem] = field(default_factory=list)
    message: str = ""
    _last_click_time: float = 0.0
    _last_click_key: tuple[str, int] = ("", -1)
    _icon_images: OrderedDict[str, bpy.types.Image | None] = field(default_factory=OrderedDict)
    _icon_textures: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.tab not in ab.TABS:
            self.tab = ab.TAB_LOADOUT
        self.categories: list[ab.CategoryNode] = []
        self.counts: dict[str, int] = {}
        self.visible: list[ab.AssetItem] = []
        self.refresh_presets()
        self.switch_tab(self.tab, reset_query=False)

    def refresh_scene_state(self, context: bpy.types.Context) -> None:
        """Sync active Loadout Board slots and active weapon key from the live Blender scene."""
        self.loadout_slots = inspect_scene_loadout(context, self.sess, self.icon_index)
        target = importer.find_weapon_target(context)
        self.active_weapon_key = importer.weapon_key(target) if target is not None else ""
        self.refresh_presets()
        if self.tab == ab.TAB_LOADOUT and self.loadout_mode == "presets":
            self.refilter()

    def refresh_presets(self) -> None:
        """Reload saved presets into showcase cards for the Loadout > Saved Presets view."""
        store = loadouts.preset_store()
        presets = store.load()
        cards: list[ab.AssetItem] = []
        for pname in sorted(presets, key=str.casefold):
            pr = presets[pname]
            ivtex = ""
            if pr.weapon and pr.finish:
                ivtex = self.icon_index.skin_icon(pr.weapon, pr.finish)
            if not ivtex and pr.weapon:
                ivtex = self.icon_index.weapon_icon(pr.weapon)
            if not ivtex and pr.agent:
                ivtex = self.icon_index.agent_icon(pr.agent)
            parts = []
            if pr.agent:
                parts.append(pr.agent.rsplit("/", 1)[-1])
            if pr.weapon:
                parts.append(_weapon_title(self.sess, pr.weapon))
            if pr.finish:
                parts.append(_kit_label(self.sess, pr.finish))
            if pr.holstered:
                parts.append(f"+{len(pr.holstered)} holstered")
            cards.append(
                ab.AssetItem(
                    tab=ab.TAB_LOADOUT,
                    key=pname,
                    title=pname,
                    subtitle=" · ".join(parts) if parts else "Saved Loadout",
                    category="presets",
                    icon_vtex=ivtex,
                    accent_rgb=ab.T_RGB,
                    payload={"kind": "preset", "preset_name": pname},
                )
            )
        self.preset_items = cards

    def _source_items_for_tab(self) -> list[ab.AssetItem]:
        if self.tab == ab.TAB_LOADOUT:
            return self.preset_items
        if self.tab == ab.TAB_AGENTS:
            return self.agent_items
        if self.tab == ab.TAB_WEAPONS:
            return self.skin_items if self.skins_mode else self.weapon_items
        if self.tab == ab.TAB_GLOVES:
            return self.glove_items
        if self.tab == ab.TAB_STICKERS:
            return self.sticker_items
        if self.tab == ab.TAB_CHARMS:
            return self.charm_items
        return []

    def switch_tab(self, tab: str, *, reset_query: bool = False) -> None:
        if tab not in ab.TABS:
            return
        self.tab = tab
        if reset_query:
            self.query = ""
        self.rail_scroll = 0.0
        self.grid_scroll = 0.0
        self.focus = 0
        self.selected_slot = -1
        self.seed = max(0, min(int(self.seed), self.seed_max()))
        source = self._source_items_for_tab()
        self.categories = ab.build_categories(tab, source)
        if tab == ab.TAB_LOADOUT:
            self.category = self.loadout_mode
        else:
            self.category = ab.ALL_CATEGORY
        self.refilter()
        if tab == ab.TAB_LOADOUT and self.loadout_mode == "active":
            self.shown = None
            if self.loadout_slots:
                self.selected_slot = 2 if len(self.loadout_slots) > 2 else 0
        elif self.visible:
            self.shown = self.visible[0]
        else:
            self.shown = None

    def refilter(self) -> None:
        source = self._source_items_for_tab()
        wfilt = (
            self.active_weapon_key
            if (self.tab == ab.TAB_WEAPONS and self.skins_mode and self.weapon_filter_only and self.active_weapon_key)
            else ""
        )
        if self.tab == ab.TAB_LOADOUT:
            self.categories = ab.build_categories(ab.TAB_LOADOUT)
            self.counts = {
                "active": sum(1 for s in self.loadout_slots if s.occupied),
                "presets": len(self.preset_items),
            }
            self.visible = ab.filter_items(self.preset_items, query=self.query)
        else:
            self.categories = ab.build_categories(self.tab, source)
            self.counts = ab.category_counts(source, self.categories, query=self.query, weapon_filter=wfilt)
            self.visible = ab.filter_items(source, category=self.category, query=self.query, weapon_filter=wfilt)
        if not self.visible:
            self.focus = -1
            if not (self.tab == ab.TAB_LOADOUT and self.loadout_mode == "active"):
                self.shown = None
        else:
            self.focus = max(0, min(self.focus, len(self.visible) - 1))
            if self.shown is None or (self.shown not in self.visible and not (self.tab == ab.TAB_LOADOUT and self.loadout_mode == "active")):
                self.shown = self.visible[self.focus]

    def seed_max(self) -> int:
        return attachments_core.CHARM_PATTERN_MAX if self.tab == ab.TAB_CHARMS else loadouts_core.SEED_MAX

    def show_sliders(self) -> bool:
        if self.shown is None:
            return False
        kind = self.shown.payload.get("kind", "")
        return kind in ("skin", "glove", "sticker", "charm")

    def primary_label(self) -> str:
        if self.tab == ab.TAB_LOADOUT and self.loadout_mode == "active":
            if 0 <= self.selected_slot < len(self.loadout_slots):
                sl = self.loadout_slots[self.selected_slot]
                if sl.can_hold and sl.holster_slot:
                    return "Hold Weapon"
                if sl.slot_id == "gear":
                    return "Equip Gear"
            return "Copy Share Code"
        if self.shown is None:
            return "Apply"
        if self.tab == ab.TAB_AGENTS:
            return "Import Agent"
        if self.tab == ab.TAB_WEAPONS:
            return "Apply Skin" if self.shown.payload.get("kind") == "skin" else "Hold Weapon"
        if self.tab == ab.TAB_GLOVES:
            return "Put On Gloves"
        if self.tab == ab.TAB_STICKERS:
            return "Apply Sticker"
        if self.tab == ab.TAB_CHARMS:
            return "Attach Charm"
        if self.tab == ab.TAB_LOADOUT:
            return "Load Preset"
        return "Apply"

    def secondary_label(self) -> str:
        if self.tab == ab.TAB_LOADOUT and self.loadout_mode == "active":
            return "Paste Code"
        if self.shown is None:
            return ""
        if self.tab == ab.TAB_WEAPONS:
            return "Remove Skin" if self.shown.payload.get("kind") == "skin" else "Holster Weapon"
        if self.tab == ab.TAB_GLOVES:
            return "Stock Gloves"
        if self.tab == ab.TAB_STICKERS:
            return "Clear Stickers"
        if self.tab == ab.TAB_CHARMS:
            return "Remove Charm"
        if self.tab == ab.TAB_LOADOUT:
            return "Delete Preset"
        return ""

    def icon_texture(self, vtex_path: str, *, priority: bool = True):
        """Return a cached GPU texture for `vtex_path`, or queue lazy batched PNG extraction."""
        if not vtex_path:
            return None
        key = ab.econ_icon_key(vtex_path)
        if not key:
            return None
        if key in self._icon_textures:
            self._icon_images.move_to_end(key)
            return self._icon_textures[key]
        if self.icon_dir is None:
            return None

        png_path = econ_icons.icon_path(self.icon_dir, vtex_path)
        if png_path is None or not (png_path.is_file() and png_path.stat().st_size > 0):
            if self.worker is not None:
                self.worker.request(vtex_path, priority=priority)
            return None

        while len(self._icon_images) >= _ICON_CACHE_MAX:
            oldest_key = next(iter(self._icon_images))
            self._drop_icon_image(oldest_key)

        try:
            img = bpy.data.images.load(str(png_path), check_existing=False)
            img[_ICON_IMG_PROP] = True
            tex = gpu.texture.from_image(img)
            self._icon_images[key] = img
            self._icon_textures[key] = tex
            return tex
        except (RuntimeError, OSError):
            return None

    def _drop_icon_image(self, key: str) -> None:
        self._icon_textures.pop(key, None)
        img = self._icon_images.pop(key, None)
        if img is not None:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass

    def cleanup_icons(self) -> None:
        """Stop background icon extraction and free every temporary icon image (0 orphans)."""
        if self.worker is not None:
            self.worker.cancel()
            self.worker = None
        for key in list(self._icon_images.keys()):
            self._drop_icon_image(key)
        self._icon_textures.clear()
        self._icon_images.clear()
        for img in [i for i in bpy.data.images if i.get(_ICON_IMG_PROP)]:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass


# --------------------------------------------------------------------------- #
# Pure-Black GPU Drawing
# --------------------------------------------------------------------------- #


def draw_browser(
    p: clip_browser.Painter,
    b: AssetBrowser,
    width: float,
    height: float,
    scale: float,
    now: float,
    covered: tuple[float, float, float, float] = (0, 0, 0, 0),
) -> ab.AssetLayout:
    """Draw the unified Visual Asset Showcase & CS2 Loadout Browser into `(width, height)`."""
    lay = ab.compute_layout(width, height, scale, covered)
    s = lay.scale
    p.rect(ab.Rect(0, 0, width, height), COLORS["shade"])
    p.rect(
        ab.Rect(lay.panel.x - 2 * s, lay.panel.y - 4 * s, lay.panel.w + 4 * s, lay.panel.h + 4 * s),
        (0.0, 0.0, 0.0, 0.45),
        10 * s,
    )
    p.rect(lay.panel, COLORS["panel"], 8 * s)

    _draw_header(p, b, lay, now)
    _draw_rail(p, b, lay)
    _draw_center(p, b, lay)
    _draw_inspector(p, b, lay)
    _draw_footer(p, b, lay)

    p.flush()
    gpu.state.blend_set("NONE")
    return lay


def _draw_header(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout, now: float) -> None:
    s, h = lay.scale, lay.header
    p.rect(h, COLORS["header"], 8 * s)
    p.rect(ab.Rect(h.x, h.y, h.w, h.h / 2), COLORS["header"])
    p.rect(ab.Rect(h.x, h.y, h.w, max(1, round(s))), COLORS["rule"])

    # 6 tab pills.
    for idx, (tid, trect) in enumerate(lay.tab_rects):
        active = tid == b.tab
        hot = b.hover == ("tab", idx)
        bg = COLORS["tab-active"] if active else (COLORS["tab-hot"] if hot else COLORS["tab-bg"])
        p.rect(trect, bg, 5 * s)
        lbl = ab.TAB_LABELS.get(tid, tid.title())
        fitted = p.fit(lbl, lay.text, max(12.0, trect.w - 8 * s))
        tw = p.width(fitted, lay.text)
        p.text(
            trect.x + (trect.w - tw) * 0.5,
            _baseline(trect, lay.text),
            fitted,
            lay.text,
            COLORS["text"] if active or hot else COLORS["dim"],
        )

    # Search box inside top header bar.
    sr = lay.search
    p.rect(sr, COLORS["rule"], 5 * s)
    p.rect(sr.inset(max(1, round(s))), COLORS["field"], 4 * s)
    cx, cy = sr.x + 12 * s, sr.y + sr.h / 2 + 1 * s
    p.ring(cx, cy, 4.0 * s, 1.3 * s, COLORS["dim"])
    p.segment((cx + 3.0 * s, cy - 3.0 * s), (cx + 6.0 * s, cy - 6.0 * s), 1.5 * s, COLORS["dim"])
    sx = sr.x + 24 * s
    room = max(10.0, sr.right - 8 * s - sx)
    if b.query:
        shown = p.fit(b.query, lay.small, room)
        p.text(sx, _baseline(sr, lay.small), shown, lay.small, COLORS["text"])
        sx += p.width(shown, lay.small) + 1 * s
    else:
        placeholder = f"Search {ab.TAB_LABELS.get(b.tab, 'assets').lower()}..."
        p.text(sx, _baseline(sr, lay.small), p.fit(placeholder, lay.small, room), lay.small, COLORS["faint"])
    if now % 1.0 < 0.6:
        p.rect(ab.Rect(sx, sr.y + 5 * s, max(1, round(1.2 * s)), sr.h - 10 * s), COLORS["ct"])

    # Close button.
    hot = b.hover[0] == "close"
    c = lay.close
    if hot:
        p.rect(c.inset(5 * s), COLORS["hover"], 4 * s)
    arm = 5 * s
    colour = COLORS["text"] if hot else COLORS["dim"]
    ccx, ccy = c.x + c.w / 2, c.y + c.h / 2
    p.segment((ccx - arm, ccy - arm), (ccx + arm, ccy + arm), 1.6 * s, colour)
    p.segment((ccx - arm, ccy + arm), (ccx + arm, ccy - arm), 1.6 * s, colour)


def _draw_rail(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, view = lay.scale, lay.rail
    p.rect(view, COLORS["pane"], 6 * s)
    with p.clipped(view):
        for idx, node in enumerate(b.categories):
            r = ab.rail_row_rect(view, lay.row, b.rail_scroll, idx)
            if r.top < view.y or r.y > view.top:
                continue
            active = node.key == b.category
            if active:
                p.rect(r.inset(2 * s, 1 * s), COLORS["selected"], 4 * s)
                p.rect(ab.Rect(r.x + 2 * s, r.y + 4 * s, 3 * s, r.h - 8 * s), COLORS["ct"], 1.5 * s)
            elif b.hover == ("rail", idx):
                p.rect(r.inset(2 * s, 1 * s), COLORS["hover"], 4 * s)
            count = b.counts.get(node.key, 0)
            num = f"{count:,}"
            num_w = p.width(num, lay.small)
            p.text(
                r.right - 10 * s - num_w,
                _baseline(r, lay.small),
                num,
                lay.small,
                COLORS["dim"] if count else COLORS["faint"],
            )
            tx = r.x + 12 * s
            room = max(12.0, r.right - 14 * s - num_w - tx)
            p.text(
                tx,
                _baseline(r, lay.text),
                p.fit(node.label, lay.text, room),
                lay.text,
                COLORS["text"] if active or count else COLORS["dim"],
            )
    _draw_scrollbar(p, b, lay, "rail", view, len(b.categories) * lay.row, b.rail_scroll)


def _draw_scrollbar(
    p: clip_browser.Painter,
    b: AssetBrowser,
    lay: ab.AssetLayout,
    name: str,
    view: ab.Rect,
    total_h: float,
    scroll: float,
) -> None:
    bar = ab.thumb(view, total_h, scroll, lay.scale)
    if bar is None:
        return
    s = lay.scale
    hot = b.hover[0] == f"{name}_bar" or (b.dragging is not None and b.dragging[0] == name)
    w = (6 if hot else 4) * s
    p.rect(ab.Rect(view.right - w - 1 * s, bar.y, w, bar.h), COLORS["bar-hot" if hot else "bar"], w / 2)


def _draw_button(
    p: clip_browser.Painter,
    r: ab.Rect,
    label: str,
    lay: ab.AssetLayout,
    *,
    bg,
    text_color=None,
    size: float | None = None,
) -> None:
    s = lay.scale
    sz = lay.small if size is None else size
    p.rect(r, bg, 4 * s)
    fitted = p.fit(label, sz, max(10.0, r.w - 8 * s))
    tw = p.width(fitted, sz)
    p.text(r.x + (r.w - tw) * 0.5, _baseline(r, sz), fitted, sz, text_color or COLORS["text"])


def _draw_center(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s = lay.scale

    # Center toolbar.
    if b.tab == ab.TAB_LOADOUT:
        _draw_button(
            p,
            lay.copy_code_btn,
            "Copy Code (CS2L1)",
            lay,
            bg=COLORS["btn-hot"] if b.hover[0] == "copy_code" else COLORS["btn"],
        )
        _draw_button(
            p,
            lay.paste_code_btn,
            "Paste Code",
            lay,
            bg=COLORS["btn-sec-hot"] if b.hover[0] == "paste_code" else COLORS["btn-sec"],
        )
        _draw_button(
            p,
            lay.save_preset_btn,
            "Save Preset",
            lay,
            bg=COLORS["btn-sec-hot"] if b.hover[0] == "save_preset" else COLORS["btn-sec"],
        )
        _draw_button(
            p,
            lay.load_preset_btn,
            "Load Preset" if b.loadout_mode == "presets" else "Presets",
            lay,
            bg=COLORS["btn-sec-hot"] if b.hover[0] == "load_preset" else COLORS["btn-sec"],
        )
    elif b.tab == ab.TAB_WEAPONS:
        sk_bg = (
            COLORS["toggle-on"]
            if b.skins_mode
            else (COLORS["hover"] if b.hover[0] == "skins_toggle" else COLORS["toggle-off"])
        )
        _draw_button(
            p,
            lay.skins_toggle,
            "Skins: ON" if b.skins_mode else "Skins: OFF",
            lay,
            bg=sk_bg,
        )
        if b.skins_mode and b.active_weapon_key:
            wf_bg = (
                COLORS["toggle-on"]
                if b.weapon_filter_only
                else (COLORS["hover"] if b.hover[0] == "weapon_filter_toggle" else COLORS["toggle-off"])
            )
            wlabel = _weapon_title(b.sess, b.active_weapon_key)
            _draw_button(
                p,
                lay.weapon_filter_toggle,
                f"Active: {wlabel}" if b.weapon_filter_only else f"Filter: {wlabel}",
                lay,
                bg=wf_bg,
            )
        count_txt = f"{len(b.visible):,} {'skins' if b.skins_mode else 'weapons'}"
        cw = p.width(count_txt, lay.small)
        p.text(lay.toolbar.right - cw - 4 * s, _baseline(lay.toolbar, lay.small), count_txt, lay.small, COLORS["dim"])
    else:
        tab_lbl = ab.TAB_LABELS.get(b.tab, b.tab.title())
        summary = f"{tab_lbl} · {len(b.visible):,} shown"
        p.text(lay.toolbar.x + 2 * s, _baseline(lay.toolbar, lay.small), summary, lay.small, COLORS["dim"])

    # Center content: either Loadout Inventory Board or Scrollable Icon Grid.
    if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
        _draw_loadout_board(p, b, lay)
    else:
        _draw_icon_grid(p, b, lay)


def _draw_loadout_board(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, view = lay.scale, lay.grid
    p.rect(view, COLORS["pane"], 6 * s)
    rects = ab.loadout_slot_rects(lay, b.loadout_slots, b.grid_scroll)
    icon_draws: list[tuple[ab.Rect, Any]] = []

    with p.clipped(view):
        for idx, (slot, (card, hold_btn)) in enumerate(zip(b.loadout_slots, rects)):
            if card.top < view.y or card.y > view.top:
                continue
            selected = idx == b.selected_slot
            hovered = b.hover == ("slot", idx)
            bg = COLORS["card-sel"] if selected else (COLORS["card-hover"] if hovered else COLORS["card-bg"])
            p.rect(card, bg, 6 * s)
            # Crisp rarity/side accent bar along the left edge.
            p.rect(ab.Rect(card.x, card.y + 6 * s, 3.5 * s, card.h - 12 * s), (*slot.accent_rgb, 1.0), 1.5 * s)

            # Pure-black icon box on the left side of the slot card.
            icon_s = card.h - 14 * s
            icon_box = ab.Rect(card.x + 10 * s, card.y + 7 * s, icon_s * 1.25, icon_s)
            p.rect(icon_box, STAGE_BG, 4 * s)
            tex = b.icon_texture(slot.icon_vtex, priority=True) if slot.icon_vtex else None
            if tex is not None:
                icon_draws.append((icon_box, tex))

            tx = icon_box.right + 10 * s
            right_limit = (hold_btn.x - 8 * s) if hold_btn.w > 0 else (card.right - 10 * s)
            room = max(20.0, right_limit - tx)

            # Slot header label + HELD badge if applicable.
            p.text(tx, card.top - 18 * s, p.fit(slot.label, lay.small, room), lay.small, (*slot.accent_rgb, 1.0))
            if slot.is_held and slot.occupied:
                badge = "IN HANDS"
                bw = p.width(badge, lay.small) + 10 * s
                br = ab.Rect(card.right - bw - 8 * s, card.top - 22 * s, bw, 16 * s)
                p.rect(br, COLORS["slot-held"], 4 * s)
                p.text(br.x + 5 * s, _baseline(br, lay.small), badge, lay.small, COLORS["text"])

            # Main title & subtitle.
            p.text(tx, card.top - 42 * s, p.fit(slot.title, lay.title, room), lay.title, COLORS["text"] if slot.occupied else COLORS["dim"])
            if slot.subtitle:
                p.text(tx, card.top - 62 * s, p.fit(slot.subtitle, lay.small, room), lay.small, COLORS["dim"])

            # 1-click Hold button on holstered weapons & gear.
            if hold_btn.w > 0:
                hot_btn = b.hover == ("slot_hold", idx)
                btn_lbl = "Hold" if slot.holster_slot else ("Equip" if not slot.occupied else "Hold C4")
                _draw_button(
                    p,
                    hold_btn,
                    btn_lbl,
                    lay,
                    bg=COLORS["btn-hold-hot"] if hot_btn else COLORS["btn-hold"],
                )

        if icon_draws:
            p.flush()
            for box, tex in icon_draws:
                _draw_icon_fitted(box, tex, pad=3.0 * s)

    total_h = ab.loadout_total_height(lay, len(b.loadout_slots))
    _draw_scrollbar(p, b, lay, "grid", view, total_h, b.grid_scroll)


def _draw_icon_grid(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, view = lay.scale, lay.grid
    p.rect(view, COLORS["pane"], 6 * s)
    count = len(b.visible)
    total_h = ab.grid_total_height(lay, count)
    icon_draws: list[tuple[ab.Rect, Any]] = []

    with p.clipped(view):
        if count == 0:
            msg = f"No items match '{b.query}'" if b.query else "No items in this category"
            p.text(view.x + 14 * s, view.top - 30 * s, p.fit(msg, lay.text, view.w - 28 * s), lay.text, COLORS["dim"])
        else:
            cols = max(1, lay.grid_cols)
            step_y = lay.card_h + lay.card_gap
            first_row = max(0, int(b.grid_scroll // max(1.0, step_y)))
            last_row = int((b.grid_scroll + view.h) // max(1.0, step_y)) + 1
            start_idx = first_row * cols
            end_idx = min(count, (last_row + 1) * cols)

            for idx in range(start_idx, end_idx):
                card = ab.grid_card_rect(lay, idx, b.grid_scroll)
                if card.top < view.y or card.y > view.top:
                    continue
                item = b.visible[idx]
                selected = idx == b.focus
                hovered = b.hover == ("card", idx)
                bg = COLORS["card-sel"] if selected else (COLORS["card-hover"] if hovered else COLORS["card-bg"])
                p.rect(card, bg, 5 * s)

                # Pure-black (#000000) icon stage inside the card.
                label_h = round(34 * s)
                stage_r = ab.Rect(card.x + 4 * s, card.y + label_h, card.w - 8 * s, max(1.0, card.h - label_h - 4 * s))
                p.rect(stage_r, STAGE_BG, 4 * s)

                # Bottom rarity/side accent bar.
                p.rect(ab.Rect(card.x + 4 * s, card.y + label_h - 2 * s, card.w - 8 * s, 2.2 * s), (*item.accent_rgb, 1.0))

                tex = b.icon_texture(item.icon_vtex, priority=True) if item.icon_vtex else None
                if tex is not None:
                    icon_draws.append((stage_r, tex))
                else:
                    # Subtle monogram placeholder while background batch extracts the real CS2 icon.
                    initials = "".join(w[:1] for w in item.title.split()[:2]).upper() or "?"
                    iw = p.width(initials, lay.title)
                    p.text(
                        stage_r.x + (stage_r.w - iw) * 0.5,
                        _baseline(stage_r, lay.title),
                        initials,
                        lay.title,
                        COLORS["faint"],
                    )

                # Card title + subtitle.
                p.text(
                    card.x + 6 * s,
                    card.y + 18 * s,
                    p.fit(item.title, lay.small, card.w - 12 * s),
                    lay.small,
                    COLORS["text"],
                )
                if item.subtitle:
                    p.text(
                        card.x + 6 * s,
                        card.y + 5 * s,
                        p.fit(item.subtitle, round(lay.small * 0.9), card.w - 12 * s),
                        round(lay.small * 0.9),
                        COLORS["dim"],
                    )

            # Low-priority prefetch for the next row just below the fold.
            if b.worker is not None:
                pf_end = min(count, end_idx + _PREFETCH_CARDS)
                for idx in range(end_idx, pf_end):
                    vtex = b.visible[idx].icon_vtex
                    if vtex:
                        b.worker.request(vtex, priority=False)

        if icon_draws:
            p.flush()
            for box, tex in icon_draws:
                _draw_icon_fitted(box, tex, pad=4.0 * s)

    _draw_scrollbar(p, b, lay, "grid", view, total_h, b.grid_scroll)


def _draw_slider(
    p: clip_browser.Painter,
    r: ab.Rect,
    label: str,
    value_text: str,
    fraction: float,
    lay: ab.AssetLayout,
    *,
    hot: bool = False,
) -> None:
    s = lay.scale
    frac = min(1.0, max(0.0, float(fraction)))
    p.rect(r, COLORS["hover"] if hot else COLORS["slider-bg"], 4 * s)
    if frac > 0.0:
        p.rect(ab.Rect(r.x, r.y, max(4 * s, r.w * frac), r.h), COLORS["slider-fill"], 4 * s)
    p.text(r.x + 8 * s, _baseline(r, lay.small), label, lay.small, COLORS["text"])
    vw = p.width(value_text, lay.small, mono=True)
    p.text(r.right - 8 * s - vw, _baseline(r, lay.small), value_text, lay.small, COLORS["text"], mono=True)


def _draw_inspector(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, pane, stage, meta = lay.scale, lay.inspector, lay.stage, lay.meta
    p.rect(pane, COLORS["pane"], 6 * s)
    # Pure-black (#000000), ZERO-grid high-res icon stage!
    p.rect(stage, STAGE_BG, 5 * s)

    # Resolve currently inspected item or Loadout Slot.
    title = ""
    subtitle = ""
    detail_line = ""
    vtex = ""
    accent = ab.DEFAULT_ACCENT_RGB
    has_sel = False

    if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
        if 0 <= b.selected_slot < len(b.loadout_slots):
            sl = b.loadout_slots[b.selected_slot]
            title = sl.title
            subtitle = sl.label
            detail_line = sl.subtitle
            vtex = sl.icon_vtex
            accent = sl.accent_rgb
            has_sel = True
    elif b.shown is not None:
        item = b.shown
        title = item.title
        subtitle = item.subtitle
        vtex = item.icon_vtex
        accent = item.accent_rgb
        has_sel = True
        pl = item.payload
        if pl.get("kind") == "skin":
            detail_line = f"Wear range: {pl.get('wear_min', 0.0):.2f} - {pl.get('wear_max', 1.0):.2f} · Kit #{pl.get('kit_id', 0)}"
        elif pl.get("kind") == "glove":
            detail_line = f"{pl.get('family_label', '')} · Kit #{pl.get('kit_id', 0)}"
        elif pl.get("kind") == "sticker":
            detail_line = f"{pl.get('finish_type', 'Paper')} · Sticker #{pl.get('sticker_id', 0)}"
        elif pl.get("kind") == "charm":
            detail_line = f"{pl.get('collection', '')} · Charm #{pl.get('charm_id', 0)}"
        elif pl.get("agent_key"):
            detail_line = f"Side: {item.side} · {pl.get('agent_key', '')}"
        elif pl.get("weapon_key"):
            detail_line = f"Holster slot: {str(pl.get('holster_slot', 'primary')).title()} · Key: {pl.get('weapon_key', '')}"
        elif pl.get("preset_name"):
            detail_line = "Saved Loadout Preset · Click Load Preset to apply"

    if has_sel:
        tex = b.icon_texture(vtex, priority=True) if vtex else None
        if tex is not None:
            p.flush()
            _draw_icon_fitted(stage, tex, pad=10.0 * s)
        else:
            status = "Loading CS2 icon..." if (vtex and b.worker is not None and not b.worker.has_failed(vtex)) else "No preview icon"
            sw = p.width(status, lay.small)
            p.text(stage.x + (stage.w - sw) * 0.5, _baseline(stage, lay.small), status, lay.small, COLORS["dim"])

        # Rarity/side stripe at bottom of inspector stage.
        p.rect(ab.Rect(stage.x + 8 * s, stage.y + 4 * s, stage.w - 16 * s, 2.5 * s), (*accent, 1.0))

        # Metadata text block.
        y = meta.top - lay.title
        p.text(meta.x, y, p.fit(title, lay.title, meta.w), lay.title, COLORS["text"])
        y -= 18 * s
        if subtitle:
            p.text(meta.x, y, p.fit(subtitle, lay.small, meta.w), lay.small, (*accent, 1.0))
            y -= 16 * s
        if detail_line:
            p.text(meta.x, y, p.fit(detail_line, lay.small, meta.w), lay.small, COLORS["dim"])
    else:
        msg = "Select an asset to inspect"
        p.text(stage.x + (stage.w - p.width(msg, lay.text)) * 0.5, _baseline(stage, lay.text), msg, lay.text, COLORS["dim"])

    # Quick Wear / Seed sliders when applicable.
    if b.show_sliders():
        wear_label = "Scrape" if b.tab == ab.TAB_STICKERS else "Wear"
        _draw_slider(
            p,
            lay.wear_slider,
            wear_label,
            f"{b.wear:.3f}",
            b.wear,
            lay,
            hot=b.hover[0] == "wear_slider" or (b.dragging is not None and b.dragging[0] == "wear"),
        )
        seed_label = "Pattern" if b.tab == ab.TAB_CHARMS else "Seed"
        smax = max(1, b.seed_max())
        seed_val = max(0, min(int(b.seed), smax))
        _draw_slider(
            p,
            lay.seed_slider,
            seed_label,
            str(seed_val),
            seed_val / float(smax),
            lay,
            hot=b.hover[0] == "seed_slider" or (b.dragging is not None and b.dragging[0] == "seed"),
        )

    # Quick Inspect Link / !gen button.
    _draw_button(
        p,
        lay.gen_btn,
        "Paste !gen / Inspect / CS2L1:",
        lay,
        bg=COLORS["btn-sec-hot"] if b.hover[0] == "gen_btn" else COLORS["btn-sec"],
    )

    # Primary & Secondary action buttons.
    sec_lbl = b.secondary_label()
    pri_lbl = b.primary_label()
    if sec_lbl:
        _draw_button(
            p,
            lay.secondary_btn,
            sec_lbl,
            lay,
            bg=COLORS["btn-sec-hot"] if b.hover[0] == "secondary_btn" else COLORS["btn-sec"],
            size=lay.text,
        )
        _draw_button(
            p,
            lay.primary_btn,
            pri_lbl,
            lay,
            bg=COLORS["btn-hot"] if b.hover[0] == "primary_btn" else COLORS["btn"],
            size=lay.text,
        )
    else:
        full_pri = ab.Rect(lay.secondary_btn.x, lay.primary_btn.y, lay.primary_btn.right - lay.secondary_btn.x, lay.primary_btn.h)
        _draw_button(
            p,
            full_pri,
            pri_lbl,
            lay,
            bg=COLORS["btn-hot"] if b.hover[0] == "primary_btn" else COLORS["btn"],
            size=lay.text,
        )


def _draw_footer(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, f = lay.scale, lay.footer
    p.rect(ab.Rect(f.x + lay.pad, f.top - 1, f.w - 2 * lay.pad, max(1, round(s))), COLORS["rule"])
    if b.message:
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(b.message, lay.small, f.w * 0.62), lay.small, COLORS["warn"])
    else:
        hint = "Click to inspect · Double-click or Enter to apply · Type anywhere to search"
        p.text(f.x + lay.pad + 4 * s, _baseline(f, lay.small), p.fit(hint, lay.small, f.w * 0.62), lay.small, COLORS["dim"])
    keys = "1-6 Tabs · Arrows · Enter · Esc"
    p.text(f.right - lay.pad - 4 * s - p.width(keys, lay.small), _baseline(f, lay.small), keys, lay.small, COLORS["faint"])


# --------------------------------------------------------------------------- #
# Action Dispatchers
# --------------------------------------------------------------------------- #


def _sync_n_panel(context: bpy.types.Context) -> None:
    """Sync the N-panel controls to scene changes performed inside the asset browser."""
    try:
        from . import _sync_to_scene

        _sync_to_scene(context)
    except Exception:
        log_mod.logger.debug("asset browser N-panel sync skipped", exc_info=True)
    try:
        wm = getattr(context, "window_manager", None)
        for win in getattr(wm, "windows", ()):
            screen = getattr(win, "screen", None)
            if screen is None:
                continue
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except Exception:
        pass


def _run_primary_action(context: bpy.types.Context, b: AssetBrowser) -> bool:
    """Execute the primary inspector action for the currently selected item or loadout slot."""
    try:
        sess = b.sess if b.sess is not None else session.get()

        if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
            if 0 <= b.selected_slot < len(b.loadout_slots):
                sl = b.loadout_slots[b.selected_slot]
                if sl.can_hold and sl.holster_slot:
                    b.message = swap_held_weapon(context, sl.holster_slot, instance_id=sl.instance_id, sess=sess)
                    b.refresh_scene_state(context)
                    _sync_n_panel(context)
                    return True
                if sl.slot_id == "gear":
                    b.message = _equip_gear_slot(context, sess)
                    b.refresh_scene_state(context)
                    _sync_n_panel(context)
                    return True
            code = copy_loadout_share_code(context, sess=sess)
            b.message = f"Copied CS2L1 share code ({len(code)} chars) to clipboard"
            return True

        item = b.shown
        if item is None:
            return False
        pl = item.payload

        if b.tab == ab.TAB_LOADOUT and pl.get("kind") == "preset":
            pname = str(pl.get("preset_name", ""))
            preset = loadouts.preset_store().get(pname)
            if preset is None:
                b.message = f"Preset '{pname}' no longer exists."
                return False
            applied = loadouts.apply_preset(context, sess, preset)
            b.message = f"Loaded preset '{pname}': {applied.summary}"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_AGENTS:
            agent_key = str(pl.get("agent_key", ""))
            agent = sess.agent(agent_key)
            importer.import_agent(context, sess, agent)
            b.message = f"Imported agent: {item.title}"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_WEAPONS:
            wkey = str(pl.get("weapon_key", ""))
            weapon = sess.weapon_by_key(wkey)
            if weapon is None:
                b.message = f"Weapon '{wkey}' is not available."
                return False
            if pl.get("kind") == "skin":
                kit = sess.kit_by_name(str(pl.get("kit_name", "")))
                if kit is None:
                    b.message = f"Skin '{item.title}' is not available."
                    return False
                target = importer.find_weapon_target(context)
                if target is None or importer.weapon_key(target) != wkey:
                    rig = importer.find_character_rig(context)
                    if rig is not None:
                        target = importer.attach_weapon(context, sess, rig, weapon)
                    else:
                        target = importer.import_weapon(context, sess, weapon)
                seed_val = max(0, min(int(b.seed), loadouts_core.SEED_MAX))
                paint.apply_skin(context, sess, target, kit, float(b.wear), seed_val)
                b.message = f"Applied {item.title} (wear {b.wear:.2f}, seed {seed_val})"
                b.refresh_scene_state(context)
                _sync_n_panel(context)
                return True
            rig = importer.find_character_rig(context)
            if rig is not None:
                importer.attach_weapon(context, sess, rig, weapon)
                b.message = f"Agent is now holding {item.title}"
            else:
                importer.import_weapon(context, sess, weapon)
                b.message = f"Imported standalone {item.title}"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_GLOVES:
            rig = importer.find_character_rig(context)
            if rig is None:
                b.message = "Import an agent or first-person rig first to wear gloves."
                return False
            kit = sess.kit_by_name(str(pl.get("kit_name", "")))
            if kit is None:
                b.message = f"Glove finish '{item.title}' is not available."
                return False
            seed_val = max(0, min(int(b.seed), loadouts_core.SEED_MAX))
            gloves.apply_gloves(context, sess, rig, kit, float(b.wear), seed_val)
            b.message = f"Equipped {item.subtitle} | {item.title}"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_STICKERS:
            target = importer.find_weapon_target(context)
            if target is None or not importer.weapon_key(target):
                b.message = "Select or hold a weapon first to apply a sticker."
                return False
            skit = sess.sticker_by_name(str(pl.get("kit_name", "")))
            if skit is None:
                b.message = f"Sticker '{item.title}' is not available."
                return False
            existing = stickers.applied_stickers(target)
            used = {st.slot for st in existing}
            next_slot = next((i for i in range(stickers.MAX_SLOTS) if i not in used), 0)
            updated = [st for st in existing if st.slot != next_slot]
            updated.append(
                stickers.AppliedSticker(
                    slot=next_slot,
                    material=skit.material,
                    kit_name=skit.name,
                    label=skit.label,
                    wear=float(b.wear),
                )
            )
            stickers.apply_stickers_batch(sess, target, updated, replace_all=True)
            b.message = f"Applied {item.title} to sticker slot {next_slot + 1}"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_CHARMS:
            target = importer.find_weapon_target(context)
            if target is None or not importer.weapon_key(target):
                b.message = "Select or hold a weapon first to attach a charm."
                return False
            charm = sess.charm_by_name(str(pl.get("charm_name", "")))
            if charm is None:
                b.message = f"Charm '{item.title}' is not available."
                return False
            pattern_val = attachments_core.clamp_pattern(int(b.seed))
            attachments.attach_charm(sess, context, target, charm, pattern=pattern_val)
            b.message = f"Attached charm: {item.title} (pattern {pattern_val})"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        return False
    except Exception as exc:
        log_mod.logger.exception("asset browser primary action failed")
        b.message = str(exc).splitlines()[0] if str(exc) else "Action failed."
        return False


def _run_secondary_action(context: bpy.types.Context, b: AssetBrowser) -> bool:
    """Execute the secondary inspector action (Holster, Remove Skin, Stock Gloves, Paste, etc.)."""
    try:
        sess = b.sess if b.sess is not None else session.get()

        if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
            applied = paste_loadout_share_code(context, sess=sess)
            b.message = f"Applied from clipboard: {applied.summary}"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        item = b.shown
        if item is None:
            return False
        pl = item.payload

        if b.tab == ab.TAB_LOADOUT and pl.get("kind") == "preset":
            pname = str(pl.get("preset_name", ""))
            if loadouts.preset_store().delete(pname):
                b.message = f"Deleted preset '{pname}'"
                b.refresh_presets()
                b.refilter()
                return True
            return False

        if b.tab == ab.TAB_WEAPONS:
            if pl.get("kind") == "skin":
                target = importer.find_weapon_target(context)
                if target is None:
                    b.message = "Select or hold a weapon first."
                    return False
                paint.remove_skin(target)
                b.message = "Restored stock weapon finish"
                b.refresh_scene_state(context)
                _sync_n_panel(context)
                return True
            agent = importer.find_agent_armature(context)
            if agent is None:
                b.message = "Import a third-person agent first to holster a weapon."
                return False
            wkey = str(pl.get("weapon_key", ""))
            weapon = sess.weapon_by_key(wkey)
            if weapon is None:
                return False
            hslot = str(pl.get("holster_slot", ab.natural_holster_slot(wkey)))
            attachments.holster_weapon_root(sess, context, agent, weapon, hslot, replace=False)
            b.message = f"Holstered {item.title} ({hslot})"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_GLOVES:
            rig = importer.find_character_rig(context)
            if rig is None:
                b.message = "Import an agent or first-person rig first."
                return False
            gloves.remove_gloves(rig)
            b.message = "Restored default agent gloves"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_STICKERS:
            target = importer.find_weapon_target(context)
            if target is None:
                b.message = "Select or hold a weapon first."
                return False
            stickers.clear_stickers(target)
            b.message = "Cleared all stickers from weapon"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        if b.tab == ab.TAB_CHARMS:
            target = importer.find_weapon_target(context)
            if target is None:
                b.message = "Select or hold a weapon first."
                return False
            attachments.remove_charm(target)
            b.message = "Removed weapon charm"
            b.refresh_scene_state(context)
            _sync_n_panel(context)
            return True

        return False
    except Exception as exc:
        log_mod.logger.exception("asset browser secondary action failed")
        b.message = str(exc).splitlines()[0] if str(exc) else "Action failed."
        return False


# --------------------------------------------------------------------------- #
# Modal Operator & Lifecycle
# --------------------------------------------------------------------------- #

_open: dict[str, Any] = {}
_PASS = clip_browser._PASS


def _draw_callback() -> None:
    browser = _open.get("browser")
    area = bpy.context.area
    if browser is None or area is None or area.as_pointer() != _open.get("area"):
        return
    region = bpy.context.region
    draw_browser(
        clip_browser.Painter(),
        browser,
        region.width,
        region.height,
        clip_browser._ui_scale(bpy.context),
        time.monotonic(),
        clip_browser._covered(area, region),
    )


def close_browser() -> None:
    """Close the Asset Showcase & Loadout Browser cleanly and free all temporary GPU icon images."""
    if not _open:
        return
    browser = _open.get("browser")
    handler = _open.get("handler")
    timer = _open.get("timer")
    window = _open.get("window")
    _open.clear()
    if browser is not None:
        browser.cleanup_icons()
    econ_icons.cancel_all()
    if handler is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handler, "WINDOW")
        except ValueError:
            pass
    if timer is not None:
        try:
            bpy.context.window_manager.event_timer_remove(timer)
        except (ReferenceError, ValueError, RuntimeError):
            pass
    try:
        windows = bpy.context.window_manager.windows if window is not None else ()
    except AttributeError:
        windows = ()
    for screen_window in windows:
        for area in screen_window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


@persistent
def _on_load_pre(*_args) -> None:
    close_browser()
    econ_icons.cancel_all()


def build_browser_from_session(
    context: bpy.types.Context,
    sess: session.Session,
    *,
    initial_tab: str = ab.TAB_LOADOUT,
) -> AssetBrowser:
    """Construct a fully populated AssetBrowser from a live CS2 Rigs Session."""
    icon_index = _build_econ_icon_index(sess)
    agents = sess.agents_list()
    weapons = sess.weapons_list()
    all_skins = sess.skins()
    all_stickers = sess.stickers()
    all_charms = sess.charms()

    icon_dir = sess.cache.version_dir / "econ_icons"
    worker = econ_icons.get_worker(sess.converter.cli, sess.install.main_package, icon_dir)

    browser = AssetBrowser(
        icon_index=icon_index,
        agent_items=ab.build_agent_items(agents, icon_index),
        weapon_items=ab.build_weapon_items(weapons, icon_index),
        skin_items=ab.build_weapon_skin_items(all_skins, weapons, icon_index),
        glove_items=ab.build_glove_items(all_skins, icon_index),
        sticker_items=ab.build_sticker_items(all_stickers, icon_index),
        charm_items=ab.build_charm_items(all_charms, icon_index),
        icon_dir=icon_dir,
        worker=worker,
        sess=sess,
        tab=initial_tab if initial_tab in ab.TABS else ab.TAB_LOADOUT,
    )
    browser.refresh_scene_state(context)
    return browser


def open_browser(context: bpy.types.Context, initial_tab: str = ab.TAB_LOADOUT):
    """Open the pure-black Visual Asset Showcase & CS2 Loadout Browser on `initial_tab`."""
    tab = initial_tab if initial_tab in ab.TABS else ab.TAB_LOADOUT
    return bpy.ops.cs2rig.browse_assets("INVOKE_DEFAULT", initial_tab=tab)


class CS2RIG_OT_browse_assets(bpy.types.Operator):
    bl_idname = "cs2rig.browse_assets"
    bl_label = "Browse CS2 Assets & Loadout"
    bl_description = "Visual showcase for Loadouts, Agents, Weapons, Skins, Gloves, Stickers, and Charms"

    initial_tab: StringProperty(
        name="Initial Tab",
        description="Tab to focus on open ('loadout', 'agents', 'weapons', 'gloves', 'stickers', or 'charms')",
        default=ab.TAB_LOADOUT,
    )

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def invoke(self, context, event):
        close_browser()
        clip_browser.close_browser()
        studio_browser.close_browser()
        from . import map_radar, prop_browser, vfx_browser

        vfx_browser.close_browser()
        prop_browser.close_browser()
        map_radar._finish_active()

        try:
            sess = session.get()
        except RuntimeError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        browser = build_browser_from_session(context, sess, initial_tab=self.initial_tab)
        wm = context.window_manager
        _open.update(
            browser=browser,
            area=context.area.as_pointer(),
            window=context.window,
            handler=bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_PIXEL"),
            timer=wm.event_timer_add(_TIMER_INTERVAL, window=context.window),
        )
        self._region = clip_browser._window_region(context.area)
        wm.modal_handler_add(self)
        context.area.tag_redraw()
        log_mod.logger.info("asset showcase browser opened (%s)", browser.tab)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        browser = _open.get("browser")
        region = self._region
        if browser is None or region is None or context.area is None:
            close_browser()
            return {"CANCELLED"}
        try:
            region.width
        except ReferenceError:
            close_browser()
            return {"CANCELLED"}
        if event.type in _PASS:
            if event.type == "TIMER":
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        lay = ab.compute_layout(
            region.width,
            region.height,
            clip_browser._ui_scale(context),
            clip_browser._covered(context.area, region),
        )
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        target = ab.hit_test(
            lay,
            x,
            y,
            tab=browser.tab,
            rail_rows=len(browser.categories),
            rail_scroll=browser.rail_scroll,
            item_count=len(browser.visible),
            grid_scroll=browser.grid_scroll,
            loadout_slots=browser.loadout_slots,
            loadout_mode=browser.loadout_mode,
            show_sliders=browser.show_sliders(),
            has_selection=(browser.shown is not None or (browser.tab == ab.TAB_LOADOUT and browser.loadout_mode == "active")),
            show_skins_toggle=(browser.tab == ab.TAB_WEAPONS),
            show_weapon_filter=(browser.tab == ab.TAB_WEAPONS and browser.skins_mode and bool(browser.active_weapon_key)),
            has_secondary=bool(browser.secondary_label()),
        )
        context.area.tag_redraw()
        return self._handle(context, event, browser, lay, target, x, y)

    def _total_grid_height(self, browser: AssetBrowser, lay: ab.AssetLayout) -> float:
        if browser.tab == ab.TAB_LOADOUT and browser.loadout_mode == "active":
            return ab.loadout_total_height(lay, len(browser.loadout_slots))
        return ab.grid_total_height(lay, len(browser.visible))

    def _drag(self, event, browser: AssetBrowser, lay: ab.AssetLayout, x: float, y: float):
        name, grab = browser.dragging
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            browser.dragging = None
            return {"RUNNING_MODAL"}
        if name == "wear":
            browser.wear = round(ab.slider_fraction(lay.wear_slider, x), 3)
            return {"RUNNING_MODAL"}
        if name == "seed":
            browser.seed = int(round(ab.slider_fraction(lay.seed_slider, x) * browser.seed_max()))
            return {"RUNNING_MODAL"}
        if name == "rail":
            total_h = len(browser.categories) * lay.row
            browser.rail_scroll = ab.scroll_for_thumb(lay.rail, total_h, lay.scale, y + grab)
            return {"RUNNING_MODAL"}
        total_h = self._total_grid_height(browser, lay)
        browser.grid_scroll = ab.scroll_for_thumb(lay.grid, total_h, lay.scale, y + grab)
        return {"RUNNING_MODAL"}

    def _handle(
        self,
        context: bpy.types.Context,
        event,
        browser: AssetBrowser,
        lay: ab.AssetLayout,
        target: tuple[str, int],
        x: float,
        y: float,
    ):
        kind, index = target
        browser.hover = target
        if browser.dragging is not None:
            return self._drag(event, browser, lay, x, y)
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return {"RUNNING_MODAL"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN"}:
            step = (lay.card_h * 0.55) * (-1 if event.type == "WHEELUPMOUSE" else 1)
            if event.type == "TRACKPADPAN":
                step = event.mouse_prev_y - event.mouse_y
            if kind in {"rail", "rail_bar"}:
                browser.rail_scroll = ab.clamp_scroll(browser.rail_scroll + step, len(browser.categories) * lay.row, lay.rail.h)
            else:
                browser.grid_scroll = ab.clamp_scroll(browser.grid_scroll + step, self._total_grid_height(browser, lay), lay.grid.h)
            return {"RUNNING_MODAL"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            close_browser()
            return {"CANCELLED"}

        if event.type == "LEFTMOUSE":
            if kind in {"close", "outside"}:
                close_browser()
                return {"CANCELLED"}
            if kind == "tab" and 0 <= index < len(ab.TABS):
                browser.switch_tab(ab.TABS[index], reset_query=False)
                if browser.tab == ab.TAB_LOADOUT:
                    browser.refresh_scene_state(context)
                return {"RUNNING_MODAL"}
            if kind == "rail_bar":
                total_h = len(browser.categories) * lay.row
                bar = ab.thumb(lay.rail, total_h, browser.rail_scroll, lay.scale)
                if bar is not None:
                    grab = bar.top - y if bar.y <= y <= bar.top else bar.h / 2
                    browser.dragging = ("rail", grab)
                    return self._drag(event, browser, lay, x, y)
                return {"RUNNING_MODAL"}
            if kind == "grid_bar":
                total_h = self._total_grid_height(browser, lay)
                bar = ab.thumb(lay.grid, total_h, browser.grid_scroll, lay.scale)
                if bar is not None:
                    grab = bar.top - y if bar.y <= y <= bar.top else bar.h / 2
                    browser.dragging = ("grid", grab)
                    return self._drag(event, browser, lay, x, y)
                return {"RUNNING_MODAL"}
            if kind == "rail" and 0 <= index < len(browser.categories):
                cat_key = browser.categories[index].key
                browser.category = cat_key
                browser.grid_scroll = 0.0
                if browser.tab == ab.TAB_LOADOUT:
                    browser.loadout_mode = cat_key
                browser.refilter()
                if browser.tab == ab.TAB_LOADOUT and browser.loadout_mode == "active":
                    browser.shown = None
                elif browser.visible:
                    browser.focus = 0
                    browser.shown = browser.visible[0]
                return {"RUNNING_MODAL"}
            if kind == "skins_toggle":
                browser.skins_mode = not browser.skins_mode
                browser.grid_scroll = 0.0
                browser.focus = 0
                browser.refilter()
                if browser.visible:
                    browser.shown = browser.visible[0]
                return {"RUNNING_MODAL"}
            if kind == "weapon_filter_toggle":
                browser.weapon_filter_only = not browser.weapon_filter_only
                browser.grid_scroll = 0.0
                browser.focus = 0
                browser.refilter()
                if browser.visible:
                    browser.shown = browser.visible[0]
                return {"RUNNING_MODAL"}
            if kind == "copy_code":
                try:
                    code = copy_loadout_share_code(context, sess=browser.sess)
                    browser.message = f"Copied CS2L1: loadout code ({len(code)} chars)"
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "paste_code":
                try:
                    applied = paste_loadout_share_code(context, sess=browser.sess)
                    browser.message = f"Applied loadout: {applied.summary}"
                    browser.refresh_scene_state(context)
                    _sync_n_panel(context)
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "save_preset":
                try:
                    sess = browser.sess if browser.sess is not None else session.get()
                    pname = _auto_preset_name(context, sess)
                    preset = loadouts.capture_preset(context, sess, pname)
                    loadouts.preset_store().save(preset)
                    browser.refresh_presets()
                    browser.refilter()
                    browser.message = f"Saved loadout preset: {pname}"
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "load_preset":
                if browser.loadout_mode != "presets":
                    browser.loadout_mode = "presets"
                    browser.category = "presets"
                    browser.grid_scroll = 0.0
                    browser.refilter()
                    if browser.visible:
                        browser.focus = 0
                        browser.shown = browser.visible[0]
                elif browser.shown is not None:
                    _run_primary_action(context, browser)
                return {"RUNNING_MODAL"}
            if kind == "slot_hold" and 0 <= index < len(browser.loadout_slots):
                sl = browser.loadout_slots[index]
                browser.selected_slot = index
                try:
                    sess = browser.sess if browser.sess is not None else session.get()
                    if sl.holster_slot:
                        browser.message = swap_held_weapon(
                            context,
                            sl.holster_slot,
                            instance_id=sl.instance_id,
                            sess=sess,
                        )
                    elif sl.slot_id == "gear":
                        browser.message = _equip_gear_slot(context, sess)
                    browser.refresh_scene_state(context)
                    _sync_n_panel(context)
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "slot" and 0 <= index < len(browser.loadout_slots):
                browser.selected_slot = index
                return {"RUNNING_MODAL"}
            if kind == "card" and 0 <= index < len(browser.visible):
                now = time.monotonic()
                click_key = (browser.tab, index)
                is_double = click_key == browser._last_click_key and (now - browser._last_click_time) <= _DOUBLE_CLICK_SEC
                browser._last_click_time = now
                browser._last_click_key = click_key
                browser.focus = index
                browser.shown = browser.visible[index]
                if is_double:
                    _run_primary_action(context, browser)
                return {"RUNNING_MODAL"}
            if kind == "wear_slider":
                browser.wear = round(ab.slider_fraction(lay.wear_slider, x), 3)
                browser.dragging = ("wear", 0.0)
                return {"RUNNING_MODAL"}
            if kind == "seed_slider":
                browser.seed = int(round(ab.slider_fraction(lay.seed_slider, x) * browser.seed_max()))
                browser.dragging = ("seed", 0.0)
                return {"RUNNING_MODAL"}
            if kind == "gen_btn":
                try:
                    applied = paste_loadout_share_code(context, sess=browser.sess)
                    browser.message = f"Applied code: {applied.summary}"
                    browser.refresh_scene_state(context)
                    _sync_n_panel(context)
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "primary_btn":
                _run_primary_action(context, browser)
                return {"RUNNING_MODAL"}
            if kind == "secondary_btn":
                _run_secondary_action(context, browser)
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        # Keyboard navigation & search.
        if event.type in {"LEFT_ARROW", "RIGHT_ARROW", "UP_ARROW", "DOWN_ARROW"} and browser.visible:
            cols = max(1, lay.grid_cols)
            delta = {
                "LEFT_ARROW": -1,
                "RIGHT_ARROW": 1,
                "UP_ARROW": -cols,
                "DOWN_ARROW": cols,
            }[event.type]
            browser.focus = min(max(0, browser.focus + delta), len(browser.visible) - 1)
            browser.grid_scroll = ab.scroll_to_show_card(lay, browser.grid_scroll, browser.focus)
            browser.shown = browser.visible[browser.focus]
            return {"RUNNING_MODAL"}
        if event.type in {"RET", "NUMPAD_ENTER"}:
            _run_primary_action(context, browser)
            return {"RUNNING_MODAL"}
        if event.type == "BACK_SPACE":
            browser.query = "" if event.ctrl else browser.query[:-1]
            browser.grid_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.focus = 0
                browser.shown = browser.visible[0]
            return {"RUNNING_MODAL"}
        if event.ctrl and event.type == "C" and browser.tab == ab.TAB_LOADOUT:
            try:
                code = copy_loadout_share_code(context, sess=browser.sess)
                browser.message = f"Copied CS2L1: loadout code ({len(code)} chars)"
            except Exception as exc:
                browser.message = str(exc).splitlines()[0]
            return {"RUNNING_MODAL"}
        if event.ctrl and event.type == "V":
            try:
                applied = paste_loadout_share_code(context, sess=browser.sess)
                browser.message = f"Applied code: {applied.summary}"
                browser.refresh_scene_state(context)
                _sync_n_panel(context)
            except Exception as exc:
                browser.message = str(exc).splitlines()[0]
            return {"RUNNING_MODAL"}
        if event.unicode and event.unicode.isprintable() and not (event.ctrl or event.alt or event.oskey):
            if not browser.query and event.unicode in {"1", "2", "3", "4", "5", "6"}:
                browser.switch_tab(ab.TABS[int(event.unicode) - 1], reset_query=False)
                if browser.tab == ab.TAB_LOADOUT:
                    browser.refresh_scene_state(context)
                return {"RUNNING_MODAL"}
            browser.query += event.unicode
            browser.grid_scroll = 0.0
            browser.refilter()
            if browser.visible:
                browser.focus = 0
                browser.shown = browser.visible[0]
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}


_atexit_registered = False


def register() -> None:
    global _atexit_registered
    bpy.utils.register_class(CS2RIG_OT_browse_assets)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)
    if not _atexit_registered:
        atexit.register(close_browser)
        _atexit_registered = True


def unregister() -> None:
    global _atexit_registered
    close_browser()
    econ_icons.cancel_all()
    if _atexit_registered:
        atexit.unregister(close_browser)
        _atexit_registered = False
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_browse_assets)
