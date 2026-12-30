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


def test_parse_real_cs2_m_value_vector_params():
    """Compiled CS2 .vmat_c DATA blocks store vector params under `m_value`, not `m_vValue`."""
    real_water = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/anubis/anubis_water_canal.vmat"
	m_shaderName = "csgo_water_fancy.vfx"
	m_vectorParams =
	[
		{
			m_name = "g_vWaterDecayColor"
			m_value = [ 0.439216, 0.878431, 0.956863, 1.0 ]
		},
		{
			m_name = "g_vWaterFogColor"
			m_value = [ 0.737255, 0.709804, 0.521569, 1.0 ]
		},
	]
}
'''
    water = mapshaders.parse_vmat_shader("anubis_water_canal", real_water)
    assert water is not None and water.kind == "water"
    assert water.water_fog_color == pytest.approx((0.737255, 0.709804, 0.521569))
    assert water.water_decay_color == pytest.approx((0.439216, 0.878431, 0.956863))

    real_glass = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/cs_office/cs_office_glass_01.vmat"
	m_shaderName = "csgo_glass.vfx"
	m_vectorParams =
	[
		{
			m_name = "GlassMaskColor"
			m_value = [ 0.921569, 0.921569, 0.980392, 0.0 ]
		},
		{
			m_name = "GlassMaskTransmission"
			m_value = [ 0.988, 0.988, 0.988, 0.0 ]
		},
	]
}
'''
    glass = mapshaders.parse_vmat_shader("cs_office_glass_01", real_glass)
    assert glass is not None and glass.kind == "glass"
    assert glass.glass_tint == pytest.approx((0.921569, 0.921569, 0.980392))
    assert glass.glass_transmission == pytest.approx(0.98)


def test_map_folder_aliases_and_candidate_tier_balancing():
    from core.vpk import PackageEntry

    assert "cs_office" in mapshaders._map_folder_hints(Path("cs_office.vpk"))
    assert "de_dust" in mapshaders._map_folder_hints(Path("de_dust2.vpk"))
    assert "dust_massive" in mapshaders._map_folder_hints(Path("de_dust2.vpk"))
    assert "anubis" in mapshaders._map_folder_hints(Path("de_anubis.vpk"))

    entries = [
        PackageEntry(f"materials/glass/global_glass_{i:03d}.vmat_c", 0)
        for i in range(150)
    ] + [
        PackageEntry("materials/cs_office/cs_office_glass_01.vmat_c", 0),
        PackageEntry("materials/cs_office/office_plaster_wall.vmat_c", 0),
        PackageEntry("materials/cs_office/office_carpet_blue.vmat_c", 0),
    ]
    selected = mapshaders._select_candidate_vmats(
        entries,
        wanted_stems=None,
        map_hints=mapshaders._map_folder_hints(Path("cs_office.vpk")),
        limit=100,
    )
    assert selected[0] == "materials/cs_office/cs_office_glass_01.vmat_c"
    assert "materials/cs_office/office_plaster_wall.vmat_c" in selected
    assert "materials/cs_office/office_carpet_blue.vmat_c" in selected
    assert any(p.startswith("materials/glass/global_glass_") for p in selected)


def test_parse_environment_blend_vmat_extracts_layer2_textures():
    blend_vmat = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/de_inferno/brick/inferno_brick_03_paint_blend.vmat"
	m_shaderName = "csgo_environment_blend.vfx"
	m_vectorParams =
	[
		{
			m_name = "g_vTexCoordScale2"
			m_value = [ 2.0, 2.0, 0.0, 0.0 ]
		},
	]
	m_textureParams =
	[
		{
			m_name = "g_tColor1"
			m_pValue = resource:"materials/de_inferno/plaster/inferno_plaster_hotel_01_color.vtex"
		},
		{
			m_name = "g_tColor2"
			m_pValue = resource:"materials/de_inferno/plaster/inferno_plaster_07b_color.vtex"
		},
		{
			m_name = "g_tNormal2"
			m_pValue = resource:"materials/de_inferno/plaster/inferno_plaster_07b_normal.vtex"
		},
	]
}
'''
    spec = mapshaders.parse_vmat_shader("inferno_brick_03_paint_blend", blend_vmat)
    assert spec is not None
    assert spec.kind == "blend"
    assert spec.blend_color2 == "materials/de_inferno/plaster/inferno_plaster_07b_color.vtex"
    assert spec.blend_normal2 == "materials/de_inferno/plaster/inferno_plaster_07b_normal.vtex"
    assert spec.blend_scale2 == pytest.approx((2.0, 2.0))
    restored = mapshaders.MapMaterialShader.from_dict(spec.as_dict())
    assert restored == spec


def test_parse_parallax_and_lit_opaque_windows_never_become_transparent_glass():
    parallax_vmat = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "models/de_inferno/inferno_apartment_windows_01/inferno_apartment_windows_01_glass_sun.vmat"
	m_shaderName = "csgo_simple_3layer_parallax.vfx"
	m_floatParams =
	[
		{
			m_name = "g_flLayer1EmissiveLevel"
			m_flValue = 8.0
		},
	]
}
'''
    spec = mapshaders.parse_vmat_shader("inferno_apartment_windows_01_glass_sun", parallax_vmat)
    assert spec is not None
    assert spec.kind == "opaque_window"
    assert spec.emissive_clamp == pytest.approx(0.35)

    # Fallback name classifier also excludes parallax/apartment windows.
    assert mapshaders.classify_material_name("italy_windows_glass_01a") is None
    assert mapshaders.classify_material_name("inferno_apartment_windows_01_glass") is None
    assert mapshaders.classify_material_name("trike_glass") is None


def test_inferno_glass_remap_keeps_clear_transmission():
    inferno_glass = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/de_inferno/glass/inferno_glass_01.vmat"
	m_shaderName = "csgo_glass.vfx"
	m_vectorParams =
	[
		{
			m_name = "g_flTranslucencyRemap"
			m_value = [ 0.3, 1.0, 0.0, 0.0 ]
		},
		{
			m_name = "GlassMaskTransmission"
			m_value = [ 0.342, 0.342, 0.342, 0.0 ]
		},
		{
			m_name = "GlassTintColor"
			m_value = [ 1.0, 1.0, 1.0, 0.0 ]
		},
	]
}
'''
    spec = mapshaders.parse_vmat_shader("inferno_glass_01", inferno_glass)
    assert spec is not None
    assert spec.kind == "glass"
    assert spec.glass_transmission >= 0.80


def test_extract_map_shaders_reads_workshop_extra_packages_and_blend_textures(tmp_path):
    import struct

    from core import vpk

    def _write_vpk(path: Path, entries: dict[str, bytes]) -> Path:
        grouped: dict[str, dict[str, list[tuple[str, bytes]]]] = {}
        for rel, payload in entries.items():
            norm = rel.replace("\\", "/").strip("/")
            folder, sep, filename = norm.rpartition("/")
            folder_key = folder if sep else " "
            stem, dot, ext = filename.rpartition(".")
            ext_key = ext if (dot and stem) else " "
            stem_key = stem if (dot and stem) else filename
            grouped.setdefault(ext_key, {}).setdefault(folder_key, []).append((stem_key, payload))
        tree = bytearray()
        data = bytearray()
        for ext, folders in grouped.items():
            tree.extend(ext.encode("utf-8") + b"\x00")
            for folder, files in folders.items():
                tree.extend(folder.encode("utf-8") + b"\x00")
                for stem, payload in files:
                    tree.extend(stem.encode("utf-8") + b"\x00")
                    offset = len(data)
                    data.extend(payload)
                    tree.extend(
                        struct.pack(
                            "<IHHIIH", 0, 0, vpk.VPK_INLINE_ARCHIVE, offset, len(payload), vpk.VPK_ENTRY_TERMINATOR
                        )
                    )
                tree.append(0)
            tree.append(0)
        tree.append(0)
        header = struct.pack("<IIIIIII", vpk.VPK_MAGIC, 2, len(tree), len(data), 0, 0, 0)
        path.write_bytes(header + bytes(tree) + bytes(data))
        return path

    outer_ws = _write_vpk(
        tmp_path / "3221491619_dir.vpk",
        {
            "materials/custom_folder/alpine_snow_blend.vmat_c": b"vmat",
            "materials/custom_folder/alpine_layer2_color.vtex_c": b"vtex",
        },
    )
    nested_map = _write_vpk(tmp_path / "cs_alpine.vpk", {"maps/cs_alpine/world.vwrld_c": b"w"})
    main_pkg = _write_vpk(tmp_path / "pak01_dir.vpk", {"materials/concrete/plain.vmat_c": b"v"})

    blend_dump = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/custom_folder/alpine_snow_blend.vmat"
	m_shaderName = "csgo_environment_blend.vfx"
	m_textureParams =
	[
		{
			m_name = "g_tColor2"
			m_pValue = resource:"materials/custom_folder/alpine_layer2_color.vtex"
		},
	]
}
'''

    class StubConverter:
        def dump_block(self, package, path, block):
            if Path(package) == outer_ws and path.endswith("alpine_snow_blend.vmat_c"):
                return blend_dump
            return ""

        def export_texture(self, package, path, out_dir, suffix=".png"):
            out = Path(out_dir) / (Path(path).stem + suffix)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"png")
            return out

    blend_dir = tmp_path / "blend_textures"
    found = mapshaders.extract_map_shaders(
        StubConverter(),
        main_pkg,
        nested_map,
        blend_dir=blend_dir,
        extra_packages=(outer_ws,),
    )
    assert "alpine_snow_blend" in found
    spec = found["alpine_snow_blend"]
    assert spec["kind"] == "blend"
    assert spec.get("blend_color2_file") and Path(spec["blend_color2_file"]).is_file()

