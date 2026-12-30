"""Pure-Python unit tests for cs2_rigs.core.world_fx (zero bpy)."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from core import world_fx as wf


def test_core_world_fx_has_zero_bpy_imports():
    src = Path(wf.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("bpy", "bmesh", "mathutils", "numpy")), f"Forbidden import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith(("bpy", "bmesh", "mathutils", "numpy")), f"Forbidden from-import: {mod}"


def test_utility_and_weather_catalogues_complete():
    assert wf.UTILITY_ORDER == ("smoke_grenade", "molotov", "incendiary", "he_explosion", "flashbang")
    assert set(wf.UTILITY_SPECS.keys()) == set(wf.UTILITY_ORDER)
    for key in wf.UTILITY_ORDER:
        spec = wf.UTILITY_SPECS[key]
        assert spec.key == key
        assert spec.label
        assert spec.badge
        assert spec.default_radius > 0.0
        assert spec.default_height > 0.0
        assert spec.duration_s > 0.0
        assert len(spec.swatches) == 3

    assert wf.WEATHER_ORDER == ("rain", "heavy_storm", "snow", "blizzard", "fog_volume", "embers")
    assert set(wf.WEATHER_SPECS.keys()) == set(wf.WEATHER_ORDER)
    for key in wf.WEATHER_ORDER:
        spec = wf.WEATHER_SPECS[key]
        assert spec.key == key
        assert spec.kind in ("rain", "snow", "fog", "embers")
        assert spec.default_bounds_radius > 0.0
        assert spec.default_bounds_height > 0.0
        assert len(spec.swatches) == 3


def test_utility_state_json_roundtrip_and_clamping():
    st = wf.UtilityFxState(
        fx_type="smoke_grenade",
        mode=wf.MODE_ANIMATED,
        start_frame=12,
        phase=0.42,
        scale=1.25,
        radius=4.1,
        density=1.4,
        intensity=1.2,
        smoke_style=wf.SMOKE_STYLE_SPRITE,
        team_tint=wf.TEAM_TINT_CT,
        light_on=False,
        dissipate=True,
        reactive_agents=False,
        seed=77,
    )
    restored = wf.UtilityFxState.from_json(st.to_json())
    assert restored == st
    assert wf.default_utility_state("smoke_grenade").reactive_agents is True

    # Corrupt / out-of-range inputs clamp cleanly to valid defaults.
    clamped = wf.UtilityFxState.from_json(
        {
            "fx_type": "unknown_fx",
            "mode": "bad_mode",
            "start_frame": -5,
            "phase": 9.0,
            "scale": 0.001,
            "radius": 999.0,
            "density": -2.0,
            "intensity": 100.0,
            "smoke_style": "invalid",
            "team_tint": "purple",
        },
        fallback_type="molotov",
    )
    assert clamped.fx_type == "molotov"
    assert clamped.mode == wf.MODE_FREEZE
    assert clamped.start_frame == 1
    assert clamped.phase == 1.0
    assert clamped.scale == pytest.approx(0.15)
    assert clamped.radius == pytest.approx(12.0)
    assert clamped.density == pytest.approx(0.05)
    assert clamped.intensity == pytest.approx(6.0)
    assert clamped.smoke_style == wf.SMOKE_STYLE_VOLUMETRIC
    assert clamped.team_tint == wf.TEAM_TINT_NEUTRAL

    # Bad JSON string falls back cleanly.
    bad = wf.UtilityFxState.from_json("{not valid json", fallback_type="flashbang")
    assert bad.fx_type == "flashbang"


def test_weather_state_json_roundtrip_and_clamping():
    st = wf.WeatherState(
        weather_type="heavy_storm",
        freeze_mode=True,
        phase=0.6,
        intensity=1.8,
        density=1.5,
        wind_speed=7.5,
        wind_angle=135.0,
        particle_size=1.3,
        bounds_radius=18.0,
        bounds_height=15.0,
        floor_z=-1.2,
        color=(0.7, 0.8, 0.95),
        anisotropy=0.5,
        splashes=True,
        auto_wetness=True,
        affect_characters=False,
        seed=42,
    )
    restored = wf.WeatherState.from_json(st.to_json())
    assert restored == st
    assert wf.default_weather_state("rain").affect_characters is True

    clamped = wf.WeatherState.from_json(
        {
            "weather_type": "tornado",
            "wind_speed": -10.0,
            "wind_angle": 405.0,
            "anisotropy": 5.0,
            "color": [2.0, -1.0, 0.5],
        },
        fallback_type="snow",
    )
    assert clamped.weather_type == "snow"
    assert clamped.wind_speed == 0.0
    assert clamped.wind_angle == pytest.approx(45.0)
    assert clamped.anisotropy == pytest.approx(0.9)
    assert clamped.color == (1.0, 0.0, 0.5)


def test_smoke_envelopes_and_procedural_layouts():
    r0, d0 = wf.smoke_bloom_envelope(0.0, dissipate=False)
    r_mid, d_mid = wf.smoke_bloom_envelope(0.5, dissipate=False)
    r_end, d_end = wf.smoke_bloom_envelope(1.0, dissipate=True)
    assert 0.15 <= r0 < r_mid
    assert 0.0 < d0 < d_mid
    assert d_end == pytest.approx(0.0)

    # Team tints distinct.
    c_neu = wf.smoke_tint_rgb(wf.TEAM_TINT_NEUTRAL)
    c_ct = wf.smoke_tint_rgb(wf.TEAM_TINT_CT)
    c_t = wf.smoke_tint_rgb(wf.TEAM_TINT_T)
    assert c_ct[2] > c_ct[0]  # CT is cooler blue-grey
    assert c_t[0] > c_t[2]  # T is warmer sand-tan
    assert c_neu != c_ct and c_neu != c_t

    # Lobes & sprite puffs deterministic and within silhouette.
    lobes1 = wf.smoke_dome_lobe_offsets(seed=5)
    lobes2 = wf.smoke_dome_lobe_offsets(seed=5)
    assert lobes1 == lobes2
    assert len(lobes1) >= 15

    puffs = wf.smoke_sprite_puffs(radius=3.4, height=2.9, count=148, seed=3)
    assert len(puffs) == 148
    assert puffs == wf.smoke_sprite_puffs(radius=3.4, height=2.9, count=148, seed=3)
    for p in puffs:
        x, y, z = p["pos"]
        assert z > 0.0
        assert math.hypot(x, y) <= 3.4 * 1.15
        assert 0 <= p["frame"] < wf.SMOKELOOP_FRAMES

    wisps = wf.smoke_wisp_cards(radius=3.4, height=2.9, count=24, seed=3)
    assert len(wisps) == 24
    assert all(w["pos"][2] > 0.0 for w in wisps)


def test_fire_carpet_layouts_and_flicker():
    clusters = wf.fire_cluster_layout(radius=2.6, count=16, seed=7)
    assert len(clusters) == 16
    assert clusters == wf.fire_cluster_layout(radius=2.6, count=16, seed=7)
    for cl in clusters:
        x, y, z = cl["pos"]
        assert z == 0.0
        assert math.hypot(x, y) <= 2.6 * 1.1
        assert cl["tex"] in (wf.TEX_FIRE_SURFACE, wf.TEX_FIRE_PARTICLE)

    embers = wf.fire_ember_streaks(radius=2.6, count=28, seed=7)
    assert len(embers) == 28
    assert all(e["end"][2] > e["start"][2] for e in embers)

    wisps = wf.fire_smoke_wisps(radius=2.6, count=10, seed=7)
    assert len(wisps) == 10
    assert all(0 <= w["frame"] < wf.SMOKE1_FRAMES for w in wisps)

    samples = [wf.fire_flicker_envelope(t * 0.05, seed=1) for t in range(40)]
    assert min(samples) >= 0.68
    assert max(samples) <= 1.32
    assert max(samples) - min(samples) > 0.15


def test_he_explosion_and_flashbang_envelopes():
    e_ign = wf.he_explosion_envelopes(0.05)
    e_peak = wf.he_explosion_envelopes(0.25)
    e_plume = wf.he_explosion_envelopes(0.75)

    # Ignition has highest flash/light.
    assert e_ign["flash_strength"] > e_peak["flash_strength"] > e_plume["flash_strength"]
    assert e_ign["light_strength"] > e_plume["light_strength"]
    # Peak fireball around 0.25.
    assert e_peak["fireball_strength"] > e_ign["fireball_strength"]
    assert e_peak["fireball_strength"] > e_plume["fireball_strength"]
    # Towering dark blast smoke at 0.75.
    assert e_plume["smoke_opacity"] > e_ign["smoke_opacity"]
    assert e_plume["smoke_rise"] > e_peak["smoke_rise"] > e_ign["smoke_rise"]
    assert e_plume["ring_scale"] > e_peak["ring_scale"] > e_ign["ring_scale"]

    shrap = wf.he_shrapnel_layout(count=24, seed=2)
    assert len(shrap) == 24
    assert all(s["dir"][2] > 0.0 for s in shrap)

    f_peak = wf.flashbang_envelopes(0.05)
    f_late = wf.flashbang_envelopes(0.75)
    assert f_peak["core_strength"] > 0.9
    assert f_peak["light_strength"] > 0.9
    assert f_late["core_strength"] == pytest.approx(0.0)
    assert f_late["halo_opacity"] > 0.0


def test_weather_math_helpers():
    vx, vy, vz = wf.weather_wind_vector(0.0, 5.0)
    assert (vx, vy, vz) == pytest.approx((5.0, 0.0, 0.0))

    # Zero wind -> vertical streaks (0 tilt).
    rx0, ry0, rz0 = wf.weather_streak_tilt_euler(0.0, 0.0, 14.0)
    assert (rx0, ry0, rz0) == pytest.approx((0.0, 0.0, 0.0))

    # Positive X wind tilts streaks noticeably.
    rx1, ry1, _ = wf.weather_streak_tilt_euler(6.0, 0.0, 14.0)
    assert abs(ry1) > 0.25
    assert abs(rx1) < 1e-6

    # Particle counts scale and fog returns 0.
    rain_spec = wf.WEATHER_SPECS["rain"]
    fog_spec = wf.WEATHER_SPECS["fog_volume"]
    assert wf.weather_particle_count(fog_spec, 1.0, 1.0, 14.0) == 0
    c_low = wf.weather_particle_count(rain_spec, 0.5, 1.0, 14.0)
    c_hi = wf.weather_particle_count(rain_spec, 2.0, 1.5, 14.0)
    assert 120 <= c_low < c_hi <= 14000

    # Auto-wetness only applies to rain / heavy_storm when enabled.
    st_rain = wf.default_weather_state("rain")
    assert wf.weather_wetness_for_state(st_rain) is not None
    assert 0.15 <= wf.weather_wetness_for_state(st_rain) <= 1.0

    st_rain_off = wf.WeatherState(**{**st_rain.__dict__, "auto_wetness": False})
    assert wf.weather_wetness_for_state(st_rain_off) is None

    st_snow = wf.default_weather_state("snow")
    assert wf.weather_wetness_for_state(st_snow) is None


def test_weather_surface_targets_and_reactive_smoke_selection():
    # Rain & heavy_storm drive char_rain; snow & blizzard drive char_snow; fog/embers -> (0, 0).
    r_rain, s_rain = wf.weather_surface_targets(wf.default_weather_state("rain"))
    r_storm, s_storm = wf.weather_surface_targets(wf.default_weather_state("heavy_storm"))
    r_snow, s_snow = wf.weather_surface_targets(wf.default_weather_state("snow"))
    r_blizz, s_blizz = wf.weather_surface_targets(wf.default_weather_state("blizzard"))
    assert 0.5 < r_rain < r_storm <= 1.0 and s_rain == 0.0 and s_storm == 0.0
    assert 0.5 < s_snow < s_blizz <= 1.0 and r_snow == 0.0 and r_blizz == 0.0
    assert wf.weather_surface_targets(wf.default_weather_state("fog_volume")) == (0.0, 0.0)
    assert wf.weather_surface_targets(wf.default_weather_state("embers")) == (0.0, 0.0)
    assert wf.weather_surface_targets(wf.default_weather_state("rain", affect_characters=False)) == (0.0, 0.0)
    assert wf.weather_surface_targets(wf.default_weather_state("snow", affect_characters=False)) == (0.0, 0.0)

    # Reactive smoke agent selector: filters far agents, sorts by horizontal distance, caps at 4.
    candidates = [
        ("far_agent", (25.0, 0.0, 1.0), 0.9),
        ("ag_mid", (2.1, 0.5, 1.0), 0.95),
        ("ag_near", (0.3, -0.2, 1.0), 0.90),
        ("ag_3", (-1.5, 1.2, 1.0), 0.85),
        ("ag_4", (1.2, -1.8, 1.0), 0.92),
        ("ag_5", (3.0, 2.5, 1.0), 0.90),
    ]
    picked = wf.select_smoke_reactive_agents((0.0, 0.0, 0.0), 3.4, candidates)
    assert len(picked) == wf.MAX_SMOKE_REACTIVE_AGENTS == 4
    assert picked[0][0] == "ag_near"
    assert all(item[0] != "far_agent" for item in picked)


def test_core_cache_vfx_assets_blend_pure_python(tmp_path):
    from core import cache as cache_mod

    src = Path(cache_mod.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(("bpy", "mathutils", "numpy")), alias.name
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith(("bpy", "mathutils", "numpy")), mod

    c = cache_mod.Cache(tmp_path, "1.42.0.2", "tag1")
    assert c.vfx_assets_blend == c.vfx_dir / "vfx_assets_v1.blend"

