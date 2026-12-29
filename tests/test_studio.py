"""Tests for pure-Python Studio Kit framing, lighting, cyclorama and turntable math."""

import math

import pytest

from core import studio


def _rot_matrix_xyz(euler):
    rx, ry, rz = euler
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # R = Rz @ Ry @ Rx
    return (
        (cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx),
        (sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx),
        (-sy, cy * sx, cy * cx),
    )


def _mul_mat_vec(mat, vec):
    return (
        mat[0][0] * vec[0] + mat[0][1] * vec[1] + mat[0][2] * vec[2],
        mat[1][0] * vec[0] + mat[1][1] * vec[1] + mat[1][2] * vec[2],
        mat[2][0] * vec[0] + mat[2][1] * vec[1] + mat[2][2] * vec[2],
    )


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v):
    mag = math.sqrt(_dot(v, v))
    return (v[0] / mag, v[1] / mag, v[2] / mag)


def test_presets_are_complete():
    assert set(studio.PRESET_ORDER) == set(studio.PRESETS.keys())
    for key in studio.PRESET_ORDER:
        preset = studio.get_preset(key)
        assert preset.key == key
        assert len(preset.lights) == 3
        roles = {light.role for light in preset.lights}
        assert roles == {"key_light", "fill_light", "rim_light"}
        assert preset.world.strength >= 0.0
        assert preset.world.reflection.strength > 0.0
        assert max(preset.world.reflection.horizon_color) > 0.2
        assert max(preset.world.reflection.warm_panel_color) > 1.0
        assert 0.0 <= preset.backdrop.roughness <= 1.0
    assert studio.get_preset("unknown_key").key == "studio"


def test_compute_bounds_and_fallback():
    assert studio.compute_bounds([]) == studio.DEFAULT_BOUNDS
    assert studio.compute_bounds([(1.0, 2.0, 3.0)]) == studio.DEFAULT_BOUNDS
    bounds = studio.compute_bounds([(-0.5, -1.0, 0.0), (0.5, 0.2, 1.8)])
    assert bounds.min_xyz == (-0.5, -1.0, 0.0)
    assert bounds.max_xyz == (0.5, 0.2, 1.8)
    assert math.isclose(bounds.height, 1.8)
    assert math.isclose(bounds.floor_z, 0.0)
    assert len(bounds.corners()) == 8


def test_look_at_euler_points_negative_z_at_target():
    target = (0.2, -0.1, 1.0)
    for loc in (
        (0.2, -4.0, 1.0),
        (2.5, -3.0, 2.2),
        (-3.0, 2.5, 1.5),
        (0.2, 4.0, 0.5),
        (0.2, -0.1, 5.0),
    ):
        euler = studio.look_at_euler_xyz(loc, target)
        rot = _rot_matrix_xyz(euler)
        # Camera looks along local -Z.
        world_forward = _mul_mat_vec(rot, (0.0, 0.0, -1.0))
        expected = _norm(_sub(target, loc))
        assert _dot(world_forward, expected) > 0.9999


@pytest.mark.parametrize("aspect", [16.0 / 9.0, 1.0, 9.0 / 16.0])
@pytest.mark.parametrize("forward", [(0.0, -1.0, 0.0), (-0.4, -0.9, 0.0), (1.0, 0.0, 0.0)])
def test_frame_camera_contains_all_corners_within_fill_ratio(aspect, forward):
    bounds = studio.Bounds((-0.35, -0.95, 0.0), (0.55, 0.45, 1.85))
    fill = 0.78
    cam = studio.frame_camera(bounds, forward, aspect_ratio=aspect, fill_ratio=fill)
    hfov, vfov = studio.camera_fov(cam.focal_length_mm, cam.sensor_width_mm, aspect)
    rot = _rot_matrix_xyz(cam.rotation_euler)
    right = _mul_mat_vec(rot, (1.0, 0.0, 0.0))
    up = _mul_mat_vec(rot, (0.0, 1.0, 0.0))
    fwd = _mul_mat_vec(rot, (0.0, 0.0, -1.0))

    max_ndc_x = 0.0
    max_ndc_y = 0.0
    for corner in bounds.corners():
        rel = _sub(corner, cam.location)
        depth = _dot(rel, fwd)
        assert depth > cam.clip_start
        assert depth < cam.clip_end
        ndc_x = abs(_dot(rel, right)) / (depth * math.tan(0.5 * hfov))
        ndc_y = abs(_dot(rel, up)) / (depth * math.tan(0.5 * vfov))
        max_ndc_x = max(max_ndc_x, ndc_x)
        max_ndc_y = max(max_ndc_y, ndc_y)

    assert max(max_ndc_x, max_ndc_y) <= fill + 1e-4
    assert max(max_ndc_x, max_ndc_y) >= fill - 0.05


def test_place_lights_scales_energy_with_subject_size():
    preset = studio.get_preset("studio")
    small = studio.Bounds((-0.3, -0.1, 0.0), (0.3, 0.1, 0.4))
    large = studio.Bounds((-1.2, -0.8, 0.0), (1.2, 0.8, 3.6))
    small_lights = studio.place_lights(preset, small)
    large_lights = studio.place_lights(preset, large)
    assert len(small_lights) == len(large_lights) == 3
    for s_light, l_light in zip(small_lights, large_lights):
        assert l_light.energy > s_light.energy
        assert l_light.size > s_light.size
        assert s_light.location[2] > small.floor_z
        assert l_light.location[2] > large.floor_z


def test_cyclorama_mesh_has_valid_inward_facing_geometry():
    bounds = studio.Bounds((-0.4, -0.5, -0.02), (0.4, 0.4, 1.85))
    cam = studio.frame_camera(bounds)
    spec = studio.cyclorama_spec(bounds, cam.distance)
    assert spec.floor_radius > cam.distance
    assert spec.floor_z < bounds.floor_z

    verts, faces = studio.cyclorama_mesh_data(spec)
    assert len(verts) > 50
    assert len(faces) > 50
    for face in faces:
        assert len(face) in (3, 4)
        for idx in face:
            assert 0 <= idx < len(verts)
        # Check face normal points upward (+Z) on floor or inward (-radial) on cove/wall.
        v0, v1, v2 = verts[face[0]], verts[face[1]], verts[face[2]]
        normal = _cross(_sub(v1, v0), _sub(v2, v0))
        cx = sum(verts[i][0] for i in face) / len(face)
        cy = sum(verts[i][1] for i in face) / len(face)
        cz = sum(verts[i][2] for i in face) / len(face)
        if cz < 1e-4:
            assert normal[2] > 0.0  # floor points up
        else:
            # Inward vector from face center toward axis (0, 0, cz).
            assert normal[0] * (-cx) + normal[1] * (-cy) >= -1e-6


def test_turntable_keyframes_and_angles():
    keys = studio.turntable_keyframes(1, 120)
    assert keys == [(1, 0.0), (121, pytest.approx(2.0 * math.pi))]
    assert studio.turntable_angle_at(1, 1, 120) == pytest.approx(0.0)
    assert studio.turntable_angle_at(61, 1, 120) == pytest.approx(math.pi)
    assert studio.turntable_angle_at(121, 1, 120) == pytest.approx(2.0 * math.pi)
    # Degenerate frame range falls back safely to a 120-frame span.
    fallback = studio.turntable_keyframes(10, 10)
    assert fallback[0] == (10, 0.0)
    assert fallback[1][0] == 130
    assert fallback[1][1] == pytest.approx(2.0 * math.pi)
    # Clockwise flips sign.
    cw = studio.turntable_keyframes(1, 100, clockwise=True)
    assert cw[1][1] == pytest.approx(-2.0 * math.pi)


def test_nine_curated_presets_exist_with_expected_defaults():
    expected = ("studio", "dark", "rim", "inspect", "showcase", "esports", "noir", "clean_white", "golden")
    assert studio.PRESET_ORDER == expected
    for key in expected:
        preset = studio.get_preset(key)
        assert preset.default_backdrop_mode in studio.BACKDROP_MODES
        assert len(preset.swatches) == 3
    assert studio.get_preset("showcase").default_backdrop_mode == "reflective"
    assert studio.get_preset("esports").default_backdrop_mode == "reflective"
    assert studio.get_preset("inspect").recommended_hdri == "inspect_agents"
    assert studio.get_preset("golden").recommended_hdri == "golden_sunset"


def test_normalize_backdrop_mode():
    assert studio.normalize_backdrop_mode(True) == "bowl"
    assert studio.normalize_backdrop_mode(False) == "off"
    assert studio.normalize_backdrop_mode(None) == "bowl"
    for mode in studio.BACKDROP_MODES:
        assert studio.normalize_backdrop_mode(mode) == mode
        assert studio.normalize_backdrop_mode(mode.upper()) == mode
    assert studio.normalize_backdrop_mode("invalid") == "bowl"


def test_framing_presets_and_crop_bounds():
    assert studio.FRAMING_ORDER == ("full", "portrait", "hero", "weapon", "gloves")
    bounds = studio.DEFAULT_BOUNDS
    full_cam = studio.frame_camera_preset(bounds, framing_key="full")
    portrait_cam = studio.frame_camera_preset(bounds, framing_key="portrait")
    hero_cam = studio.frame_camera_preset(bounds, framing_key="hero")

    assert portrait_cam.target[2] > full_cam.target[2]
    assert portrait_cam.focal_length_mm == pytest.approx(85.0)
    assert hero_cam.focal_length_mm == pytest.approx(50.0)
    assert hero_cam.location[2] < hero_cam.target[2]

    custom_lens = studio.frame_camera_preset(bounds, framing_key="weapon", focal_mm=105.0)
    assert custom_lens.focal_length_mm == pytest.approx(105.0)
    assert studio.get_framing("nonexistent").key == "full"

    # Degenerate crop returns original bounds.
    assert studio.crop_bounds_z(bounds, 0.8, 0.2) == bounds


def test_place_lights_rotation_exposure_and_per_light_scales():
    preset = studio.get_preset("studio")
    bounds = studio.DEFAULT_BOUNDS
    base = studio.place_lights(preset, bounds)
    scaled = studio.place_lights(
        preset,
        bounds,
        rig_rotation_deg=90.0,
        exposure=2.0,
        key_scale=1.5,
        fill_scale=0.5,
        rim_scale=0.0,
    )
    by_role_base = {light.role: light for light in base}
    by_role_scaled = {light.role: light for light in scaled}

    assert by_role_scaled["key_light"].energy == pytest.approx(by_role_base["key_light"].energy * 3.0)
    assert by_role_scaled["fill_light"].energy == pytest.approx(by_role_base["fill_light"].energy * 1.0)
    assert by_role_scaled["rim_light"].energy == pytest.approx(0.0)

    # 90 degree Z rotation changes horizontal position around subject target.
    target = studio.subject_target(bounds)
    dx0 = by_role_base["key_light"].location[0] - target[0]
    dy0 = by_role_base["key_light"].location[1] - target[1]
    dx1 = by_role_scaled["key_light"].location[0] - target[0]
    dy1 = by_role_scaled["key_light"].location[1] - target[1]
    assert dx1 == pytest.approx(-dy0, abs=1e-5)
    assert dy1 == pytest.approx(dx0, abs=1e-5)

    # NaN/negative inputs clamp safely without crashing.
    safe = studio.place_lights(preset, bounds, rig_rotation_deg=float("nan"), exposure=-5.0, key_scale=float("inf"))
    assert all(math.isfinite(light.energy) and light.energy >= 0.0 for light in safe)


def test_flat_floor_mesh_data_normals_point_up():
    verts, faces = studio.flat_floor_mesh_data(4.5, segments=32)
    assert len(verts) == 33
    assert len(faces) == 32
    assert verts[0] == (0.0, 0.0, 0.0)
    for v in verts[1:]:
        assert v[2] == 0.0
        assert math.hypot(v[0], v[1]) == pytest.approx(4.5)
    for face in faces:
        v0, v1, v2 = verts[face[0]], verts[face[1]], verts[face[2]]
        normal = _cross(_sub(v1, v0), _sub(v2, v0))
        assert normal[2] > 0.0


def test_studio_preset_roundtrip_and_clamping():
    preset = studio.StudioPreset(
        name="  My Esports Look  ",
        lighting_preset="esports",
        backdrop_mode="reflective",
        backdrop_color=(0.1, 0.2, 0.3),
        floor_roughness=0.12,
        exposure=1.4,
        rig_rotation=45.0,
        key_scale=1.2,
        fill_scale=0.8,
        rim_scale=1.5,
        framing="hero",
        focal_length=50.0,
        dof_enabled=True,
        dof_fstop=2.0,
        hdri_key="nuke_softbox",
        hdri_strength=1.3,
        hdri_rotation=-30.0,
        hdri_temperature=5200.0,
        bg_mode="blurred",
        bg_blur=0.6,
        bg_color=(0.05, 0.06, 0.08),
        turntable=True,
        turntable_mode="lights",
        turntable_clockwise=True,
    )
    assert preset.name == "My Esports Look"
    rebuilt = studio.StudioPreset.from_dict(preset.name, preset.to_dict())
    assert rebuilt == preset

    # Out-of-range and NaN values clamp safely.
    clamped = studio.StudioPreset.from_dict(
        "Clamped",
        {
            "lighting_preset": "unknown",
            "backdrop_mode": False,
            "backdrop_color": [2.0, -1.0, 0.5],
            "floor_roughness": 5.0,
            "exposure": float("nan"),
            "key_scale": -2.0,
            "framing": "unknown",
            "focal_length": 9999.0,
            "dof_fstop": 0.1,
            "hdri_temperature": 99999.0,
            "bg_mode": "invalid",
            "bg_blur": -0.5,
            "turntable_mode": "invalid",
        },
    )
    assert clamped.lighting_preset == "studio"
    assert clamped.backdrop_mode == "off"
    assert clamped.backdrop_color == (1.0, 0.0, 0.5)
    assert clamped.floor_roughness == 1.0
    assert clamped.exposure == 1.0
    assert clamped.key_scale == 0.0
    assert clamped.framing == "full"
    assert clamped.focal_length == 300.0
    assert clamped.dof_fstop == 0.7
    assert clamped.hdri_temperature == 12000.0
    assert clamped.bg_mode == "hdri"
    assert clamped.bg_blur == 0.0
    assert clamped.turntable_mode == "camera"

    with pytest.raises(studio.StudioPresetError):
        studio.StudioPreset(name="   ")
    with pytest.raises(studio.StudioPresetError):
        studio.StudioPreset(name="NONE")
    with pytest.raises(studio.StudioPresetError):
        studio.StudioPreset(name="bad\nname")


def test_studio_preset_store_atomic_persistence_and_corrupt_recovery(tmp_path):
    path = studio.default_studio_presets_path(tmp_path)
    assert path == tmp_path / "studio_presets.json"
    store = studio.StudioPresetStore(path)
    assert store.load() == {}
    assert store.names() == []

    p1 = studio.StudioPreset(name="Zeta", lighting_preset="noir")
    p2 = studio.StudioPreset(name="alpha", lighting_preset="golden", hdri_key="golden_sunset")
    store.save(p1)
    store.save(p2)

    assert store.names() == ["alpha", "Zeta"]
    assert store.get("alpha") == p2
    assert store.get("Zeta") == p1
    assert store.delete("Zeta") is True
    assert store.delete("Zeta") is False
    assert store.names() == ["alpha"]

    # Corrupt JSON returns empty dict cleanly without raising.
    path.write_text("{not valid json", encoding="utf-8")
    assert store.load() == {}
