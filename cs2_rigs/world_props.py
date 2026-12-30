"""Import any CS2 world prop into Blender with binary .blend caching, auto-instancing, link mode, and 0-orphan removal."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import importer
from .core import proc, propbrowse, targets
from .session import Session

ROLE_PROP = targets.ROLE_PROP
WORLD_PROP_ROLE = "world_prop"
WORLD_PROP_PATH_PROP = "cs2rig_world_prop_path"
WORLD_PROP_PKG_PROP = "cs2rig_world_prop_pkg"
WORLD_PROP_OWNER_PROP = "cs2rig_world_prop_owner"
WORLD_PROP_ASSET_PROP = "cs2rig_world_prop_asset"
WORLD_PROP_LINKED_PROP = "cs2rig_world_prop_linked"
WORLD_PROP_COLLECTION = "CS2 Props"
PROP_ASSET_COLLECTION = "CS2PropAsset"
PROP_ASSET_BOUNDS_MIN = "cs2rig_prop_bounds_min"
PROP_ASSET_BOUNDS_MAX = "cs2rig_prop_bounds_max"
PROP_ASSET_ORIG_LOW_Z = "cs2rig_prop_orig_low_z"
_NORM_LOC_PROP = "cs2rig_prop_norm_loc"
_NORM_ROT_MODE_PROP = "cs2rig_prop_norm_rot_mode"
_NORM_ROT_PROP = "cs2rig_prop_norm_rot"
_NORM_SCALE_PROP = "cs2rig_prop_norm_scale"
_NORM_BASIS_PROP = "cs2rig_prop_norm_basis"


def is_world_prop(obj: bpy.types.Object | None) -> bool:
    """True when `obj` is a CS2 world prop root object."""
    return obj is not None and obj.get(ROLE_PROP) == WORLD_PROP_ROLE


def world_prop_root(target: bpy.types.Object | None) -> bpy.types.Object | None:
    """Walk up from `target` to its CS2 world prop root, or return None."""
    obj = target
    while obj is not None:
        if is_world_prop(obj):
            return obj
        obj = obj.parent
    return None


def world_prop_roots() -> list[bpy.types.Object]:
    """Every local CS2 world prop root in the current blend file."""
    return [
        obj
        for obj in bpy.data.objects
        if obj.library is None and is_world_prop(obj)
    ]


def prop_asset_blend_path(cache_version_dir: Path, model_path: str) -> Path:
    """Deterministic binary `.blend` cache path for `model_path`."""
    return Path(cache_version_dir) / "world_props_lib" / propbrowse.prop_blend_name(model_path)


def _asset_key(prop: propbrowse.WorldProp) -> str:
    return f"{prop.package}|{prop.model_path}"


def _resolve_package(sess: Session, prop: propbrowse.WorldProp) -> Path:
    if not prop.package:
        return Path(sess.install.main_package)
    maps_dir = sess.install.maps_dir
    if maps_dir is None:
        raise RuntimeError(f"CS2 maps folder not found for package '{prop.package}'.")
    pkg = Path(maps_dir) / prop.package
    if not pkg.is_file():
        raise RuntimeError(f"Map package '{prop.package}' was not found in {maps_dir}.")
    return pkg


def export_world_prop_glb(sess: Session, prop: propbrowse.WorldProp) -> Path:
    """Export `prop` to a cached `.glb` under `version_dir/world_props/<digest>`."""
    pkg = _resolve_package(sess, prop)
    digest = propbrowse.prop_cache_digest(prop.model_path)
    out_dir = sess.cache.version_dir / "world_props" / digest
    return sess.converter.export(pkg, prop.model_path, out_dir, clips=(), materials=True)


def _ensure_props_collection(scene: bpy.types.Scene) -> bpy.types.Collection:
    existing = bpy.data.collections.get(WORLD_PROP_COLLECTION)
    if existing is not None:
        if existing.name not in scene.collection.children:
            try:
                scene.collection.children.link(existing)
            except RuntimeError:
                pass
        return existing
    col = bpy.data.collections.new(WORLD_PROP_COLLECTION)
    scene.collection.children.link(col)
    return col


def _unique_object_name(base: str) -> str:
    name = base
    idx = 1
    while name in bpy.data.objects:
        idx += 1
        name = f"{base}.{idx:03d}"
    return name


def _harden_world_prop_materials(objects: list[bpy.types.Object], new_images: set[bpy.types.Image] | None = None) -> None:
    """Ensure imported world prop materials render cleanly in Cycles and Blender 5.3 EEVEE, packing textures."""
    seen_mats: set[int] = set()
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or id(mat) in seen_mats:
                continue
            seen_mats.add(id(mat))
            if mat.node_tree is None:
                continue
            shader = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if shader is not None:
                alpha = shader.inputs.get("Alpha")
                opaque = alpha is None or (not alpha.is_linked and float(alpha.default_value) >= 0.999)
                if opaque:
                    if hasattr(mat, "use_backface_culling_shadow"):
                        mat.use_backface_culling_shadow = False
                    if hasattr(mat, "use_transparent_shadow"):
                        mat.use_transparent_shadow = False
                    if hasattr(mat, "use_transparency_overlap"):
                        mat.use_transparency_overlap = False
                    if hasattr(mat, "show_transparent_back"):
                        mat.show_transparent_back = False
                    if alpha is not None:
                        alpha.default_value = 1.0
                for sock_name in ("Transmission Weight", "Subsurface Weight"):
                    sock = shader.inputs.get(sock_name)
                    if sock is not None and not sock.is_linked:
                        sock.default_value = 0.0
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None:
                    if new_images is None or node.image in new_images:
                        if node.image.packed_file is None:
                            try:
                                node.image.pack()
                            except RuntimeError:
                                pass


def _mesh_world_bounds(context: bpy.types.Context, objects: list[bpy.types.Object]) -> tuple[Vector, Vector] | None:
    """Compute exact world-space `(low, high)` bounds across all mesh vertices using vectorized NumPy."""
    context.view_layer.update()
    depsgraph = context.evaluated_depsgraph_get()
    min_x = min_y = min_z = float("inf")
    max_x = max_y = max_z = float("-inf")
    found_any = False

    for obj in objects:
        if obj.type != "MESH" or obj.hide_render or obj.hide_get():
            continue
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        try:
            mw = eval_obj.matrix_world
            n_verts = len(mesh.vertices) if mesh is not None else 0
            if mesh is not None and n_verts > 0:
                buf = np.empty(n_verts * 3, dtype=np.float32)
                mesh.vertices.foreach_get("co", buf)
                pts = buf.reshape(-1, 3)
                mat = np.asarray(mw, dtype=np.float64)
                world_pts = pts @ mat[:3, :3].T + mat[:3, 3]
                lo = world_pts.min(axis=0)
                hi = world_pts.max(axis=0)
                if float(lo[0]) < min_x:
                    min_x = float(lo[0])
                if float(lo[1]) < min_y:
                    min_y = float(lo[1])
                if float(lo[2]) < min_z:
                    min_z = float(lo[2])
                if float(hi[0]) > max_x:
                    max_x = float(hi[0])
                if float(hi[1]) > max_y:
                    max_y = float(hi[1])
                if float(hi[2]) > max_z:
                    max_z = float(hi[2])
                found_any = True
            else:
                for corner in eval_obj.bound_box:
                    co = mw @ Vector(corner)
                    min_x = min(min_x, co.x)
                    min_y = min(min_y, co.y)
                    min_z = min(min_z, co.z)
                    max_x = max(max_x, co.x)
                    max_y = max(max_y, co.y)
                    max_z = max(max_z, co.z)
                found_any = True
        finally:
            if mesh is not None:
                eval_obj.to_mesh_clear()

    if not found_any:
        return None
    return Vector((min_x, min_y, min_z)), Vector((max_x, max_y, max_z))


def _get_rotation_values(obj: bpy.types.Object) -> list[float]:
    if obj.rotation_mode == "QUATERNION":
        q = obj.rotation_quaternion
        return [float(q.w), float(q.x), float(q.y), float(q.z)]
    if obj.rotation_mode == "AXIS_ANGLE":
        return [float(v) for v in obj.rotation_axis_angle]
    e = obj.rotation_euler
    return [float(e.x), float(e.y), float(e.z)]


def _set_rotation_values(obj: bpy.types.Object, mode: str, vals: list[float]) -> None:
    obj.rotation_mode = mode
    if mode == "QUATERNION" and len(vals) == 4:
        obj.rotation_quaternion = (float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
    elif mode == "AXIS_ANGLE" and len(vals) == 4:
        obj.rotation_axis_angle = (float(vals[0]), float(vals[1]), float(vals[2]), float(vals[3]))
    elif len(vals) >= 3:
        obj.rotation_euler = (float(vals[0]), float(vals[1]), float(vals[2]))


def _record_rest_metadata(
    root: bpy.types.Object,
    objects: list[bpy.types.Object],
    *,
    norm_loc: Vector,
    norm_low: tuple[float, float, float],
    norm_high: tuple[float, float, float],
    orig_low_z: float,
) -> None:
    """Persist canonical rest transform & bounds metadata on `root` and its descendants."""
    root[PROP_ASSET_BOUNDS_MIN] = list(norm_low)
    root[PROP_ASSET_BOUNDS_MAX] = list(norm_high)
    root[PROP_ASSET_ORIG_LOW_Z] = float(orig_low_z)
    root[_NORM_LOC_PROP] = [float(norm_loc.x), float(norm_loc.y), float(norm_loc.z)]
    root[_NORM_ROT_MODE_PROP] = str(root.rotation_mode)
    root[_NORM_ROT_PROP] = _get_rotation_values(root)
    root[_NORM_SCALE_PROP] = [float(root.scale.x), float(root.scale.y), float(root.scale.z)]
    for obj in objects:
        if obj is root:
            continue
        mb = obj.matrix_basis
        obj[_NORM_BASIS_PROP] = [float(mb[r][c]) for r in range(4) for c in range(4)]


def save_prop_asset_blend(
    objects: list[bpy.types.Object],
    target_blend: Path,
    low: Vector,
    high: Vector,
) -> Path:
    """Write a normalized, floor-zeroed binary `.blend` asset library atomically.

    The prop's bounding-box XY center is moved to `(0, 0)` and its floor `low.z`
    to `0.0` only for the duration of `bpy.data.libraries.write()`, then all
    live object transforms are restored identically.
    """
    target = Path(target_blend)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_blend = target.parent / f".{target.stem}.{os.getpid()}.tmp.blend"

    center_x = (low.x + high.x) * 0.5
    center_y = (low.y + high.y) * 0.5
    orig_low_z = float(low.z)
    norm_offset = Vector((-center_x, -center_y, -orig_low_z))
    norm_low = (float(low.x - center_x), float(low.y - center_y), 0.0)
    norm_high = (float(high.x - center_x), float(high.y - center_y), float(high.z - orig_low_z))

    obj_set = set(objects)
    roots = [obj for obj in objects if obj.parent is None or obj.parent not in obj_set]
    saved_locs = [(r, r.location.copy()) for r in roots]

    asset_col = bpy.data.collections.new(PROP_ASSET_COLLECTION)
    asset_col[PROP_ASSET_BOUNDS_MIN] = list(norm_low)
    asset_col[PROP_ASSET_BOUNDS_MAX] = list(norm_high)
    asset_col[PROP_ASSET_ORIG_LOW_Z] = orig_low_z

    try:
        for obj in objects:
            asset_col.objects.link(obj)
        for r, orig_loc in saved_locs:
            r.location = orig_loc + norm_offset
            _record_rest_metadata(
                r,
                objects,
                norm_loc=r.location.copy(),
                norm_low=norm_low,
                norm_high=norm_high,
                orig_low_z=orig_low_z,
            )

        bpy.data.libraries.write(str(tmp_blend), {asset_col}, compress=False)
        proc.replace_file(tmp_blend, target)
        return target
    finally:
        for r, orig_loc in saved_locs:
            try:
                r.location = orig_loc
            except ReferenceError:
                pass
        try:
            bpy.data.collections.remove(asset_col)
        except (ReferenceError, RuntimeError):
            pass
        if tmp_blend.exists():
            try:
                tmp_blend.unlink()
            except OSError:
                pass


def _restore_mode(mode_name: str) -> str:
    if mode_name == "POSE":
        return "POSE"
    if mode_name.startswith("EDIT"):
        return "EDIT"
    if mode_name == "SCULPT":
        return "SCULPT"
    if mode_name == "PAINT_WEIGHT":
        return "WEIGHT_PAINT"
    if mode_name == "PAINT_VERTEX":
        return "VERTEX_PAINT"
    if mode_name == "PAINT_TEXTURE":
        return "TEXTURE_PAINT"
    return "OBJECT"


def _find_instancing_source(model_path: str, package: str) -> bpy.types.Object | None:
    """Find an existing local, non-linked world prop root matching `(model_path, package)`."""
    for obj in bpy.data.objects:
        if obj.library is not None or not is_world_prop(obj):
            continue
        if obj.get(WORLD_PROP_LINKED_PROP):
            continue
        if obj.get(WORLD_PROP_PATH_PROP) != model_path or obj.get(WORLD_PROP_PKG_PROP, "") != package:
            continue
        group = [obj, *obj.children_recursive]
        if any(o.type == "MESH" and o.data is not None and len(o.data.vertices) > 0 for o in group):
            return obj
    return None


def _clone_prop_hierarchy(
    src_root: bpy.types.Object,
    collection: bpy.types.Collection,
    label: str,
) -> tuple[bpy.types.Object, list[bpy.types.Object]]:
    """Clone `src_root` and its descendants sharing Mesh/Armature/Material/Image datablocks.

    Restores canonical rest rotation, scale, and child basis matrices from persisted
    asset metadata so user transforms on `src_root` never leak onto new instances.
    """
    src_group = [src_root, *src_root.children_recursive]
    clone_map: dict[bpy.types.Object, bpy.types.Object] = {}
    for src in src_group:
        base_name = label if src is src_root else src.name.split(".")[0]
        cloned = bpy.data.objects.new(_unique_object_name(base_name), src.data)
        cloned.rotation_mode = src.rotation_mode
        if src is src_root:
            norm_rot_mode = src.get(_NORM_ROT_MODE_PROP)
            norm_rot = src.get(_NORM_ROT_PROP)
            norm_scale = src.get(_NORM_SCALE_PROP)
            norm_loc = src.get(_NORM_LOC_PROP)
            if norm_rot_mode and norm_rot is not None and norm_scale is not None:
                _set_rotation_values(cloned, str(norm_rot_mode), [float(v) for v in norm_rot])
                cloned.scale = Vector((float(norm_scale[0]), float(norm_scale[1]), float(norm_scale[2])))
                if norm_loc is not None and len(norm_loc) == 3:
                    cloned.location = Vector((float(norm_loc[0]), float(norm_loc[1]), float(norm_loc[2])))
            else:
                cloned.matrix_basis = src.matrix_basis.copy()
        else:
            norm_basis = src.get(_NORM_BASIS_PROP)
            if norm_basis is not None and len(norm_basis) == 16:
                vals = [float(v) for v in norm_basis]
                cloned.matrix_basis = Matrix((vals[0:4], vals[4:8], vals[8:12], vals[12:16]))
                cloned[_NORM_BASIS_PROP] = vals
            else:
                cloned.matrix_basis = src.matrix_basis.copy()
        if src.type == "EMPTY":
            cloned.empty_display_type = src.empty_display_type
            cloned.empty_display_size = src.empty_display_size
        collection.objects.link(cloned)
        clone_map[src] = cloned

    for src, cloned in clone_map.items():
        if src.parent is not None and src.parent in clone_map:
            cloned.parent = clone_map[src.parent]
            cloned.parent_type = src.parent_type
            cloned.parent_bone = src.parent_bone
            cloned.matrix_parent_inverse = src.matrix_parent_inverse.copy()
        for mod in src.modifiers:
            if mod.type == "ARMATURE":
                new_mod = cloned.modifiers.new(mod.name, "ARMATURE")
                new_mod.object = clone_map.get(mod.object, mod.object)
                new_mod.use_vertex_groups = mod.use_vertex_groups
                new_mod.use_bone_envelopes = mod.use_bone_envelopes

    new_root = clone_map[src_root]
    for prop_key in (
        PROP_ASSET_BOUNDS_MIN,
        PROP_ASSET_BOUNDS_MAX,
        _NORM_LOC_PROP,
        _NORM_ROT_PROP,
        _NORM_SCALE_PROP,
    ):
        if prop_key in src_root:
            new_root[prop_key] = list(src_root[prop_key])
    if PROP_ASSET_ORIG_LOW_Z in src_root:
        new_root[PROP_ASSET_ORIG_LOW_Z] = float(src_root[PROP_ASSET_ORIG_LOW_Z])
    if _NORM_ROT_MODE_PROP in src_root:
        new_root[_NORM_ROT_MODE_PROP] = str(src_root[_NORM_ROT_MODE_PROP])
    return new_root, list(clone_map.values())


def _place_normalized_root(
    root: bpy.types.Object,
    cursor: Vector,
    *,
    at_cursor: bool,
    snap_floor: bool,
) -> None:
    """Place an already-normalized root (XY center = 0, floor Z = 0) at cursor or origin."""
    target_x = cursor.x if at_cursor else 0.0
    target_y = cursor.y if at_cursor else 0.0
    target_z = cursor.z if at_cursor else 0.0
    if not snap_floor:
        target_z += float(root.get(PROP_ASSET_ORIG_LOW_Z, 0.0))
    norm_loc = root.get(_NORM_LOC_PROP)
    if norm_loc is not None and len(norm_loc) == 3:
        base = Vector((float(norm_loc[0]), float(norm_loc[1]), float(norm_loc[2])))
        root.location = base + Vector((target_x, target_y, target_z))
    else:
        root.matrix_world = Matrix.Translation(Vector((target_x, target_y, target_z))) @ root.matrix_world
    root.update_tag()


def _tag_local_prop(
    root: bpy.types.Object,
    objects: list[bpy.types.Object],
    prop: propbrowse.WorldProp,
    datablocks: tuple = (),
) -> str:
    owner = uuid.uuid4().hex
    asset_tag = _asset_key(prop)
    root[ROLE_PROP] = WORLD_PROP_ROLE
    root[WORLD_PROP_PATH_PROP] = prop.model_path
    root[WORLD_PROP_PKG_PROP] = prop.package
    root[WORLD_PROP_OWNER_PROP] = owner
    root[WORLD_PROP_ASSET_PROP] = asset_tag
    root[importer.INSTANCE_PROP] = owner
    for obj in objects:
        if obj is not root:
            obj[WORLD_PROP_OWNER_PROP] = owner
            obj[WORLD_PROP_ASSET_PROP] = asset_tag
    for db in datablocks:
        db[WORLD_PROP_ASSET_PROP] = asset_tag
        if WORLD_PROP_OWNER_PROP not in db:
            db[WORLD_PROP_OWNER_PROP] = owner
    return owner


def _wrap_or_rename_root(
    objects: list[bpy.types.Object],
    collection: bpy.types.Collection,
    label: str,
) -> bpy.types.Object:
    obj_set = set(objects)
    roots = [obj for obj in objects if obj.parent is None or obj.parent not in obj_set]
    if len(roots) == 1:
        root = roots[0]
        if root.name != label:
            root.name = _unique_object_name(label)
        return root
    root = bpy.data.objects.new(_unique_object_name(label), None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.25
    collection.objects.link(root)
    for child in roots:
        world_mat = child.matrix_world.copy()
        child.parent = root
        child.matrix_parent_inverse = root.matrix_world.inverted()
        child.matrix_world = world_mat
    objects.append(root)
    return root


def _purge_temporary_datablocks(
    objects: list[bpy.types.Object],
    new_meshes: set[bpy.types.Mesh],
    new_armatures: set[bpy.types.Armature],
    new_materials: set[bpy.types.Material],
    new_images: set[bpy.types.Image],
    new_node_groups: set[bpy.types.NodeTree],
    new_actions: set[bpy.types.Action],
) -> None:
    for obj in objects:
        try:
            bpy.data.objects.remove(obj, do_unlink=True)
        except ReferenceError:
            pass
    for mesh in new_meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for arm in new_armatures:
        if arm.users == 0:
            bpy.data.armatures.remove(arm)
    for mat in new_materials:
        if mat.users == 0:
            bpy.data.materials.remove(mat)
    for img in new_images:
        if img.users == 0:
            bpy.data.images.remove(img)
    for ng in new_node_groups:
        if ng.use_fake_user and ng.users == 1:
            ng.use_fake_user = False
        if ng.users == 0:
            bpy.data.node_groups.remove(ng)
    for act in new_actions:
        if act.users == 0:
            bpy.data.actions.remove(act)


def _import_glb_cold(
    context: bpy.types.Context,
    sess: Session,
    prop: propbrowse.WorldProp,
    collection: bpy.types.Collection,
    blend_path: Path,
    *,
    keep_in_scene: bool = True,
) -> tuple[bpy.types.Object | None, list[bpy.types.Object], tuple[Vector, Vector] | None, tuple]:
    """Cold `.glb` import: strip actions, harden/pack materials, compute bounds, and bake `.blend` cache."""
    glb = export_world_prop_glb(sess, prop)

    actions_before = set(bpy.data.actions)
    meshes_before = set(bpy.data.meshes)
    armatures_before = set(bpy.data.armatures)
    materials_before = set(bpy.data.materials)
    images_before = set(bpy.data.images)
    node_groups_before = set(bpy.data.node_groups)

    objects = importer._import_glb(context, glb)
    if not objects:
        raise RuntimeError(f"No objects were imported from {glb.name}.")

    for obj in objects:
        if obj.animation_data is not None and obj.animation_data.action is not None:
            obj.animation_data.action = None
    new_actions = {a for a in bpy.data.actions if a not in actions_before}
    for action in list(new_actions):
        if action.users == 0:
            bpy.data.actions.remove(action)
            new_actions.discard(action)

    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        collection.objects.link(obj)
        if obj.type == "ARMATURE" and obj.pose is not None:
            for pbone in obj.pose.bones:
                pbone.matrix_basis.identity()

    root = _wrap_or_rename_root(objects, collection, prop.label)

    new_meshes = {m for m in bpy.data.meshes if m not in meshes_before}
    new_armatures = {a for a in bpy.data.armatures if a not in armatures_before}
    new_materials = {m for m in bpy.data.materials if m not in materials_before}
    new_images = {i for i in bpy.data.images if i not in images_before}
    new_node_groups = {g for g in bpy.data.node_groups if g not in node_groups_before}

    _harden_world_prop_materials(objects, new_images)
    bounds = _mesh_world_bounds(context, objects)

    if bounds is not None:
        low, high = bounds
        center_x = (low.x + high.x) * 0.5
        center_y = (low.y + high.y) * 0.5
        orig_low_z = float(low.z)
        norm_low = (float(low.x - center_x), float(low.y - center_y), 0.0)
        norm_high = (float(high.x - center_x), float(high.y - center_y), float(high.z - orig_low_z))
        _record_rest_metadata(
            root,
            objects,
            norm_loc=root.location + Vector((-center_x, -center_y, -orig_low_z)),
            norm_low=norm_low,
            norm_high=norm_high,
            orig_low_z=orig_low_z,
        )
        try:
            save_prop_asset_blend(objects, blend_path, low, high)
        except OSError:
            pass

    if not keep_in_scene:
        _purge_temporary_datablocks(
            objects,
            new_meshes,
            new_armatures,
            new_materials,
            new_images,
            new_node_groups,
            new_actions,
        )
        return None, [], bounds, ()

    datablocks = (*new_meshes, *new_armatures, *new_materials, *new_images, *new_node_groups)
    return root, objects, bounds, datablocks


def _load_linked_collection(blend_path: Path) -> bpy.types.Collection:
    resolved = str(blend_path.resolve())
    for col in bpy.data.collections:
        if col.library is None:
            continue
        try:
            lib_path = str(Path(bpy.path.abspath(col.library.filepath)).resolve())
        except OSError:
            lib_path = col.library.filepath
        if lib_path == resolved and (
            col.name == PROP_ASSET_COLLECTION or col.name.startswith(PROP_ASSET_COLLECTION)
        ):
            return col

    with bpy.data.libraries.load(str(blend_path), link=True) as (data_from, data_to):
        matches = [c for c in data_from.collections if c == PROP_ASSET_COLLECTION]
        if not matches:
            matches = [c for c in data_from.collections if c.startswith(PROP_ASSET_COLLECTION)]
        data_to.collections = matches[:1]

    if not data_to.collections or data_to.collections[0] is None:
        raise RuntimeError(f"Prop asset library {blend_path.name} has no {PROP_ASSET_COLLECTION} collection.")
    return data_to.collections[0]


def _append_from_blend(
    blend_path: Path,
    collection: bpy.types.Collection,
    label: str,
) -> tuple[bpy.types.Object, list[bpy.types.Object], tuple]:
    """Append `PROP_ASSET_COLLECTION` from `blend_path` at native C speed."""
    meshes_before = set(bpy.data.meshes)
    armatures_before = set(bpy.data.armatures)
    materials_before = set(bpy.data.materials)
    images_before = set(bpy.data.images)
    node_groups_before = set(bpy.data.node_groups)
    libs_before = set(bpy.data.libraries)

    with bpy.data.libraries.load(str(blend_path), link=False) as (data_from, data_to):
        matches = [c for c in data_from.collections if c == PROP_ASSET_COLLECTION]
        if not matches:
            matches = [c for c in data_from.collections if c.startswith(PROP_ASSET_COLLECTION)]
        data_to.collections = matches[:1]

    if not data_to.collections or data_to.collections[0] is None:
        raise RuntimeError(f"Prop asset library {blend_path.name} has no {PROP_ASSET_COLLECTION} collection.")

    appended_col = data_to.collections[0]
    bounds_min = list(appended_col[PROP_ASSET_BOUNDS_MIN]) if PROP_ASSET_BOUNDS_MIN in appended_col else None
    bounds_max = list(appended_col[PROP_ASSET_BOUNDS_MAX]) if PROP_ASSET_BOUNDS_MAX in appended_col else None
    orig_low_z = float(appended_col[PROP_ASSET_ORIG_LOW_Z]) if PROP_ASSET_ORIG_LOW_Z in appended_col else None
    objects = list(appended_col.objects)
    for obj in objects:
        appended_col.objects.unlink(obj)
        collection.objects.link(obj)
    bpy.data.collections.remove(appended_col)

    for lib in [l for l in bpy.data.libraries if l not in libs_before]:
        try:
            bpy.data.libraries.remove(lib)
        except RuntimeError:
            pass

    if not objects:
        raise RuntimeError(f"Prop asset library {blend_path.name} contained no objects.")

    root = _wrap_or_rename_root(objects, collection, label)
    if bounds_min is not None and PROP_ASSET_BOUNDS_MIN not in root:
        root[PROP_ASSET_BOUNDS_MIN] = bounds_min
    if bounds_max is not None and PROP_ASSET_BOUNDS_MAX not in root:
        root[PROP_ASSET_BOUNDS_MAX] = bounds_max
    if orig_low_z is not None and PROP_ASSET_ORIG_LOW_Z not in root:
        root[PROP_ASSET_ORIG_LOW_Z] = orig_low_z
    if _NORM_LOC_PROP not in root:
        root[_NORM_LOC_PROP] = [float(root.location.x), float(root.location.y), float(root.location.z)]
    if _NORM_ROT_MODE_PROP not in root or _NORM_ROT_PROP not in root or _NORM_SCALE_PROP not in root:
        root[_NORM_ROT_MODE_PROP] = str(root.rotation_mode)
        root[_NORM_ROT_PROP] = _get_rotation_values(root)
        root[_NORM_SCALE_PROP] = [float(root.scale.x), float(root.scale.y), float(root.scale.z)]
    for obj in objects:
        if obj is not root and _NORM_BASIS_PROP not in obj:
            mb = obj.matrix_basis
            obj[_NORM_BASIS_PROP] = [float(mb[r][c]) for r in range(4) for c in range(4)]

    new_meshes = {m for m in bpy.data.meshes if m not in meshes_before}
    new_armatures = {a for a in bpy.data.armatures if a not in armatures_before}
    new_materials = {m for m in bpy.data.materials if m not in materials_before}
    new_images = {i for i in bpy.data.images if i not in images_before}
    new_node_groups = {g for g in bpy.data.node_groups if g not in node_groups_before}
    datablocks = (*new_meshes, *new_armatures, *new_materials, *new_images, *new_node_groups)
    return root, objects, datablocks


def import_world_prop(
    context: bpy.types.Context,
    sess: Session,
    prop: propbrowse.WorldProp,
    *,
    at_cursor: bool = True,
    snap_floor: bool = True,
    link: bool = False,
) -> bpy.types.Object:
    """Import a CS2 world prop into the current scene.

    Uses 3 fast paths before falling back to cold `.glb` import:
    1. `link=False` & same prop already in scene -> instant datablock instancing (< 0.1 ms).
    2. `link=False` & binary `.blend` asset exists -> C-speed native append (~5-8 ms).
    3. `link=True` -> Collection Instance linked directly to the cached `.blend` (0 local meshes).
    4. Cold `.glb` import -> hardens/packs materials, bakes binary `.blend` cache, and places cleanly.
    """
    prev_mode = context.mode
    prev_active = context.view_layer.objects.active
    prev_selected = list(context.selected_objects)

    if prev_mode != "OBJECT" and prev_active is not None:
        bpy.ops.object.mode_set(mode="OBJECT")

    root: bpy.types.Object | None = None
    try:
        collection = _ensure_props_collection(context.scene)
        blend_path = prop_asset_blend_path(sess.cache.version_dir, prop.model_path)
        cursor = context.scene.cursor.location

        # Fast Path 3: Optional Link-to-Cache mode (0 local meshes).
        if link:
            linked_col: bpy.types.Collection | None = None
            if blend_path.is_file() and blend_path.stat().st_size > 0:
                try:
                    linked_col = _load_linked_collection(blend_path)
                except (RuntimeError, OSError):
                    try:
                        blend_path.unlink(missing_ok=True)
                    except OSError:
                        pass
            if linked_col is None:
                _import_glb_cold(context, sess, prop, collection, blend_path, keep_in_scene=False)
                if not (blend_path.is_file() and blend_path.stat().st_size > 0):
                    raise RuntimeError(f"Could not bake prop asset library for {prop.model_path}.")
                linked_col = _load_linked_collection(blend_path)
            root = bpy.data.objects.new(_unique_object_name(prop.label), None)
            root.instance_type = "COLLECTION"
            root.instance_collection = linked_col
            collection.objects.link(root)
            orig_low_z = float(linked_col.get(PROP_ASSET_ORIG_LOW_Z, 0.0))
            target_x = cursor.x if at_cursor else 0.0
            target_y = cursor.y if at_cursor else 0.0
            target_z = cursor.z if at_cursor else 0.0
            if not snap_floor:
                target_z += orig_low_z
            root.location = Vector((target_x, target_y, target_z))
            root.update_tag()
            context.view_layer.update()

            owner = uuid.uuid4().hex
            root[ROLE_PROP] = WORLD_PROP_ROLE
            root[WORLD_PROP_PATH_PROP] = prop.model_path
            root[WORLD_PROP_PKG_PROP] = prop.package
            root[WORLD_PROP_OWNER_PROP] = owner
            root[WORLD_PROP_LINKED_PROP] = True
            root[WORLD_PROP_ASSET_PROP] = _asset_key(prop)
            root[importer.INSTANCE_PROP] = owner
            if PROP_ASSET_BOUNDS_MIN in linked_col:
                root[PROP_ASSET_BOUNDS_MIN] = list(linked_col[PROP_ASSET_BOUNDS_MIN])
            if PROP_ASSET_BOUNDS_MAX in linked_col:
                root[PROP_ASSET_BOUNDS_MAX] = list(linked_col[PROP_ASSET_BOUNDS_MAX])
            root[PROP_ASSET_ORIG_LOW_Z] = orig_low_z
            return root

        # Fast Path 1: Automatic in-scene datablock instancing (< 0.1 ms).
        src_root = _find_instancing_source(prop.model_path, prop.package)
        if src_root is not None:
            root, objects = _clone_prop_hierarchy(src_root, collection, prop.label)
            if _NORM_LOC_PROP in root and PROP_ASSET_BOUNDS_MIN in root:
                _place_normalized_root(root, cursor, at_cursor=at_cursor, snap_floor=snap_floor)
                context.view_layer.update()
            else:
                bounds = _mesh_world_bounds(context, objects)
                if bounds is not None:
                    low, high = bounds
                    center_x = (low.x + high.x) * 0.5
                    center_y = (low.y + high.y) * 0.5
                    target_x = cursor.x if at_cursor else 0.0
                    target_y = cursor.y if at_cursor else 0.0
                    dz = (cursor.z if at_cursor else 0.0) - (low.z if snap_floor else 0.0)
                    offset = Vector((target_x - center_x, target_y - center_y, dz))
                    root.matrix_world = Matrix.Translation(offset) @ root.matrix_world
                    root.update_tag()
                    context.view_layer.update()
                elif at_cursor:
                    root.matrix_world = Matrix.Translation(cursor) @ root.matrix_world
                    root.update_tag()
                    context.view_layer.update()
            _tag_local_prop(root, objects, prop)
            return root

        # Fast Path 2: Native binary `.blend` append (~5-8 ms).
        if blend_path.is_file() and blend_path.stat().st_size > 0:
            try:
                root, objects, datablocks = _append_from_blend(blend_path, collection, prop.label)
                _place_normalized_root(root, cursor, at_cursor=at_cursor, snap_floor=snap_floor)
                context.view_layer.update()
                _tag_local_prop(root, objects, prop, datablocks)
                return root
            except (RuntimeError, OSError):
                # Corrupt or unreadable cache file: rebuild cleanly via cold path.
                pass

        # Cold Fallback: `.glb` import -> harden/pack -> bake `.blend` -> place cleanly.
        root, objects, bounds, datablocks = _import_glb_cold(
            context,
            sess,
            prop,
            collection,
            blend_path,
            keep_in_scene=True,
        )
        assert root is not None
        if bounds is not None:
            low, high = bounds
            center_x = (low.x + high.x) * 0.5
            center_y = (low.y + high.y) * 0.5
            target_x = cursor.x if at_cursor else 0.0
            target_y = cursor.y if at_cursor else 0.0
            if snap_floor:
                target_z = cursor.z if at_cursor else 0.0
                dz = target_z - low.z
            else:
                dz = cursor.z if at_cursor else 0.0
            offset = Vector((target_x - center_x, target_y - center_y, dz))
            root.matrix_world = Matrix.Translation(offset) @ root.matrix_world
            root.update_tag()
            context.view_layer.update()
        elif at_cursor:
            root.matrix_world = Matrix.Translation(cursor) @ root.matrix_world
            root.update_tag()
            context.view_layer.update()

        _tag_local_prop(root, objects, prop, datablocks)
        return root
    finally:
        if prev_mode != "OBJECT" and prev_active is not None and prev_active.name in context.view_layer.objects:
            for obj in context.selected_objects:
                obj.select_set(False)
            for obj in prev_selected:
                if obj.name in context.view_layer.objects:
                    obj.select_set(True)
            context.view_layer.objects.active = prev_active
            try:
                bpy.ops.object.mode_set(mode=_restore_mode(prev_mode))
            except RuntimeError:
                pass
        elif root is not None and root.name in context.view_layer.objects:
            for obj in context.selected_objects:
                obj.select_set(False)
            root.select_set(True)
            context.view_layer.objects.active = root


def _collect_material_deps(mat: bpy.types.Material) -> tuple[set[bpy.types.Image], set[bpy.types.NodeTree]]:
    imgs: set[bpy.types.Image] = set()
    groups: set[bpy.types.NodeTree] = set()
    if mat is None or mat.node_tree is None:
        return imgs, groups
    stack = [mat.node_tree]
    visited: set[int] = set()
    while stack:
        tree = stack.pop()
        if tree is None or id(tree) in visited:
            continue
        visited.add(id(tree))
        for node in tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                imgs.add(node.image)
            elif node.type == "GROUP" and getattr(node, "node_tree", None) is not None:
                groups.add(node.node_tree)
                stack.append(node.node_tree)
    return imgs, groups


def remove_world_prop(target: bpy.types.Object | None) -> bool:
    """Remove a CS2 world prop and all 0-user owned datablocks (0 orphans, instancing/Shift+D/link safe)."""
    root = world_prop_root(target)
    if root is None:
        return False

    group = [root, *root.children_recursive]
    group_set = set(group)
    collections = list({col for obj in group for col in obj.users_collection})

    # Linked Collection Instance prop removal.
    if root.get(WORLD_PROP_LINKED_PROP):
        linked_col = root.instance_collection
        linked_lib = linked_col.library if linked_col is not None else None
        for obj in group:
            bpy.data.objects.remove(obj, do_unlink=True)
        if linked_col is not None and linked_col.users == 0:
            try:
                bpy.data.collections.remove(linked_col)
            except RuntimeError:
                pass
        if linked_lib is not None:
            still_used = any(
                (o.instance_collection is not None and o.instance_collection.library == linked_lib)
                or (o.data is not None and o.data.library == linked_lib)
                for o in bpy.data.objects
                if o.library is None
            )
            if not still_used:
                try:
                    bpy.data.libraries.remove(linked_lib)
                except RuntimeError:
                    pass
        scene_roots = {scene.collection for scene in bpy.data.scenes}
        for col in collections:
            if col in bpy.data.collections.values() and col not in scene_roots and not col.objects and not col.children:
                bpy.data.collections.remove(col)
        return True

    owner = str(root.get(WORLD_PROP_OWNER_PROP, "") or "")
    asset_tag = str(root.get(WORLD_PROP_ASSET_PROP, "") or "")

    # Check if other objects still reference this owner or asset tag.
    owner_shared = bool(owner) and any(
        obj not in group_set and obj.get(WORLD_PROP_OWNER_PROP) == owner
        for obj in bpy.data.objects
    )
    asset_shared = bool(asset_tag) and any(
        obj not in group_set and obj.get(WORLD_PROP_ASSET_PROP) == asset_tag
        for obj in bpy.data.objects
    )

    meshes: set[bpy.types.Mesh] = set()
    armatures: set[bpy.types.Armature] = set()
    materials: set[bpy.types.Material] = set()
    images: set[bpy.types.Image] = set()
    node_groups: set[bpy.types.NodeTree] = set()
    actions: set[bpy.types.Action] = set()

    for obj in group:
        if obj.animation_data is not None and obj.animation_data.action is not None:
            actions.add(obj.animation_data.action)
        if obj.type == "MESH" and obj.data is not None:
            meshes.add(obj.data)
            for slot in obj.material_slots:
                if slot.material is not None:
                    materials.add(slot.material)
                    m_imgs, m_groups = _collect_material_deps(slot.material)
                    images.update(m_imgs)
                    node_groups.update(m_groups)
            for mat in obj.data.materials:
                if mat is not None:
                    materials.add(mat)
                    m_imgs, m_groups = _collect_material_deps(mat)
                    images.update(m_imgs)
                    node_groups.update(m_groups)
        elif obj.type == "ARMATURE" and obj.data is not None:
            armatures.add(obj.data)

    for obj in group:
        bpy.data.objects.remove(obj, do_unlink=True)

    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for arm in armatures:
        if arm.users == 0:
            bpy.data.armatures.remove(arm)
    for mat in materials:
        if mat.users == 0:
            bpy.data.materials.remove(mat)
    for img in images:
        if img.users == 0:
            bpy.data.images.remove(img)
    for ng in node_groups:
        if ng.use_fake_user and ng.users == 1 and (
            ng.get(WORLD_PROP_OWNER_PROP) == owner
            or (asset_tag and ng.get(WORLD_PROP_ASSET_PROP) == asset_tag)
            or ng.name.startswith("glTF Material Output")
        ):
            ng.use_fake_user = False
        if ng.users == 0:
            bpy.data.node_groups.remove(ng)
    for act in actions:
        if act.users == 0:
            bpy.data.actions.remove(act)

    if owner and not owner_shared:
        for ng in [item for item in bpy.data.node_groups if item.get(WORLD_PROP_OWNER_PROP) == owner]:
            if ng.use_fake_user and ng.users == 1:
                ng.use_fake_user = False
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        for coll in (
            bpy.data.meshes,
            bpy.data.armatures,
            bpy.data.materials,
            bpy.data.images,
            bpy.data.actions,
        ):
            for db in [item for item in coll if item.get(WORLD_PROP_OWNER_PROP) == owner and item.users == 0]:
                coll.remove(db)

    if asset_tag and not asset_shared:
        for ng in [item for item in bpy.data.node_groups if item.get(WORLD_PROP_ASSET_PROP) == asset_tag]:
            if ng.use_fake_user and ng.users == 1:
                ng.use_fake_user = False
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        for coll in (
            bpy.data.meshes,
            bpy.data.armatures,
            bpy.data.materials,
            bpy.data.images,
            bpy.data.actions,
        ):
            for db in [item for item in coll if item.get(WORLD_PROP_ASSET_PROP) == asset_tag and item.users == 0]:
                coll.remove(db)

    scene_roots = {scene.collection for scene in bpy.data.scenes}
    for col in collections:
        if col not in scene_roots and not col.objects and not col.children:
            bpy.data.collections.remove(col)

    return True
