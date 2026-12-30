"""UV1/UV2 shader-node sticker layering on held and standalone CS2 weapons.

Matches Valve's csgo_weapon_sticker.vfx and the csgo_weapon_vulkan_50_ps.glsl
inline sticker pipeline:
- Playside UV1 gate (u1 > -1.0) + per-body g_tStickerWepInputs mask & cavity
- CHANNEL_PACKED alpha cutout + exact scrape/wear math with paper backing reveal
- Raw HemiOct normal (RG), roughness (B) and self-illum (A) decoding
- Automatic PBR Color Fitting (g_vAlbedoLevels / metallic levels, linear tint, boost)
- Foil/Gold metallic normal-map embossing
- Holo/Lenticular spectrum lookup U = mask.G + dot(V, N) + dot(V, L), V = mask.B
- Glitter: HemiOct facet normals from g_tGlitterNormalSticker0 tiled at
  g_flGlitterScaleSticker0 * 1.75, sin(reflect(V, facet) * 12) additive sparkle
  tinted by the fitted albedo and masked by 1 - g_tSfxMaskSticker0.A
- Seamless sticker_gaps mesh bridging
- Orthogonal to paint.py: survives finish swaps, pearlescence and legacy <-> HD body changes
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bpy

from . import importer, weather_coat
from .core import catalog as catalog_mod
from .core import stickers as stickers_mod
from .core.stickers import (
    MAX_SLOTS,
    SCRATCHES_VTEX,
    STICKER_BASE_MATERIAL_PROP,
    STICKERS_PROP,
    AppliedSticker,
    BodyStickerDefaults,
    StickerKit,
    StickerSlotDefault,
)
from .session import Session

STICKER_SLOT_PROP = "cs2rig_sticker_slot"
STICKER_GROUP_PREFIX = "CS2_StickerLayer"
_FALLBACK_OFFSET = (0.0, -0.4)
_FALLBACK_SCALE = 14.1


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


def _sticker_base_material(material: bpy.types.Material | None) -> bpy.types.Material | None:
    if material is None or STICKER_BASE_MATERIAL_PROP not in material.keys():
        return None
    base = material[STICKER_BASE_MATERIAL_PROP]
    if isinstance(base, str):
        base = bpy.data.materials.get(base)
    return base if isinstance(base, bpy.types.Material) and base != material else None


def _unwrap_material(material: bpy.types.Material | None) -> bpy.types.Material | None:
    cur = material
    seen = set()
    while cur is not None and cur.name not in seen:
        seen.add(cur.name)
        nxt = _sticker_base_material(cur)
        if nxt is None:
            return cur
        cur = nxt
    return cur


def _load_image_packed(path: Path, colorspace: str = "sRGB", channel_packed: bool = True) -> bpy.types.Image:
    img = bpy.data.images.load(str(path), check_existing=True)
    img.colorspace_settings.name = colorspace
    if channel_packed:
        img.alpha_mode = "CHANNEL_PACKED"
    if img.packed_file is None:
        img.pack()
    return img


def _active_body(target: bpy.types.Object) -> tuple[bpy.types.Object | None, str]:
    """Return the active weapon body mesh and its kind ('legacy' or 'current')."""
    meshes = [obj for obj in importer.weapon_objects(target) if obj.type == "MESH"]
    from .core import targets

    legacy, current = targets.select_weapon_bodies(meshes)
    if legacy is not None and not legacy.hide_render and not legacy.hide_get():
        return legacy, "legacy"
    if current is not None and not current.hide_render and not current.hide_get():
        return current, "current"
    if current is not None:
        return current, "current"
    if legacy is not None:
        return legacy, "legacy"
    return None, "current"


def _find_body_slots(body: bpy.types.Object):
    """Find the weapon body's primary material slot, optional sticker_gaps slot, and base .vmat path."""
    main_slot = None
    gap_slot = None
    body_vmat = ""
    for sl in body.material_slots:
        if sl.material is None:
            continue
        clean = _unwrap_material(sl.material) or sl.material
        vm = _game_material(clean) or _game_material(sl.material)
        if "sticker_gaps" in clean.name.lower() or "sticker_gaps" in vm.lower():
            gap_slot = sl
        elif main_slot is None and _principled(clean) is not None:
            main_slot = sl
            body_vmat = vm
    return main_slot, gap_slot, body_vmat


def _weapon_model_path(session: Session, target: bpy.types.Object) -> str:
    key = importer.weapon_key(target)
    if not key:
        return ""
    weapon = next((w for w in catalog_mod.catalog_weapons(session.catalog()) if w.key == key), None)
    return weapon.model_path if weapon is not None else ""


def body_defaults(session: Session, target: bpy.types.Object) -> BodyStickerDefaults | None:
    """Resolve runtime slot defaults (0..4) + StickerMarkup schemas for the active weapon body."""
    body, body_kind = _active_body(target)
    if body is None:
        return None
    _main, _gap, body_vmat = _find_body_slots(body)
    if not body_vmat:
        return None
    vmat_values = session.material(body_vmat)
    defaults = stickers_mod.parse_body_vmat_slots(vmat_values)
    model_path = _weapon_model_path(session, target)
    if model_path:
        markup = session.sticker_markup(model_path)
        defaults = stickers_mod.merge_body_slots(defaults, markup.get(body_kind))
    return defaults


def applied_stickers(target: bpy.types.Object | None) -> list[AppliedSticker]:
    """Read the applied sticker list from the weapon root's custom property."""
    root = importer.weapon_root(target) if target is not None else None
    if root is None or STICKERS_PROP not in root.keys():
        return []
    return stickers_mod.deserialize_applied(str(root[STICKERS_PROP]))


def slot_sticker(target: bpy.types.Object | None, slot: int) -> AppliedSticker | None:
    return next((s for s in applied_stickers(target) if s.slot == slot), None)


def _store_applied(target: bpy.types.Object, items: list[AppliedSticker]) -> None:
    root = importer.weapon_root(target)
    if root is None:
        return
    if items:
        root[STICKERS_PROP] = stickers_mod.serialize_applied(items)
    elif STICKERS_PROP in root.keys():
        del root[STICKERS_PROP]


def _export_textures_parallel(session: Session, requests: list[tuple[str, bool]]) -> dict[tuple[str, bool], Path]:
    """Export unique (vtex_path, raw) textures, using session.textures_batch when available."""
    unique = list(dict.fromkeys((path, bool(raw)) for path, raw in requests if path))
    if not unique:
        return {}
    if hasattr(session, "textures_batch"):
        results: dict[tuple[str, bool], Path] = {}
        decoded = [path for path, raw in unique if not raw]
        raw_paths = [path for path, raw in unique if raw]
        if decoded:
            for path, out_path in session.textures_batch(decoded, raw=False).items():
                results[(path, False)] = out_path
        if raw_paths:
            for path, out_path in session.textures_batch(raw_paths, raw=True).items():
                results[(path, True)] = out_path
        return results
    if len(unique) == 1:
        path, raw = unique[0]
        return {(path, raw): session.texture(path, raw=raw)}
    results: dict[tuple[str, bool], Path] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(unique))) as pool:
        futures = {pool.submit(session.texture, path, raw=raw): (path, raw) for path, raw in unique}
        for future, key in futures.items():
            results[key] = future.result()
    return results


def strip_sticker_materials(target: bpy.types.Object) -> None:
    """Unwrap sticker-layered materials back to their underlying stock/painted materials."""
    removed_groups: list[bpy.types.NodeTree] = []
    seen_groups: set[int] = set()
    for obj in importer.weapon_objects(target):
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or STICKER_BASE_MATERIAL_PROP not in mat.keys():
                continue
            base = _sticker_base_material(mat)
            if base is None:
                continue
            if mat.node_tree is not None:
                for node in mat.node_tree.nodes:
                    if (
                        node.type == "GROUP"
                        and node.node_tree is not None
                        and node.node_tree.name.startswith(STICKER_GROUP_PREFIX)
                    ):
                        ptr = node.node_tree.as_pointer()
                        if ptr not in seen_groups:
                            seen_groups.add(ptr)
                            removed_groups.append(node.node_tree)
            slot.material = base
            if mat.users == 0:
                bpy.data.materials.remove(mat)
    for ng in removed_groups:
        if ng.users == 0:
            bpy.data.node_groups.remove(ng)


def _uv1_name(body: bpy.types.Object) -> str:
    uv_layers = body.data.uv_layers
    if "UVMap.001" in uv_layers:
        return "UVMap.001"
    if len(uv_layers) >= 2:
        return uv_layers[1].name
    return uv_layers[0].name if uv_layers else "UVMap.001"


def _uv0_name(body: bpy.types.Object) -> str:
    uv_layers = body.data.uv_layers
    if "UVMap" in uv_layers:
        return "UVMap"
    return uv_layers[0].name if uv_layers else "UVMap"


def build_sticker_layer_nodegroup(
    name: str,
    spec: dict,
    albedo_img: bpy.types.Image,
    nrm_rough_img: bpy.types.Image,
    scratches_img: bpy.types.Image,
    wep_inputs_img: bpy.types.Image | None,
    sfx_mask_img: bpy.types.Image | None,
    holo_spec_img: bpy.types.Image | None,
    glitter_normal_img: bpy.types.Image | None,
    offset: tuple[float, float],
    scale: float,
    rotation_turns: float,
    wear: float,
    *,
    uv0_name: str = "UVMap",
    uv1_name: str = "UVMap.001",
    is_gap_mat: bool = False,
) -> bpy.types.ShaderNodeTree:
    """Create a ShaderNodeTree matching csgo_weapon_sticker.vfx / csgo_weapon_vulkan_50_ps.glsl.

    Every finish follows the same CS2 sticker pipeline:
    - UV1 sticker transform, playside/wep-input gate, CHANNEL_PACKED alpha cutout
    - HemiOct normal + roughness + self-illum from the raw RGBA normal/roughness texture
    - Automatic PBR colour fitting (g_vAlbedoLevels / metallic levels / tint / boost)
    - View-dependent holographic spectrum lookup U = mask.G + dot(V, N) + dot(V, L)
    - CS2 glitter: HemiOct facet normals from g_tGlitterNormalSticker0 tiled at
      g_flGlitterScaleSticker0 * 1.75, sin(reflect(V, facet) * 12) additive sparkle
      tinted by the fitted sticker albedo and masked by 1 - sfxMask.A
    - Exact scrape/wear math with paper backing reveal and scratch roughness
    - Additive emission (glitter + self-illum) composited over the weapon base
    """
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")

    iface = ng.interface
    iface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    iface.new_socket("Base Roughness", in_out="INPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Base Metallic", in_out="INPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Base Normal", in_out="INPUT", socket_type="NodeSocketVector")
    iface.new_socket("Base Alpha", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.0 if is_gap_mat else 1.0
    iface.new_socket("Base Coat Weight", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.0
    iface.new_socket("Base Coat Tint", in_out="INPUT", socket_type="NodeSocketColor").default_value = (1.0, 1.0, 1.0, 1.0)
    iface.new_socket("Base Thin Film", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.0
    iface.new_socket("Base Emission", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0.0, 0.0, 0.0, 1.0)
    iface.new_socket("Offset X", in_out="INPUT", socket_type="NodeSocketFloat").default_value = float(offset[0])
    iface.new_socket("Offset Y", in_out="INPUT", socket_type="NodeSocketFloat").default_value = float(offset[1])
    iface.new_socket("Scale", in_out="INPUT", socket_type="NodeSocketFloat").default_value = float(scale)
    iface.new_socket("Rotation Turns", in_out="INPUT", socket_type="NodeSocketFloat").default_value = float(rotation_turns)
    iface.new_socket("Wear", in_out="INPUT", socket_type="NodeSocketFloat").default_value = float(wear)

    iface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    iface.new_socket("Roughness", in_out="OUTPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Metallic", in_out="OUTPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Normal", in_out="OUTPUT", socket_type="NodeSocketVector")
    iface.new_socket("Alpha", in_out="OUTPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Coat Weight", in_out="OUTPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Coat Tint", in_out="OUTPUT", socket_type="NodeSocketColor")
    iface.new_socket("Thin Film Thickness", in_out="OUTPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Emission", in_out="OUTPUT", socket_type="NodeSocketColor")

    nodes = ng.nodes
    links = ng.links
    gin = nodes.new("NodeGroupInput")
    gout = nodes.new("NodeGroupOutput")

    def math_node(op: str, a=None, b=None, clamp: bool = False):
        n = nodes.new("ShaderNodeMath")
        n.operation = op
        n.use_clamp = clamp
        if a is not None:
            if isinstance(a, (int, float)):
                n.inputs[0].default_value = float(a)
            else:
                links.new(a, n.inputs[0])
        if b is not None:
            if isinstance(b, (int, float)):
                n.inputs[1].default_value = float(b)
            else:
                links.new(b, n.inputs[1])
        return n.outputs[0]

    def madd(value, multiplier, addend):
        n = nodes.new("ShaderNodeMath")
        n.operation = "MULTIPLY_ADD"
        for index, item in enumerate((value, multiplier, addend)):
            if isinstance(item, (int, float)):
                n.inputs[index].default_value = float(item)
            else:
                links.new(item, n.inputs[index])
        return n.outputs[0]

    def map_smoothstep(val, low, high):
        n = nodes.new("ShaderNodeMapRange")
        n.interpolation_type = "SMOOTHSTEP"
        n.clamp = True
        links.new(val, n.inputs["Value"])
        if isinstance(low, (int, float)):
            n.inputs["From Min"].default_value = float(low)
        else:
            links.new(low, n.inputs["From Min"])
        if isinstance(high, (int, float)):
            n.inputs["From Max"].default_value = float(high)
        else:
            links.new(high, n.inputs["From Max"])
        n.inputs["To Min"].default_value = 0.0
        n.inputs["To Max"].default_value = 1.0
        return n.outputs["Result"]

    def mix_float(a, b, fac):
        n = nodes.new("ShaderNodeMix")
        n.data_type = "FLOAT"
        n.clamp_factor = True
        if isinstance(fac, (int, float)):
            n.inputs["Factor"].default_value = float(fac)
        else:
            links.new(fac, n.inputs["Factor"])
        if isinstance(a, (int, float)):
            n.inputs["A"].default_value = float(a)
        else:
            links.new(a, n.inputs["A"])
        if isinstance(b, (int, float)):
            n.inputs["B"].default_value = float(b)
        else:
            links.new(b, n.inputs["B"])
        return n.outputs["Result"]

    def mix_color(a, b, fac, blend: str = "MIX"):
        n = nodes.new("ShaderNodeMix")
        n.data_type = "RGBA"
        n.blend_type = blend
        n.clamp_factor = True
        if isinstance(fac, (int, float)):
            n.inputs["Factor"].default_value = float(fac)
        else:
            links.new(fac, n.inputs["Factor"])
        if isinstance(a, tuple):
            n.inputs["A"].default_value = (tuple(a) + (1.0,))[:4] if len(a) < 4 else a
        else:
            links.new(a, n.inputs["A"])
        if isinstance(b, tuple):
            n.inputs["B"].default_value = (tuple(b) + (1.0,))[:4] if len(b) < 4 else b
        else:
            links.new(b, n.inputs["B"])
        return n.outputs["Result"]

    def vmath(op: str, a, b=None):
        n = nodes.new("ShaderNodeVectorMath")
        n.operation = op
        for index, item in enumerate((a, b)):
            if item is None:
                continue
            if isinstance(item, (int, float)):
                n.inputs[index].default_value = (float(item), float(item), float(item))
            elif isinstance(item, tuple):
                values = tuple(float(v) for v in item[:3])
                n.inputs[index].default_value = (values + (0.0, 0.0, 0.0))[:3]
            else:
                links.new(item, n.inputs[index])
        return n.outputs["Vector"]

    def vvalue(op: str, a, b=None):
        n = nodes.new("ShaderNodeVectorMath")
        n.operation = op
        for index, item in enumerate((a, b)):
            if item is None:
                continue
            if isinstance(item, (int, float)):
                n.inputs[index].default_value = (float(item), float(item), float(item))
            elif isinstance(item, tuple):
                values = tuple(float(v) for v in item[:3])
                n.inputs[index].default_value = (values + (0.0, 0.0, 0.0))[:3]
            else:
                links.new(item, n.inputs[index])
        return n.outputs["Value"]

    def vscale(value, factor):
        n = nodes.new("ShaderNodeVectorMath")
        n.operation = "SCALE"
        if isinstance(value, tuple):
            n.inputs[0].default_value = value
        else:
            links.new(value, n.inputs[0])
        if isinstance(factor, (int, float)):
            n.inputs["Scale"].default_value = float(factor)
        else:
            links.new(factor, n.inputs["Scale"])
        return n.outputs["Vector"]

    def splat(value):
        if isinstance(value, (int, float)):
            return (float(value), float(value), float(value))
        n = nodes.new("ShaderNodeCombineXYZ")
        for name in ("X", "Y", "Z"):
            links.new(value, n.inputs[name])
        return n.outputs["Vector"]

    def combine_xyz(x, y, z):
        n = nodes.new("ShaderNodeCombineXYZ")
        for name, item in zip(("X", "Y", "Z"), (x, y, z)):
            if isinstance(item, (int, float)):
                n.inputs[name].default_value = float(item)
            else:
                links.new(item, n.inputs[name])
        return n.outputs["Vector"]

    def separate_xyz(value):
        n = nodes.new("ShaderNodeSeparateXYZ")
        links.new(value, n.inputs[0])
        return n.outputs

    def clamp01(value):
        return math_node("ADD", value, 0.0, clamp=True)

    def clamp_vector(value, low=0.0, high=1.0):
        top = vmath("MINIMUM", vmath("MAXIMUM", value, low), high)
        return top

    def luma_of(value):
        return vvalue("DOT_PRODUCT", value, stickers_mod.LUMA)

    def tangent_normal_map(encoded_color, uv_map):
        n = nodes.new("ShaderNodeNormalMap")
        n.space = "TANGENT"
        n.uv_map = uv_map
        n.inputs["Strength"].default_value = 1.0
        links.new(encoded_color, n.inputs["Color"])
        return n.outputs["Normal"]

    def encode_normal(vector):
        return vmath("ADD", vscale(vector, 0.5), (0.5, 0.5, 0.5))

    ZERO = (0.0, 0.0, 0.0)
    ONE = (1.0, 1.0, 1.0)

    is_metallic = bool(spec["is_metallic"])
    is_holo = bool(spec["is_holo"] or spec["is_lenticular"])
    is_glitter = bool(spec["is_glitter"])
    paper_backing = bool(spec["paper_backing"])
    preserve_rough = bool(spec["preserve_roughness"])
    automatic_pbr = bool(spec["automatic_pbr"])
    legacy_tint = bool(spec["legacy_tint_multiply"])
    self_illum = bool(spec["self_illum"])
    foil_uses_glitter = bool(spec["foil_uses_glitter_mask"])
    color_tint = tuple(spec["color_tint"])
    color_boost = float(spec["color_boost"])
    sfx_boost = float(spec["sfx_color_boost"])
    tint_saturate = float(spec["tint_saturate"])
    glitter_scale = float(spec["glitter_scale"])
    wear_bias = tuple(spec["wear_bias"])
    wear_scratches = float(spec["wear_scratches"])
    clamp_spec_v = bool(spec["clamp_spectrum_v"])

    # ------------------------------------------------------------------
    # 1. UV1 (TEXCOORD_1) -> Source 2 top-down space & sticker transform
    # ------------------------------------------------------------------
    uv1 = nodes.new("ShaderNodeUVMap")
    uv1.uv_map = uv1_name
    sep1 = nodes.new("ShaderNodeSeparateXYZ")
    links.new(uv1.outputs["UV"], sep1.inputs[0])
    u1 = sep1.outputs["X"]
    v1_s2 = math_node("SUBTRACT", 1.0, sep1.outputs["Y"])

    # Playside gate: u1 > -1.0 (backside is placed in [-2, -1])
    is_playside = math_node("GREATER_THAN", u1, -1.0)

    # p = ((uv1 - 0.5) - offset) * scale
    u_centered = math_node("SUBTRACT", math_node("SUBTRACT", u1, 0.5), gin.outputs["Offset X"])
    v_centered = math_node("SUBTRACT", math_node("SUBTRACT", v1_s2, 0.5), gin.outputs["Offset Y"])
    px = math_node("MULTIPLY", u_centered, gin.outputs["Scale"])
    py = math_node("MULTIPLY", v_centered, gin.outputs["Scale"])

    # Rotation: angle = rotation_turns * 2 * pi
    angle = math_node("MULTIPLY", gin.outputs["Rotation Turns"], 2.0 * math.pi)
    c_ang = math_node("COSINE", angle)
    s_ang = math_node("SINE", angle)
    su = math_node("ADD", math_node("SUBTRACT", math_node("MULTIPLY", px, c_ang), math_node("MULTIPLY", py, s_ang)), 0.5)
    sv_s2 = math_node("ADD", math_node("ADD", math_node("MULTIPLY", px, s_ang), math_node("MULTIPLY", py, c_ang)), 0.5)

    # Strict bounds mask: su, sv_s2 in [0, 1] and is_playside
    in_u = math_node("MULTIPLY", math_node("GREATER_THAN", su, 0.0), math_node("LESS_THAN", su, 1.0))
    in_v = math_node("MULTIPLY", math_node("GREATER_THAN", sv_s2, 0.0), math_node("LESS_THAN", sv_s2, 1.0))
    in_bounds = math_node("MULTIPLY", math_node("MULTIPLY", in_u, in_v), is_playside)

    # Clamped Source 2 UV (top-down) and Blender UV (bottom-up)
    su_c = clamp01(su)
    sv_c = clamp01(sv_s2)
    sv_bl = math_node("SUBTRACT", 1.0, sv_c)
    sticker_uv = combine_xyz(su_c, sv_bl, 0.0)

    # ------------------------------------------------------------------
    # 2. Weapon Sticker Inputs (g_tStickerWepInputs on UV0): R=mask, G=cavity
    # ------------------------------------------------------------------
    if wep_inputs_img is not None and not is_gap_mat:
        uv0 = nodes.new("ShaderNodeUVMap")
        uv0.uv_map = uv0_name
        wep_tex = nodes.new("ShaderNodeTexImage")
        wep_tex.image = wep_inputs_img
        links.new(uv0.outputs["UV"], wep_tex.inputs["Vector"])
        wep_sep = nodes.new("ShaderNodeSeparateColor")
        links.new(wep_tex.outputs["Color"], wep_sep.inputs["Color"])
        sticker_mask = wep_sep.outputs["Red"]
        sticker_cavity = wep_sep.outputs["Green"]
    else:
        sticker_mask = 1.0
        sticker_cavity = 0.5

    # ------------------------------------------------------------------
    # 3. Sticker Albedo + WearMask (Alpha, CHANNEL_PACKED, sRGB colour)
    # ------------------------------------------------------------------
    alb_tex = nodes.new("ShaderNodeTexImage")
    alb_tex.image = albedo_img
    alb_tex.extension = "EXTEND"
    links.new(sticker_uv, alb_tex.inputs["Vector"])
    albedo_raw = alb_tex.outputs["Color"]
    wear_mask = alb_tex.outputs["Alpha"]

    cutout = math_node("MULTIPLY", wear_mask, 12.75, clamp=True)
    base_alpha = math_node("MULTIPLY", math_node("MULTIPLY", cutout, sticker_mask), in_bounds)

    # ------------------------------------------------------------------
    # 4. Normal + Roughness (+ self-illum mask): raw RGBA texture
    #    RG = HemiOct tangent normal, B = roughness, A = self-illum mask
    # ------------------------------------------------------------------
    nrm_tex = nodes.new("ShaderNodeTexImage")
    nrm_tex.image = nrm_rough_img
    nrm_tex.extension = "EXTEND"
    links.new(sticker_uv, nrm_tex.inputs["Vector"])
    nrm_sep = nodes.new("ShaderNodeSeparateColor")
    links.new(nrm_tex.outputs["Color"], nrm_sep.inputs["Color"])
    nr_r = nrm_sep.outputs["Red"]
    nr_g = nrm_sep.outputs["Green"]
    sticker_rough = nrm_sep.outputs["Blue"]
    selfillum_mask = nrm_tex.outputs["Alpha"]

    # HemiOct decode (matches Source2Viewer's auto-decoded OpenGL normal, no G flip):
    #   x = R + G - 256/255, y = R - G, z = 1 - |x| - |y|
    nh_x = math_node("SUBTRACT", math_node("ADD", nr_r, nr_g), 1.00392162799835205)
    nh_y = math_node("SUBTRACT", nr_r, nr_g)
    nh_z = math_node("SUBTRACT", math_node("SUBTRACT", 1.0, math_node("ABSOLUTE", nh_x)), math_node("ABSOLUTE", nh_y))
    sticker_ts = vmath("NORMALIZE", combine_xyz(nh_x, nh_y, nh_z))

    # ------------------------------------------------------------------
    # 5. SFX mask: R = holo mask, G = spectrum U phase, B = spectrum V,
    #    A = 1 - glitter coverage (inverted when the vmat was compiled)
    # ------------------------------------------------------------------
    sfx_sep = None
    sfx_smooth = None
    glitter_amount = None
    holo_mask = None
    holo_phase = None
    holo_v = None
    if sfx_mask_img is not None and (is_holo or is_glitter or foil_uses_glitter):
        sfx_tex = nodes.new("ShaderNodeTexImage")
        sfx_tex.image = sfx_mask_img
        sfx_tex.extension = "EXTEND"
        sfx_tex.interpolation = "Linear"
        links.new(sticker_uv, sfx_tex.inputs["Vector"])
        sfx_pt = nodes.new("ShaderNodeTexImage")
        sfx_pt.image = sfx_mask_img
        sfx_pt.extension = "EXTEND"
        sfx_pt.interpolation = "Closest"
        links.new(sticker_uv, sfx_pt.inputs["Vector"])
        sfx_smooth = sfx_pt.outputs["Alpha"]
        sfx_rgb = mix_color(sfx_pt.outputs["Color"], sfx_tex.outputs["Color"], sfx_smooth)
        sfx_sep = nodes.new("ShaderNodeSeparateColor")
        links.new(sfx_rgb, sfx_sep.inputs["Color"])
        holo_mask = sfx_sep.outputs["Red"]
        holo_phase = sfx_sep.outputs["Green"]
        holo_v = sfx_sep.outputs["Blue"]
        glitter_amount = math_node("SUBTRACT", 1.0, sfx_tex.outputs["Alpha"])

    metal_flag = 1.0 if is_metallic else 0.0
    if is_glitter and glitter_amount is not None:
        metal_factor = math_node("MAXIMUM", math_node("MULTIPLY", glitter_amount, stickers_mod.GLITTER_METALLIC), metal_flag)
    else:
        metal_factor = metal_flag
    if foil_uses_glitter and glitter_amount is not None:
        metal_factor = math_node("MAXIMUM", metal_factor, glitter_amount)
    metal_factor_socket = metal_factor if not isinstance(metal_factor, float) else None

    # ------------------------------------------------------------------
    # 6. Automatic PBR Color Fitting (g_bAutomaticPBRColorFittingSticker0)
    # ------------------------------------------------------------------
    def fit_albedo(albedo_socket, metallic, tint, tint_sat, boost, legacy, automatic):
        if not automatic:
            if not is_metallic:
                return albedo_socket
            gray = splat(luma_of(albedo_socket))
            tone = mix_color(albedo_socket, gray, float(tint_sat))
            result = vmath("MULTIPLY", tone, tint)
            if legacy:
                result = vscale(result, boost)
            return result
        pure_dielectric = (
            isinstance(metallic, float)
            and metallic == 0.0
            and tint == (1.0, 1.0, 1.0)
            and boost == 1.0
            and not legacy
        )
        if pure_dielectric:
            direction = vscale(vmath("NORMALIZE", vmath("MAXIMUM", albedo_socket, 0.0003)), 1.06)
            l_dir = luma_of(direction)
            dark_l = luma_of(clamp_vector(albedo_socket))
            src_xyz = separate_xyz(albedo_socket)
            maximum = math_node("MAXIMUM", math_node("MAXIMUM", src_xyz["X"], src_xyz["Y"]), src_xyz["Z"])
            exponent = math_node("POWER", maximum, stickers_mod.ALBEDO_LEVELS[1], clamp=True)
            base_x = stickers_mod.ALBEDO_LEVELS[0]
            lz = stickers_mod.ALBEDO_LEVELS[2]
            k1 = math_node("DIVIDE", base_x * stickers_mod.BASE_GAIN, l_dir)
            term1 = vscale(direction, k1)
            term2 = vscale(direction, mix_float(base_x, lz, exponent))
            fit = vmath("MAXIMUM", term1, term2)
            weight = math_node("POWER", map_smoothstep(dark_l, 0.0003, base_x), 0.5)
            return mix_color(splat(base_x), fit, weight)
        tinted = mix_color((1.0, 1.0, 1.0, 1.0), (tint[0], tint[1], tint[2], 1.0), metallic)
        sat_fac = math_node("MULTIPLY", metallic, float(tint_sat)) if not isinstance(metallic, float) else metallic * float(tint_sat)
        if legacy:
            gray = splat(luma_of(albedo_socket))
            mixed = mix_color(albedo_socket, gray, sat_fac)
            work = clamp_vector(vmath("MULTIPLY", mixed, tinted))
            source = work
        else:
            scaled = vmath("MULTIPLY", tinted, albedo_socket)
            work = mix_color(scaled, tinted, sat_fac)
            source = albedo_socket
        # direction = normalize(max(0.0003, work)) * 1.06
        direction = vscale(vmath("NORMALIZE", vmath("MAXIMUM", work, 0.0003)), 1.06)
        l_dir = luma_of(direction)
        # dark_l = luma(saturate(source * boost))
        source_boost = vscale(source, boost)
        dark_l = luma_of(clamp_vector(source_boost))
        src_xyz = separate_xyz(source)
        maximum = math_node("MAXIMUM", math_node("MAXIMUM", src_xyz["X"], src_xyz["Y"]), src_xyz["Z"])
        exponent = math_node("POWER", math_node("MULTIPLY", maximum, boost), stickers_mod.ALBEDO_LEVELS[1], clamp=True)
        dark_mix = math_node("SUBTRACT", 1.0, map_smoothstep(dark_l, 0.0156, 0.55))
        metallic_levels = mix_color(
            (stickers_mod.METALLIC_ALBEDO_LEVELS + (1.0,)),
            (stickers_mod.DARK_METALLIC_ALBEDO_LEVELS + (1.0,)),
            dark_mix,
        )
        levels = mix_color((stickers_mod.ALBEDO_LEVELS + (1.0,)), metallic_levels, metallic)
        lv_xyz = separate_xyz(levels)
        lx = lv_xyz["X"]
        lz = lv_xyz["Z"]
        base_x = mix_float(stickers_mod.ALBEDO_LEVELS[0], stickers_mod.DARK_METALLIC_ALBEDO_LEVELS[0], metallic)
        k1 = math_node("DIVIDE", math_node("MULTIPLY", base_x, stickers_mod.BASE_GAIN), l_dir)
        term1 = vscale(direction, k1)
        term2 = vscale(direction, mix_float(lx, lz, exponent))
        fit = vmath("MAXIMUM", term1, term2)
        extra = vmath("MINIMUM", vmath("ADD", fit, splat(dark_l)), splat(lz))
        boost_weight = max(0.0, boost - 1.0) / stickers_mod.COLOR_BOOST_FACTOR
        inner = mix_color(fit, extra, boost_weight)
        weight = math_node("POWER", map_smoothstep(dark_l, 0.0003, base_x), 0.5)
        return mix_color(splat(base_x), inner, weight)

    fitted_albedo = fit_albedo(
        albedo_raw,
        metal_factor_socket if metal_factor_socket is not None else float(metal_factor),
        color_tint,
        tint_saturate,
        color_boost,
        legacy_tint,
        automatic_pbr,
    )

    # Self-illum emission (g_bSelfIllumSticker0): fitted albedo * mask * 2
    if self_illum:
        self_emission = vscale(vmath("MULTIPLY", fitted_albedo, splat(selfillum_mask)), 2.0)
    else:
        self_emission = ZERO

    # ------------------------------------------------------------------
    # 7. Holographic / Lenticular spectrum (g_tHoloSpectrumSticker0)
    #    U = mask.G + dot(V, N) + dot(V, L), V = mask.B
    # ------------------------------------------------------------------
    geom = nodes.new("ShaderNodeNewGeometry")

    def fit_holo(spectrum):
        luma_v = luma_of(clamp_vector(vscale(spectrum, sfx_boost)))
        direction = vscale(vmath("NORMALIZE", vmath("MAXIMUM", spectrum, 0.0003)), 1.06)
        l_dir = luma_of(direction)
        sp_xyz = separate_xyz(spectrum)
        maximum = math_node("MAXIMUM", math_node("MAXIMUM", sp_xyz["X"], sp_xyz["Y"]), sp_xyz["Z"])
        exponent = math_node("POWER", math_node("MULTIPLY", maximum, sfx_boost), stickers_mod.HOLO_ALBEDO_LEVELS[1], clamp=True)
        k1 = math_node("DIVIDE", stickers_mod.HOLO_ALBEDO_LEVELS[0] * stickers_mod.BASE_GAIN, l_dir)
        term1 = vscale(direction, k1)
        term2 = vscale(direction, mix_float(stickers_mod.HOLO_ALBEDO_LEVELS[0], stickers_mod.HOLO_ALBEDO_LEVELS[2], exponent))
        fit = vmath("MAXIMUM", term1, term2)
        extra = vmath("MINIMUM", vmath("ADD", fit, splat(math_node("MULTIPLY", luma_v, sfx_boost))), splat(stickers_mod.HOLO_ALBEDO_LEVELS[2]))
        inner = mix_color(fit, extra, max(0.0, sfx_boost - 1.0) / stickers_mod.COLOR_BOOST_FACTOR)
        weight = math_node("POWER", map_smoothstep(luma_v, 0.0003, stickers_mod.HOLO_ALBEDO_LEVELS[0]), 0.5)
        return mix_color(splat(stickers_mod.HOLO_ALBEDO_LEVELS[0]), inner, weight)

    if is_holo and sfx_sep is not None and holo_spec_img is not None:
        v_dot_n = vvalue("DOT_PRODUCT", geom.outputs["Incoming"], geom.outputs["Normal"])
        v_dot_l = vvalue("DOT_PRODUCT", geom.outputs["Incoming"], stickers_mod.HOLO_LIGHT_DIR)
        phase_u = math_node("ADD", math_node("ADD", holo_phase, v_dot_n), v_dot_l)
        if clamp_spec_v:
            tex_h = int(holo_spec_img.size[1]) if len(holo_spec_img.size) > 1 and holo_spec_img.size[1] > 0 else 256
            eps_v = 0.5 / float(tex_h)
            phase_v = math_node("MINIMUM", math_node("MAXIMUM", holo_v, eps_v), 1.0 - eps_v)
        else:
            phase_v = holo_v
        spec_uv = combine_xyz(phase_u, math_node("SUBTRACT", 1.0, phase_v), 0.0)
        spec_tex = nodes.new("ShaderNodeTexImage")
        spec_tex.image = holo_spec_img
        spec_tex.extension = "REPEAT"
        spec_tex.interpolation = "Linear"
        links.new(spec_uv, spec_tex.inputs["Vector"])
        spec_pt = nodes.new("ShaderNodeTexImage")
        spec_pt.image = holo_spec_img
        spec_pt.extension = "REPEAT"
        spec_pt.interpolation = "Closest"
        links.new(spec_uv, spec_pt.inputs["Vector"])
        spec_col = (
            mix_color(spec_pt.outputs["Color"], spec_tex.outputs["Color"], sfx_smooth)
            if sfx_smooth is not None
            else spec_tex.outputs["Color"]
        )
        holo_fit = fit_holo(spec_col) if automatic_pbr else spec_col
        albedo_shaded = mix_color(fitted_albedo, holo_fit, holo_mask)
        metal_after = math_node("MULTIPLY", metal_factor, math_node("SUBTRACT", 1.0, holo_mask))
    else:
        albedo_shaded = fitted_albedo
        metal_after = metal_factor

    # ------------------------------------------------------------------
    # 8. CS2 glitter micro-flakes (additive, view-dependent emission)
    # ------------------------------------------------------------------
    glitter_emission = None
    glint_perturb = None
    if is_glitter and sfx_sep is not None and glitter_normal_img is not None and glitter_amount is not None:
        tile = glitter_scale * stickers_mod.GLITTER_TILE_SCALE
        # Source2 samples g_tGlitterNormalSticker0 at uv*G (filtered) and (uv+0.5)*G (LOD 0 / point).
        # Blender's image V is bottom-up, so V = 1 - v_source * G keeps the pattern aligned.
        uv_a = combine_xyz(math_node("MULTIPLY", su_c, tile), math_node("SUBTRACT", 1.0, math_node("MULTIPLY", sv_c, tile)), 0.0)
        uv_b = combine_xyz(
            math_node("MULTIPLY", math_node("ADD", su_c, 0.5), tile),
            math_node("SUBTRACT", 1.0, math_node("MULTIPLY", math_node("ADD", sv_c, 0.5), tile)),
            0.0,
        )

        def glitter_sample(uv_socket, interpolation):
            tex = nodes.new("ShaderNodeTexImage")
            tex.image = glitter_normal_img
            tex.interpolation = interpolation
            tex.extension = "REPEAT"
            links.new(uv_socket, tex.inputs["Vector"])
            return tex

        def glitter_spark(sine_vec):
            # neg = saturate(-s); low = saturate(0.15 - s); hi = max(0, s - 0.99) * 100
            neg = vmath("MINIMUM", vmath("MAXIMUM", vscale(sine_vec, -1.0), ZERO), ONE)
            neg4 = math_node("POWER", luma_of(neg), 4.0)
            low = vmath("MINIMUM", vmath("MAXIMUM", vmath("SUBTRACT", 0.15, sine_vec), ZERO), ONE)
            dot_low = math_node("MULTIPLY", luma_of(low), 0.25)
            base_scalar = math_node("ADD", neg4, dot_low)
            hi = vscale(vmath("MAXIMUM", vmath("SUBTRACT", sine_vec, 0.99), ZERO), 100.0)
            hi_xyz = separate_xyz(hi)
            hi_yzx = combine_xyz(hi_xyz["Y"], hi_xyz["Z"], hi_xyz["X"])
            hi4 = vmath("POWER", hi_yzx, 4.0)
            term3 = vscale(vmath("ADD", hi, hi4), 3.0)  # (hi + hi.yzx^4) * 4 * 0.75
            return vmath("ADD", term3, splat(base_scalar))

        def glitter_flakes(tex, *, scale_by_z: bool):
            sep = nodes.new("ShaderNodeSeparateColor")
            links.new(tex.outputs["Color"], sep.inputs["Color"])
            gx = math_node("SUBTRACT", math_node("ADD", sep.outputs["Red"], sep.outputs["Green"]), 1.00392162799835205)
            # In Blender's +V tangent frame, gy = G - R already matches DecodeGlitterNormal's y-flip.
            gy = math_node("SUBTRACT", sep.outputs["Green"], sep.outputs["Red"])
            gz = math_node("SUBTRACT", math_node("SUBTRACT", 1.0, math_node("ABSOLUTE", gx)), math_node("ABSOLUTE", gy))
            n = vmath("NORMALIZE", combine_xyz(gx, gy, gz))
            facet = tangent_normal_map(encode_normal(n), uv1_name)
            if scale_by_z:
                n_z = separate_xyz(n)["Z"]
                flake_ts = vscale(n, n_z)
                # HLSL reflect(I, v) = I - 2 * dot(I, v) * v without re-normalizing v,
                # whereas Blender's Normal Map and VectorMath REFLECT normalize their normal.
                scaled_facet = vscale(facet, n_z)
                dot_iv = vvalue("DOT_PRODUCT", geom.outputs["Incoming"], scaled_facet)
                reflected = vmath("SUBTRACT", geom.outputs["Incoming"], vscale(scaled_facet, math_node("MULTIPLY", dot_iv, 2.0)))
            else:
                flake_ts = n
                reflected = vmath("REFLECT", geom.outputs["Incoming"], facet)
            sine = vmath("SINE", vscale(reflected, 12.0))
            spark = vmath("MULTIPLY", glitter_spark(sine), splat(tex.outputs["Alpha"]))
            return spark, flake_ts

        # Layer 1: filtered read, scaled by z; Layer 2: LOD 0 offset read, unscaled by z.
        tex_a = glitter_sample(uv_a, "Linear")
        tex_b = glitter_sample(uv_b, "Closest")
        flake_a, glint_n_a = glitter_flakes(tex_a, scale_by_z=True)
        flake_b, glint_n_b = glitter_flakes(tex_b, scale_by_z=False)
        spark = vmath("MAXIMUM", flake_a, flake_b)
        # Glitter emission = spark * fitted dielectric albedo * sfxBoost * (1 - sfx.A)
        if (
            metal_factor_socket is None
            and float(metal_factor) == 0.0
            and color_tint == (1.0, 1.0, 1.0)
            and color_boost == 1.0
            and not legacy_tint
            and not is_metallic
        ):
            glitter_base = fitted_albedo
        else:
            glitter_base = fit_albedo(albedo_raw, 0.0, (1.0, 1.0, 1.0), 0.0, 1.0, False, automatic_pbr)
        glitter_emission = vscale(vscale(vmath("MULTIPLY", spark, glitter_base), sfx_boost), glitter_amount)
        # Both glitter layers tilt the sticker normal xy by tilt = 0.04 * glitterAmount
        # (layer 2 weighted by offsetFlakeTexel.a, matching csgo_sticker_ps.slang).
        tilt = math_node("MULTIPLY", glitter_amount, 0.04)
        glint_a_xyz = separate_xyz(glint_n_a)
        glint_b_xyz = separate_xyz(glint_n_b)
        perturb_a = vscale(combine_xyz(glint_a_xyz["X"], glint_a_xyz["Y"], 0.0), tilt)
        perturb_b = vscale(
            combine_xyz(glint_b_xyz["X"], glint_b_xyz["Y"], 0.0),
            math_node("MULTIPLY", tilt, tex_b.outputs["Alpha"]),
        )
        glint_perturb = vmath("ADD", perturb_a, perturb_b)

    # Sticker tangent normal (+ glitter facet perturbation); radial edge tilt is applied after wear alpha
    ts_normal = vmath("ADD", sticker_ts, glint_perturb) if glint_perturb is not None else sticker_ts
    ts_normal = vmath("NORMALIZE", ts_normal)

    # ------------------------------------------------------------------
    # 9. Exact CS2 scrape / wear math with paper backing reveal
    # ------------------------------------------------------------------
    wear_in = gin.outputs["Wear"]
    has_wear = math_node("GREATER_THAN", wear_in, 0.0001)

    scr_tex = nodes.new("ShaderNodeTexImage")
    scr_tex.image = scratches_img
    scr_tex.extension = "EXTEND"
    links.new(sticker_uv, scr_tex.inputs["Vector"])
    scr_sep = nodes.new("ShaderNodeSeparateColor")
    links.new(scr_tex.outputs["Color"], scr_sep.inputs["Color"])

    scr_min = math_node("MINIMUM", wear_scratches, scr_sep.outputs["Red"])
    scr_inv = math_node("SUBTRACT", 1.0, scr_min)
    scr_mask = mix_float(scr_inv, math_node("MULTIPLY", scr_inv, 0.5), wear_in)

    # eff_wear = saturate(wear + 2*(cavity - 0.5)*smoothstep(1, 0.85, wear)*wear)
    inv_ss = math_node("SUBTRACT", 1.0, map_smoothstep(wear_in, 0.85, 1.0))
    cav_delta = math_node("MULTIPLY", math_node("MULTIPLY", math_node("SUBTRACT", sticker_cavity, 0.5), 2.0), inv_ss)
    eff_wear = math_node("ADD", wear_in, math_node("MULTIPLY", cav_delta, wear_in), clamp=True)

    mask_remap = math_node("MULTIPLY", math_node("SUBTRACT", wear_mask, 0.078431375), 1.08510637, clamp=True)
    bias_x = float(wear_bias[0])
    bias_y = float(wear_bias[1])
    mask_pow = math_node("POWER", mask_remap, bias_x * bias_x)
    wear_thresh = math_node("SUBTRACT", eff_wear, mask_pow, clamp=True)

    rgb_worn = albedo_shaded
    if paper_backing:
        paper_thresh = math_node("ADD", math_node("MULTIPLY", wear_thresh, 2.0, clamp=True), math_node("MULTIPLY", bias_y, eff_wear))
        paper_hi = math_node("ADD", paper_thresh, 0.1)
        paper_fac = map_smoothstep(scr_mask, paper_thresh, paper_hi)
        paper_lum = mix_float(0.7, math_node("ADD", 0.2, math_node("MULTIPLY", 0.4, scr_mask)), eff_wear)
        rgb_worn = mix_color(splat(paper_lum), albedo_shaded, paper_fac)

    peel_bias = 0.5 if paper_backing else ((bias_y * (0.5 if bias_y > 0.0 else 0.25)) + 0.5) * 0.5
    peel_thresh = math_node("SUBTRACT", math_node("MULTIPLY", wear_thresh, 1.0 + peel_bias), peel_bias, clamp=True)
    peel_hi = math_node("ADD", peel_thresh, 0.1)
    peel_alpha = map_smoothstep(scr_mask, peel_thresh, peel_hi)

    scr_rgb_socket = splat(scr_mask)
    rgb_darkened = mix_color(
        rgb_worn,
        vmath("MULTIPLY", rgb_worn, scr_rgb_socket),
        math_node("MULTIPLY", eff_wear, 0.3),
    )
    final_rgb = mix_color(albedo_shaded, rgb_darkened, has_wear)
    final_alpha = math_node("MULTIPLY", base_alpha, mix_float(1.0, peel_alpha, has_wear))

    # Translucent and worn edges tilt the normal radially from the sticker center
    # (csgo_sticker_ps.slang: normal.xy = mix(stickerCoord - vec2(0.5), normal.xy, alpha)).
    # V is negated to match Blender's +V tangent frame.
    ts_xyz = separate_xyz(ts_normal)
    edge_x = math_node("SUBTRACT", su_c, 0.5)
    edge_y = math_node("SUBTRACT", 0.5, sv_c)
    tilted_x = mix_float(edge_x, ts_xyz["X"], final_alpha)
    tilted_y = mix_float(edge_y, ts_xyz["Y"], final_alpha)
    ts_normal_tilted = vmath("NORMALIZE", combine_xyz(tilted_x, tilted_y, ts_xyz["Z"]))
    sticker_normal = tangent_normal_map(encode_normal(ts_normal_tilted), uv1_name)

    if not is_metallic and not preserve_rough:
        rough_thresh = map_smoothstep(eff_wear, 0.0, 0.35)
        is_scratched = math_node("LESS_THAN", scr_mask, rough_thresh)
        worn_rough = mix_float(sticker_rough, 0.8, is_scratched)
        final_rough = mix_float(sticker_rough, worn_rough, has_wear)
    else:
        final_rough = sticker_rough

    # ------------------------------------------------------------------
    # 10. Composite sticker surface + emission over the weapon base
    # ------------------------------------------------------------------
    out_color = mix_color(gin.outputs["Base Color"], final_rgb, final_alpha)
    out_rough = mix_float(gin.outputs["Base Roughness"], final_rough, final_alpha)
    out_metal = mix_float(gin.outputs["Base Metallic"], metal_after, final_alpha)

    nrm_mix = nodes.new("ShaderNodeMix")
    nrm_mix.data_type = "VECTOR"
    nrm_mix.clamp_factor = True
    links.new(final_alpha, nrm_mix.inputs["Factor"])
    links.new(gin.outputs["Base Normal"], nrm_mix.inputs["A"])
    links.new(sticker_normal, nrm_mix.inputs["B"])
    out_normal = vmath("NORMALIZE", nrm_mix.outputs["Result"])

    out_alpha = math_node("MAXIMUM", gin.outputs["Base Alpha"], final_alpha)
    inverse_alpha = math_node("SUBTRACT", 1.0, final_alpha)
    out_coat = math_node("MULTIPLY", gin.outputs["Base Coat Weight"], inverse_alpha, clamp=True)
    out_film = math_node("MULTIPLY", gin.outputs["Base Thin Film"], inverse_alpha)

    sticker_emission = self_emission if glitter_emission is None else vmath("ADD", self_emission, glitter_emission)
    out_emission = mix_color(gin.outputs["Base Emission"], sticker_emission, final_alpha)

    links.new(out_color, gout.inputs["Color"])
    links.new(out_rough, gout.inputs["Roughness"])
    links.new(out_metal, gout.inputs["Metallic"])
    links.new(out_normal, gout.inputs["Normal"])
    links.new(out_alpha, gout.inputs["Alpha"])
    links.new(out_coat, gout.inputs["Coat Weight"])
    links.new(gin.outputs["Base Coat Tint"], gout.inputs["Coat Tint"])
    links.new(out_film, gout.inputs["Thin Film Thickness"])
    links.new(out_emission, gout.inputs["Emission"])
    return ng


def _rebuild_body_stickers(
    session: Session,
    target: bpy.types.Object,
    items: list[AppliedSticker],
    *,
    remap: bool = False,
) -> list[AppliedSticker]:
    """Strip any existing sticker layers on target and rebuild shader layers for `items`."""
    had_weather = any(
        weather_coat._has_surface_weather_node(sl.material)
        for obj in importer.weapon_objects(target)
        if obj.type == "MESH"
        for sl in obj.material_slots
        if sl.material is not None
    )
    strip_sticker_materials(target)
    if not items:
        return []

    body, body_kind = _active_body(target)
    if body is None:
        raise RuntimeError("No weapon mesh found for stickers.")
    main_slot, gap_slot, body_vmat = _find_body_slots(body)
    if main_slot is None or not body_vmat:
        raise RuntimeError(f"{body.name} has no material stickers can be applied to.")

    defaults = stickers_mod.parse_body_vmat_slots(session.material(body_vmat))
    model_path = _weapon_model_path(session, target)
    if model_path:
        markup = session.sticker_markup(model_path)
        defaults = stickers_mod.merge_body_slots(defaults, markup.get(body_kind))

    if remap:
        items = stickers_mod.remap_stickers_for_body(items, defaults)

    sorted_items = sorted(items, key=lambda s: s.slot)
    item_specs: list[tuple[AppliedSticker, dict]] = []
    tex_requests: list[tuple[str, bool]] = [(SCRATCHES_VTEX, True)]
    if defaults.weapon_inputs:
        tex_requests.append((defaults.weapon_inputs, True))
    for item in sorted_items:
        vmat_path = f"stickers/{item.material}.vmat"
        spec = stickers_mod.sticker_material_spec(session.material(vmat_path), item.material, item.label or item.kit_name)
        if not spec["albedo"]:
            raise RuntimeError(f"Sticker '{item.label or item.material}' has no albedo texture.")
        item_specs.append((item, spec))
        tex_requests.append((spec["albedo"], False))
        tex_requests.append((spec["normal_roughness"], True))
        if spec["is_holo"] or spec["is_lenticular"] or spec["is_glitter"] or spec["foil_uses_glitter_mask"]:
            tex_requests.append((spec["sfx_mask"], True))
        if spec["is_holo"] or spec["is_lenticular"]:
            tex_requests.append((spec["holo_spectrum"], False))
        if spec["is_glitter"]:
            tex_requests.append((spec["glitter_normal"], True))

    exported = _export_textures_parallel(session, tex_requests)

    wep_inputs_img = (
        _load_image_packed(exported[(defaults.weapon_inputs, True)], colorspace="Non-Color", channel_packed=True)
        if defaults.weapon_inputs
        else None
    )
    scratches_img = _load_image_packed(exported[(SCRATCHES_VTEX, True)], colorspace="Non-Color", channel_packed=True)

    uv0_name = _uv0_name(body)
    uv1_name = _uv1_name(body)

    prepared = []
    updated_items: list[AppliedSticker] = []
    for item, spec in item_specs:
        alb_img = _load_image_packed(exported[(spec["albedo"], False)], colorspace="sRGB", channel_packed=True)
        # Raw RGBA: RG = HemiOct tangent normal, B = roughness, A = self-illum mask.
        nrm_img = _load_image_packed(exported[(spec["normal_roughness"], True)], colorspace="Non-Color", channel_packed=True)
        sfx_img = None
        holo_img = None
        glitter_img = None
        if spec["is_holo"] or spec["is_lenticular"] or spec["is_glitter"] or spec["foil_uses_glitter_mask"]:
            sfx_img = _load_image_packed(exported[(spec["sfx_mask"], True)], colorspace="Non-Color", channel_packed=True)
        if spec["is_holo"] or spec["is_lenticular"]:
            holo_img = _load_image_packed(exported[(spec["holo_spectrum"], False)], colorspace="sRGB", channel_packed=True)
        if spec["is_glitter"]:
            glitter_img = _load_image_packed(exported[(spec["glitter_normal"], True)], colorspace="Non-Color", channel_packed=True)

        own_def = defaults.slots.get(item.slot)
        anchor_idx = stickers_mod.anchor_slot(defaults, item.slot)
        anchor_def = defaults.slots.get(anchor_idx) if anchor_idx is not None else None
        if anchor_def is None:
            anchor_def = StickerSlotDefault(item.slot, _FALLBACK_OFFSET, _FALLBACK_SCALE, 0.0)
        off = item.offset if item.offset is not None else anchor_def.offset
        sc = item.scale if item.scale is not None else anchor_def.scale
        rot = (item.rotation_deg / 360.0) if item.rotation_deg is not None else anchor_def.rotation_turns
        schema = item.schema or (own_def.schema if own_def is not None and own_def.scale > 0.0 else "")

        norm_item = AppliedSticker(
            slot=item.slot,
            material=item.material,
            kit_name=item.kit_name,
            label=item.label,
            schema=schema,
            wear=item.wear,
            offset=item.offset,
            scale=item.scale,
            rotation_deg=item.rotation_deg,
        )
        updated_items.append(norm_item)
        prepared.append((norm_item, spec, alb_img, nrm_img, sfx_img, holo_img, glitter_img, off, sc, rot))

    slot_targets = [(main_slot, False)]
    if gap_slot is not None:
        slot_targets.append((gap_slot, True))

    group_cache: dict[tuple[str, bool], bpy.types.ShaderNodeTree] = {}
    for mat_slot, is_gap in slot_targets:
        base_mat = mat_slot.material
        wrapped = base_mat.copy()
        wrapped.name = f"{base_mat.name}.stickers"
        wrapped[STICKER_BASE_MATERIAL_PROP] = base_mat
        mat_slot.material = wrapped

        mat_was_wrapped = weather_coat.unwrap_material(wrapped)
        tree = wrapped.node_tree
        bsdf = _principled(wrapped)
        if tree is None or bsdf is None:
            continue

        def upstream(sock_name: str):
            s = bsdf.inputs[sock_name]
            return s.links[0].from_socket if s.links else None

        cur_color = upstream("Base Color")
        cur_rough = upstream("Roughness")
        cur_metal = upstream("Metallic")
        cur_normal = upstream("Normal")
        cur_alpha = None if is_gap else upstream("Alpha")
        cur_coat = upstream("Coat Weight") if "Coat Weight" in bsdf.inputs else None
        cur_coat_tint = upstream("Coat Tint") if "Coat Tint" in bsdf.inputs else None
        cur_film = upstream("Thin Film Thickness") if "Thin Film Thickness" in bsdf.inputs else None
        cur_emission = upstream("Emission Color") if "Emission Color" in bsdf.inputs else None

        if is_gap:
            for link in list(bsdf.inputs["Alpha"].links):
                tree.links.remove(link)
            if hasattr(wrapped, "surface_render_method"):
                wrapped.surface_render_method = "DITHERED"

        base_x = bsdf.location.x - 200 * len(prepared) - 100
        for idx_p, (item, spec, alb_img, nrm_img, sfx_img, holo_img, glitter_img, off, sc, rot) in enumerate(prepared):
            uses_wep_inputs = wep_inputs_img is not None and not is_gap
            cache_key = (item.material, uses_wep_inputs)
            ng = group_cache.get(cache_key)
            if ng is None:
                ng = build_sticker_layer_nodegroup(
                    name=f"{STICKER_GROUP_PREFIX}_{body.name}_S{item.slot}_{'gap' if is_gap else 'body'}",
                    spec=spec,
                    albedo_img=alb_img,
                    nrm_rough_img=nrm_img,
                    scratches_img=scratches_img,
                    wep_inputs_img=wep_inputs_img,
                    sfx_mask_img=sfx_img,
                    holo_spec_img=holo_img,
                    glitter_normal_img=glitter_img,
                    offset=off,
                    scale=sc,
                    rotation_turns=rot,
                    wear=item.wear,
                    uv0_name=uv0_name,
                    uv1_name=uv1_name,
                    is_gap_mat=is_gap,
                )
                group_cache[cache_key] = ng
            gnode = tree.nodes.new("ShaderNodeGroup")
            gnode.node_tree = ng
            gnode.label = f"Sticker Slot {item.slot + 1}: {item.label or item.material.rsplit('/', 1)[-1]}"
            gnode.location = (base_x + idx_p * 200, bsdf.location.y)
            gnode[STICKER_SLOT_PROP] = item.slot
            gnode.inputs["Offset X"].default_value = float(off[0])
            gnode.inputs["Offset Y"].default_value = float(off[1])
            gnode.inputs["Scale"].default_value = float(sc)
            gnode.inputs["Rotation Turns"].default_value = float(rot)
            gnode.inputs["Wear"].default_value = float(item.wear)

            if cur_color is not None:
                tree.links.new(cur_color, gnode.inputs["Base Color"])
            else:
                gnode.inputs["Base Color"].default_value = (0.05, 0.05, 0.05, 1.0)
            if cur_rough is not None:
                tree.links.new(cur_rough, gnode.inputs["Base Roughness"])
            else:
                gnode.inputs["Base Roughness"].default_value = float(bsdf.inputs["Roughness"].default_value)
            if cur_metal is not None:
                tree.links.new(cur_metal, gnode.inputs["Base Metallic"])
            else:
                gnode.inputs["Base Metallic"].default_value = float(bsdf.inputs["Metallic"].default_value)
            if cur_normal is not None:
                tree.links.new(cur_normal, gnode.inputs["Base Normal"])
            if cur_alpha is not None:
                tree.links.new(cur_alpha, gnode.inputs["Base Alpha"])
            else:
                gnode.inputs["Base Alpha"].default_value = 0.0 if is_gap else 1.0
            if cur_coat is not None:
                tree.links.new(cur_coat, gnode.inputs["Base Coat Weight"])
            else:
                gnode.inputs["Base Coat Weight"].default_value = float(bsdf.inputs["Coat Weight"].default_value) if "Coat Weight" in bsdf.inputs else 0.0
            if cur_coat_tint is not None:
                tree.links.new(cur_coat_tint, gnode.inputs["Base Coat Tint"])
            elif "Coat Tint" in bsdf.inputs:
                gnode.inputs["Base Coat Tint"].default_value = tuple(bsdf.inputs["Coat Tint"].default_value)
            if cur_film is not None:
                tree.links.new(cur_film, gnode.inputs["Base Thin Film"])
            elif "Thin Film Thickness" in bsdf.inputs:
                gnode.inputs["Base Thin Film"].default_value = float(bsdf.inputs["Thin Film Thickness"].default_value)
            if cur_emission is not None:
                tree.links.new(cur_emission, gnode.inputs["Base Emission"])
            else:
                gnode.inputs["Base Emission"].default_value = (0.0, 0.0, 0.0, 1.0)

            cur_color = gnode.outputs["Color"]
            cur_rough = gnode.outputs["Roughness"]
            cur_metal = gnode.outputs["Metallic"]
            cur_normal = gnode.outputs["Normal"]
            cur_alpha = gnode.outputs["Alpha"]
            cur_coat = gnode.outputs["Coat Weight"]
            cur_coat_tint = gnode.outputs["Coat Tint"]
            cur_film = gnode.outputs["Thin Film Thickness"]
            cur_emission = gnode.outputs["Emission"]

        for sname in ("Base Color", "Roughness", "Metallic", "Normal"):
            for link in list(bsdf.inputs[sname].links):
                tree.links.remove(link)
        tree.links.new(cur_color, bsdf.inputs["Base Color"])
        tree.links.new(cur_rough, bsdf.inputs["Roughness"])
        tree.links.new(cur_metal, bsdf.inputs["Metallic"])
        tree.links.new(cur_normal, bsdf.inputs["Normal"])
        if "Coat Weight" in bsdf.inputs and cur_coat is not None:
            for link in list(bsdf.inputs["Coat Weight"].links):
                tree.links.remove(link)
            tree.links.new(cur_coat, bsdf.inputs["Coat Weight"])
        if "Coat Tint" in bsdf.inputs and cur_coat_tint is not None:
            for link in list(bsdf.inputs["Coat Tint"].links):
                tree.links.remove(link)
            tree.links.new(cur_coat_tint, bsdf.inputs["Coat Tint"])
        if "Thin Film Thickness" in bsdf.inputs and cur_film is not None:
            for link in list(bsdf.inputs["Thin Film Thickness"].links):
                tree.links.remove(link)
            tree.links.new(cur_film, bsdf.inputs["Thin Film Thickness"])
        if "Emission Color" in bsdf.inputs and cur_emission is not None:
            # Sticker glitter sparkle and self-illum ride on Principled emission.
            if bsdf.inputs["Emission Color"].links:
                for link in list(bsdf.inputs["Emission Color"].links):
                    tree.links.remove(link)
            tree.links.new(cur_emission, bsdf.inputs["Emission Color"])
            if "Emission Strength" in bsdf.inputs and not bsdf.inputs["Emission Strength"].links:
                bsdf.inputs["Emission Strength"].default_value = 1.0
        if is_gap and cur_alpha is not None:
            tree.links.new(cur_alpha, bsdf.inputs["Alpha"])
        if not is_gap:
            weather_coat.ensure_outermost(wrapped, force=(mat_was_wrapped or had_weather))

    return updated_items


def apply_stickers_batch(
    session: Session,
    target: bpy.types.Object,
    specs: list[AppliedSticker],
    *,
    replace_all: bool = True,
) -> list[AppliedSticker]:
    """Apply multiple stickers in a single material/node-group rebuild."""
    by_slot: dict[int, AppliedSticker] = {}
    if not replace_all:
        for existing in applied_stickers(target):
            by_slot[existing.slot] = existing
    for item in specs:
        if not (0 <= item.slot < MAX_SLOTS):
            raise RuntimeError(f"Sticker slot must be between 1 and {MAX_SLOTS}.")
        by_slot[item.slot] = AppliedSticker(
            slot=item.slot,
            material=item.material,
            kit_name=item.kit_name,
            label=item.label,
            schema=item.schema,
            wear=max(0.0, min(1.0, float(item.wear))),
            offset=item.offset,
            scale=item.scale,
            rotation_deg=item.rotation_deg,
        )
    if not by_slot:
        clear_stickers(target)
        return []
    rebuilt = _rebuild_body_stickers(session, target, list(by_slot.values()), remap=False)
    _store_applied(target, rebuilt)
    return rebuilt


def apply_sticker(
    session: Session,
    target: bpy.types.Object,
    kit: StickerKit,
    slot: int,
    *,
    wear: float = 0.0,
    offset: tuple[float, float] | None = None,
    scale: float | None = None,
    rotation_deg: float | None = None,
) -> AppliedSticker:
    """Apply or replace a sticker in `slot` (0..4) on a held or standalone weapon."""
    if not (0 <= slot < MAX_SLOTS):
        raise RuntimeError(f"Sticker slot must be between 1 and {MAX_SLOTS}.")
    existing = [s for s in applied_stickers(target) if s.slot != slot]
    new_item = AppliedSticker(
        slot=slot,
        material=kit.material,
        kit_name=kit.name,
        label=kit.label,
        wear=max(0.0, min(1.0, float(wear))),
        offset=offset,
        scale=scale,
        rotation_deg=rotation_deg,
    )
    existing.append(new_item)
    rebuilt = _rebuild_body_stickers(session, target, existing, remap=False)
    _store_applied(target, rebuilt)
    return next(s for s in rebuilt if s.slot == slot)


def remove_sticker(session: Session, target: bpy.types.Object, slot: int) -> None:
    """Remove the sticker in `slot` (0..4) while keeping all other slots intact."""
    remaining = [s for s in applied_stickers(target) if s.slot != slot]
    if not remaining:
        clear_stickers(target)
        return
    rebuilt = _rebuild_body_stickers(session, target, remaining, remap=False)
    _store_applied(target, rebuilt)


def clear_stickers(target: bpy.types.Object) -> None:
    """Remove all stickers from a held or standalone weapon."""
    strip_sticker_materials(target)
    _store_applied(target, [])


def reapply_from_props(session: Session, target: bpy.types.Object, *, remap: bool = True) -> bool:
    """Re-attach stickers stored on the weapon root onto the currently active weapon body/material."""
    items = applied_stickers(target)
    if not items:
        return False
    rebuilt = _rebuild_body_stickers(session, target, items, remap=remap)
    _store_applied(target, rebuilt)
    return True


def update_slot_live(
    target: bpy.types.Object,
    slot: int,
    *,
    wear: float | None = None,
    offset: tuple[float, float] | None = None,
    scale: float | None = None,
    rotation_deg: float | None = None,
) -> bool:
    """Update a sticker slot's shader inputs live (<1 ms, no rebuild) and persist to custom props."""
    body, _kind = _active_body(target)
    if body is None:
        return False

    updated_node = False
    for mat_slot in body.material_slots:
        mat = mat_slot.material
        if mat is None or mat.node_tree is None:
            continue
        for node in mat.node_tree.nodes:
            if node.type == "GROUP" and node.get(STICKER_SLOT_PROP) == slot:
                if wear is not None and "Wear" in node.inputs:
                    node.inputs["Wear"].default_value = max(0.0, min(1.0, float(wear)))
                if offset is not None:
                    if "Offset X" in node.inputs:
                        node.inputs["Offset X"].default_value = float(offset[0])
                    if "Offset Y" in node.inputs:
                        node.inputs["Offset Y"].default_value = float(offset[1])
                if scale is not None and "Scale" in node.inputs:
                    node.inputs["Scale"].default_value = max(0.5, float(scale))
                if rotation_deg is not None and "Rotation Turns" in node.inputs:
                    node.inputs["Rotation Turns"].default_value = float(rotation_deg) / 360.0
                updated_node = True

    if not updated_node:
        return False

    items = applied_stickers(target)
    new_items: list[AppliedSticker] = []
    for item in items:
        if item.slot == slot:
            new_items.append(
                AppliedSticker(
                    slot=item.slot,
                    material=item.material,
                    kit_name=item.kit_name,
                    label=item.label,
                    schema=item.schema,
                    wear=max(0.0, min(1.0, float(wear))) if wear is not None else item.wear,
                    offset=offset if offset is not None else item.offset,
                    scale=float(scale) if scale is not None else item.scale,
                    rotation_deg=float(rotation_deg) if rotation_deg is not None else item.rotation_deg,
                )
            )
        else:
            new_items.append(item)
    _store_applied(target, new_items)
    return True


def reset_slot_transform(session: Session, target: bpy.types.Object, slot: int) -> bool:
    """Reset a sticker slot's Offset/Scale/Rotation back to its anchor preset's default."""
    defaults = body_defaults(session, target)
    anchor_idx = stickers_mod.anchor_slot(defaults, slot) if defaults is not None else None
    anchor_def = defaults.slots.get(anchor_idx) if defaults is not None and anchor_idx is not None else None
    off = anchor_def.offset if anchor_def is not None else _FALLBACK_OFFSET
    sc = anchor_def.scale if anchor_def is not None else _FALLBACK_SCALE
    rot_deg = (anchor_def.rotation_turns * 360.0) if anchor_def is not None else 0.0

    ok = update_slot_live(target, slot, offset=off, scale=sc, rotation_deg=rot_deg)
    if not ok:
        return False
    # Clear custom overrides in stored JSON so legacy <-> HD swaps follow body defaults again.
    items = applied_stickers(target)
    cleaned = [
        AppliedSticker(
            slot=s.slot,
            material=s.material,
            kit_name=s.kit_name,
            label=s.label,
            schema=s.schema,
            wear=s.wear,
            offset=None,
            scale=None,
            rotation_deg=None,
        )
        if s.slot == slot
        else s
        for s in items
    ]
    _store_applied(target, cleaned)
    return True


def clear_slab_sticker(objects) -> None:
    """Unwrap any sticker layer applied to a Sticker Slab charm's display case material."""
    removed_groups: list[bpy.types.NodeTree] = []
    seen_groups: set[int] = set()
    for obj in objects:
        if obj.type != "MESH":
            continue
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or STICKER_BASE_MATERIAL_PROP not in mat.keys():
                continue
            base = _sticker_base_material(mat)
            if base is None:
                continue
            if mat.node_tree is not None:
                for node in mat.node_tree.nodes:
                    if (
                        node.type == "GROUP"
                        and node.node_tree is not None
                        and node.node_tree.name.startswith(STICKER_GROUP_PREFIX)
                    ):
                        ptr = node.node_tree.as_pointer()
                        if ptr not in seen_groups:
                            seen_groups.add(ptr)
                            removed_groups.append(node.node_tree)
            slot.material = base
            if mat.users == 0:
                bpy.data.materials.remove(mat)
    for ng in removed_groups:
        if ng.users == 0:
            bpy.data.node_groups.remove(ng)


def _find_slab_slot(objects) -> tuple[bpy.types.Object | None, bpy.types.MaterialSlot | None, str]:
    """Find the Sticker Slab mesh and its F_STICKERS display-case material slot."""
    for obj in objects:
        if obj.type != "MESH":
            continue
        for sl in obj.material_slots:
            if sl.material is None:
                continue
            clean = _unwrap_material(sl.material) or sl.material
            vm = _game_material(clean) or _game_material(sl.material)
            low = f"{vm} {clean.name}".lower()
            if "clip" in low:
                continue
            if "sticker_display_case" in low and _principled(clean) is not None:
                return obj, sl, vm
    return None, None, ""


def apply_slab_sticker(
    session: Session,
    objects,
    kit: StickerKit | None,
) -> bool:
    """Render a CS2 sticker inside a Sticker Slab charm using its native F_STICKERS UV1 slot."""
    clear_slab_sticker(objects)
    if kit is None:
        return True
    body, mat_slot, body_vmat = _find_slab_slot(objects)
    if body is None or mat_slot is None or mat_slot.material is None:
        return False

    defaults = stickers_mod.parse_body_vmat_slots(session.material(body_vmat)) if body_vmat else BodyStickerDefaults(slots={})
    slot0 = defaults.slots.get(0)
    off = slot0.offset if slot0 is not None and slot0.scale > 0.0 else (0.0, 0.0)
    sc = slot0.scale if slot0 is not None and slot0.scale > 0.0 else 1.0
    rot = slot0.rotation_turns if slot0 is not None and slot0.scale > 0.0 else 0.0

    spec = stickers_mod.sticker_material_spec(session.material(kit.vmat_path), kit.material, kit.label)
    if not spec["albedo"]:
        return False
    tex_requests: list[tuple[str, bool]] = [
        (spec["albedo"], False),
        (spec["normal_roughness"], True),
        (SCRATCHES_VTEX, True),
    ]
    if defaults.weapon_inputs:
        tex_requests.append((defaults.weapon_inputs, True))
    needs_sfx = spec["is_holo"] or spec["is_lenticular"] or spec["is_glitter"] or spec["foil_uses_glitter_mask"]
    needs_holo = spec["is_holo"] or spec["is_lenticular"]
    if needs_sfx:
        tex_requests.append((spec["sfx_mask"], True))
    if needs_holo:
        tex_requests.append((spec["holo_spectrum"], False))
    if spec["is_glitter"]:
        tex_requests.append((spec["glitter_normal"], True))
    exported = _export_textures_parallel(session, tex_requests)
    alb_img = _load_image_packed(exported[(spec["albedo"], False)], colorspace="sRGB", channel_packed=True)
    nrm_img = _load_image_packed(exported[(spec["normal_roughness"], True)], colorspace="Non-Color", channel_packed=True)
    scratches_img = _load_image_packed(exported[(SCRATCHES_VTEX, True)], colorspace="Non-Color", channel_packed=True)
    wep_inputs_img = (
        _load_image_packed(exported[(defaults.weapon_inputs, True)], colorspace="Non-Color", channel_packed=True)
        if defaults.weapon_inputs
        else None
    )
    sfx_img = (
        _load_image_packed(exported[(spec["sfx_mask"], True)], colorspace="Non-Color", channel_packed=True)
        if needs_sfx
        else None
    )
    holo_img = (
        _load_image_packed(exported[(spec["holo_spectrum"], False)], colorspace="sRGB", channel_packed=True)
        if needs_holo
        else None
    )
    glitter_img = (
        _load_image_packed(exported[(spec["glitter_normal"], True)], colorspace="Non-Color", channel_packed=True)
        if spec["is_glitter"]
        else None
    )

    base_mat = mat_slot.material
    wrapped = base_mat.copy()
    wrapped.name = f"{base_mat.name}.slab_sticker"
    wrapped[STICKER_BASE_MATERIAL_PROP] = base_mat
    mat_slot.material = wrapped

    tree = wrapped.node_tree
    bsdf = _principled(wrapped)
    if tree is None or bsdf is None:
        return False

    ng = build_sticker_layer_nodegroup(
        name=f"{STICKER_GROUP_PREFIX}_Slab_{kit.id}",
        spec=spec,
        albedo_img=alb_img,
        nrm_rough_img=nrm_img,
        scratches_img=scratches_img,
        wep_inputs_img=wep_inputs_img,
        sfx_mask_img=sfx_img,
        holo_spec_img=holo_img,
        glitter_normal_img=glitter_img,
        offset=off,
        scale=sc,
        rotation_turns=rot,
        wear=0.0,
        uv0_name=_uv0_name(body),
        uv1_name=_uv1_name(body),
        is_gap_mat=False,
    )
    gnode = tree.nodes.new("ShaderNodeGroup")
    gnode.node_tree = ng
    gnode.label = f"Slab Sticker: {kit.label or kit.material}"
    gnode.location = (bsdf.location.x - 260, bsdf.location.y)
    gnode[STICKER_SLOT_PROP] = 0

    for bsdf_in, grp_in, grp_out in (
        ("Base Color", "Base Color", "Color"),
        ("Roughness", "Base Roughness", "Roughness"),
        ("Metallic", "Base Metallic", "Metallic"),
        ("Normal", "Base Normal", "Normal"),
    ):
        sock = bsdf.inputs[bsdf_in]
        if sock.links:
            tree.links.new(sock.links[0].from_socket, gnode.inputs[grp_in])
            for link in list(sock.links):
                tree.links.remove(link)
        elif bsdf_in == "Base Color":
            gnode.inputs[grp_in].default_value = tuple(sock.default_value)
        elif bsdf_in != "Normal":
            gnode.inputs[grp_in].default_value = float(sock.default_value)
        tree.links.new(gnode.outputs[grp_out], sock)

    if "Emission Color" in bsdf.inputs:
        em = bsdf.inputs["Emission Color"]
        if em.links:
            tree.links.new(em.links[0].from_socket, gnode.inputs["Base Emission"])
            for link in list(em.links):
                tree.links.remove(link)
        else:
            gnode.inputs["Base Emission"].default_value = (0.0, 0.0, 0.0, 1.0)
        tree.links.new(gnode.outputs["Emission"], em)
        if "Emission Strength" in bsdf.inputs and not bsdf.inputs["Emission Strength"].links:
            bsdf.inputs["Emission Strength"].default_value = 1.0
    return True
