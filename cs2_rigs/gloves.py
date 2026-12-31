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

from . import importer, paint, weather_coat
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
    """Strip stray torso/opposite-side skinning weights from arm-dominant forearm/wrist verts.

    A few Valve agent models (e.g. Trapper Aggressor, Dragomir, Maximus, Blackwolf,
    Crasswater The Forgotten) carry small stray `spine_0`/`pelvis` weights on right
    wrist/forearm vertices that pull the wrist centimetres out of the glove in posed
    rifle clips. This sanitizes only arm-dominant vertices strictly along the mid-to-
    distal forearm (`t in [0.45, 1.05]`, `r <= 0.09 m`) and renormalizes the remaining
    same-side arm/hand weights to 1.0.
    """
    if armature is None or armature.type != "ARMATURE" or importer.is_viewmodel_arms(armature):
        return 0
    arm_inv = armature.matrix_world.inverted()
    cleaned = 0
    for obj in armature.children_recursive:
        if obj.type != "MESH" or obj.data is None:
            continue
        if "thirdperson_body" not in obj.name.lower() or _belongs_to_weapon(obj, armature):
            continue
        if not obj.vertex_groups:
            continue
        pts = _mesh_coords_in_space(obj.data, arm_inv @ obj.matrix_world)
        if len(pts) == 0:
            continue
        verts = obj.data.vertices
        for side in ("L", "R"):
            frame = _arm_frame(armature, side)
            if frame is None:
                continue
            elbow, axis, length, _u, _v = frame
            e_np = np.asarray(elbow, dtype=np.float64)
            ax_np = np.asarray(axis, dtype=np.float64)
            sign = 1.0 if side == "L" else -1.0
            rel = pts - e_np
            proj = rel @ ax_np
            t = proj / length
            r = np.linalg.norm(rel - proj[:, None] * ax_np[None, :], axis=1)
            cand = np.flatnonzero((pts[:, 0] * sign >= 0.05) & (t >= 0.45) & (t <= 1.05) & (r <= 0.09))
            if len(cand) == 0:
                continue
            allowed = {
                vg.index
                for vg in obj.vertex_groups
                if gloves_mod.is_arm_hand_bone(vg.name, side) or f"arm_upper_{side}" in vg.name
            }
            if not allowed:
                continue
            for raw_idx in cand:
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
                    obj.vertex_groups[gi].remove([vi])
                for gi, w in arm_weights:
                    obj.vertex_groups[gi].add([vi], w / arm_w, "REPLACE")
                cleaned += 1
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


def _wrist_target_weights(arm_points, t_rim: float, t_arm_end: float, side: str) -> dict[str, float]:
    """Average the bare forearm's arm/hand bone weights at the cuff rim slice, strictly rejecting non-arm bones."""
    near = [point for point in arm_points if (t_rim - 0.025) <= point[0] <= (t_rim + 0.025)]
    if len(near) < 3:
        near = [point for point in arm_points if point[0] >= max(t_arm_end - 0.04, t_rim - 0.035)]
    sums: dict[str, float] = {}
    total = 0.0
    for t, _a, _b, weights in near:
        factor = math.exp(-(((t - t_rim) / 0.025) ** 2))
        if factor < 1e-6:
            continue
        safe = gloves_mod.filter_cuff_weights(weights, side)
        if not safe:
            continue
        total += factor
        for name, value in safe.items():
            sums[name] = sums.get(name, 0.0) + value * factor
    if total <= 0.0:
        return {}
    return gloves_mod.filter_cuff_weights({name: val / total for name, val in sums.items()}, side)


def _apply_glove_tuck(
    armature: bpy.types.Object,
    tuck_targets: list[
        tuple[
            bpy.types.Object,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            np.ndarray,
            tuple[float, float],
        ]
    ],
) -> int:
    """Create a 100%-reversible `CS2Rig_Glove_Tuck` shape key ONLY where hidden bare-arm skin would poke through.

    Never runs on sleeved agents, never touches watches/bracelets/accessories,
    and never deforms visible forearm skin outside the glove collar.
    """
    _remove_glove_tuck(armature)
    if not tuck_targets:
        return 0
    arm_inv = armature.matrix_world.inverted()
    edits_by_obj: dict[bpy.types.Object, dict[int, Vector]] = {}

    for obj, v_indices, pts_arm, bt, bu, bv, u_np, v_np, gt, gu, gv, center in tuck_targets:
        shifts = gloves_mod.interior_tuck_shifts(bt, bu, bv, gt, gu, gv, center=center)
        moved = np.flatnonzero(shifts < -1e-6)
        if len(moved) == 0:
            continue
        arm_to_obj = (arm_inv @ obj.matrix_world).inverted()
        obj_edits = edits_by_obj.setdefault(obj, {})
        u0, v0 = center
        for pos in moved:
            a_rel = float(bu[pos]) - u0
            b_rel = float(bv[pos]) - v0
            r0 = math.hypot(a_rel, b_rel)
            if r0 <= 1e-6:
                continue
            rad_dir = (u_np * a_rel + v_np * b_rel) / r0
            new_arm = Vector(pts_arm[pos] + rad_dir * float(shifts[pos]))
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


def _mesh_edges(mesh: bpy.types.Mesh) -> np.ndarray:
    """All mesh edges as an `(E, 2)` int32 vertex-index array."""
    edge_count = len(mesh.edges)
    if edge_count == 0:
        return np.empty((0, 2), dtype=np.int32)
    ev = np.empty(edge_count * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", ev)
    return ev.reshape(edge_count, 2)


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


def _rigid_island_t_map(
    glove: bpy.types.Object,
    islands: list[np.ndarray],
    t_g: np.ndarray,
) -> dict[int, float]:
    """Map vertices of small uniform-weight hardware islands (D-rings, buckles) to one shared `t`.

    Prevents per-vertex weight harmonization from splitting rigid cuff hardware
    across different bones and tearing triangles during wrist bends.
    """
    rigid_t: dict[int, float] = {}
    verts = glove.data.vertices
    for isl in islands:
        if len(isl) == 0 or len(isl) > 24:
            continue
        bone_vals: dict[int, list[float]] = {}
        for raw_idx in isl:
            for g in verts[int(raw_idx)].groups:
                if g.weight > 1e-4:
                    bone_vals.setdefault(g.group, []).append(float(g.weight))
        if not bone_vals:
            continue
        n_isl = len(isl)
        spread = 0.0
        for vals in bone_vals.values():
            lo = 0.0 if len(vals) < n_isl else min(vals)
            hi = max(vals)
            spread = max(spread, hi - lo)
        if spread < 0.08:
            med_t = float(np.median(t_g[isl]))
            for raw_idx in isl:
                rigid_t[int(raw_idx)] = med_t
    return rigid_t


def _fit_sleeved_cuff(
    glove: bpy.types.Object,
    mesh: bpy.types.Mesh,
    glove_coords: np.ndarray,
    arm_to_glove,
    u_np: np.ndarray,
    v_np: np.ndarray,
    g_indices: np.ndarray,
    t_g: np.ndarray,
    a_g: np.ndarray,
    b_g: np.ndarray,
    t_rim: float,
    sleeve_points: list[tuple[float, float, float, dict[str, float]]],
    side: str,
    rigid_t: dict[int, float] | None = None,
) -> bool:
    """Keep a custom glove's hidden proximal cuff tucked inside an overlapping sleeve during wrist bends.

    Never modifies the agent's sleeve mesh at all: only gently nudges the
    proximal forearm cuff (`t < 0.99`) inside the sleeve's contour and harmonizes
    its bone weights proximal to the wrist (`t < 1.00`) so sharp wrist bends
    cannot push the cuff out through the fabric while the hand emerging from the
    sleeve stays 100% full-volume and natural.
    """
    outer_pts = [p for p in sleeve_points if math.hypot(p[1], p[2]) >= 0.022]
    if len(outer_pts) < 6:
        return False
    t_vals = np.fromiter((p[0] for p in outer_pts), dtype=np.float64, count=len(outer_pts))
    t_sleeve_end = float(np.percentile(t_vals, 95))
    if t_sleeve_end <= t_rim + 0.015:
        return False

    band_pts = [p for p in outer_pts if (t_rim - 0.03) <= p[0] <= (t_sleeve_end + 0.02)]
    if len(band_pts) < 6:
        band_pts = outer_pts

    cu = float(np.median([p[1] for p in band_pts]))
    cv = float(np.median([p[2] for p in band_pts]))
    n_bins = 16
    bin_r: list[list[float]] = [[] for _ in range(n_bins)]
    all_r: list[float] = []
    for _t, a, b, _w in band_pts:
        ar, br = a - cu, b - cv
        r = math.hypot(ar, br)
        if r < 0.020:
            continue
        all_r.append(r)
        ang = math.atan2(br, ar)
        b_idx = int(((ang + math.pi) / (2.0 * math.pi)) * n_bins) % n_bins
        bin_r[b_idx].append(r)
    if not all_r:
        return False
    fallback_r = float(np.percentile(all_r, 25))
    sector_clear = []
    for vals in bin_r:
        p25 = float(np.percentile(vals, 25)) if vals else fallback_r
        sector_clear.append(max(0.020, min(p25 - 0.004, p25 * 0.90)))

    t_geom_full, t_geom_fade, t_w_full, t_w_fade = gloves_mod.sleeved_cuff_bounds(t_sleeve_end)
    groups: dict[str, bpy.types.VertexGroup] = {}
    rigid = rigid_t or {}

    def group_for(name: str) -> bpy.types.VertexGroup:
        group = groups.get(name)
        if group is None:
            group = glove.vertex_groups.get(name) or glove.vertex_groups.new(name=name)
            groups[name] = group
        return group

    # Precompute target sleeve weights along fine t buckets for fast lockstep weight matching.
    w_cache: dict[int, dict[str, float]] = {}

    def target_weights_at(tv: float) -> dict[str, float]:
        key = int(round(tv * 40.0))
        cached = w_cache.get(key)
        if cached is None:
            cached = _wrist_target_weights(band_pts, min(tv, t_sleeve_end), t_sleeve_end, side)
            w_cache[key] = cached
        return cached

    modified = False
    for raw_index in g_indices:
        index = int(raw_index)
        t = float(t_g[index])
        t_w = rigid.get(index, t)
        if t > t_geom_fade and t_w > t_w_fade:
            continue
        vertex = mesh.vertices[index]
        geom_w = _smooth_weight(t, t_geom_full, t_geom_fade)
        if geom_w > 1e-4:
            a_rel = float(a_g[index]) - cu
            b_rel = float(b_g[index]) - cv
            r0 = math.hypot(a_rel, b_rel)
            if r0 >= gloves_mod.CUFF_INNER_MIN_RADIUS:
                b_idx = int(((math.atan2(b_rel, a_rel) + math.pi) / (2.0 * math.pi)) * n_bins) % n_bins
                clear_r = sector_clear[b_idx]
                if r0 > clear_r:
                    r_new = r0 + (clear_r - r0) * geom_w
                    shift = r_new - r0
                    if shift < -1e-6:
                        rad_dir = (u_np * a_rel + v_np * b_rel) / r0
                        vertex.co = arm_to_glove @ Vector(glove_coords[index] + rad_dir * shift)
                        modified = True

        w_blend = _smooth_weight(t_w, t_w_full, t_w_fade)
        if w_blend > 1e-4:
            tw = target_weights_at(t_w)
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
    """Fit glove cuffs onto sleeved, thick muscular bare, and slim bare/wetsuit wrists.

    1. Strict arm/hand bone filtering: ONLY body vertices with >= 0.50 combined
       weight on that side's lower-arm/hand/finger bones are ever sampled.
    2. Connected-island classification: separates continuous bare-arm/wetsuit
       tubes (plus interior wrist-cap hem rings strictly inside the glove sharing
       the forearm material) from jacket/shirt sleeves and localized watch or
       bracelet rings. Sleeved meshes are NEVER modified or tucked; watches and
       bracelets are never sampled, deformed, or tucked, and cuffs overlapping a
       watch/bracelet are not shrunk into it.
    3. Edge-plane slicing at `t = t_rim`: intersects straddling forearm edges to
       recover exact 360-degree cross-sections and interpolated wrist bone
       weights even on ultra-low-poly forearm meshes.
    4. Bidirectional capped cuff fit & rigid-hardware-safe weight harmonization:
       tapers oversized bell collars smoothly inward onto slim wrists without
       inverting inner walls, expands smoothly (capped at 1.18x) over thick
       muscular wrists, and keeps rigid D-ring/buckle islands at uniform weights.
    5. Strictly-interior adaptive containment tuck (`CS2Rig_Glove_Tuck`): only
       nudges bare-arm/wetsuit-cap vertices strictly inside the glove lip against
       the post-fit glove wall, leaving 100% of visible forearm skin untouched.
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
            _mesh_edges(obj.data),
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
        rigid_t = _rigid_island_t_map(glove, side_glove_islands, t_g)

        # Pass 1: classify arm-weighted body islands on this side into bare_arm / accessory / sleeve.
        has_sleeve = False
        accessory_overlaps_cuff = False
        bare_arm_entries = []  # (obj, bare_indices, pts_arm, t_vals, a_vals, b_vals)
        bare_slice_sources = []  # (obj, sidx, edges, t_all, a_all, b_all, r_all)
        bare_arm_mats: set[str] = set()
        accessory_candidates = []
        arm_points = []
        sleeve_points = []

        for pts, obj, islands, bare_mat_mask, edges, v_mats in body_meta:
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
                # Require at least half of wrist-zone vertices on this island to be arm-weighted
                # (prevents non-arm torso/hip islands that brush the wrist from ever entering).
                if len(arm_widx) < max(3, len(widx) // 2):
                    continue

                # Compute proximal extent of this island on this side's arm (including arm_upper/lower).
                prox_mask = _arm_weighted_mask(obj, side, sidx)
                if prox_mask.any():
                    t_arm_isl = t_all[sidx[prox_mask]]
                else:
                    t_arm_isl = t_all[arm_widx]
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
                    bare_slice_sources.append((obj, sidx, edges, t_all, a_all, b_all, r_all))
                    for idx, tv, av, bv in zip(arm_widx, t_all[arm_widx], a_all[arm_widx], b_all[arm_widx]):
                        arm_points.append((float(tv), float(av), float(bv), _vertex_weights(obj, int(idx))))

        # Pass 2: separate disconnected interior wrist-cap/hem rings from true watches/bracelets.
        for (
            t_min_isl,
            t_max_isl,
            wrist_radii,
            isl_mats,
            obj,
            arm_widx,
            pts_w,
            t_w,
            a_w,
            b_w,
        ) in accessory_candidates:
            if gloves_mod.is_interior_wrist_cap(
                t_min_isl,
                wrist_radii,
                t_rim,
                shares_forearm_mat=bool(isl_mats & bare_arm_mats),
            ):
                bare_arm_entries.append((obj, arm_widx, pts_w, t_w, a_w, b_w))
            elif gloves_mod.accessory_overlaps_cuff_rim(t_min_isl, t_max_isl, t_rim):
                accessory_overlaps_cuff = True

        if has_sleeve:
            # Sleeved agent: NEVER deform/tuck the sleeve; only keep the glove's hidden proximal
            # cuff tucked inside the sleeve contour with matching arm/hand weights.
            if _fit_sleeved_cuff(
                glove,
                mesh,
                glove_coords,
                arm_to_glove,
                u_np,
                v_np,
                g_indices,
                t_g,
                a_g,
                b_g,
                t_rim,
                sleeve_points,
                side,
                rigid_t=rigid_t,
            ):
                mesh_modified = True
            continue
        if len(arm_points) < 6:
            continue

        t_arm_end = max(item[0] for item in arm_points)

        # Edge-plane slicing at t = t_rim (and t_rim + 0.015 when inside arm): guarantees a complete
        # 360-degree cross-section and exact interpolated wrist weights even on sparse low-poly arms.
        rim_slice_points: list[tuple[float, float, float, dict[str, float]]] = []
        collar_slice_points: list[tuple[float, float, float, dict[str, float]]] = []
        slice_planes = [t_rim]
        if t_arm_end >= t_rim + 0.015:
            slice_planes.append(min(t_arm_end - 0.002, t_rim + 0.015))
        for obj, sidx, edges, t_all, a_all, b_all, r_all in bare_slice_sources:
            if len(edges) == 0:
                continue
            cand_forearm = sidx[(r_all[sidx] <= 0.10) & (t_all[sidx] >= 0.20) & (t_all[sidx] <= 1.25)]
            if len(cand_forearm) < 4:
                continue
            arm_ok_f = _arm_weighted_mask(obj, side, cand_forearm)
            arm_forearm = cand_forearm[arm_ok_f]
            if len(arm_forearm) < 4:
                continue
            valid_mask = np.zeros(len(t_all), dtype=bool)
            valid_mask[arm_forearm] = True
            w_vert_cache: dict[int, dict[str, float]] = {}

            def cached_weights(vi: int) -> dict[str, float]:
                w = w_vert_cache.get(vi)
                if w is None:
                    w = _vertex_weights(obj, vi)
                    w_vert_cache[vi] = w
                return w

            for plane_idx, tp in enumerate(slice_planes):
                hits = gloves_mod.slice_arm_edges_at_t(edges, t_all, a_all, b_all, tp, valid_mask)
                dest = rim_slice_points if plane_idx == 0 else collar_slice_points
                for i0, i1, alpha, ua, va in hits:
                    w0 = cached_weights(i0)
                    w1 = cached_weights(i1)
                    w_interp = {
                        k: w0.get(k, 0.0) * (1.0 - alpha) + w1.get(k, 0.0) * alpha
                        for k in set(w0) | set(w1)
                    }
                    dest.append((tp, ua, va, w_interp))

        wrist_slice = rim_slice_points + collar_slice_points
        filtered = (
            gloves_mod.filter_bare_wrist_points([(t, a, b) for t, a, b, _w in wrist_slice])
            if len(wrist_slice) >= 4
            else None
        )
        if filtered is None and len(rim_slice_points) >= 4:
            wrist_slice = rim_slice_points
            filtered = gloves_mod.filter_bare_wrist_points([(t, a, b) for t, a, b, _w in wrist_slice])
        if filtered is None:
            rim_lo = t_rim - 0.025
            rim_hi = min(t_arm_end, t_rim + 0.025)
            wrist_slice = [item for item in arm_points if rim_lo <= item[0] <= rim_hi]
            filtered = gloves_mod.filter_bare_wrist_points([(t, a, b) for t, a, b, _w in wrist_slice])
        if filtered is None:
            wide_lo = min(t_rim - 0.045, t_arm_end - 0.045)
            wide_hi = min(t_arm_end, t_rim + 0.045)
            wrist_slice = [item for item in arm_points if wide_lo <= item[0] <= wide_hi]
            filtered = gloves_mod.filter_bare_wrist_points([(t, a, b) for t, a, b, _w in wrist_slice])
        if filtered is None:
            continue

        center = filtered[1]
        u0, v0 = center

        # Always harmonize arm-only cuff weights (even when a watch overlaps the rim, e.g. Darryl R)
        # using exact interpolated rim slice weights when available.
        weight_source = rim_slice_points or [
            item
            for item in arm_points
            if math.hypot(item[1] - u0, item[2] - v0) <= gloves_mod.BARE_WRIST_MAX_RADIUS
        ] or arm_points
        target_weights = _wrist_target_weights(weight_source, t_rim, t_arm_end, side)

        # When a watch/bracelet overlaps the cuff rim (e.g. Bloody Darryl R watch),
        # keep the cuff at its natural rest size so it never pinches into the accessory.
        fit = None
        if not accessory_overlaps_cuff:
            prof_cutoff = t_rim + 0.035
            prof_idx = g_indices[t_g[g_indices] <= prof_cutoff]
            profile_points = np.column_stack((t_g[prof_idx], a_g[prof_idx], b_g[prof_idx]))
            fit = gloves_mod.cuff_profile_fit(
                [(t, a, b) for t, a, b, _w in wrist_slice],
                profile_points,
                max_scale=gloves_mod.MAX_CUFF_SCALE,
                stretch=gloves_mod.MAX_CUFF_STRETCH,
            )

        t_full = t_rim + 0.03
        t_fade = min(1.10, t_rim + 0.16)
        t_weight_full = t_rim + 0.02
        t_weight_fade = t_rim + 0.085
        groups: dict[str, bpy.types.VertexGroup] = {}

        def group_for(name: str) -> bpy.types.VertexGroup:
            group = groups.get(name)
            if group is None:
                group = glove.vertex_groups.get(name) or glove.vertex_groups.new(name=name)
                groups[name] = group
            return group

        # Track updated glove coordinates on this side so interior containment checks use the fitted cuff!
        post_a_g = a_g[g_indices].copy()
        post_b_g = b_g[g_indices].copy()

        for local_pos, raw_index in enumerate(g_indices):
            index = int(raw_index)
            t = float(t_g[index])
            vertex = mesh.vertices[index]
            if fit is not None:
                cu, cv = fit.center
                a_rel = float(a_g[index]) - cu
                b_rel = float(b_g[index]) - cv
                r0 = math.hypot(a_rel, b_rel)
                if r0 >= gloves_mod.CUFF_INNER_MIN_RADIUS:
                    geometry = _smooth_weight(t, t_full, t_fade)
                    if geometry > 1e-4:
                        theta = math.atan2(b_rel, a_rel)
                        delta = fit.delta_at(theta) * geometry
                        r_new = r0
                        if delta < -1e-9:
                            target_r = fit.target_radius(theta)
                            if r0 > target_r:
                                r_new = max(target_r, r0 + delta)
                        elif delta > 1e-9:
                            r_new = r0 + delta
                        shift = r_new - r0
                        if abs(shift) > 1e-9:
                            rad_dir = (u_np * a_rel + v_np * b_rel) / r0
                            co_new = Vector(glove_coords[index] + rad_dir * shift)
                            vertex.co = arm_to_glove @ co_new
                            scale_uv = r_new / r0
                            post_a_g[local_pos] = cu + a_rel * scale_uv
                            post_b_g[local_pos] = cv + b_rel * scale_uv
                            mesh_modified = True
            t_w = rigid_t.get(index, t)
            weight = _smooth_weight(t_w, t_weight_full, t_weight_fade) if target_weights else 0.0
            if weight > 1e-4:
                old_weights = {
                    glove.vertex_groups[group.group].name: float(group.weight)
                    for group in vertex.groups
                    if group.weight > 1e-5
                }
                new_weights = gloves_mod.blend_cuff_weights(old_weights, target_weights, weight, side)
                for name in old_weights:
                    if name not in new_weights:
                        group = glove.vertex_groups.get(name)
                        if group is not None:
                            group.remove([index])
                for name, value in new_weights.items():
                    group_for(name).add([index], value, "REPLACE")
                mesh_modified = True
        if fit is not None:
            result[side] = fit.scale

        # Register ONLY bare-arm skin & interior wrist-cap islands for containment tucking against the fitted glove.
        gt_side = t_g[g_indices]
        for obj, bare_idx, bare_pts, bt, ba, bb in bare_arm_entries:
            tuck_targets.append((obj, bare_idx, bare_pts, bt, ba, bb, u_np, v_np, gt_side, post_a_g, post_b_g, center))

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
