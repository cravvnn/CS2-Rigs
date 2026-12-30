"""Shared binary `vfx_assets_v1.blend` library and O(1) in-scene pool for CS2 VFX textures and 3D shells.

Pooled datablocks are shared across all active Combat VFX weapons and Utility FX instances,
loaded at C speed via `bpy.data.libraries.load(..., link=False)` on warm sessions without
re-parsing PNGs or invoking `bpy.ops.import_scene.gltf`, and swept cleanly when `users == 0`.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import bpy
from mathutils import Matrix

from . import importer
from .core import combat_vfx as vfx_core
from .core import proc as proc_mod
from .core import world_fx as wf_core
from .session import Session

VFX_POOL_PROP = "cs2rig_vfx_pool"
VFX_POOL_KEY_PROP = "cs2rig_vfx_pool_key"

CORE_VFX_TEXTURES: tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            vfx_core.TEX_MUZZLE_STAR,
            vfx_core.TEX_MUZZLE_CORE,
            vfx_core.TEX_MUZZLE_FLAME,
            vfx_core.TEX_FLARE,
            vfx_core.TEX_GLOW,
            vfx_core.TEX_TRACER,
            vfx_core.TEX_SPARK,
            vfx_core.TEX_VAPOR,
            vfx_core.TEX_TASER_ARC,
            vfx_core.TEX_SMOKE,
            wf_core.TEX_SMOKELOOP,
            wf_core.TEX_SMOKE,
            wf_core.TEX_FIRE_SURFACE,
            wf_core.TEX_FIRE_PARTICLE,
            wf_core.TEX_SPARK,
            wf_core.TEX_HE_FLAME,
            wf_core.TEX_HE_SMOKE,
            wf_core.TEX_FLARE_001,
            wf_core.TEX_FLARE_004,
            wf_core.TEX_GLOW_04,
        )
    )
)
_CORE_VFX_TEXTURE_SET: frozenset[str] = frozenset(
    p.replace("\\", "/").removesuffix("_c") + "_c" for p in CORE_VFX_TEXTURES
)

_IMG_NAME_BY_KEY: dict[str, str] = {}
_SHELL_NAME_BY_KEY: dict[str, str] = {}
_LIBRARY_DIRTY: bool = False
_BATCH_PREWARMED: set[Path] = set()


def _norm_vtex(vtex_path: str) -> str:
    return vtex_path.replace("\\", "/").removesuffix("_c") + "_c"


def _norm_model(model_path: str) -> str:
    norm = model_path.replace("\\", "/")
    return norm if norm.endswith("_c") else norm + "_c"


def _tex_key(norm_vtex: str, frame: int) -> str:
    return f"tex|{norm_vtex}|{int(frame)}"


def _shell_key(norm_model: str) -> str:
    return f"shell|{norm_model}"


def _pool_image_name(norm_vtex: str, frame: int) -> str:
    digest = hashlib.sha1(norm_vtex.encode("utf-8")).hexdigest()[:12]
    return f"CS2VFX_IMG_{digest}_f{int(frame)}"


def _pool_shell_name(norm_model: str) -> str:
    digest = hashlib.sha1(norm_model.encode("utf-8")).hexdigest()[:12]
    return f"CS2VFX_SHELL_{digest}"


def _tag_shell_dependencies(
    mesh: bpy.types.Mesh,
    key: str,
    *,
    existing_groups: set[bpy.types.NodeTree] | None = None,
) -> None:
    """Tag a pooled shell mesh and all its referenced materials, images, and newly-added node groups."""
    mesh[VFX_POOL_PROP] = True
    mesh[VFX_POOL_KEY_PROP] = key
    seen_groups: set[bpy.types.NodeTree] = set()
    preexisting = existing_groups or set()

    def _walk_tree(tree: bpy.types.NodeTree | None) -> None:
        if tree is None:
            return
        for node in tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                img = node.image
                img[VFX_POOL_PROP] = True
                if img.packed_file is None:
                    try:
                        img.pack()
                    except RuntimeError:
                        pass
            elif node.type == "GROUP" and node.node_tree is not None and node.node_tree not in seen_groups:
                seen_groups.add(node.node_tree)
                if node.node_tree not in preexisting:
                    node.node_tree[VFX_POOL_PROP] = True
                _walk_tree(node.node_tree)

    for mat in mesh.materials:
        if mat is None:
            continue
        mat[VFX_POOL_PROP] = True
        _walk_tree(mat.node_tree)


def _find_pooled_image(key: str, pool_name: str) -> bpy.types.Image | None:
    cached_name = _IMG_NAME_BY_KEY.get(key)
    if cached_name:
        img = bpy.data.images.get(cached_name)
        if img is not None and img.get(VFX_POOL_PROP) and img.get(VFX_POOL_KEY_PROP) == key:
            return img
        _IMG_NAME_BY_KEY.pop(key, None)

    direct = bpy.data.images.get(pool_name)
    if direct is not None and direct.get(VFX_POOL_PROP) and direct.get(VFX_POOL_KEY_PROP) == key:
        _IMG_NAME_BY_KEY[key] = direct.name
        return direct

    for img in bpy.data.images:
        if img.get(VFX_POOL_PROP) and img.get(VFX_POOL_KEY_PROP) == key:
            _IMG_NAME_BY_KEY[key] = img.name
            return img
    return None


def _find_pooled_shell(key: str, pool_name: str) -> bpy.types.Mesh | None:
    cached_name = _SHELL_NAME_BY_KEY.get(key)
    if cached_name:
        mesh = bpy.data.meshes.get(cached_name)
        if mesh is not None and mesh.get(VFX_POOL_PROP) and mesh.get(VFX_POOL_KEY_PROP) == key:
            return mesh
        _SHELL_NAME_BY_KEY.pop(key, None)

    direct = bpy.data.meshes.get(pool_name)
    if direct is not None and direct.get(VFX_POOL_PROP) and direct.get(VFX_POOL_KEY_PROP) == key:
        _SHELL_NAME_BY_KEY[key] = direct.name
        return direct

    for mesh in bpy.data.meshes:
        if mesh.get(VFX_POOL_PROP) and mesh.get(VFX_POOL_KEY_PROP) == key:
            _SHELL_NAME_BY_KEY[key] = mesh.name
            return mesh
    return None


def get_vfx_image(
    sess: Session | None,
    vtex_path: str,
    *,
    frame: int = 0,
) -> bpy.types.Image | None:
    """Return a pooled, packed sRGB/STRAIGHT `bpy.types.Image` for `(vtex_path, frame)`.

    Lookup order:
      1. O(1) in-scene pool (< 0.01 ms)
      2. Binary `vfx_assets_v1.blend` library load (~2-4 ms)
      3. Cold extraction (batching core textures in 1 CLI run) + pack + mark library dirty
    """
    global _LIBRARY_DIRTY
    if not vtex_path:
        return None
    norm = _norm_vtex(vtex_path)
    f_idx = int(frame)
    key = _tex_key(norm, f_idx)
    pool_name = _pool_image_name(norm, f_idx)

    # 1. Fast O(1) in-scene lookup.
    found = _find_pooled_image(key, pool_name)
    if found is not None:
        return found

    if sess is None:
        return None

    # 2. Fast binary .blend library lookup.
    blend_path = sess.cache.vfx_assets_blend
    if blend_path.is_file():
        try:
            with bpy.data.libraries.load(str(blend_path), link=False) as (data_from, data_to):
                if pool_name in data_from.images:
                    data_to.images = [pool_name]
            loaded = data_to.images[0] if data_to.images else None
            if loaded is not None:
                loaded[VFX_POOL_PROP] = True
                loaded[VFX_POOL_KEY_PROP] = key
                loaded.colorspace_settings.name = "sRGB"
                loaded.alpha_mode = "STRAIGHT"
                _IMG_NAME_BY_KEY[key] = loaded.name
                return loaded
        except Exception:
            pass

    # 3. Cold miss: batch-extract core VFX textures once per cache dir so we never spawn 10+ CLIs.
    if norm in _CORE_VFX_TEXTURE_SET and sess.cache.vfx_dir not in _BATCH_PREWARMED:
        _BATCH_PREWARMED.add(sess.cache.vfx_dir)
        try:
            sess.ensure_vfx_textures_batch(CORE_VFX_TEXTURES)
        except Exception:
            pass

    try:
        png_path = sess.vfx_texture(norm, frame=f_idx)
    except Exception:
        return None

    img = bpy.data.images.load(str(png_path), check_existing=False)
    if pool_name not in bpy.data.images:
        img.name = pool_name
    img.colorspace_settings.name = "sRGB"
    img.alpha_mode = "STRAIGHT"
    if img.packed_file is None:
        try:
            img.pack()
        except RuntimeError:
            pass
    img[VFX_POOL_PROP] = True
    img[VFX_POOL_KEY_PROP] = key
    _IMG_NAME_BY_KEY[key] = img.name
    _LIBRARY_DIRTY = True
    return img


def get_shell_mesh(
    context: bpy.types.Context,
    sess: Session,
    model_path: str,
) -> bpy.types.Mesh | None:
    """Return a pooled 3D CS2 shell casing `bpy.types.Mesh` with zero mode switches on warm hits."""
    global _LIBRARY_DIRTY
    if not model_path:
        return None
    norm = _norm_model(model_path)
    key = _shell_key(norm)
    pool_name = _pool_shell_name(norm)

    # 1. Fast O(1) in-scene lookup (0 mode switches).
    found = _find_pooled_shell(key, pool_name)
    if found is not None:
        return found

    # 2. Fast binary .blend library lookup (0 mode switches, no glTF import).
    blend_path = sess.cache.vfx_assets_blend
    if blend_path.is_file():
        groups_before_load = set(bpy.data.node_groups)
        try:
            with bpy.data.libraries.load(str(blend_path), link=False) as (data_from, data_to):
                if pool_name in data_from.meshes:
                    data_to.meshes = [pool_name]
            loaded = data_to.meshes[0] if data_to.meshes else None
            if loaded is not None:
                _tag_shell_dependencies(loaded, key, existing_groups=groups_before_load)
                _SHELL_NAME_BY_KEY[key] = loaded.name
                return loaded
        except Exception:
            pass

    # 3. Cold miss: export GLB and import cleanly while preserving mode/selection.
    glb = sess.vfx_shell_glb(norm)
    actions_before = set(bpy.data.actions)
    armatures_before = set(bpy.data.armatures)
    meshes_before = set(bpy.data.meshes)
    materials_before = set(bpy.data.materials)
    images_before = set(bpy.data.images)
    groups_before = set(bpy.data.node_groups)

    prev_active = context.view_layer.objects.active
    prev_selected = list(context.selected_objects)
    prev_mode = context.mode
    if prev_mode != "OBJECT" and prev_active is not None:
        bpy.ops.object.mode_set(mode="OBJECT")

    try:
        imported = importer._import_glb(context, glb)
    finally:
        for obj in context.selected_objects:
            obj.select_set(False)
        for obj in prev_selected:
            try:
                obj.select_set(True)
            except ReferenceError:
                pass
        if prev_active is not None:
            try:
                context.view_layer.objects.active = prev_active
                if prev_mode != "OBJECT":
                    target_mode = prev_mode
                    if target_mode.startswith("EDIT_"):
                        target_mode = "EDIT"
                    elif target_mode == "PAINT_WEIGHT":
                        target_mode = "WEIGHT_PAINT"
                    elif target_mode == "PAINT_VERTEX":
                        target_mode = "VERTEX_PAINT"
                    elif target_mode == "PAINT_TEXTURE":
                        target_mode = "TEXTURE_PAINT"
                    try:
                        bpy.ops.object.mode_set(mode=target_mode)
                    except RuntimeError:
                        pass
            except ReferenceError:
                pass

    mesh_objs = [obj for obj in imported if obj.type == "MESH" and obj.data is not None]
    if not mesh_objs:
        for obj in imported:
            bpy.data.objects.remove(obj, do_unlink=True)
        for a in [a for a in bpy.data.actions if a not in actions_before]:
            bpy.data.actions.remove(a)
        for arm in [arm for arm in bpy.data.armatures if arm not in armatures_before and arm.users == 0]:
            bpy.data.armatures.remove(arm)
        return None

    chosen_obj = mesh_objs[0]
    shell_mesh = chosen_obj.data
    shell_mesh.use_fake_user = False

    world_xf = chosen_obj.matrix_world.copy()
    if world_xf != Matrix.Identity(4):
        shell_mesh.transform(world_xf)
        shell_mesh.update()

    if pool_name not in bpy.data.meshes:
        shell_mesh.name = pool_name
    _tag_shell_dependencies(shell_mesh, key, existing_groups=groups_before)

    temp_holder = bpy.data.objects.new("_cs2rig_shell_pool_tmp", shell_mesh)
    try:
        for obj in imported:
            bpy.data.objects.remove(obj, do_unlink=True)
        for a in [a for a in bpy.data.actions if a not in actions_before]:
            bpy.data.actions.remove(a)
        for arm in [arm for arm in bpy.data.armatures if arm not in armatures_before and arm.users == 0]:
            bpy.data.armatures.remove(arm)
        for m in [m for m in bpy.data.meshes if m not in meshes_before and m is not shell_mesh and m.users == 0]:
            bpy.data.meshes.remove(m)
        for mat in [mat for mat in bpy.data.materials if mat not in materials_before and mat.users == 0]:
            bpy.data.materials.remove(mat)
        for ng in [ng for ng in bpy.data.node_groups if ng not in groups_before and ng.users == 0]:
            bpy.data.node_groups.remove(ng)
        for img in [img for img in bpy.data.images if img not in images_before and img.users == 0]:
            bpy.data.images.remove(img)
    finally:
        shell_mesh.use_fake_user = True
        bpy.data.objects.remove(temp_holder, do_unlink=True)

    _SHELL_NAME_BY_KEY[key] = shell_mesh.name
    _LIBRARY_DIRTY = True
    return shell_mesh


def _collect_mesh_deps(mesh: bpy.types.Mesh, out_blocks: set) -> None:
    out_blocks.add(mesh)
    seen_groups: set[bpy.types.NodeTree] = set()

    def _walk(tree: bpy.types.NodeTree | None) -> None:
        if tree is None:
            return
        for node in tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                out_blocks.add(node.image)
            elif node.type == "GROUP" and node.node_tree is not None and node.node_tree not in seen_groups:
                seen_groups.add(node.node_tree)
                out_blocks.add(node.node_tree)
                _walk(node.node_tree)

    for mat in mesh.materials:
        if mat is None:
            continue
        out_blocks.add(mat)
        _walk(mat.node_tree)


def sync_vfx_asset_library(sess: Session | None, *, force: bool = False) -> Path | None:
    """Atomically write/merge all pooled VFX images & shell meshes into `vfx_assets_v1.blend`."""
    global _LIBRARY_DIRTY
    if sess is None or (not _LIBRARY_DIRTY and not force):
        return None

    blend_path = sess.cache.vfx_assets_blend
    blend_path.parent.mkdir(parents=True, exist_ok=True)

    datablocks: set = set()
    have_img_names: set[str] = set()
    have_mesh_names: set[str] = set()

    for img in bpy.data.images:
        if img.get(VFX_POOL_PROP) and img.get(VFX_POOL_KEY_PROP):
            if img.packed_file is None:
                try:
                    img.pack()
                except RuntimeError:
                    pass
            datablocks.add(img)
            have_img_names.add(img.name)

    for mesh in bpy.data.meshes:
        if mesh.get(VFX_POOL_PROP) and mesh.get(VFX_POOL_KEY_PROP):
            _collect_mesh_deps(mesh, datablocks)
            have_mesh_names.add(mesh.name)

    if not datablocks:
        _LIBRARY_DIRTY = False
        return None

    # Merge any previously saved pooled assets from existing vfx_assets_v1.blend without polluting the scene.
    temp_meshes: list[bpy.types.Mesh] = []
    temp_images: list[bpy.types.Image] = []
    mats_before = set(bpy.data.materials)
    groups_before = set(bpy.data.node_groups)
    imgs_before = set(bpy.data.images)

    if blend_path.is_file():
        try:
            with bpy.data.libraries.load(str(blend_path), link=False) as (data_from, data_to):
                missing_imgs = [n for n in data_from.images if n.startswith("CS2VFX_IMG_") and n not in have_img_names]
                missing_meshes = [n for n in data_from.meshes if n.startswith("CS2VFX_SHELL_") and n not in have_mesh_names]
                if missing_imgs:
                    data_to.images = missing_imgs
                if missing_meshes:
                    data_to.meshes = missing_meshes
            for img in data_to.images or ():
                if img is not None:
                    temp_images.append(img)
                    datablocks.add(img)
            for mesh in data_to.meshes or ():
                if mesh is not None:
                    temp_meshes.append(mesh)
                    _collect_mesh_deps(mesh, datablocks)
        except Exception:
            pass

    tmp_path = blend_path.with_name(f".{blend_path.stem}.{os.getpid()}.tmp.blend")
    try:
        bpy.data.libraries.write(str(tmp_path), datablocks, compress=False)
        proc_mod.replace_file(tmp_path, blend_path)
        _LIBRARY_DIRTY = False
        return blend_path
    except Exception:
        tmp_path.unlink(missing_ok=True)
        return None
    finally:
        for m in temp_meshes:
            try:
                if m.users == 0:
                    bpy.data.meshes.remove(m)
            except ReferenceError:
                pass
        for mat in [mat for mat in bpy.data.materials if mat not in mats_before and mat.users == 0]:
            try:
                bpy.data.materials.remove(mat)
            except ReferenceError:
                pass
        for ng in [ng for ng in bpy.data.node_groups if ng not in groups_before]:
            try:
                if ng.use_fake_user and ng.users == 1:
                    ng.use_fake_user = False
                if ng.users == 0:
                    bpy.data.node_groups.remove(ng)
            except ReferenceError:
                pass
        for img in temp_images:
            try:
                if img.users == 0:
                    bpy.data.images.remove(img)
            except ReferenceError:
                pass
        for img in [i for i in bpy.data.images if i not in imgs_before and i.users == 0]:
            try:
                bpy.data.images.remove(img)
            except ReferenceError:
                pass


def purge_unused_pool_datablocks() -> int:
    """Remove all 0-user pooled Mesh/Material/NodeTree/Image datablocks in cascading dependency order."""
    removed = 0
    while True:
        pass_removed = 0
        for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.node_groups, bpy.data.images):
            for item in list(coll):
                try:
                    if item.get(VFX_POOL_PROP):
                        if coll is bpy.data.node_groups and item.use_fake_user and item.users == 1:
                            item.use_fake_user = False
                        if item.users == 0:
                            coll.remove(item)
                            pass_removed += 1
                except ReferenceError:
                    pass
        removed += pass_removed
        if pass_removed == 0:
            break

    # Prune stale lookup cache entries.
    for key, name in list(_IMG_NAME_BY_KEY.items()):
        if bpy.data.images.get(name) is None:
            _IMG_NAME_BY_KEY.pop(key, None)
    for key, name in list(_SHELL_NAME_BY_KEY.items()):
        if bpy.data.meshes.get(name) is None:
            _SHELL_NAME_BY_KEY.pop(key, None)
    return removed
