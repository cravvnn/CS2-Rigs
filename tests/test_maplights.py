"""The sky and lights a map's entity lump carries, without Blender."""

import math
from pathlib import Path

import pytest

from core import maplights
from core.converter import ConverterError

ENTITY_LUMP = r'''
[1/1] maps/de_dust2/entities/default_ents.vents_c
	Resource Type: EntityLump [Version 1] [Header Version: 12]
	File Size: 45073 bytes


--- Resource Blocks: Count 2 ---
	-- Block: RED2  Size: 1409   bytes [Offset:     48]
	-- Block: DATA  Size: 43601  bytes [Offset:   1472]


--- Data for block "RED2" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_WeakReferenceList = [ ]
}


--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_name = "default_ents"
	m_childLumps = [  ]
	m_entityKeyValues =
	[
		{
			m_connections = [  ]
			m_keyValuesData = #[  ]
			keyValues3Data =
			{
				version = 1
				values =
				{
					brightnessscale = 1.0
					tint_color = [ 255, 255, 255 ]
					skyname = resource_name:"materials/skybox/sky_de_dust2.vmat"
					targetname = "[PR#]dust_sky"
					classname = "env_sky"
					origin = [ -2020.054321, -711.039795, 173.413345 ]
					angles = [ 0.0, 0.0, 0.0 ]
				}
				attributes = { }
			}
		},
		{
			m_connections = [  ]
			m_keyValuesData = #[  ]
			keyValues3Data =
			{
				version = 1
				values =
				{
					brightnessscale = 1.0
					skyname = resource_name:"materials/skybox/sky_de_dust2_old.vmat"
					targetname = "[PR#]old_sky"
					classname = "env_sky"
					origin = [ 0.0, 0.0, 0.0 ]
					angles = [ 0.0, 180.0, 0.0 ]
				}
				attributes = { }
			}
		},
		{
			m_connections = [  ]
			m_keyValuesData = #[  ]
			keyValues3Data =
			{
				version = 1
				values =
				{
					brightness = 2.5
					brightnessscale = 1.0
					color = [ 255, 222, 189 ]
					angles = [ 50.0, 43.0, 0.0 ]
					origin = [ -1733.024414, 2222.490967, 72.0 ]
					angulardiameter = 0.25
					skyintensity = 0.960784
					skytexture = "[PR#]dust_sky"
					castshadows = "1"
					classname = "light_environment"
					pathNodes = """
[
	[
		0.0, 0.0, 0.0,
	],
]
"""
				}
				attributes = { }
			}
		},
		{
			m_connections = [  ]
			m_keyValuesData = #[  ]
			keyValues3Data =
			{
				version = 1
				values =
				{
					brightness = 0.261719
					brightnessscale = 1.0
					brightness_lumens = 300.0
					color = [ 247, 198, 130 ]
					colormode = "0"
					angles = "[ 27.992708, 132.955658, 81.811676 ]"
					origin = "[ -412.842834, 2289.02124, 146.230469 ]"
					size_params = [ 17.846497, 17.999924, 0.15 ]
					range = 816.190002
					castshadows = "2"
					classname = "light_rect"
				}
				attributes = { }
			}
		},
		{
			m_connections = [  ]
			m_keyValuesData = #[  ]
			keyValues3Data =
			{
				version = 1
				values =
				{
					brightness_lumens = 1200.0
					brightnessscale = 1.0
					color = [ 255, 255, 255 ]
					colormode = "1"
					colortemperature = 3000.0
					angles = [ 48.832253, 238.855881, -8.400896 ]
					origin = [ 1384.908691, 967.667236, 88.0 ]
					size_params = [ 37.482834, 37.482834, 0.007808 ]
					range = 154.156998
					soft_x = 0.681
					soft_y = 0.696
					castshadows = "0"
					classname = "light_barn"
				}
				attributes = { }
			}
		},
		{
			m_connections = [  ]
			m_keyValuesData = #[  ]
			keyValues3Data =
			{
				version = 1
				values =
				{
					enabled = false
					brightness_lumens = 5000.0
					angles = [ 0.0, 0.0, 0.0 ]
					origin = [ 0.0, 0.0, 0.0 ]
					classname = "light_omni2"
				}
				attributes = { }
			}
		},
	]
}
'''

MATERIAL_DUMP = r'''
[1/1] materials/skybox/sky_de_dust2.vmat_c
	Resource Type: Material [Version 1] [Header Version: 12]
	File Size: 2076 bytes


--- Resource Blocks: Count 4 ---
	-- Block: RERL  Size: 72     bytes [Offset:     64]
	-- Block: RED2  Size: 1099   bytes [Offset:    144]
	-- Block: DATA  Size: 526    bytes [Offset:   1248]
	-- Block: INSG  Size: 300    bytes [Offset:   1776]


--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/skybox/sky_de_dust2.vmat"
	m_shaderName = "sky.vfx"
	m_intParams = [  ]
	m_floatParams =
	[
		{
			m_name = "g_flBrightnessExposureBias"
			m_flValue = 0.765
		},
		{
			m_name = "g_flRenderOnlyExposureBias"
			m_flValue = 0.0
		},
	]
	m_vectorParams = [  ]
	m_textureParams =
	[
		{
			m_name = "g_tSkyTexture"
			m_pValue = resource:"materials/skybox/sky_de_dust2_exr_908a35ba.vtex"
		},
	]
	m_intAttributes = [  ]
	m_floatAttributes = [  ]
	m_stringAttributes = [  ]
}
'''


def entities():
    return maplights.parse_entities(ENTITY_LUMP)


def test_the_entity_lump_parses_through_a_triple_quoted_value():
    values = entities()
    assert len(values) == 6
    assert values[2]["classname"] == "light_environment"


def test_the_sun_points_at_the_env_sky_it_names():
    source = maplights.sky_source(entities())
    assert source is not None
    assert source["material"] == "materials/skybox/sky_de_dust2.vmat"
    assert source["yaw"] == 0.0
    assert source["skyintensity"] == pytest.approx(0.960784)


def test_the_sky_material_names_its_texture_and_exposure():
    found = maplights.material_sky(MATERIAL_DUMP)
    assert found == ("materials/skybox/sky_de_dust2_exr_908a35ba.vtex", pytest.approx(0.765))


def test_a_lamp_turns_lumens_into_watts_at_683_per_watt_with_the_display_gain():
    lights = maplights.lights_from_entities(entities())
    rect = next(light for light in lights if light.classname == "light_rect")
    assert rect.kind == "area"
    assert rect.energy == pytest.approx(300.0 / 683.0 * maplights.LIGHT_GAIN)
    assert rect.origin == pytest.approx((-412.842834, 2289.02124, 146.230469))
    assert rect.angles == pytest.approx((27.992708, 132.955658, 81.811676))
    assert rect.size == pytest.approx((17.846497 * 0.0254, 17.999924 * 0.0254), abs=1e-6)
    assert rect.cutoff == pytest.approx(816.190002 * 0.0254)
    assert rect.shadow is True


def test_a_barn_cone_follows_its_size_and_range_and_can_turn_shadows_off():
    lights = maplights.lights_from_entities(entities())
    barn = next(light for light in lights if light.classname == "light_barn")
    assert barn.kind == "spot"
    assert barn.energy == pytest.approx(1200.0 / 683.0 * maplights.LIGHT_GAIN)
    assert barn.spot_size == pytest.approx(math.degrees(2.0 * math.atan2(37.482834 * 0.5, 154.156998)), abs=1e-3)
    assert barn.spot_blend == pytest.approx(0.696)
    assert barn.shadow is False


def test_a_disabled_light_is_left_out():
    lights = maplights.lights_from_entities(entities())
    assert all(light.classname != "light_omni2" for light in lights)


def test_the_sun_keeps_the_gltf_exporter_brightness_and_direction():
    sun = next(light for light in maplights.lights_from_entities(entities()) if light.kind == "sun")
    assert sun.energy == pytest.approx(2.5)
    assert sun.angular_diameter == pytest.approx(0.25)
    x, y, z = maplights.blender_light_axes(sun.angles)
    # The old glTF sun's matrix for the same entity, in Blender's world axes.
    assert x == pytest.approx((-0.7313539, -0.68199825, 0.0), abs=1e-6)
    assert y == pytest.approx((0.522441, -0.5602496, 0.6427876), abs=1e-6)
    assert z == pytest.approx((-0.43837997, 0.47010514, 0.7660445), abs=1e-6)


def test_a_source_origin_becomes_blender_metres():
    assert maplights.blender_position((-1733.024414, 2222.490967, 72.0)) == pytest.approx(
        (2222.490967 * 0.0254, 1733.024414 * 0.0254, 72.0 * 0.0254)
    )


def test_the_sky_turns_a_quarter_and_follows_the_env_sky_yaw():
    assert maplights.sky_rotation(0.0) == pytest.approx(-90.0)
    assert maplights.sky_rotation(90.0) == pytest.approx(-180.0)
    assert maplights.sky_rotation(-90.0) == pytest.approx(0.0)
    source = {"material": "materials/skybox/sky.vmat", "tint": (1.0, 1.0, 1.0), "brightness": 1.0, "yaw": 0.0, "skyintensity": 0.960784}
    sky = maplights.make_sky(source, "materials/skybox/sky.vtex", "sky.exr", 0.765)
    assert sky.strength == pytest.approx(2.0**0.765 * 0.960784)
    assert sky.rotation == pytest.approx(-90.0)


def test_a_warmer_colour_temperature_is_redder_than_a_cool_one():
    warm = maplights.colour_temperature(3000.0)
    cool = maplights.colour_temperature(6600.0)
    assert warm[0] > warm[1] > warm[2]
    assert warm[2] < 0.3
    assert min(cool) > 0.9


def test_a_map_without_an_env_sky_has_no_sky():
    entities_ = [{"classname": "light_environment", "brightness": 2.0, "angles": [0.0, 0.0, 0.0]}]
    assert maplights.sky_source(entities_) is None
    assert len(maplights.lights_from_entities(entities_)) == 1


def test_a_disabled_sky_is_used_when_the_map_has_no_enabled_one():
    # de_ancient, de_anubis, de_vertigo and ar_shoots keep their only env_sky
    # disabled because a 3D skybox draws the visible sky, but it still names
    # the map's real lighting sky.
    entities_ = [
        {
            "classname": "env_sky",
            "skyname": "materials/skybox/sky_hr_aztec_02_lighting.vmat",
            "targetname": "[PR#]sky_lighting",
            "StartDisabled": True,
            "angles": [0.0, 65.0, 0.0],
        },
        {
            "classname": "light_environment",
            "skytexture": "[PR#]sky_lighting",
            "skyintensity": 2.5,
            "brightness": 3.8,
        },
    ]
    source = maplights.sky_source(entities_)
    assert source is not None
    assert source["material"] == "materials/skybox/sky_hr_aztec_02_lighting.vmat"
    assert source["yaw"] == 65.0
    assert source["skyintensity"] == pytest.approx(2.5)


def test_an_enabled_sky_wins_over_a_disabled_one():
    entities_ = [
        {"classname": "env_sky", "skyname": "materials/skybox/old.vmat", "targetname": "[PR#]old", "StartDisabled": True},
        {"classname": "env_sky", "skyname": "materials/skybox/live.vmat", "targetname": "[PR#]live"},
        {"classname": "light_environment", "skytexture": "[PR#]old"},
    ]
    source = maplights.sky_source(entities_)
    assert source["material"] == "materials/skybox/live.vmat"


def test_a_disabled_sky_falls_back_to_the_first_when_the_sun_names_no_target():
    entities_ = [
        {"classname": "env_sky", "skyname": "materials/skybox/first.vmat", "targetname": "[PR#]first", "StartDisabled": True},
        {"classname": "env_sky", "skyname": "materials/skybox/second.vmat", "targetname": "[PR#]second", "StartDisabled": True},
        {"classname": "light_environment", "skytexture": "[PR#]missing"},
    ]
    assert maplights.sky_source(entities_)["material"] == "materials/skybox/first.vmat"


LIVE_ENTITY_LUMP = r'''
[1/1] maps/de_mirage/entities/default_ents.vents_c
	Resource Type: EntityLump [Version 1] [Header Version: 12]
	File Size: 45073 bytes

--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_name = "default_ents"
	m_entityKeyValues =
	[
		{
			keyValues3Data =
			{
				version = 1
				values =
				{
					classname = "env_cubemap_fog"
					cubemapfogstartdistance = 512.0
					cubemapfogenddistance = 9000.0
					cubemapfogmaxopacity = 0.5
					cubemapfogfalloffexponent = 1.3
					StartDisabled = false
				}
				attributes = { }
			}
		},
		{
			keyValues3Data =
			{
				version = 1
				values =
				{
					classname = "prop_dynamic"
					model = resource_name:"models/props/de_inferno/hr_i/inferno_ceiling_fan/inferno_ceiling_fan.vmdl"
					IdleAnim = "idle"
					IdleAnimationLoopMode = "ANIM_LOOP_MODE_LOOPING"
					StartingAnim = ""
					StartingAnimationLoopMode = "ANIM_LOOP_MODE_NOT_LOOPING"
					origin = [ -1255.0, 737.0, 80.0 ]
					angles = [ 0.0, 0.0, 0.0 ]
					scales = [ 1.0, 1.0, 1.0 ]
					StartDisabled = false
				}
				attributes = { }
			}
		},
		{
			keyValues3Data =
			{
				version = 1
				values =
				{
					classname = "prop_dynamic"
					model = resource_name:"models/props/gg_vietnam/cloth03.vmdl"
					IdleAnim = "sway"
					IdleAnimationLoopMode = "ANIM_LOOP_MODE_LOOPING"
					origin = [ -1820.0, 645.249878, 24.90572 ]
					angles = [ 0.0, 270.0, 0.0 ]
				}
				attributes = { }
			}
		},
	]
}
'''

FAN_MODEL = "models/props/de_inferno/hr_i/inferno_ceiling_fan/inferno_ceiling_fan.vmdl"
CLOTH_MODEL = "models/props/gg_vietnam/cloth03.vmdl"


class PropConverter:
    """Only the converter calls `extract` makes for a map with fog and prop entities."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = []

    def dump(self, package, path):
        return LIVE_ENTITY_LUMP

    def export_animations(self, package, model, out_dir):
        self.calls.append((str(package), model, Path(out_dir).name))
        if model in self.fail:
            raise ConverterError(f"{model} is missing")
        result = Path(out_dir) / Path(model).with_suffix(".glb")
        result.parent.mkdir(parents=True, exist_ok=True)
        result.write_bytes(b"glb")
        return result


def test_extras_manifest_version_is_four_and_has_fog_prop_and_shader_keys():
    assert maplights.MANIFEST_VERSION == 4
    extras = maplights.Extras(sky=None, lights=[], entities=0, ignored=0)
    manifest = extras.as_dict()
    assert manifest["version"] == 4
    assert manifest["fog"] is None
    assert manifest["animated_props"] == []
    assert manifest["shaders"] is None


def test_extract_carries_fog_and_exports_animated_prop_clips(tmp_path):
    converter = PropConverter()
    extras = maplights.extract(
        converter,
        Path("de_mirage.vpk"),
        Path("pak01_dir.vpk"),
        "de_mirage",
        tmp_path / "sky",
    )
    assert extras.fog is not None
    assert extras.fog["source"] == "env_cubemap_fog"
    assert extras.fog["start"] == pytest.approx(13.0048)
    assert extras.fog["end"] == pytest.approx(228.6)
    assert extras.fog["color"] is None
    assert len(extras.animated_props) == 2
    assert [item["model"] for item in extras.animated_props] == [FAN_MODEL, CLOTH_MODEL]
    assert [item["clip"] for item in extras.animated_props] == ["idle", "sway"]
    fan_file = tmp_path / "props" / Path(FAN_MODEL).with_suffix(".glb")
    cloth_file = tmp_path / "props" / Path(CLOTH_MODEL).with_suffix(".glb")
    assert extras.animated_props[0]["file"] == str(fan_file)
    assert extras.animated_props[1]["file"] == str(cloth_file)
    assert fan_file.is_file() and cloth_file.is_file()
    assert extras.animated_props[0]["blender_origin"] == pytest.approx(
        (737.0 * 0.0254, 1255.0 * 0.0254, 80.0 * 0.0254), abs=1e-6
    )
    manifest = extras.as_dict()
    assert manifest["version"] == 4
    assert manifest["fog"] == extras.fog
    assert manifest["animated_props"] == extras.animated_props
    assert [call[0] for call in converter.calls] == ["pak01_dir.vpk", "pak01_dir.vpk"]


def test_extract_skips_a_prop_model_that_cannot_be_exported(tmp_path):
    converter = PropConverter(fail={CLOTH_MODEL})
    extras = maplights.extract(
        converter,
        Path("de_mirage.vpk"),
        Path("pak01_dir.vpk"),
        "de_mirage",
        tmp_path / "sky",
    )
    assert len(extras.animated_props) == 2
    assert Path(extras.animated_props[0]["file"]).is_file()
    assert extras.animated_props[1]["file"] == ""
    # Cloth is tried in both packages before giving up.
    cloth_calls = [call for call in converter.calls if call[1] == CLOTH_MODEL]
    assert [call[0] for call in cloth_calls] == ["pak01_dir.vpk", "de_mirage.vpk"]


def test_extract_with_props_false_keeps_fog_without_exporting_props(tmp_path):
    converter = PropConverter()
    extras = maplights.extract(
        converter,
        Path("de_mirage.vpk"),
        Path("pak01_dir.vpk"),
        "de_mirage",
        tmp_path / "sky",
        None,
        False,
    )
    assert extras.fog is not None
    assert extras.fog["source"] == "env_cubemap_fog"
    assert extras.animated_props == []
    assert converter.calls == []
    assert extras.as_dict()["animated_props"] == []


def test_exposure_from_entities_prefers_master_post_processing_volume():
    ents = [
        {"classname": "post_processing_volume", "master": False, "minexposure": 0.5, "maxexposure": 0.5},
        {
            "classname": "post_processing_volume",
            "master": True,
            "minexposure": 0.8,
            "maxexposure": 1.1,
            "postprocessing": "lighting/postprocessing/de_inferno_prefab/de_inferno_prefab.vpost",
        },
    ]
    exp = maplights.exposure_from_entities(ents)
    assert exp is not None
    assert exp["source"] == "post_processing_volume"
    assert exp["min_exposure"] == pytest.approx(0.8)
    assert exp["max_exposure"] == pytest.approx(1.1)
    assert exp["ev"] == pytest.approx(math.log2(math.sqrt(0.8 * 1.1)), abs=1e-3)

    # Fallback to env_tonemap_controller when no post_processing_volume exists.
    tm_exp = maplights.exposure_from_entities(
        [{"classname": "env_tonemap_controller", "minexposure": 0.7, "maxexposure": 1.0}]
    )
    assert tm_exp is not None and tm_exp["source"] == "env_tonemap_controller"


def test_sky_diffuse_and_exposure_calibration_tames_bright_maps():
    # Hot skies (de_inferno eff_mean=2.28, de_anubis eff_mean=5.91) get much lower diffuse fill
    # than neutral skies (de_dust2 eff_mean=0.56) so EEVEE never floods interiors.
    d_dust2 = maplights.calibrate_sky_diffuse_scale(0.562)
    d_inferno = maplights.calibrate_sky_diffuse_scale(2.279)
    d_anubis = maplights.calibrate_sky_diffuse_scale(5.909)
    assert maplights.SKY_DIFFUSE_SCALE_MIN <= d_anubis < d_inferno < d_dust2 <= maplights.SKY_DIFFUSE_SCALE_MAX
    assert d_inferno * 2.279 == pytest.approx(maplights.SKY_TARGET_DIFFUSE_LUMINANCE, abs=0.02)

    ev_indoor = maplights.calibrate_sky_exposure_ev(0.4, 0.0, {"ev": 0.0})
    ev_dust2 = maplights.calibrate_sky_exposure_ev(0.562, 2.5, {"ev": 0.0})
    ev_inferno = maplights.calibrate_sky_exposure_ev(2.279, 3.0, {"ev": -0.09})
    ev_anubis = maplights.calibrate_sky_exposure_ev(5.909, 6.35, {"ev": 0.16})
    assert ev_indoor == pytest.approx(0.0)
    assert ev_dust2 == pytest.approx(maplights.SKY_SUNLIT_EXPOSURE_EV)
    assert ev_inferno < ev_dust2
    assert ev_anubis < ev_inferno
    assert 0.65 <= maplights.calibrate_sky_camera_scale(ev_dust2) < 1.0
    assert maplights.calibrate_sky_camera_scale(0.0) == pytest.approx(1.0)


def test_cycles_diffuse_scale_is_gentler_than_eevee():
    d_dust2 = maplights.calibrate_sky_diffuse_scale(0.562)
    d_inferno = maplights.calibrate_sky_diffuse_scale(2.279)
    d_anubis = maplights.calibrate_sky_diffuse_scale(5.909)
    c_dust2 = maplights.calibrate_sky_cycles_diffuse_scale(d_dust2)
    c_inferno = maplights.calibrate_sky_cycles_diffuse_scale(d_inferno)
    c_anubis = maplights.calibrate_sky_cycles_diffuse_scale(d_anubis)
    assert maplights.SKY_CYCLES_DIFFUSE_SCALE_MIN <= c_anubis <= c_inferno <= c_dust2 <= maplights.SKY_CYCLES_DIFFUSE_SCALE_MAX
    assert c_inferno > d_inferno
    assert c_anubis > d_anubis


def test_extract_searches_extra_packages_for_workshop_sky_and_props(tmp_path):
    outer_ws = tmp_path / "3221491619_dir.vpk"
    nested_map = tmp_path / "cs_alpine.vpk"
    main_pkg = tmp_path / "pak01_dir.vpk"
    outer_ws.write_bytes(b"")
    nested_map.write_bytes(b"")
    main_pkg.write_bytes(b"")

    ws_ents = r'''
[1/1] maps/cs_alpine/entities/default_ents.vents_c
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_name = "default_ents"
	m_entityKeyValues =
	[
		{
			keyValues3Data =
			{
				version = 1
				values =
				{
					classname = "env_sky"
					skyname = resource_name:"materials/skybox/alpine_sky_01.vmat"
					targetname = "[PR#]alpine_sky"
					brightnessscale = 1.0
					angles = [ 0.0, 0.0, 0.0 ]
				}
				attributes = { }
			}
		},
		{
			keyValues3Data =
			{
				version = 1
				values =
				{
					classname = "prop_dynamic"
					model = resource_name:"models/alpine/custom_lift.vmdl"
					IdleAnim = "move"
					IdleAnimationLoopMode = "ANIM_LOOP_MODE_LOOPING"
					origin = [ 0.0, 0.0, 0.0 ]
				}
				attributes = { }
			}
		},
	]
}
'''
    ws_sky_vmat = r'''
--- Data for block "DATA" ---
<!-- kv3 encoding:text:version{e21c7f3c-8a33-41c5-9977-a76d3a32aa0d} format:generic:version{7412167c-06e9-4698-aff2-e63eb59037e7} -->
{
	m_materialName = "materials/skybox/alpine_sky_01.vmat"
	m_shaderName = "sky.vfx"
	m_floatParams = [ { m_name = "g_flBrightnessExposureBias" m_flValue = 0.0 } ]
	m_textureParams = [ { m_name = "g_tSkyTexture" m_pValue = resource:"materials/skybox/alpine_sky_01.vtex" } ]
}
'''

    class WorkshopConverter:
        def __init__(self):
            self.dump_calls = []
            self.tex_calls = []
            self.anim_calls = []

        def dump(self, package, path):
            self.dump_calls.append((Path(package).name, path))
            if Path(package) == nested_map and path.endswith("default_ents.vents_c"):
                return ws_ents
            if Path(package) == outer_ws and path == "materials/skybox/alpine_sky_01.vmat_c":
                return ws_sky_vmat
            raise ConverterError("not found")

        def export_texture(self, package, path, out_dir, suffix=".exr"):
            self.tex_calls.append((Path(package).name, path))
            if Path(package) == outer_ws and path == "materials/skybox/alpine_sky_01.vtex_c":
                out = Path(out_dir) / "alpine_sky_01.exr"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"exr")
                return out
            raise ConverterError("not found")

        def export_animations(self, package, model, out_dir):
            self.anim_calls.append((Path(package).name, model))
            if Path(package) == outer_ws and model == "models/alpine/custom_lift.vmdl":
                out = Path(out_dir) / "custom_lift.glb"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"glb")
                return out
            raise ConverterError("not found")

    conv = WorkshopConverter()
    extras = maplights.extract(
        conv,
        nested_map,
        main_pkg,
        "cs_alpine",
        tmp_path / "sky",
        probe_dir=None,
        props=True,
        shaders=False,
        extra_packages=(outer_ws,),
    )
    assert extras.sky is not None
    assert extras.sky.material == "materials/skybox/alpine_sky_01.vmat"
    assert extras.sky.texture == "materials/skybox/alpine_sky_01.vtex"
    assert Path(extras.sky.file).is_file()
    assert conv.dump_calls[1] == (outer_ws.name, "materials/skybox/alpine_sky_01.vmat_c")
    assert conv.tex_calls[0] == (outer_ws.name, "materials/skybox/alpine_sky_01.vtex_c")
    assert len(extras.animated_props) == 1
    assert Path(extras.animated_props[0]["file"]).is_file()
    assert conv.anim_calls[0] == (outer_ws.name, "models/alpine/custom_lift.vmdl")

