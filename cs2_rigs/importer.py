"""Bring converted agents and clips into the Blender scene."""

from __future__ import annotations

import math
import os
import uuid
from contextlib import contextmanager
from pathlib import Path

import bpy
from mathutils import Matrix

from . import eyes
from . import fp_rig
from . import rig
from .core import catalog as catalog_mod
from .core import clipdata
from .core import eyewear as eyewear_core
from .core import eyes as eyes_core
from .core import glb as glb_mod
from .core import targets
from .core import weaponrig
from .core.catalog import Agent, Weapon
from .core.targets import (
    AGENT_KEY_PROP,
    AGENT_ROLE,
    BODY_KIND_PROP,
    CLIP_KEY_PROP,
    COMPOSED_PROP,
    DEFAULT_GLOVES_ROLE,
    FIRSTPERSON_ROOT_ROLE,
    GLOVE_ROLE,
    HOLSTER_KEY_PROP,
    HOLSTERED_ROLE,
    INSTANCE_PROP,
    POV_CAMERA_ROLE,
    ROLE_PROP,
    SLEEVES_ROLE,
    VIEWMODEL_ARMS_ROLE,
    WEAPON_BODY_ROLE,
    WEAPON_KEY_PROP,
    WEAPON_ROOT_ROLE,
    held_weapon_key,
    held_weapon_objects,
    held_weapon_root,
    holstered_weapon_above,
    is_agent,
    is_character_rig,
    is_firstperson_root,
    is_holstered_weapon,
    is_pov_camera,
    is_standalone_weapon,
    is_viewmodel_arms,
    is_weapon_root,
    weapon_key,
    weapon_objects,
    weapon_root,
)
from .session import WEAPON_RIG_CLIP, Session

DEFAULT_GLOVES_PART = "thirdperson_default_gloves"  # the agent's own mesh for its hands
WEAPON_BONE = "wpn"
WEAPON_ROOT_BONE = "weapon"  # the root bone of weapon models
GAME_FPS = 30
# Mesh parts that only make sense in first person, or are optional props.
HIDDEN_PART_MARKERS = ("firstperson", "defusekit")
SCOPE_LENS_PROP = "cs2rig_scope_lens"
SCOPE_LENS_TINT = (0.70, 0.90, 0.96, 1.0)
SCOPE_LENS_REFLECTION = (0.82, 0.92, 1.0, 1.0)
SCOPE_LENS_BASE_REFLECTION = 0.08
SCOPE_LENS_NODE_NAMES = ("Scope Lens Tint", "Scope Lens Reflection", "Scope Lens Fresnel", "Scope Lens Glass")
SKIN_ROUGHNESS_FLOOR = 0.88  # matte skin: no mirror-like rim light through the face
ROUGHNESS_CLAMP_NODE = "CS2Rig Skin Roughness"
ROUGHNESS_ADJUST_NODE = "CS2Rig Roughness Adjust"
CLOTH_SPECULAR_NODE = "CS2Rig Cloth Specular"
CLOTH_SHEEN_SCALE = 0.25  # matches gloves.py::SHEEN_BLENDER_SCALE
EYEWEAR_GLASS_PROP = eyewear_core.EYEWEAR_GLASS_PROP
EYEWEAR_GLASS_NODE_NAMES = (
    "Eyewear Glass Tint",
    "Eyewear Glass Reflection",
    "Eyewear Glass Fresnel",
    "Eyewear Glass Mix",
)
VMAT_PROP = "vmat"


def _principled(material: bpy.types.Material):
    if material is None or material.node_tree is None:
        return None
    return next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)


def _vmat_values(material: bpy.types.Material) -> dict:
    """The material's game parameters flattened from its imported `vmat` metadata."""
    source = material.get(VMAT_PROP)
    if source is None:
        return {}
    try:
        return eyes_core.flatten_vmat_prop(source)[2]
    except Exception:
        return {}


def _truthy(value) -> bool:
    if isinstance(value, (tuple, list)):
        value = value[0] if value else False
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "off", "no")
    try:
        return bool(float(value))
    except (TypeError, ValueError):
        return bool(value)


def _is_skin_material(material: bpy.types.Material, values: dict) -> bool:
    """True for a `csgo_character` skin material (SSS or eyeball-carrying head)."""
    if _truthy(values.get("F_SUBSURFACE_SCATTERING")):
        return True
    return bool(values.get("g_tEyeAlbedo1"))


def _load_non_color_texture(session: Session, texture_path: str) -> bpy.types.Image | None:
    try:
        path = session.texture(texture_path)
    except Exception:
        return None
    image = bpy.data.images.load(str(path), check_existing=True)
    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    if image.packed_file is None:
        try:
            image.pack()
        except RuntimeError:
            pass
    return image


def _make_eyewear_glass(material: bpy.types.Material, params: eyewear_core.VisorParams) -> None:
    """Build a Cycles + Blender 5.3 EEVEE translucent tinted glass node graph."""
    tree = material.node_tree if material.use_nodes else None
    if (
        material.get(EYEWEAR_GLASS_PROP)
        and tree is not None
        and all(tree.nodes.get(name) is not None for name in EYEWEAR_GLASS_NODE_NAMES)
    ):
        return
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.name = "Eyewear Glass Output"
    output.location = (320.0, 0.0)
    tint = tree.nodes.new("ShaderNodeBsdfTransparent")
    tint.name = "Eyewear Glass Tint"
    tint.location = (-60.0, 80.0)
    tint.inputs["Color"].default_value = params.tint_color
    reflection = tree.nodes.new("ShaderNodeBsdfGlossy")
    reflection.name = "Eyewear Glass Reflection"
    reflection.location = (-60.0, -80.0)
    reflection.inputs["Color"].default_value = params.reflection_color
    reflection.inputs["Roughness"].default_value = float(params.roughness)
    fresnel = tree.nodes.new("ShaderNodeFresnel")
    fresnel.name = "Eyewear Glass Fresnel"
    fresnel.location = (-460.0, 240.0)
    fresnel.inputs["IOR"].default_value = float(params.ior)
    reflect = tree.nodes.new("ShaderNodeMath")
    reflect.name = "Eyewear Glass Reflection Mix"
    reflect.operation = "MULTIPLY_ADD"
    reflect.inputs[1].default_value = float(params.fresnel_weight)
    reflect.inputs[2].default_value = float(params.base_reflection)
    reflect.use_clamp = True
    reflect.location = (-240.0, 240.0)
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.name = "Eyewear Glass Mix"
    mix.location = (140.0, 0.0)
    tree.links.new(fresnel.outputs["Factor"], reflect.inputs[0])
    tree.links.new(reflect.outputs["Value"], mix.inputs[0])
    tree.links.new(tint.outputs["BSDF"], mix.inputs[1])
    tree.links.new(reflection.outputs["BSDF"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    material.surface_render_method = "BLENDED"
    if hasattr(material, "blend_method"):
        material.blend_method = "BLEND"
    material.use_backface_culling = False
    if hasattr(material, "use_transparent_shadow"):
        material.use_transparent_shadow = True
    if hasattr(material, "show_transparent_back"):
        material.show_transparent_back = True
    if hasattr(material, "use_transparency_overlap"):
        material.use_transparency_overlap = False
    material[EYEWEAR_GLASS_PROP] = True


def _apply_roughness_adjust(
    material: bpy.types.Material,
    shader,
    adjust: eyewear_core.RoughnessAdjust,
) -> None:
    """Apply Source 2 `g_vRoughnessAdjustBrightnessContrast = [brightness, contrast]`."""
    socket = shader.inputs.get("Roughness")
    if socket is None:
        return
    tree = material.node_tree
    if tree.nodes.get(ROUGHNESS_ADJUST_NODE) is not None or material.get("cs2rig_roughness_adjusted"):
        return
    bias = 0.5 * (1.0 - adjust.contrast) + adjust.brightness
    if not socket.is_linked:
        val = float(socket.default_value) * adjust.contrast + bias
        socket.default_value = max(0.04, min(1.0, val))
        material["cs2rig_roughness_adjusted"] = True
        return
    source = socket.links[0].from_socket
    tree.links.remove(socket.links[0])
    mad = tree.nodes.new("ShaderNodeMath")
    mad.name = mad.label = ROUGHNESS_ADJUST_NODE
    mad.operation = "MULTIPLY_ADD"
    mad.inputs[1].default_value = float(adjust.contrast)
    mad.inputs[2].default_value = float(bias)
    mad.location = (shader.location.x - 480.0, shader.location.y - 140.0)
    clamp = tree.nodes.new("ShaderNodeClamp")
    clamp.name = clamp.label = "CS2Rig Roughness Clamp"
    clamp.inputs["Min"].default_value = 0.04
    clamp.inputs["Max"].default_value = 1.0
    clamp.location = (shader.location.x - 320.0, shader.location.y - 140.0)
    tree.links.new(source, mad.inputs[0])
    tree.links.new(mad.outputs[0], clamp.inputs["Value"])
    tree.links.new(clamp.outputs["Result"], socket)


def _clamp_roughness(material: bpy.types.Material, shader, floor: float) -> None:
    """Keep dielectric skin roughness at or above `floor` while keeping metallic hardware sharp."""
    socket = shader.inputs.get("Roughness")
    if socket is None or not socket.is_linked:
        return
    tree = material.node_tree
    if tree.nodes.get(ROUGHNESS_CLAMP_NODE) is not None:
        return
    metallic = shader.inputs.get("Metallic")
    if metallic is not None and not metallic.is_linked and float(metallic.default_value) >= 0.5:
        return
    source = socket.links[0].from_socket
    tree.links.remove(socket.links[0])
    clamp = tree.nodes.new("ShaderNodeMath")
    clamp.name = clamp.label = ROUGHNESS_CLAMP_NODE
    clamp.operation = "MAXIMUM"
    clamp.use_clamp = True
    clamp.location = (shader.location.x - 200.0, shader.location.y - 140.0)
    if metallic is not None and metallic.is_linked:
        metal_src = metallic.links[0].from_socket
        floor_mod = tree.nodes.new("ShaderNodeMath")
        floor_mod.name = floor_mod.label = "CS2Rig Skin Floor Guard"
        floor_mod.operation = "MULTIPLY_ADD"
        floor_mod.use_clamp = True
        floor_mod.inputs[1].default_value = -float(floor)
        floor_mod.inputs[2].default_value = float(floor)
        floor_mod.location = (shader.location.x - 380.0, shader.location.y - 260.0)
        tree.links.new(metal_src, floor_mod.inputs[0])
        tree.links.new(floor_mod.outputs[0], clamp.inputs[1])
    else:
        m_val = float(metallic.default_value) if metallic is not None else 0.0
        clamp.inputs[1].default_value = max(0.0, (1.0 - m_val) * float(floor))
    tree.links.new(source, clamp.inputs[0])
    tree.links.new(clamp.outputs[0], socket)


def _apply_cloth_shading(
    material: bpy.types.Material,
    shader,
    cloth: eyewear_core.ClothParams,
    session: Session | None,
) -> None:
    """Suppress dielectric cloth specular and wire calibrated Charlie sheen on `F_CLOTH_SHADING` materials."""
    tree = material.node_tree
    if tree.nodes.get(CLOTH_SPECULAR_NODE) is not None or material.get("cs2rig_cloth_shaded"):
        return
    spec_socket = shader.inputs.get("Specular IOR Level")
    if spec_socket is None:
        return

    cloth_image = (
        _load_non_color_texture(session, cloth.metalness_texture)
        if session is not None and cloth.metalness_texture
        else None
    )
    if cloth_image is None:
        # Offline / fallback path: suppress cloth specular via (1 - Metallic) * 0.10.
        metallic = shader.inputs.get("Metallic")
        if metallic is not None and metallic.is_linked:
            spec_node = tree.nodes.new("ShaderNodeMath")
            spec_node.name = spec_node.label = CLOTH_SPECULAR_NODE
            spec_node.operation = "MULTIPLY_ADD"
            spec_node.use_clamp = True
            spec_node.inputs[1].default_value = -0.10
            spec_node.inputs[2].default_value = 0.10
            spec_node.location = (shader.location.x - 240.0, shader.location.y - 320.0)
            tree.links.new(metallic.links[0].from_socket, spec_node.inputs[0])
            tree.links.new(spec_node.outputs[0], spec_socket)
        else:
            m_val = float(metallic.default_value) if metallic is not None else 0.0
            spec_socket.default_value = max(0.0, min(0.5, (1.0 - m_val) * 0.10))
            material["cs2rig_cloth_shaded"] = True
        return

    # Real Source 2 `g_tMetalness` channel layout (empirically verified):
    # G = Metalness, B = ClothMask, A = RimMask.
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.name = tex.label = "CS2Rig Cloth Map"
    tex.image = cloth_image
    tex.location = (shader.location.x - 760.0, shader.location.y - 420.0)

    sep = tree.nodes.new("ShaderNodeSeparateColor")
    sep.name = sep.label = "CS2Rig Cloth Channels"
    sep.location = (shader.location.x - 480.0, shader.location.y - 420.0)
    tree.links.new(tex.outputs["Color"], sep.inputs["Color"])
    cloth_mask = sep.outputs["Blue"]

    # Specular IOR Level = (1.0 - cloth) * 0.5
    spec_node = tree.nodes.new("ShaderNodeMath")
    spec_node.name = spec_node.label = CLOTH_SPECULAR_NODE
    spec_node.operation = "MULTIPLY_ADD"
    spec_node.use_clamp = True
    spec_node.inputs[1].default_value = -0.5
    spec_node.inputs[2].default_value = 0.5
    spec_node.location = (shader.location.x - 240.0, shader.location.y - 360.0)
    tree.links.new(cloth_mask, spec_node.inputs[0])
    tree.links.new(spec_node.outputs[0], spec_socket)

    # Sheen Weight = cloth * min(1.0, sheen_scale / 2.0) * 0.25
    sheen_weight_socket = shader.inputs.get("Sheen Weight")
    if sheen_weight_socket is not None:
        sheen_factor = min(1.0, cloth.sheen_scale / 2.0) * CLOTH_SHEEN_SCALE
        sheen_node = tree.nodes.new("ShaderNodeMath")
        sheen_node.name = sheen_node.label = "CS2Rig Cloth Sheen"
        sheen_node.operation = "MULTIPLY"
        sheen_node.use_clamp = True
        sheen_node.inputs[1].default_value = float(sheen_factor)
        sheen_node.location = (shader.location.x - 240.0, shader.location.y - 520.0)
        tree.links.new(cloth_mask, sheen_node.inputs[0])
        tree.links.new(sheen_node.outputs[0], sheen_weight_socket)

    # Sheen Roughness = clamp(roughness^2, 0.35, 1.0)
    sheen_rough_socket = shader.inputs.get("Sheen Roughness")
    rough_socket = shader.inputs.get("Roughness")
    if sheen_rough_socket is not None and rough_socket is not None:
        if rough_socket.is_linked:
            rough_src = rough_socket.links[0].from_socket
            sq = tree.nodes.new("ShaderNodeMath")
            sq.name = sq.label = "CS2Rig Sheen Roughness Sq"
            sq.operation = "MULTIPLY"
            sq.location = (shader.location.x - 420.0, shader.location.y - 660.0)
            tree.links.new(rough_src, sq.inputs[0])
            tree.links.new(rough_src, sq.inputs[1])
            sclamp = tree.nodes.new("ShaderNodeClamp")
            sclamp.name = sclamp.label = "CS2Rig Sheen Roughness"
            sclamp.inputs["Min"].default_value = 0.35
            sclamp.inputs["Max"].default_value = 1.0
            sclamp.location = (shader.location.x - 240.0, shader.location.y - 660.0)
            tree.links.new(sq.outputs[0], sclamp.inputs["Value"])
            tree.links.new(sclamp.outputs["Result"], sheen_rough_socket)
        else:
            r = float(rough_socket.default_value)
            sheen_rough_socket.default_value = max(0.35, min(1.0, r * r))

    sheen_tint_socket = shader.inputs.get("Sheen Tint")
    if sheen_tint_socket is not None and not sheen_tint_socket.is_linked:
        try:
            sheen_tint_socket.default_value = cloth.sheen_tint
        except (TypeError, ValueError):
            pass


def harden_character_materials(
    objects,
    session: Session | None = None,
    *,
    apply_cloth: bool = True,
    apply_roughness_adjust: bool = True,
) -> int:
    """Make imported character materials opaque, solid-shadowed, cloth-shaded and matte-skinned.

    Explicit `F_TRANSLUCENT = 1` visors are upgraded to translucent tinted glass
    instead of being forced opaque. Non-identity `g_vRoughnessAdjustBrightnessContrast`
    values are applied to Roughness, `F_CLOTH_SHADING` materials receive cloth
    specular suppression and calibrated sheen, and `F_SUBSURFACE_SCATTERING` skin
    materials keep a dielectric roughness floor without flattening metallic
    hardware sharing the head UV sheet. Returns the number of materials updated.
    """
    seen: set[int] = set()
    updated = 0
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is None or id(material) in seen:
                continue
            seen.add(id(material))
            values = _vmat_values(material)
            visor = eyewear_core.extract_visor_params(values, material.name)
            if visor is not None:
                _make_eyewear_glass(material, visor)
                updated += 1
                continue
            shader = _principled(material)
            if shader is None or material.node_tree is None:
                continue
            updated += 1
            alpha = shader.inputs.get("Alpha")
            opaque = alpha is None or (not alpha.is_linked and float(alpha.default_value) >= 0.999)
            if opaque:
                if hasattr(material, "use_backface_culling_shadow"):
                    material.use_backface_culling_shadow = False  # both sides of thin shells block light
                material.use_transparent_shadow = False
                material.use_transparency_overlap = False
                material.show_transparent_back = False
                if alpha is not None:
                    alpha.default_value = 1.0
            for name in ("Transmission Weight", "Subsurface Weight"):
                socket = shader.inputs.get(name)
                if socket is not None and not socket.is_linked:
                    socket.default_value = 0.0
            if apply_roughness_adjust:
                adjust = eyewear_core.extract_roughness_adjust(values)
                if adjust is not None:
                    _apply_roughness_adjust(material, shader, adjust)
            if opaque and _is_skin_material(material, values):
                _clamp_roughness(material, shader, SKIN_ROUGHNESS_FLOOR)
            if opaque and apply_cloth:
                cloth = eyewear_core.extract_cloth_params(values)
                if cloth is not None:
                    _apply_cloth_shading(material, shader, cloth, session)
    return updated


def _eyewear_glass_material(style: str) -> bpy.types.Material:
    name = (
        "CS2Rig Eyewear Glass (Spectacles)"
        if style == eyewear_core.EYEWEAR_STYLE_SPECTACLES
        else "CS2Rig Eyewear Glass"
    )
    material = bpy.data.materials.get(name)
    if material is None:
        material = bpy.data.materials.new(name)
    _make_eyewear_glass(material, eyewear_core.eyewear_glass_params(style))
    return material


def apply_agent_eyewear(armature: bpy.types.Object) -> int:
    """Assign symmetric filled sunglasses/spectacles lens discs on an agent to translucent glass."""
    if armature is None or armature.type != "ARMATURE":
        return 0
    eye_l = armature.data.bones.get("eyeball_l")
    eye_r = armature.data.bones.get("eyeball_r")
    if eye_l is None or eye_r is None:
        return 0
    eye_l_pos = tuple(float(c) for c in eye_l.head_local)
    eye_r_pos = tuple(float(c) for c in eye_r.head_local)
    agent_key = str(armature.get(AGENT_KEY_PROP, ""))
    arm_inv = armature.matrix_world.inverted()
    assigned = 0

    for obj in armature.children_recursive:
        if obj.type != "MESH" or obj.hide_get() or obj.hide_render:
            continue
        if "thirdperson_body" not in obj.name.lower():
            continue
        mesh = obj.data
        if mesh is None or not mesh.polygons:
            continue
        to_arm = arm_inv @ obj.matrix_world
        rot_arm = to_arm.to_3x3()
        verts = [tuple(float(c) for c in (to_arm @ v.co)) for v in mesh.vertices]
        polys = [tuple(p.vertices) for p in mesh.polygons]
        normals = [tuple(float(c) for c in (rot_arm @ p.normal).normalized()) for p in mesh.polygons]
        mat_names = [slot.material.name for slot in obj.material_slots if slot.material is not None]

        result = eyewear_core.classify_lens_islands(
            verts,
            polys,
            normals,
            eye_l_pos,
            eye_r_pos,
            agent_key=agent_key,
            material_names=mat_names,
        )
        if result is None or not result.polygon_indices:
            continue

        glass = _eyewear_glass_material(result.style)
        slot_index = next(
            (i for i, slot in enumerate(obj.material_slots) if slot.material is glass),
            None,
        )
        if slot_index is None:
            mesh.materials.append(glass)
            slot_index = len(mesh.materials) - 1
        for pi in result.polygon_indices:
            mesh.polygons[pi].material_index = slot_index
        assigned += len(result.polygon_indices)
    return assigned


def require_visible(armature: bpy.types.Object) -> None:
    """Steps that edit the skeleton need it shown: Blender cannot enter Edit or Pose Mode on a hidden object."""
    if not armature.visible_get():
        raise RuntimeError(f"{armature.name} is hidden. Unhide it first.")


def _make_active(context: bpy.types.Context, obj: bpy.types.Object) -> None:
    for other in context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


@contextmanager
def working_on(context: bpy.types.Context, armature: bpy.types.Object):
    """Leave the agent active, and back in Pose Mode if it was, even when the work fails.

    Importing switches to Object Mode and makes the imported objects active; without
    this an error part-way would leave nothing selected and every button disabled.
    """
    if armature.name not in context.view_layer.objects:
        raise RuntimeError(f"{armature.name} is not in this view layer. Link it to a collection in the scene first.")
    was_posing = context.mode == "POSE" and context.active_object == armature
    # A hidden skeleton cannot be made active or posed; show it for the step and hide it again after.
    hidden, hidden_viewport = armature.hide_get(), armature.hide_viewport
    armature.hide_viewport = False
    armature.hide_set(False)
    if not armature.visible_get():
        armature.hide_set(hidden)
        armature.hide_viewport = hidden_viewport
        raise RuntimeError(f"{armature.name} cannot be shown. Make its collection visible first.")
    try:
        yield
    finally:
        if context.mode != "OBJECT" and context.active_object is not None:
            bpy.ops.object.mode_set(mode="OBJECT")
        _make_active(context, armature)
        if was_posing:
            bpy.ops.object.mode_set(mode="POSE")
        if hidden or hidden_viewport:
            if context.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")
            armature.hide_set(hidden)
            armature.hide_viewport = hidden_viewport


def _import_glb(context: bpy.types.Context, path: Path) -> list[bpy.types.Object]:
    # The importer only works from Object Mode.
    if context.mode != "OBJECT" and context.active_object is not None:
        bpy.ops.object.mode_set(mode="OBJECT")
    before = set(bpy.data.objects)
    for obj in context.selected_objects:
        obj.select_set(False)
    # Without disable_bone_shape the importer adds a large icosphere object for bone display.
    bpy.ops.import_scene.gltf(filepath=str(path), import_shading="NORMALS", disable_bone_shape=True)
    return [obj for obj in bpy.data.objects if obj not in before]


def _assign_action(armature: bpy.types.Object, action: bpy.types.Action) -> None:
    anim = armature.animation_data or armature.animation_data_create()
    anim.action = action
    # Blender 4.4+ actions are slotted; pick the slot the importer made. Assigning
    # another action can leave the previous action's slot handle in place, so the
    # slot is checked against this action rather than only when it is empty.
    slots = getattr(action, "slots", None)
    if slots:
        current = getattr(anim, "action_slot", None)
        if getattr(current, "handle", None) not in {slot.handle for slot in slots}:
            anim.action_slot = slots[0]


def _enter_clip_mode(armature: bpy.types.Object) -> None:
    """Let a game clip play on the raw skeleton instead of fighting the control rig."""
    if fp_rig.has_rig(armature):
        fp_rig.set_clip_mode(armature, True)
    elif rig.has_rig(armature):
        rig.set_clip_mode(armature, True)


def _fit_frame_range(context: bpy.types.Context, action: bpy.types.Action) -> None:
    start, end = action.frame_range
    context.scene.frame_start = math.floor(start)
    context.scene.frame_end = max(math.ceil(end), math.floor(start) + 1)


def _part_name(obj_name: str) -> str:
    """The mesh part an imported object holds: 'ctm_sas.thirdperson_body' -> 'thirdperson_body'.

    Older converter builds wrote 'agents\\models\\ctm_sas\\ctm_sas.vmdl_c.thirdperson_body',
    and Blender adds '.001' to a name that is already taken.
    """
    model, _, part = obj_name.rsplit(".vmdl_c.", 1)[-1].partition(".")
    part = part.split(".")[0]
    return part if part and not part.isdigit() else model

def ensure_model_export(session: Session, agent: Agent) -> Path:
    return session.export_model(agent.model_path, session.cache.model_dir(agent.key), [catalog_mod.BASE_CLIP], materials=True)

def import_agent(context: bpy.types.Context, session: Session, agent: Agent) -> bpy.types.Object:
    glb = ensure_model_export(session, agent)
    # Game clips are authored at 30 fps and land on fractional frames at Blender's
    # default 24. Only a scene still on that default is changed.
    render = context.scene.render
    if render.fps == 24 and render.fps_base == 1.0:
        render.fps = GAME_FPS
    objects = _import_glb(context, glb)
    armatures = [obj for obj in objects if obj.type == "ARMATURE"]
    if len(armatures) != 1:
        bpy.data.batch_remove(objects)  # do not leave a half-imported agent in the scene
        raise RuntimeError(f"Expected one skeleton in {glb.name}, found {len(armatures)}.")
    armature = armatures[0]

    collection = bpy.data.collections.new(agent.label)
    context.scene.collection.children.link(collection)
    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        collection.objects.link(obj)
        if obj.type == "MESH":
            part = _part_name(obj.name)
            obj.name = f"{agent.label}.{part}"
            if DEFAULT_GLOVES_PART in part:
                obj[ROLE_PROP] = DEFAULT_GLOVES_ROLE
            if any(marker in part for marker in HIDDEN_PART_MARKERS):
                obj.hide_set(True)
                obj.hide_render = True
            for modifier in obj.modifiers:
                if modifier.type == "ARMATURE":
                    # Source 2 uses Linear Blend Skinning; Dual-Quaternion volume
                    # preservation bulges inner arm skin through rolled sleeves and cuffs.
                    modifier.use_deform_preserve_volume = False

    armature.name = f"{agent.label}.skeleton"
    armature[AGENT_KEY_PROP] = agent.key
    armature[ROLE_PROP] = AGENT_ROLE
    armature[INSTANCE_PROP] = uuid.uuid4().hex
    # The export carries one base clip only so the skeleton exists; start in rest pose.
    if armature.animation_data and armature.animation_data.action:
        base = armature.animation_data.action
        armature.animation_data.action = None
        if base.users == 0:
            bpy.data.actions.remove(base)
    for bone in armature.pose.bones:
        bone.matrix_basis.identity()

    # Always-on forearm and upper-limb twist constraints keep wrists and cuffs
    # smooth on raw game clips even before full Pose Controls are added.
    rig.ensure_twists(armature)

    from . import gloves as gloves_mod

    gloves_mod.clean_stray_forearm_weights(armature)

    harden_character_materials(objects, session=session)
    eyes.rebuild_agent_eyes(session, armature)
    apply_agent_eyewear(armature)

    _make_active(context, armature)

    return armature


def _game_rest_matrix(glb_path: Path, node: str) -> Matrix:
    """A node's rest matrix in Blender's Z-up space, as the game defines it."""
    game = Matrix(glb_mod.node_world_matrix(glb_mod.read_json(glb_path), node))
    to_blender = Matrix.Rotation(math.pi / 2, 4, "X")  # glTF is Y up
    return to_blender @ game @ to_blender.inverted()


def peek_instance_id(obj: bpy.types.Object | None) -> str:
    """Read an imported object's id in O(1) without scanning bpy.data.objects."""
    return str(obj.get(INSTANCE_PROP, "")) if obj is not None else ""


def instance_id(obj: bpy.types.Object) -> str:
    """An imported object's id, made unique first: Shift+D copies it to the duplicate."""
    value = str(obj.get(INSTANCE_PROP, "") or "")
    if not value or any(
        other.library is None and other is not obj and other.get(INSTANCE_PROP) == value
        for other in bpy.data.objects
    ):
        value = uuid.uuid4().hex
        obj[INSTANCE_PROP] = value
    return value


def find_instance(instance: str) -> bpy.types.Object | None:
    """An imported object by the id stamped on it, whatever it has been renamed to."""
    return next((obj for obj in bpy.data.objects if obj.get(INSTANCE_PROP) == instance), None)


def remove_weapon(target: bpy.types.Object) -> None:
    """Remove an agent's held weapon, a selected holstered weapon, or a standalone weapon and its empty collection."""
    from . import attachments as attachments_mod

    root = weapon_root(target)
    if root is None:
        return
    if is_holstered_weapon(root):
        agent = targets.agent_above(root)
        attachments_mod.remove_holstered_instance(agent, root)
        return
    attachments_mod.remove_dual_wield(targets.agent_above(target))
    attachments_mod.remove_charm(target)
    attachments_mod.remove_stat_trak(target)
    attachments_mod.remove_name_tag(target)
    from . import combat_vfx as combat_vfx_mod

    combat_vfx_mod.remove_fx(root)
    from . import stickers as stickers_mod

    stickers_mod.strip_sticker_materials(root)
    key = root.get(WEAPON_KEY_PROP, "")
    c4_owner = ""
    if key == "c4":
        from . import props as props_mod

        c4_owner = peek_instance_id(root) or instance_id(root)
        props_mod.release_c4_targets(root)
    group = [root, *root.children_recursive]
    collections = list(root.users_collection) if is_standalone_weapon(root) else []
    meshes = {obj.data for obj in group if obj.type == "MESH" and obj.data is not None}
    armatures = {obj.data for obj in group if obj.type == "ARMATURE" and obj.data is not None}
    for obj in group:
        bpy.data.objects.remove(obj, do_unlink=True)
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
        if collection not in scene_roots and not collection.objects and not collection.children:
            bpy.data.collections.remove(collection)
    # Clip actions made for this weapon are of no use to anything else.
    for action in [a for a in bpy.data.actions if key and a.get(WEAPON_KEY_PROP) == key and a.users == 0]:
        bpy.data.actions.remove(action)


def _export_weapon_glb(session: Session, weapon: Weapon) -> Path:
    # The clip list keeps the export small; a weapon without this clip still gets its skeleton.
    return session.export_model(weapon.model_path, session.cache.model_dir(f"weapon/{weapon.key}"), [WEAPON_RIG_CLIP], materials=True)


def _import_weapon_glb(context: bpy.types.Context, glb: Path) -> tuple[list[bpy.types.Object], bpy.types.Object]:
    actions_before = set(bpy.data.actions)
    objects = _import_glb(context, glb)
    for action in [a for a in bpy.data.actions if a not in actions_before]:
        bpy.data.actions.remove(action)
    roots = [obj for obj in objects if obj.parent is None]
    if len(roots) != 1:
        bpy.data.batch_remove(objects)
        raise RuntimeError(f"Expected one root object in {glb.name}, found {len(roots)}.")
    root = roots[0]
    for pose_bone in getattr(root.pose, "bones", []):
        pose_bone.matrix_basis.identity()
    return objects, root


def is_scope_lens_material(material: bpy.types.Material | None) -> bool:
    """True for the shared translucent scope lens material the AUG and SG 553 carry."""
    if material is None:
        return False
    if "scope_lens" in material.name.lower():
        return True
    vmat = material.get("vmat")
    if vmat is None:
        return False
    try:
        name = str(vmat.get("Name", ""))
    except (AttributeError, TypeError):
        try:
            name = str(vmat["Name"])
        except (KeyError, TypeError):
            name = ""
    return "scope_lens" in name.lower()


def _make_scope_lens_glass(material: bpy.types.Material) -> None:
    """Replace the glTF's opaque near-black disc with tinted see-through optic glass."""
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.name = "Scope Lens Output"
    output.location = (320.0, 0.0)
    tint = tree.nodes.new("ShaderNodeBsdfTransparent")
    tint.name = "Scope Lens Tint"
    tint.location = (-60.0, 80.0)
    tint.inputs["Color"].default_value = SCOPE_LENS_TINT
    reflection = tree.nodes.new("ShaderNodeBsdfGlossy")
    reflection.name = "Scope Lens Reflection"
    reflection.location = (-60.0, -80.0)
    reflection.inputs["Color"].default_value = SCOPE_LENS_REFLECTION
    reflection.inputs["Roughness"].default_value = 0.035
    fresnel = tree.nodes.new("ShaderNodeFresnel")
    fresnel.name = "Scope Lens Fresnel"
    fresnel.location = (-460.0, 240.0)
    fresnel.inputs["IOR"].default_value = 1.45
    reflect = tree.nodes.new("ShaderNodeMath")
    reflect.name = "Scope Lens Reflection Mix"
    reflect.operation = "MULTIPLY_ADD"
    reflect.inputs[1].default_value = 0.75
    reflect.inputs[2].default_value = SCOPE_LENS_BASE_REFLECTION
    reflect.use_clamp = True
    reflect.location = (-240.0, 240.0)
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.name = "Scope Lens Glass"
    mix.location = (140.0, 0.0)
    tree.links.new(fresnel.outputs["Factor"], reflect.inputs[0])
    tree.links.new(reflect.outputs["Value"], mix.inputs[0])
    tree.links.new(tint.outputs["BSDF"], mix.inputs[1])
    tree.links.new(reflection.outputs["BSDF"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    material.surface_render_method = "BLENDED"
    if hasattr(material, "blend_method"):
        material.blend_method = "BLEND"
    material.use_backface_culling = False
    if hasattr(material, "use_transparent_shadow"):
        material.use_transparent_shadow = True
    if hasattr(material, "show_transparent_back"):
        material.show_transparent_back = True
    material[SCOPE_LENS_PROP] = True


def ensure_scope_lens_material(material: bpy.types.Material | None) -> bool:
    """Put the glass shader on a scope lens material once; it stays on save/reopen and finish swaps."""
    if not is_scope_lens_material(material):
        return False
    tree = material.node_tree if material.use_nodes else None
    if (
        material.get(SCOPE_LENS_PROP)
        and tree is not None
        and all(tree.nodes.get(name) is not None for name in SCOPE_LENS_NODE_NAMES)
    ):
        return True
    _make_scope_lens_glass(material)
    return True


def ensure_scope_lens_materials(objects) -> int:
    """Fix the scope lens material on imported weapon meshes and return how many materials it touched."""
    touched = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material in touched:
                continue
            if ensure_scope_lens_material(material):
                touched.append(material)
    return len(touched)


def _setup_weapon_objects(
    objects: list[bpy.types.Object], root: bpy.types.Object, weapon: Weapon, collection: bpy.types.Collection
) -> None:
    ensure_scope_lens_materials(objects)
    meshes = [obj for obj in objects if obj.type == "MESH"]
    has_hd = any("body_hd" in obj.name for obj in meshes)
    for obj in objects:
        for old in list(obj.users_collection):
            old.objects.unlink(obj)
        collection.objects.link(obj)
        if obj.type == "MESH":
            part = _part_name(obj.name)
            obj.name = f"{weapon.key}.{part}"
            obj[ROLE_PROP] = WEAPON_BODY_ROLE
            obj[BODY_KIND_PROP] = targets.weapon_body_kind(part)
            # Weapons ship an older low-detail body next to the current one,
            # and Dual Berettas ship an auxiliary eholster block that stays hidden in-game.
            if (has_hd and "legacy" in part) or "eholster" in part:
                obj.hide_set(True)
                obj.hide_render = True
    root.name = f"{weapon.key}.weapon"
    root[WEAPON_KEY_PROP] = weapon.key
    root[ROLE_PROP] = WEAPON_ROOT_ROLE
    root[INSTANCE_PROP] = uuid.uuid4().hex


def import_weapon(context: bpy.types.Context, session: Session, weapon: Weapon) -> bpy.types.Object:
    """Import a weapon or knife into the scene on its own, without an agent."""
    glb = _export_weapon_glb(session, weapon)
    objects, root = _import_weapon_glb(context, glb)
    collection = bpy.data.collections.new(weapon.name or weapon.label)
    context.scene.collection.children.link(collection)
    _setup_weapon_objects(objects, root, weapon, collection)
    if weapon.key == "c4":
        from . import props as props_mod

        props_mod.setup_c4_weapon(context, root)
    _make_active(context, root)
    for obj in objects:
        obj.select_set(True)
    return root


def attach_weapon(context: bpy.types.Context, session: Session, armature: bpy.types.Object, weapon: Weapon) -> bpy.types.Object:
    """Put a weapon on the rig's weapon bone, where third-person or viewmodel clips expect it."""
    if WEAPON_BONE not in armature.data.bones:
        raise RuntimeError(f"This skeleton has no '{WEAPON_BONE}' bone to hold a weapon.")
    if is_viewmodel_arms(armature):
        bone_in_game = _game_rest_matrix(session.fp_model_export(), WEAPON_BONE)
    else:
        agent = session.agent(armature[AGENT_KEY_PROP])
        bone_in_game = _game_rest_matrix(ensure_model_export(session, agent), WEAPON_BONE)
    glb = _export_weapon_glb(session, weapon)

    # The game lines the weapon's own root bone up with the agent's weapon bone,
    # not the weapon model's origin.
    try:
        weapon_root_in_game = _game_rest_matrix(glb, glb_mod.root_joint_name(glb_mod.read_json(glb), WEAPON_ROOT_BONE))
    except ValueError as exc:
        raise RuntimeError(f"{weapon.label} cannot be held: {exc}") from exc

    objects, root = _import_weapon_glb(context, glb)

    remove_weapon(armature)
    collection = (armature.users_collection or [context.scene.collection])[0]
    _setup_weapon_objects(objects, root, weapon, collection)
    if weapon.key == "c4":
        from . import props as props_mod

        props_mod.setup_c4_weapon(context, root)

    bone = armature.data.bones[WEAPON_BONE]
    root.parent = armature
    root.parent_type = "BONE"
    root.parent_bone = WEAPON_BONE
    # Bone children hang off the bone's tail; undo that, then go from the bone's
    # Blender rest frame to the frame the game gives it.
    root.matrix_parent_inverse = (
        Matrix.Translation((0.0, -bone.length, 0.0))
        @ bone.matrix_local.inverted()
        @ bone_in_game
        @ weapon_root_in_game.inverted()
    )
    root.matrix_basis.identity()

    from . import fp_rig, rig

    pose_mod = fp_rig if is_viewmodel_arms(armature) else rig
    keep_rig_mode = pose_mod.has_rig(armature) and not pose_mod.clip_mode(armature)

    action = armature.animation_data.action if armature.animation_data else None
    current_clip = action.get(CLIP_KEY_PROP, "") if action is not None else ""
    current_label = catalog_mod.clip_label(current_clip) if current_clip else ""
    needs_idle = not current_clip or (not catalog_mod.clip_fits(current_label, weapon) and bool(catalog_mod.family_of_clip(current_label)))
    if needs_idle:
        clips = session.catalog().get("clips", [])
        idle = catalog_mod.default_idle_clip(clips, weapon, viewmodel=is_viewmodel_arms(armature))
        if idle:
            try:
                load_clip(context, session, armature, idle)
                if keep_rig_mode and pose_mod.clip_mode(armature):
                    # Capture the weapon-holding idle pose onto the controls so
                    # an already-rigged agent stays immediately posable.
                    pose_mod.enter_rig_mode(armature)
            except RuntimeError:
                load_weapon_clip(context, session, armature)
        else:
            load_weapon_clip(context, session, armature)
    else:
        load_weapon_clip(context, session, armature)

    _make_active(context, armature)

    from . import attachments as attachments_mod

    attachments_mod.fix_dual_wield(session, context, armature, root)

    return root


def find_agent_armature(context: bpy.types.Context) -> bpy.types.Object | None:
    """The third-person agent the panel acts on: the active one, else a selected one, else the only one."""
    return targets.find_agent_armature(context.active_object, context.selected_objects, context.scene.objects)


def find_viewmodel_arms(context: bpy.types.Context) -> bpy.types.Object | None:
    """The first-person arms rig the panel acts on: the active one, else a selected one, else the only one."""
    return targets.find_viewmodel_arms(context.active_object, context.selected_objects, context.scene.objects)


def find_character_rig(context: bpy.types.Context) -> bpy.types.Object | None:
    """The third-person agent or first-person arms the panel acts on."""
    return targets.find_character_rig(context.active_object, context.selected_objects, context.scene.objects)


def find_standalone_weapon(context: bpy.types.Context) -> bpy.types.Object | None:
    """The standalone weapon the panel acts on: the active one, else a selected one, else the only one."""
    return targets.find_standalone_weapon(context.active_object, context.selected_objects, context.scene.objects)


def find_weapon_target(context: bpy.types.Context) -> bpy.types.Object | None:
    """What the Weapon section acts on: a character rig (for its held weapon) or a standalone weapon."""
    return targets.find_weapon_target(context.active_object, context.selected_objects, context.scene.objects)


def import_clip_action(context: bpy.types.Context, rig_glb: Path, clip_glb: Path, clip: str, work_dir: Path | None = None) -> bpy.types.Action:
    """Put a converted clip onto an agent's skeleton file, import it and keep only the action.

    The clip's bone tracks are copied into the agent's own export first, so Blender
    builds the action against the same rest pose as the agent in the scene.
    """
    action = _import_grafted(context, rig_glb, clip_glb, clip, work_dir)
    if action is None:
        raise RuntimeError(f"The converter wrote no animation for '{catalog_mod.clip_label(clip)}'.")
    return action


def _import_grafted(context, rig_glb: Path, clip_glb: Path, clip: str, work_dir: Path | None = None, below: str = "") -> bpy.types.Action | None:
    """The clip's tracks put onto `rig_glb` and imported as an action; None when no bone matched."""
    label = catalog_mod.clip_label(clip)
    grafted = (work_dir or rig_glb.parent) / f"clip-{os.getpid()}.glb"
    try:
        if not glb_mod.graft_animation(rig_glb, clip_glb, grafted, label, below):
            return None
        actions_before = set(bpy.data.actions)
        objects = _import_glb(context, grafted)
    finally:
        grafted.unlink(missing_ok=True)
    new_actions = [a for a in bpy.data.actions if a not in actions_before]
    meshes = {obj.data for obj in objects if obj.type == "MESH"}
    armature_datas = {obj.data for obj in objects if obj.type == "ARMATURE"}
    for obj in objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in meshes:
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for data in armature_datas:
        if data.users == 0:
            bpy.data.armatures.remove(data)
    if not new_actions:
        return None
    action = max(new_actions, key=lambda a: a.frame_range[1] - a.frame_range[0])
    for other in new_actions:
        if other is not action:
            bpy.data.actions.remove(other)
    action.name = label
    action[CLIP_KEY_PROP] = clip
    return action


def load_clip(
    context: bpy.types.Context,
    session: Session,
    armature: bpy.types.Object,
    clip: str,
    *,
    fit_range: bool = True,
) -> bpy.types.Action:
    """Convert one game clip for this third-person agent or first-person arms rig and make it its action.

    `fit_range=False` leaves the scene's frame range alone, for callers that are
    building a longer NLA chain and will set the range to the whole chain.
    """
    label = catalog_mod.clip_label(clip)
    fp = is_viewmodel_arms(armature)
    # Reuse a clip already loaded for this rig type / agent. Names are not reliable for this:
    # two rigs with the same clip get "name" and "name.001".
    for existing in bpy.data.actions:
        if existing.get(CLIP_KEY_PROP) != clip or existing.get("cs2rig_layer_mask"):
            continue
        if fp and existing.get(ROLE_PROP) == VIEWMODEL_ARMS_ROLE:
            _assign_action(armature, existing)
            if fit_range:
                _fit_frame_range(context, existing)
            _enter_clip_mode(armature)
            load_weapon_clip(context, session, armature)
            return existing
        if not fp and existing.get(ROLE_PROP) != VIEWMODEL_ARMS_ROLE and existing.get(AGENT_KEY_PROP) == armature[AGENT_KEY_PROP]:
            _assign_action(armature, existing)
            if fit_range:
                _fit_frame_range(context, existing)
            _enter_clip_mode(armature)
            load_weapon_clip(context, session, armature)
            if armature.get("cs2rig_in_place"):
                from . import nla as nla_mod
                context.view_layer.update()
                nla_mod.sync_in_place(armature)
            return existing

    info = session.clip_info(clip)
    expected_skeleton = clipdata.VIEWMODEL if fp else clipdata.WORLDMODEL
    if info.get("skeleton") != expected_skeleton:
        skeleton = info.get("skeleton_path", "").rsplit("/", 1)[-1] or "another skeleton"
        if fp:
            raise RuntimeError(f"'{label}' is made for {skeleton}, not the first-person arms skeleton.")
        raise RuntimeError(f"'{label}' is made for {skeleton}, not the agent skeleton, so it cannot play on an agent.")

    clip_glb, composed = session.export_clip(clip)
    if fp:
        rig_glb = session.fp_rig_export()
    else:
        agent_key = armature[AGENT_KEY_PROP]
        rig_glb = session.rig_export(session.agent(agent_key))
    action = import_clip_action(context, rig_glb, clip_glb, clip)
    if fp:
        action[ROLE_PROP] = VIEWMODEL_ARMS_ROLE
    else:
        action[AGENT_KEY_PROP] = armature[AGENT_KEY_PROP]
    if composed:
        action[COMPOSED_PROP] = True
    action.use_fake_user = True
    _assign_action(armature, action)

    if fit_range:
        _fit_frame_range(context, action)

    _enter_clip_mode(armature)
    load_weapon_clip(context, session, armature)
    if not fp and armature.get("cs2rig_in_place"):
        from . import nla as nla_mod
        context.view_layer.update()
        nla_mod.sync_in_place(armature)

    _make_active(context, armature)

    return action


_PART_MOTION_LOC_MIN = 0.002  # 2 mm; filters glTF quantization jitter on frozen tracks
_PART_MOTION_ROT_MIN = 0.01  # ~1.1 deg quaternion component span
_OFFSCREEN_STASH_DRAW_M = 0.45  # viewmodel-only off-camera prop stashing (e.g. speedloaders/pins)
_OFFSCREEN_STASH_RELOAD_M = 1.50


def _action_fcurve_collections(action: bpy.types.Action) -> list:
    """Every F-curve collection on a Blender 5.3 layered Action (with legacy fallback)."""
    collections: list = []
    layers = getattr(action, "layers", None)
    if layers:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    fcurves = getattr(bag, "fcurves", None)
                    if fcurves is not None:
                        collections.append(fcurves)
    if not collections:
        legacy = getattr(action, "fcurves", None)
        if legacy is not None:
            collections.append(legacy)
    return collections


def _fcurve_bone_name(data_path: str) -> str:
    prefix = 'pose.bones["'
    if not data_path.startswith(prefix):
        return ""
    end = data_path.find('"]', len(prefix))
    return data_path[len(prefix):end] if end > len(prefix) else ""


def action_weapon_part_motion(action: bpy.types.Action | None) -> tuple[float, float]:
    """Largest (location_metres, rotation_span) across a weapon action's moving part bones."""
    if action is None:
        return 0.0, 0.0
    max_loc = 0.0
    max_rot = 0.0
    for fcurves in _action_fcurve_collections(action):
        for fc in fcurves:
            bone = _fcurve_bone_name(fc.data_path)
            if not bone or weaponrig.is_static(bone):
                continue
            kps = fc.keyframe_points
            if len(kps) < 2:
                continue
            vals = [kp.co.y for kp in kps]
            span = max(vals) - min(vals)
            if fc.data_path.endswith(".location"):
                if span > max_loc:
                    max_loc = span
            elif fc.data_path.endswith((".rotation_quaternion", ".rotation_euler")):
                if span > max_rot:
                    max_rot = span
    return max_loc, max_rot


def action_has_weapon_part_motion(action: bpy.types.Action | None) -> bool:
    """True when `action` actually animates at least one moving weapon part bone."""
    max_loc, max_rot = action_weapon_part_motion(action)
    return max_loc > _PART_MOTION_LOC_MIN or max_rot > _PART_MOTION_ROT_MIN


def _has_offscreen_part_stash(action: bpy.types.Action, clip: str) -> bool:
    """Reject viewmodel tracks that hide loose parts far off-camera (visible in third-person)."""
    max_loc, _max_rot = action_weapon_part_motion(action)
    leaf = clip.rsplit("/", 1)[-1]
    limit = _OFFSCREEN_STASH_RELOAD_M if leaf.startswith(("reload", "silencer")) else _OFFSCREEN_STASH_DRAW_M
    return max_loc > limit


def _weapon_clip_action(context: bpy.types.Context, session: Session, weapon: Weapon, clip: str) -> bpy.types.Action | None:
    """The clip's tracks for the weapon's own bones as an action, or None when it has none for this weapon."""
    for existing in bpy.data.actions:
        if existing.get(CLIP_KEY_PROP) == clip and existing.get(WEAPON_KEY_PROP) == weapon.key:
            return existing
    info = session.clip_info(clip)
    rig_data: tuple[Path, str] | None = None

    def _ensure_weapon_rig() -> tuple[Path, str] | None:
        nonlocal rig_data
        if rig_data is not None:
            return rig_data
        rig_path = session.weapon_rig_export(weapon)
        try:
            root = glb_mod.root_joint_name(glb_mod.read_json(rig_path), WEAPON_ROOT_BONE)
        except ValueError:
            return None
        rig_data = (rig_path, root)
        return rig_data

    action: bpy.types.Action | None = None
    if any(catalog_mod.weapon_skeleton_fits(weapon.key, skeleton) for skeleton in info.get("secondary", [])):
        target_rig = _ensure_weapon_rig()
        if target_rig is not None:
            clip_glb, _composed = session.export_clip(clip)
            action = _import_grafted(context, target_rig[0], clip_glb, clip, below=target_rig[1])
            if action is not None:
                action.name = f"{catalog_mod.clip_label(clip)} ({weapon.key})"
                action[WEAPON_KEY_PROP] = weapon.key

    # Some third-person weapon actions (such as AK-47, M249, and Negev draw) ship a static
    # 0 mm secondary track while the matching first-person viewmodel clip carries the real
    # frame-synced bolt/charging-handle animation. Upgrade safely when timing matches.
    if clip.startswith(catalog_mod.WORLD_CLIP_PREFIX) and (
        action is None or not action_has_weapon_part_motion(action)
    ):
        vm_clip = catalog_mod.viewmodel_weapon_clip_fallback(
            clip,
            session.catalog().get("clips", ()),
            weapon,
        )
        if vm_clip:
            try:
                vm_info = session.clip_info(vm_clip)
            except Exception:
                vm_info = {}
            if (
                any(catalog_mod.weapon_skeleton_fits(weapon.key, sk) for sk in vm_info.get("secondary", []))
                and catalog_mod.weapon_track_lengths_compatible(info.get("frames", 0), vm_info.get("frames", 0))
            ):
                target_rig = _ensure_weapon_rig()
                if target_rig is not None:
                    vm_glb, _vm_composed = session.export_clip(vm_clip)
                    vm_action = _import_grafted(context, target_rig[0], vm_glb, vm_clip, below=target_rig[1])
                    if (
                        vm_action is not None
                        and action_has_weapon_part_motion(vm_action)
                        and not _has_offscreen_part_stash(vm_action, clip)
                    ):
                        if action is not None and action.users == 0:
                            bpy.data.actions.remove(action)
                        vm_action.name = f"{catalog_mod.clip_label(clip)} ({weapon.key})"
                        vm_action[CLIP_KEY_PROP] = clip
                        vm_action[WEAPON_KEY_PROP] = weapon.key
                        return vm_action
                    if vm_action is not None and vm_action.users == 0:
                        bpy.data.actions.remove(vm_action)
    return action


def load_weapon_clip(context: bpy.types.Context, session: Session, armature: bpy.types.Object) -> bpy.types.Action | None:
    """Play the agent's clip on the held weapon's own bones: slides, bolts, magazines, knife blades.

    The weapon's previous clip comes off first, so a clip with no tracks for this
    weapon leaves it in its rest pose rather than in the last clip's. A weapon
    with part controls goes to Clip Mode while its clip plays, so the clip owns
    every part; without an active clip or NLA strip the controls stay live.
    """
    from . import weapon_rig

    root = held_weapon_root(armature)
    if root is None or root.type != "ARMATURE":
        return None
    if root.animation_data:
        root.animation_data.action = None
    agent_action = armature.animation_data.action if armature.animation_data else None
    clip = agent_action.get(CLIP_KEY_PROP) if agent_action else None
    weapon = next((w for w in catalog_mod.catalog_weapons(session.catalog()) if w.key == root[WEAPON_KEY_PROP]), None)
    action = _weapon_clip_action(context, session, weapon, clip) if (clip and weapon is not None) else None
    has_clip = action is not None or weapon_rig._has_active_clip(root)
    for bone in root.pose.bones:
        if not has_clip and (bone.name.startswith(weapon_rig.CTL) or bone.name.startswith(weapon_rig.MCH)):
            continue
        bone.matrix_basis.identity()
    if action is not None:
        # A weapon track may hold one key for the whole clip; keep the clip's length.
        action.use_frame_range = True
        action.frame_start, action.frame_end = agent_action.frame_range
        _assign_action(root, action)
    weapon_rig.set_clip_mode(root, has_clip)
    return action
