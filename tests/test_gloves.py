import math

import numpy as np
import pytest

from core import finish, gloves, skins

SHARED = "gloves/paints/_shared_paint_generic.vcompmat"
KIT = "gloves/paints/sporty_test.vcompmat"
PAINT = "gloves/paints/sporty_test.vmat"

RECIPE_TEXT = """
{
    m_Points =
    [
        {
            m_vecCompositeMaterialAssemblyProcedures =
            [
                {
                    m_vecCompositeInputContainers =
                    [
                        { m_nCompositeMaterialInputContainerSourceType = "CONTAINER_SOURCE_TYPE_VARIABLE_FROM_TARGET_ATTR" m_strAlias = "handedness" m_strAttrNameForVar = "left" },
                        {
                            m_nCompositeMaterialInputContainerSourceType = "CONTAINER_SOURCE_TYPE_LOOSE_VARIABLES"
                            m_strAlias = "paint"
                            m_vecLooseVariables =
                            [
                                { m_strName = "m_strResourceMaterial" m_nVariableType = "LOOSE_VARIABLE_TYPE_RESOURCE_MATERIAL" m_strResourceMaterial = resource_name:"items/paint.vmat" },
                            ]
                        },
                    ]
                },
            ]
        },
    ]
}
"""


def library(extra_steps=()):
    shared = {
        "includes": [],
        "containers": {
            "target": {"source": "TARGET_MATERIAL"},
            "econ_instance": {
                "source": "LOOSE_VARIABLES",
                "variables": {"g_nRandomSeed": [0, None, None], "g_nRandomSeedAlt": [0, None, None], "g_flWearAmount": [0.0, 0.0, 1.0]},
            },
            "handedness": {"source": "VARIABLE_FROM_TARGET_ATTR", "attribute": "left"},
            "material_seed": {"source": "VARIABLE_FROM_TARGET_ATTR", "attribute": "seed_offset"},
            "instance_params": {
                "source": "LOOSE_VARIABLES",
                "variables": {"g_fPatternTexCoordOffset": [[0.0, 0.0], [0.0, 0.0], [1.0, 1.0]], "g_fPatternTexCoordRotation": [0.0, 0.0, 360.0]},
            },
        },
        "steps": [
            {"do": "RANDOM_ROLL_INPUT_VARIABLES", "seed": "econ_instance.g_nRandomSeed", "roll": ["instance_params.g_fPatternTexCoordOffset.xy"], "if": [{"test": "CONTAINER_VALUE_EQUALS", "in": "material_seed", "name": "seed_offset", "value": "1", "pass": False}]},
            {"do": "RANDOM_ROLL_INPUT_VARIABLES", "seed": "econ_instance.g_nRandomSeedAlt", "roll": ["instance_params.g_fPatternTexCoordOffset.xy"], "if": [{"test": "CONTAINER_VALUE_EQUALS", "in": "material_seed", "name": "seed_offset", "value": "1", "pass": True}]},
            {
                "do": "GENERATE_TEXTURE",
                "to": "g_tColor",
                "from": "paint",
                "steps": [
                    {"do": "SET_VALUE", "to": "F_OUTPUT_MODE", "value": 0},
                    {"do": "COPY_PROPERTY", "from": "econ_instance", "name": "g_flWearAmount", "to": "g_fWearProgress"},
                    {"do": "COPY_MATCHING_KEYS", "from": "instance_params"},
                    {"do": "SET_VALUE", "to": "g_bFlipFixup", "value": 1, "if": [{"test": "CONTAINER_VALUE_EQUALS", "in": "handedness", "name": "left", "value": "1", "pass": True}]},
                ],
            },
            {"do": "GENERATE_TEXTURE", "to": "g_tMetalness", "from": "paint", "steps": [{"do": "SET_VALUE", "to": "F_OUTPUT_MODE", "value": 2}]},
            *extra_steps,
        ],
    }
    kit = {"includes": [SHARED], "containers": {"paint": {"source": "SPECIFIC_MATERIAL", "material": PAINT}}, "steps": []}
    return {
        "materials": {PAINT: {"g_tNormal": "gloves/normal.vtex", "g_vColorTint1": (0.5, 0.5, 0.5, 0.0), "F_CLOTH_SHADING": 1}},
        "recipes": {SHARED: shared, KIT: kit},
    }


def test_recipe_keeps_the_attribute_a_container_reads_and_the_material_a_variable_names():
    out = finish.recipe(finish.parse_kv3(RECIPE_TEXT))
    assert out["containers"]["handedness"] == {"source": "VARIABLE_FROM_TARGET_ATTR", "attribute": "left"}
    assert out["containers"]["paint"]["variables"]["m_strResourceMaterial"][0] == "items/paint.vmat"


def test_glove_values_carry_the_paint_and_keep_its_normal_map():
    values = finish.resolve(library(), KIT, {}, {}, seed=3, wear=0.4, attributes=gloves.attributes(left=False))
    assert values["g_tNormal"] == "gloves/normal.vtex"
    assert values["g_fWearProgress"] == pytest.approx(0.4)
    assert values["F_OUTPUT_MODE"] == 0  # the colour pass, not the metalness one that is built after it
    assert "g_bFlipFixup" not in values  # only the left glove is flipped


def test_the_left_glove_is_flipped_and_the_hands_roll_their_own_pattern_places():
    left = finish.resolve(library(), KIT, {}, {}, seed=3, attributes=gloves.attributes(left=True))
    right = finish.resolve(library(), KIT, {}, {}, seed=3, attributes=gloves.attributes(left=False))
    again = finish.resolve(library(), KIT, {}, {}, seed=3, attributes=gloves.attributes(left=False))
    assert left["g_bFlipFixup"] == 1
    assert right["g_fPatternTexCoordOffset"] == again["g_fPatternTexCoordOffset"]
    assert left["g_fPatternTexCoordOffset"] != right["g_fPatternTexCoordOffset"]
    other = finish.resolve(library(), KIT, {}, {}, seed=4, attributes=gloves.attributes(left=False))
    assert other["g_fPatternTexCoordOffset"] != right["g_fPatternTexCoordOffset"]


def test_weapon_values_still_drop_the_normal_map_a_finish_does_not_replace():
    values = finish.resolve(library(), KIT, {}, {}, seed=3)
    assert "g_tNormal" not in values


def test_a_variable_that_names_a_material_stands_for_its_values():
    lib = library()
    lib["recipes"][KIT]["containers"]["paint"] = {"source": "LOOSE_VARIABLES", "variables": {"m_strResourceMaterial": ["items/paint.vmat_c", None, None]}}
    lib["materials"]["items/paint.vmat"] = {"g_vId1Color": (1.0, 0.0, 0.0, 1.0), "g_tLayerId": "id.vtex"}
    values = finish.resolve(lib, KIT, {}, {}, seed=1, attributes=gloves.attributes(left=True))
    assert values["g_vId1Color"] == (1.0, 0.0, 0.0, 1.0)
    assert gloves.generation(values) == 2


def make_kit(name, item="sporty_gloves", **fields):
    return skins.PaintKit(id=1, name=name, label="Vice", rarity="", style=0, wear_min=0.06, wear_max=0.8, weapons=(item,), fields=fields)


def test_glove_finishes_are_listed_by_glove_and_named_with_it():
    kits = [make_kit("b", "slick_gloves"), make_kit("a"), skins.PaintKit(2, "ak", "Redline", "", 0, 0.0, 1.0, ("weapon_ak47",), {})]
    found = gloves.glove_kits(kits)
    assert [kit.name for kit in found] == ["b", "a"]  # Driver Gloves before Sport Gloves
    assert gloves.label(found[1]) == "Sport Gloves | Vice"
    assert gloves.model_path(found[1]).endswith("glove_sporty/glove_sporty.vmdl_c")
    assert not gloves.is_glove_kit(kits[2])


def test_every_glove_item_has_a_model_in_the_shared_arms_folder():
    for item, (name, path) in gloves.GLOVES.items():
        assert name and path.startswith("agents/models/shared/arms/glove_") and path.endswith(".vmdl_c"), item


def test_the_recipe_is_the_named_one_or_the_one_next_to_the_paint():
    recipes = {KIT: {}, "gloves/paints/volatile_02/n.vcompmat": {}}
    assert gloves.recipe_for(make_kit("sporty_test"), recipes) == KIT
    assert gloves.recipe_for(make_kit("absent"), recipes) is None
    assert gloves.recipe_for(make_kit("n", composite_material_path="gloves/paints/volatile_02/n.vcompmat"), recipes) == "gloves/paints/volatile_02/n.vcompmat"
    assert gloves.recipe_for(make_kit("n", composite_material_path="gloves/paints/volatile_02/gone.vcompmat"), recipes) is None


def test_hands_are_told_apart_by_their_material_file_names():
    assert gloves.is_left("characters/models/shared/arms/glove_sporty/materials/glove_sporty_left.vmat")
    assert not gloves.is_left("characters/models/shared/arms/glove_sporty/materials/glove_sporty_right.vmat")
    assert gloves.attributes(True) == {"left": 1}
    assert gloves.attributes(False) == {"seed_offset": 1}


def test_texture_names_follow_the_shader_a_finish_is_for():
    older = {
        "g_tLayerMask": "m",
        "g_tSurface": "s",
        "g_tNormal": "n",
        "g_tDetail1": "d",
        "g_tGrunge1": "g",
        "g_tDetailNormal1": "dn",
        "g_tDamageNormal1": "xn",
        "F_PATTERN": 1,
        "g_tPattern": "p",
    }
    assert gloves.generation(older) == 1
    assert gloves.texture_names(older) == ["g_tLayerMask", "g_tSurface", "g_tNormal", "g_tDetail1", "g_tGrunge1", "g_tDetailNormal1", "g_tDamageNormal1", "g_tPattern"]
    assert gloves.raw_texture_names(older) == set()
    assert "g_tPattern" not in gloves.texture_names({**older, "F_PATTERN": 0})
    newer = {
        "g_tLayerId": "i",
        "g_tTintId": "t",
        "g_tSurface2": "s",
        "g_tSurfaceNormal2": "sn",
        "g_tSubstrateNormal2": "bn",
        "F_PATTERN": 1,
        "F_PATTERN_PAINT": 1,
        "g_tPattern": "p",
        "g_tPatternProperties": "pp",
    }
    assert gloves.generation(newer) == 2
    assert gloves.texture_names(newer) == ["g_tLayerId", "g_tTintId", "g_tSurface2", "g_tSurfaceNormal2", "g_tSubstrateNormal2", "g_tPattern", "g_tPatternProperties"]
    assert gloves.raw_texture_names(newer) == {"g_tSurfaceNormal2", "g_tSubstrateNormal2"}


def flat(value, size=4, channels=4):
    return np.full((size, size, channels), value, dtype=np.float32)


def older_values(**extra):
    values = {
        "g_vColorTint1": (0.5, 0.5, 0.5, 0.0),
        "g_vColorTint2": (1.0, 0.0, 0.0, 0.0),
        "g_fDetailMetalness1": 0.0,
        "g_fDetailMetalness2": 1.0,
        "g_fDetailRoughnessBrightness1": 1.0,
        "g_fDetailRoughnessBrightness2": 0.5,
        "g_vDamageLevels1": (0.0, 0.5, 0.0, 0.0),
        "g_fDamageBrightness1": -0.4,
        "g_fWearExponent": 1.0,
    }
    return {**values, **extra}


def older_textures():
    mask = np.zeros((8, 8, 4), dtype=np.float32)
    mask[:, 4:, 0] = 1.0  # the right half is the second material
    mask[..., 3] = 18.0 / 255.0  # tint 1 everywhere...
    mask[:, 4:, 3] = (18.0 + 29.7) / 255.0  # ...and tint 2 on the second material
    return {"g_tLayerMask": mask, "g_tSurface": flat(0.5, 8), "g_tDetail1": flat(0.8, 8), "g_tDetail2": flat(1.0, 8)}


def test_each_material_gets_its_own_tint_roughness_and_metalness():
    out = gloves.compose(older_values(), older_textures(), 8, wear=0.0)
    assert out["colour"].shape == (8, 8, 3) and out["roughness"].shape == (8, 8)
    assert out["normal"].shape == (8, 8, 3) and out["occlusion"].shape == (8, 8)
    left, right = out["colour"][4, 1], out["colour"][4, 6]
    assert abs(float(left[0] - left[1])) < 0.05  # neutral grey leather (with subtle shader noise tint)
    assert right[0] > 0.9 and right[1] < 0.2 and right[0] - right[2] > 0.5  # red tint dominates over G and B
    assert out["metalness"][4, 1] == 0.0 and out["metalness"][4, 6] == 1.0
    assert out["roughness"][4, 6] < out["roughness"][4, 1]


def test_wear_darkens_a_material_that_wears_dark():
    fresh = gloves.compose(older_values(), older_textures(), 8, wear=0.0)
    worn = gloves.compose(older_values(), older_textures(), 8, wear=1.0)
    assert worn["colour"][4, 1].mean() < fresh["colour"][4, 1].mean()
    assert fresh["colour"].min() >= 0.0 and worn["colour"].max() <= 1.0


def test_a_pattern_replaces_the_tint_it_is_set_for():
    values = older_values(F_PATTERN=1, g_nPatternReplaceIndex=2, g_nPatternMode=2, g_fPatternTexCoordScale=1.0)
    textures = {**older_textures(), "g_tPattern": flat(0.0, 4, 3)}
    out = gloves.compose(values, textures, 8, wear=0.0)
    assert out["colour"][4, 6].max() < 0.05  # black pattern where the red tint was
    assert out["colour"][4, 1].mean() > 0.3  # the rest is untouched


def test_the_newer_shader_lays_tint_colours_over_the_surface():
    values = {
        "g_tLayerId": "i",
        "g_tTintId": "t",
        "F_TINT_ID": 1,
        "F_PATTERN": 0,
        "g_vId1Color": (1.0, 1.0, 1.0, 0.0),
        "g_vId2Color": (0.0, 1.0, 0.0, 1.0),
        "g_vSurfaceColorTint1": (1.0, 1.0, 1.0, 0.0),
        "g_vDamageMinMax1": (0.0, 1.0, 0.0, 0.0),
    }
    layer_id = np.zeros((8, 8, 4), dtype=np.float32)
    layer_id[..., 0] = 1.0  # red = layer 1 in the Source2 shader
    ids = np.zeros((8, 8, 4), dtype=np.float32)
    ids[:, 4:, 0] = 32.5 / 255.0  # ceil(32.5/255 * 7) = 1 -> g_vId2Color on the right half
    textures = {"g_tLayerId": layer_id, "g_tTintId": ids, "g_tSurface1": flat((0.5, 0.5, 0.5, 1.0), 8)}
    out = gloves.compose(values, textures, 8, wear=0.0)
    assert out["colour"][4, 6][1] > 0.9 and out["colour"][4, 6][0] < 0.35 and out["colour"][4, 6][2] < 0.35
    assert abs(float(out["colour"][4, 1][0] - out["colour"][4, 1][1])) < 0.02  # untinted neutral surface on the left


def test_flip_fixup_mirrors_patterns_horizontally_in_both_generations():
    pattern = np.zeros((8, 8, 4), dtype=np.float32)
    pattern[:, :4, 0] = 1.0  # red on the left half, black on the right
    pattern[..., 3] = 1.0

    # Generation 1 (bitmap pattern, unmasked)
    v1 = older_values(F_PATTERN=1, g_nPatternMode=3, g_fPatternTexCoordScale=1.0, g_fPatternTexCoordRotation=0.0)
    t1 = {**older_textures(), "g_tPattern": pattern}
    right_1 = gloves.compose({**v1, "g_bFlipFixup": 0}, t1, 8, wear=0.0)["colour"]
    left_1 = gloves.compose({**v1, "g_bFlipFixup": 1}, t1, 8, wear=0.0)["colour"]
    assert right_1[4, 1, 0] > 0.5 and right_1[4, 6, 0] < 0.1
    assert left_1[4, 6, 0] > 0.5 and left_1[4, 1, 0] < 0.1

    # Generation 2 (paint layer pattern)
    layer_id = np.zeros((8, 8, 4), dtype=np.float32)
    layer_id[..., 0] = 1.0
    v2 = {"g_tLayerId": "i", "F_TINT_ID": 0, "F_PATTERN": 1, "F_PATTERN_PAINT": 1, "g_vPatternTexCoordScale": (1.0, 1.0)}
    t2 = {"g_tLayerId": layer_id, "g_tSurface1": flat((0.5, 0.5, 0.5, 1.0), 8), "g_tPattern": pattern}
    right_2 = gloves.compose({**v2, "g_bFlipFixup": 0}, t2, 8, wear=0.0)["colour"]
    left_2 = gloves.compose({**v2, "g_bFlipFixup": 1}, t2, 8, wear=0.0)["colour"]
    assert right_2[4, 1, 0] > 0.8 and right_2[4, 6, 0] < 0.1
    assert left_2[4, 6, 0] > 0.8 and left_2[4, 1, 0] < 0.1


def test_detail_and_damage_normals_compose_into_output_normal():
    tilted_x = flat((0.9, 0.5, 0.8, 1.0), 8)  # positive X slope
    tilted_y = flat((0.5, 0.9, 0.8, 1.0), 8)  # positive Y slope
    base_flat = flat((0.5, 0.5, 1.0, 1.0), 8)
    values = older_values(g_fDetailNormalContrast1=1.0, g_vDamageLevels1=(0.0, 0.2, 0.0, 0.0))
    textures = {
        **older_textures(),
        "g_tNormal": base_flat,
        "g_tDetailNormal1": tilted_x,
        "g_tDamageNormal1": tilted_y,
        "g_tSurface": flat((1.0, 1.0, 0.0, 1.0), 8),
        "g_tGrunge1": flat(1.0, 8),
    }
    fresh_n = gloves.compose(values, textures, 8, wear=0.0)["normal"][4, 1]
    worn_n = gloves.compose(values, textures, 8, wear=1.0)["normal"][4, 1]
    assert fresh_n[0] > 0.7 and abs(float(fresh_n[1] - 0.5)) < 0.05  # detail normal dominates when fresh
    assert worn_n[1] > 0.7 and abs(float(worn_n[0] - 0.5)) < 0.05  # damage normal takes over when worn


def test_color_adjust_matrices_match_identity_brightness_and_tint():
    ident_cc = gloves.matrix_color_correct2(1.0, 1.0, 1.0, (0.5, 0.5, 0.5))
    assert np.allclose(ident_cc, np.eye(4, dtype=np.float32), atol=1e-5)

    bright = gloves.matrix_color_correct2(1.0, 1.0, 2.0, (0.5, 0.5, 0.5))
    rgb = np.array((0.2, 0.3, 0.4, 1.0), dtype=np.float32)
    assert np.allclose((rgb @ bright)[:3], (0.4, 0.6, 0.8), atol=1e-5)

    ident_tint = gloves.matrix_color_tint2((1.0, 1.0, 1.0), 1.0)
    assert np.allclose(ident_tint, np.eye(4, dtype=np.float32), atol=1e-5)

    red_tint = gloves.matrix_color_tint2((1.0, 0.0, 0.0), 1.0)
    tinted = (np.array((0.5, 0.5, 0.5, 1.0), dtype=np.float32) @ red_tint)[:3]
    assert tinted[0] > tinted[1] and tinted[0] > tinted[2]


def test_hemioct_aniso_decoding_recovers_normal_and_roughness():
    raw = np.array([[[0.6, 0.5019608, 0.4, 0.5019608]]], dtype=np.float32)
    normal, rough = gloves._decode_hemioct_aniso(raw)
    assert np.allclose(normal[0, 0], (0.0, 0.0, 1.0), atol=1e-3)
    assert np.allclose(rough[0, 0], (0.6, 0.4), atol=1e-5)


def test_newer_shader_layer_order_and_substrate_wear():
    layer_id = np.zeros((8, 8, 4), dtype=np.float32)
    layer_id[:4, :4, 0] = 1.0  # layer 1 (R)
    layer_id[:4, 4:, 1] = 1.0  # layer 2 (G)
    layer_id[4:, :4, 2] = 1.0  # layer 3 (B)
    # bottom-right stays (0, 0, 0) -> layer 4
    values = {"g_tLayerId": "i", "F_TINT_ID": 0, "F_PATTERN": 0, "g_vDamageMinMax1": (0.0, 1.0)}
    textures = {
        "g_tLayerId": layer_id,
        "g_tSurface1": flat((1.0, 0.0, 0.0, 0.0), 8),
        "g_tSubstrate1": flat((0.0, 0.0, 1.0, 0.0), 8),
        "g_tSurface2": flat((0.0, 1.0, 0.0, 0.0), 8),
        "g_tSurface3": flat((0.0, 0.0, 1.0, 0.0), 8),
        "g_tSurface4": flat((1.0, 1.0, 0.0, 0.0), 8),
        "g_tSurfaceProperties1": flat((1.0, 0.0, 0.0, 0.8), 8),
        "g_tSubstrateProperties1": flat((1.0, 0.0, 0.0, 0.2), 8),
        "g_tDamage1": flat(1.0, 8),
        "g_tObjectProperties": flat((1.0, 0.4, 0.0, 0.0), 8),
    }
    fresh = gloves.compose(values, textures, 8, wear=0.0)["colour"]
    assert fresh[1, 1, 0] > 0.9 and fresh[1, 1, 1] < 0.05  # layer 1 red
    assert fresh[1, 6, 1] > 0.9 and fresh[1, 6, 0] < 0.05  # layer 2 green
    assert fresh[6, 1, 2] > 0.9 and fresh[6, 1, 0] < 0.05  # layer 3 blue
    assert fresh[6, 6, 0] > 0.9 and fresh[6, 6, 1] > 0.9 and fresh[6, 6, 2] < 0.05  # layer 4 yellow

    worn = gloves.compose(values, textures, 8, wear=1.0)["colour"]
    assert worn[1, 1, 2] > worn[1, 1, 0]  # worn layer 1 exposes blue substrate


def test_cloth_gets_a_sheen_only_where_the_finish_is_cloth_and_not_metal():
    values = older_values(F_CLOTH_SHADING=1, g_fDetailCloth1=1.0, g_fDetailCloth2=1.0, g_flSheenScale=2.0)
    out = gloves.compose(values, older_textures(), 8, wear=0.0)
    assert out["cloth"].shape == (8, 8) and out["sheen"].shape == (8, 8, 3)
    assert out["cloth"][4, 1] == pytest.approx(1.0)  # leather on the left is cloth
    assert out["cloth"][4, 6] == pytest.approx(0.0)  # the metal on the right never is
    off = gloves.compose({**values, "F_CLOTH_SHADING": 0}, older_textures(), 8, wear=0.0)
    assert off["cloth"].max() == 0.0


def test_the_sheen_is_the_square_root_of_the_colour_scaled_and_clamped():
    colour = np.array([[[0.25, 0.04, 1.0]]], dtype=np.float32)
    cloth, tint = gloves.sheen({"F_CLOTH_SHADING": 1}, colour, np.ones((1, 1), dtype=np.float32))
    assert tint[0, 0] == pytest.approx((0.5 * 0.667, 0.2 * 0.667, 0.667), rel=1e-4)  # the shader's default scale
    _, bright = gloves.sheen({"F_CLOTH_SHADING": 1, "g_flSheenScale": 2.5}, colour, cloth)
    assert bright[0, 0] == pytest.approx((1.0, 0.5, 1.0), rel=1e-4)


def test_the_newer_shader_reads_cloth_from_the_layer_properties():
    values = {"g_tLayerId": "i", "g_tSurfaceProperties1": "sp", "g_tSubstrateProperties1": "bp", "F_CLOTH_SHADING": 1, "g_fDamageBevelCloth1": 1.0, "g_vDamageMinMax1": (0.0, 1.0, 0.0, 0.0)}
    layer_id = np.zeros((8, 8, 4), dtype=np.float32)
    layer_id[..., 0] = 1.0
    props = flat((1.0, 0.0, 1.0, 0.8), 8)  # occlusion, metalness, cloth, height
    textures = {"g_tLayerId": layer_id, "g_tSurface1": flat((0.5, 0.5, 0.5, 1.0), 8), "g_tSurfaceProperties1": props, "g_tSubstrateProperties1": props}
    out = gloves.compose(values, textures, 8, wear=0.0)
    assert out["cloth"].min() == pytest.approx(1.0)
    metal = {**textures, "g_tSurfaceProperties1": flat((1.0, 1.0, 1.0, 0.8), 8), "g_tSubstrateProperties1": flat((1.0, 1.0, 1.0, 0.2), 8)}
    assert gloves.compose(values, metal, 8, wear=0.0)["cloth"].max() == pytest.approx(0.0)


def test_cuff_fit_shrinks_an_oversized_cuff_onto_a_thin_wrist():
    # Four wrist points of radius 0.034 m and a cuff ring of radius 0.045 m.
    arm = [(0.93, 0.034, 0.0), (0.93, -0.034, 0.0), (0.93, 0.0, 0.034), (0.93, 0.0, -0.034)]
    cuff = [(0.91, 0.045, 0.0), (0.91, -0.045, 0.0), (0.91, 0.0, 0.045), (0.91, 0.0, -0.045)]
    fit = gloves.cuff_fit(arm, cuff, clearance=0.0015)
    assert fit is not None
    assert fit.scale == pytest.approx((0.034 + 0.0015) / 0.045, abs=1e-3)
    assert fit.scale < 0.8


def test_cuff_fit_leaves_sleeves_and_already_snug_arms_alone():
    # Sleeve wider than the cuff: ratio above max_scale.
    arm = [(0.93, 0.06, 0.0), (0.93, -0.06, 0.0), (0.93, 0.0, 0.06), (0.93, 0.0, -0.06)]
    cuff = [(0.91, 0.045, 0.0), (0.91, -0.045, 0.0), (0.91, 0.0, 0.045), (0.91, 0.0, -0.045)]
    assert gloves.cuff_fit(arm, cuff) is None
    # Shared bare arm that already fills the cuff.
    arm = [(0.93, 0.045, 0.0), (0.93, -0.045, 0.0), (0.93, 0.0, 0.045), (0.93, 0.0, -0.045)]
    assert gloves.cuff_fit(arm, cuff) is None


def test_cuff_fit_clamps_and_needs_points():
    arm = [(0.93, 0.001, 0.0), (0.93, -0.001, 0.0), (0.93, 0.0, 0.001), (0.93, 0.0, -0.001)]
    cuff = [(0.91, 0.045, 0.0), (0.91, -0.045, 0.0), (0.91, 0.0, 0.045), (0.91, 0.0, -0.045)]
    fit = gloves.cuff_fit(arm, cuff)
    assert fit is not None and fit.scale == pytest.approx(gloves.MIN_CUFF_SCALE)
    assert gloves.cuff_fit(arm[:3], cuff) is None
    assert gloves.cuff_fit(arm, cuff[:3]) is None


def ellipse_points(count, ax, ay, t):
    return [
        (t, ax * math.cos(2.0 * math.pi * index / count), ay * math.sin(2.0 * math.pi * index / count))
        for index in range(count)
    ]


def test_cuff_profile_fit_wraps_an_elliptical_wrist_with_clearance_on_every_axis():
    arm = ellipse_points(24, 0.036, 0.027, 0.93)
    cuff = ellipse_points(24, 0.042, 0.030, 0.91)
    fit = gloves.cuff_profile_fit(arm, cuff, clearance=0.003)
    assert fit is not None
    assert fit.clearance == pytest.approx(0.003)
    # The fitted target contour covers every wrist sample plus the clearance margin.
    for _t, a, b in arm:
        theta = math.atan2(b, a)
        assert fit.target_radius(theta) >= math.hypot(a, b) + 0.003 - 1e-6
    # The wide axis shrinks while the narrow axis keeps positive clearance.
    assert fit.scale_at(0.0) < 1.0
    assert fit.scale_at(math.pi / 2.0) > fit.scale_at(0.0)
    assert fit.scale_at(math.pi / 2.0) >= 0.030 / 0.030 - 1e-6
    # Scaling the cuff's outer contour keeps it outside the wrist + clearance.
    for _t, a, b in cuff:
        theta = math.atan2(b, a)
        scaled = math.hypot(a, b) * fit.scale_at(theta)
        assert scaled >= math.hypot(a, b) * 0.8
    assert fit.target_radius(0.0) == pytest.approx(0.039, abs=2e-4)


def test_cuff_profile_fit_leaves_sleeves_alone_and_validates_points():
    arm = ellipse_points(24, 0.06, 0.06, 0.93)
    cuff = ellipse_points(24, 0.042, 0.030, 0.91)
    assert gloves.cuff_profile_fit(arm, cuff) is None
    arm = ellipse_points(24, 0.036, 0.027, 0.93)
    assert gloves.cuff_profile_fit(arm[:3], cuff) is None
    assert gloves.cuff_profile_fit(arm, cuff[:3]) is None
    assert gloves.cuff_profile_fit([], []) is None


def test_cuff_profile_fit_respects_the_stretch_cap():
    arm = [(0.93, 0.001, 0.0), (0.93, -0.001, 0.0), (0.93, 0.0, 0.001), (0.93, 0.0, -0.001)] * 3
    cuff = ellipse_points(24, 0.045, 0.045, 0.91)
    fit = gloves.cuff_profile_fit(arm, cuff, clearance=0.003, stretch=1.12)
    assert fit is not None
    assert fit.scale_at(0.0) == pytest.approx(gloves.MIN_CUFF_SCALE)
    assert fit.scale_at(1.0) <= 1.12 + 1e-9


def test_cuff_profile_fit_does_not_dip_between_sparse_wrist_vertices():
    # A sparse 8-vertex wrist with a UV-seam duplicate (9 points total, 8 unique angles)
    # must stay outside every polygon edge between vertices, never dipping inward.
    arm = ellipse_points(8, 0.036, 0.027, 0.95)
    arm.append(arm[0])  # UV-seam duplicate
    cuff = ellipse_points(24, 0.044, 0.034, 0.90)
    fit = gloves.cuff_profile_fit(arm, cuff, clearance=0.003)
    assert fit is not None
    # Check midpoints between adjacent wrist vertices (straight polygon edges)
    for i in range(8):
        _, x0, y0 = arm[i]
        _, x1, y1 = arm[(i + 1) % 8]
        mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        theta = math.atan2(my, mx)
        assert fit.target_radius(theta) >= math.hypot(mx, my) + 0.003 - 1e-4


def test_tiled_glove_compose_matches_single_strip_bit_exact():
    rng = np.random.default_rng(77)
    size = 16

    def rand_tex(c=4):
        return (rng.integers(0, 256, size=(size, size, c), dtype=np.uint8).astype(np.float32)) / np.float32(255.0)

    # Gen 1: exercises _dfdy edge sharpening across strip boundaries + wrap-around.
    g1_tex = {
        "g_tLayerMask": rand_tex(4),
        "g_tSurface": rand_tex(4),
        "g_tNoise": rand_tex(4),
        "g_tNormal": rand_tex(3),
        "g_tPattern": rand_tex(4),
    }
    for i in range(1, 5):
        g1_tex[f"g_tDetail{i}"] = rand_tex(4)
        g1_tex[f"g_tGrunge{i}"] = rand_tex(4)
        g1_tex[f"g_tDetailNormal{i}"] = rand_tex(3)
        g1_tex[f"g_tDamageNormal{i}"] = rand_tex(3)
    g1_vals = {"F_PATTERN": 1, "F_CLOTH_SHADING": 1}

    def alloc():
        return {
            "colour": np.empty((size, size, 3), dtype=np.float32),
            "roughness": np.empty((size, size), dtype=np.float32),
            "metalness": np.empty((size, size), dtype=np.float32),
            "normal": np.empty((size, size, 3), dtype=np.float32),
            "occlusion": np.empty((size, size), dtype=np.float32),
            "cloth": np.empty((size, size), dtype=np.float32),
            "sheen": np.empty((size, size, 3), dtype=np.float32),
        }

    ref1, tiled1 = alloc(), alloc()
    gloves._older_tiled(g1_vals, g1_tex, size, 0.35, ref1, strip_rows=size)
    gloves._older_tiled(g1_vals, g1_tex, size, 0.35, tiled1, strip_rows=4)
    for k in ref1:
        assert np.array_equal(ref1[k], tiled1[k]), f"gen1 mismatch in {k}"

    # Gen 2 (with puffy paint): exercises _emboss_normal on both puffy_height and bevel_u across strip boundaries.
    g2_tex = {
        "g_tLayerId": rand_tex(4),
        "g_tTintId": rand_tex(4),
        "g_tObjectProperties": rand_tex(4),
        "g_tNormal": rand_tex(3),
        "g_tPattern": rand_tex(4),
    }
    for i in range(1, 5):
        for kind in ("Surface", "SurfaceNormal", "SurfaceProperties", "Substrate", "SubstrateNormal", "SubstrateProperties", "Damage", "Grime"):
            g2_tex[f"g_t{kind}{i}"] = rand_tex(4)
    g2_vals = {"g_tLayerId": "x", "F_PATTERN": 1, "F_PATTERN_PAINT": 1, "F_PUFFY_PAINT": 1, "F_TINT_ID": 1, "F_CLOTH_SHADING": 1}

    ref2, tiled2 = alloc(), alloc()
    gloves._newer_tiled(g2_vals, g2_tex, size, 0.35, ref2, strip_rows=size)
    gloves._newer_tiled(g2_vals, g2_tex, size, 0.35, tiled2, strip_rows=4)
    for k in ref2:
        assert np.array_equal(ref2[k], tiled2[k]), f"gen2 mismatch in {k}"


def test_gen1_sparse_strips_without_layer0_do_not_crash():
    rng = np.random.default_rng(99)
    size = 128

    def rand_tex(ch):
        return (rng.integers(0, 256, size=(size, size, ch), dtype=np.uint8).astype(np.float32)) / np.float32(255.0)

    mask = np.zeros((size, size, 4), dtype=np.float32)
    mask[0:32, :, 0] = 1.0  # strip 0: 100% layer 2 (layer 0 inactive)
    mask[32:64, :, 1] = 1.0  # strip 1: 100% layer 3 (layer 0 inactive)
    mask[64:96, :, 2] = 1.0  # strip 2: 100% layer 4 (layer 0 inactive)
    mask[96:128, :, :3] = 0.0  # strip 3: 100% layer 1
    mask[..., 3] = 0.25

    tex = {
        "g_tLayerMask": mask,
        "g_tSurface": rand_tex(4),
        "g_tNoise": rand_tex(4),
        "g_tNormal": rand_tex(3),
    }
    for i in range(1, 5):
        tex[f"g_tDetail{i}"] = rand_tex(4)
        tex[f"g_tGrunge{i}"] = rand_tex(4)
        tex[f"g_tDetailNormal{i}"] = rand_tex(3)
        tex[f"g_tDamageNormal{i}"] = rand_tex(3)

    vals = {"F_CLOTH_SHADING": 1}

    def alloc():
        return {
            "colour": np.empty((size, size, 3), dtype=np.float32),
            "roughness": np.empty((size, size), dtype=np.float32),
            "metalness": np.empty((size, size), dtype=np.float32),
            "normal": np.empty((size, size, 3), dtype=np.float32),
            "occlusion": np.empty((size, size), dtype=np.float32),
            "cloth": np.empty((size, size), dtype=np.float32),
            "sheen": np.empty((size, size, 3), dtype=np.float32),
        }

    ref, tiled = alloc(), alloc()
    gloves._older_tiled(vals, tex, size, 0.35, ref, strip_rows=size)
    gloves._older_tiled(vals, tex, size, 0.35, tiled, strip_rows=32)
    for k in ref:
        assert np.array_equal(ref[k], tiled[k]), f"sparse gen1 mismatch in {k}"

    # All-layer-2 whole frame (no layer 0 anywhere)
    mask_only2 = np.zeros((32, 32, 4), dtype=np.float32)
    mask_only2[..., 0] = 1.0
    tex_only2 = {**tex, "g_tLayerMask": mask_only2}
    out_only2 = gloves.compose(vals, tex_only2, 32, wear=0.35)
    assert out_only2["colour"].shape == (32, 32, 3)


def test_cuff_profile_fit_ignores_nan_rows_cleanly():
    arm = [(0.93, float("nan"), 0.0), (0.93, -0.03, 0.0), (0.93, 0.0, 0.03), (0.93, 0.0, -0.03)]
    cuff = [(0.91, 0.045, 0.0), (0.91, -0.045, 0.0), (0.91, 0.0, 0.045), (0.91, 0.0, -0.045)]
    assert gloves.cuff_profile_fit(arm, cuff) is None


def test_cuff_profile_fit_tapers_slim_bell_collar_despite_inner_liner_fold():
    # Off-center slim bare wrist (centroid at (+0.008, -0.005)) with watch outlier at r=5.2 cm.
    arm = [(t, u + 0.008, v - 0.005) for t, u, v in ellipse_points(24, 0.027, 0.023, 0.90)]
    arm += [(0.90, 0.008 + 0.052, -0.005), (0.90, 0.008 + 0.051, -0.002)]  # watch outlier
    # Sport-style cuff with inner crease fold (2.8 cm), mid wall (3.7 cm), and outer bell (4.5 cm)
    # plus tiny thumb-loop vertices (0.4 cm).
    crease = [(t, u + 0.008, v - 0.005) for t, u, v in ellipse_points(24, 0.028, 0.027, 0.91)]
    mid = [(t, u + 0.008, v - 0.005) for t, u, v in ellipse_points(24, 0.037, 0.035, 0.90)]
    outer = [(t, u + 0.008, v - 0.005) for t, u, v in ellipse_points(24, 0.045, 0.043, 0.90)]
    thumb_loop = [(0.90, 0.008 + 0.004, -0.005), (0.90, 0.008 - 0.004, -0.005)]
    fit = gloves.cuff_profile_fit(arm, crease + mid + outer + thumb_loop, clearance=0.0025)
    assert fit is not None
    assert fit.center == pytest.approx((0.008, -0.005), abs=5e-4)
    # Median cuff wall (~3.7 cm) vs slim wrist (~2.95 cm) -> tapers inward at every angle!
    for i in range(72):
        theta = -math.pi + 2.0 * math.pi * i / 72.0
        assert fit.scale_at(theta) < 0.92
        assert fit.delta_at(theta) < -0.004
    d0 = fit.delta_at(0.0)
    assert 0.037 + d0 == pytest.approx(0.027 + 0.0025, abs=1.5e-3)
    # Wall thickness between mid and outer is preserved by uniform per-angle delta.
    assert (0.045 + d0) - (0.037 + d0) == pytest.approx(0.008, abs=1e-6)


def test_cuff_profile_fit_expands_smoothly_for_muscular_bare_wrist_with_cap():
    # Muscular bare wrist (4.1 x 3.5 cm, like Crasswater) inside a 3.5 cm rest cuff.
    arm = ellipse_points(24, 0.041, 0.035, 0.91)
    cuff = ellipse_points(24, 0.035, 0.035, 0.91)
    fit = gloves.cuff_profile_fit(arm, cuff, clearance=gloves.CUFF_CLEARANCE)
    assert fit is not None
    # Wide axis expands snugly without bloating past MAX_CUFF_STRETCH (1.05).
    assert 1.0 < fit.scale_at(0.0) <= gloves.MAX_CUFF_STRETCH + 1e-9
    assert gloves.MAX_CUFF_SCALE <= 1.06 and gloves.MAX_CUFF_STRETCH <= 1.06
    assert gloves.CUFF_CLEARANCE <= 0.0015
    # Even a very thick bare wrist (4.35 cm, just under BARE_WRIST_MAX_RADIUS) never balloons past cap.
    very_thick = ellipse_points(24, 0.0435, 0.043, 0.91)
    tiny_cuff = ellipse_points(24, 0.030, 0.030, 0.91)
    capped = gloves.cuff_profile_fit(very_thick, tiny_cuff, clearance=gloves.CUFF_CLEARANCE)
    assert capped is not None
    for i in range(36):
        theta = -math.pi + 2.0 * math.pi * i / 36.0
        assert capped.scale_at(theta) == pytest.approx(gloves.MAX_CUFF_STRETCH, abs=1e-6)


def test_sleeved_cuff_bounds_and_sleeve_radius_tuck():
    for t_end in (1.074, 1.095, 1.166):
        g_full, g_fade, w_full, w_fade = gloves.sleeved_cuff_bounds(t_end)
        assert g_full < g_fade <= gloves.SLEEVE_CUFF_MAX_T + 0.025 + 1e-9
        assert g_full <= gloves.SLEEVE_CUFF_MAX_T + 1e-9
        assert w_full < w_fade <= gloves.SLEEVE_CUFF_MAX_T + 0.010 + 1e-9
    # Shorter sleeve ending at 0.96 fades smoothly past 0.955..0.980.
    g_full, g_fade, w_full, w_fade = gloves.sleeved_cuff_bounds(0.96)
    assert g_full == pytest.approx(0.955)
    assert g_fade == pytest.approx(0.980)
    assert w_full < w_fade == pytest.approx(0.970)

    # Synthetic Number K / Getaway Sally dress shirt sleeve: wide upper jacket (55 mm at t=0.90)
    # tapering into a tight white dress shirt cuff (40 mm at t=1.00..1.08), while a Sport Glove
    # collar sits at 43 mm across t=0.91..1.05 and knuckles sit past t=1.12.
    angles = np.linspace(-math.pi, math.pi, 32, endpoint=False)
    sleeve_t, sleeve_u, sleeve_v = [], [], []
    for t_s, r_s in ((0.90, 0.055), (0.95, 0.050), (1.01, 0.040), (1.04, 0.040), (1.07, 0.040)):
        for a in angles:
            sleeve_t.append(t_s)
            sleeve_u.append(r_s * math.cos(a))
            sleeve_v.append(r_s * math.sin(a))

    # Glove test vertices: inside cuff at t=0.94 (r=43mm), under tight shirt hem at t=1.03 (r=43mm),
    # already safely inside at t=1.03 (r=32mm), and knuckles past fade at t=1.13 (r=48mm).
    glove_t = np.array([0.94, 1.03, 1.03, 1.13], dtype=np.float64)
    glove_u = np.array([0.043, 0.043, 0.032, 0.048], dtype=np.float64)
    glove_v = np.zeros(4, dtype=np.float64)
    shifts, center = gloves.sleeved_cuff_shifts(glove_t, glove_u, glove_v, sleeve_t, sleeve_u, sleeve_v, 0.906, 1.07)
    assert center == pytest.approx((0.0, 0.0), abs=1e-4)
    expected_clear = 0.040 - gloves.SLEEVE_CUFF_CLEARANCE
    # Both proximal cuff (t=0.94) and under-shirt-hem cuff (t=1.03) tuck inside 40 mm - clearance.
    assert 0.043 + shifts[0] == pytest.approx(expected_clear, abs=1e-3)
    assert 0.043 + shifts[1] == pytest.approx(expected_clear, abs=1e-3)
    # Vertex already inside r_sleeve - clearance is untouched.
    assert shifts[2] == 0.0
    # Knuckle vertex past fade is 100% untouched.
    assert shifts[3] == 0.0


def test_accessory_overlap_and_interior_wrist_cap_classification():
    # Darryl L bracelets end at t=0.894 before Sporty t_rim=0.906 -> do NOT block cuff fitting.
    assert not gloves.accessory_overlaps_cuff_rim(0.747, 0.812, 0.906)
    assert not gloves.accessory_overlaps_cuff_rim(0.802, 0.894, 0.906)
    # Moto gauntlet (t_rim=0.843) genuinely overlaps Darryl L lower bracelet -> protected.
    assert gloves.accessory_overlaps_cuff_rim(0.802, 0.894, 0.843)
    # Darryl R gold watch (t=0.758..0.965) overlaps Sporty & Driver rims -> 100% protected.
    assert gloves.accessory_overlaps_cuff_rim(0.758, 0.965, 0.906)
    assert gloves.accessory_overlaps_cuff_rim(0.758, 0.965, 0.894)

    # Frank wetsuit hem cap (t_min=0.967, r_med=31.8 mm, same wetsuit material) -> interior wrist cap.
    assert gloves.is_interior_wrist_cap(0.967, [0.030, 0.0318, 0.0368], 0.906, shares_forearm_mat=True)
    # Different material or protruding watch/bracelet -> NOT an interior wrist cap.
    assert not gloves.is_interior_wrist_cap(0.967, [0.030, 0.0318, 0.0368], 0.906, shares_forearm_mat=False)
    assert not gloves.is_interior_wrist_cap(0.758, [0.050, 0.053, 0.058], 0.906, shares_forearm_mat=True)
    assert not gloves.is_interior_wrist_cap(0.802, [0.037, 0.040, 0.044], 0.906, shares_forearm_mat=True)
    assert not gloves.is_interior_wrist_cap(0.967, [0.048, 0.052, 0.056], 0.906, shares_forearm_mat=True)


def test_slice_arm_edges_at_t_recovers_full_ring_on_sparse_low_poly_forearm():
    # Sparse 8-vertex arm tube whose quads jump straight from t=0.80 across t_rim=0.906 to t=0.98.
    n = 8
    angles = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False)
    t_vals = np.concatenate((np.full(n, 0.80), np.full(n, 0.98)))
    u_vals = np.concatenate((0.038 * np.cos(angles), 0.032 * np.cos(angles)))
    v_vals = np.concatenate((0.030 * np.sin(angles), 0.026 * np.sin(angles)))
    edges = np.column_stack((np.arange(n, dtype=np.int32), np.arange(n, 2 * n, dtype=np.int32)))

    hits = gloves.slice_arm_edges_at_t(edges, t_vals, u_vals, v_vals, 0.906)
    assert len(hits) == n
    expected_alpha = (0.906 - 0.80) / (0.98 - 0.80)
    for idx, (i0, i1, alpha, ua, va) in enumerate(hits):
        assert i0 == idx and i1 == idx + n
        assert alpha == pytest.approx(expected_alpha, abs=1e-6)
        exp_r_u = (0.038 * (1.0 - expected_alpha) + 0.032 * expected_alpha) * math.cos(angles[idx])
        exp_r_v = (0.030 * (1.0 - expected_alpha) + 0.026 * expected_alpha) * math.sin(angles[idx])
        assert ua == pytest.approx(exp_r_u, abs=1e-6)
        assert va == pytest.approx(exp_r_v, abs=1e-6)
    # Resulting slice passes filter_bare_wrist_points with centered centroid.
    flt = gloves.filter_bare_wrist_points([(0.906, ua, va) for _i0, _i1, _a, ua, va in hits])
    assert flt is not None
    assert flt[1] == pytest.approx((0.0, 0.0), abs=1e-5)


def test_filter_bare_wrist_points_rejects_thick_sleeves_and_keeps_watch_wrists():
    # Thick jacket sleeve (median r = 5.2 cm >= 4.4 cm) -> rejected.
    sleeve = ellipse_points(24, 0.052, 0.048, 0.90)
    assert gloves.filter_bare_wrist_points(sleeve) is None
    # Bare wrist (2.8 cm) with 3 watch vertices at 5.0 cm -> accepted and watch rejected!
    wrist = ellipse_points(24, 0.028, 0.025, 0.90) + [(0.90, 0.050, 0.0), (0.90, 0.049, 0.005), (0.90, 0.049, -0.005)]
    out = gloves.filter_bare_wrist_points(wrist)
    assert out is not None
    clean, _ctr = out
    assert len(clean) == 24
    assert float(np.max(np.hypot(clean[:, 1], clean[:, 2]))) < 0.035


def test_arm_hand_bone_filters_reject_pelvis_spine_leg_and_opposite_side():
    for bone in ("arm_lower_L", "arm_lower_L_TWIST", "arm_lower_L_TWIST1", "hand_L"):
        assert gloves.is_arm_hand_bone(bone, "L")
        assert gloves.is_cuff_harmonize_bone(bone, "L")
        assert not gloves.is_arm_hand_bone(bone, "R")
        assert not gloves.is_cuff_harmonize_bone(bone, "R")
    assert gloves.is_arm_hand_bone("finger_index_0_L", "L")
    assert not gloves.is_cuff_harmonize_bone("finger_index_0_L", "L")
    for foreign in ("pelvis", "spine_0", "spine_2", "leg_upper_L", "arm_upper_L", "clavicle_L", "weapon_hand_L", ""):
        assert not gloves.is_arm_hand_bone(foreign, "L")
        assert not gloves.is_cuff_harmonize_bone(foreign, "L")

    hip_vert = {"pelvis": 0.65, "leg_upper_L": 0.30, "arm_lower_L": 0.05}
    assert gloves.arm_hand_weight(hip_vert, "L") < gloves.ARM_WEIGHT_MIN
    arm_vert = {"arm_lower_L": 0.40, "arm_lower_L_TWIST1": 0.35, "hand_L": 0.25}
    assert gloves.arm_hand_weight(arm_vert, "L") == pytest.approx(1.0)


def test_cuff_weight_guards_never_emit_non_arm_bones():
    contaminated = {"pelvis": 0.60, "leg_upper_L": 0.25, "spine_1": 0.05, "arm_lower_L_TWIST1": 0.08, "hand_L": 0.02}
    cleaned = gloves.filter_cuff_weights(contaminated, "L")
    assert set(cleaned) == {"arm_lower_L_TWIST1", "hand_L"}
    assert sum(cleaned.values()) == pytest.approx(1.0)
    assert cleaned["arm_lower_L_TWIST1"] == pytest.approx(0.8)

    assert gloves.filter_cuff_weights({"pelvis": 0.7, "leg_upper_L": 0.3}, "L") == {}

    blended = gloves.blend_cuff_weights(
        {"arm_lower_L_TWIST1": 0.9, "pelvis": 0.1},
        {"arm_lower_L": 0.5, "hand_L": 0.2, "leg_upper_L": 0.3},
        0.5,
        "L",
    )
    assert all(gloves.is_arm_hand_bone(b, "L") for b in blended)
    assert "pelvis" not in blended and "leg_upper_L" not in blended
    assert sum(blended.values()) == pytest.approx(1.0)


def test_classify_wrist_island_separates_bare_arms_accessories_and_sleeves():
    # Continuous bare forearm skin tube (e.g. Little Kev, Crasswater, Darryl's skin)
    assert gloves.classify_wrist_island(0.02, 1.04, [0.031, 0.034, 0.036]) == "bare_arm"
    assert gloves.classify_wrist_island(-0.38, 1.04, [0.034, 0.035], is_bare_arm_mat=True) == "bare_arm"
    # Watch & bracelet localized rings (Bloody Darryl R watch & L bracelets)
    assert gloves.classify_wrist_island(0.76, 0.97, [0.050, 0.052, 0.056]) == "accessory"
    assert gloves.classify_wrist_island(0.80, 0.89, [0.037, 0.040, 0.044]) == "accessory"
    # Sleeves: thick jacket sleeve (D Squadron, SAS, Number K), long SWAT R sleeve, Balkan rolled cuff
    assert gloves.classify_wrist_island(-0.96, 1.16, [0.058, 0.063, 0.070]) == "sleeve"
    assert gloves.classify_wrist_island(-1.11, 1.23, [0.044, 0.045, 0.046]) == "sleeve"
    assert gloves.classify_wrist_island(0.72, 1.04, [0.054, 0.056, 0.060]) == "sleeve"


def test_interior_tuck_shifts_never_pinch_visible_forearm_and_tuck_short_stubs():
    # Slanted cuff: rim at t=0.86 on one side (+u) and t=0.92 on the opposite side (-u), radius 0.038 m.
    angles = np.linspace(-math.pi, math.pi, 48, endpoint=False)
    glove_t, glove_u, glove_v = [], [], []
    for a in angles:
        t0 = 0.89 - 0.03 * math.cos(a)
        for dt in np.linspace(0.0, 0.16, 9):
            glove_t.append(t0 + dt)
            glove_u.append(0.038 * math.cos(a))
            glove_v.append(0.038 * math.sin(a))

    # Visible bare forearm (t <= local_rim + 0.006) at r=0.037 -> MUST get 0.0 shift (no pencil wrist!).
    # Safe deep interior (t=1.02, r=0.030 <= 0.038 - 0.0045) -> MUST get 0.0 shift!
    # Protruding deep interior (t=1.02, r=0.037 > 0.0335) -> gently tucked inside r_wall - clearance, >= 0.72*r!
    body_t = np.array([0.85, 0.865, 0.92, 0.925, 1.02, 1.02], dtype=np.float64)
    body_u = np.array([0.037, 0.037, -0.037, -0.037, 0.030, 0.037], dtype=np.float64)
    body_v = np.zeros(6, dtype=np.float64)

    shifts = gloves.interior_tuck_shifts(body_t, body_u, body_v, glove_t, glove_u, glove_v)
    assert shifts[0] == 0.0  # outside cuff (+u, rim=0.86)
    assert shifts[1] == 0.0  # within tight collar margin (+u, 0.865 < 0.86 + 0.006)
    assert shifts[2] == 0.0  # at slanted rim (-u, rim=0.92)
    assert shifts[3] == 0.0  # within slanted collar margin (-u, 0.925 < 0.92 + 0.006)
    assert shifts[4] == 0.0  # deep interior already well inside glove wall
    assert shifts[5] < -0.002  # protruding deep interior nudged inside inner wall - 4.5 mm
    assert 0.037 + shifts[5] >= 0.037 * gloves.TUCK_MIN_RADIUS_RATIO - 1e-6

    # Short muscular forearm stub ending at t=0.95 inside a straight cuff (t_rim=0.906, r=0.040):
    # adaptive ramp reaches 100% full containment well before t=0.95 while t<=0.912 stays 0.0!
    flat_gt, flat_gu, flat_gv = [], [], []
    for a in angles:
        for dt in np.linspace(0.0, 0.10, 8):
            flat_gt.append(0.906 + dt)
            flat_gu.append(0.040 * math.cos(a))
            flat_gv.append(0.040 * math.sin(a))
    stub_t = np.array([0.900, 0.910, 0.945, 0.950], dtype=np.float64)
    stub_u = np.full(4, 0.041, dtype=np.float64)
    stub_v = np.zeros(4, dtype=np.float64)
    stub_shifts = gloves.interior_tuck_shifts(stub_t, stub_u, stub_v, flat_gt, flat_gu, flat_gv)
    assert stub_shifts[0] == 0.0
    assert stub_shifts[1] == 0.0
    # Full containment at t=0.945..0.950 -> shifted all the way down to r_wall - clearance.
    assert 0.041 + stub_shifts[2] == pytest.approx(0.040 - gloves.TUCK_WALL_CLEARANCE, abs=5e-4)
    assert 0.041 + stub_shifts[3] == pytest.approx(0.040 - gloves.TUCK_WALL_CLEARANCE, abs=5e-4)


def test_barycentric_triangle_weight_transfer_and_bvh_tuck_math():
    # Exact barycentric coords at triangle vertices, edge midpoint, and centroid.
    p0, p1, p2 = (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    assert gloves.triangle_barycentric(p0, p0, p1, p2) == pytest.approx((1.0, 0.0, 0.0), abs=1e-6)
    assert gloves.triangle_barycentric((0.5, 0.5, 0.0), p0, p1, p2) == pytest.approx((0.0, 0.5, 0.5), abs=1e-6)
    assert gloves.triangle_barycentric((1.0 / 3.0, 1.0 / 3.0, 0.5), p0, p1, p2) == pytest.approx(
        (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0), abs=1e-6
    )

    # Interpolated sleeve triangle weights drop foreign torso bones and normalize strictly to side's arm/hand.
    w0 = {"arm_lower_L": 0.6, "arm_lower_L_TWIST1": 0.4}
    w1 = {"arm_lower_L_TWIST1": 0.5, "hand_L": 0.3, "pelvis": 0.2}
    w2 = {"hand_L": 1.0}
    interp = gloves.interpolate_triangle_weights(w0, w1, w2, (0.5, 0.25, 0.25), "L")
    assert "pelvis" not in interp
    assert all(gloves.is_cuff_harmonize_bone(b, "L") for b in interp)
    assert sum(interp.values()) == pytest.approx(1.0)
    assert interp["arm_lower_L"] == pytest.approx(0.3 / 0.95, abs=1e-4)

    # radial_tuck_shift: zero outside t_start, zero when safely inside wall - clearance,
    # smooth ramp inside, and floored at min_ratio * r_vert.
    assert gloves.radial_tuck_shift(0.038, 0.036, 0.900, 0.910, 0.025) == 0.0
    assert gloves.radial_tuck_shift(0.028, 0.036, 0.960, 0.910, 0.025) == 0.0
    full = gloves.radial_tuck_shift(0.038, 0.036, 0.960, 0.910, 0.025, clearance=0.0055, min_ratio=0.65)
    assert 0.038 + full == pytest.approx(0.0305, abs=1e-6)
    floored = gloves.radial_tuck_shift(0.038, 0.022, 0.960, 0.910, 0.025, clearance=0.0055, min_ratio=0.65)
    assert 0.038 + floored == pytest.approx(0.038 * 0.65, abs=1e-6)

    # per_angle_rim_table recovers slanted collar rim periodically around 360 degrees.
    angles = np.linspace(-math.pi, math.pi, 48, endpoint=False)
    gt = np.array([0.89 - 0.03 * math.cos(a) for a in angles])
    gu = np.array([0.038 * math.cos(a) for a in angles])
    gv = np.array([0.038 * math.sin(a) for a in angles])
    tbl = gloves.per_angle_rim_table(gt, gu, gv, percentile=5.0)
    assert tbl is not None
    assert float(np.interp(0.0, tbl[0], tbl[1])) == pytest.approx(0.86, abs=0.005)
    assert float(np.interp(math.pi, tbl[0], tbl[1])) == pytest.approx(0.92, abs=0.005)


def test_detect_forearm_anomalies_catches_valve_bugs_and_is_idempotent():
    # Healthy CS2 agent (e.g. SAS / Diver / Gendarmerie): zero repair needed.
    healthy = gloves.detect_forearm_anomalies(
        prox_n=40,
        prox_lower=0.55,
        prox_twist1=0.14,
        mid_n=40,
        mid_lower=0.22,
        mid_twist0=0.22,
        wrist_n=30,
        wrist_twist0=0.05,
        wrist_twist1=0.67,
        wrist_hand=0.24,
        dist_upper_n=40,
        dist_upper=0.78,
        dist_upper_twist1=0.12,
    )
    assert not healthy.needs_repair

    # Crasswater / Arno R arm: arm_lower_R_TWIST1 painted at elbow, arm_upper_R_TWIST1 at bicep, hand_R at wrist.
    crass_r = gloves.detect_forearm_anomalies(
        prox_n=50,
        prox_lower=0.00,
        prox_twist1=0.95,
        mid_n=25,
        mid_lower=0.00,
        mid_twist0=0.04,
        wrist_n=25,
        wrist_twist0=0.22,
        wrist_twist1=0.19,
        wrist_hand=0.59,
        dist_upper_n=45,
        dist_upper=0.15,
        dist_upper_twist1=0.68,
    )
    assert crass_r.swap_lower and crass_r.swap_upper and crass_r.missing_wrist_twist1
    assert not crass_r.zero_twist0

    # Post-repair Crasswater R arm: completely clean and idempotent.
    crass_r_fixed = gloves.detect_forearm_anomalies(
        prox_n=50,
        prox_lower=0.92,
        prox_twist1=0.00,
        mid_n=25,
        mid_lower=0.15,
        mid_twist0=0.55,
        wrist_n=25,
        wrist_twist0=0.30,
        wrist_twist1=0.70,
        wrist_hand=0.00,
        dist_upper_n=45,
        dist_upper=0.80,
        dist_upper_twist1=0.05,
    )
    assert not crass_r_fixed.needs_repair

    # Number K / Darryl / Sally / Phoenix: zero arm_lower_TWIST + stiff 91% arm_lower mid-forearm.
    nk = gloves.detect_forearm_anomalies(
        prox_n=50,
        prox_lower=0.96,
        prox_twist1=0.01,
        mid_n=60,
        mid_lower=0.92,
        mid_twist0=0.00,
        wrist_n=50,
        wrist_twist0=0.00,
        wrist_twist1=0.25,
        wrist_hand=0.17,
        dist_upper_n=50,
        dist_upper=0.65,
        dist_upper_twist1=0.18,
    )
    assert nk.zero_twist0 and nk.stiff_forearm and not nk.swap_lower and not nk.swap_upper

    # Balkan: smooth forearm skipping 50% TWIST bone -> zero_twist0=True, stiff_forearm=False.
    balkan = gloves.detect_forearm_anomalies(
        prox_n=50,
        prox_lower=0.68,
        prox_twist1=0.25,
        mid_n=50,
        mid_lower=0.25,
        mid_twist0=0.00,
        wrist_n=40,
        wrist_twist0=0.00,
        wrist_twist1=0.55,
        wrist_hand=0.36,
    )
    assert balkan.zero_twist0 and not balkan.stiff_forearm


def test_forearm_twist_split_conserves_pool_and_avoids_non_adjacent_blends():
    for pool in (0.0, 0.45, 1.0):
        for s in (0.0, 0.15, 0.5, 0.72, 1.0):
            w_lo, w_t0, w_t1 = gloves.split_forearm_twist_weights(pool, s)
            assert w_lo + w_t0 + w_t1 == pytest.approx(pool, abs=1e-12)
            # Never simultaneously blend non-adjacent arm_lower (0%) and arm_lower_TWIST1 (100%)!
            assert not (w_lo > 1e-9 and w_t1 > 1e-9)
            if pool > 0:
                eff_s = (0.5 * w_t0 + 1.0 * w_t1) / pool
                assert eff_s == pytest.approx(s, abs=1e-12)

    # Stiff ramp stays monotonic from 0 at elbow to 0.85 near wrist, while non-stiff preserves native.
    assert gloves.target_forearm_twist_frac(0.20, 0.0, stiff=True) == pytest.approx(0.0)
    assert gloves.target_forearm_twist_frac(0.59, 0.0, stiff=True) == pytest.approx(0.425, abs=1e-3)
    assert gloves.target_forearm_twist_frac(0.96, 0.10, stiff=True) == pytest.approx(0.85, abs=1e-3)
    assert gloves.target_forearm_twist_frac(0.96, 0.92, stiff=True) == pytest.approx(0.92, abs=1e-3)
    assert gloves.target_forearm_twist_frac(0.59, 0.37, stiff=False) == pytest.approx(0.37, abs=1e-6)
