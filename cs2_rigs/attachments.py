"""Charms, StatTrak counters, name tags, holstered weapons and the Dual Berettas grip.

The transforms are the game's own attachment points, read from each model's MDAT
block. A weapon's ``keychain``/``stattrak``/``nametag`` point is where the shared
model sits; an agent's ``primary``/``pistol``/``knife`` point is where a holstered
weapon's ``weapon_holster_center`` goes.
"""

from __future__ import annotations

import math
import uuid
from pathlib import Path

import bpy
import numpy as np
from mathutils import Euler, Matrix, Quaternion, Vector

from . import importer
from .core import attachments as attachments_mod
from .core import catalog as catalog_mod
from .core import charm_physics
from .core import composite as composite_mod
from .core import glb as glb_mod
from .core import targets
from .session import Session, SetupError

ROLE_PROP = targets.ROLE_PROP
OWNER_PROP = "cs2rig_attachment_owner"
GROUP_ROOT_PROP = "cs2rig_attachment_root"
SLOT_PROP = "cs2rig_attachment_slot"

CHARM_ROLE = "charm"
STAT_TRAK_ROLE = "stattrak"
NAME_TAG_ROLE = "nametag"
HOLSTERED_ROLE = targets.HOLSTERED_ROLE

HOLSTER_SLOT_PROP = "cs2rig_holster_slot"
HOLSTER_KEY_PROP = targets.HOLSTER_KEY_PROP
DUAL_WIELD_PROP = "cs2rig_dual_wield"
DUAL_WIELD_CONSTRAINT = "CS2 Rigs Dual Wield"

STAT_TRAK_MODEL = "weapons/models/shared/stattrak/stattrak_module.vmdl_c"
NAME_TAG_MODEL = "weapons/models/shared/nametag/nametag_module.vmdl_c"
STAT_TRAK_DISPLAY_MATERIAL = "stattrak_module_display.vmat"
CHARM_CLIP = "idle"

LED_IMAGE_PROP = "cs2rig_stattrak_image"
LED_MATERIAL_PROP = "cs2rig_stattrak_material"
STATTRAK_BASE_UV = "CS2_StatTrak_BaseUV"
STATTRAK_DISPLAY_SLOT_PROP = "cs2rig_stattrak_display_slot"
CHARM_BASE_MATERIAL_PROP = "cs2rig_charm_base_material"
CHARM_PATTERN_MATERIAL_PROP = "cs2rig_charm_pattern_material"
CHARM_PATTERN_IMAGE_PROP = "cs2rig_charm_pattern_image"
CHARM_VMAT_PROP = "cs2rig_charm_vmat"
CHARM_PHYSICS_ACTION_PROP = "cs2rig_charm_physics_action"
LED_WIDTH = 384

_charm_states: dict[str, charm_physics.PendulumState] = {}
_keychain_locators_cache: dict[tuple[str, str], list[attachments_mod.KeychainLocator]] = {}
_baking_charm_physics = False
LED_HEIGHT = 64
LED_CELL = 64
NAME_TAG_MAX_LEN = 20

# 5x7 digits, the shapes a real counter's segments make.
_DIGITS = {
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


def _principled(material: bpy.types.Material | None):
    if material is None or material.node_tree is None:
        return None
    return next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)


def _vmat_name(material: bpy.types.Material | None) -> str:
    if material is None:
        return ""
    try:
        return str(material["vmat"]["Name"])
    except (TypeError, KeyError):
        return ""


def _upstream_image_node(socket, seen: set | None = None):
    """Find the upstream TEX_IMAGE node feeding `socket`, following pass-through nodes."""
    if socket is None or not socket.is_linked:
        return None
    if seen is None:
        seen = set()
    node = socket.links[0].from_node
    if node in seen:
        return None
    seen.add(node)
    if node.type == "TEX_IMAGE" and node.image is not None:
        return node
    for inp in node.inputs:
        found = _upstream_image_node(inp, seen)
        if found is not None:
            return found
    return None


def _image_pixels(image: bpy.types.Image) -> np.ndarray | None:
    """Read a Blender image's pixels as float32 (H, W, 4) top-row-first."""
    width, height = image.size
    if width <= 0 or height <= 0:
        return None
    values = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(values)
    return values.reshape(height, width, 4)[::-1].copy()


def _resize_pixels(pixels: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    if pixels.shape[:2] == shape:
        return pixels
    rows = np.arange(shape[0]) * pixels.shape[0] // shape[0]
    cols = np.arange(shape[1]) * pixels.shape[1] // shape[1]
    return pixels[rows][:, cols]


def _packed_charm_image(name: str, pixels: np.ndarray, owner: str) -> bpy.types.Image:
    height, width = pixels.shape[:2]
    image = bpy.data.images.new(name, width, height, alpha=True)
    image[CHARM_PATTERN_IMAGE_PROP] = owner
    image.pixels.foreach_set(np.ascontiguousarray(pixels[::-1], dtype=np.float32).ravel())
    image.update()
    try:
        image.pack()
    except RuntimeError:
        pass
    return image


def _clean_charm_pattern_data(owner: str) -> None:
    for material in [m for m in bpy.data.materials if m.get(CHARM_PATTERN_MATERIAL_PROP) == owner]:
        if material.users == 0:
            bpy.data.materials.remove(material)
    for image in [i for i in bpy.data.images if i.get(CHARM_PATTERN_IMAGE_PROP) == owner]:
        if image.users == 0:
            bpy.data.images.remove(image)


def _tint_mask_pixels(session: Session, path: str, shape: tuple[int, int]) -> np.ndarray | None:
    if not path:
        return None
    try:
        file_path = str(session.texture(path))
    except (RuntimeError, OSError):
        return None
    existing = next((img for img in bpy.data.images if bpy.path.abspath(img.filepath) == file_path), None)
    loaded = existing if existing is not None else bpy.data.images.load(file_path, check_existing=False)
    try:
        pixels = _image_pixels(loaded)
    finally:
        if existing is None and loaded.users == 0:
            bpy.data.images.remove(loaded)
    if pixels is None:
        return None
    return _resize_pixels(pixels, shape)[..., 0]


def _apply_charm_pattern(
    session: Session,
    objects: list[bpy.types.Object],
    owner: str,
    pattern: int,
) -> bool:
    """Recolor any F_ENABLE_ADJUSTMENTS charm material from its stock base material."""
    pattern = attachments_mod.clamp_pattern(pattern)
    changed = False
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or "cs2rig_sticker_base_material" in mat.keys():
                continue
            base = mat.get(CHARM_BASE_MATERIAL_PROP)
            base_mat = base if isinstance(base, bpy.types.Material) else mat
            vmat_name = str(base_mat.get(CHARM_VMAT_PROP, "")) or _vmat_name(base_mat)
            if not vmat_name:
                continue
            try:
                values = session.material(vmat_name)
            except (RuntimeError, SetupError):
                continue
            if not values.get("F_ENABLE_ADJUSTMENTS"):
                continue
            vmat_text = session.material_text(vmat_name)
            adj = attachments_mod.resolve_charm_adjustments(values, vmat_text, pattern)
            if adj is None:
                if slot.material is not base_mat:
                    slot.link = "OBJECT"
                    slot.material = base_mat
                    changed = True
                continue
            bsdf = _principled(base_mat)
            color_node = _upstream_image_node(bsdf.inputs["Base Color"]) if bsdf is not None else None
            if color_node is None or color_node.image is None:
                continue
            pixels = _image_pixels(color_node.image)
            if pixels is None:
                continue
            mask = _tint_mask_pixels(session, adj["tint_mask"], pixels.shape[:2]) if adj["tint_mask"] else None
            if mask is None:
                mask = np.ones(pixels.shape[:2], dtype=np.float32)
            linear = attachments_mod.adjust_charm_color(
                composite_mod.srgb_to_linear(pixels[..., :3]),
                mask,
                brightness=adj["brightness"],
                contrast=adj["contrast"],
                saturation=adj["saturation"],
                hue=adj["hue"],
            )
            pixels[..., :3] = composite_mod.linear_to_srgb(linear)
            recolored = base_mat.copy()
            recolored.name = f"{base_mat.name} (pattern {pattern})"
            recolored[CHARM_BASE_MATERIAL_PROP] = base_mat
            recolored[CHARM_PATTERN_MATERIAL_PROP] = owner
            recolored_bsdf = _principled(recolored)
            recolored_node = _upstream_image_node(recolored_bsdf.inputs["Base Color"]) if recolored_bsdf is not None else None
            if recolored_node is None:
                bpy.data.materials.remove(recolored)
                continue
            recolored_node.image = _packed_charm_image(recolored.name, pixels, owner)
            slot.link = "OBJECT"
            slot.material = recolored
            changed = True
    _clean_charm_pattern_data(owner)
    return changed


def _unique_collection(name: str) -> bpy.types.Collection:
    base = name
    index = 1
    while name in bpy.data.collections:
        index += 1
        name = f"{base}.{index:03d}"
    collection = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(collection)
    return collection


def _unique_object_name(name: str) -> str:
    base = name
    index = 1
    while name in bpy.data.objects:
        index += 1
        name = f"{base}.{index:03d}"
    return name


def _weapon_model(session: Session, target: bpy.types.Object) -> catalog_mod.Weapon | None:
    key = importer.weapon_key(target)
    if not key:
        return None
    return next((weapon for weapon in catalog_mod.catalog_weapons(session.catalog()) if weapon.key == key), None)


def _weapon_glb(session: Session, weapon: catalog_mod.Weapon) -> Path:
    return importer._export_weapon_glb(session, weapon)


def _agent_glb(session: Session, agent: bpy.types.Object) -> Path:
    key = agent.get(importer.AGENT_KEY_PROP, "")
    if not key:
        raise RuntimeError(f"{agent.name} is not an imported agent.")
    return importer.ensure_model_export(session, session.agent(key))


def _active_body_is_legacy(target: bpy.types.Object) -> bool:
    """True when the old-layout body is the one being shown, so its attachments are the right ones."""
    meshes = [obj for obj in importer.weapon_objects(target) if obj.type == "MESH"]
    legacy, current = targets.select_weapon_bodies(meshes)
    if legacy is not None and not legacy.hide_render and not legacy.hide_get():
        return True
    return current is None and legacy is not None


def attachment_matrix(glb: Path, point: attachments_mod.AttachmentPoint) -> Matrix:
    """The point in the armature's Blender Z-up space: parent bone rest frame plus game offset.

    Source2Viewer exports glTF world transforms in Y-up space while keeping each
    bone's local axes in Source 2's bone frame (+X forward, +Y left, +Z up), and
    bakes a -90 deg Z rotation into imported meshes (+Y forward, +X right). The
    left +90 deg X converts world space to Blender Z-up, and the right +90 deg Z
    cancels the -90 deg Z baked into the imported attachment model.
    """
    try:
        game = Matrix(glb_mod.node_world_matrix(glb_mod.read_json(glb), point.parent_bone))
    except KeyError as exc:
        raise RuntimeError(f"The model has no '{point.parent_bone}' bone for its {point.name} attachment.") from exc
    to_blender = Matrix.Rotation(math.pi / 2, 4, "X")
    undo_gltf_yaw = Matrix.Rotation(math.pi / 2, 4, "Z")
    local = Matrix.Translation(Vector(point.origin_m)) @ Quaternion(point.rotation_wxyz).to_matrix().to_4x4()
    return (to_blender @ game) @ local @ undo_gltf_yaw


def _weapon_point(
    session: Session,
    target: bpy.types.Object,
    name: str,
) -> tuple[attachments_mod.AttachmentPoint, Matrix]:
    weapon = _weapon_model(session, target)
    if weapon is None:
        raise RuntimeError("Select a held or standalone weapon first.")
    points = session.model_attachments(weapon.model_path)
    point = attachments_mod.attachment(name, points, legacy=_active_body_is_legacy(target))
    if point is None:
        raise RuntimeError(f"{weapon.label} has no {name} attachment.")
    return point, attachment_matrix(_weapon_glb(session, weapon), point)


def charm_offset_from_game_position(
    session: Session,
    target: bpy.types.Object,
    position: tuple[float, float, float],
) -> tuple[float, float, float]:
    """Convert a CS2 charm position (model inches) to our UI offset in centimetres.

    Codes (G2, inspect data, cs2inspects) store where the charm sits in the
    weapon model's own space, in inches, rather than a delta from the keychain
    point in centimetres. Resolve it against the weapon's real keychain point and
    express it in the attachment's local frame so the charm lands exactly there.
    """
    if attachments_mod.is_default_charm_position(position):
        return (0.0, 0.0, 0.0)
    _point, matrix = _weapon_point(session, target, "keychain")
    to_blender = Matrix.Rotation(math.pi / 2, 4, "X")
    target_point = to_blender @ Vector(attachments_mod.game_charm_point(position))
    local = matrix.to_3x3().inverted() @ (target_point - matrix.translation)
    return (round(local.x * 100.0, 4), round(local.y * 100.0, 4), round(local.z * 100.0, 4))


def _agent_point(session: Session, agent: bpy.types.Object, name: str) -> tuple[attachments_mod.AttachmentPoint, Matrix]:
    key = agent.get(importer.AGENT_KEY_PROP, "")
    model = session.agent(key)
    points = session.model_attachments(model.model_path)
    point = points.get(name)
    if point is None:
        raise RuntimeError(f"{model.label or key} has no {name} holster attachment.")
    return point, attachment_matrix(_agent_glb(session, agent), point)


def _bone(armature: bpy.types.Object, name: str):
    """A bone by its game name, which writes the side in lower case where Blender capitalises it."""
    bone = armature.data.bones.get(name)
    if bone is None:
        folded = name.casefold()
        bone = next((candidate for candidate in armature.data.bones if candidate.name.casefold() == folded), None)
    return bone


def _parent_to_bone(obj: bpy.types.Object, armature: bpy.types.Object, bone_name: str, local_matrix: Matrix) -> None:
    """Hang `obj` off a bone so its armature-space matrix is `local_matrix`."""
    bone = _bone(armature, bone_name)
    if bone is None:
        raise RuntimeError(f"{armature.name} has no '{bone_name}' bone.")
    obj.parent = armature
    obj.parent_type = "BONE"
    obj.parent_bone = bone.name
    obj.matrix_parent_inverse = (
        Matrix.Translation((0.0, -bone.length, 0.0))
        @ bone.matrix_local.inverted()
        @ local_matrix
    )
    obj.matrix_basis.identity()


def _import_group(context: bpy.types.Context, glb: Path, label: str) -> tuple[list[bpy.types.Object], bpy.types.Object, bpy.types.Collection]:
    actions_before = set(bpy.data.actions)
    objects = importer._import_glb(context, glb)
    for action in [action for action in bpy.data.actions if action not in actions_before]:
        bpy.data.actions.remove(action)
    collection = _unique_collection(label)
    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        collection.objects.link(obj)
    roots = [obj for obj in objects if obj.parent is None]
    if len(roots) != 1:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)
        raise RuntimeError(f"Expected one root object in {glb.name}, found {len(roots)}.")
    return objects, roots[0], collection


def _tag_group(objects: list[bpy.types.Object], role: str, owner: str, root: bpy.types.Object, *, slot: int = 0) -> None:
    for obj in objects:
        obj[ROLE_PROP] = role
        obj[OWNER_PROP] = owner
        obj[GROUP_ROOT_PROP] = obj is root
        obj[SLOT_PROP] = slot


def _owned(role: str, owner: str) -> list[bpy.types.Object]:
    return [
        obj
        for obj in bpy.data.objects
        if obj.get(ROLE_PROP) == role and obj.get(OWNER_PROP) == owner
    ]


def _material_images(material: bpy.types.Material) -> set[bpy.types.Image]:
    if material.node_tree is None:
        return set()
    return {
        node.image
        for node in material.node_tree.nodes
        if node.type == "TEX_IMAGE" and node.image is not None
    }


def _remove_owned(role: str, owner: str) -> None:
    objects = _owned(role, owner)
    if not objects:
        return
    collections = {collection for obj in objects for collection in obj.users_collection}
    meshes = {obj.data for obj in objects if obj.type == "MESH" and obj.data is not None}
    armatures = {obj.data for obj in objects if obj.type == "ARMATURE" and obj.data is not None}
    curves = {obj.data for obj in objects if obj.type == "FONT" and obj.data is not None}
    materials: set[bpy.types.Material] = set()
    for obj in objects:
        for slot in getattr(obj, "material_slots", ()):
            if slot.material is not None:
                materials.add(slot.material)
    for mesh in meshes:
        for mat in mesh.materials:
            if mat is not None:
                materials.add(mat)
    for mat in list(materials):
        base = mat.get(CHARM_BASE_MATERIAL_PROP)
        if isinstance(base, bpy.types.Material):
            materials.add(base)
    images: set[bpy.types.Image] = set()
    for mat in materials:
        images.update(_material_images(mat))
    for obj in objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for arm in armatures:
        if arm.users == 0:
            bpy.data.armatures.remove(arm)
    for curve in curves:
        if curve.users == 0:
            bpy.data.curves.remove(curve)
    for collection in collections:
        if collection.users == 0 or (not collection.objects and not collection.children):
            bpy.data.collections.remove(collection)
    while materials:
        removed = [mat for mat in materials if mat.users == 0]
        if not removed:
            break
        for mat in removed:
            materials.discard(mat)
            bpy.data.materials.remove(mat)
    for image in images:
        if image.users == 0:
            bpy.data.images.remove(image)


def _owner(root: bpy.types.Object) -> str:
    old = importer.peek_instance_id(root)
    new = importer.instance_id(root)
    if old and new != old:
        # Duplicated weapons share the original's instance id until minted here;
        # re-stamp their child attachments so they belong exclusively to the copy.
        for child in root.children_recursive:
            if child.get(OWNER_PROP) == old and child.get(ROLE_PROP) in (CHARM_ROLE, STAT_TRAK_ROLE, NAME_TAG_ROLE):
                child[OWNER_PROP] = new
    return new


def _store(root: bpy.types.Object, prop: str, raw: str | None) -> None:
    if raw:
        root[prop] = raw
    elif prop in root.keys():
        del root[prop]


def _export_charm(session: Session, charm: attachments_mod.Charm) -> Path:
    out_dir = session.cache.model_dir(f"charm/{charm.name}")
    try:
        return session.export_model(charm.vmdl_c, out_dir, [CHARM_CLIP], materials=True)
    except RuntimeError:
        return session.converter.export(session.install.main_package, charm.vmdl_c, out_dir, (), True)


def _export_shared(session: Session, folder: str, model: str) -> Path:
    out_dir = session.cache.model_dir(f"shared/{folder}")
    return session.converter.export(session.install.main_package, model, out_dir, (), True)


def _load_texture(session: Session, path: str) -> bpy.types.Image | None:
    if not path:
        return None
    try:
        image = bpy.data.images.load(str(session.texture(path)), check_existing=True)
    except (RuntimeError, OSError):
        return None
    if image.packed_file is None:
        image.pack()
    return image


def _apply_charm_material(session: Session, objects: list[bpy.types.Object], vmat_path: str) -> None:
    """A workshop charm's art lives in its keychain_material, not in the blank model."""
    if not vmat_path:
        return
    try:
        values = session.material(vmat_path)
    except (RuntimeError, SetupError):
        return
    color = _load_texture(session, str(values.get("g_tColor", "")))
    normal = _load_texture(session, str(values.get("g_tNormal", "")))
    if color is None:
        return
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            bsdf = _principled(material)
            if material is None or bsdf is None or material.node_tree is None:
                continue
            material[CHARM_VMAT_PROP] = vmat_path
            tree = material.node_tree
            color_node = tree.nodes.new("ShaderNodeTexImage")
            color_node.image = color
            color_node.location = (bsdf.location.x - 400, bsdf.location.y + 250)
            for link in list(bsdf.inputs["Base Color"].links):
                tree.links.remove(link)
            tree.links.new(color_node.outputs["Color"], bsdf.inputs["Base Color"])
            if normal is not None:
                normal_node = tree.nodes.new("ShaderNodeTexImage")
                normal_node.image = normal
                normal_node.location = (bsdf.location.x - 650, bsdf.location.y - 100)
                normal_map = tree.nodes.new("ShaderNodeNormalMap")
                normal_map.location = (bsdf.location.x - 300, bsdf.location.y - 100)
                tree.links.new(normal_node.outputs["Color"], normal_map.inputs["Color"])
                for link in list(bsdf.inputs["Normal"].links):
                    tree.links.remove(link)
                tree.links.new(normal_map.outputs["Normal"], bsdf.inputs["Normal"])


def charm_state(target: bpy.types.Object | None) -> attachments_mod.AttachedCharm | None:
    root = importer.weapon_root(target) if target is not None else None
    if root is None:
        return None
    return attachments_mod.deserialize_charm(str(root.get(attachments_mod.CHARM_PROP, "")))


def stat_trak_state(target: bpy.types.Object | None) -> attachments_mod.AttachedStatTrak | None:
    root = importer.weapon_root(target) if target is not None else None
    if root is None:
        return None
    return attachments_mod.deserialize_stattrak(str(root.get(attachments_mod.STAT_TRAK_PROP, "")))


def name_tag_state(target: bpy.types.Object | None) -> attachments_mod.AttachedNameTag | None:
    root = importer.weapon_root(target) if target is not None else None
    if root is None:
        return None
    return attachments_mod.deserialize_name_tag(str(root.get(attachments_mod.NAME_TAG_PROP, "")))


def ensure_agent_holster_ownership(agent: bpy.types.Object) -> str:
    """Deduplicate a Shift+D agent's instance id and stamp ownership on its own holstered children."""
    old = importer.peek_instance_id(agent)
    new = importer.instance_id(agent)
    for obj in agent.children_recursive:
        if obj.get(ROLE_PROP) == HOLSTERED_ROLE and obj.get(GROUP_ROOT_PROP):
            if obj.get(OWNER_PROP) != new:
                obj[OWNER_PROP] = new
            # Deduplicate the holstered weapon root's instance id and re-stamp its own attachments.
            _owner(obj)
    if old and new != old:
        _sync_holstered_prop(agent)
    return new


def holstered_roots(agent: bpy.types.Object | None) -> list[bpy.types.Object]:
    """Live holstered weapon root objects attached to `agent`, ordered by slot then name."""
    if agent is None or agent.type != "ARMATURE":
        return []
    owner = agent.get(importer.INSTANCE_PROP, "")
    found: list[bpy.types.Object] = []
    for obj in bpy.data.objects:
        if obj.get(ROLE_PROP) != HOLSTERED_ROLE or not obj.get(GROUP_ROOT_PROP):
            continue
        parent_agent = targets.agent_above(obj)
        if parent_agent is agent:
            found.append(obj)
        elif parent_agent is None and owner and obj.get(OWNER_PROP) == owner:
            found.append(obj)
    slot_rank = {slot: index for index, slot in enumerate(attachments_mod.HOLSTER_SLOTS)}
    found.sort(key=lambda obj: (slot_rank.get(str(obj.get(HOLSTER_SLOT_PROP, "primary")), 99), obj.name))
    return found


def _sync_holstered_prop(agent: bpy.types.Object | None) -> list[attachments_mod.HolsteredWeapon]:
    if agent is None or agent.type != "ARMATURE":
        return []
    items = [
        attachments_mod.HolsteredWeapon(
            key=str(obj.get(HOLSTER_KEY_PROP, "")),
            slot=str(obj.get(HOLSTER_SLOT_PROP, "primary")),
        )
        for obj in holstered_roots(agent)
        if obj.get(HOLSTER_KEY_PROP) and obj.get(HOLSTER_SLOT_PROP) in attachments_mod.HOLSTER_SLOTS
    ]
    if items:
        agent[attachments_mod.HOLSTERED_PROP] = attachments_mod.serialize_holstered(items)
    elif attachments_mod.HOLSTERED_PROP in agent.keys():
        del agent[attachments_mod.HOLSTERED_PROP]
    return items


def holstered_weapons(agent: bpy.types.Object | None) -> list[attachments_mod.HolsteredWeapon]:
    if agent is None or agent.type != "ARMATURE":
        return []
    roots = holstered_roots(agent)
    if roots:
        return [
            attachments_mod.HolsteredWeapon(
                key=str(obj.get(HOLSTER_KEY_PROP, "")),
                slot=str(obj.get(HOLSTER_SLOT_PROP, "primary")),
            )
            for obj in roots
            if obj.get(HOLSTER_KEY_PROP) and obj.get(HOLSTER_SLOT_PROP) in attachments_mod.HOLSTER_SLOTS
        ]
    return attachments_mod.deserialize_holstered(str(agent.get(attachments_mod.HOLSTERED_PROP, "")))


def _clean_led_material(owner: str) -> None:
    for material in [m for m in bpy.data.materials if m.get(LED_MATERIAL_PROP) == owner]:
        if material.users == 0:
            bpy.data.materials.remove(material)
    for image in [i for i in bpy.data.images if i.get(LED_IMAGE_PROP) == owner]:
        if image.users == 0:
            bpy.data.images.remove(image)


def _led_pixels(kills: int) -> list[float]:
    """The six digits as linear RGB floats, bottom row first, for Blender's image pixels."""
    text = attachments_mod.format_kills(kills)
    pixels = [0.002, 0.0015, 0.001, 1.0] * (LED_WIDTH * LED_HEIGHT)

    def put(x: int, y: int) -> None:
        if 0 <= x < LED_WIDTH and 0 <= y < LED_HEIGHT:
            index = (y * LED_WIDTH + x) * 4
            pixels[index:index + 4] = [1.0, 0.11, 0.004, 1.0]
            # A dim neighbour gives the LED a little bloom in a render.
            for dx, dy in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < LED_WIDTH and 0 <= ny < LED_HEIGHT:
                    neighbour = (ny * LED_WIDTH + nx) * 4
                    if pixels[neighbour] < 0.2:
                        pixels[neighbour:neighbour + 3] = [0.16, 0.018, 0.001]

    cell = LED_CELL
    dot = 7
    for position, char in enumerate(text):
        glyph = _DIGITS.get(char)
        if glyph is None:
            continue
        glyph_width = 5 * dot
        glyph_height = 7 * dot
        left = position * cell + (cell - glyph_width) // 2
        bottom = (LED_HEIGHT - glyph_height) // 2
        for row, line in enumerate(glyph):
            for column, bit in enumerate(line):
                if bit != "1":
                    continue
                base_x = left + column * dot
                base_y = bottom + (6 - row) * dot
                for y in range(base_y, base_y + dot - 1):
                    for x in range(base_x, base_x + dot - 1):
                        put(x, y)
    return pixels


def _make_led_material(owner: str, image: bpy.types.Image) -> bpy.types.Material:
    material = bpy.data.materials.new(_unique_object_name(f"CS2 StatTrak LED {owner[:6]}"))
    material[LED_MATERIAL_PROP] = owner
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.location = (100, 0)
    emission.inputs["Strength"].default_value = 3.5
    texture = tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.interpolation = "Closest"
    texture.location = (-250, 0)
    tree.links.new(texture.outputs["Color"], emission.inputs["Color"])
    tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    return material


def _led_image(owner: str, kills: int) -> bpy.types.Image:
    name = f"CS2 StatTrak {owner[:8]}"
    image = bpy.data.images.get(name)
    if image is None:
        image = bpy.data.images.new(name, LED_WIDTH, LED_HEIGHT, alpha=False, float_buffer=False)
        image[LED_IMAGE_PROP] = owner
        image.colorspace_settings.name = "sRGB"
    image.pixels[:] = _led_pixels(kills)
    image.update()
    if image.packed_file is None:
        try:
            image.pack()
        except RuntimeError:
            pass
    return image


def _display_faces(obj: bpy.types.Object, display_slot: int):
    mesh = obj.data
    indices = [poly.index for poly in mesh.polygons if poly.material_index == display_slot]
    if not indices:
        return None
    vertices = {index for poly_index in indices for index in mesh.polygons[poly_index].vertices}
    points = [mesh.vertices[index].co.copy() for index in vertices]
    low = Vector(min(point[i] for point in points) for i in range(3))
    high = Vector(max(point[i] for point in points) for i in range(3))
    normal = Vector((0.0, 0.0, 0.0))
    for poly_index in indices:
        normal += mesh.polygons[poly_index].normal
    if normal.length < 1e-8:
        normal = Vector((1.0, 0.0, 0.0))
    normal.normalize()
    return low, high, normal


def _build_led(context: bpy.types.Context, module: bpy.types.Object, display_slot: int, owner: str, kills: int) -> bpy.types.Object:
    faces = _display_faces(module, display_slot)
    if faces is None:
        raise RuntimeError("The StatTrak module has no display faces.")
    low, high, normal = faces
    size = high - low
    # The game display is a horizontal window: digits read left-to-right along
    # its long axis (local Y) and stand upright along its height axis (local Z).
    axes = sorted(range(3), key=lambda axis: size[axis], reverse=True)
    long_axis, short_axis, normal_axis = axes[0], axes[1], axes[2]
    center = (low + high) * 0.5
    center[normal_axis] = high[normal_axis] + 0.00035

    u = Vector((0.0, 0.0, 0.0))
    u[long_axis] = 1.0
    v = Vector((0.0, 0.0, 0.0))
    v[short_axis] = 1.0
    if u.cross(v).dot(normal) < 0:
        u.negate()
    half_u = size[long_axis] * 0.46
    half_v = size[short_axis] * 0.44

    mesh = bpy.data.meshes.new(_unique_object_name("CS2 StatTrak LED"))
    vertices = [
        center - u * half_u - v * half_v,
        center + u * half_u - v * half_v,
        center + u * half_u + v * half_v,
        center - u * half_u + v * half_v,
    ]
    mesh.from_pydata([tuple(vertex) for vertex in vertices], [], [(0, 1, 2, 3)])
    mesh.update()
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop, (uu, vv) in zip(mesh.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        uv_layer.data[loop.index].uv = (uu, vv)

    image = _led_image(owner, kills)
    material = _make_led_material(owner, image)
    mesh.materials.append(material)

    led = bpy.data.objects.new(_unique_object_name("CS2 StatTrak LED"), mesh)
    module.users_collection[0].objects.link(led)
    led.parent = module
    led.matrix_parent_inverse.identity()
    led.matrix_basis.identity()
    return led


def _display_material(material: bpy.types.Material) -> bpy.types.Material:
    """A black backing for the game display, so only our LED plane lights up."""
    replacement = material.copy()
    replacement.name = f"{material.name}.led_backing"
    replacement.use_nodes = True
    tree = replacement.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
    shader.inputs["Base Color"].default_value = (0.004, 0.004, 0.005, 1.0)
    shader.inputs["Roughness"].default_value = 0.35
    tree.links.new(shader.outputs["BSDF"], output.inputs["Surface"])
    return replacement


def _find_stattrak_display(
    session: Session,
    objects: list[bpy.types.Object],
) -> tuple[bpy.types.Object | None, int | None, str]:
    """Find the StatTrak display mesh object, its display material slot index, and its vmat path."""
    for obj in objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        for index, slot in enumerate(obj.material_slots):
            material = slot.material
            if material is None:
                continue
            vmat_name = _vmat_name(material)
            if STAT_TRAK_DISPLAY_MATERIAL in vmat_name:
                return obj, index, vmat_name
            if vmat_name:
                try:
                    if session.material(vmat_name).get("F_STATTRAK"):
                        return obj, index, vmat_name
                except (RuntimeError, SetupError):
                    pass
    return None, None, ""


def _has_native_stattrak_digits(obj: bpy.types.Object, slot_index: int) -> bool:
    mesh = obj.data
    if mesh is None or not mesh.uv_layers:
        return False
    layer = mesh.uv_layers[0]
    for polygon in mesh.polygons:
        if polygon.material_index != slot_index:
            continue
        for loop in polygon.loop_indices:
            if 1.0 - layer.data[loop].uv[1] < 0.0:
                return True
    return False


def _apply_native_stattrak_uvs(obj: bpy.types.Object, slot_index: int, kills: int) -> bool:
    mesh = obj.data
    if mesh is None or not mesh.uv_layers:
        return False
    active = mesh.uv_layers[0]
    base = mesh.uv_layers.get(STATTRAK_BASE_UV)
    if base is None:
        base = mesh.uv_layers.new(name=STATTRAK_BASE_UV, do_init=False)
        for index in range(len(active.data)):
            base.data[index].uv = active.data[index].uv
    mesh.uv_layers.active_index = 0
    if hasattr(active, "active_render"):
        active.active_render = True
    shifted = False
    for polygon in mesh.polygons:
        if polygon.material_index != slot_index:
            continue
        for loop in polygon.loop_indices:
            base_u, base_v = base.data[loop].uv
            if 1.0 - base_v < 0.0:
                active.data[loop].uv = (attachments_mod.stattrak_u(base_u, kills), base_v)
                shifted = True
    if shifted:
        mesh.update()
    return shifted


def _setup_native_stattrak(
    session: Session,
    objects: list[bpy.types.Object],
    owner: str,
    kills: int,
) -> bool:
    """Shift the native StatTrak digit polygons onto their atlas cells and wire self-illumination."""
    obj, slot_index, vmat_name = _find_stattrak_display(session, objects)
    if obj is None or slot_index is None or not _has_native_stattrak_digits(obj, slot_index):
        return False
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    if not _apply_native_stattrak_uvs(obj, slot_index, kills):
        return False
    base_mat = obj.material_slots[slot_index].material
    if base_mat is not None:
        glowing = base_mat.copy()
        glowing.name = f"{base_mat.name}.stattrak"
        glowing[LED_MATERIAL_PROP] = owner
        bsdf = _principled(glowing)
        color_node = _upstream_image_node(bsdf.inputs["Base Color"]) if bsdf is not None else None
        brightness = 2.5
        if vmat_name:
            try:
                values = session.material(vmat_name)
                raw_brightness = float(values.get("g_flSelfIllumBrightness", 0.0) or 0.0)
                if raw_brightness > 0.5:
                    brightness = raw_brightness
            except (RuntimeError, SetupError, TypeError, ValueError):
                pass
        if bsdf is not None and color_node is not None and glowing.node_tree is not None:
            glowing.node_tree.links.new(color_node.outputs["Color"], bsdf.inputs["Emission Color"])
            bsdf.inputs["Emission Strength"].default_value = brightness
        obj.material_slots[slot_index].link = "OBJECT"
        obj.material_slots[slot_index].material = glowing
    obj[STATTRAK_DISPLAY_SLOT_PROP] = int(slot_index)
    return True


def _set_display_material(objects: list[bpy.types.Object]) -> int | None:
    """Replace the game's dynamic display material and return its slot index."""
    for obj in objects:
        if obj.type != "MESH":
            continue
        for index, material in enumerate(obj.data.materials):
            if material is not None and STAT_TRAK_DISPLAY_MATERIAL in _vmat_name(material):
                backing = _display_material(material)
                obj.data.materials[index] = backing
                return index
    return None


def _sticker_kit_by_id(session: Session, sticker_id: int):
    if int(sticker_id or 0) <= 0:
        return None
    return next((kit for kit in session.stickers() if kit.id == int(sticker_id)), None)


def _charm_armature(owner: str, root: bpy.types.Object | None = None) -> bpy.types.Object | None:
    if root is not None:
        direct = next(
            (obj for obj in root.children_recursive if obj.type == "ARMATURE" and obj.get(ROLE_PROP) == CHARM_ROLE),
            None,
        )
        if direct is not None:
            return direct
    return next((obj for obj in _owned(CHARM_ROLE, owner) if obj.type == "ARMATURE"), None)


def _mat3_tuple(matrix: Matrix) -> charm_physics.Mat3:
    return (
        (float(matrix[0][0]), float(matrix[0][1]), float(matrix[0][2])),
        (float(matrix[1][0]), float(matrix[1][1]), float(matrix[1][2])),
        (float(matrix[2][0]), float(matrix[2][1]), float(matrix[2][2])),
    )


def _charm_bones(armature: bpy.types.Object):
    if armature is None or armature.type != "ARMATURE" or armature.pose is None:
        return None
    pb2 = armature.pose.bones.get("joint2")
    pb3 = armature.pose.bones.get("joint3")
    if pb2 is None or pb3 is None:
        return None
    b2 = _mat3_tuple(pb2.bone.matrix_local.to_3x3())
    b3 = _mat3_tuple(pb3.bone.matrix_local.to_3x3())
    return pb2, pb3, b2, b3


def _charm_pivot_and_mount(armature: bpy.types.Object, pb2) -> tuple[charm_physics.Vec3, charm_physics.Mat3]:
    world = armature.matrix_world
    pivot = world @ pb2.bone.head_local
    return (float(pivot.x), float(pivot.y), float(pivot.z)), _mat3_tuple(world.to_3x3())


def _apply_charm_quats(pb2, pb3, q2: charm_physics.Quat, q3: charm_physics.Quat) -> None:
    pb2.rotation_mode = "QUATERNION"
    pb2.rotation_quaternion = Quaternion(q2)
    pb3.rotation_mode = "QUATERNION"
    pb3.rotation_quaternion = Quaternion(q3)


def _reset_charm_bones(armature: bpy.types.Object | None) -> None:
    bones = _charm_bones(armature) if armature is not None else None
    if bones is None:
        return
    pb2, pb3, _b2, _b3 = bones
    _apply_charm_quats(pb2, pb3, charm_physics.IDENTITY_QUAT, charm_physics.IDENTITY_QUAT)


def _has_baked_charm_action(armature: bpy.types.Object | None) -> bool:
    if armature is None or armature.animation_data is None or armature.animation_data.action is None:
        return False
    return bool(armature.animation_data.action.get(CHARM_PHYSICS_ACTION_PROP))


def _remove_charm_action(armature: bpy.types.Object | None, owner: str) -> None:
    detached = None
    if armature is not None and armature.animation_data is not None:
        act = armature.animation_data.action
        if act is not None and act.get(CHARM_PHYSICS_ACTION_PROP):
            detached = act
            armature.animation_data.action = None
    if detached is not None and detached.users == 0:
        bpy.data.actions.remove(detached)
    for act in [a for a in bpy.data.actions if a.get(CHARM_PHYSICS_ACTION_PROP) == owner]:
        if act.users == 0:
            bpy.data.actions.remove(act)


def _charm_physics_params(state: attachments_mod.AttachedCharm) -> charm_physics.CharmPhysicsParams:
    return charm_physics.CharmPhysicsParams(damping=float(state.damping))


def update_charm_gravity(target: bpy.types.Object | None, *, frame: int | None = None) -> bool:
    """Orient an attached physics-enabled charm's joint2/joint3 to hang cleanly with world gravity."""
    root = importer.weapon_root(target) if target is not None else None
    state = charm_state(root) if root is not None else None
    if root is None or state is None or not state.physics:
        return False
    owner = _owner(root)
    armature = _charm_armature(owner, root)
    bones = _charm_bones(armature) if armature is not None else None
    if armature is None or bones is None:
        return False
    pb2, pb3, b2, b3 = bones
    pivot, mount_rot = _charm_pivot_and_mount(armature, pb2)
    params = _charm_physics_params(state)
    q2, q3 = charm_physics.static_gravity_hang(mount_rot, params=params, bone2_rot=b2, bone3_rot=b3)
    _apply_charm_quats(pb2, pb3, q2, q3)
    _charm_states[armature.as_pointer()] = charm_physics.initial_state(pivot, mount_rot, params=params, frame=frame)
    return True


def set_charm_physics(target: bpy.types.Object | None, enabled: bool) -> bool:
    """Enable or disable gravity/pendulum physics on the attached charm."""
    root = importer.weapon_root(target) if target is not None else None
    state = charm_state(root) if root is not None else None
    if root is None or state is None:
        return False
    owner = _owner(root)
    updated = attachments_mod.AttachedCharm(
        name=state.name,
        label=state.label,
        model=state.model,
        slot=state.slot,
        offset=state.offset,
        scale=state.scale,
        pattern=state.pattern,
        wrapped_sticker=state.wrapped_sticker,
        physics=bool(enabled),
        damping=state.damping,
    )
    _store(root, attachments_mod.CHARM_PROP, attachments_mod.serialize_charm(updated))
    armature = _charm_armature(owner, root)
    if enabled:
        update_charm_gravity(root)
    else:
        if armature is not None:
            _charm_states.pop(armature.as_pointer(), None)
        _remove_charm_action(armature, owner)
        _reset_charm_bones(armature)
    return True


def bake_charm_physics(context: bpy.types.Context, target: bpy.types.Object | None) -> int:
    """Bake 2-link pendulum swing keyframes onto joint2/joint3 across [frame_start, frame_end]."""
    global _baking_charm_physics
    root = importer.weapon_root(target) if target is not None else None
    state = charm_state(root) if root is not None else None
    if root is None or state is None:
        raise RuntimeError("Attach a charm first.")
    owner = _owner(root)
    armature = _charm_armature(owner, root)
    bones = _charm_bones(armature) if armature is not None else None
    if armature is None or bones is None:
        raise RuntimeError("This charm has no pendulum bones to bake.")
    pb2, pb3, b2, b3 = bones
    if not state.physics:
        set_charm_physics(root, True)
        state = charm_state(root) or state

    scene = context.scene
    start_frame = int(scene.frame_start)
    end_frame = int(scene.frame_end)
    if end_frame < start_frame:
        end_frame = start_frame
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    orig_frame = int(scene.frame_current)

    _remove_charm_action(armature, owner)
    _reset_charm_bones(armature)

    samples: list[tuple[charm_physics.Vec3, charm_physics.Mat3]] = []
    _baking_charm_physics = True
    try:
        for frame in range(start_frame, end_frame + 1):
            scene.frame_set(frame)
            depsgraph = context.evaluated_depsgraph_get()
            eval_arm = armature.evaluated_get(depsgraph)
            pivot = eval_arm.matrix_world @ pb2.bone.head_local
            samples.append(
                (
                    (float(pivot.x), float(pivot.y), float(pivot.z)),
                    _mat3_tuple(eval_arm.matrix_world.to_3x3()),
                )
            )
    finally:
        _baking_charm_physics = False

    params = _charm_physics_params(state)
    baked = charm_physics.bake_pendulum(samples, fps, params=params, bone2_rot=b2, bone3_rot=b3)

    action = bpy.data.actions.new(_unique_object_name(f"CS2 Charm Physics {state.name or owner[:6]}"))
    action[CHARM_PHYSICS_ACTION_PROP] = owner
    anim = armature.animation_data_create()
    anim.action = action
    if hasattr(action, "slots") and hasattr(anim, "action_slot"):
        slot = next((s for s in action.slots if s.target_id_type == "OBJECT"), None)
        if slot is None:
            slot = action.slots.new(id_type="OBJECT", name=armature.name)
        anim.action_slot = slot

    _baking_charm_physics = True
    try:
        for offset_idx, (q2, q3) in enumerate(baked):
            frame = start_frame + offset_idx
            _apply_charm_quats(pb2, pb3, q2, q3)
            pb2.keyframe_insert(data_path="rotation_quaternion", frame=frame)
            pb3.keyframe_insert(data_path="rotation_quaternion", frame=frame)
        scene.frame_set(orig_frame)
    finally:
        _baking_charm_physics = False
    _charm_states.pop(armature.as_pointer(), None)
    return len(baked)


def clear_charm_physics(target: bpy.types.Object | None) -> bool:
    """Remove any baked charm physics action and reset the charm to a clean hang (or rest pose if off)."""
    root = importer.weapon_root(target) if target is not None else None
    state = charm_state(root) if root is not None else None
    if root is None or state is None:
        return False
    owner = _owner(root)
    armature = _charm_armature(owner, root)
    if armature is not None:
        _charm_states.pop(armature.as_pointer(), None)
    _remove_charm_action(armature, owner)
    _reset_charm_bones(armature)
    if state.physics:
        update_charm_gravity(root)
    return True


@bpy.app.handlers.persistent
def reset_charm_physics_state(*_args) -> None:
    _charm_states.clear()


@bpy.app.handlers.persistent
def _on_frame_change_post(scene, depsgraph=None) -> None:
    if _baking_charm_physics or scene is None:
        return
    frame = int(scene.frame_current)
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    dt = 1.0 / max(1.0, fps)
    seen_arms: set[int] = set()
    for obj in bpy.data.objects:
        raw = obj.get(attachments_mod.CHARM_PROP)
        if not raw:
            continue
        state = attachments_mod.deserialize_charm(str(raw))
        if state is None or not state.physics:
            continue
        owner = obj.get(importer.INSTANCE_PROP, "")
        armature = _charm_armature(owner, obj)
        if armature is None or _has_baked_charm_action(armature):
            continue
        arm_key = armature.as_pointer()
        if arm_key in seen_arms:
            continue
        seen_arms.add(arm_key)
        bones = _charm_bones(armature)
        if bones is None:
            continue
        pb2, pb3, b2, b3 = bones
        eval_arm = armature.evaluated_get(depsgraph) if depsgraph is not None else armature
        pivot_v = eval_arm.matrix_world @ pb2.bone.head_local
        pivot = (float(pivot_v.x), float(pivot_v.y), float(pivot_v.z))
        mount_rot = _mat3_tuple(eval_arm.matrix_world.to_3x3())
        params = _charm_physics_params(state)
        prev = _charm_states.get(arm_key)
        if prev is not None and prev.last_frame is not None and frame == prev.last_frame + 1:
            new_state, q2, q3 = charm_physics.step_pendulum(
                prev,
                pivot,
                mount_rot,
                dt,
                params=params,
                bone2_rot=b2,
                bone3_rot=b3,
                frame=frame,
            )
            _charm_states[arm_key] = new_state
        else:
            q2, q3 = charm_physics.static_gravity_hang(
                mount_rot,
                params=params,
                bone2_rot=b2,
                bone3_rot=b3,
            )
            _charm_states[arm_key] = charm_physics.initial_state(
                pivot,
                mount_rot,
                params=params,
                frame=frame,
            )
        _apply_charm_quats(pb2, pb3, q2, q3)


def register_handlers() -> None:
    if _on_frame_change_post not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(_on_frame_change_post)
    if reset_charm_physics_state not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(reset_charm_physics_state)
    if reset_charm_physics_state not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(reset_charm_physics_state)


def unregister_handlers() -> None:
    _charm_states.clear()
    if _on_frame_change_post in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(_on_frame_change_post)
    if reset_charm_physics_state in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(reset_charm_physics_state)
    if reset_charm_physics_state in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(reset_charm_physics_state)


def _weapon_keychain_locators(session: Session, weapon: catalog_mod.Weapon) -> list[attachments_mod.KeychainLocator]:
    path = weapon.model_path.replace("\\", "/")
    if not path.endswith("_c"):
        path += "_c"
    cache_key = (str(session.cache.attachments_dir), path)
    cached = _keychain_locators_cache.get(cache_key)
    if cached is None:
        cached = attachments_mod.load_or_build_keychain_locators(
            session.converter, session.install.main_package, session.cache.attachments_dir, path
        )
        _keychain_locators_cache[cache_key] = cached
    return cached


def _resolve_charm_mount(
    session: Session,
    target: bpy.types.Object,
    root: bpy.types.Object,
    offset: tuple[float, float, float],
    scale: float,
) -> tuple[str, Matrix]:
    """Compute the charm's parent bone and armature-space mount matrix.

    Keeps `offset` (cm) in the weapon's base `keychain` attachment frame for smooth
    UI sliders and backward compatibility, then queries `KeychainMarkup` quads at
    the target point in weapon inches so rear-slide, angled, and silencer mounts
    align `+X` cleanly along the surface outward normal and parent to the locator's
    bone (e.g. `slide`, `silencer`, `clip`, `magazine`).
    """
    weapon = _weapon_model(session, target)
    point, matrix = _weapon_point(session, target, "keychain")
    scale_mat = Matrix.Diagonal((scale, scale, scale, 1.0))
    if weapon is not None:
        locators = _weapon_keychain_locators(session, weapon)
        if locators:
            target_pos = matrix @ (Vector(offset) * 0.01)
            game_in = attachments_mod.blender_point_to_game_inches((target_pos.x, target_pos.y, target_pos.z))
            legacy = _active_body_is_legacy(target)
            locator = attachments_mod.resolve_keychain_locator(locators, game_in, legacy=legacy)
            if locator is None:
                locator = attachments_mod.resolve_keychain_locator(locators, game_in)
            if locator is not None:
                x_axis, y_axis, z_axis = attachments_mod.locator_mount_basis(locator.normal)
                rot = Matrix((
                    (x_axis[0], y_axis[0], z_axis[0], 0.0),
                    (x_axis[1], y_axis[1], z_axis[1], 0.0),
                    (x_axis[2], y_axis[2], z_axis[2], 0.0),
                    (0.0, 0.0, 0.0, 1.0),
                ))
                placement = Matrix.Translation(target_pos) @ rot @ scale_mat
                bone_name = (
                    locator.bone_name
                    if (locator.bone_name and _bone(root, locator.bone_name) is not None)
                    else point.parent_bone
                )
                return bone_name, placement
    placement = matrix @ Matrix.Translation(Vector(offset) * 0.01) @ scale_mat
    return point.parent_bone, placement


def attach_charm(
    session: Session,
    context: bpy.types.Context,
    target: bpy.types.Object,
    charm: attachments_mod.Charm,
    *,
    slot: int = attachments_mod.CHARM_SLOT,
    offset: tuple[float, float, float] = (0.0, 0.0, 0.0),
    scale: float = 1.0,
    pattern: int = 0,
    wrapped_sticker: int = 0,
    physics: bool = True,
    damping: float = charm_physics.DEFAULT_DAMPING,
) -> attachments_mod.AttachedCharm:
    """Put a real CS2 charm on a held or standalone weapon's keychain point."""
    if slot != attachments_mod.CHARM_SLOT:
        raise RuntimeError("A weapon has one keychain slot.")
    root = importer.weapon_root(target)
    if root is None or root.type != "ARMATURE":
        raise RuntimeError("Select a held or standalone weapon first.")
    remove_charm(target)
    bone_name, placement = _resolve_charm_mount(session, target, root, offset, scale)
    objects, charm_root, _collection = _import_group(context, _export_charm(session, charm), charm.label or charm.name)
    owner = _owner(root)
    _parent_to_bone(charm_root, root, bone_name, placement)
    _tag_group(objects, CHARM_ROLE, owner, charm_root, slot=slot)
    _apply_charm_material(session, objects, charm.material)
    clamped_pattern = attachments_mod.clamp_pattern(pattern)
    _apply_charm_pattern(session, objects, owner, clamped_pattern)
    applied_wrapped = 0
    if attachments_mod.is_sticker_slab(charm) and int(wrapped_sticker or 0) > 0:
        kit = _sticker_kit_by_id(session, int(wrapped_sticker))
        if kit is not None:
            from . import stickers as stickers_mod

            if stickers_mod.apply_slab_sticker(session, objects, kit):
                applied_wrapped = kit.id
    state = attachments_mod.AttachedCharm(
        name=charm.name,
        label=charm.label,
        model=charm.model,
        slot=slot,
        offset=offset,
        scale=scale,
        pattern=clamped_pattern,
        wrapped_sticker=applied_wrapped or int(wrapped_sticker or 0),
        physics=bool(physics),
        damping=max(0.02, min(1.0, float(damping))),
    )
    _store(root, attachments_mod.CHARM_PROP, attachments_mod.serialize_charm(state))
    context.view_layer.update()
    if state.physics:
        frame = int(context.scene.frame_current) if context.scene is not None else None
        update_charm_gravity(root, frame=frame)
    return state


def set_charm_pattern(
    session: Session,
    target: bpy.types.Object,
    pattern: int,
) -> bool:
    """Recolor the attached charm for a new $KeychainSeed pattern without re-importing."""
    root = importer.weapon_root(target)
    state = charm_state(target)
    if root is None or state is None:
        return False
    owner = _owner(root)
    objects = _owned(CHARM_ROLE, owner)
    if not objects:
        return False
    clamped = attachments_mod.clamp_pattern(pattern)
    _apply_charm_pattern(session, objects, owner, clamped)
    updated = attachments_mod.AttachedCharm(
        name=state.name,
        label=state.label,
        model=state.model,
        slot=state.slot,
        offset=state.offset,
        scale=state.scale,
        pattern=clamped,
        wrapped_sticker=state.wrapped_sticker,
        physics=state.physics,
        damping=state.damping,
    )
    _store(root, attachments_mod.CHARM_PROP, attachments_mod.serialize_charm(updated))
    return True


def set_slab_sticker(
    session: Session,
    target: bpy.types.Object,
    kit,
) -> bool:
    """Apply or clear the wrapped sticker inside an attached Sticker Slab charm."""
    root = importer.weapon_root(target)
    state = charm_state(target)
    if root is None or state is None or not attachments_mod.is_sticker_slab(state):
        return False
    objects = _owned(CHARM_ROLE, _owner(root))
    if not objects:
        return False
    from . import stickers as stickers_mod

    if not stickers_mod.apply_slab_sticker(session, objects, kit):
        return False
    updated = attachments_mod.AttachedCharm(
        name=state.name,
        label=state.label,
        model=state.model,
        slot=state.slot,
        offset=state.offset,
        scale=state.scale,
        pattern=state.pattern,
        wrapped_sticker=int(kit.id) if kit is not None else 0,
        physics=state.physics,
        damping=state.damping,
    )
    _store(root, attachments_mod.CHARM_PROP, attachments_mod.serialize_charm(updated))
    return True


def remove_charm(target: bpy.types.Object) -> None:
    root = importer.weapon_root(target)
    if root is None:
        return
    owner = _owner(root)
    armature = _charm_armature(owner, root)
    if armature is not None:
        _charm_states.pop(armature.as_pointer(), None)
    _remove_charm_action(armature, owner)
    from . import stickers as stickers_mod

    stickers_mod.clear_slab_sticker(_owned(CHARM_ROLE, owner))
    _remove_owned(CHARM_ROLE, owner)
    _clean_charm_pattern_data(owner)
    _store(root, attachments_mod.CHARM_PROP, None)


def set_charm_placement(
    session: Session,
    target: bpy.types.Object,
    *,
    offset: tuple[float, float, float],
    scale: float,
) -> bool:
    """Move the attached charm without exporting anything again."""
    root = importer.weapon_root(target)
    state = charm_state(target)
    if root is None or state is None:
        return False
    charm_root = next(
        (
            obj
            for obj in _owned(CHARM_ROLE, _owner(root))
            if obj.get(GROUP_ROOT_PROP)
        ),
        None,
    )
    if charm_root is None:
        return False
    bone_name, placement = _resolve_charm_mount(session, target, root, offset, scale)
    _parent_to_bone(charm_root, root, bone_name, placement)
    if bpy.context.view_layer is not None:
        bpy.context.view_layer.update()
    state = attachments_mod.AttachedCharm(
        name=state.name,
        label=state.label,
        model=state.model,
        slot=state.slot,
        offset=offset,
        scale=scale,
        pattern=state.pattern,
        wrapped_sticker=state.wrapped_sticker,
        physics=state.physics,
        damping=state.damping,
    )
    _store(root, attachments_mod.CHARM_PROP, attachments_mod.serialize_charm(state))
    if state.physics:
        update_charm_gravity(root)
    return True


def attach_stat_trak(session: Session, context: bpy.types.Context, target: bpy.types.Object, kills: int = 0) -> attachments_mod.AttachedStatTrak:
    """Put the game's StatTrak module on the weapon and light its LED with the kill count."""
    root = importer.weapon_root(target)
    if root is None or root.type != "ARMATURE":
        raise RuntimeError("Select a held or standalone weapon first.")
    remove_stat_trak(target)
    kills = attachments_mod.clamp_kills(kills)
    point, matrix = _weapon_point(session, target, "stattrak")
    objects, module, _collection = _import_group(context, _export_shared(session, "stattrak", STAT_TRAK_MODEL), "StatTrak")
    owner = _owner(root)
    _parent_to_bone(module, root, point.parent_bone, matrix)
    _tag_group(objects, STAT_TRAK_ROLE, owner, module)
    if not _setup_native_stattrak(session, objects, owner, kills):
        display_slot = _set_display_material(objects)
        if display_slot is None:
            raise RuntimeError("The StatTrak module's LED display was not in the game model.")
        led = _build_led(context, module, display_slot, owner, kills)
        led[OWNER_PROP] = owner
        led[ROLE_PROP] = STAT_TRAK_ROLE
        led[GROUP_ROOT_PROP] = False
    state = attachments_mod.AttachedStatTrak(kills=kills)
    _store(root, attachments_mod.STAT_TRAK_PROP, attachments_mod.serialize_stattrak(state))
    return state


def remove_stat_trak(target: bpy.types.Object) -> None:
    root = importer.weapon_root(target)
    if root is None:
        return
    owner = _owner(root)
    _remove_owned(STAT_TRAK_ROLE, owner)
    _clean_led_material(owner)
    _store(root, attachments_mod.STAT_TRAK_PROP, None)


def update_stat_trak_kills(target: bpy.types.Object, kills: int) -> bool:
    root = importer.weapon_root(target)
    state = stat_trak_state(target)
    if root is None or state is None:
        return False
    kills = attachments_mod.clamp_kills(kills)
    owner = _owner(root)
    updated = False
    for obj in _owned(STAT_TRAK_ROLE, owner):
        if obj.type != "MESH" or obj.data is None or STATTRAK_BASE_UV not in obj.data.uv_layers:
            continue
        slot_index = obj.get(STATTRAK_DISPLAY_SLOT_PROP)
        if slot_index is None:
            slot_index = next(
                (
                    idx
                    for idx, sl in enumerate(obj.material_slots)
                    if sl.material is not None
                    and (
                        sl.material.get(LED_MATERIAL_PROP) == owner
                        or STAT_TRAK_DISPLAY_MATERIAL in _vmat_name(sl.material)
                    )
                ),
                None,
            )
        if slot_index is not None and _apply_native_stattrak_uvs(obj, int(slot_index), kills):
            updated = True
    for image in [i for i in bpy.data.images if i.get(LED_IMAGE_PROP) == owner]:
        image.pixels[:] = _led_pixels(kills)
        image.update()
        updated = True
    if updated:
        _store(root, attachments_mod.STAT_TRAK_PROP, attachments_mod.serialize_stattrak(attachments_mod.AttachedStatTrak(kills=kills)))
    return updated


update_stat_trak = update_stat_trak_kills


def _format_name_tag(text: str) -> str:
    return str(text or "Name Tag")[:NAME_TAG_MAX_LEN]


def _name_tag_size(label: str, long_span: float, height_span: float) -> float:
    return min(height_span * 0.68, long_span * 1.15 / max(1, len(label)))


def attach_name_tag(session: Session, context: bpy.types.Context, target: bpy.types.Object, text: str = "") -> attachments_mod.AttachedNameTag:
    """Put the game's name tag plaque on the weapon and write custom text on it."""
    root = importer.weapon_root(target)
    if root is None or root.type != "ARMATURE":
        raise RuntimeError("Select a held or standalone weapon first.")
    remove_name_tag(target)
    point, matrix = _weapon_point(session, target, "nametag")
    objects, plaque_root, _collection = _import_group(context, _export_shared(session, "nametag", NAME_TAG_MODEL), "Name Tag")
    owner = _owner(root)
    _parent_to_bone(plaque_root, root, point.parent_bone, matrix)
    _tag_group(objects, NAME_TAG_ROLE, owner, plaque_root)
    mesh = next((obj for obj in objects if obj.type == "MESH"), None)
    if mesh is None:
        raise RuntimeError("The name tag model has no plaque mesh.")
    _build_name_text(mesh, owner, text)
    stored = str(text)[:NAME_TAG_MAX_LEN]
    state = attachments_mod.AttachedNameTag(text=stored)
    _store(root, attachments_mod.NAME_TAG_PROP, attachments_mod.serialize_name_tag(state))
    return state


def _build_name_text(plaque: bpy.types.Object, owner: str, text: str) -> bpy.types.Object:
    """Write the custom name horizontally on the plaque's outward face."""
    low = Vector((min(corner[i] for corner in plaque.bound_box) for i in range(3)))
    high = Vector((max(corner[i] for corner in plaque.bound_box) for i in range(3)))
    size = high - low
    normal_axis = min(range(3), key=lambda axis: size[axis])
    long_axis = max(range(3), key=lambda axis: size[axis])
    middle_axis = next(axis for axis in range(3) if axis not in (normal_axis, long_axis))

    holder = plaque.parent if plaque.parent is not None else plaque
    location = (low + high) * 0.5
    # The plaque's outward face is +X on this model; put the text a hair in front of it.
    location[normal_axis] = high[normal_axis] + 0.0002

    label = _format_name_tag(text)
    curve = bpy.data.curves.new(_unique_object_name("CS2 Name Tag Text"), "FONT")
    curve.body = label
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    curve.size = _name_tag_size(label, size[long_axis], size[middle_axis])
    curve.extrude = 0.00005
    curve.resolution_u = 2
    obj = bpy.data.objects.new(curve.name, curve)
    holder.users_collection[0].objects.link(obj)
    obj.parent = holder
    obj.matrix_parent_inverse.identity()
    obj.location = location

    # Text starts facing +Z and reading +X. Face it out along the plate's +X,
    # read horizontally along its long axis (+Y) and stand upright along +Z.
    right = Vector((0.0, 0.0, 0.0))
    right[long_axis] = 1.0
    up = Vector((0.0, 0.0, 0.0))
    up[middle_axis] = 1.0
    normal = Vector((0.0, 0.0, 0.0))
    normal[normal_axis] = 1.0
    if right.cross(up).dot(normal) < 0:
        right.negate()
    basis = Matrix(
        (
            (right.x, up.x, normal.x),
            (right.y, up.y, normal.y),
            (right.z, up.z, normal.z),
        )
    )
    obj.rotation_euler = basis.to_euler()

    material = bpy.data.materials.new(_unique_object_name("CS2 Name Tag Text"))
    material.use_nodes = True
    bsdf = _principled(material)
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (0.82, 0.82, 0.78, 1.0)
        bsdf.inputs["Metallic"].default_value = 0.75
        bsdf.inputs["Roughness"].default_value = 0.28
        bsdf.inputs["Emission Color"].default_value = (0.5, 0.5, 0.45, 1.0)
        bsdf.inputs["Emission Strength"].default_value = 0.08
    curve.materials.append(material)
    obj[ROLE_PROP] = NAME_TAG_ROLE
    obj[OWNER_PROP] = owner
    obj[GROUP_ROOT_PROP] = False
    obj["cs2rig_nametag_long"] = float(size[long_axis])
    obj["cs2rig_nametag_height"] = float(size[middle_axis])
    return obj


def update_name_tag(target: bpy.types.Object, text: str) -> bool:
    root = importer.weapon_root(target)
    state = name_tag_state(target)
    if root is None or state is None:
        return False
    owner = _owner(root)
    curve = next(
        (
            obj
            for obj in _owned(NAME_TAG_ROLE, owner)
            if obj.type == "FONT"
        ),
        None,
    )
    if curve is None:
        return False
    label = _format_name_tag(text)
    stored = str(text)[:NAME_TAG_MAX_LEN]
    curve.data.body = label
    long_span = float(curve.get("cs2rig_nametag_long", 0.0715))
    height_span = float(curve.get("cs2rig_nametag_height", 0.0094))
    curve.data.size = _name_tag_size(label, long_span, height_span)
    _store(root, attachments_mod.NAME_TAG_PROP, attachments_mod.serialize_name_tag(attachments_mod.AttachedNameTag(text=stored)))
    return True


def remove_name_tag(target: bpy.types.Object) -> None:
    root = importer.weapon_root(target)
    if root is None:
        return
    _remove_owned(NAME_TAG_ROLE, _owner(root))
    _store(root, attachments_mod.NAME_TAG_PROP, None)


def _setup_holstered(
    objects: list[bpy.types.Object],
    root: bpy.types.Object,
    weapon: catalog_mod.Weapon,
    agent: bpy.types.Object,
    slot: str,
) -> None:
    importer.ensure_scope_lens_materials(objects)
    meshes = [obj for obj in objects if obj.type == "MESH"]
    has_hd = any("body_hd" in obj.name for obj in meshes)
    for obj in objects:
        if obj.type == "MESH":
            part = importer._part_name(obj.name)
            obj.name = f"{weapon.key}.holstered.{part}"
            obj[ROLE_PROP] = targets.WEAPON_BODY_ROLE
            obj[targets.BODY_KIND_PROP] = targets.weapon_body_kind(part)
            if (has_hd and "legacy" in part) or "eholster" in part:
                obj.hide_set(True)
                obj.hide_render = True
    root.name = _unique_object_name(f"{weapon.key}.holstered")
    root[targets.ROLE_PROP] = HOLSTERED_ROLE
    if targets.WEAPON_KEY_PROP in root.keys():
        del root[targets.WEAPON_KEY_PROP]
    root[HOLSTER_KEY_PROP] = weapon.key
    root[HOLSTER_SLOT_PROP] = slot
    root[OWNER_PROP] = importer.instance_id(agent)
    root[GROUP_ROOT_PROP] = True
    root[importer.INSTANCE_PROP] = uuid.uuid4().hex
    for bone in getattr(root, "pose", None).bones if hasattr(root, "pose") else []:
        bone.matrix_basis.identity()


def _holster_mount_matrix(
    session: Session,
    agent: bpy.types.Object,
    weapon: catalog_mod.Weapon,
    slot: str,
) -> tuple[str, Matrix]:
    agent_point, agent_matrix = _agent_point(session, agent, slot)
    weapon_points = session.model_attachments(weapon.model_path)
    holster = weapon_points.get("weapon_holster_center")
    if holster is None:
        raise RuntimeError(f"{weapon.label} has no weapon_holster_center attachment.")
    holster_matrix = attachment_matrix(_weapon_glb(session, weapon), holster)
    return agent_point.parent_bone, agent_matrix @ holster_matrix.inverted()


def holster_weapon_root(
    session: Session,
    context: bpy.types.Context,
    agent: bpy.types.Object,
    weapon: catalog_mod.Weapon,
    slot: str = "primary",
    *,
    replace: bool = False,
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
    rotation: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> bpy.types.Object:
    """Put a weapon on an agent's real primary/pistol/knife holster attachment and return its root.

    With `replace=False` (the default), multiple weapons can be stacked on the
    same slot and moved individually via their local transform.
    """
    if slot not in attachments_mod.HOLSTER_SLOTS:
        raise RuntimeError(f"Unknown holster slot '{slot}'.")
    if agent.type != "ARMATURE":
        raise RuntimeError("Select a third-person agent first.")
    ensure_agent_holster_ownership(agent)
    if replace:
        remove_holstered(agent, slot)
    parent_bone, mount_matrix = _holster_mount_matrix(session, agent, weapon, slot)
    weapon_glb = _weapon_glb(session, weapon)

    objects, root = importer._import_weapon_glb(context, weapon_glb)
    collection = _unique_collection(f"{weapon.name or weapon.label} (holstered)")
    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        collection.objects.link(obj)
    _setup_holstered(objects, root, weapon, agent, slot)
    if weapon.key == "c4":
        from . import props as props_mod

        props_mod.setup_c4_weapon(context, root)
    _parent_to_bone(root, agent, parent_bone, mount_matrix)
    if root.animation_data:
        root.animation_data.action = None
    for bone in root.pose.bones:
        bone.matrix_basis.identity()
    root.location = Vector(location)
    root.rotation_euler = Euler(rotation, "XYZ")
    _sync_holstered_prop(agent)
    context.view_layer.update()
    return root


def holster_weapon(
    session: Session,
    context: bpy.types.Context,
    agent: bpy.types.Object,
    weapon: catalog_mod.Weapon,
    slot: str = "primary",
    *,
    replace: bool = False,
) -> attachments_mod.HolsteredWeapon:
    """Put a weapon on an agent's real primary/pistol/knife holster attachment."""
    holster_weapon_root(session, context, agent, weapon, slot, replace=replace)
    return attachments_mod.HolsteredWeapon(key=weapon.key, slot=slot)


def holster_existing_weapon(
    session: Session,
    context: bpy.types.Context,
    agent: bpy.types.Object,
    target: bpy.types.Object,
    slot: str = "primary",
) -> bpy.types.Object:
    """Move an existing held, standalone or holstered weapon (keeping finishes, stickers and attachments) onto a holster slot."""
    if slot not in attachments_mod.HOLSTER_SLOTS:
        raise RuntimeError(f"Unknown holster slot '{slot}'.")
    if agent is None or agent.type != "ARMATURE" or importer.is_viewmodel_arms(agent):
        raise RuntimeError("Select a third-person agent first.")
    ensure_agent_holster_ownership(agent)
    root = importer.weapon_root(target)
    if root is None:
        raise RuntimeError("Select or hold a weapon first.")
    key = importer.weapon_key(root)
    weapon = next((w for w in catalog_mod.catalog_weapons(session.catalog()) if w.key == key), None)
    if weapon is None:
        raise RuntimeError(f"'{key}' is not a known weapon.")
    parent_bone, mount_matrix = _holster_mount_matrix(session, agent, weapon, slot)

    was_held_by = targets.agent_above(root) if not targets.is_holstered_weapon(root) else None
    if was_held_by is not None and key == "elite":
        remove_dual_wield(was_held_by)

    # Give the moved weapon its own collection if it shared the agent's collection.
    agent_collections = set(agent.users_collection)
    if not targets.is_holstered_weapon(root) and (set(root.users_collection) & agent_collections):
        collection = _unique_collection(f"{weapon.name or weapon.label} (holstered)")
        for obj in [root, *root.children_recursive]:
            if obj.get(ROLE_PROP) in (CHARM_ROLE, STAT_TRAK_ROLE, NAME_TAG_ROLE):
                continue
            for old in list(obj.users_collection):
                old.objects.unlink(obj)
            collection.objects.link(obj)

    if targets.WEAPON_KEY_PROP in root.keys():
        del root[targets.WEAPON_KEY_PROP]
    root.name = _unique_object_name(f"{weapon.key}.holstered")
    root[targets.ROLE_PROP] = HOLSTERED_ROLE
    root[HOLSTER_KEY_PROP] = weapon.key
    root[HOLSTER_SLOT_PROP] = slot
    root[OWNER_PROP] = importer.instance_id(agent)
    root[GROUP_ROOT_PROP] = True
    importer.instance_id(root)

    if root.animation_data:
        root.animation_data.action = None
    for bone in getattr(root, "pose", None).bones if hasattr(root, "pose") else []:
        bone.matrix_basis.identity()

    _parent_to_bone(root, agent, parent_bone, mount_matrix)
    _sync_holstered_prop(agent)
    if was_held_by is not None:
        importer._make_active(context, agent)
    else:
        importer._make_active(context, root)
    context.view_layer.update()
    charm_owner = _owner(root)
    charm_arm = _charm_armature(charm_owner, root)
    if charm_arm is not None:
        _charm_states.pop(charm_arm.as_pointer(), None)
        _remove_charm_action(charm_arm, charm_owner)
        _reset_charm_bones(charm_arm)
    update_charm_gravity(root)
    return root


def remove_holstered_instance(agent: bpy.types.Object | None, root_or_id) -> bool:
    """Remove a single holstered weapon (by root object or instance id) with all its attachments."""
    root = root_or_id if isinstance(root_or_id, bpy.types.Object) else importer.find_instance(str(root_or_id))
    if root is None or root.get(ROLE_PROP) != HOLSTERED_ROLE:
        return False
    if agent is None:
        agent = targets.agent_above(root)
        if agent is None and root.get(OWNER_PROP):
            agent = importer.find_instance(str(root.get(OWNER_PROP)))
    remove_charm(root)
    remove_stat_trak(root)
    remove_name_tag(root)
    from . import combat_vfx as combat_vfx_mod
    from . import stickers as stickers_mod

    combat_vfx_mod.remove_fx(root)
    stickers_mod.strip_sticker_materials(root)
    c4_owner = ""
    if root.get(HOLSTER_KEY_PROP) == "c4":
        from . import props as props_mod

        c4_owner = importer.peek_instance_id(root) or importer.instance_id(root)
        props_mod.release_c4_targets(root)
    group = [root, *root.children_recursive]
    collections = {collection for child in group for collection in child.users_collection}
    meshes = {child.data for child in group if child.type == "MESH" and child.data is not None}
    armatures = {child.data for child in group if child.type == "ARMATURE" and child.data is not None}
    for child in group:
        bpy.data.objects.remove(child, do_unlink=True)
    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for armature in armatures:
        if armature.users == 0:
            bpy.data.armatures.remove(armature)
    if c4_owner:
        from . import props as props_mod

        props_mod.cleanup_c4_led(c4_owner)
    scene_roots = {scene.collection for scene in bpy.data.scenes}
    for collection in collections:
        if collection not in scene_roots and (collection.users == 0 or (not collection.objects and not collection.children)):
            bpy.data.collections.remove(collection)
    _sync_holstered_prop(agent)
    return True


def remove_holstered(agent: bpy.types.Object, slot: str = "") -> int:
    if agent is None or agent.type != "ARMATURE":
        return 0
    ensure_agent_holster_ownership(agent)
    removed = 0
    for root in list(holstered_roots(agent)):
        if slot and str(root.get(HOLSTER_SLOT_PROP, "")) != slot:
            continue
        if remove_holstered_instance(agent, root):
            removed += 1
    _sync_holstered_prop(agent)
    return removed


def _remove_constraints(owner: str) -> None:
    for obj in bpy.data.objects:
        if obj.type != "ARMATURE":
            continue
        for pose_bone in obj.pose.bones:
            for constraint in [
                c
                for c in pose_bone.constraints
                if c.name == DUAL_WIELD_CONSTRAINT
                and c.target is not None
                and c.target.get(DUAL_WIELD_PROP) == owner
            ]:
                pose_bone.constraints.remove(constraint)
    for empty in [o for o in bpy.data.objects if o.get(DUAL_WIELD_PROP) == owner]:
        bpy.data.objects.remove(empty, do_unlink=True)


def remove_dual_wield(agent: bpy.types.Object | None) -> None:
    if agent is None:
        return
    _remove_constraints(importer.instance_id(agent))


def fix_dual_wield(
    session: Session,
    context: bpy.types.Context,
    agent: bpy.types.Object,
    weapon_root: bpy.types.Object,
) -> bool:
    """Make the Dual Berettas' left pistol follow the agent's left-hand attachment.

    The right pistol rides the weapon root on the right hand as usual. The left
    pistol's grip bone is given a world-space Copy Transforms constraint aimed at
    an empty that sits on the agent's own ``weapon_hand_l`` point, with the rest
    rotation between the two carried as a constant so the pistol keeps its pose.
    """
    if weapon_root is None or weapon_root.type != "ARMATURE" or importer.is_viewmodel_arms(agent):
        return False
    key = weapon_root.get(targets.WEAPON_KEY_PROP, "")
    weapon = next((w for w in catalog_mod.catalog_weapons(session.catalog()) if w.key == key), None)
    if weapon is None or key != "elite":
        return False
    if "weapon_hand_l" not in weapon_root.pose.bones or "hand_L" not in agent.pose.bones:
        return False
    owner = importer.instance_id(agent)
    _remove_constraints(owner)

    weapon_glb = _weapon_glb(session, weapon)
    agent_glb = _agent_glb(session, agent)
    hand_point = session.model_attachments(session.agent(agent.get(importer.AGENT_KEY_PROP, "")).model_path).get("weapon_hand_l")
    if hand_point is None:
        return False
    attach_rest = attachment_matrix(agent_glb, hand_point)
    # `attach_rest` is in Blender Z-up on the mirrored left hand; rotating -90 deg Z
    # aims the barrel forward, 180 deg X flips the slide upright, and translating -6.6 cm
    # along bone-local X seats the grip back inside the palm (matching weapon_hand_r).
    target_rest = (
        attach_rest
        @ Matrix.Rotation(-math.pi / 2, 4, "Z")
        @ Matrix.Rotation(math.pi, 4, "X")
        @ Matrix.Translation((-0.066, 0.0, 0.0))
    )

    empty = bpy.data.objects.new(_unique_object_name(f"CS2 {key} left hand"), None)
    agent.users_collection[0].objects.link(empty)
    empty[DUAL_WIELD_PROP] = owner
    _parent_to_bone(empty, agent, hand_point.parent_bone, target_rest)

    constraint = weapon_root.pose.bones["weapon_hand_l"].constraints.new("COPY_TRANSFORMS")
    constraint.name = DUAL_WIELD_CONSTRAINT
    constraint.target = empty
    constraint.target_space = "WORLD"
    constraint.owner_space = "WORLD"
    context.view_layer.update()
    agent.update_tag()
    weapon_root.update_tag()
    context.view_layer.update()
    return True
