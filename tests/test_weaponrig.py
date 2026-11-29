"""Unit tests for cs2_rigs.core.weaponrig (Blender-free)."""

from __future__ import annotations

from core import weaponrig as wr

# The bone inventories the game really ships, read from the installed package.
AK47 = ["weapon", "weapon_offset", "bolt", "clip", "cliprelease", "trigger", "ag1_hand_r"]
AK47_PARENTS = {
    "weapon": None,
    "weapon_offset": "weapon",
    "bolt": "weapon_offset",
    "clip": "weapon_offset",
    "cliprelease": "weapon_offset",
    "trigger": "weapon_offset",
    "ag1_hand_r": "weapon_offset",
}
M4A1_SILENCER = ["weapon", "weapon_offset", "bolt", "clip", "silencer", "trigger", "ag1_hand_r"]
DEAGLE = ["weapon", "weapon_offset", "slide", "clip", "hammer", "trigger", "ag1_hand_r"]
AWP = ["weapon", "weapon_offset", "clip", "rail", "bolt_action", "trigger", "ag1_hand_r"]
AWP_PARENTS = {
    "weapon": None,
    "weapon_offset": "weapon",
    "clip": "weapon_offset",
    "rail": "weapon_offset",
    "bolt_action": "rail",
    "trigger": "weapon_offset",
    "ag1_hand_r": "weapon_offset",
}
ELITE = [
    "weapon",
    "weapon_hand_l",
    "weapon_l",
    "slide_l",
    "hammer_l",
    "magazine_l",
    "trigger_l",
    "ag1_hand_l",
    "weapon_hand_r",
    "weapon_r",
    "slide_r",
    "hammer_r",
    "magazine_r",
    "trigger_r",
    "ag1_hand_r",
    "elite_holster",
]
BUTTERFLY = ["weapon", "weapon_offset", "front", "blade", "rear", "lock", "ag1_hand_r"]
BUTTERFLY_PARENTS = {
    "weapon": None,
    "weapon_offset": "weapon",
    "front": "weapon_offset",
    "blade": "front",
    "rear": "blade",
    "lock": "rear",
    "ag1_hand_r": "weapon_offset",
}
KARAMBIT = ["weapon", "weapon_offset", "ag1_hand_r"]
REVOLVER = [
    "weapon",
    "weapon_offset",
    "crane",
    "cylbullet1",
    "cylbullet8",
    "cylinder",
    "ejector",
    "hammer",
    "loader_handle",
    "loader_holder",
    "release",
    "trigger",
    "ag1_hand_r",
]
M249 = [
    "weapon",
    "weapon_offset",
    "ammobox",
    "bullet16",
    "bullet_scaffold16",
    "chargehandle",
    "tophinge",
    "trigger",
    "ag1_hand_r",
]
HEGRENADE = ["weapon", "weapon_offset", "handle", "pin", "ring", "ag1_hand_r"]
C4 = ["weapon", "weapon_offset", "detonator_switch", "switch_cover", "ag1_hand_r"]


def bones(parts):
    return [part.bone for part in parts]


def kinds(parts):
    return {part.bone: part.kind for part in parts}


def test_ak47_has_a_magazine_bolt_and_trigger():
    parts = wr.parts_from_bones(AK47, AK47_PARENTS)
    assert bones(parts) == ["bolt", "clip", "cliprelease", "trigger"]
    assert kinds(parts) == {
        "bolt": wr.KIND_BOLT,
        "clip": wr.KIND_MAGAZINE,
        "cliprelease": wr.KIND_OTHER,
        "trigger": wr.KIND_TRIGGER,
    }
    assert [part.label for part in parts] == ["Bolt", "Magazine", "Cliprelease", "Trigger"]


def test_anchors_and_grips_are_never_parts():
    for name in ("weapon", "weapon_offset", "ag1_hand_r", "ag1_hand_l", "weapon_hand_r", "weapon_hand_l", "weapon_l", "weapon_r", "root", "root_motion", "elite_holster", "wpn"):
        assert wr.is_static(name), name
        assert name not in bones(wr.parts_from_bones([name])), name


def test_a_suppressed_rifle_gets_a_suppressor():
    parts = wr.parts_from_bones(M4A1_SILENCER)
    assert wr.Part("silencer", wr.KIND_SILENCER, "Suppressor") in parts


def test_a_pistol_gets_a_slide_and_a_hammer():
    parts = wr.parts_from_bones(DEAGLE)
    assert kinds(parts)["slide"] == wr.KIND_BOLT
    assert kinds(parts)["hammer"] == wr.KIND_HAMMER
    assert kinds(parts)["clip"] == wr.KIND_MAGAZINE


def test_a_bolt_action_is_a_handle_not_a_bolt():
    parts = wr.parts_from_bones(AWP, AWP_PARENTS)
    assert kinds(parts)["bolt_action"] == wr.KIND_BOLT_HANDLE
    assert kinds(parts)["clip"] == wr.KIND_MAGAZINE
    assert kinds(parts)["rail"] == wr.KIND_OTHER


def test_dual_berettas_keep_each_side_apart():
    parts = wr.parts_from_bones(ELITE)
    assert bones(parts) == [
        "slide_l",
        "hammer_l",
        "magazine_l",
        "trigger_l",
        "slide_r",
        "hammer_r",
        "magazine_r",
        "trigger_r",
    ]
    assert [part.label for part in parts[:4]] == ["Slide L", "Hammer L", "Magazine L", "Trigger L"]
    assert [part.label for part in parts[4:]] == ["Slide R", "Hammer R", "Magazine R", "Trigger R"]


def test_a_butterfly_knife_lists_its_handles_before_the_blade():
    parts = wr.parts_from_bones(BUTTERFLY, BUTTERFLY_PARENTS)
    assert bones(parts) == ["front", "blade", "rear", "lock"]
    assert kinds(parts) == {
        "front": wr.KIND_BLADE,
        "blade": wr.KIND_BLADE,
        "rear": wr.KIND_BLADE,
        "lock": wr.KIND_BLADE,
    }


def test_a_karambit_blade_is_skinned_with_no_bone_to_pose():
    assert wr.parts_from_bones(KARAMBIT) == []
    assert wr.summary([]) == ""


def test_a_revolver_gets_a_cylinder_and_its_rounds():
    parts = wr.parts_from_bones(REVOLVER)
    assert kinds(parts)["cylinder"] == wr.KIND_CYLINDER
    assert kinds(parts)["cylbullet1"] == wr.KIND_CYLINDER
    assert "Cylinder Round 8" in [part.label for part in parts]
    assert kinds(parts)["hammer"] == wr.KIND_HAMMER
    assert kinds(parts)["crane"] == wr.KIND_BOLT
    assert kinds(parts)["release"] == wr.KIND_BOLT


def test_a_machine_gun_gets_its_ammo_box_and_belt():
    parts = wr.parts_from_bones(M249)
    assert kinds(parts)["ammobox"] == wr.KIND_DRUM
    assert kinds(parts)["chargehandle"] == wr.KIND_BOLT_HANDLE
    assert kinds(parts)["bullet16"] == wr.KIND_OTHER
    assert "Round 16" in [part.label for part in parts]
    assert "Belt Link 16" in [part.label for part in parts]


def test_grenade_handles_pins_and_rings_are_poseable():
    parts = wr.parts_from_bones(HEGRENADE)
    assert bones(parts) == ["handle", "pin", "ring"]
    assert all(part.kind == wr.KIND_HANDLE for part in parts)
    assert [part.label for part in parts] == ["Handle", "Pin", "Ring"]


def test_c4_switch_and_cover_are_parts():
    parts = wr.parts_from_bones(C4)
    assert [part.label for part in parts] == ["Detonator Switch", "Switch Cover"]


def test_control_names_follow_the_rig_convention():
    part = wr.Part("clip", wr.KIND_MAGAZINE, "Magazine")
    assert part.control == "CTL_clip"
    assert part.mechanism == "MCH_clip"
    assert part.kind_label == "Magazine"


def test_rig_bones_are_never_mistaken_for_game_bones():
    parts = wr.parts_from_bones(["weapon", "clip", "CTL_clip", "MCH_clip", "IK_bolt", "T_helper"])
    assert bones(parts) == ["clip"]


def test_side_and_numbered_labels():
    assert wr.split_side("slide_l") == ("slide", "L")
    assert wr.split_side("trigger_r") == ("trigger", "R")
    assert wr.split_side("lighter_lever") == ("lighter_lever", "")
    assert wr.split_side("trigger") == ("trigger", "")
    assert wr.part_label("cylbullet3") == "Cylinder Round 3"
    assert wr.part_label("bullet_scaffold02") == "Belt Link 02"
    assert wr.part_label("shelleject") == "Shell Ejector"
    assert wr.part_label("tophinge") == "Top Hinge"
    assert wr.part_label("strap3_hd") == "Strap 3 (HD)"


def test_without_parents_the_model_order_is_kept():
    assert bones(wr.parts_from_bones(BUTTERFLY)) == ["front", "blade", "rear", "lock"]


def test_a_part_that_points_at_itself_does_not_loop():
    parents = {"clip": "clip", "bolt": "clip", "weapon": None}
    assert bones(wr.parts_from_bones(["weapon", "clip", "bolt"], parents)) == ["clip", "bolt"]


def test_summary_counts_each_kind():
    parts = wr.parts_from_bones(AK47, AK47_PARENTS)
    assert wr.summary(parts) == "1 magazine · 1 bolt · 1 trigger · 1 part"
    assert wr.summary(wr.parts_from_bones(ELITE)) == "2 magazines · 2 bolts · 2 triggers · 2 hammers"


def test_every_kind_has_a_label():
    for kind in wr.KIND_ORDER:
        assert wr.KIND_LABELS[kind]
