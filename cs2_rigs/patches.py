"""Real CS2 agent patches on third-person outfits.

An agent patch is not a separate model in CS2: the outfit's own material draws
it. ``F_PATCHES`` marks a material that has patch decal slots, and each slot is
a square in the outfit texture's UV space with the game's offset, rotation,
scale, squash and backing scale (see ``core.patches``). The patch art, backing,
normal and roughness textures are the game's too.

This module wraps the agent's outfit materials in a shader layer per applied
patch, the same way ``stickers.py`` layers weapon stickers. Because the layer
is part of the outfit material, a patch is flush by construction, follows every
bone weight the outfit has in Rig Mode and Clip Mode, and survives saving and
reopening the file.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from math import cos, sin
from pathlib import Path

import bpy

from . import importer, rig
from .core import patches as patches_mod
from .core.patches import AppliedPatch, PatchKit, PatchSlot, PatchSlots
from .session import Session, SetupError

PATCH_BASE_MATERIAL_PROP = "cs2rig_patch_base_material"
PATCH_IMAGE_PROP = "cs2rig_patch_image"
PATCH_GROUP_PREFIX = "CS2 PatchLayer"
PATCH_SLOT_GROUP_PROP = "cs2rig_patch_slot"
DEFAULT_ROUGHNESS = 0.82
BACKING_ROUGHNESS = 0.92


def _principled(material: bpy.types.Material | None):
    if material is None or material.node_tree is None:
        return None
    return next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)


def _game_material(material: bpy.types.Material | None) -> str:
    if material is None:
        return ""
    source = material.get("vmat")
    try:
        return str(source["Name"])
    except (TypeError, KeyError):
        return ""


def _patch_base_material(material: bpy.types.Material | None) -> bpy.types.Material | None:
    if material is None or PATCH_BASE_MATERIAL_PROP not in material.keys():
        return None
    base = material[PATCH_BASE_MATERIAL_PROP]
    if isinstance(base, str):
        base = bpy.data.materials.get(base)
    return base if isinstance(base, bpy.types.Material) and base != material else None


def _unwrap_material(material: bpy.types.Material | None) -> bpy.types.Material | None:
    current = material
    seen = set()
    while current is not None and current.name not in seen:
        seen.add(current.name)
        found = _patch_base_material(current)
        if found is None:
            return current
        current = found
    return current


def _agent_meshes(agent: bpy.types.Object) -> list[bpy.types.Object]:
    return rig._agent_meshes(agent)


def _outfit_slots(agent: bpy.types.Object):
    """(mesh, material slot, base material, game vmat path) for every outfit material."""
    for mesh in _agent_meshes(agent):
        for material_slot in mesh.material_slots:
            material = _unwrap_material(material_slot.material)
            path = _game_material(material)
            if path:
                yield mesh, material_slot, material, path


def available_slots(session: Session, agent: bpy.types.Object) -> list[patches_mod.PatchSlotRef]:
    """Every patch slot the agent's outfit materials have, with the material each belongs to."""
    if agent is None or agent.type != "ARMATURE":
        return []
    found: dict[str, PatchSlots] = {}
    for _mesh, _slot, _material, path in _outfit_slots(agent):
        if path in found:
            continue
        try:
            values = session.material(path)
        except (RuntimeError, SetupError):
            continue
        slots = patches_mod.parse_patch_slots(values)
        if slots is not None:
            found[path] = slots
    return patches_mod.slot_refs(found)


def has_patch_slots(session: Session, agent: bpy.types.Object) -> bool:
    try:
        return bool(available_slots(session, agent))
    except (RuntimeError, SetupError):
        return False


def applied_patches(agent: bpy.types.Object | None) -> list[AppliedPatch]:
    """The patches stored on an agent, in material then slot order."""
    if agent is None or agent.type != "ARMATURE":
        return []
    return patches_mod.deserialize_applied(str(agent.get(patches_mod.PATCH_PROP, "")))


def slot_patch(agent: bpy.types.Object | None, slot: int, material: str = "") -> AppliedPatch | None:
    for item in applied_patches(agent):
        if item.slot == int(slot) and (not material or item.material == material):
            return item
    return None


def _store_applied(agent: bpy.types.Object, items: list[AppliedPatch]) -> None:
    if items:
        agent[patches_mod.PATCH_PROP] = patches_mod.serialize_applied(items)
    elif patches_mod.PATCH_PROP in agent.keys():
        del agent[patches_mod.PATCH_PROP]


def _export_textures_parallel(session: Session, paths: list[str]) -> dict[str, Path | None]:
    unique = list(dict.fromkeys(p for p in paths if p))
    if not unique:
        return {}
    if hasattr(session, "textures_batch"):
        try:
            batch = session.textures_batch(unique, raw=False)
            return {p: batch.get(p) for p in unique}
        except (RuntimeError, OSError, SetupError):
            pass

    def _safe_export(path: str) -> Path | None:
        try:
            return session.texture(path)
        except (RuntimeError, OSError, SetupError):
            return None

    if len(unique) == 1:
        return {unique[0]: _safe_export(unique[0])}
    results: dict[str, Path | None] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(unique))) as pool:
        futures = {pool.submit(_safe_export, p): p for p in unique}
        for future, p in futures.items():
            results[p] = future.result()
    return results


def _load_texture(
    session: Session,
    path: str,
    colorspace: str,
    channel_packed: bool = False,
    exported: dict[str, Path | None] | None = None,
) -> bpy.types.Image | None:
    if not path:
        return None
    try:
        file_path = exported.get(path) if exported is not None else session.texture(path)
        if file_path is None:
            return None
        image = bpy.data.images.load(str(file_path), check_existing=True)
    except (RuntimeError, OSError, SetupError):
        return None
    image.colorspace_settings.name = colorspace
    if channel_packed:
        image.alpha_mode = "CHANNEL_PACKED"
    image[PATCH_IMAGE_PROP] = True
    if image.packed_file is None:
        try:
            image.pack()
        except RuntimeError:
            pass
    return image


def _slot_group_name(material: str, slot: int) -> str:
    short = material.rsplit("/", 1)[-1].removesuffix(".vmat")
    return f"{PATCH_GROUP_PREFIX}_{short}_S{slot}"


def _build_patch_layer(
    name: str,
    slot: PatchSlot,
    art: bpy.types.Image,
    backing: bpy.types.Image | None,
    normal: bpy.types.Image | None,
    uv_name: str,
) -> bpy.types.ShaderNodeTree:
    """One patch as a shader layer over the outfit's base color, roughness and normal."""
    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    interface = group.interface
    interface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    interface.new_socket("Base Roughness", in_out="INPUT", socket_type="NodeSocketFloat")
    interface.new_socket("Base Metallic", in_out="INPUT", socket_type="NodeSocketFloat")
    interface.new_socket("Base Normal", in_out="INPUT", socket_type="NodeSocketVector")
    interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    interface.new_socket("Roughness", in_out="OUTPUT", socket_type="NodeSocketFloat")
    interface.new_socket("Metallic", in_out="OUTPUT", socket_type="NodeSocketFloat")
    interface.new_socket("Normal", in_out="OUTPUT", socket_type="NodeSocketVector")

    nodes, links = group.nodes, group.links
    start = nodes.new("NodeGroupInput")
    end = nodes.new("NodeGroupOutput")

    def math(op: str, first, second=None, clamp: bool = False):
        node = nodes.new("ShaderNodeMath")
        node.operation = op
        node.use_clamp = clamp
        for index, value in enumerate((first, second)):
            if value is None:
                continue
            if isinstance(value, (int, float)):
                node.inputs[index].default_value = float(value)
            else:
                links.new(value, node.inputs[index])
        return node.outputs[0]

    def mix_rgba(factor, first, second):
        node = nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        node.clamp_factor = True
        links.new(factor, node.inputs["Factor"])
        if isinstance(first, tuple):
            node.inputs["A"].default_value = first
        else:
            links.new(first, node.inputs["A"])
        if isinstance(second, tuple):
            node.inputs["B"].default_value = second
        else:
            links.new(second, node.inputs["B"])
        return node.outputs["Result"]

    def mix_float(factor, first, second):
        node = nodes.new("ShaderNodeMix")
        node.data_type = "FLOAT"
        node.clamp_factor = True
        links.new(factor, node.inputs["Factor"])
        if isinstance(first, (int, float)):
            node.inputs["A"].default_value = float(first)
        else:
            links.new(first, node.inputs["A"])
        if isinstance(second, (int, float)):
            node.inputs["B"].default_value = float(second)
        else:
            links.new(second, node.inputs["B"])
        return node.outputs["Result"]

    # The outfit's UV0 in Source 2's top-down space.
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = uv_name
    split = nodes.new("ShaderNodeSeparateXYZ")
    links.new(uv.outputs["UV"], split.inputs["Vector"])
    v_down = math("SUBTRACT", 1.0, split.outputs["Y"])
    centered_u = math(
        "MULTIPLY",
        math("SUBTRACT", math("SUBTRACT", split.outputs["X"], 0.5), slot.offset[0]),
        slot.scale,
    )
    centered_v = math(
        "MULTIPLY",
        math("SUBTRACT", math("SUBTRACT", v_down, 0.5), slot.offset[1]),
        slot.scale / max(abs(slot.squash), 1e-3),
    )
    cos_angle, sin_angle = cos(slot.rotation), sin(slot.rotation)
    patch_u = math(
        "ADD",
        math("SUBTRACT", math("MULTIPLY", centered_u, cos_angle), math("MULTIPLY", centered_v, sin_angle)),
        0.5,
    )
    patch_v = math(
        "ADD",
        math("ADD", math("MULTIPLY", centered_u, sin_angle), math("MULTIPLY", centered_v, cos_angle)),
        0.5,
    )
    patch_uv = nodes.new("ShaderNodeCombineXYZ")
    links.new(patch_u, patch_uv.inputs["X"])
    links.new(math("SUBTRACT", 1.0, patch_v), patch_uv.inputs["Y"])
    in_art = math(
        "MULTIPLY",
        math("MULTIPLY", math("GREATER_THAN", patch_u, 0.0), math("LESS_THAN", patch_u, 1.0)),
        math("MULTIPLY", math("GREATER_THAN", patch_v, 0.0), math("LESS_THAN", patch_v, 1.0)),
    )

    art_node = nodes.new("ShaderNodeTexImage")
    art_node.image = art
    art_node.extension = "EXTEND"
    links.new(patch_uv.outputs["Vector"], art_node.inputs["Vector"])
    art_alpha = math("MULTIPLY", art_node.outputs["Alpha"], in_art)

    # The embroidered backing sits behind the art, a little larger, as on the outfit.
    if backing is not None and slot.backing_scale > 0.0:
        backing_u = math("ADD", math("DIVIDE", math("SUBTRACT", patch_u, 0.5), slot.backing_scale), 0.5)
        backing_v = math("ADD", math("DIVIDE", math("SUBTRACT", patch_v, 0.5), slot.backing_scale), 0.5)
        backing_uv = nodes.new("ShaderNodeCombineXYZ")
        links.new(backing_u, backing_uv.inputs["X"])
        links.new(math("SUBTRACT", 1.0, backing_v), backing_uv.inputs["Y"])
        backing_node = nodes.new("ShaderNodeTexImage")
        backing_node.image = backing
        backing_node.extension = "EXTEND"
        links.new(backing_uv.outputs["Vector"], backing_node.inputs["Vector"])
        in_backing = math(
            "MULTIPLY",
            math("MULTIPLY", math("GREATER_THAN", backing_u, 0.0), math("LESS_THAN", backing_u, 1.0)),
            math("MULTIPLY", math("GREATER_THAN", backing_v, 0.0), math("LESS_THAN", backing_v, 1.0)),
        )
        backing_alpha = math("MULTIPLY", backing_node.outputs["Alpha"], in_backing)
        backing_color = backing_node.outputs["Color"]
    else:
        backing_alpha = None
        backing_color = None

    if backing_alpha is not None:
        under_color = mix_rgba(backing_alpha, start.outputs["Base Color"], backing_color)
    else:
        under_color = start.outputs["Base Color"]
    final_color = mix_rgba(art_alpha, under_color, art_node.outputs["Color"])

    if backing_alpha is not None:
        under_rough = mix_float(backing_alpha, start.outputs["Base Roughness"], BACKING_ROUGHNESS)
        under_metal = mix_float(backing_alpha, start.outputs["Base Metallic"], 0.0)
    else:
        under_rough = start.outputs["Base Roughness"]
        under_metal = start.outputs["Base Metallic"]

    if normal is not None:
        normal_node = nodes.new("ShaderNodeTexImage")
        normal_node.image = normal
        normal_node.extension = "EXTEND"
        links.new(patch_uv.outputs["Vector"], normal_node.inputs["Vector"])
        # Source 2 normal maps are DirectX (-Y green); flip G for Blender's OpenGL tangent space.
        nrm_sep = nodes.new("ShaderNodeSeparateColor")
        links.new(normal_node.outputs["Color"], nrm_sep.inputs["Color"])
        flip_g = nodes.new("ShaderNodeMath")
        flip_g.operation = "SUBTRACT"
        flip_g.inputs[0].default_value = 1.0
        links.new(nrm_sep.outputs["Green"], flip_g.inputs[1])
        nrm_comb = nodes.new("ShaderNodeCombineColor")
        links.new(nrm_sep.outputs["Red"], nrm_comb.inputs["Red"])
        links.new(flip_g.outputs["Value"], nrm_comb.inputs["Green"])
        links.new(nrm_sep.outputs["Blue"], nrm_comb.inputs["Blue"])
        normal_map = nodes.new("ShaderNodeNormalMap")
        normal_map.space = "TANGENT"
        normal_map.uv_map = uv_name
        links.new(nrm_comb.outputs["Color"], normal_map.inputs["Color"])
        # The normal map's alpha carries the embroidered surface's roughness.
        art_rough = normal_node.outputs["Alpha"]
        normal_mix = nodes.new("ShaderNodeMix")
        normal_mix.data_type = "VECTOR"
        normal_mix.clamp_factor = True
        links.new(art_alpha, normal_mix.inputs["Factor"])
        links.new(start.outputs["Base Normal"], normal_mix.inputs["A"])
        links.new(normal_map.outputs["Normal"], normal_mix.inputs["B"])
        normal_norm = nodes.new("ShaderNodeVectorMath")
        normal_norm.operation = "NORMALIZE"
        links.new(normal_mix.outputs["Result"], normal_norm.inputs[0])
        final_normal = normal_norm.outputs["Vector"]
    else:
        art_rough = DEFAULT_ROUGHNESS
        final_normal = start.outputs["Base Normal"]

    links.new(final_color, end.inputs["Color"])
    links.new(mix_float(art_alpha, under_rough, art_rough), end.inputs["Roughness"])
    links.new(mix_float(art_alpha, under_metal, 0.0), end.inputs["Metallic"])
    links.new(final_normal, end.inputs["Normal"])
    return group


def _strip_patch_materials(agent: bpy.types.Object) -> None:
    """Unwrap every patch-layered material on this agent and remove the layers' data."""
    removed_groups: list[bpy.types.NodeTree] = []
    seen_groups: set[int] = set()
    for mesh in _agent_meshes(agent):
        for material_slot in mesh.material_slots:
            material = material_slot.material
            base = _patch_base_material(material)
            if material is None or base is None:
                continue
            if material.node_tree is not None:
                for node in material.node_tree.nodes:
                    if (
                        node.type == "GROUP"
                        and node.node_tree is not None
                        and node.node_tree.name.startswith(PATCH_GROUP_PREFIX)
                    ):
                        ptr = node.node_tree.as_pointer()
                        if ptr not in seen_groups:
                            seen_groups.add(ptr)
                            removed_groups.append(node.node_tree)
            material_slot.material = base
            if material.users == 0:
                bpy.data.materials.remove(material)
    for group in removed_groups:
        if group.users == 0:
            bpy.data.node_groups.remove(group)
    for image in [image for image in bpy.data.images if image.get(PATCH_IMAGE_PROP)]:
        if image.users == 0:
            bpy.data.images.remove(image)


def _wrap_material(base: bpy.types.Material) -> bpy.types.Material:
    wrapped = base.copy()
    wrapped.name = f"{base.name}.patches"
    wrapped[PATCH_BASE_MATERIAL_PROP] = base
    return wrapped


def _chain_layer(
    material: bpy.types.Material,
    session: Session,
    slot: PatchSlot,
    patch: PatchKit,
    uv_name: str,
    *,
    textures=None,
    exported: dict[str, Path | None] | None = None,
) -> None:
    """Add one patch layer on top of the material's current surface."""
    tree = material.node_tree
    bsdf = _principled(material)
    if tree is None or bsdf is None:
        raise RuntimeError(f"{material.name} has no surface to put a patch on.")
    if textures is None:
        values = session.material(patch.vmat_path)
        textures = patches_mod.parse_patch_textures(values)
    if not textures.color:
        raise RuntimeError(f"{patch.label} has no patch art in the game files.")
    art = _load_texture(session, textures.color, "sRGB", exported=exported)
    if art is None:
        raise RuntimeError(f"{patch.label}'s patch art could not be read from the game files.")
    normal = _load_texture(session, textures.normal, "Non-Color", channel_packed=True, exported=exported)
    backing = _load_texture(session, textures.backing or slot.backing, "sRGB", exported=exported)

    group = _build_patch_layer(
        _slot_group_name(patch.vmat_path, slot.index),
        slot,
        art,
        backing,
        normal,
        uv_name,
    )
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    node.label = f"{patches_mod.slot_label(slot.index)}: {patch.label}"
    node[PATCH_SLOT_GROUP_PROP] = slot.index
    node.location = (bsdf.location.x - 360, bsdf.location.y + 40 * slot.index)

    for name, bsdf_name in (
        ("Base Color", "Base Color"),
        ("Base Roughness", "Roughness"),
        ("Base Metallic", "Metallic"),
        ("Base Normal", "Normal"),
    ):
        socket = bsdf.inputs[bsdf_name]
        if socket.links:
            tree.links.new(socket.links[0].from_socket, node.inputs[name])
    if not bsdf.inputs["Roughness"].links:
        node.inputs["Base Roughness"].default_value = float(bsdf.inputs["Roughness"].default_value)
    if not bsdf.inputs["Metallic"].links:
        node.inputs["Base Metallic"].default_value = float(bsdf.inputs["Metallic"].default_value)
    if not bsdf.inputs["Normal"].links:
        geom = tree.nodes.new("ShaderNodeNewGeometry")
        geom.location = (node.location.x - 220, node.location.y - 160)
        tree.links.new(geom.outputs["Normal"], node.inputs["Base Normal"])

    for socket_name in ("Base Color", "Roughness", "Metallic", "Normal"):
        for link in list(bsdf.inputs[socket_name].links):
            tree.links.remove(link)
    tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
    tree.links.new(node.outputs["Roughness"], bsdf.inputs["Roughness"])
    tree.links.new(node.outputs["Metallic"], bsdf.inputs["Metallic"])
    tree.links.new(node.outputs["Normal"], bsdf.inputs["Normal"])


def _rebuild(session: Session, agent: bpy.types.Object, items: list[AppliedPatch]) -> None:
    """Put exactly `items` on the agent, replacing whatever patch layers were there."""
    _strip_patch_materials(agent)
    if not items:
        _store_applied(agent, [])
        return

    by_material: dict[str, list[AppliedPatch]] = {}
    for item in items:
        by_material.setdefault(item.material, []).append(item)

    patch_kits = {kit.name: kit for kit in session.patches()}
    material_plans: list[tuple[str, PatchSlots, list[tuple[PatchSlot, PatchKit, object]]]] = []
    tex_paths: list[str] = []
    for path, wanted in by_material.items():
        try:
            values = session.material(path)
        except (RuntimeError, SetupError):
            continue
        slots = patches_mod.parse_patch_slots(values)
        if slots is None:
            continue
        entries: list[tuple[PatchSlot, PatchKit, object]] = []
        for item in sorted(wanted, key=lambda row: row.slot):
            slot = slots.get(item.slot)
            patch = patch_kits.get(item.name)
            if slot is None or patch is None:
                continue
            textures = patches_mod.parse_patch_textures(session.material(patch.vmat_path))
            if textures.color:
                tex_paths.append(textures.color)
            if textures.normal:
                tex_paths.append(textures.normal)
            backing_path = textures.backing or slot.backing
            if backing_path:
                tex_paths.append(backing_path)
            entries.append((slot, patch, textures))
        if entries:
            material_plans.append((path, slots, entries))

    exported = _export_textures_parallel(session, tex_paths)

    for path, _slots, entries in material_plans:
        # One copy per original material datablock, shared by every slot that uses it.
        copies: dict[bpy.types.Material, bpy.types.Material] = {}
        uv_name = "UVMap"
        for mesh in _agent_meshes(agent):
            mesh_uv = mesh.data.uv_layers[0].name if mesh.data.uv_layers else "UVMap"
            for material_slot in mesh.material_slots:
                base = _unwrap_material(material_slot.material)
                if base is None or _game_material(base) != path:
                    continue
                uv_name = mesh_uv
                wrapped = copies.get(base)
                if wrapped is None:
                    wrapped = _wrap_material(base)
                    copies[base] = wrapped
                material_slot.material = wrapped
        for slot, patch, textures in entries:
            for wrapped in copies.values():
                _chain_layer(wrapped, session, slot, patch, uv_name, textures=textures, exported=exported)
    _store_applied(agent, items)


def apply_patches_batch(
    session: Session,
    context: bpy.types.Context,
    agent: bpy.types.Object,
    specs: list[tuple[PatchKit, int, str]],
    *,
    replace_all: bool = True,
) -> list[AppliedPatch]:
    """Apply multiple agent patches in a single outfit-material rebuild."""
    if agent is None or agent.type != "ARMATURE" or importer.AGENT_KEY_PROP not in agent.keys():
        raise RuntimeError("Select a third-person agent first.")
    if agent.name not in context.view_layer.objects:
        raise RuntimeError(f"{agent.name} is not in this view layer.")
    if replace_all and not specs:
        clear_patches(agent)
        return []
    refs = available_slots(session, agent)
    if not refs:
        raise RuntimeError(f"{agent.name.removesuffix('.skeleton')}'s outfit has no patch slots.")
    by_key: dict[tuple[str, int], AppliedPatch] = {}
    if not replace_all:
        for existing in applied_patches(agent):
            by_key[(existing.material, existing.slot)] = existing
    for patch, slot, material in specs:
        if material:
            chosen = next((ref for ref in refs if ref.slot == int(slot) and ref.material == material), None)
        else:
            candidates = [ref for ref in refs if ref.slot == int(slot)]
            chosen = candidates[0] if candidates else None
        if chosen is None:
            raise RuntimeError(f"The agent has no patch slot {int(slot) + 1}.")
        by_key[(chosen.material, chosen.slot)] = AppliedPatch(
            slot=chosen.slot,
            name=patch.name,
            label=patch.label,
            material=chosen.material,
        )
    items = list(by_key.values())
    _rebuild(session, agent, items)
    return items


def apply_patch(
    session: Session,
    context: bpy.types.Context,
    agent: bpy.types.Object,
    patch: PatchKit,
    slot: int = 0,
    material: str = "",
) -> AppliedPatch:
    """Put a real CS2 patch in one of the agent outfit's own patch slots."""
    if agent is None or agent.type != "ARMATURE" or importer.AGENT_KEY_PROP not in agent.keys():
        raise RuntimeError("Select a third-person agent first.")
    if agent.name not in context.view_layer.objects:
        raise RuntimeError(f"{agent.name} is not in this view layer.")
    refs = available_slots(session, agent)
    if not refs:
        raise RuntimeError(f"{agent.name.removesuffix('.skeleton')}'s outfit has no patch slots.")
    if material:
        chosen = next((ref for ref in refs if ref.slot == int(slot) and ref.material == material), None)
    else:
        candidates = [ref for ref in refs if ref.slot == int(slot)]
        chosen = candidates[0] if candidates else None
    if chosen is None:
        raise RuntimeError(f"The agent has no patch slot {int(slot) + 1}.")
    items = [
        item
        for item in applied_patches(agent)
        if not (item.material == chosen.material and item.slot == chosen.slot)
    ]
    item = AppliedPatch(slot=chosen.slot, name=patch.name, label=patch.label, material=chosen.material)
    items.append(item)
    _rebuild(session, agent, items)
    return item


def remove_patch(
    agent: bpy.types.Object,
    slot: int = 0,
    material: str = "",
    session: Session | None = None,
) -> bool:
    """Take the patch out of one of the agent's slots, leaving the other slots alone."""
    if agent is None or agent.type != "ARMATURE":
        return False
    items = applied_patches(agent)
    remaining = [
        item
        for item in items
        if not (item.slot == int(slot) and (not material or item.material == material))
    ]
    if len(remaining) == len(items):
        return False
    if session is None:
        from . import session as session_module

        session = session_module.get()
    _rebuild(session, agent, remaining)
    return True


def clear_patches(agent: bpy.types.Object) -> int:
    """Remove every patch from the agent and all of the layer data with them."""
    if agent is None or agent.type != "ARMATURE":
        return 0
    count = len(applied_patches(agent))
    _strip_patch_materials(agent)
    _store_applied(agent, [])
    return count


def has_patches(agent: bpy.types.Object | None) -> bool:
    return bool(applied_patches(agent))


def slot_items(session: Session, agent: bpy.types.Object | None) -> list[tuple[str, str, str]]:
    """Dropdown items for the agent's patch slots: one per outfit material and slot."""
    refs = available_slots(session, agent) if agent is not None else []
    items: list[tuple[str, str, str]] = []
    counts: dict[str, int] = {}
    for ref in refs:
        counts[ref.material] = counts.get(ref.material, 0) + 1
    for ref in refs:
        short = ref.material.rsplit("/", 1)[-1].removesuffix(".vmat").replace("_", " ")
        label = patches_mod.slot_label(ref.slot)
        if len(counts) > 1:
            label = f"{label} · {short}"
        items.append((ref.key, label, f"{patches_mod.slot_label(ref.slot)} on {short}"))
    return items or [("NONE", "No patch slots", "This agent's outfit material has no patch slots")]
