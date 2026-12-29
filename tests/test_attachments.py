"""Unit tests for cs2_rigs.core.attachments (Blender-free)."""

from __future__ import annotations

import json

import pytest

from core import attachments as at
from core import glb as glb_mod


SAMPLE_ITEMS_GAME = {
    "items_game": {
        "keychain_definitions": {
            "1": {
                "name": "kc_missinglink_banana",
                "loc_name": "#keychain_kc_missinglink_banana",
                "item_rarity": "mythical",
                "image_inventory": "econ/keychains/missinglink/kc_missinglink_banana",
                "pedestal_display_model": "weapons/keychains/missinglink/vmdl/kc_missinglink_banana.vmdl",
                "icon_base": "kc_missinglink",
            },
            "2": {
                "name": "kc_missinglink_howl",
                "loc_name": "#keychain_kc_missinglink_howl",
                "item_rarity": "ancient",
                "pedestal_display_model": "weapons/keychains/missinglink/vmdl/kc_missinglink_howl.vmdl",
            },
            "3": {
                "name": "kc_missinglink_ancientcurse",
                "loc_name": "#keychain_kc_missinglink_ancientcurse",
                "item_rarity": "rare",
                "pedestal_display_model": "weapons/keychains/workshop_blanks/kc_missinglink_default.vmdl",
                "keychain_material": "weapons/keychains/missinglink_community_01/kc_missinglink_ancientcurse.vmat",
                "display_seed": "1",
            },
            "84": {
                "name": "kc_cologne2026",
                "loc_name": "#keychain_kc_cologne2026",
                "item_rarity": "rare",
                "pedestal_display_model": "weapons/keychains/cologne2026/kc_cologne2026.vmdl",
            },
            "85": {
                "name": "kc_cologne2026_ace",
                "base": "kc_cologne2026",
                "highlight_reel": "cologne2026_ace",
                "loc_name": "#HighlightReel_cologne2026_ace",
            },
        }
    }
}

SAMPLE_ENGLISH = {
    "keychain_kc_missinglink_banana": "That's Bananas",
    "keychain_kc_missinglink_howl": "Hot Howl",
    "keychain_kc_missinglink_ancientcurse": "Ancient Curse",
    "keychain_kc_cologne2026": "Cologne 2026 Charm",
    "highlightreel_cologne2026_ace": "Ace | Cologne 2026",
}

SAMPLE_MDAT = """
--- Data for block "MDAT" ---
{
\t_class = "CRenderMesh"
\tm_attachments = 
\t[
\t\t{
\t\t\tkey = "muzzle_flash"
\t\t\tvalue = 
\t\t\t{
\t\t\t\tm_name = "muzzle_flash"
\t\t\t\tm_influenceNames = 
\t\t\t\t[
\t\t\t\t\t"weapon_offset",
\t\t\t\t\t"",
\t\t\t\t\t"",
\t\t\t\t]
\t\t\t\tm_vInfluenceRotations = 
\t\t\t\t[
\t\t\t\t\t[ 0.0, 0.0, 0.0, 1.0 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0, 1.0 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0, 1.0 ],
\t\t\t\t]
\t\t\t\tm_vInfluenceOffsets = 
\t\t\t\t[
\t\t\t\t\t[ 22.671568, 0.210674, -0.649208 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0 ],
\t\t\t\t]
\t\t\t\tm_bIgnoreRotation = false
\t\t\t}
\t\t},
\t\t{
\t\t\tkey = "keychain"
\t\t\tvalue = 
\t\t\t{
\t\t\t\tm_name = "keychain"
\t\t\t\tm_influenceNames = 
\t\t\t\t[
\t\t\t\t\t"weapon_offset",
\t\t\t\t\t"",
\t\t\t\t\t"",
\t\t\t\t]
\t\t\t\tm_vInfluenceRotations = 
\t\t\t\t[
\t\t\t\t\t[ 0.0, 0.0, 0.0, 1.0 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0, 1.0 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0, 1.0 ],
\t\t\t\t]
\t\t\t\tm_vInfluenceOffsets = 
\t\t\t\t[
\t\t\t\t\t[ 5.598393, 0.925808, -0.742319 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0 ],
\t\t\t\t\t[ 0.0, 0.0, 0.0 ],
\t\t\t\t]
\t\t\t\tm_bIgnoreRotation = false
\t\t\t}
\t\t},
\t\t{
\t\t\tkey = "keychain_legacy"
\t\t\tvalue = 
\t\t\t{
\t\t\t\tm_name = "keychain_legacy"
\t\t\t\tm_influenceNames = [ "weapon_offset", "", "", ]
\t\t\t\tm_vInfluenceRotations = [ [ 0.0, 0.0, 0.0, 2.0 ], [ 0.0, 0.0, 0.0, 1.0 ] ]
\t\t\t\tm_vInfluenceOffsets = [ [ 5.676511, 1.009098, -0.816741 ], [ 0.0, 0.0, 0.0 ] ]
\t\t\t}
\t\t},
\t\t{
\t\t\tkey = "default"
\t\t\tvalue = { }
\t\t},
\t]
\tm_hitboxsets = [  ]
}
"""


def charms():
    return at.keychain_definitions(SAMPLE_ITEMS_GAME, SAMPLE_ENGLISH)


def test_keychain_definitions_reads_every_entry():
    found = charms()
    assert [charm.id for charm in found] == [85, 3, 84, 2, 1]
    assert [charm.name for charm in found] == [
        "kc_cologne2026_ace",
        "kc_missinglink_ancientcurse",
        "kc_cologne2026",
        "kc_missinglink_howl",
        "kc_missinglink_banana",
    ]
    assert len(found) == 5


def test_keychain_labels_use_english_and_fall_back_to_the_name():
    found = {charm.name: charm for charm in charms()}
    assert found["kc_missinglink_banana"].label == "That's Bananas"
    assert found["kc_missinglink_howl"].label == "Hot Howl"
    assert found["kc_missinglink_ancientcurse"].label == "Ancient Curse"


def test_highlight_reel_inherits_model_and_rarity_but_keeps_its_own_name():
    reel = next(charm for charm in charms() if charm.name == "kc_cologne2026_ace")
    assert reel.model == "weapons/keychains/cologne2026/kc_cologne2026.vmdl"
    assert reel.rarity == "rare"
    assert reel.collection == "Cologne 2026"
    assert reel.label == "Ace | Cologne 2026"
    assert reel.base == "kc_cologne2026"


def test_workshop_charm_keeps_its_material_override():
    charm = next(charm for charm in charms() if charm.name == "kc_missinglink_ancientcurse")
    assert charm.material.endswith("kc_missinglink_ancientcurse.vmat")
    assert charm.seed == 1
    assert charm.collection == "Workshop Charms"
    assert charm.vmdl_c.endswith("kc_missinglink_default.vmdl_c")


def test_collection_names_come_from_the_model_folder():
    found = {charm.name: charm for charm in charms()}
    assert found["kc_missinglink_banana"].collection == "Missing Link"


def test_search_charms_matches_terms_rarity_and_collection():
    found = charms()
    assert [charm.name for charm in at.search_charms(found, "banana")] == ["kc_missinglink_banana"]
    assert [charm.name for charm in at.search_charms(found, "cologne ace")] == ["kc_cologne2026_ace"]
    assert {charm.name for charm in at.search_charms(found, rarity="rare")} == {
        "kc_cologne2026",
        "kc_cologne2026_ace",
        "kc_missinglink_ancientcurse",
    }
    assert {charm.name for charm in at.search_charms(found, collection="missing link")} == {
        "kc_missinglink_banana",
        "kc_missinglink_howl",
    }
    assert at.search_charms(found, "", limit=2) == found[:2]


def test_parse_model_attachments_reads_names_bones_offsets_and_rotations():
    points = at.parse_model_attachments(SAMPLE_MDAT)
    assert set(points) == {"muzzle_flash", "keychain", "keychain_legacy"}
    keychain = points["keychain"]
    assert keychain.parent_bone == "weapon_offset"
    assert keychain.origin == pytest.approx((5.598393, 0.925808, -0.742319))
    assert keychain.origin_m == pytest.approx((0.1421991822, 0.0235155232, -0.0188549026))
    assert keychain.rotation == (0.0, 0.0, 0.0, 1.0)
    assert keychain.rotation_wxyz == (1.0, 0.0, 0.0, 0.0)
    assert keychain.ignore_rotation is False


def test_parse_model_attachments_normalises_quaternions_and_ignores_empty_entries():
    points = at.parse_model_attachments(SAMPLE_MDAT)
    assert points["keychain_legacy"].rotation == (0.0, 0.0, 0.0, 1.0)
    assert "default" not in points


def test_legacy_attachment_variant_is_used_for_the_old_body():
    points = at.parse_model_attachments(SAMPLE_MDAT)
    assert at.attachment("keychain", points, legacy=False).name == "keychain"
    assert at.attachment("keychain", points, legacy=True).name == "keychain_legacy"
    assert at.attachment("missing", points) is None


def test_attachment_round_trip_through_the_disk_cache(tmp_path):
    points = at.parse_model_attachments(SAMPLE_MDAT)
    model = "weapons/models/ak47/weapon_rif_ak47.vmdl_c"
    at.store_model_attachments(tmp_path, model, points)
    found = at.read_model_attachments(tmp_path, model)
    assert found == points
    assert at.read_model_attachments(tmp_path, "another/model.vmdl_c") is None


def test_store_model_attachments_writes_version_and_path(tmp_path):
    points = at.parse_model_attachments(SAMPLE_MDAT)
    model = "weapons/models/ak47/weapon_rif_ak47.vmdl_c"
    at.store_model_attachments(tmp_path, model, points)
    data = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert data["version"] == at.ATTACHMENT_CACHE_VERSION
    assert data["path"] == model
    assert len(data["points"]) == 3


def test_kills_are_clamped_and_formatted_as_six_led_cells():
    assert at.clamp_kills(-5) == 0
    assert at.clamp_kills(42) == 42
    assert at.clamp_kills(10_000_000) == at.MAX_KILLS
    assert at.format_kills(0) == "000000"
    assert at.format_kills(7) == "000007"
    assert at.format_kills(999999) == "999999"


def test_charm_state_round_trips_with_offset_and_scale():
    state = at.AttachedCharm(
        name="kc_missinglink_banana",
        label="That's Bananas",
        model="weapons/keychains/missinglink/vmdl/kc_missinglink_banana.vmdl",
        offset=(0.0, 1.5, -0.25),
        scale=1.2,
    )
    raw = at.serialize_charm(state)
    assert at.deserialize_charm(raw) == state
    assert at.deserialize_charm("") is None
    assert at.deserialize_charm("not json") is None


def test_charm_state_backwards_compatible_without_physics_fields():
    legacy_raw = json.dumps(
        {
            "name": "kc_missinglink_banana",
            "label": "That's Bananas",
            "model": "weapons/keychains/missinglink/vmdl/kc_missinglink_banana.vmdl",
            "slot": 0,
            "offset": [0.0, 0.0, 0.0],
            "scale": 1.0,
            "pattern": 123,
            "wrapped_sticker": 0,
        }
    )
    loaded = at.deserialize_charm(legacy_raw)
    assert loaded is not None
    assert loaded.physics is True
    assert loaded.damping == pytest.approx(0.35)
    disabled = at.AttachedCharm(
        name="kc_missinglink_banana",
        label="That's Bananas",
        model="weapons/keychains/missinglink/vmdl/kc_missinglink_banana.vmdl",
        physics=False,
        damping=0.6,
    )
    assert at.deserialize_charm(at.serialize_charm(disabled)) == disabled


def test_stattrak_and_nametag_state_round_trip():
    assert at.deserialize_stattrak(at.serialize_stattrak(at.AttachedStatTrak(kills=1234))).kills == 1234
    assert at.deserialize_stattrak(at.serialize_stattrak(at.AttachedStatTrak(kills=9999999))).kills == at.MAX_KILLS
    assert at.deserialize_name_tag(at.serialize_name_tag(at.AttachedNameTag(text="Have a nice day"))).text == "Have a nice day"
    assert len(at.deserialize_name_tag(at.serialize_name_tag(at.AttachedNameTag(text="x" * 200))).text) == 64


def test_holstered_state_round_trips_and_drops_unknown_slots():
    state = [at.HolsteredWeapon(key="awp", slot="primary"), at.HolsteredWeapon(key="deagle", slot="pistol")]
    assert at.deserialize_holstered(at.serialize_holstered(state)) == state
    assert at.deserialize_holstered('[{"key": "awp", "slot": "back"}]') == []
    assert at.deserialize_holstered("") == []


def test_node_world_matrix_finds_game_bone_names_whatever_the_exporter_capitalised():
    document = {
        "nodes": [
            {"name": "pelvis", "children": [1]},
            {"name": "leg_upper_R", "translation": [0.1, 0.2, 0.3]},
        ]
    }
    assert glb_mod.node_world_matrix(document, "leg_upper_r") == glb_mod.node_world_matrix(document, "leg_upper_R")
    with pytest.raises(KeyError):
        glb_mod.node_world_matrix(document, "missing")


def test_holster_slot_matches_the_weapon_kind():
    assert at.holster_slot_for_kind("rif") == "primary"
    assert at.holster_slot_for_kind("snip") == "primary"
    assert at.holster_slot_for_kind("pist") == "pistol"
    assert at.holster_slot_for_kind("knife") == "knife"


def test_is_sticker_slab_detects_charm_and_attached_state():
    slab = at.Charm(
        id=at.STICKER_SLAB_ID,
        name=at.STICKER_SLAB_NAME,
        label="Sticker Slab",
        model="weapons/keychains/sticker_display_case/kc_sticker_display_case.vmdl",
        rarity="common",
        collection="Sticker Display Case",
    )
    banana = at.Charm(
        id=5,
        name="kc_missinglink_banana",
        label="That's Bananas",
        model="weapons/keychains/missinglink/vmdl/kc_missinglink_banana.vmdl",
        rarity="common",
        collection="Missing Link",
    )
    assert at.is_sticker_slab(slab)
    assert not at.is_sticker_slab(banana)
    assert not at.is_sticker_slab(None)
    attached = at.AttachedCharm(
        name=at.STICKER_SLAB_NAME,
        label="Sticker Slab",
        model=slab.model,
        wrapped_sticker=3533,
    )
    assert at.is_sticker_slab(attached)
    assert at.deserialize_charm(at.serialize_charm(attached)) == attached


SAMPLE_BANANA_VMAT = """"Layer0"
{
\t"shader"\t"csgo_weapon.vfx"
\t"F_ENABLE_ADJUSTMENTS"\t"1"
\t"F_TINT_MASK"\t"1"
\t"DynamicParams"
\t{
\t\t"g_fBrightness"\t"v0 = pow(sin($KeychainSeed*3.14159),.5)*.5;\\nv1 = v0*($KeychainSeed<=.5)+.5*($KeychainSeed>.5);\\nv2 = .5+(.5-v0)*($KeychainSeed>.5);\\nreturn lerp(lerp(.5,2,v1),1.2,v2);"
\t\t"g_fContrast"\t"v0 = pow(sin($KeychainSeed*3.14159),.5)*.5;\\nv1 = v0*($KeychainSeed<=.5)+.5*($KeychainSeed>.5);\\nv2 = .5+(.5-v0)*($KeychainSeed>.5);\\nreturn lerp(lerp(1.3,1,v1),.85,v2);"
\t\t"g_fHueShift"\t"v0 = pow(sin($KeychainSeed*3.14159),.5)*.5;\\nv1 = v0*($KeychainSeed<=.5)+.5*($KeychainSeed>.5);\\nv2 = .5+(.5-v0)*($KeychainSeed>.5);\\nreturn lerp(lerp(-90,0,v1),50,v2);"
\t\t"g_fSaturation"\t"v0 = pow(sin($KeychainSeed*3.14159),.5)*.5;\\nv1 = v0*($KeychainSeed<=.5)+.5*($KeychainSeed>.5);\\nv2 = .5+(.5-v0)*($KeychainSeed>.5);\\nreturn lerp(lerp(.2,1.8,v1),1.15,v2);"
\t}
}
"""


def test_keychain_seed_and_pattern_clamping():
    assert at.clamp_pattern(-10) == 0
    assert at.clamp_pattern(50000) == 50000
    assert at.clamp_pattern(999999) == at.CHARM_PATTERN_MAX
    assert at.keychain_seed(0) == pytest.approx(0.0)
    assert at.keychain_seed(50000) == pytest.approx(0.5)
    assert at.keychain_seed(100000) == pytest.approx(1.0)
    assert at.keychain_seed(-100) == pytest.approx(0.0)
    assert at.keychain_seed(250000) == pytest.approx(1.0)


def test_dynamic_expressions_parses_vmat_block():
    exprs = at.dynamic_expressions(SAMPLE_BANANA_VMAT)
    assert set(exprs) == {"g_fBrightness", "g_fContrast", "g_fHueShift", "g_fSaturation"}
    assert "$KeychainSeed" in exprs["g_fHueShift"]
    assert at.dynamic_expressions("") == {}
    assert at.dynamic_expressions("Layer0 { shader \"csgo_character.vfx\" }") == {}


def test_evaluate_expression_handles_real_banana_charm_and_safety():
    exprs = at.dynamic_expressions(SAMPLE_BANANA_VMAT)
    # Seed 0 -> v0=0, v1=0, v2=0.5 -> hue lerp(-90, 50, 0.5) = -20
    assert at.evaluate_expression(exprs["g_fHueShift"], {"$KeychainSeed": 0.0}) == pytest.approx(-20.0)
    # Seed 0.5 -> v0=0.5, v1=0.5, v2=0.5 -> hue lerp(lerp(-90, 0, 0.5), 50, 0.5) = 2.5
    assert at.evaluate_expression(exprs["g_fHueShift"], {"$KeychainSeed": 0.5}) == pytest.approx(2.5, abs=1e-3)
    # Seed 1.0 -> v0~0, v1=0.5, v2~1.0 -> hue ~50
    assert at.evaluate_expression(exprs["g_fHueShift"], {"$KeychainSeed": 1.0}) == pytest.approx(50.0, abs=0.2)
    assert at.evaluate_expression("return lerp(0.9, 1.3, frac($KeychainSeed * 2.0));", {"$KeychainSeed": 0.75}) == pytest.approx(1.1)
    assert at.evaluate_expression("return float3(1.0, abs(-2.0), pow(2.0, 3.0));", {}) == pytest.approx((1.0, 2.0, 8.0))
    assert at.evaluate_expression("return 10.0 / 0.0;", {}) == pytest.approx(0.0)
    assert at.evaluate_expression("return $UnknownVar + 1.0;", {"$KeychainSeed": 0.5}) is None
    assert at.evaluate_expression("return __import__('os').system('echo nope');", {}) is None


def test_adjust_charm_color_identity_mask_and_hue_shift():
    import numpy as np

    rgb = np.array([[[0.8, 0.0, 0.0], [0.5, 0.5, 0.5]]], dtype=np.float32)
    full_mask = np.ones((1, 2), dtype=np.float32)
    zero_mask = np.zeros((1, 2), dtype=np.float32)

    same = at.adjust_charm_color(rgb, full_mask)
    assert np.allclose(same, rgb, atol=1e-5)

    shifted = at.adjust_charm_color(rgb, full_mask, hue=120.0)
    # Neutral gray stays neutral under hue rotation; saturated pixel rotates significantly.
    assert np.allclose(shifted[0, 1], rgb[0, 1], atol=1e-5)
    assert float(np.abs(shifted[0, 0] - rgb[0, 0]).max()) > 0.3

    masked_out = at.adjust_charm_color(rgb, zero_mask, brightness=1.5, saturation=0.0, hue=180.0)
    assert np.allclose(masked_out, rgb, atol=1e-6)


def test_resolve_charm_adjustments_respects_enable_flag_and_expressions():
    values_off = {"F_ENABLE_ADJUSTMENTS": 0}
    assert at.resolve_charm_adjustments(values_off, SAMPLE_BANANA_VMAT, 50000) is None

    values_on = {
        "F_ENABLE_ADJUSTMENTS": 1,
        "F_TINT_MASK": 1,
        "g_tTintMask": "weapons/keychains/missinglink/textures/tintmask.vtex",
    }
    adj = at.resolve_charm_adjustments(values_on, SAMPLE_BANANA_VMAT, 50000)
    assert adj is not None
    assert adj["hue"] == pytest.approx(2.5, abs=1e-3)
    assert adj["tint_mask"] == "weapons/keychains/missinglink/textures/tintmask.vtex"

    # When enabled but all adjustments are identity, returns None.
    assert at.resolve_charm_adjustments({"F_ENABLE_ADJUSTMENTS": 1}, "", 0) is None


def test_stattrak_cell_and_u_exact_digits():
    assert [at.stattrak_cell(0, pos) for pos in range(6)] == [0, 0, 0, 0, 0, 1]
    assert [at.stattrak_cell(7, pos) for pos in range(6)] == [0, 0, 0, 0, 0, 8]
    assert [at.stattrak_cell(1337, pos) for pos in range(6)] == [0, 0, 2, 4, 4, 8]
    assert [at.stattrak_cell(999999, pos) for pos in range(6)] == [10, 10, 10, 10, 10, 10]

    # Position 0 has base_u in [1.0, 2.0), position 5 has base_u in [6.0, 7.0).
    assert at.stattrak_u(1.01, 0) == pytest.approx(1.01)
    assert at.stattrak_u(6.01, 0) == pytest.approx(6.01 - 5 * at.STATTRAK_DIGIT_CELL + 1 * at.STATTRAK_DIGIT_CELL)
    assert at.stattrak_u(3.02, 1337) == pytest.approx(3.02 - 2 * at.STATTRAK_DIGIT_CELL + 2 * at.STATTRAK_DIGIT_CELL)
    assert at.stattrak_u(6.02, 1337) == pytest.approx(6.02 - 5 * at.STATTRAK_DIGIT_CELL + 8 * at.STATTRAK_DIGIT_CELL)
    assert at.stattrak_u(6.02, 999999) == pytest.approx(6.02 - 5 * at.STATTRAK_DIGIT_CELL + 10 * at.STATTRAK_DIGIT_CELL)


SAMPLE_KEYCHAIN_MARKUP = """
m_keyValueText = \"\"\"
{
\tKeychainMarkup =
\t[
\t\t{
\t\t\tLegacyModel = true
\t\t\tBoneName = "slide"
\t\t\tCorners =
\t\t\t[
\t\t\t\t7.326989, 0.48432732, 4.035818, 7.4970737,
\t\t\t\t0.48433304, 4.0434256, 7.3464537, 0.48432922,
\t\t\t\t3.936109, 7.4890094, 0.48433113, 3.9435308,
\t\t\t]
\t\t\tDefaultLocation = true
\t\t},
\t\t{
\t\t\tBoneName = "slide"
\t\t\tCorners =
\t\t\t[
\t\t\t\t2.0532405, 0.6293018, 4.0854654, 5.17173,
\t\t\t\t0.6291826, 4.1066933, 1.8671457, 0.62894964,
\t\t\t\t3.4395056, 5.139688, 0.6291821, 3.4421802,
\t\t\t]
\t\t},
\t\t{
\t\t\tBoneName = "slide"
\t\t\tCorners =
\t\t\t[
\t\t\t\t2.0105352, 0.34304595, 4.4051714, 1.9702561,
\t\t\t\t0.5536392, 4.1520815, 1.8722806, 0.34434414,
\t\t\t\t3.9299946, 1.877217, 0.5427489, 3.8432755,
\t\t\t]
\t\t},
\t\t{
\t\t\tBoneName = "slide"
\t\t\tCorners =
\t\t\t[
\t\t\t\t7.230113, 0.54995966, 4.100578, 7.3656163,
\t\t\t\t0.5499592, 4.102085, 7.229787, 0.5499587,
\t\t\t\t3.9829476, 7.3632, 0.5499592, 3.9847484,
\t\t\t]
\t\t\tDefaultLocation = true
\t\t},
\t]
}
\"\"\"
"""


def test_parse_keychain_markup_extracts_quads_normals_bones_and_flags():
    locs = at.parse_keychain_markup(SAMPLE_KEYCHAIN_MARKUP)
    assert len(locs) == 4
    assert locs[0].legacy is True and locs[0].default_location is True and locs[0].bone_name == "slide"
    assert locs[1].legacy is False and locs[1].default_location is False
    # Side locator normal points along +Y in Source 2 weapon space.
    assert locs[1].normal == pytest.approx((0.0, 1.0, 0.0), abs=1e-3)
    # Rear slide backplate locator normal points backward (-X) and slightly left/up.
    assert locs[2].normal[0] < -0.9 and locs[2].normal[1] > 0.1 and locs[2].normal[2] > 0.2
    assert locs[3].legacy is False and locs[3].default_location is True


def test_resolve_keychain_locator_picks_nearest_bounded_quad_and_respects_max_dist():
    locs = at.parse_keychain_markup(SAMPLE_KEYCHAIN_MARKUP)
    rear = at.resolve_keychain_locator(locs, (1.93, 0.45, 4.08), legacy=False)
    assert rear is not None and rear is locs[2]
    side = at.resolve_keychain_locator(locs, (3.5, 0.63, 3.75), legacy=False)
    assert side is not None and side is locs[1]
    default_hd = at.resolve_keychain_locator(locs, (7.30, 0.55, 4.04), legacy=False)
    assert default_hd is not None and default_hd is locs[3]
    default_leg = at.resolve_keychain_locator(locs, (7.41, 0.48, 3.99), legacy=True)
    assert default_leg is not None and default_leg is locs[0]
    # Point far away from all quads returns None.
    assert at.resolve_keychain_locator(locs, (50.0, 50.0, 50.0), max_dist=1.5) is None


def test_locator_mount_basis_and_point_conversion_match_default_and_rear_slide():
    # Round-trip Source 2 inches -> glTF metres -> Blender Z-up -> Source 2 inches.
    pt = (1.93, 0.45, 4.08)
    gx, gy, gz = at.game_charm_point(pt)
    # +90 deg around X maps (gx, gy, gz) -> (gx, -gz, gy)
    bx, by, bz = gx, -gz, gy
    assert at.blender_point_to_game_inches((bx, by, bz)) == pytest.approx(pt, abs=1e-6)

    # Default side locator N_game = (0, +1, 0) -> identity basis in Blender space.
    x_ax, y_ax, z_ax = at.locator_mount_basis((0.0, 1.0, 0.0))
    assert x_ax == pytest.approx((1.0, 0.0, 0.0), abs=1e-6)
    assert y_ax == pytest.approx((0.0, 1.0, 0.0), abs=1e-6)
    assert z_ax == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)

    # Rear slide backplate N_game = (-1, 0, 0) -> +X points backward (+Y_bl), +Z stays up (+Z_bl).
    rx, ry, rz = at.locator_mount_basis((-1.0, 0.0, 0.0))
    assert rx == pytest.approx((0.0, 1.0, 0.0), abs=1e-6)
    assert rz == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)
    assert ry == pytest.approx((-1.0, 0.0, 0.0), abs=1e-6)

    # Nearly vertical normal uses safe fallback and remains orthonormal right-handed.
    vx, vy, vz = at.locator_mount_basis((0.0, 0.0, 1.0))
    assert vx == pytest.approx((0.0, 0.0, 1.0), abs=1e-6)
    assert abs(at._vec3_dot(vx, vy)) < 1e-6
    assert abs(at._vec3_dot(vx, vz)) < 1e-6
    assert abs(at._vec3_dot(vy, vz)) < 1e-6


def test_keychain_locators_cache_round_trip(tmp_path):
    locs = at.parse_keychain_markup(SAMPLE_KEYCHAIN_MARKUP)
    model = "weapons/models/usp_silencer/weapon_pist_usp_silencer.vmdl_c"
    at.store_keychain_locators(tmp_path, model, locs)
    loaded = at.read_keychain_locators(tmp_path, model)
    assert loaded == locs
    assert at.read_keychain_locators(tmp_path, "other/model.vmdl_c") is None
