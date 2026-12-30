"""Apply !gen loadout codes and saved loadout presets to the active scene."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import bpy

from . import attachments, gloves, importer, paint, patches, rig as rig_mod, stickers
from .core import catalog as catalog_mod
from .core import cs2inspects as cs2inspects_mod
from .core import gloves as gloves_mod
from .core import loadouts as loadouts_mod
from .core import skins as skins_mod
from .core import stickers as stickers_core
from .session import Session, SetupError

# Set by tests to keep their presets out of the user's real preset file.
PRESET_PATH: Path | None = None

_preset_cache_key: tuple[str, int, int] | None = None
_preset_cache_data: dict[str, loadouts_mod.LoadoutPreset] = {}
_preset_cache_names: list[str] = []


class _CachedPresetStore(loadouts_mod.PresetStore):
    """PresetStore with (path, mtime_ns, size) caching so UI redraws never re-parse presets.json."""

    def _stat_key(self) -> tuple[str, int, int]:
        try:
            st = self.path.stat()
            return (str(self.path), st.st_mtime_ns, st.st_size)
        except OSError:
            return (str(self.path), -1, -1)

    def _ensure_cache(self) -> None:
        global _preset_cache_key, _preset_cache_data, _preset_cache_names
        key = self._stat_key()
        if key == _preset_cache_key:
            return
        data = super().load()
        _preset_cache_key = key
        _preset_cache_data = data
        _preset_cache_names = sorted(data, key=str.casefold)

    def load(self) -> dict[str, loadouts_mod.LoadoutPreset]:
        self._ensure_cache()
        return dict(_preset_cache_data)

    def names(self) -> list[str]:
        self._ensure_cache()
        return list(_preset_cache_names)

    def get(self, name: str) -> loadouts_mod.LoadoutPreset | None:
        self._ensure_cache()
        return _preset_cache_data.get(name)

    def save(self, preset: loadouts_mod.LoadoutPreset) -> None:
        global _preset_cache_key
        super().save(preset)
        _preset_cache_key = None

    def delete(self, name: str) -> bool:
        global _preset_cache_key
        deleted = super().delete(name)
        _preset_cache_key = None
        return deleted


def preset_store() -> loadouts_mod.PresetStore:
    return _CachedPresetStore(PRESET_PATH)


@dataclass
class AppliedLoadout:
    summary: str
    weapon: str = ""
    finish: str = ""
    gloves: str = ""
    stickers: int = 0
    attachments: int = 0
    patches: int = 0
    warnings: list[str] = field(default_factory=list)


def _weapon_by_key(session: Session, key: str) -> catalog_mod.Weapon | None:
    lookup = getattr(session, "weapon_by_key", None)
    if callable(lookup):
        return lookup(key)
    return next((weapon for weapon in catalog_mod.catalog_weapons(session.catalog()) if weapon.key == key), None)


def _kit_by_name(session: Session, name: str) -> skins_mod.PaintKit | None:
    lookup = getattr(session, "kit_by_name", None)
    if callable(lookup):
        return lookup(name)
    return next((kit for kit in session.skins() if kit.name == name), None)


def _sticker_by_name(session: Session, name: str) -> stickers.StickerKit | None:
    lookup = getattr(session, "sticker_by_name", None)
    if callable(lookup):
        return lookup(name)
    return next((kit for kit in session.stickers() if kit.name == name), None)


def _sticker_by_material(session: Session, material: str) -> stickers.StickerKit | None:
    lookup = getattr(session, "sticker_by_material", None)
    if callable(lookup):
        return lookup(material)
    return next((kit for kit in session.stickers() if kit.material == material), None)


def _charm_by_name(session: Session, name: str) -> attachments.Charm | None:
    lookup = getattr(session, "charm_by_name", None)
    if callable(lookup):
        return lookup(name)
    return next((charm for charm in session.charms() if charm.name == name), None)


def _charm_by_id(session: Session, charm_id: int) -> attachments.Charm | None:
    lookup = getattr(session, "charm_by_id", None)
    if callable(lookup):
        return lookup(int(charm_id))
    return next((charm for charm in session.charms() if int(charm.id) == int(charm_id)), None)


def _patch_by_name(session: Session, name: str) -> patches.PatchKit | None:
    lookup = getattr(session, "patch_by_name", None)
    if callable(lookup):
        return lookup(name)
    return next((patch for patch in session.patches() if patch.name == name), None)


def _resolve(
    session: Session, text: str
) -> tuple[loadouts_mod.GenCode, dict[int, skins_mod.PaintKit], dict[int, stickers.StickerKit]]:
    paints = {kit.id: kit for kit in session.skins()}
    sticker_kits = {kit.id: kit for kit in session.stickers()}
    # cs2inspects' short `!g <code id>` craft carries its custom sticker
    # placement server-side; resolve it to the full `!gens` form when online.
    resolved = cs2inspects_mod.resolve_code(text)
    code = loadouts_mod.parse_gen_code(resolved or text, session.defindexes(), paints=paints, stickers=sticker_kits)
    return code, paints, sticker_kits


def _weapon_target(context: bpy.types.Context, session: Session, weapon: catalog_mod.Weapon) -> bpy.types.Object:
    """Use the active weapon (held, holstered or standalone), put it in the active rig's hands, or import it alone."""
    target = importer.find_weapon_target(context)
    rig = importer.find_character_rig(context)
    if target is not None:
        current = importer.weapon_key(target)
        if current == weapon.key:
            return target
        if importer.is_holstered_weapon(target):
            agent = importer.find_agent_armature(context)
            slot = str(target.get(attachments.HOLSTER_SLOT_PROP, "primary"))
            location = tuple(float(v) for v in target.location)
            rotation = tuple(float(v) for v in target.rotation_euler)
            attachments.remove_holstered_instance(agent, target)
            if agent is not None:
                root = attachments.holster_weapon_root(
                    session,
                    context,
                    agent,
                    weapon,
                    slot,
                    replace=False,
                    location=location,
                    rotation=rotation,
                )
                importer._make_active(context, root)
                return root
        if importer.is_character_rig(target):
            return importer.attach_weapon(context, session, target, weapon)
        importer.remove_weapon(target)
        return importer.import_weapon(context, session, weapon)
    if rig is not None:
        return importer.attach_weapon(context, session, rig, weapon)
    return importer.import_weapon(context, session, weapon)


def _apply_stickers(
    session: Session,
    target: bpy.types.Object,
    specs: tuple[loadouts_mod.GenSticker, ...],
    sticker_kits: dict[int, stickers.StickerKit],
) -> int:
    defaults = stickers.body_defaults(session, target)
    batch: list[stickers.AppliedSticker] = []
    for slot, spec in enumerate(specs):
        if not spec.id:
            continue
        kit = sticker_kits[spec.id]
        placement = stickers_core.resolve_sticker_placement(
            defaults,
            slot,
            offset=spec.offset,
            scale=spec.scale,
            rotation_deg=spec.rotation,
            scale_is_shader=spec.scale_is_shader,
            anchor=spec.anchor,
        )
        batch.append(
            stickers.AppliedSticker(
                slot=slot,
                material=kit.material,
                kit_name=kit.name,
                label=kit.label,
                wear=spec.wear,
                offset=placement.offset,
                scale=placement.scale,
                rotation_deg=placement.rotation_turns * 360.0,
            )
        )
    if not batch:
        stickers.clear_stickers(target)
        return 0
    stickers.apply_stickers_batch(session, target, batch, replace_all=True)
    return len(batch)


def _apply_code_attachments(
    session: Session,
    context: bpy.types.Context,
    target: bpy.types.Object,
    code: loadouts_mod.GenCode,
    warnings: list[str],
) -> int:
    """Replace the weapon's charm, StatTrak and name tag with the code's; count what went on."""
    attachments.remove_charm(target)
    attachments.remove_stat_trak(target)
    attachments.remove_name_tag(target)
    count = 0
    if code.charm is not None:
        charm = _charm_by_id(session, code.charm.id)
        if charm is None:
            warnings.append(f"The code's charm (keychain {code.charm.id}) is not in the installed game.")
        else:
            try:
                charm_offset = attachments.charm_offset_from_game_position(
                    session, target, code.charm.offset
                )
                attachments.attach_charm(
                    session,
                    context,
                    target,
                    charm,
                    offset=charm_offset,
                    scale=code.charm.scale,
                    pattern=code.charm.pattern,
                    wrapped_sticker=code.charm.wrapped_sticker,
                )
                count += 1
            except RuntimeError as exc:
                warnings.append(str(exc))
    if code.stattrak is not None:
        try:
            attachments.attach_stat_trak(session, context, target, code.stattrak)
            count += 1
        except RuntimeError as exc:
            warnings.append(str(exc))
    if code.nametag:
        try:
            attachments.attach_name_tag(session, context, target, code.nametag)
            count += 1
        except RuntimeError as exc:
            warnings.append(str(exc))
    return count


def _apply_weapon_code(
    context: bpy.types.Context,
    session: Session,
    code: loadouts_mod.GenCode,
    paints: dict[int, skins_mod.PaintKit],
    sticker_kits: dict[int, stickers.StickerKit],
    *,
    mode: str = "auto",
    holster_slot: str = "primary",
) -> AppliedLoadout:
    if mode not in ("auto", "standalone", "holster"):
        raise SetupError(f"Unknown !gen import mode '{mode}'.")
    weapon = _weapon_by_key(session, code.key)
    if weapon is None:
        raise SetupError(f"Defindex {code.defindex} is {code.item.item_name}, which CS2 Rigs cannot import as a weapon.")

    finish = paints.get(code.paint_id) if code.paint_id else None
    if code.paint_id and finish is None:
        raise SetupError(f"The game has no paint kit {code.paint_id}.")
    if finish is not None and gloves_mod.is_glove_kit(finish):
        raise SetupError(
            f"{gloves_mod.label(finish)} is a glove finish. Use a glove defindex (4725 or 5027-5035) for it."
        )
    item_class = skins_mod.item_name(code.key)
    if finish is not None and finish.weapons and item_class not in finish.weapons:
        raise SetupError(f"{finish.label} is not made for the {weapon.name or weapon.label}.")

    agent_to_keep = None
    if mode == "standalone":
        target = importer.import_weapon(context, session, weapon)
    elif mode == "holster":
        agent = importer.find_agent_armature(context)
        if agent is None:
            raise SetupError("Import a third-person agent first to holster a !gen weapon.")
        target = attachments.holster_weapon_root(
            session,
            context,
            agent,
            weapon,
            holster_slot,
            replace=False,
        )
        agent_to_keep = agent
    else:
        target = _weapon_target(context, session, weapon)
    if finish is not None:
        paint.apply_skin(context, session, target, finish, code.wear, code.seed)
    else:
        paint.remove_skin(target)
    count = _apply_stickers(session, target, code.stickers, sticker_kits)
    warnings: list[str] = []
    attached = _apply_code_attachments(session, context, target, code, warnings)
    if agent_to_keep is not None:
        importer._make_active(context, agent_to_keep)
        context.view_layer.update()
    elif mode == "standalone":
        importer._make_active(context, target)
        context.view_layer.update()

    name = weapon.name or weapon.label
    summary = name
    if finish is not None:
        summary += f" | {finish.label} (wear {code.wear:g}, seed {code.seed})"
    charm = attachments.charm_state(target)
    if charm is not None:
        summary += f" | {charm.label}"
    stat = attachments.stat_trak_state(target)
    if stat is not None:
        summary += f" | StatTrak {stat.kills:,}"
    name_tag = attachments.name_tag_state(target)
    if name_tag is not None:
        summary += f' | "{name_tag.text}"'
    return AppliedLoadout(
        summary=summary,
        weapon=code.key,
        finish=finish.name if finish is not None else "",
        stickers=count,
        attachments=attached,
        warnings=warnings,
    )


def _apply_glove_code(
    context: bpy.types.Context,
    session: Session,
    code: loadouts_mod.GenCode,
    paints: dict[int, skins_mod.PaintKit],
) -> AppliedLoadout:
    rig = importer.find_character_rig(context)
    if rig is None:
        raise SetupError("This !gen code is for gloves. Import an agent or a first-person rig first.")

    if code.paint_id == 0:
        gloves.remove_gloves(rig)
        return AppliedLoadout(summary="Stock gloves", gloves="")

    finish = paints.get(code.paint_id)
    if finish is None:
        raise SetupError(f"The game has no glove finish {code.paint_id}.")
    item = gloves_mod.glove_item(finish)
    if not item:
        raise SetupError(f"{finish.label} is not a glove finish.")
    if code.glove and item != code.glove:
        raise SetupError(f"{finish.label} is for {gloves_mod.GLOVES[item][0]}, not for {code.item.item_name}.")
    gloves.apply_gloves(context, session, rig, finish, code.wear, code.seed)
    return AppliedLoadout(
        summary=gloves_mod.label(finish),
        gloves=finish.name,
        finish=finish.name,
    )


def apply_code(
    context: bpy.types.Context,
    session: Session,
    text: str,
    *,
    mode: str = "auto",
    holster_slot: str = "primary",
) -> AppliedLoadout:
    """Apply a !gen, !g, !s, !gengl or !gl code to the scene, importing the weapon when needed."""
    code, paints, sticker_kits = _resolve(session, text)
    if code.is_glove:
        if mode != "auto":
            raise SetupError("Glove !gen codes apply to an agent or first-person rig; use Apply !gen instead.")
        return _apply_glove_code(context, session, code, paints)
    return _apply_weapon_code(
        context,
        session,
        code,
        paints,
        sticker_kits,
        mode=mode,
        holster_slot=holster_slot,
    )


def copy_code(context: bpy.types.Context, session: Session, target: bpy.types.Object | None = None) -> str:
    """Write the active weapon's finish and stickers as a !gen code."""
    target = target if target is not None else importer.find_weapon_target(context)
    if target is None or not importer.weapon_key(target):
        raise SetupError("Select a weapon first; there is nothing to copy as a !gen code.")
    key = importer.weapon_key(target)
    item = session.defindexes().for_weapon(key)
    if item is None:
        raise SetupError(f"No !gen defindex is known for {key}.")

    paint_id, wear, seed = 0, 0.0, 0
    skin = paint.worn_skin_settings(target)
    if skin is not None:
        kit = _kit_by_name(session, skin[0])
        if kit is None:
            raise SetupError(f"The finish {skin[0]} is not in the game's paint kit list.")
        paint_id, wear, seed = kit.id, skin[1], skin[2]

    slots: list[loadouts_mod.GenSticker | None] = [None] * loadouts_mod.MAX_STICKERS
    defaults = stickers.body_defaults(session, target)
    for applied in stickers.applied_stickers(target):
        if not 0 <= applied.slot < loadouts_mod.MAX_STICKERS:
            continue
        kit = _sticker_by_material(session, applied.material)
        if kit is None:
            raise SetupError(
                f"The sticker in slot {applied.slot + 1} ({applied.material or 'unknown'}) is not in the game's sticker list."
            )
        offset_delta, rotation_delta, shader_scale = stickers_core.placement_to_gen_values(
            defaults,
            applied.slot,
            offset=applied.offset,
            scale=applied.scale,
            rotation_deg=applied.rotation_deg,
        )
        slots[applied.slot] = loadouts_mod.GenSticker(
            id=kit.id,
            wear=applied.wear,
            offset=offset_delta,
            rotation=rotation_delta,
            scale=shader_scale,
            scale_is_shader=bool(shader_scale is not None),
        )

    code = loadouts_mod.GenCode(
        defindex=item.defindex,
        paint_id=paint_id,
        seed=seed,
        wear=wear,
        item=item,
        stickers=tuple(slot or loadouts_mod.EMPTY_STICKER for slot in slots),
        extended=any(slot is not None and slot.placed for slot in slots),
    )
    return loadouts_mod.encode_gen_code(code)


def _capture_weapon_details(session: Session, target: bpy.types.Object | None):
    """Capture finish, stickers, charm (including slab sticker), StatTrak and name tag from any weapon target."""
    if target is None or not importer.weapon_key(target):
        return "", 0.0, 0, (None,) * loadouts_mod.MAX_STICKERS, None, None, None
    finish, wear, seed = "", 0.0, 0
    skin = paint.worn_skin_settings(target)
    if skin is not None:
        finish, wear, seed = skin
    slots: list[loadouts_mod.PresetSticker | None] = [None] * loadouts_mod.MAX_STICKERS
    for applied in stickers.applied_stickers(target):
        if not 0 <= applied.slot < loadouts_mod.MAX_STICKERS:
            continue
        kit = _sticker_by_material(session, applied.material)
        if kit is None:
            continue
        slots[applied.slot] = loadouts_mod.PresetSticker(
            kit=kit.name,
            wear=applied.wear,
            offset=applied.offset,
            scale=applied.scale,
            rotation=applied.rotation_deg,
        )
    charm = attachments.charm_state(target)
    preset_charm = (
        loadouts_mod.PresetCharm(
            name=charm.name,
            offset=charm.offset,
            scale=charm.scale,
            pattern=charm.pattern,
            wrapped_sticker=charm.wrapped_sticker,
        )
        if charm is not None
        else None
    )
    stat = attachments.stat_trak_state(target)
    name_tag = attachments.name_tag_state(target)
    return (
        finish,
        wear,
        seed,
        tuple(slots),
        preset_charm,
        stat.kills if stat is not None else None,
        name_tag.text if name_tag is not None else None,
    )


def capture_preset(context: bpy.types.Context, session: Session, name: str) -> loadouts_mod.LoadoutPreset:
    """Read the scene's agent, weapon, finish, gloves, stickers, attachments, holstered stack and patches into a preset."""
    rig = importer.find_character_rig(context)
    target = importer.find_weapon_target(context)
    # If the user currently has a holstered weapon selected on an agent, save
    # the agent's held weapon as `weapon` and capture every holstered weapon
    # (including the selected one) inside `holstered`.
    if rig is not None and (target is None or importer.is_holstered_weapon(target)):
        primary_target = rig if importer.held_weapon_key(rig) else None
    else:
        primary_target = target

    agent = str(rig.get(importer.AGENT_KEY_PROP, "")) if rig is not None else ""
    key = importer.weapon_key(primary_target) if primary_target is not None else ""
    finish, wear, seed, slots, preset_charm, stattrak, nametag = _capture_weapon_details(session, primary_target)

    glove_kit = ""
    glove_wear, glove_seed = 0.0, 0
    worn = gloves.worn_glove_settings(rig) if rig is not None else None
    if worn is not None:
        glove_kit, glove_wear, glove_seed = worn

    is_agent = rig is not None and not importer.is_viewmodel_arms(rig)
    holstered_items: list[loadouts_mod.PresetHolstered] = []
    if is_agent:
        roots = attachments.holstered_roots(rig)
        if roots:
            for root in roots:
                hkey = str(root.get(attachments.HOLSTER_KEY_PROP, ""))
                hslot = str(root.get(attachments.HOLSTER_SLOT_PROP, "primary"))
                if not hkey:
                    continue
                hf, hw, hs, hst, hch, hstat, hnt = _capture_weapon_details(session, root)
                loc = tuple(float(v) for v in root.location)
                rot = tuple(float(v) for v in root.rotation_euler)
                holstered_items.append(
                    loadouts_mod.PresetHolstered(
                        key=hkey,
                        slot=hslot,
                        finish=hf,
                        wear=hw,
                        seed=hs,
                        stickers=hst,
                        charm=hch,
                        stattrak=hstat,
                        nametag=hnt,
                        location=loc,
                        rotation=rot,
                    )
                )
        else:
            for item in attachments.holstered_weapons(rig):
                holstered_items.append(loadouts_mod.PresetHolstered(key=item.key, slot=item.slot))

    patch_items = patches.applied_patches(rig) if is_agent else []

    return loadouts_mod.LoadoutPreset(
        name=name,
        agent=agent,
        weapon=key,
        finish=finish,
        wear=wear,
        seed=seed,
        glove_kit=glove_kit,
        glove_wear=glove_wear,
        glove_seed=glove_seed,
        stickers=slots,
        charm=preset_charm,
        stattrak=stattrak,
        nametag=nametag,
        holstered=tuple(holstered_items),
        patches=tuple(
            loadouts_mod.PresetPatch(slot=item.slot, name=item.name, material=item.material) for item in patch_items
        ),
    )


def _remove_standalone_duplicates(context: bpy.types.Context, key: str) -> None:
    for obj in list(context.scene.objects):
        if importer.is_standalone_weapon(obj) and importer.weapon_key(obj) == key:
            importer.remove_weapon(obj)


def apply_preset(context: bpy.types.Context, session: Session, preset: loadouts_mod.LoadoutPreset) -> AppliedLoadout:
    """Put a saved agent, weapon, finish, gloves and stickers back into the scene."""
    warnings: list[str] = []
    rig = importer.find_character_rig(context)
    if preset.agent and rig is None:
        rig = importer.import_agent(context, session, session.agent(preset.agent))
        wm = getattr(context, "window_manager", None)
        if wm is not None and bool(getattr(wm, "cs2rig_auto_rig", True)):
            rig_mod.build(rig)
    elif preset.agent and rig is not None:
        current = str(rig.get(importer.AGENT_KEY_PROP, ""))
        if current and current != preset.agent:
            warnings.append(f"Saved on {preset.agent}; applied to {current} instead.")

    target = None
    if preset.weapon:
        weapon = _weapon_by_key(session, preset.weapon)
        if weapon is None:
            raise SetupError(f"The preset's weapon '{preset.weapon}' is not in the installed game.")
        if rig is not None:
            if importer.held_weapon_key(rig) != preset.weapon:
                _remove_standalone_duplicates(context, preset.weapon)
                target = importer.attach_weapon(context, session, rig, weapon)
            else:
                target = rig
        else:
            target = importer.find_weapon_target(context)
            if target is None or importer.weapon_key(target) != preset.weapon:
                if target is not None:
                    importer.remove_weapon(target)
                target = importer.import_weapon(context, session, weapon)

    finish = None
    if target is not None:
        if preset.finish:
            finish = _kit_by_name(session, preset.finish)
            if finish is None:
                raise SetupError(f"The preset's finish '{preset.finish}' is not in the installed game.")
            paint.apply_skin(context, session, target, finish, preset.wear, preset.seed)
        else:
            paint.remove_skin(target)

        batch: list[stickers.AppliedSticker] = []
        for slot, row in enumerate(preset.stickers):
            if row is None:
                continue
            kit = _sticker_by_name(session, row.kit)
            if kit is None:
                raise SetupError(f"The preset's sticker '{row.kit}' is not in the installed game.")
            batch.append(
                stickers.AppliedSticker(
                    slot=slot,
                    material=kit.material,
                    kit_name=kit.name,
                    label=kit.label,
                    wear=row.wear,
                    offset=row.offset,
                    scale=row.scale,
                    rotation_deg=row.rotation,
                )
            )
        if batch:
            stickers.apply_stickers_batch(session, target, batch, replace_all=True)
        else:
            stickers.clear_stickers(target)

    gloves_kit = None
    if rig is not None:
        if preset.glove_kit:
            gloves_kit = _kit_by_name(session, preset.glove_kit)
            if gloves_kit is None or not gloves_mod.is_glove_kit(gloves_kit):
                raise SetupError(f"The preset's gloves '{preset.glove_kit}' are not in the installed game.")
            gloves.apply_gloves(context, session, rig, gloves_kit, preset.glove_wear, preset.glove_seed)
        else:
            gloves.remove_gloves(rig)
    elif preset.glove_kit:
        warnings.append("The preset has gloves, but the scene has no agent or first-person rig.")

    is_agent = rig is not None and not importer.is_viewmodel_arms(rig)
    attachments_done = _apply_preset_attachments(session, context, target, preset, warnings)
    if is_agent:
        _apply_preset_holstered(session, context, rig, preset, warnings)
        patch_count = _apply_preset_patches(session, context, rig, preset, warnings)
        importer._make_active(context, rig)
    else:
        patch_count = 0
        if preset.patches:
            warnings.append("The preset has agent patches, but the scene has no third-person agent.")
        if preset.holstered:
            warnings.append("The preset has holstered weapons, but the scene has no third-person agent.")

    if target is None:
        summary = "No weapon in the preset"
    else:
        weapon = _weapon_by_key(session, preset.weapon)
        summary = (weapon.name or weapon.label) if weapon is not None else preset.weapon
        if finish is not None:
            summary += f" | {finish.label} (wear {preset.wear:g}, seed {preset.seed})"
    return AppliedLoadout(
        summary=summary,
        weapon=preset.weapon,
        finish=finish.name if finish is not None else "",
        gloves=gloves_kit.name if gloves_kit is not None else "",
        stickers=sum(1 for row in preset.stickers if row is not None),
        attachments=attachments_done,
        patches=patch_count,
        warnings=warnings,
    )


def _apply_weapon_attachments_from(
    session: Session,
    context: bpy.types.Context,
    target: bpy.types.Object,
    charm_spec: loadouts_mod.PresetCharm | None,
    stattrak: int | None,
    nametag: str | None,
    warnings: list[str],
) -> int:
    attachments.remove_charm(target)
    attachments.remove_stat_trak(target)
    attachments.remove_name_tag(target)
    count = 0
    if charm_spec is not None:
        charm = _charm_by_name(session, charm_spec.name)
        if charm is None:
            warnings.append(f"The preset's charm '{charm_spec.name}' is not in the installed game.")
        else:
            try:
                attachments.attach_charm(
                    session,
                    context,
                    target,
                    charm,
                    offset=charm_spec.offset,
                    scale=charm_spec.scale,
                    pattern=charm_spec.pattern,
                    wrapped_sticker=charm_spec.wrapped_sticker,
                )
                count += 1
            except RuntimeError as exc:
                warnings.append(str(exc))
    if stattrak is not None:
        try:
            attachments.attach_stat_trak(session, context, target, stattrak)
            count += 1
        except RuntimeError as exc:
            warnings.append(str(exc))
    if nametag is not None:
        try:
            attachments.attach_name_tag(session, context, target, nametag)
            count += 1
        except RuntimeError as exc:
            warnings.append(str(exc))
    return count


def _apply_preset_attachments(
    session: Session,
    context: bpy.types.Context,
    target: bpy.types.Object | None,
    preset: loadouts_mod.LoadoutPreset,
    warnings: list[str],
) -> int:
    """Replace the weapon's charm, StatTrak and name tag with the preset's; count what went on."""
    if target is None:
        if preset.charm is not None or preset.stattrak is not None or preset.nametag is not None:
            warnings.append("The preset has weapon attachments, but the scene has no weapon.")
        return 0
    return _apply_weapon_attachments_from(
        session,
        context,
        target,
        preset.charm,
        preset.stattrak,
        preset.nametag,
        warnings,
    )


def _apply_preset_holstered(
    session: Session,
    context: bpy.types.Context,
    rig: bpy.types.Object,
    preset: loadouts_mod.LoadoutPreset,
    warnings: list[str],
) -> int:
    """Replace the agent's holstered weapons with the preset's stack, including finishes, stickers, attachments and offsets."""
    attachments.remove_holstered(rig)
    count = 0
    for row in preset.holstered:
        weapon = _weapon_by_key(session, row.key)
        if weapon is None:
            warnings.append(f"The preset's holstered weapon '{row.key}' is not in the installed game.")
            continue
        try:
            root = attachments.holster_weapon_root(
                session,
                context,
                rig,
                weapon,
                row.slot,
                replace=False,
                location=row.location,
                rotation=row.rotation,
            )
        except RuntimeError as exc:
            warnings.append(str(exc))
            continue
        if row.finish:
            finish = _kit_by_name(session, row.finish)
            if finish is None:
                warnings.append(f"The preset's holstered finish '{row.finish}' is not in the installed game.")
            else:
                try:
                    paint.apply_skin(context, session, root, finish, row.wear, row.seed)
                except RuntimeError as exc:
                    warnings.append(str(exc))
        h_batch: list[stickers.AppliedSticker] = []
        for slot_idx, sticker_row in enumerate(row.stickers):
            if sticker_row is None:
                continue
            kit = _sticker_by_name(session, sticker_row.kit)
            if kit is None:
                warnings.append(f"The preset's holstered sticker '{sticker_row.kit}' is not in the installed game.")
                continue
            h_batch.append(
                stickers.AppliedSticker(
                    slot=slot_idx,
                    material=kit.material,
                    kit_name=kit.name,
                    label=kit.label,
                    wear=sticker_row.wear,
                    offset=sticker_row.offset,
                    scale=sticker_row.scale,
                    rotation_deg=sticker_row.rotation,
                )
            )
        if h_batch:
            try:
                stickers.apply_stickers_batch(session, root, h_batch, replace_all=True)
            except RuntimeError as exc:
                warnings.append(str(exc))
        _apply_weapon_attachments_from(
            session,
            context,
            root,
            row.charm,
            row.stattrak,
            row.nametag,
            warnings,
        )
        count += 1
    return count


def _apply_preset_patches(
    session: Session,
    context: bpy.types.Context,
    rig: bpy.types.Object,
    preset: loadouts_mod.LoadoutPreset,
    warnings: list[str],
) -> int:
    """Replace every patch on the agent with the preset's; return how many went on."""
    patches.clear_patches(rig)
    if not preset.patches:
        return 0
    refs = patches.available_slots(session, rig)
    if not refs:
        warnings.append("The preset has agent patches, but this agent's outfit has no patch slots.")
        return 0
    specs: list[tuple[patches.PatchKit, int, str]] = []
    for row in preset.patches:
        kit = _patch_by_name(session, row.name)
        if kit is None:
            warnings.append(f"The preset's patch '{row.name}' is not in the installed game.")
            continue
        chosen = next(
            (ref for ref in refs if ref.slot == row.slot and (not row.material or ref.material == row.material)),
            None,
        )
        if chosen is None:
            chosen = next((ref for ref in refs if ref.slot == row.slot), None)
        if chosen is None:
            warnings.append(f"The agent has no patch slot {row.slot + 1}.")
            continue
        specs.append((kit, chosen.slot, chosen.material))
    if not specs:
        return 0
    try:
        applied = patches.apply_patches_batch(session, context, rig, specs, replace_all=True)
        return len(applied)
    except RuntimeError as exc:
        warnings.append(str(exc))
        return 0
