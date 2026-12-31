"""Blender 5.3 weapon combat VFX runtime: muzzle flash, fire light, 3D shells, tracers & smoke.

Pure-Python weapon profiles, presets, envelopes, and shell ballistics live in
cs2_rigs/core/combat_vfx.py; this module builds and manages the Blender objects,
Cycles + Blender 5.3 EEVEE shaders, keyframes, and zero-orphan teardown.
"""

from __future__ import annotations

from dataclasses import replace as dc_replace
import math
import random
import uuid
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector

from . import attachments, importer, vfx_pool
from .core import attachments as attachments_core
from .core import combat_vfx as vfx_core
from .core import targets
from .session import Session

VFX_ROLE = vfx_core.VFX_ROLE
VFX_STATE_PROP = vfx_core.VFX_STATE_PROP
VFX_PART_PROP = vfx_core.VFX_PART_PROP
VFX_OWNER_PROP = vfx_core.VFX_OWNER_PROP
VFX_RECOIL_PROP = "cs2rig_vfx_recoil"
VFX_RECOIL_ACTION_PROP = "cs2rig_vfx_recoil_action"
VFX_RECOIL_TRACK_NAME = "CS2 Rigs Recoil"
MODE_FREEZE = vfx_core.MODE_FREEZE
MODE_BURST = vfx_core.MODE_BURST

_MAX_BURST_SHELLS = vfx_core.MAX_RPM_BURST_SHOTS
_EMISSION_NODE_NAME = "VFX_EMISSION"
_EMISSION_BASE_NODE_NAME = "VFX_EMISSION_BASE"
_OPACITY_NODE_NAME = "VFX_OPACITY"
_INTENSITY_MULT_NODE_NAME = "VFX_INTENSITY_MULT"

_NON_FIREARM_PREFIXES = (
    "knife",
    "bayonet",
    "c4",
    "hegrenade",
    "fraggrenade",
    "flashbang",
    "smokegrenade",
    "molotov",
    "incgrenade",
    "incendiarygrenade",
    "decoy",
    "healthshot",
    "defuser",
    "chicken",
    "snowball",
    "bumpmine",
    "breachcharge",
    "tagrenade",
    "tablet",
    "fists",
    "melee",
    "axe",
    "hammer",
    "spanner",
    "shield",
    "zone_repulsor",
)


def is_firearm(weapon_key: str) -> bool:
    """True when `weapon_key` is a firearm or Zeus x27 that supports Combat VFX."""
    key = (weapon_key or "").strip().lower()
    if not key:
        return False
    if key in vfx_core.FIREARM_KEYS:
        return True
    return not any(key.startswith(prefix) for prefix in _NON_FIREARM_PREFIXES)


def _vfx_child_count(candidate: bpy.types.Object, owner_id: str) -> int:
    return sum(
        1
        for child in candidate.children_recursive
        if child.get(targets.ROLE_PROP) == VFX_ROLE and child.get(VFX_OWNER_PROP) == owner_id
    )


def _retag_vfx_children(root: bpy.types.Object, old_owner: str, new_owner: str) -> None:
    """Retag VFX children directly parented to `root` when a Shift+D duplicate separates from its original."""
    for child in root.children_recursive:
        if child.get(targets.ROLE_PROP) == VFX_ROLE and child.get(VFX_OWNER_PROP) == old_owner:
            child[VFX_OWNER_PROP] = new_owner


def _owner(root: bpy.types.Object) -> str:
    """Stable unique owner ID for `root`, preserving original FX ownership across Shift+D duplicates."""
    old = importer.peek_instance_id(root)
    if old:
        peers = [
            obj
            for obj in bpy.data.objects
            if obj is not root and obj.library is None and obj.get(targets.INSTANCE_PROP) == old
        ]
        if peers:
            candidates = [root, *peers]
            owned_cols = [col for col in bpy.data.collections if col.get(VFX_OWNER_PROP) == old]
            col_names = [col.name for col in owned_cols]

            def _ownership_score(obj: bpy.types.Object) -> tuple[int, int, int]:
                child_n = _vfx_child_count(obj, old)
                col_match = 1 if any(cn.startswith(f"{obj.name} Combat FX") for cn in col_names) else 0
                # Prefer the original root (without Blender's .001 duplicate suffix) on equal scores.
                no_dup_suffix = 0 if (len(obj.name) > 4 and obj.name[-4] == "." and obj.name[-3:].isdigit()) else 1
                return (child_n, col_match, no_dup_suffix)

            keeper = max(candidates, key=_ownership_score)
            scene_root = None
            if owned_cols:
                for sc in bpy.data.scenes:
                    if owned_cols[0].name in sc.collection.children:
                        scene_root = sc.collection
                        break
            if scene_root is None and bpy.context.scene is not None:
                scene_root = bpy.context.scene.collection

            for other in candidates:
                if other is keeper:
                    continue
                fresh = uuid.uuid4().hex
                other[targets.INSTANCE_PROP] = fresh
                other_vfx = [
                    child
                    for child in other.children_recursive
                    if child.get(targets.ROLE_PROP) == VFX_ROLE and child.get(VFX_OWNER_PROP) == old
                ]
                if other_vfx:
                    for child in other_vfx:
                        child[VFX_OWNER_PROP] = fresh
                    if other.get(VFX_RECOIL_PROP) == old:
                        other[VFX_RECOIL_PROP] = fresh
                    o_act = other.animation_data.action if other.animation_data is not None else None
                    k_act = keeper.animation_data.action if keeper.animation_data is not None else None
                    if o_act is not None and o_act is not k_act and o_act.get(VFX_RECOIL_ACTION_PROP) == old:
                        o_act[VFX_RECOIL_ACTION_PROP] = fresh
                        o_act[VFX_OWNER_PROP] = fresh
                    # Move separated duplicate's VFX children into a dedicated collection so removing the original never unlinks them.
                    dup_col = bpy.data.collections.new(_unique_name(f"{other.name} Combat FX", bpy.data.collections))
                    dup_col[VFX_OWNER_PROP] = fresh
                    dup_col[targets.ROLE_PROP] = VFX_ROLE
                    if scene_root is not None:
                        scene_root.children.link(dup_col)
                    for child in other_vfx:
                        for old_c in list(child.users_collection):
                            if old_c in owned_cols:
                                old_c.objects.unlink(child)
                        if child.name not in dup_col.objects:
                            dup_col.objects.link(child)
                else:
                    if VFX_STATE_PROP in other.keys():
                        # Duplicate without its own FX objects should not falsely claim the original's FX.
                        del other[VFX_STATE_PROP]
                    k_act = keeper.animation_data.action if keeper.animation_data is not None else None
                    o_act = other.animation_data.action if other.animation_data is not None else None
                    if o_act is not None and o_act is k_act:
                        # Linked duplicate shares keeper's action: only clear local prop/deltas on `other`.
                        if other.get(VFX_RECOIL_PROP) == old:
                            del other[VFX_RECOIL_PROP]
                        other.delta_location = Vector((0.0, 0.0, 0.0))
                        other.delta_rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
                    else:
                        _clear_recoil_kick(other, old)
            return str(root.get(targets.INSTANCE_PROP, ""))

    new = importer.instance_id(root)
    if old and new != old:
        _retag_vfx_children(root, old, new)
    return new


def _owned_objects(owner: str) -> list[bpy.types.Object]:
    if not owner:
        return []
    return [
        obj
        for obj in bpy.data.objects
        if obj.get(targets.ROLE_PROP) == VFX_ROLE and obj.get(VFX_OWNER_PROP) == owner
    ]


def has_fx(target: bpy.types.Object | None) -> bool:
    """True when the weapon resolved from `target` has active Combat VFX."""
    root = importer.weapon_root(target) if target is not None else None
    if root is None:
        return False
    if VFX_STATE_PROP in root.keys():
        return True
    owner = importer.peek_instance_id(root)
    return bool(owner and _owned_objects(owner))


def fx_state(target: bpy.types.Object | None) -> vfx_core.VfxState | None:
    """Read the persisted `VfxState` from `target`'s weapon root, or None if no FX is active."""
    root = importer.weapon_root(target) if target is not None else None
    if root is None or VFX_STATE_PROP not in root.keys():
        return None
    wkey = importer.weapon_key(root) or "ak47"
    return vfx_core.VfxState.from_json(str(root.get(VFX_STATE_PROP, "")), fallback_weapon=wkey)


def _iter_action_fcurves(action: bpy.types.Action | None):
    """Yield every FCurve on `action`, supporting Blender 5.3 layered actions and legacy actions."""
    if action is None:
        return
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    for fc in getattr(bag, "fcurves", ()):
                        yield fc
        return
    for fc in getattr(action, "fcurves", ()):
        yield fc


def _remove_action_fcurves(action: bpy.types.Action | None, data_paths: set[str]) -> int:
    """Remove FCurves matching `data_paths` from `action` (Blender 5.3 layered + legacy). Returns remaining count."""
    if action is None:
        return 0
    remaining = 0
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    fcs = getattr(bag, "fcurves", None)
                    if fcs is None:
                        continue
                    for fc in [c for c in fcs if c.data_path in data_paths]:
                        fcs.remove(fc)
                    remaining += len(fcs)
        return remaining
    fcs = getattr(action, "fcurves", None)
    if fcs is not None:
        for fc in [c for c in fcs if c.data_path in data_paths]:
            fcs.remove(fc)
        remaining += len(fcs)
    return remaining


def _ev_frame(ev) -> float:
    return float(getattr(ev, "frame", getattr(ev, "fire_frame", 1.0)))


def _set_constant_interpolation(id_block, data_paths: set[str]) -> None:
    anim = getattr(id_block, "animation_data", None)
    action = anim.action if anim is not None else None
    if action is None:
        return
    for fc in _iter_action_fcurves(action):
        if fc.data_path in data_paths:
            for kp in fc.keyframe_points:
                kp.interpolation = "CONSTANT"


def _tag_action(id_block, owner: str) -> None:
    anim = getattr(id_block, "animation_data", None)
    if anim is not None and anim.action is not None:
        anim.action[VFX_OWNER_PROP] = owner


def _scene_fps(scene: bpy.types.Scene) -> float:
    fps = float(scene.render.fps) / max(1e-6, float(scene.render.fps_base))
    return max(1.0, fps)


def _unique_name(base: str, collection) -> str:
    if base not in collection:
        return base
    idx = 1
    while f"{base}.{idx:03d}" in collection:
        idx += 1
    return f"{base}.{idx:03d}"


def _fx_collection(context: bpy.types.Context, root: bpy.types.Object, owner: str) -> bpy.types.Collection:
    for col in bpy.data.collections:
        if col.get(VFX_OWNER_PROP) == owner:
            return col
    base_name = f"{root.name} Combat FX"
    col = bpy.data.collections.new(_unique_name(base_name, bpy.data.collections))
    col[VFX_OWNER_PROP] = owner
    col[targets.ROLE_PROP] = VFX_ROLE
    context.scene.collection.children.link(col)
    return col


def _link_fx_object(obj: bpy.types.Object, col: bpy.types.Collection, owner: str, part: str) -> None:
    for existing in list(obj.users_collection):
        existing.objects.unlink(obj)
    col.objects.link(obj)
    obj[targets.ROLE_PROP] = VFX_ROLE
    obj[VFX_OWNER_PROP] = owner
    obj[VFX_PART_PROP] = part
    if obj.data is not None and not obj.data.get(vfx_pool.VFX_POOL_PROP):
        obj.data[VFX_OWNER_PROP] = owner


def _resolve_socket(
    sess: Session,
    root: bpy.types.Object,
    socket_name: str,
) -> tuple[attachments_core.AttachmentPoint, Matrix] | None:
    """Resolve `socket_name` on `root`, returning `(AttachmentPoint, armature_local_matrix)` or None."""
    weapon = attachments._weapon_model(sess, root)
    if weapon is None:
        return None
    points = sess.model_attachments(weapon.model_path)
    legacy = attachments._active_body_is_legacy(root)
    point = attachments_core.attachment(socket_name, points, legacy=legacy)
    if point is None and socket_name != "muzzle_flash" and socket_name.startswith("muzzle_flash"):
        point = attachments_core.attachment("muzzle_flash", points, legacy=legacy)
    if point is None and socket_name != "shell_eject" and socket_name.startswith("shell_eject"):
        point = attachments_core.attachment("shell_eject", points, legacy=legacy)
    if point is None:
        return None
    glb = attachments._weapon_glb(sess, weapon)
    try:
        mat = attachments.attachment_matrix(glb, point)
    except RuntimeError:
        return None
    return point, mat


def _live_socket_world_matrix(
    root: bpy.types.Object,
    bone_name: str,
    attach_mat: Matrix,
) -> Matrix:
    """Live world-space matrix for a weapon attachment socket including current pose-bone deformation."""
    if root.type == "ARMATURE" and root.pose is not None:
        pb = root.pose.bones.get(bone_name)
        if pb is None:
            folded = bone_name.casefold()
            pb = next((b for b in root.pose.bones if b.name.casefold() == folded), None)
        if pb is not None:
            pose_delta = pb.matrix @ pb.bone.matrix_local.inverted()
            return root.matrix_world @ pose_delta @ attach_mat
    return root.matrix_world @ attach_mat


def _parent_fx_to_socket(
    obj: bpy.types.Object,
    root: bpy.types.Object,
    bone_name: str,
    local_mat: Matrix,
) -> None:
    if root.type == "ARMATURE" and attachments._bone(root, bone_name) is not None:
        attachments._parent_to_bone(obj, root, bone_name, local_mat)
    else:
        obj.parent = root
        obj.matrix_parent_inverse = local_mat
        obj.matrix_basis.identity()


# ---------------------------------------------------------------------------
# Cycles + Blender 5.3 EEVEE Shaders (100% Parity)
# ---------------------------------------------------------------------------


def _load_vfx_image(
    sess: Session,
    vtex_path: str,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
    *,
    frame: int = 0,
) -> bpy.types.Image | None:
    key = (vtex_path, frame)
    if key in image_cache:
        return image_cache[key]
    img = vfx_pool.get_vfx_image(sess, vtex_path, frame=frame)
    if img is not None:
        image_cache[key] = img
    return img


def _build_uv_taper(tree, uv_socket, *, taper_v: bool, taper_u: bool, x_base: float, y_base: float):
    """Build smoothstep UV edge taper (0 at borders, 1 inside) so cards never show hard edges."""
    if not taper_v and not taper_u:
        return None
    sep = tree.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (x_base, y_base)
    tree.links.new(uv_socket, sep.inputs["Vector"])

    factors = []
    if taper_v:
        v_in = tree.nodes.new("ShaderNodeMapRange")
        v_in.interpolation_type = "SMOOTHSTEP"
        v_in.clamp = True
        v_in.inputs["From Min"].default_value = 0.0
        v_in.inputs["From Max"].default_value = 0.14
        v_in.location = (x_base + 180, y_base + 60)
        tree.links.new(sep.outputs["Y"], v_in.inputs["Value"])

        v_out = tree.nodes.new("ShaderNodeMapRange")
        v_out.interpolation_type = "SMOOTHSTEP"
        v_out.clamp = True
        v_out.inputs["From Min"].default_value = 1.0
        v_out.inputs["From Max"].default_value = 0.86
        v_out.location = (x_base + 180, y_base - 140)
        tree.links.new(sep.outputs["Y"], v_out.inputs["Value"])

        v_mul = tree.nodes.new("ShaderNodeMath")
        v_mul.operation = "MULTIPLY"
        v_mul.location = (x_base + 380, y_base)
        tree.links.new(v_in.outputs["Result"], v_mul.inputs[0])
        tree.links.new(v_out.outputs["Result"], v_mul.inputs[1])
        factors.append(v_mul.outputs["Value"])

    if taper_u:
        u_in = tree.nodes.new("ShaderNodeMapRange")
        u_in.interpolation_type = "SMOOTHSTEP"
        u_in.clamp = True
        u_in.inputs["From Min"].default_value = 0.0
        u_in.inputs["From Max"].default_value = 0.22
        u_in.location = (x_base + 180, y_base - 340)
        tree.links.new(sep.outputs["X"], u_in.inputs["Value"])

        u_out = tree.nodes.new("ShaderNodeMapRange")
        u_out.interpolation_type = "SMOOTHSTEP"
        u_out.clamp = True
        u_out.inputs["From Min"].default_value = 1.0
        u_out.inputs["From Max"].default_value = 0.78
        u_out.location = (x_base + 180, y_base - 540)
        tree.links.new(sep.outputs["X"], u_out.inputs["Value"])

        u_mul = tree.nodes.new("ShaderNodeMath")
        u_mul.operation = "MULTIPLY"
        u_mul.location = (x_base + 380, y_base - 420)
        tree.links.new(u_in.outputs["Result"], u_mul.inputs[0])
        tree.links.new(u_out.outputs["Result"], u_mul.inputs[1])
        factors.append(u_mul.outputs["Value"])

    if len(factors) == 1:
        return factors[0]
    comb = tree.nodes.new("ShaderNodeMath")
    comb.operation = "MULTIPLY"
    comb.location = (x_base + 560, y_base - 180)
    tree.links.new(factors[0], comb.inputs[0])
    tree.links.new(factors[1], comb.inputs[1])
    return comb.outputs["Value"]


def _make_additive_material(
    name: str,
    owner: str,
    image: bpy.types.Image | None,
    color_rgb: tuple[float, float, float],
    base_strength: float,
    *,
    intensity: float = 1.0,
    taper_v: bool = False,
    taper_u: bool = False,
    v_repeat: float = 1.0,
    alpha_power: float = 1.0,
    desaturate: bool = False,
    facing_fade: bool = False,
) -> bpy.types.Material:
    """Additive VFX shader (Cycles + Blender 5.3 EEVEE parity, shadow-ray gated)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[VFX_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = VFX_ROLE
    mat["cs2rig_base_strength"] = max(0.0, float(base_strength))
    mat["cs2rig_intensity_driven"] = True
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-1000, 100)
    uv_for_tex = coord.outputs["UV"]
    if abs(v_repeat - 1.0) > 1e-4:
        mapping = tree.nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (1.0, float(v_repeat), 1.0)
        mapping.location = (-800, 220)
        tree.links.new(coord.outputs["UV"], mapping.inputs["Vector"])
        uv_for_tex = mapping.outputs["Vector"]

    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.extension = "REPEAT" if abs(v_repeat - 1.0) > 1e-4 else "CLIP"
    tex.location = (-580, 220)
    tree.links.new(uv_for_tex, tex.inputs["Vector"])

    alpha_sock = tex.outputs["Alpha"]
    if abs(alpha_power - 1.0) > 1e-4:
        pow_node = tree.nodes.new("ShaderNodeMath")
        pow_node.operation = "POWER"
        pow_node.use_clamp = True
        pow_node.inputs[1].default_value = float(alpha_power)
        pow_node.location = (-400, 80)
        tree.links.new(alpha_sock, pow_node.inputs[0])
        alpha_sock = pow_node.outputs["Value"]

    color_sock = tex.outputs["Color"]
    if desaturate:
        bw = tree.nodes.new("ShaderNodeRGBToBW")
        bw.location = (-400, 260)
        tree.links.new(color_sock, bw.inputs["Color"])
        # Convert scalar luminance to greyscale vector so tint controls exact hue (e.g. pure cyan Zeus).
        comb = tree.nodes.new("ShaderNodeCombineXYZ")
        comb.location = (-320, 260)
        tree.links.new(bw.outputs["Val"], comb.inputs["X"])
        tree.links.new(bw.outputs["Val"], comb.inputs["Y"])
        tree.links.new(bw.outputs["Val"], comb.inputs["Z"])
        color_sock = comb.outputs["Vector"]

    # Mandatory: RGB * Alpha so both alpha-masked (particle_glow_04) and RGB-only textures work!
    premul = tree.nodes.new("ShaderNodeVectorMath")
    premul.operation = "SCALE"
    premul.location = (-200, 220)
    tree.links.new(color_sock, premul.inputs[0])
    tree.links.new(alpha_sock, premul.inputs["Scale"])

    tint = tree.nodes.new("ShaderNodeVectorMath")
    tint.operation = "MULTIPLY"
    tint.inputs[1].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]))
    tint.location = (-40, 220)
    tree.links.new(premul.outputs["Vector"], tint.inputs[0])
    emissive_rgb = tint.outputs["Vector"]

    taper_sock = _build_uv_taper(tree, coord.outputs["UV"], taper_v=taper_v, taper_u=taper_u, x_base=-760, y_base=-180)
    if taper_sock is not None:
        masked = tree.nodes.new("ShaderNodeVectorMath")
        masked.operation = "SCALE"
        masked.location = (120, 140)
        tree.links.new(emissive_rgb, masked.inputs[0])
        tree.links.new(taper_sock, masked.inputs["Scale"])
        emissive_rgb = masked.outputs["Vector"]

    if facing_fade:
        # Smoothstep grazing-angle cutoff: 0.0 at side profile (|N·I| <= 0.35), 1.0 head-on (|N·I| >= 0.78),
        # so perpendicular muzzle star discs never show up as thin vertical blades from the side.
        lw = tree.nodes.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.5
        lw.location = (-260, -140)
        inv_f = tree.nodes.new("ShaderNodeMath")
        inv_f.operation = "SUBTRACT"
        inv_f.use_clamp = True
        inv_f.inputs[0].default_value = 1.0
        inv_f.location = (-80, -140)
        tree.links.new(lw.outputs["Facing"], inv_f.inputs[1])
        f_ramp = tree.nodes.new("ShaderNodeMapRange")
        f_ramp.interpolation_type = "SMOOTHSTEP"
        f_ramp.clamp = True
        f_ramp.inputs["From Min"].default_value = 0.48
        f_ramp.inputs["From Max"].default_value = 0.85
        f_ramp.inputs["To Min"].default_value = 0.0
        f_ramp.inputs["To Max"].default_value = 1.0
        f_ramp.location = (90, -140)
        tree.links.new(inv_f.outputs["Value"], f_ramp.inputs["Value"])
        f_scale = tree.nodes.new("ShaderNodeVectorMath")
        f_scale.operation = "SCALE"
        f_scale.location = (250, 100)
        tree.links.new(emissive_rgb, f_scale.inputs[0])
        tree.links.new(f_ramp.outputs["Result"], f_scale.inputs["Scale"])
        emissive_rgb = f_scale.outputs["Vector"]

    em_base = tree.nodes.new("ShaderNodeValue")
    em_base.name = _EMISSION_BASE_NODE_NAME
    em_base.outputs[0].default_value = max(0.0, float(base_strength))
    em_base.location = (60, -40)

    em_mult = tree.nodes.new("ShaderNodeMath")
    em_mult.name = _INTENSITY_MULT_NODE_NAME
    em_mult.operation = "MULTIPLY"
    em_mult.inputs[1].default_value = max(0.0, float(intensity))
    em_mult.location = (200, -40)
    tree.links.new(em_base.outputs[0], em_mult.inputs[0])

    emission = tree.nodes.new("ShaderNodeEmission")
    emission.name = _EMISSION_NODE_NAME
    emission.location = (340, 140)
    tree.links.new(emissive_rgb, emission.inputs["Color"])
    tree.links.new(em_mult.outputs["Value"], emission.inputs["Strength"])

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (340, 320)

    add_sh = tree.nodes.new("ShaderNodeAddShader")
    add_sh.location = (560, 220)
    tree.links.new(transp.outputs["BSDF"], add_sh.inputs[0])
    tree.links.new(emission.outputs["Emission"], add_sh.inputs[1])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (560, 440)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (780, 260)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(add_sh.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (980, 260)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


def _make_smoke_material(
    name: str,
    owner: str,
    image: bpy.types.Image | None,
    color_rgb: tuple[float, float, float],
    base_opacity: float,
    *,
    intensity_mult: float = 1.0,
    smoke_intensity_mode: str = "fixed",
    taper_v: bool = False,
    taper_u: bool = False,
    v_repeat: float = 1.0,
    self_lit: float = 0.04,
) -> bpy.types.Material:
    """Alpha-blended lit smoke / AWP vapor wisp shader (Cycles + Blender 5.3 EEVEE parity)."""
    mat = bpy.data.materials.new(_unique_name(name, bpy.data.materials))
    mat[VFX_OWNER_PROP] = owner
    mat[targets.ROLE_PROP] = VFX_ROLE
    mat["cs2rig_base_opacity"] = max(0.0, min(1.0, float(base_opacity)))
    mat["cs2rig_smoke_intensity_mode"] = smoke_intensity_mode
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = False

    tree = mat.node_tree
    tree.nodes.clear()

    coord = tree.nodes.new("ShaderNodeTexCoord")
    coord.location = (-1000, 100)
    uv_for_tex = coord.outputs["UV"]
    if abs(v_repeat - 1.0) > 1e-4:
        mapping = tree.nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (1.0, float(v_repeat), 1.0)
        mapping.location = (-800, 240)
        tree.links.new(coord.outputs["UV"], mapping.inputs["Vector"])
        uv_for_tex = mapping.outputs["Vector"]

    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tex.extension = "REPEAT" if abs(v_repeat - 1.0) > 1e-4 else "CLIP"
    tex.location = (-580, 240)
    tree.links.new(uv_for_tex, tex.inputs["Vector"])

    tint = tree.nodes.new("ShaderNodeVectorMath")
    tint.operation = "MULTIPLY"
    tint.inputs[1].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]))
    tint.location = (-260, 260)
    tree.links.new(tex.outputs["Color"], tint.inputs[0])

    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.95
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.05
    if self_lit > 0.0 and "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (float(color_rgb[0]), float(color_rgb[1]), float(color_rgb[2]), 1.0)
        bsdf.inputs["Emission Strength"].default_value = float(self_lit)
    bsdf.location = (60, 180)
    tree.links.new(tint.outputs["Vector"], bsdf.inputs["Base Color"])

    op_val = tree.nodes.new("ShaderNodeValue")
    op_val.name = _OPACITY_NODE_NAME
    op_val.outputs[0].default_value = max(0.0, min(1.0, float(base_opacity)))
    op_val.location = (-420, 40)

    op_mult = tree.nodes.new("ShaderNodeMath")
    op_mult.name = _INTENSITY_MULT_NODE_NAME
    op_mult.operation = "MULTIPLY"
    op_mult.use_clamp = True
    op_mult.inputs[1].default_value = max(0.0, float(intensity_mult))
    op_mult.location = (-240, 40)
    tree.links.new(op_val.outputs[0], op_mult.inputs[0])

    alpha_mul = tree.nodes.new("ShaderNodeMath")
    alpha_mul.operation = "MULTIPLY"
    alpha_mul.use_clamp = True
    alpha_mul.location = (-60, 40)
    tree.links.new(tex.outputs["Alpha"], alpha_mul.inputs[0])
    tree.links.new(op_mult.outputs["Value"], alpha_mul.inputs[1])
    fac_sock = alpha_mul.outputs["Value"]

    taper_sock = _build_uv_taper(tree, coord.outputs["UV"], taper_v=taper_v, taper_u=taper_u, x_base=-760, y_base=-220)
    if taper_sock is not None:
        fac_mul = tree.nodes.new("ShaderNodeMath")
        fac_mul.operation = "MULTIPLY"
        fac_mul.use_clamp = True
        fac_mul.location = (140, -60)
        tree.links.new(fac_sock, fac_mul.inputs[0])
        tree.links.new(taper_sock, fac_mul.inputs[1])
        fac_sock = fac_mul.outputs["Value"]

    transp = tree.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    transp.location = (360, 340)

    smoke_mix = tree.nodes.new("ShaderNodeMixShader")
    smoke_mix.location = (560, 220)
    tree.links.new(fac_sock, smoke_mix.inputs["Fac"])
    tree.links.new(transp.outputs["BSDF"], smoke_mix.inputs[1])
    tree.links.new(bsdf.outputs["BSDF"], smoke_mix.inputs[2])

    lp = tree.nodes.new("ShaderNodeLightPath")
    lp.location = (560, 440)

    shadow_gate = tree.nodes.new("ShaderNodeMixShader")
    shadow_gate.location = (780, 260)
    tree.links.new(lp.outputs["Is Shadow Ray"], shadow_gate.inputs["Fac"])
    tree.links.new(smoke_mix.outputs["Shader"], shadow_gate.inputs[1])
    tree.links.new(transp.outputs["BSDF"], shadow_gate.inputs[2])

    out = tree.nodes.new("ShaderNodeOutputMaterial")
    out.location = (980, 260)
    tree.links.new(shadow_gate.outputs["Shader"], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------------------
# Procedural 3D VFX Mesh Builders
# ---------------------------------------------------------------------------


def _append_quad(
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    p0: Vector,
    p1: Vector,
    p2: Vector,
    p3: Vector,
    mat_idx: int,
    quad_uvs: tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]] = (
        (0.0, 0.0),
        (1.0, 0.0),
        (1.0, 1.0),
        (0.0, 1.0),
    ),
) -> None:
    base = len(verts)
    verts.extend(
        [
            (p0.x, p0.y, p0.z),
            (p1.x, p1.y, p1.z),
            (p2.x, p2.y, p2.z),
            (p3.x, p3.y, p3.z),
        ]
    )
    faces.append((base, base + 1, base + 2, base + 3))
    uvs.extend(quad_uvs)
    mat_indices.append(mat_idx)


def _finalize_mesh(
    name: str,
    owner: str,
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    materials: list[bpy.types.Material],
) -> bpy.types.Mesh:
    mesh = bpy.data.meshes.new(_unique_name(name, bpy.data.meshes))
    mesh[VFX_OWNER_PROP] = owner
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    for mat in materials:
        mesh.materials.append(mat)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop_idx, uv in enumerate(uvs):
        uv_layer.data[loop_idx].uv = uv
    for poly_idx, mat_idx in enumerate(mat_indices):
        mesh.polygons[poly_idx].material_index = mat_idx
    return mesh


def _build_muzzle_flash_object(
    sess: Session,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    bone_name: str,
    attach_mat: Matrix,
    eff: vfx_core.WeaponVfxProfile,
    state: vfx_core.VfxState,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
    *,
    env_factor: float = 1.0,
    seed_offset: int = 0,
    label_suffix: str = "",
) -> tuple[bpy.types.Object, list[bpy.types.Material]]:
    """Build a crisp multi-angle 3D muzzle flash mesh (3 crossed flame fins + hot core + star discs + flare/glow)."""
    rng = random.Random(state.seed * 1009 + seed_offset * 97 + 7)
    roll = rng.uniform(0.0, math.tau)
    is_taser = eff.tracer_style == "taser_arc"

    scale = 1.0
    length = eff.flash_length
    radius = eff.flash_radius
    base_strength = eff.flash_strength * env_factor

    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    uvs: list[tuple[float, float]] = []
    mat_indices: list[int] = []
    materials: list[bpy.types.Material] = []

    if is_taser:
        # Zeus x27: pure electric cyan-blue ignition flare (desaturated so zero orange), soft glow halo, and sparks.
        img_flare = _load_vfx_image(sess, vfx_core.TEX_FLARE, owner, image_cache)
        img_glow = _load_vfx_image(sess, vfx_core.TEX_GLOW, owner, image_cache)
        img_spark = _load_vfx_image(sess, vfx_core.TEX_SPARK, owner, image_cache)

        mat_flare = _make_additive_material(
            f"{root.name} Zeus Flare",
            owner,
            img_flare,
            (0.45, 0.85, 1.0),
            base_strength * 1.45,
            intensity=state.intensity,
            desaturate=True,
            facing_fade=True,
        )
        mat_glow = _make_additive_material(
            f"{root.name} Zeus Glow",
            owner,
            img_glow,
            (0.24, 0.68, 1.0),
            base_strength * 0.28,
            intensity=state.intensity,
            alpha_power=2.8,
            desaturate=True,
        )
        mat_spark = _make_additive_material(
            f"{root.name} Zeus Sparks",
            owner,
            img_spark,
            (0.35, 0.82, 1.0),
            base_strength * 1.5,
            intensity=state.intensity,
            desaturate=True,
        )
        materials = [mat_flare, mat_glow, mat_spark]

        # Front + angled electric star flares at the taser prongs (faded smoothly at side angles).
        for ang, y_off, rad_mult in ((roll, -0.015 * scale, 0.85), (roll + 0.78, -0.025 * scale, 0.72)):
            r = radius * rad_mult
            u = Vector((math.cos(ang), 0.0, math.sin(ang))) * r
            v = Vector((-math.sin(ang), 0.0, math.cos(ang))) * r
            c = Vector((0.0, y_off, 0.0))
            _append_quad(verts, faces, uvs, mat_indices, c - u - v, c + u - v, c + u + v, c - u + v, 0)

        # 3-axis crossed glow halo so it reads round and volumetric from every angle (never a flat disc).
        gr = radius * 1.05
        gc = Vector((0.0, -0.025 * scale, 0.0))
        for u_vec, v_vec in (
            (Vector((gr, 0.0, 0.0)), Vector((0.0, -gr, 0.0))),
            (Vector((0.0, 0.0, gr)), Vector((0.0, -gr, 0.0))),
            (Vector((gr, 0.0, 0.0)), Vector((0.0, 0.0, gr))),
        ):
            _append_quad(verts, faces, uvs, mat_indices, gc - u_vec - v_vec, gc + u_vec - v_vec, gc + u_vec + v_vec, gc - u_vec + v_vec, 1)

        # 6 radial forward electric spark streaks (crossed for every viewing angle).
        for idx in range(6):
            a = roll + idx * (math.tau / 6.0) + rng.uniform(-0.2, 0.2)
            spread = rng.uniform(0.25, 0.62)
            d = Vector((math.cos(a) * spread, -1.0, math.sin(a) * spread)).normalized()
            w = radius * 0.12
            l = length * rng.uniform(0.75, 1.30)
            p_start = Vector((0.0, -0.01 * scale, 0.0))
            p_end = p_start + d * l
            _append_crossed_ribbon(verts, faces, uvs, mat_indices, p_start, p_end, w, 2, head_v=1.0, tail_v=0.0)
    else:
        img_flame = _load_vfx_image(sess, vfx_core.TEX_MUZZLE_FLAME, owner, image_cache)
        img_core = _load_vfx_image(sess, vfx_core.TEX_MUZZLE_CORE, owner, image_cache)
        img_star = _load_vfx_image(sess, vfx_core.TEX_MUZZLE_STAR, owner, image_cache)
        img_flare = _load_vfx_image(sess, vfx_core.TEX_FLARE, owner, image_cache)
        img_glow = _load_vfx_image(sess, vfx_core.TEX_GLOW, owner, image_cache)

        hot_core_color = (
            min(1.0, eff.flash_color[0] * 1.05 + 0.18),
            min(1.0, eff.flash_color[1] * 1.05 + 0.22),
            min(1.0, eff.flash_color[2] * 1.05 + 0.35),
        )
        mat_flame = _make_additive_material(
            f"{root.name} Muzzle Flame",
            owner,
            img_flame,
            eff.flash_color,
            base_strength * 1.15,
            intensity=state.intensity,
        )
        mat_core = _make_additive_material(
            f"{root.name} Muzzle Core",
            owner,
            img_core,
            hot_core_color,
            base_strength * 1.45,
            intensity=state.intensity,
        )
        mat_star = _make_additive_material(
            f"{root.name} Muzzle Star",
            owner,
            img_star,
            eff.flash_color,
            base_strength * 1.20,
            intensity=state.intensity,
            facing_fade=True,
        )
        mat_flare = _make_additive_material(
            f"{root.name} Muzzle Flare",
            owner,
            img_flare,
            hot_core_color,
            base_strength * 0.90,
            intensity=state.intensity,
            facing_fade=True,
        )
        mat_glow = _make_additive_material(
            f"{root.name} Muzzle Glow",
            owner,
            img_glow,
            eff.flash_color,
            base_strength * 0.14,
            intensity=state.intensity,
            alpha_power=3.0,
        )
        materials = [mat_flame, mat_core, mat_star, mat_flare, mat_glow]

        # 3 crossed longitudinal flame fins (0, 60, 120 deg around -Y), gently flaring out from muzzle tip.
        y_back = 0.008 * scale
        y_front = -length * 1.12
        fin_back_w = radius * 0.52
        fin_front_w = radius * 0.92
        for idx in range(3):
            ang = roll + idx * (math.pi / 3.0)
            rad_unit = Vector((math.cos(ang), 0.0, math.sin(ang)))
            _append_quad(
                verts,
                faces,
                uvs,
                mat_indices,
                Vector((0.0, y_back, 0.0)) - rad_unit * fin_back_w,
                Vector((0.0, y_back, 0.0)) + rad_unit * fin_back_w,
                Vector((0.0, y_front, 0.0)) + rad_unit * fin_front_w,
                Vector((0.0, y_front, 0.0)) - rad_unit * fin_front_w,
                0,
            )

        # 2 staggered inner hot-core fins (30, 120 deg around -Y).
        core_back = 0.006 * scale
        core_front = -length * 0.72
        core_half_w = radius * 0.54
        for idx in range(2):
            ang = roll + math.pi / 6.0 + idx * (math.pi / 2.0)
            rad_dir = Vector((math.cos(ang), 0.0, math.sin(ang))) * core_half_w
            _append_quad(
                verts,
                faces,
                uvs,
                mat_indices,
                Vector((0.0, core_back, 0.0)) - rad_dir,
                Vector((0.0, core_back, 0.0)) + rad_dir,
                Vector((0.0, core_front, 0.0)) + rad_dir,
                Vector((0.0, core_front, 0.0)) - rad_dir,
                1,
            )

        # Front muzzle-brake 4-point star disc perpendicular to -Y (smoothstep-faded edge-on via facing_fade).
        star_r = radius * 0.78
        star_c = Vector((0.0, -0.015 * scale, 0.0))
        su = Vector((math.cos(roll), 0.0, math.sin(roll))) * star_r
        sv = Vector((-math.sin(roll), 0.0, math.cos(roll))) * star_r
        _append_quad(verts, faces, uvs, mat_indices, star_c - su - sv, star_c + su - sv, star_c + su + sv, star_c - su + sv, 2)

        # Compact ignition flare diamond near muzzle tip (gracefully fades edge-on via facing_fade).
        fr = radius * 0.65
        fc = Vector((0.0, -0.020 * scale, 0.0))
        fu = Vector((math.cos(roll + 0.4), 0.0, math.sin(roll + 0.4))) * fr
        fv = Vector((-math.sin(roll + 0.4), 0.0, math.cos(roll + 0.4))) * fr
        _append_quad(verts, faces, uvs, mat_indices, fc - fu - fv, fc + fu - fv, fc + fu + fv, fc - fu + fv, 3)

        # 3-axis volumetric radial bloom halo so glow looks identical from side, 3/4, and front.
        gr = radius * 1.15
        gc = Vector((0.0, -0.045 * scale, 0.0))
        for u_vec, v_vec in (
            (Vector((gr, 0.0, 0.0)), Vector((0.0, 0.0, gr))),
            (Vector((0.0, -gr, 0.0)), Vector((0.0, 0.0, gr))),
            (Vector((gr, 0.0, 0.0)), Vector((0.0, -gr, 0.0))),
        ):
            _append_quad(verts, faces, uvs, mat_indices, gc - u_vec - v_vec, gc + u_vec - v_vec, gc + u_vec + v_vec, gc - u_vec + v_vec, 4)

    mesh = _finalize_mesh(f"{root.name} Muzzle Flash{label_suffix}", owner, verts, faces, uvs, mat_indices, materials)
    obj = bpy.data.objects.new(_unique_name(f"{root.name} Muzzle Flash{label_suffix}", bpy.data.objects), mesh)
    obj.visible_shadow = False
    _link_fx_object(obj, col, owner, "muzzle_flash")
    _parent_fx_to_socket(obj, root, bone_name, attach_mat)
    obj.scale = (state.scale, state.scale, state.scale)
    obj["cs2rig_base_scale"] = 1.0
    return obj, materials


def _build_fire_light_object(
    col: bpy.types.Collection,
    root: bpy.types.Object,
    bone_name: str,
    attach_mat: Matrix,
    eff: vfx_core.WeaponVfxProfile,
    state: vfx_core.VfxState,
    owner: str,
    *,
    env_factor: float = 1.0,
    label_suffix: str = "",
) -> bpy.types.Object:
    """Create a synced POINT fire light 7 cm forward along -Y from the muzzle socket."""
    light_data = bpy.data.lights.new(_unique_name(f"{root.name} Fire Light{label_suffix}", bpy.data.lights), type="POINT")
    light_data[VFX_OWNER_PROP] = owner
    light_data["cs2rig_base_energy"] = max(0.0, float(eff.light_power * env_factor))
    light_data["cs2rig_base_radius"] = max(0.01, float(eff.light_radius))
    light_data.color = eff.light_color
    light_data.energy = max(0.0, eff.light_power * state.intensity * env_factor)
    light_data.shadow_soft_size = max(0.01, eff.light_radius * state.scale)
    light_data.use_shadow = True

    obj = bpy.data.objects.new(_unique_name(f"{root.name} Fire Light{label_suffix}", bpy.data.objects), light_data)
    _link_fx_object(obj, col, owner, "fire_light")
    _parent_fx_to_socket(obj, root, bone_name, attach_mat)
    obj.location = Vector((0.0, -0.07 * state.scale, 0.0))
    return obj


def _append_crossed_ribbon(
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    p_tail: Vector,
    p_head: Vector,
    half_width: float,
    mat_idx: int,
    *,
    head_v: float = 0.0,
    tail_v: float = 1.0,
) -> None:
    """Append 2 perpendicular crossed longitudinal quads from `p_tail` to `p_head`."""
    axis = p_head - p_tail
    if axis.length < 1e-6:
        return
    d = axis.normalized()
    ref = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.92 else Vector((1.0, 0.0, 0.0))
    side1 = d.cross(ref).normalized() * half_width
    side2 = d.cross(side1).normalized() * half_width

    # Quad UVs: p_tail has V = tail_v, p_head has V = head_v.
    # For bullet_tracer_seq.png, V = 0 is the bright leading bullet tip!
    quad_uvs = ((0.0, tail_v), (1.0, tail_v), (1.0, head_v), (0.0, head_v))
    for side in (side1, side2):
        _append_quad(
            verts,
            faces,
            uvs,
            mat_indices,
            p_tail - side,
            p_tail + side,
            p_head + side,
            p_head - side,
            mat_idx,
            quad_uvs=quad_uvs,
        )


def _append_zigzag_arc(
    verts: list[tuple[float, float, float]],
    faces: list[tuple[int, int, int, int]],
    uvs: list[tuple[float, float]],
    mat_indices: list[int],
    tail_dist: float,
    head_dist: float,
    half_width: float,
    mat_idx: int,
    rng: random.Random,
    *,
    segments: int = 12,
    jitter_amp: float = 0.055,
) -> list[Vector]:
    """Append a continuous seamless 3D crossed electric arc ribbon along -Y and return its spine points."""
    pts: list[Vector] = []
    for i in range(segments + 1):
        t = i / segments
        dist = tail_dist + (head_dist - tail_dist) * t
        env = math.sin(t * math.pi)
        jx = rng.uniform(-jitter_amp, jitter_amp) * env
        jz = rng.uniform(-jitter_amp, jitter_amp) * env
        pts.append(Vector((jx, -dist, jz)))

    # Continuous shared-edge ribbon (two perpendicular crossed strips) so zigzag corners have zero gaps.
    for side_vec in (Vector((half_width, 0.0, 0.0)), Vector((0.0, 0.0, half_width))):
        for i in range(segments):
            p0, p1 = pts[i], pts[i + 1]
            v0 = i / segments
            v1 = (i + 1) / segments
            quad_uvs = ((0.0, v0), (1.0, v0), (1.0, v1), (0.0, v1))
            _append_quad(
                verts,
                faces,
                uvs,
                mat_indices,
                p0 - side_vec,
                p0 + side_vec,
                p1 + side_vec,
                p1 - side_vec,
                mat_idx,
                quad_uvs=quad_uvs,
            )
    return pts


def _build_tracer_object(
    sess: Session,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    bone_name: str,
    attach_mat: Matrix,
    eff: vfx_core.WeaponVfxProfile,
    state: vfx_core.VfxState,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
    *,
    tail_dist: float,
    head_dist: float,
    opacity: float = 1.0,
    seed_offset: int = 0,
    label_suffix: str = "",
) -> tuple[bpy.types.Object, list[bpy.types.Material]]:
    """Build bullet tracer, shotgun pellet fan, AWP vapor wisp, or Zeus x27 electric arc."""
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    uvs: list[tuple[float, float]] = []
    mat_indices: list[int] = []
    materials: list[bpy.types.Material] = []

    scale = 1.0
    half_w = eff.tracer_width * 0.5
    base_strength = max(0.0, 18.0 * opacity)

    if eff.tracer_style == "taser_arc":
        rng = random.Random(state.seed * 7919 + seed_offset * 131 + 29)
        img_arc = _load_vfx_image(sess, vfx_core.TEX_TASER_ARC, owner, image_cache)
        img_spark = _load_vfx_image(sess, vfx_core.TEX_SPARK, owner, image_cache)

        mat_arc = _make_additive_material(
            f"{root.name} Zeus Arc",
            owner,
            img_arc,
            (0.32, 0.78, 1.0),
            base_strength * 1.65,
            intensity=state.intensity,
            taper_v=True,
            taper_u=True,
            v_repeat=2.8,
            desaturate=True,
        )
        mat_spark = _make_additive_material(
            f"{root.name} Zeus Arc Sparks",
            owner,
            img_spark,
            (0.45, 0.88, 1.0),
            base_strength * 1.45,
            intensity=state.intensity,
            desaturate=True,
        )
        materials = [mat_arc, mat_spark]

        # 2 intertwined finer-subdivided electric arcs + subtle blue crackle sparks along the primary arc.
        spine = _append_zigzag_arc(
            verts, faces, uvs, mat_indices, max(0.02, tail_dist), head_dist, half_w * 0.95, 0, rng, segments=22, jitter_amp=0.045 * scale
        )
        _append_zigzag_arc(
            verts, faces, uvs, mat_indices, max(0.02, tail_dist), head_dist, half_w * 0.68, 0, rng, segments=18, jitter_amp=0.072 * scale
        )
        for pt in spine[3:-2:3]:
            ang = rng.uniform(0.0, math.tau)
            sd = Vector((math.cos(ang) * 0.75, rng.uniform(-0.7, 0.1), math.sin(ang) * 0.75)).normalized()
            sl = 0.065 * scale
            sw = 0.011 * scale
            _append_crossed_ribbon(verts, faces, uvs, mat_indices, pt, pt + sd * sl, sw, 1, head_v=1.0, tail_v=0.0)
    else:
        img_tracer = _load_vfx_image(sess, vfx_core.TEX_TRACER, owner, image_cache)
        mat_tracer = _make_additive_material(
            f"{root.name} Bullet Tracer",
            owner,
            img_tracer,
            eff.tracer_color,
            base_strength * 1.35,
            intensity=state.intensity,
        )
        materials.append(mat_tracer)

        # Ensure tracer ribbon reads cleanly past muzzle flash from side & 3/4 views.
        ribbon_half_w = max(half_w * 1.25, 0.012 * scale)
        dirs = vfx_core.pellet_directions(eff.num_pellets, seed=state.seed + seed_offset)
        for d_tuple in dirs:
            d_vec = Vector(d_tuple)
            p_tail = d_vec * tail_dist
            p_head = d_vec * head_dist
            # V = 0 at leading bullet tip (p_head), V = 1 at fading tail (p_tail)!
            _append_crossed_ribbon(
                verts, faces, uvs, mat_indices, p_tail, p_head, ribbon_half_w, 0, head_v=0.0, tail_v=1.0
            )

        if eff.tracer_style == "sniper_wisp":
            img_vapor = _load_vfx_image(sess, vfx_core.TEX_VAPOR, owner, image_cache)
            mat_vapor = _make_smoke_material(
                f"{root.name} Vapor Wisp",
                owner,
                img_vapor,
                eff.smoke_color,
                min(0.85, max(0.28, eff.smoke_opacity * 1.45 * opacity)),
                intensity_mult=1.0,
                smoke_intensity_mode="fixed",
                taper_v=True,
                taper_u=True,
                v_repeat=3.0,
                self_lit=0.14,
            )
            materials.append(mat_vapor)
            vapor_tail = Vector((0.0, -0.08 * scale, 0.0))
            vapor_head = Vector((0.0, -max(head_dist, eff.tracer_length * scale), 0.0))
            _append_crossed_ribbon(
                verts,
                faces,
                uvs,
                mat_indices,
                vapor_tail,
                vapor_head,
                half_w * 2.6,
                1,
                head_v=0.0,
                tail_v=1.0,
            )

    mesh = _finalize_mesh(f"{root.name} Tracer{label_suffix}", owner, verts, faces, uvs, mat_indices, materials)
    obj = bpy.data.objects.new(_unique_name(f"{root.name} Tracer{label_suffix}", bpy.data.objects), mesh)
    obj.visible_shadow = False
    _link_fx_object(obj, col, owner, "tracer")
    _parent_fx_to_socket(obj, root, bone_name, attach_mat)
    obj.scale = (state.scale, state.scale, state.scale)
    obj["cs2rig_base_scale"] = 1.0
    return obj, materials


def _build_smoke_object(
    sess: Session,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    bone_name: str,
    attach_mat: Matrix,
    eff: vfx_core.WeaponVfxProfile,
    state: vfx_core.VfxState,
    owner: str,
    image_cache: dict[tuple[str, int], bpy.types.Image],
    *,
    opacity_scale: float = 1.0,
    seed_offset: int = 0,
    label_suffix: str = "",
) -> tuple[bpy.types.Object, list[bpy.types.Material]]:
    """Build 4 softly angled barrel-smoke cards drifting forward and upward from the muzzle."""
    rng = random.Random(state.seed * 4099 + seed_offset * 53 + 11)
    verts: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int, int]] = []
    uvs: list[tuple[float, float]] = []
    mat_indices: list[int] = []
    materials: list[bpy.types.Material] = []

    is_taser = eff.tracer_style == "taser_arc"
    base_size = eff.smoke_scale
    taser_mult = 0.42 if is_taser else 1.0
    intensity_clamped = max(0.35, min(1.6, state.intensity))
    base_opacity_at_1 = max(0.0, min(0.9, eff.smoke_opacity * opacity_scale * taser_mult))

    num_puffs = 2 if is_taser else 4
    for idx in range(num_puffs):
        img = _load_vfx_image(sess, vfx_core.TEX_SMOKE, owner, image_cache, frame=idx)
        mat = _make_smoke_material(
            f"{root.name} Barrel Smoke {idx + 1}",
            owner,
            img,
            eff.smoke_color,
            base_opacity_at_1 * (1.0 - idx * 0.14),
            intensity_mult=intensity_clamped,
            smoke_intensity_mode="clamped_barrel",
            self_lit=0.03,
        )
        materials.append(mat)

        frac = (idx + 0.4) / num_puffs
        half_s = base_size * (0.45 + 0.40 * frac)
        center = Vector(
            (
                rng.uniform(-0.025, 0.025),
                -(0.05 + 0.24 * frac),
                (0.015 + 0.08 * frac),
            )
        )
        # True 3D multi-orientation puff (side-facing Y-Z + front-facing X-Z + tilted cross) so puffs stay plush from EVERY angle.
        spin = rng.uniform(0.0, math.tau)
        for base_u, base_v in (
            (Vector((0.0, -half_s, 0.0)), Vector((0.0, 0.0, half_s))),
            (Vector((half_s, 0.0, 0.0)), Vector((0.0, 0.0, half_s))),
            (Vector((half_s * 0.72, -half_s * 0.72, 0.0)), Vector((0.0, 0.0, half_s))),
        ):
            ang = spin + rng.uniform(-0.45, 0.45)
            ca, sa = math.cos(ang), math.sin(ang)
            u = base_u * ca + base_v * sa
            v = -base_u * sa + base_v * ca
            _append_quad(verts, faces, uvs, mat_indices, center - u - v, center + u - v, center + u + v, center - u + v, idx)

    mesh = _finalize_mesh(f"{root.name} Barrel Smoke{label_suffix}", owner, verts, faces, uvs, mat_indices, materials)
    obj = bpy.data.objects.new(_unique_name(f"{root.name} Barrel Smoke{label_suffix}", bpy.data.objects), mesh)
    obj.visible_shadow = False
    _link_fx_object(obj, col, owner, "smoke")
    _parent_fx_to_socket(obj, root, bone_name, attach_mat)
    obj.scale = (state.scale, state.scale, state.scale)
    obj["cs2rig_base_scale"] = 1.0
    return obj, materials


# ---------------------------------------------------------------------------
# Real CS2 3D Shell Casing Import & Ballistic Keyframing
# ---------------------------------------------------------------------------


def _import_shell_mesh(
    context: bpy.types.Context,
    sess: Session,
    shell_model: str,
    owner: str,
) -> bpy.types.Mesh | None:
    """Return a pooled 3D CS2 shell casing Mesh datablock (0 mode switches on warm hits)."""
    if not shell_model:
        return None
    return vfx_pool.get_shell_mesh(context, sess, shell_model)


def _spawn_freeze_shells(
    context: bpy.types.Context,
    sess: Session,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    profile: vfx_core.WeaponVfxProfile,
    eff: vfx_core.WeaponVfxProfile,
    state: vfx_core.VfxState,
    owner: str,
) -> list[bpy.types.Object]:
    """Spawn 1 (or up to 3 staggered) tumbling 3D CS2 shell casings for Freeze Frame mode."""
    if not profile.shell_model or not state.shells_on:
        return []
    shell_mesh = _import_shell_mesh(context, sess, profile.shell_model, owner)
    if shell_mesh is None:
        return []

    created: list[bpy.types.Object] = []
    n_shells = min(max(1, state.burst_count), 3)
    try:
        for idx in range(n_shells):
            barrel = (idx % 2) if profile.dual_wield else 0
            sock_name = vfx_core.shell_socket_name(profile, barrel=barrel)
            resolved = _resolve_socket(sess, root, sock_name) if sock_name else None
            if resolved is None:
                continue
            pt, attach_mat = resolved
            world_mat = _live_socket_world_matrix(root, pt.parent_bone, attach_mat)
            origin = world_mat.translation
            eject_dir = (world_mat.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized()
            up_dir = (world_mat.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()

            age_s = 0.04 + state.shot_phase * 0.28 + idx * 0.09
            kfs = vfx_core.simulate_shell_trajectory(
                (origin.x, origin.y, origin.z),
                (eject_dir.x, eject_dir.y, eject_dir.z),
                (up_dir.x, up_dir.y, up_dir.z),
                speed=eff.shell_speed,
                spin_rad_s=eff.shell_spin,
                duration_s=max(0.5, age_s + 0.1),
                fps=60.0,
                start_frame=1,
                floor_z=state.floor_z,
                seed=state.seed + idx * 31,
            )
            kf = min(kfs, key=lambda k: abs(k.time_s - age_s))

            shell_obj = bpy.data.objects.new(_unique_name(f"{root.name} Shell {idx + 1}", bpy.data.objects), shell_mesh)
            _link_fx_object(shell_obj, col, owner, "shell")
            base_q = world_mat.to_3x3().to_quaternion()
            tumble_q = Euler(kf.rotation_euler, "XYZ").to_quaternion()
            shell_obj.location = Vector(kf.position)
            shell_obj.rotation_euler = (base_q @ tumble_q).to_euler("XYZ")
            shell_obj.scale = (state.scale, state.scale, state.scale)
            created.append(shell_obj)
    finally:
        shell_mesh.use_fake_user = False
        if shell_mesh.users == 0:
            bpy.data.meshes.remove(shell_mesh)
    return created


def _spawn_burst_shells(
    context: bpy.types.Context,
    sess: Session,
    col: bpy.types.Collection,
    root: bpy.types.Object,
    profile: vfx_core.WeaponVfxProfile,
    eff: vfx_core.WeaponVfxProfile,
    state: vfx_core.VfxState,
    events: list[vfx_core.ShotEvent],
    fps: float,
    owner: str,
) -> list[bpy.types.Object]:
    """Spawn 1 keyframed tumbling 3D shell casing per ShotEvent (sharing ONE mesh datablock)."""
    if not profile.shell_model or not state.shells_on or not events:
        return []
    shell_mesh = _import_shell_mesh(context, sess, profile.shell_model, owner)
    if shell_mesh is None:
        return []

    created: list[bpy.types.Object] = []
    prev_frame = context.scene.frame_current
    prev_subframe = context.scene.frame_subframe
    try:
        for ev in events[:_MAX_BURST_SHELLS]:
            sock_name = vfx_core.shell_socket_name(profile, barrel=ev.barrel)
            resolved = _resolve_socket(sess, root, sock_name) if sock_name else None
            if resolved is None:
                continue
            pt, attach_mat = resolved
            start_frame = int(round(_ev_frame(ev)))
            # Evaluate the weapon's live pose/world matrix at this exact shot frame so moving rigs never drift.
            context.scene.frame_set(start_frame)
            world_mat = _live_socket_world_matrix(root, pt.parent_bone, attach_mat)
            origin = world_mat.translation
            eject_dir = (world_mat.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized()
            up_dir = (world_mat.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()

            kfs = vfx_core.simulate_shell_trajectory(
                (origin.x, origin.y, origin.z),
                (eject_dir.x, eject_dir.y, eject_dir.z),
                (up_dir.x, up_dir.y, up_dir.z),
                speed=eff.shell_speed,
                spin_rad_s=eff.shell_spin,
                duration_s=1.4,
                fps=fps,
                start_frame=start_frame,
                floor_z=state.floor_z,
                seed=state.seed + ev.index * 31,
            )

            shell_obj = bpy.data.objects.new(
                _unique_name(f"{root.name} Shell {ev.index + 1}", bpy.data.objects),
                shell_mesh,
            )
            _link_fx_object(shell_obj, col, owner, "shell")
            shell_obj.scale = (state.scale, state.scale, state.scale)

            # Visibility: hidden before fire_frame, visible from fire_frame onward (CONSTANT).
            shell_obj.hide_viewport = True
            shell_obj.hide_render = True
            shell_obj.keyframe_insert("hide_viewport", frame=start_frame - 1)
            shell_obj.keyframe_insert("hide_render", frame=start_frame - 1)
            shell_obj.hide_viewport = False
            shell_obj.hide_render = False
            shell_obj.keyframe_insert("hide_viewport", frame=start_frame)
            shell_obj.keyframe_insert("hide_render", frame=start_frame)

            base_q = world_mat.to_3x3().to_quaternion()
            for kf in kfs:
                shell_obj.location = Vector(kf.position)
                tumble_q = Euler(kf.rotation_euler, "XYZ").to_quaternion()
                shell_obj.rotation_euler = (base_q @ tumble_q).to_euler("XYZ")
                shell_obj.keyframe_insert("location", frame=kf.frame)
                shell_obj.keyframe_insert("rotation_euler", frame=kf.frame)

            _set_constant_interpolation(shell_obj, {"hide_viewport", "hide_render"})
            _tag_action(shell_obj, owner)
            created.append(shell_obj)
    finally:
        context.scene.frame_set(prev_frame, subframe=prev_subframe)
        shell_mesh.use_fake_user = False
        if shell_mesh.users == 0:
            bpy.data.meshes.remove(shell_mesh)
    return created


# ---------------------------------------------------------------------------
# Burst Animation Keyframers (Muzzle Flash, Fire Light, Tracer, Smoke)
# ---------------------------------------------------------------------------


def _keyframe_burst_muzzle(
    obj: bpy.types.Object,
    materials: list[bpy.types.Material],
    events: list,
    fps: float,
    owner: str,
) -> None:
    """Keyframe muzzle flash visibility and emission strength across all shot events for this barrel."""
    if not events:
        return
    dur_frames = max(2, int(math.ceil(0.065 * fps)) + 1)
    first_f = int(math.floor(_ev_frame(events[0])))
    last_f = int(math.ceil(_ev_frame(events[-1]))) + dur_frames + 1

    base_strengths = []
    for mat in materials:
        em_base = mat.node_tree.nodes.get(_EMISSION_BASE_NODE_NAME) if mat.node_tree else None
        base_strengths.append((mat, em_base, float(em_base.outputs[0].default_value) if em_base else 0.0))

    prev_vis = None
    for frame in range(first_f - 1, last_f + 1):
        env = max(vfx_core.flash_envelope((frame - _ev_frame(ev)) / fps) for ev in events)
        vis = env > 1e-4
        if vis != prev_vis or frame in (first_f - 1, last_f):
            obj.hide_viewport = not vis
            obj.hide_render = not vis
            obj.keyframe_insert("hide_viewport", frame=frame)
            obj.keyframe_insert("hide_render", frame=frame)
            prev_vis = vis
        for mat, em_base, base_s in base_strengths:
            if em_base is not None:
                em_base.outputs[0].default_value = base_s * env
                em_base.outputs[0].keyframe_insert("default_value", frame=frame)

    _set_constant_interpolation(obj, {"hide_viewport", "hide_render"})
    _tag_action(obj, owner)
    for mat, _em, _base_s in base_strengths:
        if mat.node_tree is not None:
            _tag_action(mat.node_tree, owner)


def _keyframe_burst_light(
    light_obj: bpy.types.Object,
    events: list,
    base_power: float,
    fps: float,
    owner: str,
) -> None:
    if not events or light_obj.data is None:
        return
    dur_frames = max(3, int(math.ceil(0.085 * fps)) + 1)
    first_f = int(math.floor(_ev_frame(events[0])))
    last_f = int(math.ceil(_ev_frame(events[-1]))) + dur_frames + 1

    for frame in range(first_f - 1, last_f + 1):
        env = max(vfx_core.light_envelope((frame - _ev_frame(ev)) / fps) for ev in events)
        light_obj.data.energy = max(0.0, base_power * env)
        light_obj.data.keyframe_insert("energy", frame=frame)

    _tag_action(light_obj.data, owner)


def _keyframe_burst_smoke(
    smoke_obj: bpy.types.Object,
    materials: list[bpy.types.Material],
    events: list,
    fps: float,
    owner: str,
) -> None:
    if not events:
        return
    smoke_dur = 0.78 if len(events) > 3 else 0.60
    dur_frames = max(6, int(math.ceil(smoke_dur * fps)) + 2)
    first_f = int(math.floor(_ev_frame(events[0])))
    last_f = int(math.ceil(_ev_frame(events[-1]))) + dur_frames + 1

    base_ops = []
    for mat in materials:
        op_node = mat.node_tree.nodes.get(_OPACITY_NODE_NAME) if mat.node_tree else None
        base_ops.append((mat, op_node, float(op_node.outputs[0].default_value) if op_node else 0.0))

    smoke_obj.hide_viewport = True
    smoke_obj.hide_render = True
    smoke_obj.keyframe_insert("hide_viewport", frame=first_f - 1)
    smoke_obj.keyframe_insert("hide_render", frame=first_f - 1)
    smoke_obj.hide_viewport = False
    smoke_obj.hide_render = False
    smoke_obj.keyframe_insert("hide_viewport", frame=first_f)
    smoke_obj.keyframe_insert("hide_render", frame=first_f)
    smoke_obj.hide_viewport = True
    smoke_obj.hide_render = True
    smoke_obj.keyframe_insert("hide_viewport", frame=last_f)
    smoke_obj.keyframe_insert("hide_render", frame=last_f)
    _set_constant_interpolation(smoke_obj, {"hide_viewport", "hide_render"})
    _tag_action(smoke_obj, owner)

    step = 2 if (last_f - first_f) > 40 else 1
    sample_frames = sorted(set(range(first_f - 1, last_f + 1, step)) | {first_f - 1, first_f, last_f})
    for frame in sample_frames:
        # Progressive barrel smoke buildup across sustained full-auto fire, clamped for clean translucency.
        peak_env = 0.0
        accum_env = 0.0
        for ev in events:
            age_s = (frame - _ev_frame(ev)) / fps
            if age_s < 0.0:
                continue
            e = vfx_core.smoke_envelope(age_s, duration_s=smoke_dur)
            if e > peak_env:
                peak_env = e
            if e > 0.0:
                accum_env += e * 0.42
        env = min(1.85, max(peak_env, accum_env))
        for mat, op_node, base_o in base_ops:
            if op_node is not None:
                op_node.outputs[0].default_value = min(0.95, base_o * env)
                op_node.outputs[0].keyframe_insert("default_value", frame=frame)

    for mat, _op, _base_o in base_ops:
        if mat.node_tree is not None:
            _tag_action(mat.node_tree, owner)


def _keyframe_burst_tracer(
    tracer_obj: bpy.types.Object,
    ev,
    eff: vfx_core.WeaponVfxProfile,
    fps: float,
    owner: str,
) -> None:
    """Animate one tracer flying along -Y for `ev`, visible only during its flight."""
    start_f = int(round(_ev_frame(ev)))
    flight_frames = max(3, int(round(0.10 * fps)))
    end_f = start_f + flight_frames

    tracer_obj.hide_viewport = True
    tracer_obj.hide_render = True
    tracer_obj.keyframe_insert("hide_viewport", frame=start_f - 1)
    tracer_obj.keyframe_insert("hide_render", frame=start_f - 1)
    tracer_obj.hide_viewport = False
    tracer_obj.hide_render = False
    tracer_obj.keyframe_insert("hide_viewport", frame=start_f)
    tracer_obj.keyframe_insert("hide_render", frame=start_f)
    tracer_obj.hide_viewport = True
    tracer_obj.hide_render = True
    tracer_obj.keyframe_insert("hide_viewport", frame=end_f + 1)
    tracer_obj.keyframe_insert("hide_render", frame=end_f + 1)

    if eff.tracer_style != "taser_arc":
        travel = 10.0 if eff.tracer_style != "sniper_wisp" else 6.0
        tracer_obj.location = Vector((0.0, 0.0, 0.0))
        tracer_obj.keyframe_insert("location", frame=start_f)
        tracer_obj.location = Vector((0.0, -travel, 0.0))
        tracer_obj.keyframe_insert("location", frame=end_f)

    _set_constant_interpolation(tracer_obj, {"hide_viewport", "hide_render"})
    _tag_action(tracer_obj, owner)


def _is_recoil_track(track: bpy.types.NlaTrack) -> bool:
    if track.name == VFX_RECOIL_TRACK_NAME or track.name.startswith(VFX_RECOIL_TRACK_NAME + "."):
        return True
    return any(
        strip.action is not None and VFX_RECOIL_ACTION_PROP in strip.action.keys()
        for strip in track.strips
    )


def _keyframe_burst_recoil(
    root: bpy.types.Object,
    events: list[vfx_core.RpmShotEvent],
    eff: vfx_core.WeaponVfxProfile,
    fps: float,
    owner: str,
) -> None:
    """Keyframe procedural recoil kickback & muzzle climb on a dedicated isolated NLA track.

    Always isolates `delta_location` and `delta_rotation_euler` keyframes inside a
    dedicated `VFX_RECOIL_ACTION_PROP` action mounted on a `"CS2 Rigs Recoil"` NLA
    track so shared weapon clip actions (e.g. `reload_ak (ak47)`) are never mutated.
    """
    _clear_recoil_kick(root, owner)
    samples = vfx_core.recoil_curve_samples(events, cycle_time=eff.cycle_time, fps=fps)
    if not samples:
        return

    anim = root.animation_data or root.animation_data_create()
    prev_action = anim.action
    prev_slot = getattr(anim, "action_slot", None) if prev_action is not None else None

    recoil_act = bpy.data.actions.new(_unique_name(f"CS2 VFX Recoil {owner[:6]}", bpy.data.actions))
    recoil_act[VFX_RECOIL_ACTION_PROP] = owner
    recoil_act[VFX_OWNER_PROP] = owner
    recoil_act.use_fake_user = False

    recoil_slot = None
    if hasattr(recoil_act, "slots"):
        recoil_slot = recoil_act.slots.new(id_type="OBJECT", name=root.name)

    try:
        anim.action = recoil_act
        if recoil_slot is not None and hasattr(anim, "action_slot"):
            anim.action_slot = recoil_slot
        for frame, pitch_rad, yaw_rad, kick_y_m in samples:
            root.delta_location = Vector((0.0, kick_y_m, 0.0))
            root.delta_rotation_euler = Euler((-pitch_rad, 0.0, yaw_rad), "XYZ")
            root.keyframe_insert("delta_location", frame=frame)
            root.keyframe_insert("delta_rotation_euler", frame=frame)
    finally:
        anim.action = prev_action
        if prev_action is not None and prev_slot is not None and hasattr(anim, "action_slot"):
            try:
                anim.action_slot = prev_slot
            except (TypeError, ValueError, RuntimeError):
                pass
        root.delta_location = Vector((0.0, 0.0, 0.0))
        root.delta_rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")

    f_start, f_end = recoil_act.frame_range
    recoil_act.use_frame_range = True
    recoil_act.frame_start = float(f_start)
    recoil_act.frame_end = float(f_end)

    anim.use_nla = True
    track = anim.nla_tracks.new()
    track.name = VFX_RECOIL_TRACK_NAME
    strip = track.strips.new(VFX_RECOIL_TRACK_NAME, int(round(f_start)), recoil_act)
    if recoil_slot is not None and hasattr(strip, "action_slot"):
        try:
            strip.action_slot = recoil_slot
        except (TypeError, ValueError, RuntimeError):
            pass
    strip.action_frame_start = float(f_start)
    strip.action_frame_end = max(float(f_start) + 1.0, float(f_end))
    strip.frame_start = float(f_start)
    strip.frame_end = max(float(f_start) + 1.0, float(f_end))
    strip.blend_type = "REPLACE"
    strip.extrapolation = "NOTHING"
    strip.use_animated_influence = False
    strip.influence = 1.0

    root[VFX_RECOIL_PROP] = owner


def _clear_recoil_kick(root: bpy.types.Object, owner: str) -> bool:
    """Remove any dedicated procedural recoil NLA track/action from `root` and zero its deltas cleanly."""
    had_recoil = VFX_RECOIL_PROP in root.keys()
    anim = root.animation_data
    discarded: list[bpy.types.Action] = []

    if anim is not None:
        for track in [t for t in list(anim.nla_tracks) if _is_recoil_track(t)]:
            had_recoil = True
            for strip in list(track.strips):
                if strip.action is not None:
                    discarded.append(strip.action)
            anim.nla_tracks.remove(track)

        act = anim.action
        if act is not None and (
            act.get(VFX_RECOIL_ACTION_PROP) == owner or VFX_RECOIL_ACTION_PROP in act.keys()
        ):
            had_recoil = True
            discarded.append(act)
            anim.action = None

    for act in list(bpy.data.actions):
        if act.get(VFX_RECOIL_ACTION_PROP) == owner and act not in discarded:
            discarded.append(act)

    for act in discarded:
        try:
            if act.users == 0:
                bpy.data.actions.remove(act)
        except ReferenceError:
            pass

    if had_recoil:
        root.delta_location = Vector((0.0, 0.0, 0.0))
        root.delta_rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
        if VFX_RECOIL_PROP in root.keys():
            del root[VFX_RECOIL_PROP]
    return had_recoil


# ---------------------------------------------------------------------------
# Public Runtime API: apply_fx, remove_fx, sync_fire_frame
# ---------------------------------------------------------------------------


def remove_fx(target: bpy.types.Object | None) -> bool:
    """Remove all Combat VFX owned by `target`'s weapon root, leaving 0 orphan datablocks."""
    root = importer.weapon_root(target) if target is not None else None
    if root is None:
        return False

    owner = _owner(root)
    objects = _owned_objects(owner)
    collections = {col for col in bpy.data.collections if col.get(VFX_OWNER_PROP) == owner}
    collections.update(col for obj in objects for col in obj.users_collection if col.get(VFX_OWNER_PROP) == owner)

    had_recoil = _clear_recoil_kick(root, owner)
    had_anything = bool(objects or collections or had_recoil or VFX_STATE_PROP in root.keys())

    # Collect directly referenced datablocks before deleting objects so duplicated Shift+D
    # datablocks (whose VFX_OWNER_PROP may still point at the original owner) also clean up with 0 leaks.
    direct_meshes: set[bpy.types.Mesh] = set()
    direct_lights: set[bpy.types.Light] = set()
    direct_materials: set[bpy.types.Material] = set()
    direct_images: set[bpy.types.Image] = set()
    direct_node_groups: set[bpy.types.NodeTree] = set()
    direct_actions: set[bpy.types.Action] = set()

    for obj in objects:
        if obj.animation_data is not None and obj.animation_data.action is not None:
            direct_actions.add(obj.animation_data.action)
        data = obj.data
        if isinstance(data, bpy.types.Mesh):
            direct_meshes.add(data)
            if data.animation_data is not None and data.animation_data.action is not None:
                direct_actions.add(data.animation_data.action)
            for mat in data.materials:
                if mat is None:
                    continue
                direct_materials.add(mat)
                if mat.node_tree is not None:
                    if mat.node_tree.animation_data is not None and mat.node_tree.animation_data.action is not None:
                        direct_actions.add(mat.node_tree.animation_data.action)
                    for node in mat.node_tree.nodes:
                        if node.type == "TEX_IMAGE" and node.image is not None:
                            direct_images.add(node.image)
                        elif node.type == "GROUP" and node.node_tree is not None:
                            direct_node_groups.add(node.node_tree)
        elif isinstance(data, bpy.types.Light):
            direct_lights.add(data)
            if data.animation_data is not None and data.animation_data.action is not None:
                direct_actions.add(data.animation_data.action)

    # Unlink and remove owned objects first so datablock user counts drop to 0.
    for obj in objects:
        bpy.data.objects.remove(obj, do_unlink=True)

    # Remove owned collections (only when owned by `owner`, empty, and not a scene root).
    scene_roots = {sc.collection for sc in bpy.data.scenes}
    for col in collections:
        if col not in scene_roots and not col.objects and not col.children:
            try:
                bpy.data.collections.remove(col)
            except ReferenceError:
                pass

    # Remove 0-user meshes, lights, materials, node_groups, images, and actions (both owner-tagged and directly referenced).
    for mesh in list(direct_meshes | {m for m in bpy.data.meshes if m.get(VFX_OWNER_PROP) == owner}):
        try:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        except ReferenceError:
            pass
    for light in list(direct_lights | {l for l in bpy.data.lights if l.get(VFX_OWNER_PROP) == owner}):
        try:
            if light.users == 0:
                bpy.data.lights.remove(light)
        except ReferenceError:
            pass
    for mat in list(direct_materials | {m for m in bpy.data.materials if m.get(VFX_OWNER_PROP) == owner}):
        try:
            if mat.users == 0:
                bpy.data.materials.remove(mat)
        except ReferenceError:
            pass
    for ng in list(direct_node_groups | {g for g in bpy.data.node_groups if g.get(VFX_OWNER_PROP) == owner}):
        try:
            if ng.users == 0:
                bpy.data.node_groups.remove(ng)
        except ReferenceError:
            pass
    for img in list(direct_images | {i for i in bpy.data.images if i.get(VFX_OWNER_PROP) == owner}):
        try:
            if img.users == 0:
                bpy.data.images.remove(img)
        except ReferenceError:
            pass
    for action in list(direct_actions | {a for a in bpy.data.actions if a.get(VFX_OWNER_PROP) == owner}):
        try:
            if action.users == 0:
                bpy.data.actions.remove(action)
        except ReferenceError:
            pass

    vfx_pool.purge_unused_pool_datablocks()

    if VFX_STATE_PROP in root.keys():
        del root[VFX_STATE_PROP]
    return had_anything


remove = remove_fx


def _can_fast_update(
    old_state: vfx_core.VfxState | None,
    new_state: vfx_core.VfxState,
    profile: vfx_core.WeaponVfxProfile,
    owned: list[bpy.types.Object],
) -> bool:
    """True when live `intensity`/`scale` updates can mutate existing FX datablocks with zero rebuild."""
    if old_state is None or not owned:
        return False
    if (
        old_state.weapon_key != new_state.weapon_key
        or old_state.mode != new_state.mode
        or old_state.suppressed != new_state.suppressed
        or old_state.muzzle_on != new_state.muzzle_on
        or old_state.light_on != new_state.light_on
        or old_state.shells_on != new_state.shells_on
        or old_state.tracer_on != new_state.tracer_on
        or old_state.smoke_on != new_state.smoke_on
        or old_state.fire_frame != new_state.fire_frame
        or old_state.burst_count != new_state.burst_count
        or old_state.fire_mode != new_state.fire_mode
        or old_state.recoil_kick != new_state.recoil_kick
        or old_state.tracer_every != new_state.tracer_every
        or old_state.seed != new_state.seed
        or abs(old_state.floor_z - new_state.floor_z) > 1e-6
    ):
        return False
    if new_state.mode == MODE_FREEZE and abs(old_state.shot_phase - new_state.shot_phase) > 1e-6:
        return False
    if (
        new_state.mode == MODE_BURST
        and new_state.light_on
        and abs(old_state.intensity - new_state.intensity) > 1e-6
        and old_state.intensity <= 1e-6
    ):
        return False

    parts_present = {str(obj.get(VFX_PART_PROP, "")) for obj in owned}
    if new_state.muzzle_on and "muzzle_flash" not in parts_present:
        return False
    if new_state.light_on and "fire_light" not in parts_present:
        return False
    if new_state.shells_on and profile.shell_model and "shell" not in parts_present:
        return False
    if new_state.tracer_on and "tracer" not in parts_present:
        return False
    if new_state.smoke_on and "smoke" not in parts_present:
        return False
    return True


def _fast_update_fx(
    old_state: vfx_core.VfxState,
    new_state: vfx_core.VfxState,
    owned: list[bpy.types.Object],
    frame_current: float = 1.0,
) -> None:
    """In-place live update of Combat VFX intensity & scale with zero object/mesh teardown."""
    new_int = max(0.0, float(new_state.intensity))
    new_scale = float(new_state.scale)
    clamped_smoke_int = max(0.35, min(1.6, new_int))
    int_ratio = (new_int / old_state.intensity) if old_state.intensity > 1e-6 else 1.0
    int_changed = abs(old_state.intensity - new_int) > 1e-6
    scale_changed = abs(old_state.scale - new_scale) > 1e-6

    seen_mats: set[bpy.types.Material] = set()
    for obj in owned:
        part = str(obj.get(VFX_PART_PROP, ""))
        if part in ("muzzle_flash", "smoke", "tracer", "shell"):
            if scale_changed:
                obj.scale = (new_scale, new_scale, new_scale)
            if int_changed and isinstance(obj.data, bpy.types.Mesh):
                for mat in obj.data.materials:
                    if mat is None or mat in seen_mats or mat.node_tree is None:
                        continue
                    seen_mats.add(mat)
                    mult = mat.node_tree.nodes.get(_INTENSITY_MULT_NODE_NAME)
                    if mult is None:
                        continue
                    smoke_mode = mat.get("cs2rig_smoke_intensity_mode")
                    if smoke_mode == "clamped_barrel":
                        mult.inputs[1].default_value = clamped_smoke_int
                    elif smoke_mode == "fixed":
                        continue
                    elif mat.get("cs2rig_intensity_driven", True):
                        mult.inputs[1].default_value = new_int
        elif part == "fire_light" and isinstance(obj.data, bpy.types.Light):
            light = obj.data
            if scale_changed:
                obj.location = Vector((0.0, -0.07 * new_scale, 0.0))
                base_r = light.get("cs2rig_base_radius")
                if base_r is not None:
                    light.shadow_soft_size = max(0.01, float(base_r) * new_scale)
            if int_changed:
                if new_state.mode == MODE_FREEZE:
                    base_e = light.get("cs2rig_base_energy")
                    if base_e is not None:
                        light.energy = max(0.0, float(base_e) * new_int)
                else:
                    anim = light.animation_data
                    action = anim.action if anim is not None else None
                    if action is not None:
                        for fc in _iter_action_fcurves(action):
                            if fc.data_path == "energy":
                                for kp in fc.keyframe_points:
                                    kp.co.y *= int_ratio
                                    kp.handle_left.y *= int_ratio
                                    kp.handle_right.y *= int_ratio
                                fc.update()
                                light.energy = max(0.0, float(fc.evaluate(frame_current)))
                        light.update_tag()
                    else:
                        base_e = light.get("cs2rig_base_energy")
                        if base_e is not None:
                            light.energy = max(0.0, float(base_e) * new_int)


def apply_fx(
    context: bpy.types.Context,
    sess: Session,
    target: bpy.types.Object,
    state: vfx_core.VfxState,
) -> vfx_core.VfxState:
    """Build or update Combat VFX on `target` according to `state`. Returns the persisted state."""
    root = importer.weapon_root(target)
    if root is None:
        raise RuntimeError("Select a held or standalone weapon first.")
    if importer.is_holstered_weapon(root):
        raise RuntimeError("Combat VFX is only available on held or standalone firearms (not holstered weapons).")

    wkey = importer.weapon_key(root) or state.weapon_key
    if not is_firearm(wkey):
        raise RuntimeError(f"Combat VFX is only available for firearms and Zeus x27 (not '{wkey}').")

    profile = sess.vfx_profile(wkey)
    eff = vfx_core.effective_profile(profile, state.suppressed)
    owner = _owner(root)
    persisted = vfx_core.VfxState.from_json(state.to_json(), fallback_weapon=wkey)

    # Zero-rebuild live slider fast path for intensity & scale!
    old_state = fx_state(root)
    owned = _owned_objects(owner)
    if _can_fast_update(old_state, persisted, profile, owned):
        _fast_update_fx(old_state, persisted, owned, frame_current=float(context.scene.frame_current))
        root[VFX_STATE_PROP] = persisted.to_json()
        return persisted

    # Cleanly remove any previous FX for this weapon before rebuilding.
    remove_fx(root)

    # Ensure Cycles has enough transparent bounces for layered VFX cards (zero dark clipping!).
    if hasattr(context.scene, "cycles") and context.scene.cycles.transparent_max_bounces < 24:
        context.scene.cycles.transparent_max_bounces = 24

    # Ensure evaluated pose matrices are up-to-date before reading live sockets.
    context.view_layer.update()

    col = _fx_collection(context, root, owner)
    image_cache: dict[tuple[str, int], bpy.types.Image] = {}
    fps = _scene_fps(context.scene)

    if state.mode == MODE_FREEZE:
        # Primary barrel (or both barrels for Dual Berettas when burst_count > 1).
        barrels = [0, 1] if (profile.dual_wield and state.burst_count > 1) else [0]
        # Keep flash punchy in freeze mode even as shot_phase advances for shell/tracer placement.
        flash_env = max(0.35, vfx_core.flash_envelope(state.shot_phase * 0.045))
        light_env = max(0.40, vfx_core.light_envelope(state.shot_phase * 0.055))

        for barrel in barrels:
            suffix = f" B{barrel + 1}" if len(barrels) > 1 else ""
            sock_name = vfx_core.muzzle_socket_name(profile, state.suppressed, barrel=barrel)
            resolved = _resolve_socket(sess, root, sock_name)
            if resolved is not None:
                pt, attach_mat = resolved
                if state.muzzle_on:
                    _build_muzzle_flash_object(
                        sess,
                        col,
                        root,
                        pt.parent_bone,
                        attach_mat,
                        eff,
                        state,
                        owner,
                        image_cache,
                        env_factor=flash_env,
                        seed_offset=barrel,
                        label_suffix=suffix,
                    )
                if state.light_on:
                    _build_fire_light_object(
                        col,
                        root,
                        pt.parent_bone,
                        attach_mat,
                        eff,
                        state,
                        owner,
                        env_factor=light_env,
                        label_suffix=suffix,
                    )
                if state.tracer_on:
                    t_tail, t_head, t_op = vfx_core.freeze_tracer_span(
                        state.shot_phase,
                        eff.tracer_length,
                        taser=(eff.tracer_style == "taser_arc"),
                    )
                    _build_tracer_object(
                        sess,
                        col,
                        root,
                        pt.parent_bone,
                        attach_mat,
                        eff,
                        state,
                        owner,
                        image_cache,
                        tail_dist=t_tail,
                        head_dist=t_head,
                        opacity=t_op,
                        seed_offset=barrel,
                        label_suffix=suffix,
                    )
                if state.smoke_on:
                    _build_smoke_object(
                        sess,
                        col,
                        root,
                        pt.parent_bone,
                        attach_mat,
                        eff,
                        state,
                        owner,
                        image_cache,
                        seed_offset=barrel,
                        label_suffix=suffix,
                    )

        _spawn_freeze_shells(context, sess, col, root, profile, eff, state, owner)

    else:
        # Animated Burst mode (RPM-Synced Full-Auto / Burst Firing Engine).
        burst_n = max(1, min(_MAX_BURST_SHELLS, int(state.burst_count)))
        events = vfx_core.build_rpm_burst_plan(
            eff,
            start_frame=float(state.fire_frame),
            fps=fps,
            fire_mode=state.fire_mode,
            shots=burst_n,
            tracer_every=state.tracer_every,
            seed=state.seed,
        )
        if state.recoil_kick:
            _keyframe_burst_recoil(root, events, eff, fps, owner)

        barrels_used = sorted({ev.barrel for ev in events})
        for barrel in barrels_used:
            barrel_events = [ev for ev in events if ev.barrel == barrel]
            suffix = f" B{barrel + 1}" if len(barrels_used) > 1 else ""
            sock_name = vfx_core.muzzle_socket_name(profile, state.suppressed, barrel=barrel)
            resolved = _resolve_socket(sess, root, sock_name)
            if resolved is None:
                continue
            pt, attach_mat = resolved

            if state.muzzle_on:
                flash_obj, flash_mats = _build_muzzle_flash_object(
                    sess,
                    col,
                    root,
                    pt.parent_bone,
                    attach_mat,
                    eff,
                    state,
                    owner,
                    image_cache,
                    env_factor=1.0,
                    seed_offset=barrel,
                    label_suffix=suffix,
                )
                _keyframe_burst_muzzle(flash_obj, flash_mats, barrel_events, fps, owner)

            if state.light_on:
                light_obj = _build_fire_light_object(
                    col,
                    root,
                    pt.parent_bone,
                    attach_mat,
                    eff,
                    state,
                    owner,
                    env_factor=1.0,
                    label_suffix=suffix,
                )
                _keyframe_burst_light(light_obj, barrel_events, eff.light_power * state.intensity, fps, owner)

            if state.smoke_on:
                smoke_obj, smoke_mats = _build_smoke_object(
                    sess,
                    col,
                    root,
                    pt.parent_bone,
                    attach_mat,
                    eff,
                    state,
                    owner,
                    image_cache,
                    seed_offset=barrel,
                    label_suffix=suffix,
                )
                _keyframe_burst_smoke(smoke_obj, smoke_mats, barrel_events, fps, owner)

            if state.tracer_on:
                for ev in barrel_events:
                    if not ev.has_tracer:
                        continue
                    t_tail = 0.05
                    t_head = t_tail + eff.tracer_length
                    tracer_obj, _tmats = _build_tracer_object(
                        sess,
                        col,
                        root,
                        pt.parent_bone,
                        attach_mat,
                        eff,
                        state,
                        owner,
                        image_cache,
                        tail_dist=t_tail,
                        head_dist=t_head,
                        opacity=1.0,
                        seed_offset=ev.index,
                        label_suffix=f" S{ev.index + 1}",
                    )
                    _keyframe_burst_tracer(tracer_obj, ev, eff, fps, owner)

        _spawn_burst_shells(context, sess, col, root, profile, eff, state, events, fps, owner)
        # Re-evaluate active playhead so recoil deltas and FX visibility match current frame.
        context.scene.frame_set(context.scene.frame_current, subframe=context.scene.frame_subframe)

    vfx_pool.sync_vfx_asset_library(sess)
    root[VFX_STATE_PROP] = persisted.to_json()
    return persisted


def apply_rpm_burst(
    context: bpy.types.Context,
    sess: Session,
    root: bpy.types.Object,
    *,
    fire_mode: str = vfx_core.FIRE_MODE_FULL_AUTO,
    shots: int | None = 10,
    start_frame: int | None = None,
    recoil_kick: bool = True,
    tracer_every: int = 0,
    extend_scene: bool = True,
    floor_z: float | None = None,
    intensity: float | None = None,
    scale: float | None = None,
    seed: int | None = None,
) -> vfx_core.VfxState:
    """Apply an RPM-synced burst or full-auto spray starting at `start_frame` (default current frame)."""
    weapon_root = importer.weapon_root(root)
    if weapon_root is None:
        raise RuntimeError("Select a held or standalone weapon first.")
    if importer.is_holstered_weapon(weapon_root):
        raise RuntimeError("Combat VFX is only available on held or standalone firearms (not holstered weapons).")

    wkey = importer.weapon_key(weapon_root)
    if not is_firearm(wkey):
        raise RuntimeError(f"Combat VFX is only available for firearms and Zeus x27 (not '{wkey}').")

    profile = sess.vfx_profile(wkey)
    fire_frame = max(1, int(start_frame)) if start_frame is not None else max(1, int(context.scene.frame_current))
    burst_n = vfx_core.default_shots_for_mode(fire_mode) if shots is None else int(shots)
    burst_n = max(1, min(_MAX_BURST_SHELLS, burst_n))

    existing = fx_state(weapon_root)
    base = existing if existing is not None else vfx_core.default_state(profile, fire_frame=fire_frame, preset="burst")
    state = dc_replace(
        base,
        weapon_key=wkey,
        mode=MODE_BURST,
        fire_frame=fire_frame,
        burst_count=burst_n,
        fire_mode=fire_mode,
        recoil_kick=bool(recoil_kick),
        tracer_every=max(0, min(_MAX_BURST_SHELLS, int(tracer_every))),
        floor_z=float(floor_z) if floor_z is not None else base.floor_z,
        intensity=float(intensity) if intensity is not None else base.intensity,
        scale=float(scale) if scale is not None else base.scale,
        seed=int(seed) if seed is not None else base.seed,
    )
    persisted = apply_fx(context, sess, weapon_root, state)

    if extend_scene:
        fps = _scene_fps(context.scene)
        plan = vfx_core.build_rpm_burst_plan(
            profile,
            start_frame=float(fire_frame),
            fps=fps,
            fire_mode=fire_mode,
            shots=burst_n,
            tracer_every=persisted.tracer_every,
            seed=persisted.seed,
        )
        if plan:
            tail_frames = max(15, int(math.ceil(0.85 * fps)))
            needed_end = int(math.ceil(plan[-1].frame)) + tail_frames
            if context.scene.frame_end < needed_end:
                context.scene.frame_end = needed_end
    return persisted


def sync_fire_frame(context: bpy.types.Context, target: bpy.types.Object | None) -> int:
    """Detect the earliest shooting clip start frame on the active agent/weapon, or current scene frame."""
    entries: list[tuple[str, float, float]] = []
    root = importer.weapon_root(target) if target is not None else None
    agent = targets.agent_above(root) if root is not None else importer.find_character_rig(context)

    for obj in (root, agent):
        if obj is None or obj.animation_data is None:
            continue
        anim = obj.animation_data
        if anim.action is not None:
            name = str(anim.action.get(importer.CLIP_KEY_PROP, "") or anim.action.name)
            start, end = anim.action.frame_range
            entries.append((name, float(start), float(end)))
        for track in getattr(anim, "nla_tracks", ()):
            for strip in getattr(track, "strips", ()):
                act = getattr(strip, "action", None)
                name = str((act.get(importer.CLIP_KEY_PROP, "") if act is not None else "") or strip.name)
                entries.append((name, float(strip.frame_start), float(strip.frame_end)))

    frames = vfx_core.detect_fire_frames(entries)
    if frames:
        return max(1, frames[0])
    return max(1, int(context.scene.frame_current))
