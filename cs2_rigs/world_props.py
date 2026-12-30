"""Import any CS2 world prop into Blender with accurate floor-snapping, material hardening, and 0-orphan removal."""

from __future__ import annotations

import uuid
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from . import importer
from .core import propbrowse, targets
from .session import Session

ROLE_PROP = targets.ROLE_PROP
WORLD_PROP_ROLE = "world_prop"
WORLD_PROP_PATH_PROP = "cs2rig_world_prop_path"
WORLD_PROP_PKG_PROP = "cs2rig_world_prop_pkg"
WORLD_PROP_OWNER_PROP = "cs2rig_world_prop_owner"
WORLD_PROP_COLLECTION = "CS2 Props"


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


def _harden_world_prop_materials(objects: list[bpy.types.Object], new_images: set[bpy.types.Image]) -> None:
    """Ensure imported world prop materials render cleanly in Cycles and Blender 5.3 EEVEE."""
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
                if node.type == "TEX_IMAGE" and node.image is not None and node.image in new_images:
                    if node.image.packed_file is None:
                        try:
                            node.image.pack()
                        except RuntimeError:
                            pass


def _mesh_world_bounds(context: bpy.types.Context, objects: list[bpy.types.Object]) -> tuple[Vector, Vector] | None:
    """Compute exact world-space `(low, high)` bounds across all imported mesh vertices."""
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
            if mesh is not None and len(mesh.vertices) > 0:
                for v in mesh.vertices:
                    co = mw @ v.co
                    if co.x < min_x:
                        min_x = co.x
                    if co.y < min_y:
                        min_y = co.y
                    if co.z < min_z:
                        min_z = co.z
                    if co.x > max_x:
                        max_x = co.x
                    if co.y > max_y:
                        max_y = co.y
                    if co.z > max_z:
                        max_z = co.z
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


def import_world_prop(
    context: bpy.types.Context,
    sess: Session,
    prop: propbrowse.WorldProp,
    *,
    at_cursor: bool = True,
    snap_floor: bool = True,
) -> bpy.types.Object:
    """Export (cached) and import a CS2 world prop cleanly into the current scene.

    Preserves the active mode if not in Object mode (e.g. Pose/Edit), otherwise leaves
    the newly imported prop root active and selected.
    """
    glb = export_world_prop_glb(sess, prop)

    prev_mode = context.mode
    prev_active = context.view_layer.objects.active
    prev_selected = list(context.selected_objects)

    if prev_mode != "OBJECT" and prev_active is not None:
        bpy.ops.object.mode_set(mode="OBJECT")

    root: bpy.types.Object | None = None
    try:
        actions_before = set(bpy.data.actions)
        meshes_before = set(bpy.data.meshes)
        armatures_before = set(bpy.data.armatures)
        materials_before = set(bpy.data.materials)
        images_before = set(bpy.data.images)
        node_groups_before = set(bpy.data.node_groups)

        objects = importer._import_glb(context, glb)
        if not objects:
            raise RuntimeError(f"No objects were imported from {glb.name}.")

        # Remove any unwanted animation clips carried by the GLB.
        for obj in objects:
            if obj.animation_data is not None and obj.animation_data.action is not None:
                obj.animation_data.action = None
        for action in [a for a in bpy.data.actions if a not in actions_before]:
            if action.users == 0:
                bpy.data.actions.remove(action)

        collection = _ensure_props_collection(context.scene)
        for obj in objects:
            for old in list(obj.users_collection):
                old.objects.unlink(obj)
            collection.objects.link(obj)
            if obj.type == "ARMATURE" and obj.pose is not None:
                for pbone in obj.pose.bones:
                    pbone.matrix_basis.identity()

        roots = [obj for obj in objects if obj.parent is None]
        if len(roots) == 1:
            root = roots[0]
            root.name = _unique_object_name(prop.label)
        else:
            root = bpy.data.objects.new(_unique_object_name(prop.label), None)
            root.empty_display_type = "PLAIN_AXES"
            root.empty_display_size = 0.25
            collection.objects.link(root)
            for child in roots:
                world_mat = child.matrix_world.copy()
                child.parent = root
                child.matrix_parent_inverse = root.matrix_world.inverted()
                child.matrix_world = world_mat
            objects.append(root)

        new_meshes = {m for m in bpy.data.meshes if m not in meshes_before}
        new_armatures = {a for a in bpy.data.armatures if a not in armatures_before}
        new_materials = {m for m in bpy.data.materials if m not in materials_before}
        new_images = {i for i in bpy.data.images if i not in images_before}
        new_node_groups = {g for g in bpy.data.node_groups if g not in node_groups_before}

        _harden_world_prop_materials(objects, new_images)

        bounds = _mesh_world_bounds(context, objects)
        cursor = context.scene.cursor.location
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

        owner = uuid.uuid4().hex
        root[ROLE_PROP] = WORLD_PROP_ROLE
        root[WORLD_PROP_PATH_PROP] = prop.model_path
        root[WORLD_PROP_PKG_PROP] = prop.package
        root[WORLD_PROP_OWNER_PROP] = owner
        root[importer.INSTANCE_PROP] = owner
        for obj in objects:
            if obj is not root:
                obj[WORLD_PROP_OWNER_PROP] = owner
        for db in (*new_meshes, *new_armatures, *new_materials, *new_images, *new_node_groups):
            db[WORLD_PROP_OWNER_PROP] = owner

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
    """Remove a CS2 world prop and all 0-user owned datablocks (0 orphans, Shift+D safe)."""
    root = world_prop_root(target)
    if root is None:
        return False

    group = [root, *root.children_recursive]
    group_set = set(group)
    owner = str(root.get(WORLD_PROP_OWNER_PROP, "") or "")

    # Check if another prop (e.g. Shift+D duplicate) still references this owner tag.
    owner_shared = bool(owner) and any(
        obj not in group_set and obj.get(WORLD_PROP_OWNER_PROP) == owner
        for obj in bpy.data.objects
    )

    collections = list({col for obj in group for col in obj.users_collection})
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
        if ng.use_fake_user and ng.users == 1 and (ng.get(WORLD_PROP_OWNER_PROP) == owner or ng.name.startswith("glTF Material Output")):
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

    scene_roots = {scene.collection for scene in bpy.data.scenes}
    for col in collections:
        if col not in scene_roots and not col.objects and not col.children:
            bpy.data.collections.remove(col)

    return True
