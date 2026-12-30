"""Non-destructive live character, glove & weapon surface weather shaders.

Provides the shared ``CS2_Live_Surface_Weather`` shader node group driven by
View Layer custom properties:

- ``cs2_char_rain`` (0..1): wets cloth/skin/metal with albedo darkening, wet
  roughness drop, clearcoat gloss, and 3D procedural beaded water droplets.
- ``cs2_char_snow`` (0..1): settles crisp cool-white powdery snow with
  world-space noise breakup onto top-facing surfaces (shoulders, helmet crown,
  hoods, backpacks, weapon upper rails) while leaving undersides untouched.

When both ``cs2_char_rain == 0.0`` and ``cs2_char_snow == 0.0``, every output
socket is an exact mathematical identity of its input socket.
"""

from __future__ import annotations

import bpy

from .core import maplive as core_maplive
from .core import targets
from .core import world_fx as wf_core

SURFACE_WEATHER_GROUP_NAME = "CS2_Live_Surface_Weather"
CHAR_RAIN_ATTR = "cs2_char_rain"
CHAR_SNOW_ATTR = "cs2_char_snow"
SURFACE_WEATHER_MATERIAL_PROP = "cs2rig_surface_weather"
_HELPER_PROP = "cs2rig_surface_weather_helper"
_COAT_NORMAL_MIRRORED_PROP = "cs2rig_sw_coat_normal_mirrored"
_HELPER_NAME_PREFIX = "Surface Weather Input "

_SURFACE_WEATHER_SOCKETS: tuple[str, ...] = (
    "Base Color",
    "Metallic",
    "Roughness",
    "Normal",
    "Coat Weight",
    "Coat Roughness",
    "Coat Normal",
    "Specular IOR Level",
)

# Checked ONLY against the base game material stem (never paintkit or .stickers suffixes).
_SKIP_MATERIAL_WORDS: tuple[str, ...] = (
    "glass",
    "lens",
    "lenses",
    "scope",
    "optic",
    "visor",
    "eyeball",
    "eye_l",
    "eye_r",
    "cornea",
    "eyelash",
    "tearline",
    "reticle",
    "sticker_gaps",
)

_CHARACTER_WEAPON_ROLES: frozenset[str] = frozenset(
    {
        targets.AGENT_ROLE,
        targets.VIEWMODEL_ARMS_ROLE,
        targets.SLEEVES_ROLE,
        targets.DEFAULT_GLOVES_ROLE,
        targets.GLOVE_ROLE,
        targets.WEAPON_ROOT_ROLE,
        targets.WEAPON_BODY_ROLE,
        targets.HOLSTERED_ROLE,
    }
)

_FX_SKIP_ROLES: frozenset[str] = frozenset(
    {
        wf_core.WORLD_FX_ROLE,
        wf_core.WEATHER_ROLE,
        "combat_vfx",
        "world_prop",
    }
)


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def _output(node: bpy.types.Node, *names: str):
    for name in names:
        sock = node.outputs.get(name)
        if sock is not None:
            return sock
    raise KeyError(names[0])


def _mix_socket(sockets, identifier: str):
    for sock in sockets:
        if sock.identifier == identifier:
            return sock
    raise KeyError(identifier)


def _build_droplet_layer(
    nodes,
    links,
    obj_coord,
    *,
    prefix: str,
    scale: float,
    randomness: float,
    keep_min: float,
    keep_max: float,
    rad_min: float,
    rad_max: float,
    x_base: float,
    y_base: float,
):
    """Build one 3D Voronoi F1 micro-hemisphere water-droplet height layer."""
    voro = nodes.new("ShaderNodeTexVoronoi")
    voro.name = f"{prefix} Voronoi"
    voro.voronoi_dimensions = "3D"
    voro.feature = "F1"
    voro.inputs["Scale"].default_value = float(scale)
    voro.inputs["Randomness"].default_value = float(randomness)
    voro.location = (x_base, y_base)
    links.new(obj_coord, voro.inputs["Vector"])

    sep = nodes.new("ShaderNodeSeparateColor")
    sep.name = f"{prefix} Cell Rand"
    sep.location = (x_base + 180, y_base - 100)
    links.new(voro.outputs["Color"], sep.inputs["Color"])

    # Sparse per-cell mask (only a fraction of Voronoi cells form beads).
    keep = nodes.new("ShaderNodeMapRange")
    keep.name = f"{prefix} Keep Mask"
    keep.interpolation_type = "SMOOTHSTEP"
    keep.clamp = True
    keep.inputs["From Min"].default_value = float(keep_min)
    keep.inputs["From Max"].default_value = float(keep_max)
    keep.inputs["To Min"].default_value = 0.0
    keep.inputs["To Max"].default_value = 1.0
    keep.location = (x_base + 360, y_base - 60)
    links.new(sep.outputs["Red"], keep.inputs["Value"])

    # Per-cell droplet radius variation.
    rad = nodes.new("ShaderNodeMapRange")
    rad.name = f"{prefix} Bead Radius"
    rad.clamp = True
    rad.inputs["From Min"].default_value = 0.0
    rad.inputs["From Max"].default_value = 1.0
    rad.inputs["To Min"].default_value = float(rad_min)
    rad.inputs["To Max"].default_value = float(rad_max)
    rad.location = (x_base + 360, y_base - 260)
    links.new(sep.outputs["Green"], rad.inputs["Value"])

    # Normalized distance d = clamp(F1 / radius, 0, 1).
    div = nodes.new("ShaderNodeMath")
    div.name = f"{prefix} Norm Dist"
    div.operation = "DIVIDE"
    div.use_clamp = True
    div.location = (x_base + 540, y_base + 40)
    links.new(voro.outputs["Distance"], div.inputs[0])
    links.new(rad.outputs["Result"], div.inputs[1])

    # Exact spherical-cap hemisphere height: sqrt(max(0, 1 - d^2)) * keep.
    d_sq = nodes.new("ShaderNodeMath")
    d_sq.operation = "MULTIPLY"
    d_sq.location = (x_base + 700, y_base + 40)
    links.new(div.outputs["Value"], d_sq.inputs[0])
    links.new(div.outputs["Value"], d_sq.inputs[1])

    one_minus = nodes.new("ShaderNodeMath")
    one_minus.operation = "SUBTRACT"
    one_minus.use_clamp = True
    one_minus.inputs[0].default_value = 1.0
    one_minus.location = (x_base + 860, y_base + 40)
    links.new(d_sq.outputs["Value"], one_minus.inputs[1])

    hemi = nodes.new("ShaderNodeMath")
    hemi.operation = "SQRT"
    hemi.location = (x_base + 1020, y_base + 40)
    links.new(one_minus.outputs["Value"], hemi.inputs[0])

    masked = nodes.new("ShaderNodeMath")
    masked.name = f"{prefix} Dome Height"
    masked.operation = "MULTIPLY"
    masked.location = (x_base + 1180, y_base)
    links.new(hemi.outputs["Value"], masked.inputs[0])
    links.new(keep.outputs["Result"], masked.inputs[1])
    return masked.outputs["Value"]


def get_or_create_surface_weather_group() -> bpy.types.ShaderNodeTree:
    """Return the shared ``CS2_Live_Surface_Weather`` shader node group, creating it once."""
    existing = bpy.data.node_groups.get(SURFACE_WEATHER_GROUP_NAME)
    if existing is not None and getattr(existing, "bl_idname", "") == "ShaderNodeTree":
        return existing

    group = bpy.data.node_groups.new(SURFACE_WEATHER_GROUP_NAME, "ShaderNodeTree")
    interface = group.interface

    sockets = (
        ("Base Color", "NodeSocketColor", (0.8, 0.8, 0.8, 1.0)),
        ("Metallic", "NodeSocketFloat", 0.0),
        ("Roughness", "NodeSocketFloat", 0.5),
        ("Normal", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("Coat Weight", "NodeSocketFloat", 0.0),
        ("Coat Roughness", "NodeSocketFloat", 0.03),
        ("Coat Normal", "NodeSocketVector", (0.0, 0.0, 1.0)),
        ("Specular IOR Level", "NodeSocketFloat", 0.5),
    )
    for name, kind, default in sockets:
        sock = interface.new_socket(name=name, in_out="INPUT", socket_type=kind)
        try:
            sock.default_value = default
        except (AttributeError, TypeError, ValueError):
            pass
    for name, kind, _default in sockets:
        interface.new_socket(name=name, in_out="OUTPUT", socket_type=kind)

    nodes = group.nodes
    links = group.links

    g_in = nodes.new("NodeGroupInput")
    g_in.name = "Surface Weather Inputs"
    g_in.location = (-2100, 100)

    g_out = nodes.new("NodeGroupOutput")
    g_out.name = "Surface Weather Outputs"
    g_out.location = (1800, 100)

    # ------------------------------------------------------------------
    # View Layer Drivers: cs2_char_rain (0..1) and cs2_char_snow (0..1)
    # ------------------------------------------------------------------
    attr_rain = nodes.new("ShaderNodeAttribute")
    attr_rain.name = "Char Rain Attribute"
    attr_rain.attribute_type = "VIEW_LAYER"
    attr_rain.attribute_name = CHAR_RAIN_ATTR
    attr_rain.location = (-1900, 720)

    rain_clamp = nodes.new("ShaderNodeClamp")
    rain_clamp.name = "Char Rain Clamp"
    rain_clamp.inputs["Min"].default_value = 0.0
    rain_clamp.inputs["Max"].default_value = 1.0
    rain_clamp.location = (-1700, 720)
    links.new(_output(attr_rain, "Factor", "Fac"), rain_clamp.inputs["Value"])
    rain = rain_clamp.outputs["Result"]

    rain_active = nodes.new("ShaderNodeMapRange")
    rain_active.name = "Rain Active Gate"
    rain_active.interpolation_type = "SMOOTHSTEP"
    rain_active.clamp = True
    rain_active.inputs["From Min"].default_value = 0.0
    rain_active.inputs["From Max"].default_value = 0.08
    rain_active.inputs["To Min"].default_value = 0.0
    rain_active.inputs["To Max"].default_value = 1.0
    rain_active.location = (-1480, 720)
    links.new(rain, rain_active.inputs["Value"])

    attr_snow = nodes.new("ShaderNodeAttribute")
    attr_snow.name = "Char Snow Attribute"
    attr_snow.attribute_type = "VIEW_LAYER"
    attr_snow.attribute_name = CHAR_SNOW_ATTR
    attr_snow.location = (-1900, -680)

    snow_clamp = nodes.new("ShaderNodeClamp")
    snow_clamp.name = "Char Snow Clamp"
    snow_clamp.inputs["Min"].default_value = 0.0
    snow_clamp.inputs["Max"].default_value = 1.0
    snow_clamp.location = (-1700, -680)
    links.new(_output(attr_snow, "Factor", "Fac"), snow_clamp.inputs["Value"])
    snow = snow_clamp.outputs["Result"]

    geom = nodes.new("ShaderNodeNewGeometry")
    geom.name = "World Geometry"
    geom.location = (-1900, -180)

    tex_coord = nodes.new("ShaderNodeTexCoord")
    tex_coord.name = "Object Coordinates"
    tex_coord.location = (-1900, -420)

    n_sep = nodes.new("ShaderNodeSeparateXYZ")
    n_sep.name = "World Normal Z"
    n_sep.location = (-1680, -180)
    links.new(geom.outputs["Normal"], n_sep.inputs["Vector"])

    # ------------------------------------------------------------------
    # 1. Procedural 3D Beaded Water Droplets (Object space = mm scale!)
    # ------------------------------------------------------------------
    grav_weight = nodes.new("ShaderNodeMapRange")
    grav_weight.name = "Droplet Gravity Mask"
    grav_weight.interpolation_type = "SMOOTHSTEP"
    grav_weight.clamp = True
    grav_weight.inputs["From Min"].default_value = -0.55
    grav_weight.inputs["From Max"].default_value = 0.18
    grav_weight.inputs["To Min"].default_value = 0.16
    grav_weight.inputs["To Max"].default_value = 1.0
    grav_weight.location = (-1440, -140)
    links.new(n_sep.outputs["Z"], grav_weight.inputs["Value"])

    dome_hero = _build_droplet_layer(
        nodes,
        links,
        tex_coord.outputs["Object"],
        prefix="Hero Bead",
        scale=145.0,
        randomness=0.92,
        keep_min=0.46,
        keep_max=0.56,
        rad_min=0.16,
        rad_max=0.34,
        x_base=-1640,
        y_base=-340,
    )
    dome_micro = _build_droplet_layer(
        nodes,
        links,
        tex_coord.outputs["Object"],
        prefix="Micro Bead",
        scale=310.0,
        randomness=0.95,
        keep_min=0.38,
        keep_max=0.48,
        rad_min=0.14,
        rad_max=0.26,
        x_base=-1640,
        y_base=-680,
    )

    micro_scaled = nodes.new("ShaderNodeMath")
    micro_scaled.operation = "MULTIPLY"
    micro_scaled.inputs[1].default_value = 0.60
    micro_scaled.location = (-280, -640)
    links.new(dome_micro, micro_scaled.inputs[0])

    dome_comb = nodes.new("ShaderNodeMath")
    dome_comb.name = "Combined Droplet Dome"
    dome_comb.operation = "MAXIMUM"
    dome_comb.location = (-100, -480)
    links.new(dome_hero, dome_comb.inputs[0])
    links.new(micro_scaled.outputs["Value"], dome_comb.inputs[1])

    droplet_h = nodes.new("ShaderNodeMath")
    droplet_h.name = "Droplet Height"
    droplet_h.operation = "MULTIPLY"
    droplet_h.location = (80, -440)
    links.new(dome_comb.outputs["Value"], droplet_h.inputs[0])
    links.new(grav_weight.outputs["Result"], droplet_h.inputs[1])

    bead_mask = nodes.new("ShaderNodeMath")
    bead_mask.name = "Droplet Bead Mask"
    bead_mask.operation = "MULTIPLY"
    bead_mask.use_clamp = True
    bead_mask.inputs[1].default_value = 4.5
    bead_mask.location = (260, -440)
    links.new(droplet_h.outputs["Value"], bead_mask.inputs[0])

    # ------------------------------------------------------------------
    # 2. Rain Wetness Layer (DarkenWetAlbedo, Roughness, Coat, Bump)
    # ------------------------------------------------------------------
    # Porous mask = 1 - Metallic (darkens cloth/skin/leather while keeping metal bright).
    inv_metal = nodes.new("ShaderNodeMath")
    inv_metal.operation = "SUBTRACT"
    inv_metal.use_clamp = True
    inv_metal.inputs[0].default_value = 1.0
    inv_metal.location = (-1420, 520)
    links.new(g_in.outputs["Metallic"], inv_metal.inputs[1])

    rain_rough = nodes.new("ShaderNodeMath")
    rain_rough.operation = "MULTIPLY"
    rain_rough.location = (-1220, 620)
    links.new(rain, rain_rough.inputs[0])
    links.new(g_in.outputs["Roughness"], rain_rough.inputs[1])

    rain_porous = nodes.new("ShaderNodeMath")
    rain_porous.operation = "MULTIPLY"
    rain_porous.location = (-1040, 580)
    links.new(rain_rough.outputs["Value"], rain_porous.inputs[0])
    links.new(inv_metal.outputs["Value"], rain_porous.inputs[1])

    darken_scale = nodes.new("ShaderNodeMath")
    darken_scale.name = "DarkenWetAlbedo Scale"
    darken_scale.operation = "MULTIPLY"
    darken_scale.inputs[1].default_value = 4.2
    darken_scale.location = (-860, 580)
    links.new(rain_porous.outputs["Value"], darken_scale.inputs[0])

    alb_sep = nodes.new("ShaderNodeSeparateColor")
    alb_sep.location = (-1040, 380)
    links.new(g_in.outputs["Base Color"], alb_sep.inputs["Color"])

    alb_wet = nodes.new("ShaderNodeCombineColor")
    alb_wet.name = "Rain Darkened Albedo"
    alb_wet.location = (180, 420)
    for idx, ch in enumerate(("Red", "Green", "Blue")):
        y = 540 - idx * 120
        pos = nodes.new("ShaderNodeMath")
        pos.operation = "MAXIMUM"
        pos.inputs[1].default_value = 0.0
        pos.location = (-680, y)
        links.new(alb_sep.outputs[ch], pos.inputs[0])

        p_dark = nodes.new("ShaderNodeMath")
        p_dark.operation = "POWER"
        p_dark.inputs[1].default_value = 1.25
        p_dark.location = (-500, y + 25)
        links.new(pos.outputs["Value"], p_dark.inputs[0])

        d_val = nodes.new("ShaderNodeMath")
        d_val.operation = "MULTIPLY"
        d_val.inputs[1].default_value = 0.78
        d_val.location = (-320, y + 25)
        links.new(p_dark.outputs["Value"], d_val.inputs[0])

        p_fac = nodes.new("ShaderNodeMath")
        p_fac.operation = "POWER"
        p_fac.inputs[1].default_value = 0.25
        p_fac.location = (-500, y - 30)
        links.new(pos.outputs["Value"], p_fac.inputs[0])

        f_mul = nodes.new("ShaderNodeMath")
        f_mul.operation = "MULTIPLY"
        f_mul.location = (-320, y - 30)
        links.new(p_fac.outputs["Value"], f_mul.inputs[0])
        links.new(darken_scale.outputs["Value"], f_mul.inputs[1])

        f_clamp = nodes.new("ShaderNodeClamp")
        f_clamp.inputs["Min"].default_value = 0.0
        f_clamp.inputs["Max"].default_value = 0.72
        f_clamp.location = (-160, y - 30)
        links.new(f_mul.outputs["Value"], f_clamp.inputs["Value"])

        ch_mix = nodes.new("ShaderNodeMix")
        ch_mix.data_type = "FLOAT"
        ch_mix.clamp_factor = True
        ch_mix.location = (0, y)
        links.new(f_clamp.outputs["Result"], _mix_socket(ch_mix.inputs, "Factor_Float"))
        links.new(alb_sep.outputs[ch], _mix_socket(ch_mix.inputs, "A_Float"))
        links.new(d_val.outputs["Value"], _mix_socket(ch_mix.inputs, "B_Float"))
        links.new(_mix_socket(ch_mix.outputs, "Result_Float"), alb_wet.inputs[ch])

    # Surface porosity weight: bare metals & smooth polymers (Metallic > 0.35 or Roughness < 0.42)
    # get crisp glossy wet film & pronounced water beads; matte tactical fabrics (Roughness >= 0.48,
    # non-metallic) get authentic rain-soaked fabric sheen instead of glossy latex/vinyl!
    cloth_rough = nodes.new("ShaderNodeMapRange")
    cloth_rough.name = "Porous Cloth Roughness Mask"
    cloth_rough.interpolation_type = "SMOOTHSTEP"
    cloth_rough.clamp = True
    cloth_rough.inputs["From Min"].default_value = 0.42
    cloth_rough.inputs["From Max"].default_value = 0.72
    cloth_rough.inputs["To Min"].default_value = 0.0
    cloth_rough.inputs["To Max"].default_value = 1.0
    cloth_rough.location = (-1220, 420)
    links.new(g_in.outputs["Roughness"], cloth_rough.inputs["Value"])

    is_cloth = nodes.new("ShaderNodeMath")
    is_cloth.name = "Porous Cloth Mask"
    is_cloth.operation = "MULTIPLY"
    is_cloth.use_clamp = True
    is_cloth.location = (-1040, 460)
    links.new(cloth_rough.outputs["Result"], is_cloth.inputs[0])
    links.new(inv_metal.outputs["Value"], is_cloth.inputs[1])

    # Non-cloth gloss factor: 1.0 on metal/gloves/helmet/polymer, 0.32 on porous matte cloth.
    gloss_elig = nodes.new("ShaderNodeMapRange")
    gloss_elig.name = "Wet Gloss Eligibility"
    gloss_elig.clamp = True
    gloss_elig.inputs["From Min"].default_value = 0.0
    gloss_elig.inputs["From Max"].default_value = 1.0
    gloss_elig.inputs["To Min"].default_value = 1.0
    gloss_elig.inputs["To Max"].default_value = 0.32
    gloss_elig.location = (-860, 440)
    links.new(is_cloth.outputs["Value"], gloss_elig.inputs["Value"])

    # Wet target roughness: 0.08 on metal/polymer/gloves, 0.42 on rain-soaked tactical fabric.
    wet_r_target = nodes.new("ShaderNodeMix")
    wet_r_target.data_type = "FLOAT"
    wet_r_target.clamp_factor = True
    wet_r_target.location = (-160, 260)
    links.new(is_cloth.outputs["Value"], _mix_socket(wet_r_target.inputs, "Factor_Float"))
    _mix_socket(wet_r_target.inputs, "A_Float").default_value = 0.08
    _mix_socket(wet_r_target.inputs, "B_Float").default_value = 0.42

    # Wet roughness drop -> wet_r_target on wet film, 0.025 on glistening water beads!
    r_film_fac = nodes.new("ShaderNodeMath")
    r_film_fac.operation = "MULTIPLY"
    r_film_fac.inputs[1].default_value = 0.72
    r_film_fac.location = (-160, 140)
    links.new(rain, r_film_fac.inputs[0])

    r_film_mix = nodes.new("ShaderNodeMix")
    r_film_mix.data_type = "FLOAT"
    r_film_mix.clamp_factor = True
    r_film_mix.location = (40, 140)
    links.new(r_film_fac.outputs["Value"], _mix_socket(r_film_mix.inputs, "Factor_Float"))
    links.new(g_in.outputs["Roughness"], _mix_socket(r_film_mix.inputs, "A_Float"))
    links.new(_mix_socket(wet_r_target.outputs, "Result_Float"), _mix_socket(r_film_mix.inputs, "B_Float"))

    bead_rain_raw = nodes.new("ShaderNodeMath")
    bead_rain_raw.operation = "MULTIPLY"
    bead_rain_raw.use_clamp = True
    bead_rain_raw.location = (280, -360)
    links.new(bead_mask.outputs["Value"], bead_rain_raw.inputs[0])
    links.new(rain, bead_rain_raw.inputs[1])

    bead_rain = nodes.new("ShaderNodeMath")
    bead_rain.operation = "MULTIPLY"
    bead_rain.use_clamp = True
    bead_rain.location = (440, -360)
    links.new(bead_rain_raw.outputs["Value"], bead_rain.inputs[0])
    links.new(gloss_elig.outputs["Result"], bead_rain.inputs[1])

    r_bead_mix = nodes.new("ShaderNodeMix")
    r_bead_mix.name = "Rain Bead Roughness"
    r_bead_mix.data_type = "FLOAT"
    r_bead_mix.clamp_factor = True
    r_bead_mix.location = (260, 140)
    links.new(bead_rain.outputs["Value"], _mix_socket(r_bead_mix.inputs, "Factor_Float"))
    links.new(_mix_socket(r_film_mix.outputs, "Result_Float"), _mix_socket(r_bead_mix.inputs, "A_Float"))
    _mix_socket(r_bead_mix.inputs, "B_Float").default_value = 0.025

    # Specular IOR Level boost for crisp water reflections & bead highlights (restrained on cloth).
    spec_f1 = nodes.new("ShaderNodeMath")
    spec_f1.operation = "MULTIPLY"
    spec_f1.inputs[1].default_value = 0.55
    spec_f1.location = (440, -140)
    links.new(rain, spec_f1.inputs[0])

    spec_f1_el = nodes.new("ShaderNodeMath")
    spec_f1_el.operation = "MULTIPLY"
    spec_f1_el.location = (540, -140)
    links.new(spec_f1.outputs["Value"], spec_f1_el.inputs[0])
    links.new(gloss_elig.outputs["Result"], spec_f1_el.inputs[1])

    spec_f2 = nodes.new("ShaderNodeMath")
    spec_f2.operation = "MULTIPLY"
    spec_f2.inputs[1].default_value = 0.45
    spec_f2.location = (440, -240)
    links.new(bead_rain.outputs["Value"], spec_f2.inputs[0])

    spec_fac = nodes.new("ShaderNodeMath")
    spec_fac.operation = "ADD"
    spec_fac.use_clamp = True
    spec_fac.location = (660, -180)
    links.new(spec_f1_el.outputs["Value"], spec_fac.inputs[0])
    links.new(spec_f2.outputs["Value"], spec_fac.inputs[1])

    spec_rain = nodes.new("ShaderNodeMix")
    spec_rain.name = "Rain Specular IOR"
    spec_rain.data_type = "FLOAT"
    spec_rain.clamp_factor = True
    spec_rain.location = (820, -180)
    links.new(spec_fac.outputs["Value"], _mix_socket(spec_rain.inputs, "Factor_Float"))
    links.new(g_in.outputs["Specular IOR Level"], _mix_socket(spec_rain.inputs, "A_Float"))
    _mix_socket(spec_rain.inputs, "B_Float").default_value = 0.58

    # Coat Weight: up to 0.65 on metal/polymer/gloves/helmet, softly damped on rough matte cloth.
    coat_bead_add = nodes.new("ShaderNodeMath")
    coat_bead_add.operation = "MULTIPLY_ADD"
    coat_bead_add.inputs[1].default_value = 0.20
    coat_bead_add.inputs[2].default_value = 0.45
    coat_bead_add.location = (440, -520)
    links.new(bead_mask.outputs["Value"], coat_bead_add.inputs[0])

    coat_rain_raw = nodes.new("ShaderNodeMath")
    coat_rain_raw.operation = "MULTIPLY"
    coat_rain_raw.location = (560, -520)
    links.new(rain, coat_rain_raw.inputs[0])
    links.new(coat_bead_add.outputs["Value"], coat_rain_raw.inputs[1])

    coat_rain_val = nodes.new("ShaderNodeMath")
    coat_rain_val.operation = "MULTIPLY"
    coat_rain_val.location = (680, -520)
    links.new(coat_rain_raw.outputs["Value"], coat_rain_val.inputs[0])
    links.new(gloss_elig.outputs["Result"], coat_rain_val.inputs[1])

    coat_wet = nodes.new("ShaderNodeMath")
    coat_wet.name = "Rain Coat Weight"
    coat_wet.operation = "MAXIMUM"
    coat_wet.location = (820, -520)
    links.new(g_in.outputs["Coat Weight"], coat_wet.inputs[0])
    links.new(coat_rain_val.outputs["Value"], coat_wet.inputs[1])

    # Coat Roughness: pull to 0.025 when wet.
    coat_rough_rain = nodes.new("ShaderNodeMix")
    coat_rough_rain.name = "Rain Coat Roughness"
    coat_rough_rain.data_type = "FLOAT"
    coat_rough_rain.clamp_factor = True
    coat_rough_rain.location = (800, -680)
    links.new(rain, _mix_socket(coat_rough_rain.inputs, "Factor_Float"))
    links.new(g_in.outputs["Coat Roughness"], _mix_socket(coat_rough_rain.inputs, "A_Float"))
    _mix_socket(coat_rough_rain.inputs, "B_Float").default_value = 0.025

    # Droplet Bumps on Coat Normal (crisp micro-hemispheres) & Base Normal (subtle bead glint).
    bump_coat_str = nodes.new("ShaderNodeMath")
    bump_coat_str.operation = "MULTIPLY"
    bump_coat_str.inputs[1].default_value = 0.92
    bump_coat_str.location = (440, -760)
    links.new(rain, bump_coat_str.inputs[0])

    bump_coat = nodes.new("ShaderNodeBump")
    bump_coat.name = "Droplet Coat Bump"
    bump_coat.inputs["Distance"].default_value = 0.0032
    bump_coat.location = (620, -820)
    links.new(bump_coat_str.outputs["Value"], bump_coat.inputs["Strength"])
    links.new(droplet_h.outputs["Value"], bump_coat.inputs["Height"])
    links.new(g_in.outputs["Coat Normal"], bump_coat.inputs["Normal"])

    coat_norm_rain = nodes.new("ShaderNodeMix")
    coat_norm_rain.name = "Rain Coat Normal Gate"
    coat_norm_rain.data_type = "VECTOR"
    coat_norm_rain.clamp_factor = True
    coat_norm_rain.location = (820, -860)
    links.new(rain_active.outputs["Result"], _mix_socket(coat_norm_rain.inputs, "Factor_Float"))
    links.new(g_in.outputs["Coat Normal"], _mix_socket(coat_norm_rain.inputs, "A_Vector"))
    links.new(bump_coat.outputs["Normal"], _mix_socket(coat_norm_rain.inputs, "B_Vector"))

    bump_base_str = nodes.new("ShaderNodeMath")
    bump_base_str.operation = "MULTIPLY"
    bump_base_str.inputs[1].default_value = 0.48
    bump_base_str.location = (440, -1040)
    links.new(rain, bump_base_str.inputs[0])

    bump_base = nodes.new("ShaderNodeBump")
    bump_base.name = "Droplet Base Bump"
    bump_base.inputs["Distance"].default_value = 0.0024
    bump_base.location = (620, -1100)
    links.new(bump_base_str.outputs["Value"], bump_base.inputs["Strength"])
    links.new(droplet_h.outputs["Value"], bump_base.inputs["Height"])
    links.new(g_in.outputs["Normal"], bump_base.inputs["Normal"])

    base_norm_rain = nodes.new("ShaderNodeMix")
    base_norm_rain.name = "Rain Base Normal Gate"
    base_norm_rain.data_type = "VECTOR"
    base_norm_rain.clamp_factor = True
    base_norm_rain.location = (820, -1120)
    links.new(rain_active.outputs["Result"], _mix_socket(base_norm_rain.inputs, "Factor_Float"))
    links.new(g_in.outputs["Normal"], _mix_socket(base_norm_rain.inputs, "A_Vector"))
    links.new(bump_base.outputs["Normal"], _mix_socket(base_norm_rain.inputs, "B_Vector"))

    # ------------------------------------------------------------------
    # 3. Snow Dusting Layer (World N.z top-facing mask + 3D world noise)
    # ------------------------------------------------------------------
    snow_macro = nodes.new("ShaderNodeTexNoise")
    snow_macro.name = "Snow Macro Breakup"
    snow_macro.noise_dimensions = "3D"
    snow_macro.inputs["Scale"].default_value = 3.8
    snow_macro.inputs["Detail"].default_value = 5.0
    snow_macro.inputs["Roughness"].default_value = 0.62
    snow_macro.location = (-1420, -1060)
    links.new(geom.outputs["Position"], snow_macro.inputs["Vector"])

    macro_off = nodes.new("ShaderNodeMapRange")
    macro_off.clamp = True
    macro_off.inputs["From Min"].default_value = 0.22
    macro_off.inputs["From Max"].default_value = 0.78
    macro_off.inputs["To Min"].default_value = -0.22
    macro_off.inputs["To Max"].default_value = 0.22
    macro_off.location = (-1220, -1060)
    links.new(_output(snow_macro, "Fac", "Factor"), macro_off.inputs["Value"])

    snow_fine = nodes.new("ShaderNodeTexNoise")
    snow_fine.name = "Snow Fine Breakup"
    snow_fine.noise_dimensions = "3D"
    snow_fine.inputs["Scale"].default_value = 18.0
    snow_fine.inputs["Detail"].default_value = 4.0
    snow_fine.inputs["Roughness"].default_value = 0.65
    snow_fine.location = (-1420, -1300)
    links.new(geom.outputs["Position"], snow_fine.inputs["Vector"])

    fine_off = nodes.new("ShaderNodeMapRange")
    fine_off.clamp = True
    fine_off.inputs["From Min"].default_value = 0.22
    fine_off.inputs["From Max"].default_value = 0.78
    fine_off.inputs["To Min"].default_value = -0.10
    fine_off.inputs["To Max"].default_value = 0.10
    fine_off.location = (-1220, -1300)
    links.new(_output(snow_fine, "Fac", "Factor"), fine_off.inputs["Value"])

    nz_plus_macro = nodes.new("ShaderNodeMath")
    nz_plus_macro.operation = "ADD"
    nz_plus_macro.location = (-1000, -1100)
    links.new(n_sep.outputs["Z"], nz_plus_macro.inputs[0])
    links.new(macro_off.outputs["Result"], nz_plus_macro.inputs[1])

    nz_perturbed = nodes.new("ShaderNodeMath")
    nz_perturbed.operation = "ADD"
    nz_perturbed.location = (-820, -1160)
    links.new(nz_plus_macro.outputs["Value"], nz_perturbed.inputs[0])
    links.new(fine_off.outputs["Result"], nz_perturbed.inputs[1])

    # Top-facing smoothstep(0.42..0.82, N.z + noise).
    top_mask = nodes.new("ShaderNodeMapRange")
    top_mask.name = "Snow Top Mask"
    top_mask.interpolation_type = "SMOOTHSTEP"
    top_mask.clamp = True
    top_mask.inputs["From Min"].default_value = 0.42
    top_mask.inputs["From Max"].default_value = 0.82
    top_mask.inputs["To Min"].default_value = 0.0
    top_mask.inputs["To Max"].default_value = 1.0
    top_mask.location = (-620, -1160)
    links.new(nz_perturbed.outputs["Value"], top_mask.inputs["Value"])

    # Smooth buildup with cs2_char_snow, strictly 0.0 when snow == 0.0!
    snow_gate = nodes.new("ShaderNodeMapRange")
    snow_gate.interpolation_type = "SMOOTHSTEP"
    snow_gate.clamp = True
    snow_gate.inputs["From Min"].default_value = 0.0
    snow_gate.inputs["From Max"].default_value = 0.12
    snow_gate.inputs["To Min"].default_value = 0.0
    snow_gate.inputs["To Max"].default_value = 1.0
    snow_gate.location = (-620, -1400)
    links.new(snow, snow_gate.inputs["Value"])

    snow_gain = nodes.new("ShaderNodeMath")
    snow_gain.operation = "MULTIPLY_ADD"
    snow_gain.inputs[1].default_value = 1.05
    snow_gain.inputs[2].default_value = 0.35
    snow_gain.location = (-440, -1280)
    links.new(snow, snow_gain.inputs[0])

    snow_boosted = nodes.new("ShaderNodeMath")
    snow_boosted.operation = "MULTIPLY"
    snow_boosted.location = (-260, -1220)
    links.new(top_mask.outputs["Result"], snow_boosted.inputs[0])
    links.new(snow_gain.outputs["Value"], snow_boosted.inputs[1])

    snow_shape = nodes.new("ShaderNodeMapRange")
    snow_shape.interpolation_type = "SMOOTHSTEP"
    snow_shape.clamp = True
    snow_shape.inputs["From Min"].default_value = 0.06
    snow_shape.inputs["From Max"].default_value = 0.68
    snow_shape.inputs["To Min"].default_value = 0.0
    snow_shape.inputs["To Max"].default_value = 1.0
    snow_shape.location = (-80, -1220)
    links.new(snow_boosted.outputs["Value"], snow_shape.inputs["Value"])

    snow_mask_node = nodes.new("ShaderNodeMath")
    snow_mask_node.name = "Snow Final Mask"
    snow_mask_node.operation = "MULTIPLY"
    snow_mask_node.use_clamp = True
    snow_mask_node.location = (120, -1260)
    links.new(snow_shape.outputs["Result"], snow_mask_node.inputs[0])
    links.new(snow_gate.outputs["Result"], snow_mask_node.inputs[1])
    snow_mask = snow_mask_node.outputs["Value"]

    # Powder snow micro-texture for soft bump & subtle frost variation.
    snow_grain = nodes.new("ShaderNodeTexNoise")
    snow_grain.name = "Snow Powder Grain"
    snow_grain.noise_dimensions = "3D"
    snow_grain.inputs["Scale"].default_value = 85.0
    snow_grain.inputs["Detail"].default_value = 6.0
    snow_grain.inputs["Roughness"].default_value = 0.65
    snow_grain.location = (120, -1480)
    links.new(geom.outputs["Position"], snow_grain.inputs["Vector"])

    # Cool-white powdery snow color (0.90, 0.94, 0.98) with subtle frost depth.
    snow_col_mix = nodes.new("ShaderNodeMix")
    snow_col_mix.data_type = "RGBA"
    snow_col_mix.clamp_factor = True
    snow_col_mix.location = (520, -1420)
    links.new(_output(snow_grain, "Fac", "Factor"), _mix_socket(snow_col_mix.inputs, "Factor_Float"))
    _mix_socket(snow_col_mix.inputs, "A_Color").default_value = (0.86, 0.91, 0.97, 1.0)
    _mix_socket(snow_col_mix.inputs, "B_Color").default_value = (0.93, 0.96, 0.99, 1.0)

    # Blend snow over Base Color, Metallic, Roughness, Specular, Coat, Normals.
    out_color = nodes.new("ShaderNodeMix")
    out_color.name = "Final Base Color"
    out_color.data_type = "RGBA"
    out_color.clamp_factor = True
    out_color.location = (1300, 420)
    links.new(snow_mask, _mix_socket(out_color.inputs, "Factor_Float"))
    links.new(alb_wet.outputs["Color"], _mix_socket(out_color.inputs, "A_Color"))
    links.new(_mix_socket(snow_col_mix.outputs, "Result_Color"), _mix_socket(out_color.inputs, "B_Color"))
    links.new(_mix_socket(out_color.outputs, "Result_Color"), g_out.inputs["Base Color"])

    out_metal = nodes.new("ShaderNodeMix")
    out_metal.name = "Final Metallic"
    out_metal.data_type = "FLOAT"
    out_metal.clamp_factor = True
    out_metal.location = (1300, 220)
    links.new(snow_mask, _mix_socket(out_metal.inputs, "Factor_Float"))
    links.new(g_in.outputs["Metallic"], _mix_socket(out_metal.inputs, "A_Float"))
    _mix_socket(out_metal.inputs, "B_Float").default_value = 0.0
    links.new(_mix_socket(out_metal.outputs, "Result_Float"), g_out.inputs["Metallic"])

    out_rough = nodes.new("ShaderNodeMix")
    out_rough.name = "Final Roughness"
    out_rough.data_type = "FLOAT"
    out_rough.clamp_factor = True
    out_rough.location = (1300, 40)
    links.new(snow_mask, _mix_socket(out_rough.inputs, "Factor_Float"))
    links.new(_mix_socket(r_bead_mix.outputs, "Result_Float"), _mix_socket(out_rough.inputs, "A_Float"))
    _mix_socket(out_rough.inputs, "B_Float").default_value = 0.62
    links.new(_mix_socket(out_rough.outputs, "Result_Float"), g_out.inputs["Roughness"])

    out_spec = nodes.new("ShaderNodeMix")
    out_spec.name = "Final Specular IOR Level"
    out_spec.data_type = "FLOAT"
    out_spec.clamp_factor = True
    out_spec.location = (1300, -140)
    links.new(snow_mask, _mix_socket(out_spec.inputs, "Factor_Float"))
    links.new(_mix_socket(spec_rain.outputs, "Result_Float"), _mix_socket(out_spec.inputs, "A_Float"))
    _mix_socket(out_spec.inputs, "B_Float").default_value = 0.42
    links.new(_mix_socket(out_spec.outputs, "Result_Float"), g_out.inputs["Specular IOR Level"])

    out_coat_w = nodes.new("ShaderNodeMix")
    out_coat_w.name = "Final Coat Weight"
    out_coat_w.data_type = "FLOAT"
    out_coat_w.clamp_factor = True
    out_coat_w.location = (1300, -340)
    links.new(snow_mask, _mix_socket(out_coat_w.inputs, "Factor_Float"))
    links.new(coat_wet.outputs["Value"], _mix_socket(out_coat_w.inputs, "A_Float"))
    _mix_socket(out_coat_w.inputs, "B_Float").default_value = 0.14
    links.new(_mix_socket(out_coat_w.outputs, "Result_Float"), g_out.inputs["Coat Weight"])

    out_coat_r = nodes.new("ShaderNodeMix")
    out_coat_r.name = "Final Coat Roughness"
    out_coat_r.data_type = "FLOAT"
    out_coat_r.clamp_factor = True
    out_coat_r.location = (1300, -540)
    links.new(snow_mask, _mix_socket(out_coat_r.inputs, "Factor_Float"))
    links.new(_mix_socket(coat_rough_rain.outputs, "Result_Float"), _mix_socket(out_coat_r.inputs, "A_Float"))
    _mix_socket(out_coat_r.inputs, "B_Float").default_value = 0.36
    links.new(_mix_socket(out_coat_r.outputs, "Result_Float"), g_out.inputs["Coat Roughness"])

    snow_bump_str = nodes.new("ShaderNodeMath")
    snow_bump_str.operation = "MULTIPLY"
    snow_bump_str.inputs[1].default_value = 0.28
    snow_bump_str.location = (1040, -1180)
    links.new(snow_mask, snow_bump_str.inputs[0])

    snow_bump = nodes.new("ShaderNodeBump")
    snow_bump.name = "Snow Powder Bump"
    snow_bump.inputs["Distance"].default_value = 0.0045
    snow_bump.location = (1220, -1180)
    links.new(snow_bump_str.outputs["Value"], snow_bump.inputs["Strength"])
    links.new(_output(snow_grain, "Fac", "Factor"), snow_bump.inputs["Height"])
    links.new(_mix_socket(base_norm_rain.outputs, "Result_Vector"), snow_bump.inputs["Normal"])

    out_norm = nodes.new("ShaderNodeMix")
    out_norm.name = "Final Normal"
    out_norm.data_type = "VECTOR"
    out_norm.clamp_factor = True
    out_norm.location = (1480, -820)
    links.new(snow_mask, _mix_socket(out_norm.inputs, "Factor_Float"))
    links.new(_mix_socket(base_norm_rain.outputs, "Result_Vector"), _mix_socket(out_norm.inputs, "A_Vector"))
    links.new(snow_bump.outputs["Normal"], _mix_socket(out_norm.inputs, "B_Vector"))
    links.new(_mix_socket(out_norm.outputs, "Result_Vector"), g_out.inputs["Normal"])

    out_coat_norm = nodes.new("ShaderNodeMix")
    out_coat_norm.name = "Final Coat Normal"
    out_coat_norm.data_type = "VECTOR"
    out_coat_norm.clamp_factor = True
    out_coat_norm.location = (1480, -1040)
    links.new(snow_mask, _mix_socket(out_coat_norm.inputs, "Factor_Float"))
    links.new(_mix_socket(coat_norm_rain.outputs, "Result_Vector"), _mix_socket(out_coat_norm.inputs, "A_Vector"))
    links.new(snow_bump.outputs["Normal"], _mix_socket(out_coat_norm.inputs, "B_Vector"))
    links.new(_mix_socket(out_coat_norm.outputs, "Result_Vector"), g_out.inputs["Coat Normal"])

    return group


def _is_character_or_weapon_object(obj: bpy.types.Object) -> bool:
    if obj is None or obj.type != "MESH" or obj.library is not None:
        return False
    role = str(obj.get(targets.ROLE_PROP, "") or "")
    if role in _FX_SKIP_ROLES:
        return False
    if obj.get(wf_core.WORLD_FX_OWNER_PROP) or obj.get(wf_core.WEATHER_OWNER_PROP):
        return False
    if role in _CHARACTER_WEAPON_ROLES:
        return True
    if targets.rig_above(obj) is not None:
        return True
    if targets.weapon_root_above(obj) is not None:
        return True
    if targets.holstered_weapon_above(obj) is not None:
        return True
    # Imported character/weapon meshes sometimes carry cs2rig_agent / cs2rig_weapon directly.
    if targets.AGENT_KEY_PROP in obj.keys() or targets.WEAPON_KEY_PROP in obj.keys():
        return True
    return False


def _vmat_stem(mat: bpy.types.Material) -> str:
    """Extract the filename stem from a material's game vmat metadata, if present."""
    raw = mat.get("cs2rig_game_material")
    if isinstance(raw, str) and raw.strip():
        part = raw.replace("\\", "/").rsplit("/", 1)[-1]
        return part.split(".", 1)[0].lower()
    vmat = mat.get("vmat")
    try:
        name = str(vmat["Name"])
    except (TypeError, KeyError):
        name = ""
    if name:
        part = name.replace("\\", "/").rsplit("/", 1)[-1]
        return part.split(".", 1)[0].lower()
    return ""


def _base_material_stem(mat: bpy.types.Material) -> str:
    """Resolve the underlying base game material stem, ignoring paintkit & `.stickers` suffixes."""
    cur: bpy.types.Material = mat
    seen: set[int] = set()
    while cur is not None:
        ptr = cur.as_pointer()
        if ptr in seen:
            break
        seen.add(ptr)
        nxt = None
        for prop in ("cs2rig_sticker_base_material", "cs2rig_base_material"):
            if prop not in cur.keys():
                continue
            ref = cur[prop]
            if isinstance(ref, bpy.types.Material) and ref != cur:
                nxt = ref
                break
            if isinstance(ref, str) and ref:
                resolved = bpy.data.materials.get(ref)
                if resolved is not None and resolved != cur:
                    nxt = resolved
                    break
                return ref.split(".", 1)[0].lower()
        if nxt is None:
            break
        cur = nxt

    vmat_stem = _vmat_stem(cur)
    if vmat_stem:
        return vmat_stem
    return cur.name.split(".", 1)[0].lower()


def _is_weapon_sticker_material(mat: bpy.types.Material, base_stem: str) -> bool:
    """True for opaque CS2 weapon body `.stickers` wrapper materials (excluding `sticker_gaps`)."""
    if "sticker_gaps" in base_stem:
        return False
    return "cs2rig_sticker_base_material" in mat.keys() or mat.name.lower().endswith(".stickers")


def _is_eligible_material(mat: bpy.types.Material | None) -> bool:
    if mat is None or mat.library is not None:
        return False
    if mat.get(core_maplive.WETNESS_MATERIAL_PROP):
        return False
    if mat.get("cs2rig_scope_lens") or mat.get("cs2rig_eyewear_glass"):
        return False
    if mat.get(wf_core.WORLD_FX_OWNER_PROP) or mat.get(wf_core.WEATHER_OWNER_PROP):
        return False
    role = str(mat.get(targets.ROLE_PROP, "") or "")
    if role in _FX_SKIP_ROLES:
        return False
    base_stem = _base_material_stem(mat)
    if any(word in base_stem for word in _SKIP_MATERIAL_WORDS):
        return False
    is_weapon_sticker = _is_weapon_sticker_material(mat, base_stem)
    if getattr(mat, "surface_render_method", "") == "BLENDED" and not is_weapon_sticker:
        return False
    tree = mat.node_tree
    if tree is None:
        return False
    # Never inject onto map materials that already carry CS2_Live_Wetness.
    for node in tree.nodes:
        if (
            node.type == "GROUP"
            and node.node_tree is not None
            and node.node_tree.name == core_maplive.WETNESS_GROUP_NAME
        ):
            return False
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if principled is None:
        return False
    trans = principled.inputs.get("Transmission Weight")
    if trans is not None and (trans.is_linked or float(trans.default_value) > 0.2):
        return False
    alpha = principled.inputs.get("Alpha")
    if alpha is not None and (alpha.is_linked or float(alpha.default_value) < 0.99):
        return False
    return True


def _weather_nodes(tree: bpy.types.NodeTree) -> list[bpy.types.Node]:
    return [
        n
        for n in tree.nodes
        if n.type == "GROUP" and n.node_tree is not None and n.node_tree.name == SURFACE_WEATHER_GROUP_NAME
    ]


def _is_weather_helper(node: bpy.types.Node) -> bool:
    return bool(node.get(_HELPER_PROP)) or node.name.startswith(_HELPER_NAME_PREFIX)


def _has_surface_weather_node(mat: bpy.types.Material | None) -> bool:
    tree = mat.node_tree if mat is not None else None
    if tree is None:
        return False
    return bool(_weather_nodes(tree))


def _is_outermost_and_intact(mat: bpy.types.Material | None) -> bool:
    """True when `mat` has exactly one `CS2_Live_Surface_Weather` node feeding Principled BSDF directly."""
    tree = mat.node_tree if mat is not None else None
    if tree is None:
        return False
    sw_nodes = _weather_nodes(tree)
    if len(sw_nodes) != 1:
        return False
    sw = sw_nodes[0]
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if principled is None:
        return False
    for sock_name in _SURFACE_WEATHER_SOCKETS:
        target = principled.inputs.get(sock_name)
        src_out = sw.outputs.get(sock_name)
        if target is None or src_out is None:
            continue
        if not target.is_linked or target.links[0].from_node != sw or target.links[0].from_socket != src_out:
            return False
    return True


def unwrap_material(mat: bpy.types.Material | None) -> bool:
    """Remove ``CS2_Live_Surface_Weather`` from `mat` and restore upstream links cleanly.

    Idempotent: returns ``True`` if a weather node was removed, ``False`` if `mat`
    was not wrapped.
    """
    if mat is None or mat.node_tree is None:
        return False
    tree = mat.node_tree
    sw_nodes = _weather_nodes(tree)
    if not sw_nodes:
        return False

    links = tree.links
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    helpers_to_remove: set[bpy.types.Node] = set()

    for sw in sw_nodes:
        coat_normal_mirrored = bool(sw.get(_COAT_NORMAL_MIRRORED_PROP))
        for sock_name in _SURFACE_WEATHER_SOCKETS:
            sw_in = sw.inputs.get(sock_name)
            sw_out = sw.outputs.get(sock_name)
            if sw_in is None or sw_out is None:
                continue

            out_links = list(sw_out.links)
            targets_to_wire = [lnk.to_socket for lnk in out_links]
            for lnk in out_links:
                links.remove(lnk)

            if sw_in.is_linked:
                in_link = sw_in.links[0]
                from_node = in_link.from_node
                from_sock = in_link.from_socket
                if _is_weather_helper(from_node):
                    helpers_to_remove.add(from_node)
                    # Restore constant default values back onto Principled BSDF (leave unlinked).
                    if from_node.type == "RGB":
                        val = tuple(from_node.outputs[0].default_value)
                        for dst in targets_to_wire:
                            try:
                                dst.default_value = val
                            except (AttributeError, TypeError, ValueError):
                                pass
                    elif from_node.type == "VALUE":
                        val = float(from_node.outputs[0].default_value)
                        for dst in targets_to_wire:
                            try:
                                dst.default_value = val
                            except (AttributeError, TypeError, ValueError):
                                pass
                else:
                    # Skip restoring Coat Normal when it was only mirrored from Normal during injection.
                    if sock_name == "Coat Normal" and coat_normal_mirrored:
                        continue
                    if targets_to_wire:
                        for dst in targets_to_wire:
                            links.new(from_sock, dst)
                    elif principled is not None:
                        bsdf_sock = principled.inputs.get(sock_name)
                        if bsdf_sock is not None and not bsdf_sock.is_linked:
                            links.new(from_sock, bsdf_sock)
            else:
                for dst in targets_to_wire:
                    try:
                        dst.default_value = sw_in.default_value
                    except (AttributeError, TypeError, ValueError):
                        pass

        tree.nodes.remove(sw)

    # Remove all temporary Surface Weather helper nodes that are no longer needed.
    for node in list(tree.nodes):
        if node in helpers_to_remove or _is_weather_helper(node):
            if not any(out.is_linked for out in node.outputs):
                tree.nodes.remove(node)

    if SURFACE_WEATHER_MATERIAL_PROP in mat.keys():
        del mat[SURFACE_WEATHER_MATERIAL_PROP]
    return True


def _inject_into_material(mat: bpy.types.Material, group: bpy.types.ShaderNodeTree) -> bool:
    """Insert ``CS2_Live_Surface_Weather`` upstream of ``Principled BSDF`` with zero duplicates."""
    if not _is_eligible_material(mat):
        return False
    if _has_surface_weather_node(mat):
        return False

    tree = mat.node_tree
    principled = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if principled is None:
        return False

    node = tree.nodes.new("ShaderNodeGroup")
    node.name = SURFACE_WEATHER_GROUP_NAME
    node.label = SURFACE_WEATHER_GROUP_NAME
    node.node_tree = group
    node.location = (principled.location.x - 280.0, principled.location.y)
    links = tree.links

    # Remember upstream Normal socket so Coat Normal inherits the real weapon/agent normal map when unlinked.
    normal_target = principled.inputs.get("Normal")
    upstream_normal = normal_target.links[0].from_socket if (normal_target is not None and normal_target.is_linked) else None
    geom_fallback = None

    def _get_geom_normal():
        nonlocal geom_fallback
        if geom_fallback is None:
            geom_fallback = tree.nodes.new("ShaderNodeNewGeometry")
            geom_fallback.name = "Surface Weather Input Normal"
            geom_fallback[_HELPER_PROP] = 1
            geom_fallback.location = (principled.location.x - 540.0, principled.location.y - 180.0)
        return geom_fallback.outputs["Normal"]

    for idx, sock_name in enumerate(_SURFACE_WEATHER_SOCKETS):
        target = principled.inputs.get(sock_name)
        src_in = node.inputs.get(sock_name)
        src_out = node.outputs.get(sock_name)
        if target is None or src_in is None or src_out is None:
            continue
        if target.is_linked:
            link = target.links[0]
            upstream = link.from_socket
            links.remove(link)
            links.new(upstream, src_in)
        elif sock_name == "Base Color":
            const = tree.nodes.new("ShaderNodeRGB")
            const.name = "Surface Weather Input Base Color"
            const[_HELPER_PROP] = 1
            const.location = (principled.location.x - 540.0, principled.location.y + 180.0)
            vals = tuple(target.default_value)
            if len(vals) == 3:
                vals = (*vals, 1.0)
            const.outputs[0].default_value = vals
            links.new(const.outputs[0], src_in)
        elif sock_name == "Normal":
            links.new(_get_geom_normal(), src_in)
        elif sock_name == "Coat Normal":
            if upstream_normal is not None:
                links.new(upstream_normal, src_in)
                node[_COAT_NORMAL_MIRRORED_PROP] = 1
            else:
                links.new(_get_geom_normal(), src_in)
        else:
            const = tree.nodes.new("ShaderNodeValue")
            const.name = f"Surface Weather Input {sock_name}"
            const[_HELPER_PROP] = 1
            const.location = (principled.location.x - 540.0, principled.location.y + 80.0 - idx * 55.0)
            const.outputs[0].default_value = float(target.default_value)
            links.new(const.outputs[0], src_in)
        links.new(src_out, target)

    mat[SURFACE_WEATHER_MATERIAL_PROP] = 1
    return True


def ensure_outermost(
    mat: bpy.types.Material | None,
    scene: bpy.types.Scene | None = None,
    *,
    force: bool = False,
) -> bool:
    """Ensure ``CS2_Live_Surface_Weather`` is cleanly wired as the outermost layer before Principled BSDF.

    Re-injects when `force=True`, when `mat` was already wrapped, or when the
    active scene has ``cs2_char_rain > 0`` or ``cs2_char_snow > 0``.
    """
    if mat is None:
        return False
    was_wrapped = _has_surface_weather_node(mat)
    active_scene = scene if scene is not None else getattr(bpy.context, "scene", None)
    rain, snow = get_surface_weather(active_scene)
    if not force and not was_wrapped and rain <= 0.0 and snow <= 0.0:
        return False
    if not _is_eligible_material(mat):
        return False
    if was_wrapped and _is_outermost_and_intact(mat):
        return True
    unwrap_material(mat)
    return _inject_into_material(mat, get_or_create_surface_weather_group())


rewire_material = ensure_outermost


def _eligible_scene_materials(scene: bpy.types.Scene) -> list[bpy.types.Material]:
    if scene is None:
        return []
    seen: set[int] = set()
    mats: list[bpy.types.Material] = []
    for obj in scene.objects:
        if not _is_character_or_weapon_object(obj):
            continue
        mesh = obj.data
        if mesh is None:
            continue
        for mat in mesh.materials:
            if mat is None:
                continue
            ptr = mat.as_pointer()
            if ptr in seen:
                continue
            seen.add(ptr)
            if _is_eligible_material(mat):
                mats.append(mat)
    return mats


def apply_surface_weather(
    scene: bpy.types.Scene | None,
    rain: float | None = None,
    snow: float | None = None,
    *,
    inject: bool = True,
) -> int:
    """Inject ``CS2_Live_Surface_Weather`` on character/glove/weapon materials and update View Layer drivers.

    - Skips glass/scope lenses, alpha-blended decals, FX materials, and
      map materials (which already use ``CS2_Live_Wetness``).
    - Leaves zero duplicate node instances on repeat calls and heals any
      non-outermost wiring automatically.
    - Returns the number of eligible scene materials carrying the surface weather
      node group (0 when ``inject=False`` or no eligible character/weapon meshes exist).
    """
    if scene is None:
        return 0

    for view_layer in scene.view_layers:
        if rain is not None:
            view_layer[CHAR_RAIN_ATTR] = _clamp(float(rain), 0.0, 1.0)
        if snow is not None:
            view_layer[CHAR_SNOW_ATTR] = _clamp(float(snow), 0.0, 1.0)

    if not inject:
        return 0

    eligible = _eligible_scene_materials(scene)
    if not eligible:
        return 0

    group = get_or_create_surface_weather_group()
    active_count = 0
    for mat in eligible:
        if _has_surface_weather_node(mat):
            if _is_outermost_and_intact(mat):
                active_count += 1
            elif ensure_outermost(mat, scene, force=True):
                active_count += 1
        elif _inject_into_material(mat, group):
            active_count += 1
    return active_count


def clear_surface_weather(scene: bpy.types.Scene | None) -> None:
    """Reset ``cs2_char_rain`` and ``cs2_char_snow`` to 0.0 (exact mathematical identity)."""
    if scene is None:
        return
    for view_layer in scene.view_layers:
        view_layer[CHAR_RAIN_ATTR] = 0.0
        view_layer[CHAR_SNOW_ATTR] = 0.0


def get_surface_weather(scene: bpy.types.Scene | None) -> tuple[float, float]:
    """Return ``(cs2_char_rain, cs2_char_snow)`` from the scene's primary View Layer."""
    if scene is None or len(scene.view_layers) == 0:
        return (0.0, 0.0)
    vl = scene.view_layers[0]
    try:
        r = _clamp(float(vl.get(CHAR_RAIN_ATTR, 0.0)), 0.0, 1.0)
    except (TypeError, ValueError):
        r = 0.0
    try:
        s = _clamp(float(vl.get(CHAR_SNOW_ATTR, 0.0)), 0.0, 1.0)
    except (TypeError, ValueError):
        s = 0.0
    return (r, s)
