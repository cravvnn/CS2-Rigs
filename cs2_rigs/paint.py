"""Put a finish on a held or standalone weapon.

The finish's colour and surface textures are composed from the game's own
inputs, as the game does it, for a chosen wear and pattern seed. Effects the
game adds at render time are rebuilt too: a pearlescent finish gets a view-angle
hue shift and a thin-film coat from its own `g_flPearlescentScale`,
`g_tPearlescenceMask` and wear.
"""

from __future__ import annotations

import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bpy
import numpy as np

from . import importer, stickers, weather_coat
from .core import composite
from .core import finish as finish_mod
from .core import png
from .core import proc
from .core import shaders
from .core import skins as skins_mod
from .core import targets
from .session import Session, SetupError

SKIN_PROP = "cs2rig_skin"  # on the weapon root: the kit it wears
WEAR_PROP = "cs2rig_skin_wear"
SEED_PROP = "cs2rig_skin_seed"
BASE_MATERIAL_PROP = "cs2rig_base_material"  # on a painted material: the material it stands in for
VMAT_PROP = "vmat"  # the game material an imported material came from
PEARL_GROUP = "CS2 Pearlescent"
PEARL_MASK_NODE = "CS2Rig Pearl Mask"
PEARL_UV_NODE = "CS2Rig Pearl UV"
PEARL_SPLIT_NODE = "CS2Rig Pearl Split"
PEARL_SCALE_PROP = "cs2rig_pearlescent_scale"
PEARL_STRENGTH_PROP = "cs2rig_pearlescent_strength"
TEXTURE_SIZE = 2048
EXPORT_WORKERS = 4  # textures converted at once; the converter's staging is per process and thread
LEGACY_MARK, CURRENT_MARK = targets.LEGACY_MARK, targets.CURRENT_MARK
WEAPON_TEXTURES = ("g_tColor", "g_tMetalness", "g_tAmbientOcclusion", "g_tMasks")
SHAPE_TEXTURES = ("g_tPosition", "g_tSurface")
SHARED_TEXTURES = ("g_tWear", "g_tGrunge")


def _bodies(target: bpy.types.Object) -> tuple[bpy.types.Object | None, bpy.types.Object | None]:
    """The weapon's old-layout body and its current one; either can be missing.

    Files imported by 0.3.0 carry the role on each body, so renaming one does not
    lose it; older files fall back to the names the importer gave them.
    """
    meshes = [obj for obj in importer.weapon_objects(target) if obj.type == "MESH"]
    return targets.select_weapon_bodies(meshes)


def _show_only(shown: bpy.types.Object, other: bpy.types.Object | None) -> None:
    shown.hide_set(False)
    shown.hide_render = False
    if other is not None and other is not shown:
        other.hide_set(True)
        other.hide_render = True


def _principled(material: bpy.types.Material):
    return next((node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)


def _image_node(material: bpy.types.Material | None, input_name: str):
    """The image texture that feeds one input of a material's shader, through any nodes between."""
    if material is None or material.node_tree is None:
        return None
    shader = _principled(material)
    if shader is None:
        return None
    pending = [link.from_node for link in shader.inputs[input_name].links]
    seen = set()
    while pending:
        node = pending.pop()
        if node.name in seen:
            continue
        seen.add(node.name)
        if node.type == "TEX_IMAGE":
            return node
        pending += [link.from_node for socket in node.inputs for link in socket.links]
    return None


def _game_material(material: bpy.types.Material | None) -> str:
    """The package path of the game material a Blender material was imported from, or ''."""
    source = material.get(VMAT_PROP) if material is not None else None
    try:
        return str(source["Name"])
    except (TypeError, KeyError):
        return ""


def _pixels(path: Path) -> np.ndarray:
    """An image file's stored values, top row first."""
    image = bpy.data.images.load(str(path))
    try:
        image.colorspace_settings.name = "Non-Color"
        image.alpha_mode = "CHANNEL_PACKED"
        width, height = image.size
        if not width or not height:
            raise SetupError(f"{path.name} could not be read.")
        values = np.empty(width * height * image.channels, dtype=np.float32)
        image.pixels.foreach_get(values)
        return values.reshape(height, width, image.channels)[::-1]
    finally:
        bpy.data.images.remove(image)


def _load(path: Path, colour: bool) -> bpy.types.Image:
    image = bpy.data.images.load(str(path), check_existing=True)
    if not colour:
        image.colorspace_settings.name = "Non-Color"
    if image.packed_file is None:
        image.pack()  # so the finish travels with the .blend
    return image


def _finish_key(kit: skins_mod.PaintKit, body_material: str, wear: float, seed: int) -> str:
    """What one finish's images are composed from; the wear is rounded so a slider drag reuses entries."""
    return f"{kit.name}|{body_material}|{wear:.3f}|{seed}|{TEXTURE_SIZE}|{composite.VERSION}"


def _cached_finish(out_dir: Path) -> dict | None:
    """The images of an already-composed finish, or None when one is missing."""
    marker = out_dir / "normal.txt"
    if not ((out_dir / "colour.png").is_file() and (out_dir / "surface.png").is_file() and marker.is_file()):
        return None
    files = {"colour": out_dir / "colour.png", "surface": out_dir / "surface.png"}
    normal = marker.read_text(encoding="utf-8").strip()
    if normal:
        files["normal"] = Path(normal)
    return files if all(path.is_file() for path in files.values()) else None


def _store_missing(out_dir: Path, missing: list[str]) -> None:
    """Keep the parts a finish does not show beside its images, for when it is reused."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "missing.txt").write_text("\n".join(missing), encoding="utf-8")


def _stored_missing(out_dir: Path) -> list[str]:
    try:
        return [line for line in (out_dir / "missing.txt").read_text(encoding="utf-8").splitlines() if line]
    except OSError:
        return []


def _wanted_textures(values: dict) -> list[str]:
    """The finish's textures the compositor reads, by shader name."""
    style = int(values.get("F_PAINT_STYLE", 0))
    case_hardening = bool(values.get("F_CASE_HARDENING")) and style in (composite.SOLID, composite.ANTIQUED, composite.GUNSMITH)
    ch_trilinear = case_hardening and bool(values.get("F_CASE_HARDENING_TRILINEAR"))
    patina_age = bool(values.get("F_PATINA_AGE")) and not case_hardening and style in (composite.ANTIQUED, composite.GUNSMITH)
    wanted = list(WEAPON_TEXTURES + SHARED_TEXTURES)
    if style in composite.POSITION_STYLES or ch_trilinear:
        wanted += SHAPE_TEXTURES
    elif patina_age:
        wanted.append("g_tPosition")
    if style in composite.PATTERN_STYLES or case_hardening:
        wanted.append("g_tPattern")
    if case_hardening:
        wanted.append("g_tCaseHardeningColorRamp")
    if patina_age:
        wanted += ["g_tPatinaAgeColorRamp", "g_tPatinaAgeMask"]
    if values.get("F_OVERLAY_TEXTURE"):
        wanted.append("g_tOverlay")
        if int(values.get("F_OVERLAY_MASK", 0)) == 8:
            wanted.append("g_tOverlayMask")
    if values.get("F_ROUGHNESS_TEXTURE"):
        wanted.append("g_tPaintRoughness")
    if values.get("F_METALNESS_TEXTURE"):
        wanted.append("g_tPaintMetalness")
    return wanted


def _texture_jobs(values: dict) -> dict[str, str]:
    """Shader values to convert for a finish, by the name the compositor reads them as."""
    jobs = {name: name for name in _wanted_textures(values) if values.get(name)}
    style = int(values.get("F_PAINT_STYLE", 0))
    case_hardening = bool(values.get("F_CASE_HARDENING")) and style in (composite.SOLID, composite.ANTIQUED, composite.GUNSMITH)
    patina_age = bool(values.get("F_PATINA_AGE")) and not case_hardening and style in (composite.ANTIQUED, composite.GUNSMITH)
    if (case_hardening or patina_age) and values.get("g_tInputNormal"):
        jobs["g_tNormal"] = "g_tInputNormal"
    return jobs


def _export_textures(session: Session, paths: list[str]) -> dict[str, Path]:
    """Convert a finish's textures in a single batched converter run; returns each shader value's file."""
    unique = list(dict.fromkeys(str(path) for path in paths))
    if not unique:
        return {}
    batch = getattr(session, "textures_batch", None)
    if callable(batch):
        return batch(unique)
    with ThreadPoolExecutor(max_workers=EXPORT_WORKERS, thread_name_prefix="cs2rig-texture") as pool:
        return dict(zip(unique, pool.map(proc.carry(session.texture), unique)))


def _compose_values(kit: skins_mod.PaintKit, values: dict, textures: dict, wear: float, out_dir: Path, normal: Path | None) -> dict:
    """Compose and save a finish's images from texture pixels already read. Needs no Blender."""
    wanted = _wanted_textures(values)
    required = ("g_tWear", "g_tGrunge", "g_tPattern", "g_tCaseHardeningColorRamp", "g_tOverlay")
    missing = [name for name in required if name in wanted and name not in textures]
    if missing:
        raise SetupError(f"{kit.label} is missing a texture it needs ({', '.join(missing)}).")
    params = {name: value for name, value in values.items() if not isinstance(value, str)}
    style = int(values.get("F_PAINT_STYLE", 0))
    result = composite.compose(style, params, textures, TEXTURE_SIZE, wear, bool(values.get("F_SEPARATE_CHANNEL_INPUTS")))

    out_dir.mkdir(parents=True, exist_ok=True)
    png.write(out_dir / "colour.png", result["colour"])
    # Occlusion, roughness and metalness packed the way the glTF importer wires them.
    surface = np.stack((np.ones_like(result["roughness"]), result["roughness"], result["metalness"]), axis=-1)
    png.write(out_dir / "surface.png", surface)
    files = {"colour": out_dir / "colour.png", "surface": out_dir / "surface.png"}
    if normal is not None:
        files["normal"] = normal
    # Written last: a finish counts as made once all of its files are there.
    (out_dir / "normal.txt").write_text(str(files.get("normal", "")), encoding="utf-8")
    return files


def _compose(session: Session, kit: skins_mod.PaintKit, values: dict, wear: float, out_dir: Path) -> dict:
    """Convert a finish's textures, compose it and save its images."""
    jobs = _texture_jobs(values)
    normal_path = values.get("g_tNormal")
    exported = _export_textures(session, [values[shader] for shader in jobs.values()] + ([normal_path] if normal_path else []))
    textures = {name: _pixels(exported[values[shader]]) for name, shader in jobs.items()}
    return _compose_values(kit, values, textures, wear, out_dir, exported[str(normal_path)] if normal_path else None)


def finish_textures(session: Session, kit: skins_mod.PaintKit, body_material: str, wear: float, seed: int) -> tuple[dict, list[str]]:
    """Image files for a finish on one weapon body, composed once and then reused.

    A cached finish is answered from disk before any material values are resolved,
    so it needs no converter run. Also returns the parts of the finish that are
    not shown, in words.
    """
    wear = round(wear, 3)
    out_dir = session.cache.finish_dir(_finish_key(kit, body_material, wear, seed))
    files = _cached_finish(out_dir)
    if files is not None:
        return files, _stored_missing(out_dir)
    values = session.finish_values(kit, body_material, seed, wear)
    missing = finish_mod.not_shown(values)
    _store_missing(out_dir, missing)
    return _compose(session, kit, values, wear, out_dir), missing


def _base_material(material: bpy.types.Material | None) -> bpy.types.Material | None:
    """The stock material a painted one stands in for, or None."""
    if material is None or BASE_MATERIAL_PROP not in material.keys():
        return None
    base = material[BASE_MATERIAL_PROP]
    if isinstance(base, str):  # files saved before the reference was kept
        base = bpy.data.materials.get(base)
    return base if isinstance(base, bpy.types.Material) and base != material else None


def _linked_socket(shader, name: str):
    """The socket feeding one Principled input, or None when it holds a constant."""
    if name not in shader.inputs:
        return None
    socket = shader.inputs[name]
    return socket.links[0].from_socket if socket.links else None


def _pearl_group() -> bpy.types.ShaderNodeTree:
    """The shared CS2 Pearlescent node group, built once per file.

    The group turns the finish's `g_flPearlescentScale` into a hue cycle across
    the view angle (Layer Weight's facing), mixes that spectrum into the base
    colour, and returns the coat and thin-film values that make the sheen catch
    light like the game's pearl layer.
    """
    existing = bpy.data.node_groups.get(PEARL_GROUP)
    if existing is not None:
        if any(item.name == "Hue Shift Mode" for item in existing.interface.items_tree):
            return existing
        existing.name = f"{PEARL_GROUP} (legacy)"
    ng = bpy.data.node_groups.new(PEARL_GROUP, "ShaderNodeTree")
    iface = ng.interface
    iface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor")
    iface.new_socket("Base Metallic", in_out="INPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Mask", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 1.0
    iface.new_socket("Hue Cycles", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 20.0
    iface.new_socket("Direction", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 1.0
    iface.new_socket("Strength", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 1.0
    iface.new_socket("Metallic Only", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.0
    iface.new_socket("Saturation", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.65
    iface.new_socket("Phase", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.0
    iface.new_socket("Raw Scale", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.0
    iface.new_socket("Hue Shift Mode", in_out="INPUT", socket_type="NodeSocketFloat").default_value = 0.0
    iface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    iface.new_socket("Coat Weight", in_out="OUTPUT", socket_type="NodeSocketFloat")
    iface.new_socket("Coat Tint", in_out="OUTPUT", socket_type="NodeSocketColor")
    iface.new_socket("Thin Film Thickness", in_out="OUTPUT", socket_type="NodeSocketFloat")

    nodes, links = ng.nodes, ng.links
    gin, gout = nodes.new("NodeGroupInput"), nodes.new("NodeGroupOutput")
    gin.location, gout.location = (-900, 0), (1100, 0)

    def math_node(op: str, a=None, b=None, clamp: bool = False):
        node = nodes.new("ShaderNodeMath")
        node.operation = op
        node.use_clamp = clamp
        for index, value in enumerate((a, b)):
            if value is None:
                continue
            if isinstance(value, (int, float)):
                node.inputs[index].default_value = float(value)
            else:
                links.new(value, node.inputs[index])
        return node.outputs[0]

    def vmath_node(op: str, a=None, b=None, scale=None):
        node = nodes.new("ShaderNodeVectorMath")
        node.operation = op
        for index, value in enumerate((a, b)):
            if value is None:
                continue
            if isinstance(value, (tuple, list)):
                node.inputs[index].default_value = tuple(float(v) for v in value)
            else:
                links.new(value, node.inputs[index])
        if scale is not None:
            if isinstance(scale, (int, float)):
                node.inputs["Scale"].default_value = float(scale)
            else:
                links.new(scale, node.inputs["Scale"])
        return node.outputs["Value"] if op == "DOT_PRODUCT" else node.outputs["Vector"]

    def madd(value, multiplier, addend):
        node = nodes.new("ShaderNodeMath")
        node.operation = "MULTIPLY_ADD"
        for index, item in enumerate((value, multiplier, addend)):
            if isinstance(item, (int, float)):
                node.inputs[index].default_value = float(item)
            else:
                links.new(item, node.inputs[index])
        return node.outputs[0]

    def mix_rgba(a, b, factor):
        node = nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        node.blend_type = "MIX"
        node.clamp_factor = True
        if isinstance(factor, (int, float)):
            node.inputs["Factor"].default_value = float(factor)
        else:
            links.new(factor, node.inputs["Factor"])
        if isinstance(a, (tuple, list)):
            node.inputs["A"].default_value = tuple(float(v) for v in a)
        else:
            links.new(a, node.inputs["A"])
        if isinstance(b, (tuple, list)):
            node.inputs["B"].default_value = tuple(float(v) for v in b)
        else:
            links.new(b, node.inputs["B"])
        return node.outputs["Result"]

    def mix_float(a, b, factor):
        node = nodes.new("ShaderNodeMix")
        node.data_type = "FLOAT"
        node.clamp_factor = True
        if isinstance(factor, (int, float)):
            node.inputs["Factor"].default_value = float(factor)
        else:
            links.new(factor, node.inputs["Factor"])
        if isinstance(a, (int, float)):
            node.inputs["A"].default_value = float(a)
        else:
            links.new(a, node.inputs["A"])
        if isinstance(b, (int, float)):
            node.inputs["B"].default_value = float(b)
        else:
            links.new(b, node.inputs["B"])
        return node.outputs["Result"]

    # Shared mask gate: metallic-only finishes leave non-metallic parts (rubber handles) untouched.
    inverse_metal = math_node("SUBTRACT", 1.0, gin.outputs["Base Metallic"])
    gate = madd(inverse_metal, math_node("MULTIPLY", gin.outputs["Metallic Only"], -1.0), 1.0)
    masked = math_node("MULTIPLY", gin.outputs["Mask"], gate, clamp=True)

    # ------------------------------------------------------------------
    # Regime 1: High-scale dielectric iridescent coat (Printstream)
    # ------------------------------------------------------------------
    weight = nodes.new("ShaderNodeLayerWeight")
    weight.inputs["Blend"].default_value = 0.5
    weight.location = (-700, 240)
    facing = weight.outputs["Facing"]
    square = math_node("POWER", facing, 1.2)
    curve = madd(square, 0.65, 0.35)
    angle = math_node("MULTIPLY", facing, gin.outputs["Hue Cycles"])
    directed = math_node("MULTIPLY", angle, gin.outputs["Direction"])
    phase = math_node("ADD", directed, gin.outputs["Phase"])
    hue = math_node("FRACT", phase)

    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.location = (160, 300)
    ramp.color_ramp.interpolation = "EASE"
    stops = (
        (0.0, (1.0, 0.04, 0.02, 1.0)),
        (0.167, (1.0, 0.48, 0.02, 1.0)),
        (0.334, (0.72, 1.0, 0.04, 1.0)),
        (0.501, (0.04, 0.92, 0.82, 1.0)),
        (0.668, (0.04, 0.32, 1.0, 1.0)),
        (0.835, (0.55, 0.04, 1.0, 1.0)),
        (1.0, (1.0, 0.04, 0.02, 1.0)),
    )
    while len(ramp.color_ramp.elements) < len(stops):
        ramp.color_ramp.elements.new(0.5)
    for element, (position, colour) in zip(ramp.color_ramp.elements, stops):
        element.position = position
        element.color = colour
    links.new(hue, ramp.inputs["Fac"])
    spectrum = mix_rgba((1.0, 1.0, 1.0, 1.0), ramp.outputs["Color"], gin.outputs["Saturation"])

    effect = math_node("MULTIPLY", math_node("MULTIPLY", gin.outputs["Strength"], masked), curve, clamp=True)
    luma_node = nodes.new("ShaderNodeRGBToBW")
    luma_node.location = (180, 40)
    links.new(gin.outputs["Base Color"], luma_node.inputs["Color"])
    luma_weight = math_node("POWER", math_node("MAXIMUM", luma_node.outputs["Val"], 0.0), 0.75, clamp=True)
    color_factor = math_node("MULTIPLY", math_node("MULTIPLY", effect, luma_weight, clamp=True), 0.38, clamp=True)
    irid_color = mix_rgba(gin.outputs["Base Color"], spectrum, color_factor)
    irid_coat = math_node("MULTIPLY", effect, 0.85, clamp=True)
    irid_thickness = madd(hue, 520.0, 180.0)
    irid_thickness = math_node("MULTIPLY", irid_thickness, math_node("MULTIPLY", gin.outputs["Strength"], masked))
    irid_thickness = math_node("MULTIPLY", irid_thickness, curve)

    # ------------------------------------------------------------------
    # Regime 2: VRF csgo_weapon.frag.slang + ShiftCharacterHue (Doppler,
    # Gamma Doppler, Marble Fade, chromatic/metallic finishes)
    # angle = g_flPearlescentScale * (1.0 - dot(V, N)) * mask
    # ------------------------------------------------------------------
    geom = nodes.new("ShaderNodeNewGeometry")
    geom.location = (-700, -340)
    dot_vn = math_node("MAXIMUM", math_node("MINIMUM", vmath_node("DOT_PRODUCT", geom.outputs["Incoming"], geom.outputs["Normal"]), 1.0), 0.0)
    one_minus_vn = math_node("SUBTRACT", 1.0, dot_vn)
    shift_angle = math_node("MULTIPLY", math_node("MULTIPLY", gin.outputs["Raw Scale"], one_minus_vn), masked)

    grey_axis = (0.5773502691896258, 0.5773502691896258, 0.5773502691896258)
    cos_a = math_node("COSINE", shift_angle)
    sin_a = math_node("SINE", shift_angle)
    one_minus_cos = math_node("SUBTRACT", 1.0, cos_a)

    # Rodrigues rotation: c * cos(a) + cross(axis, c) * sin(a) + axis * dot(axis, c) * (1 - cos(a))
    term1 = vmath_node("SCALE", gin.outputs["Base Color"], scale=cos_a)
    term2 = vmath_node("SCALE", vmath_node("CROSS_PRODUCT", grey_axis, gin.outputs["Base Color"]), scale=sin_a)
    dot_axis = vmath_node("DOT_PRODUCT", grey_axis, gin.outputs["Base Color"])
    term3 = vmath_node("SCALE", grey_axis, scale=math_node("MULTIPLY", dot_axis, one_minus_cos))
    rotated = vmath_node("ADD", vmath_node("ADD", term1, term2), term3)

    # Neutral-grey protection: weight = pow((max(R,G,B) - min(R,G,B)) / max(max(R,G,B), 1e-6), 0.125)
    sep_rgb = nodes.new("ShaderNodeSeparateColor")
    links.new(gin.outputs["Base Color"], sep_rgb.inputs["Color"])
    c_max = math_node("MAXIMUM", sep_rgb.outputs["Red"], math_node("MAXIMUM", sep_rgb.outputs["Green"], sep_rgb.outputs["Blue"]))
    c_min = math_node("MINIMUM", sep_rgb.outputs["Red"], math_node("MINIMUM", sep_rgb.outputs["Green"], sep_rgb.outputs["Blue"]))
    c_range = math_node("DIVIDE", math_node("SUBTRACT", c_max, c_min), math_node("MAXIMUM", c_max, 1e-6), clamp=True)
    chroma_weight = math_node("POWER", c_range, 0.125, clamp=True)

    # Rec. 709 luma matching VRF GetLuma (0.2125, 0.7154, 0.0721)
    luma_vrf = vmath_node("DOT_PRODUCT", gin.outputs["Base Color"], (0.2125, 0.7154, 0.0721))
    luma_rgb = nodes.new("ShaderNodeCombineColor")
    links.new(luma_vrf, luma_rgb.inputs["Red"])
    links.new(luma_vrf, luma_rgb.inputs["Green"])
    links.new(luma_vrf, luma_rgb.inputs["Blue"])

    shifted_raw = mix_rgba(luma_rgb.outputs["Color"], rotated, chroma_weight)
    shifted_pos = vmath_node("MAXIMUM", shifted_raw, (0.0, 0.0, 0.0))
    hue_shift_color = mix_rgba(gin.outputs["Base Color"], shifted_pos, masked)

    # Select regime via Hue Shift Mode (0 = Printstream iridescent coat, 1 = VRF ShiftCharacterHue)
    mode = gin.outputs["Hue Shift Mode"]
    out_color = mix_rgba(irid_color, hue_shift_color, mode)
    out_coat = mix_float(irid_coat, 0.0, mode)
    out_coat_tint = mix_rgba(spectrum, (1.0, 1.0, 1.0, 1.0), mode)
    out_thickness = mix_float(irid_thickness, 0.0, mode)

    links.new(out_color, gout.inputs["Color"])
    links.new(out_coat, gout.inputs["Coat Weight"])
    links.new(out_coat_tint, gout.inputs["Coat Tint"])
    links.new(out_thickness, gout.inputs["Thin Film Thickness"])
    return ng


def _drop_pearlescence(material: bpy.types.Material) -> None:
    """Take a material back to its base colour, coat and thin film."""
    tree = material.node_tree
    shader = _principled(material)
    if tree is None or shader is None:
        return
    for node in [n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None and n.node_tree.name == PEARL_GROUP]:
        base = node.inputs.get("Base Color")
        if base is not None and base.links:
            source = base.links[0].from_socket
            for link in list(shader.inputs["Base Color"].links):
                tree.links.remove(link)
            tree.links.new(source, shader.inputs["Base Color"])
        tree.nodes.remove(node)
    for name in ("Coat Weight", "Coat Tint", "Thin Film Thickness"):
        if name in shader.inputs:
            for link in list(shader.inputs[name].links):
                tree.links.remove(link)
    if "Coat Weight" in shader.inputs:
        shader.inputs["Coat Weight"].default_value = 0.0
    if "Thin Film Thickness" in shader.inputs:
        shader.inputs["Thin Film Thickness"].default_value = 0.0
    for name in (PEARL_MASK_NODE, PEARL_UV_NODE, PEARL_SPLIT_NODE):
        node = tree.nodes.get(name)
        if node is not None:
            tree.nodes.remove(node)
    for prop in (PEARL_SCALE_PROP, PEARL_STRENGTH_PROP):
        if prop in material.keys():
            del material[prop]


def _apply_pearlescence(
    material: bpy.types.Material,
    spec: shaders.Pearlescent,
    mask_image: bpy.types.Image | None = None,
    uv_map: str = "UVMap",
) -> bool:
    """Wire a finish's real pearlescence into its Principled shader. False when it has none."""
    shader = _principled(material)
    tree = material.node_tree
    if shader is None or tree is None:
        return False
    was_wrapped = weather_coat.unwrap_material(material)
    _drop_pearlescence(material)
    if not spec.enabled:
        if was_wrapped:
            weather_coat.ensure_outermost(material, force=True)
        else:
            weather_coat.ensure_outermost(material)
        return False
    material[PEARL_SCALE_PROP] = float(spec.scale)
    material[PEARL_STRENGTH_PROP] = float(spec.effective_strength)

    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = _pearl_group()
    group.name = group.label = PEARL_GROUP
    group.location = (shader.location.x - 380, shader.location.y + 120)
    base_color = _linked_socket(shader, "Base Color")
    if base_color is not None:
        tree.links.new(base_color, group.inputs["Base Color"])
    else:
        group.inputs["Base Color"].default_value = tuple(shader.inputs["Base Color"].default_value)
    base_metal = _linked_socket(shader, "Metallic")
    if base_metal is not None:
        tree.links.new(base_metal, group.inputs["Base Metallic"])
    else:
        group.inputs["Base Metallic"].default_value = float(shader.inputs["Metallic"].default_value)

    if mask_image is not None and spec.masked:
        uv = tree.nodes.new("ShaderNodeUVMap")
        uv.name = uv.label = PEARL_UV_NODE
        uv.uv_map = uv_map
        uv.location = (group.location.x - 620, group.location.y - 260)
        mask = tree.nodes.new("ShaderNodeTexImage")
        mask.name = mask.label = PEARL_MASK_NODE
        mask.image = mask_image
        mask.location = (group.location.x - 380, group.location.y - 260)
        tree.links.new(uv.outputs["UV"], mask.inputs["Vector"])
        split = tree.nodes.new("ShaderNodeSeparateColor")
        split.name = split.label = PEARL_SPLIT_NODE
        split.location = (group.location.x - 160, group.location.y - 260)
        tree.links.new(mask.outputs["Color"], split.inputs["Color"])
        tree.links.new(split.outputs["Red"], group.inputs["Mask"])
    else:
        group.inputs["Mask"].default_value = 1.0

    group.inputs["Hue Cycles"].default_value = float(spec.hue_cycles)
    group.inputs["Direction"].default_value = float(spec.direction)
    group.inputs["Strength"].default_value = float(spec.effective_strength)
    group.inputs["Metallic Only"].default_value = 1.0 if spec.metallic_only else 0.0
    if "Raw Scale" in group.inputs:
        group.inputs["Raw Scale"].default_value = float(spec.raw_scale)
    if "Hue Shift Mode" in group.inputs:
        group.inputs["Hue Shift Mode"].default_value = 1.0 if spec.use_hue_shift else 0.0
    # Anodized coats (Doppler, Marble Fade) keep more of their base colour than
    # the Printstream's white pearl, so their spectrum is mixed in a little softer.
    group.inputs["Saturation"].default_value = 0.68 if spec.style in (composite.ANODIZED, composite.ANODIZED_MULTI, composite.ANODIZED_AIR) else 0.78

    for name, socket in (
        ("Base Color", group.outputs["Color"]),
        ("Coat Weight", group.outputs["Coat Weight"]),
        ("Coat Tint", group.outputs["Coat Tint"]),
        ("Thin Film Thickness", group.outputs["Thin Film Thickness"]),
    ):
        if name not in shader.inputs:
            continue
        for link in list(shader.inputs[name].links):
            tree.links.remove(link)
        tree.links.new(socket, shader.inputs[name])
    shader.inputs["Coat Roughness"].default_value = 0.08
    if "Thin Film IOR" in shader.inputs:
        shader.inputs["Thin Film IOR"].default_value = 1.45
    weather_coat.ensure_outermost(material, force=was_wrapped)
    return True


def set_images(material: bpy.types.Material, files: dict) -> None:
    """Point a material's colour, surface and (when given) normal textures at the finish's images."""
    tree = material.node_tree
    shader = _principled(material)
    colour = _image_node(material, "Base Color")
    colour.image = _load(files["colour"], colour=True)
    surface = _image_node(material, "Roughness")
    if surface is None or surface is colour:
        # No packed surface texture to swap: wire one in.
        surface = tree.nodes.new("ShaderNodeTexImage")
        surface.location = (colour.location.x, colour.location.y - 300)
        split = tree.nodes.new("ShaderNodeSeparateColor")
        split.location = (surface.location.x + 300, surface.location.y)
        for link in colour.inputs["Vector"].links:
            tree.links.new(link.from_socket, surface.inputs["Vector"])
        tree.links.new(surface.outputs["Color"], split.inputs["Color"])
        tree.links.new(split.outputs["Green"], shader.inputs["Roughness"])
        tree.links.new(split.outputs["Blue"], shader.inputs["Metallic"])
    surface.image = _load(files["surface"], colour=False)
    if "normal" in files:
        normal = _image_node(material, "Normal")
        if normal is not None:
            normal.image = _load(files["normal"], colour=False)


def worn_skin(target: bpy.types.Object) -> str:
    """The name of the kit on the held or standalone weapon, or ''."""
    return next((obj[SKIN_PROP] for obj in importer.weapon_objects(target) if SKIN_PROP in obj.keys()), "")


def worn_skin_settings(target: bpy.types.Object) -> tuple[str, float, int] | None:
    """The finish on the held or standalone weapon with its wear and seed, or None."""
    root = next((obj for obj in importer.weapon_objects(target) if SKIN_PROP in obj.keys()), None)
    if root is None:
        return None
    return root[SKIN_PROP], float(root.get(WEAR_PROP, 0.0)), int(root.get(SEED_PROP, 0))


def _realign_charm(session: Session, target: bpy.types.Object) -> None:
    """Re-seat an attached charm onto the newly shown weapon body (HD vs legacy)."""
    from . import attachments as attachments_mod

    state = attachments_mod.charm_state(target)
    if state is None:
        return
    try:
        attachments_mod.set_charm_placement(session, target, offset=state.offset, scale=state.scale)
    except RuntimeError:
        pass


def remove_skin(target: bpy.types.Object, session: Session | None = None) -> None:
    """Give the held or standalone weapon its stock look back, preserving any applied stickers."""
    stickers.strip_sticker_materials(target)
    importer.ensure_scope_lens_materials(importer.weapon_objects(target))
    for obj in importer.weapon_objects(target):
        for prop in (SKIN_PROP, WEAR_PROP, SEED_PROP):
            if prop in obj.keys():
                del obj[prop]
        for slot in obj.material_slots if obj.type == "MESH" else ():
            painted = slot.material
            if painted is None or BASE_MATERIAL_PROP not in painted.keys():
                continue
            base = _base_material(painted)
            if base is None:
                # Saved by an older version, which let the stock material be dropped on save.
                # Keep the painted one: a new finish can still go on it.
                continue
            slot.material = base
            if painted.users == 0:
                bpy.data.materials.remove(painted)
    legacy, current = _bodies(target)
    if current is not None:
        _show_only(current, legacy)
    if session is not None and stickers.applied_stickers(target):
        stickers.reapply_from_props(session, target, remap=True)
    if session is not None:
        _realign_charm(session, target)


def _paint_slot(session: Session, target: bpy.types.Object, kit: skins_mod.PaintKit) -> tuple[bpy.types.Object, int, str]:
    """The weapon body that takes this finish, the slot to paint and its game material."""
    legacy, current = _bodies(target)
    body = legacy if skins_mod.uses_legacy_model(kit) and legacy is not None else current or legacy
    if body is None:
        if importer.is_character_rig(target):
            raise RuntimeError("No weapon is held to paint.")
        raise RuntimeError("No weapon mesh found to paint.")
    for index, candidate in enumerate(body.material_slots):
        source = _game_material(candidate.material)
        # A body also carries small helper materials; the one that takes paint names its paint inputs.
        if source and _image_node(candidate.material, "Base Color") is not None and session.material(source).get("composite_inputs"):
            return body, index, source
    raise RuntimeError(f"{body.name} has no material a finish can go on.")


class FinishJob:
    """Gets a finish ready, with the slow parts on a worker thread.

    Resolving the shader values, converting the game's textures and composing and
    saving the images happen off the main thread, so Blender stays usable. The two
    short steps that need Blender, reading the game's textures and putting the
    finish on the weapon, run in `step`, which the main thread calls until it
    returns True. A finish already in the cache is put on in a single step.
    """

    def __init__(self, session: Session, target: bpy.types.Object, kit: skins_mod.PaintKit, wear: float = 0.0, seed: int = 0):
        self.session, self.kit, self.seed = session, kit, seed
        self.wear = min(max(wear, kit.wear_min), kit.wear_max)  # what the scene keeps
        self.paint_wear = round(self.wear, 3)  # what the images are made with, and the cache key
        self.target_name = target.name
        self.armature_name = target.name  # kept for callers expecting the old attribute name
        self.instance = importer.instance_id(target)
        body, self.slot_index, self.body_material = _paint_slot(session, target, kit)
        self.body_name = body.name
        self.body_instance = importer.instance_id(body)
        self.out_dir = session.cache.finish_dir(_finish_key(kit, self.body_material, self.paint_wear, seed))
        self.missing: list[str] = []
        self.stage = "Converting the game's files"
        self.cancelled = False
        self._phase = "prepare"
        self._error: BaseException | None = None
        self._tracker = proc.Tracker()
        self._thread: threading.Thread | None = None
        self._values: dict = {}
        self._paths: dict[str, Path] = {}
        self._textures: dict = {}
        self._normal: Path | None = None
        self._pearl_mask: Path | None = None
        self._files = _cached_finish(self.out_dir)
        if self._files is not None:
            self.missing = _stored_missing(self.out_dir)
            self._phase, self.stage = "pearl", "Loading shader effects"
            self._run(self._prepare_pearl)
        else:
            self._run(self._prepare)

    def _run(self, work) -> None:
        def guarded():
            try:
                with proc.tracked(self._tracker):
                    work()
            except BaseException as exc:  # raised again on the main thread
                self._error = exc
        self._thread = threading.Thread(target=guarded, name="cs2rig-finish", daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        """Stop now: kill the converter and drop a finish that was being made."""
        self.cancelled = True
        self._tracker.cancel()
        if self._files is None:
            shutil.rmtree(self.out_dir, ignore_errors=True)

    def target(self) -> bpy.types.Object | None:
        """The agent or standalone weapon this job is for, by its stamped id so a rename does not lose it."""
        if self.instance:
            found = importer.find_instance(self.instance)
            if found is not None:
                return found
        return bpy.data.objects.get(self.target_name)

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def active(self) -> bool:
        return not self.cancelled and self._phase != "done"

    def wait(self) -> None:
        if self._thread is not None:
            self._thread.join()

    def _prepare(self) -> None:
        try:
            values = self.session.finish_values(self.kit, self.body_material, self.seed, self.paint_wear)
            if self.cancelled:
                return
            self.missing = finish_mod.not_shown(values)
            _store_missing(self.out_dir, self.missing)
            jobs = _texture_jobs(values)
            normal_path = values.get("g_tNormal")
            spec = shaders.pearlescent(values)
            pearl_mask_path = spec.mask if spec.enabled and spec.masked and spec.mask else ""
            extra = ([normal_path] if normal_path else []) + ([pearl_mask_path] if pearl_mask_path else [])
            exported = _export_textures(self.session, [values[shader] for shader in jobs.values()] + extra)
            self._values = values
            self._paths = {name: exported[values[shader]] for name, shader in jobs.items()}
            self._normal = exported[str(normal_path)] if normal_path else None
            self._pearl_mask = exported[str(pearl_mask_path)] if pearl_mask_path else None
        finally:
            if self.cancelled and self._files is None:
                shutil.rmtree(self.out_dir, ignore_errors=True)

    def _prepare_pearl(self) -> None:
        """Resolve shader values and any pearlescence mask off the main thread for a cached finish."""
        values = self.session.finish_values(self.kit, self.body_material, self.seed, self.paint_wear)
        spec = shaders.pearlescent(values)
        self._values = values
        self._pearl_mask = self.session.texture(spec.mask) if spec.enabled and spec.masked and spec.mask else None

    def _read_textures(self) -> None:
        self._textures = {name: _pixels(path) for name, path in self._paths.items()}
        self._paths = {}

    def _compose(self) -> None:
        if self.cancelled:
            shutil.rmtree(self.out_dir, ignore_errors=True)
            return
        try:
            self._files = _compose_values(self.kit, self._values, self._textures, self.paint_wear, self.out_dir, self._normal)
        finally:
            self._textures = {}
            if self.cancelled:  # cancelled while composing: drop what was written
                self._files = None
                shutil.rmtree(self.out_dir, ignore_errors=True)

    def _apply(self) -> None:
        target = self.target()
        if target is None:
            raise RuntimeError("The weapon was removed before its finish was ready.")
        body = (importer.find_instance(self.body_instance) if self.body_instance else None) or bpy.data.objects.get(self.body_name)
        if body is None or body.type != "MESH":
            raise RuntimeError("The weapon was removed before its finish was ready.")
        had_weather = any(
            weather_coat._has_surface_weather_node(sl.material)
            for obj in importer.weapon_objects(target)
            if obj.type == "MESH"
            for sl in obj.material_slots
            if sl.material is not None
        )
        remove_skin(target)
        if self.slot_index >= len(body.material_slots) or body.material_slots[self.slot_index].material is None:
            raise RuntimeError(f"{body.name} has no material a finish can go on.")
        slot = body.material_slots[self.slot_index]
        base = _base_material(slot.material) or slot.material
        painted = slot.material.copy()
        painted.name = f"{base.name}.{self.kit.name}"
        # A reference rather than a name: it keeps the stock material in the file when it is saved.
        painted[BASE_MATERIAL_PROP] = base
        slot.material = painted
        was_wrapped = weather_coat.unwrap_material(painted)
        set_images(painted, self._files)
        # Pearlescence is a render-time layer on top of the composed colour and
        # surface maps, so it goes on after the images are in place.
        values = self._values or self.session.finish_values(self.kit, self.body_material, self.seed, self.paint_wear)
        spec = shaders.pearlescent(values)
        mask_path = self._pearl_mask
        if mask_path is None and spec.enabled and spec.masked and spec.mask:
            mask_path = self.session.texture(spec.mask)
        mask = _load(mask_path, colour=False) if mask_path is not None else None
        uv_map = body.data.uv_layers[0].name if body.data.uv_layers else "UVMap"
        _apply_pearlescence(painted, spec, mask, uv_map)
        weather_coat.ensure_outermost(painted, force=(was_wrapped or had_weather))

        legacy, current = _bodies(target)
        _show_only(body, legacy if body is current else current)
        root = importer.weapon_root(target) or body
        root[SKIN_PROP] = self.kit.name
        root[WEAR_PROP] = self.wear
        root[SEED_PROP] = self.seed
        if stickers.applied_stickers(target):
            stickers.reapply_from_props(self.session, target, remap=True)
        _realign_charm(self.session, target)

    def step(self, context: bpy.types.Context) -> bool:
        """Move the job on from the main thread. True once the finish is on the weapon."""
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
        self._apply()
        self._phase = "done"
        return True


def apply_skin(context: bpy.types.Context, session: Session, target: bpy.types.Object, kit: skins_mod.PaintKit, wear: float = 0.0, seed: int = 0) -> list[str]:
    """Paint the held or standalone weapon, waiting for the finish to be ready. Returns the parts that are not shown, in words."""
    job = FinishJob(session, target, kit, wear, seed)
    while not job.step(context):
        job.wait()
    return job.missing
