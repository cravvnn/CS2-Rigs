"""Unit tests for render-time shader effects: pearlescence, stickers and glove sheen."""

from __future__ import annotations

import pytest

from core import gloves
from core import shaders
from core import stickers as st


PRINTSTREAM = {
    "F_PAINT_STYLE": 6,
    "F_PEARLESCENCE_MASK": 1,
    "g_flPearlescentScale": 20.0,
    "g_tPearlescenceMask": "workshop/m4a1s_printstream_mask.vtex",
    "g_tGlitterNormal": "materials/default/stickers/squares_glitter_normal_tga_25145674.vtex",
    "g_flWearAmount": 0.0,
}

DOPPLER = {
    "F_PAINT_STYLE": 4,
    "g_flPearlescentScale": 0.1,
    "g_flPaintRoughness": 0.24,
}

FADE = {
    "F_PAINT_STYLE": 5,
    "g_flPearlescentScale": 0.0,
    "g_flPaintRoughness": 0.25,
}


def test_printstream_pearlescence_keeps_its_real_mask_and_scale():
    pearl = shaders.pearlescent(PRINTSTREAM)
    assert pearl.enabled
    assert pearl.scale == 20.0
    assert 1.5 < pearl.hue_cycles <= shaders.PEARLESCENT_MAX_HUE_CYCLES
    assert pearl.direction == 1.0
    assert pearl.masked is True
    assert pearl.mask == "workshop/m4a1s_printstream_mask.vtex"
    assert pearl.metallic_only is False
    assert pearl.style == 6
    assert pearl.effective_strength == pytest.approx(1.0)
    assert pearl.glitter_normal.endswith("squares_glitter_normal_tga_25145674.vtex")


def test_doppler_gets_a_broad_low_density_shift_and_negative_scales_flip_it():
    doppler = shaders.pearlescent(DOPPLER)
    assert doppler.enabled and 0.25 < doppler.hue_cycles < 0.5
    assert doppler.metallic_only is True  # anodized paint style gates pearl to metal
    assert 0.0 < doppler.strength < 0.6
    gamma = shaders.pearlescent({"F_PAINT_STYLE": 4, "g_flPearlescentScale": -0.5})
    assert gamma.direction == -1.0
    assert gamma.metallic_only is True
    assert doppler.hue_cycles < gamma.hue_cycles < 0.7
    assert gamma.scale == -0.5
    assert shaders.pearlescent({"g_flPearlescentScale": 100.0}).hue_cycles == shaders.PEARLESCENT_MAX_HUE_CYCLES


def test_fade_and_missing_scale_leave_the_material_alone():
    for values in (FADE, {}, {"g_flPearlescentScale": 0}):
        pearl = shaders.pearlescent(values)
        assert not pearl.enabled
        assert pearl.strength == 0.0
        assert pearl.effective_strength == 0.0


def test_pearlescent_scale_aliases_and_metallic_only_switch():
    assert shaders.pearlescent_scale({"flPearlescentScale": 1.5}) == 1.5
    assert shaders.pearlescent_scale({"pearlescent": -2}) == -2.0
    assert shaders.pearlescent_scale({"g_flPearlescentScale": (3.0, 4.0)}) == 3.0
    assert shaders.pearlescent({"g_flPearlescentScale": 1.0, "g_bPearlescentOnMetallicOnly": 1}).metallic_only


def test_wear_damps_the_effective_strength():
    worn = shaders.pearlescent({**PRINTSTREAM, "g_flWearAmount": 0.5})
    assert worn.wear_damping == pytest.approx(0.775)
    assert worn.effective_strength == pytest.approx(0.775)
    clamped = shaders.pearlescent({**PRINTSTREAM, "g_flWearAmount": 4.0})
    assert clamped.wear_damping == pytest.approx(0.55)


def test_strength_is_bounded_and_monotonic():
    assert shaders.pearlescent_strength(0.0) == 0.0
    assert shaders.pearlescent_strength(-3.0) == shaders.pearlescent_strength(3.0)
    values = [shaders.pearlescent_strength(scale) for scale in (0.1, 0.2, 1.0, 4.0, 20.0)]
    assert values == sorted(values)
    assert values[-1] == pytest.approx(1.0)


GLITTER = {
    "g_tSticker0": "items/assets/stickers/community/fruits_veggies/glitter_aceberry_albedo_texture.vtex",
    "g_tSfxMaskSticker0": "items/assets/stickers/community/fruits_veggies/glitter_aceberry_glitter_mask.vtex",
    "g_tGlitterNormalSticker0": "materials/default/stickers/squares_glitter_normal.vtex",
    "g_bGlitterSticker0": 1,
    "g_bHolographicSticker0": 0,
    "g_bMetallicSticker0": 0,
    "g_vColorTintSticker0": [1.0, 0.078431, 0.576471, 1.0],
    "g_flGlitterScaleSticker0": 1.0,
    "g_flSfxColorBoostSticker0": 1.0,
    "g_flTintSaturateSticker0": 0.0,
    "g_vWearBiasSticker0": [1.4, -0.3, 0.0, 0.0],
    "g_fWearScratchesSticker0": 0.45,
}

HOLO = {
    "g_tSticker0": "stickers/emskatowice2014/sticker_3dmax.vtex",
    "g_tSfxMaskSticker0": "stickers/emskatowice2014/sticker_3dmax_holomask.vtex",
    "g_tHoloSpectrumSticker0": "stickers/default/holowarp_red.vtex",
    "g_bHolographicSticker0": 1,
    "g_bMetallicSticker0": 0,
    "g_bPaperBackingSticker0": 1,
    "g_bClampSpectrumVSticker0": 1,
    "g_vColorTintSticker0": [1.0, 1.0, 1.0, 0.0],
}

LENTICULAR = {
    **HOLO,
    "g_bPaperBackingSticker0": 0,
    "g_bClampSpectrumVSticker0": 0,
    "g_tHoloSpectrumSticker0": "items/assets/stickers/community/sticker_craft/lenticular_googly_eye_holo_spectrum.vtex",
}


def test_glitter_spec_reads_the_real_mask_normal_and_tint():
    spec = st.sticker_material_spec(GLITTER, "community/fruits_veggies/glitter_aceberry", "Aceberry (Glitter)")
    assert spec["is_glitter"] is True and spec["is_holo"] is False
    assert spec["glitter_normal"].endswith("squares_glitter_normal.vtex")
    assert spec["sfx_mask"].endswith("glitter_mask.vtex")
    assert spec["glitter_scale"] == 1.0
    assert spec["color_tint"] == pytest.approx((1.0, 0.078431, 0.576471))
    assert spec["sfx_color_boost"] == 1.0
    assert spec["tint_saturate"] == 0.0
    assert st.sticker_finish_kind(spec) == "Glitter"


def test_holo_and_lenticular_kinds_come_from_the_material_and_catalogue():
    holo = st.sticker_material_spec(HOLO, "emskatowice2014/3dmax_holo", "3DMAX (Holo) | Katowice 2014")
    assert holo["is_holo"] is True and holo["is_lenticular"] is False
    assert holo["paper_backing"] is True and holo["clamp_spectrum_v"] is True
    assert st.sticker_finish_kind(holo) == "Holo"

    lent = st.sticker_material_spec(LENTICULAR, "community/sticker_craft/lenticular_googly_eye", "Googly Eye (Lenticular)")
    assert lent["is_lenticular"] is True and lent["is_holo"] is True
    assert st.sticker_finish_kind(lent) == "Lenticular"

    label_only = st.sticker_material_spec(LENTICULAR, "community/unknown", "Mystery (Lenticular)")
    assert label_only["is_lenticular"] is True


def test_foil_paper_and_gold_stay_classified():
    foil = st.sticker_material_spec({**HOLO, "g_bHolographicSticker0": 0, "g_bMetallicSticker0": 1}, "stickers2/crown_foil", "Crown (Foil)")
    assert foil["is_metallic"] is True and st.sticker_finish_kind(foil) == "Foil"
    gold = st.sticker_material_spec({**HOLO, "g_bHolographicSticker0": 0, "g_bMetallicSticker0": 1}, "antwerp2022/sig_s1mple_gold", "s1mple (Gold)")
    assert st.sticker_finish_kind(gold) == "Gold"
    paper = st.sticker_material_spec({"g_tSticker0": "x.vtex"}, "community01/howling_dawn", "Howling Dawn")
    assert st.sticker_finish_kind(paper) == "Paper"


def test_sticker_numbers_are_clamped_for_the_shader():
    wild = st.sticker_material_spec({**GLITTER, "g_flGlitterScaleSticker0": 100.0, "g_flSfxColorBoostSticker0": 10.0}, "x/glitter")
    assert wild["glitter_scale"] == st.GLITTER_SCALE_MAX
    assert wild["sfx_color_boost"] == st.SFX_BOOST_MAX
    tiny = st.sticker_material_spec({**GLITTER, "g_flGlitterScaleSticker0": -2.0, "g_flSfxColorBoostSticker0": -1.0}, "x/glitter")
    assert tiny["glitter_scale"] == st.GLITTER_SCALE_MIN
    assert tiny["sfx_color_boost"] == st.SFX_BOOST_MIN


def test_sticker_defaults_keep_paper_and_foil_paths_untouched():
    paper = st.sticker_material_spec({"g_tSticker0": "x.vtex"}, "community01/howling_dawn", "Howling Dawn")
    assert paper["sfx_mask"] == st.DEFAULT_HOLO_MASK
    assert paper["holo_spectrum"] == st.DEFAULT_HOLO_SPECTRUM
    assert paper["glitter_normal"] == st.DEFAULT_GLITTER_NORMAL
    assert paper["is_glitter"] is False and paper["is_holo"] is False
    assert paper["paper_backing"] is False and paper["clamp_spectrum_v"] is True
    assert paper["wear_bias"] == (1.0, 1.0)


VICE = {
    "F_CLOTH_SHADING": 1,
    "g_flSheenScale": 2.0,
    "layer_name_1": "gloves\\textiles\\fabric01.vmat",
    "layer_name_2": "gloves\\textiles\\rubber05.vmat",
    "layer_name_3": "gloves\\textiles\\rubber01.vmat",
    "layer_name_4": "gloves\\textiles\\fabric02.vmat",
    "g_fDetailCloth1": 0.0,
    "g_fDetailCloth4": 0.0,
}

TEXTILES = {
    "gloves/textiles/fabric01.vmat": {"g_fDetailCloth1": 1.0, "g_fDamageCloth1": 1.0},
    "gloves/textiles/fabric02.vmat": {"g_fDetailCloth1": 1.0, "g_fDamageCloth1": 1.0},
    "gloves/textiles/rubber05.vmat": {},
    "gloves/textiles/rubber01.vmat": {},
}


def test_layer_materials_are_read_from_the_paint_material():
    assert gloves.layer_materials(VICE) == {
        1: "gloves/textiles/fabric01.vmat",
        2: "gloves/textiles/rubber05.vmat",
        3: "gloves/textiles/rubber01.vmat",
        4: "gloves/textiles/fabric02.vmat",
    }


def test_fabric_layers_supply_the_cloth_the_paint_leaves_at_zero():
    merged = gloves.apply_layer_materials(VICE, TEXTILES)
    assert merged["g_fDetailCloth1"] == 1.0
    assert merged["g_fDetailCloth4"] == 1.0
    assert "g_fDetailCloth2" not in merged
    explicit = gloves.apply_layer_materials({**VICE, "g_fDetailCloth1": 0.25}, TEXTILES)
    assert explicit["g_fDetailCloth1"] == 0.25


def test_glove_sheen_spec_uses_the_real_scale_and_anisotropy():
    merged = gloves.apply_layer_materials(VICE, TEXTILES)
    sheen = gloves.shader_sheen(merged)
    assert sheen.enabled is True and sheen.cloth_mode is True
    assert sheen.sheen_scale == 2.0
    assert sheen.weight == 1.0
    assert sheen.coat == pytest.approx(0.06)
    assert sheen.coat_roughness == pytest.approx(0.42)

    jaguar = gloves.shader_sheen(
        {
            "F_CLOTH_SHADING": 1,
            "F_ANISOTROPIC_GLOSS": 1,
            "g_flSheenScale": 0.292,
            "g_fDetailAnisotropyScalar2": -0.26,
        }
    )
    assert jaguar.anisotropy > 0.6
    assert jaguar.weight == pytest.approx(0.146)
    assert jaguar.coat == 0.0

    leather = gloves.shader_sheen({"F_CLOTH_SHADING": 1, "g_flSheenScale": 0.667})
    assert leather.enabled is True and leather.anisotropy == 0.0
    assert gloves.shader_sheen({"F_CLOTH_SHADING": 0, "g_flSheenScale": 2.0}).enabled is False
