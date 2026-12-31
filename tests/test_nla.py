"""Unit tests for the Blender-free NLA chain maths and root-motion bone picking."""

import pytest

from core import nla


# --- Clip length -------------------------------------------------------------


def test_clip_frames_rounds_the_last_fractional_key():
    assert nla.clip_frames((0.0, 0.9989999532699585)) == 1
    assert nla.clip_frames((0.0, 21.998998641967773)) == 22
    assert nla.clip_frames((0.0, 72.9990005493164)) == 73
    assert nla.clip_frames((0.0, 0.0)) == 1
    assert nla.clip_frames((5.0, 5.0)) == 1
    assert nla.clip_frames((3.0, 13.0)) == 10


def test_clip_frames_never_returns_a_negative_length():
    assert nla.clip_frames((10.0, 2.0)) == 1


# --- Blend clamping ---------------------------------------------------------


def test_clamp_blend_never_fills_or_overruns_a_clip():
    assert nla.clamp_blend(4, 0) == 0
    assert nla.clamp_blend(4, 1) == 0
    assert nla.clamp_blend(4, 2) == 1
    assert nla.clamp_blend(4, 3) == 2
    assert nla.clamp_blend(4, 22) == 4
    assert nla.clamp_blend(0, 22) == 0
    assert nla.clamp_blend(-3, 22) == 0
    assert nla.clamp_blend(99, 8) == 7


@pytest.mark.parametrize("length", range(1, 9))
@pytest.mark.parametrize("blend", (0, 1, 4, 30))
def test_every_short_clip_keeps_a_positive_blendable_range(length, blend):
    placement = nla.place_strip(0, length, blend)
    assert placement.start == 0
    assert placement.end == length
    assert placement.end > placement.start
    assert 0 <= placement.blend_in < max(1, length)


# --- Strip placement ---------------------------------------------------------


def test_place_strip_starts_where_the_cursor_is():
    placement = nla.place_strip(0, 1, 4)
    assert (placement.start, placement.end, placement.blend_in) == (0, 1, 0)
    placement = nla.place_strip(1, 22, 4)
    assert (placement.start, placement.end, placement.blend_in) == (1, 23, 4)


def test_place_strip_with_overlap_pulls_the_start_back_inside_the_timeline():
    placement = nla.place_strip(3, 2, 4, overlap=True)
    assert (placement.start, placement.end, placement.blend_in) == (2, 4, 1)
    placement = nla.place_strip(0, 2, 4, overlap=True)
    assert (placement.start, placement.end, placement.blend_in) == (0, 2, 1)


def test_place_strip_clamps_a_negative_cursor():
    placement = nla.place_strip(-10, 5, 2, overlap=True)
    assert placement.start == 0
    assert placement.end == 5
    assert placement.blend_in == 2


def test_place_strip_overlap_matches_a_chain_on_two_tracks():
    """On two tracks each clip starts blend frames early; no range may go negative."""
    placements = nla.plan_chain([22, 73], blend_frames=4, frame_start=0, overlap=True)
    assert [(item.start, item.end, item.blend_in) for item in placements] == [(0, 22, 0), (18, 91, 4)]


# --- Chains ------------------------------------------------------------------


def test_plan_chain_places_the_three_clip_example_back_to_back():
    placements = nla.plan_chain([1, 22, 73], blend_frames=4)
    assert [(item.start, item.end, item.blend_in) for item in placements] == [(0, 1, 0), (1, 23, 4), (23, 96, 4)]
    assert nla.timeline_range(placements) == (0, 96)


def test_plan_chain_honours_a_non_zero_start_and_short_clips():
    placements = nla.plan_chain([2, 1, 6], blend_frames=9, frame_start=10)
    assert [(item.start, item.end, item.blend_in) for item in placements] == [(10, 12, 0), (12, 13, 0), (13, 19, 5)]
    for item in placements:
        assert item.start >= 0
        assert item.end > item.start
        assert item.blend_in < item.length


def test_plan_chain_with_no_clips_has_an_empty_range():
    assert nla.plan_chain([]) == []
    assert nla.timeline_range([]) == (0, 0)


def test_timeline_range_uses_the_outer_edges():
    placements = [
        nla.StripPlacement(4, 9, 0),
        nla.StripPlacement(9, 14, 4),
        nla.StripPlacement(14, 20, 2),
    ]
    assert nla.timeline_range(placements) == (4, 20)


def test_summary_text_matches_the_panel_line():
    assert nla.summary_text(3, 0, 96) == "NLA: 3 clips · 0–96"
    assert nla.summary_text(1, 0, 22) == "NLA: 1 clip · 0–22"
    assert nla.summary_text(0, 0, 0) == ""


# --- Root motion -------------------------------------------------------------


def test_third_person_clips_move_the_pelvis_not_root_motion():
    bones = ["root_motion", "pelvis", "spine_0", "head_0"]
    assert nla.root_motion_bone("worldmodel", bones) == "pelvis"
    assert nla.root_motion_bone("worldmodel", ["root_motion", "spine_0"]) == "root_motion"
    assert nla.root_motion_bone("worldmodel") == "pelvis"


def test_first_person_clips_move_root_motion():
    bones = ["root_motion", "wpn", "armUpperShoulder_L", "armUpperShoulder_R"]
    assert nla.root_motion_bone("viewmodel", bones) == "root_motion"
    assert nla.root_motion_bone("viewmodel", ["wpn"]) == ""
    assert nla.root_motion_bone("chicken", bones) == ""


def test_root_motion_channels_name_the_bone_and_leave_z_free():
    channels = nla.root_motion_channels("pelvis")
    assert channels["path"] == 'pose.bones["pelvis"].location'
    assert channels["horizontal"] == (0, 1)
    assert channels["vertical"] == (2,)
    assert nla.location_path("root_motion") == 'pose.bones["root_motion"].location'


def test_horizontal_lock_returns_identical_min_and_max_values():
    limits = nla.horizontal_lock(0.07, 0.11)
    assert limits == {"min_x": 0.07, "max_x": 0.07, "min_y": 0.11, "max_y": 0.11}


def test_in_place_axis_expression_matches_cs2_pelvis_mapping():
    assert nla.IN_PLACE_WEAPON_CONSTRAINT == "In-Place Weapon Offset"
    # Real CS2 worldmodel M_eff rows: Pose X = 1.08775 + p0, Pose Y = -p2.
    expr_x, cols_x = nla.in_place_axis_expression((1.0, 0.0, 0.0, 1.08775), "ax")
    expr_y, cols_y = nla.in_place_axis_expression((0.0, 0.0, -1.0, 0.0), "ay")
    assert cols_x == (0,)
    assert cols_y == (2,)
    assert eval(expr_x, {}, {"ax": 0.137, "p0": -0.9414}) == pytest.approx(0.137 - (1.08775 - 0.9414), abs=1e-6)
    assert eval(expr_y, {}, {"ay": 0.094, "p2": -0.3704}) == pytest.approx(0.094 - 0.3704, abs=1e-6)


# --- Bone-masked NLA layering ------------------------------------------------


REAL_CS2_AGENT_BONES = [
    "root_motion", "pelvis",
    "spine_0", "spine_1", "spine_2", "spine_3",
    "neck_0", "head_0", "eyeball_l", "eyeball_r", "eye_target", "head_0_TWIST",
    "clavicle_L", "arm_upper_L", "arm_lower_L", "hand_L",
    "finger_middle_meta_L", "finger_middle_0_L", "finger_middle_1_L", "finger_middle_2_L",
    "finger_pinky_meta_L", "finger_pinky_0_L", "finger_pinky_1_L", "finger_pinky_2_L",
    "finger_index_meta_L", "finger_index_0_L", "finger_index_1_L", "finger_index_2_L",
    "finger_thumb_0_L", "finger_thumb_1_L", "finger_thumb_2_L",
    "finger_ring_meta_L", "finger_ring_0_L", "finger_ring_1_L", "finger_ring_2_L",
    "arm_lower_L_TWIST", "arm_lower_L_TWIST1", "arm_upper_L_TWIST", "arm_upper_L_TWIST1",
    "scapula_L",
    "clavicle_R", "arm_upper_R", "arm_lower_R", "hand_R",
    "finger_middle_meta_R", "finger_middle_0_R", "finger_middle_1_R", "finger_middle_2_R",
    "finger_pinky_meta_R", "finger_pinky_0_R", "finger_pinky_1_R", "finger_pinky_2_R",
    "finger_index_meta_R", "finger_index_0_R", "finger_index_1_R", "finger_index_2_R",
    "finger_thumb_0_R", "finger_thumb_1_R", "finger_thumb_2_R",
    "finger_ring_meta_R", "finger_ring_0_R", "finger_ring_1_R", "finger_ring_2_R",
    "arm_lower_R_TWIST", "arm_lower_R_TWIST1", "arm_upper_R_TWIST", "arm_upper_R_TWIST1",
    "scapula_R",
    "jiggle_primary", "scap_AIMUP", "scap_R_AIMAT", "scap_L_AIMAT",
    "leg_upper_L", "leg_lower_L", "ankle_L", "ball_L", "leg_upper_L_TWIST", "leg_upper_L_TWIST1",
    "leg_upper_R", "leg_lower_R", "ankle_R", "ball_R", "leg_upper_R_TWIST", "leg_upper_R_TWIST1",
    "wpnPivot", "wpn",
]


def test_layer_mask_constants_match_blender_enum_contract():
    assert nla.LAYER_TRACK_PREFIX == "CS2 Rigs Layer"
    assert (nla.MASK_UPPER, nla.MASK_LOWER, nla.MASK_ARMS, nla.MASK_HEAD) == (
        "upper", "lower", "arms", "head",
    )
    assert len(nla.LAYER_MASKS) == 4
    assert [item[0] for item in nla.LAYER_MASKS] == ["upper", "lower", "arms", "head"]
    for key, label, desc in nla.LAYER_MASKS:
        assert key and label and desc


def test_upper_and_lower_masks_partition_every_real_cs2_agent_bone():
    upper = {b for b in REAL_CS2_AGENT_BONES if nla.bone_in_mask(b, nla.MASK_UPPER)}
    lower = {b for b in REAL_CS2_AGENT_BONES if nla.bone_in_mask(b, nla.MASK_LOWER)}
    arms = {b for b in REAL_CS2_AGENT_BONES if nla.bone_in_mask(b, nla.MASK_ARMS)}
    head = {b for b in REAL_CS2_AGENT_BONES if nla.bone_in_mask(b, nla.MASK_HEAD)}

    assert upper.isdisjoint(lower)
    assert upper | lower == set(REAL_CS2_AGENT_BONES)
    assert arms < upper and head < upper
    assert arms.isdisjoint(head)
    assert arms.isdisjoint(lower) and head.isdisjoint(lower)

    # Spot-check key anatomical & weapon bones.
    for bone in ("spine_0", "spine_3", "neck_0", "head_0", "eyeball_l", "eye_target", "hand_R", "wpn", "wpnPivot", "jiggle_primary"):
        assert nla.bone_in_mask(bone, "upper")
        assert not nla.bone_in_mask(bone, "lower")
    for bone in ("root_motion", "pelvis", "leg_upper_L", "leg_lower_R", "ankle_L", "ball_R", "leg_upper_L_TWIST"):
        assert nla.bone_in_mask(bone, "lower")
        assert not nla.bone_in_mask(bone, "upper")
    for bone in ("clavicle_L", "arm_upper_R", "hand_L", "finger_index_0_R", "wpn", "wpnPivot", "weapon_mag"):
        assert nla.bone_in_mask(bone, "arms")
    for bone in ("spine_0", "spine_3", "neck_0", "head_0", "pelvis"):
        assert not nla.bone_in_mask(bone, "arms")
    for bone in ("neck_0", "head_0", "head_0_TWIST", "eyeball_l", "eyeball_r", "eye_target"):
        assert nla.bone_in_mask(bone, "head")
    assert not nla.bone_in_mask("spine_3", "head")
    assert nla.bone_in_mask("jiggle_holster", "lower")
    assert not nla.bone_in_mask("jiggle_holster", "upper")
    assert not nla.bone_in_mask("spine_0", "nonexistent")
    assert not nla.bone_in_mask("", "upper")


def test_fcurve_bone_name_and_filter_fcurve_paths():
    assert nla.fcurve_bone_name('pose.bones["spine_0"].rotation_quaternion') == "spine_0"
    assert nla.fcurve_bone_name("pose.bones['hand_R'].location") == "hand_R"
    assert nla.fcurve_bone_name('pose.bones["wpnPivot"].scale') == "wpnPivot"
    assert nla.fcurve_bone_name("location") == ""
    assert nla.fcurve_bone_name("") == ""

    paths = [
        'pose.bones["root_motion"].location',
        'pose.bones["pelvis"].rotation_quaternion',
        'pose.bones["leg_upper_L"].rotation_quaternion',
        'pose.bones["spine_0"].rotation_quaternion',
        'pose.bones["neck_0"].rotation_quaternion',
        'pose.bones["head_0"].rotation_quaternion',
        'pose.bones["clavicle_R"].rotation_quaternion',
        'pose.bones["hand_R"].location',
        'pose.bones["wpn"].rotation_quaternion',
        'pose.bones["wpnPivot"].location',
        "location",
    ]
    assert nla.filter_fcurve_paths(paths, "lower") == [
        'pose.bones["root_motion"].location',
        'pose.bones["pelvis"].rotation_quaternion',
        'pose.bones["leg_upper_L"].rotation_quaternion',
    ]
    assert nla.filter_fcurve_paths(paths, "head") == [
        'pose.bones["neck_0"].rotation_quaternion',
        'pose.bones["head_0"].rotation_quaternion',
    ]
    assert nla.filter_fcurve_paths(paths, "arms") == [
        'pose.bones["clavicle_R"].rotation_quaternion',
        'pose.bones["hand_R"].location',
        'pose.bones["wpn"].rotation_quaternion',
        'pose.bones["wpnPivot"].location',
    ]
    assert len(nla.filter_fcurve_paths(paths, "upper")) == 7


def test_layer_track_name_and_summary_text():
    assert nla.layer_track_name("upper") == "CS2 Rigs Layer Upper"
    assert nla.layer_track_name("upper", 1) == "CS2 Rigs Layer Upper"
    assert nla.layer_track_name("upper", 2) == "CS2 Rigs Layer Upper 2"
    assert nla.layer_track_name("lower") == "CS2 Rigs Layer Lower"
    assert nla.layer_track_name("arms", 3) == "CS2 Rigs Layer Arms 3"
    assert nla.layer_track_name("head") == "CS2 Rigs Layer Head"

    assert nla.layer_summary_text([]) == ""
    assert nla.layer_summary_text([("upper", "reload_ak", 1.0)]) == "Upper: reload_ak (100%)"
    assert nla.layer_summary_text([("arms", "world/rifle/rifle_ak/reload_ak", 0.5)]) == "Arms: reload_ak (50%)"
    assert nla.layer_summary_text([("head", "flinch_head", 1.5)]) == "Head: flinch_head (100%)"
    assert nla.layer_summary_text([("upper", "reload_ak", 1.0), ("head", "flinch_head", 0.75)]) == "2 layers · Upper, Head"


def test_compute_layer_repeat_and_loop_detection():
    assert nla.compute_layer_repeat(66, 22, match_base=True) == pytest.approx(3.0)
    assert nla.compute_layer_repeat(50, 22, match_base=True) == pytest.approx(50 / 22)
    assert nla.compute_layer_repeat(22, 73, match_base=True) == 1.0
    assert nla.compute_layer_repeat(66, 22, match_base=False) == 1.0
    assert nla.compute_layer_repeat(0, 22, match_base=True) == 1.0
    assert nla.compute_layer_repeat(66, 0, match_base=True) == 1.0

    assert nla.is_looping_clip("world/rifle/_default_rifle/run_n_rifle")
    assert nla.is_looping_clip("world/rifle/rifle_ak/idle_ak")
    assert nla.is_looping_clip("world/shared/defuse/defuse_crouch_loop_rifle")
    assert not nla.is_looping_clip("world/rifle/rifle_ak/reload_ak")
    assert not nla.is_looping_clip("world/shared/flinch_chest")
    assert not nla.is_looping_clip("world/grenade/_default_grenade/throw_overhand_grenade")
    assert not nla.is_looping_clip("world/rifle/rifle_ak/draw_ak")
    assert not nla.is_looping_clip("world/pistol/pistol_deagle/shoot_deagle")

    assert nla.clamp_layer_blend(4, 73) == 4
    assert nla.clamp_layer_blend(4, 5) == 2
    assert nla.clamp_layer_blend(4, 2) == 0
    assert nla.clamp_layer_blend(4, 1) == 0


def test_quaternion_continuity_and_hemisphere_alignment():
    # Identical rotation stored in opposite hemispheres (dot = -1.0) triggers flip.
    base = [(0.96, 0.12, 0.20, 0.15), (0.95, 0.14, 0.21, 0.17)]
    opposing = [(-0.97, -0.10, -0.18, -0.12), (-0.96, -0.12, -0.19, -0.14)]
    assert nla.should_flip_quat_track(opposing, base) is True
    aligned, flipped = nla.align_quat_sequence(opposing, base)
    assert flipped is True
    assert all(nla.quat_dot(a, b) > 0.99 for a, b in zip(aligned, base))

    # Same hemisphere leaves sequence untouched.
    aligned_same, flipped_same = nla.align_quat_sequence(base, base)
    assert flipped_same is False
    assert aligned_same == base

    # Internal mid-clip sign jump gets healed before hemisphere check.
    jumpy = [(0.995, 0.10, 0.0, 0.0), (-0.993, -0.12, 0.0, 0.0), (0.990, 0.14, 0.0, 0.0)]
    cont = nla.ensure_quat_continuity(jumpy)
    assert all(q[0] > 0.95 for q in cont)
    assert all(nla.quat_dot(cont[i], cont[i + 1]) > 0.99 for i in range(len(cont) - 1))
