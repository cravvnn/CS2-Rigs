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
