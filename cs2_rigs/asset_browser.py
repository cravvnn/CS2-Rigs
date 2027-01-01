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
import math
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
    rig as rig_mod,
    session,
    stickers,
    studio_browser,
    ui_kit,
)
from .core import assetbrowse as ab
from .core import attachments as attachments_core
from .core import catalog as catalog_mod
from .core import gloves as gloves_core
from .core import loadouts as loadouts_core
from .core import log as log_mod
from .core import skins as skins_core
from .core import uitheme as ut
from .core import vpk as vpk_mod

# Pure black, zero-grid preview canvas.
STAGE_BG: tuple[float, float, float, float] = ut.STAGE_BG
_ICON_IMG_PROP = "cs2rig_asset_browser_icon"
_DOUBLE_CLICK_SEC = 0.38
_ICON_CACHE_MAX = 160
_PREFETCH_CARDS = 12
_TIMER_INTERVAL = 0.15


def _rgba(hex_code: str, alpha: float = 1.0) -> tuple[float, float, float, float]:
    return ut.hex_rgba(hex_code, alpha)


COLORS = ut.noir_palette(
    **{
        "stage": STAGE_BG,
        "slot-empty-bg": _rgba("16181c"),
        "slot-empty-border": _rgba("252830"),
        "slot-empty-hover": _rgba("1e2128"),
        "slot-well-empty": _rgba("111216"),
        "slot-well-border": _rgba("252830"),
        "tab-bg": _rgba("181a20"),
        "tab-border": _rgba("292c34"),
        "tab-hot": _rgba("20232a"),
        "tab-active": _rgba("f2f4f8"),
        "tab-active-border": _rgba("ffffff"),
        "btn-hold": _rgba("f2f4f8"),
        "btn-hold-border": _rgba("ffffff"),
        "btn-hold-hot": _rgba("ffffff"),
        "toggle-border": _rgba("2d313b"),
        "slot-held": _rgba("132a1d", 0.94),
        "badge-border": _rgba("2c303a"),
        "dock-bg": _rgba("121317", 0.96),
        "dock-border": _rgba("292c34"),
        "dock-tile": _rgba("1b1d22"),
        "dock-tile-border": _rgba("282b34"),
        "dock-tile-hot": _rgba("23262e"),
    }
)


def _baseline(r: ab.Rect, size: float) -> float:
    return r.y + (r.h - size * 0.72) / 2


def _draw_live_texture_fitted(r: ab.Rect, texture, *, pad: float = 0.0) -> None:
    """Draw a GPUOffScreen color texture aspect-fitted inside `r` over pure black (zero vignette)."""
    if r.w <= 0 or r.h <= 0 or texture is None:
        return
    avail_w = max(1.0, r.w - 2.0 * pad)
    avail_h = max(1.0, r.h - 2.0 * pad)
    tex_w = max(1.0, float(getattr(texture, "width", 1) or 1))
    tex_h = max(1.0, float(getattr(texture, "height", 1) or 1))
    aspect = tex_w / tex_h
    if avail_w / avail_h >= aspect:
        dh = avail_h
        dw = dh * aspect
    else:
        dw = avail_w
        dh = dw / aspect
    dx = r.x + (r.w - dw) * 0.5
    dy = r.y + (r.h - dh) * 0.5
    shader = gpu.shader.from_builtin("IMAGE")
    pos = [(dx, dy), (dx + dw, dy), (dx + dw, dy + dh), (dx, dy + dh)]
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": pos, "texCoord": uvs})
    gpu.state.blend_set("ALPHA")
    shader.bind()
    shader.uniform_sampler("image", texture)
    batch.draw(shader)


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
        if not agent_key and "." in rig.name:
            # Recover agent stem from names like `ctm_gendarmerie_variantc.fp_skeleton`.
            stem = rig.name.split(".", 1)[0]
            if sess is not None:
                for cand in sess.agents_list():
                    ckey = str(getattr(cand, "key", "") or "")
                    if ckey.endswith(f"/{stem}") or ckey == stem:
                        agent_key = ckey
                        break
            if not agent_key:
                agent_key = stem
        agent_obj = sess.agent_by_key(agent_key) if (sess is not None and agent_key) else None
        side = agent_obj.side if agent_obj is not None else ("CT" if "ctm_" in agent_key.lower() else ("T" if "tm_" in agent_key.lower() else ""))
        faction = agent_obj.faction if agent_obj is not None else ""
        resolved_icon = icon_index.agent_icon(agent_key, faction) if agent_key else ""
        if importer.is_viewmodel_arms(rig):
            fp_name = agent_obj.name.split(" | ", 1)[0] if (agent_obj and agent_obj.name) else agent_key.rsplit("/", 1)[-1]
            agent_slot = ab.LoadoutSlot(
                slot_id="agent",
                label="AGENT / FIRST-PERSON",
                title="First-Person Arms",
                subtitle=fp_name or rig.name,
                item_key=agent_key or "viewmodel_arms",
                icon_vtex=resolved_icon,
                accent_rgb=ab.CT_RGB if side == "CT" else (ab.T_RGB if side == "T" else ab.CT_RGB),
                occupied=True,
            )
        else:
            title = (agent_obj.name if agent_obj and agent_obj.name else agent_key or rig.name)
            agent_slot = ab.LoadoutSlot(
                slot_id="agent",
                label="AGENT",
                title=title.split(" | ", 1)[0],
                subtitle=title.split(" | ", 1)[1] if " | " in title else (faction or rig.name),
                item_key=agent_key,
                icon_vtex=resolved_icon,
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
        gear_sub = "Equip C4 (T) or Defuser (CT)"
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


_HOLSTER_SLOT_BY_ID: dict[str, str] = {
    "holster_primary": "primary",
    "holster_pistol": "pistol",
    "holster_knife": "knife",
}
_HOLSTER_SLOT_LABELS: dict[str, str] = {
    "primary": "Back",
    "pistol": "Hip",
    "knife": "Belt",
}
_HOLSTER_SLOT_CATEGORIES: dict[str, str] = {
    "holster_knife": "knives",
    "holster_pistol": "pistols",
}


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
    tab: str = ab.TAB_AGENTS
    category: str = ab.ALL_CATEGORY
    loadout_mode: str = "active"  # "active" | "presets"
    skins_mode: bool = False
    weapon_filter_only: bool = False
    active_weapon_key: str = ""
    query: str = ""
    wear: float = 0.08
    seed: int = 0
    editing_field: str = ""  # "" | "wear" | "seed"
    edit_buffer: str = ""
    edit_replace: bool = False
    rail_scroll: float = 0.0
    grid_scroll: float = 0.0
    hover: tuple[str, int] = ("outside", -1)
    dragging: tuple[str, Any] | None = None  # ("rail"|"grid"|"wear"|"seed"|"orbit", payload)
    focus: int = 0
    shown: ab.AssetItem | None = None
    selected_slot: int = -1
    return_to_loadout: bool = False
    return_slot_id: str = ""
    loadout_slots: list[ab.LoadoutSlot] = field(default_factory=ab.default_loadout_slots)
    preset_items: list[ab.AssetItem] = field(default_factory=list)
    message: str = ""
    preview_mode: str = "3d"  # "3d" (live GPUOffScreen agent loadout) | "icon" (selected 2D econ icon)
    orbit_yaw: float = 24.0
    orbit_pitch: float = 6.0
    orbit_zoom: float = 1.0
    _preview_dirty: bool = True
    _preview_has_3d: bool = False
    _offscreen: Any = None
    _offscreen_size: tuple[int, int] = (0, 0)
    _last_click_time: float = 0.0
    _last_click_key: tuple[str, int] = ("", -1)
    _icon_images: OrderedDict[str, bpy.types.Image | None] = field(default_factory=OrderedDict)
    _icon_textures: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.tab not in ab.TABS:
            self.tab = ab.TAB_AGENTS
        self.categories: list[ab.CategoryNode] = []
        self.counts: dict[str, int] = {}
        self.visible: list[ab.AssetItem] = []
        self.refresh_presets()
        self.switch_tab(self.tab, reset_query=False)

    def refresh_scene_state(self, context: bpy.types.Context) -> None:
        """Sync active Loadout Board slots and active weapon key from the live Blender scene."""
        self.loadout_slots = inspect_scene_loadout(context, self.sess, self.icon_index)
        target = importer.find_weapon_target(context)
        if target is not None and attachments.HOLSTER_SLOT_PROP in target.keys():
            rig = importer.find_character_rig(context)
            held = importer.held_weapon_root(rig) if rig is not None else None
            if held is not None:
                target = held
        self.active_weapon_key = importer.weapon_key(target) if target is not None else ""
        self.refresh_presets()
        self.invalidate_3d_preview()
        if self.tab == ab.TAB_LOADOUT:
            self.counts["active"] = sum(1 for s in self.loadout_slots if s.occupied)
            self.counts["presets"] = len(self.preset_items)
            if self.loadout_mode == "presets":
                self.refilter()
            elif self.selected_slot < 0 or self.selected_slot >= len(self.loadout_slots):
                occ_idx = next((i for i, s in enumerate(self.loadout_slots) if s.occupied), 0)
                self.selected_slot = occ_idx if self.loadout_slots else -1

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
        self.cancel_number_edit()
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
                occ_idx = next((i for i, s in enumerate(self.loadout_slots) if s.occupied), 0)
                self.selected_slot = occ_idx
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

    def begin_number_edit(self, field: str) -> None:
        """Start inline keyboard editing of `'wear'` or `'seed'`."""
        if field not in ("wear", "seed"):
            return
        if self.editing_field and self.editing_field != field:
            self.commit_number_edit()
        self.editing_field = field
        self.edit_buffer = ab.format_wear_value(self.wear) if field == "wear" else str(max(0, min(int(self.seed), self.seed_max())))
        self.edit_replace = True

    def commit_number_edit(self) -> bool:
        """Parse and apply the active inline numeric edit buffer, then exit edit mode."""
        field = self.editing_field
        if not field:
            return False
        buf = self.edit_buffer
        self.editing_field = ""
        self.edit_buffer = ""
        self.edit_replace = False
        if field == "wear":
            self.wear = ab.parse_wear_input(buf, fallback=self.wear, min_wear=0.0, max_wear=1.0)
        elif field == "seed":
            self.seed = ab.parse_seed_input(buf, fallback=self.seed, max_seed=self.seed_max())
        return True

    def cancel_number_edit(self) -> None:
        """Discard any in-progress inline numeric edit."""
        self.editing_field = ""
        self.edit_buffer = ""
        self.edit_replace = False

    def pending_holster_slot(self) -> str:
        """Return 'primary', 'pistol', or 'knife' when picking weapons for a Loadout holster slot."""
        if self.tab == ab.TAB_WEAPONS and self.return_slot_id:
            return _HOLSTER_SLOT_BY_ID.get(self.return_slot_id, "")
        return ""

    def open_slot_picker(
        self,
        context: bpy.types.Context,
        slot: ab.LoadoutSlot,
        *,
        return_to_loadout: bool = True,
    ) -> bool:
        """Jump from a Loadout slot into its matching showcase tab with smart filters."""
        target_tab = ab.slot_target_tab(slot.slot_id)
        if not target_tab:
            return False
        if target_tab == ab.TAB_WEAPONS:
            is_holster = slot.slot_id in _HOLSTER_SLOT_BY_ID
            if is_holster or not slot.occupied:
                self.weapon_filter_only = False
                self.skins_mode = importer.find_character_rig(context) is not None
            elif slot.slot_id == "held" and slot.occupied:
                self.skins_mode = True
                self.weapon_filter_only = bool(self.active_weapon_key)
        self.return_to_loadout = bool(return_to_loadout)
        self.return_slot_id = slot.slot_id
        self.switch_tab(target_tab, reset_query=True)
        want_cat = _HOLSTER_SLOT_CATEGORIES.get(slot.slot_id, "")
        if want_cat and any(c.key == want_cat for c in self.categories):
            self.category = want_cat
            self.refilter()
            self.shown = self.visible[0] if self.visible else None
        hslot = self.pending_holster_slot()
        if hslot:
            loc = _HOLSTER_SLOT_LABELS.get(hslot, hslot.title())
            self.message = f"Picking {slot.label.title()} ({loc}) — double-click any weapon or skin to holster"
        return True

    def show_sliders(self) -> bool:
        if self.shown is None:
            return False
        kind = self.shown.payload.get("kind", "")
        return kind in ("skin", "glove", "sticker", "charm")

    def show_gen_button(self) -> bool:
        """Top-bar Paste button is always active across every tab."""
        return True

    def primary_label(self) -> str:
        if self.tab == ab.TAB_LOADOUT and self.loadout_mode == "active":
            if 0 <= self.selected_slot < len(self.loadout_slots):
                sl = self.loadout_slots[self.selected_slot]
                if sl.can_hold and sl.holster_slot and sl.occupied:
                    return "Hold Weapon"
                if sl.slot_id == "gear":
                    return "Equip Gear" if not sl.occupied else "Hold C4"
                target_tab = ab.slot_target_tab(sl.slot_id)
                if target_tab:
                    tlabel = ab.TAB_LABELS.get(target_tab, target_tab.title())
                    return f"Change {tlabel}" if sl.occupied else f"Browse {tlabel}"
            return "Save Preset"
        if self.shown is None:
            return "Apply"
        if self.tab == ab.TAB_AGENTS:
            return "Import Agent"
        if self.tab == ab.TAB_WEAPONS:
            hslot = self.pending_holster_slot()
            if hslot:
                loc = _HOLSTER_SLOT_LABELS.get(hslot, hslot.title())
                return f"Holster Skin ({loc})" if self.shown.payload.get("kind") == "skin" else f"Holster ({loc})"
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
            if 0 <= self.selected_slot < len(self.loadout_slots):
                sl = self.loadout_slots[self.selected_slot]
                if sl.holster_slot and sl.occupied:
                    return "Replace Slot"
            return ""
        if self.shown is None:
            return ""
        if self.tab == ab.TAB_WEAPONS:
            if self.pending_holster_slot():
                return "Hold with Skin" if self.shown.payload.get("kind") == "skin" else "Hold Weapon"
            return "Holster Skin" if self.shown.payload.get("kind") == "skin" else "Holster Weapon"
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
            # POST_PIXEL draws directly in display sRGB; bypass sRGB->Linear decoding to avoid double-gamma darkening.
            try:
                img.colorspace_settings.name = "Non-Color"
            except (TypeError, ValueError):
                pass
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

    def invalidate_3d_preview(self) -> None:
        self._preview_dirty = True

    def reset_3d_orbit(self) -> None:
        self.orbit_yaw = 24.0
        self.orbit_pitch = 6.0
        self.orbit_zoom = 1.0
        self._preview_dirty = True

    def _free_offscreen(self) -> None:
        off = self._offscreen
        self._offscreen = None
        self._offscreen_size = (0, 0)
        if off is not None:
            try:
                off.free()
            except Exception:
                pass

    def update_3d_preview(
        self,
        context: bpy.types.Context,
        area: bpy.types.Area | None,
        region: bpy.types.Region | None,
        stage_w: float,
        stage_h: float,
    ) -> bool:
        """Render the active scene agent (+ weapon, skin, gloves, holsters) into a live GPUOffScreen."""
        if self.preview_mode != "3d" or area is None or region is None:
            return False
        agent = importer.find_character_rig(context)
        if agent is None:
            agent = next(
                (
                    o
                    for o in bpy.data.objects
                    if o.type == "ARMATURE" and importer.AGENT_KEY_PROP in o.keys() and not importer.is_viewmodel_arms(o)
                ),
                None,
            )
        if agent is None:
            self._preview_has_3d = False
            self._preview_dirty = False
            return False

        w = max(128, min(768, int(round(stage_w))))
        h = max(128, min(768, int(round(stage_h))))
        if not self._preview_dirty and self._offscreen is not None and self._offscreen_size == (w, h):
            return self._preview_has_3d

        space = getattr(area.spaces, "active", None)
        if space is None or space.type != "VIEW_3D":
            return False

        try:
            from mathutils import Matrix, Vector
        except ImportError:
            return False

        # Collect evaluated world-space bounds of the agent + visible equipment meshes.
        try:
            depsgraph = context.evaluated_depsgraph_get()
        except Exception:
            return False
        pts: list[Vector] = []
        for obj in [agent, *agent.children_recursive]:
            if obj.type != "MESH" or obj.hide_viewport or obj.hide_render:
                continue
            try:
                ev = obj.evaluated_get(depsgraph)
                mw = ev.matrix_world
                for corner in ev.bound_box:
                    pts.append(mw @ Vector(corner))
            except Exception:
                continue
        if not pts:
            self._preview_has_3d = False
            self._preview_dirty = False
            return False

        lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
        hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
        center = (lo + hi) * 0.5
        height = max(0.45, hi.z - lo.z)
        radius = max(0.35, 0.5 * (hi - lo).length)

        zoom = max(0.45, min(1.85, float(self.orbit_zoom)))
        # Shift framing target smoothly toward chest/weapon/head when zooming in closely.
        zoom_focus = max(0.0, min(1.0, (1.0 - zoom) / 0.52))
        target_z = lo.z + height * (0.54 + 0.14 * zoom_focus)
        target = Vector((center.x, center.y, target_z))

        # Orbit relative to the agent's facing yaw so rotated agents still open facing forward.
        agent_rot = agent.matrix_world.to_3x3().normalized()
        yaw = math.radians(self.orbit_yaw)
        pitch = math.radians(max(-35.0, min(45.0, self.orbit_pitch)))
        local_dir = Vector((math.sin(yaw) * math.cos(pitch), -math.cos(yaw) * math.cos(pitch), math.sin(pitch)))
        cam_dir = (agent_rot @ local_dir).normalized()
        dist = max(height * 1.62, radius * 2.25) * zoom
        cam_pos = target + cam_dir * dist

        rot_mat = (target - cam_pos).to_track_quat("-Z", "Y").to_matrix().to_4x4()
        view_mat = (Matrix.Translation(cam_pos) @ rot_mat).inverted()

        fov = math.radians(38.0)
        near = max(0.04, dist - max(radius * 1.6, 1.2))
        far = dist + max(radius * 1.5, 1.2)
        f = 1.0 / math.tan(fov * 0.5)
        aspect = w / float(h)
        proj_mat = Matrix(
            (
                (f / aspect, 0.0, 0.0, 0.0),
                (0.0, f, 0.0, 0.0),
                (0.0, 0.0, (far + near) / (near - far), (2.0 * far * near) / (near - far)),
                (0.0, 0.0, -1.0, 0.0),
            )
        )

        if self._offscreen is None or self._offscreen_size != (w, h):
            self._free_offscreen()
            try:
                self._offscreen = gpu.types.GPUOffScreen(w, h)
                self._offscreen_size = (w, h)
            except Exception:
                self._offscreen = None
                self._preview_has_3d = False
                self._preview_dirty = False
                return False

        # Ensure fast full-texture preview even when viewport is in Solid, Wireframe, or Cycles Rendered.
        orig_shading = space.shading.type
        orig_overlays = space.overlay.show_overlays
        changed_shading = False
        try:
            if orig_shading != "MATERIAL":
                space.shading.type = "MATERIAL"
                changed_shading = True
            if orig_overlays:
                space.overlay.show_overlays = False
            with self._offscreen.bind():
                fb = gpu.state.active_framebuffer_get()
                fb.clear(color=(0.0, 0.0, 0.0, 0.0), depth=1.0)
                self._offscreen.draw_view3d(
                    context.scene,
                    context.view_layer,
                    space,
                    region,
                    view_mat,
                    proj_mat,
                    do_color_management=True,
                    draw_background=False,
                )
            self._preview_has_3d = True
            self._preview_dirty = False
            return True
        except Exception:
            log_mod.logger.debug("live 3D loadout preview render skipped", exc_info=True)
            self._preview_has_3d = False
            self._preview_dirty = False
            return False
        finally:
            if orig_overlays:
                try:
                    space.overlay.show_overlays = True
                except Exception:
                    pass
            if changed_shading:
                try:
                    space.shading.type = orig_shading
                except Exception:
                    pass

    def cleanup_icons(self) -> None:
        """Stop background icon extraction and free every temporary icon image & offscreen (0 orphans)."""
        self._free_offscreen()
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
    """Draw the Floating Editorial Noir Visual Asset & Live 3D Loadout Browser."""
    lay = ab.compute_layout(width, height, scale, covered)
    s = lay.scale
    # Softly dim the Blender 3D viewport underneath — zero monolithic box, 4 tightly unified islands.
    p.rect(ab.Rect(0, 0, width, height), COLORS["shade"])

    _draw_header(p, b, lay, now)

    # Island 2: Left-center Gallery island (category sidebar + subtle vertical divider + editorial grid).
    ui_kit.draw_island(p, lay.gallery, s)
    div_x = lay.rail.right + round(7 * s)
    p.rect(
        ab.Rect(div_x, lay.gallery.y + lay.pad, max(1.0, round(s)), max(0.0, lay.gallery.h - 2 * lay.pad)),
        COLORS["rule"],
    )
    _draw_rail(p, b, lay)
    _draw_center(p, b, lay)

    # Island 3: Right Live 3D Loadout Inspector island.
    _draw_inspector(p, b, lay)

    # Island 4: Centered floating 7-slot Loadout Dock tightly below the main islands.
    _draw_loadout_dock(p, b, lay)
    _draw_footer(p, b, lay)

    p.flush()
    gpu.state.blend_set("NONE")
    return lay


def _draw_header(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout, now: float) -> None:
    s, h = lay.scale, lay.header
    ui_kit.draw_island(p, h, s, radius=min(h.h * 0.36, 13 * s))

    # 6 clean editorial navigation tabs: pure white active pill, quiet ghost text for inactive tabs.
    for idx, (tid, trect) in enumerate(lay.tab_rects):
        active = tid == b.tab
        hot = b.hover == ("tab", idx)
        lbl = ab.TAB_LABELS.get(tid, tid.title())
        ui_kit.draw_pill(
            p,
            trect,
            lbl,
            lay.text,
            variant="ghost",
            active=active,
            hot=hot,
            scale=s,
            radius=7 * s,
        )

    # Dark rounded pill search bar with crisp vector magnifying glass.
    placeholder = f"Search {ab.TAB_LABELS.get(b.tab, 'assets').lower()}..."
    search_active = bool(b.query or b.hover[0] == "search")
    ui_kit.draw_search_field(
        p,
        lay.search,
        b.query,
        placeholder,
        lay.small,
        focused=search_active,
        caret_visible=search_active and (now % 1.0 < 0.6),
        scale=s,
    )

    # Top-bar Copy CS2L1 & Paste pills (always 1-click from every tab).
    ui_kit.draw_pill(
        p,
        lay.header_copy_btn,
        "Copy CS2L1",
        lay.small,
        variant="sec",
        hot=b.hover[0] == "header_copy",
        scale=s,
        radius=7 * s,
    )
    ui_kit.draw_pill(
        p,
        lay.header_paste_btn,
        "Paste",
        lay.small,
        variant="sec",
        hot=b.hover[0] == "header_paste",
        scale=s,
        radius=7 * s,
    )

    # Minimal crisp close button.
    ui_kit.draw_close_button(p, lay.close, hot=b.hover[0] == "close", scale=s)


def _draw_rail(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, view = lay.scale, lay.rail
    has_bar = ab.thumb(view, len(b.categories) * lay.row, b.rail_scroll, s) is not None
    right_pad = (ab.SCROLLBAR_GRAB + 3) * s if has_bar else 2 * s
    with p.clipped(view):
        for idx, node in enumerate(b.categories):
            r = ab.rail_row_rect(view, lay.row, b.rail_scroll, idx)
            if r.top < view.y or r.y > view.top:
                continue
            active = node.key == b.category
            row_pill = ab.Rect(r.x, r.y + 2 * s, max(12.0, r.w - right_pad), max(4.0, r.h - 4 * s))
            if active:
                p.rect(row_pill, COLORS["selected"], 7 * s)
            elif b.hover == ("rail", idx):
                p.rect(row_pill, COLORS["hover"], 7 * s)
            count = b.counts.get(node.key, 0)
            if b.tab == ab.TAB_LOADOUT and node.key == "active":
                num = f"{count}/{len(b.loadout_slots)}"
            else:
                num = f"{count:,}"
            pill_left = ui_kit.draw_count_pill(
                p,
                row_pill.right - 7 * s,
                r.y + r.h * 0.5,
                num,
                max(8, round(lay.small * 0.92)),
                active=active,
                scale=s,
            )
            tx = row_pill.x + 10 * s
            room = max(12.0, pill_left - 8 * s - tx)
            txt_col = COLORS["selected-text"] if active else (COLORS["text"] if count else COLORS["dim"])
            p.text(
                tx,
                _baseline(r, lay.text),
                p.fit(node.label, lay.text, room),
                lay.text,
                txt_col,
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
    hot = b.hover[0] == f"{name}_bar" or (b.dragging is not None and b.dragging[0] == name)
    ui_kit.draw_scrollbar(p, ab.Rect(view.right - 8 * lay.scale, view.y, 8 * lay.scale, view.h), bar, hot=hot, scale=lay.scale)


def _draw_center(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s = lay.scale

    # Center toolbar (clean minimal pills inside the gallery island).
    if b.tab == ab.TAB_LOADOUT:
        ui_kit.draw_pill(p, lay.copy_code_btn, "Copy Code (CS2L1)", lay.small, variant="sec", hot=b.hover[0] == "copy_code", scale=s)
        ui_kit.draw_pill(p, lay.paste_code_btn, "Paste Code", lay.small, variant="sec", hot=b.hover[0] == "paste_code", scale=s)
        ui_kit.draw_pill(p, lay.save_preset_btn, "Save Preset", lay.small, variant="sec", hot=b.hover[0] == "save_preset", scale=s)
        ui_kit.draw_pill(
            p,
            lay.load_preset_btn,
            "Load Preset" if b.loadout_mode == "presets" else "Presets",
            lay.small,
            variant="sec",
            active=(b.loadout_mode == "presets"),
            hot=b.hover[0] == "load_preset",
            scale=s,
        )
    elif b.tab == ab.TAB_WEAPONS:
        ui_kit.draw_pill(
            p,
            lay.skins_toggle,
            "Skins: ON" if b.skins_mode else "Skins: OFF",
            lay.small,
            variant="chip",
            active=b.skins_mode,
            hot=b.hover[0] == "skins_toggle",
            scale=s,
            radius=lay.skins_toggle.h * 0.5,
        )
        if b.skins_mode and b.active_weapon_key:
            wlabel = _weapon_title(b.sess, b.active_weapon_key)
            ui_kit.draw_pill(
                p,
                lay.weapon_filter_toggle,
                f"Active: {wlabel}" if b.weapon_filter_only else f"Filter: {wlabel}",
                lay.small,
                variant="chip",
                active=b.weapon_filter_only,
                hot=b.hover[0] == "weapon_filter_toggle",
                scale=s,
                radius=lay.weapon_filter_toggle.h * 0.5,
            )
        count_txt = f"{len(b.visible):,} {'skins' if b.skins_mode else 'weapons'}"
        cw = p.width(count_txt, lay.small)
        p.text(lay.toolbar.right - cw - 4 * s, _baseline(lay.toolbar, lay.small), count_txt, lay.small, COLORS["dim"])
    else:
        tab_lbl = ab.TAB_LABELS.get(b.tab, b.tab.title())
        summary = f"{tab_lbl} · {len(b.visible):,} shown"
        p.text(lay.toolbar.x + 2 * s, _baseline(lay.toolbar, lay.small), summary, lay.small, COLORS["dim"])

    # Center content: either Loadout Inventory Board or Scrollable Editorial Icon Grid.
    if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
        _draw_loadout_board(p, b, lay)
    else:
        _draw_icon_grid(p, b, lay)


def _draw_loadout_board(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, view = lay.scale, lay.grid
    rects = ab.loadout_slot_rects(lay, b.loadout_slots, b.grid_scroll)
    icon_draws: list[tuple[ab.Rect, Any]] = []

    with p.clipped(view):
        for idx, (slot, (card, hold_btn)) in enumerate(zip(b.loadout_slots, rects)):
            if card.top < view.y or card.y > view.top:
                continue
            selected = idx == b.selected_slot
            hovered = b.hover == ("slot", idx)
            if selected:
                ui_kit.draw_bordered_rect(p, card, COLORS["card-sel"], COLORS["card-sel-border"], 9 * s, max(1.5, round(1.5 * s)))
            elif hovered:
                fill = COLORS["card-hover"] if slot.occupied else COLORS["slot-empty-hover"]
                ui_kit.draw_bordered_rect(p, card, fill, COLORS["card-hover-border"], 9 * s, max(1.0, round(s)))
            elif slot.occupied:
                p.rect(card, COLORS["card-bg"], 9 * s)
            else:
                ui_kit.draw_bordered_rect(p, card, COLORS["slot-empty-bg"], COLORS["slot-empty-border"], 9 * s, max(1.0, round(s)))

            # Thumbnail well on the left side of the slot card.
            icon_s = card.h - 16 * s
            icon_box = ab.Rect(card.x + 10 * s, card.y + 8 * s, icon_s * 1.25, icon_s)
            tex = b.icon_texture(slot.icon_vtex, priority=True) if slot.icon_vtex else None
            if tex is not None:
                p.rect(icon_box, COLORS["card-well"], 7 * s)
                icon_draws.append((icon_box, tex))
            else:
                ui_kit.draw_bordered_rect(p, icon_box, COLORS["slot-well-empty"], COLORS["slot-well-border"], 7 * s, max(1.0, round(s)))
                tag = ab.slot_placeholder_tag(slot.slot_id)
                tw = p.width(tag, lay.small)
                p.text(
                    icon_box.x + (icon_box.w - tw) * 0.5,
                    _baseline(icon_box, lay.small),
                    tag,
                    lay.small,
                    COLORS["faint"],
                )

            tx = icon_box.right + 12 * s
            right_limit = (hold_btn.x - 8 * s) if hold_btn.w > 0 else (card.right - 12 * s)
            room = max(20.0, right_limit - tx)

            # Slot eyebrow with clean colored dot.
            ui_kit.draw_dot(p, tx + 3.5 * s, card.top - 15 * s, (*slot.accent_rgb, 1.0 if slot.occupied else 0.40), s, 3.0)
            p.text(tx + 10 * s, card.top - 19 * s, p.fit(slot.label, lay.small, max(12.0, room - 10 * s)), lay.small, COLORS["dim"])

            if slot.is_held and slot.occupied:
                badge = "In Hands"
                bw_px = p.width(badge, lay.small) + 18 * s
                br = ab.Rect(card.right - bw_px - 10 * s, card.top - 25 * s, bw_px, 18 * s)
                ui_kit.draw_bordered_rect(p, br, COLORS["equipped-bg"], COLORS["equipped-border"], br.h * 0.5, max(1.0, round(s)))
                ui_kit.draw_dot(p, br.x + 7 * s, br.y + br.h * 0.5, COLORS["live-dot"], s, 2.5)
                p.text(br.x + 13 * s, _baseline(br, lay.small), badge, lay.small, COLORS["equipped-text"])
            elif not slot.occupied and hold_btn.w <= 0 and ab.slot_target_tab(slot.slot_id):
                badge = "+ Pick"
                bw_px = p.width(badge, lay.small) + 16 * s
                br = ab.Rect(card.right - bw_px - 10 * s, card.y + 10 * s, bw_px, 22 * s)
                ui_kit.draw_pill(p, br, badge, lay.small, variant="sec", hot=hovered, scale=s, radius=br.h * 0.5)

            p.text(tx, card.top - 44 * s, p.fit(slot.title, lay.title - 1 * s, room), lay.title - 1 * s, COLORS["text"] if slot.occupied else COLORS["dim"])
            if slot.subtitle:
                p.text(tx, card.top - 64 * s, p.fit(slot.subtitle, lay.small, room), lay.small, COLORS["dim"] if slot.occupied else COLORS["faint"])

            if hold_btn.w > 0:
                hot_btn = b.hover == ("slot_hold", idx)
                btn_lbl = "Hold" if slot.holster_slot else ("Equip" if not slot.occupied else "Hold C4")
                ui_kit.draw_pill(p, hold_btn, btn_lbl, lay.small, variant="sec", hot=hot_btn, scale=s, radius=6 * s)

        if icon_draws:
            p.flush()
            for box, tex in icon_draws:
                _draw_icon_fitted(box, tex, pad=4.0 * s)

    total_h = ab.loadout_total_height(lay, len(b.loadout_slots))
    _draw_scrollbar(p, b, lay, "grid", view, total_h, b.grid_scroll)


def _draw_icon_grid(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, view = lay.scale, lay.grid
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
            card_rad = ut.CARD_RADIUS * s
            eyebrow_sz = max(8, round(lay.small * 0.92))
            name_sz = max(10, round(lay.text * 0.98))
            rar_sz = max(8, round(lay.small * 0.90))

            for idx in range(start_idx, end_idx):
                card = ab.grid_card_rect(lay, idx, b.grid_scroll)
                if card.top < view.y or card.y > view.top:
                    continue
                item = b.visible[idx]
                selected = idx == b.focus
                hovered = b.hover == ("card", idx)

                # Borderless editorial Noir card: pure white rim ONLY when selected; soft dark lift on hover.
                if selected:
                    ui_kit.draw_bordered_rect(p, card, COLORS["card-sel"], COLORS["card-sel-border"], card_rad, max(1.5, round(1.5 * s)))
                elif hovered:
                    ui_kit.draw_bordered_rect(p, card, COLORS["card-hover"], COLORS["card-hover-border"], card_rad, max(1.0, round(s)))
                else:
                    p.rect(card, COLORS["card-bg"], card_rad)

                # Clean editorial card layout: generous unobstructed icon well above 3-line footer.
                footer_h = round(50 * s)
                icon_pad_top = round(10 * s)
                is_equipped = ab.is_item_equipped(item, b.loadout_slots)
                if is_equipped and card.w >= 86 * s:
                    eq_txt = "Equipped"
                    eq_sz = max(8, round(lay.small * 0.88))
                    eq_h = round(17 * s)
                    eq_w = min(card.w * 0.56, p.width(eq_txt, eq_sz) + 18 * s)
                    eq_r = ab.Rect(card.x + 8 * s, card.top - eq_h - 8 * s, eq_w, eq_h)
                    ui_kit.draw_bordered_rect(p, eq_r, COLORS["equipped-bg"], COLORS["equipped-border"], eq_h * 0.5, max(1.0, round(s)))
                    ui_kit.draw_dot(p, eq_r.x + 7 * s, eq_r.y + eq_h * 0.5, COLORS["live-dot"], s, 2.4)
                    p.text(eq_r.x + 13 * s, _baseline(eq_r, eq_sz), p.fit(eq_txt, eq_sz, eq_w - 16 * s), eq_sz, COLORS["equipped-text"])
                    icon_pad_top = round(26 * s)

                icon_stage = ab.Rect(
                    card.x + 10 * s,
                    card.y + footer_h,
                    max(1.0, card.w - 20 * s),
                    max(1.0, card.h - footer_h - icon_pad_top),
                )
                tex = b.icon_texture(item.icon_vtex, priority=True) if item.icon_vtex else None
                if tex is not None:
                    icon_draws.append((icon_stage, tex))
                else:
                    initials = "".join(w[:1] for w in item.title.split()[:2]).upper() or "?"
                    iw = p.width(initials, lay.title)
                    p.text(
                        icon_stage.x + (icon_stage.w - iw) * 0.5,
                        _baseline(icon_stage, lay.title),
                        initials,
                        lay.title,
                        COLORS["faint"],
                    )

                # Editorial 3-part metadata: dim eyebrow, bright skin/item title, crisp colored rarity dot + label.
                fallback_eb = item.side if item.tab == ab.TAB_AGENTS else (
                    str(item.payload.get("family_label") or "") if item.tab == ab.TAB_GLOVES else ""
                )
                eyebrow, main_title = ab.split_card_title(item.title, fallback_eb)
                tx = card.x + 11 * s
                tw_room = max(16.0, card.w - 22 * s)
                if eyebrow:
                    p.text(tx, card.y + 37 * s, p.fit(eyebrow, eyebrow_sz, tw_room), eyebrow_sz, COLORS["dim"])
                    p.text(tx, card.y + 21 * s, p.fit(main_title, name_sz, tw_room), name_sz, COLORS["text"])
                else:
                    p.text(tx, card.y + 25 * s, p.fit(main_title, name_sz, tw_room), name_sz, COLORS["text"])

                # Crisp colored dot + clean rarity / category word (zero noisy boxes over icons).
                dot_y = card.y + 10.5 * s
                ui_kit.draw_dot(p, tx + 3.2 * s, dot_y, item.accent_rgb, s, 3.0)
                sub_lbl = item.subtitle or ab.item_badge(item).title()
                if sub_lbl:
                    p.text(
                        tx + 10 * s,
                        card.y + 6.5 * s,
                        p.fit(sub_lbl, rar_sz, max(12.0, tw_room - 10 * s)),
                        rar_sz,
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
                _draw_icon_fitted(box, tex, pad=3.0 * s)

    _draw_scrollbar(p, b, lay, "grid", view, total_h, b.grid_scroll)


def _draw_slider(
    p: clip_browser.Painter,
    r: ab.Rect,
    value_box: ab.Rect,
    label: str,
    value_text: str,
    fraction: float,
    lay: ab.AssetLayout,
    *,
    hot: bool = False,
    value_hot: bool = False,
    editing: bool = False,
    edit_replace: bool = False,
) -> None:
    """Editorial Noir slider: label + clickable inline numeric pill above a slim circular-thumb track."""
    s = lay.scale
    frac = min(1.0, max(0.0, float(fraction)))
    # Top label vertically aligned with the clickable right-aligned numeric pill.
    lbl_y = _baseline(value_box, lay.small)
    p.text(r.x, lbl_y, label, lay.small, COLORS["text"] if editing else COLORS["dim"])

    # Clickable numeric value pill (click to type exact Wear / Seed).
    if editing:
        bg = COLORS["card-sel"]
        bd = COLORS["card-sel-border"]
        bw = max(1.2, round(1.2 * s))
    elif value_hot:
        bg = COLORS["btn-sec-hot"]
        bd = COLORS["card-hover-border"]
        bw = max(1.0, round(s))
    else:
        bg = COLORS["field"]
        bd = COLORS["field-border"]
        bw = max(1.0, round(s))
    ui_kit.draw_bordered_rect(p, value_box, bg, bd, 5.0 * s, bw)

    pad_x = 5.0 * s
    disp = value_text
    inner_w = max(8.0, value_box.w - 2.0 * pad_x)
    vw = p.width(disp, lay.small, mono=True)
    if vw > inner_w:
        disp = p.fit(disp, lay.small, inner_w, mono=True)
        vw = p.width(disp, lay.small, mono=True)
    tx = value_box.right - pad_x - vw
    if editing and edit_replace and disp:
        # Subtle selection highlight showing next typed digit replaces the whole number.
        sel_r = ab.Rect(max(value_box.x + 2 * s, tx - 2 * s), value_box.y + 2 * s, min(value_box.w - 4 * s, vw + 4 * s), max(2.0, value_box.h - 4 * s))
        p.rect(sel_r, (1.0, 1.0, 1.0, 0.16), 3.0 * s)
    p.text(tx, lbl_y, disp, lay.small, COLORS["text"], mono=True)
    if editing and not edit_replace:
        cx = min(value_box.right - 3 * s, tx + vw + 1.5 * s)
        caret_h = max(8.0 * s, value_box.h - 6.0 * s)
        p.rect(ab.Rect(cx, value_box.y + (value_box.h - caret_h) * 0.5, max(1.0, round(1.2 * s)), caret_h), COLORS["text"])

    # Bottom slim circular-thumb track.
    track_h = max(11.0 * s, value_box.y - r.y)
    track_r = ab.Rect(r.x, r.y, r.w, track_h)
    ui_kit.draw_slider(p, track_r, frac, s, hot=hot, dragging=hot)


def _draw_loadout_dock(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    """Draw the centered floating 7-slot Loadout Dock island directly below the main islands."""
    s, dock = lay.scale, lay.dock
    if dock.w <= 0 or dock.h <= 0:
        return
    ui_kit.draw_island(p, dock, s, radius=13 * s)

    tile_lbl_sz = max(8, round(lay.small * 0.88))
    dock_icons: list[tuple[ab.Rect, Any]] = []
    for idx, (slot, trect) in enumerate(zip(b.loadout_slots, lay.dock_slots)):
        hovered = b.hover == ("dock_slot", idx)
        selected = b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active" and idx == b.selected_slot
        is_held = slot.is_held and slot.occupied
        if selected or is_held:
            ui_kit.draw_bordered_rect(p, trect, COLORS["card-sel"], COLORS["card-sel-border"], ut.DOCK_TILE_RADIUS * s, max(1.4, round(1.4 * s)))
        elif hovered:
            ui_kit.draw_bordered_rect(p, trect, COLORS["dock-tile-hot"], COLORS["card-hover-border"], ut.DOCK_TILE_RADIUS * s, max(1.0, round(s)))
        elif slot.occupied:
            p.rect(trect, COLORS["dock-tile"], ut.DOCK_TILE_RADIUS * s)
        else:
            ui_kit.draw_bordered_rect(p, trect, COLORS["slot-empty-bg"], COLORS["slot-empty-border"], ut.DOCK_TILE_RADIUS * s, max(1.0, round(s)))

        # Bottom label with crisp colored rarity/side dot beside it.
        short_lbl = ab.dock_slot_short_title(slot)
        dot_space = 8.5 * s
        fitted = p.fit(short_lbl, tile_lbl_sz, max(10.0, trect.w - 8 * s - dot_space))
        lw = p.width(fitted, tile_lbl_sz)
        total_w = lw + dot_space
        start_x = trect.x + (trect.w - total_w) * 0.5
        dot_alpha = 1.0 if slot.occupied else 0.35
        ui_kit.draw_dot(p, start_x + 2.5 * s, trect.y + 8.5 * s, (*slot.accent_rgb, dot_alpha), s, 2.5)
        p.text(
            start_x + dot_space,
            trect.y + 4.5 * s,
            fitted,
            tile_lbl_sz,
            COLORS["text"] if (slot.occupied or hovered) else COLORS["faint"],
        )

        # Upper clean icon well.
        lbl_band = round(17 * s)
        icon_box = ab.Rect(trect.x + 4 * s, trect.y + lbl_band, max(1.0, trect.w - 8 * s), max(1.0, trect.h - lbl_band - 4 * s))
        tex = b.icon_texture(slot.icon_vtex, priority=True) if slot.icon_vtex else None
        if tex is not None:
            dock_icons.append((icon_box, tex))
        else:
            tag = ab.slot_placeholder_tag(slot.slot_id)
            tag_sz = max(8, round(lay.small * 0.85))
            tw = p.width(tag, tag_sz)
            p.text(
                icon_box.x + (icon_box.w - tw) * 0.5,
                _baseline(icon_box, tag_sz),
                tag,
                tag_sz,
                COLORS["dim"] if slot.occupied else COLORS["faint"],
            )

    if dock_icons:
        p.flush()
        for box, tex in dock_icons:
            _draw_icon_fitted(box, tex, pad=2.0 * s)


def _draw_inspector(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, pane, stage, meta = lay.scale, lay.inspector, lay.stage, lay.meta
    ui_kit.draw_island(p, pane, s)

    # Resolve currently inspected item or Loadout Slot.
    title = ""
    subtitle = ""
    detail_line = ""
    vtex = ""
    accent = ab.DEFAULT_ACCENT_RGB
    has_sel = False
    empty_slot_tag = ""
    fallback_eb = ""

    if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
        if 0 <= b.selected_slot < len(b.loadout_slots):
            sl = b.loadout_slots[b.selected_slot]
            title = sl.title
            subtitle = sl.label
            detail_line = sl.subtitle
            vtex = sl.icon_vtex
            accent = sl.accent_rgb
            has_sel = True
            if not sl.occupied and not vtex:
                empty_slot_tag = ab.slot_placeholder_tag(sl.slot_id)
    elif b.shown is not None:
        item = b.shown
        title = item.title
        subtitle = item.subtitle
        vtex = item.icon_vtex
        accent = item.accent_rgb
        has_sel = True
        pl = item.payload
        if item.tab == ab.TAB_AGENTS:
            fallback_eb = item.side
        elif pl.get("kind") == "glove":
            fallback_eb = str(pl.get("family_label") or "")
        if pl.get("kind") == "skin":
            detail_line = f"Wear {pl.get('wear_min', 0.0):.2f}–{pl.get('wear_max', 1.0):.2f} · Kit #{pl.get('kit_id', 0)}"
        elif pl.get("kind") == "glove":
            detail_line = f"{pl.get('family_label', '')} · Kit #{pl.get('kit_id', 0)}"
        elif pl.get("kind") == "sticker":
            detail_line = f"{pl.get('finish_type', 'Paper')} · Sticker #{pl.get('sticker_id', 0)}"
        elif pl.get("kind") == "charm":
            detail_line = f"{pl.get('collection', '')} · Charm #{pl.get('charm_id', 0)}"
        elif pl.get("agent_key"):
            detail_line = f"Side: {item.side} · {pl.get('agent_key', '')}"
        elif pl.get("weapon_key"):
            detail_line = f"Holster: {str(pl.get('holster_slot', 'primary')).title()} · {pl.get('weapon_key', '')}"
        elif pl.get("preset_name"):
            detail_line = "Saved Loadout Preset · Click Load Preset to apply"

    show_live_3d = (
        b.preview_mode == "3d"
        and b._preview_has_3d
        and b._offscreen is not None
        and stage.w > 0
        and stage.h > 0
    )

    top_clear = round(32 * s) if stage.h >= 64 * s else 0.0
    bot_clear = round(18 * s) if stage.h >= 120 * s else round(6 * s)
    stage_content = ab.Rect(
        stage.x + max(1.0, round(s)),
        stage.y + bot_clear,
        max(1.0, stage.w - 2.0 * max(1.0, round(s))),
        max(1.0, stage.h - top_clear - bot_clear),
    )

    if show_live_3d:
        # Pure-black (#000000), zero-grid, zero-vignette Live 3D Loadout Preview.
        ui_kit.draw_stage(p, stage, s)
        p.flush()
        _draw_live_texture_fitted(stage_content, b._offscreen.texture_color, pad=2.0 * s)

        if stage.h >= 120 * s:
            hint = "Drag orbit · Scroll zoom · 2x reset"
            hsz = max(8, round(lay.small * 0.85))
            hw = p.width(hint, hsz)
            if hw < stage.w - 16 * s:
                p.text(
                    stage.right - hw - 10 * s,
                    stage.y + 6 * s,
                    hint,
                    hsz,
                    COLORS["dim"] if b.hover[0] == "stage" else COLORS["faint"],
                )
    elif has_sel:
        tex = b.icon_texture(vtex, priority=True) if vtex else None
        if tex is not None:
            ui_kit.draw_stage(p, stage, s)
            p.flush()
            _draw_icon_fitted(stage_content, tex, pad=12.0 * s)
        elif empty_slot_tag:
            ui_kit.draw_bordered_rect(p, stage, COLORS["slot-well-empty"], COLORS["slot-well-border"], ut.STAGE_RADIUS * s, max(1.0, round(s)))
            tw = p.width(empty_slot_tag, lay.title)
            p.text(stage.x + (stage.w - tw) * 0.5, _baseline(stage, lay.title) + 8 * s, empty_slot_tag, lay.title, COLORS["dim"])
            hint = "Click below to pick from showcase"
            hw = p.width(hint, lay.small)
            p.text(stage.x + (stage.w - hw) * 0.5, _baseline(stage, lay.small) - 12 * s, hint, lay.small, COLORS["faint"])
        else:
            ui_kit.draw_stage(p, stage, s)
            status = "Loading CS2 icon..." if (vtex and b.worker is not None and not b.worker.has_failed(vtex)) else "No preview icon"
            sw = p.width(status, lay.small)
            p.text(stage.x + (stage.w - sw) * 0.5, _baseline(stage, lay.small), status, lay.small, COLORS["dim"])
    else:
        ui_kit.draw_stage(p, stage, s)
        msg = "Import an agent for Live 3D Preview"
        mw = p.width(msg, lay.small)
        p.text(stage.x + (stage.w - mw) * 0.5, _baseline(stage, lay.small), msg, lay.small, COLORS["dim"])

    # Overlay floating `● LIVE 3D` status chip + pure-white segmented `3D | Icon` toggle.
    if stage.h >= 64 * s:
        p_sz = max(8, round(lay.small * 0.88))
        if stage.w >= 170 * s:
            ui_kit.draw_live_badge(
                p,
                stage.x + 9 * s,
                lay.preview_3d_btn.y + 1 * s,
                "LIVE 3D LOADOUT" if show_live_3d else "ITEM PREVIEW",
                p_sz,
                s,
                live=show_live_3d,
            )

        is_3d = b.preview_mode == "3d"
        ui_kit.draw_pill(
            p,
            lay.preview_3d_btn,
            "3D",
            p_sz,
            variant="sec",
            active=is_3d,
            hot=b.hover[0] == "preview_3d",
            scale=s,
            radius=6 * s,
        )
        ui_kit.draw_pill(
            p,
            lay.preview_icon_btn,
            "Icon",
            p_sz,
            variant="sec",
            active=not is_3d,
            hot=b.hover[0] == "preview_icon",
            scale=s,
            radius=6 * s,
        )

    # Bold editorial metadata block snug below the preview stage.
    if has_sel and meta.h >= 18 * s:
        eyebrow, main_title = ab.split_card_title(title, fallback_eb)
        hero_sz = round(lay.title + 3 * s)
        y = meta.top - lay.small
        if eyebrow:
            p.text(meta.x, y, p.fit(eyebrow, lay.small, meta.w), lay.small, COLORS["dim"])
            y -= hero_sz + 3 * s
        else:
            y = meta.top - hero_sz
        p.text(meta.x, y, p.fit(main_title, hero_sz, meta.w), hero_sz, COLORS["text"])
        y -= 17 * s
        if y >= meta.y - 2 * s:
            ui_kit.draw_dot(p, meta.x + 3.5 * s, y + lay.small * 0.36, accent, s, 3.2)
            meta_line = f"{subtitle}  ·  {detail_line}" if (subtitle and detail_line) else (subtitle or detail_line)
            p.text(meta.x + 11 * s, y, p.fit(meta_line, lay.small, max(12.0, meta.w - 11 * s)), lay.small, COLORS["dim"])
    elif show_live_3d and meta.h >= 18 * s and b.loadout_slots:
        agent_sl = b.loadout_slots[0]
        held_sl = next((sl for sl in b.loadout_slots if sl.slot_id == "held"), None)
        glv_sl = next((sl for sl in b.loadout_slots if sl.slot_id == "gloves"), None)
        hero_sz = round(lay.title + 2 * s)
        y = meta.top - hero_sz
        p.text(meta.x, y, p.fit(agent_sl.title, hero_sz, meta.w), hero_sz, COLORS["text"])
        y -= 18 * s
        parts = []
        if held_sl is not None and held_sl.occupied:
            parts.append(held_sl.title)
        if glv_sl is not None and glv_sl.occupied:
            parts.append(glv_sl.title)
        if parts and y >= meta.y:
            p.text(meta.x, y, p.fit(" · ".join(parts), lay.small, meta.w), lay.small, COLORS["dim"])

    # Slim circular-thumb pure-white Wear / Seed sliders with clickable inline numeric inputs.
    if b.show_sliders():
        wear_label = "Scrape" if b.tab == ab.TAB_STICKERS else "Wear"
        wear_editing = b.editing_field == "wear"
        wear_text = b.edit_buffer if wear_editing else ab.format_wear_value(b.wear)
        _draw_slider(
            p,
            lay.wear_slider,
            lay.wear_value_box,
            wear_label,
            wear_text,
            b.wear,
            lay,
            hot=b.hover[0] == "wear_slider" or (b.dragging is not None and b.dragging[0] == "wear"),
            value_hot=b.hover[0] == "wear_input",
            editing=wear_editing,
            edit_replace=b.edit_replace,
        )
        seed_label = "Pattern" if b.tab == ab.TAB_CHARMS else "Seed"
        smax = max(1, b.seed_max())
        seed_val = max(0, min(int(b.seed), smax))
        seed_editing = b.editing_field == "seed"
        seed_text = b.edit_buffer if seed_editing else str(seed_val)
        _draw_slider(
            p,
            lay.seed_slider,
            lay.seed_value_box,
            seed_label,
            seed_text,
            seed_val / float(smax),
            lay,
            hot=b.hover[0] == "seed_slider" or (b.dragging is not None and b.dragging[0] == "seed"),
            value_hot=b.hover[0] == "seed_input",
            editing=seed_editing,
            edit_replace=b.edit_replace,
        )

    # Bottom action buttons: matte dark Secondary + crisp pure-white Primary CTA.
    sec_lbl = b.secondary_label()
    pri_lbl = b.primary_label()
    pri_hot = b.hover[0] == "primary_btn"
    if sec_lbl:
        ui_kit.draw_pill(p, lay.secondary_btn, sec_lbl, lay.text, variant="sec", hot=b.hover[0] == "secondary_btn", scale=s, radius=8 * s)
        ui_kit.draw_pill(p, lay.primary_btn, pri_lbl, lay.text, variant="primary", hot=pri_hot, scale=s, radius=8 * s)
    else:
        full_pri = ab.Rect(lay.secondary_btn.x, lay.primary_btn.y, lay.primary_btn.right - lay.secondary_btn.x, lay.primary_btn.h)
        ui_kit.draw_pill(p, full_pri, pri_lbl, lay.text, variant="primary", hot=pri_hot, scale=s, radius=8 * s)


def _draw_footer(p: clip_browser.Painter, b: AssetBrowser, lay: ab.AssetLayout) -> None:
    s, f = lay.scale, lay.footer
    if b.editing_field:
        fname = (
            ("Scrape" if b.tab == ab.TAB_STICKERS else "Wear")
            if b.editing_field == "wear"
            else ("Pattern" if b.tab == ab.TAB_CHARMS else "Seed")
        )
        other = (
            ("Pattern" if b.tab == ab.TAB_CHARMS else "Seed")
            if b.editing_field == "wear"
            else ("Scrape" if b.tab == ab.TAB_STICKERS else "Wear")
        )
        tip = f"Typing {fname} · Enter to confirm · Tab for {other} · Esc to cancel"
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(tip, lay.small, f.w * 0.64), lay.small, COLORS["text"])
    elif b.message:
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(b.message, lay.small, f.w * 0.64), lay.small, COLORS["warn"])
    elif b.hover[0] == "wear_input":
        lbl = "Scrape" if b.tab == ab.TAB_STICKERS else "Wear"
        tip = f"Click to type exact {lbl} value (0.000–1.000)"
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(tip, lay.small, f.w * 0.64), lay.small, COLORS["text"])
    elif b.hover[0] == "seed_input":
        lbl = "Pattern" if b.tab == ab.TAB_CHARMS else "Seed"
        tip = f"Click to type exact {lbl} value (0–{b.seed_max()})"
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(tip, lay.small, f.w * 0.64), lay.small, COLORS["text"])
    elif b.hover[0] == "dock_slot" and 0 <= b.hover[1] < len(b.loadout_slots):
        sl = b.loadout_slots[b.hover[1]]
        if sl.can_hold and sl.holster_slot and sl.occupied:
            tip = f"{sl.label}: {sl.title} — click to swap into hands"
        elif sl.slot_id == "gear":
            tip = f"{sl.label}: {sl.title} — click to equip Defuse Kit / C4"
        elif sl.occupied:
            tip = f"{sl.label}: {sl.title} — click to change"
        else:
            tip = f"{sl.label}: Empty — click to pick from showcase"
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(tip, lay.small, f.w * 0.64), lay.small, COLORS["text"])
    else:
        hint = "Double-click or Enter to apply · Drag 3D stage to orbit · Click Loadout Dock to swap"
        p.text(f.x + 6 * s, _baseline(f, lay.small), p.fit(hint, lay.small, f.w * 0.64), lay.small, COLORS["hint"])
    keys = "1-6 Tabs · Arrows · Enter · Esc"
    p.text(f.right - 6 * s - p.width(keys, lay.small), _baseline(f, lay.small), keys, lay.small, COLORS["hint"])


# --------------------------------------------------------------------------- #
# Action Dispatchers
# --------------------------------------------------------------------------- #


def _sync_n_panel(context: bpy.types.Context) -> None:
    """Sync the N-panel controls to scene changes performed inside the asset browser."""
    try:
        from . import _fill_clips, _sync_to_scene

        _fill_clips(context)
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


def _finish_slot_pick(
    context: bpy.types.Context,
    b: AssetBrowser,
    default_slot_id: str,
    *,
    always_return_if_rig: bool = False,
) -> None:
    """Refresh live scene state (and 3D preview), returning to Loadout only when picking a Loadout slot."""
    should_return = bool(b.return_to_loadout) or (
        always_return_if_rig and importer.find_character_rig(context) is not None
    )
    if should_return:
        slot_id = b.return_slot_id or default_slot_id
        b.return_to_loadout = False
        b.return_slot_id = ""
        b.loadout_mode = "active"
        b.switch_tab(ab.TAB_LOADOUT, reset_query=True)
        b.refresh_scene_state(context)
        idx = next((i for i, sl in enumerate(b.loadout_slots) if sl.slot_id == slot_id), 0)
        b.selected_slot = idx if b.loadout_slots else -1
    else:
        b.return_slot_id = ""
        b.refresh_scene_state(context)
    _sync_n_panel(context)


def _run_primary_action(context: bpy.types.Context, b: AssetBrowser) -> bool:
    """Execute the primary inspector action for the currently selected item or loadout slot."""
    try:
        sess = b.sess if b.sess is not None else session.get()

        if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
            if 0 <= b.selected_slot < len(b.loadout_slots):
                sl = b.loadout_slots[b.selected_slot]
                if sl.can_hold and sl.holster_slot and sl.occupied:
                    b.message = swap_held_weapon(context, sl.holster_slot, instance_id=sl.instance_id, sess=sess)
                    b.refresh_scene_state(context)
                    _sync_n_panel(context)
                    return True
                if sl.slot_id == "gear":
                    b.message = _equip_gear_slot(context, sess)
                    b.refresh_scene_state(context)
                    _sync_n_panel(context)
                    return True
                if b.open_slot_picker(context, sl):
                    return True
            pname = _auto_preset_name(context, sess)
            preset = loadouts.capture_preset(context, sess, pname)
            loadouts.preset_store().save(preset)
            b.refresh_presets()
            b.refresh_scene_state(context)
            b.message = f"Saved loadout preset: {pname}"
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
            armature = importer.import_agent(context, sess, agent)
            wm = getattr(context, "window_manager", None)
            if wm is not None and bool(getattr(wm, "cs2rig_auto_rig", True)):
                rig_mod.build(armature)
            b.preview_mode = "3d"
            b.message = f"Imported agent: {item.title}"
            _finish_slot_pick(context, b, "agent", always_return_if_rig=False)
            return True

        if b.tab == ab.TAB_WEAPONS:
            wkey = str(pl.get("weapon_key", ""))
            weapon = sess.weapon_by_key(wkey)
            if weapon is None:
                b.message = f"Weapon '{wkey}' is not available."
                return False
            target_hslot = b.pending_holster_slot()
            if target_hslot:
                return _holster_weapon_action(context, sess, b, item, weapon, slot_override=target_hslot)
            return _hold_weapon_action(context, sess, b, item, weapon)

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
            _finish_slot_pick(context, b, "gloves")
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
            _finish_slot_pick(context, b, "held", always_return_if_rig=False)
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
            _finish_slot_pick(context, b, "held")
            return True

        return False
    except Exception as exc:
        log_mod.logger.exception("asset browser primary action failed")
        b.message = str(exc).splitlines()[0] if str(exc) else "Action failed."
        return False


def _hold_weapon_action(
    context: bpy.types.Context,
    sess,
    b: AssetBrowser,
    item: ab.AssetItem,
    weapon,
) -> bool:
    """Equip `weapon` in the agent's hands (or standalone) and optionally apply the selected skin."""
    pl = item.payload
    wkey = str(pl.get("weapon_key", weapon.key))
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
    else:
        rig = importer.find_character_rig(context)
        if rig is not None:
            importer.attach_weapon(context, sess, rig, weapon)
            b.message = f"Agent is now holding {item.title}"
        else:
            importer.import_weapon(context, sess, weapon)
            b.message = f"Imported standalone {item.title}"
    _finish_slot_pick(context, b, "held")
    return True


def _holster_weapon_action(
    context: bpy.types.Context,
    sess,
    b: AssetBrowser,
    item: ab.AssetItem,
    weapon,
    *,
    slot_override: str = "",
) -> bool:
    """Holster `weapon` onto the agent's back/hip/belt slot and optionally apply the selected skin."""
    agent = importer.find_agent_armature(context)
    if agent is None:
        b.message = "Import a third-person agent first to holster a weapon."
        return False
    pl = item.payload
    wkey = str(pl.get("weapon_key", weapon.key))
    hslot = slot_override or str(pl.get("holster_slot", ab.natural_holster_slot(wkey, getattr(weapon, "kind", ""))))
    loc = _HOLSTER_SLOT_LABELS.get(hslot, hslot.title())
    holstered = attachments.holster_weapon_root(sess, context, agent, weapon, hslot, replace=True)
    if pl.get("kind") == "skin":
        kit = sess.kit_by_name(str(pl.get("kit_name", "")))
        if kit is not None and holstered is not None:
            seed_val = max(0, min(int(b.seed), loadouts_core.SEED_MAX))
            paint.apply_skin(context, sess, holstered, kit, float(b.wear), seed_val)
            b.message = f"Holstered {weapon.label} | {item.title} ({loc})"
        else:
            b.message = f"Holstered {weapon.label} ({loc})"
    else:
        b.message = f"Holstered {item.title} ({loc})"
    _finish_slot_pick(context, b, f"holster_{hslot}")
    return True


def _run_secondary_action(context: bpy.types.Context, b: AssetBrowser) -> bool:
    """Execute the secondary inspector action (Holster, Replace Slot, Hold, Stock Gloves, etc.)."""
    try:
        sess = b.sess if b.sess is not None else session.get()

        if b.tab == ab.TAB_LOADOUT and b.loadout_mode == "active":
            if 0 <= b.selected_slot < len(b.loadout_slots):
                sl = b.loadout_slots[b.selected_slot]
                if sl.holster_slot and sl.occupied and b.open_slot_picker(context, sl):
                    return True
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
            wkey = str(pl.get("weapon_key", ""))
            weapon = sess.weapon_by_key(wkey)
            if weapon is None:
                return False
            if b.pending_holster_slot():
                return _hold_weapon_action(context, sess, b, item, weapon)
            if pl.get("kind") == "skin" and importer.find_agent_armature(context) is None:
                target = importer.find_weapon_target(context)
                if target is None:
                    b.message = "Select or hold a weapon first."
                    return False
                paint.remove_skin(target)
                b.message = "Restored stock weapon finish"
                b.refresh_scene_state(context)
                _sync_n_panel(context)
                return True
            return _holster_weapon_action(context, sess, b, item, weapon)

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
    initial_tab: str = "",
) -> AssetBrowser:
    """Construct a fully populated AssetBrowser from a live CS2 Rigs Session.

    When `initial_tab` is empty, picks `Agents` when no rig is in the scene, or
    `Weapons` (with Skins ON) once an agent or first-person rig is already loaded.
    """
    icon_index = _build_econ_icon_index(sess)
    agents = sess.agents_list()
    weapons = sess.weapons_list()
    all_skins = sess.skins()
    all_stickers = sess.stickers()
    all_charms = sess.charms()

    icon_dir = sess.cache.version_dir / "econ_icons"
    worker = econ_icons.get_worker(sess.converter.cli, sess.install.main_package, icon_dir)

    has_rig = importer.find_character_rig(context) is not None
    if initial_tab in ab.TABS:
        start_tab = initial_tab
        start_skins = False
    else:
        start_tab, start_skins = ab.default_initial_tab(has_rig)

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
        tab=start_tab,
        skins_mode=start_skins,
    )
    browser.refresh_scene_state(context)
    return browser


def open_browser(context: bpy.types.Context, initial_tab: str = ""):
    """Open the pure-black Visual Asset Showcase & CS2 Loadout Browser."""
    tab = initial_tab if initial_tab in ab.TABS else ""
    return bpy.ops.cs2rig.browse_assets("INVOKE_DEFAULT", initial_tab=tab)


class CS2RIG_OT_browse_assets(bpy.types.Operator):
    bl_idname = "cs2rig.browse_assets"
    bl_label = "Browse CS2 Assets & Loadout"
    bl_description = "Visual showcase for Agents, Weapons, Skins, Gloves, Stickers, Charms, and Loadouts"

    initial_tab: StringProperty(
        name="Initial Tab",
        description="Tab to focus on open (empty = smart default: Agents or Weapons; or 'agents', 'weapons', 'gloves', 'stickers', 'charms', 'loadout')",
        default="",
    )

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D"

    def _refresh_3d(
        self,
        context: bpy.types.Context,
        browser: AssetBrowser,
        lay: ab.AssetLayout | None = None,
    ) -> None:
        if browser.preview_mode != "3d":
            return
        region = self._region
        if region is None or context.area is None:
            return
        if lay is None:
            lay = ab.compute_layout(
                region.width,
                region.height,
                clip_browser._ui_scale(context),
                clip_browser._covered(context.area, region),
            )
        target_sz = (
            max(128, min(768, int(round(lay.stage.w)))),
            max(128, min(768, int(round(lay.stage.h)))),
        )
        if not browser._preview_dirty and browser._offscreen is not None and browser._offscreen_size == target_sz:
            return
        browser.update_3d_preview(context, context.area, region, lay.stage.w, lay.stage.h)

    def invoke(self, context, event):
        clip_browser.close_all_browsers()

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
        self._refresh_3d(context, browser)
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
                self._refresh_3d(context, browser)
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
            show_gen_btn=True,
            show_preview_toggle=True,
            show_dock=True,
        )
        res = self._handle(context, event, browser, lay, target, x, y)
        if _open.get("browser") is browser:
            self._refresh_3d(context, browser, lay)
            context.area.tag_redraw()
        return res

    def _total_grid_height(self, browser: AssetBrowser, lay: ab.AssetLayout) -> float:
        if browser.tab == ab.TAB_LOADOUT and browser.loadout_mode == "active":
            return ab.loadout_total_height(lay, len(browser.loadout_slots))
        return ab.grid_total_height(lay, len(browser.visible))

    def _drag(self, context: bpy.types.Context, event, browser: AssetBrowser, lay: ab.AssetLayout, x: float, y: float):
        name, grab = browser.dragging
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            browser.dragging = None
            return {"RUNNING_MODAL"}
        if name == "orbit":
            start_x, start_y, start_yaw, start_pitch = grab
            browser.orbit_yaw = (start_yaw - (x - start_x) * 0.55) % 360.0
            browser.orbit_pitch = max(-35.0, min(45.0, start_pitch - (y - start_y) * 0.35))
            browser.invalidate_3d_preview()
            self._refresh_3d(context, browser, lay)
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
            return self._drag(context, event, browser, lay, x, y)
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return {"RUNNING_MODAL"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN"}:
            if kind == "stage" and browser.preview_mode == "3d" and browser._preview_has_3d:
                if event.type == "WHEELUPMOUSE":
                    browser.orbit_zoom = max(0.48, browser.orbit_zoom * 0.90)
                elif event.type == "WHEELDOWNMOUSE":
                    browser.orbit_zoom = min(1.80, browser.orbit_zoom * 1.11)
                else:
                    dy = event.mouse_prev_y - event.mouse_y
                    browser.orbit_zoom = max(0.48, min(1.80, browser.orbit_zoom * (1.0 + dy * 0.004)))
                browser.invalidate_3d_preview()
                return {"RUNNING_MODAL"}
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
            if browser.editing_field:
                browser.cancel_number_edit()
                return {"RUNNING_MODAL"}
            close_browser()
            return {"CANCELLED"}

        if event.type == "LEFTMOUSE":
            if kind == "wear_input":
                browser.begin_number_edit("wear")
                return {"RUNNING_MODAL"}
            if kind == "seed_input":
                browser.begin_number_edit("seed")
                return {"RUNNING_MODAL"}
            if browser.editing_field:
                # Commit any typed Wear / Seed value before handling the click (so typing + clicking Apply works in 1 click).
                if (kind == "wear_slider" and browser.editing_field == "wear") or (kind == "seed_slider" and browser.editing_field == "seed"):
                    browser.cancel_number_edit()
                else:
                    browser.commit_number_edit()
            if kind in {"close", "outside"}:
                close_browser()
                return {"CANCELLED"}
            if kind == "tab" and 0 <= index < len(ab.TABS):
                browser.return_to_loadout = False
                browser.return_slot_id = ""
                browser.switch_tab(ab.TABS[index], reset_query=False)
                if browser.tab == ab.TAB_LOADOUT:
                    browser.refresh_scene_state(context)
                return {"RUNNING_MODAL"}
            if kind == "header_copy":
                try:
                    code = copy_loadout_share_code(context, sess=browser.sess)
                    browser.message = f"Copied CS2L1: loadout code ({len(code)} chars)"
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "header_paste":
                try:
                    applied = paste_loadout_share_code(context, sess=browser.sess)
                    browser.message = f"Applied code: {applied.summary}"
                    browser.refresh_scene_state(context)
                    _sync_n_panel(context)
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "preview_3d":
                browser.preview_mode = "3d"
                browser.invalidate_3d_preview()
                return {"RUNNING_MODAL"}
            if kind == "preview_icon":
                browser.preview_mode = "icon"
                return {"RUNNING_MODAL"}
            if kind == "stage":
                if browser.preview_mode == "3d" and browser._preview_has_3d:
                    now = time.monotonic()
                    click_key = ("stage", 0)
                    is_double = click_key == browser._last_click_key and (now - browser._last_click_time) <= _DOUBLE_CLICK_SEC
                    browser._last_click_time = now
                    browser._last_click_key = click_key
                    if is_double:
                        browser.reset_3d_orbit()
                    else:
                        browser.dragging = ("orbit", (x, y, browser.orbit_yaw, browser.orbit_pitch))
                return {"RUNNING_MODAL"}
            if kind == "dock_slot" and 0 <= index < len(browser.loadout_slots):
                sl = browser.loadout_slots[index]
                browser.selected_slot = index
                try:
                    sess = browser.sess if browser.sess is not None else session.get()
                    if sl.can_hold and sl.holster_slot and sl.occupied:
                        browser.message = swap_held_weapon(
                            context,
                            sl.holster_slot,
                            instance_id=sl.instance_id,
                            sess=sess,
                        )
                        browser.refresh_scene_state(context)
                        _sync_n_panel(context)
                    elif sl.slot_id == "gear":
                        browser.message = _equip_gear_slot(context, sess)
                        browser.refresh_scene_state(context)
                        _sync_n_panel(context)
                    else:
                        browser.open_slot_picker(
                            context,
                            sl,
                            return_to_loadout=(browser.tab == ab.TAB_LOADOUT),
                        )
                except Exception as exc:
                    browser.message = str(exc).splitlines()[0]
                return {"RUNNING_MODAL"}
            if kind == "rail_bar":
                total_h = len(browser.categories) * lay.row
                bar = ab.thumb(lay.rail, total_h, browser.rail_scroll, lay.scale)
                if bar is not None:
                    grab = bar.top - y if bar.y <= y <= bar.top else bar.h / 2
                    browser.dragging = ("rail", grab)
                    return self._drag(context, event, browser, lay, x, y)
                return {"RUNNING_MODAL"}
            if kind == "grid_bar":
                total_h = self._total_grid_height(browser, lay)
                bar = ab.thumb(lay.grid, total_h, browser.grid_scroll, lay.scale)
                if bar is not None:
                    grab = bar.top - y if bar.y <= y <= bar.top else bar.h / 2
                    browser.dragging = ("grid", grab)
                    return self._drag(context, event, browser, lay, x, y)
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
                sl = browser.loadout_slots[index]
                browser.selected_slot = index
                if not sl.occupied:
                    browser.open_slot_picker(context, sl)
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

        # Inline numeric keyboard input when Wear / Seed readout box is focused.
        if browser.editing_field:
            if not browser.show_sliders():
                browser.cancel_number_edit()
            else:
                if event.type in {"RET", "NUMPAD_ENTER"}:
                    browser.commit_number_edit()
                    return {"RUNNING_MODAL"}
                if event.type == "TAB":
                    nxt = "seed" if browser.editing_field == "wear" else "wear"
                    browser.commit_number_edit()
                    browser.begin_number_edit(nxt)
                    return {"RUNNING_MODAL"}
                if event.type in {"BACK_SPACE", "DEL"}:
                    if browser.edit_replace or event.ctrl or event.type == "DEL":
                        browser.edit_buffer = ""
                        browser.edit_replace = False
                    else:
                        browser.edit_buffer = browser.edit_buffer[:-1]
                    return {"RUNNING_MODAL"}
                if event.ctrl and event.type == "V":
                    wm = getattr(context, "window_manager", None)
                    clip = str(getattr(wm, "clipboard", "") or "").strip()
                    if clip:
                        allow_dec = browser.editing_field == "wear"
                        cleaned = ""
                        for ch in clip:
                            cleaned = ab.sanitize_numeric_edit(cleaned, ch, allow_decimal=allow_dec)
                        if cleaned:
                            browser.edit_buffer = cleaned
                            browser.edit_replace = False
                            browser.commit_number_edit()
                    return {"RUNNING_MODAL"}
                ch = _numeric_char_from_event(event)
                if ch:
                    allow_dec = browser.editing_field == "wear"
                    base = "" if browser.edit_replace else browser.edit_buffer
                    nxt = ab.sanitize_numeric_edit(base, ch, allow_decimal=allow_dec)
                    if nxt != base or browser.edit_replace:
                        browser.edit_buffer = nxt
                        browser.edit_replace = False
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
        if event.ctrl and event.type == "C" and (browser.tab == ab.TAB_LOADOUT or not browser.query):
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
                browser.return_to_loadout = False
                browser.return_slot_id = ""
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


_NUMPAD_CHAR: dict[str, str] = {
    "NUMPAD_0": "0",
    "NUMPAD_1": "1",
    "NUMPAD_2": "2",
    "NUMPAD_3": "3",
    "NUMPAD_4": "4",
    "NUMPAD_5": "5",
    "NUMPAD_6": "6",
    "NUMPAD_7": "7",
    "NUMPAD_8": "8",
    "NUMPAD_9": "9",
    "NUMPAD_PERIOD": ".",
    "PERIOD": ".",
    "COMMA": ",",
}


def _numeric_char_from_event(event) -> str:
    """Extract a typed digit or decimal separator from top-row or numpad Blender key events."""
    if event.ctrl or event.alt or event.oskey:
        return ""
    uni = getattr(event, "unicode", "") or ""
    if uni and (uni.isdigit() or uni in {".", ","}):
        return uni
    return _NUMPAD_CHAR.get(getattr(event, "type", ""), "")


_atexit_registered = False


def _atexit_cancel() -> None:
    """Process-exit guard that only stops background workers (never touches freed bpy.data)."""
    _open.clear()
    econ_icons.cancel_all()


def register() -> None:
    global _atexit_registered
    bpy.utils.register_class(CS2RIG_OT_browse_assets)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)
    if not _atexit_registered:
        atexit.register(_atexit_cancel)
        _atexit_registered = True


def unregister() -> None:
    global _atexit_registered
    close_browser()
    econ_icons.cancel_all()
    if _atexit_registered:
        atexit.unregister(_atexit_cancel)
        _atexit_registered = False
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    bpy.utils.unregister_class(CS2RIG_OT_browse_assets)
