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

from . import importer, paint
from .core import catalog as catalog_mod
from .core import composite
from .core import gloves as gloves_mod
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


def remove_gloves(armature: bpy.types.Object) -> None:
    """Give the agent its default gloves back."""
    _remove_glove_tuck(armature)
    for obj in _glove_meshes(armature):
        materials = [slot.material for slot in obj.material_slots if slot.material is not None]
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        for material in materials:
            if material.users == 0:
                images = {node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image is not None}
                bpy.data.materials.remove(material)
                for image in images:
                    if image.users == 0:
                        bpy.data.images.remove(image)
    default = _default_gloves(armature)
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


def _bare_arm_material(default_gloves: bpy.types.Object | None) -> bpy.types.Material | None:
    """The agent's own bare-arm skin material, carried by its default gloves mesh."""
    if default_gloves is None:
        return None
    for slot in default_gloves.material_slots:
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


def _wrist_target_weights(arm_points, t_rim: float, t_arm_end: float) -> dict[str, float]:
    """Average the bare forearm's bone weights at the cuff rim slice, keeping four bones."""
    near = [point for point in arm_points if (t_rim - 0.02) <= point[0] <= (t_rim + 0.02)]
    if len(near) < 3:
        near = [point for point in arm_points if point[0] >= max(t_arm_end - 0.04, t_rim - 0.03)]
    sums: dict[str, float] = {}
    total = 0.0
    for t, _a, _b, weights in near:
        factor = math.exp(-(((t - t_rim) / 0.025) ** 2))
        if factor < 1e-6:
            continue
        total += factor
        for name, value in weights.items():
            sums[name] = sums.get(name, 0.0) + value * factor
    if total <= 0.0:
        return {}
    ranked = sorted(((name, value / total) for name, value in sums.items()), key=lambda item: -item[1])
    chosen = {name: value for name, value in ranked[:4] if value > 0.004}
    norm = sum(chosen.values())
    if norm <= 0.0:
        return {}
    return {name: value / norm for name, value in chosen.items()}


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    if x <= edge0:
        return 0.0
    if x >= edge1:
        return 1.0
    u = (x - edge0) / (edge1 - edge0)
    return u * u * (3.0 - 2.0 * u)


def _apply_glove_tuck(
    armature: bpy.types.Object,
    body_meshes: list[tuple[np.ndarray, bpy.types.Object]],
    side_info: dict[str, tuple[np.ndarray, np.ndarray, float, np.ndarray, np.ndarray, float, tuple[float, float]]],
    *,
    tuck_ratio: float = 0.55,
) -> int:
    """Create a 100%-reversible `CS2Rig_Glove_Tuck` shape key on body meshes that extend inside the glove.

    Smoothly tapers ONLY hidden interior arm-stub vertices (`t > t_rim + 0.015`,
    ramping 0->1 by `t_rim + 0.055`, up to `t <= 1.25`) radially inward toward
    the wrist/hand centerline while leaving visible forearm skin 100% untouched.
    """
    _remove_glove_tuck(armature)
    if not side_info:
        return 0
    arm_world = armature.matrix_world
    arm_inv = arm_world.inverted()
    tucked_total = 0

    for pts, obj in body_meshes:
        obj_to_arm = arm_inv @ obj.matrix_world
        arm_to_obj = obj_to_arm.inverted()
        edits: dict[int, Vector] = {}
        for side, (elbow_np, axis_np, length, u_np, v_np, t_rim, (u0, v0)) in side_info.items():
            sign = 1.0 if side == "L" else -1.0
            x_mask = pts[:, 0] * sign >= 0.05
            if not x_mask.any():
                continue
            sub_idx = np.flatnonzero(x_mask)
            sub_pts = pts[sub_idx]
            rel_b = sub_pts - elbow_np
            proj_b = rel_b @ axis_np
            t_b = proj_b / length
            t_mask = (t_b > t_rim + 0.015) & (t_b <= 1.25)
            if not t_mask.any():
                continue
            sub_idx = sub_idx[t_mask]
            sub_pts = sub_pts[t_mask]
            rel_b = rel_b[t_mask]
            proj_b = proj_b[t_mask]
            t_b = t_b[t_mask]
            radial_b = rel_b - proj_b[:, None] * axis_np[None, :]
            a_b = radial_b @ u_np - u0
            b_b = radial_b @ v_np - v0
            r_b = np.hypot(a_b, b_b)
            r_mask = (r_b > 1e-5) & (r_b <= 0.095)
            if not r_mask.any():
                continue
            for idx, co_arm, t_val, a_val, b_val in zip(
                sub_idx[r_mask], sub_pts[r_mask], t_b[r_mask], a_b[r_mask], b_b[r_mask]
            ):
                ramp = _smoothstep(t_rim + 0.015, t_rim + 0.055, float(t_val))
                if ramp <= 1e-5:
                    continue
                shift = -tuck_ratio * ramp
                delta_arm = (u_np * float(a_val) + v_np * float(b_val)) * shift
                new_arm = Vector(co_arm + delta_arm)
                edits[int(idx)] = arm_to_obj @ new_arm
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


def _fit_glove_cuffs(armature: bpy.types.Object, glove: bpy.types.Object) -> dict:
    """Fit loose glove cuffs inward onto bare wrists, harmonize rim weights, and tuck hidden arm stubs.

    1. Bare-wrist cuff taper (inward ONLY, `max_scale = 1.0`): samples bare-wrist
       skin vertices strictly at the cuff rim slice (`t_rim +/- 0.025`), rejects
       thick jacket sleeves (`>= 4.5 cm`) and watch/bracelet outliers, fits a
       smooth wrist contour around the local 2D wrist centroid `(u0, v0)`, and
       applies a thickness-preserving radial delta so padded Moto/Specialist/Hand
       Wraps cuffs never inflate or collapse. Runs on BOTH `L` and `R` hands.
    2. Cuff-to-forearm weight harmonization: blends cuff rim bone weights
       (`t <= t_rim + 0.05`, fading smoothly to `0` by `t_rim + 0.14`) onto the
       adjacent bare forearm's bone weights on BOTH `L` and `R` hands so forearm
       twist never opens a gap.
    3. Reversible interior arm-stub tuck (`CS2Rig_Glove_Tuck` shape key): tapers
       hidden body arm-stub vertices strictly inside the glove (`t > t_rim + 0.015`)
       inward so bare-arm skin never pokes through Sport/Moto/Hand Wraps/Specialist
       gloves in any rifle or pistol pose.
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
    result = {}
    tuck_sides: dict[str, tuple[np.ndarray, np.ndarray, float, np.ndarray, np.ndarray, float, tuple[float, float]]] = {}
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

        arm_points = []
        for pts, obj in body_meshes:
            x_mask = pts[:, 0] * sign >= 0.05
            if not x_mask.any():
                continue
            sub_idx = np.flatnonzero(x_mask)
            sub_pts = pts[sub_idx]
            rel_b = sub_pts - elbow_np
            proj_b = rel_b @ axis_np
            t_b = proj_b / length
            t_mask = (t_b >= 0.70) & (t_b <= 1.25)
            if not t_mask.any():
                continue
            sub_idx = sub_idx[t_mask]
            rel_b = rel_b[t_mask]
            proj_b = proj_b[t_mask]
            t_b = t_b[t_mask]
            radial_b = rel_b - proj_b[:, None] * axis_np[None, :]
            a_b = radial_b @ u_np
            b_b = radial_b @ v_np
            r_mask = np.hypot(a_b, b_b) <= 0.095
            if not r_mask.any():
                continue
            for idx, t_val, a_val, b_val in zip(sub_idx[r_mask], t_b[r_mask], a_b[r_mask], b_b[r_mask]):
                arm_points.append((float(t_val), float(a_val), float(b_val), _vertex_weights(obj, int(idx))))
        if len(arm_points) < 6:
            continue
        t_arm_end = max(item[0] for item in arm_points)

        # Sample strictly at the cuff rim slice [t_rim - 0.025, min(t_arm_end, t_rim + 0.025)].
        rim_lo = t_rim - 0.025
        rim_hi = min(t_arm_end, t_rim + 0.025)
        wrist_slice = [item for item in arm_points if rim_lo <= item[0] <= rim_hi]
        filtered = gloves_mod.filter_bare_wrist_points([(t, a, b) for t, a, b, _w in wrist_slice])
        if filtered is None:
            # Sparse 8-vertex arms may only have a partial ring in +/-0.025: widen slightly to +/-0.045.
            wide_lo = min(t_rim - 0.045, t_arm_end - 0.045)
            wide_hi = min(t_arm_end, t_rim + 0.045)
            wrist_slice = [item for item in arm_points if wide_lo <= item[0] <= wide_hi]
            filtered = gloves_mod.filter_bare_wrist_points([(t, a, b) for t, a, b, _w in wrist_slice])
        center = filtered[1] if filtered is not None else (0.0, 0.0)
        # Always register for interior arm-stub tucking if the arm extends inside the glove.
        if t_arm_end > t_rim + 0.015:
            tuck_sides[side] = (elbow_np, axis_np, length, u_np, v_np, t_rim, center)

        if filtered is None:
            continue  # genuinely sleeved agent (thick jacket sleeve >= 4.5 cm): leave cuff untouched

        u0, v0 = center
        # Keep only bare-wrist skin samples (exclude watch/bracelet outliers) for forearm weights too.
        bare_arm_points = [
            item
            for item in arm_points
            if math.hypot(item[1] - u0, item[2] - v0) <= gloves_mod.BARE_WRIST_MAX_RADIUS
        ]
        target_weights = _wrist_target_weights(bare_arm_points or arm_points, t_rim, t_arm_end)

        prof_cutoff = t_rim + 0.035
        prof_idx = g_indices[t_g[g_indices] <= prof_cutoff]
        profile_points = np.column_stack((t_g[prof_idx], a_g[prof_idx], b_g[prof_idx]))
        fit = gloves_mod.cuff_profile_fit(
            [(t, a, b) for t, a, b, _w in wrist_slice],
            profile_points,
            max_scale=1.0,
            stretch=1.0,
        )

        t_full = t_rim + 0.03
        t_fade = min(1.10, t_rim + 0.16)
        t_weight_full = t_rim + 0.05
        t_weight_fade = t_rim + 0.14
        groups: dict[str, bpy.types.VertexGroup] = {}

        def group_for(name: str) -> bpy.types.VertexGroup:
            group = groups.get(name)
            if group is None:
                group = glove.vertex_groups.get(name) or glove.vertex_groups.new(name=name)
                groups[name] = group
            return group

        for raw_index in g_indices:
            index = int(raw_index)
            t = float(t_g[index])
            vertex = mesh.vertices[index]
            if fit is not None:
                cu, cv = fit.center
                a_rel = float(a_g[index]) - cu
                b_rel = float(b_g[index]) - cv
                r0 = math.hypot(a_rel, b_rel)
                if r0 >= gloves_mod.CUFF_INNER_MIN_RADIUS:
                    theta = math.atan2(b_rel, a_rel)
                    geometry = _smooth_weight(t, t_full, t_fade)
                    delta = fit.delta_at(theta) * geometry
                    if delta < -1e-9:
                        r_new = max(gloves_mod.CUFF_INNER_MIN_RADIUS, r0 + delta)
                        shift = r_new - r0
                        rad_dir = (u_np * a_rel + v_np * b_rel) / r0
                        co_new = Vector(glove_coords[index] + rad_dir * shift)
                        vertex.co = arm_to_glove @ co_new
                        mesh_modified = True
            weight = _smooth_weight(t, t_weight_full, t_weight_fade) if target_weights else 0.0
            if weight > 1e-4:
                old_weights = {
                    glove.vertex_groups[group.group].name: float(group.weight)
                    for group in vertex.groups
                    if group.weight > 1e-5
                }
                combined = {}
                for name in set(old_weights) | set(target_weights):
                    value = old_weights.get(name, 0.0) * (1.0 - weight) + target_weights.get(name, 0.0) * weight
                    if value > 0.001:
                        combined[name] = value
                ranked = sorted(combined.items(), key=lambda item: -item[1])[:4]
                total = sum(value for _name, value in ranked)
                new_weights = {name: value / total for name, value in ranked} if total > 0.0 else {}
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

    if mesh_modified:
        mesh.update()
    tucked = _apply_glove_tuck(armature, body_meshes, tuck_sides)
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
        if _default_gloves(armature) is None:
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
    if default is None:
        raise RuntimeError("This rig has no gloves mesh to replace.")
    agent_skin = _bare_arm_material(default)
    remove_gloves(armature)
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
                print("[cs2rig] fitted glove cuffs:", fits)
    except Exception:
        remove_gloves(armature)
        raise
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
