"""Unit tests for cs2_rigs.core.props (Blender-free)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core import props as pr
from core.converter import PackageEntry

# The real model paths in CS2 1.41.9.6, with the near-misses the listing also holds.
REAL_MODELS = [
    "weapons/models/c4/weapon_c4.vmdl_c",
    "weapons/models/c4/defuse_multimeter.vmdl_c",
    "weapons/models/grenade/decoy/weapon_decoy.vmdl_c",
    "weapons/models/grenade/flashbang/weapon_flashbang.vmdl_c",
    "weapons/models/grenade/hegrenade/weapon_hegrenade.vmdl_c",
    "weapons/models/grenade/incendiary/weapon_incendiarygrenade.vmdl_c",
    "weapons/models/grenade/molotov/weapon_molotov.vmdl_c",
    "weapons/models/grenade/molotov/weapon_molotov_broken_glass.vmdl_c",
    "weapons/models/grenade/smokegrenade/weapon_smokegrenade.vmdl_c",
    "weapons/models/defuser/defuser.vmdl_c",
    "weapons/models/taser/weapon_pist_taser.vmdl_c",
    "weapons/models/taser/weapon_pist_taser_mag.vmdl_c",
    "models/chicken/chicken.vmdl_c",
    "models/chicken/chicken_polish.vmdl_c",
    "models/chicken/chicken_silkie.vmdl_c",
    "models/chicken/chick.vmdl_c",
    "models/chicken/chicken_roasted.vmdl_c",
    "models/chicken/egg_pristine.vmdl_c",
    "models/props/cs_italy/dead_chicken.vmdl_c",
    "weapons/models/c4/materials/weapon_c4.vmat_c",
    "weapons/models/c4/materials/c4_digits_psd_f79d8a5b.vtex_c",
]
BELLS = [
    "weapons/models/ak47/weapon_rif_ak47.vmdl_c",
    "weapons/models/shared/stattrak/stattrak_module.vmdl_c",
]


def entries(paths=None):
    return [PackageEntry(path=path, size=1024) for path in (paths or REAL_MODELS + BELLS)]


def models(**paths):
    return {prop.key: prop.model for prop in pr.resolve_props(entries())}


def test_every_utility_the_panel_offers_is_specified():
    assert pr.PROP_KEYS == (
        "c4",
        "hegrenade",
        "flashbang",
        "smokegrenade",
        "molotov",
        "incendiarygrenade",
        "decoy",
        "defuser",
        "defuser_multimeter",
        "taser",
        "chicken",
        "chicken_polish",
        "chicken_silkie",
        "chick",
        "chicken_roasted",
        "chicken_egg",
    )


def test_the_real_package_paths_are_found():
    assert models() == {
        "c4": "weapons/models/c4/weapon_c4.vmdl_c",
        "hegrenade": "weapons/models/grenade/hegrenade/weapon_hegrenade.vmdl_c",
        "flashbang": "weapons/models/grenade/flashbang/weapon_flashbang.vmdl_c",
        "smokegrenade": "weapons/models/grenade/smokegrenade/weapon_smokegrenade.vmdl_c",
        "molotov": "weapons/models/grenade/molotov/weapon_molotov.vmdl_c",
        "incendiarygrenade": "weapons/models/grenade/incendiary/weapon_incendiarygrenade.vmdl_c",
        "decoy": "weapons/models/grenade/decoy/weapon_decoy.vmdl_c",
        "defuser": "weapons/models/defuser/defuser.vmdl_c",
        "defuser_multimeter": "weapons/models/c4/defuse_multimeter.vmdl_c",
        "taser": "weapons/models/taser/weapon_pist_taser.vmdl_c",
        "chicken": "models/chicken/chicken.vmdl_c",
        "chicken_polish": "models/chicken/chicken_polish.vmdl_c",
        "chicken_silkie": "models/chicken/chicken_silkie.vmdl_c",
        "chick": "models/chicken/chick.vmdl_c",
        "chicken_roasted": "models/chicken/chicken_roasted.vmdl_c",
        "chicken_egg": "models/chicken/egg_pristine.vmdl_c",
    }


def test_a_model_that_moved_folder_is_still_found():
    shifted = [path.replace("weapons/models/c4/", "weapons/models/explosives/c4_v2/") for path in REAL_MODELS]
    found = {prop.key: prop.model for prop in pr.resolve_props(entries(shifted))}
    assert found["c4"] == "weapons/models/explosives/c4_v2/weapon_c4.vmdl_c"
    assert found["defuser"] == "weapons/models/defuser/defuser.vmdl_c"


def test_a_prop_the_game_lacks_is_left_out():
    listing = [path for path in REAL_MODELS if "weapon_decoy" not in path]
    found = {prop.key for prop in pr.resolve_props(entries(listing))}
    assert "decoy" not in found
    assert "hegrenade" in found


def test_materials_are_never_taken_for_models():
    listing = ["weapons/models/grenade/hegrenade/materials/weapon_hegrenade.vmdl_c"]
    assert pr.resolve_props(entries(listing)) == []


def test_the_known_folder_wins_over_a_copy_elsewhere():
    listing = REAL_MODELS + [
        "models/props/workshop/weapon_hegrenade.vmdl_c",
        "weapons/models/grenade/hegrenade/weapon_hegrenade.vmdl_c",
    ]
    found = {prop.key: prop.model for prop in pr.resolve_props(entries(listing))}
    assert found["hegrenade"] == "weapons/models/grenade/hegrenade/weapon_hegrenade.vmdl_c"


def test_a_moved_model_is_picked_over_a_deeper_namesake():
    listing = [
        "models/props/random/deep/folder/weapon_flashbang.vmdl_c",
        "weapons/models/grenade/flashbang/weapon_flashbang.vmdl_c",
    ]
    found = {prop.key: prop.model for prop in pr.resolve_props(entries(listing))}
    assert found["flashbang"] == "weapons/models/grenade/flashbang/weapon_flashbang.vmdl_c"


def test_similar_names_are_not_confused():
    found = models()
    assert found["molotov"].endswith("/weapon_molotov.vmdl_c")
    assert not found["molotov"].endswith("broken_glass.vmdl_c")
    assert found["taser"].endswith("/weapon_pist_taser.vmdl_c")
    assert found["chicken"] == "models/chicken/chicken.vmdl_c"


def test_prop_metadata():
    prop = next(prop for prop in pr.resolve_props(entries()) if prop.key == "c4")
    assert prop.is_c4
    assert prop.stem == "weapon_c4"
    assert not next(p for p in pr.resolve_props(entries()) if p.key == "defuser").is_c4
    handheld = next(p for p in pr.resolve_props(entries()) if p.key == "defuser_multimeter")
    assert handheld.label == "Defuser (Handheld)"
    assert handheld.kind == pr.KIND_EQUIPMENT
    assert handheld.model == "weapons/models/c4/defuse_multimeter.vmdl_c"
    assert not handheld.is_c4


def test_the_c4_code_is_digits_only_and_never_blank():
    assert pr.format_c4_code("") == "7355608"
    assert pr.format_c4_code(None) == "7355608"
    assert pr.format_c4_code("7355608") == "7355608"
    assert pr.format_c4_code(" 12-34 ") == "1234"
    assert pr.format_c4_code("123456789") == "12345678"
    assert pr.format_c4_code("hello") == "7355608"
    assert pr.format_c4_code(7355608) == "7355608"


def test_the_led_bitmap_writes_seven_rows_with_a_gap_between_digits():
    rows = pr.c4_led_rows("7355608")
    assert len(rows) == 7
    assert all(len(row) == 41 for row in rows)
    assert set("".join(rows)) <= {"0", "1"}
    assert rows[0].startswith("11111")  # the top bar of the 7
    assert pr.c4_led_rows("") == pr.c4_led_rows(pr.DEFAULT_C4_CODE)
    single = pr.c4_led_rows("1")
    assert single == list(pr.DIGITS["1"])


def test_the_led_image_is_red_where_a_digit_is_and_dark_elsewhere():
    width, height = 100, 70
    pixels = pr.c4_led_pixels("1", width, height)
    assert len(pixels) == width * height * 4
    # The middle column of the 1's foot is lit; the top-left corner is not.
    assert pixels[(9 * width + 40) * 4:(9 * width + 40) * 4 + 4] == list(pr.C4_LED_COLOR)
    assert pixels[0:4] == list(pr.C4_LED_OFF)
    bright = sum(1 for index in range(0, len(pixels), 4) if pixels[index] > 0.9)
    assert bright > 100
    assert pr.c4_led_pixels("8", width, height) != pixels


def test_a_tiny_led_image_still_builds():
    pixels = pr.c4_led_pixels("7355608", 8, 8)
    assert len(pixels) == 8 * 8 * 4


def test_c4_led_pixels_array_matches_list_buffer():
    import numpy as np

    arr = pr.c4_led_pixels_array("7355608", 100, 70)
    lst = pr.c4_led_pixels("7355608", 100, 70)
    assert arr.dtype == np.float32
    assert arr.shape == (100 * 70 * 4,)
    assert np.array_equal(arr, np.asarray(lst, dtype=np.float32))


def test_prop_state_round_trips():
    prop = next(prop for prop in pr.resolve_props(entries()) if prop.key == "c4")
    state = pr.state_for(prop, "12-34")
    assert state.code == "1234"
    restored = pr.deserialize_state(pr.serialize_state(state))
    assert restored == pr.PropState(key="c4", label="C4 Explosive", model=prop.model, code="1234")


def test_a_blank_c4_code_is_stored_as_the_game_code():
    prop = next(prop for prop in pr.resolve_props(entries()) if prop.key == "c4")
    state = pr.state_for(prop)
    assert state.code == "7355608"
    assert json.loads(pr.serialize_state(state))["code"] == "7355608"


def test_other_props_carry_no_code():
    prop = next(prop for prop in pr.resolve_props(entries()) if prop.key == "hegrenade")
    assert pr.state_for(prop, "1234").code == ""
    assert pr.deserialize_state('{"key": "hegrenade", "label": "HE", "model": "x.vmdl_c", "code": "1234"}').code == ""


def test_broken_metadata_is_ignored():
    assert pr.deserialize_state("") is None
    assert pr.deserialize_state("not json") is None
    assert pr.deserialize_state("[]") is None
    assert pr.deserialize_state('{"key": "c4"}') is None


class FakeConverter:
    def __init__(self, listing):
        self.listing = listing
        self.calls = 0

    def list_package(self, package):
        self.calls += 1
        return self.listing


def test_the_prop_list_is_cached(tmp_path):
    converter = FakeConverter(entries())
    cache_file = tmp_path / "props.json"
    first = pr.load_or_build_props(converter, Path("pak01_dir.vpk"), cache_file)
    assert converter.calls == 1
    assert cache_file.is_file()
    second = pr.load_or_build_props(converter, Path("pak01_dir.vpk"), cache_file)
    assert converter.calls == 1
    assert first == second


def test_a_new_catalogue_version_rebuilds_the_cache(tmp_path):
    converter = FakeConverter(entries())
    cache_file = tmp_path / "props.json"
    pr.load_or_build_props(converter, Path("pak01_dir.vpk"), cache_file)
    cache_file.write_text(json.dumps({"version": 0, "props": []}), encoding="utf-8")
    rebuilt = pr.load_or_build_props(converter, Path("pak01_dir.vpk"), cache_file)
    assert converter.calls == 2
    assert rebuilt


def test_an_existing_listing_is_used_instead_of_running_the_converter(tmp_path):
    converter = FakeConverter([])
    listing = entries()
    props = pr.load_or_build_props(converter, Path("pak01_dir.vpk"), tmp_path / "props.json", listing)
    assert converter.calls == 0
    assert {prop.key for prop in props} >= {"c4", "chicken"}


def test_a_lazy_listing_is_only_read_when_the_cache_misses(tmp_path):
    calls = []

    def listing():
        calls.append(1)
        return entries()

    cache_file = tmp_path / "props.json"
    pr.load_or_build_props(FakeConverter([]), Path("x.vpk"), cache_file, listing)
    pr.load_or_build_props(FakeConverter([]), Path("x.vpk"), cache_file, listing)
    assert len(calls) == 1


def test_a_broken_cache_file_is_rebuilt(tmp_path):
    converter = FakeConverter(entries())
    cache_file = tmp_path / "props.json"
    cache_file.write_text("not json", encoding="utf-8")
    assert pr.load_or_build_props(converter, Path("x.vpk"), cache_file)
    assert converter.calls == 1


def test_unknown_specs_have_no_lookups():
    assert pr.spec_for("nope") is None
    assert pr.spec_for("c4").label == "C4 Explosive"


def test_detail_layer_maps_the_chicken_face_atlas():
    values = {
        "g_tDetail": "materials/models/chicken/chicken_catalan_face_detail_psd_e423e3ee.vtex_c",
        "g_vDetailTexCoordScale": (0.25, 0.25, 0.0, 0.0),
        "g_vDetailTexCoordOffset": (-0.375, -0.375, 0.0, 0.0),
        "g_vTexCoordCenter": (0.5, 0.5, 0.0, 0.0),
        "g_fDetailBlendFactor": 1.0,
    }
    layer = pr.detail_layer(values)
    assert layer is not None
    assert layer.texture == "materials/models/chicken/chicken_catalan_face_detail_psd_e423e3ee.vtex"
    assert layer.scale == pytest.approx((0.25, 0.25))
    # Source 2 is V-down; in Blender V-up the top-left atlas cell sits at (0, 0.75).
    assert layer.location == pytest.approx((0.0, 0.75))
    assert layer.blend == pytest.approx(1.0)


def test_detail_layer_moves_between_atlas_cells_with_the_offset():
    values = {
        "g_tDetail": "materials/models/chicken/chicken_catalan_face_detail_psd_e423e3ee.vtex",
        "g_vDetailTexCoordScale": (0.25, 0.25, 0.0, 0.0),
        "g_vDetailTexCoordOffset": (0.125, 0.125, 0.0, 0.0),
    }
    layer = pr.detail_layer(values)
    assert layer is not None
    assert layer.location == pytest.approx((0.5, 0.25))


def test_detail_layer_skips_missing_and_default_details():
    assert pr.detail_layer({}) is None
    assert pr.detail_layer({"g_tDetail": "materials/default/default_detail_tga_7a7467a1.vtex_c"}) is None


# --------------------------------------------------------------------------- #
# handheld defuser cable curves
# --------------------------------------------------------------------------- #
def test_defuser_cable_constants_match_the_real_model():
    assert pr.DEFUSER_KEY == "defuser_multimeter"
    assert pr.DEFUSER_C4_KEY == "c4"
    assert pr.DEFUSER_HAND_BONE == "hand_L"
    assert pr.DEFUSER_BODY_BONE == "multimeter"
    assert pr.DEFUSER_CABLE_SIDES == ("a", "b")
    assert pr.DEFUSER_CABLE_SEGMENTS == 10
    assert 0.15 <= pr.DEFAULT_CABLE_SAG <= 0.25
    assert pr.CABLE_SAG_MIN == 0.0 and pr.CABLE_SAG_MAX > pr.DEFAULT_CABLE_SAG


def test_cable_sag_is_clamped_and_bad_values_fall_back_to_the_default():
    assert pr.clamp_cable_sag(0.2) == pytest.approx(0.2)
    assert pr.clamp_cable_sag(0) == 0.0
    assert pr.clamp_cable_sag(-5) == pr.CABLE_SAG_MIN
    assert pr.clamp_cable_sag(99) == pr.CABLE_SAG_MAX
    assert pr.clamp_cable_sag("0.35") == pytest.approx(0.35)
    assert pr.clamp_cable_sag(None) == pr.DEFAULT_CABLE_SAG
    assert pr.clamp_cable_sag("nope") == pr.DEFAULT_CABLE_SAG
    assert pr.clamp_cable_sag(float("nan")) == pr.DEFAULT_CABLE_SAG
    assert pr.cable_sag(0.9) == pr.clamp_cable_sag(0.9)


def test_cable_control_points_run_from_port_to_target_through_the_sagging_middle():
    start = (0.0, 0.0, 1.0)
    end = (2.0, 0.0, 1.0)
    p0, middle, p2 = pr.cable_control_points(start, end, 0.2)
    assert p0 == start and p2 == end
    assert middle == pytest.approx((1.0, 0.0, 0.8))


def test_cable_control_points_are_straight_at_zero_sag_and_clamp_large_sag():
    start = (0.0, 0.0, 1.0)
    end = (1.0, 2.0, 0.5)
    p0, middle, p2 = pr.cable_control_points(start, end, 0.0)
    assert middle == pytest.approx((0.5, 1.0, 0.75))
    p0, middle, p2 = pr.cable_control_points(start, end, 5.0)
    assert middle[2] == pytest.approx(0.75 - pr.CABLE_SAG_MAX)


def test_cable_point_at_passes_through_start_middle_and_end():
    start = (0.0, 0.0, 1.0)
    end = (2.0, 0.0, 1.0)
    assert pr.cable_point_at(start, end, 0.0, 0.25) == pytest.approx(start)
    assert pr.cable_point_at(start, end, 1.0, 0.25) == pytest.approx(end)
    assert pr.cable_point_at(start, end, 0.5, 0.25) == pytest.approx((1.0, 0.0, 0.75))


def test_cable_point_at_zero_sag_is_a_straight_line():
    start = (0.0, 0.0, 1.0)
    end = (4.0, -2.0, 0.0)
    for t in (0.0, 0.25, 0.5, 0.75, 1.0):
        x = 4.0 * t
        y = -2.0 * t
        z = 1.0 - t
        assert pr.cable_point_at(start, end, t, 0.0) == pytest.approx((x, y, z))


def test_cable_sag_at_midpoint_matches_the_requested_sag():
    start = (0.0, 0.0, 0.6)
    end = (0.8, -0.5, 0.05)
    for sag in (0.0, 0.1, 0.2, 0.33):
        assert pr.cable_sag_at_midpoint(start, end, sag) == pytest.approx(sag)
        points = pr.cable_control_points(start, end, sag)
        assert pr.cable_point_at(start, end, 0.5, sag) == pytest.approx(points[1])


def test_the_quadratic_control_point_matches_the_dropped_middle():
    start = (0.0, 0.0, 0.6)
    end = (1.0, 0.0, 0.2)
    control = pr.cable_curve_control(start, end, 0.2)
    chord_mid = (0.5, 0.0, 0.4)
    # The curve is pulled down by twice the sag at the control point.
    assert control == pytest.approx((0.5, 0.0, 0.0))
    assert control[2] == pytest.approx(chord_mid[2] - 2.0 * 0.2)


def test_a_deeper_sag_lowers_the_middle_of_the_cable():
    start = (0.0, 0.0, 1.0)
    end = (1.0, 0.0, 1.0)
    low = pr.cable_point_at(start, end, 0.5, 0.1)[2]
    deeper = pr.cable_point_at(start, end, 0.5, 0.3)[2]
    assert deeper < low < 1.0


# --------------------------------------------------------------------------- #
# utility vs chicken grouping and CS2 chicken skin discovery
# --------------------------------------------------------------------------- #
SAMPLE_CHICKEN_MATS = [
    "materials/models/chicken/chick_yellow.vmat_c",
    "materials/models/chicken/chick_yellow_fur.vmat_c",
    "materials/models/chicken/chicken_roasted.vmat_c",
    "materials/models/chicken/chicken_roasted_silkie.vmat_c",
    "materials/models/chicken/chicken_catalan_black.vmat_c",
    "materials/models/chicken/chicken_catalan_red_yellow_gradient.vmat_c",
    "materials/models/chicken/chicken_catalana_blue_and_light_orange.vmat_c",
    "materials/models/chicken/chicken_polish_pink.vmat_c",
    "materials/models/chicken/chicken_polish_orange_with_black_stripes.vmat_c",
    "materials/models/chicken/chicken_silkie_leopard.vmat_c",
    "materials/models/chicken/chicken_silkie_tiger.vmat_c",
    "materials/models/chicken/chicken_silkie_leopard_color_psd_14ebdf5a.vtex_c",
]


def test_prop_specs_group_cleanly_into_utility_and_chickens():
    assert len(pr.utility_specs()) == 10
    assert len(pr.chicken_specs()) == 6
    assert all(pr.is_utility_prop(s) and not pr.is_chicken_prop(s) for s in pr.utility_specs())
    assert all(pr.is_chicken_prop(s) and not pr.is_utility_prop(s) for s in pr.chicken_specs())
    assert pr.prop_group(pr.KIND_C4) == pr.KIND_UTILITY
    assert pr.prop_group(pr.KIND_GRENADE) == pr.KIND_UTILITY
    assert pr.prop_group(pr.KIND_EQUIPMENT) == pr.KIND_UTILITY
    assert pr.prop_group(pr.KIND_CHICKEN) == pr.KIND_CHICKEN


def test_discover_chicken_skins_parses_all_breeds_and_skips_base_mats():
    skins = pr.discover_chicken_skins(entries(REAL_MODELS + SAMPLE_CHICKEN_MATS))
    by_key = {skin.key: skin for skin in skins}
    assert set(by_key) == {
        "chicken_catalan_black",
        "chicken_catalan_red_yellow_gradient",
        "chicken_catalana_blue_and_light_orange",
        "chicken_polish_pink",
        "chicken_polish_orange_with_black_stripes",
        "chicken_silkie_leopard",
        "chicken_silkie_tiger",
        "chicken_roasted_silkie",
    }
    assert by_key["chicken_silkie_leopard"].label == "Silkie · Leopard"
    assert by_key["chicken_silkie_leopard"].short_label == "Leopard"
    assert by_key["chicken_silkie_leopard"].breed_key == "chicken_silkie"
    assert by_key["chicken_polish_pink"].label == "Polish · Pink"
    assert by_key["chicken_polish_pink"].breed_key == "chicken_polish"
    assert by_key["chicken_catalan_red_yellow_gradient"].label == "Catalan · Red Yellow Gradient"
    assert by_key["chicken_catalan_red_yellow_gradient"].breed_key == "chicken"
    assert by_key["chicken_catalana_blue_and_light_orange"].label == "Catalan · Blue And Light Orange"
    assert by_key["chicken_catalana_blue_and_light_orange"].breed_key == "chicken"
    assert by_key["chicken_roasted_silkie"].label == "Roasted · Silkie"
    assert by_key["chicken_roasted_silkie"].breed_key == "chicken_roasted"

    assert len(pr.skins_for_breed(skins, "chicken")) == 3
    assert len(pr.skins_for_breed(skins, "chicken_polish")) == 2
    assert len(pr.skins_for_breed(skins, "chicken_silkie")) == 2
    assert pr.skin_by_key(skins, "chicken_silkie_leopard") == by_key["chicken_silkie_leopard"]
    assert (
        pr.skin_by_material(skins, "materials/models/chicken/chicken_polish_pink.vmat")
        == by_key["chicken_polish_pink"]
    )


def test_chicken_skins_cache_round_trips_alongside_props(tmp_path):
    assert pr.CATALOGUE_VERSION == 4
    converter = FakeConverter(entries(REAL_MODELS + SAMPLE_CHICKEN_MATS))
    cache_file = tmp_path / "props.json"
    skins1 = pr.load_or_build_chicken_skins(converter, Path("pak01_dir.vpk"), cache_file)
    assert converter.calls == 1
    assert len(skins1) == 8
    skins2 = pr.load_or_build_chicken_skins(converter, Path("pak01_dir.vpk"), cache_file)
    assert converter.calls == 1
    assert skins2 == skins1
    props1 = pr.load_or_build_props(converter, Path("pak01_dir.vpk"), cache_file)
    assert converter.calls == 1
    assert len(props1) == 16


# --------------------------------------------------------------------------- #
# weapon-aware defuse clip selection
# --------------------------------------------------------------------------- #
DEFUSE_CLIPS = [
    "animation/anims/world/shared/defuse/defuse_crouch_loop",
    "animation/anims/world/shared/defuse/defuse_crouch_loop_knife",
    "animation/anims/world/shared/defuse/defuse_crouch_loop_knife_talon",
    "animation/anims/world/shared/defuse/defuse_crouch_loop_pistol",
    "animation/anims/world/shared/defuse/defuse_crouch_loop_rifle",
    "animation/anims/world/shared/defuse/defuse_loop_knife",
    "animation/anims/world/shared/defuse/defuse_loop_knife_talon",
    "animation/anims/world/shared/defuse/defuse_loop_pistol",
    "animation/anims/world/shared/defuse/defuse_loop_rifle",
]


def test_choose_defuse_clip_matches_every_weapon_family_crouching():
    assert pr.choose_defuse_clip(DEFUSE_CLIPS).endswith("/defuse_crouch_loop")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "knife_talon", "knife").endswith("/defuse_crouch_loop_knife_talon")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "knife_butterfly", "knife").endswith("/defuse_crouch_loop_knife")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "knife_karambit", "").endswith("/defuse_crouch_loop_knife")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "usp_silencer", "pist").endswith("/defuse_crouch_loop_pistol")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "taser", "other").endswith("/defuse_crouch_loop_pistol")
    for key, kind in (("ak47", "rif"), ("mp9", "smg"), ("awp", "snip"), ("xm1014", "shot"), ("negev", "mach")):
        assert pr.choose_defuse_clip(DEFUSE_CLIPS, key, kind).endswith("/defuse_crouch_loop_rifle")


def test_choose_defuse_clip_standing_and_clean_fallbacks():
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "knife_talon", "knife", standing=True).endswith("/defuse_loop_knife_talon")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "knife_butterfly", "knife", standing=True).endswith("/defuse_loop_knife")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "usp_silencer", "pist", standing=True).endswith("/defuse_loop_pistol")
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "ak47", "rif", standing=True).endswith("/defuse_loop_rifle")
    # Standing empty hands has no clip in CS2 -> falls back cleanly to crouching empty-hands loop.
    assert pr.choose_defuse_clip(DEFUSE_CLIPS, "", "", standing=True).endswith("/defuse_crouch_loop")
    assert pr.choose_defuse_clip([]) == ""

