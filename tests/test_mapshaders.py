"""Pure-Python tests for core.mapshaders (VMAT parsing, classifier exclusions, serialization)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core import mapshaders

GLASS_VMAT = r'''
[1/1] materials/cs_office/cs_office_glass_01.vmat_c
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/cs_office/cs_office_glass_01.vmat"
	m_shaderName = "csgo_glass.vfx"
	m_intParams =
	[
		{
			m_name = "F_DO_NOT_CAST_SHADOWS"
			m_nValue = 1
		},
	]
	m_floatParams =
	[
		{
			m_name = "g_flRoughness"
			m_flValue = 0.05
		},
	]
	m_vectorParams =
	[
		{
			m_name = "GlassTintColor"
			m_vValue = [ 0.85, 0.94, 0.98, 1.0 ]
		},
		{
			m_name = "GlassMaskTransmission"
			m_vValue = [ 0.92, 0.92, 0.92, 1.0 ]
		},
	]
}
'''

WATER_VMAT = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/anubis/anubis_water_canal.vmat"
	m_shaderName = "csgo_water_fancy.vfx"
	m_intParams =
	[
		{
			m_name = "F_REFRACTION"
			m_nValue = 1
		},
	]
	m_floatParams =
	[
		{
			m_name = "g_flWaterDecayStrength"
			m_flValue = 12.5
		},
		{
			m_name = "g_flWaterEffectsRippleStrength"
			m_flValue = 0.72
		},
	]
	m_vectorParams =
	[
		{
			m_name = "g_vWaterFogColor"
			m_vValue = [ 0.004, 0.416, 0.502, 1.0 ]
		},
		{
			m_name = "g_vWaterDecayColor"
			m_vValue = [ 0.596, 0.812, 0.827, 1.0 ]
		},
	]
}
'''

SNOW_VMAT = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/cbble/snow/snow_footsteps_1.vmat"
	m_shaderName = "csgo_environment.vfx"
	m_intParams =
	[
		{
			m_name = "g_bSnowLayer1"
			m_nValue = 1
		},
	]
	m_floatParams = [ ]
	m_vectorParams = [ ]
}
'''

TINT_UV2_VMAT = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/de_anubis/plaster_warm.vmat"
	m_shaderName = "csgo_environment.vfx"
	m_intParams =
	[
		{
			m_name = "F_DETAILTEXTURE"
			m_nValue = 1
		},
	]
	m_floatParams =
	[
		{
			m_name = "g_flModelTintAmount"
			m_flValue = 1.0
		},
	]
	m_vectorParams =
	[
		{
			m_name = "g_vColorTint"
			m_vValue = [ 0.92, 0.78, 0.62, 1.0 ]
		},
		{
			m_name = "g_vLayer1DetailTintAndBlend"
			m_vValue = [ 1.0, 1.0, 1.0, 0.4 ]
		},
		{
			m_name = "g_vDetailTexCoordScale"
			m_vValue = [ 6.0, 6.0, 0.0, 0.0 ]
		},
	]
}
'''

PLAIN_VMAT = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/concrete/plain_wall.vmat"
	m_shaderName = "csgo_environment.vfx"
	m_intParams = [ ]
	m_floatParams = [ ]
	m_vectorParams =
	[
		{
			m_name = "g_vColorTint"
			m_vValue = [ 1.0, 1.0, 1.0, 1.0 ]
		},
	]
}
'''


def test_mapshaders_has_zero_blender_or_numpy_imports():
    path = Path(mapshaders.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden = {"bpy", "bmesh", "mathutils", "numpy"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"Forbidden imports in mapshaders.py: {imported & forbidden}"


def test_parse_glass_vmat():
    spec = mapshaders.parse_vmat_shader("cs_office_glass_01", GLASS_VMAT)
    assert spec is not None
    assert spec.kind == "glass"
    assert spec.shader == "csgo_glass.vfx"
    assert spec.glass_tint == pytest.approx((0.85, 0.94, 0.98))
    assert spec.glass_transmission == pytest.approx(0.92)
    assert spec.glass_roughness == pytest.approx(0.05)
    assert spec.glass_no_shadow is True


def test_parse_water_vmat():
    spec = mapshaders.parse_vmat_shader("anubis_water_canal", WATER_VMAT)
    assert spec is not None
    assert spec.kind == "water"
    assert spec.shader == "csgo_water_fancy.vfx"
    assert spec.water_fog_color == pytest.approx((0.004, 0.416, 0.502))
    assert spec.water_decay_color == pytest.approx((0.596, 0.812, 0.827))
    assert spec.water_ripple_strength == pytest.approx(0.72)
    assert spec.water_decay_strength == pytest.approx(12.5)


def test_parse_snow_vmat():
    spec = mapshaders.parse_vmat_shader("snow_footsteps_1", SNOW_VMAT)
    assert spec is not None
    assert spec.kind == "snow"
    assert spec.snow_glint == pytest.approx(1.0)


def test_parse_tint_and_uv2_detail_vmat():
    spec = mapshaders.parse_vmat_shader("plaster_warm", TINT_UV2_VMAT)
    assert spec is not None
    assert spec.kind == "tint"
    assert spec.color_tint == pytest.approx((0.92, 0.78, 0.62))
    assert spec.uv2_detail_blend == pytest.approx(0.4)
    assert spec.uv2_detail_scale == pytest.approx((6.0, 6.0))


def test_parse_plain_white_vmat_returns_none():
    assert mapshaders.parse_vmat_shader("plain_wall", PLAIN_VMAT) is None


@pytest.mark.parametrize(
    "name,expected_kind",
    [
        ("cs_office_glass_01", "glass"),
        ("inferno_glass_01.001", "glass"),
        ("nuke_glass_pane__nolm", "glass"),
        ("anubis_water_canal", "water"),
        ("anubis_water_coast", "water"),
        ("ancient_water_puddle", "water"),
        ("snow_footsteps_1", "snow"),
        ("cbble_snow_cover_blend", "snow"),
    ],
)
def test_classifier_matches_genuine_materials(name, expected_kind):
    spec = mapshaders.classify_material_name(name)
    assert spec is not None
    assert spec.kind == expected_kind


@pytest.mark.parametrize(
    "name",
    [
        "anubis_window_frame",
        "dust_window_bars_metal_01",
        "dust_vehicle_glass_opaque_color",
        "glass_stained_inferno_01",
        "glass_bottle_green",
        "water_bottle_plastic",
        "water_tank_rusty",
        "water_heater_01",
        "water_pipe_metal",
        "water_tower_concrete",
        "water_cooler_office",
        "snowball_icon",
    ],
)
def test_classifier_excludes_non_glass_and_non_water_props(name):
    assert mapshaders.classify_material_name(name) is None


def test_serialization_roundtrip():
    original = mapshaders.MapMaterialShader(
        name="anubis_water_canal",
        shader="csgo_water_fancy.vfx",
        kind="water",
        water_fog_color=(0.004, 0.416, 0.502),
        water_decay_color=(0.596, 0.812, 0.827),
        water_ripple_strength=0.68,
        water_decay_strength=11.0,
        color_tint=(0.9, 0.8, 0.7),
        uv2_detail_blend=0.3,
        uv2_detail_scale=(5.0, 5.0),
    )
    restored = mapshaders.MapMaterialShader.from_dict(original.as_dict())
    assert restored == original
