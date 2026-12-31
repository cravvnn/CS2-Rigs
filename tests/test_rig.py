"""Naming rules of the control rig, tested without Blender."""

from core import rigdata, targets


def test_control_names_are_the_71_controls():
    names = rigdata.control_names()
    assert len(names) == 71
    assert len(set(names)) == 71
    assert names == list(rigdata.CONTROLS)
    assert all(name.startswith(rigdata.CTL) for name in names)


def test_control_names_cover_the_whole_body():
    names = set(rigdata.control_names())
    for expected in (
        "CTL_root_motion",
        "CTL_pelvis",
        "CTL_spine_0",
        "CTL_spine_3",
        "CTL_neck_0",
        "CTL_head_0",
        "CTL_hand_ik_L",
        "CTL_foot_ik_R",
        "CTL_elbow_pole_L",
        "CTL_knee_pole_R",
        "CTL_ball_L",
        "CTL_finger_middle_meta_L",
        "CTL_finger_thumb_2_R",
        "CTL_eye_target",
    ):
        assert expected in names
    assert not [name for name in names if name.startswith(("MCH_", "IK_", "T_"))]


def test_limb_names_line_up_with_the_controls():
    arm = rigdata.limb_bones("arm", "L")
    assert arm["upper"] == "arm_upper_L"
    assert arm["lower"] == "arm_lower_L"
    assert arm["end"] == "hand_L"
    assert arm["ctl"] == "CTL_hand_ik_L"
    assert arm["pole"] == "CTL_elbow_pole_L"
    assert arm["switch"] == "ik_arm_L"
    leg = rigdata.limb_bones("leg", "R")
    assert leg["end"] == "ankle_R"
    assert leg["ctl"] == "CTL_foot_ik_R"
    assert leg["ctl_toe"] == "CTL_ball_R"
    assert leg["switch"] == "ik_leg_R"
    controls = set(rigdata.control_names())
    for names in (arm, leg):
        assert names["ctl"] in controls and names["pole"] in controls


def test_follow_switches_use_bones_the_rig_has():
    assert rigdata.FOLLOWS["weapon_in_hand"][0] == "wpn"
    assert rigdata.FOLLOWS["weapon_in_hand"][1] == "hand_R"
    assert rigdata.FOLLOWS["hand_L_on_weapon"][0] == "CTL_hand_ik_L"
    assert rigdata.FOLLOWS["hand_L_on_weapon"][1] == "wpn"
    assert rigdata.FOLLOWS["eye_world_lock"][0] == "CTL_eye_target"
    assert rigdata.FOLLOWS["eye_world_lock"][1] == ""
    assert rigdata.FOLLOWS["eye_world_lock"][2] == "Eye Target Locked to World"
    for prop, (owner, target, label) in rigdata.FOLLOWS.items():
        assert owner and label
        if prop != rigdata.EYE_LOCK_PROP:
            assert target


def test_chains_reference_game_bones_only():
    for bone, child in rigdata.CHAIN_NEXT.items():
        assert not rigdata.is_rig_bone(bone) and not rigdata.is_rig_bone(child)
        assert bone != child


def test_twist_shares_match_the_shipped_rig():
    shares = {name: share for name, _source, share in rigdata.TWISTS}
    assert shares["arm_lower_{side}_TWIST"] == 0.5
    assert shares["arm_lower_{side}_TWIST1"] == 1.0
    assert shares["arm_upper_{side}_TWIST"] == -1.0
    assert shares["arm_upper_{side}_TWIST1"] == -0.5
    assert shares["leg_upper_{side}_TWIST"] == -1.0
    assert shares["leg_upper_{side}_TWIST1"] == -0.5
    for _name, source, _share in rigdata.TWISTS:
        assert source.format(side="L") in {
            "hand_L",
            "arm_upper_L",
            "leg_upper_L",
        }


def test_rig_bone_prefixes():
    for name in ("CTL_pelvis", "MCH_pelvis", "IK_arm_lower_L", "T_arm_lower_L_TWIST"):
        assert rigdata.is_rig_bone(name)
    for name in ("pelvis", "wpn", "ik_arm_L"):
        assert not rigdata.is_rig_bone(name)


def test_clip_property_matches_the_importer():
    assert rigdata.CLIP_PROP == targets.CLIP_KEY_PROP


def test_version_and_switch_constants():
    assert rigdata.RIG_VERSION == 6
    assert rigdata.RIG_VERSION_PROP == "cs2rig_rig_version"
    assert rigdata.EYE_OVERRIDE_PROP == "cs2rig_eye_override"
    assert rigdata.EYE_TARGET_DISTANCE == 0.50
    assert rigdata.SWITCHES == ("ik_arm_L", "ik_arm_R", "ik_leg_L", "ik_leg_R")
    assert "hand_L_on_weapon" in rigdata.FOLLOWS
    assert rigdata.EYE_LOCK_PROP == "eye_world_lock"
