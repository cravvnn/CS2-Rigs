"""Naming rules of the first-person control rig, tested without Blender."""

from core import fprigdata, rigdata


def test_control_names_are_the_52_controls():
    names = fprigdata.control_names()
    assert len(names) == 52, len(names)
    assert len(set(names)) == 52
    assert names == list(fprigdata.CONTROLS)
    assert all(name.startswith(rigdata.CTL) for name in names)
    assert not [name for name in names if rigdata.is_rig_bone(name[len(rigdata.CTL):])]


def test_control_names_cover_the_arms_fingers_and_weapon():
    names = set(fprigdata.control_names())
    for expected in (
        "CTL_root_motion",
        "CTL_armUpperShoulder_L",
        "CTL_arm_lower_L",
        "CTL_hand_L",
        "CTL_hand_ik_R",
        "CTL_elbow_pole_R",
        "CTL_finger_middle_meta_R",
        "CTL_finger_thumb_2_L",
        "CTL_wpn",
    ):
        assert expected in names
    assert len([name for name in names if name.startswith("CTL_finger_")]) == 38
    # This skeleton's upper arm is armUpperShoulder_*; arm_upper_* is the
    # sleeve's straighten helper, and both get their own control.
    assert "CTL_armUpperShoulder_L" in names
    assert "CTL_arm_upper_L" in names
    assert "CTL_clavicle_L" not in names


def test_every_driven_bone_has_one_control_and_one_mechanism():
    driven = fprigdata.driven_bones()
    assert len(driven) == 48, len(driven)
    assert len(set(driven)) == 48
    controls = set(fprigdata.control_names())
    mechanisms = set(fprigdata.mechanism_names())
    assert len(mechanisms) == 62, len(mechanisms)
    assert "MCH_root_motion" in mechanisms
    assert {"MCH_wpnHand_L", "MCH_wpnHand_R"} <= mechanisms
    ik_and_pole = {
        name for name in controls if name.endswith(("_ik_L", "_ik_R", "_pole_L", "_pole_R"))
    }
    assert {rigdata.CTL + bone for bone in driven} == controls - ik_and_pole
    assert all(rigdata.CTL + bone in controls for bone in driven)
    assert all(rigdata.MCH + bone in mechanisms for bone in driven)
    for name in mechanisms:
        assert rigdata.is_rig_bone(name) and not name.startswith(rigdata.CTL)


def test_mechanisms_include_the_sleeve_and_the_ik_chain():
    mechanisms = set(fprigdata.mechanism_names())
    for side in fprigdata.SIDES:
        for expected in (
            f"IK_armUpperShoulder_{side}",
            f"IK_arm_lower_{side}",
            f"MCH_armUpperShoulder_{side}_IK",
            f"MCH_arm_lower_{side}_IK",
            f"MCH_hand_{side}_IK",
            f"MCH_arm_upper_{side}",
            f"MCH_armUpperStraighten_0_{side}",
        ):
            assert expected in mechanisms
    assert "MCH_wpn" in mechanisms


def test_fingers_nest_from_the_knuckle():
    for side in fprigdata.SIDES:
        chains = fprigdata.finger_chains(side)
        assert [len(chain) for chain in chains] == [4, 4, 4, 4, 3]
        assert chains[0] == [
            f"finger_middle_meta_{side}",
            f"finger_middle_0_{side}",
            f"finger_middle_1_{side}",
            f"finger_middle_2_{side}",
        ]
        assert chains[-1][0] == f"finger_thumb_0_{side}"
        assert len(fprigdata.finger_bones(side)) == 19
    assert fprigdata.finger_of("finger_middle_1_L") == ("middle", "L")
    assert fprigdata.finger_of("finger_thumb_2_R") == ("thumb", "R")
    assert fprigdata.finger_of("hand_L") == ("", "")
    assert fprigdata.finger_of("finger_middle_1_X") == ("", "")
    assert fprigdata.finger_of("finger_weird_1_L") == ("", "")


def test_classification_matches_the_real_viewmodel_skeleton():
    assert fprigdata.classify("root_motion") == "root"
    assert fprigdata.classify("wpn") == "weapon"
    assert fprigdata.classify("wpnHand_L") == "weapon"
    assert fprigdata.classify("armUpperShoulder_L") == "arm"
    assert fprigdata.classify("arm_lower_R") == "arm"
    assert fprigdata.classify("hand_L") == "arm"
    assert fprigdata.classify("finger_index_meta_L") == "finger"
    assert fprigdata.classify("arm_upper_L") == "sleeve"
    assert fprigdata.classify("clavicle_L") == ""
    assert fprigdata.classify("armUpperStraighten_0_L") == ""
    assert fprigdata.classify("pelvis") == ""
    assert fprigdata.is_arm_bone("armUpperShoulder_R")
    assert fprigdata.is_sleeve_bone("arm_upper_R")
    assert not fprigdata.is_sleeve_bone("armUpperShoulder_R")
    assert fprigdata.hand_of("finger_ring_2_R") == "R"
    assert fprigdata.hand_of("arm_lower_L") == "L"
    assert fprigdata.hand_of("clavicle_L") == ""


def test_switches_use_the_armature_properties_the_panel_draws():
    assert fprigdata.SWITCHES == ("ik_arm_L", "ik_arm_R")
    assert fprigdata.switch_prop("L") == rigdata.switch_prop("arm", "L")
    assert fprigdata.switch_prop("R") == "ik_arm_R"
    limb = fprigdata.limb_bones("L")
    assert limb["upper"] == "armUpperShoulder_L"
    assert limb["lower"] == "arm_lower_L"
    assert limb["end"] == "hand_L"
    assert limb["ctl"] == "CTL_hand_ik_L"
    assert limb["pole"] == "CTL_elbow_pole_L"
    assert limb["switch"] == "ik_arm_L"
    assert limb["ctl_upper"] == "CTL_armUpperShoulder_L"
    assert limb["mch_sleeve"] == "MCH_arm_upper_L"


def test_follow_switches_use_bones_the_rig_has():
    weapon = fprigdata.FOLLOWS["weapon_in_hand"]
    assert weapon[0] == "wpn"
    assert weapon[1] == "hand_R"
    assert weapon[2] == "Weapon Follows Right Hand"
    left = fprigdata.FOLLOWS["hand_L_on_weapon"]
    assert left[0] == "CTL_hand_ik_L"
    assert left[1] == "wpnHand_L"  # the weapon's own left mount point
    assert left[2] == "Left Hand Follows Weapon"


def test_rigged_limbs_reads_the_bones_that_were_built():
    assert fprigdata.rigged_limbs(["CTL_hand_ik_L", "CTL_hand_ik_R"]) == [("arm", "L"), ("arm", "R")]
    assert fprigdata.rigged_limbs(["CTL_hand_ik_R"]) == [("arm", "R")]
    assert fprigdata.rigged_limbs([]) == []
    assert fprigdata.rigged_limbs(["CTL_foot_ik_L"]) == []


def test_version_property_is_separate_from_the_full_body_rig():
    assert fprigdata.FP_RIG_VERSION_PROP != rigdata.RIG_VERSION_PROP
    assert fprigdata.FP_RIG_VERSION == 1
    assert fprigdata.FP_RIG_VERSION_PROP not in {rigdata.RIG_VERSION_PROP, rigdata.PROP_CLIP}
    assert fprigdata.PROP_CLIP == rigdata.PROP_CLIP
    assert fprigdata.PARENT_CONSTRAINT == rigdata.PARENT_CONSTRAINT


def test_arm_chain_and_sleeve_driver_names():
    for side in fprigdata.SIDES:
        assert fprigdata.arm_chain(side) == [
            fprigdata.UPPER[side],
            fprigdata.FOREARM[side],
            fprigdata.HAND[side],
        ]
        assert fprigdata.MCH_SLEEVE[side] == rigdata.MCH + fprigdata.SLEEVE[side]
        assert fprigdata.weapon_hand_bone(side) == f"wpnHand_{side}"
    assert fprigdata.arm_chain("L")[0] == "armUpperShoulder_L"
    assert fprigdata.POLE_DISTANCE > 0.0


def test_unknown_sides_are_rejected():
    for call in (
        fprigdata.arm_chain,
        fprigdata.finger_chains,
        fprigdata.switch_prop,
        fprigdata.upper_bone,
    ):
        try:
            call("X")
        except ValueError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"{call.__name__} accepted a bad side")
