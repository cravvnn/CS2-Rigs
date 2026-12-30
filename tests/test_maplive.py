"""Live map environment maths: fog, animated props, sun/sky tokens and presets. No Blender."""

import math
from pathlib import Path

import pytest

from core import maplive


# ---------------------------------------------------------------------------
# Contract constants
# ---------------------------------------------------------------------------


def test_locked_contract_names_and_values():
    assert maplive.ANIMATED_SUFFIX == "_animated"
    assert maplive.ANIMATED_COLLECTION_PROP == "cs2rig_animated_collection"
    assert maplive.ANIMATED_COUNT_PROP == "cs2rig_animated_count"
    assert maplive.ANIMATED_PROPS_PROP == "cs2rig_animated_props"
    assert maplive.PROP_MODEL_PROP == "cs2rig_prop_model"
    assert maplive.PROP_CLIP_PROP == "cs2rig_prop_clip"
    assert maplive.PROP_LOOP_PROP == "cs2rig_prop_loop"
    assert maplive.FOG_PROP == "cs2rig_map_fog"
    assert maplive.FOG_CACHE_NAME == "fog.json"
    assert maplive.WETNESS_GROUP_NAME == "CS2_Live_Wetness"
    assert maplive.WETNESS_ATTR == "cs2_wetness"
    assert maplive.WETNESS_READY_PROP == "cs2rig_wetness_ready"
    assert maplive.WETNESS_MATERIAL_PROP == "cs2rig_wetness"
    assert maplive.ENV_ONLY_PROP == "cs2rig_env_only"
    assert maplive.LIVE_SKY_PREFIX == "CS2 Live Sky "
    assert maplive.LIVE_LIGHTS_SUFFIX == " Live Lights"
    assert maplive.LIVE_PROPS_SUFFIX == " Live Props"
    assert maplive.LIVE_FOG_GROUP_PREFIX == "CS2 Live Fog "
    assert maplive.LIVE_STATE_PROP == "cs2rig_live_state"
    assert maplive.LIVE_LAMP_SOURCE_PROP == "cs2rig_live_lamp_source"
    assert maplive.FOG_CACHE_VERSION == 1
    assert maplive.FOG_CLASSES == ("env_gradient_fog", "env_cubemap_fog")
    assert maplive.FOG_FALLBACK_COLOR == (0.58, 0.58, 0.56)
    assert maplive.FOG_DEFAULT == {"start": 10.0, "end": 250.0, "max_opacity": 0.5, "falloff": 1.0}
    assert maplive.PROP_CLASSES == ("prop_dynamic",)
    assert maplive.DEFAULT_MATCH_TOLERANCE == 0.08


# ---------------------------------------------------------------------------
# FogParams
# ---------------------------------------------------------------------------


def test_fog_depth_is_at_least_one_metre():
    fog = maplive.FogParams("env_cubemap_fog", 10.0, 250.0, 0.5, 1.3, None)
    assert fog.depth == pytest.approx(240.0)
    tight = maplive.FogParams("env_cubemap_fog", 10.0, 10.5, 0.5)
    assert tight.depth == 1.0


def test_fog_as_dict_and_from_dict_round_trip():
    fog = maplive.FogParams("env_gradient_fog", 3.81, 2540.0, 1.0, 1.0, (0.19, 0.39, 0.66))
    data = fog.as_dict()
    assert data == {
        "source": "env_gradient_fog",
        "start": 3.81,
        "end": 2540.0,
        "max_opacity": 1.0,
        "falloff": 1.0,
        "color": [0.19, 0.39, 0.66],
    }
    assert maplive.FogParams.from_dict(data) == fog
    cubemap = maplive.FogParams("env_cubemap_fog", 13.0, 228.6, 0.5, 1.3, None)
    assert maplive.FogParams.from_dict(cubemap.as_dict()) == cubemap
    assert maplive.FogParams.from_dict(cubemap.as_dict()).color is None


def test_fog_from_dict_rejects_bad_data_and_normalises_bounds():
    assert maplive.FogParams.from_dict(None) is None
    assert maplive.FogParams.from_dict({}) is None
    assert maplive.FogParams.from_dict({"source": "env_cubemap_fog", "start": "x", "end": 1, "max_opacity": 1}) is None
    assert maplive.FogParams.from_dict({"source": "env_cubemap_fog", "start": 0, "end": 1, "max_opacity": 1, "color": [1, 2]}) is None
    fixed = maplive.FogParams.from_dict(
        {"source": "env_gradient_fog", "start": -5, "end": -1, "max_opacity": 2, "falloff": 0.01, "color": [0.1, 0.2, 0.3]}
    )
    assert fixed.start == 0.0
    assert fixed.end == 1.0
    assert fixed.max_opacity == 1.0
    assert fixed.falloff == 0.25


# ---------------------------------------------------------------------------
# Fog entity parsing
# ---------------------------------------------------------------------------


def test_de_dust2_cubemap_fog_matches_the_game_entity():
    entities = [
        {
            "classname": "env_cubemap_fog",
            "cubemapfogstartdistance": 512.0,
            "cubemapfogenddistance": 9000.0,
            "cubemapfogmaxopacity": 0.5,
            "cubemapfogfalloffexponent": 1.3,
            "StartDisabled": "false",
        }
    ]
    fog = maplive.fog_from_entities(entities)
    assert fog is not None
    assert fog.source == "env_cubemap_fog"
    assert fog.start == pytest.approx(13.0048)
    assert fog.end == pytest.approx(228.6)
    assert fog.max_opacity == pytest.approx(0.5)
    assert fog.falloff == pytest.approx(1.3)
    assert fog.color is None


def test_de_mirage_cubemap_fog_matches_the_game_entity():
    entities = [
        {
            "classname": "env_cubemap_fog",
            "cubemapfogstartdistance": 384.0,
            "cubemapfogenddistance": 8000.0,
            "cubemapfogmaxopacity": 1.0,
            "cubemapfogfalloffexponent": 1.6,
        }
    ]
    fog = maplive.fog_from_entities(entities)
    assert fog.start == pytest.approx(9.7536)
    assert fog.end == pytest.approx(203.2)
    assert fog.max_opacity == pytest.approx(1.0)
    assert fog.falloff == pytest.approx(1.6)
    assert fog.color is None


def test_de_anubis_gradient_fog_converts_srgb_and_units():
    entities = [
        {
            "classname": "env_gradient_fog",
            "fogstart": 150.0,
            "fogend": 100000.0,
            "fogmaxopacity": 1.0,
            "fogfalloffexponent": 1.0,
            "fogcolor": [114, 167, 214],
        }
    ]
    fog = maplive.fog_from_entities(entities)
    assert fog.source == "env_gradient_fog"
    assert fog.start == pytest.approx(3.81)
    assert fog.end == pytest.approx(2540.0)
    assert fog.max_opacity == pytest.approx(1.0)
    assert fog.falloff == pytest.approx(1.0)
    assert fog.color == pytest.approx((0.168, 0.386, 0.673), abs=1e-3)
    assert fog.color[2] > fog.color[1] > fog.color[0]


def test_gradient_fog_wins_over_cubemap_fog_when_both_are_enabled():
    entities = [
        {
            "classname": "env_cubemap_fog",
            "cubemapfogstartdistance": 384.0,
            "cubemapfogenddistance": 8000.0,
            "cubemapfogmaxopacity": 0.5,
            "cubemapfogfalloffexponent": 1.0,
        },
        {
            "classname": "env_gradient_fog",
            "fogstart": 384.0,
            "fogend": 35000.0,
            "fogmaxopacity": 0.9,
            "fogfalloffexponent": 1.0,
            "fogcolor": [58, 151, 209],
        },
    ]
    fog = maplive.fog_from_entities(entities)
    assert fog.source == "env_gradient_fog"
    assert fog.end == pytest.approx(889.0)
    assert fog.max_opacity == pytest.approx(0.9)


def test_disabled_fog_entities_are_skipped():
    entities = [
        {"classname": "env_gradient_fog", "StartDisabled": True, "fogstart": 1.0, "fogend": 100.0},
        {"classname": "env_gradient_fog", "enabled": False, "fogstart": 1.0, "fogend": 100.0},
        {
            "classname": "env_cubemap_fog",
            "cubemapfogstartdistance": 100.0,
            "cubemapfogenddistance": 1000.0,
            "cubemapfogmaxopacity": 0.4,
            "cubemapfogfalloffexponent": 2.0,
        },
    ]
    fog = maplive.fog_from_entities(entities)
    assert fog.source == "env_cubemap_fog"


def test_missing_or_disabled_fog_returns_none():
    assert maplive.fog_from_entities([]) is None
    assert maplive.fog_from_entities([{"classname": "env_sky"}]) is None
    assert maplive.fog_from_entities([{"classname": "env_gradient_fog", "StartDisabled": True}]) is None


def test_fog_bounds_are_clamped():
    entities = [
        {
            "classname": "env_gradient_fog",
            "fogstart": -100.0,
            "fogend": 10.0,
            "fogmaxopacity": 5.0,
            "fogfalloffexponent": 0.01,
            "fogcolor": "128 172 212",
        }
    ]
    fog = maplive.fog_from_entities(entities)
    assert fog.start == 0.0
    assert fog.end == 1.0
    assert fog.max_opacity == 1.0
    assert fog.falloff == 0.25
    assert fog.color[0] == pytest.approx(0.216, abs=1e-3)


def test_gradient_fog_without_color_uses_the_fallback():
    fog = maplive.fog_from_entities([{"classname": "env_gradient_fog", "fogstart": 0.0, "fogend": 1000.0}])
    assert fog.color == maplive.FOG_FALLBACK_COLOR


# ---------------------------------------------------------------------------
# Fog cache sidecar
# ---------------------------------------------------------------------------


def test_fog_cache_round_trip_and_stamp_check(tmp_path):
    package = tmp_path / "de_dust2.vpk"
    package.write_bytes(b"game")
    path = tmp_path / "maps" / "de_dust2" / "fog.json"
    fog = maplive.FogParams("env_cubemap_fog", 13.0048, 228.6, 0.5, 1.3, None)
    maplive.write_fog_cache(path, fog, package, "1.0")
    assert path.is_file()
    assert not list(path.parent.glob("*.part"))
    assert maplive.read_fog_cache(path, package, "1.0") == fog
    assert maplive.load_fog_cache(path) == fog
    assert maplive.read_fog_cache(path, package, "2.0") is None
    package.write_bytes(b"game with an update")
    assert maplive.read_fog_cache(path, package, "1.0") is None
    assert maplive.load_fog_cache(path) == fog


def test_fog_cache_handles_missing_and_broken_files(tmp_path):
    package = tmp_path / "de_dust2.vpk"
    package.write_bytes(b"game")
    missing = tmp_path / "nope.json"
    assert maplive.read_fog_cache(missing, package, "1.0") is None
    assert maplive.load_fog_cache(missing) is None
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    assert maplive.load_fog_cache(broken) is None
    wrong = tmp_path / "wrong.json"
    wrong.write_text('{"stamp": {"version": 1}, "fog": null}')
    assert maplive.read_fog_cache(wrong, package, "1.0") is None
    assert maplive.load_fog_cache(wrong) is None


def test_extract_fog_uses_the_converter_and_swallows_failures(monkeypatch):
    from core import maplights
    from core.converter import ConverterError

    class Fake:
        def __init__(self, text=None, error=False):
            self.text = text
            self.error = error

        def dump(self, package, path):
            if self.error:
                raise ConverterError("boom")
            return self.text

    entities = [
        {
            "classname": "env_cubemap_fog",
            "cubemapfogstartdistance": 384.0,
            "cubemapfogenddistance": 8000.0,
            "cubemapfogmaxopacity": 1.0,
            "cubemapfogfalloffexponent": 1.6,
        }
    ]
    monkeypatch.setattr(maplights, "parse_entities", lambda text: entities)
    fog = maplive.extract_fog(Fake("dump"), Path("de_mirage.vpk"), "de_mirage")
    assert fog is not None and fog.source == "env_cubemap_fog"
    assert maplive.extract_fog(Fake(error=True), Path("de_mirage.vpk"), "de_mirage") is None


# ---------------------------------------------------------------------------
# Animated props
# ---------------------------------------------------------------------------


def fan_entity(origin=(-1255.0, 737.0, 80.0), **overrides):
    entity = {
        "classname": "prop_dynamic",
        "model": "models/props/de_inferno/hr_i/inferno_ceiling_fan/inferno_ceiling_fan.vmdl",
        "IdleAnim": "idle",
        "IdleAnimationLoopMode": "ANIM_LOOP_MODE_LOOPING",
        "StartingAnim": "",
        "StartingAnimationLoopMode": "ANIM_LOOP_MODE_NOT_LOOPING",
        "origin": list(origin),
        "angles": [0.0, 0.0, 0.0],
        "scales": [1.0, 1.0, 1.0],
        "StartDisabled": False,
    }
    entity.update(overrides)
    return entity


def cloth_entity():
    return {
        "classname": "prop_dynamic",
        "model": "models/props/gg_vietnam/cloth03.vmdl",
        "IdleAnim": "sway",
        "IdleAnimationLoopMode": "ANIM_LOOP_MODE_LOOPING",
        "StartingAnim": "",
        "StartingAnimationLoopMode": "ANIM_LOOP_MODE_NOT_LOOPING",
        "origin": [-1820.0, 645.249878, 24.90572],
        "angles": [0.0, 270.0, 0.0],
        "scales": [1.0, 1.0, 1.0],
    }


def test_de_mirage_entities_give_four_props_and_two_models():
    entities = [
        fan_entity(),
        fan_entity((-1900.0, -528.0, -8.0)),
        fan_entity((-2252.0, -528.0, -8.0)),
        cloth_entity(),
    ]
    props = maplive.animated_props_from_entities(entities)
    assert len(props) == 4
    assert [prop.base for prop in props] == ["inferno_ceiling_fan", "inferno_ceiling_fan", "inferno_ceiling_fan", "cloth03"]
    assert [prop.clip for prop in props] == ["idle", "idle", "idle", "sway"]
    assert all(prop.loop for prop in props)
    assert maplive.unique_prop_models(props) == [
        "models/props/de_inferno/hr_i/inferno_ceiling_fan/inferno_ceiling_fan.vmdl",
        "models/props/gg_vietnam/cloth03.vmdl",
    ]
    first = props[0]
    assert first.origin == pytest.approx((-1255.0, 737.0, 80.0))
    assert first.blender_origin == pytest.approx(
        (737.0 * 0.0254, 1255.0 * 0.0254, 80.0 * 0.0254), abs=1e-6
    )
    assert props[3].angles == pytest.approx((0.0, 270.0, 0.0))


def test_idle_and_starting_loop_rules():
    idle_default_loop = {"classname": "prop_dynamic", "model": "models/a.vmdl", "IdleAnim": "idle"}
    # Missing loop mode on IdleAnim means looping.
    assert maplive.animated_props_from_entities([idle_default_loop])[0].loop is True
    not_looping = dict(idle_default_loop, IdleAnimationLoopMode="ANIM_LOOP_MODE_NOT_LOOPING")
    assert maplive.animated_props_from_entities([not_looping])[0].loop is False

    starting_only = {
        "classname": "prop_dynamic",
        "model": "models/props/de_nuke/nuke_vent_slats/nuke_vent_slats.vmdl",
        "IdleAnim": "",
        "StartingAnim": "open",
        "StartingAnimationLoopMode": "ANIM_LOOP_MODE_NOT_LOOPING",
    }
    prop = maplive.animated_props_from_entities([starting_only])[0]
    assert prop.clip == "open" and prop.loop is False
    # Missing loop mode on StartingAnim means play once.
    starting_default = dict(starting_only)
    starting_default.pop("StartingAnimationLoopMode")
    assert maplive.animated_props_from_entities([starting_default])[0].loop is False
    starting_looping = dict(starting_only, StartingAnimationLoopMode="ANIM_LOOP_MODE_LOOPING")
    prop = maplive.animated_props_from_entities([starting_looping])[0]
    assert prop.clip == "open" and prop.loop is True


def test_idle_anim_wins_over_starting_anim():
    entity = fan_entity(
        StartingAnim="spin_up",
        StartingAnimationLoopMode="ANIM_LOOP_MODE_LOOPING",
        IdleAnim="idle",
        IdleAnimationLoopMode="ANIM_LOOP_MODE_NOT_LOOPING",
    )
    prop = maplive.animated_props_from_entities([entity])[0]
    assert prop.clip == "idle"
    assert prop.loop is False


def test_static_disabled_and_other_props_are_skipped():
    entities = [
        {"classname": "prop_dynamic", "model": "models/static.vmdl", "IdleAnim": "", "StartingAnim": ""},
        fan_entity(StartDisabled=True),
        fan_entity(enabled=False),
        {"classname": "prop_dynamic_override", "model": "models/other.vmdl", "IdleAnim": "idle"},
        {"classname": "prop_physics", "model": "models/box.vmdl", "IdleAnim": "idle"},
        {},
    ]
    assert maplive.animated_props_from_entities(entities) == []


def test_prop_fields_parse_strings_resource_prefixes_and_case():
    entity = {
        "classname": "prop_dynamic",
        "model": 'resource_name:"models\\props\\generic\\Fan.VMDL"',
        "IdleAnim": "Spin_Anim",
        "IdleAnimationLoopMode": "ANIM_LOOP_MODE_LOOPING",
        "origin": "[ 100.0, 200.0, 300.0 ]",
        "angles": "[ 1.0, 2.0, 3.0 ]",
    }
    prop = maplive.animated_props_from_entities([entity])[0]
    assert prop.model == "models/props/generic/fan.vmdl"
    assert prop.clip == "Spin_Anim"
    assert prop.origin == pytest.approx((100.0, 200.0, 300.0))
    assert prop.angles == pytest.approx((1.0, 2.0, 3.0))
    assert prop.scales == (1.0, 1.0, 1.0)
    assert prop.base == "fan"


def test_animated_prop_as_dict_and_from_dict_round_trip():
    prop = maplive.AnimatedProp(
        model="models/props/gg_vietnam/cloth03.vmdl",
        clip="sway",
        loop=True,
        origin=(-1820.0, 645.25, 24.9),
        blender_origin=(645.25 * 0.0254, 1820.0 * 0.0254, 24.9 * 0.0254),
        angles=(0.0, 270.0, 0.0),
        scales=(1.0, 1.0, 1.0),
        file="C:/cache/props/cloth03.glb",
    )
    data = prop.as_dict()
    assert set(data) == {"model", "clip", "loop", "origin", "blender_origin", "angles", "scales", "file"}
    assert maplive.AnimatedProp.from_dict(data) == prop
    assert maplive.AnimatedProp.from_dict({"model": "models/a.vmdl", "clip": "idle"}) is None
    assert maplive.AnimatedProp.from_dict({}) is None
    assert maplive.AnimatedProp.from_dict("nope") is None
    fallback = maplive.AnimatedProp.from_dict(
        {"model": "models/a.vmdl", "clip": "idle", "origin": [40.0, 80.0, 10.0]}
    )
    assert fallback.blender_origin == pytest.approx((80.0 * 0.0254, -40.0 * 0.0254, 10.0 * 0.0254))
    assert fallback.loop is True and fallback.file == "" and fallback.scales == (1.0, 1.0, 1.0)


# ---------------------------------------------------------------------------
# Armature naming, clip choice and matching
# ---------------------------------------------------------------------------


def test_armature_base_strips_blender_duplicate_suffixes():
    assert maplive.armature_base("inferno_ceiling_fan") == "inferno_ceiling_fan"
    assert maplive.armature_base("inferno_ceiling_fan.001") == "inferno_ceiling_fan"
    assert maplive.armature_base("inferno_ceiling_fan.002") == "inferno_ceiling_fan"
    assert maplive.armature_base("fan.lod0.012") == "fan.lod0"
    assert maplive.armature_base("fan.v1") == "fan.v1"


def test_choose_clip_prefers_exact_then_fuzzy_matches():
    assert maplive.choose_clip(["idle", "idle2", "ref"], "idle") == "idle"
    assert maplive.choose_clip(["Idle", "ref"], "idle") == "Idle"
    assert maplive.choose_clip(["Arm|sway", "Arm|idle"], "sway") == "Arm|sway"
    assert maplive.choose_clip(["spin_anim_long"], "spin_anim") == "spin_anim_long"
    assert maplive.choose_clip(["spin"], "spin_anim") == "spin"
    assert maplive.choose_clip(["idle", "idle2"], "sway") is None
    assert maplive.choose_clip([], "idle") is None
    assert maplive.choose_clip(["idle"], "") is None


def prop_for_match(model, origin, clip="idle"):
    return maplive.AnimatedProp(
        model=model,
        clip=clip,
        loop=True,
        origin=origin,
        blender_origin=maplive.blender_position(origin),
        angles=(0.0, 0.0, 0.0),
    )


def test_match_props_pairs_by_base_and_origin_one_to_one():
    fan_model = "models/props/de_inferno/hr_i/inferno_ceiling_fan/inferno_ceiling_fan.vmdl"
    props = [
        prop_for_match(fan_model, (-1255.0, 737.0, 80.0)),
        prop_for_match(fan_model, (-1900.0, -528.0, -8.0)),
        prop_for_match("models/props/gg_vietnam/cloth03.vmdl", (-1820.0, 645.25, 24.9)),
    ]
    candidates = [
        ("inferno_ceiling_fan", maplive.blender_position((-1255.0, 737.0, 80.0))),
        ("inferno_ceiling_fan.001", maplive.blender_position((-1900.0, -528.0, -8.0))),
        ("cloth03", maplive.blender_position((-1820.0, 645.25, 24.9))),
        ("some_other_armature", (0.0, 0.0, 0.0)),
    ]
    assert maplive.match_props(props, candidates) == [
        (0, "inferno_ceiling_fan"),
        (1, "inferno_ceiling_fan.001"),
        (2, "cloth03"),
    ]


def test_match_props_tolerance_and_base_rejection():
    fan_model = "models/props/fan.vmdl"
    origin = (100.0, 200.0, 300.0)
    loc = maplive.blender_position(origin)
    prop = prop_for_match(fan_model, origin)
    far = (loc[0] + 0.09, loc[1], loc[2])
    # Two far candidates of the same base: out of tolerance and no fallback.
    assert maplive.match_props([prop], [("fan", far), ("fan.001", far)]) == []
    # The same far candidate matches once the tolerance allows it.
    assert maplive.match_props([prop], [("fan", far)], tolerance=0.1) == [(0, "fan")]
    wrong_name = (loc[0], loc[1], loc[2])
    assert maplive.match_props([prop], [("cloth03", wrong_name)]) == []


def test_match_props_greedy_nearest_wins_and_never_double_books():
    model = "models/props/fan.vmdl"
    p1 = prop_for_match(model, (0.0, 0.0, 0.0))
    # blender_origin.x = y * 0.0254; 1.9685 units -> 0.05 m.
    p2 = prop_for_match(model, (0.0, 0.05 / 0.0254, 0.0))
    near = (0.01, 0.0, 0.0)
    far = (0.06, 0.0, 0.0)
    # Greedy nearest: p1 takes 0.01 m and p2 takes 0.06 m (its own 0.01 m away).
    matched = maplive.match_props([p1, p2], [("fan.001", far), ("fan", near)])
    assert matched == [(0, "fan"), (1, "fan.001")]
    # One candidate cannot be booked by both props; duplicate bases get no fallback.
    assert maplive.match_props([p1, p2], [("fan", near)]) == [(0, "fan")]
    # Prop order does not let a farther prop steal a nearer candidate.
    p2_at_near = prop_for_match(model, (0.0, 0.01 / 0.0254, 0.0))
    p1_far = prop_for_match(model, (0.0, 0.0, 0.0))
    assert maplive.match_props([p2_at_near, p1_far], [("fan", near)]) == [(0, "fan")]


def test_match_props_fallback_only_for_unique_base():
    model = "models/props/fan.vmdl"
    p1 = prop_for_match(model, (0.0, 0.0, 0.0))
    # Origin is far away, but the base is unique and there is exactly one candidate.
    assert maplive.match_props([p1], [("fan.004", (50.0, 0.0, 0.0))]) == [(0, "fan.004")]
    # Duplicate prop bases are ambiguous and get no fallback.
    p2 = prop_for_match(model, (100.0, 0.0, 0.0))
    assert maplive.match_props([p1, p2], [("fan.004", (50.0, 0.0, 0.0))]) == []
    # Two unmatched candidates of the same base is also ambiguous.
    assert maplive.match_props([p1], [("fan.004", (50.0, 0.0, 0.0)), ("fan.005", (60.0, 0.0, 0.0))]) == []


def test_is_animated_collection_reads_prop_or_suffix():
    class Stub:
        def __init__(self, name, props=None):
            self.name = name
            self.props = props or {}

        def get(self, key):
            return self.props.get(key)

    assert maplive.is_animated_collection(Stub("de_mirage_animated")) is True
    assert maplive.is_animated_collection(Stub("anything", {maplive.ANIMATED_COLLECTION_PROP: True})) is True
    assert maplive.is_animated_collection(Stub("de_mirage Geometry")) is False
    assert maplive.is_animated_collection(None) is False


# ---------------------------------------------------------------------------
# Sun and sky maths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("azimuth", [-180.0, -135.0, -90.0, -45.0, 0.0, 45.0, 90.0, 135.0, 180.0])
@pytest.mark.parametrize("elevation", [-5.0, 0.0, 12.0, 35.0, 60.0, 85.0])
def test_sun_axes_are_orthonormal_and_round_trip(azimuth, elevation):
    x, y, z = maplive.sun_axes(azimuth, elevation)
    assert math.dist(z, (0.0, 0.0, 0.0)) == pytest.approx(1.0)
    assert math.dist(x, (0.0, 0.0, 0.0)) == pytest.approx(1.0)
    assert math.dist(y, (0.0, 0.0, 0.0)) == pytest.approx(1.0)
    assert sum(a * b for a, b in zip(x, y)) == pytest.approx(0.0, abs=1e-9)
    assert sum(a * b for a, b in zip(x, z)) == pytest.approx(0.0, abs=1e-9)
    assert sum(a * b for a, b in zip(y, z)) == pytest.approx(0.0, abs=1e-9)
    # Right-handed: X x Y == Z.
    cross = (x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0])
    assert cross == pytest.approx(z, abs=1e-9)
    back_azimuth, back_elevation = maplive.sun_angles_from_z_axis(z)
    assert back_elevation == pytest.approx(elevation, abs=1e-6)
    if math.hypot(z[0], z[1]) > 1e-6:
        assert math.cos(math.radians(back_azimuth - azimuth)) == pytest.approx(1.0, abs=1e-6)


def test_positive_elevation_shines_down_and_local_z_points_to_the_sun():
    x, y, z = maplive.sun_axes(0.0, 45.0)
    assert z[2] > 0.0
    emit = (-z[0], -z[1], -z[2])
    assert emit[2] < 0.0
    # Azimuth 0 is +X, 90 is +Y.
    assert maplive.sun_axes(0.0, 0.0)[2] == pytest.approx((1.0, 0.0, 0.0), abs=1e-9)
    assert maplive.sun_axes(90.0, 0.0)[2] == pytest.approx((0.0, 1.0, 0.0), abs=1e-9)
    # Elevation is clamped to [-5, 85].
    assert maplive.sun_axes(0.0, 95.0)[2][2] == pytest.approx(math.sin(math.radians(85.0)))
    assert maplive.sun_axes(0.0, -30.0)[2][2] == pytest.approx(math.sin(math.radians(-5.0)))


def test_sun_angles_from_z_axis_normalises_and_handles_degenerate_vectors():
    az, el = maplive.sun_angles_from_z_axis((0.0, 0.0, 2.0))
    assert el == pytest.approx(90.0)
    assert maplive.sun_angles_from_z_axis((0.0, 0.0, 0.0)) == (0.0, 0.0)
    az, el = maplive.sun_angles_from_z_axis((-1.0, 0.0, 0.0))
    assert abs(az) == pytest.approx(180.0)
    assert el == pytest.approx(0.0)


def test_sky_mapping_z_subtracts_the_azimuth_delta():
    assert maplive.sky_mapping_z(-90.0, 0.0) == pytest.approx(-90.0)
    assert maplive.sky_mapping_z(-90.0, 25.0) == pytest.approx(-115.0)
    assert maplive.sky_mapping_z(-90.0, -25.0) == pytest.approx(-65.0)


def test_kelvin_tint_is_exact_identity_at_6500_and_warm_or_cool_elsewhere():
    assert maplive.kelvin_tint(6500.0) == (1.0, 1.0, 1.0)
    warm = maplive.kelvin_tint(3200.0)
    cool = maplive.kelvin_tint(9000.0)
    assert warm[0] > warm[1] > warm[2]
    assert cool[2] > cool[1] > cool[0]
    assert all(0.0 <= channel <= 1.0 for channel in (*warm, *cool))
    assert maplive.kelvin_tint(6500.0 + 1e-12) == (1.0, 1.0, 1.0)


def test_apply_tint_multiplies_and_clamps():
    assert maplive.apply_tint((0.5, 0.4, 0.2), (1.0, 0.5, 0.0)) == pytest.approx((0.5, 0.2, 0.0))
    assert maplive.apply_tint((0.8, 0.5, 0.5), (2.0, 2.0, 1.0)) == pytest.approx((1.0, 1.0, 0.5))


# ---------------------------------------------------------------------------
# Presets and live state
# ---------------------------------------------------------------------------


def test_presets_match_the_locked_table():
    assert maplive.PRESET_ORDER == ("default", "golden", "overcast", "night")
    assert set(maplive.PRESETS) == set(maplive.PRESET_ORDER)
    default = maplive.PRESETS["default"]
    assert (default.label, default.azimuth, default.elevation, default.sun_strength, default.sun_angle_deg) == (
        "Map Default",
        0.0,
        None,
        1.0,
        None,
    )
    assert (default.kelvin, default.sky_strength, default.sky_tint, default.interior) == (
        6500.0,
        1.0,
        (1.0, 1.0, 1.0),
        1.0,
    )
    assert (default.fog_density, default.fog_tint) == (1.0, (1.0, 1.0, 1.0))
    golden = maplive.PRESETS["golden"]
    assert (golden.azimuth, golden.elevation, golden.sun_strength, golden.sun_angle_deg) == (-25.0, 12.0, 1.1, 1.5)
    assert (golden.kelvin, golden.sky_strength, golden.sky_tint, golden.interior) == (
        3200.0,
        0.7,
        (1.0, 0.82, 0.65),
        1.5,
    )
    assert (golden.fog_density, golden.fog_tint) == (1.6, (1.0, 0.82, 0.62))
    overcast = maplive.PRESETS["overcast"]
    assert (overcast.azimuth, overcast.elevation, overcast.sun_strength, overcast.sun_angle_deg) == (
        20.0,
        35.0,
        0.35,
        12.0,
    )
    assert (overcast.kelvin, overcast.sky_strength, overcast.interior, overcast.fog_density) == (6800.0, 1.2, 1.3, 2.0)
    night = maplive.PRESETS["night"]
    assert (night.azimuth, night.elevation, night.sun_strength, night.sun_angle_deg) == (0.0, 40.0, 0.12, 1.2)
    assert (night.kelvin, night.sky_strength, night.sky_tint, night.interior) == (
        9000.0,
        0.08,
        (0.30, 0.42, 0.75),
        2.5,
    )
    assert (night.fog_density, night.fog_tint) == (1.2, (0.35, 0.45, 0.70))
    for preset in maplive.PRESETS.values():
        assert preset.key in maplive.PRESETS
        assert preset.label and preset.description


def test_default_state_without_and_with_fog():
    state = maplive.default_state()
    assert state["preset"] == "default"
    assert state["elevation"] == 35.0
    assert state["azimuth"] == 0.0
    assert state["kelvin"] == 6500.0
    assert state["fog_on"] is False
    assert state["fog_start"] == 10.0
    assert state["fog_end"] == 250.0
    assert state["fog_max_opacity"] == 0.5
    assert state["fog_falloff"] == 1.0
    assert state["fog_base_color"] == list(maplive.FOG_FALLBACK_COLOR)
    assert state["fog_color"] == list(maplive.FOG_FALLBACK_COLOR)
    assert state["props_on"] is True and state["props_speed"] == 1.0

    fog = maplive.FogParams("env_gradient_fog", 3.81, 2540.0, 0.9, 1.25, (0.2, 0.3, 0.4))
    state = maplive.default_state(base_elevation=42.0, fog=fog)
    assert state["elevation"] == 42.0
    assert state["fog_start"] == 3.81
    assert state["fog_end"] == 2540.0
    assert state["fog_max_opacity"] == 0.9
    assert state["fog_falloff"] == 1.25
    assert state["fog_base_color"] == [0.2, 0.3, 0.4]
    assert state["fog_color"] == [0.2, 0.3, 0.4]


def test_preset_state_sets_lighting_and_keeps_fog_switches_and_props():
    base_fog_color = (0.2, 0.4, 0.6)
    current = maplive.default_state(40.0)
    current.update(
        {
            "fog_on": True,
            "fog_density": 1.3,
            "fog_start": 5.0,
            "fog_end": 300.0,
            "fog_max_opacity": 0.7,
            "fog_falloff": 1.4,
            "props_on": False,
            "props_speed": 2.0,
        }
    )
    golden = maplive.preset_state("golden", 40.0, base_fog_color, current)
    assert golden["preset"] == "golden"
    assert golden["azimuth"] == -25.0
    assert golden["elevation"] == 12.0
    assert golden["sun_strength"] == pytest.approx(1.1)
    assert golden["sun_angle_deg"] == pytest.approx(1.5)
    assert golden["kelvin"] == 3200.0
    assert golden["sky_strength"] == pytest.approx(0.7)
    assert golden["sky_tint"] == [1.0, 0.82, 0.65]
    assert golden["interior"] == pytest.approx(1.5)
    assert golden["fog_density"] == pytest.approx(1.6)
    assert golden["fog_tint"] == [1.0, 0.82, 0.62]
    assert golden["fog_base_color"] == [0.2, 0.4, 0.6]
    assert golden["fog_color"] == pytest.approx(list(maplive.apply_tint(base_fog_color, (1.0, 0.82, 0.62))))
    # Fog switches/distances and prop controls carry over untouched.
    assert golden["fog_on"] is True
    assert golden["fog_start"] == 5.0 and golden["fog_end"] == 300.0
    assert golden["fog_max_opacity"] == 0.7 and golden["fog_falloff"] == 1.4
    assert golden["props_on"] is False and golden["props_speed"] == 2.0


def test_preset_state_default_restores_lighting_but_keeps_fog_on():
    current = maplive.preset_state("night", 40.0, (0.3, 0.4, 0.5))
    current["fog_on"] = True
    default = maplive.preset_state("default", 40.0, (0.3, 0.4, 0.5), current)
    assert default["preset"] == "default"
    assert default["azimuth"] == 0.0
    assert default["elevation"] == 40.0
    assert default["sun_strength"] == 1.0
    assert default["sun_angle_deg"] is None
    assert default["kelvin"] == 6500.0
    assert default["sky_strength"] == 1.0
    assert default["sky_tint"] == [1.0, 1.0, 1.0]
    assert default["interior"] == 1.0
    assert default["fog_density"] == 1.0
    assert default["fog_tint"] == [1.0, 1.0, 1.0]
    assert default["fog_color"] == [0.3, 0.4, 0.5]
    assert default["fog_on"] is True


def test_preset_state_uses_base_elevation_and_handles_missing_current():
    overcast = maplive.preset_state("overcast", 33.0, (0.5, 0.5, 0.5))
    assert overcast["elevation"] == 35.0
    assert overcast["sun_angle_deg"] == 12.0
    assert overcast["fog_color"] == pytest.approx(list(maplive.apply_tint((0.5, 0.5, 0.5), (0.9, 0.93, 0.97))))
    default = maplive.preset_state("default", 27.5, (0.5, 0.5, 0.5))
    assert default["elevation"] == 27.5
    assert default["fog_on"] is False


# ---------------------------------------------------------------------------
# Per-lamp mute, solo & dim helpers and LiveEnvState
# ---------------------------------------------------------------------------


def test_canonical_lamp_name_strips_live_suffix_and_whitespace():
    assert maplive.canonical_lamp_name("light_omni_01") == "light_omni_01"
    assert maplive.canonical_lamp_name("light_omni_01 Live") == "light_omni_01"
    assert maplive.canonical_lamp_name("  light_omni_01 Live  ") == "light_omni_01"
    assert maplive.canonical_lamp_name("light_omni_01 Live Live") == "light_omni_01"
    assert maplive.canonical_lamp_name("") == ""
    assert maplive.canonical_lamp_name("   ") == ""


def test_has_lamp_overrides_detects_mute_solo_and_scale():
    assert maplive.has_lamp_overrides((), "", {}) is False
    assert maplive.has_lamp_overrides([], "", {"lamp_a": 1.0}) is False
    assert maplive.has_lamp_overrides([], "", {"lamp_a": 1.00005}) is False
    assert maplive.has_lamp_overrides(["lamp_a"], "", {}) is True
    assert maplive.has_lamp_overrides((), "lamp_a Live", {}) is True
    assert maplive.has_lamp_overrides((), "", {"lamp_a": 0.5}) is True
    assert maplive.has_lamp_overrides((), "", (("lamp_a", 2.0),)) is True


def test_effective_lamp_energy_handles_normal_mute_solo_dim_and_zero_interior():
    # Normal
    assert maplive.effective_lamp_energy(100.0, 1.5, "lamp_a") == pytest.approx(150.0)
    # Muted (canonical matching across " Live" suffix)
    assert maplive.effective_lamp_energy(100.0, 1.5, "lamp_a Live", muted_lamps=["lamp_a"]) == 0.0
    assert maplive.effective_lamp_energy(100.0, 1.5, "lamp_b", muted_lamps=["lamp_a"]) == pytest.approx(150.0)
    # Solo overrides mute on the soloed lamp and silences all others
    assert maplive.effective_lamp_energy(
        100.0, 1.5, "lamp_a Live", muted_lamps=["lamp_a"], solo_lamp="lamp_a"
    ) == pytest.approx(150.0)
    assert maplive.effective_lamp_energy(
        100.0, 1.5, "lamp_b", muted_lamps=[], solo_lamp="lamp_a"
    ) == 0.0
    # Dim / boost scale clamped to 0..4
    assert maplive.effective_lamp_energy(
        100.0, 2.0, "lamp_a", lamp_scales={"lamp_a Live": 0.25}
    ) == pytest.approx(50.0)
    assert maplive.effective_lamp_energy(
        100.0, 1.0, "lamp_a", lamp_scales={"lamp_a": 10.0}
    ) == pytest.approx(400.0)
    assert maplive.effective_lamp_energy(
        100.0, 1.0, "lamp_a", lamp_scales={"lamp_a": -2.0}
    ) == 0.0
    # Zero interior silences even soloed/boosted lamp
    assert maplive.effective_lamp_energy(
        100.0, 0.0, "lamp_a", solo_lamp="lamp_a", lamp_scales={"lamp_a": 2.0}
    ) == 0.0


def test_live_env_state_roundtrip_and_legacy_backwards_compat():
    st = maplive.LiveEnvState(
        preset="night",
        elevation=40.0,
        interior=2.5,
        muted_lamps=("lamp_a", "lamp_b"),
        solo_lamp="lamp_c",
        lamp_scales=(("lamp_c", 0.5), ("lamp_d", 2.0)),
    )
    # Frozen & hashable
    assert hash(st) == hash(st)
    as_dict = st.as_dict()
    assert as_dict["muted_lamps"] == ["lamp_a", "lamp_b"]
    assert as_dict["solo_lamp"] == "lamp_c"
    assert as_dict["lamp_scales"] == {"lamp_c": 0.5, "lamp_d": 2.0}
    assert maplive.LiveEnvState.from_dict(as_dict) == st

    # Legacy dict without lamp override keys loads cleanly with empty defaults
    legacy = {
        "preset": "golden",
        "azimuth": -25.0,
        "elevation": 12.0,
        "sun_strength": 1.1,
        "kelvin": 3200.0,
    }
    loaded = maplive.LiveEnvState.from_dict(legacy)
    assert loaded.preset == "golden"
    assert loaded.muted_lamps == ()
    assert loaded.solo_lamp == ""
    assert loaded.lamp_scales == ()


def test_preset_state_preserves_lamp_overrides_and_default_state_clears_them():
    base = maplive.default_state(35.0)
    assert base["muted_lamps"] == []
    assert base["solo_lamp"] == ""
    assert base["lamp_scales"] == {}

    current = dict(base)
    current["muted_lamps"] = ["lamp_a"]
    current["solo_lamp"] = "lamp_b"
    current["lamp_scales"] = {"lamp_b": 0.5}

    night = maplive.preset_state("night", 35.0, (0.4, 0.5, 0.6), current)
    assert night["preset"] == "night"
    assert night["muted_lamps"] == ["lamp_a"]
    assert night["solo_lamp"] == "lamp_b"
    assert night["lamp_scales"] == {"lamp_b": 0.5}
    # Mutating returned containers does not mutate current
    night["muted_lamps"].append("lamp_c")
    assert current["muted_lamps"] == ["lamp_a"]
