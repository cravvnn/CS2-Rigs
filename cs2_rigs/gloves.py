"""Put a glove finish on an agent's hands.

Every agent carries its default gloves as part of its model. A glove finish
belongs to a glove model, so applying one hides the default gloves and puts the
glove model's mesh on the agent's own skeleton. The finish's colour and surface
textures are composed from the game's glove shader inputs, once for each hand,
and the cloth parts get the sheen, coat and anisotropy their materials ask for.
"""

from __future__ import annotations

import math
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import importer, paint, rig, weather_coat
from .core import catalog as catalog_mod
from .core import composite
from .core import gloves as gloves_mod
from .core import log as log_mod
from .core import png, proc
from .core import skins as skins_mod
from .core import targets
from .session import Session, SetupError

GLOVE_PROP = "cs2rig_gloves"  # on the glove mesh: the finish it wears
WEAR_PROP = "cs2rig_gloves_wear"
SEED_PROP = "cs2rig_gloves_seed"
GLOVE_TUCK_KEY = "CS2Rig_Glove_Tuck"  # reversible shape key tucking hidden arm-stub verts inside custom gloves
DEFAULT_GLOVES = importer.DEFAULT_GLOVES_PART  # the agent's own mesh for its hands
FP_DEFAULT_GLOVES = "firstperson_default_gloves"
MESH_PART = "worldmodel"  # the third-person mesh of a glove model
FP_MESH_PART = "viewmodel"  # the high-poly first-person mesh of a glove model
TEXTURE_SIZE = 2048
EXPORT_WORKERS = 4  # textures converted at once; the converter's staging is per process and thread
SHEEN_NODE = "CS2Rig Sheen"  # the image node that feeds the cloth sheen
# Blender's Principled sheen is a broad lobe that adds a pale veil over the
# albedo at full weight. The game swaps cloth specular for a subtle velvet
# edge, so drive the sheen gently instead of washing the colour out.
SHEEN_BLENDER_SCALE = 0.25


def _default_gloves(armature: bpy.types.Object) -> bpy.types.Object | None:
    """The agent's or first-person rig's own gloves mesh, which a glove finish replaces.

    Files imported by 0.3.0+ carry a role property, so renaming the mesh does not
    lose it; older files are matched by their importer-given name.
    """
    meshes = [obj for obj in armature.children_recursive if obj.type == "MESH"]
    stamped = next((obj for obj in meshes if obj.get(importer.ROLE_PROP) == importer.DEFAULT_GLOVES_ROLE), None)
    if stamped is not None:
        return stamped
    marker = FP_DEFAULT_GLOVES if importer.is_viewmodel_arms(armature) else DEFAULT_GLOVES
    return next((obj for obj in meshes if marker in obj.name), None)


def _glove_meshes(armature: bpy.types.Object) -> list[bpy.types.Object]:
    return [obj for obj in armature.children_recursive if GLOVE_PROP in obj.keys()]


def worn_gloves(armature: bpy.types.Object) -> str:
    """The name of the glove finish on the agent, or ''."""
    return next((obj[GLOVE_PROP] for obj in _glove_meshes(armature)), "")


def worn_glove_settings(armature: bpy.types.Object) -> tuple[str, float, int] | None:
    """The glove finish on the agent with its wear and seed, or None."""
    mesh = next(iter(_glove_meshes(armature)), None)
    if mesh is None:
        return None
    return mesh[GLOVE_PROP], float(mesh.get(WEAR_PROP, 0.0)), int(mesh.get(SEED_PROP, 0))


def _show(obj: bpy.types.Object, shown: bool) -> None:
    obj.hide_set(not shown)
    obj.hide_render = not shown


def _remove_glove_tuck(armature: bpy.types.Object) -> None:
    """Remove the reversible `CS2Rig_Glove_Tuck` shape key (and `Basis` only if no other keys remain)."""
    for obj in armature.children_recursive:
        if obj.type != "MESH" or obj.data is None or _belongs_to_weapon(obj, armature):
            continue
        keys = obj.data.shape_keys
        if keys is None or GLOVE_TUCK_KEY not in keys.key_blocks:
            continue
        obj.shape_key_remove(keys.key_blocks[GLOVE_TUCK_KEY])
        keys = obj.data.shape_keys
        if keys is not None and len(keys.key_blocks) == 1 and keys.key_blocks[0].name == "Basis":
            obj.shape_key_remove(keys.key_blocks["Basis"])


def _restore_donor_default_gloves(armature: bpy.types.Object) -> bpy.types.Object | None:
    """Clone a matching agent's default gloves mesh when Shift+D skipped a hidden default mesh."""
    agent_key = str(armature.get(importer.AGENT_KEY_PROP, "") or "")
    if not agent_key:
        return None
    is_fp = importer.is_viewmodel_arms(armature)
    inst = str(armature.get(importer.INSTANCE_PROP, "") or "")
    candidates: list[tuple[int, bpy.types.Object, bpy.types.Object]] = []
    for other in bpy.data.objects:
        if other is armature or other.type != "ARMATURE" or other.library is not None:
            continue
        if str(other.get(importer.AGENT_KEY_PROP, "") or "") != agent_key:
            continue
        if importer.is_viewmodel_arms(other) != is_fp:
            continue
        src = _default_gloves(other)
        if src is None or src.data is None:
            continue
        score = 1 if (inst and str(other.get(importer.INSTANCE_PROP, "") or "") == inst) else 0
        candidates.append((score, other, src))
    if not candidates:
        return None
    candidates.sort(key=lambda row: row[0], reverse=True)
    _score, _donor, src = candidates[0]
    cloned = src.copy()
    cloned.data = src.data.copy()
    prefix = armature.name.removesuffix(".fp_skeleton").removesuffix(".skeleton")
    marker = FP_DEFAULT_GLOVES if is_fp else DEFAULT_GLOVES
    cloned.name = f"{prefix}.{marker}"
    col = (armature.users_collection or [bpy.context.scene.collection])[0]
    col.objects.link(cloned)
    cloned.parent = armature
    cloned.matrix_parent_inverse = src.matrix_parent_inverse.copy()
    cloned.matrix_basis = src.matrix_basis.copy()
    for mod in cloned.modifiers:
        if mod.type == "ARMATURE":
            mod.object = armature
    cloned[importer.ROLE_PROP] = importer.DEFAULT_GLOVES_ROLE
    return cloned


def _strip_custom_gloves(
    armature: bpy.types.Object,
    *,
    keep_materials: set[bpy.types.Material] | None = None,
) -> None:
    """Remove custom glove meshes and tuck shape keys without touching default gloves visibility."""
    _remove_glove_tuck(armature)
    keep = keep_materials or set()
    for obj in _glove_meshes(armature):
        materials = [slot.material for slot in obj.material_slots if slot.material is not None]
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        for material in materials:
            if material in keep:
                continue
            if material.users == 0:
                images = {
                    node.image
                    for node in (material.node_tree.nodes if material.node_tree is not None else ())
                    if node.type == "TEX_IMAGE" and node.image is not None
                }
                bpy.data.materials.remove(material)
                for image in images:
                    if image.users == 0:
                        bpy.data.images.remove(image)


def remove_gloves(armature: bpy.types.Object) -> None:
    """Give the agent its default gloves back."""
    default = _default_gloves(armature)
    custom = _glove_meshes(armature)
    if default is None and custom:
        default = _restore_donor_default_gloves(armature)
        if default is None:
            raise RuntimeError(
                "Cannot restore default gloves on this duplicated agent because Blender did not copy "
                "its hidden default gloves mesh. Apply another glove finish or re-import the agent."
            )
    _strip_custom_gloves(armature)
    if default is not None:
        _show(default, True)


def _export_model(session: Session, kit: skins_mod.PaintKit) -> Path:
    """The glove model converted from the game (cached after the first time). Needs no Blender."""
    item = gloves_mod.glove_item(kit)
    return session.export_model(gloves_mod.model_path(kit), session.cache.model_dir(f"glove/{item}"), [catalog_mod.BASE_CLIP], materials=True)


def _bring_in(context: bpy.types.Context, glb: Path, armature: bpy.types.Object) -> bpy.types.Object:
    """Import the glove model and keep its worldmodel or viewmodel mesh, put on the rig's skeleton."""
    fp = importer.is_viewmodel_arms(armature)
    mesh_part = FP_MESH_PART if fp else MESH_PART
    actions_before = set(bpy.data.actions)
    objects = importer._import_glb(context, glb)
    for action in [a for a in bpy.data.actions if a not in actions_before]:
        bpy.data.actions.remove(action)
    mesh = next((obj for obj in objects if obj.type == "MESH" and mesh_part in obj.name), None)
    if mesh is None:
        bpy.data.batch_remove(objects)
        kind = "first-person" if fp else "third-person"
        raise RuntimeError(f"{glb.name} has no {kind} glove mesh.")
    datas = {obj.data for obj in objects if obj is not mesh}
    bpy.data.batch_remove([obj for obj in objects if obj is not mesh])
    for data in datas:
        if data.users == 0 and isinstance(data, (bpy.types.Mesh, bpy.types.Armature)):
            (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.armatures).remove(data)

    # The glove skeleton shares the arm bones under the same names, so the weights carry over.
    for old in list(mesh.users_collection):
        old.objects.unlink(mesh)
    (armature.users_collection or [context.scene.collection])[0].objects.link(mesh)
    mesh.parent = armature
    mesh.matrix_parent_inverse.identity()
    for modifier in mesh.modifiers:
        if modifier.type == "ARMATURE":
            modifier.object = armature
            modifier.use_deform_preserve_volume = False
    prefix = armature.name.removesuffix(".fp_skeleton").removesuffix(".skeleton")
    mesh.name = f"{prefix}.gloves"
    mesh[importer.ROLE_PROP] = importer.GLOVE_ROLE
    importer.harden_character_materials([mesh], apply_cloth=False, apply_roughness_adjust=False)
    return mesh


# --------------------------------------------------------------------------- #
# wrist fit for bare arms
# --------------------------------------------------------------------------- #
ARM_FRAME_BONES = {"L": ("arm_lower_L", "hand_L"), "R": ("arm_lower_R", "hand_R")}


def _arm_frame(armature: bpy.types.Object, side: str):
    upper, hand = ARM_FRAME_BONES[side]
    if upper not in armature.data.bones or hand not in armature.data.bones:
        return None
    elbow = armature.data.bones[upper].head_local.copy()
    wrist = armature.data.bones[hand].head_local.copy()
    axis = wrist - elbow
    length = axis.length
    if length < 1e-5:
        return None
    axis.normalize()
    u = axis.cross(Vector((0.0, 0.0, 1.0)))
    if u.length < 1e-4:
        u = axis.cross(Vector((0.0, 1.0, 0.0)))
    u.normalize()
    v = axis.cross(u).normalized()
    return elbow, axis, length, u, v


def _bare_arm_material(
    default_gloves: bpy.types.Object | None,
    armature: bpy.types.Object | None = None,
) -> bpy.types.Material | None:
    """The agent's own bare-arm skin material, from default gloves or existing glove/body meshes."""
    candidates: list[bpy.types.Object] = []
    if default_gloves is not None:
        candidates.append(default_gloves)
    if armature is not None:
        candidates.extend(_glove_meshes(armature))
        for obj in armature.children_recursive:
            if obj.type == "MESH" and obj not in candidates and not _belongs_to_weapon(obj, armature):
                candidates.append(obj)
    for obj in candidates:
        for slot in obj.material_slots:
            material = slot.material
            if material is not None and "bare_arm" in paint._game_material(material).lower():
                return material
    return None


def _belongs_to_weapon(obj, armature: bpy.types.Object) -> bool:
    cur = obj
    while cur is not None and cur is not armature:
        if targets.is_weapon_root(cur):
            return True
        cur = cur.parent
    return False


def _mesh_coords_in_space(mesh: bpy.types.Mesh, matrix) -> np.ndarray:
    """All vertex positions of `mesh` transformed by 4x4 `matrix`, as `(N, 3)` float64."""
    count = len(mesh.vertices)
    if count == 0:
        return np.empty((0, 3), dtype=np.float64)
    buf = np.empty(count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", buf)
    coords = buf.reshape(count, 3)
    mat = np.asarray(matrix, dtype=np.float64)
    return coords @ mat[:3, :3].T + mat[:3, 3]


def _body_arm_vertices(armature, glove, default):
    """Rest-space vertex arrays of the agent's visible arm meshes, paired with their object."""
    arm_inv = armature.matrix_world.inverted()
    meshes = []
    for obj in armature.children_recursive:
        if obj.type != "MESH" or obj is glove or obj is default:
            continue
        if GLOVE_PROP in obj.keys() or obj.get(importer.ROLE_PROP) == importer.GLOVE_ROLE:
            continue
        name = obj.name.lower()
        if "firstperson" in name or "defusekit" in name or _belongs_to_weapon(obj, armature):
            continue
        pts = _mesh_coords_in_space(obj.data, arm_inv @ obj.matrix_world)
        if len(pts):
            meshes.append((pts, obj))
    return meshes


def _vertex_weights(obj: bpy.types.Object, index: int) -> dict[str, float]:
    vertex = obj.data.vertices[index]
    return {
        obj.vertex_groups[group.group].name: float(group.weight)
        for group in vertex.groups
        if group.weight > 1e-4
    }


def _smooth_weight(t: float, full: float, fade: float) -> float:
    if t <= full:
        return 1.0
    if t >= fade:
        return 0.0
    x = 1.0 - (t - full) / (fade - full)
    return x * x * (3.0 - 2.0 * x)


def _mesh_islands(mesh: bpy.types.Mesh) -> list[np.ndarray]:
    """Connected vertex components of `mesh` via edge adjacency."""
    count = len(mesh.vertices)
    if count == 0:
        return []
    parent = list(range(count))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    edge_count = len(mesh.edges)
    if edge_count:
        ev = np.empty(edge_count * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ev)
        for i in range(0, edge_count * 2, 2):
            a = find(int(ev[i]))
            b = find(int(ev[i + 1]))
            if a != b:
                parent[a] = b
    groups: dict[int, list[int]] = {}
    for i in range(count):
        groups.setdefault(find(i), []).append(i)
    return [np.asarray(verts, dtype=np.int32) for verts in groups.values()]


def _vertex_bare_arm_mask(obj: bpy.types.Object) -> np.ndarray:
    """Boolean mask of vertices belonging to any face using a `bare_arm` game material."""
    mesh = obj.data
    count = len(mesh.vertices)
    mask = np.zeros(count, dtype=bool)
    bare_slots = {
        idx
        for idx, slot in enumerate(obj.material_slots)
        if slot.material is not None and "bare_arm" in paint._game_material(slot.material).lower()
    }
    if not bare_slots:
        return mask
    for poly in mesh.polygons:
        if poly.material_index in bare_slots:
            for vi in poly.vertices:
                mask[vi] = True
    return mask


def clean_stray_forearm_weights(armature: bpy.types.Object) -> int:
    """Repair known Valve arm-skinning defects on third-person agent bodies (idempotent).

    Fixes four verified authoring bugs strictly from per-side geometry/weights:
    1. Stray torso/opposite-side weights (`spine_0`/`pelvis`) on forearm/wrist verts
       that pull bare wrists out of gloves in posed rifle clips.
    2. Mirrored bone-swap defects (`arm_lower_*_TWIST1` painted where `arm_lower_*`
       belongs, and `arm_upper_*_TWIST1` painted onto the distal bicep/elbow, e.g.
       Crasswater & Arno right arm).
    3. Bare forearms painted to 3-DOF `hand_*` with zero `arm_lower_*_TWIST1`
       (causing wrists to swing out of gloves on wrist bends).
    4. Zero-`TWIST` forearms where Valve skipped the 50% intermediate `arm_lower_*_TWIST`
       bone (causing severe LBS candy-wrapper collapse and dress-shirt cuff pinching
       under high wrist twist on `tm_professional`, `tm_phoenix`, `tm_balkan`, etc.),
       while keeping disconnected watches, bracelets, and cuff buttons rigid at their
       centroid `t`.
    """
    if armature is None or armature.type != "ARMATURE" or importer.is_viewmodel_arms(armature):
        return 0
    arm_inv = armature.matrix_world.inverted()
    cleaned = 0

    body_objs = [
        obj
        for obj in armature.children_recursive
        if obj.type == "MESH"
        and obj.data is not None
        and "thirdperson_body" in obj.name.lower()
        and not _belongs_to_weapon(obj, armature)
        and obj.vertex_groups
    ]
    if not body_objs:
        return 0

    pts_by_obj = {obj: _mesh_coords_in_space(obj.data, arm_inv @ obj.matrix_world) for obj in body_objs}
    touched_objs: set[bpy.types.Object] = set()

    for side in ("L", "R"):
        frame = _arm_frame(armature, side)
        if frame is None:
            continue
        elbow, axis, length, _u, _v = frame
        e_np = np.asarray(elbow, dtype=np.float64)
        ax_np = np.asarray(axis, dtype=np.float64)
        sign = 1.0 if side == "L" else -1.0

        upper_bone = armature.data.bones.get(f"arm_upper_{side}")
        if upper_bone is not None:
            sh = upper_bone.head_local
            up_vec = elbow - sh
            up_len = up_vec.length
            up_ax_np = np.asarray(up_vec.normalized(), dtype=np.float64) if up_len > 1e-5 else None
            sh_np = np.asarray(sh, dtype=np.float64)
        else:
            up_len = 0.0
            up_ax_np = None
            sh_np = None

        lo_name = f"arm_lower_{side}"
        t0_name = f"arm_lower_{side}_TWIST"
        t1_name = f"arm_lower_{side}_TWIST1"
        h_name = f"hand_{side}"
        up_name = f"arm_upper_{side}"
        ut0_name = f"arm_upper_{side}_TWIST"
        ut1_name = f"arm_upper_{side}_TWIST1"
        has_t1 = t1_name in armature.data.bones
        has_twists = t0_name in armature.data.bones and has_t1

        # Stage 1: Strip stray torso/opposite-side weights from arm-dominant forearm verts
        # AND collect per-side weight averages for Stage 2/3 defect detection.
        prox_lo: list[float] = []
        prox_t1: list[float] = []
        mid_lo: list[float] = []
        mid_t0: list[float] = []
        wr_t0: list[float] = []
        wr_t1: list[float] = []
        wr_h: list[float] = []
        dist_up: list[float] = []
        dist_ut1: list[float] = []
        side_geom: list[tuple[bpy.types.Object, np.ndarray, np.ndarray, np.ndarray, np.ndarray | None, np.ndarray | None]] = []

        for obj in body_objs:
            pts = pts_by_obj[obj]
            if len(pts) == 0:
                continue
            rel = pts - e_np
            proj = rel @ ax_np
            t = proj / length
            r = np.linalg.norm(rel - proj[:, None] * ax_np[None, :], axis=1)
            if up_ax_np is not None and sh_np is not None:
                rel_up = pts - sh_np
                proj_up = rel_up @ up_ax_np
                t_up = proj_up / up_len
                r_up = np.linalg.norm(rel_up - proj_up[:, None] * up_ax_np[None, :], axis=1)
            else:
                t_up = None
                r_up = None
            side_geom.append((obj, pts, t, r, t_up, r_up))

            verts = obj.data.vertices
            vgs = obj.vertex_groups
            allowed = {
                vg.index
                for vg in vgs
                if gloves_mod.is_arm_hand_bone(vg.name, side) or f"arm_upper_{side}" in vg.name
            }
            if not allowed:
                continue
            side_mask = pts[:, 0] * sign >= 0.04
            stray_cand = np.flatnonzero((pts[:, 0] * sign >= 0.05) & (t >= 0.45) & (t <= 1.05) & (r <= 0.09))
            for raw_idx in stray_cand:
                vi = int(raw_idx)
                arm_weights: list[tuple[int, float]] = []
                stray_groups: list[int] = []
                arm_w = 0.0
                for g in verts[vi].groups:
                    w = float(g.weight)
                    if w <= 1e-6:
                        continue
                    if g.group in allowed:
                        arm_weights.append((g.group, w))
                        arm_w += w
                    else:
                        stray_groups.append(g.group)
                if not stray_groups or arm_w < gloves_mod.ARM_WEIGHT_MIN:
                    continue
                for gi in stray_groups:
                    vgs[gi].remove([vi])
                for gi, w in arm_weights:
                    vgs[gi].add([vi], w / arm_w, "REPLACE")
                touched_objs.add(obj)
                cleaned += 1

            # Sample clean forearm stats after stray stripping.
            arm_bones_set = {lo_name, t0_name, t1_name, h_name, up_name, ut1_name}
            for raw_idx in np.flatnonzero(side_mask & (t >= 0.10) & (t <= 0.98) & (r <= 0.095)):
                vi = int(raw_idx)
                wmap = {vgs[g.group].name: float(g.weight) for g in verts[vi].groups if g.weight > 1e-4}
                if sum(wmap.get(bn, 0.0) for bn in arm_bones_set) < gloves_mod.ARM_WEIGHT_MIN:
                    continue
                ti = float(t[vi])
                if ti < 0.55:
                    prox_lo.append(wmap.get(lo_name, 0.0))
                    prox_t1.append(wmap.get(t1_name, 0.0))
                elif ti < 0.80:
                    mid_lo.append(wmap.get(lo_name, 0.0))
                    mid_t0.append(wmap.get(t0_name, 0.0))
                else:
                    wr_t0.append(wmap.get(t0_name, 0.0))
                    wr_t1.append(wmap.get(t1_name, 0.0))
                    wr_h.append(wmap.get(h_name, 0.0))

            if t_up is not None and r_up is not None:
                up_set = {up_name, ut0_name, ut1_name, lo_name, t1_name}
                for raw_idx in np.flatnonzero(side_mask & (t_up >= 0.65) & (t_up <= 1.00) & (r_up <= 0.11)):
                    vi = int(raw_idx)
                    wmap = {vgs[g.group].name: float(g.weight) for g in verts[vi].groups if g.weight > 1e-4}
                    if sum(wmap.get(bn, 0.0) for bn in up_set) < gloves_mod.ARM_WEIGHT_MIN:
                        continue
                    dist_up.append(wmap.get(up_name, 0.0))
                    dist_ut1.append(wmap.get(ut1_name, 0.0))

        plan = gloves_mod.detect_forearm_anomalies(
            prox_n=len(prox_lo),
            prox_lower=float(np.mean(prox_lo)) if prox_lo else 1.0,
            prox_twist1=float(np.mean(prox_t1)) if prox_t1 else 0.0,
            mid_n=len(mid_lo),
            mid_lower=float(np.mean(mid_lo)) if mid_lo else 0.0,
            mid_twist0=float(np.mean(mid_t0)) if mid_t0 else 0.5,
            wrist_n=len(wr_h),
            wrist_twist0=float(np.mean(wr_t0)) if wr_t0 else 0.5,
            wrist_twist1=float(np.mean(wr_t1)) if wr_t1 else 0.5,
            wrist_hand=float(np.mean(wr_h)) if wr_h else 0.0,
            dist_upper_n=len(dist_up),
            dist_upper=float(np.mean(dist_up)) if dist_up else 1.0,
            dist_upper_twist1=float(np.mean(dist_ut1)) if dist_ut1 else 0.0,
            has_twists=has_twists,
        )

        # Stage 2 & 3: Apply detected bone-swap, missing-wrist-TWIST1, and zero-TWIST repairs.
        for obj, pts, t, r, t_up, r_up in side_geom:
            verts = obj.data.vertices
            vgs = obj.vertex_groups
            side_mask = pts[:, 0] * sign >= 0.04

            # 2A. Repair mirrored Valve bone swaps (arm_lower_TWIST1 -> arm_lower, arm_upper_TWIST1 -> arm_upper).
            if plan.swap_lower or plan.swap_upper:
                vg_lo = vgs.get(lo_name) or vgs.new(name=lo_name)
                vg_t1 = vgs.get(t1_name)
                vg_up = vgs.get(up_name) or vgs.new(name=up_name)
                vg_ut1 = vgs.get(ut1_name)
                for raw_idx in np.flatnonzero(side_mask):
                    vi = int(raw_idx)
                    ti = float(t[vi])
                    ri = float(r[vi])
                    v = verts[vi]
                    wmap = {vgs[g.group].name: float(g.weight) for g in v.groups if g.weight > 1e-4}
                    changed = False
                    if plan.swap_lower and -0.15 <= ti <= 1.15 and ri <= 0.12:
                        w_t1 = wmap.get(t1_name, 0.0)
                        if w_t1 > 1e-4 and vg_t1 is not None:
                            wmap[lo_name] = wmap.get(lo_name, 0.0) + w_t1
                            wmap.pop(t1_name, None)
                            changed = True
                    if plan.swap_upper and vg_ut1 is not None:
                        in_elbow = -0.05 <= ti <= 0.25 and ri <= 0.11
                        in_bicep = (
                            t_up is not None
                            and r_up is not None
                            and 0.50 <= float(t_up[vi]) <= 1.05
                            and float(r_up[vi]) <= 0.12
                        )
                        if in_elbow or in_bicep:
                            w_ut1 = wmap.get(ut1_name, 0.0)
                            if w_ut1 > 1e-4:
                                if in_elbow:
                                    alpha = 1.0
                                else:
                                    alpha = min(1.0, max(0.0, (float(t_up[vi]) - 0.50) / 0.25))
                                if alpha > 1e-4:
                                    move = w_ut1 * alpha
                                    rem = w_ut1 - move
                                    wmap[up_name] = wmap.get(up_name, 0.0) + move
                                    if rem < 1e-4:
                                        wmap.pop(ut1_name, None)
                                    else:
                                        wmap[ut1_name] = rem
                                    changed = True
                    if changed:
                        for bn in (lo_name, t1_name, up_name, ut1_name):
                            vg = vgs.get(bn)
                            if vg is not None:
                                vg.remove([vi])
                        for bn in (lo_name, t1_name, up_name, ut1_name):
                            wv = wmap.get(bn, 0.0)
                            if wv > 1e-4:
                                (vgs.get(bn) or vgs.new(name=bn)).add([vi], wv, "REPLACE")
                        touched_objs.add(obj)
                        cleaned += 1

            # 2B. Remap 3-DOF hand_* weights painted proximally onto bare forearms (e.g. Crasswater L & R)
            # into the 1-DOF forearm twist chain (arm_lower, TWIST, TWIST1).
            if plan.missing_wrist_twist1 and has_twists:
                vg_lo = vgs.get(lo_name) or vgs.new(name=lo_name)
                vg_t0 = vgs.get(t0_name) or vgs.new(name=t0_name)
                vg_t1 = vgs.get(t1_name) or vgs.new(name=t1_name)
                vg_h = vgs.get(h_name)
                for raw_idx in np.flatnonzero(side_mask & (t >= 0.22) & (t <= 0.97) & (r <= 0.11)):
                    vi = int(raw_idx)
                    v = verts[vi]
                    wmap = {vgs[g.group].name: float(g.weight) for g in v.groups if g.weight > 1e-4}
                    w_h = wmap.get(h_name, 0.0)
                    w_lo = wmap.get(lo_name, 0.0)
                    w_t0 = wmap.get(t0_name, 0.0)
                    w_t1 = wmap.get(t1_name, 0.0)
                    pool = w_lo + w_t0 + w_t1 + w_h
                    if pool < gloves_mod.ARM_WEIGHT_MIN:
                        continue
                    native_s = (0.5 * w_t0 + w_t1 + w_h) / pool
                    s = gloves_mod.target_forearm_twist_frac(float(t[vi]), native_s, stiff=True)
                    new_lo, new_t0, new_t1 = gloves_mod.split_forearm_twist_weights(pool, s)
                    if (
                        w_h <= 1e-4
                        and abs(new_lo - w_lo) < 1e-3
                        and abs(new_t0 - w_t0) < 1e-3
                        and abs(new_t1 - w_t1) < 1e-3
                    ):
                        continue
                    for vg in (vg_lo, vg_t0, vg_t1):
                        vg.remove([vi])
                    if vg_h is not None and w_h > 1e-4:
                        vg_h.remove([vi])
                    if new_lo > 1e-4:
                        vg_lo.add([vi], new_lo, "REPLACE")
                    if new_t0 > 1e-4:
                        vg_t0.add([vi], new_t0, "REPLACE")
                    if new_t1 > 1e-4:
                        vg_t1.add([vi], new_t1, "REPLACE")
                    touched_objs.add(obj)
                    cleaned += 1
            elif has_t1:
                # Single-vertex fallback for any isolated proximal wrist vertex with heavy hand_* and 0 TWIST1.
                vg_h = vgs.get(h_name)
                if vg_h is not None:
                    vg_t1 = vgs.get(t1_name)
                    for raw_idx in np.flatnonzero(side_mask & (t >= 0.70) & (t <= 0.97) & (r <= 0.09)):
                        vi = int(raw_idx)
                        v = verts[vi]
                        wmap = {vgs[g.group].name: float(g.weight) for g in v.groups if g.weight > 1e-4}
                        w_h = wmap.get(h_name, 0.0)
                        w_t1 = wmap.get(t1_name, 0.0)
                        if w_h <= 0.35 or w_t1 >= 0.05:
                            continue
                        arm_w = sum(w for bn, w in wmap.items() if gloves_mod.is_arm_hand_bone(bn, side) or f"arm_upper_{side}" in bn)
                        if arm_w < gloves_mod.ARM_WEIGHT_MIN:
                            continue
                        if vg_t1 is None:
                            vg_t1 = vgs.new(name=t1_name)
                        vg_h.remove([vi])
                        vg_t1.add([vi], w_h, "REPLACE")
                        touched_objs.add(obj)
                        cleaned += 1

            # 3. Repair zero-TWIST forearms by routing forearm pool through the 50% intermediate TWIST bone
            # (and smoothing stiff wrists while keeping disconnected watches/bracelets/buttons rigid).
            if plan.zero_twist0 and not plan.missing_wrist_twist1 and has_twists:
                vg_lo = vgs.get(lo_name) or vgs.new(name=lo_name)
                vg_t0 = vgs.get(t0_name) or vgs.new(name=t0_name)
                vg_t1 = vgs.get(t1_name) or vgs.new(name=t1_name)
                islands = _mesh_islands(obj.data)
                island_rigid_t: dict[int, float] = {}
                for isl in islands:
                    if len(isl) == 0:
                        continue
                    sm = (pts[isl, 0] * sign >= 0.04) & (t[isl] >= 0.15) & (t[isl] <= 1.08) & (r[isl] <= 0.11)
                    if not sm.any():
                        continue
                    sidx = isl[sm]
                    t_min_isl = float(np.min(t[sidx]))
                    t_max_isl = float(np.max(t[sidx]))
                    # Disconnected wrist/forearm accessory (watch, bracelet, cuff button):
                    # keep uniform twist at median t so rigid props never shear or flatten.
                    if t_min_isl >= gloves_mod.BARE_ARM_ISLAND_T_MIN or (len(isl) <= 150 and (t_max_isl - t_min_isl) <= 0.35):
                        t_med = float(np.median(t[sidx]))
                        for raw_vi in sidx:
                            island_rigid_t[int(raw_vi)] = t_med

                for raw_idx in np.flatnonzero(side_mask & (t >= 0.15) & (t <= 1.08) & (r <= 0.11)):
                    vi = int(raw_idx)
                    v = verts[vi]
                    wmap = {vgs[g.group].name: float(g.weight) for g in v.groups if g.weight > 1e-4}
                    w_lo = wmap.get(lo_name, 0.0)
                    w_t0 = wmap.get(t0_name, 0.0)
                    w_t1 = wmap.get(t1_name, 0.0)
                    pool = w_lo + w_t0 + w_t1
                    if pool < 0.15:
                        continue
                    ti_eff = island_rigid_t.get(vi, float(t[vi]))
                    native_s = (0.5 * w_t0 + w_t1) / pool
                    s = gloves_mod.target_forearm_twist_frac(ti_eff, native_s, stiff=plan.stiff_forearm)
                    new_lo, new_t0, new_t1 = gloves_mod.split_forearm_twist_weights(pool, s)
                    if (
                        abs(new_lo - w_lo) < 1e-3
                        and abs(new_t0 - w_t0) < 1e-3
                        and abs(new_t1 - w_t1) < 1e-3
                    ):
                        continue
                    for vg in (vg_lo, vg_t0, vg_t1):
                        vg.remove([vi])
                    if new_lo > 1e-4:
                        vg_lo.add([vi], new_lo, "REPLACE")
                    if new_t0 > 1e-4:
                        vg_t0.add([vi], new_t0, "REPLACE")
                    if new_t1 > 1e-4:
                        vg_t1.add([vi], new_t1, "REPLACE")
                    touched_objs.add(obj)
                    cleaned += 1

    for obj in touched_objs:
        obj.data.update()
    return cleaned


def _arm_weighted_mask(obj: bpy.types.Object, side: str, indices: np.ndarray) -> np.ndarray:
    """Boolean mask over `indices` selecting vertices with >= 0.50 combined arm/hand bone weight on `side`."""
    group_allowed = {
        group.index
        for group in obj.vertex_groups
        if gloves_mod.is_arm_hand_bone(group.name, side)
    }
    out = np.zeros(len(indices), dtype=bool)
    if not group_allowed:
        return out
    verts = obj.data.vertices
    min_w = gloves_mod.ARM_WEIGHT_MIN
    for pos, raw_idx in enumerate(indices):
        total = 0.0
        for g in verts[int(raw_idx)].groups:
            if g.group in group_allowed:
                total += g.weight
        if total >= min_w:
            out[pos] = True
    return out


def _build_surface_bvh(
    sources: list[tuple[bpy.types.Object, np.ndarray, np.ndarray]],
) -> tuple[BVHTree | None, list[tuple[bpy.types.Object, int, int, int, np.ndarray, np.ndarray, np.ndarray]]]:
    """Build a rest-space `BVHTree` over selected triangles from `(obj, pts_arm, valid_mask)` sources.

    Returns `(bvh, tri_meta)` where `tri_meta[tri_idx]` gives `(obj, v0, v1, v2, p0, p1, p2)`
    for exact barycentric bone-weight interpolation on any BVH hit.
    """
    verts: list[tuple[float, float, float]] = []
    tris: list[tuple[int, int, int]] = []
    tri_meta: list[tuple[bpy.types.Object, int, int, int, np.ndarray, np.ndarray, np.ndarray]] = []
    for obj, pts_arm, valid_mask in sources:
        mesh = obj.data
        if mesh is None or len(pts_arm) == 0 or not np.any(valid_mask):
            continue
        base_offset = len(verts)
        remap: dict[int, int] = {}
        for poly in mesh.polygons:
            pverts = poly.vertices
            if len(pverts) < 3:
                continue
            if not all(bool(valid_mask[int(vi)]) for vi in pverts):
                continue
            local_ids: list[int] = []
            for raw_vi in pverts:
                vi = int(raw_vi)
                mapped = remap.get(vi)
                if mapped is None:
                    mapped = base_offset + len(remap)
                    remap[vi] = mapped
                    pt = pts_arm[vi]
                    verts.append((float(pt[0]), float(pt[1]), float(pt[2])))
                local_ids.append(mapped)
            v0 = int(pverts[0])
            l0 = local_ids[0]
            p0 = pts_arm[v0]
            for k in range(1, len(pverts) - 1):
                v1 = int(pverts[k])
                v2 = int(pverts[k + 1])
                tris.append((l0, local_ids[k], local_ids[k + 1]))
                tri_meta.append((obj, v0, v1, v2, p0, pts_arm[v1], pts_arm[v2]))
    if not tris:
        return None, []
    return BVHTree.FromPolygons(verts, tris), tri_meta


def _ray_first_valid_hit(
    bvh: BVHTree,
    origin: Vector,
    direction: Vector,
    max_dist: float,
    min_dist: float = 0.015,
) -> float | None:
    """Cast outward from `origin` along unit `direction`, skipping micro-center hits `< min_dist`."""
    traveled = 0.0
    cur = origin
    for _ in range(4):
        rem = max_dist - traveled
        if rem <= 1e-5:
            return None
        loc, _norm, _idx, dist = bvh.ray_cast(cur, direction, rem)
        if loc is None:
            return None
        total = traveled + float(dist)
        if total >= min_dist:
            return total
        step = float(dist) + 0.001
        traveled += step
        cur = origin + direction * traveled
    return None


def _ray_outer_sleeve_hit(
    bvh: BVHTree,
    origin: Vector,
    direction: Vector,
    start_radius: float = 0.14,
    min_radius: float = 0.018,
) -> tuple[float, Vector, int] | None:
    """Cast INWARD toward `origin` along `-direction` so the first hit is the true outer sleeve wall.

    Automatically ignores inward-folded sleeve cuff linings (ST6, Balkan, SWAT) that sit inside
    the outer jacket fabric.
    """
    start = origin + direction * start_radius
    inward = -direction
    loc, _norm, idx, dist = bvh.ray_cast(start, inward, start_radius - min_radius)
    if loc is None or idx is None:
        return None
    r_outer = start_radius - float(dist)
    if r_outer < min_radius:
        return None
    return r_outer, loc, int(idx)


def _sample_sleeve_weights(
    sleeve_bvh: BVHTree,
    tri_meta: list[tuple[bpy.types.Object, int, int, int, np.ndarray, np.ndarray, np.ndarray]],
    query_pt: Vector,
    side: str,
    weight_cache: dict[tuple[int, int], dict[str, float]],
    *,
    hit_tri: int | None = None,
    hit_loc: Vector | None = None,
) -> dict[str, float]:
    """Interpolate arm/hand bone weights from the exact closest triangle on the sleeve surface."""
    if hit_tri is not None and hit_loc is not None and 0 <= hit_tri < len(tri_meta):
        tri_idx = hit_tri
        loc = hit_loc
    else:
        loc, _norm, tri_idx, _dist = sleeve_bvh.find_nearest(query_pt)
        if loc is None or tri_idx is None or tri_idx < 0 or tri_idx >= len(tri_meta):
            return {}
    s_obj, v0, v1, v2, p0, p1, p2 = tri_meta[int(tri_idx)]
    obj_id = id(s_obj)

    def get_w(vi: int) -> dict[str, float]:
        key = (obj_id, vi)
        cached = weight_cache.get(key)
        if cached is None:
            cached = _vertex_weights(s_obj, vi)
            weight_cache[key] = cached
        return cached

    bary = gloves_mod.triangle_barycentric((loc.x, loc.y, loc.z), p0, p1, p2)
    return gloves_mod.interpolate_triangle_weights(get_w(v0), get_w(v1), get_w(v2), bary, side)


def _apply_glove_tuck(
    armature: bpy.types.Object,
    tuck_targets: list[tuple],
) -> int:
    """Create a 100%-reversible `CS2Rig_Glove_Tuck` shape key ONLY where hidden bare-arm skin would poke through.

    Uses exact 3D `BVHTree` outward raycasts against the unmodified glove surface so:
    - Visible forearm skin outside the glove collar (`t <= local_rim + margin`) is 100% untouched.
    - Open V-notches / strap cutouts where no glove face covers the skin are 100% untouched.
    - Watches, bracelets, and sleeved meshes are never touched.
    """
    _remove_glove_tuck(armature)
    if not tuck_targets:
        return 0
    arm_inv = armature.matrix_world.inverted()
    edits_by_obj: dict[bpy.types.Object, dict[int, Vector]] = {}
    fan_angles = (-math.radians(10.0), 0.0, math.radians(10.0))

    for (
        obj,
        v_indices,
        pts_arm,
        bt,
        bu,
        bv,
        elbow_np,
        axis_np,
        length,
        u_np,
        v_np,
        gt_side,
        ga_side,
        gb_side,
        glove_bvh,
        center,
    ) in tuck_targets:
        if len(v_indices) == 0:
            continue
        rim_table = gloves_mod.per_angle_rim_table(gt_side, ga_side, gb_side, center=center, percentile=5.0)
        if rim_table is None:
            continue
        ext_ang, ext_rim = rim_table
        u0, v0 = center
        du = bu - u0
        dv = bv - v0
        br = np.hypot(du, dv)
        b_ang = np.arctan2(dv, du)
        local_rim = np.interp(b_ang, ext_ang, ext_rim)
        t_starts = local_rim + gloves_mod.TUCK_COLLAR_MARGIN_T

        cand = np.flatnonzero(np.isfinite(bt) & np.isfinite(br) & (br > 1e-5) & (bt > t_starts) & (bt <= 1.25))
        if len(cand) == 0:
            continue
        t_arm_end = float(np.max(bt[cand]))
        t_rim_med = float(np.median(ext_rim))
        eff_ramp = min(gloves_mod.TUCK_RAMP_SPAN_T, max(0.010, (t_arm_end - t_rim_med) * 0.45))

        arm_to_obj = (arm_inv @ obj.matrix_world).inverted()
        obj_edits = edits_by_obj.setdefault(obj, {})

        for pos in cand:
            ti = float(bt[pos])
            ri = float(br[pos])
            th = float(b_ang[pos])
            orig_np = elbow_np + (ti * length) * axis_np + u0 * u_np + v0 * v_np
            orig_vec = Vector((float(orig_np[0]), float(orig_np[1]), float(orig_np[2])))

            r_wall: float | None = None
            if glove_bvh is not None:
                center_dir_np = u_np * math.cos(th) + v_np * math.sin(th)
                center_dir = Vector((float(center_dir_np[0]), float(center_dir_np[1]), float(center_dir_np[2])))
                center_hit = _ray_first_valid_hit(glove_bvh, orig_vec, center_dir, 0.085, gloves_mod.CUFF_INNER_MIN_RADIUS)
                hits: list[float] = []
                if center_hit is not None:
                    hits.append(center_hit)
                elif ti <= float(local_rim[pos]) + 0.015:
                    # Near the cuff opening with no enclosing glove face: open V-notch, leave visible skin untouched.
                    continue
                for d_ang in (fan_angles[0], fan_angles[2]):
                    d_np = u_np * math.cos(th + d_ang) + v_np * math.sin(th + d_ang)
                    d_vec = Vector((float(d_np[0]), float(d_np[1]), float(d_np[2])))
                    h = _ray_first_valid_hit(glove_bvh, orig_vec, d_vec, 0.085, gloves_mod.CUFF_INNER_MIN_RADIUS)
                    if h is not None:
                        hits.append(h)
                if hits:
                    r_wall = min(hits)

            if r_wall is None:
                continue
            shift = gloves_mod.radial_tuck_shift(
                ri,
                r_wall,
                ti,
                float(t_starts[pos]),
                eff_ramp,
                clearance=gloves_mod.TUCK_WALL_CLEARANCE,
                min_ratio=gloves_mod.TUCK_MIN_RADIUS_RATIO,
            )
            if shift < -1e-6:
                rad_dir = (u_np * float(du[pos]) + v_np * float(dv[pos])) / ri
                new_arm = Vector(pts_arm[pos] + rad_dir * shift)
                obj_edits[int(v_indices[pos])] = arm_to_obj @ new_arm

    tucked_total = 0
    for obj, edits in edits_by_obj.items():
        if not edits:
            continue
        if obj.data.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
        key = obj.shape_key_add(name=GLOVE_TUCK_KEY, from_mix=False)
        key.slider_min = 0.0
        key.slider_max = 1.0
        key.value = 1.0
        for idx, new_co in edits.items():
            key.data[idx].co = new_co
        obj.data.update()
        tucked_total += len(edits)
    return tucked_total


def _vertex_material_sets(obj: bpy.types.Object) -> list[set[str]]:
    """Per-vertex set of lowercase game/Blender material names used by adjacent faces."""
    mesh = obj.data
    mats: list[set[str]] = [set() for _ in range(len(mesh.vertices))]
    slot_names: list[str] = []
    for slot in obj.material_slots:
        if slot.material is None:
            slot_names.append("")
        else:
            gm = paint._game_material(slot.material).lower()
            slot_names.append(gm or slot.material.name.lower())
    for poly in mesh.polygons:
        mi = poly.material_index
        if mi < 0 or mi >= len(slot_names):
            continue
        name = slot_names[mi]
        if not name:
            continue
        for vi in poly.vertices:
            mats[vi].add(name)
    return mats


def _fit_sleeved_cuff(
    glove: bpy.types.Object,
    mesh: bpy.types.Mesh,
    glove_coords: np.ndarray,
    arm_to_glove,
    elbow_np: np.ndarray,
    axis_np: np.ndarray,
    length: float,
    u_np: np.ndarray,
    v_np: np.ndarray,
    g_indices: np.ndarray,
    t_g: np.ndarray,
    a_g: np.ndarray,
    b_g: np.ndarray,
    t_rim: float,
    sleeve_points: list[tuple[float, float, float, dict[str, float]]],
    sleeve_bvh: BVHTree | None,
    sleeve_tri_meta: list[tuple[bpy.types.Object, int, int, int, np.ndarray, np.ndarray, np.ndarray]],
    side_glove_islands: list[np.ndarray],
    side: str,
) -> bool:
    """Keep a custom glove's hidden sub-sleeve cuff cleanly inside an overlapping sleeve at every pose.

    - Never modifies a single vertex, shape key, or bone weight of the sleeve mesh.
    - Never modifies any visible part of the glove outside the sleeve (`t >= t_sleeve_end(theta)`).
    - Uses exact 3D inward raycasts against `sleeve_bvh` to find the true outer sleeve surface
      (immune to inward-folded cuff linings on ST6/Balkan/SWAT and buttons/plackets on Number K/Sally).
    - Transfers exact barycentric sleeve-triangle bone weights strictly inside the sleeve so hidden
      cuffs move in 100% LBS lockstep with the sleeve under arbitrary wrist bends and twists.
    - Keeps hidden sub-sleeve strap/buckle islands coherent as uniform-weight units so they never tear.
    """
    outer_pts = [p for p in sleeve_points if math.hypot(p[1], p[2]) >= 0.022]
    if len(outer_pts) < 6 or sleeve_bvh is None:
        return False
    t_vals = np.fromiter((p[0] for p in outer_pts), dtype=np.float64, count=len(outer_pts))
    t_sleeve_end = float(np.percentile(t_vals, 95))
    if t_sleeve_end <= t_rim + 0.015:
        return False

    band_pts = [p for p in outer_pts if (t_rim - 0.03) <= p[0] <= (t_sleeve_end + 0.025)]
    if len(band_pts) < 6:
        band_pts = outer_pts
    st_arr = np.fromiter((p[0] for p in band_pts), dtype=np.float64, count=len(band_pts))
    su_arr = np.fromiter((p[1] for p in band_pts), dtype=np.float64, count=len(band_pts))
    sv_arr = np.fromiter((p[2] for p in band_pts), dtype=np.float64, count=len(band_pts))

    # Tessellation-invariant distal sleeve centerline (immune to button/placket vertex clusters).
    distal = st_arr >= (t_sleeve_end - 0.08)
    if int(np.sum(distal)) >= 6:
        cu = 0.5 * (float(np.min(su_arr[distal])) + float(np.max(su_arr[distal])))
        cv = 0.5 * (float(np.min(sv_arr[distal])) + float(np.max(sv_arr[distal])))
    else:
        cu = 0.5 * (float(np.min(su_arr)) + float(np.max(su_arr)))
        cv = 0.5 * (float(np.min(sv_arr)) + float(np.max(sv_arr)))

    end_table = gloves_mod.per_angle_rim_table(
        st_arr,
        su_arr,
        sv_arr,
        center=(cu, cv),
        percentile=95.0,
        n_sectors=16,
        min_radius=0.022,
    )
    t_cap = gloves_mod.SLEEVE_CUFF_MAX_T
    t_global_end = min(t_sleeve_end, t_cap)

    # Identify strap/buckle sub-islands completely covered inside the sleeve so they get one
    # coherent uniform bone weight (never split across bones) while staying tucked inside the sleeve.
    hidden_island_weight_anchor: dict[int, tuple[float, Vector]] = {}
    for isl in side_glove_islands:
        if len(isl) == 0 or len(isl) > 120:
            continue
        t_isl = t_g[isl]
        if float(np.percentile(t_isl, 85)) <= t_global_end + 0.008:
            med_t = float(np.median(t_isl))
            centroid = glove_coords[isl].mean(axis=0)
            c_vec = Vector((float(centroid[0]), float(centroid[1]), float(centroid[2])))
            for raw_vi in isl:
                hidden_island_weight_anchor[int(raw_vi)] = (med_t, c_vec)

    groups: dict[str, bpy.types.VertexGroup] = {}

    def group_for(name: str) -> bpy.types.VertexGroup:
        group = groups.get(name)
        if group is None:
            group = glove.vertex_groups.get(name) or glove.vertex_groups.new(name=name)
            groups[name] = group
        return group

    weight_cache: dict[tuple[int, int], dict[str, float]] = {}
    island_tw_cache: dict[int, dict[str, float]] = {}
    fan_angles = (-math.radians(10.0), 0.0, math.radians(10.0))
    clearance = gloves_mod.SLEEVE_CUFF_CLEARANCE
    min_r = 0.018
    modified = False

    for raw_index in g_indices:
        index = int(raw_index)
        t = float(t_g[index])
        if t > t_cap + 0.025:
            continue
        a_rel = float(a_g[index]) - cu
        b_rel = float(b_g[index]) - cv
        r0 = math.hypot(a_rel, b_rel)
        if r0 < gloves_mod.CUFF_INNER_MIN_RADIUS:
            continue
        ang = math.atan2(b_rel, a_rel)
        if end_table is not None:
            t_local_end = min(float(np.interp(ang, end_table[0], end_table[1])), t_cap)
        else:
            t_local_end = t_global_end

        t_geom_full = min(t_local_end, t_cap)
        t_geom_fade = min(t_local_end + 0.022, t_cap + 0.022)
        t_w_full = min(t_local_end - 0.005, t_cap - 0.005)
        t_w_fade = min(t_local_end + 0.015, t_cap + 0.015)

        anchor = hidden_island_weight_anchor.get(index)
        t_w = anchor[0] if anchor is not None else t
        if t > t_geom_fade and t_w > t_w_fade:
            continue

        vertex = mesh.vertices[index]
        geom_w = _smooth_weight(t, t_geom_full, t_geom_fade)
        center_hit_info: tuple[float, Vector, int] | None = None

        if geom_w > 1e-4:
            # Probe at t (falling back slightly proximally inside the hem during the exit fade)
            # so there is never a hard step right at an angled dress-shirt edge.
            probe_ts = [t]
            if t > t_local_end - 0.018:
                probe_ts.append(min(t, t_local_end - 0.018))
            hits_r: list[float] = []
            for tp in probe_ts:
                orig_np = elbow_np + (tp * length) * axis_np + cu * u_np + cv * v_np
                orig_vec = Vector((float(orig_np[0]), float(orig_np[1]), float(orig_np[2])))
                for d_ang in fan_angles:
                    d_np = u_np * math.cos(ang + d_ang) + v_np * math.sin(ang + d_ang)
                    d_vec = Vector((float(d_np[0]), float(d_np[1]), float(d_np[2])))
                    res = _ray_outer_sleeve_hit(sleeve_bvh, orig_vec, d_vec, 0.14, min_r)
                    if res is not None:
                        hits_r.append(res[0])
                        if abs(d_ang) < 1e-6 and center_hit_info is None:
                            center_hit_info = res
                if hits_r:
                    break
            if hits_r:
                r_sleeve_outer = min(hits_r)
                clear_r = max(min_r, r_sleeve_outer - clearance)
                if r0 > clear_r:
                    shift = (clear_r - r0) * geom_w
                    if shift < -1e-6:
                        rad_dir = (u_np * a_rel + v_np * b_rel) / r0
                        vertex.co = arm_to_glove @ Vector(glove_coords[index] + rad_dir * shift)
                        modified = True

        w_blend = _smooth_weight(t_w, t_w_full, t_w_fade)
        if w_blend > 1e-4:
            if anchor is not None:
                a_key = id(anchor)
                tw = island_tw_cache.get(a_key)
                if tw is None:
                    tw = _sample_sleeve_weights(sleeve_bvh, sleeve_tri_meta, anchor[1], side, weight_cache)
                    island_tw_cache[a_key] = tw
            elif center_hit_info is not None:
                tw = _sample_sleeve_weights(
                    sleeve_bvh,
                    sleeve_tri_meta,
                    center_hit_info[1],
                    side,
                    weight_cache,
                    hit_tri=center_hit_info[2],
                    hit_loc=center_hit_info[1],
                )
            else:
                v_pt = Vector(
                    (float(glove_coords[index, 0]), float(glove_coords[index, 1]), float(glove_coords[index, 2]))
                )
                tw = _sample_sleeve_weights(sleeve_bvh, sleeve_tri_meta, v_pt, side, weight_cache)
            if tw:
                old_weights = {
                    glove.vertex_groups[group.group].name: float(group.weight)
                    for group in vertex.groups
                    if group.weight > 1e-5
                }
                new_weights = gloves_mod.blend_cuff_weights(old_weights, tw, w_blend, side)
                for name in old_weights:
                    if name not in new_weights:
                        group = glove.vertex_groups.get(name)
                        if group is not None:
                            group.remove([index])
                for name, value in new_weights.items():
                    group_for(name).add([index], value, "REPLACE")
                modified = True
    return modified


def _fit_glove_cuffs(armature: bpy.types.Object, glove: bpy.types.Object) -> dict:
    """Align custom gloves with every CS2 agent body without ever distorting Valve's glove sculpts.

    1. Bare-armed, wetsuit, and watch/bracelet agents:
       - The glove mesh vertices and native `arm_lower_*_TWIST1` bone weights stay
         100% UNMODIFIED (zero crushed buckles, zero bloated cuffs, zero twist shear).
       - Watches, bracelets, and visible forearm skin outside the glove collar stay
         100% UNMODIFIED.
       - ONLY hidden bare-arm stub vertices strictly inside the glove cavity are
         gently contained via a 100%-reversible `CS2Rig_Glove_Tuck` shape key computed
         from exact 3D `BVHTree` raycasts against the unmodified glove surface.
    2. Sleeved agents (tactical jackets, rolled cuffs, tight dress shirts):
       - The sleeve mesh stays 100% UNMODIFIED (0 vertex edits, 0 shape keys).
       - The visible glove emerging past the sleeve opening stays 100% UNMODIFIED.
       - ONLY hidden sub-sleeve proximal glove vertices are kept safely inside the
         sleeve's true 3D outer surface (inward `BVHTree` raycast) and bound via
         exact barycentric sleeve-triangle weight transfer so cuffs never poke out
         at any wrist bend or twist angle.
    """
    if importer.is_viewmodel_arms(armature) or glove.type != "MESH":
        return {}
    default = _default_gloves(armature)
    body_meshes = _body_arm_vertices(armature, glove, default)
    if sum(len(pts) for pts, _obj in body_meshes) < 8:
        return {}
    glove_to_arm = armature.matrix_world.inverted() @ glove.matrix_world
    arm_to_glove = glove.matrix_world.inverted() @ armature.matrix_world
    mesh = glove.data
    glove_coords = _mesh_coords_in_space(mesh, glove_to_arm)
    if len(glove_coords) < 20:
        return {}

    glove_islands = _mesh_islands(mesh)
    body_meta = [
        (
            pts,
            obj,
            _mesh_islands(obj.data),
            _vertex_bare_arm_mask(obj),
            _vertex_material_sets(obj),
        )
        for pts, obj in body_meshes
    ]
    result = {}
    tuck_targets = []
    mesh_modified = False

    for side in ("L", "R"):
        frame = _arm_frame(armature, side)
        if frame is None:
            continue
        elbow, axis, length, u, v = frame
        elbow_np = np.asarray(elbow, dtype=np.float64)
        axis_np = np.asarray(axis, dtype=np.float64)
        u_np = np.asarray(u, dtype=np.float64)
        v_np = np.asarray(v, dtype=np.float64)
        sign = 1.0 if side == "L" else -1.0

        rel_g = glove_coords - elbow_np
        proj_g = rel_g @ axis_np
        t_g = proj_g / length
        radial_g = rel_g - proj_g[:, None] * axis_np[None, :]
        a_g = radial_g @ u_np
        b_g = radial_g @ v_np
        r_g = np.hypot(a_g, b_g)
        g_mask = (glove_coords[:, 0] * sign >= 0.05) & (t_g >= 0.70) & (t_g <= 1.25) & (r_g <= 0.12)
        g_indices = np.flatnonzero(g_mask)
        if len(g_indices) < 20:
            continue
        t_rim = float(np.min(t_g[g_indices]))
        side_glove_islands = [isl for isl in glove_islands if (glove_coords[isl, 0] * sign >= 0.05).any()]

        # Pass 1: classify arm-weighted body islands on this side into bare_arm / accessory / sleeve.
        has_sleeve = False
        bare_arm_entries = []  # (obj, bare_indices, pts_arm, t_vals, a_vals, b_vals)
        bare_arm_mats: set[str] = set()
        accessory_candidates = []
        arm_points = []
        sleeve_points = []
        sleeve_masks: dict[bpy.types.Object, tuple[np.ndarray, np.ndarray]] = {}

        def mark_sleeve_verts(s_obj: bpy.types.Object, pts_arr: np.ndarray, idx_arr: np.ndarray) -> None:
            entry = sleeve_masks.get(s_obj)
            if entry is None:
                entry = (pts_arr, np.zeros(len(pts_arr), dtype=bool))
                sleeve_masks[s_obj] = entry
            entry[1][idx_arr] = True

        for pts, obj, islands, bare_mat_mask, v_mats in body_meta:
            rel_all = pts - elbow_np
            proj_all = rel_all @ axis_np
            t_all = proj_all / length
            rad_all = rel_all - proj_all[:, None] * axis_np[None, :]
            a_all = rad_all @ u_np
            b_all = rad_all @ v_np
            r_all = np.hypot(a_all, b_all)

            for isl in islands:
                side_mask = pts[isl, 0] * sign >= 0.05
                if not side_mask.any():
                    continue
                sidx = isl[side_mask]
                wrist_zone = (t_all[sidx] >= 0.70) & (t_all[sidx] <= 1.25) & (r_all[sidx] <= 0.10)
                if not wrist_zone.any():
                    continue
                widx = sidx[wrist_zone]
                arm_ok = _arm_weighted_mask(obj, side, widx)
                if not arm_ok.any():
                    continue
                arm_widx = widx[arm_ok]
                if len(arm_widx) < max(3, len(widx) // 2):
                    continue

                prox_mask = _arm_weighted_mask(obj, side, sidx)
                t_arm_isl = t_all[sidx[prox_mask]] if prox_mask.any() else t_all[arm_widx]
                t_min_isl = float(np.min(t_arm_isl))
                t_max_isl = float(np.max(t_arm_isl))
                tube_near = (r_all[sidx] <= 0.10) & (t_all[sidx] >= -0.5) & (t_all[sidx] <= 1.25)
                if tube_near.any():
                    t_min_isl = min(t_min_isl, float(np.min(t_all[sidx[tube_near]])))

                rim_band = (t_all[arm_widx] >= 0.80) & (t_all[arm_widx] <= 1.00)
                wrist_radii = r_all[arm_widx[rim_band]] if rim_band.any() else r_all[arm_widx]
                is_bare_mat = bool(np.any(bare_mat_mask[arm_widx]))
                isl_mats = {m for vi in arm_widx for m in v_mats[int(vi)]}
                kind = gloves_mod.classify_wrist_island(
                    t_min_isl,
                    t_max_isl,
                    wrist_radii,
                    is_bare_arm_mat=is_bare_mat,
                )
                if kind == "sleeve":
                    has_sleeve = True
                    # Include slightly broader axial band [0.65, 1.25] for complete sleeve triangles in BVH.
                    bvh_zone = (t_all[sidx] >= 0.65) & (t_all[sidx] <= 1.25) & (r_all[sidx] <= 0.11)
                    bvh_idx = sidx[bvh_zone]
                    bvh_arm_ok = _arm_weighted_mask(obj, side, bvh_idx)
                    mark_sleeve_verts(obj, pts, bvh_idx[bvh_arm_ok])
                    for idx, tv, av, bv in zip(arm_widx, t_all[arm_widx], a_all[arm_widx], b_all[arm_widx]):
                        sleeve_points.append((float(tv), float(av), float(bv), _vertex_weights(obj, int(idx))))
                elif kind == "accessory":
                    accessory_candidates.append(
                        (
                            t_min_isl,
                            t_max_isl,
                            wrist_radii,
                            isl_mats,
                            obj,
                            pts,
                            arm_widx,
                            pts[arm_widx],
                            t_all[arm_widx],
                            a_all[arm_widx],
                            b_all[arm_widx],
                        )
                    )
                else:
                    bare_arm_mats.update(isl_mats)
                    bare_arm_entries.append(
                        (obj, arm_widx, pts[arm_widx], t_all[arm_widx], a_all[arm_widx], b_all[arm_widx])
                    )
                    for idx, tv, av, bv in zip(arm_widx, t_all[arm_widx], a_all[arm_widx], b_all[arm_widx]):
                        arm_points.append((float(tv), float(av), float(bv)))

        # Pass 2: separate disconnected interior wrist-cap/hem rings from watches/bracelets,
        # and include separate tight dress-shirt cuff rings (Number K / Getaway Sally) in sleeve BVH.
        for (
            t_min_isl,
            t_max_isl,
            wrist_radii,
            isl_mats,
            obj,
            pts_full,
            arm_widx,
            pts_w,
            t_w,
            a_w,
            b_w,
        ) in accessory_candidates:
            if has_sleeve and t_max_isl >= 1.02 and len(wrist_radii) > 0 and float(np.median(wrist_radii)) >= 0.032:
                mark_sleeve_verts(obj, pts_full, arm_widx)
                for idx, tv, av, bv in zip(arm_widx, t_w, a_w, b_w):
                    sleeve_points.append((float(tv), float(av), float(bv), _vertex_weights(obj, int(idx))))
            elif gloves_mod.is_interior_wrist_cap(
                t_min_isl,
                wrist_radii,
                t_rim,
                shares_forearm_mat=bool(isl_mats & bare_arm_mats),
            ):
                bare_arm_entries.append((obj, arm_widx, pts_w, t_w, a_w, b_w))

        if has_sleeve:
            sleeve_sources = [(s_obj, pts_arr, vmask) for s_obj, (pts_arr, vmask) in sleeve_masks.items()]
            sleeve_bvh, sleeve_tri_meta = _build_surface_bvh(sleeve_sources)
            if _fit_sleeved_cuff(
                glove,
                mesh,
                glove_coords,
                arm_to_glove,
                elbow_np,
                axis_np,
                length,
                u_np,
                v_np,
                g_indices,
                t_g,
                a_g,
                b_g,
                t_rim,
                sleeve_points,
                sleeve_bvh,
                sleeve_tri_meta,
                side_glove_islands,
                side,
            ):
                mesh_modified = True
            result[side] = "sleeve_bvh"
            continue

        if not bare_arm_entries or len(arm_points) < 6:
            continue

        # Bare-armed / wetsuit / watch agent: keep the glove mesh 100% unmodified (zero vertex edits,
        # zero weight overwrites) and build an exact 3D BVH of the unmodified glove surface to contain
        # ONLY hidden interior bare-arm stub vertices strictly inside the glove cavity.
        arm_arr = np.asarray(arm_points, dtype=np.float64)
        rim_band_pts = arm_arr[(arm_arr[:, 0] >= t_rim - 0.04) & (arm_arr[:, 0] <= t_rim + 0.05)]
        if len(rim_band_pts) < 4:
            rim_band_pts = arm_arr
        filtered = gloves_mod.filter_bare_wrist_points(rim_band_pts)
        if filtered is not None:
            center = filtered[1]
        else:
            center = (
                0.5 * (float(np.min(rim_band_pts[:, 1])) + float(np.max(rim_band_pts[:, 1]))),
                0.5 * (float(np.min(rim_band_pts[:, 2])) + float(np.max(rim_band_pts[:, 2]))),
            )

        glove_bvh_mask = (glove_coords[:, 0] * sign >= 0.05) & (t_g >= 0.65) & (t_g <= 1.35) & (r_g <= 0.13)
        glove_bvh, _ = _build_surface_bvh([(glove, glove_coords, glove_bvh_mask)])
        gt_side = t_g[g_indices]
        ga_side = a_g[g_indices]
        gb_side = b_g[g_indices]
        for obj, bare_idx, bare_pts, bt, ba, bb in bare_arm_entries:
            tuck_targets.append(
                (
                    obj,
                    bare_idx,
                    bare_pts,
                    bt,
                    ba,
                    bb,
                    elbow_np,
                    axis_np,
                    length,
                    u_np,
                    v_np,
                    gt_side,
                    ga_side,
                    gb_side,
                    glove_bvh,
                    center,
                )
            )
        result[side] = "bare_bvh"

    if mesh_modified:
        mesh.update()
    tucked = _apply_glove_tuck(armature, tuck_targets)
    if tucked:
        result["tucked_verts"] = tucked
    return result


def _hand_files(session: Session, kit: skins_mod.PaintKit, left: bool, wear: float, seed: int) -> tuple[dict, Path]:
    wear = round(wear, 3)
    key = f"glove|{kit.name}|{'left' if left else 'right'}|{wear:.3f}|{seed}|{TEXTURE_SIZE}|{gloves_mod.VERSION}|{composite.VERSION}"
    out_dir = session.cache.finish_dir(key)
    files = {"colour": out_dir / "colour.png", "surface": out_dir / "surface.png", "normal": out_dir / "normal.png"}
    return files, out_dir / "sheen.png"  # the sheen is only written for a finish with cloth on it


HANDS = (True, False)  # left, right


def _compose_and_save(
    session: Session,
    kit: skins_mod.PaintKit,
    wear: float,
    seed: int,
    work: dict[bool, tuple[dict, dict]],
    should_stop=lambda: False,
) -> None:
    """Compose each hand's finish and save its images. Needs no Blender.

    The hands are composed one after the other: each one needs several GB of
    memory at full size, and composing both at once roughly doubled the peak.
    A hand's images are saved while the next hand is composed.
    """
    wear = round(wear, 3)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="cs2rig-glove-save") as saver:
        saving = []
        for left in list(work):
            if should_stop():
                break
            values, textures = work.pop(left)
            result = gloves_mod.compose(values, textures, TEXTURE_SIZE, wear)
            if should_stop():
                break
            saving.append(saver.submit(_save_hand, _hand_files(session, kit, left, wear, seed), result))
            del result
        for job in saving:
            job.result()  # raises a failed save here


def _save_hand(paths: tuple[dict, Path], result: dict) -> None:
    files, sheen = paths
    files["colour"].parent.mkdir(parents=True, exist_ok=True)
    png.write(files["colour"], result["colour"])
    # Occlusion, roughness and metalness packed the way the glTF importer wires them.
    png.write(files["surface"], np.stack((result["occlusion"], result["roughness"], result["metalness"]), axis=-1))
    if result["cloth"].max() > 0.0:
        # Sheen colour (linear) with the cloth mask in alpha.
        png.write(sheen, np.concatenate((result["sheen"], result["cloth"][..., None]), axis=-1))
    # Written last: a hand counts as made once all three of its files are there.
    png.write(files["normal"], result["normal"])


class GloveJob:
    """Gets a glove finish ready, with the slow parts on a worker thread.

    Converting the game's files, composing both hands and saving their images
    happen off the main thread, so Blender stays usable. The two short steps
    that need Blender, reading the game's textures and putting the gloves on,
    run in `step`, which the main thread calls until it returns True.
    """

    def __init__(self, session: Session, armature: bpy.types.Object, kit: skins_mod.PaintKit, wear: float = 0.0, seed: int = 0):
        if not gloves_mod.is_glove_kit(kit):
            raise SetupError(f"{kit.label} is not a glove finish.")
        if _default_gloves(armature) is None and not _glove_meshes(armature):
            raise RuntimeError("This agent has no gloves mesh to replace.")
        self.session, self.kit, self.seed = session, kit, seed
        self.wear = min(max(wear, kit.wear_min), kit.wear_max)
        self.armature_name = armature.name  # files from 0.2.x have no instance id
        self.instance = importer.instance_id(armature)
        self.stage = "Converting the game's files"
        self.cancelled = False
        self._tracker = proc.Tracker()
        self._out_dirs: list[Path] = []  # hand finishes this job is making
        self._phase = "prepare"
        self._error: BaseException | None = None
        self._glb: Path | None = None
        self._paths: dict[bool, tuple[dict, dict]] = {}  # hand -> (values, {texture name: (file, raw)})
        self._work: dict[bool, tuple[dict, dict]] = {}  # hand -> (values, {texture name: pixels})
        self._run(self._prepare)

    def _run(self, work) -> None:
        def guarded():
            try:
                with proc.tracked(self._tracker):
                    work()
            except BaseException as exc:  # raised again on the main thread
                self._error = exc
        self._thread = threading.Thread(target=guarded, name="cs2rig-gloves", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        """Stop now: kill the converter and drop any hand finish that was being made."""
        self.cancelled = True
        self._tracker.cancel()
        for folder in list(self._out_dirs):
            shutil.rmtree(folder, ignore_errors=True)

    def armature(self) -> bpy.types.Object | None:
        """The agent this job is for, by its stamped id so a rename does not lose it."""
        if self.instance:
            found = importer.find_instance(self.instance)
            if found is not None:
                return found
        return bpy.data.objects.get(self.armature_name)

    @property
    def busy(self) -> bool:
        return self._thread.is_alive()

    @property
    def active(self) -> bool:
        return not self.cancelled and self._phase != "done"

    def wait(self) -> None:
        self._thread.join()

    def _prepare(self) -> None:
        self._glb = _export_model(self.session, self.kit)
        wear = round(self.wear, 3)
        values_by_hand: dict[bool, dict] = {}
        pending: dict[tuple[str, bool], None] = {}
        for left in HANDS:
            if self.cancelled:
                return
            files, _sheen = _hand_files(self.session, self.kit, left, wear, self.seed)
            if all(path.is_file() for path in files.values()):
                continue
            self._out_dirs.append(files["colour"].parent)
            values = self.session.glove_values(self.kit, left, self.seed, wear)
            values_by_hand[left] = values
            raw_names = gloves_mod.raw_texture_names(values)
            for name in gloves_mod.texture_names(values):
                pending[(values[name], name in raw_names)] = None  # each texture converted once for both hands
        exported: dict[tuple[str, bool], Path] = {}
        if pending:
            decoded_paths = [path for path, raw in pending if not raw]
            raw_paths = [path for path, raw in pending if raw]
            if decoded_paths and not self.cancelled:
                for path, out_path in self.session.textures_batch(decoded_paths, raw=False).items():
                    exported[(path, False)] = out_path
            if raw_paths and not self.cancelled:
                for path, out_path in self.session.textures_batch(raw_paths, raw=True).items():
                    exported[(path, True)] = out_path
        if self.cancelled:
            return
        for left, values in values_by_hand.items():
            raw_names = gloves_mod.raw_texture_names(values)
            self._paths[left] = (values, {name: (exported[(values[name], name in raw_names)], name in raw_names) for name in gloves_mod.texture_names(values)})

    def _read_textures(self) -> None:
        loaded: dict = {}  # each file read once, shared by both hands
        for left, (values, paths) in self._paths.items():
            for key in paths.values():
                if key not in loaded:
                    loaded[key] = paint._pixels(key[0])
            self._work[left] = (values, {name: loaded[key] for name, key in paths.items()})
        self._paths = {}

    def _compose(self) -> None:
        try:
            _compose_and_save(self.session, self.kit, self.wear, self.seed, self._work, should_stop=lambda: self.cancelled)
        finally:
            self._work = {}
            if self.cancelled:
                for folder in list(self._out_dirs):
                    shutil.rmtree(folder, ignore_errors=True)

    def step(self, context: bpy.types.Context) -> bool:
        """Move the job on from the main thread. True once the gloves are on."""
        if self.busy:
            return False
        if self.cancelled:
            return True
        if self._error is not None:
            raise self._error
        if self._phase == "prepare":
            self._read_textures()
            self._phase, self.stage = "compose", "Composing the finish"
            self._run(self._compose)
            return False
        armature = self.armature()
        if armature is None or armature.type != "ARMATURE":
            raise RuntimeError("The agent was removed before its gloves were ready.")
        _put_on(context, self.session, armature, self.kit, self._glb, self.wear, self.seed)
        self._phase = "done"
        return True


def _set_anisotropy(material: bpy.types.Material, spec: gloves_mod.Sheen, uv_map: str = "UVMap") -> None:
    """Wire anisotropic gloss and its UV tangent on any glove finish that asks for it."""
    if spec.anisotropy <= 0.01:
        return
    tree = material.node_tree
    shader = paint._principled(material)
    if shader is None or tree is None or "Anisotropic" not in shader.inputs:
        return
    shader.inputs["Anisotropic"].default_value = float(spec.anisotropy)
    tangent = tree.nodes.new("ShaderNodeTangent")
    tangent.direction_type = "UV_MAP"
    tangent.uv_map = uv_map
    tangent.location = (shader.location.x - 300, shader.location.y - 350)
    tree.links.new(tangent.outputs["Tangent"], shader.inputs["Tangent"])


def _set_sheen(material: bpy.types.Material, path, spec: gloves_mod.Sheen, uv_map: str = "UVMap") -> None:
    """Give the cloth parts of a glove the game's sheen, coat and anisotropy.

    The game's cloth shading swaps the usual specular for a soft sheen where the
    cloth mask is set. Principled BSDF's sheen is the same kind of lobe, so the
    mask drives its weight and turns the usual specular down to match. The same
    mask carries the finish's subtle coat, and its real `F_ANISOTROPIC_GLOSS` /
    layer anisotropy values drive a soft directional highlight on the textile
    without touching leather or rubber.
    """
    tree = material.node_tree
    shader = paint._principled(material)
    if shader is None or tree is None:
        return
    old = tree.nodes.get(SHEEN_NODE)
    if old is not None:
        tree.nodes.remove(old)
    image = bpy.data.images.load(str(path), check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    if image.packed_file is None:
        image.pack()
    node = tree.nodes.new("ShaderNodeTexImage")
    node.name = node.label = SHEEN_NODE
    node.image = image
    node.location = (shader.location.x - 600, shader.location.y - 700)
    colour = paint._image_node(material, "Base Color")
    if colour is not None:
        for link in colour.inputs["Vector"].links:
            tree.links.new(link.from_socket, node.inputs["Vector"])

    def math_node(op: str, x, y=None):
        maths = tree.nodes.new("ShaderNodeMath")
        maths.operation = op
        maths.location = (node.location.x + 300, node.location.y + 150)
        for index, value in enumerate((x, y)):
            if value is None:
                continue
            if isinstance(value, (int, float)):
                maths.inputs[index].default_value = float(value)
            else:
                tree.links.new(value, maths.inputs[index])
        return maths.outputs[0]

    tree.links.new(node.outputs["Color"], shader.inputs["Sheen Tint"])
    effective_weight = spec.weight * SHEEN_BLENDER_SCALE
    weight = node.outputs["Alpha"] if effective_weight >= 0.999 else math_node("MULTIPLY", node.outputs["Alpha"], effective_weight)
    tree.links.new(weight, shader.inputs["Sheen Weight"])
    for link in shader.inputs["Roughness"].links:
        # The game's sheen uses roughness squared, as Blender's sheen roughness does.
        squared = tree.nodes.new("ShaderNodeMath")
        squared.operation = "MULTIPLY"
        squared.location = (node.location.x + 300, node.location.y + 300)
        tree.links.new(link.from_socket, squared.inputs[0])
        tree.links.new(link.from_socket, squared.inputs[1])
        tree.links.new(squared.outputs["Value"], shader.inputs["Sheen Roughness"])
    # (1 - cloth) * level: the usual specular fades out on cloth.
    specular = tree.nodes.new("ShaderNodeMath")
    specular.operation = "MULTIPLY_ADD"
    specular.location = (node.location.x + 300, node.location.y - 150)
    specular.inputs[1].default_value = -shader.inputs["Specular IOR Level"].default_value
    specular.inputs[2].default_value = shader.inputs["Specular IOR Level"].default_value
    tree.links.new(node.outputs["Alpha"], specular.inputs[0])
    tree.links.new(specular.outputs["Value"], shader.inputs["Specular IOR Level"])

    _set_anisotropy(material, spec, uv_map)

    if spec.coat > 0.0005 and "Coat Weight" in shader.inputs:
        coat = math_node("MULTIPLY", node.outputs["Alpha"], spec.coat)
        tree.links.new(coat, shader.inputs["Coat Weight"])
        shader.inputs["Coat Roughness"].default_value = float(spec.coat_roughness)
        tree.links.new(node.outputs["Color"], shader.inputs["Coat Tint"])


def _put_on(context: bpy.types.Context, session: Session, armature: bpy.types.Object, kit: skins_mod.PaintKit, glb: Path, wear: float, seed: int) -> None:
    """Swap the agent's or first-person rig's gloves for the glove model wearing the composed finish."""
    default = _default_gloves(armature)
    if default is None and not _glove_meshes(armature):
        raise RuntimeError("This rig has no gloves mesh to replace.")
    agent_skin = _bare_arm_material(default, armature)
    keep = {agent_skin} if agent_skin is not None else None
    _strip_custom_gloves(armature, keep_materials=keep)
    mesh = _bring_in(context, glb, armature)
    mesh[GLOVE_PROP] = kit.name
    try:
        # Refresh forearm/limb twist constraints to Valve's exact AnimConstraintTiltTwist shares
        # (including on already-saved .blend files) so glove cuffs rotate 1:1 with hand roll.
        rig.ensure_twists(armature)
        if not importer.is_viewmodel_arms(armature):
            clean_stray_forearm_weights(armature)
        hands = {
            slot.material: gloves_mod.is_left(name)
            for slot in mesh.material_slots
            if slot.material is not None and (name := paint._game_material(slot.material)).endswith(("_left.vmat", "_right.vmat"))
        }
        uv_map = mesh.data.uv_layers[0].name if mesh.data.uv_layers else "UVMap"
        for material, left in hands.items():
            files, sheen = _hand_files(session, kit, left, wear, seed)
            paint.set_images(material, files)
            values = session.glove_values(kit, left, seed, round(wear, 3))
            spec = gloves_mod.shader_sheen(values)
            if sheen.is_file():
                _set_sheen(material, sheen, spec, uv_map)
            elif spec.anisotropy > 0.01:
                _set_anisotropy(material, spec, uv_map)
            material.name = f"{material.name}.{kit.name}"
        if importer.is_viewmodel_arms(armature):
            from . import viewmodel

            if viewmodel.has_visible_sleeves(armature):
                # Strip bare-arm faces under visible sleeves so elbows never poke through.
                viewmodel.strip_bare_arm_faces(mesh)
            else:
                # Sleeveless agent: match the glove's bare forearm shell to the agent's skin tone.
                skin_mat = viewmodel.bare_arm_material(armature)
                if skin_mat is not None:
                    for slot in mesh.material_slots:
                        if slot.material is not None and "bare_arm" in paint._game_material(slot.material).lower():
                            slot.material = skin_mat
        else:
            # Third-person fingerless glove models (Hand Wraps, Bloodhound, Hydra,
            # Broken Fang) carry their own bare-arm skin shell; wear the agent's.
            if agent_skin is not None:
                for slot in mesh.material_slots:
                    if slot.material is not None and "bare_arm" in paint._game_material(slot.material).lower():
                        slot.material = agent_skin
            fits = _fit_glove_cuffs(armature, mesh)
            if fits:
                log_mod.logger.debug("fitted glove cuffs: %s", fits)
        for slot in mesh.material_slots:
            if slot.material is not None:
                weather_coat.ensure_outermost(slot.material, getattr(context, "scene", None))
    except Exception:
        _strip_custom_gloves(armature)
        if default is not None:
            _show(default, True)
        raise
    if default is not None:
        _show(default, False)
    _show(mesh, True)
    mesh[WEAR_PROP] = wear
    mesh[SEED_PROP] = seed
    importer._make_active(context, armature)


def apply_gloves(context: bpy.types.Context, session: Session, armature: bpy.types.Object, kit: skins_mod.PaintKit, wear: float = 0.0, seed: int = 0) -> None:
    """Dress the agent's hands in a glove finish, waiting for it to be ready."""
    job = GloveJob(session, armature, kit, wear, seed)
    while not job.step(context):
        job.wait()
