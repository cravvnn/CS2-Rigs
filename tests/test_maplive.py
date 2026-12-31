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


# ---------------------------------------------------------------------------
# Runtime bpy-mocked tests for maps.py & maplive.py (v0.11.2 fixes)
# ---------------------------------------------------------------------------


class _FakeDictObj:
    """Minimal Blender ID-like stub supporting custom properties via dict access."""

    def __init__(self, name: str, *, library=None, **props):
        self.name = name
        self.library = library
        self.users = 1
        self.use_fake_user = False
        self._props = dict(props)

    def get(self, key, default=None):
        return self._props.get(key, default)

    def keys(self):
        return list(self._props.keys())

    def __contains__(self, key):
        return key in self._props

    def __getitem__(self, key):
        return self._props[key]

    def __setitem__(self, key, value):
        self._props[key] = value

    def __delitem__(self, key):
        del self._props[key]


class _FakeSocket:
    def __init__(self, name: str, default_value=None):
        self.name = name
        self.identifier = name
        self.default_value = default_value
        self.links = []

    @property
    def is_linked(self) -> bool:
        return bool(self.links)


class _FakeNode:
    def __init__(self, name: str, node_type: str, *, image=None):
        self.name = name
        self.type = node_type
        self.image = image
        self.inputs = {}
        self.outputs = {}
        self.location = type("Loc", (), {"x": 0.0, "y": 0.0})()
        if node_type == "BACKGROUND":
            self.inputs = {
                "Color": _FakeSocket("Color", (0.050876, 0.050876, 0.050876, 1.0)),
                "Strength": _FakeSocket("Strength", 1.0),
            }
        elif node_type == "OUTPUT_WORLD":
            self.inputs = {"Surface": _FakeSocket("Surface")}
        elif node_type == "TEX_ENVIRONMENT":
            self.inputs = {"Vector": _FakeSocket("Vector")}
            self.outputs = {"Color": _FakeSocket("Color")}
        elif node_type == "MAPPING":
            self.inputs = {"Rotation": _FakeSocket("Rotation", [0.0, 0.0, -1.5707963])}


class _FakeNodeList(list):
    def get(self, name: str, default=None):
        return next((n for n in self if n.name == name), default)


class _FakeWorld(_FakeDictObj):
    def __init__(self, name: str, *, library=None, nodes=None, **props):
        super().__init__(name, library=library, **props)
        self.color = (0.05, 0.05, 0.05)
        self.node_tree = type("Tree", (), {"nodes": _FakeNodeList(nodes or []), "links": []})()
        self.mist_settings = type("Mist", (), {"start": 0.0, "depth": 100.0, "falloff": "LINEAR"})()
        self._store = None

    def copy(self):
        copied_nodes = []
        for n in self.node_tree.nodes:
            cn = _FakeNode(n.name, n.type, image=n.image)
            for k, sock in n.inputs.items():
                cs = _FakeSocket(sock.name, sock.default_value)
                cs.links = list(sock.links)
                cn.inputs[k] = cs
            copied_nodes.append(cn)
        w = _FakeWorld(self.name + ".copy", library=None, nodes=copied_nodes, **dict(self._props))
        w._store = self._store
        if self._store is not None:
            self._store.append(w)
        return w


class _FakeCollection(_FakeDictObj):
    def __init__(self, name: str, *, library=None, children=None, objects=None, **props):
        super().__init__(name, library=library, **props)
        self.children = _FakeNamedList(children or [])
        self.objects = _FakeNamedList(objects or [])
        self.hide_viewport = False
        self.hide_render = False
        self.users_scene = []

    @property
    def children_recursive(self):
        out = []
        for c in self.children:
            out.append(c)
            out.extend(c.children_recursive)
        return out

    @property
    def all_objects(self):
        out = list(self.objects)
        for c in self.children_recursive:
            out.extend(c.objects)
        return out


class _FakeNamedList(list):
    def get(self, name: str, default=None):
        return next((item for item in self if item.name == name), default)

    def link(self, item):
        if item not in self:
            self.append(item)

    def remove(self, item):
        if item in self:
            super().remove(item)


class _FakeWorlds(_FakeNamedList):
    def new(self, name: str):
        w = _FakeWorld(name)
        w._store = self
        self.append(w)
        return w


class _FakeViewLayer(_FakeDictObj):
    def __init__(self, name: str = "ViewLayer"):
        super().__init__(name)
        self.use_pass_mist = False
        self.use_pass_z = False
        self.layer_collection = type("LC", (), {"collection": None, "children": [], "exclude": False, "hide_viewport": False})()

    def update(self):
        pass


class _FakeScene(_FakeDictObj):
    def __init__(self, name: str = "Scene"):
        super().__init__(name)
        self._world = None
        self.collection = _FakeCollection("Scene Collection")
        self.view_layers = [_FakeViewLayer()]
        self.view_settings = type("VS", (), {"exposure": 0.0, "view_transform": "AgX", "look": "None"})()
        self.render = type("Render", (), {"engine": "BLENDER_EEVEE", "use_compositing": False})()
        self.compositing_node_group = None
        self.camera = None

    @property
    def world(self):
        return self._world

    @world.setter
    def world(self, value):
        if self._world is not None and self._world is not value:
            self._world.users = max(0, self._world.users - 1)
        self._world = value
        if value is not None:
            value.users = max(1, value.users)


def _load_runtime_maps_and_maplive(monkeypatch):
    """Import cs2_rigs.maps and cs2_rigs.maplive with an isolated fake bpy/mathutils."""
    import importlib
    import sys
    import types

    worlds = _FakeWorlds()
    collections = _FakeNamedList()
    objects = _FakeNamedList()
    images = _FakeNamedList()
    node_groups = _FakeNamedList()
    libraries = _FakeNamedList()
    scene = _FakeScene()

    def _batch_remove(items):
        for item in list(items):
            for store in (objects, collections, worlds, images):
                if item in store:
                    store.remove(item)
            if item in scene.collection.children:
                scene.collection.children.remove(item)

    fake_bpy = types.ModuleType("bpy")
    fake_bpy.types = types.SimpleNamespace(
        Scene=object,
        Collection=object,
        World=object,
        Library=object,
        ViewLayer=object,
        Context=object,
        Object=object,
        Image=object,
        NodeTree=object,
        Node=object,
        Material=object,
        ShaderNodeTree=object,
        Light=object,
        Action=object,
    )
    fake_bpy.data = types.SimpleNamespace(
        worlds=worlds,
        collections=collections,
        objects=objects,
        images=images,
        node_groups=node_groups,
        libraries=libraries,
        batch_remove=_batch_remove,
    )
    fake_bpy.path = types.SimpleNamespace(abspath=lambda p: str(p))
    fake_bpy.context = types.SimpleNamespace(scene=scene)
    fake_bpy.app = types.SimpleNamespace(binary_path="blender", version=(5, 2, 1))

    fake_mathutils = types.ModuleType("mathutils")
    fake_mathutils.Matrix = object
    fake_mathutils.Vector = lambda v: v

    fake_bmesh = types.ModuleType("bmesh")

    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        monkeypatch.syspath_prepend(repo_root)

    for mod_name in list(sys.modules):
        if mod_name == "cs2_rigs" or mod_name.startswith("cs2_rigs."):
            monkeypatch.delitem(sys.modules, mod_name, raising=False)
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(sys.modules, "mathutils", fake_mathutils)
    monkeypatch.setitem(sys.modules, "bmesh", fake_bmesh)
    if "numpy" not in sys.modules:
        try:
            importlib.import_module("numpy")
        except ImportError:
            fake_np = types.ModuleType("numpy")
            fake_np.isscalar = lambda x: isinstance(x, (int, float, complex, str, bytes))
            fake_np.ndarray = ()
            monkeypatch.setitem(sys.modules, "numpy", fake_np)

    # Stub cs2_rigs package __init__ so importing maps/maplive does not pull the full add-on.
    pkg = types.ModuleType("cs2_rigs")
    pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "cs2_rigs")]
    monkeypatch.setitem(sys.modules, "cs2_rigs", pkg)

    # Stub sibling modules lazily referenced by maps/maplive.
    fake_mapcrop = types.ModuleType("cs2_rigs.mapcrop")
    fake_mapcrop.forget_map = lambda s, n: None
    fake_mapcrop.set_lights_visible = lambda n, on, col=None: None
    fake_mapcrop.crop_lights_collection = lambda s, n: None
    monkeypatch.setitem(sys.modules, "cs2_rigs.mapcrop", fake_mapcrop)

    fake_session = types.ModuleType("cs2_rigs.session")
    fake_session.Session = object
    fake_session.get = lambda: None
    monkeypatch.setitem(sys.modules, "cs2_rigs.session", fake_session)

    maps_mod = importlib.import_module("cs2_rigs.maps")
    maplive_mod = importlib.import_module("cs2_rigs.maplive")
    map_build_mod = importlib.import_module("cs2_rigs.map_build")
    return fake_bpy, scene, maps_mod, maplive_mod, map_build_mod


def _make_legacy_sky_world(worlds, name: str, *, library=None, has_indirect: bool = False):
    env_img = _FakeDictObj(f"CS2 Sky {name}", library=library)
    env_node = _FakeNode("Environment Texture", "TEX_ENVIRONMENT", image=env_img)
    bg_node = _FakeNode("Background", "BACKGROUND")
    bg_node.inputs["Color"].links.append(type("Link", (), {"from_node": env_node, "from_socket": env_node.outputs["Color"]})())
    out_node = _FakeNode("World Output", "OUTPUT_WORLD")
    out_node.inputs["Surface"].links.append(type("Link", (), {"from_node": bg_node})())
    nodes = [_FakeNode("Mapping", "MAPPING"), env_node, bg_node, out_node]
    if has_indirect:
        nodes.append(_FakeNode("CS2 Sky Indirect Mix", "MIX"))
        nodes.append(_FakeNode("CS2 Sky Indirect Scale", "VECT_MATH"))
    w = _FakeWorld(
        f"CS2 Sky {name}",
        library=library,
        nodes=nodes,
        cs2rig_map=name,
        cs2rig_world_kind="sky",
        cs2rig_sky_strength=1.0,
    )
    w._store = worlds
    worlds.append(w)
    return w


def test_is_replaceable_world_covers_factory_studio_hdri_map_and_preserves_custom(monkeypatch):
    fake_bpy, _scene, maps_mod, _maplive_mod, _build_mod = _load_runtime_maps_and_maplive(monkeypatch)

    factory = _FakeWorld("World", nodes=[_FakeNode("Background", "BACKGROUND"), _FakeNode("World Output", "OUTPUT_WORLD")])
    plain_sky = _FakeWorld(maps_mod.SKY_WORLD)
    studio_world = _FakeWorld("CS2 Rigs Studio World", cs2rig_studio_world=True)
    hdri_world = _FakeWorld("CS2 HDRI Office", cs2rig_hdri=True)
    hdri_world_alt = _FakeWorld("CS2 HDRI Alt", cs2rig_hdri_world=True)
    prev_map_world = _FakeWorld("CS2 Sky de_dust2", cs2rig_map="de_dust2")
    live_map_world = _FakeWorld("CS2 Live Sky de_mirage", cs2rig_live_map="de_mirage")
    custom_world = _FakeWorld("My Custom User Sky", nodes=[_FakeNode("Background", "BACKGROUND")])
    edited_default = _FakeWorld("World", nodes=[_FakeNode("Background", "BACKGROUND")])
    edited_default.node_tree.nodes[0].inputs["Color"].default_value = (0.8, 0.2, 0.1, 1.0)

    assert maps_mod._is_replaceable_world(None) is True
    assert maps_mod._is_replaceable_world(factory) is True
    assert maps_mod._is_replaceable_world(plain_sky) is True
    assert maps_mod._is_replaceable_world(studio_world) is True
    assert maps_mod._is_replaceable_world(hdri_world) is True
    assert maps_mod._is_replaceable_world(hdri_world_alt) is True
    assert maps_mod._is_replaceable_world(prev_map_world) is True
    assert maps_mod._is_replaceable_world(live_map_world) is True
    assert maps_mod._is_replaceable_world(custom_world) is False
    assert maps_mod._is_replaceable_world(edited_default) is False


def test_add_sky_replaces_studio_and_hdri_worlds_but_preserves_custom(monkeypatch):
    fake_bpy, scene, maps_mod, _maplive_mod, build_mod = _load_runtime_maps_and_maplive(monkeypatch)
    monkeypatch.setattr(build_mod, "_sky_exr_mean_luminance", lambda img: 1.5)
    monkeypatch.setattr(
        build_mod,
        "_inject_sky_indirect_split",
        lambda world, d, g: (
            world.node_tree.nodes.append(_FakeNode("CS2 Sky Indirect Mix", "MIX")),
            world.node_tree.nodes.append(_FakeNode(build_mod.SKY_INDIRECT_NODE_NAME, "VECT_MATH")),
            True,
        )[-1],
    )

    lib = types.SimpleNamespace(filepath="C:/cache/maps/de_mirage/de_mirage.blend") if "types" in globals() else type("Lib", (), {"filepath": "C:/cache/maps/de_mirage/de_mirage.blend"})()
    col = _FakeCollection("de_mirage", library=lib, cs2rig_map="de_mirage")
    scene.collection.children.link(col)
    sky = _make_legacy_sky_world(fake_bpy.data.worlds, "de_mirage", library=lib, has_indirect=True)

    # 1. Replaces Studio World when use_map=True
    studio_w = _FakeWorld("CS2 Rigs Studio World", cs2rig_studio_world=True)
    scene.world = studio_w
    assert maps_mod.add_sky(scene, "de_mirage", None, col, link=True, use_map=True) is True
    assert scene.world is sky

    # 2. Replaces HDRI World when use_map=True
    hdri_w = _FakeWorld("CS2 HDRI Warehouse", cs2rig_hdri=True)
    scene.world = hdri_w
    assert maps_mod.add_sky(scene, "de_mirage", None, col, link=True, use_map=True) is True
    assert scene.world is sky

    # 3. Preserves Studio World when use_map=False
    scene.world = studio_w
    assert maps_mod.add_sky(scene, "de_mirage", None, col, link=True, use_map=False) is False
    assert scene.world is studio_w

    # 4. Preserves genuinely custom user world even when use_map=True
    custom_w = _FakeWorld("Artist Custom World")
    scene.world = custom_w
    assert maps_mod.add_sky(scene, "de_mirage", None, col, link=True, use_map=True) is False
    assert scene.world is custom_w


def test_pbr_neutral_auto_apply_and_restore(monkeypatch):
    fake_bpy, scene, maps_mod, _maplive_mod, _build_mod = _load_runtime_maps_and_maplive(monkeypatch)

    col1 = _FakeCollection("de_mirage", cs2rig_map="de_mirage")
    col2 = _FakeCollection("de_dust2", cs2rig_map="de_dust2")
    scene.collection.children.link(col1)
    scene.collection.children.link(col2)
    sky1 = _make_legacy_sky_world(fake_bpy.data.worlds, "de_mirage", has_indirect=True)
    sky1["cs2rig_sky_exposure_ev"] = 0.60

    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "None"
    maps_mod._apply_sky_exposure(scene, sky1, col1)
    assert scene.view_settings.view_transform == "Khronos PBR Neutral"
    assert scene.view_settings.look == "None"
    assert scene["cs2rig_auto_view_transform"] == "AgX"
    assert scene.view_settings.exposure == pytest.approx(0.60)
    assert scene["cs2rig_auto_exposure"] is True

    # Removing first of two maps keeps color management & exposure while second map remains.
    scene.world = sky1
    maps_mod.remove_map(scene, "de_mirage")
    assert scene.view_settings.view_transform == "Khronos PBR Neutral"
    assert scene.get("cs2rig_auto_view_transform") == "AgX"

    # Removing last map restores AgX / None and exposure=0.0 cleanly.
    maps_mod.remove_map(scene, "de_dust2")
    assert scene.view_settings.view_transform == "AgX"
    assert scene.view_settings.look == "None"
    assert "cs2rig_auto_view_transform" not in scene
    assert scene.view_settings.exposure == pytest.approx(0.0)
    assert "cs2rig_auto_exposure" not in scene

    # Custom user look is never overwritten or tagged.
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - High Contrast"
    maps_mod._apply_sky_exposure(scene, sky1, None)
    assert scene.view_settings.view_transform == "AgX"
    assert scene.view_settings.look == "AgX - High Contrast"
    assert "cs2rig_auto_view_transform" not in scene


def test_legacy_sky_runtime_indirect_split_injection_reset_and_zero_orphans(monkeypatch):
    fake_bpy, scene, maps_mod, maplive_mod, build_mod = _load_runtime_maps_and_maplive(monkeypatch)
    injected_calls = []

    def _fake_inject(world, d_scale, g_scale, camera_scale=1.0):
        assert world.library is None, "Must never mutate a library-linked World datablock!"
        injected_calls.append((world.name, d_scale, g_scale, camera_scale))
        world.node_tree.nodes.append(_FakeNode("CS2 Sky Indirect Mix", "MIX"))
        world.node_tree.nodes.append(_FakeNode(build_mod.SKY_INDIRECT_NODE_NAME, "VECT_MATH"))
        world[build_mod.SKY_DIFFUSE_SCALE_PROP] = float(d_scale)
        return True

    monkeypatch.setattr(build_mod, "_sky_exr_mean_luminance", lambda img: 3.5)
    monkeypatch.setattr(build_mod, "_inject_sky_indirect_split", _fake_inject)

    lib = type("Lib", (), {"filepath": "C:/cache/maps/de_mirage/de_mirage.blend"})()
    col = _FakeCollection("de_mirage", library=lib, cs2rig_map="de_mirage")
    scene.collection.children.link(col)
    legacy_sky = _make_legacy_sky_world(fake_bpy.data.worlds, "de_mirage", library=lib, has_indirect=False)

    # Adding sky for a pre-v0.11.0 cached map injects CS2 Sky Indirect Mix onto a local shim copy.
    # The shim copy must NOT mark is_live_world() True until real live edits occur.
    assert maps_mod.add_sky(scene, "de_mirage", None, col, link=True, use_map=True) is True
    assert scene.world is not legacy_sky
    assert scene.world.library is None
    assert scene.world.name == "CS2 Live Sky de_mirage"
    assert maplive_mod.is_live_world(scene.world) is False
    assert scene.world.node_tree.nodes.get("CS2 Sky Indirect Mix") is not None
    assert scene.world.node_tree.nodes.get(build_mod.SKY_INDIRECT_NODE_NAME) is not None
    assert legacy_sky.node_tree.nodes.get("CS2 Sky Indirect Mix") is None  # library untouched!
    assert maplive_mod.has_state(scene, "de_mirage") is False
    assert build_mod.SKY_EXPOSURE_EV_PROP in scene.world
    assert injected_calls and 0.03 <= injected_calls[0][1] <= 0.20

    # Once real live edits start via _ensure_live_world(shim=False), is_live_world() becomes True.
    live_copy = maplive_mod._ensure_live_world(scene, "de_mirage", col)
    assert live_copy is scene.world
    assert maplive_mod.is_live_world(scene.world) is True

    # maplive.reset() keeps indirect split active as a non-live shim and leaks zero orphan live worlds.
    maplive_mod.reset(scene, "de_mirage", col)
    assert scene.world.name == "CS2 Live Sky de_mirage"
    assert maplive_mod.is_live_world(scene.world) is False
    assert scene.world.node_tree.nodes.get("CS2 Sky Indirect Mix") is not None
    assert maplive_mod.has_state(scene, "de_mirage") is False
    live_worlds = [w for w in fake_bpy.data.worlds if w.name.startswith("CS2 Live Sky ")]
    assert len(live_worlds) == 1

    # maps.apply_map_sky() keeps indirect split active and leaks zero orphan live worlds.
    assert maps_mod.apply_map_sky(scene, "de_mirage", None, col) is True
    assert scene.world.name == "CS2 Live Sky de_mirage"
    assert maplive_mod.is_live_world(scene.world) is False
    assert scene.world.node_tree.nodes.get("CS2 Sky Indirect Mix") is not None
    assert len([w for w in fake_bpy.data.worlds if w.name.startswith("CS2 Live Sky ")]) == 1

    # maps.remove_map() removes the live sky copy cleanly with ZERO orphan worlds.
    maps_mod.remove_map(scene, "de_mirage")
    assert scene.world is None
    assert [w for w in fake_bpy.data.worlds if w.name.startswith("CS2 Live Sky ")] == []
    assert scene.view_settings.view_transform == "AgX"
    assert scene.view_settings.look == "None"
    assert "cs2rig_auto_view_transform" not in scene

