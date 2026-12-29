"""Crop geometry, light rules and state, without Blender."""

import json
import math

from core import mapcrop
from core.mapcrop import AABB, CropState


def box(low, high):
    return AABB(tuple(low), tuple(high))


# --- radius -----------------------------------------------------------------

def test_radius_defaults_and_clamps():
    assert mapcrop.clamp_radius(mapcrop.DEFAULT_RADIUS) == mapcrop.DEFAULT_RADIUS
    assert mapcrop.clamp_radius(1.0) == mapcrop.MIN_RADIUS
    assert mapcrop.clamp_radius(-400.0) == mapcrop.MIN_RADIUS
    assert mapcrop.clamp_radius(5000.0) == mapcrop.MAX_RADIUS
    assert mapcrop.clamp_radius(60) == 60.0


def test_radius_rejects_junk():
    assert mapcrop.clamp_radius("30") == 30.0
    assert mapcrop.clamp_radius("wide") == mapcrop.DEFAULT_RADIUS
    assert mapcrop.clamp_radius(None) == mapcrop.DEFAULT_RADIUS
    assert mapcrop.clamp_radius(float("nan")) == mapcrop.DEFAULT_RADIUS
    assert mapcrop.clamp_radius(float("inf")) == mapcrop.DEFAULT_RADIUS


def test_light_reach_scales_with_the_radius():
    assert mapcrop.light_reach(20.0) == 23.0
    assert mapcrop.light_reach(1.0) == mapcrop.MIN_RADIUS * mapcrop.LIGHT_REACH


# --- boxes ------------------------------------------------------------------

def test_aabb_from_points_measures_the_box():
    measured = AABB.from_points([(1, 2, 3), (-1, 5, 0), (0, 0, 4)])
    assert measured.minimum == (-1.0, 0.0, 0.0)
    assert measured.maximum == (1.0, 5.0, 4.0)
    assert measured.center == (0.0, 2.5, 2.0)
    assert measured.size == (2.0, 5.0, 4.0)
    assert measured.diagonal == math.dist((-1, 0, 0), (1, 5, 4))
    assert measured.volume == 2 * 5 * 4


def test_aabb_from_no_points_is_empty():
    empty = AABB.from_points([])
    assert empty.size == (0.0, 0.0, 0.0)
    assert empty.diagonal == 0.0


def test_aabb_expanded_and_contains_point():
    measured = box((0, 0, 0), (2, 2, 2))
    grown = measured.expanded(0.5)
    assert grown.minimum == (-0.5, -0.5, -0.5)
    assert grown.maximum == (2.5, 2.5, 2.5)
    assert measured.contains_point((1, 1, 1))
    assert measured.contains_point((0, 0, 0))
    assert not measured.contains_point((2.1, 1, 1))
    assert measured.contains_point((2.1, 1, 1), margin=0.5)
    assert measured.expanded(-4).minimum == measured.minimum


def test_crop_volume_is_centred_on_the_location():
    volume = mapcrop.crop_volume((10.0, -4.0, 2.0), 25.0)
    assert volume.minimum == (-15.0, -29.0, -23.0)
    assert volume.maximum == (35.0, 21.0, 27.0)
    assert volume.size == (50.0, 50.0, 50.0)


def test_crop_volume_clamps_the_radius():
    volume = mapcrop.crop_volume((0, 0, 0), 1.0)
    assert volume.size == (mapcrop.MIN_RADIUS * 2,) * 3


def test_box_distance():
    measured = box((0, 0, 0), (2, 2, 2))
    assert mapcrop.box_distance(measured, (1, 1, 1)) == 0.0
    assert mapcrop.box_distance(measured, (3, 1, 1)) == 1.0
    assert mapcrop.box_distance(measured, (3, 4, 1)) == math.sqrt(1 + 4)
    assert mapcrop.box_distance(measured, (-2, -2, -2)) == math.sqrt(12)


# --- intersection -----------------------------------------------------------

def test_aabb_intersects_sphere():
    measured = box((0, 0, 0), (2, 2, 2))
    assert mapcrop.aabb_intersects_sphere(measured, (1, 1, 1), 0.1)
    assert mapcrop.aabb_intersects_sphere(measured, (-1, 1, 1), 1.0)
    assert mapcrop.aabb_intersects_sphere(measured, (-1, 1, 1), 1.5)
    assert not mapcrop.aabb_intersects_sphere(measured, (-1, 1, 1), 0.5)
    # Just past the corner of the box, still within the radius of the corner.
    assert mapcrop.aabb_intersects_sphere(measured, (-0.5, -0.5, -0.5), 0.87)
    assert not mapcrop.aabb_intersects_sphere(measured, (-0.5, -0.5, -0.5), 0.86)


def test_aabb_intersects_box():
    a = box((0, 0, 0), (2, 2, 2))
    assert mapcrop.aabb_intersects_box(a, box((1, 1, 1), (3, 3, 3)))
    assert mapcrop.aabb_intersects_box(a, box((2, 2, 2), (4, 4, 4)))
    assert mapcrop.aabb_intersects_box(a, box((-1, -1, -1), (0.5, 0.5, 0.5)))
    assert not mapcrop.aabb_intersects_box(a, box((2.01, 0, 0), (4, 2, 2)))
    assert not mapcrop.aabb_intersects_box(a, box((0, 0, -3), (2, 2, -1)))


def test_box_contains_box():
    outer = box((0, 0, 0), (4, 4, 4))
    assert mapcrop.box_contains_box(outer, box((1, 1, 1), (2, 2, 2)))
    assert mapcrop.box_contains_box(outer, outer)
    assert not mapcrop.box_contains_box(outer, box((1, 1, 1), (5, 2, 2)))
    assert not mapcrop.box_contains_box(outer, box((-1, 1, 1), (2, 2, 2)))


def test_box_overshoot():
    outer = box((0, 0, 0), (4, 4, 4))
    assert mapcrop.box_overshoot(box((1, 1, 1), (2, 2, 2)), outer) == 0.0
    assert mapcrop.box_overshoot(box((1, 1, 1), (7, 2, 2)), outer) == 3.0
    assert mapcrop.box_overshoot(box((-2.5, 1, 1), (2, 2, 2)), outer) == 2.5


# --- classification ---------------------------------------------------------

def test_classify_keeps_inside_and_culls_outside():
    volume = mapcrop.crop_volume((0, 0, 0), 10.0)
    assert mapcrop.classify(box((-1, -1, -1), (1, 1, 1)), volume) == mapcrop.KEEP
    assert mapcrop.classify(box((3, 3, 3), (4, 4, 4)), volume) == mapcrop.KEEP
    assert mapcrop.classify(box((11, 0, 0), (20, 4, 4)), volume) == mapcrop.CULL
    assert mapcrop.classify(box((-40, -40, -40), (-20, -20, -20)), volume) == mapcrop.CULL
    assert mapcrop.classify(box((10.5, 10.5, 10.5), (12, 12, 12)), volume) == mapcrop.CULL
    # A box that only touches the boundary is inside the edge slack.
    assert mapcrop.classify(box((10, 10, 10), (12, 12, 12)), volume) == mapcrop.KEEP


def test_classify_cuts_only_what_spans_the_edge():
    volume = mapcrop.crop_volume((0, 0, 0), 10.0)
    # Crosses the boundary and reaches well past it.
    assert mapcrop.classify(box((-2, -2, -2), (18, 2, 2)), volume) == mapcrop.CUT
    # Crosses the boundary but only pokes a little way out.
    assert mapcrop.classify(box((-2, -2, -2), (11, 2, 2)), volume) == mapcrop.KEEP


def test_classify_honours_a_custom_slack():
    volume = mapcrop.crop_volume((0, 0, 0), 10.0)
    spanning = box((-2, -2, -2), (12, 2, 2))
    assert mapcrop.classify(spanning, volume, edge_slack=0.0) == mapcrop.CUT
    assert mapcrop.classify(spanning, volume, edge_slack=3.0) == mapcrop.KEEP


# --- lights -----------------------------------------------------------------

def test_sun_is_always_kept():
    assert mapcrop.keep_light("SUN", (4000, -2000, 900), (0, 0, 0), 10.0)
    assert mapcrop.keep_light("sun", (0, 0, 0), (0, 0, 0), 10.0)


def test_interior_lights_are_kept_near_the_crop():
    center = (10.0, 10.0, 2.0)
    assert mapcrop.keep_light("POINT", (10.0, 10.0, 2.0), center, 25.0)
    assert mapcrop.keep_light("AREA", (10.0, 10.0 + 28.0, 2.0), center, 25.0)
    assert mapcrop.keep_light("SPOT", (10.0, 10.0 + 28.7, 2.0), center, 25.0)
    assert not mapcrop.keep_light("SPOT", (10.0, 10.0 + 28.8, 2.0), center, 25.0)
    assert not mapcrop.keep_light("POINT", (-60.0, 10.0, 2.0), center, 25.0)


# --- formatting -------------------------------------------------------------

def test_formatting():
    assert mapcrop.format_metres(25.0) == "25 m"
    assert mapcrop.format_metres(12.5) == "12.5 m"
    assert mapcrop.format_metres(24.999) == "25 m"
    assert mapcrop.format_count(2140) == "2,140"
    assert mapcrop.format_count(0) == "0"


def state(**values):
    defaults = dict(
        map_name="de_dust2",
        spot_key="bombsite_a",
        spot_label="Bombsite A",
        radius=25.0,
        center=(69.76, -20.12, 2.41),
        kept_objects=184,
        total_objects=2140,
        cut_objects=17,
        kept_lights=6,
        total_lights=32,
        kept_triangles=120_000,
        total_triangles=4_539_447,
    )
    defaults.update(values)
    return CropState(**defaults)


def test_status_lines():
    crop = state()
    assert crop.status_line() == "Cropped: Bombsite A · 25 m (184 / 2,140 objects)"
    assert crop.header_summary() == "Crop 25 m"
    assert crop.detail_line() == "6 / 32 lights · 120,000 / 4,539,447 triangles · 17 cut"
    assert state(cut_objects=0).detail_line().endswith("none cut")
    assert crop.active
    assert not state(kept_objects=0).active


def test_state_round_trips_through_json():
    crop = state(spot_label="Bombsite B", radius=32.5)
    text = crop.to_json()
    assert isinstance(text, str) and "\n" not in text
    restored = CropState.from_json(text)
    assert restored == crop


def test_state_dict_is_plain_json():
    data = state().as_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["center"] == [69.76, -20.12, 2.41]
    assert data["version"] == mapcrop.STATE_VERSION


def test_state_survives_missing_and_odd_values():
    restored = CropState.from_dict({"map": "de_mirage", "label": "Mid"})
    assert restored.map_name == "de_mirage"
    assert restored.radius == mapcrop.DEFAULT_RADIUS
    assert restored.center == (0.0, 0.0, 0.0)
    assert restored.kept_objects == 0
    assert not restored.active

    clamped = CropState.from_dict({"radius": 9000, "kept_objects": -5, "total_objects": "nope"})
    assert clamped.radius == mapcrop.MAX_RADIUS
    assert clamped.kept_objects == 0
    assert clamped.total_objects == 0


def test_state_from_json_rejects_junk():
    assert CropState.from_json("not json") is None
    assert CropState.from_json("[1, 2, 3]") is None
    assert CropState.from_json("") is None
    assert CropState.from_json(None) is None


def test_state_from_dict_rejects_a_non_mapping():
    try:
        CropState.from_dict(["not", "a", "state"])
    except TypeError:
        pass
    else:
        raise AssertionError("a list was accepted as a crop state")


def test_live_state_labels_and_round_trip():
    live = state(spot_key="view", spot_label="Viewport", cut_objects=0, mode=mapcrop.MODE_LIVE)
    assert live.is_live
    assert live.header_summary() == "Live 25 m"
    assert live.status_line() == "Live View: Viewport · 25 m (184 / 2,140 objects)"
    assert live.detail_line() == "6 / 32 lights · 120,000 / 4,539,447 triangles · streaming"
    assert CropState.from_json(live.to_json()) == live
    assert "mode" not in state().as_dict()
    assert CropState.from_dict({"map": "de_dust2", "mode": "bogus"}).mode == mapcrop.MODE_CROP


def test_live_needs_update_hysteresis():
    origin = (10.0, 20.0, 2.0)
    assert mapcrop.live_needs_update(None, origin, 25.0, 25.0)
    assert not mapcrop.live_needs_update(origin, (10.5, 20.0, 2.0), 25.0, 25.0)
    assert mapcrop.live_needs_update(origin, (12.0, 20.0, 2.0), 25.0, 25.0)
    assert mapcrop.live_needs_update(origin, origin, 25.0, 30.0)
    assert not mapcrop.live_needs_update(origin, origin, 25.0, 25.1)


def test_aabb_sphere_mask_matches_scalar_test():
    import numpy as np

    boxes = [
        AABB((0.0, 0.0, 0.0), (2.0, 2.0, 2.0)),
        AABB((10.0, 0.0, 0.0), (12.0, 2.0, 2.0)),
        AABB((-5.0, -5.0, -5.0), (-3.0, -3.0, -3.0)),
        AABB((4.0, 0.0, 0.0), (6.0, 2.0, 2.0)),
    ]
    arr = np.array([(*b.minimum, *b.maximum) for b in boxes], dtype=np.float32)
    center = (1.0, 1.0, 1.0)
    radius = 3.0
    mask = mapcrop.aabb_sphere_mask(arr, center, radius)
    expected = [mapcrop.aabb_intersects_sphere(b, center, radius) for b in boxes]
    assert mask.tolist() == expected
    assert mapcrop.aabb_sphere_mask(np.empty((0, 6), dtype=np.float32), center, radius).tolist() == []
