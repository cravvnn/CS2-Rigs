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


def test_shift_character_hue_grey_identity_periodicity_and_doppler():
    import math

    # Pure greys, black, and white remain bit-exact at any angle.
    for grey in ((0.0, 0.0, 0.0), (0.25, 0.25, 0.25), (1.0, 1.0, 1.0)):
        assert shaders.shift_character_hue(grey, -0.35) == pytest.approx(grey, abs=1e-6)
        assert shaders.shift_character_hue(grey, 1.2) == pytest.approx(grey, abs=1e-6)

    # Saturated colors (colorRange == 1) have exact 0-radian identity and 2*pi periodicity.
    saturated = (0.0, 0.8, 0.35)
    assert shaders.shift_character_hue(saturated, 0.0) == pytest.approx(saturated, abs=1e-6)
    assert shaders.shift_character_hue(saturated, 2.0 * math.pi) == pytest.approx(saturated, abs=1e-6)
    shifted = shaders.shift_character_hue(saturated, -0.35)
    assert shaders.shift_character_hue(saturated, -0.35 + 2.0 * math.pi) == pytest.approx(shifted, abs=1e-6)
    # Gamma Doppler (-0.35 rad) rotates emerald green smoothly without washing out;
    # +0.35 rad rotates in the opposite direction (green -> cyan).
    assert shifted != pytest.approx(saturated, abs=1e-3)
    assert shifted[1] > 0.5 and shifted[0] > saturated[0]
    shifted_pos = shaders.shift_character_hue(saturated, 0.35)
    assert shifted_pos[2] > saturated[2]

    # Regime selection: Printstream and high-scale anodized finishes (e.g. MP9 Midnight Lily)
    # stay on smooth iridescence while low-scale finishes use VRF ShiftCharacterHue.
    printstream = shaders.pearlescent(PRINTSTREAM)
    assert printstream.raw_scale == 20.0
    assert printstream.use_hue_shift is False

    midnight_lily = shaders.pearlescent({"F_PAINT_STYLE": 4, "g_flPearlescentScale": 12.0})
    assert midnight_lily.raw_scale == 12.0
    assert midnight_lily.metallic_only is True
    assert midnight_lily.use_hue_shift is False

    gamma = shaders.pearlescent({"F_PAINT_STYLE": 4, "g_flPearlescentScale": -0.35})
    assert gamma.raw_scale == -0.35
    assert gamma.use_hue_shift is True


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
    # The VFX evaluates Expression(SrgbGammaToLinear(this)) on the material tint.
    assert spec["color_tint"] == pytest.approx(st.linear_color((1.0, 0.078431, 0.576471)))
    assert spec["sfx_color_boost"] == 1.0
    # The VFX evaluates Expression(1 - this) on g_flTintSaturateSticker0 (vmat 0.0 -> 1.0).
    assert spec["tint_saturate"] == pytest.approx(1.0)
    assert st.sticker_finish_kind(spec) == "Glitter"
    assert st.GLITTER_TILE_SCALE == 2.5
    assert st.GLITTER_METALLIC == 0.5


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
    wild = st.sticker_material_spec(
        {**GLITTER, "g_flGlitterScaleSticker0": 100.0, "g_flSfxColorBoostSticker0": 1000.0, "g_flColorBoostSticker0": 1000.0},
        "x/glitter",
    )
    assert wild["glitter_scale"] == st.GLITTER_SCALE_MAX == 2.0
    assert wild["sfx_color_boost"] == st.SFX_BOOST_MAX == 64.0
    assert wild["color_boost"] == st.COLOR_BOOST_MAX == 64.0
    tiny = st.sticker_material_spec({**GLITTER, "g_flGlitterScaleSticker0": -2.0, "g_flSfxColorBoostSticker0": -1.0, "g_flColorBoostSticker0": -5.0}, "x/glitter")
    assert tiny["glitter_scale"] == st.GLITTER_SCALE_MIN
    assert tiny["sfx_color_boost"] == st.SFX_BOOST_MIN
    assert tiny["color_boost"] == st.COLOR_BOOST_MIN


# Values below are the real compiled parameters from CS2 1.42.0.2 pak01_dir.vpk.
DONK_GLITTER = {
    "g_tSticker0": "stickers/sha2024/sig_donk_holo_color_tga_9383f56a.vtex",
    "g_tNormalRoughnessSticker0": "stickers/sha2024/sig_donk_normal_tga_b752659.vtex",
    "g_tSfxMaskSticker0": "stickers/sha2024/sig_donk_glitter_mask_tga_69a8ef31.vtex",
    "g_tHoloSpectrumSticker0": "materials/default/stickers/default_holospectrum_tga_e12c79bd.vtex",
    "g_tGlitterNormalSticker0": "materials/stickers/glitter_pattern/glitter_magnolia_normal_tga_9bddb246.vtex",
    "g_bAutomaticPBRColorFittingSticker0": 1,
    "g_bGlitterSticker0": 1,
    "g_bHolographicSticker0": 0,
    "g_bMetallicSticker0": 0,
    "g_bPaperBackingSticker0": 0,
    "g_flColorBoostSticker0": 1.0,
    "g_flSfxColorBoostSticker0": 1.0,
    "g_flTintSaturateSticker0": 1.0,
    "g_fWearScratchesSticker0": 0.858,
    "g_vColorTintSticker0": [1.0, 1.0, 1.0, 0.0],
    "g_vWearBiasSticker0": [2.04, -1.805, 0.0, 0.0],
}

LIQ_COLOGNE_HOLO = {
    "g_tSticker0": "stickers/cologne2016/liq_psd_6b9e1dc7.vtex",
    "g_tNormalRoughnessSticker0": "materials/default/default_normal_tga_4c6e7391.vtex",
    "g_tSfxMaskSticker0": "stickers/cologne2016/liq_holomask_psd_1db7d74e.vtex",
    "g_tHoloSpectrumSticker0": "stickers/cologne2016/spectrum_blue_psd_aa4cbfe5.vtex",
    "g_bAutomaticPBRColorFittingSticker0": 1,
    "g_bClampSpectrumVSticker0": 1,
    "g_bGlitterSticker0": 0,
    "g_bHolographicSticker0": 1,
    "g_bLegacyTintMultiplySticker0": 0,
    "g_bMetallicSticker0": 0,
    "g_bPaperBackingSticker0": 1,
    "g_flColorBoostSticker0": 1.0,
    "g_flGlitterScaleSticker0": 1.0,
    "g_flSfxColorBoostSticker0": 1.0,
    "g_flTintSaturateSticker0": 1.0,
    "g_fWearScratchesSticker0": 0.75,
    "g_vColorTintSticker0": [1.0, 1.0, 1.0, 0.0],
    "g_vWearBiasSticker0": [2.0, -1.2, 0.0, 0.0],
}

CROWN_FOIL = {
    **LIQ_COLOGNE_HOLO,
    "g_tSticker0": "stickers/stickers2/crown_psd_ae84ef7d.vtex",
    "g_tNormalRoughnessSticker0": "stickers/stickers2/crown_normal_psd_34f03bda.vtex",
    "g_tSfxMaskSticker0": "materials/default/stickers/default_holomask_tga_ce4f22fe.vtex",
    "g_bHolographicSticker0": 0,
    "g_bMetallicSticker0": 1,
    "g_bPaperBackingSticker0": 0,
    "g_flColorBoostSticker0": 2.0,
    "g_flSfxColorBoostSticker0": 2.0,
    "g_flTintSaturateSticker0": 0.992,
    "g_fWearScratchesSticker0": 1.0,
    "g_vColorTintSticker0": [1.0, 1.0, 1.0, 1.0],
    "g_vWearBiasSticker0": [2.02, 1.0, 0.0, 0.0],
}

DONK_GOLD = {
    **LIQ_COLOGNE_HOLO,
    "g_tSticker0": "stickers/sha2024/sig_donk_gold_color_tga_24eddd2e.vtex",
    "g_tSfxMaskSticker0": "materials/default/stickers/default_holomask_tga_ce4f22fe.vtex",
    "g_bHolographicSticker0": 0,
    "g_bMetallicSticker0": 1,
    "g_bPaperBackingSticker0": 0,
    "g_fWearScratchesSticker0": 0.858,
    "g_vColorTintSticker0": [1.0, 0.984314, 0.886275, 0.0],
    "g_vWearBiasSticker0": [2.04, -1.805, 0.0, 0.0],
}

GOOGLY_EYE = {
    **LIQ_COLOGNE_HOLO,
    "g_tSticker0": "items/assets/stickers/community/sticker_craft/lenticular_googly_eye_albedo_texture_tga_fd87a67a.vtex",
    "g_tSfxMaskSticker0": "items/assets/stickers/community/sticker_craft/lenticular_googly_eye_holo_mask_tga_2407e46.vtex",
    "g_tHoloSpectrumSticker0": "items/assets/stickers/community/sticker_craft/lenticular_googly_eye_holo_spectrum_tga_83801a2c.vtex",
    "g_bAutomaticPBRColorFittingSticker0": 0,
    "g_bClampSpectrumVSticker0": 0,
    "g_bPaperBackingSticker0": 0,
    "g_fWearScratchesSticker0": 0,
    "g_vWearBiasSticker0": [1.15, -4.0, 0.0, 0.0],
}


def test_real_donk_glitter_vmat_spec_matches_the_game_shader_inputs():
    spec = st.sticker_material_spec(DONK_GLITTER, "sha2024/sig_donk_glitter", "donk (Glitter) | Shanghai 2024")
    assert spec["is_glitter"] is True and spec["is_holo"] is False and spec["is_metallic"] is False
    assert spec["automatic_pbr"] is True
    assert spec["glitter_normal"].endswith("glitter_magnolia_normal_tga_9bddb246.vtex")
    assert spec["sfx_mask"].endswith("sig_donk_glitter_mask_tga_69a8ef31.vtex")
    assert spec["glitter_scale"] == 1.0
    assert spec["color_tint"] == (1.0, 1.0, 1.0)
    assert spec["tint_saturate"] == pytest.approx(0.0)  # VFX 1 - 1.0
    assert spec["wear_bias"] == pytest.approx((2.04, -1.805))
    assert spec["wear_scratches"] == pytest.approx(0.858)


def test_real_holo_foil_gold_and_lenticular_vmats():
    holo = st.sticker_material_spec(LIQ_COLOGNE_HOLO, "cologne2016/liq_holo", "Team Liquid (Holo) | Cologne 2016")
    assert holo["is_holo"] is True and holo["is_lenticular"] is False
    assert holo["paper_backing"] is True and holo["clamp_spectrum_v"] is True
    assert holo["automatic_pbr"] is True and holo["is_metallic"] is False and holo["is_glitter"] is False
    assert holo["color_tint"] == (1.0, 1.0, 1.0)
    assert holo["wear_bias"] == pytest.approx((2.0, -1.2)) and holo["wear_scratches"] == pytest.approx(0.75)
    assert st.sticker_finish_kind(holo) == "Holo"

    columbus = st.sticker_material_spec(
        {**LIQ_COLOGNE_HOLO, "g_vColorTintSticker0": [0.564706, 0.564706, 0.564706, 0.0], "g_fWearScratchesSticker0": 0.45},
        "columbus2016/liq_holo",
        "Team Liquid (Holo) | MLG Columbus 2016",
    )
    # Material sRGB 0.564706 -> linear ~0.2789 (the VFX converts it; holos use it only via 1-metallic).
    assert columbus["color_tint"] == pytest.approx((0.278894, 0.278894, 0.278894), abs=1e-5)

    foil = st.sticker_material_spec(CROWN_FOIL, "stickers2/crown_foil", "Crown (Foil)")
    assert foil["is_metallic"] is True and foil["is_gold"] is False
    assert foil["color_boost"] == pytest.approx(2.0) and foil["sfx_color_boost"] == pytest.approx(2.0)
    assert foil["tint_saturate"] == pytest.approx(0.008)  # VFX 1 - 0.992
    assert foil["wear_bias"] == pytest.approx((2.02, 1.0)) and foil["wear_scratches"] == pytest.approx(1.0)
    assert st.sticker_finish_kind(foil) == "Foil"

    gold = st.sticker_material_spec(DONK_GOLD, "sha2024/sig_donk_gold", "donk (Gold) | Shanghai 2024")
    assert gold["is_metallic"] is True and gold["is_gold"] is True
    assert gold["color_tint"] == pytest.approx(st.linear_color((1.0, 0.984314, 0.886275)))
    assert gold["color_tint"][2] == pytest.approx(0.760525, abs=1e-4)
    assert st.sticker_finish_kind(gold) == "Gold"

    lent = st.sticker_material_spec(GOOGLY_EYE, "community/sticker_craft/lenticular_googly_eye", "Googly Eye (Lenticular)")
    assert lent["is_holo"] is True and lent["is_lenticular"] is True
    assert lent["automatic_pbr"] is False  # lenticular vmats disable Automatic PBR Color Fitting
    assert lent["clamp_spectrum_v"] is False and lent["paper_backing"] is False
    assert lent["wear_scratches"] == pytest.approx(0.0) and lent["wear_bias"] == pytest.approx((1.15, -4.0))
    assert st.sticker_finish_kind(lent) == "Lenticular"


def test_sticker_defaults_keep_paper_and_foil_paths_untouched():
    paper = st.sticker_material_spec({"g_tSticker0": "x.vtex"}, "community01/howling_dawn", "Howling Dawn")
    assert paper["sfx_mask"] == st.DEFAULT_HOLO_MASK
    assert paper["holo_spectrum"] == st.DEFAULT_HOLO_SPECTRUM
    assert paper["glitter_normal"] == st.DEFAULT_GLITTER_NORMAL
    assert paper["is_glitter"] is False and paper["is_holo"] is False
    assert paper["paper_backing"] is False and paper["clamp_spectrum_v"] is True
    assert paper["wear_bias"] == (1.0, 1.0)


def test_cs2_albedo_levels_and_srgb_tint_conversion():
    assert st.ALBEDO_LEVELS == pytest.approx((0.045, 0.736968, 0.85))
    assert st.DARK_METALLIC_ALBEDO_LEVELS == pytest.approx((0.1, 0.736968, 0.92))
    assert st.HOLO_ALBEDO_LEVELS == pytest.approx((0.05, 0.621491, 0.85))
    assert st.METALLIC_ALBEDO_LEVELS == pytest.approx((0.45, 0.736968, 0.92))
    assert st.srgb_to_linear(0.564706) == pytest.approx(0.278894, abs=1e-5)
    assert st.srgb_to_linear(1.0) == pytest.approx(1.0)
    assert st.srgb_to_linear(0.0) == 0.0
    assert st.linear_color((0.5, 0.5, 0.5)) == pytest.approx((st.srgb_to_linear(0.5),) * 3)


def test_pbr_color_fitting_lifts_blacks_caps_whites_and_keeps_hue():
    black = st.pbr_fit_color((0.0, 0.0, 0.0))
    assert black == pytest.approx((0.045, 0.045, 0.045))
    white = st.pbr_fit_color((1.0, 1.0, 1.0))
    assert white == pytest.approx((0.520193,) * 3, abs=1e-4)
    assert 0.05 < max(white) < 0.55
    paper = st.pbr_fit_color((0.5, 0.3, 0.1))
    assert paper[0] > paper[1] > paper[2] > 0.045
    assert max(paper) <= 0.85
    brighter = st.pbr_fit_color((0.8, 0.5, 0.2))
    assert sum(brighter) > sum(paper)


def test_pbr_color_fitting_tint_only_applies_through_metallic_factor():
    plain = st.pbr_fit_color((0.5, 0.5, 0.5), metallic=0.0, tint=(0.1, 0.1, 0.1))
    reference = st.pbr_fit_color((0.5, 0.5, 0.5), metallic=0.0, tint=(1.0, 1.0, 1.0))
    assert plain == pytest.approx(reference)
    tinted = st.pbr_fit_color((0.5, 0.5, 0.5), metallic=1.0, tint=(0.8, 0.3, 0.1))
    assert tinted[0] > tinted[1] > tinted[2]


def test_pbr_color_fitting_metallic_gold_and_foil_levels():
    tint = st.linear_color((1.0, 0.984314, 0.886275))
    raw = (0.24, 0.19, 0.15)
    gold = st.pbr_fit_color(raw, metallic=1.0, tint=tint)
    assert gold[0] > raw[0] and gold[1] > raw[1] and gold[2] > raw[2]
    assert gold[0] > gold[1] > gold[2]
    assert 0.1 <= min(gold) and max(gold) <= 0.92
    # Foil color boost (Crown has g_flColorBoostSticker0 = 2) lifts the metallic albedo.
    boosted = st.pbr_fit_color(raw, metallic=1.0, tint=(1.0, 1.0, 1.0), color_boost=2.0)
    plain = st.pbr_fit_color(raw, metallic=1.0, tint=(1.0, 1.0, 1.0), color_boost=1.0)
    assert sum(boosted) > sum(plain)


def test_pbr_color_fitting_non_automatic_and_legacy_paths():
    # Lenticular vmats disable Automatic PBR Color Fitting: dielectric albedo passes through.
    assert st.pbr_fit_color((0.2, 0.4, 0.9), metallic=0.0, automatic=False) == pytest.approx((0.2, 0.4, 0.9))
    # Non-automatic metallic applies saturation + tint (+ boost for legacy tint multiply).
    metallic = st.pbr_fit_color((0.2, 0.4, 0.9), metallic=1.0, tint=(1.0, 0.5, 0.25), tint_saturate=0.5, automatic=False)
    assert metallic[0] > metallic[1] > metallic[2]
    legacy = st.pbr_fit_color(
        (0.5, 0.5, 0.5), metallic=1.0, tint=(1.0, 1.0, 1.0), tint_saturate=0.0, color_boost=2.0, legacy=True, automatic=False
    )
    assert legacy == pytest.approx((1.0, 1.0, 1.0))


def test_holo_spectrum_fit():
    dark = st.holo_fit_color((0.0, 0.0, 0.0))
    assert dark == pytest.approx((0.05, 0.05, 0.05))
    bright = st.holo_fit_color((0.0, 0.4, 1.0))
    assert bright[2] > bright[1] > bright[0] >= 0.0
    assert max(bright) >= 0.05
    assert max(bright) <= 0.85
    boosted = st.holo_fit_color((0.0, 0.4, 1.0), sfx_boost=2.0)
    assert sum(boosted) > sum(bright)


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
