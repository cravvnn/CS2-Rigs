"""Baked map lightmap metadata, vertex-layout masks and live state math. No Blender."""

import pytest

from core import maplightmaps, maplive
from core.converter import Converter, ConverterError

WORLD_DUMP = r'''
[1/1] maps/de_dust2/world.vwrld_c
	Resource Type: World [Version 1] [Header Version: 12]
	File Size: 1961 bytes


--- Resource Blocks: Count 3 ---
	-- Block: RERL  Size: 323    bytes [Offset:     52]
	-- Block: RED2  Size: 555    bytes [Offset:    384]
	-- Block: DATA  Size: 1017   bytes [Offset:    944]


--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_builderParams =
	{
		m_bakedLightingInfo =
		{
			m_nLightmapVersionNumber = 0
			m_nLightmapGameVersionNumber = 0
			m_vLightmapUvScale = [ 1.0, 1.0 ]
			m_bHasLightmaps = false
			m_bSHLightmaps = false
			m_lightMaps = [  ]
		}
	}
	m_worldLightingInfo =
	{
		m_nLightmapVersionNumber = 8
		m_nLightmapGameVersionNumber = 2
		m_vLightmapUvScale = [ 1.14284, 1.14284 ]
		m_bHasLightmaps = true
		m_bSHLightmaps = false
		m_lightMaps =
		[
			resource:"maps/de_dust2/lightmaps/direct_light_shadows.vtex",
			resource:"maps/de_dust2/lightmaps/irradiance.vtex",
			resource:"maps/de_dust2/lightmaps/debug_chart_color.vtex",
			resource:"maps/de_dust2/lightmaps/directional_irradiance.vtex",
		]
	}
}
'''

BUILDER_ONLY_DUMP = r'''
--- Data for block "DATA" ---
<!-- kv3 -->
{
	m_builderParams =
	{
		m_bakedLightingInfo =
		{
			m_nLightmapVersionNumber = 6
			m_nLightmapGameVersionNumber = 1
			m_vLightmapUvScale = [ 1.05, 1.05 ]
			m_bHasLightmaps = false
			m_bSHLightmaps = true
			m_lightMaps = [ ]
		}
	}
}
'''

CTRL_DUMP = r'''
[1/3] maps/de_dust2/worldnodes/n0_lr0_agg_merge_hr_dust_sand_02_0.vmdl_c
	Resource Type: Model [Version 1] [Header Version: 12]


--- Data for block "CTRL" ---
<!-- kv3 -->
{
	embedded_meshes =
	[
		{
			m_Name = "meshset_0"
			m_vertexBuffers =
			[
				{
					m_inputLayoutFields =
					[
						{
							m_pSemanticName = "POSITION"
							m_nSemanticIndex = 0
						},
						{
							m_pSemanticName = "TEXCOORD"
							m_nSemanticIndex = 0
						},
						{
							m_pSemanticName = "texcoord"
							m_nSemanticIndex = 3
						},
						{
							m_pSemanticName = "NORMAL"
							m_nSemanticIndex = 0
						},
						{
							m_pSemanticName = "TEXCOORD"
							m_nSemanticIndex = 4
						},
					]
				},
			]
		},
	]
}

[2/3] maps/de_dust2/worldnodes/n0_lr0_agg_merge_dust_wall_braces_color_1.vmdl_c
	Resource Type: Model [Version 1] [Header Version: 12]


--- Data for block "CTRL" ---
<!-- kv3 -->
{
	embedded_meshes =
	[
		{
			m_Name = "meshset_0"
			m_vertexBuffers =
			[
				{
					m_inputLayoutFields =
					[
						{
							m_pSemanticName = "TEXCOORD"
							m_nSemanticIndex = 0
						},
						{
							m_pSemanticName = "TEXCOORD"
							m_nSemanticIndex = 1
						},
					]
				},
			]
		},
	]
}

[3/3] maps/de_dust2/worldnodes/n0_lr0_agg_merge_dust_mudbrick_tower_02_edges_0.vmdl_c
	Resource Type: Model [Version 1] [Header Version: 12]

--- Resource Blocks: Count 1 ---
	-- Block: DATA  Size: 12 bytes [Offset: 1]

--- Data for block "DATA" ---
<!-- kv3 -->
{ m_unrelated = true }
'''


def test_world_lighting_parses_the_real_lightmap_block_and_ignores_builder_defaults():
    world = maplightmaps.parse_world_lighting(WORLD_DUMP)
    assert world is not None
    assert world.version == 8
    assert world.game_version == 2
    assert world.uv_scale == pytest.approx((1.14284, 1.14284))
    assert world.has_lightmaps is True
    assert world.sh_lightmaps is False
    assert world.lightmaps == (
        "maps/de_dust2/lightmaps/direct_light_shadows.vtex",
        "maps/de_dust2/lightmaps/irradiance.vtex",
        "maps/de_dust2/lightmaps/debug_chart_color.vtex",
        "maps/de_dust2/lightmaps/directional_irradiance.vtex",
    )
    assert world.irradiance_resource == "maps/de_dust2/lightmaps/irradiance.vtex"
    assert maplightmaps.irradiance_resource_path("de_dust2", world) == "maps/de_dust2/lightmaps/irradiance.vtex"


def test_world_lighting_falls_back_to_builder_info_and_rejects_missing_blocks():
    world = maplightmaps.parse_world_lighting(BUILDER_ONLY_DUMP)
    assert world is not None
    assert world.version == 6
    assert world.game_version == 1
    assert world.uv_scale == pytest.approx((1.05, 1.05))
    assert world.has_lightmaps is False
    assert world.sh_lightmaps is True
    assert world.irradiance_resource is None
    assert maplightmaps.irradiance_resource_path("de_custom", world) == "maps/de_custom/lightmaps/irradiance.vtex"
    assert maplightmaps.parse_world_lighting("not a dump") is None
    assert maplightmaps.parse_world_lighting("{ not kv3") is None


def test_ctrl_dump_reports_texcoord_semantic_indices_per_model():
    layouts = maplightmaps.parse_ctrl_dump(CTRL_DUMP)
    assert layouts == {
        "n0_lr0_agg_merge_hr_dust_sand_02_0": (0, 3, 4),
        "n0_lr0_agg_merge_dust_wall_braces_color_1": (0, 1),
    }
    assert maplightmaps.lightmap_uv_index((0, 3, 4)) == 1
    assert maplightmaps.lightmap_uv_index((0, 1, 3, 4)) == 2
    assert maplightmaps.lightmap_uv_index((0, 1)) is None
    models = maplightmaps.models_from_layouts(layouts)
    assert models == {
        "n0_lr0_agg_merge_hr_dust_sand_02_0": 1,
        "n0_lr0_agg_merge_dust_wall_braces_color_1": -1,
    }


def test_object_names_map_to_worldnode_models_through_fragments_meshsets_and_duplicates():
    assert (
        maplightmaps.object_model_name("n0_lr0_agg_merge_hr_dust_sand_02_0_fragment12")
        == "n0_lr0_agg_merge_hr_dust_sand_02_0"
    )
    assert maplightmaps.object_model_name("n0_lr0_agg_merge_dust_wall_braces_color_1_fragment2.001") == (
        "n0_lr0_agg_merge_dust_wall_braces_color_1"
    )
    assert maplightmaps.object_model_name("n0_lr0_c0_s_cb_nomerge14_dust_001.meshset_0") == (
        "n0_lr0_c0_s_cb_nomerge14_dust_001"
    )
    assert maplightmaps.object_model_name("n0_lr0_c0_s_cb_nomerge14_dust_001.meshset_0.001") == (
        "n0_lr0_c0_s_cb_nomerge14_dust_001"
    )


def test_the_ctrl_mask_separates_lightmapped_meshes_false_positives_and_unknowns():
    models = {
        "n0_lr0_agg_merge_hr_dust_sand_02_0": 1,
        "n0_lr0_agg_merge_dust_wall_braces_color_1": -1,
        "n0_lr0_agg_merge_dust_mudbrick_tower_02_edges_0": 2,
    }
    assert maplightmaps.classify_mesh(
        "n0_lr0_agg_merge_hr_dust_sand_02_0_fragment1", 2, models
    ) == ("lightmapped", 1)
    assert maplightmaps.classify_mesh(
        "n0_lr0_agg_merge_dust_mudbrick_tower_02_edges_0_fragment1", 3, models
    ) == ("lightmapped", 2)
    # The 17 false positives: a second material UV (UVMap.001) but no lightmap UV.
    assert maplightmaps.classify_mesh(
        "n0_lr0_agg_merge_dust_wall_braces_color_1_fragment2", 2, models
    ) == ("unlightmapped", None)
    assert maplightmaps.classify_mesh("some_other_model_fragment1", 2, models) == ("unknown", None)
    assert maplightmaps.classify_mesh(
        "n0_lr0_agg_merge_hr_dust_sand_02_0_fragment1", 1, models
    ) == ("mismatch", None)
    assert maplightmaps.mask_stats(["lightmapped", "lightmapped", "unknown"]) == {
        "lightmapped": 2,
        "unlightmapped": 0,
        "unknown": 1,
        "mismatch": 0,
    }


def test_resolution_flag_and_manifest_round_trip():
    assert maplightmaps.resolution_from_flag(False) == 4096
    assert maplightmaps.resolution_from_flag(True) == 8192
    assert maplightmaps.DEFAULT_LIGHTMAP_RES == 4096
    assert maplightmaps.LIGHTMAP_8K_RES == 8192
    manifest = maplightmaps.LightmapManifest(
        map_name="de_dust2",
        world=maplightmaps.parse_world_lighting(WORLD_DUMP),
        irradiance="C:/tmp/irradiance.exr",
        directional="C:/tmp/directional_irradiance.png",
        models={"n0_lr0_a": 1, "n0_lr0_b": -1},
        res=8192,
    )
    data = manifest.as_dict()
    assert data["version"] == maplightmaps.LIGHTMAP_MANIFEST_VERSION
    assert data["res"] == 8192
    assert data["directional"] == "C:/tmp/directional_irradiance.png"
    assert data["world"]["version"] == 8
    assert data["models"] == {"n0_lr0_a": 1, "n0_lr0_b": -1}
    back = maplightmaps.LightmapManifest.from_dict(data)
    assert back == manifest
    assert maplightmaps.LightmapManifest.from_dict(None) is None


def test_manifest_contract_names_are_stable():
    assert maplightmaps.LIGHTMAP_GROUP_NAME == "CS2_Live_Lightmap"
    assert maplightmaps.LIGHTMAP_ATTR == "cs2_lightmap"
    assert maplightmaps.LIGHTMAP_UV == "CS2_Lightmap"
    assert maplightmaps.LIGHTMAP_OBJECT_PROP == "cs2rig_has_lightmap"
    assert maplightmaps.LIGHTMAP_RES_PROP == "cs2rig_lightmap_res"
    assert maplightmaps.LIGHTMAP_READY_PROP == "cs2rig_lightmap_ready"
    assert maplightmaps.NOLM_MATERIAL_SUFFIX == "__nolm"


class FakeConverter:
    def __init__(
        self,
        *,
        world=WORLD_DUMP,
        ctrl=CTRL_DUMP,
        fail_export=False,
        fail_ctrl=False,
        empty_export=False,
        fail_directional=False,
    ):
        self.world = world
        self.ctrl = ctrl
        self.fail_export = fail_export
        self.fail_ctrl = fail_ctrl
        self.empty_export = empty_export
        self.fail_directional = fail_directional
        self.exported = []

    def dump_block(self, package, path, block):
        assert path == "maps/de_test/world.vwrld_c" and block == "DATA"
        return self.world.replace("de_dust2", "de_test")

    def dump_folder_block(self, package, folder, extension, block):
        assert folder == "maps/de_test/worldnodes/" and extension == "vmdl_c" and block == "CTRL"
        if self.fail_ctrl:
            raise ConverterError("no worldnodes")
        return self.ctrl

    def export_texture(self, package, path, out_dir, suffix=".png", raw=False):
        self.exported.append((path, suffix))
        if self.fail_export:
            raise ConverterError("missing irradiance")
        if self.fail_directional and "directional_irradiance" in path:
            raise ConverterError("missing directional")
        stem = path.replace("\\", "/").rsplit("/", 1)[-1].removesuffix("_c").rsplit(".", 1)[0]
        result = out_dir / "maps" / "de_test" / "lightmaps" / f"{stem}{suffix}"
        result.parent.mkdir(parents=True, exist_ok=True)
        if not self.empty_export:
            result.write_bytes(b"exr")
        return result


def test_extract_writes_manifest_and_exports_irradiance_once(tmp_path):
    converter = FakeConverter()
    manifest = maplightmaps.extract(converter, "de_test.vpk", "de_test", tmp_path, res=8192)
    assert manifest is not None
    assert manifest.map_name == "de_test"
    assert manifest.res == 8192
    assert manifest.world.version == 8
    assert manifest.models["n0_lr0_agg_merge_hr_dust_sand_02_0"] == 1
    assert manifest.models["n0_lr0_agg_merge_dust_wall_braces_color_1"] == -1
    assert converter.exported == [
        ("maps/de_test/lightmaps/irradiance.vtex_c", ".exr"),
        ("maps/de_test/lightmaps/directional_irradiance.vtex_c", ".png"),
    ]
    assert (tmp_path / "maps" / "de_test" / "lightmaps" / "irradiance.exr").is_file()
    assert manifest.directional == str(tmp_path / "maps" / "de_test" / "lightmaps" / "directional_irradiance.png")
    assert maplightmaps.directional_resource_path("de_test", manifest.world) == (
        "maps/de_test/lightmaps/directional_irradiance.vtex"
    )
    assert maplightmaps.directional_image_name("de_test") == "CS2 Lightmap de_test directional"


def test_extract_keeps_irradiance_when_directional_export_fails(tmp_path):
    converter = FakeConverter(fail_directional=True)
    manifest = maplightmaps.extract(converter, "de_test.vpk", "de_test", tmp_path)
    assert manifest is not None
    assert manifest.directional == ""
    assert (tmp_path / "maps" / "de_test" / "lightmaps" / "irradiance.exr").is_file()

    no_directional = WORLD_DUMP.replace(
        '\t\t\tresource:"maps/de_dust2/lightmaps/directional_irradiance.vtex",\n', ""
    )
    world = maplightmaps.parse_world_lighting(no_directional)
    assert world is not None and world.directional_resource is None
    assert maplightmaps.directional_resource_path("de_dust2", world) == (
        "maps/de_dust2/lightmaps/directional_irradiance.vtex"
    )


def test_extract_is_tolerant_of_missing_lightmaps_and_converter_failures(tmp_path):
    no_lightmaps = FakeConverter(world=BUILDER_ONLY_DUMP.replace("de_dust2", "de_test"))
    assert maplightmaps.extract(no_lightmaps, "de_test.vpk", "de_test", tmp_path) is None
    assert no_lightmaps.exported == []  # skipped the 30 s export

    assert maplightmaps.extract(FakeConverter(fail_ctrl=True), "de_test.vpk", "de_test", tmp_path) is None
    assert maplightmaps.extract(FakeConverter(fail_export=True), "de_test.vpk", "de_test", tmp_path) is None
    assert maplightmaps.extract(FakeConverter(empty_export=True), "de_test.vpk", "de_test", tmp_path) is None


def test_converter_dump_folder_block_passes_the_block_and_dump_folder_uses_data():
    converter = Converter("C:/tools/Source2Viewer-CLI.exe")
    calls = []

    def fake_run(args, timeout):
        calls.append((args, timeout))
        return "dump"

    converter._run = fake_run
    assert converter.dump_folder_block("de_test.vpk", "maps/de_test/worldnodes/", "vmdl_c", "CTRL") == "dump"
    assert calls[0][0] == [
        "-i",
        "de_test.vpk",
        "-f",
        "maps/de_test/worldnodes/",
        "-e",
        "vmdl_c",
        "-b",
        "CTRL",
    ]
    assert calls[0][1] == 600
    assert converter.dump_folder("de_test.vpk", "maps/de_test/worldnodes/", "vmdl_c") == "dump"
    assert calls[1][0][-1] == "DATA"


# ---------------------------------------------------------------------------
# Live lightmap state and time-of-day preset interaction
# ---------------------------------------------------------------------------


def test_default_state_has_lightmaps_off_and_lightmap_value_follows_toggle_and_strength():
    state = maplive.default_state()
    assert state["lightmap_on"] is False
    assert state["lightmap_strength"] == 1.0
    assert maplive.lightmap_value(state) == 0.0
    state["lightmap_on"] = True
    assert maplive.lightmap_value(state) == 1.0
    state["lightmap_strength"] = 1.75
    assert maplive.lightmap_value(state) == pytest.approx(1.75)
    state["lightmap_strength"] = -2.0
    assert maplive.lightmap_value(state) == 0.0
    assert maplive.lightmap_value({"lightmap_on": True, "lightmap_strength": "bad"}) == 1.0
    assert maplive.lightmap_value(None) == 0.0


def test_night_preset_turns_lightmaps_off_and_default_restores_them():
    assert maplive.PRESETS["night"].lightmap == 0.0
    assert maplive.PRESETS["default"].lightmap == 1.0
    assert maplive.PRESETS["golden"].lightmap == 1.0
    assert maplive.PRESETS["overcast"].lightmap == 1.0

    current = maplive.default_state(35.0)
    current["lightmap_on"] = True
    current["lightmap_strength"] = 1.4
    night = maplive.preset_state("night", 35.0, (0.3, 0.4, 0.5), current)
    assert night["preset"] == "night"
    assert night["lightmap_on"] is False
    assert night["lightmap_strength"] == pytest.approx(1.4)
    assert night["_lightmap_restore_on"] is True
    assert maplive.lightmap_value(night) == 0.0

    restored = maplive.preset_state("default", 35.0, (0.3, 0.4, 0.5), night)
    assert restored["preset"] == "default"
    assert restored["lightmap_on"] is True
    assert restored["lightmap_strength"] == pytest.approx(1.4)
    assert "_lightmap_restore_on" not in restored
    assert maplive.lightmap_value(restored) == pytest.approx(1.4)

    # A map whose lightmaps were already off stays off through Night and Default.
    off = maplive.default_state(35.0)
    assert maplive.preset_state("night", 35.0, None, off)["lightmap_on"] is False
    assert maplive.preset_state("default", 35.0, None, off)["lightmap_on"] is False

    # Golden Hour carries the lightmap state through unchanged.
    golden = maplive.preset_state("golden", 35.0, None, current)
    assert golden["lightmap_on"] is True
    assert golden["lightmap_strength"] == pytest.approx(1.4)
    assert "_lightmap_restore_on" not in golden
