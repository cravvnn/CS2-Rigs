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
